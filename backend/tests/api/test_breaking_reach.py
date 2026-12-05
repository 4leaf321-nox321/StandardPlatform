"""정의를 바꾸기 전 · 뒤 흉내(`retype.breaking`)가 **이어진 뷰 · 지표만** 다시 짓고, 설치
전체의 정의는 한 번씩만 읽는다(2026-12-05).

흉내는 설치의 뷰 · 지표를 **전부** 두 번씩 다시 지었고, 지표 하나를 지을 때마다 걸음의 상대에서
설치 전체의 정의(`interfaces.load` · `refedges.kinds`)를 다시 읽었다. 타입 1,961개 · 지표
265개인 시험 DB 에서 객체 2건짜리 타입 하나를 옮기는 미리 보기가 160초(질의 8,595개) 걸렸다.
이제 바꾸는 타입에서 걸음으로 닿지 않는 타입의 뷰 · 지표는 다시 짓지 않고(`retype._around`),
정의는 바꾸기 전 · 뒤에 한 번씩만 읽는다(`interfaces.held`) — 같은 DB 에서 1초 · 115개.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.database import engine
from app.modules.objects import refedges
from tests.api.conftest import Signed
from tests.api.test_move_references import _address_world, _plan
from tests.api.test_ontology import _make_property, _make_type


def _hex() -> str:
    return uuid.uuid4().hex[:10]


@contextmanager
def _counted() -> Iterator[list[str]]:
    seen: list[str] = []

    def tick(*args: Any) -> None:
        seen.append(str(args[2]))

    event.listen(engine, "before_cursor_execute", tick)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", tick)


def _unrelated(client: TestClient, admin: Signed, count: int) -> None:
    """어디에도 이어지지 않은 타입 — 저마다 뷰 하나 · 지표 하나."""
    for _ in range(count):
        slug = _make_type(client, admin, label=f"남 {_hex()}")
        _make_property(client, admin, slug, key="grade", label="등급", data_type="text")
        made = client.post(
            f"/api/objects/{slug}/views",
            json={
                "name": f"등급 {_hex()}",
                "query": {"q": "", "conditions": [{"field": "grade", "op": "notempty"}]},
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        metric = client.post(
            "/api/metrics",
            params={"recompute": False},
            json={
                "slug": f"m_{_hex()}",
                "label": f"등급별 {_hex()}",
                "source_type_slug": slug,
                "spec": {
                    "measure": "count",
                    "dimensions": [{"name": "grade", "address": "properties.grade"}],
                },
            },
            headers=admin.headers,
        )
        assert metric.status_code == 201, metric.text


def _broken(plan: Any) -> list[str]:
    return sorted(one for one in plan["warnings"] if one.startswith("옮긴 뒤 깨집니다"))


def test_옮기기_미리_보기의_질의_수는_이어지지_않은_타입이_늘어도_같다(
    client: TestClient, admin: Signed
) -> None:
    w = _address_world(client, admin)

    def preview() -> Any:
        return _plan(client, admin, w["vendor"], w["supplier"], mapping={"country": None})

    with _counted() as first:
        plan = preview()
    broken = _broken(plan)
    # 버리는 칸을 읽는 부품의 뷰 · 지표 — 흉내가 실제로 돈다.
    assert any("저장된 뷰" in one for one in broken), plan["warnings"]
    assert any("지표" in one for one in broken), plan["warnings"]

    _unrelated(client, admin, 12)
    with _counted() as second:
        again = preview()
    assert _broken(again) == broken
    # 늘어난 뷰 12개 · 지표 12개를 다시 짓지 않는다 — 전에는 하나에 질의 열몇 개씩이었다.
    assert len(second) == len(first), (len(first), len(second))


def test_끝을_한쪽만_정한_관계는_어느_타입에서나_걸어_오므로_전부_다시_짓는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """출발 끝만 정하고(협력사) 도착 끝을 비운 관계는 **모든 타입**이 「들어오는 관계」 로
    협력사의 칸을 읽는다(`in.<관계>.country`). 이어지지 않은 타입의 뷰라도 다시 지어야 한다 —
    그래도 설치 전체의 정의(참조 칸 전부)는 바꾸기 전 · 뒤에 한 번씩만 읽는다."""
    w = _address_world(client, admin)
    relation = f"rel_{_hex()}"
    made = client.post(
        "/api/ontology/relation-types",
        json={
            "slug": relation,
            "label": f"담당 {_hex()}",
            "src_type_slugs": [w["vendor"]],
            "dst_type_slugs": None,
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    # 어디에도 참조로 이어지지 않은 타입 넷 — 저마다 그 관계로 협력사의 국가를 읽는 뷰 하나.
    names: list[str] = []
    for _ in range(4):
        stranger = _make_type(client, admin, label=f"남 {_hex()}")
        names.append(f"담당 협력사 국가 {_hex()}")
        view = client.post(
            f"/api/objects/{stranger}/views",
            json={
                "name": names[-1],
                "query": {
                    "q": "",
                    "conditions": [{"field": f"in.{relation}.country", "op": "notempty"}],
                },
            },
            headers=admin.headers,
        )
        assert view.status_code == 201, view.text

    reads: list[str] = []
    real: Callable[..., Any] = refedges._kinds

    def counted(*args: Any) -> Any:
        reads.append("kinds")
        return real(*args)

    monkeypatch.setattr(refedges, "_kinds", counted)
    plan = _plan(client, admin, w["vendor"], w["supplier"], mapping={"country": None})
    broken = _broken(plan)
    # 끝이 여럿(협력사 · 공급사)이 되면 `in.<관계>.country` 는 걸을 상대가 없다.
    assert all(any(name in one for one in broken) for name in names), plan["warnings"]
    # 설치 전체의 참조 칸은 바꾸기 전 · 뒤 한 번씩 — 뷰마다 걸음을 지을 때마다가 아니다.
    assert len(reads) <= 2, len(reads)
