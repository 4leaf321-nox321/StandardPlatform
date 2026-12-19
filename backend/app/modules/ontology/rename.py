"""속성 키 · 타입 slug 바꾸기(ADR 0093) — **닿는 곳을 세어 보이고 한 번에.**

AI 가 `w` 로 만든 무게 칸, `part2` 로 만든 타입은 보이는 이름(label)만 바뀔 뿐 키 · slug 는
영영 그대로였다 — 화면 주소 · MCP 인자 · 내보내기 · SPARQL 에 남는다. 키 · slug 는 정의 하나가
아니라 **수십 곳에 글자로** 적힌다: 객체 값(JSONB 키), 타입 화면 설정, 저장된 뷰 · 지표 · 장표
틀의 주소(`ref.vendor.country` · `in.part:vendor`), 데이터 소스 칸 대응, 뜻으로 찾기 대상,
그래프 지도, 웹훅, 검토함의 기억 …. 하나라도 빠지면 그 자리가 조용히 깨진다.

## 세 갈래

- **바꾼다** — 이 설치의 DB 에 구조로 적힌 자리(`Plan.places`). 계획이 자리마다 건수를 말한다.
- **알린다** — 바꿀 수 없는 바깥 자리(`Plan.warnings`): `.env` 의 칸 목록, 정제 키트 · 원천
  레시피, 공개 타입의 수신 시스템 코드, 문서 본문의 링크, 옛 스냅샷.
- **막는다** — 바꾸면 깨지는데 고칠 길이 없는 것(`Plan.errors`): 문서 · 파일 속성(첨부 ·
  판 표가 키를 쥔다), 공통 속성(인터페이스에서), 원천이 잠근 정의, 원 표 타입, 확장이 코드에
  박은 타입, RA 보고서의 틀 칸, 그 타입을 쥔 작업이 도는 중.

## 객체 값 — 이력은 그대로, 계보는 낡지 않게

객체 값은 SQL 로 키만 옮긴다(`updated_at` 을 안 건드린다 — 값이 바뀐 것이 아니다). 개정 칸
(`revision_key`)이면 「새 키로 복사 → 개정 칸 이름 변경 → 옛 키 삭제」 차례라 계보 선이 낡지
않는다(`objects/pinning.py` 의 트리거가 앞뒤 값을 견준다). 감사 기록은 고치지 않는다 — 이력
(`objects/history.py`)이 이 변경의 감사 기록(`ontology.property.rename`)을 보고 그 전
기록의 키를 새 키로 읽는다. 값이 있는 객체가 많으면 작업(`ontology_rename`)으로 — 종류
변경과 같은 문턱.
"""

from __future__ import annotations

import copy
import re
import uuid
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, func, not_, or_, select, text, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.actions.models import ObjectAction
from app.modules.datasources import ra_reports
from app.modules.datasources.models import DataSource
from app.modules.graph.models import MapCounted, MapHubKey, MapLayout
from app.modules.jobs.models import Job
from app.modules.metrics.models import MetricAlert, MetricDef
from app.modules.notifications.models import Notification
from app.modules.objects import system
from app.modules.objects.models import (
    ObjectDocument,
    ObjectInstance,
    ObjectLink,
    SavedView,
    SearchMiss,
)
from app.modules.ontology import interfaces, restrictions
from app.modules.ontology.models import (
    DETACHED_KINDS,
    ObjectInterface,
    ObjectType,
    PropertyDef,
    RelationType,
)
from app.modules.review.models import ReviewDecision
from app.modules.rules.models import DataRule
from app.modules.semantic.models import SemanticTarget
from app.modules.slides.models import SlideTemplate
from app.modules.webhooks.models import Webhook
from app.shared import extensions as extension_points

#: 값이 있는 객체가 이만큼 넘으면 요청 안에서 안 바꾸고 작업으로 — 종류
# 변경(`RETYPE_INLINE`)과 같다.
INLINE_OBJECTS = 20_000
#: 이보다 큰 타입은 **계획도** 작업으로 — 값 · 대응을 세느라 객체를 훑는다. 2,000만 건에서 키
#: 변경 계획이 처음 54초(이후 7초), 옮기기 계획은 200만 건에 5초라(2026-11-25) 요청 안에서는
#: 앞단의 시간 제한에 걸린다.
PLAN_INLINE_OBJECTS = 1_000_000
#: 작업이 한 번에 옮기는 객체 수.
CHUNK = 5_000
#: 끊어 옮긴 뒤 처음부터 다시 훑는 횟수의 상한 — 보통 둘째 바퀴가 0 이다(관계 쪽
#: `rename_wide.SWEEPS` 와 같다).
SWEEPS = 3
#: 그 타입을 쥐고 있으면 이름을 못 바꾸는 작업 상태.
ACTIVE = ("queued", "running")
HOP_KINDS = ("ref", "out", "in")
PROP = "properties."

Progress = Callable[[str, int, int], None] | None


#: 속성 키를 바꾸는 종류 — 타입의 칸, 인터페이스의 공통 속성(구현 타입 전부의 칸, ADR 0108).
KEY_KINDS = ("property", "interface_property")


@dataclass
class Rename:
    """무엇을 무엇으로 — `old` → `new`. `kind` 마다 `type_slug` 가 그 주인이다:

    - `property` — 타입 `type_slug` 의 속성 키, `type` — 타입 slug(ADR 0093)
    - `interface_property` — 인터페이스 `type_slug` 의 공통 속성 키. 그 키는 구현 타입마다 제
      칸으로도 있어 `owners`(인터페이스와 구현 타입 전부)의 칸이 함께 바뀐다(ADR 0108)
    - `interface` — 인터페이스 slug, `relation` — 관계 종류 slug
    - `relation_property` — 관계 종류 `type_slug` 의 선의 칸(관계 속성) 키"""

    kind: str
    type_slug: str
    old: str
    new: str
    owners: frozenset[str] = frozenset()

    def owns(self, owner: str | None) -> bool:
        """`owner` 의 칸 `old` 가 바뀌나 — 타입의 칸이면 그 타입, 공통 속성이면 `owners`."""
        if self.kind == "property":
            return owner == self.type_slug
        return self.kind == "interface_property" and owner in self.owners

    def key(self, owner: str | None, key: str) -> str:
        return self.new if key == self.old and self.owns(owner) else key

    def slug(self, slug: str) -> str:
        """타입 · 인터페이스 slug — 둘은 이름을 나눠 쓰지 않는다(같은 이름이 둘일 수 없다)."""
        return self.new if self.kind in ("type", "interface") and slug == self.old else slug

    def relation(self, slug: str) -> str:
        return self.new if self.kind == "relation" and slug == self.old else slug

    def edge(self, relation: str | None, key: str) -> str:
        """선의 칸(`out.bom~qty` 의 `qty`) — 그 걸음의 관계 종류가 바꾸는 종류일 때만."""
        if self.kind == "relation_property" and relation == self.type_slug and key == self.old:
            return self.new
        return key


