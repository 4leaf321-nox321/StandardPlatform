"""한 파일 API 문서(`app/api_reference.py`, ADR 0116) — 서버 없이, 바깥 주소 없이 열리고,
연산마다 누가 부를 수 있는지를 말한다."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

from app import api_reference

BACKEND = Path(__file__).resolve().parents[2]


def _spec() -> dict[str, Any]:
    return {
        "info": {"title": "시험", "version": "", "description": "**인증** — `Bearer`"},
        "paths": {
            "/api/core/{type_slug}": {
                "get": {
                    "tags": ["core"],
                    "description": "한 쪽 <script>alert(1)</script>\n\n- 첫째 `since`\n- 둘째",
                    "security": [{"bearer": []}],
                    "x-sp-scope": ["read", "core:read"],
                    "parameters": [
                        {"name": "since", "in": "query", "schema": {"type": "string"}}
                    ],
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Page"}
                                }
                            },
                        }
                    },
                }
            },
            "/api/objects/{type_slug}/bulk-delete": {
                "post": {
                    "tags": ["objects"],
                    "x-sp-scope": ["objects:write"],
                    "x-sp-admin": "token",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Hidden"}
                            }
                        }
                    },
                }
            },
            "/api/health": {"get": {"tags": ["system"], "security": []}},
        },
        "components": {
            "schemas": {
                "Page": {
                    "properties": {
                        "rows": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/Row"},
                        }
                    },
                    "required": ["rows"],
                },
                "Row": {"properties": {"key": {"type": "string", "description": "식별자"}}},
                "Hidden": {"properties": {"ids": {"type": "array"}}},
            }
        },
    }


def test_연산마다_누가_부를_수_있는지_말하고_바깥_주소가_없다() -> None:
    page = api_reference.render(_spec(), title="시험 API", version="0.4.118")
    assert "토큰 범위 <code>read</code> 또는 <code>core:read</code>" in page
    assert "토큰이면 시스템 관리자만" in page and "<b>로그인 없이</b>" in page
    assert "판 0.4.118 · 연산 3개" in page
    assert not re.findall(r'(?:src|href)="https?:', page)
    # 설명은 글자로 — 명세에 든 태그가 문서에서 돌지 않는다.
    assert "<script>alert(1)" not in page and "&lt;script&gt;alert(1)" in page
    assert "<li>첫째 <code>since</code></li>" in page
    # 같은 명세면 같은 글자다(시각을 싣지 않는다).
    assert page == api_reference.render(_spec(), title="시험 API", version="0.4.118")


def test_추린_문서는_그_연산이_닿는_모양만_싣는다() -> None:
    page = api_reference.render(
        _spec(), title="코어", keep=lambda path: path.startswith("/api/core")
    )
    assert "/api/core/{type_slug}" in page and "bulk-delete" not in page
    # 응답의 모양과 그 모양이 가리키는 모양까지 — 닿지 않는 모양(Hidden)은 빠진다.
    assert 'id="schema-Page"' in page and 'id="schema-Row"' in page
    assert 'id="schema-Hidden"' not in page
    assert '<a href="#schema-Row">Row</a>' in page


def test_저장소의_명세로_번들의_문서를_만든다(tmp_path: Path) -> None:
    """번들 빌더가 부르는 스크립트 — 앱 없이, 커밋된 `openapi.json` 에서."""
    spec = json.loads((BACKEND / "openapi.json").read_text(encoding="utf-8"))
    count = sum(len(ops) for ops in spec["paths"].values())
    loaded = importlib.util.spec_from_file_location(
        "api_reference_script", BACKEND / "scripts" / "api_reference.py"
    )
    assert loaded is not None and loaded.loader is not None
    script = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(script)
    out = tmp_path / "API-문서.html"
    assert script.main(["--out", str(out), "--version", "v0.4.118"]) == 0
    page = out.read_text(encoding="utf-8")
    assert f"판 v0.4.118 · 연산 {count}개" in page
    assert page.count("class=op ") == count
    assert "토큰 범위 <code>objects:write</code>" in page
