"""데이터 규칙의 확인 — 밤마다 · 저장 직후 · 「지금 확인」(ADR 0120).

## 언제

워커가 5분마다 `schedule` 을 부른다. 밤 그래프 계산의 시각(`GRAPH_CALC_NIGHT_HOUR`)부터 여섯
시간 안, 그 계산이 기다리거나 도는 동안은 넣지 않는다 — 둘이 같은 DB 를 한꺼번에 읽지 않게.
36시간 넘게 못 돌았으면 시각과 상관없이. **켜진 규칙이 없으면 넣지 않는다** — 규칙을 만들지
않은 설치는 밤 작업이 하나도 늘지 않는다. 새 `.env` 값은 없다.

## 얼마나

규칙마다 차례로, 하나씩. 규칙 하나는 질의 하나다(위반 id 앞 `HITS_MAX` 개 + 전체 수). 질의의
시간 상한은 목록과 같은 `READ_QUERY_SECONDS`(`querycap`) — 넘으면 그 규칙만 「시간 넘음」 으로
적고 다음 규칙으로 간다. 규칙 하나의 실패는 작업을 실패로 만들지 않는다(경보와 같다). 작업
하나는 `JOB_SECONDS` 까지 — 못 돈 규칙은 다음 밤에 먼저 돈다(끝까지 센 지 오래된 것부터).
규칙마다 커밋한다 — 30분 끝에 실패해도 앞의 규칙은 남는다.

## 무엇을 알리나

처음 확인 · 사람이 조건을 수정한 뒤의 첫 확인은 **기준선**이다 — 적기만 하고 알리지 않는다
(경보와 같다, ADR 0016). 쌓인 데이터에 규칙을 처음 걸면 수천 건이 한꺼번에 위반이 되는데 그것은
「새로 생긴 일」 이 아니다. 그 뒤로는 새로 선 위반만, 받는 사람마다 **작업 한 번에 한 통**으로
묶는다. 받는 사람의 눈으로 다시 걸러 0건이면 보내지 않는다.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.jobs.models import Job
from app.modules.notifications import services as notifications
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.modules.rules import services
from app.modules.rules.models import DataRule, DataRuleHit, DataRuleRun, DataRuleWatch
from app.modules.workspaces.models import Workspace
from app.shared import querycap
from app.shared.batches import chunks
from app.shared.errors import AppError
from app.shared.permissions import sees_everything

log = logging.getLogger(__name__)

KIND = "data_rule_check"
LOCK = "data_rules"
#: 작업 하나의 시간 — 넘으면 남은 규칙은 다음 밤에 먼저.
JOB_SECONDS = 30 * 60
#: 밤 그래프 계산의 시각부터 이 시간 안에서만 넣는다.
WINDOW_HOURS = 6
#: 그 시각의 첫 몇 분은 그래프 계산이 먼저 들어가게 기다린다(그 타이머도 5분마다).
START_AFTER_MINUTES = 20
EVERY = timedelta(hours=20)
MISSED = timedelta(hours=36)
#: 한 번에 크게 는 것 — 원천이 멈췄거나 정의가 바뀌었는지 먼저 보라는 말을 단다.
SURGE_MIN = 100
#: 규칙 하나를 세는 시간 상한 — 화면의 읽기 상한(60초)보다 길다. 워커의 일이라 웹 요청을 붙들지
#: 않고, 2천만 건 타입을 통째로 훑는 규칙이 25~57초 걸렸다(실측, ADR 0120 「결과」). 작업의
#: 30분이 전체를 묶는다.
CHECK_SECONDS = 5 * 60


@dataclass
class Outcome:
    rule: DataRule
    rule_type: ObjectType | None
    state: str
    total: int | None = None
    previous_total: int | None = None
    added: list[uuid.UUID] = field(default_factory=list)
    """새로 선 위반 — 기준선 · 넘침이면 비어 있다."""
    over_grew: bool = False
    """적어 둔 것(`HITS_MAX`)을 넘었고 수가 늘었다 — 무엇이 새로인지는 모른다."""


def _active_rules(db: Session) -> list[DataRule]:
    """켜진 규칙 — 보관된 부서의 규칙은 돌지 않는다."""
    archived = select(Workspace.id).where(Workspace.is_active.is_(False))
    return list(
        db.scalars(
            select(DataRule).where(
                DataRule.is_active.is_(True),
                DataRule.workspace_id.is_(None) | DataRule.workspace_id.not_in(archived),
            )
        )
    )


def schedule(db: Session, now: datetime | None = None) -> str | None:
    """**워커가 5분마다 부른다** — 차례면 확인을 넣는다(넣었으면 종류 이름)."""
    from app.modules.jobs import services as job_services

    if not db.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"), {"key": LOCK + ":schedule"}
    ):
        return None
    if not _active_rules(db):
        return None
    busy = db.scalar(
        select(Job.id).where(
            Job.kind.in_((KIND, "graph_calc")),
            Job.status.in_(("queued", "running")),
            (Job.kind == "graph_calc") | (Job.params["reason"].astext == "timer"),
        )
    )
    if busy:
        return None
    now = now or datetime.now(UTC)
    last = db.scalar(
        select(func.max(Job.created_at)).where(
            Job.kind == KIND, Job.params["reason"].astext == "timer"
        )
    )
    local = now.astimezone()
    hour = get_settings().graph_calc_night_hour
    into = (local.hour - hour) % 24
    in_window = into < WINDOW_HOURS and not (into == 0 and local.minute < START_AFTER_MINUTES)
    since = now - last if last is not None else None
    due = (in_window and (since is None or since >= EVERY)) or (
        since is not None and since >= MISSED
    )
    if not due:
        return None
    job_services.enqueue(
        db, kind=KIND, params={"reason": "timer"}, user=None, workspace_id=None
    )
    db.commit()
    return KIND


def enqueue_one(db: Session, user: User, rule: DataRule, reason: str) -> None:
    """규칙 하나만 바로 확인한다 — 저장 · 조건 수정 직후(`saved`), 「지금 확인」(`manual`).
    부르는 쪽이 커밋한다."""
    from app.modules.jobs import services as job_services

    job_services.enqueue(
        db,
        kind=KIND,
        params={"reason": reason, "rule_id": str(rule.id)},
        user=user,
        workspace_id=rule.workspace_id,
    )


def _order(db: Session, rules: list[DataRule]) -> list[DataRule]:
    """끝까지 센 지 오래된 것부터 — 30분에 끊겨 못 돈 규칙이 다음에 먼저."""
    last = dict(
        db.execute(
            select(DataRuleRun.rule_id, func.max(DataRuleRun.finished_at))
            .where(
                DataRuleRun.rule_id.in_([one.id for one in rules]), DataRuleRun.state == "ok"
            )
            .group_by(DataRuleRun.rule_id)
        ).tuples()
    )
    floor = datetime.min.replace(tzinfo=UTC)
    return sorted(rules, key=lambda one: (last.get(one.id) or floor, one.name))


def run(
    db: Session,
    params: dict[str, Any],
    progress: Any = None,
    *,
    clock: Any = time.monotonic,
) -> dict[str, Any]:
    """작업 하나 — 규칙 하나(`rule_id`)이거나 켜진 규칙 전부."""
    reason = str(params.get("reason") or "timer")
    wanted = params.get("rule_id")
    if wanted:
        picked = db.get(DataRule, uuid.UUID(str(wanted)))
        rules = [picked] if picked is not None and picked.is_active else []
    else:
        rules = _order(db, _active_rules(db))
    deadline = clock() + JOB_SECONDS
    outcomes: list[Outcome] = []
    skipped = 0
    for index, rule in enumerate(rules):
        if clock() > deadline:
            skipped = len(rules) - index
            break
        if progress is not None:
            progress("데이터 규칙 확인", index, len(rules))
        outcomes.append(check_one(db, rule, reason))
    if progress is not None:
        progress("데이터 규칙 확인", len(rules) - skipped, len(rules))
    sent = notify(db, outcomes)
    states: dict[str, int] = {}
    for one in outcomes:
        states[one.state] = states.get(one.state, 0) + 1
    if skipped:
        log.warning(
            "데이터 규칙 확인이 %d분을 넘어 %d개를 다음으로 미뤘습니다",
            JOB_SECONDS // 60,
            skipped,
        )
    return {
        "rules": len(outcomes),
        "states": states,
        "skipped": skipped,
        "new": sum(len(one.added) for one in outcomes),
        "notified": sent,
    }


def check_one(db: Session, rule: DataRule, reason: str) -> Outcome:
    """규칙 하나를 끝까지 — 세고 · 위반을 덮고 · 한 줄 적고 · 커밋한다."""
    rule_type = db.get(ObjectType, rule.type_id)
    started = datetime.now(UTC)
    began = time.monotonic()
    previous = db.scalar(
        select(DataRuleRun)
        .where(DataRuleRun.rule_id == rule.id)
        .order_by(DataRuleRun.started_at.desc())
        .limit(1)
    )
    previous_total = services.last_ok_totals(db, [rule.id]).get(rule.id)
    baseline = rule.rebaseline or previous_total is None
    state, message = "ok", ""
    ids: list[uuid.UUID] = []
    total = 0
    try:
        if rule_type is None:
            raise services.refuse(10, "규칙의 타입이 없습니다.")
        with db.begin_nested():
            querycap.cap(db)
            db.execute(
                text("SELECT set_config('statement_timeout', :limit, true)"),
                {"limit": f"{CHECK_SECONDS}s"},
            )
            found = services.materialized(
                services.statement(
                    db,
                    rule_type,
                    rule.workspace_id,
                    services.conds_of(rule.conditions),
                    viewer=None,
                    columns=(ObjectInstance.id, ObjectInstance.updated_at),
                )
            )
            rows = db.execute(
                select(found.c.id, func.count().over())
                .order_by(found.c.updated_at.desc(), found.c.id)
                .limit(services.HITS_MAX)
            ).all()
        ids = [one[0] for one in rows]
        total = int(rows[0][1]) if rows else 0
    except AppError as caught:
        state, message = "broken", caught.message
    except DBAPIError as caught:
        if querycap.cancelled(caught):
            state, message = (
                "time",
                f"{CHECK_SECONDS // 60}분 안에 끝나지 않았습니다 — 조건을 좁히세요(이어진 "
                "것 너머의 걸음을 줄이거나, 그 타입에서 먼저 좁히는 조건을 추가합니다).",
            )
        else:
            log.exception("데이터 규칙 확인 실패: %s", rule.id)
            state, message = "error", "확인하지 못했습니다 — 서버 로그를 확인하세요."
    except Exception:  # 규칙 하나의 실패가 나머지를 막지 않는다
        log.exception("데이터 규칙 확인 실패: %s", rule.id)
        state, message = "error", "확인하지 못했습니다 — 서버 로그를 확인하세요."

    outcome = Outcome(rule, rule_type, state, previous_total=previous_total)
    run_row = DataRuleRun(
        rule_id=rule.id,
        reason=reason,
        state=state,
        message=message,
        started_at=started,
        baseline=baseline and state == "ok",
    )
    if state == "ok":
        over = total > services.HITS_MAX
        before = set(
            db.scalars(select(DataRuleHit.object_id).where(DataRuleHit.rule_id == rule.id))
        )
        now_ids = set(ids)
        added = [one for one in ids if one not in before]
        gone = before - now_ids
        for part in chunks(list(gone), 1000):
            db.execute(
                delete(DataRuleHit).where(
                    DataRuleHit.rule_id == rule.id, DataRuleHit.object_id.in_(part)
                )
            )
        for part in chunks(added, 1000):
            db.execute(
                pg_insert(DataRuleHit)
                .values(
                    [
                        {"rule_id": rule.id, "object_id": one, "first_seen_at": started}
                        for one in part
                    ]
                )
                .on_conflict_do_nothing()
            )
        run_row.total = total
        run_row.new = None if (baseline or over) else len(added)
        run_row.gone = None if over else len(gone)
        rule.rebaseline = False
        outcome.total = total
        if not baseline:
            if over:
                outcome.over_grew = previous_total is not None and total > previous_total
            else:
                outcome.added = added
    elif state == "broken" and (previous is None or previous.state != "broken"):
        _notify_broken(db, rule, rule_type, message)
    run_row.seconds = round(time.monotonic() - began, 3)
    run_row.finished_at = datetime.now(UTC)
    db.add(run_row)
    db.commit()
    services.forget_maintenance()
    return outcome


def _notify_broken(
    db: Session, rule: DataRule, rule_type: ObjectType | None, message: str
) -> None:
    """깨진 규칙은 만든 사람에게 한 번 — 「깨짐」 이 이어지는 동안은 다시 보내지 않는다."""
    maker = db.get(User, rule.created_by_id) if rule.created_by_id else None
    if maker is None or not maker.can_sign_in:
        return
    notifications.notify(
        db,
        user_id=maker.id,
        kind=notifications.DATA_RULE_BROKEN,
        title=f"데이터 규칙을 확인하지 못했습니다 — {rule.name}"[:200],
        body=(
            f"{message} 규칙의 조건을 수정하면 다음 확인이 기준선부터 다시 셉니다."
            if rule_type
            else message
        ),
        link="/quality#data-rules",
    )


def notify(db: Session, outcomes: list[Outcome]) -> int:
    """새로 선 위반을 받는 사람마다 한 통 — 받는 사람의 눈으로 다시 걸러 0건이면 안 보낸다.
    보낸 통수."""
    lines: dict[uuid.UUID, list[str]] = {}
    surge: set[uuid.UUID] = set()
    users: dict[uuid.UUID, User] = {}
    for one in outcomes:
        if one.rule_type is None or not (one.added or one.over_grew):
            continue
        watchers = db.scalars(
            select(User)
            .join(DataRuleWatch, DataRuleWatch.user_id == User.id)
            .where(DataRuleWatch.rule_id == one.rule.id)
        )
        for user in watchers:
            if not user.can_sign_in or not services.listable(db, user, one.rule):
                continue
            if one.over_grew:
                if not sees_everything(user):
                    continue
                grew = (one.total or 0) - (one.previous_total or 0)
                text_line = (
                    f"「{one.rule.name}」 {grew:,}건 늘어 모두 {one.total:,}건"
                    f"({services.HITS_MAX:,}건 넘음)"
                )
                new_count = grew
            else:
                seen = services.recheck(db, user, one.rule, one.rule_type, one.added)
                if not seen:
                    continue
                count, _, _ = services.violations(db, user, one.rule, one.rule_type, one.total)
                new_count = len(seen)
                text_line = f"「{one.rule.name}」 {new_count:,}건(모두 {count or 0:,}건)"
            users[user.id] = user
            lines.setdefault(user.id, []).append(text_line)
            before = one.previous_total or 0
            if new_count >= SURGE_MIN and new_count >= before:
                surge.add(user.id)
    for user_id, found in lines.items():
        body = "\n".join(found)
        if user_id in surge:
            body += (
                "\n한꺼번에 늘었습니다 — 원천 동기화가 멈췄거나 정의가 바뀌었는지 먼저 "
                "확인하세요."
            )
        first = found[0].split("」", 1)[0] + "」"
        more = f" 외 {len(found) - 1}개" if len(found) > 1 else ""
        notifications.notify(
            db,
            user_id=user_id,
            kind=notifications.DATA_RULE_VIOLATION,
            title=f"데이터 규칙 새 위반 — {first}{more}"[:200],
            body=body,
            link="/quality#data-rules",
        )
    if lines:
        db.commit()
    return len(lines)
