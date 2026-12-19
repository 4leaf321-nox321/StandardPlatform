"""하나만 맺을 수 있는 관계를 **같은 순간에** 둘 맺어도 하나만 선다(2026-12-19 점검).

개수 제약은 「이미 선이 있나」 를 읽어 본 뒤 넣는다. 그 사이에 잠금이 없어, AI 의 나란한 도구
호출이 같은 부품에 A사 · B사를 함께 맺으면 둘 다 커밋 전의 「없음」 을 보고 둘 다 201 이었다
— 하나만 둘 수 있는 공급사가 둘. 이제 세기 전에 제한 쪽 끝을 잠근다
(`relations.require_cardinality`).

시험은 첫 요청을 **선을 넣은 뒤 · 커밋하기 전**(감사 기록 자리)에 세워 두고 둘째를 보낸다
(`test_object_key_race._race`). 잠그면 둘째는 첫째를 기다렸다가 그 선을 보고 409, 안 잠그면
둘째는 커밋 전 선을 못 보고 그대로 넣는다(201). 시각에 기대지 않는다.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.modules.accounts.models import User
from app.modules.objects import bulk, proposals, relations
from app.modules.objects.models import (
    ObjectInstance,
    ObjectLink,
    ObjectRelation,
    RelationProposal,
)
from app.modules.ontology.models import ObjectType, RelationType
from app.modules.workspaces.models import Workspace
from app.shared import audit
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_object_key_race import _blocked_or_done, _race
from tests.api.test_ontology import _link, _make_object, _make_relation, _make_type

ONLY_ONE = code("OBJECTS", 23)
ONLY_ONE_DST = code("OBJECTS", 24)


def _adding(*_args: Any, **kwargs: Any) -> bool:
    """세울 자리 — 선을 넣고 커밋하기 직전의 감사 기록(`object.relation.add`)."""
    return kwargs.get("action") == "object.relation.add"


def _linker(
    client: TestClient, admin: Signed, type_slug: str, src: str, relation: str, dst: str
) -> Callable[[], httpx.Response]:
    def run() -> httpx.Response:
        got: httpx.Response = _link(client, admin, type_slug, src, relation, dst)
        return got

    return run


def _held_add(
    other: Session, admin: Signed, slug: str, src: str, dst: str, **period: Any
) -> None:
    """화면의 관계 추가와 같은 길(`relations.add_edge` — 제한 쪽 끝을 잠그고 세어 넣는다)을
    다른 세션에서 — **커밋하지 않는다**. 그 세션이 끝을 쥔 채로 두고 다른 쓰기(묶음 되돌리기 ·
    이관 적용)를 돌려, 그 쓰기도 끝을 잠그고 세는지 본다."""
    user = other.scalar(select(User).where(User.email == admin.email))
    kind = other.scalar(select(RelationType).where(RelationType.slug == slug))
    start = other.get(ObjectInstance, uuid.UUID(src))
    end = other.get(ObjectInstance, uuid.UUID(dst))
    assert user is not None and kind is not None and start is not None and end is not None
    relations.add_edge(
        other,
        user,
        kind,
        start,
        end,
        properties={},
        evidence_note="",
        valid_from=period.get("valid_from"),
        valid_to=period.get("valid_to"),
    )


def _edges(db: Session, relation: str, **where: str) -> int:
    stmt = select(func.count()).where(ObjectRelation.relation == relation)
    if "src" in where:
        stmt = stmt.where(ObjectRelation.src_object_id == uuid.UUID(where["src"]))
    if "dst" in where:
        stmt = stmt.where(ObjectRelation.dst_object_id == uuid.UUID(where["dst"]))
    found = int(db.scalar(stmt) or 0)
    db.rollback()
    return found


def _supply(client: TestClient, admin: Signed, cardinality: str) -> dict[str, str]:
    part = _make_type(client, admin, label="부품", key_policy="optional")
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    kind = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급받음",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
        cardinality=cardinality,
    )
    return {"part": part, "vendor": vendor, "kind": kind}


def test_하나만_맺는_관계를_같은_부품에_함께_맺으면_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = _supply(client, admin, "many_to_one")
    bolt = _make_object(client, admin, w["part"], label="볼트")
    acme = _make_object(client, admin, w["vendor"], label="A사")
    other = _make_object(client, admin, w["vendor"], label="B사")

    first, second, waited = _race(
        monkeypatch,
        db,
        (audit, "record"),
        _linker(client, admin, w["part"], bolt["id"], w["kind"], acme["id"]),
        _linker(client, admin, w["part"], bolt["id"], w["kind"], other["id"]),
        when=_adding,
    )
    assert first.status_code == 201, first.text
    # 잠그지 않던 때는 둘째도 201 이었다 — 공급사가 둘.
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == ONLY_ONE
    assert waited, "둘째가 첫째를 기다려야 한다"
    assert _edges(db, w["kind"], src=bolt["id"]) == 1


def test_도착_쪽이_하나인_관계도_함께_맺으면_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`one_to_many` — 공급사 하나가 받을 수 있는 부품이 하나다. 잠그는 것은 도착 쪽 끝이다."""
    w = _supply(client, admin, "one_to_many")
    bolt = _make_object(client, admin, w["part"], label="볼트")
    nut = _make_object(client, admin, w["part"], label="너트")
    acme = _make_object(client, admin, w["vendor"], label="A사")

    first, second, waited = _race(
        monkeypatch,
        db,
        (audit, "record"),
        _linker(client, admin, w["part"], bolt["id"], w["kind"], acme["id"]),
        _linker(client, admin, w["part"], nut["id"], w["kind"], acme["id"]),
        when=_adding,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == ONLY_ONE_DST
    assert waited
    assert _edges(db, w["kind"], dst=acme["id"]) == 1


def test_다른_끝끼리는_서로_기다리지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """잠금은 제한 쪽 끝마다다 — 다른 부품의 공급사를 맺는 둘째는 첫째를 기다리지 않는다."""
    w = _supply(client, admin, "many_to_one")
    bolt = _make_object(client, admin, w["part"], label="볼트")
    nut = _make_object(client, admin, w["part"], label="너트")
    acme = _make_object(client, admin, w["vendor"], label="A사")

    first, second, waited = _race(
        monkeypatch,
        db,
        (audit, "record"),
        _linker(client, admin, w["part"], bolt["id"], w["kind"], acme["id"]),
        _linker(client, admin, w["part"], nut["id"], w["kind"], acme["id"]),
        when=_adding,
    )
    assert (first.status_code, second.status_code) == (201, 201), (first.text, second.text)
    assert not waited


def test_원_표와_잇는_관계도_함께_맺으면_둘째는_409(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """도착이 원 표(부서)면 잠글 객체 줄이 없다 — (관계, 끝)의 자문 잠금으로 같은 일을 한다."""
    dept = _make_type(
        client, admin, "dept", label="부서", kind_class="system", system_source="workspace"
    )
    part = _make_type(client, admin, label="부품", key_policy="optional")
    kind = _make_relation(
        client,
        admin,
        "headed_by",
        label="대표 부품",
        cardinality="one_to_many",
        src_type_slugs=[part],
        dst_type_slugs=[dept],
    )
    bolt = _make_object(client, admin, part, label="볼트")
    nut = _make_object(client, admin, part, label="너트")
    target = Workspace(slug=f"team-{uuid.uuid4().hex[:8]}", name="대상 부서")
    db.add(target)
    db.commit()
    dept_id = str(target.id)

    first, second, waited = _race(
        monkeypatch,
        db,
        (audit, "record"),
        _linker(client, admin, part, bolt["id"], kind, dept_id),
        _linker(client, admin, part, nut["id"], kind, dept_id),
        when=_adding,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == ONLY_ONE_DST
    assert waited
    found = int(
        db.scalar(
            select(func.count()).where(
                ObjectLink.relation == kind, ObjectLink.dst_id == target.id
            )
        )
        or 0
    )
    db.rollback()
    assert found == 1


def test_관계_파일의_미리_보기는_끝을_잠그지_않고_적용은_잠근다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """미리 보기는 아무것도 쓰지 않는다 — 10만 줄 계획이 그 객체들의 수정을 몇 분씩 막지 않게
    잠그지 않는다. 적용은 다시 계획하며 잠근다(그래야 함께 맺는 요청과 겹치지 않는다).

    다른 연결이 부품 줄을 공유 잠금(`FOR SHARE` — 선을 넣는 외래 키의 `KEY SHARE` 와는 안
    부딪고 끝 잠금과만 부딪는다)으로 쥔 채로 두고, 잠금을 1초만 기다리게 해서 본다 — 미리
    보기는 끝나고 적용은 그 줄을 기다리다 「잠금을 얻지 못함」 으로 멈춘다."""
    w = _supply(client, admin, "many_to_one")
    bolt = _make_object(client, admin, w["part"], key="P-1", label="볼트")
    _make_object(client, admin, w["vendor"], key="V-1", label="A사")
    rows = [{"src": "P-1", "relation": w["kind"], "dst": "V-1"}]
    part_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["part"]))
    assert part_type is not None
    db.rollback()

    holder = SessionLocal()
    work = SessionLocal()
    try:
        holder.execute(
            select(ObjectInstance.id)
            .where(ObjectInstance.id == uuid.UUID(bolt["id"]))
            .with_for_update(read=True)
        ).all()
        user = work.scalar(select(User).where(User.email == admin.email))
        assert user is not None
        found_type = work.get(ObjectType, part_type.id)
        assert found_type is not None
        work.execute(text("SET LOCAL lock_timeout = '1s'"))
        plan = bulk.plan_relations(work, user, found_type, rows)
        assert plan.ok, plan.errors
        assert [one.action for one in plan.rows] == ["create"]
        with pytest.raises(OperationalError, match="lock timeout"):
            bulk.apply_relations(work, user, found_type, rows)
    finally:
        work.rollback()
        work.close()
        holder.rollback()
        holder.close()


def test_관계_파일_둘이_같은_끝들을_반대_차례로_적어도_교착하지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """관계 파일 적용은 제한 쪽 끝을 파일 전체에서 모아 **id 차례로 한 번에** 잠근다. 줄마다
    파일 차례로 잡던 때는 같은 끝들을 반대 차례로 적은 두 적용이 서로 기다리다, 한쪽이 교착
    (`DeadlockDetected` — 다듬지 않은 DB 오류)으로 통째로 실패했다. 이제 둘째는 첫째를
    기다렸다가 그 선을 보고 줄 오류(OBJECTS-0023 「하나만 맺을 수 있습니다」)가 된다.

    첫 적용을 첫 줄의 개수 검사 뒤에 세워 두고(줄마다 잠그던 때는 첫 끝만 쥔 자리) 둘째를
    보낸다 — 둘째가 잠금을 기다리는 것을 DB 에서 본 뒤에 첫째를 푼다. 시각에 기대지 않는다."""
    w = _supply(client, admin, "many_to_one")
    for key, label in (("P-1", "볼트"), ("P-2", "너트")):
        _make_object(client, admin, w["part"], key=key, label=label)
    for key, label in (("V-1", "A사"), ("V-2", "B사")):
        _make_object(client, admin, w["vendor"], key=key, label=label)
    part_type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == w["part"]))
    db.rollback()

    original = relations.require_cardinality
    gate, entered = threading.Event(), threading.Event()

    def pausing(*args: Any, **kwargs: Any) -> None:
        original(*args, **kwargs)
        if threading.current_thread().name == "first" and not entered.is_set():
            entered.set()
            assert gate.wait(30), "첫 적용을 풀지 않았다"

    monkeypatch.setattr(relations, "require_cardinality", pausing)
    results: dict[str, Any] = {}

    def apply(rows: list[dict[str, str]]) -> None:
        name = threading.current_thread().name
        with SessionLocal() as work:
            user = work.scalar(select(User).where(User.email == admin.email))
            found = work.get(ObjectType, part_type_id)
            assert user is not None and found is not None
            try:
                results[name] = bulk.apply_relations(work, user, found, rows)
            except Exception as caught:  # 무엇이 났나를 아래에서 말한다(교착 등)
                work.rollback()
                results[name] = caught

    kind = w["kind"]
    first = threading.Thread(
        name="first",
        target=apply,
        args=(
            [
                {"src": "P-1", "relation": kind, "dst": "V-1"},
                {"src": "P-2", "relation": kind, "dst": "V-1"},
            ],
        ),
    )
    second = threading.Thread(
        name="second",
        target=apply,
        args=(
            [
                {"src": "P-2", "relation": kind, "dst": "V-2"},
                {"src": "P-1", "relation": kind, "dst": "V-2"},
            ],
        ),
    )
    first.start()
    try:
        assert entered.wait(30), "첫 적용이 첫 줄의 검사에 안 닿았다"
        second.start()
        waited = _blocked_or_done(db, second)
    finally:
        gate.set()
        first.join(timeout=60)
        if second.ident is not None:
            second.join(timeout=60)
    assert not first.is_alive() and not second.is_alive(), "적용이 끝나지 않았다"

    done, refused = results["first"], results["second"]
    # 교착이면 한쪽이 예외(`DeadlockDetected`)로 끝났다.
    assert isinstance(done, bulk.Plan), repr(done)
    assert isinstance(refused, bulk.Plan), repr(refused)
    assert done.ok, done.errors
    assert [one.action for one in done.rows] == ["create", "create"]
    assert not refused.ok
    assert [one.action for one in refused.rows] == ["error", "error"]
    assert all("하나만 맺을 수 있습니다" in one.message for one in refused.rows), [
        one.message for one in refused.rows
    ]
    assert waited, "둘째가 첫째의 잠금을 기다려야 한다"
    vendors = set(
        db.scalars(
            select(ObjectInstance.key)
            .join(ObjectRelation, ObjectRelation.dst_object_id == ObjectInstance.id)
            .where(ObjectRelation.relation == kind)
        )
    )
    db.rollback()
    assert vendors == {"V-1"}
    assert _edges(db, kind) == 2


