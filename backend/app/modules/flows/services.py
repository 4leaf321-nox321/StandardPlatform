"""상태 흐름 — 정의 · 사람의 수정 길의 확인 · 기록 · 지난 일 미리 보기 · 데이터 품질
(ADR 0121 1단계).

## 길 둘, 판정 하나

- **사람 · AI 의 수정**(화면 · API · MCP 의 만들기 · 수정, 일괄 수정) — `check` 가 판정하고
  막기에서 거절한다. 막기에서도 그 객체의 관리자가 **화면의 수정에서** 사유를 적으면
  넘는다(토큰은 못 넘는다 — 만들기 · 일괄 수정도 넘지 않는다).
- **그 밖의 길**(되돌리기 · 병합 · 파일 가져오기 · 묶음 · 데이터 소스 · 이관) — `Recorder`
  가 적기만 한다. 원천이 정본이라 막으면 동기화가 멈추고, 되돌리기를 막으면 잘못 넣은 것을
  되돌릴 길이 없다.

두 길 모두 `judge` 의 판정을 쓴다.

## 흐름이 없으면 아무 일도 없다

`flows_of` 가 빈 목록이면 확인 · 기록이 모두 그 자리에서 끝난다 — 흐름을 정하지 않은
설치의 쓰기는 질의 하나(그 타입의 흐름이 있나)만 는다.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    delete,
    extract,
    func,
    insert,
    select,
    text,
    union_all,
    update,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, aliased

from app.modules.accounts.models import User
from app.modules.actions.models import ObjectAction
from app.modules.flows import judge
from app.modules.flows.judge import Flow, Step, Verdict
from app.modules.flows.models import (
    MANUAL_PATHS,
    MODES,
    PATHS,
    REASON_MAX,
    StateFlow,
    StateFlowChange,
)
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import querycap, viewlimits
from app.shared.errors import AppError, NotFound, code
from app.shared.permissions import (
    membership_of,
    sees_everything,
    visible_owner_clause,
)
from app.shared.request_context import get_actor_token

#: 정하기 전 미리 보기가 대어 보는 지난 날수와 감사 기록 수의 상한.
IMPACT_DAYS = 90
IMPACT_ROWS = 200_000
#: 데이터 품질이 세는 최근 날수 · 펼쳐 보이는 줄 수.
RECENT_DAYS = 30
LIST_MAX = 200
#: 머문 날을 세는 지난 날수.
STAY_DAYS = 365
#: 센 머문 날을 기억하는 초 — 「지금 머무는 수」 는 그 타입의 살아 있는 객체 전부를 훑는다.
STAY_CACHE_SECONDS = 60.0
#: 객체 화면에 싣는 최근 변경.
OBJECT_RECENT = 10

PATH_LABELS = {
    "edit": "수정",
    "create": "생성",
    "bulk_edit": "일괄 수정",
    "action": "행동",
    "revert": "복원",
    "merge": "병합",
    "import": "파일 가져오기",
    "bundle": "묶음",
    "datasource": "데이터 소스",
    "migration": "데이터 이관",
    "job": "작업",
}
"""길의 화면 말 — 데이터 품질 · 미리 보기가 쓴다."""
KIND_LABELS = {
    "not_in_flow": "흐름에 없음",
    "not_initial": "처음 값 아님",
    "cleared": "비움",
    "action_only": "행동으로만",
}


def refuse(number: int, message: str, status: int = 422, **details: Any) -> AppError:
    return AppError(code("FLOWS", number), message, status=status, details=details or None)


def by_token() -> bool:
    return get_actor_token() is not None


def now() -> datetime:
    return datetime.now(UTC)


# ── 읽기 ────────────────────────────────────────────────────────────────────────────────


def flow_from(row: StateFlow, definition: PropertyDef) -> Flow:
    """흐름 한 줄을 판정의 모양으로 — 걸음 · 처음 값은 **지금 선택할 값으로 거른다**.

    선택할 값을 뺀 길이 흐름을 따라 고치지 않았으면(정의 가져오기 · 공통 속성 수정이 그랬다,
    2026-12-19 점검) 처음 값에 남은 옛 값 하나 때문에 막기에서 새 값으로 만들기 · 빈 값에서
    수정이 모두 거절됐고, 안내 말 · 「갈 수 있는 값」 은 선택할 수 없는 값을 가리켰다. 화면의
    속성 수정(`follow_options`)이 남겼을 흐름과 같게 읽는다 — 행은 흐름을 다시 저장할 때
    정리된다."""
    options = tuple(str(one) for one in definition.enum_options or [])
    known = set(options)
    return Flow(
        id=row.id,
        type_id=row.type_id,
        property_id=row.property_id,
        key=definition.key,
        label=definition.label,
        mode=row.mode,
        options=options,
        steps=tuple(
            judge.Step(
                source=str(one.get("from") or ""),
                target=str(one.get("to") or ""),
                action=str(one["action"]) if one.get("action") else None,
            )
            for one in row.steps or []
            if str(one.get("from") or "") in known and str(one.get("to") or "") in known
        ),
        initial=tuple(str(one) for one in row.initial or [] if str(one) in known),
    )


def flows_of(db: Session, type_id: uuid.UUID) -> list[Flow]:
    """그 타입의 흐름 — 속성이 아직 선택(값 하나)인 것만. 질의 하나."""
    found = db.execute(
        select(StateFlow, PropertyDef)
        .join(PropertyDef, PropertyDef.id == StateFlow.property_id)
        .where(StateFlow.type_id == type_id)
        .order_by(PropertyDef.sort_order, PropertyDef.key)
    ).all()
    return [
        flow_from(row, definition)
        for row, definition in found
        if definition.data_type == "enum" and not definition.multi
    ]


def flows_by_type(db: Session) -> dict[uuid.UUID, list[Flow]]:
    """모든 타입의 흐름 — 스키마 · 데이터 품질이 한 번에 읽는다."""
    out: dict[uuid.UUID, list[Flow]] = {}
    found = db.execute(
        select(StateFlow, PropertyDef)
        .join(PropertyDef, PropertyDef.id == StateFlow.property_id)
        .order_by(PropertyDef.sort_order, PropertyDef.key)
    ).all()
    for row, definition in found:
        if definition.data_type == "enum" and not definition.multi:
            out.setdefault(row.type_id, []).append(flow_from(row, definition))
    return out


def readable(user: User, flow: Flow) -> bool:
    """그 사람이 그 속성을 볼 수 있나(열람 제한 — 타입 · 칸)."""
    limits = viewlimits.limits_of(user)
    if limits.hides_type(flow.type_id):
        return False
    return flow.key not in limits.masked_keys(flow.type_id)


# ── 사람 · AI 의 수정 길 ───────────────────────────────────────────────────────────────


@dataclass
class Checked:
    """수정 하나의 판정 — 기록할 것과 답에 실을 경고."""

    flows: list[Flow] = field(default_factory=list)
    verdicts: list[Verdict] = field(default_factory=list)
    override: str | None = None
    """막기를 넘은 관리자 사유."""
    action_names: dict[str, str] = field(default_factory=dict)
    """행동 키 → 이름(2단계) — 말이 키 대신 이름을 쓴다. 행동 걸음이 있는 흐름일 때만
    읽는다."""

    @property
    def off(self) -> list[Verdict]:
        return [one for one in self.verdicts if not one.on_flow]


def can_override(db: Session, user: User, owner_workspace_id: uuid.UUID | None) -> bool:
    """막기를 사유로 넘을 수 있나 — 그 객체의 관리자(소유 부서 관리자 · 시스템 관리자),
    **화면(로그인)에서만**. 토큰은 사유로 넘지 못한다 — AI 가 흐름을 넘는 길이 없어야 흐름이
    뜻을 가진다."""
    if by_token():
        return False
    if user.is_system_admin:
        return True
    if owner_workspace_id is None:
        return False
    member = membership_of(db, workspace_id=owner_workspace_id, user_id=user.id)
    return member is not None and member.role == "manager"


def check(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    owner_workspace_id: uuid.UUID | None,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    creating: bool = False,
    override_reason: str | None = None,
    action: str | None = None,
    action_names: Mapping[str, str] | None = None,
    flows: list[Flow] | None = None,
) -> Checked:
    """사람 · AI 의 수정 하나를 흐름에 대어 본다 — 막기에 걸린 것이 있으면 거절(FLOWS-0001).

    관리자가 화면의 **수정**에서 사유를 주면 넘고(`override`), 기록에 그 사유가 남는다.
    만들기(`creating`) · 행동의 효과는 사유를 받지 않는다 — 만들기는 처음 값으로 만든 뒤
    수정하고(ADR 0121 §2), 행동은 그 행동에 묶인 걸음으로만 간다. `action` 은 행동의 효과로
    바꿀 때 그 행동의 키(2단계) — 그 행동에 묶인 걸음이 간다."""
    found = flows_of(db, object_type.id) if flows is None else flows
    if not found:
        return Checked()
    verdicts = judge.changes(found, before, after, creating=creating, action=action)
    if action_names is not None:
        names = dict(action_names)
    elif any(step.action for flow in found for step in flow.steps):
        names = action_labels(db, object_type.id)
    else:
        names = {}
    out = Checked(flows=found, verdicts=verdicts, action_names=names)
    blocking = [one for one in verdicts if not one.on_flow and one.flow.mode == "block"]
    if not blocking:
        return out
    reason = (override_reason or "").strip()[:REASON_MAX]
    # 넘는 자리는 수정 하나뿐이다 — 만들기에서 넘게 두면 사유 칸이 없는 만들기 창에
    # 「화면에서 사유를 적고」 라고 안내하고, 로그인 세션으로 API 를 직접 부르면 사유 한 줄로
    # 처음 값 규칙을 건너뛰었다(2026-12-19 점검 H6).
    allowed = not creating and action is None and can_override(db, user, owner_workspace_id)
    if reason and allowed:
        out.override = reason
        return out
    lines = [judge.message(one, actions=names) for one in blocking]
    tail = " 관리자는 화면에서 사유를 적고 흐름 밖으로 수정할 수 있습니다." if allowed else ""
    raise refuse(
        1,
        " ".join(lines) + tail,
        status=409,
        can_override=allowed,
        changes=[warning_of(one, actions=names) for one in blocking],
    )


def warning_of(
    verdict: Verdict, *, actions: Mapping[str, str] | None = None
) -> dict[str, Any]:
    return {
        "property": verdict.flow.key,
        "label": verdict.flow.label,
        "before": verdict.before,
        "after": verdict.after,
        "kind": verdict.kind,
        "mode": verdict.flow.mode,
        "message": judge.message(verdict, actions=actions),
    }


def warnings(
    checked: Checked, *, actions: Mapping[str, str] | None = None
) -> list[dict[str, Any]]:
    """답에 실을 흐름 밖 변경 — 경고만에서 받은 것과 관리자 사유로 넘은 것."""
    names = actions if actions is not None else checked.action_names
    return [warning_of(one, actions=names) for one in checked.off]


def record(
    db: Session,
    object_id: uuid.UUID,
    checked: Checked,
    *,
    path: str,
    user: User | None,
    creating: bool = False,
    action_run_id: uuid.UUID | None = None,
) -> int:
    """판정을 기록한다 — 만들기는 흐름 밖일 때만. 부르는 쪽이 커밋한다(그 변경과 같은
    트랜잭션 — 「값은 바뀌었는데 기록은 없는」 상태가 안 생긴다)."""
    rows = [
        _row(
            object_id,
            one,
            path=path,
            user=user,
            override=checked.override if not one.on_flow else None,
            action_run_id=action_run_id,
        )
        for one in checked.verdicts
        if not (creating and one.on_flow)
    ]
    if rows:
        db.execute(insert(StateFlowChange), rows)
    return len(rows)


def _row(
    object_id: uuid.UUID,
    verdict: Verdict,
    *,
    path: str,
    user: User | None,
    override: str | None = None,
    action_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    assert path in PATHS, path
    return {
        "flow_id": verdict.flow.id,
        "object_id": object_id,
        "from_value": verdict.before,
        "to_value": verdict.after,
        "on_flow": verdict.on_flow,
        "kind": verdict.kind,
        "path": path,
        "by_token": by_token(),
        "actor_id": user.id if user else None,
        "actor_label": ((user.display_name or user.email) if user else "시스템")[:200],
        "override_reason": override,
        "action_run_id": action_run_id,
    }


class Recorder:
    """**적기만 하는 길**의 기록 — 되돌리기 · 병합 · 파일 가져오기 · 묶음 · 데이터 소스 ·
    이관. 막지 않는다. 줄을 모았다가 `flush` 로 한 번에 넣는다.

    흐름이 없는 타입이면 처음 질의 하나 뒤로 아무 일도 하지 않는다."""

    def __init__(
        self,
        db: Session,
        type_id: uuid.UUID,
        *,
        path: str,
        user: User | None,
        flows: list[Flow] | None = None,
    ) -> None:
        assert path in PATHS, path
        self.db = db
        self.path = path
        self.user = user
        self.flows = flows_of(db, type_id) if flows is None else flows
        self.rows: list[dict[str, Any]] = []

    def add(
        self,
        object_id: uuid.UUID,
        before: Mapping[str, Any] | None,
        after: Mapping[str, Any] | None,
        *,
        creating: bool = False,
    ) -> None:
        if not self.flows or after is None:
            return
        for one in judge.changes(self.flows, before, after, creating=creating):
            if creating and one.on_flow:
                continue
            self.rows.append(_row(object_id, one, path=self.path, user=self.user))

    def flush(self) -> int:
        """모은 줄을 넣는다 — 객체가 들어간 **뒤에**(외래키)."""
        if not self.rows:
            return 0
        rows, self.rows = self.rows, []
        self.db.execute(insert(StateFlowChange), rows)
        return len(rows)


# ── 정의 ────────────────────────────────────────────────────────────────────────────────


@dataclass
class Draft:
    """저장할 흐름 — 미리 보기와 저장이 같은 것을 본다."""

    object_type: ObjectType
    definition: PropertyDef
    steps: list[dict[str, Any]]
    initial: list[str]
    mode: str

    def flow(self, flow_id: uuid.UUID | None = None) -> Flow:
        row = StateFlow(
            id=flow_id or uuid.uuid4(),
            type_id=self.object_type.id,
            property_id=self.definition.id,
            mode=self.mode,
            steps=self.steps,
            initial=self.initial,
        )
        return flow_from(row, self.definition)


def type_of(db: Session, slug: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None:
        raise NotFound(code("FLOWS", 2), f"타입이 없습니다: {slug}")
    return found


def property_of(db: Session, object_type: ObjectType, key: str) -> PropertyDef:
    found = db.scalar(
        select(PropertyDef).where(
            PropertyDef.owner_kind == "type",
            PropertyDef.owner_id == object_type.id,
            PropertyDef.key == key,
        )
    )
    if found is None:
        raise NotFound(code("FLOWS", 3), f"{object_type.label} 에 속성 {key} 가 없습니다.")
    if found.data_type != "enum" or found.multi:
        raise refuse(
            3,
            f"「{found.label}」 — 상태 흐름은 값 하나를 고르는 선택 속성에만 둡니다.",
        )
    return found


def clean_steps(
    definition: PropertyDef,
    raw: Sequence[Mapping[str, Any]],
    *,
    actions: set[str] | None = None,
) -> list[dict[str, Any]]:
    """걸음을 검사한다 — 둘 다 선택할 값이고, 같은 값끼리가 아니고, 겹치지 않는다. 행동으로만의
    행동은 그 타입의 행동이어야 한다(2단계 — `actions` 를 주면 본다)."""
    options = set(definition.enum_options or [])
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for one in raw:
        source = str(one.get("from") or "").strip()
        target = str(one.get("to") or "").strip()
        if source not in options or target not in options:
            raise refuse(
                4,
                f"「{definition.label}」 의 선택할 값이 아닙니다: {source or '(빈 값)'} → "
                f"{target or '(빈 값)'}",
            )
        if source == target:
            raise refuse(4, f"같은 값으로 가는 걸음은 두지 않습니다: {source}")
        if (source, target) in seen:
            continue
        seen.add((source, target))
        step: dict[str, Any] = {"from": source, "to": target}
        action = str(one.get("action") or "").strip()
        if action:
            if actions is not None and action not in actions:
                raise refuse(4, f"이 타입에 행동 「{action}」 이 없습니다.")
            step["action"] = action
        out.append(step)
    return out


def action_keys(db: Session, type_id: uuid.UUID) -> set[str]:
    """그 타입의 행동 키(2단계) — 걸음의 「행동으로만」 이 가리킬 수 있는 것."""
    return set(action_labels(db, type_id))


def action_labels(db: Session, type_id: uuid.UUID) -> dict[str, str]:
    """그 타입의 행동 키 → 이름(2단계) — 흐름의 말이 키 대신 이름을 쓴다."""
    rows = db.execute(
        select(ObjectAction.key, ObjectAction.label).where(ObjectAction.type_id == type_id)
    )
    return {key: label for key, label in rows}


def clean_initial(definition: PropertyDef, raw: Sequence[str]) -> list[str]:
    options = list(definition.enum_options or [])
    out: list[str] = []
    for one in raw:
        value = str(one).strip()
        if value not in options:
            raise refuse(5, f"「{definition.label}」 의 선택할 값이 아닙니다: {value}")
        if value not in out:
            out.append(value)
    return out


def draft(
    db: Session,
    *,
    type_slug: str,
    property_key: str,
    steps: Sequence[Mapping[str, Any]],
    initial: Sequence[str],
    mode: str,
    actions: set[str] | None = None,
) -> Draft:
    if mode not in MODES:
        raise refuse(6, f"방식은 {' · '.join(MODES)} 중 하나입니다.")
    object_type = type_of(db, type_slug)
    definition = property_of(db, object_type, property_key)
    known = action_keys(db, object_type.id) if actions is None else actions
    return Draft(
        object_type=object_type,
        definition=definition,
        steps=clean_steps(definition, steps, actions=known),
        initial=clean_initial(definition, initial),
        mode=mode,
    )


def create(db: Session, user: User, found: Draft) -> StateFlow:
    exists = db.scalar(
        select(StateFlow.id).where(StateFlow.property_id == found.definition.id)
    )
    if exists is not None:
        raise refuse(
            7,
            f"「{found.definition.label}」 에는 이미 상태 흐름이 있습니다 — 그 흐름을 "
            "수정하세요.",
            status=409,
        )
    row = StateFlow(
        type_id=found.object_type.id,
        property_id=found.definition.id,
        mode=found.mode,
        steps=found.steps,
        initial=found.initial,
        created_by_id=user.id,
    )
    db.add(row)
    db.flush()
    return row


def get(db: Session, flow_id: uuid.UUID) -> StateFlow:
    found = db.get(StateFlow, flow_id)
    if found is None:
        raise NotFound(code("FLOWS", 8), "상태 흐름이 없습니다.")
    return found


def definition_of(db: Session, row: StateFlow) -> PropertyDef:
    found = db.get(PropertyDef, row.property_id)
    assert found is not None  # 외래키 — 속성을 지우면 흐름도 함께 간다
    return found


def change_count(db: Session, flow_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(StateFlowChange)
            .where(StateFlowChange.flow_id == flow_id)
        )
        or 0
    )


def record_counts(db: Session, flow_id: uuid.UUID) -> tuple[int, int]:
    """흐름을 삭제하면 함께 삭제되는 기록 — (전부, 그중 흐름 밖). 삭제 확인이 말한다(ADR 0121
    §3 「삭제 확인에 그 수」). 객체를 가리지 않는다 — 삭제가 지우는 것도 전부다."""
    found = db.execute(
        select(func.count(), func.count().filter(StateFlowChange.on_flow.is_(False))).where(
            StateFlowChange.flow_id == flow_id
        )
    ).one()
    return int(found[0] or 0), int(found[1] or 0)


# ── 지난 일에 대어 보기 ─────────────────────────────────────────────────────────────────

#: 감사 기록의 길 — 사람 · AI 의 수정(막기에 걸렸을 것)과 그 밖. 기록의 표식으로 어림한다.
_AUDIT_PATH = """
CASE
  WHEN a.action = 'object.merge' THEN 'merge'
  WHEN a.action = 'object.action' THEN 'action'
  WHEN a.action <> 'object.update' THEN 'job'
  WHEN coalesce(a.reason, '') LIKE '%시점 값으로 되돌림%'
    OR coalesce(a.reason, '') LIKE '일괄 수정 복원%'
    OR coalesce(a.reason, '') LIKE '묶음 한 판 되돌리기%' THEN 'revert'
  WHEN a.changes ? '_run' THEN 'bundle'
  WHEN a.changes ? '_datasource' THEN 'datasource'
  WHEN a.changes ? '_batch' THEN 'bulk_edit'
  WHEN coalesce(a.reason, '') = '일괄 가져오기' THEN 'import'
  WHEN a.request_id = '-' THEN 'job'
  ELSE 'edit'
