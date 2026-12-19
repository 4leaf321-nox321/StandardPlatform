"""눈여겨볼 것 — 플랫폼이 스스로 지표를 훑어 결론을 줄 세운다(ADR 0032).

경보(`alerts.py`)는 사람이 고른 분석 하나를 그 사람의 눈으로 돌려 알림으로 보낸다. 이것은
지표마다 **되는 분석 중 「변화 · 차이」 를 보는 것**(변화점 · 새 모델 순차 검정 · 집단 비교)을
기준 값마다 돌려, 결론을 경보와 같은 열쇠로 적고 점수로 줄 세운다. 화면 · AI 가 읽고, 「알림
받기」 를 켠 사람에게는 새로 선 것을 알린다(ADR 0109).

- **언제** — 지표를 다시 센 뒤 작업(`metric_insights`)으로. 계산 안에서 돌리지 않는다.
- **누구의 눈** — 시스템 관리자(전체). 그래서 결론은 **그 지표의 셀이 든 부서를 모두 보는
  사람**에게만 보인다(`visible_metric_ids`) — 일부만 보는 사람에게 보이면 못 보는 부서의 수가
  섞여 샌다. 열람 제한(ADR 0112)으로 그 사람에게 가려진 지표(분모 지표가 가려진 비율 지표도 —
  결론에 건수와 비율이 함께 실려 분모가 나온다)의 결론 · 알림도 없다(`access.blocked`).
- **「새로」** — (지표, 열쇠)가 유일. 처음 훑기의 것도 보인다(경보와 다르다). 이번에 다시 안
  나온 것은 「지남」.
- **알림** — 스스로 모두에게 알리지 않는다. 그 지표에 「알림 받기」 를 켠 사람에게만 훑기 한
  번에 한 통(새로 선 결론, `notify_watchers` — ADR 0109). 그 밖에는 화면 · AI 가 읽는다.
- **미반영 구간 — 판정 유보** — 그 분석의 머리가 미반영 구간을 말했으면(주의 `data_gap`) 그
  말을 `detail.data_gap` 에 싣고, 그 훑기에서 **새로 선 결론은 판정 유보**다(`detail.held` ·
  `InsightOut.held`, ADR 0059 — 이미 선 결론은 돌리지 않는다): 목록은 점수와 상관없이 뒤에
  두고(빈 구간의 0건이 「내려감 30 → 0」 처럼 가장 센 결론이 되기 쉽다), 화면 · AI 는 결론으로
  말하지 않는다. 원천이 돌아온 훑기에서 같은 결론이 다시 서면 풀리고 처음 본 때가 그때로
  바뀐다 — 「최근 N일에 처음 본 것」 에 다시 든다. 다시 안 서면 「지남」 이다.
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from time import monotonic
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.jobs import services as job_services
from app.modules.jobs.models import Job
from app.modules.metrics import access, alerts, compute, links, params, query
from app.modules.metrics import spec as spec_module
from app.modules.metrics.models import (
    MetricDef,
    MetricInsight,
    MetricInsightWatch,
    MetricRun,
    MetricValue,
)
from app.modules.metrics.recipes import changes, control, groups, series, sprt
from app.modules.notifications import services as notifications
from app.modules.objects.services import properties_of
from app.modules.ontology.models import ObjectType
from app.modules.workspaces.models import WorkspaceMember
from app.shared import permissions
from app.shared.errors import AppError

log = logging.getLogger(__name__)

JOB_KIND = "metric_insights"

KIND_LABELS = {
    "change": "변화점",
    "worse": "새 모델이 전작보다 나쁨",
    "high": "다른 집단보다 높음",
    "signal": "관리도 신호",
}

#: 새 모델 훑기 — 최근 몇 기간 안에 처음 팔린 모델(경보의 기본과 같다).
LAUNCHED_WITHIN = 6
#: 집단 비교에서 「높음」 으로 적는 문턱(BH q).
GROUP_Q = 0.05
#: 같은 방향의 변화점이 이만큼 기간 안에서 움직이면 같은 것(경보와 같다).
CHANGE_SLACK = alerts.CHANGE_SLACK
#: 변화점은 끝에서 이만큼 기간 안의 것까지 본다 — 경보(6)보다 길다: 처음 훑기는 아무도 안 본
#: 곳이라 지난 한두 해의 변화도 소식이다. 오래된 것은 점수를 줄인다(`RECENT_FULL` ·
#: `HALF_LIFE`).
CHANGE_RECENT = 24
RECENT_FULL = 6
HALF_LIFE = 12
#: 조합 훑기 — 나누지 않는 기준(증상 · 부품 …)의 값을 많은 순으로 이만큼, 그 값마다 걸러 다시
#: 훑는다. 심은 신호는 대개 조합이다(「F5 폴드 x 힌지」, 「한 공장 x 충전 단자 x 몇 달」) —
#: 기준 하나씩 보면 전체 비율에 묻힌다.
COMBO_TOP = 15
#: 지표 하나의 훑기가 이보다 길면 조합 훑기를 거기서 멈추고 그렇다고 적는다.
SCAN_BUDGET_SECONDS = 600.0
#: 분석의 기본 창 — 코호트(생산월 · 판매월)마다 출고 뒤 몇 기간 안의 기록을 세나.
DEFAULT_WINDOW = 3
#: 코호트 축이면 창 하나를 더 — 1년. 기본 창은 출고 초기만 세서 판매 · 사용 뒤 몇 달에 나는
#: 결함을 거의 못 본다(개발 DB: 생산월 지표의 충전 단자 기록 599건 중 3개월 창에 드는 것은
#: 45건 — 심은 「한 공장 · 석 달 x4」 는 12개월 창에서야 변화점으로 선다).
LONG_WINDOW = {"week": 52, "month": 12, "quarter": 4}
#: 관리도는 끝에서 이만큼 닫힌 점까지 본다 — 그 뒤로 다시 안 걸리면 「지남」.
CONTROL_RECENT = 3
#: 관리도에서 결론으로 세는 규칙 — 한계 밖 한 점(1)과 한쪽 아홉 점(2). 3 · 5 는 약해서
#: 경보에만.
CONTROL_RULES = {1: 1, 2: 9}
"""규칙 → 배수를 잴 점 수. 아홉 점 연속은 한 점이 아니라 아홉 점의 평균이 신호다 — 한 점의
구간은 대개 1 을 걸쳐 점수가 0 이 된다."""


@dataclass
class Plan:
    """돌릴 분석 하나 — 분석 · 인자 · 결론의 종류."""

    recipe: str
    values: dict[str, str]
    """분석의 인자 — 거르기(`d.<기준>`)까지. 링크가 그대로 연다."""
    kind: str
    tag: str = ""
    """조합 훑기면 거른 값(`|<기준>=<값>`) — 열쇠에 붙여 값마다 다른 결론이 되게."""
    prefix: str = ""
    """조합 훑기면 제목 앞의 거른 값(「주요 불량 힌지 · 」)."""
    looks: int = 1
    """같은 물음을 몇 번 거른 값으로 봤나 — 집단 비교의 문턱을 이것으로 나눈다."""
    combo: bool = False


@dataclass
class View:
    """같은 분석을 보는 눈 하나 — 기본 창, 그리고 코호트 축이면 긴 창."""

    values: dict[str, str]
    tag: str
    """열쇠에 붙인다 — 긴 창의 결론은 기본 창의 것과 다른 열쇠."""
    changes_prefix: str
    groups_prefix: str


@dataclass
class Found:
    key: str
    kind: str
    recipe: str
    values: dict[str, str]
    title: str
    detail: dict[str, Any]
    score: float
    run_id: uuid.UUID | None
    cell: frozenset[tuple[str, str]] = frozenset()
    """이 결론이 가리키는 기준 값들(거른 것 + 훑은 값) — 같은 칸을 가리키는 결론을 하나로."""
    combo: bool = False
    direction: str = ""
    """`up` · `down`(변화점) · `high`(집단) · `worse`."""
    at: str | None = None
    ratio: float | None = None
    interval: tuple[float, float] | None = None
    """비의 95% 구간 — 점수의 세기는 이것의 1 에 가까운 끝으로 잰다(`strength_of`)."""
    support: float | None = None
    provisional: bool = False
    weight: float = 1.0
    """오래된 변화점의 줄임(`_recency`)."""


@dataclass
class ScanResult:
    plans: int = 0
    found: int = 0
    new: int = 0
    notified: int = 0
    """알림 받기를 켠 사람 중 이번에 알림을 보낸 수(ADR 0109)."""
    failed: list[str] = field(default_factory=list)


# --- 점수 ----------------------------------------------------------------------------------


def bound_of(interval: tuple[float, float] | None) -> float | None:
    """**적게 잡은 비** — 비의 95% 구간 중 1 에 가까운 끝, 구간이 1 을 걸치면 1."""
    if interval is None:
        return None
    low, high = interval
    if low > 1.0:
        return low
    if 0.0 < high < 1.0:
        return high
    return 1.0


def strength_of(ratio: float | None, interval: tuple[float, float] | None = None) -> float:
    """세기 |ln 비| — 구간이 있으면 **적게 잡은 비**(`bound_of`)로 잰다. 작은 칸의 큰 비는
    구간이 넓어 1 쪽으로 끌린다(개발 DB: 28건의 0.31배가 2,852건의 1.39배 위에 섰다). 비를
    모르면 1 — 0 에서 생긴 변화처럼."""
    bound = bound_of(interval)
    if bound is not None:
        return abs(math.log(bound))
    return abs(math.log(ratio)) if ratio is not None and ratio > 0 else 1.0


def score_of(
    ratio: float | None,
    support: float | None,
    provisional: bool = False,
    interval: tuple[float, float] | None = None,
) -> float:
    """세기 x 근거 — **「몇 배 · 몇 건」 으로 설명되는 식만.** 세기는 `strength_of`(적게 잡은
    비), 근거는 log10(1 + 건수), 잠정이면 절반."""
    evidence = math.log10(1.0 + max(float(support or 0.0), 0.0))
    value = strength_of(ratio, interval) * evidence
    return round(value * (0.5 if provisional else 1.0), 4)


def _interval(low: Any, high: Any) -> tuple[float, float] | None:
    """분석이 준 구간 — 끝이 하나라도 없으면 모른다. 위 끝이 없으면(0 건 등) 끝없음."""
    if low is None:
        return None
    return float(low), float(high) if high is not None else math.inf


def _scored(one: Found, ratio: float | None, interval: tuple[float, float] | None) -> None:
    """점수를 매기고, 점수가 쓴 적게 잡은 비를 상세에 남긴다(화면이 「적게 잡아 몇 배」)."""
    one.score = round(score_of(ratio, one.support, one.provisional, interval) * one.weight, 4)
    bound = bound_of(interval)
    if bound is not None:
        one.detail["ratio_bound"] = round(bound, 4)


# --- 무엇을 돌리나 ------------------------------------------------------------------


def _reference_via(db: Session, dim: spec_module.Dim) -> str | None:
    """그 기준의 상대 타입에 **그 타입 자신을 가리키는 참조 칸**(전작)이 하나뿐이면 그 칸."""
    axis = dim.axis
    if axis.kind != "object_ref" or axis.ref_def is None or not axis.ref_def.ref_type_slug:
        return None
    slug = axis.ref_def.ref_type_slug
    target = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if target is None:
        return None
    selves = [
        one.key
        for one in properties_of(db, target.id)
        if one.data_type == "object_ref" and one.ref_type_slug == slug and not one.multi
    ]
    return selves[0] if len(selves) == 1 else None


def plans_of(
    db: Session, viewer: User, metric: MetricDef, built: spec_module.Built
) -> list[Plan]:
    """이 지표에서 돌릴 것 — 되는 분석만, 기준 값마다(ADR 0032 결정 2). 뒤의 것(조합)일수록
    비싸다 — 시간 상한이 거기서 끊는다."""
    out: list[Plan] = []
    spec = built.spec
    share = spec.measure == spec_module.SHARE
    rate = spec.denominator is not None or share
    can_change = rate and changes.available(built) is None
    can_group = groups.available(built) is None
    den = spec.denominator
    on = list(den.on) if den is not None else []
    # 변화점의 축은 분석의 기본(`series.default_axis`) — 분모가 코호트(생산월 · 판매월)와
    # 짝이면 코호트 축이다. 그때는 제목에 그 축을 적고, 긴 창으로도 본다(`LONG_WINDOW`).
    views = [View({}, "", "", "")]
    if series.default_axis(built) == "cohort" and built.cohort is not None:
        axis_label = f"{built.cohort.definition.label} 기준"
        views = [View({}, "", f"{axis_label} · ", "")]
        long = LONG_WINDOW.get(built.cohort.grain)
        if long:
            span = f"{axis_label} {long}{series.SPAN.get(built.cohort.grain, '')} 안 · "
            views.append(View({"window": str(long)}, f"|w{long}", span, span))
    # 변화점 — 비율 · 조건 비율만. 분모 없는 건수의 변화는 「판매가 늘어서」 와 못 가른다.
    if can_change:
        for view in views:
            out.append(
                Plan(
                    "changes",
                    dict(view.values),
                    "change",
                    tag=view.tag,
                    prefix=view.changes_prefix,
                )
            )
            out.extend(
                Plan(
                    "changes",
                    {"by": one.name, **view.values},
                    "change",
                    tag=view.tag,
                    prefix=view.changes_prefix,
                )
                for one in built.dims
            )
    # 새 모델 순차 검정 — 분모 짝 기준의 타입에 전작 칸이 있을 때.
    if sprt.available(built) is None and den is not None:
        for name in on:
            dim = built.dim(name)
            via = _reference_via(db, dim) if dim is not None else None
            if via is not None:
                out.append(
                    Plan(
                        "sprt",
                        {
                            "launched_within": str(LAUNCHED_WITHIN),
                            "dim": name,
                            "reference_via": via,
                        },
                        "worse",
                    )
                )
    # 집단 비교 — 분모 짝 기준마다(조건 비율이면 기준마다).
    compared = [one.name for one in built.dims] if share else on
    if can_group:
        out.extend(
            Plan(
                "groups",
                {"dim": name, **view.values},
                "high",
                tag=view.tag,
                prefix=view.groups_prefix,
            )
            for view in views
            for name in compared
        )
    # 관리도 — 비율 · 조건 비율만(분모 없는 건수의 관리도는 판매가 늘면 신호처럼 보인다).
    # 전체와, 대수를 아는 기준(분모 짝 — 조건 비율이면 기준마다)으로 나눠서. 조합은 안 한다 —
    # 차트마다 · 점마다 · 규칙마다라, 거른 값 수만큼 우연히 걸리는 점이 는다.
    if rate and control.available(built) is None:
        for view in views:
            out.extend(
                Plan(
                    "control",
                    {**({"split": name} if name else {}), **view.values},
                    "signal",
                    tag=view.tag,
                    prefix=view.changes_prefix,
                )
                for name in ["", *compared]
            )
    # 조합 — 나누지 않는 기준의 많은 값마다 걸러, 견주는 기준으로 다시.
    splits = list(built.dims) if share else [one for one in built.dims if one.name not in on]
    for split in splits:
        if not compared or not (can_group or can_change):
            break
        try:
            found = query.dim_values(db, viewer, metric, built, split.name, q=None)
        except AppError:
            continue
        top = [one for one in found.values if one.value is not None][:COMBO_TOP]
        for value in top:
            filters = {f"{params.FILTER_PREFIX}{split.name}": str(value.value)}
            tag = f"|{split.name}={value.value}"
            prefix = f"{found.label} {value.label} · "
            for name in compared:
                if name == split.name:
                    continue
                for view in views:
                    if can_group:
                        out.append(
                            Plan(
                                "groups",
                                {"dim": name, **filters, **view.values},
                                "high",
                                tag=f"{tag}{view.tag}",
                                prefix=f"{view.groups_prefix}{prefix}",
                                looks=len(top),
                                combo=True,
                            )
                        )
                    if can_change:
                        out.append(
                            Plan(
                                "changes",
                                {"by": name, **filters, **view.values},
                                "change",
                                tag=f"{tag}{view.tag}",
                                prefix=f"{view.changes_prefix}{prefix}",
                                looks=len(top),
                                combo=True,
                            )
                        )
    return out


# --- 돌리기 --------------------------------------------------------------------------


def _recency(at: str | None, grain: str | None, today: date) -> float:
    """오래된 변화점일수록 점수를 줄인다 — 끝 `RECENT_FULL` 기간 안은 그대로, 그 뒤로는
    `HALF_LIFE` 기간마다 절반."""
    if not at:
        return 1.0
    try:
        when = date.fromisoformat(at[:10])
    except ValueError:
        return 1.0
    periods = (today - when).days / _PERIOD_DAYS.get(grain or "month", 31)
    return float(0.5 ** (max(periods - RECENT_FULL, 0.0) / HALF_LIFE))


def _seen_until(today: date, grain: str | None, plan: Plan) -> date:
    """오래됨을 재는 끝 — 긴 창은 코호트가 그만큼 늦게 닫혀, 기본 창보다 (창 차이)만큼 앞에서
    끝난다. 그만큼 당겨 재야 같은 잣대다(안 그러면 긴 창의 결론은 늘 오래돼 보인다)."""
    window = int(plan.values.get("window", DEFAULT_WINDOW))
    if window <= DEFAULT_WINDOW:
        return today
    days = (window - DEFAULT_WINDOW) * _PERIOD_DAYS.get(grain or "month", 31)
    return date.fromordinal(today.toordinal() - days)


def _from_outcome(
    plan: Plan, outcome: alerts.Outcome, grain: str | None, today: date
) -> list[Found]:
    out: list[Found] = []
    for one in alerts.fresh(outcome, set(), plan.recipe):
        detail = dict(one.detail)
        weight = 1.0
        if plan.recipe == "sprt":
            ratio = detail.get("smr")
            interval = _interval(detail.get("smr_low"), detail.get("smr_high"))
            support = detail.get("observed")
            provisional = False
        else:
            ratio = detail.get("ratio")
            if ratio is None and detail.get("before"):
                ratio = float(detail.get("after") or 0) / float(detail["before"])
            band = detail.get("ratio_ci")
            interval = _interval(band[0], band[1]) if band else None
            support = detail.get("support")
            provisional = bool(detail.get("provisional"))
            weight = _recency(detail.get("at"), grain, _seen_until(today, grain, plan))
        values = dict(plan.values)
        if plan.recipe == "sprt" and detail.get("target"):
            # 결론 하나를 연다 — 훑기가 아니라 그 모델로(경보 발생의 링크와 같다).
            values = {
                **{key: value for key, value in values.items() if key != "launched_within"},
                "target": str(detail["target"]),
            }
        pinned = set(_filters(plan.values))
        if plan.recipe == "sprt" and detail.get("target"):
            pinned.add((plan.values.get("dim", ""), str(detail["target"])))
        elif detail.get("by") and detail.get("value") is not None:
            pinned.add((str(detail["by"]), str(detail["value"])))
        found = Found(
            key=f"{one.key}{plan.tag}"[: alerts.KEY_MAX],
            kind=plan.kind,
            recipe=plan.recipe,
            values=values,
            title=f"{plan.prefix}{one.title}"[:300],
            detail=detail,
            score=0.0,
            run_id=outcome.run_id,
            cell=frozenset(pinned),
            combo=plan.combo,
            direction=one.key.partition(":")[0],
            at=detail.get("at"),
            ratio=ratio,
            interval=interval,
            support=support,
            provisional=provisional,
            weight=weight,
        )
        _scored(found, ratio, interval)
        out.append(found)
    return out


def _filters(values: dict[str, str]) -> list[tuple[str, str]]:
    return [
        (key[len(params.FILTER_PREFIX) :], value)
        for key, value in values.items()
        if key.startswith(params.FILTER_PREFIX)
    ]


def _groups(
    db: Session, user: User, metric: MetricDef, built: spec_module.Built, plan: Plan
) -> list[Found]:
    """집단 비교의 「높음」 — 조합으로 K 번 거른 값으로 봤으면 문턱을 K 로 나눈다(본페로니)."""
    result = groups.run(
        db,
        user,
        metric,
        built,
        params.ask_from_values(plan.values),
        dim=plan.values["dim"],
        window=int(plan.values.get("window", DEFAULT_WINDOW)),
    )
    threshold = GROUP_Q / max(plan.looks, 1)
    gap = alerts.gap_line(result)
    out: list[Found] = []
    for row in result.rows:
        if row.flag != "high" or row.q_value >= threshold:
            continue
        ratio = row.ratio
        shown = f"{ratio:.2f}배" if ratio is not None else "높음"
        # 줄인 비율의 구간을 전체 비율로 나눈다(비 = 줄인 비율 / 전체 비율). 집단 사이 차이가
        # 우연만 하면(τ² = 0) 구간이 없고 비는 1 이다.
        interval = None
        if ratio is not None and row.shrunk and row.shrunk_low is not None:
            pooled = row.shrunk / ratio
            interval = _interval(
                row.shrunk_low / pooled,
                row.shrunk_high / pooled if row.shrunk_high is not None else None,
            )
        found = Found(
            key=f"high:{result.dim}@{row.key}{plan.tag}"[: alerts.KEY_MAX],
            kind=plan.kind,
            recipe="groups",
            values=dict(plan.values),
            title=(
                f"{plan.prefix}{result.dim_label} {row.label}: 전체의 {shown} — "
                f"{row.count:,}건 (q={row.q_value:.3g})"
            )[:300],
            detail={
                "dim": result.dim,
                "dim_label": result.dim_label,
                "value": row.key,
                "value_label": row.label,
                "count": row.count,
                "rate": row.rate,
                "shrunk": row.shrunk,
                "ratio": ratio,
                "q_value": row.q_value,
                "looks": plan.looks,
                # 원천 기록이 끊긴 뒤의 결론일 수 있다 — 경보의 발생과 같은 말
                # (`alerts.gap_line`).
                "data_gap": gap,
            },
            score=0.0,
            run_id=result.run_id,
            cell=frozenset({*_filters(plan.values), (result.dim, str(row.key))}),
            combo=plan.combo,
            direction="high",
            ratio=ratio,
            interval=interval,
            support=row.count,
        )
        _scored(found, ratio, interval)
        out.append(found)
    return out


def _control(
    db: Session,
    user: User,
    metric: MetricDef,
    built: spec_module.Built,
    plan: Plan,
    grain: str | None,
    today: date,
) -> list[Found]:
    """관리도의 신호 — 끝 `CONTROL_RECENT` 닫힌 점에서 **위로** 걸린 규칙 1 · 2 만. 아래로
    벗어난 것은 좋아진 것이다.

    배수는 중심선의 몇 배(그 점 · 아홉 점 평균의 비율 / 중심선), 구간은 그 점의 라니 보정
    σ — 한계가 중심선 ± 3σ 이므로 한계에서 거꾸로 읽는다(`_sigma`). 다른 종류와 같은
    잣대(적게 잡은 배수 x 건수)라, 한계를 겨우 넘은 작은 칸은 아래에 선다."""
    split = plan.values.get("split") or None
    result = control.run(
        db,
        user,
        metric,
        built,
        params.ask_from_values(plan.values),
        window=int(plan.values.get("window", DEFAULT_WINDOW)),
        split=split,
    )
    seen_until = _seen_until(today, grain, plan)
    gap = alerts.gap_line(result)
    out: list[Found] = []
    for chart in result.charts:
        center = chart.center
        if center is None or center <= 0:
            continue
        # 차트 하나에 결론 하나 — 신호가 석 달 이어지면 석 줄이 아니라 가장 센 한 줄이다.
        best: Found | None = None
        closed = [one for one in chart.points if one.closed]
        for index in range(max(len(closed) - CONTROL_RECENT, 0), len(closed)):
            point = closed[index]
            for rule in point.signals:
                span = CONTROL_RULES.get(rule)
                if span is None or point.rate is None or point.rate <= center:
                    continue
                run = closed[max(index - span + 1, 0) : index + 1]
                rates = [one.rate for one in run if one.rate is not None]
                sigmas = [_sigma(one, center) for one in run]
                if not rates or any(one is None for one in sigmas):
                    continue
                mean = sum(rates) / len(rates)
                spread = math.sqrt(sum(one * one for one in sigmas if one)) / len(rates)
                ratio = mean / center
                interval = ((mean - 1.96 * spread) / center, (mean + 1.96 * spread) / center)
                count = sum(one.count for one in run)
                rule_label = control.RULES.get(rule, str(rule))
                found = Found(
                    key=(
                        f"signal:{split or '-'}={chart.key or '-'}@{point.when}:{rule}"
                        f"{plan.tag}"
                    )[: alerts.KEY_MAX],
                    kind=plan.kind,
                    recipe="control",
                    values=dict(plan.values),
                    title=(
                        f"{plan.prefix}{chart.label} · {point.label}: {rule_label} — 중심선의 "
                        f"{ratio:.2f}배 · {count:,}건"
                    )[:300],
                    detail={
                        "split": split,
                        "split_label": result.split_label,
                        "value": chart.key,
                        "value_label": chart.label,
                        "when": point.when,
                        "rule": rule,
                        "points": len(run),
                        "count": count,
                        "rate": round(mean, 6),
                        "center": center,
                        "ucl": point.ucl,
                        "ratio": round(ratio, 4),
                        "data_gap": gap,
                    },
                    score=0.0,
                    run_id=result.run_id,
                    cell=frozenset(
                        {
                            *_filters(plan.values),
                            *([(split, str(chart.key))] if split and chart.key else []),
                        }
                    ),
                    direction="up",
                    at=point.when,
                    ratio=ratio,
                    interval=interval,
                    support=count,
                    weight=_recency(point.when, grain, seen_until),
                )
                _scored(found, ratio, interval)
                if best is None or found.score > best.score:
                    best = found
        if best is not None:
            out.append(best)
    return out


def _sigma(point: Any, center: float) -> float | None:
    """그 점의 σ(라니 보정 포함) — 한계가 중심선 ± 3σ 다. 아래 한계는 0 에서, 위 한계는 비율
    1(p-관리도)에서 잘리므로 둘 중 큰 쪽이 잘리지 않은 쪽이다."""
    sides = [
        abs(limit - center) / 3.0 for limit in (point.ucl, point.lcl) if limit is not None
    ]
    return max(sides) if sides else None


def _near(a: str | None, b: str | None, periods: float, grain: str | None) -> bool:
    if not a or not b:
        return False
    try:
        days = abs((date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days)
    except ValueError:
        return False
    return days <= periods * _PERIOD_DAYS.get(grain or "month", 31)


#: 전체 변화와 이만큼 기간 안의 같은 방향 변화는 전체가 움직인 만큼 빼고 본다.
EXPLAIN_PERIODS = 6


def _rest_ratio(base: Found, one: Found) -> float | None:
    """전체에서 그 값을 뺀 나머지의 앞뒤 비 — 같은 대수를 나누는 기준이라 비율이 더해질
    때만."""
    if one.combo:
        return None
    try:
        before = float(base.detail["before"]) - float(one.detail["before"])
        after = float(base.detail["after"]) - float(one.detail["after"])
    except (KeyError, TypeError, ValueError):
        return None
    if before <= 0 or after <= 0:
        return None
    return after / before


def tidy(
    founds: list[Found], grain: str | None, shared: frozenset[str] = frozenset()
) -> list[Found]:
    """결론을 다듬는다 — **사람이 읽을 줄만 남긴다**(ADR 0032).

    1. 전체가 움직인 만큼은 뺀다 — 전체(거르지도 훑지도 않은 것)에 같은 방향 변화가 가까이
       있으면 값마다의 비를 **나머지**의 비로 나눠 점수를 다시 낸다. 같은 대수를 나누는
       기준(`shared` — 증상처럼 분모 짝에 없는 것)은 비율이 더해지므로 「그 값을 뺀 나머지」
       의 비, 아니면(모델처럼 대수가 따로) 전체의 비. 그 값 때문에 전체가 오른 것을 그 값에서
       빼면 안 된다. 안 그러면 전체의 한 변화가 나라 · 센터 · 모델마다 수십 줄로 반복된다(개발
       DB 의 NTF 몫).
    2. 같은 칸을 가리키는 결론은 하나 — 「브라질 · P5」 와 「P5 · 브라질」.
    3. 거른 값이 아무것도 더하지 않는 조합은 뺀다 — 그 값 하나로도 이미 보이는 결론이면.
    4. 위로의 변화점이 이미 말한 관리도 신호는 뺀다 — 같은 칸 · 같은 창에서 변화점 뒤
       `EXPLAIN_PERIODS` 기간 안의 신호는 그 계단의 끝이다(「언제부터」 를 말하는 변화점이
       낫다).
    """
    overall = [one for one in founds if one.kind == "change" and not one.cell and one.ratio]
    # 변화점의 축(기간 · 코호트)이 다르면 다른 물음이다 — 섞어 견주지 않는다. 전체가 움직인
    # 만큼은 같은 창의 전체로만 뺀다. 같은 칸 · 조합 견주기는 창을 가리지 않는다 — 두 창에서 선
    # 같은 결론은 하나(점수 높은 쪽).
    axis_of = {id(one): one.values.get("axis", "period") for one in founds}
    view_of = {id(one): (axis_of[id(one)], one.values.get("window")) for one in founds}
    for one in founds:
        if one.kind != "change" or not one.cell or one.ratio is None:
            continue
        for base in overall:
            if view_of[id(base)] != view_of[id(one)]:
                continue
            if base.direction != one.direction or not _near(
                base.at, one.at, EXPLAIN_PERIODS, grain
            ):
                continue
            assert base.ratio is not None
            rest = _rest_ratio(base, one) if one.detail.get("by") in shared else None
            divisor = rest if rest is not None else base.ratio
            one.detail["overall_ratio"] = base.ratio
            if rest is not None:
                one.detail["rest_ratio"] = round(rest, 4)
            # 구간도 같이 나눈다 — 나머지의 비는 그 값보다 훨씬 많은 건수에서 와 흔들림을
            # 무시한다.
            interval = (
                (one.interval[0] / divisor, one.interval[1] / divisor)
                if one.interval
                else None
            )
            _scored(one, one.ratio / divisor, interval)
            break
    best: dict[tuple[Any, ...], Found] = {}
    for one in founds:
        signature = (one.kind, one.direction, one.at, one.cell, axis_of[id(one)])
        if signature not in best or best[signature].score < one.score:
            best[signature] = one
    kept = list(best.values())
    singles = [one for one in kept if not one.combo]
    out: list[Found] = []
    for one in kept:
        if one.combo and any(
            single.kind == one.kind
            and axis_of[id(single)] == axis_of[id(one)]
            and single.direction == one.direction
            and single.cell
            and single.cell < one.cell
            and (one.kind != "change" or _near(single.at, one.at, CHANGE_SLACK, grain))
            for single in singles
        ):
            continue
        out.append(one)
    steps = [one for one in out if one.kind == "change" and one.direction == "up"]
    return [
        one
        for one in out
        if not (
            one.kind == "signal"
            and any(
                step.cell == one.cell
                and view_of[id(step)] == view_of[id(one)]
                and (step.at or "") <= (one.at or "")
                and _near(step.at, one.at, EXPLAIN_PERIODS, grain)
                for step in steps
            )
        )
    ]


def system_viewer(db: Session) -> User | None:
    """훑기의 눈 — 처음 만든 활성 시스템 관리자(전체를 본다)."""
    return db.scalar(
        select(User)
        .where(
            User.is_system_admin.is_(True), User.status == "active", User.deleted_at.is_(None)
        )
        .order_by(User.created_at)
        .limit(1)
    )


def _last_period(db: Session, metric: MetricDef, built: spec_module.Built) -> date | None:
    """자료의 마지막 기간 — 「오래된 변화」 는 오늘이 아니라 이것에서 잰다(자료가 늦게 들어오는
    설치에서 오늘로 재면 모든 변화가 오래돼 보인다).

    **계산 시점의 기간보다 뒤로는 안 간다**(ADR 0059 의 기록 끝과 같은 선) — 그 실행이 남긴
    기록 끝(`query.data_through_of`)이 있으면 그것, 없으면(그 칸이 생기기 전의 실행) 건수가
    있는 셀의 최댓값을 계산 시점까지로 잘라 잰다. 셀 표의 최댓값을 그대로 쓰던 때는 날짜 칸의
    오타 한 건(접수일 2026 → 2062-09-14)이 「오늘」 을 2062-09 로 밀어, 그 지표의 변화점 ·
    신호가 모두 「수십 년 전 일」 로 점수 0 이 되어 홈 「눈여겨볼 것」 의 상위에서 빠졌다
    (2026-12-19 점검)."""
    cells = metric.cells_run_id or metric.current_run_id
    if cells is None:
        return None
    run = db.get(MetricRun, metric.current_run_id) if metric.current_run_id else None
    if built.time is not None:
        through = query.data_through_of(run)
        if through is not None:
            return through
    column = MetricValue.period if built.time is not None else MetricValue.cohort
    found = db.scalar(
        select(func.max(column)).where(
            MetricValue.metric_id == metric.id,
            MetricValue.run_id == cells,
            MetricValue.count > 0,
            # 기간 시작일이 계산 시점의 날 이하면 그 날의 기간 이하다(`compute.data_through`).
            column <= compute.computed_on(run),
        )
    )
    return found if isinstance(found, date) else None


def _owners(
    db: Session, metric: MetricDef, denominator: MetricDef | None = None
) -> list[str | None]:
    """셀이 든 부서(id 글자, 전역은 None) — **분모 지표의 셀까지.** 훑기는 전체의 눈으로 돌고
    결론의 내용(`detail`)에 건수 · 비율이 함께 실린다 — 둘이 있으면 분모가 나온다. 분자의
    부서만 보던 때는 `VIEW_SCOPE=department` 에서 분자가 전역 · 내 부서뿐인 비율 지표의 결론이
    남의 부서 판매 대수(분모)를 비율로 내보였다(2026-12-05 점검)."""
    found: set[str | None] = set()
    for one in (metric, denominator):
        if one is None:
            continue
        run_id = one.cells_run_id or one.current_run_id
        if run_id is None:
            continue
        found.update(
            str(owner) if owner is not None else None
            for owner in db.scalars(
                select(MetricValue.workspace_id)
                .where(MetricValue.metric_id == one.id, MetricValue.run_id == run_id)
                .distinct()
            )
        )
    return sorted(found, key=str)


#: 기간 하나의 대략의 날 수 — 변화점이 「두 기간 안에서」 움직였나를 날짜로 본다.
_PERIOD_DAYS = {"day": 1, "week": 7, "month": 31, "quarter": 92, "year": 366}


def _same_change(
    found: Found, existing: dict[str, MetricInsight], grain: str | None
) -> MetricInsight | None:
    """같은 방향 · 같은 값의 변화점이 `CHANGE_SLACK` 기간 안에 이미 있나 — 자료가 한 기간 늘면
    최적 분할의 자리가 한 칸 움직인다(경보 결정 4)."""
    if found.kind != "change":
        return None
    slack = CHANGE_SLACK * _PERIOD_DAYS.get(grain or "month", 31)
    direction, _, rest = found.key.partition(":")
    at, _, value = rest.partition("@")
    for row in existing.values():
        if row.kind != "change" or row.values != found.values:
            continue
        old_direction, _, old_rest = row.key.partition(":")
        old_at, _, old_value = old_rest.partition("@")
        if old_direction != direction or old_value != value:
            continue
        try:
            days = abs((datetime.fromisoformat(at) - datetime.fromisoformat(old_at)).days)
        except ValueError:
            continue
        if days <= slack:
            return row
    return None


def _same_signal(
    found: Found, existing: dict[str, MetricInsight], grain: str | None
) -> MetricInsight | None:
    """같은 차트 · 같은 규칙의 신호가 `CONTROL_RECENT` 기간 안에 이미 있나 — 이어지는 신호는
    한 줄로 이어 간다(마지막에 본 점에서 잰다). 그만 본 것도 그래서 다시 안 뜬다."""
    if found.kind != "signal" or not found.at:
        return None
    head, _, rest = found.key.partition("@")
    tail = rest.partition(":")[2]
    for row in existing.values():
        if row.kind != "signal" or row.values != found.values:
            continue
        old_head, _, old_rest = row.key.partition("@")
        if old_head != head or old_rest.partition(":")[2] != tail:
            continue
        if _near(str((row.detail or {}).get("when") or ""), found.at, CONTROL_RECENT, grain):
            return row
    return None


def scan(db: Session, metric_id: uuid.UUID) -> ScanResult:
    """지표 하나를 훑어 적는다 — **분석 하나의 실패는 훑기를 멈추지 않는다**(그 줄만
    적는다). 분석이 **모두** 뜻밖의 오류(AppError 가 아닌 것)로 실패하면 훑은 시각을 밀지
    않는다 — 지난 결론이 그대로 보인다."""
    result = ScanResult()
    metric = db.get(MetricDef, metric_id)
    if metric is None or not metric.is_active or metric.insights_off:
        return result
    if metric.current_run_id is None:
        return result
    viewer = system_viewer(db)
    if viewer is None:
        result.failed.append("훑을 눈(활성 시스템 관리자)이 없습니다.")
        return result
    built = compute.built_of(db, metric)
    grain = (
        built.time.grain
        if built.time is not None
        else (built.cohort.grain if built.cohort is not None else None)
    )
    today = _last_period(db, metric, built) or datetime.now(UTC).date()
    started = monotonic()
    founds: list[Found] = []
    unexpected = 0
    for plan in plans_of(db, viewer, metric, built):
        if plan.combo and monotonic() - started > SCAN_BUDGET_SECONDS:
            result.failed.append(
                f"시간 상한({SCAN_BUDGET_SECONDS:g}초)에 걸려 조합 훑기를 여기서 멈췄습니다."
            )
            break
        result.plans += 1
        try:
            if plan.recipe == "groups":
                founds.extend(_groups(db, viewer, metric, built, plan))
            elif plan.recipe == "control":
                founds.extend(_control(db, viewer, metric, built, plan, grain, today))
            else:
                asked = dict(plan.values)
                if plan.recipe == "changes":
                    asked["recent"] = str(CHANGE_RECENT)
                outcome = alerts.evaluate(db, viewer, metric, plan.recipe, asked)
                founds.extend(_from_outcome(plan, outcome, grain, today))
        except AppError as caught:
            result.failed.append(f"{plan.recipe} {plan.values}: {caught.message}")
        except Exception as caught:
            db.rollback()
            unexpected += 1
            log.exception("눈여겨볼 것 훑기 실패: %s %s", metric.slug, plan)
            result.failed.append(f"{plan.recipe} {plan.values}: {type(caught).__name__}")
    if result.plans and unexpected == result.plans:
        # 분석이 모두 뜻밖의 오류로 실패했다(F1 — 예: 날짜 계산이 달력 밖으로). 훑은 시각을
        # 밀면 지난 결론이 목록에서 빠지고 새것도 서지 않는다 — 시각을 그대로 두어 지난 결론을
        # 남긴다. 까닭은 작업 결과(`failed`)와 서버 로그에.
        result.failed.append(
            "분석이 모두 서버 오류로 실패해 마지막 탐색 시각을 그대로 두었습니다 — 지난 "
            "결론이 계속 표시됩니다."
        )
        return result
    now = datetime.now(UTC)
    existing = {
        row.key: row
        for row in db.scalars(
            select(MetricInsight).where(MetricInsight.metric_id == metric.id)
        )
    }
    taken: set[str] = set()
    fresh: list[MetricInsight] = []
    den = built.spec.denominator
    shared = (
        frozenset(one.name for one in built.dims if one.name not in den.on)
        if den is not None and built.spec.measure != spec_module.SHARE
        else frozenset()
    )
    for found in sorted(tidy(founds, grain, shared), key=lambda one: -one.score):
        if found.key in taken:
            continue
        taken.add(found.key)
        row = (
            existing.get(found.key)
            or _same_change(found, existing, grain)
            or _same_signal(found, existing, grain)
        )
        # 판정 유보는 새로 선 결론만 — 이미 선 결론은 원천이 멎어도 유보로 돌리지 않는다(경보와
        # 같다). 그 말(`data_gap`)은 어느 쪽이든 싣는다.
        held = found.detail.get("data_gap") is not None and (row is None or held_of(row))
        if row is None:
            row = MetricInsight(metric_id=metric.id, key=found.key, first_seen_at=now)
            db.add(row)
            existing[found.key] = row
            if not held:
                result.new += 1
                fresh.append(row)
        elif not held and held_of(row):
            # 판정 유보가 풀렸다 — 결론이 선 때부터 「새로」 다.
            row.first_seen_at = now
            result.new += 1
            fresh.append(row)
        row.kind = found.kind
        row.recipe = found.recipe
        row.values = found.values
        row.title = found.title
        row.detail = {k: v for k, v in found.detail.items() if v is not None}
        if held:
            row.detail[alerts.HELD] = True
        row.score = found.score
        row.run_id = found.run_id
        row.last_seen_at = now
        result.found += 1
    metric.insights_scanned_at = now
    metric.insights_owners = _owners(db, metric, built.denominator)
    # 볼 수 있는가는 이번 훑기의 셀 주인(`insights_owners`)으로 본다 — 그래서 그것을 적은 뒤에.
    # 알림을 만들지 못해도 훑기(결론 · 훑은 시각)는 저장한다 — 알림은 세이브포인트 안에서
    # 만들고 실패는 로그와 결과의 한 줄로 남긴다. 한 트랜잭션이던 때는 알림 한 통의 실패가
    # 결론까지 되돌려 아무에게도 안 보였고, 다음 훑기도 같은 자리에서 또 실패했다(2026-12-19
    # 점검). 훑기의 줄은 먼저 써 둔다 — 그 실패는 알림의 실패와 섞지 않고 그대로 낸다.
    db.flush()
    try:
        with db.begin_nested():
            result.notified = notify_watchers(db, metric, fresh)
            db.flush()
    except Exception as caught:
        log.warning(
            "눈여겨볼 것 알림을 만들지 못했습니다(%s) — 훑기는 저장합니다",
            metric.slug,
            exc_info=True,
        )
        result.notified = 0
        result.failed.append(f"알림 받기: {type(caught).__name__}")
    db.commit()
    return result


# --- 알림 받기(ADR 0109) ------------------------------------------------------------------

#: 알림 본문에 싣는 결론 수 — 나머지는 「외 N건」.
NOTICE_LINES = 5


def notify_watchers(db: Session, metric: MetricDef, fresh: list[MetricInsight]) -> int:
    """그 지표에 알림 받기를 켠 사람마다 **한 통** — 새로 선 결론 수와 점수 높은 줄. 보낸 수.

    받는 사람은 **활성 계정이고 지금 그 지표의 결론이 보이는 사람**만 — 켤 때 보였어도 셀의
    부서가 늘면 못 볼 수 있다. 못 보면 그 알림만 건너뛰고 알림 받기는 남긴다. 부르는 쪽이
    커밋한다(훑기와 같은 트랜잭션의 세이브포인트 — 알림의 실패가 훑기를 되돌리지 않게,
    `scan`)."""
    if not fresh:
        return 0
    watchers = list(
        db.scalars(
            select(User)
            .join(MetricInsightWatch, MetricInsightWatch.user_id == User.id)
            .where(
                MetricInsightWatch.metric_id == metric.id,
                User.status == "active",
                User.deleted_at.is_(None),
            )
        )
    )
    if not watchers:
        return 0
    ranked = sorted(fresh, key=lambda one: -one.score)
    lines = [
        f"· {KIND_LABELS.get(one.kind, one.kind)}: {one.title}"
        for one in ranked[:NOTICE_LINES]
    ]
    if len(ranked) > NOTICE_LINES:
        lines.append(f"외 {len(ranked) - NOTICE_LINES}건")
    tab = links.href(metric.slug, [("tab", "insights")])
    link = link_of(metric.slug, ranked[0]) if len(ranked) == 1 else tab
    if len(link) > notifications.LINK_MAX:
        # 거르기 값을 다 실은 분석 링크(긴 한글 기준 값)는 알림 칸을 넘는다 — 자른 주소는
        # 깨지고 물음표 앞만 남기면 「표」 탭이 열리니, 둘 이상일 때와 같은 「눈여겨볼 것」
        # 탭으로.
        link = tab
    sent = 0
    for user in watchers:
        if metric.id not in visible_metric_ids(db, user, [metric]):
            continue
        notifications.notify(
            db,
            user_id=user.id,
            kind=notifications.METRIC_INSIGHT,
            title=f"눈여겨볼 것 — {metric.label}: 새로 {len(ranked)}건"[:200],
            body="\n".join(lines),
            link=link,
        )
        sent += 1
    return sent


# --- 작업 · 보이는 범위 ----------------------------------------------------------


def request(db: Session, metric: MetricDef) -> Job | None:
    """그 지표의 훑기 작업을 넣는다 — 같은 지표의 대기 작업이 있으면 그것을. 부르는 쪽이
    커밋한다."""
    if metric.insights_off or not metric.is_active:
        return None
    waiting = db.scalar(
        select(Job).where(
            Job.kind == JOB_KIND,
            Job.status == "queued",
            Job.params["slug"].astext == metric.slug,
        )
    )
    if waiting is not None:
        return waiting
    return job_services.enqueue(
        db, kind=JOB_KIND, params={"slug": metric.slug}, user=None, workspace_id=None
    )


def visible_metric_ids(db: Session, user: User, metrics: list[MetricDef]) -> set[uuid.UUID]:
    """결론이 보이는 지표 — **셀이 든 부서를 모두 보는 사람에게만**(ADR 0032 결정 3). 조회가
    전원에게 열린 설치(기본, ADR 0034)에서는 누구나다. 열람 제한(ADR 0112)으로 그 사람에게
    가려진 지표는 빠진다."""
    metrics = access.open_to(user, metrics)
    if permissions.sees_every_department(user):
        return {one.id for one in metrics}
    mine = {
        str(one)
        for one in db.scalars(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
        )
    }
    out: set[uuid.UUID] = set()
    for metric in metrics:
        owners = metric.insights_owners or []
        if all(owner is None or owner in mine for owner in owners):
            out.add(metric.id)
    return out


def held_of(row: MetricInsight) -> bool:
    """판정 유보 — 미반영 구간이 있는 훑기에서 새로 선 결론(`detail.held` — 경보와 같다)."""
    return alerts.is_held(row.detail)


def link_of(metric_slug: str, row: MetricInsight) -> str:
    return alerts.link_of(metric_slug, row.recipe, row.values or {})