def test_관계_파일_적용은_이미_이어진_줄의_끝을_잠그지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """같은 기간의 같은 선이 이미 있는 줄은 선을 맺지 않는다 — 그 끝까지 잠그면 다시 받는
    동기화(대다수가 그런 줄)가 도는 동안 그 객체들의 화면 수정이 모두 기다린다. 새로 맺는 줄의
    끝만 잠근다(`bulk._hold_file_ends`). 잠금을 보는 법은 위 관계 파일의 시험과 같다."""
    w = _supply(client, admin, "many_to_one")
    bolt = _make_object(client, admin, w["part"], key="P-1", label="볼트")
    nut = _make_object(client, admin, w["part"], key="P-2", label="너트")
    acme = _make_object(client, admin, w["vendor"], key="V-1", label="A사")
    linked = _link(client, admin, w["part"], bolt["id"], w["kind"], acme["id"])
    assert linked.status_code == 201, linked.text
    rows = [
        {"src": "P-1", "relation": w["kind"], "dst": "V-1"},
        {"src": "P-2", "relation": w["kind"], "dst": "V-1"},
    ]
    part_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["part"]))
    assert part_type is not None
    db.rollback()

    def applying(held: str) -> bulk.Plan | OperationalError:
        holder = SessionLocal()
        work = SessionLocal()
        try:
            holder.execute(
                select(ObjectInstance.id)
                .where(ObjectInstance.id == uuid.UUID(held))
                .with_for_update(read=True)
            ).all()
            user = work.scalar(select(User).where(User.email == admin.email))
            assert user is not None
            found_type = work.get(ObjectType, part_type.id)
            assert found_type is not None
            work.execute(text("SET LOCAL lock_timeout = '1s'"))
            work.commit = work.flush  # type: ignore[method-assign]  # 매번 되돌린다
            try:
                return bulk.apply_relations(work, user, found_type, rows)
            except OperationalError as caught:
                return caught
        finally:
            work.rollback()
            work.close()
            holder.rollback()
            holder.close()

    # 이미 이어진 볼트를 남이 쥐고 있어도 적용은 기다리지 않는다.
    passed = applying(bolt["id"])
    assert isinstance(passed, bulk.Plan), repr(passed)
    assert [one.action for one in passed.rows] == ["unchanged", "create"]
    # 새로 맺는 너트는 잠근다.
    stopped = applying(nut["id"])
    assert isinstance(stopped, OperationalError) and "lock timeout" in str(stopped)


