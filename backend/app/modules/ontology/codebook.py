"""코드표 — **고를 값 목록을 속성 밖으로 꺼내는 길.**

`enum_options` 는 속성 정의 안 문자열 배열이다. 작은 목록(「경미/보통/심각」)에는
그것으로 충분하지만, 두 가지가 안 된다:

    1. 이름을 바꾸면 이미 저장된 값이 옛 이름으로 남는다 — 거르기에서 빠지고, 그
       사실은 아무 데도 안 뜬다
    2. 여러 타입이 같은 목록을 나눠 쓸 수 없다 — 두 벌이 되고, 두 벌은 반드시 갈린다

그래서 둘을 둔다:

    rename    옵션 이름을 바꾸면서 **저장된 값도 함께** 바꾼다
    promote   enum 속성을 **참조 타입(코드표)** 으로 승격한다 — 옵션마다 객체가 생기고,
              저장된 문자열이 그 객체를 가리키게 바뀐다. 값에 설명·사용 중지·정렬이
              공짜로 생기고, 다른 타입도 같은 코드표를 가리킬 수 있다

둘 다 정의 가져오기와 같은 무늬 — **계획 먼저, 전부 아니면 무.**

## 큰 타입 — 세기만 하고, 덩어리째 고치고, 많으면 작업으로

미리 보기는 객체를 싣지 않고 센다. 적용은 덩어리마다 그 칸만 읽고 잠가 문장 하나로 고치고,
이력은 바뀐 칸만 덩어리째 남긴다(`objects/rewrite.py` — 종류 변경과 같다). 값이 있는 객체가
`INLINE_OBJECTS` 를 넘으면 요청 안에서 하지 않고 작업(`ontology_codebook`)으로 — 키 변경 ·
종류 변경과 같은 문턱이다. 전에는 그 값을 가진 객체 전부를 속성째 ORM 으로 실어, 기록 200만
건 타입의 「몇 개가 바뀌는지 보기」 한 번으로 웹 프로세스가 메모리를 다 썼다(2026-12-19 점검).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import ColumnElement, Text, and_, cast, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.flows import services as flow_services
from app.modules.objects import rewrite
from app.modules.objects.models import ObjectInstance
from app.modules.ontology import bounded, interfaces, managed, restrictions
from app.modules.ontology.models import NavGroup, ObjectInterface, ObjectType, PropertyDef
from app.modules.ontology.services import require_slug, reserved_slug_error
from app.shared import audit
from app.shared.errors import Conflict, code

#: 값이 있는 객체가 이만큼 넘으면 요청 안에서 안 바꾸고 작업으로 — 키 변경
#: (`rename.INLINE_OBJECTS`) · 종류 변경(`retype.RETYPE_INLINE`)과 같은 문턱.
INLINE_OBJECTS = 20_000
#: 한 번에 고치는 객체 수 — 덩어리 하나가 갱신 문장 하나다.
CHUNK = rewrite.CHUNK
#: 다 고친 뒤 처음부터 다시 훑는 횟수의 상한 — 보통 둘째 바퀴가 0 이다(`rename.SWEEPS`).
SWEEPS = 3
#: 승격을 막는 「고를 값에 없는 저장값」 을 몇 개까지 적나 — 글 칸을 잘못 고른 승격이면 수만
#: 가지다.
STRAY_SHOWN = 50

Progress = Callable[[str, int, int], None] | None


@dataclass
class RenamePlan:
    from_value: str
    to_value: str
    objects_with_value: int
    errors: list[str] = field(default_factory=list)
    restrictions: int = 0
    """함께 바뀌는(바뀐) 열람 제한 값 규칙의 수(ADR 0112)."""


def _holding(owner_id: uuid.UUID, key: str, values: Collection[str]) -> ColumnElement[bool]:
    """이 값(들)을 담은 살아 있는 객체 — 단일값이면 그 글자, 여러 값이면 목록의 글자 원소.

    JSONB 의 `?|` 는 글자 값과 목록의 글자 원소를 함께 본다(숫자 3 은 「3」 이 아니다) — 고칠
    때의 `_mapped` 와 같은 판정이라, 고른 줄은 모두 바뀐다."""
    return and_(
        ObjectInstance.type_id == owner_id,
        ObjectInstance.deleted_at.is_(None),
        ObjectInstance.properties[key].has_any(cast(sorted(values), ARRAY(Text))),
    )


def _count(db: Session, owner: ObjectType, key: str, value: str) -> int:
    """이 값을 담은 객체 수 — **객체를 싣지 않고 센다.**"""
    return int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(_holding(owner.id, key, [value]))
        )
        or 0
    )


#: 칸의 글자 값 — 객체마다 (id, 글자). 여러 값 칸은 원소마다 한 줄. 목록이 아닌 값은 원소를
#: 풀지 않는다(`CASE` — 거르기보다 풀기가 먼저 돌아도 오류가 나지 않게).
_HELD = """
    SELECT o.id, o.properties ->> CAST(:key AS text) AS v
      FROM objects o
     WHERE o.type_id = :type_id AND o.deleted_at IS NULL
       AND jsonb_typeof(o.properties -> CAST(:key AS text)) = 'string'
    UNION ALL
    SELECT o.id, e.item #>> '{}'
      FROM objects o
     CROSS JOIN LATERAL jsonb_array_elements(
           CASE WHEN jsonb_typeof(o.properties -> CAST(:key AS text)) = 'array'
                THEN o.properties -> CAST(:key AS text) ELSE '[]'::jsonb END
       ) AS e(item)
     WHERE o.type_id = :type_id AND o.deleted_at IS NULL
       AND jsonb_typeof(o.properties -> CAST(:key AS text)) = 'array'
       AND jsonb_typeof(e.item) = 'string'
