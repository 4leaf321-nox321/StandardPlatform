"""이관 꾸러미 내보내기(ADR 0104) — 이 설치의 데이터를 **id 그대로** zip 하나로.

정의는 묶음 내보내기의 정의 부분(`bundles.export.definitions_of`)을 그대로 쓴다 — 받는 쪽은
정의 가져오기(`ontology/importer`)로 맞춘다. 두 벌로 고르면 같은 설치에서 낸 정의가 길마다
달라진다. 객체 · 관계 · 문서 · 첨부는 묶음과 달리 **식별자가 아니라 id 로** 싣는다 — 문서 속
링크(`/o/<타입>/<id>`) · 그림(`photo:<첨부 id>`) · 장표의 주제가 받는 쪽에서 그대로 산다.

## 안 담는 것

계정 · 토큰 · 설정 · 작업 · 알림 · 감사(변경 이력) · 문서의 지난 판 · 지운 객체와 끊긴 선(무덤)
· 원 표(부서 · 계정)와 이은 선 · 사람마다의 저장한 보기. 담지 않은 것은 경고로 수를 말한다.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.modules.actions.models import ObjectAction
from app.modules.bundles import export as bundle_export
from app.modules.files.models import Attachment
from app.modules.flows.models import StateFlow
from app.modules.mentions.models import DocumentNameLink
from app.modules.metrics.models import MetricDef
from app.modules.migration import package
from app.modules.objects.models import (
    ObjectAlias,
    ObjectDocument,
    ObjectInstance,
    ObjectLink,
    ObjectRelation,
    ObjectYear,
    SavedView,
)
from app.modules.ontology.models import NavGroup, ObjectType
from app.modules.rules.models import DataRule
from app.modules.slides.models import Slide, SlideTemplate
from app.modules.workspaces.models import Workspace
from app.shared import filestore
from app.shared.batches import any_of
from app.shared.errors import Conflict, code

Progress = Callable[[str, int, int], None]

#: 한 번에 읽는 줄 수 — DB 커서에서 이만큼씩 받아 쓴다.
BATCH = 2000


def _quiet(_stage: str, _done: int, _total: int) -> None:
    return None


def source_head(db: Session) -> str | None:
    """이 DB 의 마이그레이션 머리 — 표가 없으면(모델로 세운 시험 DB) 코드의 머리."""
    from app import schema_version

    try:
        with db.begin_nested():
            found = db.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:
        found = None
    return str(found) if found else schema_version.code_head()


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def pick_types(db: Session, groups: list[str]) -> tuple[list[ObjectType], set[str]]:
    """내보낼 타입과 정의에 실을 사이드바 묶음 — `groups` 를 비우면 전부(원 표를 비추는 타입
    빼고). 고른 묶음은 **아래 묶음까지** 내보낸다(사이드바에서 「연구」 를 고른 사람은 그 아래
    「논문」 · 「저자」 도 고른 것이다). 고른 묶음의 **상위 묶음**은 정의에만 싣는다 — 받는
    쪽에 상위가 없으면 묶음이 설 자리가 없다."""
    if not groups:
        types = list(
            db.scalars(
                select(ObjectType)
                .where(ObjectType.kind_class != "system")
                .order_by(ObjectType.sort_order, ObjectType.slug)
            )
        )
        return types, set(db.scalars(select(NavGroup.slug)))
    picked = bundle_export.groups_of(db, groups)
    every = list(db.scalars(select(NavGroup)))
    by_id = {one.id: one for one in every}
    children: dict[uuid.UUID, list[NavGroup]] = {}
    for one in every:
        if one.parent_id is not None:
            children.setdefault(one.parent_id, []).append(one)
    inside: dict[uuid.UUID, NavGroup] = {}
    todo = list(picked)
    while todo:
        one = todo.pop()
        if one.id in inside:
            continue
        inside[one.id] = one
        todo.extend(children.get(one.id, []))
    slugs = {one.slug for one in inside.values()}
    for one in picked:
        current = by_id.get(one.parent_id) if one.parent_id else None
        while current is not None and current.slug not in slugs:
            slugs.add(current.slug)
            current = by_id.get(current.parent_id) if current.parent_id else None
    return bundle_export.types_in(db, list(inside.values())), slugs


def export_package(
    db: Session,
    out: Path,
    *,
    groups: list[str],
    files: bool = True,
    extras: list[str] | None = None,
    progress: Progress = _quiet,
    limit: int | None = None,
    on_too_big: Callable[[int, int], Exception] | None = None,
) -> dict[str, Any]:
    """꾸러미를 `out` 에 쓴다 — 결과(`{format, counts, warnings}`)를 돌려준다. 읽기만 한다."""
    wanted_extras = [one for one in (extras or []) if one in package.EXTRAS]
    unknown = sorted(set(extras or []) - set(package.EXTRAS))
    if unknown:
        raise Conflict(
            code("MIGRATION", 3),
            f"모르는 덧붙임입니다: {', '.join(unknown)} — "
            f"되는 것: {', '.join(package.EXTRAS)}",
        )
    progress("정의", 0, 0)
    types, group_slugs = pick_types(db, groups)
    if not types:
        raise Conflict(
            code("MIGRATION", 4), "내보낼 타입이 없습니다 — 묶음을 다시 선택하세요."
        )
    found = bundle_export.definitions_of(db, types, group_slugs)
    warnings: list[str] = []
    if found.outside:
        warnings.append(
            "꾸러미 밖 타입을 가리키는 참조 칸이 있습니다 — 가져오는 설치에 그 타입 · 객체가 "
            "없으면 "
            "정의가 "
            "거절되거나 값이 끊깁니다: " + ", ".join(found.outside[:10])
        )
    type_ids = [one.id for one in types]
    slug_of = {one.id: one.slug for one in types}
    kinds = [one["slug"] for one in found.ontology["relation_types"]]
    workspaces = {one.id: one for one in db.scalars(select(Workspace))}
    settings = get_settings()

    writer = package.Writer(out, limit=limit, on_too_big=on_too_big)
    try:
        writer.write_json(package.DEFINITIONS, found.ontology)
        counts: dict[str, int] = {
            "types": len(found.ontology["types"]),
            "relation_types": len(kinds),
            "objects": 0,
            "relations": 0,
            "aliases": 0,
            "documents": 0,
            "attachments": 0,
            "file_bytes": 0,
            "metrics": 0,
            "slides": 0,
            "slide_templates": 0,
        }
        total = int(
            db.scalar(
                select(func.count())
                .select_from(ObjectInstance)
                .where(
                    ObjectInstance.type_id.in_(type_ids), ObjectInstance.deleted_at.is_(None)
                )
            )
            or 0
        )
        used_workspaces: set[uuid.UUID] = set()
        for object_type in types:
            _objects(
                db, writer, object_type, workspaces, used_workspaces, counts, progress, total
            )
        writer.write_json(
            package.WORKSPACES,
            [
                {"slug": workspaces[one].slug, "name": workspaces[one].name}
                for one in sorted(used_workspaces, key=lambda w: workspaces[w].slug)
            ],
        )
        _relations(db, writer, type_ids, kinds, counts, progress)
        _documents(db, writer, type_ids, counts, progress)
        shas = _attachments(db, writer, type_ids, counts, progress)
        if files:
            _files(writer, shas, counts, warnings, progress)
        if "metrics" in wanted_extras:
            _metrics(db, writer, types, slug_of, counts, warnings)
        if "slides" in wanted_extras:
            _slides(db, writer, type_ids, slug_of, counts, warnings)
        warnings.extend(_left_out(db, type_ids, kinds, files=files))
        exported_at = datetime.now(UTC).isoformat(timespec="seconds")
        from app import version

        writer.close(
            {
                "format": package.FORMAT,
                "source": {
                    "app_slug": settings.app_slug,
                    "app_name": settings.app_name,
                    "version": version.current(),
                    "head": source_head(db),
                    "exported_at": exported_at,
                },
                "groups": list(groups),
                "files": files,
                "extras": wanted_extras,
                "counts": counts,
            }
        )
    except BaseException:
        writer.abort()
        out.unlink(missing_ok=True)
        raise
    progress("마침", 1, 1)
    return {
        "format": package.FORMAT,
        "counts": counts,
        "warnings": warnings,
        "groups": list(groups),
        "files": files,
        "extras": wanted_extras,
        "exported_at": exported_at,
    }


def _objects(
    db: Session,
    writer: package.Writer,
    object_type: ObjectType,
    workspaces: dict[uuid.UUID, Workspace],
    used: set[uuid.UUID],
    counts: dict[str, int],
    progress: Progress,
    total: int,
) -> None:
    """한 타입의 살아 있는 객체 — DB 커서에서 `BATCH` 씩 받아 별칭 · 연도를 붙여 쓴다."""
    lines = writer.lines(f"{package.OBJECTS_DIR}{package.file_part(object_type.slug)}-")
    statement = (
        select(
            ObjectInstance.id,
            ObjectInstance.key,
            ObjectInstance.label,
            ObjectInstance.description,
            ObjectInstance.status,
            ObjectInstance.properties,
            ObjectInstance.owner_workspace_id,
            ObjectInstance.valid_from_year,
            ObjectInstance.valid_to_year,
            ObjectInstance.human_edits,
            ObjectInstance.previous_keys,
            ObjectInstance.created_at,
            ObjectInstance.updated_at,
        )
        .where(ObjectInstance.type_id == object_type.id, ObjectInstance.deleted_at.is_(None))
        .order_by(ObjectInstance.created_at, ObjectInstance.id)
        .execution_options(yield_per=BATCH)
    )
    for part in db.execute(statement).partitions():
        ids = [row.id for row in part]
        names: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for alias in db.scalars(
            select(ObjectAlias)
            .where(any_of(ObjectAlias.object_id, ids))
            .order_by(ObjectAlias.created_at, ObjectAlias.id)
        ):
            names.setdefault(alias.object_id, []).append(
                {
                    "kind": alias.kind,
                    "value": alias.value,
                    "source": alias.source,
                    "note": alias.note,
                    "verified": alias.verified_at is not None,
                    "verified_at": _iso(alias.verified_at),
                }
            )
        years: dict[uuid.UUID, list[int]] = {}
        for object_id, year in db.execute(
            select(ObjectYear.object_id, ObjectYear.year).where(
                any_of(ObjectYear.object_id, ids)
            )
        ):
            years.setdefault(object_id, []).append(int(year))
        for row in part:
            workspace = (
                workspaces.get(row.owner_workspace_id) if row.owner_workspace_id else None
            )
            if workspace is not None:
                used.add(workspace.id)
            lines.write(
                {
                    "id": str(row.id),
                    "type": object_type.slug,
                    "key": row.key,
                    "label": row.label,
                    "description": row.description or "",
                    "status": row.status,
                    "properties": row.properties or {},
                    "aliases": names.get(row.id, []),
                    "workspace": workspace.slug if workspace is not None else None,
                    "valid_from_year": row.valid_from_year,
                    "valid_to_year": row.valid_to_year,
                    "years": sorted(years.get(row.id, [])),
                    "human_edits": row.human_edits or {},
                    "previous_keys": row.previous_keys or [],
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
            )
            counts["aliases"] += len(names.get(row.id, []))
        counts["objects"] += len(part)
        progress(f"객체 {object_type.slug}", counts["objects"], total)
    lines.close()


def _relations(
    db: Session,
    writer: package.Writer,
    type_ids: list[uuid.UUID],
    kinds: list[str],
    counts: dict[str, int],
    progress: Progress,
) -> None:
    """양끝이 꾸러미 안의 살아 있는 객체인 선 — 실은 관계 종류만. 끝 객체를 이어 붙여 거른다
    (id 목록으로 거르면 바인드 변수가 객체 수만큼 든다 — 묶음 내보내기의 ⚠️)."""
    if not kinds:
        return
    src = aliased(ObjectInstance)
    dst = aliased(ObjectInstance)
    lines = writer.lines(package.RELATIONS_DIR)
    edge = ObjectRelation
    statement = (
        select(
            edge.id,
            edge.relation,
            edge.src_object_id,
            edge.dst_object_id,
            edge.properties,
            edge.evidence_note,
            edge.valid_from,
            edge.valid_to,
            edge.pinned_revision,
            edge.pinned_at,
            edge.created_at,
            edge.updated_at,
        )
        .join(src, src.id == edge.src_object_id)
        .join(dst, dst.id == edge.dst_object_id)
        .where(
            src.type_id.in_(type_ids),
            src.deleted_at.is_(None),
            dst.type_id.in_(type_ids),
            dst.deleted_at.is_(None),
            edge.relation.in_(kinds),
        )
        .order_by(edge.created_at, edge.id)
        .execution_options(yield_per=BATCH)
    )
    for part in db.execute(statement).partitions():
        for row in part:
            lines.write(
                {
                    "id": str(row.id),
                    "relation": row.relation,
                    "src": str(row.src_object_id),
                    "dst": str(row.dst_object_id),
                    "properties": row.properties or {},
                    "evidence_note": row.evidence_note or "",
                    "valid_from": row.valid_from.isoformat() if row.valid_from else None,
                    "valid_to": row.valid_to.isoformat() if row.valid_to else None,
                    "pinned_revision": row.pinned_revision,
                    "pinned_at": _iso(row.pinned_at),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
            )
        counts["relations"] += len(part)
        progress("관계", counts["relations"], 0)
    lines.close()


def _documents(
    db: Session,
    writer: package.Writer,
    type_ids: list[uuid.UUID],
    counts: dict[str, int],
    progress: Progress,
) -> None:
    """문서 칸의 **지금 본문**만 — 지난 판은 안 담는다(사용자 결정, ADR 0104)."""
    lines = writer.lines(package.DOCUMENTS_DIR)
    statement = (
        select(
            ObjectDocument.object_id,
            ObjectDocument.key,
            ObjectDocument.body,
            ObjectDocument.updated_at,
        )
        .join(ObjectInstance, ObjectInstance.id == ObjectDocument.object_id)
        .where(ObjectInstance.type_id.in_(type_ids), ObjectInstance.deleted_at.is_(None))
        .order_by(ObjectDocument.object_id, ObjectDocument.key)
        .execution_options(yield_per=200)
    )
    for part in db.execute(statement).partitions():
        for row in part:
            lines.write(
                {
                    "object_id": str(row.object_id),
                    "key": row.key,
                    "body": row.body or "",
                    "updated_at": _iso(row.updated_at),
                }
            )
        counts["documents"] += len(part)
        progress("문서", counts["documents"], 0)
    lines.close()


def _attachments(
    db: Session,
    writer: package.Writer,
    type_ids: list[uuid.UUID],
    counts: dict[str, int],
    progress: Progress,
) -> dict[str, str]:
    """꾸러미 객체에 붙은 첨부(지우지 않은 것) — sha256 → 저장 경로(본체를 담을 때 쓴다)."""
    lines = writer.lines("", single=package.ATTACHMENTS)
    owners = select(ObjectInstance.id).where(
        ObjectInstance.type_id.in_(type_ids), ObjectInstance.deleted_at.is_(None)
    )
    one = Attachment
    statement = (
        select(
            one.id,
            one.owner_table,
            one.owner_id,
            one.owner_field,
            one.original_name,
            one.content_type,
            one.media,
            one.width,
            one.height,
            one.size_bytes,
            one.sha256,
            one.relative_path,
            one.created_at,
        )
        .where(
            one.owner_table == "objects",
            one.owner_id.in_(owners),
            one.deleted_at.is_(None),
        )
        .order_by(one.created_at, one.id)
        .execution_options(yield_per=BATCH)
    )
    shas: dict[str, str] = {}
    for part in db.execute(statement).partitions():
        for row in part:
            lines.write(
                {
                    "id": str(row.id),
                    "owner_table": row.owner_table,
                    "owner_id": str(row.owner_id),
                    "owner_field": row.owner_field,
                    "original_name": row.original_name,
                    "content_type": row.content_type,
                    "media": row.media,
                    "width": row.width,
                    "height": row.height,
                    "size_bytes": row.size_bytes,
                    "sha256": row.sha256,
                    "created_at": _iso(row.created_at),
                }
            )
            shas.setdefault(row.sha256, row.relative_path)
        counts["attachments"] += len(part)
        progress("첨부", counts["attachments"], 0)
    lines.close()
    return shas


def _files(
    writer: package.Writer,
    shas: dict[str, str],
    counts: dict[str, int],
    warnings: list[str],
    progress: Progress,
) -> None:
    """첨부 파일 본체 — 같은 내용은 한 번. 저장소에 없는 것(백업에서 파일스토어를 안 되살림)은
    빼고 수를 말한다 — 가져오는 설치는 그 첨부를 건너뛴다."""
    missing = 0
    for index, (sha, relative) in enumerate(shas.items()):
        path = filestore.resolve(relative)
        if path is None:
            missing += 1
            continue
        with path.open("rb") as handle:
            counts["file_bytes"] += writer.write_stream(f"{package.FILES_DIR}{sha}", handle)
        if index % 50 == 0:
            progress("첨부 파일", index, len(shas))
    if missing:
        warnings.append(
            f"첨부 파일 {missing:,}개가 저장소에 없어 본체를 담지 못했습니다 — 가져오는 "
            "설치는 그 "
            "첨부를 건너뜁니다(파일스토어가 함께 복구됐는지 확인하세요)"
        )


def _metrics(
    db: Session,
    writer: package.Writer,
    types: list[ObjectType],
    slug_of: dict[uuid.UUID, str],
    counts: dict[str, int],
    warnings: list[str],
) -> None:
    """지표 **정의**만 — 값(셀)은 받는 쪽이 다시 센다."""
    rows = list(
        db.scalars(
            select(MetricDef)
            .where(MetricDef.source_type_id.in_([one.id for one in types]))
            .order_by(MetricDef.slug)
        )
    )
    carried = {one.slug for one in rows}
    out = []
    for one in rows:
        denominator = ((one.spec or {}).get("denominator") or {}).get("metric")
        if denominator and denominator not in carried:
            warnings.append(
                f"지표 {one.slug} 의 분모({denominator})가 꾸러미 밖입니다 — 가져오는 설치에 "
                "없으면 "
                "그 "
                "지표는 건너뜁니다"
            )
        out.append(
            {
                "slug": one.slug,
                "label": one.label,
                "description": one.description or "",
                "source_type_slug": slug_of[one.source_type_id],
                "spec": one.spec or {},
                "interval_hours": one.interval_hours,
                "is_active": one.is_active,
                "created_at": _iso(one.created_at),
                "updated_at": _iso(one.updated_at),
            }
        )
    writer.write_json(package.METRICS, out)
    counts["metrics"] = len(out)


def _slides(
    db: Session,
    writer: package.Writer,
    type_ids: list[uuid.UUID],
    slug_of: dict[uuid.UUID, str],
    counts: dict[str, int],
    warnings: list[str],
) -> None:
    """장표 틀(주제 타입이 꾸러미 안인 것)과 그 틀의 장표(지우지 않은 것). 주인은 받는 쪽에서
    적용한 관리자가 된다."""
    templates = list(
        db.scalars(
            select(SlideTemplate)
            .where(SlideTemplate.subject_type_id.in_(type_ids))
            .order_by(SlideTemplate.name)
        )
    )
    slides = (
        list(
            db.scalars(
                select(Slide)
                .where(
                    Slide.template_id.in_([one.id for one in templates]),
                    Slide.deleted_at.is_(None),
                )
                .order_by(Slide.created_at, Slide.id)
            )
        )
        if templates
        else []
    )
    writer.write_json(
        package.SLIDES,
        {
            "templates": [
                {
                    "id": str(one.id),
                    "name": one.name,
                    "description": one.description or "",
                    "subject_type_slug": slug_of[one.subject_type_id],
                    "rows": one.rows,
                    "cols": one.cols,
                    "areas": one.areas or [],
                    "created_at": _iso(one.created_at),
                    "updated_at": _iso(one.updated_at),
                }
                for one in templates
            ],
            "slides": [
                {
                    "id": str(one.id),
                    "template_id": str(one.template_id),
                    "subject_id": str(one.subject_id) if one.subject_id else None,
                    "title": one.title,
                    "content": one.content or {},
                    "created_at": _iso(one.created_at),
                    "edited_at": _iso(one.edited_at),
                }
                for one in slides
            ],
        },
    )
    counts["slide_templates"] = len(templates)
    counts["slides"] = len(slides)
    if any(one.subject_id is None for one in slides):
        warnings.append("주제가 없는 장표도 그대로 담았습니다(주제 객체가 영구 삭제된 것)")


def _left_out(
    db: Session, type_ids: list[uuid.UUID], kinds: list[str], *, files: bool
) -> list[str]:
    """일부러 안 담은 것의 수 — 받는 쪽이 「왜 없지」 를 묻기 전에."""
    out: list[str] = []
    live = select(ObjectInstance.id).where(
        ObjectInstance.type_id.in_(type_ids), ObjectInstance.deleted_at.is_(None)
    )
    links = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectLink)
            .where((ObjectLink.src_id.in_(live)) | (ObjectLink.dst_id.in_(live)))
        )
        or 0
    )
    if links:
        out.append(
            f"원 표(부서 · 계정)와 이은 선 {links:,}개는 담지 않았습니다 — 계정은 옮기지 "
            "않으므로 "
            "가져온 설치에서 다시 연계합니다"
        )
    views = int(
        db.scalar(
            select(func.count()).select_from(SavedView).where(SavedView.type_id.in_(type_ids))
        )
        or 0
    )
    if views:
        out.append(
            f"저장한 보기 {views:,}개는 사람마다의 것이라 담지 않았습니다(계정을 옮기지 "
            "않는다)"
        )
    rules = int(
        db.scalar(
            select(func.count()).select_from(DataRule).where(DataRule.type_id.in_(type_ids))
        )
        or 0
    )
    if rules:
        out.append(
            f"데이터 규칙 {rules:,}개는 담지 않았습니다 — 가져온 설치에서 다시 만듭니다(그 "
            "설치의 일하는 방식이다, ADR 0120)"
        )
    flows = int(
        db.scalar(
            select(func.count()).select_from(StateFlow).where(StateFlow.type_id.in_(type_ids))
        )
        or 0
    )
    if flows:
        out.append(
            f"상태 흐름 {flows:,}개와 그 변경 기록은 담지 않았습니다 — 가져온 설치에서 다시 "
            "정합니다(그 설치의 일하는 방식이다, ADR 0121)"
        )
    actions = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectAction)
            .where(ObjectAction.type_id.in_(type_ids))
        )
        or 0
    )
    if actions:
        out.append(
            f"행동 {actions:,}개와 그 실행 기록은 담지 않았습니다 — 가져온 설치에서 다시 "
            "정합니다(그 설치의 일하는 방식이다, ADR 0121)"
        )
    names = int(
        db.scalar(
            select(func.count())
            .select_from(DocumentNameLink)
            .join(ObjectInstance, ObjectInstance.id == DocumentNameLink.object_id)
            .where(ObjectInstance.type_id.in_(type_ids), DocumentNameLink.status != "open")
        )
        or 0
    )
    if names:
        out.append(
            f"문서 속 이름의 판단(연결 · 아님) {names:,}개는 담지 않았습니다 — 가져온 설치가 "
            "본문에서 이름을 다시 찾고 그 설치에서 다시 정합니다(ADR 0122)"
        )
    if kinds:
        src = aliased(ObjectInstance)
        dst = aliased(ObjectInstance)
        dropped = int(
            db.scalar(
                select(func.count())
                .select_from(ObjectRelation)
                .join(src, src.id == ObjectRelation.src_object_id)
                .join(dst, dst.id == ObjectRelation.dst_object_id)
                .where(
                    src.type_id.in_(type_ids),
                    src.deleted_at.is_(None),
                    dst.deleted_at.is_(None),
                    (dst.type_id.not_in(type_ids)) | (ObjectRelation.relation.not_in(kinds)),
                )
            )
            or 0
        )
        if dropped:
            out.append(
                f"끝이 꾸러미 밖인 관계 {dropped:,}개는 담지 않았습니다 — 그 묶음도 함께 "
                "선택하세요"
            )
    if not files:
        out.append(
            "첨부 파일 본체를 담지 않았습니다 — 가져오는 설치의 저장소에 같은 내용이 없으면 "
            "그 첨부는 "
            "건너뜁니다"
        )
    out.append("변경 이력(감사) · 문서의 지난 판 · 지운 객체는 옮기지 않습니다(ADR 0104)")
    return out


def record_export(db: Session, actor: Any, result: dict[str, Any]) -> None:
    """내보내기의 요약 한 줄(`migration.export`) — 설치의 데이터 전부가 파일로 나간 일이다.
    `actor` 가 없으면(서버의 스크립트) 「시스템」 으로 남는다."""
    from app.shared import audit

    audit.record(
        db,
        summary=True,
        action="migration.export",
        actor=actor,
        target_table="migration",
        target_id=None,
        target_label=", ".join(result.get("groups") or []) or "전부",
        changes={
            "counts": result.get("counts") or {},
            "groups": result.get("groups") or [],
            "files": result.get("files", True),
            "extras": result.get("extras") or [],
        },
    )
