"""객체 라우터 — **보이는 것과 고칠 수 있는 것은 다른 축이다.**

보기는 `visible_owner_clause`(전역 + 내 부서), 고치기는 `require_owner_edit`
(소유 부서의 관리자 또는 시스템 관리자).
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, Literal, NamedTuple, NoReturn

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import Response
from sqlalchemy import and_, false, or_, select, text, true
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.config import get_settings
from app.database import get_db
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.datasources import services as datasource_services
from app.modules.files import services as files_services
from app.modules.files.models import Attachment
from app.modules.flows import services as flow_services
from app.modules.jobs import routes as jobs_routes
from app.modules.jobs import services as job_services
from app.modules.jobs.schemas import JobOut
from app.modules.metrics import access as metric_access
from app.modules.metrics import links as metric_links
from app.modules.metrics import saved as metric_saved
from app.modules.metrics.models import MetricDef, MetricSavedAnalysis
from app.modules.objects import (
    access,
    aiusage,
    aliases,
    bulk,
    bulkedit,
    conditions,
    display,
    edges,
    explode,
    fill,
    graph,
    history,
    home,
    humanedits,
    idempotency,
    keylock,
    lifecycle,
    lineage,
    linked,
    links,
    listlinks,
    misses,
    paths,
    photos,
    proposal_review,
    proposals,
    quality,
    refedges,
    resolve,
    rollup,
    similar,
    sublists,
    system,
    treeview,
    typecounts,
    undelete,
    watches,
)
from app.modules.objects import attachments as object_attachments
from app.modules.objects import census as census_service
from app.modules.objects import cursor as cursors
from app.modules.objects import keys as key_history
from app.modules.objects import relations as rel
from app.modules.objects import scope as scopes
from app.modules.objects import summary as summary_service
from app.modules.objects.models import (
    OBJECT_STATUSES,
    ObjectAlias,
    ObjectInstance,
    ObjectLink,
    ObjectRelation,
    ObjectWatch,
    ObjectYear,
    SavedView,
)
from app.modules.objects.schemas import (
    AiUsageCorrectedOut,
    AiUsageMadeOut,
    AiUsagePlanOut,
    AiUsageReviewOut,
    AliasAttachObjectOut,
    AliasAttachPlanOut,
    AliasAttachRequest,
    AliasCandidateDecision,
    AliasCandidateDecisionOut,
    AliasCandidateOut,
    AliasCandidatePage,
    AliasesRequest,
    AliasOriginOut,
    AliasReviewOut,
    AliasReviewPage,
    AliasReviewRequest,
    AliasReviewResult,
    AliasSuggestionOut,
    AttachmentBrief,
    BucketOut,
    BulkDeletePlanOut,
    BulkDeleteRequest,
    BulkEditPlanOut,
    BulkEditRequest,
    BulkEditRow,
    BulkUndoRequest,
    CensusCheckOut,
    CensusOut,
    CensusRowOut,
    CensusRowsOut,
    DiagnosisOut,
    DrillOut,
    ExplodeLineOut,
    ExplodeObjectOut,
    ExplodeOut,
    ExplodeTopOut,
    ExplodeTotalsOut,
    FieldEvidenceOut,
    FieldOptionOut,
    FileCellOut,
    FillReportOut,
    FreshnessOut,
    GroupOptionOut,
    HistoryBatchOut,
    HistoryEntryOut,
    HistoryPageOut,
    HistoryRunOut,
    HomeAnalysisOut,
    HomeMetricOut,
    HomeWidgetOut,
    ImportPlanOut,
    ImportRowOut,
    ImportRowsRequest,
    LineageOut,
    LineagePinOut,
    LineageRepinnedOut,
    LineageRepinOut,
    LineageRepinRequest,
    LinkedCellOut,
    LinkedColumnOut,
    LinkedValueOut,
    LogCountOut,
    MergeRequest,
    MergeResultOut,
    ObjectCreateRequest,
    ObjectEvidenceOut,
    ObjectFlowWarningOut,
    ObjectOut,
    ObjectPageOut,
    ObjectPatchRequest,
    ObjectProfileOut,
    ObjectSavedOut,
    PartOut,
    PointOut,
    PointsOut,
    QualityAiUsageOut,
    QualityFindingOut,
    QualityHitOut,
    QualityReportOut,
    RangeOut,
    ReferencesOut,
    RefHitOut,
    RelatedObjectOut,
    RelationCreateRequest,
    RelationHitOut,
    RelationPatchRequest,
    RelationProposalBulkOut,
    RelationProposalBulkRequest,
    RelationProposalCreateRequest,
    RelationProposalDecisionRequest,
    RelationProposalOut,
    RelationProposalPage,
    RelationProposalReopenOut,
    RelationProposalResultOut,
    ResolveManyIn,
    ResolveManyOut,
    ResolveOneOut,
    ResolveOut,
    RestoreRequest,
    RollupOut,
    SavedViewOut,
    SavedViewPatchRequest,
    SavedViewQuery,
    SavedViewSummary,
    SavedViewWriteRequest,
    SimilarAskRequest,
    SimilarItemOut,
    SimilarOut,
    SimilarTagOut,
    SnapshotOut,
    SummaryOut,
    TreeNodeOut,
    TreeOut,
    WatchedOut,
    WatchOut,
    WatchRequest,
)
from app.modules.objects.scope import Scope
from app.modules.objects.services import (
    apply_property_filters,
    apply_search,
    apply_year,
    audit_state,
    count_of,
    cursor_rows,
    normalize_key,
    page_rows,
    patched_properties,
    properties_of,
    require_key_free,
    require_no_nul,
    require_refs_exist,
    require_unique_properties,
    require_year_order,
)
from app.modules.ontology import datascope, managed, rename
from app.modules.ontology.models import ObjectInterface, ObjectType, PropertyDef, RelationType
from app.modules.ontology.schemas import PropertyDefOut
from app.modules.ontology.services import (
    InvalidValue,
    merge_properties,
    require_choice,
    validate_properties,
)
from app.modules.workspaces.models import Workspace
from app.shared import audit, querycap, readguard, sheets, viewlimits
from app.shared.auth import current_user, require_system_admin
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.pagination import clamp_limit, is_machine, max_limit
from app.shared.permissions import (
    my_workspace_ids,
    require_owner_edit,
    resolve_owner_workspace,
    visible_owner_clause,
    workspace_by_slug,
)

router = APIRouter(prefix="/objects", tags=["objects"])


# --- 공통 -------------------------------------------------------------------


def _type(db: Session, slug: str) -> ObjectType:
    row = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if row is None:
        iface = db.scalar(select(ObjectInterface).where(ObjectInterface.slug == slug))
        if iface is not None:
            # **인터페이스 목록은 읽기만 한다**(ADR 0006) — 만들기 · 고치기 · 가져오기 · 트리 ·
            # 저장된 뷰는 타입의 일이다. 어느 타입에 넣을지 모르는 채로 받으면 짐작이 된다.
            raise Conflict(
                code("OBJECTS", 92),
                f"{iface.label}은(는) 인터페이스라 여기서는 읽기만 합니다 — 만들기 · 수정 · "
                "가져오기 · 트리 · 저장된 뷰는 구현 타입의 목록에서 하세요.",
                details={"interface": slug},
            )
        _type_not_found(db, slug)
    return row


def _type_not_found(db: Session, slug: str) -> NoReturn:
    """없는 타입 — slug 를 바꾼 것이면 새 slug 를 말한다(ADR 0093, 옛 주소 · 북마크)."""
    message, details = rename.not_found_message(db, slug)
    raise NotFound(code("OBJECTS", 10), message, details=details or None)


def _scope(db: Session, slug: str, user: User) -> Scope:
    """읽기의 범위 — 타입이면 그 타입, 인터페이스면 구현 타입 전부(ADR 0006). 그 사람에게
    가려진 칸(열람 제한, ADR 0112)은 뺀다 — 통계의 묶기 · 수치 · 조건이 그 칸을 못 쓴다."""
    found = scopes.find(db, slug)
    if found is None:
        _type_not_found(db, slug)
    return found.for_viewer(user)


def _readable_fields(user: User, scope: Scope, *fields: str | None) -> None:
    """통계의 기준 · 셈 칸이 보는 사람에게 가려진 칸(열람 제한, ADR 0112)이면 403 OBJECTS-0172
    — 「없는 칸」 이 아니라 「볼 수 없는 칸」 으로 말한다(AI 가 칸을 새로 만들지 않게). 묶은 값
    · 합계도 값이다."""
    if not scope.hidden:
        return
    keys = [
        re.split(r"[@:.]", one.split(".", 1)[1], maxsplit=1)[0]
        for one in fields
        if one and one.startswith("properties.")
    ]
    viewlimits.require_readable(user, scope.type_ids, keys)


def _projection(scope: Scope) -> ObjectType | None:
    """원 표를 비추는 타입이면 그 타입 — 행이 없어 목록 · 통계를 원 표에 묻는다."""
    if scope.object_type is not None and system.is_system(scope.object_type):
        return scope.object_type
    return None


def _freshness(db: Session, types: list[ObjectType]) -> list[FreshnessOut]:
    """그 타입들에 들어오는 원천의 신선도(`datasources.freshness`) — 질의 한 번.

    **목록 · 통계 · 상세가 함께 싣는다.** 원천 하나가 멎어도 숫자는 맞아 보이고(옛 값이지
    틀린 값이 아니다), 그 사실을 따로 물으러 가는 사람은 없다. 다른 표를 비추는 타입은 원천이
    그 표 자체라 빈 목록이다(데이터 소스도 그 타입에는 못 단다)."""
    kept = [one.id for one in types if not system.is_system(one)]
    return [
        FreshnessOut(
            slug=one.slug,
            name=one.name,
            kind=one.kind,
            type_slug=one.type_slug,
            interval_minutes=one.interval_minutes,
            last_success_at=one.last_success_at,
            last_run_at=one.last_run_at,
            failing=one.failing,
            stale=one.stale,
            active=one.active,
            catching_up=one.catching_up,
        )
        for one in datasource_services.freshness(db, kept)
    ]


def _asked_types(request: Request, scope: Scope) -> list[ObjectType]:
    """신선도를 실을 타입 — 인터페이스를 `types=a|b` 로 좁혔으면 그 타입만(`_filtered` 와
    같은 규칙). 안 좁히면 고르지 않은 타입 원천의 실패가 답에 「주의」 로 붙는다(2026-11-08
    검토)."""
    narrow = request.query_params.get("types")
    if not narrow:
        return scope.types
    wanted = {one for one in narrow.split("|") if one}
    return [one for one in scope.types if one.slug in wanted]


def _scope_tag(types: list[ObjectType]) -> dict[str, Any]:
    """응답의 자료 범위 표지(ADR 0083) — `scope` · `scope_mix`."""
    scope, mix = datascope.tag(types)
    return {"scope": scope, "scope_mix": mix}


#: 상세의 「관련 객체」 에 참조 칸으로 실을 상한 — 프로젝트 하나를 5천 개 과제가 가리키면 그
#: 목록은 읽을 수 없다. 넘치면 목록 화면에서 조건으로 본다.
REF_RELATED_LIMIT = 200


def _not_system(object_type: ObjectType, what: str) -> None:
    """system 축은 **원 표를 투영**한다. 여기에 행을 만들면 두 벌이 되고, 두 벌은
    반드시 갈린다. 원 표의 화면(부서 관리·계정 관리)에서 한다."""
    if system.is_system(object_type):
        raise Forbidden(
            code("OBJECTS", 14),
            f"{object_type.label}은(는) 다른 표를 비추는 타입이라 여기서 {what} 않습니다.",
        )


def _workspace_slugs(db: Session) -> dict[uuid.UUID, Workspace]:
    """부서 id → 부서. **이름도 실어야 한다** — slug(hq)는 주소지 부서 이름이 아니고,
    사람은 자기 부서를 「본사」 로 안다."""
    return {row.id: row for row in db.scalars(select(Workspace))}


class _RefNames(NamedTuple):
    """참조 칸이 가리키는 것의 이름 — `names` 는 이름 그대로(기계가 견주는 값), `shown` 은
    보여 줄 이름(앞머리 + 이름, ADR 0088)이 **이름과 다른 것만**."""

    names: dict[uuid.UUID, str]
    shown: dict[uuid.UUID, str]


def _ref_labels(
    db: Session, user: User, defs: list[PropertyDef], rows: list[ObjectInstance]
) -> _RefNames:
    """이 목록이 가리키는 객체들의 이름을 **한 번에** 읽는다.

    행마다 물으면 목록 한 쪽에 질의가 수십 개 붙는다. 어느 키가 참조인지는
    속성 정의가 알므로, 아무 문자열이나 uuid 로 넘겨짚지 않는다. 상대가 system
    타입이면 원 표에서 읽는다 — `system.ref_labels` 가 가른다. 보는 사람이 못 보는
    객체는 이름을 가린다(`system.HIDDEN_LABEL`).

    **`ref_labels` 는 이름 그대로 둔다** — 바깥 시스템(datarelay 의 대조)이 원천의 이름과
    견준다. 0.4.97 은 여기에 앞머리를 붙여 「측정 방법」 과 「3.2 측정 방법」 이 갈렸다. 화면이
    쓸 보여 줄 이름은 따로(`ref_display_labels`) 싣는다.
    """
    found = system.ref_labels(db, defs, [row.properties or {} for row in rows], viewer=user)
    # 가린 것 · 지워진 것은 앞머리를 붙이지 않는다.
    live = [
        one
        for one, label in found.items()
        if label != system.HIDDEN_LABEL and not label.endswith(" (지워짐)")
    ]
    return _RefNames(found, display.labels_for_ids(db, user, live))


def _own_ref_labels(
    values: dict[str, Any], ref_labels: dict[uuid.UUID, str] | None
) -> dict[str, str]:
    """이 줄이 가리키는 것의 이름만 — 목록은 쪽 전체의 이름을 한 번에 읽고(`_ref_labels`),
    줄마다 **자기 칸의 값**만 골라 싣는다.

    예전에는 쪽 전체의 이름을 줄마다 통째로 실었다 — 200줄 쪽이면 줄마다 이름 800개 남짓, 줄
    하나가 1.5KB 가 아니라 23KB 였다(2,000만 건 DB 실측, 쪽 4.3MB). 줄 수와 이름 수를 곱한 만큼
    커져, 토큰의 2,000줄 쪽(ADR 0079)이면 수백 MB 가 된다. 화면은 줄마다 그 줄의 것만 읽고,
    조건 칩은 줄들의 것을 합쳐 쓴다 — 어느 쪽도 다른 줄의 이름에 기대지 않는다."""
    if not ref_labels:
        return {}
    mine: dict[str, str] = {}
    for value in values.values():
        for one in value if isinstance(value, list) else [value]:
            if not isinstance(one, str) or one in mine:
                continue
            try:
                key = uuid.UUID(one)
            except ValueError:
                continue
            if key in ref_labels:
                mine[one] = ref_labels[key]
    return mine


def _out(
    row: ObjectInstance,
    type_slug: str,
    workspaces: dict[uuid.UUID, Workspace],
    ref_labels: _RefNames | None = None,
    alias_rows: list[ObjectAlias] | None = None,
    *,
    shown: dict[uuid.UUID, str],
    viewer: User,
) -> ObjectOut:
    """객체 한 줄. `shown` 은 보여 줄 이름(`display.labels` — 앞머리가 붙는 줄만, ADR 0088) —
    빠뜨리면 앞머리가 사라지므로 늘 받는다. `viewer` 에게 가려진 칸(열람 제한, ADR 0112)은
    `properties` 에서 빼고 `hidden_properties` 에 키만 싣는다."""
    hidden = viewlimits.limits_of(viewer).masked_keys(row.type_id)
    values = row.properties or {}
    if hidden:
        values = {key: value for key, value in values.items() if key not in hidden}
    names = [one.value for one in (alias_rows or []) if one.kind == aliases.HUMAN]
    sourced = [one for one in (alias_rows or []) if one.kind.startswith("source:")]
    external = {one.kind.split(":", 1)[1]: one.value for one in sourced}
    seen = {one.kind.split(":", 1)[1]: one.seen_at for one in sourced}
    owner_workspace = (
        workspaces.get(row.owner_workspace_id) if row.owner_workspace_id else None
    )
    return ObjectOut(
        id=row.id,
        type_slug=type_slug,
        key=row.key,
        label=row.label,
        display_label=shown.get(row.id, row.label),
        description=row.description,
        properties=values,
        hidden_properties=sorted(hidden),
        ref_labels=_own_ref_labels(values, ref_labels.names if ref_labels else None),
        ref_display_labels=_own_ref_labels(values, ref_labels.shown if ref_labels else None),
        aliases=names,
        external_ids=external,
        external_seen_at=seen,
        status=row.status,
        owner_workspace_slug=(owner_workspace.slug if owner_workspace else None),
        owner_workspace_name=(owner_workspace.name if owner_workspace else None),
        valid_from_year=row.valid_from_year,
        valid_to_year=row.valid_to_year,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _visible(
    db: Session,
    user: User,
    object_type: ObjectType,
    object_id: uuid.UUID,
    *,
    lock: bool = False,
) -> ObjectInstance:
    """볼 수 있는 객체 하나. `lock` 이면 **그 줄을 잠그고** 읽는다(`FOR UPDATE`).

    읽은 값에 병합해 통째로 다시 쓰는 길(고치기 · 되돌리기)은 잠가야 한다. 안 잠그면 두
    저장이 같은 옛 값을 읽어 나중에 끝난 쪽이 먼저 끝난 쪽의 칸을 지운다 — AI 가 `w` 를,
    사람이 `c` 를 함께 고치면 `w` 가 소리 없이 사라지고, 지금 값에서 거꾸로 되짚는 이력
    (`history_of`)도 어긋났다(2026-11-28 점검). 잠금은 그 트랜잭션이 끝날 때 풀린다. 이미
    세션에 실린 줄이어도 잠근 뒤의 값으로 다시 채운다(`populate_existing`)."""
    stmt = select(ObjectInstance).where(
        ObjectInstance.id == object_id,
        ObjectInstance.type_id == object_type.id,
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )
    if lock:
        stmt = stmt.with_for_update(of=ObjectInstance).execution_options(
            populate_existing=True
        )
    row = db.scalar(stmt)
    if row is None:
        # **없는 것과 안 보이는 것을 같은 말로 답한다.** 구별해 주면 남의 부서에
        # 무엇이 있는지 id 를 바꿔 가며 알아낼 수 있다.
        raise NotFound(code("OBJECTS", 11), "객체를 찾을 수 없습니다.")
    return row


#: 그 사이 다른 저장이 있었을 때의 말 — 고치기 · 되돌리기가 같은 말을 쓴다.
STALE_MESSAGE = "그 사이 다른 사람이 이 객체를 수정했습니다 — 다시 불러온 뒤 수정하세요."


def _require_base(row: ObjectInstance, base: datetime | None) -> None:
    """부르는 쪽이 읽은 때(`base_updated_at`) 뒤에 누가 저장했으면 **덮지 않는다**
    (OBJECTS-0162).

    줄을 잠근 **뒤에** 견준다 — 잠그기 전에 견주면 견준 뒤 · 잠그기 전에 끝난 저장을 못
    본다. 안 주면 견주지 않는다(예전 그대로 — 보낸 칸만 지금 값에 병합). 앞뒤가 아니라
    **같은 값인가**만 본다 — `updated_at` 은 저장한 트랜잭션의 시작 시각이라 나중 저장이 더
    이른 값일 수 있다."""
    if base is None:
        return
    if base.tzinfo is None:
        # 시간대 없이 오면 UTC 로 읽는다 — 응답의 `updated_at` 은 늘 시간대를 단다.
        base = base.replace(tzinfo=UTC)
    if row.updated_at != base:
        raise Conflict(
            code("OBJECTS", 162),
            STALE_MESSAGE,
            details={"updated_at": row.updated_at.isoformat()},
        )


#: 기준일 칸의 설명 — 트리 · 목록 · 통계 · 상세 · 롤업이 같은 말로(ADR 0039).
AS_OF = (
    "기준일(YYYY-MM-DD) — 그날 유효한 관계만 따라간다(트리 · 하위 포함 · 관계 조건 · 관계 "
    "기준 · 계층 축). 비우면 오늘. 유효 기간을 받지 않는 관계 종류의 관계는 늘 유효하다."
)


def _tree_spec(object_type: ObjectType) -> tuple[str | None, graph.ParentEnd]:
    """`list_view.tree` 가 정한 트리 관계와 부모 쪽 끝.

    안 정했으면 트리를 안 그린다 — **`transitive` 인 관계가 둘 이상일 수 있어서**
    아무거나 골라 그리면 그 트리는 무엇을 보여 주는지 말할 수 없다.
    """
    return graph.tree_spec(object_type.list_view)


# --- 품질 -------------------------------------------------------------------
#
# `/{type_slug}` 보다 **앞에** 선다 — 뒤에 두면 `quality` 를 타입 slug 로 읽고 404 를 낸다.


@router.get("/quality/ai-usage", response_model=QualityAiUsageOut)
def quality_ai_usage(
    user: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> QualityAiUsageOut:
    """**AI 활용 현황**(ADR 0115) — 달마다 · 통로(화면 · 정제 키트 · MCP · 토큰 · 데이터 소스 ·
    작업)마다 만든 객체 · 관계 수, 기계가 만든 객체를 사람이 30일 안에 고친 몫(하한)과 확신도
    구간별 몫, 최근 30일 계획의 적용 · 취소, 검토함 결정의 출처마다 추천을 따른 수. 수만 — 이름
    · 값은 없다. 설치 전체를 세므로 시스템 관리자만. 감사 기록으로 세는 앞의 둘은 한 시간
    기억하고(`counted_at`), 읽기 상한을 넘으면 그 부분만 비우고 `uncounted` · `notes` 에
    적는다."""
    usage = aiusage.report(db, user)
    return QualityAiUsageOut(
        months=usage.months,
        made=[AiUsageMadeOut(**vars(one)) for one in usage.made],
        corrected=[AiUsageCorrectedOut(**vars(one)) for one in usage.corrected],
        calibration=[AiUsageCorrectedOut(**vars(one)) for one in usage.calibration],
        plans=[AiUsagePlanOut(**vars(one)) for one in usage.plans],
        review=[
            AiUsageReviewOut(
                kind=one.kind,
                origin=one.origin,
                label=one.label,
                decided=one.decided,
                recommended=one.recommended,
                followed=one.followed,
            )
            for one in usage.review
        ],
        window=usage.window,
        notes=usage.notes,
        counted_at=usage.counted_at,
        uncounted=usage.uncounted,
    )


@router.get("/quality/report", response_model=QualityReportOut)
def quality_report(
    kind: str | None = Query(default=None, description="한 종류만"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> QualityReportOut:
    """필수값 빈 것 · 고아 · 깨진 참조 · 이름 같은 것. **볼 수 있는 것만 센다.**"""
    kinds = (kind,) if kind in quality.KINDS else quality.KINDS
    skipped: list[str] = []
    return QualityReportOut(
        findings=[
            QualityFindingOut(
                kind=one.kind,
                kind_label=quality.LABELS[one.kind],
                type_slug=one.type_slug,
                type_label=one.type_label,
                count=one.count,
                hits=[QualityHitOut(**vars(hit)) for hit in one.hits],
            )
            for one in quality.report(db, user, kinds=kinds, skipped=skipped)
        ],
        sample_limit=quality.SAMPLE,
        skipped=skipped,
    )


# --- 채울 곳 · 별칭 후보 ----------------------------------------------------------
#
# 이것도 `/{type_slug}` 보다 **앞에** 선다 — 이름의 `-` 는 타입 slug(영소문자 · 숫자 ·
# `_`)에 없어 겹치지 않지만, 두 마디 주소(`/alias-candidates/{id}`)를
# `/{type_slug}/{object_id}` 가 먼저 집으면 「객체를 찾을 수 없습니다」 가 된다.


@router.get("/fill-priorities", response_model=FillReportOut)
def fill_priorities(
    type_slug: str | None = Query(
        default=None, alias="type", description="타입 · 인터페이스 하나만 — 그러면 칸 전부"
    ),
    limit: int = Query(default=fill.LIMIT_DEFAULT, ge=1, le=fill.LIMIT_MAX),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FillReportOut:
    """**어디부터 채우나** — 타입마다 비어 있는 것(필수 칸 · 칸별 채움률 · 선이 없는 관계 ·
    지워진 것을 가리키는 칸 · 별칭 없는 객체 · 객체 없는 타입)을 세고, **쓰는 곳**(필수 ·
    지표 · 코어 공개 · 뷰)으로 가중해 줄을 세운다 — 줄마다 「이것을 채우면 무엇이
    좋아지나」(`gain`).

    데이터 품질(`/quality/report`)이 「무엇이 나쁜가」 라면 이것은 「어디부터 채우나」 다.
    **볼 수 있는 것만 센다.** 큰 타입은 표본에서 센 어림이고 `notes` 가 그렇다고 말한다.
    """
    if type_slug:
        # 없는 타입이면 404 — 빈 보고를 「다 찼다」 로 읽지 않게.
        _scope(db, type_slug, user)
    found = fill.report(db, user, only=type_slug, limit=limit)
    return FillReportOut.model_validate(found, from_attributes=True)


#: 별칭 후보 한 쪽의 상한 — 줄마다 「이것 아닐까」 를 찾는 질의가 붙는다.
CANDIDATE_PAGE_MAX = 50


def _candidate_out(found: misses.Candidate) -> AliasCandidateOut:
    row = found.row
    return AliasCandidateOut(
        id=row.id,
        text=row.text,
        scope=row.scope,
        scope_label=found.scope_label,
        scope_kind=found.scope_kind,
        hits=row.hits,
        people=len(row.askers or []),
        vias=list(row.vias or []),
        source_rows=row.source_rows,
        origins=[AliasOriginOut(**vars(one)) for one in found.origins],
        status=row.status,
        object_id=row.object_id,
        object_label=found.object_label,
        object_type_slug=found.object_type_slug,
        first_at=row.first_at,
        last_at=row.last_at,
        decided_at=row.decided_at,
        suggestions=[AliasSuggestionOut(**vars(one)) for one in found.suggestions],
        suggest_note=found.suggest_note,
        suggested_at=found.suggested_at,
    )


@router.get("/alias-candidates", response_model=AliasCandidatePage)
def alias_candidates(
    type_slug: str | None = Query(
        default=None,
        alias="type",
        description="못 찾은 자리(타입 · 인터페이스). 빈 글자면 통합 검색에서 못 찾은 것",
    ),
    status: str = Query(default="pending", pattern="^(pending|attached|ignored|all)$"),
    suggest: bool = Query(default=True, description="줄마다 「이것 아닐까」 를 함께"),
    limit: int | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasCandidatePage:
    """**못 찾은 말** — 검색 · 이름 풀이가 아무것도 못 찾은 글자, 많이 · 여럿이 찾은 것부터.

    어떤 객체의 다른 이름이면 `…/attach` 로 그 객체의 별칭으로 붙인다 — 다음부터 찾힌다.
    아니면 `…/decide` 로 무시. 부서 관리자 이상(붙이는 것은 객체를 고치는 일이다).
    """
    misses.require_reviewer(db, user)
    capped = min(clamp_limit(limit), CANDIDATE_PAGE_MAX)
    found, total = misses.page(
        db,
        user,
        scope=type_slug,
        status=status,
        limit=capped,
        offset=offset,
        suggest=suggest,
    )
    return AliasCandidatePage(
        items=[_candidate_out(one) for one in found], total=total, limit=capped, offset=offset
    )


@router.get("/alias-candidates/{candidate_id}", response_model=AliasCandidateOut)
def alias_candidate(
    candidate_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasCandidateOut:
    """후보 하나 — 「이것 아닐까」 와 함께."""
    misses.require_reviewer(db, user)
    found = misses.describe(db, user, misses.get(db, candidate_id), suggest=True)
    return _candidate_out(found)


@router.post("/alias-candidates/{candidate_id}/attach", response_model=AliasAttachPlanOut)
def attach_alias_candidate(
    candidate_id: uuid.UUID,
    payload: AliasAttachRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasAttachPlanOut:
    """못 찾은 말을 객체의 **별칭으로** — `apply=false`(기본)면 아무것도 안 바꾸고 계획만.

    별칭을 붙이는 길은 객체 화면의 것과 같다(`aliases.set_human` · 감사 기록 · 확인한 것으로).
    다른 객체가 이미 그 별칭을 쓰면 `blocking` 에 서고 적용하지 않는다. 같은 말을 통합 검색 ·
    인터페이스에서 못 찾은 줄도 함께 닫는다(`closed`) — 이제 거기서도 찾힌다.
    """
    misses.require_reviewer(db, user)
    miss = misses.get(db, candidate_id)
    plan = misses.plan_attach(db, user, miss, payload.object_id, payload.value)
    target, object_type = plan.target, plan.object_type
    brief = AliasAttachObjectOut(
        id=target.id,
        type_slug=object_type.slug,
        type_label=object_type.label,
        label=target.label,
        key=target.key,
    )
    closed = 0
    if payload.apply:
        closed = misses.attach(db, user, plan)
        db.commit()
    return AliasAttachPlanOut(
        applied=payload.apply,
        candidate=_candidate_out(misses.describe(db, user, miss, suggest=False)),
        object=brief,
        value=plan.value,
        aliases_before=plan.before,
        aliases_after=plan.after,
        warnings=plan.warnings,
        blocking=plan.blocking,
        closed=closed,
    )


@router.post("/alias-candidates/decide", response_model=AliasCandidateDecisionOut)
def decide_alias_candidates(
    payload: AliasCandidateDecision,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasCandidateDecisionOut:
    """고른 후보를 **무시**(`ignore` — 별칭으로 붙일 말이 아니다)하거나 대기로 되돌린다
    (`restore`). 무시한 말은 또 찾아도 다시 안 뜨고, 90일 아무도 안 찾으면 지워진다."""
    misses.require_reviewer(db, user)
    done, refused = misses.decide(db, user, payload.ids, payload.action)
    db.commit()
    return AliasCandidateDecisionOut(done=done, refused=refused)


# --- 제안된 관계 (ADR 0042) ----------------------------------------------------
#
# `/{type_slug}` 로 시작하는 길보다 **먼저** 건다 — 뒤에 걸면 `relation-proposals` 가 타입 slug
# 로 읽혀 목록 · 만들기 · 지우기로 간다.


def _proposal_out(view: proposals.View) -> RelationProposalOut:
    return RelationProposalOut.model_validate(view)


def _proposal_result(
    db: Session,
    user: User,
    index: int,
    found: proposals.Result,
    *,
    mine: uuid.UUID | None = None,
) -> RelationProposalResultOut:
    shown = proposals.views(db, user, [found.proposal], mine=mine) if found.proposal else []
    return RelationProposalResultOut(
        index=index,
        status=found.status,
        message=found.message,
        proposal=_proposal_out(shown[0]) if shown else None,
        relation_id=found.relation_id,
        updated=found.updated,
        error_code=found.error_code,
    )


@router.get("/relation-proposals", response_model=RelationProposalPage)
def list_relation_proposals(
    status: Literal["proposed", "accepted", "rejected", "all"] = Query(
        default="proposed", description="상태 — 기본은 열린 제안"
    ),
    relation: str | None = Query(default=None, description="관계 종류 slug"),
    type_slug: str | None = Query(default=None, description="양 끝 중 하나가 이 타입"),
    origin: str | None = Query(default=None, description="출처 — user · mcp · rule …"),
    mine: bool = Query(default=False, description="내가 제안한 것만"),
    decidable: bool = Query(default=False, description="내가 확정할 수 있는 것만"),
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalPage:
    """제안 목록 — **양 끝을 볼 수 있고 지우지 않은 것만**, 새것부터(ADR 0042)."""
    size = clamp_limit(limit)
    found, total = proposals.page(
        db,
        user,
        proposals.PageQuery(
            status=status,
            relation=relation,
            type_slug=type_slug,
            origin=origin,
            mine=mine,
            decidable=decidable,
        ),
        limit=size,
        offset=offset,
    )
    return RelationProposalPage(
        items=[_proposal_out(one) for one in found], total=total, limit=size, offset=offset
    )


@router.post("/relation-proposals", response_model=RelationProposalBulkOut)
def propose_relations(
    payload: RelationProposalBulkRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalBulkOut:
    """여러 건 제안 — **줄마다 결과**(만듦 · 이미 열림 · 이미 이어짐 · 거절된 적 있음 · 오류).
    한 줄이 틀려도 나머지는 남는다. 한 번에 500줄까지.

    양 끝을 **볼 수만 있으면** 제안할 수 있다 — 고칠 수 없는 사람 · AI 가 「이어야 할 것
    같다」 를 남기는 길이다. 확정 전의 제안은 트리 · 롤업 · 지표 · 코어 API 에 안 보인다."""
    results = proposals.propose_many(
        db,
        user,
        [
            proposals.Spec(
                relation=row.relation,
                src_id=row.src_object_id,
                dst_id=row.dst_object_id,
                properties=row.properties,
                evidence_note=row.evidence_note,
                valid_from=row.valid_from,
                valid_to=row.valid_to,
                confidence=row.confidence,
                origin=row.origin,
                origin_ref=row.origin_ref,
            )
            for row in payload.rows
        ],
        again=payload.again,
    )
    db.commit()
    rows = [_proposal_result(db, user, index, one) for index, one in enumerate(results)]
    counts = {key: 0 for key in ("created", "open", "connected", "rejected_before", "error")}
    for one in rows:
        counts[one.status] += 1
    return RelationProposalBulkOut(rows=rows, counts=counts)


@router.get("/relation-proposals/{proposal_id}", response_model=RelationProposalOut)
def relation_proposal(
    proposal_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalOut:
    row = proposals.get(db, user, proposal_id)
    return _proposal_out(proposals.views(db, user, [row])[0])


@router.post("/relation-proposals/{proposal_id}/accept", response_model=RelationProposalOut)
def accept_relation_proposal(
    proposal_id: uuid.UUID,
    payload: RelationProposalDecisionRequest | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalOut:
    """**확정** — 「관계 추가」 와 같은 길로 선을 만든다(개수 제약 · 순환 · 기간 겹침 · 계보
    고정 · 감사가 그대로). 출발 객체를 수정할 수 있는 사람만. 그 사이 끝이 지워졌거나 선
    만들기가 거절하면 사람 말로 거절하고 제안은 열린 채로 남는다(OBJECTS-0141 · 0143)."""
    row = proposals.get(db, user, proposal_id)
    proposals.accept(db, user, row, note=payload.note if payload else "")
    # 검토함 밖의 확정도 결정 기록에 — 출처마다 받아들인 비율을 센다(ADR 0115).
    proposal_review.record_elsewhere(db, user, row, accepted=True)
    db.commit()
    return _proposal_out(proposals.views(db, user, [row])[0])


@router.post("/relation-proposals/{proposal_id}/reject", response_model=RelationProposalOut)
def reject_relation_proposal(
    proposal_id: uuid.UUID,
    payload: RelationProposalDecisionRequest | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalOut:
    """**거절** — 까닭을 남긴다. 같은 제안이 다시 오면 만들지 않고 이 까닭을 돌려준다."""
    row = proposals.get(db, user, proposal_id)
    proposals.reject(db, user, row, note=payload.note if payload else "")
    proposal_review.record_elsewhere(db, user, row, accepted=False)
    db.commit()
    return _proposal_out(proposals.views(db, user, [row])[0])


@router.post(
    "/relation-proposals/{proposal_id}/reopen", response_model=RelationProposalReopenOut
)
def reopen_relation_proposal(
    proposal_id: uuid.UUID,
    apply: bool = Query(default=True, description="거짓이면 무엇이 되나만"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalReopenOut:
    """확정 · 거절을 **되돌려 다시 연다** — 확정이면 그 선을 해제한다(확정 뒤 선이 수정됐으면
    건너뛰고 말한다)."""
    row = proposals.get(db, user, proposal_id)
    done, message = proposals.reopen(db, user, row, apply=apply)
    if apply and done:
        db.commit()
    else:
        db.rollback()
    row = proposals.get(db, user, proposal_id)
    return RelationProposalReopenOut(
        reopened=done and apply,
        message=message,
        proposal=_proposal_out(proposals.views(db, user, [row])[0]),
    )


@router.delete("/relation-proposals/{proposal_id}", status_code=204)
def withdraw_relation_proposal(
    proposal_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """**철회** — 제안한 사람이 열린 제안을 지운다(시스템 관리자도)."""
    row = proposals.get(db, user, proposal_id)
    proposals.withdraw(db, user, row)
    db.commit()


# --- 트리 -------------------------------------------------------------------


@router.get("/{type_slug}/summary", response_model=SummaryOut)
def summary(
    type_slug: str,
    request: Request,
    group_by: str = Query(
        default="status", description="기준 — status·workspace·created_year·properties.<칸>"
    ),
    split_by: str | None = Query(
        default=None, description="세부 기준 — 같은 규칙. 주면 계열이 여럿이 된다"
    ),
    metric: str = Query(default="count", description="count·sum·avg·min·max"),
    order: str | None = Query(
        default=None,
        description=(
            "desc(큰 값부터)·asc(작은 값부터)·key(키 순 — 날짜는 시간순, "
            "최근 기간부터 자른다). 안 주면 날짜 축은 key, 나머지는 desc"
        ),
    ),
    metric_field: str | None = Query(default=None, description="합·평균을 낼 숫자 칸"),
    grain: str | None = Query(
        default=None, description="날짜 축의 기간 단위 — day·week·month·quarter·year(기본)"
    ),
    min_value: float | None = Query(default=None, description=summary_service.MIN_VALUE),
    max_value: float | None = Query(default=None, description=summary_service.MAX_VALUE),
    limit: int = Query(
        default=summary_service.MAX_BUCKETS,
        ge=1,
        le=summary_service.MAX_BUCKET_PAGE,
        description="막대를 몇 개까지(쪽) — 기본 30, 쪽으로 넘길 때 500 까지",
    ),
    offset: int = Query(
        default=0,
        ge=0,
        le=summary_service.MAX_OFFSET,
        description=(
            "몇 번째 막대부터(0 부터) — 날짜 축 시간순은 최근에서 몇 기간 앞부터. "
            "다음 쪽은 응답의 `next_offset`"
        ),
    ),
    split_limit: int = Query(
        default=summary_service.MAX_SPLITS,
        ge=1,
        le=summary_service.MAX_SPLIT_PAGE,
        description=(
            "세부 기준 값을 몇 개까지(쪽) — 기본 12(화면은 12 까지), API 토큰은 200 까지. "
            "이 쪽에 "
            "없는 값은 막대마다 「그 밖에」(`other_part`)로 묶인다(ADR 0079)"
        ),
    ),
    split_offset: int = Query(
        default=0,
        ge=0,
        le=summary_service.MAX_OFFSET,
        description="몇 번째 세부 기준 값부터(0 부터)",
    ),
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SummaryOut:
    """통계 — **목록과 같은 거르기 위에서 센다.**

    거르기는 목록과 똑같이 온다(`?p.<칸>=`, `?f.<칸>.<연산>=`, q·status·year·under).
    따로 세면 「목록에는 12건인데 묶어 보면 15건」 이 되고, 그때 어느 쪽이 맞는지
    아무도 모른다.

    투영(system) 타입은 행이 없어 못 센다 — 원 표에 물어야 하는 일이고, 그 표의 축을
    이 틀은 모른다.

    `link` 는 같은 거르기로 통계를 펼쳐 연 목록 화면 주소다(`listlinks`).
    """
    readguard.take(db, readguard.read_slots(request), "목록 · 통계 읽기")
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, split_by, metric_field)
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 47),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 세지 않습니다.",
        )
    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
    )
    summary_service.check_grain(grain)
    found = summary_service.summarize(
        db,
        scope,
        stmt,
        group_by=group_by,
        split_by=split_by,
        metric=metric,
        metric_field=metric_field,
        order=order,
        grain=grain,
        viewer=user,
        at=edges.at(as_of),
        min_value=min_value,
        max_value=max_value,
        limit=limit,
        offset=offset,
        # 화면은 그림이라 12 까지(색 여덟을 돌려 쓴다), API 토큰은 표로 받으므로 200 까지.
        split_limit=(
            split_limit
            if is_machine(request)
            else min(split_limit, summary_service.MAX_SPLITS)
        ),
        split_offset=split_offset,
    )
    defs = scope.defs
    # 같은 조건의 화면 — 답을 받은 AI 가 사람에게 내밀어, 눌러서 같은 통계를 확인하게 한다.
    link, link_missing = listlinks.list_link(
        scope.slug,
        request.query_params.multi_items(),
        interface=scope.is_interface,
        summary=True,
        defs=defs,
    )
    return SummaryOut(
        group_field=found.group_field,
        group_label=found.group_label,
        order=found.order,
        grain=found.grain,
        split_field=found.split_field,
        split_label=found.split_label,
        splits=found.splits,
        other_splits=found.other_splits,
        split_total=found.split_total,
        split_offset=found.split_offset,
        metric=found.metric,
        metric_field=found.metric_field,
        metric_label=found.metric_label,
        total=found.total,
        buckets=[
            BucketOut(
                key=one.key,
                label=one.label,
                count=one.count,
                value=one.value,
                range=(
                    RangeOut(gte=one.range[0], lt=one.range[1])
                    if one.range is not None
                    else None
                ),
                drill=(
                    DrillOut(field=one.drill[0], op=one.drill[1])
                    if one.drill is not None
                    else None
                ),
                parts=[
                    PartOut(key=part.key, label=part.label, count=part.count, value=part.value)
                    for part in one.parts
                ],
                other_part=(
                    PartOut(
                        key=None,
                        label=one.other_part.label,
                        count=one.other_part.count,
                        value=one.other_part.value,
                    )
                    if one.other_part is not None
                    else None
                ),
            )
            for one in found.buckets
        ],
        other_groups=found.other_groups,
        other_count=found.other_count,
        later_groups=found.later_groups,
        later_count=found.later_count,
        later_from=found.later_from,
        recent=found.recent,
        next_offset=found.next_offset,
        chart_hint=found.chart_hint,
        offset=found.offset,
        groups=found.groups,
        below_groups=found.below_groups,
        below_count=found.below_count,
        overlap=found.group_multi or found.split_multi,
        group_options=[
            GroupOptionOut(
                field=one.field,
                label=one.label,
                kind=one.kind,
                multi=one.multi,
                heading=one.heading,
            )
            for one in summary_service.group_options(scope, defs, paths.Resolver(db, scope))
        ],
        metric_options=[
            GroupOptionOut(field=one.field, label=one.label, kind=one.kind)
            for one in summary_service.metric_options(defs)
        ],
        link=link,
        link_missing=link_missing,
        freshness=_freshness(db, _asked_types(request, scope)),
        **_scope_tag(_asked_types(request, scope)),
    )


# --- 전수 집계(ADR 0079) -------------------------------------------------------------


def _census_plan(
    db: Session,
    user: User,
    scope: Scope,
    request: Request,
    *,
    group_by: str,
    metric: str,
    metric_field: str | None,
    order: str,
    grain: str | None,
    q: str | None,
    status: str | None,
    under: uuid.UUID | None,
    deep: bool,
    year: int | None,
    as_of: date | None,
    cap: bool = True,
) -> census_service.Plan:
    """전수 집계의 질의 — 통계와 **같은 거르기 · 같은 기준**(따로 적으면 「통계는 12 인데 전수
    집계는 15」 가 된다)."""
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 47),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 세지 않습니다.",
        )
    summary_service.check_grain(grain)
    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
        cap=cap,
    )
    return census_service.Plan(
        db,
        scope,
        stmt,
        group_by=group_by,
        metric=metric,
        metric_field=metric_field,
        order=order,
        grain=grain,
        viewer=user,
        at=edges.at(as_of),
    )


def _census_query(request: Request) -> dict[str, list[str]]:
    """작업에 적어 둘 쿼리 — 목록 · 통계와 같은 문자열(내보내기와 같은 길). 기준일은 맡긴 날로
    박는다(ADR 0039 — 워커가 자정을 넘겨 돌면 「오늘」 이 밀린다)."""
    query: dict[str, list[str]] = {}
    for key, value in request.query_params.multi_items():
        query.setdefault(key, []).append(value)
    query.setdefault("as_of", [edges.today().isoformat()])
    return query


def _census_job(db: Session, user: User, scope: Scope, request: Request) -> JobOut:
    job = jobs_routes.submit(
        db,
        user,
        kind="objects_census",
        params={"type_slug": scope.slug, "query": _census_query(request)},
        upload=None,
        workspace_slug=None,
    )
    return jobs_routes._out(db, job)


@router.get("/{type_slug}/census", response_model=CensusOut)
def census(
    type_slug: str,
    request: Request,
    group_by: str = Query(
        description="기준 — 통계와 같다(status · workspace · properties.<칸> · 주소)"
    ),
    metric: str = Query(default="count", description="count · sum · avg · min · max"),
    metric_field: str | None = Query(default=None, description="합 · 평균을 낼 숫자 칸"),
    order: str = Query(default="desc", description="desc · asc · key(키 순 — 날짜는 시간순)"),
    grain: str | None = Query(default=None, description="날짜 축의 기간 단위"),
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CensusOut:
    """**전수 집계**(ADR 0079) — 묶음을 30개에서 접거나 500개로 자르지 않고 전부, 묶음 합이
    전체(`total`)와 같은지의 검증값(`check`)과 함께.

    거르기 · 기준은 통계와 같다. 묶음이 5,000개 이하면 `rows` 가 전부다(`complete`). 넘으면 수
    · 검증값만 오고 작업(`job`)이 전부를 만든다 — 끝나면 `GET
    .../census/rows?cursor=<next_cursor>` 로 받는다. 이 요청 자체가 시간 상한(504)에 걸리면
    `POST .../census/job` 으로 처음부터 작업으로 돌린다."""
    readguard.take(db, readguard.read_slots(request), "목록 · 통계 읽기")
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, metric_field)
    plan = _census_plan(
        db,
        user,
        scope,
        request,
        group_by=group_by,
        metric=metric,
        metric_field=metric_field,
        order=order,
        grain=grain,
        q=q,
        status=status,
        under=under,
        deep=deep,
        year=year,
        as_of=as_of,
    )
    found = plan.inline()
    job = None
    next_cursor = None
    if not found.complete:
        job = _census_job(db, user, scope, request)
        next_cursor = census_service.encode_cursor(job.id, 0)
    link, link_missing = listlinks.list_link(
        scope.slug,
        request.query_params.multi_items(),
        interface=scope.is_interface,
        summary=True,
        defs=scope.defs,
    )
    return CensusOut(
        group_field=found.group_field,
        group_label=found.group_label,
        metric=found.metric,
        metric_field=found.metric_field,
        metric_label=found.metric_label,
        order=found.order,
        grain=found.grain,
        total=found.total,
        groups=found.groups,
        check=CensusCheckOut(**found.check.out(found.groups)),
        rows=[CensusRowOut(**one.out()) for one in found.rows],
        complete=found.complete,
        job=job,
        next_cursor=next_cursor,
        link=link,
        link_missing=link_missing,
        freshness=_freshness(db, _asked_types(request, scope)),
        **_scope_tag(_asked_types(request, scope)),
    )


@router.post("/{type_slug}/census/job", response_model=JobOut, status_code=202)
def census_job(
    type_slug: str,
    request: Request,
    group_by: str = Query(description="기준 — 통계와 같다"),
    metric: str = Query(default="count"),
    metric_field: str | None = Query(default=None),
    order: str = Query(default="desc"),
    grain: str | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """전수 집계를 **처음부터 작업으로** — 그 자리의 집계가 시간 상한(504)에 걸리는 큰 물음.
    거르기는 같은 쿼리 문자열로 온다. 끝나면 `GET .../census/rows?cursor=` 로 받는다(첫 커서는
    작업 id 로 만든다 — MCP 의 `objects_census` 가 알아서 한다)."""
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, metric_field)
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 47),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 세지 않습니다.",
        )
    summary_service.check_grain(grain)
    # 기준 · 셈이 틀렸으면 맡기기 전에 422 로(몇 분 뒤 「실패」 가 아니라) — 질의는 세우기만.
    census_service.Plan(
        db,
        scope,
        select(ObjectInstance).where(scope.clause()),
        group_by=group_by,
        metric=metric,
        metric_field=metric_field,
        order=order,
        grain=grain,
        viewer=user,
    )
    return _census_job(db, user, scope, request)


@router.get("/{type_slug}/census/rows", response_model=CensusRowsOut)
def census_rows(
    type_slug: str,
    cursor: str = Query(description="전수 집계 · 앞 쪽이 준 `next_cursor`"),
    limit: int = Query(default=census_service.PAGE_DEFAULT, ge=1, le=census_service.PAGE_MAX),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> CensusRowsOut:
    """작업이 만든 전수 집계를 **커서로 나눠** — 끝나지 않았으면 줄 없이 상태만."""
    job_id, at = census_service.decode_cursor(cursor)
    job = job_services.get_visible(db, user, job_id)
    if job.kind != "objects_census" or (job.params or {}).get("type_slug") != type_slug:
        raise NotFound(code("OBJECTS", 158), "이 타입의 전수 집계 작업이 아닙니다.")
    if job.status != "done" or job.output_file_id is None:
        return CensusRowsOut(job_id=job.id, status=job.status, offset=at)
    head = job.result or {}
    rows, more = census_service.page(db, job.output_file_id, at, limit)
    return CensusRowsOut(
        job_id=job.id,
        status=job.status,
        group_field=str(head.get("group_field") or ""),
        group_label=str(head.get("group_label") or ""),
        metric=str(head.get("metric") or "count"),
        metric_label=str(head.get("metric_label") or ""),
        total=int(head.get("total") or 0),
        groups=int(head.get("groups") or 0),
        check=CensusCheckOut(**head["check"]) if head.get("check") else None,
        offset=at,
        rows=[CensusRowOut(**one) for one in rows],
        next_cursor=census_service.encode_cursor(job.id, at + len(rows)) if more else None,
    )


@router.get("/{type_slug}/points", response_model=PointsOut)
def points(
    type_slug: str,
    request: Request,
    x: str = Query(description="숫자 칸 — properties.<칸>"),
    y: str | None = Query(default=None, description="두 번째 숫자 칸(산점도)"),
    group_by: str | None = Query(default=None, description="상자를 나눌 기준 · 점의 색"),
    grain: str | None = Query(default=None, description="기준이 날짜면 그 기간 단위"),
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> PointsOut:
    """**안 센 값들** — 상자 그림과 산점도가 쓴다.

    집계는 「몇 건인가」 에 답하지만 **분포는 집계로 안 보인다.** 평균이 같은 두 공정이
    전혀 다른 모양일 수 있고, 그 차이가 대개 문제의 자리다.

    거르기는 목록과 똑같이 온다. 값이 없는 행은 빠진다 — 0 으로 채우면 없는 점이
    원점에 모여 그림이 거짓말을 한다.
    """
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, x, y)
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 58),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 못 그립니다.",
        )
    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
    )
    found = summary_service.points(
        db,
        scope,
        stmt,
        x=x,
        y=y,
        group_by=group_by,
        grain=grain,
        viewer=user,
        at=edges.at(as_of),
    )
    defs = scope.defs
    return PointsOut(
        x_label=found.x_label,
        y_label=found.y_label,
        group_label=found.group_label,
        rows=[
            PointOut(id=one.id, label=one.label, group=one.group, x=one.x, y=one.y)
            for one in found.rows
        ],
        total=found.total,
        truncated=found.truncated,
        number_fields=[
            GroupOptionOut(field=one.field, label=one.label, kind=one.kind)
            for one in summary_service.metric_options(defs)
        ],
        group_options=[
            GroupOptionOut(
                field=one.field,
                label=one.label,
                kind=one.kind,
                multi=one.multi,
                heading=one.heading,
            )
            for one in summary_service.group_options(scope, defs, paths.Resolver(db, scope))
        ],
    )


@router.get("/{type_slug}/summary/export")
def summary_export(
    type_slug: str,
    request: Request,
    format: str = Query(default="xlsx", pattern="^(csv|xlsx)$"),
    group_by: str = Query(default="status"),
    split_by: str | None = Query(default=None),
    metric: str = Query(default="count"),
    order: str | None = Query(default=None),
    metric_field: str | None = Query(default=None),
    grain: str | None = Query(default=None),
    min_value: float | None = Query(default=None, description=summary_service.MIN_VALUE),
    max_value: float | None = Query(default=None, description=summary_service.MAX_VALUE),
    limit: int = Query(
        default=summary_service.MAX_BUCKETS, ge=1, le=summary_service.MAX_BUCKET_PAGE
    ),
    offset: int = Query(default=0, ge=0, le=summary_service.MAX_OFFSET),
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """통계 표를 **파일로** — 화면의 그림과 같은 숫자.

    묶어 본 숫자는 결국 보고서로 옮겨진다. 막대를 보고 손으로 옮겨 적으면 그 사이에
    틀리고, 틀린 숫자가 회의에 들어간다. 거르기·축은 `/summary` 와 똑같이 받는다.
    """
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, split_by, metric_field)
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 47),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 세지 않습니다.",
        )
    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
    )
    found = summary_service.summarize(
        db,
        scope,
        stmt,
        group_by=group_by,
        split_by=split_by,
        metric=metric,
        metric_field=metric_field,
        order=order,
        grain=grain,
        viewer=user,
        at=edges.at(as_of),
        min_value=min_value,
        max_value=max_value,
        limit=limit,
        offset=offset,
    )
    header, rows = summary_service.summary_table(found)
    return sheets.file_response(
        header, rows, fmt=format, stem=f"{type_slug}-summary", sheet="통계"
    )


@router.get("/{type_slug}/points/export")
def points_export(
    type_slug: str,
    request: Request,
    format: str = Query(default="xlsx", pattern="^(csv|xlsx)$"),
    x: str = Query(),
    y: str | None = Query(default=None),
    group_by: str | None = Query(default=None),
    grain: str | None = Query(default=None),
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """상자·산점도에 그린 **원값**을 파일로 — 행 하나가 객체 하나.

    그림과 같은 상한(`MAX_POINTS`)을 쓴다. 잘렸으면 파일 맨 끝에 그렇다고 적는다 —
    안 적으면 파일은 「이게 전부」 로 읽힌다.
    """
    scope = _scope(db, type_slug, user)
    _readable_fields(user, scope, group_by, x, y)
    if _projection(scope) is not None:
        raise Conflict(
            code("OBJECTS", 58),
            f"{scope.label}은(는) 다른 표를 비추는 타입이라 여기서 못 그립니다.",
        )
    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
    )
    found = summary_service.points(
        db,
        scope,
        stmt,
        x=x,
        y=y,
        group_by=group_by,
        grain=grain,
        viewer=user,
        at=edges.at(as_of),
    )
    header, rows = summary_service.points_table(found)
    return sheets.file_response(
        header, rows, fmt=format, stem=f"{type_slug}-points", sheet="값"
    )


@router.get("/{type_slug}/fields", response_model=list[FieldOptionOut])
def linked_fields(
    type_slug: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[FieldOptionOut]:
    """**이어진 것 너머의 칸** — 참조 칸이 가리키는 타입의 칸, 관계로 이어진 것과 그 칸.

    조건 고르개가 이 타입 자신의 칸 아래에 제목별로 붙인다. 통계 기준은 `/summary` 의
    `group_options` 에 같은 주소로 실린다. 두 걸음까지 늘어놓는다(「모델 › 과제 › 프로젝트」) —
    같은 관계를 되짚는 걸음은 뺀다. 주소로는 넷까지 받는다.
    """
    scope = _scope(db, type_slug, user)
    if _projection(scope) is not None:
        return []
    return [
        FieldOptionOut(**vars(one))
        for one in paths.Resolver(db, scope).options(for_group=False)
    ]


@router.get("/{type_slug}/tree", response_model=TreeOut)
def object_tree(
    type_slug: str,
    parent: uuid.UUID | None = Query(default=None, description="펼칠 노드. 없으면 뿌리"),
    orphans: bool = Query(default=False, description="어디에도 연결되지 않은 것만"),
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> TreeOut:
    """트리 한 단계.

    **통째로 안 불러온다.** 펼칠 때 그 단계만 읽는다 — 안 그러면 부품 5천 개짜리
    트리에서 첫 화면이 안 뜬다.

    **기준일의 트리다**(ADR 0039) — 그날 유효한 선만 따라간다. 3월에 빠진 부품은 4월 기준의
    트리에서 그 어셈블리 아래에 없고, 다른 곳에도 안 걸렸으면 「어디에도 안 걸린 것」 이 된다.
    """
    object_type = _type(db, type_slug)
    relation, parent_end = _tree_spec(object_type)
    day = edges.at(as_of)
    if relation is None:
        return TreeOut(nodes=[], orphan_count=0)

    if parent is not None:
        ids = graph.child_ids(
            db, relation=relation, parent_id=parent, parent_end=parent_end, at=day
        )
        orphan_count = 0
    else:
        # 뿌리 · 외톨이 · 자식 수 모두 **보이는 것만** 센다 — 남의 부서 것까지 세면 「어디에도
        # 안 걸린 것 12」 를 눌러 9개만 나오고, 그 차이가 남의 부서에 무엇이 있는지 말한다.
        parentless = graph.parentless_ids(
            db,
            relation=relation,
            type_id=object_type.id,
            parent_end=parent_end,
            at=day,
            user=user,
        )
        counts = graph.child_counts(
            db,
            relation=relation,
            parent_ids=parentless,
            parent_end=parent_end,
            at=day,
            user=user,
        )
        roots = [one for one in parentless if counts.get(one, 0) > 0]
        orphan_ids = [one for one in parentless if counts.get(one, 0) == 0]
        ids = orphan_ids if orphans else roots
        orphan_count = len(orphan_ids)

    if not ids:
        return TreeOut(nodes=[], orphan_count=orphan_count, as_of=day)

    # **볼 수 있는 것만 준다.** 남의 부서 것은 트리에도 안 나온다. 차례는 타입의 `tree.sort` —
    # 뿌리와 하위가 이 한 질의를 같이 쓴다(없으면 이름순, 끝에 이름 · id).
    order = treeview.spec(object_type.list_view)
    rows = list(
        db.scalars(
            select(ObjectInstance)
            .where(
                ObjectInstance.id.in_(ids),
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
            .order_by(*treeview.order_by(db, object_type, order))
        )
    )
    # 앞머리는 노드마다 제 타입의 것(ADR 0088) — 트리 관계가 다른 타입을 이을 수 있다.
    prefixes = display.prefixes(db, user, rows)
    counts = graph.child_counts(
        db,
        relation=relation,
        parent_ids=[row.id for row in rows],
        parent_end=parent_end,
        at=day,
        user=user,
    )
    return TreeOut(
        nodes=[
            TreeNodeOut(
                id=row.id,
                label=row.label,
                key=row.key,
                status=row.status,
                child_count=counts.get(row.id, 0),
                prefix=prefixes.get(row.id),
                display_label=display.shown(row.label, prefixes.get(row.id)),
            )
            for row in rows
        ],
        orphan_count=orphan_count,
        as_of=day,
    )


def _filtered(
    db: Session,
    user: User,
    target: ObjectType | Scope,
    request: Request,
    *,
    q: str | None,
    status: str | None,
    year: int | None,
    under: uuid.UUID | None = None,
    deep: bool = True,
    omit: str | None = None,
    cap: bool = True,
    as_of: date | None = None,
) -> Any:
    """목록과 내보내기가 **같은 거르기**를 쓴다. 따로 적으면 「화면에는 있는데 파일에는
    없는」 줄이 생기고, 어느 쪽이 맞는지 아무도 모른다.

    `omit` 은 **조건 하나만 빼고** 같은 질의를 세우는 자리다 — 0건일 때 「어느 조건을
    빼면 몇 건인지」 를 말해 주려면 그 조건만 뺀 수를 세야 하고, 그 수를 여기 말고 다른
    데서 세면 진단이 목록과 어긋난다(`resolve.diagnose`).

    인터페이스 목록이면 구현 타입 전부가 범위다(ADR 0006) — `types=a|b` 로 그중 몇 타입만
    본다. 트리는 타입의 것이라 인터페이스에서는 거절한다.

    `as_of`(기준일, ADR 0039)는 「하위 포함」 과 관계 조건이 따라갈 선을 고른다 — 비우면 오늘.
    진단이 그것만 빼 보면(`omit="as_of"`) 오늘로 돌아간다.
    """
    day = edges.at(None if omit == "as_of" else as_of)
    if cap:
        # 화면 · AI 가 기다리는 읽기 — 이 요청의 질의마다 시간 상한(ADR 0031). 작업(내보내기)은
        # `cap=False` 로 부른다: 사람이 기다리지 않고, 2,000만 건 CSV 는 원래 몇 분이다.
        querycap.cap(db)
    scope = scopes.as_scope(db, target).for_viewer(user)
    stmt = select(ObjectInstance).where(
        scope.clause(),
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )
    narrow = request.query_params.get("types")
    if narrow and omit != "types":
        wanted_types = [one for one in narrow.split("|") if one]
        strangers = sorted(set(wanted_types) - set(scope.type_slugs))
        if strangers:
            raise AppError(
                code("OBJECTS", 93),
                f"{scope.label}의 타입이 아닙니다: {', '.join(strangers)}. "
                f"고를 수 있는 것: {', '.join(scope.type_slugs) or '(없음)'}",
                status=422,
            )
        stmt = stmt.where(
            ObjectInstance.type_id.in_(
                [one.id for one in scope.types if one.slug in wanted_types]
            )
        )
    if status and omit != "status":
        stmt = stmt.where(ObjectInstance.status == status)
    if q and omit != "q":
        stmt = apply_search(db, stmt, scope, q)
    if year is not None and omit != "year":
        stmt = apply_year(db, stmt, scope, year)
    if under is not None and omit == "under":
        under = None
    if under is not None:
        # **기본은 「아래 것까지 포함」 이다.** 안 그러면 상위 노드를 눌렀을 때
        # 목록이 비고, 그 빈 목록은 「없다」 로 읽힌다.
        if scope.object_type is None:
            raise Conflict(
                code("OBJECTS", 92),
                f"{scope.label}은(는) 인터페이스라 트리가 없습니다 — 트리는 타입의 것입니다.",
            )
        relation, parent_end = _tree_spec(scope.object_type)
        if relation is None:
            raise Conflict(
                code("OBJECTS", 33),
                f"{scope.label}에는 트리가 정의돼 있지 않습니다. "
                "타입의 「목록 화면」 에서 트리로 사용할 관계를 선택하세요.",
            )
        wanted = [under]
        if deep:
            wanted += graph.descendant_ids(
                db, relation=relation, root_id=under, parent_end=parent_end, at=day
            )
        stmt = stmt.where(ObjectInstance.id.in_(wanted))
    filters = {
        key[2:]: value
        for key, value in request.query_params.items()
        if key.startswith("p.") and key != omit
    }
    # 가려진 칸(열람 제한, ADR 0112)으로 거르면 줄마다 값을 안 보여도 값이 샌다 — 403.
    viewlimits.require_readable(
        user,
        scope.type_ids,
        [*filters, *(one.field for one in conditions.parse(request.query_params))],
    )
    if filters:
        stmt = apply_property_filters(stmt, filters)
    # 조건 거르기 — `f.<칸>.<연산>=<값>`. 조건끼리는 AND(한 칸의 「또는」 은 `in`).
    asked = [
        one
        for index, one in enumerate(conditions.parse(request.query_params))
        if _condition_name(one, index) != omit
    ]
    # 부분 목록(`@<번호>` + `s<번호>.…`) — 다른 목록의 결과를 값으로.
    asked = _with_sublists(db, user, request, asked, as_of=as_of)
    if asked:
        stmt = conditions.apply(
            stmt, scope.defs, asked, paths.Resolver(db, scope, viewer=user, at=day)
        )
    return stmt


def _with_sublists(
    db: Session,
    user: User,
    request: Request,
    asked: list[conditions.Condition],
    *,
    as_of: date | None,
) -> list[conditions.Condition]:
    """조건 값의 `@<번호>` 를 그 부분 목록(`s<번호>.…`)의 id 들로 바꾼다 — 부분 목록은 **같은
    거르기**(이 함수가 부르는 `_filtered`)로 세운다. 보는 사람 · 기준일도 같다."""
    numbers = sublists.wanted(asked)
    if not numbers:
        return asked
    found = sublists.collect(list(request.query_params.multi_items()))
    resolved: dict[int, list[str]] = {}
    for number in sorted(numbers):
        pairs = found.get(number) or []
        inner = QueryParams(pairs)
        slug = inner.get("type")
        if not slug:
            raise sublists.missing_type(number)
        try:
            scope = _scope(db, slug, user)
        except AppError as caught:
            raise InvalidValue(
                code("OBJECTS", 153), f"부분 목록 @{number}: {caught.message}"
            ) from caught
        stmt = _filtered(
            db,
            user,
            scope,
            SimpleNamespace(query_params=inner),  # type: ignore[arg-type]
            q=inner.get("q") or None,
            status=inner.get("status") or None,
            year=None,
            cap=False,
            as_of=as_of,
        )
        ids = list(
            db.scalars(
                stmt.with_only_columns(ObjectInstance.id)
                .order_by(None)
                .limit(sublists.MAX_IDS + 1)
            )
        )
        if len(ids) > sublists.MAX_IDS:
            raise sublists.too_many(number, scope.label)
        resolved[number] = [str(one) for one in ids]
    return sublists.substitute(asked, resolved)


def _condition_name(one: conditions.Condition, index: int) -> str:
    """조건 하나를 가리키는 이름. 같은 칸·같은 연산이 둘일 수 있어 차례를 붙인다. 제외 묶음 ·
    같은 관계 묶음은 **묶음 하나가 한 이름**이다 — 묶음의 조건 하나만 빼면 뜻이 다른 묶음이
    된다."""
    if one.exclude:
        return f"{conditions.EXCLUDE_PREFIX}{one.exclude}"
    if one.edge:
        return f"{conditions.EDGE_PREFIX}{one.edge}"
    return f"f.{one.field}.{one.op}#{index}"


def _filter_parts(
    request: Request,
    *,
    q: str | None,
    status: str | None,
    year: int | None,
    under: uuid.UUID | None,
    as_of: date | None = None,
) -> list[tuple[str, str]]:
    """걸린 거르기 전부 — (이름, 사람이 읽을 설명). 진단이 하나씩 떼어 본다. 기준일은 **오늘이
    아닌 날을 적었을 때만** 거르기다 — 오늘이면 빼 봐도 같다."""
    parts: list[tuple[str, str]] = []
    if request.query_params.get("types"):
        parts.append(("types", f"타입 = {request.query_params['types']}"))
    if q:
        parts.append(("q", f"검색어 「{q}」"))
    if status:
        parts.append(("status", f"상태 = {status}"))
    if year is not None:
        parts.append(("year", f"연도 = {year}"))
    if under is not None:
        parts.append(("under", "트리에서 고른 가지 아래"))
    if as_of is not None and as_of != edges.today():
        parts.append(("as_of", f"기준일 = {as_of.isoformat()}(그날 유효한 관계만)"))
    for key, value in request.query_params.items():
        if key.startswith("p."):
            parts.append((key, f"{key[2:]} = {value}"))
    groups: dict[str, list[str]] = {}
    for index, one in enumerate(conditions.parse(request.query_params)):
        said = f"{one.field} {one.op} {one.value}"
        if one.exclude or one.edge:
            groups.setdefault(_condition_name(one, index), []).append(said)
        else:
            parts.append((_condition_name(one, index), said))
    for name, said_all in groups.items():
        head = "제외" if name.startswith(conditions.EXCLUDE_PREFIX) else "같은 관계"
        parts.append((name, f"{head}: ({' 그리고 '.join(said_all)})"))
    return parts


# --- 저장된 뷰 ----------------------------------------------------------------


def _view_out(db: Session, user: User, row: SavedView, type_slug: str) -> SavedViewOut:
    owner = db.get(User, row.owner_user_id)
    workspaces = _workspace_slugs(db)
    return SavedViewOut(
        id=row.id,
        type_slug=type_slug,
        name=row.name,
        query=SavedViewQuery.model_validate(row.query or {}),
        owner_user_id=row.owner_user_id,
        owner_label=owner.display_name if owner else "",
        workspace_slug=(
            workspaces[row.workspace_id].slug
            if row.workspace_id and row.workspace_id in workspaces
            else None
        ),
        summary=SavedViewSummary.model_validate(row.summary or {}),
        home_order=row.home_order,
        can_edit=_can_edit_view(db, user, row),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _can_edit_view(db: Session, user: User, row: SavedView) -> bool:
    """내 것은 내가, 부서 것은 그 부서 관리자(또는 시스템 관리자)가."""
    if row.owner_user_id == user.id or user.is_system_admin:
        return True
    if row.workspace_id is None:
        return False
    try:
        require_owner_edit(
            db, user, row.workspace_id, what="뷰", code_value=code("OBJECTS", 80)
        )
    except Exception:
        return False
    return True


def _view(db: Session, user: User, object_type: ObjectType, view_id: uuid.UUID) -> SavedView:
    row = db.get(SavedView, view_id)
    if row is None or row.type_id != object_type.id:
        raise NotFound(code("OBJECTS", 81), "뷰를 찾을 수 없습니다.")
    mine = row.owner_user_id == user.id
    shared_with_me = row.workspace_id is not None and (
        user.is_system_admin or row.workspace_id in set(my_workspace_ids(db, user))
    )
    if not (mine or shared_with_me):
        raise NotFound(code("OBJECTS", 81), "뷰를 찾을 수 없습니다.")
    return row


def _checked_summary(
    db: Session,
    object_type: ObjectType,
    asked: SavedViewSummary | None,
    *,
    user: User,
    query: SavedViewQuery,
    slots: readguard.Slots,
) -> dict[str, Any]:
    """**저장할 때 검사한다.** 안 하면 열었을 때 422 가 나는 뷰가 남고, 그때는 무엇이
    잘못됐는지 화면이 말해 줄 자리가 없다(그림이 안 뜰 뿐이다)."""
    if asked is None or not asked.group_by:
        return {}
    defs = properties_of(db, object_type.id)
    resolver = paths.Resolver(db, object_type)
    grain = asked.grain or None
    summary_service.check_grain(grain)
    summary_service.check_group(defs, asked.group_by, resolver, grain)
    # 안 준 것과 빈 값은 「규칙대로」(ADR 0113) — 통계 응답의 `chart_hint` 와 같은
    # 규칙이다. 날짜 기준을 막대 · 건수 순으로 담으면 홈에 올린 「월별 추이」 가 건수 순
    # 막대로 선다. 화면이 모양을 고르지 않고 저장하면 빈 값이다.
    unset = {
        name
        for name in ("chart", "order")
        if name not in asked.model_fields_set or not getattr(asked, name)
    }
    dated = False
    if unset:
        dated = summary_service.dated_axis(db, object_type, asked.group_by)
        if "chart" in unset:
            asked.chart = "line" if dated else "bar"
        if "order" in unset:
            asked.order = "key" if dated else "desc"
    if asked.order not in summary_service.ORDERS:
        raise Conflict(
            code("OBJECTS", 52),
            f"차례는 {', '.join(summary_service.ORDERS)} 중 하나여야 합니다: {asked.order}",
        )
    if asked.split_by:
        summary_service.check_group(defs, asked.split_by, resolver, grain)
    summary_service.check_metric(defs, asked.metric, asked.metric_field)
    if "chart" in unset and asked.split_by and not dated:
        asked.chart = _hinted_chart(db, user, object_type, asked, query, slots)
    if asked.chart not in summary_service.CHART_KINDS:
        raise Conflict(
            code("OBJECTS", 48),
            f"그림 모양은 {', '.join(summary_service.CHART_KINDS)} 중 "
            f"하나여야 합니다: {asked.chart}",
        )
    return asked.model_dump()


#: 뷰 저장의 그림 모양 셈(`_hinted_chart`) — 질의 하나의 시간 상한(초). 그림 모양은 덤이라
#: 목록 · 통계의 상한(`read_query_seconds`, 60초)까지 기다리지 않고, 넘으면 막대로 담는다.
HINT_QUERY_SECONDS = 5.0


def _hinted_chart(
    db: Session,
    user: User,
    object_type: ObjectType,
    asked: SavedViewSummary,
    query: SavedViewQuery,
    slots: readguard.Slots,
) -> str:
    """세부 기준이 있는 뷰의 「규칙대로」 모양 — 그 뷰의 조건 · 기준으로 한 번 세어
    통계 응답의 `chart_hint` 를 그대로 쓴다: 세부 기준 값이 여덟(돌려 쓰는 색의 수)을
    넘고 막대가 둘 이상이면 `heatmap`, 아니면 `bar`(수 하나 `count` 는 기준이 있는 뷰의
    모양이 아니다 — 통계 패널도 막대로 그린다). 날짜 기준만 보고 막대로 채우던 때는 세부
    기준이 증상 12종인 뷰가 쌓은 막대로 담겨 홈 · 장표에서 같은 색 증상이 생겼다
    (2026-12-19 점검 M2).

    화면은 보던 모양을 보내므로 여기를 지나는 것은 모양을 안 준 API · AI 의 저장이다.
    셀 수 없으면(보는 사람에게 가려진 칸, 시간 상한, 빈자리 없음) 막대로 담는다 — 그림
    모양 때문에 저장을 막지 않는다.

    **저장을 무거운 읽기로 만들지 않는다.** 셈은 통계 한 번(무거운 질의 서넛)이라 기록
    2,000만 건 타입이면 질의마다 통계의 상한(60초)까지 돌 수 있고, AI 가 몰아 저장하면
    그대로 쌓인다(ADR 0048 이 막은 모양). 그래서 통계와 **같은 자리**(`readguard`, ADR 0080
    — 화면 · 토큰이 따로)를 쥐고(다 찼으면 몇 초 기다렸다가 막대), 질의마다
    `HINT_QUERY_SECONDS` 까지만 돈다. 셈은 읽기뿐이라 끝나면 세이브포인트를 **되돌린다** —
    쥔 자리(트랜잭션 잠금)와 짧은 상한(`SET LOCAL`)이 저장의 나머지에 남지 않고, 끊긴 질의
    뒤에도 저장이 이어진다."""
    scope = scopes.as_scope(db, object_type).for_viewer(user)
    ceiling = get_settings().read_query_seconds
    seconds = min(HINT_QUERY_SECONDS, ceiling) if ceiling > 0 else HINT_QUERY_SECONDS

    def counted() -> str:
        # 목록 · 통계와 **같은 거르기**(`_filtered`) 위에 뷰의 조건을 얹는다 — 화면이
        # 그 뷰를 열 때 세는 것과 같은 범위다.
        stmt = _filtered(
            db,
            user,
            scope,
            SimpleNamespace(query_params=QueryParams()),  # type: ignore[arg-type]
            q=query.q or None,
            status=query.status or None,
            year=None,
        )
        if query.conditions:
            stmt = conditions.apply(
                stmt,
                scope.defs,
                [conditions.of(one) for one in query.conditions],
                paths.Resolver(db, scope, viewer=user),
            )
        # `_filtered` 가 건 읽기 상한(`querycap`) 위에 셈만의 짧은 상한.
        db.execute(
            text("SELECT set_config('statement_timeout', :limit, true)"),
            {"limit": f"{max(10, int(seconds * 1000))}ms"},
        )
        return summary_service.summarize(
            db,
            scope,
            stmt,
            group_by=asked.group_by,
            split_by=asked.split_by,
            metric=asked.metric,
            metric_field=None if asked.metric == "count" else asked.metric_field,
            grain=asked.grain or None,
            viewer=user,
        ).chart_hint

    try:
        with db.begin_nested() as nested:
            readguard.take(db, slots, "뷰 저장의 그림 모양 셈")
            hint = counted()
            # 읽기뿐이다 — 되돌려 쥔 자리와 짧은 상한을 함께 푼다(놓아 두면 둘 다 저장의
            # 트랜잭션이 끝날 때까지 남는다).
            nested.rollback()
    except AppError:
        return "bar"
    except DBAPIError as caught:
        if querycap.cancelled(caught) or querycap.temp_exceeded(caught):
            return "bar"
        raise
    return "heatmap" if hint == "heatmap" else "bar"


def _set_home(db: Session, user: User, row: SavedView, *, on_home: bool) -> None:
    """부서 홈에 올리거나 내린다.

    **부서 뷰만 올린다.** 개인 뷰를 부서 홈에 붙이면 같은 화면을 보는 사람마다 다른
    것이 뜨고, 그때 「내 홈에는 왜 그게 없지」 를 아무도 설명하지 못한다.
    """
    if not on_home:
        row.home_order = None
        return
    if row.workspace_id is None:
        raise Conflict(
            code("OBJECTS", 49),
            "부서와 함께 쓰는 뷰만 부서 홈에 올릴 수 있습니다. 먼저 부서 뷰로 저장하세요.",
        )
    require_owner_edit(
        db, user, row.workspace_id, what="부서 홈", code_value=code("OBJECTS", 50)
    )
    if row.home_order is not None:
        return
    # **지표와 같은 줄의 끝** — 홈에는 뷰와 지표가 함께 선다(`objects/home.py`).
    row.home_order = home.next_order(db, row.workspace_id)


def _move_home(db: Session, user: User, row: SavedView, position: int) -> None:
    """홈에서의 자리. **그 부서의 홈 뷰를 통째로 다시 매긴다.**

    두 값만 맞바꾸면 옛 데이터에 같은 자리 값이 여럿일 때 순서가 안 바뀐 것처럼 보인다
    (부서 트리에서 같은 이유로 같은 선택을 했다).
    """
    if row.home_order is None or row.workspace_id is None:
        raise Conflict(code("OBJECTS", 51), "홈에 올라가 있지 않은 뷰입니다.")
    require_owner_edit(
        db, user, row.workspace_id, what="부서 홈", code_value=code("OBJECTS", 50)
    )
    home.place(db, row.workspace_id, row, position)


@router.get("/home", response_model=list[HomeWidgetOut])
def home_widgets(
    workspace: str | None = Query(
        default=None, description="부서 slug. 안 주면 **내 부서 전부**"
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[HomeWidgetOut]:
    """부서 홈에 올라간 뷰들 — **홈은 타입을 모르므로 여기서 다 실어 준다.**

    부서를 안 주면 내가 속한 부서 전부의 것을 준다. 사람은 대개 여러 부서에 속하고,
    그때 「저 부서 홈에 뭐가 있더라」 를 보려고 부서를 갈아 가며 도는 일이 생긴다.

    부서가 함께 보는 자리라 개인 뷰는 안 온다. 그 부서 멤버가 아니면 빈 목록이다 —
    403 이 아니라 빈 목록인 이유는, 남의 부서 홈을 열어 본 것 자체가 흔한 실수라서다.
    """
    mine = set(my_workspace_ids(db, user))
    if workspace:
        target = workspace_by_slug(db, workspace)
        if not user.is_system_admin and target.id not in mine:
            return []
        wanted = [target.id]
    else:
        wanted = list(mine)
    if not wanted:
        return []
    types = {row.id: row for row in db.scalars(select(ObjectType))}
    spaces = sorted(
        db.scalars(select(Workspace).where(Workspace.id.in_(wanted))),
        key=lambda one: one.name,
    )
    # 열람 제한(ADR 0112)으로 그 사람에게 가려진 지표 · 타입의 뷰는 싣지 않는다.
    metrics = {
        row.id: row for row in metric_access.open_to(user, db.scalars(select(MetricDef)))
    }
    limits = viewlimits.limits_of(user)
    out: list[HomeWidgetOut] = []
    for space in spaces:
        # **뷰 · 지표 · 저장한 분석이 한 줄**이다 — 자리 값을 함께 매긴다(`objects/home.py`).
        for row in home.items(db, space.id):
            if isinstance(row, SavedView):
                object_type = types.get(row.type_id)
                if object_type is None or limits.hides_type(object_type.id):
                    continue
                out.append(
                    HomeWidgetOut(
                        kind="view",
                        view=_view_out(db, user, row, object_type.slug),
                        type_label=object_type.label,
                        icon=object_type.icon,
                        workspace_slug=space.slug,
                        workspace_name=space.name,
                    )
                )
                continue
            metric = metrics.get(row.metric_id)
            source = types.get(metric.source_type_id) if metric is not None else None
            if metric is None or source is None:
                continue
            if isinstance(row, MetricSavedAnalysis):
                values = {key: str(value) for key, value in (row.params or {}).items()}
                link, _ = metric_links.screen_link(
                    metric.slug,
                    "analysis",
                    values.items(),
                    recipe=metric_saved.route_of(row.recipe, values),
                )
                out.append(
                    HomeWidgetOut(
                        kind="analysis",
                        analysis=HomeAnalysisOut(
                            id=row.id,
                            metric_slug=metric.slug,
                            metric_label=metric.label,
                            name=row.name,
                            description=row.description,
                            recipe=row.recipe,
                            recipe_label=metric_saved.label_of(row.recipe),
                            params=values,
                            link=link,
                            home_order=row.home_order or 0,
                        ),
                        type_label=source.label,
                        icon=source.icon,
                        workspace_slug=space.slug,
                        workspace_name=space.name,
                    )
                )
                continue
            out.append(
                HomeWidgetOut(
                    kind="metric",
                    metric=HomeMetricOut(
                        id=row.id,
                        metric_slug=metric.slug,
                        metric_label=metric.label,
                        split=row.split,
                        home_order=row.home_order,
                    ),
                    type_label=source.label,
                    icon=source.icon,
                    workspace_slug=space.slug,
                    workspace_name=space.name,
                )
            )
    return out


@router.get("/watching", response_model=list[WatchedOut])
def watching(
    limit: int | None = Query(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[WatchedOut]:
    """내가 지켜보는 것 — **최근 바뀐 것부터.**

    지켜보기를 켜 두고도 그것을 한자리에 모아 볼 곳이 없으면, 사람은 알림이 올 때만
    그것을 떠올린다. 그리고 알림은 읽고 나면 사라진다.
    """
    capped = clamp_limit(limit)
    types = {row.id: row for row in db.scalars(select(ObjectType))}
    rows = db.scalars(
        select(ObjectInstance)
        .join(ObjectWatch, ObjectWatch.object_id == ObjectInstance.id)
        .where(
            ObjectWatch.user_id == user.id,
            ObjectInstance.deleted_at.is_(None),
            # 지켜보기를 켠 뒤에 부서가 바뀌어 못 보게 됐을 수 있다.
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
        .order_by(ObjectInstance.updated_at.desc())
        .limit(capped)
    )
    out: list[WatchedOut] = []
    for row in rows:
        object_type = types.get(row.type_id)
        if object_type is None:
            continue
        out.append(
            WatchedOut(
                id=row.id,
                type_slug=object_type.slug,
                type_label=object_type.label,
                icon=object_type.icon,
                label=row.label,
                key=row.key,
                status=row.status,
                updated_at=row.updated_at,
            )
        )
    return out


@router.get("/{type_slug}/views", response_model=list[SavedViewOut])
def list_views(
    type_slug: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[SavedViewOut]:
    """내 뷰 + 내 부서와 함께 쓰는 뷰. 부서 것이 먼저, 그 안에서는 이름순."""
    object_type = _type(db, type_slug)
    mine = my_workspace_ids(db, user)
    stmt = select(SavedView).where(
        SavedView.type_id == object_type.id,
        or_(
            SavedView.owner_user_id == user.id,
            SavedView.workspace_id.in_(mine) if mine else false(),
            true() if user.is_system_admin else false(),
        ),
    )
    rows = sorted(
        db.scalars(stmt),
        key=lambda one: (one.workspace_id is None, one.name),
    )
    return [_view_out(db, user, one, type_slug) for one in rows]


@router.post("/{type_slug}/views", response_model=SavedViewOut, status_code=201)
def create_view(
    type_slug: str,
    payload: SavedViewWriteRequest,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedViewOut:
    """뷰를 저장한다. 부서와 함께 쓰려면 그 부서의 관리자여야 한다 — 아무나 부서
    뷰를 만들면 목록이 곧 개인 취향으로 가득 찬다."""
    object_type = _type(db, type_slug)
    workspace_id: uuid.UUID | None = None
    if payload.workspace_slug:
        workspace_id = resolve_owner_workspace(
            db, user, payload.workspace_slug, what="뷰", code_value=code("OBJECTS", 82)
        )
    # 조건이 실제로 걸리는지 지금 검사한다 — 저장은 됐는데 열면 422 인 뷰는 아무도 못 고친다.
    conditions.apply(
        select(ObjectInstance),
        properties_of(db, object_type.id),
        [conditions.of(c) for c in payload.query.conditions],
        paths.Resolver(db, object_type),
    )
    row = SavedView(
        type_id=object_type.id,
        name=payload.name.strip(),
        owner_user_id=user.id,
        workspace_id=workspace_id,
        query=payload.query.model_dump(),
        summary=_checked_summary(
            db,
            object_type,
            payload.summary,
            user=user,
            query=payload.query,
            slots=readguard.read_slots(request),
        ),
    )
    db.add(row)
    db.flush()
    if payload.on_home:
        _set_home(db, user, row, on_home=True)
    audit.record(
        db,
        action="object.view.create",
        actor=user,
        target_table="saved_views",
        target_id=row.id,
        target_label=f"{type_slug}:{row.name}",
        workspace_id=workspace_id,
    )
    db.commit()
    db.refresh(row)
    return _view_out(db, user, row, type_slug)


@router.patch("/{type_slug}/views/{view_id}", response_model=SavedViewOut)
def update_view(
    type_slug: str,
    view_id: uuid.UUID,
    payload: SavedViewPatchRequest,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedViewOut:
    object_type = _type(db, type_slug)
    row = _view(db, user, object_type, view_id)
    if not _can_edit_view(db, user, row):
        raise Forbidden(code("OBJECTS", 83), "이 뷰를 고칠 수 없습니다.")
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.query is not None:
        conditions.apply(
            select(ObjectInstance),
            properties_of(db, object_type.id),
            [conditions.of(c) for c in payload.query.conditions],
            paths.Resolver(db, object_type),
        )
        row.query = payload.query.model_dump()
    if payload.summary is not None:
        row.summary = _checked_summary(
            db,
            object_type,
            payload.summary,
            user=user,
            query=SavedViewQuery.model_validate(row.query or {}),
            slots=readguard.read_slots(request),
        )
    if payload.on_home is not None:
        _set_home(db, user, row, on_home=payload.on_home)
    if payload.home_position is not None:
        _move_home(db, user, row, payload.home_position)
    audit.record(
        db,
        action="object.view.update",
        actor=user,
        target_table="saved_views",
        target_id=row.id,
        target_label=f"{type_slug}:{row.name}",
        workspace_id=row.workspace_id,
    )
    db.commit()
    db.refresh(row)
    return _view_out(db, user, row, type_slug)


@router.delete("/{type_slug}/views/{view_id}", status_code=204)
def delete_view(
    type_slug: str,
    view_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """뷰는 진짜로 지운다 — 데이터가 아니라 거르기 조건이라, 남겨 둘 이유가 없다."""
    object_type = _type(db, type_slug)
    row = _view(db, user, object_type, view_id)
    if not _can_edit_view(db, user, row):
        raise Forbidden(code("OBJECTS", 83), "이 뷰를 지울 수 없습니다.")
    audit.record(
        db,
        action="object.view.delete",
        actor=user,
        target_table="saved_views",
        target_id=row.id,
        target_label=f"{type_slug}:{row.name}",
        workspace_id=row.workspace_id,
    )
    db.delete(row)
    db.commit()


# --- 일괄 -------------------------------------------------------------------


def _plan_out(plan: bulk.Plan, applied: bool) -> ImportPlanOut:
    return ImportPlanOut(
        applied=applied,
        rows=[
            ImportRowOut(
                row=one.row,
                action=one.action,
                label=one.label,
                key=one.key,
                object_id=one.object_id,
                changes=one.changes,
                message=one.message,
            )
            for one in plan.rows
        ],
        errors=plan.errors,
        counts=plan.counts,
    )


def _import_objects(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    *,
    workspace_slug: str | None,
    apply: bool,
    aliases_mode: str = "add",
    human_edits: str = "keep",
) -> ImportPlanOut:
    owner_workspace_id = resolve_owner_workspace(
        db, user, workspace_slug, what="객체", code_value=code("OBJECTS", 15)
    )
    if apply:
        plan = bulk.apply_objects(
            db,
            user,
            object_type,
            rows,
            owner_workspace_id=owner_workspace_id,
            aliases_mode=aliases_mode,
            human_edits=human_edits,
        )
        return _plan_out(plan, applied=plan.ok)
    plan = bulk.plan_objects(
        db,
        user,
        object_type,
        rows,
        owner_workspace_id=owner_workspace_id,
        aliases_mode=aliases_mode,
        human_edits=human_edits,
    )
    return _plan_out(plan, applied=False)


def _editable_rows(
    db: Session,
    user: User,
    object_type: ObjectType,
    ids: list[uuid.UUID],
    *,
    lock: bool = False,
) -> list[ObjectInstance]:
    """**볼 수 있는 것만 손댄다.** 목록과 같은 가시성 규칙이다.

    `lock` 이면 그 줄들을 **id 차례로** 잠그고 읽는다 — 적용은 읽은 속성에 한 칸을 병합해
    통째로 쓰므로(`bulkedit.apply_to`), 안 잠그면 그 사이 끝난 한 건 고치기의 다른 칸을
    지운다(`_visible` 과 같은 까닭). 차례를 정하는 것은 두 일괄 수정이 겹친 줄을 서로
    거꾸로 잡아 교착하지 않게."""
    stmt = select(ObjectInstance).where(
        ObjectInstance.id.in_(ids),
        ObjectInstance.type_id == object_type.id,
        ObjectInstance.deleted_at.is_(None),
        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
    )
    if lock:
        stmt = (
            stmt.order_by(ObjectInstance.id)
            .with_for_update(of=ObjectInstance)
            .execution_options(populate_existing=True)
        )
    return list(db.scalars(stmt))


def _record_flows(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[ObjectInstance],
    before_state: dict[uuid.UUID, dict[str, Any]],
    changed: set[uuid.UUID],
    *,
    path: str,
) -> None:
    """일괄 수정 · 그 복원의 상태 흐름 기록(ADR 0121) — 흐름이 없는 타입이면 질의 하나."""
    recorder = flow_services.Recorder(db, object_type.id, path=path, user=user)
    for row in rows:
        if row.id in changed:
            recorder.add(row.id, before_state[row.id].get("properties"), row.properties)
    recorder.flush()


def _bulk_out(
    db: Session,
    user: User,
    object_type: ObjectType,
    planned: bulkedit.EditPlan,
    field: str,
    batch_id: uuid.UUID | None,
) -> BulkEditPlanOut:
    return BulkEditPlanOut(
        applied=planned.applied,
        batch_id=batch_id,
        field=field,
        field_label=planned.field_label,
        rows=[
            BulkEditRow(
                id=one.id,
                label=one.label,
                action=one.action,
                before=one.before,
                after=one.after,
                message=one.message,
                job_path=one.job_path,
            )
            for one in planned.rows
        ],
        counts=planned.counts,
        fields=bulkedit.selectable(
            object_type,
            [
                one
                for one in properties_of(db, object_type.id)
                if one.key not in viewlimits.limits_of(user).masked_keys(object_type.id)
            ],
        ),
    )


@router.post("/{type_slug}/bulk-edit", response_model=BulkEditPlanOut)
def bulk_edit(
    type_slug: str,
    payload: BulkEditRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BulkEditPlanOut:
    """고른 것들의 **한 칸**을 바꾼다 — `apply=false`(기본)면 계획만.

    한 칸씩인 이유: 여러 칸을 동시에 바꾸게 하면 이 화면은 곧 「폼」 이 되고, 그때
    실수 한 번의 크기가 수백 배가 된다.

    못 고치는 것(남의 부서 것)이 섞여 있으면 **조용히 건너뛰지 않고** 행마다 이유를
    적는다 — 건너뛴 것은 「바꿨다」 고 믿은 사람에게 나중에 다른 값으로 나타난다.

    적용하면 `batch_id` 가 온다 — 그것으로 같이 바뀐 것을 한 번에 되돌린다.
    """
    object_type = _type(db, type_slug)
    _not_bulk_editable(object_type)
    managed.require_objects_editable(object_type)
    ids = bulkedit.ids_of(payload.ids)
    if payload.apply and bulkedit.writes_unique(
        object_type, properties_of(db, object_type.id), payload.field
    ):
        # 유일 칸 · 부서를 옮기는(범위가 부서인 타입) 일괄 수정은 **줄을 잠그기 전에** 타입을
        # 혼자 쓰기로 잡는다(`keylock`) — 확인과 쓰기 사이에 같은 값이 끼지 못하게.
        keylock.hold_type(db, object_type)
    # 적용할 때는 잠그고 읽는다 — 계획도 잠근 뒤의 값으로 세워야 「이미 그 값」 이 맞다.
    rows = _editable_rows(db, user, object_type, ids, lock=payload.apply)
    planned = bulkedit.plan(
        db,
        user,
        object_type,
        ids=ids,
        field_name=payload.field,
        value=payload.value,
        rows=rows,
    )
    batch_id: uuid.UUID | None = None
    if payload.apply and planned.ok:
        before_state = {row.id: bulkedit.state_of(row) for row in rows}
        before_raw = {row.id: bulkedit.raw_value(row, payload.field) for row in rows}
        bulkedit.apply_to(
            db,
            user,
            object_type,
            field_name=payload.field,
            value=payload.value,
            rows=rows,
            planned=planned,
        )
        db.flush()
        batch_id = uuid.uuid4()
        changed = {one.id for one in planned.rows if one.action == "change"}
        bulkedit.record(
            db,
            user,
            object_type,
            rows=rows,
            before_state=before_state,
            before_raw=before_raw,
            changed=changed,
            field_name=payload.field,
            field_label=planned.field_label,
            batch_id=batch_id,
            reason=f"일괄 수정 — {planned.field_label}",
        )
        _record_flows(db, user, object_type, rows, before_state, changed, path="bulk_edit")
        db.commit()
        planned.applied = True
    return _bulk_out(db, user, object_type, planned, payload.field, batch_id)


@router.post("/{type_slug}/bulk-edit/{batch_id}/undo", response_model=BulkEditPlanOut)
def bulk_edit_undo(
    type_slug: str,
    batch_id: uuid.UUID,
    payload: BulkUndoRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BulkEditPlanOut:
    """같이 바뀐 것을 **한 번에** 그때 값으로 — `apply=false`(기본)면 계획만.

    한 번에 수백 건을 바꾸는 길이 있는데 되돌리는 길이 한 건씩뿐이면, 실수 한 번은
    사실상 되돌릴 수 없다.

    **그 뒤에 누가 또 고친 행은 덮어쓰지 않는다** — 묶음이 넣은 값이 아직 그대로인
    행만 되돌리고, 나머지는 이유를 적는다. 되돌리기 자체도 새 묶음으로 기록되므로
    그것을 다시 되돌릴 수 있다.
    """
    object_type = _type(db, type_slug)
    _not_bulk_editable(object_type)
    managed.require_objects_editable(object_type)
    entries = bulkedit.batch_entries(db, batch_id)
    if payload.apply:
        # 되돌리기도 유일 칸 값 · 부서를 그때 값으로 다시 쓴다 — **줄을 잠그기 전에** 타입을
        # 혼자 쓰기로 잡는다(`keylock`, 일괄 수정과 같다). 안 잡으면 되살리는 값과 함께 온
        # 만들기가 둘 다 「없다」 를 보고 같은 값이 둘 생겼다(2026-12-06 검토). 지킬 값이 없는
        # 타입은 안 잡는다.
        keylock.hold_type(db, object_type, properties_of(db, object_type.id))
    rows = _editable_rows(
        db,
        user,
        object_type,
        [one.target_id for one in entries if one.target_id],
        lock=payload.apply,
    )
    undo = bulkedit.undo_plan(db, user, object_type, entries=entries, rows=rows)
    planned = undo.plan
    new_batch: uuid.UUID | None = None
    if payload.apply and planned.ok:
        before_state = {row.id: bulkedit.state_of(row) for row in rows}
        before_raw = {row.id: bulkedit.raw_value(row, undo.field_name) for row in rows}
        bulkedit.apply_undo(db, user, object_type, rows=rows, undo=undo)
        db.flush()
        new_batch = uuid.uuid4()
        changed = {one.id for one in planned.rows if one.action == "change"}
        bulkedit.record(
            db,
            user,
            object_type,
            rows=rows,
            before_state=before_state,
            before_raw=before_raw,
            changed=changed,
            field_name=undo.field_name,
            field_label=planned.field_label,
            batch_id=new_batch,
            reason=f"일괄 수정 복원 — {planned.field_label}",
        )
        _record_flows(db, user, object_type, rows, before_state, changed, path="revert")
        db.commit()
        planned.applied = True
    return _bulk_out(db, user, object_type, planned, undo.field_name, new_batch)


@router.post("/{type_slug}/bulk-delete", response_model=BulkDeletePlanOut)
def bulk_delete(
    type_slug: str,
    payload: BulkDeleteRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BulkDeletePlanOut:
    """고른 것들을 지운다 — `apply=false`(기본)면 계획만.

    「속성 변경」 의 짝이다. 고른 것을 한 번에 고칠 수 있는데 지우는 것만 한 건씩 열어야 하면,
    사람은 목록을 앞에 두고 창을 스무 번 연다.

    가리키는 것이 있는 객체는 기본(`block`)으로 **거절하고 몇 개가 걸렸는지 말한다** —
    조용히 지우면 다른 화면의 칸이 빈 채로 남는다. 그래도 지우려면 `detach` 로 부른다.
    한 건씩 지우는 길과 같은 규칙·같은 함수다.
    """
    object_type = _type(db, type_slug)
    _not_system(object_type, "삭제하지")
    managed.require_objects_editable(object_type, what="삭제하지")
    ids = bulkedit.ids_of(payload.ids)
    rows = _editable_rows(db, user, object_type, ids)
    planned = bulkedit.delete_plan(
        db, user, object_type, ids=ids, rows=rows, mode=payload.mode
    )
    if payload.apply and planned.ok:
        bulkedit.apply_delete(db, user, object_type, rows=rows, planned=planned)
        planned.applied = True
    return BulkDeletePlanOut(
        applied=planned.applied,
        mode=planned.mode,
        rows=[
            BulkEditRow(
                id=one.id,
                label=one.label,
                action=one.action,
                before=one.before,
                after=one.after,
                message=one.message,
                job_path=one.job_path,
            )
            for one in planned.rows
        ],
        counts=planned.counts,
    )


def _not_bulk_editable(object_type: ObjectType) -> None:
    if system.is_system(object_type):
        raise Conflict(
            code("OBJECTS", 56),
            f"{object_type.label}은(는) 다른 표를 비추는 타입이라 여기서 못 고칩니다.",
        )


@router.get("/{type_slug}/template")
def object_template(
    type_slug: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """빈 CSV — 헤더가 「무엇을 채워야 하는지」 를 말한다. 받는 사람에게 가려진 칸(열람 제한,
    ADR 0112)의 열은 없다 — 객체 내보내기와 같다."""
    object_type = _type(db, type_slug)
    _not_system(object_type, "일괄 입력하지")
    # 그 열이 있으면 받은 그대로 채워 올린 파일이 「볼 수 없는 칸」 으로 거절됐다
    # (2026-12-19 점검).
    hidden = viewlimits.limits_of(user).masked_keys(object_type.id)
    defs = [one for one in properties_of(db, object_type.id) if one.key not in hidden]
    body = bulk.to_csv(bulk.export_columns(defs), [])
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{type_slug}-template.csv"'},
    )


@router.post("/{type_slug}/export", response_model=JobOut, status_code=202)
def export_objects(
    type_slug: str,
    request: Request,
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """지금 거른 목록 **그대로** 파일로 — 작업이 된다(202). 쪽 상한 없이 전부 — 목록의 상한은
    화면을 위한 것이고, 파일은 그 상한을 넘어서기 위해 있다. 그래서 요청 안에서 만들면 큰
    타입에서 끊긴다. 워커가 만든 파일은 `GET /api/jobs/{id}/download`.

    거르기(`q` · `status` · `year` · `under` · `p.*` · `f.*`)는 목록과 같은 쿼리 문자열로
    온다 — 그대로 적어 두고 워커가 같은 `_filtered` 로 되돌린다.
    """
    object_type = _type(db, type_slug)
    _not_system(object_type, "내보내지")
    query: dict[str, list[str]] = {}
    for key, value in request.query_params.multi_items():
        if key != "format":
            query.setdefault(key, []).append(value)
    if query.get("columns"):
        # 이어진 칸(ADR 0043) — 틀린 주소는 맡기기 전에 422 로(몇 분 뒤 「실패」 가 아니라).
        raw_day = (query.get("as_of") or [""])[0]
        try:
            day = edges.at(date.fromisoformat(raw_day) if raw_day else None)
        except ValueError:
            day = edges.at(None)
        linked.parse(paths.Resolver(db, object_type, viewer=user, at=day), query["columns"])
    # 기준일을 **맡긴 날로 박는다**(ADR 0039) — 워커가 자정을 넘겨 돌면 「오늘」 이 하루
    # 밀린다.
    query.setdefault("as_of", [edges.today().isoformat()])
    job = jobs_routes.submit(
        db,
        user,
        kind="objects_export",
        params={"type_slug": object_type.slug, "format": format, "query": query},
        upload=None,
        workspace_slug=None,
    )
    return jobs_routes._out(db, job)


@router.post("/{type_slug}/import", response_model=JobOut, status_code=202)
def import_objects(
    type_slug: str,
    upload: UploadFile = File(alias="file"),
    workspace_slug: str | None = Form(default=None),
    aliases_mode: str = Form(default="add", pattern="^(add|replace)$"),
    human_edits: str = Form(default="keep", pattern="^(keep|overwrite)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """파일로 넣기 — **작업이 된다**(202). 워커가 계획을 세우고, 사람이 보고,
    `POST /api/jobs/{id}/apply` 로 적용한다. 파일은 한 번만 올린다.

    요청 안에서 처리하던 때는 5,000행 상한이 있었고 계획과 적용에 같은 파일을 두 번 올려야
    했다 — 그 둘을 없애려고 작업으로 옮겼다(`docs/작업-워커-설계.md`).
    """
    object_type = _type(db, type_slug)
    _require_file_name(upload)
    job = jobs_routes.submit(
        db,
        user,
        kind="objects_import",
        params={
            "type_slug": object_type.slug,
            "aliases_mode": aliases_mode,
            "human_edits": human_edits,
        },
        upload=upload,
        workspace_slug=workspace_slug,
    )
    return jobs_routes._out(db, job)


@router.post("/{type_slug}/photos/import", response_model=JobOut, status_code=202)
def import_photos(
    type_slug: str,
    upload: UploadFile = File(alias="file"),
    field: str = Form(max_length=48, description="사진을 붙일 파일 속성의 키"),
    existing: str = Form(
        default="skip",
        pattern="^(skip|replace|add)$",
        description="칸에 이미 사진이 있으면 — skip(건너뜀) · replace(교체) · add(추가)",
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """사진 일괄 업로드 — zip 하나(202, 작업). 워커가 **파일 이름으로 객체를 찾아** 계획을
    세우고(어느 파일이 어느 객체에 · 못 찾음 · 여럿에 맞음 · 이미지 아님 · 너무 큼 · 권한
    없음), 사람이 보고 `POST /api/jobs/{id}/apply` 로 적용한다(`objects/photos.py`).

    타입 · 칸은 **넣는 순간에** 본다 — 몇 분 뒤 「실패」 로 알게 하지 않는다. 객체마다의 권한은
    계획이 본다(그 객체를 고칠 수 있는 사람만 붙는다).
    """
    object_type = _type(db, type_slug)
    photos.require_target(db, object_type, field)
    if not (upload.filename or "").lower().endswith(".zip"):
        raise Conflict(
            code("OBJECTS", 125),
            "zip 파일만 업로드할 수 있습니다 — 사진을 선택한 뒤 「압축(zip) 폴더로 보내기」"
            " 로 묶으세요.",
        )
    job = jobs_routes.submit(
        db,
        user,
        kind="objects_photos",
        params={"type_slug": object_type.slug, "field": field, "existing": existing},
        upload=upload,
        workspace_slug=None,
    )
    return jobs_routes._out(db, job)


def _require_file_name(upload: UploadFile) -> None:
    name = upload.filename or ""
    if not name.lower().endswith((".csv", ".json", ".tsv", ".txt")):
        raise Conflict(code("OBJECTS", 48), "CSV 나 JSON 파일만 받습니다.")


@router.post("/{type_slug}/import-rows", response_model=ImportPlanOut)
def import_object_rows(
    type_slug: str,
    payload: ImportRowsRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ImportPlanOut:
    """JSON 행으로 넣기 — 파일과 같은 규칙. MCP 가 쓴다."""
    object_type = _type(db, type_slug)
    return _import_objects(
        db,
        user,
        object_type,
        payload.rows,
        workspace_slug=payload.workspace_slug,
        apply=payload.apply,
        aliases_mode=payload.aliases_mode,
        human_edits=payload.human_edits,
    )


@router.post("/{type_slug}/relations/export", response_model=JobOut, status_code=202)
def export_relations(
    type_slug: str,
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """이 타입에서 **출발하는** 관계 전부 — `src, relation, dst, evidence_note`. 작업이
    된다."""
    object_type = _type(db, type_slug)
    job = jobs_routes.submit(
        db,
        user,
        kind="relations_export",
        params={"type_slug": object_type.slug, "format": format},
        upload=None,
        workspace_slug=None,
    )
    return jobs_routes._out(db, job)


@router.post("/{type_slug}/relations/import", response_model=JobOut, status_code=202)
def import_relations(
    type_slug: str,
    upload: UploadFile = File(alias="file"),
    relations_mode: str = Form(default="add", pattern="^(add|replace|replace_type)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """관계 파일로 잇기 — 객체 파일과 같이 **작업이 된다.** 부서는 안 묻는다(관계는 양끝의
    것이다) — 고칠 권한은 워커가 행마다 본다."""
    object_type = _type(db, type_slug)
    _require_file_name(upload)
    job = jobs_routes.submit(
        db,
        user,
        kind="relations_import",
        params={"type_slug": object_type.slug, "relations_mode": relations_mode},
        upload=upload,
        workspace_slug=None,
    )
    return jobs_routes._out(db, job)


@router.post("/{type_slug}/relations/import-rows", response_model=ImportPlanOut)
def import_relation_rows(
    type_slug: str,
    payload: ImportRowsRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ImportPlanOut:
    object_type = _type(db, type_slug)
    if payload.apply:
        plan = bulk.apply_relations(
            db, user, object_type, payload.rows, mode=payload.relations_mode
        )
        return _plan_out(plan, applied=plan.ok)
    return _plan_out(
        bulk.plan_relations(db, user, object_type, payload.rows, mode=payload.relations_mode),
        applied=False,
    )


# --- 목록 -------------------------------------------------------------------


@router.get("/{type_slug}", response_model=ObjectPageOut)
def list_objects(
    type_slug: str,
    request: Request,
    background: BackgroundTasks,
    q: str | None = Query(default=None, description="이름·식별자·검색 속성"),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None, description="트리에서 고른 노드"),
    deep: bool = Query(default=True, description="아래 것까지 포함"),
    year: int | None = Query(
        default=None, ge=1900, le=2999, description="그 해에 해당하는 것만"
    ),
    as_of: date | None = Query(default=None, description=AS_OF),
    limit: int | None = Query(
        default=None,
        description="쪽 크기 — 기본 50, 화면(로그인 세션) 200 · API 토큰 2,000 까지(ADR 0079)",
    ),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = Query(
        default=None,
        description=(
            "커서 쪽넘김(ADR 0079) — 처음은 `start`(또는 빈 값), 다음은 응답의 `next_cursor`. "
            "id 차례로 넘기고 전체 수는 첫 쪽에서만 센다. 주면 `offset` 은 안 본다."
        ),
    ),
    columns: list[str] = Query(
        default=[],
        description=(
            "이어진 칸 — 줄마다 그 주소의 값을 `linked` 로 싣는다(조건과 같은 주소: "
            "`out.sku_base.label` · `in.svc_case:model` · `out.bom~qty`). 칸마다 20개까지, "
            "더 있으면 `more`. 10개까지."
        ),
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectPageOut:
    """이 타입의 객체 목록.

    거르기는 `?p.<속성키>=<값>` 으로 온다. `list_view` 가 열·정렬·검색 자리를
    정하고, 안 정해 뒀으면 기본형으로 떨어진다 — **빈 화면이 되지는 않는다.**

    목록 화면의 열에 파일 속성이 있으면 그 칸들(첫 장 · 수)이 `files` 로 함께 온다.
    `columns`(이어진 칸, ADR 0043)를 주면 줄마다 그 주소의 값이 `linked` 로 함께 온다 —
    상대의 값이 필요할 때 줄마다 상세를 다시 읽지 않게.

    `link` 는 같은 조건의 목록 화면 주소다(`listlinks`) — 화면이 주소로 못 받는 인자는
    `link_missing` 에 이름이 적힌다.

    **쪽 넘기기는 둘이다**(ADR 0079): `offset`(화면 — 목록 화면의 정렬대로) · `cursor`(전부
    읽기 — id 차례, 뒤쪽으로 가도 같은 비용, 전체 수는 첫 쪽에서만). 쪽 상한은 화면 세션 200 ·
    API 토큰 2,000 이다.
    """
    # 몰리면 429 · Retry-After(ADR 0080) — 화면과 API 토큰은 자리가 따로다.
    readguard.take(db, readguard.read_slots(request), "목록 · 통계 읽기")
    scope = _scope(db, type_slug, user)
    capped = clamp_limit(limit, request)
    # 이어진 칸 — 목록을 세기 전에 주소를 본다(틀린 주소는 422 로 먼저).
    linked_columns = (
        linked.parse(paths.Resolver(db, scope, viewer=user, at=edges.at(as_of)), columns)
        if columns and _projection(scope) is None
        else []
    )

    projected = _projection(scope)
    if projected is not None:
        if cursor is not None:
            raise AppError(
                code("OBJECTS", 156),
                f"{scope.label}은(는) 다른 표를 비추는 타입이라 커서로 넘기지 않습니다 — "
                "offset 으로 넘기세요.",
                status=422,
            )
        # 행이 없다 — 원 표를 그대로 투영한다. 거르기는 검색어뿐이다(속성이 없으므로).
        refs, total = system.source_of(projected).search(db, user, q, capped, offset)
        now = datetime.now(UTC)
        link, link_missing = listlinks.list_link(
            scope.slug, request.query_params.multi_items(), interface=False, projection=True
        )
        return ObjectPageOut(
            items=[system.projected(ref, projected.slug, now) for ref in refs],
            total=total,
            limit=capped,
            offset=offset,
            link=link,
            link_missing=link_missing,
            **_scope_tag(scope.types),
        )

    stmt = _filtered(
        db,
        user,
        scope,
        request,
        q=q,
        status=status,
        year=year,
        under=under,
        deep=deep,
        as_of=as_of,
    )

    next_cursor: str | None = None
    if cursor is not None:
        # 커서 쪽(ADR 0079) — 전체 수는 첫 쪽에서만 센다. 조건의 지문이 다르면 422.
        made_for = cursors.fingerprint(request.query_params.multi_items())
        at = cursors.decode(cursor, made_for)
        total = at.total if at.total is not None else count_of(db, stmt)
        first = at.after is None
        rows = cursor_rows(db, stmt, total=total, after=at.after, limit=capped)
        found = rows[:capped]
        if len(rows) > capped:
            next_cursor = cursors.encode(found[-1].id, total, at.seen + len(found), made_for)
        offset = at.seen
    else:
        total = count_of(db, stmt)
        first = offset == 0
        found = page_rows(
            db,
            stmt,
            scope.list_view,
            total=total,
            limit=capped,
            offset=offset,
            hidden=scope.hidden,
        )
    if total == 0 and first and q:
        _note_miss(
            background, user, scope, request, q=q, status=status, year=year, under=under
        )
    workspaces = _workspace_slugs(db)
    labels = _ref_labels(db, user, scope.defs, found)
    shown = display.labels(db, user, found)
    names = aliases.of(db, [row.id for row in found])
    # **줄마다 제 타입** — 인터페이스 목록은 여러 타입이 섞인다(링크가 그 타입의 상세로 간다).
    slug_of = {one.id: one.slug for one in scope.types}
    # 같은 조건의 화면 — 답을 받은 AI 가 사람에게 내밀어, 눌러서 같은 목록을 확인하게 한다.
    link, link_missing = listlinks.list_link(
        scope.slug,
        request.query_params.multi_items(),
        interface=scope.is_interface,
        defs=scope.defs,
    )
    return ObjectPageOut(
        items=[
            _out(
                row,
                slug_of.get(row.type_id, scope.slug),
                workspaces,
                labels,
                names.get(row.id),
                shown=shown,
                viewer=user,
            )
            for row in found
        ],
        total=total,
        limit=capped,
        offset=offset,
        files=_file_cells(db, user, scope, found),
        # 낡은 줄만(ADR 0041) — 계보 종류가 없는 설치는 질의도 없다.
        lineage={
            str(one): state
            for one, state in lineage.page_states(db, [row.id for row in found]).items()
        },
        linked_columns=[
            LinkedColumnOut(
                field=one.address, label=one.label, data_type=one.data_type, multi=one.multi
            )
            for one in linked_columns
        ],
        linked=_linked_cells(db, user, linked_columns, found),
        link=link,
        link_missing=link_missing,
        freshness=_freshness(db, _asked_types(request, scope)),
        next_cursor=next_cursor,
        restricted_types=_restricted_types(user, scope),
        **_scope_tag(_asked_types(request, scope)),
    )


def _restricted_types(user: User, scope: Scope) -> list[str]:
    """그 사람에게 타입 규칙(열람 제한, ADR 0112)으로 가려진 범위의 타입 — 0건의 까닭과
    「추가할 수 없음」 을 목록 답이 함께 싣는다. 싣지 않던 때는 가려진 사람의 화면이
    「아직 아무것도 없습니다」 와 「생성」 을 보였고, 그 사람은 빈 타입으로 읽고 만들려다
    403 을 받았다(2026-12-19 점검). 인터페이스를 `types=` 로 좁혀도 구현 타입 전부를 본다
    — 화면이 구현 타입마다 표시를 단다. 규칙은 거르기가 이미 읽어 둔 것이라 질의가 없다."""
    limits = viewlimits.limits_of(user)
    return [one.slug for one in scope.types if limits.hides_type(one.id)]


def _linked_cells(
    db: Session, user: User, columns: list[linked.Column], rows: list[ObjectInstance]
) -> dict[str, dict[str, LinkedCellOut]]:
    """이어진 칸의 값 — 칸마다 쪽 크기만큼의 질의 하나(ADR 0043)."""
    if not columns:
        return {}
    found = linked.cells(db, user, columns, [row.id for row in rows])
    return {
        str(object_id): {
            address: LinkedCellOut(
                values=[
                    LinkedValueOut(value=one.value, label=one.label) for one in cell.values
                ],
                more=cell.more,
            )
            for address, cell in by_address.items()
        }
        for object_id, by_address in found.items()
    }


def _file_cells(
    db: Session, user: User, scope: Scope, rows: list[ObjectInstance]
) -> dict[str, dict[str, FileCellOut]]:
    """목록 화면의 열에 선 파일 속성의 칸들 — 열에 없으면 묻지 않는다(대부분의 목록)."""
    file_keys = {one.key for one in scope.defs if one.data_type == "file"}
    wanted = [
        column.split(".", 1)[1]
        for column in scope.list_view.get("columns") or []
        if isinstance(column, str)
        and column.startswith("properties.")
        and column.split(".", 1)[1] in file_keys
    ]
    cells = object_attachments.file_cells(db, user, [row.id for row in rows], wanted)
    return {
        str(object_id): {
            field: FileCellOut(
                count=cell.count, first=AttachmentBrief.model_validate(cell.first)
            )
            for field, cell in fields.items()
        }
        for object_id, fields in cells.items()
    }


def _note_miss(
    background: BackgroundTasks,
    user: User,
    scope: Scope,
    request: Request,
    *,
    q: str,
    status: str | None,
    year: int | None,
    under: uuid.UUID | None,
) -> None:
    """목록이 검색어로 0건 — **검색어만 걸렸을 때만** 못 찾은 말로 남긴다. 다른 조건이 함께
    걸렸으면 0건의 까닭이 그 조건일 수 있다(그것은 진단의 몫이다)."""
    parts = _filter_parts(request, q=q, status=status, year=year, under=under)
    if [name for name, _label in parts] == ["q"]:
        misses.note(background, user, scope.slug, q, "list")


# --- 해소 · 진단 --------------------------------------------------------------


@router.get("/{type_slug}/resolve", response_model=ResolveOut)
def resolve_name(
    type_slug: str,
    background: BackgroundTasks,
    name: str = Query(description="이름·식별자·별칭 — 하나로 정해지는지 본다"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResolveOut:
    """이름 하나가 **어느 객체인지 정해지는가.**

    목록이 아니라 판정을 준다 — `exact` 면 그 id 로 쓰고, `candidates` 면 쓰지 말고
    사람에게 묻고, `none` 이면 없다. 이름으로 참조를 걸거나 관계를 잇기 **전에** 여기를
    거치라고 두는 자리다(`resolve` 모듈의 설명).
    """
    scope = _scope(db, type_slug, user)
    found = resolve.by_name(db, user, scope, name)
    if found.match == "none" and _projection(scope) is None:
        # **못 찾은 말은 별칭 후보로 남는다** — 응답 뒤에, 실패해도 이 답과 무관하게(`misses`).
        misses.note(background, user, scope.slug, name, "resolve")
    return ResolveOut.model_validate(found)


@router.post("/{type_slug}/resolve-many", response_model=ResolveManyOut)
def resolve_names(
    type_slug: str,
    payload: ResolveManyIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResolveManyOut:
    """이름 여럿을 **한 번에** 푼다 — 정제 도구가 파일 하나의 끝점을 미리 맞춰 보는 자리.

    한 줄에 한 번 물으면 이천 줄짜리 파일에 왕복이 이천 번이다(실측으로 그것이 가장 느린
    구간이었다). 판정 규칙은 `GET …/resolve` 와 **같다** — 한 벌로 두어야 「낱개로는 되는데
    묶음으로는 안 되는」 상태가 안 생긴다.

    답은 **보낸 차례대로** 오고 줄마다 물은 이름(`name`)이 붙는다 — 차례로만 맞추면 중간에
    빈 이름 하나가 섞였을 때 전부 한 칸씩 어긋난다.
    """
    scope = _scope(db, type_slug, user)
    items = [
        ResolveOneOut(
            name=one, **resolve.by_name(db, user, scope, one, near=payload.near).__dict__
        )
        for one in payload.names
    ]
    counts: dict[str, int] = {"exact": 0, "candidates": 0, "none": 0}
    for one in items:
        counts[one.match] = counts.get(one.match, 0) + 1
    return ResolveManyOut(items=items, counts=counts)


@router.get("/{type_slug}/diagnose", response_model=DiagnosisOut)
def diagnose_list(
    type_slug: str,
    request: Request,
    q: str | None = Query(default=None),
    status: str | None = Query(default=None),
    under: uuid.UUID | None = Query(default=None),
    deep: bool = Query(default=True),
    year: int | None = Query(default=None, ge=1900, le=2999),
    as_of: date | None = Query(default=None, description=AS_OF),
    mode: Literal["auto", "full", "light"] = Query(
        default="auto",
        description=(
            "full(조건마다 빼고 다시 센다) · light(다시 세지 않는다 — 계수표와 「있나」 만) · "
            "auto(타입이 DIAGNOSE_FULL_MAX_ROWS 를 넘으면 light, ADR 0081)"
        ),
    ),
    total: int | None = Query(
        default=None,
        ge=0,
        description="목록이 방금 센 수 — 주면 다시 세지 않는다(MCP 가 0건 목록 뒤에 넘긴다)",
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DiagnosisOut:
    """목록이 0건일 때 **왜 0건인지.** 목록과 **같은 조건**을 그대로 넘긴다.

    「없다」 와 「안 보인다」 와 「조건이 좁다」 를 가른다. 조건 때문이면 어느 조건을
    빼면 몇 건인지, 그리고 그 중 **값이 비어 있어서** 빠진 것이 몇 건인지까지 말한다.
    """
    readguard.take(db, readguard.read_slots(request), "목록 · 통계 읽기")
    scope = _scope(db, type_slug, user)

    def build(omit: str | None) -> Any:
        return _filtered(
            db,
            user,
            scope,
            request,
            q=q,
            status=status,
            year=year,
            under=under,
            deep=deep,
            omit=omit,
            as_of=as_of,
        )

    defs = scope.defs

    def unknown(name: str) -> int | None:
        """그 조건이 거는 칸에 **값이 없어서** 빠진 수. 셀 수 없으면 None.

        `empty` 로 세지 않고 「`notempty` 가 아닌 것」 으로 센다. 다른 타입의 칸
        (`ref.vendor.country`)은 **이어진 것이 아예 없는 객체**가 `empty` 에도 안
        걸리기 때문이다 — 그것까지 「값 있음」 으로 치면 「아무도 안 채웠다」 를
        놓친다.
        """
        if name.startswith("p."):
            field = name[2:]
        elif name.startswith("f."):
            field = name[2:].rsplit("#", 1)[0].rsplit(".", 1)[0]
        else:
            return None
        try:
            rest = build(name)
            known = conditions.apply(
                rest,
                defs,
                [conditions.Condition(field=field, op="notempty", value="")],
                paths.Resolver(db, scope, viewer=user, at=edges.at(as_of)),
            )
            return max(count_of(db, rest) - count_of(db, known), 0)
        except AppError:
            return None

    projected = _projection(scope)
    # 큰 타입은 가벼운 진단(ADR 0081) — 2,000만 건에서 조건마다 다시 세면 0건 하나에 세기가 열
    # 번 남짓이다. 크기는 계수표로 본다(ADR 0038 — 세지 않는다).
    type_rows = sum(typecounts.counts(db).get(one.id, 0) for one in scope.types)
    light = projected is None and (
        mode == "light"
        or (mode == "auto" and type_rows > get_settings().diagnose_full_max_rows)
    )
    if total is None:
        total = (
            system.source_of(projected).search(db, user, q, 1, 0)[1]
            if projected is not None
            else count_of(db, build(None))
        )
    # 고를 값 칸에 고를 값 밖의 값을 건 조건 — 제외 · 같은 관계 묶음 안의 것은 묶음째 본다.
    checks = [
        (key, key[2:], "eq", [value])
        for key, value in request.query_params.items()
        if key.startswith("p.")
    ] + [
        (
            _condition_name(one, index),
            one.field,
            one.op,
            conditions.split_values(one.value) if one.op == "in" else [one.value],
        )
        for index, one in enumerate(conditions.parse(request.query_params))
    ]
    found = resolve.diagnose(
        db,
        user,
        scope,
        total=total,
        parts=_filter_parts(request, q=q, status=status, year=year, under=under, as_of=as_of),
        without=build,
        unknown=unknown,
        count=lambda stmt: count_of(db, stmt),
        values=resolve.value_misses(defs, checks),
        light=light,
        type_rows=type_rows,
    )
    return DiagnosisOut.model_validate(found)


# --- 하나 -------------------------------------------------------------------


def _profile_type(db: Session, slug: str, object_id: uuid.UUID) -> ObjectType:
    """상세의 타입 — 인터페이스 slug 로 열었으면 **그 객체의 실제 타입**(구현 타입이어야 한다).
    인터페이스 목록 · 참조가 객체를 인터페이스로 가리킬 수 있어서다(응답의 `type_slug` 가
    실제 타입을 말한다)."""
    found = scopes.find(db, slug)
    if found is None:
        _type_not_found(db, slug)
    if found.object_type is not None:
        return found.object_type
    row = db.get(ObjectInstance, object_id)
    kind = found.type_of(row.type_id) if row is not None else None
    if kind is None:
        raise NotFound(code("OBJECTS", 11), "객체를 찾을 수 없습니다.")
    return kind


def _slug_spans(
    db: Session, object_type: ObjectType
) -> list[tuple[str, int | None, int | None]]:
    """이 타입이 지녀 온 slug 와 그 동안 — (slug, 이 감사 차례 뒤부터, 이 차례 앞까지). slug
    변경(ADR 0093)의 감사 기록(`ontology.type.rename`)을 그 타입의 id 로 읽어 나눈다. 동안을
    함께 보는 것은 slug 를 바꾼 뒤 다른 타입이 그 slug 를 다시 쓸 수 있어서다 — 옮기기 기록의
    원 타입은 그때의 slug 로만 적혀 있어, 바꾼 뒤에 옛 slug 로 적힌 옮기기는 이 타입의 것이
    아니다.

    때(`created_at`)가 아니라 **감사의 차례(`seq`)** 로 가른다 — 개발 PC(WSL)의 시계가 1초쯤
    뒤로 뛰어, 나중에 만든 타입의 때가 먼저 한 옮기기보다 앞섰다(2026-11-27 시험에서 실측).
    맨 앞은 열어 둔다 — 같은 slug 를 쓰던 지운 타입의 옮기기라도, 그 주소는 옮기기 전의
    주소다."""
    spans: list[tuple[str, int | None, int | None]] = []
    after: int | None = None
    for seq, old in db.execute(
        select(AuditEntry.seq, AuditEntry.changes["from"].astext)
        .where(
            AuditEntry.action == "ontology.type.rename",
            AuditEntry.target_id == object_type.id,
        )
        .order_by(AuditEntry.seq)
    ):
        if old:
            spans.append((old, after, seq))
        after = seq
    spans.append((object_type.slug, after, None))
    return spans


def _moved_along(db: Session, origin: ObjectType, current: ObjectType, hops: int = 6) -> bool:
    """`origin` 타입에서 옮기기(`ontology.type.move`)를 따라가면 `current` 에 닿나 — A → B → C
    로 두 번 옮긴 객체의 A 주소도 C 로 안내한다(전에는 마지막 한 단계만 봤다).

    **타입의 id 로 따라간다** — 옮기기 기록의 대상은 `target_id`(타입 id)로, 원 타입은 그때의
    slug(`target_label` 의 「<원> → 」)를 그 타입의 slug 이력(`_slug_spans`)에 맞춰 찾는다.
    전에는 slug 글자로만 이어서, 옮긴 뒤 대상 · 원 타입의 slug 를 바꾸면(ADR 0093) 옛 주소가
    안내 없이 404 로 끝났다(2026-11-27 점검). 지운 타입(중간 단계)은 기록의 slug 로만
    잇는다."""
    reached = {origin.id}
    frontier: list[tuple[uuid.UUID, str]] = [(origin.id, origin.slug)]
    for _hop in range(hops):
        if not frontier:
            break
        kinds = {
            row.id: row
            for row in db.scalars(
                select(ObjectType).where(ObjectType.id.in_([one for one, _ in frontier]))
            )
        }
        clauses = []
        for type_id, slug in frontier:
            spans = (
                _slug_spans(db, kinds[type_id]) if type_id in kinds else [(slug, None, None)]
            )
            for name, after, before in spans:
                parts = [AuditEntry.target_label.startswith(f"{name} → ", autoescape=True)]
                if after is not None:
                    parts.append(AuditEntry.seq > after)
                if before is not None:
                    parts.append(AuditEntry.seq < before)
                clauses.append(and_(*parts))
        following: dict[uuid.UUID, str] = {}
        for target_id, label in db.execute(
            select(AuditEntry.target_id, AuditEntry.target_label).where(
                AuditEntry.action == "ontology.type.move", or_(*clauses)
            )
        ):
            if target_id is not None and target_id not in reached:
                following[target_id] = (label or "").partition(" → ")[2]
        if current.id in following:
            return True
        reached |= set(following)
        frontier = list(following.items())
    return False


def _raise_if_deleted(
    db: Session, user: User, object_type: ObjectType, object_id: uuid.UUID
) -> None:
    """**지운 객체의 주소**면 「없다」 대신 지웠다는 것 · 언제 · 되살릴 수 있나를
    말한다(OBJECTS-0167, ADR 0106) — 문서 속 링크 · 이력 · 알림이 지운 객체를 가리키는 일이
    흔하고, 「없다」 로 읽으면 사람은 같은 것을 새로 만든다. 보이는 것만 말한다(이름을
    싣는다)."""
    row = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.deleted_at.is_not(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if row is None or row.deleted_at is None:
        return
    blocked = undelete.why_blocked(object_type, row, access.Editor(db, user))
    raise NotFound(
        code("OBJECTS", 167),
        f"{row.label}은(는) 삭제된 객체입니다.",
        details={
            "deleted_at": row.deleted_at.isoformat(),
            "label": row.label,
            "can_undelete": blocked is None,
            "blocked": blocked,
        },
    ) from None


def _raise_if_moved(
    db: Session, user: User, object_type: ObjectType, object_id: uuid.UUID
) -> None:
    """**다른 타입으로 옮긴 객체의 옛 주소**(ADR 0094)면 어디로 갔는지 말한다 — 즐겨찾기 ·
    알림 · 붙여 둔 링크가 404 로 끝나지 않게. 옮긴 일이 있는 타입만(감사 기록) — 타입을 잘못
    적은 주소까지 넘기지 않는다. 옮긴 뒤 병합됐으면 이긴 쪽으로. 보이는 것만 말한다."""
    here = db.execute(
        select(ObjectInstance, ObjectType)
        .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
        .where(
            ObjectInstance.id == object_id,
            ObjectInstance.type_id != object_type.id,
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    ).first()
    if here is None:
        return
    row, here_type = here
    slug = here_type.slug
    if not _moved_along(db, object_type, here_type):
        return
    target_id = row.id
    if row.deleted_at is not None:
        winner = (
            db.scalar(
                select(ObjectInstance).where(
                    ObjectInstance.id == row.merged_into_id,
                    ObjectInstance.deleted_at.is_(None),
                    visible_owner_clause(user, ObjectInstance.owner_workspace_id),
                )
            )
            if row.merged_into_id is not None
            else None
        )
        if winner is None:
            return
        target_id = winner.id
    raise NotFound(
        code("OBJECTS", 160),
        f"이 객체는 타입 「{slug}」 로 옮겨졌습니다(주소 /o/{slug}/{target_id}).",
        details={"moved_to": slug, "object_id": str(target_id)},
    ) from None


@router.get("/{type_slug}/{object_id}", response_model=ObjectProfileOut)
def object_profile(
    type_slug: str,
    object_id: uuid.UUID,
    as_of: date | None = Query(
        default=None, description="관련 객체의 기준일 — 그날 유효한 관계만. 비우면 오늘"
    ),
    all_periods: bool = Query(
        default=False,
        description=(
            "지난 관계 · 예정 관계까지 모두(유효 기간이 끝났거나 아직 시작 안 한 관계)"
        ),
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectProfileOut:
    object_type = _profile_type(db, type_slug, object_id)
    if system.is_system(object_type):
        ref = system.find(db, object_type, object_id)
        if ref is None:
            raise NotFound(code("OBJECTS", 11), "객체를 찾을 수 없습니다.")
        return ObjectProfileOut(
            object=system.projected(ref, object_type.slug, datetime.now(UTC)),
            type_label=object_type.label,
            properties_schema=[],
            attachments=[],
            related=_related_links(db, user, object_id),
            # 원 표의 화면에서 고친다. 관계도 객체 쪽 끝에서 맺는다.
            can_edit=False,
            # 행이 없으니 지켜볼 것도 없다 — 그 표의 화면이 알릴 일이다.
            watching=False,
        )
    try:
        row = _visible(db, user, object_type, object_id)
    except NotFound:
        # 합쳐져서 지워진 것이면 **어디로 갔는지 말한다** — 옛 링크가 새 것으로 간다. 지는
        # 쪽도 **보이는 것이어야** 한다 — 메시지가 그 이름을 싣는다(남의 부서 것이면 샌다).
        merged = db.scalar(
            select(ObjectInstance).where(
                ObjectInstance.id == object_id,
                ObjectInstance.type_id == object_type.id,
                ObjectInstance.merged_into_id.is_not(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
        if merged is not None and merged.merged_into_id is not None:
            target = db.scalar(
                select(ObjectInstance).where(
                    ObjectInstance.id == merged.merged_into_id,
                    ObjectInstance.deleted_at.is_(None),
                    visible_owner_clause(user, ObjectInstance.owner_workspace_id),
                )
            )
            if target is not None:
                raise NotFound(
                    code("OBJECTS", 54),
                    f"{merged.label}은(는) {target.label}에 합쳐졌습니다.",
                    details={"merged_into": str(target.id), "type_slug": object_type.slug},
                ) from None
        _raise_if_deleted(db, user, object_type, object_id)
        _raise_if_moved(db, user, object_type, object_id)
        raise

    attachments = list(
        db.scalars(
            select(Attachment)
            .where(
                Attachment.owner_table == "objects",
                Attachment.owner_id == row.id,
                Attachment.deleted_at.is_(None),
            )
            .order_by(Attachment.created_at.desc())
        )
    )
    files_services.inspect_pending(db, attachments)

    defs = properties_of(db, object_type.id)
    return ObjectProfileOut(
        object=_out(
            row,
            object_type.slug,
            _workspace_slugs(db),
            _ref_labels(db, user, defs, [row]),
            aliases.of(db, [row.id]).get(row.id),
            shown=display.labels(db, user, [row]),
            viewer=user,
        ),
        type_label=object_type.label,
        # 가려진 칸(열람 제한, ADR 0112)은 정의째 뺀다 — 화면이 빈 칸으로 그리면 「비었다」 로
        # 읽고 채우려다 거절된다. 무엇이 가려졌는지는 객체의 `hidden_properties` 가 말한다.
        properties_schema=[
            PropertyDefOut.model_validate(p)
            for p in defs
            if p.key not in viewlimits.limits_of(user).masked_keys(object_type.id)
        ],
        attachments=[AttachmentBrief.model_validate(a) for a in attachments],
        related=_related(db, user, row, at=edges.at(as_of, every=all_periods), as_of=as_of),
        log_counts=[
            LogCountOut(
                type_slug=one.kind.src_type.slug,
                type_label=one.kind.src_type.label,
                key=one.kind.key,
                label=one.kind.label,
                inverse_label=one.kind.inverse_label,
                count=one.count,
            )
            for one in refedges.log_counts(db, target=row.id, user=user)
        ],
        can_edit=access.can_edit(db, user, object_type, row)
        and not managed.owner_of(object_type),
        can_link=access.can_edit(db, user, object_type, row),
        watching=watches.watching(db, object_id=row.id, user_id=user.id),
        watcher_count=watches.counts(db, [row.id]).get(row.id, 0),
        freshness=_freshness(db, [object_type]),
    )


@router.post("/{type_slug}", response_model=ObjectSavedOut, status_code=201)
def create_object(
    type_slug: str,
    payload: ObjectCreateRequest,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(
        default=None,
        alias=idempotency.HEADER,
        description=(
            "같은 만들기를 다시 보낼 때 새로 만들지 않게 하는 키(ADR 0107) — 공백 없는 영문 ·"
            " 숫자 · 기호 1~200자. 같은 사람 · 같은 타입 · 같은 키 · 같은 내용이면 처음 만든"
            " 객체를 돌려준다(응답 머리 `Idempotent-Replayed: true`). 24시간 남는다."
        ),
    ),
) -> ObjectSavedOut:
    """객체 하나를 만든다. 답의 `rule_warnings` 는 이 객체가 맞지 않는 그 타입의 데이터
    규칙이다(ADR 0120 — 막지 않는다, 저장은 됐다)."""
    object_type = _type(db, type_slug)
    if not object_type.is_active:
        raise Forbidden(code("OBJECTS", 13), f"{object_type.label}은 비활성 타입입니다.")
    _not_system(object_type, "만들지")
    managed.require_objects_editable(object_type, what="만들지")
    # 열람 제한(ADR 0112) — 가려진 타입에는 만들지 못하고, 못 보는 칸에는 값을 넣지 못한다.
    viewlimits.require_type_open(user, object_type.id, object_type.label)
    viewlimits.require_writable(user, object_type.id, (payload.properties or {}).keys())
    replay_key = idempotency.checked_key(idempotency_key)

    owner_workspace_id = access.resolve_create_owner(
        db, user, object_type, payload.workspace_slug, code_value=code("OBJECTS", 15)
    )
    # **다시 보낸 만들기**(ADR 0107) — 권한 검사 뒤 · 값 잠금(`keylock`) 앞에서 키를 잠그고
    # 본다. 차례가 늘 같아 서로 기다리다 멈추지 않는다.
    scope = idempotency.object_create_scope(object_type.id)
    # 막기를 넘는 사유(ADR 0121)는 지문에 넣지 않는다 — 만들기는 그 칸을 쓰지 않으므로
    # (§2 — 처음 값으로 만든 뒤 수정한다) 사유만 다른 두 만들기는 같은 만들기이고, 그 칸이
    # 생기기 전에 받은 같은 만들기와도 지문이 같다.
    request_digest = idempotency.digest(
        payload.model_dump(mode="json", exclude={"flow_override_reason"})
    )
    if replay_key is not None:
        made = idempotency.claim(db, user, scope, replay_key, request_digest)
        if made is not None:
            return _replayed(db, user, made, response)
    key = normalize_key(object_type, payload.key)
    require_no_nul("이름", payload.label)
    require_no_nul("설명", payload.description)
    require_year_order(payload.valid_from_year, payload.valid_to_year)
    defs = properties_of(db, object_type.id)
    properties = validate_properties(defs, payload.properties, apply_defaults=True)
    # **확인하기 전에 그 값을 잠근다**(`keylock`) — 안 잠그면 함께 온 두 요청(시간이 다 돼 다시
    # 보낸 AI)이 둘 다 「없다」 를 보고 같은 식별자의 객체 둘을 만들었다(2026-12-05 점검).
    keylock.hold_values(
        db,
        object_type,
        owner_workspace_id=owner_workspace_id,
        key=key,
        defs=defs,
        values=properties,
    )
    require_key_free(db, object_type, key, owner_workspace_id=owner_workspace_id)
    require_refs_exist(db, defs, properties, user=user)
    require_unique_properties(
        db, object_type, defs, properties, owner_workspace_id=owner_workspace_id
    )
    # 상태 흐름(ADR 0121) — 처음 값이 아니면 경고만은 받아 적고, 막기는 거절한다. 관리자
    # 사유로도 넘지 않는다(§2 — 처음 값으로 만든 뒤 수정에서 사유를 적는다).
    flowed = flow_services.check(
        db,
        user,
        object_type,
        owner_workspace_id=owner_workspace_id,
        before=None,
        after=properties,
        creating=True,
    )

    row = ObjectInstance(
        type_id=object_type.id,
        key=key,
        label=payload.label,
        description=payload.description,
        properties=properties,
        owner_workspace_id=owner_workspace_id,
        valid_from_year=payload.valid_from_year,
        valid_to_year=payload.valid_to_year,
        created_by_id=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="object.create",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=owner_workspace_id,
    )
    flow_services.record(db, row.id, flowed, path="create", user=user, creating=True)
    # **만든 사람은 자동으로 지켜본다.** 스스로 켜야만 하는 기능은 켜는 법을 아는
    # 사람만 쓰고, 그 사람은 대개 이미 알고 있는 사람이다.
    watches.watch_own(db, object_id=row.id, user_id=user.id)
    if replay_key is not None:
        idempotency.remember(db, user.id, scope, replay_key, request_digest, row.id)
    db.commit()
    db.refresh(row)
    return _saved(
        db,
        user,
        row,
        _out(
            row,
            object_type.slug,
            _workspace_slugs(db),
            shown=display.labels(db, user, [row]),
            viewer=user,
        ),
        flow_warnings=flow_services.warnings(flowed),
    )


def _saved(
    db: Session,
    user: User,
    row: ObjectInstance,
    out: ObjectOut,
    *,
    flow_warnings: list[dict[str, Any]] | None = None,
) -> ObjectSavedOut:
    """저장한 객체의 답에 **저장 때 경고**(ADR 0120 2단계)를 붙인다 — 객체 하나에 그 타입의
    켜진 데이터 규칙을 지금 값으로 걸어 본다(합쳐 0.5초 상한, 넘긴 규칙은 밤 확인이 센다).
    저장은 이미 커밋했고 막지 않는다. 일괄 · 동기화 · 묶음 · 키트는 이 길을 타지 않는다.
    `flow_warnings` 는 흐름 밖 변경(ADR 0121 — 경고만 · 관리자 사유)."""
    from app.modules.rules import services as rule_services

    warnings, note = rule_services.save_warnings(db, user, row)
    return ObjectSavedOut(
        **dict(out),
        rule_warnings=warnings,
        rule_warnings_note=note,
        flow_warnings=[ObjectFlowWarningOut(**one) for one in flow_warnings or []],
    )


def _replayed(
    db: Session, user: User, row: ObjectInstance, response: Response
) -> ObjectSavedOut:
    """같은 키로 다시 보낸 만들기의 답 — 처음 만든 객체의 **지금** 모습(ADR 0107). 그사이 옮겨
    졌으면 지금의 타입으로. 볼 수 있나 · 지웠나는 `idempotency.claim` 이 이미 봤다."""
    here = db.get(ObjectType, row.type_id)
    assert here is not None
    db.commit()  # 키 잠금을 푼다 — 읽기만 했다.
    response.headers[idempotency.REPLAYED_HEADER] = "true"
    return _saved(
        db,
        user,
        row,
        _out(
            row,
            here.slug,
            _workspace_slugs(db),
            shown=display.labels(db, user, [row]),
            viewer=user,
        ),
    )


def _hold_patch_values(
    db: Session,
    user: User,
    object_type: ObjectType,
    object_id: uuid.UUID,
    payload: ObjectPatchRequest,
) -> None:
    """고치기가 쓰려는 식별자 · 유일 값을 잠근다 — 줄을 잠그기 **전에**(`keylock` 의 차례).

    틀린 값은 여기서 거절하지 않는다 — 뒤의 검사가 지금까지와 같은 차례 · 같은 말로 거절한다
    (못 찾음 · 권한 · 값). 범위가 부서인 타입만 그 객체의 부서를 먼저 (줄은 잠그지 않고)
    읽는다 — **타입을 함께 쓰기로 잡은 뒤에**. 먼저 읽으면 그사이 일괄 부서 옮기기가 객체를
    다른 부서로 옮겨, 옛 부서의 값을 잠그고 새 부서에서 검사했다(새 부서의 같은 값 만들기와
    서로 안 막혀 같은 값이 둘, 2026-12-06 검토)."""
    if payload.key is None and payload.properties is None:
        return
    key: str | None = None
    if payload.key is not None:
        try:
            key = normalize_key(object_type, payload.key)
        except AppError:
            key = None
    defs = properties_of(db, object_type.id) if payload.properties else []
    values = keylock.cleaned_unique(defs, payload.properties or {})
    if key is None and not values:
        return
    owner: uuid.UUID | None = None
    if object_type.key_scope == "workspace":
        keylock.hold_type_shared(db, object_type)
        owner = _visible(db, user, object_type, object_id).owner_workspace_id
    keylock.hold_values(
        db, object_type, owner_workspace_id=owner, key=key, defs=defs, values=values
    )


@router.patch("/{type_slug}/{object_id}", response_model=ObjectSavedOut)
def update_object(
    type_slug: str,
    object_id: uuid.UUID,
    payload: ObjectPatchRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectSavedOut:
    """보낸 칸만 고친다(`properties` 는 보낸 키만 지금 값에 병합, 유효 연도는 `null` 이면
    비움). 지금 정의에 없는 저장값(지운 속성의 값)은 검사하지 않고 그대로 남긴다.
    `base_updated_at`(마지막으로 읽은 `updated_at`)을 주면 그 뒤에 누가 저장했을 때 덮지 않고
    409(OBJECTS-0162) — 다시 읽고 고친다. 답의 `rule_warnings` 는 고친 뒤 이 객체가 맞지 않는
    데이터 규칙이다(ADR 0120 — 막지 않는다)."""
    object_type = _type(db, type_slug)
    # 식별자 · 유일 값을 바꾸면 **줄을 잠그기 전에** 그 값을 잠근다(`keylock` 의 차례).
    _hold_patch_values(db, user, object_type, object_id, payload)
    # **잠그고 읽는다** — 읽은 값에 병합해 통째로 쓰므로, 안 잠그면 함께 온 저장이 서로의 칸을
    # 지운다(`_visible`).
    row = _visible(db, user, object_type, object_id, lock=True)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 16))

    managed.require_objects_editable(object_type)
    _require_base(row, payload.base_updated_at)
    require_no_nul("이름", payload.label)
    require_no_nul("설명", payload.description)
    if payload.properties is not None:
        viewlimits.require_writable(user, object_type.id, payload.properties.keys())
    before = audit_state(row)

    if payload.key is not None:
        key = normalize_key(object_type, payload.key)
        require_key_free(
            db, object_type, key, owner_workspace_id=row.owner_workspace_id, exclude_id=row.id
        )
        if row.key and key and row.key != key:
            # **화면에서 고쳐도 옛 식별자를 남긴다.** 파일로 바꿀 때만 남기던 때는, 화면에서
            # 고친 키가 밖에서는 처음 보는 것이라 **같은 객체가 둘**이 됐다(실측).
            key_history.remember(row, row.key, key)
        row.key = key
    if payload.label is not None:
        row.label = payload.label
    if payload.description is not None:
        row.description = payload.description
    if payload.status is not None:
        row.status = require_choice(payload.status, OBJECT_STATUSES, what="상태")
    # 연도는 **보낸 칸이면 null 도 쓴다**(그쪽 끝이 열린다) — `None` 이면 건너뛰던 때는 「안
    # 보냄」 과 「비움」 이 같아, 정한 끝 연도를 다시 비울 길이 없었다(200 인데 그대로,
    # 2026-12-19 점검).
    sent = payload.model_fields_set
    if "valid_from_year" in sent:
        row.valid_from_year = payload.valid_from_year
    if "valid_to_year" in sent:
        row.valid_to_year = payload.valid_to_year
    if {"valid_from_year", "valid_to_year"} & sent:
        require_year_order(row.valid_from_year, row.valid_to_year)

    flowed = flow_services.Checked()
    if payload.properties is not None:
        defs = properties_of(db, object_type.id)
        # 지금 정의에 없는 저장값(지운 속성의 값)은 검사에서 빼고 그대로 남긴다.
        cleaned = patched_properties(defs, row.properties, payload.properties)
        require_refs_exist(db, defs, cleaned, row.properties or {}, user=user)
        require_unique_properties(
            db,
            object_type,
            defs,
            cleaned,
            owner_workspace_id=row.owner_workspace_id,
            exclude_id=row.id,
        )
        # 상태 흐름(ADR 0121) — 흐름 밖이면 경고만은 받아 적고, 막기는 거절한다(관리자는
        # 화면에서 사유를 적고 넘는다).
        flowed = flow_services.check(
            db,
            user,
            object_type,
            owner_workspace_id=row.owner_workspace_id,
            before=row.properties or {},
            after=cleaned,
            override_reason=payload.flow_override_reason,
        )
        row.properties = cleaned

    after = audit_state(row)
    # **사람이 고친 칸을 표시한다** — 다음 적재가 조용히 되돌리지 않게. 기계 자격(PAT)으로
    # 같은 경로를 부르면 아무 일도 안 한다(그 값은 덮어도 되는 값이다).
    humanedits.record(row, before, after)
    audit.record(
        db,
        action="object.update",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes=audit.diff(before, after),
    )
    flow_services.record(db, row.id, flowed, path="edit", user=user)
    db.commit()
    db.refresh(row)
    return _saved(
        db,
        user,
        row,
        _out(
            row,
            object_type.slug,
            _workspace_slugs(db),
            shown=display.labels(db, user, [row]),
            viewer=user,
        ),
        flow_warnings=flow_services.warnings(flowed),
    )


@router.put("/{type_slug}/{object_id}/aliases", response_model=ObjectOut)
def set_aliases(
    type_slug: str,
    object_id: uuid.UUID,
    payload: AliasesRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectOut:
    """사람이 붙인 다른 이름을 통째로 바꾼다. **같은 타입의 다른 객체가 쓰는 별칭이면
    거절한다** — 어느 객체인지 말하며."""
    object_type = _type(db, type_slug)
    _not_system(object_type, "별칭을 붙이지")
    managed.require_objects_editable(object_type, what="별칭을 붙이지")
    row = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 12))
    # **화면에서 사람이 붙인 것은 곧 확인한 것이다** — 검수 대기로 남는 것은 기계가 붙인
    # 것뿐이어야 한다. 안 그러면 그 목록은 곧 수천 줄이 되어 아무도 안 읽는다.
    before, after = aliases.set_human(db, row, object_type, payload.aliases, verified=user)
    if before != after:
        audit.record(
            db,
            action="object.update",
            actor=user,
            target_table="objects",
            target_id=row.id,
            target_label=f"{object_type.slug}:{row.label}",
            workspace_id=row.owner_workspace_id,
            changes={"aliases": {"before": before, "after": after}},
        )
    db.commit()
    return _out(
        row,
        object_type.slug,
        _workspace_slugs(db),
        _ref_labels(db, user, properties_of(db, object_type.id), [row]),
        aliases.of(db, [row.id]).get(row.id),
        shown=display.labels(db, user, [row]),
        viewer=user,
    )


@router.get("/{type_slug}/aliases/pending", response_model=AliasReviewPage)
def pending_aliases(
    type_slug: str,
    limit: int | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasReviewPage:
    """**사람이 아직 안 본 별칭** — 기계가 붙인 것이 그대로 정본처럼 쓰이지 않게.

    적재는 별칭을 수천 개 붙인다. 그 안에는 오타 표기와 남의 이름이 섞이는데, 가르는 칸이
    없으면 전부 정본처럼 쓰인다. 화면에서 사람이 붙인 것은 붙이는 순간 확인한 것으로 두고,
    여기 남는 것은 **기계가 붙인 것**뿐이다.
    """
    object_type = _type(db, type_slug)
    rows, total = aliases.pending(
        db, user, object_type, limit=clamp_limit(limit), offset=offset
    )
    return AliasReviewPage(
        items=[
            AliasReviewOut(
                id=one.id,
                object_id=one.object_id,
                object_label=label,
                object_key=key,
                value=one.value,
                kind=one.kind,
                source=one.source,
                note=one.note,
                created_at=one.created_at,
            )
            for one, label, key in rows
        ],
        total=total,
    )


@router.post("/{type_slug}/aliases/review", response_model=AliasReviewResult)
def review_aliases(
    type_slug: str,
    payload: AliasReviewRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AliasReviewResult:
    """고른 별칭을 **한 번에** 확인하거나 지운다.

    한 줄씩 누르게 하면 수백 줄을 끝까지 보는 사람이 없다 — 그러면 검수는 안 한 것과 같다.
    지우기도 여기 둔다: 확인만 되면 「아니다」 를 말할 자리가 없어 사람은 둘 다 안 한다.
    """
    object_type = _type(db, type_slug)
    _not_system(object_type, "별칭을 검수하지")
    managed.require_objects_editable(object_type, what="별칭을 고치지")
    done, refused = aliases.review(
        db, user, object_type, payload.ids, approve=payload.action == "approve"
    )
    db.commit()
    return AliasReviewResult(done=done, refused=refused)


@router.put("/{type_slug}/{object_id}/watch", response_model=WatchOut)
def set_watch(
    type_slug: str,
    object_id: uuid.UUID,
    payload: WatchRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> WatchOut:
    """이것이 바뀌면 알려 달라(또는 그만).

    **볼 수 있는 것만 지켜본다** — `_visible` 이 그것을 판정한다. 못 보는 것을 지켜보면
    알림 제목으로 그 이름이 새어 나간다.
    """
    object_type = _type(db, type_slug)
    if system.is_system(object_type):
        raise Conflict(
            code("OBJECTS", 53),
            f"{object_type.label}은(는) 다른 표를 비추는 타입이라 여기서 지켜볼 수 없습니다.",
        )
    row = _visible(db, user, object_type, object_id)
    watching = watches.set_watching(db, object_id=row.id, user_id=user.id, on=payload.on)
    db.commit()
    return WatchOut(
        watching=watching, watcher_count=watches.counts(db, [row.id]).get(row.id, 0)
    )


@router.get("/{type_slug}/{object_id}/rollup", response_model=list[RollupOut])
def object_rollup(
    type_slug: str,
    object_id: uuid.UUID,
    as_of: date | None = Query(default=None, description=AS_OF),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[RollupOut]:
    """이 객체 「아래 전부」 의 숫자를 모은 것 — `list_view.rollups` 가 정한 대로.

    저장하지 않고 볼 때마다 센다. 값이 빈 것이 몇 개인지 함께 준다 — 안 주면 합계가
    「전부의 합」 으로 읽히고, 그것은 틀린 수다."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    relation, parent_end = _tree_spec(object_type)
    if relation is None:
        return []
    defs = properties_of(db, object_type.id)
    return [
        RollupOut(**one.__dict__)
        for one in rollup.compute(
            db,
            user,
            object_type,
            row,
            defs,
            relation=relation,
            parent_end=parent_end,
            at=edges.at(as_of),
        )
    ]


