"""지운 객체 되살리기(ADR 0106).

    GET  /api/objects/{type}/deleted          지운 객체 목록 — 언제 · 누가 · 어떻게 지웠나,
                                              되살릴 수 있나
    POST /api/objects/{type}/{id}/undelete    되살리기

## 무엇이 돌아오고 무엇이 안 돌아오나

지우기는 행을 없애지 않고 `deleted_at` 만 채운다(AGENTS.md) — 값 · 문서 · 첨부 · 관계(막는
삭제는 관계가 없을 때만 된다) · 연도 · 지켜보기는 그대로 남아 있어 `deleted_at` 을 비우면 함께
돌아온다. 별칭만은 지울 때 비운다(남기면 그 이름을 다른 객체가 못 쓴다) — 그래서 지울 때 기록에
남겨 두고(`lifecycle._soft_delete`), 되살릴 때 **그사이 아무도 안 쓰게 된 것만** 돌려놓는다.

안 돌아오는 것은 화면이 미리 말한다(`notes`):
- 「참조를 비우고 삭제」 로 비운 남의 칸 · 끊은 관계 — 그 객체마다 기록이 따로 남았고, 그사이
  고쳐졌을 수 있다. 되살리기가 남의 객체를 말없이 고치지 않는다.
- 이 기능 전에 지웠거나 기록이 보관 기한으로 지워진 객체의 별칭.

## 지운 동안 바뀐 정의 — 되살릴 때 맞춘다(2026-12-19 점검)

지운 동안의 정의 변경은 살아 있는 객체만 바꾼다 — 선택할 값 이름 변경 · 승격(`codebook`) ·
종류 변경(`retype`) · 병합의 참조 다시 쓰기(참조 색인에 지운 객체의 줄이 없다). 그래서 남아
있던 값이 그대로 돌아오면 지금 정의에 안 맞을 수 있고, 수정은 저장된 값 전체를 지금 정의로
검사하므로 **다른 칸 하나만 수정해도** 손대지 않은 그 칸 때문에 거절된다. 되살리기는 그것을
이렇게 맞춘다(`_Fit` — 목록과 되살리기가 같은 판정 · 같은 말):

- **병합된 객체를 가리키는 참조는 남은 객체로 바꿔 적는다** — 병합이 살아 있는 객체에 한 것과
  같은 규칙(`lifecycle.replace_ref`)이고, 되살림 기록에 바뀐 칸이 남는다. 안 바꾸면 그 칸은
  지워진 것을 가리켜 남은 객체의 「가리키는 것」 · 삭제 막기에서 빠진다.
- **나머지 맞지 않는 칸은 막지 않고 칸마다 알린다** — 지운 객체는 수정할 수 없으니 막으면
  되살릴 길이 없다. 선택할 값 · 종류의 짐작 변환은 하지 않는다(사람이 정할 값이다). 목록이
  되살리기 전에 같은 말을 미리 보인다. 못 보는 칸(열람 제한)은 말하지 않는다.
- **지운 동안 삭제한 속성의 남은 저장값(정의에 없는 키)도 알린다** — 화면에는 안 보이고
  객체를 수정해도 그대로 남는 값이라(`objects.services.patched_properties`, 2026-12-19 점검
  G1), 말하지 않으면 되살린 사람이 있는 줄 모른다. 값은 지우지 않는다(같은 키로 속성을 다시
  추가하면 다시 보이는 값이다).

## 막는 것

- **병합된 객체** — 이긴 쪽에 이미 합쳐졌다(참조 · 관계 · 별칭 · 문서가 옮겨 갔다). 되살리면
  같은 것이 둘이 된다. 병합 되돌리기는 다른 일이다.
- **원천이 관리하는 타입**(`managed_by`) · **투영 타입** — 지움은 원천의 일이다.
- **그사이 같은 식별자 · 유일 값의 객체가 생겼으면** — 같은 것이 둘이 된다. 그 객체를 알려 준다
  (볼 수 있으면).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.objects import (
    access,
    aliases,
    display,
    keylock,
    lifecycle,
    system,
    uniqueindex,
)
from app.modules.objects.models import ObjectInstance
from app.modules.objects.services import properties_of, stored_text
from app.modules.ontology import managed
from app.modules.ontology.models import ObjectType, PropertyDef
from app.modules.ontology.services import validate_properties
from app.shared import audit, viewlimits
from app.shared.auth import current_user
from app.shared.batches import chunks
from app.shared.errors import AppError, Conflict, NotFound, code
from app.shared.permissions import visible_owner_clause
from app.shared.text import like_escape

router = APIRouter(prefix="/objects", tags=["objects"])

#: 지운 방법 — 지움 기록의 까닭에서.
How = Literal["delete", "detach", "merge", "undo", "source", "other"]

_HOW_BY_REASON: dict[str, How] = {
    "": "delete",
    "참조를 비우고 지움": "detach",
    lifecycle.MERGED_AWAY: "merge",
    "묶음 한 판 되돌리기": "undo",
}

#: 「참조를 비우고 삭제」 로 지운 객체를 되살릴 때 화면이 미리 말하는 것.
DETACH_NOTE = (
    "참조를 비우고 삭제한 객체입니다 — 그때 비운 다른 객체의 칸과 끊은 관계는 돌아오지 "
    "않습니다(그 객체마다 이력에 남아 있습니다)."
)
#: 지울 때의 별칭 기록이 없을 때.
NO_ALIAS_RECORD_NOTE = (
    "삭제할 때의 별칭 기록이 없어 별칭은 돌려놓지 않았습니다(이 기능 전에 삭제했거나 "
    "기록의 보관 기한이 지났습니다)."
)
#: 지금 정의에 안 맞는 칸의 알림 끝 — 수정은 저장된 값 전체를 지금 정의로 검사한다.
FIX_HINT = "다른 칸을 수정할 때 이 칸도 함께 수정해야 저장됩니다."
#: 병합 사슬을 따라가는 걸음 — 검토함의 대신할 것 찾기(`review._ref_candidates`)와 같다.
MERGE_HOPS = 5
#: 알림에 싣는 값의 길이.
SHOWN_MAX = 40


class MergedIntoOut(BaseModel):
    id: uuid.UUID
    label: str


class DeletedObjectOut(BaseModel):
    id: uuid.UUID
    label: str
    key: str | None
    deleted_at: datetime
    deleted_by: str
    """지운 사람의 그때 이름 — 기록이 보관 기한으로 지워졌으면 빈 글자."""
    how: How
    merged_into: MergedIntoOut | None
    """병합된 객체면 이긴 쪽(볼 수 있을 때만)."""
    aliases: int
    """지울 때 기록한 별칭 수 — 되살리면 아직 아무도 안 쓰는 것만 돌아온다."""
    can_undelete: bool
    blocked: str | None
    """되살릴 수 없으면 그 까닭 한 줄."""
    notes: list[str] = []
    """되살리면 맞추거나 알릴 것(되살릴 수 있을 때만) — 병합된 객체를 가리키던 칸은 남은
    객체로 바꿔 적고, 지금 정의에 맞지 않는 칸(정의에 없는 키 — 삭제한 속성의 남은 저장값
    포함)은 칸마다 말한다. 되살린 뒤의 `notes` 와 같은 판정이다."""


class DeletedPageOut(BaseModel):
    items: list[DeletedObjectOut]
    total: int


class UndeleteOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    label: str
    aliases_restored: int
    aliases_skipped: list[str]
    """그사이 다른 객체가 쓰게 되어 돌려놓지 않은 별칭."""
    notes: list[str]
    """돌아오지 않은 것 · 되살리며 맞춘 것(병합된 객체를 가리키던 칸 → 남은 객체) · 지금 정의에
    맞지 않는 칸(정의에 없는 키 포함) — 화면이 그대로 보인다."""


def _type(db: Session, slug: str) -> ObjectType:
    row = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if row is None:
        raise NotFound(code("OBJECTS", 10), f"타입을 찾을 수 없습니다: {slug}")
    return row


def _type_block(object_type: ObjectType) -> str | None:
    """타입 때문에 되살릴 수 없으면 그 까닭."""
    if system.is_system(object_type):
        return "투영 타입의 객체는 원 표가 관리합니다 — 되살리지 않습니다."
    if object_type.managed_by:
        return (
            f"원천({object_type.managed_by})이 관리하는 타입입니다 — 원천에서 다시 보내면 "
            "들어옵니다."
        )
    return None


def why_blocked(
    object_type: ObjectType, row: ObjectInstance, editor: access.Editor
) -> str | None:
    """이 사람이 이 지운 객체를 되살릴 수 없으면 그 까닭 한 줄 — 목록과 지운 객체 주소의 안내
    (OBJECTS-0167)가 같은 말을 한다. 식별자 겹침은 되살릴 때 본다(`_require_free`)."""
    blocked = _type_block(object_type)
    if blocked is None and row.merged_into_id is not None:
        blocked = "병합된 객체입니다 — 남은 객체에 이미 합쳐져 있어 되살리지 않습니다."
    if blocked is None and not editor(object_type, row):
        blocked = "이 객체를 수정할 수 있는 사람(부서 관리자 · 만든 사람)만 되살립니다."
    return blocked


def _last_deletions(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, AuditEntry]:
    """객체마다 **마지막** 지움 기록."""
    if not ids:
        return {}
    ranked = (
        select(
            AuditEntry.id,
            func.row_number()
            .over(partition_by=AuditEntry.target_id, order_by=AuditEntry.seq.desc())
            .label("n"),
        )
        .where(
            AuditEntry.target_table == "objects",
            AuditEntry.action == "object.delete",
            AuditEntry.target_id.in_(ids),
        )
        .subquery()
    )
    rows = db.scalars(
        select(AuditEntry).join(ranked, ranked.c.id == AuditEntry.id).where(ranked.c.n == 1)
    )
    return {row.target_id: row for row in rows if row.target_id is not None}


def _how(row: ObjectInstance, entry: AuditEntry | None) -> How:
    if row.merged_into_id is not None:
        return "merge"
    if entry is None:
        return "other"
    reason = entry.reason or ""
    if reason in _HOW_BY_REASON:
        return _HOW_BY_REASON[reason]
    if reason.startswith("원천("):
        return "source"
    return "other"


def _recorded_aliases(entry: AuditEntry | None) -> list[Any]:
    if entry is None:
        return []
    found = (entry.changes or {}).get(lifecycle.ALIAS_RECORD)
    return found if isinstance(found, list) else []


# --- 지금 정의에 맞추기 ---------------------------------------------------------------


@dataclass(frozen=True)
class _Moved:
    """병합된 객체를 가리키던 참조 하나 — 되살릴 때 남은 객체로 바꿔 적는다."""

    definition: PropertyDef
    old: uuid.UUID
    new: uuid.UUID


def _ref_items(raw: Any) -> list[str]:
    """참조 칸 값(글자 하나 · 목록)의 글자들."""
    return [
        one
        for one in (raw if isinstance(raw, list) else [raw])
        if isinstance(one, str) and one
    ]


def _as_id(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _shown(value: Any) -> str:
    """알림에 싣는 값 — 짧게. 목록은 쉼표로 잇는다."""
    if value in (None, "", []):
        return "비어 있음"
    text = ", ".join(str(one) for one in value) if isinstance(value, list) else str(value)
    return text if len(text) <= SHOWN_MAX else text[: SHOWN_MAX - 1] + "…"


def _merge_ends(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """ids 중 **병합되어 삭제된** 것 → 병합 사슬 끝의 살아 있는 객체. 사슬이 `MERGE_HOPS`
    걸음을 넘거나 끝이 살아 있지 않으면 안 든다 — 그 칸은 삭제된 것을 가리키는 칸으로 알린다.
    걸음마다 질의 하나(덩어리로)."""
    hop: dict[uuid.UUID, uuid.UUID] = {}
    for part in chunks(sorted(ids)):
        for one_id, into in db.execute(
            select(ObjectInstance.id, ObjectInstance.merged_into_id).where(
                ObjectInstance.id.in_(part),
                ObjectInstance.deleted_at.is_not(None),
                ObjectInstance.merged_into_id.is_not(None),
            )
        ):
            hop[one_id] = into
    ends: dict[uuid.UUID, uuid.UUID] = {}
    for _ in range(MERGE_HOPS):
        if not hop:
            break
        state: dict[uuid.UUID, tuple[bool, uuid.UUID | None]] = {}
        for part in chunks(sorted(set(hop.values()))):
            for one_id, deleted_at, into in db.execute(
                select(
                    ObjectInstance.id, ObjectInstance.deleted_at, ObjectInstance.merged_into_id
                ).where(ObjectInstance.id.in_(part))
            ):
                state[one_id] = (deleted_at is None, into)
        following: dict[uuid.UUID, uuid.UUID] = {}
        for origin, at in hop.items():
            alive, into = state.get(at, (False, None))
            if alive:
                ends[origin] = at
            elif into is not None:
                following[origin] = into
        hop = following
    return ends


def _follow(
    refs: list[PropertyDef], values: dict[str, Any], ends: dict[uuid.UUID, uuid.UUID]
) -> tuple[dict[str, Any], list[_Moved]]:
    """참조 칸에서 병합된 것을 남은 객체로 — 병합이 살아 있는 객체에 한 것과 같은 규칙
    (`lifecycle.replace_ref` — 여러 값이면 그 자리만, 겹치면 하나로)."""
    out = dict(values)
    moved: list[_Moved] = []
    for definition in refs:
        for item in _ref_items(out.get(definition.key)):
            found = _as_id(item)
            new = ends.get(found) if found is not None else None
            if found is None or new is None:
                continue
            out = lifecycle.replace_ref(out, definition.key, item, str(new))
            moved.append(_Moved(definition, found, new))
    return out, moved


class _Fit:
    """지운 객체들의 값을 **지금 정의**에 비춰 본다(모듈 설명의 「되살릴 때 맞춘다」) — 목록의
    한 쪽과 되살리기가 같은 판정 · 같은 말을 쓴다.

        values[id]   병합된 것을 가리키던 참조를 남은 객체로 바꾼 값 — 되살리면 이 값이 된다
        moved[id]    바꾼 참조들
        notes(id)    칸마다 알릴 말 — 바꾼 참조 · 지금 정의에 맞지 않는 값 · 삭제된 것을
                     가리킴 · 정의에 없는 키(남은 저장값)

    맞지 않는 값의 판정은 저장 검사와 같다 — 칸 하나씩 `validate_properties`(선택할 값 ·
    종류 · 필수 · 여러 값), 가리키는 것이 있나는 `system.missing_refs`(수정이 손대지 않은
    칸까지 보는 그것). **정의에 없는 키**(지운 동안 삭제한 속성의 남은 저장값)도 말한다 —
    화면에는 안 보이지만 객체를 수정해도 그대로 남는 값이다(수정은 보낸 칸만 정의로 검사한다,
    `objects.services.patched_properties` — 2026-12-19 점검 G1). 값은 지우지 않는다 — 같은
    키로 속성을 다시 추가하면 다시 보이는 값이다(용어집 「남은 저장값」). 못 보는 칸(열람
    제한)은 말하지 않는다 — 값이 새지 않게."""

    def __init__(
        self,
        db: Session,
        user: User,
        object_type: ObjectType,
        defs: list[PropertyDef],
        rows: list[ObjectInstance],
    ) -> None:
        self.defs = defs
        self.masked = viewlimits.limits_of(user).masked_keys(object_type.id)
        refs = [one for one in defs if one.data_type == "object_ref"]
        pointed = {
            found
            for row in rows
            for definition in refs
            for item in _ref_items((row.properties or {}).get(definition.key))
            if (found := _as_id(item)) is not None
        }
        ends = _merge_ends(db, pointed)
        self.values: dict[uuid.UUID, dict[str, Any]] = {}
        self.moved: dict[uuid.UUID, list[_Moved]] = {}
        for row in rows:
            self.values[row.id], self.moved[row.id] = _follow(refs, row.properties or {}, ends)
        # 바꾼 뒤에도 없는 것을 가리키는 칸 — 한 쪽 전부를 한 번에 묻는다.
        union = {
            definition.key: [
                item
                for values in self.values.values()
                for item in _ref_items(values.get(definition.key))
            ]
            for definition in refs
        }
        missing: list[str] = []
        if any(union.values()):
            try:
                missing = system.missing_refs(db, refs, union)
            except AppError:
                # 원 표 등록이 빠진 타입을 가리키는 칸(OBJECTS-0070) — 그 칸은 말하지 못해도
                # 목록 · 되살리기 전체를 멈추지 않는다.
                missing = []
        self.missing = {uuid.UUID(one) for one in missing}
        named = {one.old for many in self.moved.values() for one in many}
        named |= {one.new for many in self.moved.values() for one in many}
        self.names = self._names(db, user, named | self.missing)

    @staticmethod
    def _names(db: Session, user: User, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        """알림에 쓸 이름 — 보여 줄 이름(ADR 0088), 못 보는 객체는 「(볼 수 없는 객체)」. 객체
        표에 없는 것(영구 삭제 · 원 표의 행)은 안 든다."""
        if not ids:
            return {}
        labels: dict[uuid.UUID, str] = {}
        for part in chunks(sorted(ids)):
            for one_id, label in db.execute(
                select(ObjectInstance.id, ObjectInstance.label).where(
                    ObjectInstance.id.in_(part)
                )
            ):
                labels[one_id] = label
        hidden = system.hidden_objects(db, user, labels)
        shown = display.labels_for_ids(db, user, [one for one in labels if one not in hidden])
        return {
            one: system.HIDDEN_LABEL if one in hidden else shown.get(one, label)
            for one, label in labels.items()
        }

    def _name(self, object_id: uuid.UUID) -> str:
        found = self.names.get(object_id)
        return f"「{found}」" if found is not None else str(object_id)

    def _problem(self, definition: PropertyDef, values: dict[str, Any]) -> str | None:
        raw = values.get(definition.key)
        given = {definition.key: raw} if definition.key in values else {}
        try:
            validate_properties([definition], given)
        except AppError as caught:
            reason = caught.message.removeprefix(f"{definition.label}: ")
            return (
                f"「{definition.label}」 칸의 값({_shown(raw)})이 지금 정의에 맞지 않습니다 — "
                f"{reason} {FIX_HINT}"
            )
        if definition.data_type != "object_ref":
            return None
        dead = [
            found
            for item in _ref_items(raw)
            if (found := _as_id(item)) is not None and found in self.missing
        ]
        if not dead:
            return None
        names = ", ".join(self._name(one) for one in dead)
        return f"「{definition.label}」 칸이 삭제된 객체를 가리킵니다: {names} — {FIX_HINT}"

    def notes(self, object_id: uuid.UUID, *, done: bool) -> list[str]:
        """칸 차례로 — 그 칸의 바꾼 참조, 그다음 맞지 않는 값, 끝으로 정의에 없는 키(키
        차례). `done` 이면 되살린 뒤의 말."""
        values = self.values[object_id]
        out: list[str] = []
        for definition in self.defs:
            if definition.key in self.masked:
                continue
            for one in self.moved[object_id]:
                if one.definition.key != definition.key:
                    continue
                how = (
                    "가리키던 객체가 그사이 병합되어 남은 객체로 바꿔 적었습니다."
                    if done
                    else "가리키던 객체가 그사이 병합되어, 되살리면 남은 객체로 바꿔 적습니다."
                )
                out.append(
                    f"「{definition.label}」 칸: {self._name(one.old)} → "
                    f"{self._name(one.new)} — {how}"
                )
            problem = self._problem(definition, values)
            if problem:
                out.append(problem)
        # 정의에 없는 키 — 속성은 이름째 삭제되어 키로만 부른다. 값은 그대로 둔다(클래스 설명).
        known = {definition.key for definition in self.defs}
        for key in sorted(set(values) - known - self.masked):
            out.append(
                f"「{key}」 칸은 지금 정의에 없습니다(삭제한 속성의 남은 저장값: "
                f"{_shown(values[key])}) — 화면에서는 안 보이고 객체를 수정해도 그대로 "
                "남습니다. 같은 키로 속성을 다시 추가하면 값이 다시 보입니다."
            )
        return out


@router.get("/{type_slug}/deleted", response_model=DeletedPageOut)
def deleted_objects(
    type_slug: str,
    q: str = Query(default="", max_length=200, description="이름 · 식별자에 든 글자"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DeletedPageOut:
    """볼 수 있는 지운 객체 — 최근에 지운 것부터. 줄마다 되살릴 수 있나와 그 까닭."""
    object_type = _type(db, type_slug)
    where = [
        ObjectInstance.type_id == object_type.id,
        ObjectInstance.deleted_at.is_not(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    ]
    text = q.strip()
    if text:
        pattern = f"%{like_escape(text)}%"
        where.append(
            or_(
                ObjectInstance.label.ilike(pattern, escape="\\"),
                ObjectInstance.key.ilike(pattern, escape="\\"),
            )
        )
    total = int(db.scalar(select(func.count()).select_from(ObjectInstance).where(*where)) or 0)
    rows = list(
        db.scalars(
            select(ObjectInstance)
            .where(*where)
            .order_by(ObjectInstance.deleted_at.desc(), ObjectInstance.id)
            .limit(limit)
            .offset(offset)
        )
    )
    entries = _last_deletions(db, [one.id for one in rows])
    winners = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_([r.merged_into_id for r in rows if r.merged_into_id]),
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }
    editor = access.Editor(db, user)
    blocks = {row.id: why_blocked(object_type, row, editor) for row in rows}
    # 되살릴 수 있는 줄만 — 되살리면 맞추거나 알릴 것을 되살리기 전에 말한다(되살리기와
    # 같은 판정).
    fit = _Fit(
        db,
        user,
        object_type,
        properties_of(db, object_type.id),
        [row for row in rows if blocks[row.id] is None],
    )
    items: list[DeletedObjectOut] = []
    for row in rows:
        entry = entries.get(row.id)
        winner = winners.get(row.merged_into_id) if row.merged_into_id else None
        blocked = blocks[row.id]
        items.append(
            DeletedObjectOut(
                id=row.id,
                label=row.label,
                key=row.key,
                deleted_at=row.deleted_at or datetime.min,
                deleted_by=entry.actor_label if entry is not None else "",
                how=_how(row, entry),
                merged_into=MergedIntoOut(id=winner.id, label=winner.label)
                if winner
                else None,
                aliases=len(_recorded_aliases(entry)),
                can_undelete=blocked is None,
                blocked=blocked,
                notes=fit.notes(row.id, done=False) if blocked is None else [],
            )
        )
    return DeletedPageOut(items=items, total=total)


def _require_free(
    db: Session,
    user: User,
    object_type: ObjectType,
    defs: list[PropertyDef],
    row: ObjectInstance,
) -> None:
    """식별자 · 유일 값이 그사이 다른 객체의 것이 됐으면 막는다(OBJECTS-0166) — 그 객체를
    알려 준다(볼 수 있을 때만, 없는 것과 안 보이는 것은 같은 말)."""
    clashes: list[tuple[str, ObjectInstance]] = []
    scope = []
    if object_type.key_scope == "workspace":
        scope.append(
            ObjectInstance.owner_workspace_id.is_(None)
            if row.owner_workspace_id is None
            else ObjectInstance.owner_workspace_id == row.owner_workspace_id
        )
    if row.key is not None:
        other = db.scalar(
            select(ObjectInstance).where(
                ObjectInstance.type_id == object_type.id,
                ObjectInstance.key == row.key,
                ObjectInstance.deleted_at.is_(None),
                ObjectInstance.id != row.id,
                *scope,
            )
        )
        if other is not None:
            clashes.append((f"식별자 {row.key}", other))
    values = row.properties or {}
    for definition in defs:
        if not definition.unique or values.get(definition.key) in (None, "", []):
            continue
        # 타입 · 칸 키는 글자로 박은 식이다 — 큰 타입의 유일 칸 색인과 글자 그대로 같아야
        # 플래너가 그것을 탄다(`services.require_unique_properties` 와 같다).
        other = db.scalar(
            select(ObjectInstance)
            .where(
                uniqueindex.in_type(object_type.id),
                uniqueindex.equals(definition.key, stored_text(values[definition.key])),
                ObjectInstance.id != row.id,
                *scope,
            )
            .limit(1)
        )
        if other is not None:
            clashes.append((f"{definition.label} {values[definition.key]}", other))
    if not clashes:
        return
    what, other = clashes[0]
    seen = db.scalar(
        select(ObjectInstance.id).where(
            ObjectInstance.id == other.id,
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    details: dict[str, Any] = {"what": what}
    holder = "다른 객체"
    if seen is not None:
        details.update({"object_id": str(other.id), "type_slug": object_type.slug})
        holder = f"「{other.label}」"
    raise Conflict(
        code("OBJECTS", 166),
        f"그사이 {holder}이(가) 같은 값({what})을 쓰고 있어 되살리지 않았습니다 — 같은 것이 "
        "둘이 되면 둘 다 못 믿게 됩니다. 그 객체에 필요한 값을 옮겨 적으세요.",
        details=details,
    )


@router.post("/{type_slug}/{object_id}/undelete", response_model=UndeleteOut)
def undelete_object(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> UndeleteOut:
    """지운 객체를 되살린다 — 값 · 문서 · 첨부 · 관계 · 연도 · 지켜보기는 그대로 있던 것이
    돌아오고, 별칭은 지울 때 기록한 것 중 그사이 아무도 안 쓰게 된 것만 돌아온다. 그사이 병합된
    객체를 가리키던 칸은 남은 객체로 바꿔 적고, 지금 정의에 맞지 않는 칸은 `notes` 로 알린다
    (모듈 설명의 「되살릴 때 맞춘다」)."""
    object_type = _type(db, type_slug)
    blocked = _type_block(object_type)
    if blocked is not None:
        raise Conflict(code("OBJECTS", 165), blocked)
    managed.require_objects_editable(object_type, what="되살리지")
    defs = properties_of(db, object_type.id)
    # 잠금 차례(`keylock`) — 값 잠금이 줄 잠금보다 먼저다. 값은 줄을 읽어야 알지만, 지운 줄의
    # 식별자 · 유일 값은 아무도 안 고친다(지운 객체는 못 고친다) — 먼저 읽어 잠그고, 줄을
    # 잠근 뒤 다시 읽는다.
    peek = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.deleted_at.is_not(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if peek is None:
        raise NotFound(code("OBJECTS", 11), "지운 객체를 찾을 수 없습니다.")
    # 유일한 참조 칸이면 남은 객체로 바꾼 값이 되살아날 값이다 — 그 값을 잠근다.
    ahead = _Fit(db, user, object_type, defs, [peek])
    keylock.hold_values(
        db,
        object_type,
        owner_workspace_id=peek.owner_workspace_id,
        key=peek.key,
        defs=defs,
        values=ahead.values[peek.id],
    )
    row = db.scalar(
        select(ObjectInstance)
        .where(
            ObjectInstance.id == object_id,
            ObjectInstance.deleted_at.is_not(None),
            # 잠근 값은 이 타입 · 이 부서의 것이다 — 그사이 옮기기(지운 객체도 옮긴다)가 다른
            # 타입 · 부서로 보냈으면 그 정의로 검사하지 않은 채 되살리게 된다(2026-12-06 검토).
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.owner_workspace_id.is_not_distinct_from(peek.owner_workspace_id),
        )
        .with_for_update(of=ObjectInstance)
        .execution_options(populate_existing=True)
    )
    if row is None:
        # 그사이 누가 먼저 되살렸거나, 다른 타입 · 부서로 옮겼다.
        raise NotFound(
            code("OBJECTS", 11),
            "지운 객체를 찾을 수 없습니다 — 그사이 되살렸거나 다른 타입 · 부서로 "
            "옮겨졌습니다.",
        )
    if row.merged_into_id is not None:
        raise Conflict(
            code("OBJECTS", 164),
            "병합된 객체입니다 — 남은 객체에 이미 합쳐져 있어(참조 · 관계 · 별칭 · 문서가 "
            "옮겨 감) 되살리면 같은 것이 둘이 됩니다.",
            details={"merged_into": str(row.merged_into_id)},
        )
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 17))
    # 잠근 뒤의 값으로 다시 본다. 병합된 객체를 가리키던 칸은 남은 객체로 — 유일 값 겹침도 바꾼
    # 값으로 본다(남은 객체를 이미 다른 객체가 그 칸에 쓰면 같은 것이 둘이 된다).
    fit = _Fit(db, user, object_type, defs, [row])
    moved = fit.moved[row.id]
    before = dict(row.properties or {})
    if moved:
        row.properties = fit.values[row.id]
    _require_free(db, user, object_type, defs, row)

    entry = _last_deletions(db, [row.id]).get(row.id)
    how = _how(row, entry)
    row.deleted_at = None
    db.flush()
    recorded = _recorded_aliases(entry)
    restored, skipped = aliases.restore_dropped(db, row, recorded)
    notes: list[str] = []
    if how == "detach":
        notes.append(DETACH_NOTE)
    if entry is None or lifecycle.ALIAS_RECORD not in (entry.changes or {}):
        notes.append(NO_ALIAS_RECORD_NOTE)
    elif (entry.changes or {}).get(lifecycle.ALIAS_RECORD_TRUNCATED):
        notes.append(
            f"별칭이 많아 삭제할 때 앞의 {lifecycle.ALIAS_RECORD_LIMIT:,}개만 기록했습니다 — "
            "나머지는 돌려놓지 않았습니다."
        )
    if skipped:
        notes.append(
            f"별칭 {len(skipped)}개는 그사이 다른 객체가 쓰고 있어 돌려놓지 않았습니다."
        )
    notes.extend(fit.notes(row.id, done=True))
    changes: dict[str, Any] = {
        "how": how,
        "aliases_restored": restored,
        "aliases_skipped": skipped[:50],
    }
    if moved:
        # 바꾼 칸만 — 이력이 그 칸만 되짚는다(`keys`, 병합의 참조 다시 쓰기와 같은 모양).
        keys = sorted({one.definition.key for one in moved})
        after = row.properties or {}
        changes["properties"] = {
            "before": {key: before[key] for key in keys if key in before},
            "after": {key: after[key] for key in keys if key in after},
            "keys": keys,
        }
    audit.record(
        db,
        action="object.undelete",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes=changes,
    )
    db.commit()
    return UndeleteOut(
        id=row.id,
        type_slug=object_type.slug,
        label=row.label,
        aliases_restored=restored,
        aliases_skipped=skipped,
        notes=notes,
    )
