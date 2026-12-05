"""데이터 이관의 요청 모양(ADR 0104). 결과는 작업의 결과(`GET /api/jobs/{id}` 의
`result`)다."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ExportIn(BaseModel):
    """`POST /api/migration/export` — 아무것도 안 보내면 전부(첨부 파일 포함, 덧붙임 없이)."""

    model_config = ConfigDict(extra="forbid")

    groups: list[str] = Field(default_factory=list, max_length=200)
    """사이드바 묶음 slug — 비우면 전부(원 표를 비추는 타입 빼고)."""
    files: bool = True
    """첨부 파일 본체를 담나 — 끄면 첨부의 줄만 담고, 받는 쪽 저장소에 같은 내용이 없는 첨부는
    건너뛴다."""
    extras: list[Literal["metrics", "slides"]] = Field(default_factory=list, max_length=2)
    """덧붙임 — 지표 정의(`metrics`) · 장표 틀과 장표(`slides`)."""


class ApplyIn(BaseModel):
    """`POST /api/migration/plans/{job_id}/apply`."""

    model_config = ConfigDict(extra="forbid")

    workspace_map: dict[str, str | None] = Field(default_factory=dict)
    """원천 부서 slug → 이 설치의 부서 slug(`null` 은 전역). 안 적은 부서는 같은 slug 의 부서,
    없으면 전역."""
    fingerprint: str = Field(min_length=1, max_length=128)
    """미리 본 계획의 지문(계획 결과의 `fingerprint`)."""
