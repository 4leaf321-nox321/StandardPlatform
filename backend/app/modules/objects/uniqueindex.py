"""유일 속성의 **값 색인** — 유일 검사(`services.require_unique_properties` · 파일의 미리
읽기)가 타입을 통째로 훑지 않게.

유일 검사는 「이 타입에 이 칸이 이 값인 살아 있는 객체가 있나」 다. 칸이 JSONB 안에 있어 색인이
없으면 타입의 기록을 전부 읽는다 — 기록 200만 건 타입(규모 실측 DB 의 `svc_case`)에서 객체
하나를 만들거나 고칠 때마다 0.9 ~ 2.9초(통째 훑기 273,000쪽, 2026-12-05 실측), 파일로 넣으면 값
1,000개 덩어리마다 그만큼이다. 그래서 큰 타입의 유일 칸마다 **식 색인**을 하나씩 둔다:

    CREATE INDEX CONCURRENTLY ix_objects_uq_<지문> ON objects
        ((properties ->> '<칸>')) WHERE type_id = '<타입>' AND deleted_at IS NULL

지표의 날짜 칸 색인(`metrics/timeindex.py`)과 같은 틀이다:

- **모델에 안 적는다.** 유일 칸은 실행 중에 생기고 바뀐다 — 마이그레이션이 미리 알 수 없다.
  자동 생성이 이것을 지우는 마이그레이션을 만들지 않게 `migrations/env.py` 의
  `_RUNTIME_INDEXES` 가 이름 앞머리(`PREFIX`)로 걸러야 한다.
- **타이머가 맞춘다**(`sync` — 자동 커밋 연결에서 `CONCURRENTLY` 로 하나씩). 트랜잭션 안에서는
  `CONCURRENTLY` 를 못 쓰고, 그것 없이 세우면 2,000만 건 표가 세우는 동안 쓰기를 막는다.
- 안 쓰는 색인(유일을 풀었거나 칸 · 타입을 지움)과 세우다 끊긴 색인(INVALID)은 지운다.
- 작은 타입에는 안 세운다 — 훑어도 싸고, 색인은 쓰기마다 값을 든다.

**묻는 쪽은 색인이 없어도 같은 글을 쓴다**(`equals` · `among` · `in_type`) — 칸 키와 타입 id 를
글자로 박는다. 매개변수로 보내면 드라이버가 준비한 문장의 일반 계획(5번째 실행부터 고를 수
있다)이 그 식을 색인 식과 맞춰 보지 못해, 색인이 있어도 통째로 훑는다(`timeindex.create_sql` 과
같은 까닭).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, Text, bindparam, func, literal_column, select, text
from sqlalchemy.orm import Session

from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import DETACHED_KINDS, PropertyDef

PREFIX = "ix_objects_uq_"
#: 기록이 이보다 적은 타입에는 색인을 안 세운다(`timeindex.MIN_ROWS` 와 같다).
MIN_ROWS = 50_000
#: 색인을 세우며 기다리는 한도 — 넘으면 다음 차례로(`timeindex.LOCK_TIMEOUT` 과 같은 까닭).
LOCK_TIMEOUT = "30min"


def _quoted(key: str) -> str:
    return key.replace("'", "''")


def value_of(key: str) -> Any:
    """그 칸의 저장된 글자(`objects.properties ->> '<칸>'`) — 색인 식과 글자 그대로 같다."""
    return literal_column(f"(objects.properties ->> '{_quoted(key)}')")


def equals(key: str, value: str) -> Any:
    """그 칸의 저장된 글자가 `value` 인가 — 값만 매개변수다."""
    return value_of(key) == bindparam(None, value, type_=Text)


def among(key: str, values: Sequence[str]) -> Any:
    """그 칸의 저장된 글자가 `values` 가운데 하나인가."""
    return value_of(key).in_(bindparam(None, list(values), type_=Text, expanding=True))


def in_type(type_id: uuid.UUID) -> Any:
    """그 타입의 살아 있는 객체 — 색인의 조건과 글자 그대로 같다."""
    return literal_column(
        f"(objects.type_id = '{uuid.UUID(str(type_id))}'::uuid AND objects.deleted_at IS NULL)"
    )


def name_of(type_id: uuid.UUID, key: str) -> str:
    digest = hashlib.sha256(f"unique:{type_id}:{key}".encode()).hexdigest()[:16]
    return f"{PREFIX}{digest}"


def create_sql(name: str, type_id: uuid.UUID, key: str) -> str:
    """키 · 타입을 글자로 박는다 — 색인 식은 매개변수를 못 받는다. 묻는 쪽(`value_of` ·
    `in_type`)과 **글자 그대로 같아야** 플래너가 맞춰 본다."""
    return (
        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON objects "
        f"((properties ->> '{_quoted(key)}')) "
        f"WHERE type_id = '{uuid.UUID(str(type_id))}'::uuid AND deleted_at IS NULL"
    )


def wanted(db: Session, *, min_rows: int = MIN_ROWS) -> dict[str, tuple[uuid.UUID, str]]:
    """큰 타입의 유일 칸 → 색인 이름 : (타입, 칸)."""
    pairs = sorted(
        (owner, str(key))
        for owner, key in db.execute(
            select(PropertyDef.owner_id, PropertyDef.key).where(
                PropertyDef.owner_kind == "type",
                PropertyDef.unique.is_(True),
                PropertyDef.data_type.not_in(DETACHED_KINDS),
            )
        )
    )
    out: dict[str, tuple[uuid.UUID, str]] = {}
    sizes: dict[uuid.UUID, int] = {}
    for owner, key in pairs:
        if owner not in sizes:
            sizes[owner] = int(
                db.scalar(
                    select(func.count())
                    .select_from(ObjectInstance)
                    .where(ObjectInstance.type_id == owner)
                )
                or 0
            )
        if sizes[owner] >= min_rows:
            out[name_of(owner, key)] = (owner, key)
    return out


def existing(db: Session) -> dict[str, bool]:
    """있는 유일 칸 색인 → 쓸 수 있나(세우다 끊기면 INVALID 로 남는다)."""
    rows = db.execute(
        text(
            "SELECT c.relname, i.indisvalid FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_class t ON t.oid = i.indrelid "
            "WHERE t.relname = 'objects' AND c.relname LIKE :prefix"
        ),
        {"prefix": f"{PREFIX}%"},
    )
    return {str(name): bool(valid) for name, valid in rows}


@dataclass
class Synced:
    created: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def sync(
    engine: Engine,
    db: Session,
    *,
    min_rows: int = MIN_ROWS,
    say: Callable[[str], None] = lambda _line: None,
) -> Synced:
    """있어야 할 색인을 세우고 안 쓰는 것을 지운다 — **하나씩, 자동 커밋으로.** 실패한 것은
    적고 넘어간다(다음 차례에 다시)."""
    want = wanted(db, min_rows=min_rows)
    have = existing(db)
    db.rollback()  # 읽은 트랜잭션을 닫는다 — 열린 채면 CONCURRENTLY 가 그것을 기다린다
    done = Synced()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(f"SET lock_timeout = '{LOCK_TIMEOUT}'"))
        for name, valid in sorted(have.items()):
            if name in want and valid:
                continue
            try:
                connection.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))
                done.dropped.append(name)
                say(f"유일 칸 색인 지움: {name}" + ("" if valid else " (세우다 끊긴 것)"))
            except Exception as caught:
                done.failed.append(f"{name}: {caught}")
        for name, (type_id, key) in sorted(want.items()):
            if have.get(name):
                continue
            say(f"유일 칸 색인 세우는 중: {name} ({key})")
            try:
                connection.execute(text(create_sql(name, type_id, key)))
                done.created.append(name)
            except Exception as caught:
                # 끊긴 것은 INVALID 로 남는다 — 다음 차례에 지우고 다시 세운다.
                done.failed.append(f"{name}: {caught}")
    return done
