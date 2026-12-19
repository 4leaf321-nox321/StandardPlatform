"""표 모양 · 단위 · 정의 칸 초안(ADR 0117) — 사람이 꾸민 엑셀을 기계가 그대로 읽던 자리.

두 줄 머리글의 둘째 줄은 값이 되고, 소계 행은 객체가 되고, 「12.5kg」 은 플랫폼이 숫자로 안
받아 묶음이 막혔다. 수식 오류 칸(「#N/A」)은 글로 실렸다. 값은 전부 지어낸 것이다.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
import sp_profile
import sp_table
import sp_work

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

#: 셀 서식 차례 — 0 보통 · 1 「0.0" kg"」 · 2 백분율(10) · 3 날짜(14) · 4 「#,##0,"천원"」(끝
#: 쉼표 — 셀 값을 1000 으로 나눠 보인다) · 5 「#,##0,」(단위 없이 나눠 보인다) · 6 날짜와 시각
#: (`yyyy-mm-dd hh:mm`) · 시각만 — 7 h:mm(20) · 8 [h]:mm:ss(46, 경과 시간) · 9 사용자
#: 「hh:mm」 · 10 사용자 「[h]:mm」 · 11 한국어 판 h"시" mm"분"(32) · 12 h:mm:ss(21).
_STYLES = (
    f"<styleSheet {_NS}>"
    '<numFmts count="6"><numFmt numFmtId="164" formatCode="0.0&quot; kg&quot;"/>'
    '<numFmt numFmtId="165" formatCode="#,##0,&quot;천원&quot;"/>'
    '<numFmt numFmtId="166" formatCode="#,##0,"/>'
    '<numFmt numFmtId="167" formatCode="yyyy\\-mm\\-dd hh:mm"/>'
    '<numFmt numFmtId="168" formatCode="hh:mm"/>'
    '<numFmt numFmtId="169" formatCode="[h]:mm"/></numFmts>'
    '<cellXfs count="13"><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="10"/>'
    '<xf numFmtId="14"/><xf numFmtId="165"/><xf numFmtId="166"/><xf numFmtId="167"/>'
    '<xf numFmtId="20"/><xf numFmtId="46"/><xf numFmtId="168"/><xf numFmtId="169"/>'
    '<xf numFmtId="32"/><xf numFmtId="21"/>'
    "</cellXfs></styleSheet>"
)


class Error(str):
    """수식 오류 칸(`t="e"`) — 엑셀이 계산하지 못한 값(`#N/A` · `#REF!`)."""


Cell = str | tuple[str, int] | tuple[str, int, str] | None
"""글(`Error` 면 수식 오류) · (숫자, 서식) · (숫자, 서식, 수식) · 빈 칸."""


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
            if isinstance(cell, Error):
                cells.append(
                    f'<c r="{ref}" t="e"><f>VLOOKUP(A{number},목록!A:B,2,0)</f>'
                    f"<v>{escape(cell)}</v></c>"
                )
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


# --------------------------------------------------------------------------
# 숫자의 쉼표 · 지수, 수식 오류 칸(0.4.124 점검)
# --------------------------------------------------------------------------


def _convert(
    tmp_path: Path,
    source: str,
    fill: Callable[[Path], object],
    key: str,
    fields: dict[str, Any],
) -> tuple[str, dict[str, dict[str, Any]]]:
    """작업 폴더에 원천 하나와 대응(타입 part)을 두고 옮긴다 → (보고서, 식별자 → 행)."""
    folder = tmp_path / "작업"
    sp_work.init(folder, title="원천")
    path = folder / sp_work.SOURCES / source
    fill(path)
    spec = {
        "format": "sp-table/1",
        "types": [{"type_slug": "part", "key": {"column": key}, "fields": fields}],
    }
    mapping = folder / sp_work.MAPPING / f"{Path(source).stem}.table.json"
    mapping.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    run = folder / "runs" / "2026-12-19-원천"
    _ok, report = sp_table.convert(mapping, path, run, root=folder)
    rows: dict[str, dict[str, Any]] = {}
    for batch in sorted((run / "objects").glob("*.json")):
        for one in json.loads(batch.read_text(encoding="utf-8"))["rows"]:
            rows[one["key"]] = one
    return report, rows


def test_대응의_number_는_소수_쉼표_값을_10배로_옮기지_않고_비워_보고서에(
    tmp_path: Path,
) -> None:
    # 유럽 공급사 사양서의 「무게」 — 예전에는 15 · 225 · 75 kg 이 문제 0 으로 실렸다.
    weights = ["1,5 kg", "2,25 kg", "800 g", "1,200 g", "3 kg", "0,75 kg", "10,20", "1.5e3 g"]
    weights += ["1e999999999 kg", "2e400"]
    lines = ["품번,무게", *(f'P-{n},"{one}"' for n, one in enumerate(weights, start=1))]
    report, rows = _convert(
        tmp_path,
        "사양.csv",
        lambda path: path.write_text("\n".join(lines), encoding="utf-8"),
        "품번",
        {"weight": {"column": "무게", "number": {"unit": "kg", "accept": {"g": 0.001}}}},
    )
    got = [rows[f"P-{n}"].get("weight") for n in range(1, len(weights) + 1)]
    assert got == [None, None, 0.8, 1.2, 3, None, None, 1.5, None, None]
    assert "칸 weight — 숫자가 아닌 값 4: " in report, report
    assert "칸 weight — 너무 큰 숫자 2: " in report, report
    assert "칸 weight — 단위를 바꿔 넣음: g → kg 3" in report, report


def test_엑셀의_아주_작은_수는_지수_없이_읽어_숫자로_초안하고_옮긴다(tmp_path: Path) -> None:
    rows: list[list[Cell]] = [["재질코드", "재질명", "열팽창계수", "불량률"]]
    for n in range(1, 25):
        rows.append(
            [f"M-{n:03d}", f"재질 {n}", (f"{1.1 + n / 100:.3f}E-05", 0), (f"{n}E-06", 0)]
        )
    path = _book(tmp_path / "재질.xlsx", rows)
    table = sp_table.read_table(path)
    assert table.rows[0][1]["열팽창계수"] == "0.0000111"
    assert table.rows[0][1]["불량률"] == "0.000001"
    result, _text = sp_profile.run(path, enum_limit=3)
    found = sp_profile.draft(table, result, slug="mat", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 예전에는 「1.11e-05」 로 읽어 글(unique 제안) 칸이 되었다.
    assert props["열팽창계수"]["data_type"] == "number"
    assert props["불량률"]["data_type"] == "number"
    _report, objects = _convert(
        tmp_path,
        "재질.xlsx",
        lambda target: _book(target, rows),
        "재질코드",
        {"cte": {"column": "열팽창계수", "number": {}}},
    )
    assert objects["M-001"]["cte"] == 1.11e-05 and objects["M-024"]["cte"] == 1.34e-05


def _supplied(rows: int = 24) -> list[list[Cell]]:
    """공급사 · 재질이 다른 시트를 VLOOKUP 하는 표 — 못 찾은 행이 #N/A · #REF!."""
    suppliers: list[Cell] = ["대한정밀", "한빛금속", Error("#N/A")]
    materials: list[Cell] = ["AL6061", "SS400", "SUS304", Error("#REF!")]
    out: list[list[Cell]] = [["품번", "부품명", "공급사", "재질"]]
    for n in range(1, rows + 1):
        out.append([f"P-{n:03d}", f"부품 {n}호", suppliers[n % 3], materials[n % 4]])
    return out


