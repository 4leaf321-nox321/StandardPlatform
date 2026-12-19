"""동기화가 도는 사이 걸린 **「처음부터 다시 받기」 를 동기화가 지킨다**(2026-12-19 점검 D3).

세션은 커밋에 값을 버리지 않는다(`expire_on_commit=False`). 예전에는 동기화가 차례를 시작할 때
읽은 소스를 끝까지 들고 있다가 그 위에 새 받은 시점 · 끊은 자리를 적고 설정(`options`)을 통째로
갈아 끼웠다. 그래서 형제 코어의 다시 받기가 도는 사이 관리자가 칸 대응에 칸을 더해 저장하면
(받은 시점을 비운다, ADR 0089) 마지막 커밋이 받은 시점을 다시 채웠다 — 이미 받은 행에는 새 칸의
값이 영영 안 들어왔고 실행 기록은 「ok」 였다. 그사이 고친 설정도 옛 값으로 돌아갔고, 한 작업이
이어 받는 동안(최대 400차례)은 옛 칸 대응으로 받았다.

이제는 차례마다 소스를 다시 읽고(`services._reread`), 마지막 커밋 앞에서 소스 행을 잠가 다시
읽어(`services._settle`) 시작할 때와 달라졌으면 그 쪽(점 · 선)의 받은 자리를 옮기지 않는다.
설정은 다시 읽은 것 위에 동기화의 키만 고친다. 소스 수정은 거절되지 않는다.

가짜 원천이 동기화의 한가운데(받기 물음)에서 소스 수정을 부른다 — 도는 동기화와 저장이 겹친
그 순간이다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.modules.datasources import odata, services
from app.modules.datasources.models import DataSource
from tests.api.conftest import Signed
from tests.api.test_datasource_core import (
    FakeCore,
    _edge,
    _item,
    _partner_kind,
    _saved,
    _source,
    _sync,
    _vendor_type,
    sibling,
)
from tests.api.test_datasource_ra import FakeRA, _setup, ra
from tests.api.test_datasource_ra import _sync as _ra_sync
from tests.api.test_datasources import FakeOData, plm
from tests.api.test_datasources import _source as _odata_source
from tests.api.test_datasources import _sync as _odata_sync
from tests.api.test_datasources import _vendor_type as _odata_vendor

_ = (sibling, plm, ra)

COLUMNS = [
    {"source": "key", "target": "key"},
    {"source": "label", "target": "label"},
    {"source": "country", "target": "properties.country"},
]


def _during(
    fake: Callable[[httpx.Request], httpx.Response],
    when: Callable[[httpx.Request], bool],
    do: Callable[[], None],
) -> None:
    """가짜 원천이 `when` 에 맞는 물음을 **처음** 받을 때 `do` 를 한 번 — 동기화의 한가운데."""
    done: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if not done and when(request):
            done.append(True)
            do()
        return fake(request)

    services.transport = httpx.MockTransport(handler)


def _items(request: httpx.Request) -> bool:
    """형제 코어의 객체 창구(카탈로그 · 선 창구가 아니다)."""
    return request.url.path.endswith("/core/vendor")


def _by_key(client: TestClient, admin: Signed, slug: str) -> dict[str, dict[str, Any]]:
    got = client.get(f"/api/objects/{slug}?limit=200", headers=admin.headers).json()
    return {one["key"]: one for one in got["items"]}


def _patch(
    client: TestClient, admin: Signed, slug: str, body: dict[str, Any]
) -> dict[str, Any]:
    saved = client.patch(f"/api/datasources/{slug}", json=body, headers=admin.headers)
    assert saved.status_code == 200, saved.text
    return dict(saved.json())


def test_다시_받는_사이_칸을_더해_저장하면_다음_동기화가_처음부터_다시_받는다(
    client: TestClient, admin: Signed, sibling: FakeCore
) -> None:
    """예전에는 도는 동기화의 마지막 커밋이 비운 받은 시점을 다시 채웠다 — 바뀌지 않은 행
    (V-002)의 새 칸은 영영 비었다."""
    vendor = _vendor_type(client, admin)
    source = _source(
        client, admin, vendor, mapping={"external_key": "key", "columns": COLUMNS}
    )
    slug = source["slug"]
    _sync(client, admin, slug)
    assert _saved(client, admin, slug)["since_mark"] == sibling.as_of

    # 상대에서 하나가 바뀌어 다음 동기화는 그 하나만 받는다 — 그 한가운데 관리자가 칸을 더한다.
    sibling.items[0]["label"] = "Ansys Inc."
    sibling.items[0]["updated_at"] = "2026-09-03T00:00:00.000000Z"
    sibling.as_of = "2026-09-03T12:00:00.000000Z"
    grown = {
        "external_key": "key",
        "columns": [*COLUMNS, {"source": "rating", "target": "properties.rating"}],
    }

    def grow() -> None:
        assert _patch(client, admin, slug, {"mapping": grown})["since_mark"] == ""

    _during(sibling, _items, grow)
    done = _sync(client, admin, slug)
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["update"] == 1, done["counts"]
    # 저장이 비운 받은 시점이 그대로다 — 동기화가 다시 채우지 않았다.
    assert _saved(client, admin, slug)["since_mark"] == ""
    assert any("처음부터 다시 받습니다" in one for one in done["run"]["errors"]), done["run"]

    services.transport = httpx.MockTransport(sibling)
    again = _sync(client, admin, slug)
    assert again["run"]["status"] == "ok", again["run"]
    rows = _by_key(client, admin, vendor)
    # 바뀌지 않은 행에도 새 칸의 값이 들어왔다.
    assert rows["V-002"]["properties"]["rating"] == 80
    assert rows["V-001"]["properties"]["rating"] == 92
    assert _saved(client, admin, slug)["since_mark"] == sibling.as_of


def test_이어_받는_사이_받은_시점을_비우면_끊은_자리를_되살리지_않는다(
    client: TestClient, admin: Signed, sibling: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """처음 받기를 여러 차례에 나눠 받는 중에 관리자가 받은 시점을 비웠다(처음부터 다시 받기 —
    끊은 자리를 버린다). 예전에는 그 차례가 끝에서 받은 시점을 옮겨, 다음 동기화가 처음부터가
    아니라 그 뒤에 바뀐 것만 받았다."""
    monkeypatch.setattr(odata, "MAX_ROWS", 3)
    # 차례 하나씩 — 둘째 작업이 끊은 자리에서 잇는 한가운데 저장한다.
    monkeypatch.setattr(services, "CATCH_UP_ROUNDS", 1)
    vendor = _vendor_type(client, admin)
    sibling.items = [
        _item(f"V-00{n}", f"공급사 {n}", f"2026-09-0{n}T00:00:00.000000Z") for n in range(1, 6)
    ]
    source = _source(client, admin, vendor, page_size=2)
    slug = source["slug"]
    first = _sync(client, admin, slug)
    assert any("끊은 자리에서 잇습니다" in one for one in first["run"]["errors"])

    def clear() -> None:
        assert _patch(client, admin, slug, {"since_mark": ""})["since_mark"] == ""

    _during(sibling, _items, clear)
    second = _sync(client, admin, slug)
    assert second["run"]["status"] == "ok", second["run"]
    assert second["counts"]["create"] == 1, second["counts"]  # 끊은 자리(4)에서 이어 받았다
    with SessionLocal() as other:
        row = other.scalar(select(DataSource).where(DataSource.slug == slug))
        assert row is not None
        assert row.since_mark == ""
        assert services.RESUME not in (row.options or {})
    assert any("처음부터 다시 받습니다" in one for one in second["run"]["errors"])

    # 다음 동기화는 처음부터 — 첫 쪽부터 받는다.
    services.transport = httpx.MockTransport(sibling)
    sibling.requests.clear()
    _sync(client, admin, slug)
    asked = [one for one in sibling.requests if _items(one)]
    assert asked and "cursor=" not in str(asked[0].url) and "since=" not in str(asked[0].url)


def test_이어_받는_차례는_그사이_고친_칸_대응으로_받는다(
    client: TestClient, admin: Signed, sibling: FakeCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """한 작업이 끊은 자리를 이어 받는 동안 처음 읽은 소스를 들고 돌았다 — 관리자가 칸 대응에서
    점수를 빼고 저장해도 뒤 차례(V-005)가 옛 대응으로 점수를 넣었다."""
    monkeypatch.setattr(odata, "MAX_ROWS", 3)
    vendor = _vendor_type(client, admin)
    sibling.items = [
        _item(
            f"V-00{n}",
            f"공급사 {n}",
            f"2026-09-0{n}T00:00:00.000000Z",
            properties={"country": "미국", "rating": n},
        )
        for n in range(1, 6)
    ]
    source = _source(client, admin, vendor, page_size=2)
    slug = source["slug"]

    def narrow() -> None:
        _patch(client, admin, slug, {"mapping": {"external_key": "key", "columns": COLUMNS}})

    _during(sibling, _items, narrow)
    done = _sync(client, admin, slug)
    assert done["run"]["status"] == "ok", done["run"]
    assert done.get("rounds") == 2, done
    rows = _by_key(client, admin, vendor)
    assert len(rows) == 5
    assert rows["V-001"]["properties"]["rating"] == 1  # 첫 차례는 이미 옛 대응으로 받았다
    assert "rating" not in rows["V-005"]["properties"]  # 뒤 차례는 고친 대응으로
    assert rows["V-005"]["properties"]["country"] == "미국"


def test_선만_처음부터_다시_받게_되면_점의_받은_시점만_옮긴다(
    client: TestClient, admin: Signed, sibling: FakeCore
) -> None:
    """코어 구독이 받는 관계 종류가 늘면 선만 처음부터 다시 받는다(`restart(edges_only)`).
    그것이 도는 동기화와 겹치면 예전에는 마지막 커밋이 선의 받은 시점을 다시 채웠다."""
    vendor = _vendor_type(client, admin)
    kind = _partner_kind(client, admin, vendor)
    sibling.edges = [_edge("V-001", kind, "V-002", "2026-09-02T00:00:00.000000Z")]
    source = _source(client, admin, vendor, options={"relations": True})
    slug = source["slug"]
    _sync(client, admin, slug)
    saved = _saved(client, admin, slug)
    assert saved["since_mark"] == sibling.as_of
    assert saved["relations_since_mark"] == sibling.edges_as_of

    sibling.items[0]["label"] = "Ansys Inc."
    sibling.items[0]["updated_at"] = "2026-09-03T00:00:00.000000Z"
    sibling.as_of = "2026-09-03T12:00:00.000000Z"
    sibling.edges_as_of = "2026-09-03T12:00:00.000000Z"

    def widen() -> None:
        with SessionLocal() as other:
            row = other.scalar(select(DataSource).where(DataSource.slug == slug))
            assert row is not None
            services.restart(row, edges_only=True)
            other.commit()

    _during(sibling, _items, widen)
    done = _sync(client, admin, slug)
    assert done["run"]["status"] == "ok", done["run"]
    after = _saved(client, admin, slug)
    assert after["since_mark"] == sibling.as_of  # 점은 옮겼다
    assert after["relations_since_mark"] == ""  # 선은 처음부터 다시
    assert any("선을 처음부터 다시 받습니다" in one for one in done["run"]["errors"])


def test_동기화가_도는_사이_고친_설정을_옛_값으로_덮지_않는다(
    client: TestClient, admin: Signed, plm: FakeOData
) -> None:
    """예전에는 동기화가 받은 칸(`source_columns`)을 기억하면서 처음 읽은 설정을 통째로 다시
    적어, 그사이 저장한 설정(거울)이 사라졌다."""
    vendor = _odata_vendor(client, admin)
    source = _odata_source(client, admin, vendor)
    slug = source["slug"]

    def mirror() -> None:
        assert _patch(client, admin, slug, {"options": {"mirror": True}})["options"] == {
            "mirror": True
        }

    _during(plm, lambda _request: True, mirror)
    done = _odata_sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    options = _saved(client, admin, slug)["options"]
    assert options.get("mirror") is True, options
    assert options.get("source_columns"), options  # 동기화가 받은 칸도 기억했다


def test_RA_보고서도_도는_사이_비운_받은_시점을_다시_채우지_않는다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """RA 보고서도 받은 시점(커서)을 끝에서 옮긴다 — 같은 길로 덮었다."""
    w = _setup(client, admin)
    ra.add(1, "보고 1", board="cae-2", changed=1)
    _ra_sync(client, admin, w["source"])
    assert _saved(client, admin, w["source"])["since_mark"]
    assert _saved(client, admin, w["source"])["reconciled_at"]

    ra.add(2, "보고 2", board="cae-2", changed=2)

    def clear() -> None:
        cleared = _patch(client, admin, w["source"], {"since_mark": ""})
        assert cleared["since_mark"] == "" and cleared["reconciled_at"] is None

    _during(ra, lambda request: request.url.path == "/api/feeds/published-reports", clear)
    done = _ra_sync(client, admin, w["source"])
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["create"] == 1, done["counts"]
    after = _saved(client, admin, w["source"])
    assert after["since_mark"] == "" and after["reconciled_at"] is None
    assert any("처음부터 다시 받습니다" in one for one in done["run"]["errors"])
