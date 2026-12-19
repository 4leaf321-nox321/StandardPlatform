"""부서 통폐합과 남긴 결과의 열람 범위(ADR 0119 보강 — 2026-12-19 점검).

남긴 결과는 남길 때 보이던 부서를 id 글자로 적고(`scope`), 그 부서를 지금 **모두** 가진
사람에게만 연다 — 남긴 사람도 예외가 없다(`kept.opens`). 통폐합이 원본의 멤버를 모두 옮기면 그
id 를 가진 사람이 아무도 없어, 남긴 사람을 포함해 시스템 관리자 말고는 아무도 못 열었다 —
「남긴 결과 보기」 는 가려진 수만 보였고, 열면 403 METRICS-0107 이었다. 부서별
열람(`VIEW_SCOPE=department`)에서만 생긴다.

여기서 보는 것: 멤버 · 객체를 함께 옮기면 원본 id 가 든 결과 **전부**(그 부서와 함께 쓰는
분석 · 개인 분석)의 범위가 받을 부서로 바뀌고(겹치면 하나로) 남긴 사람 · 받을 부서 사람이
여는지, 통폐합 기록 · 결과의 `followed`, 객체를 남기고 멤버만 옮기면 계속 가리는지, 객체가 없는
부서는 멤버만 옮겨도 바뀌는지(저장한 분석을 고르지 않아도), 앞선 통폐합으로 객체를 다른 부서에
넘겼으면 바꾸지 않는지(같은 부서로 넘겼으면 바꾸는지).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.modules.audit.models import AuditEntry
from app.modules.metrics.models import MetricAnalysisResult
from app.modules.ontology.models import ViewRestriction
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared import audit
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user
from tests.api.test_metric_saved_analyses import _code, _path, _save
from tests.api.test_metric_saved_follow import _planted, _results
from tests.api.test_ontology import _make_object, _make_type
from tests.api.test_workspace_reassign_job import reassign


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    """열람 제한 규칙은 설치 전체에 걸린다 — 이 파일의 규칙이 같은 작업자의 뒤 시험에 번지지
    않게 앞뒤로 비운다(남은 규칙 하나로 남긴 결과 시험이 시험 차례에 따라 떨어졌다,
    2026-12-20)."""
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _team(db: Session, name: str) -> Workspace:
    """부서 하나 — **DB 에 바로.** 화면(API)으로 만들면 만든 시스템 관리자가 그 부서의 관리자로
    들어간다(이 시험은 원본에 남는 멤버가 있나를 본다)."""
    row = Workspace(slug=f"ws-{uuid.uuid4().hex[:8]}", name=name)
    db.add(row)
    db.commit()
    return row


def _person(
    client: TestClient,
    db: Session,
    team: Workspace,
    label: str,
    *,
    also: Workspace | None = None,
) -> Signed:
    """그 부서의 관리자 한 명(그 부서 소유로 객체를 만든다). `also` 를 주면 그 부서에도
    멤버로 든다."""
    user = _make_user(db, team, label=label, is_system_admin=False, role="manager")
    if also is not None:
        db.add(WorkspaceMember(workspace_id=also.id, user_id=user.id, role="member"))
        db.commit()
    return Signed(email=user.email, token=_login(client, user.email), workspace=team.slug)


def _keep(client: TestClient, who: Signed, slug: str, saved_id: str, note: str) -> str:
    kept = client.post(
        f"{_path(slug)}/{saved_id}/results", json={"note": note}, headers=who.headers
    )
    assert kept.status_code == 201, kept.text
    return str(kept.json()["id"])


def _open(client: TestClient, who: Signed, slug: str, saved_id: str, kept_id: str) -> Any:
    return client.get(f"{_path(slug)}/{saved_id}/results/{kept_id}", headers=who.headers)


def _scope(kept_id: str) -> list[str] | None:
    with SessionLocal() as check:
        row = check.get(MetricAnalysisResult, uuid.UUID(kept_id))
        assert row is not None
        return row.scope


def _shared(client: TestClient, admin: Signed, slug: str, team: Workspace) -> str:
    made = _save(
        client,
        admin,
        slug,
        "control",
        {"window": "6"},
        name="팀 관리도",
        workspace_slug=team.slug,
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _personal(client: TestClient, who: Signed, slug: str) -> str:
    made = _save(client, who, slug, "changes", {}, name=f"내 변화점 {uuid.uuid4().hex[:4]}")
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def test_멤버와_객체를_함께_옮기면_남긴_결과의_범위가_받을_부서로_바뀌어_남긴_사람이_계속_연다(
    client: TestClient, admin: Signed, db: Session, department_scope: None
) -> None:
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    keeper = _person(client, db, source, "keeper")
    both = _person(client, db, source, "both", also=target)
    receiver = _person(client, db, target, "receiver")
    _make_object(client, keeper, _make_type(client, admin, label="부품"), label=f"부품{tag}")

    shared = _shared(client, admin, slug, source)
    kept = _keep(client, keeper, slug, shared, "11월 대책 회의")
    assert _scope(kept) == [str(source.id)]
    # 개인 분석에 남긴 것도 같은 범위를 적는다 — 두 부서를 다 보던 사람이면 둘 다.
    personal = _personal(client, both, slug)
    mine = _keep(client, both, slug, personal, "내가 본 것")
    assert _scope(mine) == sorted([str(source.id), str(target.id)])

    done = reassign(
        client, admin, source.slug, target.slug, ["members", "objects", "saved_analyses"]
    )
    assert done["moved"]["members"] == 2 and done["moved"]["objects"] == 1
    assert done["followed"] == {"kept_results": 2}

    # 남긴 사람(이제 받을 부서의 멤버)이 계속 연다 — 고치기 전에는 403 METRICS-0107.
    opened = _open(client, keeper, slug, shared, kept)
    assert opened.status_code == 200, opened.text
    listed = _results(client, keeper, slug, shared)
    assert listed["hidden"] == 0 and [one["id"] for one in listed["items"]] == [kept]
    # 받을 부서의 사람도 연다 — 그 수를 이룬 객체가 이제 받을 부서 것이다.
    assert _open(client, receiver, slug, shared, kept).status_code == 200
    assert _scope(kept) == [str(target.id)]
    # 겹치면 하나로.
    assert _scope(mine) == [str(target.id)]
    assert _open(client, both, slug, personal, mine).status_code == 200

    # 통폐합 기록에 함께 남는다 — 「왜 받을 부서 사람이 그 결과를 여나」 를 답한다.
    entry = db.scalars(
        select(AuditEntry)
        .where(
            AuditEntry.action == audit.WORKSPACE_REASSIGNED,
            AuditEntry.target_id == source.id,
        )
        .order_by(AuditEntry.created_at.desc())
    ).first()
    assert entry is not None
    assert entry.changes["followed"] == {"kept_results": 2}


def test_객체를_남기고_멤버만_옮기면_남긴_결과는_계속_가린다(
    client: TestClient, admin: Signed, db: Session, department_scope: None
) -> None:
    """그 수를 이룬 객체가 아직 원본 부서에 있다 — 받을 부서 사람은 그 객체를 못 보므로 범위를
    바꾸면 못 볼 부서의 수가 샌다. 시스템 관리자는 연다(결과는 그대로 있다)."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    keeper = _person(client, db, source, "keeper")
    _make_object(client, keeper, _make_type(client, admin, label="부품"), label=f"부품{tag}")
    shared = _shared(client, admin, slug, source)
    kept = _keep(client, keeper, slug, shared, "멤버만")

    done = reassign(client, admin, source.slug, target.slug, ["members", "saved_analyses"])
    assert done["followed"] == {}
    assert _scope(kept) == [str(source.id)]
    hidden = _open(client, keeper, slug, shared, kept)
    assert _code(hidden, 403) == code("METRICS", 107)
    assert _open(client, admin, slug, shared, kept).status_code == 200


