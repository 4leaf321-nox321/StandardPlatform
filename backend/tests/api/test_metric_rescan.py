"""바뀐 것 없는 계산 뒤에는 경보 · 눈여겨볼 것을 다시 보지 않는다(2026-12-05 점검).

예전에는 바뀐 기간만 세는 계산이 **바뀐 기록 0건**이어도(`Increment(periods=[], changed=0)`) 늘
경보를 다 돌리고 눈여겨볼 것의 훑기(지표마다 600초까지)를 넣었다 — 매시간 도는 지표면 하루
스물네 번. 이제 바뀐 기록이 없고 **닫힌 기간의 선**(`closed_before`)과 **분모 지표의 실행**이
지난 계산과 같을 때만 건너뛴다 — 셀이 그대로여도 기간이 닫히면(날이 바뀌면) 결과가 바뀌고,
비율의 분모가 다시 세어져도 바뀐다.

워터마크(「여기까지 봤다」)를 앞날로 고정해 날짜를 흉내 낸다 — 워터마크 뒤에 고친 기록이 없으니
바뀐 기록은 0건이다(시계 튐과 상관없다).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.coreapi import services as coreapi_services
from app.modules.metrics import services
from tests.api.conftest import Signed, clock_settled
from tests.api.test_metric_incremental import _ids, _own_spec, _patch
from tests.api.test_metrics import _cases_spec, _define, _sales_spec, _world


def _spy(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {"alerts": [], "insights": []}

    def alerts(_db: Session, _metric_id: Any, slug: str) -> dict[str, int]:
        seen["alerts"].append(slug)
        return {"alerts": 1, "new": 0}

    def insights(_db: Session, _metric_id: Any, slug: str) -> bool:
        seen["insights"].append(slug)
        return True

    monkeypatch.setattr(services, "_check_alerts", alerts)
    monkeypatch.setattr(services, "_request_insights", insights)
    return seen


def _at(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """계산의 워터마크를 고정한다 — 닫힌 기간의 선은 그 날짜에서 나온다."""

    def pin(when: datetime) -> None:
        monkeypatch.setattr(coreapi_services, "watermark", lambda _db: when)

    return pin


def _recount(db: Session, slug: str, *, full: bool = False) -> dict[str, Any]:
    db.expire_all()
    out = services.run_recompute(db, [slug], job_id=None, progress=lambda *_a: None, full=full)
    (run,) = out["runs"]
    return dict(run)


def test_바뀐_것도_닫힌_기간도_그대로면_경보와_훑기를_건너뛴다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = _world(client, admin)
    slug = _define(client, admin, source=w["case"], spec=_own_spec(), label="다시 보기")[
        "slug"
    ]
    seen = _spy(monkeypatch)
    pin = _at(monkeypatch)
    day = datetime.now(UTC).replace(hour=1, minute=0, second=0, microsecond=0) + timedelta(
        days=3
    )

    # 앞날의 워터마크 — 닫힌 기간의 선이 지난 계산(오늘)과 달라 다시 본다.
    pin(day)
    first = _recount(db, slug)
    assert first["mode"] == "incremental", first["note"]
    assert first["rescanned"] is True
    assert seen["alerts"] == [slug] and seen["insights"] == [slug]

    # 같은 날 한 시간 뒤 — 바뀐 기록 0건 · 같은 선: 건너뛴다(예전에는 또 돌렸다).
    pin(day + timedelta(hours=1))
    idle = _recount(db, slug)
    assert idle["mode"] == "incremental", idle["note"]
    assert idle["rescanned"] is False
    assert idle["rescan_note"] == services.NO_RESCAN
    assert idle["alerts"] == {"alerts": 0, "new": 0} and idle["insights"] is False
    assert seen["alerts"] == [slug] and seen["insights"] == [slug]

    # 날이 바뀌면 기간이 닫혀 결과가 바뀔 수 있다 — 바뀐 기록이 없어도 다시 본다.
    pin(day + timedelta(days=1))
    assert _recount(db, slug)["rescanned"] is True
    assert seen["alerts"] == [slug, slug] and seen["insights"] == [slug, slug]

    # 전량으로 센 계산은 늘 다시 본다.
    pin(day + timedelta(days=1, hours=2))
    assert _recount(db, slug, full=True)["rescanned"] is True
    assert len(seen["alerts"]) == 3


def test_바뀐_기록이_있으면_다시_본다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = _world(client, admin)
    slug = _define(client, admin, source=w["case"], spec=_own_spec(), label="바뀜")["slug"]
    seen = _spy(monkeypatch)
    _recount(db, slug)  # 같은 날의 바뀐 것 없는 계산 — 선을 오늘로 맞춘다
    before = len(seen["alerts"])

    clock_settled()  # 고치기가 지난 워터마크 뒤에 찍히게(이 PC 의 시계는 뒤로 튄다)
    cases = _ids(w["case"])
    _patch(client, admin, w["case"], cases["건2"], properties={"symptom": "누수"})
    clock_settled()
    step = _recount(db, slug)
    assert step["mode"] == "incremental", step["note"]
    assert step["rescanned"] is True
    assert len(seen["alerts"]) == before + 1


def test_분모_지표가_다시_세어지면_바뀐_것_없는_비율도_다시_본다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """비율의 분모는 다른 지표의 셀이다 — 분자의 기록이 그대로여도 판매 대수가 늘면 인입률이
    바뀐다. 분자의 계산만 보고 건너뛰면 그 변화의 경보가 다음 날까지 안 선다."""
    w = _world(client, admin)
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    cases = _define(
        client, admin, source=w["case"], spec=_cases_spec(sales["slug"]), label="인입률"
    )
    seen = _spy(monkeypatch)
    pin = _at(monkeypatch)
    day = datetime.now(UTC).replace(hour=1, minute=0, second=0, microsecond=0) + timedelta(
        days=3
    )

    pin(day)
    assert _recount(db, cases["slug"])["rescanned"] is True  # 선이 바뀌었다
    pin(day + timedelta(hours=1))
    idle = _recount(db, cases["slug"])
    assert idle["mode"] == "incremental", idle["note"]
    assert idle["rescanned"] is False

    # 분모를 다시 센다(같은 날) — 분자는 그대로지만 다시 본다.
    pin(day + timedelta(hours=2))
    _recount(db, sales["slug"])
    pin(day + timedelta(hours=3))
    again = _recount(db, cases["slug"])
    assert again["mode"] == "incremental", again["note"]
    assert again["rescanned"] is True
    assert seen["alerts"].count(cases["slug"]) == 2


def test_다시_볼지는_모르는_것을_같다고_읽지_않는다() -> None:
    """지난 계산이 그 칸(`closed_before`)이 생기기 전의 것이면 다시 본다."""
    from app.modules.metrics.models import MetricRun

    run = MetricRun(
        mode="incremental",
        periods=[],
        stats={"closed_before": "2026-12-01", "denominator_run": None},
    )
    assert services.needs_rescan(run, None) is True
    assert services.needs_rescan(run, {}) is True  # 옛 실행 — 선을 모른다
    same = {"closed_before": "2026-12-01", "denominator_run": None}
    assert services.needs_rescan(run, same) is False
    assert services.needs_rescan(run, {**same, "closed_before": "2026-11-30"}) is True
    full = MetricRun(mode="full", periods=None, stats=dict(run.stats))
    assert services.needs_rescan(full, same) is True
    changed = MetricRun(mode="incremental", periods=["2026-11-01"], stats=dict(run.stats))
    assert services.needs_rescan(changed, same) is True
