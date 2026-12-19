"""코드표 — **이름을 바꾸면 저장된 값도 따라오나, 승격하면 문자열이 참조가 되나.**"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from tests.api.conftest import Signed, finish_job
from tests.api.test_ontology import _make_object, _make_property, _make_type


def _part(client: TestClient, admin: Signed) -> tuple[str, list[dict[str, Any]]]:
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client,
        admin,
        part,
        key="material",
        label="재질",
        data_type="enum",
        enum_options=["스틸", "알루미늄", "고무"],
        default_value="스틸",
    )
    _make_property(
        client,
        admin,
        part,
        key="materials",
        label="재질들",
        data_type="enum",
        enum_options=["스틸", "알루미늄", "고무"],
        multi=True,
    )
    rows = [
        _make_object(
            client,
            admin,
            part,
            key="P-1",
            label="볼트",
            properties={"material": "스틸", "materials": ["스틸", "고무"]},
        ),
        _make_object(
            client, admin, part, key="P-2", label="너트", properties={"material": "스틸"}
        ),
        _make_object(
            client, admin, part, key="P-3", label="링", properties={"material": "고무"}
        ),
    ]
    return part, rows


def _profile(client: TestClient, admin: Signed, part: str, object_id: str) -> dict[str, Any]:
    return dict(client.get(f"/api/objects/{part}/{object_id}", headers=admin.headers).json())


def test_이름을_바꾸면_저장된_값도_함께_바뀐다(client: TestClient, admin: Signed) -> None:
    part, rows = _part(client, admin)
    plan = client.post(
        f"/api/ontology/types/{part}/properties/material/rename-option",
        json={"from": "스틸", "to": "강", "apply": False},
        headers=admin.headers,
    ).json()
    assert (
        plan["applied"] is False and plan["objects_with_value"] == 2 and plan["errors"] == []
    )

    done = client.post(
        f"/api/ontology/types/{part}/properties/material/rename-option",
        json={"from": "스틸", "to": "강", "apply": True},
        headers=admin.headers,
    ).json()
    assert done["applied"] is True
    assert (
        _profile(client, admin, part, rows[0]["id"])["object"]["properties"]["material"]
        == "강"
    )
    assert (
        _profile(client, admin, part, rows[2]["id"])["object"]["properties"]["material"]
        == "고무"
    )
    schema = client.get("/api/ontology/schema", headers=admin.headers).json()
    definition = next(
        d
        for t in schema["types"]
        if t["slug"] == part
        for d in t["properties"]
        if d["key"] == "material"
    )
    assert definition["enum_options"] == ["강", "알루미늄", "고무"]
    assert definition["default_value"] == "강"
    # 옛 이름으로는 못 거른다 — 새 이름으로 걸린다.
    assert (
        client.get(
            f"/api/objects/{part}", params={"f.material.eq": "강"}, headers=admin.headers
        ).json()["total"]
        == 2
    )


def test_다중값_칸에서도_그_값만_바뀐다(client: TestClient, admin: Signed) -> None:
    part, rows = _part(client, admin)
    client.post(
        f"/api/ontology/types/{part}/properties/materials/rename-option",
        json={"from": "고무", "to": "러버", "apply": True},
        headers=admin.headers,
    )
    assert _profile(client, admin, part, rows[0]["id"])["object"]["properties"][
        "materials"
    ] == ["스틸", "러버"]


def test_이미_있는_이름으로는_못_바꾼다(client: TestClient, admin: Signed) -> None:
    part, _ = _part(client, admin)
    plan = client.post(
        f"/api/ontology/types/{part}/properties/material/rename-option",
        json={"from": "스틸", "to": "고무", "apply": True},
        headers=admin.headers,
    ).json()
    assert plan["applied"] is False and any("이미 있는" in one for one in plan["errors"])


def test_승격하면_코드표가_생기고_문자열이_참조가_된다(
    client: TestClient, admin: Signed
) -> None:
    part, rows = _part(client, admin)
    slug = f"material_{part[-6:]}"
    plan = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"new_slug": slug, "new_label": "재질", "apply": False},
        headers=admin.headers,
    ).json()
    assert plan["applied"] is False and plan["target_new"] is True
    assert [(o["value"], o["action"], o["objects_with_value"]) for o in plan["options"]] == [
        ("스틸", "create", 2),
        ("알루미늄", "create", 0),
        ("고무", "create", 1),
    ]

    done = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"new_slug": slug, "new_label": "재질", "apply": True},
        headers=admin.headers,
    ).json()
    assert done["applied"] is True and done["snapshot_id"]
    ids = {o["value"]: o["object_id"] for o in done["options"]}
    assert all(ids.values())

    # 정의가 참조로 바뀌었다.
    schema = client.get("/api/ontology/schema", headers=admin.headers).json()
    definition = next(
        d
        for t in schema["types"]
        if t["slug"] == part
        for d in t["properties"]
        if d["key"] == "material"
    )
    assert definition["data_type"] == "object_ref" and definition["ref_type_slug"] == slug
    assert definition["enum_options"] is None
    assert definition["default_value"] == ids["스틸"]
    target = next(t for t in schema["types"] if t["slug"] == slug)
    assert target["kind_class"] == "reference"

    # 저장된 값이 객체를 가리키고, 이름으로 읽힌다.
    bolt = _profile(client, admin, part, rows[0]["id"])["object"]
    assert bolt["properties"]["material"] == ids["스틸"]
    assert bolt["ref_labels"][ids["스틸"]] == "스틸"
    # 승격한 뒤에도 참조 조건으로 걸린다.
    assert (
        client.get(
            f"/api/objects/{part}",
            params={"f.material.eq": ids["고무"]},
            headers=admin.headers,
        ).json()["total"]
        == 1
    )
    # 코드표 객체 셋.
    assert client.get(f"/api/objects/{slug}", headers=admin.headers).json()["total"] == 3


def test_있는_코드표에_붙이면_같은_이름은_재사용한다(
    client: TestClient, admin: Signed
) -> None:
    part, _ = _part(client, admin)
    book = _make_type(
        client, admin, label="재질", kind_class="reference", key_policy="optional"
    )
    steel = _make_object(client, admin, book, label="스틸")
    plan = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"target_type_slug": book, "apply": True},
        headers=admin.headers,
    ).json()
    assert plan["applied"] is True and plan["target_new"] is False
    by_value = {o["value"]: o for o in plan["options"]}
    assert (
        by_value["스틸"]["action"] == "reuse" and by_value["스틸"]["object_id"] == steel["id"]
    )
    assert by_value["알루미늄"]["action"] == "create"
    assert client.get(f"/api/objects/{book}", headers=admin.headers).json()["total"] == 3


def test_코드표가_아닌_타입에는_못_붙인다(client: TestClient, admin: Signed) -> None:
    part, _ = _part(client, admin)
    other = _make_type(client, admin, label="기록", kind_class="record")
    response = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"target_type_slug": other, "apply": False},
        headers=admin.headers,
    )
    assert response.status_code == 409


def test_옵션에_없는_저장값이_있으면_막는다(client: TestClient, admin: Signed) -> None:
    """조용히 두면 uuid 도 문자열도 아닌 값이 참조 칸에 남는다."""
    part, rows = _part(client, admin)
    # 옵션에서 「고무」 를 지워 저장값을 고아로 만든다.
    schema = client.get("/api/ontology/schema", headers=admin.headers).json()
    definition = next(
        d
        for t in schema["types"]
        if t["slug"] == part
        for d in t["properties"]
        if d["key"] == "material"
    )
    body = {
        k: definition[k]
        for k in (
            "key",
            "label",
            "data_type",
            "unit",
            "help",
            "required",
            "multi",
            "ref_type_slug",
            "min_value",
            "max_value",
            "decimals",
            "pattern",
            "default_value",
            "unique",
            "section",
            "sort_order",
        )
    }
    body["enum_options"] = ["스틸", "알루미늄"]
    patched = client.patch(
        f"/api/ontology/types/{part}/properties/material", json=body, headers=admin.headers
    )
    assert patched.status_code == 200, patched.text
    plan = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"new_slug": f"m_{part[-6:]}", "new_label": "재질", "apply": True},
        headers=admin.headers,
    ).json()
    assert plan["applied"] is False and any("고무" in one for one in plan["errors"])
    # 아무것도 안 바뀌었다.
    assert (
        _profile(client, admin, part, rows[2]["id"])["object"]["properties"]["material"]
        == "고무"
    )


def test_승격은_시스템_관리자만(client: TestClient, admin: Signed, member: Signed) -> None:
    part, _ = _part(client, admin)
    response = client.post(
        f"/api/ontology/types/{part}/properties/material/promote",
        json={"new_slug": "x", "new_label": "x"},
        headers=member.headers,
    )
    assert response.status_code == 403


# --- 큰 타입(2026-12-19 점검) ------------------------------------------------------
#
# 미리 보기 · 적용이 그 값을 가진 객체 전부를 속성째 ORM 으로 실어, 기록 200만 건 타입의 「몇
# 개가 바뀌는지 보기」 한 번으로 웹 프로세스가 메모리를 다 썼다. 세기만 하고, 덩어리째 고치고,
# 많으면 작업으로.

RENAME = "/api/ontology/types/{part}/properties/material/rename-option"
PROMOTE = "/api/ontology/types/{part}/properties/material/promote"


def _owner(db: Session, slug: str) -> ObjectType:
    return db.scalars(select(ObjectType).where(ObjectType.slug == slug)).one()


def _definition(db: Session, owner: ObjectType, key: str) -> PropertyDef:
    return db.scalars(
        select(PropertyDef).where(
            PropertyDef.owner_kind == "type",
            PropertyDef.owner_id == owner.id,
            PropertyDef.key == key,
        )
    ).one()


def _loaded_objects(db: Session) -> list[ObjectInstance]:
    return [one for one in db.identity_map.values() if isinstance(one, ObjectInstance)]


def _material(client: TestClient, admin: Signed, part: str, object_id: str) -> Any:
    return _profile(client, admin, part, object_id)["object"]["properties"].get("material")


def test_미리_보기와_적용은_객체를_싣지_않고_센다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """세는 것도 바꾸는 것도 DB 안에서 — 세션에 객체가 하나도 실리지 않는다(전에는 값을 가진
    객체 전부가 속성째 실렸다)."""
    from app.modules.ontology import codebook

    part, rows = _part(client, admin)
    owner = _owner(db, part)
    material = _definition(db, owner, "material")
    plan = codebook.plan_rename(db, owner, material, "스틸", "강")
    assert plan.objects_with_value == 2 and plan.errors == []
    assert codebook.plan_rename(db, owner, _definition(db, owner, "materials"), "고무", "러버")
    promote = codebook.plan_promote(
        db, owner, material, existing_slug=None, new_slug=f"m_{part[-6:]}", new_label="재질"
    )
    assert [(one.value, one.objects_with_value) for one in promote.options] == [
        ("스틸", 2),
        ("알루미늄", 0),
        ("고무", 1),
    ]
    # 여러 값 칸은 원소마다 센다 — 볼트의 ["스틸", "고무"] 가 둘에 하나씩.
    many = codebook.plan_promote(
        db,
        owner,
        _definition(db, owner, "materials"),
        existing_slug=None,
        new_slug=f"ms_{part[-6:]}",
        new_label="재질들",
    )
    assert [(one.value, one.objects_with_value) for one in many.options] == [
        ("스틸", 1),
        ("알루미늄", 0),
        ("고무", 1),
    ]
    assert many.errors == []
    assert _loaded_objects(db) == [], "미리 보기가 객체를 실었다"

    user = db.scalars(select(User).where(User.email == admin.email)).one()
    done = codebook.apply_rename(db, user, owner, material, "스틸", "강", plan=plan)
    assert done.objects_with_value == 2 and done.errors == []
    assert _loaded_objects(db) == [], "적용이 객체를 실었다"
    assert _material(client, admin, part, rows[0]["id"]) == "강"
    assert _material(client, admin, part, rows[2]["id"]) == "고무"


def test_바꾼_객체의_이력에는_그_칸만_남는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """이력은 객체마다 남되 바뀐 칸만 — 속성 전체를 두 번 담지 않는다(종류 변경과 같다)."""
    part, rows = _part(client, admin)
    done = client.post(
        RENAME.format(part=part),
        json={"from": "스틸", "to": "강", "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200 and done.json()["applied"] is True, done.text
    entry = db.scalars(
        select(AuditEntry)
        .where(
            AuditEntry.target_id == uuid.UUID(rows[0]["id"]),
            AuditEntry.action == "object.update",
        )
        .order_by(AuditEntry.created_at.desc())
        .limit(1)
    ).one()
    assert entry.changes["properties"]["keys"] == ["material"]
    assert entry.changes["properties"]["before"] == {"material": "스틸"}
    assert entry.changes["properties"]["after"] == {"material": "강"}
    assert entry.reason == "고를 값 이름 바꿈: 스틸 → 강"
    # 다른 칸(여러 값의 재질들)은 이력에 안 실리고, 객체에는 그대로다.
    assert "materials" not in entry.changes["properties"]["before"]
    assert _profile(client, admin, part, rows[0]["id"])["object"]["properties"][
        "materials"
    ] == ["스틸", "고무"]


def test_값이_많으면_이름_변경을_작업으로_계획하고_적용한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.ontology import codebook

    monkeypatch.setattr(codebook, "INLINE_OBJECTS", 1)
    part, rows = _part(client, admin)
    path = RENAME.format(part=part)
    # 미리 보기는 요청 안에서 센다 — 바꾸기만 작업으로.
    plan = client.post(path, json={"from": "스틸", "to": "강"}, headers=admin.headers)
    assert plan.status_code == 200 and plan.json()["objects_with_value"] == 2, plan.text
    big = client.post(
        path, json={"from": "스틸", "to": "강", "apply": True}, headers=admin.headers
    )
    assert big.status_code == 409 and "ONTOLOGY-0125" in big.text, big.text
    job_path = big.json()["error"]["details"]["job_path"]
    assert job_path == f"{path}/job"
    assert _material(client, admin, part, rows[0]["id"]) == "스틸", "작업 전에는 그대로다"

    made = client.post(job_path, json={"from": "스틸", "to": "강"}, headers=admin.headers)
    assert made.status_code == 202, made.text
    planned = finish_job(client, admin, made.json())
    assert planned["status"] == "done", planned
    assert planned["kind"] == "ontology_codebook"
    result = planned["result"]
    assert result["applied"] is False and result["objects_with_value"] == 2, result
    assert result["fingerprint"] and result["ok"] is True and "2개" in result["summary"]
    assert _material(client, admin, part, rows[0]["id"]) == "스틸", "계획은 바꾸지 않는다"

    applied = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert applied.status_code == 202, applied.text
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert done["result"]["objects_with_value"] == 2
    assert _material(client, admin, part, rows[0]["id"]) == "강"
    options = client.get(f"/api/ontology/types/{part}/properties", headers=admin.headers)
    material = next(one for one in options.json() if one["key"] == "material")
    assert material["enum_options"] == ["강", "알루미늄", "고무"]


def test_큰_타입은_고를_값_계획도_작업으로_센다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2,000만 건이면 세는 데도 요청 시간을 넘는다 — 키 변경과 같은 문턱
    (`PLAN_INLINE_OBJECTS`)."""
    from app.modules.ontology import rename

    part, _ = _part(client, admin)
    monkeypatch.setattr(rename, "PLAN_INLINE_OBJECTS", 1)
    for path, body in (
        (RENAME.format(part=part), {"from": "스틸", "to": "강"}),
        (PROMOTE.format(part=part), {"new_slug": f"m_{part[-6:]}", "new_label": "재질"}),
    ):
        got = client.post(path, json=body, headers=admin.headers)
        assert got.status_code == 409 and "ONTOLOGY-0125" in got.text, got.text
        assert got.json()["error"]["details"]["job_path"] == f"{path}/job"


