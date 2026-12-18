"""행동의 표 둘(ADR 0121 2단계).

    object_actions       행동 하나 — 타입에 정한 이름 있는 변경(입력 · 실행할 수 있을 때 ·
                         효과 · 실행 뒤 확인)
    object_action_runs   실행 하나 — 누가 · 어느 객체에 · 무엇을 넣어 · 무엇이 바뀌었나

**정하지 않으면 아무 일도 없다.** 행동이 없는 타입은 이 표를 읽지도 쓰지도 않는다. 옛 판으로
되돌려도 옛 판은 이 표를 모를 뿐 그대로 돈다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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

#: 누가 실행하나 — 그 객체를 수정할 수 있는 사람(기본) · 그 객체를 가진 부서의 구성원까지 ·
#: 소유 부서 관리자와 시스템 관리자만.
RUN_BY = ("editors", "members", "managers")
#: 입력 칸의 종류 — 속성과 같은 이름. 파일 · 문서 · 주소는 받지 않는다(행동의 입력은 한 번 쓰고
#: 마는 값이다).
INPUT_TYPES = ("text", "text_long", "number", "date", "bool", "enum", "object_ref")
#: 효과 넷 — 값 지정 · 관계 추가 · 관계 해제 · 알림. 임의 코드 · 식은 받지 않는다.
EFFECT_KINDS = ("set", "link", "unlink", "notify")
#: 값 정하기의 값 — 정한 값 · 입력 · 오늘 · 빈 값.
SET_SOURCES = ("const", "input", "today", "clear")
#: 알림 받는 사람 — 소유 부서 관리자 · 지켜보는 사람 · 둘 다.
NOTIFY_TO = ("managers", "watchers", "both")
#: 실행한 통로 — 화면(로그인) · 토큰(AI · 스크립트).
VIAS = ("screen", "token")


class ObjectAction(Base):
    """행동 하나 — **정해진 변경 여럿을 이름 하나로.** 「단종 처리」 는 단계를 단종으로 정하고
    대체 부품을 잇고 쓰는 모델의 부서에 알린다.

    입력 · 조건 · 효과는 JSONB 칸에 둔다. 입력을 속성 표에 넣으면 속성 정의를 읽는 곳 서른
    남짓이 행동의 입력을 타입의 속성으로 읽는다."""

    __tablename__ = "object_actions"
    __table_args__ = (
        UniqueConstraint("type_id", "key", name="uq_object_actions_type_key"),
        UniqueConstraint("type_id", "label", name="uq_object_actions_type_label"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str] = mapped_column(String(64))
    """흐름의 「행동으로만」 · API · MCP 가 부르는 이름(영문 소문자 · 숫자 · `_`)."""
    label: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    """근거 · 절차서 — 단추 옆과 AI 의 스키마에 그대로 실린다."""
    run_by: Mapped[str] = mapped_column(
        String(10), default="editors", server_default="editors"
    )
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    """실행할 수 있을 때 — 목록 · 데이터 규칙과 같은 조건 문법. 비면 언제나."""
    inputs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    """`[{key, label, data_type, required, enum_options?, ref_type_slug?, help?}]`."""
    effects: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    """차례대로 하는 효과 — `kind` 가 `set` · `link` · `unlink` · `notify`."""
    check_rule_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """실행 뒤 확인 — 효과를 다 한 뒤 이 객체가 맞으면(= 위반) 실행하지 않는 데이터 규칙."""
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ObjectActionRun(Base):
    """실행 하나 — 행동이 지워져도 남는다(이름은 그때의 것). 바뀐 값의 앞뒤는 감사 기록
    `object.action` 에 있다 — 객체 이력이 그것으로 그 시점의 값을 짓는다."""

    __tablename__ = "object_action_runs"
    __table_args__ = (
        Index("ix_object_action_runs_object", "object_id", "at"),
        Index("ix_object_action_runs_action", "action_id", "at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("object_actions.id", ondelete="SET NULL"),
        nullable=True,
    )
    action_key: Mapped[str] = mapped_column(String(64))
    action_label: Mapped[str] = mapped_column(String(200))
    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="CASCADE")
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("objects.id", ondelete="CASCADE")
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(200), default="", server_default="")
    via: Mapped[str] = mapped_column(String(10), default="screen", server_default="screen")
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """무엇을 했나 — 바뀐 칸 · 추가 · 해제한 관계 · 알림 받은 수."""
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
