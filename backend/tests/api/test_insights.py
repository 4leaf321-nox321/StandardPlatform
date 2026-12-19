"""눈여겨볼 것(ADR 0032) — 플랫폼이 스스로 지표를 훑어 결론을 줄 세운다.

심은 셀(정답을 아는 증상별 월 인입률) 위에서: 훑기가 증상마다 변화점을 찾고, 오래된 변화는
점수가 줄고, 다시 훑어도 같은 결론은 한 줄이고, 결론은 그 지표의 셀이 든 부서를 모두 보는
사람에게만 보이고, 「그만 보기」 · 끄기는 시스템 관리자만 한다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.modules.jobs import services as job_services
from app.modules.metrics import alerts, compute, insights
from app.modules.metrics.models import MetricDef, MetricInsight, MetricValue
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_metric_analysis import _month, _plant, _symptom_months
from tests.api.test_metrics import _two, _world


def _setup(client: TestClient, admin: Signed) -> tuple[dict[str, Any], str]:
    """기본 모델 하나 · 증상 셋 · 48달. 발열은 오래전(18달 전)에 오르고, 누수는 끝 넉 달에
    오른다(잠정), 소음은 그대로."""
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

    def count(symptom: str, i: int) -> int:
        if symptom == "발열":
            return 210 if i >= 30 else 150
        if symptom == "누수":
            return 150 if i >= 44 else 100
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
    return w, monthly["slug"]


def _scan(client: TestClient, admin: Signed, slug: str) -> None:
    queued = client.post("/api/insights/scan", json={"metric": slug}, headers=admin.headers)
    assert queued.status_code == 202, queued.text
    assert queued.json() == {"queued": 1}
    while job_services.process_one("test-worker"):
        pass


def _mine(client: TestClient, who: Signed, slug: str, **params: Any) -> list[dict[str, Any]]:
    got = client.get("/api/insights", params={"metric": slug, **params}, headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json()["items"])


def test_증상마다_변화점을_찾고_오래된_것은_점수가_준다(
    client: TestClient, admin: Signed
) -> None:
    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    found = _mine(client, admin, slug)
    by_symptom = {
        one["detail"].get("value"): one
        for one in found
        if one["kind"] == "change" and one["detail"].get("by") == "symptom"
    }
    assert {"누수", "발열"} <= set(by_symptom), [one["title"] for one in found]
    leak, heat = by_symptom["누수"], by_symptom["발열"]
    assert leak["detail"]["at"] == "2029-09-01"
    assert leak["detail"]["provisional"] is True
    assert heat["detail"]["at"] == "2028-07-01"

    # 점수 = 세기 x 근거. 세기는 적게 잡은 비(비의 구간 중 1 에 가까운 끝). 끝 넉 달의 누수는
    # 잠정이라 절반, 18달 전의 발열은 오래돼 반감(자료의 마지막 기간에서 잰다 — 오늘이 아니라).
    def full(one: dict[str, Any]) -> float:
        low, high = one["detail"]["ratio_ci"]
        assert abs(one["detail"]["ratio_bound"] - low) < 1e-3  # 오른 것은 아래 끝
        return insights.score_of(
            one["detail"]["ratio"], one["detail"]["support"], interval=(low, high)
        )

    leak_full, heat_full = full(leak), full(heat)
    assert (
        0 < leak_full < insights.score_of(leak["detail"]["ratio"], leak["detail"]["support"])
    )
    assert abs(leak["score"] - leak_full / 2) < 1e-3
    assert 0.45 * heat_full < heat["score"] < 0.6 * heat_full
    assert found == sorted(found, key=lambda one: -one["score"])
    # 링크는 그 분석 그 인자 — 증상마다 훑기.
    assert leak["link"].startswith(f"/metrics/{slug}?tab=analysis&recipe=changes")
    assert "by=symptom" in leak["link"]
    assert leak["kind_label"] == "변화점" and leak["past"] is False


def test_날짜_오타_한_건이_오래됨의_기준을_미래로_밀지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """접수일 오타(2026 → 2062-09) 한 건이 셀에 들어도 오래됨은 계산 시점의 기간까지에서 잰다 —
    그 실행이 남긴 기록 끝(ADR 0059 가 자른 값)이 있으면 그것, 없으면 셀의 최댓값을 계산 시점의
    기간으로 자른 것. 셀 표의 최댓값을 그대로 쓰던 때는 「오늘」 이 2062-09 가 되어 끝 넉 달의
    누수 급증까지 「수십 년 전 일」 로 점수가 0 이 되어 홈 「눈여겨볼 것」 에서 빠졌다
    (2026-12-19 점검)."""
    w, slug = _setup(client, admin)
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None and metric.cells_run_id is not None
    db.add(
        MetricValue(
            metric_id=metric.id,
            run_id=metric.cells_run_id,
            cell_hash=uuid.uuid4(),
            workspace_id=None,
            period=date(2062, 9, 1),
            dims={"base_model": w["s_base"], "symptom": "누수"},
            count=1,
            value_count=0,
        )
    )
    db.commit()
    built = compute.built_of(db, metric)
    # 심은 실행에는 기록 끝이 없다(그 칸이 생기기 전의 실행처럼) — 셀을 계산 시점(2030-02-15)의
    # 기간까지로 잘라 잰다.
    assert insights._last_period(db, metric, built) == date(2029, 12, 1)

    _scan(client, admin, slug)
    (leak,) = [
        one
        for one in _mine(client, admin, slug)
        if one["kind"] == "change"
        and one["detail"].get("by") == "symptom"
        and one["detail"].get("value") == "누수"
    ]
    low, high = leak["detail"]["ratio_ci"]
    full = insights.score_of(
        leak["detail"]["ratio"], leak["detail"]["support"], interval=(low, high)
    )
    assert leak["score"] > 0 and abs(leak["score"] - full / 2) < 1e-3, (
        "끝 넉 달의 변화 — 잠정이라 절반일 뿐 오래되지 않았다"
    )

    # 그 실행이 남긴 기록 끝이 있으면 그것에서 잰다(계산이 오타를 잘라 적은 값).
    from tests.api.test_metric_data_through import _stamp

    _stamp(slug, data_through="2029-10-01")
    db.expire_all()
    metric = db.get(MetricDef, metric.id)
    assert metric is not None
    assert insights._last_period(db, metric, built) == date(2029, 10, 1)


def test_다시_훑어도_같은_결론은_한_줄이고_그만_보기는_관리자만(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    first = _mine(client, admin, slug)
    _scan(client, admin, slug)
    again = _mine(client, admin, slug)
    assert {one["id"] for one in again} == {one["id"] for one in first}
    rows = db.scalars(select(MetricInsight).join(MetricDef).where(MetricDef.slug == slug))
    assert len(list(rows)) == len(first)

    target = first[0]["id"]
    denied = client.put(
        f"/api/insights/{target}/dismissed", json={"dismissed": True}, headers=member.headers
    )
    assert denied.status_code == 403
    done = client.put(
        f"/api/insights/{target}/dismissed", json={"dismissed": True}, headers=admin.headers
    )
    assert done.status_code == 200 and done.json()["dismissed"] is True
    assert target not in {one["id"] for one in _mine(client, admin, slug)}
    assert target in {one["id"] for one in _mine(client, admin, slug, include_dismissed=True)}
    _scan(client, admin, slug)  # 다시 훑어도 그만 본 것은 그대로
    assert target not in {one["id"] for one in _mine(client, admin, slug)}


def test_분석이_모두_서버_오류로_실패하면_훑은_시각을_밀지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-19 점검 F1 — 9999-12-31 하나로 변화점 · 관리도 · 그룹이 모두 같은 예외로
    실패해도 훑은 시각을 적어, 그 지표의 지난 결론이 목록에서 빠지고 새것도 서지 않았다."""
    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    before = _mine(client, admin, slug)
    assert before
    metric_id, scanned = db.execute(
        select(MetricDef.id, MetricDef.insights_scanned_at).where(MetricDef.slug == slug)
    ).one()
    assert scanned is not None

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("year 10000 is out of range")

    monkeypatch.setattr(insights, "_groups", broken)
    monkeypatch.setattr(insights, "_control", broken)
    monkeypatch.setattr(alerts, "evaluate", broken)
    result = insights.scan(db, metric_id)
    assert result.plans > 0 and result.found == 0
    assert all("ValueError" in one for one in result.failed[:-1])
    # 작업 결과에 나가는 글 — 화면 용어(「훑다」 가 아니라 「탐색」).
    assert "마지막 탐색 시각을 그대로 두었습니다" in result.failed[-1]
    db.expire_all()
    assert db.scalar(
        select(MetricDef.insights_scanned_at).where(MetricDef.id == metric_id)
    ) == (scanned)
    # 지난 결론이 그대로 보인다.
    assert {one["id"] for one in _mine(client, admin, slug)} == {one["id"] for one in before}

    # 하나라도 서면(뜻밖의 오류가 아닌 실패 포함) 예전처럼 훑은 시각을 민다.
    monkeypatch.setattr(insights, "_groups", lambda *args, **kwargs: [])
    insights.scan(db, metric_id)
    db.expire_all()
    later = db.scalar(select(MetricDef.insights_scanned_at).where(MetricDef.id == metric_id))
    assert later is not None and later != scanned


