"""AI 활용 현황(ADR 0115) — **수만** 센다. AI 가 넣은 것이 얼마나 쓰이고 얼마나 고쳐지나.

「AI 로 온톨로지 · 데이터를 만든다」 를 말로만 하면 그 효과를 아무도 모른다. 이미 남는
기록으로 넷을 센다:

1. **통로마다 만든 수** — 달마다 화면 · 정제 키트 · MCP · 토큰 · 작업이 만든 객체 · 관계 수
   (감사 기록의 통로. 줄마다 안 남긴 묶음 적재는 그 묶음 한 줄의 수로).
2. **사람이 고친 몫** — 기계(화면이 아닌 통로)가 만든 객체 가운데, 만든 뒤 30일 안에 사람이
   화면에서 칸을 고친 것(`objects.human_edits`). 칸마다 마지막 고친 때만 남아 **하한**이다.
   확신도(키트의 `_confidence` → 근거의 `confidence`, ADR 0110)가 있으면 구간마다 같은 몫 —
   「확신도 0.9 이상은 정말 덜 고쳐지나」 의 보정 곡선이다.
3. **계획을 적용했나** — 최근 30일(작업 보관 기간) 계획 가운데 적용 · 취소 · 실패 · 기다림 ·
   버려짐(파일 보관 기간이 지나 적용할 수 없는 것).
4. **추천을 따랐나** — 검토함 결정의 출처마다(`review.accuracy_by_origin`).

이름 · 값은 싣지 않는다. 쓰기가 적은 설치에서는 수가 작아 뜻이 없다 — 화면이 그렇게 말한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, exists, select, text
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.jobs import kinds
from app.modules.jobs.models import Job
from app.modules.jobs.services import counts_as_apply
from app.modules.review import services as review

CHANNEL_LABELS = {
    "screen": "화면(로그인)",
    "kit": "정제 키트",
    "mcp": "MCP(AI)",
    "gateway": "HWAX 게이트웨이",
    "token": "토큰(스크립트)",
    "datasource": "데이터 소스",
    "job": "작업(화면에서 업로드한 파일 · 예약 실행)",
    "other": "그 밖의 통로",
}
"""감사 기록의 통로를 사람 말로. 키트 · MCP 는 `X-Client` 로 스스로 밝히고, 작업은 넣은 요청의
통로를 이어받는다(마이그레이션 0112 뒤). 그 전의 작업 기록은 「작업」 이다."""

_CHANNEL_SQL = """
CASE
  WHEN a.actor_client = 'sp-pipeline' THEN 'kit'
  WHEN a.actor_client = 'sp-mcp' THEN 'mcp'
  WHEN a.actor_client = 'hwax-gateway' THEN 'gateway'
  WHEN a.actor_token IS NOT NULL THEN 'token'
  WHEN a.actor_client IS NOT NULL THEN 'other'
  WHEN a.request_id = '-' AND a.changes ? '_datasource' THEN 'datasource'
  WHEN a.request_id = '-' THEN 'job'
  ELSE 'screen'
