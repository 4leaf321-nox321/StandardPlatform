"""상태 흐름(ADR 0121 1단계) — 「이 속성은 이 걸음으로만 바뀐다」.

- 정하기는 시스템 관리자만(타입 정의의 일부). 값 하나를 고르는 선택 속성에만 둔다.
- **경고만**(기본): 흐름 밖 수정도 받고, 답의 `flow_warnings` 와 기록에 남긴다.
- **막기**: 사람 · AI 의 수정(만들기 · 수정 · 일괄 수정)은 409(FLOWS-0001)로 거절한다. 그
  객체의 관리자는 **화면의 수정에서** 사유를 적고 넘는다 — 토큰(AI · 스크립트)은 사유가
  있어도 못 넘고, 만들기 · 일괄 수정은 사유로 넘지 않는다.
- 미리 보기는 정의가 값을 함께 바꾼 기록(값 이름 변경 · 종류 변경 · 코드표 승격)을 사람의
  수정으로 세지 않는다. 마지막 종류 변경 · 코드표 승격 앞의 기록도 세지 않고 그 수를 말한다.
- 그 밖의 길(되돌리기 · 파일 가져오기 · 묶음 · 데이터 소스 · 이관 · 병합)은 막지 않고
  적기만 한다 — 원천이 정본이고, 되돌리기를 막으면 잘못 넣은 것을 되돌릴 길이 없다.
- 흐름 안의 변경도 적는다 — 값마다 머문 날의 근거다. 머문 날은 보는 사람이 볼 수 있는 객체로
  SQL 안에서 세고(객체 id 를 모아 싣지 않는다), 1년 안에 바뀐 객체의 기록만 정렬하며, 센 수를
  1분 동안 기억한다.
- 정의가 바뀌면 흐름이 따라간다(값 이름 변경 · 뺀 값) — 선택이 아니게 바꾸는 일(여러 값 ·
  종류 변경 · 코드표 승격)은 흐름을 먼저 삭제해야 한다. 흐름을 삭제하기 전에 함께 삭제되는
  기록의 수를 본다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.flows import services as flow_services
from app.modules.flows.models import StateFlow, StateFlowChange
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere

PATH = "/api/state-flows"
STAGES = ["개발", "시험", "양산", "단종"]
#: 개발 → 시험 → 양산 → 단종, 시험에서 개발로 돌아갈 수 있다. 처음 값은 개발.
STEPS = [
    {"from": "개발", "to": "시험"},
    {"from": "시험", "to": "양산"},
    {"from": "양산", "to": "단종"},
    {"from": "시험", "to": "개발"},
]


def _parts(client: TestClient, admin: Signed) -> str:
    slug = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(
        client, admin, slug, key="stage", label="단계", data_type="enum", enum_options=STAGES
    )
    return slug


def _flow(
    client: TestClient, admin: Signed, slug: str, *, mode: str = "warn", **kw: Any
) -> dict[str, Any]:
    body = {
        "type_slug": slug,
        "property_key": "stage",
        "steps": kw.pop("steps", STEPS),
        "initial": kw.pop("initial", ["개발"]),
        "mode": mode,
        **kw,
    }
    made = client.post(PATH, json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _mode(client: TestClient, admin: Signed, flow_id: str, mode: str) -> None:
    got = client.patch(f"{PATH}/{flow_id}", json={"mode": mode}, headers=admin.headers)
    assert got.status_code == 200, got.text


def _set(
    client: TestClient,
    who: Signed | dict[str, str],
    slug: str,
    object_id: str,
    value: Any,
    **kw: Any,
) -> Any:
    headers = who.headers if isinstance(who, Signed) else who
    return client.patch(
        f"/api/objects/{slug}/{object_id}",
        json={"properties": {"stage": value}, **kw},
        headers=headers,
    )


def _changes(db: Session, object_id: str) -> list[StateFlowChange]:
    db.expire_all()
    return list(
        db.scalars(
            select(StateFlowChange)
            .where(StateFlowChange.object_id == uuid.UUID(object_id))
            .order_by(StateFlowChange.id)
        )
    )


def _token(client: TestClient, who: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"flows-{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


# --- 정하기 ---------------------------------------------------------------------------------


def test_흐름은_시스템_관리자가_선택_속성에만_정한다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    slug = _parts(client, admin)
    _make_property(client, admin, slug, key="memo", label="메모", data_type="text")
    _make_property(
        client,
        admin,
        slug,
        key="tags",
        label="태그",
        data_type="enum",
        enum_options=["가", "나"],
        multi=True,
    )
    body = {"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]}
    assert client.post(PATH, json=body, headers=manager.headers).status_code == 403

    for key in ("memo", "tags"):
        refused = client.post(PATH, json={**body, "property_key": key}, headers=admin.headers)
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"]["code"] == code("FLOWS", 3)

    wrong = client.post(
        PATH,
        json={**body, "steps": [{"from": "개발", "to": "출시"}]},
        headers=admin.headers,
    )
    assert wrong.status_code == 422
    assert wrong.json()["error"]["code"] == code("FLOWS", 4)

    made = _flow(client, admin, slug)
    assert made["mode"] == "warn", "새 흐름은 경고만으로 시작한다"
    assert made["options"] == STAGES
    assert made["steps"][0] == {"from": "개발", "to": "시험", "action": None}

    twice = client.post(PATH, json=body, headers=admin.headers)
    assert twice.status_code == 409
    assert twice.json()["error"]["code"] == code("FLOWS", 7)

    listed = client.get(PATH, params={"type_slug": slug}, headers=manager.headers)
    assert listed.status_code == 200
    assert [one["property_key"] for one in listed.json()] == ["stage"]

    schema = client.get("/api/ontology/schema", headers=manager.headers).json()
    mine = next(one for one in schema["types"] if one["slug"] == slug)
    assert mine["flows"][0]["property"] == "stage"
    assert mine["flows"][0]["initial"] == ["개발"]
    assert {"from": "양산", "to": "단종", "action": None} in mine["flows"][0]["steps"]


def test_정하는_토큰은_정의_범위가_있어야_한다(client: TestClient, admin: Signed) -> None:
    slug = _parts(client, admin)
    narrow = _token(client, admin)
    body = {"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]}
    refused = client.post(PATH, json=body, headers=narrow)
    assert refused.status_code == 403, refused.text
    # 미리 보기는 읽기다 — 읽기 범위로 된다.
    previewed = client.post(f"{PATH}/preview", json=body, headers=narrow)
    assert previewed.status_code == 200, previewed.text


# --- 경고만 ---------------------------------------------------------------------------------


def test_경고만은_받되_답과_기록에_남긴다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    _flow(client, admin, slug)

    # 처음 값(개발)으로 만들면 기록이 없다 — 만든 때 · 처음 값은 객체가 안다.
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert bolt["flow_warnings"] == []
    assert _changes(db, bolt["id"]) == []

    # 처음 값이 아닌 값으로 만들면 받되 알린다.
    nut = _make_object(client, manager, slug, label="너트", properties={"stage": "양산"})
    assert [one["kind"] for one in nut["flow_warnings"]] == ["not_initial"]
    assert "처음 값은 개발" in nut["flow_warnings"][0]["message"]
    made = _changes(db, nut["id"])
    assert [(one.path, one.on_flow, one.kind) for one in made] == [
        ("create", False, "not_initial")
    ]

    # 흐름 안 — 답에 경고가 없고, 기록은 흐름 안으로 남는다(머문 날의 근거).
    moved = _set(client, manager, slug, bolt["id"], "시험")
    assert moved.status_code == 200, moved.text
    assert moved.json()["flow_warnings"] == []
    # 흐름 밖(시험 → 단종) — 받되 알린다.
    skipped = _set(client, manager, slug, bolt["id"], "단종")
    assert skipped.status_code == 200, skipped.text
    warned = skipped.json()["flow_warnings"]
    assert [one["kind"] for one in warned] == ["not_in_flow"]
    assert warned[0]["mode"] == "warn"
    assert "갈 수 있는 값: 양산 · 개발" in warned[0]["message"]
    # 비우기도 흐름 밖이다.
    cleared = _set(client, manager, slug, bolt["id"], None)
    assert [one["kind"] for one in cleared.json()["flow_warnings"]] == ["cleared"]

    rows = _changes(db, bolt["id"])
    assert [(one.from_value, one.to_value, one.on_flow, one.path) for one in rows] == [
        ("개발", "시험", True, "edit"),
        ("시험", "단종", False, "edit"),
        ("단종", None, False, "edit"),
    ]
    assert all(one.by_token is False for one in rows)
    assert rows[0].actor_label == "manager"


def test_옛_값은_빈_값처럼_처음_값으로만_나간다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """선택할 값에 없는 옛 값에서 못 나가게 하면 그 객체는 영영 옛 값에 남는다."""
    slug = _parts(client, admin)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(bolt["id"]))
        .values(properties={"stage": "옛단계"})
    )
    db.commit()
    flow = _flow(client, admin, slug, mode="block")

    first = _set(client, manager, slug, bolt["id"], "개발")
    assert first.status_code == 200, first.text
    assert first.json()["flow_warnings"] == []
    seen = client.get(f"{PATH}/objects/{bolt['id']}", headers=manager.headers).json()
    assert seen[0]["flow_id"] == flow["id"]
    assert seen[0]["current"] == "개발"
    assert [one["value"] for one in seen[0]["nexts"]] == ["시험"]
    assert seen[0]["recent"][0]["before"] == "옛단계"


# --- 막기 -----------------------------------------------------------------------------------


def test_막기는_거절하고_관리자는_화면에서_사유로_넘는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    _mode(client, admin, flow["id"], "block")

    refused = _set(client, manager, slug, bolt["id"], "양산")
    assert refused.status_code == 409, refused.text
    body = refused.json()["error"]
    assert body["code"] == code("FLOWS", 1)
    assert body["details"]["can_override"] is True
    assert body["details"]["changes"][0]["kind"] == "not_in_flow"
    assert "사유" in body["message"]

    # 처음 값이 아닌 만들기도 거절한다.
    made = client.post(
        f"/api/objects/{slug}",
        json={
            "label": "너트",
            "workspace_slug": manager.workspace,
            "properties": {"stage": "단종"},
        },
        headers=manager.headers,
    )
    assert made.status_code == 409
    assert made.json()["error"]["details"]["changes"][0]["kind"] == "not_initial"

    passed = _set(
        client,
        manager,
        slug,
        bolt["id"],
        "양산",
        flow_override_reason="고객 긴급 출하 — 시험 생략 승인",
    )
    assert passed.status_code == 200, passed.text
    assert passed.json()["flow_warnings"][0]["mode"] == "block"
    last = _changes(db, bolt["id"])[-1]
    assert (last.on_flow, last.override_reason) == (False, "고객 긴급 출하 — 시험 생략 승인")

    # 흐름 안이면 사유가 없어도 된다.
    assert _set(client, manager, slug, bolt["id"], "단종").status_code == 200


def test_토큰은_사유가_있어도_막기를_못_넘는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """AI 가 흐름을 넘는 길이 없어야 흐름이 뜻을 가진다."""
    slug = _parts(client, admin)
    _flow(client, admin, slug, mode="block")
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    pat = _token(client, manager)

    refused = _set(client, pat, slug, bolt["id"], "양산", flow_override_reason="AI 판단")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"]["can_override"] is False
    assert "사유" not in refused.json()["error"]["message"]

    ok = _set(client, pat, slug, bolt["id"], "시험")
    assert ok.status_code == 200, ok.text
    last = _changes(db, bolt["id"])[-1]
    assert (last.path, last.by_token, last.on_flow) == ("edit", True, True)


def test_만들기는_관리자_사유로도_막기를_넘지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """ADR 0121 §2 — 넘는 자리는 수정 하나뿐이다. 만들기는 처음 값으로 만든 뒤 수정에서
    사유를 적는다. 사유 칸이 없는 만들기 창에 「화면에서 사유를 적고」 라고 안내하지도
    않는다(2026-12-19 점검 H6 — 로그인 세션으로 API 를 직접 부르면 사유 한 줄로 처음 값
    규칙을 건너뛰었다)."""
    slug = _parts(client, admin)
    _flow(client, admin, slug, mode="block")
    body = {
        "label": "너트",
        "workspace_slug": manager.workspace,
        "properties": {"stage": "양산"},
    }
    for who in (manager, admin):
        for extra in ({"flow_override_reason": "고객 긴급 출하"}, {}):
            made = client.post(
                f"/api/objects/{slug}", json={**body, **extra}, headers=who.headers
            )
            assert made.status_code == 409, made.text
            error = made.json()["error"]
            assert error["code"] == code("FLOWS", 1)
            assert error["details"]["can_override"] is False
            assert error["details"]["changes"][0]["kind"] == "not_initial"
            assert "사유" not in error["message"]
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    made_count = db.scalar(
        select(func.count())
        .select_from(ObjectInstance)
        .where(ObjectInstance.type_id == type_id)
    )
    db.rollback()
    assert made_count == 0

    # 처음 값으로 만든 뒤 수정에서는 관리자가 사유로 넘는다.
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    passed = _set(
        client, manager, slug, bolt["id"], "양산", flow_override_reason="고객 긴급 출하"
    )
    assert passed.status_code == 200, passed.text


def test_만들기의_멱등_지문은_사유_칸을_보지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """만들기는 사유를 쓰지 않는다 — 사유만 다른 두 만들기는 같은 만들기다(H6)."""
    slug = _parts(client, admin)
    _flow(client, admin, slug)
    headers = {**manager.headers, "Idempotency-Key": f"flow-{uuid.uuid4().hex}"}
    body = {
        "label": "너트",
        "workspace_slug": manager.workspace,
        "properties": {"stage": "개발"},
    }
    first = client.post(
        f"/api/objects/{slug}", json={**body, "flow_override_reason": "x"}, headers=headers
    )
    assert first.status_code == 201, first.text
    again = client.post(f"/api/objects/{slug}", json=body, headers=headers)
    assert again.status_code == 201, again.text
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["id"] == first.json()["id"]


# --- 일괄 수정 · 되돌리기 · 가져오기 ------------------------------------------------------


def _bulk(
    client: TestClient, who: Signed, slug: str, ids: list[str], value: str, *, apply: bool
) -> dict[str, Any]:
    got = client.post(
        f"/api/objects/{slug}/bulk-edit",
        json={"ids": ids, "field": "properties.stage", "value": value, "apply": apply},
        headers=who.headers,
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_일괄_수정은_막기면_그_줄이_오류_경고만이면_줄에_적는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    ids = [
        _make_object(client, manager, slug, label=f"볼트 {n}", properties={"stage": "개발"})[
            "id"
        ]
        for n in range(2)
    ]

    warned = _bulk(client, manager, slug, ids, "양산", apply=False)
    assert [one["action"] for one in warned["rows"]] == ["change", "change"]
    assert "상태 흐름 밖" in warned["rows"][0]["message"]

    _mode(client, admin, flow["id"], "block")
    blocked = _bulk(client, manager, slug, ids, "양산", apply=True)
    assert blocked["applied"] is False
    assert [one["action"] for one in blocked["rows"]] == ["error", "error"]
    assert "상태 흐름에 없습니다" in blocked["rows"][0]["message"]

    done = _bulk(client, manager, slug, ids, "시험", apply=True)
    assert done["applied"] is True
    assert [(one.path, one.on_flow) for one in _changes(db, ids[0])] == [("bulk_edit", True)]

    # 되돌리기(시험 → 개발)는 막기에서도 된다 — 흐름에 없는 걸음이어도 적기만 한다.
    client.patch(
        f"{PATH}/{flow['id']}",
        json={"steps": [one for one in STEPS if one["to"] != "개발"]},
        headers=admin.headers,
    )
    undone = client.post(
        f"/api/objects/{slug}/bulk-edit/{done['batch_id']}/undo",
        json={"apply": True},
        headers=manager.headers,
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["applied"] is True
    last = _changes(db, ids[0])[-1]
    assert (last.from_value, last.to_value, last.path, last.on_flow) == (
        "시험",
        "개발",
        "revert",
        False,
    )


def test_이력_되돌리기는_막지_않고_적는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    _flow(client, admin, slug, mode="block", steps=STEPS[:3])
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200
    history = client.get(f"/api/objects/{slug}/{bolt['id']}/history", headers=manager.headers)
    first = history.json()[-1]

    restored = client.post(
        f"/api/objects/{slug}/{bolt['id']}/restore",
        json={"entry_id": first["id"]},
        headers=manager.headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["properties"]["stage"] == "개발"
    last = _changes(db, bolt["id"])[-1]
    assert (last.path, last.on_flow, last.kind) == ("revert", False, "not_in_flow")


def test_파일_가져오기는_막지_않고_적는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """원천이 정본이다 — 막으면 동기화가 멈춘다."""
    slug = _parts(client, admin)
    _flow(client, admin, slug, mode="block")
    bolt = _make_object(
        client, manager, slug, key="P-1", label="볼트", properties={"stage": "개발"}
    )
    done = client.post(
        f"/api/objects/{slug}/import-rows",
        json={
            "rows": [
                {"key": "P-1", "label": "볼트", "stage": "단종"},
                {"key": "P-2", "label": "너트", "stage": "양산"},
            ],
            "workspace_slug": manager.workspace,
            "apply": True,
        },
        headers=manager.headers,
    ).json()
    assert done["applied"] is True, done
    last = _changes(db, bolt["id"])[-1]
    assert (last.from_value, last.to_value, last.path, last.on_flow) == (
        "개발",
        "단종",
        "import",
        False,
    )
    nut = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.key == "P-2",
            ObjectInstance.type_id
            == db.scalar(select(StateFlow.type_id).where(StateFlow.id == last.flow_id)),
        )
    )
    assert nut is not None
    made = _changes(db, str(nut.id))
    assert [(one.path, one.kind) for one in made] == [("import", "not_initial")]


# --- 미리 보기 · 데이터 품질 · 머문 날 ---------------------------------------------------


def test_미리_보기는_지난_수정에_흐름을_대어_본다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """막기로 바꾸면 무엇이 깨지나 — 사람 · AI 의 수정 중 흐름 밖이었던 것과 그 토큰."""
    slug = _parts(client, admin)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    nut = _make_object(client, manager, slug, label="너트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "양산").status_code == 200
    assert _set(client, _token(client, manager), slug, nut["id"], "단종").status_code == 200
    assert _set(client, manager, slug, nut["id"], None).status_code == 200

    got = client.post(
        f"{PATH}/preview",
        json={"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    impact = got.json()["impact"]
    assert (impact["total"], impact["off"], impact["blocked"]) == (3, 3, 3)
    paths = {(one["path"], one["by_token"]): one["count"] for one in impact["paths"]}
    assert paths == {("edit", False): 2, ("edit", True): 1}
    assert [one["count"] for one in impact["tokens"]] == [1]
    assert {one["kind"] for one in impact["samples"]} == {"not_in_flow", "cleared"}
    assert got.json()["flow"]["id"] is None


def test_미리_보기는_값_이름_변경을_사람의_수정으로_세지_않는다(
    client: TestClient, admin: Signed, manager: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """값 이름 변경은 객체마다 수정 기록을 남기지만 상태가 바뀐 것이 아니다 — 세면 옛 이름이 빈
    값처럼 판정되어 「막기였다면 거절됐을 것」 이 부풀고, 최근 기록의 상한을 다 채운다. 그 전
    기록의 옛 이름은 지금 이름으로 대어 본다(2026-12-19 점검 H7)."""
    monkeypatch.setattr(flow_services, "IMPACT_ROWS", 3)
    slug = _parts(client, admin)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    nut = _make_object(client, manager, slug, label="너트", properties={"stage": "시험"})
    for n in range(4):
        _make_object(client, manager, slug, label=f"와셔 {n}", properties={"stage": "시험"})
    # 이름 변경 전의 사람의 수정 — 흐름 안(개발 → 시험)과 흐름 밖(시험 → 단종).
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200
    assert _set(client, manager, slug, nut["id"], "단종").status_code == 200
    renamed = client.post(
        f"/api/ontology/types/{slug}/properties/stage/rename-option",
        json={"from": "시험", "to": "검증", "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    # 볼트 + 와셔 넷 — 미리 보기가 읽는 최근 기록의 상한(3)보다 많다.
    assert renamed.json()["objects_with_value"] == 5

    got = client.post(
        f"{PATH}/preview",
        json={
            "type_slug": slug,
            "property_key": "stage",
            "steps": [
                {"from": "개발", "to": "검증"},
                {"from": "검증", "to": "양산"},
                {"from": "양산", "to": "단종"},
                {"from": "검증", "to": "개발"},
            ],
            "initial": ["개발"],
            "mode": "block",
        },
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    impact = got.json()["impact"]
    assert (impact["total"], impact["off"], impact["blocked"]) == (2, 1, 1)
    assert impact["complete"] is True
    assert [(one["before"], one["after"], one["kind"]) for one in impact["samples"]] == [
        ("검증", "단종", "not_in_flow")
    ]
    assert "값 이름 변경" in impact["note"]
    assert "시험 → 검증" in impact["note"]


def test_미리_보기는_종류_변경을_사람의_수정으로_세지_않는다(
    client: TestClient, admin: Signed, manager: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """종류 변경도 객체마다 수정 기록을 남긴다 — 상태가 바뀐 것이 아니라 세지 않는다(H7). 그
    **앞의** 기록도 세지 않는다 — 그때는 글 칸이라 흐름이 있을 수 없었고 값도 지금과 다른
    종류다. 옛 값 그대로 대면 글 칸일 때의 「dev → test」(지금 말로 개발 → 시험, 흐름 안)가
    처음 값이 아니라서 막혔을 것으로 세어졌다. 뺀 수는 말로 알리고, 빼는 것은 최근 기록의
    상한 앞에서 한다."""
    monkeypatch.setattr(flow_services, "IMPACT_ROWS", 3)
    slug = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, slug, key="stage", label="단계", data_type="text")
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "dev"})
    washers = [
        _make_object(client, manager, slug, label=f"와셔 {n}", properties={"stage": "dev"})
        for n in range(4)
    ]
    # 글 칸일 때의 사람의 수정 셋 — 지금 말로는 개발 → 시험(흐름 안)이다. 종류 변경 뒤의 기록
    # 하나와 합치면 최근 기록의 상한(3)을 넘는다.
    for one in (bolt, washers[0], washers[1]):
        assert _set(client, manager, slug, one["id"], "test").status_code == 200
    retyped = client.post(
        f"/api/ontology/types/{slug}/properties/stage/retype",
        json={
            "data_type": "enum",
            "enum_options": STAGES,
            "mapping": {"dev": "개발", "test": "시험"},
            "apply": True,
        },
        headers=admin.headers,
    )
    assert retyped.status_code == 200, retyped.text
    assert retyped.json()["applied"] is True, retyped.text
    # 종류 변경 뒤의 사람의 수정 — 흐름 안(시험 → 양산)이고, 이것은 센다.
    assert _set(client, manager, slug, bolt["id"], "양산").status_code == 200

    got = client.post(
        f"{PATH}/preview",
        json={"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    impact = got.json()["impact"]
    assert (impact["total"], impact["off"], impact["blocked"]) == (1, 0, 0), impact
    assert impact["samples"] == []
    assert impact["complete"] is True
    assert "종류 변경으로 바뀐 값은 상태 변경이 아니라 세지 않았고" in impact["note"]
    assert "그 앞의 기록은 종류가 바뀌기 전의 값이라 세지 않았습니다(3건)" in impact["note"]


def test_미리_보기는_승격했다_선택으로_되돌린_속성의_마지막_종류_변경_앞을_세지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """선택 → 코드표 승격(참조) → 종류 변경(선택)으로 되돌린 속성 — 빼는 것은 **마지막** 종류
    변경의 앞이다. 참조였던 동안의 값(코드표 객체의 id)을 지금 흐름에 대면 처음 값이 아닌
    것으로 세어지고, 승격 앞의 값도 되돌리며 이름이 바뀌었을 수 있다(H7 검토). 되돌린 뒤의
    수정은 센다."""
    slug = _parts(client, admin)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    nut = _make_object(client, manager, slug, label="너트", properties={"stage": "개발"})
    # 승격 앞의 사람의 수정 — 지금 흐름이면 흐름 밖(개발 → 단종)이다.
    assert _set(client, manager, slug, bolt["id"], "단종").status_code == 200
    promoted = client.post(
        f"/api/ontology/types/{slug}/properties/stage/promote",
        json={"new_slug": f"stage_{slug[-6:]}", "new_label": "단계표", "apply": True},
        headers=admin.headers,
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["applied"] is True, promoted.text
    ids = {one["value"]: one["object_id"] for one in promoted.json()["options"]}
    # 참조였던 동안의 사람의 수정 — 값이 코드표 객체의 id 다.
    assert _set(client, manager, slug, nut["id"], ids["양산"]).status_code == 200
    retyped = client.post(
        f"/api/ontology/types/{slug}/properties/stage/retype",
        json={"data_type": "enum", "enum_options": STAGES, "apply": True},
        headers=admin.headers,
    )
    assert retyped.status_code == 200, retyped.text
    assert retyped.json()["applied"] is True, retyped.text
    # 되돌린 뒤의 사람의 수정 — 흐름 밖(단종 → 개발)이고, 이것은 센다.
    assert _set(client, manager, slug, bolt["id"], "개발").status_code == 200

    got = client.post(
        f"{PATH}/preview",
        json={"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    impact = got.json()["impact"]
    assert (impact["total"], impact["off"], impact["blocked"]) == (1, 1, 1), impact
    assert [(one["before"], one["after"], one["kind"]) for one in impact["samples"]] == [
        ("단종", "개발", "not_in_flow")
    ]
    assert (
        "종류 변경 · 코드표 승격으로 바뀐 값은 상태 변경이 아니라 세지 않았고"
        in impact["note"]
    )
    assert (
        "마지막 종류 변경 앞의 기록은 종류가 바뀌기 전의 값이라 세지 않았습니다(2건)"
        in impact["note"]
    )


def test_미리_보기는_코드표_승격의_기록도_세지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """코드표 승격도 값을 코드표 객체의 id 로 바꾸는 기록을 객체마다 남긴다 — 선택으로 되돌린
    속성에 흐름을 정하면 그 기록이 흐름 밖 수정으로 세어졌다(H7). 승격한 칸에는 흐름을 둘 수
    없어 승격 기록은 직접 남긴다(`codebook.promote` 의 사유 그대로)."""
    slug = _parts(client, admin)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "시험"})
    db.add(
        AuditEntry(
            action="object.update",
            actor_label="admin",
            target_table="objects",
            target_id=uuid.UUID(bolt["id"]),
            target_label=f"{slug}:볼트",
            changes={
                "properties": {
                    "before": {"stage": "시험"},
                    "after": {"stage": str(uuid.uuid4())},
                }
            },
            reason="「단계」 을 코드표 단계표(으)로 승격",
            request_id="flows-promote",
        )
    )
    db.commit()

    got = client.post(
        f"{PATH}/preview",
        json={"type_slug": slug, "property_key": "stage", "steps": STEPS, "initial": ["개발"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    impact = got.json()["impact"]
    assert (impact["total"], impact["off"], impact["blocked"]) == (0, 0, 0)


def test_막기로_바꾸기_전_미리_보기도_상한을_넘으면_말한다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """경고만으로 둔 뒤의 변경이 상한을 넘으면 — 최근 것만 센 수가 온전한 수처럼 보이지 않게
    새 흐름의 미리 보기처럼 말한다(H7)."""
    monkeypatch.setattr(flow_services, "IMPACT_ROWS", 2)
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    db.execute(
        update(StateFlow)
        .where(StateFlow.id == uuid.UUID(flow["id"]))
        .values(mode_since=datetime.now(UTC) - timedelta(days=1))
    )
    db.commit()
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    for value in ("시험", "단종", "양산"):
        assert _set(client, manager, slug, bolt["id"], value).status_code == 200

    got = client.get(f"{PATH}/{flow['id']}/impact", headers=admin.headers)
    assert got.status_code == 200, got.text
    impact = got.json()
    assert impact["total"] == 2
    assert impact["complete"] is False
    assert "최근 2건" in impact["note"]


def test_데이터_품질과_머문_날(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200
    assert _set(client, manager, slug, bolt["id"], "단종").status_code == 200

    quality = client.get(f"{PATH}/quality", headers=manager.headers)
    assert quality.status_code == 200, quality.text
    mine = next(one for one in quality.json() if one["flow"]["id"] == flow["id"])
    assert (mine["changes"], mine["off"], mine["overrides"]) == (2, 1, 0)
    assert mine["paths"][0]["path"] == "edit"
    assert mine["paths"][0]["blocked"] is True

    off = client.get(f"{PATH}/{flow['id']}/changes", headers=manager.headers).json()
    assert [(one["before"], one["after"], one["kind_label"]) for one in off] == [
        ("시험", "단종", "흐름에 없음")
    ]

    # 머문 날 — 만든 때(10일 전) → 시험(7일 전) → 단종(2일 전).
    now = datetime.now(UTC)
    fid = uuid.UUID(flow["id"])
    db.execute(
        update(StateFlow).where(StateFlow.id == fid).values(created_at=now - timedelta(30))
    )
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(bolt["id"]))
        .values(created_at=now - timedelta(10))
    )
    rows = _changes(db, bolt["id"])
    db.execute(
        update(StateFlowChange)
        .where(StateFlowChange.id == rows[0].id)
        .values(at=now - timedelta(7))
    )
    db.execute(
        update(StateFlowChange)
        .where(StateFlowChange.id == rows[1].id)
        .values(at=now - timedelta(2))
    )
    db.commit()
    stays = {
        one["value"]: one
        for one in client.get(f"{PATH}/{flow['id']}/stays", headers=manager.headers).json()
    }
    assert (stays["개발"]["finished"], stays["개발"]["median_days"]) == (1, 3.0)
    assert (stays["시험"]["finished"], stays["시험"]["median_days"]) == (1, 5.0)
    assert stays["단종"]["staying"] == 1
    assert stays["양산"]["median_days"] is None


# --- 머문 날 — 볼 수 있는 객체로 · 1년 안의 기록으로 · 짧게 기억 -----------------------------


def _record(
    db: Session, flow_id: str, object_id: str, before: str | None, after: str, at: datetime
) -> None:
    """흐름의 기록 한 줄을 그때의 것으로 — 머문 날은 기록의 때로 센다."""
    db.add(
        StateFlowChange(
            flow_id=uuid.UUID(flow_id),
            object_id=uuid.UUID(object_id),
            from_value=before,
            to_value=after,
            on_flow=True,
            path="edit",
            at=at,
        )
    )


def _aged(db: Session, flow_id: str, days: int, objects: Mapping[str, int]) -> None:
    """흐름을 `days` 일 전에, 객체마다 그 날수 전에 만든 것으로."""
    now = datetime.now(UTC)
    db.execute(
        update(StateFlow)
        .where(StateFlow.id == uuid.UUID(flow_id))
        .values(created_at=now - timedelta(days))
    )
    for object_id, ago in objects.items():
        db.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == uuid.UUID(object_id))
            .values(created_at=now - timedelta(ago))
        )


def _stays(client: TestClient, who: Signed, flow_id: str) -> dict[str, dict[str, Any]]:
    got = client.get(f"{PATH}/{flow_id}/stays", headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["value"]: one for one in got.json()}


def _restrict(client: TestClient, admin: Signed, **body: Any) -> str:
    made = client.post("/api/ontology/view-restrictions", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _unrestrict(db: Session, rule_ids: Iterable[str]) -> None:
    db.execute(
        delete(ViewRestriction).where(
            ViewRestriction.id.in_([uuid.UUID(one) for one in rule_ids])
        )
    )
    db.commit()


class _Sent:
    """그동안 DB 로 보낸 문장과 값 — 앱과 시험이 같은 엔진을 쓴다."""

    def __init__(self, db: Session) -> None:
        self.engine = db.get_bind()
        self.seen: list[tuple[str, Any]] = []

    def __enter__(self) -> _Sent:
        event.listen(self.engine, "before_cursor_execute", self._heard)
        return self

    def __exit__(self, *_exc: object) -> None:
        event.remove(self.engine, "before_cursor_execute", self._heard)

    def _heard(
        self, _c: Any, _cur: Any, statement: str, params: Any, _ctx: Any, _many: bool
    ) -> None:
        self.seen.append((statement, params))

    def id_lists(self) -> list[Any]:
        """객체 id 를 목록으로 실은 값 — 볼 수 있는 객체를 파이썬으로 모아 보낸 자리."""
        out: list[Any] = []
        for _, params in self.seen:
            values = params.values() if isinstance(params, Mapping) else params or ()
            out.extend(
                one
                for one in values
                if isinstance(one, list | tuple) and any(isinstance(x, uuid.UUID) for x in one)
            )
        return out

    def stays_queries(self) -> list[str]:
        """머문 날을 센 질의 — 끝난 머묾(`percentile_cont`)과 지금 머무는 수(값으로 묶기)."""
        return [
            statement
            for statement, _ in self.seen
            if "percentile_cont" in statement
            or ("->>" in statement and "GROUP BY" in statement)
        ]


def test_머문_날은_부서_범위에서_그_사람이_볼_수_있는_객체로_센다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    manager: Signed,
    db: Session,
    department_scope: None,
) -> None:
    """`VIEW_SCOPE=department` 의 사람은 전역 + 내 부서 객체로 센다 — 먼저 센 모두 보는
    사람의 수를 받지 않는다. 볼 수 있는 객체 id 를 파이썬으로 모아 질의에 싣지도 않는다 —
    전에는 그 타입에서 볼 수 있는 id 를 상한 없이 목록으로 읽어 두 질의에 실었고, 200만 건
    사본에서 관리자 1.0초 · 이 사람 29.9초였다(2026-12-19 점검 L1)."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug, initial=[])
    far = _elsewhere(client, admin)
    made = [
        _make_object(client, manager, slug, label="볼트", properties={"stage": "시험"}),
        _make_object(
            client,
            admin,
            slug,
            label="너트",
            properties={"stage": "시험"},
            workspace_slug=None,
        ),
        _make_object(
            client, admin, slug, label="와셔", properties={"stage": "시험"}, workspace_slug=far
        ),
    ]
    _aged(db, flow["id"], 30, {one["id"]: 10 for one in made})
    now = datetime.now(UTC)
    for one in made:
        _record(db, flow["id"], one["id"], "개발", "시험", now - timedelta(7))
    db.commit()

    everyone = _stays(client, admin, flow["id"])
    assert (everyone["개발"]["finished"], everyone["개발"]["median_days"]) == (3, 3.0)
    assert everyone["시험"]["staying"] == 3
    with _Sent(db) as sent:
        mine = _stays(client, member, flow["id"])
    assert (mine["개발"]["finished"], mine["개발"]["median_days"]) == (2, 3.0)
    assert mine["시험"]["staying"] == 2
    assert sent.stays_queries(), "머문 날을 그 사람의 눈으로 새로 센다"
    assert sent.id_lists() == []