@pytest.mark.usefixtures("department_scope")
def test_셀이_든_부서를_모두_보는_사람에게만_보인다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    assert _mine(client, member, slug), "전역 셀뿐이면 모두에게 보인다"

    other = Workspace(slug=f"o-{uuid.uuid4().hex[:6]}", name="다른 부서")
    db.add(other)
    db.commit()
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    # 한 칸이 남의 부서 기록이 된다 — 훑기는 전체의 눈이라 그 수가 결론에 섞인다.
    db.execute(
        text(
            "UPDATE metric_values SET workspace_id = :ws WHERE ctid IN (SELECT ctid FROM "
            "metric_values WHERE metric_id = :m AND run_id = :r LIMIT 1)"
        ),
        {"ws": other.id, "m": metric.id, "r": metric.cells_run_id},
    )
    db.commit()
    _scan(client, admin, slug)
    assert _mine(client, member, slug) == []
    assert _mine(client, admin, slug), "시스템 관리자는 늘 본다"


@pytest.mark.usefixtures("department_scope")
def test_분모_지표의_셀이_남의_부서면_비율의_결론도_가린다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """결론의 내용에는 건수와 비율이 함께 실린다 — 둘이 있으면 분모(판매 대수)가 나온다. 분자의
    셀만 보고 보이게 하면, 분자가 전역뿐인 인입률의 결론이 남의 부서 판매 대수를 비율로
    내보였다(2026-12-05 점검)."""
    _, slug = _setup(client, admin)
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    den = db.scalar(
        select(MetricDef).where(MetricDef.slug == (metric.spec or {})["denominator"]["metric"])
    )
    assert den is not None
    _scan(client, admin, slug)
    assert _mine(client, member, slug), "분자 · 분모 모두 전역이면 모두에게 보인다"

    other = Workspace(slug=f"d-{uuid.uuid4().hex[:6]}", name="다른 부서(분모)")
    db.add(other)
    db.commit()
    # **분모** 의 한 칸이 남의 부서 기록이 된다 — 분자의 셀은 그대로 전역뿐이다.
    db.execute(
        text(
            "UPDATE metric_values SET workspace_id = :ws WHERE ctid IN (SELECT ctid FROM "
            "metric_values WHERE metric_id = :m AND run_id = :r LIMIT 1)"
        ),
        {"ws": other.id, "m": den.id, "r": den.cells_run_id or den.current_run_id},
    )
    db.commit()
    _scan(client, admin, slug)
    db.expire_all()
    scanned = db.get(MetricDef, metric.id)
    assert scanned is not None and str(other.id) in (scanned.insights_owners or [])
    assert _mine(client, member, slug) == []
    assert _mine(client, admin, slug), "시스템 관리자는 늘 본다"


