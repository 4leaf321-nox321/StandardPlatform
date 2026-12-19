"""이름 바꾸기 넓히기(ADR 0108) — 관계 종류 · 인터페이스 slug, 공통 속성 · 관계 속성 키.

- 관계 종류 slug: 정의 · 관계 · 주소의 걸음 · 트리 설정이 함께 바뀌고, 관계의 `updated_at` 은
  그대로.
- 관계 속성 키: 관계마다의 값 · 수량 칸 · 주소의 관계 속성(`~키`).
- 인터페이스 slug: 구현 타입의 목록 · 참조 칸의 대상 · 관계 종류의 끝.
- 공통 속성 키: 인터페이스와 구현 타입 **전부**의 정의 · 객체 값 · 화면 설정, 이력은 새 키로.
- 막는 것: 이미 있는 이름, 선 한 줄의 칸 이름, 같은 키를 다른 인터페이스도 정함.
- 선이 많으면 작업으로 — 지문이 같을 때만 적용.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.ontology.models import ObjectType, RelationType
from tests.api.conftest import Signed, finish_job
from tests.api.test_ontology import _link, _make_object, _make_property, _make_type


def _hex() -> str:
    return uuid.uuid4().hex[:8]


def _post(client: TestClient, admin: Signed, path: str, **body: Any) -> Any:
    return client.post(f"/api/ontology/{path}", json=body, headers=admin.headers)


def _bom(client: TestClient, admin: Signed) -> dict[str, Any]:
    """부품끼리의 「구성」 관계(속성 qty · memo, 수량 칸 qty)와 관계 하나 — 트리 · 뷰가 그
    관계 종류를 쓴다."""
    part = _make_type(client, admin, label=f"부품 {_hex()}", key_policy="optional")
    _make_property(client, admin, part, key="w", label="무게", data_type="number")
    kind = f"bom_{_hex()}"
    made = client.post(
        "/api/ontology/import",
        json={
            "relation_types": [
                {
                    "slug": kind,
                    "label": f"구성 {_hex()}",
                    "inverse_label": "구성품",
                    "src_type_slugs": [part],
                    "dst_type_slugs": [part],
                    "properties": [
                        {"key": "qty", "label": "수량", "data_type": "number"},
                        {"key": "memo", "label": "메모", "data_type": "text"},
                    ],
                }
            ]
        },
        params={"dry_run": "false"},
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    got = client.patch(
        f"/api/ontology/relation-types/{kind}",
        json={"quantity_key": "qty"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    top = _make_object(client, admin, part, label="조립품")
    bolt = _make_object(client, admin, part, label="볼트", properties={"w": 2})
    linked = _link(client, admin, part, top["id"], kind, bolt["id"], properties={"qty": 4})
    assert linked.status_code == 201, linked.text
    tree = client.patch(
        f"/api/ontology/types/{part}",
        json={"list_view": {"tree": {"relation": kind, "parent": "src"}}},
        headers=admin.headers,
    )
    assert tree.status_code == 200, tree.text
    view = client.post(
        f"/api/objects/{part}/views",
        json={
            "name": "구성품 있음",
            "query": {
                "q": "",
                "conditions": [{"field": f"out.{kind}.label", "op": "notempty"}],
            },
        },
        headers=admin.headers,
    )
    assert view.status_code == 201, view.text
    return {"part": part, "kind": kind, "top": top["id"], "bolt": bolt["id"]}


def _view_fields(client: TestClient, admin: Signed, slug: str) -> dict[str, list[str]]:
    rows = client.get(f"/api/objects/{slug}/views", headers=admin.headers).json()
    return {one["name"]: [c["field"] for c in one["query"]["conditions"]] for one in rows}


def _places(plan: dict[str, Any]) -> dict[str, int]:
    return {one["what"]: one["count"] for one in plan["places"]}


def _audits(db: Session, action: str, target: Any) -> list[AuditEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == action, AuditEntry.target_id == target
            )
        )
    )


# --- 관계 종류 slug ------------------------------------------------------------------


def test_관계_종류_slug_를_바꾸면_선_주소_트리가_함께_바뀌고_선의_수정_때는_그대로다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _bom(client, admin)
    part, kind = w["part"], w["kind"]
    edge = db.scalar(select(ObjectRelation).where(ObjectRelation.relation == kind))
    assert edge is not None
    edge_id, before = edge.id, edge.updated_at

    to = f"made_of_{_hex()}"
    plan = _post(client, admin, f"relation-types/{kind}/rename", to=to)
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["kind"] == "relation" and body["errors"] == [] and not body["applied"], body
    places = _places(body)
    assert places["관계"] == 1 and places["관계 종류 정의"] == 1, places
    assert places["저장된 뷰(조건 · 통계 기준)"] == 1, places
    assert places["타입 목록 화면 설정(열 · 정렬 · 트리 · 롤업)"] == 1, places
    assert body["objects"] == 1 and body["fingerprint"]
    # 계획은 아무것도 안 바꾼다.
    db.expire_all()
    assert db.scalar(select(RelationType.id).where(RelationType.slug == kind)) is not None

    done = _post(
        client,
        admin,
        f"relation-types/{kind}/rename",
        to=to,
        apply=True,
        expected_fingerprint=body["fingerprint"],
    )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is True and done.json()["snapshot_id"]

    db.expire_all()
    moved = db.get(ObjectRelation, edge_id)
    assert moved is not None and moved.relation == to
    assert moved.updated_at == before
    assert moved.properties == {"qty": 4}
    row = db.scalar(select(RelationType).where(RelationType.slug == to))
    assert row is not None
    owner = db.scalar(select(ObjectType).where(ObjectType.slug == part))
    assert owner is not None and owner.list_view["tree"]["relation"] == to
    assert _view_fields(client, admin, part)["구성품 있음"] == [f"out.{to}.label"]
    audit = _audits(db, "ontology.relation.rename", row.id)
    assert len(audit) == 1 and audit[0].changes["from"] == kind
    assert audit[0].changes["to"] == to

    # 옛 slug 는 없다 · 이미 있는 slug 로는 못 바꾼다.
    gone = _post(client, admin, f"relation-types/{kind}/rename", to=f"x_{_hex()}")
    assert gone.status_code == 404, gone.text
    other = f"other_{_hex()}"
    assert (
        client.post(
            "/api/ontology/relation-types",
            json={"slug": other, "label": f"다른 {_hex()}"},
            headers=admin.headers,
        ).status_code
        == 201
    )
    taken = _post(client, admin, f"relation-types/{to}/rename", to=other).json()
    assert any("이미 「" in one for one in taken["errors"]), taken
    same = _post(client, admin, f"relation-types/{to}/rename", to=to)
    assert same.status_code == 422 and "ONTOLOGY-0104" in same.text, same.text


def test_원천이_잠근_관계_종류는_이름을_바꾸지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _bom(client, admin)
    row = db.scalar(select(RelationType).where(RelationType.slug == w["kind"]))
    assert row is not None
    row.managed_by = "hub"
    db.commit()
    plan = _post(client, admin, f"relation-types/{w['kind']}/rename", to=f"m_{_hex()}").json()
    assert any("hub 가 관리하는" in one for one in plan["errors"]), plan
    applied = _post(
        client, admin, f"relation-types/{w['kind']}/rename", to=f"m_{_hex()}", apply=True
    ).json()
    assert applied["applied"] is False


# --- 관계 칸 키 -----------------------------------------------------------------------


def test_관계_칸_키를_바꾸면_선의_값_수량_칸_주소의_선의_칸이_바뀐다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _bom(client, admin)
    part, kind = w["part"], w["kind"]
    view = client.post(
        f"/api/objects/{part}/views",
        json={
            "name": "수량 있음",
            "query": {"q": "", "conditions": [{"field": f"out.{kind}~qty", "op": "notempty"}]},
        },
        headers=admin.headers,
    )
    assert view.status_code == 201, view.text
    path = f"relation-types/{kind}/properties/qty/rename-key"

    for bad, words in (("memo", "이미 키"), ("src", "끝점 · 근거 · 기간")):
        refused = _post(client, admin, path, to=bad).json()
        assert any(words in one for one in refused["errors"]), refused

    plan = _post(client, admin, path, to="quantity").json()
    assert plan["kind"] == "relation_property" and plan["errors"] == [], plan
    places = _places(plan)
    assert places["관계의 값"] == 1 and places["관계 종류 설정(수량 칸)"] == 1, places
    done = _post(client, admin, path, to="quantity", apply=True)
    assert done.status_code == 200, done.text

    db.expire_all()
    edge = db.scalar(select(ObjectRelation).where(ObjectRelation.relation == kind))
    assert edge is not None and edge.properties == {"quantity": 4}
    row = db.scalar(select(RelationType).where(RelationType.slug == kind))
    assert row is not None and row.quantity_key == "quantity"
    fields = _view_fields(client, admin, part)
    assert fields["수량 있음"] == [f"out.{kind}~quantity"]
    # 관계의 걸음은 그대로다(바꾼 것은 선의 칸).
    assert fields["구성품 있음"] == [f"out.{kind}.label"]
    audit = _audits(db, "ontology.relation_property.rename", row.id)
    assert len(audit) == 1 and audit[0].changes["from"] == "qty"
    missing = _post(client, admin, f"relation-types/{kind}/properties/qty/rename-key", to="n")
    assert missing.status_code == 404 and "ONTOLOGY-0118" in missing.text, missing.text


# --- 인터페이스 -----------------------------------------------------------------------


def _iface(client: TestClient, admin: Signed, **kw: Any) -> str:
    slug = f"equip_{_hex()}"
    made = client.post(
        "/api/ontology/interfaces",
        json={"slug": slug, "label": kw.pop("label", f"설비 {_hex()}"), **kw},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return slug


def _common(client: TestClient, admin: Signed, iface: str, key: str) -> None:
    made = client.post(
        f"/api/ontology/interfaces/{iface}/properties",
        json={"key": key, "label": f"공통 {key}", "data_type": "text"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text


def test_인터페이스_slug_를_바꾸면_구현_타입_참조_칸_관계의_끝이_따라간다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    iface = _iface(client, admin)
    _common(client, admin, iface, "site")
    lathe = _make_type(client, admin, label=f"선반 {_hex()}", interface_slugs=[iface])
    log = _make_type(client, admin, label=f"점검 {_hex()}")
    _make_property(
        client,
        admin,
        log,
        key="target",
        label="대상",
        data_type="object_ref",
        ref_type_slug=iface,
    )
    kind = f"checks_{_hex()}"
    assert (
        client.post(
            "/api/ontology/relation-types",
            json={
                "slug": kind,
                "label": f"점검함 {_hex()}",
                "src_type_slugs": [log],
                "dst_type_slugs": [iface],
            },
            headers=admin.headers,
        ).status_code
        == 201
    )

    to = f"machine_{_hex()}"
    plan = _post(client, admin, f"interfaces/{iface}/rename", to=to).json()
    assert plan["kind"] == "interface" and plan["errors"] == [], plan
    places = _places(plan)
    assert places["구현 타입"] == 1 and places["관계 종류의 끝"] == 1, places
    assert places["이 인터페이스를 가리키는 참조 속성"] == 1, places
    done = _post(client, admin, f"interfaces/{iface}/rename", to=to, apply=True)
    assert done.status_code == 200, done.text

    db.expire_all()
    owner = db.scalar(select(ObjectType).where(ObjectType.slug == lathe))
    assert owner is not None and owner.interface_slugs == [to]
    props = client.get(f"/api/ontology/types/{log}/properties", headers=admin.headers).json()
    assert next(one for one in props if one["key"] == "target")["ref_type_slug"] == to
    row = db.scalar(select(RelationType).where(RelationType.slug == kind))
    assert row is not None and row.dst_type_slugs == [to]
    # 공통 속성은 구현 타입에 그대로 묶여 있다.
    mine = client.get(f"/api/ontology/types/{lathe}/properties", headers=admin.headers).json()
    assert next(one for one in mine if one["key"] == "site")["interface_slug"] == to

    taken = _post(client, admin, f"interfaces/{to}/rename", to=log).json()
    assert any("이미 「" in one for one in taken["errors"]), taken


def test_공통_속성_키를_바꾸면_구현_타입_전부의_값과_정의가_바뀌고_이력은_새_키로_읽는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    iface = _iface(client, admin)
    _common(client, admin, iface, "cc")
    one = _make_type(client, admin, label=f"선반 {_hex()}", interface_slugs=[iface])
    two = _make_type(client, admin, label=f"밀링 {_hex()}", interface_slugs=[iface])
    patched = client.patch(
        f"/api/ontology/types/{one}",
        json={"list_view": {"columns": ["properties.cc"]}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    a = _make_object(client, admin, one, label="A", properties={"cc": "1공장"})
    b = _make_object(client, admin, two, label="B", properties={"cc": "2공장"})
    changed = client.patch(
        f"/api/objects/{one}/{a['id']}",
        json={"properties": {"cc": "3공장"}},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text

    # 타입에서는 못 바꾼다 — 인터페이스에서 바꾸라고 말한다.
    at_type = client.post(
        f"/api/ontology/types/{one}/properties/cc/rename-key",
        json={"to": "site"},
        headers=admin.headers,
    ).json()
    assert any("인터페이스에서 바꾸면" in one for one in at_type["errors"]), at_type

    path = f"interfaces/{iface}/properties/cc/rename-key"
    plan = _post(client, admin, path, to="site").json()
    assert plan["kind"] == "interface_property" and plan["errors"] == [], plan
    places = _places(plan)
    assert places["객체 값"] == 2 and places["속성 정의"] == 2, places
    assert places["공통 속성 정의"] == 1 and places["구현 타입"] == 2, places
    assert plan["objects"] == 2
    done = _post(client, admin, path, to="site", apply=True)
    assert done.status_code == 200, done.text

    db.expire_all()
    for slug, oid, value in ((one, a["id"], "3공장"), (two, b["id"], "2공장")):
        row = db.get(ObjectInstance, uuid.UUID(oid))
        assert row is not None and row.properties.get("site") == value
        assert "cc" not in row.properties
        props = client.get(f"/api/ontology/types/{slug}/properties", headers=admin.headers)
        found = {p["key"]: p for p in props.json()}
        assert "cc" not in found and found["site"]["interface_slug"] == iface
    common = client.get(f"/api/ontology/interfaces/{iface}/properties", headers=admin.headers)
    assert [p["key"] for p in common.json()] == ["site"], common.text
    owner = db.scalar(select(ObjectType).where(ObjectType.slug == one))
    assert owner is not None and owner.list_view["columns"] == ["properties.site"]
    assert len(_audits(db, "ontology.property.rename", owner.id)) == 1
    history = client.get(f"/api/objects/{one}/{a['id']}/history", headers=admin.headers)
    assert history.status_code == 200, history.text
    assert "site" in history.text and '"cc"' not in history.text


def test_같은_키를_다른_인터페이스도_정하면_공통_속성_키를_바꾸지_않는다(
    client: TestClient, admin: Signed
) -> None:
    first = _iface(client, admin)
    second = _iface(client, admin)
    _common(client, admin, first, "cc")
    _common(client, admin, second, "cc")
    _make_type(client, admin, label=f"선반 {_hex()}", interface_slugs=[first, second])
    plan = _post(
        client, admin, f"interfaces/{first}/properties/cc/rename-key", to="site"
    ).json()
    assert any("다른 인터페이스" in one for one in plan["errors"]), plan


# --- 작업으로 -------------------------------------------------------------------------


def test_선이_많으면_관계_종류_slug_변경을_작업으로_계획하고_적용한다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.ontology import rename

    monkeypatch.setattr(rename, "INLINE_OBJECTS", 0)
    w = _bom(client, admin)
    kind = w["kind"]
    to = f"made_of_{_hex()}"
    big = _post(client, admin, f"relation-types/{kind}/rename", to=to, apply=True)
    assert big.status_code == 409 and "ONTOLOGY-0105" in big.text, big.text
    job_path = big.json()["error"]["details"]["job_path"]
    assert job_path.endswith(f"/relation-types/{kind}/rename/job")
    made = client.post(job_path, json={"to": to}, headers=admin.headers)
    assert made.status_code == 202, made.text
    plan = finish_job(client, admin, made.json())
    assert plan["status"] == "done" and plan["result"]["applied"] is False, plan
    assert plan["result"]["kind"] == "relation"
    applied = client.post(f"/api/jobs/{plan['id']}/apply", headers=admin.headers)
    assert applied.status_code == 202, applied.text
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    db.expire_all()
    assert db.scalar(select(ObjectRelation.relation).where(ObjectRelation.relation == to))


# --- 검토에서 나온 것(2026-12-06) ----------------------------------------------------------


def test_데이터_소스의_관계_대응은_value_column_모양으로_적혀도_따라간다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """저장된 관계 대응은 받은 그대로라 `"relation": {"value": …}` · `{"column": …}` 도 온다.
    글자만 보면 고정 종류의 소스가 옛 이름으로 남아 다음 동기화가 모두 오류가 된다."""
    from app.modules.datasources.models import DataSource

    w = _bom(client, admin)
    part, kind = w["part"], w["kind"]
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == part))
    assert type_id is not None
    ends = {"src": {"column": "s"}, "dst": {"column": "d"}}
    fixed = DataSource(
        slug=f"e_{_hex()}",
        name="고정 종류",
        entity_set="E",
        type_id=type_id,
        mapping={
            "relations": {
                **ends,
                "relation": {"value": kind},
                "properties": {"qty": {"column": "q"}},
            }
        },
    )
    by_row = DataSource(
        slug=f"e_{_hex()}",
        name="행마다 종류",
        entity_set="E",
        type_id=type_id,
        mapping={
            "relations": {
                **ends,
                "relation": {"column": "k"},
                "properties": {"qty": {"column": "q"}},
            }
        },
    )
    db.add_all([fixed, by_row])
    db.commit()
    fixed_id, by_row_id = fixed.id, by_row.id

    plan = _post(
        client, admin, f"relation-types/{kind}/properties/qty/rename-key", to="amount"
    )
    body = plan.json()
    assert _places(body)["데이터 소스의 관계 대응 · 기다리는 관계"] >= 1, body
    assert any("관계 속성 「qty」 를 대응한 데이터" in one for one in body["warnings"]), body
    done = _post(
        client,
        admin,
        f"relation-types/{kind}/properties/qty/rename-key",
        to="amount",
        apply=True,
    )
    assert done.status_code == 200, done.text

    to = f"made_{_hex()}"
    plan = _post(client, admin, f"relation-types/{kind}/rename", to=to).json()
    assert any("행마다 관계 종류를 정하는 데이터 소스" in one for one in plan["warnings"]), (
        plan
    )
    done = _post(client, admin, f"relation-types/{kind}/rename", to=to, apply=True)
    assert done.status_code == 200, done.text

    db.expire_all()
    got = db.get(DataSource, fixed_id)
    assert got is not None
    assert got.mapping["relations"]["relation"] == {"value": to}
    assert got.mapping["relations"]["properties"] == {"amount": {"column": "q"}}
    untouched = db.get(DataSource, by_row_id)
    assert untouched is not None
    assert untouched.mapping["relations"]["relation"] == {"column": "k"}
    assert untouched.mapping["relations"]["properties"] == {"qty": {"column": "q"}}


def test_이어받는_인터페이스를_거쳐_공개_타입이_구현하면_공개로_본다(
    client: TestClient, admin: Signed
) -> None:
    asset = _iface(client, admin)
    machine = _iface(client, admin, extends_slugs=[asset])
    lathe = _make_type(client, admin, label=f"선반 {_hex()}", interface_slugs=[machine])
    opened = client.patch(
        f"/api/ontology/types/{lathe}", json={"core": True}, headers=admin.headers
    )
    assert opened.status_code == 200, opened.text
    try:
        to = f"equipment_{_hex()}"
        plan = _post(client, admin, f"interfaces/{asset}/rename", to=to).json()
        assert plan["core"] is True, plan
        assert any("공개 타입(" in one for one in plan["warnings"]), plan
        refused = _post(client, admin, f"interfaces/{asset}/rename", to=to, apply=True)
        assert refused.status_code == 409, refused.text
        done = _post(
            client, admin, f"interfaces/{asset}/rename", to=to, apply=True, accept_core=True
        )
        assert done.status_code == 200, done.text
    finally:
        client.patch(
            f"/api/ontology/types/{lathe}", json={"core": False}, headers=admin.headers
        )


def test_예전에_지운_같은_이름_종류의_그래프_계산_결과가_남아도_slug_를_바꾼다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    from app.modules.graph.models import GraphCalcRun, GraphCalcScore

    w = _bom(client, admin)
    kind, top = w["kind"], uuid.UUID(w["top"])
    to = f"made_{_hex()}"
    run = GraphCalcRun(engine="py", status="failed")
    db.add(run)
    db.flush()
    run_id = run.id
    for relation in (kind, to):  # `to` 의 줄은 예전에 지운 같은 이름 종류가 남긴 것
        db.add(
            GraphCalcScore(
                run_id=run_id,
                metric="pagerank",
                relation=relation,
                object_id=top,
                value=1,
                rank=1,
            )
        )
    db.commit()
    try:
        done = _post(client, admin, f"relation-types/{kind}/rename", to=to, apply=True)
        assert done.status_code == 200, done.text
        db.expire_all()
        left = list(db.scalars(select(GraphCalcScore).where(GraphCalcScore.run_id == run_id)))
        assert [one.relation for one in left] == [to]
    finally:
        db.execute(delete(GraphCalcRun).where(GraphCalcRun.id == run_id))
        db.commit()


def test_끊어_옮기는_사이에_들어온_작은_id_의_줄도_다시_훑어_옮긴다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """옮기는 몇 분 동안 다른 트랜잭션이 옛 이름으로 넣은 줄 — 지나간 id 보다 작으면 한
    바퀴로는 빠진다. 처음부터 다시 훑어 옮긴다."""
    from sqlalchemy import text

    from app.modules.ontology import rename_wide

    w = _bom(client, admin)
    part, kind = w["part"], w["kind"]
    third = _make_object(client, admin, part, label="너트")
    late = uuid.UUID(int=uuid.uuid4().int >> 32)  # 앞 네 바이트가 0 — 지나간 id 보다 작다
    seen: list[uuid.UUID] = []
    for ids in rename_wide._ids_chunks(
        db,
        ObjectRelation,
        ObjectRelation.relation == kind,
        ObjectRelation.properties.has_key("qty"),
    ):
        seen.extend(ids)
        db.execute(
            text(
                "UPDATE object_relations SET properties = properties - 'qty' "
                "WHERE id = ANY(:i)"
            ),
            {"i": ids},
        )
        if late not in seen and len(seen) == 1:
            db.add(
                ObjectRelation(
                    id=late,
                    src_object_id=uuid.UUID(w["top"]),
                    dst_object_id=uuid.UUID(third["id"]),
                    relation=kind,
                    properties={"qty": 1},
                )
            )
            db.flush()
    db.rollback()
    assert seen[-1] == late and len(seen) == 2, seen


def test_공통_속성_키를_바꾸는_동안_앞서_끝낸_구현_타입에_들어온_객체도_옮긴다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """공통 속성은 구현 타입마다 차례로 값을 옮긴다 — 뒤 타입을 옮기는 동안 앞서 끝낸 타입에
    옛 키로 들어온 객체는 그 타입의 바퀴가 이미 끝나 옛 키로 남았다(2026-12-19 점검). 커밋
    바로 앞에서 한 번 더 훑는다."""
    from tests.api.test_rename import _late_object, _racing

    iface = _iface(client, admin)
    _common(client, admin, iface, "cc")
    one = _make_type(client, admin, label=f"선반 {_hex()}", interface_slugs=[iface])
    two = _make_type(client, admin, label=f"밀링 {_hex()}", interface_slugs=[iface])
    _make_object(client, admin, one, label="A", properties={"cc": "1공장"})
    _make_object(client, admin, two, label="B", properties={"cc": "2공장"})
    late = _racing(
        monkeypatch,
        lambda _owner, before: _late_object(before[0].id, {"cc": "3공장"}),
        on_call=2,
    )

    path = f"interfaces/{iface}/properties/cc/rename-key"
    done = _post(client, admin, path, to="site", apply=True)
    assert done.status_code == 200, done.text
    assert late, "뒤 타입의 값을 옮기는 사이에 객체를 넣지 못했다"
    db.expire_all()
    row = db.get(ObjectInstance, late[0])
    assert row is not None and row.properties == {"site": "3공장"}, (
        row.properties if row else None
    )
