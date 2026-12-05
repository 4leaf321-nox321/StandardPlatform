"""개발 기동(`run.py`)이 띄우는 MCP 자식 — **이 설치의 이름으로 나선다.**

`.env` 는 앱의 설정이 읽을 뿐 환경에 올리지 않는다. 자식에게 이름을 따로 안 주면 `.env` 에
`APP_SLUG=paperdatahub` 를 적은 두 번째 인스턴스의 개발 MCP 도 `standardplatform` 으로 나서,
한 PC 의 Claude 에 같은 이름의 서버 둘이 붙는다(2026-12-05 점검).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

import run
from app.config import get_settings


def _started(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    """`_start_mcp` 를 돌리되 프로세스는 안 띄우고 넘긴 환경만 받는다."""
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "venv" / "bin" / "python").write_text("")
    (tmp_path / "server.py").write_text("")
    monkeypatch.setattr(run, "MCP_DIR", tmp_path)
    monkeypatch.setattr(run, "_answering", lambda _host, _port: False)
    seen: dict[str, Any] = {}

    def fake_popen(args: list[str], **kwargs: Any) -> Any:
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    assert run._start_mcp(8091, 8092) is not None
    return dict(seen["env"])


def test_개발_MCP_는_env_파일의_이름으로_나선다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "app_slug", "paperdatahub")
    monkeypatch.setattr(settings, "app_name", "논문 허브")
    monkeypatch.delenv("APP_SLUG", raising=False)
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.delenv("MCP_DEV", raising=False)

    env = _started(monkeypatch, tmp_path)
    assert env["APP_SLUG"] == "paperdatahub"
    assert env["APP_NAME"] == "논문 허브"
    assert env["PLATFORM_API_BASE"] == "http://127.0.0.1:8091"
    assert env["MCP_PORT"] == "8092"


def test_환경에_이미_적은_이름은_그대로_둔다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(get_settings(), "app_slug", "paperdatahub")
    monkeypatch.setenv("APP_SLUG", "handpicked")
    monkeypatch.delenv("MCP_DEV", raising=False)

    assert _started(monkeypatch, tmp_path)["APP_SLUG"] == "handpicked"
