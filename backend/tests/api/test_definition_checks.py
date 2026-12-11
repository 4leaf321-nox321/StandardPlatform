"""정의 · 지표의 「검증됨」 표시(ADR 0118).

- 시스템 관리자 · 부서 관리자가 화면에서 「뜻을 확인함」 — 그때의 지문 · 근거 · 사람이 남는다.
  토큰(AI · 스크립트)과 일반 구성원은 못 한다.
- 상태는 읽을 때 센다 — 이름 · 설명 · 칸 · 정의가 바뀌면 어느 길로 바꿨든 「검증 뒤
  바뀜」, 아이콘 · 차례만 바뀌면 그대로.
- 목록 · 스키마는 「검증 뒤 바뀜」 을 늘, 「미검증」 은 그 갈래에 검증이 하나라도 있을
  때만 싣는다.
- 바뀐 것은 확인할 수 있는 사람의 홈 「남은 일」 에, 정의 가져오기는 검증된 타입을
  건드리면 경고.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.checks.models import DefinitionCheck
from tests.api.conftest import Signed, maintenance_counts
from tests.api.test_ontology import _make_property, _make_type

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
