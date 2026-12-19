"""저장한 분석 경로 — `/api/metrics/{slug}/saved-analyses`(ADR 0118 · 0119).

읽기는 로그인한 누구나(보이는 것만 — 내 것 · 내 부서와 함께 쓰는 것). 쓰기는 지표 아래 쓰기와
같다 — 토큰이면 정의 쓰기 범위(`ontology:write`)가 있어야 하고(경보 저장과 같다), 부서와 함께
쓰는 것은 사람이든 토큰이든 그 부서의 관리자만. **삭제(저장한 분석 · 남긴 결과)는 토큰이면
시스템 관리자만**이다(AUTH-0109 — `main.py` 의 `_TOKEN_ADMIN_ONLY`, 경보 삭제와 같다).

남긴 결과(`/{id}/results`)는 저장한 분석을 볼 수 있는 사람 누구나 남기고, 남긴 사람만큼 보는
사람 — 남긴 사람이 보던 부서를 다 보고, 열람 제한이 남긴 사람보다 더 걸리지 않는 사람 — 만
연다(`kept.opens`). 삭제는 남긴 사람과 그 저장한 분석을 수정할 수 있는 사람이 하고, 열 수 없는
것도 삭제한다. 부서 홈(`/{id}/home`)은 부서와 함께 쓰는 것만, 그 부서의 관리자가 올리고
내린다.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.metrics import kept, saved, services
from app.modules.metrics.models import KEPT_RESULTS_PER_ANALYSIS
from app.modules.metrics.schemas import (
    KeptResultIn,
    KeptResultOut,
    KeptResultsOut,
    SavedAnalysisIn,
    SavedAnalysisOut,
    SavedAnalysisPatch,
    SavedHomeIn,
)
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


# --- 남긴 결과(ADR 0119) -------------------------------------------------------------


@router.get("/{saved_id}/results", response_model=KeptResultsOut)
def list_kept(
    slug: str,
    saved_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> KeptResultsOut:
    """남긴 결과 — 새것부터, 결과 본문 없이. 남긴 사람이 보던 부서를 내가 다 못 보거나 열람
    제한이 남긴 사람보다 더 걸려 못 여는 것은 빼고 그 수만 `hidden` 으로 — 그중 내가 삭제할
    수 있는 것(내가 남겼거나 그 저장한 분석을 수정할 수 있다)은 본문 없이
    `hidden_deletable` 로."""
    metric = services.get(db, slug, user)
    row = saved.get(db, user, metric, saved_id)
    shown, closed = kept.split(db, user, row)
    return KeptResultsOut(
        items=kept.outs(db, user, row, shown, with_result=False),
        hidden=len(closed),
        hidden_deletable=kept.hidden_outs(db, user, row, closed),
        limit=KEPT_RESULTS_PER_ANALYSIS,
    )


@router.post("/{saved_id}/results", response_model=KeptResultOut, status_code=201)
def keep_result(
    slug: str,
    saved_id: uuid.UUID,
    payload: KeptResultIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> KeptResultOut:
    """지금 세어 남긴다 — **서버가 센다**(화면이 본 것을 받아 적지 않는다). 내 눈(보이는 부서)
    으로 센 답이 그대로 남고, 나만큼 보는 사람만 연다."""
    metric = services.get(db, slug, user)
    row = saved.get(db, user, metric, saved_id)
    found = kept.keep(db, user, metric, row, payload.note)
    db.commit()
    db.refresh(found)
    return kept.outs(db, user, row, [found], with_result=True)[0]


@router.get("/{saved_id}/results/{result_id}", response_model=KeptResultOut)
def get_kept(
    slug: str,
    saved_id: uuid.UUID,
    result_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> KeptResultOut:
    """남긴 결과 하나 — 분석 경로의 응답 그대로(`result`)."""
    metric = services.get(db, slug, user)
    row = saved.get(db, user, metric, saved_id)
    return kept.outs(db, user, row, [kept.get(db, user, row, result_id)], with_result=True)[0]


@router.delete("/{saved_id}/results/{result_id}", status_code=204)
def delete_kept(
    slug: str,
    saved_id: uuid.UUID,
    result_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """남긴 사람이나 그 저장한 분석을 수정할 수 있는 사람만 — 내가 열 수 없는 결과도 삭제한다
    (삭제는 본문을 보이지 않는다, `kept` 머리말)."""
    metric = services.get(db, slug, user)
    row = saved.get(db, user, metric, saved_id)
    kept.delete(db, user, metric, row, kept.find(db, row, result_id))
    db.commit()


# --- 부서 홈(ADR 0119) ---------------------------------------------------------------


@router.put("/{saved_id}/home", response_model=SavedAnalysisOut)
def pin_saved_home(
    slug: str,
    saved_id: uuid.UUID,
    payload: SavedHomeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SavedAnalysisOut:
    """함께 쓰는 부서의 홈에 올린다(이미 있으면 자리만) — 그 부서의 관리자만. 홈에서는 보는
    사람의 범위로 지금 값을 센다."""
    metric = services.get(db, slug, user)
    row = saved.pin_home(
        db, user, metric, saved.get(db, user, metric, saved_id), payload.position
    )
    db.commit()
    db.refresh(row)
    return saved.outs(db, user, metric, [row])[0]


@router.delete("/{saved_id}/home", status_code=204)
def unpin_saved_home(
    slug: str,
    saved_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    metric = services.get(db, slug, user)
    saved.unpin_home(db, user, metric, saved.get(db, user, metric, saved_id))
    db.commit()
