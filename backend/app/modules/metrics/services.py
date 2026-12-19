"""지표 서비스 — 정의 CRUD · 작업 넣기 · 돌릴 차례 · 홈의 「남은 일」.

## 돌리는 때 셋

- 밤마다: `scripts/recompute_metrics.py --due` 가 `due()` 로 차례인 지표마다 작업 하나를
  넣는다(데이터 소스 동기화와 같은 무늬 — 잠금 하나, 중복 없음, 시킨 사람 없음).
- 적재 뒤: `jobs/kinds.py` 의 적재 종류가 **작업 본문 안에서** `enqueue_for_type` 을
  부른다. 이벤트가 아닌 이유: 워커 프로세스는 `app.main` 을 import 하지 않아 리스너가 비어
  있다.
- 손으로: 화면 · MCP 가 `POST /recompute`.

같은 지표의 작업이 이미 줄에 있으면 **그 작업을 돌려준다** — 적재가 5분마다 와도 작업이
쌓이지 않는다.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.jobs import services as job_services
from app.modules.jobs.models import Job
from app.modules.metrics import access, alerts, compute, query, recipes, schemas
from app.modules.metrics import spec as spec_module
from app.modules.metrics.models import (
    HomeMetric,
    MetricAnalysisResult,
    MetricDef,
    MetricRun,
    MetricSavedAnalysis,
    MetricValue,
)
from app.modules.objects import home
from app.modules.objects.models import ObjectInstance
from app.modules.objects.summary import METRIC_LABELS
from app.modules.ontology.models import ObjectType
from app.modules.ontology.services import require_slug
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared import audit, extensions, viewlimits
from app.shared.errors import AppError, Conflict, NotFound, code
from app.shared.permissions import require_owner_edit

log = logging.getLogger(__name__)

JOB_KIND = "metrics_recompute"
#: 홈의 「남은 일」 이 가리키는 화면.
PAGE = "/metrics"


def get(db: Session, slug: str, user: User | None = None) -> MetricDef:
    """지표 하나 — `user` 를 주면 그 사람에게 가려진 지표(열람 제한, ADR 0112)는 없는 것과
    같다."""
    row = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    if row is None or (user is not None and access.blocked(viewlimits.limits_of(user), row)):
        raise NotFound(code("METRICS", 1), f"지표를 찾을 수 없습니다: {slug}")
    return row


def _type(db: Session, slug: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None:
        raise NotFound(code("METRICS", 2), f"타입을 찾을 수 없습니다: {slug}")
    return found


def _rejected(found: spec_module.Plan) -> AppError:
    return AppError(
        code("METRICS", 3),
        "정의를 저장할 수 없습니다 — " + " / ".join(found.errors),
        status=422,
        details={"errors": found.errors, "warnings": found.warnings},
    )


def plan_out(found: spec_module.Plan) -> schemas.PlanOut:
    return schemas.PlanOut(
        ok=found.ok,
        errors=found.errors,
        warnings=found.warnings,
        rows=found.rows,
        estimated_cells=found.estimated_cells,
        overlap=found.overlap,
        dims=[schemas.DimOut(**vars(one)) for one in found.dims],
        period_from=found.period_from,
        period_to=found.period_to,
        rules=[
            schemas.RulePlanOut(
                name=one.name,
                label=one.label,
                fingerprint=one.fingerprint,
                rules=[
                    schemas.RuleCountOut(
                        label=rule.label,
                        matched=rule.matched,
                        won=rule.won,
                        taken_by=[
                            schemas.RuleTakenOut(rule=index + 1, count=count)
                            for index, count in sorted(rule.taken_by.items())
                        ],
                        blocked=rule.matched > 0 and rule.won == 0,
                    )
                    for rule in one.rules
                ],
                other=one.other,
                other_count=one.other_count,
                seen=one.seen,
                sampled=one.sampled,
            )
            for one in found.rules
        ],
    )


def plan(db: Session, payload: schemas.PlanIn) -> schemas.PlanOut:
    source = _type(db, payload.source_type_slug)
    return plan_out(spec_module.plan(db, source, payload.spec, self_slug=payload.slug))


def out(db: Session, metric: MetricDef) -> schemas.MetricOut:
    """정의 한 줄 — 지어 보고 기준의 이름 · 종류를 붙인다. 안 지어지면 그 이유(`broken`)를."""
    source = db.get(ObjectType, metric.source_type_id)
    spec = spec_module.MetricSpec.model_validate(metric.spec)
    dims: list[schemas.DimOut] = []
    broken: str | None = None
    built: spec_module.Built | None = None
    try:
        built = compute.built_of(db, metric)
        dims = [
            schemas.DimOut(
                name=one.name,
                address=one.address,
                label=one.axis.label,
                kind=one.axis.kind,
                multi=one.axis.multi,
                grain=one.grain,
                target=one.signature[1]
                if one.signature[0] == "ref" and one.signature[1]
                else None,
            )
            for one in built.dims
        ]
    except AppError as caught:
        broken = caught.message
    return schemas.MetricOut(
        id=metric.id,
        slug=metric.slug,
        label=metric.label,
        description=metric.description,
        source_type_slug=source.slug if source else "",
        source_type_label=source.label if source else "",
        spec=dict(metric.spec or {}),
        interval_hours=metric.interval_hours,
        is_active=metric.is_active,
        overlap=metric.overlap,
        measure_label=METRIC_LABELS.get(spec.measure, spec.measure),
        grain=spec.time.grain if spec.time else None,
        cohort_grain=spec.cohort.grain if spec.cohort else None,
        dims=dims,
        broken=broken,
        analyses=recipes.registry.availability(built, broken),
        insights_off=metric.insights_off,
        insights_scanned_at=metric.insights_scanned_at,
        current_run_id=metric.current_run_id,
        last_run_at=metric.last_run_at,
        last_status=metric.last_status,
        last_error=metric.last_error,
        cells=metric.cells,
        stale=query.is_stale(metric),
        created_at=metric.created_at,
        updated_at=metric.updated_at,
    )


def rules_changes(
    before: dict[str, Any] | None, after: spec_module.MetricSpec
) -> dict[str, Any]:
    """규칙 판이 바뀐 규칙 기준 — 감사의 `rules`(`{기준 이름: {from, to}}`, 지문). 계산 기록이
    「이 규칙 판은 누가 언제 저장했나」 를 이것으로 찾는다(`compute.rules_versions`). 바뀐 것이
    없으면 빈 것."""
    old: dict[str, str] = {}
    for one in (before or {}).get("dimensions") or []:
        dim_in = spec_module.DimensionIn.model_validate(one)
        if dim_in.is_rule:
            old[dim_in.name] = spec_module.rules_fingerprint(dim_in)
    new = {
        one.name: spec_module.rules_fingerprint(one) for one in after.dimensions if one.is_rule
    }
    changed = {
        name: {"from": old.get(name), "to": new.get(name)}
        for name in sorted({*old, *new})
        if old.get(name) != new.get(name)
    }
    return {"rules": changed} if changed else {}


def create(db: Session, user: User, payload: schemas.MetricIn) -> MetricDef:
    """정의 하나 — **계획이 통과할 때만.** 부르는 쪽이 커밋한다."""
    slug = require_slug(payload.slug, what="지표 slug")
    if db.scalar(select(MetricDef.id).where(MetricDef.slug == slug)) is not None:
        raise Conflict(code("METRICS", 4), f"같은 slug 의 지표가 이미 있습니다: {slug}")
    source = _type(db, payload.source_type_slug)
    found = spec_module.plan(db, source, payload.spec, self_slug=slug)
    if not found.ok:
        raise _rejected(found)
    row = MetricDef(
        slug=slug,
        label=payload.label,
        description=payload.description,
        source_type_id=source.id,
        spec=payload.spec.model_dump(mode="json"),
        interval_hours=payload.interval_hours,
        is_active=payload.is_active,
        overlap=found.overlap,
        created_by_id=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="metric.defined",
        actor=user,
        target_table="metric_defs",
        target_id=row.id,
        target_label=row.label,
        changes={
            "slug": slug,
            "source": source.slug,
            "estimated_cells": found.estimated_cells,
            **rules_changes(None, payload.spec),
        },
    )
    return row


def update(
    db: Session, user: User, metric: MetricDef, payload: schemas.MetricPatch
) -> MetricDef:
    changes: dict[str, Any] = {}
    if payload.spec is not None:
        source = db.get(ObjectType, metric.source_type_id)
        if source is None:
            raise AppError(
                code("METRICS", 10), "원천 타입이 없어 정의를 고칠 수 없습니다.", status=422
            )
        found = spec_module.plan(db, source, payload.spec, self_slug=metric.slug)
        if not found.ok:
            raise _rejected(found)
        changes.update(rules_changes(metric.spec, payload.spec))
        metric.spec = payload.spec.model_dump(mode="json")
        metric.overlap = found.overlap
        changes["spec"] = True
    for name in ("label", "description", "interval_hours", "is_active"):
        value = getattr(payload, name)
        if value is not None and value != getattr(metric, name):
            changes[name] = {"from": getattr(metric, name), "to": value}
            setattr(metric, name, value)
    if changes:
        audit.record(
            db,
            action="metric.updated",
            actor=user,
            target_table="metric_defs",
            target_id=metric.id,
            target_label=metric.label,
            changes=changes,
        )
    return metric


def delete(db: Session, user: User, metric: MetricDef) -> None:
    """지운다 — 다른 지표의 분모면 거절. 실행 · 셀은 외래키가 따라 지운다."""
    users = [
        one.slug
        for one in db.scalars(select(MetricDef).where(MetricDef.id != metric.id))
        if ((one.spec or {}).get("denominator") or {}).get("metric") == metric.slug
    ]
    if users:
        raise Conflict(
            code("METRICS", 5),
            f"「{metric.label}」 은 다른 지표의 분모라 지울 수 없습니다: {', '.join(users)}",
        )
    audit.record(
        db,
        action="metric.deleted",
        actor=user,
        target_table="metric_defs",
        target_id=metric.id,
        target_label=metric.label,
        changes={"slug": metric.slug, "cells": metric.cells},
    )
    db.delete(metric)


# --- 돌리기 ---------------------------------------------------------------------


#: 이 까닭으로 넣은 작업은 **전부** 다시 센다 — 사람이 「다시 세기」 를 누른 것은 지금 값을
#: 의심한다는 뜻이다. 타이머 · 적재 뒤 · 정의 저장은 되면 바뀐 기간만(정의가 바뀌었으면 정의
#: 지문이 달라 어차피 전량이다, `incremental.plan`). **데이터 이관**(`migration`, ADR 0104)도
#: 전량 — 이관은 꾸러미의 「고친 때」 를 그대로 두어, 바뀐 기간을 고친 때로 찾는 증분은 들어온
#: 기록을 못 본다.
FULL_REASONS = frozenset({"manual", "migration"})


def pending_recompute(db: Session, slug: str) -> Job | None:
    return job_services.pending_for(db, JOB_KIND, slugs=[slug])


def queued_recompute(db: Session, slug: str) -> Job | None:
    """줄에서 **아직 기다리는** 같은 지표의 작업 — 도는 것은 뺀다."""
    found = pending_recompute(db, slug)
    return found if found is not None and found.status == "queued" else None


def enqueue_recompute(
    db: Session, metric: MetricDef, *, user: User | None, reason: str
) -> Job:
    """작업 하나 — 같은 지표의 작업이 **줄에서 기다리고** 있으면 그것을. 부르는 쪽이 커밋한다.

    **도는 중인 작업에는 합치지 않는다** — 그 계산은 이미 원천을 읽기 시작해 그 뒤에 들어온
    적재를 못 본다. 합치면 적재 뒤 계산이 사라져 다음 타이머(하루 단위면 다음 밤)까지 값이
    낡았다(2026-10-08). 새 작업은 자문 잠금에서 앞 계산이 끝나기를 기다린다.

    기다리는 것이 바뀐 기간만 셀 작업인데 이번 까닭이 전량이면(사람의 「다시 세기」) 그 작업을
    전량으로 올린다 — **아직 안 집혔을 때만**(조건부로 고쳐, 그 사이 워커가 집었으면 새로
    넣는다)."""
    existing = queued_recompute(db, metric.slug)
    if existing is not None and reason in FULL_REASONS and not existing.params.get("full"):
        done = db.execute(
            sql_update(Job)
            .where(Job.id == existing.id, Job.status == "queued")
            .values(params={**(existing.params or {}), "full": True})
        )
        db.refresh(existing)
        if not extensions.rows_changed(done):
            existing = None  # 그 사이 워커가 집었다 — 그 계산은 바뀐 기간만 센다
    if existing is not None:
        return existing
    return job_services.enqueue(
        db,
        kind=JOB_KIND,
        params={"slugs": [metric.slug], "reason": reason},
        user=user,
        workspace_id=None,
    )


def enqueue_for_type(db: Session, type_id: uuid.UUID, *, reason: str) -> list[Job]:
    """이 타입을 원천으로 쓰는 켜진 지표마다 작업 하나 — 적재 작업의 본문이 부른다. 줄에서
    기다리는 것이 있으면 안 넣는다(도는 것은 이 적재를 못 보므로 넣는다)."""
    out: list[Job] = []
    for metric in db.scalars(
        select(MetricDef)
        .where(MetricDef.source_type_id == type_id, MetricDef.is_active.is_(True))
        .order_by(MetricDef.slug)
    ):
        if queued_recompute(db, metric.slug) is None:
            out.append(enqueue_recompute(db, metric, user=None, reason=reason))
    return out


#: 타이머는 몇 분 흩뜨려 깬다 — 그만큼은 봐준다(안 그러면 「6시간마다」 가 7시간마다가 된다).
DUE_GRACE = timedelta(minutes=15)
#: 「N일마다 밤」 — 밤 시간이면 지난 밤에서 이만큼만 지나도 차례다(밤 시간은 하루 한 번이다).
NIGHT_EARLY = timedelta(hours=20)
#: 밤을 놓쳤으면(서버가 꺼져 있었다) 이만큼 지난 뒤 아무 때나 따라잡는다.
NIGHT_MISSED = timedelta(hours=6)


def due(db: Session, now: datetime | None = None, *, nightly: bool = False) -> list[MetricDef]:
    """타이머가 돌릴 차례 — **타이머는 매시간 깬다.** `nightly` 는 지금이 밤 시간인가.

    - **하루 미만 주기**(6시간 …): 마지막 계산에서 그만큼 지났으면 — 낮에도.
    - **날 단위 주기**(매일 밤 · N일마다 밤): **밤 시간에만**, 타이머가 마지막으로 넣은 때
      (`scheduled_at`)에서 N밤이 지났으면. 계산이 끝난 때와 견주지 않는다 — 그러면 오늘 밤
      타이머가 어제 끝난 시각보다 몇 분 일찍 깨는 밤은 건너뛰어 이틀에 한 번꼴로 셀 수 있었고,
      낮에 적재로 다시 센 날은 그 밤 계산이 밀렸다. 한 번도 안 넣었으면 다음 밤에.
    - **밤을 놓쳤으면**(서버가 꺼져 있었다) 아무 때나 따라잡는다 — 그 뒤로는 다시 밤에.
    """
    now = now or datetime.now(UTC)
    out: list[MetricDef] = []
    for metric in db.scalars(
        select(MetricDef)
        .where(MetricDef.is_active.is_(True), MetricDef.interval_hours > 0)
        .order_by(MetricDef.slug)
    ):
        if metric.interval_hours < 24:
            every = timedelta(hours=metric.interval_hours)
            if metric.last_run_at is None or metric.last_run_at + every - DUE_GRACE <= now:
                out.append(metric)
            continue
        nights = timedelta(days=metric.interval_hours // 24)
        if metric.scheduled_at is None:
            if nightly:
                out.append(metric)
            continue
        since = now - metric.scheduled_at
        if (nightly and since >= nights - NIGHT_EARLY) or since >= nights + NIGHT_MISSED:
            out.append(metric)
    return out


def _mark_failed(
    db: Session, metric_id: uuid.UUID, job_id: uuid.UUID | None, message: str
) -> None:
    """실패를 **새 트랜잭션**으로 적는다 — 롤백된 계산과 섞이지 않게. 옛 값은 그대로다."""
    metric = db.get(MetricDef, metric_id)
    if metric is None:
        return
    now = datetime.now(UTC)
    db.add(
        MetricRun(
            metric_id=metric.id, job_id=job_id, status="failed", finished_at=now, error=message
        )
    )
    metric.last_status = "failed"
    metric.last_error = message
    db.commit()


def _check_alerts(db: Session, metric_id: uuid.UUID, slug: str) -> dict[str, int]:
    """계산이 커밋된 뒤 그 지표의 경보(ADR 0016). **경보는 계산을 실패로 만들지 않는다** —
    경보마다의 실패는 `alerts.check_one` 이 경보에 적고, 여기까지 온 것(DB 가 끊김 등)은
    로그만."""
    try:
        return alerts.after_recompute(db, metric_id)
    except job_services.Cancelled:
        # 빼앗긴 작업(`Lost`)의 커밋 앞 검사는 여기서 삼키면 안 된다 — 삼키면 다음 지표를
        # 계속 돈다. 이어받은 워커가 이 지표부터 다시 센다.
        db.rollback()
        raise
    except Exception:
        db.rollback()
        log.exception("경보 확인 실패: %s", slug)
        return {"alerts": 0, "new": 0}


def _request_insights(db: Session, metric_id: uuid.UUID, slug: str) -> bool:
    """다시 센 지표의 「눈여겨볼 것」 훑기를 작업으로 넣는다(ADR 0032) — 계산 안에서 돌리지
    않는다. **넣다가 실패해도 계산은 성공이다**(다음 계산이 다시 넣는다)."""
    from app.modules.metrics import insights

    try:
        metric = db.get(MetricDef, metric_id)
        if metric is None:
            return False
        queued = insights.request(db, metric)
        db.commit()
        return queued is not None
    except job_services.Cancelled:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        log.exception("눈여겨볼 것 훑기를 못 넣었습니다: %s", slug)
        return False


#: 경보 · 눈여겨볼 것을 다시 보지 않은 계산의 말 — 작업 결과(`runs[].rescan_note`)에 남는다.
NO_RESCAN = (
    "바뀐 기록이 없고 닫힌 기간 · 분모가 지난 계산과 같아 "
    "경보 · 눈여겨볼 것을 다시 보지 않았습니다"
)


def needs_rescan(run: MetricRun, before: dict[str, Any] | None) -> bool:
    """이 계산 뒤에 경보 · 눈여겨볼 것을 **다시 볼 까닭이 있나** — `before` 는 지난 계산(그
    지표의 마지막 성공 실행)의 `stats`.

    다시 안 보는 것은 셋이 다 같을 때뿐이다: 바뀐 기간만 센 계산이 **바뀐 기록 0건**이고,
    **닫힌 기간의 선**(`closed_before` — 워터마크의 날짜에서 굳는 날 수를 뺀 날)이 같고, 분모
    지표가 그 사이 다시 안 세어졌다(`denominator_run`). 셀이 그대로여도 기간이 닫히면 결과가
    바뀌고(열린 기간은 판정에 안 든다), 비율의 분모가 바뀌어도 바뀐다. 예전에는 늘 다시 봤다 —
    매시간 도는 지표가 하루 스물네 번, 바뀐 것 없이 경보를 다 돌리고 훑기(지표마다 600초까지)를
    넣었다(2026-12-05 점검). 지난 계산이 그 칸들이 생기기 전의 것이면 다시 본다(모르는 것은
    「같다」 로 읽지 않는다)."""
    if run.mode != "incremental" or before is None:
        return True
    # 다시 센 기간이 없다 = 바뀐 기록 0건(`incremental.plan` 이 그때만 빈 목록을 준다).
    if run.periods is None or run.periods:
        return True
    stats = run.stats or {}
    closed = stats.get("closed_before")
    if closed is None or before.get("closed_before") != closed:
        return True
    return bool(before.get("denominator_run") != stats.get("denominator_run"))


def run_recompute(
    db: Session,
    slugs: list[str],
    *,
    job_id: uuid.UUID | None,
    progress: Callable[[str, int, int], None],
    full: bool = True,
) -> dict[str, Any]:
    """지표들을 차례로 — **지표마다 커밋.** 하나가 실패해도 나머지는 돌고, 끝에 실패를 모아
    작업을 실패로 만든다(성공한 것의 새 값은 이미 들어가 있다). `full` 이 아니면 되는 지표는
    바뀐 기간만 센다."""
    runs: list[dict[str, Any]] = []
    failed: list[str] = []
    for index, slug in enumerate(slugs):
        progress("지표", index, len(slugs))
        metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
        if metric is None:
            failed.append(f"{slug}: 없는 지표")
            runs.append({"slug": slug, "status": "failed", "error": "없는 지표"})
            continue
        started = perf_counter()
        # 지난 계산의 `stats` — 이 계산이 커밋하면 지표가 새 실행을 가리키므로 먼저 읽어 둔다.
        last = db.get(MetricRun, metric.current_run_id) if metric.current_run_id else None
        before = dict(last.stats or {}) if last is not None and last.status == "ok" else None
        try:
            run = compute.run_one(db, metric, job_id=job_id, progress=progress, full=full)
        except job_services.Cancelled:
            db.rollback()
            raise
        except AppError as caught:
            db.rollback()
            message = f"[{caught.code}] {caught.message}"
            _mark_failed(db, metric.id, job_id, message)
            failed.append(f"{slug}: {message}")
            runs.append({"slug": slug, "status": "failed", "error": message})
            continue
        except Exception as caught:
            db.rollback()
            log.exception("지표 계산 실패: %s", slug)
            message = f"{type(caught).__name__}: {caught}"[:2000]
            _mark_failed(db, metric.id, job_id, message)
            failed.append(f"{slug}: {message}")
            runs.append({"slug": slug, "status": "failed", "error": message})
            continue
        seconds = round(perf_counter() - started, 3)
        rescan = needs_rescan(run, before)
        if rescan:
            progress("경보", index, len(slugs))
        runs.append(
            {
                "slug": slug,
                "status": "ok",
                "mode": run.mode,
                "note": run.note,
                "rows": run.rows,
                "cells": run.cells,
                "seconds": seconds,
                "error": None,
                "alerts": (
                    _check_alerts(db, metric.id, slug) if rescan else {"alerts": 0, "new": 0}
                ),
                "insights": _request_insights(db, metric.id, slug) if rescan else False,
                "rescanned": rescan,
                **({} if rescan else {"rescan_note": NO_RESCAN}),
            }
        )
    if failed:
        raise AppError(
            code("METRICS", 6),
            f"지표 {len(failed)}개의 계산이 실패했습니다 — " + " / ".join(failed)[:1500],
        )
    return {"applied": True, "runs": runs}


# --- 홈의 「남은 일」 · 서버 화면의 「쌓인 것」 -------------------------------------------


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """조용히 멎은 지표를 홈이 말한다 — 시스템 관리자에게만(지표 정의는 그들의 것이다)."""
    if not viewer.is_system_admin:
        return []
    active = list(db.scalars(select(MetricDef).where(MetricDef.is_active.is_(True))))
    now = datetime.now(UTC)
    failed = sum(1 for one in active if one.last_status == "failed")
    never = sum(1 for one in active if one.last_run_at is None)
    stale = sum(
        1
        for one in active
        if one.last_run_at is not None and one.interval_hours > 0 and query.is_stale(one, now)
    )
    items: list[extensions.MaintenanceItem] = []
    if failed:
        items.append(
            extensions.MaintenanceItem(
                key="metric_failed",
                label="계산에 실패한 지표",
                count=failed,
                link=PAGE,
                severity="warning",
            )
        )
    if stale:
        items.append(
            extensions.MaintenanceItem(
                key="metric_stale",
                label="오래 안 센 지표(주기의 세 배)",
                count=stale,
                link=PAGE,
                severity="warning",
            )
        )
    if never:
        items.append(
            extensions.MaintenanceItem(
                key="metric_never_computed",
                label="아직 한 번도 안 센 지표",
                count=never,
                link=PAGE,
            )
        )
    return items


def stats(db: Session) -> list[extensions.StatItem]:
    defs = db.scalar(select(func.count()).select_from(MetricDef)) or 0
    cells = db.scalar(select(func.coalesce(func.sum(MetricDef.cells), 0))) or 0
    return [
        extensions.StatItem(label="지표", count=int(defs)),
        extensions.StatItem(label="지표 셀", count=int(cells)),
    ]


def values_count(db: Session, metric: MetricDef) -> int:
    """지금 실행의 셀 수(표에서 센다) — 시험과 점검이 `cells` 와 맞춰 본다."""
    cells_run = metric.cells_run_id or metric.current_run_id
    if cells_run is None:
        return 0
    return int(
        db.scalar(
            select(func.count())
            .select_from(MetricValue)
            .where(MetricValue.metric_id == metric.id, MetricValue.run_id == cells_run)
        )
        or 0
    )


def profile_facts(db: Session, user: User | None = None) -> list[extensions.ProfileFact]:
    """자기소개의 「지표」(ADR 0019) — 미리 세어 둔 것이 무엇인가. 지표는 자주 생기고 지워져서
    낡음 표시로 쓰지 않는다(소개가 지표마다 낡으면 아무도 안 고친다). `user` 를 주면 그
    사람에게 가려진 지표(ADR 0112)는 이름도 싣지 않는다."""
    rows = list(
        db.scalars(
            select(MetricDef).where(MetricDef.is_active.is_(True)).order_by(MetricDef.label)
        )
    )
    labels = [one.label for one in (access.open_to(user, rows) if user is not None else rows)]
    if not labels:
        return []
    shown = " · ".join(labels[:10]) + (
        f" · 그 밖에 {len(labels) - 10}개" if len(labels) > 10 else ""
    )
    return [extensions.ProfileFact(key="metrics", label="지표", lines=[shown], marks={})]


# --- 부서 홈 ------------------------------------------------------------------------


def home_pins(db: Session, metric: MetricDef) -> list[HomeMetric]:
    return list(db.scalars(select(HomeMetric).where(HomeMetric.metric_id == metric.id)))


def pin_home(
    db: Session,
    user: User,
    metric: MetricDef,
    *,
    workspace: Workspace,
    split: str | None,
    position: int | None,
) -> HomeMetric:
    """부서 홈에 올린다(이미 있으면 나눌 기준 · 자리만 고친다) — **그 부서의 관리자만**, 뷰를
    홈에 올리는 것과 같은 규칙이다. 자리는 그 부서 홈의 뷰와 같은 줄에서 센다."""
    require_owner_edit(db, user, workspace.id, what="부서 홈", code_value=code("METRICS", 45))
    if split and compute.built_of(db, metric).dim(split) is None:
        raise Conflict(
            code("METRICS", 46),
            f"「{split}」 은 이 지표의 기준이 아닙니다 — 정의의 기준 이름 중 하나로 나눕니다.",
        )
    found = db.scalar(
        select(HomeMetric).where(
            HomeMetric.workspace_id == workspace.id, HomeMetric.metric_id == metric.id
        )
    )
    if found is None:
        found = HomeMetric(
            workspace_id=workspace.id,
            metric_id=metric.id,
            home_order=home.next_order(db, workspace.id),
            created_by_id=user.id,
        )
        db.add(found)
    found.split = split or None
    db.flush()
    if position is not None:
        home.place(db, workspace.id, found, position)
    audit.record(
        db,
        action="metric.home",
        actor=user,
        target_table="metric_defs",
        target_id=metric.id,
        target_label=metric.slug,
        workspace_id=workspace.id,
        changes={"on_home": True, "split": found.split, "home_order": found.home_order},
    )
    return found


def _move_home_pins(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    """부서 통폐합 — 홈에 올린 지표를 받는 부서 홈으로. 받는 쪽에 같은 지표가 이미 있으면
    옮기지 않고 지운다(부서마다 지표 하나는 한 번만 선다). 자리는 받는 쪽 끝에 붙인다."""
    have = set(
        db.scalars(select(HomeMetric.metric_id).where(HomeMetric.workspace_id == target))
    )
    moved = 0
    for pin in list(db.scalars(select(HomeMetric).where(HomeMetric.workspace_id == source))):
        if pin.metric_id in have:
            db.delete(pin)
        else:
            pin.workspace_id = target
            pin.home_order = home.next_order(db, target)
            have.add(pin.metric_id)
        moved += 1
        db.flush()
    return moved


def _move_saved_analyses(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    """부서 통폐합 — 부서와 함께 쓰는 저장한 분석을 받는 부서로(ADR 0119). 홈에 있던 것은 받는
    쪽 홈 끝에 붙인다. 이름은 만든 사람마다 유일하므로 부서가 바뀌어도 부딪치지 않는다."""
    moved = 0
    for row in list(
        db.scalars(
            select(MetricSavedAnalysis)
            .where(MetricSavedAnalysis.workspace_id == source)
            .order_by(
                MetricSavedAnalysis.home_order.asc().nulls_last(), MetricSavedAnalysis.name
            )
        )
    ):
        on_home = row.home_order is not None
        row.workspace_id = target
        row.home_order = None
        db.flush()
        if on_home:
            row.home_order = home.next_order(db, target)
            db.flush()
        moved += 1
    return moved


#: 통폐합의 종류 이름 — 멤버(부서 모듈 `workspaces/services.own_content`) · 객체
#: (`objects/services.workspace_content`). 남긴 결과의 열람 범위를 따라 바꿀지를 이 둘이
#: 정한다.
_MEMBERS_KIND = "members"
_OBJECTS_KIND = "objects"


def _objects_went_elsewhere(db: Session, source: uuid.UUID, target_slug: str) -> bool:
    """이 원본의 **앞선** 통폐합 가운데 객체를 다른 부서(`target_slug` 가 아닌 곳)로 옮긴 것이
    있나 — 통폐합 기록(`workspace.reassigned` 의 changes: 받을 부서 slug · 종류마다 옮긴
    수)으로 본다. 부서 slug 는 바뀌지 않는다(부서 수정은 이름 · 설명 · 보관만)."""
    earlier = db.scalars(
        select(AuditEntry.changes).where(
            AuditEntry.action == audit.WORKSPACE_REASSIGNED, AuditEntry.target_id == source
        )
    )
    return any(
        (one.get("moved") or {}).get(_OBJECTS_KIND) and one.get("target") != target_slug
        for one in earlier
    )


def _follow_kept_scopes(
    db: Session, source: uuid.UUID, target: uuid.UUID, moved: Mapping[str, int]
) -> dict[str, int]:
    """부서 통폐합을 다 옮긴 뒤 — **남긴 결과의 열람 범위**(`scope`)에 적힌 원본 부서 id 를
    받을 부서 id 로 바꾼다(겹치면 하나로). 바꾼 결과 수를 `kept_results` 로 돌려준다.

    남긴 결과는 남길 때 보이던 부서를 id 글자로 적고, 그 부서를 지금 **모두** 가진 사람에게만
    연다(`kept.opens` — 남긴 사람도 예외가 없다). 통폐합이 원본의 멤버를 모두 옮기면 그 id 를
    가진 사람이 아무도 없어, 남긴 사람을 포함해 시스템 관리자 말고는 아무도 못 열었다 — 「남긴
    결과 보기」 는 가려진 수만 보였다(ADR 0119 는 분석만 옮겼다, 2026-12-19 점검). 그 부서와
    함께 쓰는 분석에 딸린 것만이 아니라 원본 id 가 든 결과 **전부**다 — 개인 분석 · 다른 부서와
    함께 쓰는 분석에 남긴 것도 남긴 사람의 소속을 그대로 적었다.

    **원본이 다 비었을 때만 바꾼다** — 이번 통폐합이 멤버나 객체를 받을 부서로 옮겼고, 이제
    원본에 멤버도 객체(지운 것 포함)도 없다.

    - 객체를 남기고 멤버만 옮겼으면 그 수를 이룬 객체는 아직 원본 부서에 있다 — 받을 부서
      사람은 그 객체를 못 보므로 계속 가린다(시스템 관리자는 연다, 결과는 그대로 있다).
    - 멤버를 남겼으면 그 사람들이 계속 연다 — 바꾸면 오히려 그들이 못 연다.
    - 원본의 객체를 **앞선 통폐합으로 다른 부서에** 넘겼으면 바꾸지 않는다 — 그 수를 이룬
      객체는 그 부서에 있고, 셀은 다음 계산 때까지 원본 부서 몫으로 남아 그 뒤에 남긴 수에도
      들어 있다. 같은 받을 부서로 나눠 옮겼으면(객체 먼저, 멤버 나중) 바꾼다.

    객체가 없는 부서(지표만 보는 부서)는 멤버만 옮겨도 바꾼다 — 남길 때 그 부서 몫의 셀이
    없었다. 일괄 수정으로 객체의 부서를 하나씩 바꿔 내보낸 것은 가려내지 못한다 — 범위는
    처음부터 부서 이름표라 객체를 따라가지 않았다(객체가 떠난 뒤에도 그 부서의 새 구성원이
    연다).

    **남긴 사람의 부서(`view_limits.mine`)도 같은 조건에서 함께 바꾼다**(2026-12-20). 객체를
    가리는 열람 제한이 하나라도 걸린 사람은 소유 부서 예외 때문에 남길 때의 소속을 적고, 그
    부서를 모두 가진 사람에게만 연다(`kept._sees_as_much`). 범위만 바꾸면 옮겨 간 남긴 사람도
    원본 id 를 못 가져 자기 결과를 못 열었다. 원본이 비었으면 원본의 객체는 받을 부서로
    넘어갔거나 처음부터 없었으니, 받을 부서 구성원은 소유 부서 예외로 같은 객체를 본다.

    커밋하지 않는다 — 통폐합의 한 트랜잭션이다(`WorkspaceContent.follow`)."""
    if not (moved.get(_MEMBERS_KIND) or moved.get(_OBJECTS_KIND)):
        return {}
    held = db.scalar(
        select(WorkspaceMember.id).where(WorkspaceMember.workspace_id == source).limit(1)
    ) or db.scalar(
        select(ObjectInstance.id).where(ObjectInstance.owner_workspace_id == source).limit(1)
    )
    receiving = db.get(Workspace, target)
    if held is not None or receiving is None:
        return {}
    if _objects_went_elsewhere(db, source, receiving.slug):
        return {}
    old, new = str(source), str(target)
    rows = db.execute(
        select(
            MetricAnalysisResult.id,
            MetricAnalysisResult.scope,
            MetricAnalysisResult.view_limits,
        ).where(
            or_(
                MetricAnalysisResult.scope.contains([old]),
                MetricAnalysisResult.view_limits["mine"].contains([old]),
            )
        )
    ).all()
    for result_id, scope, limits in rows:
        values: dict[str, Any] = {}
        if old in (scope or []):
            values["scope"] = sorted({new if one == old else one for one in scope or []})
        if isinstance(limits, dict) and old in (limits.get("mine") or []):
            mine = sorted({new if one == old else one for one in limits["mine"]})
            values["view_limits"] = {**limits, "mine": mine}
        db.execute(
            sql_update(MetricAnalysisResult)
            .where(MetricAnalysisResult.id == result_id)
            .values(**values)
        )
    return {"kept_results": len(rows)} if rows else {}


def workspace_content(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceContent]:
    """부서 통폐합 때 옮길 것 — **홈에 올린 지표**와 **부서와 함께 쓰는 저장한 분석**(ADR
    0119 — 0118 에서 빠졌었다). 빠뜨리면 원본 부서를 지울 때 말없이 사라진다(외래키가 CASCADE
    다). 남긴 결과의 열람 범위는 옮길 종류가 아니라 다 옮긴 뒤 따라 바꾼다
    (`_follow_kept_scopes` — 저장한 분석의 줄에 단다, 고르지 않아도 불린다)."""
    count = (
        db.scalar(
            select(func.count())
            .select_from(HomeMetric)
            .where(HomeMetric.workspace_id == workspace_id)
        )
        or 0
    )
    return [
        extensions.WorkspaceContent(
            kind="home_metrics", label="홈의 지표", count=int(count), move=_move_home_pins
        ),
        extensions.WorkspaceContent(
            kind="saved_analyses",
            label="함께 쓰는 저장한 분석",
            count=int(
                db.scalar(
                    select(func.count())
                    .select_from(MetricSavedAnalysis)
                    .where(MetricSavedAnalysis.workspace_id == workspace_id)
                )
                or 0
            ),
            move=_move_saved_analyses,
            follow=_follow_kept_scopes,
        ),
    ]


def workspace_reference(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceReference]:
    """부서 삭제 확인 — **함께 쓰는 저장한 분석 · 그 분석에 남긴 결과 · 홈의 지표.** 셋 다
    막는다.

    외래키가 CASCADE 라 DB 는 막지 않고 부서와 함께 지운다. 등록하지 않았을 때는 확인 창이
    「지워도 잃는 자료가 없습니다」 라고 말했고, 지표만 보는 부서를 지우면 분석과 남긴 결과가
    말없이 사라졌다 — 만든 사람이 멀쩡히 있어도, 그리고 남긴 결과는 다시 셀 수 없는 그때의
    답이라 되살릴 길이 백업뿐이다(2026-12-19 점검). 먼저 자료 이동(`workspace_content`)으로
    다른 부서에 넘기거나 하나씩 정리한 뒤에 지운다. 남긴 결과는 저장한 분석과 함께 옮겨 가므로
    따로 옮길 종류는 없다 — 무엇이 사라지는지 알리려고 센다."""
    shared = select(MetricSavedAnalysis.id).where(
        MetricSavedAnalysis.workspace_id == workspace_id
    )
    analyses = db.scalar(select(func.count()).select_from(shared.subquery())) or 0
    kept = 0
    if analyses:
        kept = (
            db.scalar(
                select(func.count())
                .select_from(MetricAnalysisResult)
                .where(MetricAnalysisResult.saved_id.in_(shared))
            )
            or 0
        )
    pins = (
        db.scalar(
            select(func.count())
            .select_from(HomeMetric)
            .where(HomeMetric.workspace_id == workspace_id)
        )
        or 0
    )
    return [
        extensions.WorkspaceReference(
            table="metric_saved_analyses",
            label="함께 쓰는 저장한 분석",
            count=int(analyses),
            blocks_delete=True,
        ),
        extensions.WorkspaceReference(
            table="metric_analysis_results",
            label="함께 쓰는 저장한 분석의 남긴 결과",
            count=int(kept),
            blocks_delete=True,
        ),
        extensions.WorkspaceReference(
            table="home_metrics", label="홈의 지표", count=int(pins), blocks_delete=True
        ),
    ]


def unpin_home(db: Session, user: User, metric: MetricDef, *, workspace: Workspace) -> None:
    require_owner_edit(db, user, workspace.id, what="부서 홈", code_value=code("METRICS", 45))
    found = db.scalar(
        select(HomeMetric).where(
            HomeMetric.workspace_id == workspace.id, HomeMetric.metric_id == metric.id
        )
    )
    if found is None:
        raise NotFound(code("METRICS", 47), "그 부서 홈에 올라가 있지 않은 지표입니다.")
    db.delete(found)
    audit.record(
        db,
        action="metric.home",
        actor=user,
        target_table="metric_defs",
        target_id=metric.id,
        target_label=metric.slug,
        workspace_id=workspace.id,
        changes={"on_home": False},
    )
