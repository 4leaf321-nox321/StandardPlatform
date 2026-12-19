"""정제 키트의 날짜 판정이 플랫폼과 한 벌인가(ADR 0114).

키트는 플랫폼 코드를 못 가져가 같은 규칙을 따로 갖는다. 값 → [ISO, 표기] 표
(`date_cases.json`)를 플랫폼 시험(`backend/tests/unit/test_value_conversion.py`)도 읽으므로,
한쪽만 고치면 어느 한쪽 시험이 떨어진다.
"""

from __future__ import annotations

import json
from datetime import datetime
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


# --------------------------------------------------------------------------
# 날짜와 시각 — 초안에 갈래가 없어 측정일시 열이 글 · 이름 칸이 되던 것(0.4.124 점검)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-03-02 09:05:00", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-02T09:05", datetime(2026, 3, 2, 9, 5)),
        ("2024.3.5 13:05", datetime(2024, 3, 5, 13, 5)),
        ("2024-03-05 9:05:30", datetime(2024, 3, 5, 9, 5, 30)),
        # 날짜 뒤의 시각은 초 아래도 받는다(플랫폼 `_TIME`) — 시각만 적힌 값의 규칙과 다르다.
        ("2024.3.5 13:05:30.25", datetime(2024, 3, 5, 13, 5, 30)),
        ("2024.3.5 101:00", None),
        (" 2026-03-02 09:05:00 ", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-02", None),
        ("20260302", None),
        # 쌍점 없는 ISO 날짜시각 — 플랫폼 표 추론(`fromisoformat`) · 기간 읽기가 시각으로
        # 받는다. 쌍점으로 가르던 때는 키트만 못 읽었다(2026-12-19 재점검).
        ("20260302T090500", datetime(2026, 3, 2, 9, 5)),
        ("2026-03-01T00", datetime(2026, 3, 1)),
        ("2026-03-01 09", datetime(2026, 3, 1, 9)),
        # 날짜 표기가 아닌 ISO 주 날짜도 플랫폼 표 추론은 날짜와 시각으로 본다(날짜 표기를
        # 먼저 본다).
        ("2026-W10-1", datetime(2026, 3, 2)),
        # 숫자만은 날짜 표기가 아니면 시각도 아니다(`fromisoformat` 도 거절한다).
        ("202603021234", None),
        ("12:30", None),
        ("2024.3.5 25:05", None),
        ("2026-03-02 오전 9:05", None),
        ("2024년 3월 5일 13:05", None),
        ("P-12:30", None),
    ],
)
def test_날짜와_시각은_플랫폼이_시각으로_읽는_모양만_센다(
    text: str, expected: datetime | None
) -> None:
    # 날짜만 · 시각만 · 없는 시각 · 「오전」 은 플랫폼도 날짜와 시각으로 받지 않는다.
    assert sp_table.moment_of(text) == expected


def test_정의_초안은_날짜와_시각_열을_datetime_으로_본다() -> None:
    values = [
        f"2026-03-{day:02d} {hour:02d}:05:00" for day in range(1, 11) for hour in (9, 14)
    ]
    one = sp_profile._guess("측정일시", values, show_values=False, enum_limit=20)
    # 예전에는 「글」 이었다 — 날짜 판정은 시각이 붙은 값을 날짜로 세지 않는다(ADR 0114).
    assert one["data_type"] == "datetime"
    assert one["_why"] == "값 20개 중 20개가 날짜와 시각"
    # 엑셀의 0시 셀은 날짜만 나온다 — 섞여도 날짜와 시각이다.
    mixed = sp_profile._guess(
        "측정일시", values[:15] + ["2026-03-20"] * 5, show_values=False, enum_limit=20
    )
    assert mixed["data_type"] == "datetime"
    assert "날짜만 적힌 5개는 그날 0시로 본다" in mixed["_why"], mixed["_why"]


def test_정의_초안은_쌍점_없는_ISO_날짜시각_열도_datetime_으로_본다() -> None:
    """플랫폼 표 추론은 `fromisoformat` 으로 「20260302T090500」 을 날짜와 시각으로 읽는다 —
    쌍점이 있는 값만 세던 초안은 그 열을 글 칸으로 두었다(2026-12-19 재점검)."""
    values = [f"202603{day:02d}T{hour:02d}0500" for day in range(1, 11) for hour in (9, 14)]
    one = sp_profile._guess("측정일시", values, show_values=False, enum_limit=20)
    assert one["data_type"] == "datetime", one
    assert one["_why"] == "값 20개 중 20개가 날짜와 시각"


def test_날짜_열에_시각이_붙은_값이_있으면_초안의_근거에_적는다() -> None:
    one = sp_profile._guess(
        "등록일",
        [f"2026-03-{day:02d}" for day in range(1, 20)] + ["2026-03-20 14:00:00"],
        show_values=False,
        enum_limit=20,
    )
    assert one["data_type"] == "date"
    assert "시각이 붙은 값 1개는 날짜 칸이 받지 않는다" in one["_why"], one["_why"]


def test_초안이_날짜와_시각인_칸을_다른_종류로_정의하면_옮기기_보고서가_알린다() -> None:
    why = "값 20개 중 20개가 날짜와 시각"
    draft = {
        "types": [
            {
                "properties": [
                    {"_column": "측정일시", "data_type": "datetime", "_why": why},
                    {"_column": "점검일시", "data_type": "datetime", "_why": why},
                    {
                        "_column": "등록일",
                        "data_type": "date",
                        "_why": "값 20개 중 20개가 날짜",
                    },
                ]
            }
        ]
    }
    ontology = {
        "types": [
            {
                "slug": "log",
                "properties": [
                    {"key": "measured_at", "data_type": "text"},
                    {"key": "checked_at", "data_type": "date"},
                    {"key": "registered", "data_type": "datetime"},
                ],
            }
        ]
    }
    fields = {
        "measured_at": {"column": "측정일시"},
        "checked_at": {"column": "점검일시"},
        "registered": {"column": "등록일"},
    }
    gaps = sp_table.draft_gaps(draft, ontology, [{"type_slug": "log", "fields": fields}])
    # 날짜를 날짜와 시각으로 넓힌 것(등록일)은 다르다고 하지 않는다(ADR 0095 §3).
    assert gaps == [
        f"- 「측정일시」 → log.measured_at: 초안은 날짜와 시각({why}) · 정의는 글",
        f"- 「점검일시」 → log.checked_at: 초안은 날짜와 시각({why}) · 정의는 날짜",
    ]