#: `_supplied()` 의 수식 오류 — 공급사는 3행부터 세 행마다, 재질은 4행부터 네 행마다.
_ERRORS = {
    "count": 14,
    "kinds": {"#N/A": 8, "#REF!": 6},
    "columns": {
        "공급사": {"count": 8, "rows": [3, 6, 9, 12, 15, 18, 21, 24]},
        "재질": {"count": 6, "rows": [4, 8, 12, 16, 20, 24]},
    },
}


def test_수식_오류_칸은_빈칸으로_읽고_표_모양에_열과_행을_알린다(tmp_path: Path) -> None:
    rows = _supplied()
    # 수식을 아래로 끌어 둔 빈 행 — 오류뿐이라 빈 행으로 건너뛴다(값 행의 오류로 세지 않는다).
    rows.append([None, None, Error("#N/A"), Error("#N/A")])
    table = sp_table.read_table(_book(tmp_path / "부품.xlsx", rows))
    values = {row["품번"]: row for _number, row in table.rows}
    assert values["P-002"]["공급사"] == "" and values["P-003"]["재질"] == ""
    assert values["P-001"]["공급사"] == "한빛금속"
    assert len(table.rows) == 24 and table.blank_rows == 1
    assert table.layout["formula_errors"] == _ERRORS
    text = "\n".join(sp_table.layout_lines(table.layout))
    assert (
        "수식 오류 값 14개(#N/A 8 · #REF! 6) — 공급사 8(3 · 6 · 9 · 12 · 15 · 18 · 21 · 24행)"
        " · 재질 6(4 · 8 · 12 · 16 · 20 · 24행)" in text
    ), text
    assert "빈칸으로 읽었다" in text


