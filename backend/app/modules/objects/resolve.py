"""이름 → 객체 **해소**, 그리고 **빈 결과의 이유**.

두 가지를 여기 둔다. 둘 다 「사람이 아니라 기계(AI)가 읽는 답」 을 만드는 일이고,
둘 다 **틀린 답보다 「모른다」 가 낫다** 는 같은 원칙 위에 서 있다.

## 해소 — 짐작하지 않는다

이름으로 무언가를 가리키는 자리(참조 칸·관계 잇기·찾기)에서, 모델은 목록의 **첫
줄을 집는다 — 틀린 줄도 첫 줄이면 집는다.** 그래서 목록을 주지 않고 판정을 준다:

    exact        하나로 정해졌다. 이 id 로 써라.
    candidates   여럿이다. **쓰지 말고** 사람에게 어느 것인지 물어라.
    none         없다. 새로 만들지, 오타인지 사람에게 물어라.

맞춰 보는 차례는 좁은 것부터다 — 식별자 → 별칭·외부 식별자 → 이름 → 포함.
앞 단계에서 정해지면 뒤는 안 본다(「Ansys」 라는 식별자가 있는데 이름에 「Ansys」 가
들어간 것 열둘 때문에 흐려지면 안 된다). **포함으로 하나만 걸려도 `exact` 가 아니다**
— 포함은 짐작이고, 짐작을 `exact` 로 부르면 그 짐작이 그대로 저장된다.

## 진단 — 「없다」 와 「안 보인다」 와 「조건이 좁다」 는 다른 일이다

목록이 0건이면 모델은 그것을 「그런 것은 없다」 로 읽고, 없는 것을 새로 만든다.
셋을 갈라 말한다:

    empty_type   이 타입에 객체가 하나도 없다 — 채울 때다
    not_visible  있지만 안 보인다(내 부서 밖 · 열람 제한) — 권한 문제지 데이터 문제가 아니다
    filters      조건이 좁다 — **어느 조건을 빼면 몇 건인지**까지 말한다

안 보이는 까닭은 갈라 말한다(`hidden_by`) — 부서 범위는 그 부서의 관리자가, 열람 제한은
시스템 관리자가 정한다. 늘 「내 부서 밖」 이라고 말하던 때는 열람 제한에 걸린 사람의 AI 가
권한 없는 부서 관리자에게 요청하라고 안내했다(2026-12-19 점검 A25).

조건마다 「이것만 빼면 n 건」 과 함께 **「그 칸이 비어 있어 빠진 것 k 건」** 을 센다.
조건에 안 맞아 빠진 것과 값이 없어서 빠진 것은 다른 일이고, 그 둘을 한 덩어리로
0 이라 말하면 모델은 「조건에 맞는 것이 없다」 고 단정한다 — **모르는 것은 모른다고
말해야 다음 물음이 나온다.**
"""

from __future__ import annotations

import difflib
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import String, func, literal_column, select, true
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects import aliases, system
from app.modules.objects.models import NORMALIZED_KEY_SQL, ObjectAlias, ObjectInstance
from app.modules.objects.scope import Scope, as_scope
from app.modules.objects.services import (
    bigram_plan,
    containing_ids,
    relevance_order,
    word_patterns,
)
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import viewlimits
from app.shared.permissions import (
    UNSEEN_DEPARTMENT,
    UNSEEN_RESTRICTION,
    sees_everything,
    unseen_causes,
    visible_owner_clause,
)
from app.shared.text import clean, compare_key

CANDIDATE_CAP = 20
"""후보를 몇 개까지 보여 줄지. 더 많으면 고르라는 말 자체가 무의미하다 —
그때는 조건을 더 달라고 한다."""


@dataclass
class Hit:
    id: uuid.UUID
    key: str | None
    label: str
    aliases: list[str] = field(default_factory=list)
    status: str = "active"
    matched_by: str = "label"
    hint: str = ""
    type_slug: str = ""
    """어느 타입의 객체인가 — 인터페이스로 물으면 후보가 여러 타입에서 온다."""
    score: float | None = None
    """`near` 의 비슷함(pg_trgm, 0~1) — 그 밖은 없다."""


