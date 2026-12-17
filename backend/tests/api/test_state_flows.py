"""상태 흐름(ADR 0121 1단계) — 「이 속성은 이 걸음으로만 바뀐다」.

- 정하기는 시스템 관리자만(타입 정의의 일부). 값 하나를 고르는 선택 속성에만 둔다.
- **경고만**(기본): 흐름 밖 수정도 받고, 답의 `flow_warnings` 와 기록에 남긴다.
- **막기**: 사람 · AI 의 수정(만들기 · 수정 · 일괄 수정)은 409(FLOWS-0001)로 거절한다. 그
  객체의 관리자는 **화면에서** 사유를 적고 넘는다 — 토큰(AI · 스크립트)은 사유가 있어도 못
  넘는다.
- 그 밖의 길(되돌리기 · 파일 가져오기 · 묶음 · 데이터 소스 · 이관 · 병합)은 막지 않고
  적기만 한다 — 원천이 정본이고, 되돌리기를 막으면 잘못 넣은 것을 되돌릴 길이 없다.
- 흐름 안의 변경도 적는다 — 값마다 머문 날의 근거다.
- 정의가 바뀌면 흐름이 따라간다(값 이름 변경 · 뺀 값) — 선택이 아니게 바꾸는 일(여러 값 ·
  종류 변경 · 코드표 승격)은 흐름을 먼저 삭제해야 한다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.modules.flows.models import StateFlow, StateFlowChange
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ViewRestriction
from app.shared.errors import code
from tests.api.conftest import Signed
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
