"""데이터 소스의 **삭제 표식**(`deleted`) — 분명한 참값만 삭제로 읽고, 한꺼번에 너무 많으면
멈추고, 다시 산 행으로 오면 되살린다(2026-12-19 점검 D1).

CSV 는 값이 모두 글자다. 무덤을 파이썬 참거짓으로 가르면 `"false"` · `"0"` · `"N"` 도 참이라,
원천이 연동 지침서 §3.2(「지운 것은 `deleted: true` 로」 · 「늘리는 것은 자유」)대로
`deleted` 열을 더하고 산 행에 `false` 를 적은 날, 그 소스의 객체가 값 하나 안 바뀐 채 전부
사용 중지됐다. 그 길에는 「이번에 안 온 것」 의 멈춤(`too_many_gone`)도, 되살릴
표식(`_datasource`)도, 계획의 수도 없었다.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.datasources import services
from app.modules.datasources.models import DataSource
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.shared import audit
from app.shared.text import compare_key
from tests.api.conftest import Signed
from tests.api.test_datasource_core import FakeCore
from tests.api.test_datasource_core import _rows as _core_rows
from tests.api.test_datasource_core import _source as _core_source
from tests.api.test_datasource_core import _sync as _core_sync
from tests.api.test_datasource_core import _vendor_type as _core_vendor_type
from tests.api.test_datasources import _bare, _by_key, _source, _sync
from tests.api.test_ontology import _make_type


def _parts(count: int = 12) -> list[dict[str, str]]:
    return [{"VendorNo": f"P-{n:03}", "Name": f"부품 {n}"} for n in range(1, count + 1)]


PARTS = _parts()


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    columns = list(dict.fromkeys(name for one in rows for name in one)) or ["VendorNo", "Name"]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buffer.getvalue(), encoding="utf-8")


@pytest.fixture
def shared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """공유 폴더 — 파일 소스는 허용 폴더(`DATASOURCE_DIR`) 아래만 읽는다."""
    monkeypatch.setattr(get_settings(), "datasource_dir", tmp_path)
    return tmp_path


def _parts_source(
    client: TestClient, admin: Signed, shared: Path, rows: list[dict[str, str]], **kw: Any
) -> tuple[str, str, Path]:
    """공유 폴더의 parts.csv 를 받는 파일 소스 — `(타입 slug, 소스 slug, 파일)`. 그 행을 먼저
    넣어 둔다(아직 `deleted` 열이 없다)."""
    vendor = _make_type(client, admin, label="부품", key_policy="optional")
    path = shared / f"parts_{uuid.uuid4().hex[:6]}.csv"
    _write(path, rows)
    source = _source(
        client, admin, vendor, kind="file", base_url="", entity_set=path.name, **_bare(**kw)
    )
    first = _sync(client, admin, source["slug"], apply=True).json()
    assert first["run"]["status"] == "ok" and first["counts"]["create"] == len(rows), first
    return vendor, source["slug"], path


def _stopped(client: TestClient, admin: Signed, vendor: str) -> list[str]:
    return sorted(
        key
        for key, one in _by_key(client, admin, vendor).items()
        if one["status"] == "deprecated"
    )


def _stops(db: Session, object_id: str) -> list[dict[str, Any]]:
    """그 객체를 사용 중지로 바꾼 기록의 `changes` — 오래된 것부터."""
    db.expire_all()
    rows = db.scalars(
        select(AuditEntry)
        .where(
            AuditEntry.target_table == "objects",
            AuditEntry.target_id == uuid.UUID(object_id),
            AuditEntry.changes.op("?")("status"),
        )
        .order_by(AuditEntry.seq)
    )
    return [
        dict(one.changes)
        for one in rows
        if (one.changes.get("status") or {}).get("after") == "deprecated"
    ]


def test_삭제_표식은_분명한_참값만_사용_중지로_읽는다(
    client: TestClient, admin: Signed, shared: Path, db: Session
) -> None:
    """`false` · `0` · `N` · `no` · 빈 칸은 산 행이다. 읽지 못한 값(`삭제됨`)도 산 행으로 보고
    그 까닭을 기록에 남긴다 — 짐작으로 사용 중지하면 되돌릴 사람이 왜 그랬는지 모른다."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS)
    marks = {
        "P-001": "false",
        "P-002": "0",
        "P-003": "N",
        "P-004": "",
        "P-005": "False",
        "P-006": "no",
        "P-007": "true",
        "P-008": "Y",
        "P-009": "1",
        "P-010": "삭제됨",
    }
    _write(path, [{**one, "deleted": marks.get(one["VendorNo"], "")} for one in PARTS])

    planned = _sync(client, admin, slug).json()
    assert planned["run"]["status"] == "planned", planned["run"]
    # 계획에도 삭제 표식으로 사용 중지할 수가 나온다 — 적용 전에 사람이 본다.
    assert planned["counts"].get("deprecated") == 3, planned["counts"]
    assert _stopped(client, admin, vendor) == []

    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["deprecated"] == 3, done["counts"]
    assert _stopped(client, admin, vendor) == ["P-007", "P-008", "P-009"]
    unread = [one for one in done["errors"] if "참/거짓으로 읽지 못한" in one]
    assert len(unread) == 1 and "1건" in unread[0] and "「삭제됨」" in unread[0], done[
        "errors"
    ]

    # 이 소스가 삭제 표식으로 중지했다는 표식이 기록에 남는다 — 나중에 되살릴 근거다.
    stopped = _by_key(client, admin, vendor)["P-007"]["id"]
    marked = _stops(db, stopped)
    assert [one.get(services.MARK) for one in marked] == [{"slug": slug, "why": "deleted"}]