@dataclass
class Resolution:
    match: str
    """`exact` · `candidates` · `none`."""
    object: Hit | None = None
    candidates: list[Hit] = field(default_factory=list)
    hint: str = ""
    truncated: bool = False
    near: list[Hit] = field(default_factory=list)
    """`none` 일 때만 — 글자가 비슷한 **짐작**(축 타입, `misses.similar`). 후보(`candidates`)가
    아니다: 사람에게 보이고 고르게 한다."""


def _hit(row: ObjectInstance, how: str, names: list[str], type_slug: str = "") -> Hit:
    return Hit(
        id=row.id,
        key=row.key,
        label=row.label,
        aliases=names,
        status=row.status,
        matched_by=how,
        type_slug=type_slug,
    )


def _hits(
    db: Session, rows: list[ObjectInstance], how: str, scope: Scope | None = None
) -> list[Hit]:
    names = aliases.human_of(db, [row.id for row in rows])
    slug_of = {one.id: one.slug for one in scope.types} if scope is not None else {}
    return [
        _hit(row, how, names.get(row.id, []), slug_of.get(row.type_id, "")) for row in rows
    ]


def _visible(user: User, scope: Scope) -> Any:
    return select(ObjectInstance).where(
        scope.clause(),
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )


def _decide(
    db: Session,
    rows: list[ObjectInstance],
    how: str,
    *,
    sure: bool,
    scope: Scope | None = None,
) -> Resolution:
    """한 단계의 결과를 판정으로. `sure=False` 면 하나뿐이어도 후보다(포함 단계).

    인터페이스로 물으면 **식별자가 타입마다 유일**이라 같은 식별자가 두 타입에 있을 수 있다 —
    그때도 짐작하지 않고 후보로 돌려준다(어느 타입의 것인지 `type_slug` 에 적힌다)."""
    hits = _hits(db, rows[:CANDIDATE_CAP], how, scope)
    if len(rows) == 1 and sure:
        return Resolution(match="exact", object=hits[0], hint="하나로 정해졌습니다.")
    return Resolution(
        match="candidates",
        candidates=hits,
        truncated=len(rows) > CANDIDATE_CAP,
        hint=(
            f"「{how}」 로 {len(rows)}개가 걸렸습니다. **어느 것인지 정하지 말고** "
            "사람에게 물어 id 를 받으세요."
            if len(rows) > 1
            else "이름의 일부가 겹쳐 하나 걸렸을 뿐입니다 — 맞는지 사람에게 확인하고 "
            "id 로 쓰세요."
        ),
    )


def _system(db: Session, user: User, object_type: ObjectType, text: str) -> Resolution:
    """원 표를 비추는 타입(부서·계정) — 식별자와 이름으로만 맞춘다."""
    source = system.source_of(object_type)
    rows, _total = source.search(db, user, text, CANDIDATE_CAP * 5, 0)
    norm = compare_key(text)

    def out(refs: list[Any], how: str, *, sure: bool) -> Resolution | None:
        if not refs:
            return None
        hits = [
            Hit(
                id=one.id,
                key=one.key,
                label=one.label,
                status="active" if one.active else "deprecated",
                matched_by=how,
                hint=one.hint,
            )
            for one in refs[:CANDIDATE_CAP]
        ]
        if len(refs) == 1 and sure:
            return Resolution(match="exact", object=hits[0], hint="하나로 정해졌습니다.")
        return Resolution(
            match="candidates",
            candidates=hits,
            truncated=len(refs) > CANDIDATE_CAP,
            hint=f"「{how}」 로 {len(refs)}개가 걸렸습니다. 사람에게 물어 id 를 받으세요.",
        )

    for refs, how, sure in (
        ([one for one in rows if compare_key(one.key) == norm], "key", True),
        ([one for one in rows if compare_key(one.label) == norm], "label", True),
        (rows, "contains", False),
    ):
        found = out(refs, how, sure=sure)
        if found is not None:
            return found
    return Resolution(
        match="none",
        hint=f"{object_type.label}에 「{text}」 이(가) 없습니다. 이 타입은 원 표를 "
        "비추므로 여기서 새로 만들 수 없습니다 — 그 표의 담당자에게 문의하세요.",
    )


def _lowered(raw: str) -> str:
    """DB 의 비교키 식(`NORMALIZED_KEY_SQL`)과 같은 글자 — NFKC · 공백 정리 · 소문자."""
    return unicodedata.normalize("NFKC", clean(raw)).lower()


