"""알림 · 웹훅 전송 기록의 보관 — 기간이 지난 것만, 덩어리로 지운다(2026-12-05 점검).

둘 다 지우는 주기가 없어 쌓이기만 했다. 알림은 지켜보기 · 작업 끝 · 경보가 사람마다 날마다
쌓이고, 웹훅 전송 기록은 본문(payload)을 통째로 든 줄이 이벤트마다 쌓인다. 워커가 한 시간마다
지운다(`app/worker.py` 의 정리) — 읽은 알림 90일 · 안 읽은 알림 180일, 보낸 전송 30일 · 포기한
전송 90일, **보낼 것(`pending`)은 그대로.** 0 이면 지우지 않는다.
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.notifications import services as notifications
from app.modules.notifications.models import Notification
from app.modules.webhooks import services as webhooks
from app.modules.webhooks.models import Webhook, WebhookDelivery
from app.modules.workspaces.models import Workspace
from tests.api.conftest import _make_user


def _person(db: Session) -> User:
    workspace = Workspace(slug=f"keep-{uuid.uuid4().hex[:8]}", name="보관 시험")
    db.add(workspace)
    db.commit()
    return _make_user(db, workspace, label="keeper", is_system_admin=False, role="member")


def _note(db: Session, user: User, *, days_ago: float, read: bool) -> uuid.UUID:
    at = datetime.now(UTC) - timedelta(days=days_ago)
    row = Notification(
        user_id=user.id,
        kind=notifications.JOB_DONE,
        title=f"보관 {days_ago}일 {'읽음' if read else '안 읽음'}",
        created_at=at,
        read_at=at + timedelta(hours=1) if read else None,
    )
    db.add(row)
    db.flush()
    return row.id


def _left(db: Session, user: User) -> set[uuid.UUID]:
    db.expire_all()
    return set(db.scalars(select(Notification.id).where(Notification.user_id == user.id)))


def test_알림은_읽은_것은_90일_안_읽은_것은_180일이_지나면_지운다(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "notification_read_retention_days", 90)
    monkeypatch.setattr(get_settings(), "notification_unread_retention_days", 180)
    user = _person(db)
    read_old = _note(db, user, days_ago=100, read=True)
    read_recent = _note(db, user, days_ago=10, read=True)
    unread_mid = _note(db, user, days_ago=100, read=False)  # 안 읽은 것은 더 오래 둔다
    unread_old = _note(db, user, days_ago=200, read=False)
    db.commit()

    assert notifications.purge_old(db) >= 2
    left = _left(db, user)
    assert left == {read_recent, unread_mid}
    assert read_old not in left and unread_old not in left


def test_알림_보관이_0_이면_지우지_않는다(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "notification_read_retention_days", 0)
    monkeypatch.setattr(get_settings(), "notification_unread_retention_days", 0)
    user = _person(db)
    kept = {
        _note(db, user, days_ago=4000, read=True),
        _note(db, user, days_ago=4000, read=False),
    }
    db.commit()
    notifications.purge_old(db)
    assert _left(db, user) == kept


def test_알림은_덩어리로_지운다(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """한 문장으로 몇 달 치를 지우면 그동안 종(읽지 않은 수)을 묻는 요청이 기다린다 —
    덩어리마다 커밋하고, 한 차례의 덩어리 수를 넘는 것은 다음 차례가 이어 지운다."""
    monkeypatch.setattr(notifications, "PURGE_BATCH", 2)
    monkeypatch.setattr(notifications, "PURGE_MAX_BATCHES", 2)
    monkeypatch.setattr(get_settings(), "notification_read_retention_days", 90)
    monkeypatch.setattr(get_settings(), "notification_unread_retention_days", 0)
    # 앞선 시험이 남긴 오래된 읽은 알림을 먼저 비운다 — 덩어리 수를 내 줄로만 센다.
    while notifications.purge_old(db):
        pass
    user = _person(db)
    for _ in range(5):
        _note(db, user, days_ago=120, read=True)
    db.commit()

    assert notifications.purge_old(db) == 4  # 두 줄씩 두 덩어리
    assert len(_left(db, user)) == 1
    assert notifications.purge_old(db) == 1  # 다음 차례가 나머지를
    assert _left(db, user) == set()


def _hook(db: Session) -> Webhook:
    hook = Webhook(
        name=f"보관-{uuid.uuid4().hex[:6]}", url="http://127.0.0.1:9/hook", events=["*"]
    )
    db.add(hook)
    db.commit()
    return hook


def _delivery(
    db: Session,
    hook: Webhook,
    *,
    status: str,
    created_days_ago: float,
    delivered_days_ago: float | None = None,
) -> uuid.UUID:
    now = datetime.now(UTC)
    row = WebhookDelivery(
        webhook_id=hook.id,
        event="object.update",
        payload={"big": "x" * 100},
        status=status,
        created_at=now - timedelta(days=created_days_ago),
        delivered_at=(
            now - timedelta(days=delivered_days_ago)
            if delivered_days_ago is not None
            else None
        ),
    )
    db.add(row)
    db.flush()
    return row.id


def test_웹훅_전송_기록은_보낸_것_30일_포기한_것_90일_보낼_것은_그대로(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_delivery_ok_retention_days", 30)
    monkeypatch.setattr(get_settings(), "webhook_delivery_failed_retention_days", 90)
    hook = _hook(db)
    ok_old = _delivery(db, hook, status="ok", created_days_ago=40, delivered_days_ago=40)
    # 오래된 전송을 어제 「다시 보내기」 로 보냈다 — 보낸 때로 재므로 남는다.
    ok_resent = _delivery(db, hook, status="ok", created_days_ago=40, delivered_days_ago=1)
    ok_recent = _delivery(db, hook, status="ok", created_days_ago=5, delivered_days_ago=5)
    failed_old = _delivery(db, hook, status="failed", created_days_ago=100)
    failed_mid = _delivery(db, hook, status="failed", created_days_ago=40)
    pending_old = _delivery(db, hook, status="pending", created_days_ago=400)
    db.commit()

    assert webhooks.purge_old_deliveries(db) >= 2
    db.expire_all()
    left = set(
        db.scalars(select(WebhookDelivery.id).where(WebhookDelivery.webhook_id == hook.id))
    )
    assert left == {ok_resent, ok_recent, failed_mid, pending_old}
    assert ok_old not in left and failed_old not in left


def test_웹훅_보관이_0_이면_지우지_않는다(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_delivery_ok_retention_days", 0)
    monkeypatch.setattr(get_settings(), "webhook_delivery_failed_retention_days", 0)
    hook = _hook(db)
    kept = {
        _delivery(db, hook, status="ok", created_days_ago=4000, delivered_days_ago=4000),
        _delivery(db, hook, status="failed", created_days_ago=4000),
    }
    db.commit()
    webhooks.purge_old_deliveries(db)
    db.expire_all()
    left = set(
        db.scalars(select(WebhookDelivery.id).where(WebhookDelivery.webhook_id == hook.id))
    )
    assert left == kept


def test_워커의_정리가_알림과_웹훅_전송_기록도_지운다(monkeypatch: pytest.MonkeyPatch) -> None:
    """정리 함수를 만들어 두고 워커의 정리 목록에 안 올리면 아무것도 안 지운다 — 그 사실은 표가
    커진 날에야 드러난다."""
    from app import worker as worker_module
    from app.modules.audit import retention
    from app.modules.jobs import services as job_services
    from app.modules.objects import idempotency
    from app.modules.server import performance

    called: list[str] = []

    def recorder(name: str) -> Any:
        def run(_db: Any) -> int:
            called.append(name)
            return 0

        return run

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: contextlib.nullcontext(None))
    for module, names in (
        (
            job_services,
            (
                "purge_expired_files",
                "purge_old_jobs",
                "purge_old_tombstones",
                "purge_old_undo_journals",
            ),
        ),
        (performance, ("purge_old_timings",)),
        (retention, ("purge_old_access_logs",)),
        (notifications, ("purge_old",)),
        (webhooks, ("purge_old_deliveries",)),
        (idempotency, ("purge",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, recorder(name))
    worker_module.Worker()._purge()
    assert "purge_old" in called
    assert "purge_old_deliveries" in called
    assert "purge" in called  # 멱등 키(ADR 0107)
