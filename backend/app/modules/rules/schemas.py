"""데이터 규칙의 요청 · 응답(ADR 0120)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.objects.schemas import ConditionOut
from app.modules.rules.models import BASIS_MAX, NAME_MAX

#: 규칙 하나의 조건 수 — 목록 화면의 칩으로 읽을 수 있는 만큼.
CONDITIONS_MAX = 20

Severity = Literal["warning", "info"]


class DataRuleIn(BaseModel):
    """저장할 것 — 목록 조건 + 이름 · 근거 · 심각도 · 범위.

    `confirm` 은 **토큰(AI · 스크립트)의 저장에만** 쓴다 — 같은 내용으로 미리 본
    (`POST /api/data-rules/preview`) 표시다. 없으면 저장하지 않고 미리 보기를 돌려준다."""

    type_slug: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=NAME_MAX)
    conditions: list[ConditionOut] = Field(min_length=1, max_length=CONDITIONS_MAX)
    basis: str = Field(default="", max_length=BASIS_MAX)
    severity: Severity = "warning"
    workspace_slug: str | None = Field(default=None, max_length=64)
    """있으면 그 부서의 규칙(그 부서 관리자), 없으면 전사(시스템 관리자)."""
    confirm: str | None = Field(default=None, max_length=1000)


class DataRulePatch(BaseModel):
    """수정 — 조건을 바꾸면 다음 확인이 기준선이다."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    conditions: list[ConditionOut] | None = Field(
        default=None, min_length=1, max_length=CONDITIONS_MAX
    )
    basis: str | None = Field(default=None, max_length=BASIS_MAX)
    severity: Severity | None = None
    is_active: bool | None = None


class RuleObjectOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    label: str
    first_seen_at: datetime | None = None


class DataRuleRunOut(BaseModel):
    started_at: datetime
    finished_at: datetime | None
    reason: str
    state: str
    """`ok` · `time`(시간 넘음) · `broken`(깨짐) · `error`(확인 실패) · `skipped`(밤 확인의
    시간 안에 차례가 오지 않음 — 세지 않았고, 위반 수는 지난 확인의 것)."""
    total: int | None
    new: int | None
    gone: int | None
    baseline: bool
    """규칙 쪽 기준선(처음 · 조건 수정 · 다시 활성화 · 부서 통폐합 뒤)이었나 — 알리지 않았다.
    적어 둔 위반이 5,000건을 넘었다가 내려온 확인도 새로 · 풀림을 세지 않지만(null) 이 표시는
    세우지 않고 말(`message`)로 밝힌다."""
    seconds: float | None
    message: str
    """끝까지 못 센 까닭(시간 넘음 · 깨짐 · 실패 · 못 돎)이나, 끝까지 센 확인의 덧말(넘었다가
    내려옴 · 새 위반을 알리지 못함). 전부를 보지 않는 사람에게는 끝까지 센 확인의 말을
    비운다 — 밤의 전체 수에 따라 서는 말이다."""


class DataRuleOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    name: str
    basis: str
    severity: str
    conditions: list[ConditionOut]
    summary: str
    """조건을 사람의 말로 — 「단계 = 양산 · BOM › 단계 = 단종」."""
    workspace_slug: str | None
    workspace_label: str | None
    is_active: bool
    via: str
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    can_edit: bool
    watching: bool
    list_url: str
    """같은 조건을 건 목록 — 위반 목록이 곧 이것이다(보는 사람의 눈)."""
    violations: int | None
    """보는 사람의 눈으로 센 지금 위반 수. 아직 확인 전이거나 그 사람의 눈으로 조건이 서지
    않으면 None. 그 사람이 볼 수 없는 칸을 쓰는 규칙은 목록에 없다."""
    over: bool = False
    """적어 둔 위반(`HITS_MAX`)을 넘었다 — 수는 「그 이상」. 전부를 보지 않는 사람에게는 그
    사람이 다시 센 수가 그 상한에 닿았을 때."""
    last_run: DataRuleRunOut | None = None
    """지난 확인 — 전부를 보지 않는 사람에게는 수(total · new)가 그 사람의 수이고 풀림(gone)은
    비어 있다."""
    trend: list[int] = Field(default_factory=list)
    """최근 확인의 위반 수(옛 것부터, 끝까지 센 것만) — 전체 수라 보는 사람이 전부를 볼
    때만."""


class DataRuleDetailOut(DataRuleOut):
    objects: list[RuleObjectOut] = Field(default_factory=list)
    runs: list[DataRuleRunOut] = Field(default_factory=list)
    """확인 기록(최근 것부터) — 전부를 보지 않는 사람에게는 지난 확인만 그 사람의 수이고 그
    앞의 확인은 수가 비어 있다."""
    hidden_note: str | None = None
    """그 사람의 눈으로 다시 셌다는 말 — 못 보는 객체 · 못 보는 객체를 지나 선 위반은
    빠진다."""
    check_queued: bool = False
    """이 규칙의 확인(저장 직후 · 「지금 확인」)이 아직 시작 전으로 기다린다 — 그 확인이 시작될
    때의 조건으로 세므로 「지금 확인」 을 더 넣지 않는다(화면은 그 단추를 비활성화한다)."""


class DataRuleCheckOut(BaseModel):
    """「지금 확인」 의 답 — 확인은 작업(워커)이 한다."""

    status: str = "queued"
    already: bool = False
    """같은 규칙의 확인이 이미 대기 중이라 새로 추가하지 않았다 — 그 확인이 시작될 때의
    조건으로 센다."""


class DataRulePreviewOut(BaseModel):
    """저장하기 전에 — 무엇을 저장하나 · 지금 몇 건이 걸리나(그 사람의 눈)."""

    type_slug: str
    type_label: str
    name: str
    basis: str
    severity: str
    workspace_slug: str | None
    scope: str
    """「전사」 또는 「<부서> 부서가 가진 객체」."""
    conditions: list[ConditionOut]
    summary: str
    matching: int | None
    """지금 이 조건에 맞는 객체 수(그 사람의 눈, 목록과 같은 시간 상한) — 상한 안에 다 세지
    못했으면 None(밤 확인은 더 오래 센다 — `notes` 가 말한다)."""
    sample: list[RuleObjectOut]
    total_objects: int | None
    """그 범위의 객체 수 — 맞는 수가 그 절반을 넘으면 조건이 거꾸로일 수 있다. 다 세지 못했으면
    None."""
    notes: list[str] = Field(default_factory=list)
    confirm: str
    """저장에 넣을 표시 — 이 내용 · 이 사람 · 24시간. 내용이 하나라도 바뀌면 거절된다."""
    list_url: str


class DataRuleSavedOut(BaseModel):
    """저장 요청의 답 — 토큰이 `confirm` 없이 보냈으면 저장하지 않고 미리 보기만."""

    saved: bool
    rule: DataRuleOut | None = None
    preview: DataRulePreviewOut | None = None
    note: str = ""


class ObjectRuleViolationOut(BaseModel):
    rule_id: uuid.UUID
    name: str
    basis: str
    severity: str
    first_seen_at: datetime | None
    """밤 확인이 처음 본 때 — 그 뒤에 선 위반(지금 값으로만 본 것)이면 비어 있다."""
    checked_now: bool = True
    """지금 값으로 걸어 봤나. 아니면(시간 안에 못 봄) 지난 확인이 적은 것이다."""


class DataRuleListOut(BaseModel):
    rules: list[DataRuleOut]
    can_create: bool
    """이 사람이 규칙을 만들 수 있나(어느 부서든 관리자 · 시스템 관리자)."""