@dataclass
class Place:
    what: str
    count: int


@dataclass
class Plan:
    kind: str
    slug: str
    key: str | None
    to: str
    label: str
    objects: int = 0
    """값을 옮길 객체(속성) — 타입은 객체가 id 로 타입을 가리켜 0 이다."""
    places: list[Place] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    core_consumers: list[str] = field(default_factory=list)
    core: bool = False
    """외부에 공개된 것을 바꾸나 — 공개 관계 종류 · 공개 타입이 구현한 인터페이스 · 공개
    타입의 칸(ADR 0108). 참이면 적용에 `accept_core` 가 있어야 한다. 타입 하나의 키 · slug 는
    라우터가 그 타입의 `core` 를 본다."""
    edits: list[Callable[[], None]] = field(default_factory=list, repr=False)
    """DB 에 적힌 자리를 바꾸는 일 — 정의 · 설정 · 주소. 객체 값은 따로(`move_values`)."""

    def place(self, what: str, count: int) -> None:
        """같은 자리는 한 줄로 더한다 — 공통 속성은 구현 타입마다 같은 자리를 센다."""
        if not count:
            return
        for one in self.places:
            if one.what == what:
                one.count += count
                return
        self.places.append(Place(what, count))


# --- 주소 ------------------------------------------------------------------------


class Walker:
    """주소(`ref.vendor.country` · `in.part:vendor` · `properties.w` · `w@1`)를 걸음마다
    그 칸의 주인 타입을 따라 읽고, 바꿀 키 · slug 만 갈아 끼운다.

    걸음의 상대가 하나로 정해지지 않으면(끝이 여럿인 관계) 거기서 멈춘다 — 그 뒤는 짐작해서
    바꾸지 않는다. 남은 것은 바꾼 뒤 흉내 내 보기(`retype.breaking`)가 「깨진다」 로 말한다."""

    def __init__(self, db: Session, rename: Rename) -> None:
        self.rename = rename
        self.ends = interfaces.load_ends(db)
        self.types = dict(db.execute(select(ObjectType.id, ObjectType.slug)).tuples().all())
        # 걸음에 쓰는 것은 참조 칸의 대상뿐이다 — 정의 행을 통째로 읽지 않는다(타입 2천 개면
        # 속성 수천 개).
        self.refs: dict[str, dict[str, str]] = {}
        for owner_id, key, target in db.execute(
            select(PropertyDef.owner_id, PropertyDef.key, PropertyDef.ref_type_slug).where(
                PropertyDef.owner_kind == "type", PropertyDef.ref_type_slug.is_not(None)
            )
        ):
            owner = self.types.get(owner_id)
            if owner is not None and target:
                self.refs.setdefault(owner, {})[key] = target
        self.relations = {one.slug: one for one in db.scalars(select(RelationType))}

    def _single(self, slugs: Iterable[str] | None) -> str | None:
        wanted = list(slugs or [])
        found = self.ends.expand(wanted)
        if found is not None and len(found) == 1:
            return next(iter(found))
        # 끝이 인터페이스 하나면 그 인터페이스가 주인이다 — 공통 속성은 구현 타입 전부에 있어
        # 그 키는 바꿀 수 있다(ADR 0108). 다른 바꾸기에는 「주인을 모름」 과 같다.
        if len(wanted) == 1 and wanted[0] in self.ends.interfaces:
            return wanted[0]
        return None

    def _next(self, owner: str, kind: str, name: str) -> str | None:
        if kind == "ref":
            target = self.refs.get(owner, {}).get(name)
            return self._single([target]) if target else None
        if kind == "in" and ":" in name:
            return name.partition(":")[0]
        relation = self.relations.get(name)
        if relation is None:
            return None
        if not relation.directed:
            ends = set(relation.src_type_slugs or []) | set(relation.dst_type_slugs or [])
            return self._single(ends)
        return self._single(
            relation.dst_type_slugs if kind == "out" else relation.src_type_slugs
        )

    def address(self, value: Any, root: str | None) -> Any:
        """주소 하나 — 글자가 아니거나 뿌리 타입을 모르면 그대로."""
        if not isinstance(value, str) or not value or root is None:
            return value
        head, tilde, edge = value.partition("~")
        base, at, level = head.partition("@")
        relation: str | None = None
        if base.startswith(PROP):
            base = PROP + self.rename.key(root, base[len(PROP) :])
        else:
            tokens = base.split(".")
            owner: str | None = root
            index = 0
            # 주인을 놓쳐도(끝이 여럿인 관계) 끝까지 걷는다 — 관계 slug 와 `in.<타입>:<키>`
            # 는 주인 없이도 그 이름만으로 정해지고, 그 뒤의 걸음이 주인을 되찾을 수 있다.
            # 참조 칸의 키는 주인을 모르면 그대로 둔다(ADR 0108).
            while index + 1 < len(tokens) and tokens[index] in HOP_KINDS:
                kind, name = tokens[index], tokens[index + 1]
                following = self._next(owner or "", kind, name)
                relation = None
                if kind == "ref":
                    tokens[index + 1] = self.rename.key(owner, name)
                elif kind == "in" and ":" in name:
                    other, _, key = name.partition(":")
                    tokens[index + 1] = (
                        f"{self.rename.slug(other)}:{self.rename.key(other, key)}"
                    )
                else:
                    tokens[index + 1] = self.rename.relation(name)
                    relation = name
                owner = following
                index += 2
            if index == len(tokens) - 1:
                relation = None
                if owner:
                    tokens[index] = self.rename.key(owner, tokens[index])
            base = ".".join(tokens)
        if tilde:
            # 선의 칸은 마지막 걸음이 관계일 때만 뜻이 있다(`out.bom~qty`).
            edge = self.rename.edge(relation, edge)
        return base + (at + level if at else "") + (tilde + edge if tilde else "")

    def tree_relation(self, value: Any) -> Any:
        """트리를 세운 관계 — 관계 종류 slug, 또는 참조 칸으로 세운 `ref:<타입>.<키>`."""
        if not isinstance(value, str):
            return value
        if not value.startswith("ref:"):
            return self.rename.relation(value)
        owner, _, key = value[len("ref:") :].partition(".")
        return f"ref:{self.rename.slug(owner)}.{self.rename.key(owner, key)}"


