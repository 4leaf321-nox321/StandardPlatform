"""키트 모듈의 꼴 — 린터 · 타입 검사가 못 잡는 것.

`sp_table` 에 시각 규칙 둘이 같은 이름(`_CLOCK`)으로 정해져 뒤의 것이 앞의 것을 덮었다(0.4.124
점검 고침의 검토) — 같은 꼴(re.Pattern)이라 mypy 는 다시 대입한 것을 잡지 않고, ruff 도 맨 위
대입이 겹친 것은 잡지 않는다. 그래서 경과 시간 「101:00:00」 을 시각으로 못 셌다.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]


def _top_names(path: Path) -> dict[str, list[int]]:
    """모듈 맨 위에서 정한 이름(대입 · 함수 · 클래스) → 정한 줄들."""
    found: dict[str, list[int]] = defaultdict(list)
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found[node.name].append(node.lineno)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id].append(node.lineno)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found[node.target.id].append(node.lineno)
    return found


def test_키트_모듈은_맨_위의_이름을_한_번만_정한다() -> None:
    twice = [
        f"{path.name}: {name} ({', '.join(map(str, lines))}행)"
        for path in sorted(KIT.glob("sp_*.py"))
        for name, lines in _top_names(path).items()
        if len(lines) > 1
    ]
    assert twice == [], "같은 이름을 다시 정하면 앞의 것이 사라진다 — " + "; ".join(twice)
