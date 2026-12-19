"""열람 제한(ADR 0112)은 이름 · 종류가 바뀌어도 그대로 가린다 — 2026-12-19 점검 A1.

규칙은 칸의 키와 값을 **글자로** 쥐고 판정도 글자 그대로 맞춘다. 키 변경(ADR 0093 · 0108) ·
선택할 값 이름 변경이 객체 값만 옮기고 규칙을 두고 가면, 그 순간부터 규칙은 아무것도 가리지
않았다 — 가려 두었던 칸 · 객체가 모든 사용자 · AI 토큰 · 내보내기에 열리고, 목록에는 규칙이
그대로 있어 관리자는 지켜진다고 믿었다.

- 키 변경(타입 속성 · 공통 속성)은 값 · 칸 규칙의 키를 같은 트랜잭션에서 새 키로 바꾸고,
  계획의 「바뀌는 자리」 에 「열람 제한(칸 · 값 규칙)」 을 센다. 새 키를 가리키는 남은 규칙이
  있으면 막는다.
- 선택할 값 이름 변경(타입 · 인터페이스)은 값 규칙의 값도 새 이름으로 바꾸고 그 수를 말한다.
- 종류 변경은 값 규칙의 값을 저장값과 같은 변환(대체 값 포함)으로 바꾸고, 규칙이 뜻을 잃는 종류
  (칸 규칙 → 참조, 값 규칙 ↔ 참조)로는 바꾸지 않는다. 코드표 승격도 막는다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.ontology.models import ObjectType, ViewRestriction
from tests.api.conftest import Signed
from tests.api.test_interfaces import _add_common, _make_interface
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere

#: 키 변경 계획의 「바뀌는 자리」 이름.
PLACE = "열람 제한(칸 · 값 규칙)"


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _rule(client: TestClient, admin: Signed, **body: Any) -> dict[str, Any]:
    made = client.post("/api/ontology/view-restrictions", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _post(client: TestClient, admin: Signed, path: str, **body: Any) -> Any:
    done = client.post(f"/api/ontology/{path}", json=body, headers=admin.headers)
    assert done.status_code == 200, done.text
    return done.json()


def _labels(client: TestClient, who: Signed, slug: str) -> set[str]:
    got = client.get(f"/api/objects/{slug}", headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["label"] for one in got.json()["items"]}


def _detail(client: TestClient, who: Signed, slug: str, oid: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{slug}/{oid}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["object"])


def _places(plan: dict[str, Any]) -> dict[str, int]:
    return {one["what"]: one["count"] for one in plan["places"]}


def _rules(db: Session, slug: str) -> list[ViewRestriction]:
    db.expire_all()
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    return list(
        db.scalars(
            select(ViewRestriction)
            .where(ViewRestriction.type_id == type_id)
            .order_by(ViewRestriction.created_at)
        )
    )


def test_속성_키를_바꿔도_칸_규칙과_값_규칙이_새_키를_따라가_여전히_가린다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="unit_price", label="단가", data_type="number")
    _make_property(
        client,
        admin,
        part,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    opened = _make_object(
        client,
        admin,
        part,
        label=f"열린{tag}",
        workspace_slug=None,
        properties={"unit_price": 1200, "level": "공개"},
    )
    _make_object(
        client,
        admin,
        part,
        label=f"숨은{tag}",
        workspace_slug=None,
        properties={"level": "대외비"},
    )
    _rule(client, admin, type_slug=part, kind="field", key="unit_price", workspaces=[far])
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    assert _labels(client, member, part) == {f"열린{tag}"}

    plans = []
    for key, to in (("unit_price", "price"), ("level", "grade")):
        path = f"types/{part}/properties/{key}/rename-key"
        plans.append(_post(client, admin, path, to=to))
        assert _post(client, admin, path, to=to, apply=True)["applied"] is True

    # 구성원이 아닌 사람에게 여전히 가려진다 — 칸은 새 키에서, 객체는 새 키의 값으로.
    shown = _detail(client, member, part, opened["id"])
    assert "price" not in shown["properties"] and shown["hidden_properties"] == ["price"]
    row = client.get(f"/api/objects/{part}", headers=member.headers).json()["items"][0]
    assert "price" not in row["properties"], row
    assert _labels(client, member, part) == {f"열린{tag}"}, "값 규칙이 새 키에서 가린다"
    assert _detail(client, admin, part, opened["id"])["properties"]["price"] == 1200
    # 같은 트랜잭션에서 규칙의 키가 새 키가 됐고, 미리 보기가 그 자리를 셌다.
    assert [(one.kind, one.key) for one in _rules(db, part)] == [
        ("field", "price"),
        ("row", "grade"),
    ]
    for plan in plans:
        assert plan["errors"] == [] and _places(plan)[PLACE] == 1, plan
    # 규칙 목록도 새 키와 그 이름을 보인다(옛 키 글자가 아니다).
    listed = client.get(
        "/api/ontology/view-restrictions", params={"type_slug": part}, headers=admin.headers
    ).json()["items"]
    assert [(one["key"], one["key_label"]) for one in listed] == [
        ("price", "단가"),
        ("grade", "보안등급"),
    ]


def test_새_키를_가리키는_남은_규칙이_있으면_키_변경을_막는다(
    client: TestClient, admin: Signed
) -> None:
    """속성을 삭제해도 그 칸의 규칙은 남는다 — 다른 속성을 그 키로 바꾸면 그 규칙이 말없이 이
    속성에 적용되고, 칸 규칙이 둘이 된다(남은 저장값과 같은 까닭으로 막는다)."""
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="cost", label="원가", data_type="number")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _rule(client, admin, type_slug=part, kind="field", key="cost", workspaces=[far])
    _rule(client, admin, type_slug=part, kind="field", key="price", workspaces=[far])
    gone = client.delete(f"/api/ontology/types/{part}/properties/price", headers=admin.headers)
    assert gone.status_code in (200, 204), gone.text

    plan = _post(client, admin, f"types/{part}/properties/cost/rename-key", to="price")
    assert any("열람 제한 규칙" in one for one in plan["errors"]), plan
    refused = _post(
        client, admin, f"types/{part}/properties/cost/rename-key", to="price", apply=True
    )
    assert refused["applied"] is False


def test_선택할_값_이름을_바꿔도_값_규칙이_새_이름을_따라간다(
    client: TestClient, admin: Signed, member: Signed, db: Session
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
    for name, level in (("열린", "공개"), ("숨은", "대외비"), ("극비", "극비")):
        _make_object(
            client,
            admin,
            task,
            label=f"{name}{tag}",
            workspace_slug=None,
            properties={"level": level},
        )
    _rule(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["대외비", "극비"],
        workspaces=[far],
    )
    assert _labels(client, member, task) == {f"열린{tag}"}

    path = f"types/{task}/properties/level/rename-option"
    plan = _post(client, admin, path, **{"from": "대외비", "to": "사내한정"})
    done = _post(client, admin, path, **{"from": "대외비", "to": "사내한정", "apply": True})
    assert done["applied"] is True, done

    assert _labels(client, member, task) == {f"열린{tag}"}, "새 이름의 객체도 가려진다"
    assert len(_labels(client, admin, task)) == 3
    assert [one.values for one in _rules(db, task)] == [["사내한정", "극비"]]
    # 미리 보기 · 적용이 함께 바뀌는 규칙의 수를 말한다.
    assert plan["restrictions"] == 1 and plan["objects_with_value"] == 1, plan
    assert done["restrictions"] == 1, done


def test_인터페이스의_공통_속성_키와_선택할_값을_바꿔도_구현_타입의_규칙이_따라간다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    iface = _make_interface(client, admin)
    _add_common(
        client,
        admin,
        iface,
        key="country",
        label="국가",
        data_type="enum",
        enum_options=["KR", "US"],
    ).raise_for_status()
    one = _make_type(client, admin, label="선반", interface_slugs=[iface])
    two = _make_type(client, admin, label="밀링", interface_slugs=[iface])
    _make_object(
        client,
        admin,
        one,
        label=f"숨은{tag}",
        workspace_slug=None,
        properties={"country": "KR"},
    )
    _make_object(
        client,
        admin,
        one,
        label=f"열린{tag}",
        workspace_slug=None,
        properties={"country": "US"},
    )
    masked = _make_object(
        client, admin, two, label=f"칸{tag}", workspace_slug=None, properties={"country": "KR"}
    )
    _rule(
        client,
        admin,
        type_slug=one,
        kind="row",
        key="country",
        values=["KR"],
        workspaces=[far],
    )
    _rule(client, admin, type_slug=two, kind="field", key="country", workspaces=[far])
    assert _labels(client, member, one) == {f"열린{tag}"}

    path = f"interfaces/{iface}/properties/country/rename-option"
    plan = _post(client, admin, path, **{"from": "KR", "to": "한국"})
    done = _post(client, admin, path, **{"from": "KR", "to": "한국", "apply": True})
    assert done["applied"] is True, done
    assert _labels(client, member, one) == {f"열린{tag}"}, "새 이름의 객체도 가려진다"
    assert [rule.values for rule in _rules(db, one)] == [["한국"]]
    assert plan["restrictions"] == 1 and done["restrictions"] == 1, (plan, done)

    path = f"interfaces/{iface}/properties/country/rename-key"
    plan = _post(client, admin, path, to="nation")
    assert _post(client, admin, path, to="nation", apply=True)["applied"] is True
    assert _labels(client, member, one) == {f"열린{tag}"}, "값 규칙이 새 키에서 가린다"
    shown = _detail(client, member, two, masked["id"])
    assert "nation" not in shown["properties"] and shown["hidden_properties"] == ["nation"]
    assert [(rule.kind, rule.key) for rule in _rules(db, one) + _rules(db, two)] == [
        ("row", "nation"),
        ("field", "nation"),
    ]
    assert plan["errors"] == [] and _places(plan)[PLACE] == 2, plan


def test_종류_변경은_값_규칙의_값을_저장값과_같이_바꾸고_뜻을_잃는_종류로는_바꾸지_않는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor = _make_type(client, admin, label="공급사")
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="secret", label="비밀", data_type="bool")
    _make_property(client, admin, part, key="grade", label="등급", data_type="text")
    _make_property(client, admin, part, key="maker", label="제조사", data_type="text")
    for name, secret, grade in (
        ("열린", False, "공개"),
        ("비밀", True, "공개"),
        ("등급", False, "대외비"),
    ):
        _make_object(
            client,
            admin,
            part,
            label=f"{name}{tag}",
            workspace_slug=None,
            properties={"secret": secret, "grade": grade, "maker": "A사"},
        )
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="secret",
        values=["true"],
        workspaces=[far],
    )
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="grade",
        values=["대외비"],
        workspaces=[far],
    )
    _rule(client, admin, type_slug=part, kind="field", key="maker", workspaces=[far])
    assert _labels(client, member, part) == {f"열린{tag}"}

    def retype(key: str, **body: Any) -> Any:
        return _post(client, admin, f"types/{part}/properties/{key}/retype", **body)

    # 참/거짓 → 글: 저장값 true 가 「예」 가 되므로 규칙의 값도 「예」.
    plan = retype("secret", data_type="text")
    assert retype("secret", data_type="text", apply=True)["applied"] is True
    # 글 → 선택 + 대체 값: 「대외비」 를 「사내한정」 으로 바꾸면 규칙의 값도.
    asked = {"data_type": "enum", "enum_options": ["공개", "사내한정"]}
    mapping = {"대외비": "사내한정"}
    done = retype("grade", **asked, mapping=mapping, apply=True)
    assert done["applied"] is True, done
    assert _labels(client, member, part) == {f"열린{tag}"}, "바뀐 값의 객체도 가려진다"
    values = {rule.key: rule.values for rule in _rules(db, part) if rule.kind == "row"}
    assert values == {"secret": ["예"], "grade": ["사내한정"]}
    assert any("열람 제한 값 규칙" in one for one in plan["warnings"]), plan

    # 칸 규칙이 있는 칸은 참조로 바꾸지 않는다 — 참조의 값은 참조 색인에도 있다.
    refused = retype("maker", data_type="object_ref", ref_type_slug=vendor)
    assert refused["applied"] is False
    assert any("칸 규칙" in one for one in refused["errors"]), refused
    # 값 규칙은 글자로 견주는데 참조는 객체 id 를 담는다.
    refused = retype("grade", data_type="object_ref", ref_type_slug=vendor)
    assert refused["applied"] is False
    assert any("값 규칙" in one for one in refused["errors"]), refused


def test_열람_제한이_있는_선택_속성은_코드표로_승격하지_않는다(
    client: TestClient, admin: Signed
) -> None:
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
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    body = {"new_slug": f"level_{uuid.uuid4().hex[:6]}", "new_label": "보안등급"}
    plan = _post(client, admin, f"types/{part}/properties/level/promote", **body)
    assert any("열람 제한" in one for one in plan["errors"]), plan
    done = _post(client, admin, f"types/{part}/properties/level/promote", **body, apply=True)
    assert done["applied"] is False
