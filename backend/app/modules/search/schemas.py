"""전역 찾기의 응답 형태."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class SearchTypeOut(BaseModel):
    """타입마다 몇 건. **좁히는 단추가 된다** — 상한에 걸렸을 때 나머지가 어디 있는지
    이것만이 말해 준다."""

    type_slug: str
    type_label: str
    icon: str
    count: int
    usage: str = "axis"
    """`log` 이면 기록 — 섞어 볼 때 줄에 안 섞고 이 수로만 보인다."""


class SearchHitOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    icon: str
    label: str
    display_label: str = ""
    """보여 줄 이름(앞머리 + 이름, ADR 0088). 찾기는 `label` · 식별자 · 별칭으로 한다 —
    앞머리로 찾으려면 그 칸을 검색 대상 속성에 넣는다."""
    key: str | None
    matched: str
    """label · key · alias — **왜 이게 나왔나.** 안 적으면 엉뚱해 보이는 줄이 오류로 읽힌다."""
    matched_text: str
    exact: bool = False
    """이름 · 식별자 · 별칭이 찾은 말과 **꼭 같다** — 이런 줄이 맨 위에 선다(꼭 맞음 → 그 말로
    시작 → 이름에 듦 → 식별자 · 별칭에만 듦, 같은 자리에서는 짧은 이름부터). 기록 타입으로
    좁힌 찾기는 이름 순이다."""


class SearchPostOut(BaseModel):
    """게시판 글 하나(ADR 0033) — 객체가 아니라 사람이 쓴 글이라 따로 싣는다."""

    id: uuid.UUID
    title: str
    author_name: str
    created_at: datetime
    comment_count: int
    snippet: str
    """본문에서 그 말이 든 자리 앞뒤 — 왜 걸렸나."""


class SearchDefinitionOut(BaseModel):
    """정의 · 지표 · 저장한 뷰 하나(ADR 0114) — 말로 찾은 「무엇을 부르는 이름인가」.

    객체가 아니라 정의라 따로 싣는다. 현업 말이 정의 이름과 다르면 설명 첫 줄의
    「다른 이름: A · B」 로 걸린다(`matched` = alias)."""

    kind: str
    """type(타입) · property(칸) · relation(관계 종류) · metric(지표) · view(저장한 뷰)."""
    slug: str
    """타입 · 관계 종류 · 지표의 slug, 칸의 키, 뷰의 id."""
    label: str
    type_slug: str = ""
    """칸 · 뷰가 속한 타입, 지표의 원천 타입(타입이면 자기). 관계 종류는 빈 글자."""
    type_label: str = ""
    matched: str
    """어디서 걸렸나 — label(이름) · slug · alias(다른 이름) · description(설명에만)."""
    alias: str = ""
    """다른 이름으로 걸렸으면 그 이름."""
    description: str = ""
    """설명의 첫 줄(다른 이름 줄 다음) — 무엇인지 한 줄."""
    view_query: dict[str, Any] | None = None
    """저장한 뷰면 그 조건(`q` · `conditions` · `status`) — 그 조건으로 목록을 연다."""


class SearchMeaningOut(BaseModel):
    """뜻이 가까운 것 하나(ADR 0052) — 글자는 안 겹쳐도 뜻이 가까워 걸린 객체."""

    id: uuid.UUID
    type_slug: str
    type_label: str
    icon: str
    label: str
    display_label: str = ""
    """보여 줄 이름(앞머리 + 이름, ADR 0088)."""
    key: str | None
    similarity: float
    """코사인 유사도(0 ~ 1) — 클수록 가깝다."""
    section: str = ""
    """문서의 절에서 걸렸으면 그 절의 경로(「3. 결과 › 3.1 모서리 찍힘」, ADR 0054)."""
    anchor: str = ""
    """그 절의 제목 id — 상세 주소 뒤에 `#` 로 붙이면 그 절로 간다."""
    same: int = 0
    """글이 똑같은 다른 객체의 수 — 하나만 세우고 수로 말한다."""
    relevance: float | None = None
    """리랭커가 질문과 함께 읽고 매긴 관련도(0 ~ 1, ADR 0072) — 줄은 이 차례다. 리랭크하지
    않았으면(`meaning_rerank` 가 ready 가 아니면) 비고 줄은 거리(`similarity`) 차례다."""


class SearchExcludedOut(BaseModel):
    """뺀 것 하나 — 무엇을 빼고 찾았는지 답이 말한다(보낸 이름이 맞았는지 보는 근거)."""

    slug: str
    label: str
    kind: str
    """type · interface(구현 타입 전부) · group(메뉴 묶음의 타입 전부)."""
    types: int
    """그래서 빠진 타입의 수."""


class SearchOut(BaseModel):
    q: str
    total: int
    """**쪽을 넘겨 닿는** 줄의 수(`offset` + `limit` 로 넘긴다). 섞어 볼 때는 기록(`records`)과
    부서 · 계정 같은 투영 타입(`projected`)을 뺀 수다 — 투영 타입은 첫 쪽에만 타입마다 다섯까지
    얹힌다. 좁혔으면 그 타입의 수."""
    types: list[SearchTypeOut]
    records: int = 0
    """섞어 볼 때 줄에 안 섞은 기록의 수(ADR 0011) — 그 타입으로 좁히면 나온다."""
    projected: int = 0
    """섞어 볼 때 `total` 에 안 넣은 투영 타입(부서 · 계정)의 수 — 첫 쪽(`offset=0`)에 타입마다
    다섯까지만 얹고, 그 타입으로 좁히면 쪽을 넘겨 다 나온다. 좁혔으면 0."""
    items: list[SearchHitOut]
    limit: int
    offset: int
    min_query: int
    """이 글자 수부터 찾는다. 화면이 「두 글자 이상」 이라고 말할 근거."""
    posts: list[SearchPostOut] = []
    """제목 · 본문에 그 말이 든 게시판 글, 새 글부터 다섯 — **좁히지 않은 첫 쪽에만.**"""
    posts_total: int = 0
    """그 말이 든 글 전부의 수 — 다섯보다 많으면 「게시판에서 모두 보기」."""
    definitions: list[SearchDefinitionOut] = []
    """그 말이 이름 · slug · 키 · 다른 이름 · 설명에 든 정의 · 지표 · 저장한 뷰, 꼭 맞는 것부터
    열 — **좁히지 않은 첫 쪽에만**(ADR 0114). 현업 말로 「무엇을 부르는가」 를 찾는 길이다."""
    definitions_total: int = 0
    """그 말이 든 정의 · 지표 · 뷰 전부의 수."""
    excluded: list[SearchExcludedOut] = []
    """뺀 타입 · 묶음(`exclude_types` · `exclude_groups`) — 수 · 줄 · 부서 · 계정 · 뜻이
    가까운 것에서 함께 빠졌다. 안 뺐으면 빈 목록."""
    meaning: list[SearchMeaningOut] = []
    """뜻이 가까운 것(ADR 0052) — `meaning=true` 로 물은 첫 쪽에만, 글자로 찾은 줄은 뺀다."""
    meaning_state: str = ""
    """ready · off(켠 타입이 없거나 끔) · unavailable(Ollama 에 못 닿음) · slow(뜻 찾기 질의가
    시간 상한을 넘어 끊음 — 글자로 찾은 것만 있다, ADR 0117).

    안 물었으면 빈 글자."""
    meaning_rerank: str = ""
    """관련도로 골랐나(ADR 0072) — ready(리랭커가 질문과 함께 읽고 관련도 기준 이상만 냈다 — 빈
    `meaning` 은 「뜻으로 관련 있는 것이 없다」) · off(리랭커를 끈 설치 — 거리로만) ·
    unavailable(리랭커를 못 불러 이번에는 거리로만 — 관계없는 것이 섞일 수 있다). 뜻으로 못
    찾았으면 빈 글자."""
    meaning_narrowed: bool = False
    """**덜 나왔을 수 있다** — 낼 수를 못 채웠는데 범위를 다 봤다고 할 수 없다(큰 범위는 HNSW
    색인이 가까운 조각을 먼저 받고 타입 · 부서로 나중에 거르고, 같은 글이 받는 수를 채울 수도
    있다). 이때 빈 `meaning` 은 「뜻으로도 없다」 가 아니다 — 더 구체적인 말로 다시 찾는다."""
