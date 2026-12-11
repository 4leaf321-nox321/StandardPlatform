"""검증 한 줄 = 정의(타입 · 지표) 하나를 사람이 확인한 때(ADR 0118).

**상태를 저장하지 않는다.** 확인한 때의 지문만 두고, 읽을 때 지금 지문과 견줘 「검증됨 ·
검증 뒤 바뀜」 을 낸다 — 화면 · 정의 가져오기 · 코어 구독 · 이름 바꾸기 어느 길로 고쳐도
저절로 「바뀜」 이 된다. 길마다 「검증 풀기」 를 넣으면 새 길을 낸 사람이 그 한 줄을 잊는다.

대상은 종류마다 id 로 가리킨다(FK 없음 — 타입 · 지표 두 표를 한 칸으로). 대상이 지워지면 줄이
남지만 읽을 때 대상이 없으면 건너뛴다.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: 근거의 길이 — 문서 이름 · 회의 · 담당 부서 몇 줄.
NOTE_MAX = 500


class DefinitionCheck(Base):
    """**이 정의의 뜻을 이 사람이 이때 확인했다** — 대상마다 한 줄(다시 확인하면 덮는다, 이력은
    감사 `definition.check`)."""

    __tablename__ = "definition_checks"
    __table_args__ = (
        UniqueConstraint("kind", "target_id", name="uq_definition_checks_target"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    kind: Mapped[str] = mapped_column(String(16))
    """`type`(타입) · `metric`(지표)."""
    target_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True))
    fingerprint: Mapped[str] = mapped_column(String(64))
    """확인한 때의 뜻의 지문 — 이름 · 설명 · 칸(타입), 이름 · 설명 · 원천 · 정의(지표)."""
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    """근거 — 무엇과 견줘 확인했나(문서 · 회의 · 담당 부서)."""
    checked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