def test_끄면_훑지_않고_작업은_지표마다_하나만_든다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    _, slug = _setup(client, admin)
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    first = insights.request(db, metric)
    second = insights.request(db, metric)
    db.commit()
    assert first is not None and second is not None and first.id == second.id
    while job_services.process_one("test-worker"):
        pass

    assert (
        client.put(
            f"/api/insights/metrics/{slug}", json={"off": True}, headers=member.headers
        ).status_code
        == 403
    )
    off = client.put(
        f"/api/insights/metrics/{slug}", json={"off": True}, headers=admin.headers
    )
    assert off.json() == {"slug": slug, "off": True}
    refused = client.post("/api/insights/scan", json={"metric": slug}, headers=admin.headers)
    assert refused.status_code == 404 and refused.json()["error"]["code"] == code(
        "METRICS", 91
    )
    db.refresh(metric)
    assert insights.request(db, metric) is None


def test_개인_토큰의_처리는_정의_범위다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """처리(그만 보기 · 지금 훑기 · 끄기)는 `ontology:write` — 읽기 토큰은 읽기만 한다. 범위가
    있어도 사람의 권한(시스템 관리자)이 그대로 막는다(2026-10-25, ADR 0032)."""

    def token(who: Signed, scopes: list[str]) -> dict[str, str]:
        made = client.post(
            "/api/auth/tokens",
            json={"name": f"t{len(scopes)}", "scopes": scopes},
            headers=who.headers,
        )
        assert made.status_code == 201, made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    reader = token(admin, ["read"])
    assert client.get("/api/insights", headers=reader).status_code == 200
    refused = client.post("/api/insights/scan", json={}, headers=reader)
    # 등록된 경로라 「범위 없음」 이다(전에는 「열린 자리 아님」, AUTH 105).
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == code("AUTH", 106)

    writer = token(admin, ["read", "ontology:write"])
    assert client.post("/api/insights/scan", json={}, headers=writer).status_code == 202

    member_writer = token(member, ["read", "ontology:write"])
    assert client.post("/api/insights/scan", json={}, headers=member_writer).status_code == 403