def test_값이_많은_승격은_작업으로_계획하고_적용한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.ontology import codebook

    monkeypatch.setattr(codebook, "INLINE_OBJECTS", 1)
    part, rows = _part(client, admin)
    slug = f"material_{part[-6:]}"
    path = PROMOTE.format(part=part)
    body = {"new_slug": slug, "new_label": "재질"}
    big = client.post(path, json={**body, "apply": True}, headers=admin.headers)
    assert big.status_code == 409 and "ONTOLOGY-0125" in big.text, big.text

    made = client.post(
        big.json()["error"]["details"]["job_path"], json=body, headers=admin.headers
    )
    assert made.status_code == 202, made.text
    planned = finish_job(client, admin, made.json())
    assert planned["status"] == "done" and planned["result"]["applied"] is False, planned
    assert [one["action"] for one in planned["result"]["options"]] == ["create"] * 3

    applied = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert applied.status_code == 202, applied.text
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert done["result"]["snapshot_id"]
    ids = {one["value"]: one["object_id"] for one in done["result"]["options"]}
    assert _material(client, admin, part, rows[0]["id"]) == ids["스틸"]
    assert _material(client, admin, part, rows[2]["id"]) == ids["고무"]


def test_승격_계획을_본_뒤_코드표가_바뀌면_작업의_적용이_멈춘다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """사람은 「새로 만듦」 을 보고 확인했는데 그 사이 코드표에 같은 이름이 생겼다 — 본 것과
    다른 승격을 하지 않는다(지문)."""
    from app.modules.ontology import codebook

    monkeypatch.setattr(codebook, "INLINE_OBJECTS", 1)
    part, rows = _part(client, admin)
    book = _make_type(
        client, admin, label="재질", kind_class="reference", key_policy="optional"
    )
    path = PROMOTE.format(part=part)
    made = client.post(f"{path}/job", json={"target_type_slug": book}, headers=admin.headers)
    planned = finish_job(client, admin, made.json())
    assert planned["status"] == "done", planned
    assert planned["result"]["options"][2]["action"] == "create"
    _make_object(client, admin, book, label="고무")

    applied = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert applied.status_code == 202, applied.text
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "failed" and "미리 본 것과 달라졌습니다" in done["error"], done
    assert _material(client, admin, part, rows[0]["id"]) == "스틸", "아무것도 안 바뀌었다"


