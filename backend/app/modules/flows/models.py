"""상태 흐름의 표 둘(ADR 0121 1단계).

    state_flows          흐름 하나 — 선택 속성 하나의 「바뀔 수 있는 값」 + 처음 값 + 방식
    state_flow_changes   그 속성의 값 변경 하나 — 흐름 안 · 밖, 길, 사람. 머문 날의 근거

**정하지 않으면 아무 일도 없다.** 흐름이 없는 타입의 쓰기는 이 표를 읽지도 쓰지도
않는다. 옛 판으로 되돌려도 옛 판은 이 표를 모를 뿐 그대로 돈다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

#: 방식 — 「경고만」(받고 적고 알린다) · 「막기」(사람 · AI 의 수정은 거절, 적재는 적기만).
MODES = ("warn", "block")
#: 흐름 밖 변경의 종류.
KINDS = ("not_in_flow", "not_initial", "cleared", "action_only")
#: 값을 바꾼 길 — 사람 · AI 의 수정(막기에서 거절하는 길)과 그 밖(적기만 한다). 되돌리기
#: (이력의 복원 · 일괄 수정 복원 · 묶음 되돌리기)는 **예전 값으로 돌아가는 일**이라 막지
#: 않는다 — 막으면 잘못 넣은 것을 되돌릴 길이 없어진다. 키트는 묶음으로, 코어 구독은 데이터
#: 소스로 들어온다.
MANUAL_PATHS = ("edit", "create", "bulk_edit", "action")
RECORDED_PATHS = ("revert", "merge", "import", "bundle", "datasource", "migration", "job")
PATHS = (*MANUAL_PATHS, *RECORDED_PATHS)
#: 관리자 사유 · 값의 길이.
REASON_MAX = 500


class StateFlow(Base):
    """흐름 하나 — **이 속성은 이 걸음으로만 바뀐다.**

    속성에 id 로 묶는다(키가 아니라) — 키 바꾸기(ADR 0093)가 흐름을 놓치지 않고, 속성을 지우면
    흐름도 함께 간다."""

    __tablename__ = "state_flows"
    __table_args__ = (UniqueConstraint("property_id", name="uq_state_flows_property"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("property_defs.id", ondelete="CASCADE")
    )
    mode: Mapped[str] = mapped_column(String(10), default="warn", server_default="warn")
    mode_since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    """지금 방식이 된 때 — 막기로 바꿀 때 「경고만으로 둔 뒤 흐름 밖 변경 N건」 을
    여기서부터 센다."""
    steps: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    """`[{from, to, action?}]` — 걸음 하나가 줄 하나. `action` 이 있으면 그 행동으로만
    (2단계)."""
    initial: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """만들 때 · 빈 값에서 처음 정할 때 쓸 수 있는 값. 비면 아무 값."""
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class StateFlowChange(Base):
    """흐름이 있는 속성의 값 변경 하나 — **흐름 안의 변경도 적는다**(머문 날의 근거).

    만들기는 흐름 밖일 때만 적는다(만든 때 · 처음 값은 객체가 안다). 흐름을 지우면
    함께 지운다."""

    __tablename__ = "state_flow_changes"
    __table_args__ = (
        Index("ix_state_flow_changes_object", "object_id", "at"),
        Index("ix_state_flow_changes_flow", "flow_id", "at"),
        Index(
            "ix_state_flow_changes_off",
            "flow_id",
            "at",
            postgresql_where=text("NOT on_flow"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    flow_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("state_flows.id", ondelete="CASCADE")
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("objects.id", ondelete="CASCADE")
    )
    from_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    on_flow: Mapped[bool] = mapped_column(Boolean)
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    """흐름 밖이면 그 종류(`KINDS`)."""
    path: Mapped[str] = mapped_column(String(20))
    """바꾼 길(`PATHS`)."""
    by_token: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """액세스 토큰(AI · 스크립트)이었나 — 막기로 바꾸면 깨질 수 있는 것이 이것이다."""
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(200), default="", server_default="")
    """그때의 이름 — 계정이 지워져도 누가 했는지 남는다(감사 기록과 같다)."""
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    """막기에서 관리자가 적은 사유(화면만)."""
    action_run_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), nullable=True
    )
    """행동의 효과로 바뀌었으면 그 실행(2단계)."""
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