def _swap(items: Any, old: str, new: str) -> Any:
    return [new if one == old else one for one in items] if isinstance(items, list) else items


def list_view(spec: dict[str, Any] | None, rename: Rename, walker: Walker, owner: str) -> Any:
    """타입 목록 화면 설정 — 자기 칸(`properties.<키>`) · 트리 · 롤업. 바뀐 것이 없으면
    그대로."""
    if not isinstance(spec, dict):
        return spec
    out = copy.deepcopy(spec)
    if rename.owns(owner):
        old, new = PROP + rename.old, PROP + rename.new
        for name in ("columns", "search", "filters"):
            if name in out:
                out[name] = _swap(out[name], old, new)
        sort = out.get("sort")
        if isinstance(sort, dict) and sort.get("field") == old:
            out["sort"] = {**sort, "field": new}
        rollups = out.get("rollups")
        if isinstance(rollups, list):
            out["rollups"] = [
                {**one, "property": rename.new}
                if isinstance(one, dict) and one.get("property") == rename.old
                else one
                for one in rollups
            ]
    tree = out.get("tree")
    if isinstance(tree, dict):
        tree = dict(tree)
        if rename.owns(owner):
            old, new = PROP + rename.old, PROP + rename.new
            if isinstance(tree.get("sort"), list):
                tree["sort"] = _swap(tree["sort"], old, new)
            if tree.get("prefix") == old:
                tree["prefix"] = new
        if "relation" in tree:
            tree["relation"] = walker.tree_relation(tree["relation"])
        out["tree"] = tree
    return out


def _rule_conditions(raw: list[Any], walker: Walker, root: str | None) -> list[Any]:
    """데이터 규칙의 조건 주소(ADR 0120) — 저장된 뷰의 조건과 같은 모양이라 같은 길로
    고친다."""
    found = copy.deepcopy(raw)
    for one in found:
        if isinstance(one, dict) and "field" in one:
            one["field"] = walker.address(one["field"], root)
    return found


def _action_parts(
    action: ObjectAction, rename: Rename, walker: Walker, root: str | None
) -> tuple[list[Any], list[Any], list[Any]]:
    """행동(ADR 0121 2단계)의 조건 · 효과 · 입력 — 조건은 데이터 규칙과 같은 길로, 효과의 칸은
    그 타입의 칸 · 관계는 관계 종류 slug · 입력은 가리키는 타입 slug 로."""
    conditions = _rule_conditions(list(action.conditions or []), walker, root)
    effects = copy.deepcopy(list(action.effects or []))
    for one in effects:
        if not isinstance(one, dict):
            continue
        for name in ("field", "via_property"):
            if isinstance(one.get(name), str) and one[name] != "status":
                one[name] = rename.key(root, one[name])
        for name in ("relation", "via_relation"):
            if isinstance(one.get(name), str):
                one[name] = rename.relation(one[name])
    inputs = copy.deepcopy(list(action.inputs or []))
    for one in inputs:
        if isinstance(one, dict) and isinstance(one.get("ref_type_slug"), str):
            one["ref_type_slug"] = rename.slug(one["ref_type_slug"])
    return conditions, effects, inputs


def _view_specs(view: SavedView, walker: Walker, root: str | None) -> tuple[Any, Any]:
    query = copy.deepcopy(view.query or {})
    for one in query.get("conditions") or []:
        if isinstance(one, dict) and "field" in one:
            one["field"] = walker.address(one["field"], root)
    sort = query.get("sort")
    if isinstance(sort, dict) and "field" in sort:
        sort["field"] = walker.address(sort["field"], root)
    summary = copy.deepcopy(view.summary or {})
    for name in ("group_by", "split_by", "metric_field"):
        if name in summary:
            summary[name] = walker.address(summary[name], root)
    return query, summary


def _metric_spec(spec: dict[str, Any], walker: Walker, root: str | None) -> dict[str, Any]:
    out = copy.deepcopy(spec or {})
    for name in ("time", "cohort"):
        one = out.get(name)
        if isinstance(one, dict) and "address" in one:
            one["address"] = walker.address(one["address"], root)
    for dimension in out.get("dimensions") or []:
        if not isinstance(dimension, dict):
            continue
        if "address" in dimension:
            dimension["address"] = walker.address(dimension["address"], root)
        for rule in dimension.get("rules") or []:
            for cond in (rule or {}).get("when") or []:
                if isinstance(cond, dict) and "field" in cond:
                    cond["field"] = walker.address(cond["field"], root)
    for name in ("filters", "share_when"):
        for cond in out.get(name) or []:
            if isinstance(cond, dict) and "field" in cond:
                cond["field"] = walker.address(cond["field"], root)
    if out.get("measure_field"):
        out["measure_field"] = walker.address(out["measure_field"], root)
    visits = out.get("visits")
    if isinstance(visits, dict) and visits.get("key"):
        visits["key"] = walker.address(visits["key"], root)
    stay = out.get("stay")
    if isinstance(stay, dict) and stay.get("periods_from"):
        stay["periods_from"] = walker.address(stay["periods_from"], root)
    return out


def _areas(areas: list[Any], rename: Rename, walker: Walker) -> list[Any]:
    out = copy.deepcopy(areas or [])
    for area in out:
        if not isinstance(area, dict):
            continue
        root = area.get("type_slug")
        if rename.owns(root):
            for name in ("fields", "ref_line"):
                if isinstance(area.get(name), list):
                    area[name] = _swap(area[name], rename.old, rename.new)
        for name in ("subject_field", "follow_field"):
            if area.get(name):
                area[name] = walker.address(area[name], root)
        for cond in area.get("conditions") or []:
            if isinstance(cond, dict) and "field" in cond:
                cond["field"] = walker.address(cond["field"], root)
        if isinstance(root, str):
            area["type_slug"] = rename.slug(root)
    return out


# --- 계획 ------------------------------------------------------------------------


def _active_jobs(db: Session, slug: str, skip: uuid.UUID | None) -> list[str]:
    """그 타입을 인자로 쥐고 도는 작업 — 끝난 뒤 이름이 바뀌면 그 작업이 엉뚱한 곳을 본다.
    `skip` 은 지금 이 일을 하는 작업 자신이다."""
    query = select(Job).where(Job.status.in_(ACTIVE))
    if skip is not None:
        query = query.where(Job.id != skip)
    rows = db.scalars(query)
    found: list[str] = []
    for job in rows:
        params = job.params or {}
        if slug in (params.get("slug"), params.get("type_slug"), params.get("type")):
            found.append(f"{job.kind}({job.status})")
    return found


