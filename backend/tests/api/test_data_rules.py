"""데이터 규칙(ADR 0120) — 「이 조건에 맞는 객체가 있으면 안 된다」 를 저장해 두고 밤마다 센다.

- 전사 규칙은 시스템 관리자, 부서 규칙은 그 부서 관리자가 만든다. 일반 구성원은 못 만든다.
- 첫 확인은 **기준선**이다 — 이미 있던 위반으로 알림이 쏟아지지 않는다. 그 뒤 새로 선 위반만
  받는 사람의 눈으로 다시 걸러 한 통에 묶어 알린다.
- AI(토큰)의 저장은 **미리 본 그 내용에만** 묶인다 — `confirm` 없이 보내면 저장하지 않고 미리
  보기를 돌려준다. 내용이 하나라도 다르면 거절.
- 칸이 사라져 조건이 못 서면 「깨짐」 으로 남고 만든 사람에게 한 번만 알린다.
- 오늘 기준 날짜(`today-30d`)는 규칙에서 받고 지표에서 거절한다.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import parse_qsl

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session
from starlette.datastructures import QueryParams

from app.database import SessionLocal
from app.modules.jobs import services as job_services
from app.modules.jobs.models import Job
from app.modules.objects import conditions
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ViewRestriction
from app.modules.rules import check, services
from app.modules.rules.models import DataRule, DataRuleHit, DataRuleRun
from app.modules.workspaces.models import Workspace
from app.shared import readguard
from app.shared.errors import AppError, code
from tests.api.conftest import (
    PASSWORD,
    Signed,
    _make_user,
    clock_settled,
    maintenance_counts,
    notifications_of,
    work_until,
)
from tests.api.test_interfaces import _add_common, _make_interface
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere
from tests.api.test_workspace_reassign_job import _space, reassign, reassign_plan

PATH = "/api/data-rules"
VIOLATION = "data_rule.violation"
BROKEN = "data_rule.broken"


@pytest.fixture
def tidy(db: Session) -> Iterator[None]:
    """규칙은 켜진 채 남으면 다른 시험의 밤 확인 · 초기화 계획에 끼어든다 — 시험이 만든 것만
    지운다. 돌리지 않은 확인 작업도 — 남으면 뒤 시험의 워커가 먼저 집는다."""
    before = set(db.scalars(select(DataRule.id)))
    jobs = set(db.scalars(select(Job.id).where(Job.kind == check.KIND)))
    yield
    db.rollback()
    made = set(db.scalars(select(DataRule.id))) - before
    if made:
        db.execute(delete(DataRule).where(DataRule.id.in_(made)))
    left = set(db.scalars(select(Job.id).where(Job.kind == check.KIND))) - jobs
    if left:
        db.execute(delete(Job).where(Job.id.in_(left)))
    db.commit()


def _parts(client: TestClient, admin: Signed) -> str:
    """부품 타입 — 단계 · 규격서 · 마감일."""
    slug = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, slug, key="stage", label="단계", data_type="text")
    _make_property(client, admin, slug, key="spec_doc", label="규격서", data_type="text")
    _make_property(client, admin, slug, key="due", label="마감일", data_type="date")
    return slug


def _rule_body(slug: str, who: Signed | None, **kw: Any) -> dict[str, Any]:
    return {
        "type_slug": slug,
        "name": kw.pop("name", "양산인데 규격서 없음"),
        "conditions": kw.pop(
            "conditions",
            [
                {"field": "stage", "op": "eq", "value": "양산"},
                {"field": "spec_doc", "op": "empty"},
            ],
        ),
        "basis": kw.pop("basis", "품질 규정 4.2 — 양산 부품은 규격서가 있어야 한다"),
        "workspace_slug": who.workspace if who is not None else None,
        **kw,
    }


def _save(client: TestClient, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    made = client.post(PATH, json=body, headers=headers)
    assert made.status_code == 200, made.text
    saved = dict(made.json())
    assert saved["saved"] is True, saved
    return dict(saved["rule"])


def _checked(db: Session, rule_id: str) -> None:
    """그 규칙의 확인 작업을 이 프로세스에서 끝까지 돌린다."""
    db.expire_all()
    jobs = list(
        db.scalars(
            select(Job.id).where(
                Job.kind == check.KIND,
                Job.params["rule_id"].astext == rule_id,
                Job.status.in_(("queued", "running")),
            )
        )
    )
    assert jobs, "확인 작업이 들어가 있어야 한다"
    for one in jobs:
        # 이 PC(WSL)의 시계가 뒤로 튀면 이번 확인이 앞 확인보다 이르게 찍혀 「마지막 확인」 이
        # 뒤바뀐다(2026-12-18 실측) — 앞 확인의 시각을 지난 뒤에 돌린다.
        clock_settled(
            db.scalar(
                select(
                    func.max(func.greatest(DataRuleRun.started_at, DataRuleRun.finished_at))
                )
            )
        )
        work_until(db, one)


def _check_now(client: TestClient, who: Signed, db: Session, rule_id: str) -> None:
    got = client.post(f"{PATH}/{rule_id}/check", headers=who.headers)
    assert got.status_code == 202, got.text
    _checked(db, rule_id)


def _token(client: TestClient, who: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"rules-{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


# --- 저장 · 권한 --------------------------------------------------------------------------


def test_부서_관리자가_미리_보고_저장하면_첫_확인은_기준선이고_새_위반만_알린다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _make_object(
        client, admin, slug, label="너트", properties={"stage": "양산", "spec_doc": "S-1"}
    )
    _make_object(client, admin, slug, label="와셔", properties={"stage": "개발"})

    # 일반 구성원은 못 만들고, 부서 관리자는 전사 규칙을 못 만든다.
    denied = client.post(PATH, json=_rule_body(slug, member), headers=member.headers)
    assert denied.status_code == 403, denied.text
    company = client.post(PATH, json=_rule_body(slug, None), headers=manager.headers)
    assert company.status_code == 403, company.text

    seen = client.post(
        f"{PATH}/preview", json=_rule_body(slug, manager), headers=manager.headers
    )
    assert seen.status_code == 200, seen.text
    preview = seen.json()
    assert preview["matching"] == 1 and preview["total_objects"] == 3
    assert [one["label"] for one in preview["sample"]] == ["볼트"]
    assert preview["summary"] == "단계 = 양산 · 규격서 = ∅"
    assert preview["scope"].endswith("부서가 가진 객체")
    assert preview["list_url"].startswith(f"/o/{slug}?")

    rule = _save(client, manager.headers, _rule_body(slug, manager))
    assert rule["via"] == "screen" and rule["watching"] is True and rule["can_edit"] is True
    assert rule["violations"] is None, "확인 전에는 수가 없다"
    _checked(db, rule["id"])

    detail = client.get(f"{PATH}/{rule['id']}", headers=manager.headers).json()
    assert detail["violations"] == 1
    assert [one["label"] for one in detail["objects"]] == ["볼트"]
    first = detail["runs"][0]
    assert first["state"] == "ok" and first["baseline"] is True and first["new"] is None
    assert notifications_of(client, manager, VIOLATION) == [], "기준선은 알리지 않는다"

    # 새로 선 위반 — 다음 확인이 그것만 알린다.
    late = _make_object(client, admin, slug, label="핀", properties={"stage": "양산"})
    _check_now(client, manager, db, rule["id"])
    sent = notifications_of(client, manager, VIOLATION)
    assert len(sent) == 1, sent
    assert "양산인데 규격서 없음" in sent[0]["title"]
    assert "1건(모두 2건)" in sent[0]["body"]
    assert maintenance_counts(client, manager).get("data_rules") == 2
    assert maintenance_counts(client, member).get("data_rules") is None, (
        "고칠 수 없는 사람의 홈에는 올리지 않는다"
    )

    on_object = client.get(f"{PATH}/objects/{late['id']}", headers=member.headers)
    assert on_object.status_code == 200, on_object.text
    assert [one["name"] for one in on_object.json()] == ["양산인데 규격서 없음"]

    # 고치면 다음 확인에서 빠진다 — 알림은 없다.
    fixed = client.patch(
        f"/api/objects/{slug}/{late['id']}",
        json={"properties": {"spec_doc": "S-9"}},
        headers=admin.headers,
    )
    assert fixed.status_code == 200, fixed.text
    _check_now(client, manager, db, rule["id"])
    assert client.get(f"{PATH}/objects/{late['id']}", headers=member.headers).json() == []
    last = client.get(f"{PATH}/{rule['id']}", headers=manager.headers).json()["runs"][0]
    assert last["total"] == 1 and last["new"] == 0 and last["gone"] == 1
    assert len(notifications_of(client, manager, VIOLATION)) == 1

    # 일반 구성원은 보되 고치지 못한다.
    listed = client.get(PATH, params={"type_slug": slug}, headers=member.headers).json()
    assert listed["can_create"] is False
    assert [one["can_edit"] for one in listed["rules"]] == [False]
    patched = client.patch(
        f"{PATH}/{rule['id']}", json={"severity": "info"}, headers=member.headers
    )
    assert patched.status_code == 403, patched.text


def test_같은_범위에_같은_이름은_막고_조건을_바꾸면_다시_기준선부터(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    rule = _save(client, admin.headers, _rule_body(slug, None))
    again = client.post(PATH, json=_rule_body(slug, None), headers=admin.headers)
    assert again.status_code == 409, again.text

    only_excluded = _rule_body(
        slug,
        None,
        name="제외만",
        conditions=[{"field": "stage", "op": "eq", "value": "개발", "exclude": 1}],
    )
    refused = client.post(f"{PATH}/preview", json=only_excluded, headers=admin.headers)
    assert refused.status_code == 422 and "제외 조건만" in refused.json()["error"]["message"]
    unknown = _rule_body(
        slug, None, name="없는 칸", conditions=[{"field": "nope", "op": "empty"}]
    )
    assert client.post(f"{PATH}/preview", json=unknown, headers=admin.headers).status_code in (
        400,
        422,
    )

    _checked(db, rule["id"])
    changed = client.patch(
        f"{PATH}/{rule['id']}",
        json={"conditions": [{"field": "stage", "op": "eq", "value": "개발"}]},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text
    _checked(db, rule["id"])
    runs = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()["runs"]
    assert runs[0]["baseline"] is True and runs[0]["total"] == 0, "조건을 바꾸면 기준선부터"

    off = client.patch(
        f"{PATH}/{rule['id']}", json={"is_active": False}, headers=admin.headers
    )
    assert off.status_code == 200 and off.json()["violations"] is None
    assert client.post(f"{PATH}/{rule['id']}/check", headers=admin.headers).status_code == 409
    gone = client.delete(f"{PATH}/{rule['id']}", headers=admin.headers)
    assert gone.status_code == 204
    assert client.get(f"{PATH}/{rule['id']}", headers=admin.headers).status_code == 404


# --- AI 의 저장 ---------------------------------------------------------------------------


def test_AI_토큰은_미리_본_그_내용에만_저장한다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    token = _token(client, manager)
    body = _rule_body(slug, manager)

    asked = client.post(PATH, json=body, headers=token)
    assert asked.status_code == 200, asked.text
    first = asked.json()
    assert first["saved"] is False and first["rule"] is None
    assert "사람에게 보이고" in first["note"]
    confirm = first["preview"]["confirm"]
    listed = client.get(PATH, params={"type_slug": slug}, headers=manager.headers).json()
    assert listed["rules"] == [], "confirm 없이는 저장하지 않는다"

    bad = client.post(PATH, json={**body, "confirm": "모양-아님"}, headers=token)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == code("RULES", 5)
    other = client.post(
        PATH, json={**body, "name": "몰래 바꾼 이름", "confirm": confirm}, headers=token
    )
    assert other.status_code == 422 and other.json()["error"]["code"] == code("RULES", 7)
    # 남의 미리 보기 표시도 안 된다 — 사람이 서명에 들어 있다.
    admin_token = _token(client, admin)
    stolen = client.post(PATH, json={**body, "confirm": confirm}, headers=admin_token)
    assert stolen.status_code == 422 and stolen.json()["error"]["code"] == code("RULES", 7)

    rule = _save(client, token, {**body, "confirm": confirm})
    assert rule["via"] == "mcp"

    # 수정 · 삭제는 토큰이면 시스템 관리자만(AUTH-0109).
    patched = client.patch(f"{PATH}/{rule['id']}", json={"severity": "info"}, headers=token)
    assert patched.status_code == 403, patched.text
    assert client.delete(f"{PATH}/{rule['id']}", headers=token).status_code == 403


def test_미리_보기_표시는_24시간이_지나면_거절한다() -> None:
    user = cast(Any, SimpleNamespace(id=uuid.uuid4()))
    found = services.Draft(
        rule_type=cast(Any, SimpleNamespace(slug="part")),
        workspace=None,
        name="규칙",
        basis="",
        severity="warning",
        conditions=[{"field": "stage", "op": "empty", "value": ""}],
    )
    old = services.confirm_for(user, found, now=time.time() - services.CONFIRM_SECONDS - 5)
    with pytest.raises(AppError) as caught:
        services.check_confirm(user, found, old)
    assert caught.value.code == code("RULES", 6)
    services.check_confirm(user, found, services.confirm_for(user, found))


# --- 보는 사람의 눈 -----------------------------------------------------------------------


def test_다른_부서의_규칙은_부서로_좁힌_설치에서_보이지_않는다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    department_scope: None,
    tidy: None,
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, manager.headers, _rule_body(slug, manager))
    elsewhere = Workspace(slug=f"team-{uuid.uuid4().hex[:8]}", name="다른팀")
    db.add(elsewhere)
    db.commit()
    stranger = _make_user(
        db, elsewhere, label="stranger", is_system_admin=False, role="member"
    )
    login = client.post(
        "/api/auth/login", json={"email": stranger.email, "password": PASSWORD}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    listed = client.get(PATH, params={"type_slug": slug}, headers=headers).json()
    assert listed["rules"] == []
    assert client.get(f"{PATH}/{rule['id']}", headers=headers).status_code == 404
    mine = client.get(PATH, params={"type_slug": slug}, headers=manager.headers).json()
    assert [one["id"] for one in mine["rules"]] == [rule["id"]]


def _numbers(run: dict[str, Any]) -> tuple[Any, Any, Any]:
    return run["total"], run["new"], run["gone"]


def test_전부를_보지_않는_사람에게는_지난_확인의_수도_그_사람의_수다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    department_scope: None,
    tidy: None,
) -> None:
    """밤 확인의 수는 누구의 눈도 아닌 셈이다(못 보는 부서 · 객체까지 든다) — 그대로 보여도
    되는 사람은 전부를 보는 사람뿐이다(ADR 0120 §5 「수도 그 사람의 수다」). 전에는 자기 위반
    수 옆에 지난 확인의 전체 수가 「새 위반 N건」 · 확인 기록으로 나와,
    `runs[0].total - violations` 로 못 보는 객체를 셀 수 있었다."""
    slug = _parts(client, admin)
    far = _elsewhere(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _make_object(
        client, admin, slug, label="먼 볼트", properties={"stage": "양산"}, workspace_slug=far
    )
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 기준선 — 밤의 수 2
    _make_object(client, admin, slug, label="핀", properties={"stage": "양산"})
    for label in ("먼 핀", "먼 너트"):
        _make_object(
            client, admin, slug, label=label, properties={"stage": "양산"}, workspace_slug=far
        )
    _check_now(client, admin, db, rule["id"])  # 밤의 수 5, 새로 3

    full = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert full["violations"] == 5 and _numbers(full["last_run"]) == (5, 3, 0)
    assert _numbers(full["runs"][1]) == (2, None, 0) and full["trend"] == [2, 5]

    mine = client.get(f"{PATH}/{rule['id']}", headers=member.headers).json()
    assert mine["violations"] == 2 and mine["over"] is False and mine["trend"] == []
    assert _numbers(mine["last_run"]) == (2, 1, None), (
        "지난 확인도 그 사람의 수 — 풀림은 비운다"
    )
    assert mine["runs"][0] == mine["last_run"]
    # 지나간 확인의 위반은 남아 있지 않아 그 사람의 눈으로 다시 셀 수 없다 — 수를 싣지 않는다.
    assert _numbers(mine["runs"][1]) == (None, None, None)
    assert mine["runs"][1]["baseline"] is True and mine["runs"][1]["state"] == "ok"
    listed = client.get(PATH, params={"type_slug": slug}, headers=member.headers).json()
    assert [(one["violations"], _numbers(one["last_run"])) for one in listed["rules"]] == [
        (2, (2, 1, None))
    ]


def test_전부를_보지_않는_사람의_넘음도_그_사람의_수로_정한다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    department_scope: None,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """적어 둔 위반(`HITS_MAX`)을 넘었다는 표시(「N건 넘음」)도 그 사람의 수로 — 밤의 전체 수가
    넘었는지로 정하면 못 보는 객체가 든 수의 문턱을 알려 주고, 그 사람이 하나도 못 보는데
    「0건 넘음」 이 나왔다."""
    monkeypatch.setattr(services, "HITS_MAX", 2)
    slug = _parts(client, admin)
    far = _elsewhere(client, admin)
    made = {
        label: _make_object(
            client,
            admin,
            slug,
            label=label,
            properties={"stage": "양산"},
            workspace_slug=far if label.startswith("먼") else admin.workspace,
        )["id"]
        for label in ("볼트", "먼 볼트", "먼 핀")
    }

    def touched(order: list[str]) -> None:
        """최근 수정 순(적어 둘 차례)을 못 박는다 — 이 PC 의 시계가 뒤로 튀어도 같게."""
        for day, label in enumerate(order, start=1):
            db.execute(
                update(ObjectInstance)
                .where(ObjectInstance.id == uuid.UUID(made[label]))
                .values(updated_at=datetime(2026, 1, day, tzinfo=UTC))
            )
        db.commit()

    touched(["볼트", "먼 볼트", "먼 핀"])
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 밤의 수 3 — 적어 둔 것은 최근 둘(먼 핀 · 먼 볼트)

    full = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert (full["violations"], full["over"]) == (3, True)
    mine = client.get(f"{PATH}/{rule['id']}", headers=member.headers).json()
    assert (mine["violations"], mine["over"]) == (0, False)

    # 적어 둔 것을 그 사람이 다 보면 그 사람의 수로도 「그 이상」 이다.
    pin = _make_object(client, admin, slug, label="핀", properties={"stage": "양산"})
    made["핀"] = pin["id"]
    touched(["먼 볼트", "먼 핀", "볼트", "핀"])
    _check_now(client, admin, db, rule["id"])
    mine = client.get(f"{PATH}/{rule['id']}", headers=member.headers).json()
    assert (mine["violations"], mine["over"]) == (2, True)


def test_전부를_보지_않는_사람에게는_전체_수가_상한을_넘었는지를_싣지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    department_scope: None,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """밤의 전체 수가 적어 두는 상한(`HITS_MAX`)을 넘었는지는 그 사람이 못 보는 위반까지 든
    수의 문턱이다 — 그것에 따라 서는 것(「새로」 를 못 셈 · 넘었다가 내려온 확인의 기준선 · 그
    말)은 전부를 보지 않는 사람에게 싣지 않는다. 전에는 위반을 하나도 못 보는 구성원에게도 넘은
    확인은 새로가 null, 보통 확인은 0 이었고, 넘었다가 내려온 확인은 기준선 표시와 「…넘어 …」
    말이 그대로 나갔다(2026-12-19 검토) — 조건을 바꿔 가며 확인하면 걸음 너머의 값을 한 비트씩
    잰다."""
    monkeypatch.setattr(services, "HITS_MAX", 2)
    slug = _parts(client, admin)
    far = _elsewhere(client, admin)
    ids = [
        _make_object(
            client,
            admin,
            slug,
            label=f"먼 볼트 {n}",
            properties={"stage": "양산"},
            workspace_slug=far,
        )["id"]
        for n in range(3)
    ]
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 기준선 — 밤의 수 3(> 2)

    def both() -> tuple[dict[str, Any], dict[str, Any]]:
        """(구성원, 전부를 보는 사람)의 상세."""
        out = []
        for who in (member, admin):
            got = client.get(f"{PATH}/{rule['id']}", headers=who.headers)
            assert got.status_code == 200, got.text
            out.append(dict(got.json()))
        return out[0], out[1]

    _check_now(client, admin, db, rule["id"])  # 넘음이 이어진다
    over = both()
    for one in ids[:2]:
        _patch_object(client, admin, slug, one, properties={"stage": "개발"})
    _check_now(client, admin, db, rule["id"])  # 밤의 수 1 — 상한 아래로 내려온다
    crossing = both()
    _check_now(client, admin, db, rule["id"])  # 보통 확인
    normal = both()

    def last_of(one: dict[str, Any]) -> tuple[Any, ...]:
        last = one["last_run"]
        return (
            one["violations"],
            one["over"],
            *_numbers(last),
            last["baseline"],
            last["message"],
        )

    # 구성원은 하나도 못 본다 — 세 확인이 그 사람에게는 똑같다.
    assert [last_of(mine) for mine, _ in (over, crossing, normal)] == [
        (0, False, 0, 0, None, False, "")
    ] * 3
    # 확인 기록의 지나간 확인도 — 넘었다가 내려온 확인이 기준선 · 그 말로 서지 않는다.
    runs = normal[0]["runs"]
    assert [one["state"] for one in runs] == ["ok"] * 4
    assert [(one["baseline"], one["message"]) for one in runs[:3]] == [(False, "")] * 3
    assert runs[3]["baseline"] is True, "처음 확인(규칙 쪽 기준선)은 누구에게나 같다"

    # 전부를 보는 사람에게는 밤 결과 그대로다.
    assert _numbers(over[1]["last_run"]) == (3, None, None) and over[1]["over"] is True
    assert _numbers(crossing[1]["last_run"]) == (1, None, None)
    assert crossing[1]["last_run"]["baseline"] is False
    assert "기준선으로 다시 셉니다" in crossing[1]["last_run"]["message"]
    assert _numbers(normal[1]["last_run"]) == (1, 0, 0)


def test_한꺼번에_늘었다는_말도_받는_사람의_수로_정한다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    department_scope: None,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """「한꺼번에 늘었습니다」 는 새 위반이 지난 수 이상일 때 단다 — 그 지난 수도 받는 사람의
    수다. 밤의 지난 수(못 보는 부서 것까지 셈)와 견주면 그 말이 붙나로 못 보는 수의 문턱을
    알게 된다."""
    monkeypatch.setattr(check, "SURGE_MIN", 1)
    slug = _parts(client, admin)
    far = _elsewhere(client, admin)
    for label in ("먼 볼트", "먼 핀", "먼 너트"):
        _make_object(
            client, admin, slug, label=label, properties={"stage": "양산"}, workspace_slug=far
        )
    rule = _save(client, admin.headers, _rule_body(slug, None))
    assert client.put(f"{PATH}/{rule['id']}/watch", headers=member.headers).status_code == 204
    _checked(db, rule["id"])  # 기준선 — 밤의 수 3, 구성원의 수 0
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _check_now(client, admin, db, rule["id"])

    mine = notifications_of(client, member, VIOLATION)
    assert len(mine) == 1 and "1건(모두 1건)" in mine[0]["body"]
    assert "한꺼번에 늘었습니다" in mine[0]["body"], "구성원에게는 0 → 1 이다"
    full = notifications_of(client, admin, VIOLATION)
    assert len(full) == 1 and "1건(모두 4건)" in full[0]["body"]
    assert "한꺼번에 늘었습니다" not in full[0]["body"], "전부를 보는 사람에게는 3 → 4 다"


def test_한_규칙_확인_작업의_결과에는_밤의_새_위반_수를_싣지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    """저장 직후 · 「지금 확인」 작업은 그 규칙의 부서로 들어가 그 부서 구성원 모두가 결과를
    본다 — 밤의 새 위반 수(누구의 눈도 아닌 셈)를 실으면 자기 수와의 차이로 못 보는 것을 센다.
    알린 사람 수도 같다 — 전부를 보는 사람이 받았으면 「나는 못 보는 새 위반이 섰다」 가 된다.
    수는 규칙 화면이 보는 사람의 눈으로 낸다."""
    slug = _parts(client, admin)
    rule = _save(client, manager.headers, _rule_body(slug, manager))
    _checked(db, rule["id"])
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _check_now(client, manager, db, rule["id"])
    assert len(notifications_of(client, manager, VIOLATION)) == 1, "알림은 그대로 간다"
    results = list(
        db.scalars(
            select(Job.result).where(
                Job.kind == check.KIND, Job.params["rule_id"].astext == rule["id"]
            )
        )
    )
    assert len(results) == 2
    for result in results:
        assert result["rules"] == 1 and result["states"] == {"ok": 1}
        assert result["new"] is None and result["notified"] is None


def test_볼_수_없는_칸을_쓰는_규칙은_그_사람에게_없다(
    client: TestClient, admin: Signed, member: Signed, db: Session, tidy: None
) -> None:
    """칸 규칙(열람 제한)으로 단가를 못 보는 사람에게 「단가 > 100만」 규칙은 없다 — 목록에서
    빠지고 직접 물으면 404(ADR 0120 §5, 지표 · 상태 흐름과 같다). 전에는 수만 비운 채 이름 ·
    조건 값 · 지난 확인의 수가 나와, 가린 칸으로 센 집계(OBJECTS-0172 가 막는 것)를 대신해
    주었다. 걸음 너머의 가린 칸도 같다. 누구의 눈으로도 안 서는 깨진 규칙은 고칠 사람이 보도록
    남긴다."""
    slug = _parts(client, admin)
    _make_property(client, admin, slug, key="price", label="단가", data_type="number")
    product = _make_type(client, admin, label="제품")
    _make_property(
        client,
        admin,
        product,
        key="part",
        label="부품",
        data_type="object_ref",
        ref_type_slug=slug,
    )
    part = _make_object(
        client, admin, slug, label="볼트", properties={"stage": "양산", "price": 2_000_000}
    )
    _make_object(client, admin, product, label="펌프", properties={"part": part["id"]})
    pricey = _save(
        client,
        admin.headers,
        _rule_body(
            slug,
            None,
            name="단가 100만 초과",
            conditions=[{"field": "price", "op": "gt", "value": "1000000"}],
        ),
    )
    walked = _save(
        client,
        admin.headers,
        _rule_body(
            product,
            None,
            name="비싼 부품을 쓰는 제품",
            conditions=[{"field": "ref.part.price", "op": "gt", "value": "1000000"}],
        ),
    )
    plain = _save(client, admin.headers, _rule_body(slug, None))
    for one in (pricey, walked, plain):
        _checked(db, one["id"])

    limited = client.post(
        "/api/ontology/view-restrictions",
        json={
            "type_slug": slug,
            "kind": "field",
            "key": "price",
            "workspaces": [_elsewhere(client, admin)],
        },
        headers=admin.headers,
    )
    assert limited.status_code == 201, limited.text
    try:

        def names(who: Signed, type_slug: str) -> list[str]:
            got = client.get(PATH, params={"type_slug": type_slug}, headers=who.headers)
            assert got.status_code == 200, got.text
            return [one["name"] for one in got.json()["rules"]]

        assert names(member, slug) == ["양산인데 규격서 없음"]
        assert names(member, product) == []
        for one in (pricey, walked):
            assert client.get(f"{PATH}/{one['id']}", headers=member.headers).status_code == 404
            watched = client.put(f"{PATH}/{one['id']}/watch", headers=member.headers)
            assert watched.status_code == 404, watched.text
        # 목록은 이름 차례(DB 정렬)다 — CI 의 en_US 정렬은 한글 이름을 로컬(C.UTF-8)과
        # 다르게 세운다.
        assert sorted(names(admin, slug)) == ["단가 100만 초과", "양산인데 규격서 없음"]
        assert names(admin, product) == ["비싼 부품을 쓰는 제품"]

        # 깨진 규칙은 누구의 눈으로도 안 선다 — 숨기면 고칠 사람이 못 찾는다. 다만 깨졌어도
        # 가린 칸을 쓰면 그 사람에게 없다.
        for found, raw in (
            (plain, [{"field": "gone_field", "op": "empty", "value": ""}]),
            (
                pricey,
                [
                    {"field": "price", "op": "gt", "value": "1000000"},
                    {"field": "gone_field", "op": "empty", "value": ""},
                ],
            ),
        ):
            row = db.get(DataRule, uuid.UUID(found["id"]))
            assert row is not None
            row.conditions = raw
        db.commit()
        assert names(member, slug) == ["양산인데 규격서 없음"]
        detail = client.get(f"{PATH}/{plain['id']}", headers=member.headers)
        assert detail.status_code == 200 and detail.json()["violations"] is None
    finally:
        db.rollback()
        db.execute(
            delete(ViewRestriction).where(
                ViewRestriction.id == uuid.UUID(limited.json()["id"])
            )
        )
        db.commit()


def test_깨진_규칙도_걸음_끝의_가린_칸을_쓰면_그_사람에게_없다(
    client: TestClient, admin: Signed, member: Signed, db: Session, tidy: None
) -> None:
    """가린 칸은 조건의 주소로 본다 — 다른 조건 하나가 깨져(칸이 사라짐) 문장이 누구의 눈으로도
    안 서도, 걸음 끝의 가린 칸 조건(「부품 › 단가 > 100만」)이 이름 · 조건 값과 함께 나가면 안
    된다. 걸음의 상대가 인터페이스면 구현 타입 하나에서라도 가린 칸이다. 전에는 「밤의 눈으로는
    서는데 그 사람의 눈으로는 안 서는 것」 으로만 가려, 깨진 규칙은 그대로 나왔다(2026-12-19
    검토)."""
    part = _parts(client, admin)
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    product = _make_type(client, admin, label="제품")
    _make_property(
        client,
        admin,
        product,
        key="part",
        label="부품",
        data_type="object_ref",
        ref_type_slug=part,
    )
    # 설비(인터페이스)의 제조사 — 시험장비가 구현하고 작업지시가 가리킨다.
    iface = _make_interface(client, admin, label="설비")
    _add_common(
        client, admin, iface, key="maker", label="제조사", data_type="text"
    ).raise_for_status()
    tester = _make_type(client, admin, label="시험장비", interface_slugs=[iface])
    order = _make_type(client, admin, label="작업지시")
    _make_property(
        client,
        admin,
        order,
        key="equipment",
        label="사용 설비",
        data_type="object_ref",
        ref_type_slug=iface,
    )
    walked = _save(
        client,
        admin.headers,
        _rule_body(
            product,
            None,
            name="비싼 부품을 쓰는 제품",
            conditions=[{"field": "ref.part.price", "op": "gt", "value": "1000000"}],
        ),
    )
    made_by = _save(
        client,
        admin.headers,
        _rule_body(
            order,
            None,
            name="A사 설비를 쓰는 작업",
            conditions=[{"field": "ref.equipment.maker", "op": "eq", "value": "A사"}],
        ),
    )
    far = _elsewhere(client, admin)
    limits: list[uuid.UUID] = []
    for type_slug, key in ((part, "price"), (tester, "maker")):
        limited = client.post(
            "/api/ontology/view-restrictions",
            json={"type_slug": type_slug, "kind": "field", "key": key, "workspaces": [far]},
            headers=admin.headers,
        )
        assert limited.status_code == 201, limited.text
        limits.append(uuid.UUID(limited.json()["id"]))
    try:

        def names(who: Signed, type_slug: str) -> list[str]:
            got = client.get(PATH, params={"type_slug": type_slug}, headers=who.headers)
            assert got.status_code == 200, got.text
            return [one["name"] for one in got.json()["rules"]]

        assert names(member, product) == [] and names(member, order) == []
        # 다른 조건 하나가 깨진다 — 누구의 눈으로도 안 서도 가린 칸을 쓰면 그 사람에게 없다.
        for found in (walked, made_by):
            row = db.get(DataRule, uuid.UUID(found["id"]))
            assert row is not None
            row.conditions = [
                *row.conditions,
                {"field": "gone_field", "op": "empty", "value": ""},
            ]
        db.commit()
        assert names(member, product) == [] and names(member, order) == []
        for found in (walked, made_by):
            assert (
                client.get(f"{PATH}/{found['id']}", headers=member.headers).status_code == 404
            )
        # 고칠 사람에게는 그대로 — 깨진 것을 보고 고치거나 지운다.
        assert names(admin, product) == ["비싼 부품을 쓰는 제품"]
        assert names(admin, order) == ["A사 설비를 쓰는 작업"]
    finally:
        db.rollback()
        db.execute(delete(ViewRestriction).where(ViewRestriction.id.in_(limits)))
        db.commit()


# --- 목록에서 보기 --------------------------------------------------------------------------


def test_같은_칸_같은_연산의_조건이_둘이면_목록_주소에도_둘_다_싣는다() -> None:
    """주소를 dict 로 지으면 같은 키의 조건이 마지막 하나로 줄어, 「목록에서 보기」 가 규칙보다
    넓은 목록을 열었다."""
    raw = [
        {"field": "stage", "op": "ne", "value": "단종"},
        {"field": "stage", "op": "ne", "value": "폐기"},
        {"field": "spec_doc", "op": "empty", "value": ""},
    ]
    url = services.list_url(cast(Any, SimpleNamespace(slug="part")), raw)
    path, _, query = url.partition("?")
    assert path == "/o/part"
    assert parse_qsl(query, keep_blank_values=True) == [
        ("f.stage.ne", "단종"),
        ("f.stage.ne", "폐기"),
        ("f.spec_doc.empty", ""),
    ]
    # `parse` 의 역이다 — 다시 읽으면 같은 조건.
    assert conditions.parse(QueryParams(query)) == services.conds_of(raw)


def test_목록에서_보기는_규칙과_같은_목록을_연다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    for label, stage in (("단종 볼트", "단종"), ("폐기 볼트", "폐기"), ("양산 볼트", "양산")):
        _make_object(client, admin, slug, label=label, properties={"stage": stage})
    rule = _save(
        client,
        admin.headers,
        _rule_body(
            slug,
            None,
            name="살아 있는데 규격서 없음",
            conditions=[
                {"field": "stage", "op": "ne", "value": "단종"},
                {"field": "stage", "op": "ne", "value": "폐기"},
                {"field": "spec_doc", "op": "empty", "value": ""},
            ],
        ),
    )
    _checked(db, rule["id"])
    detail = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert [one["label"] for one in detail["objects"]] == ["양산 볼트"]
    _, _, query = detail["list_url"].partition("?")
    listed = client.get(f"/api/objects/{slug}?{query}", headers=admin.headers)
    assert listed.status_code == 200, listed.text
    assert [one["label"] for one in listed.json()["items"]] == ["양산 볼트"]


# --- 정의가 바뀔 때 -----------------------------------------------------------------------


def test_칸_키를_바꾸면_규칙의_조건도_따라가고_스키마에_실린다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))
    done = client.post(
        f"/api/ontology/types/{slug}/properties/spec_doc/rename-key",
        json={"to": "spec_file", "apply": True, "accept_core": True},
        headers=admin.headers,
    )
    assert done.status_code == 200, done.text
    assert "데이터 규칙(조건)" in done.text
    got = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert [one["field"] for one in got["conditions"]] == ["stage", "spec_file"]

    schema = client.get("/api/ontology/schema", headers=admin.headers).json()
    found = next(one for one in schema["types"] if one["slug"] == slug)
    assert [one["name"] for one in found["rules"]] == ["양산인데 규격서 없음"]
    assert found["rules"][0]["summary"] == "단계 = 양산 · 규격서 = ∅"

    # 타입 삭제 미리 보기가 함께 지워질 규칙을 말한다.
    plan = client.get(
        "/api/ontology/delete-plan",
        params={"kind": "type", "slug": slug},
        headers=admin.headers,
    )
    assert plan.status_code == 200, plan.text
    assert any("데이터 규칙 1개" in one for one in plan.json()["removes"])


def test_칸이_사라져_조건이_못_서면_깨짐으로_남고_한_번만_알린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, manager.headers, _rule_body(slug, manager))
    _checked(db, rule["id"])
    row = db.get(DataRule, uuid.UUID(rule["id"]))
    assert row is not None
    row.conditions = [{"field": "gone_field", "op": "empty", "value": ""}]
    db.commit()

    _check_now(client, manager, db, rule["id"])
    _check_now(client, manager, db, rule["id"])
    runs = client.get(f"{PATH}/{rule['id']}", headers=manager.headers).json()["runs"]
    assert [one["state"] for one in runs[:2]] == ["broken", "broken"]
    assert runs[0]["message"]
    assert len(notifications_of(client, manager, BROKEN)) == 1, "깨짐이 이어지는 동안은 한 번"


# --- 오늘 기준 날짜 -----------------------------------------------------------------------


def test_오늘_기준_날짜는_규칙에서_받고_지표에서_거절한다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="지난 것", properties={"due": "2020-01-01"})
    _make_object(client, admin, slug, label="먼 것", properties={"due": "2999-01-01"})
    body = _rule_body(
        slug,
        None,
        name="마감 지남",
        conditions=[{"field": "due", "op": "lt", "value": "today"}],
    )
    seen = client.post(f"{PATH}/preview", json=body, headers=admin.headers)
    assert seen.status_code == 200, seen.text
    assert [one["label"] for one in seen.json()["sample"]] == ["지난 것"]
    listed = client.get(
        f"/api/objects/{slug}", params={"f.due.lt": "today-1d"}, headers=admin.headers
    )
    assert listed.status_code == 200, listed.text

    metric = client.post(
        "/api/metrics",
        params={"recompute": False},
        json={
            "slug": f"m_{uuid.uuid4().hex[:8]}",
            "label": "지난 부품",
            "source_type_slug": slug,
            "spec": {
                "measure": "count",
                "time": {"address": "properties.due", "grain": "month"},
                "filters": [{"field": "due", "op": "gte", "value": "today-30d"}],
            },
        },
        headers=admin.headers,
    )
    assert metric.status_code == 422, metric.text
    assert "오늘 기준 날짜(today-30d)를 쓸 수 없습니다" in metric.json()["error"]["message"]


def test_넘치는_오늘_기준_날짜는_422_이고_저장된_규칙은_그_사람에게_없는_규칙이_된다(
    client: TestClient, admin: Signed, member: Signed, db: Session, tidy: None
) -> None:
    """2026-12-19 점검 F1 — 넉 자리 햇수(`today-2100y` · `today+7974y`)는 날짜로 적을 수 있는
    범위를 넘어 맨 ValueError 로 500 이었다. 받는 햇수는 200년까지(OBJECTS-71), 이미 저장된
    넘치는 규칙(2026년의 `today+7973y` 는 2027-01-01 부터 넘친다)은 정의 스키마 · 객체의 규칙
    조회에서 빠진다 — 그 사람에게 없는 규칙."""
    from sqlalchemy import update

    slug = _parts(client, admin)
    made = _make_object(client, admin, slug, label="지난 것", properties={"due": "2020-01-01"})
    far = _rule_body(
        slug,
        None,
        name="먼 마감",
        conditions=[{"field": "due", "op": "lt", "value": "today+7973y"}],
    )
    seen = client.post(f"{PATH}/preview", json=far, headers=admin.headers)
    assert seen.status_code == 422, seen.text
    assert seen.json()["error"]["code"] == code("OBJECTS", 71)
    for raw in ("today-2100y", "today+8000y"):
        listed = client.get(
            f"/api/objects/{slug}", params={"f.due.lt": raw}, headers=admin.headers
        )
        assert listed.status_code == 422, (raw, listed.text)

    near = _rule_body(
        slug,
        None,
        name="먼 마감",
        conditions=[{"field": "due", "op": "lt", "value": "today+1y"}],
    )
    rule = _save(client, admin.headers, near)
    db.execute(
        update(DataRule)
        .where(DataRule.id == uuid.UUID(rule["id"]))
        .values(conditions=[{"field": "due", "op": "lt", "value": "today+8000y"}])
    )
    db.commit()
    for who in (admin, member):
        schema = client.get("/api/ontology/schema", headers=who.headers)
        assert schema.status_code == 200, schema.text
        found = next(one for one in schema.json()["types"] if one["slug"] == slug)
        assert "먼 마감" not in [one["name"] for one in found["rules"]]
        on_object = client.get(f"{PATH}/objects/{made['id']}", headers=who.headers)
        assert on_object.status_code == 200, on_object.text


# --- 밤 확인 ------------------------------------------------------------------------------


def test_밤_확인은_창_안에서_한_번만_넣는다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    from app.config import get_settings

    slug = _parts(client, admin)
    _save(client, admin.headers, _rule_body(slug, None))
    db.execute(
        delete(Job).where(Job.kind == check.KIND, Job.params["reason"].astext == "timer")
    )
    db.commit()
    hour = get_settings().graph_calc_night_hour
    local = datetime.now().astimezone()
    inside = local.replace(hour=(hour + 1) % 24, minute=0, second=0, microsecond=0)
    outside = local.replace(hour=(hour + 12) % 24, minute=0, second=0, microsecond=0)
    try:
        assert check.schedule(db, outside.astimezone(UTC)) is None, "창 밖이면 넣지 않는다"
        assert check.schedule(db, inside.astimezone(UTC)) == check.KIND
        assert check.schedule(db, inside.astimezone(UTC)) is None, "들어 있으면 또 넣지 않는다"
    finally:
        db.rollback()
        db.execute(
            delete(Job).where(Job.kind == check.KIND, Job.params["reason"].astext == "timer")
        )
        db.commit()


def test_확인_기록은_규칙과_함께_지워진다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])
    rule_id = uuid.UUID(rule["id"])
    assert db.scalar(select(DataRuleRun.id).where(DataRuleRun.rule_id == rule_id))
    assert (
        client.delete(f"/api/ontology/types/{slug}", headers=admin.headers).status_code == 204
    )
    db.expire_all()
    assert db.get(DataRule, rule_id) is None
    assert db.scalar(select(DataRuleRun.id).where(DataRuleRun.rule_id == rule_id)) is None


def _only(monkeypatch: pytest.MonkeyPatch, ids: list[str]) -> None:
    """밤 확인이 이 시험의 규칙만 보게 — 시험 DB 는 스위트가 함께 쓴다."""
    mine = {uuid.UUID(one) for one in ids}
    every = check._active_rules
    monkeypatch.setattr(
        check, "_active_rules", lambda db: [one for one in every(db) if one.id in mine]
    )


def test_늘_시간을_넘기는_규칙이_쌓여도_나머지_규칙은_밤마다_확인한다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """밤 확인은 30분까지다. 늘 5분을 넘기는 규칙 여섯이 매일 밤 맨 앞에 서면 나머지 규칙은
    실행 기록도 없이 영영 확인되지 않았다 — 끝까지 센 때로만 줄을 세워, 끝까지 센 적이 없는
    규칙이 늘 가장 오래된 것이 됐다(2026-12-19 점검). 이제 지난 확인이 시간을 넘긴 규칙은
    나머지를 모두 확인한 뒤에 밤마다 모두 15분까지만 돌고, 차례가 오지 않은 규칙은 「이번 밤
    못 돎」 으로 적혀 다음 밤에 먼저 선다(ADR 0120 시험 계획 「30분이면 남은 규칙이 다음 밤에
    먼저」)."""
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    slow = [f"느린 규칙 {n}" for n in range(6)]
    plain = ["보통 규칙 0", "보통 규칙 1"]
    ids = {
        name: _save(client, admin.headers, _rule_body(slug, None, name=name))["id"]
        for name in [*slow, *plain]
    }
    for rule_id in ids.values():
        _checked(db, rule_id)  # 기준선 — 느린 것부터 차례로 끝까지 셌다
    _only(monkeypatch, list(ids.values()))

    clock = [0.0]
    stamp = [datetime.min.replace(tzinfo=UTC)]
    ran: list[str] = []
    real = check.check_one

    def timed(
        db: Session, rule: DataRule, reason: str, letters: check.Letters | None = None
    ) -> check.Outcome | None:
        """느린 규칙은 규칙 하나의 상한(5분)에 끊긴 것처럼 — 시간 넘음을 적고 5분이 지난다.
        시각은 앞으로만 가게 찍는다(이 PC 의 시계가 뒤로 튀어도 차례가 같게)."""
        ran.append(rule.name)
        if rule.name not in slow:
            clock[0] += 1
            return real(db, rule, reason, letters)
        clock[0] += check.CHECK_SECONDS + 1
        stamp[0] = max(datetime.now(UTC), stamp[0] + timedelta(milliseconds=1))
        db.add(
            DataRuleRun(
                rule_id=rule.id,
                reason=reason,
                state="time",
                message="5분 안에 끝나지 않았습니다",
                started_at=stamp[0],
                finished_at=stamp[0],
            )
        )
        db.commit()
        return check.Outcome(rule, None, "time")

    monkeypatch.setattr(check, "check_one", timed)

    def night() -> dict[str, Any]:
        ran.clear()
        clock_settled(
            db.scalar(
                select(
                    func.max(func.greatest(DataRuleRun.started_at, DataRuleRun.finished_at))
                )
            )
        )
        return check.run(db, {"reason": "timer"}, clock=lambda: clock[0])

    def last(name: str) -> dict[str, Any]:
        got = client.get(f"{PATH}/{ids[name]}", headers=admin.headers)
        assert got.status_code == 200, got.text
        return dict(got.json()["last_run"])

    # 첫 밤 — 모두 끝까지 센 적이 있어 먼저 센 느린 규칙이 앞에 서고, 30분을 다 쓴다.
    first = night()
    assert ran == slow and first["skipped"] == 2
    for name in plain:
        assert last(name)["state"] == "skipped", "차례가 오지 않은 밤도 적는다"
        assert "차례가 오지 않았습니다" in last(name)["message"]
    listed = client.get(PATH, params={"type_slug": slug}, headers=admin.headers).json()
    assert {one["name"]: one["violations"] for one in listed["rules"]}[plain[0]] == 1, (
        "수는 지난 확인의 것 그대로"
    )

    # 다음 밤 — 못 돈 규칙이 먼저, 시간을 넘긴 규칙은 그 뒤에 밤마다 모두 15분까지만.
    second = night()
    assert set(ran[:2]) == set(plain) and ran[2:] == slow[:3]
    assert second["skipped"] == 3
    assert [last(name)["state"] for name in [*plain, *slow]] == [
        *["ok"] * 2,
        *["time"] * 3,
        *["skipped"] * 3,
    ]
    assert "15분까지만" in last(slow[3])["message"]

    # 그다음 밤 — 시간을 넘기는 규칙끼리도 못 돈 것이 먼저.
    night()
    assert set(ran[:2]) == set(plain) and ran[2:] == slow[3:]


def test_못_돈_밤을_사이에_둔_깨짐은_다시_알리지_않는다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """「깨짐」 은 이어지는 동안 한 번만 알린다 — 사이에 「이번 밤 못 돎」(차례가 오지 않은
    밤)이 끼어도 이어진 것이다. 못 돈 밤은 시도가 아니다."""
    slug = _parts(client, admin)
    rule = _save(client, manager.headers, _rule_body(slug, manager))
    _checked(db, rule["id"])
    row = db.get(DataRule, uuid.UUID(rule["id"]))
    assert row is not None
    row.conditions = [{"field": "gone_field", "op": "empty", "value": ""}]
    db.commit()
    _check_now(client, manager, db, rule["id"])

    _only(monkeypatch, [rule["id"]])
    ticks = iter([0.0])  # 첫 시각 뒤로는 작업의 30분이 다 간 것으로
    done = check.run(
        db, {"reason": "timer"}, clock=lambda: next(ticks, check.JOB_SECONDS + 1.0)
    )
    assert done["rules"] == 0 and done["skipped"] == 1

    _check_now(client, manager, db, rule["id"])
    runs = client.get(f"{PATH}/{rule['id']}", headers=manager.headers).json()["runs"]
    assert [one["state"] for one in runs[:3]] == ["broken", "skipped", "broken"]
    assert len(notifications_of(client, manager, BROKEN)) == 1, "깨짐이 이어지는 동안은 한 번"


def test_넘었던_위반이_상한_아래로_줄면_옛_위반을_새_위반으로_알리지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """위반이 적어 두는 상한(`HITS_MAX`)을 넘으면 최근 수정된 것만 적어 둔다. 수가 그 아래로
    줄면 적어 두지 않았던 옛 위반이 이번에 처음 적히는데, 그것이 새로 선 것인지는 모른다 — 그
    확인은 기준선으로 다시 센다(알리지 않고 · 「새로」 를 세지 않고 · 처음 본 때를 오늘로 적지
    않는다). 전에는 위반을 정리해 수를 줄인 바로 뒤에 옛 위반이 「새 위반」 으로 알려졌다
    (2026-12-19 점검)."""
    monkeypatch.setattr(services, "HITS_MAX", 2)
    slug = _parts(client, admin)
    made = {
        label: _make_object(client, admin, slug, label=label, properties={"stage": "양산"})[
            "id"
        ]
        for label in ("오래된 볼트", "볼트", "핀")
    }
    for day, label in enumerate(made, start=1):
        # 최근 수정 순(적어 둘 차례)을 못 박는다 — 이 PC 의 시계가 뒤로 튀어도 같게.
        db.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == uuid.UUID(made[label]))
            .values(updated_at=datetime(2026, 1, day, tzinfo=UTC))
        )
    db.commit()
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 기준선 — 3건, 적어 둔 것은 최근 둘(볼트 · 핀)
    first = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert (first["violations"], first["over"]) == (3, True)
    assert {one["label"] for one in first["objects"]} == {"볼트", "핀"}

    # 핀을 고쳐 2건 — 상한 아래로 내려온다. 적어 두지 않았던 오래된 볼트가 처음 적힌다.
    _patch_object(client, admin, slug, made["핀"], properties={"spec_doc": "S-1"})
    _check_now(client, admin, db, rule["id"])
    assert notifications_of(client, admin, VIOLATION) == [], "옛 위반은 새 위반이 아니다"
    detail = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert (detail["violations"], detail["over"]) == (2, False)
    # 기준선 표시는 규칙 쪽의 것(처음 · 조건 수정 · …)만 — 이 기준선은 새로 · 풀림을 비우고
    # 말로 밝힌다(밤의 전체 수에 따라 서는 것이라).
    assert detail["last_run"]["baseline"] is False
    assert _numbers(detail["last_run"]) == (2, None, None)
    assert "기준선으로 다시 셉니다" in detail["last_run"]["message"]
    seen = {one["label"]: one["first_seen_at"] for one in detail["objects"]}
    assert datetime.fromisoformat(seen["오래된 볼트"]) == datetime.fromisoformat(
        first["last_run"]["started_at"]
    ), "처음 본 때는 지난 확인이다 — 오늘이 아니다"

    # 이제 다 적어 두었으니 새로 선 위반은 다시 알린다.
    _patch_object(client, admin, slug, made["볼트"], properties={"spec_doc": "S-2"})
    _make_object(client, admin, slug, label="너트", properties={"stage": "양산"})
    _check_now(client, admin, db, rule["id"])
    sent = notifications_of(client, admin, VIOLATION)
    assert len(sent) == 1 and "1건(모두 2건)" in sent[0]["body"], sent


def test_넘음이_이어지는_확인이_처음_적는_위반은_새로가_아니고_처음_본_때는_지난_확인이다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """위반이 상한(`HITS_MAX`)을 넘은 채로 이어지면 적어 둔 것은 최근 수정된 것뿐이다 — 적어
    두지 않았던 옛 위반이 (위반인 채로) 수정되어 이번에 처음 적혀도 새로 선 것인지 모른다.
    「새로」 · 풀림을 세지 않고(null) 알리지 않으며, 처음 본 때는 지난 확인이다 — 오늘로 적으면
    오래된 위반이 「새로」 로 읽힌다. 기준선은 아니다(아직 다 적어 두지 못했다)."""
    monkeypatch.setattr(services, "HITS_MAX", 2)
    slug = _parts(client, admin)
    made = {
        label: _make_object(client, admin, slug, label=label, properties={"stage": "양산"})[
            "id"
        ]
        for label in ("오래된 볼트", "볼트", "핀")
    }
    for day, label in enumerate(made, start=1):
        # 최근 수정 순(적어 둘 차례)을 못 박는다 — 이 PC 의 시계가 뒤로 튀어도 같게.
        db.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == uuid.UUID(made[label]))
            .values(updated_at=datetime(2026, 1, day, tzinfo=UTC))
        )
    db.commit()
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 기준선 — 3건, 적어 둔 것은 최근 둘(볼트 · 핀)
    first = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert {one["label"] for one in first["objects"]} == {"볼트", "핀"}

    # 오래된 볼트를 위반인 채로 수정한다 — 가장 최근이 되어 적어 둘 차례에 들고 볼트가
    # 밀려난다. 수는 그대로 3건이고 상한을 넘은 채다.
    _patch_object(client, admin, slug, made["오래된 볼트"], properties={"due": "2030-01-01"})
    _check_now(client, admin, db, rule["id"])
    assert notifications_of(client, admin, VIOLATION) == [], "옛 위반은 새 위반이 아니다"
    detail = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()
    assert (detail["violations"], detail["over"]) == (3, True)
    assert _numbers(detail["last_run"]) == (3, None, None)
    assert detail["last_run"]["baseline"] is False and detail["last_run"]["message"] == ""
    seen = {one["label"]: one["first_seen_at"] for one in detail["objects"]}
    assert set(seen) == {"오래된 볼트", "핀"}
    assert datetime.fromisoformat(seen["오래된 볼트"]) == datetime.fromisoformat(
        first["last_run"]["started_at"]
    ), "처음 본 때는 지난 확인이다 — 오늘이 아니다"


def test_상한에_끊긴_셈은_None_이고_트랜잭션은_이어진다(db: Session) -> None:
    """큰 타입(2천만 건)을 통째로 훑는 조건은 미리 보기의 60초를 넘을 수 있다(실측) — 끊겨도
    무엇을 저장하는지는 보여야 한다."""
    db.execute(text("SET LOCAL statement_timeout = 200"))
    assert services._within(db, lambda: db.execute(text("SELECT pg_sleep(3)"))) is None
    assert db.scalar(text("SELECT 1")) == 1
    db.rollback()


def test_다_세지_못한_미리_보기도_저장_표시와_까닭을_준다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch, tidy: None
) -> None:
    slug = _parts(client, admin)
    monkeypatch.setattr(services, "_within", lambda db, run: None)
    seen = client.post(f"{PATH}/preview", json=_rule_body(slug, None), headers=admin.headers)
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["matching"] is None and body["total_objects"] is None
    assert body["confirm"]
    assert any("다 세지 못했습니다" in one for one in body["notes"])


# --- 저장 때 경고(2단계) -------------------------------------------------------------------


def _create(client: TestClient, who: Signed, slug: str, **body: Any) -> dict[str, Any]:
    made = client.post(f"/api/objects/{slug}", json=body, headers=who.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _patch_object(
    client: TestClient, who: Signed, slug: str, object_id: str, **body: Any
) -> dict[str, Any]:
    done = client.patch(f"/api/objects/{slug}/{object_id}", json=body, headers=who.headers)
    assert done.status_code == 200, done.text
    return dict(done.json())


def test_저장하면_그_객체가_맞지_않는_규칙을_바로_알리고_막지_않는다(
    client: TestClient, admin: Signed, member: Signed, tidy: None
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))

    bolt = _create(client, admin, slug, label="볼트", properties={"stage": "양산"})
    assert [one["name"] for one in bolt["rule_warnings"]] == ["양산인데 규격서 없음"]
    warning = bolt["rule_warnings"][0]
    assert warning["rule_id"] == rule["id"] and warning["severity"] == "warning"
    assert warning["summary"] == "단계 = 양산 · 규격서 = ∅"
    assert warning["basis"].startswith("품질 규정 4.2")
    assert bolt["rule_warnings_note"] == ""
    # 막지 않는다 — 저장은 됐다.
    got = client.get(f"/api/objects/{slug}/{bolt['id']}", headers=admin.headers)
    assert got.status_code == 200, got.text
    nut = _create(
        client, admin, slug, label="너트", properties={"stage": "양산", "spec_doc": "S-1"}
    )
    assert nut["rule_warnings"] == []

    # 객체 상세의 위반도 지금 값이다 — 밤 확인 전에 서고, 처음 본 때는 아직 없다.
    banner = client.get(f"{PATH}/objects/{bolt['id']}", headers=member.headers).json()
    assert [(one["name"], one["checked_now"], one["first_seen_at"]) for one in banner] == [
        ("양산인데 규격서 없음", True, None)
    ]

    # 고치면 답에 경고가 없고 상세의 위반도 바로 빠진다.
    fixed = _patch_object(client, admin, slug, bolt["id"], properties={"spec_doc": "S-2"})
    assert fixed["rule_warnings"] == []
    assert client.get(f"{PATH}/objects/{bolt['id']}", headers=member.headers).json() == []
    # 고쳐서 어기게 되면 그 답이 알린다.
    broke = _patch_object(client, admin, slug, nut["id"], properties={"spec_doc": None})
    assert [one["rule_id"] for one in broke["rule_warnings"]] == [rule["id"]]

    # 다시 보낸 만들기(멱등 키)의 답도 지금 값으로 알린다.
    again = {"label": "와셔", "properties": {"stage": "양산"}}
    keyed = {**admin.headers, "Idempotency-Key": f"rule-{uuid.uuid4().hex[:8]}"}
    first = client.post(f"/api/objects/{slug}", json=again, headers=keyed)
    second = client.post(f"/api/objects/{slug}", json=again, headers=keyed)
    assert second.headers.get("Idempotent-Replayed") == "true", second.text
    assert first.json()["id"] == second.json()["id"]
    assert [one["name"] for one in second.json()["rule_warnings"]] == ["양산인데 규격서 없음"]

    # 꺼진 규칙은 알리지 않는다.
    off = client.patch(
        f"{PATH}/{rule['id']}", json={"is_active": False}, headers=admin.headers
    )
    assert off.status_code == 200, off.text
    pin = _create(client, admin, slug, label="핀", properties={"stage": "양산"})
    assert pin["rule_warnings"] == []
    assert client.get(f"{PATH}/objects/{pin['id']}", headers=member.headers).json() == []


def test_부서_규칙은_그_부서가_가진_객체를_저장할_때만_알린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, tidy: None
) -> None:
    slug = _parts(client, admin)
    _save(client, manager.headers, _rule_body(slug, manager))
    elsewhere = Workspace(slug=f"team-{uuid.uuid4().hex[:8]}", name="다른팀")
    db.add(elsewhere)
    db.commit()

    mine = _create(
        client,
        admin,
        slug,
        label="볼트",
        properties={"stage": "양산"},
        workspace_slug=manager.workspace,
    )
    assert [one["name"] for one in mine["rule_warnings"]] == ["양산인데 규격서 없음"]
    theirs = _create(
        client,
        admin,
        slug,
        label="볼트",
        properties={"stage": "양산"},
        workspace_slug=elsewhere.slug,
    )
    assert theirs["rule_warnings"] == [], "남의 부서 객체는 그 부서 규칙이 보지 않는다"


def test_시간_안에_못_본_규칙은_그_말을_싣고_상세는_지난_확인으로_갈음한다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))
    bolt = _create(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _checked(db, rule["id"])  # 기준선 — 밤 확인이 적은 위반

    monkeypatch.setattr(services, "_capped", lambda db, seconds, run: None)
    renamed = _patch_object(client, admin, slug, bolt["id"], label="볼트 M8")
    assert renamed["rule_warnings"] == []
    assert "데이터 규칙 1개는 0.5초 안에 보지 못했습니다" in renamed["rule_warnings_note"]

    banner = client.get(f"{PATH}/objects/{bolt['id']}", headers=admin.headers).json()
    assert [(one["name"], one["checked_now"]) for one in banner] == [
        ("양산인데 규격서 없음", False)
    ]
    assert banner[0]["first_seen_at"]


def test_좁힌_시간_상한은_끝나면_되돌린다(db: Session) -> None:
    """저장 응답의 나머지 질의가 0.5초 상한을 물려받지 않게."""
    before = db.scalar(text("SELECT current_setting('statement_timeout')"))
    assert services._capped(db, 0.05, lambda: db.execute(text("SELECT pg_sleep(1)"))) is None
    assert db.scalar(text("SELECT current_setting('statement_timeout')")) == before
    assert services._capped(db, 2.0, lambda: db.scalar(text("SELECT 1"))) == 1
    assert db.scalar(text("SELECT current_setting('statement_timeout')")) == before
    db.rollback()


def test_규칙을_걸어_보다_오류가_나도_저장의_답은_오류가_아니다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """저장은 경고보다 먼저 커밋한다 — 경고를 만들다 실패했다고 500 을 주면, 저장된 것을 다시
    보내 같은 객체가 둘이 된다. 규칙 하나의 오류는 그 규칙만, 전체의 오류는 경고만 빠진다."""
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))
    bolt = _create(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _checked(db, rule["id"])  # 기준선 — 밤 확인이 적은 위반

    def boom(*_: Any) -> bool:
        raise RuntimeError("규칙 질의가 깨졌다")

    monkeypatch.setattr(services, "_exists", boom)
    renamed = _patch_object(client, admin, slug, bolt["id"], label="볼트 M8")
    assert renamed["label"] == "볼트 M8"
    assert renamed["rule_warnings"] == []
    assert "데이터 규칙 1개는 확인하다 오류가 났습니다" in renamed["rule_warnings_note"]
    banner = client.get(f"{PATH}/objects/{bolt['id']}", headers=admin.headers).json()
    assert [(one["name"], one["checked_now"]) for one in banner] == [
        ("양산인데 규격서 없음", False)
    ]

    def broken(*_: Any) -> Any:
        raise RuntimeError("규칙을 못 읽었다")

    monkeypatch.setattr(services, "object_check", broken)
    nut = _create(client, admin, slug, label="너트", properties={"stage": "양산"})
    assert nut["rule_warnings"] == []
    assert nut["rule_warnings_note"].startswith("데이터 규칙을 확인하지 못했습니다")
    found = client.get(f"/api/objects/{slug}/{nut['id']}", headers=admin.headers)
    assert found.status_code == 200


# --- 끊긴 확인 · 도는 사이 바뀐 규칙 ---------------------------------------------------------


def _baselined(
    client: TestClient, admin: Signed, db: Session, slug: str, names: list[str]
) -> dict[str, str]:
    """이름마다 전사 규칙 하나 — 첫 확인(기준선)까지 돌린다."""
    ids = {
        name: _save(client, admin.headers, _rule_body(slug, None, name=name))["id"]
        for name in names
    }
    for rule_id in ids.values():
        _checked(db, rule_id)
    return ids


def _run_count(db: Session, rule_id: str) -> int:
    db.expire_all()
    return int(
        db.scalar(
            select(func.count())
            .select_from(DataRuleRun)
            .where(DataRuleRun.rule_id == uuid.UUID(rule_id))
        )
        or 0
    )


def _hit_count(db: Session, rule_id: str) -> int:
    db.expire_all()
    return int(
        db.scalar(
            select(func.count())
            .select_from(DataRuleHit)
            .where(DataRuleHit.rule_id == uuid.UUID(rule_id))
        )
        or 0
    )


def _settled(db: Session) -> None:
    """앞 확인의 시각을 지난 뒤에 — 이 PC 의 시계가 뒤로 튀어도 확인의 차례가 같게."""
    clock_settled(
        db.scalar(
            select(func.max(func.greatest(DataRuleRun.started_at, DataRuleRun.finished_at)))
        )
    )


def test_밤_확인이_도중에_끊겨도_끝난_규칙의_새_위반은_알린다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """새 위반 알림은 규칙마다 그 위반과 같은 트랜잭션에서 쓴다. 전에는 모든 규칙을 센 뒤에
    한꺼번에 보내, 취소 · 배포로 워커가 재시작되어 작업이 끊기면 이미 적은 새 위반이 다음
    확인에서 「아는 위반」 이 되어 영영 알리지 않았다(2026-12-19 점검). 다시 돈 작업은 남은
    규칙을 새 한 통으로 알린다."""
    slug = _parts(client, admin)
    names = ["규칙 가", "규칙 나"]
    ids = _baselined(client, admin, db, slug, names)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _only(monkeypatch, list(ids.values()))

    def cancel(step: str, done: int, total: int) -> None:
        """두 번째 규칙 앞에서 취소 — 워커의 진행 보고가 취소 요청을 보면 이렇게 던진다."""
        if 0 < done < total:
            raise job_services.Cancelled()

    _settled(db)
    with pytest.raises(job_services.Cancelled):
        check.run(db, {"reason": "timer"}, cancel)
    db.rollback()
    sent = notifications_of(client, admin, VIOLATION)
    assert len(sent) == 1, sent
    done = next(name for name in names if f"「{name}」" in sent[0]["body"])
    left = next(name for name in names if name != done)
    assert f"「{done}」 1건(모두 1건)" in sent[0]["body"]
    assert left not in sent[0]["body"], "끊긴 뒤의 규칙은 세지 않았다"

    # 다시 돈 작업(재시작이면 처음부터) — 알린 규칙은 아는 위반이고, 남은 규칙은 새 한 통으로.
    _settled(db)
    again = check.run(db, {"reason": "timer"})
    assert again["rules"] == 2 and again["notified"] == 1
    bodies = [one["body"] for one in notifications_of(client, admin, VIOLATION)]
    assert len(bodies) == 2, bodies
    assert sum(f"「{done}」" in one for one in bodies) == 1
    assert sum(f"「{left}」 1건(모두 1건)" in one for one in bodies) == 1


def test_밤_확인이_도는_사이_지우거나_비활성화한_규칙은_건너뛴다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """규칙은 돌기 직전에 다시 읽는다 — 목록은 작업을 시작할 때 읽은 것이다. 전에는 도는 사이
    지운 규칙의 차례에서 FK 로 작업 전체가 실패해 남은 규칙이 돌지 않았고, 비활성화한 규칙은
    (끌 때 위반을 지운다) 위반 전부를 「새 위반」 으로 알리고 꺼진 규칙에 위반을 다시 적었다
    (2026-12-19 점검)."""
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    ids = _baselined(client, admin, db, slug, ["지울 규칙", "끌 규칙", "남는 규칙"])
    _make_object(client, admin, slug, label="핀", properties={"stage": "양산"})
    _only(monkeypatch, list(ids.values()))

    def meanwhile(step: str, done: int, total: int) -> None:
        """작업이 규칙 목록을 읽은 뒤 · 첫 규칙을 세기 전에 사람이 지우고 끈다."""
        if done != 0:
            return
        gone = client.delete(f"{PATH}/{ids['지울 규칙']}", headers=admin.headers)
        assert gone.status_code == 204, gone.text
        off = client.patch(
            f"{PATH}/{ids['끌 규칙']}", json={"is_active": False}, headers=admin.headers
        )
        assert off.status_code == 200, off.text

    _settled(db)
    done = check.run(db, {"reason": "timer"}, meanwhile)
    assert done["rules"] == 1 and done["states"] == {"ok": 1} and done["notified"] == 1
    sent = notifications_of(client, admin, VIOLATION)
    assert len(sent) == 1 and "「남는 규칙」 1건(모두 2건)" in sent[0]["body"], sent
    assert "끌 규칙" not in sent[0]["body"]
    assert _hit_count(db, ids["끌 규칙"]) == 0, "꺼진 규칙에 위반을 다시 적지 않는다"
    assert _run_count(db, ids["끌 규칙"]) == 1, "기준선 한 번뿐"


def test_세는_사이_비활성화하거나_지운_규칙은_그_셈을_버린다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """센 뒤 적기 직전에 규칙을 잠가 다시 본다 — 세는 질의는 5분까지 걸린다. 그사이 비활성화한
    규칙은 (끌 때 위반을 지워) 위반 전부가 「새 위반」 으로 알려지고 꺼진 규칙에 위반이 다시
    적혔고, 지운 규칙은 FK 로 작업이 실패했다(2026-12-19 점검)."""
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])  # 기준선 — 1건
    real = services.materialized

    def during(change: Callable[[], None]) -> None:
        """다음 확인이 세는 사이(세는 질의를 만들 때) 한 번 `change` 를 커밋한다."""

        def counting(stmt: Any) -> Any:
            monkeypatch.setattr(services, "materialized", real)
            change()
            return real(stmt)

        monkeypatch.setattr(services, "materialized", counting)

    def switch(on: bool) -> None:
        got = client.patch(
            f"{PATH}/{rule['id']}", json={"is_active": on}, headers=admin.headers
        )
        assert got.status_code == 200, got.text

    runs = _run_count(db, rule["id"])
    during(lambda: switch(False))
    done = check.run(db, {"reason": "manual", "rule_id": rule["id"]})
    assert done["rules"] == 0
    assert notifications_of(client, admin, VIOLATION) == [], (
        "꺼진 규칙의 위반은 새 위반이 아니다"
    )
    assert _hit_count(db, rule["id"]) == 0 and _run_count(db, rule["id"]) == runs

    # 다시 활성화하면 기준선부터 — 그 뒤 세는 사이 지워도 작업은 실패하지 않는다.
    switch(True)
    _checked(db, rule["id"])

    def remove() -> None:
        gone = client.delete(f"{PATH}/{rule['id']}", headers=admin.headers)
        assert gone.status_code == 204, gone.text

    during(remove)
    done = check.run(db, {"reason": "manual", "rule_id": rule["id"]})
    assert done["rules"] == 0
    db.expire_all()
    assert db.get(DataRule, uuid.UUID(rule["id"])) is None


def test_작업_취소가_세는_질의를_끊으면_규칙의_실패로_적지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tidy: None,
) -> None:
    """취소가 도는 질의를 끊은 것(`stop_midway`)은 그 규칙의 시간 넘음 · 확인 실패가 아니다 —
    적지 않고 그대로 올려 보내 워커가 「취소됨」 으로 끝낸다. 전에는 규칙의 실패로 받아 서버
    로그에 「데이터 규칙 확인 실패」 를 남겼다."""
    slug = _parts(client, admin)
    rule = _save(client, admin.headers, _rule_body(slug, None))
    _checked(db, rule["id"])
    runs = _run_count(db, rule["id"])
    real = services.materialized
    with readguard.watching() as guard:

        def counting(stmt: Any) -> Any:
            guard.why = "cancel"  # 박동이 취소 요청을 보았다 — 다음 질의부터 보내지 않는다
            return real(stmt)

        monkeypatch.setattr(services, "materialized", counting)
        with pytest.raises(readguard.Stopped):
            check.run(db, {"reason": "manual", "rule_id": rule["id"]})
    db.rollback()
    assert _run_count(db, rule["id"]) == runs
    assert "데이터 규칙 확인 실패" not in caplog.text


# --- 겹친 확인 ---------------------------------------------------------------------------


def test_같은_규칙의_확인이_대기_중이면_더_넣지_않고_그_확인이_새_조건으로_센다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    """「지금 확인」 · 조건 수정은 같은 규칙의 확인이 아직 시작 전이면 더 넣지 않는다 — 그
    확인이 시작될 때의 조건으로 센다. 전에는 부를 때마다 넣어, 4~5분 걸리는 규칙에 다섯 번
    누르면 같은 확인 다섯이 하나뿐인 워커를 20분 넘게 묶었다(2026-12-19 점검). 도는 중인
    확인에는 기대지 않는다 — 이미 조건을 읽었다."""
    slug = _parts(client, admin)
    _make_object(client, admin, slug, label="볼트", properties={"stage": "양산"})
    _make_object(client, admin, slug, label="너트", properties={"stage": "개발"})
    rule = _save(client, admin.headers, _rule_body(slug, None))  # 저장 직후의 확인이 기다린다

    def waiting() -> list[uuid.UUID]:
        db.expire_all()
        return list(
            db.scalars(
                select(Job.id).where(
                    Job.kind == check.KIND,
                    Job.params["rule_id"].astext == rule["id"],
                    Job.status == "queued",
                )
            )
        )

    def detail() -> dict[str, Any]:
        got = client.get(f"{PATH}/{rule['id']}", headers=admin.headers)
        assert got.status_code == 200, got.text
        return dict(got.json())

    assert len(waiting()) == 1 and detail()["check_queued"] is True
    for _ in range(3):
        again = client.post(f"{PATH}/{rule['id']}/check", headers=admin.headers)
        assert again.status_code == 202, again.text
        assert again.json() == {"status": "queued", "already": True}
    wider = client.patch(
        f"{PATH}/{rule['id']}",
        json={"conditions": [{"field": "spec_doc", "op": "empty"}]},
        headers=admin.headers,
    )
    assert wider.status_code == 200, wider.text
    assert len(waiting()) == 1, "조건을 수정해도 대기 중인 그 확인이 센다"

    _checked(db, rule["id"])
    after = detail()
    assert after["check_queued"] is False
    assert after["violations"] == 2, "그 확인이 시작될 때의 조건(규격서 없음)으로 셌다"
    assert [one["baseline"] for one in after["runs"]] == [True]

    # 도는 중인 확인에는 기대지 않는다 — 새로 넣는다.
    first = client.post(f"{PATH}/{rule['id']}/check", headers=admin.headers)
    assert first.json() == {"status": "queued", "already": False}
    db.execute(update(Job).where(Job.id.in_(waiting())).values(status="running"))
    db.commit()
    assert detail()["check_queued"] is False
    second = client.post(f"{PATH}/{rule['id']}/check", headers=admin.headers)
    assert second.json() == {"status": "queued", "already": False}
    assert len(waiting()) == 1


# --- 부서 통폐합 -------------------------------------------------------------------------


def test_통폐합으로_옮겨_온_위반은_두_부서의_규칙_모두_새_위반으로_알리지_않는다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    """부서 규칙은 그 부서가 가진 객체만 센다 — 통폐합이 객체를 옮기면 받는 부서의 규칙은 옮겨
    온 객체의 오래된 위반을 처음 보고, 함께 옮긴 규칙은 받는 부서의 객체를 처음 본다. 그다음
    확인은 기준선이다(ADR 0120). 전에는 그 전부를 「새 위반 — 한꺼번에 늘었습니다」 로 알렸다
    (2026-12-19 점검)."""
    slug = _parts(client, admin)
    source = _space(client, admin, db, "없어지는 팀")
    target = _space(client, admin, db, "합쳐지는 팀")
    for label, where in (
        ("원본 볼트", source),
        ("원본 핀", source),
        ("대상 볼트", target),
        ("대상 핀", target),
        ("대상 너트", target),
    ):
        _make_object(
            client,
            admin,
            slug,
            label=label,
            properties={"stage": "양산"},
            workspace_slug=where.slug,
        )
    moved = _save(
        client,
        admin.headers,
        _rule_body(slug, None, name="원본 규칙", workspace_slug=source.slug),
    )
    kept = _save(
        client,
        admin.headers,
        _rule_body(slug, None, name="대상 규칙", workspace_slug=target.slug),
    )
    for rule in (moved, kept):
        _checked(db, rule["id"])  # 기준선 — 2건 · 3건

    done = reassign(client, admin, source.slug, target.slug, ["objects", "data_rules"])
    assert done["moved"] == {"objects": 2, "data_rules": 1}
    for rule in (moved, kept):
        _check_now(client, admin, db, rule["id"])
        last = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()["last_run"]
        assert (last["total"], last["baseline"], last["new"]) == (5, True, None), rule["name"]
    assert notifications_of(client, admin, VIOLATION) == [], (
        "옮겨 온 오래된 위반은 새 위반이 아니다"
    )

    # 그다음부터는 새로 선 위반만 다시 알린다.
    _make_object(
        client,
        admin,
        slug,
        label="새 볼트",
        properties={"stage": "양산"},
        workspace_slug=target.slug,
    )
    _check_now(client, admin, db, kept["id"])
    sent = notifications_of(client, admin, VIOLATION)
    assert len(sent) == 1 and "「대상 규칙」 1건(모두 6건)" in sent[0]["body"], sent


def test_통폐합으로_옮긴_규칙은_받는_부서의_객체를_기준선부터_센다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    """객체를 옮기지 않고 규칙만 옮겨도 — 옮긴 규칙은 받는 부서가 몇 해째 쌓은 위반을 처음
    본다."""
    slug = _parts(client, admin)
    source = _space(client, admin, db, "없어지는 팀")
    target = _space(client, admin, db, "합쳐지는 팀")
    for label in ("대상 볼트", "대상 핀"):
        _make_object(
            client,
            admin,
            slug,
            label=label,
            properties={"stage": "양산"},
            workspace_slug=target.slug,
        )
    rule = _save(client, admin.headers, _rule_body(slug, None, workspace_slug=source.slug))
    _checked(db, rule["id"])  # 기준선 — 원본 부서에는 0건

    done = reassign(client, admin, source.slug, target.slug, ["data_rules"])
    assert done["moved"] == {"data_rules": 1}
    _check_now(client, admin, db, rule["id"])
    last = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()["last_run"]
    assert (last["total"], last["baseline"], last["new"]) == (2, True, None)
    assert notifications_of(client, admin, VIOLATION) == []


def test_통폐합의_계획은_같은_이름의_규칙이_겹치면_경고하고_막지_않는다(
    client: TestClient, admin: Signed, db: Session, tidy: None
) -> None:
    """만들기 · 이름 수정은 같은 범위의 같은 이름을 막는데 통폐합은 그 검사를 지나지 않는다 —
    받는 부서에 같은 이름이 둘이 되는 것을 계획 · 결과에 경고로 싣는다(적용은 막지 않는다)."""
    slug = _parts(client, admin)
    source = _space(client, admin, db, "없어지는 팀")
    target = _space(client, admin, db, "합쳐지는 팀")
    for where in (source, target):
        _save(client, admin.headers, _rule_body(slug, None, workspace_slug=where.slug))
    _save(
        client,
        admin.headers,
        _rule_body(slug, None, name="겹치지 않는 규칙", workspace_slug=source.slug),
    )
    warned = [
        "데이터 규칙: 「양산인데 규격서 없음」(부품) — 받는 부서에 같은 이름의 규칙이 "
        "있어 같은 이름이 둘이 됩니다. 이동한 뒤 한쪽의 이름을 수정하세요."
    ]

    planned = reassign_plan(client, admin, source.slug, target.slug, ["data_rules"])["result"]
    assert planned["ok"] is True and planned["errors"] == []
    assert planned["warnings"] == warned
    done = reassign(client, admin, source.slug, target.slug, ["data_rules"])
    assert done["moved"] == {"data_rules": 2} and done["warnings"] == warned


def test_기준선을_세는_사이_통폐합이_객체를_옮기면_다음_확인도_기준선이다(
    client: TestClient,
    admin: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tidy: None,
) -> None:
    """기준선을 세는 질의(5분까지)가 도는 사이 통폐합이 끝나면 그 기준선은 옮기기 전의 객체로
    센 것이다. 규칙의 기준선 표시는 이미 서 있어 통폐합이 다시 세워도 바뀐 것으로 보이지 않는다
    — 그 확인은 표시를 그대로 두어 다음 확인도 기준선이다."""
    slug = _parts(client, admin)
    source = _space(client, admin, db, "없어지는 팀")
    target = _space(client, admin, db, "합쳐지는 팀")
    far = [
        uuid.UUID(
            _make_object(
                client,
                admin,
                slug,
                label=label,
                properties={"stage": "양산"},
                workspace_slug=source.slug,
            )["id"]
        )
        for label in ("원본 볼트", "원본 핀")
    ]
    rule = _save(client, admin.headers, _rule_body(slug, None, workspace_slug=target.slug))
    real = check._relock

    def merged(db: Session, rule_id: uuid.UUID) -> Any:
        """센 뒤 · 적기 전에 통폐합이 원본 부서의 객체를 옮기고 커밋한다."""
        monkeypatch.setattr(check, "_relock", real)
        with SessionLocal() as other:
            other.execute(
                update(ObjectInstance)
                .where(ObjectInstance.id.in_(far))
                .values(owner_workspace_id=target.id)
            )
            services.workspace_moved(other, source.id, target.id, {"objects": len(far)})
            other.commit()
        return real(db, rule_id)

    monkeypatch.setattr(check, "_relock", merged)
    _checked(db, rule["id"])  # 저장 직후의 확인 — 옮기기 전의 0건으로 센 기준선
    first = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()["last_run"]
    assert (first["total"], first["baseline"]) == (0, True)

    _check_now(client, admin, db, rule["id"])
    last = client.get(f"{PATH}/{rule['id']}", headers=admin.headers).json()["last_run"]
    assert (last["total"], last["baseline"], last["new"]) == (2, True, None)
    assert notifications_of(client, admin, VIOLATION) == []