def by_name(
    db: Session, user: User, target: ObjectType | Scope, text: str, *, near: bool = True
) -> Resolution:
    """이름 하나를 객체 하나로. **정해지지 않으면 정해지지 않았다고 말한다.**

    인터페이스로 물으면 구현 타입 전부에서 찾는다. 아무것도 안 맞으면(`none`) 축 타입에서
    글자가 비슷한 것을 `near` 에 짐작으로 싣는다(`near=False` 면 안 찾는다 — 이름 여럿을 한
    번에 풀 때의 기본)."""
    text = (text or "").strip()
    if not text:
        return Resolution(match="none", hint="찾을 이름이 비어 있습니다.")
    scope = as_scope(db, target)
    if scope.object_type is not None and system.is_system(scope.object_type):
        return _system(db, user, scope.object_type, text)

    base = _visible(user, scope)
    norm = compare_key(text)

    def decide(rows: list[ObjectInstance], how: str, *, sure: bool) -> Resolution:
        return _decide(db, rows, how, sure=sure, scope=scope)

    # 0) 이미 id 로 왔다 — 있는 것인지만 확인한다(모양만 보고 받으면 없는 것을 가리킨다).
    try:
        as_id = uuid.UUID(text)
    except ValueError:
        as_id = None
    if as_id is not None:
        row = db.scalar(base.where(ObjectInstance.id == as_id))
        if row is not None:
            return decide([row], "id", sure=True)
        return Resolution(match="none", hint=f"그 id 의 {scope.label}이(가) 없습니다: {text}")

    # 1) 식별자 — 가장 좁다. 글자 그대로가 아니면 **비교키 인덱스**로 후보를 좁힌 뒤 같은
    # 규칙(`compare_key`)으로 견준다. 예전에는 키 있는 행을 전부 파이썬으로 읽었다 — 기록
    # 200만 건에서 107초(실측).
    rows = list(db.scalars(base.where(ObjectInstance.key == text)))
    if not rows:
        rows = [
            one
            for one in db.scalars(
                base.where(
                    ObjectInstance.key.isnot(None),
                    literal_column(NORMALIZED_KEY_SQL.replace("key", "objects.key"), String)
                    == _lowered(text),
                )
            )
            if compare_key(one.key or "") == norm
        ]
    if rows:
        return decide(rows, "key", sure=True)

    # 2) 별칭·외부 식별자 — 「앤시스」 로 적어도 「Ansys」 로 풀린다.
    found = [one for kind in scope.types for one in aliases.lookup(db, kind, text)]
    if found:
        rows = list(db.scalars(base.where(ObjectInstance.id.in_(found))))
        if rows:
            return decide(rows, "alias", sure=True)

    # 3) 이름이 그대로 같은 것 — 대소문자 무시 인덱스(`lower(label)`)를 탄다.
    rows = [
        one
        for one in db.scalars(base.where(func.lower(ObjectInstance.label) == text.lower()))
        if compare_key(one.label) == norm
    ]
    if rows:
        return decide(rows, "label", sure=True)

    # 4) 포함 — 여기서 나온 것은 하나여도 짐작이다.
    # 이름 · 식별자 · 별칭을 따로 묻고 합친다(trigram 인덱스를 타게). 후보는 상한까지만 —
    # 「그」 처럼 짧은 말은 수만 건에 걸리고, 그것을 다 읽어 고르라고 할 수는 없다. 띄어 쓴
    # 낱말은 한 칸에 모두 든 것(통합 검색과 같다, ADR 0057) · `%` `_` 는 글자 그대로다 —
    # 예전에는 「50%」 가 와일드카드로 읽혀 엉뚱한 후보가 섞였다.
    matched = containing_ids(
        word_patterns(text),
        type_clause=scope.clause(),
        alias_type_clause=scope.clause(ObjectAlias.type_id),
        escape="\\",
        bigrams=bigram_plan(db, text),
    )
    # 후보는 통합 검색과 같은 차례다(`relevance_order`) — 그 말로 시작하는 것 · 짧은 이름이
    # 앞에 서야 상한(20개) 안에 든다. 가나다 순이면 「볼트」 의 「볼트 M8」 이 「가공 볼트 …」
    # 들에 밀려 빠질 수 있다. 기록 타입이면 이름 순 그대로 — 걸린 줄이 수백만일 수 있다.
    if any(one.usage == "log" for one in scope.types):
        order: list[Any] = [ObjectInstance.label]
    else:
        order = relevance_order(text)
    rows = list(
        db.scalars(
            base.where(ObjectInstance.id.in_(matched))
            .order_by(*order)
            .limit(CANDIDATE_CAP * 10)
        )
    )
    if rows:
        return decide(rows, "contains", sure=False)

    guessed = _near(db, user, scope, norm) if near else []
    if guessed:
        names = " · ".join(f"「{one.label}」" for one in guessed)
        return Resolution(
            match="none",
            near=guessed,
            hint=f"{scope.label}에 「{text}」 이(가) 없습니다. 글자가 비슷한 것: {names}"
            "(`near`) — **짐작입니다.** 사람에게 보이고 맞다고 하면 그것을 쓰세요. 그 말을 "
            "별칭으로 굳히면 다음부터 바로 찾습니다(alias_candidates · "
            "alias_candidate_apply). 맞는 것이 없으면 오타인지, 아직 안 만든 것인지 묻습니다 "
            "— **짐작해서 다른 것을 쓰지 마세요.**",
        )
    return Resolution(
        match="none",
        hint=f"{scope.label}에 「{text}」 이(가) 없습니다. 오타인지, 아직 안 만든 "
        "것인지 사람에게 확인하세요 — **짐작해서 다른 것을 쓰지 마세요.**",
    )


