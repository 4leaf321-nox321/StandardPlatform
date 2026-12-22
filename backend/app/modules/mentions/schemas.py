"""문서 속 이름(ADR 0122)의 요청 · 응답."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["open", "linked", "dismissed"]
NameKind = Literal["key", "label", "alias"]
_ALL_NAMES: tuple[NameKind, ...] = ("key", "label", "alias")


class ObjectRefOut(BaseModel):
    """객체 하나 — 보여 줄 이름(앞머리 포함)으로."""

    id: uuid.UUID
    type_slug: str
    type_label: str
    label: str
    key: str | None = None


class NameLinkOut(BaseModel):
    """문서에서 찾은 이름 하나."""

    id: uuid.UUID
    target: ObjectRefOut
    status: Status
    """open = 확인 전 · linked = 연결 · dismissed = 아님."""
    surfaces: list[str]
    """본문에 적힌 모양 — 다른 것 셋까지, 처음 나온 차례."""
    count: int
    """본문에 나온 횟수."""
    snippet: str
    """처음 나온 자리의 문장(240자까지, 마크다운 표시를 걷은 것)."""
    matched: str
    """무엇으로 맞았나 — key(식별자 그대로) · key_loose(식별자, 붙임표 · 띄어쓰기 · 대소문자
    차이) · label(이름) · alias(별칭)."""
    rivals: list[ObjectRefOut]
    """같은 말에 맞은 다른 객체 — 볼 수 있는 것만."""
    decided_by: str | None = None
    decided_at: datetime | None = None
    can_decide: bool
    """이 사람이 연결 · 아님을 정할 수 있나 — 문서를 가진 객체나 가리킨 객체를 수정할 수 있는
    사람."""


class DocumentNamesOut(BaseModel):
    """문서 하나의 「본문에서 찾은 이름」."""

    object_id: uuid.UUID
    key: str
    revision: int
    """문서의 지금 판(아직 안 썼으면 0)."""
    scanned_revision: int | None
    """찾아 본 판 — 지금 판과 다르면 다음 차례(1분 안)에 다시 찾는다."""
    scanned_at: datetime | None
    enabled: bool
    """이름을 찾을 타입이 하나라도 있나 — 없으면 시스템 관리자가 온톨로지 › 찾기 설정에서
    선택한다."""
    can_scan: bool
    """「지금 찾기」 를 할 수 있나 — 이 문서를 수정할 수 있는 사람."""
    rows: list[NameLinkOut]
    notes: list[str] = Field(default_factory=list)
    """목록에 대한 안내 — 보이는 확인 전이 한 편의 상한(가리킨 객체의 소유 부서 · 타입마다 처음
    나온 차례로 500개)에 닿았으면 그 말."""


class MentionOut(BaseModel):
    """이 객체를 언급한 문서 하나 — 본문의 링크(`link`)거나 사람이 연결한 이름(`name`)."""

    object_id: uuid.UUID
    """문서를 가진 객체."""
    type_slug: str
    type_label: str
    label: str
    key: str
    """문서 속성의 키."""
    property_label: str
    via: Literal["link", "name"]
    surfaces: list[str] = Field(default_factory=list)
    snippet: str = ""
    link_id: uuid.UUID | None = None
    """이름이면 그 줄 — 연결 · 아님 · 되돌리기에 쓴다."""
    status: Status | None = None
    can_decide: bool = False


class ObjectMentionsOut(BaseModel):
    mentions: list[MentionOut]
    """본문의 링크와 연결한 이름 — 최근에 고친 문서부터 한 쪽(`offset` · `limit`)."""
    mentions_total: int = 0
    """언급한 문서의 전체 수(링크 + 연결한 이름) — `offset + len(mentions)` 보다 크면 다음 쪽이
    있다(`?offset=`)."""
    offset: int = 0
    """`mentions` 의 시작 자리."""
    limit: int = 0
    """`mentions` 한 쪽의 수 — 100까지(`?limit=`)."""
    unconfirmed: list[MentionOut]
    """이 객체의 이름이 적힌 문서 중 아직 확인 전인 것 — 최근에 고친 문서부터 50건까지."""
    unconfirmed_total: int
    notes: list[str] = Field(default_factory=list)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    status: Status
    """linked = 연결 · dismissed = 아님 · open = 되돌리기(확인 전으로)."""


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisions: list[DecisionIn] = Field(min_length=1, max_length=200)


class DecideOut(BaseModel):
    changed: int
    """실제로 바뀐 줄 수 — 이미 그 상태였던 줄은 세지 않는다."""


class TargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type_slug: str
    enabled: bool
    names: list[NameKind] = Field(default_factory=lambda: list(_ALL_NAMES))
    """찾을 이름 — 식별자 · 이름 · 별칭(사람이 정한 것)."""


class TargetsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    targets: list[TargetIn] = Field(max_length=500)


class TargetStateOut(BaseModel):
    """축 타입 하나 — 이름을 찾나 · 어느 이름으로 · 찾은 수."""

    type_id: uuid.UUID
    slug: str
    label: str
    objects: int
    enabled: bool
    names: list[str]
    open: int
    linked: int
    dismissed: int


class ScanJobOut(BaseModel):
    id: uuid.UUID
    status: str
    full: bool
    created_at: datetime
    finished_at: datetime | None = None
    result: dict[str, Any] | None = None
    error: str | None = None


class DocumentScanOut(DocumentNamesOut):
    """「지금 찾기」 의 답 — 지금의 「본문에서 찾은 이름」 과 그 문서를 찾는 작업. 찾기는 요청
    안에서 하지 않는다 — 작업이 끝나면 「본문에서 찾은 이름」 을 다시 읽는다."""

    job: ScanJobOut | None = None
    """넣은 작업(`mention_scan_document` — `GET /api/jobs/{id}` 로 끝을 본다). 같은 문서로 넣은
    작업이 아직 기다리면 그 작업. 아직 쓴 적 없는 문서(판 0)나 문서 속성을 지운 문서면 찾을
    것이 없어 비어 있다."""


class TargetsOut(BaseModel):
    """온톨로지 › 찾기 설정의 「문서 속 이름 찾기」."""

    types: list[TargetStateOut]
    documents: int
    """문서 수(지우지 않은 객체의, 문서 속성이 아직 있는 것)."""
    pending: int
    """찾을 차례인 문서 수 — 안 본 것 · 판이 바뀐 것 · 「전부」 를 아직 못 다 본 것."""
    running: ScanJobOut | None = None
    last: ScanJobOut | None = None


class ScanOut(BaseModel):
    job: ScanJobOut
    queued: bool
    """새로 넣었나 — 거짓이면 이미 기다리거나 돌던 차례다."""
