"""함께 온 두 쓰기가 **같은 식별자 · 유일 값의 객체 둘**을 만들지 않는다(2026-12-05 점검).

확인(「이 식별자가 이미 있나」)과 넣기 사이에 잠금이 없었다 — 범위가 타입마다 달라 DB 유일
제약으로는 못 건다. 시간이 다 돼 다시 보낸 AI 의 POST 두 개가 둘 다 「없다」 를 보고 둘 다
넣었다. 이제 확인하기 전에 (타입, 범위, 값)을 잠근다(`objects/keylock.py`).

시험은 첫 요청을 **넣은 뒤 · 커밋하기 전**에 세워 두고 둘째를 보낸다. 잠그면 둘째는 첫째를
기다리고(그것을 DB 에서 본다), 첫째가 커밋한 뒤 확인에서 그 객체를 보고 409 다. 안 잠그면
둘째는 첫째의 커밋 전 객체를 못 보고 그대로 넣는다(201). 시각에 기대지 않는다.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.objects import humanedits, watches
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.shared import audit
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type

TAKEN_KEY = code("OBJECTS", 3)
TAKEN_VALUE = code("OBJECTS", 5)


def _post(client: TestClient, url: str, **kw: Any) -> httpx.Response:
    got: httpx.Response = client.post(url, **kw)
    return got


def _blocked_or_done(db: Session, worker: threading.Thread, seconds: float = 15.0) -> bool:
    """둘째가 **잠금을 기다리거나 끝날 때까지** — 기다렸으면 참."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not worker.is_alive():
            return False
        waiting = db.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                "AND pid <> pg_backend_pid()"
            )
        )
        db.rollback()
        if waiting:
            return True
        time.sleep(0.05)
    raise AssertionError("둘째 요청이 잠금에도 안 닿고 끝나지도 않았다")


def _race(
    monkeypatch: pytest.MonkeyPatch,
    db: Session,
    pause_at: tuple[Any, str],
    first: Callable[[], httpx.Response],
    second: Callable[[], httpx.Response],
    *,
    when: Callable[..., bool] = lambda *_a, **_kw: True,
) -> tuple[httpx.Response, httpx.Response, bool]:
    """첫 요청을 `pause_at`(커밋 직전에 부르는 함수)에서 세워 두고 둘째를 보낸다 — (첫째의 답,
    둘째의 답, 둘째가 기다렸나)."""
    owner, name = pause_at
    original = getattr(owner, name)
    gate, entered = threading.Event(), threading.Event()
    seen: list[int] = []

    def pausing(*args: Any, **kwargs: Any) -> Any:
        if when(*args, **kwargs) and not seen:
            seen.append(1)
            entered.set()
            assert gate.wait(30), "첫 요청을 풀지 않았다"
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, pausing)
    got: dict[str, httpx.Response] = {}
    one = threading.Thread(target=lambda: got.__setitem__("first", first()))
    two = threading.Thread(target=lambda: got.__setitem__("second", second()))
    one.start()
    try:
        assert entered.wait(30), "첫 요청이 세울 자리에 안 닿았다"
        two.start()
        waited = _blocked_or_done(db, two)
    finally:
        gate.set()
        one.join(timeout=30)
        if two.is_alive() or two.ident is not None:
            two.join(timeout=30)
    assert not one.is_alive() and not two.is_alive(), "요청이 끝나지 않았다"
    return got["first"], got["second"], waited


def _live(db: Session, type_slug: str, **where: Any) -> int:
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == type_slug))
    stmt = select(func.count()).where(
        ObjectInstance.type_id == type_id, ObjectInstance.deleted_at.is_(None)
    )
    for key, value in where.items():
        if key == "key":
            stmt = stmt.where(ObjectInstance.key == value)
        else:
            stmt = stmt.where(ObjectInstance.properties[key].astext == value)
    found = int(db.scalar(stmt) or 0)
    db.rollback()
    return found


def _part(client: TestClient, admin: Signed, **kw: Any) -> str:
    part = _make_type(client, admin, label="부품", key_policy="optional", **kw)
    _make_property(
        client, admin, part, key="serial", label="시리얼", data_type="text", unique=True
    )
    _make_property(client, admin, part, key="color", label="색", data_type="text")
    return part