def _near(db: Session, user: User, scope: Scope, norm: str) -> list[Hit]:
    """글자가 비슷한 것 — 축 타입에서만(기록 타입의 이름은 사람이 부르는 이름이 아니다)."""
    from app.modules.objects import misses  # 순환을 피한다 — misses 가 이 모듈 곁에 선다

    axes = [one for one in scope.types if one.usage == "axis"]
    if not axes or not norm:
        return []
    found, _ = misses.similar(db, user, axes, norm)
    said = {"alias": "별칭", "key": "식별자"}
    return [
        Hit(
            id=one.id,
            key=one.key,
            label=one.label,
            matched_by="near",
            hint=f"{said.get(one.matched, '이름')} 「{_near_text(one)}」 이(가) 비슷함 — 짐작",
            type_slug=one.type_slug,
            score=one.score,
        )
        for one in found
    ]


def _near_text(one: Any) -> str:
    if one.matched_text:
        return str(one.matched_text)
    return str(one.key if one.matched == "key" else one.label)


# --- 빈 결과 진단 -------------------------------------------------------------


@dataclass
class FilterEffect:
    name: str
    """주소에 적힌 그대로 — `f.power.gte=10` · `p.grade=A` · `q=ansys`."""
    label: str
    remaining: int
    """**이 조건 하나만 빼면** 몇 건인가."""
    unknown: int | None = None
    """그 칸에 **값이 없어서** 빠진 것. 조건에 안 맞아 빠진 것과 다른 일이다.
    다른 타입의 칸이면 **이어진 것이 아예 없는 것**도 여기 든다.
    셀 수 없는 조건(검색어·트리)은 None — **0 이 아니라 모른다는 뜻이다.**"""


@dataclass
class ValueMiss:
    """고를 값(`enum`) 칸에 **그 칸의 고를 값에 없는 값**으로 건 조건 — 철자 · 띄어쓰기 · 다른
    말로 0건이 된 것(AO 의 값 점검과 같은 몫). 자동으로 고치지 않는다."""

    name: str
    """조건 이름 — `FilterEffect.name` 과 같다(`f.status.eq#0` · `p.grade`)."""
    label: str
    """칸 이름(사람이 읽는)."""
    value: str
    near: list[str] = field(default_factory=list)
    """가까운 고를 값 — 대소문자 · 띄어쓰기만 다른 것, 서로 품은 것, 글자가 비슷한 것 차례(최대
    3). 비면 `options` 를 본다."""
    options: list[str] = field(default_factory=list)
    """그 칸의 고를 값(앞 20개)."""


#: 가까운 고를 값 몇 개 · 고를 값을 몇 개까지 싣나.
NEAR_OPTIONS = 3
OPTIONS_SHOWN = 20


