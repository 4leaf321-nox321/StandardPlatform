"""정제 키트의 숫자 판정이 플랫폼과 한 벌인가 — 쉼표의 자리 · 지수(0.4.124 점검).

키트는 쉼표를 자리와 상관없이 모두 지우고 읽어 소수 쉼표 「1,5 kg」 을 15 kg 으로
옮겼고(플랫폼은 같은 글자를 거절한다), 지수(「1.11e-05」)는 몰라 플랫폼이 받는 수를 숫자로
못 읽었다. 값 → 숫자 표(`number_cases.json`)를 플랫폼 시험
(`backend/tests/unit/test_value_conversion.py`)도 읽으므로, 한쪽만 고치면 어느 한쪽 시험이
떨어진다. 값은 전부 지어낸 것이다.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sp_profile
import sp_table

CASES = json.loads((Path(__file__).with_name("number_cases.json")).read_text(encoding="utf-8"))


def _plain_number(text: str) -> int | float | None:
    """단위 없이 숫자로 읽은 값 — 대응 `number` 가 옮기는 모양(정수면 int). 단위가 붙으면
    None."""
    found = sp_table.number_unit(text)
    if found is None or found[1]:
        return None
    return sp_table._plain(Decimal(found[0]).normalize())


@pytest.mark.parametrize(("text", "expected"), CASES["cases"])
def test_숫자_판정은_플랫폼과_한_표로_맞춘다(text: str, expected: int | float | None) -> None:
    got = _plain_number(text)
    assert got == expected and type(got) is type(expected), (text, got)


def test_쉼표가_세_자리_묶음이_아니면_단위가_붙어도_숫자가_아니다() -> None:
    for text in ("1,5 kg", "0,75 kg", "2,25 kg", "1,5kg", "10,20", "3,5 개"):
        assert sp_table.number_unit(text) is None, text
    assert sp_table.number_unit("1,200 g") == ("1200", "g")
    assert sp_table.number_unit("1,500g") == ("1500", "g")
    assert sp_table.number_unit("12,345.5 mm") == ("12345.5", "mm")


def test_지수를_숫자로_읽는다() -> None:
    assert sp_table.number_unit("1.11e-05") == ("1.11e-05", "")
    assert sp_table.number_unit("1.2E-5 mm") == ("1.2E-5", "mm")
    # 지수 자리가 빈 「12e」 는 예전처럼 단위 e — 숫자 대응의 「대응에 없는 단위」 로 드러난다.
    assert sp_table.number_unit("12e") == ("12", "e")


def test_엑셀_숫자_셀은_지수_없이_쓰고_키트가_다시_숫자로_읽는다() -> None:
    assert sp_table._number("1.11E-05") == "0.0000111"
    assert sp_table._number("5.0000000000000002E-05") == "0.00005"
    assert sp_table._number("-2.5E-07") == "-0.00000025"
    assert sp_table._number("0.30000000000000004") == "0.3"
    assert sp_table._number("1.23456789012346E+15") == "1234567890123460"
    assert sp_table._number("42") == "42"
    for raw in ("1.11E-05", "5E-05", "-2.5E-07", "1.23456789012346E+15"):
        assert _plain_number(sp_table._number(raw)) == float(raw), raw


def _draft(tmp_path: Path, lines: list[str], **kw: Any) -> dict[str, Any]:
    source = tmp_path / "표.csv"
    source.write_text("\n".join(lines), encoding="utf-8")
    table = sp_table.read_table(source)
    result = sp_profile.profile(table, enum_limit=3, **kw)
    return sp_profile.draft(table, result, slug="mat", enum_limit=3, **kw)


def test_정의_초안은_지수_표기_열을_숫자로_보고_이름_칸으로_고르지_않는다(
    tmp_path: Path,
) -> None:
    lines = ["재질코드,열팽창계수,불량률"]
    lines += [f"M-{n:03d},{1 + n / 100:.2f}e-05,{n}e-6" for n in range(1, 31)]
    found = _draft(tmp_path, lines)
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    assert found["_key_column"] == "재질코드"
    # 예전에는 글(unique 제안)이었고, 이름 열이 없으면 「열팽창계수」 가 이름이 되었다.
    assert found["_label_column"] is None
    assert props["열팽창계수"]["data_type"] == "number"
    assert props["불량률"]["data_type"] == "number"


def test_이름_칸은_글_열에서_고르고_숫자_날짜_열은_건너뛴다(tmp_path: Path) -> None:
    lines = ["품번,중량,등록일,비고"]
    lines += [f"P-{n:03d},{n * 1.5},2026-01-{n % 28 + 1:02d},메모 {n}호" for n in range(1, 31)]
    found = _draft(tmp_path, lines)
    assert found["_label_column"] == "비고"
    props = {one["_column"]: one for one in found["types"][0]["properties"]}
    assert props["중량"]["data_type"] == "number" and props["등록일"]["data_type"] == "date"


def test_조사는_소수_쉼표_열을_숫자_단위_섞임으로_보지_않는다(tmp_path: Path) -> None:
    # 유럽 공급사 사양서를 옮긴 「무게」 — 예전에는 15 · 225 · 75 kg 으로 읽어 숫자 대응을
    # 냈다.
    weights = ["1,5 kg", "2,25 kg", "0,75 kg", "3,5 kg"]
    lines = ["품번,부품명,무게"]
    lines += [f'P-{n:03d},부품 {n}호,"{weights[n % 4]}"' for n in range(1, 25)]
    source = tmp_path / "사양.csv"
    source.write_text("\n".join(lines), encoding="utf-8")
    result, _text = sp_profile.run(source, enum_limit=3)
    columns = {one["name"]: one for one in result["columns"]}
    assert "units" not in columns["무게"], columns["무게"]
    found = sp_profile.draft(sp_table.read_table(source), result, slug="part", enum_limit=3)
    weight = {one["_column"]: one for one in found["types"][0]["properties"]}["무게"]
    assert weight["data_type"] != "number" and "_number" not in weight, weight
