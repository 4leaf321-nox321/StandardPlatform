"""원천 사이 키 후보 · 잇는 표(ADR 0116) — 「어느 열이 어디를 가리키나」 를 이름이 아니라
값으로.

값은 전부 지어낸 것이다.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import sp_links
import sp_profile
import sp_table

PARTS = [f"AB-{1000 + n}" for n in range(40)]


def _csv(path: Path, header: str, rows: list[str]) -> Path:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8-sig")
    return path


def _parts(folder: Path, name: str = "품목표.csv", keys: list[str] = PARTS) -> Path:
    return _csv(
        folder / name,
        "No,PART_NO,품명",
        [f"{n},{key},부품{n}" for n, key in enumerate(keys, start=1)],
    )


def _results(tmp_path: Path, *paths: Path, **options: Any) -> dict[str, Any]:
    result, _ = sp_links.run(
        [str(one) for one in paths], out_dir=tmp_path / "01-조사", **options
    )
    return result


def _column(result: dict[str, Any], source: str, column: str) -> dict[str, Any]:
    return next(
        one for one in result["columns"] if one["source"] == source and one["column"] == column
    )


def test_다른_원천의_키를_가리키는_열을_센다_대소문자와_없는_값까지(tmp_path: Path) -> None:
    rows = []
    for n in range(200):
        item = PARTS[n % len(PARTS)]
        if n % 50 == 0:
            item = item.lower()  # 대소문자만 다름 4행
        if n % 97 == 1:
            item = "ZZ-0000"  # 없음 3행(1 · 98 · 195)
        rows.append(f"L-{n:04d},{item},{n % 7 + 1}")
    lots = _csv(tmp_path / "생산실적.csv", "LOT_NO,ITEM_CD,QTY", rows)
    result = _results(tmp_path, _parts(tmp_path), lots)

    item = _column(result, "생산실적.csv", "ITEM_CD")
    assert item["state"] == "참조" and item["chosen"] == "품목표.csv · PART_NO"
    (hit,) = item["targets"]
    assert (hit["exact"], hit["case"], hit["none"]) == (193, 4, 3)
    # 못 맞춘 값은 가린 패턴으로만.
    assert hit["none_top"] == [["AA-9999", 3]]
    field = item["draft"]["field"]
    assert field == {
        "column": "ITEM_CD",
        "match": {"keys": "@../01-조사/품목표.PART_NO.keys.txt"},
    }
    assert item["draft"]["property"]["data_type"] == "object_ref"
    # 초안이 가리키는 식별자 파일 — 대응 파일(03-대응/)에서 그대로 쓴다.
    written = (tmp_path / "01-조사" / "품목표.PART_NO.keys.txt").read_text(encoding="utf-8")
    assert written.split() == sorted(PARTS)
    saved = json.loads(
        (tmp_path / "01-조사" / "원천-사이-키.json").read_text(encoding="utf-8")
    )
    assert saved["format"] == "sp-links/1" and saved["keys_files"] == [
        "품목표.PART_NO.keys.txt"
    ]
    # QTY(짧은 숫자) · 자기 키(LOT_NO) · 줄 번호(No)는 말하지 않는다.
    named = {(one["source"], one["column"]) for one in result["columns"]}
    assert ("생산실적.csv", "QTY") not in named
    assert ("생산실적.csv", "LOT_NO") not in named and ("품목표.csv", "No") not in named


def test_코드_체계가_다르면_못_찾음으로_가장_가까운_것과_함께_말한다(tmp_path: Path) -> None:
    rows = [
        f"I{n:04d},{PARTS[n % 40] if n % 9 == 0 else f'M{100 + n % 30}'},OK"
        for n in range(180)
    ]
    checks = _csv(tmp_path / "검사결과.csv", "INSP_ID,MAT_CODE,판정", rows)
    result = _results(tmp_path, _parts(tmp_path), checks)
    found = _column(result, "검사결과.csv", "MAT_CODE")
    assert found["state"] == "못 찾음" and found["chosen"] is None
    assert found["targets"][0]["target"] == "품목표.csv · PART_NO"
    assert found["targets"][0]["share"] < 0.3 and "draft" not in found


def test_맞는_곳이_둘이면_고르지_않고_같은_키면_하나로_본다(tmp_path: Path) -> None:
    lots = _csv(
        tmp_path / "실적.csv", "LOT,ITEM", [f"L{n},{PARTS[n % 40]}" for n in range(120)]
    )
    # 같은 품번을 다른 이름의 키로 가진 두 원천 — 서로 90% 넘게 들면 같은 것이다.
    twin = _csv(
        tmp_path / "품목상세.csv",
        "ITEM_KEY,무게",
        [f"{key},{n}.5" for n, key in enumerate(PARTS)],
    )
    same = _results(tmp_path, _parts(tmp_path), twin, lots)
    item = _column(same, "실적.csv", "ITEM")
    assert item["state"] == "참조"
    assert item["same_as"] == ["품목상세.csv · ITEM_KEY"]
    # 품목상세의 키 열은 「가리킨다」 가 아니라 「같은 것」 이다 — 새 타입을 만들지 묻는다.
    detail = _column(same, "품목상세.csv", "ITEM_KEY")
    assert detail["own_key"] and detail["draft"]["same_entity"] == "품목표.csv · PART_NO"
    assert any("새 타입을 만들지 말지" in note for note in detail["notes"])

    # 한쪽에만 있는 키가 반이면 같은 것이 아니다 → 둘 다 90% 넘게 맞는 열은 「여럿」.
    wider = _csv(
        tmp_path / "옛품목.csv",
        "OLD_NO,비고",
        [f"{key},x" for key in PARTS] + [f"CD-{n}," for n in range(60)],
    )
    other = tmp_path / "다른"
    other.mkdir()
    many = _results(other, _parts(tmp_path), wider, lots)
    assert _column(many, "실적.csv", "ITEM")["state"] == "여럿"
    assert "draft" not in _column(many, "실적.csv", "ITEM")


def test_짧은_숫자는_맞아도_제안하지_않는다(tmp_path: Path) -> None:
    codes = _csv(tmp_path / "코드.csv", "CODE,이름", [f"{n},코드{n}" for n in range(1, 30)])
    uses = _csv(
        tmp_path / "사용.csv", "ID,CODE_REF", [f"U{n},{n % 29 + 1}" for n in range(90)]
    )
    result = _results(tmp_path, codes, uses)
    # 코드표의 키가 짧은 숫자라 견줄 키로 삼지 않는다 — 그래서 말할 것도 없다.
    assert all(
        one["column"] != "CODE_REF" or one["state"] != "참조" for one in result["columns"]
    )


def test_앞부분만_적은_원천은_prefix_초안을_낸다(tmp_path: Path) -> None:
    full = [f"SM-X{n:03d}_KOR" for n in range(30)]
    models = _csv(
        tmp_path / "모델.csv", "MODEL,이름", [f"{key},모델{n}" for n, key in enumerate(full)]
    )
    short = _csv(
        tmp_path / "판매.csv",
        "SALE,MODEL_REF",
        [f"S{n},{full[n % 30].split('_')[0]}" for n in range(90)],
    )
    result = _results(tmp_path, models, short)
    ref = _column(result, "판매.csv", "MODEL_REF")
    assert ref["state"] == "앞부분"
    assert ref["draft"]["field"]["match"]["prefix"] is True


def test_두_끝이_모두_키에_맞는_잇는_표는_관계_초안을_낸다(tmp_path: Path) -> None:
    rows = [
        f"{n},{parent},{child},{(n % 5) + 1},EA"
        for n, (parent, child) in enumerate(
            (
                (p, c)
                for p in PARTS[:6]
                for c in PARTS[10:16]
                if (PARTS.index(c) + PARTS.index(p)) % 2
            ),
            start=1,
        )
    ]
    bom = _csv(tmp_path / "BOM.csv", "No,상위품번,하위품번,수량,단위", rows)
    result = _results(tmp_path, _parts(tmp_path), bom)
    (bridge,) = result["bridges"]
    assert bridge["state"] == "관계 후보"
    assert (bridge["src"], bridge["dst"]) == ("상위품번", "하위품번")
    relation = bridge["relation_type"]
    assert relation["slug"] == "rel_draft" and relation["quantity_key"] == "col_4"
    assert [one["data_type"] for one in relation["properties"]] == ["number", "enum"]
    (edge,) = bridge["mapping"]["relations"]
    assert edge["src"] == {
        "column": "상위품번",
        "match": {"keys": "@../01-조사/품목표.PART_NO.keys.txt"},
    }
    assert edge["properties"] == {"col_4": {"column": "수량"}, "col_5": {"column": "단위"}}
    # 줄 번호(No)는 선의 칸이 아니다.
    assert bridge["edge_fields"] == ["수량", "단위"]
    assert any("먼저 넣는다" in one for one in bridge["todo"])


def test_잇는_표의_선의_칸도_엑셀_퍼센트_서식의_배율을_낸다(tmp_path: Path) -> None:
    pairs = [
        (p, c)
        for p in PARTS[:6]
        for c in PARTS[10:16]
        if (PARTS.index(c) + PARTS.index(p)) % 2
    ]
    rows: list[list[Cell]] = [["상위품번", "하위품번", "사용량(%)"]]
    rows += [[p, c, (f"{0.05 * (n % 4 + 1):.2f}", 1)] for n, (p, c) in enumerate(pairs)]
    book = _book(tmp_path / "배합.xlsx", [("배합", "", rows)])
    result = _results(tmp_path, _parts(tmp_path), book)
    (bridge,) = result["bridges"]
    assert bridge["state"] == "관계 후보"
    (share,) = bridge["relation_type"]["properties"]
    # 예전에는 머리글의 단위 % 만 쓰고 배율을 빠뜨려 셀 0.25(25%)가 0.25% 로 들어갔다.
    assert share["data_type"] == "number" and share["unit"] == "%"
    assert share["_number"] == {"scale": 100}


def test_잇는_표의_끝이_키에_안_맞으면_확인_필요(tmp_path: Path) -> None:
    rows = [f"{model},{part},1" for model in ("Q1", "Q2", "Q3") for part in PARTS[:4]]
    bom = _csv(tmp_path / "구성.csv", "모델,부품,수량", rows)
    result = _results(tmp_path, _parts(tmp_path), bom)
    (bridge,) = result["bridges"]
    assert bridge["state"] == "확인 필요" and "relation_type" not in bridge
    assert "「모델」" in bridge["notes"][0]


def test_엑셀은_보이는_시트를_모두_보고_시트_하나만_고를_수도_있다(tmp_path: Path) -> None:
    book = _book(
        tmp_path / "plm.xlsx",
        [
            (
                "품목",
                "",
                [["PART_NO", "품명"], *[[key, f"부품{n}"] for n, key in enumerate(PARTS)]],
            ),
            (
                "BOM",
                "",
                [
                    ["상위", "하위", "수량"],
                    *[[p, c, "2"] for p in PARTS[:5] for c in PARTS[5:9]],
                ],
            ),
            ("숨김", "hidden", [["X"], ["1"]]),
        ],
    )
    assert sp_table.visible_sheets(book) == ["품목", "BOM"]
    result = _results(tmp_path, book)
    assert [one["name"] for one in result["sources"]] == [
        "plm.xlsx 「품목」",
        "plm.xlsx 「BOM」",
    ]
    assert result["bridges"][0]["state"] == "관계 후보"
    assert result["bridges"][0]["mapping"]["source"] == {"sheet": "BOM"}
    # 첫 시트의 결과 이름에는 시트를 안 붙인다(조사 결과의 이름과 같게).
    assert (tmp_path / "01-조사" / "plm.PART_NO.keys.txt").is_file()

    only, _ = sp_links.run([f"{book}#BOM"])
    assert [one["name"] for one in only["sources"]] == ["plm.xlsx 「BOM」"]
    with pytest.raises(sp_links.Stop, match="엑셀에만"):
        sp_links.run([f"{_parts(tmp_path)}#시트"])


def test_플랫폼_타입과도_견주고_이미_들어간_원천은_그_타입으로_묶는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = {
        "types": [
            {
                "slug": "part",
                "label": "부품",
                "usage": "axis",
                "key_policy": "required",
                "object_count": 40,
            },
            {
                "slug": "lot_log",
                "label": "로트",
                "usage": "log",
                "key_policy": "required",
                "object_count": 9,
            },
            {
                "slug": "huge",
                "label": "큰 것",
                "usage": "axis",
                "key_policy": "required",
                "object_count": 50_000,
            },
            {
                "slug": "free",
                "label": "식별자 없음",
                "usage": "axis",
                "key_policy": "none",
                "object_count": 3,
            },
        ]
    }
    fetched: list[str] = []

    def fetch(_server: str, _token: str, slug: str) -> set[str]:
        fetched.append(slug)
        return set(PARTS) if slug == "part" else {"H-1", "H-2", "H-3"}

    monkeypatch.setattr(sp_links.pipeline, "platform_schema", lambda *_: schema)
    monkeypatch.setattr(sp_links.pipeline, "fetch_keys", fetch)
    lots = _csv(
        tmp_path / "실적.csv", "LOT,ITEM", [f"L{n},{PARTS[n % 40]}" for n in range(80)]
    )
    result = _results(tmp_path, _parts(tmp_path), lots, server="http://sp", token="t")
    # 기록 타입 · 식별자 없는 타입은 받지 않고, 큰 타입은 건너뛰었다고 적는다.
    assert fetched == ["part"]
    assert result["platform"]["compared"] == ["part"]
    assert any(one.startswith("huge(") for one in result["platform"]["skipped"])
    item = _column(result, "실적.csv", "ITEM")
    # 품목표가 이미 플랫폼의 part 와 같다 — 「여럿」 이 아니라 part 를 가리킨다.
    assert item["state"] == "참조" and item["chosen"] == "플랫폼 part(부품)"
    assert item["draft"]["field"] == {"column": "ITEM", "match": {"keys": "part"}}
    assert item["draft"]["property"]["ref_type_slug"] == "part"
    own = _column(result, "품목표.csv", "PART_NO")
    assert own["draft"]["type_key"] == {"type_slug": "part", "key": {"column": "PART_NO"}}

    # 짚은 타입은 한도 없이 받는다.
    fetched.clear()
    _results(tmp_path, lots, server="http://sp", token="t", types=["huge"])
    assert fetched == ["huge"]


def test_플랫폼에_닿지_않으면_원천끼리만_견주고_그렇다고_말한다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_args: Any) -> Any:
        raise sp_links.Stop("플랫폼에 닿지 않습니다")

    monkeypatch.setattr(sp_links.pipeline, "platform_schema", down)
    result, text = sp_links.run([str(_parts(tmp_path))], server="http://sp", token="t")
    assert "원천끼리만" in result["platform"]["note"] and "원천끼리만" in text


# --------------------------------------------------------------------------
# 조사의 짝 찾기 — 값 종류가 적은 열도 짝의 한쪽이다(ADR 0116)
# --------------------------------------------------------------------------


def _profile(path: Path) -> dict[str, Any]:
    return sp_profile.profile(sp_table.read_table(path))


def test_값_종류가_적은_열도_짝을_지어_잇는_표를_찾는다(tmp_path: Path) -> None:
    # 모델 14종과 부품 150종에서 고른 쌍 — 예전에는 모델 열(행의 1% 남짓)이 짝 찾기에서 빠져
    # 「두 열로 유일하지 않다」 고 적었다.
    rows = [
        f"BASE-{model:02d},P-{part:04d},{(model * part) % 9 + 1}"
        for model in range(14)
        for part in range(150)
        if (model + part) % 2
    ]
    found = _profile(_csv(tmp_path / "구성.csv", "기본모델,부품,수량", rows))
    assert ["기본모델", "부품"] in found["unique"]["pairs"]
    assert found["bridge"] == {"src": "기본모델", "dst": "부품", "edge_fields": ["수량"]}
    assert "잇는 표 후보" in sp_profile.render(found)


def test_줄_번호가_있어도_잇는_표지만_진짜_식별자가_있으면_아니다(tmp_path: Path) -> None:
    pairs = [(m, p) for m in range(4) for p in range(6) if (m + p) % 3]
    numbered = _csv(
        tmp_path / "a.csv",
        "No,모델,부품",
        [f"{n},M{m},P{p}" for n, (m, p) in enumerate(pairs, 1)],
    )
    assert _profile(numbered)["bridge"]["edge_fields"] == []
    lots = _csv(
        tmp_path / "b.csv",
        "LOT,모델,부품",
        [f"L-{n:03d},M{m},P{p}" for n, (m, p) in enumerate(pairs)],
    )
    assert _profile(lots)["bridge"] is None


def test_짝의_차례는_표의_차례다(tmp_path: Path) -> None:
    # 하위가 종류가 더 많아도 「상위 → 하위」 로 적는다.
    rows = [f"A{p},C{c}" for p in range(3) for c in range(12) if (p + c) % 2]
    found = _profile(_csv(tmp_path / "c.csv", "상위,하위", rows))
    assert found["bridge"]["src"] == "상위" and found["bridge"]["dst"] == "하위"


# --------------------------------------------------------------------------


Cell = str | tuple[str, int]
"""글 칸(inlineStr) · (숫자, 서식 번호 — 0 보통 · 1 백분율)."""
#: 셀 서식 차례 — 0 보통 · 1 백분율(10).
_STYLES = (
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="10"/></cellXfs></styleSheet>'
)


def _cell(ref: str, value: Cell) -> str:
    if isinstance(value, tuple):
        return f'<c r="{ref}" s="{value[1]}"><v>{value[0]}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>'


def _book(path: Path, sheets: Sequence[tuple[str, str, Sequence[Sequence[Cell]]]]) -> Path:
    """작은 통합 문서 — 글 칸(inlineStr)과 서식이 붙은 숫자 칸."""
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/styles.xml", _STYLES)
        for index, (_name, _state, rows) in enumerate(sheets, start=1):
            body = "".join(
                f'<row r="{r}">'
                + "".join(_cell(f"{chr(65 + c)}{r}", value) for c, value in enumerate(row))
                + "</row>"
                for r, row in enumerate(rows, start=1)
            )
            archive.writestr(
                f"xl/worksheets/sheet{index}.xml",
                f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>",
            )
        archive.writestr(
            "xl/workbook.xml",
            f"<workbook {ns} {rns}><sheets>"
            + "".join(
                f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"'
                + (f' state="{state}"' if state else "")
                + "/>"
                for i, (name, state, _rows) in enumerate(sheets, start=1)
            )
            + "</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="x"/>'
                for i in range(1, len(sheets) + 1)
            )
            + "</Relationships>",
        )
    return path
