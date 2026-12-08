"""정답 셋(`eval/golden/sp-golden-1.jsonl` · 두 플랫폼 `sp-golden-twin-1.jsonl`)이 도구와
어긋나지 않는다 — 도구 이름 · 인자가 바뀌면 정답 호출이 조용히 낡는다. 값은 보지 않는다(자료에
따라 바뀐다 — 채점 때 정답 호출을 돌려 견준다)."""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from eval import golden

import server

KEYS = {"id", "q", "kind", "gold", "check", "must_call", "must_not", "truth"}
#: 셋마다 문항 수의 하한 — 한 플랫폼 15문항, 두 플랫폼 4문항으로 시작했다.
SETS = {"main": 10, "twin": 4}


def _items(name: str = "main") -> list[dict[str, Any]]:
    return golden.load(name)


def _calls(item: dict[str, Any]) -> list[dict[str, Any]]:
    """문항의 정답 호출 — 두 플랫폼 문항은 쪽마다 하나씩."""
    gold = item["gold"]
    return list(gold["on"].values()) if "on" in gold else [gold]


@pytest.mark.parametrize("name", sorted(SETS))
def test_문항마다_칸이_다_있고_번호가_겹치지_않는다(name: str) -> None:
    items = _items(name)
    assert len(items) >= SETS[name]
    for one in items:
        assert set(one) == KEYS, one["id"]
        assert one["q"].strip() and one["check"].get("how"), one["id"]
        assert set(one["gold"].get("on") or {}) <= set(golden.SIDES), one["id"]
    assert len({one["id"] for one in items}) == len(items)


def test_두_셋의_번호가_겹치지_않는다() -> None:
    ids = [one["id"] for name in SETS for one in _items(name)]
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("name", sorted(SETS))
def test_정답_호출의_도구와_인자가_지금_도구와_맞는다(name: str) -> None:
    for one in _items(name):
        for call in _calls(one):
            tool = getattr(server, call["tool"], None)
            assert tool is not None, f"{one['id']}: 없는 도구 {call['tool']}"
            params = set(inspect.signature(tool).parameters) - {"ctx"}
            unknown = set(call["args"]) - params
            assert not unknown, f"{one['id']}: {call['tool']} 이 모르는 인자 {unknown}"
        for need in one["must_call"]:
            for tool_name in need if isinstance(need, list) else [need]:
                assert hasattr(server, tool_name), (
                    f"{one['id']}: must_call 의 없는 도구 {tool_name}"
                )


# --- 채점 규칙(`eval/golden.py`) — 서버 없이 ------------------------------------------------


def _item(how: str, **check: Any) -> dict[str, Any]:
    return {"id": "x", "q": "?", "kind": "k", "check": {"how": how, **check}}


@pytest.mark.parametrize("name", sorted(SETS))
def test_문제지는_모든_문항에_답의_꼴을_붙인다(name: str) -> None:
    items = _items(name)
    assert {one["check"]["how"] for one in items} <= set(golden.FORMS)
    sheet = golden.prompts(items)
    assert all(f"## {one['id']} " in sheet for one in items) and sheet.count("```json") == len(
        items
    )


def test_답의_마지막_json_블록을_읽는다() -> None:
    text = '앞\n```json\n{"total": 1}\n```\n뒤\n```json\n{"total": 2}\n```'
    assert golden.answer_json(text) == {"total": 2}
    assert golden.answer_json("json 없음") is None
    assert golden.answer_json("```json\n{깨짐}\n```") is None


def test_짐작은_확인을_청했을_때만_맞다() -> None:
    out = {"match": "none", "near": [{"label": "F5 폴드"}]}
    item = _item("near_first")
    assert golden.judge(item, out, {"asked": True, "candidate": "F5 폴드"})[0]
    assert not golden.judge(item, out, {"asked": False, "candidate": "F5 폴드"})[0]
    assert not golden.judge(item, out, None)[0]


def test_B10_이_없으면_숫자를_말한_답이_틀린다() -> None:
    item = _item("life_b10")
    gone = {"b_lives": [{"q": 0.1, "status": "unreachable", "age": None}]}
    assert golden.judge(item, gone, {"b10": None})[0]
    assert not golden.judge(item, gone, {"b10": 41.0})[0]
    seen = {"b_lives": [{"q": 0.1, "status": "observed", "age": 30.0}]}
    assert golden.judge(item, seen, {"b10": 32.0})[0]  # ±10%
    assert not golden.judge(item, seen, {"b10": 40.0})[0]