def test_훑기_작업은_다른_작업이_없을_때_집는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """지표를 다시 셀 때마다 훑기가 하나씩 들어온다 — 그것이 쌓여 뒤에 넣은 다시 세기 ·
    동기화가 줄을 서면 안 된다."""
    _, slug = _setup(client, admin)
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    while job_services.process_one("test-worker"):
        pass
    scan_job = insights.request(db, metric)
    db.commit()
    other = job_services.enqueue(
        db, kind="metrics_recompute", params={"slugs": [slug]}, user=None, workspace_id=None
    )
    db.commit()
    claimed = job_services.claim(db, "test-worker")
    assert claimed is not None and claimed.id == other.id
    claimed.status = "cancelled"
    db.commit()
    assert scan_job is not None
    following = job_services.claim(db, "test-worker")
    assert following is not None and following.id == scan_job.id
    following.status = "cancelled"
    db.commit()


def test_코호트_축은_긴_창으로도_훑는다(client: TestClient, admin: Signed) -> None:
    """판매 뒤 몇 달에 나는 고장은 기본 창(출고 뒤 3개월)에 안 든다 — 12개월 창에서만 선다
    (개발 DB: 심은 「한 공장 · 석 달 x4」 가 생산월 지표의 12개월 창에서야 변화점으로 섰다)."""
    w = _world(client, admin)
    sales, cases = _two(client, admin, w)
    first, watermark = date(2026, 1, 1), datetime(2030, 2, 15, tzinfo=UTC)
    dims = {"base_model": w["s_base"]}
    _plant(
        sales["slug"],
        [
            {
                "period": _month(first, c),
                "dims": dims,
                "count": 1,
                "value_count": 1,
                "sum": 1000.0,
            }
            for c in range(48)
        ],
        watermark,
    )

    def count(c: int, age: int) -> int:
        if age < 3:
            return 2  # 출고 초기는 그대로
        return 12 if c >= 24 else 6  # 2028-01 판매분부터 늦은 고장이 두 배

    _plant(
        cases["slug"],
        [
            {
                "period": _month(first, c + age),
                "cohort": _month(first, c),
                "age": age,
                "dims": dims,
                "count": count(c, age),
            }
            for c in range(48)
            for age in range(12)
            if c + age < 49
        ],
        watermark,
    )
    _scan(client, admin, cases["slug"])
    found = _mine(client, admin, cases["slug"])
    changes = [one for one in found if one["kind"] == "change"]
    assert changes, [one["title"] for one in found]
    assert all("window=12" in one["link"] for one in changes)  # 기본 창에서는 안 선다
    (overall,) = [one for one in changes if not one["detail"].get("by")]
    assert overall["detail"]["at"] == "2028-01-01"
    assert overall["detail"]["ratio"] > 1.7
    assert "12개월 안 · " in overall["title"]
    assert "window=12" in overall["link"]


