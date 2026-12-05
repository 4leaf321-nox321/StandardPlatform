"""정제 도구 키트의 토큰 — **만료가 있고, 다시 등록하면 앞의 것을 폐기한다.**

키트의 「이 PC 에 등록 정보 복사」 가 만료 없이(`expires_in_days: null`) 토큰을 냈다 — 다시
등록할 때마다 끝나지 않는 토큰이 하나씩 쌓였고, PC 를 바꾸거나 사람이 떠난 뒤에도 그 토큰이
살았다(2026-12-05 점검). 결정: 키트 토큰은 만료를 비워도 180일, 다시 발급하면 그 사람의 앞선
키트 토큰(같은 이름)을 폐기한다. 다른 토큰의 발급은 그대로다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from app.modules.auth.services import KIT_TOKEN_DAYS
from tests.api.conftest import Signed

KIT = "정제 도구 키트 · 시험"


def _issue(client: TestClient, who: Signed, **body: Any) -> dict[str, Any]:
    made = client.post(
        "/api/auth/tokens",
        json={"scopes": ["read", "objects:write"], **body},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return dict(made.json())


def _days_left(pat: dict[str, Any]) -> float:
    expires = datetime.fromisoformat(pat["expires_at"])
    return (expires - datetime.now(UTC)) / timedelta(days=1)


def _works(client: TestClient, token: str) -> bool:
    got = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    return bool(got.status_code == 200)


def test_키트_토큰은_만료가_있고_다시_발급하면_앞의_것을_폐기한다(
    client: TestClient, manager: Signed, member: Signed
) -> None:
    first = _issue(client, manager, name=KIT, purpose="pipeline_kit")
    assert first["replaced"] == 0
    assert KIT_TOKEN_DAYS == 180
    assert 179.9 < _days_left(first["pat"]) <= 180
    # 같은 이름이어도 키트가 아닌 발급 · 다른 이름 · 다른 사람의 키트는 건드리지 않는다.
    other_name = _issue(client, manager, name="야간 동기화")
    neighbor = _issue(client, member, name=KIT, purpose="pipeline_kit")
    assert _works(client, first["token"])

    second = _issue(client, manager, name=KIT, purpose="pipeline_kit")
    assert second["replaced"] == 1
    assert not _works(client, first["token"]), "앞선 키트 토큰은 폐기됐다"
    assert _works(client, second["token"])
    assert _works(client, other_name["token"]) and _works(client, neighbor["token"])
    listed = {
        one["id"]: one
        for one in client.get("/api/auth/tokens", headers=manager.headers).json()
    }
    assert listed[first["pat"]["id"]]["revoked_at"] is not None
    assert listed[second["pat"]["id"]]["revoked_at"] is None


def test_만료를_적으면_그대로이고_키트가_아닌_토큰은_예전처럼(
    client: TestClient, manager: Signed
) -> None:
    named = f"키트 {uuid.uuid4().hex[:6]}"
    short = _issue(client, manager, name=named, purpose="pipeline_kit", expires_in_days=7)
    assert 6.9 < _days_left(short["pat"]) <= 7
    # 키트가 아니면 비운 만료는 「만료 없음」 그대로다.
    plain = _issue(client, manager, name=named)
    assert plain["pat"]["expires_at"] is None and plain["replaced"] == 0
    assert _works(client, short["token"]), "키트가 아닌 발급은 앞선 토큰을 폐기하지 않는다"


def test_모르는_용도는_거절한다(client: TestClient, manager: Signed) -> None:
    got = client.post(
        "/api/auth/tokens",
        json={"name": "x", "purpose": "anything"},
        headers=manager.headers,
    )
    assert got.status_code == 422, got.text
