"""호출 예시의 창구(ADR 0111) — `/api/call-examples`.

읽기(비슷한 예시 찾기 · 전부)는 로그인한 누구나 · 읽기 토큰. 저장 · 삭제 · 다시 계산은 **시스템
관리자만** — 예시는 그 설치의 모든 AI 를 끌고 가서, 한 사람의 틀린 예시가 모두의 답을 틀리게
한다. 개인 토큰은 `ontology:write` 로 쓴다(`app/main.py`). 범위가 있어도 사람의 권한이 막는다.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.aiexamples import services
from app.modules.aiexamples.models import CallExample
from app.modules.aiexamples.schemas import (
    QUESTION_MAX,
    CallExampleIn,
    CallExampleOut,
    CallExamplesOut,
    CallExamplesRefreshOut,
    CallOut,
)
from app.shared.auth import current_user, require_system_admin

router = APIRouter(prefix="/call-examples", tags=["call-examples"])


def _labels(db: Session, rows: list[CallExample]) -> dict[uuid.UUID, str]:
    ids = {row.saved_by_id for row in rows if row.saved_by_id}
    if not ids:
        return {}
    found = db.execute(select(User.id, User.display_name).where(User.id.in_(ids)))
    return {user_id: name for user_id, name in found.tuples()}


def _out(
    row: CallExample,
    labels: dict[uuid.UUID, str],
    known: set[str],
    *,
    score: float | None = None,
    by: services.By | None = None,
) -> CallExampleOut:
    return CallExampleOut(
        id=row.id,
        question=row.question,
        calls=[
            CallOut(tool=one["tool"], args=dict(one.get("args") or {})) for one in row.calls
        ],
        note=row.note,
        saved_by_label=labels.get(row.saved_by_id) if row.saved_by_id else None,
        saved_at=row.saved_at,
        created_at=row.created_at,
        score=score,
        by=by,
        stale=services.stale_of(row.calls, known),
        meaning=bool(row.vector) and row.vector_model == services.model_name(),
    )


@router.get("", response_model=CallExamplesOut)
def call_examples(
    q: str = Query(
        "",
        max_length=QUESTION_MAX,
        description="물은 질문 — 비슷한 예시를 높은 것부터. 비우면 전부(최근 저장 순)",
    ),
    limit: int = Query(3, ge=1, le=5, description="돌려줄 수(물었을 때)"),
    db: Session = Depends(get_db),
    _user: User = Depends(current_user),
) -> CallExamplesOut:
    found = services.search(db, q, limit)
    rows = [one.row for one in found.found]
    labels = _labels(db, rows)
    known = services.known_types(db)
    items = [_out(one.row, labels, known, score=one.score, by=one.by) for one in found.found]
    saved = len(rows) if found.how == "전부" else services.saved_count(db)
    return CallExamplesOut(
        items=items,
        total=len(items),
        saved=saved,
        limit=services.LIMIT,
        how=found.how,
        problem=found.problem,
    )


@router.post("", response_model=CallExampleOut)
def call_example_save(
    payload: CallExampleIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_system_admin),
) -> CallExampleOut:
    row = services.save(db, user, payload)
    db.commit()
    db.refresh(row)
    return _out(row, _labels(db, [row]), services.known_types(db))


@router.post("/refresh", response_model=CallExamplesRefreshOut)
def call_examples_refresh(
    db: Session = Depends(get_db),
    _user: User = Depends(require_system_admin),
) -> CallExamplesRefreshOut:
    """뜻의 자리가 없거나 옛 모델의 것인 예시를 지금 모델로 다시 바꾼다(「다시 계산」)."""
    done, problem = services.refresh(db)
    db.commit()
    return CallExamplesRefreshOut(done=done, problem=problem)


@router.delete("/{example_id}", status_code=204)
def call_example_delete(
    example_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(require_system_admin),
) -> Response:
    services.delete(db, user, example_id)
    db.commit()
    return Response(status_code=204)
