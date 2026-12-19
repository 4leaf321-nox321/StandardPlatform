"""열람 제한의 창구(ADR 0112) — `/api/ontology/view-restrictions`.

읽기는 로그인한 누구나 — 무엇이 누구에게 가려졌는지는 정의처럼 설치의 약속이고, 가려진 사람이
「왜 안 보이지」 를 물을 자리가 여기다(`applies_to_me`). 만들기 · 수정 · 삭제는 **시스템
관리자만**(토큰은 `ontology:write`, `app/main.py` 의 `/api/ontology` 범위).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.objects.services import properties_of
from app.modules.ontology import restriction_workspaces, restrictions
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.ontology.schemas import (
    ViewRestrictionIn,
    ViewRestrictionOut,
    ViewRestrictionPatch,
    ViewRestrictionsOut,
    ViewRestrictionWorkspaceOut,
)
from app.modules.semantic import services as semantic
from app.modules.workspaces.models import WorkspaceMember
from app.shared import viewlimits
from app.shared.auth import current_user, require_system_admin

router = APIRouter(prefix="/ontology/view-restrictions", tags=["ontology"])

#: 지워진 부서의 이름 자리(용어집).
GONE_WORKSPACE = "(삭제된 부서)"


def _outs(db: Session, user: User, rows: list[ViewRestriction]) -> list[ViewRestrictionOut]:
    types = {
        row.id: row
        for row in db.scalars(
            select(ObjectType).where(ObjectType.id.in_({one.type_id for one in rows}))
        )
    }
    # 부서마다 보관인가 · 구성원 몇 명 — 통폐합 · 보관 뒤 이름만 보이면 「볼 수 있는 부서:
    # 구매팀」 이 멀쩡해 보여 원인을 못 찾는다(2026-12-19 점검).
    states = restriction_workspaces.workspace_states(
        db, {one for row in rows for one in row.workspace_ids}
    )
    people = {
        one.id: (one.display_name or one.email)
        for one in db.scalars(
            select(User).where(
                User.id.in_({row.created_by_id for row in rows if row.created_by_id})
            )
        )
    }
    mine = (
        set()
        if user.is_system_admin
        else {
            str(one)
            for one in db.scalars(
                select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
            )
        }
    )
    labels: dict[uuid.UUID, dict[str, str]] = {}
    out: list[ViewRestrictionOut] = []
    for row in rows:
        object_type = types.get(row.type_id)
        if object_type is None:
            continue
        if row.key and row.type_id not in labels:
            labels[row.type_id] = {
                one.key: one.label for one in properties_of(db, row.type_id)
            }
        out.append(
            ViewRestrictionOut(
                id=row.id,
                type_slug=object_type.slug,
                type_label=object_type.label,
                kind=row.kind,
                kind_label=restrictions.KIND_LABELS.get(row.kind, row.kind),
                key=row.key,
                key_label=labels.get(row.type_id, {}).get(row.key, row.key),
                values=list(row.values or []),
                workspaces=[
                    _workspace_out(one, states, user.is_system_admin)
                    for one in row.workspace_ids
                ],
                note=row.note,
                applies_to_me=not user.is_system_admin and not (mine & set(row.workspace_ids)),
                stranded=restriction_workspaces.stranded(row, states),
                created_by_label=people.get(row.created_by_id) if row.created_by_id else None,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return out


def _workspace_out(
    one: str, states: Mapping[str, restriction_workspaces.WorkspaceState], admin: bool
) -> ViewRestrictionWorkspaceOut:
    """볼 수 있는 부서 하나 — 구성원 수는 시스템 관리자에게만(규칙을 고칠 사람이다)."""
    found = states.get(one)
    if found is None:
        return ViewRestrictionWorkspaceOut(
            slug=None, name=GONE_WORKSPACE, is_active=None, member_count=0 if admin else None
        )
    return ViewRestrictionWorkspaceOut(
        slug=found.slug,
        name=found.name,
        is_active=found.is_active,
        member_count=found.members if admin else None,
    )


def _resync(db: Session, user: User, row: ViewRestriction) -> None:
    """규칙이 바뀌면 뜻으로 찾기의 재료가 바뀌므로 「전부」 한 차례를 넣는다. 칸 규칙은 그 칸이
    재료에 들고 나고(그 타입이 대상일 때), 타입 · 값 규칙은 그 객체의 이름이 그것을 가리키는
    다른 객체의 글에서 들고 난다(ADR 0113 — 대상이 하나라도 있으면)."""
    targets = semantic.target_ids(db)
    if row.kind == "field" and row.type_id in targets:
        semantic.enqueue(db, full=True, reason="열람 제한(칸)", user=user)
    elif row.kind != "field" and targets:
        semantic.enqueue(db, full=True, reason="열람 제한(참조 이름)", user=user)


@router.get("", response_model=ViewRestrictionsOut)
def view_restrictions(
    type_slug: str | None = Query(None, max_length=64, description="이 타입의 규칙만"),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> ViewRestrictionsOut:
    query = select(ViewRestriction).order_by(ViewRestriction.created_at)
    if type_slug:
        query = query.join(ObjectType, ObjectType.id == ViewRestriction.type_id).where(
            ObjectType.slug == type_slug
        )
    items = _outs(db, user, list(db.scalars(query)))
    return ViewRestrictionsOut(
        items=items, total=len(items), workspace_choices=_choices(db, user)
    )


def _choices(db: Session, user: User) -> list[ViewRestrictionWorkspaceOut] | None:
    """규칙 창이 고를 부서마다 지금 — 규칙의 부서와 같은 셈(`workspace_states`). 규칙을 고칠
    사람(시스템 관리자)에게만 — 다른 사람에게는 구성원 수를 주지 않는다(`_workspace_out`)."""
    if not user.is_system_admin:
        return None
    states = restriction_workspaces.workspace_states(db)
    return [
        _workspace_out(one, states, True)
        for one in sorted(states, key=lambda one: (states[one].name, states[one].slug))
    ]


@router.post("", response_model=ViewRestrictionOut, status_code=201)
def view_restriction_create(
    payload: ViewRestrictionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_system_admin),
) -> ViewRestrictionOut:
    row = restrictions.create(
        db,
        user,
        restrictions.RuleIn(
            type_slug=payload.type_slug,
            kind=payload.kind,
            key=payload.key,
            values=payload.values,
            workspaces=payload.workspaces,
            note=payload.note,
        ),
    )
    _resync(db, user, row)
    db.commit()
    db.refresh(row)
    viewlimits.forget(user)
    return _outs(db, user, [row])[0]


@router.patch("/{rule_id}", response_model=ViewRestrictionOut)
def view_restriction_update(
    rule_id: uuid.UUID,
    payload: ViewRestrictionPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_system_admin),
) -> ViewRestrictionOut:
    row = restrictions.update(
        db,
        user,
        restrictions.find(db, rule_id),
        values=payload.values,
        workspaces=payload.workspaces,
        note=payload.note,
    )
    # 값 규칙의 값이 바뀌면 가려지는 객체가 바뀐다 — 그 이름이 뜻의 글에서 들고 난다.
    if row.kind == "row" and payload.values is not None:
        _resync(db, user, row)
    db.commit()
    db.refresh(row)
    return _outs(db, user, [row])[0]


@router.delete("/{rule_id}", status_code=204)
def view_restriction_delete(
    rule_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_system_admin),
) -> Response:
    row = restrictions.find(db, rule_id)
    _resync(db, user, row)
    restrictions.delete(db, user, row)
    db.commit()
    return Response(status_code=204)