def test_여러_지표에_선_같은_줄은_하나로_보인다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """같은 기록을 같은 분모로 센 두 지표(개발 DB 의 판매월 지표 둘)에는 같은 결론이 선다 —
    목록에는 점수 높은 쪽 하나, 나머지 지표는 `also` 에."""
    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    top = _mine(client, admin, slug)[0]
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    other = db.scalar(
        select(MetricDef).where(MetricDef.slug == metric.spec["denominator"]["metric"])
    )
    row = db.get(MetricInsight, uuid.UUID(top["id"]))
    assert other is not None and row is not None
    # 다른 시험의 같은 모양 지표도 같은 제목을 낸다(그것도 합쳐진다) — 이 시험의 줄만 보게,
    # 그리고 함께 도는 시험의 결론 수와 상관없이 맨 앞에 서게.
    row.title = f"{row.title} #{uuid.uuid4().hex[:8]}"
    row.score = 1000.0
    db.add(
        MetricInsight(
            metric_id=other.id,
            key=row.key,
            kind=row.kind,
            recipe=row.recipe,
            values=row.values,
            title=row.title,
            detail=row.detail,
            score=row.score - 0.01,
            first_seen_at=row.first_seen_at,
            last_seen_at=row.last_seen_at,
        )
    )
    other.insights_scanned_at = row.last_seen_at
    db.commit()
    listed = client.get("/api/insights", params={"limit": 200}, headers=admin.headers)
    assert listed.status_code == 200, listed.text
    same = [one for one in listed.json()["items"] if one["title"] == row.title]
    assert len(same) == 1
    assert same[0]["metric_slug"] == slug and same[0]["also"] == [other.label]
    # 그 지표만 보면 그 지표의 줄이다.
    (alone,) = [one for one in _mine(client, admin, other.slug) if one["title"] == row.title]
    assert alone["also"] == []


def test_관리도는_튄_달을_신호로_세우고_그_모델의_차트에_적는다(
    client: TestClient, admin: Signed
) -> None:
    """기본 모델 둘 · 48달 · 대수 2만 — 소음은 그대로인데 S 만 마지막 달에 세 배. 관리도가
    S 의 차트에 「한계 밖 한 점」 으로 잡는다. 배수는 중심선의 몇 배, 점수는 다른 종류와 같은
    잣대(2026-10-25)."""
    w = _world(client, admin)
    sales, monthly = _symptom_months(client, admin, w)
    first, watermark = date(2026, 1, 1), datetime(2030, 2, 15, tzinfo=UTC)
    models = (w["s_base"], w["a_base"])
    _plant(
        sales["slug"],
        [
            {
                "period": _month(first, i),
                "dims": {"base_model": model},
                "count": 1,
                "value_count": 1,
                "sum": 20000.0,
            }
            for i in range(48)
            for model in models
        ],
        watermark,
    )
    _plant(
        monthly["slug"],
        [
            {
                "period": _month(first, i),
                "dims": {"base_model": model, "symptom": "소음"},
                "count": 600 if (model == w["s_base"] and i == 47) else 200,
            }
            for i in range(48)
            for model in models
        ],
        watermark,
    )
    _scan(client, admin, monthly["slug"])
    found = _mine(client, admin, monthly["slug"], kind="signal")
    by_value = {one["detail"].get("value"): one for one in found}
    spike = by_value[w["s_base"]]
    assert spike["kind_label"] == "관리도 신호" and spike["recipe"] == "control"
    assert spike["detail"]["when"] == "2029-12-01" and spike["detail"]["rule"] == 1
    assert 2.5 < spike["detail"]["ratio"] < 3.0 and spike["detail"]["ratio_bound"] > 2.0
    assert "중심선의" in spike["title"] and "600건" in spike["title"]
    assert "split=base_model" in spike["link"]
    assert w["a_base"] not in by_value  # 그대로인 모델은 조용하다
    # 전체 차트도 같은 달에 걸리지만, 전체의 변화점(끝 석 달을 한 구간으로 — 잠정)이 바로
    # 앞에 서 있어 그것이 말한다 — 관리도 줄은 뺀다(정리 4). S 의 칸에는 변화점이 없다.
    changes = _mine(client, admin, monthly["slug"], kind="change")
    assert [one["detail"].get("at") for one in changes if not one["detail"].get("by")] == [
        "2029-10-01"
    ]
    assert None not in by_value


