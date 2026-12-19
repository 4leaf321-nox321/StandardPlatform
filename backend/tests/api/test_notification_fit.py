"""알림 칸에 맞추기 — **넘친 한 통이 그 일까지 되돌리지 않는다.**

알림 제목은 200자, 링크는 300자 칸이다. 객체 이름 · 글 제목 · 행동 이름은 저마다 200자까지라
말을 붙이면 칸을 넘고, 거르기 값을 다 실은 분석 링크(긴 한글 기준 값)는 300자를 넘는다. 넘친 한
통은 DB 가 거절하고 그러면 같은 트랜잭션의 일 — 댓글 작성 · 행동 미리 보기 · 지표의 훑기 — 과
함께 모은 다른 알림까지 사라졌다(2026-12-19 점검). 그래서 알림을 저장하는 한 곳
(`notifications.notify`)이 맞춘다:

- 제목은 넘치면 **가운데를** 「…」 로 줄인다 — 우리말 제목은 끝이 무슨 일인지 말한다.
- 링크는 **자르지 않는다**(잘린 주소는 깨진다) — 같은 화면의 주소로, 그것도 넘치면 링크 없이.
  눈여겨볼 것의 알림은 그 전에 결론 하나의 분석 링크를 「눈여겨볼 것」 탭으로 갈음한다.
- 「이름 — 무슨 일」 제목(지켜보기 · 관계)은 이름을 먼저 줄인다(`titled`).

그래도 알림 한 통을 못 만들면, 눈여겨볼 것의 훑기는 결론을 저장하고 실패를 한 줄로 남긴다
(알림은 세이브포인트 안에서 만든다).

여기는 맞추는 규칙과 행동 · 눈여겨볼 것 · 시스템 관리자 알림을 본다 — 게시판 댓글은
`test_board.py`, 지켜보기는 `test_watches.py` 에 있다.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job
from app.modules.metrics import insights
from app.modules.metrics.models import MetricDef, MetricInsight
from app.modules.notifications import services as notifications
from app.modules.notifications.models import Notification
from tests.api.conftest import Signed, notifications_of
from tests.api.test_insights import _mine as _insights_of
from tests.api.test_insights import _scan as _insight_scan
from tests.api.test_insights import _setup as _insight_setup
from tests.api.test_metrics import _define as _define_metric
from tests.api.test_object_actions import (
    ACTION_KIND,
    _define,
    _discontinue,
    _parts,
    _replaced_by,
    _run,
    tidy,
)
from tests.api.test_ontology import _make_object, _make_property, _make_type

_ = tidy


def test_제목은_넘치면_가운데를_줄이고_링크는_자르지_않는다() -> None:
    short = "가입이 승인되었습니다"
    assert notifications.fit_title(short) == short
    exact = "가" * notifications.TITLE_MAX
    assert notifications.fit_title(exact) == exact

    long = "홍길동 님이 「" + "나" * 250 + "」 에 댓글을 작성했습니다"
    fitted = notifications.fit_title(long)
    assert len(fitted) == notifications.TITLE_MAX
    assert fitted.startswith("홍길동 님이 「나") and fitted.endswith(
        "나」 에 댓글을 작성했습니다"
    )
    assert "…" in fitted

    assert notifications.fit_link(None) is None
    near = "/o/part/" + "x" * (notifications.LINK_MAX - len("/o/part/"))
    assert notifications.fit_link(near) == near
    # 거르기 값을 다 실은 분석 링크 — 같은 화면의 주소로.
    analysis = "/metrics/svc_rate?tab=analysis&d.symptom=" + "%EB%94%94" * 40
    assert notifications.fit_link(analysis) == "/metrics/svc_rate"
    # 주소 자체가 넘치면 링크 없이(잘린 주소보다 낫다).
    assert notifications.fit_link("/o/" + "y" * 400) is None


def test_이름_무슨_일_제목은_이름을_먼저_줄인다() -> None:
    assert notifications.titled("볼트", "값이 수정됐습니다") == "볼트 — 값이 수정됐습니다"
    name = "회" * 195
    title = notifications.titled(name, "값이 수정됐습니다")
    assert len(title) == notifications.TITLE_MAX
    assert title.startswith("회" * 150) and title.endswith("회… — 값이 수정됐습니다")
    # 무슨 일까지 길면(행동 이름도 200자까지) 이름은 조금만 남기고 칸에 맞춘다.
    both = notifications.titled(name, "「" + "행" * 200 + "」 실행")
    assert len(both) == notifications.TITLE_MAX
    assert both.startswith("회" * (notifications.NAME_MIN - 1) + "… — 「행")
    assert both.endswith("행」 실행")


def test_이름이_긴_객체에서도_행동의_알림_효과가_미리_보기와_실행을_막지_않는다(
    client: TestClient, admin: Signed, manager: Signed, tidy: None
) -> None:
    """객체 이름(190자 남짓의 조항 문장)과 행동 이름을 붙인 알림 제목이 200자를 넘어, 그
    객체에서는 행동 미리 보기부터 500 이었다 — AI 의 실행도 같았다."""
    slug = _parts(client, admin)
    relation = _replaced_by(client, admin, slug)
    _define(client, admin, _discontinue(slug, relation))
    name = "제12조(검사 기준) " + "가" * 180
    old = _make_object(client, manager, slug, label=name, properties={"stage": "양산"})
    new = _make_object(client, manager, slug, label="BT-3000", properties={"stage": "개발"})
    before = len(notifications_of(client, admin, ACTION_KIND))

    seen = _run(
        client, manager, old["id"], "discontinue", {"successor": new["id"]}, preview=True
    )
    assert seen.status_code == 200, seen.text
    assert seen.json()["notified"] == 1
    ran = _run(client, manager, old["id"], "discontinue", {"successor": new["id"]})
    assert ran.status_code == 200, ran.text
    assert ran.json()["notified"] == 1

    sent = notifications_of(client, admin, ACTION_KIND)
    assert len(sent) == before + 1
    told = sent[0]["title"]
    assert len(told) == notifications.TITLE_MAX
    assert told.startswith("제12조(검사 기준) 가") and told.endswith("가 — 「단종 처리」 실행")
    assert sent[0]["link"] == f"/o/{slug}/{old['id']}"


def test_결론_하나의_분석_링크가_길어도_알림_받기가_훑기를_되돌리지_않는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """새 결론이 하나면 알림이 그 분석으로 여는데, 긴 한글 기준 값으로 거른 결론은 링크가
    300자를 넘었다 — 훑기와 같은 트랜잭션이라 결론 · 훑은 시각까지 되돌아가고, 다음 훑기도
    같은 자리에서 또 실패했다. 이제 링크는 결론이 둘 이상일 때와 같은 「눈여겨볼 것」 탭으로
    갈음하고(물음표 앞만 남기면 화면은 「표」 탭을 연다) 훑기는 커밋된다."""
    case = _make_type(client, admin, label="불량 접수", usage="log")
    _make_property(client, admin, case, key="received", label="접수일", data_type="date")
    made = _define_metric(
        client,
        admin,
        source=case,
        spec={
            "measure": "count",
            "time": {"address": "properties.received", "grain": "month"},
        },
        label="월별 불량 접수",
        recompute=False,
    )
    watched = client.put(
        f"/api/insights/metrics/{made['slug']}/watch",
        json={"on": True},
        headers=member.headers,
    )
    assert watched.status_code == 200, watched.text
    metric = db.scalars(select(MetricDef).where(MetricDef.slug == made["slug"])).one()
    fresh = MetricInsight(
        metric_id=metric.id,
        key=uuid.uuid4().hex,
        kind="change",
        recipe="changes",
        values={
            "by": "model",
            "d.symptom_detail": "디스플레이 하단 터치 불량 및 잔상 발생 후 화면 꺼짐 반복 "
            "현상",
            "window": "12",
        },
        title="2026-10 급증",
        score=1.0,
    )
    assert len(insights.link_of(metric.slug, fresh)) > notifications.LINK_MAX
    before = len(notifications_of(client, member, notifications.METRIC_INSIGHT))

    assert insights.notify_watchers(db, metric, [fresh]) == 1
    db.commit()  # 훑기는 이 커밋에 결론 · 훑은 시각을 함께 싣는다
    got = notifications_of(client, member, notifications.METRIC_INSIGHT)
    assert len(got) == before + 1
    assert got[0]["link"] == f"/metrics/{metric.slug}?tab=insights"
    assert got[0]["title"].endswith(": 새로 1건")


def test_알림을_만들지_못해도_훑기의_결론은_저장된다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """알림 받기의 알림은 훑기와 같은 트랜잭션이었다 — 알림 한 통을 DB 가 거절하면 결론 · 훑은
    시각까지 되돌아가 아무에게도 안 보였고, 다음 훑기도 같은 자리에서 또 실패했다. 이제 알림은
    세이브포인트 안에서 만들고, 실패는 로그와 작업 결과의 한 줄로 남긴 채 훑기는 저장한다."""
    _, slug = _insight_setup(client, admin)
    watched = client.put(
        f"/api/insights/metrics/{slug}/watch", json={"on": True}, headers=member.headers
    )
    assert watched.status_code == 200, watched.text

    def refused(
        session: Session,
        *,
        user_id: uuid.UUID,
        kind: str,
        title: str,
        body: str | None = None,
        link: str | None = None,
    ) -> Notification:
        # 칸에 맞추지 않은 한 통 — DB 가 거절한다(제목 칸 200자).
        row = Notification(user_id=user_id, kind=kind, title="가" * 300, body=body, link=link)
        session.add(row)
        return row

    monkeypatch.setattr(notifications, "notify", refused)
    _insight_scan(client, admin, slug)

    assert _insights_of(client, admin, slug), "결론이 저장돼야 한다"
    db.expire_all()
    metric = db.scalars(select(MetricDef).where(MetricDef.slug == slug)).one()
    assert metric.insights_scanned_at is not None
    job = db.scalars(
        select(Job)
        .where(Job.kind == insights.JOB_KIND, Job.params["slug"].astext == slug)
        .order_by(Job.created_at.desc())
    ).first()
    assert job is not None and job.status == "done", job and (job.status, job.error)
    assert job.result is not None and job.result["notified"] == 0
    assert any(one.startswith("알림 받기:") for one in job.result["failed"]), job.result
    db.rollback()
    assert notifications_of(client, member, notifications.METRIC_INSIGHT) == []


def test_이름이_긴_웹훅의_알림도_같은_알림이면_한_번만_간다(
    db: Session, admin: Signed
) -> None:
    """「같은 알림」 은 저장된 제목 · 링크로 견준다 — 칸에 맞춰 줄인 제목과 원래 제목을
    견주면 한 번도 같지 않아, 받는 쪽이 죽은 동안 1분마다 다시 쌓인다."""
    title = f"웹훅 「{'수' * 200}」 보내기를 포기했습니다"
    link = f"/admin/webhooks?hook={uuid.uuid4()}"
    kind = notifications.WEBHOOK_FAILED
    try:
        assert notifications.notify_system_admins_once(db, kind=kind, title=title, link=link)
        db.commit()
        stored = notifications.fit_title(title)
        sent = db.scalar(
            select(func.count()).select_from(Notification).where(Notification.link == link)
        )
        assert sent and sent >= 1
        assert set(
            db.scalars(select(Notification.title).where(Notification.link == link))
        ) == {stored}
        assert not notifications.notify_system_admins_once(
            db, kind=kind, title=title, link=link
        )
    finally:
        db.rollback()
        db.execute(delete(Notification).where(Notification.link == link))
        db.commit()
