"""받는 쪽에 옛 이름을 함께(ADR 0108 §3) — 코어 카탈로그의 옛 이름과 코어 구독의 이어 받기.

허브가 공개 타입의 slug · 속성 키 · 관계 종류 slug 를 바꾸면, 코어 카탈로그에서 옛 이름이
사라지고 새 이름이 처음 보는 것으로 선다. 코어 구독(ADR 0085)으로 받는 쌍둥이는 옛 타입을
「공개 해제 → 수신 중지」 로 읽고 새 타입을 「늘어나는 정의」 로 더해 **처음부터 다시 받아**,
같은 객체가 그 설치의 두 타입에 살았다(v0.4.104 부터의 빈틈).

허브와 쌍둥이를 한 시험 DB 에 두고 httpx 가 `hub<tag>` ↔ `twin<tag>` 만 바꾼다
(`test_core_subscription.Hub`). 관계 종류 slug · 공통 속성 키를 바꾸는 길은 아직 없어(ADR 0108
§1) 그 일이 남길 것 — 정의 · 선의 이름과 감사 기록 — 을 시험이 직접 적는다.

지키는 것:

- 카탈로그가 이름이 바뀐 적 있는 타입 · 속성 · 관계 종류에 옛 이름을 옛 것부터 싣고(지금
  이름은 빼고), 그것이 판(`revision`)에 든다. 정의 창구(`sp-definitions`)도 같은 옛 이름을
  싣는다. 공통 속성은 인터페이스에서 바꾼 기록을 따른다.
- 구독은 새 이름을 옛 이름으로 받던 것으로 **이어 받는다** — 소스의 엔터티 · 칸 대응 · 선의
  종류를 새 이름으로 돌리고, 이 설치의 타입 · 칸 이름은 그대로 둔다. 수신 중지 · 새로 더하기
  · 처음부터 다시 받기를 하지 않는다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.database import SessionLocal
from app.modules.datasources.models import CoreSubscription
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.ontology.models import ObjectInterface, ObjectType, PropertyDef, RelationType
from app.shared import audit
from tests.api.conftest import Signed, bundle_import, clock_settled
from tests.api.test_core_subscribe import _names
from tests.api.test_core_subscription import (
    Hub,
    _check,
    _count,
    _one,
    _sources,
    _subscribed,
    _value,
    world,
)

__all__ = ["world"]  # 픽스처 — 이 모듈에서 쓴다.


def _catalog(client: TestClient, admin: Signed, tag: str) -> dict[str, Any]:
    got = client.get("/api/core", headers=admin.headers)
    assert got.status_code == 200, got.text
    body = dict(got.json())
    body["types"] = [one for one in body["types"] if f"hub{tag}" in one["slug"]]
    return body


def _type_of(catalog: dict[str, Any], slug: str) -> dict[str, Any]:
    return next(one for one in catalog["types"] if one["slug"] == slug)


def _rename_type(client: TestClient, admin: Signed, slug: str, to: str) -> None:
    done = client.post(
        f"/api/ontology/types/{slug}/rename",
        json={"to": to, "apply": True, "accept_core": True},
        headers=admin.headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is True, done.json()


def _rename_key(client: TestClient, admin: Signed, slug: str, key: str, to: str) -> None:
    done = client.post(
        f"/api/ontology/types/{slug}/properties/{key}/rename-key",
        json={"to": to, "apply": True, "accept_core": True},
        headers=admin.headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is True, done.json()


def _rename_relation(slug: str, to: str) -> None:
    """관계 종류 slug 바꾸기가 남길 것(ADR 0108 §1) — 정의 · 선의 slug 와 감사 기록."""
    with SessionLocal() as db:
        kind = db.scalar(select(RelationType).where(RelationType.slug == slug))
        assert kind is not None
        kind.slug = to
        db.flush()  # 선의 트리거가 종류를 새 slug 로 찾는다
        db.execute(
            update(ObjectRelation)
            .where(ObjectRelation.relation == slug)
            # 선의 바뀐 때는 안 올린다(ADR 0108 §2 — 값이 바뀐 것이 아니다).
            .values(relation=to, updated_at=ObjectRelation.updated_at)
            .execution_options(synchronize_session=False)
        )
        audit.record(
            db,
            action="ontology.relation.rename",
            actor=None,
            target_table="relation_types",
            target_id=kind.id,
            target_label=slug,
            changes={"from": slug, "to": to},
        )
        db.commit()


def _types_named(slug: str) -> int:
    with SessionLocal() as db:
        return int(
            db.scalar(
                select(func.count()).select_from(ObjectType).where(ObjectType.slug == slug)
            )
            or 0
        )


def _props_of(slug: str) -> set[str]:
    with SessionLocal() as db:
        type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
        return set(
            db.scalars(
                select(PropertyDef.key).where(
                    PropertyDef.owner_kind == "type", PropertyDef.owner_id == type_id
                )
            )
        )


def _edges(relation: str) -> int:
    with SessionLocal() as db:
        return int(
            db.scalar(
                select(func.count())
                .select_from(ObjectRelation)
                .where(ObjectRelation.relation == relation)
            )
            or 0
        )


def _object_id(slug: str, key: str) -> str:
    with SessionLocal() as db:
        type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
        found = db.scalar(
            select(ObjectInstance.id).where(
                ObjectInstance.type_id == type_id, ObjectInstance.key == key
            )
        )
        assert found is not None
        return str(found)


def _pulled(hub: Hub, start: int, part: str) -> list[Any]:
    """`start` 뒤에 쌍둥이가 그 주소(`/core/<slug>` …)로 물은 것."""
    return [one for one in hub.seen[start:] if part in one.url.path]


def _since_only(asked: list[Any]) -> bool:
    """모두 받은 자리(`since`)부터 물었나 — 처음부터 다시 받으면 `since` 가 빈다."""
    return bool(asked) and all(one.url.params.get("since") for one in asked)


# --- 허브: 카탈로그 · 정의 창구의 옛 이름 -------------------------------------------


def test_카탈로그는_이름이_바뀐_타입과_칸과_관계_종류에_옛_이름을_싣고_판이_바뀐다(
    client: TestClient, admin: Signed, world: tuple[str, Hub]
) -> None:
    tag, _ = world
    n = _names(tag, "hub")
    before = _catalog(client, admin, tag)
    part = _type_of(before, n["part"])
    assert part["previous_slugs"] == []
    assert all(one["previous_keys"] == [] for one in part["properties"])
    assert all(one["previous_slugs"] == [] for one in part["relation_kinds"])

    # 타입 slug 는 두 번(a → b → c), 칸 키 · 관계 종류 slug 는 한 번.
    mid, last, assy = f"comphub{tag}", f"unithub{tag}", f"assyhub{tag}"
    _rename_type(client, admin, n["part"], mid)
    _rename_type(client, admin, mid, last)
    _rename_key(client, admin, last, "material", "mat")
    _rename_relation(n["bom"], assy)

    after = _catalog(client, admin, tag)
    unit = _type_of(after, last)
    assert unit["previous_slugs"] == [n["part"], mid]  # 옛 것부터, 지금 slug 는 빼고
    assert {one["key"]: one["previous_keys"] for one in unit["properties"]} == {
        "mat": ["material"]
    }
    assert {one["slug"]: one["previous_slugs"] for one in unit["relation_kinds"]} == {
        assy: [n["bom"]]
    }
    assert _type_of(after, n["material"])["previous_slugs"] == []  # 바뀐 적 없는 것은 빈 목록

    # 정의 창구도 같은 옛 이름을 싣는다 — 정의(`ontology`)에는 칸을 더하지 않고 옆에 따로.
    defs = client.get(
        "/api/core/sp-definitions", params={"groups": n["group"]}, headers=admin.headers
    ).json()
    assert defs["previous"]["types"] == {last: [n["part"], mid]}
    assert defs["previous"]["properties"] == {f"{last}.mat": ["material"]}
    assert defs["previous"]["relation_types"] == {assy: [n["bom"]]}
    assert all("previous_slugs" not in one for one in defs["ontology"]["types"])
    same = client.get(
        "/api/core/sp-definitions",
        params={"groups": n["group"], "known": defs["mark"]},
        headers=admin.headers,
    ).json()
    assert same["changed"] is False and same["previous"]["types"] == {}

    # 판에 옛 이름이 든다 — 되돌려 바꾸면 이름은 처음과 같아도 판이 다르다(받는 쪽이 정의를
    # 다시 읽고, 거기서 옛 이름을 본다).
    _rename_type(client, admin, last, n["part"])
    _rename_key(client, admin, n["part"], "mat", "material")
    _rename_relation(assy, n["bom"])
    back = _catalog(client, admin, tag)
    part = _type_of(back, n["part"])
    assert part["previous_slugs"] == [mid, last]
    assert {one["key"]: one["previous_keys"] for one in part["properties"]} == {
        "material": ["mat"]
    }
    assert [one["previous_slugs"] for one in part["relation_kinds"]] == [[assy]]
    assert back["revision"] != before["revision"]


def test_공통_속성의_옛_키는_인터페이스에서_바꾼_기록을_따른다(
    client: TestClient, admin: Signed, world: tuple[str, Hub]
) -> None:
    tag, _ = world
    n = _names(tag, "hub")
    iface = f"ifhub{tag}"
    made = client.post(
        "/api/ontology/interfaces",
        json={"slug": iface, "label": "공통"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    common = client.post(
        f"/api/ontology/interfaces/{iface}/properties",
        json={"key": "code", "label": "코드", "data_type": "text"},
        headers=admin.headers,
    )
    assert common.status_code == 201, common.text
    implemented = client.patch(
        f"/api/ontology/types/{n['part']}",
        json={"interface_slugs": [iface]},
        headers=admin.headers,
    )
    assert implemented.status_code == 200, implemented.text

    # 공통 속성 키 바꾸기가 남길 것(ADR 0108 §1) — 인터페이스 · 구현 타입의 칸과 감사 기록.
    with SessionLocal() as db:
        found = db.scalar(select(ObjectInterface).where(ObjectInterface.slug == iface))
        part_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == n["part"]))
        assert found is not None and part_id is not None
        db.execute(
            update(PropertyDef)
            .where(PropertyDef.owner_id.in_([found.id, part_id]), PropertyDef.key == "code")
            .values(key="serial")
            .execution_options(synchronize_session=False)
        )
        audit.record(
            db,
            action="ontology.interface_property.rename",
            actor=None,
            target_table="object_interfaces",
            target_id=found.id,
            target_label=f"{iface}.code",
            changes={"from": "code", "to": "serial"},
        )
        db.commit()

    part = _type_of(_catalog(client, admin, tag), n["part"])
    assert {one["key"]: one["previous_keys"] for one in part["properties"]} == {
        "material": [],
        "serial": ["code"],
    }
    defs = client.get(
        "/api/core/sp-definitions", params={"groups": n["group"]}, headers=admin.headers
    ).json()
    assert defs["previous"]["properties"] == {
        f"{iface}.serial": ["code"],
        f"{n['part']}.serial": ["code"],
    }


# --- 쌍둥이: 코어 구독이 이어 받는다 ------------------------------------------------


def test_허브가_타입_slug_를_바꾸면_구독은_같은_타입으로_이어_받는다(
    client: TestClient, admin: Signed, world: tuple[str, Hub]
) -> None:
    """고치기 전에는 옛 타입의 소스를 「공개 해제」 로 끄고 새 slug 의 타입을 새로 세워
    처음부터 다시 받았다 — 같은 부품 셋이 이 설치의 두 타입에 살았다."""
    tag, hub = world
    n, twin = _names(tag, "hub"), _names(tag, "twin")
    comp = f"comptwin{tag}"
    made = _subscribed(client, admin, twin["group"])
    part_source = _sources(made["id"])[twin["part"]]
    assert _count(twin["part"]) == 3

    clock_settled()
    _rename_type(client, admin, n["part"], f"comphub{tag}")
    asked = len(hub.seen)
    got = _check(client, admin, made["id"])

    # 이 설치의 타입은 그대로 — 새 slug 의 타입을 세우지 않고, 옛 타입의 소스를 끄지 않는다.
    assert _types_named(comp) == 0, got
    assert got["created"] == [] and got["paused"] == [], got
    assert got["restarted"] == [] and got["followed"] == [part_source.slug], got
    sources = _sources(made["id"])
    assert set(sources) == {twin["material"], comp}, sources
    followed = sources[comp]
    assert followed.id == part_source.id and followed.is_active
    assert followed.type_id == part_source.type_id
    # 처음부터 다시 받지 않는다 — 새 slug 의 행 · 선을 받은 자리(`since`)부터 묻는다.
    assert _since_only(_pulled(hub, asked, f"/core/{comp}"))
    assert any(comp in one and "이어 받습니다" in one for one in got["notes"]), got
    assert not any("수신을 중지" in one for one in got["notes"]), got
    assert _count(twin["part"]) == 3
    with SessionLocal() as db:
        row = db.get(CoreSubscription, uuid.UUID(made["id"]))
        assert row is not None
        assert (row.state or {}).get("names") == {"types": {twin["part"]: comp}}
        # 선을 받을 때 도착 타입을 이 설치의 이름으로 — 소스마다 같은 대응.
        assert (followed.options or {}).get("hub_names") == {"types": {comp: twin["part"]}}

    # 허브의 새 이름으로 고친 것 · 새로 생긴 것 · 새 선이 이 설치의 옛 타입 · 종류에 온다.
    clock_settled()
    bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": f"comphub{tag}",
                    "rows": [
                        {"key": "A", "label": "부품 A 새 이름"},
                        {"key": "D", "label": "부품 D", "material": "AL"},
                    ],
                }
            ],
            "relations": [
                {
                    "type_slug": f"comphub{tag}",
                    "rows": [
                        {
                            "src": "D",
                            "relation": n["bom"],
                            "dst": "A",
                            "valid_from": "2026-01-01",
                            "properties": {"qty": 4},
                        }
                    ],
                }
            ],
            "apply": True,
        },
    )
    again = _check(client, admin, made["id"])
    assert again["created"] == [] and again["paused"] == [] and again["followed"] == []
    assert _types_named(comp) == 0
    assert _count(twin["part"]) == 4
    assert _value(twin["part"], "D", "material") == _object_id(twin["material"], "AL")
    assert _one(client, admin, made["id"])["last_status"] == "ok"
    with SessionLocal() as db:
        type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == twin["part"]))
        renamed = db.scalar(
            select(ObjectInstance.label).where(
                ObjectInstance.type_id == type_id, ObjectInstance.key == "A"
            )
        )
    assert renamed == "부품 A 새 이름"
    assert _edges(twin["bom"]) == 3  # 끝이 새 slug 로 온 선도 이 설치의 종류 · 타입으로


def test_허브가_칸_키를_바꾸면_구독은_같은_칸으로_이어_받는다(
    client: TestClient, admin: Signed, world: tuple[str, Hub]
) -> None:
    """고치기 전에는 새 키를 새 칸으로 세우고, 옛 키를 칸 대응에서 빼고, 새 칸이 허브에 생긴
    때가 받은 자리보다 앞이라 그 타입을 처음부터 다시 받았다 — 값은 새 칸에, 옛 칸은 멈췄다."""
    tag, hub = world
    n, twin = _names(tag, "hub"), _names(tag, "twin")
    made = _subscribed(client, admin, twin["group"])

    clock_settled()
    _rename_key(client, admin, n["part"], "material", "mat")
    asked = len(hub.seen)
    got = _check(client, admin, made["id"])

    assert got["restarted"] == [] and got["created"] == [] and got["paused"] == [], got
    assert _props_of(twin["part"]) == {"material"}  # 이 설치의 칸 이름은 그대로
    source = _sources(made["id"])[twin["part"]]
    columns = {one["source"]: one["target"] for one in source.mapping["columns"]}
    assert columns.get("mat") == "properties.material", columns
    assert "material" not in columns
    assert any("mat" in one and "이어 받습니다" in one for one in got["notes"]), got
    assert _since_only(_pulled(hub, asked, f"/core/{twin['part']}"))
    with SessionLocal() as db:
        row = db.get(CoreSubscription, uuid.UUID(made["id"]))
        assert row is not None
        assert (row.state or {}).get("names") == {"keys": {twin["part"]: {"material": "mat"}}}

    # 허브가 새 키로 고친 값이 이 설치의 옛 칸에 온다.
    clock_settled()
    bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": n["part"],
                    "rows": [{"key": "B", "label": "부품 B", "mat": "AL"}],
                }
            ],
            "apply": True,
        },
    )
    again = _check(client, admin, made["id"])
    assert again["restarted"] == [], again
    assert _props_of(twin["part"]) == {"material"}
    assert _value(twin["part"], "B", "material") == _object_id(twin["material"], "AL")


def test_허브가_관계_종류_slug_를_바꾸면_구독은_같은_종류로_선을_이어_받는다(
    client: TestClient, admin: Signed, world: tuple[str, Hub]
) -> None:
    """고치기 전에는 새 slug 의 관계 종류를 새로 세우고, 「받는 관계 종류가 늘었다」 로 선을
    처음부터 다시 받아 같은 선이 두 종류로 섰다."""
    tag, hub = world
    n, twin = _names(tag, "hub"), _names(tag, "twin")
    assy = f"assytwin{tag}"
    made = _subscribed(client, admin, twin["group"])
    assert _edges(twin["bom"]) == 2

    clock_settled()
    _rename_relation(n["bom"], f"assyhub{tag}")
    asked = len(hub.seen)
    got = _check(client, admin, made["id"])

    assert got["restarted"] == [] and got["created"] == [], got
    assert not any("다시 받습니다" in one for one in got["notes"]), got
    with SessionLocal() as db:
        assert db.scalar(select(RelationType).where(RelationType.slug == assy)) is None
    assert _edges(twin["bom"]) == 2 and _edges(assy) == 0
    assert _since_only(_pulled(hub, asked, f"/core/{twin['part']}/relations"))
    source = _sources(made["id"])[twin["part"]]
    assert (source.options or {}).get("hub_names") == {"kinds": {assy: twin["bom"]}}

    # 허브의 새 slug 로 이은 선이 이 설치의 종류로 온다.
    clock_settled()
    bundle_import(
        client,
        admin,
        {
            "relations": [
                {
                    "type_slug": n["part"],
                    "rows": [
                        {
                            "src": "B",
                            "relation": f"assyhub{tag}",
                            "dst": "C",
                            "valid_from": "2026-01-01",
                            "properties": {"qty": 3},
                        }
                    ],
                }
            ],
            "apply": True,
        },
    )
    again = _check(client, admin, made["id"])
    assert again["restarted"] == [], again
    assert _edges(twin["bom"]) == 3 and _edges(assy) == 0
    assert _one(client, admin, made["id"])["last_status"] == "ok"
