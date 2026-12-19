"""데이터 규칙의 표 넷(ADR 0120).

    data_rules          규칙 하나 — 목록 조건 + 이름 · 근거 · 심각도 · 범위
    data_rule_runs      확인 한 번 — 위반 추이(지우지 않는다)
    data_rule_hits      지금 위반 중인 객체 — 확인마다 덮는다, 규칙마다 `HITS_MAX` 개
    data_rule_watches   알림 받기

**규칙은 쓰기를 막지 않는다.** 그래서 이 표들은 어느 쓰기 길에도 끼지 않고, 옛 판으로 되돌려도
옛 판은 이 표를 모를 뿐 그대로 돈다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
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

NAME_MAX = 100
#: 근거 — 문서 · 조항 · 회의 몇 줄.
BASIS_MAX = 500
#: 「경고」 · 「주의」 — 홈 「남은 일」 의 warning · info.
SEVERITIES = ("warning", "info")
#: 통로 — 누가 · 무엇으로 저장했나. `mcp` 는 대화에서 사람이 확인한 뒤 AI 가 저장한 것.
VIAS = ("screen", "mcp", "api")
#: 확인 한 번의 끝 — 끝까지 셈 · 시간 넘음 · 조건을 못 세움(없는 칸 등) · 그 밖의 오류 · 밤
#: 확인의 시간 안에 차례가 오지 않음(「이번 밤 못 돎」 — 세지 않았다, 위반은 지난 확인의 것).
STATES = ("ok", "time", "broken", "error", "skipped")


class DataRule(Base):
    """규칙 하나 — **그 타입의 목록에 이 조건을 걸면 0건이어야 한다.**

    부서 규칙(`workspace_id`)은 그 부서가 가진 객체만 본다 — 고칠 수 있는 사람이 그 부서의
    관리자라, 남의 부서 객체를 세면 그 수는 못 지우는 숫자가 된다. 없으면 전사 규칙(시스템
    관리자)."""

    __tablename__ = "data_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="CASCADE"), index=True
    )
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    """있으면 그 부서의 규칙(그 부서 객체만), 없으면 전사."""
    name: Mapped[str] = mapped_column(String(NAME_MAX))
    basis: Mapped[str] = mapped_column(Text, default="", server_default="")
    severity: Mapped[str] = mapped_column(
        String(16), default="warning", server_default="warning"
    )
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    """저장된 뷰의 조건과 같은 모양 — `[{field, op, value, exclude, edge}]`."""
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    rebaseline: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    """다음 확인이 기준선인가 — 처음 · 사람이 조건을 수정한 뒤 · 다시 활성화한 뒤 · 부서
    통폐합이 이 규칙이나 그 부서의 객체를 옮긴 뒤(부서 규칙이 세는 객체가 바뀐다). 기준선은
    알리지 않는다. 이름 바꾸기 · 옮기기가 주소를 고친 것은 뜻이 같아 세우지 않는다."""
    via: Mapped[str] = mapped_column(String(16), default="screen", server_default="screen")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DataRuleRun(Base):
    """확인 한 번. **지우지 않는다** — 규칙 100개면 한 해 3.6만 줄이고, 위반 추이가
    이것이다."""

    __tablename__ = "data_rule_runs"
    __table_args__ = (Index("ix_data_rule_runs_rule_started", "rule_id", "started_at"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("data_rules.id", ondelete="CASCADE")
    )
    reason: Mapped[str] = mapped_column(String(16), default="timer", server_default="timer")
    """`timer`(밤) · `saved`(저장 · 조건 수정 직후) · `manual`(「지금 확인」)."""
    state: Mapped[str] = mapped_column(String(16))
    total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    new: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """새로 선 위반 — 기준선이거나 `HITS_MAX` 를 넘으면(지난 확인이 넘었어도) 셀 수 없어
    None."""
    gone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    baseline: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """규칙 쪽 기준선이었나 — 처음 · 조건 수정 · 다시 활성화 · 부서 통폐합 뒤. `HITS_MAX` 를
    넘었다가 내려온 확인도 「새로」 를 세지 않는 기준선이지만 이 표시는 세우지 않고 new · gone
    을 비워 말(`message`)로만 밝힌다 — 밤의 전체 수에 따라 서는 것이라, 전부를 보지 않는
    사람에게 보이면 그 사람이 못 보는 위반까지 든 수가 상한을 넘었는지 알려 준다."""
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class DataRuleHit(Base):
    """지금 위반 중인 객체 하나 — 확인마다 덮는다. 지워지거나 합쳐진 객체의 줄은 읽을 때
    건너뛰고 다음 확인이 지운다."""

    __tablename__ = "data_rule_hits"
    __table_args__ = (Index("ix_data_rule_hits_object", "object_id"),)

    rule_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("data_rules.id", ondelete="CASCADE"),
        primary_key=True,
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("objects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DataRuleWatch(Base):
    """**이 규칙에 새 위반이 서면 나에게 알려 달라** — 만든 사람은 처음부터(ADR 0109)."""

    __tablename__ = "data_rule_watches"
    __table_args__ = (
        UniqueConstraint("rule_id", "user_id", name="uq_data_rule_watches_pair"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("data_rules.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
