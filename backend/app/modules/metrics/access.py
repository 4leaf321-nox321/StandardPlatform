"""지표가 그 사람에게 가려졌나(열람 제한, ADR 0112).

지표 칸은 시스템이 전부를 모아 센 것이라(`compute` — 「가시성은 안 건다」) 가려진 줄만 빼고
보여 줄 수 없다. 그래서 **정의가 지나는 타입**(`Reach` — 원천, 기준 · 거르기 · 측정 ·
조건 비율 · 머무는 기간의 주소가 걸음으로 닿는 타입, 참조 칸이 가리키는 타입, 정의에 적힌
객체의 타입) 가운데 하나라도 그 사람에게 타입 · 값 규칙이 걸리거나, 그 타입들의 가린 칸을
정의가 쓰거나, 분모 지표가 그 사람에게 가려졌으면 그 지표 전체를 그 사람에게 없는 것으로
한다(목록 · 값 · 눈여겨볼 것 · 알림 · 안내).

**넉넉히 가린다** — 주소를 하나하나 따져 그 사람이 못 보는 줄이 셀에 실제로 들었는지는
보지 않는다. 걸린 타입을 지나기만 해도 가린다(소유 부서 예외로 그중 일부를 볼 수 있어도).
원천만 보던 때는 참조 칸 「과제」 를 기준으로 쓴 지표가 객체 화면에서는 404 인 대외비
과제의 이름과 과제별 수를 그대로 냈고, `ref.supplier.cost_grade` 기준이 객체 통계에서는
403(OBJECTS-0172)인 가린 등급 값을 기준 값으로 냈다(2026-12-19 점검).

닿는 타입은 보는 사람과 상관없이 정의 · 온톨로지만으로 정해진다 — 걸음은 지표를 지을 때와
같은 풀이(`paths.Resolver`, 보는 사람 없이 — 있으면 가린 칸의 주소가 안 풀려 그 길을
놓친다)로 짚는다. 트리를 타는 정의(계층 축 `…@N` · 조건의 「하위 전체」 · 「위 전부」)는 그
트리의 위 · 아래 단계 객체도 지나므로, 닿는 타입의 트리 관계가 잇는 타입도 든다.

**짚는 비용** — 규칙이 하나도 안 걸리는 사람(기본 설치 · 시스템 관리자)은 짚지 않는다. 원천이
가려졌거나, 칸 규칙만 걸리고 정의가 그 칸 이름을 하나도 안 쓰면 걸음을 짚을 것도 없다(어느
타입을 지나든 가린 칸을 못 쓴다). 짚을 때는 세션(요청 · 작업 하나)의 풀이 하나를 트랜잭션이
끝날 때까지 함께 쓴다(`reacher_of`) — 지표마다 풀이를 새로 짓던 때는 칸 규칙 하나만 걸린 사람도
지표 11개에 질의 160번을 더 했다(2026-12-19 검토 실측). 요청 너머로는 담아 두지 않는다 — 닿는
타입은 온톨로지(참조 칸의 대상 · 관계의 끝 · 인터페이스의 구현 · 트리)에 따라 바뀌는데 그
바뀜을 싸게 알 표시가 없고, 낡은 것을 쓰면 가려야 할 지표가 보인다.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session, SessionTransaction, object_session

from app.modules.accounts.models import User
from app.modules.metrics.models import MetricDef
from app.modules.objects import axes, conditions, graph, paths, system
from app.modules.objects.models import ObjectInstance
from app.modules.ontology import interfaces
from app.modules.ontology.models import ObjectType, PropertyDef, RelationType
from app.shared import viewlimits
from app.shared.batches import chunks
from app.shared.errors import AppError

#: 세션에 붙여 두는 풀이(`reacher_of`) — 한 요청 · 작업 안에서는 지표 여럿을 몇 번 물어도(목록
#: 뒤의 값, 장표의 지표 영역마다, 알림 받는 사람마다) 원천 · 걸음 상대를 한 번만 짓는다.
_SESSION = "metrics.access.reacher"

#: 트리를 타는 조건 — 「하위 전체」 · 「위 전부」(계층 축 `…@N` 과 함께).
_TREE_OPS = frozenset({*conditions.OPS_TREE, *conditions.OPS_UP})


def spec_keys(spec: Any) -> set[str]:
    """지표 정의가 쓰는 칸 이름들 — 정의를 훑어 글자를 모은다(`properties.k` 는 `k` 도, 계층 축
    `…@1` · 선의 칸 `…~qty` 의 앞뒤도). 모양을 하나하나 알지 않고 넉넉히 잡는다 — 가려진
    칸을 못 보고 지나치는 것보다 지표 하나를 더 가리는 편이 낫다."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, str):
            found.add(value)
            for sep in (":", paths.EDGE_SEP, axes.TREE_MARK):
                value = value.replace(sep, ".")
            for piece in value.split("."):
                if piece:
                    found.add(piece)
        elif isinstance(value, dict):
            for one in value.values():
                walk(one)
        elif isinstance(value, list):
            for one in value:
                walk(one)

    walk(spec)
    return found


