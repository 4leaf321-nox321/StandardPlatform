"""웹훅 보내기 — **기록을 먼저 남기고, 보내는 것은 워커가.**

`shared/events.py` 가 커밋 뒤에 `on_events` 를 부른다. 여기서는 (1) 어느 웹훅이 이
이벤트를 원하는지 골라 (2) 보낼 기록(`webhook_deliveries`, pending)을 **먼저 표에 남기고**
(3) 보내는 **작업**(`webhook_dispatch`)을 넣는다. 표에 먼저 남기는 이유: 앱이 그 순간
죽어도 다음 기동에 pending 이 남아 있고, 다시 보낼 수 있다. 세 번 실패하면 `failed` 로 두고
사람이 화면에서 다시 보낸다.

**요청을 처리하는 스레드에서 밖으로 HTTP 를 쏘지 않는다.** 받는 쪽이 느리면 저장이 느려
보이고, 그 이유는 화면 어디에도 안 뜬다.

## 왜 스레드에서 워커로 옮겼나 (2026-09-21)

전에는 앱 프로세스 안의 데몬 스레드가 보내고 `threading.Timer` 로 재시도했다. 새는 것은
없었지만 셋이 아쉬웠다: ① 앱을 재시작하면 보내던 것과 재시도 타이머가 함께 사라진다
(다음 이벤트가 올 때까지 밀린 것이 안 나간다) ② uvicorn 워커 넷이 각자 스레드를 띄우고
자문 잠금으로 셋이 물러난다 ③ 「지금 뭐가 도는가」 가 웹훅 화면에만 있다. 작업으로 옮기면
셋 다 풀린다 — 재시도는 표에 남고, 집는 것은 워커 하나고, 「작업」 화면에 함께 선다.

시험은 `dispatcher.sync = True` 와 `dispatcher.transport` 로 워커 없이·소켓 없이 본다.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import Select, delete, func, literal, or_, select, tuple_
from sqlalchemy.orm import Session, defer

from app.config import get_settings
from app.database import SessionLocal
from app.modules.accounts.models import User
from app.modules.jobs import services as job_services
from app.modules.notifications import services as notifications
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.modules.webhooks.models import Webhook, WebhookDelivery
from app.shared import events, extensions, singleton

logger = logging.getLogger(__name__)

#: 작업 종류 — 워커가 이 이름으로 집는다.
DISPATCH_KIND = "webhook_dispatch"
MAX_ATTEMPTS = 3
TIMEOUT_SECONDS = 10.0
#: 실패한 뒤 다시 보내기까지. 받는 쪽이 잠깐 죽은 것이 대부분이라 길게 기다린다.
#: **워커가 이 간격으로 남은 pending 을 보고 작업을 다시 넣는다** — 전에는 프로세스 안의
#: 타이머였고, 그래서 재시작하면 사라졌다. 보내는 쪽도 이 간격을 지킨다(`_cooling`) — 새
#: 이벤트가 작업을 깨울 때마다 실패한 것을 곧바로 다시 보내면 세 번을 몇 초 안에 다 쓰고
#: 포기했다(2026-10-08).
RETRY_AFTER_SECONDS = 60.0
#: 화면에 보여 주는 최근 기록 수.
RECENT = 50
#: **한 바퀴에서 같은 웹훅이 잇달아 이만큼 실패하면 그 웹훅의 나머지는 이번 바퀴에 안 보낸다**
#: (pending 그대로 — 시도 횟수도 안 쓴다). 받는 쪽이 죽어 있으면(주소가 막혀 응답이 없으면) 한
#: 건이 `TIMEOUT_SECONDS` 를 다 쓰고, 하루 1,000건이면 워커 하나가 몇 시간을 그 기다림에 썼다 —
#: 그동안 다른 작업은 줄을 섰다(2026-11-28 점검). 바퀴를 시작할 때 이미 실패하던 웹훅은 **한
#: 건만 떠 본다**(`PROBE_FAILURES`) — 1분마다 도는 바퀴가 그때마다 세 건씩 기다리지 않게.
BREAKER_FAILURES = 3
PROBE_FAILURES = 1
#: 보내기 한 바퀴의 시간 상한(초). 넘으면 남은 것은 pending 그대로 두고 끝낸다 — 다음
#: 바퀴(워커가 `RETRY_AFTER_SECONDS` 마다 다시 넣는다)가 이어 보낸다. 웹훅이 여럿 느려도 워커를
#: 이 이상 안 쥔다.
RUN_BUDGET_SECONDS = 120.0
#: 보낼 것을 읽는 한 쪽의 크기 — 쌓인 pending 을 한 번에 다 읽지 않고, 보낼 차례인 것만 만든
#: 차례로 이만큼씩 이어 읽는다(`Dispatcher._due`).
PAGE_SIZE = 500
#: 진행을 적는 간격(초) — 건마다 적으면 빠른 받는 쪽 1,000건이 진행 쓰기 1,000번이다.
PROGRESS_EVERY = 2.0

Progress = Callable[[str, int, int], None]


def wants(
    hook: Webhook, action: str, type_slug: str | None, core_slugs: set[str] | None = None
) -> bool:
    """이 웹훅이 이 이벤트를 원하나 — 패턴과 타입으로.

    `core_slugs` 는 「지금 바깥에 연 타입」 이다. 코어만 받는 웹훅은 **목록이 아니라 그
    규칙**을 저장하므로, 코어를 새로 열면 설정을 안 고쳐도 따라간다.
    """
    if not hook.is_active:
        return False
    if not any(fnmatch.fnmatchcase(action, pattern) for pattern in hook.events or []):
        return False
    # 타입을 정해 뒀으면 그 타입의 객체 이벤트만. 객체가 아닌 이벤트(정의 변경)는 타입이
    # 없으므로 통과한다 — 타입 거르기는 객체에만 뜻이 있다.
    if hook.core_types_only and type_slug is not None:
        return type_slug in (core_slugs or set())
    return not (hook.type_slugs and type_slug is not None and type_slug not in hook.type_slugs)


def core_slugs(db: Session) -> set[str]:
    """지금 바깥에 연 타입들. **이벤트 한 묶음에 한 번만 읽는다.**"""
    from app.modules.ontology.models import ObjectType

    return set(
        db.scalars(
            select(ObjectType.slug).where(
                ObjectType.core.is_(True), ObjectType.is_active.is_(True)
            )
        )
    )


def _type_slug_of(db: Session, one: events.ChangeEvent) -> str | None:
    """객체 이벤트면 그 객체의 타입 — 타입으로 거르는 근거. 관계·링크면 출발 객체의 타입."""
    object_id: uuid.UUID | None = None
    if one.target_table == "objects":
        object_id = one.target_id
    elif one.target_table in ("object_relations", "object_links"):
        raw = one.changes.get("src")
        try:
            object_id = uuid.UUID(str(raw)) if raw else None
        except ValueError:
            object_id = None
    if object_id is None:
        # 작업의 요약 한 건(`jobs/services._summary_event`)은 대상 객체가 없다 — 그 작업의
        # 타입을 실어 보낸다. 없으면 타입을 정한 웹훅 · 코어만 받는 웹훅에 아무 타입의 일괄
        # 입력이나 다 갔다.
        named = one.changes.get("type_slug")
        return str(named) if named else None
    row = db.execute(
        select(ObjectType.slug)
        .join(ObjectInstance, ObjectInstance.type_id == ObjectType.id)
        .where(ObjectInstance.id == object_id)
    ).first()
    return str(row[0]) if row else None


def payload_of(one: events.ChangeEvent, type_slug: str | None) -> dict[str, Any]:
    return {
        "event": one.action,
        "at": (one.at or datetime.now(UTC)).isoformat(),
        "actor": {
            "label": one.actor_label,
            "client": one.actor_client,
            "token": one.actor_token,
        },
        "target": {
            "table": one.target_table,
            "id": str(one.target_id) if one.target_id else None,
            "label": one.target_label,
            "type_slug": type_slug,
        },
        "workspace_id": str(one.workspace_id) if one.workspace_id else None,
        "changes": one.changes,
        "reason": one.reason,
        "request_id": one.request_id,
    }


def on_events(staged: list[events.ChangeEvent]) -> None:
    """커밋 뒤에 불린다. 보낼 기록을 남기고 스레드를 깨운다."""
    with SessionLocal() as db:
        hooks = list(db.scalars(select(Webhook).where(Webhook.is_active.is_(True))))
        if not hooks:
            return
        # 코어 목록은 **한 묶음에 한 번만** 읽는다 — 이벤트마다 읽으면 한 번의 저장이
        # 질의 수십 개가 된다.
        opened = core_slugs(db) if any(hook.core_types_only for hook in hooks) else set()
        made = 0
        for one in staged:
            type_slug = _type_slug_of(db, one)
            for hook in hooks:
                if not wants(hook, one.action, type_slug, opened):
                    continue
                db.add(
                    WebhookDelivery(
                        webhook_id=hook.id,
                        event=one.action,
                        payload=payload_of(one, type_slug),
                    )
                )
                made += 1
        if made:
            db.commit()
    if made:
        dispatcher.kick()


def pending_count(db: Session) -> int:
    """아직 보내야 할 것 — 워커가 이것을 보고 작업을 다시 넣는다.

    **꺼 둔 웹훅의 것은 안 센다** — 그것은 다시 켤 때까지 기다리는 것이다. 세면 워커가 할 일
    없는 보내기 작업을 1분마다 한 줄씩 영영 넣는다.
    """
    return int(
        db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .join(Webhook, Webhook.id == WebhookDelivery.webhook_id)
            .where(
                WebhookDelivery.status == "pending",
                WebhookDelivery.attempts < MAX_ATTEMPTS,
                Webhook.is_active.is_(True),
            )
        )
        or 0
    )


def enqueue_dispatch(db: Session) -> None:
    """보내는 작업을 넣는다 — **이미 기다리는 것이 있으면 안 넣는다.**

    이벤트 하나에 작업 하나씩 넣으면 백 건을 고친 날 작업이 백 줄이 되고, 그 백 줄은 전부
    같은 일(보낼 것 전부 보내기)을 한다. 한 줄이면 족하다.
    """
    if job_services.pending_for(db, DISPATCH_KIND) is not None:
        return
    job_services.enqueue(db, kind=DISPATCH_KIND, params={}, user=None, workspace_id=None)
    db.commit()


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _cooling(hook: Webhook, now: datetime) -> bool:
    """이 웹훅의 **재시도를 아직 미루나** — 마지막 전송이 실패했고 `RETRY_AFTER_SECONDS` 가
    안 지났으면.

    전송마다의 마지막 시도 시각 칸은 없다(`webhook_deliveries` 에는 보낸 시각뿐이다). 대신
    웹훅의 마지막 결과(`last_status` · `last_at`)로 판단한다 — 같은 받는 쪽이 방금 실패했으면
    밀린 재시도도 대개 실패하고, 그 실패가 시도 하나를 또 쓴다. 이렇게 두면 한 전송의 실패한
    시도 사이는 늘 이 간격 이상이다(그 사이 같은 받는 쪽이 성공했으면 곧장 다시 간다 — 받는
    쪽이 살아 있다는 뜻이다).
    """
    if hook.last_status != "failed" or hook.last_at is None:
        return False
    return (now - hook.last_at).total_seconds() < RETRY_AFTER_SECONDS


@dataclass
class SendResult:
    ok: bool
    code: int | None
    error: str | None


class Dispatcher:
    """pending 을 보낸다. 부르는 것은 워커(`jobs/kinds.py` 의 `webhook_dispatch`)이고,
    시험에서는 `sync` 로 그 자리에서."""

    def __init__(self) -> None:
        self.sync = False
        self.transport: httpx.BaseTransport | None = None
        self.clock: Callable[[], float] = time.monotonic
        """시간 상한(`RUN_BUDGET_SECONDS`)을 재는 시계 — 시험이 바꿔 끼운다."""

    def kick(self) -> None:
        """보낼 것이 생겼다 — **작업을 넣기만 한다.** 보내는 것은 워커다.

        시험(`sync`)에서는 그 자리에서 보낸다 — 워커 프로세스가 없기 때문이다.
        """
        if self.sync:
            self.deliver_pending()
            return
        with SessionLocal() as db:
            enqueue_dispatch(db)

    def send(self, hook: Webhook, delivery: WebhookDelivery) -> SendResult:
        body = json.dumps(
            {"id": str(delivery.id), **delivery.payload}, ensure_ascii=False, default=str
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Event": delivery.event,
            "X-Delivery-Id": str(delivery.id),
            "User-Agent": "standard-platform-webhook",
        }
        if hook.secret:
            headers["X-Signature-256"] = sign(hook.secret, body)
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self.transport) as client:
                response = client.post(hook.url, content=body, headers=headers)
        except httpx.HTTPError as caught:
            return SendResult(ok=False, code=None, error=str(caught)[:500])
        if 200 <= response.status_code < 300:
            return SendResult(ok=True, code=response.status_code, error=None)
        return SendResult(
            ok=False, code=response.status_code, error=response.text[:500] or None
        )

    def deliver_pending(self, progress: Progress | None = None) -> int:
        """pending 을 전부 한 번씩. **아직 남은(실패해서 다시 보낼 · 이번에 미룬) 수**를
        돌려준다.

        `progress` 가 있으면 보낸 수를 적는다(작업 화면 — `webhook_dispatch`). 그것이 취소를
        알리면 (`Cancelled`) 거기서 멈춘다 — 보낸 것은 건마다 이미 커밋됐다."""
        left = 0
        # **두 서버가 같은 pending 을 집지 않게** — 발송은 한 연결만 한다. 작업이 한 줄뿐이라
        # 워커 둘이 동시에 집는 일은 없지만, 손으로 부르는 길(시험 · sync)이 있어 잠금은
        # 남긴다. 못 잡은 쪽은 물러나되 남은 것이 있다고 보고한다.
        with singleton.held("webhook-dispatch") as db:
            if db is None:
                return 1
            left = self._deliver(db, progress)
        return left

    def _deliver(self, db: Session, progress: Progress | None = None) -> int:
        """pending 을 한 번씩 — 단, 넷은 이번 바퀴에 안 보낸다(pending 그대로, 시도도 안 쓴다).

        - **꺼 둔 웹훅의 것.** 끄면 새 이벤트를 안 쌓는데(`wants`), 이미 쌓인 것은 그대로
          나갔다 — 「사용 안 함」 이 반만 듣는 셈이었다(2026-10-08). 지우지도 실패로 두지도
          않는다: 켜 있을 때 생긴 이벤트이고, 다시 켜면 나간다.
        - **식는 중인 웹훅의 재시도**(`_cooling`). 첫 시도 · 사람이 누른 「다시 보내기」 는
          곧장 간다.
        - **이번 바퀴에 잇달아 실패한 웹훅의 나머지**(`BREAKER_FAILURES`, 이미 실패하던 웹훅은
          `PROBE_FAILURES`). 받는 쪽이 죽었으면 나머지도 다 기다리다 실패한다.
        - **시간 상한을 넘긴 뒤의 것**(`RUN_BUDGET_SECONDS`).

        **넷은 읽지도 않는다**(`_due`) — 보낼 차례인 것만 질의로 추려 쪽 단위로 이어 읽고,
        본문은 보낼 때만 읽는다. 예전에는 바퀴마다 pending 전부를 본문째 읽고는 죽은 받는
        쪽에 한 건만 떠 보고 나머지를 남겼다 — 받는 쪽이 주말 이틀 멈추면 쌓인 몇만 건을
        1분마다 다시 읽었고, 쌓일수록 바퀴마다 읽는 양도 함께 커졌다(2026-12-19 점검).
        그래서 남은 수는 바퀴 끝에 센다(`pending_count`).
        """
        gave_up: set[uuid.UUID] = set()
        # 켜 둔 웹훅만 — 꺼 둔 웹훅의 전송은 질의에 안 걸린다.
        hooks = {
            hook.id: hook
            for hook in db.scalars(select(Webhook).where(Webhook.is_active.is_(True)))
        }
        # 바퀴를 시작할 때 한 번 본다 — 한 바퀴 안에서는 예전처럼 다 보낸다.
        started = datetime.now(UTC)
        cooling = {hook.id for hook in hooks.values() if _cooling(hook, started)}
        # 바퀴를 시작할 때 이미 실패하던 웹훅 — 한 건만 떠 본다.
        failing = {hook.id for hook in hooks.values() if hook.last_status == "failed"}
        streak: dict[uuid.UUID, int] = {}
        tripped: set[uuid.UUID] = set()
        total = pending_count(db) if progress is not None else 0
        began = self.clock()
        reported = began
        sent = 0
        over_budget = False
        try:
            for delivery in self._due(db, hooks, cooling, failing, tripped):
                hook = hooks[delivery.webhook_id]
                if hook.id in tripped:
                    continue  # 이 쪽을 보내다 끊겼다 — 다음 쪽부터는 질의에서 빠진다
                if self.clock() - began >= RUN_BUDGET_SECONDS:
                    over_budget = True
                    break
                result = self.send(hook, delivery)
                sent += 1
                gave = False
                now = datetime.now(UTC)
                delivery.attempts += 1
                delivery.response_code = result.code
                delivery.last_error = result.error
                if result.ok:
                    delivery.status = "ok"
                    delivery.delivered_at = now
                    streak.pop(hook.id, None)
                    # 떠 본 것이 됐다 — 받는 쪽이 살아났으니 이 바퀴의 나머지는 보통의
                    # 끊개(3번)로 본다. 계속 1번으로 두면 한 번의 실패로 바퀴를 접었다.
                    failing.discard(hook.id)
                else:
                    streak[hook.id] = streak.get(hook.id, 0) + 1
                    limit = PROBE_FAILURES if hook.id in failing else BREAKER_FAILURES
                    if streak[hook.id] >= limit:
                        tripped.add(hook.id)
                    if delivery.attempts >= MAX_ATTEMPTS:
                        delivery.status = "failed"
                        gave = True
                hook.last_status = "ok" if result.ok else "failed"
                hook.last_at = now
                db.commit()
                if gave:  # 커밋된 포기만 알린다
                    gave_up.add(hook.id)
                if progress is not None and self.clock() - reported >= PROGRESS_EVERY:
                    reported = self.clock()
                    progress("보내기", sent, total)
        except BaseException:
            # 도중에 멈췄다(취소 · DB 오류) — 그래도 **이미 포기로 적힌 것은 알린다.** 예전에는
            # 알리기가 바퀴 끝에만 있어, 취소된 바퀴에서 「failed」 가 된 전송은 아무도 몰랐다
            # (2026-11-28 검토). 지금 건의 쓰다 만 것만 무른다 — 앞의 것은 건마다 커밋됐다.
            db.rollback()
            self._notify_gave_up(db, hooks, gave_up)
            raise
        left = pending_count(db)
        if tripped or over_budget:
            logger.warning(
                "웹훅 보내기를 이번 바퀴에서 미룸 — 잇달아 실패한 웹훅 %d개%s, 남은 %d건은 "
                "다음 바퀴에",
                len(tripped),
                f" · 시간 상한 {RUN_BUDGET_SECONDS:.0f}초를 넘김" if over_budget else "",
                left,
            )
        self._notify_gave_up(db, hooks, gave_up)
        if progress is not None:
            progress("보내기", sent, total)
        return left

    def _due(
        self,
        db: Session,
        hooks: dict[uuid.UUID, Webhook],
        cooling: set[uuid.UUID],
        failing: set[uuid.UUID],
        tripped: set[uuid.UUID],
    ) -> Iterator[WebhookDelivery]:
        """이번 바퀴에 보낼 차례인 전송을 보낼 차례로 — 본문(`payload`)은 안 읽은 채(보낼 때
        `send` 가 그 한 건만 읽는다).

        먼저 이미 실패하던 웹훅마다 가장 오래된 한 건을 집어 떠 본다. 그다음 나머지 웹훅의 것을
        만든 차례(`created_at`, `id`)로 `PAGE_SIZE` 씩 이어 읽는다. 쪽마다 그때의 `tripped` ·
        `failing` 을 다시 보므로, 이번 바퀴에 끊긴 웹훅과 떠 보기가 안 된 웹훅의 것은 다음
        쪽부터 안 읽는다. 앞 쪽에서 실패해 pending 으로 남은 것은 쪽의 경계(keyset)가 막아 같은
        바퀴에 다시 집지 않는다."""

        def ready(hook_ids: Collection[uuid.UUID]) -> Select[Any]:
            query = (
                select(WebhookDelivery)
                .options(defer(WebhookDelivery.payload))
                .where(
                    WebhookDelivery.status == "pending",
                    WebhookDelivery.attempts < MAX_ATTEMPTS,
                    WebhookDelivery.webhook_id.in_(hook_ids),
                )
                .order_by(WebhookDelivery.created_at, WebhookDelivery.id)
            )
            if cooling:
                # 식는 중인 웹훅은 첫 시도만 — 재시도는 `RETRY_AFTER_SECONDS` 가 지난 바퀴에.
                query = query.where(
                    or_(
                        WebhookDelivery.attempts == 0,
                        WebhookDelivery.webhook_id.notin_(cooling),
                    )
                )
            return query

        for hook_id in [one for one in hooks if one in failing]:
            probe = db.scalars(ready([hook_id]).limit(1)).first()
            if probe is not None:
                yield probe
        after: tuple[datetime, uuid.UUID] | None = None
        while True:
            open_ids = [one for one in hooks if one not in tripped and one not in failing]
            if not open_ids:
                return
            query = ready(open_ids)
            if after is not None:
                query = query.where(
                    tuple_(WebhookDelivery.created_at, WebhookDelivery.id)
                    > tuple_(literal(after[0]), literal(after[1]))
                )
            page = list(db.scalars(query.limit(PAGE_SIZE)))
            yield from page
            if len(page) < PAGE_SIZE:
                return
            after = (page[-1].created_at, page[-1].id)

    def _notify_gave_up(
        self, db: Session, hooks: dict[uuid.UUID, Webhook], gave_up: set[uuid.UUID]
    ) -> None:
        """포기한 웹훅을 알린다 — **웹훅 하나에 한 번만**, 이 바퀴 안에서도 바퀴를 건너서도
        (`NOTICE_EVERY`). 받는 쪽이 죽으면 밀린 전송이 1분마다 하나씩 포기하는데, 그때마다
        알리면 시스템 관리자마다 1분에 하나씩 쌓이고 사람은 그것을 통째로 지운다 — 정작 다른
        웹훅의 알림도 함께 지워진다. 알리기가 실패해도 보내기는 실패로 만들지 않는다."""
        if not gave_up:
            return
        try:
            for hook_id in gave_up:
                hook = hooks.get(hook_id)
                if hook is None:
                    continue
                notifications.notify_system_admins_once(
                    db,
                    kind=notifications.WEBHOOK_FAILED,
                    title=f"웹훅 「{hook.name}」 보내기를 포기했습니다",
                    body=f"{MAX_ATTEMPTS}번 다 실패했습니다. 받는 쪽이 지금 받지 못하고 "
                    "있습니다 — 수정한 뒤 웹훅 화면에서 「재발송」 을 클릭하세요. 받는 쪽이 "
                    "계속 받지 못하면 이 알림은 하루에 한 번만 갑니다(실패한 전송 수는 홈의 "
                    "「남은 일」).",
                    link=f"/admin/webhooks?hook={hook.id}",
                )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("웹훅 포기 알림을 남기지 못했습니다")


dispatcher = Dispatcher()


def resend(db: Session, delivery: WebhookDelivery) -> None:
    """사람이 「다시 보내기」 를 눌렀다 — 실패 횟수를 되돌리고 pending 으로."""
    delivery.status = "pending"
    delivery.attempts = 0
    delivery.last_error = None
    db.commit()
    dispatcher.kick()


#: 한 번에 지우는 줄 수와 한 차례의 덩어리 수 — 접근 로그와 같다(`audit/retention`). 전송
#: 기록은 본문(payload)을 통째로 들어 줄이 크다 — 한 문장으로 몇 달 치를 지우면 그동안 WAL 이
#: 쌓이고 복제가 밀린다. 남은 것은 다음 차례(한 시간 뒤)가 이어 지운다.
PURGE_BATCH = 20_000
PURGE_MAX_BATCHES = 20


def purge_old_deliveries(db: Session, *, now: datetime | None = None) -> int:
    """보관 기간이 지난 전송 기록을 지운다 — 보낸 것(`ok`, 기본 30일)과 포기한 것(`failed`,
    기본 90일)을 따로. **보낼 것(`pending`)은 안 지운다** — 받는 쪽이 오래 죽어 있었어도 그것은
    아직 할 일이다. 지운 줄 수. 워커가 한 시간마다 부른다(`app/worker.py` 의 정리).

    잰 때는 보낸 때(없으면 만든 때)다 — 오래된 전송을 「다시 보내기」 로 막 보냈는데 다음
    정리가 그 줄을 지우면, 사람은 방금 누른 결과를 화면에서 못 본다. 지우는 주기가 없어
    본문을 든 줄이 이벤트마다 쌓이기만 했다(2026-12-05 점검)."""
    settings = get_settings()
    at = now or datetime.now(UTC)
    when = func.coalesce(WebhookDelivery.delivered_at, WebhookDelivery.created_at)
    gone = 0
    for status, days in (
        ("ok", settings.webhook_delivery_ok_retention_days),
        ("failed", settings.webhook_delivery_failed_retention_days),
    ):
        if days <= 0:
            continue
        cut = at - timedelta(days=days)
        for _ in range(PURGE_MAX_BATCHES):
            chunk = (
                select(WebhookDelivery.id)
                .where(WebhookDelivery.status == status, when < cut)
                .limit(PURGE_BATCH)
                .scalar_subquery()
            )
            removed = extensions.rows_changed(
                db.execute(
                    delete(WebhookDelivery)
                    .where(WebhookDelivery.id.in_(chunk))
                    .execution_options(synchronize_session=False)
                )
            )
            db.commit()
            gone += removed
            if removed < PURGE_BATCH:
                break
    return gone


def stats(db: Session) -> list[extensions.StatItem]:
    total = db.scalar(select(func.count()).select_from(Webhook)) or 0
    failed = (
        db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(WebhookDelivery.status == "failed")
        )
        or 0
    )
    return [
        extensions.StatItem(label="웹훅", count=int(total)),
        extensions.StatItem(label="웹훅 실패", count=int(failed)),
    ]


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """**포기한 전송이 있으면 홈이 말한다.**

    받는 쪽이 죽으면 이 표에 failed 가 쌓이는데, 웹훅 화면을 여는 사람만 그것을
    본다 — 그리고 잘 가는 동안에는 아무도 그 화면을 안 연다. 그러면 저쪽 시스템은
    몇 주째 못 받고 있고, 그 사실을 양쪽 다 모른다.

    시스템 관리자에게만. 「다시 보내기」 를 그들만 누를 수 있다.
    """
    if not viewer.is_system_admin:
        return []
    failed = (
        db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(WebhookDelivery.status == "failed")
        )
        or 0
    )
    return [
        extensions.MaintenanceItem(
            key="webhook_failed",
            label="보내기를 포기한 웹훅 전송",
            count=int(failed),
            link="/admin/webhooks",
            severity="warning",
        )
    ]
