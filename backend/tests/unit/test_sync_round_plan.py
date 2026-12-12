"""동기화 차례를 넣은 뒤 찍는 줄 — 코어 구독만 받는 쌍둥이에서 「(없음)」 으로 읽히지 않게."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

BACKEND = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sync_datasources", BACKEND / "scripts" / "sync_datasources.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_차례의_할_일은_구독만이어도_없음으로_읽히지_않는다() -> None:
    plan = _load()._round_plan
    assert plan(["plm", "mes"], 0) == "이 순서로 돕니다: plm → mes"
    assert plan(["plm"], 2) == "코어 구독 2개를 확인한 뒤 이 순서로 돕니다: plm"
    assert plan([], 1) == "코어 구독 1개를 확인합니다(돌릴 데이터 소스 없음)"
