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
#: 행 · 쪽 · 슬라이드 번호의 상한 — 그보다 크면 번호로 읽지 않는다(화면이 정확히 못 그린다).
NUMBER_MAX = 10**15
_SHA = re.compile(r"^[0-9a-f]{64}$")
#: 글자 칸에서 없애는 **제어 문자**(NUL 포함) — 공백 문자(줄바꿈 · 탭)는 먼저 공백 하나로
#: 모은다. NUL 은 PostgreSQL 이 JSONB 에 못 담아(22P05) 그 근거를 실은 감사 기록이 통째로
#: 거절됐다.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _number(value: Any) -> int | None:
    """행 · 쪽 · 슬라이드 번호 — 0 이상의 정수. 못 읽으면 None(그 칸을 버린다)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        # 글자 칸과 같이 다듬은 뒤에 읽는다(`_text`) — 같은 글이 칸에 따라 달리 읽히지 않게.
        text = _text(value)
        # `isdigit()` 가 아니라 `isdecimal()` — 「①」 · 「²」 도 `isdigit()` 는 참이라
        # `int()` 가 ValueError 를 냈고, 묶음 처리의 오류 잡기 밖이라 근거 칸 하나로 수천 줄
        # 묶음 전체가 줄도 안 가리키고 실패했다(2026-12-19 점검). `isdecimal()` 은 `int()` 가
        # 읽는 숫자뿐이다(전각 숫자도). 그래도 4,300자리를 넘으면 `int()` 가 거절한다.
        if not text.isdecimal():
            return None
        try:
            value = int(text)
        except ValueError:
            return None
    if isinstance(value, int):
        return value if 0 <= value <= NUMBER_MAX else None
    return None


def _text(value: Any, limit: int | None = None) -> str:
    """글자 칸 하나 — 공백은 하나로 모으고 제어 문자는 없앤 뒤 자른다(NUL 은 옮겨 붙인 글에
    섞여 온다 — UTF-16 을 잘못 읽은 「점\\x00검\\x00표」 처럼, 지우면 원래 글이다)."""
    text = " ".join(_CONTROL.sub("", " ".join(str(value).split())).split())
    return text if limit is None else text[:limit]


def clean(raw: Any) -> dict[str, Any] | None:
    """근거 하나 — 아는 칸만, 잘라서. 남는 것이 없으면 None."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key, limit in TEXT_LIMITS.items():
        value = raw.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = _text(value, limit)
            if text:
                out[key] = text
    for key in ("row", "slide"):
        number = _number(raw.get(key))
        if number is not None:
            out[key] = number
    page = raw.get("page")
    page_number = _number(page)
    if page_number is not None:
        out["page"] = page_number
    elif isinstance(page, str):
        notation = _text(page, 20)  # 「iv」 · 「3-2」 · 「①」 같은 쪽 표기
        if notation:
            out["page"] = notation
    rows = raw.get("rows")
    if isinstance(rows, list):
        numbers = [one for one in (_number(item) for item in rows) if one is not None]
        if numbers:
            out["rows"] = numbers[:ROWS_MAX]
            # 보낸 쪽이 앞만 잘라 보내며 적은 전부의 수(정제 키트의 표 변환 — 선 하나가
            # 수백 행에서 모인다)도 지킨다. 안 지키면 이력이 「3, 5, 7 외 17행」 처럼 덜 센다.
            total = max(len(numbers), _number(raw.get("rows_total")) or 0)
            if total > len(out["rows"]):
                out["rows_total"] = total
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