def test_삭제_표식이_한꺼번에_절반_넘으면_사용_중지하지_않고_멈춘다(
    client: TestClient, admin: Signed, shared: Path
) -> None:
    """산 행까지 삭제 표식을 참으로 보내면(열의 뜻을 거꾸로 적음 · 기본값을 잘못 채움) 그
    소스의 객체가 전부 사용 중지됐다 — 「이번에 안 온 것」 의 멈춤이 이 길에는 없었다."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS)
    _write(path, [{**one, "deleted": "true"} for one in PARTS])

    planned = _sync(client, admin, slug).json()
    assert planned["run"]["status"] == "planned", planned["run"]
    assert planned["counts"].get("gone_held_back") == 12, planned["counts"]
    assert not planned["counts"].get("deprecated"), planned["counts"]
    assert any("적용해도 사용 중지하지 않고" in one for one in planned["errors"])

    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "failed", done["run"]
    assert done["counts"]["gone_held_back"] == 12 and done["counts"]["deprecated"] == 0
    assert any("삭제 표식" in one and "절반이 넘거나 전부라" in one for one in done["errors"])
    assert _stopped(client, admin, vendor) == []


def test_계획의_멈춤_판단은_이번에_새로_만들_것까지_세어_적용과_같다(
    client: TestClient, admin: Signed, shared: Path
) -> None:
    """둘뿐이던 소스가 그 둘을 삭제 표식으로 보내며 새 행 열을 함께 보냈다. 적용은 새로 만든
    열까지 이 소스와 연결된 객체로 세어(열둘 중 둘) 사용 중지한다 — 계획도 같은 판단을 보여야
    사람이 계획을 믿고 적용한다(그 열을 빼고 세면 「둘 중 둘」 이라 멈춘다고 말한다)."""
    vendor, slug, path = _parts_source(client, admin, shared, _parts(2))
    _write(
        path,
        [{**one, "deleted": "true"} for one in _parts(2)]
        + [one for one in _parts(12) if one["VendorNo"] > "P-002"],
    )

    planned = _sync(client, admin, slug).json()
    assert planned["counts"]["create"] == 10, planned["counts"]
    assert planned["counts"].get("deprecated") == 2, planned["counts"]
    assert not planned["counts"].get("gone_held_back"), planned["counts"]

    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["deprecated"] == 2, done["counts"]
    assert _stopped(client, admin, vendor) == ["P-001", "P-002"]


def test_삭제_표식과_안_온_것을_함께_세고_한_번만_사용_중지한다(
    client: TestClient, admin: Signed, shared: Path, db: Session
) -> None:
    """「이번에 안 온 것을 사용 중지」 를 켠 소스 — 삭제 표식으로 온 행은 산 행이 아니라 「안
    온 것」 에도 들어, 같은 객체를 두 번 사용 중지로 적고 두 번 셌다."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS, deprecate_missing=True)
    sent = [
        {**one, "deleted": "true" if one["VendorNo"] == "P-011" else ""}
        for one in PARTS
        if one["VendorNo"] != "P-012"
    ]
    _write(path, sent)

    planned = _sync(client, admin, slug).json()
    assert planned["counts"].get("deprecated") == 2, planned["counts"]
    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["deprecated"] == 2, done["counts"]
    by_key = _by_key(client, admin, vendor)
    assert _stopped(client, admin, vendor) == ["P-011", "P-012"]
    assert [one[services.MARK]["why"] for one in _stops(db, by_key["P-011"]["id"])] == [
        "deleted"
    ]
    assert [one[services.MARK]["why"] for one in _stops(db, by_key["P-012"]["id"])] == [
        "missing"
    ]


