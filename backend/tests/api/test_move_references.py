"""옮기기의 계획이 **다른 곳에서 원 타입을 보는 자리**를 말한다(2026-12-05 점검).

옮기기는 원 타입을 이름으로 가리키는 정의(참조 속성의 대상 · 관계 종류의 끝)만 대상으로 바꿨다.
그 밖에 원 타입을 거쳐 읽던 자리는 옮긴 뒤 조용히 어긋났다:

- 인터페이스(「거래처」)로 원 타입을 받던 참조 속성 · 관계 종류의 끝 — 대상이 그 인터페이스를
  구현하지 않으면 옮긴 객체를 가리키던 값 · 이어진 관계가 정의 밖이 된다. 그런 값이 있으면
  막고, 없으면 알린다.
- 다른 타입의 뷰 · 지표 · 장표 틀의 주소(`ref.maker.country` · `in.<원 타입>:main_part`) — 칸
  대응이 `country → nation` 이면 옮긴 뒤 그 주소는 깨지거나 아무것도 안 나온다. 바꾸지 않고
  옮긴 뒤 읽을 주소를 알리며, 미리 보기는 그 주소로도 못 고치는 것을 「옮긴 뒤 깨집니다」 로.
- 앞머리 · 이름 틀이 다르면 옮긴 객체가 다르게 보인다.
- 다른 타입 행동의 입력이 가리키는 타입(`inputs[].ref_type_slug`)은 참조 속성처럼 대상으로
  바뀐다 — 안 바꾸면 그 행동이 옮긴 뒤 「실행 안 됨」 이 되거나 옮긴 객체를 입력으로 받지
  못했다(2026-12-19 점검 G5).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.actions.models import ObjectAction, ObjectActionRun
from app.modules.ontology.models import ObjectType
from app.modules.slides.models import SlideTemplate
from tests.api.conftest import Signed
from tests.api.test_ontology import (
    _link,
    _make_object,
    _make_property,
    _make_relation,
    _make_type,
)


def _hex() -> str:
    return uuid.uuid4().hex[:10]


def _plan(client: TestClient, admin: Signed, source: str, target: str, **body: Any) -> Any:
    got = client.post(
        f"/api/ontology/types/{source}/move",
        json={"to": target, **body},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    return got.json()


def _interface(client: TestClient, admin: Signed) -> str:
    slug = f"partner_{_hex()}"
    made = client.post(
        "/api/ontology/interfaces",
        json={"slug": slug, "label": f"거래처 {_hex()}"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return slug


def _iface_world(client: TestClient, admin: Signed) -> dict[str, str]:
    """협력사(거래처 구현) → 공급사(구현 안 함). 부품의 「만든 곳」 과 관계 「거래」 가
    **인터페이스로** 협력사를 받는다."""
    iface = _interface(client, admin)
    vendor = _make_type(
        client, admin, label=f"협력사 {_hex()}", key_policy="optional", interface_slugs=[iface]
    )
    supplier = _make_type(client, admin, label=f"공급사 {_hex()}", key_policy="optional")
    part = _make_type(client, admin, label=f"부품 {_hex()}")
    _make_property(
        client,
        admin,
        part,
        key="maker",
        label="만든 곳",
        data_type="object_ref",
        ref_type_slug=iface,
    )
    relation = f"rel_{_hex()}"
    made = client.post(
        "/api/ontology/relation-types",
        json={
            "slug": relation,
            "label": f"거래 {_hex()}",
            "src_type_slugs": [part],
            "dst_type_slugs": [iface],
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return {
        "iface": iface,
        "vendor": vendor,
        "supplier": supplier,
        "part": part,
        "relation": relation,
    }


def test_인터페이스로_서던_자리는_옮긴_객체를_가리키는_것이_있으면_막고_없으면_알린다(
    client: TestClient, admin: Signed
) -> None:
    w = _iface_world(client, admin)
    acme = _make_object(client, admin, w["vendor"], label="에이컴")

    quiet = _plan(client, admin, w["vendor"], w["supplier"])
    assert not [one for one in quiet["errors"] if "인터페이스" in one], quiet["errors"]
    said = " / ".join(quiet["warnings"])
    assert "참조 속성" in said and "만든 곳" in said and "선택할 수 없습니다" in said, said
    assert "관계 종류" in said and "등록할 수 없습니다" in said, said

    bolt = _make_object(
        client, admin, w["part"], label="볼트", properties={"maker": acme["id"]}
    )
    linked = _link(client, admin, w["part"], bolt["id"], w["relation"], acme["id"])
    assert linked.status_code == 201, linked.text

    blocked = _plan(client, admin, w["vendor"], w["supplier"], apply=True)
    assert blocked["applied"] is False
    errors = " / ".join(blocked["errors"])
    assert "만든 곳" in errors and "값 1건" in errors and "대상 밖" in errors, errors
    assert "관계 1건" in errors and "끝에 안 맞게" in errors, errors

    # 대상이 그 인터페이스를 구현하면 막을 것이 없다.
    implemented = client.patch(
        f"/api/ontology/types/{w['supplier']}",
        json={"interface_slugs": [w["iface"]]},
        headers=admin.headers,
    )
    assert implemented.status_code == 200, implemented.text
    fine = _plan(client, admin, w["vendor"], w["supplier"])
    assert not [one for one in fine["errors"] if "인터페이스" in one], fine["errors"]
    assert not [one for one in fine["warnings"] if "인터페이스" in one], fine["warnings"]


def _address_world(client: TestClient, admin: Signed) -> dict[str, str]:
    """협력사(국가 · 대표 부품) → 공급사(나라). 부품이 협력사를 참조하고, 부품의 뷰 · 지표가
    협력사를 거쳐 읽는다."""
    vendor = _make_type(client, admin, label=f"협력사 {_hex()}", key_policy="optional")
    supplier = _make_type(client, admin, label=f"공급사 {_hex()}", key_policy="optional")
    part = _make_type(client, admin, label=f"부품 {_hex()}")
    _make_property(client, admin, vendor, key="country", label="국가", data_type="text")
    _make_property(
        client,
        admin,
        vendor,
        key="main_part",
        label="대표 부품",
        data_type="object_ref",
        ref_type_slug=part,
    )
    _make_property(client, admin, supplier, key="nation", label="나라", data_type="text")
    _make_property(
        client,
        admin,
        part,
        key="maker",
        label="만든 곳",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    acme = _make_object(client, admin, vendor, label="에이컴", properties={"country": "한국"})
    _make_object(client, admin, part, label="볼트", properties={"maker": acme["id"]})
    for name, field in (
        ("한국산", "ref.maker.country"),
        ("대표 부품", f"in.{vendor}:main_part"),
    ):
        made = client.post(
            f"/api/objects/{part}/views",
            json={
                "name": f"{name} {_hex()}",
                "query": {"q": "", "conditions": [{"field": field, "op": "notempty"}]},
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
    metric = client.post(
        "/api/metrics",
        params={"recompute": False},
        json={
            "slug": f"m_{_hex()}",
            "label": f"나라별 부품 {_hex()}",
            "source_type_slug": part,
            "spec": {
                "measure": "count",
                "dimensions": [{"name": "nation", "address": "ref.maker.country"}],
            },
        },
        headers=admin.headers,
    )
    assert metric.status_code == 201, metric.text
    return {"vendor": vendor, "supplier": supplier, "part": part}


def test_다른_타입의_뷰_지표_장표_틀이_원_타입을_거쳐_읽는_주소를_알린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _address_world(client, admin)
    part_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == w["part"]))
    vendor_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == w["vendor"]))
    template = f"틀 {_hex()}"
    rooted = f"원 타입 틀 {_hex()}"
    db.add_all(
        [
            SlideTemplate(
                name=template,
                subject_type_id=part_id,
                rows=1,
                cols=1,
                # 화면이 저장하는 모양 그대로(제목 · 자리) — 빠뜨리면 같은 DB 에서 뒤에 도는
                # 틀 목록 읽기가 응답 검증에서 500 이 난다.
                areas=[
                    {
                        "key": "a",
                        "title": "영역",
                        "row": 0,
                        "col": 0,
                        "type_slug": w["part"],
                        "subject_field": "ref.maker.country",
                        "fields": ["maker"],
                    }
                ],
            ),
            SlideTemplate(
                name=rooted,
                subject_type_id=vendor_id,
                rows=1,
                cols=1,
                areas=[
                    {
                        "key": "a",
                        "title": "영역",
                        "row": 0,
                        "col": 0,
                        "type_slug": w["vendor"],
                        "fields": ["country"],
                    }
                ],
            ),
        ]
    )
    db.commit()

    plan = _plan(client, admin, w["vendor"], w["supplier"], mapping={"country": "nation"})
    assert plan["errors"] == [], plan["errors"]
    said = next(one for one in plan["warnings"] if "거쳐 읽는 주소" in one)
    # 뷰 둘 · 지표 하나 · 장표 틀 하나.
    assert "4곳" in said, said
    assert said.count("ref.maker.country → ref.maker.nation") == 3, said
    assert f"in.{w['vendor']}:main_part → in.{w['supplier']}:main_part" in said, said
    assert template in said
    assert any(rooted in one and "영역" in one for one in plan["warnings"]), plan["warnings"]
    # 주소로 고칠 수 있는 것은 「옮긴 뒤 깨집니다」 가 아니다.
    assert not [one for one in plan["warnings"] if one.startswith("옮긴 뒤 깨집니다")], plan

    # 미리 본 지문 그대로 적용된다 — 흉내의 경고는 지문에 안 든다.
    done = _plan(
        client,
        admin,
        w["vendor"],
        w["supplier"],
        mapping={"country": "nation"},
        apply=True,
        expected_fingerprint=plan["fingerprint"],
    )
    assert done["applied"] is True, done


def test_버리는_칸을_읽는_다른_타입의_뷰는_옮긴_뒤_깨진다고_말한다(
    client: TestClient, admin: Signed
) -> None:
    w = _address_world(client, admin)
    plan = _plan(client, admin, w["vendor"], w["supplier"], mapping={"country": None})
    said = next(one for one in plan["warnings"] if "거쳐 읽는 주소" in one)
    assert "ref.maker.country(버리는 칸이라 옮긴 뒤 값이 없음)" in said, said
    broken = [one for one in plan["warnings"] if one.startswith("옮긴 뒤 깨집니다")]
    assert any("저장된 뷰" in one and "ref.maker.country" in one for one in broken), broken
    assert any("지표" in one and "ref.maker.country" in one for one in broken), broken


def test_앞머리와_이름_틀이_다르면_알린다(client: TestClient, admin: Signed) -> None:
    vendor = _make_type(client, admin, label=f"협력사 {_hex()}", key_policy="optional")
    supplier = _make_type(client, admin, label=f"공급사 {_hex()}", key_policy="optional")
    for slug, key in ((vendor, "no"), (supplier, "code")):
        _make_property(client, admin, slug, key=key, label="번호", data_type="text")
    patched = client.patch(
        f"/api/ontology/types/{vendor}",
        json={"label_prefix": "properties.no", "title_template": "{no} 협력사"},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text

    plan = _plan(client, admin, vendor, supplier)
    said = " / ".join(plan["warnings"])
    assert "앞머리가 바뀝니다" in said and "properties.no" in said, said
    assert "이름 틀이 바뀝니다" in said and "{no} 협력사" in said, said

    # 칸 대응으로 키만 바뀌는 같은 규칙이면 말하지 않는다.
    same = client.patch(
        f"/api/ontology/types/{supplier}",
        json={"label_prefix": "properties.code", "title_template": "{code} 협력사"},
        headers=admin.headers,
    )
    assert same.status_code == 200, same.text
    mapped = _plan(client, admin, vendor, supplier, mapping={"no": "code"})
    said = " / ".join(mapped["warnings"])
    assert "앞머리가 바뀝니다" not in said and "이름 틀이 바뀝니다" not in said, said


@pytest.fixture
def made_actions(db: Session) -> Iterator[None]:
    """행동은 남으면 다른 시험의 초기화 계획 · 밤 확인에 끼어든다 — 이 시험이 만든 것만
    지운다."""
    actions = set(db.scalars(select(ObjectAction.id)))
    runs = set(db.scalars(select(ObjectActionRun.id)))
    yield
    db.rollback()
    made_runs = set(db.scalars(select(ObjectActionRun.id))) - runs
    if made_runs:
        db.execute(delete(ObjectActionRun).where(ObjectActionRun.id.in_(made_runs)))
    made = set(db.scalars(select(ObjectAction.id))) - actions
    if made:
        db.execute(delete(ObjectAction).where(ObjectAction.id.in_(made)))
    db.commit()


def test_다른_타입_행동의_입력이_가리키는_타입도_대상으로_바뀌어_옮긴_뒤에도_실행된다(
    client: TestClient, admin: Signed, made_actions: None
) -> None:
    """모델의 「대체 부품 지정」 은 구 부품을 입력받아 칸 「대체 부품」(구 부품 참조)에 넣고
    관계를 잇는다. 구 부품 → 부품으로 옮기면 칸은 부품을 가리키는데 입력은 구 부품 그대로라,
    값 지정이 있는 행동은 모든 객체에서 「실행 안 됨」(입력 · 칸의 타입이 다름)이 되고 관계
    추가만 하는 행동은 옮긴 부품을 입력으로 받지 못했다(대상 타입 검사 — ACTIONS-0006)."""
    old = _make_type(client, admin, label=f"구 부품 {_hex()}", key_policy="optional")
    new = _make_type(client, admin, label=f"부품 {_hex()}", key_policy="optional")
    model = _make_type(client, admin, label=f"모델 {_hex()}", key_policy="optional")
    _make_property(
        client,
        admin,
        model,
        key="alt",
        label="대체 부품",
        data_type="object_ref",
        ref_type_slug=old,
    )
    relation = _make_relation(
        client,
        admin,
        "alt_part",
        label=f"대체 {_hex()}",
        src_type_slugs=[model],
        dst_type_slugs=[old],
    )
    chosen = {
        "key": "part",
        "label": "부품",
        "data_type": "object_ref",
        "ref_type_slug": old,
        "required": True,
    }
    link = {"kind": "link", "relation": relation, "direction": "out", "input": "part"}
    for key, label, effects in (
        (
            "assign_alt",
            "대체 부품 지정",
            [{"kind": "set", "field": "alt", "source": "input", "input": "part"}, link],
        ),
        ("link_alt", "대체 부품 연결", [link]),
    ):
        made = client.post(
            "/api/object-actions",
            json={
                "type_slug": model,
                "key": key,
                "label": label,
                "inputs": [chosen],
                "effects": effects,
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
    bolt = _make_object(client, admin, old, label="BT-2041")
    tvs = {
        key: _make_object(client, admin, model, label=f"TV {key}")
        for key in ("assign_alt", "link_alt")
    }

    plan = _plan(client, admin, old, new)
    assert plan["errors"] == [], plan["errors"]
    places = {one["what"]: one["count"] for one in plan["places"]}
    assert places["이 타입을 가리키던 행동 입력(대상으로)"] == 2, plan["places"]
    assert places["이 타입을 가리키던 참조 속성(대상으로)"] == 1
    done = _plan(client, admin, old, new, apply=True)
    assert done["applied"] is True, done

    listed = client.get(
        "/api/object-actions", params={"type_slug": model}, headers=admin.headers
    )
    assert listed.status_code == 200, listed.text
    for one in listed.json():
        assert one["broken"] == "", one
        assert [item["ref_type_slug"] for item in one["inputs"]] == [new], one
    for key, tv in tvs.items():
        ran = client.post(
            f"/api/object-actions/objects/{tv['id']}/{key}/run",
            json={"inputs": {"part": bolt["id"]}},
            headers=admin.headers,
        )
        assert ran.status_code == 200, ran.text
    got = client.get(f"/api/objects/{model}/{tvs['assign_alt']['id']}", headers=admin.headers)
    assert got.json()["object"]["properties"]["alt"] == bolt["id"]
