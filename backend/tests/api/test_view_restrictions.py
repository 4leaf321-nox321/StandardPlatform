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
from sqlalchemy import delete, event, select, update
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.modules.metrics import access as metric_access
from app.modules.metrics.models import MetricDef
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef, ViewRestriction
from app.modules.semantic import services as semantic
from app.shared import viewlimits
from app.shared.errors import code
from tests.api.conftest import PASSWORD, Signed
from tests.api.finders import FINDERS, Finder, build_world
from tests.api.test_interfaces import _make_interface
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


def test_가려진_타입의_목록_답은_0건의_까닭을_싣는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """타입 규칙에 걸린 사람의 목록 답이 「가려진 타입」 을 말한다 — 싣지 않던 때는 화면이
    「아직 아무것도 없습니다」 와 「생성」 을 보였고, 가려진 사람은 빈 타입으로 읽고
    만들려다 403(OBJECTS-0171)을 받았다(2026-12-19 점검). 인터페이스 목록은 가려진 구현
    타입을 말한다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    shared = _make_interface(client, admin, base="risky")
    risk = _make_type(client, admin, label="잠재 리스크", interface_slugs=[shared])
    issue = _make_type(client, admin, label="이슈", interface_slugs=[shared])
    _make_object(client, admin, risk, label=f"리스크{tag}", workspace_slug=None)
    assert _get(client, member, f"/api/objects/{risk}")["restricted_types"] == []

    _made(client, admin, type_slug=risk, kind="type", workspaces=[far])

    page = _get(client, member, f"/api/objects/{risk}")
    assert page["total"] == 0 and page["restricted_types"] == [risk]
    assert _get(client, admin, f"/api/objects/{risk}")["restricted_types"] == []
    assert _get(client, member, f"/api/objects/{issue}")["restricted_types"] == []
    # 소유 부서 예외로 내 부서 것이 보여도 가려진 타입이다 — 추가는 여전히 거절된다.
    _make_object(client, admin, risk, label=f"우리리스크{tag}", workspace_slug=admin.workspace)
    page = _get(client, member, f"/api/objects/{risk}")
    assert page["total"] == 1 and page["restricted_types"] == [risk]
    # 인터페이스 목록 — 다른 구현 타입으로 좁혀도 가려진 구현 타입을 말한다(화면의 표시).
    assert _get(client, member, f"/api/objects/{shared}")["restricted_types"] == [risk]
    narrowed = _get(client, member, f"/api/objects/{shared}", types=issue)
    assert narrowed["restricted_types"] == [risk]


def test_로그인_정보가_모든_것을_보는지_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """화면은 이 값이 거짓이면 전부를 보고 미리 센 것(밤 그래프 계산)을 부르지 않는다 — 늘 403
    이라 객체 상세마다 요청 하나와 콘솔 오류가 쌓였다(2026-12-19 점검). 그래프 계산의 문과 같은
    판정이다 — 칸 규칙 하나만 걸려도 거짓이다."""
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    probe = f"/api/graph/calc/object/{uuid.uuid4()}"

    assert _get(client, member, "/api/auth/me")["sees_everything"] is True
    assert client.get(probe, headers=member.headers).status_code == 200

    _made(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])

    assert _get(client, member, "/api/auth/me")["sees_everything"] is False
    signed = client.post("/api/auth/login", json={"email": member.email, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    assert signed.json()["user"]["sees_everything"] is False
    assert client.get(probe, headers=member.headers).status_code == 403
    assert _get(client, admin, "/api/auth/me")["sees_everything"] is True


def test_부서로_좁힌_설치의_구성원은_모든_것을_보지_않는다(
    client: TestClient, admin: Signed, member: Signed, department_scope: None
) -> None:
    assert _get(client, member, "/api/auth/me")["sees_everything"] is False
    assert _get(client, admin, "/api/auth/me")["sees_everything"] is True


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


def test_선택지에서_뺀_값이_남은_값_규칙도_그대로_수정한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """속성 수정으로 선택지에서 뺀 값은 그 값을 가진 객체에 옛 값으로 남아(ADR 0121) 규칙이
    계속 가린다. 그 값이 든 규칙을 그대로 저장할 수 있어야 한다 — 거절하던 때는 화면이 그
    값을 걸러 보내야만 저장됐고, 그때 규칙이 말없이 좁아져 극비 과제가 모두에게 보였다. 새로
    적는 값은 여전히 지금 선택지로 본다(오타는 아무것도 안 가린다)."""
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
    for name, level in (("열린", "공개"), ("숨은", "대외비"), ("극비", "극비")):
        _make_object(
            client,
            admin,
            task,
            label=f"{name}{tag}",
            workspace_slug=None,
            properties={"level": level},
        )
    rule = _made(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["대외비", "극비"],
        workspaces=[far],
    )
    narrowed_options = client.patch(
        f"/api/ontology/types/{task}/properties/level",
        json={
            "key": "level",
            "label": "보안등급",
            "data_type": "enum",
            "enum_options": ["공개", "대외비"],
        },
        headers=admin.headers,
    )
    assert narrowed_options.status_code == 200, narrowed_options.text
    assert _labels(client, member, task) == {f"열린{tag}"}, (
        "극비 과제는 옛 값으로 남아 가려진다"
    )

    url = f"/api/ontology/view-restrictions/{rule['id']}"
    kept = client.patch(
        url, json={"values": ["대외비", "극비"], "note": "보안 과제"}, headers=admin.headers
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["values"] == ["대외비", "극비"]
    assert _labels(client, member, task) == {f"열린{tag}"}

    typo = client.patch(
        url, json={"values": ["대외비", "극비", "극 비"]}, headers=admin.headers
    )
    assert typo.status_code == 422, typo.text
    assert typo.json()["error"]["code"] == code("ONTOLOGY", 119)

    # 사람이 직접 빼면 그때 빠진다 — 극비 과제가 보인다.
    dropped = client.patch(url, json={"values": ["대외비"]}, headers=admin.headers)
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["values"] == ["대외비"]
    assert _labels(client, member, task) == {f"열린{tag}", f"극비{tag}"}
    # 한 번 뺀 옛 값은 새로 적는 값이다 — 새 규칙처럼 지금 선택지로 본다.
    again = client.patch(url, json={"values": ["대외비", "극비"]}, headers=admin.headers)
    assert again.status_code == 422, again.text
    fresh = _rule(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["극비"],
        workspaces=[far],
    )
    assert fresh.status_code == 422, fresh.text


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


def test_가린_칸을_세부_기준으로_담는_뷰는_모양을_못_세어도_막대로_저장된다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """그림 모양을 안 준 뷰는 그 뷰의 조건으로 세어 히트맵인지 정한다(2026-12-19 점검 M2)
    — 보는 사람에게 가려진 칸이라 셀 수 없으면 막대로 담고 저장은 막지 않는다(전에도 저장은
    됐다)."""
    far = _elsewhere(client, admin)
    kind = _make_type(client, admin, label="시장 서비스")
    _make_property(
        client,
        admin,
        kind,
        key="model",
        label="모델",
        data_type="enum",
        enum_options=["M1", "M2"],
    )
    _make_property(client, admin, kind, key="symptom", label="증상", data_type="text")
    for index in range(12):
        _make_object(
            client,
            admin,
            kind,
            label=f"접수{index}",
            properties={"model": f"M{index % 2 + 1}", "symptom": f"증상{index}"},
        )
    _made(client, admin, type_slug=kind, kind="field", key="symptom", workspaces=[far])

    def save(who: Signed) -> Any:
        return client.post(
            f"/api/objects/{kind}/views",
            json={
                "name": "모델별 증상",
                "query": {"q": "", "conditions": [], "status": None},
                "summary": {"group_by": "properties.model", "split_by": "properties.symptom"},
            },
            headers=who.headers,
        )

    mine = save(member)
    assert mine.status_code == 201, mine.text
    assert mine.json()["summary"]["chart"] == "bar"
    # 가린 칸을 보는 사람에게는 규칙대로 — 세부 기준 값이 열둘이라 히트맵.
    theirs = save(admin)
    assert theirs.status_code == 201, theirs.text
    assert theirs.json()["summary"]["chart"] == "heatmap"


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


def test_재료를_읽는_사이에_키_변경이_커밋돼도_가린_칸은_뜻으로_찾기에_안_든다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """칸 규칙 키와 정의를 두 문장으로 읽던 때는(READ COMMITTED 라 문장마다 새로 본다), 그
    사이에 키 변경이 커밋되면 옛 키로 거르고 새 키의 정의를 받아 가린 칸이 공유 색인에
    들어갔다. 키 변경은 규칙 키와 정의 키를 한 트랜잭션으로 바꾼다
    (`ontology.rename._restrictions`) — 여기서는 규칙을 읽는 문장이 끝나자마자 다른 연결이
    그렇게 바꿔 커밋하게 한다."""
    far = _elsewhere(client, admin)
    customer = _make_type(client, admin, label="고객")
    _make_property(client, admin, customer, key="phone", label="전화번호", data_type="text")
    _make_property(client, admin, customer, key="memo", label="메모", data_type="text")
    _made(client, admin, type_slug=customer, kind="field", key="memo", workspaces=[far])
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == customer))
    assert type_id is not None
    db.commit()

    def rename() -> None:
        with SessionLocal() as other:
            other.execute(
                update(ViewRestriction)
                .where(ViewRestriction.type_id == type_id, ViewRestriction.key == "memo")
                .values(key="note")
            )
            other.execute(
                update(PropertyDef)
                .where(
                    PropertyDef.owner_kind == "type",
                    PropertyDef.owner_id == type_id,
                    PropertyDef.key == "memo",
                )
                .values(key="note")
            )
            other.commit()

    mine = db.connection()
    renamed: list[str] = []

    def after(conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if conn is mine and not renamed and "view_restrictions" in statement:
            renamed.append(statement)
            rename()

    bind = db.get_bind()
    event.listen(bind, "after_cursor_execute", after)
    try:
        keys = {one.key for one in semantic.readable_defs(db, type_id)}
    finally:
        event.remove(bind, "after_cursor_execute", after)
    assert renamed, "규칙을 읽지 않았다"
    assert keys == {"phone"}, keys  # 옛 키도 새 키도 — 그 순간의 규칙과 정의는 같은 때의 것
    db.commit()
    assert {one.key for one in semantic.readable_defs(db, type_id)} == {"phone"}


@pytest.mark.parametrize("change", ["value", "key"])
def test_참조_이름을_거르는_사이에_이름_변경이_커밋돼도_가린_객체_이름은_뜻으로_찾기에_안_든다(
    client: TestClient, admin: Signed, db: Session, change: str
) -> None:
    """뜻의 글에 싣는 참조 이름에서 타입 · 값 규칙에 가린 객체의 것은 뺀다. 규칙과 객체 값을 두
    문장으로 읽던 때는, 그 사이에 값 이름 변경(규칙의 값과 객체의 값을 한 트랜잭션으로 —
    `codebook.rename_values`) · 키 변경(규칙의 키와 객체 값의 키를 한 트랜잭션으로 —
    `ontology.rename`)이 커밋되면 옛 규칙으로 새 값을 견주어, 가린 모델의 이름이 그것을
    가리키는 부품의 글(공유 색인의 재료)에 들었다. 여기서는 규칙을 읽는 문장이 끝나자마자 다른
    연결이 그렇게 바꿔 커밋하게 한다."""
    far = _elsewhere(client, admin)
    model = _make_type(client, admin, label="모델")
    _make_property(client, admin, model, key="level", label="보안등급", data_type="enum",
                   enum_options=["공개", "대외비", "사내한정"])  # fmt: skip
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="model", label="모델", data_type="object_ref",
                   ref_type_slug=model)  # fmt: skip
    secret = _make_object(client, admin, model, label="가린모델", workspace_slug=None,
                          properties={"level": "대외비"})  # fmt: skip
    made = _make_object(client, admin, part, label="부품하나", workspace_slug=None,
                        properties={"model": secret["id"]})  # fmt: skip
    _made(client, admin, type_slug=model, kind="row", key="level", values=["대외비"],
          workspaces=[far])  # fmt: skip
    secret_id = uuid.UUID(secret["id"])
    model_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == model))
    part_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == part))
    row = db.get(ObjectInstance, uuid.UUID(made["id"]))
    assert model_id is not None and part_id is not None and row is not None
    defs = semantic.readable_defs(db, part_id)
    labels, _names, _bodies = semantic._piece_inputs(db, defs, None, [row])
    assert "가린모델" not in labels(row).values()  # 바꾸기 전 — 규칙대로 뺀다
    db.commit()

    def rename() -> None:
        with SessionLocal() as other:
            hidden = other.get(ObjectInstance, secret_id)
            assert hidden is not None
            values = dict(hidden.properties or {})
            rules = update(ViewRestriction).where(ViewRestriction.type_id == model_id)
            if change == "value":  # 대외비 → 사내한정
                other.execute(rules.values(values=["사내한정"]))
                values["level"] = "사내한정"
            else:  # level → grade
                other.execute(rules.values(key="grade"))
                other.execute(
                    update(PropertyDef)
                    .where(
                        PropertyDef.owner_kind == "type",
                        PropertyDef.owner_id == model_id,
                        PropertyDef.key == "level",
                    )
                    .values(key="grade")
                )
                values["grade"] = values.pop("level")
            hidden.properties = values
            other.commit()

    mine = db.connection()
    renamed: list[str] = []

    def after(conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if conn is mine and not renamed and "view_restrictions" in statement:
            renamed.append(statement)
            rename()

    bind = db.get_bind()
    event.listen(bind, "after_cursor_execute", after)
    try:
        labels, _names, _bodies = semantic._piece_inputs(db, defs, None, [row])
    finally:
        event.remove(bind, "after_cursor_execute", after)
    assert renamed, "규칙을 읽지 않았다"
    assert "가린모델" not in labels(row).values(), labels(row)
    db.commit()
    labels, _names, _bodies = semantic._piece_inputs(db, defs, None, [row])
    assert "가린모델" not in labels(row).values()  # 바꾼 뒤 — 규칙이 새 이름을 따라갔다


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


# --- 첨부 · 변경 이력도 객체처럼(2026-12-19 점검) ---------------------------------------


def test_가려진_객체의_첨부는_목록_내용_미리보기가_없다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """열람 제한은 객체 표에만 붙고 첨부는 첨부의 부서만 봤다 — 상세는 404 인 대외비 과제의
    도면이 그 과제의 id 만으로 목록 · 내려받기 · 미리보기 되었다(참조 칸 값 · 관계 이력에 id 가
    그대로 있다). 소유 부서의 구성원은 자기 부서 객체를 늘 보므로 그 첨부도 본다."""
    from tests.api.test_attachment_images import _attach, _png

    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    task = _make_type(client, admin, label="과제")
    _make_property(client, admin, task, key="photo", label="도면", data_type="file")
    _make_property(
        client,
        admin,
        task,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    objects = {
        name: _make_object(
            client,
            admin,
            task,
            label=f"{name}{tag}",
            workspace_slug=workspace,
            properties={"level": level},
        )
        for name, workspace, level in (
            ("숨은", None, "대외비"),
            ("열린", None, "공개"),
            ("우리", member.workspace, "대외비"),
        )
    }
    files: dict[str, str] = {}
    for name, one in objects.items():
        made = _attach(client, admin, one["id"], content=_png())
        assert made.status_code == 201, made.text
        files[name] = made.json()["id"]
    _made(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )

    def reads(who: Signed, name: str) -> list[Any]:
        return [
            client.get(
                "/api/attachments",
                params={"owner_table": "objects", "owner_id": objects[name]["id"]},
                headers=who.headers,
            ),
            client.get(f"/api/attachments/{files[name]}/content", headers=who.headers),
            client.get(f"/api/attachments/{files[name]}/thumbnail", headers=who.headers),
        ]

    hidden = objects["숨은"]["id"]
    assert (
        client.get(f"/api/objects/{task}/{hidden}", headers=member.headers).status_code == 404
    )
    listed, content, thumbnail = reads(member, "숨은")
    assert (listed.status_code, listed.json()["error"]["code"]) == (404, code("FILES", 11))
    # 없는 첨부와 같은 말 — 403 으로 가르면 그 id 가 있다는 것이 샌다.
    for got in (content, thumbnail):
        assert (got.status_code, got.json()["error"]["code"]) == (404, code("FILES", 4))
    removed = client.delete(f"/api/attachments/{files['숨은']}", headers=member.headers)
    assert (removed.status_code, removed.json()["error"]["code"]) == (404, code("FILES", 4))

    for name in ("열린", "우리"):
        assert [got.status_code for got in reads(member, name)] == [200, 200, 200], name
    assert [one["id"] for one in reads(member, "열린")[0].json()] == [files["열린"]]
    # 시스템 관리자는 다 본다.
    assert [got.status_code for got in reads(admin, "숨은")] == [200, 200, 200]


def _audit(client: TestClient, who: Signed, object_id: str) -> list[dict[str, Any]]:
    """변경 이력(감사 목록)에서 그 객체의 줄 — 최근 것이 앞."""
    items = _get(client, who, "/api/audit/entries", target_table="objects", limit=200)["items"]
    return [one for one in items if one["target_id"] == object_id]


def _shown_keys(entry: dict[str, Any]) -> set[str]:
    """감사 기록 한 줄에 값이 실린 속성 키 — 전 · 후와 바뀐 칸 목록."""
    prop = entry["changes"].get("properties") or {}
    sides = {key for side in ("before", "after") for key in (prop.get(side) or {})}
    return sides | set(prop.get("keys") or [])


def test_변경_이력은_가린_칸의_값을_빼고_무엇을_뺐는지_말한다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """객체를 고친 기록은 속성 **전체**의 전 · 후를 담는다 — 객체 이력은 가린 칸을 빼는데 변경
    이력(`/api/audit/entries` · MCP audit_recent)은 그대로 내, 「단가」 를 못 보는 부서
    관리자가 메모 하나 고친 기록에서 단가의 전 · 후를 읽었다(2026-12-19 점검). 키를 바꾸기
    전의 기록 · 일괄 수정의 묶음 표식 · 값을 뽑은 원문(근거의 인용)도 같다."""
    from app.modules.audit.models import AuditEntry
    from app.modules.workspaces.models import Workspace

    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="cost", label="단가", data_type="number")
    _make_property(client, admin, part, key="note", label="메모", data_type="text")
    made = _make_object(
        client,
        admin,
        part,
        label=f"부품{tag}",
        workspace_slug=manager.workspace,
        properties={"cost": 1200, "note": "보통"},
    )
    url = f"/api/objects/{part}/{made['id']}"

    def patch(**properties: Any) -> None:
        got = client.patch(url, json={"properties": properties}, headers=admin.headers)
        assert got.status_code == 200, got.text

    # 키를 바꾸기 전의 기록은 옛 키 「cost」 로 남는다 — 지금 키 「price」 로 읽어 가린다.
    patch(cost=1250)
    renamed = client.post(
        f"/api/ontology/types/{part}/properties/cost/rename-key",
        json={"to": "price", "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    _made(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])
    patch(note="올림")
    patch(price=1300)
    bulk = client.post(
        f"/api/objects/{part}/bulk-edit",
        json={"ids": [made["id"]], "field": "properties.price", "value": 1400, "apply": True},
        headers=admin.headers,
    )
    assert bulk.status_code == 200 and bulk.json()["applied"] is True, bulk.text

    seen = _audit(client, manager, made["id"])
    assert len(seen) == 5, [one["action"] for one in seen]
    for entry in seen:
        assert entry["hidden_properties"] == ["price"], entry
        assert _shown_keys(entry) <= {"note"}, entry
        batch = entry["changes"].get("_batch")
        if batch is not None:
            assert batch["field"] == "properties.price", batch
            assert "before" not in batch and "after" not in batch, batch
    # 보이는 칸이 하나도 안 바뀐 기록(옛 키 · 가린 칸 · 일괄 수정)은 속성째 빠진다 — 「누가
    # 언제 고쳤나」 만 남는다.
    values = [one["changes"]["properties"] for one in seen if "properties" in one["changes"]]
    assert values == [{"before": {"note": "보통"}, "after": {"note": "올림"}}], values
    assert sum("_batch" in one["changes"] for one in seen) == 1

    # 시스템 관리자는 그대로 본다.
    theirs = _audit(client, admin, made["id"])
    assert all(one["hidden_properties"] == [] for one in theirs)
    assert any(
        ((one["changes"].get("properties") or {}).get("after") or {}).get("price") == 1300
        for one in theirs
    )
    assert any((one["changes"].get("_batch") or {}).get("after") == 1400 for one in theirs)
    assert any(
        ((one["changes"].get("properties") or {}).get("after") or {}).get("cost") == 1250
        for one in theirs
    )

    # 값을 뽑은 원문(근거의 인용)에 그 값이 든다 — 가린 칸이 바뀐 기록은 인용을 빼고, 가린
    # 칸만 바뀐 기록은 근거째 뺀다(파일 · 행은 보이는 칸의 근거로 남는다).
    home = db.scalar(select(Workspace.id).where(Workspace.slug == manager.workspace))
    for reason, after in (("근거-가린 칸만", "보통"), ("근거-함께", "다시")):
        db.add(
            AuditEntry(
                action="object.update",
                actor_label="시험",
                target_table="objects",
                target_id=uuid.UUID(made["id"]),
                target_label=f"{part}:부품{tag}",
                workspace_id=home,
                reason=reason,
                changes={
                    "properties": {
                        "before": {"price": 1400, "note": "보통"},
                        "after": {"price": 1500, "note": after},
                    },
                    "_evidence": {"file": "단가표.xlsx", "row": 3, "quote": "단가 1500원"},
                },
            )
        )
    db.add(
        AuditEntry(
            action="object.update",
            actor_label="시험",
            target_table="objects",
            target_id=uuid.UUID(made["id"]),
            target_label=f"{part}:부품{tag}",
            workspace_id=home,
            reason="바뀐 칸만",
            changes={
                "properties": {
                    "before": {"price": 1500},
                    "after": {"note": "보통"},
                    "keys": ["price", "note"],
                }
            },
        )
    )
    db.commit()
    told = {one["reason"]: one["changes"] for one in _audit(client, manager, made["id"])}
    assert (
        "properties" not in told["근거-가린 칸만"]
        and "_evidence" not in told["근거-가린 칸만"]
    )
    assert told["근거-함께"]["_evidence"] == {"file": "단가표.xlsx", "row": 3}
    assert told["근거-함께"]["properties"]["after"] == {"note": "다시"}
    assert told["바뀐 칸만"]["properties"] == {
        "before": {},
        "after": {"note": "보통"},
        "keys": ["note"],
    }


def test_변경_이력은_못_보는_객체의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """관계 · 병합 · 문서 속 이름의 기록은 그때 본 끝의 이름을 박아 둔다 — 객체 이력은 가리는데
    변경 이력은 그대로 내, 타입 · 값 규칙으로 못 보는 객체의 이름이 자기 부서 기록을 보는 부서
    관리자에게 보였다(2026-12-19 점검). 이름을 까닭에 박던 때의 옛 기록도 같다."""
    import json

    from app.modules.audit.models import AuditEntry
    from app.modules.objects import lifecycle
    from app.modules.workspaces.models import Workspace
    from tests.api.test_ontology import _link, _make_relation

    hidden = "(볼 수 없는 객체)"
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(
        client,
        admin,
        part,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    review = _make_type(client, admin, label="인사 평가")
    kind = _make_relation(client, admin, "judged", label="평가")
    mine = _make_object(
        client,
        admin,
        part,
        label=f"내부품{tag}",
        workspace_slug=manager.workspace,
        properties={"level": "공개"},
    )
    secret = _make_object(client, admin, review, label=f"비밀평가{tag}", workspace_slug=None)
    assert _link(client, admin, part, mine["id"], kind, secret["id"]).status_code == 201
    loser = _make_object(
        client,
        admin,
        part,
        label=f"비밀부품{tag}",
        workspace_slug=None,
        properties={"level": "대외비"},
    )
    merged = client.post(
        f"/api/objects/{part}/{loser['id']}/merge",
        json={"into": mine["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    _made(client, admin, type_slug=review, kind="type", workspaces=[far])
    _made(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )

    # 화면 · 워커가 남기는 모양 그대로 — 문서 속 이름의 판단, 지우며 끊은 선(끝의 이름을
    # 비우고 이름표에만 적었다), 이름을 까닭에 박던 때의 지우기 기록.
    home = db.scalar(select(Workspace.id).where(Workspace.slug == manager.workspace))
    common: dict[str, Any] = {"actor_label": "시험", "workspace_id": home}
    db.add_all(
        [
            AuditEntry(
                action="mention.decide",
                target_table="objects",
                target_id=uuid.UUID(mine["id"]),
                target_label=f"{part}:내부품{tag}",
                changes={
                    "key": "notes",
                    "target": secret["id"],
                    "target_label": f"비밀평가{tag}",
                    "target_type": "인사 평가",
                    "surface": "평가서",
                    "before": "open",
                    "after": "linked",
                    "via": "screen",
                },
                **common,
            ),
            AuditEntry(
                action="object.relation.remove",
                target_table="object_relations",
                target_id=uuid.uuid4(),
                target_label=f"비밀평가{tag} · {kind}",
                changes={
                    "relation": kind,
                    "src": mine["id"],
                    "dst": secret["id"],
                    "src_label": "",
                    "dst_label": "",
                },
                **common,
            ),
            AuditEntry(
                action="object.update",
                target_table="objects",
                target_id=uuid.UUID(mine["id"]),
                target_label=f"{part}:내부품{tag}",
                reason=f"비밀부품{tag} 을 삭제하면서 참조를 비움",
                changes={
                    "properties": {"before": {"ref": loser["id"]}, "after": {"ref": None}}
                },
                **common,
            ),
        ]
    )
    db.commit()

    def ours(who: Signed) -> list[dict[str, Any]]:
        items = _get(client, who, "/api/audit/entries", limit=200)["items"]
        return [
            one for one in items if mine["id"] in (one["target_id"], one["changes"].get("src"))
        ]

    seen = ours(manager)
    text = json.dumps(seen, ensure_ascii=False)
    assert f"비밀평가{tag}" not in text and f"비밀부품{tag}" not in text, text
    by_action = {one["action"]: one for one in seen}
    added = by_action["object.relation.add"]
    assert added["changes"]["dst_label"] == hidden
    assert added["changes"]["src_label"] == f"내부품{tag}"
    assert added["target_label"] == f"내부품{tag} -{kind}-> {hidden}"
    # 이름을 비워 둔 보이는 끝은 지금 이름으로 다시 짓는다.
    removed = by_action["object.relation.remove"]
    assert removed["target_label"] == f"내부품{tag} -{kind}-> {hidden}"
    assert by_action["object.merge"]["changes"]["merged_from_label"] == hidden
    assert by_action["mention.decide"]["changes"]["target_label"] == hidden
    assert by_action["object.update"]["reason"] == lifecycle.DETACHED
    # 객체 이력도 같은 판정이다 — 가려진 전역 객체를 「못 보는 객체」 로 찾지 못해 이력의 관계
    # 기록이 그 이름을 냈다(소유 부서 예외의 `NULL IN (…)`).
    history = _get(client, manager, f"/api/objects/{part}/{mine['id']}/history")
    others = {one["relation"]["other_label"] for one in history if one["kind"] == "relation"}
    assert others == {hidden}, others

    # 시스템 관리자는 그대로 본다.
    theirs = json.dumps(ours(admin), ensure_ascii=False)
    assert f"비밀평가{tag}" in theirs and f"비밀부품{tag}" in theirs


def test_변경_이력의_근거는_객체_이력과_같은_판정으로_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """근거(`_evidence`)의 판정은 한 벌이다(`history.guard_evidence`) — 변경 이력이 객체 이력의
    「그 시점의 값」 규칙과 관계 기록의 근거를 몰라, 객체 이력에서는 가린 인용과 가려진 상대의
    근거가 같은 기록의 변경 이력(`/api/audit/entries` · MCP audit_recent)으로 나갔다
    (2026-12-19 검토). 정제 키트 묶음이 남기는 기록 그대로 본다 — 만든 줄(속성 전 · 후 없이
    근거만), 가린 칸은 그대로이고 다른 칸만 고친 줄, 가려진 객체와 맺은 줄."""
    import json

    from tests.api.conftest import bundle_import
    from tests.api.test_ontology import _make_relation

    hidden = "(볼 수 없는 객체)"
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="note", label="메모", data_type="text")
    review = _make_type(client, admin, label="인사 평가", key_policy="required")
    kind = _make_relation(
        client, admin, "judged", label="평가", src_type_slugs=[part], dst_type_slugs=[review]
    )
    key = f"P-{tag}"

    def rows(note: str) -> list[dict[str, Any]]:
        return [{"key": key, "label": f"부품{tag}", "price": 1500, "note": note}]

    first: dict[str, Any] = {
        "objects": [
            {
                "type_slug": review,
                "workspace_slug": far,
                "rows": [{"key": f"R-{tag}", "label": f"비밀평가{tag}"}],
            },
            {
                "type_slug": part,
                "workspace_slug": manager.workspace,
                "rows": rows("보통"),
                "sources": [{"file": "단가표.xlsx", "row": 3, "quote": "단가 1500원"}],
            },
        ],
        "relations": [
            {
                "type_slug": part,
                "rows": [{"src": key, "relation": kind, "dst": f"R-{tag}"}],
                "sources": [{"file": "평가서.pdf", "page": 2, "quote": f"비밀평가{tag} 결과"}],
            }
        ],
    }
    assert bundle_import(client, admin, {**first, "apply": True})["ok"] is True
    # 메모만 고친다 — 단가는 전 · 후가 같아 바뀐 칸에 없지만 인용에는 그대로 실려 왔다.
    again: dict[str, Any] = {
        "objects": [
            {
                "type_slug": part,
                "workspace_slug": manager.workspace,
                "rows": rows("다시"),
                "sources": [
                    {"file": "단가표.xlsx", "row": 4, "quote": "단가 1500원, 메모 다시"}
                ],
            }
        ]
    }
    assert bundle_import(client, admin, {**again, "apply": True})["ok"] is True
    _made(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])
    _made(client, admin, type_slug=review, kind="type", workspaces=[far])
    pid = next(
        one["id"]
        for one in _get(client, admin, f"/api/objects/{part}")["items"]
        if one["key"] == key
    )

    def logged(who: Signed) -> dict[str, dict[str, Any]]:
        """변경 이력에서 그 부품의 기록 — 만든 것 · 고친 것 · 맺은 것."""
        own = _get(client, who, "/api/audit/entries", target_table="objects", limit=200)
        linked = _get(
            client, who, "/api/audit/entries", action="object.relation.add", limit=200
        )
        found = [one for one in own["items"] if one["target_id"] == pid]
        found += [one for one in linked["items"] if one["changes"].get("src") == pid]
        by_action = {one["action"]: one for one in found}
        assert set(by_action) >= {"object.create", "object.update", "object.relation.add"}
        return by_action

    def leaves(node: Any) -> list[Any]:
        """응답에 실린 값 전부(칸 이름은 빼고)."""
        if isinstance(node, dict):
            return [one for value in node.values() for one in leaves(value)]
        if isinstance(node, list):
            return [one for value in node for one in leaves(value)]
        return [node]

    seen = logged(manager)
    text = json.dumps(seen, ensure_ascii=False)
    # 가린 값(단가 1500)은 칸 값으로도 인용으로도 없다 — 글자 「1500」 으로 찾으면 id · 시각의
    # 글자에 우연히 맞아 가끔 떨어졌다.
    values = leaves(seen)
    assert 1500 not in values and not any("1500원" in str(one) for one in values), text
    assert f"비밀평가{tag}" not in text, text
    # 만든 줄은 속성 전 · 후가 없어 그 시점의 값을 모른다 — 가린 칸이 있는 타입이라 인용을
    # 뺀다.
    assert seen["object.create"]["changes"]["_evidence"] == {"file": "단가표.xlsx", "row": 3}
    # 그 시점의 값에 가린 칸(단가)이 있었다 — 바뀌지 않았어도 인용을 뺀다.
    edited = seen["object.update"]["changes"]
    assert edited["properties"]["after"] == {"note": "다시"}, edited
    assert edited["_evidence"] == {"file": "단가표.xlsx", "row": 4}
    # 못 보는 끝과 맺은 줄은 근거째 뺀다.
    relation = seen["object.relation.add"]["changes"]
    assert "_evidence" not in relation and relation["dst_label"] == hidden, relation

    # 객체 이력도 같은 판정이다.
    lines = {
        one["action"]: one["evidence"]
        for one in _get(client, manager, f"/api/objects/{part}/{pid}/history")
    }
    assert lines["object.create"] == seen["object.create"]["changes"]["_evidence"]
    assert lines["object.update"] == edited["_evidence"]
    assert lines["object.relation.add"] is None

    # 시스템 관리자는 그대로 본다.
    theirs = logged(admin)
    assert theirs["object.create"]["changes"]["_evidence"]["quote"] == "단가 1500원"
    assert theirs["object.update"]["changes"]["_evidence"]["quote"] == "단가 1500원, 메모 다시"
    assert (
        theirs["object.relation.add"]["changes"]["_evidence"]["quote"] == f"비밀평가{tag} 결과"
    )
    assert theirs["object.relation.add"]["changes"]["dst_label"] == f"비밀평가{tag}"


def test_못_보는_끝과_맺은_관계를_고친_기록은_근거_메모와_속성의_앞뒤를_싣지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """관계를 고친 기록은 무엇이 바뀌었나(`changed` — 속성 · 근거 메모 · 기간의 앞뒤)를 담는다.
    상세의 「관련 객체」 는 못 보는 끝과 맺은 관계를 싣지 않는데, 이력과 변경 이력은 그 관계의
    근거 메모 · 속성 값까지 실어 가린 상대의 이름이 나갔다(2026-12-19 검토). 판정은 한
    벌이다(`history.guard_relation`)."""
    import json

    hidden = "(볼 수 없는 객체)"
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="optional")
    review = _make_type(client, admin, label="인사 평가", key_policy="optional")
    kind = f"judged_{tag}"
    made = client.post(
        "/api/ontology/import",
        json={
            "relation_types": [
                {
                    "slug": kind,
                    "label": f"평가 {tag}",
                    "src_type_slugs": [part],
                    "dst_type_slugs": [review],
                    "properties": [{"key": "grade", "label": "등급", "data_type": "text"}],
                }
            ]
        },
        params={"dry_run": "false"},
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    src = _make_object(
        client, admin, part, label=f"부품{tag}", workspace_slug=manager.workspace
    )
    dst = _make_object(client, admin, review, label=f"비밀평가{tag}", workspace_slug=far)
    linked = client.post(
        f"/api/objects/{part}/{src['id']}/relations",
        json={
            "relation": kind,
            "dst_object_id": dst["id"],
            "evidence_note": f"비밀평가{tag} 처음",
            "properties": {"grade": f"비밀등급{tag}가"},
        },
        headers=admin.headers,
    )
    assert linked.status_code == 201, linked.text
    patched = client.patch(
        f"/api/objects/{part}/{src['id']}/relations/{linked.json()['relation_id']}",
        json={
            "evidence_note": f"비밀평가{tag} 고침",
            "properties": {"grade": f"비밀등급{tag}나"},
        },
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    _made(client, admin, type_slug=review, kind="type", workspaces=[far])

    def seen(who: Signed) -> tuple[dict[str, Any], dict[str, Any]]:
        """이력과 변경 이력에서 그 관계를 고친 기록."""
        line = next(
            one
            for one in _get(client, who, f"/api/objects/{part}/{src['id']}/history")
            if one["action"] == "object.relation.update"
        )
        listed = _get(
            client, who, "/api/audit/entries", action="object.relation.update", limit=200
        )
        entry = next(one for one in listed["items"] if one["changes"].get("src") == src["id"])
        return line, entry

    line, entry = seen(manager)
    text = json.dumps([line, entry], ensure_ascii=False)
    assert f"비밀평가{tag}" not in text and f"비밀등급{tag}" not in text, text
    assert line["relation"]["changed"] == {} and line["relation"]["other_label"] == hidden
    assert "changed" not in entry["changes"] and entry["changes"]["dst_label"] == hidden

    # 시스템 관리자는 그대로 본다.
    line, entry = seen(admin)
    for changed in (line["relation"]["changed"], entry["changes"]["changed"]):
        assert changed["evidence_note"]["after"] == f"비밀평가{tag} 고침", changed
        assert changed["properties"]["after"] == {"grade": f"비밀등급{tag}나"}, changed


def test_검토함_결정_기록의_물음은_못_보는_객체의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """문서 속 이름의 결정은 물음에 문서와 가리킨 객체의 이름을 박아 두고, 결정 기록은 정한
    사람 말고도 문서 쪽 부서의 관리자가 본다 — 타입 규칙으로 상세가 404 인 부품의 이름이 그
    관리자의 결정 기록(`GET /api/review/decisions` — 화면 「결정 기록」 · MCP)과 묶음 복원의
    미리 보기에 그대로 섰다(2026-12-19 점검). 적힌 모양은 보이는 문서의 글이라 남긴다(객체
    이력과 같다). 문서를 못 보게 됐거나 그 줄이 지금 없으면 이름 없이 말한다."""
    from app.modules.mentions.models import DocumentNameLink, MentionTarget
    from app.modules.mentions.review import GONE_QUESTION, HIDDEN_QUESTION
    from tests.api.test_mentions import _case, _enable, _rows, _scan, _write

    hidden = "(볼 수 없는 객체)"
    far = _elsewhere(client, admin)
    chosen: list[str] = []
    case = _case(client, admin, chosen)
    # 식별자로 맞게 한다 — 적힌 모양(「BT-…」)과 이름(「배터리 셀 …」)이 달라야 이름이
    # 새는지 보인다.
    secret = _make_object(
        client,
        admin,
        case.part,
        key=f"BT-{case.tag}",
        label=f"배터리 셀 {case.tag}",
        workspace_slug=None,
    )
    case.objects["secret"] = str(secret["id"])
    try:
        _enable(client, admin, db, case.part)
        _write(client, admin, case, f"BT-{case.tag} 팽창.", 0)
        link = _rows(_scan(client, admin, case, db), case)["secret"]["id"]
        # 시스템 관리자가 검토함에서 연결한다 — 결정은 문서 쪽 부서(manager 의 부서)에 적힌다.
        chose = {
            "kind": "document_name",
            "item_id": link,
            "action": "choose",
            "value": "linked",
        }
        planned = client.post(
            "/api/review/plan", json={"decisions": [chose]}, headers=admin.headers
        )
        assert planned.status_code == 200, planned.text
        plan = planned.json()
        applied = client.post(
            "/api/review/apply",
            json={
                "decisions": plan["decisions"],
                "fingerprint": plan["fingerprint"],
                "mode": "one",
            },
            headers=admin.headers,
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["counts"]["done"] == 1, applied.text
        batch = applied.json()["batch_id"]

        def decided(who: Signed) -> str:
            (one,) = _get(
                client, who, "/api/review/decisions", kind="document_name", batch=batch
            )["items"]
            return str(one["question"])

        def undo_preview(who: Signed) -> str:
            got = client.post(
                f"/api/review/batches/{batch}/undo", json={"apply": False}, headers=who.headers
            )
            assert got.status_code == 200, got.text
            (line,) = got.json()["lines"]
            return str(line["question"])

        stored = (
            f"「주간 회의록 {case.tag}」 의 「BT-{case.tag}」 — 부품 「배터리 셀 {case.tag}」 "
            "에 연결할까요?"
        )
        assert decided(admin) == stored
        # 가릴 것이 없으면 기록 그대로 — 규칙이 없는 설치는 달라지지 않는다.
        assert decided(manager) == stored and undo_preview(manager) == stored

        _made(client, admin, type_slug=case.part, kind="type", workspaces=[far])
        assert (
            client.get(
                f"/api/objects/{case.part}/{secret['id']}", headers=manager.headers
            ).status_code
            == 404
        )
        masked = (
            f"「주간 회의록 {case.tag}」 의 「BT-{case.tag}」 — 부품 「{hidden}」 "
            "에 연결할까요?"
        )
        assert decided(manager) == masked
        assert undo_preview(manager) == masked
        # 시스템 관리자는 그대로 본다.
        assert decided(admin) == stored and undo_preview(admin) == stored

        # 문서를 가진 객체가 그 뒤에 다른 부서로 옮겨 가 가려지면 — 적힌 모양 · 가리킨 객체도
        # 그 문서의 내용이라 이름 없이 말한다(결정은 그때의 부서에 남아 그 관리자가 계속
        # 본다).
        moved = client.post(
            f"/api/objects/{case.paper}/bulk-edit",
            json={"ids": [case.report], "field": "workspace", "value": far, "apply": True},
            headers=admin.headers,
        )
        assert moved.status_code == 200 and moved.json()["applied"] is True, moved.text
        _made(client, admin, type_slug=case.paper, kind="type", workspaces=[far])
        assert decided(manager) == HIDDEN_QUESTION
        assert undo_preview(manager) == HIDDEN_QUESTION
        assert decided(admin) == stored

        # 그 줄이 지금 없으면(본문에서 사라진 확인 전 · 영구 삭제된 객체) 무엇을 가리켰는지
        # 다시 확인할 수 없다 — 이름 없이 말한다.
        db.execute(delete(DocumentNameLink).where(DocumentNameLink.id == uuid.UUID(link)))
        db.commit()
        assert decided(manager) == GONE_QUESTION
        assert undo_preview(manager) == GONE_QUESTION
        assert decided(admin) == stored
    finally:
        db.rollback()
        db.execute(
            delete(MentionTarget).where(
                MentionTarget.type_id.in_(
                    select(ObjectType.id).where(ObjectType.slug.in_(chosen))
                )
            )
        )
        db.commit()


@pytest.mark.parametrize("kind", ["row", "type"])
def test_코어_증분_받기는_규칙에_가려진_전역_객체를_옮겨도_무덤으로_알리지_않는다(
    client: TestClient, admin: Signed, member: Signed, kind: str
) -> None:
    """규칙의 소유 부서 예외는 내 부서 객체에만 있어 전역 객체도 규칙에 가려진다. 코어 API 의
    증분 받기는 「전역에서 옮겨 간 것은 보이던 것」 으로 쳐서, 규칙으로 한 번도 못 보던 전역
    과제의 소유 부서를 바꾼 뒤 since 로 부르면 그 식별자(식별자가 없으면 이름)가 빠짐 표식으로
    나갔다(2026-12-19 점검). 내 부서에서 옮겨 간 것은 봤던 것이라 그대로 빠짐 표식으로 간다."""
    from datetime import datetime

    from tests.api.conftest import clock_settled
    from tests.api.test_core_api import _open

    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    task = _make_type(client, admin, label="과제", key_policy="optional")
    _make_property(
        client,
        admin,
        task,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    _open(client, admin, task)

    def made(label: str, key: str | None, level: str, home: str | None) -> dict[str, Any]:
        extra = {"key": key} if key else {}
        return _make_object(
            client,
            admin,
            task,
            label=label,
            workspace_slug=home,
            properties={"level": level},
            **extra,
        )

    secret = made(f"대외비과제{tag}", f"PRJ-27-DEF-{tag}", "대외비", None)
    nameless = made(f"이름만있는과제{tag}", None, "대외비", None)
    ours = made(f"우리과제{tag}", f"PRJ-OURS-{tag}", "대외비", admin.workspace)
    made(f"열린과제{tag}", f"PRJ-OPEN-{tag}", "공개", None)
    if kind == "row":
        _made(
            client,
            admin,
            type_slug=task,
            kind="row",
            key="level",
            values=["대외비"],
            workspaces=[far],
        )
    else:
        _made(client, admin, type_slug=task, kind="type", workspaces=[far])

    first = _get(client, member, f"/api/core/{task}")
    assert {one["key"] for one in first["items"]} == (
        {ours["key"], f"PRJ-OPEN-{tag}"} if kind == "row" else {ours["key"]}
    ), "처음 받기에서도 가려진 전역 과제는 안 나온다 — 자기 부서 것은 나온다"

    # 데이터 관리자가 일괄 수정으로 소유 부서를 보안기획팀(far)으로 — 「여기까지 봤다」 뒤에.
    clock_settled(datetime.fromisoformat(first["as_of"]))
    moved = client.post(
        f"/api/objects/{task}/bulk-edit",
        json={
            "ids": [secret["id"], nameless["id"], ours["id"]],
            "field": "workspace",
            "value": far,
            "apply": True,
        },
        headers=admin.headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["counts"]["change"] == 3, moved.text

    after = _get(client, member, f"/api/core/{task}", since=first["as_of"])["items"]
    told = {one["key"] for one in after} | {one["label"] for one in after}
    assert secret["key"] not in told, "못 보던 전역 과제의 식별자가 빠짐 표식으로 나갔다"
    assert nameless["label"] not in told, "식별자가 없으면 이름이 빠짐 표식으로 나갔다"
    # 자기 부서에서 옮겨 간 것은 봤던 것이다 — 받는 쪽이 비활성으로 돌리게 빠짐 표식이 간다.
    grave = next(one for one in after if one["key"] == ours["key"])
    assert grave["deleted"] is True and grave["hidden"] is True
    assert grave["label"] == ours["key"] and grave["properties"] == {}
