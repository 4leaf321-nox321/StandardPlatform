"""접근 로그 — **이벤트 루프 위에서 DB 를 만지지 않는다**(2026-12-19 점검 B4).

요청마다 루프 위에서 세션을 열어 커밋하던 때는, 몰림으로 워커의 DB 연결이 다 나간 순간 쓰기
하나의 접근 로그가 연결을 기다리며(최대 30초) 그 워커의 루프 전체를 세웠다 — 헬스체크 · 다
끝난 응답의 전송까지. 이제 루프는 줄을 맡기기만 하고, 따로 도는 스레드가 몇 초마다 모아 넣는다.

시험은 보통 접근 로그를 그 자리에서 넣는다(`tests/conftest.py`) — 여기서는 그것을 끄고 본다.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.types import Message

from app.database import SessionLocal
from app.modules.audit.models import AccessLog
from app.shared.access_log import writer
from app.shared.request_timing import BatchWriter


def _on_loop() -> bool:
    """지금 이 스레드에서 이벤트 루프가 돌고 있나 — 루프 위에서 DB 를 기다리면 그 워커의 모든
    요청이 선다."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_접근_로그는_루프_위에서_DB_를_안_만지고_모아서_넣는다(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """루프 위에서 세션을 열던 때는 연결 풀이 바닥난 순간 그 대기(최대 30초)가 워커의 모든
    요청을 세웠다. 이제 요청은 줄을 맡기기만 하고, 세션은 루프 밖(따로 도는 스레드)에서
    연다."""
    from app.main import app

    monkeypatch.setattr(writer, "immediate", False)
    opened: list[bool] = []

    def factory() -> Session:
        opened.append(_on_loop())
        return SessionLocal()

    monkeypatch.setattr(app.state, "session_factory", factory)

    got = client.post(
        "/api/auth/login",
        json={"email": f"nobody-{uuid.uuid4().hex[:8]}@example.local", "password": "x"},
    )
    assert got.status_code == 401, got.text
    rid = got.headers["x-request-id"]
    # 요청을 다 처리하고도 세션을 연 적이 없다 — 줄을 맡기기만 했다.
    assert opened == []
    count = select(func.count()).select_from(AccessLog).where(AccessLog.request_id == rid)
    assert db.scalar(count) == 0

    # 따로 도는 스레드가 할 일(여기서는 시험이 부른다) — 루프 밖에서 넣는다.
    assert writer.flush() == 1
    assert opened == [False]
    db.expire_all()
    row = db.scalars(select(AccessLog).where(AccessLog.request_id == rid)).one()
    assert (row.action, row.method, row.path, row.status_code) == (
        "LOGIN",
        "POST",
        "/api/auth/login",
        401,
    )
    assert row.user_id is None
    # 넣은 때가 아니라 요청이 끝난 때다.
    assert abs(datetime.now(UTC) - row.created_at) < timedelta(minutes=1)


def test_접근_로그_한_줄이_나빠도_같은_묶음의_다른_줄은_남는다(db: Session) -> None:
    """모아 넣으면 한 줄의 잘못이 묶음 전체를 버릴 수 있다 — 요청마다 넣던 때는 그 줄만 빠졌다.
    한 문장으로 못 넣으면 한 줄씩 다시 넣어 나쁜 줄만 버린다."""
    path = f"/api/access-probe/{uuid.uuid4().hex[:8]}"
    queue = BatchWriter(AccessLog, name="access-log-probe", label="접근 로그")
    queue.background = False

    def row(request_id: str, user_id: uuid.UUID | None = None) -> dict[str, Any]:
        return {
            "user_id": user_id,
            "action": "API",
            "path": path,
            "method": "POST",
            "status_code": 200,
            "request_id": request_id,
            "client_ip": None,
            "user_agent": None,
            "created_at": datetime.now(UTC),
        }

    queue.add(SessionLocal, row("ok-1"))
    queue.add(SessionLocal, row("x" * 64))  # 요청 ID 칸(40자)에 안 맞는다
    queue.add(SessionLocal, row("ok-2", uuid.uuid4()))  # 없는 계정 — 외래키
    queue.add(SessionLocal, row("ok-3"))
    assert queue.flush() == 2
    got = db.scalars(select(AccessLog.request_id).where(AccessLog.path == path))
    assert sorted(one or "" for one in got) == ["ok-1", "ok-3"]


def _raw_login(headers: list[tuple[bytes, bytes]], remote: tuple[str, int]) -> int:
    """없는 아이디로 로그인 하나를 **ASGI 로 손으로** 보낸다 — 답의 상태 코드.

    시험 클라이언트(httpx)는 머리 값을 글자로 다시 지어 보내 UTF-8 이 아닌 바이트를 못 싣고,
    원격 주소(`scope["client"]`)도 못 바꾼다."""
    from app.main import app

    body = json.dumps(
        {"email": f"nobody-{uuid.uuid4().hex[:8]}@example.local", "password": "x"}
    ).encode()
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/login",
        "raw_path": b"/api/auth/login",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            *headers,
        ],
        "client": remote,
        "server": ("testserver", 80),
        "state": {},
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return int(next(one["status"] for one in sent if one["type"] == "http.response.start"))


def _logged(db: Session, request_id: str) -> list[AccessLog]:
    db.expire_all()
    return list(db.scalars(select(AccessLog).where(AccessLog.request_id == request_id)))


def test_UTF8_이_아닌_User_Agent_를_단_로그인도_접근_로그에_남는다(
    client: TestClient, db: Session
) -> None:
    """`User-Agent` 는 아무나 적는다 — 서버(h11)도 nginx 도 UTF-8 이 아닌 바이트(obs-text)를
    그대로 넘긴다. 엄격하게 풀던 때는 그 머리 하나로 줄이 통째로 빠져, 남의 아이디에 비밀번호를
    대입하는 사람이 제 시도를 접근 로그에서 뺄 수 있었다(2026-12-19 점검 B1 보완)."""
    rid = f"ua-{uuid.uuid4().hex[:8]}"
    status = _raw_login(
        [(b"x-request-id", rid.encode()), (b"user-agent", b"\xff\xfeprobe")],
        ("127.0.0.1", 1234),
    )
    assert status == 401
    [row] = _logged(db, rid)
    assert (row.action, row.status_code) == ("LOGIN", 401)
    # 못 푸는 바이트만 바꿔 읽는다 — 나머지는 그대로 남는다.
    assert row.user_agent == "��probe"


@pytest.mark.parametrize(
    "remote",
    [
        "x" * 60,
        # 주소로는 맞는데 칸보다 길다 — IPv6 의 범위 표시(`%…`)는 길이 제한이 없다.
        "fe80::1%" + "a" * 60,
    ],
)
def test_칸보다_긴_원격_주소를_단_로그인도_접근_로그에_남는다(
    client: TestClient, db: Session, remote: str
) -> None:
    """`TRUST_PROXY` 를 켠 설치는 서버(uvicorn)가 `X-Forwarded-For` 의 맨 앞 값을 검사 없이
    원격 주소로 적는다(`forwarded_allow_ips="*"`). 그대로 넣던 때는 원격 주소 칸(45자)보다 긴
    값 하나로 그 요청의 줄이 빠졌다(2026-12-19 점검 B1 보완)."""
    rid = f"ip-{uuid.uuid4().hex[:8]}"
    assert _raw_login([(b"x-request-id", rid.encode())], (remote, 1234)) == 401
    [row] = _logged(db, rid)
    assert row.action == "LOGIN"
    assert row.client_ip == remote[:45]


def test_보통_원격_주소는_그대로_남는다(client: TestClient, db: Session) -> None:
    rid = f"ip-{uuid.uuid4().hex[:8]}"
    assert _raw_login([(b"x-request-id", rid.encode())], ("10.1.2.3", 1234)) == 401
    [row] = _logged(db, rid)
    assert row.client_ip == "10.1.2.3"
    assert row.user_agent is None
