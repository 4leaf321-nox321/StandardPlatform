"""정의 · 지표의 「검증됨」 표시(ADR 0118).

- 시스템 관리자 · 부서 관리자가 화면에서 「뜻을 확인함」 — 그때의 지문 · 근거 · 사람이 남는다.
  토큰(AI · 스크립트)과 일반 구성원은 못 한다.
- 상태는 읽을 때 센다 — 이름 · 설명 · 칸 · 정의가 바뀌면 어느 길로 바꿨든 「검증 뒤
  바뀜」, 아이콘 · 차례만 바뀌면 그대로.
- 목록 · 스키마는 「검증 뒤 바뀜」 을 늘, 「미검증」 은 그 갈래에 검증이 하나라도 있을
  때만 싣는다.
- 바뀐 것은 확인할 수 있는 사람의 홈 「남은 일」 에, 정의 가져오기는 검증된 타입을
  건드리면 경고. 열람 제한에 가려진 타입 · 지표는 그 사람의 홈 · 목록에 안 든다.
- 검증은 화면이 읽은 뜻의 지문을 함께 보낸다 — 그 사이 뜻이 바뀌었으면 거절한다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, insert, select
from sqlalchemy.orm import Session

from app.database import engine
from app.modules.audit.models import AuditEntry
from app.modules.checks.models import DefinitionCheck
from app.modules.metrics.models import MetricDef
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.shared.errors import code
from tests.api.conftest import Signed, maintenance_counts
from tests.api.test_ontology import _make_property, _make_type
from tests.api.test_view_scope import _elsewhere

PATH = "/api/definition-checks"


@pytest.fixture
def clean(db: Session) -> Iterator[None]:
    """「미검증을 밝히나」 는 설치 전체의 검증 유무로 갈린다 — 시험 사이에 남기지 않는다."""
    db.query(DefinitionCheck).delete()
    db.commit()
    yield
    db.query(DefinitionCheck).delete()
    db.commit()


def _schema_type(client: TestClient, who: Signed, slug: str) -> dict[str, Any]:
    got = client.get("/api/ontology/schema", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(next(one for one in got.json()["types"] if one["slug"] == slug))


def _check(
    client: TestClient, who: Signed | dict[str, str], kind: str, slug: str, note: str
) -> Any:
    headers = who.headers if isinstance(who, Signed) else who
    return client.put(f"{PATH}/{kind}/{slug}", json={"note": note}, headers=headers)


def test_관리자가_뜻을_확인하면_남고_뜻이_바뀌면_저절로_바뀜이_된다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, clean: None
) -> None:
    slug = _make_type(client, admin, label="협력사", key_policy="optional")
    other = _make_type(client, admin, label="품목", key_policy="optional")
    _make_property(client, admin, slug, key="country", label="국가", data_type="text")
    assert _schema_type(client, admin, slug)["checked"] is None, "검증이 없으면 밝히지 않는다"

    before = maintenance_counts(client, manager).get("definition_checks", 0)
    done = _check(client, manager, "type", slug, "구매팀 협력사 관리 규정 3장과 대조")
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["state"] == "checked" and body["listed"] is True and body["can_check"] is True
    assert body["note"] == "구매팀 협력사 관리 규정 3장과 대조" and body["checked_by"]
    assert _schema_type(client, admin, slug)["checked"]["state"] == "checked"
    assert _schema_type(client, admin, other)["checked"]["state"] == "unchecked", (
        "검증이 하나라도 있으면 미검증도 밝힌다"
    )
    audit = db.scalars(
        select(AuditEntry)
        .where(AuditEntry.action == "definition.check")
        .order_by(AuditEntry.created_at.desc())
    ).first()
    assert audit is not None and audit.target_label == "타입 협력사"

    # 아이콘 · 차례는 뜻이 아니다.
    moved = client.patch(
        f"/api/ontology/types/{slug}",
        json={"icon": "truck", "sort_order": 7},
        headers=admin.headers,
    )
    assert moved.status_code == 200, moved.text
    assert (
        client.get(f"{PATH}/type/{slug}", headers=admin.headers).json()["state"] == "checked"
    )

    # 칸의 도움말이 바뀌면 — 화면이든 가져오기든 — 검증 뒤 바뀜.
    unit = client.patch(
        f"/api/ontology/types/{slug}/properties/country",
        json={
            "key": "country",
            "label": "국가",
            "data_type": "text",
            "help": "본사 소재 국가(ISO 두 글자)",
        },
        headers=admin.headers,
    )
    assert unit.status_code == 200, unit.text
    view = client.get(f"{PATH}/type/{slug}", headers=admin.headers).json()
    assert view["state"] == "changed" and view["note"].startswith("구매팀")
    assert _schema_type(client, admin, slug)["checked"]["state"] == "changed"
    assert maintenance_counts(client, manager).get("definition_checks", 0) == before + 1
    changed = client.get(f"{PATH}/changed", headers=manager.headers).json()
    assert {"kind": "type", "slug": slug, "label": "협력사", "link": f"/o/{slug}"} in changed

    # 다시 확인하면 지금 것이 확인된 뜻 — 홈에서도 빠진다.
    again = _check(client, manager, "type", slug, "ISO 두 글자 확인")
    assert again.json()["state"] == "checked"
    assert maintenance_counts(client, manager).get("definition_checks", 0) == before

    gone = client.delete(f"{PATH}/type/{slug}", headers=manager.headers)
    assert gone.status_code == 204, gone.text
    assert (
        client.get(f"{PATH}/type/{slug}", headers=admin.headers).json()["state"] == "unchecked"
    )
    assert db.scalars(
        select(AuditEntry).where(AuditEntry.action == "definition.uncheck")
    ).first()


def test_검증은_사람만_정의를_책임질_사람만(
    client: TestClient, admin: Signed, member: Signed, clean: None
) -> None:
    slug = _make_type(client, admin, label="설비", key_policy="optional")
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"check-{uuid.uuid4().hex[:8]}", "scopes": ["read", "ontology:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    token = {"Authorization": f"Bearer {made.json()['token']}"}
    by_token = _check(client, token, "type", slug, "AI 가 확인")
    assert by_token.status_code == 403 and "AUTH-0105" in by_token.text, by_token.text
    assert client.get(f"{PATH}/type/{slug}", headers=token).status_code == 200, "읽기는 된다"

    by_member = _check(client, member, "type", slug, "구성원이 확인")
    assert by_member.status_code == 403 and "CHECKS-0003" in by_member.text, by_member.text
    view = client.get(f"{PATH}/type/{slug}", headers=member.headers).json()
    assert (
        view["can_check"] is False and view["state"] == "unchecked" and view["listed"] is False
    )

    unknown = client.get(f"{PATH}/view/{slug}", headers=admin.headers)
    assert unknown.status_code == 404 and "CHECKS-0001" in unknown.text


def _metric(client: TestClient, admin: Signed, label: str) -> str:
    source = _make_type(
        client, admin, label=f"{label} 기록", key_policy="optional", usage="log"
    )
    _make_property(client, admin, source, key="day", label="날", data_type="date")
    slug = f"m_{uuid.uuid4().hex[:10]}"
    made = client.post(
        "/api/metrics",
        params={"recompute": False},
        json={
            "slug": slug,
            "label": label,
            "source_type_slug": source,
            "spec": {
                "measure": "count",
                "time": {"address": "properties.day", "grain": "month"},
            },
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return slug


def test_지표도_정의가_바뀌면_검증_뒤_바뀜이고_목록이_밝힌다(
    client: TestClient, admin: Signed, clean: None
) -> None:
    checked = _metric(client, admin, "불량 건수")
    other = _metric(client, admin, "입고 건수")

    def listed() -> dict[str, Any]:
        rows = client.get("/api/metrics", headers=admin.headers).json()
        return {one["slug"]: one["checked"] for one in rows}

    assert listed()[checked] is None
    assert _check(client, admin, "metric", checked, "품질팀 주간 회의").status_code == 200
    now = listed()
    assert now[checked]["state"] == "checked" and now[other]["state"] == "unchecked"
    detail = client.get(f"/api/metrics/{checked}", headers=admin.headers).json()
    assert detail["checked"]["note"] == "품질팀 주간 회의"

    patched = client.patch(
        f"/api/metrics/{checked}",
        json={"description": "출하 전 검사에서 걸린 것만"},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    assert listed()[checked]["state"] == "changed"


def test_정의_가져오기가_검증된_타입의_뜻을_건드리면_경고한다(
    client: TestClient, admin: Signed, clean: None
) -> None:
    slug = _make_type(client, admin, label="공정", key_policy="optional")
    _make_property(client, admin, slug, key="line", label="라인", data_type="text")
    assert _check(client, admin, "type", slug, "생산기술팀").status_code == 200

    def warnings(types: list[dict[str, Any]]) -> list[str]:
        got = client.post("/api/ontology/import", json={"types": types}, headers=admin.headers)
        assert got.status_code == 200, got.text
        return [one for one in got.json()["warnings"] if "검증된 타입" in one]

    base = {"slug": slug, "label": "공정", "key_policy": "optional"}
    line = {"key": "line", "label": "라인", "data_type": "text"}
    said = warnings([{**base, "properties": [{**line, "unit": "개"}]}])
    assert len(said) == 1 and said[0].startswith("검증된 타입 「공정」("), said
    assert "적용하면 「검증 뒤 바뀜」" in said[0]
    assert warnings([{**base, "icon": "gear", "properties": [line]}]) == [], (
        "아이콘은 뜻이 아니다"
    )


@pytest.fixture
def no_rules(db: Session) -> Iterator[None]:
    """열람 제한 규칙은 설치 전체에 걸린다 — 시험 사이에 남기지 않는다."""
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _home_item(client: TestClient, who: Signed) -> dict[str, Any] | None:
    got = client.get("/api/server/maintenance", headers=who.headers)
    assert got.status_code == 200, got.text
    return next((one for one in got.json() if one["key"] == "definition_checks"), None)


def test_열람_제한에_가려진_타입_지표는_홈_남은_일에_이름도_수도_안_나간다(
    client: TestClient, admin: Signed, manager: Signed, clean: None, no_rules: None
) -> None:
    """먼 부서만 보게 한 타입 · 지표가 「검증 뒤 바뀜」 이 돼도, 그것이 안 보이는 부서 관리자의
    홈 「남은 일」 에는 그 이름 · 수 · 링크가 안 나간다 — 바뀐 것 목록과 같은 거르기. 지표는 그
    사람에게 없는 것이고(ADR 0112), 타입은 홈의 첫 안내에 가려진 타입을 싣지 않는다."""
    far = _elsewhere(client, admin)
    tag = uuid.uuid4().hex[:6]
    hidden = _make_type(client, admin, label=f"가 신규 프로젝트 {tag}", key_policy="optional")
    shown = _make_type(client, admin, label=f"나 협력사 {tag}", key_policy="optional")
    metric = _metric(client, admin, f"가 월 접수 {tag}")
    detail = client.get(f"/api/metrics/{metric}", headers=admin.headers)
    assert detail.status_code == 200, detail.text
    for kind, slug in (("type", hidden), ("type", shown), ("metric", metric)):
        assert _check(client, admin, kind, slug, "기획팀 확인").status_code == 200
    for slug in (hidden, detail.json()["source_type_slug"]):
        made = client.post(
            "/api/ontology/view-restrictions",
            json={"type_slug": slug, "kind": "type", "workspaces": [far]},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
    for slug in (hidden, shown):
        patched = client.patch(
            f"/api/ontology/types/{slug}",
            json={"description": "검증한 뒤 뜻을 바꿈"},
            headers=admin.headers,
        )
        assert patched.status_code == 200, patched.text
    patched = client.patch(
        f"/api/metrics/{metric}", json={"description": "분모를 바꿈"}, headers=admin.headers
    )
    assert patched.status_code == 200, patched.text

    everything = _home_item(client, admin)
    assert everything is not None and everything["count"] == 3, "시스템 관리자는 다 본다"

    mine = _home_item(client, manager)
    assert mine is not None, "보이는 바뀐 정의는 그대로 홈에 선다"
    assert mine["count"] == 1 and mine["link"] == f"/o/{shown}", mine
    assert f"나 협력사 {tag}" in mine["label"], mine["label"]
    assert "신규 프로젝트" not in mine["label"] and "월 접수" not in mine["label"], mine[
        "label"
    ]
    listed = client.get(f"{PATH}/changed", headers=manager.headers)
    assert [one["slug"] for one in listed.json()] == [shown], "목록과 홈이 같은 것을 센다"


def test_검토하는_사이_뜻이_바뀌면_읽은_지문으로_한_검증은_거절되고_아무것도_안_남는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, clean: None
) -> None:
    """부서 관리자가 지표 상세를 연 뒤(지문 F1) 시스템 관리자가 정의를 바꾸면(F2), F1 로
    실행한 검증은 409 — 본 적 없는 뜻이 그 사람 이름으로 「검증됨」 이 되지 않는다. 다시 검증도
    같다."""
    slug = _metric(client, admin, "월 접수")
    metric_id = db.scalar(select(MetricDef.id).where(MetricDef.slug == slug))
    assert metric_id is not None
    read = client.get(f"{PATH}/metric/{slug}", headers=manager.headers).json()
    assert read["state"] == "unchecked" and len(read["fingerprint"]) == 64

    def checking(note: str, fingerprint: str) -> Any:
        return client.put(
            f"{PATH}/metric/{slug}",
            json={"note": note, "expected_fingerprint": fingerprint},
            headers=manager.headers,
        )

    def describe(text: str) -> None:
        got = client.patch(
            f"/api/metrics/{slug}", json={"description": text}, headers=admin.headers
        )
        assert got.status_code == 200, got.text

    describe("분모는 접수 완료 건만")
    late = checking("품질 회의", read["fingerprint"])
    assert late.status_code == 409, late.text
    assert late.json()["error"]["code"] == code("CHECKS", 4)
    assert (
        db.scalar(select(DefinitionCheck).where(DefinitionCheck.target_id == metric_id))
        is None
    )
    assert (
        db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == "definition.check", AuditEntry.target_id == metric_id
            )
        ).first()
        is None
    ), "거절한 검증은 이력에도 안 남는다"

    again = client.get(f"{PATH}/metric/{slug}", headers=manager.headers).json()
    assert again["fingerprint"] != read["fingerprint"]
    done = checking("품질 회의", again["fingerprint"])
    assert done.status_code == 200, done.text
    assert (
        done.json()["state"] == "checked"
        and done.json()["fingerprint"] == again["fingerprint"]
    )

    describe("분모는 접수 완료 건만, 취소 제외")
    stale = checking("다시 봄", again["fingerprint"])
    assert stale.status_code == 409, stale.text
    view = client.get(f"{PATH}/metric/{slug}", headers=manager.headers).json()
    assert view["state"] == "changed" and view["note"] == "품질 회의", "옛 확인은 그대로다"


def test_처음_검증이_함께_들어와도_한_줄로_덮고_오류가_아니다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, clean: None
) -> None:
    """둘 다 「아직 없음」 을 본 뒤 새 줄을 넣는 경쟁 — 이 요청이 줄을 넣기 직전에 다른 연결이
    같은 대상의 줄을 먼저 넣고 커밋한 꼴을 만든다. 유일 제약 위반(500)이 아니라 늦은 쪽이
    덮는다(다시 확인과 같다)."""
    slug = _make_type(client, admin, label="설비 이력", key_policy="optional")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    assert type_id is not None
    raced = {"done": False}

    def first_wins(*args: Any) -> None:
        statement = str(args[2])
        if raced["done"] or not statement.lstrip().upper().startswith(
            "INSERT INTO DEFINITION_CHECKS"
        ):
            return
        raced["done"] = True
        with engine.begin() as other:
            other.execute(
                insert(DefinitionCheck).values(
                    id=uuid.uuid4(),
                    kind="type",
                    target_id=type_id,
                    fingerprint="0" * 64,
                    note="먼저 실행한 사람",
                )
            )

    event.listen(engine, "before_cursor_execute", first_wins)
    try:
        done = _check(client, manager, "type", slug, "늦게 실행한 사람")
    finally:
        event.remove(engine, "before_cursor_execute", first_wins)
    assert raced["done"], "줄을 넣기 직전에 끼어들지 못했다 — 시험이 경쟁을 만들지 못한 것"
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "checked" and done.json()["note"] == "늦게 실행한 사람"
    rows = list(
        db.scalars(select(DefinitionCheck).where(DefinitionCheck.target_id == type_id))
    )
    assert [one.note for one in rows] == ["늦게 실행한 사람"]