def test_공통_속성의_값이_많은_이름_변경도_작업으로_한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.ontology import codebook
    from tests.api.test_interfaces import COUNTRY, _add_common, _make_interface

    monkeypatch.setattr(codebook, "INLINE_OBJECTS", 1)
    iface = _make_interface(client, admin)
    _add_common(client, admin, iface, **COUNTRY).raise_for_status()
    a = _make_type(client, admin, interface_slugs=[iface])
    b = _make_type(client, admin, interface_slugs=[iface])
    one = _make_object(client, admin, a, label="A1", properties={"country": "KR"})
    two = _make_object(client, admin, b, label="B1", properties={"country": "KR"})
    path = f"/api/ontology/interfaces/{iface}/properties/country/rename-option"
    big = client.post(
        path, json={"from": "KR", "to": "한국", "apply": True}, headers=admin.headers
    )
    assert big.status_code == 409 and "ONTOLOGY-0125" in big.text, big.text
    made = client.post(f"{path}/job", json={"from": "KR", "to": "한국"}, headers=admin.headers)
    assert made.status_code == 202, made.text
    planned = finish_job(client, admin, made.json())
    assert planned["status"] == "done" and planned["result"]["objects_with_value"] == 2, (
        planned
    )
    applied = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    for kind, row in ((a, one), (b, two)):
        got = client.get(f"/api/objects/{kind}/{row['id']}", headers=admin.headers).json()
        assert got["object"]["properties"]["country"] == "한국"


