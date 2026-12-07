"""정의 파일이 플랫폼의 지금 정의보다 낡았으면 검증이 말한다(ADR 0115).

키트의 `02-정의/ontology.json` 은 받은 그때의 사본이다. 그 뒤 온톨로지 담당이 화면에서 이름 ·
도움말을 고쳤으면, 이대로 넣을 때 그 값을 되돌린다 — 미리 보기 전에 검증에서 먼저 듣는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sp_pipeline as pipeline

SERVER = "http://platform.test"
TOKEN = "spt_test"


def _run(tmp_path: Path, ontology: dict[str, Any]) -> Path:
    run = tmp_path / "run"
    pipeline.cmd_init(run, title="부품")
    (run / pipeline.ONTOLOGY).write_text(json.dumps(ontology, ensure_ascii=False), "utf-8")
    return run


def _schema() -> dict[str, Any]:
    return {
        "types": [
            {
                "slug": "part",
                "label": "부품",
                "description": "다른 이름: 파트\n부품 하나",
                "properties": [
                    {"key": "spec", "label": "사양", "help": "도면의 사양 칸", "unit": ""},
                    {"key": "grade", "label": "등급", "enum_options": ["A", "B", "C"]},
                ],
            }
        ],
        "relation_types": [{"slug": "uses", "label": "사용", "description": None}],
    }


def test_플랫폼과_다른_칸만_타입_키_칸이름으로_적는다(tmp_path: Path) -> None:
    run = _run(
        tmp_path,
        {
            "types": [
                {
                    "slug": "part",
                    "label": "부품",
                    "description": "부품 하나",
                    "properties": [
                        {"key": "spec", "label": "규격", "help": "", "data_type": "text"},
                        {"key": "grade", "label": "등급", "enum_options": ["A", "B", "C"]},
                        {"key": "new_one", "label": "새 칸", "data_type": "text"},
                    ],
                },
                {"slug": "brand_new", "label": "새 타입"},
            ],
            "relation_types": [{"slug": "uses", "label": "사용", "description": ""}],
        },
    )
    (warning,) = pipeline.definition_drift(pipeline.load(run), _schema())
    assert "정의 파일이 오래됐을 수 있음" in warning
    assert "다른 칸 2곳: part(description) · part.spec(label, help)" in warning
    assert "platform_schema" in warning
    # 같으면(빈 값과 None 은 같다) 아무 말도 없다 — 새로 만드는 타입 · 칸은 견주지 않는다.
    same = _run(tmp_path / "같음", {"types": [{"slug": "part", "label": "부품"}]})
    assert pipeline.definition_drift(pipeline.load(same), _schema()) == []


def test_검증이_플랫폼에_물어_경고하고_못_읽으면_건너뛴다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _run(tmp_path, {"types": [{"slug": "part", "label": "파트"}]})
    answers: dict[str, tuple[int, Any]] = {"/api/ontology/schema": (200, _schema())}

    def send(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, Any]:
        return answers.get(url.removeprefix(SERVER), (404, {"error": {"message": "없음"}}))

    monkeypatch.setattr(pipeline, "SEND", send)
    _ok, text = pipeline.cmd_validate(run, server=SERVER, token=TOKEN)
    assert (
        "경고: 정의 파일이 오래됐을 수 있음 — 플랫폼의 지금 정의와 다른 칸 1곳: part(label)"
        in text
    )

    answers.clear()
    _ok, text = pipeline.cmd_validate(run, server=SERVER, token=TOKEN)
    assert "정의 파일이 오래됐을" not in text, "스키마를 못 읽으면 경고 없이 넘어간다"


def test_요약은_바뀌는_칸_이름까지_보인다() -> None:
    text = pipeline.summarize(
        {
            "ok": True,
            "preview": "plan",
            "objects": [],
            "ontology": {
                "changes": [
                    {
                        "action": "update",
                        "kind": "property",
                        "slug": "part.spec",
                        "fields": ["label", "help"],
                    },
                    {"action": "create", "kind": "type", "slug": "brand_new", "fields": []},
                    {"action": "unchanged", "kind": "type", "slug": "part", "fields": []},
                ],
                "warnings": ["part.spec: 사람이 고친 값을 되돌립니다 — 이름 · 도움말(…)"],
            },
        }
    )
    assert "  update property part.spec (label, help)" in text
    assert "  create type brand_new\n" in text + "\n"
    assert "경고: part.spec: 사람이 고친 값을 되돌립니다" in text
