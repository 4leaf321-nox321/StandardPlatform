"""이름 바꾸기 넓히기(ADR 0108) — 관계 종류 slug · 인터페이스 slug · 공통 속성 키 · 관계 칸 키.

ADR 0093 의 틀(`rename.py`)을 그대로 쓴다 — **바꾼다**(`Plan.places`) ·
**알린다**(`warnings`) · **막는다**(`errors`), 주소는 걸음마다 주인을 따라(`rename.Walker`),
미리 본 그 계획의 지문(`rename.fingerprint`). 여기는 넷 각각이 **어디에 적혀 있나**만 안다.

- **관계 종류 slug** — 선(`object_relations.relation`)이 FK 없이 글자로 쥔다. 끊긴 선의 기록 ·
  제안된 관계 · 원 표와 맺은 관계 · 그래프 계산의 결과도 같다. 선은 수백만일 수 있어 SQL 로
  끊어 옮기고(`relation_side_tables`), `updated_at` 을 안 올린다(값이 바뀐 것이 아니다).
- **인터페이스 slug** — 구현 타입의 `interface_slugs`, 이어받는 인터페이스의 `extends_slugs`,
  그것을 가리키는 참조 칸 · 관계의 끝, 웹훅 · 못 찾은 말의 범위.
- **공통 속성 키** — 그 키는 구현 타입마다 **제 칸으로도** 있다(`interfaces.contract`). 그래서
  인터페이스의 정의와 구현 타입 전부의 정의 · 객체 값 · 설정을 함께 바꾼다 — 타입 하나의 키
  바꾸기의 몫(`rename.type_property_parts`)을 구현 타입마다 한 번씩, 주소는 한 번에.
- **관계 칸 키** — 그 종류의 선(과 원 표와 맺은 선 · 제안)마다 `properties` 의 JSONB 키.
"""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.datasources.models import DataSource
from app.modules.graph.models import GraphCalcScore, GraphCalcSimilar
from app.modules.objects.models import (
    GraphEdgeSnapshot,
    ObjectLink,
    ObjectRelation,
    ObjectRelationTombstone,
    RelationProposal,
    SearchMiss,
)
from app.modules.ontology import interfaces
from app.modules.ontology.models import (
    ObjectInterface,
    ObjectType,
    PropertyDef,
    RelationType,
)
from app.modules.ontology.rename import (
    CHUNK,
    Plan,
    Progress,
    Rename,
    Walker,
    _active_jobs,
    _common_places,
    _setter,
    _swap,
    alerts_warning,
    env_warning,
    list_view,
    type_property_parts,
)
from app.modules.webhooks.models import Webhook

#: 계획 · 작업의 `target` — 라우터 · 작업이 이것으로 가른다.
TARGETS = ("relation", "interface", "interface_property", "relation_property")
#: 선 한 줄(일괄 입력 · 데이터 소스의 관계 적재 · 기다리는 선)에서 끝점 · 근거 · 기간이 쓰는
#: 이름 — 관계 칸이 이 키면 그 줄에서 칸 값과 섞인다.
EDGE_ROW_FIELDS = frozenset(
    {
        "src",
        "dst",
        "relation",
        "dst_type",
        "src_type",
        "evidence_note",
        "valid_from",
        "valid_to",
    }
)