def test_조사_초안은_수식_오류를_고를_값에_넣지_않고_까닭을_남긴다(tmp_path: Path) -> None:
    path = _book(tmp_path / "부품.xlsx", _supplied())
    result, text = sp_profile.run(path, show_values=True, enum_limit=5)
    assert result["layout"]["formula_errors"] == _ERRORS
    assert "수식 오류 값 14개(#N/A 8 · #REF! 6)" in text
    assert "수식 오류 값 14" in sp_profile.brief(result)
    found = sp_profile.draft(
        sp_table.read_table(path), result, slug="part", show_values=True, enum_limit=5
    )
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 예전에는 ['#N/A', '대한정밀', '한빛금속'] · ['#REF!', 'AL6061', 'SS400', 'SUS304'].
    assert props["공급사"]["enum_options"] == ["대한정밀", "한빛금속"]
    assert props["재질"]["enum_options"] == ["AL6061", "SS400", "SUS304"]
    assert any("수식 오류 값(#N/A · #REF!)" in note for note in found["_notes"]), found[
        "_notes"
    ]


def test_옮기기는_수식_오류를_글_칸에_싣지_않고_보고서_머리에_알린다(tmp_path: Path) -> None:
    report, rows = _convert(
        tmp_path,
        "부품.xlsx",
        lambda path: _book(path, _supplied()),
        "품번",
        {"supplier": {"column": "공급사"}, "material": {"column": "재질"}},
    )
    assert rows["P-002"].get("supplier") is None and rows["P-001"]["supplier"] == "한빛금속"
    assert rows["P-003"].get("material") is None
    assert not any("#" in str(one.get("supplier")) for one in rows.values())
    assert "표 모양(먼저 볼 것):" in report
    assert "수식 오류 값 14개(#N/A 8 · #REF! 6)" in report, report


def test_CSV_에_남은_엑셀_오류_글도_빈칸으로_읽고_알린다(tmp_path: Path) -> None:
    source = tmp_path / "부품.csv"
    lines = ["품번,공급사,비고"]
    lines += [f"P-{n},{'#N/A' if n % 3 == 0 else '대한정밀'},메모" for n in range(1, 10)]
    lines.append("P-10,대한정밀,#DIV/0!")
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    values = {row["품번"]: row for _number, row in table.rows}
    assert values["P-3"]["공급사"] == "" and values["P-10"]["비고"] == ""
    assert table.layout["formula_errors"] == {
        "count": 4,
        "kinds": {"#N/A": 3, "#DIV/0!": 1},
        "columns": {
            "공급사": {"count": 3, "rows": [4, 7, 10]},
            "비고": {"count": 1, "rows": [11]},
        },
    }


