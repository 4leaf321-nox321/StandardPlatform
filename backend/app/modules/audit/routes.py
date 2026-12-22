"""변경 이력 라우터.

**만들기·고치기·지우기가 없다.** 고칠 수 있으면 감사가 아니다 — 쓰는 길은
shared/audit.record 하나뿐이고 그것은 도메인 코드가 부른다.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.audit import entries, labels
from app.modules.audit.models import AccessLog, AuditEntry
from app.modules.audit.schemas import (
    AccessLogOut,
    AuditActionGroupOut,
    AuditActionOut,
    AuditEntryOut,
)
from app.shared import extensions
from app.shared.auth import current_user, require_system_admin
from app.shared.errors import Forbidden, code
from app.shared.pagination import MAX_LIMIT, Page, clamp_limit
from app.shared.permissions import editable_owner_clause, is_any_manager

router = APIRouter(prefix="/audit", tags=["audit"])


def _out(row: AuditEntry, view: extensions.AuditView | None) -> AuditEntryOut:
    """기록 한 줄 — 보는 사람에게 가릴 것이 있으면 그 모양으로(기록 자체는 그대로다)."""
    out = AuditEntryOut.model_validate(row)
    out.action_label = labels.label_of(row.action)
    if view is None:
        return out
    return out.model_copy(
        update={
            "target_label": view.target_label,
            "changes": view.changes,
            "reason": view.reason,
            "hidden_properties": list(view.hidden_properties),
        }
    )


def _require_manager(db: Session, user: User) -> None:
    if not is_any_manager(db, user):
        raise Forbidden(code("AUDIT", 1), "부서 관리자만 볼 수 있습니다.")


@router.get("/actions", response_model=list[AuditActionGroupOut])
def list_actions(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[AuditActionGroupOut]:
    """변경 이력에 **있는** 일의 종류와 이름 — 거르는 자리가 이것으로 고르게 한다(ADR 0125).

    그 사람이 볼 수 있는 기록에 있는 것만 싣는다(범위는 `/entries` 와 같다). 이름을 모르는 일은
    코드 그대로 「그 밖」 에 선다."""
    _require_manager(db, user)
    present = entries.present_actions(db, entries.managed_ids(db, user))
    return [
        AuditActionGroupOut(
            key=group.key,
            label=group.label,
            actions=[
                AuditActionOut(action=action, label=label)
                for action, label in group.actions.items()
            ],
        )
        for group in labels.arranged(present)
    ]


@router.get("/entries", response_model=Page[AuditEntryOut])
def list_entries(
    action: str | None = Query(
        default=None, max_length=60, description="일 하나 — 이름은 `/audit/actions`"
    ),
    group: str | None = Query(
        default=None,
        max_length=40,
        description="일 묶음 하나 — `ontology`(정의) · `account` …",
    ),
    actor: str | None = Query(
        default=None,
        max_length=100,
        description="누가 — 이름의 일부. 「시스템」 이라고만 적으면 사람 없이(워커가) 한 일만",
    ),
    since: date | None = Query(default=None, description="이 날짜부터(YYYY-MM-DD)"),
    until: date | None = Query(default=None, description="이 날짜까지 — 그날 끝까지 든다"),
    target_table: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Page[AuditEntryOut]:
    """무엇이 바뀌었는가.

    부서 관리자도 본다 — 자기 부서의 자료가 왜 사라졌는지 물을 사람은 시스템
    관리자가 아니라 그 부서다. 그래서 **부서 관리자는 자기가 관리자인 부서의 기록만**
    본다(`workspace_id`). 예전에는 어느 부서든 관리자이기만 하면 모든 부서의 기록 —
    남의 부서 객체 이름 · 바뀐 값 · 계정 일까지 — 이 다 보였다(2026-10-08). 부서가 없는
    기록(전역 자료 · 계정 · 정의)은 시스템 관리자의 일이라 시스템 관리자만 본다.

    **자기 부서의 기록이라도 그 사람이 못 보는 것은 뺀다**(열람 제한, ADR 0112) — 객체
    수정 기록은 속성 전체의 전 · 후를 담아, 칸 규칙으로 가린 단가가 재질 하나 고친 기록에서
    그대로 보였고, 관계 기록은 못 보는 끝의 이름을 박아 두었다(2026-12-19 점검). 무엇을
    가릴지는 기록을 남긴 도메인이 답한다(`extensions.audit_views` — 객체 이력과 같은 판정).

    거르기(일 · 묶음 · 누가 · 기간)는 함께 준 것을 **모두** 만족하는 기록만 낸다. 대상의
    이름으로는 거르지 않는다 — 가린 이름이 있는지를 건수로 알 수 있게 된다(`entries.py`).
    """
    _require_manager(db, user)

    # 「관리자인 부서」 의 판정은 고칠 수 있는 것과 같은 자리(`editable_owner_clause`) —
    # 부서가 없는 기록은 거기서 시스템 관리자만 남는다.
    stmt = select(AuditEntry).where(editable_owner_clause(user, AuditEntry.workspace_id))
    if action:
        stmt = stmt.where(AuditEntry.action == action)
    if group:
        stmt = stmt.where(entries.group_clause(db, group))
    if actor:
        stmt = stmt.where(entries.actor_clause(actor))
    stmt = stmt.where(entries.period_clause(since, until))
    if target_table:
        stmt = stmt.where(AuditEntry.target_table == target_table)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    # **한 트랜잭션의 기록은 시각이 모두 같다**(일괄 입력 · 병합) — 시각만으로 줄 세우면 쪽을
    # 넘길 때 같은 줄이 두 번 나오거나 빠진다. 넣은 차례로 마저 가른다.
    newest = (AuditEntry.created_at.desc(), AuditEntry.seq.desc())
    rows = list(db.scalars(stmt.order_by(*newest).limit(limit).offset(offset)))
    views = extensions.audit_views(db, user, rows)
    return Page(
        items=[_out(row, views.get(row.id)) for row in rows],
        total=total,
        limit=clamp_limit(limit),
        offset=offset,
    )


@router.get("/access", response_model=Page[AccessLogOut])
def list_access(
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> Page[AccessLogOut]:
    """누가 언제 무엇을 호출했는가 — **사용자 지원용**이다.

    감사와 목적이 달라서 화면도 권한도 다르다. 이쪽은 시스템 관리자만 본다:
    남의 활동 이력이라 부서 관리자에게까지 열 이유가 없다.
    """
    stmt = select(AccessLog, User).outerjoin(User, User.id == AccessLog.user_id)
    total = db.scalar(select(func.count()).select_from(AccessLog)) or 0
    rows = db.execute(
        stmt.order_by(AccessLog.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return Page(
        items=[
            AccessLogOut(
                id=log.id,
                user_label=actor.display_name if actor else None,
                action=log.action,
                path=log.path,
                method=log.method,
                status_code=log.status_code,
                request_id=log.request_id,
                client_ip=log.client_ip,
                created_at=log.created_at,
            )
            for log, actor in rows
        ],
        total=total,
        limit=clamp_limit(limit),
        offset=offset,
    )