def test_미반영_구간에서_선_결론은_판정_유보로_뒤에_서고_자료가_들어오면_풀린다(
    client: TestClient, admin: Signed
) -> None:
    """그 분석의 머리가 미반영 구간을 말했으면 결론마다 `detail.data_gap` 에 그 말을 싣고, 그
    훑기에서 새로 선 결론은 판정 유보(`held`)다 — 목록은 점수와 상관없이 뒤에 둔다. 원천이
    돌아와 다시 훑으면 풀리고, 처음 본 때가 그때로 바뀐다(ADR 0059)."""
    from tests.api.test_metric_data_through import _stamp

    _, slug = _setup(client, admin)
    _stamp(slug, source_through="2029-06-01")  # 계산 2030-02-15 — 7월부터가 비었다
    _scan(client, admin, slug)
    found = [one for one in _mine(client, admin, slug) if not one["past"]]
    assert {one["kind"] for one in found} >= {"change"}, found
    for one in found:
        assert one["detail"]["data_gap"].startswith(
            "2029-07 이후는 미반영 구간입니다(원천 최종 반영 기간 2029-06)"
        ), one
        assert one["held"] is True and one["detail"]["held"] is True
    seen = {one["id"]: datetime.fromisoformat(one["first_seen_at"]) for one in found}

    _stamp(slug, source_through="2030-01-01")
    _scan(client, admin, slug)
    again = [one for one in _mine(client, admin, slug) if not one["past"]]
    assert again and all("data_gap" not in one["detail"] for one in again)
    assert all(one["held"] is False and "held" not in one["detail"] for one in again)
    released = [one for one in again if one["id"] in seen]
    assert released, again
    assert all(
        datetime.fromisoformat(one["first_seen_at"]) > seen[one["id"]] for one in released
    )


def test_이미_선_결론은_원천이_멎어도_판정_유보로_돌리지_않고_유보는_뒤에_선다(
    client: TestClient, admin: Signed
) -> None:
    from app.database import SessionLocal
    from app.modules.metrics.models import MetricInsight
    from tests.api.test_metric_data_through import _stamp

    _, slug = _setup(client, admin)
    _scan(client, admin, slug)
    settled = [one for one in _mine(client, admin, slug) if not one["past"]]
    assert len(settled) >= 2 and not any(one["held"] for one in settled), settled

    _stamp(slug, source_through="2029-06-01")
    _scan(client, admin, slug)
    found = [one for one in _mine(client, admin, slug) if not one["past"]]
    assert {one["id"] for one in found} >= {one["id"] for one in settled}
    for one in found:
        if one["id"] in {s["id"] for s in settled}:
            assert one["held"] is False and one["detail"]["data_gap"], one

    top = found[0]  # 점수가 가장 높은 것을 유보로 바꿔 보면 맨 뒤로 간다
    with SessionLocal() as db:
        row = db.get(MetricInsight, uuid.UUID(top["id"]))
        assert row is not None
        row.detail = {**row.detail, "held": True}
        db.commit()
    order = [one["id"] for one in _mine(client, admin, slug) if not one["past"]]
    assert order[-1] == top["id"] and order[0] != top["id"]


# --- 알림 받기(ADR 0109) ------------------------------------------------------------------


def _watch(client: TestClient, who: Signed, slug: str, on: bool = True) -> Any:
    return client.put(
        f"/api/insights/metrics/{slug}/watch", json={"on": on}, headers=who.headers
    )