def _env_mentions(name: str) -> list[str]:
    """`.env` 의 목록 설정에서 `name` 을 적은 줄 — `<slug>.<키>` 면 그 칸 하나, `<slug>` 면 그
    타입의 칸 전부. **이름 그대로** 견준다 — 앞머리로 견주면 키 `foo` 를 바꾸거나 지울 때
    `foo_bar` 를 적은 줄까지 「옛 키가 있다」 로 알렸다(2026-11-27 점검). 속성 삭제
    계획(`routes`)도 이것을 쓴다."""
    settings = get_settings()
    whole = "." not in name
    out: list[str] = []
    for setting in ("date_index_fields", "graph_calc_whole_relations"):
        raw = str(getattr(settings, setting, "") or "")
        hits: list[str] = []
        for one in (part.strip() for part in raw.split(",")):
            owner, _, field = one.partition(".")
            if (one == name) if not whole else (owner == name and bool(field)):
                hits.append(one)
        if hits:
            out.append(f"{setting.upper()}({', '.join(hits)})")
    return out


def _common_refusals(
    db: Session, owner: ObjectType, errors: list[str], skip_job: uuid.UUID | None = None
) -> None:
    """이름 바꾸기 · 타입 옮기기가 함께 막는 것 — 원천 잠금 · 원 표 · 확장 · 도는 작업."""
    if owner.managed_by:
        errors.append(
            f"{owner.label}은(는) {owner.managed_by} 가 관리하는 정의라 여기서 이름을 바꾸지 "
            f"않습니다 — 원천이 다시 보내면 옛 이름으로 되살아납니다. {owner.managed_by} 에서 "
            "바꾸거나, 원천 연동을 해제했으면 「잠금 해제」 한 뒤 바꾸십시오."
        )
    if system.is_system(owner):
        errors.append(f"{owner.label}은(는) 원 표를 비추는 타입이라 이름을 바꾸지 않습니다.")
    guarded = extension_points.guarded_types(db).get(owner.slug)
    if guarded:
        errors.append(f"{owner.label}: {guarded}")
    jobs = _active_jobs(db, owner.slug, skip_job)
    if jobs:
        errors.append(
            f"이 타입을 쥔 작업이 도는 중입니다 — {', '.join(jobs)}. 끝난 뒤에 바꾸십시오."
        )


def _core(owner: ObjectType, consumers: list[str], out: Plan, what: str) -> None:
    if not owner.core:
        return
    out.core = True
    out.core_consumers = consumers
    out.warnings.append(
        f"{owner.label}은(는) 외부에 공개 중입니다 — {what}은(는) 수신 시스템의 코드 · 주소에 "
        "박혀 있어 그쪽도 함께 바꿔야 합니다. 통보를 확인하고 accept_core 로 적용하십시오."
    )


def _common_places(db: Session, rename: Rename, walker: Walker, out: Plan) -> None:
    """뷰 · 지표 · 장표 틀 · 다른 타입의 화면 설정 — 속성과 타입이 함께 쓴다."""
    types = {one.id: one for one in db.scalars(select(ObjectType))}

    changed_types = 0
    for one in types.values():
        new_spec = list_view(one.list_view, rename, walker, one.slug)
        if new_spec != one.list_view:
            changed_types += 1
            out.edits.append(_setter(one, "list_view", new_spec))
    out.place("타입 목록 화면 설정(열 · 정렬 · 트리 · 롤업)", changed_types)

    views = 0
    for view in db.scalars(select(SavedView)):
        root = types[view.type_id].slug if view.type_id in types else None
        query, summary = _view_specs(view, walker, root)
        if query != (view.query or {}) or summary != (view.summary or {}):
            views += 1
            out.edits.append(_setter(view, "query", query))
            out.edits.append(_setter(view, "summary", summary))
    out.place("저장된 뷰(조건 · 통계 기준)", views)

    # 데이터 규칙(ADR 0120) — 주소만 고친다. 뜻이 같으니 다음 확인을 기준선으로 돌리지 않는다.
    rules = 0
    for rule in db.scalars(select(DataRule)):
        root = types[rule.type_id].slug if rule.type_id in types else None
        conditions = _rule_conditions(list(rule.conditions or []), walker, root)
        if conditions != list(rule.conditions or []):
            rules += 1
            out.edits.append(_setter(rule, "conditions", conditions))
    out.place("데이터 규칙(조건)", rules)

    # 행동(ADR 0121 2단계) — 조건 주소 · 효과의 칸과 관계 · 입력이 가리키는 타입. 키는
    # 그대로다.
    actions = 0
    for action in db.scalars(select(ObjectAction)):
        root = types[action.type_id].slug if action.type_id in types else None
        conditions, effects, inputs = _action_parts(action, rename, walker, root)
        if (
            conditions != list(action.conditions or [])
            or effects != list(action.effects or [])
            or inputs != list(action.inputs or [])
        ):
            actions += 1
            out.edits.append(_setter(action, "conditions", conditions))
            out.edits.append(_setter(action, "effects", effects))
            out.edits.append(_setter(action, "inputs", inputs))
    out.place("행동(조건 · 효과 · 입력)", actions)

    metrics = 0
    for metric in db.scalars(select(MetricDef)):
        source = types.get(metric.source_type_id)
        spec = _metric_spec(metric.spec or {}, walker, source.slug if source else None)
        if spec != (metric.spec or {}):
            metrics += 1
            out.edits.append(_setter(metric, "spec", spec))
    out.place("지표 정의(기간 · 기준 · 거르기 · 집계 칸)", metrics)

    templates = 0
    for template in db.scalars(select(SlideTemplate)):
        areas = _areas(template.areas or [], rename, walker)
        if areas != (template.areas or []):
            templates += 1
            out.edits.append(_setter(template, "areas", areas))
    out.place("장표 틀의 영역", templates)


def _setter(row: Any, name: str, value: Any) -> Callable[[], None]:
    def run() -> None:
        setattr(row, name, value)

    return run


