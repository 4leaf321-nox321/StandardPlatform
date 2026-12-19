"""데이터 규칙의 확인 — 밤마다 · 저장 직후 · 「지금 확인」(ADR 0120).

## 언제

워커가 5분마다 `schedule` 을 부른다. 밤 그래프 계산의 시각(`GRAPH_CALC_NIGHT_HOUR`)부터 여섯
시간 안, 그 계산이 기다리거나 도는 동안은 넣지 않는다 — 둘이 같은 DB 를 한꺼번에 읽지 않게.
36시간 넘게 못 돌았으면 시각과 상관없이. **켜진 규칙이 없으면 넣지 않는다** — 규칙을 만들지
않은 설치는 밤 작업이 하나도 늘지 않는다. 새 `.env` 값은 없다.

## 얼마나

규칙마다 차례로, 하나씩. 규칙 하나는 질의 하나다(위반 id 앞 `HITS_MAX` 개 + 전체 수). 질의의
시간 상한은 `CHECK_SECONDS` — 넘으면 그 규칙만 「시간 넘음」 으로 적고 다음 규칙으로 간다. 규칙
하나의 실패는 작업을 실패로 만들지 않는다(경보와 같다). 작업 하나는 `JOB_SECONDS` 까지 — 못 돈
규칙은 「이번 밤 못 돎」(`skipped`)으로 적고 다음 밤에 먼저 돈다. 차례는 마지막으로 시도한 지
오래된 것부터이고, **지난 확인이 시간 넘음 · 실패였던 규칙은 나머지를 모두 확인한 뒤에, 밤마다
모두 `SLOW_SECONDS` 까지만** 돈다(`_order`) — 늘 시간을 넘기는 규칙 몇이 밤을 다 쓰면 나머지
규칙이 영영 확인되지 않는다. 규칙마다 커밋한다 — 30분 끝에 실패해도 앞의 규칙은 남는다.

규칙은 **돌기 직전에 다시 읽고**(지워졌거나 비활성화됐으면 건너뛴다), 센 뒤 **적기 직전에 잠가
다시 본다** — 세는 사이 지워졌거나 · 비활성화됐거나 · 조건 · 범위가 바뀌었으면 그 셈을 버린다
(`check_one`). 세션이 커밋에 값을 버리지 않아(`expire_on_commit=False`) 처음 읽은 목록을 믿던
때는, 도는 사이 지운 규칙에서 작업 전체가 실패했고 비활성화한 규칙은 위반 전부를 「새 위반」
으로 알렸다(2026-12-19 점검 — 동기화의 「소스는 돌기 직전에 다시 읽는다」 와 같은 교훈).

## 무엇을 알리나

처음 확인 · 사람이 조건을 수정한 뒤의 첫 확인은 **기준선**이다 — 적기만 하고 알리지 않는다
(경보와 같다, ADR 0016). 쌓인 데이터에 규칙을 처음 걸면 수천 건이 한꺼번에 위반이 되는데 그것은
「새로 생긴 일」 이 아니다. 부서 통폐합이 객체 · 규칙을 옮긴 뒤의 첫 확인도 그렇다(부서 규칙이
세는 객체가 바뀐다 — `services.workspace_moved`). 그 뒤로는 새로 선 위반만, 받는 사람마다
**작업 한 번에 한 통**으로 묶는다. 받는 사람의 눈으로 다시 걸러 0건이면 보내지 않는다. 그 한
통은 규칙을 하나 확인할 때마다 **그 규칙의 위반과 같은 트랜잭션에서** 쓰거나 고친다(`Letters`)
— 작업이 도중에 끊겨도(취소 · 배포로 워커 재시작) 이미 적은 새 위반은 이미 알렸다.

위반이 `HITS_MAX` 를 넘은 확인은 최근 수정된 것만 적어 둔다 — 그 뒤의 확인은 적어 두지 않았던
위반이 처음 적혀도 새로 선 것인지 모른다. 그래서 「새로」 를 세지 않고, 처음 본 때는 지난
확인으로 적고, 수가 그 아래로 내려온 확인은 기준선으로 다시 센다(`check_one`). 이 기준선은
새로 · 풀림을 비우고 말로만 밝힌다 — 기준선 표시(`baseline`)는 규칙 쪽의 것(처음 · 조건 수정 ·
다시 활성화 · 통폐합)만이다. 밤의 전체 수에 따라 서는 것은 전부를 보지 않는 사람에게 보이면
그 사람이 못 보는 위반까지 든 수가 상한을 넘었는지 알려 준다(`services.run_out`).
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.jobs.models import Job
from app.modules.notifications import services as notifications
from app.modules.notifications.models import Notification
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.modules.rules import services
from app.modules.rules.models import DataRule, DataRuleHit, DataRuleRun, DataRuleWatch
from app.modules.workspaces.models import Workspace
from app.shared import extensions, querycap, readguard
from app.shared.batches import chunks
from app.shared.errors import AppError
from app.shared.permissions import sees_everything

log = logging.getLogger(__name__)

KIND = "data_rule_check"
LOCK = "data_rules"
#: 작업 하나의 시간 — 넘으면 남은 규칙은 다음 밤에 먼저.
JOB_SECONDS = 30 * 60
#: 지난 확인이 시간 넘음 · 실패였던 규칙이 작업 하나에서 모두 쓰는 시간 — 다 차면 남은 것은
#: 다음 밤에(작업의 절반). 늘 5분을 넘기는 규칙 여섯이면 30분이 다 간다.
SLOW_SECONDS = JOB_SECONDS // 2
#: 다음 밤에 다른 규칙 뒤로 서는 지난 확인의 끝 — 시간 넘음 · 그 밖의 오류.
SLOW_STATES = ("time", "error")
#: 차례가 오지 않은 규칙의 확인 기록 — 시도가 아니다(차례 · 「깨짐」 알림에서 뺀다).
SKIPPED = "skipped"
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


def _queued(rule_id: uuid.UUID) -> Any:
    """그 규칙 하나의 확인 가운데 **아직 시작 전**(대기)인 것."""
    return select(Job.id).where(
        Job.kind == KIND,
        Job.status == "queued",
        Job.params["rule_id"].astext == str(rule_id),
    )


def is_queued(db: Session, rule_id: uuid.UUID) -> bool:
    """그 규칙의 확인이 대기 중인가 — 상세가 싣고, 화면은 「지금 확인」 을 비활성화한다."""
    return db.scalar(_queued(rule_id).limit(1)) is not None


def enqueue_one(db: Session, user: User, rule: DataRule, reason: str) -> bool:
    """규칙 하나만 바로 확인한다 — 저장 · 조건 수정 직후(`saved`), 「지금 확인」(`manual`).
    부르는 쪽이 커밋한다. 넣었으면 True.

    **같은 규칙의 확인이 아직 시작 전이면 더 넣지 않는다** — 그 작업은 돌 때 그때의 조건을 읽어
    센다(지표 다시 계산과 같다). 도는 중인 것에는 기대지 않는다: 이미 조건을 읽었으니 이 수정을
    못 본다. 전에는 부를 때마다 넣어, 한 번에 4~5분 걸리는 규칙에 「지금 확인」 을 다섯 번
    누르면 (AI 가 같은 호출을 되풀이해도) 같은 확인 다섯이 하나뿐인 워커를 20분 넘게
    묶었다(2026-12-19 점검). 기다리는 작업은 이 트랜잭션이 끝날 때까지 잠가 둔다 — 그사이
    워커가 집어 규칙을 먼저 읽으면, 기대어 넣지 않은 이 수정이 어느 확인에도 실리지
    않는다(워커는 잠긴 줄을 건너뛴다). 같은 규칙을 한꺼번에 부른 둘은 자문 잠금으로 줄을 세운다
    — 둘 다 「없음」 을 보고 둘 다 넣지 않게."""
    from app.modules.jobs import services as job_services

    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"{LOCK}:check:{rule.id}"},
    )
    if db.scalar(_queued(rule.id).limit(1).with_for_update()) is not None:
        return False
    job_services.enqueue(
        db,
        kind=KIND,
        params={"reason": reason, "rule_id": str(rule.id)},
        user=user,
        workspace_id=rule.workspace_id,
    )
    return True


def _order(db: Session, rules: list[DataRule]) -> tuple[list[DataRule], set[uuid.UUID]]:
    """밤 확인의 차례 — (차례, 지난 확인이 시간 넘음 · 실패였던 규칙).

    **지난 확인이 시간 넘음 · 실패였던 규칙은 나머지를 모두 확인한 뒤에** 선다. 그 안팎에서는
    마지막으로 시도한 지(상태와 상관없이) 오래된 것부터 — 차례가 오지 않은 밤(`SKIPPED`)은
    시도가 아니라서, 못 돈 규칙이 다음 밤에 먼저 선다. 시도한 적이 없으면 맨 앞이다.

    전에는 끝까지 센(ok) 때로만 세웠다. 늘 시간을 넘기는 규칙은 끝까지 센 적이 없어 매일 밤 맨
    앞에 섰고(저장 직후 · 「지금 확인」 도 같은 5분 상한이다), 그런 규칙 여섯이 30분을 다 쓰면
    나머지 규칙은 실행 기록도 없이 밤마다 건너뛰어졌다 — 한 부서의 규칙이 설치 전체의 확인을
    멈췄다(2026-12-19 점검)."""
    if not rules:
        return [], set()
    latest = (
        select(DataRuleRun.rule_id, func.max(DataRuleRun.started_at).label("at"))
        .where(
            DataRuleRun.rule_id.in_([one.id for one in rules]), DataRuleRun.state != SKIPPED
        )
        .group_by(DataRuleRun.rule_id)
        .subquery()
    )
    # 행을 풀어 담는다 — 결과를 `dict()` 에 바로 넣으면 결과의 `keys()`(칸 이름)를 매핑으로
    # 읽어 늘 TypeError 다. 전의 차례가 그랬다: 밤 확인(규칙 전부)이 규칙 하나 세기 전에 매번
    # 실패했고, 규칙 하나의 작업(저장 직후 · 「지금 확인」)만 돌았다(2026-12-19 확인).
    tried = {
        rule_id: (at, state)
        for rule_id, at, state in db.execute(
            select(DataRuleRun.rule_id, DataRuleRun.started_at, DataRuleRun.state).join(
                latest,
                (latest.c.rule_id == DataRuleRun.rule_id)
                & (latest.c.at == DataRuleRun.started_at),
            )
        ).tuples()
    }
    slow = {rule_id for rule_id, (_, state) in tried.items() if state in SLOW_STATES}
    floor = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(
        rules,
        key=lambda one: (
            one.id in slow,
            tried[one.id][0] if one.id in tried else floor,
            one.name,
        ),
    )
    return ordered, slow


#: 차례가 오지 않은 규칙의 말 — 화면이 「이번 밤 못 돎」 곁에 싣는다.
LATE_NOTE = (
    f"이번 밤에는 확인하지 못했습니다 — 밤 확인 시간({JOB_SECONDS // 60}분) 안에 차례가 오지 "
    "않았습니다. 다음 밤에 먼저 확인합니다."
)
SLOW_NOTE = (
    "이번 밤에는 확인하지 못했습니다 — 지난 확인이 시간을 넘겨(또는 실패해) 다른 규칙을 모두 "
    f"확인한 뒤로 미뤘고, 그런 규칙은 밤마다 모두 {SLOW_SECONDS // 60}분까지만 확인합니다. "
    "조건을 좁히면 다른 규칙과 함께 확인합니다."
)


def _mark_skipped(
    db: Session, rules: list[DataRule], slow: set[uuid.UUID], reason: str
) -> None:
    """차례가 오지 않은 규칙에도 확인 기록 한 줄 — 화면이 「이번 밤 못 돎」 을 말한다(위반 ·
    수는 지난 확인의 것 그대로). 전에는 아무것도 남지 않아 목록에 며칠 전 확인이 「새 위반
    없음」 처럼 그대로 서 있었다. 그사이 지워졌거나 비활성화된 규칙은 건너뛴다."""
    if not rules:
        return
    alive = set(
        db.scalars(
            select(DataRule.id).where(
                DataRule.id.in_([one.id for one in rules]), DataRule.is_active.is_(True)
            )
        )
    )
    now = datetime.now(UTC)
    for rule in rules:
        if rule.id not in alive:
            continue
        db.add(
            DataRuleRun(
                rule_id=rule.id,
                reason=reason,
                state=SKIPPED,
                message=SLOW_NOTE if rule.id in slow else LATE_NOTE,
                started_at=now,
                finished_at=now,
            )
        )
    db.commit()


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
    slow: set[uuid.UUID] = set()
    if wanted:
        picked = db.get(DataRule, uuid.UUID(str(wanted)))
        rules = [picked] if picked is not None and picked.is_active else []
    else:
        rules, slow = _order(db, _active_rules(db))
    deadline = clock() + JOB_SECONDS
    outcomes: list[Outcome] = []
    skipped: list[DataRule] = []
    slow_spent = 0.0
    letters = Letters()
    for index, rule in enumerate(rules):
        rule_id = rule.id
        # 작업의 시간이 다 갔거나, 시간을 넘기던 규칙(맨 뒤에 선다)이 이번 밤 몫을 다 썼으면
        # 다음 밤에 — 둘 다 한 번 서면 뒤의 규칙도 모두 그렇다.
        if clock() > deadline or (rule_id in slow and slow_spent >= SLOW_SECONDS):
            skipped.append(rule)
            continue
        if progress is not None:
            progress("데이터 규칙 확인", index, len(rules))
        # 돌기 직전에 다시 읽는다 — 목록은 작업을 시작할 때 읽은 것이다. 그사이 지운 규칙은
        # 없고, 비활성화한 규칙은 위반이 지워져 있다(세면 위반 전부가 「새 위반」 이 된다).
        current = db.get(DataRule, rule_id, populate_existing=True)
        if current is None or not current.is_active:
            continue
        began = clock()
        outcome = check_one(db, current, reason, letters)
        if rule_id in slow:
            slow_spent += clock() - began
        if outcome is not None:
            outcomes.append(outcome)
    if progress is not None:
        progress("데이터 규칙 확인", len(rules) - len(skipped), len(rules))
    _mark_skipped(db, skipped, slow, reason)
    states: dict[str, int] = {}
    for one in outcomes:
        states[one.state] = states.get(one.state, 0) + 1
    if skipped:
        log.warning(
            "데이터 규칙 확인이 %d개를 다음으로 미뤘습니다(작업 %d분 · 시간을 넘기던 규칙 "
            "%d분 상한)",
            len(skipped),
            JOB_SECONDS // 60,
            SLOW_SECONDS // 60,
        )
    return {
        "rules": len(outcomes),
        "states": states,
        "skipped": len(skipped),
        # 규칙 하나의 작업(저장 직후 · 「지금 확인」)은 그 규칙의 부서로 들어가 그 부서
        # 구성원이 모두 결과를 본다 — 밤의 새 위반 수(누구의 눈도 아닌 셈)를 실으면 자기
        # 수와의 차이로 못 보는 것을 센다. 알린 사람 수도 같다: 전부를 보는 사람이 알림을
        # 받았으면 「나는 못 보는 새 위반이 섰다」 가 된다. 수는 규칙 화면이 보는 사람의
        # 눈으로 낸다(ADR 0120 §5). 밤 확인(규칙 전부)의 작업은 시스템 관리자만 본다.
        "new": None if wanted else sum(len(one.added) for one in outcomes),
        "notified": None if wanted else len(letters.people),
    }


def _shape(rule: DataRule) -> tuple[Any, ...]:
    """센 것이 그 규칙의 것인지 가르는 값 — 하나라도 바뀌면 그 셈은 버린다(`_relock`)."""
    return (rule.is_active, rule.conditions, rule.workspace_id, rule.rebaseline)


def _relock(db: Session, rule_id: uuid.UUID) -> Any:
    """센 뒤 **적기 직전에** 규칙을 잠가 다시 읽는다 — (`_shape` 의 값들, 고친 때), 지워졌으면
    None. 잠금(`FOR NO KEY UPDATE`)은 이 규칙의 결과를 커밋할 때까지 쥔다: 그사이의 수정 ·
    비활성화 · 삭제는 커밋 뒤로 줄을 서고, 먼저 끝난 수정은 여기서 보인다.

    세는 질의는 5분까지 걸린다. 그동안 규칙을 지우면 위반 · 확인 기록을 적다가 FK 로 작업
    전체가 실패했고, 비활성화하면(위반을 지우고 기준선 표시) 위반 전부를 「새 위반」 으로
    알리고 꺼진 규칙에 위반을 다시 적었다(2026-12-19 점검). 조건을 수정했으면 옛 조건으로 센
    위반을 적었다. 버린 셈은 다른 확인이 맡는다 — 수정 · 다시 활성화는 저장 직후의 확인을 넣고,
    부서 통폐합은 다음 확인이 기준선이다."""
    return db.execute(
        select(
            DataRule.is_active,
            DataRule.conditions,
            DataRule.workspace_id,
            DataRule.rebaseline,
            DataRule.updated_at,
        )
        .where(DataRule.id == rule_id)
        .with_for_update(key_share=True)
    ).one_or_none()


def check_one(
    db: Session, rule: DataRule, reason: str, letters: Letters | None = None
) -> Outcome | None:
    """규칙 하나를 끝까지 — 세고 · 위반을 덮고 · 새 위반을 알리고(`letters`) · 한 줄 적고 ·
    커밋한다(한 트랜잭션). 세는 사이 규칙이 지워졌거나 · 비활성화됐거나 · 조건 · 범위가
    바뀌었으면 아무것도 적지 않고 None 이다(`_relock`)."""
    rule_id = rule.id
    counted = _shape(rule)
    stamp = rule.updated_at
    rule_type = db.get(ObjectType, rule.type_id)
    started = datetime.now(UTC)
    began = time.monotonic()
    # 지난 시도 — 「깨짐」 이 이어지나를 본다. 차례가 오지 않은 밤은 시도가 아니다.
    previous = db.scalar(
        select(DataRuleRun)
        .where(DataRuleRun.rule_id == rule.id, DataRuleRun.state != SKIPPED)
        .order_by(DataRuleRun.started_at.desc())
        .limit(1)
    )
    # 끝까지 센 마지막 확인 — 「시간 넘음」 · 「깨짐」 뒤에도 지난 수를 말한다.
    previous_ok = db.scalar(
        select(DataRuleRun)
        .where(DataRuleRun.rule_id == rule.id, DataRuleRun.state == "ok")
        .order_by(DataRuleRun.started_at.desc())
        .limit(1)
    )
    previous_total = None if previous_ok is None else int(previous_ok.total or 0)
    baseline = rule.rebaseline or previous_total is None
    # 지난 확인이 적어 두는 상한을 넘었으면 적어 둔 것은 최근 수정된 `HITS_MAX` 개뿐이다 —
    # 이번에 처음 적히는 위반이 새로 선 것인지, 적어 두지 않았던 옛 위반인지 모른다. 그런
    # 위반의 처음 본 때는 지난 확인이다(오늘로 적으면 오래된 위반이 「새로」 로 읽힌다).
    # 기준선은 아니다 — 적어 둔 것이 지난 확인의 것이 아니거나(조건 수정 · 다시 활성화) 없다.
    partial = False
    seen_at = started
    if (
        not baseline
        and previous_ok is not None
        and int(previous_ok.total or 0) > services.HITS_MAX
    ):
        partial, seen_at = True, previous_ok.started_at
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
        if readguard.stopped():
            # 작업 취소가 도는 질의를 끊었다(`stop_midway`) — 시간 넘음이 아니다. 적지 않고
            # 올려 보낸다(워커가 롤백하고 「취소됨」 으로 끝낸다).
            raise
        if querycap.cancelled(caught):
            state, message = (
                "time",
                f"{CHECK_SECONDS // 60}분 안에 끝나지 않았습니다 — 조건을 좁히세요(이어진 "
                "것 너머의 걸음을 줄이거나, 그 타입에서 먼저 좁히는 조건을 추가합니다).",
            )
        else:
            log.exception("데이터 규칙 확인 실패: %s", rule_id)
            state, message = "error", "확인하지 못했습니다 — 서버 로그를 확인하세요."
    except Exception:  # 규칙 하나의 실패가 나머지를 막지 않는다
        if readguard.stopped():
            raise
        log.exception("데이터 규칙 확인 실패: %s", rule_id)
        state, message = "error", "확인하지 못했습니다 — 서버 로그를 확인하세요."

    fresh = _relock(db, rule_id)
    if fresh is None or tuple(fresh)[:4] != counted:
        db.commit()  # 잠금을 놓는다 — 적은 것은 없다
        log.info("데이터 규칙 %s 이 세는 사이 바뀌어 셈을 버립니다", rule_id)
        return None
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
                        {"rule_id": rule.id, "object_id": one, "first_seen_at": seen_at}
                        for one in part
                    ]
                )
                .on_conflict_do_nothing()
            )
        # 넘었다가 상한 아래로 내려온 확인은 다시 세는 기준선이다 — 「새로」 를 세지 않고
        # 알리지 않는다. 이번부터 적어 둔 것이 전부라 다음 확인부터 새로 선 위반을 가린다.
        # 전에는 적어 두지 않았던 옛 위반이 모두 「새 위반」 으로 알려졌다(2026-12-19 점검).
        # 다만 기준선 표시(`baseline`)는 세우지 않고 새로 · 풀림을 비워 말로만 남긴다 — 표시는
        # 규칙 쪽 기준선(처음 · 조건 수정 · 다시 활성화 · 통폐합)의 것이다. 밤의 전체 수에 따라
        # 서는 표시는 전부를 보지 않는 사람에게도 나가 「전체 수가 상한을 넘었다가 내려왔다」
        # 를 알려 준다(그 사람에게는 말도 비운다 — `services.run_out`).
        rebased = baseline or (partial and not over)
        if partial and not over:
            run_row.message = (
                f"지난 확인의 위반이 {services.HITS_MAX:,}건을 넘어 모두 적어 두지 "
                "못했습니다 — 이번 확인을 기준선으로 다시 셉니다."
            )
        run_row.total = total
        run_row.new = None if (rebased or over) else len(added)
        # 풀림도 다 적어 둔 것끼리만 셀 수 있다.
        run_row.gone = None if (over or partial) else len(gone)
        # 기준선을 세는 사이 규칙의 줄이 고쳐졌으면 기준선 표시를 그대로 둔다 — 다음 확인도
        # 기준선이다. 부서 통폐합이 이 부서의 객체를 옮겼을 수 있다(`services.workspace_moved`
        # 가 표시를 세우는데 이미 서 있어 위의 비교로는 안 보인다) — 이 기준선은 옮기기 전의
        # 객체로 센 것일 수 있다. 이름 · 근거 수정이었으면 기준선을 한 번 더 셀 뿐이다.
        rule.rebaseline = bool(counted[3]) and fresh.updated_at != stamp
        outcome.total = total
        if not rebased:
            if over:
                outcome.over_grew = previous_total is not None and total > previous_total
            else:
                outcome.added = added
        if letters is not None and (outcome.added or outcome.over_grew):
            _send(db, letters, outcome, run_row)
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


def _lines(db: Session, one: Outcome) -> list[tuple[uuid.UUID, str, bool]]:
    """그 규칙의 새 위반을 받는 사람마다 한 줄 — (사람, 줄, 한꺼번에 늘었나). 받는 사람의
    눈으로 다시 걸러 0건이면 그 사람은 빠진다."""
    if one.rule_type is None or not (one.added or one.over_grew):
        return []
    out: list[tuple[uuid.UUID, str, bool]] = []
    watchers = list(
        db.scalars(
            select(User)
            .join(DataRuleWatch, DataRuleWatch.user_id == User.id)
            .where(DataRuleWatch.rule_id == one.rule.id)
        )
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
            before = one.previous_total or 0
        else:
            seen = services.recheck(db, user, one.rule, one.rule_type, one.added)
            if not seen:
                continue
            count, _, _ = services.violations(db, user, one.rule, one.rule_type, one.total)
            new_count = len(seen)
            text_line = f"「{one.rule.name}」 {new_count:,}건(모두 {count or 0:,}건)"
            # 「지난 수」 도 받는 사람의 수로 — 밤의 지난 수는 그 사람이 못 보는 객체까지
            # 센 것이라, 그것과 견주면 「한꺼번에 늘었습니다」 가 붙나로 못 보는 수의
            # 문턱을 알게 된다. 그 사람의 지난 수는 지금 수에서 새로 선 것을 뺀 것(풀린
            # 것은 다시 셀 수 없어 뺀다).
            before = (
                one.previous_total or 0
                if sees_everything(user)
                else max((count or 0) - new_count, 0)
            )
        out.append((user.id, text_line, new_count >= SURGE_MIN and new_count >= before))
    return out


def _letter(lines: list[str], surge: bool) -> tuple[str, str]:
    """한 통의 (제목, 본문) — 규칙마다 한 줄, 한꺼번에 는 줄이 있으면 살필 곳을 덧붙인다."""
    body = "\n".join(lines)
    if surge:
        body += (
            "\n한꺼번에 늘었습니다 — 원천 동기화가 멈췄거나 정의가 바뀌었는지 먼저 확인하세요."
        )
    first = lines[0].split("」", 1)[0] + "」"
    more = f" 외 {len(lines) - 1}개" if len(lines) > 1 else ""
    return f"데이터 규칙 새 위반 — {first}{more}"[:200], body


@dataclass(frozen=True)
class _Letter:
    id: uuid.UUID
    lines: list[str]
    surge: bool


class Letters:
    """받는 사람마다 **이 작업의 한 통** — 규칙 하나를 확인할 때마다 그 규칙의 줄을 더해, 그
    규칙의 위반과 **같은 트랜잭션에서** 쓰거나 고친다(`check_one`).

    전에는 모든 규칙을 센 뒤에 한꺼번에 보냈다. 위반은 규칙마다 커밋하므로 그사이 작업이 끊기면
    (취소 · 배포로 워커 재시작 — 재시작이면 처음부터 다시 돈다) 이미 적은 새 위반이 다음
    확인에서 「아는 위반」 이 되어 영영 알리지 않았다(2026-12-19 점검). 이제 끊겨도 그때까지
    적은 것은 이미 알렸고, 다시 돈 작업은 새 한 통을 쓴다.

    받는 사람이 이미 읽었거나 지운 한 통은 고치지 않고 그 뒤의 줄로 새 한 통을 쓴다 — 읽은
    알림에 줄을 더하면 그 줄은 아무도 못 본다."""

    def __init__(self) -> None:
        self._held: dict[uuid.UUID, _Letter] = {}
        self.people: set[uuid.UUID] = set()
        """이 작업이 한 줄이라도 알린 사람."""

    def add(self, db: Session, one: Outcome) -> None:
        """그 규칙의 줄을 받는 사람마다의 한 통에 더한다. 커밋하지 않는다 — 실패하면 부르는
        쪽이 세이브포인트째 되돌리고, 여기의 기억(`_held`)은 끝까지 쓴 뒤에만 바꾼다."""
        staged: dict[uuid.UUID, _Letter] = {}
        for user_id, line, surge in _lines(db, one):
            held = staged.get(user_id) or self._held.get(user_id)
            if held is not None:
                grown = _Letter(held.id, [*held.lines, line], held.surge or surge)
                title, body = _letter(grown.lines, grown.surge)
                revised = db.execute(
                    update(Notification)
                    .where(Notification.id == held.id, Notification.read_at.is_(None))
                    .values(title=title, body=body)
                    .execution_options(synchronize_session=False)
                )
                if extensions.rows_changed(revised):
                    staged[user_id] = grown
                    continue
            title, body = _letter([line], surge)
            row = notifications.notify(
                db,
                user_id=user_id,
                kind=notifications.DATA_RULE_VIOLATION,
                title=title,
                body=body,
                link="/quality#data-rules",
            )
            db.flush()  # 다음 규칙이 고칠 한 통의 id
            staged[user_id] = _Letter(row.id, [line], surge)
        self._held.update(staged)
        self.people.update(staged)


def _send(db: Session, letters: Letters, outcome: Outcome, run_row: DataRuleRun) -> None:
    """새 위반 알림을 그 규칙의 위반과 같은 트랜잭션에 — 알림 하나 못 쓴 것으로 위반 · 확인
    기록과 남은 규칙을 버리지 않는다(세이브포인트째 되돌리고 기록에 적는다). 작업 취소는 그대로
    올려 보낸다."""
    try:
        with db.begin_nested():
            letters.add(db, outcome)
    except Exception:
        if readguard.stopped():
            raise
        log.exception("데이터 규칙의 새 위반을 알리지 못했습니다: %s", outcome.rule.id)
        run_row.message = "새 위반을 알리지 못했습니다 — 서버 로그를 확인하세요."
