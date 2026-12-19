"""부서 통폐합과 열람 제한(ADR 0112 보강 — 2026-12-19 점검).

열람 제한은 볼 수 있는 부서를 부서 id 로 적고, 판정은 지금 소속과의 교집합뿐이다. 통폐합이
멤버를 받을 부서로 옮기면 원본 부서만 적은 규칙은 시스템 관리자 말고는 아무에게도 안 맞았다 —
옮겨 간 사람은 방금 옮겨 온 자기 부품의 단가까지 잃었다(칸 규칙에는 소유 부서 예외가 없다).
계획은 말이 없었고, 정의 › 열람 제한 목록은 보관 · 0명인 부서도 이름만 보였다.

여기서 보는 것: 계획이 그 일을 말하는지(`warnings` — 막지는 않는다), 「열람 제한」 을 선택하면
같은 트랜잭션에서 받을 부서가 추가되고 옮겨 간 사람이 계속 보는지(넓어지는 범위 · 변경 이력과
함께), 미리 선택하지 않는지, 목록이 부서마다 보관 · 구성원 수와 「아무에게도 안 맞는 규칙」 을
보이는지, 홈 「남은 일」 의 한 줄, 부서 상한(20개). 구성원 수는 계획 · 목록 · 창이 **같은
셈**인지(시스템 관리자 · 삭제된 계정을 빼고 센다 — 2026-12-19 검토), 어떻게 피하나(안내)는
「확인할 것」 의 수에 안 드는지.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(`test_view_restrictions.py` 와 같다).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.ontology.models import ViewRestriction
from app.modules.workspaces.models import Workspace, WorkspaceMember
from tests.api.conftest import (
    Signed,
    _login,
    _make_user,
    finish_job,
    maintenance_counts,
)
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_workspace_reassign_job import reassign_plan

WIDEN_HINT = "받을 부서를 위 규칙의 볼 수 있는 부서에 추가하려면 「열람 제한」 도 선택하세요."


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _team(db: Session, name: str) -> Workspace:
    """부서 하나 — **DB 에 바로.** 화면(API)으로 만들면 만든 시스템 관리자가 그 부서의 관리자로
    들어가 구성원 수가 하나씩 어긋난다(이 시험은 누가 새로 보나 · 못 보나를 센다)."""
    row = Workspace(slug=f"ws-{uuid.uuid4().hex[:8]}", name=name)
    db.add(row)
    db.commit()
    return row


def _person(client: TestClient, db: Session, team: Workspace, label: str) -> Signed:
    """그 부서의 관리자 한 명 — 그 부서 소유로 객체를 만들 수 있다."""
    user = _make_user(db, team, label=label, is_system_admin=False, role="manager")
    return Signed(email=user.email, token=_login(client, user.email), workspace=team.slug)


def _rule(client: TestClient, admin: Signed, **body: Any) -> dict[str, Any]:
    made = client.post("/api/ontology/view-restrictions", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _get(client: TestClient, who: Signed, url: str, **params: Any) -> Any:
    got = client.get(url, params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return got.json()


def _rules(client: TestClient, who: Signed, type_slug: str) -> dict[str, dict[str, Any]]:
    listed = _get(client, who, "/api/ontology/view-restrictions", type_slug=type_slug)
    return {one["id"]: one for one in listed["items"]}


def _apply(client: TestClient, admin: Signed, planned: dict[str, Any]) -> dict[str, Any]:
    applied = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert applied.status_code == 202, applied.text
    done = finish_job(client, admin, applied.json())
    assert done["status"] == "done", done
    return dict(done["result"])


def _part(client: TestClient, admin: Signed) -> str:
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="margin", label="마진", data_type="number")
    return part


def test_멤버만_옮기면_계획이_아무에게도_안_맞는_규칙을_말하고_목록이_가리킨다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    other = _team(db, f"품질팀{tag}")
    buyer = _person(client, db, source, "buyer")
    _person(client, db, target, "receiver")
    auditor = _person(client, db, other, "auditor")
    part = _part(client, admin)
    made = _make_object(
        client,
        buyer,
        part,
        label=f"부품{tag}",
        workspace_slug=source.slug,
        properties={"price": 1200, "margin": 7},
    )
    only = _rule(
        client, admin, type_slug=part, kind="field", key="price", workspaces=[source.slug]
    )
    shared = _rule(
        client,
        admin,
        type_slug=part,
        kind="field",
        key="margin",
        workspaces=[source.slug, other.slug],
    )

    # 미리 선택된 그대로(멤버 · 객체) — 계획이 말한다. 막지는 않는다.
    planned = reassign_plan(client, admin, source.slug, target.slug, ["members", "objects"])
    result = planned["result"]
    assert result["ok"] is True and result["errors"] == []
    assert set(result["warnings"]) == {
        "열람 제한: 「부품 · 단가(칸)」 — 멤버를 이동하면 이 규칙은 아무에게도 맞지 않습니다. "
        "이동한 멤버 1명도 이 자료를 볼 수 없게 되고, 시스템 관리자만 봅니다.",
        "열람 제한: 「부품 · 마진(칸)」 — 멤버를 이동하면 이동한 멤버 1명이 이 자료를 볼 수 "
        "없게 됩니다.",
    }
    # 어떻게 피하나는 따로 — 「확인할 것」 의 수는 규칙 수와 같다(안내까지 세면 3).
    assert result["notes"] == [f"열람 제한: {WIDEN_HINT}"]
    assert "확인할 것 2" in result["summary"]

    done = _apply(client, admin, planned)
    assert sorted(done["warnings"]) == sorted(result["warnings"])
    assert done["notes"] == result["notes"]
    # 적용한 사람이 그것을 알고 눌렀다는 것이 통폐합 기록에 남는다.
    record = db.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "workspace.reassigned", AuditEntry.target_id == source.id
        )
    ).one()
    assert sorted(record.changes["warnings"]) == sorted(result["warnings"])

    # 계획이 말한 그대로 — 옮겨 간 사람이 자기 부품의 단가를 못 본다.
    detail = _get(client, buyer, f"/api/objects/{part}/{made['id']}")
    assert "price" in detail["object"]["hidden_properties"]

    # 목록이 부서마다 보관 · 구성원 수와 「아무에게도 안 맞는 규칙」 을 보인다.
    rules = _rules(client, admin, part)
    assert rules[only["id"]]["stranded"] is True
    assert rules[only["id"]]["workspaces"] == [
        {"slug": source.slug, "name": source.name, "is_active": True, "member_count": 0}
    ]
    assert rules[shared["id"]]["stranded"] is False
    assert {one["slug"]: one["member_count"] for one in rules[shared["id"]]["workspaces"]} == {
        source.slug: 0,
        other.slug: 1,
    }
    # 구성원 수는 규칙을 고칠 사람(시스템 관리자)에게만 — 아무에게도 안 맞는다는 것은 누구나
    # 본다(걸린 사람이 「왜 안 보이지」 를 관리자에게 알릴 근거).
    theirs = _rules(client, auditor, part)
    assert theirs[only["id"]]["stranded"] is True
    assert {one["member_count"] for one in theirs[only["id"]]["workspaces"]} == {None}

    # 홈 「남은 일」 — 고칠 수 있는 사람(시스템 관리자)에게만.
    assert maintenance_counts(client, admin).get("view_restrictions_stranded") == 1
    assert "view_restrictions_stranded" not in maintenance_counts(client, auditor)

    # 원본을 보관하면 「보관」 으로 보인다. 구성원이 남은 부서도 보관됐으면 그 규칙은 없어진
    # 조직에만 남은 것이다 — 함께 가리킨다.
    for team in (source, other):
        archived = client.patch(
            f"/api/workspaces/{team.slug}", json={"is_active": False}, headers=admin.headers
        )
        assert archived.status_code == 200, archived.text
    rules = _rules(client, admin, part)
    assert rules[only["id"]]["workspaces"][0]["is_active"] is False
    assert rules[shared["id"]]["stranded"] is True
    assert maintenance_counts(client, admin).get("view_restrictions_stranded") == 2


def test_열람_제한을_선택하면_받을_부서가_추가되고_옮겨_간_사람이_계속_본다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    buyer = _person(client, db, source, "buyer")
    receiver = _person(client, db, target, "receiver")
    part = _part(client, admin)
    made = _make_object(
        client,
        buyer,
        part,
        label=f"부품{tag}",
        workspace_slug=source.slug,
        properties={"price": 1200},
    )
    rule = _rule(
        client, admin, type_slug=part, kind="field", key="price", workspaces=[source.slug]
    )

    # 옮길 수 있는 것에 뜨지만 **미리 선택하지 않는다** — 받을 부서의 구성원 모두가 보게 된다.
    contents = {
        one["kind"]: one
        for one in _get(client, admin, f"/api/workspaces/{source.slug}/contents")
    }
    assert contents["view_restrictions"]["label"] == "열람 제한"
    assert contents["view_restrictions"]["count"] == 1
    assert contents["view_restrictions"]["opt_in"] is True
    assert contents["view_restrictions"]["hint"]
    assert contents["members"]["opt_in"] is False

    # 넓어지는 범위를 계획이 말한다 — 받을 부서에 원래 있던 사람이 새로 본다. 시스템 관리자는
    # 세지 않는다(규칙과 상관없이 늘 본다).
    admin_id = db.scalar(select(User.id).where(User.email == admin.email))
    db.add(WorkspaceMember(workspace_id=target.id, user_id=admin_id, role="member"))
    db.commit()
    planned = reassign_plan(
        client, admin, source.slug, target.slug, ["members", "objects", "view_restrictions"]
    )
    result = planned["result"]
    assert result["ok"] is True
    assert result["warnings"] == [
        f"열람 제한: 「부품 · 단가(칸)」 — 받을 부서({target.name})도 볼 수 있는 부서가 "
        "됩니다. 그 부서 구성원 1명이 새로 이 자료를 봅니다."
    ]
    assert {one["kind"]: one["count"] for one in result["items"]}["view_restrictions"] == 1

    done = _apply(client, admin, planned)
    assert done["moved"]["view_restrictions"] == 1

    # 받을 부서를 **추가**한다 — 원본 부서는 남긴다(객체만 넘긴 통폐합이면 원본의 구성원이
    # 그대로 있다).
    listed = _rules(client, admin, part)[rule["id"]]
    assert [one["slug"] for one in listed["workspaces"]] == [source.slug, target.slug]
    assert listed["stranded"] is False

    # 옮겨 간 사람이 계속 본다 — 받을 부서에 원래 있던 사람도(계획이 말한 범위).
    for who in (buyer, receiver):
        detail = _get(client, who, f"/api/objects/{part}/{made['id']}")
        assert detail["object"]["properties"]["price"] == 1200, who.email
        assert "price" not in detail["object"]["hidden_properties"]

    # 화면에서 부서를 수정한 것과 같은 기록 — 통폐합한 사람 · 까닭과 함께.
    entry = db.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "view_restriction.update",
            AuditEntry.target_id == uuid.UUID(rule["id"]),
        )
    ).one()
    assert entry.actor_id == admin_id
    assert entry.reason == f"부서 통폐합 — {source.name} → {target.name}"
    assert entry.changes["before"]["workspaces"] == [source.slug]
    assert entry.changes["after"]["workspaces"] == sorted([source.slug, target.slug])


def _api_team(client: TestClient, admin: Signed, db: Session, name: str) -> Workspace:
    """부서 하나 — **화면(API)으로.** 만든 시스템 관리자가 그 부서의 관리자로 들어 있다."""
    slug = f"ws-{uuid.uuid4().hex[:8]}"
    made = client.post(
        "/api/workspaces", json={"slug": slug, "name": name}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    return db.scalars(select(Workspace).where(Workspace.slug == slug)).one()


def test_시스템_관리자만_남은_부서는_구성원이_없다고_센다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """화면으로 만든 부서에는 만든 시스템 관리자가 늘 관리자로 들어 있다. 일반 구성원이
    통폐합이 아닌 길(부서 화면의 제외 · 계정 화면의 소속 변경)로 모두 빠지면 그 규칙은 시스템
    관리자 말고는 아무에게도 안 맞는다 — 목록 · 홈 「남은 일」 이 그것을 말해야 한다.

    예전에는 목록의 구성원 수가 시스템 관리자까지 세어 「구성원 1명」 · 멀쩡한 규칙으로 보였다
    — 계획의 「확인할 것」 은 시스템 관리자를 빼고 세어 두 셈이 갈렸다(2026-12-19 검토). 창이
    고를 부서(`workspace_choices`)도 같은 셈이다 — 부서 목록(`WorkspaceOut.member_count`)은
    관리자까지 세므로 같은 부서가 목록과 창에서 다르게 보였다."""
    tag = uuid.uuid4().hex[:6]
    source = _api_team(client, admin, db, f"구매팀{tag}")
    target = _api_team(client, admin, db, f"조달팀{tag}")
    buyer = _person(client, db, source, "buyer")
    buyer_id = db.scalar(select(User.id).where(User.email == buyer.email))
    part = _part(client, admin)
    made = _make_object(
        client,
        buyer,
        part,
        label=f"부품{tag}",
        workspace_slug=source.slug,
        properties={"price": 100},
    )
    rule = _rule(
        client, admin, type_slug=part, kind="field", key="price", workspaces=[source.slug]
    )
    listed = _rules(client, admin, part)[rule["id"]]
    assert listed["stranded"] is False
    assert listed["workspaces"][0]["member_count"] == 1
    assert "view_restrictions_stranded" not in maintenance_counts(client, admin)

    # 통폐합이 아닌 길로 구매 담당을 조달팀으로 — 구매팀에는 만든 시스템 관리자만 남는다.
    added = client.post(
        f"/api/workspaces/{target.slug}/members",
        json={"email": buyer.email, "role": "member"},
        headers=admin.headers,
    )
    assert added.status_code == 201, added.text
    removed = client.delete(
        f"/api/workspaces/{source.slug}/members/{buyer_id}", headers=admin.headers
    )
    assert removed.status_code == 204, removed.text
    detail = _get(client, buyer, f"/api/objects/{part}/{made['id']}")
    assert "price" in detail["object"]["hidden_properties"]

    listed = _rules(client, admin, part)[rule["id"]]
    assert listed["stranded"] is True
    assert listed["workspaces"] == [
        {"slug": source.slug, "name": source.name, "is_active": True, "member_count": 0}
    ]
    assert maintenance_counts(client, admin).get("view_restrictions_stranded") == 1

    # 창이 고를 부서도 목록과 같은 셈 — 받을 부서의 시스템 관리자도 세지 않는다.
    body = _get(client, admin, "/api/ontology/view-restrictions", type_slug=part)
    choices = {one["slug"]: one for one in body["workspace_choices"]}
    assert choices[source.slug] == listed["workspaces"][0]
    assert choices[target.slug]["member_count"] == 1
    # 구성원 수는 규칙을 고칠 사람(시스템 관리자)에게만 — 다른 사람에게는 고를 부서도 안 준다.
    theirs = _get(client, buyer, "/api/ontology/view-restrictions", type_slug=part)
    assert theirs["workspace_choices"] is None


def test_삭제된_계정은_볼_사람으로_세지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """계정을 삭제해도 멤버십 줄은 남는다(`accounts.delete_account` — 자료의 소유자 참조를 잃지
    않으려고). 그 사람은 로그인할 수 없으니 그 부서로 볼 사람이 아니다 — 퇴사자만 남은 부서를
    적은 규칙은 아무에게도 안 맞는다. 계획의 「확인할 것」 도 같은 셈으로 센다."""
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    other = _team(db, f"품질팀{tag}")
    _person(client, db, source, "buyer")
    leaver = _person(client, db, source, "leaver")
    auditor = _person(client, db, other, "auditor")
    part = _part(client, admin)
    rule = _rule(
        client,
        admin,
        type_slug=part,
        kind="field",
        key="price",
        workspaces=[source.slug, other.slug],
    )
    for who in (leaver, auditor):
        user_id = db.scalar(select(User.id).where(User.email == who.email))
        gone = client.delete(f"/api/accounts/{user_id}", headers=admin.headers)
        assert gone.status_code == 200, gone.text

    listed = _rules(client, admin, part)[rule["id"]]
    assert {one["slug"]: one["member_count"] for one in listed["workspaces"]} == {
        source.slug: 1,
        other.slug: 0,
    }
    assert listed["stranded"] is False

    # 남은 한 명만 옮겨 간다 — 품질팀에는 삭제된 계정뿐이니 이 규칙은 아무에게도 안 맞는다.
    planned = reassign_plan(client, admin, source.slug, target.slug, ["members"])
    assert planned["result"]["warnings"] == [
        "열람 제한: 「부품 · 단가(칸)」 — 멤버를 이동하면 이 규칙은 아무에게도 맞지 "
        "않습니다. 이동한 멤버 1명도 이 자료를 볼 수 없게 되고, 시스템 관리자만 봅니다."
    ]


def test_볼_수_있는_부서가_20개인_규칙에는_받을_부서를_추가하지_못한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    _person(client, db, source, "buyer")
    part = _part(client, admin)
    rule = _rule(
        client, admin, type_slug=part, kind="field", key="price", workspaces=[source.slug]
    )
    row = db.get(ViewRestriction, uuid.UUID(rule["id"]))
    assert row is not None
    row.workspace_ids = [str(source.id), *(str(uuid.uuid4()) for _ in range(19))]
    db.commit()

    # 넘긴 채로 두면 그 규칙을 화면에서 수정할 때마다 「부서는 20개까지」 로 거절된다 — 막는다.
    planned = reassign_plan(
        client, admin, source.slug, target.slug, ["members", "view_restrictions"]
    )
    assert planned["result"]["ok"] is False
    assert any("이미 20개" in one for one in planned["result"]["errors"])
    refused = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert refused.status_code == 409, refused.text

    # 「열람 제한」 을 선택하지 않으면 막지 않는다 — 말만 한다.
    members_only = reassign_plan(client, admin, source.slug, target.slug, ["members"])
    assert members_only["result"]["ok"] is True
    assert members_only["result"]["warnings"]

    # 규칙이 가리키지 않는 부서의 통폐합은 예전 그대로 — 말할 것이 없다.
    untouched = reassign_plan(client, admin, target.slug, source.slug, ["members"])
    assert untouched["result"]["warnings"] == []
    assert "확인할 것" not in untouched["result"]["summary"]


def test_미리_본_뒤_넓어지는_범위가_바뀌면_적용하지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """계획의 「확인할 것」 도 사람이 읽고 누른 것이다 — 그 사이 받을 부서에 사람이 늘면 미리
    본 넓힘(「1명이 새로 봅니다」)과 다른 것을 적용하게 된다. 지문이 다르니 아무것도 안
    바꾼다."""
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    _person(client, db, source, "buyer")
    _person(client, db, target, "receiver")
    part = _part(client, admin)
    rule = _rule(
        client, admin, type_slug=part, kind="field", key="price", workspaces=[source.slug]
    )
    planned = reassign_plan(client, admin, source.slug, target.slug, ["view_restrictions"])
    assert "1명이 새로" in planned["result"]["warnings"][0]

    _person(client, db, target, "newcomer")
    started = client.post(f"/api/jobs/{planned['id']}/apply", headers=admin.headers)
    assert started.status_code == 202, started.text
    failed = finish_job(client, admin, started.json())
    assert failed["status"] == "failed" and "JOBS-0020" in failed["error"]
    assert [one["slug"] for one in _rules(client, admin, part)[rule["id"]]["workspaces"]] == [
        source.slug
    ]
