"""데이터 이관(ADR 0104) — 시스템 관리자만. 셋 다 **작업**이다(202).

    POST /api/migration/export                 꾸러미 내보내기 → 결과 파일은 GET
    /api/jobs/{id}/download POST /api/migration/import                 꾸러미 올리기 →
    계획(아무것도 안 바꾼다) POST /api/migration/plans/{job_id}/apply   미리 본 계획 적용 —
    부서 맞춤표 · 지문

**토큰(PAT)에는 열지 않는다** — 쓰기 범위를 등록하지 않았으므로 어떤 토큰으로도 이 경로를 부를
수 없다(`shared/scopes.py` 「모르는 것은 막는다」). 설치의 데이터 전부를 파일로 내보내거나
덮어쓰는 일이라, AI · 스크립트가 할 일이 아니라 사람이 화면에서 하거나 서버에서
`scripts/migration.py` 로 한다. 일반 적용 경로(`POST /api/jobs/{id}/apply`)도 이 계획은 받지
않는다(`jobs.routes._require_generic_apply` · `HUMAN_ONLY_KINDS`).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.bundles import export as bundle_export
from app.modules.jobs import routes as jobs_routes
from app.modules.jobs import services as job_services
from app.modules.jobs.schemas import JobOut
from app.modules.migration.schemas import ApplyIn, ExportIn
from app.modules.workspaces.models import Workspace
from app.shared.auth import require_system_admin
from app.shared.errors import AppError, Conflict, NotFound, code

router = APIRouter(prefix="/migration", tags=["migration"])

PLAN_KIND = "migration_plan"


@router.post("/export", response_model=JobOut, status_code=202)
def export_package(
    payload: ExportIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> JobOut:
    """꾸러미 내보내기 — 작업(`migration_export`)이 된다. 결과는 `{format, counts: {types,
    relation_types, objects, relations, aliases, documents, attachments, file_bytes, metrics,
    slides, slide_templates}, warnings}`, 파일은 `GET /api/jobs/{id}/download`
    (`<slug>-이관-<YYYYmmdd-HHMM>.zip`)."""
    if payload.groups:
        # 없는 묶음은 넣는 순간에 — 워커가 돌 때 거절하면 사람은 몇 분 뒤에야 본다.
        bundle_export.groups_of(db, payload.groups)
    job = job_services.enqueue(
        db,
        kind="migration_export",
        params=payload.model_dump(mode="json"),
        user=user,
        workspace_id=None,
    )
    db.commit()
    db.refresh(job)
    return jobs_routes._out(db, job)


@router.post("/import", response_model=JobOut, status_code=202)
def import_package(
    file: UploadFile = File(description="이관 꾸러미(zip, `sp-migration/1`)"),
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> JobOut:
    """꾸러미 올리기 — 계획 작업(`migration_plan`)이 된다. 아무것도 바꾸지 않는다. 결과는
    `{format, source, fingerprint, counts: {objects, relations, documents, attachments:
    {create, update, unchanged}}, definitions, types, workspaces, conflicts, warnings,
    errors, missing_restrictions}` — `errors` 가 있으면 적용할 수 없다(충돌도 `errors` 에
    오른다). `missing_restrictions` 는 이 설치에 없는 열람 제한(ADR 0112)이다 — 적용하면 그
    객체 · 칸이 이 설치의 모두에게 보인다(화면의 확인 창 · 서버 명령이 확인을 받는다)."""
    name = file.filename or ""
    if not name.lower().endswith(".zip"):
        raise AppError(
            code("MIGRATION", 10),
            f"이관 꾸러미(zip)만 업로드할 수 있습니다: {name or '이름 없음'}",
            status=422,
        )
    job = jobs_routes.submit(
        db, user, kind=PLAN_KIND, params={}, upload=file, workspace_slug=None
    )
    return jobs_routes._out(db, job)


@router.post("/plans/{job_id}/apply", response_model=JobOut, status_code=202)
def apply_plan(
    job_id: uuid.UUID,
    payload: ApplyIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> JobOut:
    """미리 본 계획을 적용한다 — 적용 작업(`migration_apply`, 계획의 자식)이 된다. 보낸 지문이
    계획의 지문과 다르면 409(그 계획을 본 것이 아니다). 워커가 적용 직전에 계획을 다시 세워 그
    사이 이 설치가 바뀌었으면 거절한다(다시 미리 본다). 결과는 `counts` 아래 절마다 `{created,
    updated, unchanged}` 와 `warnings`."""
    plan_job = job_services.get_visible(db, user, job_id)
    if plan_job.kind != PLAN_KIND:
        raise NotFound(code("MIGRATION", 11), "데이터 이관의 계획 작업이 아닙니다.")
    result = plan_job.result or {}
    if plan_job.status == "done" and result.get("fingerprint") != payload.fingerprint:
        raise Conflict(
            code("MIGRATION", 12),
            "보낸 지문이 이 계획의 것과 다릅니다 — 계획을 다시 불러와 확인한 뒤 적용하세요.",
            details={"expected_fingerprint": payload.fingerprint},
        )
    targets = sorted({one for one in payload.workspace_map.values() if one})
    if targets:
        known = set(db.scalars(select(Workspace.slug).where(Workspace.slug.in_(targets))))
        unknown = [one for one in targets if one not in known]
        if unknown:
            raise AppError(
                code("MIGRATION", 13),
                "부서 맞춤표의 부서가 이 설치에 없습니다: " + ", ".join(unknown),
                status=422,
                details={"unknown": unknown},
            )
    made = job_services.make_apply(
        db, user, plan_job, extra={"workspace_map": dict(payload.workspace_map)}
    )
    db.commit()
    db.refresh(made)
    return jobs_routes._out(db, made)
