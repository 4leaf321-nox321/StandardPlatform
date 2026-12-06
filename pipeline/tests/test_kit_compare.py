"""정답 실행과 새 실행 견주기(ADR 0114) — **수가 맞아야 「나아졌다」 를 믿는다.**

지시문 · 모델을 바꾼 뒤 이 수로 판단한다. 빠진 행을 못 세거나 표기만 다른 날짜를 틀렸다고
세면, 나아진 것을 나빠졌다고(또는 그 반대로) 읽는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sp_compare
import sp_pipeline


def _run(path: Path, objects: dict[str, list[dict[str, Any]]], **extra: Any) -> Path:
    path.mkdir(parents=True)
    (path / "bundle.json").write_text(
        json.dumps({"format": "sp-bundle/1", "title": path.name}), encoding="utf-8"
    )
    (path / "objects").mkdir()
    for slug, rows in objects.items():
        (path / "objects" / f"{slug}.json").write_text(
            json.dumps({"type_slug": slug, "rows": rows}, ensure_ascii=False), encoding="utf-8"
        )
    if extra.get("relations"):
        (path / "relations").mkdir()
        for slug, rows in extra["relations"].items():
            (path / "relations" / f"{slug}.json").write_text(
                json.dumps({"type_slug": slug, "rows": rows}, ensure_ascii=False),
                encoding="utf-8",
            )
    if "unresolved" in extra:
        (path / "unresolved.json").write_text(
            json.dumps(extra["unresolved"], ensure_ascii=False), encoding="utf-8"
        )
    if "ontology" in extra:
        (path / "ontology.json").write_text(
            json.dumps(extra["ontology"], ensure_ascii=False), encoding="utf-8"
        )
    return path


GOLD_TOOLS = [
    {
        "key": "fluent",
        "label": "Ansys Fluent",
        "vendor": "ansys",
        "released": "2024-03-05",
        "physics": ["유체", "열"],
        "cores": 128,
    },
    {"key": "star", "label": "STAR-CCM+", "vendor": "siemens", "released": "2023-11-01"},
    {"key": "openfoam", "label": "OpenFOAM", "vendor": "opencfd"},
    {"key": "old-name", "label": "PowerFLOW", "vendor": "dassault"},
]
NEW_TOOLS = [
    # 표기만 다른 날짜 · 차례만 다른 여러 값 · 1.0 은 같은 값이다.
    {
        "key": "fluent",
        "label": "Ansys  Fluent",
        "vendor": "ansys",
        "released": "2024.03.05",
        "physics": ["열", "유체"],
        "cores": "128",
        "_confidence": 0.95,
    },
    # 참조를 틀렸고 날짜가 빠졌다.
    {"key": "star", "label": "STAR-CCM+", "vendor": "cd-adapco", "_confidence": 0.8},
    # 옛 식별자로 같은 줄을 가리킨다(플랫폼 계획과 같은 규칙).
    {
        "key": "powerflow",
        "renamed_from": "old-name",
        "label": "PowerFLOW",
        "vendor": "dassault",
        "_confidence": 0.92,
    },
    # 정답에 없는 행 · 같은 식별자가 두 번.
    {"key": "comsol", "label": "COMSOL", "vendor": "comsol", "_confidence": 0.75},
    {"key": "fluent", "label": "Fluent", "_confidence": 0.5},
]


def test_행을_식별자로_맞추고_빠진_행_틀린_칸_틀린_참조를_센다(tmp_path: Path) -> None:
    ontology = {
        "types": [
            {
                "slug": "sim_tool",
                "label": "툴",
                "properties": [
                    {"key": "vendor", "data_type": "object_ref", "ref_type_slug": "vendor"},
                    {"key": "released", "data_type": "date"},
                ],
            }
        ]
    }
    gold = _run(tmp_path / "정답", {"sim_tool": GOLD_TOOLS}, ontology=ontology)
    new = _run(tmp_path / "새", {"sim_tool": NEW_TOOLS})
    result = sp_compare.compare(gold, new)

    objects = result["objects"]
    assert (objects["gold"], objects["new"], objects["matched"]) == (4, 5, 3)
    assert objects["missing"] == 1 and objects["extra"] == 2
    assert objects["wrong_refs"] == 1, "vendor 는 참조 칸이다 — 틀린 참조로 따로 센다"
    (tool,) = result["types"]
    assert tool["missing_rows"] == ["openfoam"]
    assert tool["extra_rows"] == ["comsol", "fluent"] and tool["duplicates"] == 1
    assert tool["exact_rows"] == 2, "fluent 는 표기만 다르고 powerflow 는 옛 식별자로 맞았다"
    fields = {row["key"]: row for row in tool["fields"]}
    assert fields["released"]["same"] == 1 and fields["released"]["missing"] == 1
    assert fields["vendor"]["different"] == 1
    assert fields["physics"]["same"] == 1 and fields["cores"]["same"] == 1
    assert fields["label"]["same"] == 3

    bands = {one["band"]: one for one in result["confidence"]}
    assert bands["0.9 이상"]["rows"] == 2 and bands["0.9 이상"]["ratio"] == 1.0
    assert bands["0.7~0.9"]["correct"] == 0, "참조가 틀린 star · 정답에 없는 comsol"
    assert bands["0.7 미만"]["rows"] == 1
    assert result["definitions"]["types"]["missing"] == 1

    line = result["record_line"]
    assert line.startswith("정답 정답 ↔ 새 새:") and "행 재현율 75%" in line
    assert "확신도 0.9 이상 정답률 100%" in line
    text = sp_compare.summary(result)
    assert "빠진 행: openfoam" in text and "틀린 참조 1" in text


def test_식별자_없는_행은_이름으로_맞추고_관계는_틀린_연결을_가린다(tmp_path: Path) -> None:
    gold = _run(
        tmp_path / "g",
        {"finding": [{"label": "브레이크 소음", "severity": "중"}]},
        relations={
            "sim_tool": [
                {"src": "fluent", "relation": "competes_with", "dst": "star"},
                {"src": "fluent", "relation": "made_by", "dst": "ansys"},
            ]
        },
        unresolved=[{"what": "PowerFLOW 개발사"}, {"what": "COMSOL 판"}],
    )
    new = _run(
        tmp_path / "n",
        {"finding": [{"label": "브레이크  소음", "severity": "중"}]},
        relations={
            "sim_tool": [
                {"src": "fluent", "relation": "competes_with", "dst": "openfoam"},
                {"src": "FLUENT", "relation": "made_by", "dst": "ansys"},
            ]
        },
        unresolved=[{"what": "powerflow  개발사"}],
    )
    result = sp_compare.compare(gold, new)
    assert result["objects"]["by_label"] == 1 and result["objects"]["field_agreement"] == 1.0
    links = result["relations"]
    assert (links["matched"], links["wrong_links"]) == (1, 1)
    kinds = {one["relation"]: one for one in result["relation_kinds"]}
    assert kinds["competes_with"]["missing"] == 1 and kinds["made_by"]["recall"] == 1.0
    assert result["unresolved"] == {
        "gold": 2,
        "new": 1,
        "same": 1,
        "only_gold": ["COMSOL 판"],
        "only_new": [],
    }
    assert "틀린 연결 1" in result["record_line"]


def test_명령으로_돌리고_실행_폴더가_아니면_이유를_말한다(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gold = _run(tmp_path / "g", {"sim_tool": GOLD_TOOLS})
    new = _run(tmp_path / "n", {"sim_tool": NEW_TOOLS})
    assert sp_pipeline.main(["compare", str(gold), str(new), "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["objects"]["matched"] == 3
    assert sp_pipeline.main(["compare", str(gold), str(tmp_path / "없음")]) == 2
    assert "실행 폴더가 아닙니다" in capsys.readouterr().err


def test_키트_MCP_는_그룹_작업의_정답_판과_견주고_부르면_결정기록에_한_줄_남긴다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sp_mcp
    import sp_work

    monkeypatch.setenv("SP_WORK_ROOT", str(tmp_path))
    group, mine = tmp_path / "해석팀-정답", tmp_path / "툴목록"
    sp_work.init(group, title="정답 표본")
    sp_work.init(mine, title="툴 목록")
    _run(group / "runs" / "2026-11-01-표본", {"sim_tool": GOLD_TOOLS})
    _run(mine / "runs" / "2026-12-07-표본", {"sim_tool": NEW_TOOLS})

    got = sp_mcp.run_compare("툴목록", "해석팀-정답/runs/2026-11-01-표본", "2026-12-07-표본")
    assert got["objects"]["matched"] == 3 and got["recorded"] is None
    assert "빠진 행: openfoam" in got["summary"]
    assert "추출 견주기" not in (mine / sp_work.DECISIONS).read_text(encoding="utf-8")

    got = sp_mcp.run_compare(
        "툴목록", "해석팀-정답/runs/2026-11-01-표본", "2026-12-07-표본", record=True
    )
    written = (mine / sp_work.DECISIONS).read_text(encoding="utf-8")
    assert "추출 견주기 — 2026-12-07-표본" in written and got["record_line"] in written
    assert "정답 판: 해석팀-정답/runs/2026-11-01-표본" in written
    with pytest.raises(sp_pipeline.Stop, match="같은 폴더"):
        sp_mcp.run_compare("툴목록", "2026-12-07-표본", "runs/2026-12-07-표본")
