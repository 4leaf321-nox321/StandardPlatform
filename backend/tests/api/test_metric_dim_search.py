"""기준 값 고르개(`/metrics/{slug}/dims?q=`)는 **자르기 전에** 이름으로 거른다(2026-12-05
점검).

예전에는 많은 순 200개(`MAX_DIM_VALUES`)를 자른 뒤 파이썬에서 `q` 로 걸러, 드문
값(201번째부터)은 이름을 정확히 쳐도 빈 목록이었다 — 고르개에서 「그런 값이 없다」 로 읽혔다.
상한을 1 로 낮춰 「드문 값」 을 흉내 낸다: 증상은 소음 5 · 발열 2 · 누수 1, 기본 모델은
S기본 6 · A기본 2.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.metrics import query
from tests.api.conftest import Signed
from tests.api.test_metrics import _two, _world


def _dims(client: TestClient, admin: Signed, slug: str, name: str, q: str) -> dict[str, Any]:
    got = client.get(
        f"/api/metrics/{slug}/dims", params={"name": name, "q": q}, headers=admin.headers
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_드문_값도_이름으로_찾힌다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = _world(client, admin)
    _, cases = _two(client, admin, w)
    slug = cases["slug"]
    monkeypatch.setattr(query, "MAX_DIM_VALUES", 1)

    # 값이 곧 이름인 기준(고르는 값) — 가장 드문 「누수」.
    rare = _dims(client, admin, slug, "symptom", "누수")
    assert [(one["label"], one["count"]) for one in rare["values"]] == [("누수", 1)]
    # 일부만 쳐도 — 글자 그대로(대소문자 무시) 든 것.
    assert [one["label"] for one in _dims(client, admin, slug, "factory", "f2")["values"]] == [
        "F2"
    ]

    # 참조 칸 너머의 기준 — 값은 id, 이름은 가리키는 객체의 이름이다.
    base = _dims(client, admin, slug, "base_model", "A기본")
    assert [(one["label"], one["value"]) for one in base["values"]] == [("A기본", w["a_base"])]

    # 거르기를 안 하면 상한 그대로 많은 순 하나 — 잘렸다고 말한다.
    top = client.get(
        f"/api/metrics/{slug}/dims", params={"name": "symptom"}, headers=admin.headers
    ).json()
    assert [one["label"] for one in top["values"]] == ["소음"] and top["truncated"] is True


def test_와일드카드_글자는_글자_그대로다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「%」 · 「_」 를 아무 글자로 읽으면 엉뚱한 값이 다 걸린다."""
    w = _world(client, admin)
    _, cases = _two(client, admin, w)
    monkeypatch.setattr(query, "MAX_DIM_VALUES", 1)
    assert _dims(client, admin, cases["slug"], "symptom", "%")["values"] == []
    assert _dims(client, admin, cases["slug"], "factory", "F_")["values"] == []
