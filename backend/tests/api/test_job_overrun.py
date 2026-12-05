"""예상보다 오래 실행 중인 작업 — 박동은 살아 있는데 끝나지 않는다(2026-12-05 점검).

`recover_stale` 은 박동이 멎은 작업만 거둔다 — 살아 있는 워커가 쥔 것은 일부러 안 빼앗는다.
그래서 잠금을 기다리며 멈춘 질의 · 끝나지 않는 외부 읽기는 화면에서 영영 「진행 중」 이었다.
이제 종류마다 예상 최대 소요(`kinds.max_seconds_of`)가 있고, 그것을 넘긴 작업은 워커가 시스템
관리자에게 **작업마다 한 번** 알린다 — 죽이지는 않는다. 서버 화면의 「쌓인 것」 에도 수가 선다.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.jobs import kinds
from app.modules.jobs import services as job_services
from app.modules.jobs.models import Job
from app.modules.notifications import services as notifications
from app.modules.notifications.models import Notification
from tests.api.conftest import Signed


@pytest.fixture
def running(db: Session) -> Iterator[list[uuid.UUID]]:
    """이 시험이 심은 「도는」 작업들 — 끝에 반드시 끝낸 것으로 돌린다. 시험 DB 를 스위트가
    함께 쓰므로, 남겨 두면 뒤의 시험에서 `recover_stale` 이 되살려 남의 워커가 돌린다."""
    made: list[uuid.UUID] = []
    yield made
    if made:
        db.rollback()
        db.execute(
            update(Job)
            .where(Job.id.in_(made))
            .values(status="cancelled", finished_at=datetime.now(UTC))
        )
        db.commit()


def _running(db: Session, made: list[uuid.UUID], kind: str, *, started: datetime) -> uuid.UUID:
    row = Job(
        kind=kind,
        status="running",
        params={},
        worker_id=f"overrun-test:{uuid.uuid4().hex[:6]}",
        attempts=1,
        started_at=started,
        # 박동은 살아 있다 — 「멎은 작업 복구」 가 거둘 것이 아니다.
        heartbeat_at=datetime.now(UTC),
        progress={"stage": "적용", "done": 10, "total": 100},
    )
    db.add(row)
    db.commit()
    made.append(row.id)
    return row.id


def _overrun_notes(db: Session, job_id: uuid.UUID) -> list[Notification]:
    db.expire_all()
    return list(
        db.scalars(
            select(Notification).where(
                Notification.kind == notifications.JOB_OVERRUN,
                Notification.link == f"/jobs?job={job_id}",
            )
        )
    )


def test_종류마다_예상_최대_소요가_있고_갈래의_기본을_따른다() -> None:
    def of(name: str) -> int:
        spec = kinds.get(name)
        assert spec is not None, name
        return kinds.max_seconds_of(spec)

    # 다시 안 돌리는 큰 계산 · 파일 · 타이머 · 나머지 — 갈래의 기본.
    assert of("graph_map_full") == kinds.MAX_SECONDS_HEAVY
    assert of("graph_calc") == kinds.MAX_SECONDS_HEAVY
    assert of("objects_import") == kinds.MAX_SECONDS_FILE
    assert of("metric_insights") == kinds.MAX_SECONDS_SYSTEM
    assert of("objects_export") == kinds.MAX_SECONDS_DEFAULT
    # 적은 값이 갈래보다 앞선다 — 스스로 2분 · 10분에서 끊는 웹훅 보내기 · 별칭 후보 셈.
    assert of("webhook_dispatch") == 30 * 60
    assert of("alias_suggest") == 3600
    # 모든 종류에 값이 있다(0 이면 알림이 매번 선다).
    assert all(kinds.max_seconds_of(one) > 0 for one in kinds.all_kinds())


def test_예상보다_오래_도는_작업은_시스템_관리자에게_작업마다_한_번_알린다(
    db: Session, admin: Signed, running: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "job_overrun_factor", 1.0)
    now = datetime.now(UTC)
    late = _running(db, running, "webhook_dispatch", started=now - timedelta(hours=2))
    fine = _running(db, running, "graph_map_full", started=now - timedelta(hours=2))

    found = {one.job_id: one for one in job_services.overruns(db, now=now)}
    assert late in found and fine not in found  # 지도는 열두 시간까지 정상이다
    assert found[late].limit == 30 * 60
    assert found[late].stage == "적용"

    assert job_services.notify_overruns(db, now=now) >= 1
    notes = _overrun_notes(db, late)
    assert notes, "시스템 관리자에게 알림이 안 갔다"
    assert "예상보다 오래" in notes[0].title
    assert "웹훅 보내기" in notes[0].title
    assert notes[0].body is not None and "JOB_OVERRUN_FACTOR" in notes[0].body
    assert _overrun_notes(db, fine) == []
    first = len(notes)

    # 다음 차례 · 이틀 뒤에도 다시 안 알린다 — 작업마다 한 번(같은 말은 20시간마다가 아니다).
    job_services.notify_overruns(db, now=now + timedelta(minutes=10))
    job_services.notify_overruns(db, now=now + timedelta(days=2))
    assert len(_overrun_notes(db, late)) == first
    # 작업은 그대로 돈다 — 죽이지 않는다.
    db.expire_all()
    job = db.get(Job, late)
    assert job is not None and job.status == "running" and not job.cancel_requested


def test_배율이_0_이면_알리지_않고_배율만큼_문턱이_는다(
    db: Session, admin: Signed, running: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    job_id = _running(db, running, "webhook_dispatch", started=now - timedelta(hours=1))

    monkeypatch.setattr(get_settings(), "job_overrun_factor", 0.0)
    assert job_id not in {one.job_id for one in job_services.overruns(db, now=now)}
    job_services.notify_overruns(db, now=now)
    assert _overrun_notes(db, job_id) == []

    # 30분의 세 배는 90분 — 한 시간째는 아직이다.
    monkeypatch.setattr(get_settings(), "job_overrun_factor", 3.0)
    assert job_id not in {one.job_id for one in job_services.overruns(db, now=now)}
    assert job_id in {
        one.job_id for one in job_services.overruns(db, now=now + timedelta(hours=1))
    }


def test_서버_화면의_쌓인_것에_오래_실행_중인_작업_수가_선다(
    client: TestClient, db: Session, admin: Signed, running: list[uuid.UUID]
) -> None:
    def count() -> int:
        got = client.get("/api/server/status", headers=admin.headers)
        assert got.status_code == 200, got.text
        rows = {one["label"]: one["count"] for one in got.json()["counts"]}
        assert "예상보다 오래 실행 중인 작업" in rows, rows
        return int(rows["예상보다 오래 실행 중인 작업"])

    before = count()
    _running(db, running, "webhook_dispatch", started=datetime.now(UTC) - timedelta(hours=3))
    assert count() == before + 1


def test_워커의_살림살이가_오래_도는_작업을_본다(monkeypatch: pytest.MonkeyPatch) -> None:
    """알리는 함수를 만들어 두고 워커의 차례에 안 올리면 아무도 안 부른다."""
    from app import worker as worker_module

    called: list[Any] = []

    def noticed(db: Any, **_kw: Any) -> int:
        called.append(db)
        return 0

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(job_services, "notify_overruns", noticed)
    worker = worker_module.Worker()
    step = next((one for one in worker.steps if one.key == "overrun"), None)
    assert step is not None, [one.key for one in worker.steps]
    assert step.every <= 3600
    worker._run_step(step, step.every + 1.0)
    assert called == [None]
