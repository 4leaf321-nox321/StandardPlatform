"""오늘 기준 날짜(ADR 0120 §2) — `today` · `today-30d` · `today+1m` · `today-1y`.

규칙은 「지난 30일 안에 바뀐 것」 처럼 날마다 움직이는 경계가 필요하다. 목록 · 저장된 뷰 · 규칙
에서는 부를 때마다 그날로 풀고, **지표에서는 거절한다** — 기록이 그대로여도 값이 날마다 바뀌어
바뀐 기간만 다시 세는 계산(ADR 0024)과 맞지 않는다.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.modules.objects import conditions
from app.shared.errors import AppError, code


@pytest.fixture
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> date:
    day = date(2026, 3, 31)
    monkeypatch.setattr(conditions, "today", lambda: day)
    return day


@pytest.mark.parametrize(
    ("raw", "wanted"),
    [
        ("today", date(2026, 3, 31)),
        ("today-30d", date(2026, 3, 1)),
        ("today+1d", date(2026, 4, 1)),
        # 달 끝은 그 달의 마지막 날로 — 3월 31일에서 1달 앞은 2월 28일
        ("today-1m", date(2026, 2, 28)),
        ("today+2m", date(2026, 5, 31)),
        ("today-1y", date(2025, 3, 31)),
    ],
)
def test_오늘_기준_날짜를_그날로_푼다(fixed_today: date, raw: str, wanted: date) -> None:
    assert conditions.relative_date(raw) == wanted


@pytest.mark.parametrize("raw", ["2026-03-01", "yesterday", "today-", "today-3w", "today 1d"])
def test_오늘_기준이_아니면_None(raw: str) -> None:
    assert conditions.relative_date(raw) is None


def test_윤년이_아니면_2월_29일이_28일로(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conditions, "today", lambda: date(2024, 2, 29))
    assert conditions.relative_date("today+1y") == date(2025, 2, 28)


def test_조건이_날짜_칸이면_오늘_기준을_그날의_날짜로_바꾼다(fixed_today: date) -> None:
    assert conditions._resolved_dates("today-30d", "gte") == "2026-03-01"
    assert conditions._resolved_dates("today|today-1d", "in") == "2026-03-31|2026-03-30"
    assert conditions._resolved_dates("2026-01-01", "gte") == "2026-01-01"


def test_지표_안에서는_오늘_기준을_거절한다(fixed_today: date) -> None:
    with conditions.fixed_dates():
        with pytest.raises(AppError) as caught:
            conditions.relative_date("today-30d")
        assert caught.value.code == code("OBJECTS", 174)
        assert "지표 조건에는 오늘 기준 날짜" in caught.value.message
    # 벗어나면 다시 푼다
    assert conditions.relative_date("today") == fixed_today


def test_오늘_기준이_섞였는지(fixed_today: date) -> None:
    assert conditions.has_relative_date("today-1d")
    assert conditions.has_relative_date("2026-01-01|today")
    assert not conditions.has_relative_date("2026-01-01")


# --- 달력 밖(2026-12-19 점검 F1) -------------------------------------------------------------
# 넉 자리 햇수(`today-2100y` · `today+7973y`)는 날짜로 적을 수 있는 범위(1 ~ 9999년)를 넘어
# 맨 ValueError 로 500 이었다. 받는 햇수를 200년으로 줄이고, 그래도 넘치면(오늘이 달력 끝
# 근처) 422.


@pytest.mark.parametrize(
    "raw",
    ["today-2100y", "today+7973y", "today-2026y", "today+9999y", "today-201y", "today+2401m"],
)
def test_200년을_넘는_오늘_기준은_422(fixed_today: date, raw: str) -> None:
    with pytest.raises(AppError) as caught:
        conditions.relative_date(raw)
    assert caught.value.status == 422
    assert caught.value.code == code("OBJECTS", 71)
    assert "200년" in caught.value.message


@pytest.mark.parametrize(
    ("raw", "wanted"),
    [
        ("today-200y", date(1826, 3, 31)),
        ("today+200y", date(2226, 3, 31)),
        ("today-2400m", date(1826, 3, 31)),
        ("today+9999d", date(2053, 8, 15)),
    ],
)
def test_200년_안쪽은_그대로_푼다(fixed_today: date, raw: str, wanted: date) -> None:
    assert conditions.relative_date(raw) == wanted


def test_오늘이_달력_끝_근처면_넘치는_오늘_기준도_422(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conditions, "today", lambda: date(9999, 12, 1))
    for raw in ("today+1m", "today+31d", "today+1y"):
        with pytest.raises(AppError) as caught:
            conditions.relative_date(raw)
        assert caught.value.code == code("OBJECTS", 71), raw
        assert "1 ~ 9999년" in caught.value.message
    monkeypatch.setattr(conditions, "today", lambda: date(1, 1, 31))
    with pytest.raises(AppError):
        conditions.relative_date("today-1m")


def test_조건으로_지어도_넘치는_오늘_기준은_422(fixed_today: date) -> None:
    from app.modules.ontology.models import PropertyDef

    prop = PropertyDef(key="due", label="기한", data_type="date")
    for op in ("lt", "eq", "in"):
        with pytest.raises(AppError) as caught:
            conditions.clause(conditions.Condition("due", op, "today-2100y"), prop)
        assert caught.value.status == 422, op
