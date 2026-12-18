"""문서 속 이름의 표 셋(ADR 0122).

    mention_targets        켠 타입 — 어느 축 타입의 어떤 이름(식별자 · 이름 · 별칭)을 찾나
    document_name_links    찾은 것 하나 — (문서를 가진 객체, 문서 키, 가리킨 객체)마다 한 줄.
                           확인 전 · 연결 · 아님
    document_name_scans    문서마다 찾아 본 판 — 판이 다르면 「바뀐 문서」

**본문은 바꾸지 않는다.** 링크 언급(`object_document_mentions`)은 저장마다 본문에서 통째로
다시 적히므로 거기 넣으면 한 번의 수정에 사라진다. 그래서 결정은 따로 적는다. 아무 타입도 켜지
않으면 세 표는 비어 있고 아무것도 읽지 않는다.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: 찾을 이름의 종류 — 식별자 · 이름 · 사람이 붙인 별칭. 원천의 식별자(`source:<slug>`)는
#: 쓰지 않는다(기계 번호라 문서에 잘 안 적히고 숫자뿐인 것이 많다).
NAME_KINDS = ("key", "label", "alias")
#: 줄의 상태 — 확인 전 · 연결 · 아님.
STATUSES = ("open", "linked", "dismissed")
#: 맞은 이름 — 식별자 표기 그대로 · 식별자 표기 다름 · 이름 · 별칭(앞일수록 확실하다).
MATCHES = ("key", "key_loose", "label", "alias")


class MentionTarget(Base):
    """켠 타입 하나 — 그 타입의 이름을 문서 본문에서 찾는다. 끄면 줄을 남기고 `enabled` 만
    거짓으로 둔다 — 「설정을 바꾼 때」(`updated_at`)를 워커의 차례가 본다."""

    __tablename__ = "mention_targets"

    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("object_types.id", ondelete="CASCADE"),
        primary_key=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    names: Mapped[list[str]] = mapped_column(
        JSONB, default=lambda: list(NAME_KINDS), server_default='["key", "label", "alias"]'
    )
    """찾을 이름 — `NAME_KINDS` 의 부분. 「기타 · 공통」 처럼 흔한 말이 이름인 타입은
    식별자만."""
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DocumentNameLink(Base):
    """문서 본문에서 찾은 이름 하나 — **그 이름이 가리키는 객체마다 한 줄.**

    사람이 정한 것(연결 · 아님)은 본문에서 그 이름이 사라져도 남는다(`present` 만 거짓) —
    같은 이름이 다시 적히면 다시 묻지 않는다. 확인 전인데 사라진 줄은 지운다."""

    __tablename__ = "document_name_links"
    __table_args__ = (
        UniqueConstraint("object_id", "key", "target_id", name="uq_document_name_links"),
        Index("ix_document_name_links_target", "target_id", "status"),
        Index("ix_document_name_links_document", "object_id", "key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("objects.id", ondelete="CASCADE")
    )
    """문서를 가진 객체."""
    key: Mapped[str] = mapped_column(String(80))
    """문서 속성의 키."""
    target_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("objects.id", ondelete="CASCADE")
    )
    """이름이 가리키는 객체."""
    status: Mapped[str] = mapped_column(String(12), default="open", server_default="open")
    present: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    """지금 본문에 그 이름이 있나 — 거짓이면 「언급한 문서」 에서 빠진다."""
    surfaces: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """본문에 적힌 모양 — 셋까지(「BT2041」 · 「BT-2041」)."""
    count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    snippet: Mapped[str] = mapped_column(Text, default="", server_default="")
    """처음 나온 문장(240자까지) — 문서를 볼 수 있는 사람에게만 나간다."""
    matched: Mapped[str] = mapped_column(String(12), default="label", server_default="label")
    rivals: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """같은 말에 맞은 다른 객체의 id — 있으면 추천하지 않는다(사람이 고른다)."""
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """마지막으로 본 문서의 판."""
    found_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DocumentNameScan(Base):
    """문서 하나를 찾아 본 기록 — 문서의 판이 이것과 다르면 「바뀐 문서」 다. 하루 한 번의
    「전부」 는 오래 안 본 것(`scanned_at`)부터."""

    __tablename__ = "document_name_scans"
    __table_args__ = (Index("ix_document_name_scans_scanned", "scanned_at"),)

    object_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("objects.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    found: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """본문에 있는 줄 수(확인 전 · 연결 · 아님)."""
