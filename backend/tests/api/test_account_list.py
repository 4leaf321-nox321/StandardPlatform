"""계정 목록은 **전체 수와 함께** 나온다 — 그래야 화면이 쪽을 넘긴다.

맨 리스트로 주던 때는 계정 화면이 처음 50명만 그리고 끝이었다(2026-10-08). 서버는
상한을 강제하는데 전체 수가 없으니 화면은 다음 쪽이 있는지 알 길이 없었고, 목록은
잘렸다는 말을 안 하므로 관리자는 그것이 전부라고 읽었다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from app.modules.workspaces.models import Workspace
from tests.api.conftest import Signed


def _signup(client: TestClient, workspace: Workspace) -> str:
    email = f"pending-{uuid.uuid4().hex[:8]}@example.local"
    made = client.post(
        "/api/accounts/signup",
        json={
            "email": email,
            "password": "pending-password",
            "display_name": "대기",
            "workspace_slug": workspace.slug,
        },
    )
    assert made.status_code == 202, made.text
    return email


def _page(client: TestClient, admin: Signed, query: str) -> dict[str, Any]:
    response = client.get(f"/api/accounts?{query}", headers=admin.headers)
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_계정_목록은_전체_수와_쪽_위치를_준다(
    client: TestClient, admin: Signed, workspace: Workspace
) -> None:
    """**쪽마다 받은 줄을 다 모으면 total 과 같다.** 세는 거르기와 읽는 거르기가 갈리면
    마지막 쪽이 비거나 잘린다 — 시험 DB 는 함께 쓰므로 수를 못 박지 않고 둘을 맞춰 본다."""
    for _ in range(3):
        _signup(client, workspace)

    first = _page(client, admin, "limit=2&offset=0")
    assert set(first) == {"items", "total", "limit", "offset"}
    assert first["limit"] == 2 and first["offset"] == 0
    assert len(first["items"]) == 2
    assert first["total"] >= 4  # 관리자 하나 + 방금 신청한 셋

    seen: list[str] = []
    offset = 0
    while offset < first["total"]:
        page = _page(client, admin, f"limit=100&offset={offset}")
        assert page["total"] == first["total"]
        seen.extend(one["id"] for one in page["items"])
        offset += 100
    assert len(seen) == first["total"]
    assert len(set(seen)) == len(seen)


def test_상태로_거르면_전체_수도_그_상태만_센다(
    client: TestClient, admin: Signed, workspace: Workspace
) -> None:
    """알림의 링크(`/admin/accounts?status=pending`)가 여는 목록 — 수가 거르기 전 것이면
    「대기 120건 중 1-50」 처럼 보이고 다음 쪽이 비어 나온다."""
    mine = {_signup(client, workspace) for _ in range(2)}

    pending = _page(client, admin, "status=pending&limit=100")
    everyone = _page(client, admin, "limit=1")
    assert all(one["status"] == "pending" for one in pending["items"])
    assert mine <= {one["email"] for one in pending["items"]}
    assert 2 <= pending["total"] < everyone["total"]


def test_이름과_아이디로_찾고_전체_수도_찾은_것만_센다(
    client: TestClient, admin: Signed, workspace: Workspace
) -> None:
    """계정이 몇백이면 「홍길동의 비밀번호를 초기화해 달라」 는 말에 쪽을 넘겨 찾아야 했다
    (ADR 0125)."""
    first, second = _signup(client, workspace), _signup(client, workspace)

    def found(q: str, **params: str) -> dict[str, Any]:
        got = client.get(
            "/api/accounts", params={"q": q, "limit": 100, **params}, headers=admin.headers
        )
        assert got.status_code == 200, got.text
        return dict(got.json())

    by_email = found(first)
    assert [one["email"] for one in by_email["items"]] == [first]
    assert by_email["total"] == 1
    # 일부만 · 대문자로 · 앞뒤 빈칸이 있어도.
    assert found(f"  {first.split('@')[0].upper()} ")["total"] == 1
    # 이름으로도 — 신청한 둘은 이름이 「대기」 다.
    by_name = found("대기")
    assert {first, second} <= {one["email"] for one in by_name["items"]}
    assert all(
        "대기" in one["display_name"] or "대기" in one["email"] for one in by_name["items"]
    )
    # 상태와 함께 주면 둘 다 맞는 것만.
    assert found(first, status="active")["total"] == 0
    assert found("없는-사람-이름")["items"] == []


def test_찾는_말의_기호는_글자_그대로다(
    client: TestClient, admin: Signed, workspace: Workspace
) -> None:
    """아이디에는 `_` 가 흔하다 — 「아무 글자」 로 읽히면 엉뚱한 사람이 섞이고, 그 줄에서
    「비밀번호 초기화」 를 누르게 된다."""
    _signup(client, workspace)
    for symbol in ("%", "_"):
        got = client.get(
            "/api/accounts", params={"q": symbol, "limit": 100}, headers=admin.headers
        )
        assert got.status_code == 200, got.text
        assert all(
            symbol in one["email"] or symbol in one["display_name"]
            for one in got.json()["items"]
        )
    # 빈칸만 친 것은 안 친 것과 같다.
    assert (
        _page(client, admin, "q=%20%20&limit=1")["total"]
        == (_page(client, admin, "limit=1")["total"])
    )