"""
#: 값마다 그 값을 담은 객체 수 — 한 번 훑어 모두 센다(값마다 따로 세면 값 수만큼 훑는다).
_VALUE_COUNTS = text(
    f"SELECT held.v, count(DISTINCT held.id) FROM ({_HELD}) AS held "
    "WHERE held.v = ANY(CAST(:values AS text[])) GROUP BY held.v"
)
#: 고를 값에 없는 저장값 — 가나다 차례로 `:cap` 개까지.
_STRAYS = text(
    f"SELECT DISTINCT held.v FROM ({_HELD}) AS held "
    "WHERE held.v <> '' AND NOT (held.v = ANY(CAST(:values AS text[]))) "
    "ORDER BY held.v LIMIT :cap"
)


def _mapped(raw: Any, replace: Mapping[str, str]) -> Any:
    """칸의 값 하나를 `replace`(옛 글자 → 새 글자)대로 — 여러 값이면 원소마다."""
    if isinstance(raw, list):
        return [replace.get(item, item) if isinstance(item, str) else item for item in raw]
    return replace.get(raw, raw) if isinstance(raw, str) else raw


def _swap(raw: Any, old: str, new: str) -> Any:
    if isinstance(raw, list):
        return [new if item == old else item for item in raw]
    return new if raw == old else raw


def _rewrite(
    db: Session,
    user: User | None,
    owner: ObjectType,
    key: str,
    replace: Mapping[str, str],
    *,
    reason: str,
    progress: Progress = None,
    total: int = 0,
) -> int:
    """`key` 칸의 저장값을 `replace`(옛 글자 → 새 글자)대로 — 바꾼 객체 수. 커밋하지 않는다.

    덩어리마다 그 칸만 읽고 잠가(`FOR UPDATE` — 읽은 값을 남이 그 사이 못 고친다) 문장 하나로
    고치고(`rewrite.write_key`), 이력은 바뀐 칸만 덩어리째 남긴다(`audit.record_rows` —
    객체마다 바깥에 알리지 않는다. 부르는 쪽이 정의 한 줄로 알린다). 한 바퀴가 끝나면 처음부터
    다시 훑는다 — 작업으로 몇 분 도는 동안 옛 정의를 보고 옛 이름으로 들어온 객체가 지나간
    자리에 남지 않게(키 변경의 `rename._chunks` 와 같다)."""
    if not replace:
        return 0
    holding = _holding(owner.id, key, list(replace))
    value = ObjectInstance.properties[key]
    changed = 0
    for _ in range(SWEEPS):
        last: uuid.UUID | None = None
        swept = 0
        while True:
            stmt = (
                select(
                    ObjectInstance.id,
                    ObjectInstance.label,
                    ObjectInstance.owner_workspace_id,
                    value,
                )
                .where(holding)
                .order_by(ObjectInstance.id)
                .limit(CHUNK)
                .with_for_update()
            )
            if last is not None:
                stmt = stmt.where(ObjectInstance.id > last)
            rows = db.execute(stmt).all()
            if not rows:
                break
            writes: list[tuple[uuid.UUID, bool, Any]] = []
            history: list[tuple[uuid.UUID, str, uuid.UUID | None, dict[str, Any]]] = []
            for object_id, label, workspace_id, before in rows:
                after = _mapped(before, replace)
                if after == before:
                    continue
                writes.append((object_id, False, after))
                history.append(
                    (
                        object_id,
                        f"{owner.slug}:{label}",
                        workspace_id,
                        rewrite.changed_property(key, before, {key: after}),
                    )
                )
            if writes:
                rewrite.write_key(db, key, writes)
                audit.record_rows(
                    db,
                    action="object.update",
                    actor=user,
                    target_table="objects",
                    rows=history,
                    reason=reason,
                )
            swept += len(writes)
            last = rows[-1][0]
            if progress is not None:
                progress(f"저장값({owner.label})", min(changed + swept, total), total)
        changed += swept
        if not swept:
            break
    return changed


def plan_rename(
    db: Session, owner: ObjectType, definition: PropertyDef, from_value: str, to_value: str
) -> RenamePlan:
    plan = RenamePlan(from_value=from_value, to_value=to_value, objects_with_value=0)
    options = definition.enum_options or []
    if definition.data_type != "enum":
        plan.errors.append("고를 값이 있는 속성(enum)에만 씁니다.")
        return plan
    if from_value not in options:
        plan.errors.append(f"「{from_value}」 은 고를 값에 없습니다.")
    if not to_value.strip():
        plan.errors.append("새 이름이 비어 있습니다.")
    elif to_value in options and to_value != from_value:
        plan.errors.append(
            f"「{to_value}」 은 이미 있는 값입니다. 둘을 합치려면 먼저 저장된 값을 옮기세요."
        )
    plan.objects_with_value = _count(db, owner, definition.key, from_value)
    plan.restrictions = len(restrictions.rows_with(db, owner.id, definition.key, from_value))
    return plan


def rename_fingerprint(slug: str, key: str, plan: RenamePlan, *, interface: bool) -> str:
    """미리 본 이름 변경과 적용 직전이 같은가 — 작업의 적용이 본다. **수는 보지 않는다**(키
    변경의 `rename.fingerprint` 와 같다 — 값이 늘고 주는 타입에서 적용이 영영 막히지 않게).
    무엇을 무엇으로 · 막는 것만."""
    return _digest(
        {
            "what": ["interface_option" if interface else "option", slug, key],
            "values": [plan.from_value, plan.to_value],
            "errors": [bounded.without_counts(one) for one in plan.errors],
        }
    )


def _digest(body: dict[str, Any]) -> str:
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def apply_rename(
    db: Session,
    user: User,
    owner: ObjectType,
    definition: PropertyDef,
    from_value: str,
    to_value: str,
    *,
    plan: RenamePlan | None = None,
    progress: Progress = None,
) -> RenamePlan:
    """옵션 이름과 **저장된 값을 한 트랜잭션에** 바꾼다. 객체마다 기록이 남는다."""
    plan = rename_values(
        db, user, owner, definition, from_value, to_value, plan=plan, progress=progress
    )
    if not plan.errors:
        db.commit()
    return plan


def rename_values(
    db: Session,
    user: User,
    owner: ObjectType,
    definition: PropertyDef,
    from_value: str,
    to_value: str,
    *,
    plan: RenamePlan | None = None,
    progress: Progress = None,
) -> RenamePlan:
    """`apply_rename` 의 몸 — **커밋하지 않는다.** 인터페이스의 고를 값 이름을 바꿀 때 구현
    타입 전부를 **한 트랜잭션에** 바꾸려고 떼어 두었다(한 타입만 바뀌고 멈추면 같은 공통 속성이
    타입마다 다른 이름을 갖는다). `plan` 은 부르는 쪽이 방금 센 계획(다시 세지 않게) — 적용 뒤
    `objects_with_value` 는 실제로 바꾼 수다."""
    if plan is None:
        plan = plan_rename(db, owner, definition, from_value, to_value)
    if plan.errors:
        return plan
    plan.objects_with_value = rename_stored(
        db,
        user,
        owner,
        definition.key,
        from_value,
        to_value,
        progress=progress,
        total=plan.objects_with_value,
    )
    definition.enum_options = [
        to_value if one == from_value else one for one in definition.enum_options or []
    ]
    # 여러 값 칸의 기본값(목록)도 함께 — 같은 자리를 `_swap` 이 본다.
    definition.default_value = _swap(definition.default_value, from_value, to_value)
    # 상태 흐름(ADR 0121)의 걸음 · 처음 값 · 기록의 값도 새 이름으로 — 안 바꾸면 흐름이 옛
    # 이름의 값을 찾지 못해 모든 변경이 흐름 밖이 된다.
    flow_services.rename_value(db, definition.id, from_value, to_value)
    # 열람 제한(ADR 0112)의 값 규칙도 — 규칙은 값을 글자로 견주어, 안 바꾸면 그 순간부터 그
    # 값의 객체가 모두에게 보였다(2026-12-19 점검).
    restrictions.rename_value(db, owner.id, definition.key, from_value, to_value)
    audit.record(
        db,
        action="ontology.property.update",
        actor=user,
        target_table="property_defs",
        target_id=definition.id,
        target_label=f"{owner.slug}.{definition.key}",
        changes={"enum_option": {"before": from_value, "after": to_value}},
        reason=f"저장된 값 {plan.objects_with_value}개도 함께",
    )
    return plan


def rename_stored(
    db: Session,
    user: User | None,
    owner: ObjectType,
    key: str,
    from_value: str,
    to_value: str,
    *,
    progress: Progress = None,
    total: int = 0,
) -> int:
    """저장값만 `from_value` → `to_value` — 바꾼 객체 수. 커밋하지 않는다.

    인터페이스 판은 구현 타입을 다 바꾼 뒤 **커밋 바로 앞에서** 타입마다 이것을 한 번 더
    부른다 — 뒤 타입을 바꾸는 동안 앞서 끝낸 타입에 옛 이름으로 들어온 값이 남지 않게(키
    변경의 `rename.move_late` 와 같다)."""
    return _rewrite(
        db,
        user,
        owner,
        key,
        {from_value: to_value},
        reason=f"고를 값 이름 바꿈: {from_value} → {to_value}",
        progress=progress,
        total=total,
    )


# --- 승격 -----------------------------------------------------------------------


@dataclass
class PromoteOption:
    value: str
    action: str
    """`create`(코드표에 새로 만듦) · `reuse`(이미 있는 객체에 붙임)."""
    object_id: uuid.UUID | None
    objects_with_value: int


@dataclass
class PromotePlan:
    target_slug: str
    target_label: str
    target_new: bool
    options: list[PromoteOption] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _target(
    db: Session,
    *,
    existing_slug: str | None,
    new_slug: str | None,
    new_label: str | None,
) -> tuple[ObjectType | None, str, str, bool]:
    """(있는 타입 | None, slug, label, 새로 만드나)."""
    if existing_slug:
        found = db.scalar(select(ObjectType).where(ObjectType.slug == existing_slug))
        if found is None:
            raise Conflict(code("ONTOLOGY", 60), f"타입을 찾을 수 없습니다: {existing_slug}")
        if found.kind_class != "reference":
            raise Conflict(
                code("ONTOLOGY", 61),
                f"{found.label}은 코드표(reference)가 아닙니다. "
                "코드표 타입만 가리킬 수 있습니다.",
            )
        return found, found.slug, found.label, False
    if not new_slug or not new_label:
        raise Conflict(
            code("ONTOLOGY", 62),
            "연결할 코드표를 선택하거나, 새 코드표의 slug 와 이름을 주세요.",
        )
    slug = require_slug(new_slug, what="타입 slug")
    if db.scalar(select(ObjectType).where(ObjectType.slug == slug)) is not None:
        raise Conflict(
            code("ONTOLOGY", 63),
            f"이미 있는 slug 입니다: {slug}. 「기존 코드표에 연결」 을 사용하세요.",
        )
    # 타입 만들기 · 정의 가져오기와 같은 문턱 — 인터페이스와 slug 를 함께 쓰고, 객체 API 의
    # 고정 경로와 겹치는 이름은 못 쓴다. 승격만 이 둘을 안 봤다(2026-10-08).
    clash = interfaces.namespace_error(
        slug,
        as_kind="type",
        types=(),
        interfaces=set(db.scalars(select(ObjectInterface.slug))),
    )
    if clash:
        raise Conflict(code("ONTOLOGY", 5), clash)
    reserved = reserved_slug_error(slug, what="타입")
    if reserved:
        raise Conflict(code("ONTOLOGY", 91), reserved)
    return None, slug, new_label.strip(), True


def plan_promote(
    db: Session,
    owner: ObjectType,
    definition: PropertyDef,
    *,
    existing_slug: str | None,
    new_slug: str | None,
    new_label: str | None,
) -> PromotePlan:
    target, slug, label, is_new = _target(
        db, existing_slug=existing_slug, new_slug=new_slug, new_label=new_label
    )
    plan = PromotePlan(target_slug=slug, target_label=label, target_new=is_new)
    if definition.data_type != "enum":
        plan.errors.append("고를 값이 있는 속성(enum)만 승격합니다.")
        return plan
    options = list(definition.enum_options or [])
    if not options:
        plan.errors.append("고를 값이 하나도 없습니다.")
        return plan
    if flow_services.of_property(db, definition.id) is not None:
        # 상태 흐름(ADR 0121)은 선택 속성에만 둔다 — 승격하면 판정할 수 없게 된다. 말없이
        # 흐름을 지우면 쌓인 기록(흐름 밖 변경 · 머문 날)이 함께 사라진다.
        plan.errors.append(
            f"「{definition.label}」 에 상태 흐름이 있어 승격하지 않습니다 — 흐름을 먼저 "
            "삭제하세요(데이터 품질 · 타입의 속성 화면)."
        )
        return plan
    if restrictions.rules_on(db, owner.id, definition.key):
        # 열람 제한(ADR 0112)은 승격하면 뜻을 잃는다 — 칸 규칙은 참조 칸을 가리지 못하고(값이
        # 참조 색인에도 있다), 값 규칙은 선택할 값의 글자로 견주는데 저장값이 객체 id 가 된다.
        # 그대로 두면 가려 두었던 값 · 객체가 말없이 열린다.
        plan.errors.append(
            f"「{definition.label}」 에 열람 제한 규칙(칸 · 값)이 있어 승격하지 않습니다 — "
            "승격하면 그 규칙이 아무것도 가리지 못합니다. 정의 › 열람 제한에서 규칙을 먼저 "
            "삭제하세요."
        )
        return plan

    # 코드표의 객체는 id · 이름 · 식별자만 — 속성째 싣지 않는다.
    existing_by_label: dict[str, uuid.UUID] = {}
    if target is not None:
        for row_id, row_label, row_key in db.execute(
            select(ObjectInstance.id, ObjectInstance.label, ObjectInstance.key).where(
                ObjectInstance.type_id == target.id, ObjectInstance.deleted_at.is_(None)
            )
        ):
            existing_by_label.setdefault(row_label.strip(), row_id)
            if row_key:
                existing_by_label.setdefault(row_key, row_id)

    counts = _value_counts(db, owner, definition.key, options)
    for value in options:
        found = existing_by_label.get(value)
        plan.options.append(
            PromoteOption(
                value=value,
                action="reuse" if found else "create",
                object_id=found,
                objects_with_value=counts.get(value, 0),
            )
        )

    # 옵션에 없는데 저장돼 있는 값 — 옮길 곳이 없다. 조용히 두면 uuid 도 문자열도 아닌
    # 값이 참조 칸에 남는다.
    stray = _stray_values(db, owner, definition.key, set(options))
    if stray:
        more = " …" if len(stray) > STRAY_SHOWN else ""
        plan.errors.append(
            f"고를 값에 없는 저장값이 있습니다: {', '.join(stray[:STRAY_SHOWN])}{more}. "
            "먼저 그 객체들을 수정하거나 선택할 값에 추가하세요."
        )
    if target is not None and target.key_policy == "required":
        plan.errors.append(
            f"{target.label}은 식별자가 필수라 값 이름만으로는 객체를 못 만듭니다."
        )
    owner_of = managed.owner_of(target) if target is not None else ""
    missing = [one.value for one in plan.options if one.action == "create"]
    if owner_of and missing:
        # **허브가 관리하는 코드표에 객체를 만들면 잠금을 돌아간다** — 그 객체는 이 설치에서
        # 고치지도 지우지도 못하고, 다음 받기는 그것을 모른다(2026-10-08). 이미 있는 값에
        # 붙이기만 하는 승격은 된다(이 설치의 칸이 허브의 객체를 가리키는 것이다).
        plan.errors.append(
            f"{target.label if target else ''}은(는) {owner_of} 가 관리하는 코드표라 여기서 "
            f"객체를 만들지 않습니다 — 코드표에 없는 값: {', '.join(missing)}. "
            f"{owner_of} 에서 더한 뒤 받거나, 그 값을 먼저 정리하세요."
        )
    return plan


def _value_counts(
    db: Session, owner: ObjectType, key: str, values: Collection[str]
) -> dict[str, int]:
    """값마다 그 값을 담은 객체 수 — 한 번 훑어 모두 센다. 객체를 싣지 않는다."""
    if not values:
        return {}
    rows = db.execute(
        _VALUE_COUNTS, {"type_id": owner.id, "key": key, "values": sorted(set(values))}
    )
    return {str(value): int(count) for value, count in rows}


def _stray_values(db: Session, owner: ObjectType, key: str, allowed: set[str]) -> list[str]:
    """고를 값에 없는 저장값 — 가나다 차례로 `STRAY_SHOWN` 개 넘게까지(넘는지 알려고 하나 더).
    DB 안에서 고른다 — 그 칸이 있는 객체 전부를 속성째 싣지 않는다."""
    rows = db.scalars(
        _STRAYS,
        {"type_id": owner.id, "key": key, "values": sorted(allowed), "cap": STRAY_SHOWN + 1},
    )
    return [str(one) for one in rows]


def promote_fingerprint(slug: str, key: str, plan: PromotePlan) -> str:
    """미리 본 승격과 적용 직전이 같은가 — 작업의 적용이 본다. 수는 보지 않고
    (`rename_fingerprint` 와 같다), 사람이 읽고 고른 것을 본다: 어느 코드표에 · 값마다 새로
    만들지 붙일지 · 막는 것 · 알림."""
    return _digest(
        {
            "what": ["promote", slug, key, plan.target_slug, plan.target_label],
            "new": plan.target_new,
            "options": [
                [one.value, one.action, str(one.object_id or "")] for one in plan.options
            ],
            "errors": [bounded.without_counts(one) for one in plan.errors],
            "warnings": [bounded.without_counts(one) for one in plan.warnings],
        }
    )


def apply_promote(
    db: Session,
    user: User,
    owner: ObjectType,
    definition: PropertyDef,
    *,
    existing_slug: str | None,
    new_slug: str | None,
    new_label: str | None,
    nav_group_slug: str | None,
    plan: PromotePlan | None = None,
    progress: Progress = None,
) -> PromotePlan:
    """코드표 객체를 만들고, 정의를 참조로 바꾸고, 저장된 값을 옮긴다 — **한 트랜잭션.**
    `plan` 은 부르는 쪽이 방금 센 계획(다시 세지 않게)."""
    if plan is None:
        plan = plan_promote(
            db,
            owner,
            definition,
            existing_slug=existing_slug,
            new_slug=new_slug,
            new_label=new_label,
        )
    if plan.errors:
        return plan

    target = db.scalar(select(ObjectType).where(ObjectType.slug == plan.target_slug))
    if target is None:
        group_id = None
        if nav_group_slug:
            group = db.scalar(select(NavGroup).where(NavGroup.slug == nav_group_slug))
            group_id = group.id if group else None
        target = ObjectType(
            slug=plan.target_slug,
            label=plan.target_label,
            kind_class="reference",
            entry_policy="closed",
            key_policy="optional",
            nav_group_id=group_id,
            description=f"{owner.label}의 「{definition.label}」 에서 승격한 코드표.",
        )
        db.add(target)
        db.flush()
        audit.record(
            db,
            action="ontology.type.create",
            actor=user,
            target_table="object_types",
            target_id=target.id,
            target_label=target.slug,
            reason=f"{owner.slug}.{definition.key} 승격",
        )

    id_of: dict[str, str] = {}
    for index, option in enumerate(plan.options):
        if option.action == "reuse" and option.object_id is not None:
            id_of[option.value] = str(option.object_id)
            continue
        row = ObjectInstance(
            type_id=target.id,
            label=option.value,
            description="",
            properties={},
            owner_workspace_id=None,
            created_by_id=user.id,
        )
        db.add(row)
        db.flush()
        option.object_id = row.id
        id_of[option.value] = str(row.id)
        audit.record(
            db,
            action="object.create",
            actor=user,
            target_table="objects",
            target_id=row.id,
            target_label=f"{target.slug}:{row.label}",
            reason=f"{owner.slug}.{definition.key} 승격 (순서 {index + 1})",
        )

    # 저장값을 먼저 옮기고 정의는 그 뒤에 — 정의가 참조로 바뀌는 순간 트리거가 그 칸의 참조
    # 색인을 지금 값(객체 id)으로 세운다.
    moved = _rewrite(
        db,
        user,
        owner,
        definition.key,
        id_of,
        reason=f"「{definition.label}」 을 코드표 {target.label}(으)로 승격",
        progress=progress,
        total=sum(one.objects_with_value for one in plan.options),
    )

    definition.data_type = "object_ref"
    definition.ref_type_slug = target.slug
    definition.enum_options = None
    if isinstance(definition.default_value, str):
        definition.default_value = id_of.get(definition.default_value)
    elif isinstance(definition.default_value, list):
        # 여러 값 칸의 기본값은 목록이다 — 안 옮기면 옛 이름 목록이 참조 칸의 기본값으로 남아,
        # 그 칸을 비운 객체 만들기가 늘 422 였다(2026-10-08).
        moved_default = [
            id_of[one]
            for one in definition.default_value
            if isinstance(one, str) and one in id_of
        ]
        definition.default_value = moved_default or None
    audit.record(
        db,
        action="ontology.property.promote",
        actor=user,
        target_table="property_defs",
        target_id=definition.id,
        target_label=f"{owner.slug}.{definition.key}",
        changes={
            "data_type": {"before": "enum", "after": "object_ref"},
            "ref_type_slug": target.slug,
        },
        reason=f"저장된 값 {moved}개를 옮김",
    )
    db.commit()
    return plan
