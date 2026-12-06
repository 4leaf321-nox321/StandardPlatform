"""통합 검색의 「정의」 줄 — 현업 말로 정의 · 지표 · 저장한 뷰를 찾는다(ADR 0114).

「CS 건」 을 치는 사람은 그것이 「시장 서비스 건」 타입인 줄 모른다. 설명 첫 줄의
「다른 이름: CS 건 · 필드 클레임」 으로 걸리고, 열람 제한으로 가려진 타입 · 칸 · 지표와 남의
뷰는 안 나온다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.objects.models import SearchMiss
from app.modules.search.definitions import aliases_of
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_restrictions import _made
from tests.api.test_view_scope import _elsewhere


def _find(client: TestClient, who: Signed, q: str, **params: Any) -> dict[str, Any]:
    got = client.get("/api/search", params={"q": q, **params}, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _defs(found: dict[str, Any]) -> list[tuple[str, str]]:
    return [(one["kind"], one["slug"]) for one in found["definitions"]]


def test_다른_이름은_설명의_첫_줄에서_읽는다() -> None:
    assert aliases_of("다른 이름: CS 건 · 필드 클레임\n고객이 맡긴 수리 한 건") == [
        "CS 건",
        "필드 클레임",
    ]
    assert aliases_of("다른이름\uff1aA, B/C") == ["A", "B", "C"]  # 전각 쌍점
    assert aliases_of("고객이 맡긴 수리 한 건\n다른 이름: CS 건") == [], "첫 줄만 본다"
    assert aliases_of("") == [] and aliases_of(None) == []


def test_현업_말로_타입_칸_지표_뷰를_찾고_어디서_걸렸는지_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    case = _make_type(
        client,
        admin,
        label=f"시장 서비스 건 {tag}",
        usage="log",
        description=f"다른 이름: CS건{tag} · 필드 클레임{tag}\n고객이 맡긴 수리 {tag}",
    )
    _make_property(client, admin, case, key="received", label="접수일", data_type="date")
    _make_property(
        client,
        admin,
        case,
        key="cause",
        label=f"고장 원인 {tag}",
        data_type="text",
        help=f"다른 이름: 불량 사유{tag}",
    )
    metric = f"m_{uuid.uuid4().hex[:12]}"
    made = client.post(
        "/api/metrics",
        json={
            "slug": metric,
            "label": f"월별 접수 {tag}",
            "description": f"다른 이름: CS건{tag} 추이",
            "source_type_slug": case,
            "spec": {
                "measure": "count",
                "time": {"address": "properties.received", "grain": "month"},
            },
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    view = client.post(
        f"/api/objects/{case}/views",
        json={"name": f"CS건{tag} 이번 달", "query": {}},
        headers=member.headers,
    )
    assert view.status_code == 201, view.text

    found = _find(client, member, f"cs건{tag}")
    by = {(one["kind"], one["slug"]): one for one in found["definitions"]}
    assert by[("type", case)]["matched"] == "alias"
    assert by[("type", case)]["alias"] == f"CS건{tag}"
    # 설명은 다른 이름 줄 다음 줄.
    assert by[("type", case)]["description"] == f"고객이 맡긴 수리 {tag}"
    assert ("metric", metric) in by and by[("metric", metric)]["type_slug"] == case
    assert ("view", view.json()["id"]) in by
    # 꼭 맞는 다른 이름(타입)이 맨 위 — 그 말로 시작하는 지표 · 뷰가 뒤.
    assert _defs(found)[0] == ("type", case)
    assert found["definitions_total"] == len(found["definitions"])

    # 띄어쓰기를 무시한다 — 「필드클레임」 으로 「필드 클레임」 이 걸린다.
    assert ("type", case) in _defs(_find(client, member, f"필드클레임{tag}"))
    # 칸은 키와 그 칸의 타입을 함께.
    cause = _find(client, member, f"불량 사유{tag}")["definitions"]
    assert [(one["kind"], one["slug"], one["type_slug"]) for one in cause] == [
        ("property", "cause", case)
    ]
    # 설명에만 든 말은 뒤에, 어디서 걸렸는지 말한다.
    described = _find(client, member, f"맡긴 수리 {tag}")["definitions"]
    assert {one["matched"] for one in described if one["slug"] == case} == {"description"}

    # 타입으로 좁히거나 둘째 쪽이면 싣지 않는다.
    assert _find(client, member, f"cs건{tag}", type=case)["definitions"] == []
    assert _find(client, member, f"cs건{tag}", offset=20)["definitions"] == []
    # 뺀 타입의 정의 · 칸 · 뷰 · 지표는 함께 빠진다.
    assert _find(client, member, f"cs건{tag}", exclude_types=[case])["definitions"] == []


def test_남의_뷰와_가려진_타입_칸은_정의_줄에도_없다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    secret = _make_type(client, admin, label=f"인사 평가 {tag}")
    open_ = _make_type(client, admin, label=f"부품 {tag}")
    _make_property(client, admin, open_, key="cost", label=f"원가 {tag}", data_type="number")
    _make_property(client, admin, open_, key="maker", label=f"제조사 {tag}", data_type="text")
    _make_object(client, admin, open_, label=f"부품{tag}")
    mine = client.post(
        f"/api/objects/{open_}/views",
        json={"name": f"관리자 뷰 {tag}", "query": {}},
        headers=admin.headers,
    )
    assert mine.status_code == 201, mine.text

    before = _defs(_find(client, member, tag))
    assert ("type", secret) in before and ("property", "cost") in before
    assert ("view", mine.json()["id"]) not in before, "남의 개인 뷰는 안 나온다"

    _made(client, admin, type_slug=secret, kind="type", workspaces=[far])
    _made(client, admin, type_slug=open_, kind="field", key="cost", workspaces=[far])
    after = _defs(_find(client, member, tag))
    assert ("type", secret) not in after, "타입 전부를 가린 규칙 — 메뉴처럼 정의 줄에서도 없다"
    assert ("property", "cost") not in after, "칸 규칙에 걸린 칸은 정의 줄에서도 빠진다"
    assert ("property", "maker") in after and ("type", open_) in after
    # 관리자는 다 본다.
    seen = _defs(_find(client, admin, tag))
    assert ("type", secret) in seen and ("property", "cost") in seen


def test_정의를_부른_말은_못_찾은_말로_남기지_않는다(
    client: TestClient, db: Session, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    _make_type(
        client, admin, label=f"정비 일지 {tag}", description=f"다른 이름: 정비로그{tag}"
    )
    assert _find(client, member, f"정비로그{tag}")["total"] == 0
    assert _find(client, member, f"정비로그아님{tag}")["total"] == 0
    db.expire_all()
    texts = set(db.scalars(select(SearchMiss.text).where(SearchMiss.text.contains(tag))))
    assert f"정비로그아님{tag}" in texts, "아무것도 못 찾은 말은 그대로 남는다"
    assert f"정비로그{tag}" not in texts, "정의의 다른 이름으로 걸린 말은 남지 않는다"
