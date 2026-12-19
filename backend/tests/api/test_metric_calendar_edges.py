"""지표가 달력 끝(1 ~ 9999년)의 날짜를 견딘다 — 2026-12-19 점검 F1.

「종료 없음」 · 「무기한」 을 9999-12-31 로 적는 일이 흔하다. 그 값 하나가 시간 칸 · 날짜
기준에 있으면 9999년의 마지막 기간의 다음 기간을 셀 때 넘쳐(ValueError · OverflowError)
지표 정의의 미리 보기 · 만들기, 추이 · 표 · 나눈 추이 · 거른 읽기, 분석(관리도 · 변화점 ·
컷인 · 프로필)이 모두 500 이었다. `period_to=9999-12-31`(「끝 없이」) ·
`period_from=0001-01-01` 도 같았다.

지키는 것:

- 9999년의 마지막 기간은 **끝이 열린 기간**이다 — 건 보기는 `gte` 하나, 닫히지 않는다.
- 추이 · 분석 줄의 끝은 **그럴듯한 해(2099년까지) 안의 마지막 기간**이다 — 그 뒤 기간은 그리지
  않고 머리의 `later_count`(분석은 주의 `later_excluded`)로 따로 센다. 표는 셀을 그대로 싣는다.
- 지표 정의의 계획은 끝(`period_to`)을 비우고 경고로 말한다.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from tests.api.conftest import Signed
from tests.api.test_metric_analysis import _analysis, _month, _monthly, _plant
from tests.api.test_metrics import _define, _listed, _prop, _read, _world
from tests.api.test_ontology import _make_object, _make_type


def _contracts(client: TestClient, admin: Signed) -> str:
    """계약 넷(2026-01 ~ 03 에 끝난다)과 「종료 없음」 9999-12-31 둘 — 계약일은 모두 2026년."""
    kind = _make_type(client, admin, label="계약", usage="log")
    _prop(client, admin, kind, "ends", "유효 종료일", data_type="date")
    _prop(client, admin, kind, "signed", "계약일", data_type="date")
    _prop(client, admin, kind, "grade", "등급", data_type="text")
    rows = [
        ("2026-01-10", "2026-01-05", "일반"),
        ("2026-02-10", "2026-01-20", "일반"),
        ("2026-02-20", "2026-02-03", "일반"),
        ("2026-03-05", "2026-03-01", "일반"),
        ("9999-12-31", "2026-02-15", "무기한"),
        ("9999-12-31", "2026-03-15", "무기한"),
    ]
    for index, (ends, signed, grade) in enumerate(rows):
        _make_object(
            client,
            admin,
            kind,
            label=f"계약{index}",
            properties={"ends": ends, "signed": signed, "grade": grade},
        )
    return kind


def test_종료_없음_9999년을_시간_칸으로_둔_지표를_만들고_읽는다(
    client: TestClient, admin: Signed
) -> None:
    kind = _contracts(client, admin)
    spec = {
        "measure": "count",
        "time": {"address": "properties.ends", "grain": "month"},
        "dimensions": [{"name": "grade", "address": "properties.grade"}],
    }
    # 계획 — 예전에는 원천 시간 칸의 최댓값(9999-12)의 다음 기간을 세다 500 이라 지표를 저장할
    # 수 없었다. 끝을 비우고 경고로 말한다.
    planned = client.post(
        "/api/metrics/plan",
        json={"source_type_slug": kind, "spec": spec},
        headers=admin.headers,
    )
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert plan["ok"] is True, plan
    assert (plan["period_from"], plan["period_to"]) == ("2026-01-01", None)
    # 조건은 2100-01-01 부터(그날 포함)라 「뒤」 가 아니라 「이후」 다.
    assert any("2100년 이후입니다" in one for one in plan["warnings"]), plan["warnings"]

    slug = _define(client, admin, source=kind, spec=spec, label="만료 건수")["slug"]

    # 추이 — 끝은 그럴듯한 해 안의 마지막 기간, 9999 는 그 뒤로 따로 센다.
    series = _read(client, admin, slug, "series")
    (line,) = series["lines"]
    assert [one["period"] for one in line["points"]] == [
        "2026-01-01",
        "2026-02-01",
        "2026-03-01",
    ]
    assert [one["count"] for one in line["points"]] == [1, 2, 1]
    assert (series["later_count"], series["later_from"]) == (2, "2100-01-01")
    # 나눈 추이도 같다 — 9999 만 있는 선은 그릴 점이 없다.
    split = _read(client, admin, slug, "series", split="grade")
    assert {one["label"] for one in split["lines"]} == {"일반"}
    assert split["later_count"] == 2

    # 표는 셀을 그대로 — 9999 의 건 보기는 끝이 열린 범위(`gte` 하나), 닫히지 않는다.
    table = _read(client, admin, slug, by="period")
    cells = {one["period"]: one for one in table["cells"]}
    endless = cells["9999-12-01"]
    assert endless["count"] == 2 and endless["closed"] is False
    params = endless["drill"]["params"]
    assert params["f.ends.gte"] == "9999-12-01" and "f.ends.lt" not in params
    assert _listed(client, admin, kind, params) == 2
    assert table["later_count"] == 0

    # 「끝 없이」 를 9999-12-31 로 주어도 — 끝이 열린 것과 같다.
    whole = _read(client, admin, slug, by="period", period_to="9999-12-31")
    assert "9999-12-01" in {one["period"] for one in whole["cells"]}
    endless_series = _read(client, admin, slug, "series", period_to="9999-12-31")
    assert endless_series["later_count"] == 2
    for grain_end in ("9999-12-15", "9999-10-01"):
        assert _read(client, admin, slug, by="period", period_to=grain_end)["cells"]

    # 그 뒤만 보면(시작을 2100년 뒤로) 그것이 줄이다.
    later = _read(client, admin, slug, by="period", period_from="2100-01-01")
    assert [one["period"] for one in later["cells"]] == ["9999-12-01"]


def test_2100년_뒤의_끝은_일_단위에서도_끝이_열린_것과_같다(
    client: TestClient, admin: Signed
) -> None:
    """일 단위는 `period_to=9999-12-31` 이 기간 경계 그대로라(`_ceil_period`) 명시한 끝으로
    남아, 그 뒤(2100년부터)를 세지 않고 기간 상한의 최근 쪽(9972 ~ 9999년)만 남겨 추이가 비었다
    (2026-12-19 점검의 반박 검토 — MCP 안내는 「9999-12-31 도 받는다 — 끝이 열린 것과 같다」
    였다). 2100년 뒤의 끝은 끝이 열린 것과 같다 — 끝이 없을 때와 같은 점 · 같은 「그 뒤」.

    그 끝이 읽기에 그대로 남으면 `period < 9999-12-31` 이라 그날의 셀(「종료 없음」 을
    9999-12-31 로 적은 기록 — `later_count` 가 알리려는 바로 그것)이 그 뒤의 수에서도 표에서도
    빠졌다(2026-12-19 재점검)."""
    kind = _make_type(client, admin, label="보증", usage="log")
    _prop(client, admin, kind, "ends", "만료일", data_type="date")
    spec = {"measure": "count", "time": {"address": "properties.ends", "grain": "day"}}
    slug = _define(client, admin, source=kind, spec=spec, label="일별 만료", recompute=False)[
        "slug"
    ]
    recent = [
        {"period": date(2026, 11, 3) + timedelta(days=i), "dims": {}, "count": 5}
        for i in range(38)
    ]
    typo = {"period": date(2999, 5, 1), "dims": {}, "count": 2}  # 먼 미래 오타
    endless = {"period": date(9999, 12, 31), "dims": {}, "count": 3}  # 「종료 없음」
    _plant(slug, [*recent, typo, endless], datetime(2026, 12, 15, tzinfo=UTC))

    def points(series: dict[str, Any]) -> list[tuple[str, int]]:
        (line,) = series["lines"]
        return [(one["period"], one["count"]) for one in line["points"]]

    plain = _read(client, admin, slug, "series")
    assert len(points(plain)) == 38 and sum(count for _, count in points(plain)) == 190
    assert (plain["later_count"], plain["later_from"]) == (5, "2100-01-01")
    for params in (
        {"period_to": "9999-12-31"},
        {"period_to": "3000-01-01"},
        {"period_from": "2026-11-03", "period_to": "9999-12-31"},
    ):
        far = _read(client, admin, slug, "series", **params)
        assert points(far) == points(plain), params
        assert (far["later_count"], far["later_from"], far["trimmed"]) == (
            5,
            "2100-01-01",
            None,
        ), params
    # 표도 끝이 없을 때와 같다 — 「종료 없음」 의 그날 셀을 싣는다.
    table = _read(client, admin, slug, by="period", period_to="9999-12-31")
    cells = {one["period"]: one["count"] for one in table["cells"]}
    assert (cells.get("2999-05-01"), cells.get("9999-12-31")) == (2, 3), cells
    # 그럴듯한 해 안의 끝(2100-01-01 앞까지)은 명시한 끝 그대로다 — 그 뒤를 읽지 않는다.
    inside = _read(client, admin, slug, by="period", period_to="2100-01-01")
    assert max(one["period"] for one in inside["cells"]) == "2026-12-10", inside["cells"]


def test_코호트도_2100년_뒤의_끝은_끝이_열린_것과_같다(
    client: TestClient, admin: Signed
) -> None:
    """`cohort_to=3000-01-01` 처럼 그럴듯한 해 뒤의 끝을 주면 명시한 끝으로 남아, 판매일 오타
    코호트(2999-05) 하나가 행렬의 끝이 되고 상한 안의 최근 코호트가 그 근처만 남아 실제
    코호트를 모두 버렸다(2026-12-19 점검의 반박 검토와 같은 모양). 끝이 없을 때와 같다."""
    kind = _make_type(client, admin, label="판매 기록", usage="log")
    _prop(client, admin, kind, "received", "접수일", data_type="date")
    _prop(client, admin, kind, "sold", "판매일", data_type="date")
    spec = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "cohort": {"address": "properties.sold", "grain": "month"},
    }
    slug = _define(
        client, admin, source=kind, spec=spec, label="판매 후 인입", recompute=False
    )["slug"]
    starts = [_month(date(2026, 1, 1), i) for i in range(6)]
    cells: list[dict[str, Any]] = [
        {"period": _month(start, age), "cohort": start, "age": age, "dims": {}, "count": 1}
        for start in starts
        for age in range(3)
    ]
    typo = date(2999, 5, 1)
    cells.append({"period": typo, "cohort": typo, "age": 0, "dims": {}, "count": 4})
    # 판매일 「종료 없음」 — 그 뒤의 끝(3000-01-01)보다도 뒤라, 그 끝이 읽기에 남던 때는 이
    # 코호트를 읽지 않아 `later_count` 에서 빠졌다(2026-12-19 재점검).
    endless = date(9999, 12, 1)
    cells.append({"period": endless, "cohort": endless, "age": 0, "dims": {}, "count": 3})
    _plant(slug, cells, datetime(2026, 12, 15, tzinfo=UTC))

    plain = _read(client, admin, slug, "cohort")
    far = _read(client, admin, slug, "cohort", cohort_to="3000-01-01")
    endless_to = _read(client, admin, slug, "cohort", cohort_to="9999-12-31")
    for found in (plain, far, endless_to):
        assert [one["cohort"] for one in found["rows"]] == [one.isoformat() for one in starts]
        assert found["ages"] == [0, 1, 2]
        assert (found["later_count"], found["later_from"], found["trimmed"]) == (
            7,
            "2100-01-01",
            None,
        )
        assert found["truncated"] is False


def test_날짜_기준의_9999년_값으로_표_나눈_추이_거른_읽기가_멈추지_않는다(
    client: TestClient, admin: Signed
) -> None:
    kind = _contracts(client, admin)
    spec = {
        "measure": "count",
        "time": {"address": "properties.signed", "grain": "month"},
        "dimensions": [{"name": "ends", "address": "properties.ends", "grain": "year"}],
    }
    slug = _define(client, admin, source=kind, spec=spec, label="계약 건수")["slug"]

    table = _read(client, admin, slug, dims="ends")
    cells = {one["dims"]["ends"]: one for one in table["cells"]}
    endless = cells["9999-01-01"]
    assert endless["count"] == 2
    params = endless["drill"]["params"]
    assert params["f.ends.gte"] == "9999-01-01" and "f.ends.lt" not in params
    assert _listed(client, admin, kind, params) == 2
    ordinary = cells["2026-01-01"]["drill"]["params"]
    assert (ordinary["f.ends.gte"], ordinary["f.ends.lt"]) == ("2026-01-01", "2027-01-01")

    split = _read(client, admin, slug, "series", split="ends")
    assert {line["key"] for line in split["lines"]} == {"2026-01-01", "9999-01-01"}
    picked = _read(client, admin, slug, by="period", **{"d.ends": "9999-01-01"})
    assert sum(one["count"] for one in picked["cells"]) == 2


def test_달력의_처음_0001년은_전년_동기가_빈다(client: TestClient, admin: Signed) -> None:
    """.NET 기본값 0001-01-01 — 전년 동기 · 범위 앞의 한 해를 구하다 0년을 만들어 500
    이었다."""
    kind = _make_type(client, admin, label="옛 기록", usage="log")
    _prop(client, admin, kind, "made", "만든 날", data_type="date")
    for index, made in enumerate(("0001-01-15", "0001-02-10")):
        _make_object(client, admin, kind, label=f"옛 기록{index}", properties={"made": made})
    spec = {"measure": "count", "time": {"address": "properties.made", "grain": "month"}}
    slug = _define(client, admin, source=kind, spec=spec, label="옛 건수")["slug"]

    series = _read(client, admin, slug, "series")
    (line,) = series["lines"]
    assert [one["period"] for one in line["points"]] == ["0001-01-01", "0001-02-01"]
    assert [one["yoy"] for one in line["points"]] == [None, None]
    ranged = _read(
        client, admin, slug, "series", period_from="0001-01-01", period_to="0001-03-01"
    )
    assert [one["count"] for one in ranged["lines"][0]["points"]] == [1, 1]
    assert _read(client, admin, slug, by="period", period_from="0001-01-01")["cells"]


def test_분석은_9999년_기간을_줄에_싣지_않고_주의로_말한다(
    client: TestClient, admin: Signed
) -> None:
    """월 인입률(분모 판매 대수) — 2026-01 ~ 2027-02 의 열넉 달과 9999-12 셀 하나. 계산은
    2027-03-15 라 2027-01 까지 닫혔다."""
    w = _world(client, admin)
    sales, monthly = _monthly(client, admin, w)
    first, watermark = date(2026, 1, 1), datetime(2027, 3, 15, tzinfo=UTC)
    dims = {"base_model": w["s_base"]}
    counts = [100] * 6 + [60] * 6 + [60, 60]
    endless = date(9999, 12, 1)
    _plant(
        monthly["slug"],
        [
            {"period": _month(first, i), "dims": dims, "count": one}
            for i, one in enumerate(counts)
        ]
        + [{"period": endless, "dims": dims, "count": 3}],
        watermark,
    )
    unit: dict[str, Any] = {"count": 1, "value_count": 1, "sum": 20000.0}
    _plant(
        sales["slug"],
        [{"period": _month(first, i), "dims": dims, **unit} for i in range(len(counts))]
        + [{"period": endless, "dims": dims, **unit}],
        watermark,
    )

    series = _read(client, admin, monthly["slug"], "series")
    assert series["lines"][0]["points"][-1]["period"] == "2027-02-01"
    assert series["later_count"] == 3

    model = {"d.base_model": w["s_base"]}
    for recipe, extra in (
        ("control", model),
        ("changes", model),
        ("cutin", {"at": "2026-07-01", **model}),
        ("profile", {"dim": "base_model", "value": w["s_base"]}),
    ):
        found = _analysis(client, admin, monthly["slug"], recipe, **extra)
        caveats = {one["code"]: one for one in found["caveats"]}
        assert "later_excluded" in caveats, (recipe, sorted(caveats))
        assert caveats["later_excluded"]["count"] == 3, recipe
        assert "2100년부터" in caveats["later_excluded"]["message"]

    # 컷인은 그대로 센다 — 9999 셀이 앞뒤 어느 쪽에도 들지 않는다.
    cut = _analysis(client, admin, monthly["slug"], "cutin", at="2026-07-01", **model)
    assert cut["before"]["count"] == 600 and cut["after"]["subgroups"] == 7
