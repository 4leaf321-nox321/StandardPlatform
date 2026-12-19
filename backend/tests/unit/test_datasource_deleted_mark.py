"""데이터 소스의 무덤 표시(`deleted`) 읽기 — **분명한 참값만 지워짐**(`fetchers.deleted_mark`).

CSV 는 값이 모두 글자라 파이썬 참거짓으로 보면 `"false"` · `"0"` · `"N"` 도 참이었다 — 원천이
`deleted` 열을 더하고 산 행에 `false` 를 적은 날 그 소스의 객체가 전부 사용 중지됐다(2026-12-19
점검 D1). 글자는 일괄 입력의 참/거짓 어휘(`conversion.TRUE_WORDS` · `FALSE_WORDS`)로 읽는다.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.datasources import fetchers


def test_CSV_의_false_0_N_은_산_행이고_참값만_무덤이다() -> None:
    rows = fetchers.parse_file(
        b"id,name,deleted\n"
        b"V-1,Alpha,false\nV-2,Beta,0\nV-3,Gamma,N\nV-4,Delta,\n"
        b"V-5,Eps,TRUE\nV-6,Zeta,y\nV-7,Eta,1\nV-8,Theta,Yes\n",
        fmt="csv",
    )
    assert [one["id"] for one in rows if fetchers.is_deleted(one)] == [
        "V-5",
        "V-6",
        "V-7",
        "V-8",
    ]


def test_JSON_의_글자_false_도_산_행이다() -> None:
    rows = fetchers.parse_file(
        b'[{"id": "V-1", "deleted": "false"}, {"id": "V-2", "deleted": "N"},'
        b' {"id": "V-3", "deleted": null}, {"id": "V-4"}, {"id": "V-5", "deleted": true}]',
        fmt="json",
    )
    assert [one["id"] for one in rows if fetchers.is_deleted(one)] == ["V-5"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        (False, False),
        (None, False),
        (1, True),
        (0, False),
        (1.0, True),
        (0.0, False),
        ("true", True),
        (" Yes ", True),
        ("Y", True),
        ("1", True),
        ("예", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
        ("N", False),
        ("no", False),
        ("아니오", False),
        ("", False),
        ("  ", False),
        # 읽지 못함 — 부르는 쪽이 산 행으로 보고 까닭을 남긴다(짐작으로 사용 중지하지 않는다).
        ("D", None),
        ("삭제됨", None),
        ("2026-12-01", None),
        (2, None),
        (-1, None),
    ],
)
def test_무덤_표시의_값을_읽는다(value: Any, expected: bool | None) -> None:
    assert fetchers.deleted_mark(value) is expected
