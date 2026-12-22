"""부서의 **마지막 관리자** — 빠지면 그 부서는 시스템 관리자를 찾아가야만 고칠 수 있다.

관리자에서 빠지는 길은 셋이다: 부서 화면의 「제외」 · 역할 바꾸기, 계정 화면의 「소속 변경」.
셋이 같은 것을 묻는다 — **남는 관리자 가운데 로그인할 수 있는 사람이 있나.** 예전에는 정지 ·
삭제한 계정까지 세어서, 그런 계정 하나가 자리를 채우면 일하던 마지막 한 명이 말없이 빠졌다
(2026-12-23).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.workspaces.models import Workspace, WorkspaceMember
from tests.api.conftest import Signed, _make_user

UNCOUNTED = "정지 · 삭제한 계정은 세지 않습니다"


@pytest.fixture
def room(db: Session) -> Workspace:
    """관리자가 아직 없는 부서 — 시험마다 필요한 사람만 넣는다."""
    row = Workspace(slug=f"room-{uuid.uuid4().hex[:8]}", name="해석팀")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _manager(db: Session, room: Workspace) -> User:
    return _make_user(db, room, label="mgr", is_system_admin=False, role="manager")


def _shut_out(client: TestClient, admin: Signed, user: User, how: str) -> None:
    """정지하거나 삭제한다 — 로그인만 막히고 **소속 줄은 그대로 남는다.**"""
    path = f"/api/accounts/{user.id}"
    got = (
        client.post(f"{path}/suspend", headers=admin.headers)
        if how == "suspend"
        else client.delete(path, headers=admin.headers)
    )
    assert got.status_code == 200, got.text


def _leave(
    client: TestClient, admin: Signed, room: Workspace, user: User, way: str, to: Workspace
) -> Any:
    """관리자에서 빠지는 세 길 — `to` 는 소속을 옮길 부서."""
    member = f"/api/workspaces/{room.slug}/members/{user.id}"
    if way == "remove":
        return client.delete(member, headers=admin.headers)
    if way == "demote":
        return client.patch(member, json={"role": "member"}, headers=admin.headers)
    return client.put(
        f"/api/accounts/{user.id}/workspaces",
        json={"workspace_slugs": [to.slug]},
        headers=admin.headers,
    )


def _managers(db: Session, room: Workspace) -> set[uuid.UUID]:
    db.expire_all()
    return set(
        db.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == room.id, WorkspaceMember.role == "manager"
            )
        )
    )


@pytest.mark.parametrize("way", ["remove", "demote", "account"])
@pytest.mark.parametrize("how", ["suspend", "delete"])
def test_못_들어오는_계정은_남는_관리자로_세지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    room: Workspace,
    workspace: Workspace,
    how: str,
    way: str,
) -> None:
    working, gone = _manager(db, room), _manager(db, room)
    _shut_out(client, admin, gone, how)

    refused = _leave(client, admin, room, working, way, workspace)
    assert refused.status_code == 409, refused.text
    # 멤버 목록에는 관리자가 둘로 보인다 — 왜 마지막인지 말이 답해야 한다.
    message = refused.json()["error"]["message"]
    assert "마지막 관리자" in message and UNCOUNTED in message
    assert working.id in _managers(db, room)

    # 일할 사람을 지정하면 그때는 빠진다.
    _manager(db, room)
    assert _leave(client, admin, room, working, way, workspace).is_success
    assert working.id not in _managers(db, room)


@pytest.mark.parametrize("way", ["remove", "demote"])
@pytest.mark.parametrize("how", ["suspend", "delete"])
def test_못_들어오는_관리자를_치우는_일은_막지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    room: Workspace,
    workspace: Workspace,
    how: str,
    way: str,
) -> None:
    """남는 사람만 세면, 삭제한 계정을 목록에서 치우려는데 「마지막 관리자」 라며 막힌다."""
    working, gone = _manager(db, room), _manager(db, room)
    _shut_out(client, admin, gone, how)
    assert _leave(client, admin, room, gone, way, workspace).is_success
    assert _managers(db, room) == {working.id}


def test_둘_다_못_들어오면_그중_하나는_치울_수_있다(
    client: TestClient, admin: Signed, db: Session, room: Workspace, workspace: Workspace
) -> None:
    """빠져도 달라지는 것이 없다 — 잠시 정지한 관리자가 남아 있다."""
    resting, gone = _manager(db, room), _manager(db, room)
    _shut_out(client, admin, resting, "suspend")
    _shut_out(client, admin, gone, "delete")
    assert _leave(client, admin, room, gone, "remove", workspace).is_success
    assert _managers(db, room) == {resting.id}


def test_관리자가_정지한_계정_하나뿐이면_다음_사람부터_지정하게_한다(
    client: TestClient, admin: Signed, db: Session, room: Workspace, workspace: Workspace
) -> None:
    only = _manager(db, room)
    _shut_out(client, admin, only, "suspend")
    refused = _leave(client, admin, room, only, "remove", workspace)
    assert refused.status_code == 409, refused.text
    # 세지 않은 다른 관리자가 없다 — 그 말을 붙이면 없는 사람을 찾게 된다.
    message = refused.json()["error"]["message"]
    assert "마지막 관리자" in message and UNCOUNTED not in message

    _manager(db, room)
    assert _leave(client, admin, room, only, "remove", workspace).is_success


def test_일할_관리자가_둘이면_한_명은_빠질_수_있다(
    client: TestClient, admin: Signed, db: Session, room: Workspace, workspace: Workspace
) -> None:
    first, second = _manager(db, room), _manager(db, room)
    assert _leave(client, admin, room, first, "remove", workspace).is_success
    refused = _leave(client, admin, room, second, "remove", workspace)
    assert refused.status_code == 409, refused.text
    assert _managers(db, room) == {second.id}
