"""표에서 타입 만들기의 식별자 제안(ADR 0116) — 「품번 · 사번」 이 속성으로 들어가지 않게.

머리글이 정확히 key · id · 코드일 때만 식별자로 잡아, 품번 · 사번이 속성으로 들어갔다 — 식별자
없는 타입은 다시 넣을 때 같은 것이 둘이 된다. 견본의 유일함은 확신이 아니라서 까닭에 「견본
N행에서」 를 적고, 후보가 여럿이면 고르지 않는다.
"""

from __future__ import annotations

from typing import Any

from app.modules.ontology import inference


def _rows(*columns: tuple[str, list[str]]) -> list[dict[str, Any]]:
    count = len(columns[0][1])
    return [{name: values[n] for name, values in columns} for n in range(count)]


def _by_header(found: inference.Inferred) -> dict[str, inference.ColumnGuess]:
    return {one.header: one for one in found.columns}


def test_빈_칸_없이_모두_다르고_이름에_단서가_있으면_식별자로_제안한다() -> None:
    found = inference.infer(
        _rows(
            ("품번", [f"AB-{n:03d}" for n in range(6)]),
            ("품명", [f"볼트 {n}" for n in range(6)]),
            ("수량", ["1", "2", "2", "3", "1", "5"]),
        )
    )
    columns = _by_header(found)
    assert columns["품번"].role == "key" and "견본 6행에서" in columns["품번"].note
    assert columns["품명"].role == "label"
    assert found.suggested_key_policy == "required"


def test_영문은_낱말로_본다() -> None:
    assert inference.key_hinted("PART_NO") and inference.key_hinted("Serial No.")
    assert inference.key_hinted("ITEM_CD") and inference.key_hinted("모델코드")
    # 글자 조각이 겹칠 뿐인 머리글은 아니다.
    assert not inference.key_hinted("Notes") and not inference.key_hinted("Width")


def test_후보가_둘이면_고르지_않고_까닭에만_적는다() -> None:
    found = inference.infer(
        _rows(
            ("사번", [f"E{n:04d}" for n in range(5)]),
            ("카드번호", [f"C-{n}" for n in range(5)]),
            ("이름", ["가", "나", "다", "라", "마"]),
        )
    )
    columns = _by_header(found)
    assert columns["사번"].role == "property" and columns["카드번호"].role == "property"
    assert "후보가 2개라 고르지 않았습니다" in columns["사번"].note
    assert found.suggested_key_policy == ""


def test_겹치거나_비거나_이름_열이_따로_없으면_제안하지_않는다() -> None:
    repeated = inference.infer(
        _rows(("품번", ["A1", "A1", "A2", "A3"]), ("품명", ["가", "나", "다", "라"]))
    )
    assert _by_header(repeated)["품번"].role == "property"
    blank = inference.infer(
        _rows(("품번", ["A1", "", "A2", "A3"]), ("품명", ["가", "나", "다", "라"]))
    )
    assert _by_header(blank)["품번"].role == "property"
    # 글 열이 품번뿐이면 그 열이 이름이다 — 식별자로 빼면 이름 없는 객체가 된다.
    alone = inference.infer(_rows(("품번", ["A1", "A2", "A3"]), ("수량", ["1", "2", "3"])))
    assert _by_header(alone)["품번"].role == "label"
    # 두 줄이면 모든 열이 「모두 다름」 이다.
    short = inference.infer(_rows(("품번", ["A1", "A2"]), ("품명", ["가", "나"])))
    assert _by_header(short)["품번"].role != "key"


def test_사람이_역할을_정한_열은_건드리지_않는다() -> None:
    found = inference.infer(
        _rows(("품번", ["A1", "A2", "A3"]), ("품명", ["가", "나", "다"])),
        roles={"품번": "property"},
    )
    assert _by_header(found)["품번"].role != "key" and found.suggested_key_policy == ""