END
"""

MONTHS = 6
CORRECT_DAYS = 30
"""「만든 뒤 며칠 안에 고쳤나」 — 그 날수가 다 지난 객체만 센다."""
CORRECT_WINDOW_DAYS = 120
"""고친 몫을 셀 객체를 만든 기간 — 오늘 앞 `CORRECT_DAYS` ~ 이 날수."""
PLAN_DAYS = 30
"""계획을 셀 기간 — 끝난 작업은 이만큼만 남는다(`job_ttl_days`)."""


@dataclass
class ChannelMonth:
    month: str
    channel: str
    label: str
    objects: int
    relations: int


@dataclass
class Corrected:
    key: str
    label: str
    made: int
    corrected: int


@dataclass
class PlanLine:
    channel: str
    label: str
    planned: int = 0
    applied: int = 0
    cancelled: int = 0
    failed: int = 0
    waiting: int = 0
    abandoned: int = 0
    working: int = 0


@dataclass
class Usage:
    months: list[str]
    made: list[ChannelMonth]
    corrected: list[Corrected]
    calibration: list[Corrected]
    plans: list[PlanLine]
    review: list[review.Accuracy]
    window: str
    notes: list[str] = field(default_factory=list)


def report(db: Session, user: User, *, now: datetime | None = None) -> Usage:
    now = now or datetime.now(UTC)
    months = _months(now)
    since = datetime.strptime(months[0], "%Y-%m").replace(tzinfo=UTC)
    made = _made(db, since)
    until = now - timedelta(days=CORRECT_DAYS)
    start = now - timedelta(days=CORRECT_WINDOW_DAYS)
    corrected, calibration = _corrected(db, start, until)
    usage = Usage(
        months=months,
        made=made,
        corrected=corrected,
        calibration=calibration,
        plans=_plans(db, now),
        review=review.accuracy_by_origin(db, user),
        window=f"{start.astimezone():%Y-%m-%d} ~ {until.astimezone():%Y-%m-%d}",
    )
    usage.notes.append(
        f"사람이 수정한 비율은 최솟값입니다 — 칸마다 마지막으로 수정한 때만 남고, 만든 뒤 "
        f"{CORRECT_DAYS}일 안에 화면(로그인)에서 수정한 것만 셉니다."
    )
    if sum(one.made for one in corrected) < 100:
        usage.notes.append(
            "화면 밖에서 만든 객체가 100건이 안 됩니다 — 수정 비율 · 확신도 구간은 아직 "
            "의미가 없습니다."
        )
    if not calibration:
        usage.notes.append(
            "확신도가 있는 객체가 없습니다 — 정제 키트가 행마다 확신도를 근거로 보내야 "
            "확신도 구간이 표시됩니다(줄마다 기록을 남기지 않는 일괄 가져오기는 근거도 남지 "
            "않습니다)."
        )
    return usage


def _months(now: datetime) -> list[str]:
    year, month = now.year, now.month
    out = []
    for _ in range(MONTHS):
        out.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return out[::-1]


def _made(db: Session, since: datetime) -> list[ChannelMonth]:
    rows = db.execute(
        text(
            f"""
            WITH counted AS (
              SELECT a.created_at, {_CHANNEL_SQL} AS channel,
                     CASE WHEN a.action = 'object.create' THEN 1 ELSE 0 END AS objects,
                     CASE WHEN a.action = 'object.relation.add' THEN 1 ELSE 0 END AS relations
              FROM audit_entries a
              WHERE a.action IN ('object.create', 'object.relation.add')
                AND a.created_at >= :since
              UNION ALL
              SELECT a.created_at, {_CHANNEL_SQL},
                     COALESCE((a.changes->>'objects_create')::int, 0),
                     COALESCE((a.changes->>'relations_create')::int, 0)
              FROM audit_entries a
              WHERE a.action = 'bundle.import' AND a.changes->>'audit' = 'summary'
                AND a.created_at >= :since
            )
            SELECT to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, channel,
                   SUM(objects), SUM(relations)
            FROM counted GROUP BY 1, 2 ORDER BY 1, 2
            """
        ),
        {"since": since},
    )
    return [
        ChannelMonth(
            month=month,
            channel=channel,
            label=CHANNEL_LABELS.get(channel, channel),
            objects=int(objects or 0),
            relations=int(relations or 0),
        )
        for month, channel, objects, relations in rows
    ]


def _corrected(
    db: Session, start: datetime, until: datetime
) -> tuple[list[Corrected], list[Corrected]]:
    """기계가 만든 객체 가운데 만든 뒤 `CORRECT_DAYS` 안에 사람이 고친 것 — 통로마다 · 확신도
    구간마다. 화면에서 만든 것은 「AI 가 만든 것을 사람이 고쳤나」 가 아니라 뺀다."""
    bands = " ".join(
        f"WHEN conf >= {low} THEN '{name}'" for name, low, _high in review.BANDS if low > 0
    )
    rows = db.execute(
        text(
            f"""
            WITH made AS (
              SELECT {_CHANNEL_SQL} AS channel,
                     CASE WHEN jsonb_typeof(a.changes->'_evidence'->'confidence') = 'number'
                          THEN (a.changes->'_evidence'->>'confidence')::float END AS conf,
                     EXISTS (
                       SELECT 1 FROM jsonb_each_text(o.human_edits) e
                       WHERE e.value ~ '^[0-9]{{4}}-'
                         AND e.value::timestamptz
                             <= a.created_at + make_interval(days => :days)
                     ) AS fixed
              FROM audit_entries a JOIN objects o ON o.id = a.target_id
              WHERE a.action = 'object.create'
                AND a.created_at >= :start AND a.created_at < :until
                AND o.deleted_at IS NULL
            )
            SELECT channel,
                   CASE WHEN conf IS NULL THEN NULL {bands} ELSE '{review.BANDS[-1][0]}' END,
                   COUNT(*), COUNT(*) FILTER (WHERE fixed)
            FROM made WHERE channel <> 'screen' GROUP BY 1, 2
            """
        ),
        {"start": start, "until": until, "days": CORRECT_DAYS},
    )
    by_channel: dict[str, list[int]] = {}
    by_band: dict[str, list[int]] = {}
    for channel, band, count, fixed in rows:
        line = by_channel.setdefault(channel, [0, 0])
        line[0] += int(count)
        line[1] += int(fixed)
        if band is not None:
            cell = by_band.setdefault(band, [0, 0])
            cell[0] += int(count)
            cell[1] += int(fixed)
    corrected = [
        Corrected(key, CHANNEL_LABELS.get(key, key), made, fixed)
        for key, (made, fixed) in sorted(by_channel.items())
    ]
    calibration = [
        Corrected(name, name, by_band[name][0], by_band[name][1])
        for name, _low, _high in review.BANDS
        if name in by_band
    ]
    return corrected, calibration


def _job_channel(client: str | None, token: str | None) -> str:
    if client == "sp-pipeline":
        return "kit"
    if client == "sp-mcp":
        return "mcp"
    if client == "hwax-gateway":
        return "gateway"
    if token:
        return "token"
    return "other" if client else "screen"


def _plans(db: Session, now: datetime) -> list[PlanLine]:
    """최근 `PLAN_DAYS` 의 계획(적용 단계가 있는 종류) — 무엇이 되었나. 적용 작업이 걸렸으면
    적용, 아니면 계획 작업의 상태와 나이로 가른다(`counts_as_apply` 와 같은 판정)."""
    two_step = [one.name for one in kinds.all_kinds() if one.two_step]
    if not two_step:
        return []
    ttl = timedelta(days=get_settings().job_file_ttl_days)
    child = aliased(Job)
    applied = exists().where(and_(child.parent_id == Job.id, counts_as_apply(child)))
    lines: dict[str, PlanLine] = {}
    for client, token, status, finished_at, was_applied in db.execute(
        select(Job.actor_client, Job.actor_token, Job.status, Job.finished_at, applied).where(
            Job.kind.in_(two_step),
            Job.parent_id.is_(None),
            Job.created_at >= now - timedelta(days=PLAN_DAYS),
            Job.params["apply"].astext.is_distinct_from("true"),
        )
    ):
        channel = _job_channel(client, token)
        line = lines.setdefault(channel, PlanLine(channel, CHANNEL_LABELS[channel]))
        line.planned += 1
        if was_applied:
            line.applied += 1
        elif status == "cancelled":
            line.cancelled += 1
        elif status == "failed":
            line.failed += 1
        elif status != "done":
            line.working += 1
        elif finished_at is not None and finished_at < now - ttl:
            line.abandoned += 1
        else:
            line.waiting += 1
    return [lines[key] for key in sorted(lines)]
