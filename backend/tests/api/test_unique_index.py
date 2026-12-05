"""유일 칸의 값 색인(`objects/uniqueindex.py`) — 유일 검사가 큰 타입을 통째로 훑지 않게.

유일 검사는 「이 타입에 이 칸이 이 값인 객체가 있나」 를 JSONB 안에서 묻는다. 색인이 없으면
기록 200만 건 타입에서 객체 하나를 만들 때마다 0.9 ~ 2.9초였다(규모 실측 DB, 통째 훑기). 큰
타입의 유일 칸마다 식 색인을 세우고, 묻는 쪽은 칸 키 · 타입을 **글자로 박은** 식으로 묻는다 —
매개변수로 보내면 준비한 문장의 일반 계획이 그 식을 색인 식과 맞춰 보지 못한다.

시험은 실제 요청이 보낸 유일 검사 문장을 받아 **일반 계획으로**(`plan_cache_mode`) 다시 계획해
그 색인을 타는지 본다 — 시험 DB 는 작아서 그냥 두면 통째로 훑는 쪽이 싸다(`enable_seqscan` 을
끈다).
"""

from __future__ import annotations

import re
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.database import engine
from app.modules.objects import uniqueindex
from app.modules.ontology.models import ObjectType
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type


def _type_id(db: Session, slug: str) -> Any:
    found = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    db.rollback()
    return found


def _captured_unique_check(client: TestClient, admin: Signed, part: str) -> tuple[str, Any]:
    """만들기 요청이 보낸 유일 검사 문장 — (SQL, 매개변수)."""
    seen: list[tuple[str, Any]] = []

    def grab(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_rest: Any) -> None:
        # 유일 검사 — 「SELECT objects.id … ->> …」 (칸 키를 매개변수로 보내던 옛 모양도
        # 잡는다).
        if statement.lstrip().startswith("SELECT objects.id") and "->>" in statement:
            seen.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", grab)
    try:
        made = client.post(
            f"/api/objects/{part}",
            json={
                "workspace_slug": admin.workspace,
                "label": "너트",
                "properties": {"serial": "SN-2"},
            },
            headers=admin.headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert made.status_code == 201, made.text
    assert seen, "유일 검사 문장을 못 잡았다"
    return seen[0]


def _generic_plan(statement: str, parameters: dict[str, Any]) -> str:
    """그 문장을 **준비한 문장의 일반 계획**으로 — 드라이버는 같은 문장을 다섯 번 넘게 보내면
    준비해 두고, 그 뒤로 DB 는 값을 모르는 일반 계획을 고를 수 있다. 값을 넣고 세운 계획만 보면
    매개변수로 보낸 칸 키도 색인 식과 맞아 보인다."""
    order: list[str] = []

    def slot(found: re.Match[str]) -> str:
        if found.group(1) not in order:
            order.append(found.group(1))
        return f"${order.index(found.group(1)) + 1}"

    prepared = re.sub(r"%\(([^)]+)\)s", slot, statement)
    with engine.connect() as connection:
        connection.exec_driver_sql("SET plan_cache_mode = force_generic_plan")
        connection.exec_driver_sql("SET enable_seqscan = off")
        connection.exec_driver_sql(f"PREPARE unique_check AS {prepared}")
        # 값은 글자 상수로 — EXECUTE 의 인자는 종류를 못 정한 매개변수를 받지 않는다.
        arguments = ", ".join(
            "'" + str(parameters[one]).replace("'", "''") + "'" for one in order
        )
        plan = "\n".join(
            str(row[0])
            for row in connection.exec_driver_sql(f"EXPLAIN EXECUTE unique_check({arguments})")
        )
        connection.exec_driver_sql("DEALLOCATE unique_check")
        connection.rollback()
    return plan


def test_큰_타입의_유일_칸에_색인을_세우고_검사가_그것을_탄다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    part = _make_type(client, admin, label="부품")
    _make_property(
        client, admin, part, key="serial", label="시리얼", data_type="text", unique=True
    )
    _make_object(client, admin, part, label="볼트", properties={"serial": "SN-1"})
    type_id = _type_id(db, part)
    name = uniqueindex.name_of(type_id, "serial")

    done = uniqueindex.sync(engine, db, min_rows=0)
    try:
        assert name in done.created, done
        assert uniqueindex.existing(db).get(name) is True
        db.rollback()

        statement, parameters = _captured_unique_check(client, admin, part)
        assert name in _generic_plan(statement, parameters), statement

        # 겹치는 값은 그대로 409 다(색인은 찾는 길일 뿐).
        again = client.post(
            f"/api/objects/{part}",
            json={
                "workspace_slug": admin.workspace,
                "label": "와셔",
                "properties": {"serial": "SN-1"},
            },
            headers=admin.headers,
        )
        assert again.status_code == 409, again.text
    finally:
        # 유일을 풀면 다음 차례에 그 색인을 지운다.
        off = client.patch(
            f"/api/ontology/types/{part}/properties/serial",
            json={"key": "serial", "label": "시리얼", "data_type": "text", "unique": False},
            headers=admin.headers,
        )
        assert off.status_code == 200, off.text
        cleaned = uniqueindex.sync(engine, db, min_rows=0)
        assert name in cleaned.dropped, cleaned
        assert name not in uniqueindex.existing(db)
        db.rollback()


def test_작은_타입에는_색인을_안_세운다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    part = _make_type(client, admin, label="부품")
    _make_property(
        client, admin, part, key="serial", label="시리얼", data_type="text", unique=True
    )
    type_id = _type_id(db, part)
    assert uniqueindex.name_of(type_id, "serial") not in uniqueindex.wanted(db)
    db.rollback()


def test_밤_타이머가_날짜_칸_색인_뒤에_유일_칸_색인도_맞춘다(
    monkeypatch: Any, capsys: Any
) -> None:
    """`recompute_metrics.py --indexes`(그리고 `--due` 의 끝) — 배선이 빠지면 색인은 영영 안
    선다(검사는 맞지만 200만 건을 훑는다)."""
    import importlib.util
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "recompute_metrics.py"
    spec = importlib.util.spec_from_file_location("recompute_metrics_uq_under_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    called: list[str] = []

    def timed(*_a: Any, **_k: Any) -> Any:
        called.append("time")
        return uniqueindex.Synced()

    def unique(*_a: Any, **_k: Any) -> Any:
        called.append("unique")
        return uniqueindex.Synced(failed=["x: 막힘"])

    monkeypatch.setattr(module.timeindex, "sync", timed)
    monkeypatch.setattr(module.uniqueindex, "sync", unique)
    module.sync_indexes()
    assert called == ["time", "unique"]
    assert "유일 칸 색인 실패(다음 차례에 다시): x: 막힘" in capsys.readouterr().err
