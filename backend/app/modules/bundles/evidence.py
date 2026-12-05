"""줄마다의 근거(ADR 0110) — 묶음의 `sources` 를 감사 기록에 실을 꼴로 다듬는다.

키트는 행마다 `_source`(파일 · 시트 · 행 · 쪽 · 인용)를 붙이지만 행 안에 두면 플랫폼이 모르는
칸으로 거절한다 — 그래서 행과 같은 차례의 목록으로 따로 보낸다. 여기서는 **아는 칸만 남기고
길이를 자른다**: 근거는 감사 기록(`changes._evidence`)에 남아 지워지지 않으니, 아무 모양이나
받으면 기록이 한없이 커진다.
"""

from __future__ import annotations

import re
from typing import Any

#: 칸마다의 상한 — 인용은 원문 한두 문장이다.
TEXT_LIMITS = {"file": 300, "sheet": 100, "quote": 500}
#: 여러 행을 묶은 줄(`rows`)은 앞의 몇 개만 — 나머지는 수만 센다.
ROWS_MAX = 20
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _number(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def clean(raw: Any) -> dict[str, Any] | None:
    """근거 하나 — 아는 칸만, 잘라서. 남는 것이 없으면 None."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key, limit in TEXT_LIMITS.items():
        value = raw.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = " ".join(str(value).split())
            if text:
                out[key] = text[:limit]
    for key in ("row", "slide"):
        number = _number(raw.get(key))
        if number is not None:
            out[key] = number
    page = raw.get("page")
    if _number(page) is not None:
        out["page"] = _number(page)
    elif isinstance(page, str) and page.strip():
        out["page"] = page.strip()[:20]  # 「iv」 · 「3-2」 같은 쪽 표기
    rows = raw.get("rows")
    if isinstance(rows, list):
        numbers = [one for one in (_number(item) for item in rows) if one is not None]
        if numbers:
            out["rows"] = numbers[:ROWS_MAX]
            if len(numbers) > ROWS_MAX:
                out["rows_total"] = len(numbers)
    confidence = raw.get("confidence")
    if (
        isinstance(confidence, (int, float))
        and not isinstance(confidence, bool)
        and 0 <= confidence <= 1
    ):
        out["confidence"] = round(float(confidence), 3)
    sha = raw.get("sha256")
    if isinstance(sha, str) and _SHA.match(sha.strip().lower()):
        out["sha256"] = sha.strip().lower()
    return out or None


def of_batch(sources: list[Any] | None, rows: int) -> list[dict[str, Any] | None] | str | None:
    """묶음 하나의 근거 목록 — 행 수와 다르면 오류 글(줄이 어긋난 근거는 없느니만 못하다)."""
    if sources is None:
        return None
    if len(sources) != rows:
        return (
            f"근거(sources)가 {len(sources)}개인데 행은 {rows}개입니다 — 행과 같은 차례로 "
            "하나씩(근거 없는 행은 null) 보냅니다."
        )
    cleaned = [clean(one) for one in sources]
    return cleaned if any(cleaned) else None
