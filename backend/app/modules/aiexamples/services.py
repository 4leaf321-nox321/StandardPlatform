"""호출 예시 — 저장 · 비슷한 질문 찾기 · 낡음(ADR 0111).

## 비슷한 질문

물은 질문과 저장한 질문을 **뜻의 자리**(bge-m3)로 견준다 — 코사인 0.5 이상, 높은 것부터. 실측
(2026-12-06): 같은 꼴을 바꿔 말한 질문 0.68 ~ 0.88, 같은 분야 다른 대상 0.54, 꼴이 다른 질문
0.33 ~ 0.42. 뜻으로 찾기가 꺼졌거나 닿지 않으면 **두 글자씩 겹침**(Dice 0.3 이상)으로 찾는다 —
바꿔 말한 질문은 거의 못 잡지만(0.00 ~ 0.26) 같은 말을 쓴 질문은 잡는다.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.aiexamples.models import CallExample
from app.modules.aiexamples.schemas import CallExampleIn
from app.modules.ontology.models import ObjectType
from app.shared import audit, embedding
from app.shared.errors import AppError, NotFound, code

#: 설치 하나에 저장할 수 있는 예시 수 — 예시는 꼴이다. 같은 꼴이 수십 개면 AI 가 받는 것도
#: 같다.
LIMIT = 500
#: 호출들(JSON)의 크기 상한.
CALLS_BYTES = 8 * 1024
#: 뜻으로 견줄 때의 문턱(코사인)과 글자로 견줄 때의 문턱(Dice).
MEANING_MIN = 0.5
LETTERS_MIN = 0.3
#: 찾을 때 물은 질문을 뜻으로 바꾸며 기다리는 시간 — 넘으면 글자로 찾는다.
QUERY_SECONDS = embedding.QUERY_SECONDS
#: 저장할 때 기다리는 시간 — 넘으면 뜻의 자리 없이 저장한다(「다시 계산」 이 채운다).
SAVE_SECONDS = 15.0
OFF = "뜻으로 찾기가 비활성입니다(EMBEDDING_BACKEND=off) — 글자가 겹치는 질문만 찾습니다"


def question_key(question: str) -> str:
    """같은 질문인지 가르는 글 — 공백을 하나로, 대소문자를 고른다."""
    return re.sub(r"\s+", " ", question).strip().casefold()


def _letters(text: str) -> set[str]:
    """두 글자씩 — 글자 · 숫자만(공백 · 문장 부호를 뺀다). 한글은 낱자가 아니라 음절이다."""
    kept = "".join(one for one in text.casefold() if one.isalnum())
    return {kept[at : at + 2] for at in range(len(kept) - 1)} or ({kept} if kept else set())


def letters_score(left: str, right: str) -> float:
    """두 글자씩 겹침(Dice) — 0 ~ 1."""
    a, b = _letters(left), _letters(right)
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(x * y for x, y in zip(left, right, strict=True))
    size = math.sqrt(sum(x * x for x in left)) * math.sqrt(sum(y * y for y in right))
    return dot / size if size else 0.0


def model_name() -> str:
    return get_settings().embedding_model


def _embed(text: str, seconds: float) -> tuple[list[float] | None, str | None]:
    """뜻의 자리 — 못 바꾸면 (None, 까닭)."""
    try:
        return embedding.embed([text], seconds=seconds)[0], None
    except embedding.Unavailable as caught:
        return None, str(caught)


def _type_slugs(value: Any) -> Iterable[str]:
    """인자 안의 `type_slug` 값들 — 목록 · 묶음 안까지."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "type_slug" and isinstance(inner, str):
                yield inner
            else:
                yield from _type_slugs(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _type_slugs(inner)


def stale_of(calls: list[dict[str, Any]], known: set[str]) -> list[str]:
    """낡음 — 인자가 가리키는 타입이 지금 없다."""
    missing = sorted({slug for slug in _type_slugs(calls) if slug not in known})
    return [f"타입 {slug} 이(가) 없습니다" for slug in missing]


def known_types(db: Session) -> set[str]:
    return set(db.scalars(select(ObjectType.slug)))


By = Literal["뜻", "글자"]


@dataclass
class Found:
    row: CallExample
    score: float | None
    by: By | None


@dataclass
class Search:
    found: list[Found]
    how: Literal["뜻", "글자", "전부"]
    problem: str | None


def search(db: Session, question: str, limit: int) -> Search:
    """비슷한 예시 — 물음이 비면 전부(최근 저장 순)."""
    rows = list(db.scalars(select(CallExample).order_by(CallExample.saved_at.desc())))
    asked = question.strip()
    if not asked:
        return Search([Found(row, None, None) for row in rows], "전부", None)
    if embedding.enabled():
        wanted, problem = _embed(asked, QUERY_SECONDS)
    else:
        wanted, problem = None, OFF
    model = model_name()
    found: list[Found] = []
    for row in rows:
        if wanted is not None and row.vector and row.vector_model == model:
            score = _cosine(wanted, row.vector)
            if score >= MEANING_MIN:
                found.append(Found(row, round(score, 3), "뜻"))
            continue
        # 뜻의 자리가 없는 예시(저장할 때 못 바꿈 · 모델이 바뀜)와 뜻으로 못 찾는 지금은
        # 글자로.
        score = letters_score(asked, row.question)
        if score >= LETTERS_MIN:
            found.append(Found(row, round(score, 3), "글자"))
    # 뜻으로 맞춘 것을 먼저 — 두 점수는 같은 자가 아니다.
    found.sort(key=lambda one: (one.by != "뜻", -(one.score or 0.0)))
    return Search(found[:limit], "뜻" if wanted is not None else "글자", problem)


def save(db: Session, user: User, payload: CallExampleIn) -> CallExample:
    """저장 — 같은 질문이면 그 줄을 바꾼다. **부르는 쪽이 커밋한다.**"""
    calls = [one.model_dump() for one in payload.calls]
    size = len(json.dumps(calls, ensure_ascii=False).encode("utf-8"))
    if size > CALLS_BYTES:
        raise AppError(
            code("AIEXAMPLES", 1),
            f"호출이 너무 큽니다({size:,}바이트) — {CALLS_BYTES // 1024}KB 까지입니다. 예시는 "
            "꼴이니 긴 목록 · 본문은 줄여서 저장하세요.",
            status=422,
        )
    question = re.sub(r"\s+", " ", payload.question).strip()
    key = question_key(question)
    row = db.scalar(select(CallExample).where(CallExample.question_key == key))
    if row is None:
        count = db.scalar(select(func.count()).select_from(CallExample)) or 0
        if count >= LIMIT:
            raise AppError(
                code("AIEXAMPLES", 2),
                f"호출 예시는 {LIMIT}개까지입니다 — 관리 › 서버 › AI 활용의 「AI 호출 예시」 "
                "에서 안 쓰는 것을 삭제한 뒤 저장하세요.",
                status=409,
            )
        row = CallExample(id=uuid.uuid4(), question_key=key)
        db.add(row)
        action = "call_example.create"
    else:
        action = "call_example.update"
    row.question = question
    row.calls = calls
    row.note = payload.note.strip()
    row.saved_by_id = user.id
    row.saved_at = datetime.now(UTC)
    vector = _embed(question, SAVE_SECONDS)[0] if embedding.enabled() else None
    row.vector = vector
    row.vector_model = model_name() if vector is not None else None
    db.flush()
    audit.record(
        db,
        action=action,
        actor=user,
        target_table="ai_call_examples",
        target_id=row.id,
        target_label=question[:200],
        changes={"tools": [one["tool"] for one in calls]},
    )
    return row


def delete(db: Session, user: User, example_id: uuid.UUID) -> None:
    row = db.get(CallExample, example_id)
    if row is None:
        raise NotFound(
            code("AIEXAMPLES", 3), "그 호출 예시가 없습니다 — 이미 삭제됐을 수 있습니다."
        )
    audit.record(
        db,
        action="call_example.delete",
        actor=user,
        target_table="ai_call_examples",
        target_id=row.id,
        target_label=row.question[:200],
    )
    db.delete(row)


def refresh(db: Session) -> tuple[int, str | None]:
    """뜻의 자리가 없거나 옛 모델의 것인 예시를 지금 모델로 다시 바꾼다.

    **부르는 쪽이 커밋한다.**"""
    if not embedding.enabled():
        return 0, OFF
    model = model_name()
    rows = [
        row
        for row in db.scalars(select(CallExample))
        if not row.vector or row.vector_model != model
    ]
    if not rows:
        return 0, None
    try:
        vectors = embedding.embed([row.question for row in rows])
    except embedding.Unavailable as caught:
        return 0, str(caught)
    for row, vector in zip(rows, vectors, strict=True):
        row.vector = vector
        row.vector_model = model
    return len(rows), None


def saved_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(CallExample)) or 0)
