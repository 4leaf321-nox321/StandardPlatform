"""데이터 규칙의 경로(ADR 0120) — `/api/data-rules`.

읽기는 로그인한 누구나(그 사람의 눈으로 센다). 만들기 · 수정 · 삭제는 그 범위의 관리자(전사는
시스템 관리자, 부서는 그 부서 관리자).

**토큰(AI · 스크립트)의 저장은 미리 본 그 내용에만 묶인다** — `confirm` 이 없으면 저장하지 않고
미리 보기를 돌려준다(`saved: false`). 대화에서 사람이 그 미리 보기를 보고 「좋다」 고 한 뒤에
AI 가 같은 내용과 `confirm` 으로 다시 부른다. 화면(로그인)은 사람이 그 자리에서 목록을 보고
누르므로 표시가 필요 없다. 수정 · 삭제는 토큰이면 시스템 관리자만(AUTH-0109, `main.py`).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.modules.rules import check, services
from app.modules.rules.models import DataRule, DataRuleRun
from app.modules.rules.schemas import (
    DataRuleCheckOut,
    DataRuleDetailOut,
    DataRuleIn,
    DataRuleListOut,
    DataRuleOut,
    DataRulePatch,
    DataRulePreviewOut,
    DataRuleSavedOut,
    ObjectRuleViolationOut,
)
from app.shared import querycap
from app.shared.auth import current_user
from app.shared.errors import NotFound, code
from app.shared.permissions import is_any_manager, sees_everything, visible_owner_clause

router = APIRouter(prefix="/data-rules", tags=["data-rules"])


def _by_token(request: Request) -> bool:
    return getattr(request.state, "token_scopes", None) is not None


def _out(db: Session, user: User, row: DataRule) -> DataRuleOut:
    return services.outs(db, user, [row])[0]


@router.get("", response_model=DataRuleListOut)
def list_rules(
    type_slug: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRuleListOut:
    """규칙 목록 — 위반 수 · 지난 확인의 수는 보는 사람의 눈으로(그 사람이 못 보는 칸을 쓰는
    규칙은 빠진다)."""
    querycap.cap(db)
    stmt = select(DataRule).where(services.listable_clause(db, user))
    if type_slug:
        found = db.scalar(select(ObjectType.id).where(ObjectType.slug == type_slug))
        if found is None:
            raise NotFound(code("RULES", 1), f"타입이 없습니다: {type_slug}")
        stmt = stmt.where(DataRule.type_id == found)
    rows = services.shown(db, user, list(db.scalars(stmt.order_by(DataRule.name))))
    return DataRuleListOut(
        rules=services.outs(db, user, rows), can_create=is_any_manager(db, user)
    )


@router.post("/preview", response_model=DataRulePreviewOut)
def preview_rule(
    payload: DataRuleIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRulePreviewOut:
    """저장하기 전에 — 무엇을 저장하나 · 지금 몇 건이 걸리나(그 사람의 눈) · 저장 표시."""
    querycap.cap(db)
    return services.preview(db, user, services.draft(db, user, payload))


@router.post("", response_model=DataRuleSavedOut)
def create_rule(
    payload: DataRuleIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRuleSavedOut:
    """저장한다. 토큰이 `confirm` 없이 보내면 저장하지 않고 미리 보기를 돌려준다."""
    querycap.cap(db)
    found = services.draft(db, user, payload)
    token = _by_token(request)
    if token and not payload.confirm:
        return DataRuleSavedOut(
            saved=False,
            preview=services.preview(db, user, found),
            note=(
                "저장하지 않았습니다 — 이 미리 보기를 사람에게 보이고 「좋다」 고 한 뒤에 "
                "같은 내용과 confirm 을 함께 다시 보내세요."
            ),
        )
    if token:
        assert payload.confirm is not None
        services.check_confirm(user, found, payload.confirm)
    row = services.create(db, user, found, via="mcp" if token else "screen")
    check.enqueue_one(db, user, row, "saved")
    db.commit()
    services.forget_maintenance()
    return DataRuleSavedOut(saved=True, rule=_out(db, user, row))


@router.get("/objects/{object_id}", response_model=list[ObjectRuleViolationOut])
def object_violations(
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ObjectRuleViolationOut]:
    """이 객체가 위반 중인 규칙 — 객체를 볼 수 있어야 하고, **지금 값으로** 그 사람의 눈으로
    걸어 본다(합쳐 0.5초 — 시간 안에 못 본 규칙은 지난 확인이 적은 것, `checked_now=false`)."""
    querycap.cap(db)
    row = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if row is None:
        raise NotFound(code("RULES", 12), "그 객체가 없습니다.")
    return [
        ObjectRuleViolationOut(
            rule_id=rule.id,
            name=rule.name,
            basis=rule.basis,
            severity=rule.severity,
            first_seen_at=first_seen,
            checked_now=now,
        )
        for rule, first_seen, now in services.object_violations(db, user, row)
    ]


@router.get("/{rule_id}", response_model=DataRuleDetailOut)
def get_rule(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRuleDetailOut:
    querycap.cap(db)
    row = services.get(db, user, rule_id)
    rule_type = db.get(ObjectType, row.type_id)
    assert rule_type is not None
    base = _out(db, user, row)
    seen = None
    note = None
    if row.is_active and not sees_everything(user):
        seen = (
            services.recheck(db, user, row, rule_type, services.hit_ids(db, row.id)) or set()
        )
        note = (
            "볼 수 있는 객체로 다시 센 수입니다 — 볼 수 없는 객체와, 볼 수 없는 객체를 "
            "지나 선 위반은 나오지 않습니다. 밤 확인이 적어 둔 위반"
            f"({services.HITS_MAX:,}건까지) 가운데에서 세므로, 그보다 많은지는 「목록에서 "
            "보기」 가 셉니다."
        )
    runs = list(
        db.scalars(
            select(DataRuleRun)
            .where(DataRuleRun.rule_id == row.id)
            .order_by(DataRuleRun.started_at.desc())
            .limit(services.TREND)
        )
    )
    return DataRuleDetailOut(
        **base.model_dump(),
        objects=services.objects_of(db, user, row, rule_type, seen) if row.is_active else [],
        runs=services.history_out(user, runs, base.last_run),
        hidden_note=note,
        check_queued=row.is_active and check.is_queued(db, row.id),
    )


@router.patch("/{rule_id}", response_model=DataRuleOut)
def update_rule(
    rule_id: uuid.UUID,
    payload: DataRulePatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRuleOut:
    row = services.get(db, user, rule_id)
    if services.update_rule(db, user, row, payload):
        check.enqueue_one(db, user, row, "saved")
    db.commit()
    services.forget_maintenance()
    return _out(db, user, row)


@router.delete("/{rule_id}", status_code=204)
def delete_rule(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    row = services.get(db, user, rule_id)
    services.delete_rule(db, user, row)
    db.commit()
    services.forget_maintenance()
    return Response(status_code=204)


@router.post("/{rule_id}/check", status_code=202, response_model=DataRuleCheckOut)
def check_now(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DataRuleCheckOut:
    """「지금 확인」 — 그 규칙 하나만 작업으로. 고칠 수 있는 사람만. 같은 규칙의 확인이 이미
    대기 중이면 새로 추가하지 않는다(`already`) — 몇 번을 불러도 대기하는 확인은 하나다."""
    row = services.get(db, user, rule_id)
    services.require_edit(db, user, row, "확인")
    if not row.is_active:
        raise services.refuse(13, "꺼진 규칙입니다 — 먼저 활성화하세요.", status=409)
    added = check.enqueue_one(db, user, row, "manual")
    db.commit()
    return DataRuleCheckOut(already=not added)


@router.put("/{rule_id}/watch", status_code=204)
def watch(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    services.set_watch(db, user, services.get(db, user, rule_id), True)
    db.commit()
    return Response(status_code=204)


@router.delete("/{rule_id}/watch", status_code=204)
def unwatch(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    services.set_watch(db, user, services.get(db, user, rule_id), False)
    db.commit()
    return Response(status_code=204)
