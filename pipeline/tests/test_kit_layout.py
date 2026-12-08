"""표 모양 · 단위 · 정의 칸 초안(ADR 0117) — 사람이 꾸민 엑셀을 기계가 그대로 읽던 자리.

두 줄 머리글의 둘째 줄은 값이 되고, 소계 행은 객체가 되고, 「12.5kg」 은 플랫폼이 숫자로 안
받아 묶음이 막혔다. 값은 전부 지어낸 것이다.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
import sp_profile
import sp_table
import sp_work

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

#: 셀 서식 차례 — 0 보통 · 1 「0.0" kg"」 · 2 백분율(10) · 3 날짜(14).
_STYLES = (
    f"<styleSheet {_NS}>"
    '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0&quot; kg&quot;"/></numFmts>'
    '<cellXfs count="4"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="10"/>'
    '<xf numFmtId="14"/></cellXfs></styleSheet>'
)

Cell = str | tuple[str, int] | tuple[str, int, str] | None
"""글 · (숫자, 서식) · (숫자, 서식, 수식) · 빈 칸."""


def _book(
    path: Path,
    rows: list[list[Cell]],
    *,
    merged: tuple[str, ...] = (),
    hidden_rows: tuple[int, ...] = (),
    hidden_columns: tuple[int, ...] = (),
) -> Path:
    """시트 하나짜리 통합 문서 — 합친 칸 · 숨긴 행 · 열 · 수식 · 표시 형식까지."""
    lines = []
    for number, row in enumerate(rows, start=1):
        cells = []
        for column, cell in enumerate(row):
            ref = f"{chr(65 + column)}{number}"
            if cell is None:
                continue
            if isinstance(cell, str):
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(cell)}</t></is></c>')
                continue
            value, style, *formula = cell
            body = f"<f>{escape(formula[0])}</f>" if formula else ""
            cells.append(f'<c r="{ref}" s="{style}">{body}<v>{value}</v></c>')
        hidden = ' hidden="1"' if number in hidden_rows else ""
        lines.append(f'<row r="{number}"{hidden}>{"".join(cells)}</row>')
    cols = "".join(f'<col min="{i}" max="{i}" hidden="1"/>' for i in hidden_columns)
    merges = "".join(f'<mergeCell ref="{ref}"/>' for ref in merged)
    sheet = (
        f"<worksheet {_NS}>"
        + (f"<cols>{cols}</cols>" if cols else "")
        + f"<sheetData>{''.join(lines)}</sheetData>"
        + (f'<mergeCells count="{len(merged)}">{merges}</mergeCells>' if merged else "")
        + "</worksheet>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook {_NS} {_RNS}><sheets><sheet name="부품" sheetId="1" r:id="rId1"/>'
            "</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/>'
            "</Relationships>",
        )
        archive.writestr("xl/styles.xml", _STYLES)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return path


def _two_line(path: Path) -> Path:
    """「치수」 가 B1:C1 에 합쳐 있고 2행이 「가로 · 세로」 — 머리글이 두 줄인 표."""
    rows: list[list[Cell]] = [
        ["품번", "치수", None, "중량", "불량률"],
        [None, "가로", "세로", None, None],
    ]
    for n in range(1, 9):
        rows.append(
            [f"P-{n:03d}", (str(10 * n), 0), (str(5 * n), 0), (str(n), 1), ("0.035", 2)]
        )
    return _book(path, rows, merged=("B1:C1", "A1:A2"))


def test_두_줄_머리글은_알리고_머리글이_빈_열은_값을_잃지_않는다(tmp_path: Path) -> None:
    table = sp_table.read_table(_two_line(tmp_path / "치수.xlsx"))
    # 예전에는 빈 머리글 열이 한 칸에 겹쳐 세로 값이 사라졌다.
    assert table.header == ["품번", "치수", "(C열)", "중량", "불량률"]
    assert table.rows[1][1]["(C열)"] == "5"
    two = table.layout["two_line_header"]
    assert two["rows"] == [1, 2]
    said = " ".join(two["why"])
    assert "B1:C1" in said and "(C열)" in said and "치수" in said
    assert table.layout["format_units"] == {"중량": "kg"}
    assert table.layout["percent"] == ["불량률"]


def test_숨긴_행과_열_합친_칸_소계_행을_알린다(tmp_path: Path) -> None:
    rows: list[list[Cell]] = [["품목군", "품번", "수량", "비고"]]
    for n in range(1, 7):
        rows.append(["브레이크" if n in (1, 4) else None, f"P-{n}", (str(n), 0), "-"])
    rows.append([None, "소 계", ("21", 0, "SUBTOTAL(9,C2:C7)"), None])
    rows.append(["", "", ("21", 0, "SUM(C2:C7)"), None])
    rows.append(["합계", None, ("42", 0), None])
    path = _book(
        tmp_path / "목록.xlsx",
        rows,
        merged=("A2:A4", "A5:A7"),
        hidden_rows=(3, 6),
        hidden_columns=(4,),
    )
    layout = sp_table.read_table(path).layout
    assert layout["merged_body"] == {
        "count": 2,
        "columns": {"품목군": 2},
        "ranges": ["A2:A4", "A5:A7"],
    }
    assert layout["hidden_rows"] == {"count": 2, "rows": [3, 6]}
    assert layout["hidden_columns"] == ["비고"]
    assert layout["totals"]["rows"] == [8, 9, 10]
    assert layout["totals"]["why"] == {
        "「소 계」": 1,
        "위아래를 더하는 수식": 1,
        "「합계」": 1,
    }
    assert "two_line_header" not in layout
    text = "\n".join(sp_table.layout_lines(layout))
    assert "소계 · 합계로 보이는 행 3개(8 · 9 · 10행" in text
    assert "숨긴 행 2개(3 · 6행)" in text and "합친 칸 2곳(품목군 2)" in text


def test_행마다_옆으로_더하는_합계_열은_소계_행이_아니다(tmp_path: Path) -> None:
    rows: list[list[Cell]] = [["품번", "1월", "2월", "합"]]
    for n in range(2, 6):
        rows.append([f"P-{n}", ("1", 0), ("2", 0), ("3", 0, f"SUM(B{n}:C{n})")])
    assert "totals" not in sp_table.read_table(_book(tmp_path / "합.xlsx", rows)).layout


def test_CSV_도_단위_줄과_합계_행을_알리고_끝의_빈_머리글은_뺀다(tmp_path: Path) -> None:
    source = tmp_path / "측정.csv"
    lines = ["품번,가로,세로,,", ",mm,mm,,"]
    lines += [f"P-{n},{n},{n * 2},," for n in range(1, 7)]
    lines.append("합계,21,42,,")
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    assert table.header == ["품번", "가로", "세로"], "값이 없는 빈 머리글 열은 뺀다"
    assert table.layout["two_line_header"]["why"] == [
        "2행(첫 값 행)이 아래 행과 모양이 다른 열 가로 · 세로"
    ]
    assert table.layout["totals"]["rows"] == [9]


def test_조사_보고서와_정의_초안이_표_모양과_표시_형식을_쓴다(tmp_path: Path) -> None:
    result, text = sp_profile.run(_two_line(tmp_path / "치수.xlsx"), enum_limit=3)
    assert "## 0. 표 모양 — 먼저 볼 것" in text
    assert "머리글이 두 줄로 보인다(1 · 2행)" in text
    assert "표 모양(먼저 볼 것): 두 줄 머리글 · 이름 없는 열 (C열)" in sp_profile.brief(result)
    found = sp_profile.draft(
        sp_table.read_table(tmp_path / "치수.xlsx"), result, slug="part", enum_limit=3
    )
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 첫 값 행(가로 · 세로)이 끼어 숫자 몫이 모자라면 숫자로 못 본다 — 그래서 먼저 알린다.
    assert any("표 모양을 먼저 본다" in one for one in found["_notes"])
    assert (
        props["중량"]["unit"] == "kg" and "엑셀 표시 형식의 단위 kg" in props["중량"]["_why"]
    )
    assert props["불량률"]["unit"] == "%" and props["불량률"]["_number"] == {"scale": 100}


def _measure_csv(path: Path) -> Path:
    lines = ["품번,부품명,무게,길이,담당"]
    weights = ["1.2kg", "800 g", '"1,500g"', "2㎏", "0.5 kg", "3"] * 4
    for n, weight in enumerate(weights, start=1):
        lines.append(f"P-{n:03d},부품{n},{weight},{n * 10}mm,김{n % 3}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def test_섞인_단위는_조사가_세고_초안이_바꿀_배수까지_낸다(tmp_path: Path) -> None:
    result, text = sp_profile.run(_measure_csv(tmp_path / "측정.csv"), enum_limit=3)
    columns = {one["name"]: one for one in result["columns"]}
    assert columns["무게"]["units"] == [["kg", 12], ["g", 8]]
    assert "단위 kg 12 · g 8 (섞임)" in text
    assert "단위 섞임: 무게(kg 12 · g 8)" in sp_profile.brief(result)
    found = sp_profile.draft(
        sp_table.read_table(tmp_path / "측정.csv"), result, slug="part", enum_limit=3
    )
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    weight = props["무게"]
    assert weight["data_type"] == "number" and weight["unit"] == "kg"
    assert weight["_number"] == {"unit": "kg", "accept": {"g": 0.001}}
    assert "단위가 섞임(kg 12 · g 8)" in weight["_why"]
    assert "단위 없는 값 4개는 kg 로 본다" in weight["_why"]
    # 한 단위뿐이면 떼기만 — 바꿀 것이 없다.
    assert props["길이"]["_number"] == {"unit": "mm"}
    assert "_units" not in props["길이"]


def test_섞여도_바꿀_수_없는_단위는_사람에게_묻는다(tmp_path: Path) -> None:
    source = tmp_path / "수량.csv"
    rows = [f"P-{n},부품{n},{n}{'kg' if n % 2 else 'EA'}" for n in range(1, 21)]
    source.write_text("\n".join(["품번,부품명,수량", *rows]), encoding="utf-8")
    result, _ = sp_profile.run(source, enum_limit=3)
    found = sp_profile.draft(sp_table.read_table(source), result, slug="part", enum_limit=3)
    (one,) = found["types"][0]["properties"]
    assert "EA 는 kg 로 바꿀 수 없다. 사람에게 묻는다" in one["_why"] or (
        "kg 는 EA 로 바꿀 수 없다. 사람에게 묻는다" in one["_why"]
    )
    assert "accept" not in one["_number"]


def _work(tmp_path: Path, spec: dict[str, Any]) -> Path:
    folder = tmp_path / "작업"
    sp_work.init(folder, title="측정")
    _measure_csv(folder / sp_work.SOURCES / "측정.csv")
    (folder / sp_work.MAPPING / "측정.table.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    return folder


def _spec(weight: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": "sp-table/1",
        "types": [
            {
                "type_slug": "part",
                "key": {"column": "품번"},
                "fields": {
                    "weight": weight,
                    "length": {"column": "길이", "number": {"unit": "mm"}},
                },
            }
        ],
    }


def test_대응의_number_가_단위를_떼고_같은_갈래는_바꿔_넣는다(tmp_path: Path) -> None:
    folder = _work(
        tmp_path, _spec({"column": "무게", "number": {"unit": "kg", "accept": {"g": 0.001}}})
    )
    run = folder / "runs" / "2026-12-08-측정"
    ok, report = sp_table.convert(
        folder / sp_work.MAPPING / "측정.table.json",
        folder / sp_work.SOURCES / "측정.csv",
        run,
        root=folder,
    )
    assert ok, report
    (batch,) = (run / "objects").glob("*.json")
    rows = {one["key"]: one for one in json.loads(batch.read_text(encoding="utf-8"))["rows"]}
    assert [rows[f"P-00{n}"]["weight"] for n in range(1, 7)] == [1.2, 0.8, 1.5, 2, 0.5, 3]
    assert rows["P-002"]["length"] == 20
    assert "칸 weight — 단위를 바꿔 넣음: g → kg 8" in report


def test_대응에_없는_단위는_비우고_보고서에(tmp_path: Path) -> None:
    folder = _work(tmp_path, _spec({"column": "무게", "number": {"unit": "kg"}}))
    run = folder / "runs" / "2026-12-08-측정"
    _ok, report = sp_table.convert(
        folder / sp_work.MAPPING / "측정.table.json",
        folder / sp_work.SOURCES / "측정.csv",
        run,
        root=folder,
    )
    (batch,) = (run / "objects").glob("*.json")
    rows = {one["key"]: one for one in json.loads(batch.read_text(encoding="utf-8"))["rows"]}
    assert rows["P-002"].get("weight") is None and rows["P-001"]["weight"] == 1.2
    assert "칸 weight — 대응에 없는 단위 g 8" in report


@pytest.mark.parametrize(
    ("weight", "said"),
    [
        ({"column": "무게", "number": "kg"}, "꼴이어야 합니다"),
        ({"column": "무게", "number": {}, "date": True}, "number 와 date 를 함께"),
        ({"column": "무게", "number": {"accept": {"g": 0}}}, "0 보다 큰 수"),
        ({"column": "무게", "number": {"units": "kg"}}, "모르는 칸 units"),
    ],
)
def test_number_의_틀린_꼴은_막는다(tmp_path: Path, weight: dict[str, Any], said: str) -> None:
    folder = _work(tmp_path, _spec(weight))
    with pytest.raises(sp_table.Stop, match=said):
        sp_table.convert(
            folder / sp_work.MAPPING / "측정.table.json",
            folder / sp_work.SOURCES / "측정.csv",
            folder / "runs" / "2026-12-08-측정",
            root=folder,
        )


def test_정의_초안이_원천_머리글을_도움말로_모양과_유일을_제안으로(tmp_path: Path) -> None:
    source = tmp_path / "부품.csv"
    lines = ["NO,PART_CD,부품명,등록일,중량"]
    for n in range(1, 31):
        lines.append(f"{n},AB-{n:04d},부품 {n}호,2026.01.{n % 28 + 1:02d},{n}")
    source.write_text("\n".join(lines), encoding="utf-8")
    result, _text = sp_profile.run(source, enum_limit=3)
    found = sp_profile.draft(sp_table.read_table(source), result, slug="part", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    assert found["_key_column"] == "PART_CD"
    assert props["등록일"]["help"] == "원천 열 「등록일」 · 원천 표기 YYYY.MM.DD"
    assert props["중량"]["help"] == "원천 열 「중량」"
    # 줄 번호(NO)는 유일해도 unique 를 제안하지 않는다 — 식별자가 아니라 차례다.
    assert "_suggest" not in props["NO"]
    assert found["_label_column"] == "부품명"
    assert "_observed" not in props["중량"], "값은 기본으로 싣지 않는다"
    shown = sp_profile.draft(
        sp_table.read_table(source), result, slug="part", enum_limit=3, show_values=True
    )
    weight = {one["_column"]: one for one in shown["types"][0]["properties"]}["중량"]
    assert weight["_observed"] == {"min": 1.0, "max": 30.0}


def test_모양이_한결같은_코드_칸은_pattern_을_제안한다(tmp_path: Path) -> None:
    source = tmp_path / "설비.csv"
    lines = ["설비코드,라인코드,메모"]
    for n in range(1, 41):
        lines.append(f"EQ-{n:03d},ln{n % 7}x,점검 {n}")
    source.write_text("\n".join(lines), encoding="utf-8")
    result, text = sp_profile.run(source, enum_limit=3)
    found = sp_profile.draft(sp_table.read_table(source), result, slug="eq", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    line = props["라인코드"]["_suggest"]
    assert line["pattern"] == "^[a-z]{2}[0-9][a-z]$"
    assert "자릿수가 늘 수 있으면" in line["why"][0]
    assert "제안(사람에게 묻고 옮긴다): pattern ^[a-z]{2}[0-9][a-z]$" in text