def plan_property(
    db: Session,
    owner: ObjectType,
    prop: PropertyDef,
    to: str,
    *,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> Plan:
    """속성 키 `prop.key` → `to` — 아무것도 안 바꾸고 무엇이 바뀌는지 센다. `to` 는 검사를
    마친 키다(`services.require_key`). `consumers` 는 공개 타입의 수신 자격(라우터가 센다)."""
    old = prop.key
    out = Plan("property", owner.slug, old, to, f"{owner.label} · {prop.label}")
    rename = Rename("property", owner.slug, old, to)
    type_property_parts(db, owner, prop, to, rename, out, skip_job=skip_job)
    walker = Walker(db, rename)
    _common_places(db, rename, walker, out)
    alerts_warning(db, old, out)
    env_warning(owner, old, to, out)
    _core(owner, consumers, out, f"속성 키 「{old}」")
    out.warnings.append(
        "바깥에 적힌 것은 바꾸지 않습니다 — 정제 키트의 정의 · 칸 대응, 원천(datarelay) "
        "레시피, "
        f"MCP · 스크립트가 「{old}」 로 부르는 곳은 함께 고치십시오. 이 변경 전 스냅샷을 "
        "복원하면 "
        "옛 키가 빈 속성으로 되살아납니다."
    )
    return out


def type_property_parts(
    db: Session,
    owner: ObjectType,
    prop: PropertyDef,
    to: str,
    rename: Rename,
    out: Plan,
    *,
    skip_job: uuid.UUID | None = None,
    shared: bool = False,
) -> None:
    """타입 하나의 칸 `prop.key` → `to` — 막을 것과 그 타입에 딸린 자리(객체 값 · 정의 ·
    타입 설정 · 데이터 소스 · 뜻 찾기 · 지도 · 검토함 · 열람 제한). 타입의 키 바꾸기와 공통
    속성 키 바꾸기(구현 타입마다, `shared`, ADR 0108)가 함께 쓴다 — 주소(`_common_places`)와
    바깥 알림은 부르는 쪽이 한 번."""
    old = prop.key
    _common_refusals(db, owner, out.errors, skip_job)
    if prop.data_type in DETACHED_KINDS:
        out.errors.append(
            f"{prop.label}: 문서 · 파일 속성의 키는 바꾸지 않습니다 — 첨부 · 문서의 판 · 언급 "
            "표가 "
            "이 키로 묶여 있습니다."
        )
    if not shared:
        bound = interfaces.bound_keys(interfaces.load(db), owner.slug).get(old)
        if bound:
            out.errors.append(
                f"{prop.label}은(는) 인터페이스 「{bound}」 의 공통 속성이라 타입에서 바꾸지 "
                "않습니다 — 인터페이스에서 바꾸면 구현 타입 전부가 함께 바뀝니다."
            )
    defs = list(
        db.scalars(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "type", PropertyDef.owner_id == owner.id
            )
        )
    )
    if any(one.key == to for one in defs):
        out.errors.append(f"{owner.label}에 이미 키 「{to}」 인 속성이 있습니다.")
    if ra_reports.type_refusal(owner, defs) is None and (
        old in {one[0] for one in ra_reports.FIELDS}
        or old == ra_reports.ANCHOR
        or old.startswith(ra_reports.REF_PREFIX)
    ):
        out.errors.append(
            f"{prop.label}은(는) RA 보고서 틀의 칸이라 바꾸지 않습니다 — 보고서를 받을 때 이 "
            "키를 찾습니다."
        )
    orphan = _count_with(db, owner.id, to)
    if orphan:
        out.errors.append(
            f"{owner.label}: 키 「{to}」 에 값이 남은 객체가 {orphan:,}건 있습니다(예전에 "
            "삭제한 속성의 저장값) — 섞이지 않게 다른 키를 고르십시오."
        )

    count = _count_with(db, owner.id, old)
    out.objects += count
    out.place("객체 값", count)
    edited = db.scalar(
        select(func.count())
        .select_from(ObjectInstance)
        .where(
            ObjectInstance.type_id == owner.id,
            ObjectInstance.human_edits.has_key(PROP + old),
        )
    )
    out.place("사람이 수정한 칸 표시", int(edited or 0))
    out.place("속성 정의", 1)
    out.edits.append(_setter(prop, "key", to))

    settings: dict[str, Any] = {}
    if owner.label_prefix == PROP + old:
        settings["label_prefix"] = PROP + to
    if owner.revision_key == old:
        settings["revision_key"] = to
    template = owner.title_template or ""
    if "{" + old + "}" in template:
        settings["title_template"] = template.replace("{" + old + "}", "{" + to + "}")
    for name, value in settings.items():
        if name != "revision_key":  # 개정 칸은 값 옮기기의 차례 안에서(`move_values`)
            out.edits.append(_setter(owner, name, value))
    out.place("타입 설정(앞머리 · 개정 칸 · 이름 틀)", len(settings))

    _sources(db, owner, rename, out)
    _semantic(db, owner, rename, out)
    _graph_map(db, owner, rename, out)
    _review_ids(db, f"{owner.slug}:{old}:", f"{owner.slug}:{to}:", out)
    _restrictions(db, owner, old, to, out)


def _restrictions(db: Session, owner: ObjectType, old: str, to: str, out: Plan) -> None:
    """열람 제한(ADR 0112)의 값 · 칸 규칙 — 칸의 키를 글자로 쥐므로 새 키로 함께 바꾼다. 안
    바꾸면 그 순간부터 아무것도 가리지 않아, 가려 두었던 칸 · 객체가 모두에게 열렸다(2026-12-19
    점검). 규칙만 따라가므로 누가 무엇을 보는지는 그대로다 — 뜻으로 찾기의 재료도 같다.

    새 키를 가리키는 규칙이 이미 있으면 막는다 — 속성을 삭제해도 그 규칙은 남는데, 바꾸면 그
    규칙이 이 속성에 말없이 적용되고 칸 규칙은 둘이 된다(남은 저장값과 같은 까닭)."""
    waiting = restrictions.rules_on(db, owner.id, to)
    if waiting:
        out.errors.append(
            f"{owner.label}: 키 「{to}」 를 가리키는 열람 제한 규칙이 {len(waiting)}개 "
            "있습니다(예전에 그 키였던 속성의 규칙) — 바꾸면 그 규칙이 이 속성에 적용됩니다. "
            "정의 › 열람 제한에서 먼저 삭제하거나 다른 키를 선택하십시오."
        )
    moving = restrictions.rules_on(db, owner.id, old)
    for rule in moving:
        out.edits.append(_setter(rule, "key", to))
    out.place("열람 제한(칸 · 값 규칙)", len(moving))


def alerts_warning(db: Session, old: str, out: Plan) -> None:
    alerts = db.scalar(
        select(func.count())
        .select_from(MetricAlert)
        .where(MetricAlert.params["reference_via"].astext == old)
    )
    if alerts:
        out.warnings.append(
            f"경보 {alerts}개가 기준 너머의 칸 이름 「{old}」 를 씁니다(reference_via) — 그 "
            "칸이 이 "
            "속성이면 경보에서 수정하십시오."
        )


def env_warning(owner: ObjectType, old: str, to: str, out: Plan) -> None:
    env = _env_mentions(f"{owner.slug}.{old}")
    if env:
        out.warnings.append(
            f".env 의 {' · '.join(env)} 에 옛 키가 있습니다 — 서버 설정에서 "
            f"「{owner.slug}.{to}」 "
            "로 고치십시오(바꾸지 않으면 그 색인 · 계산이 빠집니다)."
        )