def test_객체가_없는_부서는_멤버만_옮겨도_범위가_바뀐다_저장한_분석을_고르지_않아도(
    client: TestClient, admin: Signed, db: Session, department_scope: None
) -> None:
    """지표만 보는 부서 — 남길 때 그 부서 몫의 객체가 없었으니 받을 부서로 바꿔도 새는 수가
    없다. 그 부서의 저장한 분석에 딸린 것만이 아니라 원본 id 가 든 결과 전부다(개인 분석)."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"기획팀{tag}")
    target = _team(db, f"전략팀{tag}")
    keeper = _person(client, db, source, "keeper")
    personal = _personal(client, keeper, slug)
    kept = _keep(client, keeper, slug, personal, "지표만 보는 부서")

    done = reassign(client, admin, source.slug, target.slug, ["members"])
    assert done["followed"] == {"kept_results": 1}
    assert _scope(kept) == [str(target.id)]
    assert _open(client, keeper, slug, personal, kept).status_code == 200


def test_앞선_통폐합으로_객체를_다른_부서에_넘겼으면_범위를_바꾸지_않는다(
    client: TestClient, admin: Signed, db: Session, department_scope: None
) -> None:
    """객체를 먼저 다른 부서(C)로, 멤버는 나중에 받을 부서(B)로 — 그 수를 이룬 객체는 C 에
    있다. B 로 바꾸면 B 사람이 C 의 수를 연다. 같은 부서로 나눠 옮겼으면 바꾼다."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")

    source = _team(db, f"구매팀{tag}")
    elsewhere = _team(db, f"품질팀{tag}")
    target = _team(db, f"조달팀{tag}")
    keeper = _person(client, db, source, "keeper")
    _make_object(client, keeper, part, label=f"부품{tag}")
    personal = _personal(client, keeper, slug)
    kept = _keep(client, keeper, slug, personal, "나눠 옮기기 전")

    first = reassign(client, admin, source.slug, elsewhere.slug, ["objects"])
    assert first["followed"] == {}, "멤버가 남아 있다 — 그 사람들이 계속 연다"
    assert _open(client, keeper, slug, personal, kept).status_code == 200
    second = reassign(client, admin, source.slug, target.slug, ["members"])
    assert second["followed"] == {}
    assert _scope(kept) == [str(source.id)]
    assert _code(_open(client, keeper, slug, personal, kept), 403) == code("METRICS", 107)

    # 같은 받을 부서로 나눠 옮겼으면(객체 먼저, 멤버 나중) 바꾼다.
    again = _team(db, f"자재팀{tag}")
    merged = _team(db, f"구매본부{tag}")
    other = _person(client, db, again, "other")
    _make_object(client, other, part, label=f"자재{tag}")
    theirs = _personal(client, other, slug)
    kept_again = _keep(client, other, slug, theirs, "같은 부서로 나눠")
    assert reassign(client, admin, again.slug, merged.slug, ["objects"])["followed"] == {}
    late = reassign(client, admin, again.slug, merged.slug, ["members"])
    assert late["followed"] == {"kept_results": 1}
    assert _scope(kept_again) == [str(merged.id)]
    assert _open(client, other, slug, theirs, kept_again).status_code == 200


