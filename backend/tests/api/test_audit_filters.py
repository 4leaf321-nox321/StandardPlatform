"""변경 이력에서 **찾기**(ADR 0125) — 한 일 · 묶음 · 누가 · 기간.

최근 것부터 50건씩뿐이던 때는 「지난주에 이 정의를 누가 바꿨나」 를 답할 수 없었다. 객체 생성
기록이 나머지를 덮어, 그 한 줄까지 수천 쪽을 넘겨야 했다.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.workspaces.models import Workspace
from app.shared import audit
from tests.api.conftest import Signed, _login, _make_user

ENTRIES = "/api/audit/entries"
ACTIONS = "/api/audit/actions"


def _page(client: TestClient, who: Signed, **params: Any) -> dict[str, Any]:
    got = client.get(ENTRIES, params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _ids(client: TestClient, who: Signed, **params: Any) -> set[str]:
    page = _page(client, who, limit=200, **params)
    # 이 시험의 거르기는 모두 자기가 만든 것으로 좁다 — 넘치면 시험이 헛본다.
    assert page["total"] <= 200, page["total"]
    assert page["total"] == len(page["items"])
    return {one["id"] for one in page["items"]}


def _user(db: Session, who: Signed) -> User:
    return db.scalars(select(User).where(User.email == who.email)).one()


def _write(
    db: Session,
    action: str,
    *,
    actor: User | None,
    workspace: Workspace | None = None,
    at: datetime | None = None,
    label: str = "무엇",
) -> str:
    row = audit.record(
        db,
        action=action,
        actor=actor,
        target_table="tests",
        target_id=uuid.uuid4(),
        target_label=label,
        workspace_id=workspace.id if workspace else None,
    )
    db.commit()
    if at is not None:
        db.execute(update(AuditEntry).where(AuditEntry.id == row.id).values(created_at=at))
        db.commit()
    return str(row.id)


def _named(db: Session, workspace: Workspace, name: str) -> User:
    """이름이 겹치지 않는 사람 — 시험 DB 를 함께 쓰므로 「이 사람이 한 일」 로 좁힌다."""
    user = _make_user(db, workspace, label="actor", is_system_admin=False, role="member")
    user.display_name = name
    db.commit()
    return user


# --- 한 일의 이름 -------------------------------------------------------------------


def test_한_일을_이름으로_읽는다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    who = _named(db, workspace, f"이름-{uuid.uuid4().hex[:8]}")
    _write(db, "core.pull", actor=who)
    _write(db, "gone.row.update", actor=who)
    shown = {
        one["action"]: one["action_label"]
        for one in _page(client, admin, actor=who.display_name)["items"]
    }
    assert shown == {
        "core.pull": "코어 조회",
        # 옛 판 · 지금 번들에 없는 확장이 남긴 일은 코드 그대로 — 빈칸이면 없는 것처럼 읽힌다.
        "gone.row.update": "gone.row.update",
    }


def test_고르는_자리에는_있는_일만_묶음으로_선다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    who = _user(db, admin)
    _write(db, "ontology.type.core", actor=who)
    _write(db, "gone.row.delete", actor=who)
    got = client.get(ACTIONS, headers=admin.headers)
    assert got.status_code == 200, got.text
    groups = {one["key"]: one for one in got.json()}

    ontology = {one["action"]: one["label"] for one in groups["ontology"]["actions"]}
    assert groups["ontology"]["label"] == "온톨로지 정의"
    assert ontology["ontology.type.core"] == "코어 공개 변경"
    # 이름을 모르는 일은 맨 뒤 「그 밖」 에 코드 그대로.
    assert got.json()[-1]["key"] == "other"
    assert {"action": "gone.row.delete", "label": "gone.row.delete"} in groups["other"][
        "actions"
    ]
    # 고를 수 있는 것은 모두 기록이 있다 — 0건을 늘어놓지 않는다.
    kinds = set(db.scalars(select(AuditEntry.action).distinct()))
    assert {one["action"] for group in got.json() for one in group["actions"]} == kinds


def test_부서_관리자가_고르는_일은_자기_부서의_기록에_있는_것만(
    client: TestClient, admin: Signed, manager: Signed, db: Session, workspace: Workspace
) -> None:
    """남의 부서에만 있는 일이 목록에 서면, 골라도 0건인데다 거기서 무엇을 하는지를 말하게
    된다."""
    other = Workspace(slug=f"far-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(other)
    db.commit()
    boss = _user(db, admin)
    _write(db, "slides.create", actor=boss, workspace=workspace)
    _write(db, "board.post.pin", actor=boss, workspace=other)
    _write(db, "server.profile", actor=boss)

    got = client.get(ACTIONS, headers=manager.headers)
    assert got.status_code == 200, got.text
    names = {one["action"] for group in got.json() for one in group["actions"]}
    assert names == {"slides.create"}


@pytest.mark.parametrize("path", [ENTRIES, ACTIONS])
def test_관리자가_아니면_못_본다(client: TestClient, member: Signed, path: str) -> None:
    assert client.get(path, headers=member.headers).status_code == 403


# --- 묶음 ---------------------------------------------------------------------------


def test_묶음으로_거른다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """「정의를 누가 바꿨나」 는 일 하나가 아니라 마흔 몇 가지다."""
    who = _named(db, workspace, f"묶음-{uuid.uuid4().hex[:8]}")
    name = who.display_name
    core = _write(db, "ontology.type.core", actor=who)
    rule = _write(db, "data_rule.create", actor=who)
    made = _write(db, "object.create", actor=who)
    # 관계는 앞머리가 객체(`object.relation.add`)라도 관계다 — 묶음은 앞머리가 아니라 이름표가
    # 정한다.
    edge = _write(db, "object.relation.add", actor=who)
    gone = _write(db, "gone.row.update", actor=who)

    assert _ids(client, admin, actor=name, group="ontology") == {core, rule}
    assert _ids(client, admin, actor=name, group="object") == {made}
    assert _ids(client, admin, actor=name, group="relation") == {edge}
    assert _ids(client, admin, actor=name, group="other") == {gone}
    # 함께 주면 모두 만족하는 것만.
    assert _ids(client, admin, actor=name, group="ontology", action="core.pull") == set()


def test_모르는_묶음은_고를_수_있는_것을_알려_준다(client: TestClient, admin: Signed) -> None:
    got = client.get(ENTRIES, params={"group": "없는-묶음"}, headers=admin.headers)
    assert got.status_code == 422
    body = got.json()["error"]
    assert body["code"].endswith("AUDIT-0002")
    assert {"object", "ontology", "account", "other"} <= set(body["details"]["allowed"])


# --- 누가 ---------------------------------------------------------------------------


def test_이름을_바꾼_사람의_옛_기록도_함께_나온다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """기록에는 그때의 이름이 박혀 있다 — 그것만 훑으면 개명한 사람의 일이 둘로 갈린다."""
    old, new = f"김-{uuid.uuid4().hex[:8]}", f"박-{uuid.uuid4().hex[:8]}"
    who = _named(db, workspace, old)
    before = _write(db, "object.update", actor=who)
    who.display_name = new
    db.commit()
    after = _write(db, "object.update", actor=who)
    assert _ids(client, admin, actor=new) == {before, after}
    # 이름의 일부 · 앞뒤 빈칸도.
    assert _ids(client, admin, actor=f"  {new[2:]} ") == {before, after}


def test_시스템이라고만_적으면_사람_없이_한_일만(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """설치의 첫 관리자 이름이 「시스템 관리자」 다(`scripts/seed_install.py`) — 일부로 찾으면
    그 사람의 기록이 워커의 것을 모두 덮는다."""
    boss = _named(db, workspace, "시스템 관리자")
    action = f"gone.system.{uuid.uuid4().hex[:8]}"
    mine = _write(db, action, actor=None)
    theirs = _write(db, action, actor=boss)
    assert _ids(client, admin, actor="시스템", action=action) == {mine}
    assert _ids(client, admin, actor="시스템 관", action=action) == {theirs}


def test_이름의_기호는_글자_그대로다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """`%` · `_` 가 「아무 글자」 로 읽히면 모두의 기록이 나온다."""
    tail = uuid.uuid4().hex[:8]
    exact = _named(db, workspace, f"a_b%{tail}")
    near = _named(db, workspace, f"axbz{tail}")
    mine = _write(db, "object.update", actor=exact)
    _write(db, "object.update", actor=near)
    assert _ids(client, admin, actor=f"a_b%{tail}") == {mine}


def test_이름의_NUL_은_말로_거절한다(client: TestClient, admin: Signed) -> None:
    got = client.get(ENTRIES, params={"actor": "김\x00"}, headers=admin.headers)
    assert got.status_code == 422, got.text


# --- 기간 ---------------------------------------------------------------------------


def test_끝_날짜는_그날_끝까지_든다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """「12월 3일까지」 를 고른 사람은 3일 저녁의 일도 볼 것으로 안다."""
    who = _named(db, workspace, f"기간-{uuid.uuid4().hex[:8]}")
    name = who.display_name
    third = date(2026, 12, 3)

    def at(day: date, clock: time) -> datetime:
        return datetime.combine(day, clock).astimezone()

    eve = _write(
        db, "object.update", actor=who, at=at(third - timedelta(days=1), time(23, 59, 59))
    )
    dawn = _write(db, "object.update", actor=who, at=at(third, time.min))
    dusk = _write(db, "object.update", actor=who, at=at(third, time(23, 59, 59)))
    next_day = _write(
        db, "object.update", actor=who, at=at(third + timedelta(days=1), time.min)
    )

    day = "2026-12-03"
    assert _ids(client, admin, actor=name, since=day, until=day) == {dawn, dusk}
    assert _ids(client, admin, actor=name, since=day) == {dawn, dusk, next_day}
    assert _ids(client, admin, actor=name, until=day) == {eve, dawn, dusk}
    # 거꾸로 준 기간은 0건이다(오류가 아니다).
    assert _ids(client, admin, actor=name, since="2026-12-05", until=day) == set()


@pytest.mark.parametrize("edge", ["0001-01-01", "1969-12-31", "9999-12-31"])
def test_달력_끝의_날짜도_받는다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace, edge: str
) -> None:
    """날짜 칸에는 연도를 치다 만 `0002` 도 들어온다 — 하루를 더하거나 시간대를 옮기다 달력을
    넘으면 500 이었다."""
    who = _named(db, workspace, f"끝-{uuid.uuid4().hex[:8]}")
    mine = _write(db, "object.update", actor=who)
    late = edge.startswith("9")
    name = who.display_name
    assert _ids(client, admin, actor=name, since=edge) == (set() if late else {mine})
    assert _ids(client, admin, actor=name, until=edge) == ({mine} if late else set())


def test_날짜가_아니면_422_다(client: TestClient, admin: Signed) -> None:
    got = client.get(ENTRIES, params={"since": "지난주"}, headers=admin.headers)
    assert got.status_code == 422


# --- 쪽 -----------------------------------------------------------------------------


def test_같은_시각의_기록도_쪽을_넘기며_겹치거나_빠지지_않는다(
    client: TestClient, admin: Signed, db: Session, workspace: Workspace
) -> None:
    """한 트랜잭션의 기록은 시각이 모두 같다(일괄 입력) — 시각만으로 줄 세우면 쪽마다 차례가
    달라진다."""
    who = _named(db, workspace, f"쪽-{uuid.uuid4().hex[:8]}")
    for index in range(25):
        audit.record(
            db,
            action="object.create",
            actor=who,
            target_table="tests",
            target_id=uuid.uuid4(),
            target_label=f"줄 {index}",
        )
    db.commit()
    seen: list[str] = []
    for offset in range(0, 25, 4):
        page = _page(client, admin, actor=who.display_name, limit=4, offset=offset)
        assert page["total"] == 25
        seen.extend(one["target_label"] for one in page["items"])
    # 나중에 넣은 것이 위로 — 넣은 차례의 거꾸로.
    assert seen == [f"줄 {index}" for index in reversed(range(25))]


def test_거르기를_줘도_부서_관리자는_자기_부서의_기록만_본다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, workspace: Workspace
) -> None:
    other = Workspace(slug=f"far-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(other)
    db.commit()
    who = _named(db, workspace, f"범위-{uuid.uuid4().hex[:8]}")
    name = who.display_name
    mine = _write(db, "object.update", actor=who, workspace=workspace)
    theirs = _write(db, "object.update", actor=who, workspace=other)
    everywhere = _write(db, "ontology.type.update", actor=who)

    assert _ids(client, admin, actor=name) == {mine, theirs, everywhere}
    assert _ids(client, manager, actor=name) == {mine}
    assert _ids(client, manager, actor=name, group="ontology") == set()
    # 두 부서의 관리자면 둘 다 — 「내 부서」 는 대표 소속 하나가 아니다.
    both = _make_user(db, workspace, label="both", is_system_admin=False, role="manager")
    client.post(
        f"/api/workspaces/{other.slug}/members",
        json={"email": both.email, "role": "manager"},
        headers=admin.headers,
    )
    signed = Signed(both.email, _login(client, both.email), workspace.slug)
    assert _ids(client, signed, actor=name) == {mine, theirs}
