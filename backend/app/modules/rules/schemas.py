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
    total: int | None
    new: int | None
    gone: int | None
    baseline: bool
    seconds: float | None
    message: str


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
    """보는 사람의 눈으로 센 지금 위반 수. 아직 확인 전 · 그 사람에게 없는 규칙이면 None."""
    over: bool = False
    """적어 둔 위반(`HITS_MAX`)을 넘었다 — 수는 「그 이상」."""
    last_run: DataRuleRunOut | None = None
    trend: list[int] = Field(default_factory=list)
    """최근 확인의 위반 수(옛 것부터, 끝까지 센 것만) — 전체 수라 보는 사람이 전부를 볼
    때만."""


class DataRuleDetailOut(DataRuleOut):
    objects: list[RuleObjectOut] = Field(default_factory=list)
    runs: list[DataRuleRunOut] = Field(default_factory=list)
    hidden_note: str | None = None
    """그 사람의 눈으로 다시 셌다는 말 — 못 보는 객체 · 못 보는 객체를 지나 선 위반은
    빠진다."""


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
