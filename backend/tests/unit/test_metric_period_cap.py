"""기간 목록의 상한은 **최근 쪽**을 남긴다 — 2026-12-19 점검 F2.

추이 · 분석은 빈 기간을 0 으로 채운 기간 목록을 가장 이른 셀부터 만든다(`query.dense`).
예전에는 앞에서부터 세다 상한(1만 기간)에서 멈춰, 날짜를 모를 때 적는 1970-01-01 접수일
하나로 일 단위 추이가 1970-01-01 ~ 1997-05-18 만 그리고 최근 자료를 말없이 버렸다 — 주
단위는 약 192년, 월 단위는 .NET 기본값 0001-01-01 같은 값에서 같았다. 이제 상한을 넘으면
끝(최근) 쪽 상한만큼을 남기고, 부르는 쪽이 그 앞의 기록을 따로 센다(추이의 `trimmed` ·
분석의 주의 `earlier_excluded`).
"""

from __future__ import annotations

import itertools
from datetime import date, timedelta

import pytest

from app.modules.metrics import query


def test_일_단위_1970년_하나가_최근_기간을_밀어내지_않는다() -> None:
    out = query.dense(date(1970, 1, 1), date(2026, 12, 20), "day")
    # 예전에는 1970-01-01 ~ 1997-05-18 이었다.
    assert (out[0], out[-1], len(out)) == (date(1999, 8, 4), date(2026, 12, 19), 10_000)
    assert all((after - before).days == 1 for before, after in itertools.pairwise(out))


@pytest.mark.parametrize(
    ("start", "stop", "grain", "first", "last"),
    [
        # 주 단위 — 1800년대 값 하나(약 192년이 상한).
        (date(1800, 1, 6), date(2026, 12, 21), "week", date(1835, 4, 27), date(2026, 12, 14)),
        # 월 단위 — .NET 기본값 0001-01-01 하나(예전에는 0001-01 ~ 0834-04 만 그렸다).
        (date(1, 1, 1), date(2027, 1, 1), "month", date(1193, 9, 1), date(2026, 12, 1)),
        # 분기 단위 — 0001년 하나.
        (date(1, 1, 1), date(2027, 1, 1), "quarter", date(1, 1, 1), date(2026, 10, 1)),
    ],
)
def test_주_월_분기_단위도_끝을_남긴다(
    start: date, stop: date, grain: str, first: date, last: date
) -> None:
    out = query.dense(start, stop, grain)
    assert (out[0], out[-1]) == (first, last)
    assert len(out) == min(query.MAX_PERIODS, query.dense_size(start, stop, grain))
    assert len(out) == len(set(out))


def test_상한과_같은_기간은_자르지_않고_하나만_넘어도_앞을_자른다() -> None:
    stop = date(2026, 12, 20)
    whole_from = stop - timedelta(days=query.MAX_PERIODS)
    whole = query.dense(whole_from, stop, "day")
    assert (len(whole), whole[0]) == (query.MAX_PERIODS, whole_from)
    over = query.dense(whole_from - timedelta(days=1), stop, "day")
    assert (len(over), over[0], over[-1]) == (
        query.MAX_PERIODS,
        whole_from,
        date(2026, 12, 19),
    )


def test_끝이_열린_목록도_끝_쪽을_남긴다() -> None:
    """끝이 열렸으면(9999년의 마지막 기간까지) 그 끝에서 상한만큼 — 0001년부터 펴다 0834년에서
    멈추지 않는다."""
    months = query.dense(date(1, 1, 1), None, "month")
    assert (len(months), months[-1]) == (query.MAX_PERIODS, date(9999, 12, 1))
    weeks = query.dense(date(1, 1, 1), None, "week")
    assert (len(weeks), weeks[-1]) == (query.MAX_PERIODS, date(9999, 12, 27))
    # 해 단위는 9,999년이 상한 안이라 처음부터 끝까지.
    years = query.dense(date(1, 1, 1), None, "year")
    assert (len(years), years[0], years[-1]) == (9999, date(1, 1, 1), date(9999, 1, 1))