# --------------------------------------------------------------------------
# 셀 값과 보이는 값이 다른 표시 형식 · 날짜와 시각 열(0.4.124 점검)
# --------------------------------------------------------------------------


def _sales(path: Path) -> Path:
    """품질 · 재무 표 — 「불량률(%)」 은 % 서식(셀 0.011 → 1.1%), 「매출(천원)」 · 「매출2」 는
    `#,##0,"천원"`(셀 1234567 → 1,235천원), 「원가」 는 단위 없이 `#,##0,`."""
    rows: list[list[Cell]] = [["품번", "부품명", "불량률(%)", "매출(천원)", "매출2", "원가"]]
    for n in range(1, 25):
        rows.append(
            [
                f"P-{n:03d}",
                f"부품 {n}호",
                (f"{0.01 + n / 1000:.3f}", 2),
                (str(1234567 * n), 4),
                (str(2345678 + n), 4),
                (str(987654 + n), 5),
            ]
        )
    return _book(path, rows)


@pytest.mark.parametrize(
    ("code", "unit", "divisor"),
    [
        ('#,##0,"천원"', "천원", 1000),
        ('#,##0,,"백만원"', "백만원", 1_000_000),
        ('#,##0,"천원";[빨강]-#,##0,"천원"', "천원", 1000),
        ("0.0,", "", 1000),
        ("[$-412]#,##0,", "", 1000),
        ('#,##0,"(단위:1000원)"', "", 1000),
        ("#,##0", "", 1),
        ("#,##0.00_);(#,##0.00)", "", 1),
        ('0.0" kg"', "kg", 1),
        ("0%", "", 1),
    ],
)
def test_표시_형식의_끝_쉼표는_셀_값을_1000으로_나눠_보이는_수다(
    code: str, unit: str, divisor: int
) -> None:
    # 예전에는 끝 쉼표를 안 세어 「천원」 만 단위로 알렸다 — 셀에는 원 단위 값이 있다.
    style = sp_table._style_of(code)
    assert (style.unit, style.divisor) == (unit, divisor)


def test_끝_쉼표_서식은_표_모양에_나눠_보이는_수를_알린다(tmp_path: Path) -> None:
    table = sp_table.read_table(_sales(tmp_path / "실적.xlsx"))
    assert table.rows[0][1]["매출(천원)"] == "1234567", "셀에 저장된 값 그대로 읽는다"
    assert table.layout["format_divisors"] == {"매출(천원)": 1000, "매출2": 1000, "원가": 1000}
    assert table.layout["format_units"] == {"매출(천원)": "천원", "매출2": "천원"}
    assert table.layout["percent"] == ["불량률(%)"]
    text = "\n".join(sp_table.layout_lines(table.layout))
    assert "매출(천원) ÷1,000 · 매출2 ÷1,000 · 원가 ÷1,000" in text, text


def test_정의_초안은_퍼센트와_끝_쉼표_서식의_배율을_머리글에_단위가_있어도_낸다(
    tmp_path: Path,
) -> None:
    path = _sales(tmp_path / "실적.xlsx")
    result, _text = sp_profile.run(path, enum_limit=3)
    found = sp_profile.draft(
        sp_table.read_table(path), result, slug="part", enum_limit=3, show_values=True
    )
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 예전에는 머리글의 단위 % 만 쓰고 scale 을 빠뜨려 1.1% 가 0.011% 로, 「천원」 만 단위로 써
    # 1,235천원이 1,234,567천원으로 들어갔다.
    defect, sales, sales2, cost = (
        props["불량률(%)"],
        props["매출(천원)"],
        props["매출2"],
        props["원가"],
    )
    assert defect["unit"] == "%" and defect["_number"] == {"scale": 100}
    assert "셀의 값은 비율" in defect["_why"]
    assert sales["unit"] == "천원" and sales["_number"] == {"scale": 0.001}
    assert sales2["unit"] == "천원" and sales2["_number"] == {"scale": 0.001}
    assert "1,000 으로 나눠 보인다" in sales2["_why"]
    # 보이는 단위를 모르면 배율을 짐작하지 않고 묻는다 — 셀 값 그대로.
    assert "unit" not in cost and "_number" not in cost
    assert "사람과 정한다" in cost["_why"]
    # 본 범위도 넣을 값으로 — 셀 값(0.011)으로 max 를 정하면 넣는 값(1.1)이 모두 넘친다.
    assert defect["_observed"] == {"min": 1.1, "max": 3.4}
    assert sales2["_observed"] == {"min": 2345.679, "max": 2345.702}
    _report, rows = _convert(
        tmp_path,
        "실적.xlsx",
        _sales,
        "품번",
        {
            "defect": {"column": "불량률(%)", "number": defect["_number"]},
            "sales": {"column": "매출(천원)", "number": sales["_number"]},
        },
    )
    assert rows["P-001"]["defect"] == 1.1 and rows["P-024"]["defect"] == 3.4
    assert rows["P-001"]["sales"] == 1234.567 and rows["P-002"]["sales"] == 2469.134


