"""행동의 요청 · 응답(ADR 0121 2단계)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.objects.schemas import (
    ConditionOut,
    ObjectFlowWarningOut,
    ObjectRuleWarningOut,
)

KEY_RULE = r"^[a-z][a-z0-9_]{0,39}$"
RunBy = Literal["editors", "members", "managers"]
InputType = Literal["text", "text_long", "number", "date", "bool", "enum", "object_ref"]


class ActionInput(BaseModel):
    """입력 칸 하나 — 속성 정의와 같은 모양. 실행하는 사람이 그때 채운다."""

    key: str = Field(min_length=1, max_length=40, pattern=KEY_RULE)
    label: str = Field(min_length=1, max_length=100)
    data_type: InputType
    required: bool = False
    enum_options: list[str] = Field(default_factory=list, max_length=200)
    """선택(`enum`)일 때 선택할 값."""
    ref_type_slug: str | None = Field(default=None, max_length=64)
    """객체(`object_ref`)일 때 가리키는 타입."""
    help: str = Field(default="", max_length=300)


class ActionEffect(BaseModel):
    """효과 하나 — `kind` 가 정한 칸만 쓴다.

    - `set`(값 정하기): `field`(속성 키 · `status`) + `source`(`const` 정한 값 `value` ·
      `input` 입력 `input` · `today` 오늘 · `clear` 빈 값)
    - `link` · `unlink`(관계 추가 · 해제): `relation` + `direction`(`out` 이 객체에서 · `in` 이
      객체로) + `input`(상대를 선택하는 객체 입력 — 해제는 비우면 그 관계 전부)
    - `notify`(알림): `to`(`managers` 소유 부서 관리자 · `watchers` 지켜보는 사람 · `both`) +
      이어진 객체로 넓히려면 `via_relation`(+`via_direction`) 또는 `via_property`(참조 칸) +
      `note`(덧붙일 말)"""

    kind: Literal["set", "link", "unlink", "notify"]
    field: str | None = Field(default=None, max_length=64)
    source: Literal["const", "input", "today", "clear"] | None = None
    value: Any = None
    input: str | None = Field(default=None, max_length=40)
    relation: str | None = Field(default=None, max_length=64)
    direction: Literal["out", "in"] = "out"
    to: Literal["managers", "watchers", "both"] | None = None
    via_relation: str | None = Field(default=None, max_length=64)
    via_direction: Literal["out", "in"] = "out"
    via_property: str | None = Field(default=None, max_length=64)
    note: str = Field(default="", max_length=300)


class ObjectActionIn(BaseModel):
    type_slug: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=40, pattern=KEY_RULE)
    """흐름의 「행동으로만」 · API · MCP 가 부르는 이름 — 만든 뒤에는 바꾸지 않는다."""
    label: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    run_by: RunBy = "editors"
    conditions: list[ConditionOut] = Field(default_factory=list, max_length=20)
    """실행할 수 있을 때 — 목록의 조건 문법. 비면 언제나."""
    inputs: list[ActionInput] = Field(default_factory=list, max_length=20)
    effects: list[ActionEffect] = Field(min_length=1, max_length=20)
    check_rule_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    """실행 뒤 확인 — 효과를 다 한 뒤 이 객체가 맞으면(= 위반) 실행하지 않는 데이터 규칙."""
    is_active: bool = True
    sort: int = Field(default=0, ge=0, le=10_000)


class ObjectActionPatch(BaseModel):
    """보낸 칸만 바뀐다. 키는 바꾸지 않는다."""

    label: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    run_by: RunBy | None = None
    conditions: list[ConditionOut] | None = Field(default=None, max_length=20)
    inputs: list[ActionInput] | None = Field(default=None, max_length=20)
    effects: list[ActionEffect] | None = Field(default=None, min_length=1, max_length=20)
    check_rule_ids: list[uuid.UUID] | None = Field(default=None, max_length=20)
    is_active: bool | None = None
    sort: int | None = Field(default=None, ge=0, le=10_000)


class CheckRuleOut(BaseModel):
    id: uuid.UUID
    name: str


class ObjectActionOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    key: str
    label: str
    description: str
    run_by: str
    conditions: list[ConditionOut]
    conditions_text: str
    """실행할 수 있을 때를 사람의 말로 — 비면 언제나."""
    inputs: list[ActionInput]
    effects: list[ActionEffect]
    effects_text: list[str]
    """효과마다 한 줄 — 「단계 = 단종」 · 「대체됨 추가 — 입력 「대체 부품」」."""
    check_rules: list[CheckRuleOut]
    is_active: bool
    sort: int
    broken: str
    """정의가 지금 정의와 맞지 않으면 그 말(실행은 거절된다) — 비면 괜찮다."""
    runs: int
    last_run_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AvailableActionOut(BaseModel):
    """객체 하나에서 이 사람에게 보이는 행동."""

    key: str
    label: str
    description: str
    run_by: str
    inputs: list[ActionInput]
    conditions_text: str
    effects_text: list[str]
    can_run: bool
    why: str
    """못 하면 그 까닭 — 권한 · 정의 · 실행할 수 있을 때."""


class ActionRunIn(BaseModel):
    """실행 — `inputs` 는 입력 키 → 값. `confirm` 은 **토큰(AI · 스크립트)의 실행에만** 쓴다 —
    같은 입력으로 미리 본(`…/preview`) 표시다. 없으면 실행하지 않고 미리 보기를 돌려준다."""

    inputs: dict[str, Any] = Field(default_factory=dict)
    confirm: str | None = Field(default=None, max_length=1000)


class ActionChangeOut(BaseModel):
    field: str
    label: str
    before: Any = None
    after: Any = None


class ActionLinkOut(BaseModel):
    relation: str
    label: str
    """방향에 맞는 관계의 말."""
    direction: str
    other_id: uuid.UUID | None
    """상대 객체 — **이 답을 받는 사람이 못 보는 객체면 비었다**(입력 없는 관계 해제는 그
    사람이 못 보는 상대의 선도 해제한다)."""
    other_label: str
    """상대의 이름 — 못 보는 객체면 「(볼 수 없는 객체)」."""


class ActionRunOut(BaseModel):
    """실행 · 미리 보기의 답 — 같은 모양이다(미리 보기는 `ran` 이 거짓이고 아무것도 안
    남았다)."""

    ran: bool
    run_id: uuid.UUID | None
    action_key: str
    action_label: str
    object_id: uuid.UUID
    object_label: str
    type_slug: str
    changes: list[ActionChangeOut]
    linked: list[ActionLinkOut]
    unlinked: list[ActionLinkOut]
    notified: int
    """알림 받은(받을) 사람 수 — 이 객체를 지켜보는 사람은 따로 「「…」 실행」 알림을
    받는다."""
    notes: list[str]
    flow_warnings: list[ObjectFlowWarningOut]
    rule_warnings: list[ObjectRuleWarningOut]
    rule_warnings_note: str = ""
    confirm: str | None = None
    """토큰이 실행하려면 사람이 이 미리 보기를 확인한 뒤 이 값을 그대로 다시 보낸다(24시간)."""
    message: str


class ActionRunRecordOut(BaseModel):
    """실행 기록 하나."""

    id: uuid.UUID
    action_key: str
    action_label: str
    object_id: uuid.UUID
    object_label: str
    actor: str
    via: str
    """`screen`(화면) · `token`(AI · 스크립트)."""
    inputs: dict[str, Any]
    result: dict[str, Any]
    """바뀐 칸(`changes`) · 추가 · 해제한 관계(`linked` · `unlinked`) · 알림 받은
    수(`notified`). 관계의 상대 이름(`other_label`)은 읽는 사람 기준의 지금 이름이다 — 못 보는
    객체면 `other_id` 가 비고 「(볼 수 없는 객체)」(입력에 남은 그 id 도 같은 말로 가린다)."""
    at: datetime
