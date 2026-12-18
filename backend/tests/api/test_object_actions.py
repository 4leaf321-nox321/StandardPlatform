"""행동(ADR 0121 2단계) — 정해진 변경 여럿을 이름 하나로, 미리 보기 → 실행.

- 정하기는 시스템 관리자만(타입 정의의 일부). 저장할 때 칸 · 관계 · 입력 · 규칙을 지금 정의에
  비춰 보고, 실행할 때도 같은 검사를 다시 한다(그 사이 칸이 삭제됐으면 실행을 거절한다).
- 실행은 그 객체를 볼 수 있고 `run_by` 에 드는 사람이 — 효과 전부가 **한 트랜잭션**이다.
- **미리 보기는 실제로 해 보고 전부 되돌린다** — 값 · 관계 · 실행 기록 · 감사 · 알림 어느 것도
  안 남는다.
- 토큰(AI · 스크립트)의 실행은 **미리 본 그 내용의 실행 표시(`confirm`)** 가 있어야 한다 —
  입력이 다르거나 미리 본 뒤 객체가 바뀌었으면 거절한다.
- 상태 흐름의 「행동으로만」 걸음은 그 행동만 간다. 행동을 삭제하면 그 걸음은 보통 걸음이 된다.
- 알림 효과는 그 객체를 볼 수 있는 사람에게만 — 지켜보는 사람은 알림 받기의 한 통을 받는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.actions.models import ObjectAction, ObjectActionRun
from app.modules.audit.models import AuditEntry
from app.modules.flows.models import StateFlowChange
from app.modules.jobs.models import Job
from app.modules.objects import conditions
from app.modules.objects.models import ObjectRelation
from app.modules.ontology.models import ViewRestriction
from app.modules.rules import check
from app.modules.rules.models import DataRule
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user, notifications_of
from tests.api.test_ontology import _make_object, _make_property, _make_relation, _make_type
from tests.api.test_view_scope import _elsewhere

PATH = "/api/object-actions"
STAGES = ["개발", "시험", "양산", "단종"]
ACTION_KIND = "object.action"
CHANGED_KIND = "object.changed"


@pytest.fixture
def tidy(db: Session) -> Iterator[None]:
    """행동 · 데이터 규칙은 남으면 다른 시험의 초기화 계획 · 밤 확인에 끼어든다 — 시험이 만든
    것만 지운다."""
    actions = set(db.scalars(select(ObjectAction.id)))
    runs = set(db.scalars(select(ObjectActionRun.id)))
    rules = set(db.scalars(select(DataRule.id)))
    jobs = set(db.scalars(select(Job.id).where(Job.kind == check.KIND)))
    yield
    db.rollback()
    made_runs = set(db.scalars(select(ObjectActionRun.id))) - runs
    if made_runs:
        db.execute(delete(ObjectActionRun).where(ObjectActionRun.id.in_(made_runs)))
    made = set(db.scalars(select(ObjectAction.id))) - actions
    if made:
        db.execute(delete(ObjectAction).where(ObjectAction.id.in_(made)))
    made_rules = set(db.scalars(select(DataRule.id))) - rules
    if made_rules:
        db.execute(delete(DataRule).where(DataRule.id.in_(made_rules)))
    left = set(db.scalars(select(Job.id).where(Job.kind == check.KIND))) - jobs
    if left:
        db.execute(delete(Job).where(Job.id.in_(left)))
    db.commit()


def _parts(client: TestClient, admin: Signed) -> str:
    """부품 — 단계(선택) · 단종일 · 메모."""
    slug = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(
        client, admin, slug, key="stage", label="단계", data_type="enum", enum_options=STAGES
    )
    _make_property(client, admin, slug, key="eol_date", label="단종일", data_type="date")
    _make_property(client, admin, slug, key="memo", label="메모", data_type="text")
    return slug


def _replaced_by(client: TestClient, admin: Signed, slug: str) -> str:
    return _make_relation(
        client,
        admin,
        "replaced_by",
        label="대체됨",
        inverse_label="대체함",
        src_type_slugs=[slug],
        dst_type_slugs=[slug],
    )


def _discontinue(slug: str, relation: str, **kw: Any) -> dict[str, Any]:
    """「단종 처리」 — 단계를 단종으로, 단종일은 오늘, 메모는 사유, 대체 부품을 잇고 알린다."""
    return {
        "type_slug": slug,
        "key": kw.pop("key", "discontinue"),
        "label": kw.pop("label", "단종 처리"),
        "description": "단계를 단종으로 하고 대체 부품을 잇는다",
        "inputs": kw.pop(
            "inputs",
            [
                {
                    "key": "successor",
                    "label": "대체 부품",
                    "data_type": "object_ref",
                    "ref_type_slug": slug,
                    "required": True,
                },
                {"key": "why", "label": "사유", "data_type": "text"},
            ],
        ),
        "effects": kw.pop(
            "effects",
            [
                {"kind": "set", "field": "stage", "source": "const", "value": "단종"},
                {"kind": "set", "field": "eol_date", "source": "today"},
                {"kind": "set", "field": "memo", "source": "input", "input": "why"},
                {
                    "kind": "link",
                    "relation": relation,
                    "direction": "out",
                    "input": "successor",
                },
                {"kind": "notify", "to": "managers", "note": "대체 부품을 확인하세요"},
            ],
        ),
        **kw,
    }


def _define(client: TestClient, admin: Signed, body: dict[str, Any]) -> dict[str, Any]:
    made = client.post(PATH, json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _run(
    client: TestClient,
    who: Signed | dict[str, str],
    object_id: str,
    key: str,
    inputs: dict[str, Any] | None = None,
    *,
    preview: bool = False,
    confirm: str | None = None,
) -> Any:
    headers = who.headers if isinstance(who, Signed) else who
    body: dict[str, Any] = {"inputs": inputs or {}}
    if confirm is not None:
        body["confirm"] = confirm
    tail = "preview" if preview else "run"
    return client.post(f"{PATH}/objects/{object_id}/{key}/{tail}", json=body, headers=headers)


def _object(client: TestClient, who: Signed, slug: str, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{slug}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["object"])


def _edges(db: Session, src: str) -> list[tuple[str, str]]:
    db.expire_all()
    return [
        (str(one.relation), str(one.dst_object_id))
        for one in db.scalars(
            select(ObjectRelation).where(ObjectRelation.src_object_id == uuid.UUID(src))
        )
    ]


def _runs(db: Session, object_id: str) -> list[ObjectActionRun]:
    db.expire_all()
    return list(
        db.scalars(
            select(ObjectActionRun).where(ObjectActionRun.object_id == uuid.UUID(object_id))
        )
    )


def _audits(db: Session, object_id: str) -> int:
    db.expire_all()
    return int(
        db.scalar(
            select(func.count())
            .select_from(AuditEntry)
            .where(
                AuditEntry.target_id == uuid.UUID(object_id),
                AuditEntry.action == ACTION_KIND,
            )
        )
        or 0
    )


def _token(client: TestClient, who: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"actions-{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


# --- 정하기 ---------------------------------------------------------------------------------


def test_행동은_시스템_관리자가_정하고_지금_정의에_비춰_본다(
    client: TestClient, admin: Signed, manager: Signed, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    body = _discontinue(slug, relation)
    assert client.post(PATH, json=body, headers=manager.headers).status_code == 403

    def refused(**changes: Any) -> str:
        got = client.post(PATH, json={**body, **changes}, headers=admin.headers)
        assert got.status_code == 422, got.text
        assert got.json()["error"]["code"] == code("ACTIONS", 3)
        return str(got.json()["error"]["message"])

    assert "「nope」" in refused(effects=[{"kind": "set", "field": "nope", "source": "clear"}])
    assert "상태는" in refused(effects=[{"kind": "set", "field": "status", "source": "clear"}])
    refused(effects=[{"kind": "set", "field": "stage", "source": "const", "value": "출시"}])
    assert "날짜 칸" in refused(effects=[{"kind": "set", "field": "memo", "source": "today"}])
    assert "종류" in refused(
        effects=[{"kind": "set", "field": "stage", "source": "input", "input": "why"}]
    )
    assert "상대를 선택하는 입력" in refused(effects=[{"kind": "link", "relation": relation}])
    assert "두 번" in refused(
        effects=[
            {"kind": "set", "field": "memo", "source": "clear"},
            {"kind": "set", "field": "memo", "source": "input", "input": "why"},
        ]
    )
    assert "실행할 수 있을 때" in refused(
        conditions=[{"field": "nope", "op": "eq", "value": "x"}]
    )
    assert "같은 키" in refused(
        inputs=[
            {"key": "why", "label": "사유", "data_type": "text"},
            {"key": "why", "label": "사유 둘", "data_type": "text"},
        ]
    )

    action = _define(client, admin, body)
    assert action["effects_text"] == [
        "단계 = 단종",
        "단종일 = 오늘",
        "메모 = 입력 「사유」",
        "대체됨 추가 — 입력 「대체 부품」",
        "알림 — 이 객체의 소유 부서 관리자",
    ]
    assert action["broken"] == "" and action["runs"] == 0
    again = client.post(PATH, json=body, headers=admin.headers)
    assert again.status_code == 409, again.text
    assert again.json()["error"]["code"] == code("ACTIONS", 4)

    listed = client.get(PATH, params={"type_slug": slug}, headers=admin.headers).json()
    assert [one["key"] for one in listed] == ["discontinue"]
    assert (
        client.get(PATH, params={"type_slug": slug}, headers=manager.headers).status_code
        == 403
    )
    # 키는 바꾸지 않는다 — 흐름의 「행동으로만」 · AI 가 그 이름으로 부른다.
    patched = client.patch(
        f"{PATH}/{action['id']}", json={"label": "단종", "key": "other"}, headers=admin.headers
    )
    assert patched.status_code == 200, patched.text
    assert (patched.json()["key"], patched.json()["label"]) == ("discontinue", "단종")


# --- 실행 -----------------------------------------------------------------------------------


def test_실행은_값_관계_알림을_한_번에_하고_기록을_남긴다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    old = _make_object(client, manager, slug, label="BT-2041", properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    watched = client.put(
        f"/api/objects/{slug}/{old['id']}/watch", json={"on": True}, headers=member.headers
    )
    assert watched.status_code == 200, watched.text
    before_admin = len(notifications_of(client, admin, ACTION_KIND))

    offered = client.get(f"{PATH}/objects/{old['id']}", headers=manager.headers).json()
    assert [(one["key"], one["can_run"]) for one in offered] == [("discontinue", True)]
    assert offered[0]["effects_text"][0] == "단계 = 단종"

    ran = _run(
        client, manager, old["id"], "discontinue", {"successor": new["id"], "why": "후속"}
    )
    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["ran"] is True and body["run_id"]
    today = conditions.today().isoformat()
    assert {one["field"]: one["after"] for one in body["changes"]} == {
        "stage": "단종",
        "eol_date": today,
        "memo": "후속",
    }
    assert [(one["label"], one["other_label"]) for one in body["linked"]] == [
        ("대체됨", "BT-3000")
    ]
    # 소유 부서 관리자 — 실행한 사람(관리자)은 빼고 시스템 관리자 한 명.
    assert body["notified"] == 1

    got = _object(client, manager, slug, old["id"])
    assert got["properties"]["stage"] == "단종" and got["properties"]["eol_date"] == today
    assert _edges(db, old["id"]) == [(relation, new["id"])]
    runs = _runs(db, old["id"])
    assert [(one.action_key, one.via) for one in runs] == [("discontinue", "screen")]
    assert runs[0].inputs == {"successor": new["id"], "why": "후속"}
    assert runs[0].result["notified"] == 1
    assert _audits(db, old["id"]) == 1

    sent = notifications_of(client, admin, ACTION_KIND)
    assert len(sent) == before_admin + 1
    assert "BT-2041 — 「단종 처리」 실행" in [one["title"] for one in sent]
    # 지켜보는 사람은 알림 받기의 한 통 — 관계 추가는 따로 오지 않는다.
    changed = [
        one
        for one in notifications_of(client, member, CHANGED_KIND)
        if "BT-2041" in one["title"]
    ]
    assert [one["title"] for one in changed] == ["BT-2041 — 「단종 처리」 실행"]

    history = client.get(f"/api/objects/{slug}/{old['id']}/history", headers=manager.headers)
    assert history.status_code == 200, history.text
    acted = [one for one in history.json() if one["action"] == ACTION_KIND]
    assert len(acted) == 1
    assert acted[0]["changes"]["properties.stage"] == {"before": "양산", "after": "단종"}
    assert acted[0]["reason"] == "행동: 단종 처리"

    records = client.get(f"{PATH}/objects/{old['id']}/runs", headers=member.headers).json()
    assert [(one["action_label"], one["actor"]) for one in records] == [
        ("단종 처리", "manager")
    ]


def test_지켜보는_관리자는_알림_받기의_한_통만_받는다(
    client: TestClient, admin: Signed, manager: Signed, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    old = _make_object(client, manager, slug, label="BT-2042", properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3001", properties={"stage": "개발"})
    watched = client.put(
        f"/api/objects/{slug}/{old['id']}/watch", json={"on": True}, headers=admin.headers
    )
    assert watched.status_code == 200, watched.text
    before = len(notifications_of(client, admin, ACTION_KIND))

    ran = _run(client, manager, old["id"], "discontinue", {"successor": new["id"]})
    assert ran.status_code == 200, ran.text
    # 소유 부서 관리자(시스템 관리자)가 이 객체를 지켜본다 — 알림 효과는 또 보내지 않는다.
    assert ran.json()["notified"] == 0
    assert len(notifications_of(client, admin, ACTION_KIND)) == before
    changed = [
        one["title"]
        for one in notifications_of(client, admin, CHANGED_KIND)
        if "BT-2042" in one["title"]
    ]
    assert changed == ["BT-2042 — 「단종 처리」 실행"]


def test_미리_보기는_해_보고_아무것도_남기지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    old = _make_object(client, manager, slug, label="BT-2041", properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    before_admin = len(notifications_of(client, admin, ACTION_KIND))

    seen = _run(
        client, manager, old["id"], "discontinue", {"successor": new["id"]}, preview=True
    )
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["ran"] is False and body["run_id"] is None
    assert [one["field"] for one in body["changes"]] == ["eol_date", "stage"]
    assert body["linked"][0]["other_label"] == "BT-3000"
    assert body["notified"] == 1
    assert body["confirm"]

    assert _object(client, manager, slug, old["id"])["properties"] == {"stage": "양산"}
    assert _edges(db, old["id"]) == []
    assert _runs(db, old["id"]) == []
    assert _audits(db, old["id"]) == 0
    assert len(notifications_of(client, admin, ACTION_KIND)) == before_admin
    # 입력이 맞지 않으면 미리 보기도 거절한다(필수 · 가리키는 타입).
    missing = _run(client, manager, old["id"], "discontinue", {}, preview=True)
    assert missing.status_code == 422, missing.text
    assert missing.json()["error"]["code"] == code("ACTIONS", 6)


def test_효과_하나가_실패하면_아무것도_바뀌지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    old = _make_object(client, manager, slug, label="BT-2041", properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    linked = client.post(
        f"/api/objects/{slug}/{old['id']}/relations",
        json={"relation": relation, "dst_object_id": new["id"]},
        headers=manager.headers,
    )
    assert linked.status_code == 201, linked.text

    # 값 정하기는 지나가고 관계 추가(이미 이어져 있음)에서 실패한다 — 값도 그대로다.
    failed = _run(client, manager, old["id"], "discontinue", {"successor": new["id"]})
    assert failed.status_code == 409, failed.text
    assert _object(client, manager, slug, old["id"])["properties"] == {"stage": "양산"}
    assert _runs(db, old["id"]) == []
    assert _audits(db, old["id"]) == 0


def test_실행할_사람과_실행할_수_있을_때를_본다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed, tidy: None
) -> None:
    slug = _parts(client, admin)
    set_memo = [{"kind": "set", "field": "memo", "source": "const", "value": "확인함"}]
    _define(
        client,
        admin,
        _discontinue(slug, "", key="check", label="확인", inputs=[], effects=set_memo),
    )
    _define(
        client,
        admin,
        _discontinue(
            slug,
            "",
            key="ask",
            label="검토 요청",
            run_by="members",
            inputs=[],
            effects=[
                {"kind": "set", "field": "memo", "source": "const", "value": "검토 요청"}
            ],
            conditions=[{"field": "stage", "op": "eq", "value": "시험"}],
        ),
    )
    _define(
        client,
        admin,
        _discontinue(
            slug,
            "",
            key="off",
            label="꺼진 행동",
            inputs=[],
            effects=set_memo,
            is_active=False,
        ),
    )
    part = _make_object(client, manager, slug, label="BT-1", properties={"stage": "개발"})

    offered = {
        one["key"]: one
        for one in client.get(f"{PATH}/objects/{part['id']}", headers=member.headers).json()
    }
    assert set(offered) == {"check", "ask"}  # 꺼진 행동은 안 보인다
    assert offered["check"]["can_run"] is False
    assert "수정할 수 있는 사람" in offered["check"]["why"]
    # 구성원도 실행하는 행동 — 그러나 지금은 실행할 수 있을 때가 아니다.
    assert offered["ask"]["can_run"] is False
    assert "실행할 수 있을 때가 아닙니다 — 단계 = 시험" in offered["ask"]["why"]

    denied = _run(client, member, part["id"], "check")
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == code("ACTIONS", 1)
    early = _run(client, member, part["id"], "ask")
    assert early.status_code == 409, early.text
    assert early.json()["error"]["code"] == code("ACTIONS", 2)
    off = _run(client, manager, part["id"], "off")
    assert off.status_code == 409 and off.json()["error"]["code"] == code("ACTIONS", 2)
    assert _run(client, member, part["id"], "nope").status_code == 404

    moved = client.patch(
        f"/api/objects/{slug}/{part['id']}",
        json={"properties": {"stage": "시험"}},
        headers=manager.headers,
    )
    assert moved.status_code == 200, moved.text
    # 수정은 못 해도 정해진 행동은 한다 — 관리자가 정한 효과만.
    asked = _run(client, member, part["id"], "ask")
    assert asked.status_code == 200, asked.text
    assert _object(client, manager, slug, part["id"])["properties"]["memo"] == "검토 요청"


def test_실행_뒤_확인에_걸리면_실행하지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    """「단종인데 단종일 없음」 규칙을 실행 뒤 확인으로 고르면, 단종일을 안 채우는 행동은
    실행되지 않는다."""
    slug = _parts(client, admin)
    saved = client.post(
        "/api/data-rules",
        json={
            "type_slug": slug,
            "name": "단종인데 단종일 없음",
            "basis": "부품 관리 규정 3.1",
            "conditions": [
                {"field": "stage", "op": "eq", "value": "단종"},
                {"field": "eol_date", "op": "empty"},
            ],
        },
        headers=admin.headers,
    )
    assert saved.status_code == 200, saved.text
    rule_id = saved.json()["rule"]["id"]
    only_stage = [{"kind": "set", "field": "stage", "source": "const", "value": "단종"}]
    action = _define(
        client,
        admin,
        _discontinue(slug, "", inputs=[], effects=only_stage, check_rule_ids=[rule_id]),
    )
    assert [one["name"] for one in action["check_rules"]] == ["단종인데 단종일 없음"]
    part = _make_object(client, manager, slug, label="BT-9", properties={"stage": "양산"})

    refused = _run(client, manager, part["id"], "discontinue")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == code("ACTIONS", 7)
    assert "단종인데 단종일 없음" in refused.json()["error"]["message"]
    assert _object(client, manager, slug, part["id"])["properties"]["stage"] == "양산"
    assert _runs(db, part["id"]) == []

    # 단종일도 채우는 행동이면 지나간다.
    fixed = client.patch(
        f"{PATH}/{action['id']}",
        json={
            "effects": [*only_stage, {"kind": "set", "field": "eol_date", "source": "today"}]
        },
        headers=admin.headers,
    )
    assert fixed.status_code == 200, fixed.text
    assert _run(client, manager, part["id"], "discontinue").status_code == 200


# --- 토큰 -----------------------------------------------------------------------------------


def test_토큰은_미리_본_그_내용으로만_실행한다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    old = _make_object(client, manager, slug, label="BT-2041", properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    other = _make_object(client, manager, slug, label="BT-3100", properties={"stage": "개발"})
    token = _token(client, manager)
    inputs = {"successor": new["id"], "why": "후속"}

    # confirm 없이 부르면 실행하지 않고 미리 보기와 실행 표시를 돌려준다.
    asked = _run(client, token, old["id"], "discontinue", inputs)
    assert asked.status_code == 200, asked.text
    assert asked.json()["ran"] is False
    assert "사람에게 보이고" in asked.json()["message"]
    confirm = asked.json()["confirm"]
    assert _runs(db, old["id"]) == []

    shape = _run(client, token, old["id"], "discontinue", inputs, confirm="abc")
    assert shape.status_code == 422 and shape.json()["error"]["code"] == code("ACTIONS", 8)
    changed = _run(
        client,
        token,
        old["id"],
        "discontinue",
        {**inputs, "successor": other["id"]},
        confirm=confirm,
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == code("ACTIONS", 10)
    # 다른 사람의 토큰은 남이 미리 본 표시로 실행하지 못한다.
    stranger = _run(
        client, _token(client, admin), old["id"], "discontinue", inputs, confirm=confirm
    )
    assert stranger.status_code == 409 and stranger.json()["error"]["code"] == code(
        "ACTIONS", 10
    )

    done = _run(client, token, old["id"], "discontinue", inputs, confirm=confirm)
    assert done.status_code == 200, done.text
    assert done.json()["ran"] is True
    assert [one.via for one in _runs(db, old["id"])] == ["token"]
    # 같은 표시로 두 번은 못 한다 — 실행이 객체의 바뀐 때를 올렸다.
    twice = _run(client, token, old["id"], "discontinue", inputs, confirm=confirm)
    assert twice.status_code == 409, twice.text
    assert len(_runs(db, old["id"])) == 1

    # 미리 보기는 읽기 토큰으로도 된다 — 아무것도 안 남는다.
    reader = client.post(
        "/api/auth/tokens",
        json={"name": f"actions-r-{uuid.uuid4().hex[:6]}", "scopes": ["read"]},
        headers=manager.headers,
    ).json()["token"]
    read_only = {"Authorization": f"Bearer {reader}"}
    assert (
        _run(
            client,
            read_only,
            new["id"],
            "discontinue",
            {"successor": other["id"]},
            preview=True,
        )
    ).status_code == 200
    assert (
        _run(
            client, read_only, new["id"], "discontinue", {"successor": other["id"]}
        ).status_code
        == 403
    )


# --- 상태 흐름 ------------------------------------------------------------------------------


def test_흐름의_행동으로만_걸음은_그_행동이_가고_행동을_지우면_풀린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    action = _define(client, admin, _discontinue(slug, relation))
    steps = [
        {"from": "개발", "to": "시험"},
        {"from": "시험", "to": "양산"},
        {"from": "양산", "to": "단종", "action": "discontinue"},
    ]
    body = {
        "type_slug": slug,
        "property_key": "stage",
        "steps": steps,
        "initial": ["개발"],
        "mode": "block",
    }
    unknown = client.post(
        "/api/state-flows",
        json={**body, "steps": [{"from": "양산", "to": "단종", "action": "nope"}]},
        headers=admin.headers,
    )
    assert unknown.status_code == 422, unknown.text
    flow = client.post("/api/state-flows", json=body, headers=admin.headers)
    assert flow.status_code == 201, flow.text
    old = _make_object(client, manager, slug, label="BT-2041", properties={"stage": "개발"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    for value in ("시험", "양산"):
        moved = client.patch(
            f"/api/objects/{slug}/{old['id']}",
            json={"properties": {"stage": value}},
            headers=manager.headers,
        )
        assert moved.status_code == 200, moved.text

    by_hand = client.patch(
        f"/api/objects/{slug}/{old['id']}",
        json={"properties": {"stage": "단종"}},
        headers=manager.headers,
    )
    assert by_hand.status_code == 409, by_hand.text
    assert by_hand.json()["error"]["code"] == code("FLOWS", 1)
    assert "행동 「단종 처리」 로만" in by_hand.json()["error"]["message"]
    panel = client.get(f"/api/state-flows/objects/{old['id']}", headers=manager.headers).json()
    assert panel[0]["nexts"] == [
        {"value": "단종", "action": "discontinue", "action_label": "단종 처리"}
    ]

    ran = _run(client, manager, old["id"], "discontinue", {"successor": new["id"]})
    assert ran.status_code == 200, ran.text
    assert ran.json()["flow_warnings"] == []
    db.expire_all()
    acted = list(
        db.scalars(
            select(StateFlowChange).where(
                StateFlowChange.object_id == uuid.UUID(old["id"]),
                StateFlowChange.path == "action",
            )
        )
    )
    assert [(one.on_flow, one.from_value, one.to_value) for one in acted] == [
        (True, "양산", "단종")
    ]
    assert acted[0].action_run_id == uuid.UUID(ran.json()["run_id"])

    # 행동을 지우면 그 걸음은 보통 걸음이 된다 — 실행 기록은 남는다.
    gone = client.delete(f"{PATH}/{action['id']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    kept = client.get(f"/api/state-flows/{flow.json()['id']}", headers=admin.headers).json()
    assert [one.get("action") for one in kept["steps"]] == [None, None, None]
    assert [one.action_label for one in _runs(db, old["id"])] == ["단종 처리"]


# --- 알림 · 가려진 칸 ------------------------------------------------------------------------


def test_알림은_그_객체를_볼_수_있는_사람에게만_간다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    department_scope: None,
    tidy: None,
) -> None:
    slug = _parts(client, admin)
    uses = _make_relation(client, admin, "uses", label="쓴다")
    far = _elsewhere(client, admin)
    room = db.scalars(select(Workspace).where(Workspace.slug == far)).one()
    outsider_user = _make_user(
        db, room, label="outsider", is_system_admin=False, role="manager"
    )
    outsider = Signed(
        email=outsider_user.email, token=_login(client, outsider_user.email), workspace=far
    )
    _define(
        client,
        admin,
        _discontinue(
            slug,
            "",
            key="tell",
            label="이어진 부서에 알림",
            inputs=[],
            effects=[{"kind": "notify", "to": "managers", "via_relation": uses}],
        ),
    )
    mine = _make_object(client, manager, slug, label="내 부품")
    theirs = _make_object(client, admin, slug, label="먼 부품", workspace_slug=far)
    shared = _make_object(client, admin, slug, label="전역 부품", workspace_slug=None)
    for src in (mine, shared):
        linked = client.post(
            f"/api/objects/{slug}/{src['id']}/relations",
            json={"relation": uses, "dst_object_id": theirs["id"]},
            headers=admin.headers,
        )
        assert linked.status_code == 201, linked.text

    # 먼 부서의 관리자는 「내 부품」 을 볼 수 없다(부서 범위) — 알리지 않는다. 그 부서를 만든
    # 시스템 관리자(그 부서의 관리자이기도 하다)는 다 보므로 받는다.
    hidden = _run(client, manager, mine["id"], "tell")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["notified"] == 1
    assert notifications_of(client, outsider, ACTION_KIND) == []
    assert "내 부품 — 「이어진 부서에 알림」 실행" in [
        one["title"] for one in notifications_of(client, admin, ACTION_KIND)
    ]
    # 전역 부품은 누구나 본다 — 알린다.
    seen = _run(client, admin, shared["id"], "tell")
    assert seen.status_code == 200, seen.text
    assert seen.json()["notified"] == 1
    sent = notifications_of(client, outsider, ACTION_KIND)
    assert [one["title"] for one in sent] == ["전역 부품 — 「이어진 부서에 알림」 실행"]


def test_못_보는_칸을_쓰는_행동은_그_사람에게_없고_실행_기록의_입력도_가린다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    _define(
        client,
        admin,
        _discontinue(
            slug,
            "",
            key="note",
            label="메모 남기기",
            run_by="members",
            inputs=[{"key": "text", "label": "내용", "data_type": "text", "required": True}],
            effects=[{"kind": "set", "field": "memo", "source": "input", "input": "text"}],
        ),
    )
    part = _make_object(client, manager, slug, label="BT-7", properties={"stage": "개발"})
    assert _run(client, manager, part["id"], "note", {"text": "비밀 메모"}).status_code == 200
    limited = client.post(
        "/api/ontology/view-restrictions",
        json={
            "type_slug": slug,
            "kind": "field",
            "key": "memo",
            "workspaces": [_elsewhere(client, admin)],
        },
        headers=admin.headers,
    )
    assert limited.status_code == 201, limited.text
    try:
        schema = client.get("/api/ontology/schema", headers=member.headers).json()
        mine = next(one for one in schema["types"] if one["slug"] == slug)
        assert mine["actions"] == []
        records = client.get(
            f"{PATH}/objects/{part['id']}/runs", headers=member.headers
        ).json()
        assert records[0]["inputs"] == {"text": "(가려진 값)"}
        assert records[0]["result"]["changes"] == [
            {"field": "memo", "label": "메모", "before": "(가려진 값)", "after": "(가려진 값)"}
        ]
        refused = _run(client, member, part["id"], "note", {"text": "또"})
        assert refused.status_code == 403, refused.text

        full = client.get("/api/ontology/schema", headers=admin.headers).json()
        found = next(one for one in full["types"] if one["slug"] == slug)
        assert [one["key"] for one in found["actions"]] == ["note"]
        assert found["actions"][0]["effects"] == ["메모 = 입력 「내용」"]
    finally:
        db.execute(
            delete(ViewRestriction).where(
                ViewRestriction.id == uuid.UUID(limited.json()["id"])
            )
        )
        db.commit()


# --- 정의가 바뀔 때 -------------------------------------------------------------------------


def test_칸_키를_바꾸면_행동이_따라가고_칸을_지우면_행동이_멈춘다(
    client: TestClient, admin: Signed, manager: Signed, tidy: None
) -> None:
    slug = _parts(client, admin)
    action = _define(
        client,
        admin,
        _discontinue(
            slug,
            "",
            inputs=[{"key": "why", "label": "사유", "data_type": "text"}],
            effects=[
                {"kind": "set", "field": "stage", "source": "const", "value": "단종"},
                {"kind": "set", "field": "memo", "source": "input", "input": "why"},
            ],
            conditions=[{"field": "stage", "op": "eq", "value": "양산"}],
        ),
    )
    renamed = client.post(
        f"/api/ontology/types/{slug}/properties/memo/rename-key",
        json={"to": "note", "apply": True, "accept_core": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert "행동(조건 · 효과 · 입력)" in renamed.text
    got = client.get(PATH, params={"type_slug": slug}, headers=admin.headers).json()[0]
    assert [one.get("field") for one in got["effects"]] == ["stage", "note"]

    plan = client.get(
        "/api/ontology/delete-plan",
        params={"kind": "property", "slug": slug, "key": "note"},
        headers=admin.headers,
    )
    assert plan.status_code == 200, plan.text
    assert "행동 「단종 처리」 이 이 칸을 씁니다" in plan.text
    gone = client.delete(f"/api/ontology/types/{slug}/properties/note", headers=admin.headers)
    assert gone.status_code in (200, 204), gone.text
    got = client.get(PATH, params={"type_slug": slug}, headers=admin.headers).json()[0]
    assert "note" in got["broken"]
    part = _make_object(client, manager, slug, label="BT-5", properties={"stage": "양산"})
    offered = client.get(f"{PATH}/objects/{part['id']}", headers=manager.headers).json()
    assert offered[0]["can_run"] is False and "맞지 않습니다" in offered[0]["why"]
    stopped = _run(client, manager, part["id"], "discontinue")
    assert stopped.status_code == 409, stopped.text
    assert stopped.json()["error"]["code"] == code("ACTIONS", 11)

    type_plan = client.get(
        "/api/ontology/delete-plan",
        params={"kind": "type", "slug": slug},
        headers=admin.headers,
    )
    assert "행동 1개(실행 기록 0건 포함)" in type_plan.text
    assert action["id"]
