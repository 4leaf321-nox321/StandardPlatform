"""저장한 분석 — 이름 붙인 분석 인자(ADR 0118).

## 무엇을 저장하나

지표 · 분석 이름(`recipes.registry`) · 분석 경로의 쿼리 그대로(`params` — 거르기는 `d.<기준>`).
**결과는 저장하지 않는다** — 열 때마다 그 사람의 눈으로 지금 셀에서 다시 센다(화면은 분석 탭을
그 인자로 열고, AI 는 `metric_analyze(saved=…)` 로 부른다). 그때의 답은 사람이 따로 남긴다
(`kept.py`, ADR 0119).

## 부서 홈 · 경보(ADR 0119)

부서와 함께 쓰는 것은 그 부서 홈에 뷰 · 지표와 한 줄로 오른다(`home_order`) — 홈에서도 보는
사람의 범위로 지금 센다. 순차 검정 · 관리도 · 변화점 분석이면 그 인자 그대로 경보를 만들 수
있다(`alert_params` — 경보만의 인자만 더한다).

## 인자 검증 — 분석 경로가 받는 것 그대로

받는 이름 · 종류 · 범위는 분석 경로의 FastAPI 정의(`recipes/routes.py` 의 `Query`)에서 읽는다 —
표를 따로 두면 경로에 인자를 더할 때 한쪽만 고쳐져, 저장은 됐는데 열면 422 인 분석이 생긴다.
그 위에 이 지표에서만 아는 것 둘을 더 본다: 그 분석이 이 지표에서 되나(`available`), 기준 이름
(`dim` · `split` · `by` … 와 거르기 `d.<기준>`)이 지금 정의에 있나.

## 지표 정의가 바뀌면

「안 맞음」(`problem`)은 읽을 때마다 지금 정의로 다시 판정한다 — 어느 길로 고쳐도 맞다.
정의를 고친 요청(`after_definition`)은 새로 안 맞게 된 것을 `last_error` 에 적고 **주인에게 한
번** 알린다.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from functools import cache
from typing import Any

from fastapi.dependencies.utils import request_params_to_args
from fastapi.routing import APIRoute
from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.modules.accounts.models import User
from app.modules.metrics import compute, links
from app.modules.metrics import spec as spec_module
from app.modules.metrics.models import (
    MetricAlert,
    MetricAnalysisResult,
    MetricDef,
    MetricSavedAnalysis,
)
from app.modules.metrics.params import FILTER_PREFIX, names
from app.modules.metrics.recipes import registry
from app.modules.metrics.recipes import routes as recipe_routes
from app.modules.metrics.schemas import SavedAnalysisIn, SavedAnalysisOut, SavedAnalysisPatch
from app.modules.notifications import services as notifications
from app.modules.objects import home
from app.modules.workspaces.models import Workspace
from app.shared import audit
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.permissions import (
    my_workspace_ids,
    require_owner_edit,
    resolve_owner_workspace,
)

#: 값이 **기준 이름**인 인자 — 쉼표로 여럿일 수 있다. 지금 정의에 없으면 안 맞는다.
DIM_PARAMS = frozenset(
    {"dim", "split", "by", "rows", "cols", "factors", "levels", "generation", "signature"}
)
#: 값마다 훑기가 경로를 따로 쓰는 분석 — `by` 가 있으면 `<분석>/scan`.
SCANNED = frozenset({"changes", "sprt"})
#: 화면 · MCP 의 줄인 답 — 저장할 뜻이 없다.
NOT_SAVED = frozenset({"compact"})
#: 저장한 분석에서 경보를 만들 때 더할 수 있는 **경보만의** 인자(ADR 0119).
ALERT_ONLY = frozenset({"recent", "launched_within", "notify_not_worse"})


def refuse(number: int, message: str) -> AppError:
    return AppError(code("METRICS", number), message, status=422)


def route_of(recipe: str, values: Mapping[str, str]) -> str:
    """분석 경로의 이름 — 값마다 훑기는 `changes/scan` · `sprt/scan`."""
    return f"{recipe}/scan" if recipe in SCANNED and values.get("by") else recipe


@cache
def route_by_name(name: str) -> APIRoute:
    for route in recipe_routes.router.routes:
        if isinstance(route, APIRoute) and route.path.endswith(f"/analysis/{name}"):
            return route
    raise KeyError(name)


def accepted(name: str) -> set[str]:
    """그 분석 경로가 받는 인자 이름 — 줄인 답(`compact`)은 뺀다."""
    return {one.alias for one in route_by_name(name).dependant.query_params} - NOT_SAVED


def label_of(recipe: str) -> str:
    found = registry.RECIPES.get(recipe)
    return found.label if found else recipe


def clean(built: spec_module.Built, recipe: str, raw: Mapping[str, str]) -> dict[str, str]:
    """저장할 인자 — 빈 값은 뺀다(거르기 `d.<기준>` 의 빈 값은 「(비어 있음)」 이라 남긴다).
    안 맞으면 그 까닭으로 거절한다."""
    found = registry.RECIPES.get(recipe)
    if found is None:
        raise refuse(
            95, f"모르는 분석입니다: {recipe} — 있는 것: {', '.join(sorted(registry.RECIPES))}"
        )
    reason = found.available(built)
    if reason:
        raise refuse(96, f"이 지표에서는 「{found.label}」 분석이 안 됩니다 — {reason}")
    out: dict[str, str] = {}
    for key, value in raw.items():
        text = str(value)
        if key.startswith(FILTER_PREFIX) or (key not in NOT_SAVED and text != ""):
            out[key] = text
    route = route_of(recipe, out)
    known = accepted(route)
    unknown = sorted(
        key for key in out if not key.startswith(FILTER_PREFIX) and key not in known
    )
    if unknown:
        raise refuse(
            97,
            f"「{found.label}」 분석에 없는 인자입니다: {', '.join(unknown)} — 받는 것: "
            f"{', '.join(sorted(known))}, d.<기준>",
        )
    fields = [one for one in route_by_name(route).dependant.query_params if one.alias in known]
    _, errors = request_params_to_args(fields, QueryParams(out))
    if errors:
        said = []
        for one in errors:
            where = one.get("loc", ("", "?"))[-1]
            said.append(f"{where}: {one.get('msg', '')}")
        raise refuse(97, f"「{found.label}」 분석의 인자가 맞지 않습니다 — {'; '.join(said)}")
    dims = {one.name for one in built.dims}
    asked = [key[len(FILTER_PREFIX) :] for key in out if key.startswith(FILTER_PREFIX)]
    for key in sorted(DIM_PARAMS & out.keys()):
        asked += names(out[key])
    missing = sorted({name for name in asked if name not in dims})
    if missing:
        raise refuse(
            98,
            f"이 지표에 없는 기준입니다: {', '.join(missing)} — 지금 기준: "
            f"{', '.join(sorted(dims)) or '없음'}",
        )
    return out


def built_or_reason(db: Session, metric: MetricDef) -> spec_module.Built | str:
    try:
        return compute.built_of(db, metric)
    except AppError as caught:
        return f"지표 정의가 지금 안 지어집니다 — {caught.message}"


def problem(built: spec_module.Built | str, row: MetricSavedAnalysis) -> str | None:
    """지금 정의로 이 인자가 안 맞으면 그 까닭 — 맞으면 None."""
    if isinstance(built, str):
        return built
    try:
        clean(built, row.recipe, row.params or {})
    except AppError as caught:
        return caught.message
    return None


# --- 보이는 것 · 고칠 수 있는 것 -----------------------------------------------------------


def _visible(db: Session, user: User) -> Any:
    """내 것 + 내 부서와 함께 쓰는 것(시스템 관리자는 함께 쓰는 것 전부). 남의 개인 것은 시스템
    관리자에게도 안 보인다 — 개인의 책갈피다."""
    mine = my_workspace_ids(db, user)
    shared = (
        MetricSavedAnalysis.workspace_id.is_not(None)
        if user.is_system_admin
        else (MetricSavedAnalysis.workspace_id.in_(mine) if mine else false())
    )
    return or_(MetricSavedAnalysis.owner_id == user.id, shared)


def can_edit(db: Session, user: User, row: MetricSavedAnalysis) -> bool:
    """내 것은 내가, 부서 것은 그 부서 관리자(또는 시스템 관리자)가 — 저장된 뷰와 같다."""
    if row.owner_id == user.id or user.is_system_admin:
        return True
    if row.workspace_id is None:
        return False
    try:
        require_owner_edit(
            db, user, row.workspace_id, what="저장한 분석", code_value=code("METRICS", 101)
        )
    except AppError:
        return False
    return True


def rows_of(
    db: Session, user: User, metric_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[MetricSavedAnalysis]]:
    """지표마다 그 사람에게 보이는 저장한 분석 — 부서 것이 먼저, 그 안에서는 이름순."""
    out: dict[uuid.UUID, list[MetricSavedAnalysis]] = {one: [] for one in metric_ids}
    if not metric_ids:
        return out
    found = db.scalars(
        select(MetricSavedAnalysis).where(
            MetricSavedAnalysis.metric_id.in_(metric_ids), _visible(db, user)
        )
    )
    for row in sorted(found, key=lambda one: (one.workspace_id is None, one.name)):
        out[row.metric_id].append(row)
    return out


def get(
    db: Session, user: User, metric: MetricDef, saved_id: uuid.UUID
) -> MetricSavedAnalysis:
    row = db.scalar(
        select(MetricSavedAnalysis).where(
            MetricSavedAnalysis.id == saved_id,
            MetricSavedAnalysis.metric_id == metric.id,
            _visible(db, user),
        )
    )
    if row is None:
        raise NotFound(code("METRICS", 99), "그 저장한 분석이 없습니다.")
    return row


def outs(
    db: Session, user: User, metric: MetricDef, rows: list[MetricSavedAnalysis]
) -> list[SavedAnalysisOut]:
    if not rows:
        return []
    built = built_or_reason(db, metric)
    owners = {
        one.id: one.display_name
        for one in db.scalars(select(User).where(User.id.in_({row.owner_id for row in rows})))
    }
    spaces = {
        one.id: one
        for one in db.scalars(
            select(Workspace).where(
                Workspace.id.in_({row.workspace_id for row in rows if row.workspace_id})
            )
        )
    }
    ids = [row.id for row in rows]
    kept = {
        saved_id: int(total)
        for saved_id, total in db.execute(
            select(MetricAnalysisResult.saved_id, func.count())
            .where(MetricAnalysisResult.saved_id.in_(ids))
            .group_by(MetricAnalysisResult.saved_id)
        ).tuples()
    }
    alerts = {
        saved_id: int(total)
        for saved_id, total in db.execute(
            select(MetricAlert.saved_id, func.count())
            .where(MetricAlert.saved_id.in_(ids), MetricAlert.owner_id == user.id)
            .group_by(MetricAlert.saved_id)
        ).tuples()
        if saved_id is not None
    }
    out: list[SavedAnalysisOut] = []
    for row in rows:
        values = {key: str(value) for key, value in (row.params or {}).items()}
        link, missing = links.screen_link(
            metric.slug, "analysis", values.items(), recipe=route_of(row.recipe, values)
        )
        space = spaces.get(row.workspace_id) if row.workspace_id else None
        out.append(
            SavedAnalysisOut(
                id=row.id,
                metric=metric.slug,
                name=row.name,
                description=row.description,
                recipe=row.recipe,
                recipe_label=label_of(row.recipe),
                params=values,
                owner_label=owners.get(row.owner_id, ""),
                mine=row.owner_id == user.id,
                workspace_slug=space.slug if space else None,
                workspace_label=space.name if space else None,
                can_edit=can_edit(db, user, row),
                link=link,
                link_missing=missing,
                problem=problem(built, row),
                on_home=row.home_order is not None,
                can_pin=can_pin(db, user, row),
                kept=kept.get(row.id, 0),
                alerts=alerts.get(row.id, 0),
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return out


def can_pin(db: Session, user: User, row: MetricSavedAnalysis) -> bool:
    """홈에 올리고 내릴 수 있나 — 부서와 함께 쓰는 것이고, 그 부서의 관리자(또는 시스템
    관리자). 홈은 부서의 자리라 만든 사람이어도 지금 관리자가 아니면 못 한다."""
    if row.workspace_id is None:
        return False
    try:
        require_owner_edit(
            db, user, row.workspace_id, what="부서 홈", code_value=code("METRICS", 45)
        )
    except AppError:
        return False
    return True


# --- 쓰기 -----------------------------------------------------------------------------


def _same_name(
    db: Session,
    user: User,
    metric: MetricDef,
    name: str,
    *,
    row: MetricSavedAnalysis | None = None,
) -> None:
    """같은 지표에 **주인의** 같은 이름이 있으면 409 — 유일 제약이 (지표 · 주인 · 이름)이다.
    `row` 를 주면(이름 바꾸기) 그 분석의 주인 것에서 찾고 그 분석 자신은 뺀다. 부서 관리자 ·
    시스템 관리자가 남의 부서 것을 고칠 때도 주인 기준이다 — 고치는 사람이 주인일 때만 찾던
    때는 검사 없이 커밋이 유일 제약에 걸려 500 이 났다(2026-12-19 점검).

    주인이 아닌 사람에게는 겹친다는 것만 말한다 — 그 이름의 분석이 개인 것인지 · 무엇인지는
    말하지 않는다(남의 개인 것은 시스템 관리자에게도 안 보인다)."""
    owner_id = row.owner_id if row is not None else user.id
    stmt = select(MetricSavedAnalysis.id).where(
        MetricSavedAnalysis.metric_id == metric.id,
        MetricSavedAnalysis.owner_id == owner_id,
        MetricSavedAnalysis.name == name,
    )
    if row is not None:
        stmt = stmt.where(MetricSavedAnalysis.id != row.id)
    if db.scalar(stmt.limit(1)) is None:
        return
    if owner_id == user.id:
        raise Conflict(
            code("METRICS", 100),
            f"이 지표에 같은 이름의 내 저장한 분석이 이미 있습니다: {name} — 다른 이름으로 "
            "저장하거나 있는 것을 삭제하세요.",
        )
    raise Conflict(
        code("METRICS", 100),
        f"이 이름으로는 수정할 수 없습니다: {name} — 이 분석을 만든 사람이 이 지표에서 이미 "
        "쓰는 이름입니다(저장한 분석의 이름은 만든 사람마다 겹치지 않아야 합니다). 다른 "
        "이름으로 수정하세요.",
    )


def create(
    db: Session, user: User, metric: MetricDef, payload: SavedAnalysisIn
) -> MetricSavedAnalysis:
    """저장한다 — 인자를 지금 검사한다(저장은 됐는데 열면 422 인 분석은 아무도 못 고친다).
    부서와 함께 쓰려면 그 부서의 관리자여야 한다(저장된 뷰와 같은 규칙)."""
    built = built_or_reason(db, metric)
    if isinstance(built, str):
        raise refuse(96, built)
    values = clean(built, payload.recipe, payload.params)
    name = payload.name.strip()
    _same_name(db, user, metric, name)
    workspace_id = (
        resolve_owner_workspace(
            db,
            user,
            payload.workspace_slug,
            what="저장한 분석",
            code_value=code("METRICS", 102),
        )
        if payload.workspace_slug
        else None
    )
    row = MetricSavedAnalysis(
        metric_id=metric.id,
        owner_id=user.id,
        workspace_id=workspace_id,
        name=name,
        description=payload.description.strip(),
        recipe=payload.recipe,
        params=values,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="metric.saved_analysis.create",
        actor=user,
        target_table="metric_saved_analyses",
        target_id=row.id,
        target_label=f"{metric.slug}:{name}",
        workspace_id=workspace_id,
        changes={"recipe": row.recipe, "params": values},
    )
    return row


def update(
    db: Session,
    user: User,
    metric: MetricDef,
    row: MetricSavedAnalysis,
    payload: SavedAnalysisPatch,
) -> MetricSavedAnalysis:
    if not can_edit(db, user, row):
        raise Forbidden(code("METRICS", 101), "이 저장한 분석을 수정할 수 없습니다.")
    changes: dict[str, Any] = {}
    if payload.name is not None and payload.name.strip() != row.name:
        name = payload.name.strip()
        _same_name(db, user, metric, name, row=row)
        changes["name"] = {"from": row.name, "to": name}
        row.name = name
    if payload.description is not None and payload.description.strip() != row.description:
        changes["description"] = True
        row.description = payload.description.strip()
    if changes:
        audit.record(
            db,
            action="metric.saved_analysis.update",
            actor=user,
            target_table="metric_saved_analyses",
            target_id=row.id,
            target_label=f"{metric.slug}:{row.name}",
            workspace_id=row.workspace_id,
            changes=changes,
        )
    return row


def delete(db: Session, user: User, metric: MetricDef, row: MetricSavedAnalysis) -> None:
    """진짜로 지운다 — 데이터가 아니라 인자라 남겨 둘 까닭이 없다(저장된 뷰와 같다)."""
    if not can_edit(db, user, row):
        raise Forbidden(code("METRICS", 101), "이 저장한 분석을 삭제할 수 없습니다.")
    audit.record(
        db,
        action="metric.saved_analysis.delete",
        actor=user,
        target_table="metric_saved_analyses",
        target_id=row.id,
        target_label=f"{metric.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"recipe": row.recipe, "params": row.params},
    )
    db.delete(row)


def after_definition(db: Session, metric: MetricDef) -> int:
    """지표 정의를 고친 뒤 — 새로 안 맞게 된 저장한 분석을 적고 주인에게 한 번 알린다. 다시
    맞게 된 것은 적은 것을 지운다. 부르는 쪽이 커밋한다. 새로 알린 수를 돌려준다."""
    rows = list(
        db.scalars(
            select(MetricSavedAnalysis).where(MetricSavedAnalysis.metric_id == metric.id)
        )
    )
    if not rows:
        return 0
    built = built_or_reason(db, metric)
    told = 0
    for row in rows:
        found = problem(built, row)
        if found is None:
            row.last_error = None
            continue
        if row.last_error is None:
            values = {key: str(value) for key, value in (row.params or {}).items()}
            link, _ = links.screen_link(
                metric.slug, "analysis", values.items(), recipe=route_of(row.recipe, values)
            )
            notifications.notify(
                db,
                user_id=row.owner_id,
                kind=notifications.METRIC_SAVED_ANALYSIS_BROKEN,
                title=f"지표 정의가 바뀌어 저장한 분석이 안 맞습니다: {row.name}"[:200],
                body=found[:1000],
                link=link,
            )
            told += 1
        row.last_error = found
    return told


def alert_params(
    row: MetricSavedAnalysis, recipe: str, given: Mapping[str, str]
) -> dict[str, str]:
    """저장한 분석에서 경보를 만들 때의 인자(ADR 0119) — 그 분석의 인자 그대로에 경보만의 것
    (`ALERT_ONLY`)만 더한다. 다른 인자를 바꾸면 「그 분석의 경보」 가 아니게 되므로 거절한다.
    최근 출시 모델 훑기(`launched_within`)는 새 모델 하나(`target`)를 대신한다."""
    if recipe != row.recipe:
        raise refuse(
            110,
            f"저장한 분석 「{row.name}」 은 「{label_of(row.recipe)}」 분석입니다 — 경보의 "
            f"분석(recipe)도 {row.recipe} 이어야 합니다.",
        )
    out = {key: str(value) for key, value in (row.params or {}).items()}
    if given.get("launched_within"):
        out.pop("target", None)
    changed = sorted(
        key
        for key, value in given.items()
        if key not in ALERT_ONLY
        and (value != "" or key.startswith(FILTER_PREFIX))
        and out.get(key) != value
    )
    if changed:
        raise refuse(
            110,
            f"저장한 분석의 인자는 바꾸지 않습니다: {', '.join(changed)} — 경보만의 것"
            f"({', '.join(sorted(ALERT_ONLY))})만 더합니다. 다른 인자로 지켜보려면 분석 "
            "탭에서 그 인자로 경보를 저장하세요.",
        )
    out.update({key: value for key, value in given.items() if key in ALERT_ONLY})
    return out


# --- 부서 홈(ADR 0119) ---------------------------------------------------------------


def pin_home(
    db: Session,
    user: User,
    metric: MetricDef,
    row: MetricSavedAnalysis,
    position: int | None,
) -> MetricSavedAnalysis:
    """그 부서 홈에 올린다(이미 있으면 자리만) — **부서와 함께 쓰는 것만, 그 부서의 관리자가.**
    내 것은 홈에 안 오른다 — 홈은 부서 사람 모두가 보는 자리라, 남이 못 고치는 것이 서면 아무도
    못 치운다. 자리는 그 부서 홈의 뷰 · 지표와 같은 줄에서 센다."""
    if row.workspace_id is None:
        raise Conflict(
            code("METRICS", 103),
            "부서와 함께 쓰는 저장한 분석만 부서 홈에 올립니다 — 내 것은 부서 관리자가 부서와 "
            "함께 쓰도록 다시 저장해야 합니다.",
        )
    require_owner_edit(
        db, user, row.workspace_id, what="부서 홈", code_value=code("METRICS", 45)
    )
    if row.home_order is None:
        row.home_order = home.next_order(db, row.workspace_id)
    db.flush()
    if position is not None:
        home.place(db, row.workspace_id, row, position)
    audit.record(
        db,
        action="metric.saved_analysis.home",
        actor=user,
        target_table="metric_saved_analyses",
        target_id=row.id,
        target_label=f"{metric.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"on_home": True, "home_order": row.home_order},
    )
    return row


def unpin_home(db: Session, user: User, metric: MetricDef, row: MetricSavedAnalysis) -> None:
    if row.workspace_id is None or row.home_order is None:
        raise NotFound(
            code("METRICS", 111), "그 저장한 분석은 부서 홈에 올라가 있지 않습니다."
        )
    require_owner_edit(
        db, user, row.workspace_id, what="부서 홈", code_value=code("METRICS", 45)
    )
    row.home_order = None
    audit.record(
        db,
        action="metric.saved_analysis.home",
        actor=user,
        target_table="metric_saved_analyses",
        target_id=row.id,
        target_label=f"{metric.slug}:{row.name}",
        workspace_id=row.workspace_id,
        changes={"on_home": False},
    )