def test_머리글의_단위가_표시_형식과_다르면_사람에게_묻는다() -> None:
    ratio = ["0.015", "0.02", "0.031"] * 8
    odd = sp_profile._guess(
        "불량률(ppm)", ratio, show_values=False, enum_limit=3, percent=True
    )
    assert odd["unit"] == "%" and odd["_number"] == {"scale": 100}
    assert "머리글의 (ppm) 는 표시 형식(%)과 달라" in odd["_why"]
    won = ["1234567", "2345678", "3456789"] * 8
    raw = sp_profile._guess(
        "매출(원)",
        won,
        show_values=False,
        enum_limit=3,
        format_unit="천원",
        format_divisor=1000,
    )
    # 셀 값이 원이면 그대로가 맞고, 보이는 천원으로 넣으려면 배율이 필요하다 — 고르지 않는다.
    assert raw["unit"] == "원" and "_number" not in raw
    assert "사람에게 묻는다" in raw["_why"]
    million = sp_profile._guess(
        "매출",
        won,
        show_values=False,
        enum_limit=3,
        format_unit="백만원",
        format_divisor=10**6,
    )
    assert million["unit"] == "백만원" and million["_number"] == {"scale": 1e-06}
    # 표시 형식의 글자 「%」(따옴표 안)는 비율이 아니라 이미 % 숫자다 — 배율이 없다.
    literal = sp_profile._guess(
        "불량률", ["1.5", "2", "3.1"] * 8, show_values=False, enum_limit=3, format_unit="%"
    )
    assert literal["unit"] == "%" and "_number" not in literal


