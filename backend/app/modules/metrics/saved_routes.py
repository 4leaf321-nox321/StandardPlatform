"""저장한 분석 경로 — `/api/metrics/{slug}/saved-analyses`(ADR 0118).

읽기는 로그인한 누구나(보이는 것만 — 내 것 · 내 부서와 함께 쓰는 것). 쓰기는 지표 아래 쓰기와
같다 — 토큰이면 정의 쓰기 범위(`ontology:write`)가 있어야 하고(경보 저장과 같다), 부서와 함께
쓰는 것은 사람이든 토큰이든 그 부서의 관리자만.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.metrics import saved, services
from app.modules.metrics.schemas import SavedAnalysisIn, SavedAnalysisOut, SavedAnalysisPatch
from app.shared.auth import current_user

router = APIRouter(prefix="/{slug}/saved-analyses")


@router.get("", response_model=list[SavedAnalysisOut])
def list_saved(
    slug: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[SavedAnalysisOut]:
    """이 지표의 저장한 분석 — 부서 것이 먼저, 그 안에서는 이름순. `problem` 은 지금 정의로
    다시 판정한 것이다."""
    metric = services.get(db, slug, user)
    return saved.outs(db, user, metric, saved.rows_of(db, user, [metric.id])[metric.id])


@router.post("", response_model=SavedAnalysisOut, status_code=201)
def create_saved(
    slug: str,
    payload: SavedAnalysisIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedAnalysisOut:
    """저장한다 — 인자를 분석 경로가 받는 그대로 검사하고(이름 · 종류 · 범위), 기준 이름이 이
    지표에 있는지 본다. 결과는 저장하지 않는다."""
    metric = services.get(db, slug, user)
    row = saved.create(db, user, metric, payload)
    db.commit()
    db.refresh(row)
    return saved.outs(db, user, metric, [row])[0]


@router.get("/{saved_id}", response_model=SavedAnalysisOut)
def get_saved(
    slug: str,
    saved_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedAnalysisOut:
    metric = services.get(db, slug, user)
    return saved.outs(db, user, metric, [saved.get(db, user, metric, saved_id)])[0]


@router.patch("/{saved_id}", response_model=SavedAnalysisOut)
def update_saved(
    slug: str,
    saved_id: uuid.UUID,
    payload: SavedAnalysisPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedAnalysisOut:
    """이름 · 설명만 — 인자를 바꾸려면 분석 탭에서 다시 저장한다."""
    metric = services.get(db, slug, user)
    row = saved.update(db, user, metric, saved.get(db, user, metric, saved_id), payload)
    db.commit()
    db.refresh(row)
    return saved.outs(db, user, metric, [row])[0]


@router.delete("/{saved_id}", status_code=204)
def delete_saved(
    slug: str,
    saved_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    metric = services.get(db, slug, user)
    saved.delete(db, user, metric, saved.get(db, user, metric, saved_id))
    db.commit()
