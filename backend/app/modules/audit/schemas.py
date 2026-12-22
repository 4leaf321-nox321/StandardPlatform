"""감사·접근 로그 응답 형태. **읽기만 있다** — 고칠 수 있으면 감사가 아니다."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AuditEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    action: str
    action_label: str = ""
    """그 일의 이름(ADR 0125) — 「코어 조회」. 이름을 모르는 일(지금 번들에 없는 확장 ·
    옛 판)은 코드 그대로다."""
    actor_label: str
    actor_client: str | None
    """어느 통로로 들어왔나 — 비어 있으면 화면, 값이 있으면 그 도구다.

    **이 칸이 없으면 화면이 「관리자가 바꿨습니다」 라고만 말한다.** 그 관리자가
    직접 눌렀는지 자기 토큰을 쥔 스크립트가 눌렀는지는 다른 이야기다."""
    actor_token: str | None
    """쓴 개인 토큰의 이름."""
    target_table: str
    target_id: uuid.UUID | None
    target_label: str
    changes: dict[str, Any]
    reason: str | None
    request_id: str | None
    created_at: datetime
    hidden_properties: list[str] = Field(default_factory=list)
    """**볼 수 없는 칸**(열람 제한, ADR 0112) — 객체 기록에서 보는 사람에게 가려 `changes`
    의 속성 전 · 후에서 뺀 칸의 키(그 타입의 가린 칸 전부 — 이 기록에 값이 있었는지도 말하지
    않게). 여기 든 칸은 「안 바뀌었다」 가 아니라 「볼 수 없다」 로 읽는다."""


class AuditActionOut(BaseModel):
    action: str
    label: str


class AuditActionGroupOut(BaseModel):
    """변경 이력의 「한 일」 한 묶음 — 거르는 자리가 이 모양 그대로 그린다."""

    key: str
    """`/audit/entries?group=<key>` 로 이 묶음 전부."""
    label: str
    actions: list[AuditActionOut]


class AccessLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_label: str | None
    action: str
    path: str
    method: str
    status_code: int
    request_id: str | None
    client_ip: str | None
    created_at: datetime