def test_객체를_가리는_열람_제한이_걸린_남긴_사람도_통폐합_뒤에_계속_연다(
    client: TestClient, admin: Signed, db: Session, department_scope: None
) -> None:
    """객체를 가리는 규칙이 하나라도 걸린 사람은 남길 때의 소속(`view_limits.mine`)도 적힌다 —
    통폐합이 범위만 바꾸고 소속은 그대로 두어, 옮겨 간 남긴 사람이 자기 결과를 못 열었다(403
    METRICS-0107). 앞선 시험이 남긴 규칙이 있을 때만 떨어져 시험 차례에 따라 갈렸다
    (2026-12-20) — 여기서는 규칙을 스스로 둔다."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    source = _team(db, f"구매팀{tag}")
    target = _team(db, f"조달팀{tag}")
    far = _team(db, f"인사팀{tag}")
    keeper = _person(client, db, source, "keeper")
    receiver = _person(client, db, target, "receiver")
    _make_object(client, keeper, _make_type(client, admin, label="부품"), label=f"부품{tag}")
    # 두 사람 모두에게 걸리는, 객체를 가리는 규칙 — 다른 타입의 「타입 전부」.
    secret = _make_type(client, admin, label="인사평가")
    rule = client.post(
        "/api/ontology/view-restrictions",
        json={"type_slug": secret, "kind": "type", "workspaces": [far.slug]},
        headers=admin.headers,
    )
    assert rule.status_code == 201, rule.text

    shared = _shared(client, admin, slug, source)
    kept = _keep(client, keeper, slug, shared, "11월 대책 회의")
    with SessionLocal() as check:
        row = check.get(MetricAnalysisResult, uuid.UUID(kept))
        assert row is not None and isinstance(row.view_limits, dict)
        assert row.view_limits["mine"] == [str(source.id)]

    done = reassign(
        client, admin, source.slug, target.slug, ["members", "objects", "saved_analyses"]
    )
    assert done["followed"] == {"kept_results": 1}

    opened = _open(client, keeper, slug, shared, kept)
    assert opened.status_code == 200, opened.text
    assert _open(client, receiver, slug, shared, kept).status_code == 200
    with SessionLocal() as check:
        row = check.get(MetricAnalysisResult, uuid.UUID(kept))
        assert row is not None and isinstance(row.view_limits, dict)
        assert row.scope == [str(target.id)]
        assert row.view_limits["mine"] == [str(target.id)]
        # 그 밖의 기록(가린 타입)은 그대로다.
        assert row.view_limits["types"]
