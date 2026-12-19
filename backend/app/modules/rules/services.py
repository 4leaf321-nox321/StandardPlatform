"""데이터 규칙 — 저장 · 미리 보기 · 보는 사람의 눈으로 다시 세기(ADR 0120).

## 하나의 문장, 두 눈

규칙의 위반 목록은 **그 타입의 목록에 그 조건을 건 것**이다(`statement`). 같은 함수가 두 눈으로
짓는다.

- **눈 없음**(`viewer=None`) — 밤 확인(`check.py`). 걸음이 보는 사람으로 거르지 않는다(지표 ·
  밤 그래프 계산과 같다). 규칙의 뜻이 보는 사람마다 달라지면 「위반 12건」 이 사람마다 다른
  말이 된다.
- **보는 사람의 눈**(`viewer=user`) — 미리 보기와 다시 세기. 목록 경로
  (`objects.routes._filtered`)와 같은 차례(범위 → 볼 수 있는 객체 → 못 보는 칸 거절 → 조건)라
  수가 목록과 어긋나지 않는다.

## 누구에게 그대로 보이나

전부를 보고 미리 만든 것(밤 확인의 위반)을 그대로 보여도 되는 사람은 `sees_everything` 이다
(AGENTS.md). 아닌 사람에게는 **적어 둔 위반 가운데 그 사람의 눈으로도 맞는 것만** 센다 — id 로
좁힌 질의라 빠르다. 지난 확인 · 확인 기록의 수도, 「그 이상」 표시도 그 사람의 수다
(`own_counts` · `violations`) — 밤 확인의 수는 그 사람이 못 보는 객체 · 칸까지 센 것이라,
그대로 두면 자기 수와의 차이로 못 보는 것을 셀 수 있다. 밤의 전체 수가 상한(`HITS_MAX`)을
넘었는지에 따라 서는 것(「새로」 를 못 셈 · 넘었다 내려온 확인의 말)도 그 사람에게는 싣지
않는다. 그 사람이 못 보는 칸을 쓰는 규칙은 그 사람에게 없다(`absent_for` — 목록에서 빠지고 직접
물으면 404).

**남는 한 비트** — 그 사람의 수는 적어 둔 위반(최근 수정된 `HITS_MAX` 개) 가운데에서 센다.
전체가 상한을 넘으면 그 사람이 못 보는 위반이 더 최근일 때 그 사람의 위반이 적어 둔 것에서
밀려나, 수가 「목록에서 보기」 보다 작아진다 — 「전체가 상한을 넘었다」 는 한 비트다. 걸음
너머의 값을 이렇게 떠보려면 자기 부서 객체 `HITS_MAX` 개를 그 값에 걸어야 하고 확인 한 번에 한
비트다. 닫으려면 넘은 규칙을 그 사람의 눈으로 처음부터 세야 하는데, 2천만 건 타입에서 수십 초라
목록 · 상세에서 하지 않는다(ADR 0120 §5 의 「적어 둔 것 가운데에서」).

## AI 의 저장 — 미리 본 그 내용에만

토큰(AI · 스크립트)의 저장은 `confirm` 이 있어야 한다 — 같은 내용으로 미리 본 표시다(내용의
지문 · 사람 · 24시간을 서버 비밀값으로 서명). 대화에서 사람이 미리 보기를 보고 「좋다」 고 한
뒤에 AI 가 넣는다(ADR 0100 의 틀). 서버는 「사람이 말했다」 를 알 수 없어 **본 그 내용에만**
묶는다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import Select, delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.objects import conditions, paths
from app.modules.objects import scope as scopes
from app.modules.objects.models import ObjectInstance
from app.modules.objects.schemas import ConditionOut, ObjectRuleWarningOut
from app.modules.ontology.models import ObjectType
from app.modules.rules.models import (
    DataRule,
    DataRuleHit,
    DataRuleRun,
    DataRuleWatch,
)
from app.modules.rules.schemas import (
    DataRuleIn,
    DataRuleOut,
    DataRulePatch,
    DataRulePreviewOut,
    DataRuleRunOut,
    RuleObjectOut,
)
from app.modules.workspaces.models import Workspace
from app.shared import audit, extensions, querycap, viewlimits
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.permissions import (
    is_any_manager,
    my_workspace_ids,
    require_owner_edit,
    resolve_owner_workspace,
    sees_every_department,
    sees_everything,
    visible_owner_clause,
)

log = logging.getLogger(__name__)

#: 규칙마다 적어 두는 위반 객체 — 「새로 선 것」 을 가리고, 보는 사람의 눈으로 다시 셀 때 이
#: 안에서만 센다. 넘으면 수는 「그 이상」 이고 「목록에서 보기」 가 나머지를 맡는다.
HITS_MAX = 5_000
#: 미리 보기 · 상세가 싣는 객체 수.
SAMPLE = 20
DETAIL_OBJECTS = 200
#: `confirm` 이 사는 시간 — 사람이 대화에서 답할 때까지.
CONFIRM_SECONDS = 24 * 3600
#: 추이로 싣는 최근 확인 수.
TREND = 30
#: 객체 하나에 그 타입의 규칙을 다 걸어 보는 시간 — 저장 때 경고 · 객체 상세의 위반(2단계).
#: 저장 응답을 붙드는 일이라 짧게 두고, 넘긴 규칙은 밤 확인에 맡긴다.
OBJECT_CHECK_SECONDS = 0.5

SIGNS = {
    "eq": "=",
    "ne": "≠",
    "gt": ">",
    "gte": "≥",
    "lt": "<",
    "lte": "≤",
    "in": "∈",
    "contains": "∋",
    "starts": "^",
    "empty": "= ∅",
    "notempty": "≠ ∅",
    "under": "⊆",
    "above": "⊇",
    "count_eq": "개수 =",
    "count_gte": "개수 ≥",
    "count_lte": "개수 ≤",
}


def refuse(number: int, message: str, status: int = 422) -> AppError:
    return AppError(code("RULES", number), message, status=status)


# ── 문장 ────────────────────────────────────────────────────────────────────────────────


def conds_of(raw: Sequence[Any]) -> list[conditions.Condition]:
    return [conditions.of(one) for one in raw]


def statement(
    db: Session,
    rule_type: ObjectType,
    workspace_id: uuid.UUID | None,
    conds: list[conditions.Condition],
    *,
    viewer: User | None,
    columns: Sequence[Any] = (ObjectInstance.id,),
) -> Select[Any]:
    """그 타입의 목록에 조건을 건 것 — 위반 목록. 부서 규칙이면 그 부서가 가진 객체만.

    조건이 못 서면(없는 칸 · 그 칸에 못 거는 연산 · 그 사람이 못 보는 칸) 여기서 `AppError`."""
    scope = scopes.as_scope(db, rule_type)
    if viewer is not None:
        scope = scope.for_viewer(viewer)
        viewlimits.require_readable(viewer, scope.type_ids, [one.field for one in conds])
    stmt = select(*columns).where(scope.clause(), ObjectInstance.deleted_at.is_(None))
    if viewer is not None:
        stmt = stmt.where(visible_owner_clause(viewer, ObjectInstance.owner_workspace_id))
    if workspace_id is not None:
        stmt = stmt.where(ObjectInstance.owner_workspace_id == workspace_id)
    found: Select[Any] = conditions.apply(
        stmt, scope.defs, conds, paths.Resolver(db, scope, viewer=viewer)
    )
    return found


def materialized(stmt: Select[Any]) -> Any:
    """맞는 것을 **먼저 다 거른다**(`MATERIALIZED` CTE) — 그 위에서 최근 수정 순으로 줄 세운다.

    「최근 수정 순 앞 N개」 를 한 질의로 물으면 계획기는 `updated_at` 색인을 거꾸로 걸으며
    하나씩 거르는 길을 고른다. 위반이 드물면(규칙의 보통 상태) 그 길은 타입 전부를 걷는다 —
    2천만 건 타입에서 날짜만 거른 규칙이 25초, 날짜 + 한 걸음이 60초를 넘었다(실측, ADR
    0120). 먼저 거르면 날짜 칸 색인(ADR 0084)을 타서 거의 바로 끝난다. 위반이 많으면 어차피
    다 세야 한다(`count(*) OVER ()`)."""
    return stmt.cte("rule_hits").prefix_with("MATERIALIZED")


def summary(db: Session, rule_type: ObjectType, raw: Sequence[Any]) -> str:
    """조건을 사람의 말로 — 「단계 = 양산 · out.bom.stage = 단종」. 이어진 것 너머는 주소
    그대로."""
    labels = {one.key: one.label for one in scopes.as_scope(db, rule_type).defs}
    labels.update({"label": "이름", "key": "식별자", "status": "상태", "id": "자신"})
    plain: list[str] = []
    groups: dict[int, list[str]] = {}
    for one in conds_of(raw):
        sign = SIGNS.get(one.op, one.op)
        value = "" if one.op in ("empty", "notempty") else f" {one.value}"
        text = f"{labels.get(one.field, one.field)} {sign}{value}"
        if one.edge:
            text = f"[같은 선 {one.edge}] {text}"
        (groups.setdefault(one.exclude, []) if one.exclude else plain).append(text)
    parts = plain + [f"제외({' 이고 '.join(items)})" for _, items in sorted(groups.items())]
    return " · ".join(parts)


def list_url(rule_type: ObjectType, raw: Sequence[Any]) -> str:
    return f"/o/{rule_type.slug}?{urlencode(conditions.to_query(conds_of(raw)))}"


def _type(db: Session, slug: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None or found.kind_class == "system":
        raise NotFound(code("RULES", 1), f"규칙을 걸 수 있는 타입이 아닙니다: {slug}")
    return found


def _clean_conditions(raw: Sequence[ConditionOut]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for one in raw:
        item: dict[str, Any] = {"field": one.field, "op": one.op, "value": one.value}
        if one.exclude:
            item["exclude"] = one.exclude
        if one.edge:
            item["edge"] = one.edge
        out.append(item)
    if not any(not one.get("exclude") for one in out):
        raise refuse(
            2,
            "제외 조건만으로는 규칙이 되지 않습니다 — 「이 조건에 맞으면 위반」 인 조건이 "
            "하나 있어야 합니다.",
        )
    return out


# ── 저장 · 미리 보기 ────────────────────────────────────────────────────────────────────


@dataclass
class Draft:
    """저장할 내용 — 미리 보기와 저장이 같은 것을 본다."""

    rule_type: ObjectType
    workspace: Workspace | None
    name: str
    basis: str
    severity: str
    conditions: list[dict[str, Any]]


def draft(db: Session, user: User, payload: DataRuleIn) -> Draft:
    """권한 · 조건을 지금 검사한다 — 저장은 됐는데 밤에 깨지는 규칙은 아무도 못 고친다.
    전사는 시스템 관리자, 부서는 그 부서 관리자(저장된 뷰와 같은 규칙)."""
    rule_type = _type(db, payload.type_slug)
    workspace_id = resolve_owner_workspace(
        db, user, payload.workspace_slug, what="데이터 규칙", code_value=code("RULES", 3)
    )
    raw = _clean_conditions(payload.conditions)
    # 만드는 사람의 눈으로 지어 본다 — 없는 칸 · 못 거는 연산 · 못 보는 칸이 여기서 걸린다.
    statement(db, rule_type, workspace_id, conds_of(raw), viewer=user)
    return Draft(
        rule_type=rule_type,
        workspace=db.get(Workspace, workspace_id) if workspace_id else None,
        name=payload.name.strip(),
        basis=payload.basis.strip(),
        severity=payload.severity,
        conditions=raw,
    )


def _digest(user: User, found: Draft) -> str:
    body = json.dumps(
        {
            "user": str(user.id),
            "type": found.rule_type.slug,
            "workspace": found.workspace.slug if found.workspace else None,
            "name": found.name,
            "basis": found.basis,
            "severity": found.severity,
            "conditions": found.conditions,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _sign(text: str) -> str:
    secret = get_settings().jwt_secret.encode()
    return hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()


def confirm_for(user: User, found: Draft, *, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + CONFIRM_SECONDS)
    return f"{expires}.{_sign(f'{expires}.{_digest(user, found)}')}"


def check_confirm(user: User, found: Draft, token: str, *, now: float | None = None) -> None:
    """미리 본 그 내용 · 그 사람 · 24시간 안인가 — 아니면 거절(무엇이 다른지는 말하지 않는다 —
    다시 미리 보면 된다)."""
    expires_text, _, signature = token.partition(".")
    if not expires_text.isdigit() or not signature:
        raise refuse(
            5, "저장 표시(confirm)의 모양이 아닙니다 — 미리 보기가 준 것을 그대로 보내세요."
        )
    if int(expires_text) < (now if now is not None else time.time()):
        raise refuse(
            6, "미리 본 지 24시간이 지났습니다 — 다시 미리 보고 사람에게 확인받으세요."
        )
    wanted = _sign(f"{expires_text}.{_digest(user, found)}")
    if not hmac.compare_digest(wanted, signature):
        raise refuse(
            7,
            "미리 본 것과 다릅니다 — 다시 미리 보고 그 내용을 사람에게 확인받은 뒤 "
            "저장하세요.",
        )


def preview(db: Session, user: User, found: Draft) -> DataRulePreviewOut:
    """지금 몇 건이 걸리나 — 그 사람의 눈, 목록과 같은 시간 상한(부르는 쪽이
    `querycap.cap`)."""
    workspace_id = found.workspace.id if found.workspace else None
    conds = conds_of(found.conditions)
    hits = materialized(
        statement(
            db,
            found.rule_type,
            workspace_id,
            conds,
            viewer=user,
            columns=(ObjectInstance.id, ObjectInstance.label, ObjectInstance.updated_at),
        )
    )
    # 수와 앞 몇 개를 한 번 걸러 함께 — 둘로 물으면 같은 것을 두 번 거른다.
    sample_stmt = (
        select(hits.c.id, hits.c.label, func.count().over())
        .order_by(hits.c.updated_at.desc(), hits.c.id)
        .limit(SAMPLE)
    )
    scope_stmt = statement(db, found.rule_type, workspace_id, [], viewer=user)
    found_rows = _within(db, lambda: list(db.execute(sample_stmt).all()))
    rows = found_rows or []
    matching = None if found_rows is None else (int(rows[0][2]) if rows else 0)
    total_objects = _counted(db, select(func.count()).select_from(scope_stmt.subquery()))
    notes: list[str] = []
    if matching is None:
        notes.append(
            f"지금 맞는 객체를 {get_settings().read_query_seconds:g}초 안에 다 세지 "
            "못했습니다 — 저장하면 밤 확인이 더 오래 셉니다. 범위를 좁히는 조건을 추가하면 "
            "미리 볼 수 있습니다."
        )
    elif matching == 0:
        notes.append(
            "지금 맞는 객체가 없습니다 — 조건이 맞는지 먼저 확인하세요(앞으로 생길 위반을 "
            "지키는 규칙이면 그대로 둡니다)."
        )
    elif total_objects is not None and total_objects and matching * 2 > total_objects:
        notes.append(
            f"범위의 절반이 넘게({matching:,}/{total_objects:,}) 맞습니다 — 조건이 거꾸로가 "
            "아닌지 먼저 확인하세요. 규칙은 「맞으면 위반」 입니다."
        )
    scope = (
        f"{found.workspace.name} 부서가 가진 객체" if found.workspace else "전사(모든 객체)"
    )
    return DataRulePreviewOut(
        type_slug=found.rule_type.slug,
        type_label=found.rule_type.label,
        name=found.name,
        basis=found.basis,
        severity=found.severity,
        workspace_slug=found.workspace.slug if found.workspace else None,
        scope=scope,
        conditions=[ConditionOut(**one) for one in found.conditions],
        summary=summary(db, found.rule_type, found.conditions),
        matching=matching,
        sample=[
            RuleObjectOut(id=one.id, type_slug=found.rule_type.slug, label=one.label)
            for one in rows
        ],
        total_objects=total_objects,
        notes=notes,
        confirm=confirm_for(user, found),
        list_url=list_url(found.rule_type, found.conditions),
    )


def _within[T](db: Session, run: Callable[[], T]) -> T | None:
    """읽기 시간 상한 안에 끝나면 그 값, 끊기면 None — 세이브포인트라 트랜잭션은 이어진다.
    큰 타입(2천만 건)을 통째로 훑는 조건은 60초를 넘을 수 있다(실측) — 미리 보기가 오류로
    끝나면 무엇을 저장하는지도 못 보인다."""
    try:
        with db.begin_nested():
            return run()
    except DBAPIError as caught:
        if querycap.cancelled(caught):
            return None
        raise


def _counted(db: Session, stmt: Select[Any]) -> int | None:
    found = _within(db, lambda: db.scalar(stmt))
    return None if found is None else int(found or 0)


def _same_name(db: Session, found: Draft, *, skip: uuid.UUID | None = None) -> None:
    workspace_id = found.workspace.id if found.workspace else None
    stmt = select(DataRule.id).where(
        DataRule.type_id == found.rule_type.id,
        DataRule.name == found.name,
        DataRule.workspace_id.is_(None)
        if workspace_id is None
        else DataRule.workspace_id == workspace_id,
    )
    if skip is not None:
        stmt = stmt.where(DataRule.id != skip)
    if db.scalar(stmt) is not None:
        raise Conflict(
            code("RULES", 4),
            f"같은 범위에 같은 이름의 데이터 규칙이 이미 있습니다: {found.name} — 다른 "
            "이름으로 저장하거나 있는 것을 수정하세요.",
        )


def create(db: Session, user: User, found: Draft, *, via: str) -> DataRule:
    """저장한다 — 만든 사람은 처음부터 알림을 받는다. 확인은 부르는 쪽이 작업으로 넣는다."""
    _same_name(db, found)
    row = DataRule(
        type_id=found.rule_type.id,
        workspace_id=found.workspace.id if found.workspace else None,
        name=found.name,
        basis=found.basis,
        severity=found.severity,
        conditions=found.conditions,
        via=via,
        created_by_id=user.id,
        rebaseline=True,
    )
    db.add(row)
    db.flush()
    db.add(DataRuleWatch(rule_id=row.id, user_id=user.id))
    audit.record(
        db,
        action="data_rule.create",
        actor=user,
        target_table="data_rules",
        target_id=row.id,
        target_label=f"{found.rule_type.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"conditions": row.conditions, "via": via, "severity": row.severity},
    )
    return row


def get(db: Session, user: User, rule_id: uuid.UUID) -> DataRule:
    row = db.get(DataRule, rule_id)
    if row is None or not listable(db, user, row) or absent_for(db, user, row):
        raise NotFound(code("RULES", 8), "그 데이터 규칙이 없습니다.")
    return row


def can_edit(db: Session, user: User, row: DataRule) -> bool:
    if user.is_system_admin:
        return True
    if row.workspace_id is None:
        return False
    try:
        require_owner_edit(
            db, user, row.workspace_id, what="데이터 규칙", code_value=code("RULES", 9)
        )
    except AppError:
        return False
    return True


def require_edit(db: Session, user: User, row: DataRule, what: str) -> None:
    if not can_edit(db, user, row):
        scope = "전사 규칙은 시스템 관리자가" if row.workspace_id is None else "부서 관리자가"
        raise Forbidden(
            code("RULES", 9), f"이 데이터 규칙을 {what}할 수 없습니다 — {scope} 합니다."
        )


def update_rule(db: Session, user: User, row: DataRule, payload: DataRulePatch) -> bool:
    """수정 — 조건을 바꾸면 다음 확인이 기준선이다(돌아온 값이 True 면 부르는 쪽이 확인을
    넣는다). 끄면 적어 둔 위반을 지운다(끈 규칙의 위반이 객체 화면에 남지 않게), 다시 켜면
    기준선부터."""
    require_edit(db, user, row, "수정")
    rule_type = db.get(ObjectType, row.type_id)
    assert rule_type is not None
    changes: dict[str, Any] = {}
    check = False
    if payload.name is not None and payload.name.strip() != row.name:
        found = Draft(
            rule_type,
            db.get(Workspace, row.workspace_id) if row.workspace_id else None,
            payload.name.strip(),
            row.basis,
            row.severity,
            row.conditions,
        )
        _same_name(db, found, skip=row.id)
        changes["name"] = {"from": row.name, "to": found.name}
        row.name = found.name
    if payload.basis is not None and payload.basis.strip() != row.basis:
        changes["basis"] = True
        row.basis = payload.basis.strip()
    if payload.severity is not None and payload.severity != row.severity:
        changes["severity"] = {"from": row.severity, "to": payload.severity}
        row.severity = payload.severity
    if payload.conditions is not None:
        raw = _clean_conditions(payload.conditions)
        if raw != row.conditions:
            statement(db, rule_type, row.workspace_id, conds_of(raw), viewer=user)
            changes["conditions"] = {"from": row.conditions, "to": raw}
            row.conditions = raw
            row.rebaseline = True
            check = row.is_active
    if payload.is_active is not None and payload.is_active != row.is_active:
        changes["is_active"] = payload.is_active
        row.is_active = payload.is_active
        row.rebaseline = True
        if not payload.is_active:
            db.execute(delete(DataRuleHit).where(DataRuleHit.rule_id == row.id))
        check = payload.is_active
    if changes:
        audit.record(
            db,
            action="data_rule.update",
            actor=user,
            target_table="data_rules",
            target_id=row.id,
            target_label=f"{rule_type.slug}:{row.name}",
            workspace_id=row.workspace_id,
            changes=changes,
        )
    return check


def delete_rule(db: Session, user: User, row: DataRule) -> None:
    """진짜로 지운다 — 규칙은 데이터가 아니라 조건이다(저장된 뷰와 같다). 추이도 함께 간다."""
    require_edit(db, user, row, "삭제")
    rule_type = db.get(ObjectType, row.type_id)
    audit.record(
        db,
        action="data_rule.delete",
        actor=user,
        target_table="data_rules",
        target_id=row.id,
        target_label=f"{rule_type.slug if rule_type else '?'}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"conditions": row.conditions},
    )
    db.delete(row)


def set_watch(db: Session, user: User, row: DataRule, on: bool) -> None:
    found = db.scalar(
        select(DataRuleWatch).where(
            DataRuleWatch.rule_id == row.id, DataRuleWatch.user_id == user.id
        )
    )
    if on and found is None:
        db.add(DataRuleWatch(rule_id=row.id, user_id=user.id))
    elif not on and found is not None:
        db.delete(found)


# ── 보는 사람의 눈 ──────────────────────────────────────────────────────────────────────


def listable(db: Session, user: User, row: DataRule) -> bool:
    """규칙의 이름 · 조건이 보이나 — 전사 규칙은 누구나, 부서 규칙은 그 부서를 보는 사람."""
    if row.workspace_id is None or sees_every_department(user):
        return True
    return row.workspace_id in set(my_workspace_ids(db, user))


def listable_clause(db: Session, user: User) -> Any:
    if sees_every_department(user):
        return DataRule.id.is_not(None)
    mine = my_workspace_ids(db, user)
    return DataRule.workspace_id.is_(None) | DataRule.workspace_id.in_(mine)


def readable(db: Session, user: User, row: DataRule, rule_type: ObjectType) -> bool:
    """그 사람의 눈으로 조건이 서나 — 못 보는 칸을 쓰는 규칙은 그 사람에게 없다."""
    try:
        statement(db, rule_type, row.workspace_id, conds_of(row.conditions), viewer=user)
    except AppError:
        return False
    return True


def absent_for(
    db: Session, user: User, row: DataRule, rule_type: ObjectType | None = None
) -> bool:
    """그 사람이 볼 수 없는 칸(열람 제한의 칸 규칙)을 조건에 쓰는 규칙인가 — **그 사람에게
    없다**: 목록에서 빠지고 직접 물으면 404(ADR 0120 §5, 지표 · 상태 흐름과 같다). 이름 · 조건
    값 · 말풀이만으로도 가린 칸의 값이 어디에 몰렸는지(「단가 > 100만」) 드러나고, 그 수는 가린
    칸으로 센 집계다(OBJECTS-0172 가 막는 것). 수만 비우고 내보이던 때는 그 셋과 지난 확인의
    수가 나갔다.

    가린 칸은 조건의 주소로 먼저 본다(`_uses_masked` — 그 타입의 칸과 걸음 끝의 칸). 그 밖에
    **밤의 눈으로는 서는데 그 사람의 눈으로는 안 서는 것**도 없다. 누구의 눈으로도 안 서는
    규칙(칸이 사라짐 — 「깨짐」)은 숨기지 않는다 — 고칠 사람이 보고 고치거나 지워야 한다. 다만
    깨졌어도 가린 칸을 쓰면 없다: 깨진 규칙도 이름 · 조건 값이 목록 · 상세에 나간다. 「밤의
    눈으로도 안 선다」 로만 가리던 때는 다른 조건 하나가 깨지면(없는 칸) 걸음 너머의 가린 칸
    조건(「부품 › 단가 > 100만」)이 그대로 나갔다(2026-12-19 점검)."""
    if sees_everything(user):
        return False
    if rule_type is None:
        rule_type = db.get(ObjectType, row.type_id)
        if rule_type is None:
            return False
    conds = conds_of(row.conditions)
    if _uses_masked(db, user, rule_type, conds):
        return True
    if readable(db, user, row, rule_type):
        return False
    try:
        statement(db, rule_type, row.workspace_id, conds, viewer=None)
    except AppError:
        return False
    return True


def _uses_masked(
    db: Session, user: User, rule_type: ObjectType, conds: list[conditions.Condition]
) -> bool:
    """조건이 그 사람이 볼 수 없는 칸(열람 제한의 칸 규칙)을 쓰나 — 그 타입의 칸과 **걸음 끝의
    칸**(`ref.part.price`)을 주소로 본다. 문장을 지어 보는 것이 아니라서 다른 조건이 못 서도
    (깨짐) 안다. 걸음의 상대가 인터페이스면 구현 타입 하나에서라도 가린 칸이다
    (`require_readable` 과 같다). 걸음 자체(참조 칸)는 보지 않는다 — 칸 규칙은 참조 칸에 걸지
    못한다(ADR 0112)."""
    limits = viewlimits.limits_of(user)
    if not limits.masked:
        return False
    scope = scopes.as_scope(db, rule_type)
    if limits.masked_in(scope.type_ids) & {one.field for one in conds}:
        return True
    resolver: paths.Resolver | None = None
    for one in conds:
        if not paths.is_path(one.field):
            continue
        if resolver is None:
            resolver = paths.Resolver(db, scope)
        try:
            chain = resolver.parse_chain(one.field)
        except AppError:
            continue  # 못 푸는 주소는 아무 칸도 가리키지 않는다 — 그 조건이 깨졌다
        target = chain.hop.target
        # 선의 칸(`~`)은 관계 속성이다 — 객체의 칸이 아니라 칸 규칙이 걸리지 않는다.
        if chain.edge or chain.field is None or target is None:
            continue
        if chain.field in limits.masked_in(target.type_ids):
            return True
    return False


def shown(db: Session, user: User, rows: Sequence[DataRule]) -> list[DataRule]:
    """그 사람에게 있는 규칙만(`absent_for`) — 전부를 보는 사람에게는 그대로."""
    if not rows or sees_everything(user):
        return list(rows)
    types = {
        one.id: one
        for one in db.scalars(
            select(ObjectType).where(ObjectType.id.in_({one.type_id for one in rows}))
        )
    }
    return [one for one in rows if not absent_for(db, user, one, types.get(one.type_id))]


def hit_ids(db: Session, rule_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(DataRuleHit.object_id)
            .join(ObjectInstance, ObjectInstance.id == DataRuleHit.object_id)
            .where(DataRuleHit.rule_id == rule_id, ObjectInstance.deleted_at.is_(None))
        )
    )


def recheck(
    db: Session,
    user: User,
    row: DataRule,
    rule_type: ObjectType,
    ids: Sequence[uuid.UUID],
) -> set[uuid.UUID] | None:
    """적어 둔 위반 가운데 **그 사람의 눈으로도 맞는 것** — 그 사람에게 없는 규칙이면 None.
    `sees_everything` 이면 다시 세지 않는다."""
    if sees_everything(user):
        return set(ids)
    try:
        stmt = statement(
            db, rule_type, row.workspace_id, conds_of(row.conditions), viewer=user
        )
    except AppError:
        return None
    if not ids:
        return set()
    return set(db.scalars(stmt.where(ObjectInstance.id.in_(list(ids)))))


def last_runs(db: Session, rule_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, DataRuleRun]:
    if not rule_ids:
        return {}
    latest = (
        select(DataRuleRun.rule_id, func.max(DataRuleRun.started_at).label("at"))
        .where(DataRuleRun.rule_id.in_(list(rule_ids)))
        .group_by(DataRuleRun.rule_id)
        .subquery()
    )
    found = db.scalars(
        select(DataRuleRun).join(
            latest,
            (latest.c.rule_id == DataRuleRun.rule_id)
            & (latest.c.at == DataRuleRun.started_at),
        )
    )
    return {one.rule_id: one for one in found}


def last_ok_totals(db: Session, rule_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
    """끝까지 센 마지막 확인의 위반 수 — 「시간 넘음」 · 「깨짐」 뒤에도 지난 수를 말한다."""
    if not rule_ids:
        return {}
    latest = (
        select(DataRuleRun.rule_id, func.max(DataRuleRun.started_at).label("at"))
        .where(DataRuleRun.rule_id.in_(list(rule_ids)), DataRuleRun.state == "ok")
        .group_by(DataRuleRun.rule_id)
        .subquery()
    )
    rows = db.execute(
        select(DataRuleRun.rule_id, DataRuleRun.total).join(
            latest,
            (latest.c.rule_id == DataRuleRun.rule_id)
            & (latest.c.at == DataRuleRun.started_at),
        )
    ).all()
    return {one.rule_id: int(one.total or 0) for one in rows}


def violations(
    db: Session, user: User, row: DataRule, rule_type: ObjectType, total: int | None
) -> tuple[int | None, bool, set[uuid.UUID] | None]:
    """(그 사람의 수, 수가 「그 이상」 인가, 그 사람에게 보이는 위반 id). 확인 전이면 수가
    None.

    전부를 보지 않는 사람의 「그 이상」 도 **그 사람의 수로** 정한다 — 다시 센 수가 적어 둔
    위반의 상한(`HITS_MAX`)에 닿았을 때만. 밤의 전체 수가 넘었는지로 정하면 하나도 못 보는
    사람에게 「0건 넘음」 이 나왔고, 그 사람이 못 보는 객체가 든 전체 수의 문턱을 아무 수고
    없이 알려 주었다(조건을 바꿔 가며 「지금 확인」 하면 걸음 너머의 값을 한 비트씩 떠볼 수
    있다 — 남는 길은 모듈 머리의 「남는 한 비트」). 그 사람의 수는 적어 둔 위반 가운데에서 센
    것이라, 그보다 많은지는 「목록에서 보기」(그 사람의 눈)가 센다."""
    if total is None:
        return None, False, None
    if sees_everything(user):
        return total, total > HITS_MAX, None
    seen = recheck(db, user, row, rule_type, hit_ids(db, row.id))
    if seen is None:
        return None, False, None
    return len(seen), len(seen) >= HITS_MAX, seen


def run_out(
    run: DataRuleRun, *, mine: tuple[int | None, int | None] | None = None
) -> DataRuleRunOut:
    """확인 한 번. `mine` 을 주면(전부를 보지 않는 사람) 수는 그 사람의 것(위반, 새로)이고
    풀림은 비운다 — 밤 확인의 수는 누구의 눈도 아닌 셈이라 그 사람이 못 보는 객체 · 칸까지
    든다. 끝까지 센 확인의 말도 비운다 — 그 말(「지난 확인의 위반이 5,000건을 넘어 …」 ·
    「새 위반을 알리지 못했습니다」)은 밤의 전체 수에 따라 서므로, 위반을 하나도 못 보는
    사람에게도 「전체 수가 상한을 넘었다가 내려왔다」 를 알려 준다. 끝까지 못 센 확인(시간
    넘음 · 깨짐 · 실패 · 못 돎)의 말은 규칙의 일이라 그대로 싣는다."""
    if mine is None:
        total, new, gone, message = run.total, run.new, run.gone, run.message
    else:
        total, new = mine
        gone = None
        message = "" if run.state == "ok" else run.message
    return DataRuleRunOut(
        started_at=run.started_at,
        finished_at=run.finished_at,
        reason=run.reason,
        state=run.state,
        total=total,
        new=new,
        gone=gone,
        baseline=run.baseline,
        seconds=run.seconds,
        message=message,
    )


def own_counts(
    db: Session, row: DataRule, last: DataRuleRun, seen: set[uuid.UUID] | None
) -> tuple[int | None, int | None]:
    """전부를 보지 않는 사람에게 보일 지난 확인의 수 — (위반, 새로). 지난 확인이 끝까지 센
    것이고 그 사람이 다시 센 위반(`seen`)이 있을 때만 — 적어 둔 위반이 곧 그 확인의 것이라서다.

    새로는 그 확인이 처음 본 위반(처음 본 때 = 그 확인의 시작) 가운데 그 사람의 눈으로도 맞는
    것이다. 규칙 쪽 기준선(처음 · 조건 수정 · 다시 활성화 · 부서 통폐합 — 누구에게나 같은
    일)이면 비운다. **밤 확인이 「새로」 를 못 센 확인(적어 둔 위반이 `HITS_MAX` 를 넘었거나
    넘었다가 내려옴)이어도 센다** — 그것은 밤의 전체 수에 따른 것이라, 비우면 위반을 하나도 못
    보는 사람에게도 null 과 0 으로 「전체 수가 상한을 넘었나」 가 갈린다(2026-12-19 검토).
    지난 확인이 넘었던 확인이 새로 적은 위반은 처음 본 때가 지난 확인이라(`check.check_one`)
    여기에 들지 않는다. 풀림은 적어 둔 것에서 이미 빠져 그 사람의 눈으로 다시 셀 수
    없다(`run_out` 이 비운다)."""
    if last.state != "ok" or seen is None:
        return None, None
    new = None
    if not last.baseline:
        firsts = set(
            db.scalars(
                select(DataRuleHit.object_id).where(
                    DataRuleHit.rule_id == row.id,
                    DataRuleHit.first_seen_at == last.started_at,
                )
            )
        )
        new = len(firsts & seen)
    return len(seen), new


def history_out(
    user: User, runs: Sequence[DataRuleRun], last: DataRuleRunOut | None
) -> list[DataRuleRunOut]:
    """상세의 확인 기록(최근 것부터). 전부를 보지 않는 사람에게는 지난 확인(`last` — 그 사람의
    수로 다시 센 것)만 수를 싣고 그 앞의 확인은 비운다 — 지나간 확인의 위반은 남아 있지 않아 그
    사람의 눈으로 다시 셀 수 없다. 날마다의 전체 수는 추이(`trend`)와 같아 전부를 보는
    사람에게만."""
    if sees_everything(user):
        return [run_out(one) for one in runs]
    out = [run_out(one, mine=(None, None)) for one in runs]
    if out and last is not None and out[0].started_at == last.started_at:
        out[0] = last
    return out


def outs(db: Session, user: User, rows: Sequence[DataRule]) -> list[DataRuleOut]:
    ids = [one.id for one in rows]
    types = {
        one.id: one
        for one in db.scalars(
            select(ObjectType).where(ObjectType.id.in_({one.type_id for one in rows}))
        )
    }
    workspaces = {
        one.id: one
        for one in db.scalars(
            select(Workspace).where(
                Workspace.id.in_({one.workspace_id for one in rows if one.workspace_id})
            )
        )
    }
    makers = {
        one.id: one.display_name
        for one in db.scalars(
            select(User).where(
                User.id.in_({one.created_by_id for one in rows if one.created_by_id})
            )
        )
    }
    watched = set(
        db.scalars(
            select(DataRuleWatch.rule_id).where(
                DataRuleWatch.rule_id.in_(ids), DataRuleWatch.user_id == user.id
            )
        )
    )
    runs = last_runs(db, ids)
    totals = last_ok_totals(db, ids)
    everything = sees_everything(user)
    trends: dict[uuid.UUID, list[int]] = {}
    if everything and ids:
        for rule_id, total in db.execute(
            select(DataRuleRun.rule_id, DataRuleRun.total)
            .where(DataRuleRun.rule_id.in_(ids), DataRuleRun.state == "ok")
            .order_by(DataRuleRun.started_at)
        ):
            trends.setdefault(rule_id, []).append(int(total or 0))
    out: list[DataRuleOut] = []
    for row in rows:
        rule_type = types[row.type_id]
        workspace = workspaces.get(row.workspace_id) if row.workspace_id else None
        count, over, seen = (
            violations(db, user, row, rule_type, totals.get(row.id))
            if row.is_active
            else (None, False, None)
        )
        last = runs.get(row.id)
        last_out = None
        if last is not None:
            # 지난 확인의 수(화면의 「새 위반 N건」)는 추이와 같은 밤의 전체 수다 — 전부를 보지
            # 않는 사람에게는 그 사람의 수로.
            last_out = (
                run_out(last)
                if everything
                else run_out(last, mine=own_counts(db, row, last, seen))
            )
        out.append(
            DataRuleOut(
                id=row.id,
                type_slug=rule_type.slug,
                type_label=rule_type.label,
                name=row.name,
                basis=row.basis,
                severity=row.severity,
                conditions=[ConditionOut(**one) for one in row.conditions],
                summary=summary(db, rule_type, row.conditions),
                workspace_slug=workspace.slug if workspace else None,
                workspace_label=workspace.name if workspace else None,
                is_active=row.is_active,
                via=row.via,
                created_by=makers.get(row.created_by_id) if row.created_by_id else None,
                created_at=row.created_at,
                updated_at=row.updated_at,
                can_edit=can_edit(db, user, row),
                watching=row.id in watched,
                list_url=list_url(rule_type, row.conditions),
                violations=count,
                over=over,
                last_run=last_out,
                trend=trends.get(row.id, [])[-TREND:],
            )
        )
    return out


def objects_of(
    db: Session, user: User, row: DataRule, rule_type: ObjectType, seen: set[uuid.UUID] | None
) -> list[RuleObjectOut]:
    """상세의 위반 객체 — 처음 본 때가 최근인 것부터. `seen` 이 있으면 그 사람의 눈으로 다시 센
    것만."""
    stmt = (
        select(ObjectInstance.id, ObjectInstance.label, DataRuleHit.first_seen_at)
        .join(DataRuleHit, DataRuleHit.object_id == ObjectInstance.id)
        .where(DataRuleHit.rule_id == row.id, ObjectInstance.deleted_at.is_(None))
        .order_by(DataRuleHit.first_seen_at.desc(), ObjectInstance.label)
    )
    if seen is not None:
        if not seen:
            return []
        stmt = stmt.where(ObjectInstance.id.in_(list(seen)))
    return [
        RuleObjectOut(
            id=one.id,
            type_slug=rule_type.slug,
            label=one.label,
            first_seen_at=one.first_seen_at,
        )
        for one in db.execute(stmt.limit(DETAIL_OBJECTS))
    ]


@dataclass
class ObjectCheck:
    """객체 하나에 그 타입의 켜진 규칙을 지금 값으로 걸어 본 것(2단계)."""

    violated: list[DataRule] = field(default_factory=list)
    unchecked: list[DataRule] = field(default_factory=list)
    """시간(`OBJECT_CHECK_SECONDS`) 안에 못 본 규칙 — 밤 확인이 센다."""
    failed: list[DataRule] = field(default_factory=list)
    """걸어 보다 오류가 난 규칙(서버 로그) — 밤 확인이 다시 센다."""


def object_rules(db: Session, user: User, row: ObjectInstance) -> list[DataRule]:
    """그 객체에 걸리는 켜진 규칙 — 그 타입의 전사 규칙과 그 객체를 가진 부서의 규칙(보관된
    부서 빼고), 그 사람이 규칙을 볼 수 있는 것만. 경고 규칙이 먼저."""
    archived = select(Workspace.id).where(Workspace.is_active.is_(False))
    mine: Any = DataRule.workspace_id.is_(None)
    if row.owner_workspace_id is not None:
        mine = mine | (
            (DataRule.workspace_id == row.owner_workspace_id)
            & DataRule.workspace_id.not_in(archived)
        )
    found = db.scalars(
        select(DataRule)
        .where(DataRule.type_id == row.type_id, DataRule.is_active.is_(True), mine)
        .order_by(DataRule.severity.desc(), DataRule.name)
    )
    return [one for one in found if listable(db, user, one)]


def object_check(
    db: Session, user: User, row: ObjectInstance, *, seconds: float = OBJECT_CHECK_SECONDS
) -> ObjectCheck:
    """객체 하나에 그 타입의 켜진 규칙을 **지금 값으로** 걸어 본다 — id 로 좁힌 질의라 규칙
    하나가 보통 몇 ms 다. 모두 합쳐 `seconds` 를 넘으면 남은 규칙은 `unchecked` 로 둔다.

    눈은 목록 · 상세와 같다 — `sees_everything` 이면 밤 확인과 같은 눈(누구의 눈도 아님),
    아니면 그 사람의 눈. 그 사람이 못 보는 칸을 쓰는 규칙 · 깨진 규칙은 그 사람에게 없다."""
    out = ObjectCheck()
    rules = object_rules(db, user, row)
    rule_type = db.get(ObjectType, row.type_id) if rules else None
    if rule_type is None:
        return out
    viewer = None if sees_everything(user) else user
    deadline = time.monotonic() + seconds
    for one in rules:
        left = deadline - time.monotonic()
        if left <= 0.01:
            out.unchecked.append(one)
            continue
        try:
            stmt = statement(
                db, rule_type, one.workspace_id, conds_of(one.conditions), viewer=viewer
            )
        except AppError:
            continue
        probe = select(stmt.where(ObjectInstance.id == row.id).exists())
        try:
            found = _capped(db, left, partial(_exists, db, probe))
        except Exception:  # 규칙 하나의 실패가 나머지 · 저장의 답을 막지 않는다(밤 확인처럼)
            log.exception("데이터 규칙을 객체 하나에 걸어 보지 못했습니다: %s", one.id)
            out.failed.append(one)
            continue
        if found is None:
            out.unchecked.append(one)
        elif found:
            out.violated.append(one)
    return out


def _exists(db: Session, probe: Select[Any]) -> bool:
    return bool(db.scalar(probe))


def _capped[T](db: Session, seconds: float, run: Callable[[], T]) -> T | None:
    """`seconds` 안에 끝나면 그 값, 끊기면 None — 세이브포인트 안에서 시간 상한을 좁혔다가
    되돌린다(트랜잭션의 나머지 질의는 원래 상한)."""
    before = db.scalar(text("SELECT current_setting('statement_timeout')"))
    try:
        with db.begin_nested():
            db.execute(
                text("SELECT set_config('statement_timeout', :limit, true)"),
                {"limit": f"{max(10, int(seconds * 1000))}ms"},
            )
            return run()
    except DBAPIError as caught:
        if querycap.cancelled(caught):
            return None
        raise
    finally:
        db.execute(
            text("SELECT set_config('statement_timeout', :limit, true)"), {"limit": before}
        )


def object_violations(
    db: Session, user: User, row: ObjectInstance
) -> list[tuple[DataRule, Any, bool]]:
    """객체 하나가 위반 중인 켜진 규칙 — (규칙, 처음 본 때, 지금 값으로 봤나). 부르는 쪽이
    객체를 볼 수 있는지 먼저 본다.

    **지금 값으로 본다**(`object_check`) — 고친 객체는 저장하자마자 빠지고, 이어진 부품이
    단종돼 생긴 위반도 바로 선다. 시간 안에 못 본 규칙만 밤 확인이 적은 것(`DataRuleHit`)으로
    갈음한다 — 그 사람의 눈으로 다시 셀 수 없으니(같은 질의다) `sees_everything` 에게만."""
    checked = object_check(db, user, row)
    first_seen = {
        rule_id: at
        for rule_id, at in db.execute(
            select(DataRuleHit.rule_id, DataRuleHit.first_seen_at).where(
                DataRuleHit.object_id == row.id
            )
        )
    }
    out: list[tuple[DataRule, Any, bool]] = [
        (one, first_seen.get(one.id), True) for one in checked.violated
    ]
    if (checked.unchecked or checked.failed) and sees_everything(user):
        out.extend(
            (one, first_seen[one.id], False)
            for one in [*checked.unchecked, *checked.failed]
            if one.id in first_seen
        )
    out.sort(key=lambda item: (item[0].severity != "warning", item[0].name))
    return out


def save_warnings(
    db: Session, user: User, row: ObjectInstance
) -> tuple[list[ObjectRuleWarningOut], str]:
    """저장 때 경고(2단계) — 방금 저장한 객체가 맞지 않는 규칙과, 다 못 봤으면 그 말.
    **막지 않는다** — 저장은 이미 커밋했다. 그래서 여기서 무엇이 실패해도 저장의 답을
    오류로 만들지 않는다(그러면 저장된 것을 다시 보내 같은 객체가 둘이 된다) — 경고 없이
    그 말만 싣는다."""
    try:
        return _save_warnings(db, user, row)
    except Exception:
        log.exception("저장 때 경고를 만들지 못했습니다: %s", row.id)
        db.rollback()  # 커밋한 뒤의 읽기뿐이다 — 실패한 트랜잭션을 끝낸다
        return [], "데이터 규칙을 확인하지 못했습니다(서버 로그) — 오늘 밤 확인이 셉니다."


def _save_warnings(
    db: Session, user: User, row: ObjectInstance
) -> tuple[list[ObjectRuleWarningOut], str]:
    checked = object_check(db, user, row)
    if not checked.violated and not checked.unchecked and not checked.failed:
        return [], ""
    rule_type = db.get(ObjectType, row.type_id)
    warnings = [
        ObjectRuleWarningOut(
            rule_id=one.id,
            name=one.name,
            basis=one.basis,
            severity=one.severity,
            summary=summary(db, rule_type, one.conditions) if rule_type else "",
        )
        for one in checked.violated
    ]
    notes = []
    if checked.unchecked:
        notes.append(
            f"데이터 규칙 {len(checked.unchecked)}개는 "
            f"{OBJECT_CHECK_SECONDS}초 안에 보지 못했습니다 — 오늘 밤 확인이 셉니다."
        )
    if checked.failed:
        notes.append(
            f"데이터 규칙 {len(checked.failed)}개는 확인하다 오류가 났습니다(서버 로그) — "
            "오늘 밤 확인이 다시 셉니다."
        )
    return warnings, " ".join(notes)


# ── 홈 「남은 일」 · 부서 ───────────────────────────────────────────────────────────────

#: 홈의 수를 이만큼 기억한다 — 데이터 품질과 같다.
MAINTENANCE_CACHE_SECONDS = 60.0
_maintenance_cache: dict[uuid.UUID, tuple[float, list[extensions.MaintenanceItem]]] = {}


def forget_maintenance() -> None:
    _maintenance_cache.clear()


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """홈 「남은 일」 — 「데이터 규칙 위반 N」 한 줄. **고칠 수 있는 사람(그 범위의
    관리자)에게만.**"""
    if not is_any_manager(db, viewer):
        return []
    now = time.monotonic()
    cached = _maintenance_cache.get(viewer.id)
    if cached is not None and cached[0] > now:
        return cached[1]
    rows = [
        one
        for one in db.scalars(select(DataRule).where(DataRule.is_active.is_(True)))
        if can_edit(db, viewer, one)
    ]
    totals = last_ok_totals(db, [one.id for one in rows])
    count = 0
    warning = False
    for row in rows:
        rule_type = db.get(ObjectType, row.type_id)
        if rule_type is None:
            continue
        found, _, _ = violations(db, viewer, row, rule_type, totals.get(row.id))
        if found:
            count += found
            warning = warning or row.severity == "warning"
    items = (
        [
            extensions.MaintenanceItem(
                key="data_rules",
                label="데이터 규칙 위반",
                count=count,
                link="/quality#data-rules",
                severity="warning" if warning else "info",
            )
        ]
        if count
        else []
    )
    _maintenance_cache[viewer.id] = (now + MAINTENANCE_CACHE_SECONDS, items)
    return items


def workspace_reference(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceReference]:
    count = int(
        db.scalar(
            select(func.count())
            .select_from(DataRule)
            .where(DataRule.workspace_id == workspace_id)
        )
        or 0
    )
    if not count:
        return []
    return [
        extensions.WorkspaceReference(
            table="data_rules", label="데이터 규칙", count=count, blocks_delete=False
        )
    ]


def _move_rules(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    """규칙을 받는 부서로 — **옮긴 규칙의 다음 확인은 기준선이다.** 부서 규칙은 그 부서가 가진
    객체만 세므로, 옮긴 규칙은 받는 부서의 객체(몇 해째 쌓인 위반)를 처음 본다. 전에는 부서만
    바꿔 그 전부를 「새 위반 — 한꺼번에 늘었습니다」 로 알렸다(2026-12-19 점검)."""
    moved = db.execute(
        update(DataRule)
        .where(DataRule.workspace_id == source)
        .values(workspace_id=target, rebaseline=True)
    )
    return int(getattr(moved, "rowcount", 0) or 0)


def _same_names(db: Session, source: uuid.UUID, target: uuid.UUID) -> list[str]:
    """옮기면 받는 부서에 같은 타입 · 같은 이름의 규칙이 둘이 되는 것 — 한 줄에 하나. 막지는
    않는다(통폐합의 계획이 경고로 싣는다). 만들기 · 이름 수정은 같은 범위의 같은 이름을 막는데
    (`_same_name`) 통폐합은 그 검사를 지나지 않는다 — 말하지 않으면 같은 이름 둘이 남아 목록 ·
    알림에서 어느 것인지 가릴 수 없다."""

    def named(workspace_id: uuid.UUID) -> set[tuple[uuid.UUID, str]]:
        return {
            (type_id, name)
            for type_id, name in db.execute(
                select(DataRule.type_id, DataRule.name).where(
                    DataRule.workspace_id == workspace_id
                )
            ).tuples()
        }

    both = named(source) & named(target)
    if not both:
        return []
    labels = {
        one.id: one.label
        for one in db.scalars(
            select(ObjectType).where(ObjectType.id.in_({type_id for type_id, _ in both}))
        )
    }
    return [
        f"「{name}」({labels.get(type_id, '?')}) — 받는 부서에 같은 이름의 규칙이 있어 같은 "
        "이름이 둘이 됩니다. 이동한 뒤 한쪽의 이름을 수정하세요."
        for type_id, name in sorted(both, key=lambda one: (labels.get(one[0], ""), one[1]))
    ]


def workspace_content(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceContent]:
    """부서 통폐합 때 그 부서의 규칙도 옮긴다 — 빠뜨리면 원본 부서를 지울 때 말없이
    사라진다."""
    count = int(
        db.scalar(
            select(func.count())
            .select_from(DataRule)
            .where(DataRule.workspace_id == workspace_id)
        )
        or 0
    )
    return [
        extensions.WorkspaceContent(
            kind="data_rules",
            label="데이터 규칙",
            count=count,
            move=_move_rules,
            effects=_same_name_effects,
        )
    ]


def _same_name_effects(
    db: Session, source: uuid.UUID, target: uuid.UUID, kinds: frozenset[str]
) -> list[str]:
    """통폐합의 「생기는 일」 — 데이터 규칙을 **옮길 때만** 같은 이름 둘이 생긴다(고르지 않으면
    규칙은 원본 부서에 그대로라 겹치지 않는다)."""
    return _same_names(db, source, target) if "data_rules" in kinds else []


def workspace_moved(
    db: Session, source: uuid.UUID, target: uuid.UUID, moved: dict[str, int]
) -> None:
    """부서 통폐합이 고른 것을 다 옮긴 뒤 — **객체가 옮겨졌으면 두 부서의 규칙은 다음 확인을
    기준선으로** 둔다(옮긴 규칙은 `_move_rules` 가 이미 그렇게 했다).

    부서 규칙은 그 부서가 가진 객체만 센다. 받는 부서의 규칙은 옮겨 온 객체의 위반을 처음
    보는데 그것은 「새로 생긴 일」 이 아니다(기준선을 두는 까닭, ADR 0120). 전에는 그 전부를
    「새 위반 — 한꺼번에 늘었습니다 — 원천 동기화가 멈췄거나 …」 로 알려 엉뚱한 곳을 살피게
    했고, 추이에도 가짜 급증이 남았다(2026-12-19 점검). 원본 부서에 남은 규칙도 세는 객체가
    줄었으니 함께 다시 센다. 커밋하지 않는다 — 통폐합과 같은 트랜잭션이다."""
    if not moved.get("objects"):
        return
    db.execute(
        update(DataRule)
        .where(DataRule.workspace_id.in_((source, target)))
        .values(rebaseline=True)
    )


def rule_counts_for_type(db: Session, type_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count()).select_from(DataRule).where(DataRule.type_id == type_id)
        )
        or 0
    )


def schema_rules(db: Session, user: User) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """타입마다 켜진 규칙 — 정의 스키마(`/api/ontology/schema`)가 싣는다. 그 사람이 못 보는
    칸을 쓰는 규칙은 뺀다."""
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    rows = list(
        db.scalars(
            select(DataRule)
            .where(DataRule.is_active.is_(True), listable_clause(db, user))
            .order_by(DataRule.name)
        )
    )
    if not rows:
        return out
    types = {
        one.id: one
        for one in db.scalars(
            select(ObjectType).where(ObjectType.id.in_({one.type_id for one in rows}))
        )
    }
    slugs = {
        one.id: one.slug
        for one in db.scalars(
            select(Workspace).where(
                Workspace.id.in_({one.workspace_id for one in rows if one.workspace_id})
            )
        )
    }
    for row in rows:
        rule_type = types.get(row.type_id)
        if rule_type is None or not readable(db, user, row, rule_type):
            continue
        out.setdefault(row.type_id, []).append(
            {
                "name": row.name,
                "summary": summary(db, rule_type, row.conditions),
                "conditions": row.conditions,
                "basis": row.basis,
                "severity": row.severity,
                "workspace_slug": slugs.get(row.workspace_id) if row.workspace_id else None,
            }
        )
    return out
