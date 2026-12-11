"""남긴 결과 — 저장한 분석을 그때 센 답 그대로(ADR 0119).

## 왜 따로 남기나

저장한 분석은 인자만 두고 열 때마다 지금 셀에서 다시 센다(ADR 0118). 그런데 「11월 대책
회의에서 본 효과는 얼마였나」 는 다시 세면 답할 수 없다 — 그 뒤로 기록이 늘고 정의가 바뀌었다.
그래서 사람이 「결과 남기기」 를 누른 때만 그 답을 통째로 적어 둔다(언제 · 누가 · 어떤 인자로 ·
메모).
저절로 남기지 않는다 — 밤마다 쌓으면 아무도 안 읽는 기록이 늘 뿐이다.

## 서버가 센다

화면이 본 결과를 받아 적지 않는다 — 받은 것을 적으면 고친 수를 「그때의 결과」 로 남길 수 있다.
분석 경로를 **그 자리에서 함수로 부른다**(`run`) — 인자 해석 · 스냅샷 · 화면 주소까지 화면이
받는 응답과 똑같은 것이 남는다. 분석 경로는 먼저 `query.snapshot` 으로 트랜잭션을 새로 연다 —
그래서 쓰기는 다 센 **뒤에** 한다.

## 누가 여나

남긴 수는 남긴 사람에게 보이던 부서의 셀로 센 것이다. 그보다 좁게 보는 사람이 열면 못 볼 부서의
수가 샌다. 그래서 남길 때 보이던 범위(`scope`)를 적고, 그 범위를 다 보는 사람에게만 연다
(`opens`). 목록은 못 여는 것의 수만 알린다.
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlencode

from fastapi.dependencies.utils import request_params_to_args
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.modules.accounts.models import User
from app.modules.metrics import saved
from app.modules.metrics.models import (
    KEPT_RESULT_MAX_BYTES,
    KEPT_RESULTS_PER_ANALYSIS,
    MetricAnalysisResult,
    MetricDef,
    MetricSavedAnalysis,
)
from app.modules.metrics.schemas import KeptResultOut
from app.shared import audit
from app.shared.errors import Conflict, Forbidden, NotFound, code
from app.shared.permissions import my_workspace_ids, sees_every_department


def run(
    db: Session, user: User, metric: MetricDef, row: MetricSavedAnalysis
) -> dict[str, Any]:
    """저장한 분석을 **그 사람의 눈으로** 지금 센다 — 분석 경로의 응답 그대로(JSON).

    ⚠️ 분석 경로가 트랜잭션을 새로 연다(`query.snapshot`) — 부르기 전의 쓰기는 사라진다."""
    values = {key: str(value) for key, value in (row.params or {}).items()}
    name = saved.route_of(row.recipe, values)
    route = saved.route_by_name(name)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "server": ("internal", 80),
            "root_path": "",
            "path": f"/api/metrics/{metric.slug}/analysis/{name}",
            "raw_path": f"/api/metrics/{metric.slug}/analysis/{name}".encode(),
            "query_string": urlencode(values).encode(),
            "headers": [],
        }
    )
    fields, errors = request_params_to_args(route.dependant.query_params, request.query_params)
    if errors:
        said = "; ".join(
            f"{one.get('loc', ('', '?'))[-1]}: {one.get('msg', '')}" for one in errors
        )
        raise saved.refuse(109, f"저장한 분석의 인자가 맞지 않아 셀 수 없습니다 — {said}")
    out = route.endpoint(slug=metric.slug, request=request, user=user, db=db, **fields)
    encoded: dict[str, Any] = jsonable_encoder(out)
    return encoded


def _scope(db: Session, user: User) -> list[str] | None:
    if sees_every_department(user):
        return None
    return sorted(str(one) for one in my_workspace_ids(db, user))


def opens(db: Session, user: User, kept: MetricAnalysisResult) -> bool:
    """남길 때 보이던 부서를 이 사람이 다 보나 — 못 보면 못 볼 부서의 수가 샌다."""
    if sees_every_department(user):
        return True
    if kept.scope is None:
        return False
    mine = {str(one) for one in my_workspace_ids(db, user)}
    return set(kept.scope) <= mine


def keep(
    db: Session, user: User, metric: MetricDef, row: MetricSavedAnalysis, note: str
) -> MetricAnalysisResult:
    """지금 세어 남긴다 — 저장한 분석을 볼 수 있는 사람 누구나. 부르는 쪽이 커밋한다."""
    count = (
        db.scalar(
            select(func.count())
            .select_from(MetricAnalysisResult)
            .where(MetricAnalysisResult.saved_id == row.id)
        )
        or 0
    )
    if count >= KEPT_RESULTS_PER_ANALYSIS:
        raise Conflict(
            code("METRICS", 105),
            f"이 저장한 분석에 남긴 결과가 {count}개로 상한"
            f"({KEPT_RESULTS_PER_ANALYSIS})입니다 — 안 쓰는 것을 삭제한 뒤 남기세요.",
        )
    found = saved.problem(saved.built_or_reason(db, metric), row)
    if found:
        raise saved.refuse(109, f"지금 정의로 이 분석을 셀 수 없어 남기지 못합니다 — {found}")
    saved_id, recipe, values = row.id, row.recipe, dict(row.params or {})
    result = run(db, user, metric, row)
    size = len(json.dumps(result, ensure_ascii=False))
    if size > KEPT_RESULT_MAX_BYTES:
        raise saved.refuse(
            106,
            f"결과가 너무 커서 남기지 못합니다({size:,}자, 상한 "
            f"{KEPT_RESULT_MAX_BYTES:,}자) — 줄 수(top)를 줄이거나 거르기를 더해 좁히세요.",
        )
    kept = MetricAnalysisResult(
        saved_id=saved_id,
        created_by_id=user.id,
        note=note.strip(),
        recipe=recipe,
        params=values,
        result=result,
        scope=_scope(db, user),
    )
    db.add(kept)
    db.flush()
    audit.record(
        db,
        action="metric.saved_analysis.keep",
        actor=user,
        target_table="metric_analysis_results",
        target_id=kept.id,
        target_label=f"{metric.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"saved_id": str(saved_id), "note": kept.note, "bytes": size},
    )
    return kept


def listing(
    db: Session, user: User, row: MetricSavedAnalysis
) -> tuple[list[MetricAnalysisResult], int]:
    """이 사람이 여는 남긴 결과(새것부터)와 못 여는 수."""
    found = list(
        db.scalars(
            select(MetricAnalysisResult)
            .where(MetricAnalysisResult.saved_id == row.id)
            .order_by(MetricAnalysisResult.created_at.desc(), MetricAnalysisResult.id)
        )
    )
    shown = [one for one in found if opens(db, user, one)]
    return shown, len(found) - len(shown)


def get(
    db: Session, user: User, row: MetricSavedAnalysis, result_id: uuid.UUID
) -> MetricAnalysisResult:
    kept = db.scalar(
        select(MetricAnalysisResult).where(
            MetricAnalysisResult.id == result_id, MetricAnalysisResult.saved_id == row.id
        )
    )
    if kept is None:
        raise NotFound(code("METRICS", 104), "그 남긴 결과가 없습니다.")
    if not opens(db, user, kept):
        raise Forbidden(
            code("METRICS", 107),
            "이 결과는 남긴 사람이 보던 부서를 다 보는 사람만 엽니다 — 못 보는 부서의 수가 "
            "들어 있을 수 있습니다. 저장한 분석을 열면 내 범위로 지금 값을 다시 셉니다.",
        )
    return kept


def can_delete(
    db: Session, user: User, row: MetricSavedAnalysis, kept: MetricAnalysisResult
) -> bool:
    """남긴 사람, 또는 그 저장한 분석을 고칠 수 있는 사람."""
    return kept.created_by_id == user.id or saved.can_edit(db, user, row)


def delete(
    db: Session,
    user: User,
    metric: MetricDef,
    row: MetricSavedAnalysis,
    kept: MetricAnalysisResult,
) -> None:
    if not can_delete(db, user, row, kept):
        raise Forbidden(
            code("METRICS", 108),
            "남긴 결과는 남긴 사람이나 그 저장한 분석을 고칠 수 있는 사람만 삭제합니다.",
        )
    audit.record(
        db,
        action="metric.saved_analysis.unkeep",
        actor=user,
        target_table="metric_analysis_results",
        target_id=kept.id,
        target_label=f"{metric.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"saved_id": str(row.id), "note": kept.note},
    )
    db.delete(kept)


def outs(
    db: Session,
    user: User,
    row: MetricSavedAnalysis,
    rows: list[MetricAnalysisResult],
    *,
    with_result: bool,
) -> list[KeptResultOut]:
    makers = {
        one.id: one.display_name
        for one in db.scalars(
            select(User).where(
                User.id.in_({one.created_by_id for one in rows if one.created_by_id})
            )
        )
    }
    editable = saved.can_edit(db, user, row)
    return [
        KeptResultOut(
            id=one.id,
            saved_id=row.id,
            note=one.note,
            recipe=one.recipe,
            recipe_label=saved.label_of(one.recipe),
            params={key: str(value) for key, value in (one.params or {}).items()},
            created_by_label=makers.get(one.created_by_id, "") if one.created_by_id else "",
            mine=one.created_by_id == user.id,
            can_delete=one.created_by_id == user.id or editable,
            created_at=one.created_at,
            result=one.result if with_result else None,
        )
        for one in rows
    ]
