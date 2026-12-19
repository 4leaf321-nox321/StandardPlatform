"""지표의 상한 — 실제 셀로 막는다(ADR 0023).

지키는 것: 표본이 전부일 때(기록이 표본보다 적다) 계획의 셀 어림이 **계산의 실제 셀 수와 같다**
(여러 값 기준의 펼침 · 코호트 · 참조 너머 기준까지) · 계산이 실제로 상한을 넘으면 그 계산을
버리고 옛 값을 둔다 · 기준은 여덟까지 · 화면에 돌려주는 읽기 상한과 분석이 받는 상한이 따로다 ·
코호트 행렬이 펴는 칸(코호트 x 경과)도 읽기 상한 안이다.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.conftest import Signed, finish_job
from tests.api.test_metric_analysis import _analysis
from tests.api.test_metrics import _cases_spec, _define, _read, _sales_spec, _world
from tests.api.test_ontology import _make_object


def _plan(
    client: TestClient, admin: Signed, source: str, spec: dict[str, Any]
) -> dict[str, Any]:
    got = client.post(
        "/api/metrics/plan",
        json={"source_type_slug": source, "spec": spec},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_표본이_전부면_계획의_셀_어림이_실제_셀과_같다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    parts = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "dimensions": [
            {"name": "part", "address": "properties.parts"},
            {"name": "base_model", "address": "ref.model.base"},
        ],
    }
    for source, spec in [
        (w["sales"], _sales_spec()),
        (w["case"], _cases_spec(sales["slug"])),
        (w["case"], parts),
    ]:
        plan = _plan(client, admin, source, spec)
        assert plan["ok"], plan["errors"]
        made = _define(client, admin, source=source, spec=spec)
        assert plan["estimated_cells"] == made["cells"], (spec, plan["estimated_cells"])


def test_계산이_상한을_넘으면_그_계산을_버리고_옛_값을_둔다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    w = _world(client, admin)
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    cases = _define(client, admin, source=w["case"], spec=_cases_spec(sales["slug"]))
    before = cases["current_run_id"]
    assert cases["cells"] > 2
    counted = sum(one["count"] for one in _read(client, admin, cases["slug"])["cells"])
    monkeypatch.setattr(get_settings(), "metrics_max_cells", 2)
    job = client.post(f"/api/metrics/{cases['slug']}/recompute", headers=admin.headers)
    assert job.status_code == 202, job.text
    done = finish_job(client, admin, job.json())
    assert done["status"] == "failed"
    after = client.get(f"/api/metrics/{cases['slug']}", headers=admin.headers).json()
    assert after["current_run_id"] == before and after["cells"] == cases["cells"]
    assert after["last_status"] == "failed"
    assert "METRICS-0012" in after["last_error"] and "옛 값" in after["last_error"]
    # 옛 값은 그대로 읽힌다.
    assert sum(one["count"] for one in _read(client, admin, cases["slug"])["cells"]) == counted


def test_기준은_여덟까지(client: TestClient, admin: Signed) -> None:
    w = _world(client, admin)
    addresses = [
        "properties.symptom",
        "properties.factory",
        "ref.model.base",
        "properties.cost",
        "status",
        "workspace",
        "created_year",
        "label",
        "key",
    ]
    eight = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "dimensions": [
            {"name": f"d{index}", "address": one} for index, one in enumerate(addresses[:8])
        ],
    }
    plan = _plan(client, admin, w["case"], eight)
    assert plan["ok"], plan["errors"]
    nine = {
        **eight,
        "dimensions": [
            {"name": f"d{index}", "address": one} for index, one in enumerate(addresses)
        ],
    }
    got = client.post(
        "/api/metrics/plan",
        json={"source_type_slug": w["case"], "spec": nine},
        headers=admin.headers,
    )
    assert got.status_code == 422


def test_화면_읽기_상한과_분석이_받는_상한은_따로다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    w = _world(client, admin)
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    cases = _define(client, admin, source=w["case"], spec=_cases_spec(sales["slug"]))
    whole = _read(client, admin, cases["slug"], dims="symptom")
    assert not whole["truncated"] and len(whole["cells"]) > 1
    monkeypatch.setattr(get_settings(), "metrics_max_read_cells", 1)
    table = _read(client, admin, cases["slug"], dims="symptom")
    assert table["truncated"] and len(table["cells"]) == 1
    # 분석은 계산하려고 받는 상한(20만)을 쓴다 — 화면 상한에 잘리지 않는다.
    pareto = _analysis(client, admin, cases["slug"], "pareto", dim="symptom")
    assert pareto["total"] == whole["total_count"] and not pareto["truncated"]


def test_코호트_행렬이_펴는_칸도_읽기_상한_안이다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """판매일이 오래된 기록 하나가 코호트 x 경과를 가장 오래된 코호트부터 가장 긴 경과까지
    빈틈없이 펴게 했다 — 읽기 상한은 읽는 셀만 잘라, 판매일 1900-01-01 하나면 약 230만 칸에
    칸마다 건 보기 조건까지 만들어 요청 하나가 수 GB 를 잡았다(2026-12-19 점검). 펴는 칸도
    상한 안이고, 넘으면 최근 코호트 · 앞쪽 경과만 남기며 잘렸다고 말한다. 큰 입력을 실제로
    펴지 않게 작은 상한으로 본다."""
    from app.config import get_settings

    w = _world(client, admin)
    # 판매일을 잘못 넣은 기록 하나 — 2025-01 코호트의 14개월째.
    _make_object(
        client,
        admin,
        w["case"],
        label="옛 판매일",
        properties={
            "model": w["s1"],
            "received": "2026-03-10",
            "sold": "2025-01-10",
            "symptom": "소음",
            "parts": [],
            "factory": "F1",
        },
    )
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    cases = _define(client, admin, source=w["case"], spec=_cases_spec(sales["slug"]))
    asked = {"cumulative": "true", "cohort_to": "2026-03-01"}
    # 상한 안이면 그대로 편다 — 2025-01 ~ 2026-02 의 14 코호트 x 경과 0 ~ 14.
    whole = _read(client, admin, cases["slug"], "cohort", **asked)
    assert len(whole["rows"]) == 14 and whole["ages"] == list(range(15))
    assert not whole["truncated"] and whole.get("trimmed") is None

    monkeypatch.setattr(get_settings(), "metrics_max_read_cells", 20)
    cut = _read(client, admin, cases["slug"], "cohort", **asked)
    assert len(cut["rows"]) * len(cut["ages"]) <= 20
    assert sum(len(one["cells"]) for one in cut["rows"]) <= 20
    # 최근 코호트 · 앞쪽 경과를 셀이 있는 범위 안에서 남긴다 — 빈 2025-02 ~ 12 는 싣지 않아,
    # 옛 판매일 하나를 뺀 원래 모양 그대로다.
    rows = {one["label"]: one for one in cut["rows"]}
    assert list(rows) == ["2026-01", "2026-02"] and cut["ages"] == [0, 1, 2]
    assert [one["count"] for one in rows["2026-01"]["cells"]] == [1, 1, 1]
    assert [one["cumulative"] for one in rows["2026-01"]["cells"]] == [1.0, 2.0, 3.0]
    assert [one["count"] for one in rows["2026-02"]["cells"]] == [1, 1, 0]
    assert rows["2026-01"]["denominator"] == 300.0
    assert rows["2026-01"]["cells"][2]["ratio"] == 1.0
    # 잘렸다고 말한다 — 자르기 전의 칸 수와 싣지 않은 칸의 기록 수.
    assert cut["truncated"] is True
    assert cut["trimmed"] == {
        "max_cells": 20,
        "cohorts_total": 14,
        "ages_total": 15,
        "dropped_cells": 1,
        "dropped_count": 1,
    }


def test_코호트_읽기가_상한에_닿으면_최근_코호트부터_온전히_싣는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """읽기 상한은 차례 없이 아무 셀이나 남겨, 행렬에 뒤쪽 경과가 빠진 코호트가 0 으로 섞였다.
    최근 코호트 · 앞쪽 경과부터 읽고, 끊긴 가장 오래된 코호트는 싣지 않는다."""
    from app.config import get_settings

    w = _world(client, admin)
    sales = _define(client, admin, source=w["sales"], spec=_sales_spec(), label="판매 대수")
    cases = _define(client, admin, source=w["case"], spec=_cases_spec(sales["slug"]))
    # 2026-02 코호트 경과 0 · 1, 2026-01 코호트 경과 0 · 1 · 2 — 셋까지만 읽으면 2026-01 이
    # 끊긴다.
    monkeypatch.setattr(get_settings(), "metrics_max_read_cells", 3)
    cut = _read(
        client, admin, cases["slug"], "cohort", cumulative="true", cohort_to="2026-03-01"
    )
    assert cut["truncated"] is True
    assert [one["label"] for one in cut["rows"]] == ["2026-02"]
    assert [one["count"] for one in cut["rows"][0]["cells"]] == [1, 1]
    # 범위를 주어도 못 읽은 앞쪽 코호트를 0 으로 채우지 않는다.
    ranged = _read(
        client,
        admin,
        cases["slug"],
        "cohort",
        cumulative="true",
        cohort_from="2025-10-01",
        cohort_to="2026-03-01",
    )
    assert [one["label"] for one in ranged["rows"]] == ["2026-02"]
