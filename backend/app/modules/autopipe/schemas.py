"""자동 파이프라인의 입출력(ADR 0124) — 엔진이 읽는 칸은 계약(HWAX 포털
`docs/auto-pipeline/contract.md` v1.3)의 이름 그대로다. 설정 화면의 칸은 시스템 관리자의
것이다."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

State = Literal["queued", "running", "done", "failed", "cancelled"]
Verdict = Literal["pass", "fail", "marginal", "unknown"]
MissingKind = Literal["project_key", "revision", "input", "human_input", "infra", "permission"]


# --- 엔진이 부르는 것(계약 §2) -----------------------------------------------------


class AutoSubjectOut(BaseModel):
    project: str | None
    """과제 key — 받은 글자 그대로(결과 봉투) · 허브의 과제 key(변경 목록)."""
    revision: str | None
    """개발 단계 코드 — 모르면 null(짐작하지 않는다)."""
    refs: dict[str, str] = Field(default_factory=dict)
    """앱마다의 id — 이 플랫폼은 설치 이름(`APP_SLUG`)에 과제 객체 id 를 싣는다."""


class AutoInputOut(BaseModel):
    kind: str
    ref: str
    sha256: str


class AutoReadyOut(BaseModel):
    current: bool
    """과제가 사용 중이고 개발 단계를 알 때만 참 — 엔진 규칙의 `<APP_SLUG>.current`."""


class AutoChangeOut(BaseModel):
    """바뀐 과제 하나(`auto_changes`)."""

    subject: AutoSubjectOut
    inputs: list[AutoInputOut]
    ready: AutoReadyOut
    updated_at: str
    """과제가 바뀐 때(ISO 8601, UTC `Z`)."""


class AutoChangesOut(BaseModel):
    items: list[AutoChangeOut]
    next_since: str
    """다음에 줄 `since` — 불투명한 글자다. 쪽이 남았으면(`complete: false`) 다음 쪽을
    가리킨다."""
    complete: bool
    """끝까지 받았나 — 거짓이면 `next_since` 로 곧바로 다시 묻는다."""


class AutoProfileEntryOut(BaseModel):
    """`auto_profiles` 의 profile 하나 — 계약의 칸 이름 그대로."""

    id: str
    title: str
    description: str
    version: int
    inputs: list[dict[str, Any]]
    sync: bool
    """참이면 `auto_submit` 이 끝난 채로 돌아온다(`state: done`)."""
    outputs: list[str]
    cost: dict[str, Any] | None = None


class AutoCatalogOut(BaseModel):
    app_version: str
    """비지 않는 글 — 모르면 `unknown`(계약 3.3)."""
    service_identity: bool
    """서비스 계정으로 결과를 받을 수 있나 — 이메일 · 계정 · 승인 · 관리자 아님 · 위임."""
    profiles: list[AutoProfileEntryOut]


class AutoMissingOut(BaseModel):
    kind: MissingKind
    name: str
    why: str


class AutoCheckIn(BaseModel):
    subject: dict[str, Any]
    profile: str = Field(min_length=1, max_length=64)
    upstream: dict[str, Any] | None = None
    """`{"<앞 단계 id>": <그 단계의 결과 봉투>}`."""


class AutoCheckOut(BaseModel):
    ready: bool
    missing: list[AutoMissingOut]
    inputs: list[AutoInputOut]


class AutoSubmitIn(AutoCheckIn):
    idem_key: str = Field(min_length=1, max_length=200)
    """엔진이 만든 64자 소문자 16진수 — 모양은 서비스가 본다(말을 정해 답하려고)."""


class AutoSubmitOut(BaseModel):
    run_ref: str
    state: State
    created: bool


class AutoStatusOut(BaseModel):
    state: State
    progress: float | None = None
    detail: str | None = None


class AutoMetricOut(BaseModel):
    name: str
    label: str
    unit: str
    """**늘 채운다**(계약 3.3) — 개수는 「개」."""
    value: int | float


class AutoArtifactOut(BaseModel):
    kind: str
    location: str


class AutoResultOut(BaseModel):
    """결과 봉투(계약 §2 `auto_result`)."""

    run_ref: str
    subject: AutoSubjectOut
    profile: str
    app_version: str
    verdict: Verdict
    metrics: list[AutoMetricOut]
    artifacts: list[AutoArtifactOut]
    inputs: list[AutoInputOut]
    notes: list[str]
    finished_at: str


# --- 서버 화면(시스템 관리자) — 엔진은 부르지 않는다 -------------------------------


class AutopipeSettingIn(BaseModel):
    """설정 저장 — 준 칸 모두를 그대로 적는다(빈 값은 「정하지 않음」)."""

    model_config = ConfigDict(extra="forbid")

    project_type_slug: str = Field(default="", max_length=64)
    revision_key: str = Field(default="", max_length=48)
    revision_map: dict[str, str] = Field(default_factory=dict, max_length=200)
    """원래 값 → 계약 코드(`dv1` …). 코드는 계약의 낱말이어야 한다."""
    input_keys: list[str] = Field(default_factory=list, max_length=50)
    result_type_slug: str = Field(default="", max_length=64)
    relation_slug: str = Field(default="", max_length=64)


class AutopipeServiceOut(BaseModel):
    """서비스 계정의 상태 — 빠진 것을 말한다."""

    email: str
    """설정의 이메일(`AUTOPIPE_SERVICE_EMAIL`) — 비면 정하지 않았다."""
    account_found: bool
    user_id: uuid.UUID | None = None
    display_name: str | None = None
    delegation_enabled: bool
    """게이트웨이 위임이 켜져 있나(`HEAX_SSO_SECRET`)."""
    ready: bool
    problems: list[str]


class AutopipeFieldOut(BaseModel):
    key: str
    label: str
    data_type: str
    enum_options: list[str] = Field(default_factory=list)


class AutopipeTypeOut(BaseModel):
    slug: str
    label: str
    key_policy: str
    fields: list[AutopipeFieldOut]


class AutopipeSettingOut(BaseModel):
    project_type: AutopipeTypeOut | None = None
    revision_key: str
    revision_map: dict[str, str]
    input_keys: list[str]
    result_type: AutopipeTypeOut | None = None
    relation_slug: str
    updated_at: datetime | None = None
    updated_by_name: str | None = None


class AutopipePreviewRowOut(BaseModel):
    """미리 보기의 과제 하나 — 지금 설정으로 엔진이 받을 모양."""

    id: uuid.UUID
    key: str | None
    label: str
    status: str
    raw_revision: Any = None
    """단계 칸의 원래 값 — 대응표를 채울 때 본다."""
    revision: str | None
    current: bool


class AutopipeSetupOut(BaseModel):
    """서버 › 포털 연결 › 자동 파이프라인 — 설정 · 준비 상태 · 고를 것."""

    service: AutopipeServiceOut
    setting: AutopipeSettingOut
    problems: list[str]
    """결과를 받기 전에 고칠 것(타입 · 칸 · 관계) — 비면 엔진이 결과를 적을 수 있다."""
    service_identity: bool
    """`auto_profiles` 가 엔진에 주는 값과 같다."""
    revision_codes: list[str]
    """대응표에 고를 수 있는 코드의 보기(`pre` · `dv1` … `mp`)."""
    types: list[AutopipeTypeOut]
    """고를 수 있는 타입(사용 중인 것)."""
    relations: list[dict[str, Any]]
    """고를 수 있는 관계 종류 — slug · 이름 · 출발 · 도착 타입."""
    preview: list[AutopipePreviewRowOut]
    """지금 설정으로 과제 몇 개 — 최근에 바뀐 것부터."""
    raw_revision_values: list[str]
    """단계 칸에 들어 있는 값(많이 쓰인 것부터, 상한까지) — 대응표에 넣을 낱말."""


class AutopipeResultTypeIn(BaseModel):
    """「표준 모양으로 만들기」 — 결과 타입 · 관계 · 상태 흐름을 한 번에."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(default="auto_result", pattern=r"^[a-z][a-z0-9_]{1,31}$")
    label: str = Field(default="해석 결과", min_length=1, max_length=100)
    relation_slug: str = Field(default="auto_result_of", pattern=r"^[a-z][a-z0-9_]{1,31}$")
    nav_group_slug: str | None = Field(default=None, max_length=64)
