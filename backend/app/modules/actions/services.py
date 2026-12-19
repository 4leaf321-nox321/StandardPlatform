"""행동(ADR 0121 2단계) — 정해진 변경 여럿을 이름 하나로, **미리 보기 → 실행, 한 트랜잭션.**

부품 BT-2041 을 단종시키는 날, 담당자는 단계 칸을 바꾸고 · 대체 부품을 잇고 · 쓰는 모델의
부서에 알려야 한다. 순서가 사람 머릿속에만 있으면 둘째 · 셋째를 잊는다. 행동 「단종 처리」 는
그 셋을 단추 하나(AI 에게는 도구 하나)로 묶는다.

- **정의**는 시스템 관리자가(정의 › 타입 › 속성 창의 「행동」). 입력 · 실행할 수 있을 때(목록의
  조건 문법) · 효과 넷(값 지정 · 관계 추가 · 관계 해제 · 알림) · 실행 뒤 확인(데이터 규칙).
- **실행**은 그 객체를 볼 수 있고 `run_by` 에 드는 사람이 화면 · API · MCP 에서. 효과 전부가 한
  트랜잭션이다 — 어느 하나가 실패하면 아무것도 안 바뀐다.
- **미리 보기는 실제로 해 보고 전부 되돌린다.** 미리 보기와 실행이 같은 코드(`execute`)를
  지나서, 미리 본 것과 실행이 하는 것이 어긋날 틈이 없다.
- **AI · 토큰의 실행은 사람이 대화에서 미리 보기를 확인한 뒤에만** — 미리 보기가 준 실행
  표시(`confirm`)를 그대로 보내야 실행한다. 표시는 그 사람 · 그 행동과 그 정의 · 그 객체 ·
  입력 · 객체의 바뀐 때 · 해제할 선을 서명한 것이라, 미리 본 뒤 객체가 바뀌었거나(누가 고쳤거나
  이미 한 번 실행했으면) 해제할 선이 달라졌거나 시스템 관리자가 행동의 정의를 수정했으면
  거절한다.
- **값 지정이 유일 칸을 채우면 줄을 잠그기 전에 그 값을 잠근다**(`keylock`, ADR 0105) — 같은
  값의 만들기 · 수정과 겹치지 않게.
- **관계 상대의 이름은 보는 사람 기준으로 붙인다**(`Ends`) — 답 · 실행 기록 모두. 못 보는
  상대는 「(볼 수 없는 객체)」 · 빈 id 이고, 실행 기록에는 상대의 id 만 남긴다.

오류(APP-ACTIONS-…):

- 1 실행할 사람이 아님(403) · 2 꺼짐 · 실행할 수 있을 때가 아님(409) · 3 정의가 맞지 않음
- 4 같은 키 · 이름(409) · 5 없음(404) · 6 입력이 맞지 않음 · 7 실행 뒤 확인에 걸림(409)
- 8 실행 표시의 모양 · 9 실행 표시가 지남(409) · 10 미리 본 것과 다름(409)
- 11 정의가 지금 정의와 맞지 않음(409) · 12 원천이 관리하는 타입(409)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.actions.models import (
    INPUT_TYPES,
    NOTIFY_TO,
    SET_SOURCES,
    ObjectAction,
    ObjectActionRun,
)
from app.modules.flows import services as flow_services
from app.modules.notifications import services as notifications
from app.modules.objects import access, conditions, edges, humanedits, keylock, system, watches
from app.modules.objects import relations as rel
from app.modules.objects.models import OBJECT_STATUSES, ObjectInstance, ObjectRelation
from app.modules.objects.services import (
    audit_state,
    patched_properties,
    properties_of,
    require_refs_exist,
    require_unique_properties,
)
from app.modules.ontology import managed
from app.modules.ontology.models import DETACHED_KINDS, ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import validate_properties
from app.modules.rules import services as rule_services
from app.modules.rules.models import DataRule
from app.modules.workspaces.models import WorkspaceMember
from app.shared import audit, viewlimits
from app.shared.batches import chunks
from app.shared.errors import AppError, NotFound, code
from app.shared.permissions import membership_of, sees_everything, visible_owner_clause
from app.shared.request_context import get_actor_token

#: 행동 · 입력의 키 — 영문 소문자로 시작하는 소문자 · 숫자 · `_`.
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
#: 실행 표시(`confirm`)가 유효한 시간 — 데이터 규칙의 저장 표시와 같다.
CONFIRM_SECONDS = 24 * 3600
#: 알림 효과가 걸어 가는 이어진 객체의 상한 — 넘으면 앞의 것만 알리고 그 말을 답에 싣는다.
NOTIFY_OBJECTS_MAX = 500
#: 효과 · 입력의 수 상한.
EFFECTS_MAX = 20
INPUTS_MAX = 20

RUN_BY_LABELS = {
    "editors": "그 객체를 수정할 수 있는 사람",
    "members": "그 객체를 가진 부서의 구성원",
    "managers": "소유 부서 관리자 · 시스템 관리자",
}
NOTIFY_TO_LABELS = {
    "managers": "소유 부서 관리자",
    "watchers": "지켜보는 사람",
    "both": "소유 부서 관리자 · 지켜보는 사람",
}
FIXED_FIELDS = {"status": "상태"}
STATUS_LABELS = {"active": "사용", "deprecated": "폐기"}


def refuse(number: int, message: str, status: int = 422, **details: Any) -> AppError:
    return AppError(code("ACTIONS", number), message, status=status, details=details or None)


def by_token() -> bool:
    return get_actor_token() is not None


def _type(db: Session, slug: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None or found.kind_class == "system":
        raise NotFound(code("ACTIONS", 5), f"행동을 둘 수 있는 타입이 아닙니다: {slug}")
    return found


# ── 정의 검사 ───────────────────────────────────────────────────────────────────────────


@dataclass
class Definition:
    """검사를 마친 정의 — 저장 · 실행이 같은 것을 본다."""

    conditions: list[dict[str, Any]]
    inputs: list[dict[str, Any]]
    effects: list[dict[str, Any]]
    check_rule_ids: list[str]


def clean_inputs(db: Session, raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """입력 칸 — 속성 정의와 같은 모양(키 · 이름 · 종류 · 필수 · 선택할 값 · 가리키는 타입)."""
    if len(raw) > INPUTS_MAX:
        raise refuse(3, f"입력은 {INPUTS_MAX}개까지 둡니다.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for one in raw:
        key = str(one.get("key") or "").strip()
        label = str(one.get("label") or "").strip()
        data_type = str(one.get("data_type") or "")
        if not KEY_PATTERN.match(key):
            raise refuse(
                3,
                "입력의 키는 영문 소문자로 시작하는 소문자 · 숫자 · _ 입니다: "
                f"{key or '(빈 키)'}",
            )
        if key in seen:
            raise refuse(3, f"같은 키의 입력이 둘입니다: {key}")
        seen.add(key)
        if not label:
            raise refuse(3, f"입력 「{key}」 의 이름이 비었습니다.")
        if data_type not in INPUT_TYPES:
            raise refuse(3, f"입력 「{label}」 의 종류가 아닙니다: {data_type}")
        item: dict[str, Any] = {
            "key": key,
            "label": label,
            "data_type": data_type,
            "required": bool(one.get("required")),
        }
        if data_type == "enum":
            options = [str(value).strip() for value in one.get("enum_options") or []]
            options = [value for value in dict.fromkeys(options) if value]
            if not options:
                raise refuse(3, f"입력 「{label}」 은(는) 선택이라 선택할 값이 있어야 합니다.")
            item["enum_options"] = options
        if data_type == "object_ref":
            slug = str(one.get("ref_type_slug") or "").strip()
            target = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
            if target is None or target.kind_class == "system":
                raise refuse(
                    3, f"입력 「{label}」 이 가리키는 타입이 아닙니다: {slug or '(비어 있음)'}"
                )
            item["ref_type_slug"] = slug
        note = str(one.get("help") or "").strip()
        if note:
            item["help"] = note[:300]
        out.append(item)
    return out


def input_defs(inputs: Sequence[Mapping[str, Any]]) -> list[PropertyDef]:
    """입력을 속성 정의의 모양으로 — 검사는 속성과 같은 함수(`validate_properties`)가 한다.
    세션에 넣지 않는 임시 정의다."""
    return [
        PropertyDef(
            owner_kind="action",
            key=one["key"],
            label=one["label"],
            data_type=one["data_type"],
            required=bool(one.get("required")),
            multi=False,
            enum_options=list(one.get("enum_options") or []) or None,
            ref_type_slug=one.get("ref_type_slug"),
            default_value=None,
            unit="",
        )
        for one in inputs
    ]


def _compatible(source: Mapping[str, Any], target: PropertyDef) -> str:
    """입력을 그 칸에 넣을 수 있나 — 못 넣으면 그 까닭."""
    kind = source["data_type"]
    texts = {"text", "text_long"}
    if kind in texts and target.data_type in texts:
        return ""
    if kind != target.data_type:
        return f"입력의 종류({kind})와 칸의 종류({target.data_type})가 다릅니다"
    if kind == "enum":
        extra = sorted(set(source.get("enum_options") or []) - set(target.enum_options or []))
        if extra:
            return f"입력의 선택할 값 중 칸에 없는 값이 있습니다: {', '.join(extra)}"
    if kind == "object_ref" and source.get("ref_type_slug") != target.ref_type_slug:
        return "입력이 가리키는 타입과 칸이 가리키는 타입이 다릅니다"
    return ""


def _relation(db: Session, slug: str, what: str) -> RelationType:
    kind = db.scalar(select(RelationType).where(RelationType.slug == slug))
    if kind is None or not kind.is_active:
        raise refuse(3, f"{what}: 쓰는 관계 종류가 아닙니다: {slug or '(비어 있음)'}")
    try:
        managed.require_relation_editable(kind)
    except AppError as caught:
        raise refuse(3, f"{what}: {caught.message}") from None
    return kind


def clean_effects(
    db: Session,
    object_type: ObjectType,
    defs: Sequence[PropertyDef],
    inputs: Sequence[Mapping[str, Any]],
    raw: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """효과를 검사한다 — 없는 칸 · 관계 · 입력, 맞지 않는 값, 같은 칸을 두 번 정하기."""
    if not raw:
        raise refuse(3, "효과가 하나는 있어야 합니다.")
    if len(raw) > EFFECTS_MAX:
        raise refuse(3, f"효과는 {EFFECTS_MAX}개까지 둡니다.")
    by_key = {one.key: one for one in defs}
    by_input = {one["key"]: one for one in inputs}
    out: list[dict[str, Any]] = []
    fields: set[str] = set()
    for number, one in enumerate(raw, start=1):
        kind = str(one.get("kind") or "")
        what = f"효과 {number}"
        if kind == "set":
            out.append(_clean_set(one, what, by_key, by_input, fields))
        elif kind in ("link", "unlink"):
            out.append(_clean_link(db, object_type, one, what, by_input, kind))
        elif kind == "notify":
            out.append(_clean_notify(db, one, what, by_key))
        else:
            raise refuse(3, f"{what}: 효과의 종류가 아닙니다: {kind or '(비어 있음)'}")
    return out


def _clean_set(
    one: Mapping[str, Any],
    what: str,
    by_key: Mapping[str, PropertyDef],
    by_input: Mapping[str, Mapping[str, Any]],
    fields: set[str],
) -> dict[str, Any]:
    name = str(one.get("field") or "").strip()
    source = str(one.get("source") or "")
    if source not in SET_SOURCES:
        raise refuse(3, f"{what}: 값을 어디서 가져올지가 아닙니다: {source or '(비어 있음)'}")
    if name in fields:
        raise refuse(3, f"{what}: 같은 칸을 두 번 정합니다: {name}")
    fields.add(name)
    item: dict[str, Any] = {"kind": "set", "field": name, "source": source}
    if name == "status":
        if source != "const" or one.get("value") not in OBJECT_STATUSES:
            raise refuse(3, f"{what}: 상태는 정한 값(사용 · 폐기)으로만 정합니다.")
        item["value"] = one.get("value")
        return item
    definition = by_key.get(name)
    if definition is None:
        raise refuse(3, f"{what}: 이 타입에 칸 「{name or '(비어 있음)'}」 이 없습니다.")
    if definition.data_type in DETACHED_KINDS:
        raise refuse(
            3, f"{what}: 「{definition.label}」 은(는) 파일 · 문서 칸이라 정하지 않습니다."
        )
    if definition.multi and source != "clear":
        raise refuse(
            3, f"{what}: 「{definition.label}」 은(는) 여러 값 칸이라 비우기만 합니다."
        )
    if source == "const":
        try:
            cleaned = validate_properties([definition], {name: one.get("value")})
        except AppError as caught:
            raise refuse(3, f"{what}: {caught.message}") from None
        if name not in cleaned:
            raise refuse(
                3,
                f"{what}: 「{definition.label}」 에 정할 값이 비었습니다 — 비우려면 "
                "「빈 값」.",
            )
        item["value"] = cleaned[name]
    elif source == "input":
        key = str(one.get("input") or "").strip()
        found = by_input.get(key)
        if found is None:
            raise refuse(3, f"{what}: 입력 「{key or '(비어 있음)'}」 이 없습니다.")
        why = _compatible(found, definition)
        if why:
            raise refuse(3, f"{what}: 「{found['label']}」 → 「{definition.label}」 — {why}.")
        item["input"] = key
    elif source == "today":
        if definition.data_type not in ("date", "datetime"):
            raise refuse(
                3, f"{what}: 「오늘」 은 날짜 칸에만 정합니다(「{definition.label}」)."
            )
    elif definition.required:
        raise refuse(3, f"{what}: 「{definition.label}」 은(는) 필수 칸이라 비우지 않습니다.")
    return item


def _clean_link(
    db: Session,
    object_type: ObjectType,
    one: Mapping[str, Any],
    what: str,
    by_input: Mapping[str, Mapping[str, Any]],
    kind: str,
) -> dict[str, Any]:
    relation = _relation(db, str(one.get("relation") or "").strip(), what)
    direction = str(one.get("direction") or "out")
    if direction not in ("out", "in"):
        raise refuse(3, f"{what}: 방향은 out(이 객체에서) · in(이 객체로) 입니다.")
    item: dict[str, Any] = {"kind": kind, "relation": relation.slug, "direction": direction}
    key = str(one.get("input") or "").strip()
    if not key and kind == "link":
        raise refuse(3, f"{what}: 관계 추가는 상대를 선택하는 입력(객체)이 있어야 합니다.")
    if key:
        found = by_input.get(key)
        if found is None or found["data_type"] != "object_ref":
            raise refuse(3, f"{what}: 상대는 객체를 선택하는 입력이어야 합니다: {key}")
        other = str(found["ref_type_slug"])
        src, dst = (
            (object_type.slug, other) if direction == "out" else (other, object_type.slug)
        )
        try:
            rel.require_end_types_allowed(db, relation, src, dst)
        except AppError as caught:
            raise refuse(3, f"{what}: {caught.message}") from None
        item["input"] = key
    return item


def _clean_notify(
    db: Session, one: Mapping[str, Any], what: str, by_key: Mapping[str, PropertyDef]
) -> dict[str, Any]:
    to = str(one.get("to") or "managers")
    if to not in NOTIFY_TO:
        raise refuse(3, f"{what}: 알림 받는 사람이 아닙니다: {to}")
    item: dict[str, Any] = {"kind": "notify", "to": to}
    via_relation = str(one.get("via_relation") or "").strip()
    via_property = str(one.get("via_property") or "").strip()
    if via_relation and via_property:
        raise refuse(3, f"{what}: 이어진 객체는 관계 · 참조 칸 중 하나로만 찾습니다.")
    if via_relation:
        relation = db.scalar(select(RelationType).where(RelationType.slug == via_relation))
        if relation is None:
            raise refuse(3, f"{what}: 관계 종류가 아닙니다: {via_relation}")
        direction = str(one.get("via_direction") or "out")
        if direction not in ("out", "in"):
            raise refuse(3, f"{what}: 방향은 out · in 입니다.")
        item["via_relation"] = relation.slug
        item["via_direction"] = direction
    if via_property:
        definition = by_key.get(via_property)
        if definition is None or definition.data_type != "object_ref":
            raise refuse(3, f"{what}: 참조 칸이 아닙니다: {via_property}")
        item["via_property"] = via_property
    note = str(one.get("note") or "").strip()
    if note:
        item["note"] = note[:300]
    return item


def clean_conditions(
    db: Session, object_type: ObjectType, raw: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """실행할 수 있을 때 — 목록 · 데이터 규칙과 같은 조건(`ConditionOut` 의 모양). 비면
    언제나."""
    out: list[dict[str, Any]] = []
    for one in raw:
        item: dict[str, Any] = {
            "field": str(one.get("field") or ""),
            "op": str(one.get("op") or ""),
            "value": str(one.get("value") or ""),
        }
        for name in ("exclude", "edge"):
            number = one.get(name)
            if number:
                item[name] = int(number)
        out.append(item)
    if out and not any(not one.get("exclude") for one in out):
        raise refuse(3, "제외 조건만으로는 「실행할 수 있을 때」 가 되지 않습니다.")
    if out:
        # 누구의 눈도 아닌 눈으로 지어 본다 — 없는 칸 · 못 거는 연산이 여기서 걸린다.
        try:
            rule_services.statement(
                db, object_type, None, rule_services.conds_of(out), viewer=None
            )
        except AppError as caught:
            raise refuse(3, f"실행할 수 있을 때: {caught.message}") from None
    return out


def clean_rules(db: Session, object_type: ObjectType, raw: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for one in raw:
        try:
            rule_id = uuid.UUID(str(one))
        except ValueError:
            raise refuse(3, f"데이터 규칙의 id 가 아닙니다: {one}") from None
        rule = db.get(DataRule, rule_id)
        if rule is None or rule.type_id != object_type.id:
            raise refuse(3, f"이 타입의 데이터 규칙이 아닙니다: {one}")
        if str(rule_id) not in out:
            out.append(str(rule_id))
    return out


def check_definition(
    db: Session,
    object_type: ObjectType,
    *,
    conditions: Sequence[Mapping[str, Any]],
    inputs: Sequence[Mapping[str, Any]],
    effects: Sequence[Mapping[str, Any]],
    check_rule_ids: Iterable[Any],
) -> Definition:
    """정의 전부를 지금 정의에 비춰 본다 — 저장할 때와 실행할 때가 같은 함수다(그 사이 칸이
    지워지거나 종류가 바뀌면 실행이 같은 말로 거절한다)."""
    try:
        managed.require_objects_editable(object_type, what="행동으로 수정하지")
    except AppError as caught:
        if any(one.get("kind") == "set" for one in effects):
            raise refuse(12, caught.message, status=409) from None
    cleaned_inputs = clean_inputs(db, inputs)
    defs = properties_of(db, object_type.id)
    return Definition(
        conditions=clean_conditions(db, object_type, conditions),
        inputs=cleaned_inputs,
        effects=clean_effects(db, object_type, defs, cleaned_inputs, effects),
        check_rule_ids=clean_rules(db, object_type, check_rule_ids),
    )


def broken(db: Session, row: ObjectAction, object_type: ObjectType | None = None) -> str:
    """정의가 지금 정의와 맞지 않으면 그 말 — 칸이 삭제됐거나 종류가 바뀌었다. 실행은
    거절한다."""
    owner = object_type or db.get(ObjectType, row.type_id)
    if owner is None:
        return "타입이 없습니다."
    try:
        with db.begin_nested():
            check_definition(
                db,
                owner,
                conditions=row.conditions or [],
                inputs=row.inputs or [],
                effects=row.effects or [],
                check_rule_ids=row.check_rule_ids or [],
            )
    except AppError as caught:
        return caught.message
    return ""


# ── 정의 저장 ───────────────────────────────────────────────────────────────────────────


def _require_unique(
    db: Session, object_type: ObjectType, *, key: str, label: str, skip: uuid.UUID | None
) -> None:
    same = select(ObjectAction).where(ObjectAction.type_id == object_type.id)
    if skip is not None:
        same = same.where(ObjectAction.id != skip)
    for one in db.scalars(same):
        if one.key == key:
            raise refuse(
                4, f"{object_type.label}에 키 「{key}」 인 행동이 이미 있습니다.", 409
            )
        if one.label == label:
            raise refuse(4, f"{object_type.label}에 「{label}」 행동이 이미 있습니다.", 409)


def create(db: Session, user: User, payload: Any) -> ObjectAction:
    object_type = _type(db, payload.type_slug)
    key = payload.key.strip()
    label = payload.label.strip()
    if not KEY_PATTERN.match(key):
        raise refuse(3, f"행동의 키는 영문 소문자로 시작하는 소문자 · 숫자 · _ 입니다: {key}")
    _require_unique(db, object_type, key=key, label=label, skip=None)
    found = check_definition(
        db,
        object_type,
        conditions=[one.model_dump() for one in payload.conditions],
        inputs=[one.model_dump() for one in payload.inputs],
        effects=[one.model_dump() for one in payload.effects],
        check_rule_ids=payload.check_rule_ids,
    )
    row = ObjectAction(
        type_id=object_type.id,
        key=key,
        label=label,
        description=payload.description.strip(),
        run_by=payload.run_by,
        conditions=found.conditions,
        inputs=found.inputs,
        effects=found.effects,
        check_rule_ids=found.check_rule_ids,
        is_active=payload.is_active,
        sort=payload.sort,
        created_by_id=user.id,
    )
    db.add(row)
    db.flush()
    return row


def update(db: Session, row: ObjectAction, payload: Any) -> None:
    """보낸 칸만 — 키는 바꾸지 않는다(흐름의 「행동으로만」 · AI 가 그 이름으로 부른다)."""
    object_type = db.get(ObjectType, row.type_id)
    assert object_type is not None
    sent = payload.model_dump(exclude_unset=True)
    label = str(sent.get("label", row.label)).strip()
    _require_unique(db, object_type, key=row.key, label=label, skip=row.id)
    found = check_definition(
        db,
        object_type,
        conditions=sent.get("conditions", row.conditions or []),
        inputs=sent.get("inputs", row.inputs or []),
        effects=sent.get("effects", row.effects or []),
        check_rule_ids=sent.get("check_rule_ids", row.check_rule_ids or []),
    )
    row.label = label
    if "description" in sent:
        row.description = str(sent["description"] or "").strip()
    for name in ("run_by", "is_active", "sort"):
        if name in sent and sent[name] is not None:
            setattr(row, name, sent[name])
    row.conditions = found.conditions
    row.inputs = found.inputs
    row.effects = found.effects
    row.check_rule_ids = found.check_rule_ids


def remove(db: Session, row: ObjectAction) -> int:
    """지운다 — 흐름에서 이 행동으로만 가던 걸음은 보통 걸음이 된다(남겨 두면 아무도 못 가는
    걸음이다). 실행 기록은 남는다(행동 칸만 빈다). 바뀐 흐름의 수."""
    changed = flow_services.forget_action(db, row.type_id, row.key)
    db.delete(row)
    return changed


def of_type(
    db: Session, type_id: uuid.UUID, *, active_only: bool = False
) -> list[ObjectAction]:
    stmt = select(ObjectAction).where(ObjectAction.type_id == type_id)
    if active_only:
        stmt = stmt.where(ObjectAction.is_active.is_(True))
    return list(db.scalars(stmt.order_by(ObjectAction.sort, ObjectAction.label)))


def names_of(db: Session, type_id: uuid.UUID) -> dict[str, str]:
    """키 → 이름 — 흐름의 말(「행동 「단종 처리」 로만」)이 쓴다."""
    return {one.key: one.label for one in of_type(db, type_id)}


def run_counts(db: Session, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[int, datetime]]:
    if not ids:
        return {}
    rows = db.execute(
        select(ObjectActionRun.action_id, func.count(), func.max(ObjectActionRun.at))
        .where(ObjectActionRun.action_id.in_(ids))
        .group_by(ObjectActionRun.action_id)
    )
    return {action_id: (count, last) for action_id, count, last in rows if action_id}


# ── 말풀이 ──────────────────────────────────────────────────────────────────────────────


def _field_label(defs: Mapping[str, PropertyDef], name: str) -> str:
    if name in FIXED_FIELDS:
        return FIXED_FIELDS[name]
    found = defs.get(name)
    return found.label if found else name


def _relation_label(db: Session, slug: str, direction: str) -> str:
    kind = db.scalar(select(RelationType).where(RelationType.slug == slug))
    if kind is None:
        return slug
    if direction == "in" and kind.directed:
        return kind.inverse_label or f"{kind.label}(거꾸로)"
    return kind.label


def effects_text(db: Session, action: ObjectAction, defs: Sequence[PropertyDef]) -> list[str]:
    """효과마다 한 줄 — 「단계 = 단종」 · 「대체됨 추가 — 입력 「대체 부품」」 ·
    「알림 — …」."""
    by_key = {one.key: one for one in defs}
    inputs = {one["key"]: one["label"] for one in action.inputs or []}
    out: list[str] = []
    for one in action.effects or []:
        kind = one.get("kind")
        if kind == "set":
            name = _field_label(by_key, str(one.get("field")))
            source = one.get("source")
            if source == "const":
                value = one.get("value")
                shown = (
                    STATUS_LABELS.get(str(value), str(value))
                    if one.get("field") == "status"
                    else value
                )
                out.append(f"{name} = {shown}")
            elif source == "input":
                out.append(
                    f"{name} = 입력 「{inputs.get(str(one.get('input')), one.get('input'))}」"
                )
            elif source == "today":
                found = by_key.get(str(one.get("field")))
                now = "지금" if found is not None and found.data_type == "datetime" else "오늘"
                out.append(f"{name} = {now}")
            else:
                out.append(f"{name} 비우기")
        elif kind in ("link", "unlink"):
            word = _relation_label(db, str(one.get("relation")), str(one.get("direction")))
            target = one.get("input")
            other = f"입력 「{inputs.get(str(target), target)}」" if target else "전부"
            out.append(f"{word} {'추가' if kind == 'link' else '해제'} — {other}")
        elif kind == "notify":
            who = NOTIFY_TO_LABELS.get(str(one.get("to")), str(one.get("to")))
            if one.get("via_relation"):
                where = _relation_label(
                    db, str(one["via_relation"]), str(one.get("via_direction") or "out")
                )
                who = f"「{where}」 로 이어진 객체의 {who}"
            elif one.get("via_property"):
                pointer = _field_label(by_key, str(one["via_property"]))
                who = f"「{pointer}」 가 가리키는 객체의 {who}"
            else:
                who = f"이 객체의 {who}"
            out.append(f"알림 — {who}")
    return out


def conditions_text(db: Session, object_type: ObjectType, raw: Sequence[Any]) -> str:
    if not raw:
        return ""
    try:
        return rule_services.summary(db, object_type, raw)
    except AppError:
        return "(조건을 읽지 못했습니다)"


# ── 객체에서 — 누가 · 언제 ─────────────────────────────────────────────────────────────


def runner_refusal(
    db: Session, user: User, object_type: ObjectType, row: ObjectInstance, action: ObjectAction
) -> str:
    """이 사람이 이 객체에 이 행동을 실행할 수 있나 — 못 하면 그 까닭."""
    if action.run_by == "managers":
        if user.is_system_admin:
            return ""
        if row.owner_workspace_id is not None:
            member = membership_of(db, workspace_id=row.owner_workspace_id, user_id=user.id)
            if member is not None and member.role == "manager":
                return ""
        return f"이 행동은 {RUN_BY_LABELS['managers']}만 실행합니다."
    if access.can_edit(db, user, object_type, row):
        return ""
    if action.run_by == "members" and row.owner_workspace_id is not None:
        if membership_of(db, workspace_id=row.owner_workspace_id, user_id=user.id) is not None:
            return ""
        return f"이 행동은 {RUN_BY_LABELS['members']}이 실행합니다."
    return f"이 행동은 {RUN_BY_LABELS['editors']}이 실행합니다."


def condition_refusal(
    db: Session, user: User, object_type: ObjectType, row: ObjectInstance, action: ObjectAction
) -> str:
    """실행할 수 있을 때인가 — 아니면 조건의 말풀이와 함께. 그 사람의 눈으로 본다(목록과
    같다)."""
    raw = list(action.conditions or [])
    if not raw:
        return ""
    viewer = None if sees_everything(user) else user
    try:
        stmt = rule_services.statement(
            db, object_type, None, rule_services.conds_of(raw), viewer=viewer
        )
    except AppError:
        return "이 행동의 조건이 쓰는 칸을 볼 수 없어 실행할 수 없습니다."
    if db.scalar(select(stmt.where(ObjectInstance.id == row.id).exists())):
        return ""
    return f"실행할 수 있을 때가 아닙니다 — {conditions_text(db, object_type, raw)}"


@dataclass
class Availability:
    action: ObjectAction
    why: str
    """비면 실행할 수 있다."""


def available(
    db: Session, user: User, object_type: ObjectType, row: ObjectInstance
) -> list[Availability]:
    """이 객체에서 이 사람에게 보이는 행동 — 켜진 것만. 못 하면 까닭(권한 → 정의 → 조건
    차례)."""
    out: list[Availability] = []
    for action in of_type(db, object_type.id, active_only=True):
        why = runner_refusal(db, user, object_type, row, action)
        if not why:
            problem = broken(db, action, object_type)
            if problem:
                why = f"행동의 정의가 지금 정의와 맞지 않습니다 — {problem}"
        if not why:
            why = condition_refusal(db, user, object_type, row, action)
        out.append(Availability(action, why))
    return out


# ── 실행 ────────────────────────────────────────────────────────────────────────────────


@dataclass
class Change:
    field: str
    label: str
    before: Any
    after: Any


@dataclass
class Link:
    """추가 · 해제한 관계 하나 — 상대의 이름은 싣지 않는다. 밖으로 낼 때 보는 사람 기준으로
    붙인다(`Ends.line`)."""

    relation: str
    label: str
    direction: str
    other_id: uuid.UUID


@dataclass
class Outcome:
    """실행(또는 미리 보기)이 한 일."""

    action: ObjectAction
    row: ObjectInstance
    inputs: dict[str, Any]
    changes: list[Change] = field(default_factory=list)
    linked: list[Link] = field(default_factory=list)
    unlinked: list[Link] = field(default_factory=list)
    notified: int = 0
    notes: list[str] = field(default_factory=list)
    flowed: flow_services.Checked = field(default_factory=flow_services.Checked)
    run_id: uuid.UUID | None = None


def require_runnable(
    db: Session, user: User, object_type: ObjectType, row: ObjectInstance, action: ObjectAction
) -> None:
    if not action.is_active:
        raise refuse(2, f"「{action.label}」 은(는) 비활성화된 행동입니다.", 409)
    why = runner_refusal(db, user, object_type, row, action)
    if why:
        raise refuse(1, why, 403)
    problem = broken(db, action, object_type)
    if problem:
        raise refuse(
            11, f"「{action.label}」 의 정의가 지금 정의와 맞지 않습니다 — {problem}", 409
        )
    why = condition_refusal(db, user, object_type, row, action)
    if why:
        raise refuse(2, why, 409)


def clean_run_inputs(
    db: Session, user: User, action: ObjectAction, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """입력을 속성과 같은 함수로 검사한다 — 없는 입력 · 필수 · 종류 · 선택할 값 · 가리키는
    객체가 그 사람에게 보이나."""
    defs = input_defs(action.inputs or [])
    try:
        cleaned = validate_properties(defs, dict(raw))
        require_refs_exist(db, defs, cleaned, None, user=user)
    except AppError as caught:
        raise refuse(
            6, caught.message.replace("정의되지 않은 속성", "정의되지 않은 입력")
        ) from None
    return cleaned


def _value(
    effect: Mapping[str, Any], inputs: Mapping[str, Any], by_key: Mapping[str, PropertyDef]
) -> Any:
    source = effect.get("source")
    if source == "const":
        return effect.get("value")
    if source == "input":
        return inputs.get(str(effect.get("input")))
    if source == "today":
        # 조건의 「오늘」 과 같은 시계(서버 지역 시간) — 「오늘 단종」 이 「단종일 = today」
        # 규칙과 같은 날이어야 한다. 날짜와 시각 칸은 지금 시각(분까지).
        definition = by_key.get(str(effect.get("field")))
        if definition is not None and definition.data_type == "datetime":
            return (
                datetime.now().astimezone().replace(tzinfo=None).isoformat(timespec="minutes")
            )
        return conditions.today().isoformat()
    return None


def _patch(
    action: ObjectAction, inputs: Mapping[str, Any], by_key: Mapping[str, PropertyDef]
) -> dict[str, Any]:
    """값 지정 효과가 쓸 속성 값(상태는 뺀다) — 실행과, 줄을 잠그기 전의 값 잠금
    (`unique_values`)이 같은 것을 본다."""
    return {
        str(one["field"]): _value(one, inputs, by_key)
        for one in action.effects or []
        if one.get("kind") == "set" and one.get("field") != "status"
    }


def unique_values(
    db: Session,
    user: User,
    action: ObjectAction,
    defs: Sequence[PropertyDef],
    raw_inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """실행이 값 지정으로 **유일 칸**에 쓸 값(저장할 모양) — 줄을 잠그기 전에 그 값을 잠그려고
    (`keylock`, ADR 0105). 유일 칸을 정하는 효과가 없으면 입력을 읽지도 않는다. 틀린 입력 ·
    값은 뺀다 — 실행이 지금까지와 같은 차례 · 같은 말로 거절한다."""
    unique = {one.key for one in defs if one.unique}
    if not any(
        one.get("kind") == "set" and one.get("field") in unique for one in action.effects or []
    ):
        return {}
    try:
        inputs = clean_run_inputs(db, user, action, raw_inputs)
    except AppError:
        return {}
    return keylock.cleaned_unique(defs, _patch(action, inputs, {one.key: one for one in defs}))


def execute(
    db: Session,
    user: User,
    object_type: ObjectType,
    row: ObjectInstance,
    action: ObjectAction,
    inputs: Mapping[str, Any],
    *,
    via: str,
) -> Outcome:
    """효과를 차례대로 한다 — **커밋하지 않는다.** 실행은 부르는 쪽이 커밋하고, 미리 보기는
    되돌린다. 어느 효과든 실패하면 `AppError` 가 올라가 부르는 쪽이 되돌린다(전부 아니면 무).

    `row` 는 잠근 줄이어야 한다(고치기와 같다 — 함께 온 저장이 서로의 칸을 지우지 않게).
    실행이면 유일 칸에 쓸 값을 그 줄보다 먼저 잠갔어야 한다(`unique_values` → `keylock`)."""
    out = Outcome(action=action, row=row, inputs=dict(inputs))
    defs = properties_of(db, object_type.id)
    by_key = {one.key: one for one in defs}
    before = audit_state(row)

    # 1. 값 정하기 — 고치기와 같은 검사(값 · 참조 · 유일 · 열람 제한 · 상태 흐름).
    sets = [one for one in action.effects or [] if one.get("kind") == "set"]
    patch = _patch(action, inputs, by_key)
    status = next((one.get("value") for one in sets if one.get("field") == "status"), None)
    if patch or status is not None:
        managed.require_objects_editable(object_type, what="행동으로 수정하지")
    if patch:
        viewlimits.require_writable(user, object_type.id, patch.keys())
        # 지금 정의에 없는 저장값(지운 속성의 값)은 검사에서 빼고 그대로 남긴다(고치기와 같다).
        cleaned = patched_properties(defs, row.properties, patch)
        require_refs_exist(db, defs, cleaned, row.properties or {}, user=user)
        require_unique_properties(
            db,
            object_type,
            defs,
            cleaned,
            owner_workspace_id=row.owner_workspace_id,
            exclude_id=row.id,
        )
        out.flowed = flow_services.check(
            db,
            user,
            object_type,
            owner_workspace_id=row.owner_workspace_id,
            before=row.properties or {},
            after=cleaned,
            action=action.key,
            action_names=names_of(db, object_type.id),
        )
        row.properties = cleaned
    if status is not None:
        row.status = str(status)
    after = audit_state(row)
    for name, change in audit.diff(before, after).items():
        if name == "properties" and isinstance(change, dict):
            old = change.get("before") or {}
            new = change.get("after") or {}
            for key in sorted({*old, *new}):
                if old.get(key) != new.get(key):
                    out.changes.append(
                        Change(key, _field_label(by_key, key), old.get(key), new.get(key))
                    )
        elif isinstance(change, dict):
            out.changes.append(
                Change(
                    name, _field_label(by_key, name), change.get("before"), change.get("after")
                )
            )

    # 2. 관계 — 추가 · 해제. 관계 추가 화면과 같은 검사 · 감사(사유 「행동: …」).
    reason = f"행동: {action.label}"
    for one in action.effects or []:
        if one.get("kind") == "link":
            out.linked.append(_link(db, user, row, one, inputs, reason))
        elif one.get("kind") == "unlink":
            out.unlinked.extend(_unlink(db, user, row, one, inputs, reason))

    # 3. 기록 — 바뀐 때를 늘 올린다(관계만 바꾸는 행동도 「바뀐 객체」 다 — 같은 미리 보기로
    #    두 번 실행되지 않는다).
    row.updated_at = func.now()
    run = ObjectActionRun(
        action_id=action.id,
        action_key=action.key,
        action_label=action.label,
        type_id=object_type.id,
        object_id=row.id,
        actor_id=user.id,
        actor_label=user.display_name or user.email,
        via=via,
        inputs=_jsonable(inputs),
        result={},
    )
    db.add(run)
    db.flush()
    out.run_id = run.id
    humanedits.record(row, before, after)
    changes = audit.diff(before, after)
    changes["_action"] = {"key": action.key, "label": action.label, "run": str(run.id)}
    audit.record(
        db,
        action="object.action",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes=changes,
        reason=reason,
    )
    flow_services.record(
        db, row.id, out.flowed, path="action", user=user, action_run_id=run.id
    )

    # 4. 알림 — 받는 사람이 이 객체를 볼 수 있을 때만. 입력 값은 싣지 않는다.
    for one in action.effects or []:
        if one.get("kind") == "notify":
            out.notified += _notify(db, user, object_type, row, action, one, out.notes)

    # 5. 실행 뒤 확인 — 고른 데이터 규칙에 맞으면(= 위반) 실행하지 않는다.
    db.flush()
    _post_check(db, object_type, row, action)
    run.result = {
        "changes": [
            {
                "field": one.field,
                "label": one.label,
                "before": _jsonable(one.before),
                "after": _jsonable(one.after),
            }
            for one in out.changes
        ],
        "linked": [_link_json(one) for one in out.linked],
        "unlinked": [_link_json(one) for one in out.unlinked],
        "notified": out.notified,
    }
    return out


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _link_json(one: Link) -> dict[str, Any]:
    """실행 기록의 관계 한 줄 — 상대는 id 만. 이름은 읽을 때 보는 사람 기준으로 붙인다(이름
    변경 · 보는 범위의 변화를 따라간다)."""
    return {
        "relation": one.relation,
        "direction": one.direction,
        "other_id": str(one.other_id),
    }


# ── 관계 상대의 이름 — 보는 사람 기준 ──────────────────────────────────────────────────


#: 실행 기록의 상대가 영구 삭제돼(ADR 0008) 이름을 찾을 수 없을 때.
GONE_LABEL = "(삭제된 객체)"


def _uuid(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


@dataclass
class Ends:
    """행동이 추가 · 해제한 관계의 상대 — **보는 사람 기준으로** 이름을 붙인다.

    입력 없는 관계 해제는 그 종류의 선을 모두 해제해(ADR 0121 §11) 실행한 사람이 못 보는 상대도
    든다. 관계 추가의 상대도 실행한 사람에게는 보였지만 실행 기록을 읽는 다른 사람에게는 안
    보일 수 있다. 상세의 「관련 객체」 는 그 줄을 숨기고 객체 이력은 그 이름을 가리는데, 행동의
    답 · 실행 기록에는 그 이름 · id 가 그대로 나갔다(2026-12-19 점검). 그래서 못 보는 상대는
    이름을 「(볼 수 없는 객체)」 로, id 는 비운다."""

    labels: dict[uuid.UUID, str] = field(default_factory=dict)
    """보이는 상대의 지금 이름."""
    hidden: set[uuid.UUID] = field(default_factory=set)
    """보는 사람이 못 보는 상대."""

    def line(self, one: Mapping[str, Any]) -> dict[str, Any]:
        """관계 한 줄 — 상대의 지금 이름을 붙인다. 이름을 박아 둔 옛 실행 기록도 박힌 이름은
        쓰지 않는다(그때 실행한 사람의 눈으로 적은 것이다)."""
        out = dict(one)
        other = _uuid(one.get("other_id"))
        if other is None or other in self.hidden:
            out.update(other_id=None, other_label=system.HIDDEN_LABEL)
        else:
            out.update(other_id=str(other), other_label=self.labels.get(other, GONE_LABEL))
        return out

    def value(self, raw: Any) -> Any:
        """입력 값 — 못 보는 객체를 가리키면(관계 추가 · 해제의 상대) 그 id 대신
        「(볼 수 없는 객체)」."""
        found = _uuid(raw) if isinstance(raw, str) else None
        return system.HIDDEN_LABEL if found is not None and found in self.hidden else raw


def ends_of(db: Session, viewer: User, ids: Iterable[uuid.UUID]) -> Ends:
    """이 객체들의 지금 이름과, 그중 보는 사람이 못 보는 것(부서 범위 · 열람 제한의 타입 · 값
    규칙 — 목록과 같은 판정) — 한 번에, 나눠 묻는다."""
    wanted = set(ids)
    hidden = system.hidden_objects(db, viewer, wanted)
    labels: dict[uuid.UUID, str] = {}
    for part in chunks(sorted(wanted - hidden)):
        for found_id, label in db.execute(
            select(ObjectInstance.id, ObjectInstance.label).where(ObjectInstance.id.in_(part))
        ):
            labels[found_id] = label
    return Ends(labels, hidden)


def run_ends(db: Session, viewer: User, runs: Iterable[ObjectActionRun]) -> Ends:
    """실행 기록들의 관계 상대와 입력이 가리키는 객체 — 한 번에."""
    ids: set[uuid.UUID] = set()
    for run in runs:
        result = run.result or {}
        for name in ("linked", "unlinked"):
            for one in result.get(name) or []:
                found = _uuid(one.get("other_id")) if isinstance(one, Mapping) else None
                if found is not None:
                    ids.add(found)
        for value in (run.inputs or {}).values():
            found = _uuid(value) if isinstance(value, str) else None
            if found is not None:
                ids.add(found)
    return ends_of(db, viewer, ids)


def _other(db: Session, user: User, raw: Any, allowed: list[str] | None) -> ObjectInstance:
    try:
        other_id = uuid.UUID(str(raw))
    except ValueError:
        raise refuse(6, "상대 객체를 선택하세요.") from None
    end = system.find_end(db, user, other_id, allowed=allowed)
    if end is None or end.is_system:
        raise refuse(6, "이을 객체를 찾을 수 없습니다.")
    found = db.get(ObjectInstance, end.id)
    if found is None:
        raise refuse(6, "이을 객체를 찾을 수 없습니다.")
    return found


def _link(
    db: Session,
    user: User,
    row: ObjectInstance,
    effect: Mapping[str, Any],
    inputs: Mapping[str, Any],
    reason: str,
) -> Link:
    kind = rel.relation_type(db, str(effect["relation"]))
    managed.require_relation_editable(kind)
    outgoing = effect.get("direction") != "in"
    other = _other(
        db,
        user,
        inputs.get(str(effect.get("input"))),
        kind.dst_type_slugs if outgoing else kind.src_type_slugs,
    )
    src, dst = (row, other) if outgoing else (other, row)
    valid_from, valid_to = edges.checked_period(kind, None, None)
    rel.add_edge(
        db,
        user,
        kind,
        src,
        dst,
        properties={},
        evidence_note=reason,
        valid_from=valid_from,
        valid_to=valid_to,
        reason=reason,
    )
    return Link(
        kind.slug,
        _relation_label(db, kind.slug, "out" if outgoing else "in"),
        "out" if outgoing else "in",
        other.id,
    )


def _unlink_where(
    row: ObjectInstance, relation: str, outgoing: bool, other_id: uuid.UUID | None
) -> list[ColumnElement[bool]]:
    """관계 해제가 해제할 선 — 이 객체 쪽 그 종류의 선, 상대를 정했으면 그 상대와의 선만.
    해제(`_unlink`)와 실행 표시가 서명하는 해제 대상(`unlink_targets`)이 같은 고르기를 쓴다."""
    mine = ObjectRelation.src_object_id if outgoing else ObjectRelation.dst_object_id
    theirs = ObjectRelation.dst_object_id if outgoing else ObjectRelation.src_object_id
    where = [mine == row.id, ObjectRelation.relation == relation]
    if other_id is not None:
        where.append(theirs == other_id)
    return where


def unlink_targets(
    db: Session, row: ObjectInstance, action: ObjectAction, inputs: Mapping[str, Any]
) -> list[uuid.UUID]:
    """관계 해제 효과가 지금 해제할 선(id, 차례대로) — 실행 표시가 서명한다(`confirm_for` ·
    `check_confirm`).

    입력 없는 해제는 실행하는 그때 그 종류의 선을 모두 모으고, 관계 추가는 객체의 바뀐 때를
    올리지 않는다. 그래서 바뀐 때만 서명하던 표시는 미리 본 뒤 남이 같은 종류의 선을 더 이으면
    사람이 확인한 미리 보기에 없던 선까지 해제했다(2026-12-19 점검). 효과를 하기 **전에**
    모은다 — 같은 실행의 관계 추가가 이을 선은 입력 · 정의로 정해져 이미 서명에 든다. 틀린
    입력은 건너뛴다(실행이 같은 말로 거절한다)."""
    found: set[uuid.UUID] = set()
    for one in action.effects or []:
        if one.get("kind") != "unlink":
            continue
        other_id: uuid.UUID | None = None
        if one.get("input"):
            other_id = _uuid(inputs.get(str(one["input"])))
            if other_id is None:
                continue
        where = _unlink_where(
            row, str(one.get("relation") or ""), one.get("direction") != "in", other_id
        )
        found.update(db.scalars(select(ObjectRelation.id).where(*where)))
    return sorted(found)


def _unlink(
    db: Session,
    user: User,
    row: ObjectInstance,
    effect: Mapping[str, Any],
    inputs: Mapping[str, Any],
    reason: str,
) -> list[Link]:
    kind = rel.relation_type(db, str(effect["relation"]))
    managed.require_relation_editable(kind)
    outgoing = effect.get("direction") != "in"
    chosen: uuid.UUID | None = None
    target = effect.get("input")
    if target:
        chosen = _other(db, user, inputs.get(str(target)), None).id
    stmt = select(ObjectRelation).where(*_unlink_where(row, kind.slug, outgoing, chosen))
    # 입력이 비면 그 종류의 이 객체 쪽 선 전부다 — 실행한 사람이 못 보는 상대와의 선도(ADR 0121
    # §11). 그 상대의 이름은 답 · 실행 기록에 싣지 않는다(`Ends` 가 보는 사람 기준으로 가린다).
    out: list[Link] = []
    for edge in db.scalars(stmt):
        other_id = edge.dst_object_id if outgoing else edge.src_object_id
        found = db.get(ObjectInstance, other_id)
        other_label = found.label if found is not None else ""
        src_label, dst_label = (
            (row.label, other_label) if outgoing else (other_label, row.label)
        )
        audit.record(
            db,
            action="object.relation.remove",
            actor=user,
            target_table="object_relations",
            target_id=edge.id,
            target_label=f"{row.label} · {edge.relation}",
            workspace_id=row.owner_workspace_id,
            changes=audit.relation_endpoints(edge, src_label, dst_label),
            reason=reason,
        )
        db.delete(edge)
        out.append(
            Link(
                kind.slug,
                _relation_label(db, kind.slug, "out" if outgoing else "in"),
                "out" if outgoing else "in",
                other_id,
            )
        )
    return out


def _targets(
    db: Session, row: ObjectInstance, effect: Mapping[str, Any], notes: list[str]
) -> list[ObjectInstance]:
    """알림의 대상 객체 — 이 객체, 또는 관계 · 참조 칸 한 걸음으로 이어진 살아 있는 객체."""
    if effect.get("via_relation"):
        outgoing = effect.get("via_direction") != "in"
        mine = ObjectRelation.src_object_id if outgoing else ObjectRelation.dst_object_id
        theirs = ObjectRelation.dst_object_id if outgoing else ObjectRelation.src_object_id
        ids = select(theirs).where(
            mine == row.id, ObjectRelation.relation == effect["via_relation"]
        )
    elif effect.get("via_property"):
        raw = (row.properties or {}).get(str(effect["via_property"]))
        found: list[uuid.UUID] = []
        for item in raw if isinstance(raw, list) else [raw]:
            try:
                found.append(uuid.UUID(str(item)))
            except ValueError:
                continue
        ids = select(ObjectInstance.id).where(ObjectInstance.id.in_(found))
    else:
        return [row]
    rows = list(
        db.scalars(
            select(ObjectInstance)
            .where(ObjectInstance.id.in_(ids), ObjectInstance.deleted_at.is_(None))
            .order_by(ObjectInstance.label)
            .limit(NOTIFY_OBJECTS_MAX + 1)
        )
    )
    if len(rows) > NOTIFY_OBJECTS_MAX:
        notes.append(
            f"이어진 객체가 {NOTIFY_OBJECTS_MAX}개를 넘어 앞의 {NOTIFY_OBJECTS_MAX}개만 "
            "알렸습니다."
        )
        rows = rows[:NOTIFY_OBJECTS_MAX]
    return rows


def _notify(
    db: Session,
    user: User,
    object_type: ObjectType,
    row: ObjectInstance,
    action: ObjectAction,
    effect: Mapping[str, Any],
    notes: list[str],
) -> int:
    """알림 효과 — 받는 사람이 **이 객체를 볼 수 있을 때만.** 이 객체를 지켜보는 사람에게는
    알림 받기(`watches`)가 「<객체> — 「<행동>」 실행」 을 늘 보내므로 받는 사람이 누구든
    (관리자여도) 여기서 또 보내지 않는다."""
    to = str(effect.get("to") or "managers")
    targets = _targets(db, row, effect, notes)
    wanted: set[uuid.UUID] = set()
    if to in ("managers", "both"):
        workspaces = {one.owner_workspace_id for one in targets if one.owner_workspace_id}
        if workspaces:
            wanted.update(
                db.scalars(
                    select(WorkspaceMember.user_id).where(
                        WorkspaceMember.workspace_id.in_(workspaces),
                        WorkspaceMember.role == "manager",
                    )
                )
            )
    if to in ("watchers", "both"):
        others = [one.id for one in targets if one.id != row.id]
        for user_ids in watches.watchers(db, others).values():
            wanted.update(user_ids)
    wanted.difference_update(watches.watchers(db, [row.id]).get(row.id, []))
    wanted.discard(user.id)
    if not wanted:
        return 0
    people = list(
        db.scalars(
            select(User).where(
                User.id.in_(sorted(wanted)), User.status == "active", User.deleted_at.is_(None)
            )
        )
    )
    title = f"{row.label} — 「{action.label}」 실행"
    body = " · ".join(
        part
        for part in (object_type.label, user.display_name or user.email, effect.get("note"))
        if part
    )
    sent = 0
    for person in people:
        seen = db.scalar(
            select(ObjectInstance.id).where(
                ObjectInstance.id == row.id,
                visible_owner_clause(person, ObjectInstance.owner_workspace_id),
            )
        )
        if seen is None:
            continue
        notifications.notify(
            db,
            user_id=person.id,
            kind=notifications.OBJECT_ACTION,
            title=title,
            body=body,
            link=f"/o/{object_type.slug}/{row.id}",
        )
        sent += 1
    return sent


def _post_check(
    db: Session, object_type: ObjectType, row: ObjectInstance, action: ObjectAction
) -> None:
    """실행 뒤 확인 — 고른 규칙 중 켜진 것에 이 객체가 지금 맞으면 거절한다. 누구의 눈도 아닌
    눈으로 본다(규칙은 그 객체의 값 전부로 서야 한다 — 실행한 사람이 못 보는 칸도)."""
    for raw in action.check_rule_ids or []:
        rule = db.get(DataRule, uuid.UUID(str(raw)))
        if rule is None or not rule.is_active:
            continue
        try:
            stmt = rule_services.statement(
                db,
                object_type,
                rule.workspace_id,
                rule_services.conds_of(rule.conditions or []),
                viewer=None,
            )
        except AppError:
            continue
        if db.scalar(select(stmt.where(ObjectInstance.id == row.id).exists())):
            basis = f"(근거: {rule.basis})" if rule.basis else ""
            raise refuse(
                7,
                f"실행하면 데이터 규칙 「{rule.name}」{basis} 에 맞지 않게 됩니다 — 실행하지 "
                "않았습니다. 입력을 수정하거나 먼저 그 규칙이 보는 칸을 채우세요.",
                409,
                rule_id=str(rule.id),
            )


# ── 실행 표시(토큰) ─────────────────────────────────────────────────────────────────────


def _definition_print(action: ObjectAction) -> str:
    """행동 정의의 지문 — 실행할 사람 · 실행할 수 있을 때 · 입력 · 효과 · 실행 뒤 확인.

    표시가 행동의 id 만 서명하던 때는 미리 본 뒤 시스템 관리자가 효과를 수정해도(「상태 =
    폐기」 추가) 옛 표시가 바뀐 효과까지 실행했다(2026-12-19 점검). 지문을 서명하므로 정의를
    수정하면 그 행동의 열린 표시가 모두 맞지 않게 된다. 이름 · 설명 · 차례 · 활성화는 실행이
    하는 일이 아니라 넣지 않는다(비활성화하면 실행이 따로 거절한다)."""
    body = json.dumps(
        {
            "run_by": action.run_by,
            "conditions": action.conditions or [],
            "inputs": action.inputs or [],
            "effects": action.effects or [],
            "check_rule_ids": action.check_rule_ids or [],
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _digest(
    user: User,
    action: ObjectAction,
    row: ObjectInstance,
    inputs: Mapping[str, Any],
    unlinks: Iterable[uuid.UUID],
) -> str:
    edges = "\n".join(sorted({str(one) for one in unlinks}))
    body = json.dumps(
        {
            "user": str(user.id),
            "action": str(action.id),
            "definition": _definition_print(action),
            "object": str(row.id),
            "inputs": _jsonable(inputs),
            "at": row.updated_at.isoformat() if row.updated_at else "",
            "unlinks": hashlib.sha256(edges.encode()).hexdigest(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _sign(text: str) -> str:
    secret = get_settings().jwt_secret.encode()
    return hmac.new(secret, f"action.{text}".encode(), hashlib.sha256).hexdigest()


def confirm_for(
    user: User,
    action: ObjectAction,
    row: ObjectInstance,
    inputs: Mapping[str, Any],
    *,
    unlinks: Iterable[uuid.UUID],
    now: float | None = None,
) -> str:
    """실행 표시 — `unlinks` 는 효과를 하기 전에 모은 해제 대상 선(`unlink_targets`)."""
    expires = int((now if now is not None else time.time()) + CONFIRM_SECONDS)
    return f"{expires}.{_sign(f'{expires}.{_digest(user, action, row, inputs, unlinks)}')}"


def check_confirm(
    user: User,
    action: ObjectAction,
    row: ObjectInstance,
    inputs: Mapping[str, Any],
    token: str,
    *,
    unlinks: Iterable[uuid.UUID],
    now: float | None = None,
) -> None:
    """미리 본 그 사람 · 행동과 그 정의 · 객체 · 입력 · 객체의 바뀐 때 · 해제할 선(`unlinks` —
    지금 다시 모은 것) · 24시간 안인가."""
    expires_text, _, signature = token.partition(".")
    if not expires_text.isdigit() or not signature:
        raise refuse(
            8, "실행 표시(confirm)의 모양이 아닙니다 — 미리 보기가 준 것을 그대로 보내세요."
        )
    if int(expires_text) < (now if now is not None else time.time()):
        raise refuse(
            9, "미리 본 지 24시간이 지났습니다 — 다시 미리 보고 사람에게 확인받으세요.", 409
        )
    wanted = _sign(f"{expires_text}.{_digest(user, action, row, inputs, unlinks)}")
    if not hmac.compare_digest(wanted, signature):
        raise refuse(
            10,
            "미리 본 것과 다릅니다(입력이 다르거나, 미리 본 뒤 객체 · 해제할 관계 · 행동의 "
            "정의가 바뀌었습니다) — 다시 미리 보고 그 내용을 사람에게 확인받은 뒤 실행하세요.",
            409,
        )


# ── 실행 기록 ───────────────────────────────────────────────────────────────────────────


def runs_of_object(
    db: Session, object_id: uuid.UUID, *, limit: int = 50
) -> list[ObjectActionRun]:
    return list(
        db.scalars(
            select(ObjectActionRun)
            .where(ObjectActionRun.object_id == object_id)
            .order_by(ObjectActionRun.at.desc())
            .limit(limit)
        )
    )


def runs_of_action(
    db: Session, action_id: uuid.UUID, *, limit: int = 100
) -> list[ObjectActionRun]:
    return list(
        db.scalars(
            select(ObjectActionRun)
            .where(ObjectActionRun.action_id == action_id)
            .order_by(ObjectActionRun.at.desc())
            .limit(limit)
        )
    )


HIDDEN_VALUE = "(가려진 값)"


def masked_run(
    user: User,
    action: ObjectAction | None,
    type_id: uuid.UUID,
    inputs: Mapping[str, Any],
    result: Mapping[str, Any],
    ends: Ends,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """실행 기록의 입력 · 결과를 그 사람에게 보일 모양으로 — 실행 기록이 못 보는 것을 새지
    않게.

    - 관계 추가 · 해제의 상대는 지금 이름을 붙이고, 그 사람이 못 보는 상대는 「(볼 수 없는
      객체)」 · 빈 id(`ends` — `run_ends` 로 기록 여럿을 한 번에). 입력에 남은 그 상대의 id 도
      가린다.
    - 그 사람에게 가려진 칸(ADR 0112)의 값은 「(가려진 값)」. 행동이 삭제돼 어느 입력이 어느
      칸으로 갔는지 모르면 입력을 모두 가린다."""
    shown = dict(result)
    for name in ("linked", "unlinked"):
        if name in result:
            shown[name] = [
                ends.line(one) for one in result.get(name) or [] if isinstance(one, Mapping)
            ]
    hidden = viewlimits.limits_of(user).masked_keys(type_id)
    if not hidden:
        return {key: ends.value(value) for key, value in inputs.items()}, shown
    if action is None:
        secret = set(inputs)
    else:
        secret = {
            str(one.get("input"))
            for one in action.effects or []
            if one.get("kind") == "set"
            and one.get("source") == "input"
            and one.get("field") in hidden
        }
    shown_inputs = {
        key: (HIDDEN_VALUE if key in secret else ends.value(value))
        for key, value in inputs.items()
    }
    shown["changes"] = [
        {**one, "before": HIDDEN_VALUE, "after": HIDDEN_VALUE}
        if isinstance(one, dict) and one.get("field") in hidden
        else one
        for one in result.get("changes") or []
    ]
    return shown_inputs, shown


# ── 정의가 바뀔 때 · 스키마 ─────────────────────────────────────────────────────────────


def using_property(db: Session, type_id: uuid.UUID, key: str) -> list[ObjectAction]:
    """그 칸을 쓰는 행동 — 효과(값 정하기 · 알림의 참조 칸) · 조건."""
    out: list[ObjectAction] = []
    for one in of_type(db, type_id):
        fields = {
            str(effect.get("field") or effect.get("via_property") or "")
            for effect in one.effects or []
        }
        conds = {str(cond.get("field") or "").split(".")[0] for cond in one.conditions or []}
        if key in fields or key in conds:
            out.append(one)
    return out


def counts_for_type(db: Session, type_id: uuid.UUID) -> tuple[int, int]:
    actions = db.scalar(
        select(func.count()).select_from(ObjectAction).where(ObjectAction.type_id == type_id)
    )
    runs = db.scalar(
        select(func.count())
        .select_from(ObjectActionRun)
        .where(ObjectActionRun.type_id == type_id)
    )
    return int(actions or 0), int(runs or 0)


def total(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(ObjectAction)) or 0)


def delete_all(db: Session) -> None:
    db.execute(delete(ObjectActionRun))
    db.execute(delete(ObjectAction))


def schema_actions(db: Session, user: User) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """타입마다 켜진 행동 — 정의 스키마(`/api/ontology/schema`)가 싣는다. 그 사람에게 가려진
    칸을 정하는 행동은 뺀다(그 칸의 이름이 새지 않게)."""
    limits = viewlimits.limits_of(user)
    rows = list(
        db.scalars(
            select(ObjectAction)
            .where(ObjectAction.is_active.is_(True))
            .order_by(ObjectAction.sort, ObjectAction.label)
        )
    )
    if not rows:
        return {}
    defs: dict[uuid.UUID, list[PropertyDef]] = {}
    types = {one.id: one for one in db.scalars(select(ObjectType))}
    out: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for one in rows:
        hidden = limits.masked_keys(one.type_id)
        touched = {
            str(effect.get("field") or effect.get("via_property") or "")
            for effect in one.effects or []
        } | {str(cond.get("field") or "").split(".")[0] for cond in one.conditions or []}
        if hidden & touched:
            continue
        if one.type_id not in defs:
            defs[one.type_id] = properties_of(db, one.type_id)
        owner = types.get(one.type_id)
        out.setdefault(one.type_id, []).append(
            {
                "key": one.key,
                "label": one.label,
                "description": one.description,
                "run_by": one.run_by,
                "inputs": list(one.inputs or []),
                "when": conditions_text(db, owner, one.conditions or []) if owner else "",
                "effects": effects_text(db, one, defs[one.type_id]),
            }
        )
    return out
