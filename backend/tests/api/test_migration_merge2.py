"""데이터 이관 꾸러미 — 데이터가 이미 있는 설치에 넣을 때(ADR 0104 보강, 2026-12-05 두 번째
검토).

검토가 시험으로 재현한 것들을 그대로 지킨다:

- 다른 객체가 이미 쓰는 별칭은 할 일이 아니다 — 다시 적용해도 「그대로」, 고친 때도 그대로.
- 받는 쪽 병합으로 끝이 같아진 선은 잇지 않고, 하나로 모인 선은 앞 줄 하나만 남긴다(다시
  적용해도 값이 오가지 않는다). 받는 쪽에서 끊은 선은 되살리지 않는다.
- 새 선은 보통의 잇기와 같은 규칙(개수 제약)을 지킬 때만 — 계획과 적용의 수가 같다.
- 이미 확인된 별칭의 확인 이력은 그대로.
- 받는 쪽에서 삭제한 객체를 가리키는 참조는 뺀다.
- 부서 맞춤 뒤 꾸러미의 새 객체 둘이 같은 자리 · 같은 식별자면 적용을 거절한다.
- 결과 파일의 표는 여럿이 함께 산다(두 번 누르기 · 관리자 둘).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.migration import package
from app.modules.objects.models import (
    ObjectAlias,
    ObjectInstance,
    ObjectRelation,
    ObjectRelationTombstone,
)
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, finish_job
from tests.api.test_migration import _apply, _export, _repack, _uniq, _upload, _world


def _counts(plan: dict[str, Any]) -> dict[str, Any]:
    return dict(plan["result"]["counts"])


def _download(client: TestClient, admin: Signed, group: str) -> bytes:
    started = client.post(
        "/api/migration/export", json={"groups": [group]}, headers=admin.headers
    )
    done = finish_job(client, admin, started.json())
    assert done["status"] == "done", done
    got = client.get(f"/api/jobs/{done['id']}/download", headers=admin.headers)
    return bytes(got.content)


def _same_as_plan(plan: dict[str, Any], done: dict[str, Any], section: str) -> None:
    """적용의 수가 계획의 수와 같다 — 새로 · 고침 · 그대로."""
    planned = plan["result"]["counts"][section]
    applied = done["result"]["counts"][section]
    assert (planned["create"], planned["update"], planned["unchanged"]) == (
        applied["created"],
        applied["updated"],
        applied["unchanged"],
    ), (section, planned, applied)


def test_다른_객체가_쓰는_별칭은_할_일이_아니고_다시_적용해도_그대로다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    # 저자 A 는 「G. Hong」 을 잃고, 꾸러미 밖의 저자 B 가 그것을 쓴다.
    got = client.put(
        f"/api/objects/{w['author']}/{w['author_id']}/aliases",
        json={"aliases": ["길동 홍"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    other = client.post(
        f"/api/objects/{w['author']}",
        json={"key": "A-OTHER", "label": "다른 저자", "workspace_slug": w["ws_a"]},
        headers=admin.headers,
    )
    assert other.status_code == 201, other.text
    got = client.put(
        f"/api/objects/{w['author']}/{other.json()['id']}/aliases",
        json={"aliases": ["G. Hong"]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    db.expire_all()
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None
    before = author.updated_at

    for _round in range(2):
        plan = _upload(client, admin, data)
        assert _counts(plan)["objects"]["update"] == 0, _counts(plan)
        assert any("다른 객체가 이미 쓰고" in one for one in plan["result"]["warnings"])
        done = _apply(client, admin, plan, {})
        assert done["status"] == "done", done
    db.expire_all()
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None and author.updated_at == before
    holder = db.scalar(
        select(ObjectAlias.object_id).where(
            ObjectAlias.value == "G. Hong", ObjectAlias.type_id == author.type_id
        )
    )
    assert str(holder) == other.json()["id"]


def test_병합으로_끝이_같아진_선은_잇지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    merged = client.post(
        f"/api/objects/{w['paper']}/{w['cited_id']}/merge",
        json={"into": w["paper_id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert any("양끝이 같은" in one for one in plan["result"]["warnings"]), plan["result"]
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    loops = list(
        db.scalars(
            select(ObjectRelation).where(
                ObjectRelation.src_object_id == uuid.UUID(w["paper_id"]),
                ObjectRelation.dst_object_id == uuid.UUID(w["paper_id"]),
            )
        )
    )
    assert loops == []


def _two_citers(client: TestClient, admin: Signed, w: dict[str, Any]) -> dict[str, str]:
    """PX · PY 가 같은 논문(cited)을 다른 가중으로 인용한다."""

    def create(key: str) -> str:
        got = client.post(
            f"/api/objects/{w['paper']}",
            json={"key": key, "label": key, "workspace_slug": w["ws_a"]},
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    x, y = create("PX"), create("PY")
    for src, weight in ((x, 1), (y, 2)):
        got = client.post(
            f"/api/objects/{w['paper']}/{src}/relations",
            json={
                "relation": w["cites"],
                "dst_object_id": w["cited_id"],
                "properties": {"weight": weight},
            },
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
    return {"x": x, "y": y}


def test_하나로_모인_선은_앞_줄_하나만_남기고_다시_적용해도_값이_오가지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    p = _two_citers(client, admin, w)
    data = _download(client, admin, w["group"])
    merged = client.post(
        f"/api/objects/{w['paper']}/{p['y']}/merge",
        json={"into": p["x"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    seen: list[Any] = []
    for round_ in range(2):
        plan = _upload(client, admin, data)
        assert plan["result"]["errors"] == [], plan["result"]
        assert any("앞 줄 하나만" in one for one in plan["result"]["warnings"]), plan["result"]
        if round_ == 1:
            assert _counts(plan)["relations"]["update"] == 0, _counts(plan)
            assert _counts(plan)["relations"]["create"] == 0, _counts(plan)
        done = _apply(client, admin, plan, {})
        assert done["status"] == "done", done
        _same_as_plan(plan, done, "relations")
        db.expire_all()
        edges = list(
            db.scalars(
                select(ObjectRelation).where(
                    ObjectRelation.src_object_id == uuid.UUID(p["x"]),
                    ObjectRelation.dst_object_id == uuid.UUID(w["cited_id"]),
                )
            )
        )
        assert len(edges) == 1
        seen.append(edges[0].properties)
    assert seen[0] == seen[1], seen


def test_받는_쪽에서_끊은_선은_되살리지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    p = _two_citers(client, admin, w)
    data = _download(client, admin, w["group"])
    merged = client.post(
        f"/api/objects/{w['paper']}/{p['y']}/merge",
        json={"into": p["x"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    edge = db.scalar(
        select(ObjectRelation).where(
            ObjectRelation.src_object_id == uuid.UUID(p["x"]),
            ObjectRelation.dst_object_id == uuid.UUID(w["cited_id"]),
        )
    )
    assert edge is not None
    cut = client.delete(
        f"/api/objects/{w['paper']}/{p['x']}/relations/{edge.id}", headers=admin.headers
    )
    assert cut.status_code == 204, cut.text
    plan = _upload(client, admin, data)
    assert any("끊은 선" in one for one in plan["result"]["warnings"]), plan["result"]
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    db.expire_all()
    assert (
        db.scalar(
            select(ObjectRelation.id).where(
                ObjectRelation.src_object_id == uuid.UUID(p["x"]),
                ObjectRelation.dst_object_id == uuid.UUID(w["cited_id"]),
            )
        )
        is None
    )


def test_새_선은_개수_제약을_지킬_때만_잇는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    group, part, sup, kind = _uniq("mcg"), _uniq("mcp"), _uniq("mcs"), _uniq("mck")
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "groups": [{"slug": group, "label": "개수"}],
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "nav_group_slug": group,
                    "key_policy": "required",
                    "properties": [],
                },
                {
                    "slug": sup,
                    "label": "공급사",
                    "nav_group_slug": group,
                    "key_policy": "required",
                    "properties": [],
                },
            ],
            "relation_types": [
                {
                    "slug": kind,
                    "label": "공급",
                    "src_type_slugs": [part],
                    "dst_type_slugs": [sup],
                    "cardinality": "many_to_one",
                    "properties": [],
                }
            ],
        },
        headers=admin.headers,
    )
    assert made.status_code == 200 and not made.json()["errors"], made.text

    def create(slug: str, key: str) -> str:
        got = client.post(
            f"/api/objects/{slug}",
            json={"key": key, "label": key, "workspace_slug": admin.workspace},
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    p, a, b = create(part, "P"), create(sup, "SA"), create(sup, "SB")
    edge = client.post(
        f"/api/objects/{part}/{p}/relations",
        json={"relation": kind, "dst_object_id": a},
        headers=admin.headers,
    )
    assert edge.status_code == 201, edge.text
    data = _download(client, admin, group)
    rid = edge.json().get("relation_id") or db.scalar(
        select(ObjectRelation.id).where(
            ObjectRelation.src_object_id == uuid.UUID(p), ObjectRelation.relation == kind
        )
    )
    cut = client.delete(f"/api/objects/{part}/{p}/relations/{rid}", headers=admin.headers)
    assert cut.status_code == 204, cut.text
    again = client.post(
        f"/api/objects/{part}/{p}/relations",
        json={"relation": kind, "dst_object_id": b},
        headers=admin.headers,
    )
    assert again.status_code == 201, again.text

    # 1) 끊은 선 — 되살리지 않는다.
    plan = _upload(client, admin, data)
    assert _counts(plan)["relations"]["create"] == 0, _counts(plan)
    assert any("끊은 선" in one for one in plan["result"]["warnings"]), plan["result"]

    # 2) 무덤이 없어도(보관 기간이 지나 지워짐) — 부품의 공급사는 하나라 잇지 않는다.
    db.execute(
        delete(ObjectRelationTombstone).where(
            ObjectRelationTombstone.src_object_id == uuid.UUID(p)
        )
    )
    db.commit()
    plan = _upload(client, admin, data)
    assert _counts(plan)["relations"]["create"] == 0, _counts(plan)
    assert any("개수 제약" in one for one in plan["result"]["warnings"]), plan["result"]
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    db.expire_all()
    suppliers = list(
        db.scalars(
            select(ObjectRelation.dst_object_id).where(
                ObjectRelation.src_object_id == uuid.UUID(p), ObjectRelation.relation == kind
            )
        )
    )
    assert suppliers == [uuid.UUID(b)]


def test_이미_확인된_별칭의_확인_이력은_그대로다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    alias = db.scalar(
        select(ObjectAlias).where(
            ObjectAlias.object_id == uuid.UUID(w["author_id"]), ObjectAlias.value == "G. Hong"
        )
    )
    assert alias is not None
    when = datetime(2020, 1, 1, tzinfo=UTC)
    alias.verified_at = when
    alias.note = "받는 쪽 메모"
    db.commit()
    plan = _upload(client, admin, data)
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    db.expire_all()
    alias = db.get(ObjectAlias, alias.id)
    assert alias is not None and alias.verified_at == when


def test_받는_쪽에서_삭제한_객체를_가리키는_참조는_뺀다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    gone = client.delete(
        f"/api/objects/{w['author']}/{w['author_id']}",
        params={"mode": "detach"},
        headers=admin.headers,
    )
    assert gone.status_code == 204, gone.text
    plan = _upload(client, admin, data)
    assert any("삭제한 객체를 가리키는 참조" in one for one in plan["result"]["warnings"])
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    db.expire_all()
    paper = db.get(ObjectInstance, uuid.UUID(w["paper_id"]))
    assert paper is not None
    assert w["author_id"] not in (paper.properties.get("authors") or [])
    again = _upload(client, admin, data)
    assert _counts(again)["objects"]["update"] == 0, _counts(again)


def test_부서_맞춤_뒤_같은_자리_같은_식별자의_새_객체_둘은_거절한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    group, kind = _uniq("mrg"), _uniq("mrk")
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "groups": [{"slug": group, "label": "부서 범위"}],
            "types": [
                {
                    "slug": kind,
                    "label": "부서 식별자",
                    "nav_group_slug": group,
                    "key_policy": "required",
                    "key_scope": "workspace",
                    "properties": [],
                }
            ],
        },
        headers=admin.headers,
    )
    assert made.status_code == 200 and not made.json()["errors"], made.text
    other = Workspace(slug=_uniq("mrw"), name="B팀")
    db.add(other)
    db.commit()
    got = client.post(
        f"/api/objects/{kind}",
        json={"key": "K-1", "label": "A팀 것", "workspace_slug": admin.workspace},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    data = _download(client, admin, group)

    def two(name: str, body: bytes) -> bytes:
        if not name.startswith(package.OBJECTS_DIR):
            return body
        row = json.loads(body.decode().splitlines()[0])
        rows = [
            {**row, "id": str(uuid.uuid4()), "workspace": "ghost-one"},
            {**row, "id": str(uuid.uuid4()), "workspace": "ghost-two"},
        ]
        return ("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n").encode()

    def lines(listed: dict[str, Any]) -> None:
        for name, entry in listed["entries"].items():
            if name.startswith(package.OBJECTS_DIR):
                entry["lines"] = 2

    plan = _upload(client, admin, _repack(data, two, lines))
    assert plan["status"] == "done", plan
    # 둘 다 이 설치에 없는 부서 — 그대로면 둘 다 전역으로 가 같은 자리다(계획이 미리 말한다).
    assert any("같은 식별자" in one for one in plan["result"]["warnings"]), plan["result"]
    refused = _apply(client, admin, plan, {"ghost-one": other.slug, "ghost-two": other.slug})
    assert refused["status"] == "failed", refused
    assert code("MIGRATION", 16) in refused["error"], refused
    db.expire_all()
    twins = list(
        db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.owner_workspace_id == other.id,
                ObjectInstance.key == "K-1",
                ObjectInstance.deleted_at.is_(None),
            )
        )
    )
    assert twins == []


def test_결과_파일의_표는_여럿이_함께_산다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    started = client.post(
        "/api/migration/export", json={"groups": [w["group"]]}, headers=admin.headers
    )
    done = finish_job(client, admin, started.json())
    first = client.post(f"/api/jobs/{done['id']}/download-ticket", headers=admin.headers)
    second = client.post(f"/api/jobs/{done['id']}/download-ticket", headers=admin.headers)
    assert first.status_code == second.status_code == 200
    for issued in (second, first):
        ticket = issued.json()["ticket"]
        got = client.get(f"/api/jobs/{done['id']}/download", params={"ticket": ticket})
        assert got.status_code == 200, got.text
        again = client.get(f"/api/jobs/{done['id']}/download", params={"ticket": ticket})
        assert again.status_code == 401
