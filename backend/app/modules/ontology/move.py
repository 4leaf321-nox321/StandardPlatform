"""객체를 다른 타입으로 옮기기 · 타입 합치기(ADR 0094).

AI 가 문서마다 정의를 만들면 같은 개념이 두 타입에 갈린다 — `협력사` 300건과 `공급사`
1,200건. 객체 합치기는 같은 타입끼리만 되고(OBJECTS-52), 다른 타입으로 옮기는 길이 없어
내보내서 다시 넣고 지우면 관계 · 별칭 · 이력 · 참조가 끊겼다. 여기서는 **객체 id 를 그대로
둔 채** 타입을 바꾼다 — 참조 칸 · 관계 · 첨부 · 문서 · 이력은 id 로 이어져 그대로 따라온다.

## 칸 대응

원 타입의 속성마다: 대상의 **같은 키**(모양이 같을 때), 대상의 다른 키(`mapping`), 대상에
**새로 만들기**(정의를 베낀다), **버림**(`null` — 사람이 적을 때만). 적지 않으면 같은 키 →
같은 이름 → 새로 만들기 차례로 고른다. 모양이 다르면(종류 · 단위 · 값 하나/여러 값 ·
가리키는 타입 · 대상에 없는 선택 값) 막는다 — 값을 바꾸는 일은 종류 변경(ADR 0007)의 몫이다.
문서 · 파일 속성은 같은 키로만(첨부 · 판 표가 키를 쥔다).

## 겹치는 객체

대상에 같은 식별자의 객체가 있으면 막는다 — `merge_duplicates` 면 옮긴 뒤(이제 같은
타입이다) 대상의 객체로 **병합**한다(객체 병합과 같은 함수, 참조 · 관계 · 별칭이
따라간다). 서로 다른 객체가 같은 별칭을 쓰면 막는다(타입 안에서 별칭은 하나다).

## 바꾸는 것 · 알리는 것

바꾼다: 객체(타입 · 값의 키 · 사람이 수정한 칸 표시), 별칭, 원 표와 맺은 관계의 끝, 뜻으로
찾기(다시 계산), 대상의 새 속성, 이 타입을 가리키던 참조 속성 · 행동 입력의 대상, 관계 종류의
끝(대상을 더한다), 못 찾은 말. 알린다: 원 타입에 남는 뷰 · 지표 · 장표 틀 · 뜻으로 찾기 대상 ·
웹훅, 대상의 필수 칸이 빈 객체, 개정 칸이 다른 계보, 공개 타입, 옮긴 객체가 따를 대상의 열람
제한. 원 타입은 빈 채로 남는다 — 삭제는 삭제 미리 보기로.

이력은 이 변경의 감사 기록(`ontology.type.move`)을 보고, 옮기기 전 기록(감사 기록의 이름표가
`<원 타입>:…`)의 키를 대상의 키로 읽는다 — 원 타입에서 키 · slug 를 바꾸기 전의 기록도 그 변경
기록을 거쳐서(`objects/history.KeyReader`).

## 열람 제한은 옮기지 않는다 — 대상이 덮지 않으면 막는다

열람 제한(ADR 0112)은 타입에 붙고 판정도 객체의 지금 타입으로 한다 — 옮긴 객체는 원 타입의
규칙을 벗고 대상의 규칙만 따른다. 원 타입의 규칙마다 대상에 같은 자리를 가리는 규칙이 있고 그
볼 수 있는 부서가 같거나 그 일부여야 옮긴다(`_restrictions`). 칸을 버려도 그 값은 이력에 원 키
그대로 남으므로 「칸」 규칙은 버리는 칸도 묻는다. 규칙을 대상으로 베끼지는 않는다 — 대상의
원래 객체에도 함께 적용되는 일이라 사람이 정한다.

## 바뀐 때(`updated_at`)는 옮긴 때로 올린다

「지난번 이후 바뀐 것」 을 읽는 쪽은 모두 `type_id + updated_at` 으로 묻는다 — 코어 API 의
`since` · 형제 SP 의 코어 구독 · 지표 증분 · 지도의 점. 처음에는 바뀐 때를 그대로 뒀는데(값이
안 바뀌었다고 봤다), 그러면 옮긴 객체가 그 누구에게도 안 보였다: 대상의 수신 시스템은 옮겨 온
객체를 영영 못 받고, 대상의 지표는 그것을 안 더했다(2026-11-28 점검). 객체의 타입 · 칸의 키가
바뀐 것은 받는 쪽에는 바뀐 것이다 — 그래서 같은 문장(`_MOVE`)에서 올린다.

원 타입 쪽은 객체가 떠나 「바뀐 것」 으로 물을 행이 없다. 그래서 **떠난 일을 따로 말한다** —
`Trail` 이 감사 기록으로 「이 타입의 객체는 지금 어디 있나」 를 답하고, 코어 API 는 원 타입에
`moved_to` · `moved_at` 을 싣고, 지표 증분은 그 타입을 읽는 지표를 전량으로 다시 센다.

계보 선(ADR 0041)의 낡음은 대상 타입에 개정 칸이 없으면 「원천의 바뀐 때 > 고정한 때」 다. 바뀐
때만 올리면 옮긴 객체를 원천으로 둔 계보 선이 전부 낡음이 된다 — 그래서 옮기기 전에 낡지 않던
선은 고정한 때도 옮긴 때로 함께 올린다(`_KEEP_PINS`, 판정을 옮기기 전 그대로 지킨다).
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, select, text, update
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.actions.models import ObjectAction
from app.modules.audit.models import AuditEntry
from app.modules.datasources.models import DataSource
from app.modules.flows.models import StateFlow
from app.modules.metrics.models import MetricDef
from app.modules.objects import lifecycle
from app.modules.objects.models import (
    ObjectAlias,
    ObjectInstance,
    ObjectLink,
    ObjectRef,
    ObjectRelation,
    SavedView,
    SearchMiss,
)
from app.modules.ontology import bounded, interfaces, restrictions
from app.modules.ontology.models import (
    DETACHED_KINDS,
    ObjectType,
    PropertyDef,
    RelationType,
    ViewRestriction,
)
from app.modules.ontology.rename import (
    Place,
    Progress,
    Rename,
    Walker,
    _areas,
    _chunks,
    _common_refusals,
    _metric_spec,
    _rule_conditions,
    _setter,
    _view_specs,
)
from app.modules.ontology.retype import KIND_LABELS
from app.modules.ontology.services import require_new_key
from app.modules.ontology.similar import norm
from app.modules.rules.models import DataRule
from app.modules.semantic.models import ObjectEmbedding, SemanticMark, SemanticTarget
from app.modules.slides.models import SlideTemplate
from app.modules.webhooks.models import Webhook
from app.shared.errors import AppError

#: 객체가 이만큼 넘으면 요청 안에서 안 옮기고 작업으로 — 키 변경 · 종류 변경과 같은 문턱.
INLINE_OBJECTS = 20_000
#: 계획에 견본으로 적는 겹침 수.
SAMPLES = 5
#: 정의를 베낄 때 옮기지 않는 칸.
_NOT_COPIED = {"id", "owner_kind", "owner_id", "created_at", "updated_at"}


@dataclass
class FieldMap:
    """칸 대응 한 줄."""

    source: str
    label: str
    target: str | None
    action: str
    """`same`(대상의 같은 키) · `map`(대상의 다른 키) · `create`(대상에 새로) ·
    `drop`(버림)."""
    values: int
    note: str = ""
    """막는 까닭 · 알아 둘 것 — 비어 있으면 그대로 옮긴다."""
    blocked: bool = False


@dataclass
class Plan:
    source: str
    target: str
    label: str
    objects: int = 0
    """옮길 객체(지운 것 포함 — 원 타입이 비어야 삭제된다)."""
    live: int = 0
    duplicates: int = 0
    """대상에 같은 식별자가 있는 객체 — `merge_duplicates` 면 병합한다."""
    fields: list[FieldMap] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    core_consumers: list[str] = field(default_factory=list)
    edits: list[Any] = field(default_factory=list, repr=False)
    pairs: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list, repr=False)
    """(옮길 객체, 병합될 대상 객체)."""
    dropped_aliases: list[uuid.UUID] = field(default_factory=list, repr=False)
    hints: list[Any] = field(default_factory=list, repr=False)
    """다른 타입의 뷰 · 지표가 옮긴 뒤 읽어야 할 주소로 고치는 일 — **옮기기는 하지 않는다**
    (경고로 알린다). 미리 보기의 흉내(`residual`)만 이것까지 해 보고 그래도 깨지는 것을
    센다."""
    carried: list[str] = field(default_factory=list)
    """정의 없이 남은 옛 값의 키 중 **그대로 옮기는 것** — 대상에 그 키의 속성이 없어 지금은 안
    보이지만, 대상에 그 키로 속성을 만들면 다시 보인다. 옮기기 기록에 싣는다(`revived` 가
    읽는다)."""

    def place(self, what: str, count: int) -> None:
        if count:
            self.places.append(Place(what, count))

    @property
    def keys(self) -> dict[str, str | None]:
        """값의 키 대응 — 버리면 None. 같은 키는 싣지 않는다."""
        return {
            one.source: one.target
            for one in self.fields
            if one.action == "drop" or (one.target and one.target != one.source)
        }


def _defs(db: Session, owner: ObjectType) -> dict[str, PropertyDef]:
    rows = db.scalars(
        select(PropertyDef)
        .where(PropertyDef.owner_kind == "type", PropertyDef.owner_id == owner.id)
        .order_by(PropertyDef.sort_order, PropertyDef.key)
    )
    return {one.key: one for one in rows}


def _shape(row: PropertyDef) -> str:
    kind = KIND_LABELS.get(row.data_type, row.data_type)
    return f"{kind} · {row.unit}" if row.data_type == "number" and row.unit else kind


def _mismatch(src: PropertyDef, dst: PropertyDef, source: str, target: str) -> str | None:
    """모양이 다르면 그 까닭 — 값을 바꾸지 않고 옮길 수 있으면 None."""
    if src.data_type != dst.data_type or (
        src.data_type == "number" and (src.unit or "") != (dst.unit or "")
    ):
        return (
            f"모양이 다릅니다({_shape(src)} → {_shape(dst)}) — 종류 변경으로 먼저 맞추십시오"
        )
    if bool(src.multi) != bool(dst.multi):
        return "값 하나 · 여러 값이 다릅니다"
    if src.data_type == "object_ref":
        mine = target if src.ref_type_slug == source else src.ref_type_slug
        if mine != dst.ref_type_slug:
            return f"가리키는 타입이 다릅니다({mine} → {dst.ref_type_slug})"
    return None


def _values(db: Session, type_id: uuid.UUID) -> dict[str, int]:
    """키마다 값이 있는 객체 수(지운 것 포함)."""
    rows = db.execute(
        text(
            "SELECT e.key, count(*) FROM objects o CROSS JOIN LATERAL jsonb_object_keys("
            "o.properties) e(key) WHERE o.type_id = :type_id GROUP BY 1"
        ),
        {"type_id": type_id},
    )
    return {str(key): int(count) for key, count in rows}


def _used_options(db: Session, type_id: uuid.UUID, key: str) -> set[str]:
    rows = db.execute(
        text(
            "SELECT DISTINCT CASE WHEN jsonb_typeof(o.properties -> CAST(:key AS text)) = "
            "'array' THEN a.v ELSE o.properties ->> CAST(:key AS text) END FROM objects o "
            "LEFT JOIN LATERAL jsonb_array_elements_text(CASE WHEN jsonb_typeof(o.properties "
            "-> CAST(:key AS text)) = 'array' THEN o.properties -> CAST(:key AS text) ELSE "
            "'[]'::jsonb END) a(v) ON true WHERE o.type_id = :type_id AND o.properties ? "
            "CAST(:key AS text)"
        ),
        {"type_id": type_id, "key": key},
    )
    return {str(one) for (one,) in rows if one is not None}


def _fields(
    db: Session,
    source: ObjectType,
    target: ObjectType,
    mapping: dict[str, str | None],
    out: Plan,
) -> None:
    mine, theirs = _defs(db, source), _defs(db, target)
    counts = _values(db, source.id)
    by_label = {norm(one.label): one for one in theirs.values()}
    taken: dict[str, str] = {}
    for key, src in mine.items():
        values = counts.get(key, 0)
        if key in mapping:
            wanted = mapping[key]
            if wanted is None:
                one = FieldMap(key, src.label, None, "drop", values)
                if values:
                    one.note = f"값 {values:,}건을 버립니다 — 되돌릴 수 없습니다"
                out.fields.append(one)
                continue
            dst = theirs.get(wanted)
            one = FieldMap(
                key, src.label, wanted, "same" if wanted == key and dst else "map", values
            )
            if dst is None:
                one.action = "create"
        elif key in theirs:
            one = FieldMap(key, src.label, key, "same", values)
        elif norm(src.label) in by_label and not _mismatch(
            src, by_label[norm(src.label)], source.slug, target.slug
        ):
            one = FieldMap(key, src.label, by_label[norm(src.label)].key, "map", values)
        else:
            one = FieldMap(key, src.label, key, "create", values)
        if one.action == "create" and one.target:
            # 대상에 **새로 만드는** 칸 — 화면 · 가져오기의 새 속성과 같은 규칙(모양 · 길이 ·
            # 플랫폼 칸과 겹치는 키). 전에는 그대로 만들어 `status` 가 생기거나 49자에서 DB
            # 오류(500)가 났다.
            problem = _new_key_problem(one.target)
            if problem:
                one.note, one.blocked = problem, True
                out.fields.append(one)
                continue
        dst = theirs.get(one.target or "")
        if src.data_type in DETACHED_KINDS and one.target != key:
            one.note = "문서 · 파일 속성은 같은 키로만 옮깁니다(첨부 · 판 표가 키를 쥔다)"
            one.blocked = True
        elif dst is not None:
            reason = _mismatch(src, dst, source.slug, target.slug)
            if reason:
                one.note, one.blocked = reason, True
            elif src.data_type == "enum" and values:
                missing = sorted(
                    _used_options(db, source.id, key) - set(dst.enum_options or [])
                )
                if missing:
                    shown = " · ".join(f"「{one}」" for one in missing[:8])
                    one.note = f"대상의 선택 값에 없는 값이 있습니다 — {shown}"
                    one.blocked = True
        if one.target:
            if one.target in taken:
                one.note = (
                    f"「{taken[one.target]}」 와 같은 대상 칸으로 갑니다 — 값이 섞입니다"
                )
                one.blocked = True
            taken[one.target] = key
        out.fields.append(one)
    # **정의 없이 남은 옛 값**(예전에 지운 속성의 저장값) — 그대로 옮기면 대상에 같은 키의 칸이
    # 있을 때 그 칸의 값으로 살아난다(키 변경은 이것을 막는다 — 옮기기도 같게).
    landing = set(theirs) | {
        one.target for one in out.fields if one.target and one.action != "drop"
    }
    orphans = {key: count for key, count in counts.items() if key not in mine}
    for key, count in sorted(orphans.items()):
        if key in mapping:
            if mapping[key] is None:
                out.fields.append(
                    FieldMap(
                        key,
                        f"(정의 없는 옛 값) {key}",
                        None,
                        "drop",
                        count,
                        note=f"정의 없이 남은 옛 값 {count:,}건을 버립니다",
                    )
                )
            else:
                out.errors.append(
                    f"정의 없이 남은 옛 값 「{key}」 은 버리기(null)만 적을 수 있습니다 — "
                    "살릴 "
                    "값이면 원 타입에 그 속성을 먼저 다시 만드십시오."
                )
        elif key not in landing:
            out.carried.append(key)
        else:
            out.errors.append(
                f"원 타입에 정의 없이 남은 옛 값 「{key}」({count:,}건 — 예전에 지운 속성의 "
                f"저장값)이 대상의 칸 「{key}」 과 겹칩니다 — 옮기면 그 칸의 값으로 "
                "살아납니다. "
                f'버리려면 mapping 에 {{"{key}": null}} 을 적으십시오.'
            )
    for one in out.fields:
        if one.blocked:
            out.errors.append(f"속성 「{one.label}」({one.source}): {one.note}")
    unknown = sorted(set(mapping) - set(mine) - set(orphans))
    if unknown:
        out.errors.append(f"원 타입에 없는 키를 적었습니다: {', '.join(unknown)}")


def _new_key_problem(key: str) -> str:
    """새로 만드는 속성 키의 문제 — 없으면 빈 글자."""
    try:
        require_new_key(key)
    except AppError as refused:
        return refused.message
    return ""


def _scope_clause(target: ObjectType, alias: Any, other: Any) -> Any:
    clause = alias.key == other.key
    if target.key_scope == "workspace":
        clause = and_(
            clause, alias.owner_workspace_id.is_not_distinct_from(other.owner_workspace_id)
        )
    return clause


def _duplicates(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """대상에 같은 식별자가 있는 살아 있는 객체 — 쌍을 적는다."""
    from sqlalchemy.orm import aliased

    moved, there = aliased(ObjectInstance), aliased(ObjectInstance)
    rows = db.execute(
        select(moved.id, there.id, moved.label, there.label, moved.key)
        .join(there, _scope_clause(target, moved, there))
        .where(
            moved.type_id == source.id,
            there.type_id == target.id,
            moved.deleted_at.is_(None),
            there.deleted_at.is_(None),
            moved.key.is_not(None),
        )
    ).all()
    seen: set[uuid.UUID] = set()
    for mid, tid, _mlabel, _tlabel, _key in rows:
        if mid not in seen:
            seen.add(mid)
            out.pairs.append((mid, tid))
    out.duplicates = len(out.pairs)
    if source.key_scope == "workspace" and target.key_scope != "workspace":
        # 범위가 **부서 → 전사**로 넓어진다 — 옮길 것끼리(부서가 다른) 같은 식별자가 있으면
        # 대상에서 같은 식별자가 둘 산다(유일은 서비스가 지킨다 — DB 제약이 아니다). 대상에
        # 이미 그 식별자의 객체가 있으면 둘 다 그 객체로 병합되어 겹치지 않는다(병합하지 않으면
        # 위의 「같은 식별자의 객체」 가 막는다). 범위가 부서인 대상은 부서마다 따로라 겹치지
        # 않는다.
        there = aliased(ObjectInstance)
        clashing = db.execute(
            select(ObjectInstance.key, func.count())
            .where(
                ObjectInstance.type_id == source.id,
                ObjectInstance.deleted_at.is_(None),
                ObjectInstance.key.is_not(None),
                ~select(there.id)
                .where(
                    there.type_id == target.id,
                    there.deleted_at.is_(None),
                    there.key == ObjectInstance.key,
                )
                .exists(),
            )
            .group_by(ObjectInstance.key)
            .having(func.count() > 1)
            .limit(6)
        ).all()
        if clashing:
            shown = " · ".join(f"{key}({count})" for key, count in clashing[:5])
            out.errors.append(
                f"옮길 객체끼리 같은 식별자가 부서마다 있습니다 — {shown}. 대상은 식별자가 "
                "전사에 하나인 타입이라 겹칩니다 — 식별자를 먼저 정리하십시오."
            )


def _aliases(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """같은 (kind, norm) 의 별칭이 대상에 있다 — 병합할 짝의 것이면 옮길 쪽을 버리고, 아니면
    막는다."""
    from sqlalchemy.orm import aliased

    mine, theirs = aliased(ObjectAlias), aliased(ObjectAlias)
    rows = db.execute(
        select(mine.id, mine.object_id, theirs.object_id, mine.value)
        .join(theirs, and_(mine.kind == theirs.kind, mine.norm == theirs.norm))
        .where(mine.type_id == source.id, theirs.type_id == target.id)
    ).all()
    partner = dict(out.pairs)
    clash: list[str] = []
    for alias_id, owner, other, value in rows:
        if partner.get(owner) == other:
            out.dropped_aliases.append(alias_id)
        else:
            clash.append(str(value))
    if clash:
        shown = ", ".join(f"「{one}」" for one in clash[:SAMPLES])
        out.errors.append(
            f"서로 다른 객체가 같은 별칭을 씁니다 {len(clash)}건 — {shown}. 타입 안에서 "
            "별칭은 "
            "하나라 옮기면 겹칩니다 — 한쪽 별칭을 정리하십시오."
        )


#: 빈 값 — 유일 검사가 보지 않는다(`require_unique_properties`).
_EMPTY = "('null'::jsonb, '\"\"'::jsonb, '[]'::jsonb)"
#: 옮긴 뒤 대상의 그 칸에 **살아서 남는 값**마다 한 줄 — (그 값을 들 객체, 부서, 값).
#: 병합되는 객체(`pairs`)는 짝의 칸이 비었을 때만 값이 짝으로 간다(`merge_into` 는 빈 칸만
#: 채운다) — 그때 그 값을 드는 것은 짝이다. 짝에 값이 있으면 옮길 쪽의 값은 사라진다.
_UNIQUE_MOVED = (
    "WITH pairs AS (SELECT * FROM unnest(CAST(:moved AS uuid[]), CAST(:into AS uuid[])) "
    "AS p(moved, into_id)), mine AS (SELECT coalesce(p.into_id, m.id) AS who, "
    "m.owner_workspace_id AS ws, m.properties -> CAST(:src AS text) AS v FROM objects m "
    "LEFT JOIN pairs p ON p.moved = m.id LEFT JOIN objects t ON t.id = p.into_id "
    "WHERE m.type_id = :source AND m.deleted_at IS NULL AND m.properties ? CAST(:src AS text) "
    f"AND m.properties -> CAST(:src AS text) NOT IN {_EMPTY} AND (p.into_id IS NULL OR "
    f"coalesce(t.properties -> CAST(:dst AS text), 'null'::jsonb) IN {_EMPTY})) "
)


def _unique(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """대상의 유일 칸에 같은 값이 둘 서는가 — 대상에 이미 있는 값과, 옮길 것끼리.

    유일의 범위는 대상의 식별자 범위를 따른다(`require_unique_properties`) — 부서인 대상이면
    부서가 다른 같은 값은 겹치지 않는다. 같은 대상 객체로 병합되는 것끼리도 겹치지
    않는다(하나가 된다). 전에는 값만 묶어, 부서 A 와 B 의 「S1」 을 범위가 부서인 대상으로 옮길
    때 「옮길 객체끼리 같은 값」 으로 막았다(2026-11-27 점검)."""
    unique = {one.key for one in _defs(db, target).values() if one.unique}
    scoped = target.key_scope == "workspace"
    same_ws = " AND x.owner_workspace_id IS NOT DISTINCT FROM e.ws" if scoped else ""
    for one in out.fields:
        if not one.target or one.target not in unique or one.action == "drop":
            continue
        params = {
            "target": target.id,
            "source": source.id,
            "src": one.source,
            "dst": one.target,
            "moved": [moved for moved, _ in out.pairs],
            "into": [into for _, into in out.pairs],
        }
        count = int(
            db.scalar(
                text(
                    _UNIQUE_MOVED + "SELECT count(DISTINCT e.who) FROM mine e JOIN objects x "
                    "ON x.type_id = :target AND x.deleted_at IS NULL AND x.id <> e.who AND "
                    "x.properties -> CAST(:dst AS text) = e.v" + same_ws
                ),
                params,
            )
            or 0
        )
        if count:
            out.errors.append(
                f"대상의 유일 칸 「{one.target}」 에 같은 값이 이미 있는 객체가 {count:,}건 "
                "있습니다 — 같은 것이면 겹치는 객체로 병합하거나 값을 정리하십시오."
            )
        # 옮길 것**끼리** 같은 값 — 원 타입에서는 유일이 아니었을 수 있다.
        among = int(
            db.scalar(
                text(
                    _UNIQUE_MOVED
                    + "SELECT count(*) FROM (SELECT 1 FROM mine GROUP BY v"
                    + (", ws" if scoped else "")
                    + " HAVING count(DISTINCT who) > 1) d"
                ),
                params,
            )
            or 0
        )
        if among:
            where = " 같은 부서 안에서" if scoped else ""
            out.errors.append(
                f"옮길 객체끼리{where} 대상의 유일 칸 「{one.target}」 에 같은 값을 가진 "
                f"묶음이 {among:,}개 있습니다 — 값을 먼저 정리하십시오."
            )


def _key_policy(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    base = select(func.count()).select_from(ObjectInstance)
    live = [ObjectInstance.type_id == source.id, ObjectInstance.deleted_at.is_(None)]
    if target.key_policy == "none":
        keyed = int(db.scalar(base.where(*live, ObjectInstance.key.is_not(None))) or 0)
        if keyed:
            out.errors.append(
                f"대상 {target.label}은(는) 식별자를 쓰지 않는 타입인데 옮길 객체 "
                f"{keyed:,}건에 "
                "식별자가 있습니다 — 대상의 식별자 정책을 먼저 바꾸십시오."
            )
    if target.key_policy == "required":
        keyless = int(db.scalar(base.where(*live, ObjectInstance.key.is_(None))) or 0)
        if keyless:
            out.errors.append(
                f"대상 {target.label}은(는) 식별자가 필수인데 옮길 객체 {keyless:,}건에 "
                "식별자가 "
                "없습니다 — 먼저 식별자를 채우십시오."
            )


def plan(
    db: Session,
    source: ObjectType,
    target: ObjectType,
    *,
    mapping: dict[str, str | None],
    merge_duplicates: bool,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> Plan:
    """원 타입의 객체를 대상 타입으로 — 아무것도 안 바꾸고 센다."""
    out = Plan(source.slug, target.slug, f"{source.label} → {target.label}")
    if source.id == target.id:
        out.errors.append("같은 타입입니다.")
        return out
    _common_refusals(db, source, out.errors, skip_job)
    _common_refusals(db, target, out.errors, skip_job)
    feeding = list(db.scalars(select(DataSource.name).where(DataSource.type_id == source.id)))
    if feeding:
        out.errors.append(
            f"데이터 소스 {', '.join(feeding)} 이(가) {source.label}에 넣는 중입니다 — 옮겨도 "
            "다음 "
            "동기화가 다시 만듭니다. 넣을 타입을 먼저 바꾸십시오."
        )

    out.objects = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.type_id == source.id)
        )
        or 0
    )
    out.live = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.type_id == source.id, ObjectInstance.deleted_at.is_(None))
        )
        or 0
    )
    _fields(db, source, target, mapping, out)
    _key_policy(db, source, target, out)
    _duplicates(db, source, target, out)
    if out.duplicates and not merge_duplicates:
        out.errors.append(
            f"대상에 같은 식별자의 객체가 {out.duplicates:,}건 있습니다 — 같은 것이면 "
            "「겹치는 "
            "객체 병합」 으로 옮긴 뒤 대상의 객체로 병합합니다(참조 · 관계 · 별칭이 "
            "따라갑니다)."
        )
    _aliases(db, source, target, out)
    _unique(db, source, target, out)

    out.place("옮길 객체(지운 것 포함)", out.objects)
    out.place("병합할 겹친 객체", out.duplicates if merge_duplicates else 0)
    out.place("대상에 새로 만들 속성", sum(one.action == "create" for one in out.fields))
    out.place("버리는 속성 값", sum(one.values for one in out.fields if one.action == "drop"))
    _definitions(db, source, target, out)
    _interface_ends(db, source, target, out)
    _addresses(db, source, target, out)
    _display(source, target, out)
    _leftovers(db, source, target, out)
    _restrictions(db, source, target, out)
    if source.core and consumers:
        # **수신 시스템에 실제로 일어나는 일**을 적는다 — 전에는 「사라집니다」 · 「새 객체를
        # 받습니다」 라고 했지만 옮긴 객체의 바뀐 때가 그대로라 어느 쪽도 일어나지 않았다
        # (2026-11-28 점검). 이제 원 타입에 `moved_to` 가 실리고 옮긴 객체는 대상의 「바뀐 것」
        # 으로 간다.
        out.core_consumers = consumers
        if target.core:
            told = (
                f"수신 시스템에는 이 객체들이 {target.label}({target.slug})(으)로 "
                "옮겨졌다고 알립니다(카탈로그 · 쪽의 `moved_to`). 연동 키트 2026-11-28 판 "
                f"이상과 코어 구독은 {source.label} 쪽을 비활성으로 두고 {target.label} "
                "로 받습니다 — 그 전 판의 키트는 아무것도 지우지 않고 「확인 필요」 로 "
                "멈춥니다(키트를 새로 받거나 --full --allow-shrink)"
            )
        else:
            told = (
                f"대상 {target.label}은(는) 공개하지 않은 타입이라 수신 시스템에서는 이 "
                "객체들이 사라집니다(옮겼다고만 알리고 어디로 갔는지는 밝히지 않습니다 — "
                "키트는 비활성으로 둡니다)"
            )
        out.warnings.append(
            f"{source.label}은(는) 외부에 공개 중입니다 — {told}. 통보를 확인하고 "
            "accept_core 로 적용하십시오."
        )
    if target.core:
        out.warnings.append(
            f"대상 {target.label}은(는) 외부에 공개 중입니다 — 옮긴 객체는 바뀐 때가 옮긴 "
            "때로 올라 수신 시스템이 "
            + ("「바뀐 것」 으로 다시 받습니다." if source.core else "새 객체로 받습니다.")
        )
    out.warnings.append(
        f"옮긴 뒤 「{source.label}」 타입은 빈 채로 남습니다 — 정리하려면 삭제 미리 보기로."
    )
    return out


def _definitions(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """대상의 새 속성 · 이 타입을 가리키던 참조 속성 · 행동 입력 · 관계 종류의 끝."""
    mine = _defs(db, source)
    created = [one for one in out.fields if one.action == "create" and not one.blocked]
    for one in created:
        src = mine[one.source]
        values = {
            column.key: copy.deepcopy(getattr(src, column.key))
            for column in PropertyDef.__table__.columns
            if column.key not in _NOT_COPIED
        }
        values["key"] = one.target
        if values.get("ref_type_slug") == source.slug:
            values["ref_type_slug"] = target.slug
        out.edits.append(lambda values=values: _create(db, target, values))

    refs = list(
        db.scalars(select(PropertyDef).where(PropertyDef.ref_type_slug == source.slug))
    )
    for row in refs:
        out.edits.append(_setter(row, "ref_type_slug", target.slug))
    out.place("이 타입을 가리키던 참조 속성(대상으로)", len(refs))

    # 행동(ADR 0121)의 입력이 가리키는 타입도 참조 속성처럼 대상으로 — slug
    # 바꾸기(`rename._action_parts`)와 같은 칸이다. 안 바꾸면 칸 「대체 부품」 은 대상을
    # 가리키는데 입력은 빈 원 타입을 가리켜, 값 지정 효과가 있는 행동은 모든 객체에서
    # 「실행 안 됨」(입력이 가리키는 타입과 칸이 가리키는 타입이 다름)이 되고, 관계 추가만
    # 하는 행동은 옮긴 객체를 입력으로 받지 못했다(대상 타입 검사, 2026-12-19 점검). 원
    # 타입에 남는 행동도 같게 — 그 칸은 이미 대상을 가리킨다.
    inputs = 0
    for action in db.scalars(select(ObjectAction).order_by(ObjectAction.label)):
        pointed = copy.deepcopy(list(action.inputs or []))
        hits = 0
        for item in pointed:
            if isinstance(item, dict) and item.get("ref_type_slug") == source.slug:
                item["ref_type_slug"] = target.slug
                hits += 1
        if hits:
            inputs += hits
            out.edits.append(_setter(action, "inputs", pointed))
    out.place("이 타입을 가리키던 행동 입력(대상으로)", inputs)

    ends = 0
    for kind in db.scalars(select(RelationType)):
        changed = False
        for name in ("src_type_slugs", "dst_type_slugs"):
            slugs = list(getattr(kind, name) or [])
            if source.slug in slugs and target.slug not in slugs:
                out.edits.append(_setter(kind, name, [*slugs, target.slug]))
                changed = True
        ends += changed
    out.place("관계 종류의 끝(대상을 더함)", ends)

    misses = int(
        db.scalar(
            select(func.count()).select_from(SearchMiss).where(SearchMiss.scope == source.slug)
        )
        or 0
    )
    out.place("못 찾은 말(별칭 후보)", misses)
    revision = source.revision_key
    if revision and out.keys.get(revision, revision) != target.revision_key:
        out.warnings.append(
            f"개정 칸이 다릅니다({source.label}.{source.revision_key} → 대상 "
            f"{target.revision_key or '없음'}) — 옮긴 객체를 원천으로 둔 계보 선의 낡음 "
            "판정이 "
            "대상의 개정 칸으로 바뀝니다."
        )


def _create(db: Session, target: ObjectType, values: dict[str, Any]) -> None:
    db.add(PropertyDef(owner_kind="type", owner_id=target.id, **values))


# --- 다른 곳이 원 타입을 보는 자리 -------------------------------------------------------
#
# 옮기기가 바꾸는 것은 원 타입을 **이름으로** 가리키는 정의뿐이다(참조 속성의 대상 · 관계
# 종류의 끝). 그 밖에 원 타입을 거쳐 읽는 자리 — 인터페이스로 원 타입을 받던 끝 · 다른 타입의
# 뷰 · 지표 · 장표 틀의 주소(`ref.vendor.country` · `in.협력사:vendor`) · 이름의 앞머리 · 이름
# 틀 — 는 옮긴 뒤 조용히 어긋났다(2026-12-05 점검). 계획이 그것을 미리 말한다.

#: 버리는 칸으로 가는 주소의 자리 — 주소를 걸을 때 표식으로만 쓴다.
_DROPPED = "<버림>"
#: 경고에 하나하나 적는 수 — 넘으면 「그 밖에 N개」.
_SHOWN = 10


@dataclass
class _Moving(Rename):
    """옮기기를 주소 걸음(`rename.Walker`)이 읽는 모양으로 — 원 타입의 칸은 대상의 키로(버리는
    칸은 `_DROPPED`), 원 타입의 slug 는 대상으로."""

    keys: dict[str, str | None] = field(default_factory=dict)

    def key(self, owner: str | None, key: str) -> str:
        if owner == self.type_slug and key in self.keys:
            return self.keys[key] or _DROPPED
        return key

    def slug(self, slug: str) -> str:
        return self.new if slug == self.old else slug


def _moved_ids(source: ObjectType) -> Any:
    return select(ObjectInstance.id).where(
        ObjectInstance.type_id == source.id, ObjectInstance.deleted_at.is_(None)
    )


def _interface_ends(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """원 타입이 **인터페이스로** 서던 자리 — 대상이 그 인터페이스를 구현하지 않으면 옮긴
    객체는 그 자리에 안 맞는다.

    참조 속성의 대상 · 관계 종류의 끝에 인터페이스(「거래처」)를 적었으면 그 인터페이스를
    구현한 타입이 선다. 원 타입은 구현하고 대상은 안 하면, 옮긴 객체를 가리키던 값 · 이어진
    관계가 정의 밖이 된다 — 저장할 때의 검사(`wrong_type_refs` · 관계의 끝)가 막는 바로 그
    모양을 옮기기가 만든다. 그런 값 · 관계가 있으면 **막고**, 없으면 「옮긴 뒤 새로 선택 ·
    등록할 수 없다」 고만 알린다. 원 타입을 이름으로 적은 끝은 옮기기가 대상을
    더하므로(`_definitions`) 여기서 안 본다.
    """
    ends = interfaces.load_ends(db)
    mine, theirs = ends.reach_of(source.slug), ends.reach_of(target.slug)
    gone = (mine - theirs) - {source.slug}
    if not gone:
        return

    def named(slugs: set[str]) -> str:
        return " · ".join(f"「{ends.labels.get(one, one)}」" for one in sorted(slugs))

    labels = dict(db.execute(select(ObjectType.id, ObjectType.label)).tuples().all())
    moved = _moved_ids(source)
    for prop in db.scalars(
        select(PropertyDef)
        .where(
            PropertyDef.owner_kind == "type",
            PropertyDef.data_type == "object_ref",
            PropertyDef.ref_type_slug.in_(sorted(gone)),
        )
        .order_by(PropertyDef.key)
    ):
        where = f"참조 속성 「{labels.get(prop.owner_id, '?')} · {prop.label}」({prop.key})"
        iface = named({prop.ref_type_slug or ""})
        why = (
            f"{where}은(는) 인터페이스 {iface} 을(를) 구현한 타입을 가리키는데 대상 "
            f"{target.label}은(는) 그것을 구현하지 않습니다"
        )
        count = bounded.count(
            db,
            select(ObjectRef.src_id).where(
                ObjectRef.src_type_id == prop.owner_id,
                ObjectRef.key == prop.key,
                ObjectRef.dst_id.in_(moved),
            ),
        )
        if count:
            out.errors.append(
                f"{why} — 옮긴 객체를 가리키는 값 {bounded.shown(count)}이(가) 그 속성의 대상 "
                f"밖이 됩니다. 대상이 {iface} 을(를) 구현하게 하거나 그 속성의 대상을 수정한 "
                "뒤 옮기십시오."
            )
        else:
            out.warnings.append(
                f"{why} — 옮긴 뒤에는 그 속성에서 옮긴 객체를 선택할 수 없습니다."
            )
    for kind in db.scalars(select(RelationType).order_by(RelationType.slug)):
        for side, slugs, column in (
            ("출발", kind.src_type_slugs, ObjectRelation.src_object_id),
            ("도착", kind.dst_type_slugs, ObjectRelation.dst_object_id),
        ):
            wanted = set(slugs or ())
            lost = wanted & gone
            if not lost or source.slug in wanted or wanted & theirs:
                continue
            why = (
                f"관계 종류 「{kind.label}」({kind.slug})의 {side} 끝은 인터페이스 "
                f"{named(lost)} 을(를) 구현한 타입인데 대상 {target.label}은(는) 그것을 "
                "구현하지 않습니다"
            )
            count = bounded.count(
                db,
                select(ObjectRelation.id).where(
                    ObjectRelation.relation == kind.slug, column.in_(moved)
                ),
            )
            if count:
                out.errors.append(
                    f"{why} — 옮긴 객체에 이어진 관계 {bounded.shown(count)}이(가) 그 끝에 "
                    "안 맞게 됩니다. 대상이 그 인터페이스를 구현하게 하거나 관계 종류의 끝에 "
                    "대상을 추가한 뒤 옮기십시오."
                )
            else:
                out.warnings.append(
                    f"{why} — 옮긴 뒤에는 옮긴 객체를 그 관계로 등록할 수 없습니다."
                )


def _changed_texts(before: Any, after: Any) -> list[tuple[str, str]]:
    """두 설정을 나란히 걸어 **바뀐 글자** — (전, 후)."""
    if isinstance(before, dict) and isinstance(after, dict):
        return [pair for key in before for pair in _changed_texts(before[key], after.get(key))]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [
            pair
            for one, two in zip(before, after, strict=True)
            for pair in _changed_texts(one, two)
        ]
    if isinstance(before, str) and isinstance(after, str) and before != after:
        return [(before, after)]
    return []


def _said(pairs: list[tuple[str, str]]) -> str:
    parts = [
        f"{old}(버리는 칸이라 옮긴 뒤 값이 없음)" if _DROPPED in new else f"{old} → {new}"
        for old, new in dict.fromkeys(pairs)
    ]
    return ", ".join(parts[:3]) + (f" 외 {len(parts) - 3}개" if len(parts) > 3 else "")


def _fixable(pairs: list[tuple[str, str]]) -> bool:
    """옮긴 뒤 읽을 주소로 고치면 되는가 — 버리는 칸을 읽는 주소는 고칠 곳이 없다(흉내에서도
    그대로 두어 「옮긴 뒤 깨집니다」 가 옛 주소로 말하게)."""
    return not any(_DROPPED in new for _old, new in pairs)


def _addresses(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """**다른 타입**의 뷰 · 지표 · 장표 틀 · 목록 화면이 원 타입을 거쳐 읽는 주소.

    `ref.vendor.country` 는 「공급사 칸이 가리키는 것의 국가」 다. 옮기면 그 칸은 대상을
    가리키는데(`_definitions`), 칸 대응이 `country → nation` 이면 대상에는 `country` 가 없다 —
    그 뷰는 옮긴 뒤 열면 오류이고, 지표는 계산이 실패한다. `in.협력사:vendor`(협력사의 vendor
    칸이 가리키는 것)는 옮긴 뒤 아무것도 안 나온다(협력사가 빈다). 주소는 **바꾸지 않고** 옮긴
    뒤 읽어야 할 주소를 경고로 알린다 — 원 타입에 걸린 뷰 · 지표 · 장표 틀은 `_leftovers` 가
    따로 말한다."""
    moving = _Moving("move", source.slug, source.slug, target.slug, keys=out.keys)
    walker = Walker(db, moving)
    types = {one.id: one for one in db.scalars(select(ObjectType))}
    found: list[str] = []

    for view in db.scalars(select(SavedView).order_by(SavedView.name)):
        owner = types.get(view.type_id)
        if owner is None or owner.id == source.id:
            continue
        query, summary = _view_specs(view, walker, owner.slug)
        pairs = _changed_texts(view.query or {}, query) + _changed_texts(
            view.summary or {}, summary
        )
        if pairs:
            found.append(f"저장된 뷰 「{view.name}」({owner.label}): {_said(pairs)}")
            if _fixable(pairs):
                out.hints.append(_setter(view, "query", query))
                out.hints.append(_setter(view, "summary", summary))
    # 데이터 규칙(ADR 0120) — 저장된 뷰의 조건과 같은 모양이다.
    for rule in db.scalars(select(DataRule).order_by(DataRule.name)):
        owner = types.get(rule.type_id)
        if owner is None or owner.id == source.id:
            continue
        before = list(rule.conditions or [])
        after = _rule_conditions(before, walker, owner.slug)
        pairs = _changed_texts(before, after)
        if pairs:
            found.append(f"데이터 규칙 「{rule.name}」({owner.label}): {_said(pairs)}")
            if _fixable(pairs):
                out.hints.append(_setter(rule, "conditions", after))
    # 행동(ADR 0121 2단계)의 「실행할 수 있을 때」 도 같은 모양이다.
    for action in db.scalars(select(ObjectAction).order_by(ObjectAction.label)):
        owner = types.get(action.type_id)
        if owner is None or owner.id == source.id:
            continue
        before = list(action.conditions or [])
        after = _rule_conditions(before, walker, owner.slug)
        pairs = _changed_texts(before, after)
        if pairs:
            found.append(f"행동 「{action.label}」({owner.label}): {_said(pairs)}")
            if _fixable(pairs):
                out.hints.append(_setter(action, "conditions", after))
    for metric in db.scalars(select(MetricDef).order_by(MetricDef.label)):
        owner = types.get(metric.source_type_id)
        if owner is None or owner.id == source.id:
            continue
        spec = _metric_spec(metric.spec or {}, walker, owner.slug)
        pairs = _changed_texts(metric.spec or {}, spec)
        if pairs:
            found.append(f"지표 「{metric.label}」({owner.label}): {_said(pairs)}")
            if _fixable(pairs):
                out.hints.append(_setter(metric, "spec", spec))
    rooted: list[str] = []
    for template in db.scalars(select(SlideTemplate).order_by(SlideTemplate.name)):
        pairs = []
        for area in template.areas or []:
            if not isinstance(area, dict):
                continue
            if area.get("type_slug") == source.slug:
                rooted.append(f"「{template.name}」")
                continue
            pairs += _changed_texts(area, _areas([area], moving, walker)[0])
        if pairs:
            found.append(f"장표 틀 「{template.name}」: {_said(pairs)}")
    # 목록 화면의 트리 — 트리를 세운 타입만(`ref:<타입>.<키>` 로 원 타입의 칸을 읽는 것).
    for owner, relation in _trees(types.values()):
        moved_to = walker.tree_relation(relation)
        if owner.id != source.id and moved_to != relation:
            found.append(f"{owner.label} 목록 화면의 트리: {_said([(relation, moved_to)])}")

    if found:
        shown = found[:_SHOWN]
        more = f" 그 밖에 {len(found) - _SHOWN}곳." if len(found) > _SHOWN else ""
        out.warnings.append(
            f"원 타입 {source.label}을(를) 거쳐 읽는 주소가 {len(found)}곳 있습니다 — 옮긴 "
            f"뒤에는 {target.label}의 칸으로 읽어야 하는데 옮기기는 주소를 바꾸지 않습니다. "
            f"옮긴 뒤 수정하십시오: {' / '.join(shown)}.{more}"
        )
    if rooted:
        names = " · ".join(dict.fromkeys(rooted))
        out.warnings.append(
            f"장표 틀 {names}의 영역이 원 타입 {source.label}의 객체를 봅니다 — 옮긴 뒤에는 "
            f"비므로 그 영역의 타입을 {target.label}(으)로 수정하십시오."
        )


def _trees(types: Iterable[ObjectType]) -> list[tuple[ObjectType, str]]:
    """참조 칸으로 세운 트리(`list_view.tree.relation` 이 `ref:` 로 시작)가 있는 타입."""
    out: list[tuple[ObjectType, str]] = []
    for owner in types:
        view = owner.list_view if isinstance(owner.list_view, dict) else {}
        tree = view.get("tree")
        relation = tree.get("relation") if isinstance(tree, dict) else None
        if isinstance(relation, str) and relation.startswith("ref:"):
            out.append((owner, relation))
    return out


_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def _display(source: ObjectType, target: ObjectType, out: Plan) -> None:
    """옮긴 객체가 **보이는 이름** — 앞머리(`label_prefix`)와 이름 틀(`title_template`)은
    타입의 것이라, 옮기면 대상의 규칙으로 보인다. 칸 대응으로 키가 바뀌는 것은 같은 것으로
    본다."""
    keys = out.keys

    def mapped_prefix(value: str) -> str:
        if value.startswith("properties."):
            key = value.split(".", 1)[1]
            return f"properties.{keys.get(key, key) or ''}"
        return value

    before, after = mapped_prefix(source.label_prefix or ""), target.label_prefix or ""
    if before != after:
        said = (
            f"「{source.label_prefix}」 의 값을 이름 앞에 붙였는데"
            if source.label_prefix
            else "이름 앞에 아무것도 붙이지 않았는데"
        )
        then = (
            f"「{target.label_prefix}」 의 값을 붙입니다"
            if target.label_prefix
            else "붙이지 않습니다"
        )
        out.warnings.append(
            f"앞머리가 바뀝니다 — {source.label}은(는) {said} 대상 {target.label}은(는) "
            f"{then}. 옮긴 객체가 목록 · 트리 · 참조 링크에서 다르게 보입니다."
        )
    template = _PLACEHOLDER.sub(
        lambda found: "{" + (keys.get(found.group(1), found.group(1)) or found.group(1)) + "}",
        source.title_template or "",
    )
    if template != (target.title_template or ""):
        out.warnings.append(
            f"이름 틀이 바뀝니다 — {source.label} 「{source.title_template or '없음'}」 → "
            f"대상 {target.label} 「{target.title_template or '없음'}」. 옮긴 객체의 이름은 "
            "대상의 규칙을 따릅니다."
        )


def residual(db: Session, out: Plan) -> list[str]:
    """옮긴 뒤 **새로 깨지는** 뷰 · 지표 — 세이브포인트 안에서 정의를 바꾸고(새 속성 · 참조
    속성의 대상 · 관계 종류의 끝) 경고가 알린 주소까지 고쳐 본 뒤 되돌린다(`retype.breaking`,
    키 변경의 `rename.residual` 과 같다). 그래도 깨지는 것은 주소로 못 고치는 것이다(끝이
    여럿이 된 관계 등). **미리 보기에서만** 부른다 — 지문은 이것을 더하기 전에 센다."""
    from app.modules.ontology import retype

    def mutate() -> None:
        for edit in [*out.edits, *out.hints]:
            edit()

    # 옮기기가 고치는 정의는 원 타입에서 한 걸음 안(그것을 가리키는 칸 · 관계 종류)과 대상의
    # 것뿐이다 — 둘에서 걸음으로 닿지 않는 뷰 · 지표는 다시 짓지 않는다(`retype._around`).
    near = {out.source, out.target}
    return [f"옮긴 뒤 깨집니다 — {one}" for one in retype.breaking(db, mutate, near=near)]


def _leftovers(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """원 타입에 남는 것 — 바꾸지 않고 알린다."""
    parts: list[str] = []
    for label, count in (
        (
            "저장된 뷰",
            db.scalar(
                select(func.count())
                .select_from(SavedView)
                .where(SavedView.type_id == source.id)
            ),
        ),
        (
            "지표",
            db.scalar(
                select(func.count())
                .select_from(MetricDef)
                .where(MetricDef.source_type_id == source.id)
            ),
        ),
        (
            "장표 틀",
            db.scalar(
                select(func.count())
                .select_from(SlideTemplate)
                .where(SlideTemplate.subject_type_id == source.id)
            ),
        ),
        (
            "데이터 규칙",
            db.scalar(
                select(func.count()).select_from(DataRule).where(DataRule.type_id == source.id)
            ),
        ),
        (
            "상태 흐름",
            db.scalar(
                select(func.count())
                .select_from(StateFlow)
                .where(StateFlow.type_id == source.id)
            ),
        ),
        (
            "행동",
            db.scalar(
                select(func.count())
                .select_from(ObjectAction)
                .where(ObjectAction.type_id == source.id)
            ),
        ),
    ):
        if count:
            parts.append(f"{label} {count}개")
    if db.get(SemanticTarget, source.id) is not None:
        parts.append("뜻으로 찾기 대상")
    hooks = sum(source.slug in (one.type_slugs or []) for one in db.scalars(select(Webhook)))
    if hooks:
        parts.append(f"웹훅 {hooks}개")
    if parts:
        out.warnings.append(
            f"{source.label}에 걸린 {' · '.join(parts)}은(는) 원 타입에 남습니다 — 대상에서 "
            "다시 "
            "만들거나 정리하십시오."
        )
    required = [
        one
        for one in _defs(db, target).values()
        if one.required
        and not any(f.target == one.key and f.action != "drop" for f in out.fields)
    ]
    if required and out.live:
        out.warnings.append(
            f"대상의 필수 칸 {', '.join(one.label for one in required)} 이(가) 옮긴 객체 "
            f"{out.live:,}"
            "건에서 비게 됩니다 — 그 객체를 수정할 때 채우라고 거절됩니다."
        )


# --- 열람 제한(ADR 0112) -----------------------------------------------------------------
#
# 규칙은 타입에 붙고 판정도 객체의 **지금 타입**으로 한다(`viewlimits`) — 옮긴 객체는 원
# 타입의 규칙을 벗고 대상의 규칙만 따른다. 처음에는 이것을 세지도 알리지도 않아, 규칙 없는
# 대상으로 옮기면 원 타입에서 가려 두었던 객체 · 칸이 모든 사람 · AI 토큰 · 내보내기 · 검색에
# 열렸다(2026-12-19 점검). 규칙을 대상으로 베끼지는 않는다 — 대상의 원래 객체에도 함께
# 적용되는 일이라 사람이 정한다. 대상의 규칙이 원 규칙을 **덮지 않으면 막고**, 대상에 먼저
# 추가할 규칙을 말한다.
#
# 「덮는다」 는 옮긴 뒤 새로 보게 되는 사람이 없다는 것이다 — 원 규칙마다 대상에 같은 자리를
# 가리는 규칙이 있고, 그 볼 수 있는 부서가 원 규칙의 부서와 같거나 그 일부여야 한다:
#
#     타입 전부        대상의 「타입 전부」
#     칸              옮긴 뒤 그 값이 놓일 대상 키의 「칸」 — 대응한 칸은 대상의 키, 버리는
#                     칸 · 정의 없는 칸은 원 키 그대로(아래)
#     값이 맞는 객체    값마다 대응하는 대상 칸의 같은 값 규칙, 또는 대상의 「타입 전부」
#
# 「칸」 은 **이력**까지 본다 — 칸을 버려도 그 값은 옮기기 전 기록에 남고, 이력은 칸 대응에
# 있는 키만 대상의 키로 읽어(`objects/history.KeyReader` — 원 타입에서 키 · slug 를 바꾸기 전의
# 기록은 옮길 때의 키로 먼저 읽는다) 버린 칸 · 정의 없는 칸은 옮길 때의 원 키 그대로 보이며,
# 가리기는 대상의 규칙으로만 한다(`history._masked`). 처음에는 버리는 칸과 정의도 저장값도
# 없는 칸의 「칸」 규칙을 묻지 않아, 버리고 옮기면 원 타입에서 가려 두었던 값이 허용 부서 밖
# 사람의 이력(바뀐 칸 · 그때의 값)에 열렸다(2026-12-19 검토). 지금 저장값이 없어도 이력에는
# 있을 수 있다 — 감사 기록을 훑어 확인하지는 않는다(규모가 크다).
#
# 부서가 같은 것만 받으면, 대상이 이미 더 좁게 가린 경우에도 막혀 대상의 규칙을 원 규칙만큼
# 넓히라고 시키는 꼴이 된다 — 그러면 대상의 원래 객체가 그 부서에 열린다. 「칸」 은
# 「타입 전부」 가 덮지 못한다 — 타입 · 값 규칙에는 소유 부서 예외가 있다(`viewlimits`
# 머리말). 값이 지금 없어도 막는다 — 규칙은 그 칸 · 타입을 가리겠다는 설치의 정책이고, 옮긴
# 뒤 대상에 들어올 값도 같은 정책을 따라야 한다. 정의도 저장값도 없는 칸의 「값이 맞는 객체」
# 만 건너뛴다 — 맞는 객체가 없어 지금도 아무것도 가리지 않고, 값 규칙은 이력의 칸을 가리지
# 않는다(객체를 통째로 가린다).

#: 계획의 「바뀌는 자리」 — 원 타입의 규칙은 그대로 남고, 옮긴 객체는 대상의 규칙을
#: 따른다.
RESTRICTION_PLACE = "원 타입의 열람 제한(옮긴 객체는 대상의 규칙을 따름)"


def _rules_of(db: Session, type_id: uuid.UUID) -> list[ViewRestriction]:
    return list(
        db.scalars(
            select(ViewRestriction)
            .where(ViewRestriction.type_id == type_id)
            .order_by(ViewRestriction.created_at, ViewRestriction.id)
        )
    )


def _seen_text(ids: Iterable[str], named: Mapping[str, str]) -> str:
    return " · ".join(named.get(one, "(삭제된 부서)") for one in ids) or "없음"


def _where(labels: Mapping[str, str], key: str) -> str:
    """「단가(unit_price)」 — 이름이 없으면 키만."""
    label = labels.get(key, key)
    return f"{label}({key})" if label != key else key


def _rule_text(
    rule: ViewRestriction, labels: Mapping[str, str], named: Mapping[str, str]
) -> str:
    """「값이 맞는 객체」 보안등급(level) = 대외비(볼 수 있는 부서: 보안팀) — 계획의 문구."""
    seen = f"(볼 수 있는 부서: {_seen_text(rule.workspace_ids or [], named)})"
    if rule.kind == "type":
        return f"「타입 전부」{seen}"
    if rule.kind == "field":
        return f"「칸」 {_where(labels, rule.key)}{seen}"
    values = " · ".join(rule.values or [])
    return f"「값이 맞는 객체」 {_where(labels, rule.key)} = {values}{seen}"


def _uncovered(
    rule: ViewRestriction,
    landing: str | None,
    theirs: list[ViewRestriction],
    seen_by: Callable[[ViewRestriction], frozenset[str]],
) -> list[str] | None:
    """대상의 규칙이 원 규칙 하나를 덮나 — 덮으면 None, 아니면 덮이지 않은 값(값 규칙)이나 빈
    목록. `landing` 은 원 칸이 옮겨 갈 대상의 칸(버리면 None).

    「칸」 은 버려도 묻는다 — 이력에는 그 값이 원 키 그대로 남는다(위 머리말). 그 키를 가리는
    대상의 「칸」 규칙이 덮으면 옮긴다."""
    wanted = seen_by(rule)

    def covers(one: ViewRestriction) -> bool:
        return bool(seen_by(one) <= wanted)

    whole = any(one.kind == "type" and covers(one) for one in theirs)
    if rule.kind == "type":
        return None if whole else []
    if rule.kind == "field":
        shown_as = rule.key if landing is None else landing
        if any(one.kind == "field" and one.key == shown_as and covers(one) for one in theirs):
            return None
        return []
    if whole:
        return None
    if landing is None:
        return list(rule.values or [])
    rows = [one for one in theirs if one.kind == "row" and one.key == landing and covers(one)]
    missing = [
        value
        for value in rule.values or []
        if not any(value in (one.values or []) for one in rows)
    ]
    return missing or None


def _restrictions(db: Session, source: ObjectType, target: ObjectType, out: Plan) -> None:
    """원 타입의 열람 제한 수 · 대상이 덮지 않는 규칙(막는다) · 옮긴 객체가 따를 대상의
    규칙."""
    mine, theirs = _rules_of(db, source.id), _rules_of(db, target.id)
    out.place(RESTRICTION_PLACE, len(mine))
    if not mine and not theirs:
        return
    ids = sorted({one for rule in (*mine, *theirs) for one in rule.workspace_ids or []})
    named = {str(one.id): one.name for one in restrictions._named(db, ids)}

    def seen_by(rule: ViewRestriction) -> frozenset[str]:
        # 지워진 부서의 id 는 아무도 안 맞는다 — 없는 셈 친다.
        return frozenset(one for one in rule.workspace_ids or [] if one in named)

    source_defs = _defs(db, source)
    source_labels = {key: one.label for key, one in source_defs.items()}
    target_defs = _defs(db, target)
    target_labels = {key: one.label for key, one in target_defs.items()}
    name_keys = restrictions.name_keys(target)
    landings: dict[str, str | None] = {one.source: one.target for one in out.fields}
    for rule in mine:
        if rule.kind == "row" and rule.key not in landings and rule.key not in out.carried:
            # 정의도 저장값도 없는 칸의 값 규칙(예전에 삭제한 속성) — 맞는 객체가 없다. 「칸」
            # 규칙은 건너뛰지 않는다 — 그 칸의 값이 이력에 남아 있을 수 있다(위 머리말).
            continue
        # 원 칸이 옮겨 갈 대상의 칸 — 칸 대응에 없는 키(정의 없이 남은 옛 값)는 키 그대로 간다.
        landing = landings.get(rule.key, rule.key) if rule.kind != "type" else None
        missing = _uncovered(rule, landing, theirs, seen_by)
        if missing is None:
            continue
        seen = _seen_text(rule.workspace_ids or [], named)
        if len(rule.workspace_ids or []) > 1:
            seen += " 또는 그중 일부"
        need = f"볼 수 있는 부서: {seen}"
        # 「타입 전부」 · 「칸」 은 (타입 · 칸)마다 하나라, 대상에 넓은 것이 있으면 추가가
        # 아니라 수정이다 — 그러면 대상의 원래 객체도 함께 좁아진다.
        narrowed = " — 수정하면 대상의 원래 객체도 함께 좁아집니다"
        if any(one.kind == "type" for one in theirs):
            whole = (
                f"대상 {target.label}의 「타입 전부」 규칙의 볼 수 있는 부서를 {seen}(으)로 "
                "수정"
            )
            whole_note = narrowed
        else:
            whole = f"대상 {target.label}에 「타입 전부」 규칙({need})을 추가"
            whole_note = ""
        where = _where(target_labels, landing) if landing is not None else ""
        values = f"값 {' · '.join(missing)}, {need}"
        if rule.kind == "type":
            todo = f"옮기기 전에 {whole}하십시오{whole_note}"
        elif rule.key not in source_defs:
            # 예전에 삭제한 속성에 남은 규칙 — 속성을 삭제해도 규칙과 저장값 · 이력은 남고
            # 규칙이 그 값을 계속 가린다. 옮기면 남은 값과 이력의 값은 원 키 그대로 간다(버려도
            # 이력에는 남는다) — 남은 값을 버리라고 권하면 안 된다(2026-12-19 검토).
            if rule.kind == "field":
                lost = "그 칸의 값(이력 · 남은 저장값)"
                again = f"「칸」 규칙({need})을 추가하십시오"
            else:
                lost = "남은 값으로 가려 두던 객체"
                again = (
                    f"「값이 맞는 객체」 규칙({values})을 추가하거나, {whole}하십시오"
                    f"{whole_note}"
                )
            todo = (
                f"원 타입에 칸 {rule.key} 의 정의가 없습니다(예전에 삭제한 속성의 규칙) — "
                f"옮긴 뒤에는 {lost}을(를) 대상에서 가릴 수 없습니다. 규칙이 필요 없으면 원 "
                "타입에서 삭제한 뒤 옮기거나, 원 타입에 그 속성을 다시 만들어 대상의 칸에 "
                f"대응(mapping)하고 그 칸에 {again}"
            )
        elif landing is None and rule.kind == "field":
            todo = (
                f"칸 {_where(source_labels, rule.key)}을(를) 버려도 이력에 남은 그 값은 옮긴 "
                "뒤 대상의 규칙으로 가려지지 않습니다 — 대상의 칸에 대응(mapping)하고 그 칸에 "
                f"「칸」 규칙({need})을 추가하거나, 규칙이 필요 없으면 원 타입에서 삭제한 뒤 "
                "옮기십시오"
            )
        elif landing is None:
            todo = (
                f"칸 {_where(source_labels, rule.key)}을(를) 버리면 그 값으로 가려 두던 "
                "객체를 대상에서 가릴 수 없습니다 — 칸을 버리지 말고 대상의 칸에 같은 값 "
                f"규칙을 추가하거나, 옮기기 전에 {whole}하십시오{whole_note}"
            )
        elif rule.kind == "field" and landing in name_keys:
            todo = (
                f"대상 {target.label}의 칸 {where}은(는) 이름 틀 · 앞머리 · 개정 칸에 쓰여 "
                "가릴 수 없습니다 — 다른 칸으로 대응(mapping)하거나 대상의 이름 설정에서 먼저 "
                "빼십시오"
            )
        elif landing not in target_defs:
            # 옮기기가 새로 만드는 칸 — 지금은 대상에 그 칸이 없어 규칙을 둘 수 없다.
            then = (
                f"「칸」 규칙({need})을 추가하십시오"
                if rule.kind == "field"
                else f"「값이 맞는 객체」 규칙({values})을 추가하거나, {whole}하십시오"
                f"{whole_note}"
            )
            todo = (
                f"대상 {target.label}에는 칸 {landing} 이(가) 아직 없습니다(옮기기가 새로 "
                f"만듭니다) — 옮기기 전에 대상에 그 속성을 추가하고 {then}"
            )
        elif rule.kind == "field":
            there = any(one.kind == "field" and one.key == landing for one in theirs)
            todo = (
                f"옮기기 전에 대상 {target.label}의 칸 {where}의 「칸」 규칙의 볼 수 있는 "
                f"부서를 {seen}(으)로 수정하십시오{narrowed}"
                if there
                else f"옮기기 전에 대상 {target.label}의 칸 {where}에 「칸」 규칙({need})을 "
                "추가하십시오"
            )
        else:
            todo = (
                f"옮기기 전에 대상 {target.label}의 칸 {where}에 「값이 맞는 객체」 "
                f"규칙({values})을 추가하거나, {whole}하십시오{whole_note}"
            )
        out.errors.append(
            f"열람 제한 {_rule_text(rule, source_labels, named)}이(가) 옮긴 객체에는 적용되지 "
            f"않습니다 — 옮긴 객체는 대상의 규칙만 따릅니다. {todo}(정의 › 열람 제한)."
        )
    if theirs and out.objects:
        shown = " / ".join(_rule_text(one, target_labels, named) for one in theirs[:_SHOWN])
        more = f" 그 밖에 {len(theirs) - _SHOWN}개." if len(theirs) > _SHOWN else ""
        out.warnings.append(
            f"옮긴 객체는 대상 {target.label}의 열람 제한을 따릅니다 — {shown}.{more} 원 "
            "타입에서 보던 사람도 이 규칙의 볼 수 있는 부서가 아니면 옮긴 뒤에는 그 객체 · "
            "칸을 볼 수 없습니다."
        )


# --- 적용 ------------------------------------------------------------------------

#: 옮기는 문장 — 타입 · 값의 키 · 사람이 수정한 칸 표시, 그리고 **바뀐 때**(`now()`, ORM 의
#: `onupdate` 와 같은 값). 바뀐 때를 그대로 두면 「지난번 이후」 로 묻는 쪽(코어 API · 코어
#: 구독 · 지표 증분 · 지도의 점)이 옮긴 객체를 못 본다(머리말).
_MOVE = text(
    "UPDATE objects o SET type_id = :target, updated_at = now(), "
    "properties = (SELECT coalesce(jsonb_object_agg(coalesce(m.value #>> '{}', e.key), "
    "e.value), '{}'::jsonb) FROM jsonb_each(o.properties) e LEFT JOIN jsonb_each(CAST(:map AS "
    "jsonb)) m ON m.key = e.key WHERE m.value IS NULL OR m.value <> 'null'::jsonb), "
    "human_edits = CASE WHEN o.human_edits IS NULL THEN NULL ELSE (SELECT coalesce("
    "jsonb_object_agg(CASE WHEN e.key LIKE 'properties.%' THEN 'properties.' || coalesce("
    "m.value #>> '{}', substr(e.key, 12)) ELSE e.key END, e.value), '{}'::jsonb) FROM "
    "jsonb_each(o.human_edits) e LEFT JOIN jsonb_each(CAST(:map AS jsonb)) m ON 'properties.' "
    "|| m.key = e.key WHERE m.value IS NULL OR m.value <> 'null'::jsonb) END "
    "WHERE o.id = ANY(:ids)"
)

#: 계보 선의 고정한 때를 옮긴 때로 — **`_MOVE` 앞에** 돈다(옛 바뀐 때를 읽는다). 대상
#: 타입에 개정 칸이 없으면 낡음은 「원천의 바뀐 때 > 고정한 때」 라, 바뀐 때만 올리면 옮긴
#: 객체를 원천으로 둔 계보 선이 전부 낡음이 된다. 옮기기 전에 그 식으로 낡지 않던 선만
#: 올린다 — 낡았던 선은 바뀐 때가 더 올라 낡은 채다. 선의 바뀐 때(`updated_at`)는
#: 그대로(`lineage._write_pin` 과 같다).
_KEEP_PINS = {
    end: text(
        "UPDATE object_relations r SET pinned_at = now() FROM objects o "
        f"WHERE o.id = ANY(:ids) AND r.{end}_object_id = o.id "
        "AND r.relation = ANY(CAST(:kinds AS text[])) AND r.pinned_at IS NOT NULL "
        "AND NOT coalesce(o.updated_at > r.pinned_at, false)"
    )
    for end in ("src", "dst")
}


def apply(
    db: Session,
    user: User,
    source: ObjectType,
    target: ObjectType,
    out: Plan,
    *,
    progress: Progress,
) -> dict[str, Any]:
    """계획대로 옮긴다 — 부르는 쪽이 커밋한다. 돌려주는 것: 옮긴 수 · 병합한 수 · 원 타입의
    id(`from_id` — 감사 기록에 실린다)."""
    for edit in out.edits:
        edit()
    db.flush()
    if out.dropped_aliases:
        db.execute(delete(ObjectAlias).where(ObjectAlias.id.in_(out.dropped_aliases)))
    keymap = json.dumps(out.keys, ensure_ascii=False)
    # 대상이 개정 칸으로 낡음을 보면 고정한 때는 판정에 안 든다 — 바뀐 때로 보는 때만 지킨다.
    lineage: dict[str, list[str]] = {"src": [], "dst": []}
    if not target.revision_key:
        for slug, end in db.execute(
            select(RelationType.slug, RelationType.lineage_source).where(
                RelationType.lineage_source.in_(("src", "dst"))
            )
        ):
            lineage[end].append(slug)
    done = 0
    for ids in _chunks(db, source.id, ObjectInstance.id.is_not(None)):
        for end, kinds in lineage.items():
            if kinds:
                db.execute(_KEEP_PINS[end], {"ids": ids, "kinds": kinds})
        db.execute(_MOVE, {"target": target.id, "map": keymap, "ids": ids})
        db.execute(
            update(ObjectAlias).where(ObjectAlias.object_id.in_(ids)).values(type_id=target.id)
        )
        for model in (ObjectEmbedding, SemanticMark):
            db.execute(delete(model).where(model.object_id.in_(ids)))
        db.execute(
            update(ObjectLink)
            .where(ObjectLink.src_id.in_(ids), ObjectLink.src_type == source.slug)
            .values(src_type=target.slug)
        )
        db.execute(
            update(ObjectLink)
            .where(ObjectLink.dst_id.in_(ids), ObjectLink.dst_type == source.slug)
            .values(dst_type=target.slug)
        )
        done += len(ids)
        if progress is not None:
            progress("객체 옮기기", done, out.objects)
    db.execute(
        text(
            "DELETE FROM search_misses o WHERE o.scope = :old AND EXISTS (SELECT 1 FROM "
            "search_misses n WHERE n.scope = :new AND n.norm = o.norm)"
        ),
        {"old": source.slug, "new": target.slug},
    )
    db.execute(
        update(SearchMiss).where(SearchMiss.scope == source.slug).values(scope=target.slug)
    )
    db.expire_all()
    merged = 0
    for moved_id, into_id in out.pairs:
        moved, into = db.get(ObjectInstance, moved_id), db.get(ObjectInstance, into_id)
        if moved is None or into is None or moved.deleted_at is not None:
            continue
        lifecycle.merge_into(db, user, moved, target, into, inline=False)
        merged += 1
        if progress is not None:
            progress("겹친 객체 병합", merged, len(out.pairs))
    # 원 타입의 id 를 함께 돌려준다 — 부르는 쪽이 감사 기록(`ontology.type.move`)에 그대로
    # 싣는다. 원 타입을 slug 로만 적으면, 지운 뒤 같은 slug 로 만든 새 타입이 그 옮기기를
    # 물려받는다(`Trail`).
    return {"moved": done, "merged": merged, "from_id": str(source.id)}


def fingerprint(out: Plan) -> str:
    """미리 본 계획과 적용 직전 계획이 같은가 — 작업의 적용 · 요청의 `expected_fingerprint` 가
    본다.

    **사람이 고른 것을 본다** — 칸 대응, **버리는 값의 수**(되돌릴 수 없다), **병합할 짝**(옮긴
    뒤 대상의 그 객체로 합친다 — 되돌릴 수 없다), 경고 · 오류(수는 지운다). 전에는 짝을 안
    넣어, 병합 3건을 읽고 고른 적용이 그 사이 대상에 같은 식별자가 들어와 2만 건을 병합하는
    계획에도 그대로 통했다(2026-11-28 점검). **수의 흔들림은 보지 않는다** — 옮길 객체 · 칸마다
    값의 수를 넣었더니, 대상에 동기화가 잦으면 계획 작업과 적용 작업 사이에 늘 바뀌어 적용이
    영영 JOBS-20 이었다."""
    import hashlib

    from app.modules.ontology import bounded

    pairs = hashlib.sha256()
    for moved, into in sorted((str(a), str(b)) for a, b in out.pairs):
        pairs.update(f"{moved}>{into};".encode())
    body: dict[str, Any] = {
        "what": [out.source, out.target],
        "fields": [
            [f.source, f.target, f.action, f.blocked, f.values if f.action == "drop" else None]
            for f in out.fields
        ],
        "pairs": [len(out.pairs), pairs.hexdigest()],
        "warnings": [bounded.without_counts(one) for one in out.warnings],
        "errors": [bounded.without_counts(one) for one in out.errors],
    }
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


# --- 옮긴 자취 — 읽는 쪽 ------------------------------------------------------------
#
# 옮기기는 감사 기록 하나(`ontology.type.move` — 대상은 `target_id`, 원 타입은 그때의 slug 로
# `changes.from` · 이름표 「<원> → <대상>」, 이 판부터는 원 타입의 id 도 `changes.from_id`)만
# 남긴다. 「이 타입의 객체는 지금 어디 있나」 · 「이 타입에서 지난번 이후 옮겨 간 · 옮겨 온
# 일이 있나」 를 그 기록에서 읽는다 — 코어 API 의 `moved_to`, 지표 증분, 코어 구독이 같은 답을
# 쓴다.

#: 옮긴 길을 따라갈 단계 — A → B → C … (이력 `objects/history.MOVE_HOPS` 와 같은 값).
MOVE_HOPS = 6

#: (slug, 이 차례 뒤부터, 이 차례 앞까지) — 한 타입이 그 slug 를 쥐었던 동안.
Span = tuple[str, int | None, int | None]


@dataclass(frozen=True)
class Moved:
    """옮기기 한 번 — 감사 기록 하나."""

    seq: int
    """감사의 차례 — 때(`created_at`)는 트랜잭션 시작 시각이라 차례는 이것으로 가른다."""
    at: datetime
    source: str
    """그때의 원 타입 slug."""
    source_id: uuid.UUID | None
    """원 타입의 id — 이 판 전의 기록에는 없다(그때는 slug 로만 맞춘다)."""
    target_id: uuid.UUID | None
    target: str
    """그때의 대상 slug."""


@dataclass(frozen=True)
class Departure:
    """한 타입의 객체가 **지금 있는 곳** — 마지막으로 떠난 일을 그 뒤의 옮기기까지 따라간
    끝."""

    at: datetime
    """이 타입에서 마지막으로 옮겨 간 때(감사 기록의 때)."""
    to_id: uuid.UUID | None
    """끝 타입 — 지운 타입이면 None."""
    to_slug: str
    """끝 타입의 지금 slug(지운 타입이면 기록의 slug)."""


def _uuid(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


class Trail:
    """옮기기 · 타입 slug 변경 · 타입 삭제의 감사 기록을 **한 번** 읽어 둔 것.

    **원 타입은 id 로 맞춘다** — 이 판부터 옮기기 기록에 원 타입의 id(`from_id`)를 남긴다.
    그 전의 기록은 그때의 slug 로만 적혀 있어, 타입마다 「언제부터 언제까지 어느 slug 였나」 를
    세워 맞춘다(slug 변경 기록, `objects/routes._slug_spans` 와 같은 규칙 — 차례로 가른다).
    그 동안의 **앞은 다른 타입이 그 slug 를 내놓은 때로 막는다**(지움 · slug 변경) — 열어 두면
    옮긴 원 타입을 지우고 같은 slug 로 새 타입을 만들었을 때 새 타입이 옛 옮기기를
    물려받았다(`moved_to` 가 실리고, 코어 구독이 새 타입의 객체를 사용 중지했다 — 2026-11-28
    검토). 기록은 옮기기 · slug 변경 · 삭제마다 한 줄이라 몇 줄 안 된다."""

    def __init__(self, db: Session) -> None:
        self.moves: list[Moved] = []
        for seq, at, target_id, label, origin, origin_id, landed in db.execute(
            select(
                AuditEntry.seq,
                AuditEntry.created_at,
                AuditEntry.target_id,
                AuditEntry.target_label,
                AuditEntry.changes["from"].astext,
                AuditEntry.changes["from_id"].astext,
                AuditEntry.changes["to"].astext,
            )
            .where(AuditEntry.action == "ontology.type.move")
            .order_by(AuditEntry.seq)
        ):
            head, _, tail = (label or "").partition(" → ")
            self.moves.append(
                Moved(
                    seq=int(seq),
                    at=at,
                    source=str(origin or head),
                    source_id=_uuid(origin_id),
                    target_id=target_id,
                    target=str(landed or tail),
                )
            )
        self.renames: dict[uuid.UUID, list[tuple[int, str]]] = {}
        #: slug → (내놓은 차례, 내놓은 타입) — 지움 · slug 변경. 동안의 앞을 막는다.
        self.released: dict[str, list[tuple[int, uuid.UUID]]] = {}
        #: 지운 타입 → 지운 차례 — 지운 타입의 동안의 뒤를 막는다.
        self.deleted: dict[uuid.UUID, int] = {}
        self.slugs: dict[uuid.UUID, str] = {}
        if not self.moves:
            return
        for action, seq, type_id, label, old in db.execute(
            select(
                AuditEntry.action,
                AuditEntry.seq,
                AuditEntry.target_id,
                AuditEntry.target_label,
                AuditEntry.changes["from"].astext,
            )
            .where(AuditEntry.action.in_(("ontology.type.rename", "ontology.type.delete")))
            .order_by(AuditEntry.seq)
        ):
            if type_id is None:
                continue
            if action == "ontology.type.rename":
                self.renames.setdefault(type_id, []).append((int(seq), str(old or "")))
                gone = str(old or "")
            else:
                self.deleted[type_id] = int(seq)
                gone = str(label or "")
            if gone:
                self.released.setdefault(gone, []).append((int(seq), type_id))
        self.slugs = dict(db.execute(select(ObjectType.id, ObjectType.slug)).tuples().all())

    def _spans(self, type_id: uuid.UUID | None, slug: str) -> list[Span]:
        """이 타입이 slug 를 쥐었던 동안들 — 지운 타입이면 기록의 slug 하나(지운 차례까지).
        동안의 앞은 다른 타입이 그 slug 를 마지막으로 내놓은 차례로 막는다."""
        raw: list[Span] = []
        if type_id is None or type_id not in self.slugs:
            raw.append((slug, None, self.deleted.get(type_id) if type_id else None))
        else:
            after: int | None = None
            for seq, old in self.renames.get(type_id, []):
                if old:
                    raw.append((old, after, seq))
                after = seq
            raw.append((self.slugs[type_id], after, None))
        out: list[Span] = []
        for name, after, before in raw:
            others = [
                seq
                for seq, who in self.released.get(name, [])
                if who != type_id and (before is None or seq < before)
            ]
            floor = max([one for one in (after, *others) if one is not None], default=None)
            out.append((name, floor, before))
        return out

    def _from(self, one: Moved, type_id: uuid.UUID | None, spans: list[Span]) -> bool:
        """그 옮기기의 원 타입이 이 타입인가 — id 가 적혀 있으면 id 로, 없으면 slug
        동안으로."""
        if one.source_id is not None:
            return one.source_id == type_id
        return _within(one, spans)

    def out_of(self, type_id: uuid.UUID | None, slug: str) -> list[Moved]:
        """이 타입에서 **옮겨 간** 일 — 차례대로."""
        spans = self._spans(type_id, slug)
        return [one for one in self.moves if self._from(one, type_id, spans)]

    def touching(self, type_ids: set[uuid.UUID], after: datetime) -> list[Moved]:
        """`after` 뒤에 이 타입들에서 옮겨 갔거나 이 타입들로 옮겨 온 일."""
        found: dict[int, Moved] = {}
        for type_id in type_ids:
            if type_id not in self.slugs:
                continue
            for one in self.out_of(type_id, self.slugs[type_id]):
                found[one.seq] = one
        for one in self.moves:
            if one.target_id in type_ids:
                found[one.seq] = one
        return [one for _seq, one in sorted(found.items()) if one.at > after]

    def left(self, object_type: ObjectType) -> Departure | None:
        """이 타입의 객체가 옮겨 간 곳 — 옮긴 적이 없거나 **다시 돌아왔으면** None.

        마지막으로 떠난 일에서 시작해, 그 객체들이 닿은 타입에서 **그 뒤에** 처음 떠난 일을
        따라간다(A → B 뒤에 B → C 면 A 의 객체는 C 에 있다 — 옮기기는 타입의 객체 전부를
        옮긴다). 닿은 타입에서 그 앞에 떠난 일은 그 객체들과 상관없다."""
        outs = self.out_of(object_type.id, object_type.slug)
        if not outs:
            return None
        first = outs[-1]
        at_id, at_slug, seq = first.target_id, first.target, first.seq
        for _hop in range(MOVE_HOPS):
            following = next(
                (one for one in self.out_of(at_id, at_slug) if one.seq > seq), None
            )
            if following is None:
                break
            at_id, at_slug, seq = following.target_id, following.target, following.seq
        if at_id == object_type.id:
            return None
        known = at_id is not None and at_id in self.slugs
        return Departure(
            at=first.at,
            to_id=at_id if known else None,
            to_slug=self.slugs[at_id] if known and at_id is not None else at_slug,
        )


def public_departure(db: Session, object_type: ObjectType) -> Departure | None:
    """이 타입의 객체가 옮겨 갔고 **옮길 때 이 타입이 공개(코어)였으면** 그 끝 — 아니면 None.

    공개 타입에서 옮기면 카탈로그가 원 타입에 `moved_at` · `moved_to` 를 싣는다(ADR 0102 §4).
    공개를 해제하거나 타입을 지우면 그 기록도 카탈로그에서 빠진다 — 그 전에 한 번도 받지 않은
    연동 키트 · 코어 구독은 옛 행을 살아 있는 채로 둔다. 삭제 미리 보기가 그것을 알린다.

    옮길 때 공개였나는 공개를 켜고 끈 기록(`ontology.type.core` — 화면 · 정의 가져오기가
    남긴다)으로 읽는다: 옮긴 뒤 첫 기록의 `was`, 없으면 지금 값."""
    trail = Trail(db)
    gone = trail.left(object_type)
    if gone is None:
        return None
    last = trail.out_of(object_type.id, object_type.slug)[-1]
    was = db.scalar(
        select(AuditEntry.changes["was"].astext)
        .where(
            AuditEntry.action == "ontology.type.core",
            AuditEntry.target_id == object_type.id,
            AuditEntry.seq > last.seq,
        )
        .order_by(AuditEntry.seq)
        .limit(1)
    )
    public = was == "true" if was is not None else bool(object_type.core)
    return gone if public else None


def _within(one: Moved, spans: list[Span]) -> bool:
    """그 옮기기의 원 타입이 이 slug 동안의 것인가(원 타입 id 가 없는 옛 기록)."""
    return any(
        one.source == name
        and (after is None or one.seq > after)
        and (before is None or one.seq < before)
        for name, after, before in spans
    )
