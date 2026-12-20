"""자동 파이프라인의 설정 — **설치마다 다르고, 서버 화면에서 바꾼다**(ADR 0124). 한
행(`id=1`).

과제 타입 · 개발 단계 칸 · 낱말 대응표 · 해시에 넣을 칸 · 결과 타입은 설치마다 온톨로지가
달라 코드에 박지 않는다(규격 SP-AP1). 서비스 계정 이메일만 `.env` 다 — 포털이 주는 값이고
형제 앱과 같은 자리다.

**타입은 id 로 쥔다.** slug 를 바꿔도(ADR 0093) 설정이 따라간다. 타입이 지워지면 빈 값이
된다 — 그때 도구는 `infra`(「정하지 않았다」)로 답한다. 칸은 키로 쥔다 — 키를 바꾸면
서비스가 「없는 칸」 으로 알린다(서버 화면에서 다시 고른다).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.modules.ontology.models import SLUG_MAX


class AutopipeSetting(Base):
    """자동 파이프라인 설정 한 행. **행이 없으면 아무것도 정하지 않은 것**이다."""

    __tablename__ = "autopipe_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_type_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="SET NULL"), nullable=True
    )
    """과제 타입(포털 계약의 이름은 `plm_task`) — 그 key 가 `subject.project` 다."""
    revision_key: Mapped[str] = mapped_column(String(48), default="", server_default="")
    """과제 타입의 개발 단계 칸 키 — 비우면 단계는 늘 `null`."""
    revision_map: Mapped[dict[str, str]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    """원래 값 → 계약 코드(`dv1` …). 값이 이미 계약 코드면 이것 없이 그대로 쓴다
    (`policy.revision_code`)."""
    input_keys: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """해시(`sha256`)에 넣을 과제 칸의 키 — 비우면 key · 단계만으로 센다."""
    result_type_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="SET NULL"), nullable=True
    )
    """「해석 결과」 타입 — `policy.RESULT_FIELDS` 의 키를 모두 가져야 한다."""
    relation_slug: Mapped[str] = mapped_column(String(SLUG_MAX), default="", server_default="")
    """결과 → 과제 관계 종류의 slug."""
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