def near_options(value: str, options: list[str]) -> list[str]:
    """`value` 와 가까운 고를 값 — 같은 비교키(대소문자 · 띄어쓰기) → 서로 품음 → 글자가
    비슷함."""
    wanted = compare_key(value)
    keyed = [(compare_key(one), one) for one in options]
    out = [one for key, one in keyed if key == wanted]
    out += [one for key, one in keyed if wanted and key and (wanted in key or key in wanted)]
    # 0.6 — 두 글자 말이 한 글자만 겹쳐도(「교환」 · 「환불」 = 0.5) 붙지 않게.
    out += difflib.get_close_matches(value.strip(), options, n=NEAR_OPTIONS, cutoff=0.6)
    return list(dict.fromkeys(out))[:NEAR_OPTIONS]


def value_misses(
    defs: list[PropertyDef], checks: list[tuple[str, str, str, list[str]]]
) -> list[ValueMiss]:
    """(조건 이름, 칸, 연산, 값들) 중 고를 값 칸에 고를 값 밖의 값을 건 것. 같음 · 다름 · 그중
    하나(`eq` · `ne` · `in`)만 본다 — 포함 · 시작은 일부 글자라 고를 값과 견주지 않는다."""
    by_key = {one.key: one for one in defs}
    out: list[ValueMiss] = []
    for name, key, op, values in checks:
        found = by_key.get(key)
        if found is None or found.data_type != "enum" or op not in ("eq", "ne", "in"):
            continue
        options = [str(one) for one in (found.enum_options or [])]
        if not options:
            continue
        for value in values:
            if value.strip() and value not in options:
                out.append(
                    ValueMiss(
                        name=name,
                        label=found.label,
                        value=value,
                        near=near_options(value, options),
                        options=options[:OPTIONS_SHOWN],
                    )
                )
    return out


@dataclass
class Diagnosis:
    total: int
    reason: str
    """`has_rows` · `empty_type` · `not_visible` · `filters`."""
    message: str
    type_total: int | None
    """조건을 다 뺐을 때, 내게 보이는 이 타입의 객체 수. 가벼운 진단에서 부서로 좁힌 사람이면
    세지 않았다(None — 0 이 아니라 모른다)."""
    hidden: int | None
    """있지만 안 보이는 수(내 부서 밖 · 열람 제한 — 까닭은 `hidden_by`). 가벼운 진단에서 보이는
    것이 있으면 None(세지 않았다)."""
    filters: list[FilterEffect] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)
    values: list[ValueMiss] = field(default_factory=list)
    """고를 값 밖의 값으로 건 조건(`value_misses`) — 0건의 가장 흔한 까닭이라 먼저 말한다."""
    mode: str = "full"
    """`full`(조건마다 빼고 다시 센다) · `light`(다시 세지 않는다 — 계수표 · 「있나」 만,
    ADR 0081)."""
    hidden_by: list[str] = field(default_factory=list)
    """안 보이는 것의 까닭(`permissions.UNSEEN_*`) — `department`(내 부서 밖) ·
    `view_restriction`(시스템 관리자가 정한 열람 제한). 안 보이는 것이 없으면 비고, 세지
    않았으면(가벼운 진단 · 둘 다 걸릴 수 있음) 걸릴 수 있는 까닭이다."""


#: 「있지만 안 보인다」 의 다음 걸음 — 까닭마다 요청할 사람이 다르다(A25).
_ASK_MANAGER = "그 부서의 관리자에게 열람 권한을 요청한다."
_ASK_ADMIN = (
    "열람 제한은 시스템 관리자가 정한다 — 볼 필요가 있으면 시스템 관리자에게 요청한다(부서 "
    "관리자는 바꿀 수 없다). 무엇이 가려졌는지는 GET /api/ontology/view-restrictions 의 "
    "applies_to_me 가 말한다."
)
_NOT_YOURS = "없는 것이 아니라 권한이 없는 것입니다."


def _hidden_by(user: User, scope: Scope) -> list[str]:
    """이 사람에게 이 범위의 객체를 가릴 수 있는 까닭 — 부서 범위 · 열람 제한(타입 · 값
    규칙)."""
    return unseen_causes(user, [one.id for one in scope.types])


