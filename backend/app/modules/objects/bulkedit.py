"""여럿을 골라 한 칸 바꾸기 — **계획 먼저, 전부 아니면 무.**

「이 열 건의 담당 부서를 바꿔라」 는 자주 나오는 일이다. 지금까지 그 길은 CSV 로
내려받아 고쳐 다시 올리는 것뿐이었는데, 파일을 왕복하는 동안 **그 사이에 누가 고친
것을 덮어쓴다.** 그리고 열 건을 위해 파일을 여는 일은 아무도 즐겁게 하지 않는다.

## 왜 계획을 먼저 보이나

한 번에 수백 건을 바꾸는 일은 되돌리기가 어렵다(감사 기록으로 한 건씩 되돌릴 수는
있지만, 그것을 수백 번 하는 사람은 없다). 그래서 누르기 전에 **몇 건이 실제로
바뀌는지, 몇 건이 이미 그 값인지, 몇 건은 왜 안 되는지**를 보여 준다.

## 못 고치는 것이 섞여 있으면

남의 부서 것이 골라져 있을 수 있다(목록은 볼 수 있으니까). 그때 **조용히 건너뛰지
않는다** — 건너뛴 것은 「바꿨다」 고 믿은 사람에게 나중에 다른 값으로 나타난다.
행마다 이유를 적고, 적용은 여전히 나머지만 한다.

## 한 번에 한 칸

여러 칸을 동시에 바꾸게 하면 이 화면은 곧 「폼」 이 되고, 그때 실수 한 번의 크기가
수백 배가 된다. 칸 하나씩 고른다.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.flows import judge as flow_judge
from app.modules.flows import services as flow_services
from app.modules.objects import humanedits, keylock
from app.modules.objects.models import OBJECT_STATUSES, ObjectInstance
from app.modules.objects.services import (
    audit_state,
    patched_properties,
    properties_of,
    require_key_free,
    require_refs_exist,
    require_unique_properties,
    stored_text,
)
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import audit, viewlimits
from app.shared.errors import AppError, Conflict, NotFound, code
from app.shared.permissions import require_owner_edit, resolve_owner_workspace
from app.shared.text import clean

#: 한 번에 바꿀 수 있는 수. 그 위로는 파일로 하는 편이 낫고, 화면이 계획을 보여 줄
#: 수도 없다(수백 줄짜리 계획은 아무도 안 읽는다).
MAX_ROWS = 500

#: 바꿀 수 있는 고정 칸. **이름·식별자는 없다** — 여럿에게 같은 이름을 붙이는 일은
#: 없고, 식별자는 유일해야 해서 한 번에 같은 값을 넣을 수 없다.
FIXED_FIELDS = {
    "status": "상태",
    "description": "설명",
    "workspace": "소유 부서",
}


#: 감사 기록의 `changes` 안에 **묶음 표식**을 두는 키. `_` 로 시작하는 키는 사람이 읽을
#: 칸이 아니라서 이력·알림이 건너뛴다.
#:
#: 묶음 표식이 따로 필요한 이유: 기록의 diff 는 key·label·status·properties 만 보므로
#: 설명·소유 부서를 바꾼 기록은 **diff 가 비어 있다.** 그것으로는 되돌릴 값을 모른다.
#: 그래서 바꾼 칸 하나의 전·후를 원래 모양 그대로 함께 적는다.
BATCH_KEY = "_batch"


@dataclass
class RowPlan:
    id: uuid.UUID
    label: str
    action: str
    """change · unchanged · error."""
    before: str = ""
    after: str = ""
    message: str = ""
    job_path: str | None = None
    """이 행은 여기서 못 하고 작업으로 해야 한다 — 그 주소(가리키는 기록이 많은 객체)."""


@dataclass
class EditPlan:
    field_label: str = ""
    rows: list[RowPlan] = field(default_factory=list)
    applied: bool = False

    @property
    def counts(self) -> dict[str, int]:
        out = {"change": 0, "unchanged": 0, "error": 0}
        for one in self.rows:
            out[one.action] = out.get(one.action, 0) + 1
        return out

    @property
    def ok(self) -> bool:
        return any(one.action == "change" for one in self.rows)


def _shown(value: Any) -> str:
    if value is None or value == "":
        return "(비어 있음)"
    if isinstance(value, list):
        return ", ".join(str(one) for one in value)
    return str(value)


def plan(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    ids: list[uuid.UUID],
    field_name: str,
    value: Any,
    rows: list[ObjectInstance],
) -> EditPlan:
    """무엇이 어떻게 바뀌나. **아무것도 안 바꾼다.**"""
    if len(ids) > MAX_ROWS:
        raise AppError(
            code("OBJECTS", 54),
            f"한 번에 {MAX_ROWS}건까지입니다. 그보다 많으면 파일로 넣는 편이 낫습니다.",
            status=422,
        )
    if field_name not in FIXED_FIELDS:
        # 못 보는 칸(열람 제한, ADR 0112)에는 값을 넣지 못한다 — 계획의 「전」 값이 그 값을
        # 연다.
        viewlimits.require_writable(user, object_type.id, [field_name.split(".", 1)[-1]])
    defs = properties_of(db, object_type.id)
    found = EditPlan(field_label=_field_label(object_type, defs, field_name))
    by_id = {row.id: row for row in rows}
    # 상태 흐름(ADR 0121) — 속성 칸일 때만 읽는다(흐름은 선택 속성에만 있다).
    flows = [] if field_name in FIXED_FIELDS else flow_services.flows_of(db, object_type.id)
    action_names = flow_services.action_labels(db, object_type.id) if flows else {}
    for object_id in ids:
        row = by_id.get(object_id)
        if row is None:
            # 볼 수 없거나 이미 지워진 것. **조용히 빼지 않는다.**
            found.rows.append(
                RowPlan(
                    id=object_id,
                    label="(없음)",
                    action="error",
                    message="찾을 수 없습니다 — 지워졌거나 볼 수 없는 부서의 것입니다.",
                )
            )
            continue
        found.rows.append(
            _one(
                db,
                user,
                object_type,
                defs,
                row,
                field_name,
                value,
                flows=flows,
                action_names=action_names,
            )
        )
    _refuse_same_in_batch(object_type, defs, found, by_id, field_name, value)
    return found


def _refuse_same_in_batch(
    object_type: ObjectType,
    defs: list[PropertyDef],
    found: EditPlan,
    by_id: dict[uuid.UUID, ObjectInstance],
    field_name: str,
    value: Any,
) -> None:
    """**같은 묶음 안에서** 유일해야 할 값이 겹치는 줄을 오류로 바꾼다.

    줄마다 DB 만 보면(`require_unique_properties` · `require_key_free`) 아직 저장 안 된 이웃
    줄은 안 보인다 — 유일 속성 하나를 열 건에 같은 값으로 넣으면 열 건 다 「바뀜」 이었고,
    부서를 옮기면(`key_scope="workspace"`) 두 부서에서 같은 식별자를 쓰던 둘이 한 부서에
    함께 들어갔다(2026-10-08). 겹친 줄은 **모두** 오류다 — 어느 하나를 고르면 그것이 짐작이다.
    """
    changing = [one for one in found.rows if one.action == "change" and one.id in by_id]
    if len(changing) < 2:
        return
    groups: dict[tuple[str, str, str], list[RowPlan]] = {}
    labels = {d.key: d.label for d in defs}
    if field_name == "workspace":
        # 옮기는 줄은 모두 **같은 부서**로 간다 — 범위가 부서인 타입만 겹침이 생긴다.
        if object_type.key_scope != "workspace":
            return
        for one in changing:
            row = by_id[one.id]
            if row.key:
                groups.setdefault(("key", row.key, ""), []).append(one)
            for definition in defs:
                held = (row.properties or {}).get(definition.key)
                if definition.unique and held not in (None, "", []):
                    groups.setdefault((definition.key, stored_text(held), ""), []).append(one)
    elif field_name not in FIXED_FIELDS:
        key = field_name.split(".", 1)[-1]
        target = next((d for d in defs if d.key == key), None)
        if target is None or not target.unique or value in (None, "", []):
            return
        for one in changing:
            # 범위가 부서면 **부서마다** 하나다 — 다른 부서의 두 줄은 겹치지 않는다.
            scope = (
                str(by_id[one.id].owner_workspace_id)
                if object_type.key_scope == "workspace"
                else ""
            )
            groups.setdefault((key, "", scope), []).append(one)
    for (what, _value, _scope), hits in groups.items():
        if len(hits) < 2:
            continue
        name = "식별자" if what == "key" else labels.get(what, what)
        for one in hits:
            one.action = "error"
            one.message = (
                f"{name}: 이 묶음의 {len(hits)}건이 같은 값이 됩니다 — 유일해야 하는 칸이라 "
                "같은 것이 둘이 되면 둘 다 못 믿게 됩니다."
            )


def _field_label(object_type: ObjectType, defs: list[PropertyDef], field_name: str) -> str:
    if field_name in FIXED_FIELDS:
        return FIXED_FIELDS[field_name]
    key = field_name.split(".", 1)[-1]
    found = next((one for one in defs if one.key == key), None)
    if found is None:
        raise AppError(
            code("OBJECTS", 55),
            f"{object_type.label}에 없는 칸입니다: {key}",
            status=422,
        )
    return str(found.label)


def _refusal(db: Session, user: User, row: ObjectInstance) -> RowPlan | None:
    """고칠 수 없는 줄이면 그 오류 줄 — **값을 싣지 않는다**(계획이 고칠 수 없는 사람에게
    그 칸의 지금 값 · 그때 값을 열지 않게). 고칠 수 있으면 None."""
    try:
        require_owner_edit(
            db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 16)
        )
    except Exception:
        return RowPlan(
            id=row.id,
            label=row.label,
            action="error",
            message="이 부서의 것은 고칠 수 없습니다.",
        )
    return None


def _one(
    db: Session,
    user: User,
    object_type: ObjectType,
    defs: list[PropertyDef],
    row: ObjectInstance,
    field_name: str,
    value: Any,
    *,
    flows: list[flow_judge.Flow] | None = None,
    action_names: Mapping[str, str] | None = None,
    checked: bool = False,
) -> RowPlan:
    """한 줄의 계획. `flows` 를 주면 상태 흐름에 대어 본다(ADR 0121) — 막기면 그 줄은 오류,
    경고만이면 바뀌되 줄에 적는다. 되돌리기(`undo_plan`)는 주지 않는다 — 예전 값으로
    돌아가는 일은 막지 않는다. `checked` 면 고칠 권한을 부르는 쪽이 이미 봤다(`_refusal`)."""
    refused = None if checked else _refusal(db, user, row)
    if refused is not None:
        return refused

    if field_name == "status":
        text = str(value or "")
        if text not in OBJECT_STATUSES:
            return RowPlan(
                id=row.id,
                label=row.label,
                action="error",
                message=f"상태는 {', '.join(OBJECT_STATUSES)} 중 하나입니다.",
            )
        return _diff(row, row.status, text)
    if field_name == "description":
        return _diff(row, row.description, clean(str(value or "")))
    if field_name == "workspace":
        return _workspace(db, user, object_type, defs, row, value)

    key = field_name.split(".", 1)[-1]
    try:
        # 지금 정의에 없는 저장값(지운 속성의 값)은 검사에서 빼고 그대로 남긴다 — 저장값 전체를
        # 검사하던 때는 그런 객체가 줄마다 「정의되지 않은 속성」 오류였다.
        cleaned = patched_properties(defs, row.properties, {key: value})
        require_refs_exist(db, defs, cleaned, row.properties or {}, user=user)
        require_unique_properties(
            db,
            object_type,
            defs,
            cleaned,
            owner_workspace_id=row.owner_workspace_id,
            exclude_id=row.id,
        )
    except AppError as caught:
        return RowPlan(id=row.id, label=row.label, action="error", message=caught.message)
    planned = _diff(row, (row.properties or {}).get(key), cleaned.get(key))
    flow = next((one for one in flows or [] if one.key == key), None)
    if planned.action != "change" or flow is None:
        return planned
    verdict = flow_judge.judge(flow, (row.properties or {}).get(key), cleaned.get(key))
    if verdict is None or verdict.on_flow:
        return planned
    if flow.mode == "block":
        # 일괄 수정에는 관리자 사유가 없다 — 사유는 한 건씩 수정에서 그 객체마다 적는다.
        return RowPlan(
            id=row.id,
            label=row.label,
            action="error",
            before=planned.before,
            after=planned.after,
            message=flow_judge.message(verdict, actions=action_names),
        )
    planned.message = (
        f"{planned.before} → {planned.after} · 상태 흐름 밖(경고만 — 기록에 남습니다)"
    )
    return planned


def _workspace(
    db: Session,
    user: User,
    object_type: ObjectType,
    defs: list[PropertyDef],
    row: ObjectInstance,
    value: Any,
) -> RowPlan:
    slug = str(value or "").strip()
    try:
        # 비운 값(전역)도 같은 판정을 거친다 — 전역은 시스템 관리자만이다. 예전에는 빈 값이면
        # 판정을 건너뛰어 부서 관리자가 객체를 전역으로 옮길 수 있었다(2026-10-08).
        target = resolve_owner_workspace(
            db, user, slug or None, what="객체", code_value=code("OBJECTS", 17)
        )
    except AppError as caught:
        return RowPlan(id=row.id, label=row.label, action="error", message=caught.message)
    before = row.owner_workspace_id
    if before == target:
        return RowPlan(id=row.id, label=row.label, action="unchanged", before=slug, after=slug)
    if object_type.key_scope == "workspace":
        # **유일 범위가 부서인 타입은 옮겨 갈 부서에서 다시 본다** — 식별자와 유일 속성.
        # 안 보면 두 부서에서 각자 하나이던 「A-1」 이 한 부서에 둘이 된다(2026-10-08).
        try:
            require_key_free(
                db, object_type, row.key, owner_workspace_id=target, exclude_id=row.id
            )
            require_unique_properties(
                db,
                object_type,
                defs,
                row.properties or {},
                owner_workspace_id=target,
                exclude_id=row.id,
            )
        except AppError as caught:
            return RowPlan(id=row.id, label=row.label, action="error", message=caught.message)
    return RowPlan(
        id=row.id,
        label=row.label,
        action="change",
        before=_slug_of(db, before),
        after=slug or "(전역)",
    )


def _slug_of(db: Session, workspace_id: uuid.UUID | None) -> str:
    if workspace_id is None:
        return "(전역)"
    from app.modules.workspaces.models import Workspace

    found = db.get(Workspace, workspace_id)
    return found.slug if found else "(지워진 부서)"


def _diff(row: ObjectInstance, before: Any, after: Any) -> RowPlan:
    if before == after:
        return RowPlan(
            id=row.id,
            label=row.label,
            action="unchanged",
            before=_shown(before),
            after=_shown(after),
        )
    return RowPlan(
        id=row.id,
        label=row.label,
        action="change",
        before=_shown(before),
        after=_shown(after),
    )


def apply_to(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    field_name: str,
    value: Any,
    rows: list[ObjectInstance],
    planned: EditPlan,
) -> None:
    """계획에서 `change` 인 것만 실제로 바꾼다. **커밋은 부르는 쪽이** — 감사 기록과
    같은 트랜잭션에 있어야 「값은 바뀌었는데 기록은 없는」 상태가 안 생긴다.

    ⚠️ `rows` 는 **잠가 읽은 줄**이어야 한다(`routes._editable_rows(lock=True)` — id 차례).
       속성은 읽은 값에 한 칸을 병합해 통째로 쓰므로, 안 잠근 줄이면 읽은 뒤 끝난 다른 저장의
       칸을 옛 값으로 되돌린다."""
    wanted = {one.id for one in planned.rows if one.action == "change"}
    by_id = {row.id: row for row in rows}
    defs = properties_of(db, object_type.id)
    for object_id in wanted:
        row = by_id.get(object_id)
        if row is None:
            continue
        if field_name == "status":
            row.status = str(value)
        elif field_name == "description":
            row.description = clean(str(value or ""))
        elif field_name == "workspace":
            slug = str(value or "").strip()
            row.owner_workspace_id = resolve_owner_workspace(
                db, user, slug or None, what="객체", code_value=code("OBJECTS", 17)
            )
        else:
            key = field_name.split(".", 1)[-1]
            row.properties = patched_properties(defs, row.properties, {key: value})


def writes_unique(object_type: ObjectType, defs: list[PropertyDef], field_name: str) -> bool:
    """이 칸을 고치면 식별자 · 유일 값의 겹침을 볼 일이 생기나 — 유일 칸이거나, 범위가 부서인
    타입의 부서 옮기기(옮겨 갈 부서에서 식별자 · 유일 값을 다시 본다)."""
    if field_name == "workspace":
        return object_type.key_scope == "workspace" and keylock.guarded(object_type, defs)
    if field_name in FIXED_FIELDS:
        return False
    key = field_name.split(".", 1)[-1]
    return any(one.key == key and one.unique for one in defs)


def ids_of(raw: list[uuid.UUID]) -> list[uuid.UUID]:
    """같은 것을 두 번 골라도 한 번만. 순서는 고른 차례 그대로."""
    seen: set[uuid.UUID] = set()
    out: list[uuid.UUID] = []
    for one in raw:
        if one not in seen:
            seen.add(one)
            out.append(one)
    return out


def selectable(object_type: ObjectType, defs: list[PropertyDef]) -> list[dict[str, str]]:
    """고를 수 있는 칸 — 고정 칸과 속성. **파일 칸과 긴 글은 뺀다**: 여럿에게 같은
    긴 글을 넣는 일은 없고, 파일은 한 건씩 올린다."""
    out = [{"field": key, "label": label} for key, label in FIXED_FIELDS.items()]
    out.extend(
        {"field": f"properties.{one.key}", "label": one.label}
        for one in defs
        if one.data_type not in ("file", "text_long", "document")
    )
    return out


def rows_for(db: Session, ids: list[uuid.UUID]) -> list[ObjectInstance]:
    return list(
        db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(ids), ObjectInstance.deleted_at.is_(None)
            )
        )
    )


# --- 묶음으로 기록하고 묶음으로 되돌리기 ----------------------------------------------
#
# 한 번에 수백 건을 바꾸는 길이 있는데 되돌리는 길이 한 건씩뿐이면, 실수 한 번은
# 사실상 되돌릴 수 없다(그것을 수백 번 하는 사람은 없다). 그래서 같이 바뀐 것을 한
# 묶음으로 기록하고, 그 묶음을 **계획 먼저** 되돌린다.
#
# **그 뒤에 누가 또 고친 행은 덮어쓰지 않는다.** 묶음이 넣은 값이 아직 그대로인 행만
# 되돌린다 — 아니면 되돌리기가 남의 새 작업을 지운다. 건너뛴 행은 이유를 적는다.


def raw_value(row: ObjectInstance, field_name: str) -> Any:
    """칸 하나의 **저장된 모양 그대로의** 값. 되돌릴 때 비교하고 그대로 넣는다."""
    if field_name == "status":
        return row.status
    if field_name == "description":
        return row.description
    if field_name == "workspace":
        return str(row.owner_workspace_id) if row.owner_workspace_id else None
    return (row.properties or {}).get(field_name.split(".", 1)[-1])


def state_of(row: ObjectInstance) -> dict[str, Any]:
    """감사 diff 가 보는 모양 — 고치는 길 모두와 같은 한 벌(`audit_state`)."""
    return audit_state(row)


def record(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    rows: list[ObjectInstance],
    before_state: dict[uuid.UUID, dict[str, Any]],
    before_raw: dict[uuid.UUID, Any],
    changed: set[uuid.UUID],
    field_name: str,
    field_label: str,
    batch_id: uuid.UUID,
    reason: str,
    sink: audit.Batch | None = None,
) -> None:
    """바뀐 행마다 기록 하나 — **같은 묶음 번호를 달고.**

    한 줄로 뭉뚱그리면 그 객체의 이력에서 이 변경이 사라지고, 지켜보는 사람에게도
    안 간다. 커밋은 부르는 쪽이 한다.

    `sink`(`audit.Batch`)를 주면 기록을 거기 모은다(넣는 것은 부르는 쪽의 `write`) — 줄도
    알림도 같고 넣는 것만 COPY 한 문장이다. 검토함의 「지워진 것을 가리키는 칸」 이 수만 줄을
    이 기록으로 남긴다(`objects/review.py`). 묶음 표식의 모양은 여기 한 벌이다 — 복원이 그것을
    읽는다. `size` 는 `changed` 의 수다(나눠 부르면 전체를 넘긴다).
    """
    for row in rows:
        if row.id not in changed:
            continue
        # 화면에서 사람이 고른 묶음이다 — 고친 칸을 표시해 다음 적재가 비켜 가게 한다.
        humanedits.record(row, before_state[row.id], state_of(row))
        entry: dict[str, Any] = {
            "action": "object.update",
            "actor": user,
            "target_table": "objects",
            "target_id": row.id,
            "target_label": f"{object_type.slug}:{row.label}",
            "workspace_id": row.owner_workspace_id,
            "changes": {
                **audit.diff(before_state[row.id], state_of(row)),
                BATCH_KEY: {
                    "id": str(batch_id),
                    "field": field_name,
                    "field_label": field_label,
                    "before": before_raw[row.id],
                    "after": raw_value(row, field_name),
                    "size": len(changed),
                },
            },
            "reason": reason,
        }
        if sink is not None:
            sink.record(**entry)
        else:
            audit.record(db, **entry)


def batch_entries(db: Session, batch_id: uuid.UUID) -> list[AuditEntry]:
    """이 묶음의 기록 — 행마다 하나, 넣은 차례대로."""
    found = db.scalars(
        select(AuditEntry)
        .where(
            AuditEntry.target_table == "objects",
            AuditEntry.changes[BATCH_KEY]["id"].astext == str(batch_id),
        )
        .order_by(AuditEntry.seq.asc())
    )
    seen: set[uuid.UUID] = set()
    out: list[AuditEntry] = []
    for entry in found:
        if entry.target_id is None or entry.target_id in seen:
            continue
        seen.add(entry.target_id)
        out.append(entry)
    return out


@dataclass
class UndoPlan:
    field_name: str
    plan: EditPlan
    inputs: dict[uuid.UUID, Any] = field(default_factory=dict)
    """행마다 넣을 값 — `_one`·`apply_to` 가 받는 모양(부서는 슬러그)."""


def _raw_shown(db: Session, field_name: str, value: Any) -> str:
    if field_name == "workspace":
        return _slug_of(db, uuid.UUID(value) if value else None)
    return _shown(value)


def undo_plan(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    entries: list[AuditEntry],
    rows: list[ObjectInstance],
) -> UndoPlan:
    """무엇이 그때 값으로 돌아가나. **아무것도 안 바꾼다.**"""
    if not entries:
        raise NotFound(
            code("OBJECTS", 84),
            "그 묶음을 찾을 수 없습니다 — 일괄 수정으로 바꾼 기록이 아닙니다.",
        )
    meta = entries[0].changes.get(BATCH_KEY) or {}
    field_name = str(meta.get("field") or "")
    if field_name not in FIXED_FIELDS:
        # 못 보는 칸(열람 제한, ADR 0112)은 되돌리지 못한다 — 일괄 수정 계획과 같다.
        # 되돌리기도 그 칸을 다시 쓰고, 계획의 줄이 지금 값 · 그때 값을 연다. 안 막던 때는
        # 그 칸을 못 보는 부서 관리자가 객체 이력의 묶음 번호로 가린 단가를 보고 그때
        # 값으로 덮어썼다(2026-12-19 점검).
        viewlimits.require_writable(user, object_type.id, [field_name.split(".", 1)[-1]])
    defs = properties_of(db, object_type.id)
    try:
        label = _field_label(object_type, defs, field_name)
    except AppError as caught:
        # 그 사이 속성 정의를 지웠다. 정의가 없는 칸에 값을 되살리면 어느 화면에도 안
        # 나오는 값이 된다.
        raise Conflict(
            code("OBJECTS", 85),
            f"「{meta.get('field_label') or field_name}」 칸이 지금은 정의에 없어 "
            "되돌릴 수 없습니다.",
        ) from caught

    undo = UndoPlan(field_name=field_name, plan=EditPlan(field_label=label))
    by_id = {row.id: row for row in rows}
    for entry in entries:
        target = entry.target_id
        if target is None:  # pragma: no cover - batch_entries 가 거른다
            continue
        row = by_id.get(target)
        if row is None:
            # 볼 수 없는 부서의 것일 수 있다 — **이름을 안 싣는다**(기록의 이름표를
            # 그대로 내보내면 못 보는 사람에게 남의 객체 이름이 샌다).
            undo.plan.rows.append(
                RowPlan(
                    id=target,
                    label="(없음)",
                    action="error",
                    message="찾을 수 없습니다 — 지워졌거나 볼 수 없는 부서의 것입니다.",
                )
            )
            continue
        refused = _refusal(db, user, row)
        if refused is not None:
            # **고칠 수 없는 줄에는 값을 싣지 않는다** — 일괄 수정 계획과 같다. 「그대로」 ·
            # 「그 뒤에 다시 바뀜」 줄이 권한을 보기 전에 지금 값 · 그때 값을 실어, 객체를
            # 볼 수만 있는 사람도 계획을 직접 부르면 받았다(2026-12-19 점검).
            undo.plan.rows.append(refused)
            continue
        one = entry.changes.get(BATCH_KEY) or {}
        was, put, now = one.get("before"), one.get("after"), raw_value(row, field_name)
        if now == was:
            shown = _raw_shown(db, field_name, now)
            undo.plan.rows.append(
                RowPlan(
                    id=row.id, label=row.label, action="unchanged", before=shown, after=shown
                )
            )
            continue
        if now != put:
            undo.plan.rows.append(
                RowPlan(
                    id=row.id,
                    label=row.label,
                    action="error",
                    before=_raw_shown(db, field_name, now),
                    after=_raw_shown(db, field_name, was),
                    message="그 뒤에 다시 바뀌었습니다 — 지금 값을 덮어쓰지 않습니다.",
                )
            )
            continue
        value: Any = was
        if field_name == "workspace":
            value = _slug_of(db, uuid.UUID(was)) if was else ""
            if was and value == "(지워진 부서)":
                undo.plan.rows.append(
                    RowPlan(
                        id=row.id,
                        label=row.label,
                        action="error",
                        message="그때의 부서가 지워져 되돌릴 수 없습니다.",
                    )
                )
                continue
        # **저장과 같은 검증을 거친다** — 그 사이 규칙이 생겼거나 가리키던 것이
        # 지워졌으면 그 행만 막고 이유를 말한다.
        undo.inputs[row.id] = value
        undo.plan.rows.append(
            _one(db, user, object_type, defs, row, field_name, value, checked=True)
        )
    return undo


def apply_undo(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    rows: list[ObjectInstance],
    undo: UndoPlan,
) -> None:
    """계획에서 `change` 인 행만 그때 값으로. 커밋은 부르는 쪽이."""
    by_id = {row.id: row for row in rows}
    for one in undo.plan.rows:
        row = by_id.get(one.id)
        if one.action != "change" or row is None:
            continue
        apply_to(
            db,
            user,
            object_type,
            field_name=undo.field_name,
            value=undo.inputs[one.id],
            rows=[row],
            planned=EditPlan(rows=[one]),
        )


# --- 여러 건 삭제 ---------------------------------------------------------------
#
# 「속성 변경」 옆에 있어야 하는 짝이다. 고른 것을 한 번에 고칠 수 있는데 지우는 것만 한 건씩
# 열어야 하면, 사람은 목록을 앞에 두고 창을 스무 번 연다.
#
# **무엇을 못 지우는지 먼저 말한다.** 가리키는 것이 있는 객체는 그대로 못 지운다(그 참조가
# 화면에서 빈 칸이 된다) — 행마다 이유를 적고, 나머지만 지운다. 전부 아니면 무로 두지 않는
# 이유: 스무 개 중 하나가 걸렸다고 열아홉을 못 지우면 사람은 그 하나를 찾아 빼고 다시 고른다.


@dataclass
class DeletePlan:
    rows: list[RowPlan] = field(default_factory=list)
    applied: bool = False
    mode: str = "block"
    """`block` — 가리키는 것이 있으면 그 행은 거절.
    `detach` — 참조를 비우고 관계를 끊고 지움."""

    @property
    def counts(self) -> dict[str, int]:
        out = {"delete": 0, "error": 0}
        for one in self.rows:
            out[one.action] = out.get(one.action, 0) + 1
        return out

    @property
    def ok(self) -> bool:
        return any(one.action == "delete" for one in self.rows)


def delete_plan(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    ids: list[uuid.UUID],
    rows: list[ObjectInstance],
    mode: str,
) -> DeletePlan:
    """무엇이 지워지고 무엇이 왜 안 지워지나. **아무것도 안 지운다.**"""
    from app.modules.objects import lifecycle

    if len(ids) > MAX_ROWS:
        raise AppError(
            code("OBJECTS", 54),
            f"한 번에 {MAX_ROWS}건까지입니다. 그보다 많으면 파일로 넣는 편이 낫습니다.",
            status=422,
        )
    found = DeletePlan(mode=mode)
    by_id = {row.id: row for row in rows}
    for object_id in ids:
        row = by_id.get(object_id)
        if row is None:
            found.rows.append(
                RowPlan(
                    id=object_id,
                    label="(없음)",
                    action="error",
                    message="찾을 수 없습니다 — 지워졌거나 볼 수 없는 부서의 것입니다.",
                )
            )
            continue
        try:
            require_owner_edit(
                db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 17)
            )
        except AppError as caught:
            found.rows.append(
                RowPlan(id=row.id, label=row.label, action="error", message=caught.message)
            )
            continue
        refs = lifecycle.references_of(db, user, row, object_type)
        if refs.total and mode != "detach":
            found.rows.append(
                RowPlan(
                    id=row.id,
                    label=row.label,
                    action="error",
                    message=f"가리키는 것이 {refs.total}개 있습니다 — 「참조를 비우고 삭제」 "
                    "를 선택하거나 먼저 해제하세요.",
                )
            )
            continue
        found.rows.append(
            RowPlan(
                id=row.id,
                label=row.label,
                action="delete",
                before=f"가리키는 것 {refs.total}개" if refs.total else "",
                message="참조를 비우고 지웁니다." if refs.total else "",
            )
        )
    return found


def apply_delete(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    rows: list[ObjectInstance],
    planned: DeletePlan,
) -> None:
    """계획에서 `delete` 인 것만. **한 건씩 지우는 길과 같은 함수를 쓴다** — 규칙을 두 벌로
    적으면 「목록에서 지운 것」 과 「상세에서 지운 것」 이 달라진다.

    한 건씩 커밋한다. 계획을 세운 뒤 누가 참조를 걸었으면 그 행만 거절되고(`error` 로 바뀐다)
    나머지는 지워진다 — 스무 개 중 하나 때문에 열아홉을 되돌리면 사람은 그 하나를 찾아 빼고
    처음부터 다시 고른다.
    """
    from app.modules.objects import lifecycle

    by_id = {row.id: row for row in rows}
    for planned_row in planned.rows:
        if planned_row.action != "delete":
            continue
        row = by_id.get(planned_row.id)
        if row is None:
            planned_row.action = "error"
            planned_row.message = "그 사이에 사라졌습니다."
            continue
        try:
            if planned.mode == "detach":
                lifecycle.delete_detaching(db, user, row, object_type)
            else:
                lifecycle.delete_blocking(db, user, row, object_type)
        except AppError as caught:
            # 계획과 적용 사이에 누가 참조를 걸었다 — 그 행만 남기고 나머지는 지운다.
            db.rollback()
            planned_row.action = "error"
            planned_row.message = caught.message
            job_path = (caught.details or {}).get("job_path")
            planned_row.job_path = str(job_path) if job_path else None