def test_같은_식별자로_함께_만들면_하나만_서고_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    part = _part(client, admin)

    def create() -> httpx.Response:
        return _post(
            client,
            f"/api/objects/{part}",
            json={"workspace_slug": admin.workspace, "key": "B-1", "label": "볼트"},
            headers=admin.headers,
        )

    first, second, waited = _race(monkeypatch, db, (watches, "watch_own"), create, create)
    assert first.status_code == 201, first.text
    # 잠그지 않던 때는 둘째도 201 이었다 — 같은 식별자의 객체가 둘.
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == TAKEN_KEY
    assert waited, "둘째가 첫째를 기다려야 한다"
    assert _live(db, part, key="B-1") == 1


def test_같은_유일_값으로_함께_만들면_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    part = _part(client, admin)

    def create(label: str) -> Callable[[], httpx.Response]:
        return lambda: client.post(
            f"/api/objects/{part}",
            json={
                "workspace_slug": admin.workspace,
                "label": label,
                "properties": {"serial": "SN-1"},
            },
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch, db, (watches, "watch_own"), create("볼트"), create("너트")
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == TAKEN_VALUE
    assert waited
    assert _live(db, part, serial="SN-1") == 1


def test_다른_값끼리는_서로_기다리지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """잠금은 (타입, 범위, 값)마다다 — 다른 식별자를 만드는 둘째는 첫째를 기다리지 않는다."""
    part = _part(client, admin)

    def create(key: str) -> Callable[[], httpx.Response]:
        return lambda: client.post(
            f"/api/objects/{part}",
            json={"workspace_slug": admin.workspace, "key": key, "label": key},
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch, db, (watches, "watch_own"), create("B-1"), create("B-2")
    )
    assert (first.status_code, second.status_code) == (201, 201), (first.text, second.text)
    assert not waited


def test_두_객체를_함께_같은_유일_값으로_고치면_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    part = _part(client, admin)
    bolt = _make_object(client, admin, part, label="볼트", properties={"serial": "SN-1"})
    nut = _make_object(client, admin, part, label="너트", properties={"serial": "SN-2"})

    def patch(object_id: str) -> Callable[[], httpx.Response]:
        return lambda: client.patch(
            f"/api/objects/{part}/{object_id}",
            json={"properties": {"serial": "SN-9"}},
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch, db, (humanedits, "record"), patch(bolt["id"]), patch(nut["id"])
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == TAKEN_VALUE
    assert waited
    assert _live(db, part, serial="SN-9") == 1


def test_범위가_부서인_타입은_고칠_때도_그_부서의_값을_잠근다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    part = _part(client, admin, key_scope="workspace")
    bolt = _make_object(client, admin, part, key="B-1", label="볼트")
    nut = _make_object(client, admin, part, key="N-1", label="너트")

    def patch(object_id: str) -> Callable[[], httpx.Response]:
        return lambda: client.patch(
            f"/api/objects/{part}/{object_id}", json={"key": "X-1"}, headers=admin.headers
        )

    first, second, waited = _race(
        monkeypatch, db, (humanedits, "record"), patch(bolt["id"]), patch(nut["id"])
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == TAKEN_KEY
    assert waited
    assert _live(db, part, key="X-1") == 1


def test_행으로_넣기를_함께_두_번_보내도_하나만_선다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MCP 의 행으로 넣기가 시간이 다 돼 다시 보낸 모양 — 둘째는 첫째가 끝난 뒤 계획을 세워
    첫째가 만든 것을 「그대로」 로 본다."""
    part = _part(client, admin)
    rows = [
        {"key": "B-1", "label": "볼트", "serial": "SN-1"},
        {"key": "B-2", "label": "너트", "serial": "SN-2"},
    ]

    def load() -> httpx.Response:
        return _post(
            client,
            f"/api/objects/{part}/import-rows",
            json={"rows": rows, "workspace_slug": admin.workspace, "apply": True},
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch,
        db,
        (audit, "record"),
        load,
        load,
        when=lambda *_a, **kw: kw.get("action") == "object.import",
    )
    assert first.status_code == 200 and first.json()["applied"] is True, first.text
    assert second.status_code == 200, second.text
    assert [one["action"] for one in second.json()["rows"]] == ["unchanged", "unchanged"]
    assert waited
    assert _live(db, part, key="B-1") == 1
    assert _live(db, part, key="B-2") == 1


def _create_paused(
    client: TestClient, admin: Signed, part: str, **body: Any
) -> Callable[[], httpx.Response]:
    """첫째 — 만들기(지켜보기를 켜는 자리, 커밋 직전에서 세운다)."""
    return lambda: client.post(
        f"/api/objects/{part}",
        json={"workspace_slug": admin.workspace, **body},
        headers=admin.headers,
    )


def test_일괄_수정의_유일_칸도_함께_만든_값과_겹치지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    part = _part(client, admin)
    bolt = _make_object(client, admin, part, label="볼트", properties={"serial": "SN-1"})

    def bulk_edit() -> httpx.Response:
        return _post(
            client,
            f"/api/objects/{part}/bulk-edit",
            json={
                "ids": [bolt["id"]],
                "field": "properties.serial",
                "value": "SN-7",
                "apply": True,
            },
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch,
        db,
        (watches, "watch_own"),
        _create_paused(client, admin, part, label="너트", properties={"serial": "SN-7"}),
        bulk_edit,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    # 잠그지 않던 때는 「바뀜」 으로 적용해 SN-7 이 둘이었다.
    assert second.json()["applied"] is False, second.text
    assert [one["action"] for one in second.json()["rows"]] == ["error"]
    assert waited
    assert _live(db, part, serial="SN-7") == 1


def test_되돌리기도_함께_만든_식별자와_겹치지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.api.test_history import _history

    part = _part(client, admin)
    bolt = _make_object(client, admin, part, key="B-1", label="볼트")
    renamed = client.patch(
        f"/api/objects/{part}/{bolt['id']}", json={"key": "B-2"}, headers=admin.headers
    )
    assert renamed.status_code == 200, renamed.text
    first_entry = _history(client, admin, part, bolt["id"])[-1]

    def restore() -> httpx.Response:
        return _post(
            client,
            f"/api/objects/{part}/{bolt['id']}/restore",
            json={"entry_id": first_entry["id"]},
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch,
        db,
        (watches, "watch_own"),
        _create_paused(client, admin, part, key="B-1", label="새 볼트"),
        restore,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == TAKEN_KEY
    assert waited
    assert _live(db, part, key="B-1") == 1


def test_옮기기는_계획과_적용_사이에_대상에_든_같은_식별자를_본다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _make_type(client, admin, label="협력사", key_policy="optional")
    target = _make_type(client, admin, label="공급사", key_policy="optional")
    _make_object(client, admin, source, key="V-1", label="대한")

    def move() -> httpx.Response:
        return _post(
            client,
            f"/api/ontology/types/{source}/move",
            json={"to": target, "apply": True},
            headers=admin.headers,
        )

    first, second, waited = _race(
        monkeypatch,
        db,
        (watches, "watch_own"),
        _create_paused(client, admin, target, key="V-1", label="대한(공급)"),
        move,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text
    # 잠그지 않던 때는 계획이 커밋 전의 V-1 을 못 보고 옮겨, 대상에 V-1 이 둘이었다.
    assert second.json()["applied"] is False, second.text
    assert any("같은 식별자" in one for one in second.json()["errors"]), second.text
    assert waited
    assert _live(db, target, key="V-1") == 1


def test_검토함의_지워진_것_바꾸기도_유일_참조_칸이_겹치지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """유일한 참조 칸의 「지워진 것을 가리키는 칸」 을 새 객체로 바꾸는 사이에, 같은 새 객체를
    가리키는 객체가 함께 만들어진다."""
    from tests.api.test_review import _apply, _delete_quietly, _items, _plan

    vendor = _make_type(client, admin, "vendor", label="공급사", key_policy="optional")
    part = _make_type(client, admin, "part", label="부품", key_policy="optional")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
        unique=True,
    )
    old = _make_object(client, admin, vendor, label="ACME")
    _make_object(client, admin, part, label="볼트", properties={"vendor": old["id"]})
    _delete_quietly(db, old["id"])
    fresh = _make_object(client, admin, vendor, label="ACME")
    (item,) = _items(client, admin, kind="broken_ref", type=part)["items"]
    plan = _plan(
        client,
        admin,
        decisions=[
            {
                "kind": "broken_ref",
                "item_id": item["id"],
                "action": "choose",
                "value": fresh["id"],
            }
        ],
    )
    assert plan["outcomes"][0]["status"] == "apply", plan

    first, second, waited = _race(
        monkeypatch,
        db,
        (watches, "watch_own"),
        _create_paused(client, admin, part, label="너트", properties={"vendor": fresh["id"]}),
        lambda: _apply(client, admin, plan),
    )
    assert first.status_code == 201, first.text
    assert waited
    # 잠그지 않던 때는 둘 다 새 ACME 를 가리켰다.
    assert _live(db, part, vendor=fresh["id"]) == 1, second.text