def _explode_tree(object_type: ObjectType) -> graph.Tree:
    """전개할 트리 — 목록 화면이 정한 트리 관계(`list_view.tree`). 없으면 거절한다 — 무엇의
    「아래」 를 펼칠지 트리가 정한다(롤업과 같다)."""
    relation, parent_end = _tree_spec(object_type)
    if relation is None:
        raise Conflict(
            code("OBJECTS", 131),
            f"{object_type.label}에는 트리 관계가 없어 전개할 수 없습니다 — 타입 편집 › 목록 "
            "화면에서 트리를 정하면 그 관계로 펼칩니다.",
        )
    return graph.Tree(relation, parent_end, object_type.id, object_type.label)


def _explode_object(item: explode.Item) -> dict[str, Any]:
    """줄의 객체 칸 — 못 보거나 삭제된 것은 id 를 싣지 않는다."""
    return {
        "id": item.id if item.shown else None,
        "label": item.label,
        "key": item.key,
        "type_slug": item.type_slug,
        "status": item.status,
        "hidden": item.hidden,
        "deleted": item.deleted,
    }


def _number(value: float) -> float:
    """곱하고 더한 값의 끝자리 잡음(0.1 곱하기 3 = 0.30000000000000004)을 걷는다."""
    return value if isinstance(value, int) else round(value, 9)