def _count_with(db: Session, type_id: uuid.UUID, key: str) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.type_id == type_id, ObjectInstance.properties.has_key(key))
        )
        or 0
    )


def _sources(db: Session, owner: ObjectType, rename: Rename, out: Plan) -> None:
    changed = 0
    for source in db.scalars(select(DataSource).where(DataSource.type_id == owner.id)):
        mapping = copy.deepcopy(source.mapping or {})
        for one in mapping.get("columns") or []:
            if isinstance(one, dict) and one.get("target") == PROP + rename.old:
                one["target"] = PROP + rename.new
        options = copy.deepcopy(source.options or {})
        for one in options.get("_refs_waiting") or []:
            if not isinstance(one, dict):
                continue
            if one.get("field") == rename.old:
                one["field"] = rename.new
            row = one.get("row")
            if isinstance(row, dict) and rename.old in row:
                row[rename.new] = row.pop(rename.old)
        if mapping != (source.mapping or {}) or options != (source.options or {}):
            changed += 1
            out.edits.append(_setter(source, "mapping", mapping))
            out.edits.append(_setter(source, "options", options))
    out.place("데이터 소스의 칸 대응 · 참조 대기", changed)


def _semantic(db: Session, owner: ObjectType, rename: Rename, out: Plan) -> None:
    row = db.get(SemanticTarget, owner.id)
    if row is not None and isinstance(row.fields, list) and rename.old in row.fields:
        out.place("뜻으로 찾기 대상의 칸", 1)
        out.edits.append(_setter(row, "fields", _swap(row.fields, rename.old, rename.new)))


def _graph_map(db: Session, owner: ObjectType, rename: Rename, out: Plan) -> None:
    count = 0
    hub = db.get(MapHubKey, owner.id)
    if hub is not None and hub.key == rename.old:
        count += 1
        out.edits.append(_setter(hub, "key", rename.new))
    mine = str(owner.id)
    for model, name in ((MapLayout, "hub_keys"), (MapCounted, "points_keys")):
        for row in db.scalars(select(model)):
            keys = getattr(row, name)
            if isinstance(keys, dict) and keys.get(mine) == rename.old:
                count += 1
                out.edits.append(_setter(row, name, {**keys, mine: rename.new}))
    out.place("지식 그래프 지도의 허브 칸", count)


def _review_ids(db: Session, old_prefix: str, new_prefix: str, out: Plan) -> None:
    """검토함이 「무시」 를 기억하는 줄 — 항목 id 에 slug · 키가 든다(`<slug>:<키>:…`)."""
    rows = list(
        db.scalars(
            select(ReviewDecision).where(
                ReviewDecision.item_id.startswith(old_prefix, autoescape=True)
            )
        )
    )
    for row in rows:
        out.edits.append(_setter(row, "item_id", new_prefix + row.item_id[len(old_prefix) :]))
    out.place("검토함의 결정 기억", len(rows))


SLUG_IN_LINK = re.compile(r"/o/([a-z][a-z0-9_]*)(?=[/?#)\s]|$)")


def plan_type(db: Session, owner: ObjectType, to: str, *, consumers: list[str]) -> Plan:
    """타입 slug `owner.slug` → `to` — 아무것도 안 바꾸고 센다. `to` 는 검사를 마친 slug 다."""
    old = owner.slug
    out = Plan("type", old, None, to, owner.label)
    rename = Rename("type", old, old, to)
    _common_refusals(db, owner, out.errors)
    taken = db.scalar(select(ObjectType.id).where(ObjectType.slug == to)) or db.scalar(
        select(ObjectInterface.id).where(ObjectInterface.slug == to)
    )
    if taken:
        out.errors.append(f"이미 「{to}」 인 타입 · 인터페이스가 있습니다.")

    out.place("타입 정의", 1)
    out.edits.append(_setter(owner, "slug", to))
    refs = list(db.scalars(select(PropertyDef).where(PropertyDef.ref_type_slug == old)))
    for one in refs:
        out.edits.append(_setter(one, "ref_type_slug", to))
    out.place("이 타입을 가리키는 참조 속성", len(refs))
    ends = 0
    for kind in db.scalars(select(RelationType)):
        src, dst = list(kind.src_type_slugs or []), list(kind.dst_type_slugs or [])
        if old in src or old in dst:
            ends += 1
            out.edits.append(_setter(kind, "src_type_slugs", _swap(src, old, to)))
            out.edits.append(_setter(kind, "dst_type_slugs", _swap(dst, old, to)))
    out.place("관계 종류의 끝", ends)

    walker = Walker(db, rename)
    _common_places(db, rename, walker, out)

    links = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectLink)
            .where(or_(ObjectLink.src_type == old, ObjectLink.dst_type == old))
        )
        or 0
    )
    out.place("원 표(계정 · 부서)와 맺은 관계", links)
    misses = int(
        db.scalar(select(func.count()).select_from(SearchMiss).where(SearchMiss.scope == old))
        or 0
    )
    out.place("못 찾은 말(별칭 후보)", misses)
    hooks = [one for one in db.scalars(select(Webhook)) if old in (one.type_slugs or [])]
    for hook in hooks:
        out.edits.append(
            _setter(hook, "type_slugs", _swap(list(hook.type_slugs or []), old, to))
        )
    out.place("웹훅의 타입 거르기", len(hooks))
    decided = list(db.scalars(select(ReviewDecision).where(ReviewDecision.type_slug == old)))
    for decision in decided:
        out.edits.append(_setter(decision, "type_slug", to))
        if isinstance(decision.undo, dict) and decision.undo.get("type_slug") == old:
            out.edits.append(_setter(decision, "undo", {**decision.undo, "type_slug": to}))
    _review_ids(db, f"{old}:", f"{to}:", out)
    out.place("검토함 결정의 타입", len(decided))
    notices = int(
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.link.startswith(f"/o/{old}/", autoescape=True))
        )
        or 0
    )
    out.place("알림의 링크", notices)

    dangling = int(
        db.scalar(
            select(func.count())
            .select_from(PropertyDef)
            .where(PropertyDef.ref_type_slug == to)
        )
        or 0
    ) + int(
        db.scalar(select(func.count()).select_from(SearchMiss).where(SearchMiss.scope == to))
        or 0
    )
    if dangling:
        out.warnings.append(
            f"「{to}」 를 가리키던 옛 자리가 {dangling}곳 있습니다(예전에 삭제한 타입의 이름) "
            "— "
            "바꾸면 그 자리가 이 타입을 가리키게 됩니다."
        )
    documents = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectDocument)
            .where(ObjectDocument.body.contains(f"/o/{old}/", autoescape=True))
        )
        or 0
    )
    if documents:
        out.warnings.append(
            f"문서 {documents}개의 본문에 옛 주소(/o/{old}/…) 링크가 있습니다 — 본문은 바꾸지 "
            "않습니다. 옛 주소로 열면 새 slug 를 안내합니다."
        )
    ra = int(
        db.scalar(
            select(func.count())
            .select_from(PropertyDef)
            .where(PropertyDef.key == f"{ra_reports.REF_PREFIX}{old}")
        )
        or 0
    )
    if ra:
        out.warnings.append(
            f"RA 보고서 타입의 참조 칸 「{ra_reports.REF_PREFIX}{old}」 은 이 slug 를 "
            "따릅니다 — "
            f"다음 받기부터 「{ra_reports.REF_PREFIX}{to}」 를 찾으니 그 칸의 키도 바꾸십시오."
        )
    env = _env_mentions(old)
    if env:
        out.warnings.append(
            f".env 의 {' · '.join(env)} 에 옛 slug 가 있습니다 — 서버 설정에서 고치십시오."
        )
    _core(owner, consumers, out, f"slug 「{old}」(주소 /api/core/{old})")
    out.warnings.append(
        f"바깥에 적힌 것은 바꾸지 않습니다 — 즐겨찾기 · 공유한 화면 주소(/o/{old}), 정제 "
        "키트의 "
        "정의, 원천 레시피, MCP · 스크립트. 옛 주소로 열면 새 slug 를 안내합니다. 이 변경 전 "
        "스냅샷을 복원하면 옛 slug 의 빈 타입이 생깁니다. 지식 그래프 · SPARQL 사본은 다음 "
        "밤에 새 "
        "이름으로 다시 섭니다."
    )
    return out


