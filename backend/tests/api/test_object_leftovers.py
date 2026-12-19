"""지운 속성의 남은 값 — **그 객체의 다른 칸을 고치는 일을 막지 않고, 고쳐도 그대로 남는다**
(2026-12-19 점검).

속성 정의를 지워도 값은 객체에 남긴다(ADR 0103 §5 — 같은 키로 되살리면 돌아온다). 그런데
고치기는 저장값 전체에 보낸 칸을 병합한 뒤 지금 정의로 검사해서, 값이 남은 속성을 지운 뒤로는
그 객체의 어느 칸을 고쳐도 「정의되지 않은 속성입니다」(ONTOLOGY-0020)로 거절됐다 — 화면 수정 ·
일괄 수정 · 파일 입력 · 행동 실행 · 데이터 소스의 참조 채우기가 모두. 지운 칸은 폼에 없어 화면
사용자는 풀 길도 없었다. 이제 지금 정의에 없는 저장값은 검사에서 빼고 그대로 두며
(`patched_properties`), 모르는 키는 **보낸 칸에서만** 거절한다.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.shared.errors import code
from tests.api.conftest import Signed, import_file
from tests.api.test_datasource_core import FakeCore, _sync, sibling
from tests.api.test_datasource_refs import _by_key, _item, _parent_source, _with_parent
from tests.api.test_object_actions import PATH as ACTIONS
from tests.api.test_object_actions import tidy  # noqa: F401 — 행동을 지운다
from tests.api.test_ontology import _make_object, _make_property, _make_type

_ = sibling

UNDEFINED = code("ONTOLOGY", 20)


def _orphaned(client: TestClient, admin: Signed) -> tuple[str, dict[str, Any]]:
    """무게 · 메모가 있는 부품 하나 — 메모 속성을 지운다(값 「열두 개」 는 남는다)."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    _make_property(client, admin, part, key="memo", label="메모", data_type="text")
    bolt = _make_object(
        client,
        admin,
        part,
        key="P-1",
        label="볼트",
        properties={"weight": 1, "memo": "열두 개"},
    )
    gone = client.delete(f"/api/ontology/types/{part}/properties/memo", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    return part, bolt


def _properties(client: TestClient, who: Signed, part: str, object_id: str) -> Any:
    got = client.get(f"/api/objects/{part}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return got.json()["object"]["properties"]


def test_값이_남은_속성을_지워도_다른_칸을_수정하고_남은_값은_그대로다(
    client: TestClient, admin: Signed
) -> None:
    part, bolt = _orphaned(client, admin)
    path = f"/api/objects/{part}/{bolt['id']}"

    patched = client.patch(path, json={"properties": {"weight": 2}}, headers=admin.headers)
    assert patched.status_code == 200, patched.text
    assert patched.json()["properties"] == {"weight": 2, "memo": "열두 개"}

    # 화면의 수정 폼은 받은 값을 통째로 되보낸다 — 남은 값을 그대로 되보낸 것은 안 바꾼 것이다.
    resent = client.patch(
        path,
        json={"label": "볼트(수정)", "properties": {"weight": 3, "memo": "열두 개"}},
        headers=admin.headers,
    )
    assert resent.status_code == 200, resent.text
    assert resent.json()["properties"] == {"weight": 3, "memo": "열두 개"}

    # 모르는 키에 **새 값**을 보내는 것은 여전히 거절한다 — 남은 키든 처음 보는 키든.
    for sent in ({"memo": "다른 글"}, {"nokey": 1}):
        refused = client.patch(path, json={"properties": sent}, headers=admin.headers)
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"]["code"] == UNDEFINED
        assert next(iter(sent)) in refused.json()["error"]["message"]
    assert _properties(client, admin, part, bolt["id"]) == {"weight": 3, "memo": "열두 개"}

    # 고쳐도 남았으니, 같은 키로 정의를 되살리면 돌아온다.
    revived = client.post(
        f"/api/ontology/types/{part}/properties",
        json={"key": "memo", "label": "메모", "data_type": "text"},
        headers=admin.headers,
    )
    assert revived.status_code == 201, revived.text
    assert revived.json()["revived"] == 1


def test_남은_값은_null_로_비운다(client: TestClient, admin: Signed) -> None:
    part, bolt = _orphaned(client, admin)
    cleared = client.patch(
        f"/api/objects/{part}/{bolt['id']}",
        json={"properties": {"memo": None}},
        headers=admin.headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["properties"] == {"weight": 1}


def test_일괄_수정도_남은_값이_있는_객체를_바꾸고_남은_값은_둔다(
    client: TestClient, admin: Signed
) -> None:
    part, bolt = _orphaned(client, admin)
    body = {"ids": [bolt["id"]], "field": "properties.weight", "value": 5}
    planned = client.post(f"/api/objects/{part}/bulk-edit", json=body, headers=admin.headers)
    assert planned.status_code == 200, planned.text
    assert planned.json()["counts"]["change"] == 1, planned.json()["rows"]

    done = client.post(
        f"/api/objects/{part}/bulk-edit", json={**body, "apply": True}, headers=admin.headers
    )
    assert done.status_code == 200, done.text
    assert done.json()["applied"] is True
    assert _properties(client, admin, part, bolt["id"]) == {"weight": 5, "memo": "열두 개"}


def test_파일_입력도_남은_값이_있는_객체를_고치고_남은_값은_둔다(
    client: TestClient, admin: Signed
) -> None:
    part, bolt = _orphaned(client, admin)
    plan = import_file(client, admin, part, "key,weight\nP-1,7\n")
    assert plan["counts"]["update"] == 1 and plan["counts"]["error"] == 0, plan["rows"]

    done = import_file(client, admin, part, "key,weight\nP-1,7\n", apply=True)
    assert done["counts"]["update"] == 1, done
    assert _properties(client, admin, part, bolt["id"]) == {"weight": 7, "memo": "열두 개"}


@pytest.mark.usefixtures("tidy")
def test_행동_실행도_남은_값이_있는_객체에서_되고_남은_값은_둔다(
    client: TestClient, admin: Signed
) -> None:
    part, bolt = _orphaned(client, admin)
    made = client.post(
        ACTIONS,
        json={
            "type_slug": part,
            "key": "heavy",
            "label": "무겁게",
            "effects": [{"kind": "set", "field": "weight", "source": "const", "value": 9}],
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text

    ran = client.post(
        f"{ACTIONS}/objects/{bolt['id']}/heavy/run", json={"inputs": {}}, headers=admin.headers
    )
    assert ran.status_code == 200, ran.text
    assert _properties(client, admin, part, bolt["id"]) == {"weight": 9, "memo": "열두 개"}


def test_이력_되돌리기도_남은_값을_그대로_둔다(client: TestClient, admin: Signed) -> None:
    """되돌리기는 지금 정의의 칸만 그때 값으로 바꾼다 — 남은 값까지 걷으면 같은 키로 정의를
    되살려도 이 객체의 값만 안 돌아온다."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    _make_property(client, admin, part, key="memo", label="메모", data_type="text")
    bolt = _make_object(
        client,
        admin,
        part,
        key="P-1",
        label="볼트",
        properties={"weight": 1, "memo": "열두 개"},
    )
    path = f"/api/objects/{part}/{bolt['id']}"
    assert (
        client.patch(
            path, json={"properties": {"weight": 2}}, headers=admin.headers
        ).status_code
        == 200
    )
    gone = client.delete(f"/api/ontology/types/{part}/properties/memo", headers=admin.headers)
    assert gone.status_code == 204, gone.text

    history = client.get(f"{path}/history", headers=admin.headers).json()
    restored = client.post(
        f"{path}/restore", json={"entry_id": history[-1]["id"]}, headers=admin.headers
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["properties"] == {"weight": 1, "memo": "열두 개"}


def test_데이터_소스의_참조_채우기도_남은_값이_있는_객체를_채운다(
    client: TestClient, admin: Signed, sibling: FakeCore
) -> None:
    """참조 대기를 채우는 자리(`datasources._fill_refs`) — 예전에는 검사의 거절을 「못 찾음」
    으로 세어, 가리키는 것이 들어와도 그 칸은 계속 기다리다 오류로 올라갔다."""
    vendor = _with_parent(client, admin)
    _make_property(client, admin, vendor, key="memo", label="메모", data_type="text")
    sibling.items = [_item("V-001", "자식", "2026-09-01T00:00:00.000000Z", parent="V-404")]
    source = _parent_source(client, admin, vendor)
    first = _sync(client, admin, source["slug"])
    assert first["counts"]["refs_waiting"] == 1, first["counts"]

    child = _by_key(client, admin, vendor)["V-001"]
    noted = client.patch(
        f"/api/objects/{vendor}/{child['id']}",
        json={"properties": {"memo": "열두 개"}},
        headers=admin.headers,
    )
    assert noted.status_code == 200, noted.text
    gone = client.delete(
        f"/api/ontology/types/{vendor}/properties/memo", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text

    sibling.items.append(_item("V-404", "부모", "2026-09-03T00:00:00.000000Z"))
    sibling.as_of = "2026-09-03T12:00:00.000000Z"
    second = _sync(client, admin, source["slug"])
    assert second["counts"]["refs_resolved"] == 1, second["counts"]
    rows = _by_key(client, admin, vendor)
    assert rows["V-001"]["properties"] == {"parent": rows["V-404"]["id"], "memo": "열두 개"}