def test_머문_날은_열람_제한으로_가린_객체를_세지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """값 규칙에 걸린 객체는 그 사람의 수에서 빠진다. 다른 타입의 칸 규칙만 걸린 사람은 이
    타입의 객체를 모두 센다 — 그 사람도 객체 id 를 모아 싣지 않는다(전에는 다른 타입의 칸 규칙
    하나로 이 타입의 id 를 하나도 거르지 않고 모두 읽었다, 2026-12-19 점검 L1)."""
    # 규칙을 더한 뒤 곧바로 다시 센다 — 1분 기억을 끈다(기억은 아래 시험이 본다).
    monkeypatch.setattr(flow_services, "STAY_CACHE_SECONDS", 0.0)
    far = _elsewhere(client, admin)
    slug = _parts(client, admin)
    _make_property(
        client,
        admin,
        slug,
        key="grade",
        label="등급",
        data_type="enum",
        enum_options=["일반", "비밀"],
    )
    flow = _flow(client, admin, slug, initial=[])
    made = [
        _make_object(
            client,
            admin,
            slug,
            label=label,
            properties={"stage": "시험", "grade": grade},
            workspace_slug=None,
        )
        for label, grade in (("볼트", "일반"), ("너트", "비밀"))
    ]
    _aged(db, flow["id"], 30, {one["id"]: 10 for one in made})
    now = datetime.now(UTC)
    for one in made:
        _record(db, flow["id"], one["id"], "개발", "시험", now - timedelta(7))
    db.commit()
    other = _make_type(client, admin, label="구매")
    _make_property(client, admin, other, key="price", label="단가", data_type="number")
    rules = [
        _restrict(client, admin, type_slug=other, kind="field", key="price", workspaces=[far])
    ]
    try:
        with _Sent(db) as sent:
            plain = _stays(client, member, flow["id"])
        assert (plain["개발"]["finished"], plain["시험"]["staying"]) == (2, 2)
        assert sent.id_lists() == []

        rules.append(
            _restrict(
                client,
                admin,
                type_slug=slug,
                kind="row",
                key="grade",
                values=["비밀"],
                workspaces=[far],
            )
        )
        with _Sent(db) as sent:
            hidden = _stays(client, member, flow["id"])
        assert (hidden["개발"]["finished"], hidden["시험"]["staying"]) == (1, 1)
        assert sent.id_lists() == []
        # 시스템 관리자는 모두 본다.
        assert _stays(client, admin, flow["id"])["개발"]["finished"] == 2
    finally:
        _unrestrict(db, rules)


