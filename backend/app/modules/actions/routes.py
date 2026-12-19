"""행동(ADR 0121 2단계).

정의(시스템 관리자) — `/api/object-actions`:

- `GET ?type_slug=` · `POST` · `PATCH /{id}` · `DELETE /{id}` · `GET /{id}/runs`

객체에서(그 객체를 볼 수 있는 사람) — `/api/object-actions/objects/{object_id}`:

- `GET` — 이 사람에게 보이는 행동과, 못 하면 그 까닭
- `POST /{key}/preview` — 실제로 해 보고 전부 되돌린다(아무것도 안 남는다)
- `POST /{key}/run` — 실행(한 트랜잭션). 토큰은 미리 보기의 실행 표시(`confirm`)가 있어야 한다
- `GET /runs` — 실행 기록
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.actions import services
from app.modules.actions.models import ObjectAction
from app.modules.actions.schemas import (
    ActionChangeOut,
    ActionEffect,
    ActionInput,
    ActionLinkOut,
    ActionRunIn,
    ActionRunOut,
    ActionRunRecordOut,
    AvailableActionOut,
    CheckRuleOut,
    ObjectActionIn,
    ObjectActionOut,
    ObjectActionPatch,
)
from app.modules.flows import services as flow_services
from app.modules.objects import keylock
from app.modules.objects.models import ObjectInstance
from app.modules.objects.schemas import (
    ConditionOut,
    ObjectFlowWarningOut,
    ObjectRuleWarningOut,
)
from app.modules.objects.services import properties_of
from app.modules.ontology.models import ObjectType
from app.modules.rules import services as rule_services
from app.modules.rules.models import DataRule
from app.shared import audit
from app.shared.auth import current_user, require_system_admin
from app.shared.errors import AppError, NotFound, code
from app.shared.permissions import visible_owner_clause

router = APIRouter(prefix="/object-actions", tags=["actions"])


# ── 정의 ────────────────────────────────────────────────────────────────────────────────


def _definition(db: Session, action_id: uuid.UUID) -> ObjectAction:
    row = db.get(ObjectAction, action_id)
    if row is None:
        raise NotFound(code("ACTIONS", 5), "그 행동이 없습니다.")
    return row


def _out(db: Session, row: ObjectAction, object_type: ObjectType) -> ObjectActionOut:
    defs = properties_of(db, object_type.id)
    counted = services.run_counts(db, [row.id]).get(row.id)
    rules = {
        str(one.id): one.name
        for one in db.scalars(
            select(DataRule).where(
                DataRule.id.in_([uuid.UUID(one) for one in row.check_rule_ids or []])
            )
        )
    }
    return ObjectActionOut(
        id=row.id,
        type_slug=object_type.slug,
        type_label=object_type.label,
        key=row.key,
        label=row.label,
        description=row.description,
        run_by=row.run_by,
        conditions=[ConditionOut(**one) for one in row.conditions or []],
        conditions_text=services.conditions_text(db, object_type, row.conditions or []),
        inputs=[ActionInput(**one) for one in row.inputs or []],
        effects=[ActionEffect(**one) for one in row.effects or []],
        effects_text=services.effects_text(db, row, defs),
        check_rules=[
            CheckRuleOut(id=uuid.UUID(one), name=rules.get(one, "(삭제된 규칙)"))
            for one in row.check_rule_ids or []
        ],
        is_active=row.is_active,
        sort=row.sort,
        broken=services.broken(db, row, object_type),
        runs=counted[0] if counted else 0,
        last_run_at=counted[1] if counted else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _state(row: ObjectAction) -> dict[str, Any]:
    return {
        "label": row.label,
        "run_by": row.run_by,
        "conditions": row.conditions,
        "inputs": row.inputs,
        "effects": row.effects,
        "check_rule_ids": row.check_rule_ids,
        "is_active": row.is_active,
    }


@router.get("", response_model=list[ObjectActionOut])
def list_actions(
    type_slug: str = Query(min_length=1, max_length=64),
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> list[ObjectActionOut]:
    """그 타입의 행동 전부(꺼진 것 포함) — 정의 › 타입 › 속성 창이 읽는다."""
    object_type = services._type(db, type_slug)
    return [_out(db, one, object_type) for one in services.of_type(db, object_type.id)]


@router.post("", response_model=ObjectActionOut, status_code=201)
def create_action(
    payload: ObjectActionIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> ObjectActionOut:
    """행동을 정한다 — 칸 · 관계 · 입력 · 규칙을 지금 정의에 비춰 본 뒤 저장한다."""
    row = services.create(db, user, payload)
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    audit.record(
        db,
        action="ontology.action.create",
        actor=user,
        target_table="object_actions",
        target_id=row.id,
        target_label=f"{object_type.slug}.{row.key}",
        changes=_state(row),
    )
    db.commit()
    db.refresh(row)
    return _out(db, row, object_type)


@router.patch("/{action_id}", response_model=ObjectActionOut)
def update_action(
    action_id: uuid.UUID,
    payload: ObjectActionPatch,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> ObjectActionOut:
    row = _definition(db, action_id)
    before = _state(row)
    services.update(db, row, payload)
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    audit.record(
        db,
        action="ontology.action.update",
        actor=user,
        target_table="object_actions",
        target_id=row.id,
        target_label=f"{object_type.slug}.{row.key}",
        changes=audit.diff(before, _state(row)),
    )
    db.commit()
    db.refresh(row)
    return _out(db, row, object_type)


@router.delete("/{action_id}", status_code=204)
def delete_action(
    action_id: uuid.UUID,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> None:
    """지운다 — 실행 기록은 남는다(행동의 이름과 함께). 흐름에서 이 행동으로만 가던 걸음은 보통
    걸음이 된다."""
    row = _definition(db, action_id)
    object_type = db.get(ObjectType, row.type_id)
    label = f"{object_type.slug if object_type else '?'}.{row.key}"
    state = _state(row)
    changed = services.remove(db, row)
    audit.record(
        db,
        action="ontology.action.delete",
        actor=user,
        target_table="object_actions",
        target_id=action_id,
        target_label=label,
        changes={**state, "flows_released": changed},
    )
    db.commit()


@router.get("/{action_id}/runs", response_model=list[ActionRunRecordOut])
def action_runs(
    action_id: uuid.UUID,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> list[ActionRunRecordOut]:
    """그 행동의 실행 기록(최근 100) — 시스템 관리자."""
    row = _definition(db, action_id)
    runs = services.runs_of_action(db, row.id)
    labels = _labels(db, [one.object_id for one in runs])
    ends = services.run_ends(db, user, runs)
    return [_record_out(user, one, row, labels, ends) for one in runs]


# ── 객체에서 ────────────────────────────────────────────────────────────────────────────


def _object(
    db: Session,
    user: User,
    object_id: uuid.UUID,
    *,
    lock: bool = False,
    type_id: uuid.UUID | None = None,
) -> tuple[ObjectInstance, ObjectType]:
    """볼 수 있는 객체 하나 — 없는 것과 안 보이는 것을 같은 말로. `lock` 이면 줄을
    잠근다(수정과 같다 — 함께 온 저장이 서로의 칸을 지우지 않게). `type_id` 를 주면 그 타입의
    객체만(값을 잠근 뒤 그 사이 다른 타입으로 옮겨졌으면 잠근 값이 맞지 않는다 — 없는 것과
    같다)."""
    stmt = select(ObjectInstance).where(
        ObjectInstance.id == object_id,
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )
    if type_id is not None:
        stmt = stmt.where(ObjectInstance.type_id == type_id)
    if lock:
        stmt = stmt.with_for_update(of=ObjectInstance).execution_options(
            populate_existing=True
        )
    row = db.scalar(stmt)
    object_type = db.get(ObjectType, row.type_id) if row is not None else None
    if row is None or object_type is None or object_type.kind_class == "system":
        raise NotFound(code("ACTIONS", 5), "객체를 찾을 수 없습니다.")
    return row, object_type


def _action(db: Session, object_type: ObjectType, key: str) -> ObjectAction:
    row = db.scalar(
        select(ObjectAction).where(
            ObjectAction.type_id == object_type.id, ObjectAction.key == key
        )
    )
    if row is None:
        raise NotFound(
            code("ACTIONS", 5), f"{object_type.label}에 행동 「{key}」 이 없습니다."
        )
    return row


def _hold_values(
    db: Session, user: User, object_id: uuid.UUID, key: str, payload: ActionRunIn
) -> uuid.UUID | None:
    """값 지정이 유일 칸에 쓰려는 값을 잠근다 — 줄을 잠그기 **전에**(`keylock` 의 차례, ADR
    0105). 잠근 타입의 id — 안 잠갔으면 None.

    안 잠그던 때는 같은 값의 만들기 · 수정(값을 잠근다)과 서로 기다리지 않아 둘 다 「없다」 를
    보고 같은 값의 객체가 둘 생겼다(2026-12-19 점검). 틀린 것은 여기서 거절하지 않는다 — 뒤의
    잠근 읽기 · 검사가 지금까지와 같은 차례 · 같은 말로 거절한다. 범위가 부서인 타입만 그
    객체의 부서를 읽는다 — 타입을 함께 쓰기로 잡은 **뒤에**(객체 수정의 `_hold_patch_values` 와
    같다: 먼저 읽으면 그사이 일괄 부서 옮기기가 객체를 옮겨 옛 부서의 값을 잠근다)."""
    try:
        row, object_type = _object(db, user, object_id)
        action = _action(db, object_type, key)
    except AppError:
        return None
    defs = properties_of(db, object_type.id)
    values = services.unique_values(db, user, action, defs, payload.inputs)
    if not values:
        return None
    owner: uuid.UUID | None = None
    if object_type.key_scope == "workspace":
        keylock.hold_type_shared(db, object_type)
        owner = db.scalar(
            select(ObjectInstance.owner_workspace_id).where(ObjectInstance.id == row.id)
        )
    keylock.hold_values(db, object_type, owner_workspace_id=owner, defs=defs, values=values)
    return object_type.id


def _labels(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = db.execute(
        select(ObjectInstance.id, ObjectInstance.label).where(ObjectInstance.id.in_(set(ids)))
    )
    return {object_id: label for object_id, label in rows}


def _record_out(
    user: User,
    one: Any,
    action: ObjectAction | None,
    labels: dict[uuid.UUID, str],
    ends: services.Ends,
) -> ActionRunRecordOut:
    inputs, result = services.masked_run(
        user, action, one.type_id, one.inputs or {}, one.result or {}, ends
    )
    return ActionRunRecordOut(
        id=one.id,
        action_key=one.action_key,
        action_label=one.action_label,
        object_id=one.object_id,
        object_label=labels.get(one.object_id, ""),
        actor=one.actor_label,
        via=one.via,
        inputs=inputs,
        result=result,
        at=one.at,
    )


@router.get("/objects/{object_id}", response_model=list[AvailableActionOut])
def object_actions(
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[AvailableActionOut]:
    """이 객체에서 이 사람에게 보이는 행동 — 켜진 것만. 못 하면 그 까닭(권한 · 정의 · 실행할 수
    있을 때)."""
    row, object_type = _object(db, user, object_id)
    defs = properties_of(db, object_type.id)
    return [
        AvailableActionOut(
            key=one.action.key,
            label=one.action.label,
            description=one.action.description,
            run_by=one.action.run_by,
            inputs=[ActionInput(**item) for item in one.action.inputs or []],
            conditions_text=services.conditions_text(
                db, object_type, one.action.conditions or []
            ),
            effects_text=services.effects_text(db, one.action, defs),
            can_run=not one.why,
            why=one.why,
        )
        for one in services.available(db, user, object_type, row)
    ]


def _run_out(
    db: Session,
    user: User,
    found: services.Outcome,
    object_type: ObjectType,
    *,
    ran: bool,
    confirm: str | None,
    rule_warnings: list[ObjectRuleWarningOut],
    rule_note: str,
    message: str,
) -> ActionRunOut:
    names = services.names_of(db, object_type.id)
    # 관계 상대는 실행한 사람의 눈으로 — 입력 없는 해제는 그 사람이 못 보는 상대의 선도
    # 해제한다.
    ends = services.ends_of(
        db, user, [one.other_id for one in [*found.linked, *found.unlinked]]
    )
    return ActionRunOut(
        ran=ran,
        run_id=found.run_id if ran else None,
        action_key=found.action.key,
        action_label=found.action.label,
        object_id=found.row.id,
        object_label=found.row.label,
        type_slug=object_type.slug,
        changes=[
            ActionChangeOut(
                field=one.field, label=one.label, before=one.before, after=one.after
            )
            for one in found.changes
        ],
        linked=[ActionLinkOut(**ends.line(one.__dict__)) for one in found.linked],
        unlinked=[ActionLinkOut(**ends.line(one.__dict__)) for one in found.unlinked],
        notified=found.notified,
        notes=found.notes,
        flow_warnings=[
            ObjectFlowWarningOut(**one)
            for one in flow_services.warnings(found.flowed, actions=names)
        ],
        rule_warnings=rule_warnings,
        rule_warnings_note=rule_note,
        confirm=confirm,
        message=message,
    )


def _warnings_now(
    db: Session, user: User, object_type: ObjectType, row: ObjectInstance
) -> tuple[list[ObjectRuleWarningOut], str]:
    """미리 보기의 저장 때 경고 — 아직 커밋하지 않은 값으로 본다. 실패해도 미리 보기의 답을
    오류로 만들지 않는다(밤 확인이 센다)."""
    try:
        checked = rule_services.object_check(db, user, row)
    except Exception:
        return [], "데이터 규칙을 확인하지 못했습니다 — 오늘 밤 확인이 셉니다."
    return (
        [
            ObjectRuleWarningOut(
                rule_id=one.id,
                name=one.name,
                basis=one.basis,
                severity=one.severity,
                summary=rule_services.summary(db, object_type, one.conditions),
            )
            for one in checked.violated
        ],
        "",
    )


def _preview(
    db: Session,
    user: User,
    row: ObjectInstance,
    object_type: ObjectType,
    action: ObjectAction,
    inputs: dict[str, Any],
    *,
    message: str,
) -> ActionRunOut:
    """해 보고 전부 되돌린다 — 값 · 관계 · 알림 · 감사 · 웹훅 · 흐름 기록 어느 것도 안 남는다.
    실행 표시는 해 보기 **전의** 객체(바뀐 때 · 해제할 선)로 짓는다."""
    confirm = services.confirm_for(
        user, action, row, inputs, unlinks=services.unlink_targets(db, row, action, inputs)
    )
    try:
        found = services.execute(
            db,
            user,
            object_type,
            row,
            action,
            inputs,
            via="token" if services.by_token() else "screen",
        )
        warnings, note = _warnings_now(db, user, object_type, row)
        return _run_out(
            db,
            user,
            found,
            object_type,
            ran=False,
            confirm=confirm,
            rule_warnings=warnings,
            rule_note=note,
            message=message,
        )
    finally:
        db.rollback()


@router.post("/objects/{object_id}/{key}/preview", response_model=ActionRunOut)
def preview_action(
    object_id: uuid.UUID,
    key: str,
    payload: ActionRunIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ActionRunOut:
    """미리 보기 — 실행과 같은 코드를 지나고 전부 되돌린다. 답의 `confirm` 은 토큰이 이
    내용으로 실행할 때 그대로 보낸다(사람이 이 미리 보기를 확인한 뒤에만)."""
    row, object_type = _object(db, user, object_id)
    action = _action(db, object_type, key)
    services.require_runnable(db, user, object_type, row, action)
    inputs = services.clean_run_inputs(db, user, action, payload.inputs)
    return _preview(
        db,
        user,
        row,
        object_type,
        action,
        inputs,
        message="미리 보기입니다 — 아무것도 바뀌지 않았습니다.",
    )


@router.post("/objects/{object_id}/{key}/run", response_model=ActionRunOut)
def run_action(
    object_id: uuid.UUID,
    key: str,
    payload: ActionRunIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ActionRunOut:
    """실행 — 효과 전부가 한 트랜잭션이다. 토큰(AI · 스크립트)은 `confirm` 이 없으면 실행하지
    않고 미리 보기와 실행 표시를 돌려준다 — **사람이 대화에서 그 미리 보기를 확인한 뒤에만**
    그 표시를 넣어 다시 부른다."""
    # 유일 칸에 쓸 값을 **줄을 잠그기 전에** 잠근다(`keylock` 의 차례 — 자문 잠금 → 줄 잠금).
    held = _hold_values(db, user, object_id, key, payload)
    row, object_type = _object(db, user, object_id, lock=True, type_id=held)
    action = _action(db, object_type, key)
    services.require_runnable(db, user, object_type, row, action)
    inputs = services.clean_run_inputs(db, user, action, payload.inputs)
    token = services.by_token()
    if token and not payload.confirm:
        return _preview(
            db,
            user,
            row,
            object_type,
            action,
            inputs,
            message=(
                "실행하지 않았습니다 — 이 미리 보기를 사람에게 보이고, 사람이 「좋다 · "
                "실행해」 라고 한 뒤에만 같은 입력에 confirm 을 실어 다시 부르세요."
            ),
        )
    if token and payload.confirm:
        # 해제할 선은 줄을 잠근 뒤에 다시 모은다 — 이 객체에 닿는 선 추가는 FK 검사(FOR KEY
        # SHARE)가 이 줄 잠금(FOR UPDATE)을 기다리므로, 모은 뒤 실행이 끝날 때까지 늘지 않는다.
        services.check_confirm(
            user,
            action,
            row,
            inputs,
            payload.confirm,
            unlinks=services.unlink_targets(db, row, action, inputs),
        )
    found = services.execute(
        db, user, object_type, row, action, inputs, via="token" if token else "screen"
    )
    db.commit()
    db.refresh(row)
    warnings, note = rule_services.save_warnings(db, user, row)
    return _run_out(
        db,
        user,
        found,
        object_type,
        ran=True,
        confirm=None,
        rule_warnings=warnings,
        rule_note=note,
        message=f"「{action.label}」 을(를) 실행했습니다.",
    )


@router.get("/objects/{object_id}/runs", response_model=list[ActionRunRecordOut])
def object_runs(
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ActionRunRecordOut]:
    """이 객체의 실행 기록(최근 50) — 객체를 볼 수 있는 사람. 그 사람에게 가려진 칸에 들어간
    입력은 가리고, 그 사람이 못 보는 관계 상대는 「(볼 수 없는 객체)」 · 빈 id 다."""
    row, _ = _object(db, user, object_id)
    runs = services.runs_of_object(db, row.id)
    actions = {
        one.id: one
        for one in db.scalars(
            select(ObjectAction).where(
                ObjectAction.id.in_({one.action_id for one in runs if one.action_id})
            )
        )
    }
    labels = {row.id: row.label}
    ends = services.run_ends(db, user, runs)
    return [
        _record_out(
            user, one, actions.get(one.action_id) if one.action_id else None, labels, ends
        )
        for one in runs
    ]