def _hidden_split(
    user: User, scope: Scope, hidden: int, alive: Any, count: Any
) -> tuple[list[str], tuple[int, int] | None]:
    """(까닭들, (내 부서 밖이라서만, 열람 제한에 걸린) 수). 둘 다 걸릴 수 있을 때만 열람 제한에
    걸린 수를 한 번 더 센다 — 하나뿐이면 안 보이는 것이 다 그 까닭이다."""
    if not hidden:
        return [], None
    causes = _hidden_by(user, scope)
    if len(causes) < 2:
        return causes, None
    kept = viewlimits.limits_of(user).object_clause(ObjectInstance)
    # `IS NOT true` — 소유 부서가 NULL(전역)이면 `owner IN (…) OR …` 이 NULL 이 된다.
    restricted = count(alive.where(kept.is_not(true()))) if kept is not None else 0
    split = (max(hidden - restricted, 0), min(restricted, hidden))
    named = (UNSEEN_DEPARTMENT, UNSEEN_RESTRICTION)
    return [name for name, many in zip(named, split, strict=True) if many], split


def _not_visible(
    label: str, many: int, causes: list[str], split: tuple[int, int] | None
) -> tuple[str, list[str]]:
    """「있지만 안 보인다」 의 말과 다음 걸음 — 까닭을 갈라 말한다."""
    head = f"{label}에 {many:,}건이 있지만"
    if causes == [UNSEEN_DEPARTMENT]:
        return f"{head} **내 부서 밖이라 안 보입니다** — {_NOT_YOURS}", [_ASK_MANAGER]
    if causes == [UNSEEN_RESTRICTION]:
        return (
            f"{head} **시스템 관리자가 정한 열람 제한으로 안 보입니다** — {_NOT_YOURS}",
            [_ASK_ADMIN],
        )
    if causes:
        why = (
            f"{split[0]:,}건은 내 부서 밖이고, {split[1]:,}건은 시스템 관리자가 정한 열람 "
            "제한에 걸립니다"
            if split is not None
            else "내 부서 밖이거나 시스템 관리자가 정한 열람 제한에 걸린 것입니다(가벼운 "
            "진단이라 어느 쪽인지 세지 않았습니다 — 세려면 diagnose=full)"
        )
        return (
            f"{head} **안 보입니다** — {why}. {_NOT_YOURS}",
            [f"내 부서 밖의 것은 {_ASK_MANAGER}", f"열람 제한에 걸린 것은 — {_ASK_ADMIN}"],
        )
    # 가려진 것이 없는데 보이는 것도 없다 — 계수표가 방금 삭제된 것을 아직 센다.
    return (
        f"{label}에 {many:,}건이 있다고 세어 두었지만 지금 보이는 것이 없습니다 — 방금 "
        "삭제되어 수가 아직 따라오지 않았을 수 있습니다.",
        ["diagnose=full 로 다시 센다."],
    )