# --- 적용 ------------------------------------------------------------------------


def _chunks(db: Session, type_id: uuid.UUID, where: Any) -> Iterable[list[uuid.UUID]]:
    """조건에 맞는 객체 id 를 id 차례로 끊어 준다 — 한 바퀴가 끝나면 **처음부터 다시** 훑는다.

    값을 옮기는 데 몇 분(200만 건에 15분)이 걸리는 동안 다른 트랜잭션(화면 · MCP 의 객체
    만들기, 이중화한 서버의 둘째 워커)은 아직 옛 정의를 보고 옛 키로 객체를 만든다. id 는
    무작위(uuid4)라 지나간 자리에 들어온 줄은 한 바퀴로는 빠져, 커밋 뒤 정의에 없는 키로
    남았다 — 화면 · 내보내기에 안 보이고, 그 객체는 어느 칸을 수정해도 「정의되지 않은
    속성입니다」 로 거절됐다(2026-12-19 점검). 문장마다 새로 보는(READ COMMITTED) 덕에 다시
    훑으면 그사이 커밋된 줄이 보인다 — 관계 쪽(`rename_wide._ids_chunks`)과 같다. 부르는 쪽이
    옮긴 줄은 조건에서 빠져야 끝난다."""
    for _ in range(SWEEPS):
        last: uuid.UUID | None = None
        moved = 0
        while True:
            query = select(ObjectInstance.id).where(ObjectInstance.type_id == type_id, where)
            if last is not None:
                query = query.where(ObjectInstance.id > last)
            ids = list(db.scalars(query.order_by(ObjectInstance.id).limit(CHUNK)))
            if not ids:
                break
            moved += len(ids)
            yield ids
            last = ids[-1]
        if not moved:
            return


_OLD = "CAST(:old AS text)"
_NEW = "CAST(:new AS text)"
_COPY = text(
    f"UPDATE objects SET properties = properties || jsonb_build_object({_NEW}, "
    f"properties -> {_OLD}) WHERE id = ANY(:ids)"
)
_MOVE = text(
    f"UPDATE objects SET properties = (properties - {_OLD}) || jsonb_build_object({_NEW}, "
    f"properties -> {_OLD}) WHERE id = ANY(:ids)"
)
_EDITS = text(
    f"UPDATE objects SET human_edits = (human_edits - {_OLD}) || jsonb_build_object({_NEW}, "
    f"human_edits -> {_OLD}) WHERE type_id = :type_id AND human_edits ? {_OLD}"
)


def move_values(
    db: Session, owner: ObjectType, old: str, new: str, *, total: int, progress: Progress
) -> None:
    """객체 값의 키만 옮긴다 — `updated_at` 은 그대로. 개정 칸이면 복사 → 개정 칸 → 옮기기.

    줄은 id 차례로 끊어 읽고(앞 끊음의 끝 id 다음부터), 한 바퀴가 끝나면 처음부터 다시
    훑는다(`_chunks`) — 도는 동안 옛 키로 들어온 객체도 옮긴다. 복사는 옛 키를 남기므로 새
    키가 없는 줄만 고른다(다시 훑을 때 같은 줄이 또 잡히지 않게).

    개정 칸의 둘째 걸음은 지우기가 아니라 **옮기기**다 — 복사한 줄은 같은 값을 다시 박고 옛
    키만 지우고, 복사가 지나간 뒤 옛 키로 들어온 줄은 값을 옮긴다(지우기만 하면 그 값을
    잃는다)."""
    revision = owner.revision_key == old
    has_old = ObjectInstance.properties.has_key(old)
    steps = 2 if revision else 1
    done = 0

    def moved(count: int) -> None:
        nonlocal done
        done += count
        if progress is not None:
            progress("객체 값", min(done, total * steps), total * steps)

    if revision:
        uncopied = and_(has_old, not_(ObjectInstance.properties.has_key(new)))
        for ids in _chunks(db, owner.id, uncopied):
            db.execute(_COPY, {"old": old, "new": new, "ids": ids})
            moved(len(ids))
        # 트리거(`object_types_revision`)가 새 칸으로 같은 값을 다시 박는다 — 낡지 않는다.
        owner.revision_key = new
        db.flush()
    for ids in _chunks(db, owner.id, has_old):
        db.execute(_MOVE, {"old": old, "new": new, "ids": ids})
        moved(len(ids))
    db.execute(_EDITS, {"old": PROP + old, "new": PROP + new, "type_id": owner.id})


