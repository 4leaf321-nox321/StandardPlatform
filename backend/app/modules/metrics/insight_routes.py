"""눈여겨볼 것의 창구(ADR 0032) — `/api/insights`.

읽기는 누구나(보이는 지표의 것만 — `insights.visible_metric_ids`), 「그만 보기」 · 지표마다
끄기 · 지금 훑기는 시스템 관리자만. 알림 받기(ADR 0109)는 그 지표의 결론이 보이는 사람이 자기
것만 켜고 끈다. 열람 제한(ADR 0112)으로 그 사람에게 가려진 지표는 알림 받기에서도 없는 지표와
같다(404 — 켜 둔 것의 해제만 된다). 개인 토큰은 `ontology:write` 로 처리한다(`app/main.py` —
처음에는 범위 표에 없어 읽기만 됐다, 2026-10-25 ADR 0032 에서 바꿈). 범위가 있어도 사람의
권한이 그대로 막는다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.metrics import access, alerts, insights
from app.modules.metrics.models import MetricDef, MetricInsight, MetricInsightWatch
from app.modules.metrics.schemas import (
    InsightDismissIn,
    InsightOut,
    InsightScanIn,
    InsightScanOut,
    InsightSettingIn,
    InsightSettingOut,
    InsightsOut,
    InsightWatchedOut,
    InsightWatchIn,
    InsightWatchOut,
)
from app.shared import viewlimits
from app.shared.auth import current_user, require_system_admin
from app.shared.errors import Forbidden, NotFound, code

router = APIRouter(prefix="/insights", tags=["insights"])

KINDS = tuple(insights.KIND_LABELS)


def _out(row: MetricInsight, metric: MetricDef) -> InsightOut:
    past = metric.insights_scanned_at is not None and row.last_seen_at < (
        metric.insights_scanned_at
    )
    return InsightOut(
        id=row.id,
        metric_slug=metric.slug,
        metric_label=metric.label,
        kind=row.kind,
        kind_label=insights.KIND_LABELS.get(row.kind, row.kind),
        recipe=row.recipe,
        recipe_label=alerts.recipe_label(row.recipe),
        title=row.title,
        detail=dict(row.detail or {}),
        score=row.score,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        past=past,
        dismissed=row.dismissed_at is not None,
        held=insights.held_of(row),
        link=insights.link_of(metric.slug, row),
    )


@router.get("", response_model=InsightsOut)
def list_insights(
    metric: str | None = Query(default=None, description="이 지표만(slug)"),
    kind: str | None = Query(default=None, description="change · worse · high · signal"),
    days: int | None = Query(
        default=None, ge=1, le=3650, description="최근 N일에 처음 본 것만"
    ),
    include_past: bool = Query(default=False, description="마지막 훑기에 안 나온 것도"),
    include_dismissed: bool = Query(default=False, description="「그만 보기」 한 것도"),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> InsightsOut:
    """**점수 높은 것부터** — 보이는 지표의 것만(그 지표의 셀이 든 부서를 모두 보는 사람).
    판정 유보(`held`)는 점수와 상관없이 뒤에."""
    metrics_q = select(MetricDef).where(MetricDef.is_active.is_(True))
    if metric:
        metrics_q = metrics_q.where(MetricDef.slug == metric)
    metrics = list(db.scalars(metrics_q))
    visible = insights.visible_metric_ids(db, user, metrics)
    by_id = {one.id: one for one in metrics if one.id in visible}
    if not by_id:
        return InsightsOut(items=[], total=0, scanned_at=None)
    stmt = select(MetricInsight).where(MetricInsight.metric_id.in_(list(by_id)))
    if kind:
        stmt = stmt.where(MetricInsight.kind == kind)
    if days:
        stmt = stmt.where(
            MetricInsight.first_seen_at >= datetime.now(UTC) - timedelta(days=days)
        )
    if not include_dismissed:
        stmt = stmt.where(MetricInsight.dismissed_at.is_(None))
    if not include_past:
        # 마지막 훑기에 다시 나온 것만 — 지표마다 훑은 때가 달라 지표와 이어 견준다.
        stmt = stmt.join(MetricDef, MetricDef.id == MetricInsight.metric_id).where(
            MetricInsight.last_seen_at
            >= func.coalesce(MetricDef.insights_scanned_at, func.now())
        )
    # 같은 줄이 여러 지표에 서면(같은 기록을 같은 분모로 센 지표끼리) 점수 높은 쪽 하나만 —
    # 나머지 지표는 `also` 에. 결론은 지표마다 수백이라 다 읽어 가른다.
    rows = db.scalars(
        stmt.order_by(
            MetricInsight.detail[alerts.HELD].astext.is_not(None),  # 거짓(선 결론)이 앞
            MetricInsight.score.desc(),
            MetricInsight.first_seen_at.desc(),
            MetricInsight.id,
        )
    )
    shown: dict[tuple[str, str], InsightOut] = {}
    for row in rows:
        metric_def = by_id[row.metric_id]
        same = shown.get((row.kind, row.title))
        if same is not None:
            if metric_def.label not in same.also and metric_def.slug != same.metric_slug:
                same.also.append(metric_def.label)
            continue
        shown[(row.kind, row.title)] = _out(row, metric_def)
    scanned = [one.insights_scanned_at for one in by_id.values() if one.insights_scanned_at]
    return InsightsOut(
        items=list(shown.values())[:limit],
        total=len(shown),
        scanned_at=max(scanned) if scanned else None,
    )


@router.put("/{insight_id}/dismissed", response_model=InsightOut)
def dismiss(
    insight_id: uuid.UUID,
    payload: InsightDismissIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> InsightOut:
    """「그만 보기」 — 모두에게서 내려간다. 같은 열쇠는 다시 안 뜬다(새 열쇠는 뜬다). 되돌릴 수
    있다(`dismissed=false`)."""
    row = db.get(MetricInsight, insight_id)
    if row is None:
        raise NotFound(code("METRICS", 90), "그 결론이 없습니다.")
    metric = db.get(MetricDef, row.metric_id)
    assert metric is not None
    row.dismissed_at = datetime.now(UTC) if payload.dismissed else None
    row.dismissed_by_id = user.id if payload.dismissed else None
    db.commit()
    return _out(row, metric)


@router.post("/scan", response_model=InsightScanOut, status_code=202)
def scan_now(
    payload: InsightScanIn,
    _: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> InsightScanOut:
    """지금 훑기 — 작업으로 넣는다(같은 지표의 대기 작업이 있으면 그것). 평소에는 지표를 다시
    센 뒤 저절로 돈다."""
    stmt = select(MetricDef).where(
        MetricDef.is_active.is_(True), MetricDef.insights_off.is_(False)
    )
    if payload.metric:
        stmt = stmt.where(MetricDef.slug == payload.metric)
    metrics = list(db.scalars(stmt))
    if payload.metric and not metrics:
        raise NotFound(
            code("METRICS", 91), f"훑을 지표가 없습니다(꺼졌거나 없음): {payload.metric}"
        )
    queued = sum(1 for one in metrics if insights.request(db, one) is not None)
    db.commit()
    return InsightScanOut(queued=queued)


@router.put("/metrics/{slug}", response_model=InsightSettingOut)
def set_metric(
    slug: str,
    payload: InsightSettingIn,
    _: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> InsightSettingOut:
    """지표마다 훑기를 끄고 켠다 — 결론이 잡음뿐인 지표. 끈 지표의 결론은 「지남」 으로
    남는다."""
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    if metric is None:
        raise NotFound(code("METRICS", 92), f"없는 지표입니다: {slug}")
    metric.insights_off = payload.off
    db.commit()
    return InsightSettingOut(slug=metric.slug, off=metric.insights_off)


# --- 알림 받기(ADR 0109) ------------------------------------------------------------------


@router.get("/watching", response_model=list[InsightWatchedOut])
def watching(
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[InsightWatchedOut]:
    """내가 알림 받는 지표 — 켠 차례. `visible=false` 면 지금은 그 지표의 결론을 볼 수 없어
    알림이 가지 않는다(켜 둔 것은 남는다).

    열람 제한(ADR 0112)으로 그 사람에게 가려진 지표는 싣지 않는다 — 그 사람에게 없는 지표다.
    규칙이 생기기 전에 켜 둔 것은 남고(규칙이 풀리면 다시 온다), slug 로 해제만 된다
    (`set_watch`). 이름을 그대로 싣던 때는 규칙 뒤에도 가려진 지표의 이름이 계속 보였다
    (2026-12-19 점검)."""
    found = list(
        db.execute(
            select(MetricInsightWatch.created_at, MetricDef)
            .join(MetricDef, MetricDef.id == MetricInsightWatch.metric_id)
            .where(MetricInsightWatch.user_id == user.id)
            .order_by(MetricInsightWatch.created_at, MetricDef.slug)
        )
    )
    shown = {one.id for one in access.open_to(user, [metric for _, metric in found])}
    rows = [(since, metric) for since, metric in found if metric.id in shown]
    visible = insights.visible_metric_ids(db, user, [metric for _, metric in rows])
    return [
        InsightWatchedOut(
            slug=metric.slug,
            label=metric.label,
            since=since,
            visible=metric.id in visible,
            insights_off=metric.insights_off,
            is_active=metric.is_active,
        )
        for since, metric in rows
    ]


@router.put("/metrics/{slug}/watch", response_model=InsightWatchOut)
def set_watch(
    slug: str,
    payload: InsightWatchIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> InsightWatchOut:
    """이 지표에 새 눈여겨볼 것이 서면 알려 달라(또는 그만) — 훑기 한 번에 한 통.

    **그 지표의 결론이 보이는 사람만 켠다** — 켜 놓고 아무것도 안 오면 왜인지 모른다. 끄기는
    언제나 된다(못 보게 된 지표의 알림 받기를 치울 수 있어야 한다).

    **열람 제한(ADR 0112)으로 그 사람에게 가려진 지표는 없는 지표와 같다** — 켜기는 없는 지표와
    같은 404(METRICS-94), 끄기는 켜 둔 사람만 된다(그 사람은 이미 알던 지표다 — 안 켠 사람의
    끄기도 404). 지표를 slug 로 바로 찾아 부서 범위용 403(METRICS-93, 이름을 싣는다)을 내던
    때는 slug 를 바꿔 가며 물어 가려진 지표의 이름과 있음을 모을 수 있었다(2026-12-19 점검).
    부서 범위로 결론만 못 보는 지표는 그 사람에게도 있는 지표라 그대로 403 이다."""
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    row = (
        db.scalar(
            select(MetricInsightWatch).where(
                MetricInsightWatch.metric_id == metric.id,
                MetricInsightWatch.user_id == user.id,
            )
        )
        if metric is not None
        else None
    )
    hidden = metric is not None and access.blocked(viewlimits.limits_of(user), metric)
    if (
        metric is None
        or (payload.on and not metric.is_active)
        or (hidden and (payload.on or row is None))
    ):
        raise NotFound(
            code("METRICS", 94), f"알림을 받을 지표가 없습니다(없거나 비활성): {slug}"
        )
    if payload.on and row is None:
        if metric.id not in insights.visible_metric_ids(db, user, [metric]):
            raise Forbidden(
                code("METRICS", 93),
                f"「{metric.label}」 의 눈여겨볼 것은 그 지표의 셀이 든 부서를 모두 보는 "
                "사람에게만 보여 알림을 받을 수 없습니다.",
            )
        # 두 번 눌러 겹쳐 와도 한 줄 — 유일 제약에 걸려 500 이 나지 않게.
        db.execute(
            pg_insert(MetricInsightWatch)
            .values(id=uuid.uuid4(), metric_id=metric.id, user_id=user.id)
            .on_conflict_do_nothing(constraint="uq_metric_insight_watches_pair")
        )
    elif not payload.on and row is not None:
        db.delete(row)
    db.commit()
    return InsightWatchOut(slug=metric.slug, watching=payload.on)