def _diagnose_light(
    db: Session,
    user: User,
    target: ObjectType | Scope,
    *,
    total: int,
    type_rows: int,
    values: list[ValueMiss],
) -> Diagnosis:
    """가벼운 진단 — 계수표의 수와 「보이는 것이 있나」(색인 한 번)만. 다시 세지 않는다."""
    scope = as_scope(db, target)
    label = scope.label
    sees_all = sees_everything(user)
    if sees_all:
        visible_total: int | None = type_rows
        hidden: int | None = 0
    elif type_rows and db.scalar(select(_visible(user, scope).exists())):
        visible_total, hidden = None, None
    else:
        visible_total, hidden = 0, type_rows
    # 세지 않으므로 걸릴 수 있는 까닭이다(안 보이는 것이 없으면 빈다).
    causes = _hidden_by(user, scope) if hidden != 0 else []
    if total > 0:
        return Diagnosis(
            total=total,
            reason="has_rows",
            message=f"{total}건입니다.",
            type_total=visible_total,
            hidden=hidden,
            mode="light",
            hidden_by=causes,
        )
    if scope.is_interface and not scope.types:
        return Diagnosis(
            total=0,
            reason="no_implementers",
            message=f"인터페이스 {label}을(를) 구현한 타입이 **없습니다** — 객체가 없는 것이 "
            "아니라 이 목록에 담을 타입이 아직 없습니다.",
            type_total=0,
            hidden=0,
            next_steps=["관리 › 온톨로지에서 타입의 「구현 인터페이스」 에 이것을 고른다."],
            mode="light",
        )
    if type_rows == 0:
        return Diagnosis(
            total=0,
            reason="empty_type",
            message=f"{label}에 객체가 **하나도 없습니다** — 조건 때문이 아닙니다. 아직 안 "
            "채운 타입입니다.",
            type_total=0,
            hidden=0,
            next_steps=[
                "사람에게 이 타입을 채울 자료가 있는지 묻는다.",
                "자료가 있으면 objects_import 로 넣는다(apply=false 로 먼저 계획을 본다).",
            ],
            mode="light",
        )
    if visible_total == 0:
        message, steps = _not_visible(label, type_rows, causes, None)
        return Diagnosis(
            total=0,
            reason="not_visible",
            message=message,
            type_total=0,
            hidden=hidden,
            next_steps=steps,
            mode="light",
            hidden_by=causes,
        )
    seen = f"{visible_total:,}건" if visible_total is not None else "객체"
    return Diagnosis(
        total=0,
        reason="filters",
        message=(_value_said(values) if values else "")
        + f"{label}에 보이는 {seen}이(가) 있는데 조건으로 0건이 됐습니다. 이 타입은 커서 "
        "어느 조건 때문인지 다시 세지 않았습니다(가벼운 진단) — 조건마다 빼고 센 수가 "
        "필요하면 diagnose=full 로 다시 부릅니다(조건마다 다시 세므로 오래 걸릴 수 있습니다).",
        type_total=visible_total,
        hidden=hidden,
        hidden_by=causes,
        values=values,
        next_steps=[
            *(
                [
                    "고를 값에 없는 값을 고쳐 다시 묻는다 — `values[].near` 는 짐작이니 "
                    "사람에게 확인하고, 그 칸의 고를 값은 object_fields 로 본다."
                ]
                if values
                else []
            ),
            "조건을 하나씩 빼며 objects_summary 로 세어 본다 — 날짜 범위라면 범위를 넓혀 "
            "그 칸으로 묶어(grain) 어느 기간에 있는지 본다.",
            "칸 이름이 맞는지 object_fields 로 확인한다 — 값이 비어 있는 칸일 수 있다.",
        ],
        mode="light",
    )


def _value_said(misses: list[ValueMiss]) -> str:
    one = misses[0]
    near = (
        f"가까운 값: {' · '.join(f'「{v}」' for v in one.near)}"
        if one.near
        else f"고를 값: {' · '.join(one.options[:8])}"
    )
    more = f"(그 밖에 {len(misses) - 1}개 더)" if len(misses) > 1 else ""
    head = f"「{one.label}」 의 「{one.value}」 은(는) 그 칸의 고를 값에 없습니다"
    return f"{head} — {near}{more}. "


