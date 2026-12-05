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

## 막는 것

- **병합된 객체** — 이긴 쪽에 이미 합쳐졌다(참조 · 관계 · 별칭 · 문서가 옮겨 갔다). 되살리면
  같은 것이 둘이 된다. 병합 되돌리기는 다른 일이다.
- **원천이 관리하는 타입**(`managed_by`) · **투영 타입** — 지움은 원천의 일이다.
- **그사이 같은 식별자 · 유일 값의 객체가 생겼으면** — 같은 것이 둘이 된다. 그 객체를 알려 준다
  (볼 수 있으면).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.objects import access, aliases, keylock, lifecycle, system, uniqueindex
from app.modules.objects.models import ObjectInstance
from app.modules.objects.services import properties_of, stored_text
from app.modules.ontology import managed
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import audit
from app.shared.auth import current_user
from app.shared.errors import Conflict, NotFound, code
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
    items: list[DeletedObjectOut] = []
    for row in rows:
        entry = entries.get(row.id)
        winner = winners.get(row.merged_into_id) if row.merged_into_id else None
        blocked = why_blocked(object_type, row, editor)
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
    돌아오고, 별칭은 지울 때 기록한 것 중 그사이 아무도 안 쓰게 된 것만 돌아온다."""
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
    keylock.hold_values(
        db,
        object_type,
        owner_workspace_id=peek.owner_workspace_id,
        key=peek.key,
        defs=defs,
        values=peek.properties or {},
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
    audit.record(
        db,
        action="object.undelete",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes={
            "how": how,
            "aliases_restored": restored,
            "aliases_skipped": skipped[:50],
        },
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
