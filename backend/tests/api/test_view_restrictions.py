"""온톨로지 기준 열람 제한(ADR 0112) — 타입 · 값 · 칸을 정한 부서만 본다.

- 규칙은 시스템 관리자만 만든다. 말이 안 되는 규칙(원 표 타입 · 참조 칸 · 이름에 쓰이는 칸 ·
  고를 수 없는 값 · 같은 규칙 둘)은 거절한다.
- 타입 · 값 규칙에 걸리면 그 객체는 「볼 수 없는 객체」 — 목록 · 상세 · 검색 · 사이드바에서
  빠진다. 소유 부서의 구성원은 자기 부서 객체를 늘 본다.
- 칸 규칙에 걸리면 그 칸은 「볼 수 없는 칸」 — 응답 · 이력에서 빠지고, 거르거나 묶거나 쓰지
  못한다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(같은 작업자 DB 의 다른 시험에 새지 않게).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.metrics import access as metric_access
from app.modules.metrics.models import MetricDef
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.semantic import services as semantic
from app.shared import viewlimits
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.finders import FINDERS, Finder, build_world
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _rule(client: TestClient, who: Signed, **body: Any) -> Any:
    return client.post("/api/ontology/view-restrictions", json=body, headers=who.headers)


def _made(client: TestClient, admin: Signed, **body: Any) -> dict[str, Any]:
    made = _rule(client, admin, **body)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _get(client: TestClient, who: Signed, url: str, **params: Any) -> Any:
    got = client.get(url, params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return got.json()


def _labels(client: TestClient, who: Signed, type_slug: str) -> set[str]:
    return {one["label"] for one in _get(client, who, f"/api/objects/{type_slug}")["items"]}


def test_규칙은_시스템_관리자만_만들고_말이_안_되는_규칙은_거절한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", title_template="{model}")
    _make_property(client, admin, part, key="model", label="모델", data_type="text")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(
        client,
        admin,
        part,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    vendor = _make_type(client, admin, label="공급사")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )

    refused = _rule(client, member, type_slug=part, kind="type", workspaces=[far])
    assert refused.status_code == 403

    def error(**body: Any) -> tuple[int, str]:
        got = _rule(client, admin, **body)
        return got.status_code, got.json()["error"]["code"]

    assert error(type_slug=part, kind="field", key="vendor", workspaces=[far]) == (
        422,
        code("ONTOLOGY", 120),
    ), "참조 칸은 다른 표에도 있어 칸 규칙으로 못 가린다"
    assert error(type_slug=part, kind="field", key="model", workspaces=[far]) == (
        409,
        code("ONTOLOGY", 121),
    ), "이름 틀에 쓰인 칸은 이름으로 새어 나간다"
    assert error(
        type_slug=part, kind="row", key="level", values=["대외 비"], workspaces=[far]
    ) == (422, code("ONTOLOGY", 119)), "고를 수 없는 값(오타)은 아무것도 안 가린다"
    assert error(type_slug=part, kind="row", key="price", values=["1"], workspaces=[far]) == (
        422,
        code("ONTOLOGY", 119),
    )
    assert error(type_slug=part, kind="type", workspaces=["no-such-team"]) == (
        422,
        code("ONTOLOGY", 119),
    )
    assert error(type_slug="user", kind="type", workspaces=[far])[0] in (404, 422)

    rule = _made(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])
    assert rule["kind_label"] == "칸" and rule["key_label"] == "단가"
    assert rule["workspaces"][0]["slug"] == far and rule["applies_to_me"] is False
    assert error(type_slug=part, kind="field", key="price", workspaces=[far]) == (
        409,
        code("ONTOLOGY", 122),
    )
    # 가린 칸을 이름 틀에 넣지 못한다 — 거꾸로도 같은 규칙.
    renamed = client.patch(
        f"/api/ontology/types/{part}",
        json={"title_template": "{price}"},
        headers=admin.headers,
    )
    assert renamed.status_code == 409
    assert renamed.json()["error"]["code"] == code("ONTOLOGY", 121)

    listed = _get(client, member, "/api/ontology/view-restrictions", type_slug=part)
    assert [one["applies_to_me"] for one in listed["items"]] == [True]

    mine = admin.workspace
    patched = client.patch(
        f"/api/ontology/view-restrictions/{rule['id']}",
        json={"workspaces": [far, mine], "note": "구매 계약"},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["note"] == "구매 계약"
    listed = _get(client, member, "/api/ontology/view-restrictions", type_slug=part)
    assert [one["applies_to_me"] for one in listed["items"]] == [False]

    gone = client.delete(
        f"/api/ontology/view-restrictions/{rule['id']}", headers=admin.headers
    )
    assert gone.status_code == 204
    assert (
        _get(client, member, "/api/ontology/view-restrictions", type_slug=part)["total"] == 0
    )


def test_타입_규칙은_그_타입의_객체를_가리고_소유_부서는_자기_것을_본다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    group = f"g_{tag}"
    assert (
        client.post(
            "/api/ontology/groups",
            json={"slug": group, "label": "인사"},
            headers=admin.headers,
        ).status_code
        == 201
    )
    review = _make_type(client, admin, label="인사 평가", nav_group_slug=group)
    hidden = _make_object(client, admin, review, label=f"평가{tag}", workspace_slug=None)
    mine = _make_object(
        client, admin, review, label=f"우리평가{tag}", workspace_slug=admin.workspace
    )

    assert _labels(client, member, review) == {f"평가{tag}", f"우리평가{tag}"}
    _made(client, admin, type_slug=review, kind="type", workspaces=[far])

    # 걸리는 사람 — 전역 객체는 사라지고, 자기 부서 것은 남는다.
    assert _labels(client, member, review) == {f"우리평가{tag}"}
    assert (
        client.get(f"/api/objects/{review}/{hidden['id']}", headers=member.headers).status_code
        == 404
    )
    found = {one["id"] for one in _get(client, member, "/api/search", q=f"평가{tag}")["items"]}
    assert found == {mine["id"]}, "검색에서도 가려진 것은 빠지고 자기 부서 것은 남는다"
    nav = _get(client, member, "/api/ontology/nav")
    assert review not in {item["slug"] for group_ in nav for item in group_["items"]}
    made = client.post(
        f"/api/objects/{review}",
        json={"label": "새 평가", "workspace_slug": member.workspace},
        headers=member.headers,
    )
    assert made.status_code == 403
    assert made.json()["error"]["code"] == code("OBJECTS", 171)

    # 시스템 관리자는 다 본다.
    assert _labels(client, admin, review) == {f"평가{tag}", f"우리평가{tag}"}
    assert mine["id"]


def test_값_규칙은_그_값의_객체만_가린다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    task = _make_type(client, admin, label="과제")
    _make_property(
        client,
        admin,
        task,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비", "극비"],
    )
    for name, level in (("열린", "공개"), ("빈", None), ("숨은", "대외비"), ("극비", "극비")):
        _make_object(
            client,
            admin,
            task,
            label=f"{name}{tag}",
            workspace_slug=None,
            properties={"level": level} if level else {},
        )
    _make_object(
        client,
        admin,
        task,
        label=f"우리숨은{tag}",
        workspace_slug=admin.workspace,
        properties={"level": "대외비"},
    )
    _made(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["대외비", "극비"],
        workspaces=[far],
    )

    assert _labels(client, member, task) == {f"열린{tag}", f"빈{tag}", f"우리숨은{tag}"}
    assert _get(client, member, f"/api/objects/{task}")["total"] == 3
    # 같은 판정을 읽어 둔 줄에(파이썬) — SQL 과 같은 답이다.
    limits = viewlimits.ViewLimits(
        rows=(viewlimits.RowLimit(uuid.uuid4(), "level", ("대외비",)),)
    )
    rule = limits.rows[0]
    assert limits.hides(rule.type_id, {"level": "대외비"}, None)
    assert limits.hides(rule.type_id, {"level": ["공개", "대외비"]}, None)
    assert not limits.hides(rule.type_id, {"level": "공개"}, None)
    assert not limits.hides(rule.type_id, {}, None)
    assert not limits.hides(uuid.uuid4(), {"level": "대외비"}, None)


def test_칸_규칙은_값을_빼고_거르기_묶기_쓰기를_막는다(
    client: TestClient, admin: Signed, member: Signed, manager: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="note", label="메모", data_type="text")
    made = _make_object(
        client,
        admin,
        part,
        label=f"부품{tag}",
        workspace_slug=admin.workspace,
        properties={"price": 1200, "note": "보통"},
    )
    _made(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])
    client.patch(
        f"/api/objects/{part}/{made['id']}",
        json={"properties": {"price": 1300, "note": "올림"}},
        headers=admin.headers,
    )

    detail = _get(client, manager, f"/api/objects/{part}/{made['id']}")
    assert detail["object"]["properties"] == {"note": "올림"}
    assert detail["object"]["hidden_properties"] == ["price"]
    assert "price" not in {one["key"] for one in detail["properties_schema"]}
    row = _get(client, member, f"/api/objects/{part}")["items"][0]
    assert "price" not in row["properties"] and row["hidden_properties"] == ["price"]
    # 관리자는 그대로 본다.
    assert (
        _get(client, admin, f"/api/objects/{part}/{made['id']}")["object"]["properties"][
            "price"
        ]
        == 1300
    )

    # 이력 — 가린 칸은 바뀐 칸에서도, 그 시점의 값에서도 빠진다.
    for entry in _get(client, member, f"/api/objects/{part}/{made['id']}/history"):
        assert "properties.price" not in (entry.get("changes") or {})
        assert "price" not in ((entry.get("snapshot") or {}).get("properties") or {})

    # 거르기 · 묶기는 「볼 수 없는 칸」 으로 거절한다.
    for params in (
        {"f.price.gt": "1"},
        {"p.price": "1300"},
    ):
        got = client.get(f"/api/objects/{part}", params=params, headers=member.headers)
        assert got.status_code == 403, (params, got.text)
        assert got.json()["error"]["code"] == code("OBJECTS", 172)
    summary = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "status", "metric_field": "properties.price", "metric": "sum"},
        headers=member.headers,
    )
    assert summary.status_code == 403, summary.text
    assert summary.json()["error"]["code"] == code("OBJECTS", 172)
    assert (
        client.get(
            f"/api/objects/{part}", params={"f.note.eq": "올림"}, headers=member.headers
        ).status_code
        == 200
    )

    # 쓰기 — 가린 칸에 보내면 403, 안 보낸 가린 값은 그대로 남는다.
    wrote = client.patch(
        f"/api/objects/{part}/{made['id']}",
        json={"properties": {"price": 1}},
        headers=manager.headers,
    )
    assert wrote.status_code == 403
    assert wrote.json()["error"]["code"] == code("OBJECTS", 173)
    kept = client.patch(
        f"/api/objects/{part}/{made['id']}",
        json={"properties": {"note": "다시"}},
        headers=manager.headers,
    )
    assert kept.status_code == 200, kept.text
    assert _get(client, admin, f"/api/objects/{part}/{made['id']}")["object"][
        "properties"
    ] == {
        "price": 1300,
        "note": "다시",
    }
    created = client.post(
        f"/api/objects/{part}",
        json={
            "label": "새 부품",
            "workspace_slug": manager.workspace,
            "properties": {"price": 5},
        },
        headers=manager.headers,
    )
    assert created.status_code == 403
    imported = client.post(
        f"/api/objects/{part}/import-rows",
        json={
            "rows": [{"label": "파일 부품", "price": 9}],
            "workspace_slug": manager.workspace,
        },
        headers=manager.headers,
    )
    body = imported.json()
    assert imported.status_code in (200, 422), imported.text
    assert any("볼 수 없는 칸" in one for one in body.get("errors") or []), body


def test_가려진_칸은_뜻으로_찾기의_재료에서_누구에게나_빠진다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    far = _elsewhere(client, admin)
    customer = _make_type(client, admin, label="고객")
    _make_property(client, admin, customer, key="phone", label="전화번호", data_type="text")
    _make_property(client, admin, customer, key="memo", label="메모", data_type="text")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == customer))
    assert type_id is not None
    keys = {one.key for one in semantic.readable_defs(db, type_id)}
    assert {"phone", "memo"} <= keys
    _made(client, admin, type_slug=customer, kind="field", key="phone", workspaces=[far])
    keys = {one.key for one in semantic.readable_defs(db, type_id)}
    assert "phone" not in keys and "memo" in keys


def test_지표는_원천이_가려졌거나_가려진_칸을_쓰면_그_사람에게_없다() -> None:
    source = uuid.uuid4()
    metric = MetricDef(
        slug="m",
        label="단가 합",
        source_type_id=source,
        spec={"value": {"fn": "sum", "field": "properties.price"}, "dims": ["status"]},
    )
    counted = MetricDef(slug="c", label="수", source_type_id=source, spec={"dims": ["status"]})
    assert not metric_access.blocked(viewlimits.NONE, metric)
    masked = viewlimits.ViewLimits(masked={source: frozenset({"price"})})
    assert metric_access.blocked(masked, metric)
    assert not metric_access.blocked(masked, counted), "가려진 칸을 안 쓰는 지표는 그대로"
    assert metric_access.blocked(
        viewlimits.ViewLimits(hidden_types=frozenset({source})), counted
    )
    rows = viewlimits.ViewLimits(rows=(viewlimits.RowLimit(source, "level", ("대외비",)),))
    assert metric_access.blocked(rows, counted), "값 규칙이 걸린 원천의 칸은 전부를 센 것이다"


@pytest.mark.parametrize("finder", FINDERS, ids=lambda one: one.name)
def test_찾기_길마다_값_규칙에_가려진_객체가_안_나온다(
    client: TestClient, admin: Signed, member: Signed, finder: Finder
) -> None:
    """부서 범위와 같은 찾기 길 목록(`tests/api/finders.py`)을 값 규칙으로 — 판정이 둘이라 새
    길이 하나만 빠뜨려도 샌다(ADR 0113). 조회는 넓은 설치(누구나 모든 부서)다."""
    far = _elsewhere(client, admin)
    world = build_world(client, admin, hidden_workspace=far, hidden_level="대외비")
    _made(
        client,
        admin,
        type_slug=world.type_slug,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    mine = finder.call(client, member.headers, world)
    assert mine.status_code == 200, mine.text
    assert world.leaked(mine.text) == [], f"{finder.name} 이 가려진 객체를 냈다"
    if finder.admin_sees:
        theirs = finder.call(client, admin.headers, world)
        assert theirs.status_code == 200, theirs.text
        assert world.leaked(theirs.text), (
            f"{finder.name} 이 숨은 객체를 찾지 못한다 — 시험이 빈다"
        )
