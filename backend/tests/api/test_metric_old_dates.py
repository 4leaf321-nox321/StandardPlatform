"""옛 날짜 하나가 추이 · 분석의 최근 자료를 밀어내지 않는다 — 2026-12-19 점검 F2.

연동 원천은 날짜를 모를 때 1970-01-01(.NET 원천은 0001-01-01)을 적는다. 그런 접수일 한
건이 일 단위 지표에 들어오면, 빈 기간을 0 으로 채운 기간 목록을 가장 이른 셀부터 펴다
상한(1만 기간)에서 멈춰 추이 · 홈 위젯 · 관리도 · 변화점 · 「눈여겨볼 것」 · 경보가 1970 ~
1997년만 보고 최근 자료를 말없이 버렸다. 순차 검정은 끊긴 기간 목록에 없는 코호트를 찾다
500 이었다.

지키는 것:

- 기간 목록은 **최근 쪽** 상한만큼이다. 범위를 안 주면 그 안의 첫 기록부터 그린다(줄은 첫
  기록부터다 — 잘린 자리부터 0 을 채우면 관리도의 기준이 0 으로 내려앉는다).
- 자를 때는 **마지막 기록 뒤의 빈 기간부터** 자른다 — 요청한 끝이 멀어도
  (`period_to=2100-01-01`) 기록을 버리지 않고, 잘린 앞을 좁혀 다시 물으면 그 앞의 기록이
  그려진다.
- 그리지 않은 앞의 기록은 추이가 `trimmed`(그때 `truncated` 도 참), 분석이 주의
  `earlier_excluded` 로 센다.
- 범위(`period_from`)를 주면 그 범위의 최근 쪽 상한만큼이고, 첫 점의 전기는 이미 읽은 셀에서
  낸다.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.metrics import query
from tests.api.conftest import Signed
from tests.api.test_metric_alerts import _sprt_world
from tests.api.test_metric_analysis import _analysis, _month, _plant
from tests.api.test_metrics import _define, _prop, _read
from tests.api.test_ontology import _make_type

#: 계산 시각 — 2026-12-14 까지 닫혔다.
WATERMARK = datetime(2026, 12, 15, tzinfo=UTC)
#: 최근 기록 — 2026-11-03 ~ 2026-12-10 의 38일, 날마다 4 · 5 · 6 건.
RECENT_FROM = date(2026, 11, 3)
RECENT_DAYS = 38


def _daily(client: TestClient, admin: Signed) -> str:
    """일 단위 「일별 접수 건수」 — 원천(`src`)으로 나눌 수 있다."""
    kind = _make_type(client, admin, label="접수", usage="log")
    _prop(client, admin, kind, "received", "접수일", data_type="date")
    _prop(client, admin, kind, "src", "원천", data_type="text")
    spec = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "day"},
        "dimensions": [{"name": "src", "address": "properties.src"}],
    }
    made = _define(client, admin, source=kind, spec=spec, label="일별 접수", recompute=False)
    return str(made["slug"])


def _recent() -> list[dict[str, Any]]:
    return [
        {
            "period": RECENT_FROM + timedelta(days=i),
            "dims": {"src": "erp"},
            "count": 4 + i % 3,
        }
        for i in range(RECENT_DAYS)
    ]


def test_일_단위_1970년_하나가_추이의_최근을_밀어내지_않는다(
    client: TestClient, admin: Signed
) -> None:
    slug = _daily(client, admin)
    old = {"period": date(1970, 1, 1), "dims": {"src": "legacy"}, "count": 1}
    _plant(slug, [old, *_recent()], WATERMARK)

    series = _read(client, admin, slug, "series")
    (line,) = series["lines"]
    points = line["points"]
    # 예전에는 1970-01-01 ~ 1997-05-18 의 1만 점이었고 최근 기록은 하나도 없었다.
    assert (points[0]["period"], points[-1]["period"]) == ("2026-11-03", "2026-12-10")
    assert len(points) == RECENT_DAYS
    assert sum(one["count"] for one in points) == sum(one["count"] for one in _recent())
    # 홈 위젯 · 문서 그림은 끝의 열두 기간을 그린다 — 0 만 그리지 않는다.
    assert all(one["count"] > 0 for one in points[-12:])
    assert series["truncated"] is True
    assert series["trimmed"] == {
        "max_periods": query.MAX_PERIODS,
        "periods_total": (date(2026, 12, 11) - date(1970, 1, 1)).days,
        "shown_from": "2026-11-03",
        "earliest": "1970-01-01",
        "dropped_cells": 1,
        "dropped_count": 1,
    }
    # 그린 첫 점의 전기는 0 이다 — 그 앞 기간은 기록 범위 안의 빈 기간이다.
    assert points[0]["prev"] == 0

    # 나눈 추이 — 기록이 모두 앞에 있는 선(legacy)은 서지 않는다.
    split = _read(client, admin, slug, "series", split="src")
    assert [one["key"] for one in split["lines"]] == ["erp"]
    assert split["trimmed"]["dropped_count"] == 1

    # 표는 셀을 그대로 싣는다 — 1970-01-01 셀은 거기서 「N건 보기」 로 찾는다.
    table = _read(client, admin, slug, by="period")
    assert "1970-01-01" in {one["period"] for one in table["cells"]}

    # 상한 안이면 그대로 — 잘림 표시가 없다.
    _plant(slug, _recent(), WATERMARK)
    whole = _read(client, admin, slug, "series")
    assert whole["trimmed"] is None and whole["truncated"] is False
    assert whole["lines"][0]["points"][0]["prev"] is None


def test_분석도_최근을_보고_그_앞은_주의로_말한다(client: TestClient, admin: Signed) -> None:
    slug = _daily(client, admin)
    old = {"period": date(1970, 1, 1), "dims": {"src": "legacy"}, "count": 3}
    _plant(slug, [old, *_recent()], WATERMARK)

    control = _analysis(client, admin, slug, "control")
    (chart,) = control["charts"]
    # 예전에는 1970 ~ 1997년의 1만 부분군만 보고 오늘을 못 봤다.
    assert (chart["points"][0]["when"], chart["points"][-1]["when"]) == (
        "2026-11-03",
        "2026-12-10",
    )
    # 잘린 자리부터 0 을 채우지 않는다 — 그러면 중심이 0 가까이 내려앉아 모두 신호였다.
    assert chart["signals"] == 0 and chart["center"] == pytest.approx(5.0, abs=0.2)
    caveats = {one["code"]: one for one in control["caveats"]}
    assert caveats["earlier_excluded"]["count"] == 3
    assert caveats["earlier_excluded"]["level"] == "warn"
    assert "1970-01-01" in caveats["earlier_excluded"]["message"]

    changes = _analysis(client, admin, slug, "changes")
    caveats = {one["code"]: one for one in changes["caveats"]}
    assert caveats["earlier_excluded"]["count"] == 3

    profile = _analysis(client, admin, slug, "profile", dim="src", value="erp")
    assert profile["points"][0]["period"] == "2026-11-03"
    caveats = {one["code"]: one for one in profile["caveats"]}
    assert caveats["earlier_excluded"]["count"] == 3


def test_범위를_주면_끝의_빈_날부터_자르고_그_범위의_최근_쪽_상한만큼(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """상한을 20 기간으로 줄여 — 범위를 주면 **마지막 기록 뒤의 빈 날부터** 자르고 그 범위의
    최근 쪽 20일이며, 첫 점의 전기는 이미 읽은 셀(잘린 앞)에서 낸다. 끝의 빈 날을 남기고 앞을
    자르면 요청한 끝이 멀수록 기록이 더 많이 버려졌다(2026-12-19 점검의 반박 검토)."""
    monkeypatch.setattr(query, "MAX_PERIODS", 20, raising=False)
    slug = _daily(client, admin)
    old = {"period": date(2026, 8, 1), "dims": {"src": "legacy"}, "count": 2}
    _plant(slug, [old, *_recent()], WATERMARK)

    # 「앞까지」 — 12-31 앞까지, 152일. 마지막 기록(12-10) 뒤의 21일은 그리지 않는다.
    ranged = _read(
        client, admin, slug, "series", period_from="2026-08-01", period_to="2026-12-31"
    )
    (line,) = ranged["lines"]
    points = line["points"]
    assert (points[0]["period"], points[-1]["period"], len(points)) == (
        "2026-11-21",
        "2026-12-10",
        20,
    )
    # 11-20 은 RECENT_FROM 의 17일 뒤 — 4 + 17 % 3 = 6 건.
    assert points[0]["prev"] == 6
    assert points[-1]["count"] == 4 + 37 % 3
    trimmed = ranged["trimmed"]
    assert (trimmed["max_periods"], trimmed["periods_total"]) == (20, 152)
    assert (trimmed["shown_from"], trimmed["earliest"]) == ("2026-11-21", "2026-08-01")
    # 08-01 하나와 11-03 ~ 11-20 의 18일.
    assert trimmed["dropped_cells"] == 19
    assert trimmed["dropped_count"] == 2 + sum(4 + i % 3 for i in range(18))

    # 범위를 안 주어도 같은 20일(그 안의 첫 기록 11-21 부터).
    shown = _read(client, admin, slug, "series")
    assert shown["lines"][0]["points"][0]["period"] == "2026-11-21"
    assert shown["trimmed"]["dropped_count"] == trimmed["dropped_count"]


def test_먼_끝을_주어도_기록을_버리지_않는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """요청한 끝이 기록보다 훨씬 뒤면 — 일 단위 `period_to=2100-01-01` · `9999-12-31`, 월 단위
    `period_to=3000-01-01` · 먼 과거부터의 범위 — 끝에서 상한(1만 기간)만큼 남긴 기간이 모두 빈
    기간이라 기록을 전부 「그 앞」 으로 버렸다(2026-12-19 점검의 반박 검토 — 0.4.124 는 모두
    그렸다). 끝의 빈 기간부터 자르므로 기록이 모두 그려진다."""
    daily = _daily(client, admin)
    _plant(daily, _recent(), WATERMARK)
    expected = sum(one["count"] for one in _recent())

    def counted(series: dict[str, Any]) -> tuple[int, str]:
        (line,) = series["lines"]
        return sum(one["count"] for one in line["points"]), line["points"][-1]["period"]

    for params in (
        {"period_to": "2100-01-01"},
        {"period_to": "9999-12-31"},
        {"period_from": "2026-11-01", "period_to": "2100-01-01"},
        {"period_from": "2026-11-01", "period_to": "9999-12-31"},
    ):
        got = _read(client, admin, daily, "series", **params)
        assert counted(got) == (expected, "2026-12-10"), params
        assert got["trimmed"] is None and got["truncated"] is False, params

    kind = _make_type(client, admin, label="월별 접수", usage="log")
    _prop(client, admin, kind, "received", "접수일", data_type="date")
    spec = {"measure": "count", "time": {"address": "properties.received", "grain": "month"}}
    monthly = str(
        _define(client, admin, source=kind, spec=spec, label="월별", recompute=False)["slug"]
    )
    _plant(
        monthly,
        [{"period": _month(date(2025, 1, 1), i), "dims": {}, "count": 3} for i in range(23)],
        WATERMARK,
    )
    for params in ({"period_to": "3000-01-01"}, {"period_to": "9000-01-01"}):
        got = _read(client, admin, monthly, "series", **params)
        assert counted(got) == (69, "2026-11-01"), params
        assert got["trimmed"] is None, params
    # 범위가 상한을 넘어도(1000 ~ 2100년, 13,200달 — 상한을 30 으로 줄여 응답을 작게) 끝의
    # 빈 달부터 자르면 기록은 모두 든다 — 그린 30달 앞에는 기록이 없다고(`dropped_count` 0)
    # 말한다.
    monkeypatch.setattr(query, "MAX_PERIODS", 30, raising=False)
    wide = _read(
        client, admin, monthly, "series", period_from="1000-01-01", period_to="2100-01-01"
    )
    assert counted(wide) == (69, "2026-11-01")
    assert wide["lines"][0]["points"][0]["period"] == "2024-06-01"
    assert (wide["trimmed"]["periods_total"], wide["trimmed"]["dropped_count"]) == (13_200, 0)


def test_잘린_앞은_안내대로_좁혀_다시_물으면_그려진다(
    client: TestClient, admin: Signed
) -> None:
    """추이가 `trimmed.shown_from` 부터만 그렸을 때, 안내(MCP · GUIDE · 화면)대로
    `period_to` 를 그날로(`period_from` 과 함께) 좁혀 다시 물으면 그 앞의 기록이 그려진다 —
    예전에는 다시 물어도 요청한 끝에서 상한만큼 남겨 1970 기록이 끝내 나오지 않았다
    (2026-12-19 점검의 반박 검토)."""
    slug = _daily(client, admin)
    old = {"period": date(1970, 1, 1), "dims": {"src": "legacy"}, "count": 1}
    _plant(slug, [old, *_recent()], WATERMARK)
    trimmed = _read(client, admin, slug, "series")["trimmed"]
    assert (trimmed["shown_from"], trimmed["earliest"]) == ("2026-11-03", "1970-01-01")

    for params in (
        {"period_to": trimmed["shown_from"]},
        {"period_from": trimmed["earliest"], "period_to": trimmed["shown_from"]},
    ):
        again = _read(client, admin, slug, "series", **params)
        (line,) = again["lines"]
        found = [(one["period"], one["count"]) for one in line["points"] if one["count"]]
        assert found == [("1970-01-01", 1)], params
        assert again["trimmed"] is None, params


def test_순차_검정은_옛_코호트_하나로_500_이_아니다(client: TestClient, admin: Signed) -> None:
    """새 모델에 판매일 0001-01-01 코호트(대수도 있다)가 섞였다 — 끊긴 기간 목록에 없는 최근
    코호트를 찾다 500 이었다. 그 코호트는 견주지 않고 세며, 결론은 그것이 없을 때와 같다."""
    w, cases, plant = _sprt_world(client, admin)
    plant(4)  # 두 배 — 셋째 기간에 「나쁨」
    params = {"target": w["s_base"], "reference": w["a_base"], "compact": "true"}
    clean = _analysis(client, admin, cases["slug"], "sprt", **params)
    assert clean["decision"] == "worse"

    sales_slug = cases["spec"]["denominator"]["metric"]
    ancient = date(1, 1, 1)
    watermark = datetime(2028, 2, 15, tzinfo=UTC)
    _plant(
        sales_slug,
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
        ]
        + [
            {
                "period": ancient,
                "dims": {"base_model": w["s_base"]},
                "count": 1,
                "value_count": 1,
                "sum": 1000.0,
            }
        ],
        watermark,
    )
    plant_cells = _sprt_cells(w)
    dims_s = {"base_model": w["s_base"], "symptom": "소음", "factory": "F1"}
    plant_cells += [
        {
            "period": _month(ancient, age),
            "cohort": ancient,
            "age": age,
            "dims": dims_s,
            "count": 5,
        }
        for age in range(3)
    ]
    _plant(cases["slug"], plant_cells, watermark)

    found = _analysis(client, admin, cases["slug"], "sprt", **params)
    assert (found["decision"], found["decided_at"]) == (clean["decision"], clean["decided_at"])
    assert found["observed"] == clean["observed"]
    caveats = {one["code"]: one for one in found["caveats"]}
    assert caveats["earlier_excluded"]["count"] == 15
    assert found["excluded"]["earlier"] == 15


def test_순차_검정은_모든_코호트가_상한_앞이어도_500_이_아니다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """볼 기간(닫힌 마지막 경과까지)이 상한보다 길어, 끝에서 상한만큼 남긴 창이 모든 코호트의
    시작보다 뒤면 견줄 코호트가 하나도 남지 않아 첫 코호트를 찾다 IndexError(500)였다 — 지금은
    경과의 상한(2,401)이 기간 상한(1만)보다 작아 닿지 않지만 지켜 둔다(2026-12-19 점검의 반박
    검토). 기간 상한을 1 로 줄여 그 모양을 만든다 — 견줄 것이 없고 그 기록 수를 주의로
    말한다."""
    monkeypatch.setattr(query, "MAX_PERIODS", 1, raising=False)
    w, cases, _ = _sprt_world(client, admin)
    # 계산 시각을 넉 달 뒤로 — 마지막 코호트(2027-12)도 2028-05 까지 닫혀, 볼 기간의 끝에서 1
    # 기간 남긴 창(2028-05)이 모든 코호트의 시작보다 뒤다.
    _plant(cases["slug"], _sprt_cells(w), datetime(2028, 6, 15, tzinfo=UTC))
    params = {"target": w["s_base"], "reference": w["a_base"], "compact": "true"}
    found = _analysis(client, admin, cases["slug"], "sprt", **params)
    assert (found["decision"], found["looks"], found["observed"]) == ("continue", [], 0.0)
    caveats = {one["code"]: one for one in found["caveats"]}
    assert caveats["earlier_excluded"]["count"] == found["excluded"]["earlier"] > 0


def _sprt_cells(w: dict[str, Any]) -> list[dict[str, Any]]:
    """`_sprt_world` 의 `plant(4)` 와 같은 셀 — 전작 A 는 경과마다 2건, 새 모델 S 는 4건."""
    dims_a = {"base_model": w["a_base"], "symptom": "소음", "factory": "F1"}
    dims_s = {"base_model": w["s_base"], "symptom": "소음", "factory": "F1"}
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
                    "count": 4,
                }
            )
    return cells