def _explosion(
    db: Session,
    user: User,
    type_slug: str,
    object_id: uuid.UUID,
    *,
    mode: str,
    as_of: date | None,
    limit: int,
) -> ExplodeOut:
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    tree = _explode_tree(object_type)
    day = edges.at(as_of)
    found = explode.explode(
        db,
        user,
        tree,
        row,
        mode=explode.mode_of(mode),
        at=day,
        limit=limit,
    )
    return ExplodeOut(
        mode=found.mode,
        root=ExplodeObjectOut(**_explode_object(found.root)),
        as_of=day or edges.today(),
        relation=found.relation,
        relation_label=found.relation_label,
        parent_end=found.parent_end,
        quantity_key=found.quantity_key,
        quantity_label=found.quantity_label,
        lines=[
            ExplodeLineOut(
                **_explode_object(one.item),
                level=one.level,
                total=_number(one.total),
                quantity=one.quantity,
                quantity_missing=one.quantity_missing,
                depth_max=one.depth_max,
                paths=one.paths,
                missing=one.missing,
            )
            for one in found.lines
        ],
        tops=[
            ExplodeTopOut(
                **_explode_object(one.item),
                total=_number(one.total),
                paths=one.paths,
                level=one.level,
            )
            for one in found.tops
        ],
        totals=ExplodeTotalsOut(
            objects=found.objects,
            lines=len(found.lines),
            lines_total=found.lines_total,
            links=found.links,
            missing=found.missing,
            hidden=found.hidden,
            deleted=found.deleted,
        ),
        truncated=found.truncated,
    )


