"""코호트 행렬이 펴는 칸의 상한(`query.cohort_window`)과 날짜를 펴지 않는 기간 셈
(`query.periods_between`) — DB 없음.

판매일을 모르는 기록 하나가 1900-01-01 · 0001-01-01 로 들어 있으면 코호트 x 경과가 가장 오래된
코호트부터 가장 긴 경과까지 펴져 요청 하나가 수 GB 를 잡았다(2026-12-19 점검). 칸이 읽기
상한(2만)을 넘지 않는지를 셈으로만 본다 — 큰 행렬을 실제로 펴지 않는다.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.modules.metrics import query


@pytest.mark.parametrize(
    ("start", "stop", "grain", "count"),
    [
        (date(2026, 1, 1), date(2026, 3, 1), "month", 2),
        # 판매일 1900-01-01 하나 — 2026-10 까지 1,522 코호트.
        (date(1900, 1, 1), date(2026, 11, 1), "month", 1522),
        # 달력 양 끝 — 날짜를 만들지 않으므로 넘치지 않는다.
        (date(1, 1, 1), date(9999, 12, 1), "month", 119_987),
        (date(2026, 1, 1), date(2026, 10, 1), "quarter", 3),
        (date(1900, 1, 1), date(2026, 1, 1), "year", 126),
        (date(2026, 1, 5), date(2026, 2, 2), "week", 4),
        (date(1970, 1, 1), date(2026, 12, 19), "day", 20_806),
    ],
)
def test_기간_수는_날짜를_펴지_않고_센다(
    start: date, stop: date, grain: str, count: int
) -> None:
    assert query.periods_between(start, stop, grain) == count


def test_기간_수는_한_기간씩_옮긴_것과_같다() -> None:
    for grain in ("day", "week", "month", "quarter", "year"):
        start = query.floor_period(date(2024, 2, 29), grain)
        for steps in (0, 1, 2, 13, 59):
            stop = query.advance(start, steps, grain)
            assert stop is not None
            assert query.periods_between(start, stop, grain) == steps, (grain, steps)


@pytest.mark.parametrize(
    ("cohorts", "ages", "limit", "kept"),
    [
        # 상한 안이면 그대로.
        (12, 3, 20_000, (12, 3)),
        # 판매일 1900-01-01 하나 — 약 230만 칸이 141 x 141 로.
        (1522, 1516, 20_000, (141, 141)),
        # 0001-01-01 하나 — 2억 칸 넘게 펴던 것도 같다.
        (24_312, 24_312, 20_000, (141, 141)),
        # 코호트가 적으면(접수일 9999 같은 먼 경과 하나) 경과를 길게.
        (36, 95_976, 20_000, (36, 555)),
        # 경과가 짧으면 경과는 다 두고 코호트를 최근 것부터.
        (3000, 10, 20_000, (2000, 10)),
        (14, 15, 20, (5, 4)),
    ],
)
def test_코호트_x_경과는_상한을_넘지_않는다(
    cohorts: int, ages: int, limit: int, kept: tuple[int, int]
) -> None:
    assert query.cohort_window(cohorts, ages, limit) == kept


def test_어떤_크기든_칸이_상한_안이고_하나는_남는다() -> None:
    for limit in (1, 2, 7, 20, 141, 20_000):
        for cohorts in (1, 2, 3, 10, 141, 1522, 24_312):
            for ages in (1, 2, 5, 40, 1516, 95_976):
                keep_cohorts, keep_ages = query.cohort_window(cohorts, ages, limit)
                assert 1 <= keep_cohorts <= cohorts and 1 <= keep_ages <= ages
                assert keep_cohorts * keep_ages <= max(limit, 1), (cohorts, ages, limit)
                if cohorts * ages <= limit:
                    assert (keep_cohorts, keep_ages) == (cohorts, ages)
