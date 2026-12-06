"""정제 키트의 날짜 판정이 플랫폼과 한 벌인가(ADR 0114).

키트는 플랫폼 코드를 못 가져가 같은 규칙을 따로 갖는다. 값 → [ISO, 표기] 표
(`date_cases.json`)를 플랫폼 시험(`backend/tests/unit/test_value_conversion.py`)도 읽으므로,
한쪽만 고치면 어느 한쪽 시험이 떨어진다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sp_profile
import sp_table

CASES = json.loads((Path(__file__).with_name("date_cases.json")).read_text(encoding="utf-8"))


@pytest.mark.parametrize(("text", "expected"), CASES["cases"])
def test_날짜_표기는_플랫폼과_한_표로_맞춘다(text: str, expected: list[str] | None) -> None:
    found = sp_table.date_notation(text)
    assert (list(found) if found else None) == expected
    assert sp_table._as_date(text) == (expected[0] if expected else None)


def _table(column: str, values: list[str]) -> Any:
    rows = [(n + 1, {"번호": str(n), column: value}) for n, value in enumerate(values, 1)]
    return sp_profile.profile(
        sp_table.Table("t.csv", "utf-8", ["번호", column], rows, blank_rows=0, sha256="0")
    )


def test_조사는_칸마다_표기_섞임_해_범위_애매함을_적는다() -> None:
    values = ["2024.03.05"] * 6 + ["20240306"] * 2 + ["18000101", "99991231"] + ["-"]
    result = _table("접수일", values)
    (one,) = [d for d in result["dates"] if d["column"] == "접수일"]
    assert one["notations"] == [["YYYY.MM.DD", 6], ["YYYYMMDD", 2]]
    assert one["dates"] == 8
    assert one["out_of_range"] == 2, "해가 1900~2099 밖이면 날짜로 세지 않는다"
    assert one["mixed"] is True
    assert any("8자리" in note for note in one["ask"]), one["ask"]


def test_플랫폼이_안_받는_날짜_모양을_따로_알린다() -> None:
    values = ["03/05/2024", "04/05/2024", "05/05/2024", "24.03.05", "2024-03-05"]
    result = _table("검사일", values)
    (one,) = [d for d in result["dates"] if d["column"] == "검사일"]
    assert one["dates"] == 1
    unaccepted = {name: count for name, count in one["unaccepted"]}
    assert unaccepted == {"DD/MM/YYYY 또는 MM/DD/YYYY": 3, "YY.MM.DD": 1}
    assert any("일/월" in note for note in one["ask"]), one["ask"]


def test_여섯_자리_연월은_연월일일_수도_있다고_묻는다() -> None:
    result = _table("기준월", ["202401", "202402", "202403", "202404"])
    (one,) = [d for d in result["dates"] if d["column"] == "기준월"]
    assert one["notations"] == [["YYYYMM(연월)", 4]]
    assert any("YYMMDD" in note for note in one["ask"]), one["ask"]


def test_정의_초안은_8자리_날짜를_날짜로_두되_까닭에_숫자일_수_있다고_적는다() -> None:
    draft = sp_profile._guess(
        "등록일", ["20240305", "20240306", "20240307"], show_values=False, enum_limit=20
    )
    assert draft["data_type"] == "date"
    assert "8자리" in draft["_why"]
