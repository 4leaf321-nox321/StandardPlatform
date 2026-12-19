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

이름 · 조합도 남긴 사람의 눈으로 풀었다 — 커버리지는 그 사람이 볼 수 있는 객체로 기대 조합을
펴서 빈 칸에 이름을 싣고, 기준 값의 이름도 그 사람의 눈으로 푼다. 그래서 남긴 사람에게 걸리던
열람 제한(ADR 0112)도 적고(`view_limits`), **남긴 사람이 보던 것을 다 보는 사람**에게만 연다
(`_sees_as_much`) — 나에게 걸리는 규칙마다 남긴 사람에게도 걸렸고(값 규칙은 그 타입의 타입
규칙이 걸렸어도 된다), 내가 못 보는 칸은 남긴 사람도 못 봤고, 객체를 가리는 규칙이 걸리면 남긴
사람의 소속 부서가 모두 내 소속이다(소유 부서는 가린 타입의 제 객체를 본다 — 남긴 사람만 보던
객체가 없게). 부서 범위만 보던 때는 기본 설치(`VIEW_SCOPE=all`)에서 문이 누구에게나 열려,
시스템 관리자가 남긴 커버리지의 빈 칸에서 해석법 타입(신뢰성팀만)의 객체 이름을 신뢰성팀 밖
사람이 봤다(2026-12-19 점검).

규칙의 열쇠(`ViewLimits.key()`)가 같은지로 견주지 않는다 — 열쇠에 소속 부서가 통째로
들어, 두 부서에 속한 사람이 같은 규칙의 한 부서 동료가 남긴 것을 못 열고, 규칙 하나를
해제해도 그 전에 남긴 것이 다 닫힌다. 규칙이 **새로** 걸린 뒤에는 그 전에 남긴 것을 못
연다 — 그때는 가려지지 않던 것이 들었을 수 있다. 저장한 분석을 열면 내 범위로 다시 센다.

## 못 여는 것을 지우기

삭제는 본문을 보이지 않으므로 여는 문을 지나지 않는다 — 남긴 사람과 그 저장한 분석을 수정할
수 있는 사람(그 저장한 분석을 통째로 삭제할 수 있는 사람이다)은 못 여는 결과도 삭제한다.
목록은 그런 것을 본문 · 인자 없이(메모는 내가 남긴 것만) 따로 싣는다(`hidden_outs`). 열어야만
지울 수 있던 때는 덜 제한된 사람(시스템 관리자 등)이 남긴 결과로 상한(100개)이 차면 「안 쓰는
것을 삭제한 뒤 남기세요」 라고 하면서 지울 길이 없었고, 새 규칙이 걸린 뒤에는 남긴 사람도 제
결과를 못 지웠다(2026-12-19 검토).
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlencode

from fastapi.dependencies.utils import request_params_to_args
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer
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
from app.modules.metrics.schemas import KeptHiddenOut, KeptResultOut
from app.shared import audit, viewlimits
from app.shared.errors import Conflict, Forbidden, NotFound, code
from app.shared.permissions import my_workspace_ids, sees_every_department, sees_everything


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


def _mine(db: Session, user: User) -> set[str]:
    return {str(one) for one in my_workspace_ids(db, user)}


def _scope(db: Session, user: User) -> list[str] | None:
    if sees_every_department(user):
        return None
    return sorted(_mine(db, user))


def _limits_of(limits: viewlimits.ViewLimits) -> dict[str, Any]:
    """남긴 사람에게 걸리던 열람 제한 — 견줄 수 있게 글자로(`_sees_as_much`). 소속 부서는
    객체를 가리는 규칙이 걸렸을 때만 뜻이 있다(소유 부서 예외)."""
    return {
        "types": sorted(str(one) for one in limits.hidden_types),
        "rows": sorted([str(one.type_id), one.key, sorted(one.values)] for one in limits.rows),
        "masked": {str(type_id): sorted(keys) for type_id, keys in limits.masked.items()},
        "mine": sorted(str(one) for one in limits.mine) if limits.hides_objects else [],
    }


def _sees_as_much(limits: viewlimits.ViewLimits, kept: Any) -> bool:
    """이 사람(`limits`)에게 가려진 것이 남긴 사람(`kept` — `_limits_of`)에게도 모두
    가려졌었나 — 그러면 남긴 사람이 본 것을 이 사람도 다 본다. 걸리는 규칙이 없으면 늘 그렇고,
    누구의 눈인지 모르면(NULL — 칸이 생기기 전에 남긴 것) 아니다."""
    if limits.none:
        return True
    if not isinstance(kept, dict):
        return False
    types = {str(one) for one in kept.get("types") or []}
    rows = {(str(t), str(k), frozenset(map(str, v))) for t, k, v in kept.get("rows") or []}
    masked = {str(t): set(map(str, keys)) for t, keys in (kept.get("masked") or {}).items()}
    if any(str(one) not in types for one in limits.hidden_types):
        return False
    for rule in limits.rows:
        type_id = str(rule.type_id)
        if type_id not in types and (type_id, rule.key, frozenset(rule.values)) not in rows:
            return False
    for masked_type, keys in limits.masked.items():
        if not set(keys) <= masked.get(str(masked_type), set()):
            return False
    mine = {str(one) for one in limits.mine}
    return not limits.hides_objects or {str(one) for one in kept.get("mine") or []} <= mine


