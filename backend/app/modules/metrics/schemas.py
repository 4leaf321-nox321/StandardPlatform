from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.checks.schemas import DefinitionCheckOut
from app.modules.jobs.schemas import JobOut
from app.modules.metrics.spec import MetricSpec
from app.modules.objects.schemas import FreshnessOut
from app.modules.ontology.models import SLUG_MAX


class DimOut(BaseModel):
    name: str
    address: str
    label: str
    kind: str
    multi: bool
    grain: str | None = None
    distinct: int | None = None
    """계획에서만 — 거르기를 통과한 기록에서 서로 다른 값의 수."""
    target: str | None = None
    """축(다른 타입을 가리키는 참조 · 관계)이면 그 타입 — 축 객체의 상세가 자기를 기준으로 가진
    지표를 찾는다(ADR 0022)."""


class SavedAnalysisIn(BaseModel):
    """분석 탭에서 본 것을 그 인자 그대로 저장한다(ADR 0118)."""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1_000)
    recipe: str = Field(
        min_length=1, max_length=20, description="분석 이름 — `pareto` · `cutin` …"
    )
    params: dict[str, str] = Field(
        default_factory=dict,
        description="분석 경로의 쿼리 그대로 — 거르기는 `d.<기준>`. 값마다 훑기는 `by`",
    )
    workspace_slug: str | None = Field(
        default=None, description="함께 쓸 부서 — 그 부서의 관리자만. 비우면 내 것"
    )

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("이름을 입력하세요.")
        return value


class SavedAnalysisPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1_000)

    @field_validator("name")
    @classmethod
    def _named(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("이름을 입력하세요.")
        return value


class SavedAnalysisOut(BaseModel):
    """저장한 분석 하나 — 결과는 없다(열 때마다 그 사람의 눈으로 다시 센다)."""

    id: uuid.UUID
    metric: str
    name: str
    description: str
    recipe: str
    recipe_label: str
    params: dict[str, str]
    owner_label: str
    mine: bool
    workspace_slug: str | None
    """함께 쓰는 부서. null 이면 만든 사람 것."""
    workspace_label: str | None
    can_edit: bool
    link: str
    """분석 탭을 이 인자로 연다."""
    link_missing: list[str] = Field(default_factory=list)
    """화면이 주소로 받지 못해 빠진 인자 — 화면은 그 인자 없이 연다(AI 길은 그대로 쓴다)."""
    problem: str | None
    """지금 지표 정의로 이 인자가 안 맞으면 그 까닭 — 기준이 사라졌거나 그 분석이 이제 안
    된다."""
    on_home: bool = False
    """그 부서 홈에 올라가 있나(ADR 0119) — 부서와 함께 쓰는 것만 오른다."""
    can_pin: bool = False
    """홈에 올리거나 내릴 수 있나 — 부서와 함께 쓰는 것이고 그 부서의 관리자일 때."""
    kept: int = 0
    """남긴 결과 수(ADR 0119) — 여는지는 열 때 본다(남긴 사람이 보던 범위)."""
    alerts: int = 0
    """이 분석에서 만든 **내** 경보 수(ADR 0119)."""
    created_at: datetime
    updated_at: datetime


class KeptResultIn(BaseModel):
    note: str = Field(
        default="", max_length=1_000, description="무엇에 쓴 답인가 — 「11월 대책 회의」 처럼"
    )


class KeptResultOut(BaseModel):
    """남긴 결과 하나(ADR 0119) — 그때 그 사람의 눈으로 센 답 그대로. 목록에서는 `result` 가
    비고, 하나를 열면 분석 경로의 응답 그대로 실린다."""

    id: uuid.UUID
    saved_id: uuid.UUID
    note: str
    recipe: str
    recipe_label: str
    params: dict[str, str]
    created_by_label: str
    mine: bool
    can_delete: bool
    created_at: datetime
    result: dict[str, Any] | None = None


class KeptHiddenOut(BaseModel):
    """내가 열 수 없지만 삭제할 수 있는 남긴 결과 — 본문 · 인자 없이. 메모는 내가 남긴 것만
    싣는다(남의 메모에는 내가 못 보는 이름이 들었을 수 있다)."""

    id: uuid.UUID
    created_by_label: str
    mine: bool
    note: str = ""
    created_at: datetime


class KeptResultsOut(BaseModel):
    items: list[KeptResultOut]
    hidden: int = 0
    """남긴 사람이 보던 부서를 내가 다 못 보거나 열람 제한이 남긴 사람보다 더 걸려 못 여는
    결과 수."""
    hidden_deletable: list[KeptHiddenOut] = Field(default_factory=list)
    """`hidden` 가운데 내가 삭제할 수 있는 것(내가 남겼거나 그 저장한 분석을 수정할 수 있다) —
    열 수 없어도 삭제는 된다(삭제는 본문을 보이지 않는다). 상한이 찼을 때 비울 길이다."""
    limit: int


class SavedHomeIn(BaseModel):
    position: int | None = Field(default=None, ge=0, description="홈의 몇 번째에(0부터)")


class AnalysisAvailOut(BaseModel):
    """이 지표에 되는 분석(ADR 0014) — 안 되면 그 이유 한 줄. 화면이 고르개를 끄고 말로
    보인다."""

    recipe: str
    label: str
    ok: bool
    reason: str | None = None


class MetricOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    label: str
    description: str
    source_type_slug: str
    source_type_label: str
    spec: dict[str, Any]
    interval_hours: int
    is_active: bool
    overlap: bool
    measure_label: str
    grain: str | None
    cohort_grain: str | None
    dims: list[DimOut]
    broken: str | None = None
    """정의가 지금 안 지어지는 이유(칸이 지워짐 · 분모가 사라짐). 있으면 계산이 실패한다."""
    analyses: list[AnalysisAvailOut] = Field(default_factory=list)
    insights_off: bool = False
    """「눈여겨볼 것」 훑기를 끈 지표(ADR 0032)."""
    insights_scanned_at: datetime | None = None
    """이 지표 위에서 되는 분석과 안 되는 이유(ADR 0014)."""
    current_run_id: uuid.UUID | None
    last_run_at: datetime | None
    last_status: str | None
    last_error: str | None
    cells: int
    stale: bool
    """계산 시각이 주기의 세 배보다 오래됐거나 아직 한 번도 안 셌다."""
    created_at: datetime
    updated_at: datetime
    checked: DefinitionCheckOut | None = None
    """사람이 뜻을 확인했나(ADR 0118) — 「검증 뒤 바뀜」 은 늘, 「미검증」 은 검증된 지표가
    하나라도 있는 설치에서만. `changed` 면 확인한 뒤 정의가 바뀐 것이다 — 확인된 뜻으로 읽지
    않는다."""
    saved_analyses: list[SavedAnalysisOut] = Field(default_factory=list)
    """그 사람에게 보이는 저장한 분석(ADR 0118) — 목록 · 상세 응답에만 싣는다."""


class MetricIn(BaseModel):
    slug: str = Field(min_length=1, max_length=SLUG_MAX)
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    source_type_slug: str = Field(min_length=1, max_length=SLUG_MAX)
    spec: MetricSpec
    interval_hours: int = Field(default=24, ge=0, le=24 * 30)
    is_active: bool = True

    @field_validator("interval_hours")
    @classmethod
    def _whole_days(cls, value: int) -> int:
        return whole_days(value)


def whole_days(value: int) -> int:
    """주기는 **하루 미만(시간마다)이거나 날 단위(N일마다 밤)** 다 — 36시간 같은 값은 「밤에
    센다」 와 「시간마다 센다」 어느 쪽인지 말이 안 된다."""
    if value >= 24 and value % 24:
        raise ValueError(
            "하루 이상 주기는 날 단위입니다(24 · 48 · 72 …) — N일마다 밤에 셉니다. "
            "하루보다 자주 세려면 23시간 이하로."
        )
    return value


class MetricPatch(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    spec: MetricSpec | None = None
    interval_hours: int | None = Field(default=None, ge=0, le=24 * 30)
    is_active: bool | None = None

    @field_validator("interval_hours")
    @classmethod
    def _whole_days(cls, value: int | None) -> int | None:
        return None if value is None else whole_days(value)


class PlanIn(BaseModel):
    slug: str | None = Field(default=None, max_length=SLUG_MAX)
    """고치는 중이면 자기 slug — 자기 자신을 분모로 적은 것을 잡는다."""
    source_type_slug: str = Field(min_length=1, max_length=SLUG_MAX)
    spec: MetricSpec


class RuleTakenOut(BaseModel):
    rule: int
    """앞 규칙의 차례(1 부터)."""
    count: int


class RuleCountOut(BaseModel):
    """계획의 규칙 하나(ADR 0015)."""

    label: str
    matched: int
    """조건에 맞는 기록 — 앞 규칙과 상관없이."""
    won: int
    """이 규칙이 붙인 기록 — 첫 일치. 셀에 드는 수다."""
    taken_by: list[RuleTakenOut]
    """맞는데 앞 규칙이 가져간 것 — 규칙마다."""
    blocked: bool
    """맞는 기록은 있는데 한 건도 안 남는다(막힌 규칙)."""


class RulePlanOut(BaseModel):
    """계획의 규칙 기준 하나 — 규칙마다의 수 · 「기타」 의 수. 표본이면 `sampled`."""

    name: str
    label: str
    fingerprint: str
    """규칙 판의 지문 — 계산 기록의 `rules[].fingerprint` 와 같은 값이다."""
    rules: list[RuleCountOut]
    other: str
    other_count: int
    seen: int
    """센 기록 수(표본이면 표본의 수) — 몫의 분모."""
    sampled: bool


class PlanOut(BaseModel):
    ok: bool
    errors: list[str]
    warnings: list[str]
    rows: int | None
    """거르기를 통과한 기록 수."""
    estimated_cells: int | None
    overlap: bool
    dims: list[DimOut]
    period_from: str | None
    period_to: str | None
    rules: list[RulePlanOut] = Field(default_factory=list)
    """규칙 기준마다 규칙별 수 · 막힌 규칙 · 기타의 몫(ADR 0015)."""


class MetricSavedOut(BaseModel):
    metric: MetricOut
    job: JobOut | None
    """`recompute=true` 로 저장했으면 넣은 작업."""


class RulesVersionOut(BaseModel):
    """규칙 판 — 규칙(차례 포함)의 지문과 그 규칙을 저장한 사람 · 때."""

    name: str
    """규칙 기준의 이름."""
    fingerprint: str
    rules: int
    """규칙 수."""
    changed_at: datetime | None = None
    changed_by: str | None = None


class MetricRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID | None
    status: str
    watermark: datetime | None
    started_at: datetime
    finished_at: datetime | None
    rows: int
    cells: int
    error: str | None
    stats: dict[str, Any]
    mode: str = "full"
    """`full` 전부 다시 셌다 · `incremental` 바뀐 기간만(셀은 앞선 전량 실행의 것을 이어
    쓴다)."""
    periods: list[str | None] | None = None
    """증분이 다시 센 기간(시작일, 날짜를 못 읽은 칸은 null)."""
    note: str = ""
    """전량이면 왜 전량이었나, 증분이면 바뀐 기록 수."""
    rules: list[RulesVersionOut] = Field(default_factory=list)
    """이 계산이 쓴 **규칙 판**(규칙 기준마다 — ADR 0015). 지난달과 왜 다른지 가린다."""

    @model_validator(mode="after")
    def _rules_of_stats(self) -> MetricRunOut:
        if not self.rules:
            found = (self.stats or {}).get("rules") or []
            self.rules = [RulesVersionOut.model_validate(one) for one in found]
        return self


# --- 읽기 ---------------------------------------------------------------------------


class DrillOut(BaseModel):
    """이 셀을 이룬 기록의 **목록 조건** — `/api/objects/<타입>?<params>` 에 그대로."""

    type_slug: str
    params: dict[str, str]
    partial: list[str] = Field(default_factory=list)
    """조건으로 못 적은 축(부서 · 못 읽은 날짜 · 걸음 너머의 빈 값). 비어 있지 않으면 목록의
    수가 셀의 수보다 클 수 있다."""


class CellOut(BaseModel):
    dims: dict[str, str | None]
    labels: dict[str, str]
    """기준 값의 이름 — 참조는 상대의 이름, 날짜는 기간, 빈 값은 「(비어 있음)」."""
    period: str | None = None
    period_label: str | None = None
    cohort: str | None = None
    cohort_label: str | None = None
    age: int | None = None
    count: int
    value_count: int
    sum: float | None
    min: float | None
    max: float | None
    avg: float | None
    value: float | None
    """이 지표의 집계(count 면 count, avg 면 sum / value_count)."""
    ratio: float | None = None
    denominator: float | None = None
    closed: bool | None = None
    drill: DrillOut
    value_drill: DrillOut | None = None
    """조건 비율이면 조건에 맞는 기록(값)의 목록 — `drill` 은 셀의 기록 전부(분모)."""
    composition: float | None = None
    """구성비를 물었으면(`composition=<기준>`) 그 기준의 값들 사이의 몫(%) — 나머지 칸(기간 ·
    코호트 · 다른 기준)이 같은 셀끼리 합이 100. 건수 · 합계의 몫이다(비율의 몫이 아니다)."""


class DenominatorOut(BaseModel):
    metric: str
    label: str
    measure: str
    measure_label: str
    time: str | None
    per: float
    missing: int
    """분모가 없거나 0 이라 비율을 못 낸 셀 수."""
    truncated: bool
    grain: str | None = None
    """분모 지표의 기간 단위 — `data_through` 를 그 단위로 읽는다(짝짓지 않은 분모는 분자와
    단위가 다를 수 있다)."""
    data_through: date | None = None
    """분모 지표의 **기록 끝** — 건수가 있는 마지막 기간의 시작일(그 지표의 지금 실행이
    남긴 것, `ReadHeader.data_through` 와 같은 뜻). 조건 비율(같은 기록 전체가 분모)은 분자의
    것과 같아 비운다."""
    source_through: date | None = None
    """분모 지표의 **원천 기록 끝** — 분모 지표의 원천 타입 전체에서 시간 칸 날짜가 있는
    마지막 기간의 시작일(`ReadHeader.source_through` 와 같은 뜻). 분모 쪽 `data_gap` 을
    이것으로 판정한다. 조건 비율 · 이 칸이 생기기 전에 센 실행은 null."""
    data_gap: bool = False
    """분모 쪽만의 `data_gap`(분모의 원천 기록 끝으로 판정) — 판매 대수가 멎었는데 인입은
    들어오면 그 뒤 기간의 비율은 분모가 빠졌거나(분모 없음) 덜 든 값이다. 기간으로 짝짓지 않은
    분모(`time` null)면 분모 합이 덜 든 것이다."""
    freshness: list[FreshnessOut] = Field(default_factory=list)
    """분모 지표의 원천 타입에 넣는 데이터 소스마다의 신선도(`ReadHeader.freshness` 와 같은
    모양). 조건 비율은 분자의 것과 같아 비운다."""


class StayOut(BaseModel):
    """머무는 기간 — 기간마다의 값이 최근 `periods` 기간의 합이다(ADR 0023)."""

    periods: int
    periods_from: str | None
    """기록마다 기간 수를 읽은 칸의 주소 — 있으면 기록마다 다르다(최대 `periods`)."""
    periods_from_label: str | None


class ReadHeader(BaseModel):
    """모든 읽기 응답의 머리 — **계산 시각 · 겹침 · 못 묶은 수 · 잘림을 숨기지 않는다.**"""

    slug: str
    label: str
    measure: str
    measure_label: str
    grain: str | None
    cohort_grain: str | None
    settle_days: int
    computed_at: datetime | None
    watermark: datetime | None
    stale: bool
    overlap: bool
    unbucketed: int
    """시간 칸을 못 읽어 기간이 없는 기록 수(전체 — 가시성과 무관)."""
    unbucketed_cohort: int
    negative_age: int
    truncated: bool
    denominator: DenominatorOut | None
    stay: StayOut | None = None
    """머무는 기간이 있는 지표 — 기간의 값은 그 기간에 생긴 것이 아니라 최근 N기간의 합이다."""
    data_through: date | None = None
    """**기록 끝** — 이 지표에서 건수가 있는 마지막 기간의 시작일(지금 실행이 셀 때 남긴
    것, 전체 — 가시성과 무관). 보여 주는 값이다 — 빈 기간은 `source_through` 로 판정한다. 계산
    시점의 기간보다 뒤로 가지 않는다(날짜 칸의 오타가 끝을 미래로 밀지 않게). 시간 칸이 없는
    지표와 이 칸이 생기기 전에 센 실행은 null — 모르는 것이지 「비었다」 가 아니다."""
    source_through: date | None = None
    """**원천 기록 끝** — 원천 타입 **전체**(정의의 거르기 없이)에서 시간 칸 날짜가 있는 마지막
    기간의 시작일, 지운 기록 제외 · 계산 시점의 기간보다 뒤로 가지 않는다(지금 실행이 남긴 것).
    지표의 기록 끝은 거르기를 거친 기록이라 「소음」 만 센 지표 · 끝난 모델 · 정말 0건 · 드문
    지표에서 원천이 살아 있어도 멈춘다 — 그래서 빈 기간은 이것으로 판정한다. 기록 끝보다
    앞서지 않는다. 시간 칸이 없는 지표 · 이 칸이 생기기 전에 센 실행은 null(빈 기간으로 읽지
    않는다)."""
    checked: DefinitionCheckOut | None = None
    """사람이 뜻을 확인한 지표인가(ADR 0118) — `changed` 면 확인한 뒤 정의가 바뀌었다(분모 ·
    거르기가 달라졌을 수 있다). 이 설치가 지표 검증을 안 쓰면 null."""
    own_gap: bool = False
    """분자 쪽만의 빈 기간 — 원천 기록 끝의 다음 기간이 (닫힌 기간의 경계 - 여유)보다 앞이면
    참. 여유는 한 기간, 일 단위만 5일(주말 · 설 · 추석 연휴). 분자 · 분모가 둘 다 비면
    `own_gap` 과 `denominator.data_gap` 이 함께 참이다."""
    data_gap: bool = False
    """**닫힌 기간이 통째로 비었나**(분자 · 분모 어느 쪽이든) — `own_gap` 또는
    `denominator.data_gap`. 닫힌 기간의 경계는 계산 시각에서 나와 원천이 멎어도 앞으로 가므로,
    그 뒤 닫힌 기간의 0건은 「정말 0건」 이 아니라 「아직 안 들어옴」 일 수 있다. 지표 단위의
    사실이라 읽은 기간 범위와 상관없다(분석의 주의는 범위가 원천 기록 끝 안에서 끝나면 빠진다).
    수는 바꾸지 않는다 — 끝쪽 0건이 진짜일 때도 있다."""
    scope: str | None = None
    """자료 범위 표지(ADR 0083) — 이 지표의 원천 타입과 분모 지표의 원천 타입에 적힌 `scope`.
    모두 같으면 그 값, 섞였으면 `mixed`(예: 해외 인입을 국내 판매로 나눈 비율 — 무엇이
    섞였는지는 `scope_mix`), 모두 미지정이면 null."""
    scope_mix: list[str] = Field(default_factory=list)
    """`scope` 가 `mixed` 일 때 섞인 값들(미지정은 「(미지정)」). 아니면 빈 목록."""
    freshness: list[FreshnessOut] = Field(default_factory=list)
    """원천 타입에 넣는 데이터 소스마다의 신선도 — 목록 · 통계의 `freshness` 와 같은 모양(꺼 둔
    것도, 이름 순). 원천 하나만 멎으면 다른 원천이 들어와 원천 기록 끝(최댓값)이 새것이라 빈
    기간이 안 선다 — 그 하나를 이것이 말한다(분석은 주의 `source_issue`). 들어오는 원천이 없는
    타입(손 · MCP 입력)은 빈 목록."""
    link: str | None = None
    """같은 조건의 지표 화면 주소(라우터 기준, `/metrics/<slug>?tab=…`) — 사람이 눌러 같은 것을
    본다. 읽기 · 분석 경로가 싣는다(`links.screen_link`)."""
    link_missing: list[str] = Field(default_factory=list)
    """요청에 있었지만 화면이 주소로 받지 못해 `link` 에서 빠진 인자 이름 — 비어 있지 않으면 연
    화면은 이 답과 조건이 다르다(예: `cohort_from`, 표의 `by=age`)."""
    later_count: int = 0
    """**그 뒤** — 그럴듯한 해 뒤(`later_from` 부터 — 「종료 없음」 9999-12-31 · 먼 미래
    오타)의 기간(추이) · 코호트(코호트 행렬)에 든 기록 수. 추이 · 행렬은 그 기간을 그리지 않고
    끝을 그럴듯한 해 안의 마지막 기간에 둔다 — 그 값 하나가 끝을 정하면 9999년의 마지막 기간은
    다음이 없어 500 이었고, 먼 미래 오타는 빈 기간 수천 개를 0 으로 그렸다. 그럴듯한 해 안의
    끝(`period_to` · `cohort_to`)을 주면 그 범위를 그대로 그리고 0 이다 — 끝이 그 뒤면
    (`period_to=9999-12-31` — 「끝 없이」) 끝이 열린 것과 같아 센다. 표(`table`)는 셀을 그대로
    실어 늘 0, 분석은 주의(`later_excluded`)로 말하고 이 칸은 0."""
    later_from: date | None = None
    """그 뒤의 시작일(2100-01-01) — `later_count` 를 셌을 때만. 그 기간의 셀은 표(`table`,
    `by=period` · `by=cohort`)가 건 보기와 함께 그대로 싣는다."""


class TableOut(ReadHeader):
    dims: list[str]
    by: list[str]
    cells: list[CellOut]
    total_count: int
    total_value: float | None
    composition: str | None = None
    """구성비를 낸 기준 — 셀의 `composition` 이 그 기준의 몫이다."""


class PointOut(BaseModel):
    period: str
    label: str
    count: int
    value: float | None
    ratio: float | None
    prev: float | None
    """바로 앞 기간의 값."""
    yoy: float | None
    """한 해 전 같은 기간의 값."""
    closed: bool
    drill: DrillOut
    composition: float | None = None
    """구성비를 물었으면 그 기간의 선들(모든 값) 사이의 몫(%)."""


class LineOut(BaseModel):
    key: str | None
    label: str
    points: list[PointOut]


class SeriesTrimOut(BaseModel):
    """기간이 상한(`max_periods`)을 넘어 **최근 쪽만** 그렸다 — 그때 머리의 `truncated` 도
    참이다.

    빈 기간을 0 으로 채운 기간 목록은 상한까지만 편다. 예전에는 가장 이른 셀부터 펴다
    상한에서 멈춰, 날짜를 모를 때 적는 1970-01-01 접수일 하나로 일 단위 추이가 1970 ~
    1997년만 그리고 최근 자료를 말없이 버렸다(2026-12-19 점검). 자를 때는 **끝의 빈 기간**(범위
    안의 마지막 기록 뒤)부터 자르고 — 요청한 끝이 기록보다 훨씬 뒤여도 기록을 버리지 않는다 —
    그래도 넘으면 범위(`period_from`)를 안 주었을 때는 최근 쪽 상한 안의 **첫 기록부터**(줄은
    첫 기록부터다), 주었을 때는 그 범위의 최근 쪽 상한만큼 그린다. 수는 읽은 셀에서 센다."""

    max_periods: int
    """기간 상한(1만) — 일 단위 약 27년, 주 단위 약 192년, 월 단위 약 833년."""
    periods_total: int
    """자르기 전의 기간 수 — 범위의 시작(없으면 첫 셀)부터 끝까지."""
    shown_from: date
    """그린 첫 기간의 시작일 — 이 앞의 셀은 그리지 않았다. 그 앞을 보려면 `period_to` 를 이
    날로(`period_from` 과 함께) 좁혀 다시 읽는다."""
    earliest: date | None = None
    """그리지 않은 셀 가운데 가장 이른 기간 — 1970-01-01 · 1900-01-01 · 0001-01-01 이면 날짜를
    모를 때 적은 값일 수 있다. 그리지 않은 셀이 없으면 null."""
    dropped_cells: int
    """그리지 않은 셀 수(선마다 따로 센다)."""
    dropped_count: int
    """그 셀들의 기록 수 — 0 이면 빈 기간만 빠졌다."""


class SeriesOut(ReadHeader):
    split: str | None
    lines: list[LineOut]
    lines_truncated: bool
    composition: bool = False
    """점마다 그 기간의 구성비(%)가 실렸나."""
    trimmed: SeriesTrimOut | None = None
    """기간이 상한을 넘어 최근 쪽만 그렸으면 그 내역 — 아니면 null. 그린 첫 기간 앞의 기록은
    선에 없다(`dropped_count`)."""


class CohortCellOut(BaseModel):
    age: int
    count: int
    value: float | None
    cumulative: float | None
    ratio: float | None
    closed: bool
    drill: DrillOut


class CohortRowOut(BaseModel):
    cohort: str
    label: str
    denominator: float | None
    cells: list[CohortCellOut]


class CohortTrimOut(BaseModel):
    """코호트 x 경과 칸이 상한(`max_cells`)을 넘어 **최근 코호트 · 앞쪽 경과만** 실었다 — 그때
    머리의 `truncated` 도 참이다. 실은 것은 `rows` · `ages` 이고, 셀이 있는 범위 안에서 자른다
    (빈 앞쪽 코호트 · 빈 뒤쪽 경과는 싣지 않는다). 수는 읽은 셀에서 센다."""

    max_cells: int
    """칸 상한 — 읽기 셀 상한(`metrics_max_read_cells`)과 같다."""
    cohorts_total: int
    """자르기 전의 코호트 수 — 요청한 범위(없으면 셀이 있는 첫 코호트부터 마지막
    코호트까지)."""
    ages_total: int
    """자르기 전의 경과 칸 수 — 0 부터 가장 긴 경과까지."""
    dropped_cells: int
    """싣지 않은 칸 가운데 셀(기록)이 있던 칸 수."""
    dropped_count: int
    """그 칸들의 기록 수 — 0 이면 빈 칸만 빠졌다. 몇 건뿐이면 코호트 날짜(판매일 · 생산일)를
    잘못 넣은 기록일 수 있다(판매일을 모르는 기록의 1900-01-01 같은)."""


class CohortOut(ReadHeader):
    cumulative: bool
    ages: list[int]
    rows: list[CohortRowOut]
    trimmed: CohortTrimOut | None = None
    """코호트 x 경과 칸이 상한을 넘어 최근 코호트 · 앞쪽 경과만 실었으면 그 내역 — 아니면 null.
    앞선 코호트는 `cohort_to`(실은 첫 코호트) · `cohort_from` 으로 좁혀 다시 읽는다."""


class DimValueOut(BaseModel):
    value: str | None
    label: str
    count: int


class DimValuesOut(BaseModel):
    name: str
    label: str
    kind: str
    values: list[DimValueOut]
    truncated: bool


# --- 경보(ADR 0016) ---------------------------------------------------------------------


class AlertIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    recipe: str = Field(description="sprt · control · changes")
    params: dict[str, str] = Field(
        default_factory=dict,
        description="분석 경로의 쿼리 그대로 — 거르기는 `d.<기준>`, 경보만의 것은 `recent` · "
        "`launched_within` · `notify_not_worse`",
    )
    saved_id: uuid.UUID | None = Field(
        default=None,
        description="저장한 분석에서 만든다(ADR 0119) — 그 분석의 인자를 그대로 쓰고 "
        "`params` 로는 경보만의 것만 더한다. `recipe` 는 그 분석과 같아야 한다",
    )


class AlertPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_active: bool | None = None


class AlertFindingOut(BaseModel):
    key: str
    title: str
    detail: dict[str, Any]
    new: bool
    """이 경보가 아직 안 본 것 — 다음 계산에서 알림이 된다(`held` 면 판정 유보로 적힌다)."""
    held: bool = False
    """미반영 구간이 있는 계산에서 선 새 결론 — 다음 계산에서 알리지 않고 판정 유보로 적힌다
    (ADR 0059)."""


class AlertCheckOut(BaseModel):
    """지금 확인 — 알리지도 적지도 않는다. 만들 때는 이것이 「처음부터 있던 것」 이 된다."""

    run_id: uuid.UUID | None
    findings: list[AlertFindingOut]
    notes: list[str]
    """건너뛴 것 · 보정 — 「전작을 못 찾은 모델 2개」, 「α 를 모델 12개로 나눴습니다」."""


class AlertOut(BaseModel):
    id: uuid.UUID
    metric: str
    metric_label: str
    name: str
    recipe: str
    recipe_label: str
    params: dict[str, str]
    is_active: bool
    last_checked_at: datetime | None
    last_status: str | None
    last_error: str | None
    events: int
    created_at: datetime
    link: str
    """분석 탭을 이 인자로 연다 — 알림의 링크와 같다."""
    saved_id: uuid.UUID | None = None
    """저장한 분석에서 만들었으면 그 분석(ADR 0119) — 그 분석을 지우면 비워진다(경보는
    돈다)."""


class AlertSavedOut(AlertOut):
    baseline: AlertCheckOut | None = None
    """만들 때만 — 처음 확인에서 본 것(알리지 않았다)."""


class AlertEventOut(BaseModel):
    id: uuid.UUID
    alert_id: uuid.UUID
    alert_name: str
    metric: str
    metric_label: str
    recipe: str
    key: str
    title: str
    detail: dict[str, Any]
    baseline: bool
    held: bool = False
    """**판정 유보** — 미반영 구간이 있는 계산에서 선 결론이라 알리지 않았다(그 말은
    `detail.data_gap`). 자료가 들어온 확인에서 다시 서면 풀려 알림이 가고(그때 `created_at` 이
    바뀐다), 서지 않으면 지워진다(ADR 0059)."""
    run_id: uuid.UUID | None
    created_at: datetime
    """처음 본 때 — 판정 유보가 풀린 결론은 판정이 선 때."""
    link: str


class HomePinIn(BaseModel):
    """부서 홈에 올린다 — 이미 있으면 나눌 기준 · 자리만 고친다."""

    workspace_slug: str = Field(min_length=1, max_length=SLUG_MAX)
    split: str | None = Field(default=None, max_length=32)
    """선을 나눌 기준 이름 — 비우면 합계 한 줄."""
    position: int | None = Field(default=None, ge=0)
    """그 부서 홈에서 몇 번째 자리로(뷰와 같은 줄). 비우면 지금 자리 · 새것은 맨 끝."""


class HomePinOut(BaseModel):
    id: uuid.UUID
    workspace_slug: str
    workspace_name: str
    split: str | None
    home_order: int


# --- 눈여겨볼 것(ADR 0032) ------------------------------------------------------------------


class InsightOut(BaseModel):
    """플랫폼이 스스로 훑어 찾은 결론 하나."""

    id: uuid.UUID
    metric_slug: str
    metric_label: str
    kind: str
    """`change`(변화점) · `worse`(새 모델이 전작보다 나쁨) · `high`(다른 집단보다 높음) ·
    `signal`(관리도 신호)."""
    kind_label: str
    recipe: str
    recipe_label: str
    title: str
    detail: dict[str, Any]
    score: float
    """세기(|ln 적게 잡은 비|) x 근거(log10(1 + 건수)), 잠정이면 절반 — 줄 세우는 데만
    쓴다. 적게 잡은 비는 `detail.ratio_bound`."""
    first_seen_at: datetime
    last_seen_at: datetime
    past: bool
    """마지막 훑기에 다시 안 나왔다 — 지난 것."""
    dismissed: bool
    held: bool = False
    """**판정 유보** — 미반영 구간이 있는 훑기에서 새로 선 결론이다(그 말은 `detail.data_gap`).
    결론으로 말하지 않는다 — 자료가 들어온 훑기에서 다시 서면 풀리고 `first_seen_at` 이 그때로
    바뀐다. 목록은 판정 유보를 점수와 상관없이 뒤에 둔다(ADR 0059)."""
    link: str
    """그 분석을 그 인자로 연다 — 눌러서 본 것이 이 결론과 같다."""
    also: list[str] = Field(default_factory=list)
    """같은 줄(종류 · 제목의 수까지)이 선 다른 지표의 이름 — 같은 기록을 같은 분모로 센
    지표끼리는 같은 결론이 서서, 목록에는 점수 높은 쪽 하나만 보인다."""


class InsightsOut(BaseModel):
    items: list[InsightOut]
    total: int
    """거른 결론 수 — 여러 지표에 선 같은 줄은 하나로 센다(`items` 는 점수 높은 것부터
    일부)."""
    scanned_at: datetime | None
    """보이는 지표 가운데 가장 최근 훑기."""


class InsightDismissIn(BaseModel):
    dismissed: bool = True


class InsightScanIn(BaseModel):
    metric: str | None = None
    """이 지표만(slug). 비우면 켜진 지표 전부."""


class InsightScanOut(BaseModel):
    queued: int


class InsightSettingIn(BaseModel):
    off: bool


class InsightSettingOut(BaseModel):
    slug: str
    off: bool


class InsightWatchIn(BaseModel):
    """알림 받기를 켜고 끈다(ADR 0109). 같은 것을 다시 보내도 같은 답."""

    on: bool = True


class InsightWatchOut(BaseModel):
    slug: str
    watching: bool


class InsightWatchedOut(BaseModel):
    """내가 알림 받는 지표 하나."""

    slug: str
    label: str
    since: datetime
    """켠 때."""
    visible: bool
    """지금 그 지표의 결론이 보이는가 — 거짓이면 알림이 가지 않는다(부서 범위 설치에서 그
    지표의 셀이 든 부서가 늘었다). 알림 받기는 남아, 다시 보이면 다시 온다."""
    insights_off: bool
    """훑기가 꺼진 지표 — 훑지 않으니 알림도 없다."""
    is_active: bool
    """비활성 지표 — 다시 세지 않으니 훑기도 알림도 없다."""
