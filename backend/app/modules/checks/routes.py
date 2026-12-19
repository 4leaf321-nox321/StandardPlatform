"""정의 · 지표의 검증(ADR 0118) — 읽기는 로그인한 누구나, 검증 · 해제는 사람만(화면).

검증 · 해제 경로는 토큰의 범위 표에 없다 — 토큰(AI · 스크립트)의 쓰기는 「모르는 경로」 로
막힌다(AUTH-0105). 검증은 「누가 확인했나」 가 값이라, 기계가 사람 이름으로 찍으면 표시가
뜻을 잃는다.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.checks import services
from app.modules.checks.schemas import (
    DefinitionCheckChangedOut,
    DefinitionCheckIn,
    DefinitionCheckViewOut,
)
from app.shared.auth import current_user

router = APIRouter(prefix="/definition-checks", tags=["definition-checks"])


def _view(db: Session, user: User, kind: services.Kind, slug: str) -> DefinitionCheckViewOut:
    row = services.target(db, user, kind, slug)
    listed = services.states(db, kind, [row]).get(row.id)
    state = listed or services.State("unchecked")
    return DefinitionCheckViewOut(
        kind=kind,
        slug=row.slug,
        label=row.label,
        can_check=services.can_check(db, user),
        listed=listed is not None,
        state=state.state,
        checked_by=state.checked_by,
        checked_at=state.checked_at,
        note=state.note,
        fingerprint=services.fingerprint_of(db, kind, row),
    )


@router.get("/changed", response_model=list[DefinitionCheckChangedOut])
def list_changed(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[DefinitionCheckChangedOut]:
    """**검증 뒤 바뀐 것** — 확인한 뒤 이름 · 설명 · 칸 · 정의가 바뀐 타입 · 지표. 그 사람에게
    보이는 것만(가려진 것은 없는 것과 같다 — 홈 「남은 일」 과 같은 거르기)."""
    return [
        DefinitionCheckChangedOut(kind=one.kind, slug=one.slug, label=one.label, link=one.link)
        for one in services.changed_for(db, user)
    ]


@router.get("/{kind}/{slug}", response_model=DefinitionCheckViewOut)
def get_check(
    kind: str, slug: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> DefinitionCheckViewOut:
    """한 대상의 검증 상태 — `kind` 는 `type` · `metric`."""
    return _view(db, user, services.kind_of(kind), slug)


@router.put("/{kind}/{slug}", response_model=DefinitionCheckViewOut)
def put_check(
    kind: str,
    slug: str,
    payload: DefinitionCheckIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> DefinitionCheckViewOut:
    """**뜻을 확인했다** — 지금의 지문 · 근거 · 확인한 사람을 남긴다. 다시 부르면 덮는다(「검증
    뒤 바뀜」 을 다시 확인할 때). 시스템 관리자 · 부서 관리자만, 화면에서만(토큰은 막힌다).

    상태 조회의 `fingerprint` 를 `expected_fingerprint` 로 보내면, 그것을 읽은 뒤 뜻이
    바뀌었을 때 409(CHECKS-0004)로 거절한다 — 다시 읽어 바뀐 뜻을 본 뒤 검증한다."""
    which = services.kind_of(kind)
    row = services.target(db, user, which, slug)
    services.check(
        db, user, which, row, note=payload.note, expected=payload.expected_fingerprint
    )
    return _view(db, user, which, slug)


@router.delete("/{kind}/{slug}", status_code=204)
def delete_check(
    kind: str, slug: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    """검증을 푼다 — 뜻이 틀렸음을 알았거나 확인한 사람이 책임을 거둘 때."""
    which = services.kind_of(kind)
    services.uncheck(db, user, which, services.target(db, user, which, slug))
    return Response(status_code=204)
