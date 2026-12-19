"""열람 제한의 판정(ADR 0112) — **이 사람에게 걸리는 규칙**을 요청마다 한 번 읽는다.

규칙(`view_restrictions`)은 타입에 붙는다 — 타입 전부(`type`) · 값이 맞는 객체(`row`) · 칸 하나
(`field`). 정한 부서의 구성원이면 그 규칙은 그 사람에게 걸리지 않는다. 시스템 관리자에게는
하나도 안 걸린다.

    limits_of(user)            그 사람의 ViewLimits — 사용자 객체에 붙여 두고 다시 쓴다
    ViewLimits.object_clause   가려진 객체를 빼는 SQL 조건(`visible_owner_clause` 가 붙인다)
    ViewLimits.rules_clause    그중 타입 · 값 규칙만 — 소유 부서 예외 없이
    ViewLimits.hides           같은 판정을 읽어 둔 줄에(파이썬)
    ViewLimits.masked_keys     그 타입에서 그 사람이 못 보는 칸

**규칙을 상수로 펼친다.** 규칙 표를 질의마다 끼워 넣으면(상관 하위 질의) 2,000만 건 목록의
계획이 흔들리고, 규칙이 없는 설치도 그 값을 치른다. 그래서 그 사람에게 걸리는 것만 골라
`type_id NOT IN (…)` 같은 식으로 만든다 — 걸리는 것이 없으면 아무것도 안 붙는다.

**소유 부서의 구성원은 자기 부서 객체를 늘 본다**(타입 · 값 규칙만) — 자기 과제를 「대외비」 로
바꾼 부서가 그 과제를 잃으면 고칠 수도 없다. 칸 규칙에는 이 예외가 없다 — 그 칸은 사람과
타입으로만 정한다(못 보는 칸에는 쓰지도 못하니, 「내가 넣은 값을 못 보는」 일이 없다).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import ColumnElement, Text, and_, false, func, not_, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import Session, object_session

from app.modules.accounts.models import User
from app.modules.ontology.models import ViewRestriction
from app.modules.workspaces.models import WorkspaceMember
from app.shared.errors import Forbidden, code

#: 사용자 객체에 붙여 두는 자리 — 요청마다 사용자를 새로 읽으므로 요청이 끝나면 함께 사라진다.
_ATTR = "_sp_view_limits"


@dataclass(frozen=True)
class RowLimit:
    """값 규칙 하나 — 그 타입에서 칸 `key` 의 값이 `values` 중 하나인 객체를 가린다."""

    type_id: uuid.UUID
    key: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class ViewLimits:
    """한 사람에게 걸리는 규칙. 비었으면(`none`) 아무것도 가리지 않는다."""

    hidden_types: frozenset[uuid.UUID] = frozenset()
    rows: tuple[RowLimit, ...] = ()
    masked: Mapping[uuid.UUID, frozenset[str]] = field(default_factory=dict)
    mine: frozenset[uuid.UUID] = frozenset()
    """그 사람의 부서들 — 소유 부서 예외(타입 · 값 규칙)에 쓴다."""

    @property
    def none(self) -> bool:
        return not self.hidden_types and not self.rows and not self.masked

    @property
    def hides_objects(self) -> bool:
        """타입 · 값 규칙이 하나라도 걸리나 — 칸 규칙만이면 객체는 그대로 보인다."""
        return bool(self.hidden_types or self.rows)

    def touches(self, type_id: uuid.UUID) -> bool:
        """그 타입에 이 사람에게 걸리는 규칙이 있나(어느 종류든)."""
        return (
            type_id in self.hidden_types
            or type_id in self.masked
            or any(one.type_id == type_id for one in self.rows)
        )

    def hides_type(self, type_id: uuid.UUID) -> bool:
        """그 타입 전부가 가려졌나(타입 규칙) — 소유 부서 예외는 객체마다라 여기서 안 본다."""
        return type_id in self.hidden_types

    def masked_keys(self, type_id: uuid.UUID) -> frozenset[str]:
        return self.masked.get(type_id, frozenset())

    def masked_in(self, type_ids: Iterable[uuid.UUID]) -> frozenset[str]:
        """여러 타입(인터페이스 목록) 중 하나에서라도 못 보는 칸 — 거르기 · 묶기는 범위 전체에
        걸리므로, 한 타입에서 가려진 칸으로 거르면 그 타입의 값이 새어 나간다."""
        found: set[str] = set()
        for one in type_ids:
            found |= self.masked_keys(one)
        return frozenset(found)

    def mask(self, type_id: uuid.UUID, properties: Mapping[str, Any] | None) -> dict[str, Any]:
        """못 보는 칸을 뺀 값들."""
        values = dict(properties or {})
        hidden = self.masked_keys(type_id)
        if not hidden:
            return values
        return {key: value for key, value in values.items() if key not in hidden}

    def rules_clause(self, entity: Any) -> ColumnElement[bool] | None:
        """타입 · 값 규칙에 안 걸리는 객체 — **소유 부서 예외를 뺀** 조건. 걸리는 것이 없으면
        None. 코어 API 의 「옮겨 가서 안 보임」 처럼 소유 부서가 바뀐 뒤에도 남는 판정이
        필요한 자리가 쓴다 — 예외는 지금의 소유 부서에 붙어 있어, 옮기기 전에 그 사람이
        봤는지를 말하지 않는다."""
        parts: list[ColumnElement[bool]] = []
        if self.hidden_types:
            parts.append(entity.type_id.notin_(sorted(self.hidden_types)))
        for one in self.rows:
            parts.append(
                not_(and_(entity.type_id == one.type_id, _matches(entity.properties, one)))
            )
        return and_(*parts) if parts else None

    def object_clause(self, entity: Any) -> ColumnElement[bool] | None:
        """가려진 객체를 빼는 조건 — `entity` 는 객체 표 또는 그 별칭. 걸리는 것이 없으면
        None."""
        kept = self.rules_clause(entity)
        if kept is None:
            return None
        if self.mine:
            # 소유 부서 예외는 전역 객체(소유 부서 없음)에 없다 — `NULL IN (…)` 은 NULL 이라
            # 그대로 두면 가려진 전역 객체에서 조건 전체가 NULL 이 된다. 거르는 자리는 같게
            # 빼지만, 뒤집어 「못 보는 객체」 를 찾는 자리(`~조건`)는 그 객체를 놓쳐 이력 ·
            # 참조 이름 · 변경 이력에 가린 이름이 섰다(2026-12-19 점검). 참 · 거짓 둘로만.
            own = func.coalesce(entity.owner_workspace_id.in_(sorted(self.mine)), false())
            return or_(own, kept)
        return kept

    def hides(
        self,
        type_id: uuid.UUID,
        properties: Mapping[str, Any] | None,
        owner_workspace_id: uuid.UUID | None,
    ) -> bool:
        """`object_clause` 와 같은 판정을 읽어 둔 줄에."""
        if owner_workspace_id is not None and owner_workspace_id in self.mine:
            return False
        if type_id in self.hidden_types:
            return True
        values = properties or {}
        return any(
            one.type_id == type_id and bool(texts_of(values.get(one.key)) & set(one.values))
            for one in self.rows
        )

    def key(self) -> str:
        """같은 규칙이 걸리는 사람끼리 같은 글자 — 사람마다 다른 결과를 담아 두는 곳의 열쇠."""
        if self.none:
            return ""
        body = json.dumps(
            {
                "types": sorted(str(one) for one in self.hidden_types),
                "rows": sorted(
                    [str(one.type_id), one.key, list(one.values)] for one in self.rows
                ),
                "masked": sorted([str(k), sorted(v)] for k, v in self.masked.items()),
                "mine": sorted(str(one) for one in self.mine) if self.hides_objects else [],
            },
            ensure_ascii=False,
        )
        return hashlib.sha256(body.encode()).hexdigest()[:16]


NONE = ViewLimits()


def texts_of(value: Any) -> set[str]:
    """값 규칙이 견주는 글자들 — SQL 의 `->>`(값 하나) · `?|`(목록의 글자)와 같은 결과."""
    items = value if isinstance(value, list) else [value]
    found: set[str] = set()
    for item in items:
        if item is None:
            continue
        if isinstance(item, bool):
            found.add("true" if item else "false")
        elif isinstance(item, str):
            found.add(item)
        elif not isinstance(value, list):
            found.add(json.dumps(item, ensure_ascii=False))
    return found


def _matches(properties: Any, rule: RowLimit) -> ColumnElement[bool]:
    """칸의 값이 규칙의 값 중 하나인가 — 값 하나는 `->>`, 목록은 `?|`. 칸이 비면 거짓
    (NULL 이면 `NOT (…)` 이 NULL 이 되어 그 타입의 빈 칸 객체가 통째로 사라진다)."""
    cell = properties[rule.key]
    values = list(rule.values)
    return func.coalesce(
        or_(cell.astext.in_(values), cell.has_any(array(values, type_=Text))), false()
    )


def load(db: Session, user_id: uuid.UUID) -> ViewLimits:
    """규칙 표 한 번 + (규칙이 있으면) 소속 한 번."""
    rules = db.execute(
        select(
            ViewRestriction.type_id,
            ViewRestriction.kind,
            ViewRestriction.key,
            ViewRestriction.values,
            ViewRestriction.workspace_ids,
        )
    ).all()
    if not rules:
        return NONE
    mine = {
        str(one)
        for one in db.scalars(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
        )
    }
    hidden: set[uuid.UUID] = set()
    rows: list[RowLimit] = []
    masked: dict[uuid.UUID, set[str]] = {}
    for type_id, kind, key, values, allowed in rules:
        if mine & set(allowed or []):
            continue
        if kind == "type":
            hidden.add(type_id)
        elif kind == "row":
            rows.append(RowLimit(type_id, key, tuple(str(one) for one in values or [])))
        elif kind == "field":
            masked.setdefault(type_id, set()).add(key)
    return ViewLimits(
        hidden_types=frozenset(hidden),
        rows=tuple(rows),
        masked={type_id: frozenset(keys) for type_id, keys in masked.items()},
        mine=frozenset(uuid.UUID(one) for one in mine),
    )


def limits_of(user: User | None) -> ViewLimits:
    """그 사람에게 걸리는 규칙 — 처음 물을 때 읽어 사용자 객체에 붙여 둔다. 사람이
    없으면(타이머) · 시스템 관리자면 비었다."""
    if user is None or user.is_system_admin:
        return NONE
    cached = user.__dict__.get(_ATTR)
    if isinstance(cached, ViewLimits):
        return cached
    db = object_session(user)
    if db is not None:
        found = load(db, user.id)
    else:
        from app.database import SessionLocal

        with SessionLocal() as own:
            found = load(own, user.id)
    user.__dict__[_ATTR] = found
    return found


def forget(user: User) -> None:
    """붙여 둔 규칙을 버린다 — 같은 사용자 객체로 규칙이 바뀐 뒤를 다시 볼 때(작업 · 시험)."""
    user.__dict__.pop(_ATTR, None)


# --- 거절(ADR 0112) — 라우트 · 일괄 입력 · 묶음이 같은 말을 쓴다 ---


def require_type_open(user: User, type_id: uuid.UUID, label: str) -> None:
    """타입 규칙에 걸리는 사람은 그 타입에 새 객체를 만들지 못한다 — 볼 수 없는 타입에 넣는
    것은 남의 자리에 넣는 것이다(403 OBJECTS-0171)."""
    if limits_of(user).hides_type(type_id):
        raise Forbidden(
            code("OBJECTS", 171),
            f"{label}은(는) 열람 제한이 걸린 타입이라 추가할 수 없습니다 — 볼 수 있는 부서는 "
            "정의 › 열람 제한에 있습니다.",
        )


def require_readable(user: User, type_ids: Iterable[uuid.UUID], keys: Iterable[str]) -> None:
    """못 보는 칸으로 거르거나 묶으면 403 OBJECTS-0172 — 「단가 > 100만」 으로 거르면 줄마다
    값을 안 보여도 값이 새어 나간다. 인터페이스 목록이면 구현 타입 하나에서라도 가려진
    칸이다."""
    hidden = sorted(limits_of(user).masked_in(type_ids) & set(keys))
    if hidden:
        raise Forbidden(
            code("OBJECTS", 172),
            f"볼 수 없는 칸입니다: {', '.join(hidden)} — 이 칸으로 거르거나 묶거나 셀 수 "
            "없습니다(열람 제한).",
            details={"keys": hidden},
        )


def require_writable(user: User, type_id: uuid.UUID, keys: Iterable[str]) -> None:
    """못 보는 칸에 값을 보내면 403 OBJECTS-0173 — 못 보는 값을 덮거나 지우는 것도 그 값을
    다루는 일이다. 수정은 보낸 칸만 합치므로 보내지 않은 가린 값은 그대로 남는다."""
    hidden = sorted(limits_of(user).masked_keys(type_id) & set(keys))
    if hidden:
        raise Forbidden(
            code("OBJECTS", 173),
            f"볼 수 없는 칸에는 값을 넣을 수 없습니다: {', '.join(hidden)}(열람 제한).",
            details={"keys": hidden},
        )