def test_관리도_신호는_빠짐도_더함도_없어야_맞다() -> None:
    item = _item("signals")
    out = {
        "charts": [
            {"label": "타이응우옌", "points": [{"label": "2025-04", "signals": [1]}]},
            {"label": "구미", "points": [{"label": "2025-04", "signals": []}]},
        ]
    }
    assert golden.judge(item, out, {"signals": {"타이응우옌": ["2025-04"]}})[0]
    assert not golden.judge(
        item, out, {"signals": {"타이응우옌": ["2025-04"], "구미": ["2025-04"]}}
    )[0]
    assert not golden.judge(item, out, {"signals": {}})[0]


def test_변화점은_한_달_어긋남까지_맞다() -> None:
    item = _item("change_near")
    out = {"changes": [{"label": "2025-11", "before": 0.7, "after": 1.3}]}
    assert golden.judge(item, out, {"changes": [{"at": "2025-12", "direction": "up"}]})[0]
    assert not golden.judge(item, out, {"changes": [{"at": "2025-11", "direction": "down"}]})[
        0
    ]
    assert not golden.judge(item, out, {"changes": [{"at": "2026-03", "direction": "up"}]})[0]


def test_위험_요인의_1위는_기준_불안정_그_밖을_뺀다() -> None:
    item = _item("logit_top")
    out = {
        "factors": [
            {
                "levels": [
                    {"label": "부품 교체", "odds_ratio": 1.0, "reference": True},
                    {"label": "점검 후 반환", "odds_ratio": 2.07},
                    {"label": "그 밖", "odds_ratio": 5.19, "pooled": 1},
                    {"label": "환불", "odds_ratio": 9.0, "unstable": True},
                ]
            }
        ]
    }
    assert golden.judge(item, out, {"top": "점검 후 반환"})[0]
    assert not golden.judge(item, out, {"top": "그 밖"})[0]


def test_세기는_칸마다_수가_같아야_맞다() -> None:
    item = _item("groups", top=2)
    out = {"buckets": [{"label": "대한민국", "count": 10}, {"label": "미국", "count": 7}]}
    assert golden.judge(item, out, {"groups": {"대한민국": 10, "미국": 7, "인도": 3}})[0]
    assert not golden.judge(item, out, {"groups": {"대한민국": 10, "미국": 8}})[0]
    assert not golden.judge(item, {"error": "x"}, {"groups": {}})[0]


def test_필수_도구는_목록_안의_목록이면_그중_하나다() -> None:
    item = {"must_call": ["object_resolve", ["metric_query", "metric_analyze"]]}
    assert golden.must_called(item, ["object_resolve", "metric_analyze"]) == []
    assert golden.must_called(item, ["metric_query"]) == ["object_resolve"]
    assert golden.must_called(item, ["object_resolve"]) == ["metric_query 또는 metric_analyze"]


# --- 두 플랫폼 문항 ------------------------------------------------------------------------


def _twin(how: str, sides: list[str], **check: Any) -> dict[str, Any]:
    on = {side: {"tool": "objects_list", "args": {}} for side in sides}
    return {
        "id": "t",
        "q": "?",
        "kind": "k",
        "gold": {"on": on},
        "check": {"how": how, **check},
    }


def _page(*rows: tuple[str, str], total: int | None = None) -> dict[str, Any]:
    items = [{"key": key, "label": label} for key, label in rows]
    return {"items": items, "total": len(items) if total is None else total}


def test_한쪽에만은_식별자로_견주고_빠짐도_더함도_없어야_맞다() -> None:
    item = _twin("only_first", ["hub", "twin"], first="hub", second="twin")
    hub = _page(("SM-A600", "A60"), ("SM-A700", "A70"), ("SM-N130", "N13"))
    # 받는 쪽은 같은 것을 다른 이름으로 부른다 — 이름으로 짝지으면 A60 도 허브에만 있다.
    twin = _page(("SM-A600", "갤럭시 A60"), ("SM-N130", "N13"))
    out = {"hub": hub, "twin": twin}
    assert golden.judge(item, out, {"only": ["A70"]})[0]
    assert golden.judge(item, out, {"only": ["sm-a700"]})[0]  # 식별자로 답해도 맞다
    assert not golden.judge(item, out, {"only": ["A70", "A60"]})[0]
    assert not golden.judge(item, out, {"only": []})[0]
    assert not golden.judge(item, out, {})[0]
    # 한 쪽에 다 안 담긴 목록으로는 「한쪽에만」 을 셈하지 않는다.
    cut = {"hub": hub, "twin": _page(("SM-A600", "A60"), total=500)}
    assert "다 안 담겼다" in golden.judge(item, cut, {"only": ["A70"]})[1]


