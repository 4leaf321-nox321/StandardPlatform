"""요청 ID · 통로 머리 — **아무나 적는 머리라 모양을 보고 쓴다.**

들어온 `X-Request-ID` 를 검사 없이 쓰던 때, 41자 넘는 머리 하나로 감사 · 접근 로그 · 요청 시간
기록의 요청 ID 칸(40자)에 값이 안 들어갔다 — 로그인 5번째 실패의 감사 저장이 실패하며 실패 횟수
증가까지 롤백되어 늦추기가 영영 시작되지 않았다(2026-12-19 점검 B1). 끝까지 가 보는 시험은
`tests/api/test_auth.py` 에 있다.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from starlette.types import Message, Receive, Scope, Send

from app.shared.request_context import RequestIdMiddleware, get_actor_client, get_request_id

#: 새로 만든 요청 ID 의 모양.
_FRESH = re.compile(r"[0-9a-f]{12}")


def _through(headers: list[tuple[bytes, bytes]]) -> dict[str, Any]:
    """미들웨어를 한 번 지나 — 안쪽이 본 요청 ID · 통로와 응답 머리의 요청 ID.

    시험 클라이언트(httpx)는 머리 값을 글자로 다시 지어 보내 UTF-8 이 아닌 바이트를 못 싣는다 —
    ASGI 를 손으로 부른다."""
    seen: dict[str, Any] = {}

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen["rid"] = get_request_id()
        seen["client"] = get_actor_client()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "method": "GET", "path": "/api/x", "headers": headers}
    asyncio.run(RequestIdMiddleware(inner)(scope, receive, send))
    seen["echoed"] = dict(sent[0]["headers"]).get(b"x-request-id")
    return seen


@pytest.mark.parametrize(
    "incoming",
    [
        "edge-01.req_ABC",
        "a" * 40,
        # 고정값이다 — 실행마다 새로 지으면 병렬(-n) 작업자마다 모은 시험 이름이 달라 xdist 가
        # 시험을 하나도 돌리지 않는다.
        "1b4e28ba-2fa1-11d2-883f-0016d3cca427",  # 36자 — 흔한 프록시의 모양
        "b9e5280df4404409b79aad1a7dadd20e",  # 32자 — nginx 의 $request_id
    ],
)
def test_모양이_맞는_요청_ID_는_이어_쓴다(incoming: str) -> None:
    """역방향 프록시가 붙인 ID 를 이어 써야 프록시 로그와 우리 로그가 같은 끈으로 묶인다."""
    seen = _through([(b"x-request-id", incoming.encode())])
    assert seen["rid"] == incoming
    assert seen["echoed"] == incoming.encode()


@pytest.mark.parametrize(
    "incoming",
    [
        b"a" * 41,
        b"a" * 64,
        b"has space",
        b"a/b",
        b'quote"d',
        "요청".encode(),
        b"\xff\xfe",  # UTF-8 이 아니다 — 풀다가 터지면 요청이 500 이다
        b"-",  # 요청 밖(워커) 기록의 표식 — 통계가 이것으로 작업을 가른다
        b"--.",
    ],
)
def test_길거나_모양이_다른_요청_ID_는_새로_만든다(incoming: bytes) -> None:
    """감사 · 접근 로그 · 요청 시간 기록의 요청 ID 칸은 40자다 — 넘는 값을 그대로 쓰면 그
    요청의 감사 저장이 실패하고(로그인 늦추기가 함께 무너졌다), 접근 로그 줄이 빠지고, 같은
    워커의 요청 시간 기록이 묶음째 버려졌다."""
    seen = _through([(b"x-request-id", incoming)])
    assert _FRESH.fullmatch(seen["rid"]), seen["rid"]
    # 응답 머리 · 오류 본문도 새로 만든 값 — 사용자가 신고할 끈은 로그에 있는 그 값이다.
    assert seen["echoed"] == seen["rid"].encode()


def test_통로_머리가_UTF8_이_아니어도_요청이_선다() -> None:
    """`X-Client` 도 아무나 적는다 — UTF-8 로 못 푸는 바이트 하나로 모든 요청이 500 이 되면 안
    된다. 감사 칸(40자)에 맞게 자르는 것은 그대로다."""
    seen = _through([(b"x-client", b"\xff\xfe" + b"x" * 60)])
    assert isinstance(seen["client"], str)
    assert 0 < len(seen["client"]) <= 40
    assert _FRESH.fullmatch(seen["rid"])
    # 한글 통로 이름은 그대로 읽는다.
    assert _through([(b"x-client", "엑셀 매크로".encode())])["client"] == "엑셀 매크로"
