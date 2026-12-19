"""알림을 만드는 **한 곳.**

도메인 코드가 Notification 을 직접 add 하지 않는다. 라우트마다 손으로 만들면
어떤 알림은 링크를 빼먹고, 그러면 사람은 그것을 보고 나서 무엇을 해야 할지
스스로 찾아야 한다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.notifications.models import Notification
from app.shared import extensions

#: 알림의 종류. 화면이 아이콘을 고르는 근거이자, **나중에 사람이 끄고 켤 단위**다.
#: 도메인이 자기 종류를 여기 옆에 더한다 — 자유 문자열로 두면 같은 뜻의 값이
#: 두 이름으로 갈리고, 그때 "이 알림 끄기" 를 만들 수가 없다.
ACCOUNT_APPROVED = "account.approved"
ACCOUNT_REJECTED = "account.rejected"
ACCOUNT_TOKEN_REVOKED = "account.token_revoked"
"""시스템 관리자가 내 액세스 토큰을 폐기했다. **연동 담당자는 그 토큰의 주인이다** — 알리지
않으면 연동이 401 을 받기 시작한 까닭을 토큰 · 서버 · 네트워크에서 차례로 찾는다."""
DATASOURCE_FAILED = "datasource.failed"
"""외부 소스에서 읽어 오는 일이 **처음으로** 실패했다. 타이머가 5분마다 도니까 매번
알리면 하루에 288개가 쌓이고, 그러면 사람은 이 종류를 통째로 안 읽게 된다."""
DATASOURCE_RECOVERED = "datasource.recovered"
"""다시 된다. **복구도 알린다** — 안 알리면 사람은 실패 알림 하나를 들고 「아직도
안 되나」 를 손으로 확인하러 간다."""
OBJECT_CHANGED = "object.changed"
"""지켜보는 객체가 바뀌었다. **내가 한 일은 나에게 안 온다** — 자기 행동을 돌려받으면
그 종은 곧 잡음이 되고, 잡음이 된 종은 진짜 하나가 울려도 안 읽힌다."""
JOB_DONE = "job.done"
"""내가 시킨 작업이 끝났다. **짧게 끝난 것은 안 알린다** — 그때 사람은 아직 그 화면을 보고
있었고, 본 것을 한 번 더 말하면 그 종은 잡음이 된다."""
JOB_FAILED = "job.failed"
"""내가 시킨 작업이 실패했다. 같은 이유로 짧게 끝난 것은 안 알린다 — 그 오류는 화면에 떴다."""
WEBHOOK_FAILED = "webhook.failed"
"""보내기를 세 번 다 실패해 포기했다. 받는 쪽이 조용히 못 받고 있는 상태다. 받는 쪽이 죽어
있으면 밀린 전송이 1분마다 하나씩 포기하므로 **웹훅 하나에 `NOTICE_EVERY` 안에 한 번만** 알린다
— 건마다 알리던 때는 시스템 관리자마다 1분에 하나씩 쌓였다(2026-11-28 점검)."""
METRIC_ALERT = "metric.alert"
"""내 경보에 새 결과가 나왔다(ADR 0016). **처음 보는 결론만** — 순차 검정의 「나쁨」 은 한 번
서면 계속 서 있어서, 그것을 계산마다 알리면 같은 알림이 날마다 온다."""
METRIC_ALERT_FAILED = "metric.alert.failed"
"""내 경보를 돌리지 못했다(지표 정의가 바뀌어 기준이 사라졌다 등). 처음 한 번만 — 다시 되면
조용히 돌아온다."""
METRIC_SAVED_ANALYSIS_BROKEN = "metric.saved_analysis.broken"
"""지표 정의가 바뀌어 내 저장한 분석의 인자가 안 맞게 됐다(기준이 사라짐 · 그 분석이 이제 안
됨, ADR 0118). 정의를 고친 그때 한 번만 — 다시 맞게 되면 조용히 돌아온다."""
METRIC_INSIGHT = "metric.insight"
"""알림 받기를 켠 지표의 훑기에서 새 눈여겨볼 것이 섰다(ADR 0109). **훑기 한 번에 한 통** —
지표를 처음 훑거나 원천이 크게 바뀐 날은 수십 건이 한 번에 서서, 결론마다 보내면 그 종은 곧
잡음이 된다. 판정 유보로 선 결론은 세지 않는다(풀리면 그때 온다)."""
#: 데이터 규칙에 새 위반이 섰다 — 「알림 받기」 를 선택한 사람에게, 확인 한 번에 한 통
#: (ADR 0120).
DATA_RULE_VIOLATION = "data_rule.violation"
#: 데이터 규칙을 확인하지 못했다(없는 칸 등) — 만든 사람에게 한 번.
DATA_RULE_BROKEN = "data_rule.broken"
#: 행동의 알림 효과(ADR 0121 2단계) — 행동을 정한 사람이 고른 받는 사람에게, 그 객체를 볼
#: 수 있을 때만. 그 객체를 지켜보는 사람은 이것 대신 알림 받기의 「「…」 실행」 을 받는다.
OBJECT_ACTION = "object.action"
BOARD_COMMENT = "board.comment"
"""내 게시글에 남이 댓글을 작성했다(ADR 0033). 내가 단 댓글은 안 알린다."""
FILES_CLEANUP_HALTED = "files.cleanup_halted"
"""첨부 저장소의 자동 정리가 저장소 대부분을 지우려 해 멈췄다(`files/gc.halt`) — 다른 DB 의
저장소를 보고 있을 수 있다. 사람이 정리할 때까지 차례마다 멈추므로 **하루에 한 번만** 알린다.
로그에만 남기면 고아가 쌓이는 것도, 저장소가 남의 것인 것도 아무도 모른다."""
WORKER_STEP_FAILED = "worker.step_failed"
"""작업 워커의 살림살이 한 가지(멎은 작업 되살리기 · 오래된 기록 정리 · 웹훅 다시 넣기 등)가
계속 실패한다. 워커는 그 일만 미루고 작업은 계속 돌린다 — 로그에만 남기면 정리가 몇 주째 멎은
것을 디스크가 찬 날 안다. 같은 일이면 **`NOTICE_EVERY` 안에 한 번만.**"""
GRAPH_AUTO_PAUSED = "graph.auto_paused"
"""지식 그래프의 자동 계산(지도 · 밤 그래프 계산)이 지난 작업의 실패로 멈췄다(ADR 0049). 사람이
다시 누를 때까지 안 돌므로, 알리지 않으면 지도가 몇 주째 그대로인 것을 아무도 모른다. 워커가
멈추는 사이 끊긴 작업(재시작 · 갱신)은 실패로 안 센다. 종류마다 **`NOTICE_EVERY` 안에 한
번만.**"""

JOB_OVERRUN = "job.overrun"
"""도는 작업이 그 종류의 예상 최대 시간(`jobs.kinds.max_seconds_of`)을 넘겼다 — 박동은 살아
있어 「멎은 작업 복구」 가 안 거둔다. 시스템 관리자에게 **작업마다 한 번만**(`every=None`).
작업은 죽이지 않는다 — 큰 설치에서는 정말 오래 걸리는 것일 수 있고, 판단은 사람의 몫이다."""

NOTICE_EVERY = timedelta(hours=20)
"""같은 일을 되풀이해 알리지 않는 간격 — 멈춘 상태가 사람이 고칠 때까지 차례마다 다시 서므로,
하루에 한 번쯤이면 잊지 않게 하면서 종을 잡음으로 만들지 않는다(`files/gc.HALT_NOTICE_EVERY` 와
같은 생각)."""

#: 알림 칸의 길이(`Notification.title` · `link`). 넘친 한 통은 DB 가 거절하고, 그러면
#: 같은 트랜잭션의 일과 함께 모은 다른 알림까지 사라진다 — 객체 이름 · 글 제목 · 행동
#: 이름은 저마다 200자까지라 말을 붙이면 칸을 넘는다(2026-12-19 점검: 긴 제목 글의 댓글 ·
#: 이름이 긴 객체의 행동 미리 보기가 500, 한 커밋의 지켜보기 알림이 모두 사라짐, 긴 한글
#: 거르기 값의 분석 링크로 지표의 훑기가 거듭 실패). 그래서 저장하는 이 한 곳에서
#: 맞춘다(`fit_title` · `fit_link`).
TITLE_MAX = 200
LINK_MAX = 300
#: 넘친 제목을 줄일 때 끝에서 남기는 글자 수 — 우리말 제목은 끝(「…에 댓글을
#: 작성했습니다」 · 「「단종 처리」 실행」 · 「새로 3건」)이 무슨 일인지 말하므로
#: 가운데(이름 · 글 제목)를 줄인다.
TITLE_TAIL = 50
#: 「이름 — 무슨 일」 제목에서 이름과 무슨 일 사이(`titled`).
TITLE_SEP = " — "
#: `titled` 가 이름을 줄여도 남기는 글자 수 — 무슨 일까지 길 때(행동 이름도 200자까지).
NAME_MIN = 20


def fit_title(title: str) -> str:
    """제목을 칸(`TITLE_MAX`)에 맞춘다 — 넘치면 **가운데를** 「…」 로 줄인다. 앞은 누가 ·
    무엇이, 끝은 무슨 일인지 말한다."""
    if len(title) <= TITLE_MAX:
        return title
    head = TITLE_MAX - 1 - TITLE_TAIL
    return f"{title[:head]}…{title[-TITLE_TAIL:]}"


def fit_link(link: str | None) -> str | None:
    """링크를 칸(`LINK_MAX`)에 맞춘다 — **자르지 않는다**(잘린 주소는 깨지거나 다른 것을 연다).
    넘치면 같은 화면의 주소(물음표 앞)로, 그것도 넘치면 링크 없이."""
    if link is None or len(link) <= LINK_MAX:
        return link
    page = link.split("?", 1)[0].split("#", 1)[0]
    return page if page and len(page) <= LINK_MAX else None


def titled(name: str, what: str) -> str:
    """「이름 — 무슨 일」 제목 — 넘치면 **이름을 먼저 줄여** 무슨 일이 남게 한다(지켜보기 ·
    관계 알림). 무슨 일까지 길면 이름은 `NAME_MIN` 자까지만 줄이고 나머지는 `fit_title` 이
    맞춘다."""
    title = f"{name}{TITLE_SEP}{what}"
    if len(title) <= TITLE_MAX:
        return title
    room = max(TITLE_MAX - len(TITLE_SEP) - len(what), NAME_MIN)
    if len(name) > room:
        name = f"{name[: room - 1]}…"
    return fit_title(f"{name}{TITLE_SEP}{what}")


def notify(
    db: Session,
    *,
    user_id: uuid.UUID,
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
) -> Notification:
    """알림 하나. **부르는 쪽이 커밋한다** — 그 변경과 같은 트랜잭션에 있어야
    "알림은 갔는데 변경은 롤백된" 상태가 안 생긴다. 제목 · 링크는 칸에 맞춘다(`fit_title` ·
    `fit_link`) — 넘친 한 통이 그 트랜잭션의 일까지 되돌리지 않게."""
    row = Notification(
        user_id=user_id,
        kind=kind,
        title=fit_title(title),
        body=body,
        link=fit_link(link),
    )
    db.add(row)
    return row


def notify_system_admins(
    db: Session,
    *,
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
) -> int:
    """설치 전체가 걸린 일(동기화·웹훅이 멎은 것)을 **고칠 수 있는 사람들에게.**

    부서 관리자에게 보내지 않는 이유: 데이터 소스와 웹훅 화면은 시스템 관리자만
    연다. 못 여는 사람에게 알리면 그 알림은 읽고 나서 할 일이 없는 알림이 되고,
    그런 것이 몇 번 오면 종 자체를 안 보게 된다.
    """
    admins = list(
        db.scalars(
            select(User.id).where(
                User.is_system_admin.is_(True),
                User.status == "active",
                User.deleted_at.is_(None),
            )
        )
    )
    for user_id in admins:
        notify(db, user_id=user_id, kind=kind, title=title, body=body, link=link)
    return len(admins)


def notify_system_admins_once(
    db: Session,
    *,
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    now: datetime | None = None,
    every: timedelta | None = NOTICE_EVERY,
) -> bool:
    """`notify_system_admins` 와 같되 **같은 알림(종류 · 제목 · 링크)이 `every` 안에 이미
    갔으면 안 보낸다.** 보냈으면 참. 부르는 쪽이 커밋한다. `every` 가 None 이면 **한 번 간
    알림은 다시 안 보낸다**(작업마다 한 번 — 오래 도는 작업, 링크에 작업 id).

    멈춘 상태(받는 쪽이 죽은 웹훅 · 계속 실패하는 정리 · 실패로 멈춘 자동 계산)는 사람이 고칠
    때까지 차례마다 다시 선다 — 그때마다 알리면 1분에 하나씩 쌓이고, 사람은 그 종류를 통째로
    지운다. 무엇이 「같은 알림」 인지는 부르는 쪽이 제목 · 링크로 정한다(웹훅은 링크에 웹훅 id
    를 싣는다 — 이름은 겹칠 수 있다). 시각은 DB 에 남은 알림으로 본다 — 워커를 다시 띄워도, 두
    서버의 워커가 함께 봐도 한 번이다. 견주는 것은 **칸에 맞춘** 제목 · 링크다 — 저장된
    그대로와 견줘야 이름이 긴 웹훅의 알림도 한 번이다."""
    title, link = fit_title(title), fit_link(link)
    same = [
        Notification.kind == kind,
        Notification.title == title,
        Notification.link.is_not_distinct_from(link),
    ]
    if every is not None:
        same.append(Notification.created_at >= (now or datetime.now(UTC)) - every)
    recent = db.scalar(select(Notification.id).where(*same).limit(1))
    if recent is not None:
        return False
    notify_system_admins(db, kind=kind, title=title, body=body, link=link)
    return True


def unread_count(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )


#: 한 번에 지우는 줄 수와 한 차례의 덩어리 수 — 접근 로그 · 요청 시간 기록과 같다
#: (`audit/retention.PURGE_BATCH`). 큰 표의 긴 DELETE 하나는 그동안 종(읽지 않은 수)을 묻는
#: 요청을 붙잡고 복제를 밀리게 한다. 남은 것은 다음 차례(한 시간 뒤)가 이어 지운다.
PURGE_BATCH = 50_000
PURGE_MAX_BATCHES = 20


def purge_old(db: Session, *, now: datetime | None = None) -> int:
    """보관 기간이 지난 알림을 지운다 — 읽은 것(`notification_read_retention_days`, 기본
    90일)과 안 읽은 것(`notification_unread_retention_days`, 기본 180일)을 따로, 만든 때로
    잰다. 워커가 한 시간마다 부른다(`app/worker.py` 의 정리). 지운 줄 수.

    지우는 주기가 없어 쌓이기만 했다(2026-12-05 점검) — 지켜보기 · 작업 끝 · 경보 알림이
    사람마다 날마다 쌓이고, 종을 열 때마다 읽는 표가 그만큼 커진다."""
    settings = get_settings()
    at = now or datetime.now(UTC)
    gone = 0
    for days, state in (
        (settings.notification_read_retention_days, Notification.read_at.is_not(None)),
        (settings.notification_unread_retention_days, Notification.read_at.is_(None)),
    ):
        if days <= 0:
            continue
        cut = at - timedelta(days=days)
        for _ in range(PURGE_MAX_BATCHES):
            chunk = (
                select(Notification.id)
                .where(state, Notification.created_at < cut)
                .limit(PURGE_BATCH)
                .scalar_subquery()
            )
            removed = extensions.rows_changed(
                db.execute(
                    delete(Notification)
                    .where(Notification.id.in_(chunk))
                    .execution_options(synchronize_session=False)
                )
            )
            db.commit()
            gone += removed
            if removed < PURGE_BATCH:
                break
    return gone
