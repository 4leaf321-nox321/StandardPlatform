"""검토함 밖에서 내린 같은 결정도 결정 기록에(ADR 0115).

관계 제안은 검토함에서도, 객체 화면 · API · MCP 에서도 확정 · 거절된다. 검토함의 결정만
기록에 남으면 「AI 가 낸 제안을 사람이 얼마나 받아들였나」 가 길에 따라 갈려, 화면에서
처리하는 설치는 늘 0건이었다. 되돌리기는 그 화면의 몫이라 기록의 `undoable` 은 거짓이다.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.review.models import ReviewDecision


def record(
    db: Session,
    user: User,
    *,
    kind: str,
    item_id: str,
    question: str,
    choice: str,
    choice_label: str,
    recommended: str | None,
    confidence: float | None,
    origin: str,
    type_slug: str,
    workspace_id: uuid.UUID | None,
) -> None:
    """한 줄 — 검토함의 「한 줄 처리」(`mode=one`)와 같은 꼴. **부르는 쪽이 커밋한다.**"""
    db.add(
        ReviewDecision(
            batch_id=uuid.uuid4(),
            kind=kind,
            item_id=item_id[:300],
            question=question[:500],
            action="accept" if recommended is not None and choice == recommended else "choose",
            choice=choice[:200],
            choice_label=choice_label[:300],
            recommended=recommended,
            confidence=confidence,
            followed=None if recommended is None else choice == recommended,
            mode="one",
            status="done",
            message="검토함 밖에서 처리",
            rows=1,
            undo={},
            undoable=False,
            origin=origin[:20],
            type_slug=type_slug[:64],
            workspace_id=workspace_id,
            decided_by_id=user.id,
        )
    )