def test_이름을_바꾸는_동안_옛_이름으로_들어온_객체도_바꾼다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """덩어리째 고치는 동안(작업이면 몇 분) 옛 정의를 보고 옛 이름으로 들어온 객체가 지나간
    자리에 남지 않는다 — 한 바퀴가 끝나면 처음부터 다시 훑는다."""
    from app.modules.objects import rewrite
    from app.modules.ontology import codebook
    from tests.api.test_rename import _late_object

    part, _ = _part(client, admin)
    type_id = _owner(db, part).id
    db.rollback()
    monkeypatch.setattr(codebook, "CHUNK", 1)
    real = rewrite.write_key
    late: list[uuid.UUID] = []

    def racing(session: Session, key: str, rows: Any) -> None:
        real(session, key, rows)
        if not late:
            late.append(_late_object(type_id, {"material": "스틸"}))

    monkeypatch.setattr(rewrite, "write_key", racing)
    done = client.post(
        RENAME.format(part=part),
        json={"from": "스틸", "to": "강", "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200 and done.json()["applied"] is True, done.text
    assert late, "고치는 사이에 객체를 넣지 못했다"
    assert _material(client, admin, part, str(late[0])) == "강"
    assert done.json()["objects_with_value"] == 3


def test_공통_속성_이름을_바꾸는_동안_앞서_끝낸_구현_타입에_들어온_객체도_바꾼다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """구현 타입을 차례로 바꾸는 동안 앞서 끝낸 타입에 옛 이름으로 들어온 값 — 커밋 바로 앞에서
    한 번 더 훑는다."""
    from app.modules.ontology import codebook
    from tests.api.test_interfaces import COUNTRY, _add_common, _make_interface
    from tests.api.test_rename import _late_object

    iface = _make_interface(client, admin)
    _add_common(client, admin, iface, **COUNTRY).raise_for_status()
    kinds = sorted(_make_type(client, admin, interface_slugs=[iface]) for _ in range(2))
    for kind in kinds:
        _make_object(client, admin, kind, label="KR 하나", properties={"country": "KR"})
    first = _owner(db, kinds[0]).id
    db.rollback()
    real = codebook.rename_stored
    calls: list[str] = []
    late: list[uuid.UUID] = []

    def racing(session: Session, user: Any, owner: ObjectType, *args: Any, **kw: Any) -> int:
        calls.append(owner.slug)
        if len(calls) == 2 and not late:
            # 뒤 타입을 바꾸기 시작할 때 — 앞 타입에 옛 이름의 객체가 들어온다.
            late.append(_late_object(first, {"country": "KR"}))
        return real(session, user, owner, *args, **kw)

    monkeypatch.setattr(codebook, "rename_stored", racing)
    done = client.post(
        f"/api/ontology/interfaces/{iface}/properties/country/rename-option",
        json={"from": "KR", "to": "한국", "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200 and done.json()["applied"] is True, done.text
    assert late and calls[:2] == kinds, calls
    got = client.get(f"/api/objects/{kinds[0]}/{late[0]}", headers=admin.headers).json()
    assert got["object"]["properties"]["country"] == "한국"


def test_고를_값에_없는_저장값은_몇_개까지만_적는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """글 칸을 잘못 고른 승격이면 그런 값이 수만 가지다 — 오류 한 줄이 수 MB 가 되지 않게,
    가나다 차례로 몇 개까지만 적고 더 있다고 말한다."""
    from app.modules.ontology import codebook

    monkeypatch.setattr(codebook, "STRAY_SHOWN", 2)
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(
        client,
        admin,
        part,
        key="material",
        label="재질",
        data_type="enum",
        enum_options=["steel"],
    )
    for value in ("zinc", "bronze", "copper"):
        made = _make_object(client, admin, part, label=value, properties={"material": "steel"})
        # 고를 값에 없는 값 — 정의가 바뀌기 전에 들어온 것처럼 저장값만 바꿔 둔다.
        db.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == uuid.UUID(made["id"]))
            .values(properties={"material": value})
        )
    db.commit()
    plan = client.post(
        PROMOTE.format(part=part),
        json={"new_slug": f"m_{part[-6:]}", "new_label": "재질"},
        headers=admin.headers,
    ).json()
    stray = next(one for one in plan["errors"] if "고를 값에 없는" in one)
    assert "bronze, copper …" in stray and "zinc" not in stray, stray
