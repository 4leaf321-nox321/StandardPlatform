"""장표 — 틀을 세워 보고, 장표를 그린다(ADR 0037).

**영역의 기록은 목록과 같은 길로 센다** — `objects/conditions.py` 의 거르기, `paths.Resolver`
의
걸음, 가시성(`visible_owner_clause`), 읽기 시간 상한(`querycap`). 따로 적으면 「장표에는 있는데
목록에는 없는」 기록이 생기고, 어느 쪽이 맞는지 아무도 모른다. 영역마다 「목록에서 보기」 가
같은
조건의 목록을 여는 것도 그래서다.

**고장 나도 장표는 선다.** 칸이 지워졌거나 조건이 이제 안 맞으면 그 영역만 까닭을 말하고
나머지는
그린다 — 틀을 고친 날 장표가 통째로 안 열리면 무엇이 틀렸는지 볼 자리조차 없다.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from sqlalchemy import Text, cast, delete, func, literal, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects import access, conditions, edges, paths, relations, system
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.objects.scope import as_scope
from app.modules.ontology import managed
from app.modules.ontology.models import DETACHED_KINDS, ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import InvalidValue
from app.modules.slides.models import Slide, SlideRef
from app.modules.slides.schemas import (
    AreaChartOut,
    AreaIn,
    AreaLinkOut,
    AreaOut,
    FieldOut,
    LinkItemOut,
    LinkOut,
    RecordOut,
    TemplateIn,
    TieOut,
)
from app.shared import querycap, viewlimits
from app.shared.errors import AppError, NotFound, code
from app.shared.permissions import visible_owner_clause

log = logging.getLogger(__name__)

#: 고정 칸 — 속성이 아니라 객체 자체의 것. 목록의 조건 고르개와 같은 이름이다.
FIXED = {"label": "이름", "key": "식별자"}

#: 영역의 차례 — 기본은 새것부터.
_ORDERS = {
    "newest": (ObjectInstance.created_at.desc(), ObjectInstance.id),
    "oldest": (ObjectInstance.created_at.asc(), ObjectInstance.id),
    "label": (ObjectInstance.label.asc(), ObjectInstance.id),
}


def type_by_slug(db: Session, slug: str, *, what: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None:
        raise NotFound(code("SLIDES", 1), f"{what} 타입을 찾을 수 없습니다: {slug}")
    if found.kind_class == "system":
        raise InvalidValue(
            code("SLIDES", 2),
            f"{found.label}은(는) 원 표를 비추는 타입이라 장표에 사용할 수 없습니다.",
        )
    return found


# --- 틀 세워 보기 -------------------------------------------------------------


def validate(db: Session, payload: TemplateIn) -> ObjectType:
    """틀을 **저장하기 전에 세워 본다** — 격자 · 짝 · 타입 · 칸 · 조건. 틀린 것은 어느 영역의
    무엇인지 말하며 거절한다. 주제 타입을 돌려준다."""
    subject_type = type_by_slug(db, payload.subject_type_slug, what="주제")
    areas = {one.key: one for one in payload.areas}
    if len(areas) != len(payload.areas):
        raise InvalidValue(code("SLIDES", 3), "영역의 키가 겹칩니다 — 영역마다 달라야 합니다.")
    _check_grid(payload)
    for area in payload.areas:
        _check_area(db, area, areas, subject_type)
    return subject_type


def _check_metric(db: Session, area: AreaIn, subject_type: ObjectType) -> None:
    """지표 그림 영역(ADR 0119) — 지표가 있고 지금 지어지며, 기준 이름이 그 지표에 있고, 주제로
    거를 기준은 **주제 타입을 가리키는 참조 기준**이어야 한다(그 기준의 값이 객체 id 다)."""
    from app.modules.metrics import compute
    from app.modules.metrics.models import MetricDef

    if not area.metric_slug:
        raise InvalidValue(
            code("SLIDES", 41), f"지표 그림 영역 「{area.title}」 에 지표가 없습니다."
        )
    if area.pair_of is not None:
        raise InvalidValue(
            code("SLIDES", 46),
            f"지표 그림 영역 「{area.title}」 은 짝을 둘 수 없습니다 — 짝은 기록 영역끼리"
            "입니다.",
        )
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == area.metric_slug))
    if metric is None:
        raise NotFound(code("SLIDES", 42), f"지표를 찾을 수 없습니다: {area.metric_slug}")
    try:
        built = compute.built_of(db, metric)
    except AppError as caught:
        raise InvalidValue(
            code("SLIDES", 43),
            f"지표 「{metric.label}」 의 정의가 지금 안 지어집니다 — {caught.message}",
        ) from caught
    dims = {one.name: one for one in built.dims}
    asked = [area.metric_subject, area.metric_split, *area.metric_filters]
    missing = sorted({name for name in asked if name and name not in dims})
    if missing:
        raise InvalidValue(
            code("SLIDES", 44),
            f"영역 「{area.title}」: 지표 「{metric.label}」 에 없는 기준입니다: "
            f"{', '.join(missing)} — 있는 기준: {', '.join(sorted(dims)) or '없음'}",
        )
    if area.metric_subject and dims[area.metric_subject].signature != (
        "ref",
        subject_type.slug,
    ):
        raise InvalidValue(
            code("SLIDES", 45),
            f"영역 「{area.title}」: 기준 「{area.metric_subject}」 은 주제 타입"
            f"({subject_type.label})을 가리키지 않아 주제로 거를 수 없습니다 — 그 타입을 "
            "가리키는 참조 기준을 고르거나 비웁니다.",
        )


def _check_grid(payload: TemplateIn) -> None:
    taken: dict[tuple[int, int], str] = {}
    for area in payload.areas:
        if area.row + area.row_span > payload.rows or area.col + area.col_span > payload.cols:
            raise InvalidValue(
                code("SLIDES", 4),
                f"영역 「{area.title}」 이 격자({payload.rows}행 {payload.cols}열) "
                "밖으로 나갑니다.",
            )
        for r in range(area.row, area.row + area.row_span):
            for c in range(area.col, area.col + area.col_span):
                if (r, c) in taken:
                    raise InvalidValue(
                        code("SLIDES", 5),
                        f"영역 「{area.title}」 과 「{taken[(r, c)]}」 이 "
                        f"{r + 1}행 {c + 1}열에서 겹칩니다.",
                    )
                taken[(r, c)] = area.title


def _check_area(
    db: Session, area: AreaIn, areas: dict[str, AreaIn], subject_type: ObjectType
) -> None:
    if area.kind == "text":
        return
    if area.kind == "metric":
        _check_metric(db, area, subject_type)
        return
    if area.pair_of is not None:
        primary = _check_pair(area, areas)
        defs = _defs_of(db, type_by_slug(db, primary.type_slug or "", what="기록"))
        _check_fields(area, defs)
        return
    if not area.type_slug:
        raise InvalidValue(
            code("SLIDES", 6), f"기록 영역 「{area.title}」 에 기록 타입이 없습니다."
        )
    record_type = type_by_slug(db, area.type_slug, what="기록")
    defs = _defs_of(db, record_type)
    _check_fields(area, defs)
    by_key = {one.key: one for one in defs}
    for key in area.ref_line:
        found = by_key.get(key)
        if found is None or found.data_type != "object_ref":
            raise InvalidValue(
                code("SLIDES", 7),
                f"영역 「{area.title}」 의 연결 항목 줄에 참조 칸이 아닌 것이 있습니다: {key}",
            )
    if area.fill == "follow":
        _check_follow(db, area, areas, record_type)
        return
    # 조건 영역의 조건 · 선택 영역의 후보 범위 — 주소 · 칸 · 연산을 **실제로 세워 본다**. 아무
    # 주제나 넣어 문장을 짓는다(돌리지 않는다).
    try:
        _statement(db, None, record_type, area, uuid.uuid4())
    except AppError as error:
        raise InvalidValue(
            code("SLIDES", 8), f"영역 「{area.title}」 의 조건: {error.message}"
        ) from error


def _check_follow(
    db: Session, area: AreaIn, areas: dict[str, AreaIn], record_type: ObjectType
) -> None:
    """따라오는 영역 — 따라갈 영역은 기록 영역이고(짝이면 그 짝), 따라가다 제게 돌아오지
    않는다."""
    source = source_of(area, areas)
    if source is None:
        raise InvalidValue(
            code("SLIDES", 13),
            f"영역 「{area.title}」 이 따라갈 기록 영역이 없습니다: {area.follow_area}",
        )
    seen = {area.key}
    walker: AreaIn | None = source
    while walker is not None:
        if walker.key in seen:
            raise InvalidValue(
                code("SLIDES", 14),
                f"영역 「{area.title}」 의 따라가기가 「{walker.title}」 에서 "
                "제자리로 돌아옵니다.",
            )
        seen.add(walker.key)
        walker = source_of(walker, areas) if walker.fill == "follow" else None
    if not area.follow_field:
        raise InvalidValue(
            code("SLIDES", 15),
            f"영역 「{area.title}」 — 따라갈 영역의 기록을 가리키는 칸을 정하세요.",
        )
    try:
        _follow_statement(db, None, record_type, area, [uuid.uuid4()])
    except AppError as error:
        raise InvalidValue(
            code("SLIDES", 8), f"영역 「{area.title}」 의 조건: {error.message}"
        ) from error


def source_of(area: AreaIn, areas: dict[str, AreaIn]) -> AreaIn | None:
    """따라갈 영역 — 짝 영역을 골랐으면 그 짝(기록은 짝의 것이다). 기록 영역이 아니면 없다."""
    found = areas.get(area.follow_area or "")
    if found is not None and found.pair_of:
        found = areas.get(found.pair_of)
    if found is None or found.kind != "records" or found.key == area.key:
        return None
    return found


def _check_pair(area: AreaIn, areas: dict[str, AreaIn]) -> AreaIn:
    """짝 영역 — 짝은 기록 영역이고, 짝끼리 **같은 행 · 같은 높이로 맞붙어** 있어야 줄이
    맞는다."""
    primary = areas.get(area.pair_of or "")
    if primary is None or primary.key == area.key:
        raise InvalidValue(
            code("SLIDES", 9), f"영역 「{area.title}」 의 짝이 없습니다: {area.pair_of}"
        )
    if primary.kind != "records" or primary.pair_of is not None:
        raise InvalidValue(
            code("SLIDES", 9),
            f"영역 「{area.title}」 의 짝 「{primary.title}」 은 짝이 없는 기록 영역이어야 "
            "합니다.",
        )
    group = sorted(
        (
            one
            for one in areas.values()
            if one.key == primary.key or one.pair_of == primary.key
        ),
        key=lambda one: one.col,
    )
    for left, right in pairwise(group):
        if (
            right.row != left.row
            or right.row_span != left.row_span
            or right.col != left.col + left.col_span
        ):
            raise InvalidValue(
                code("SLIDES", 10),
                f"짝 영역 「{left.title}」 · 「{right.title}」 은 같은 행 · 같은 높이로 "
                "맞붙어 있어야 줄이 맞습니다.",
            )
    return primary


def _check_fields(area: AreaIn, defs: list[PropertyDef]) -> None:
    by_key = {one.key: one for one in defs}
    for key in area.fields:
        if key in FIXED:
            continue
        found = by_key.get(key)
        if found is None:
            raise InvalidValue(
                code("SLIDES", 11), f"영역 「{area.title}」 에 없는 칸이 있습니다: {key}"
            )
        if found.data_type in DETACHED_KINDS:
            what = "파일" if found.data_type == "file" else "문서"
            raise InvalidValue(
                code("SLIDES", 12),
                f"영역 「{area.title}」 — {what} 칸({found.label})은 아직 장표에 "
                "표시하지 못합니다.",
            )


def _defs_of(db: Session, object_type: ObjectType) -> list[PropertyDef]:
    return as_scope(db, object_type).defs


# --- 그리기 -------------------------------------------------------------------


@dataclass
class _Rows:
    rows: list[ObjectInstance] = field(default_factory=list)
    total: int = 0
    problem: str | None = None
    list_params: dict[str, str] = field(default_factory=dict)


def render(
    db: Session,
    user: User,
    areas: Iterable[dict[str, Any]],
    subject: ObjectInstance | None,
    content: dict[str, Any],
) -> list[AreaOut]:
    """영역마다 그린다. 짝 영역은 짝의 기록을 같은 차례로 — 칸만 다르다. 따라오는 영역은 따라갈
    영역을 먼저 센 뒤에 센다."""
    querycap.cap(db)
    editor = access.Editor(db, user)
    parsed = [AreaIn.model_validate(one) for one in areas]
    by_key = {one.key: one for one in parsed}
    found: dict[str, _Rows] = {}
    pending = [one for one in parsed if one.kind == "records" and one.pair_of is None]
    while pending:
        ready = [
            one
            for one in pending
            if one.fill != "follow"
            or (source := source_of(one, by_key)) is None
            or source.key in found
        ]
        if not ready:
            # 저장할 때 막았지만, 틀을 직접 고친 자리에서 돌 수 있다 — 그 영역만 말한다.
            for one in pending:
                found[one.key] = _Rows(problem="따라가기가 제자리로 돌아옵니다.")
            break
        for one in ready:
            if one.fill == "follow":
                found[one.key] = _follow_rows(db, user, one, by_key, found)
            else:
                found[one.key] = _rows_of(db, user, one, subject, content)
            pending.remove(one)
    out: list[AreaOut] = []
    for area in parsed:
        if area.kind == "metric":
            out.append(_metric_area(db, user, area, subject))
            continue
        if area.kind == "text":
            filled = content.get(area.key) or {}
            text_area = _shell(area, None, [], text=str(filled.get("text") or ""))
            text_area.made = _made(db, filled.get("made"))
            text_area.ai_draft = bool(filled.get("ai"))
            out.append(text_area)
            continue
        primary = by_key.get(area.pair_of or "") if area.pair_of else area
        rows = found.get(primary.key if primary else "", _Rows(problem="짝 영역이 없습니다."))
        type_slug = primary.type_slug if primary else None
        drawn = _records(db, user, editor, area, type_slug, rows)
        if area.fill == "follow" and area.pair_of is None:
            source = source_of(area, by_key)
            drawn.follow_title = source.title if source else None
            if not rows.problem:
                drawn.link, ties = _link_of(db, editor, area, by_key, found)
                for record in drawn.records:
                    record.ties = ties.get(record.id, [])
        out.append(drawn)
    return out


def _metric_area(
    db: Session, user: User, area: AreaIn, subject: ObjectInstance | None
) -> AreaOut:
    """지표 그림 영역 — 물음만 싣는다(값은 화면이 보는 사람의 범위로 읽는다). 주제로 거르면 그
    기준의 값으로 주제 객체의 id 를 건다."""
    from app.modules.metrics import access as metric_access
    from app.modules.metrics import links as metric_links
    from app.modules.metrics.models import MetricDef

    shell = _shell(area, None, [])
    metric = (
        db.scalar(select(MetricDef).where(MetricDef.slug == area.metric_slug))
        if area.metric_slug
        else None
    )
    if metric is None or not metric_access.open_to(user, [metric]):
        shell.problem = f"지표를 찾을 수 없거나 볼 수 없습니다: {area.metric_slug or '(없음)'}"
        return shell
    filters: dict[str, str | None] = {
        name: (value if value != "" else None) for name, value in area.metric_filters.items()
    }
    if area.metric_subject:
        if subject is None:
            shell.problem = "주제가 없어 주제로 거를 수 없습니다."
            return shell
        filters[area.metric_subject] = str(subject.id)
    values = [("split", area.metric_split)] if area.metric_split else []
    values += [(f"d.{name}", value or "") for name, value in filters.items()]
    link, _ = metric_links.screen_link(metric.slug, "series", values)
    shell.chart = AreaChartOut(
        metric_slug=metric.slug,
        metric_label=metric.label,
        split=area.metric_split,
        filters=filters,
        periods=area.metric_periods,
        link=link,
    )
    return shell


def chart_series(db: Session, user: User, areas: Iterable[AreaOut]) -> dict[str, Any]:
    """pptx 의 지표 그림 — 영역마다 그 물음으로 **내보내는 사람의 범위로** 센 추이
    (`SeriesOut`), 못 세면 그 까닭(글). 화면과 같은 읽기(`query.series`)다."""
    from app.modules.metrics import compute, query
    from app.modules.metrics import services as metric_services

    out: dict[str, Any] = {}
    for area in areas:
        if area.chart is None:
            continue
        try:
            metric = metric_services.get(db, area.chart.metric_slug, user)
            built = compute.built_of(db, metric, viewer=user)
            out[area.key] = query.series(
                db,
                user,
                metric,
                built,
                query.Ask(filters=dict(area.chart.filters)),
                split=area.chart.split,
            )
        except AppError as caught:
            out[area.key] = caught.message
        except Exception:
            # 뜻밖의 오류(F1 — 예: 날짜 계산이 달력 밖으로)도 그 영역의 글로 — 영역 하나 때문에
            # 내보내기 전체가 500 이 되지 않게. 부르는 쪽(`slide_pptx`)이 앞에서 커밋해 되돌릴
            # 쓰기가 없고, 되돌려야 다음 영역의 질의가 선다.
            db.rollback()
            log.exception("장표 지표 그림을 세지 못했습니다: %s", area.key)
            out[area.key] = (
                "값을 세다 서버 오류가 났습니다(서버 로그) — 관리자에게 알려 주세요."
            )
    return out


@dataclass(frozen=True)
class _LinkKind:
    kind: str
    relation: RelationType | None = None
    direction: str | None = None
    prop: str | None = None
    multi: bool = False


def _link_kind(
    db: Session, address: str, follower: ObjectType, source: ObjectType
) -> _LinkKind | None:
    """따라가는 주소가 **한 걸음**이면 장표에서 이을 수 있다 — 자기 참조 칸(`change`), 관계
    (`in.<관계>` · `out.<관계>`), 나를 가리키는 칸(`in.<타입>:<칸>`). 걸음이 둘 이상이면 어느
    것을 고쳐 이을지 하나로 정해지지 않는다."""
    tokens = address.split(".")
    if len(tokens) == 1:
        own = {one.key: one for one in _defs_of(db, follower)}.get(address)
        if (
            own is not None
            and own.data_type == "object_ref"
            and own.ref_type_slug == source.slug
        ):
            return _LinkKind("ref", prop=own.key, multi=own.multi)
        return None
    if len(tokens) != 2 or tokens[0] not in ("in", "out"):
        return None
    head, name = tokens
    if ":" in name:
        type_slug, key = name.split(":", 1)
        theirs = {one.key: one for one in _defs_of(db, source)}.get(key)
        if head == "in" and type_slug == source.slug and theirs is not None:
            return _LinkKind("backref", prop=key, multi=theirs.multi)
        return None
    relation = db.scalar(select(RelationType).where(RelationType.slug == name))
    if relation is None:
        return None
    if not relation.directed:
        # 방향이 없는 관계는 양 끝 모두 `out.<관계>` 로 적힌다(`paths.Resolver`). 새로 맺을
        # 때는 출발점으로 둘 수 있는 쪽에서 — 객체 API 와 같은 판정(인터페이스 끝 포함)으로.
        try:
            relations.require_end_types_allowed(db, relation, follower.slug, source.slug)
            head = "out"
        except AppError:
            head = "in"
    return _LinkKind("relation", relation=relation, direction=head)


def _link_of(
    db: Session,
    editor: access.Editor,
    area: AreaIn,
    by_key: dict[str, AreaIn],
    found: dict[str, _Rows],
) -> tuple[AreaLinkOut | None, dict[uuid.UUID, list[TieOut]]]:
    """따라오는 영역을 장표에서 잇는 법과, 기록마다 「연결 해제」 가 끊을 것."""
    source = source_of(area, by_key)
    if source is None or source.key not in found:
        return None, {}
    try:
        follower_type = type_by_slug(db, area.type_slug or "", what="기록")
        source_type = type_by_slug(db, source.type_slug or "", what="기록")
    except AppError:
        return None, {}
    kind = _link_kind(db, area.follow_field or "", follower_type, source_type)
    if kind is None:
        return None, {}
    sources = found[source.key].rows
    rows = found[area.key].rows
    source_ids = {one.id for one in sources}
    ties: dict[uuid.UUID, list[TieOut]] = {}
    relation = kind.relation
    if relation is not None and rows and sources:
        # 방향이 없는 관계는 어느 쪽에서 맺었든 이어진 것이다 — 양쪽 차례를 다 본다.
        ends = [
            (ObjectRelation.dst_object_id, ObjectRelation.src_object_id),
            (ObjectRelation.src_object_id, ObjectRelation.dst_object_id),
        ]
        if relation.directed:
            ends = ends[:1] if kind.direction == "in" else ends[1:]
        for mine, theirs in ends:
            for relation_id, record_id, source_id in db.execute(
                select(ObjectRelation.id, mine, theirs).where(
                    ObjectRelation.relation == relation.slug,
                    mine.in_([one.id for one in rows]),
                    theirs.in_(source_ids),
                    # 오늘 유효한 선만(ADR 0039) — 장표는 지금의 모습이다.
                    edges.alive(ObjectRelation, edges.today()),
                )
            ):
                ties.setdefault(record_id, []).append(
                    TieOut(id=str(relation_id), source_id=str(source_id))
                )
    elif kind.kind == "ref":
        for row in rows:
            ties[row.id] = [
                TieOut(id=str(one), source_id=str(one))
                for one in _uuids(_values((row.properties or {}).get(kind.prop or "")))
                if one in source_ids
            ]
    elif kind.kind == "backref":
        for src in sources:
            for one in _uuids(_values((src.properties or {}).get(kind.prop or ""))):
                ties.setdefault(one, []).append(TieOut(id=str(src.id), source_id=str(src.id)))
    # 따라갈 기록 쪽을 고치는 연결이면 그 기록들을 고칠 수 있어야 한다 — 관계는 출발점을
    # 고칠 수 있는 사람이 맺는다(`objects.add_relation`). 허브가 관리하는 관계 종류 · 타입은
    # 이 설치에서 잇지도 고치지도 않는다(`managed`) — 단추를 세우면 누르고서야 409 를 본다
    # (2026-10-24 점검).
    source_side = kind.kind == "backref" or (
        kind.kind == "relation" and kind.direction == "in"
    )
    if relation is not None:
        locked = bool(managed.owner_of(relation))
    else:
        locked = bool(
            managed.owner_of(source_type if kind.kind == "backref" else follower_type)
        )
    can_link = (
        bool(sources)
        and not locked
        and (all(editor(source_type, one) for one in sources) if source_side else True)
    )
    return (
        AreaLinkOut(
            kind=kind.kind,  # type: ignore[arg-type]
            relation=relation.slug if relation is not None else None,
            direction=kind.direction,  # type: ignore[arg-type]
            property=kind.prop,
            multi=kind.multi,
            source_type_slug=source_type.slug,
            sources=[
                LinkItemOut(id=str(one.id), label=one.label, type_slug=source_type.slug)
                for one in sources
            ],
            can_link=can_link,
        ),
        ties,
    )


def _values(raw: Any) -> list[Any]:
    if raw is None or raw == "":
        return []
    return raw if isinstance(raw, list) else [raw]


def _made(db: Session, raw: Any) -> LinkItemOut | None:
    """글 영역의 글로 만든 기록 — 지워졌으면 그렇다고 적는다."""
    made = _uuid(raw) if raw else None
    if made is None:
        return None
    row = db.get(ObjectInstance, made)
    if row is None:
        return None
    object_type = db.get(ObjectType, row.type_id)
    label = row.label if row.deleted_at is None else f"{row.label} (삭제됨)"
    return LinkItemOut(
        id=str(row.id), label=label, type_slug=object_type.slug if object_type else None
    )


def remember(db: Session, slide: Slide, areas: list[AreaOut]) -> None:
    """이 장표에 **지금** 실린 기록을 적어 둔다 — 기록 상세의 「이 기록이 쓰인 장표」. 장표는
    살아 있는 값이라 영역마다 기록을 다시 세어야 정확한데, 기록 하나를 열 때마다 모든 장표를
    그릴 수는 없다. 그래서 장표를 열 때 실린 것을 적고, 화면은 「마지막으로 열었을 때」 라고
    말한다.

    **같은 장표가 동시에 열려도 부딪히지 않게** — 낡은 줄만 지우고, 넣을 때 이미 있으면 본
    시각만 고친다(upsert). 통째로 지우고 다시 넣던 첫 판은 동시에 연 둘이 같은 줄을 두 번 넣어
    반이 500 이 났다(2026-10-24 재현 — 개발 화면은 한 번 열 때 두 번 부른다). 차례를 정해 넣어
    서로 기다리다 엉키지 않게 한다. **부르는 쪽이 커밋한다.**"""
    # 같은 장표의 색인은 한 번에 하나씩 — 보는 사람마다 보이는 기록이 달라(부서) 한쪽은 지우고
    # 한쪽은 넣으면, 줄 차례만으로는 서로 기다리다 엉키는 것을 못 막는다(2026-10-24 점검).
    # 트랜잭션이 끝나면 풀린다.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"slide_refs:{slide.id}"}
    )
    seen = sorted(
        {
            (record.id, area.key)
            for area in areas
            if area.kind == "records"
            for record in area.records
        }
    )
    stale = delete(SlideRef).where(SlideRef.slide_id == slide.id)
    if seen:
        stale = stale.where(tuple_(SlideRef.object_id, SlideRef.area_key).not_in(seen))
    db.execute(stale)
    if not seen:
        return
    fresh = pg_insert(SlideRef).values(
        [{"slide_id": slide.id, "object_id": one, "area_key": key} for one, key in seen]
    )
    db.execute(
        fresh.on_conflict_do_update(
            index_elements=[SlideRef.slide_id, SlideRef.object_id, SlideRef.area_key],
            set_={"seen_at": func.now()},
        )
    )


def _follow_rows(
    db: Session,
    user: User,
    area: AreaIn,
    by_key: dict[str, AreaIn],
    found: dict[str, _Rows],
) -> _Rows:
    """따라오는 영역 — 따라갈 영역에 **표시된** 기록과 이어진 것 전부."""
    source = source_of(area, by_key)
    if source is None or source.key not in found:
        return _Rows(problem="따라갈 영역이 없습니다.")
    if found[source.key].problem:
        return _Rows(problem=f"따라갈 영역 「{source.title}」 을 표시하지 못했습니다.")
    ids = [one.id for one in found[source.key].rows]
    if not ids:
        return _Rows()
    try:
        record_type = type_by_slug(db, area.type_slug or "", what="기록")
        stmt = _follow_statement(db, user, record_type, area, ids)
    except AppError as error:
        return _Rows(problem=error.message)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.order_by(*_ORDERS[area.order]).limit(area.limit)))
    params = _list_params(area, None)
    params[f"f.{area.follow_field}.in"] = "|".join(str(one) for one in ids)
    return _Rows(rows=rows, total=int(total), list_params=params)


def _rows_of(
    db: Session,
    user: User,
    area: AreaIn,
    subject: ObjectInstance | None,
    content: dict[str, Any],
) -> _Rows:
    try:
        record_type = type_by_slug(db, area.type_slug or "", what="기록")
    except AppError as error:
        return _Rows(problem=error.message)
    order = _ORDERS[area.order]
    if area.fill == "pick":
        picked = _uuids((content.get(area.key) or {}).get("picks") or [])
        # 합쳐진 기록은 이긴 쪽을 보인다 — 객체 API 가 `merged_into` 를 따라가는 것과 같다.
        picked = list(
            dict.fromkeys(
                winner.id if (winner := follow_merges(db, one)) is not None else one
                for one in picked
            )
        )
        if not picked:
            return _Rows()
        stmt = _base(db, user, record_type).where(ObjectInstance.id.in_(picked))
        alive = {one.id: one for one in db.scalars(stmt)}
        ordered = [alive[one] for one in picked if one in alive]
        return _Rows(rows=ordered[: area.limit], total=len(ordered))
    if area.subject_field and subject is None:
        return _Rows(problem="장표의 주제가 없습니다 — 주제가 영구 삭제됐습니다.")
    try:
        stmt = _statement(db, user, record_type, area, subject.id if subject else None)
    except AppError as error:
        return _Rows(problem=error.message)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.order_by(*order).limit(area.limit)))
    return _Rows(rows=rows, total=int(total), list_params=_list_params(area, subject))


def follow_merges(db: Session, object_id: uuid.UUID | None) -> ObjectInstance | None:
    """그 객체 — 다른 것에 합쳐졌으면 **이긴 쪽**(사슬이면 끝까지). 장표의 주제 · 고른 기록이
    합쳐진 뒤에도 비지 않게 한다(2026-10-24 점검 — 합친 모델의 장표가 통째로 비었다)."""
    row = db.get(ObjectInstance, object_id) if object_id else None
    for _ in range(8):
        if row is None or row.deleted_at is None or row.merged_into_id is None:
            return row
        row = db.get(ObjectInstance, row.merged_into_id)
    return row


def _base(db: Session, user: User | None, record_type: ObjectType) -> Any:
    scope = as_scope(db, record_type)
    stmt = select(ObjectInstance).where(scope.clause(), ObjectInstance.deleted_at.is_(None))
    if user is not None:
        stmt = stmt.where(visible_owner_clause(user, ObjectInstance.owner_workspace_id))
    return stmt


def _statement(
    db: Session,
    user: User | None,
    record_type: ObjectType,
    area: AreaIn,
    subject_id: uuid.UUID | None,
    extra: list[conditions.Condition] | None = None,
) -> Any:
    """조건 영역의 문장 · 선택 영역의 후보 — 목록과 같은 조건(`conditions.apply`)에 「주제와
    이어지는 칸」 하나를 더한다."""
    asked = [conditions.of(one) for one in area.conditions]
    asked.extend(extra or [])
    if area.subject_field and subject_id is not None:
        asked.append(
            conditions.Condition(
                field=area.subject_field, op=area.subject_op, value=str(subject_id)
            )
        )
    scope = as_scope(db, record_type)
    return conditions.apply(
        _base(db, user, record_type),
        scope.defs,
        asked,
        paths.Resolver(db, scope, viewer=user),
    )


def _follow_statement(
    db: Session,
    user: User | None,
    record_type: ObjectType,
    area: AreaIn,
    ids: list[uuid.UUID],
) -> Any:
    """따라오는 영역의 문장 — 고정 조건에 「이 칸이 그 기록들 중 하나」 를 더한다. 주제로는
    거르지
    않는다(따라갈 영역이 이미 주제의 것이다)."""
    follow = conditions.Condition(
        field=area.follow_field or "", op="in", value="|".join(str(one) for one in ids)
    )
    return _statement(db, user, record_type, area, None, [follow])


def candidates(
    db: Session,
    user: User,
    area_def: dict[str, Any],
    subject: ObjectInstance | None,
    q: str,
    limit: int,
) -> tuple[list[ObjectInstance], int]:
    """선택 영역의 후보 — 틀의 조건(주제와 이어지는 칸 · 고정 조건)에 맞는 것. 이름 · 식별자로
    좁힌다."""
    area = AreaIn.model_validate(area_def)
    stmt = _pick_scope(db, user, area, subject)
    needle = q.strip()
    if needle:
        stmt = stmt.where(
            or_(
                ObjectInstance.label.icontains(needle, autoescape=True),
                ObjectInstance.key.icontains(needle, autoescape=True),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(db.scalars(stmt.order_by(*_ORDERS[area.order]).limit(limit)))
    return rows, int(total)


def check_picks(
    db: Session,
    user: User,
    area_def: dict[str, Any],
    subject: ObjectInstance | None,
    picked: list[uuid.UUID],
) -> list[uuid.UUID]:
    """선택한 기록 — 건수 상한 안이고, 모두 후보(틀의 조건에 맞고 보이는 것)여야 한다. 선택한
    차례
    그대로 돌려준다."""
    area = AreaIn.model_validate(area_def)
    wanted = list(dict.fromkeys(picked))
    if len(wanted) > area.limit:
        raise InvalidValue(
            code("SLIDES", 35),
            f"영역 「{area.title}」 은 {area.limit}건까지 선택할 수 있습니다.",
        )
    if not wanted:
        return []
    stmt = _pick_scope(db, user, area, subject).where(ObjectInstance.id.in_(wanted))
    alive = {one.id for one in db.scalars(stmt)}
    strangers = [str(one) for one in wanted if one not in alive]
    if strangers:
        raise InvalidValue(
            code("SLIDES", 36),
            f"영역 「{area.title}」 의 후보가 아닌 기록을 선택했습니다 — 타입이 다르거나, "
            "주제와 이어지지 않거나, 조건에 맞지 않습니다.",
            details={"ids": strangers},
        )
    return wanted


def _pick_scope(db: Session, user: User, area: AreaIn, subject: ObjectInstance | None) -> Any:
    if area.subject_field and subject is None:
        raise InvalidValue(
            code("SLIDES", 37), "장표의 주제가 없어 이 영역의 후보를 정할 수 없습니다."
        )
    record_type = type_by_slug(db, area.type_slug or "", what="기록")
    return _statement(db, user, record_type, area, subject.id if subject else None)


def _list_params(area: AreaIn, subject: ObjectInstance | None) -> dict[str, str]:
    """「목록에서 보기」 의 주소 — 같은 조건. 같은 칸 · 연산이 둘이면 마지막 것만 실린다(목록
    주소의 한계 — 장표의 조건은 영역마다 짧다)."""
    params = {conditions.key_of(conditions.of(one)): one.value for one in area.conditions}
    if area.subject_field and subject is not None:
        params[f"f.{area.subject_field}.{area.subject_op}"] = str(subject.id)
    return params


def _records(
    db: Session,
    user: User,
    editor: access.Editor,
    area: AreaIn,
    type_slug: str | None,
    rows: _Rows,
) -> AreaOut:
    record_type = (
        db.scalar(select(ObjectType).where(ObjectType.slug == type_slug))
        if type_slug
        else None
    )
    defs = _defs_of(db, record_type) if record_type is not None else []
    by_key = {one.key: one for one in defs}
    # 칸을 하나도 고르지 않은 영역은 이름을 보인다 — 빈 칸만 선 표는 고장 난 것처럼 보인다
    # (2026-10-24 점검 — 개발 DB 의 틀 하나가 그랬다).
    fields = area.fields or ["label"]
    shown = [
        FieldOut(
            key=key, label=FIXED.get(key) or (by_key[key].label if key in by_key else key)
        )
        for key in fields
    ]
    ref_line = [by_key[key] for key in area.ref_line if key in by_key]
    wanted = [by_key[key] for key in (*fields, *area.ref_line) if key in by_key]
    labels = system.ref_labels(
        db, wanted, [one.properties or {} for one in rows.rows], viewer=user
    )
    limits = viewlimits.limits_of(user)
    records = [
        RecordOut(
            id=row.id,
            label=row.label,
            type_slug=type_slug or "",
            # 보는 사람에게 가려진 칸(열람 제한, ADR 0112)은 빈 글자 — 틀은 관리자의 것이라
            # 거절할 사람이 없다.
            values={
                key: ""
                if key in limits.masked_keys(row.type_id)
                else _text(row, key, by_key.get(key), labels)
                for key in fields
            },
            links=[_link(row, one, labels) for one in ref_line],
            can_edit=record_type is not None
            and not managed.owner_of(record_type)
            and editor(record_type, row),
        )
        for row in rows.rows
    ]
    out = _shell(area, record_type, shown, records=records)
    out.total = rows.total
    out.problem = rows.problem
    out.list_params = rows.list_params if area.pair_of is None else {}
    out.type_slug = type_slug
    return out


def _shell(
    area: AreaIn,
    record_type: ObjectType | None,
    fields: list[FieldOut],
    *,
    text: str = "",
    records: list[RecordOut] | None = None,
) -> AreaOut:
    return AreaOut(
        key=area.key,
        title=area.title,
        row=area.row,
        col=area.col,
        row_span=area.row_span,
        col_span=area.col_span,
        kind=area.kind,
        fill=area.fill,
        pair_of=area.pair_of,
        type_slug=record_type.slug if record_type else None,
        type_label=record_type.label if record_type else None,
        fields=fields,
        text=text,
        records=records or [],
        limit=area.limit,
    )


def _text(
    row: ObjectInstance,
    key: str,
    definition: PropertyDef | None,
    labels: dict[uuid.UUID, str],
) -> str:
    """칸 하나를 글로 — 참조는 이름, 예/아니오는 말로, 여러 값은 「, 」 로."""
    if key == "label":
        return row.label
    if key == "key":
        return row.key or ""
    raw = (row.properties or {}).get(key)
    if raw is None or raw == "" or raw == []:
        return ""
    values = raw if isinstance(raw, list) else [raw]
    kind = definition.data_type if definition is not None else ""
    out: list[str] = []
    for value in values:
        if kind == "object_ref":
            target = _uuid(value)
            out.append(labels.get(target, str(value)) if target else str(value))
        elif kind == "bool":
            out.append("예" if value else "아니오")
        else:
            out.append(str(value))
    return ", ".join(out)


def _link(
    row: ObjectInstance, definition: PropertyDef, labels: dict[uuid.UUID, str]
) -> LinkOut:
    raw = (row.properties or {}).get(definition.key)
    values = raw if isinstance(raw, list) else ([] if raw in (None, "") else [raw])
    items = [
        LinkItemOut(
            id=str(value),
            label=labels.get(target, str(value)) if (target := _uuid(value)) else str(value),
            type_slug=definition.ref_type_slug,
        )
        for value in values
    ]
    return LinkOut(label=definition.label, items=items)


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _uuids(values: Iterable[Any]) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for value in values:
        found = _uuid(value)
        if found is not None and found not in out:
            out.append(found)
    return out


def move_on_merge(db: Session, loser_id: uuid.UUID, winner_id: uuid.UUID) -> int:
    """객체 병합(ADR 0106) — 진 쪽이 주제인 장표 · 영역에 고른 기록 · 「이 기록이 쓰인
    장표」 를 이긴 쪽으로. 옮긴 행 수. **커밋하지 않는다**(병합과 같은 트랜잭션).

    안 옮기면 장표가 지운 진 쪽을 주제로 들고 「주제가 없습니다」 를 말하고, 고른 기록에서도
    빠진다 — 병합한 사람은 장표가 깨진 줄 모른다."""
    subjects = db.execute(
        update(Slide)
        .where(Slide.subject_id == loser_id)
        .values(subject_id=winner_id)
        .execution_options(synchronize_session=False)
    )
    moved = int(getattr(subjects, "rowcount", 0) or 0)
    loser, winner = str(loser_id), str(winner_id)
    # 고른 기록 — 내용 JSON 에 진 쪽 id 가 글자로 든 장표만 읽는다(장표 표는 작다).
    for slide in db.scalars(select(Slide).where(cast(Slide.content, Text).contains(loser))):
        content = dict(slide.content or {})
        changed = False
        for key, area in content.items():
            if not isinstance(area, dict) or loser not in (area.get("picks") or []):
                continue
            picks = [winner if one == loser else one for one in area["picks"]]
            content[key] = {**area, "picks": list(dict.fromkeys(picks))}
            changed = True
        if changed:
            slide.content = content
            moved += 1
    # 「마지막으로 열었을 때」 의 자리 — 이긴 쪽에 같은 자리가 이미 있으면 진 쪽 것은 버린다.
    refs = db.execute(
        pg_insert(SlideRef)
        .from_select(
            ["slide_id", "object_id", "area_key", "seen_at"],
            select(
                SlideRef.slide_id,
                literal(winner_id, SlideRef.object_id.type),
                SlideRef.area_key,
                SlideRef.seen_at,
            ).where(SlideRef.object_id == loser_id),
        )
        .on_conflict_do_nothing()
    )
    db.execute(delete(SlideRef).where(SlideRef.object_id == loser_id))
    return moved + int(getattr(refs, "rowcount", 0) or 0)
