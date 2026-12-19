"""표를 엑셀로(`shared/sheets.to_workbook`) — XML 에 없는 글자가 든 값 하나가 파일 전체를
깨지 않는다.

입력은 NUL 만 거절하므로 세로 탭(`\\x0b`) 같은 제어 문자가 객체 이름 · 글 칸에 남는다.
openpyxl 은 그 셀에서 `IllegalCharacterError` 를 내고, 객체 하나 때문에 목록 내려받기 ·
「온톨로지 통째로 내보내기」 작업 전체가 실패했다(2026-12-20 — 장표 시험이 남긴 「F\\x0b3」
객체로 드러났다).
"""

from __future__ import annotations

import io

from openpyxl import load_workbook

from app.shared import sheets


def _read(body: bytes) -> dict[str, list[list[object]]]:
    book = load_workbook(io.BytesIO(body))
    return {
        page.title: [[cell.value for cell in row] for row in page.iter_rows()]
        for page in book.worksheets
    }


def test_제어_문자가_든_값도_엑셀에_쓰고_그_글자만_공백으로_바꾼다() -> None:
    body = sheets.to_workbook(
        [
            sheets.Page(
                "공장\x0b목록",
                ["이름\x01", "값"],
                [["F\x0b3", 1], ["F￾4", "정상"], [None, "끝\x1f"]],
            )
        ]
    )

    pages = _read(body)
    assert list(pages) == ["공장 목록"]
    assert pages["공장 목록"] == [["이름 ", "값"], ["F 3", 1], ["F 4", "정상"], [None, "끝 "]]


def test_공백으로_바꾼_뒤에도_수식으로_읽히는_값은_글자로_둔다() -> None:
    """세로 탭 뒤의 `=` 는 바꾼 뒤 공백 뒤에 온다 — 엑셀이 수식으로 읽지 않는다. 앞이 `=` 인
    값은 지금처럼 `'` 를 붙인다."""
    assert sheets.xlsx_cell("\x0b=HYPERLINK(1)") == " =HYPERLINK(1)"
    assert sheets.xlsx_cell("=1+1") == "'=1+1"
    assert sheets.xlsx_cell(3) == 3

    pages = _read(sheets.to_xlsx(["식"], [["\x0b=1+1"], ["=1+1"]]))
    assert pages["표"] == [["식"], [" =1+1"], ["'=1+1"]]


def test_CSV_는_글자를_그대로_싣는다() -> None:
    """CSV 는 XML 이 아니라 제어 문자를 담을 수 있다 — 바꾸지 않는다."""
    body = sheets.to_csv(["이름"], [["F\x0b3"]]).decode("utf-8")
    assert "F\x0b3" in body
