"""달력 끝(1 ~ 9999년)에서 날짜를 옮기는 계산 — DB 없음(2026-12-19 점검 F1).

「종료 없음」 · 「무기한」 을 9999-12-31 로 적는 일이 흔하다. 그 값 하나로 9999년의 마지막
기간의 다음 기간을 셀 때 date(10000, …) 를 만들다 ValueError(주 · 날은 OverflowError)가 나,
목록 통계 · 전수 집계 · 지표 읽기 · 분석이 500 이었다. 큰 `offset` · `period_from=0001-01-01`
도 0년 이하로 내려가 같았다. 이제 옮기는 계산은 달력 밖이면 None 을 돌려주고(지표 계산의
`incremental.next_period` 와 같은 규칙), 부르는 쪽이 「끝 열림」 · 「그 앞은 없다」 로 다룬다.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.modules.metrics import query, stay
from app.modules.objects import axes, summary

LAST = {
    "day": date(9999, 12, 31),
    "week": date(9999, 12, 27),
    "month": date(9999, 12, 1),
    "quarter": date(9999, 10, 1),
    "year": date(9999, 1, 1),
}


@pytest.mark.parametrize("grain", sorted(LAST))
def test_9999년의_마지막_기간은_다음이_없다(grain: str) -> None:
    assert axes.next_period(LAST[grain], grain) is None
    # 그 앞 기간의 다음은 그대로다.
    before = axes.shift_period(LAST[grain], grain, -1)
    assert before is not None
    assert axes.next_period(before, grain) == LAST[grain]


@pytest.mark.parametrize(
    ("start", "grain", "steps"),
    [
        (date(2026, 1, 1), "month", -30_000),
        (date(2026, 1, 1), "year", -3000),
        (date(2026, 1, 1), "day", -800_000),
        (date(2026, 1, 5), "week", -200_000),
        (date(2026, 1, 1), "quarter", 40_000),
    ],
)
def test_달력_밖으로_옮기면_None(start: date, grain: str, steps: int) -> None:
    assert axes.shift_period(start, grain, steps) is None


@pytest.mark.parametrize("grain", sorted(LAST))
def test_9999년의_마지막_막대는_끝이_열린_범위(grain: str) -> None:
    key = LAST[grain].isoformat()
    assert axes.period_range(key, grain) == (key, None)
    assert axes.period_range("2026-03-01", "month") == ("2026-03-01", "2026-04-01")


def test_그럴듯한_해의_끝은_2100년_1월_1일() -> None:
    assert date(2100, 1, 1) == axes.PLAUSIBLE_END


# --- 지표 -----------------------------------------------------------------------------


def test_지표의_기간_셈도_달력_밖이면_None() -> None:
    assert query.advance(date(9999, 12, 1), 1, "month") is None
    assert query.advance(date(1, 1, 1), -1, "year") is None
    assert query.advance(date(2026, 1, 1), 2, "month") == date(2026, 3, 1)
    # 전년 동기 — 1년이면 그 앞 해가 없다.
    assert query.year_before(date(1, 1, 1), "month") is None
    assert query.year_before(date(1, 1, 1), "year") is None
    assert query.year_before(date(1, 1, 1), "quarter") is None
    assert query.year_before(date(1, 1, 1), "week") is None
    assert query.year_before(date(2026, 3, 1), "month") == date(2025, 3, 1)
    assert query.year_before(date(2026, 1, 1), "year") == date(2025, 1, 1)


@pytest.mark.parametrize("grain", ["week", "month", "quarter", "year"])
def test_앞까지의_끝이_9999년의_마지막_기간이면_끝이_열렸다(grain: str) -> None:
    # 「끝 없이」 를 `period_to=9999-12-31` 로 주는 사람 · AI 가 흔하다.
    assert query._ceil_period(date(9999, 12, 31), grain) is None
    assert query._ceil_period(date(2026, 3, 15), "month") == date(2026, 4, 1)
    # 날 단위는 날마다 기간 경계라 그 날 앞까지다(올리지 않는다 — 넘치지 않는다).
    assert query._ceil_period(date(9999, 12, 31), "day") == date(9999, 12, 31)


def test_끝이_열린_기간_목록은_달력_끝에서_멈춘다() -> None:
    assert query.dense(date(9999, 10, 1), None, "month") == [
        date(9999, 10, 1),
        date(9999, 11, 1),
        date(9999, 12, 1),
    ]
    assert query.dense(date(9999, 12, 30), None, "day") == [
        date(9999, 12, 30),
        date(9999, 12, 31),
    ]
    assert query.dense(date(2026, 1, 1), date(2026, 3, 1), "month") == [
        date(2026, 1, 1),
        date(2026, 2, 1),
    ]


def test_9999년의_마지막_기간은_닫히지_않고_빈_기간도_아니다() -> None:
    assert not query.is_closed(date(9999, 12, 1), "month", date(9999, 12, 31))
    assert query.is_closed(date(2026, 1, 1), "month", date(2026, 3, 1))
    assert not query.has_gap(date(9999, 12, 1), date(9999, 12, 1), "month")
    assert not query.has_gap(date(2026, 1, 1), date(1, 1, 1), "month")


def test_줄의_끝은_그럴듯한_해_안에서_정한다() -> None:
    shown, later = query.drawn([date(9999, 12, 1), date(2026, 1, 1), date(2026, 3, 1)])
    assert shown == [date(2026, 1, 1), date(2026, 3, 1)]
    assert later == [date(9999, 12, 1)]
    # 3026년 오타도 그 뒤다 — 2099년까지는 그대로 줄에 든다.
    shown, later = query.drawn([date(2099, 12, 1), date(3026, 5, 1)])
    assert shown == [date(2099, 12, 1)] and later == [date(3026, 5, 1)]
    # 모두 그 뒤면(그 뒤만 거른 읽기) 그것이 줄이다.
    assert query.drawn([date(9999, 12, 1)]) == ([date(9999, 12, 1)], [])
    assert query.drawn([]) == ([], [])


def test_머무는_기간의_건_보기는_달력의_처음에서_멈춘다() -> None:
    assert stay.earliest(date(1, 1, 1), 12, "month") == date.min
    assert stay.earliest(date(1, 1, 3), 5, "day") == date.min
    assert stay.earliest(date(2026, 3, 1), 3, "month") == date(2026, 1, 1)


# --- 목록 통계의 시간순 창 -------------------------------------------------------------


def test_큰_offset_은_빈_쪽이다() -> None:
    raw = [summary._Row("2026-01-01", 5)]
    # 예전에는 0년 이하의 날짜를 만들다 ValueError 'year -474' 로 500 이었다.
    assert summary._recent(raw, "month", limit=30, offset=30_000, groups=1) == ([], None)
    assert summary._recent(raw, "day", limit=30, offset=800_000, groups=1) == ([], None)


def test_창의_첫_기간이_달력의_처음보다_앞이면_처음부터() -> None:
    raw = [summary._Row("0002-01-01", 2), summary._Row("0001-01-01", 1)]
    shape, after = summary._recent(raw, "year", limit=30, offset=0, groups=2)
    assert [row.k for row in shape] == ["0001-01-01", "0002-01-01"]
    assert after is None


def test_9999년_기간만_있는_창은_달력_끝에서_멈춘다() -> None:
    raw = [summary._Row("9999-12-01", 1), summary._Row("9999-10-01", 2)]
    shape, after = summary._recent(raw, "month", limit=30, offset=0, groups=2)
    assert [(row.k, row.n) for row in shape] == [
        ("9999-10-01", 2),
        ("9999-11-01", 0),
        ("9999-12-01", 1),
    ]
    assert after is None


def test_그_뒤_기간인가() -> None:
    assert summary._later("2100-01-01")
    assert summary._later("9999-12-01")
    assert not summary._later("2099-12-01")


def test_예측할_기간이_달력_밖이면_500_이_아니라_422() -> None:
    from app.modules.metrics.recipes import forecast
    from app.shared.errors import AppError

    calendar = forecast._Calendar(date(9999, 12, 1), "month")
    assert calendar.at(0) == date(9999, 12, 1)
    assert calendar.index(date(9999, 11, 1)) == -1
    with pytest.raises(AppError) as caught:
        calendar.at(1)
    assert caught.value.status == 422
    assert "1 ~ 9999년" in caught.value.message
