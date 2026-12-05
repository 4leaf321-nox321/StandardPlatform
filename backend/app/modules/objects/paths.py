"""이어진 것 너머의 칸 — **고르개는 두 걸음, 주소는 넷까지.**

「미국 기업이 만든 툴만」 「개발사 국가별 툴 수」 는 목록에서 바로 나와야 하는 물음이다. 칸이
그 타입 자신의 것뿐이면, 사람은 기업 목록에서 미국 기업을 찾아 적어 두고 툴 목록으로
돌아와 하나씩 넣는다 — 그러다 포기한다.

## 주소의 모양

    ref.<참조 칸>.<칸>      참조 칸이 가리키는 것의 칸              ref.developer.country
    out.<관계>             이 객체에서 나가는 관계로 이어진 것 자체   out.used_by
    out.<관계>.<칸>        그것의 칸                             out.used_by.label
    in.<관계>[.<칸>]       들어오는 관계(방향이 있을 때만 따로 선다)
    in.<타입>:<참조 칸>[.<칸>]
                           나를 가리키는 것 — 그 타입의 참조 칸이 나를 가리키는 객체(ADR 0017)

조건(`f.<주소>.<연산>=값`)과 통계 기준(`group_by=<주소>`)이 **같은 주소**를 쓴다 — 막대를
누르면 그 주소 그대로 조건이 된다. 속성 키에는 점이 없으므로 이 주소와 겹치지 않는다.

## 고르개는 두 걸음, 주소는 넷까지

화면의 고르개는 두 걸음까지 늘어놓는다 — 「서비스 기록 → 개발모델 → 과제 › 프로젝트」, 「→ 기본
모델 › 이름」. 한 걸음만 보이던 때는 기록에서 축의 축으로 가는 물음이 대부분 막혔고, 그때마다
칸을 복사해 두라고 하면 복사한 칸이 원본과 갈린다. 두 걸음이면 고르개가 수백 줄이 되므로 화면은
치거나 훑는 고르개(제목 아래로 모은)에 싣는다. **같은 관계를 되짚는 걸음은 늘어놓지 않는다** —
끝이 출발한 쪽이다. 주소로 적으면 넷까지 받는다(`parse_chain`, ADR 0013 — 지표의 기준,
ADR 0031 — 셋에서 넷으로). 걸음의 상대가 하나로 정해져 있어야 다음 걸음을 간다.

규모(기록 200만, 2026-10-04): 두 걸음 조건 0.04~0.46초, 두 걸음 통계 2.2초(과제 › 프로젝트)
· 4.1초(기본 모델 이름 2,001가지).

**값은 걸음 수가 아니라 지나가는 줄 수다**(기록 2,000만, ADR 0031) — PostgreSQL 은 좁은
끝에서 출발하므로 끝이 좁은 네 걸음 조건(「그 부품이 교체된 기록이 있는 프로젝트」)은 2초,
프로젝트 하나에 걸린 기록 16만 건을 지나가는 세 걸음 조건은 26~70초, 2,000만 건을 지나가는
네 걸음 통계는 3분이다. 그래서 걸음 수로 막지 않고 **시간으로 막는다**(`shared/querycap`).

## 뜻 — 「이어진 것 중 하나라도」

이어진 것이 여럿이면(여러 값 참조, 여럿과 맺는 관계) 조건은 **그중 하나라도 맞으면** 걸린다.
이어진 것이 없는 객체는 이어진 것의 칸 조건에 안 걸린다 — 「개발사 › 국가 ≠ 미국」 에 개발사가
빈 툴은 안 나온다. 이어진 것이 없는 것은 그 참조 칸·관계의 「비어 있음」 으로 묻는다.

## 선의 칸 — `out.<관계>~<관계 속성>`(ADR 0043)

관계 걸음의 끝에 `~<키>` 를 붙이면 **이어진 객체가 아니라 선 자체**(관계 속성 — BOM 의 수량 ·
적용 옵션)의 칸이다. 유효 기간을 받는 종류는 `~valid_from` · `~valid_to`(시작일 · 끝날)도 선의
칸이다. 선의 칸은 주소의 끝에만 선다 — 값이지 걸음이 아니다(`ref.model.out.bom~qty` 는 되고
`out.bom~qty.label` 은 안 된다). `~` 는 slug · 속성 키에 못 들어가고 URL 질의 키에서도 안전하다
(`@` 는 계층 축, `:` 는 나를 가리키는 것, `|` 는 값 여럿이 이미 쓴다).

조건이 여럿이면 각각 「그중 하나라도」 라 `out.bom = X` 와 `out.bom~qty ≥ 4` 가 **다른 선**에서
맞을 수 있다 — 같은 선에서 함께 맞아야 하면 조건을 「같은 관계 묶음」 으로 묶는다
(`conditions.py`, `fe<번호>.`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import date
from typing import Any

from sqlalchemy import Date, String, cast, null, select, union_all
from sqlalchemy.orm import Session, aliased

from app.modules.accounts.models import User
from app.modules.objects import edges as edge_rule
from app.modules.objects import graph, refedges, system
from app.modules.objects.models import ObjectInstance, ObjectLink, ObjectRelation
from app.modules.objects.scope import Scope, as_scope
from app.modules.objects.scope import find as find_scope
from app.modules.ontology.models import DETACHED_KINDS, ObjectType, PropertyDef, RelationType
from app.shared.errors import AppError, code
from app.shared.permissions import visible_owner_clause

HOP_KINDS = ("ref", "out", "in")

#: 걸음을 몇 번까지 잇나(ADR 0031 — 셋에서 넷). 비용은 걸음 수가 아니라 지나가는 줄 수가
#: 정하고, 그것은 시간 상한(`shared/querycap`)이 막는다. 다섯부터는 사람이 주소를 읽어 뜻을
#: 확인하기 어렵다 — 화면의 고르개는 그대로 두 걸음(`PICKER_HOPS`)이다.
MAX_HOPS = 4

#: 고르개가 몇 걸음까지 늘어놓나. 주소로는 `MAX_HOPS` 까지 받는다.
PICKER_HOPS = 2

#: 들어오는 참조 걸음의 이름에서 타입과 참조 칸을 가른다 — `in.svc_case:model`. 관계 slug 에는
#: `:` 가 못 들어가 겹치지 않고, 주소의 `.` 와도 안 겹친다.
BACK_SEP = ":"

#: 이어진 것의 고정 칸.
TARGET_FIXED = {"label": "이름", "key": "식별자", "status": "상태"}

#: 선의 칸(관계 속성)을 가리키는 표시 — `out.bom~qty`(ADR 0043). slug · 속성 키에는 못
#: 들어가고(`SLUG_RE` · `KEY_RE`), 주소의 다른 구분자(`.` · `:` · `@` · `|`)와 안 겹치며, URL
#: 질의 키에서 이스케이프가 필요 없다.
EDGE_SEP = "~"

#: 선의 고정 칸 — **유효 기간을 받는 종류**의 선만(ADR 0039). 같은 키의 관계 속성이 있으면
#: 속성이 이긴다.
EDGE_FIXED = {"valid_from": "시작일", "valid_to": "끝날"}

#: 선의 칸 중 조건 · 기준으로 못 쓰는 종류 — 참조는 참조 색인(`object_refs`)이 객체의 칸만
#: 담아 「가리키는 것」 으로 못 걸고, 파일은 객체의 칸에서도 못 건다.
EDGE_UNUSABLE = ("object_ref", "file", "document")

SEP = " › "

#: 이 방향에서 **여럿과** 이어질 수 있는 관계 종류의 개수 제약.
_MANY = {"out": ("one_to_many", "many_to_many"), "in": ("many_to_one", "many_to_many")}


def is_path(field_name: str) -> bool:
    head, _, rest = field_name.partition(".")
    return head in HOP_KINDS and bool(rest)


@dataclass
class Hop:
    """한 걸음 — 참조 칸 하나, 또는 관계 종류의 한 방향."""

    kind: str
    name: str
    label: str
    target_slugs: list[str]
    target: Scope | None
    """칸을 고를 수 있는 상대 — **하나로 정해지고 원 표를 비추지 않을 때만.** 여럿이면
    「국가」 가 어느 타입의 국가인지 정해지지 않는다. 인터페이스 하나면 그 공통 속성을 고른다 —
    구현 타입이 같은 키 · 같은 모양으로 가지므로 어느 타입의 「국가」 든 같은 칸이다."""
    target_defs: list[PropertyDef]
    many: bool
    """한 객체에 여럿이 이어질 수 있나. 그러면 한 행이 여러 막대에 든다."""
    ref_def: PropertyDef | None = None
    relation: RelationType | None = None
    back_type_id: uuid.UUID | None = None
    """들어오는 참조(ADR 0017) — 나를 가리키는 객체의 타입. `back_key` 가 그 참조 칸."""
    back_key: str | None = None
    edge_defs: list[PropertyDef] = dc_field(default_factory=list)
    """관계 걸음이면 그 종류의 관계 속성(`owner_kind='relation'`) — 선의 칸(ADR 0043)."""

    @property
    def is_back(self) -> bool:
        """나를 가리키는 것 — `in.<타입>:<참조 칸>`. 참조 색인을 거꾸로 걷는다."""
        return self.back_key is not None

    @property
    def is_relation(self) -> bool:
        """관계 종류의 한 방향 — 선(`object_relations` · `object_links`)을 걷는 걸음."""
        return self.relation is not None and not self.is_back

    def edge_fields(self) -> list[EdgeField]:
        """이 걸음의 선이 가진 칸 — 관계 속성, 유효 기간을 받는 종류면 시작일 · 끝날까지."""
        if not self.is_relation or self.relation is None:
            return []
        out = [
            EdgeField(one.key, one.label, one.data_type, one, bool(one.multi))
            for one in self.edge_defs
        ]
        if self.relation.effectivity:
            taken = {one.key for one in self.edge_defs}
            out += [
                EdgeField(key, label, "date", None)
                for key, label in EDGE_FIXED.items()
                if key not in taken
            ]
        return out

    def edge_field(self, key: str) -> EdgeField | None:
        return next((one for one in self.edge_fields() if one.key == key), None)

    @property
    def heading(self) -> str:
        where = f" ({self.target.label})" if self.target else ""
        if self.is_back:
            return f"가리키는 것 · {self.label}"
        return f"{self.label}{where}" if self.kind == "ref" else f"관계 · {self.label}{where}"


@dataclass(frozen=True)
class EdgeField:
    """선의 칸 하나 — 관계 속성(`definition`)이거나 고정 칸(시작일 · 끝날 — `definition`
    없음)."""

    key: str
    label: str
    data_type: str
    definition: PropertyDef | None
    multi: bool = False


@dataclass
class PathField:
    path: str
    hop: Hop
    field: str | None
    """None 이면 관계로 이어진 것 **자체**."""
    definition: PropertyDef | None
    label: str
    data_type: str
    """`relation` 이면 상대 타입이 하나로 정해지지 않아 있음/없음만 물을 수 있다."""
    multi: bool


@dataclass
class Chain:
    """걸음을 이어 붙인 주소 — `ref.model.ref.base.series`, `ref.model.base`,
    `out.rel.label`."""

    path: str
    hops: list[Hop]
    owners: list[Resolver]
    """걸음마다 그 걸음을 가진 Resolver — 관계 걸음의 선(`edges`)과 이름 풀이가 여기서
    나온다."""
    field: str | None
    """None 이면 마지막 관계로 이어진 것 **자체**."""
    definition: PropertyDef | None
    label: str
    data_type: str
    many_hops: bool
    """걸음 중 하나라도 여럿과 이어지나."""
    multi: bool
    """`many_hops` 이거나 끝 칸이 여러 값 칸 — 한 행이 여러 막대에 든다."""
    edge: bool = False
    """끝 칸이 **선의 칸**인가(`out.<관계>~<키>`, ADR 0043) — 그러면 `field` 는 선의 칸 키,
    `definition` 은 관계 속성(시작일 · 끝날이면 None)이고 마지막 걸음은 관계 걸음이다."""

    @property
    def hop(self) -> Hop:
        return self.hops[-1]

    @property
    def ref_def(self) -> PropertyDef | None:
        return (
            self.definition
            if self.definition is not None and self.definition.data_type == "object_ref"
            else None
        )


@dataclass
class FieldOption:
    """고르개에 서는 줄 하나."""

    field: str
    label: str
    heading: str
    data_type: str
    multi: bool = False
    enum_options: list[str] | None = None
    ref_type_slug: str | None = None
    edge: bool = False
    """선의 칸(관계 속성 · 시작일 · 끝날)인가 — 같은 관계 묶음(`fe<번호>.`)으로 묶는다."""


def _no_target(hop: Hop) -> str:
    return (
        f"「{hop.label}」 너머의 칸은 고를 수 없습니다 — "
        "이어지는 타입이 하나로 정해져 있지 않거나, 원 표를 비추는 타입입니다."
    )


def _no_path(path: str, why: str) -> AppError:
    return AppError(
        code("OBJECTS", 86), f"이어진 칸을 쓸 수 없습니다: {path} — {why}", status=422
    )


class Resolver:
    """한 타입(또는 인터페이스의 구현 타입 전부)에서 한 걸음에 닿는 것들. 요청 하나에서 한 번
    만들어 여러 번 쓴다.

    인터페이스 목록이면 참조 칸은 **공통 속성**에서, 관계는 **구현 타입 중 하나라도** 끝에 설
    수 있는 것에서 나온다 — 관계로 이어진 것을 찾는 질의는 객체 id 로 묶이므로 타입을 안
    가린다.
    """

    def __init__(
        self,
        db: Session,
        target: ObjectType | Scope,
        *,
        viewer: User | None = None,
        at: edge_rule.AtArg = "today",
        _kinds: dict[str, refedges.RefKind] | None = None,
    ) -> None:
        self.db = db
        self.scope = as_scope(db, target)
        self.viewer = viewer
        """보는 사람 — 들어오는 참조 걸음은 이 사람이 볼 수 있는 객체만 잇는다(ADR 0017).
        없으면(지표 · 저장 검사) 가리지 않는다."""
        self.at: date | None = edge_rule.resolved(at)
        """기준일(ADR 0039) — 관계 걸음 · 「하위 전체」 가 그날 살아 있는 선만 따라간다. 비우면
        오늘(지표 · 저장 검사 · 고르개도 같다), None 은 기간을 안 본다. 다음 걸음의 Resolver 도
        같은 날을 쓴다."""
        self._hops: list[Hop] | None = None
        self._children: dict[str, Resolver] = {}
        self._kinds = _kinds
        self._trees: dict[str, graph.Tree | None] = {}

    def tree_of(self, type_slug: str | None) -> graph.Tree | None:
        """그 타입의 트리(`list_view.tree`) — 조건의 「하위 전체」 가 펼칠 관계. 트리를 안
        정했거나 타입이 아니면(인터페이스) None."""
        if not type_slug:
            return None
        if type_slug not in self._trees:
            row = self.db.scalar(select(ObjectType).where(ObjectType.slug == type_slug))
            relation, parent_end = graph.tree_spec(row.list_view if row else None)
            self._trees[type_slug] = (
                graph.Tree(relation, parent_end, row.id, row.label)
                if row is not None and relation is not None
                else None
            )
        return self._trees[type_slug]

    def subtree_of(
        self, type_slug: str | None, roots: list[uuid.UUID]
    ) -> list[uuid.UUID] | None:
        """그 타입의 트리로 roots 와 그 아래 전부 — 조건의 「하위 전체」. 트리가 없으면
        None."""
        tree = self.tree_of(type_slug)
        return None if tree is None else graph.subtree_ids(self.db, tree, roots, at=self.at)

    def supertree_of(
        self, type_slug: str | None, leaves: list[uuid.UUID]
    ) -> list[uuid.UUID] | None:
        """leaves 와 그 위 전부 — 조건의 「위 전부」(`above`). 트리는 **값(아래의 것)의
        타입**의 것이다: 「이 부품을 담은 모델」 은 부품의 트리(구성)로 올라간다 — 모델
        타입에는 트리가 없어도 된다. 값의 타입에 트리가 없으면 `type_slug`(목록의 타입)의
        트리로, 그것도 없으면 None."""
        if not leaves:
            return []
        rows = self.db.execute(
            select(ObjectInstance.id, ObjectType.slug)
            .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
            .where(graph.any_of(ObjectInstance.id, leaves))
        )
        by_type: dict[str, list[uuid.UUID]] = {}
        for one_id, slug in rows:
            by_type.setdefault(slug, []).append(one_id)
        found: list[uuid.UUID] = []
        orphans: list[uuid.UUID] = []
        for slug, ids in by_type.items():
            tree = self.tree_of(slug)
            if tree is None:
                orphans += ids
            else:
                found += graph.supertree_ids(self.db, tree, ids, at=self.at)
        if orphans:
            own = self.tree_of(type_slug)
            if own is not None:
                found += graph.supertree_ids(self.db, own, orphans, at=self.at)
            elif not found:
                return None
            else:
                found += orphans
        return list(dict.fromkeys(found))

    def ref_kinds(self) -> dict[str, refedges.RefKind]:
        """이 설치의 참조 칸 전부 — 걸음의 상대에서 다시 걸을 때도 한 번만 읽는다."""
        if self._kinds is None:
            self._kinds = refedges.kinds(self.db)
        return self._kinds

    def seen(self, entity: Any) -> list[Any]:
        """걸음으로 이은 객체에 걸 가시성 — 보는 사람이 없거나 시스템 관리자면 없다.

        **모든 걸음이 같은 규칙이다** — 들어오는 참조(ADR 0017)만 걸려 있던 때는 관계 걸음
        (`in.<관계>`)으로 묶으면 남의 부서 객체 이름이 막대 이름으로 나왔고, 참조 칸 너머의
        칸(`ref.<칸>.<칸>`)으로 거르면 못 보는 객체의 값을 하나씩 떠볼 수 있었다
        (2026-10-08)."""
        if self.viewer is None or self.viewer.is_system_admin:
            return []
        return [visible_owner_clause(self.viewer, entity.owner_workspace_id)]

    def _touches(self, allowed: list[str] | None) -> bool:
        """이 범위의 객체가 그 끝에 설 수 있나. 비어 있으면(None) 제약이 없다."""
        return allowed is None or bool(self.scope.match_slugs & set(allowed))

    def hops(self) -> list[Hop]:
        if self._hops is None:
            self._hops = self._load()
        return self._hops

    def _load(self) -> list[Hop]:
        db = self.db
        targets: dict[str, Scope | None] = {}

        def fields_of(slug: str | None) -> tuple[Scope | None, list[PropertyDef]]:
            """상대 하나 — 타입이면 그 속성, 인터페이스면 공통 속성. 걸음마다 안 읽는다."""
            if not slug:
                return None, []
            if slug not in targets:
                found = find_scope(db, slug)
                if found is not None and self.viewer is not None:
                    # 건너간 타입에서 그 사람에게 가려진 칸(ADR 0112)은 끝 칸으로 못 쓴다.
                    found = found.for_viewer(self.viewer)
                one_type = found.object_type if found is not None else None
                # 원 표를 비추는 타입(부서 · 계정)은 칸 정의가 없다.
                if one_type is not None and system.is_system(one_type):
                    found = None
                targets[slug] = found
            target = targets[slug]
            return (target, target.defs) if target is not None else (None, [])

        out: list[Hop] = []
        for one in self.scope.defs:
            if one.data_type != "object_ref":
                continue
            target, defs = fields_of(one.ref_type_slug)
            # 원 표를 비추는 타입(부서·계정)은 칸 정의가 없다 — 참조 칸 자체가 이미 기준이다.
            if target is None:
                continue
            out.append(
                Hop(
                    "ref",
                    one.key,
                    one.label,
                    [target.slug],
                    target,
                    defs,
                    one.multi,
                    ref_def=one,
                )
            )

        relations = list(
            db.scalars(
                select(RelationType)
                .where(RelationType.is_active.is_(True))
                .order_by(RelationType.label)
            )
        )
        # 선의 칸(관계 속성, ADR 0043) — 종류마다 따로 읽지 않는다.
        owned: dict[uuid.UUID, list[PropertyDef]] = {}
        if relations:
            for prop in db.scalars(
                select(PropertyDef)
                .where(
                    PropertyDef.owner_kind == "relation",
                    PropertyDef.owner_id.in_([one.id for one in relations]),
                )
                .order_by(PropertyDef.sort_order, PropertyDef.key)
            ):
                owned.setdefault(prop.owner_id, []).append(prop)
        for relation in relations:
            src, dst = relation.src_type_slugs, relation.dst_type_slugs
            sides: list[tuple[str, list[str] | None, str]] = []
            if relation.directed:
                if self._touches(src):
                    sides.append(("out", dst, relation.label))
                if self._touches(dst):
                    sides.append(
                        ("in", src, relation.inverse_label or f"{relation.label} (반대)")
                    )
            elif self._touches(src):
                # 방향이 없으면 한 줄만 선다 — 양쪽이 같은 말로 읽힌다.
                sides.append(("out", dst, relation.label))
            elif self._touches(dst):
                sides.append(("out", src, relation.label))
            for kind, theirs, label in sides:
                slugs = list(theirs or [])
                target, defs = fields_of(slugs[0]) if len(slugs) == 1 else (None, [])
                many = (
                    relation.cardinality in _MANY[kind]
                    if relation.directed
                    else relation.cardinality != "one_to_one"
                )
                out.append(
                    Hop(
                        kind,
                        relation.slug,
                        label,
                        slugs,
                        target,
                        defs,
                        many,
                        relation=relation,
                        edge_defs=owned.get(relation.id, []),
                    )
                )

        # **나를 가리키는 것**(ADR 0017) — 다른 타입의 참조 칸이 이 범위의 타입을 가리키면
        # 그 칸을 거꾸로 걷는 걸음. 축에서 기록으로 내려가는 물음(「증상이 S07 인 기록이 있는
        # 모델」)이 이것이다. 언제나 여럿이다.
        mine = set(self.scope.type_slugs)
        for kind_ in self.ref_kinds().values():
            if not mine & {one.slug for one in kind_.dst_types}:
                continue
            owner = kind_.src_type
            target, defs = fields_of(owner.slug)
            if target is None:
                continue
            # 역방향 이름을 안 적었으면 「가리키는 타입(칸)」 — 같은 타입의 두 칸이 같은 이름이
            # 되지 않게.
            named = kind_.inverse_label != owner.label
            out.append(
                Hop(
                    "in",
                    f"{owner.slug}{BACK_SEP}{kind_.key}",
                    kind_.inverse_label if named else f"{owner.label}({kind_.label})",
                    [owner.slug],
                    target,
                    defs,
                    True,
                    back_type_id=owner.id,
                    back_key=kind_.key,
                )
            )
        return out

    def hop(self, kind: str, name: str) -> Hop | None:
        """이 범위에서 한 걸음 — 참조 칸 이름이나 관계 slug 로."""
        found = next(
            (one for one in self.hops() if one.kind == kind and one.name == name), None
        )
        if found is None and kind == "in":
            # 방향 없는 관계는 out 으로만 선다 — in 으로 적어도 같은 것으로 읽는다.
            found = next(
                (
                    one
                    for one in self.hops()
                    if one.kind == "out"
                    and one.name == name
                    and one.relation is not None
                    and not one.relation.directed
                ),
                None,
            )
        return found

    def child(self, hop: Hop) -> Resolver:
        """걸음의 상대에서 다시 걷는 Resolver — 상대가 하나로 정해졌을 때만. 같은 상대는 한
        번만 만든다(걸음마다 관계 종류를 다시 읽지 않게)."""
        if hop.target is None:  # pragma: no cover - parse_chain 이 먼저 거른다
            raise _no_path(f"{hop.kind}.{hop.name}", "상대가 하나로 정해져 있지 않습니다.")
        slug = hop.target.slug
        if slug not in self._children:
            self._children[slug] = Resolver(
                self.db, hop.target, viewer=self.viewer, at=self.at, _kinds=self.ref_kinds()
            )
        return self._children[slug]

    def parse_chain(self, path: str, *, max_hops: int = MAX_HOPS) -> Chain:
        """주소 → 걸음들과 끝 칸. 걸음은 `ref.<칸>` · `out.<관계>` · `in.<관계>` 가 이어진
        것이고, 끝은 칸 하나(없으면 마지막 관계로 이어진 것 자체). 마지막 관계 걸음에
        `~<키>` 가 붙으면 끝은 **선의 칸**이다(ADR 0043)."""
        head, mark, edge_key = path.partition(EDGE_SEP)
        if mark:
            return self._edge_chain(path, head, edge_key, max_hops=max_hops)
        tokens = path.split(".")
        hops: list[Hop] = []
        owners: list[Resolver] = []
        owner: Resolver = self
        index = 0
        while index + 1 < len(tokens) and tokens[index] in HOP_KINDS:
            kind, name = tokens[index], tokens[index + 1]
            if len(hops) >= max_hops:
                raise _no_path(path, f"걸음은 {max_hops}번까지 잇습니다.")
            hop = owner.hop(kind, name)
            if hop is None:
                where = "이 타입" if not hops else f"「{hops[-1].label}」"
                raise _no_path(
                    path,
                    f"참조 칸이나 관계 종류가 바뀌었거나, {where}과 이어져 있지 않습니다: "
                    f"{kind}.{name}",
                )
            hops.append(hop)
            owners.append(owner)
            index += 2
            if index < len(tokens):
                if hop.target is None:
                    raise _no_path(path, _no_target(hop))
                owner = owner.child(hop)
        if not hops:
            raise _no_path(path, "주소는 ref.<칸> · out.<관계> · in.<관계> 로 시작합니다.")
        rest = tokens[index:]
        if len(rest) > 1:
            raise _no_path(
                path, f"끝은 칸 하나여야 합니다 — 「{'.'.join(rest)}」 는 칸 이름이 아닙니다."
            )
        last = hops[-1]
        many_hops = any(one.many for one in hops)
        heading = SEP.join(one.label for one in hops)
        if not rest:
            if last.kind == "ref":
                # 고쳐 쓸 주소를 그대로 말한다 — 「걸음을 잇는다」 고 생각하면 끝까지
                # `ref.<칸>` 으로 적기 쉽다(`ref.model.ref.base` → `ref.model.base`).
                fixed = ".".join([*tokens[: index - 2], last.name]) if len(hops) > 1 else None
                raise _no_path(
                    path,
                    f"참조 칸 자체는 「{fixed}」 로 씁니다 — 주소는 칸 이름으로 끝납니다."
                    if fixed
                    else f"참조 칸 자체는 그 칸 이름({last.name})으로 씁니다.",
                )
            return Chain(
                path,
                hops,
                owners,
                None,
                None,
                heading,
                "object_ref" if len(last.target_slugs) == 1 else "relation",
                many_hops,
                many_hops,
            )
        field_name = rest[0]
        if last.target is None:
            raise _no_path(path, _no_target(last))
        if field_name in TARGET_FIXED:
            return Chain(
                path,
                hops,
                owners,
                field_name,
                None,
                f"{heading}{SEP}{TARGET_FIXED[field_name]}",
                "enum" if field_name == "status" else "text",
                many_hops,
                many_hops,
            )
        definition = next((one for one in last.target_defs if one.key == field_name), None)
        if definition is None:
            raise _no_path(path, f"「{last.target.label}」 에 없는 칸입니다: {field_name}")
        return Chain(
            path,
            hops,
            owners,
            field_name,
            definition,
            f"{heading}{SEP}{definition.label}",
            definition.data_type,
            many_hops,
            many_hops or definition.multi,
        )

    def _edge_chain(self, path: str, head: str, key: str, *, max_hops: int) -> Chain:
        """`<걸음들>~<선의 칸>` — 앞은 걸음으로 끝나고, 마지막 걸음은 관계 걸음이어야 한다."""
        if not key or "." in key or EDGE_SEP in key:
            raise _no_path(
                path,
                "관계 속성(~)은 주소 끝에 하나만 씁니다 — out.<관계>~<관계 속성>"
                "(관계 속성 너머로는 걷지 않습니다).",
            )
        tokens = head.split(".")
        if len(tokens) % 2 or tokens[-2] not in HOP_KINDS:
            raise _no_path(
                path,
                "관계 속성(~)은 관계 걸음 바로 뒤에 붙습니다 — out.<관계>~<관계 속성>, "
                "in.<관계>~<관계 속성>.",
            )
        if tokens[-2] == "ref":
            raise _no_path(
                path,
                f"참조 칸({tokens[-1]})에는 관계 속성이 없습니다 — 관계 속성(~)은 관계 걸음"
                "(out. · in.<관계>) 뒤에만 섭니다.",
            )
        chain = self.parse_chain(head, max_hops=max_hops)
        last = chain.hop
        if not last.is_relation:
            raise _no_path(
                path,
                f"「{last.label}」 에는 관계 속성이 없습니다 — 관계 속성(~)은 관계 걸음"
                "(out. · in.<관계>) 뒤에만 섭니다(참조 칸 · 나를 가리키는 것은 관계가 "
                "아닙니다).",
            )
        found = last.edge_field(key)
        if found is None:
            have = ", ".join(one.key for one in last.edge_fields())
            raise _no_path(
                path,
                f"「{last.label}」 관계에 없는 관계 속성입니다: {key}. 있는 것: "
                f"{have or '(없음 — 관계 속성은 정의 가져오기로 추가합니다)'}",
            )
        return Chain(
            path,
            chain.hops,
            chain.owners,
            key,
            found.definition,
            f"{chain.label} 관계{SEP}{found.label}",
            found.data_type,
            chain.many_hops,
            chain.many_hops or found.multi,
            edge=True,
        )

    def parse(self, path: str) -> PathField:
        """한 걸음 주소 — 고르개 · 옛 호출자용. 걸음을 잇는 것은 `parse_chain`."""
        chain = self.parse_chain(path, max_hops=1)
        return PathField(
            chain.path,
            chain.hop,
            chain.field,
            chain.definition,
            chain.label,
            chain.data_type,
            chain.multi,
        )

    def edges(self, hop: Hop, name: str, *, edge: bool = False) -> Any:
        """(me, other) — 이 타입의 객체와 관계로 이어진 것의 id. 객체끼리의 관계와 원 표와
        이은 선(`object_links`)을 함께 본다: 「사용 부서」 는 대개 뒤쪽에 있다.

        `edge` 면 **선의 칸**도 싣는다(ADR 0043) — `props`(관계 속성) · `valid_from` ·
        `valid_to`. 원 표와 이은 선은 기간이 없어 둘이 비어 있다. 안 쓰는 질의(대부분)는 예전과
        같은 열만 든다.

        **읽을 것이 하나면 uuid 그대로 낸다**(대부분 — 방향 있는 관계의 저쪽이 객체 타입뿐).
        예전에는 늘 `other` 를 글자로 바꿔 냈고, 저쪽 객체를 `objects.id::text = other` 로
        이어야 했다 — 그 조인은 색인을 못 타 객체 표 전부(기록 2,000만 건)를 훑었고, 행 수
        어림도 2.5억으로 틀어져 계획 전체가 나빠졌다(모델 6천 개의 네 걸음 통계 21초, ADR
        0031). 저쪽은 `reaches` 로 잇는다 — 이 열의 형이 무엇이든 맞게.

        **여럿을 합칠 때는(방향 없는 관계 · 객체와 원 표가 섞인 끝) 예전처럼 글자로** 합친다.
        uuid 를 `UNION ALL` 로 합친 선 위에서 묶으면 PostgreSQL 16 이 「could not find pathkey
        item to sort」 내부 오류를 냈다(16.15, 2026-10-15)."""
        relation = hop.relation
        if relation is None:  # pragma: no cover - 참조 칸 걸음에는 부르지 않는다
            raise ValueError("관계가 아닌 걸음입니다")
        mine = self.scope.type_slugs
        types = system.types_by_slug(self.db)
        theirs = [types[slug] for slug in hop.target_slugs if slug in types]
        # 끝을 안 정한 관계면 둘 다 볼 수 있다.
        to_objects = not theirs or any(not system.is_system(one) for one in theirs)
        to_links = not theirs or any(system.is_system(one) for one in theirs)

        def carried(props: Any, valid_from: Any, valid_to: Any) -> list[Any]:
            if not edge:
                return []
            return [
                props.label("props"),
                valid_from.label("valid_from"),
                valid_to.label("valid_to"),
            ]

        def between(me: Any, other: Any, text: bool) -> Any:
            """객체끼리의 선 — 저쪽 끝은 **보는 사람이 볼 수 있는 객체만**(`seen`). 원 표와
            이은 선의 저쪽은 부서 · 계정이라 부서 소유가 아니다(늘 보인다)."""
            end_id = cast(other, String) if text else other
            stmt = select(
                me.label("me"),
                end_id.label("other"),
                *carried(
                    ObjectRelation.properties,
                    ObjectRelation.valid_from,
                    ObjectRelation.valid_to,
                ),
            ).where(
                ObjectRelation.relation == relation.slug,
                edge_rule.alive(ObjectRelation, self.at),
            )
            end = aliased(ObjectInstance)
            visible = self.seen(end)
            if visible:
                stmt = stmt.join(end, end.id == other).where(*visible)
            return stmt

        def linked(me: Any, other: Any, text: bool) -> Any:
            end_id = cast(other, String) if text else other
            me_type = ObjectLink.src_type if me is ObjectLink.src_id else ObjectLink.dst_type
            return select(
                me.label("me"),
                end_id.label("other"),
                *carried(ObjectLink.properties, cast(null(), Date), cast(null(), Date)),
            ).where(ObjectLink.relation == relation.slug, me_type.in_(mine))

        pairs: list[tuple[Any, Any, Any]] = []
        if hop.kind == "out" or not relation.directed:
            if to_objects:
                pairs.append(
                    (between, ObjectRelation.src_object_id, ObjectRelation.dst_object_id)
                )
            if to_links:
                pairs.append((linked, ObjectLink.src_id, ObjectLink.dst_id))
        if hop.kind == "in" or not relation.directed:
            if to_objects:
                pairs.append(
                    (between, ObjectRelation.dst_object_id, ObjectRelation.src_object_id)
                )
            if to_links:
                pairs.append((linked, ObjectLink.dst_id, ObjectLink.src_id))

        if len(pairs) == 1:
            make, me, other = pairs[0]
            return make(me, other, False).subquery(name)
        return union_all(*(make(me, other, True) for make, me, other in pairs)).subquery(name)

    def names(self, hop: Hop, keys: list[str]) -> dict[str, str]:
        """관계로 이어진 것들의 이름 — 원 표(부서 등)에서 먼저, 나머지는 객체에서."""
        wanted: set[uuid.UUID] = set()
        for one in keys:
            try:
                wanted.add(uuid.UUID(one))
            except ValueError:
                continue
        out: dict[str, str] = {}
        if not wanted:
            return out
        types = system.types_by_slug(self.db)
        for slug in hop.target_slugs:
            target = types.get(slug)
            if target is not None and system.is_system(target):
                for key, ref in (
                    system.source_of(target).lookup(self.db, sorted(wanted)).items()
                ):
                    out[str(key)] = ref.label
        rest = [one for one in wanted if str(one) not in out]
        if rest:
            # 걸음이 이미 거르지만(`edges`), 이름표는 따로 한 번 더 — 못 보는 객체의 이름이
            # 막대 이름으로 나가면 그것이 곧 샌 것이다.
            hidden = system.hidden_objects(self.db, self.viewer, rest)
            # 이름 칸만 읽는다 — 이어진 칸(ADR 0043)은 한 쪽에 기록 수천 개의 이름을 묻는데,
            # 객체를 통째로(속성 JSONB 까지) 읽으면 그것이 질의보다 오래 걸렸다(200줄 x 20).
            for row_id, label, deleted_at in self.db.execute(
                select(
                    ObjectInstance.id, ObjectInstance.label, ObjectInstance.deleted_at
                ).where(ObjectInstance.id.in_(rest))
            ):
                if row_id in hidden:
                    out[str(row_id)] = system.HIDDEN_LABEL
                    continue
                out[str(row_id)] = label if deleted_at is None else f"{label} (지워짐)"
        return out

    def options(self, *, for_group: bool, depth: int = PICKER_HOPS) -> list[FieldOption]:
        """고르개에 붙일 줄들 — 걸음마다 제목 아래로. 한 걸음 것을 모두 낸 뒤 두 걸음 것.

        둘째 걸음은 첫 걸음의 상대가 하나로 정해졌을 때만 간다(`parse_chain` 과 같은 규칙).
        **같은 관계를 되짚는 걸음은 뺀다** — 「부품 → 공급사 → (공급) → 부품」 의 끝은 출발한
        쪽이라, 칸 목록만 두 배로 길게 하고 물음은 거의 없다."""
        out: list[FieldOption] = []
        for hop in self.hops():
            out.extend(_hop_options(hop, for_group, hop.heading))
        if depth < 2:
            return out
        for first in self.hops():
            if first.target is None:
                continue
            for second in self.child(first).hops():
                if _reverses(first, second, self.scope):
                    continue
                out.extend(
                    _hop_options(
                        second,
                        for_group,
                        f"{first.label}{SEP}{second.heading}",
                        path=f"{first.kind}.{first.name}.",
                        label=f"{first.label}{SEP}",
                        many=first.many,
                    )
                )
        return out


def _reverses(first: Hop, second: Hop, mine: Scope) -> bool:
    """둘째 걸음이 첫 걸음을 되짚나 — 같은 관계를 반대 방향으로(방향 없는 관계면 같은
    쪽으로), 또는 참조 칸을 거꾸로(모델 → 가리키는 기록 → 그 기록의 모델)."""
    if first.kind == "ref" and second.is_back:
        return second.back_key == first.name and second.back_type_id in mine.type_ids
    if first.is_back and second.kind == "ref":
        return second.name == first.back_key and bool(
            set(second.target_slugs) & set(mine.type_slugs)
        )
    if first.relation is None or second.relation is None or first.name != second.name:
        return False
    return first.kind != second.kind or not first.relation.directed


def _hop_options(
    hop: Hop,
    for_group: bool,
    heading: str,
    *,
    path: str = "",
    label: str = "",
    many: bool = False,
) -> list[FieldOption]:
    """걸음 하나의 줄들 — 관계로 이어진 것 자체와 상대의 칸. `path` · `label` 은 앞 걸음."""
    out: list[FieldOption] = []
    prefix = f"{path}{hop.kind}.{hop.name}"
    many = many or hop.many
    # 이어진 것 **자체** — 관계는 조건 · 기준 둘 다, 나를 가리키는 것은 조건만(있음 · 없음 ·
    # 특정 객체). 그것으로 묶으면 가리키는 기록마다 막대 하나가 된다.
    if hop.relation is not None or (hop.is_back and not for_group):
        single = hop.target_slugs[0] if len(hop.target_slugs) == 1 else None
        out.append(
            FieldOption(
                prefix,
                f"{label}{hop.label}",
                heading,
                "object_ref" if single else "relation",
                many,
                None,
                single,
            )
        )
    # **선의 칸**(ADR 0043) — 관계 속성 · 시작일 · 끝날. 상대가 하나로 안 정해져도 선은 있다.
    for edge in hop.edge_fields():
        if edge.data_type in EDGE_UNUSABLE:
            continue
        out.append(
            FieldOption(
                f"{prefix}{EDGE_SEP}{edge.key}",
                f"{label}{hop.label} 관계{SEP}{edge.label}",
                heading,
                edge.data_type,
                many or edge.multi,
                (
                    list(edge.definition.enum_options)
                    if edge.definition is not None and edge.definition.enum_options
                    else None
                ),
                edge=True,
            )
        )
    if hop.target is None:
        return out
    for key, fixed in TARGET_FIXED.items():
        # 조건의 고정 칸은 목록과 같게 이름·식별자뿐이다(상태는 따로 거른다).
        if key == "status" and not for_group:
            continue
        if key == "key" and hop.target.key_policy == "none":
            continue
        out.append(
            FieldOption(
                f"{prefix}.{key}",
                f"{label}{hop.label}{SEP}{fixed}",
                heading,
                "enum" if key == "status" else "text",
                many,
            )
        )
    for one in hop.target_defs:
        if one.data_type in DETACHED_KINDS:
            continue
        out.append(
            FieldOption(
                f"{prefix}.{one.key}",
                f"{label}{hop.label}{SEP}{one.label}",
                heading,
                one.data_type,
                many or one.multi,
                list(one.enum_options) if one.enum_options else None,
                one.ref_type_slug,
            )
        )
    return out


def ends_at_hop(path: str) -> bool:
    """주소가 걸음으로 끝나나(관계로 이어진 것 **자체**) — 칸으로 끝나면 조각 수가 홀수다.
    `out.used_by` · `ref.model.out.used_by` 는 걸음, `ref.model.series` 는 칸. 선의 칸
    (`out.bom~qty`)은 칸이다."""
    return EDGE_SEP not in path and len(path.split(".")) % 2 == 0


def is_edge_field(path: str) -> bool:
    """주소가 선의 칸으로 끝나나(`out.<관계>~<키>`, ADR 0043)."""
    return is_path(path) and EDGE_SEP in path


def reaches(target: Any, edges: Any) -> Any:
    """선(`Resolver.edges`)의 저쪽 끝이 이 객체 — uuid 면 색인(`objects` 의 기본 키)을 타고,
    여럿을 합친 선(글자)이면 글자로 견준다."""
    other = edges.c.other
    if isinstance(other.type, String):
        return cast(target.id, String) == other
    return target.id == other