def move_late(db: Session, owners: Iterable[ObjectType], old: str, new: str) -> int:
    """정의를 커밋하기 **바로 앞에서 한 번 더** — 옮긴 수.

    공통 속성(ADR 0108)은 구현 타입마다 차례로 값을 옮긴다. 뒤 타입을 옮기는 동안(큰 타입이면
    몇십 분) 앞서 끝낸 타입에 옛 키로 들어온 객체는 그 타입의 바퀴가 이미 끝나 남았다. 개정
    칸이어도 이때는 옮기기다 — 개정 칸은 이미 새 키를 가리킨다(`move_values`)."""
    count = 0
    for owner in owners:
        for ids in _chunks(db, owner.id, ObjectInstance.properties.has_key(old)):
            db.execute(_MOVE, {"old": old, "new": new, "ids": ids})
            count += len(ids)
        db.execute(_EDITS, {"old": PROP + old, "new": PROP + new, "type_id": owner.id})
    return count


def apply_edits(db: Session, plan: Plan) -> None:
    for edit in plan.edits:
        edit()
    db.flush()


def residual(
    db: Session,
    plan: Plan,
    *,
    large_ref: bool,
    near: Collection[str] | None = None,
    everywhere: bool = False,
) -> list[str]:
    """바꾼 뒤에도 **깨지는** 뷰 · 지표 — 걸음의 상대가 여럿이라 못 바꾼 주소 등. 세이브포인트
    안에서 정의 · 주소를 바꿔 보고 되돌린다(`retype.breaking`). 큰 참조 칸은 키를 바꾸는 순간
    참조 색인을 통째로 다시 세우는 트리거가 돌아 흉내가 비싸다 — 건너뛰고 그렇다고 말한다.

    `near` — 다시 지을 뷰 · 지표의 뿌리(안 주면 계획의 타입). 관계 종류는 그 양끝, 끝을 안
    정한 종류는 `everywhere`(전부, ADR 0108)."""
    from app.modules.ontology import retype

    if large_ref:
        return [
            "참조 칸이 큰 타입이라 「바꾼 뒤에도 깨지는 뷰 · 지표」 흉내를 건너뛰었습니다 — "
            "적용 뒤 "
            "뷰 · 지표 화면에서 확인하십시오."
        ]
    return [
        f"바꾼 뒤에도 깨집니다(주소를 자동으로 못 바꿈) — {one}"
        # 바꾸는 키 · slug 는 그 타입의 것이다 — 그 타입에서 걸음으로 닿지 않는 뷰 · 지표는
        # 다시 짓지 않는다(`retype._around`).
        for one in retype.breaking(
            db,
            lambda: apply_edits(db, plan),
            near=None if everywhere else (near if near is not None else {plan.slug}),
        )
    ]


def type_side_tables(db: Session, old: str, new: str) -> None:
    """slug 를 글자로 쥔 큰 표 — SQL 로 한 번에."""
    db.execute(update(ObjectLink).where(ObjectLink.src_type == old).values(src_type=new))
    db.execute(update(ObjectLink).where(ObjectLink.dst_type == old).values(dst_type=new))
    # 같은 말이 새 이름 아래 이미 있으면(삭제한 타입의 남은 줄) 옛 줄은 지운다 — 유일 제약.
    db.execute(
        text(
            "DELETE FROM search_misses o WHERE o.scope = :old AND EXISTS (SELECT 1 FROM "
            "search_misses n WHERE n.scope = :new AND n.norm = o.norm)"
        ),
        {"old": old, "new": new},
    )
    db.execute(update(SearchMiss).where(SearchMiss.scope == old).values(scope=new))
    db.execute(
        text(
            "UPDATE notifications SET link = :new || substr(link, :cut) WHERE link LIKE "
            ":pattern ESCAPE '\\'"
        ),
        # slug 의 `_` 는 LIKE 에서 아무 한 글자다 — 가리지 않으면 `a_1` 을 바꿀 때 `a11` 의
        # 링크까지 바뀌었다.
        {"new": f"/o/{new}/", "cut": len(f"/o/{old}/") + 1, "pattern": f"/o/{_like(old)}/%"},
    )


def _like(value: str) -> str:
    """LIKE 의 글자 그대로 — `\\` · `%` · `_` 를 가린다(ESCAPE '\\')."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def fingerprint(plan: Plan) -> str:
    """미리 본 계획과 적용 직전 계획이 같은가 — 작업의 적용 · 요청의 `expected_fingerprint` 가
    본다.

    **수의 흔들림은 보지 않는다** — 값을 옮길 객체 · 자리마다의 건수를 넣었더니 동기화가 잦은
    타입에서는 계획 작업과 적용 작업 사이에 늘 몇 건이 늘어 적용이 영영 JOBS-20 이었다. 사람이
    읽고 고른 것은 본다: 무엇을 무엇으로 · 경고(수는 지운다) · 오류. 바뀌는 자리(`places`)는
    넣지 않는다 — 키 · slug 를 바꿀 뿐 잃는 것이 없고, 뷰 하나가 새로 생겨도 함께 바뀐다.
    「바꾼 뒤에도 깨지는 뷰 · 지표」 흉내(`residual`)는 미리 보기에서만 돌아 넣지 않는다 —
    부르는 쪽이 그 전에 센다."""
    import hashlib
    import json

    from app.modules.ontology import bounded

    body: dict[str, Any] = {
        "what": [plan.kind, plan.slug, plan.key, plan.to],
        "warnings": [bounded.without_counts(one) for one in plan.warnings],
        "errors": [bounded.without_counts(one) for one in plan.errors],
    }
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def current_slug(db: Session, slug: str) -> str | None:
    """옛 slug 가 지금 무엇인가 — 타입 slug 변경 기록(`ontology.type.rename`)을 따라간다.
    없으면 None. 옛 주소 · 북마크를 연 사람에게 새 주소를 말할 자리다."""
    from app.modules.audit.models import AuditEntry

    seen = {slug}
    current = slug
    for _ in range(10):
        found = db.scalar(
            select(AuditEntry.changes["to"].astext)
            .where(
                AuditEntry.action == "ontology.type.rename",
                AuditEntry.changes["from"].astext == current,
            )
            .order_by(AuditEntry.created_at.desc())
            .limit(1)
        )
        if not found or found in seen:
            break
        seen.add(found)
        current = found
    if current == slug:
        return None
    exists = db.scalar(select(ObjectType.id).where(ObjectType.slug == current))
    return current if exists is not None else None


def not_found_message(db: Session, slug: str) -> tuple[str, dict[str, str]]:
    """타입을 못 찾았을 때의 말 — 이름이 바뀐 것이면 새 slug 를 함께."""
    renamed = current_slug(db, slug)
    if renamed:
        return (
            f"타입을 찾을 수 없습니다: {slug} — slug 가 「{renamed}」 로 바뀌었습니다"
            f"(주소 /o/{renamed}).",
            {"renamed_to": renamed},
        )
    return f"타입을 찾을 수 없습니다: {slug}", {}
