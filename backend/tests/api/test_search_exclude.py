"""통합 검색에서 **뺄 타입 · 묶음**(2026-12-05).

「스마트폰 군만 빼고 찾기」 — 타입(`exclude_types`) · 인터페이스(구현 타입 전부) · 메뉴 묶음
(`exclude_groups`)을 빼면 수 · 줄 · 첫 쪽의 부서 · 계정에서 함께 빠지고, 답이 무엇을 뺐는지
말한다. 모르는 이름은 거절한다 — 조용히 무시하면 뺀 줄 아는 것이 섞인 답을 받는다.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.modules.objects import misses
from app.shared import system_sources
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_type
from tests.api.test_search_total import Ledger, ledger  # noqa: F401 — 원 표 흉내

UNKNOWN = code("SEARCH", 1)


def _tag() -> str:
    return f"뺄{uuid.uuid4().hex[:6]}"


def _find(client: TestClient, who: Signed, q: str, **params: Any) -> Any:
    return client.get("/api/search", params={"q": q, **params}, headers=who.headers)


def _ok(client: TestClient, who: Signed, q: str, **params: Any) -> dict[str, Any]:
    got = _find(client, who, q, **params)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _group(client: TestClient, admin: Signed, label: str) -> str:
    slug = f"grp_{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/ontology/groups", json={"slug": slug, "label": label}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    return slug


def test_뺀_타입은_수와_줄에서_빠지고_답이_무엇을_뺐는지_말한다(
    client: TestClient, admin: Signed
) -> None:
    tag = _tag()
    phone = _make_type(client, admin, label="스마트폰")
    tablet = _make_type(client, admin, label="태블릿")
    for n in range(2):
        _make_object(client, admin, phone, label=f"{tag} 폰{n}")
    _make_object(client, admin, tablet, label=f"{tag} 탭")

    whole = _ok(client, admin, tag)
    assert whole["total"] == 3 and whole["excluded"] == []

    got = _ok(client, admin, tag, exclude_types=[phone])
    assert got["total"] == 1
    assert {one["type_slug"] for one in got["types"]} == {tablet}
    assert [one["label"] for one in got["items"]] == [f"{tag} 탭"]
    assert got["excluded"] == [
        {"slug": phone, "label": "스마트폰", "kind": "type", "types": 1}
    ]

    # 여럿은 되풀어 적는다 — 다 빼면 아무것도 없다.
    none = _ok(client, admin, tag, exclude_types=[phone, tablet])
    assert none["total"] == 0 and none["items"] == [] and none["types"] == []

    # 좁힌 타입을 빼면 남는 것이 없다.
    narrowed = _ok(client, admin, tag, type=phone, exclude_types=[phone])
    assert narrowed["total"] == 0 and narrowed["items"] == []


def test_메뉴_묶음을_빼면_그_묶음의_타입이_모두_빠진다(
    client: TestClient, admin: Signed
) -> None:
    tag = _tag()
    group = _group(client, admin, "모바일")
    below = f"grp_{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/ontology/groups",
        json={"slug": below, "label": "액세서리", "parent_slug": group},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    phone = _make_type(client, admin, label="스마트폰", nav_group_slug=group)
    watch = _make_type(client, admin, label="워치", nav_group_slug=group)
    case = _make_type(client, admin, label="케이스", nav_group_slug=below)
    tv = _make_type(client, admin, label="TV")
    for slug in (phone, watch, case, tv):
        _make_object(client, admin, slug, label=f"{tag} {slug}")

    # 그 아래 묶음의 타입까지 빠진다.
    got = _ok(client, admin, tag, exclude_groups=[group])
    assert {one["type_slug"] for one in got["types"]} == {tv}
    assert [one["type_slug"] for one in got["items"]] == [tv]
    assert got["excluded"] == [{"slug": group, "label": "모바일", "kind": "group", "types": 3}]
    # 아래 묶음만 빼면 그것만.
    only = _ok(client, admin, tag, exclude_groups=[below])
    assert {one["type_slug"] for one in only["types"]} == {phone, watch, tv}


def test_인터페이스를_빼면_구현_타입이_모두_빠지고_그것으로_좁힌_찾기에서도_빠진다(
    client: TestClient, admin: Signed
) -> None:
    tag = _tag()
    iface = f"device_{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/ontology/interfaces",
        json={"slug": iface, "label": "기기"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    phone = _make_type(client, admin, label="스마트폰", interface_slugs=[iface])
    tablet = _make_type(client, admin, label="태블릿", interface_slugs=[iface])
    part = _make_type(client, admin, label="부품")
    for slug in (phone, tablet, part):
        _make_object(client, admin, slug, label=f"{tag} {slug}")

    got = _ok(client, admin, tag, exclude_types=[iface])
    assert [one["type_slug"] for one in got["items"]] == [part]
    assert got["excluded"] == [
        {"slug": iface, "label": "기기", "kind": "interface", "types": 2}
    ]

    # 인터페이스로 좁히고 그 구현 하나를 빼면 나머지 구현만.
    narrowed = _ok(client, admin, tag, type=iface, exclude_types=[phone])
    assert narrowed["total"] == 1
    assert [one["type_slug"] for one in narrowed["items"]] == [tablet]


def test_모르는_이름은_422_로_무엇이_틀렸는지_말한다(
    client: TestClient, admin: Signed
) -> None:
    tag = _tag()
    phone = _make_type(client, admin, label="스마트폰")
    got = _find(
        client, admin, tag, exclude_types=[phone, "없는타입"], exclude_groups=["없는묶음"]
    )
    assert got.status_code == 422, got.text
    error = got.json()["error"]
    assert error["code"].endswith(UNKNOWN)
    assert error["details"]["unknown"] == ["없는타입", "묶음 없는묶음"]


def test_뺀_투영_타입은_첫_쪽에_얹지_않고_수에서도_빠진다(
    client: TestClient,
    admin: Signed,
    ledger: Ledger,  # noqa: F811
) -> None:
    tag = _tag()
    books = _make_type(
        client,
        admin,
        f"bk_{uuid.uuid4().hex[:6]}",
        label="장부",
        kind_class="system",
        system_source=ledger.key,
    )
    one = uuid.uuid4()
    ledger[one] = system_sources.SystemRef(id=one, label=f"{tag} 장부", key="L1")
    part = _make_type(client, admin, label="부품")
    _make_object(client, admin, part, label=f"{tag} 볼트")

    assert _ok(client, admin, tag)["projected"] == 1
    got = _ok(client, admin, tag, exclude_types=[books])
    assert got["projected"] == 0
    assert [row["type_slug"] for row in got["items"]] == [part]


def test_뺀_곳에_있었을_말은_못_찾은_말로_남기지_않는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """뺀 것이 있으면 0건이어도 「없는 말」 이 아니다 — 별칭 후보로 남기면 검토함이 헛것을
    받는다."""
    tag = _tag()
    phone = _make_type(client, admin, label="스마트폰")
    _make_object(client, admin, phone, label=f"{tag} 폰")
    noted: list[str] = []
    monkeypatch.setattr(misses, "note", lambda *args, **_kw: noted.append(args[3]))

    got = _ok(client, admin, tag, exclude_types=[phone])
    assert got["total"] == 0
    assert noted == []
    _ok(client, admin, f"없는말{uuid.uuid4().hex[:6]}")
    assert len(noted) == 1
