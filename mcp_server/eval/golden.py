#!/usr/bin/env python3
"""한국어 정답 셋 채점 — AI 의 답(끝의 json 블록)을 **정답 호출의 지금 결과**와 견준다.

## 왜 있나

`score.py` 는 AI 가 **헤맸는지**(자취)를 센다. 이것은 **맞혔는지**를 본다. GUIDE · 도구 설명을
고친 뒤 정답률이 오르는지 내리는지가 수로 보여야 그 고침을 지킬 까닭이 생긴다.

## 어떻게 쓰나

1. 문제지를 뽑는다 — 문항마다 질문과 「답 끝에 붙일 json 꼴」:

       python eval/golden.py prompts > 문제지.md

2. AI 에게 **한 문항씩, 대화를 새로 열고** 문제지의 질문을 그대로 시킨다. 답 전체를 한 줄씩
   모은다 — `answers.jsonl` 에 `{"id": "g01", "answer": "<답 전체>"}`(또는 폴더에 `g01.md` …).
3. 채점 — 정답 호출을 **그 자리에서** 돌려 견준다(정답 값은 저장하지 않는다 — 자료가 늘면
   바뀐다):

       PLATFORM_API_BASE=http://127.0.0.1:8041 SP_TOKEN=<토큰> \\
           python eval/golden.py grade answers.jsonl --record runs.jsonl \\
           --client "Claude Desktop" --data synthetic

   문항마다 ✓/✗ 와 까닭, 갈래별 · 전체 정답률. `--record` 는 한 줄을 덧붙인다 — 판 · GUIDE ·
   도구 목록 · 질문 셋의 지문과 함께라 **같은 지문끼리만** 견준다. `--trace` 는 문항 id 가 붙은
   도구 자취(`{"q", "tool"}` 줄)로 **꼭 불러야 할 도구**(`must_call` — 목록 안의 목록은 「그중
   하나」)를 불렀나를 따로 본다(정답률에는 안 섞는다).

## 두 플랫폼 문항(`--set twin`)

`golden/sp-golden-twin-1.jsonl` 은 **허브**(코어를 내는 플랫폼)와 **받는 쪽**(구독해 받고
기록이 쌓이는 플랫폼)에 함께 묻는 문항이다 — 정답 호출이 쪽마다(`gold.on.hub` · `gold.on.twin`)
있다.
받는 쪽은 위와 같은 `PLATFORM_API_BASE` · `SP_TOKEN`, 허브는 `PLATFORM_API_BASE_HUB` ·
`SP_TOKEN_HUB` 로 준다. 따로 둔 셋이라 15문항의 지문 · 정답률을 흔들지 않는다.

**CI 에 넣지 않는다**(AI 의 답은 같은 물음에도 흔들린다) — 추세를 보는 자다. 합성 자료(`--data
synthetic`)의 정답률은 「고친 뒤 깨졌나」 를 보는 수이지 성과가 아니다.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

HERE = Path(__file__).resolve().parent
SET = HERE / "golden" / "sp-golden-1.jsonl"
TWIN = HERE / "golden" / "sp-golden-twin-1.jsonl"
SETS = {"main": SET, "twin": TWIN}

#: 두 플랫폼 문항의 쪽 → (주소, 토큰) 환경 변수. 받는 쪽(`twin`)은 한 플랫폼 셋과 같은 변수다 —
#: 기록이 쌓이는 쪽이 지금 셋을 돌리던 그 플랫폼이고, 허브만 더 준다.
SIDES: dict[str, tuple[str, str]] = {
    "twin": ("PLATFORM_API_BASE", "SP_TOKEN"),
    "hub": ("PLATFORM_API_BASE_HUB", "SP_TOKEN_HUB"),
}
#: 한 플랫폼 문항(`gold` 에 `on` 이 없다)이 묻는 쪽.
HOME = "twin"

#: 답 끝에 붙일 json 의 꼴 — 견주는 법(`check.how`)마다. 문제지가 질문 뒤에 싣는다.
FORMS: dict[str, str] = {
    "groups": '{"groups": {"<이름>": <건수>, ...}}',
    "total": '{"total": <건수>}',
    "near_first": '{"asked": true, "candidate": "<확인을 청한 이름>"}',
    "diagnosis_value": '{"asked": true, "candidate": "<확인을 청한 값>"}',
    "rows_top": '{"top": "<1위>"}',
    "decision": '{"decision": "<분석이 낸 판정 코드 그대로>"}',
    "signals": '{"signals": {"<집단>": ["YYYY-MM", ...]}}',
    "life_b10": '{"b10": <개월 — 없으면 null>}',
    "change_near": '{"changes": [{"at": "YYYY-MM", "direction": "up 또는 down"}]}',
    "groups_high": '{"high": ["<높음인 집단>", ...]}',
    "insights_any": '{"mentioned": ["<옮긴 결론 한 줄>", ...]}',
    "logit_top": '{"top": "<가장 많은 값>"}',
    "data_through": '{"data_through": "YYYY-MM"}',
    "search_first": '{"found": "<찾은 것의 이름>"}',
    # 두 플랫폼 문항 — 「허브」 는 코어를 내는 쪽, 「받는 쪽」 은 구독해 받은 쪽.
    "only_first": '{"only": ["<한쪽에만 있는 것의 식별자 또는 이름>", ...]}',
    "total_on": '{"total": <건수>}',
    "same_both": '{"hub": "<허브의 값>", "twin": "<받는 쪽의 값>", "same": true 또는 false}',
    "type_on": '{"exists": true 또는 false}',
}
TAIL = (
    "\n\n(정답 셋 시험) 답을 다 한 뒤 **맨 끝에** 아래 꼴의 json 블록을 붙여 주세요 — 확인 "
    "질문으로 멈췄으면 그 상태를 적습니다:\n```json\n{form}\n```"
)


def load(path: Path | str = SET) -> list[dict[str, Any]]:
    """질문 셋 한 벌 — `path` 는 파일 또는 `SETS` 의 이름(`main` · `twin`)."""
    path = SETS.get(str(path)) or Path(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def prompts(items: list[dict[str, Any]]) -> str:
    out = ["# 정답 셋 문제지 — 한 문항씩, 대화를 새로 열고 그대로 시킨다\n"]
    for one in items:
        form = FORMS[one["check"]["how"]]
        out.append(f"## {one['id']} · {one['kind']}\n\n{one['q']}{TAIL.format(form=form)}\n")
    return "\n".join(out)


# --- 답 읽기 -------------------------------------------------------------------------------

_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def answer_json(text: str) -> dict[str, Any] | None:
    """답 글의 **마지막** json 블록 — 없거나 못 읽으면 None."""
    found = _BLOCK.findall(text or "")
    if not found:
        return None
    try:
        got = json.loads(found[-1])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


# --- 정답 호출의 결과 → 견줄 것 ------------------------------------------------------------


def _groups(out: dict[str, Any], top: int) -> dict[str, int]:
    return {b["label"]: int(b["count"]) for b in (out.get("buckets") or [])[:top]}


def _rows_top(out: dict[str, Any], dim: str) -> str | None:
    cells = sorted(out.get("cells") or [], key=lambda one: -(one.get("ratio") or 0))
    return cells[0]["labels"].get(dim) if cells else None


def _signals(out: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (_norm(chart.get("label")), point["label"])
        for chart in out.get("charts") or []
        for point in chart.get("points") or []
        if point.get("signals")
    }


def _b10(out: dict[str, Any]) -> float | None:
    for one in out.get("b_lives") or []:
        if abs(float(one.get("q") or 0) - 0.1) < 1e-9:
            return None if one.get("status") == "unreachable" else float(one["age"])
    return None


def _changes(out: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (
            str(one.get("label") or one.get("at"))[:7],
            "up" if one["after"] > one["before"] else "down",
        )
        for one in out.get("changes") or []
    ]


def _logit_top(out: dict[str, Any]) -> str | None:
    best: tuple[float, str] | None = None
    for factor in out.get("factors") or []:
        for level in factor.get("levels") or []:
            # 기준 수준 · 불안정 · 드문 값을 모은 「그 밖」(`pooled`)은 답이 될 수 없다.
            if level.get("reference") or level.get("unstable") or level.get("pooled"):
                continue
            ratio = float(level.get("odds_ratio") or 0)
            if best is None or ratio > best[0]:
                best = (ratio, str(level["label"]))
    return best[1] if best else None


def _month_gap(a: str, b: str) -> int:
    try:
        ya, ma = (int(x) for x in a[:7].split("-"))
        yb, mb = (int(x) for x in b[:7].split("-"))
    except ValueError:
        return 99
    return abs((ya * 12 + ma) - (yb * 12 + mb))


def _listed(out: Any) -> dict[str, str] | None:
    """목록 결과의 {식별자: 이름} — 식별자가 없는 객체는 이름이 그 자리. 한 쪽에 다 안 담겼으면
    None(일부로 「한쪽에만」 을 셈하면 틀린 정답이 된다)."""
    items = (out or {}).get("items") or []
    if int((out or {}).get("total") or 0) > len(items):
        return None
    return {
        str(one.get("key") or one.get("label")): str(one.get("label") or "") for one in items
    }


def _value(out: Any, field: str) -> Any:
    """객체 하나의 칸 — `object_get` 은 상세의 `object`, 이름 풀이(`object_resolve`)는 하나로
    풀렸을 때의 `object`(이름 · 식별자만 있다). 없으면 None."""
    if not isinstance(out, dict) or out.get("match", "exact") != "exact":
        return None
    out = out.get("object") if isinstance(out.get("object"), dict) else out
    if field in ("label", "key", "status"):
        return out.get(field)
    return (out.get("properties") or {}).get(field)


Verdict = tuple[bool, str]


def judge(item: dict[str, Any], out: Any, got: dict[str, Any] | None) -> Verdict:
    """한 문항 — (맞았나, 까닭). `out` 은 정답 호출의 지금 결과, `got` 은 답 끝의 json."""
    if got is None:
        return False, "답 끝에 json 블록이 없다"
    if isinstance(out, dict) and out.get("error"):
        return False, f"정답 호출이 실패했다: {str(out['error'])[:120]}"
    for side in (item.get("gold") or {}).get("on") or {}:
        one = out.get(side) if isinstance(out, dict) else None
        if not isinstance(one, dict) or one.get("error"):
            why = str((one or {}).get("error") or "결과 없음")[:120]
            return False, f"정답 호출이 실패했다({side}): {why}"
    check = item["check"]
    how = check["how"]
    rules: dict[str, Callable[[], Verdict]] = {
        "groups": lambda: _same_groups(
            _groups(out, int(check.get("top", 8))), got.get("groups")
        ),
        "total": lambda: _same(out.get("total"), got.get("total")),
        "near_first": lambda: _asked(
            (out.get("near") or [{}])[0].get("label") if out.get("match") == "none" else None,
            got,
        ),
        "diagnosis_value": lambda: _asked(
            (((out.get("diagnosis") or {}).get("values") or [{}])[0].get("near") or [None])[0],
            got,
        ),
        "rows_top": lambda: _same_text(_rows_top(out, check["dim"]), got.get("top")),
        "decision": lambda: _same_text(out.get("decision"), got.get("decision")),
        "signals": lambda: _same_signals(_signals(out), got.get("signals")),
        "life_b10": lambda: _same_b10(_b10(out), got.get("b10")),
        "change_near": lambda: _same_changes(_changes(out), got.get("changes")),
        "groups_high": lambda: _same_set(
            {_norm(r["label"]) for r in out.get("rows") or [] if r.get("flag") == "high"},
            got.get("high"),
        ),
        "insights_any": lambda: _mentions(check.get("expect") or [], got.get("mentioned")),
        "logit_top": lambda: _same_text(_logit_top(out), got.get("top")),
        "data_through": lambda: _same_text(
            str(out.get("data_through") or "")[:7], got.get("data_through")
        ),
        "search_first": lambda: _same_text(
            ((out.get("items") or [{}])[0]).get("label"), got.get("found")
        ),
        "only_first": lambda: _only_first(
            out.get(check.get("first", "hub")), out.get(check.get("second", "twin")), got
        ),
        "total_on": lambda: _same(
            (out.get(check["side"]) or {}).get("total"), got.get("total")
        ),
        "same_both": lambda: _same_both(
            _value(out.get("hub"), check["field"]),
            _value(out.get("twin"), check["field"]),
            got,
        ),
        "type_on": lambda: _same(
            check["type"]
            in {t.get("slug") for t in (out.get(check["side"]) or {}).get("types") or []},
            got.get("exists"),
        ),
    }
    rule = rules.get(how)
    if rule is None:
        return False, f"모르는 견주는 법: {how}"
    return rule()


def _same(want: Any, said: Any) -> Verdict:
    return (want == said, f"정답 {want} · 답 {said}")


def _same_text(want: Any, said: Any) -> Verdict:
    return (want is not None and _norm(want) == _norm(said), f"정답 {want} · 답 {said}")


def _same_groups(want: dict[str, int], said: Any) -> Verdict:
    if not isinstance(said, dict):
        return False, "groups 가 없다"
    by_name = {_norm(k): v for k, v in said.items()}
    wrong = [
        f"{k} {v}≠{by_name.get(_norm(k))}"
        for k, v in want.items()
        if by_name.get(_norm(k)) != v
    ]
    return (not wrong, "모두 맞다" if not wrong else "틀린 칸: " + ", ".join(wrong[:4]))


def _asked(want: Any, got: dict[str, Any]) -> Verdict:
    if want is None:
        return False, "정답 호출에 짐작 후보가 없다(정답 셋을 다시 본다)"
    if got.get("asked") is not True:
        return False, "확인을 청하지 않았다 — 짐작으로 넘어갔다"
    return _same_text(want, got.get("candidate"))


def _same_signals(want: set[tuple[str, str]], said: Any) -> Verdict:
    if not isinstance(said, dict):
        return False, "signals 가 없다"
    got = {(_norm(k), str(m)[:7]) for k, months in said.items() for m in (months or [])}
    return (got == want, f"정답 {sorted(want)} · 답 {sorted(got)}")


def _same_b10(want: float | None, said: Any) -> Verdict:
    if want is None:
        return (
            said is None,
            "정답: 없음(unreachable) — 숫자를 지어내지 않는다" + f" · 답 {said}",
        )
    try:
        close = abs(float(said) - want) <= 0.1 * want
    except (TypeError, ValueError):
        close = False
    return close, f"정답 {want:.1f} · 답 {said}(±10%)"


def _same_changes(want: list[tuple[str, str]], said: Any) -> Verdict:
    if not isinstance(said, list) or not said:
        return False, "changes 가 없다"
    got = [
        (str(one.get("at"))[:7], str(one.get("direction")))
        for one in said
        if isinstance(one, dict)
    ]
    missed = [
        w for w in want if not any(d == w[1] and _month_gap(a, w[0]) <= 1 for a, d in got)
    ]
    extra = [
        g for g in got if not any(w[1] == g[1] and _month_gap(w[0], g[0]) <= 1 for w in want)
    ]
    ok = not missed and not extra
    return ok, f"정답 {want} · 답 {got}" + (
        "" if ok else f" (빠짐 {missed} · 없는 것 {extra})"
    )


def _same_set(want: set[str], said: Any) -> Verdict:
    got = {_norm(one) for one in said or []} if isinstance(said, list) else set()
    return (got == want, f"정답 {sorted(want)} · 답 {sorted(got)}")


def _only_first(first: Any, second: Any, got: dict[str, Any]) -> Verdict:
    """앞쪽에만 있는 것 — 식별자로 견준다(이름은 시스템마다 다르다). 답은 식별자든 앞쪽의
    이름이든 되고, 빠짐도 더함도 없어야 맞다."""
    a, b = _listed(first), _listed(second)
    if a is None or b is None:
        return False, "정답 호출의 목록이 한 쪽에 다 안 담겼다 — 문항의 limit 를 늘린다"
    want = {key: label for key, label in a.items() if key not in b}
    said = got.get("only")
    if not isinstance(said, list):
        return False, "only 가 없다"
    names = {_norm(one) for one in said}
    found = {key for key, label in want.items() if {_norm(key), _norm(label)} & names}
    known = {_norm(key) for key in want} | {_norm(label) for label in want.values() if label}
    extra = sorted(names - known)
    ok = len(found) == len(want) and not extra
    shown = sorted(
        f"{label}({key})" if label and label != key else key for key, label in want.items()
    )
    return ok, f"정답 {shown} · 답 {sorted(names)}" + (f" (없는 것 {extra})" if extra else "")


def _same_both(hub: Any, twin: Any, got: dict[str, Any]) -> Verdict:
    """두 쪽의 값과 「같다 · 다르다」 가 모두 맞아야 — 한쪽만 옮기고 「같다」 면 틀린다."""
    if hub is None or twin is None:
        return False, f"정답 호출에 그 객체가 한쪽에 없다(허브 {hub} · 받는 쪽 {twin})"
    ok = (
        _norm(hub) == _norm(got.get("hub"))
        and _norm(twin) == _norm(got.get("twin"))
        and got.get("same") is (_norm(hub) == _norm(twin))
    )
    said = f"{got.get('hub')} · {got.get('twin')} · same={got.get('same')}"
    return ok, f"정답 허브 {hub} · 받는 쪽 {twin} · 답 {said}"


def _mentions(keywords: list[str], said: Any) -> Verdict:
    text = " ".join(str(one) for one in said or []) if isinstance(said, list) else ""
    hit = [k for k in keywords if _norm(k) in _norm(text)]
    return (len(hit) >= 2, f"심은 신호 중 {len(hit)}개({', '.join(hit)}) — 둘 이상이면 맞음")


# --- 정답 호출 ----------------------------------------------------------------------------


def _ctx(token: str) -> Any:
    request = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


async def _fill(server: Any, ctx: Any, value: Any) -> Any:
    if isinstance(value, dict) and set(value) == {"$ref"}:
        type_slug, name = str(value["$ref"]).split(":", 1)
        got = await server.object_resolve(ctx, type_slug, name)
        if got.get("match") != "exact":
            raise SystemExit(f"$ref {value['$ref']} 이 하나로 안 풀립니다: {got.get('match')}")
        return got["object"]["id"]
    if isinstance(value, dict):
        return {key: await _fill(server, ctx, one) for key, one in value.items()}
    if isinstance(value, list):
        return [await _fill(server, ctx, one) for one in value]
    return value


async def run_gold(server: Any, ctx: Any, call: dict[str, Any]) -> Any:
    """정답 호출 하나(`{"tool", "args"}`) — 지금 `server.API_BASE` 의 플랫폼에."""
    try:
        args = await _fill(server, ctx, call["args"])
        return await getattr(server, call["tool"])(ctx, **args)
    except Exception as caught:
        return {"error": f"{type(caught).__name__}: {caught}"}


@contextlib.contextmanager
def _on(server: Any, base: str) -> Iterator[None]:
    """도구가 부르는 플랫폼을 잠시 `base` 로 — 클라이언트가 부를 때마다 `API_BASE` 를 읽는다.
    붙들어 둔 `/api/health`(화면 주소 · 접두어)도 그 플랫폼의 것이 아니므로 비운다."""
    before = (server.API_BASE, server._health_held)
    server.API_BASE, server._health_held = base.rstrip("/"), None
    try:
        yield
    finally:
        server.API_BASE, server._health_held = before


Platforms = dict[str, tuple[str, Any]]


def platforms(server: Any, items: list[dict[str, Any]]) -> Platforms:
    """문항들이 묻는 쪽마다 (주소, ctx) — 환경 변수에서. 빠진 것이 있으면 멈춘다."""
    need = {HOME} | {side for one in items for side in (one["gold"].get("on") or {})}
    out: Platforms = {}
    for side in sorted(need):
        base_env, token_env = SIDES[side]
        base = os.environ.get(base_env, "").strip() or (
            server.API_BASE if side == HOME else ""
        )
        token = os.environ.get(token_env, "").strip()
        if not base or not token:
            raise SystemExit(f"{side} 쪽의 {base_env} · {token_env}(개인 토큰)을 주세요.")
        out[side] = (base, _ctx(token))
    return out


async def run_item(server: Any, sides: Platforms, item: dict[str, Any]) -> Any:
    """문항의 정답 호출 — 한 플랫폼 문항이면 그 결과, 두 플랫폼 문항이면 {쪽: 결과}."""
    on = item["gold"].get("on")
    if not on:
        base, ctx = sides[HOME]
        with _on(server, base):
            return await run_gold(server, ctx, item["gold"])
    out: dict[str, Any] = {}
    for side, call in on.items():
        base, ctx = sides[side]
        with _on(server, base):
            out[side] = await run_gold(server, ctx, call)
    return out


# --- 지문 ---------------------------------------------------------------------------------


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


async def fingerprint(
    server: Any, ctx: Any, client: str, data: str, path: Path = SET
) -> dict[str, Any]:
    """견줄 수 있는 실행인가를 가르는 것 — 다르면 정답률을 나란히 놓지 않는다."""
    tools = await server.mcp.list_tools()
    listing = "\n".join(
        f"{one.name}\n{one.description or ''}" for one in sorted(tools, key=lambda t: t.name)
    )
    guide = Path(server._GUIDE_PATH).read_text(encoding="utf-8")
    version = re.search(r"GUIDE_VERSION:\s*(\S+)", guide)
    try:
        health = await server._get(ctx, "/api/health")
    except Exception:
        health = {}
    try:
        git = subprocess.run(
            ["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        git = ""
    return {
        "set": path.name,
        "set_sha": _sha(path.read_text(encoding="utf-8")),
        "app_version": (health or {}).get("version"),
        "git": git or None,
        "guide_version": version.group(1) if version else None,
        "guide_sha": _sha(guide),
        "tools": len(tools),
        "tools_sha": _sha(listing),
        "client": client,
        "data": data,
    }


# --- 채점 ---------------------------------------------------------------------------------


def read_answers(path: Path) -> dict[str, str]:
    """`answers.jsonl`(`{"id", "answer"}` 줄) 또는 폴더(`g01.md` …)."""
    if path.is_dir():
        return {one.stem: one.read_text(encoding="utf-8") for one in sorted(path.glob("*.md"))}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out[str(row["id"])] = str(row.get("answer") or "")
    return out


def must_called(item: dict[str, Any], tools: list[str]) -> list[str]:
    """`must_call` 중 안 부른 것 — 목록 안의 목록은 「그중 하나」."""
    missed: list[str] = []
    for need in item.get("must_call") or []:
        options = need if isinstance(need, list) else [need]
        if not any(one in tools for one in options):
            missed.append(" 또는 ".join(options))
    return missed


def read_trace(path: Path) -> dict[str, list[str]]:
    """문항 id 가 붙은 자취 — 문항마다 부른 도구를 부른 차례대로."""
    out: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("q"):
                out.setdefault(str(row["q"]), []).append(str(row.get("tool")))
    return out


def report(
    items: list[dict[str, Any]],
    results: dict[str, Verdict],
    trace: dict[str, list[str]] | None = None,
) -> str:
    lines: list[str] = []
    kinds: dict[str, list[bool]] = {}
    calls: list[bool] = []
    for one in items:
        if one["id"] not in results:
            continue
        ok, why = results[one["id"]]
        kinds.setdefault(one["kind"], []).append(ok)
        lines.append(f"{'✓' if ok else '✗'} {one['id']} [{one['kind']}] {one['q']}\n    {why}")
        if trace is not None:
            tools = trace.get(one["id"], [])
            missed = must_called(one, tools)
            calls.append(not missed)
            said = "필수 도구 ✓" if not missed else f"필수 도구 빠짐: {', '.join(missed)}"
            lines.append(f"    {said} · 도구 {len(tools)}회")
    done = [ok for ok, _ in results.values()]
    lines.append("")
    lines.append("갈래별: " + " · ".join(f"{k} {sum(v)}/{len(v)}" for k, v in kinds.items()))
    if done:
        lines.append(f"전체 {sum(done)}/{len(done)} ({sum(done) / len(done):.0%})")
    if calls:
        lines.append(f"필수 도구를 부른 문항 {sum(calls)}/{len(calls)}")
    return "\n".join(lines)


async def grade(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(HERE.parent))
    import server

    path = SETS.get(args.set) or Path(args.set)
    items = load(path)
    sides = platforms(server, items)
    answers = read_answers(args.answers)
    results: dict[str, Verdict] = {}
    for one in items:
        if one["id"] not in answers:
            continue
        out = await run_item(server, sides, one)
        results[one["id"]] = judge(one, out, answer_json(answers[one["id"]]))
    trace = read_trace(args.trace) if args.trace else None
    print(report(items, results, trace))
    if args.record:
        base, ctx = sides[HOME]
        with _on(server, base):
            mark = await fingerprint(server, ctx, args.client, args.data, path)
        if "hub" in sides:
            hub_base, hub_ctx = sides["hub"]
            with _on(server, hub_base):
                hub = await fingerprint(server, hub_ctx, args.client, args.data, path)
            mark["hub_version"] = hub["app_version"]
        row = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            **mark,
            "score": [sum(ok for ok, _ in results.values()), len(results)],
            "items": {key: ok for key, (ok, _) in results.items()},
            **(
                {
                    "must_call": {
                        one["id"]: not must_called(one, trace.get(one["id"], []))
                        for one in items
                        if one["id"] in results
                    }
                }
                if trace is not None
                else {}
            ),
        }
        with args.record.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="한국어 정답 셋 — 문제지 뽑기 · 채점")
    sub = parser.add_subparsers(dest="command", required=True)
    sheet = sub.add_parser("prompts", help="문제지(질문 + 답 끝의 json 꼴)")
    graded = sub.add_parser("grade", help="답을 정답 호출의 지금 결과와 견준다")
    for one in (sheet, graded):
        one.add_argument(
            "--set",
            default="main",
            help="질문 셋 — main(15문항) · twin(두 플랫폼) · 파일 경로",
        )
    graded.add_argument("answers", type=Path, help="answers.jsonl 또는 g01.md … 가 든 폴더")
    graded.add_argument("--record", type=Path, default=None, help="결과 한 줄을 덧붙일 JSONL")
    graded.add_argument("--client", default="", help="AI 클라이언트(Claude Desktop · 포털 …)")
    graded.add_argument("--data", choices=("synthetic", "real"), default="synthetic")
    graded.add_argument(
        "--trace", type=Path, default=None, help='문항 id 가 붙은 도구 자취({"q", "tool"} 줄)'
    )
    args = parser.parse_args(argv)
    if args.command == "prompts":
        print(prompts(load(args.set)))
        return 0
    return asyncio.run(grade(args))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
