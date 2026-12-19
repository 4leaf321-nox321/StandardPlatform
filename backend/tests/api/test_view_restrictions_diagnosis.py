"""열람 제한(ADR 0112) — 「안 보인다」 를 말하는 자리가 **까닭을 갈라** 말한다(2026-12-19
점검 A25).

조회가 부서로 좁혀진 설치(`VIEW_SCOPE=department`)의 남의 부서 것은 그 부서의 관리자가
구성원으로 들여야 보이고, 열람 제한은 시스템 관리자만 바꾼다. 늘 「내 부서 밖」 이라고 말하면
열람 제한에 걸린 사람과 그 AI 가 권한 없는 부서 관리자에게 요청한다.

- 목록의 진단(`not_visible`) — 전체 · 가벼운 진단 모두 까닭(`hidden_by`)과 말 · 다음 걸음이
  까닭을 따른다. 둘 다 걸리면 전체 진단은 몇 건씩인지 센다.
- 그래프 계산 · 그래프 사본 · SPARQL 사본의 403 — 「조회가 부서로 좁혀진 설치」 가 아니라 열람
  제한이라고 말한다.
- 채울 곳의 「안 보이는 타입」 도 같은 까닭으로 말한다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(`test_view_restrictions` 와 같다).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.modules.ontology.models import ViewRestriction
from app.modules.rdf import store
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_restrictions import _made
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _diagnose(client: TestClient, who: Signed, type_slug: str, **params: Any) -> Any:
    got = client.get(f"/api/objects/{type_slug}/diagnose", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return got.json()


def _hidden_review(client: TestClient, admin: Signed) -> str:
    """전역 객체 하나뿐인 타입에 타입 규칙 — 먼 부서만 본다(member 는 못 본다)."""
    review = _make_type(client, admin, label="인사 평가")
    _make_object(
        client, admin, review, label=f"평가{uuid.uuid4().hex[:6]}", workspace_slug=None
    )
    _made(client, admin, type_slug=review, kind="type", workspaces=[_elsewhere(client, admin)])
    return review


def test_열람_제한으로_안_보이면_진단이_시스템_관리자를_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    review = _hidden_review(client, admin)

    for mode in ("full", "light"):
        got = _diagnose(client, member, review, mode=mode)
        assert got["reason"] == "not_visible", (mode, got)
        assert got["hidden"] == 1 and got["type_total"] == 0, (mode, got)
        assert got["hidden_by"] == ["view_restriction"], (mode, got)
        # 예전에는 「내 부서 밖이라 안 보입니다」 · 「그 부서의 관리자에게 요청」 이었다.
        assert "시스템 관리자가 정한 열람 제한" in got["message"], (mode, got)
        assert "부서 밖" not in got["message"], (mode, got)
        assert any("시스템 관리자" in one for one in got["next_steps"]), (mode, got)
        assert not any("그 부서의 관리자" in one for one in got["next_steps"]), (mode, got)

    # 시스템 관리자에게는 안 보이는 것이 없다.
    seen = _diagnose(client, admin, review, mode="full")
    assert seen["reason"] == "has_rows" and seen["hidden"] == 0 and seen["hidden_by"] == []


@pytest.mark.usefixtures("department_scope")
def test_부서_범위와_열람_제한이_함께면_몇_건씩인지_가른다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    far = _elsewhere(client, admin)
    task = _make_type(client, admin, label="과제")
    _make_property(
        client,
        admin,
        task,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    tag = uuid.uuid4().hex[:6]
    # 먼 부서의 공개 과제 — 부서 밖이라서만 안 보인다.
    _make_object(
        client,
        admin,
        task,
        label=f"남의{tag}",
        workspace_slug=far,
        properties={"level": "공개"},
    )
    # 전역 대외비 과제 — 부서 범위로는 보이지만 값 규칙에 걸린다.
    _make_object(
        client,
        admin,
        task,
        label=f"전역{tag}",
        workspace_slug=None,
        properties={"level": "대외비"},
    )
    _made(
        client,
        admin,
        type_slug=task,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )

    full = _diagnose(client, member, task, mode="full")
    assert full["reason"] == "not_visible" and full["hidden"] == 2, full
    assert full["hidden_by"] == ["department", "view_restriction"], full
    assert "1건은 내 부서 밖" in full["message"], full
    assert "1건은 시스템 관리자가 정한 열람 제한" in full["message"], full
    steps = " ".join(full["next_steps"])
    assert "그 부서의 관리자" in steps and "시스템 관리자" in steps

    # 가벼운 진단은 세지 않는다 — 둘 중 어느 쪽인지 모른다고 말한다.
    light = _diagnose(client, member, task, mode="light")
    assert light["reason"] == "not_visible" and light["mode"] == "light", light
    assert light["hidden_by"] == ["department", "view_restriction"], light
    assert "내 부서 밖이거나 시스템 관리자가 정한 열람 제한" in light["message"], light


@pytest.mark.usefixtures("department_scope")
def test_부서_범위만이면_말이_그대로다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품")
    _make_object(client, admin, part, label="볼트", workspace_slug=far)

    got = _diagnose(client, member, part, mode="full")
    assert got["reason"] == "not_visible" and got["hidden_by"] == ["department"], got
    assert "내 부서 밖이라 안 보입니다" in got["message"]
    assert got["next_steps"] == ["그 부서의 관리자에게 열람 권한을 요청한다."]


def test_그래프_계산과_사본의_거절도_열람_제한이라고_말한다(
    client: TestClient, admin: Signed, member: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hidden_review(client, admin)
    # SPARQL 사본이 있는 설치 — 사본이 없으면 거절 전에 503 이다. 거절까지만 가므로 사본의
    # 내용은 쓰지 않는다.
    monkeypatch.setattr(store, "available", lambda: object())

    for url in ("/api/graph/calc", "/api/graph/cypher", "/api/rdf/sparql?query=ASK%20%7B%7D"):
        denied = client.get(url, headers=member.headers)
        assert denied.status_code == 403, (url, denied.text)
        message = denied.json()["error"]["message"]
        # 예전에는 「(조회가 부서로 좁혀진 설치)」 — 이 설치는 조회가 전원에게 열려 있다.
        assert "시스템 관리자가 정한 열람 제한" in message, (url, message)
        assert "부서로 좁혀진" not in message, (url, message)
    assert client.get("/api/graph/calc", headers=admin.headers).status_code == 200


@pytest.mark.usefixtures("department_scope")
def test_부서로_좁힌_설치의_그래프_거절은_그대로_부서를_말한다(
    client: TestClient, member: Signed
) -> None:
    """열람 제한이 없으면 까닭은 부서 범위 하나다 — 그 말은 그대로다."""
    denied = client.get("/api/graph/calc", headers=member.headers)
    assert denied.status_code == 403, denied.text
    message = denied.json()["error"]["message"]
    assert "조회가 부서로 좁혀진 설치" in message and "열람 제한)" not in message, message


def test_채울_곳도_열람_제한으로_안_보이는_타입이라고_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    review = _hidden_review(client, admin)

    got = client.get(
        "/api/objects/fill-priorities", params={"type": review}, headers=member.headers
    )
    assert got.status_code == 200, got.text
    report = got.json()
    assert report["types"][0]["objects"] == 0
    assert any("열람 제한으로 안 보이는 타입" in one for one in report["notes"]), report[
        "notes"
    ]
    assert not any("부서 밖" in one for one in report["notes"]), report["notes"]
    assert any("열람 제한" in one for one in report["types"][0]["uses"]), report["types"][0]