def opens(
    db: Session, user: User, kept: MetricAnalysisResult, *, mine: set[str] | None = None
) -> bool:
    """이 사람이 남긴 사람만큼 보나 — 남길 때 보이던 부서를 다 보고(못 보면 못 볼 부서의 수가
    샌다), 남긴 사람에게 가려졌던 것만 이 사람에게 가려진다(아니면 못 볼 객체의 이름 · 조합이
    샌다, `_sees_as_much`). 모든 객체 · 칸을 보는 사람(`sees_everything`)에게는 늘 열린다.

    `mine` 은 그 사람의 부서(id 글자) — 목록이 한 번 읽어 넘긴다(안 주면 여기서 읽는다)."""
    if sees_everything(user):
        return True
    if not _sees_as_much(viewlimits.limits_of(user), kept.view_limits):
        return False
    if sees_every_department(user):
        return True
    if kept.scope is None:
        return False
    if mine is None:
        mine = _mine(db, user)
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
        _, closed = split(db, user, row)
        raise Conflict(
            code("METRICS", 105),
            f"이 저장한 분석에 남긴 결과가 {count}개로 상한"
            f"({KEPT_RESULTS_PER_ANALYSIS})입니다 — 안 쓰는 것을 삭제한 뒤 남기세요."
            + (
                f" 그중 {len(closed)}개는 남긴 사람만큼 보지 못해 내가 열 수 없는 결과"
                "입니다 — 열 수 없어도 남긴 사람과 이 저장한 분석을 수정할 수 있는 사람은 "
                "「남긴 결과 보기」 에서 삭제할 수 있습니다."
                if closed
                else ""
            ),
        )
    found = saved.problem(saved.built_or_reason(db, metric), row)
    if found:
        raise saved.refuse(109, f"지금 정의로 이 분석을 셀 수 없어 남기지 못합니다 — {found}")
    saved_id, recipe, values = row.id, row.recipe, dict(row.params or {})
    # 분석이 이름 · 조합을 푼 눈(열람 제한) — 사용자 객체에 붙여 둔 것이라 분석 경로도 같은
    # 것을 쓴다.
    view_limits = _limits_of(viewlimits.limits_of(user))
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
        view_limits=view_limits,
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


def split(
    db: Session, user: User, row: MetricSavedAnalysis
) -> tuple[list[MetricAnalysisResult], list[MetricAnalysisResult]]:
    """이 사람이 여는 남긴 결과와 못 여는 것(새것부터) — **결과 본문은 읽지 않는다**(목록은
    본문 없이 나간다). 본문까지 읽던 때는 결과 하나 100만 자 · 100개 상한이라 「남긴 결과
    보기」 를 열 때마다 최대 1억 자를 읽고 풀었다 버렸다(2026-12-19 점검). 그 사람의 부서도
    줄마다가 아니라 한 번만 읽는다."""
    found = list(
        db.scalars(
            select(MetricAnalysisResult)
            .where(MetricAnalysisResult.saved_id == row.id)
            .order_by(MetricAnalysisResult.created_at.desc(), MetricAnalysisResult.id)
            .options(defer(MetricAnalysisResult.result))
        )
    )
    mine = _mine(db, user) if found and not sees_every_department(user) else None
    shown: list[MetricAnalysisResult] = []
    closed: list[MetricAnalysisResult] = []
    for one in found:
        (shown if opens(db, user, one, mine=mine) else closed).append(one)
    return shown, closed


def listing(
    db: Session, user: User, row: MetricSavedAnalysis
) -> tuple[list[MetricAnalysisResult], int]:
    """이 사람이 여는 남긴 결과(새것부터)와 못 여는 수(`split`)."""
    shown, closed = split(db, user, row)
    return shown, len(closed)


def find(db: Session, row: MetricSavedAnalysis, result_id: uuid.UUID) -> MetricAnalysisResult:
    """그 저장한 분석의 남긴 결과 하나 — 여는 문은 안 지난다(삭제는 본문을 보이지 않는다)."""
    kept = db.scalar(
        select(MetricAnalysisResult).where(
            MetricAnalysisResult.id == result_id, MetricAnalysisResult.saved_id == row.id
        )
    )
    if kept is None:
        raise NotFound(code("METRICS", 104), "그 남긴 결과가 없습니다.")
    return kept


def get(
    db: Session, user: User, row: MetricSavedAnalysis, result_id: uuid.UUID
) -> MetricAnalysisResult:
    kept = find(db, row, result_id)
    if not opens(db, user, kept):
        raise Forbidden(
            code("METRICS", 107),
            "이 결과는 남긴 사람만큼 보는 사람만 엽니다 — 남긴 사람이 보던 부서를 다 보지 "
            "못하거나 열람 제한이 남긴 사람보다 더 걸려, 내가 볼 수 없는 수나 이름이 "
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
    """남긴 사람이나 그 저장한 분석을 수정할 수 있는 사람만 — 그 사람이 열 수 없는 결과여도
    된다(모듈 머리말 「못 여는 것을 지우기」)."""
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


def hidden_outs(
    db: Session, user: User, row: MetricSavedAnalysis, closed: list[MetricAnalysisResult]
) -> list[KeptHiddenOut]:
    """못 여는 것 가운데 이 사람이 삭제할 수 있는 것(내가 남겼거나 그 저장한 분석을 수정할 수
    있다) — 본문 · 인자 없이, 메모는 내가 남긴 것만(남의 메모에는 내가 못 보는 이름이 들었을 수
    있다)."""
    if not closed:
        return []
    editable = saved.can_edit(db, user, row)
    rows = [one for one in closed if editable or one.created_by_id == user.id]
    if not rows:
        return []
    makers = {
        one.id: one.display_name
        for one in db.scalars(
            select(User).where(
                User.id.in_({one.created_by_id for one in rows if one.created_by_id})
            )
        )
    }
    return [
        KeptHiddenOut(
            id=one.id,
            created_by_label=makers.get(one.created_by_id, "") if one.created_by_id else "",
            mine=one.created_by_id == user.id,
            note=one.note if one.created_by_id == user.id else "",
            created_at=one.created_at,
        )
        for one in rows
    ]