def _window_rows(db: Session, sent: _Sent) -> int:
    """머문 날 질의의 창 함수가 정렬한 줄 수 — 보낸 그 문장 · 그 값 그대로 EXPLAIN ANALYZE 한다
    (손으로 다시 쓴 질의를 재면 코드가 바뀌어도 시험이 모른다)."""
    found = [(one, params) for one, params in sent.seen if "row_number() OVER" in one]
    assert len(found) == 1, found
    statement, params = found[0]
    plan = (
        db.connection()
        .exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, params)
        .scalar()
    )
    if isinstance(plan, str):
        plan = json.loads(plan)
    assert isinstance(plan, list), plan
    rows: list[int] = []

    def walk(node: dict[str, Any]) -> None:
        if node.get("Node Type") == "WindowAgg":
            rows.append(int(node["Actual Rows"]))
        for one in node.get("Plans", []):
            walk(one)

    walk(plan[0]["Plan"])
    db.rollback()
    assert rows, plan
    return sum(rows)


def test_머문_날은_1년_안에_바뀐_객체의_기록만_정렬한다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """1년 안에 끝난 머묾은 1년 안에 바뀐 객체에만 있다 — 전에는 흐름의 기록 전부를 창 함수로
    정렬한 뒤에야 1년으로 걸러, 기록이 쌓일수록 누구에게나 느려졌다(2026-12-19 점검 L1). 1년
    전에 들어가 1년 안에 나온 머묾과, 흐름을 정한 뒤 만든 객체의 첫 값은 그대로 센다."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug, initial=[])
    old = _make_object(client, manager, slug, label="볼트", properties={"stage": "양산"})
    young = _make_object(client, manager, slug, label="너트", properties={"stage": "시험"})
    idle = _make_object(client, manager, slug, label="와셔", properties={"stage": "시험"})
    _aged(db, flow["id"], 730, {old["id"]: 700, young["id"]: 50, idle["id"]: 700})
    now = datetime.now(UTC)
    # 볼트 — 1년 전에 세 번 바뀌고 1년 안에 한 번: 1년 전에 들어간 「시험」 이 300일 머물렀다.
    _record(db, flow["id"], old["id"], "개발", "시험", now - timedelta(600))
    _record(db, flow["id"], old["id"], "시험", "개발", now - timedelta(500))
    _record(db, flow["id"], old["id"], "개발", "시험", now - timedelta(400))
    _record(db, flow["id"], old["id"], "시험", "양산", now - timedelta(100))
    # 너트 — 50일 전에 만들어 20일 전에 처음 바뀌었다: 첫 값 「개발」 이 30일 머물렀다.
    _record(db, flow["id"], young["id"], "개발", "시험", now - timedelta(20))
    # 와셔 — 1년 전에만 바뀌었다.
    _record(db, flow["id"], idle["id"], "개발", "시험", now - timedelta(650))
    _record(db, flow["id"], idle["id"], "시험", "개발", now - timedelta(450))
    _record(db, flow["id"], idle["id"], "개발", "시험", now - timedelta(420))
    db.commit()

    with _Sent(db) as sent:
        stays = _stays(client, manager, flow["id"])
    assert (stays["시험"]["finished"], stays["시험"]["median_days"]) == (1, 300.0)
    assert (stays["개발"]["finished"], stays["개발"]["median_days"]) == (1, 30.0)
    assert (stays["양산"]["finished"], stays["양산"]["staying"]) == (0, 1)
    assert stays["시험"]["staying"] == 2
    # 1년 안에 바뀐 볼트(4줄) · 너트(1줄)의 기록만 — 1년 안에 바뀌지 않은 와셔의 기록은
    # 정렬하지 않는다(전에는 8줄 전부).
    assert _window_rows(db, sent) == 5


def test_머문_날은_1분_동안_기억하고_모두_보는_사람끼리_함께_쓴다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    workspace: Workspace,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「지금 머무는 수」 는 그 타입의 객체 전부를 훑는다 — 여러 사람이 같은 흐름을 펼치거나 한
    사람이 접었다 펼 때마다 되풀이하지 않게, 센 수를 1분 동안 기억한다(2026-12-19 점검 L1).
    모두 보는 사람(`sees_everything` — 여기서는 시스템 관리자 둘)끼리는 같은 수를 쓴다."""
    second = _make_user(db, workspace, label="admin", is_system_admin=True, role="member")
    other = Signed(email=second.email, token=_login(client, second.email), workspace="")
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug, initial=[])
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "시험"})
    _aged(db, flow["id"], 30, {bolt["id"]: 10})
    now = datetime.now(UTC)
    _record(db, flow["id"], bolt["id"], "개발", "시험", now - timedelta(7))
    db.commit()
    assert _stays(client, admin, flow["id"])["개발"]["finished"] == 1

    nut = _make_object(client, manager, slug, label="너트", properties={"stage": "시험"})
    _aged(db, flow["id"], 30, {nut["id"]: 10})
    _record(db, flow["id"], nut["id"], "개발", "시험", now - timedelta(5))
    db.commit()
    with _Sent(db) as sent:
        again = _stays(client, other, flow["id"])
    assert (again["개발"]["finished"], again["시험"]["staying"]) == (1, 1)
    assert sent.stays_queries() == []

    # 1분이 지나면 다시 센다.
    monkeypatch.setattr(flow_services, "STAY_CACHE_SECONDS", 0.0)
    later = _stays(client, other, flow["id"])
    assert (later["개발"]["finished"], later["시험"]["staying"]) == (2, 2)