def test_줄은_남은_범위_안의_첫_기록부터() -> None:
    """잘린 자리부터 0 을 채우지 않는다 — 1970-01-01 하나로 앞 27년이 0 이 되면 관리도의 중심이
    0 가까이 내려앉아 최근이 모두 신호로 선다."""
    data = [date(1970, 1, 1), date(2026, 11, 3), date(2026, 12, 10)]
    out = query.line_periods(date(1970, 1, 1), date(2026, 12, 11), "day", data)
    assert (out[0], out[-1], len(out)) == (date(2026, 11, 3), date(2026, 12, 10), 38)
    # 잘린 자리(2026-12-11 의 1만 일 앞)에 기록이 있으면 거기부터 상한만큼.
    edge = [date(1970, 1, 1), date(1999, 7, 26), date(2026, 12, 10)]
    cut = query.line_periods(date(1970, 1, 1), date(2026, 12, 11), "day", edge)
    assert (cut[0], len(cut)) == (date(1999, 7, 26), query.MAX_PERIODS)
    # 상한 안이면 그대로 — 첫 기록부터 빈 기간을 0 으로.
    whole = query.line_periods(date(2026, 11, 3), date(2026, 12, 11), "day", data[1:])
    assert (whole[0], len(whole)) == (date(2026, 11, 3), 38)


def test_자를_때는_끝의_빈_기간부터_자른다() -> None:
    """요청한 끝이 기록보다 훨씬 뒤면(일 단위 `period_to=2100-01-01`, 대수만 먼 뒤까지 있는
    분모) 끝에서 상한만큼 남긴 기간이 모두 빈 기간이라 기록을 전부 「그 앞」 으로 버렸다
    (2026-12-19 점검의 반박 검토 — 0.4.124 는 모두 그렸다). 끝의 빈 기간을 먼저 자른다."""
    recent = [date(2026, 11, 3) + timedelta(days=i) for i in range(38)]
    # 범위를 안 주었을 때(첫 기록부터) — 끝만 멀다.
    far = query.line_periods(recent[0], date(2100, 1, 1), "day", recent)
    assert (far[0], far[-1], len(far)) == (date(2026, 11, 3), date(2026, 12, 10), 38)
    # 끝이 열렸어도(달력 끝까지) 같다.
    opened = query.line_periods(recent[0], None, "day", recent)
    assert (opened[0], opened[-1], len(opened)) == (date(2026, 11, 3), date(2026, 12, 10), 38)
    # 범위를 주었을 때 — 범위의 시작부터 마지막 기록까지(그 안의 빈 기간은 그린다).
    ranged = query.line_periods(
        date(2026, 11, 1), date(2100, 1, 1), "day", recent, ranged=True
    )
    assert (ranged[0], ranged[-1], len(ranged)) == (date(2026, 11, 1), date(2026, 12, 10), 40)

    # 끝을 자르고도 넘으면 최근 쪽 상한만큼 — 범위를 안 주었으면 그 안의 첫 기록부터, 주었으면
    # 그 범위 안의 빈 기간도 그린다.
    old = [date(1970, 1, 1), *recent]
    cut = query.line_periods(date(1970, 1, 1), date(2100, 1, 1), "day", old)
    assert (cut[0], cut[-1], len(cut)) == (date(2026, 11, 3), date(2026, 12, 10), 38)
    wide = query.line_periods(date(1900, 1, 1), date(2100, 1, 1), "day", old, ranged=True)
    assert (wide[0], wide[-1], len(wide)) == (
        date(1999, 7, 26),
        date(2026, 12, 10),
        query.MAX_PERIODS,
    )

    # 잘린 앞을 좁혀 다시 물으면(`period_to` = 그린 첫 기간) 그 앞의 기록이 그려진다 — 예전에는
    # 다시 물어도 요청한 끝에서 상한만큼 남겨 1970 기록이 끝내 나오지 않았다.
    again = query.line_periods(date(1970, 1, 1), date(2026, 11, 3), "day", [date(1970, 1, 1)])
    assert again == [date(1970, 1, 1)]

    # 상한 안이면 요청한 범위 끝의 빈 기간까지 그대로(예전과 같다).
    whole = query.line_periods(
        date(2026, 11, 1), date(2026, 12, 31), "day", recent, ranged=True
    )
    assert (whole[0], whole[-1], len(whole)) == (date(2026, 11, 1), date(2026, 12, 30), 60)


def test_기간_수는_펴지_않고_센다() -> None:
    assert query.dense_size(date(1970, 1, 1), date(2026, 12, 20), "day") == 20807
    assert query.dense_size(date(1, 1, 1), None, "day") == 3652059
    assert query.dense_size(date(9999, 12, 27), None, "week") == 1
    assert query.dense_size(date(2026, 3, 1), date(2026, 3, 1), "month") == 0
    assert query.dense_size(date(2026, 3, 1), date(2026, 1, 1), "month") == 0
