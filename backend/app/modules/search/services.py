"""전역 찾기 — **타입을 먼저 고르게 하지 않는다.**

목록은 타입마다 따로다(`/objects/{type_slug}`). 그런데 사람이 무엇을 찾을 때 그것이
어느 타입인지 아는 경우는 드물다. 「BT-2041」 을 치는 사람은 그것이 부품인지 시험인지
모르고, 알았다면 이미 그 목록에 가 있었을 것이다.

## 세 가지를 본다

    이름      label
    식별자    key
    별칭      object_aliases — 사람이 붙인 다른 이름과 외부 시스템의 식별자

별칭을 빼면 **찾는 사람이 아는 유일한 이름**으로는 못 찾는 일이 생긴다. 외부에서
들어온 것은 저쪽 코드로 기억되고 있다.

## 왜 걸렸는지 적는다

「Ansys」 를 쳤는데 「ANSYS Inc.」 가 아니라 엉뚱해 보이는 줄이 나오면 사람은 그것을
오류로 읽는다. 별칭으로 걸렸다면 **그 별칭을 함께 보여 준다** — 그러면 같은 결과가
답이 된다.

## 꼭 맞는 것이 맨 위다

가나다 순이면 「BT-2041」 을 친 사람의 그 줄이 「BT-20411」 · 「BT-20412」 … 사이에 묻히고,
MCP 의 기본 20줄에서 빠지면 AI 는 「없다」 고 답한다. 꼭 맞는 것(이름 · 식별자 · 별칭) →
그 말로 시작하는 것 → 이름에 든 것 → 식별자 · 별칭에만 든 것 차례로, 같은 자리 안에서는 짧은
이름부터 세우고(`objects.services.relevance_order`), 꼭 맞는 줄은 `exact` 로 표시한다.
**기록 타입으로 좁힌 찾기만은 이름 순 그대로다** — 걸린 줄이 수백만일 수 있어 줄마다 순위 식을
계산하는 값을 재 보기 전에는 바꾸지 않는다.

## 타입마다 몇 건인지 먼저 센다

한 줄로 늘어놓으면 상한에 걸린 순간 나머지가 어디 있는지 알 수 없다. 타입별 수를 함께
주면 「부품에 30건」 을 보고 그 타입으로 좁힐 수 있다.

## 기록은 섞지 않고 센다

시장 서비스 건 · 시험 결과 같은 **기록**(ADR 0011)은 수백만 건이라, 섞어 늘어놓으면
「BT-2041」 을 친 사람이 찾던 부품이 기록 줄 사이에 묻힌다. 섞어 볼 때는 기록을 **건수로만**
보이고(`records`), 그 타입으로 좁히면 줄이 나온다.

## 뺄 타입 · 묶음

「스마트폰 군만 빼고」 처럼 **어디를 빼고** 찾을 수 있다(`exclude_types` — 타입 · 인터페이스,
`exclude_groups` — 메뉴 묶음). 수 · 줄 · 첫 쪽의 부서 · 계정 · 뜻이 가까운 것에서 함께
빠진다. 모르는 이름은 거절한다 — 조용히 무시하면 「뺐다」 고 믿은 사람이 뺀 것이 섞인 답을
받는다.

## 투영 타입도 찾는다

부서와 계정은 `objects` 에 행이 없지만 **사람이 찾는 것은 그 둘이 가장 많다.** 원 표가
자기 `search` 를 갖고 있으므로 여기서는 그것을 부르기만 한다. 원 표가 등록 안 된
타입은 건너뛴다 — 하나 때문에 찾기 전체가 멎으면 안 된다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects import system
from app.modules.objects.models import ObjectAlias, ObjectInstance
from app.modules.objects.services import (
    bigram_plan,
    containing_ids,
    is_exact,
    relevance_order,
    word_patterns,
)
from app.modules.ontology import interfaces
from app.modules.ontology.models import NavGroup, ObjectType
from app.shared import system_sources
from app.shared.errors import AppError, code
from app.shared.permissions import visible_owner_clause
from app.shared.text import search_words

#: 이 글자 수 미만으로는 안 찾는다. 한 글자로 찾으면 거의 모든 행이 걸려 「찾기」 가
#: 아니라 「전부 보기」 가 되고, 그 질의는 느리기까지 하다.
MIN_QUERY = 2

#: 섞어 볼 때 투영 타입에서 얹는 수. 부서·계정을 아예 안 보여 주면 「부서는 못 찾나」
#: 를 사람이 알 길이 없고, 많이 얹으면 그것들이 첫 쪽을 다 차지한다.
SYSTEM_PEEK = 5


@dataclass
class Hit:
    id: uuid.UUID
    type_slug: str
    type_label: str
    icon: str
    label: str
    key: str | None
    matched: str
    """label · key · alias. **왜 이게 나왔는지**를 화면이 말할 근거."""
    matched_text: str
    """식별자·별칭으로 걸렸으면 그 값. 이름으로 걸렸으면 빈 글자."""
    exact: bool = False
    """이름 · 식별자 · 별칭이 찾은 말과 **꼭 같다** — 맨 위에 선다(`relevance_order`)."""


@dataclass
class TypeCount:
    type_slug: str
    type_label: str
    icon: str
    count: int
    usage: str = "axis"


@dataclass
class Result:
    total: int = 0
    """**쪽을 넘겨 닿는** 줄의 수 — 섞어 볼 때는 기록(`records`)과 투영 타입(`projected`)을 뺀
    수다. 좁혔으면 그 타입(인터페이스면 구현 타입들)의 수."""
    types: list[TypeCount] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    records: int = 0
    """섞어 볼 때 줄에 안 섞은 기록의 수 — 그 타입으로 좁히면 나온다."""
    projected: int = 0
    """섞어 볼 때 **첫 쪽에만 몇 개씩**(`SYSTEM_PEEK`) 얹은 투영 타입(부서 · 계정 같은 원 표)의
    수 — 쪽 넘기기로는 닿지 않고, 그 타입으로 좁히면 원 표가 쪽을 넘겨 다 나온다."""


@dataclass
class Excluded:
    """뺀 것 하나 — 무엇을(`kind`: type · interface · group) 빼서 어느 타입들이 빠졌나."""

    slug: str
    label: str
    kind: str
    type_ids: set[uuid.UUID] = field(default_factory=set)


def excluded(
    db: Session, exclude_types: list[str], exclude_groups: list[str]
) -> list[Excluded]:
    """뺄 것 — 타입 slug · 인터페이스 slug(구현 타입 전부) · 메뉴 묶음 slug(그 묶음의 타입
    전부).

    **모르는 이름은 422(SEARCH-0001)** — 틀린 이름을 무시하면 뺀 줄 아는 것이 그대로 섞여
    나오고, 그 답이 맞는 것처럼 읽힌다. 같은 것을 두 번 적으면 한 번으로 본다."""
    wanted_types = list(dict.fromkeys(one.strip() for one in exclude_types if one.strip()))
    wanted_groups = list(dict.fromkeys(one.strip() for one in exclude_groups if one.strip()))
    if not wanted_types and not wanted_groups:
        return []
    types = {row.slug: row for row in db.scalars(select(ObjectType))}
    out: list[Excluded] = []
    unknown: list[str] = []
    catalog = interfaces.load(db) if any(one not in types for one in wanted_types) else None
    for slug in wanted_types:
        if slug in types:
            row = types[slug]
            out.append(Excluded(slug, row.label, "type", {row.id}))
        elif catalog is not None and slug in catalog.interfaces:
            ids = {
                types[one].id for one in interfaces.implementers(catalog, slug) if one in types
            }
            label = catalog.interfaces[slug].label or slug
            out.append(Excluded(slug, label, "interface", ids))
        else:
            unknown.append(slug)
    if wanted_groups:
        groups = list(db.scalars(select(NavGroup)))
        by_slug = {row.slug: row for row in groups}
        for slug in wanted_groups:
            group = by_slug.get(slug)
            if group is None:
                unknown.append(f"묶음 {slug}")
                continue
            # **그 아래 묶음까지**(묶음은 두 단계다) — 「모바일」 을 빼면 그 아래
            # 「액세서리」 의 타입도 빠진다. 사이드바에서 그 아래에 서는 것을 사람은 그
            # 묶음으로 읽는다.
            under = {group.id} | {row.id for row in groups if row.parent_id == group.id}
            ids = {row.id for row in types.values() if row.nav_group_id in under}
            out.append(Excluded(slug, group.label, "group", ids))
    if unknown:
        raise AppError(
            code("SEARCH", 1),
            "모르는 타입 · 묶음이라 뺄 수 없습니다: " + ", ".join(unknown),
            status=422,
            details={"unknown": unknown},
        )
    return out


def excluded_ids(found: list[Excluded]) -> set[uuid.UUID]:
    return {one_id for one in found for one_id in one.type_ids}


def meaning_among(
    db: Session, type_slug: str | None, exclude: set[uuid.UUID]
) -> set[uuid.UUID] | None:
    """뜻이 가까운 것을 찾을 타입 — 좁힌 타입(`type_ids_for`)에서 뺀 것을 덜어 낸다. 안 좁히고
    안 뺐으면 None(전부)."""
    among = type_ids_for(db, type_slug)
    if not exclude:
        return among
    if among is None:
        among = set(db.scalars(select(ObjectType.id)))
    return among - exclude


def _seen(user: User) -> tuple[Any, ...]:
    """수 · 줄이 함께 거는 객체 조건 — 지우지 않았고 볼 수 있는 것. 둘이 따로 만들면
    「3건」 이라 해 놓고 두 줄을 보인다."""
    return (
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )


def _where(db: Session, user: User, q: str, narrow: Any = None) -> tuple[Any, ...]:
    """줄의 조건 — 볼 수 있는 것 가운데 그 말이 든 것(`narrow` 면 그 타입만).

    띄어 쓴 낱말은 한 칸에 **모두 든 것**이다(`search_words`, ADR 0057). `%` 와 `_` 는 글자
    그대로다 — 사람이 친 그대로 `LIKE` 에 넣으면 「50%」 가 「50 뒤에 아무거나」 로 읽힌다.

    **타입 조건(`narrow`)은 모으는 쪽에도 건다** — 섞어 찾을 때 기록을 빼는 조건이 바깥에만
    있으면, 걸린 기록을 다 모은 뒤 하나씩 짚어 버린다(「SM-X」 는 기록 20만 건 → 2초,
    2,000만 건 실측 DB). 같은 줄에 같은 조건이라 답은 같다. 별칭 쪽은 안 건다 — 대개 몇
    줄이고, 바깥이 다시 거른다."""
    narrowed = () if narrow is None else (narrow,)
    return (
        *_seen(user),
        *narrowed,
        # 이름 · 식별자 · 별칭을 따로 묻고 합친다 — 한 OR 로 묶으면 trigram 인덱스를 못 탄다.
        ObjectInstance.id.in_(
            containing_ids(
                word_patterns(q), type_clause=narrow, escape="\\", bigrams=bigram_plan(db, q)
            )
        ),
    )


def _projection(object_type: ObjectType) -> system_sources.SystemSource | None:
    """등록된 원 표를 비추는 **활성** 타입만. 등록이 빠졌으면 None — 그 타입만 빠지고
    찾기는 선다."""
    if not system.is_system(object_type) or not object_type.is_active:
        return None
    return system.source_or_none(object_type)


def _why(row: ObjectInstance, aliases: list[ObjectAlias], q: str) -> tuple[str, str]:
    """무엇으로 걸렸나. **이름이 우선이다** — 이름에도 들어 있으면 그것이 답이다. 낱말로 나눠
    찾으므로 「들어 있다」 는 낱말이 그 칸에 모두 들었다는 뜻이다(`containing_ids` 와 같다)."""
    words = [one.lower() for one in search_words(q)]

    def has_all(value: str | None) -> bool:
        lowered = (value or "").lower()
        return bool(words) and all(one in lowered for one in words)

    if has_all(row.label):
        return "label", ""
    if row.key and has_all(row.key):
        return "key", row.key
    for one in aliases:
        if has_all(one.value):
            # 외부 식별자(`source:<slug>`)면 어느 소스의 것인지까지 적는다 — 「저쪽
            # 코드로 찾았다」 가 결과를 설명한다.
            source = one.kind.split(":", 1)[1] if one.kind.startswith("source:") else ""
            return "alias", f"{one.value} ({source})" if source else one.value
    return "label", ""


def _aliases_of(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[ObjectAlias]]:
    """한 쪽에 실린 것들의 별칭을 **한 질의로.** 행마다 물으면 쪽마다 질의가 수십 개 붙는다."""
    out: dict[uuid.UUID, list[ObjectAlias]] = {}
    if not ids:
        return out
    for row in db.scalars(select(ObjectAlias).where(ObjectAlias.object_id.in_(ids))):
        out.setdefault(row.object_id, []).append(row)
    return out


def counts(
    db: Session, user: User, q: str, skip: set[uuid.UUID] | frozenset[uuid.UUID] = frozenset()
) -> list[TypeCount]:
    """타입마다 몇 건. **0 건인 타입은 안 넣는다** — 빈 줄이 늘어서면 있는 쪽이 묻힌다.

    (id, 타입) 쌍을 **모으는 길에서** 센다(`containing_ids(with_type=True)`) — 걸린 것을 id 로
    다시 짚어 타입을 읽으면 걸린 줄마다 객체를 한 번 더 읽는다. 조건은 줄과 같다(`_seen`)."""
    types = {row.id: row for row in db.scalars(select(ObjectType))}
    pairs = containing_ids(
        word_patterns(q),
        escape="\\",
        bigrams=bigram_plan(db, q),
        with_type=True,
        extra=_seen(user),
    ).subquery()
    rows = db.execute(select(pairs.c.type_id, func.count()).group_by(pairs.c.type_id))
    out: list[TypeCount] = []
    for type_id, count in rows:
        object_type = types.get(type_id)
        if object_type is not None and type_id not in skip:
            out.append(_count_of(object_type, int(count)))
    for object_type in types.values():
        source = _projection(object_type)
        if source is None or object_type.id in skip:
            continue
        _refs, total = source.search(db, user, q.strip(), 1, 0)
        if total:
            out.append(_count_of(object_type, int(total)))
    # 많은 것부터 — 찾는 사람이 먼저 볼 곳이 거기다.
    out.sort(key=lambda one: (-one.count, one.type_label))
    return out


def _count_of(object_type: ObjectType, count: int) -> TypeCount:
    return TypeCount(
        type_slug=object_type.slug,
        type_label=object_type.label,
        icon=object_type.icon,
        count=count,
        usage=object_type.usage,
    )


def _hit_of(object_type: ObjectType, ref: system_sources.SystemRef, q: str) -> Hit:
    return Hit(
        id=ref.id,
        type_slug=object_type.slug,
        type_label=object_type.label,
        icon=object_type.icon,
        label=ref.label,
        key=ref.key,
        matched="label"
        if all(one.lower() in ref.label.lower() for one in search_words(q))
        else "key",
        matched_text=ref.hint,
        exact=is_exact(q, ref.label, ref.key, []),
    )


def type_ids_for(db: Session, type_slug: str | None) -> set[uuid.UUID] | None:
    """좁힌 타입(인터페이스면 구현 타입 전부)의 id.

    안 좁혔으면 None, 모르는 이름이면 빈 집합."""
    if not type_slug:
        return None
    types = {row.slug: row.id for row in db.scalars(select(ObjectType))}
    if type_slug in types:
        return {types[type_slug]}
    catalog = interfaces.load(db)
    if type_slug in catalog.interfaces:
        return {
            types[one] for one in interfaces.implementers(catalog, type_slug) if one in types
        }
    return set()


def search(
    db: Session,
    user: User,
    q: str,
    *,
    type_slug: str | None = None,
    limit: int = 50,
    offset: int = 0,
    exclude: set[uuid.UUID] | frozenset[uuid.UUID] = frozenset(),
) -> Result:
    """한 타입으로 좁혔으면 그 타입만, 아니면 전부 섞어서. `exclude` 의 타입은 어디서나 빠진다
    (`excluded`).

    **너무 짧은 말에는 빈 결과를 준다.** 한 글자로 거의 모든 행을 돌려주면 그것은 찾기가
    아니라 목록이고, 사람은 그 안에서 또 찾아야 한다.
    """
    q = q.strip()
    found = Result()
    if len(q) < MIN_QUERY:
        return found

    types = {row.slug: row for row in db.scalars(select(ObjectType))}
    # 인터페이스로 좁히면 **구현 타입 전부**다(ADR 0006) — 「설비」 로 찾으면 시험장비 ·
    # 계측기가 함께 나온다. 타입과 인터페이스는 slug 를 함께 쓰므로 둘 중 하나다.
    among: set[str] | None = None
    if type_slug and type_slug not in types:
        catalog = interfaces.load(db)
        if type_slug in catalog.interfaces:
            among = {
                one
                for one in interfaces.implementers(catalog, type_slug)
                if one not in types or types[one].id not in exclude
            }

    found.types = counts(db, user, q, skip=exclude)
    if among is not None:
        found.types = [one for one in found.types if one.type_slug in among]
    elif type_slug:
        found.types = [one for one in found.types if one.type_slug == type_slug]
    mixed = not type_slug
    # **`total` 은 쪽을 넘겨 닿는 수다.** 섞어 볼 때 쪽을 넘기는 것은 객체 줄뿐이다 — 기록은
    # 안 섞고(`records`), 투영 타입(부서 · 계정)은 첫 쪽에만 타입마다 다섯까지
    # 얹는다(`projected`). 예전에는 투영 타입의 수까지 `total` 에 넣어, 「계정」 이 30건
    # 걸리면 쪽 수가 그만큼 늘었고 뒤쪽은 빈 쪽이었다 — `total` 로 쪽을 넘기는 쪽(MCP · 키트)은
    # 없는 줄을 찾아 끝까지 물었다(2026-12-05 점검).
    projected = {slug for slug, one in types.items() if mixed and _projection(one) is not None}
    found.total = sum(
        one.count
        for one in found.types
        if not (mixed and (one.usage == "log" or one.type_slug in projected))
    )
    found.records = sum(one.count for one in found.types if mixed and one.usage == "log")
    found.projected = sum(one.count for one in found.types if one.type_slug in projected)

    target = types.get(type_slug) if type_slug else None
    if type_slug and target is None and among is None:
        return found
    if target is not None and target.id in exclude:
        # 좁힌 타입을 뺐다 — 남는 것이 없다(수도 위에서 빠졌다).
        return found

    # 투영 타입으로 좁혔으면 원 표가 자기 쪽 넘김을 한다.
    if target is not None:
        source = _projection(target)
        if source is not None:
            refs, _total = source.search(db, user, q, limit, offset)
            found.hits = [_hit_of(target, ref, q) for ref in refs]
            return found

    narrow: Any = None
    if target is not None:
        narrow = ObjectInstance.type_id == target.id
    elif among is not None:
        narrow = ObjectInstance.type_id.in_([types[one].id for one in among if one in types])
    else:
        logs = {one.id for one in types.values() if one.usage == "log"} | set(exclude)
        if logs:
            narrow = ObjectInstance.type_id.not_in(sorted(logs))
    where = _where(db, user, q, narrow)
    narrowed = (
        [target] if target is not None else [types[one] for one in among or () if one in types]
    )
    if any(one.usage == "log" for one in narrowed):
        # 기록으로 좁혔다 — 걸린 줄이 수백만일 수 있어 이름 순 그대로(모듈 설명).
        order: list[Any] = [ObjectInstance.label, ObjectInstance.id]
    else:
        order = relevance_order(q)
    rows = list(
        db.scalars(
            select(ObjectInstance).where(*where).order_by(*order).limit(limit).offset(offset)
        )
    )
    by_id = {row.id: row for row in types.values()}
    alias_rows = _aliases_of(db, [row.id for row in rows])
    for row in rows:
        object_type = by_id.get(row.type_id)
        aliases = alias_rows.get(row.id, [])
        matched, text = _why(row, aliases, q)
        found.hits.append(
            Hit(
                id=row.id,
                type_slug=object_type.slug if object_type else "",
                type_label=object_type.label if object_type else "알 수 없음",
                icon=object_type.icon if object_type else "",
                label=row.label,
                key=row.key,
                matched=matched,
                matched_text=text,
                exact=is_exact(q, row.label, row.key, [one.norm for one in aliases]),
            )
        )
    # 섞어 볼 때는 투영 타입의 것도 첫 쪽에 몇 개 얹는다(인터페이스로 좁혔으면 안 얹는다 —
    # 투영 타입은 인터페이스를 구현하지 않는다).
    if target is None and among is None and offset == 0:
        for object_type in types.values():
            source = _projection(object_type)
            if source is None or object_type.id in exclude:
                continue
            refs, _total = source.search(db, user, q, SYSTEM_PEEK, 0)
            found.hits.extend(_hit_of(object_type, ref, q) for ref in refs)
    return found
