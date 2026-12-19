"""객체 이력의 쪽(2026-12-19 점검 L3) — **많이 이어진 객체의 이력도 한 쪽씩 읽는다.**

공통 부품은 조립품 수만큼 관계 기록이 쌓인다(파일 가져오기가 선마다 기록을 남긴다). 전에는
이력을 열 때마다 그 전부를 읽고 줄마다 그 시점의 값을 셈해 한 응답에 실었다.

- `GET .../history/page` — 최근 것부터 `limit` 건, `next_before` 로 다음 쪽. 그 시점의 값은
  쪽을 넘겨도 처음부터 다 읽은 것과 같다(지금 값에서 그 쪽까지만 거꾸로 되짚는다).
- `kind` 로 값 기록 · 관계 기록을 따로 넘기고, `counts` 가 갈래마다 수를 먼저 말한다.
- 옛 경로(`GET .../history`)는 모양 그대로 최근 것부터 쪽 상한까지 — 잘렸으면 머리가 말한다.
- 복원은 그 기록까지만 되짚어도 같은 값으로 간다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.objects import history
from app.modules.objects.models import ObjectInstance
from app.shared.errors import code
from app.shared.pagination import MAX_LIMIT
from tests.api.conftest import Signed, bundle_import
from tests.api.test_ontology import _make_object, _make_property, _make_relation, _make_type

#: 공통 볼트에 걸리는 조립품 수 — 화면의 쪽 상한(200)을 넘게.
ASSEMBLIES = MAX_LIMIT + 5


def _page(
    client: TestClient, who: Signed, part: str, object_id: str, **params: Any
) -> dict[str, Any]:
    got = client.get(
        f"/api/objects/{part}/{object_id}/history/page", params=params, headers=who.headers
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def _all_pages(
    client: TestClient, who: Signed, part: str, object_id: str, **params: Any
) -> list[dict[str, Any]]:
    """`next_before` 를 따라 끝까지."""
    out: list[dict[str, Any]] = []
    before: str | None = None
    for _ in range(200):
        page = _page(
            client, who, part, object_id, **params, **({"before": before} if before else {})
        )
        assert len(page["items"]) <= page["limit"]
        out.extend(page["items"])
        before = page["next_before"]
        if before is None:
            return out
        assert before == page["items"][-1]["id"]
    raise AssertionError("쪽이 끝나지 않는다")


def _patch(client: TestClient, who: Signed, part: str, object_id: str, **body: Any) -> None:
    got = client.patch(f"/api/objects/{part}/{object_id}", json=body, headers=who.headers)
    assert got.status_code == 200, got.text


def _hub(client: TestClient, admin: Signed) -> dict[str, Any]:
    """공통 볼트 — 만든 뒤 무게를 두 번 고치고, 그 사이에 조립품 `ASSEMBLIES` 개가 파일
    가져오기로 「구성」 관계를 맺는다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label=f"공통부품{tag}", key_policy="optional")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    asm = _make_type(client, admin, label=f"조립품{tag}", key_policy="optional")
    uses = _make_relation(
        client, admin, "uses", label="구성", src_type_slugs=[asm], dst_type_slugs=[part]
    )
    bolt = _make_object(
        client, admin, part, label="볼트", key=f"B{tag}", properties={"weight": 1}
    )
    _patch(client, admin, part, bolt["id"], properties={"weight": 2})
    done = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": asm,
                    "workspace_slug": admin.workspace,
                    "rows": [
                        {"key": f"A{tag}-{i}", "label": f"조립{i}"} for i in range(ASSEMBLIES)
                    ],
                }
            ],
            "relations": [
                {
                    "type_slug": asm,
                    "rows": [
                        {"src": f"A{tag}-{i}", "relation": uses, "dst": bolt["key"]}
                        for i in range(ASSEMBLIES)
                    ],
                }
            ],
            "apply": True,
        },
    )
    assert done["ok"] is True, done
    _patch(client, admin, part, bolt["id"], properties={"weight": 3}, label="볼트 M8")
    return {"part": part, "id": bolt["id"]}


def test_옛_이력_경로는_모양_그대로_쪽_상한까지만_주고_잘렸다고_말한다(
    client: TestClient, admin: Signed
) -> None:
    hub = _hub(client, admin)
    got = client.get(f"/api/objects/{hub['part']}/{hub['id']}/history", headers=admin.headers)
    assert got.status_code == 200, got.text
    lines = got.json()
    # 전에는 기록 전부(만듦 · 고침 둘 · 관계 205)를 한 응답에 실었다.
    assert isinstance(lines, list) and len(lines) == MAX_LIMIT
    assert got.headers["X-SP-Truncated"] == "true"
    assert got.headers["X-SP-Total"] == str(ASSEMBLIES + 3)
    assert got.headers["X-SP-Next-Before"] == lines[-1]["id"]
    # 가장 최근 기록(고침)이 앞이고 그 시점의 값은 지금 값이다.
    assert lines[0]["action"] == "object.update"
    assert lines[0]["snapshot"]["properties"] == {"weight": 3}

    # 나머지는 쪽 경로로 이어 읽는다.
    rest = _page(
        client, admin, hub["part"], hub["id"], before=got.headers["X-SP-Next-Before"], limit=50
    )
    assert rest["next_before"] is None
    assert [one["action"] for one in rest["items"][-2:]] == ["object.update", "object.create"]
    assert [one["snapshot"]["properties"] for one in rest["items"][-2:]] == [
        {"weight": 2},
        {"weight": 1},
    ]