def test_엑셀의_날짜와_시각_열은_datetime_으로_초안하고_이름_칸으로_고르지_않는다(
    tmp_path: Path,
) -> None:
    base = datetime(1899, 12, 30)
    rows: list[list[Cell]] = [["측정번호", "측정일시", "온도"]]
    for n in range(1, 25):
        at = datetime(2026, 3, 2, 9, 5) + timedelta(hours=7 * n)
        serial = (at - base) / timedelta(days=1)
        rows.append([f"M-{n:03d}", (repr(serial), 6), (f"{20 + n / 10:.1f}", 0)])
    path = _book(tmp_path / "측정.xlsx", rows)
    table = sp_table.read_table(path)
    assert table.rows[0][1]["측정일시"] == "2026-03-02 16:05:00"
    result, _text = sp_profile.run(path, enum_limit=3)
    found = sp_profile.draft(table, result, slug="measure", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 예전에는 이름 칸(「측정일시」)으로 골라 객체 이름이 「2026-03-02 16:05:00」 이 되었고,
    # 이름 열이 있으면 글 칸이었다 — 플랫폼 표 추론은 같은 값을 datetime 으로 본다.
    assert found["_key_column"] == "측정번호"
    assert found["_label_column"] is None
    assert props["측정일시"]["data_type"] == "datetime"
    assert props["측정일시"]["_why"] == "값 24개 중 24개가 날짜와 시각"


def test_이름_칸은_짧은_글_열에서만_고르고_주소_긴_글_열은_건너뛴다(tmp_path: Path) -> None:
    source = tmp_path / "문서.csv"
    lines = ["문서번호,링크,요약,비고"]
    for n in range(1, 31):
        summary = f"{n}번 문서는 " + "시험 조건과 판정 기준을 정리한 내용이다. " * 4
        lines.append(f"D-{n:03d},https://docs.example/d/{n},{summary},메모 {n}호")
    source.write_text("\n".join(lines), encoding="utf-8")
    result, _text = sp_profile.run(source, enum_limit=3)
    found = sp_profile.draft(sp_table.read_table(source), result, slug="doc", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    # 예전에는 종류가 같으면 앞 열인 「링크」 가 이름 칸이 되었다(객체 이름이 주소 · 긴 글).
    assert found["_label_column"] == "비고"
    assert props["링크"]["data_type"] == "url" and props["요약"]["data_type"] == "text_long"


def test_시각만_보이는_엑셀_칸은_기준일을_붙이지_않고_시각으로_읽는다(tmp_path: Path) -> None:
    """**시각 서식을 날짜로 읽었다**(0.4.124 점검) — 근무표에서 「09:30」 으로 보이는 셀이
    「1899-12-30 09:30:00」 으로, 30시간 경과([h]:mm:ss)가 「1899-12-31 06:00:00」 으로,
    사용자 서식 hh:mm 의 「17:45」 가 「0.739583333333333」 으로 실렸다. 글 칸이면 문제 없이
    그대로 저장됐다."""
    rows: list[list[Cell]] = [["사번", "시작", "작업시간", "종료", "누적", "점심", "퇴근"]]
    rows.append(
        [
            "E-1",
            ("0.395833333333333", 7),
            ("0.885416666666667", 8),
            ("0.739583333333333", 9),
            ("1.5", 10),
            ("0.5", 11),
            ("0.75", 12),
        ]
    )
    rows.append(
        [
            "E-2",
            ("0.396145833333333", 7),
            ("1.25", 8),
            ("45356.5451388889", 9),
            ("0.0625", 10),
            ("0.541666666666667", 11),
            ("0.999999999", 12),
        ]
    )
    table = sp_table.read_table(_book(tmp_path / "근무표.xlsx", rows))
    first, second = (row for _number, row in table.rows)
    assert (first["시작"], first["작업시간"], first["종료"]) == ("09:30", "21:15:00", "17:45")
    # 초가 있으면 초까지 · 경과 시간은 날로 넘기지 않고 시간 수로 · 날짜가 든 값은 날짜와
    # 시각으로.
    assert (second["시작"], second["작업시간"], second["종료"]) == (
        "09:30:27",
        "30:00:00",
        "2024-03-05 13:05:00",
    )
    assert (first["누적"], second["누적"]) == ("36:00", "01:30")
    assert (first["점심"], second["점심"]) == ("12:00", "13:00"), '한국어 판 h"시" mm"분"'
    assert (first["퇴근"], second["퇴근"]) == ("18:00:00", "00:00:00")

    # 조사도 날짜(해 1899 — 범위 밖)로 세지 않고, 초안은 글 칸으로 두되 이름 칸으로 고르지
    # 않는다.
    rows = [["사번", "시작"]]
    rows.extend([f"E-{n}", (str((8 * 60 + 15 * n) / 1440), 7)] for n in range(1, 13))
    path = _book(tmp_path / "근무표2.xlsx", rows)
    result, text = sp_profile.run(path, enum_limit=3)
    found = sp_profile.draft(sp_table.read_table(path), result, slug="shift", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    assert "1899" not in text, text
    assert found["_label_column"] is None
    assert props["시작"]["data_type"] == "text"
    assert props["시작"]["_why"].startswith("값 12개 중 12개가 시각(HH:MM)")


def test_100시간이_넘는_경과_시간도_시각으로_세고_이름_칸으로_고르지_않는다(
    tmp_path: Path,
) -> None:
    """**시각만 적힌 값의 규칙이 날짜 뒤의 시각 규칙과 같은 이름이었다**(0.4.124 점검 고침의
    검토) — 뒤에 정한 것(시가 두 자리)이 앞의 것을 덮어 「101:00:00」 을 시각으로 못 셌다.
    그래서 이름 열이 없는 근무표에서 「누적근무」 가 이름 칸이 되고 근거에 시각이라는 말도
    없었으며, 「12:99」 는 시각으로 셌다. 30시간 아래만 보던 시험은 이것을 못 봤다."""
    rows: list[list[Cell]] = [["사번", "누적근무"]]
    rows.extend([f"E-{n:03d}", (str((100 + n) / 24), 8)] for n in range(1, 25))
    path = _book(tmp_path / "누적.xlsx", rows)
    table = sp_table.read_table(path)
    assert (table.rows[0][1]["누적근무"], table.rows[-1][1]["누적근무"]) == (
        "101:00:00",
        "124:00:00",
    )
    assert sp_table.clock_of("101:00:00") and sp_table.clock_of("12345:30")
    assert not sp_table.clock_of("12:99") and not sp_table.clock_of("9:5")

    result, _text = sp_profile.run(path, enum_limit=3)
    found = sp_profile.draft(table, result, slug="shift", enum_limit=3)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    assert found["_label_column"] is None
    assert props["누적근무"]["data_type"] == "text"
    assert props["누적근무"]["_why"].startswith("값 24개 중 24개가 시각(HH:MM)")


def test_정의_초안은_열마다_값을_한_번만_훑는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """이름 칸 후보를 거르느라 칸 초안을 한 번 더 구하던 것(0.4.124 점검 고침의 검토) — 10만
    행 · 열 10개인 표의 초안이 2.5초에서 5.4초가 되었다. 날짜 판정은 열마다 값 하나에 한
    번이다."""
    source = tmp_path / "부품.csv"
    lines = ["품번,품명,비고,측정일시,중량"]
    for n in range(1, 31):
        lines.append(f"P-{n:03d},부품 {n}호,메모 {n},2026-03-{n:02d} 09:05:00,{n * 0.37:.2f}")
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    result, _text = sp_profile.run(source, enum_limit=5)
    seen: list[str] = []
    real = sp_profile.date_kind

    def counted(text: str) -> tuple[str, str]:
        seen.append(text)
        return real(text)

    monkeypatch.setattr(sp_profile, "date_kind", counted)
    found = sp_profile.draft(table, result, slug="part", enum_limit=5)
    assert (found["_key_column"], found["_label_column"]) == ("품번", "품명")
    # 식별자 열 밖의 넷을 30행씩 — 두 번 훑던 때는 후보 넷을 한 번씩 더 훑어 210번이었다.
    assert len(seen) == 4 * 30, len(seen)


@pytest.mark.parametrize(
    ("code", "time", "seconds"),
    [
        ("hh:mm", "clock", False),
        ("h:mm:ss", "clock", True),
        ("mm:ss", "clock", True),
        ('h"시" mm"분"', "clock", False),
        ("[$-412]AM/PM h:mm", "clock", False),
        ("[h]:mm", "elapsed", False),
        ("[h]:mm:ss", "elapsed", True),
        ("[mm]:ss", "elapsed", True),
        ("yyyy-mm-dd hh:mm", "", False),
        ("mmm", "", False),
        ('0"시간"', "", False),
        ("#,##0_);(#,##0)", "", False),
    ],
)
def test_사용자_서식에서_시각만_보이는_것을_가린다(
    code: str, time: str, seconds: bool
) -> None:
    # 분(m)은 시 · 초 곁에서만 분이다 — 홀로면 달(`mmm` 은 달 이름). 연 · 일이 있으면 날짜다.
    style = sp_table._style_of(code)
    assert (style.time, style.seconds) == (time, seconds)
    assert style.date is (code == "yyyy-mm-dd hh:mm")
