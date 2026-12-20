"""자동 파이프라인 도구(ADR 0124) — 답의 꼴은 포털의 계약이 정한다.

- 성공은 백엔드의 JSON 그대로 — `error` 칸이 없다.
- 실패는 `isError: true` 와 `{"error": <낱말>, "detail": <사람 글>}` 하나. 낱말은 백엔드의
  `details.reason`, 없으면 HTTP 상태. `not_ready` 면 `missing` 도.
- 401 만은 예외 — 게이트웨이가 위임 토큰을 새로 받아 한 번 다시 부르는 신호다.
- 결과 기록 말고는 `readOnlyHint`, 결과 기록은 `destructiveHint: false`.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from mcp.types import CallToolResult

import server

AUTO_TOOLS = (
    "auto_profiles",
    "auto_changes",
    "auto_check",
    "auto_submit",
    "auto_status",
    "auto_result",
)


@pytest.fixture(autouse=True)
def _no_backend() -> Iterator[None]:
    yield
    server._TRANSPORT = None


def _ctx(authorization: str | None = "Bearer service") -> Any:
    headers = {"authorization": authorization} if authorization else {}
    request = SimpleNamespace(headers=headers)
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


def _serve(handler: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    server._TRANSPORT = httpx.MockTransport(respond)
    return seen


def _failure(got: Any) -> dict[str, Any]:
    assert isinstance(got, CallToolResult) and got.isError is True
    assert len(got.content) == 1
    payload = json.loads(got.content[0].text)
    assert isinstance(payload, dict)
    return payload


def _refused(status: int, reason: str | None = None, **details: Any) -> httpx.Response:
    error: dict[str, Any] = {"code": "APP-AUTOPIPE-0003", "message": "설정이 덜 됐습니다"}
    if reason is not None:
        error["details"] = {"reason": reason, **details}
    return httpx.Response(status, json={"error": error})


def test_여섯_도구의_힌트는_계약대로() -> None:
    listed = {one.name: one for one in asyncio.run(server.mcp.list_tools())}
    for name in AUTO_TOOLS:
        hints = listed[name].annotations
        assert hints is not None, name
        if name == "auto_submit":
            assert hints.destructiveHint is False and not hints.readOnlyHint
        else:
            assert hints.readOnlyHint is True, name
        description = listed[name].description or ""
        assert "엔진" in description and "대화에서 부르지 않는다" in description
    # 다른 도구에는 힌트를 달지 않는다(계약 밖).
    assert listed["objects_list"].annotations is None
    assert server.TOOL_WRITES["auto_check"] == "none"
    assert server.TOOL_WRITES["auto_submit"] == "id"
    assert not {"auto_profiles", "auto_changes", "auto_status", "auto_result"} & set(
        server.TOOL_WRITES
    )


def test_성공은_백엔드의_답_그대로_토큰을_건넨다() -> None:
    catalog = {
        "app_version": "v0.4.127",
        "service_identity": True,
        "profiles": [{"id": "record-result"}],
    }
    seen = _serve(lambda _r: httpx.Response(200, json=catalog))
    got = asyncio.run(server.auto_profiles(_ctx()))
    assert got == catalog
    assert seen[0].url.path == "/api/autopipe/catalog"
    assert seen[0].headers["authorization"] == "Bearer service"


def test_변경_목록은_since_를_그대로_넘긴다() -> None:
    page = {"items": [], "next_since": "abc", "complete": True}
    seen = _serve(lambda _r: httpx.Response(200, json=page))
    assert asyncio.run(server.auto_changes(_ctx(), since="xyz", limit=50)) == page
    assert seen[0].url.params["since"] == "xyz" and seen[0].url.params["limit"] == "50"
    asyncio.run(server.auto_changes(_ctx()))
    assert "since" not in seen[1].url.params


def test_확인과_기록은_몸통을_그대로_보낸다() -> None:
    seen = _serve(
        lambda r: httpx.Response(
            200,
            json=(
                {"ready": True, "missing": [], "inputs": []}
                if r.url.path.endswith("/check")
                else {"run_ref": "r1", "state": "done", "created": True}
            ),
        )
    )
    subject = {"project": "BT-2041", "revision": "dv1", "refs": {}}
    asyncio.run(server.auto_check(_ctx(), subject=subject, profile="record-result"))
    asyncio.run(
        server.auto_submit(
            _ctx(),
            subject=subject,
            profile="record-result",
            idem_key="a" * 64,
            upstream={"solve": {"run_ref": "x"}},
        )
    )
    first, second = (json.loads(one.content) for one in seen)
    assert first == {"subject": subject, "profile": "record-result", "upstream": {}}
    assert second["idem_key"] == "a" * 64 and second["upstream"] == {"solve": {"run_ref": "x"}}
    assert [one.method for one in seen] == ["POST", "POST"]
    assert seen[1].url.path == "/api/autopipe/runs"


def test_실패는_isError_와_낱말_하나() -> None:
    missing = [{"kind": "project_key", "name": "BT-9", "why": "없는 과제"}]
    _serve(lambda _r: _refused(409, "not_ready", missing=missing))
    got = _failure(
        asyncio.run(
            server.auto_submit(
                _ctx(), subject={"project": "BT-9"}, profile="record-result", idem_key="b" * 64
            )
        )
    )
    assert got == {
        "error": "not_ready",
        "detail": "[APP-AUTOPIPE-0003] 설정이 덜 됐습니다",
        "missing": missing,
    }

    for status, word in (
        (400, "bad_request"),
        (403, "permission"),
        (404, "not_found"),
        (409, "conflict"),
        (422, "bad_request"),
        (502, "infra"),
    ):
        _serve(lambda _r, status=status: _refused(status))
        assert _failure(asyncio.run(server.auto_status(_ctx(), run_ref="r1")))["error"] == word


def test_401_은_예외로_게이트웨이가_다시_받는다() -> None:
    _serve(lambda _r: httpx.Response(401, json={"error": {"code": "A", "message": "만료"}}))
    with pytest.raises(
        server.BackendUnauthorized, match=r"GET /api/autopipe/catalog → HTTP 401"
    ):
        asyncio.run(server.auto_profiles(_ctx()))


def test_닿지_못하면_infra_경로를_바꾸는_인자는_bad_request() -> None:
    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    _serve(down)
    assert _failure(asyncio.run(server.auto_result(_ctx(), run_ref="r1")))["error"] == "infra"

    seen = _serve(lambda _r: httpx.Response(200, json={}))
    got = _failure(asyncio.run(server.auto_result(_ctx(), run_ref="..")))
    assert got["error"] == "bad_request" and not seen


def test_계약_밖의_답은_infra() -> None:
    _serve(lambda _r: httpx.Response(200, json={"error": "섞인 답"}))
    assert _failure(asyncio.run(server.auto_profiles(_ctx())))["error"] == "infra"
    _serve(lambda _r: httpx.Response(200, text="<html>"))
    assert _failure(asyncio.run(server.auto_profiles(_ctx())))["error"] == "infra"
