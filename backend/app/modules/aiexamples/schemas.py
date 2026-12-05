from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: 질문 · 메모 · 호출의 크기 — 예시는 꼴이지 자료가 아니다.
QUESTION_MAX = 300
NOTE_MAX = 500
CALLS_MAX = 5


class CallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    """MCP 도구 이름 — MCP 가 보내기 전에 제 도구인지 본다."""
    args: dict[str, Any] = Field(default_factory=dict)


class CallExampleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=QUESTION_MAX)
    calls: list[CallIn] = Field(min_length=1, max_length=CALLS_MAX)
    note: str = Field(default="", max_length=NOTE_MAX)


class CallOut(BaseModel):
    tool: str
    args: dict[str, Any]


class CallExampleOut(BaseModel):
    id: uuid.UUID
    question: str
    calls: list[CallOut]
    note: str
    saved_by_label: str | None
    saved_at: datetime
    created_at: datetime
    score: float | None = None
    """비슷한 정도(0 ~ 1) — 찾을 때만. `by` 가 「뜻」 이면 코사인, 「글자」 면 두 글자 겹침."""
    by: Literal["뜻", "글자"] | None = None
    stale: list[str] = Field(default_factory=list)
    """낡음 — 인자가 가리키는 타입이 지금 없다(이름 바꾸기 · 삭제 뒤). 본뜨지 않는다."""
    meaning: bool
    """뜻의 자리가 지금 모델의 것으로 있나 — 없으면 글자로만 찾힌다(「다시 계산」)."""


class CallExamplesOut(BaseModel):
    items: list[CallExampleOut]
    total: int
    """돌려준 수 — 비슷한 것이 없으면 0(AI 도구마다의 0건으로 센다, ADR 0078)."""
    saved: int
    """이 설치에 저장된 예시 수."""
    limit: int
    """설치 하나에 저장할 수 있는 수."""
    how: Literal["뜻", "글자", "전부"]
    """이번에 어떻게 찾았나 — 물음이 없으면 「전부」(최근 저장 순)."""
    problem: str | None = None
    """뜻으로 못 찾은 까닭(꺼짐 · 닿지 않음) — 글자로만 찾았다."""


class CallExamplesRefreshOut(BaseModel):
    done: int
    """뜻의 자리를 새로 바꾼 예시 수."""
    problem: str | None = None