def test_삭제_표식과_안_온_것을_합쳐_절반_넘으면_멈춘다(
    client: TestClient, admin: Signed, shared: Path
) -> None:
    """스물 가운데 삭제 표식 일곱 · 안 온 것 다섯 — 따로 보면 둘 다 문턱(열 건 · 절반) 아래라
    삭제 표식 일곱이 먼저 사용 중지됐다. 합쳐 열둘이면 멈춘다."""
    rows = _parts(20)
    vendor, slug, path = _parts_source(client, admin, shared, rows, deprecate_missing=True)
    _write(
        path,
        [
            {**one, "deleted": "true" if one["VendorNo"] <= "P-007" else ""}
            for one in rows
            if one["VendorNo"] < "P-016"
        ],
    )
    held = _sync(client, admin, slug, apply=True).json()
    assert held["run"]["status"] == "failed", held["run"]
    assert held["counts"]["gone_held_back"] == 12 and held["counts"]["deprecated"] == 0
    assert any("삭제 표식 7건 · 오지 않음 5건" in one for one in held["errors"]), held[
        "errors"
    ]
    assert _stopped(client, admin, vendor) == []


def test_사용_중지할_것은_id_로만_고른다(
    client: TestClient, admin: Signed, shared: Path, db: Session
) -> None:
    """계획(화면 「계획」 · MCP `apply=false` · 오류로 적용 못 한 실행)도 사용 중지할 수를
    고른다 — 그 고르기가 객체를 ORM 으로 읽으면, 「이번에 안 온 것을 사용 중지」 를 켠 소스는
    계획마다 이 소스와 연결된 객체를 전부 읽는다(수만 있으면 된다). 적용은 고른 것만 객체로
    읽어 사용 중지한다. NUL 이 든 삭제 표식 식별자는 쥔 객체가 있을 수 없다 — DB 에 물으면
    질의째 거절돼 동기화가 멈췄다."""
    vendor, slug, _path = _parts_source(client, admin, shared, PARTS, deprecate_missing=True)
    object_type = db.scalar(select(ObjectType).where(ObjectType.slug == vendor))
    source = db.scalar(select(DataSource).where(DataSource.slug == slug))
    assert object_type is not None and source is not None

    sent: list[str] = []

    def keep(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        sent.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", keep)
    try:
        gone = services._gone(
            db,
            object_type,
            source,
            [
                {"VendorNo": "P-001", "deleted": True},
                {"VendorNo": "P-\x00999", "deleted": True},
            ],
            "VendorNo",
            seen={compare_key(one["VendorNo"]) for one in PARTS[3:]},
            seen_ids=set(),
        )
    finally:
        event.remove(engine, "before_cursor_execute", keep)
    assert sent and not [one for one in sent if "objects.properties" in one], sent
    by_key = _by_key(client, admin, vendor)
    assert gone.deleted == {uuid.UUID(by_key["P-001"]["id"]): ""}
    assert sorted(gone.missing) == sorted(
        uuid.UUID(by_key[key]["id"]) for key in ("P-002", "P-003")
    )
    assert gone.held_back == 0


def test_사람이_합친_객체는_한_식별자가_삭제_표식이어도_다른_식별자가_오면_쓴다(
    client: TestClient, admin: Signed, shared: Path
) -> None:
    """같은 소스에서 온 둘을 사람이 합치면 이긴 쪽이 이 소스의 외부 식별자를 둘 갖는다. 그중
    하나만 삭제 표식으로 오고 다른 하나는 산 행으로 오면 산 것이 이긴다 — 예전에는 방금 산
    행으로 고친 그 객체를 삭제 표식 하나로 사용 중지했다(같은 키의 무덤과 산 행처럼)."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS)
    before = _by_key(client, admin, vendor)
    merged = client.post(
        f"/api/objects/{vendor}/{before['P-002']['id']}/merge",
        json={"into": before["P-001"]["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    _write(
        path,
        [{**one, "deleted": "true" if one["VendorNo"] == "P-002" else ""} for one in PARTS],
    )
    planned = _sync(client, admin, slug).json()
    assert not planned["counts"].get("deprecated"), planned["counts"]
    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["deprecated"] == 0, done["counts"]
    assert _stopped(client, admin, vendor) == []


def test_삭제_표식으로_중지된_것이_산_행으로_다시_오면_되살린다(
    client: TestClient, admin: Signed, shared: Path
) -> None:
    """삭제 표식으로 사용 중지할 때 이 소스의 표식을 남기지 않아, 원천이 그 행을 다시 산 것으로
    보내도 상태를 대응하지 않는 소스는 되돌릴 길이 없었다. 사람이 그 뒤에 상태를 바꿨으면 그
    결정이 이긴다."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS)
    _write(
        path,
        [
            {**one, "deleted": "true" if one["VendorNo"] in ("P-007", "P-008") else ""}
            for one in PARTS
        ],
    )
    assert _sync(client, admin, slug, apply=True).json()["counts"]["deprecated"] == 2
    # 사람이 P-008 을 다시 쓰다가 중지한다 — 그 결정은 원천이 이기지 않는다.
    by_key = _by_key(client, admin, vendor)
    for status in ("active", "deprecated"):
        changed = client.patch(
            f"/api/objects/{vendor}/{by_key['P-008']['id']}",
            json={"status": status},
            headers=admin.headers,
        )
        assert changed.status_code == 200, changed.text

    _write(path, [{**one, "deleted": ""} for one in PARTS])
    back = _sync(client, admin, slug, apply=True).json()
    assert back["run"]["status"] == "ok", back["run"]
    assert back["counts"].get("revived") == 1, back["counts"]
    assert _stopped(client, admin, vendor) == ["P-008"]
    history = client.get(
        f"/api/objects/{vendor}/{by_key['P-007']['id']}/history", headers=admin.headers
    ).json()
    assert any("다시 나타나" in (one["reason"] or "") for one in history)


def test_삭제_표식을_잘못_읽어_중지됐던_것은_고친_판의_다음_동기화에서_되살아난다(
    client: TestClient, admin: Signed, shared: Path, db: Session
) -> None:
    """고치기 전의 판은 삭제 표식으로 중지할 때 표식 없이 사유 글만 남겼다 — 그 글로 가려,
    `false` 를 삭제로 읽어 중지된 객체가 원천을 그대로 둔 채 다음 동기화에서 다시 쓰는 것으로
    돌아온다. 고치기 전에 그 객체를 사람이 다시 만졌으면 그대로다."""
    vendor, slug, path = _parts_source(client, admin, shared, PARTS)
    _write(path, [{**one, "deleted": "false"} for one in PARTS])
    name = client.get(f"/api/datasources/{slug}", headers=admin.headers).json()["name"]
    # 고치기 전의 판이 남긴 모양 그대로 — 상태만 바꾸고, 기록에는 사유 글뿐이다.
    by_key = _by_key(client, admin, vendor)
    for key, one in by_key.items():
        row = db.get(ObjectInstance, uuid.UUID(one["id"]))
        assert row is not None
        row.status = "deprecated"
        audit.record(
            db,
            action="object.update",
            actor=None,
            target_table="objects",
            target_id=row.id,
            target_label=f"{vendor}:{row.label}",
            workspace_id=row.owner_workspace_id,
            changes={"status": {"before": "active", "after": "deprecated"}},
            reason=(
                f"{name} 에서 「P-001」 에 합쳐져 사용 중지로 표시"
                if key == "P-002"
                else f"{name} 에서 지워져 사용 중지로 표시"
            ),
        )
    db.commit()
    # 사람이 P-012 를 그 뒤에 다시 중지로 적었다(이력의 마지막 상태 변경이 사람의 것).
    touched = client.patch(
        f"/api/objects/{vendor}/{by_key['P-012']['id']}",
        json={"status": "active"},
        headers=admin.headers,
    )
    assert touched.status_code == 200, touched.text
    touched = client.patch(
        f"/api/objects/{vendor}/{by_key['P-012']['id']}",
        json={"status": "deprecated"},
        headers=admin.headers,
    )
    assert touched.status_code == 200, touched.text

    done = _sync(client, admin, slug, apply=True).json()
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"].get("revived") == 11, done["counts"]
    assert done["counts"]["deprecated"] == 0, done["counts"]
    assert _stopped(client, admin, vendor) == ["P-012"]


# --- 형제 코어 — 봉투의 참/거짓, 지난번 이후만 -----------------------------------------


@pytest.fixture
def sibling() -> Iterator[FakeCore]:
    fake = FakeCore()
    services.transport = httpx.MockTransport(fake)
    try:
        yield fake
    finally:
        services.transport = None


def test_형제_코어의_삭제_표식은_전부여도_멈추지_않는다(
    client: TestClient, admin: Signed, sibling: FakeCore, db: Session
) -> None:
    """형제 코어는 지난번 이후 지워진 것만 삭제 표식으로 온다 — 두 건짜리 타입에서 두 건이 다
    지워지는 것도 정상이고, 봉투의 참/거짓이라 잘못 읽힐 일도 없다. 멈추면 그 표식은 다시 오지
    않아(수신 기준 시각이 넘어간다) 영영 사용 중지되지 않는다. 다시 살린 것은 봉투의 상태가
    돌린다(`with_core_envelope`) — 기록에는 이 소스의 표식이 남는다."""
    vendor = _core_vendor_type(client, admin)
    source = _core_source(client, admin, vendor)
    assert _core_sync(client, admin, source["slug"])["counts"]["create"] == 2

    for one in sibling.items:
        one.update(deleted=True, properties={}, updated_at="2026-09-04T00:00:00.000000Z")
    sibling.as_of = "2026-09-04T12:00:00.000000Z"
    done = _core_sync(client, admin, source["slug"])
    assert done["run"]["status"] == "ok", done["run"]
    assert done["counts"]["deprecated"] == 2 and "gone_held_back" not in done["counts"]
    assert _core_rows(client, admin, vendor) == {"V-001": "deprecated", "V-002": "deprecated"}
    listed = client.get(f"/api/objects/{vendor}", headers=admin.headers).json()["items"]
    stopped = next(one["id"] for one in listed if one["key"] == "V-001")
    assert [one.get(services.MARK) for one in _stops(db, stopped)] == [
        {"slug": source["slug"], "why": "deleted"}
    ]

    sibling.items[0].update(
        deleted=False,
        status="active",
        properties={"country": "미국", "rating": 92},
        updated_at="2026-09-05T00:00:00.000000Z",
    )
    sibling.as_of = "2026-09-05T12:00:00.000000Z"
    back = _core_sync(client, admin, source["slug"])
    assert back["run"]["status"] == "ok", back["run"]
    assert _core_rows(client, admin, vendor) == {"V-001": "active", "V-002": "deprecated"}
