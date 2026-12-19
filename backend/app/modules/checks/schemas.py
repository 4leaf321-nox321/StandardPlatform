from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from app.modules.checks.models import NOTE_MAX

if TYPE_CHECKING:
    from app.modules.checks.services import State


class DefinitionCheckOut(BaseModel):
    """정의 · 지표의 검증 상태(ADR 0118) — 확인한 때의 지문과 지금을 읽을 때 견준다.

    목록 · 스키마에는 **밝힐 때만** 실린다: 「검증 뒤 바뀜」 은 늘, 「미검증」 은 그
    갈래(타입 · 지표)에 검증이 하나라도 있는 설치에서만. 없으면 이 칸이 null 이다."""

    state: str
    """`checked`(검증됨 — 확인한 뒤 뜻이 그대로) · `changed`(검증 뒤 바뀜 — 확인한 뒤 이름 ·
    설명 · 칸 · 정의가 바뀌었다, 다시 확인할 때까지 확인된 뜻으로 읽지 않는다) ·
    `unchecked`(미검증 — 사람이 뜻을 확인한 적이 없다)."""
    checked_by: str = ""
    checked_at: datetime | None = None
    note: str = ""
    """근거 — 무엇과 견줘 확인했나."""

    @classmethod
    def of(cls, state: State | None) -> DefinitionCheckOut | None:
        if state is None:
            return None
        return cls(
            state=state.state,
            checked_by=state.checked_by,
            checked_at=state.checked_at,
            note=state.note,
        )


class DefinitionCheckViewOut(DefinitionCheckOut):
    """화면의 한 대상 — 미검증도 밝히고, 이 사람이 검증할 수 있는지 함께."""

    kind: str
    slug: str
    label: str
    can_check: bool
    listed: bool = False
    """목록 · 스키마 · MCP 에 이 상태를 싣는가 — 「미검증」 이고 그 갈래에 검증이 하나도 없으면
    거짓(소음이라 싣지 않는다)."""
    fingerprint: str
    """지금 뜻의 지문 — 검증할 때 `expected_fingerprint` 에 그대로 보낸다. 그 사이 뜻이
    바뀌었으면 검증이 거절된다(CHECKS-0004)."""


class DefinitionCheckIn(BaseModel):
    note: str = Field(default="", max_length=NOTE_MAX)
    """근거 — 무엇과 견줘 확인했나(문서 이름 · 회의 · 담당 부서). 비워도 된다."""
    expected_fingerprint: str | None = Field(default=None, max_length=128)
    """화면이 읽은 뜻의 지문(상태 조회의 `fingerprint`) — 주면 지금 뜻이 그것과 같을 때만
    검증한다. 검토하는 사이 뜻이 바뀌었으면 409(CHECKS-0004)로 거절하고 아무것도 남기지 않는다
    — 본 적 없는 뜻을 확인한 사람 이름으로 남기지 않게. 안 주면(옛 화면) 지금 뜻을 검증한다."""


class DefinitionCheckChangedOut(BaseModel):
    kind: str
    slug: str
    label: str
    link: str
