"""호출 예시 한 줄 = 질문 하나 + 그때의 MCP 호출들(ADR 0111).

설치 하나에 500개까지라 색인 없이 파이썬이 비슷한 것을 센다. 뜻의 자리(bge-m3)는 JSONB 로
둔다 — pgvector 칸을 쓰지 않는 것은 이 표가 작고, 뜻으로 찾기가 꺼진 설치에서도 표가 같아야
해서다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CallExample(Base):
    """**이 질문은 이렇게 부르면 맞다** — 시스템 관리자가 사람의 확인 뒤에 저장한다.

    같은 질문(`question_key` — 공백 · 대소문자를 고른 글)을 다시 저장하면 새 줄을 만들지 않고
    호출 · 메모를 바꾼다. 뜻의 자리는 저장할 때 바꿔 두고, 그때 쓴 모델 이름을 함께 둔다 —
    모델이 바뀌면 옛 자리는 쓰지 않는다.
    """

    __tablename__ = "ai_call_examples"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    question: Mapped[str] = mapped_column(Text)
    question_key: Mapped[str] = mapped_column(Text, unique=True)
    calls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    vector: Mapped[list[float] | None] = mapped_column(JSONB, nullable=True)
    vector_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    saved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    saved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