@router.get("/{type_slug}/{object_id}/lineage", response_model=LineageOut)
def object_lineage(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LineageOut:
    """계보(ADR 0041) — 위(원천 사슬: 무엇에서 만들어졌나) · 아래(파생물 사슬: 이것으로 만든
    것), 줄마다 양 끝의 낡음과 까닭, 이 객체의 낡음, 영향 범위(이것으로 만든 것 n개 · 낡음
    m개).

    **바로 낡음**은 원천이 고정 뒤에 바뀐 것(원천 타입에 개정 칸이 있으면 개정 값이 다름,
    없으면 원천의 바뀐 때가 고정한 때보다 뒤), **위에서 낡음**은 원천이 낡은 것이다. 오늘
    유효한 계보 선만, 깊이 20 안, 지운 객체는 원천으로 치지 않는다. 위 · 아래는 각각 500줄에서
    자르고 전체 수(`up_total` · `down_total`)를 준다."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    return lineage.view(db, user, row, object_type)


@router.post("/{type_slug}/{object_id}/lineage/repin", response_model=LineageRepinOut)
def object_lineage_repin(
    type_slug: str,
    object_id: uuid.UUID,
    payload: LineageRepinRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> LineageRepinOut:
    """다시 고정(ADR 0041) — 이 파생물의 원천 선(`relation_ids`, 비우면 전부)의 고정을 **지금
    값**으로. 「영향 없음 확인」(`checked`) · 「다시 만들었음」(`rebuilt`). 이미 지금 값이던
    선은 그대로 두고 센다. 선마다 감사(`lineage.repin`, 앞뒤 개정)와 양 끝의 이력에 남는다.

    원천 객체는 안 바뀐다 — **그 위의 낡음에는 영향이 없다**(위에서 낡음은 원천을 다시 고정해야
    풀린다). 이 객체를 고칠 수 있는 사람만(OBJECTS-0134), 허브가 관리하는 계보 종류는 못
    한다."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    done = lineage.repin(
        db,
        user,
        row,
        relation_ids=payload.relation_ids,
        basis=payload.basis,
        note=payload.note,
    )
    total = len(lineage.source_links(db, row.id))
    labels = lineage.nodes(db, user, [one.source_id for one in done])
    db.commit()
    return LineageRepinOut(
        changed=[
            LineageRepinnedOut(
                relation_id=one.relation_id,
                relation=one.relation,
                source_id=one.source_id,
                source_label=labels[one.source_id].name
                if one.source_id in labels
                else system.HIDDEN_LABEL,
                before=LineagePinOut(revision=one.before.revision, at=one.before.at),
                after=LineagePinOut(revision=one.after.revision, at=one.after.at),
            )
            for one in done
        ],
        unchanged=(len(payload.relation_ids) if payload.relation_ids is not None else total)
        - len(done),
        lineage=lineage.view(db, user, row, object_type),
    )