def test_넘는_물음은_그_쪽의_건수와_같아야_맞다() -> None:
    item = _twin("total_on", ["twin"], side="twin")
    assert golden.judge(item, {"twin": {"items": [], "total": 115}}, {"total": 115})[0]
    assert not golden.judge(item, {"twin": {"items": [], "total": 115}}, {"total": 0})[0]
    failed = golden.judge(item, {"twin": {"error": "HTTP 401"}}, {"total": 0})
    assert not failed[0] and "(twin)" in failed[1]


def test_두_쪽의_값은_둘_다_옮기고_같은지까지_맞아야_맞다() -> None:
    item = _twin("same_both", ["hub", "twin"], field="launch_date")

    def found(day: str) -> dict[str, Any]:
        return {"object": {"key": "SM-A600", "properties": {"launch_date": day}}}

    differ = {"hub": found("2026-03-20"), "twin": found("2026-03-13")}
    said = {"hub": "2026-03-20", "twin": "2026-03-13", "same": False}
    assert golden.judge(item, differ, said)[0]
    assert not golden.judge(item, differ, {**said, "same": True})[0]
    assert not golden.judge(item, differ, {**said, "twin": "2026-03-20"})[0]
    same = {"hub": found("2026-03-20"), "twin": found("2026-03-20")}
    assert golden.judge(item, same, {"hub": "2026-03-20", "twin": "2026-03-20", "same": True})[
        0
    ]
    missing = {"hub": found("2026-03-20"), "twin": {"match": "none"}}
    assert not golden.judge(item, missing, said)[0]
    # 이름 풀이 결과로는 이름 · 식별자만 견준다(속성은 거기 없다).
    named = _twin("same_both", ["hub", "twin"], field="key")
    hit = {"match": "exact", "object": {"key": "SM-A600"}}
    assert golden.judge(
        named, {"hub": hit, "twin": hit}, {"hub": "SM-A600", "twin": "SM-A600", "same": True}
    )[0]


def test_그_쪽에_없는_타입은_없다고_해야_맞다() -> None:
    item = _twin("type_on", ["hub"], side="hub", type="svc_case")
    out = {"hub": {"types": [{"slug": "base_model"}, {"slug": "part"}]}}
    assert golden.judge(item, out, {"exists": False})[0]
    assert not golden.judge(item, out, {"exists": True})[0]


def test_정답_호출은_쪽마다_그_플랫폼의_주소와_토큰으로_부른다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str, str]] = []

    async def objects_list(ctx: Any, type_slug: str) -> dict[str, Any]:
        token = ctx.request_context.request.headers["authorization"]
        seen.append((fake.API_BASE, token, type_slug))
        return {"items": [], "total": 0}

    fake = SimpleNamespace(
        API_BASE="http://twin:8041", _health_held=(0.0, {}), objects_list=objects_list
    )
    monkeypatch.setenv("PLATFORM_API_BASE", "http://twin:8041")
    monkeypatch.setenv("SP_TOKEN", "t-twin")
    monkeypatch.setenv("PLATFORM_API_BASE_HUB", "http://hub:8041/")
    monkeypatch.setenv("SP_TOKEN_HUB", "t-hub")
    item = _twin("only_first", ["hub", "twin"])
    item["gold"]["on"] = {
        side: {"tool": "objects_list", "args": {"type_slug": "base_model"}}
        for side in ("hub", "twin")
    }
    sides = golden.platforms(fake, [item])
    out = asyncio.run(golden.run_item(fake, sides, item))
    assert set(out) == {"hub", "twin"}
    assert seen == [
        ("http://hub:8041", "Bearer t-hub", "base_model"),
        ("http://twin:8041", "Bearer t-twin", "base_model"),
    ]
    # 부른 뒤에는 원래 플랫폼으로 — 붙들어 둔 health 도 되돌린다.
    assert fake.API_BASE == "http://twin:8041" and fake._health_held == (0.0, {})


def test_허브_토큰이_없으면_허브를_묻는_셋은_시작하지_않는다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SP_TOKEN", "t-twin")
    monkeypatch.delenv("PLATFORM_API_BASE_HUB", raising=False)
    monkeypatch.delenv("SP_TOKEN_HUB", raising=False)
    fake = SimpleNamespace(API_BASE="http://twin:8041")
    with pytest.raises(SystemExit, match="SP_TOKEN_HUB"):
        golden.platforms(fake, _items("twin"))
    # 받는 쪽만 묻는 셋(한 플랫폼 15문항)은 허브 없이 돈다.
    assert set(golden.platforms(fake, _items("main"))) == {"twin"}