def _count(db: Session, model: Any, *where: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def _jobs_refusal(db: Session, slug: str, what: str, errors: list[str], skip: Any) -> None:
    jobs = _active_jobs(db, slug, skip)
    if jobs:
        errors.append(
            f"이 {what}을(를) 쥔 작업이 도는 중입니다 — {', '.join(jobs)}. 끝난 뒤에 "
            "바꾸십시오."
        )


def _interface_lists(db: Session, rename: Rename, walker: Walker, out: Plan) -> None:
    """인터페이스 목록 화면 설정(열 · 정렬 · 거르기 · 찾기 · 트리)."""
    changed = 0
    for one in db.scalars(select(ObjectInterface)):
        spec = list_view(one.list_view, rename, walker, one.slug)
        if spec != one.list_view:
            changed += 1
            out.edits.append(_setter(one, "list_view", spec))
    out.place("인터페이스 목록 화면 설정", changed)


def _addresses(db: Session, rename: Rename, out: Plan) -> None:
    walker = Walker(db, rename)
    _common_places(db, rename, walker, out)
    _interface_lists(db, rename, walker, out)


# --- 관계 종류 slug ------------------------------------------------------------------


def relation_public(db: Session, kind: RelationType) -> bool:
    """코어 카탈로그에 실리는 종류인가 — 켜져 있고 양끝에 공개 타입이 설 수 있다
    (`coreapi.services.open_relation_kinds` 와 같은 판정을 느슨하게 — 알리기만 한다)."""
    if not kind.is_active:
        return False
    open_slugs = set(db.scalars(select(ObjectType.slug).where(ObjectType.core.is_(True))))
    if not open_slugs:
        return False
    ends = interfaces.load_ends(db)

    def opened(slugs: list[str] | None) -> bool:
        found = ends.expand(list(slugs or []))
        return found is None or bool(found & open_slugs)

    return opened(kind.src_type_slugs) and opened(kind.dst_type_slugs)


def relation_near(kind: RelationType) -> set[str] | None:
    """흉내(`retype.breaking`)가 다시 지을 뷰 · 지표의 뿌리 — 그 종류의 양끝(인터페이스는
    구현 타입으로 편다). 끝을 하나도 안 적은 종류는 None(어느 타입에서나 걷는다 — 전부)."""
    ends = set(kind.src_type_slugs or []) | set(kind.dst_type_slugs or [])
    return ends or None


def _relation_refusals(
    db: Session, kind: RelationType, errors: list[str], skip_job: uuid.UUID | None
) -> None:
    if kind.managed_by:
        errors.append(
            f"{kind.label}은(는) {kind.managed_by} 가 관리하는 관계 종류라 여기서 이름을 "
            "바꾸지 않습니다 — 원천이 다시 보내면 옛 이름으로 되살아납니다. "
            f"{kind.managed_by} 에서 바꾸거나, 원천 연동을 해제했으면 「잠금 해제」 한 뒤 "
            "바꾸십시오."
        )
    _jobs_refusal(db, kind.slug, "관계 종류", errors, skip_job)


def _edge_kind(edges: dict[str, Any]) -> tuple[str, bool]:
    """저장된 관계 대응의 관계 종류 — `(고정 slug, 행마다 정하나)`. 저장은 받은 그대로라
    `"relation": "bom"` · `{"value": "bom"}` · `{"column": "kind"}` 셋이 다 온다
    (`datasources.services._parse_edges`)."""
    kind = edges.get("relation")
    if isinstance(kind, str):
        return kind.strip(), False
    if isinstance(kind, dict):
        if str(kind.get("column") or "").strip():
            return "", True
        return str(kind.get("value") or "").strip(), False
    return "", False


def _relation_sources(db: Session, rename: Rename, out: Plan) -> None:
    """데이터 소스의 관계 대응(`mapping.relations`)과 끝 객체를 기다리는 선
    (`relations_waiting`) — 관계 slug 와 관계 속성 키를 쥔다."""
    renaming_kind = rename.kind == "relation"
    kind_slug = rename.old if renaming_kind else rename.type_slug
    changed = 0
    per_row = 0
    for source in db.scalars(select(DataSource)):
        mapping = copy.deepcopy(source.mapping or {})
        edges = mapping.get("relations")
        if isinstance(edges, dict) and edges:
            fixed, by_row = _edge_kind(edges)
            props = edges.get("properties")
            if by_row:
                # 행마다 종류가 다르다 — 원천의 값은 못 바꾼다. 관계 속성은 키가 같아도 다른
                # 종류의 것일 수 있어 그대로 두고 알린다.
                if renaming_kind or (isinstance(props, dict) and rename.old in props):
                    per_row += 1
            elif fixed == kind_slug:
                if renaming_kind:
                    kind = edges.get("relation")
                    edges["relation"] = (
                        {**kind, "value": rename.new} if isinstance(kind, dict) else rename.new
                    )
                elif isinstance(props, dict) and rename.old in props:
                    edges["properties"] = {
                        (rename.new if key == rename.old else key): column
                        for key, column in props.items()
                    }
        waiting = copy.deepcopy(source.relations_waiting or [])
        for row in waiting:
            if not isinstance(row, dict) or row.get("relation") != kind_slug:
                continue
            if renaming_kind:
                row["relation"] = rename.new
            elif rename.old in row:
                row[rename.new] = row.pop(rename.old)
        if mapping != (source.mapping or {}) or waiting != (source.relations_waiting or []):
            changed += 1
            out.edits.append(_setter(source, "mapping", mapping))
            out.edits.append(_setter(source, "relations_waiting", waiting))
    out.place("데이터 소스의 관계 대응 · 기다리는 관계", changed)
    if per_row:
        if renaming_kind:
            out.warnings.append(
                f"행마다 관계 종류를 정하는 데이터 소스(relation 의 column)가 {per_row}개 "
                f"있습니다 — 원천이 보내는 값에 slug 「{rename.old}」 가 있으면 원천에서도 "
                "바꾸십시오(안 바꾸면 그 줄이 「없는 관계 종류」 오류로 남습니다)."
            )
        else:
            out.warnings.append(
                f"행마다 관계 종류를 정하면서 관계 속성 「{rename.old}」 를 대응한 데이터 "
                f"소스가 {per_row}개 있습니다 — 다른 종류의 같은 키일 수 있어 바꾸지 "
                "않았습니다. 그 소스의 관계 대응에서 직접 수정하십시오."
            )


def plan_relation(
    db: Session,
    kind: RelationType,
    to: str,
    *,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> Plan:
    """관계 종류 slug `kind.slug` → `to` — 아무것도 안 바꾸고 센다. `to` 는 검사를 마친
    slug 다. `objects` 자리에 **옮길 선의 수**를 둔다(작업으로 보낼 문턱)."""
    old = kind.slug
    out = Plan("relation", old, None, to, kind.label)
    rename = Rename("relation", old, old, to)
    _relation_refusals(db, kind, out.errors, skip_job)
    if db.scalar(select(RelationType.id).where(RelationType.slug == to)):
        out.errors.append(f"이미 「{to}」 인 관계 종류가 있습니다.")
    leftover = _count(db, ObjectRelation, ObjectRelation.relation == to) + _count(
        db, ObjectLink, ObjectLink.relation == to
    )
    if leftover:
        out.errors.append(
            f"「{to}」 로 맺힌 관계가 {leftover:,}개 남아 있습니다(예전에 삭제한 관계 종류의 "
            "관계) — 섞이지 않게 다른 slug 를 고르십시오."
        )

    out.place("관계 종류 정의", 1)
    out.edits.append(_setter(kind, "slug", to))
    out.objects = _count(db, ObjectRelation, ObjectRelation.relation == old)
    out.place("관계", out.objects)
    out.place(
        "해제된 관계의 기록",
        _count(db, ObjectRelationTombstone, ObjectRelationTombstone.relation == old),
    )
    out.place("제안된 관계", _count(db, RelationProposal, RelationProposal.relation == old))
    out.place(
        "원 표(계정 · 부서)와 맺은 관계", _count(db, ObjectLink, ObjectLink.relation == old)
    )
    out.place(
        "그래프 계산의 결과",
        _count(db, GraphCalcScore, GraphCalcScore.relation == old)
        + _count(db, GraphCalcSimilar, GraphCalcSimilar.relation == old),
    )
    _addresses(db, rename, out)
    _relation_sources(db, rename, out)

    whole = str(get_settings().graph_calc_whole_relations or "")
    if old in (one.strip() for one in whole.split(",")):
        out.warnings.append(
            f".env 의 GRAPH_CALC_WHOLE_RELATIONS 에 옛 slug 「{old}」 가 있습니다 — 서버 "
            f"설정에서 「{to}」 로 고치십시오(안 고치면 그래프 계산이 그 관계를 건너뜁니다)."
        )
    if relation_public(db, kind):
        out.core = True
        out.core_consumers = consumers
        out.warnings.append(
            f"{kind.label}은(는) 외부에 공개된 관계 종류입니다 — slug 「{old}」 는 수신 "
            "시스템의 코드에 박혀 있습니다. 코어 카탈로그가 옛 이름(previous_slugs)을 함께 "
            "알리지만 그쪽도 함께 바꿔야 합니다. 통보를 확인하고 accept_core 로 적용하십시오."
        )
    out.warnings.append(
        "바깥에 적힌 것은 바꾸지 않습니다 — 정제 키트의 정의 · 관계 대응, 원천 레시피, "
        f"MCP · 스크립트가 「{old}」 로 부르는 곳은 함께 고치십시오. 이 변경 전 스냅샷을 "
        "복원하면 옛 slug 의 빈 관계 종류가 생깁니다(관계는 새 slug 에 남습니다). 지식 "
        "그래프 · SPARQL 사본은 다음 밤에 새 이름으로 다시 섭니다."
    )
    return out


#: 끊어 옮긴 뒤 처음부터 다시 훑는 횟수의 상한 — 보통 둘째 바퀴가 0 이다.
SWEEPS = 3


def _ids_chunks(db: Session, model: Any, *where: Any) -> Iterable[list[uuid.UUID]]:
    """조건에 맞는 id 를 차례로 끊어 준다 — 한 바퀴가 끝나면 **처음부터 다시** 훑는다.

    옮기는 데 몇 분이 걸리는 동안 다른 트랜잭션(데이터 소스 동기화 · 사람)은 아직 옛 정의를
    보고 옛 이름으로 선을 넣는다. 지나간 id 보다 작은 uuid 로 들어온 줄은 한 바퀴로는 빠져,
    커밋 뒤 종류 없는 선이 된다(2026-12-06 검토). 문장마다 새로 보는(READ COMMITTED) 덕에 다시
    훑으면 그사이 커밋된 줄이 보인다 — 남는 틈은 마지막 바퀴와 커밋 사이뿐이다. 부르는 쪽이
    옮긴 줄은 조건에서 빠져야 끝난다."""
    for _ in range(SWEEPS):
        last: uuid.UUID | None = None
        moved = 0
        while True:
            query = select(model.id).where(*where)
            if last is not None:
                query = query.where(model.id > last)
            ids = list(db.scalars(query.order_by(model.id).limit(CHUNK)))
            if not ids:
                break
            moved += len(ids)
            yield ids
            last = ids[-1]
        if not moved:
            return


def relation_side_tables(
    db: Session, old: str, new: str, *, total: int, progress: Progress
) -> None:
    """관계 slug 를 글자로 쥔 표 — **정의를 바꾸고 flush 한 뒤에** 부른다. 선의 트리거
    (`object_relations_kind`)가 새 slug 로 종류를 읽는다(못 찾으면 유효 기간 사본이 꺼진다)."""
    done = 0
    for ids in _ids_chunks(db, ObjectRelation, ObjectRelation.relation == old):
        # 수정 때는 제 값 그대로 — 모델의 `onupdate` 가 바꾸지 않게 적어 준다.
        db.execute(
            update(ObjectRelation)
            .where(ObjectRelation.id.in_(ids))
            .values(relation=new, updated_at=ObjectRelation.updated_at)
            .execution_options(synchronize_session=False)
        )
        done += len(ids)
        if progress is not None:
            progress("관계", min(done, total), total)
    # 그래프 계산 결과는 (실행, …, 관계, …)가 기본키다 — 예전에 지운 같은 이름 종류의 결과가
    # 남아 있으면 옮길 때 부딪힌다. 새 이름은 지금 종류가 아니니(계획이 막는다) 남은 결과는
    # 낡은 것이다.
    for stale in (GraphCalcScore, GraphCalcSimilar):
        db.execute(
            delete(stale)
            .where(stale.relation == new)
            .execution_options(synchronize_session=False)
        )
    for model in (
        ObjectRelationTombstone,
        RelationProposal,
        ObjectLink,
        GraphCalcScore,
        GraphCalcSimilar,
    ):
        values: dict[str, Any] = {"relation": new}
        if hasattr(model, "updated_at"):
            values["updated_at"] = model.updated_at
        db.execute(
            update(model)
            .where(model.relation == old)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
    # 그래프 첫 화면의 셈 — 줄마다 첫 칸이 관계 slug.
    for snapshot in db.scalars(select(GraphEdgeSnapshot)):
        for name in ("relations", "links"):
            rows = getattr(snapshot, name) or []
            if any(isinstance(one, list) and one and one[0] == old for one in rows):
                setattr(
                    snapshot,
                    name,
                    [
                        [new, *one[1:]]
                        if isinstance(one, list) and one and one[0] == old
                        else one
                        for one in rows
                    ],
                )


# --- 인터페이스 slug ------------------------------------------------------------------


def plan_interface(
    db: Session,
    iface: ObjectInterface,
    to: str,
    *,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> Plan:
    """인터페이스 slug `iface.slug` → `to`. 객체는 인터페이스를 쥐지 않아 값은 그대로다."""
    old = iface.slug
    out = Plan("interface", old, None, to, iface.label)
    rename = Rename("interface", old, old, to)
    if iface.managed_by:
        out.errors.append(
            f"{iface.label}은(는) {iface.managed_by} 가 관리하는 인터페이스라 여기서 이름을 "
            "바꾸지 않습니다 — 원천이 다시 보내면 옛 이름으로 되살아납니다."
        )
    _jobs_refusal(db, old, "인터페이스", out.errors, skip_job)
    taken = db.scalar(select(ObjectType.id).where(ObjectType.slug == to)) or db.scalar(
        select(ObjectInterface.id).where(ObjectInterface.slug == to)
    )
    if taken:
        out.errors.append(f"이미 「{to}」 인 타입 · 인터페이스가 있습니다.")

    out.place("인터페이스 정의", 1)
    out.edits.append(_setter(iface, "slug", to))
    implementing = [
        one for one in db.scalars(select(ObjectType)) if old in (one.interface_slugs or [])
    ]
    for one in implementing:
        out.edits.append(
            _setter(one, "interface_slugs", _swap(list(one.interface_slugs), old, to))
        )
    out.place("구현 타입", len(implementing))
    extending = [
        one for one in db.scalars(select(ObjectInterface)) if old in (one.extends_slugs or [])
    ]
    for sub in extending:
        out.edits.append(
            _setter(sub, "extends_slugs", _swap(list(sub.extends_slugs), old, to))
        )
    out.place("이어받는 인터페이스", len(extending))
    refs = list(db.scalars(select(PropertyDef).where(PropertyDef.ref_type_slug == old)))
    for ref in refs:
        out.edits.append(_setter(ref, "ref_type_slug", to))
    out.place("이 인터페이스를 가리키는 참조 속성", len(refs))
    ends = 0
    end_kinds: list[RelationType] = []
    for kind in db.scalars(select(RelationType)):
        src, dst = list(kind.src_type_slugs or []), list(kind.dst_type_slugs or [])
        if old in src or old in dst:
            ends += 1
            end_kinds.append(kind)
            out.edits.append(_setter(kind, "src_type_slugs", _swap(src, old, to)))
            out.edits.append(_setter(kind, "dst_type_slugs", _swap(dst, old, to)))
    out.place("관계 종류의 끝", ends)
    _addresses(db, rename, out)
    hooks = [one for one in db.scalars(select(Webhook)) if old in (one.type_slugs or [])]
    for hook in hooks:
        out.edits.append(
            _setter(hook, "type_slugs", _swap(list(hook.type_slugs or []), old, to))
        )
    out.place("웹훅의 타입 거르기", len(hooks))
    out.place("못 찾은 말(별칭 후보)", _count(db, SearchMiss, SearchMiss.scope == old))

    dangling = _count(db, PropertyDef, PropertyDef.ref_type_slug == to)
    if dangling:
        out.warnings.append(
            f"「{to}」 를 가리키던 옛 참조 칸이 {dangling}개 있습니다(예전에 삭제한 타입 · "
            "인터페이스의 이름) — 바꾸면 그 칸이 이 인터페이스를 가리키게 됩니다."
        )
    # 이어받는 인터페이스를 거쳐 구현한 타입도 — 카탈로그는 관계 끝의 인터페이스를 이어받은
    # 것까지 펴서 연다(`ends.types_of`). 직접 적은 타입만 보면 놓친다(2026-12-06 검토).
    public = sorted(one.label for one in implementing_types(db, iface) if one.core)
    public_kinds = sorted(kind.label for kind in end_kinds if relation_public(db, kind))
    if public:
        out.warnings.append(
            f"공개 타입({', '.join(public)})이 이 인터페이스를 구현합니다 — 코어 카탈로그의 "
            f"그 타입 정의에 실린 「{old}」 가 바뀝니다. 통보를 확인하고 accept_core 로 "
            "적용하십시오."
        )
    if public_kinds:
        out.warnings.append(
            f"공개 관계 종류({', '.join(public_kinds)})의 끝에 이 인터페이스가 있습니다 — "
            f"코어 카탈로그의 그 관계 끝에 실린 「{old}」 가 바뀝니다. 통보를 확인하고 "
            "accept_core 로 적용하십시오."
        )
    if public or public_kinds:
        out.core = True
        out.core_consumers = consumers
    out.warnings.append(
        f"바깥에 적힌 것은 바꾸지 않습니다 — 화면 주소(/o/{old}), 정제 키트의 정의, 원천 "
        "레시피, MCP · 스크립트. 이 변경 전 스냅샷을 복원하면 옛 slug 의 빈 인터페이스가 "
        "생깁니다."
    )
    return out


def interface_side_tables(db: Session, old: str, new: str) -> None:
    # 같은 말이 새 이름 아래 이미 있으면(삭제한 것의 남은 줄) 옛 줄은 지운다 — 유일 제약.
    db.execute(
        text(
            "DELETE FROM search_misses o WHERE o.scope = :old AND EXISTS (SELECT 1 FROM "
            "search_misses n WHERE n.scope = :new AND n.norm = o.norm)"
        ),
        {"old": old, "new": new},
    )
    db.execute(update(SearchMiss).where(SearchMiss.scope == old).values(scope=new))


# --- 공통 속성 키 ---------------------------------------------------------------------


def implementing_types(db: Session, iface: ObjectInterface) -> list[ObjectType]:
    """이 인터페이스를 (이어받는 인터페이스를 거쳐서라도) 구현한 타입 — slug 차례."""
    slugs = interfaces.implementers(interfaces.load(db), iface.slug)
    if not slugs:
        return []
    return list(
        db.scalars(
            select(ObjectType).where(ObjectType.slug.in_(slugs)).order_by(ObjectType.slug)
        )
    )


def plan_interface_property(
    db: Session,
    iface: ObjectInterface,
    prop: PropertyDef,
    to: str,
    *,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> tuple[Plan, list[tuple[ObjectType, PropertyDef]]]:
    """공통 속성 키 `prop.key` → `to` — 인터페이스와 구현 타입 전부. 둘째는 값을 옮길
    (구현 타입, 그 타입의 칸) — 계약을 아직 못 맞춘 구현 타입(그 칸이 없다)은 빠진다."""
    old = prop.key
    catalog = interfaces.load(db)
    owners = implementing_types(db, iface)
    below = interfaces.sub_interfaces(catalog, iface.slug)
    out = Plan("interface_property", iface.slug, old, to, f"{iface.label} · {prop.label}")
    rename = Rename(
        "interface_property",
        iface.slug,
        old,
        to,
        owners=frozenset({iface.slug, *below, *(one.slug for one in owners)}),
    )
    if iface.managed_by:
        out.errors.append(
            f"{iface.label}은(는) {iface.managed_by} 가 관리하는 인터페이스라 여기서 이름을 "
            "바꾸지 않습니다 — 원천이 다시 보내면 옛 이름으로 되살아납니다."
        )
    _jobs_refusal(db, iface.slug, "인터페이스", out.errors, skip_job)
    # 위아래로 이어진 인터페이스가 새 키를 이미 정했으면 계약이 둘로 갈린다.
    related = set(interfaces.closure([iface.slug], catalog.extends_of())) | set(below)
    for slug in sorted(related):
        found = catalog.interfaces.get(slug)
        if found is not None and to in found.props:
            out.errors.append(
                f"인터페이스 {found.label}에 이미 키 「{to}」 인 공통 속성이 있습니다."
            )
    out.place("공통 속성 정의", 1)
    out.edits.append(_setter(prop, "key", to))

    extends_of = catalog.extends_of()
    pairs: list[tuple[ObjectType, PropertyDef]] = []
    for owner in owners:
        own = db.scalar(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "type",
                PropertyDef.owner_id == owner.id,
                PropertyDef.key == old,
            )
        )
        if own is None:
            continue
        declared = catalog.types[owner.slug].interfaces if owner.slug in catalog.types else []
        # 같은 키를 다른 인터페이스도 정하면 그 계약은 옛 키를 여전히 바란다.
        others = sorted(
            catalog.interfaces[slug].label
            for slug in interfaces.closure(declared, extends_of)
            if slug != iface.slug and old in catalog.interfaces[slug].props
        )
        if others:
            out.errors.append(
                f"{owner.label}은(는) 다른 인터페이스({', '.join(others)})의 같은 키 "
                f"「{old}」 공통 속성도 따릅니다 — 하나만 바꾸면 그쪽 계약이 깨집니다."
            )
        type_property_parts(db, owner, own, to, rename, out, skip_job=skip_job, shared=True)
        pairs.append((owner, own))
    out.place("구현 타입", len(pairs))

    _addresses(db, rename, out)
    alerts_warning(db, old, out)
    for owner, _ in pairs:
        env_warning(owner, old, to, out)
    public = sorted(owner.label for owner, _ in pairs if owner.core)
    if public:
        out.core = True
        out.core_consumers = consumers
        out.warnings.append(
            f"공개 타입({', '.join(public)})의 칸 「{old}」 이 바뀝니다 — 코어 카탈로그가 옛 "
            "키(previous_keys)를 함께 알리지만 수신 시스템의 코드도 함께 바꿔야 합니다. "
            "통보를 확인하고 accept_core 로 적용하십시오."
        )
    out.warnings.append(
        "바깥에 적힌 것은 바꾸지 않습니다 — 정제 키트의 정의 · 칸 대응, 원천 레시피, MCP · "
        f"스크립트가 「{old}」 로 부르는 곳은 함께 고치십시오. 이 변경 전 스냅샷을 복원하면 "
        "옛 키가 빈 속성으로 되살아납니다."
    )
    return out, pairs


# --- 관계 칸 키 -----------------------------------------------------------------------


def plan_relation_property(
    db: Session,
    kind: RelationType,
    prop: PropertyDef,
    to: str,
    *,
    consumers: list[str],
    skip_job: uuid.UUID | None = None,
) -> Plan:
    """관계 칸 키 `prop.key` → `to` — 그 종류의 선 전부의 `properties`. `objects` 자리에 옮길
    선의 수."""
    old = prop.key
    out = Plan("relation_property", kind.slug, old, to, f"{kind.label} · {prop.label}")
    rename = Rename("relation_property", kind.slug, old, to)
    _relation_refusals(db, kind, out.errors, skip_job)
    mine = list(
        db.scalars(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "relation", PropertyDef.owner_id == kind.id
            )
        )
    )
    if any(one.key == to for one in mine):
        out.errors.append(f"{kind.label}에 이미 키 「{to}」 인 관계 속성이 있습니다.")
    if to in EDGE_ROW_FIELDS:
        out.errors.append(
            f"키 「{to}」 는 관계 한 줄의 끝점 · 근거 · 기간 칸과 같은 이름이라 관계 속성 "
            "키로 쓰지 않습니다 — 일괄 입력 · 데이터 소스의 줄에서 섞입니다."
        )
    orphan = _count(
        db,
        ObjectRelation,
        ObjectRelation.relation == kind.slug,
        ObjectRelation.properties.has_key(to),
    ) + _count(
        db, ObjectLink, ObjectLink.relation == kind.slug, ObjectLink.properties.has_key(to)
    )
    if orphan:
        out.errors.append(
            f"키 「{to}」 에 값이 남은 관계가 {orphan:,}개 있습니다(예전에 삭제한 관계 속성의 "
            "저장값) — 섞이지 않게 다른 키를 고르십시오."
        )
    out.place("관계 속성 정의", 1)
    out.edits.append(_setter(prop, "key", to))
    out.objects = _count(
        db,
        ObjectRelation,
        ObjectRelation.relation == kind.slug,
        ObjectRelation.properties.has_key(old),
    )
    out.place("관계의 값", out.objects)
    out.place(
        "원 표(계정 · 부서)와 맺은 관계의 값",
        _count(
            db,
            ObjectLink,
            ObjectLink.relation == kind.slug,
            ObjectLink.properties.has_key(old),
        ),
    )
    out.place(
        "제안된 관계의 값",
        _count(
            db,
            RelationProposal,
            RelationProposal.relation == kind.slug,
            RelationProposal.properties.has_key(old),
        ),
    )
    if kind.quantity_key == old:
        out.edits.append(_setter(kind, "quantity_key", to))
        out.place("관계 종류 설정(수량 칸)", 1)
    _addresses(db, rename, out)
    _relation_sources(db, rename, out)
    if relation_public(db, kind):
        out.core = True
        out.core_consumers = consumers
        out.warnings.append(
            f"{kind.label}은(는) 외부에 공개된 관계 종류입니다 — 관계 속성 「{old}」 은 수신 "
            "시스템의 코드에 박혀 있습니다. 통보를 확인하고 accept_core 로 적용하십시오."
        )
    out.warnings.append(
        "바깥에 적힌 것은 바꾸지 않습니다 — 정제 키트 · 원천 레시피 · MCP · 스크립트가 "
        f"「{old}」 로 부르는 곳은 함께 고치십시오. 이 변경 전 스냅샷을 복원하면 옛 키가 빈 "
        "관계 속성으로 되살아납니다."
    )
    return out


def _move_sql(table: str, scope: str) -> Any:
    return text(
        f"UPDATE {table} SET properties = (properties - CAST(:old AS text)) || "
        "jsonb_build_object(CAST(:new AS text), properties -> CAST(:old AS text)) "
        f"WHERE {scope} AND properties ? CAST(:old AS text)"
    )


_EDGE_MOVE = _move_sql("object_relations", "id = ANY(:ids)")
_LINK_MOVE = _move_sql("object_links", "relation = :relation")
_PROPOSAL_MOVE = _move_sql("relation_proposals", "relation = :relation")


def move_edge_values(
    db: Session, relation: str, old: str, new: str, *, total: int, progress: Progress
) -> None:
    """선의 칸 키만 옮긴다 — 끊어서(id 차례), `updated_at` 은 그대로(값이 바뀐 것이 아니다)."""
    done = 0
    for ids in _ids_chunks(
        db,
        ObjectRelation,
        ObjectRelation.relation == relation,
        ObjectRelation.properties.has_key(old),
    ):
        db.execute(_EDGE_MOVE, {"old": old, "new": new, "ids": ids})
        done += len(ids)
        if progress is not None:
            progress("관계의 값", min(done, total), total)
    db.execute(_LINK_MOVE, {"old": old, "new": new, "relation": relation})
    db.execute(_PROPOSAL_MOVE, {"old": old, "new": new, "relation": relation})
