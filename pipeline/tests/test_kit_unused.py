"""대응에 안 쓴 열을 알리기(ADR 0115) — 버린 열이 흔적 없이 사라지지 않게.

원천에 새 열이 생기거나 대응이 쓸 열을 빠뜨려도, 변환 보고서는 쓴 열만 적어 아무도 몰랐다.
"""

from __future__ import annotations

import json
from pathlib import Path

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
