"""경보(ADR 0016) — 진짜 앱으로. 만들 때 있던 것은 알리지 않고, 계산 뒤 **처음 보는 결론만
한 번** 알리고, 실패는 계산을 멈추지 않고 처음만 알리고, 남의 경보는 없는 것이다.

계산 뒤의 확인은 `alerts.after_recompute` 를 직접 부른다 — 진짜 계산은 심은 셀을 기록에서 다시
세어 덮으므로, 정답을 아는 셀 위에서 보려면 계산 다음 단계만 부른다(계산에서 부르는 것은 실패
시험이 `run_recompute` 로 본다).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.api.conftest import Signed
from tests.api.test_metric_analysis import _month, _monthly, _plant, _plant_months
from tests.api.test_metrics import _prop, _two, _world


def _create(
    client: TestClient,
    who: Signed,
    slug: str,
    recipe: str,
    params: dict[str, str],
    name: str = "경보",
) -> dict[str, Any]:
    made = client.post(
        f"/api/metrics/{slug}/alerts",
        json={"name": name, "recipe": recipe, "params": params},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return dict(made.json())


def _refused(
    client: TestClient, who: Signed, slug: str, recipe: str, params: dict[str, str]
) -> str:
    got = client.post(
        f"/api/metrics/{slug}/alerts",
        json={"name": "x", "recipe": recipe, "params": params},
        headers=who.headers,
    )
    assert got.status_code == 422, got.text
    return str(got.json()["error"]["code"])


def _after(slug: str) -> dict[str, int]:
    """계산이 커밋된 뒤의 단계 — 그 지표의 켜진 경보를 차례로."""
    from app.database import SessionLocal
    from app.modules.metrics import alerts
    from app.modules.metrics.models import MetricDef

    with SessionLocal() as db:
        metric_id = db.scalars(select(MetricDef.id).where(MetricDef.slug == slug)).one()
        return alerts.after_recompute(db, metric_id)


def _notes(client: TestClient, who: Signed, kind: str) -> list[dict[str, Any]]:
    got = client.get("/api/notifications", headers=who.headers)
    assert got.status_code == 200, got.text
    return [one for one in got.json() if one["kind"] == kind]


def _sprt_world(
    client: TestClient, admin: Signed
) -> tuple[dict[str, Any], dict[str, Any], Callable[[int], None]]:
    """전작 A — 2024~2025 코호트 1,000대씩 경과마다 2건. 새 모델 S — 2026~2027 코호트
    1,000대씩, 경과마다 `per_cell` 건. 4 면 두 배라 셋째 기간에 「나쁨」, 2 면 다섯째 기간에
    「나쁘지 않음」."""
    w = _world(client, admin)
    sales, cases = _two(client, admin, w)
    dims_a = {"base_model": w["a_base"], "symptom": "소음", "factory": "F1"}
    dims_s = {"base_model": w["s_base"], "symptom": "소음", "factory": "F1"}
    watermark = datetime(2028, 2, 15, tzinfo=UTC)
    _plant(
        sales["slug"],
        [
            {
                "period": _month(date(2024, 1, 1), i),
                "dims": {"base_model": base},
                "count": 1,
                "value_count": 1,
                "sum": 1000.0,
            }
            for base, offset in ((w["a_base"], 0), (w["s_base"], 24))
            for i in range(offset, offset + 24)
        ],
        watermark,
    )

    def plant(per_cell: int) -> None:
        cells: list[dict[str, Any]] = []
        for i in range(24):
            start = _month(date(2024, 1, 1), i)
            for age in range(min(36, 48 - i)):
                cells.append(
                    {
                        "period": _month(start, age),
                        "cohort": start,
                        "age": age,
                        "dims": dims_a,
                        "count": 2,
                    }
                )
            target = _month(date(2026, 1, 1), i)
            for age in range(24 - i):
                cells.append(
                    {
                        "period": _month(target, age),
                        "cohort": target,
                        "age": age,
                        "dims": dims_s,
                        "count": per_cell,
                    }
                )
        _plant(cases["slug"], cells, watermark)

    return w, cases, plant


def test_경보는_처음_있던_것을_알리지_않고_새로_선_결론만_한_번_알린다(
    client: TestClient, admin: Signed
) -> None:
    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    params = {"target": w["s_base"], "reference": w["a_base"]}
    plant(2)  # 같다 — 「나쁘지 않음」 은 고르지 않으면 알리지 않는다
    made = _create(client, admin, slug, "sprt", params, name="S 초기 고장")
    assert made["baseline"]["findings"] == [] and made["events"] == 0
    assert made["last_status"] == "ok" and made["recipe_label"].startswith("순차 검정")
    assert made["link"].startswith(f"/metrics/{slug}?tab=analysis&recipe=sprt&")
    assert f"target={w['s_base']}" in made["link"]

    plant(4)  # 두 배 — 「나쁨」 이 선다
    assert _after(slug) == {"alerts": 1, "new": 1}
    (note,) = _notes(client, admin, "metric.alert")
    assert note["title"] == "S 초기 고장: 새 결과 1건" and note["link"] == made["link"]
    assert "S기본: 전작 A기본 보다 나쁨" in note["body"]
    # 결론은 누적이라 다음 계산에서도 서 있다 — 같은 것을 다시 알리지 않는다.
    assert _after(slug) == {"alerts": 1, "new": 0}
    assert len(_notes(client, admin, "metric.alert")) == 1

    events = client.get("/api/metrics/alerts/events", headers=admin.headers).json()
    (event,) = [one for one in events if one["alert_id"] == made["id"]]
    assert event["key"] == f"worse:{w['s_base']}" and event["baseline"] is False
    assert event["detail"]["smr"] == pytest.approx(2.0)
    assert event["detail"]["decided_at"] == "2026-03" and event["link"] == made["link"]

    # 지금 확인 — 적지도 알리지도 않고, 이미 본 결론은 새것이 아니라고 말한다.
    checked = client.post(
        f"/api/metrics/{slug}/alerts/{made['id']}/check", headers=admin.headers
    )
    assert checked.status_code == 200, checked.text
    assert [one["new"] for one in checked.json()["findings"]] == [False]

    # 「나쁨」 이 이미 선 뒤에 만든 경보 — 그것은 처음부터 있던 것이다.
    again = _create(client, admin, slug, "sprt", params, name="복제")
    (found,) = again["baseline"]["findings"]
    assert found["key"] == f"worse:{w['s_base']}" and found["new"] is False
    assert again["events"] == 1
    assert _after(slug) == {"alerts": 2, "new": 0}
    assert len(_notes(client, admin, "metric.alert")) == 1
    shown = client.get("/api/metrics/alerts/events", headers=admin.headers).json()
    assert again["id"] not in {one["alert_id"] for one in shown}
    with_baseline = client.get(
        "/api/metrics/alerts/events", params={"baseline": "true"}, headers=admin.headers
    ).json()
    assert {made["id"], again["id"]} <= {one["alert_id"] for one in with_baseline}


def test_관리도_경보는_끝_부분군의_신호만_새로_본다(client: TestClient, admin: Signed) -> None:
    w = _world(client, admin)
    sales, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    counts = [round(200 * (1 + 0.1 * np.sin(i * 1.7))) for i in range(30)]
    counts[20] = 320  # 2027-09 — 신호지만 끝 부분군이 아니다
    _plant_months(w, sales, monthly, counts, 20000.0, datetime(2028, 8, 15, tzinfo=UTC))
    made = _create(client, admin, slug, "control", {}, name="월 인입률 관리도")
    assert made["baseline"]["findings"] == []

    counts.append(400)  # 2028-07 이 닫히며 튄다
    _plant_months(w, sales, monthly, counts, 20000.0, datetime(2028, 9, 15, tzinfo=UTC))
    after = _after(slug)
    assert after["alerts"] == 1 and after["new"] >= 1
    events = client.get(
        f"/api/metrics/{slug}/alerts/{made['id']}/events", headers=admin.headers
    ).json()
    keys = {one["key"] for one in events}
    assert "-:2028-07-01:1" in keys and not any("2027-09" in key for key in keys)
    (note,) = _notes(client, admin, "metric.alert")
    assert "2028-07" in note["body"] and "한계 밖" in note["body"]


def test_경보가_실패해도_계산은_서고_처음_실패만_알린다(
    client: TestClient, admin: Signed
) -> None:
    from app.database import SessionLocal
    from app.modules.metrics import services
    from app.modules.metrics.models import MetricAlert

    w = _world(client, admin)
    sales, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    counts = [round(200 * (1 + 0.1 * np.sin(i * 1.7))) for i in range(30)]
    _plant_months(w, sales, monthly, counts, 20000.0, datetime(2028, 8, 15, tzinfo=UTC))
    made = _create(client, admin, slug, "control", {})
    # 정의에서 기준이 사라진 것과 같다 — 없는 기준으로 거른다.
    with SessionLocal() as db:
        alert = db.get(MetricAlert, uuid.UUID(made["id"]))
        assert alert is not None
        alert.params = {**alert.params, "d.nothing": "x"}
        db.commit()
    with SessionLocal() as db:
        result = services.run_recompute(db, [slug], job_id=None, progress=lambda *_: None)
    (run,) = result["runs"]
    assert run["status"] == "ok" and run["alerts"] == {"alerts": 1, "new": 0}
    (failed,) = _notes(client, admin, "metric.alert.failed")
    assert "nothing" in (failed["body"] or "") and failed["link"].startswith(
        f"/metrics/{slug}?"
    )
    _after(slug)
    assert len(_notes(client, admin, "metric.alert.failed")) == 1
    (listed,) = client.get(f"/api/metrics/{slug}/alerts", headers=admin.headers).json()
    assert listed["last_status"] == "failed" and "METRICS-0008" in listed["last_error"]


def test_같은_경보를_동시에_확인해도_실패가_아니고_한_번만_알린다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """계산 둘이 겹치면 두 확인이 같은 스냅샷에서 같은 새 열쇠를 본다 — 늦은 쪽은 먼저 적은
    쪽과 유일 제약 · 직렬화 실패로 부딪친다. 그것을 실패로 적고 「경보를 확인하지 못했습니다」
    를 보냈다(2026-10-08). 다시 보면 이미 본 열쇠라 건너뛴다."""
    from app.database import SessionLocal
    from app.modules.metrics import alerts

    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    plant(2)
    params = {"target": w["s_base"], "reference": w["a_base"]}
    made = _create(client, admin, slug, "sprt", params)
    plant(4)  # 「나쁨」 이 선다
    real = alerts.evaluate
    calls: list[int] = []

    def racing(*args: Any, **kwargs: Any) -> alerts.Outcome:
        found = real(*args, **kwargs)
        calls.append(len(found.findings))
        if len(calls) == 1:
            # 이 확인이 읽은 뒤 · 적기 전에 다른 확인이 같은 결론을 먼저 적고 커밋한다.
            with SessionLocal() as other:
                assert alerts.check_one(other, uuid.UUID(made["id"])) == 1
        return found

    monkeypatch.setattr(alerts, "evaluate", racing)
    assert _after(slug) == {"alerts": 1, "new": 0}
    assert len(calls) == 3  # 늦은 쪽은 새 스냅샷으로 한 번 더 봤다
    assert _notes(client, admin, "metric.alert.failed") == []
    assert len(_notes(client, admin, "metric.alert")) == 1
    (listed,) = client.get(f"/api/metrics/{slug}/alerts", headers=admin.headers).json()
    assert listed["last_status"] == "ok" and listed["events"] == 1


def test_남의_경보는_없는_것이고_틀린_인자는_만들기_전에_거절한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    plant(2)
    params = {"target": w["s_base"], "reference": w["a_base"]}
    made = _create(client, admin, slug, "sprt", params)
    base = f"/api/metrics/{slug}/alerts"
    assert client.get(base, headers=member.headers).json() == []
    assert client.get("/api/metrics/alerts/events", headers=member.headers).json() == []
    one = f"{base}/{made['id']}"
    assert client.patch(one, json={"name": "y"}, headers=member.headers).status_code == 404
    assert client.delete(one, headers=member.headers).status_code == 404
    assert client.post(f"{one}/check", headers=member.headers).status_code == 404
    assert client.get(f"{one}/events", headers=member.headers).status_code == 404

    assert _refused(client, admin, slug, "pareto", {}).endswith("METRICS-0040")
    assert _refused(client, admin, slug, "sprt", {**params, "oops": "1"}).endswith(
        "METRICS-0041"
    )
    assert _refused(client, admin, slug, "sprt", {"reference": w["a_base"]}).endswith(
        "METRICS-0042"
    )
    # 분석이 거절하는 것은 분석의 말 그대로 — 새 모델과 전작이 같다.
    same = {"target": w["s_base"], "reference": w["s_base"]}
    assert _refused(client, admin, slug, "sprt", same).endswith("METRICS-0029")
    assert _refused(client, admin, slug, "sprt", {**params, "d.nothing": "x"}).endswith(
        "METRICS-0008"
    )

    # 멤버도 자기 경보를 건다 — 자기 눈으로 돈다.
    mine = _create(client, member, slug, "sprt", params, name="내 것")
    assert [one["id"] for one in client.get(base, headers=member.headers).json()] == [
        mine["id"]
    ]
    off = client.patch(one, json={"is_active": False}, headers=admin.headers)
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert _after(slug) == {"alerts": 1, "new": 0}
    assert client.delete(one, headers=admin.headers).status_code == 204
    assert client.get(base, headers=admin.headers).json() == []


def test_지금_확인은_읽기_토큰으로_되고_경보_걸기_고치기_지우기는_정의_쓰기_범위다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """지금 확인은 적지도 알리지도 않는 읽기인데 POST 라, 읽기 도구(MCP
    `metric_alerts(check=True)`)가 `read` 만 고른 토큰으로 AUTH-0106 을 받았다(2026-12-19
    점검). 사람마다의 쓰기(걸기 · 고치기 · 지우기)는 그대로 지표 아래 쓰기 —
    `ontology:write`."""
    from app.shared import scopes
    from app.shared.errors import code

    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    plant(4)  # 「나쁨」 이 선 뒤에 건 경보 — 그 결론은 처음부터 있던 것이다
    params = {"target": w["s_base"], "reference": w["a_base"]}
    mine = _create(client, member, slug, "sprt", params, name="내 경보")
    assert mine["events"] == 1

    def token_of(*granted: str) -> dict[str, str]:
        made = client.post(
            "/api/auth/tokens",
            json={"name": f"alert-{uuid.uuid4().hex[:8]}", "scopes": list(granted)},
            headers=member.headers,
        )
        assert made.status_code == 201, made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    reader = token_of("read")
    base = f"/api/metrics/{slug}/alerts"
    one = f"{base}/{mine['id']}"
    checked = client.post(f"{one}/check", headers=reader)
    assert checked.status_code == 200, checked.text
    assert [found["new"] for found in checked.json()["findings"]] == [False]
    # 적지도 알리지도 않는다 — 읽기로 연 까닭이다.
    (listed,) = client.get(base, headers=member.headers).json()
    assert listed["events"] == 1
    assert _notes(client, member, "metric.alert") == []

    # 걸기 · 고치기 · 지우기는 읽기 토큰으로 안 된다 — 정의 쓰기 범위가 있어야 한다.
    for method, path, body in (
        ("POST", base, {"name": "AI 경보", "recipe": "sprt", "params": params}),
        ("PATCH", one, {"name": "AI 가 고침"}),
        ("DELETE", one, None),
    ):
        got = client.request(method, path, json=body, headers=reader)
        assert got.status_code == 403 and code("AUTH", 106) in got.text, (method, got.text)
    renamed = client.patch(
        one, json={"name": "AI 가 고침"}, headers=token_of("read", "ontology:write")
    )
    assert renamed.status_code == 200, renamed.text

    # 읽기로 연 것은 그 모양의 POST 만 — API 문서의 범위도 판정을 따른다(ADR 0116).
    assert scopes.is_reading("PATCH", f"{one}/check") is False
    assert scopes.is_reading("POST", f"{one}/x/check") is False
    assert scopes.accepted("POST", "/api/metrics/{slug}/alerts/{alert_id}/check") == ("read",)


def test_새_모델_훑기는_최근_출시_모델마다_전작과_견준다(
    client: TestClient, admin: Signed
) -> None:
    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    _prop(
        client,
        admin,
        w["base"],
        "predecessor",
        "전작",
        data_type="object_ref",
        ref_type_slug=w["base"],
    )
    patched = client.patch(
        f"/api/objects/{w['base']}/{w['s_base']}",
        json={"properties": {"predecessor": w["a_base"]}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    plant(2)
    # 판매는 2027-12 까지 — 24 달 안에 처음 팔린 것은 S 하나(A 는 2024 부터).
    made = _create(
        client, admin, slug, "sprt", {"launched_within": "24", "reference_via": "predecessor"}
    )
    assert made["baseline"]["findings"] == []
    (note,) = made["baseline"]["notes"]
    assert "모델 1개" in note
    plant(4)
    assert _after(slug) == {"alerts": 1, "new": 1}
    (event,) = client.get(
        f"/api/metrics/{slug}/alerts/{made['id']}/events", headers=admin.headers
    ).json()
    assert event["key"] == f"worse:{w['s_base']}"
    # 여섯 달 안에 처음 팔린 모델은 없다.
    narrow = _create(
        client, admin, slug, "sprt", {"launched_within": "6", "reference_via": "predecessor"}
    )
    assert narrow["baseline"]["findings"] == []
    assert narrow["baseline"]["notes"] == ["최근 6기간 안에 처음 팔린 모델이 없습니다."]


def test_판매월_오타_한_건이_최근_출시_창을_미래로_밀지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """분모(판매)의 판매월 오타(2062-09) 한 건이 셀에 들어도 「최근 N기간 안에 처음 팔린 모델」
    은 계산 시점까지의 판매에서 센다. 셀의 최댓값을 그대로 쓰던 때는 창이 2062 년으로 가 처음
    팔린 모델이 하나도 없다고 했다 — 새 모델 훑기 경보와 눈여겨볼 것의 「새 모델이 전작보다
    나쁨」 이 통째로 멎었다(2026-12-19 점검, ADR 0059 의 기록 끝과 같은 선). 오타로만 팔린
    모델은 처음 팔린 모델이 아니다."""
    from app.database import SessionLocal
    from app.modules.metrics.models import MetricDef, MetricValue
    from tests.api.test_ontology import _make_object

    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    _prop(
        client,
        admin,
        w["base"],
        "predecessor",
        "전작",
        data_type="object_ref",
        ref_type_slug=w["base"],
    )
    patched = client.patch(
        f"/api/objects/{w['base']}/{w['s_base']}",
        json={"properties": {"predecessor": w["a_base"]}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    plant(2)
    ghost = _make_object(client, admin, w["base"], label="오타로만 팔린 모델")["id"]
    with SessionLocal() as db:
        metric = db.scalars(select(MetricDef).where(MetricDef.slug == slug)).one()
        den = db.scalars(
            select(MetricDef).where(MetricDef.slug == metric.spec["denominator"]["metric"])
        ).one()
        for base in (w["a_base"], ghost):
            db.add(
                MetricValue(
                    metric_id=den.id,
                    run_id=den.cells_run_id,
                    cell_hash=uuid.uuid4(),
                    workspace_id=None,
                    period=date(2062, 9, 1),
                    dims={"base_model": base},
                    count=1,
                    value_count=1,
                    sum=1000.0,
                    min=1000.0,
                    max=1000.0,
                )
            )
        db.commit()
    # 판매는 (오타를 빼면) 2027-12 까지 — 24 달 안에 처음 팔린 것은 여전히 S 하나다.
    made = _create(
        client, admin, slug, "sprt", {"launched_within": "24", "reference_via": "predecessor"}
    )
    assert made["baseline"]["notes"] == ["최근 24기간 안에 처음 팔린 모델 1개를 봤습니다."]
    plant(4)
    assert _after(slug) == {"alerts": 1, "new": 1}
    (event,) = client.get(
        f"/api/metrics/{slug}/alerts/{made['id']}/events", headers=admin.headers
    ).json()
    assert event["key"] == f"worse:{w['s_base']}"


def test_증상마다_훑는_경보는_나빠진_증상을_값과_함께_알린다(
    client: TestClient, admin: Signed
) -> None:
    """「출시 N주차, 전작보다 빨리 늘고 있는 증상은?」 을 밤마다 — 새 모델 하나를 증상마다."""
    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    # 새 모델 훑기와 증상 훑기를 겹치면 수가 곱으로 는다 — 새 모델을 하나 정해야 한다.
    assert _refused(client, admin, slug, "sprt", {"by": "symptom"}).endswith("METRICS-0045")
    params = {"target": w["s_base"], "reference": w["a_base"], "by": "symptom"}
    plant(2)
    made = _create(client, admin, slug, "sprt", params, name="S 증상별")
    assert made["baseline"]["findings"] == [] and "by=symptom" in made["link"]
    plant(4)
    assert _after(slug) == {"alerts": 1, "new": 1}
    (note,) = _notes(client, admin, "metric.alert")
    assert "S기본 · 소음: 전작 A기본 보다 나쁨" in note["body"]
    events = client.get("/api/metrics/alerts/events", headers=admin.headers).json()
    (event,) = [one for one in events if one["alert_id"] == made["id"]]
    assert event["key"] == f"worse:{w['s_base']}@소음" and event["detail"]["value"] == "소음"


def test_변화점_경보를_증상마다_훑으면_값마다_따로_센다(
    client: TestClient, admin: Signed
) -> None:
    from tests.api.test_metric_analysis import _symptom_months

    w = _world(client, admin)
    sales, monthly = _symptom_months(client, admin, w)
    first, watermark = date(2026, 1, 1), datetime(2030, 2, 15, tzinfo=UTC)
    _plant(
        sales["slug"],
        [
            {
                "period": _month(first, i),
                "dims": {"base_model": w["s_base"]},
                "count": 1,
                "value_count": 1,
                "sum": 20000.0,
            }
            for i in range(48)
        ],
        watermark,
    )

    def plant(leak_from: int | None) -> None:
        def count(symptom: str, i: int) -> int:
            if symptom == "발열":
                return 210 if i >= 30 else 150  # 오래전 변화 — 끝 여섯 달 밖
            if symptom == "누수":
                return 150 if leak_from is not None and i >= leak_from else 100
            return 200

        _plant(
            monthly["slug"],
            [
                {
                    "period": _month(first, i),
                    "dims": {"base_model": w["s_base"], "symptom": symptom},
                    "count": count(symptom, i),
                }
                for i in range(48)
                for symptom in ("소음", "발열", "누수")
            ],
            watermark,
        )

    plant(None)
    slug = monthly["slug"]
    made = _create(client, admin, slug, "changes", {"by": "symptom"}, name="증상별 변화")
    assert made["baseline"]["findings"] == []  # 발열의 변화는 끝 여섯 달 밖
    plant(44)  # 누수가 끝 넉 달 오른다(잠정)
    assert _after(slug) == {"alerts": 1, "new": 1}
    events = client.get(f"{'/api/metrics/alerts/events'}", headers=admin.headers).json()
    (event,) = [one for one in events if one["alert_id"] == made["id"]]
    assert event["key"] == "up:2029-09-01@누수" and event["detail"]["provisional"] is True


def _gap_world(
    client: TestClient, admin: Signed
) -> tuple[str, str, list[int], Callable[[list[int]], None]]:
    """월 인입률 관리도 경보 — 만든 뒤 2028-07 이 닫히며 튄다(계산 2028-09-15, 닫힌 기간의
    경계 08-16). 돌려주는 `replant(counts)` 로 셀을 다시 심는다."""
    w = _world(client, admin)
    sales, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    counts = [round(200 * (1 + 0.1 * np.sin(i * 1.7))) for i in range(30)]
    _plant_months(w, sales, monthly, counts, 20000.0, datetime(2028, 8, 15, tzinfo=UTC))
    made = _create(client, admin, slug, "control", {}, name="월 인입률 관리도")
    assert made["baseline"]["findings"] == [] and made["baseline"]["notes"] == []

    def replant(values: list[int]) -> None:
        _plant_months(w, sales, monthly, values, 20000.0, datetime(2028, 9, 15, tzinfo=UTC))

    return slug, made["id"], counts, replant


def test_미반영_구간에서_선_결론은_판정_유보로_적고_자료가_들어오면_풀어_알린다(
    client: TestClient, admin: Signed
) -> None:
    """원천이 멎으면 닫힌 기간의 0건 · 튐이 결론으로 선다 — 그 계산의 머리가 미반영 구간을
    말했으면(주의 `data_gap`) 그 확인의 새 결론은 **판정 유보**(`detail.held`)로 적고 알리지
    않는다. 자료가 들어온 확인에서 같은 결론이 다시 서면 그 발생을 풀어(발생 시각을 그때로)
    알린다(ADR 0059)."""
    from tests.api.test_metric_data_through import _stamp

    slug, alert_id, counts, replant = _gap_world(client, admin)
    replant([*counts, 400])  # 2028-07 이 닫히며 튄다
    # 원천은 5월까지 — 경계(08-16) 앞의 6 · 7월은 아직 안 들어온 것일 수 있다.
    _stamp(slug, source_through="2028-05-01")
    checked = client.post(
        f"/api/metrics/{slug}/alerts/{alert_id}/check", headers=admin.headers
    ).json()
    line = checked["notes"][-1]
    assert line.startswith("2028-06 이후는 미반영 구간입니다(원천 최종 반영 기간 2028-05)")
    assert any(one["new"] for one in checked["findings"]), checked
    assert all(one["detail"]["data_gap"] == line for one in checked["findings"])
    assert all(one["held"] == one["new"] for one in checked["findings"])

    assert _after(slug)["new"] == 0  # 판정 유보는 선 결론에 들지 않는다
    events_url = f"/api/metrics/{slug}/alerts/{alert_id}/events"
    events = client.get(events_url, headers=admin.headers).json()
    (signal,) = [one for one in events if one["key"] == "-:2028-07-01:1"]
    assert signal["held"] is True and signal["detail"]["held"] is True
    assert signal["detail"]["data_gap"] == line and "2028-07" in signal["title"]
    assert _notes(client, admin, "metric.alert") == []
    assert _after(slug)["new"] == 0  # 아직 멎어 있다 — 그대로 유보, 알리지 않는다
    assert _notes(client, admin, "metric.alert") == []

    _stamp(slug, source_through="2028-07-01")  # 원천이 돌아왔다 — 같은 결론이 다시 선다
    assert _after(slug)["new"] >= 1
    again = client.get(events_url, headers=admin.headers).json()
    (settled,) = [one for one in again if one["key"] == "-:2028-07-01:1"]
    assert settled["id"] == signal["id"]  # 새로 적지 않고 풀었다
    assert settled["held"] is False
    assert "held" not in settled["detail"] and "data_gap" not in settled["detail"]
    # 판정이 선 때
    assert datetime.fromisoformat(settled["created_at"]) > datetime.fromisoformat(
        signal["created_at"]
    )
    (note,) = _notes(client, admin, "metric.alert")
    body = note["body"] or ""
    assert "2028-07" in body and "판정 유보였다가 자료가 들어온 뒤 섰습니다" in body
    assert "주의" not in body
    assert _after(slug)["new"] == 0  # 한 번 알린 것은 다시 안 알린다


def test_판정_유보는_자료가_들어온_뒤_다시_서지_않으면_지운다(
    client: TestClient, admin: Signed
) -> None:
    """자료가 덜 든 계산에서만 선 결론 — 알린 적이 없으니 남길 까닭이 없다."""
    from tests.api.test_metric_data_through import _stamp

    slug, alert_id, counts, replant = _gap_world(client, admin)
    replant([*counts, 400])
    _stamp(slug, source_through="2028-05-01")
    assert _after(slug)["new"] == 0
    events_url = f"/api/metrics/{slug}/alerts/{alert_id}/events"
    assert any(one["held"] for one in client.get(events_url, headers=admin.headers).json())

    replant([*counts, counts[-1]])  # 늦게 든 7월 기록을 보니 튀지 않았다
    _stamp(slug, source_through="2028-07-01")
    assert _after(slug)["new"] == 0
    assert client.get(events_url, headers=admin.headers).json() == []
    assert _notes(client, admin, "metric.alert") == []


def test_내_발생은_지표로_좁히면_그_지표의_것만_세어_limit_개다(
    client: TestClient, admin: Signed
) -> None:
    """MCP `metric_alerts(slug=…)` 는 내 모든 경보의 최근 `limit` 개를 받아 지표로 걸렀다 —
    다른 지표가 자주 울리면 이 지표의 발생은 그 뒤로 밀려 0건(「안 울렸다」)이 됐다.
    `metric=` 이면 서버가 그 지표의 것만 세어 준다. 모르는 지표는 빈 목록이 아니라 404."""
    from datetime import timedelta

    from app.database import SessionLocal
    from app.modules.metrics.models import MetricAlert, MetricAlertEvent, MetricDef

    w = _world(client, admin)
    sales, cases = _two(client, admin, w)
    me = client.get("/api/auth/me", headers=admin.headers).json()
    now = datetime.now(UTC)
    with SessionLocal() as db:
        ids = {slug: id_ for slug, id_ in db.execute(select(MetricDef.slug, MetricDef.id))}
        loud, quiet = (
            MetricAlert(
                metric_id=ids[slug], owner_id=uuid.UUID(me["id"]), name=name, recipe="sprt"
            )
            for slug, name in ((sales["slug"], "자주"), (cases["slug"], "가끔"))
        )
        db.add_all([loud, quiet])
        db.flush()
        # 새것부터: 자주 울리는 경보가 셋 — 가끔 울리는 경보의 하나는 그보다 앞(오래된 것).
        db.add_all(
            [
                MetricAlertEvent(
                    alert_id=loud.id,
                    key=f"k{n}",
                    title=f"자주 {n}",
                    created_at=now - timedelta(minutes=n),
                )
                for n in range(3)
            ]
            + [
                MetricAlertEvent(
                    alert_id=quiet.id,
                    key="k",
                    title="가끔",
                    created_at=now - timedelta(hours=1),
                )
            ]
        )
        db.commit()
        quiet_id = str(quiet.id)

    def events(**params: Any) -> list[dict[str, Any]]:
        got = client.get("/api/metrics/alerts/events", params=params, headers=admin.headers)
        assert got.status_code == 200, got.text
        return list(got.json())

    assert all(one["metric"] == sales["slug"] for one in events(limit=2))
    (only,) = events(limit=2, metric=cases["slug"])
    assert only["alert_id"] == quiet_id and only["title"] == "가끔"
    assert len(events(limit=10, metric=sales["slug"])) == 3
    unknown = client.get(
        "/api/metrics/alerts/events", params={"metric": "없는지표"}, headers=admin.headers
    )
    assert unknown.status_code == 404, unknown.text
