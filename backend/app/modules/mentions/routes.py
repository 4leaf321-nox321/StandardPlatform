"""문서 속 이름(ADR 0122) — `/api/mentions`.

읽기는 로그인한 사람 누구나(보이는 것만), 정하기 · 지금 찾기는 **로그인한 사람만** — 이 경로의
쓰기는 토큰 범위에 등록하지 않는다(`main.py`). AI 는 검토함의 「문서 속 이름」 으로
(`review_list` → `review_decide`, 사람이 미리 보기를 확인한 뒤). 설정은 시스템 관리자.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.mentions import scan, services
from app.modules.mentions.schemas import (
    DecideIn,
    DecideOut,
    DocumentNamesOut,
    ObjectMentionsOut,
    ScanOut,
    TargetsIn,
    TargetsOut,
)
from app.shared.auth import current_user, require_system_admin
from app.shared.request_context import get_actor_token

router = APIRouter(prefix="/mentions", tags=["mentions"])


@router.get("/objects/{object_id}", response_model=ObjectMentionsOut)
def object_mentions(
    object_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ObjectMentionsOut:
    """이 객체를 언급한 문서 — 본문의 링크(`via=link`)와 사람이 연결한 이름(`via=name`), 그리고
    이 객체의 이름이 적혔는데 아직 확인 전인 문서(`unconfirmed`). 문서를 볼 수 있는 것만."""
    return services.object_mentions(db, user, object_id)


@router.get("/documents/{object_id}/{key}", response_model=DocumentNamesOut)
def document_names(
    object_id: uuid.UUID,
    key: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DocumentNamesOut:
    """문서 하나의 「본문에서 찾은 이름」 — 가리킨 객체를 볼 수 있는 것만."""
    return services.document_names(db, user, object_id, key, session=get_actor_token() is None)


@router.post("/documents/{object_id}/{key}/scan", response_model=DocumentNamesOut)
def scan_document(
    object_id: uuid.UUID,
    key: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DocumentNamesOut:
    """이 문서를 지금 찾는다 — 그 문서를 수정할 수 있는 사람(`MENTIONS-0002`). 이름을 찾을
    타입이 없으면 `MENTIONS-0003`."""
    services.scan_now(db, user, object_id, key)
    db.commit()
    return services.document_names(db, user, object_id, key)


@router.post("/decide", response_model=DecideOut)
def decide(
    payload: DecideIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DecideOut:
    """연결(linked) · 아님(dismissed) · 되돌리기(open) — 줄마다 문서를 가진 객체나 가리킨
    객체를 수정할 수 있는 사람(`MENTIONS-0004`). 하나라도 안 되면 아무것도 저장하지 않는다."""
    changed = sum(
        services.decide_row(db, user, one.id, one.status, via="screen")
        for one in payload.decisions
    )
    db.commit()
    return DecideOut(changed=changed)


@router.get("/targets", response_model=TargetsOut)
def get_targets(
    _: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> TargetsOut:
    """서버 화면의 「문서 속 이름 찾기」 — 축 타입마다 켬 · 이름 · 수, 지난 차례."""
    return services.target_states(db)


@router.put("/targets", response_model=TargetsOut)
def put_targets(
    payload: TargetsIn,
    user: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> TargetsOut:
    """켬 · 이름을 정한다(보낸 타입만) — 바뀌었으면 「전부」 를 곧장 넣는다. 끈 타입의 확인
    전은 지우고 판단은 남긴다. 축이 아닌 타입은 `MENTIONS-0009`, 켜면서 이름을 안 고르면
    `MENTIONS-0010`."""
    if services.set_targets(db, user, payload.targets):
        scan.enqueue(db, full=True, reason="targets", user=user)
    db.commit()
    return services.target_states(db)


@router.post("/scan", response_model=ScanOut)
def scan_all(
    user: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> ScanOut:
    """지금 전부 찾는다 — 이미 기다리거나 돌면 그 차례를 돌려준다(`queued` 거짓)."""
    job, queued = scan.enqueue(db, full=True, reason="manual", user=user)
    db.commit()
    out = services.scan_job(job)
    assert out is not None
    return ScanOut(job=out, queued=queued)