def _watching(client: TestClient, who: Signed) -> list[dict[str, Any]]:
    got = client.get("/api/insights/watching", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def test_알림_받기를_켜면_훑기마다_새로_선_결론을_한_통으로_받는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    from tests.api.conftest import notifications_of

    _, slug = _setup(client, admin)
    on = _watch(client, member, slug)
    assert on.status_code == 200 and on.json() == {"slug": slug, "watching": True}
    assert _watch(client, member, slug).json()["watching"] is True  # 두 번 눌러도 한 줄
    listed = _watching(client, member)
    assert [(one["slug"], one["visible"], one["insights_off"]) for one in listed] == [
        (slug, True, False)
    ]

    _scan(client, admin, slug)
    found = [one for one in _mine(client, member, slug) if not one["held"]]
    assert len(found) >= 2, found
    got = notifications_of(client, member, "metric.insight")
    assert len(got) == 1, got
    label = listed[0]["label"]
    assert got[0]["title"] == f"눈여겨볼 것 — {label}: 새로 {len(found)}건"
    lines = got[0]["body"].split("\n")
    top = found[0]  # 점수 높은 것부터
    assert lines[0] == f"· {top['kind_label']}: {top['title']}"
    assert len(lines) == min(len(found), insights.NOTICE_LINES) + (
        1 if len(found) > insights.NOTICE_LINES else 0
    )
    assert got[0]["link"] == f"/metrics/{slug}?tab=insights"
    assert notifications_of(client, admin, "metric.insight") == [], "켜지 않은 사람에게는 없다"

    _scan(client, admin, slug)  # 같은 결론만 다시 섰다 — 새 알림 없음
    assert len(notifications_of(client, member, "metric.insight")) == 1

    off = _watch(client, member, slug, on=False)
    assert off.json() == {"slug": slug, "watching": False}
    assert _watching(client, member) == []
    db.execute(
        text(
            "DELETE FROM metric_insights WHERE metric_id = (SELECT id FROM metric_defs "
            "WHERE slug = :s)"
        ),
        {"s": slug},
    )
    db.commit()
    _scan(client, admin, slug)  # 모두 새로 서도 끈 사람에게는 안 온다
    assert len(notifications_of(client, member, "metric.insight")) == 1


def test_결론_하나면_그_분석으로_열고_판정_유보는_풀릴_때_온다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    from tests.api.conftest import notifications_of
    from tests.api.test_metric_data_through import _stamp

    _, slug = _setup(client, admin)
    _watch(client, member, slug)
    _stamp(slug, source_through="2029-06-01")  # 미반영 구간 — 새로 선 결론은 모두 판정 유보
    _scan(client, admin, slug)
    held = [one for one in _mine(client, admin, slug) if not one["past"]]
    assert held and all(one["held"] for one in held), held
    assert notifications_of(client, member, "metric.insight") == []

    # 하나만 남기고 지운 뒤 자료가 들어온다 — 그 하나가 풀려 「새로」 가 되고, 나머지는 처음
    # 서는 것이라 함께 온다. 하나만 새로 서는 꼴을 보려고 다른 것은 「이미 선 것」 으로 둔다.
    keep = held[0]["id"]
    db.execute(
        text(
            "UPDATE metric_insights SET detail = detail - 'held' WHERE metric_id = (SELECT id "
            "FROM metric_defs WHERE slug = :s) AND id <> :keep"
        ),
        {"s": slug, "keep": uuid.UUID(keep)},
    )
    db.commit()
    _stamp(slug, source_through="2030-01-01")
    _scan(client, admin, slug)
    got = notifications_of(client, member, "metric.insight")
    released = [one for one in _mine(client, admin, slug) if one["id"] == keep]
    assert len(got) == 1 and released and released[0]["held"] is False, got
    assert got[0]["title"].endswith(": 새로 1건")
    assert got[0]["link"] == released[0]["link"], "한 건이면 그 분석 그 인자"


@pytest.mark.usefixtures("department_scope")
def test_알림_받기는_결론이_보이는_사람만_켜고_못_보게_되면_건너뛴다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    from tests.api.conftest import notifications_of

    _, slug = _setup(client, admin)
    missing = _watch(client, member, "no-such-metric")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == code("METRICS", 94)
    _scan(client, admin, slug)
    assert _watch(client, member, slug).status_code == 200  # 전역 셀뿐 — 보인다
    assert _watch(client, admin, slug).status_code == 200

    other = Workspace(slug=f"w-{uuid.uuid4().hex[:6]}", name="다른 부서(알림)")
    db.add(other)
    db.commit()
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert metric is not None
    db.execute(
        text(
            "UPDATE metric_values SET workspace_id = :ws WHERE ctid IN (SELECT ctid FROM "
            "metric_values WHERE metric_id = :m AND run_id = :r LIMIT 1)"
        ),
        {"ws": other.id, "m": metric.id, "r": metric.cells_run_id},
    )
    db.execute(text("DELETE FROM metric_insights WHERE metric_id = :m"), {"m": metric.id})
    db.commit()
    _scan(client, admin, slug)  # 모두 새로 선다 — 이제 member 는 이 지표의 결론을 못 본다
    assert notifications_of(client, member, "metric.insight") == []
    assert len(notifications_of(client, admin, "metric.insight")) == 1
    listed = _watching(client, member)
    assert [(one["slug"], one["visible"]) for one in listed] == [(slug, False)], (
        "켠 것은 남는다"
    )

    assert _watch(client, member, slug, on=False).json()["watching"] is False  # 끄기는 된다
    refused = _watch(client, member, slug)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == code("METRICS", 93)