END
"""

#: 정의가 객체의 값을 함께 바꾼 감사 기록 — 값 이름 변경(`codebook.rename_values`) · 종류
#: 변경(`retype.apply`) · 코드표 승격(`codebook.promote`)이 객체마다 남기는 수정 기록이다.
#: 상태가 바뀐 것이 아니고, 흐름이 있었어도 흐름의 기록에 안 남는다(그 길들은 흐름에 대지
#: 않는다 — 이름 변경은 흐름의 걸음 · 기록을 새 이름으로 바꿀 뿐이다). 그래서 미리 보기도
#: 세지 않는다 — 세면 객체 30만 개의 이름 변경이 사람의 수정이 되어 「막기였다면 거절됐을
#: 것」 을 부풀리고, 최근 기록의 상한을 다 채웠다(2026-12-19 점검 H7). 다른 길처럼 사유의
#: 표식으로 가린다.
_DEFINITION_REWRITE = """
(a.action = 'object.update' AND (
  coalesce(a.reason, '') LIKE '고를 값 이름 바꿈:%'
  OR coalesce(a.reason, '') LIKE '속성 종류 변경:%'
  OR coalesce(a.reason, '') LIKE '「%」 을 코드표 %승격'
))
"""

#: 그 속성의 정의 변경 — 값 이름 변경(옛 이름 → 새 이름)과 종류 변경 · 코드표 승격. 미리 보기가
#: 옛 이름을 지금 이름으로 바꾸고, 세지 않은 것을 말한다.
_DEFINITION_CHANGES = """
SELECT seq, action,
       changes -> 'enum_option' ->> 'before' AS old_value,
       changes -> 'enum_option' ->> 'after' AS new_value
  FROM audit_entries
 WHERE target_table = 'property_defs'
   AND target_id = :property_id
   AND created_at >= :since
   AND (action IN ('ontology.property.retype', 'ontology.property.promote')
        OR (action = 'ontology.property.update' AND changes ? 'enum_option'))
 ORDER BY seq