def test_머문_날은_값_이름을_바꾸면_기억한_수를_쓰지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """기억한 수는 흐름의 속성 키 · 선택할 값과 함께 기억한다 — 값 이름을 바꾸면 1분을 기다리지
    않고 새 이름으로 센다. 옛 이름으로 센 수를 그대로 쓰면 새 이름의 줄이 0으로 보인다."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200
    assert _stays(client, admin, flow["id"])["시험"]["staying"] == 1

    renamed = client.post(
        f"/api/ontology/types/{slug}/properties/stage/rename-option",
        json={"from": "시험", "to": "검증", "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    stays = _stays(client, admin, flow["id"])
    assert "시험" not in stays
    assert stays["검증"]["staying"] == 1


def test_못_보는_칸의_흐름은_그_사람에게_없다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """열람 제한(ADR 0112)으로 가린 칸의 흐름은 목록 · 스키마 · 객체 화면에서 빠진다."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    limited = client.post(
        "/api/ontology/view-restrictions",
        json={
            "type_slug": slug,
            "kind": "field",
            "key": "stage",
            "workspaces": [_elsewhere(client, admin)],
        },
        headers=admin.headers,
    )
    assert limited.status_code == 201, limited.text
    try:
        listed = client.get(PATH, params={"type_slug": slug}, headers=member.headers).json()
        assert listed == []
        assert client.get(f"{PATH}/{flow['id']}", headers=member.headers).status_code == 404
        schema = client.get("/api/ontology/schema", headers=member.headers).json()
        mine = next(one for one in schema["types"] if one["slug"] == slug)
        assert mine["flows"] == []
        assert client.get(PATH, params={"type_slug": slug}, headers=admin.headers).json()
    finally:
        db.execute(
            delete(ViewRestriction).where(
                ViewRestriction.id == uuid.UUID(limited.json()["id"])
            )
        )
        db.commit()


