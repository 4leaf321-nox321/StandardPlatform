"""날짜 칸 색인을 목록의 날짜 조건이 탄다(ADR 0084) — 「빈 날」 0건을 세느라 2,000만 건 타입을
훑지 않게. 실행 계획으로 본다(작은 시험 표라 순차 훑기를 끄고 — 플래너가 색인을 **고를 수
있는가** 를 본다)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Date, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.metrics import timeindex
from app.modules.objects import conditions
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_property, _make_type


def _plan(db: Session, stmt: Any) -> str:
    """앱과 같은 길로(키 · 값을 매개변수로) 보낸 질의의 실행 계획."""
    compiled = stmt.compile(dialect=db.get_bind().dialect)
    connection = db.connection()
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    rows = connection.exec_driver_sql(f"EXPLAIN {compiled}", compiled.params)
    return "\n".join(str(one[0]) for one in rows)


def test_날짜_범위_조건이_날짜_칸_색인을_탄다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    kind = _make_type(client, admin, label="서비스")
    _make_property(client, admin, kind, key="served", label="서비스일", data_type="date")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    assert type_id is not None
    db.add_all(
        ObjectInstance(
            type_id=type_id,
            label=f"건{index}",
            properties={"served": f"2026-{1 + index % 12:02d}-{1 + index % 28:02d}"},
        )
        for index in range(300)
    )
    db.commit()
    name = timeindex.name_of(type_id, "served")
    # 시험의 트랜잭션 안이라 CONCURRENTLY 없이 — 식은 타이머가 세우는 것과 글자 그대로 같다.
    db.execute(
        text(timeindex.create_sql(name, type_id, "served").replace("CONCURRENTLY ", ""))
    )
    db.commit()
    try:
        definition = db.scalar(
            select(PropertyDef).where(
                PropertyDef.owner_id == type_id, PropertyDef.key == "served"
            )
        )
        found = conditions.clause(
            conditions.Condition(field="served", op="gte", value="2031-01-01"), definition
        )
        stmt = (
            select(func.count())
            .select_from(ObjectInstance)
            .where(
                ObjectInstance.type_id == type_id,
                ObjectInstance.deleted_at.is_(None),
                found,
            )
        )
        assert name in _plan(db, stmt)
        db.rollback()
        # 세면 0 — 색인을 타도 답은 같다.
        assert db.scalar(stmt) == 0
    finally:
        db.rollback()
        db.execute(text(f"DROP INDEX IF EXISTS {name}"))
        db.commit()


def test_설정의_날짜_칸이_세울_색인에_든다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    kind = _make_type(client, admin, label="서비스")
    _make_property(client, admin, kind, key="served", label="서비스일", data_type="date")
    _make_property(client, admin, kind, key="memo", label="메모", data_type="text")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    assert type_id is not None
    monkeypatch.setattr(
        get_settings(), "date_index_fields", f"{kind}.served, {kind}.memo, nope.served, 잘못"
    )
    # 날짜 칸만 · 있는 타입만.
    assert timeindex.configured(db, get_settings().date_index_fields) == {(type_id, "served")}
    # 작은 타입은 세우지 않는다(5만 건 문턱) — 문턱을 낮추면 든다.
    assert timeindex.name_of(type_id, "served") not in timeindex.wanted(db)
    assert timeindex.name_of(type_id, "served") in timeindex.wanted(db, min_rows=0)


def test_데이터_규칙의_날짜_조건_칸이_세울_색인에_든다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """켜진 규칙이 그 타입 자신의 날짜 칸에 거는 범위 조건만 — 날짜가 아닌 칸 · 이어진 것
    너머 · 제외 묶음 · 꺼진 규칙은 넣지 않는다(ADR 0120)."""
    from app.modules.rules.models import DataRule

    kind = _make_type(client, admin, label="설비")
    _make_property(client, admin, kind, key="inspected", label="점검일", data_type="date")
    _make_property(client, admin, kind, key="shipped", label="출하일", data_type="date")
    _make_property(client, admin, kind, key="memo", label="메모", data_type="text")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    assert type_id is not None
    on = DataRule(
        type_id=type_id,
        name="점검 지난 설비",
        conditions=[
            {"field": "inspected", "op": "lt", "value": "today-1y"},
            {"field": "memo", "op": "eq", "value": "x"},
            {"field": "shipped", "op": "gte", "value": "today", "exclude": True},
            {"field": "ref.parent.inspected", "op": "lt", "value": "today"},
        ],
    )
    off = DataRule(
        type_id=type_id,
        name="꺼진 규칙",
        conditions=[{"field": "shipped", "op": "lt", "value": "today"}],
        is_active=False,
    )
    db.add_all([on, off])
    db.commit()
    try:
        assert timeindex.rule_dates(db) >= {(type_id, "inspected")}
        mine = {pair for pair in timeindex.rule_dates(db) if pair[0] == type_id}
        assert mine == {(type_id, "inspected")}
        assert timeindex.name_of(type_id, "inspected") in timeindex.wanted(db, min_rows=0)
        assert timeindex.name_of(type_id, "inspected") not in timeindex.wanted(db)
    finally:
        db.rollback()
        db.delete(db.get(DataRule, on.id))
        db.delete(db.get(DataRule, off.id))
        db.commit()


def _estimate(connection: Any, key: str, since: str) -> int:
    plan = connection.exec_driver_sql(
        "EXPLAIN SELECT 1 FROM objects "
        f"WHERE sp_date(properties ->> '{key}') >= '{since}'::date"
    ).scalar()
    return int(str(plan).split("rows=")[1].split()[0])


def test_날짜_칸_식_통계가_한쪽만_막힌_날짜_조건의_어림을_맞춘다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """부분 색인의 식 통계는 계획기가 안 쓴다 — 없으면 「지난 30일」 을 표의 3분의 1 로
    어림해 2,000만 건을 훑는다(ADR 0120 「결과」). 식 통계를 두고 모으면 어림이 실제를
    따라간다. 두고 · 모으고 · 지우는 것은 `sync` 가 쓰는 그 함수(`_sync_stats`)로."""
    from app.database import engine

    key = f"day{uuid.uuid4().hex[:8]}"
    kind = _make_type(client, admin, label="서비스")
    _make_property(client, admin, kind, key=key, label="서비스일", data_type="date")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    assert type_id is not None
    db.add_all(
        ObjectInstance(
            type_id=type_id,
            label=f"건{index}",
            properties={key: f"2026-{1 + index % 12:02d}-{1 + index % 28:02d}"},
        )
        for index in range(600)
    )
    db.commit()
    actual = db.scalar(
        select(func.count())
        .select_from(ObjectInstance)
        .where(
            func.sp_date(ObjectInstance.properties[key].astext, type_=Date)
            >= date(2026, 12, 1)
        )
    )
    assert actual == 50
    name = timeindex.stats_name_of(key)
    done = timeindex.Synced()
    db.rollback()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE objects"))
        total = int(connection.execute(text("SELECT count(*) FROM objects")).scalar() or 0)
        without = _estimate(connection, key, "2026-12-01")
        try:
            timeindex._sync_stats(connection, {name: key}, {}, done, print)
            assert done.stats_created == [name] and done.analyzed and not done.failed
            with_stats = _estimate(connection, key, "2026-12-01")
        finally:
            timeindex._sync_stats(connection, {}, {name: True}, done, print)
    assert done.stats_dropped == [name]
    # 없으면 표의 3분의 1(기본 어림), 있으면 실제(50) 가까이.
    assert without >= total // 4, (without, total)
    assert with_stats <= actual * 3, (with_stats, actual)
    assert timeindex.existing_stats(db).get(name) is None


def test_식_통계는_두기만_하고_비어_있으면_다시_모은다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """모으다 실패한 통계(두기만 함)는 다음 차례에 다시 모은다 — 새로 둔 것이 없어도.

    `ANALYZE` 는 행이 없는 표에서 식 통계를 채우지 않는다 — 앞서 돈 시험이 남긴 행에 기대면
    작업자 배분에 따라 떨어진다(혼자 돌리면 늘 떨어졌다). 그래서 행 하나를 스스로 둔다."""
    from app.database import engine

    key = f"day{uuid.uuid4().hex[:8]}"
    kind = _make_type(client, admin, label="통계 시험")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    assert type_id is not None
    db.add(ObjectInstance(type_id=type_id, label="건", properties={key: "2026-12-01"}))
    db.commit()
    name = timeindex.stats_name_of(key)
    db.rollback()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(timeindex.stats_sql(name, key)))
        try:
            with Session(bind=connection) as peek:
                assert timeindex.existing_stats(peek)[name] is False
            done = timeindex.Synced()
            timeindex._sync_stats(connection, {name: key}, {name: False}, done, print)
            assert done.stats_created == [] and done.analyzed
            with Session(bind=connection) as peek:
                assert timeindex.existing_stats(peek)[name] is True
        finally:
            connection.execute(text(f"DROP STATISTICS IF EXISTS {name}"))
