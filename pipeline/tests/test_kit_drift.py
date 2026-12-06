"""나눠 준 키트가 서버의 키트와 어긋남을 알리기(ADR 0113).

사람 PC 로 나간 키트는 서버의 판과 견줄 길이 없었다. 판(`VERSION`)은 릴리스마다 오르므로
그것으로 견주면 같은 키트를 두고도 갱신하라고 조른다 — 그래서 **동작을 정하는 파일**의
지문(`KIT_DIGEST`)을 만들 때 찍고, 서버가 알려 주는 지문과 다를 때만 알린다.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
import sp_pipeline as pipeline

KIT = Path(__file__).resolve().parents[1]
SERVER = "http://platform.test"


def _stage(target: Path) -> Path:
    """`deploy/build_pipeline_kit.sh` 가 담는 모양 그대로 — 지문의 범위를 거기와 맞춰 본다."""
    target.mkdir()
    for path in KIT.glob("sp_*.py"):
        shutil.copy2(path, target)
    for name in (
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
        "README.md",
        "requirements.txt",
        "install.cmd",
        "check.cmd",
    ):
        shutil.copy2(KIT / name, target)
    for folder in ("templates", "core"):
        shutil.copytree(
            KIT / folder, target / folder, ignore=shutil.ignore_patterns("__pycache__")
        )
    (target / "guide").mkdir()
    (target / "guide" / "GUIDE.md").write_text("# 가이드\n", encoding="utf-8")
    (target / "VERSION").write_text("v9.9.9\n", encoding="utf-8")
    return target


def test_지문은_담는_모양과_저장소가_같고_안내_판은_안_든다(tmp_path: Path) -> None:
    staged = _stage(tmp_path / "kit")
    first = pipeline.kit_digest(staged)
    # 저장소의 `pipeline/`(시험 · 캐시가 함께 있다)와 같은 지문 — 담는 범위가 한
    # 곳(KIT_FILES)이다.
    assert first == pipeline.kit_digest(KIT)
    assert len(first) == 16

    # 판 · 안내 · 찍은 지문은 지문에 안 든다 — 가이드만 바뀐 판에 키트를 다시 받게 하지 않는다.
    (staged / "VERSION").write_text("v10\n", encoding="utf-8")
    (staged / "README.md").write_text("바뀐 안내\n", encoding="utf-8")
    (staged / "guide" / "GUIDE.md").write_text("# 바뀐 가이드\n", encoding="utf-8")
    (staged / pipeline.KIT_DIGEST).write_text(first, encoding="utf-8")
    assert pipeline.kit_digest(staged) == first

    # 동작을 정하는 파일이 바뀌면 지문이 바뀐다.
    (staged / "sp_work.py").write_text(
        (staged / "sp_work.py").read_text(encoding="utf-8") + "\n# 고침\n", encoding="utf-8"
    )
    assert pipeline.kit_digest(staged) != first


class _Server:
    def __init__(self, answer: Any, status: int = 200) -> None:
        self.answer = answer
        self.status = status
        self.calls: list[str] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, Any]:
        self.calls.append(f"{method} {url}")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.status, self.answer


def test_내용이_다를_때만_알린다(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "own_kit_digest", lambda: "aaaa")
    differs = _Server({"digest": "bbbb", "version": "v0.4.114"})
    monkeypatch.setattr(pipeline, "SEND", differs)
    said = pipeline.kit_drift(SERVER, "spt_test")
    assert said is not None
    assert "v0.4.114" in said and "내 정보" in said and "install.cmd" in said
    assert differs.calls == [f"GET {SERVER}/api/server/pipeline-kit/info"]

    # 판이 달라도 내용이 같으면 조용하다.
    monkeypatch.setattr(pipeline, "SEND", _Server({"digest": "aaaa", "version": "v0.4.200"}))
    assert pipeline.kit_drift(SERVER, "spt_test") is None
    # 지문을 모르는 옛 플랫폼 · 키트가 없는 설치 · 거절 · 못 닿음 — 일을 막지 않고 조용하다.
    for quiet in (
        _Server({"version": "v0.4.112"}),
        _Server({"digest": None, "available": False}),
        _Server({"error": {"code": "X", "message": "no"}}, status=401),
        _Server(OSError("닿지 않음")),
    ):
        monkeypatch.setattr(pipeline, "SEND", quiet)
        assert pipeline.kit_drift(SERVER, "spt_test") is None


def test_개발판은_묻지도_않는다(monkeypatch: pytest.MonkeyPatch) -> None:
    """저장소에서 도는 키트에는 지문이 없다 — 견줄 것이 없으니 플랫폼을 부르지 않는다."""
    assert pipeline.own_kit_digest() == ""
    never = _Server({"digest": "bbbb"})
    monkeypatch.setattr(pipeline, "SEND", never)
    assert pipeline.kit_drift(SERVER, "spt_test") is None
    assert never.calls == []


def test_MCP_는_처음_한_번만_묻고_답마다_싣는다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sp_mcp

    monkeypatch.setenv("SP_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("SP_WORK_ROOT", str(tmp_path / "works"))
    (tmp_path / "works").mkdir()
    pipeline.save_settings({"platforms": {"운영": {"server": SERVER, "token": "spt_test"}}})
    monkeypatch.setattr(pipeline, "own_kit_digest", lambda: "aaaa")
    server = _Server({"digest": "bbbb", "version": "v0.4.114"})
    monkeypatch.setattr(pipeline, "SEND", server)
    monkeypatch.setattr(sp_mcp, "_drift", None)

    guide = sp_mcp.pipeline_guide()
    assert len(guide["kit_notice"]) == 1 and "v0.4.114" in guide["kit_notice"][0]
    listed = sp_mcp.work_list()
    assert listed["kit_notice"] == guide["kit_notice"]
    assert len(server.calls) == 1  # 도구마다 묻지 않는다

    # 같으면 답에 아무것도 안 싣는다.
    monkeypatch.setattr(sp_mcp, "_drift", None)
    monkeypatch.setattr(pipeline, "SEND", _Server({"digest": "aaaa"}))
    assert "kit_notice" not in sp_mcp.pipeline_guide()