# --- 정의가 바뀔 때 -------------------------------------------------------------------------


def test_값_이름을_바꾸면_흐름과_기록도_따라간다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200

    renamed = client.post(
        f"/api/ontology/types/{slug}/properties/stage/rename-option",
        json={"from": "시험", "to": "검증", "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    got = client.get(f"{PATH}/{flow['id']}", headers=admin.headers).json()
    assert {"from": "개발", "to": "검증", "action": None} in got["steps"]
    assert all("시험" not in (one["from"], one["to"]) for one in got["steps"])
    assert _changes(db, bolt["id"])[-1].to_value == "검증"
    # 새 이름으로 흐름 안 걸음이 그대로 간다.
    moved = _set(client, manager, slug, bolt["id"], "양산")
    assert moved.json()["flow_warnings"] == []


def test_뺀_값의_걸음은_흐름에서도_빠진다(client: TestClient, admin: Signed) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    patched = client.patch(
        f"/api/ontology/types/{slug}/properties/stage",
        json={
            "key": "stage",
            "label": "단계",
            "data_type": "enum",
            "enum_options": ["개발", "시험", "양산"],
        },
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    got = client.get(f"{PATH}/{flow['id']}", headers=admin.headers).json()
    assert all("단종" not in (one["from"], one["to"]) for one in got["steps"])
    assert len(got["steps"]) == 3


def test_선택이_아니게_바꾸려면_흐름을_먼저_삭제한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """말없이 흐름을 지우면 쌓인 기록(흐름 밖 변경 · 머문 날)이 함께 사라진다."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)

    multi = client.patch(
        f"/api/ontology/types/{slug}/properties/stage",
        json={
            "key": "stage",
            "label": "단계",
            "data_type": "enum",
            "enum_options": STAGES,
            "multi": True,
        },
        headers=admin.headers,
    )
    assert multi.status_code == 409, multi.text
    assert multi.json()["error"]["code"] == code("ONTOLOGY", 124)

    retyped = client.post(
        f"/api/ontology/types/{slug}/properties/stage/retype",
        json={"data_type": "text"},
        headers=admin.headers,
    )
    assert retyped.status_code == 200, retyped.text
    assert any("상태 흐름" in one for one in retyped.json()["errors"])

    promoted = client.post(
        f"/api/ontology/types/{slug}/properties/stage/promote",
        json={"new_slug": f"stage_{uuid.uuid4().hex[:6]}", "new_label": "단계표"},
        headers=admin.headers,
    )
    assert promoted.status_code == 200, promoted.text
    assert any("상태 흐름" in one for one in promoted.json()["errors"])

    # 속성을 지우면 흐름도 함께 간다 — 미리 보기가 먼저 말한다.
    plan = client.get(
        "/api/ontology/delete-plan",
        params={"kind": "property", "slug": slug, "key": "stage"},
        headers=admin.headers,
    )
    assert plan.status_code == 200, plan.text
    assert any("상태 흐름" in one for one in plan.json()["removes"])
    gone = client.delete(f"/api/ontology/types/{slug}/properties/stage", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    db.expire_all()
    assert db.get(StateFlow, uuid.UUID(flow["id"])) is None


def test_흐름을_지우면_기록도_함께_간다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "양산").status_code == 200
    assert client.delete(f"{PATH}/{flow['id']}", headers=manager.headers).status_code == 403
    assert client.delete(f"{PATH}/{flow['id']}", headers=admin.headers).status_code == 204
    assert _changes(db, bolt["id"]) == []
    # 값은 그대로다.
    got = client.get(f"/api/objects/{slug}/{bolt['id']}", headers=manager.headers).json()
    assert got["object"]["properties"]["stage"] == "양산"


def test_흐름을_삭제하기_전에_함께_삭제되는_기록_수를_본다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """ADR 0121 §3 「흐름을 삭제하면 그 기록도 함께 지운다(삭제 확인에 그 수)」 — 전에는 그
    수를 감사 기록에만 적어, 확인 창은 몇 건이 사라지는지 말하지 못했다(2026-12-19 점검 H8).
    수는 가리지 않고 센다 — 삭제는 시스템 관리자의 일이고, 삭제가 지우는 것도 전부다."""
    slug = _parts(client, admin)
    flow = _flow(client, admin, slug)
    bolt = _make_object(client, manager, slug, label="볼트", properties={"stage": "개발"})
    assert _set(client, manager, slug, bolt["id"], "시험").status_code == 200
    assert _set(client, manager, slug, bolt["id"], "단종").status_code == 200
    url = f"{PATH}/{flow['id']}/delete-plan"

    assert client.get(url, headers=manager.headers).status_code == 403
    plan = client.get(url, headers=admin.headers)
    assert plan.status_code == 200, plan.text
    assert plan.json() == {"changes": 2, "off": 1}
    # 미리 보기는 아무것도 안 바꾼다 — 삭제의 감사 기록이 같은 수를 적는다.
    assert len(_changes(db, bolt["id"])) == 2
    assert client.delete(f"{PATH}/{flow['id']}", headers=admin.headers).status_code == 204
    logged = db.scalar(
        select(AuditEntry)
        .where(
            AuditEntry.action == "ontology.flow.delete",
            AuditEntry.target_id == uuid.UUID(flow["id"]),
        )
        .order_by(AuditEntry.seq.desc())
        .limit(1)
    )
    assert logged is not None and logged.changes["records"] == 2
    assert client.get(url, headers=admin.headers).status_code == 404
