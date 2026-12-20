"""자동 파이프라인 라우터(ADR 0124) — 엔진이 부르는 여섯(MCP `auto_*` 가 그대로 옮긴다)과
시스템 관리자의 서버 화면(`/setup` · `/settings` · `/result-type`).

범위(`app/main.py`): 읽기는 `autopipe:read`(좁은 읽기)로도, 결과 기록(`POST /runs`)은
`autopipe:submit`. 서비스 계정의 토큰은 그 둘만 받는다(`auth/delegation.py` ·
`shared/auth.py`). 서버 화면의 창구는 **시스템 관리자만** 부른다(`require_system_admin`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.modules.accounts.models import User
from app.modules.autopipe import policy, services
from app.modules.autopipe.schemas import (
    AutoCatalogOut,
    AutoChangesOut,
    AutoCheckIn,
    AutoCheckOut,
    AutopipeResultTypeIn,
    AutopipeSettingIn,
    AutopipeSetupOut,
    AutoResultOut,
    AutoStatusOut,
    AutoSubmitIn,
    AutoSubmitOut,
)
from app.shared.auth import current_user, require_system_admin

router = APIRouter(prefix="/autopipe", tags=["autopipe"])


# --- 엔진이 부르는 것(계약 v1.3 §2) ------------------------------------------------


@router.get("/changes", response_model=AutoChangesOut)
def auto_changes(
    since: str | None = Query(
        default=None,
        max_length=2000,
        description="지난 답의 `next_since` 그대로 — 비우면 지금 있는 과제 전부",
    ),
    limit: int = Query(
        default=policy.DEFAULT_CHANGES_LIMIT, ge=1, le=policy.MAX_CHANGES_LIMIT
    ),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> AutoChangesOut:
    """`auto_changes` — 과제가 바뀐 것. 쪽이 남으면 `complete: false` 와 다음 쪽의
    `next_since`."""
    return services.changes(db, user, since=since, limit=limit)


@router.get("/catalog", response_model=AutoCatalogOut)
def auto_profiles(
    _user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoCatalogOut:
    """`auto_profiles` — profile `record-result` 와 서비스 계정을 받을 수 있나."""
    return services.catalog(db)


@router.post("/check", response_model=AutoCheckOut)
def auto_check(
    body: AutoCheckIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoCheckOut:
    """`auto_check` — **읽기다**(POST 는 봉투를 싣느라). 아무것도 쓰지 않는다."""
    return services.check(db, user, body)


@router.post("/runs", response_model=AutoSubmitOut)
def auto_submit(
    body: AutoSubmitIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoSubmitOut:
    """`auto_submit` — 결과 객체와 과제로 가는 관계를 한 번에 만들고 `done`. 같은
    `idem_key` 로 다시 와도 200(`created` 가 가른다). 서비스 계정만 부른다."""
    return services.submit(db, user, body)


@router.get(
    "/runs/{run_ref}/status", response_model=AutoStatusOut, response_model_exclude_none=True
)
def auto_status(
    run_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoStatusOut:
    return services.status(db, user, run_ref)


@router.get("/runs/{run_ref}/result", response_model=AutoResultOut)
def auto_result(
    run_ref: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> AutoResultOut:
    """`auto_result` — 기록 단계의 결과 봉투(판정은 `unknown`)."""
    return services.result(db, user, run_ref)


# --- 서버 화면(시스템 관리자) — 엔진은 부르지 않는다 -------------------------------


@router.get("/setup", response_model=AutopipeSetupOut)
def autopipe_setup(
    admin: User = Depends(require_system_admin), db: Session = Depends(get_db)
) -> AutopipeSetupOut:
    """설정 · 서비스 계정 · 고칠 것 · 고를 타입 · 미리 보기."""
    return services.setup(db, admin)


@router.put("/settings", response_model=AutopipeSetupOut)
def save_settings(
    body: AutopipeSettingIn,
    admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> AutopipeSetupOut:
    """설정 저장 — 준 칸 모두를 그대로 적는다(빈 값은 「정하지 않음」)."""
    return services.save_setting(db, admin, body)


@router.post("/result-type", response_model=AutopipeSetupOut, status_code=201)
def make_result_type(
    body: AutopipeResultTypeIn,
    admin: User = Depends(require_system_admin),
    db: Session = Depends(get_db),
) -> AutopipeSetupOut:
    """「표준 모양으로 만들기」 — 결과 타입 · 관계 · 상태 흐름을 한 번에(같은 slug 가 있으면
    409)."""
    return services.make_result_type(db, admin, body)