"""

#: 속성의 종류를 바꾼 정의 변경과 그 말. 마지막 것 **앞**의 기록은 종류가 바뀌기 전의 값이다
#: — 그때 이 속성은 지금의 선택 속성이 아니었거나(글 칸의 'dev' 처럼 다른 종류의 값),
#: 선택이었어도 승격했다 되돌리며 값 이름이 바뀌었을 수 있다(대체 값 · 코드표 객체의 이름).
_KIND_CHANGES = {
    "ontology.property.retype": "종류 변경",
    "ontology.property.promote": "코드표 승격",
}


class _Renames:
    """값 이름 변경을 따라 기록의 옛 이름을 **지금 이름**으로 — 기록마다 그 **뒤의** 변경만
    탄다.

    흐름이 있었다면 이름 변경이 흐름의 기록도 새 이름으로 바꿨을 것이다(`rename_value`). 옛
    이름은 이제 선택할 값이 아니라 그대로 대면 빈 값처럼 판정되어, 흐름 안이던 수정도 흐름
    밖이 된다.

    기록은 최근 것부터(`seq` 내림차순) 온다 — 기록보다 뒤의 이름 변경을 하나씩 앞에 덧대어
    「그때 이름 → 지금 이름」 표를 만든다. 이름이 돌고 돌아도(A → B 뒤에 C → A) 그때의
    이름으로 맞게 간다."""

    def __init__(self, renames: Sequence[tuple[int, str, str]]) -> None:
        self.pending = sorted(renames, reverse=True)
        """아직 덧대지 않은 이름 변경 — 늦은 것부터."""
        self.names: dict[str, str] = {}

    def now(self, seq: int, value: str | None) -> str | None:
        while self.pending and self.pending[0][0] > seq:
            _, old, new = self.pending.pop(0)
            # 그때 old 였던 값은 new 가 되고, new 는 그 뒤의 변경을 따라 지금 이름이 됐다.
            self.names[old] = self.names.get(new, new)
        if value is None:
            return None
        return self.names.get(value, value)


@dataclass
class Sample:
    object_id: uuid.UUID
    label: str
    before: str | None
    after: str | None
    kind: str
    path: str
    by_token: bool
    actor: str
    at: datetime


@dataclass
class Impact:
    """흐름 밖 변경이 길마다 몇 건이었나 — 막기에 걸렸을 것(사람 · AI 의 수정)과 아닌 것."""

    days: int
    total: int = 0
    off: int = 0
    paths: Counter[str] = field(default_factory=Counter)
    """흐름 밖 변경의 길별 수 — 사람 · AI 의 수정은 `edit` · `edit_token` 처럼 토큰을
    가른다."""
    tokens: Counter[str] = field(default_factory=Counter)
    """흐름 밖 변경을 한 토큰(그 주인의 이름 — 막기로 바꾸면 깨질 수 있는 것)."""
    samples: list[Sample] = field(default_factory=list)
    complete: bool = True
    note: str = ""

    @property
    def blocked(self) -> int:
        return sum(
            count
            for name, count in self.paths.items()
            if name.removesuffix("_token") in MANUAL_PATHS
        )


def _add(impact: Impact, sample: Sample) -> None:
    impact.off += 1
    name = sample.path + ("_token" if sample.by_token and sample.path in MANUAL_PATHS else "")
    impact.paths[name] += 1
    if sample.by_token and sample.path in MANUAL_PATHS:
        impact.tokens[sample.actor] += 1
    if len(impact.samples) < 20:
        impact.samples.append(sample)


def impact_from_audit(
    db: Session, flow: Flow, *, now: datetime | None = None, days: int = IMPACT_DAYS
) -> Impact:
    """그 흐름이 지난 `days` 일 동안 있었다면 — 감사 기록(수정만 — 만들기는 처음 값을 적지
    않는다)에 대어 본다. 최근 것부터 `IMPACT_ROWS` 줄까지, 목록과 같은 시간 상한.

    정의가 값을 함께 바꾼 기록(값 이름 변경 · 종류 변경 · 코드표 승격)은 세지 않고, 그 앞
    기록의 옛 이름은 지금 이름으로 대어 본다. 마지막 종류 변경 · 코드표 승격 **앞의** 기록도
    세지 않는다 — 그때 이 속성은 지금의 선택 속성이 아니라 흐름이 있을 수 없었고, 값도 다른
    종류라(글 칸의 'dev' → 'test') 대면 선택할 값에 없는 옛 값이 되어 처음 값이 아닌 것으로
    세어졌다(2026-12-19 점검 H7 검토). 종류 변경 감사의 대체 값(`mapped`)은 잘려 남아 값을
    바꿔 대어 보기보다 뺀다 — 선택 → 승격 → 선택으로 되돌린 속성의 승격 앞 기록도 같다(되돌리며
    값 이름이 바뀌었을 수 있다). 모두 말(`note`)로 알린다."""
    since = (now or datetime.now(UTC)) - timedelta(days=days)
    out = Impact(days=days)
    params: dict[str, Any] = {"key": flow.key, "type_id": flow.type_id, "since": since}
    # 대어 볼 기록 — 그 타입 객체의 수정 가운데 그 칸이 바뀐 것(정의가 바꾼 것은 뺀다).
    body = f"""
          FROM audit_entries a
          JOIN objects o ON o.id = a.target_id
         WHERE a.target_table = 'objects'
           AND o.type_id = :type_id
           AND a.created_at >= :since
           AND a.changes ? 'properties'
           AND (a.changes -> 'properties' -> 'before' ->> :key)
               IS DISTINCT FROM (a.changes -> 'properties' -> 'after' ->> :key)
           AND NOT {_DEFINITION_REWRITE}
    """
    earlier = 0
    try:
        with db.begin_nested():
            changed = db.execute(
                text(_DEFINITION_CHANGES), {"property_id": flow.property_id, "since": since}
            ).all()
            kinds = [
                (int(seq), str(action))
                for seq, action, _, _ in changed
                if action in _KIND_CHANGES
            ]
            cutoff = kinds[-1][0] if kinds else None
            # 마지막 종류 변경 앞은 상한(LIMIT) **앞에서** 뺀다 — 뒤에서 빼면 세지 않을 기록이
            # 최근 기록의 자리를 차지한다.
            later = ""
            if cutoff is not None:
                params["cutoff"] = cutoff
                later = "AND a.seq > :cutoff"
            rows = db.execute(
                text(
                    f"""
                    SELECT a.seq, a.target_id, o.label,
                           a.changes -> 'properties' -> 'before' ->> :key AS before_value,
                           a.changes -> 'properties' -> 'after' ->> :key AS after_value,
                           {_AUDIT_PATH} AS path,
                           a.actor_token IS NOT NULL AS by_token,
                           coalesce(a.actor_label, '') AS actor,
                           a.created_at,
                           a.changes -> '_action' ->> 'key' AS action_key
                    {body}
                    {later}
                     ORDER BY a.seq DESC
                     LIMIT :limit
                    """
                ),
                {**params, "limit": IMPACT_ROWS + 1},
            ).all()
            if cutoff is not None:
                # 뺀 수 — 말에 싣는다. 세는 것도 상한까지만 걷는다(본 질의보다 오래 걷지 않게).
                earlier = int(
                    db.scalar(
                        text(
                            f"SELECT count(*) FROM (SELECT 1 {body} AND a.seq < :cutoff "
                            "LIMIT :limit) AS earlier"
                        ),
                        {**params, "limit": IMPACT_ROWS + 1},
                    )
                    or 0
                )
    except DBAPIError as caught:
        if not querycap.cancelled(caught):
            raise
        out.complete = False
        out.note = (
            "지난 기록이 많아 시간 안에 다 보지 못했습니다 — 경고만으로 두고 쌓이는 기록으로 "
            "보세요."
        )
        return out
    notes: list[str] = []
    if len(rows) > IMPACT_ROWS:
        rows = rows[:IMPACT_ROWS]
        out.complete = False
        notes.append(f"최근 {IMPACT_ROWS:,}건의 변경까지만 보았습니다.")
    # 마지막 종류 변경 앞의 이름 변경은 탈 기록이 없다(그 앞의 기록은 뺐다).
    renames = [
        (int(seq), str(old), str(new))
        for seq, action, old, new in changed
        if action == "ontology.property.update"
        and old
        and new
        and (cutoff is None or int(seq) > cutoff)
    ]
    notes.extend(_definition_notes(renames, [action for _, action in kinds], earlier))
    out.note = " ".join(notes)
    names = _Renames(renames)
    for seq, object_id, label, was, became, path, token, actor, at, action_key in rows:
        before, after = names.now(seq, was), names.now(seq, became)
        # 행동의 효과로 바뀐 것은 그 행동으로 대어 본다 — 「행동으로만」 걸음은 그 행동이면
        # 간다.
        found = judge.judge(flow, before, after, action=action_key or None)
        if found is None:
            # 지금 이름으로 보니 그대로다(빈 글자 ↔ 빈 값도).
            continue
        out.total += 1
        if found.on_flow:
            continue
        _add(
            out,
            Sample(
                object_id=object_id,
                label=label,
                before=before,
                after=after,
                kind=found.kind or "",
                path=path,
                by_token=bool(token),
                actor=actor,
                at=at,
            ),
        )
    return out


def _definition_notes(
    renames: Sequence[tuple[int, str, str]], kinds: Sequence[str], earlier: int
) -> list[str]:
    """미리 보기가 세지 않은 정의 변경의 말 — 없으면 빈 목록. `kinds` 는 그 속성의 종류 변경 ·
    코드표 승격(차례대로), `earlier` 는 그 마지막 것 앞이라 세지 않은 기록 수(상한 + 1 까지
    센다)."""
    out: list[str] = []
    if renames:
        shown = " · ".join(f"「{old} → {new}」" for _, old, new in renames[:3])
        more = f" 외 {len(renames) - 3}번" if len(renames) > 3 else ""
        out.append(
            f"값 이름 변경({shown}{more})으로 바뀐 값은 상태 변경이 아니라 세지 않았고, 그 앞 "
            "기록의 옛 이름은 지금 이름으로 보았습니다."
        )
    if kinds:
        labels = " · ".join(
            label for action, label in _KIND_CHANGES.items() if action in kinds
        )
        said = f"{labels}으로 바뀐 값은 상태 변경이 아니라 세지 않았"
        if earlier:
            last = "그" if len(kinds) == 1 else f"마지막 {_KIND_CHANGES[kinds[-1]]}"
            shown = f"{earlier:,}건" if earlier <= IMPACT_ROWS else f"{IMPACT_ROWS:,}건 넘게"
            out.append(
                f"{said}고, {last} 앞의 기록은 종류가 바뀌기 전의 값이라 세지 "
                f"않았습니다({shown})."
            )
        else:
            out.append(f"{said}습니다.")
    return out


def impact_since(db: Session, user: User, row: StateFlow) -> Impact:
    """경고만으로 둔 뒤의 흐름 밖 변경(기록) — 막기로 바꾸기 전에 본다. 그 사람의 눈으로.
    최근 것부터 `IMPACT_ROWS` 줄까지 — 넘으면 새 흐름의 미리 보기처럼 그렇다고 말한다."""
    since = row.mode_since
    days = max(1, (datetime.now(UTC) - since).days)
    out = Impact(days=days)
    stmt = (
        select(StateFlowChange, ObjectInstance.label)
        .join(ObjectInstance, ObjectInstance.id == StateFlowChange.object_id)
        .where(
            StateFlowChange.flow_id == row.id,
            StateFlowChange.at >= since,
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
        .order_by(StateFlowChange.at.desc())
    )
    # 한 줄 더 읽어 상한을 넘었는지 안다 — 전에는 말없이 잘려, 경고만으로 둔 동안 20만 건 넘게
    # 쌓이면 마지막 20만 건만 센 수가 온전한 수처럼 보였다(2026-12-19 점검 H7).
    for count, (change, label) in enumerate(db.execute(stmt.limit(IMPACT_ROWS + 1))):
        if count == IMPACT_ROWS:
            out.complete = False
            out.note = f"최근 {IMPACT_ROWS:,}건의 변경까지만 보았습니다."
            break
        out.total += 1
        if change.on_flow:
            continue
        _add(out, _sample(change, label))
    return out


def _sample(change: StateFlowChange, label: str) -> Sample:
    return Sample(
        object_id=change.object_id,
        label=label,
        before=change.from_value,
        after=change.to_value,
        kind=change.kind or "",
        path=change.path,
        by_token=change.by_token,
        actor=change.actor_label,
        at=change.at,
    )


# ── 데이터 품질 · 객체 화면 ────────────────────────────────────────────────────────────


def _visible_changes(user: User) -> Select[Any]:
    stmt = select(StateFlowChange).join(
        ObjectInstance, ObjectInstance.id == StateFlowChange.object_id
    )
    if not sees_everything(user):
        stmt = stmt.where(visible_owner_clause(user, ObjectInstance.owner_workspace_id))
    return stmt.where(ObjectInstance.deleted_at.is_(None))


def recent_counts(
    db: Session, user: User, flow_ids: Sequence[uuid.UUID], *, now: datetime | None = None
) -> dict[uuid.UUID, dict[str, Any]]:
    """흐름마다 최근 `RECENT_DAYS` 일의 변경 · 흐름 밖 변경 · 길별 흐름 밖 수 · 관리자 사유
    수 — 그 사람이 볼 수 있는 객체로."""
    if not flow_ids:
        return {}
    since = (now or datetime.now(UTC)) - timedelta(days=RECENT_DAYS)
    base = _visible_changes(user).where(
        StateFlowChange.flow_id.in_(flow_ids), StateFlowChange.at >= since
    )
    sub = base.with_only_columns(
        StateFlowChange.flow_id,
        StateFlowChange.on_flow,
        StateFlowChange.path,
        StateFlowChange.by_token,
        StateFlowChange.override_reason.is_not(None).label("override"),
    ).subquery()
    stmt = select(
        sub.c.flow_id,
        sub.c.on_flow,
        sub.c.path,
        sub.c.by_token,
        sub.c.override,
        func.count(),
    ).group_by(sub.c.flow_id, sub.c.on_flow, sub.c.path, sub.c.by_token, sub.c.override)
    out: dict[uuid.UUID, dict[str, Any]] = {
        one: {"changes": 0, "off": 0, "paths": Counter(), "overrides": 0} for one in flow_ids
    }
    for flow_id, on_flow, path, token, override, count in db.execute(stmt):
        slot = out[flow_id]
        slot["changes"] += count
        if on_flow:
            continue
        slot["off"] += count
        name = path + ("_token" if token and path in MANUAL_PATHS else "")
        slot["paths"][name] += count
        if override:
            slot["overrides"] += count
    return out


def off_changes(
    db: Session, user: User, flow_id: uuid.UUID, *, limit: int = LIST_MAX
) -> list[tuple[StateFlowChange, str]]:
    """흐름 밖 변경 — 최근 것부터, 그 사람이 볼 수 있는 객체만."""
    stmt = (
        _visible_changes(user)
        .add_columns(ObjectInstance.label)
        .where(StateFlowChange.flow_id == flow_id, StateFlowChange.on_flow.is_(False))
        .order_by(StateFlowChange.at.desc(), StateFlowChange.id.desc())
        .limit(limit)
    )
    return [(change, label) for change, label in db.execute(stmt)]


@dataclass
class Stay:
    value: str
    finished: int = 0
    median_days: float | None = None
    staying: int = 0


#: 센 머문 날 — (흐름, 속성 키, 선택할 값, 눈) → (센 때, (끝난 머묾, 지금 머무는 수)). 키 ·
#: 값 이름을 바꾸면 기억한 수를 쓰지 않는다(옛 이름의 수를 들고 있으면 새 이름의 줄이 0이
#: 된다). 눈은 모두 보는 사람(`sees_everything`)이면 빈 글자(함께 쓴다), 아니면 그 사람의
#: id 다.
_StayCounts = tuple[dict[str, tuple[int, float]], dict[str, int]]
_StayKey = tuple[uuid.UUID, str, tuple[str, ...], str]
_stay_cache: dict[_StayKey, tuple[float, _StayCounts]] = {}


def _stay_counts(
    db: Session, row: StateFlow, flow: Flow, seen: ColumnElement[bool] | None
) -> _StayCounts:
    """끝난 머묾(값 → (수, 날수 중앙값))과 지금 머무는 수(값 → 수) — `seen` 은 볼 수 있는
    객체의 조건(모두 보면 None). 객체 id 를 파이썬으로 모으지 않는다 — 전에는 그 타입에서 볼
    수 있는 id 를 상한 없이 목록으로 읽어 두 질의에 배열로 실었다. 250만 건 타입이면 목록만 약
    290MB 이고, 200만 건 사본에서 관리자 1.0초 · 열람 제한이 걸린 사람 29.9초였다(2026-12-19
    점검 L1). 이제 그 조건을 질의 안에 붙여 DB 가 거른다(`_visible_changes` 와 같다) — 객체
    20만 개 · 기록 60만 건에서 부서 범위 사람이 2.4초 · 파이썬 63MB → 0.7초 · 0.3MB."""
    since = datetime.now(UTC) - timedelta(days=STAY_DAYS)
    change = StateFlowChange
    # 1년 안에 끝난 머묾은 **1년 안에 바뀐 객체**에만 있다 — 그 객체들의 기록만 정렬한다.
    # 전에는 흐름의 기록 전부를 창 함수로 정렬한 뒤에야 1년으로 걸러, 기록이 쌓일수록
    # 누구에게나 느려졌다. 1년 안의 변경과 그 바로 앞 변경만 남기는 길도 재 보았지만, 바로 앞
    # 변경을 찾는 정렬이 한 번 더 들어 오히려 느렸다(기록 60만 건 — 옛 길 1.1~1.3초, 바로 앞
    # 변경 0.85~2.0초, 이 길 0.44~1.0초).
    # 같은 표를 따로 읽는다 — 별칭 없이 두면 바깥 줄에 묶여(상관 하위 질의) 1년 안의 줄만
    # 남는다.
    later = aliased(StateFlowChange, name="later")
    touched = select(later.object_id).where(later.flow_id == row.id, later.at >= since)
    order = (change.at, change.id)
    walked = (
        select(
            change.from_value,
            change.to_value,
            change.at,
            ObjectInstance.created_at,
            func.row_number().over(partition_by=change.object_id, order_by=order).label("n"),
            func.lead(change.at)
            .over(partition_by=change.object_id, order_by=order)
            .label("left_at"),
        )
        .join_from(change, ObjectInstance, ObjectInstance.id == change.object_id)
        .where(
            change.flow_id == row.id,
            change.object_id.in_(touched),
            ObjectInstance.deleted_at.is_(None),
        )
    )
    if seen is not None:
        walked = walked.where(seen)
    ch = walked.cte("ch")
    spans = union_all(
        select(
            ch.c.to_value.label("value"),
            ch.c.at.label("entered"),
            ch.c.left_at.label("left_at"),
        ).where(ch.c.to_value.is_not(None)),
        # 흐름을 정한 뒤에 만든 객체의 첫 값 — 만든 때에 들어갔다.
        select(ch.c.from_value, ch.c.created_at, ch.c.at).where(
            ch.c.n == 1, ch.c.from_value.is_not(None), ch.c.created_at >= row.created_at
        ),
    ).subquery("spans")
    days = extract("epoch", spans.c.left_at - spans.c.entered) / 86400.0
    finished = db.execute(
        select(spans.c.value, func.count(), func.percentile_cont(0.5).within_group(days))
        .where(spans.c.left_at.is_not(None), spans.c.left_at >= since)
        .group_by(spans.c.value)
    ).all()
    value = ObjectInstance.properties[flow.key].astext
    staying = select(value, func.count()).where(
        ObjectInstance.type_id == flow.type_id, ObjectInstance.deleted_at.is_(None)
    )
    if seen is not None:
        staying = staying.where(seen)
    current = db.execute(staying.group_by(value)).all()
    done = {str(one): (int(count), float(median)) for one, count, median in finished if one}
    now_in = {str(one): int(count) for one, count in current if one}
    return done, now_in


def stays(db: Session, user: User, row: StateFlow, flow: Flow) -> list[Stay]:
    """값마다 머문 날 — 흐름을 정한 뒤의 기록으로(그 전에 들어간 값은 언제 들어갔는지 모른다).

    끝난 머묾(다음 변경이 있는 것)의 날수 중앙값과, 지금 그 값에 있는 객체 수. 그 사람이 볼 수
    있는 객체만. 최근 `STAY_DAYS` 일에 끝난 머묾만 센다.

    **센 수를 `STAY_CACHE_SECONDS` 동안 기억한다** — 「지금 머무는 수」 는 그 타입의 살아
    있는 객체 전부를 훑으므로, 데이터 품질에서 여러 사람이 같은 흐름을 펼치거나 한 사람이
    접었다 펼 때마다 되풀이하지 않는다(2026-12-19 점검 L1). 모두 보는 사람끼리는 같은 수를
    함께 쓰고, 아닌 사람은 저마다 센다 — 남이 센 수를 받으면 못 보는 객체가 수에 섞인다. 그
    사이 바뀐 값 · 규칙은 길어야 1분 늦게 수에 든다."""
    # 모두 보는 사람의 수는 누구의 눈도 아닌 수다 — 그대로 보여도 되는 사람은 `sees_everything`
    # 이다(AGENTS.md). 아닌 사람은 `visible_owner_clause` 그대로 거른다 — 이 타입에 걸린 규칙이
    # 없고 모든 부서를 보면 그 조건은 `true()`(다른 타입의 칸 규칙만) 이거나 다른 타입의 객체만
    # 빼는 조건이라 이 타입에서는 아무것도 거르지 않는다.
    shared = sees_everything(user)
    key = (row.id, flow.key, flow.options, "" if shared else str(user.id))
    clock = time.monotonic()
    cached = _stay_cache.get(key)
    if cached is not None and clock - cached[0] < STAY_CACHE_SECONDS:
        done, now_in = cached[1]
    else:
        seen = (
            None if shared else visible_owner_clause(user, ObjectInstance.owner_workspace_id)
        )
        done, now_in = _stay_counts(db, row, flow, seen)
        # 지난 것을 버리며 적는다 — 흐름 · 사람이 늘어도 1분 안에 센 것만 남는다.
        for old, (counted, _) in list(_stay_cache.items()):
            if clock - counted >= STAY_CACHE_SECONDS:
                _stay_cache.pop(old, None)
        _stay_cache[key] = (clock, (done, now_in))
    return [
        Stay(
            value=value,
            finished=done.get(value, (0, 0.0))[0],
            median_days=round(done[value][1], 1) if value in done else None,
            staying=now_in.get(value, 0),
        )
        for value in flow.options
    ]


@dataclass
class ObjectFlow:
    flow: Flow
    current: str | None
    since: datetime | None
    """지금 값에 들어간 때 — 흐름을 정하기 전부터면 None."""
    nexts: list[Step]
    recent: list[StateFlowChange]
    can_override: bool


def object_flows(db: Session, user: User, row: ObjectInstance) -> list[ObjectFlow]:
    """객체 하나의 흐름마다 — 지금 값 · 언제부터 · 갈 수 있는 값 · 최근 변경. 그 사람이 볼 수
    없는 속성의 흐름은 뺀다. 부르는 쪽이 객체를 볼 수 있는지 먼저 본다."""
    found = [one for one in flows_of(db, row.type_id) if readable(user, one)]
    if not found:
        return []
    override = can_override(db, user, row.owner_workspace_id)
    out: list[ObjectFlow] = []
    for flow in found:
        recent = list(
            db.scalars(
                select(StateFlowChange)
                .where(StateFlowChange.object_id == row.id, StateFlowChange.flow_id == flow.id)
                .order_by(StateFlowChange.at.desc(), StateFlowChange.id.desc())
                .limit(OBJECT_RECENT)
            )
        )
        current = (row.properties or {}).get(flow.key)
        since: datetime | None = None
        if recent and recent[0].to_value == current:
            since = recent[0].at
        elif not recent:
            flow_row = db.get(StateFlow, flow.id)
            if flow_row is not None and row.created_at >= flow_row.created_at:
                since = row.created_at
        out.append(
            ObjectFlow(
                flow=flow,
                current=current if isinstance(current, str) else None,
                since=since,
                nexts=flow.nexts(current),
                recent=recent,
                can_override=override,
            )
        )
    return out


# ── 정의가 바뀔 때 ──────────────────────────────────────────────────────────────────────


def of_property(db: Session, property_id: uuid.UUID) -> StateFlow | None:
    return db.scalar(select(StateFlow).where(StateFlow.property_id == property_id))


def of_key(db: Session, type_id: uuid.UUID, key: str) -> StateFlow | None:
    return db.scalar(
        select(StateFlow)
        .join(PropertyDef, PropertyDef.id == StateFlow.property_id)
        .where(StateFlow.type_id == type_id, PropertyDef.key == key)
    )


def shape_refusal(label: str, *, data_type: str, multi: bool) -> str:
    """흐름이 있는 속성을 선택(값 하나)이 아니게 바꾸려 할 때의 말 — 종류 변경 · 여러 값 ·
    코드표 승격이 같은 말을 쓴다. 말없이 흐름을 지우면 쌓인 기록도 함께 사라진다."""
    if data_type == "enum" and not multi:
        return ""
    return (
        f"「{label}」 에 상태 흐름이 있어 바꾸지 않습니다 — 상태 흐름은 값 하나를 고르는 선택 "
        "속성에만 둡니다. 흐름을 먼저 삭제하세요."
    )


def follow_options(db: Session, definition: PropertyDef) -> None:
    """선택할 값이 바뀐 뒤 — 빠진 값의 걸음 · 처음 값을 뺀다(남겨 두면 어느 화면에도 안 나오는
    걸음이 된다). 새로 생긴 값은 걸음이 없어 흐름 밖이다 — 흐름을 수정해 잇는다."""
    found = of_property(db, definition.id)
    if found is None:
        return
    options = set(definition.enum_options or [])
    steps = [
        one
        for one in found.steps or []
        if one.get("from") in options and one.get("to") in options
    ]
    initial = [one for one in found.initial or [] if one in options]
    if steps != (found.steps or []):
        found.steps = steps
    if initial != (found.initial or []):
        found.initial = initial


def forget_action(db: Session, type_id: uuid.UUID, key: str) -> int:
    """행동을 지운 뒤 — 그 행동으로만 가던 걸음을 보통 걸음으로 푼다(남겨 두면 아무도 못 가는
    걸음이 된다). 바뀐 흐름의 수."""
    changed = 0
    for row in db.scalars(select(StateFlow).where(StateFlow.type_id == type_id)):
        steps = [
            {name: value for name, value in one.items() if name != "action"}
            if one.get("action") == key
            else one
            for one in row.steps or []
        ]
        if steps != (row.steps or []):
            row.steps = steps
            changed += 1
    return changed


def rename_value(db: Session, property_id: uuid.UUID, old: str, new: str) -> None:
    """선택할 값 이름 변경 — 흐름의 걸음 · 처음 값 · 기록의 값도 함께(객체의 값을 바꾸는 것과
    같은 트랜잭션)."""
    found = of_property(db, property_id)
    if found is None:
        return
    found.steps = [
        {
            **one,
            "from": new if one.get("from") == old else one.get("from"),
            "to": new if one.get("to") == old else one.get("to"),
        }
        for one in found.steps or []
    ]
    found.initial = [new if one == old else one for one in found.initial or []]
    db.execute(
        update(StateFlowChange)
        .where(StateFlowChange.flow_id == found.id, StateFlowChange.from_value == old)
        .values(from_value=new)
    )
    db.execute(
        update(StateFlowChange)
        .where(StateFlowChange.flow_id == found.id, StateFlowChange.to_value == old)
        .values(to_value=new)
    )


def counts_for_type(db: Session, type_id: uuid.UUID) -> tuple[int, int]:
    """그 타입의 흐름 수와 기록 수 — 타입 삭제 미리 보기 · 초기화 계획이 말한다."""
    flows = list(db.scalars(select(StateFlow.id).where(StateFlow.type_id == type_id)))
    if not flows:
        return 0, 0
    changes = db.scalar(
        select(func.count())
        .select_from(StateFlowChange)
        .where(StateFlowChange.flow_id.in_(flows))
    )
    return len(flows), int(changes or 0)


def delete_for_types(db: Session, type_ids: Iterable[uuid.UUID]) -> int:
    ids = list(type_ids)
    if not ids:
        return 0
    result = db.execute(delete(StateFlow).where(StateFlow.type_id.in_(ids)))
    return int(getattr(result, "rowcount", 0) or 0)


def total(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(StateFlow)) or 0)


def schema_flows(db: Session, user: User) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """스키마(MCP 의 입력)에 싣는 흐름 — 그 사람이 볼 수 있는 속성의 것만."""
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for type_id, flows in flows_by_type(db).items():
        for flow in flows:
            if not readable(user, flow):
                continue
            out.setdefault(type_id, []).append(
                {
                    "property": flow.key,
                    "label": flow.label,
                    "mode": flow.mode,
                    "initial": list(flow.initial),
                    "steps": [
                        {"from": one.source, "to": one.target, "action": one.action}
                        for one in flow.steps
                    ],
                }
            )
    return out


def has_any(db: Session) -> bool:
    return db.scalar(select(StateFlow.id).limit(1)) is not None