def test_쪽을_넘겨도_그_시점의_값은_전부_읽은_것과_같고_갈래마다_따로_넘긴다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    hub = _hub(client, admin)
    part, object_id = hub["part"], hub["id"]

    first = _page(client, admin, part, object_id, limit=7)
    assert len(first["items"]) == 7 and first["limit"] == 7
    assert first["total"] == ASSEMBLIES + 3
    assert first["counts"] == {"object": 3, "relation": ASSEMBLIES}
    assert first["next_before"] == first["items"][-1]["id"]

    everything = _all_pages(client, admin, part, object_id, limit=7)
    assert len(everything) == ASSEMBLIES + 3
    # 넣은 차례(seq)의 거꾸로 — 쪽 사이에 빠지거나 겹친 줄이 없다.
    row = db.get(ObjectInstance, uuid.UUID(object_id))
    assert row is not None
    assert [one["id"] for one in everything] == [
        str(one.id) for one in reversed(history._entries(db, row))
    ]
    values = [one for one in everything if one["kind"] == "object"]
    assert [one["action"] for one in values] == [
        "object.update",
        "object.update",
        "object.create",
    ]
    assert [one["snapshot"]["properties"]["weight"] for one in values] == [3, 2, 1]
    assert [one["snapshot"]["label"] for one in values] == ["볼트 M8", "볼트", "볼트"]

    # 값 기록만 — 관계 기록에 묻히지 않고 한 쪽에. 그 시점의 값도 같다.
    own = _page(client, admin, part, object_id, kind="object", limit=2)
    assert own["total"] == 3 and len(own["items"]) == 2 and own["next_before"]
    older = _page(client, admin, part, object_id, kind="object", before=own["next_before"])
    assert older["next_before"] is None
    assert [one["snapshot"] for one in own["items"] + older["items"]] == [
        one["snapshot"] for one in values
    ]

    # 관계 기록만 — 수가 먼저 오고 쪽으로 넘긴다.
    links = _all_pages(client, admin, part, object_id, kind="relation", limit=MAX_LIMIT)
    assert len(links) == ASSEMBLIES
    assert {one["kind"] for one in links} == {"relation"}
    assert {one["relation"]["outgoing"] for one in links} == {False}


def test_쪽의_커서는_이_객체의_기록이어야_하고_쪽_크기는_상한까지다(
    client: TestClient, admin: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label=f"부품{tag}", key_policy="optional")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    one = _make_object(client, admin, part, label="하나", properties={"weight": 1})
    other = _make_object(client, admin, part, label="다른", properties={"weight": 1})
    elsewhere = _page(client, admin, part, other["id"])["items"][0]["id"]

    wrong = client.get(
        f"/api/objects/{part}/{one['id']}/history/page",
        params={"before": elsewhere},
        headers=admin.headers,
    )
    assert wrong.status_code == 404, wrong.text
    assert wrong.json()["error"]["code"] == code("OBJECTS", 61)
    bad = client.get(
        f"/api/objects/{part}/{one['id']}/history/page",
        params={"kind": "everything"},
        headers=admin.headers,
    )
    assert bad.status_code == 422
    # 화면 세션의 쪽은 200 까지 — 더 크게 달라고 해도.
    assert _page(client, admin, part, one["id"], limit=100_000)["limit"] == MAX_LIMIT
    # 기록이 하나뿐이면 다음 쪽이 없다.
    only = _page(client, admin, part, one["id"])
    assert only["total"] == 1 and only["next_before"] is None


def test_관계_기록이_많아도_복원은_그_기록까지만_되짚어_그때_값으로_간다(
    client: TestClient, admin: Signed
) -> None:
    hub = _hub(client, admin)
    part, object_id = hub["part"], hub["id"]
    made = _page(client, admin, part, object_id, kind="object")["items"][-1]
    assert made["action"] == "object.create"

    restored = client.post(
        f"/api/objects/{part}/{object_id}/restore",
        json={"entry_id": made["id"]},
        headers=admin.headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["properties"] == {"weight": 1}
    assert restored.json()["label"] == "볼트"

    # 관계 기록은 되돌릴 값이 없다고 말한다(예전과 같은 말).
    link = _page(client, admin, part, object_id, kind="relation", limit=1)["items"][0]
    refused = client.post(
        f"/api/objects/{part}/{object_id}/restore",
        json={"entry_id": link["id"]},
        headers=admin.headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == code("OBJECTS", 60)
    missing = client.post(
        f"/api/objects/{part}/{object_id}/restore",
        json={"entry_id": str(uuid.uuid4())},
        headers=admin.headers,
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == code("OBJECTS", 61)