def test_제안_확정의_미리_보기는_끝을_잠그지_않고_확정은_잠근다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """검토함의 제안 확정 미리 보기(`proposals.blocker`)도 아무것도 쓰지 않아 끝을 잠그지
    않는다 — 읽기 전용 토큰도 부르는 미리 보기가 그 객체들의 수정을 막지 않게. 확정
    (`proposals.accept`)은 잠그고 센다. 잠금을 보는 법은 위 관계 파일의 시험과 같다."""
    w = _supply(client, admin, "many_to_one")
    bolt = _make_object(client, admin, w["part"], label="볼트")
    acme = _make_object(client, admin, w["vendor"], label="A사")
    made = client.post(
        f"/api/objects/{w['part']}/{bolt['id']}/relation-proposals",
        json={"relation": w["kind"], "dst_object_id": acme["id"]},
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    proposal_id = uuid.UUID(made.json()["proposal"]["id"])

    holder = SessionLocal()
    work = SessionLocal()
    try:
        holder.execute(
            select(ObjectInstance.id)
            .where(ObjectInstance.id == uuid.UUID(bolt["id"]))
            .with_for_update(read=True)
        ).all()
        user = work.scalar(select(User).where(User.email == admin.email))
        assert user is not None
        row = work.get(RelationProposal, proposal_id)
        assert row is not None
        work.execute(text("SET LOCAL lock_timeout = '1s'"))
        assert proposals.blocker(work, user, row) is None
        with pytest.raises(OperationalError, match="lock timeout"):
            proposals.accept(work, user, row, note="시험")
    finally:
        work.rollback()
        work.close()
        holder.rollback()
        holder.close()
