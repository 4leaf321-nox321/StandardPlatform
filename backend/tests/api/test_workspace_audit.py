"""부서 화면의 일도 변경 이력에 남는다 — 구성원 추가 · 역할 변경 · 제외, 부서 만들기 · 수정
(2026-12-19 점검 B3).

계정 화면의 소속 변경(`account.workspaces_changed`)과 붙여 넣어 추가는 남는데, 부서 화면의 같은
일은 저장만 했다. 부서 관리자 역할은 그 부서 객체를 고치는 권한이고, 열람 제한(ADR 0112)에서는
정한 부서의 구성원이 곧 가려진 타입 · 칸을 볼 사람이다 — 「누가 언제 X 에게 그 권한을 주고
거뒀나」 를 답할 자리가 변경 이력뿐이다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.workspaces.models import Workspace
from tests.api.conftest import Signed, _make_user


def _entries(db: Session, action: str, target_id: uuid.UUID) -> list[AuditEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditEntry)
            .where(AuditEntry.action == action, AuditEntry.target_id == target_id)
            .order_by(AuditEntry.created_at)
        )
    )


def _audit_actions(client: TestClient, who: Signed, action: str) -> list[dict[str, Any]]:
    got = client.get("/api/audit/entries", params={"action": action}, headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json()["items"])


def test_부서_화면의_구성원_추가_역할_변경_제외가_변경_이력에_남는다(
    client: TestClient, manager: Signed, db: Session, workspace: Workspace
) -> None:
    """인사팀 관리자가 다른 부서 직원 X 를 관리자로 추가했다가 역할을 낮추고 제외한다 — 셋 다
    X 를 대상으로, 그 부서를 `workspace_id` 로 남고, 그 부서의 관리자가 변경 이력에서 본다."""
    elsewhere = Workspace(slug=f"far-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(elsewhere)
    db.commit()
    stranger = _make_user(
        db, elsewhere, label="outsider", is_system_admin=False, role="member"
    )

    added = client.post(
        f"/api/workspaces/{workspace.slug}/members",
        json={"email": stranger.email, "role": "manager"},
        headers=manager.headers,
    )
    assert added.status_code == 201, added.text
    [entry] = _entries(db, "workspace.member_added", stranger.id)
    assert entry.target_table == "users" and entry.target_label == stranger.email
    assert entry.workspace_id == workspace.id
    assert entry.actor_label == "manager"
    assert entry.changes == {
        "workspace": workspace.slug,
        "role": {"before": None, "after": "manager"},
    }

    lowered = client.patch(
        f"/api/workspaces/{workspace.slug}/members/{stranger.id}",
        json={"role": "member"},
        headers=manager.headers,
    )
    assert lowered.status_code == 200, lowered.text
    [changed] = _entries(db, "workspace.member_role_changed", stranger.id)
    assert changed.changes == {
        "workspace": workspace.slug,
        "role": {"before": "manager", "after": "member"},
    }
    # 같은 역할로 다시 보내면 바뀐 것이 없다 — 줄을 안 늘린다.
    same = client.patch(
        f"/api/workspaces/{workspace.slug}/members/{stranger.id}",
        json={"role": "member"},
        headers=manager.headers,
    )
    assert same.status_code == 200, same.text
    assert len(_entries(db, "workspace.member_role_changed", stranger.id)) == 1

    removed = client.delete(
        f"/api/workspaces/{workspace.slug}/members/{stranger.id}", headers=manager.headers
    )
    assert removed.status_code == 204, removed.text
    [gone] = _entries(db, "workspace.member_removed", stranger.id)
    assert gone.workspace_id == workspace.id
    assert gone.changes == {
        "workspace": workspace.slug,
        "role": {"before": "member", "after": None},
    }

    # 그 부서의 관리자가 변경 이력에서 본다(관리자인 부서의 기록만 — `workspace_id`).
    for action in (
        "workspace.member_added",
        "workspace.member_role_changed",
        "workspace.member_removed",
    ):
        shown = _audit_actions(client, manager, action)
        assert any(one["target_id"] == str(stranger.id) for one in shown), action


def test_막힌_변경은_남지_않는다(client: TestClient, admin: Signed, db: Session) -> None:
    """마지막 관리자를 낮추거나 빼는 것은 거절된다 — 거절된 일은 기록도 없다."""
    made = client.post(
        "/api/workspaces",
        json={"slug": f"solo-{uuid.uuid4().hex[:8]}", "name": "혼자 팀"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    me = client.get("/api/auth/me", headers=admin.headers).json()
    me_id = uuid.UUID(me["id"])
    denied = client.patch(
        f"/api/workspaces/{made.json()['slug']}/members/{me_id}",
        json={"role": "member"},
        headers=admin.headers,
    )
    assert denied.status_code == 409, denied.text
    refused = client.delete(
        f"/api/workspaces/{made.json()['slug']}/members/{me_id}", headers=admin.headers
    )
    assert refused.status_code == 409, refused.text
    space = uuid.UUID(made.json()["id"])
    db.expire_all()
    assert not list(
        db.scalars(
            select(AuditEntry).where(
                AuditEntry.workspace_id == space,
                AuditEntry.action.in_(
                    ("workspace.member_role_changed", "workspace.member_removed")
                ),
            )
        )
    )


def test_시스템_관리자의_부서_만들기_이름_보관이_남는다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    slug = f"buy-{uuid.uuid4().hex[:8]}"
    made = client.post(
        "/api/workspaces",
        json={"slug": slug, "name": "구매팀", "parent_slug": workspace.slug},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    space = uuid.UUID(made.json()["id"])
    [created] = _entries(db, "workspace.created", space)
    assert created.target_table == "workspaces" and created.workspace_id == space
    assert created.actor_label == "admin" and created.target_label == "구매팀"
    assert created.changes == {"slug": slug, "parent": workspace.slug, "manager": admin.email}

    renamed = client.patch(
        f"/api/workspaces/{slug}", json={"name": "조달팀"}, headers=admin.headers
    )
    assert renamed.status_code == 200, renamed.text
    archived = client.patch(
        f"/api/workspaces/{slug}", json={"is_active": False}, headers=admin.headers
    )
    assert archived.status_code == 200, archived.text
    # 바뀐 것이 없으면 안 남긴다.
    again = client.patch(
        f"/api/workspaces/{slug}",
        json={"name": "조달팀", "is_active": False},
        headers=admin.headers,
    )
    assert again.status_code == 200, again.text

    # 줄마다 바뀐 칸 하나 — 차례는 시각으로 가르지 않는다(이 PC 의 시계가 가끔 뒤로 뛴다).
    updated = _entries(db, "workspace.updated", space)
    assert len(updated) == 2
    assert {key: change for one in updated for key, change in one.changes.items()} == {
        "name": {"before": "구매팀", "after": "조달팀"},
        "is_active": {"before": True, "after": False},
    }
    assert all(one.workspace_id == space and one.actor_label == "admin" for one in updated)


def test_붙여_넣어_추가도_같은_이름으로_남는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """화면과 붙여 넣기가 다른 이름이면 「부서를 만든 일」 을 찾는 사람이 한쪽만 찾는다."""
    slug = f"pasted-{uuid.uuid4().hex[:6]}"
    done = client.post(
        "/api/workspaces/import",
        json={"rows": [{"slug": slug, "name": "붙인 팀"}], "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200 and done.json()["applied"] is True, done.text
    space = db.scalars(select(Workspace).where(Workspace.slug == slug)).one()
    [created] = _entries(db, "workspace.created", space.id)
    assert created.reason == "붙여 넣어 추가"

    renamed = client.post(
        "/api/workspaces/import",
        json={"rows": [{"slug": slug, "name": "고친 팀"}], "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    [updated] = _entries(db, "workspace.updated", space.id)
    assert updated.changes == {"name": {"before": "붙인 팀", "after": "고친 팀"}}