def _strings(value: Any) -> Iterator[str]:
    """정의 속의 글자 전부(키가 아니라 값) — 어느 칸이 주소인지 하나하나 알지 않는다. 새 칸이
    주소를 받게 되어도 여기를 고치지 않고 따라온다."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for one in value.values():
            yield from _strings(one)
    elif isinstance(value, list):
        for one in value:
            yield from _strings(one)


def _climbs(value: Any) -> bool:
    """정의가 트리를 타나 — 계층 축(`…@N`)이나 조건의 「하위 전체」(under) · 「위 전부」
    (above). 그러면 트리의 위 · 아래 단계 객체(다른 타입일 수 있다 — 부품의 구성은 모델까지
    올라간다)를 지난다."""
    if isinstance(value, str):
        return axes.split_tree(value)[1] is not None
    if isinstance(value, dict):
        if value.get("op") in _TREE_OPS:
            return True
        return any(_climbs(one) for one in value.values())
    if isinstance(value, list):
        return any(_climbs(one) for one in value)
    return False


def _denominator_of(spec: Any) -> str | None:
    """분모 지표의 slug — 걸음을 짚지 않고 정의에서 바로."""
    den = spec.get("denominator") if isinstance(spec, dict) else None
    slug = den.get("metric") if isinstance(den, dict) else None
    return slug if isinstance(slug, str) and slug else None


@dataclass(frozen=True)
class Reach:
    """지표 정의가 지나는 것 — 보는 사람과 상관없이 정의 · 온톨로지만으로 정해진다."""

    types: frozenset[uuid.UUID] = frozenset()
    """원천과, 주소가 걸음으로 닿는 타입 · 참조 칸이 가리키는 타입 · 정의에 적힌 객체의 타입
    (인터페이스면 구현 타입 전부), 트리를 타면 그 트리 관계가 잇는 타입."""
    anything: bool = False
    """상대 타입을 정하지 않은 관계 · 참조 칸(트리를 타면 트리 관계)을 지난다 — 어느 타입의
    객체든 닿을 수 있다."""
    denominator: str | None = None
    """분모 지표의 slug."""


class Reacher:
    """여러 지표의 `Reach` 를 한 세션에서 — 원천 타입마다 걸음 풀이 하나, 타입 slug → id 는 한
    번만 읽고, 같은 정의는 다시 짚지 않는다. 세션마다 하나를 함께 쓴다(`reacher_of`)."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self._resolvers: dict[uuid.UUID, paths.Resolver | None] = {}
        self._type_ids: dict[str, uuid.UUID] | None = None
        self._metrics: dict[str, MetricDef | None] = {}
        self._known: dict[str, Reach] = {}

    def of(self, metric: MetricDef) -> Reach:
        # 정의(원천 · 정의 글자)가 같으면 닿는 타입도 같다 — 정의가 바뀌면 열쇠가 달라진다.
        key = json.dumps(
            {"source": str(metric.source_type_id), "spec": metric.spec},
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
        found = self._known.get(key)
        if found is None:
            # 걸음의 상대마다 정의 한 벌(`interfaces.load` · `refedges.kinds`)을 다시 안
            # 읽게.
            with interfaces.held(self.db):
                found = self._reach(metric)
            self._known[key] = found
        return found

    def metric(self, slug: str) -> MetricDef | None:
        """분모 지표 — slug 로 한 번만 읽는다."""
        if slug not in self._metrics:
            self._metrics[slug] = self.db.scalar(
                select(MetricDef).where(MetricDef.slug == slug)
            )
        return self._metrics[slug]

    def _resolver(self, type_id: uuid.UUID) -> paths.Resolver | None:
        if type_id not in self._resolvers:
            source = self.db.get(ObjectType, type_id)
            self._resolvers[type_id] = (
                paths.Resolver(self.db, source)
                if source is not None and not system.is_system(source)
                else None
            )
        return self._resolvers[type_id]

    def _ids_of(self, slugs: Iterable[str]) -> set[uuid.UUID]:
        """타입 · 인터페이스 slug → 타입 id(인터페이스는 구현 타입 전부). 모르는 slug 는
        뺀다."""
        if self._type_ids is None:
            self._type_ids = {
                slug: type_id
                for slug, type_id in self.db.execute(select(ObjectType.slug, ObjectType.id))
            }
        known = self._type_ids
        spread = interfaces.load_ends(self.db).types_of(sorted(set(slugs)))
        return {known[one] for one in spread if one in known}

    def _trees(self, types: set[uuid.UUID]) -> tuple[set[str], bool]:
        """그 타입들의 트리 관계(`list_view.tree`)가 잇는 타입 slug — 트리를 타는 정의는 트리의
        위 · 아래 단계 객체를 지난다. 끝을 안 정한 관계면 어느 타입이든 닿는다(뒤의 bool).

        어느 타입의 트리를 타는지 하나하나 따지지 않고 닿는 타입 모두의 트리를 본다 — 계층
        축은 참조 칸이 가리키는 타입의, 「하위 전체」 는 칸이 가리키는 타입 · 걸음의 끝의,
        「위 전부」 는 값(정의에 적힌 객체)의 타입이나 원천의 트리를 타는데, 그 타입은 모두
        이미 닿는 타입에 들어 있다."""
        relations = {
            relation
            for (view,) in self.db.execute(
                select(ObjectType.list_view).where(ObjectType.id.in_(sorted(types)))
            )
            if (relation := graph.tree_spec(view)[0]) is not None
        }
        if not relations:
            return set(), False
        slugs: set[str] = set()
        anything = False
        for ends in self.db.execute(
            select(RelationType.src_type_slugs, RelationType.dst_type_slugs).where(
                RelationType.slug.in_(sorted(relations))
            )
        ):
            for side in ends:
                if side:
                    slugs.update(side)
                else:
                    anything = True
        return slugs, anything

    def _reach(self, metric: MetricDef) -> Reach:
        spec = metric.spec if isinstance(metric.spec, dict) else {}
        types: set[uuid.UUID] = {metric.source_type_id}
        slugs: set[str] = set()
        objects: set[uuid.UUID] = set()
        anything = False
        resolver = self._resolver(metric.source_type_id)
        defs = {one.key: one for one in resolver.scope.defs} if resolver is not None else {}
        for text in _strings(spec):
            for piece in text.split("|"):
                with contextlib.suppress(ValueError):
                    objects.add(uuid.UUID(piece.strip()))
            if resolver is None:
                continue
            address = axes.split_tree(text)[0]
            end: PropertyDef | None
            if paths.is_path(address):
                try:
                    chain = resolver.parse_chain(address)
                except AppError:
                    # 주소가 아닌 글자이거나 지금 안 풀리는 주소 — 안 풀리는 정의는 지어지지도
                    # 않아 값을 못 읽는다(422).
                    continue
                for hop in chain.hops:
                    slugs.update(hop.target_slugs)
                    if hop.is_relation and not hop.target_slugs:
                        anything = True
                end = None if chain.edge else chain.definition
            else:
                # 자기 칸(`properties.<칸>` · 조건의 `<칸>`).
                end = defs.get(axes.condition_field(address))
            if end is not None and end.data_type == "object_ref":
                # 참조 칸 — 그 값이 가리키는 타입을 지난다. 대상을 안 정한 참조(「아무
                # 타입이나」)는 어느 타입의 객체든 가리킬 수 있다.
                if end.ref_type_slug:
                    slugs.add(end.ref_type_slug)
                else:
                    anything = True
        types |= self._ids_of(one for one in slugs if one)
        if objects:
            for part in chunks(sorted(objects)):
                types.update(
                    self.db.scalars(
                        select(ObjectInstance.type_id)
                        .where(ObjectInstance.id.in_(part))
                        .distinct()
                    )
                )
        if _climbs(spec):
            more, wild = self._trees(types)
            types |= self._ids_of(more)
            anything = anything or wild
        return Reach(frozenset(types), anything, _denominator_of(spec))


def reacher_of(db: Session) -> Reacher:
    """이 세션의 풀이 — 트랜잭션이 끝날 때까지(커밋 · 롤백 · 닫기) 함께 쓴다. 끝나면 버린다 —
    그 뒤에 온톨로지가 바뀌었을 수 있다(`_forget`)."""
    found = db.info.get(_SESSION)
    if not isinstance(found, Reacher):
        found = Reacher(db)
        db.info[_SESSION] = found
    return found


@event.listens_for(Session, "after_transaction_end")
def _forget(session: Session, transaction: SessionTransaction) -> None:
    """바깥 트랜잭션이 끝나면 세션의 풀이를 버린다(세이브포인트는 아니다)."""
    if transaction.parent is None:
        session.info.pop(_SESSION, None)


def _reacher_of(metric: MetricDef) -> Reacher | None:
    db = object_session(metric)
    return reacher_of(db) if db is not None else None


def blocked(
    limits: viewlimits.ViewLimits, metric: MetricDef, *, reacher: Reacher | None = None
) -> bool:
    """이 사람에게 가려진 지표인가(ADR 0112) — 정의가 지나는 타입(`Reach`) 중 하나라도
    타입 · 값 규칙에 걸리거나, 그 타입들의 가린 칸을 정의가 쓰거나, 분모 지표가 그 사람에게
    가려졌으면. 지표 칸은 전부를 모아 셌으므로 가려진 줄만 빼고 보여 줄 수 없다.

    `reacher` 를 안 주면 지표 행의 세션의 풀이로 짚는다(`reacher_of`) — 세션이 없는 행(만들기만
    한 것)이면 원천과 정의 글자만 본다."""
    if limits.none:
        return False
    return _blocked(limits, metric, reacher or _reacher_of(metric), set())


def _hides(limits: viewlimits.ViewLimits, type_id: uuid.UUID) -> bool:
    """그 타입에 이 사람에게 걸리는 타입 · 값 규칙이 있나."""
    return limits.hides_type(type_id) or any(rule.type_id == type_id for rule in limits.rows)


def _blocked(
    limits: viewlimits.ViewLimits,
    metric: MetricDef,
    reacher: Reacher | None,
    seen: set[str],
) -> bool:
    if metric.slug in seen:
        # 분모가 돌아 나를 가리킨다 — 저장이 막지만(분모의 분모는 없다) 고리에서 멈춘다.
        return False
    seen.add(metric.slug)
    if _hides(limits, metric.source_type_id):
        return True
    keys = spec_keys(metric.spec or {})
    # 칸 규칙만 걸리고 정의가 그 칸 이름을 하나도 안 쓰면 걸음을 짚을 것도 없다 — 어느 타입을
    # 지나든 가린 칸을 못 쓴다.
    if limits.hides_objects or keys & limits.masked_in(limits.masked.keys()):
        found = reacher.of(metric) if reacher is not None else Reach()
        types = found.types | {metric.source_type_id}
        if found.anything and limits.hides_objects:
            return True
        if any(_hides(limits, one) for one in types):
            return True
        masked_types = limits.masked.keys() if found.anything else types
        if any(limits.masked_keys(one) & keys for one in masked_types):
            return True
    slug = _denominator_of(metric.spec)
    if slug is None or reacher is None:
        return False
    den = reacher.metric(slug)
    return den is not None and _blocked(limits, den, reacher, seen)


def open_to(user: User, metrics: Iterable[MetricDef]) -> list[MetricDef]:
    """그 사람에게 가려지지 않은 지표만 — 걸음 풀이를 지표끼리(세션 안에서) 함께 쓴다."""
    rows = list(metrics)
    limits = viewlimits.limits_of(user)
    if limits.none or not rows:
        return rows
    db = object_session(rows[0]) or object_session(user)
    if db is None:
        return [one for one in rows if not blocked(limits, one)]
    reacher = reacher_of(db)
    with interfaces.held(db):
        return [one for one in rows if not blocked(limits, one, reacher=reacher)]
