"""데이터 이관 꾸러미의 관계 판정(ADR 0104 보강, 2026-12-19 코드 점검 J1 · J2).

- **유효 기간이 겹치는 선은 그 선만 건너뛴다** — 다시 연 고침이 받는 쪽의 다른 기간과 겹치거나,
  번호가 다른 새 선이 받는 쪽 선 · 앞서 이을 선과 겹치면 경고하고 건너뛴다. 예전에는 계획이
  「새로 · 고침」 이라 하고 적용이 배제 제약(`ex_object_relations_period`)에서 통째로 실패했다.
- 기간을 바꾸는 고침도 개수 제약을 다시 본다(닫힌 선을 다시 열면 「하나만」 을 어길 수 있다).
- 기간을 줄이는 고침은 새 선보다 먼저 쓴다 — 같은 묶음에서 새 선을 먼저 넣으면 줄기 전의 기간과
  잠깐 겹쳐 적용이 실패했다.
- **큰 이관에서 새 선마다 받는 쪽 선 전부를 읽지 않는다** — 순환 검사는 색인으로 이어진 선만
  따라가고, 앞서 이을 선(임시 표)도 색인으로 찾는다. 예전에는 새 선 하나마다 그 종류의 선
  전부를 다시 읽어 선 수의 곱으로 늘었다.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.modules.accounts.models import User
from app.modules.migration import applier, package, planner
from app.modules.objects.models import (
    ObjectInstance,
    ObjectRelation,
    ObjectRelationTombstone,
)
from app.modules.ontology.models import ObjectType
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_migration import _apply, _repack, _uniq, _upload
from tests.api.test_migration_merge2 import _download, _same_as_plan
from tests.api.test_object_key_race import _blocked_or_done
from tests.api.test_ontology import _make_object, _make_relation, _make_type
from tests.api.test_relation_race import _held_add


def _counts(plan: dict[str, Any]) -> dict[str, int]:
    return dict(plan["result"]["counts"]["relations"])


def _dated(
    client: TestClient, admin: Signed, *, cardinality: str = "many_to_many"
) -> dict[str, str]:
    """유효 기간을 받는 관계 종류 하나와 부품 A · B · C(묶음 하나)."""
    names = {"group": _uniq("mpg"), "part": _uniq("mpp"), "kind": _uniq("mpk")}
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "groups": [{"slug": names["group"], "label": "기간"}],
            "types": [
                {
                    "slug": names["part"],
                    "label": "부품",
                    "nav_group_slug": names["group"],
                    "key_policy": "required",
                    "properties": [],
                }
            ],
            "relation_types": [
                {
                    "slug": names["kind"],
                    "label": "씀",
                    "src_type_slugs": [names["part"]],
                    "dst_type_slugs": [names["part"]],
                    "cardinality": cardinality,
                    "effectivity": True,
                    "properties": [],
                }
            ],
        },
        headers=admin.headers,
    )
    assert made.status_code == 200 and not made.json()["errors"], made.text
    for key in ("A", "B", "C"):
        got = client.post(
            f"/api/objects/{names['part']}",
            json={"key": key, "label": key, "workspace_slug": admin.workspace},
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        names[key] = str(got.json()["id"])
    return names


def _link(
    client: TestClient, admin: Signed, w: dict[str, str], src: str, dst: str, **period: Any
) -> str:
    got = client.post(
        f"/api/objects/{w['part']}/{w[src]}/relations",
        json={"relation": w["kind"], "dst_object_id": w[dst], **period},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    return str(got.json()["relation_id"])


def _period(
    client: TestClient, admin: Signed, w: dict[str, str], src: str, rid: str, **period: Any
) -> None:
    got = client.patch(
        f"/api/objects/{w['part']}/{w[src]}/relations/{rid}",
        json=period,
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text


def _edges(db: Session, w: dict[str, str], src: str, dst: str) -> list[tuple[Any, ...]]:
    db.expire_all()
    return sorted(
        (str(one.id), one.valid_from, one.valid_to)
        for one in db.scalars(
            select(ObjectRelation).where(
                ObjectRelation.src_object_id == uuid.UUID(w[src]),
                ObjectRelation.dst_object_id == uuid.UUID(w[dst]),
                ObjectRelation.relation == w["kind"],
            )
        )
    )


def test_다시_연_선이_받는_쪽의_다른_기간과_겹치면_그_선만_건너뛰고_적용은_끝난다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _dated(client, admin)
    e1 = _link(client, admin, w, "A", "B", valid_from="2023-06-01")
    data = _download(client, admin, w["group"])
    # 받는 쪽 담당자가 기간 관리대로 e1 을 닫고 새 선 e2 를 맺었다.
    _period(client, admin, w, "A", e1, valid_to="2025-01-01")
    e2 = _link(client, admin, w, "A", "B", valid_from="2025-01-01")

    for _round in range(2):
        plan = _upload(client, admin, data)
        assert plan["status"] == "done", plan
        assert plan["result"]["errors"] == [], plan["result"]
        # e1 을 다시 열면 e2 와 겹친다 — 고침으로 세지 않는다.
        assert _counts(plan) == {"create": 0, "update": 0, "unchanged": 0}, _counts(plan)
        warnings = plan["result"]["warnings"]
        assert any(e1 in one and "기간이 겹치는" in one for one in warnings), warnings
        done = _apply(client, admin, plan, {})
        assert done["status"] == "done", done
        _same_as_plan(plan, done, "relations")
    assert _edges(db, w, "A", "B") == sorted(
        [(e1, date(2023, 6, 1), date(2025, 1, 1)), (e2, date(2025, 1, 1), None)]
    )


def test_번호가_다른_새_선이_받는_쪽_선이나_앞서_이을_선과_겹치면_잇지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _dated(client, admin)
    e1 = _link(client, admin, w, "A", "B", valid_from="2023-06-01")
    data = _download(client, admin, w["group"])
    x, y1, y2 = (str(uuid.uuid4()) for _ in range(3))

    def more(name: str, body: bytes) -> bytes:
        if not name.startswith(package.RELATIONS_DIR):
            return body
        row = json.loads(body.decode().splitlines()[0])
        rows = [
            row,
            # 받는 쪽 e1(2023-06-01~)과 번호가 다르고 기간이 겹친다.
            {**row, "id": x, "valid_from": "2024-01-01"},
            # 받는 쪽에 없는 A → C 둘 — 서로 기간이 겹친다(앞 줄만 잇는다).
            {**row, "id": y1, "dst": w["C"], "valid_from": "2023-01-01"},
            {
                **row,
                "id": y2,
                "dst": w["C"],
                "valid_from": "2024-01-01",
                "valid_to": "2024-06-01",
            },
        ]
        return ("\n".join(json.dumps(one, ensure_ascii=False) for one in rows) + "\n").encode()

    def lines(listed: dict[str, Any]) -> None:
        for name, entry in listed["entries"].items():
            if name.startswith(package.RELATIONS_DIR):
                entry["lines"] = 4

    changed = _repack(data, more, lines)
    for round_ in range(2):
        plan = _upload(client, admin, changed)
        assert plan["status"] == "done", plan
        assert plan["result"]["errors"] == [], plan["result"]
        wanted = (
            {"create": 1, "update": 0, "unchanged": 1}
            if round_ == 0
            else {"create": 0, "update": 0, "unchanged": 2}
        )
        assert _counts(plan) == wanted, _counts(plan)
        warnings = plan["result"]["warnings"]
        assert any(x in one and "기간이 겹치는" in one for one in warnings), warnings
        assert any(y2 in one and "기간이 겹치는" in one for one in warnings), warnings
        assert any("관계 2개는 같은 두 객체 사이에" in one for one in warnings), warnings
        done = _apply(client, admin, plan, {})
        assert done["status"] == "done", done
        _same_as_plan(plan, done, "relations")
    assert _edges(db, w, "A", "B") == [(e1, date(2023, 6, 1), None)]
    assert _edges(db, w, "A", "C") == [(y1, date(2023, 1, 1), None)]


def test_병합으로_같은_두_객체_사이에_모여_기간이_겹치는_선은_잇지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _dated(client, admin)
    e1 = _link(client, admin, w, "A", "B", valid_from="2023-01-01")
    e2 = _link(client, admin, w, "C", "B", valid_from="2024-01-01")
    data = _download(client, admin, w["group"])
    # 받는 쪽에는 e2 가 아직 없고(무덤도 없다), C 를 A 로 병합했다 — e2 는 A → B 로 모인다.
    cut = client.delete(
        f"/api/objects/{w['part']}/{w['C']}/relations/{e2}", headers=admin.headers
    )
    assert cut.status_code == 204, cut.text
    db.execute(
        delete(ObjectRelationTombstone).where(
            ObjectRelationTombstone.src_object_id == uuid.UUID(w["C"])
        )
    )
    db.commit()
    merged = client.post(
        f"/api/objects/{w['part']}/{w['C']}/merge",
        json={"into": w["A"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert _counts(plan) == {"create": 0, "update": 0, "unchanged": 1}, _counts(plan)
    warnings = plan["result"]["warnings"]
    assert any(e2 in one and "기간이 겹치는" in one for one in warnings), warnings
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    assert _edges(db, w, "A", "B") == [(e1, date(2023, 1, 1), None)]


def test_기간을_다시_열어_개수_제약을_어기는_고침은_하지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _dated(client, admin, cardinality="many_to_one")
    e1 = _link(client, admin, w, "A", "B", valid_from="2023-01-01")
    data = _download(client, admin, w["group"])
    # 2025 년부터 공급처가 C 로 바뀌었다 — A 의 공급처는 같은 때에 하나.
    _period(client, admin, w, "A", e1, valid_to="2025-01-01")
    e2 = _link(client, admin, w, "A", "C", valid_from="2025-01-01")

    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert _counts(plan) == {"create": 0, "update": 0, "unchanged": 0}, _counts(plan)
    warnings = plan["result"]["warnings"]
    assert any(e1 in one and "개수 제약" in one for one in warnings), warnings
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    assert _edges(db, w, "A", "B") == [(e1, date(2023, 1, 1), date(2025, 1, 1))]
    assert _edges(db, w, "A", "C") == [(e2, date(2025, 1, 1), None)]


@pytest.mark.parametrize("reverse", [False, True])
def test_기간을_줄이는_고침이_같은_묶음의_새_선보다_먼저_들어간다(
    client: TestClient, admin: Signed, db: Session, reverse: bool
) -> None:
    w = _dated(client, admin)
    e1 = _link(client, admin, w, "A", "B", valid_from="2023-06-01")
    # 원천에서는 e1 을 닫고 e3 을 맺었다 — 그 꾸러미를 받는다.
    _period(client, admin, w, "A", e1, valid_to="2025-01-01")
    e3 = _link(client, admin, w, "A", "B", valid_from="2025-01-01")
    data = _download(client, admin, w["group"])
    if reverse:
        # 새 선(e3)의 줄이 닫은 선(e1)의 줄보다 앞에 와도 — 판정은 닫는 고침을 먼저 본다.

        def flip(name: str, body: bytes) -> bytes:
            if not name.startswith(package.RELATIONS_DIR):
                return body
            return ("\n".join(reversed(body.decode().splitlines())) + "\n").encode()

        data = _repack(data, flip)
    # 받는 쪽은 예전 이관 그대로 — e1 이 열려 있고 e3 은 없다(무덤도 없다).
    cut = client.delete(
        f"/api/objects/{w['part']}/{w['A']}/relations/{e3}", headers=admin.headers
    )
    assert cut.status_code == 204, cut.text
    db.execute(
        delete(ObjectRelationTombstone).where(
            ObjectRelationTombstone.src_object_id == uuid.UUID(w["A"])
        )
    )
    db.commit()
    _period(client, admin, w, "A", e1, valid_to=None)

    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert _counts(plan) == {"create": 1, "update": 1, "unchanged": 0}, _counts(plan)
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    _same_as_plan(plan, done, "relations")
    assert _edges(db, w, "A", "B") == sorted(
        [(e1, date(2023, 6, 1), date(2025, 1, 1)), (e3, date(2025, 1, 1), None)]
    )
    again = _upload(client, admin, data)
    assert _counts(again) == {"create": 0, "update": 0, "unchanged": 2}, _counts(again)


# --- 큰 이관 -------------------------------------------------------------------------


def _bom(client: TestClient, admin: Signed) -> tuple[str, str]:
    """부품 타입과 BOM 관계(하나에만 속함 · 순환 금지 — 코어의 `part_of` 모양)."""
    part = f"bomp_{uuid.uuid4().hex[:10]}"
    kind = f"bomk_{uuid.uuid4().hex[:10]}"
    got = client.post(
        "/api/ontology/types",
        json={"slug": part, "label": "부품", "key_policy": "optional"},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    got = client.post(
        "/api/ontology/relation-types",
        json={
            "slug": kind,
            "label": "속함",
            "acyclic": True,
            "transitive": True,
            "cardinality": "many_to_one",
        },
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    return part, kind


def _seed_tree(db: Session, part: str, kind: str) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """받는 쪽 BOM — 뿌리 30 · 가지 300 · 잎 3,000(선 3,300). (뿌리, 잎)."""
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == part))
    roots = [uuid.uuid4() for _ in range(30)]
    middles = [uuid.uuid4() for _ in range(300)]
    leaves = [uuid.uuid4() for _ in range(3000)]
    db.execute(
        insert(ObjectInstance),
        [
            {"id": one, "type_id": type_id, "label": f"받는 쪽 {n}", "properties": {}}
            for n, one in enumerate(roots + middles + leaves)
        ],
    )
    edges = [(middle, roots[n // 10]) for n, middle in enumerate(middles)] + [
        (leaf, middles[n // 10]) for n, leaf in enumerate(leaves)
    ]
    db.execute(
        insert(ObjectRelation),
        [{"src_object_id": src, "dst_object_id": dst, "relation": kind} for src, dst in edges],
    )
    db.commit()
    db.execute(text("ANALYZE object_relations"))
    db.commit()
    return roots, leaves


def _write(path: Path, objects: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
    """꾸러미를 직접 쓴다 — 정의 없이(받는 쪽의 타입 · 관계 종류를 쓴다)."""
    writer = package.Writer(path)
    writer.write_json(package.WORKSPACES, [])
    rows = writer.lines(f"{package.OBJECTS_DIR}part-")
    for row in objects:
        rows.write(row)
    rows.close()
    edges = writer.lines(package.RELATIONS_DIR)
    for row in relations:
        edges.write(row)
    edges.close()
    writer.close(
        {
            "format": package.FORMAT,
            "source": {"app_slug": "src", "app_name": "원천", "head": ""},
            "groups": [],
            "files": False,
            "extras": [],
            "counts": {"objects": len(objects), "relations": len(relations)},
        }
    )


def _reads(db: Session) -> dict[str, int]:
    """이 트랜잭션이 표마다 읽은 줄 수(순차 + 색인) — 받는 쪽 선 · 앞서 이을 선의 임시 표."""
    # 다른 세션의 같은 이름 임시 표는 이 트랜잭션의 수가 0 이다 — 이름으로 더한다.
    return {
        str(name): int(read)
        for name, read in db.execute(
            text(
                "SELECT relname, sum(coalesce(seq_tup_read, 0) + coalesce(idx_tup_fetch, 0)) "
                "FROM pg_stat_xact_all_tables WHERE relname IN (:rel, :new) GROUP BY relname"
            ),
            {"rel": "object_relations", "new": planner.NEW_EDGES_TABLE},
        )
    }


@pytest.fixture
def bom_package(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> Iterator[dict[str, Any]]:
    part, kind = _bom(client, admin)
    roots, leaves = _seed_tree(db, part, kind)
    news = [uuid.uuid4() for _ in range(1500)]
    objects: list[dict[str, Any]] = [
        {"id": str(one), "type": part, "key": None, "label": f"새 부품 {n}", "properties": {}}
        for n, one in enumerate(news)
    ]
    relations = [
        # 새 부품은 받는 쪽 잎 아래로 — 잎에서 뿌리까지 세 걸음.
        {"id": str(uuid.uuid4()), "relation": kind, "src": str(one), "dst": str(leaves[n])}
        for n, one in enumerate(news)
    ]
    cycle = str(uuid.uuid4())
    crowded = str(uuid.uuid4())
    relations[1:1] = [
        # 뿌리를 새 부품 아래로 — 새 부품 → 잎 → 가지 → 뿌리로 돌아온다(같은 묶음의 바로 앞
        # 줄이 이을 선을 지나).
        {"id": cycle, "relation": kind, "src": str(roots[0]), "dst": str(news[0])},
        # 잎은 이미 가지에 속한다 — 하나에만 속한다.
        {"id": crowded, "relation": kind, "src": str(leaves[5]), "dst": str(roots[1])},
    ]
    path = tmp_path / "꾸러미.zip"
    _write(path, objects, relations)
    yield {"path": path, "news": len(news), "cycle": cycle, "crowded": crowded}
    # 받는 쪽 BOM 을 치운다 — 뒤의 시험이 DB 전체를 훑을 때 수천 줄이 따라오지 않게.
    db.rollback()
    db.execute(delete(ObjectRelation).where(ObjectRelation.relation == kind))
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == part))
    db.execute(delete(ObjectInstance).where(ObjectInstance.type_id == type_id))
    db.commit()


def test_큰_이관의_관계_판정은_새_선마다_받는_쪽_선_전부를_읽지_않는다(
    db: Session, admin: Signed, bom_package: dict[str, Any]
) -> None:
    reader = package.Reader(bom_package["path"])
    try:
        before = _reads(db)
        analysis = planner.analyze(db, reader)
        after = _reads(db)
    finally:
        reader.close()
    result = analysis.result
    assert result["errors"] == [], result["errors"]
    assert result["counts"]["relations"]["create"] == bom_package["news"], result["counts"]
    warnings = result["warnings"]
    assert any(bom_package["cycle"] in one and "순환" in one for one in warnings), warnings
    assert any(bom_package["crowded"] in one and "개수 제약" in one for one in warnings), (
        warnings
    )
    # 예전에는 새 선마다 그 종류의 받는 쪽 선 3,300개와 앞서 이을 선 전부를 다시 읽었다 —
    # 새 선 1,500개면 받는 쪽 선만 500만 줄이다. 지금은 이어진 선만 색인으로 따라간다(새 선마다
    # 몇 줄).
    limit = 30 * bom_package["news"]
    read_relations = after.get("object_relations", 0) - before.get("object_relations", 0)
    read_new = after.get(planner.NEW_EDGES_TABLE, 0)
    assert read_relations < limit, (read_relations, limit)
    assert read_new < limit, (read_new, limit)
    db.rollback()

    # 적용도 같은 판정이다 — 계획과 수가 같다.
    user = db.scalar(select(User).where(User.email == admin.email))
    assert user is not None
    reader = package.Reader(bom_package["path"])
    try:
        done = applier.apply_package(db, user, reader, fingerprint=analysis.fingerprint)
    finally:
        reader.close()
    assert done["counts"]["relations"] == {
        "created": bom_package["news"],
        "updated": 0,
        "unchanged": 0,
    }, done["counts"]
    db.rollback()


def test_묶음이_작아도_앞_묶음에서_이을_선까지_보고_순환을_막는다(
    db: Session,
    client: TestClient,
    admin: Signed,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    part, kind = _bom(client, admin)
    ids = [uuid.uuid4() for _ in range(4)]
    objects: list[dict[str, Any]] = [
        {"id": str(one), "type": part, "key": None, "label": f"고리 {n}", "properties": {}}
        for n, one in enumerate(ids)
    ]
    ring = [(0, 1), (1, 2), (2, 3), (3, 0)]
    relations = [
        {"id": str(uuid.uuid4()), "relation": kind, "src": str(ids[a]), "dst": str(ids[b])}
        for a, b in ring
    ]
    path = tmp_path / "고리.zip"
    _write(path, objects, relations)
    # 앞 줄이 정한 선은 세 곳에 있다 — 아직 임시 표에 안 쓴 것(순환 검사에 실어 보냄) · 이
    # 묶음이 임시 표에 쓴 것(통계까지 잰 표) · 앞 묶음이 쓴 것. 어느 길로 가도 마지막 선이
    # 고리를 닫는다.
    for batch, flush, analyze_from in ((1000, 20, 5000), (1000, 1, 1), (1, 1, 1)):
        monkeypatch.setattr(planner, "BATCH", batch)
        monkeypatch.setattr(planner, "DECIDED_FLUSH", flush)
        monkeypatch.setattr(planner, "DECIDED_ANALYZE_FROM", analyze_from)
        reader = package.Reader(path)
        try:
            result = planner.analyze(db, reader).result
        finally:
            reader.close()
        db.rollback()
        assert result["counts"]["relations"]["create"] == 3, (batch, flush, result["counts"])
        assert any(
            relations[3]["id"] in one and "순환" in one for one in result["warnings"]
        ), (batch, flush, result["warnings"])


# --- 이관 적용과 함께 맺는 선(2026-12-19 점검) ---------------------------------------
#
# 적용은 개수 제약을 판정한 그대로 넣는다(`applier._relations`). 그 판정이 끝의 선을 잠그지
# 않고 읽어, 꾸러미가 손대지 않는 받는 쪽 객체를 제한 쪽 끝으로 하는 새 선을 넣는 동안 화면이
# 같은 끝에 같은 종류의 선을 맺으면 서로 커밋 전 선을 못 보고 둘 다 들어갔다 — 화면은 끝을
# 잠그고 세지만(`relations.require_cardinality`) 이관은 잠그지 않았다.


def _supply_package(client: TestClient, admin: Signed, tmp_path: Path) -> dict[str, Any]:
    """받는 쪽 부품 P · 공급사 V1 · V2 와 「공급받음」(부품마다 하나 — `many_to_one`), 그리고
    P → V1 을 새로 잇는 꾸러미(정의 · 객체 없이 — 받는 쪽의 것을 쓴다, P 는 손대지 않는다)."""
    part = _make_type(client, admin, label="부품", key_policy="optional")
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    kind = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급받음",
        cardinality="many_to_one",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
    )
    bolt = _make_object(client, admin, part, label="볼트")
    first = _make_object(client, admin, vendor, label="A사")
    second = _make_object(client, admin, vendor, label="B사")
    path = tmp_path / "공급.zip"
    _write(
        path,
        [],
        [{"id": str(uuid.uuid4()), "relation": kind, "src": bolt["id"], "dst": first["id"]}],
    )
    return {
        "path": path,
        "part": part,
        "kind": kind,
        "P": str(bolt["id"]),
        "V1": str(first["id"]),
        "V2": str(second["id"]),
    }


def _vendors(db: Session, w: dict[str, Any]) -> set[str]:
    """P 의 공급사 id 들."""
    found = {
        str(one)
        for one in db.scalars(
            select(ObjectRelation.dst_object_id).where(
                ObjectRelation.relation == w["kind"],
                ObjectRelation.src_object_id == uuid.UUID(w["P"]),
            )
        )
    }
    db.rollback()
    return found


def _apply_in(work: Session, admin: Signed, path: Path) -> dict[str, Any]:
    user = work.scalar(select(User).where(User.email == admin.email))
    assert user is not None
    reader = package.Reader(path)
    try:
        return applier.apply_package(work, user, reader, fingerprint=None)
    finally:
        reader.close()


def test_이관_적용은_새_선의_끝을_잠가_화면이_함께_맺은_선을_기다렸다가_보고_잇지_않는다(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    """화면이 P 에 B사를 맺는 중(끝을 잠그고 넣었고 커밋 전)에 꾸러미를 적용한다. 적용은 새
    선의 끝(P)을 잠그려 그 커밋을 기다렸다가 B사 선을 보고 P → A사 를 잇지 않는다. 안 잠그던
    때는 커밋 전 선을 못 보고 이어 P 의 공급사가 둘이 됐다."""
    w = _supply_package(client, admin, tmp_path)
    done: dict[str, Any] = {}

    def apply() -> None:
        with SessionLocal() as work:
            try:
                done["result"] = _apply_in(work, admin, w["path"])
                work.commit()
            except Exception as caught:  # 무엇이 났나를 아래에서 말한다
                work.rollback()
                done["result"] = caught

    other = SessionLocal()
    try:
        _held_add(other, admin, w["kind"], w["P"], w["V2"])
        worker = threading.Thread(target=apply)
        worker.start()
        try:
            waited = _blocked_or_done(db, worker)
        finally:
            other.commit()
            worker.join(timeout=60)
    finally:
        other.rollback()
        other.close()
    assert not worker.is_alive(), "적용이 끝나지 않았다"
    assert waited, "적용이 새 선의 끝을 잠그려 기다려야 한다"
    result = done["result"]
    assert isinstance(result, dict), repr(result)
    assert result["counts"]["relations"] == {"created": 0, "updated": 0, "unchanged": 0}, (
        result["counts"]
    )
    assert _vendors(db, w) == {w["V2"]}


def test_이관_적용이_새_선을_넣은_끝에_화면이_맺으면_이관의_커밋을_기다렸다가_409(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    """반대 차례 — 적용이 P → A사 를 넣은 뒤 커밋하기 전에 화면이 P 에 B사를 맺는다. 화면은
    끝을 잠그려 적용의 커밋을 기다렸다가 A사 선을 보고 409 다. 안 잠그던 때는 적용이 그 끝을
    쥐지 않아(외래 키의 `KEY SHARE` 뿐) 화면이 커밋 전 선을 못 보고 넣었다."""
    w = _supply_package(client, admin, tmp_path)
    got: dict[str, Any] = {}

    def add() -> None:
        got["added"] = client.post(
            f"/api/objects/{w['part']}/{w['P']}/relations",
            json={"relation": w["kind"], "dst_object_id": w["V2"]},
            headers=admin.headers,
        )

    other = SessionLocal()
    try:
        result = _apply_in(other, admin, w["path"])
        assert result["counts"]["relations"]["created"] == 1, result["counts"]
        adding = threading.Thread(target=add)
        adding.start()
        try:
            waited = _blocked_or_done(db, adding)
        finally:
            other.commit()
            adding.join(timeout=30)
    finally:
        other.rollback()
        other.close()
    assert not adding.is_alive(), "화면의 관계 추가가 끝나지 않았다"
    assert waited, "화면이 적용이 쥔 끝을 기다려야 한다"
    assert got["added"].status_code == 409, got["added"].text
    assert got["added"].json()["error"]["code"] == code("OBJECTS", 23)
    assert _vendors(db, w) == {w["V1"]}


def test_이관_계획은_새_선의_끝을_잠그지_않는다(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    """계획(미리 보기 · 적용 직전의 다시 세기)은 아무것도 쓰지 않아 끝을 잠그지 않는다 — 큰
    꾸러미의 계획이 그 객체들의 수정을 몇 분씩 막지 않게. 적용의 관계 단계만 잠근다. 다른
    연결이 P 줄을 공유 잠금(`FOR SHARE`)으로 쥔 채, 잠금을 1초만 기다리게 해서 본다."""
    w = _supply_package(client, admin, tmp_path)

    holder = SessionLocal()
    work = SessionLocal()
    try:
        holder.execute(
            select(ObjectInstance.id)
            .where(ObjectInstance.id == uuid.UUID(w["P"]))
            .with_for_update(read=True)
        ).all()
        work.execute(text("SET LOCAL lock_timeout = '1s'"))
        reader = package.Reader(w["path"])
        try:
            analysis = planner.analyze(work, reader)
        finally:
            reader.close()
        assert analysis.result["counts"]["relations"]["create"] == 1, analysis.result
        with pytest.raises(OperationalError, match="lock timeout"):
            _apply_in(work, admin, w["path"])
    finally:
        work.rollback()
        work.close()
        holder.rollback()
        holder.close()
