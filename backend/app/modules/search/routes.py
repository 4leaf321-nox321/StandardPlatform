"""전역 찾기 라우터 — `/api/search`.

한 경로뿐이다. 타입을 가리지 않고 찾고, 타입으로 좁히는 것도 같은 경로가 한다 —
좁히는 순간 다른 API 로 넘어가면 화면이 두 모양을 다뤄야 한다.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.board import services as board
from app.modules.objects import display, misses
from app.modules.search import definitions, services
from app.modules.search.schemas import (
    SearchDefinitionOut,
    SearchExcludedOut,
    SearchHitOut,
    SearchMeaningOut,
    SearchOut,
    SearchPostOut,
    SearchTypeOut,
)
from app.modules.semantic import services as semantic
from app.shared.auth import current_user
from app.shared.pagination import clamp_limit

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchOut)
def search(
    background: BackgroundTasks,
    q: str = Query(default="", description="이름·식별자·별칭의 일부"),
    type_slug: str | None = Query(default=None, alias="type"),
    limit: int | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    meaning: bool = Query(
        default=False,
        description=(
            "뜻이 가까운 것도 함께(ADR 0052) — 첫 쪽에만. "
            "찾을 말을 뜻으로 바꾸는 데 한 번 더 든다"
        ),
    ),
    exclude_types: list[str] = Query(
        default=[],
        description="뺄 타입 · 인터페이스(구현 타입 전부)의 slug — 여럿이면 되풀어 적는다",
    ),
    exclude_groups: list[str] = Query(
        default=[], description="뺄 메뉴 묶음의 slug — 그 묶음의 타입 전부가 빠진다"
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SearchOut:
    """이름·식별자·별칭으로 타입을 가리지 않고 찾는다.

    **볼 수 있는 것만 나온다**(`visible_owner_clause`). 남의 부서 것이 수에만 잡혀도
    그것은 샌 것이다. 뺄 타입 · 묶음은 어디서나 빠진다 — 모르는 이름은 422(SEARCH-0001).
    좁히지 않은 첫 쪽에는 그 말이 든 정의 · 지표 · 저장한 뷰도 따로 싣는다(`definitions`,
    ADR 0114 — 설명 첫 줄의 「다른 이름: A · B」 로도 걸린다).
    """
    capped = clamp_limit(limit)
    dropped = services.excluded(db, exclude_types, exclude_groups)
    skip = services.excluded_ids(dropped)
    found = services.search(
        db, user, q, type_slug=type_slug, limit=capped, offset=offset, exclude=skip
    )
    # 정의 · 지표 · 저장한 뷰(ADR 0114) — 좁히지 않은 첫 쪽에만, 게시판 글처럼 따로.
    defined: list[definitions.DefinitionHit] = []
    defined_total = 0
    if type_slug is None and offset == 0 and len(q.strip()) >= services.MIN_QUERY:
        defined, defined_total = definitions.search(db, user, q, exclude=skip)
    if (
        found.total == 0
        and found.records == 0
        and found.projected == 0
        and offset == 0
        and not dropped
        # 정의의 이름 · 다른 이름으로 걸렸으면 그 말은 객체가 아니라 정의를 불렀다 — 별칭
        # 후보로 남기면 검토함에 객체에 붙일 수 없는 말이 쌓인다.
        and not any(one.rank <= 2 for one in defined)
    ):
        # 뺀 것이 있으면 남기지 않는다 — 뺀 곳에 있었을 수 있다(「없는 말」 이 아니다).
        # **못 찾은 말은 별칭 후보로 남는다** — 응답 뒤에, 실패해도 이 답과 무관하게. 타입을
        # 안 골랐으면 범위는 「통합 검색」(빈 글자)이다.
        misses.note(background, user, type_slug or "", q, "search")
    # 게시판 글 — 좁히지 않은 첫 쪽에만. 타입을 골랐으면 그 타입을 찾는 것이고, 글은 쪽을
    # 넘기지 않는다(나머지는 「게시판에서 모두 보기」).
    posts: list[tuple[Any, int]] = []
    posts_total = 0
    if type_slug is None and offset == 0 and len(q.strip()) >= services.MIN_QUERY:
        posts, posts_total = board.search_posts(db, q)
    # **뜻이 가까운 것** — 검색 화면과 MCP `search(meaning=True)` 가 물을 때만(별칭 후보 창
    # 같은 다른 부르는 곳은 글자만 쓴다). 글자로 이미 찾은 줄은 뺀다 — 같은 것을 두 번 보이지
    # 않게.
    meaning_state = ""
    near: list[semantic.Near] = []
    narrowed = False
    reranked = ""
    if meaning and offset == 0 and len(q.strip()) >= services.MIN_QUERY:
        meaning_state, near, narrowed, reranked = semantic.nearest(
            db,
            user,
            q,
            among=services.meaning_among(db, type_slug, skip),
            exclude=[one.id for one in found.hits],
        )
    # 보여 줄 이름(ADR 0088) — 찾기는 이름 · 식별자 · 별칭 그대로, 보이는 줄만 앞머리를 붙인다.
    shown = display.labels(db, user, [one.row for one in near])
    shown.update(display.labels_for_ids(db, user, [one.id for one in found.hits]))
    return SearchOut(
        q=q.strip(),
        total=found.total,
        types=[
            SearchTypeOut(
                type_slug=one.type_slug,
                type_label=one.type_label,
                icon=one.icon,
                count=one.count,
                usage=one.usage,
            )
            for one in found.types
        ],
        records=found.records,
        projected=found.projected,
        items=[
            SearchHitOut(
                id=one.id,
                type_slug=one.type_slug,
                type_label=one.type_label,
                icon=one.icon,
                label=one.label,
                display_label=shown.get(one.id, one.label),
                key=one.key,
                matched=one.matched,
                matched_text=one.matched_text,
                exact=one.exact,
            )
            for one in found.hits
        ],
        limit=capped,
        offset=offset,
        min_query=services.MIN_QUERY,
        posts=[
            SearchPostOut(
                id=post.id,
                title=post.title,
                author_name=post.author_name,
                created_at=post.created_at,
                comment_count=comments,
                snippet=board.snippet(post.body, q),
            )
            for post, comments in posts
        ],
        posts_total=posts_total,
        definitions=[
            SearchDefinitionOut(
                kind=one.kind,
                slug=one.slug,
                label=one.label,
                type_slug=one.type_slug,
                type_label=one.type_label,
                matched=one.matched,
                alias=one.alias,
                description=one.description,
                view_query=one.view_query,
            )
            for one in defined
        ],
        definitions_total=defined_total,
        excluded=[
            SearchExcludedOut(
                slug=one.slug, label=one.label, kind=one.kind, types=len(one.type_ids)
            )
            for one in dropped
        ],
        meaning=[
            SearchMeaningOut(
                id=one.row.id,
                type_slug=one.object_type.slug,
                type_label=one.object_type.label,
                icon=one.object_type.icon,
                label=one.row.label,
                display_label=shown.get(one.row.id, one.row.label),
                key=one.row.key,
                similarity=one.similarity,
                section=one.heading,
                anchor=one.anchor,
                same=one.same,
                relevance=one.relevance,
            )
            for one in near
        ],
        meaning_state=meaning_state,
        meaning_rerank=reranked,
        meaning_narrowed=narrowed,
    )
