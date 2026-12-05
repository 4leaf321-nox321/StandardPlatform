"""멱등 키 — 같은 만들기를 두 번 보내도 객체는 하나(ADR 0107).

**시간이 다 돼 다시 보낸 AI 의 만들기가 같은 기록 둘을 만들지 않나, 키를 잘못 다시 쓰면 말하나,
함께 온 둘도 하나만 만드나, 실패한 만들기는 키를 남기지 않나, 24시간 뒤에는 지워지나.**

식별자가 없는 기록 타입으로 시험한다 — 식별자가 있으면 두 번째는 키 없이도 409 로 막힌다
(`keylock`). 막을 것이 없는 곳이 이 기능의 자리다.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.modules.objects import idempotency, watches
from app.modules.objects.models import IdempotencyKey, ObjectInstance
from app.modules.ontology.models import ObjectType
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_property, _make_type

OTHER_BODY = code("OBJECTS", 168)
GONE_SINCE = code("OBJECTS", 169)
BAD_KEY = code("OBJECTS", 170)


def _log(client: TestClient, admin: Signed) -> str:
    """식별자 없는 기록 타입 — 같은 것을 두 번 넣어도 막을 것이 없다."""
    slug = _make_type(client, admin, label="시험 기록", usage="log", key_policy="none")
    _make_property(client, admin, slug, key="result", label="결과", data_type="text")
    return slug


def _create(
    client: TestClient, who: Signed, type_slug: str, key: str | bytes | None, **body: Any
) -> httpx.Response:
    headers: dict[str, str | bytes] = dict(who.headers)
    if key is not None:
        headers["Idempotency-Key"] = key
    payload = {"workspace_slug": who.workspace, "label": "12월 5일 시험", **body}
    got: httpx.Response = client.post(
        f"/api/objects/{type_slug}", json=payload, headers=headers
    )
    return got


def _count(db: Session, type_slug: str) -> int:
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == type_slug))
    found = int(
        db.scalar(
            select(func.count()).where(
                ObjectInstance.type_id == type_id, ObjectInstance.deleted_at.is_(None)
            )
        )
        or 0
    )
    db.rollback()
    return found


def test_같은_키로_다시_보내면_새로_만들지_않고_처음_것을_돌려준다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    log = _log(client, admin)
    first = _create(client, admin, log, "k-1", properties={"result": "합격"})
    assert first.status_code == 201, first.text
    assert idempotency.REPLAYED_HEADER not in first.headers

    # 같은 내용 — 속성의 차례가 달라도, 비운 기본값을 안 보내도 같은 내용이다.
    again = _create(client, admin, log, "k-1", properties={"result": "합격"}, description="")
    assert again.status_code == 201, again.text
    assert again.headers[idempotency.REPLAYED_HEADER] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["properties"] == {"result": "합격"}
    assert _count(db, log) == 1

    # 키가 없으면 지금까지와 같다 — 같은 기록이 또 생긴다(그래서 키가 있다).
    assert _create(client, admin, log, None).status_code == 201
    assert _create(client, admin, log, None).status_code == 201
    assert _count(db, log) == 3


def test_같은_키로_다른_내용을_보내면_422_로_말한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    log = _log(client, admin)
    first = _create(client, admin, log, "k-2", properties={"result": "합격"})
    assert first.status_code == 201, first.text

    other = _create(client, admin, log, "k-2", properties={"result": "불합격"})
    assert other.status_code == 422, other.text
    error = other.json()["error"]
    assert error["code"].endswith(OTHER_BODY)
    assert error["details"]["object_id"] == first.json()["id"]
    assert _count(db, log) == 1


def test_키는_그_사람의_것이다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """다른 사람이 같은 키를 써도 서로 모른다 — 남의 객체를 돌려주지 않는다."""
    log = _log(client, admin)
    mine = _create(client, admin, log, "same")
    theirs = _create(client, member, log, "same")
    assert mine.status_code == 201 and theirs.status_code == 201, theirs.text
    assert mine.json()["id"] != theirs.json()["id"]
    assert idempotency.REPLAYED_HEADER not in theirs.headers
    assert _count(db, log) == 2


def test_처음_만든_것을_지웠으면_409_로_말하고_다시_만들지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    log = _log(client, admin)
    first = _create(client, admin, log, "k-3")
    assert first.status_code == 201, first.text
    gone = client.delete(f"/api/objects/{log}/{first.json()['id']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text

    again = _create(client, admin, log, "k-3")
    assert again.status_code == 409, again.text
    error = again.json()["error"]
    assert error["code"].endswith(GONE_SINCE)
    assert error["details"]["object_id"] == first.json()["id"]
    assert error["details"]["deleted_at"]
    assert _count(db, log) == 0
    # 새 키면 만든다.
    assert _create(client, admin, log, "k-3b").status_code == 201


def test_실패한_만들기는_키를_남기지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """정의에 없는 칸으로 거절된 뒤 고쳐서 **같은 키로** 보내면 만든다 — 실패가 키를 차지하면
    고친 요청이 「다른 내용」 으로 거절된다."""
    log = _log(client, admin)
    bad = _create(client, admin, log, "k-4", properties={"없는칸": 1})
    assert bad.status_code == 422, bad.text
    fixed = _create(client, admin, log, "k-4", properties={"result": "합격"})
    assert fixed.status_code == 201, fixed.text
    assert idempotency.REPLAYED_HEADER not in fixed.headers
    assert _count(db, log) == 1


@pytest.mark.parametrize(
    "key",
    ["", "has space", "한글키".encode(), "x" * 201],
    ids=["empty", "space", "non-ascii", "too-long"],
)
def test_키의_모양이_아니면_422(client: TestClient, admin: Signed, key: str | bytes) -> None:
    log = _log(client, admin)
    got = _create(client, admin, log, key)
    assert got.status_code == 422, got.text
    assert got.json()["error"]["code"].endswith(BAD_KEY)


def test_함께_온_같은_키는_하나만_만든다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """시간이 다 되기 직전에 다시 보낸 둘 — 첫째를 **넣은 뒤 · 커밋하기 전**에 세워 두고 둘째를
    보낸다. 키를 잠그면 둘째는 첫째를 기다렸다가 그 객체를 돌려받는다. 안 잠그면 둘째는 첫째의
    커밋 전 키를 못 보고 하나를 더 만든다."""
    log = _log(client, admin)
    original = watches.watch_own
    gate, entered = threading.Event(), threading.Event()
    paused: list[int] = []

    def pausing(*args: Any, **kwargs: Any) -> Any:
        if not paused:
            paused.append(1)
            entered.set()
            assert gate.wait(30), "첫 요청을 풀지 않았다"
        return original(*args, **kwargs)

    monkeypatch.setattr(watches, "watch_own", pausing)
    got: dict[str, httpx.Response] = {}
    one = threading.Thread(
        target=lambda: got.__setitem__("first", _create(client, admin, log, "k-5"))
    )
    two = threading.Thread(
        target=lambda: got.__setitem__("second", _create(client, admin, log, "k-5"))
    )
    one.start()
    waited = False
    try:
        assert entered.wait(30), "첫 요청이 세울 자리에 안 닿았다"
        two.start()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and two.is_alive():
            waiting = db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event = 'advisory' "
                    "AND pid <> pg_backend_pid()"
                )
            )
            db.rollback()
            if waiting:
                waited = True
                break
            time.sleep(0.05)
    finally:
        gate.set()
        one.join(timeout=30)
        two.join(timeout=30)
    assert not one.is_alive() and not two.is_alive(), "요청이 끝나지 않았다"
    first, second = got["first"], got["second"]
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert waited, "둘째가 첫째의 키 잠금을 기다려야 한다"
    assert second.json()["id"] == first.json()["id"]
    assert second.headers[idempotency.REPLAYED_HEADER] == "true"
    assert _count(db, log) == 1


def test_24시간이_지난_키는_워커가_지우고_그_뒤에는_처음으로_읽는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    log = _log(client, admin)
    first = _create(client, admin, log, "k-6")
    assert first.status_code == 201, first.text
    fresh = _create(client, admin, log, "k-7")
    assert fresh.status_code == 201, fresh.text
    # k-6 만 하루 넘게 묵힌다.
    db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.key == "k-6")
        .values(
            created_at=datetime.now(UTC) - timedelta(hours=idempotency.KEEP_HOURS, minutes=1)
        )
    )
    db.commit()

    # 정리 전이라도 묵은 키는 처음으로 읽는다 — 새로 만든다.
    again = _create(client, admin, log, "k-6")
    assert again.status_code == 201, again.text
    assert idempotency.REPLAYED_HEADER not in again.headers
    assert again.json()["id"] != first.json()["id"]

    db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.key == "k-6")
        .values(
            created_at=datetime.now(UTC) - timedelta(hours=idempotency.KEEP_HOURS, minutes=1)
        )
    )
    db.commit()
    assert idempotency.purge(db) >= 1
    db.commit()
    left = set(
        db.scalars(select(IdempotencyKey.key).where(IdempotencyKey.key.in_(["k-6", "k-7"])))
    )
    db.rollback()
    assert left == {"k-7"}


def test_남의_부서로_옮겨진_객체는_다시_보내도_그_id_와_지운_때를_싣지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    department_scope: None,
) -> None:
    """만든 뒤 남의 부서로 옮겨졌으면 그 부서의 일이다 — 키를 다시 쓴 사람에게 그 객체의
    id · 지운 때가 새지 않는다(2026-12-06 검토)."""
    from app.modules.workspaces.models import Workspace

    log = _log(client, admin)
    first = _create(client, member, log, "k-8", properties={"result": "합격"})
    assert first.status_code == 201, first.text
    other = f"other-{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/workspaces", json={"slug": other, "name": "남의 부서"}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    other_id = db.scalar(select(Workspace.id).where(Workspace.slug == other))
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(first.json()["id"]))
        .values(owner_workspace_id=other_id)
    )
    db.commit()

    again = _create(client, member, log, "k-8", properties={"result": "합격"})
    assert again.status_code == 409, again.text
    assert again.json()["error"]["details"] == {"object_id": None, "deleted_at": None}
    other_body = _create(client, member, log, "k-8", properties={"result": "불합격"})
    assert other_body.status_code == 422, other_body.text
    assert other_body.json()["error"]["details"] == {"object_id": None}