#: 전개 보기의 이름 — 쿼리 · 파일 이름.
EXPLODE_MODE = "^(summary|indented|where_used)$"


@router.get("/{type_slug}/{object_id}/explode", response_model=ExplodeOut)
def object_explode(
    type_slug: str,
    object_id: uuid.UUID,
    mode: str = Query(
        default="summary",
        pattern=EXPLODE_MODE,
        description="summary(정리) · indented(단계별) · where_used(어디에 쓰였나)",
    ),
    as_of: date | None = Query(default=None, description=AS_OF),
    limit: int = Query(default=explode.LINES_MAX, ge=1, le=explode.LINES_MAX),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ExplodeOut:
    """BOM 전개(ADR 0040) — 트리 관계(`list_view.tree`)의 **수량을 경로 따라 곱한다.**

    관계 종류의 수량 칸(`quantity_key`)이 관계마다 「부모 하나에 자식 몇 개」 다. 같은 하위
    조립품이 여러 경로로 오면 그 몫을 더한다(총수량). 수량이 빈 관계는 1개로 세고 그 수를
    `totals.missing` 으로 준다. 기준일(`as_of`, 비우면 오늘)에 유효한 관계로 펼친다.

    볼 수 없는 · 삭제된 객체는 지나가며 센다(롤업과 같다) — 정리에는 안 나오고, 단계별 · 어디에
    쓰였나에는 가린 줄로 나온다. 단계별은 `limit` 줄(최대 5,000)에서 자르고 `truncated` 와
    전체 줄 수(`totals.lines_total`)를 준다. 트리가 순환하면 409(OBJECTS-0130)."""
    return _explosion(db, user, type_slug, object_id, mode=mode, as_of=as_of, limit=limit)


@router.get("/{type_slug}/{object_id}/explode/export")
def object_explode_export(
    type_slug: str,
    object_id: uuid.UUID,
    mode: str = Query(default="summary", pattern=EXPLODE_MODE),
    as_of: date | None = Query(default=None, description=AS_OF),
    format: str = Query(default="csv", pattern="^(csv|xlsx)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """전개를 **파일로** — 화면의 표와 같은 열 · 같은 순서(UTF-8 BOM, 엑셀이 한글을 읽는다).
    잘렸으면 파일 맨 끝에 그렇다고 적는다 — 안 적으면 파일은 「이게 전부」 로 읽힌다."""
    found = _explosion(
        db, user, type_slug, object_id, mode=mode, as_of=as_of, limit=explode.LINES_MAX
    )
    # 타입은 이름으로 — 화면의 표와 같은 글자(slug 는 사람이 읽는 말이 아니다).
    names = dict(db.execute(select(ObjectType.slug, ObjectType.label)).tuples().all())
    header, rows = explode_table(found, names)
    return sheets.file_response(
        header, rows, fmt=format, stem=f"{type_slug}-explode-{found.mode}", sheet="전개"
    )


def explode_table(
    found: ExplodeOut, type_names: dict[str, str] | None = None
) -> tuple[list[str], list[list[Any]]]:
    """전개 → (머리줄, 행들). 보기마다 화면의 표와 같은 열 · 같은 순서."""
    names = type_names or {}

    def kind(slug: str | None) -> str:
        return names.get(slug, slug) if slug else ""

    def plain(value: float | None) -> float | int | None:
        # 24.0 은 24 로 — 엑셀이 같은 수로 읽지만 사람 눈에는 소수로 보인다.
        return int(value) if isinstance(value, float) and value.is_integer() else value

    amount = found.quantity_label or "수량"
    rows: list[list[Any]] = []
    if found.mode == "summary":
        header = [
            "가장 얕은 단계",
            "식별자",
            "이름",
            "타입",
            "총수량",
            "가장 깊은 단계",
            "경로 수",
            "수량 없음",
        ]
        for one in found.lines:
            rows.append(
                [
                    one.level,
                    one.key or "",
                    one.label,
                    kind(one.type_slug),
                    plain(one.total),
                    one.depth_max,
                    one.paths,
                    one.missing,
                ]
            )
    else:
        header = ["단계", "식별자", "이름", "타입", amount, "누적 수량"]
        if found.mode == "where_used":
            header[-1] = f"하나에 든 {found.root.label}"
        for one in found.lines:
            rows.append(
                [
                    one.level,
                    one.key or "",
                    ("  " * (one.level - 1)) + one.label,
                    kind(one.type_slug),
                    "(없음)" if one.quantity_missing else plain(one.quantity),
                    plain(one.total),
                ]
            )
    if found.truncated:
        rows.append(
            [
                f"(앞의 {found.totals.lines:,}줄만 실었습니다 — 전체 "
                f"{found.totals.lines_total:,}줄. 화면의 「정리」 는 객체마다 한 줄입니다)"
            ]
        )
    if found.mode == "where_used" and found.tops:
        rows.append([])
        rows.append(["맨 위", "식별자", "이름", "타입", "", f"하나에 든 {found.root.label}"])
        for top in found.tops:
            rows.append(
                ["", top.key or "", top.label, kind(top.type_slug), "", plain(top.total)]
            )
    return header, rows


@router.get("/{type_slug}/{object_id}/similar", response_model=SimilarOut)
def object_similar(
    type_slug: str,
    object_id: uuid.UUID,
    fields: str | None = Query(
        default=None, description="태그로 볼 참조 칸, 쉼표로(비우면 참조 칸 전부)"
    ),
    limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SimilarOut:
    """비슷한 기록(ADR 0022) — 이 기록의 축 태그(참조 칸)와 많이 겹치는 같은 타입의 기록.
    드문 태그가 겹칠수록 비슷하다(무게 ln(N/df)), 겹친 태그를 함께."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    chosen = similar.axis_fields(db, object_type, _keys(fields))
    found = similar.similar(
        db,
        user,
        object_type,
        query=similar.tags_of(db, row.id, chosen),
        fields=chosen,
        exclude=row.id,
        limit=limit,
    )
    return _similar_out(object_type, found)


@router.post("/{type_slug}/similar", response_model=SimilarOut)
def tags_similar(
    type_slug: str,
    payload: SimilarAskRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SimilarOut:
    """태그 묶음과 비슷한 기록 — 아직 기록이 없는 새 이슈에서 「전에 비슷한 것」 을 찾을 때."""
    object_type = _type(db, type_slug)
    chosen = similar.axis_fields(db, object_type, payload.fields)
    allowed = {one.key for one in chosen}
    unknown = sorted(set(payload.tags) - allowed)
    if unknown:
        raise AppError(
            code("OBJECTS", 110),
            f"태그로 볼 참조 칸이 아닙니다: {', '.join(unknown)} — 있는 것: "
            f"{', '.join(sorted(allowed)) or '(없음)'}",
            status=422,
        )
    query = {
        similar.Tag(key, str(value))
        for key, values in payload.tags.items()
        for value in values
    }
    found = similar.similar(
        db, user, object_type, query=query, fields=chosen, limit=payload.limit
    )
    return _similar_out(object_type, found)


def _keys(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [one.strip() for one in raw.split(",") if one.strip()]


def _similar_out(object_type: ObjectType, found: similar.Found) -> SimilarOut:
    labels = {one.key: one.label for one in found.fields}

    def tag(one: similar.Tag) -> SimilarTagOut:
        return SimilarTagOut(
            field=one.key,
            field_label=labels.get(one.key, one.key),
            value=one.value,
            value_label=found.names.get(one.value),
            weight=found.weight.get(one, 0.0),
            records=found.df.get(one, 0),
        )

    return SimilarOut(
        type_slug=object_type.slug,
        total=found.total,
        fields=[one.key for one in found.fields],
        query=[
            tag(one) for one in sorted(found.query, key=lambda t: -found.weight.get(t, 0.0))
        ],
        items=[
            SimilarItemOut(
                id=item.row.id,
                key=item.row.key,
                label=item.row.label,
                status=item.row.status,
                score=item.score,
                shared=[tag(one) for one in item.shared],
                extra=item.extra,
            )
            for item in found.items
        ],
    )


@router.get("/{type_slug}/{object_id}/references", response_model=ReferencesOut)
def object_references(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ReferencesOut:
    """이 객체를 가리키는 것 — **누르기 전에 아는 자리.** 지우기 확인 창이 쓴다."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    refs = lifecycle.references_of(db, user, row, object_type)
    return ReferencesOut(
        property_refs=[RefHitOut(**vars(one)) for one in refs.property_refs],
        relations=[RelationHitOut(**vars(one)) for one in refs.relations],
        hidden_property_refs=refs.hidden_property_refs,
        hidden_relations=refs.hidden_relations,
        more_property_refs=refs.more_property_refs,
        total=refs.total,
    )


def _history_entry_out(one: history.Entry) -> HistoryEntryOut:
    return HistoryEntryOut(
        id=one.id,
        at=one.at,
        actor_label=one.actor_label,
        action=one.action,
        reason=one.reason,
        kind=one.kind,
        changes=one.changes,
        relation=one.relation,
        snapshot=SnapshotOut(**vars(one.snapshot)) if one.snapshot else None,
        batch=HistoryBatchOut(**one.batch) if one.batch else None,
        document=one.document,
        run=HistoryRunOut(**one.run) if one.run else None,
        evidence=one.evidence,
    )


@router.get("/{type_slug}/{object_id}/history", response_model=list[HistoryEntryOut])
def object_history(
    type_slug: str,
    object_id: uuid.UUID,
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[HistoryEntryOut]:
    """이 객체의 이력 — 최근 것이 앞. **볼 수 있는 사람은 누구나** — 「이 값이 어디서
    왔나」 는 그 값을 쓰는 사람의 물음이지 관리자의 물음이 아니다.

    **최근 것부터 쪽 상한까지**(화면 200 · API 토큰 2,000, ADR 0079) — 더 오래된 기록이 있으면
    머리 `X-SP-Truncated: true` 와 다음 쪽의 `X-SP-Next-Before` 가 붙는다(`X-SP-Total` 은 전체
    기록 수). 쪽으로 읽는 길은 `GET .../history/page` 다. 전에는 상한 없이 전부를 읽어, 관계
    기록이 수만 건인 객체는 이력을 열 때마다 수십 MB 응답이 나갔다(2026-12-19 점검)."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    page = history.history_page(db, row, viewer=user, limit=max_limit(request))
    response.headers["X-SP-Total"] = str(page.total)
    response.headers["X-SP-Truncated"] = "true" if page.next_before else "false"
    if page.next_before is not None:
        response.headers["X-SP-Next-Before"] = str(page.next_before)
    return [_history_entry_out(one) for one in page.entries]


@router.get("/{type_slug}/{object_id}/history/page", response_model=HistoryPageOut)
def object_history_page(
    type_slug: str,
    object_id: uuid.UUID,
    request: Request,
    limit: int | None = Query(
        default=None,
        description="쪽 크기 — 기본 50, 화면(로그인 세션) 200 · API 토큰 2,000 까지(ADR 0079)",
    ),
    before: uuid.UUID | None = Query(
        default=None,
        description=(
            "앞 쪽 응답의 `next_before` — 그 기록보다 오래된 것부터. 비우면 최근 것부터."
        ),
    ),
    kind: str = Query(
        default="all",
        pattern="^(all|object|relation)$",
        description=(
            "`object` 는 값 기록(이 객체의 값 · 문서 · 첨부 · 문서 속 이름)만, "
            "`relation` 은 관계 기록(이 객체가 한쪽 끝인 관계 · 링크 · 관계 제안)만"
        ),
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> HistoryPageOut:
    """이 객체의 이력을 **쪽으로** — 최근 것이 앞, `next_before` 가 있으면 더 오래된 기록이
    있다. `total` 은 그 갈래의 전체 기록 수, `counts` 는 값 기록(`object`) · 관계 기록
    (`relation`) 수 — 관계 기록이 많은 객체는 `kind=object` 로 값 기록만 넘긴다. 그 시점의
    값(`snapshot`)은 지금 값에서 그 쪽까지만 거꾸로 되짚는다. 볼 수 있는 사람은 누구나."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    size = clamp_limit(limit, request)
    page = history.history_page(db, row, viewer=user, limit=size, before=before, kind=kind)
    return HistoryPageOut(
        items=[_history_entry_out(one) for one in page.entries],
        total=page.total,
        counts=page.counts,
        limit=size,
        next_before=page.next_before,
    )


@router.get("/{type_slug}/{object_id}/evidence", response_model=ObjectEvidenceOut)
def object_evidence(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectEvidenceOut:
    """**칸마다 지금 값의 근거**(ADR 0110) — 그 칸을 마지막으로 바꾼 기록과 그 근거(파일 ·
    시트 · 행 · 쪽 · 인용). 이력을 거꾸로 읽어 센다. 근거 없이 바뀐 칸은 `evidence=null`.
    이력과 같이 볼 수 있는 사람은 누구나."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    # 값 기록만 — 관계 기록은 칸의 근거가 아니다(전에는 관계 기록 수만 건까지 다 읽었다).
    found = history.field_evidence(history.history_of(db, row, viewer=user, kind="object"))
    return ObjectEvidenceOut(
        fields={name: FieldEvidenceOut(**one) for name, one in found.items()}
    )


@router.post("/{type_slug}/{object_id}/restore", response_model=ObjectOut)
def restore_object(
    type_slug: str,
    object_id: uuid.UUID,
    payload: RestoreRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectOut:
    """그 시점의 값으로 **고친다** — 저장과 같은 검증을 거쳐서. 그때 가리키던 것이
    지워졌거나 규칙이 바뀌었으면 막고 이유를 말한다."""
    object_type = _type(db, type_slug)
    # 그때의 식별자 · 유일 값을 다시 쓴다 — 값은 줄을 잠근 뒤에야 알지만 잠금은 줄보다 먼저라
    # (`keylock` 의 차례), 타입을 혼자 쓰기로 잡는다(되돌리기는 드물고 짧다).
    keylock.hold_type(db, object_type, properties_of(db, object_type.id))
    # 고치기와 같다 — 지금 값에서 그때 값을 되짚고(`history_of`) 통째로 쓰므로 잠그고 읽는다.
    row = _visible(db, user, object_type, object_id, lock=True)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 16))
    managed.require_objects_editable(object_type, what="되돌리지")
    _require_base(row, payload.base_updated_at)
    history.restore(db, user, row, object_type, payload.entry_id)
    db.refresh(row)
    defs = properties_of(db, object_type.id)
    return _out(
        row,
        object_type.slug,
        _workspace_slugs(db),
        _ref_labels(db, user, defs, [row]),
        shown=display.labels(db, user, [row]),
        viewer=user,
    )


@router.delete("/{type_slug}/{object_id}", status_code=204)
def delete_object(
    type_slug: str,
    object_id: uuid.UUID,
    mode: str = Query(default="block", pattern="^(block|detach)$"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """**지우지 않는다.** `deleted_at` 만 채운다 — 첨부가 밖에 남아 있고, 몇 년 뒤에도
    그것이 무엇이었는지는 물어질 수 있다.

    가리키는 것이 있으면 `block`(기본)은 **막고 무엇이 걸렸는지 말한다.** `detach` 는
    참조를 비우고 관계를 끊고 지운다 — 사람이 확인 창에서 고른 뒤에만 온다. 합치기는
    `POST .../merge` 다.
    """
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 17))
    managed.require_objects_editable(object_type, what="삭제하지")
    if mode == "detach":
        # **참조를 끊는 것은 남의 객체를 고치는 일이다** — 기록을 넣은 사람이라도 그것은 부서
        # 관리자의 일이다(ADR 0036). 막는 것(`block`)은 내 기록만 지운다.
        require_owner_edit(
            db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 17)
        )
        lifecycle.delete_detaching(db, user, row, object_type)
    else:
        lifecycle.delete_blocking(db, user, row, object_type)


@router.post("/{type_slug}/{object_id}/merge", response_model=MergeResultOut)
def merge_object(
    type_slug: str,
    object_id: uuid.UUID,
    payload: MergeRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MergeResultOut:
    """이 객체를 다른 객체에 **합치고** 지운다 — 참조·관계가 이긴 쪽으로 옮겨 가고,
    지는 쪽은 `merged_into` 로 남아 옛 링크가 새 것으로 간다."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    require_owner_edit(
        db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 17)
    )
    managed.require_objects_editable(object_type, what="합치지")
    target = _visible(db, user, object_type, payload.into)
    result = lifecycle.merge_into(db, user, row, object_type, target)
    return MergeResultOut(into=target.id, **result)


@router.post("/{type_slug}/{object_id}/merge/job", response_model=JobOut, status_code=202)
def merge_object_job(
    type_slug: str,
    object_id: uuid.UUID,
    payload: MergeRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """합치기를 **작업으로** — 가리키는 기록이 많은 객체(OBJECTS-96). 같은 검사를 먼저 하고,
    워커가 같은 함수(`lifecycle.merge_into`)를 부른다."""
    object_type, row = _rewritable(db, user, type_slug, object_id, what="합치지")
    _visible(db, user, object_type, payload.into)
    return _rewrite_job(db, user, "merge", object_type, row.id, into=payload.into)


@router.post("/{type_slug}/{object_id}/detach/job", response_model=JobOut, status_code=202)
def detach_object_job(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    """참조를 비우고 지우기를 **작업으로** — 가리키는 기록이 많은 객체(OBJECTS-96)."""
    object_type, row = _rewritable(db, user, type_slug, object_id, what="삭제하지")
    return _rewrite_job(db, user, "detach", object_type, row.id)


def _rewritable(
    db: Session, user: User, type_slug: str, object_id: uuid.UUID, *, what: str
) -> tuple[ObjectType, ObjectInstance]:
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    require_owner_edit(
        db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 17)
    )
    managed.require_objects_editable(object_type, what=what)
    return object_type, row


def _rewrite_job(
    db: Session,
    user: User,
    op: str,
    object_type: ObjectType,
    object_id: uuid.UUID,
    *,
    into: uuid.UUID | None = None,
) -> JobOut:
    params: dict[str, Any] = {
        "op": op,
        "type_slug": object_type.slug,
        "object_id": str(object_id),
    }
    if into is not None:
        params["into"] = str(into)
    job = job_services.enqueue(
        db,
        kind="objects_rewrite",
        params=params,
        user=user,
        workspace_id=None,
        input_file=None,
    )
    db.commit()
    db.refresh(job)
    return jobs_routes._out(db, job)


def run_rewrite_job(
    db: Session, user: User, params: dict[str, Any], progress: Any
) -> dict[str, Any]:
    """작업(`objects_rewrite`)의 몸 — 요청 경로와 **같은 검사 · 같은 함수**다."""
    op = str(params.get("op") or "")
    object_type, row = _rewritable(
        db,
        user,
        str(params.get("type_slug") or ""),
        uuid.UUID(str(params.get("object_id"))),
        what="합치지" if op == "merge" else "삭제하지",
    )
    progress("고치는 중", 0, 0)
    if op == "merge":
        target = _visible(db, user, object_type, uuid.UUID(str(params.get("into"))))
        merged = lifecycle.merge_into(db, user, row, object_type, target, inline=False)
        return {"op": op, "into": str(target.id), **merged}
    detached = lifecycle.delete_detaching(db, user, row, object_type, inline=False)
    return {"op": "detach", **detached}


# --- 관련 객체 --------------------------------------------------------------


def _related(
    db: Session,
    user: User,
    row: ObjectInstance,
    *,
    at: date | None,
    as_of: date | None = None,
) -> list[RelatedObjectOut]:
    """이 객체에 걸린 관계들 — **양방향 다.**

    「이것이 가리키는 것」 만 주면 「이것을 가리키는 것」 을 물을 자리가 없어진다.
    부품에서 그 부품을 쓰는 어셈블리를 못 보면, 그 부품을 지워도 되는지 알 수 없다.

    **볼 수 있는 것만 준다.** 저쪽 끝이 남의 부서 것이면 그 줄은 안 나온다 —
    없는 것과 안 보이는 것을 같은 말로 답하는 이 틀의 규칙 그대로다.

    **기준일(`at`)에 유효한 선만** 준다(ADR 0039) — `at=None` 이면 지난 · 앞으로의 선까지 모두,
    줄마다 그 선이 기준일(`as_of`, 비우면 오늘)에 어디인지(`period_state`)를 단다.
    """
    found_edges = list(
        db.scalars(
            select(ObjectRelation)
            .where(
                (ObjectRelation.src_object_id == row.id)
                | (ObjectRelation.dst_object_id == row.id),
                edges.alive(ObjectRelation, at),
            )
            .order_by(ObjectRelation.created_at)
        )
    )
    if not found_edges:
        return _related_refs(db, user, row) + _related_links(db, user, row.id)

    other_ids = {
        (edge.dst_object_id if edge.src_object_id == row.id else edge.src_object_id)
        for edge in found_edges
    }
    others = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(other_ids),
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }
    kinds = {one.slug: one for one in db.scalars(select(RelationType))}
    types = {one.id: one for one in db.scalars(select(ObjectType))}
    shown = display.labels(db, user, list(others.values()))

    out: list[RelatedObjectOut] = []
    for edge in found_edges:
        outgoing = edge.src_object_id == row.id
        other = others.get(edge.dst_object_id if outgoing else edge.src_object_id)
        if other is None:
            continue
        kind = kinds.get(edge.relation)
        object_type = types.get(other.type_id)

        # **방향에 맞는 말을 고른다.** 없으면 slug 를 보여 준다 — 빈 칸으로 두면
        # 그 줄이 무슨 관계인지 알 방법이 없다.
        if kind is None:
            label = edge.relation
        elif outgoing or not kind.directed:
            label = kind.label
        else:
            label = kind.inverse_label or f"{kind.label}의 반대"

        out.append(
            RelatedObjectOut(
                relation_id=edge.id,
                relation=edge.relation,
                label=label,
                outgoing=outgoing,
                object_id=other.id,
                object_label=other.label,
                object_display_label=shown.get(other.id, other.label),
                object_key=other.key,
                object_type_slug=object_type.slug if object_type else "",
                object_type_label=object_type.label if object_type else "알 수 없음",
                properties=edge.properties or {},
                evidence_note=edge.evidence_note,
                created_at=edge.created_at,
                valid_from=edge.valid_from,
                valid_to=edge.valid_to,
                period_state=edges.state(edge.valid_from, edge.valid_to, as_of or at),
            )
        )
    return out + _related_refs(db, user, row) + _related_links(db, user, row.id)


def _related_refs(db: Session, user: User, row: ObjectInstance) -> list[RelatedObjectOut]:
    """참조 칸으로 이어진 것 — **칸에 저장한 관계도 관련 객체다.** 가리키는 것(칸 값)과 나를
    가리키는 것(다른 객체의 칸 값) 둘 다. 이 줄은 관계 줄이 아니라 끊는 단추가 없다 — 칸을
    비우거나 상대 객체의 칸을 고친다."""
    kinds = refedges.kinds(db)
    # 나를 가리키는 기록은 줄로 안 싣는다 — `log_counts` 가 수로 보인다(ADR 0011).
    found = refedges.neighbor_edges(
        db, frontier=[row.id], user=user, fanout=REF_RELATED_LIMIT, skip_logs=True
    )
    if not found:
        return []
    other_ids = {edge.dst if edge.src == row.id else edge.src for edge in found}
    others = {
        one.id: one
        for one in db.scalars(select(ObjectInstance).where(ObjectInstance.id.in_(other_ids)))
    }
    types = {one.id: one for one in db.scalars(select(ObjectType))}
    shown = display.labels(db, user, list(others.values()))
    out: list[RelatedObjectOut] = []
    for edge in found:
        outgoing = edge.src == row.id
        other = others.get(edge.dst if outgoing else edge.src)
        kind = kinds.get(edge.relation)
        if other is None or kind is None:
            continue
        object_type = types.get(other.type_id)
        out.append(
            RelatedObjectOut(
                relation_id=edge.id,
                relation=edge.relation,
                label=kind.label if outgoing else kind.inverse_label,
                outgoing=outgoing,
                object_id=other.id,
                object_label=other.label,
                object_display_label=shown.get(other.id, other.label),
                object_key=other.key,
                object_type_slug=object_type.slug if object_type else "",
                object_type_label=object_type.label if object_type else "알 수 없음",
                properties={},
                evidence_note="",
                created_at=other.created_at,
                stored_as="field",
                field_key=kind.key,
            )
        )
    return out


def _related_links(db: Session, user: User, mine: uuid.UUID) -> list[RelatedObjectOut]:
    """한쪽 끝이 원 표(system)인 선들 — 「관련 객체」 에 같은 줄로 선다."""
    found = system.links_of(db, mine)
    if not found:
        return []
    kinds = {one.slug: one for one in db.scalars(select(RelationType))}
    types = system.types_by_slug(db)
    out: list[RelatedObjectOut] = []
    for link in found:
        other = system.other_end(db, user, link, mine, types)
        if other is None:
            continue
        outgoing = link.src_id == mine
        kind = kinds.get(link.relation)
        if kind is None:
            label = link.relation
        elif outgoing or not kind.directed:
            label = kind.label
        else:
            label = kind.inverse_label or f"{kind.label}의 반대"
        other_type = types.get(other.type_slug)
        out.append(
            RelatedObjectOut(
                relation_id=link.id,
                relation=link.relation,
                label=label,
                outgoing=outgoing,
                object_id=other.id,
                object_label=other.label,
                object_display_label=other.label,
                object_key=None,
                object_type_slug=other.type_slug,
                object_type_label=other_type.label if other_type else "알 수 없음",
                properties=link.properties or {},
                evidence_note=link.evidence_note,
                created_at=link.created_at,
            )
        )
    return out


@router.post(
    "/{type_slug}/{object_id}/relations", response_model=RelatedObjectOut, status_code=201
)
def add_relation(
    type_slug: str,
    object_id: uuid.UUID,
    payload: RelationCreateRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelatedObjectOut:
    """관계를 맺는다 — **출발점을 고칠 수 있는 사람만.**

    도착점은 볼 수만 있으면 된다. 양쪽 다 고칠 수 있어야 한다고 하면 부서를
    가로지르는 연결을 아무도 못 만들고, 그러면 **연결하려고 만든 것이 칸막이가
    된다.** 대신 맺은 사람과 근거가 남는다.
    """
    object_type = _type(db, type_slug)
    src = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, src, code_value=code("OBJECTS", 27))

    kind = rel.relation_type(db, payload.relation)
    managed.require_relation_editable(kind)
    valid_from, valid_to = edges.checked_period(kind, payload.valid_from, payload.valid_to)
    dst_end = system.find_end(db, user, payload.dst_object_id, allowed=kind.dst_type_slugs)
    if dst_end is None:
        raise NotFound(code("OBJECTS", 28), "이을 객체를 찾을 수 없습니다.")
    if dst_end.is_system:
        _require_no_link_period(valid_from, valid_to)
        # 도착점이 원 표(부서·계정)면 선은 `object_links` 에 — 규칙은 같다.
        defs = list(
            db.scalars(
                select(PropertyDef).where(
                    PropertyDef.owner_kind == "relation", PropertyDef.owner_id == kind.id
                )
            )
        )
        link = links.add(
            db,
            user,
            kind,
            system.end_of(src, object_type),
            dst_end,
            properties=validate_properties(defs, payload.properties, apply_defaults=True),
            evidence_note=payload.evidence_note,
        )
        db.commit()
        return _link_out(db, user, src.id, link.id)

    dst = db.get(ObjectInstance, dst_end.id)
    assert dst is not None
    # 끝 타입 · 같은 선 · 개수 · 순환 · 속성 · 넣기 · 감사 — 제안의 확정과 같은 길(ADR 0042).
    edge = rel.add_edge(
        db,
        user,
        kind,
        src,
        dst,
        properties=payload.properties,
        evidence_note=payload.evidence_note,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    db.commit()

    found = [one for one in _related(db, user, src, at=None) if one.relation_id == edge.id]
    return found[0]


@router.patch(
    "/{type_slug}/{object_id}/relations/{relation_id}", response_model=RelatedObjectOut
)
def update_relation(
    type_slug: str,
    object_id: uuid.UUID,
    relation_id: uuid.UUID,
    payload: RelationPatchRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelatedObjectOut:
    """관계의 속성 · 근거 · 유효 기간을 고친다. **양끝과 종류는 못 바꾼다** — 그건 다른 관계다.

    기간은 보낸 쪽만 바뀐다(`null` 은 그쪽 끝을 연다). 바꾼 기간이 같은 선의 다른 기간과
    겹치거나, 개수 제약(같은 때에 하나)을 깨면 거절한다 — 맺을 때와 같은 검사다(ADR 0039).
    """
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 30))
    sent = payload.model_fields_set
    link = _link(db, relation_id, row)
    if link is not None:
        managed.require_relation_editable(rel.relation_type(db, link.relation))
        if ("valid_from" in sent and payload.valid_from is not None) or (
            "valid_to" in sent and payload.valid_to is not None
        ):
            _require_no_link_period(payload.valid_from, payload.valid_to)
        if payload.evidence_note is not None:
            link.evidence_note = payload.evidence_note
        if payload.properties is not None:
            kind = rel.relation_type(db, link.relation)
            defs = list(
                db.scalars(
                    select(PropertyDef).where(
                        PropertyDef.owner_kind == "relation", PropertyDef.owner_id == kind.id
                    )
                )
            )
            link.properties = validate_properties(
                defs, merge_properties(link.properties or {}, payload.properties)
            )
        audit.record(
            db,
            action="object.relation.update",
            actor=user,
            target_table=links.TABLE,
            target_id=link.id,
            target_label=f"{row.label} · {link.relation}",
            workspace_id=row.owner_workspace_id,
            changes=links.endpoints(link, *_link_labels(db, user, link)),
        )
        db.commit()
        return _link_out(db, user, row.id, link.id)
    edge = _edge(db, relation_id, row)
    _require_other_end_visible(db, user, edge, row)
    managed.require_relation_editable(rel.relation_type(db, edge.relation))
    before = audit.relation_state(edge)

    if "valid_from" in sent or "valid_to" in sent:
        kind = rel.relation_type(db, edge.relation)
        valid_from, valid_to = edges.checked_period(
            kind,
            payload.valid_from if "valid_from" in sent else edge.valid_from,
            payload.valid_to if "valid_to" in sent else edge.valid_to,
        )
        if (valid_from, valid_to) != (edge.valid_from, edge.valid_to):
            edges.require_no_overlap(
                db,
                src_id=edge.src_object_id,
                dst_id=edge.dst_object_id,
                relation=edge.relation,
                valid_from=valid_from,
                valid_to=valid_to,
                skip=edge.id,
            )
            rel.require_cardinality(
                db,
                kind,
                edge.src_object_id,
                edge.dst_object_id,
                valid_from=valid_from,
                valid_to=valid_to,
                skip=edge.id,
            )
            edge.valid_from, edge.valid_to = valid_from, valid_to
    if payload.evidence_note is not None:
        edge.evidence_note = payload.evidence_note
    if payload.properties is not None:
        kind = rel.relation_type(db, edge.relation)
        defs = list(
            db.scalars(
                select(PropertyDef).where(
                    PropertyDef.owner_kind == "relation", PropertyDef.owner_id == kind.id
                )
            )
        )
        merged = merge_properties(edge.properties or {}, payload.properties)
        edge.properties = validate_properties(defs, merged)

    audit.record(
        db,
        action="object.relation.update",
        actor=user,
        target_table="object_relations",
        target_id=edge.id,
        target_label=f"{row.label} · {edge.relation}",
        workspace_id=row.owner_workspace_id,
        # 무엇이 바뀌었나 — 속성 · 근거 · 유효 기간(기간만 바꿔도 그 앞뒤가 남는다). 끝점과
        # 키가 겹치지 않게 따로 싣는다(끝점의 `valid_from` 은 지금 값이다).
        changes={
            **audit.relation_endpoints(edge, *_edge_labels(db, edge)),
            "changed": audit.diff(before, audit.relation_state(edge)),
        },
    )
    edges.flush(db)
    db.commit()
    found = [one for one in _related(db, user, row, at=None) if one.relation_id == edge.id]
    return found[0]


@router.delete("/{type_slug}/{object_id}/relations/{relation_id}", status_code=204)
def remove_relation(
    type_slug: str,
    object_id: uuid.UUID,
    relation_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """관계를 끊는다.

    **엣지는 진짜로 지운다.** 객체와 달리 관계는 그 자체로 기록이 아니라 두 기록
    사이의 말이고, 끊긴 관계를 남겨 두면 「지금 이어져 있나」 를 묻는 모든 질의가
    그 상태를 걸러야 한다. 대신 **감사 로그에 남는다.**
    """
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 31))
    link = _link(db, relation_id, row)
    if link is not None:
        managed.require_relation_editable(rel.relation_type(db, link.relation))
        src_label, dst_label = _link_labels(db, user, link)
        links.remove(
            db,
            user,
            link,
            src_label=src_label,
            dst_label=dst_label,
            workspace_id=row.owner_workspace_id,
        )
        db.commit()
        return
    edge = _edge(db, relation_id, row)
    managed.require_relation_editable(rel.relation_type(db, edge.relation))

    audit.record(
        db,
        action="object.relation.remove",
        actor=user,
        target_table="object_relations",
        target_id=edge.id,
        target_label=f"{row.label} · {edge.relation}",
        workspace_id=row.owner_workspace_id,
        changes=audit.relation_endpoints(edge, *_edge_labels(db, edge)),
    )
    db.delete(edge)
    db.commit()


@router.get(
    "/{type_slug}/{object_id}/relation-proposals", response_model=list[RelationProposalOut]
)
def object_relation_proposals(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[RelationProposalOut]:
    """이 객체에 걸린 **열린 제안** — 양방향, 새것부터(ADR 0042). 저쪽 끝이 지워졌거나 볼 수
    없으면 뺀다(「관련 객체」 와 같다). 줄마다 이 사람이 확정 · 철회할 수 있나."""
    object_type = _profile_type(db, type_slug, object_id)
    row = _visible(db, user, object_type, object_id)
    return [_proposal_out(one) for one in proposals.of_object(db, user, row)]


@router.post(
    "/{type_slug}/{object_id}/relation-proposals", response_model=RelationProposalResultOut
)
def propose_relation(
    type_slug: str,
    object_id: uuid.UUID,
    payload: RelationProposalCreateRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> RelationProposalResultOut:
    """이 객체에서 출발하는 선을 **제안**한다 — 양 끝을 볼 수만 있으면 된다(ADR 0042).

    모양(종류 · 끝 타입 · 속성 · 기간)만 보고 남긴다 — 개수 제약 · 순환 · 기간 겹침은 확정할
    때. 같은 선이 이미 있으면 `connected`, 같은 열린 제안이 있으면 `open`(더 높은 확신도면
    근거 · 확신도를 새 것으로), 거절된 적 있으면 `rejected_before`(언제 누가 왜 — `again`
    으로만 다시)."""
    object_type = _type(db, type_slug)
    src = _visible(db, user, object_type, object_id)
    found = proposals.propose(
        db,
        user,
        proposals.Spec(
            relation=payload.relation,
            src_id=src.id,
            dst_id=payload.dst_object_id,
            properties=payload.properties,
            evidence_note=payload.evidence_note,
            valid_from=payload.valid_from,
            valid_to=payload.valid_to,
            confidence=payload.confidence,
            origin=payload.origin,
            origin_ref=payload.origin_ref,
        ),
        again=payload.again,
    )
    db.commit()
    return _proposal_result(db, user, 0, found, mine=src.id)


def _require_no_link_period(valid_from: date | None, valid_to: date | None) -> None:
    """원 표(부서 · 계정)와 잇는 선(`object_links`)에는 유효 기간이 없다 — 그 선은 늘 유효하다.
    조용히 버리면 사람은 기간을 적은 줄 안다(ADR 0039)."""
    if valid_from is not None or valid_to is not None:
        raise InvalidValue(
            code("OBJECTS", 129),
            "부서 · 계정처럼 원 표를 비추는 객체와 잇는 관계에는 유효 기간을 둘 수 없습니다.",
        )


def _require_other_end_visible(
    db: Session, user: User, edge: ObjectRelation, row: ObjectInstance
) -> None:
    """관계의 저쪽 끝이 **지금 보이고 살아 있나** — 「관련 객체」 가 그 줄을 숨기는 관계다.

    안 보면 고치기가 커밋된 뒤 돌려줄 줄을 못 찾아 500 이었다(`found[0]`, 2026-10-08) —
    저장은 됐는데 화면은 실패로 읽는다. 없는 것과 안 보이는 것을 같은 말로 고치기 전에 막는다.
    """
    other = edge.dst_object_id if edge.src_object_id == row.id else edge.src_object_id
    seen = db.scalar(
        select(ObjectInstance.id).where(
            ObjectInstance.id == other,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if seen is None:
        raise NotFound(code("OBJECTS", 32), "관계를 찾을 수 없습니다.")


def _edge_labels(db: Session, edge: ObjectRelation) -> tuple[str, str]:
    src = db.get(ObjectInstance, edge.src_object_id)
    dst = db.get(ObjectInstance, edge.dst_object_id)
    return (src.label if src else "", dst.label if dst else "")


def _link_out(
    db: Session, user: User, mine: uuid.UUID, link_id: uuid.UUID
) -> RelatedObjectOut:
    found = next(
        (one for one in _related_links(db, user, mine) if one.relation_id == link_id), None
    )
    if found is None:
        # 저쪽 끝(원 표의 행)이 사라졌다 — `next` 가 그대로 터지면 500 이다.
        raise NotFound(code("OBJECTS", 32), "관계를 찾을 수 없습니다.")
    return found


def _link(db: Session, relation_id: uuid.UUID, row: ObjectInstance) -> ObjectLink | None:
    """그 id 가 **이 객체에 걸린 링크**인가. 관계 id 와 링크 id 는 한 자리(`relation_id`)로
    온다 — 화면은 둘을 구별할 이유가 없고, 구별하게 하면 지우는 단추가 둘이 된다."""
    link = db.get(ObjectLink, relation_id)
    if link is None or row.id not in (link.src_id, link.dst_id):
        return None
    return link


def _link_labels(db: Session, user: User, link: ObjectLink) -> tuple[str, str]:
    types = system.types_by_slug(db)
    src = system.other_end(db, user, link, link.dst_id, types)
    dst = system.other_end(db, user, link, link.src_id, types)
    return (src.label if src else "", dst.label if dst else "")


def _edge(db: Session, relation_id: uuid.UUID, row: ObjectInstance) -> ObjectRelation:
    """그 관계가 **이 객체에 걸린 것인가.** 아니면 남의 관계를 남의 화면에서
    끊을 수 있게 된다."""
    edge = db.get(ObjectRelation, relation_id)
    if edge is None or row.id not in (edge.src_object_id, edge.dst_object_id):
        raise NotFound(code("OBJECTS", 32), "관계를 찾을 수 없습니다.")
    return edge


# --- 연도 배정 --------------------------------------------------------------


@router.get("/{type_slug}/{object_id}/years", response_model=list[int])
def list_years(
    type_slug: str,
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[int]:
    """이 객체가 **명시적으로 배정된** 연도들(`temporal_kind='yearly'`)."""
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    return sorted(db.scalars(select(ObjectYear.year).where(ObjectYear.object_id == row.id)))


@router.put("/{type_slug}/{object_id}/years", response_model=list[int])
def set_years(
    type_slug: str,
    object_id: uuid.UUID,
    years: list[int],
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[int]:
    """연도 배정을 **통째로** 정한다.

    부분 수정이 아닌 이유: 배정은 「이 해들」 이라는 하나의 답이고, 한 해를 빼는
    일이 한 해를 더하는 일만큼 흔하다. 통째로 받으면 **화면이 보여 준 것과
    저장되는 것이 같다.**
    """
    object_type = _type(db, type_slug)
    row = _visible(db, user, object_type, object_id)
    access.require_edit(db, user, object_type, row, code_value=code("OBJECTS", 34))
    managed.require_objects_editable(object_type, what="연도를 배정하지")
    if object_type.temporal_kind != "yearly":
        raise Conflict(
            code("OBJECTS", 35),
            f"{object_type.label}은 연도를 배정하는 축이 아닙니다"
            f"(지금 정책: {object_type.temporal_kind}).",
        )

    wanted = sorted({one for one in years if 1900 <= one <= 2999})
    db.query(ObjectYear).filter(ObjectYear.object_id == row.id).delete(
        synchronize_session=False
    )
    for one in wanted:
        db.add(ObjectYear(object_id=row.id, year=one))

    audit.record(
        db,
        action="object.years.set",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes={"years": wanted},
    )
    db.commit()
    return wanted
