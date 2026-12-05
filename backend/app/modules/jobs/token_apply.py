"""토큰으로 적용해도 되는 계획 — **시스템 관리자가 아닌 사람의 토큰**이 넣는 것
(ADR 0030 · 0099 · 0100).

계획의 적용(`POST /api/jobs/{id}/apply`)은 토큰이면 시스템 관리자만 한다(`shared/auth.py` 의
`_enforce_token_admin_only`, 등록은 `main.py`). 한 가지만 연다 — **정제 키트가 사람이 대화에서
계획을 보고 「좋다」 한 뒤에** 넣는 셋이다. 키트의 토큰은 대개 부서 관리자 · 담당자의 것이라,
막으면 화면 「작업」 에서 같은 계획을 찾아 누르던 옛 길로 돌아간다(ADR 0100 이 걷어 낸 것).

다른 계획(일괄 입력 · 사진 · 관계 · 검토함 …)은 MCP 의 `job_apply` 처럼 토큰이면 관리자만 —
사람은 화면 「작업」 에서 적용한다.

`jobs` 의 다른 파일과 따로 둔 까닭: 인증(`current_user`)이 경로 함수보다 먼저 이것을 부른다 —
작업을 하나 읽는 것 말고는 아무것도 안 한다.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job

#: 키트가 적용하는 종류 — 묶음 가져오기(`run_apply`) · 묶음 되돌리기(`run_undo_apply`) · 문서
#: 올리기(`document_apply`). 여기에 더하는 것은 「사람이 대화에서 그 계획을 보고 확인하는 길이
#: 키트에 있는가」 를 따진 뒤다.
KIT_APPLY_KINDS = frozenset({"bundle_import", "bundle_undo", "documents_push"})


def kit_may_apply(db: Session, captured: tuple[str, ...]) -> bool:
    """이 계획(`captured[0]` — 작업 번호)을 관리자가 아닌 토큰이 적용해도 되나.

    번호가 아니거나 없는 작업이면 연다 — 경로가 422 · 404 로 답한다(여기서 「관리자만」 이라고
    하면 없는 작업을 위험한 일로 잘못 말한다)."""
    try:
        job_id = uuid.UUID(captured[0])
    except (IndexError, ValueError):
        return True
    kind = db.scalar(select(Job.kind).where(Job.id == job_id))
    return kind is None or kind in KIT_APPLY_KINDS
