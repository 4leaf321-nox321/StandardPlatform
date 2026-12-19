"""대응에 안 쓴 열을 알리기(ADR 0115) — 버린 열이 흔적 없이 사라지지 않게.

원천에 새 열이 생기거나 대응이 쓸 열을 빠뜨려도, 변환 보고서는 쓴 열만 적어 아무도 몰랐다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sp_table
import sp_work


def _convert(folder: Path, run: str) -> tuple[bool, str]:
    mapping = folder / sp_work.MAPPING / "부품.table.json"
    return sp_table.convert(
        mapping, folder / sp_work.SOURCES / "부품.csv", folder / "runs" / run, root=folder
    )


def test_변환은_안_쓴_열을_보고하고_작업_상태가_결정기록에_없는_열을_묻는다(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "작업"
    sp_work.init(folder, title="부품")
    (folder / sp_work.SOURCES / "부품.csv").write_text(
        "코드,이름,비고,담당자,빈열,검사일\nP-1,브레이크,급함,김가,,2024-03-05\nP-2,휠,,이나,,\n",
        encoding="utf-8",
    )
    spec = {
        "format": "sp-table/1",
        "types": [
            {"type_slug": "part", "key": {"column": "코드"}, "label": {"column": "이름"}}
        ],
        "parsers": {},
    }
    (folder / sp_work.MAPPING / "부품.table.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    sp_work.record(folder, topic="버린 열", decision="담당자 열은 사람 이름이라 버린다")

    ok, text = _convert(folder, "2026-12-07-부품")
    assert ok
    assert "대응에 안 쓴 열 4개 — 결정기록에 없는 3개는" in text
    assert "  - 비고 — 찬 행 1/2 · 모양 가가 1" in text
    assert "  - 담당자 — 찬 행 2/2 · 모양 가가 2 (결정기록에 있음)" in text
    assert "  - 빈열 — 찬 행 0/2" in text
    manifest = json.loads(
        (folder / "runs" / "2026-12-07-부품" / "bundle.json").read_text(encoding="utf-8")
    )
    assert [one["column"] for one in manifest["unused_columns"]] == [
        "비고",
        "담당자",
        "빈열",
        "검사일",
    ]
    assert "김가" not in json.dumps(manifest, ensure_ascii=False), "값은 싣지 않는다"

    steps = sp_work.status(folder)["next"]
    (asked,) = [one for one in steps if "대응에 안 쓴 열" in one]
    assert "3개(결정기록에 없음) — 비고 · 빈열 · 검사일" in asked and "담당자" not in asked

    # 대응에 넣거나 결정기록에 남기면 할 일에서 빠진다 — 마지막 변환이 기준이다.
    spec["types"][0]["fields"] = {"inspected_on": {"column": "검사일", "date": True}}
    (folder / sp_work.MAPPING / "부품.table.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    sp_work.record(folder, topic="버린 열", decision="비고 · 빈열은 쓰지 않는다")
    ok, text = _convert(folder, "2026-12-08-부품")
    assert "모두 결정기록에 있습니다" in text
    assert not [one for one in sp_work.status(folder)["next"] if "대응에 안 쓴 열" in one]


def test_대응이_읽는_열은_값_뽑기와_해석기의_검증_자리_모두다() -> None:
    spec = {
        "types": [
            {
                "type_slug": "task",
                "key": {"column": "과제코드"},
                "fields": {"kind": {"collect": {"column": "종류"}}},
            }
        ],
        "relations": [{"src": {"key_of": "task"}, "dst": {"column": "시험장"}}],
        "parsers": {
            "model_name": {
                "column": "모델명",
                "checks": [{"slot": "rev", "suffix_of": "과제명"}, {"when_column": "SRA일"}],
            }
        },
    }
    assert sp_table.used_columns(spec) == {
        "과제코드",
        "종류",
        "시험장",
        "모델명",
        "과제명",
        "SRA일",
    }


def _plan(tmp_path: Path) -> Path:
    """연도별 계획 표 — 대응은 품번 · 품명 · 2025 만 쓰고 2026 · 비고 · NO · 이유는 안 쓴다."""
    folder = tmp_path / "작업"
    sp_work.init(folder, title="계획")
    (folder / sp_work.SOURCES / "계획.csv").write_text(
        "품번,품명,2025,2026,비고,NO,이유\nP-1,브레이크,10,40,급함,1,단가\nP-2,휠,20,50,,2,\n",
        encoding="utf-8",
    )
    spec = {
        "format": "sp-table/1",
        "types": [
            {
                "type_slug": "part",
                "key": {"column": "품번"},
                "label": {"column": "품명"},
                "fields": {"plan_2025": {"column": "2025"}},
            }
        ],
    }
    (folder / sp_work.MAPPING / "계획.table.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    return folder


def _convert_plan(folder: Path, run: str) -> str:
    ok, text = sp_table.convert(
        folder / sp_work.MAPPING / "계획.table.json",
        folder / sp_work.SOURCES / "계획.csv",
        folder / "runs" / run,
        root=folder,
    )
    assert ok
    return text


def _asked(folder: Path) -> list[str]:
    return [one for one in sp_work.status(folder)["next"] if "대응에 안 쓴 열" in one]


def test_결정기록의_틀_글자나_다른_결정의_낱말로는_안_쓴_열이_정해지지_않는다(
    tmp_path: Path,
) -> None:
    # 결정기록의 틀(「## 2026-12-19T… — 식별자」 · 「- 결정:」 · 「- 이유:」)이 「2026」 ·
    # 「이유」 를, 「식별자는 PART_NO」 가 「NO」 를 담는다 — 부분 글자로 보던 때는 넷 중 셋이
    # 말없이 「결정기록에 있음」 이 되어, AI 가 묻지 않고 2026 계획 값을 버렸다(0.4.124 점검).
    folder = _plan(tmp_path)
    sp_work.record(
        folder,
        topic="식별자",
        decision="식별자는 PART_NO 로 한다",
        reason="ERP 와 같은 이름",
        decided_by="김가",
    )
    text = _convert_plan(folder, "2026-12-19-계획")
    assert "대응에 안 쓴 열 4개 — 결정기록에 없는 4개는" in text
    assert 'columns=[열 이름 그대로], source="계획.csv")' in text
    assert "(결정기록에 있음)" not in text
    (asked,) = _asked(folder)
    assert "4개(결정기록에 없음) — 2026 · 비고 · NO · 이유" in asked
    assert 'columns=[열 이름 그대로], source="계획.csv")' in asked


def test_버린_열은_결정에_열_이름을_남기고_작업_상태가_그_이름과_정확히_견준다(
    tmp_path: Path,
) -> None:
    folder = _plan(tmp_path)
    (folder / sp_work.SOURCES / "다른.csv").write_text(
        "품번,NO,비고\nP-1,1,x\n", encoding="utf-8"
    )
    said = sp_work.record(
        folder,
        topic="버린 열",
        decision="2026 계획은 확정 전이고 NO 는 줄 번호라 넣지 않는다",
        columns=[" 2026 ", "NO", "NO", ""],
        source="00-원천/계획.csv",
        decided_by="김가",
    )
    assert said.endswith("— 열 2개(2026 · NO)")
    work = json.loads((folder / sp_work.WORK).read_text(encoding="utf-8"))
    assert [(one["column"], one["source"]) for one in work["decided_columns"]] == [
        ("2026", "계획.csv"),
        ("NO", "계획.csv"),
    ]
    decisions = (folder / sp_work.DECISIONS).read_text(encoding="utf-8")
    assert "- 열: 「2026」 · 「NO」 — 원천 계획.csv" in decisions

    text = _convert_plan(folder, "2026-12-19-계획")
    assert "대응에 안 쓴 열 4개 — 결정기록에 없는 2개는" in text
    assert "  - 2026 — 찬 행 2/2 · 모양 99 2 (결정기록에 있음)" in text
    assert "  - NO — 찬 행 2/2 · 모양 9 2 (결정기록에 있음)" in text
    assert "  - 비고 — 찬 행 1/2 · 모양 가가 1\n" in text
    (asked,) = _asked(folder)
    assert "2개(결정기록에 없음) — 비고 · 이유." in asked

    decided = sp_work.decided_columns(folder)
    assert decided("계획.csv", "NO") and decided("계획.csv", "2026")
    assert not decided("다른.csv", "NO"), "다른 원천의 같은 이름 열은 따로 정한다"
    assert not decided("계획.csv", "N") and not decided("계획.csv", "NO2"), (
        "부분 글자는 아니다"
    )
    assert not decided("계획.csv", "넣지"), "구조로 남긴 결정의 글은 세지 않는다"

    # 원천 없이 남기면 모든 원천의 그 이름이다.
    sp_work.record(
        folder, topic="버린 열", decision="비고는 어디서나 버린다", columns=["비고"]
    )
    decided = sp_work.decided_columns(folder)
    assert decided("계획.csv", "비고") and decided("다른.csv", "비고")
    assert "1개(결정기록에 없음) — 이유." in _asked(folder)[0]


def test_버린_열의_원천은_열_이름과_함께_00_원천의_파일만_받는다(tmp_path: Path) -> None:
    folder = _plan(tmp_path)
    before = (folder / sp_work.DECISIONS).read_text(encoding="utf-8")
    with pytest.raises(sp_work.Stop, match="열 이름"):
        sp_work.record(folder, topic="버린 열", decision="버린다", source="계획.csv")
    for where in ("없음.csv", "../work.json", "../00-원천/계획.csv"):
        with pytest.raises(sp_work.Stop, match="없는 원천입니다"):
            sp_work.record(
                folder, topic="버린 열", decision="버린다", columns=["비고"], source=where
            )
    assert (folder / sp_work.DECISIONS).read_text(encoding="utf-8") == before
    assert "decided_columns" not in json.loads(
        (folder / sp_work.WORK).read_text(encoding="utf-8")
    )


def test_옛_글_결정은_버린_열_주제의_결정에_낱말로_있을_때만_센다(
    tmp_path: Path,
) -> None:
    # 구조로 남기기 전의 작업 폴더 — 「버린 열」 주제로 글만 적은 결정은 계속 센다(다시 묻지
    # 않게).
    folder = _plan(tmp_path)
    sp_work.record(
        folder,
        topic="버린 열",
        decision="비고는 메모라 버린다 · 2026년 값은 다음 달에 받는다 · PART_NO 는 안 쓴다",
        reason="넣을 이유가 없다",
    )
    sp_work.record(folder, topic="미해결 답", decision="이유 열은 버린다")
    decided = sp_work.decided_columns(folder)
    assert decided("계획.csv", "비고")
    assert not decided("계획.csv", "2026"), "「2026년」 은 「2026」 열이 아니다"
    assert not decided("계획.csv", "NO"), "「PART_NO」 는 「NO」 열이 아니다"
    assert not decided("계획.csv", "이유"), "이유 글 · 다른 주제의 결정 · 「- 이유:」 틀"
    assert not decided("계획.csv", "결정"), "「- 결정:」 틀은 세지 않는다"


def test_매크로_통합_문서도_엑셀_원천으로_할_일이_뜬다(tmp_path: Path) -> None:
    # `.xlsm` 이 「기타」 이던 때는 조사 · 대응 · 변환 · 안 쓴 열 할 일이 아예 뜨지 않았다.
    folder = tmp_path / "작업"
    sp_work.init(folder, title="계획")
    (folder / sp_work.SOURCES / "계획.xlsm").write_bytes(b"PK")
    state = sp_work.status(folder)
    assert [(one["name"], one["kind"]) for one in state["sources"]] == [("계획.xlsm", "엑셀")]
    assert "계획.xlsm: 조사 — source_profile(다른 시트는 sheet)" in state["next"]
