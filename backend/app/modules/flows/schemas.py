"""상태 흐름의 요청 · 응답(ADR 0121 1단계)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FlowStep(BaseModel):
    """걸음 하나 — 「시험 → 양산」. `action` 이 있으면 그 행동(키)으로만 간다(2단계)."""

    model_config = ConfigDict(populate_by_name=True)

    source: str = Field(alias="from", min_length=1, max_length=200)
    target: str = Field(alias="to", min_length=1, max_length=200)
    action: str | None = Field(default=None, max_length=40)


class StateFlowIn(BaseModel):
    type_slug: str
    property_key: str
    """선택 속성(값 하나)의 키."""
    steps: list[FlowStep] = Field(default_factory=list, max_length=400)
    initial: list[str] = Field(default_factory=list, max_length=200)
    """만들 때 · 빈 값에서 처음 정할 때 쓸 수 있는 값. 비우면 아무 값."""
    mode: Literal["warn", "block"] = "warn"
    """`warn`(경고만 — 받고 적는다) · `block`(막기 — 사람 · AI 의 수정은 거절, 적재는 적기만).
    새 흐름은 경고만으로 두고, 쌓인 기록을 본 뒤 막기로 바꾼다."""


class StateFlowPatch(BaseModel):
    """보낸 칸만 바뀐다 — 안 보낸 것(None)은 그대로."""

    steps: list[FlowStep] | None = Field(default=None, max_length=400)
    initial: list[str] | None = Field(default=None, max_length=200)
    mode: Literal["warn", "block"] | None = None


class StateFlowOut(BaseModel):
    id: uuid.UUID | None
    """미리 보기(아직 저장 안 함)면 None."""
    type_slug: str
    type_label: str
    property_key: str
    property_label: str
    options: list[str]
    """그 속성의 선택할 값 — 화면이 표를 이 차례로 그린다."""
    mode: str
    mode_since: datetime | None
    steps: list[FlowStep]
    initial: list[str]
    created_at: datetime | None
    updated_at: datetime | None


class PathCountOut(BaseModel):
    path: str
    """`edit` · `create` · `bulk_edit` · `action` · `revert` · `merge` · `import` · `bundle` ·
    `datasource` · `migration` · `job`."""
    label: str
    by_token: bool
    """사람 · AI 의 수정 길에서 토큰(AI · 스크립트)이었나."""
    count: int
    blocked: bool
    """막기에서 거절되는 길인가(사람 · AI 의 수정) — 아니면 적기만 한다."""


class TokenCountOut(BaseModel):
    actor: str
    """토큰 주인의 이름 — 막기로 바꾸면 그 토큰(사내 스크립트 · AI)의 수정이 거절된다."""
    count: int


class FlowSampleOut(BaseModel):
    object_id: uuid.UUID
    label: str
    before: str | None
    after: str | None
    kind: str
    kind_label: str
    path: str
    path_label: str
    by_token: bool
    actor: str
    at: datetime


class FlowImpactOut(BaseModel):
    """흐름 밖 변경이 길마다 몇 건이었나."""

    days: int
    total: int
    """대어 본 변경 수."""
    off: int
    """그중 흐름 밖."""
    blocked: int
    """그중 막기에서 거절됐을 것(사람 · AI 의 수정)."""
    paths: list[PathCountOut]
    tokens: list[TokenCountOut]
    samples: list[FlowSampleOut]
    complete: bool
    note: str = ""


class StateFlowPreviewOut(BaseModel):
    flow: StateFlowOut
    impact: FlowImpactOut
    """지난 90일의 감사 기록(수정만)에 이 흐름을 대어 본 것."""


class StateFlowDeletePlanOut(BaseModel):
    """흐름을 삭제하면 함께 삭제되는 기록(ADR 0121 §3 「삭제 확인에 그 수」) — 객체의 값 · 감사
    기록은 그대로다."""

    changes: int
    """변경 기록 전부 — 흐름 안 · 밖(머문 날의 근거)."""
    off: int
    """그중 흐름 밖 변경."""


class FlowChangeOut(BaseModel):
    id: int
    object_id: uuid.UUID
    object_label: str
    before: str | None
    after: str | None
    on_flow: bool
    kind: str | None
    kind_label: str
    path: str
    path_label: str
    by_token: bool
    actor: str
    override_reason: str | None
    at: datetime


class FlowQualityOut(BaseModel):
    """데이터 품질의 「상태 흐름」 한 줄 — 최근 30일, 보는 사람이 볼 수 있는 객체로."""

    flow: StateFlowOut
    changes: int
    off: int
    overrides: int
    """관리자 사유로 막기를 넘은 수."""
    paths: list[PathCountOut]


class FlowStayOut(BaseModel):
    value: str
    finished: int
    """그 값에서 다음 값으로 간 수(최근 1년)."""
    median_days: float | None
    staying: int
    """지금 그 값인 객체 수."""


class FlowNextOut(BaseModel):
    value: str
    action: str | None
    """있으면 그 행동(키)으로만."""
    action_label: str | None = None
    """그 행동의 이름 — 행동이 삭제됐으면 비어 있다."""


class ObjectFlowOut(BaseModel):
    flow_id: uuid.UUID
    property_key: str
    property_label: str
    mode: str
    current: str | None
    since: datetime | None
    """지금 값에 들어간 때 — 흐름을 정하기 전부터면 비어 있다."""
    nexts: list[FlowNextOut]
    recent: list[FlowChangeOut]
    can_override: bool
    """막기에서 사유를 적고 흐름 밖으로 수정할 수 있나(그 객체의 관리자, 화면에서만)."""