def diagnose(
    db: Session,
    user: User,
    target: ObjectType | Scope,
    *,
    total: int,
    parts: list[tuple[str, str]],
    without: Any,
    unknown: Any,
    count: Any,
    values: list[ValueMiss] | None = None,
    light: bool = False,
    type_rows: int | None = None,
) -> Diagnosis:
    """0건이 **왜** 0건인지. `without(name)` 은 그 조건만 뺀 질의, `unknown(name)` 은
    그 칸이 비어 있어 빠진 수, `count(stmt)` 는 세기다 — 목록과 **같은 거르기**를
    쓰려고 부르는 쪽이 넘긴다(따로 적으면 진단이 목록과 어긋난다). `values` 는 고를 값 밖의
    값으로 건 조건 — 조건 때문에 0건이면 그것부터 말한다.

    `light`(가벼운 진단, ADR 0081) — **다시 세지 않는다.** 2,000만 건 타입에서 「보이는 전체」
    · 「모든 것」 · 조건마다 「그것만 빼면」 · 「값이 비어서」 를 세면 0건 한 번에 세기가 열 번
    남짓이다. 가벼운 진단은 계수표(`type_rows`, ADR 0038)와 「보이는 것이 하나라도 있나」 만
    보고 빈 타입 · 부서 밖 · 고를 값 밖의 값 · 「조건 때문」 까지를 가른다 — 어느 조건
    때문인지는 세지 않았다고 말한다."""
    if light:
        return _diagnose_light(
            db, user, target, total=total, type_rows=type_rows or 0, values=values or []
        )
    scope = as_scope(db, target)
    label = scope.label
    if scope.object_type is not None and system.is_system(scope.object_type):
        return Diagnosis(
            total=total,
            reason="has_rows" if total else "empty_type",
            message=f"{label}은(는) 원 표를 그대로 비춥니다 — 조건은 검색어뿐입니다.",
            type_total=total,
            hidden=0,
        )
    if scope.is_interface and not scope.types:
        # **구현 타입이 없으면 비는 것이 맞다** — 「데이터가 없다」 와 다른 일이다.
        return Diagnosis(
            total=0,
            reason="no_implementers",
            message=f"인터페이스 {label}을(를) 구현한 타입이 **없습니다** — 객체가 없는 것이 "
            "아니라 이 목록에 담을 타입이 아직 없습니다.",
            type_total=0,
            hidden=0,
            next_steps=["관리 › 온톨로지에서 타입의 「구현 인터페이스」 에 이것을 고른다."],
        )

    visible_total = count(_visible(user, scope))
    alive = select(ObjectInstance).where(scope.clause(), ObjectInstance.deleted_at.is_(None))
    everything = count(alive)
    hidden = max(everything - visible_total, 0)
    causes, split = _hidden_split(user, scope, hidden, alive, count)

    if total > 0:
        return Diagnosis(
            total=total,
            reason="has_rows",
            message=f"{total}건입니다.",
            type_total=visible_total,
            hidden=hidden,
            hidden_by=causes,
        )

    if visible_total == 0 and hidden == 0:
        return Diagnosis(
            total=0,
            reason="empty_type",
            message=f"{label}에 객체가 **하나도 없습니다** — 조건 때문이 "
            "아닙니다. 아직 안 채운 타입입니다.",
            type_total=0,
            hidden=0,
            next_steps=[
                "사람에게 이 타입을 채울 자료가 있는지 묻는다.",
                "자료가 있으면 objects_import 로 넣는다(apply=false 로 먼저 계획을 본다).",
            ],
        )

    if visible_total == 0:
        message, steps = _not_visible(label, hidden, causes, split)
        return Diagnosis(
            total=0,
            reason="not_visible",
            message=message,
            type_total=0,
            hidden=hidden,
            next_steps=steps,
            hidden_by=causes,
        )

    effects = [
        FilterEffect(
            name=name, label=label, remaining=count(without(name)), unknown=unknown(name)
        )
        for name, label in parts
    ]
    effects.sort(key=lambda one: -one.remaining)
    if not effects:
        # 조건이 없는데 0건인데 보이는 것은 있다 — 그 사이에 바뀐 것이다.
        return Diagnosis(
            total=0,
            reason="filters",
            message="조건이 없는데 0건입니다 — 다시 불러 보세요.",
            type_total=visible_total,
            hidden=hidden,
            hidden_by=causes,
        )

    misses = values or []
    top = effects[0]
    tail = ""
    if top.unknown:
        tail = (
            f" 그 중 {top.unknown}건은 **그 칸이 비어 있어서** 빠졌습니다 — "
            "조건에 안 맞는 것과 값이 없는 것은 다른 일입니다."
        )
    return Diagnosis(
        total=0,
        reason="filters",
        message=(_value_said(misses) if misses else "")
        + f"{label}에 보이는 것은 {visible_total}건인데 조건이 좁아 "
        f"0건이 됐습니다. 「{top.label}」 하나만 빼면 {top.remaining}건입니다.{tail}",
        type_total=visible_total,
        hidden=hidden,
        hidden_by=causes,
        filters=effects,
        values=misses,
        next_steps=[
            *(
                [
                    "고를 값에 없는 값을 고쳐 다시 묻는다 — `values[].near` 는 짐작이니 "
                    "사람에게 확인하고, 그 칸의 고를 값은 object_fields 로 본다."
                ]
                if misses
                else []
            ),
            f"「{top.label}」 을(를) 빼고 다시 묻는다.",
            "칸 이름이 맞는지 object_fields 로 확인한다 — 값이 비어 있는 칸일 수 있다.",
            # 글자가 안 맞아 0건일 수 있다 — 같은 말을 뜻으로 찾는 길이 있다(ADR 0052).
            *(
                [
                    "검색어가 글자로 안 맞았을 수 있다 — search(q, meaning=True) 로 뜻이 "
                    "가까운 것을 찾아 본다(짐작이니 object_get 으로 확인하고, 쓰기 전에 "
                    "사람에게 묻는다)."
                ]
                if any(one.name == "q" for one in effects)
                else []
            ),
        ],
    )
