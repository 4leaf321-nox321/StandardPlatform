"""문서 속 이름(ADR 0122) — 본문에 링크 없이 적힌 객체 이름을 찾아 사람이 연결한다.

- 켠 축 타입의 식별자 · 이름 · 별칭을 찾는다. 링크로 가리킨 객체와 문서 자신은 묻지 않는다.
- 연결하면 그 객체의 「이 객체를 언급한 문서」 에 선다(문장과 함께). 아님이면 다시 묻지 않는다.
- 본문에서 사라진 확인 전은 지우고, 판단은 숨겼다가 다시 적히면 그대로 돌아온다.
- 정하기는 문서나 가리킨 객체를 수정할 수 있는 사람, 로그인한 사람만(토큰은 검토함으로).
- 검토함 「문서 속 이름」 — 다른 객체와 겹치지 않을 때만 추천, 식별자만 문턱 0.9 를 넘는다.
- 병합하면 진 쪽의 줄이 이긴 쪽으로. 타입을 끄면 확인 전만 지운다.
- 워커의 차례 — 처음엔 전부, 그다음엔 바뀐 문서만, 하루가 지나면 다시 전부.
- 못 보는 객체는 목록 · 이력에서 가린다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.mentions import scan
from app.modules.mentions.models import DocumentNameLink, MentionTarget
from app.modules.migration import exporter
from app.modules.ontology.models import ObjectType
from app.shared.errors import code
from tests.api.conftest import Signed, work_until
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere


@pytest.fixture
def chosen(db: Session) -> Iterator[list[str]]:
    """이 시험이 켠 타입 — 끝나면 끈다. 시험 DB 를 함께 쓰는 다른 시험의 문서에 이 타입의
    이름을 묻지 않게(설정은 설치 전체의 것이다)."""
    slugs: list[str] = []
    yield slugs
    db.rollback()
    ids = list(db.scalars(select(ObjectType.id).where(ObjectType.slug.in_(slugs))))
    if ids:
        db.execute(delete(MentionTarget).where(MentionTarget.type_id.in_(ids)))
        db.commit()


@dataclass
class Case:
    tag: str
    part: str
    paper: str
    report: str
    objects: dict[str, str]


def _case(client: TestClient, admin: Signed, chosen: list[str], **labels: str) -> Case:
    """부품 타입(식별자 있음) · 보고서 타입(문서 칸 「본문」) · 보고서 하나. `labels` 는 별명 →
    「key|이름」 또는 「이름」 — `{tag}` 를 그 시험의 꼬리로 바꾼다."""
    tag = uuid.uuid4().hex[:6].upper()
    part = _make_type(client, admin, label="부품", key_policy="optional")
    paper = _make_type(client, admin, label="보고서")
    _make_property(client, admin, paper, key="body", label="본문", data_type="document")
    report = _make_object(client, admin, paper, label=f"주간 회의록 {tag}")
    objects: dict[str, str] = {}
    for name, spec in labels.items():
        key, _, label = spec.format(tag=tag).rpartition("|")
        made = _make_object(client, admin, part, label=label, **({"key": key} if key else {}))
        objects[name] = str(made["id"])
    chosen.append(part)
    return Case(tag=tag, part=part, paper=paper, report=str(report["id"]), objects=objects)


def _enable(
    client: TestClient, admin: Signed, db: Session, *slugs: str, **extra: Any
) -> dict[str, Any]:
    got = client.put(
        "/api/mentions/targets",
        json={"targets": [{"type_slug": one, "enabled": True, **extra} for one in slugs]},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    out = dict(got.json())
    if out["running"]:
        work_until(db, uuid.UUID(out["running"]["id"]))
    return out


def _write(client: TestClient, who: Signed, case: Case, body: str, base: int) -> None:
    got = client.put(
        f"/api/objects/{case.paper}/{case.report}/documents/body",
        json={"body": body, "base_revision": base},
        headers=who.headers,
    )
    assert got.status_code == 200, got.text


def _scan(client: TestClient, who: Signed, case: Case) -> dict[str, Any]:
    got = client.post(f"/api/mentions/documents/{case.report}/body/scan", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _names(client: TestClient, who: Signed, case: Case) -> dict[str, Any]:
    got = client.get(f"/api/mentions/documents/{case.report}/body", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _rows(found: dict[str, Any], case: Case) -> dict[str, dict[str, Any]]:
    back = {value: key for key, value in case.objects.items()}
    return {back[one["target"]["id"]]: one for one in found["rows"]}


def _mentions(client: TestClient, who: Signed, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/mentions/objects/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _decide(client: TestClient, who: Signed, *pairs: tuple[str, str]) -> Any:
    return client.post(
        "/api/mentions/decide",
        json={"decisions": [{"id": one, "status": status} for one, status in pairs]},
        headers=who.headers,
    )


# --- 찾고 연결하기
# ----------------------------------------------------------------------------------


def test_찾은_이름을_연결하면_언급한_문서에_선다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(
        client,
        admin,
        chosen,
        battery="BT-{tag}|배터리 셀 {tag}",
        cover="후면 커버 {tag}",
        bracket="브래킷 {tag}",
        case_="케이스 {tag}",
    )
    tag, objects = case.tag, case.objects
    _enable(client, admin, db, case.part)
    body = (
        f"# 회의록\n\n후면 커버 {tag}의 들뜸은 BT{tag} 팽창 때문이다. 다시 BT-{tag} 를 본다.\n"
        f"[브래킷](/o/{case.part}/{objects['bracket']}) 은 링크로, 브래킷 {tag} 도.\n"
        f"케이스 {tag} 는 아직 모른다.\n"
    )
    _write(client, admin, case, body, 0)
    found = _scan(client, admin, case)
    assert (found["revision"], found["scanned_revision"], found["enabled"]) == (1, 1, True)
    assert found["can_scan"] is True
    rows = _rows(found, case)
    # 링크로 가리킨 브래킷은 묻지 않는다.
    assert set(rows) == {"battery", "cover", "case_"}
    battery = rows["battery"]
    assert battery["surfaces"] == [f"BT{tag}", f"BT-{tag}"]
    assert (battery["count"], battery["matched"], battery["status"]) == (2, "key", "open")
    assert "팽창 때문이다" in battery["snippet"] and "#" not in battery["snippet"]
    assert rows["cover"]["matched"] == "label" and rows["cover"]["can_decide"] is True

    decided = _decide(
        client, admin, (battery["id"], "linked"), (rows["cover"]["id"], "dismissed")
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["changed"] == 2
    # 같은 것을 또 보내면 바뀐 것이 없다.
    assert _decide(client, admin, (battery["id"], "linked")).json()["changed"] == 0

    seen = _mentions(client, admin, objects["battery"])
    assert [(one["object_id"], one["via"]) for one in seen["mentions"]] == [
        (case.report, "name")
    ]
    assert seen["mentions"][0]["property_label"] == "본문"
    assert "팽창" in seen["mentions"][0]["snippet"]
    linked = _mentions(client, admin, objects["bracket"])
    assert [one["via"] for one in linked["mentions"]] == ["link"]
    assert "브래킷 은 링크로" in linked["mentions"][0]["snippet"]
    # 아님은 어디에도 안 선다. 확인 전은 따로.
    assert _mentions(client, admin, objects["cover"]) == {
        "mentions": [],
        "unconfirmed": [],
        "unconfirmed_total": 0,
        "notes": [],
    }
    waiting = _mentions(client, admin, objects["case_"])
    assert waiting["unconfirmed_total"] == 1
    assert waiting["unconfirmed"][0]["status"] == "open"

    history = client.get(
        f"/api/objects/{case.paper}/{case.report}/history", headers=admin.headers
    ).json()
    reasons = [one["reason"] for one in history if one["action"] == "mention.decide"]
    assert len(reasons) == 2
    assert f"「BT{tag}」 → 부품 「배터리 셀 {tag}」: 확인 전 → 연결" in reasons
    assert all(
        one.get("snapshot") is None for one in history if one["action"] == "mention.decide"
    )
    # 값을 바꾸지 않은 기록이라 그 시점으로 되돌릴 값이 없다.
    entry = next(one for one in history if one["action"] == "mention.decide")
    restored = client.post(
        f"/api/objects/{case.paper}/{case.report}/restore",
        json={"entry_id": entry["id"]},
        headers=admin.headers,
    )
    assert restored.status_code == 409, restored.text
    assert restored.json()["error"]["code"] == code("OBJECTS", 60)
    assert "문서 속 이름의 판단" in restored.json()["error"]["message"]

    # 이름을 지우면 — 확인 전은 사라지고 판단은 숨는다.
    _write(client, admin, case, f"후면 커버 {tag} 만 남긴다.", 1)
    rows = _rows(_scan(client, admin, case), case)
    assert set(rows) == {"cover"}
    assert (
        db.scalar(
            select(func.count())
            .select_from(DocumentNameLink)
            .where(DocumentNameLink.target_id == uuid.UUID(objects["case_"]))
        )
        == 0
    )
    assert _mentions(client, admin, objects["battery"])["mentions"] == []

    # 다시 적으면 같은 판단으로 돌아온다.
    _write(client, admin, case, f"다시 BT-{tag} 를 적는다. 후면 커버 {tag}.", 2)
    rows = _rows(_scan(client, admin, case), case)
    assert (rows["battery"]["status"], rows["cover"]["status"]) == ("linked", "dismissed")
    assert [
        one["via"] for one in _mentions(client, admin, objects["battery"])["mentions"]
    ] == ["name"]

    # 되돌리기 — 다시 확인 전.
    assert _decide(client, admin, (rows["battery"]["id"], "open")).json()["changed"] == 1
    assert _mentions(client, admin, objects["battery"])["unconfirmed_total"] == 1


def test_이름을_바꿔도_판단한_줄은_적힌_모양으로_남는다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"BT-{case.tag} 교체", 0)
    row = _rows(_scan(client, admin, case), case)["battery"]
    assert _decide(client, admin, (row["id"], "linked")).status_code == 200
    renamed = client.patch(
        f"/api/objects/{case.part}/{case.objects['battery']}",
        json={"key": f"BT-{case.tag}-N"},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    rows = _rows(_scan(client, admin, case), case)
    assert rows["battery"]["status"] == "linked"
    assert rows["battery"]["surfaces"] == [f"BT-{case.tag}"]


# --- 권한
# ----------------------------------------------------------------------------------


def test_정하기는_고칠_수_있는_사람만_토큰은_못한다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    member: Signed,
    db: Session,
    chosen: list[str],
) -> None:
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag} 들뜸", 0)
    row = _rows(_scan(client, admin, case), case)["cover"]

    seen = _names(client, member, case)
    assert seen["can_scan"] is False
    assert [one["can_decide"] for one in seen["rows"]] == [False]
    refused = _decide(client, member, (row["id"], "linked"))
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == code("MENTIONS", 4)
    scanned = client.post(
        f"/api/mentions/documents/{case.report}/body/scan", headers=member.headers
    )
    assert scanned.status_code == 403
    assert scanned.json()["error"]["code"] == code("MENTIONS", 2)

    made = client.post(
        "/api/auth/tokens",
        json={"name": "이름 연결 봇", "scopes": ["read", "objects:write"]},
        headers=admin.headers,
    )
    token = {"Authorization": f"Bearer {made.json()['token']}"}
    by_token = client.post(
        "/api/mentions/decide",
        json={"decisions": [{"id": row["id"], "status": "linked"}]},
        headers=token,
    )
    assert by_token.status_code == 403
    assert by_token.json()["error"]["code"] == code("AUTH", 105)
    # 읽기는 토큰으로도 — 「지금 찾기」 는 세우지 않는다.
    read = client.get(f"/api/mentions/documents/{case.report}/body", headers=token)
    assert read.status_code == 200 and read.json()["can_scan"] is False
    assert (
        client.get(f"/api/mentions/objects/{case.objects['cover']}", headers=token).json()[
            "unconfirmed_total"
        ]
        == 1
    )

    assert _decide(client, manager, (row["id"], "linked")).json()["changed"] == 1


def test_설정은_시스템_관리자만_축만_이름은_하나_이상(
    client: TestClient, admin: Signed, manager: Signed, chosen: list[str]
) -> None:
    part = _make_type(client, admin, label="부품")
    log = _make_type(client, admin, label="점검 기록", usage="log")
    chosen.extend([part, log])
    assert client.get("/api/mentions/targets", headers=manager.headers).status_code == 403
    states = client.get("/api/mentions/targets", headers=admin.headers).json()
    mine = next(one for one in states["types"] if one["slug"] == part)
    assert (mine["enabled"], mine["names"]) == (False, ["key", "label", "alias"])
    assert all(one["slug"] != log for one in states["types"])

    def put(slug: str, **body: Any) -> Any:
        return client.put(
            "/api/mentions/targets",
            json={"targets": [{"type_slug": slug, "enabled": True, **body}]},
            headers=admin.headers,
        )

    assert put(log).json()["error"]["code"] == code("MENTIONS", 9)
    assert put(part, names=[]).json()["error"]["code"] == code("MENTIONS", 10)
    narrowed = put(part, names=["key"])
    assert narrowed.status_code == 200, narrowed.text
    mine = next(one for one in narrowed.json()["types"] if one["slug"] == part)
    assert (mine["enabled"], mine["names"]) == (True, ["key"])


def test_못_보는_객체는_목록과_이력에서_가린다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    chosen: list[str],
    department_scope: None,
) -> None:
    case = _case(client, admin, chosen, near="후면 커버 {tag}")
    far = _make_object(
        client,
        admin,
        case.part,
        label=f"먼 부품 {case.tag}",
        workspace_slug=_elsewhere(client, admin),
    )
    case.objects["far"] = str(far["id"])
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag} 와 먼 부품 {case.tag}", 0)
    rows = _rows(_scan(client, admin, case), case)
    assert set(rows) == {"near", "far"}
    assert _decide(client, admin, (rows["far"]["id"], "linked")).status_code == 200

    assert set(_rows(_names(client, member, case), case)) == {"near"}
    assert (
        client.get(
            f"/api/mentions/objects/{case.objects['far']}", headers=member.headers
        ).status_code
        == 404
    )
    history = client.get(
        f"/api/objects/{case.paper}/{case.report}/history", headers=member.headers
    ).json()
    (entry,) = [one for one in history if one["action"] == "mention.decide"]
    # 적힌 모양은 본문의 글이라 그대로(문서는 보인다), 가리킨 객체의 이름만 가린다.
    hidden = "「(볼 수 없는 객체)」"
    assert entry["reason"] == f"「먼 부품 {case.tag}」 → 부품 {hidden}: 확인 전 → 연결"


# --- 검토함
# ----------------------------------------------------------------------------------


def _items(client: TestClient, who: Signed, case: Case) -> dict[str, dict[str, Any]]:
    got = client.get(
        "/api/review/items",
        params={"kind": "document_name", "type": case.paper},
        headers=who.headers,
    )
    assert got.status_code == 200, got.text
    return {one["id"]: one for one in got.json()["items"] if one["kind"] == "document_name"}


def test_검토함은_겹치지_않는_식별자만_추천대로_연결하고_되돌린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(
        client,
        admin,
        chosen,
        battery="BT-{tag}|배터리 셀 {tag}",
        cover="후면 커버 {tag}",
        model="N{tag}",
        sku="N{tag}",
    )
    _enable(client, admin, db, case.part)
    _write(
        client,
        admin,
        case,
        f"BT-{case.tag} 교체. N{case.tag} 판매가. 후면 커버 {case.tag} 들뜸.",
        0,
    )
    rows = _rows(_scan(client, admin, case), case)
    items = _items(client, manager, case)
    battery = items[rows["battery"]["id"]]
    assert (battery["recommended"], battery["confidence"]) == ("linked", 0.95)
    assert battery["blocked"] is None
    assert any("팽창" in line or "교체" in line for line in battery["evidence"])
    cover = items[rows["cover"]["id"]]
    assert (cover["recommended"], cover["confidence"]) == ("linked", 0.85)
    model, sku = items[rows["model"]["id"]], items[rows["sku"]["id"]]
    assert model["recommended"] is None and sku["recommended"] is None
    assert model["group"] == sku["group"] != ""
    assert any("같은 말에 맞은 다른 객체" in line for line in model["evidence"])

    planned = client.post(
        "/api/review/plan",
        json={
            "mode": "recommended",
            "filters": {"kind": "document_name", "type": case.paper},
            "threshold": 0.9,
        },
        headers=manager.headers,
    )
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    mine = [
        one for one in plan["decisions"] if one["item_id"] in {r["id"] for r in rows.values()}
    ]
    assert [one["item_id"] for one in mine] == [rows["battery"]["id"]]
    applied = client.post(
        "/api/review/apply",
        json={"decisions": mine, "fingerprint": plan["fingerprint"], "mode": "selected"},
        headers=manager.headers,
    )
    assert applied.status_code == 200, applied.text
    result = applied.json()
    assert result["counts"].get("done") == 1, result
    assert _rows(_names(client, admin, case), case)["battery"]["status"] == "linked"
    assert [
        one["via"] for one in _mentions(client, admin, case.objects["battery"])["mentions"]
    ] == ["name"]

    undone = client.post(
        f"/api/review/batches/{result['batch_id']}/undo",
        json={"apply": True},
        headers=manager.headers,
    )
    assert undone.status_code == 200, undone.text
    assert _rows(_names(client, admin, case), case)["battery"]["status"] == "open"


# --- 다른 기능과의 관계
# ----------------------------------------------------------------------------------


def test_병합하면_진_쪽의_연결이_이긴_쪽으로(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(
        client, admin, chosen, winner="후면 커버 {tag}", loser="CV-{tag}|옛 커버 {tag}"
    )
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"CV-{case.tag} 교체", 0)
    row = _rows(_scan(client, admin, case), case)["loser"]
    assert _decide(client, admin, (row["id"], "linked")).status_code == 200
    merged = client.post(
        f"/api/objects/{case.part}/{case.objects['loser']}/merge",
        json={"into": case.objects["winner"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    seen = _mentions(client, admin, case.objects["winner"])
    assert [(one["object_id"], one["via"]) for one in seen["mentions"]] == [
        (case.report, "name")
    ]


def test_끈_타입은_확인_전만_지우고_판단은_남긴다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(client, admin, chosen, cover="후면 커버 {tag}", case_="케이스 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag} 와 케이스 {case.tag}", 0)
    rows = _rows(_scan(client, admin, case), case)
    assert _decide(client, admin, (rows["cover"]["id"], "linked")).status_code == 200

    off = client.put(
        "/api/mentions/targets",
        json={"targets": [{"type_slug": case.part, "enabled": False}]},
        headers=admin.headers,
    )
    assert off.status_code == 200, off.text
    left = _names(client, admin, case)
    assert set(_rows(left, case)) == {"cover"}
    if not scan.targets(db):
        assert left["enabled"] is False
        refused = client.post(
            f"/api/mentions/documents/{case.report}/body/scan", headers=admin.headers
        )
        assert refused.json()["error"]["code"] == code("MENTIONS", 3)


def test_이관_꾸러미는_판단을_담지_않았다고_말한다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag}", 0)
    row = _rows(_scan(client, admin, case), case)["cover"]
    assert _decide(client, admin, (row["id"], "dismissed")).status_code == 200
    paper_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == case.paper))
    assert paper_id is not None
    notes = exporter._left_out(db, [paper_id], [], files=False)
    assert any("문서 속 이름의 판단(연결 · 아님) 1개" in one for one in notes), notes


# --- 워커의 차례
# ----------------------------------------------------------------------------------


def test_차례는_처음엔_전부_그다음엔_바뀐_문서만_하루가_지나면_다시_전부(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 시험 DB 에 남의 작업이 기다리고 있어도 비켜 주지 않게 — 끝까지 한 차례에.
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: False)
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    states = _enable(client, admin, db, case.part)
    assert states["running"] is not None and states["running"]["full"] is True
    db.expire_all()
    assert scan.schedule(db) is None

    _write(client, admin, case, f"후면 커버 {case.tag} 들뜸", 0)
    db.expire_all()
    assert scan.schedule(db) == "changed"
    running = scan.busy(db)
    assert running is not None
    work_until(db, running.id)
    db.expire_all()
    assert set(_rows(_names(client, admin, case), case)) == {"cover"}
    assert scan.schedule(db) is None

    later = db.scalar(select(func.now()))
    assert later is not None
    assert scan.schedule(db, now=later + timedelta(hours=25)) == "full"
    running = scan.busy(db)
    assert running is not None and running.params["full"] is True
    work_until(db, running.id)
