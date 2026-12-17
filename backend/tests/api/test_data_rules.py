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
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.modules.jobs.models import Job
from app.modules.rules import check, services
from app.modules.rules.models import DataRule, DataRuleRun
from app.modules.workspaces.models import Workspace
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
from tests.api.test_ontology import _make_object, _make_property, _make_type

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
