"""상태 흐름의 경로(ADR 0121 1단계) — `/api/state-flows`.

정의(만들기 · 수정 · 삭제 · 미리 보기)는 시스템 관리자 — 타입 정의의 일부다. 읽기는
로그인한 누구나: 정의는 수정 폼 · 객체 화면이 쓰고, 기록 · 수는 그 사람이 볼 수 있는
객체로 센다. 그 사람이 볼 수 없는 속성(열람 제한)의 흐름은 그 사람에게 없다.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.flows import services
from app.modules.flows.judge import Flow
from app.modules.flows.models import MANUAL_PATHS, StateFlow, StateFlowChange
from app.modules.flows.schemas import (
    FlowChangeOut,
    FlowImpactOut,
    FlowNextOut,
    FlowQualityOut,
    FlowSampleOut,
    FlowStayOut,
    FlowStep,
    ObjectFlowOut,
    PathCountOut,
    StateFlowDeletePlanOut,
    StateFlowIn,
    StateFlowOut,
    StateFlowPatch,
    StateFlowPreviewOut,
    TokenCountOut,
)
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import audit, querycap
from app.shared.auth import current_user, require_system_admin
from app.shared.errors import NotFound, code
from app.shared.permissions import visible_owner_clause

router = APIRouter(prefix="/state-flows", tags=["state-flows"])


def _out(row: StateFlow | None, flow: Flow, object_type: ObjectType) -> StateFlowOut:
    return StateFlowOut(
        id=row.id if row is not None else None,
        type_slug=object_type.slug,
        type_label=object_type.label,
        property_key=flow.key,
        property_label=flow.label,
        options=list(flow.options),
        mode=flow.mode,
        mode_since=row.mode_since if row is not None else None,
        steps=[
            FlowStep.model_validate(
                {"from": one.source, "to": one.target, "action": one.action}
            )
            for one in flow.steps
        ],
        initial=list(flow.initial),
        created_at=row.created_at if row is not None else None,
        updated_at=row.updated_at if row is not None else None,
    )


def _row_out(db: Session, row: StateFlow) -> StateFlowOut:
    definition = services.definition_of(db, row)
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    return _out(row, services.flow_from(row, definition), object_type)


def _paths(counts: dict[str, int]) -> list[PathCountOut]:
    out: list[PathCountOut] = []
    for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        path = name.removesuffix("_token")
        token = name.endswith("_token")
        out.append(
            PathCountOut(
                path=path,
                label=services.PATH_LABELS.get(path, path) + (" · 토큰" if token else ""),
                by_token=token,
                count=count,
                blocked=path in MANUAL_PATHS,
            )
        )
    return out


def _impact_out(found: services.Impact) -> FlowImpactOut:
    return FlowImpactOut(
        days=found.days,
        total=found.total,
        off=found.off,
        blocked=found.blocked,
        paths=_paths(dict(found.paths)),
        tokens=[
            TokenCountOut(actor=actor, count=count)
            for actor, count in found.tokens.most_common()
        ],
        samples=[
            FlowSampleOut(
                object_id=one.object_id,
                label=one.label,
                before=one.before,
                after=one.after,
                kind=one.kind,
                kind_label=services.KIND_LABELS.get(one.kind, one.kind),
                path=one.path,
                path_label=services.PATH_LABELS.get(one.path, one.path),
                by_token=one.by_token,
                actor=one.actor,
                at=one.at,
            )
            for one in found.samples
        ],
        complete=found.complete,
        note=found.note,
    )


def _change_out(change: StateFlowChange, label: str) -> FlowChangeOut:
    return FlowChangeOut(
        id=change.id,
        object_id=change.object_id,
        object_label=label,
        before=change.from_value,
        after=change.to_value,
        on_flow=change.on_flow,
        kind=change.kind,
        kind_label=services.KIND_LABELS.get(change.kind, "") if change.kind else "",
        path=change.path,
        path_label=services.PATH_LABELS.get(change.path, change.path),
        by_token=change.by_token,
        actor=change.actor_label,
        override_reason=change.override_reason,
        at=change.at,
    )


def _readable_flow(db: Session, user: User, flow_id: uuid.UUID) -> tuple[StateFlow, Flow]:
    row = services.get(db, flow_id)
    flow = services.flow_from(row, services.definition_of(db, row))
    if not services.readable(user, flow):
        raise NotFound(code("FLOWS", 8), "상태 흐름이 없습니다.")
    return row, flow


@router.get("", response_model=list[StateFlowOut])
def list_flows(
    type_slug: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[StateFlowOut]:
    """흐름 목록 — `type_slug` 로 좁힌다. 수정 폼이 선택할 값을 줄이고, 정의 화면이 그린다."""
    stmt = select(StateFlow)
    if type_slug:
        stmt = stmt.where(StateFlow.type_id == services.type_of(db, type_slug).id)
    out: list[StateFlowOut] = []
    for row in db.scalars(stmt.order_by(StateFlow.created_at)):
        definition = services.definition_of(db, row)
        if definition.data_type != "enum" or definition.multi:
            continue
        flow = services.flow_from(row, definition)
        if not services.readable(user, flow):
            continue
        object_type = db.get(ObjectType, row.type_id)
        assert object_type is not None
        out.append(_out(row, flow, object_type))
    return out


@router.post("/preview", response_model=StateFlowPreviewOut)
def preview_flow(
    payload: StateFlowIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> StateFlowPreviewOut:
    """저장하기 전에 — 지난 90일의 감사 기록(수정만)에 이 흐름을 대어 본다: 흐름 밖 변경이
    길마다 몇 건이었고 그중 막기에서 거절됐을 것이 몇 건인지."""
    querycap.cap(db)
    found = services.draft(
        db,
        type_slug=payload.type_slug,
        property_key=payload.property_key,
        steps=[one.model_dump(by_alias=True) for one in payload.steps],
        initial=payload.initial,
        mode=payload.mode,
    )
    flow = found.flow()
    return StateFlowPreviewOut(
        flow=_out(None, flow, found.object_type),
        impact=_impact_out(services.impact_from_audit(db, flow)),
    )


@router.get("/quality", response_model=list[FlowQualityOut])
def quality(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[FlowQualityOut]:
    """데이터 품질의 「상태 흐름」 — 흐름마다 최근 30일의 변경 · 흐름 밖 변경 · 길별 수, 그
    사람이 볼 수 있는 객체로."""
    querycap.cap(db)
    rows = list(db.scalars(select(StateFlow).order_by(StateFlow.created_at)))
    pairs: list[tuple[StateFlow, Flow, ObjectType]] = []
    for row in rows:
        definition = db.get(PropertyDef, row.property_id)
        object_type = db.get(ObjectType, row.type_id)
        if definition is None or object_type is None:
            continue
        if definition.data_type != "enum" or definition.multi:
            continue
        flow = services.flow_from(row, definition)
        if services.readable(user, flow):
            pairs.append((row, flow, object_type))
    counts = services.recent_counts(db, user, [row.id for row, _, _ in pairs])
    return [
        FlowQualityOut(
            flow=_out(row, flow, object_type),
            changes=counts[row.id]["changes"],
            off=counts[row.id]["off"],
            overrides=counts[row.id]["overrides"],
            paths=_paths(dict(counts[row.id]["paths"])),
        )
        for row, flow, object_type in pairs
    ]


@router.get("/objects/{object_id}", response_model=list[ObjectFlowOut])
def object_flows(
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[ObjectFlowOut]:
    """객체 하나의 흐름 — 지금 값 · 언제부터 · 갈 수 있는 값 · 최근 변경. 객체를 볼 수 있어야
    한다."""
    row = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if row is None:
        raise NotFound(code("FLOWS", 9), "그 객체가 없습니다.")
    names = services.action_labels(db, row.type_id)
    return [
        ObjectFlowOut(
            flow_id=one.flow.id,
            property_key=one.flow.key,
            property_label=one.flow.label,
            mode=one.flow.mode,
            current=one.current,
            since=one.since,
            nexts=[
                FlowNextOut(
                    value=step.target,
                    action=step.action,
                    action_label=names.get(step.action) if step.action else None,
                )
                for step in one.nexts
            ],
            recent=[_change_out(change, row.label) for change in one.recent],
            can_override=one.can_override,
        )
        for one in services.object_flows(db, user, row)
    ]


@router.post("", response_model=StateFlowOut, status_code=201)
def create_flow(
    payload: StateFlowIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> StateFlowOut:
    """흐름을 정한다 — 새 흐름은 경고만으로 두기를 권한다(쌓인 기록을 보고 막기로)."""
    found = services.draft(
        db,
        type_slug=payload.type_slug,
        property_key=payload.property_key,
        steps=[one.model_dump(by_alias=True) for one in payload.steps],
        initial=payload.initial,
        mode=payload.mode,
    )
    row = services.create(db, user, found)
    audit.record(
        db,
        action="ontology.flow.create",
        actor=user,
        target_table="state_flows",
        target_id=row.id,
        target_label=f"{found.object_type.slug}.{found.definition.key}",
        changes={"mode": row.mode, "steps": row.steps, "initial": row.initial},
    )
    db.commit()
    return _row_out(db, row)


@router.get("/{flow_id}", response_model=StateFlowOut)
def get_flow(
    flow_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StateFlowOut:
    row, flow = _readable_flow(db, user, flow_id)
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    return _out(row, flow, object_type)


@router.patch("/{flow_id}", response_model=StateFlowOut)
def update_flow(
    flow_id: uuid.UUID,
    payload: StateFlowPatch,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> StateFlowOut:
    """걸음 · 처음 값 · 방식을 바꾼다 — 보낸 것만. 방식이 바뀌면 그때부터 다시 센다."""
    row = services.get(db, flow_id)
    definition = services.definition_of(db, row)
    before = {"mode": row.mode, "steps": row.steps, "initial": row.initial}
    if payload.steps is not None:
        row.steps = services.clean_steps(
            definition,
            [one.model_dump(by_alias=True) for one in payload.steps],
            actions=services.action_keys(db, row.type_id),
        )
    if payload.initial is not None:
        row.initial = services.clean_initial(definition, payload.initial)
    if payload.mode is not None and payload.mode != row.mode:
        row.mode = payload.mode
        row.mode_since = services.now()
    after = {"mode": row.mode, "steps": row.steps, "initial": row.initial}
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    audit.record(
        db,
        action="ontology.flow.update",
        actor=user,
        target_table="state_flows",
        target_id=row.id,
        target_label=f"{object_type.slug}.{definition.key}",
        changes=audit.diff(before, after),
    )
    db.commit()
    return _row_out(db, row)


@router.delete("/{flow_id}", status_code=204)
def delete_flow(
    flow_id: uuid.UUID,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> Response:
    """흐름을 지운다 — 그 기록(흐름 밖 변경 · 머문 날의 근거)도 함께. 값은 그대로다."""
    row = services.get(db, flow_id)
    definition = services.definition_of(db, row)
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    changes = services.change_count(db, row.id)
    audit.record(
        db,
        action="ontology.flow.delete",
        actor=user,
        target_table="state_flows",
        target_id=row.id,
        target_label=f"{object_type.slug}.{definition.key}",
        changes={
            "mode": row.mode,
            "steps": row.steps,
            "initial": row.initial,
            "records": changes,
        },
    )
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get("/{flow_id}/delete-plan", response_model=StateFlowDeletePlanOut)
def flow_delete_plan(
    flow_id: uuid.UUID,
    _: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> StateFlowDeletePlanOut:
    """**삭제하기 전에** — 함께 삭제되는 기록(흐름 밖 변경 · 머문 날의 근거)의 수. 아무것도 안
    바꾼다. 전에는 그 수를 감사 기록에만 적어, 확인 창이 몇 건이 사라지는지 말하지 못했다
    (2026-12-19 점검 H8)."""
    querycap.cap(db)
    row = services.get(db, flow_id)
    changes, off = services.record_counts(db, row.id)
    return StateFlowDeletePlanOut(changes=changes, off=off)


@router.get("/{flow_id}/impact", response_model=FlowImpactOut)
def flow_impact(
    flow_id: uuid.UUID,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> FlowImpactOut:
    """지금 방식이 된 뒤의 흐름 밖 변경 — 막기로 바꾸기 전에: 막기에서 거절됐을 것(사람 · AI
    의 수정)과 그 토큰의 주인."""
    querycap.cap(db)
    row = services.get(db, flow_id)
    return _impact_out(services.impact_since(db, user, row))


@router.get("/{flow_id}/changes", response_model=list[FlowChangeOut])
def flow_changes(
    flow_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[FlowChangeOut]:
    """흐름 밖 변경 — 최근 것부터 200건, 그 사람이 볼 수 있는 객체만."""
    querycap.cap(db)
    _readable_flow(db, user, flow_id)
    found = services.off_changes(db, user, flow_id)
    return [_change_out(change, label) for change, label in found]


@router.get("/{flow_id}/stays", response_model=list[FlowStayOut])
def flow_stays(
    flow_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[FlowStayOut]:
    """값마다 머문 날(중앙값)과 지금 머무는 수 — 흐름을 정한 뒤의 기록으로."""
    querycap.cap(db)
    row, flow = _readable_flow(db, user, flow_id)
    return [
        FlowStayOut(
            value=one.value,
            finished=one.finished,
            median_days=one.median_days,
            staying=one.staying,
        )
        for one in services.stays(db, user, row, flow)
    ]
