"""통합 검색의 `total` 은 **쪽을 넘겨 닿는 수**다(2026-12-05 점검).

섞어 볼 때 쪽을 넘기는 것은 객체 줄뿐이다 — 부서 · 계정 같은 투영 타입은 첫 쪽에만 타입마다
다섯(`SYSTEM_PEEK`)까지 얹는다. 예전에는 투영 타입의 수까지 `total` 에 넣어, 계정이 여덟 건
걸리면 쪽 수가 그만큼 늘고 뒤쪽은 빈 쪽이었다 — `total` 로 쪽을 넘기는 쪽(MCP · 키트)은 없는
줄을 끝까지 물었다. 이제 그 수는 `projected` 로 따로 오고, 그 타입으로 좁히면 쪽을 넘겨 다
나온다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.search import services as search_services
from app.shared import system_sources
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_type


class Ledger(dict[uuid.UUID, system_sources.SystemRef]):
    """원 표 흉내의 행들 — `key` 는 시험마다 새 원 표 이름(남은 투영 타입이 같은 원 표를 또
    비추지 않게)."""

    key = ""


@pytest.fixture
def ledger() -> Iterator[Ledger]:
    """원 표 흉내 — 투영 타입이 비출 행들."""
    rows = Ledger()
    rows.key = f"ledger_{uuid.uuid4().hex[:8]}"

    def search(_db: Session, _viewer: Any, q: str | None, limit: int, offset: int) -> Any:
        found = sorted(
            (r for r in rows.values() if not q or q in r.label), key=lambda r: r.label
        )
        return found[offset : offset + limit], len(found)

    source = system_sources.SystemSource(
        key=rows.key,
        label="장부",
        search=search,
        lookup=lambda _db, ids: {one: rows[one] for one in ids if one in rows},
        list_all=lambda _db: list(rows.values()),
    )
    system_sources.register_system_source(source)
    try:
        yield rows
    finally:
        system_sources._sources.pop(rows.key, None)


def _find(client: TestClient, who: Signed, q: str, **params: Any) -> dict[str, Any]:
    got = client.get("/api/search", params={"q": q, **params}, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_섞어_볼_때_total_은_쪽을_넘겨_닿는_객체_수이고_투영_타입은_따로_센다(
    client: TestClient, admin: Signed, ledger: Ledger
) -> None:
    tag = f"합계{uuid.uuid4().hex[:6]}"
    part = _make_type(client, admin, label=f"부품{tag}")
    made = {_make_object(client, admin, part, label=f"{tag} 볼트{n}")["id"] for n in range(3)}
    books = _make_type(
        client,
        admin,
        f"bk_{uuid.uuid4().hex[:6]}",
        label="장부",
        kind_class="system",
        system_source=ledger.key,
    )
    for n in range(8):
        one = uuid.uuid4()
        ledger[one] = system_sources.SystemRef(id=one, label=f"{tag} 장부{n}", key=f"L{n}")
    assert search_services.SYSTEM_PEEK < 8

    first = _find(client, admin, tag, limit=2)
    assert first["total"] == 3  # 객체만 — 장부 여덟은 쪽으로 못 닿는다
    assert first["projected"] == 8
    counts = {one["type_slug"]: one["count"] for one in first["types"]}
    assert counts == {part: 3, books: 8}  # 좁히는 단추의 수는 그대로
    shown = [one for one in first["items"] if one["type_slug"] == part]
    peeks = [one for one in first["items"] if one["type_slug"] == books]
    assert len(shown) == 2 and len(peeks) == search_services.SYSTEM_PEEK

    # `total` 로 끝까지 넘기면 객체 전부를 보고, 빈 쪽이 없다.
    seen = {one["id"] for one in shown}
    offset = 2
    while offset < first["total"]:
        page = _find(client, admin, tag, limit=2, offset=offset)
        assert page["items"], f"{offset} 쪽이 비었다"
        assert all(one["type_slug"] == part for one in page["items"])  # 투영은 첫 쪽에만
        seen |= {one["id"] for one in page["items"]}
        offset += 2
    assert seen == made

    # 그 타입으로 좁히면 원 표가 쪽을 넘긴다 — total 은 그 타입의 수, projected 는 0.
    narrowed = _find(client, admin, tag, type=books, limit=5)
    assert narrowed["total"] == 8 and narrowed["projected"] == 0
    assert len(narrowed["items"]) == 5
    rest = _find(client, admin, tag, type=books, limit=5, offset=5)
    assert len(rest["items"]) == 3


def test_투영_타입에만_걸린_말은_못_찾은_말로_남기지_않는다(
    client: TestClient,
    admin: Signed,
    ledger: Ledger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`total` 에서 투영 타입을 뺐다고 그 말이 「못 찾음」(별칭 후보)으로 남으면 안 된다 — 장부
    에서는 찾았다."""
    from app.modules.objects import misses

    tag = f"투영{uuid.uuid4().hex[:6]}"
    _make_type(
        client,
        admin,
        f"bk_{uuid.uuid4().hex[:6]}",
        label="장부",
        kind_class="system",
        system_source=ledger.key,
    )
    one = uuid.uuid4()
    ledger[one] = system_sources.SystemRef(id=one, label=f"{tag} 장부", key="L1")
    noted: list[str] = []
    monkeypatch.setattr(misses, "note", lambda *args, **_kw: noted.append(args[3]))

    found = _find(client, admin, tag)
    assert found["total"] == 0 and found["projected"] == 1
    assert [row["label"] for row in found["items"]] == [f"{tag} 장부"]
    assert noted == []
    _find(client, admin, f"없는말{uuid.uuid4().hex[:6]}")
    assert len(noted) == 1  # 정말 못 찾은 말은 그대로 남는다
