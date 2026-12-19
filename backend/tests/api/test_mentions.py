"""문서 속 이름(ADR 0122) — 본문에 링크 없이 적힌 객체 이름을 찾아 사람이 연결한다.

- 켠 축 타입의 식별자 · 이름 · 별칭을 찾는다. 링크로 가리킨 객체와 문서 자신은 묻지 않는다.
- 연결하면 그 객체의 「이 객체를 언급한 문서」 에 선다(문장과 함께). 아님이면 다시 묻지 않는다.
- 본문에서 사라진 확인 전은 지우고, 판단은 숨겼다가 다시 적히면 그대로 돌아온다.
- 정하기는 문서나 가리킨 객체를 수정할 수 있는 사람, 로그인한 사람만(토큰은 검토함으로).
- 「지금 찾기」 는 요청 안에서 찾지 않고 문서 하나를 찾는 작업을 넣는다.
- 한 편의 확인 전은 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로 상한까지 — 정하면
  다음 찾기에서 다음 것이 선다. 못 보는 객체는 보이는 자리를 먹지 않는다.
- 검토함 「문서 속 이름」 — 다른 객체와 겹치지 않을 때만 추천, 식별자만 문턱 0.9 를
  넘는다. 겹친 객체는 보이는 것만 센다(못 보는 것은 근거 · 수 · 추천에 안 든다).
- 병합하면 진 쪽의 줄이 이긴 쪽으로. 타입을 끄면 확인 전만 지운다.
- 문서 속성을 지우면 그 문서의 이름은 찾지도 보이지도 않고, 다시 만들면 판단과 함께 돌아온다.
- 워커의 차례 — 처음엔 전부, 그다음엔 바뀐 문서만, 하루가 지나면 다시 전부. 안 본 문서 · 고친
  문서가 늘 먼저이고(「전부」 를 도는 중에도), 차례는 묶음마다가 아니라 수천 편씩 뽑는다.
  한 묶음이 시간을 넘기면 그 편까지 하고 다른 작업이 기다리는지 본다.
- 못 보는 객체는 목록 · 이력에서 가린다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from app.modules.mentions import finder, scan, services
from app.modules.mentions.models import DocumentNameLink, DocumentNameScan, MentionTarget
from app.modules.migration import exporter
from app.modules.objects import display, documents
from app.modules.objects.models import ObjectDocument
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.review.models import ReviewDecision
from app.shared import querycap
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
    _write_to(client, who, case, case.report, body, base)


def _write_to(
    client: TestClient, who: Signed, case: Case, report: str, body: str, base: int
) -> None:
    """보고서 타입의 다른 객체(`report`)의 문서 칸 「본문」 에 쓴다."""
    got = client.put(
        f"/api/objects/{case.paper}/{report}/documents/body",
        json={"body": body, "base_revision": base},
        headers=who.headers,
    )
    assert got.status_code == 200, got.text


def _scan(
    client: TestClient, who: Signed, case: Case, db: Session, report: str | None = None
) -> dict[str, Any]:
    """「지금 찾기」 — 요청은 작업만 넣는다(C2). 그 작업을 끝까지 돌리고 다시 읽는다. `report`
    를 주면 보고서 타입의 그 객체의 문서를."""
    document = report or case.report
    got = client.post(f"/api/mentions/documents/{document}/body/scan", headers=who.headers)
    assert got.status_code == 200, got.text
    job = got.json()["job"]
    assert job is not None, got.text
    work_until(db, uuid.UUID(job["id"]))
    return _names(client, who, case, document)


def _names(
    client: TestClient, who: Signed, case: Case, report: str | None = None
) -> dict[str, Any]:
    got = client.get(
        f"/api/mentions/documents/{report or case.report}/body", headers=who.headers
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def _rows(found: dict[str, Any], case: Case) -> dict[str, dict[str, Any]]:
    back = {value: key for key, value in case.objects.items()}
    return {back[one["target"]["id"]]: one for one in found["rows"]}


#: 언급도 확인 전도 없는 객체의 「이 객체를 언급한 문서」.
NOTHING = {
    "mentions": [],
    "mentions_total": 0,
    "offset": 0,
    "limit": 100,
    "unconfirmed": [],
    "unconfirmed_total": 0,
    "notes": [],
}


def _mentions(
    client: TestClient, who: Signed, object_id: str, **params: int
) -> dict[str, Any]:
    got = client.get(f"/api/mentions/objects/{object_id}", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _decide(client: TestClient, who: Signed, *pairs: tuple[str, str]) -> Any:
    return client.post(
        "/api/mentions/decide",
        json={"decisions": [{"id": one, "status": status} for one, status in pairs]},
        headers=who.headers,
    )


def _now(db: Session) -> Any:
    """지금 DB 의 시각 — 「전부」 의 표시로. `now()` 는 이 세션의 트랜잭션이 시작한 때라 그
    뒤에 찾은 문서보다 이를 수 있다."""
    return db.scalar(select(func.clock_timestamp()))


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
    found = _scan(client, admin, case, db)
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
    assert _mentions(client, admin, objects["cover"]) == NOTHING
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
    rows = _rows(_scan(client, admin, case, db), case)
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
    rows = _rows(_scan(client, admin, case, db), case)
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
    row = _rows(_scan(client, admin, case, db), case)["battery"]
    assert _decide(client, admin, (row["id"], "linked")).status_code == 200
    renamed = client.patch(
        f"/api/objects/{case.part}/{case.objects['battery']}",
        json={"key": f"BT-{case.tag}-N"},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    rows = _rows(_scan(client, admin, case, db), case)
    assert rows["battery"]["status"] == "linked"
    assert rows["battery"]["surfaces"] == [f"BT-{case.tag}"]


def test_지금_찾기는_요청_안에서_찾지_않고_작업으로_넣는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, chosen: list[str]
) -> None:
    """C2 — 「지금 찾기」 가 요청 안에서 본문을 훑었다. 그때의 이차 시간 정규식으로는 큰
    본문 한 편이 웹 프로세스를 감독자의 5초 확인에 걸려 죽게 했고, 고친 뒤에도 100만 자면
    몇 초다. 이제 요청은 그 문서 하나를 찾는 작업만 넣고(여러 번 눌러도 기다리는 것 하나),
    시킨 사람이 그 작업의 끝을 본 뒤 다시 읽는다. 작업의 결과에는 못 보는 객체까지 센 수를
    싣지 않는다."""
    case = _case(client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"BT-{case.tag} 팽창", 0)
    path = f"/api/mentions/documents/{case.report}/body/scan"

    asked = client.post(path, headers=manager.headers)
    assert asked.status_code == 200, asked.text
    got = asked.json()
    job = got["job"]
    assert job is not None and (job["status"], job["full"]) == ("queued", False)
    # 요청 안에서는 찾지 않았다 — 답의 줄은 작업 전의 것이다.
    assert (got["rows"], got["scanned_revision"], got["can_scan"]) == ([], None, True)
    assert (
        db.scalar(
            select(func.count())
            .select_from(DocumentNameLink)
            .where(DocumentNameLink.object_id == uuid.UUID(case.report))
        )
        == 0
    )
    assert client.post(path, headers=manager.headers).json()["job"]["id"] == job["id"]

    work_until(db, uuid.UUID(job["id"]))
    seen = client.get(f"/api/jobs/{job['id']}", headers=manager.headers)
    assert seen.status_code == 200, seen.text
    assert (seen.json()["status"], seen.json()["result"]) == ("done", {"documents": 1})
    found = _names(client, manager, case)
    assert found["scanned_revision"] == 1
    assert set(_rows(found, case)) == {"battery"}


def test_한_문서의_확인_전은_처음_나온_차례로_상한까지_정하면_다음_것이_선다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2 보완 — 찾기는 본문 길이에 비례하지만 적기는 이름마다 한 줄이라(실측 한 줄 0.6ms 남짓)
    서로 다른 이름 1만 3천 개가 적힌 한 편이 8.5초였다. 그런 문서를 몇 편 저장하면 워커가
    그만큼 다른 작업을 못 했고, 문서 칸 · 검토함은 한 편의 수천 줄로 덮였다. 이제 한 편의 확인
    전은 처음 나온 차례로 상한(500)까지 — 정한 줄은 세지 않아 정하면 다음 찾기에서 다음 이름이
    선다. 상한에 닿으면 문서 칸이 그렇다고 말한다. 크게 만들지 않고 상한을 줄여 본다."""
    case = _case(
        client,
        admin,
        chosen,
        a="AX-{tag}|에이 {tag}",
        b="BX-{tag}|비 {tag}",
        c="CX-{tag}|씨 {tag}",
        d="DX-{tag}|디 {tag}",
    )
    tag = case.tag
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"CX-{tag} 먼저, 그다음 AX-{tag} · BX-{tag} · DX-{tag}.", 0)

    monkeypatch.setattr(scan, "OPEN_PER_DOCUMENT", 3)
    assert set(_rows(_scan(client, admin, case, db), case)) == {"c", "a", "b"}
    # 상한이 줄면 넘는 확인 전 줄은 남기지 않는다.
    monkeypatch.setattr(scan, "OPEN_PER_DOCUMENT", 2)
    found = _scan(client, admin, case, db)
    rows = _rows(found, case)
    assert set(rows) == {"c", "a"}
    assert len(found["notes"]) == 1 and "처음 나온 이름부터 2개까지" in found["notes"][0]
    assert (
        db.scalar(
            select(func.count())
            .select_from(DocumentNameLink)
            .where(DocumentNameLink.object_id == uuid.UUID(case.report))
        )
        == 2
    )

    # 정한 줄은 세지 않는다 — 다음 찾기에서 다음 이름이 선다.
    assert _decide(client, admin, (rows["c"]["id"], "linked")).status_code == 200
    rows = _rows(_scan(client, admin, case, db), case)
    assert {name: row["status"] for name, row in rows.items()} == {
        "c": "linked",
        "a": "open",
        "b": "open",
    }
    assert _decide(
        client, admin, (rows["a"]["id"], "dismissed"), (rows["b"]["id"], "linked")
    ).json() == {"changed": 2}
    found = _scan(client, admin, case, db)
    assert {name: row["status"] for name, row in _rows(found, case).items()} == {
        "c": "linked",
        "a": "dismissed",
        "b": "linked",
        "d": "open",
    }
    # 상한에 안 닿으면 아무 말도 없다.
    assert found["notes"] == []


def test_확인_전의_상한은_남의_부서_객체가_보이는_자리를_먹지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    chosen: list[str],
    department_scope: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2 최종 확인 — 한 편의 확인 전 상한을 모든 객체로 한 번에 셌더니, 앞에 적힌 못 보는
    객체의 이름이 자리를 먹은 만큼 보이는 확인 전이 줄었다. 조회를 좁힌 설치에서 문서를
    수정할 수 있는 사람이 알아보려는 말을 맨 앞에 적고 보이는 이름 500개를 그 뒤에 적으면,
    문서 칸의 「확인 전」 수(500 빼기 숨은 객체 수)로 그 말에 맞은 남의 부서 객체의 수를 셀 수
    있었다(ADR 0122 §5 가 막는 것과 같은 정보). 이제 상한은 가리킨 객체의 (소유 부서, 타입)
    마다 센다 — 보이는 확인 전과 상한의 안내는 숨은 객체가 몇 개든 같다. 크게 만들지 않고
    상한을 줄여 본다."""
    case = _case(client, admin, chosen, a="에이 {tag}", b="비 {tag}", c="씨 {tag}")
    tag = case.tag
    far = _elsewhere(client, admin)
    for name in ("가", "나"):
        made = _make_object(
            client, admin, case.part, label=f"먼 부품 {name} {tag}", workspace_slug=far
        )
        case.objects[name] = str(made["id"])
    _enable(client, admin, db, case.part)
    monkeypatch.setattr(scan, "OPEN_PER_DOCUMENT", 2)

    visible = [f"에이 {tag}", f"비 {tag}", f"씨 {tag}"]
    for base, hidden in enumerate((["가"], ["가", "나"], [])):
        # 못 보는 객체의 이름을 맨 앞에 — 1 · 2 · 0개.
        lines = [*(f"먼 부품 {name} {tag}" for name in hidden), *visible]
        _write(client, admin, case, "\n".join(lines), base)
        everything = _rows(_scan(client, admin, case, db), case)
        seen = _names(client, member, case)
        # 보이는 확인 전과 상한의 안내는 숨은 객체가 몇 개든 같다.
        assert set(_rows(seen, case)) == {"a", "b"}, (hidden, seen["rows"])
        assert len(seen["notes"]) == 1, (hidden, seen["notes"])
        assert "처음 나온 이름부터 2개까지" in seen["notes"][0]
        # 다 보는 사람에게는 무리마다 상한까지 선다 — 남의 부서 것 따로, 우리 부서 것 따로.
        assert set(everything) == {*hidden, "a", "b"}

    # 모두 합쳐 상한만큼이어도 어느 무리도 상한에 닿지 않았으면 안내가 없다.
    _write(client, admin, case, f"먼 부품 가 {tag}\n에이 {tag}", 3)
    found = _scan(client, admin, case, db)
    assert set(_rows(found, case)) == {"가", "a"}
    assert found["notes"] == []


@pytest.fixture
def restricted(db: Session) -> Iterator[list[uuid.UUID]]:
    """이 시험이 만든 열람 제한 규칙 — 끝나면 지운다(규칙은 설치 전체에 걸린다)."""
    made: list[uuid.UUID] = []
    yield made
    db.rollback()
    if made:
        db.execute(delete(ViewRestriction).where(ViewRestriction.id.in_(made)))
        db.commit()


def test_확인_전의_상한은_가려진_타입의_객체가_보이는_자리를_먹지_않는다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    chosen: list[str],
    restricted: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2 최종 확인 — 위와 같은 누출을 열람 제한의 타입 규칙으로(조회 범위는 기본 그대로).
    보이는 객체와 가려진 객체가 모두 전역이라 소유 부서로는 갈리지 않는다 — 타입으로 갈린다."""
    case = _case(client, admin, chosen)
    tag = case.tag
    secret = _make_type(client, admin, label="비밀 부품", key_policy="optional")
    chosen.append(secret)
    for name, type_slug, label in (
        ("가", secret, "비밀 부품 가"),
        ("나", secret, "비밀 부품 나"),
        ("a", case.part, "에이"),
        ("b", case.part, "비"),
        ("c", case.part, "씨"),
    ):
        made = _make_object(
            client, admin, type_slug, label=f"{label} {tag}", workspace_slug=None
        )
        case.objects[name] = str(made["id"])
    _enable(client, admin, db, case.part, secret)
    rule = client.post(
        "/api/ontology/view-restrictions",
        json={"type_slug": secret, "kind": "type", "workspaces": [_elsewhere(client, admin)]},
        headers=admin.headers,
    )
    assert rule.status_code == 201, rule.text
    restricted.append(uuid.UUID(rule.json()["id"]))
    monkeypatch.setattr(scan, "OPEN_PER_DOCUMENT", 2)

    body = f"비밀 부품 가 {tag}\n비밀 부품 나 {tag}\n에이 {tag}\n비 {tag}\n씨 {tag}"
    _write(client, admin, case, body, 0)
    everything = _rows(_scan(client, admin, case, db), case)
    seen = _names(client, member, case)
    assert set(_rows(seen, case)) == {"a", "b"}, seen["rows"]
    assert len(seen["notes"]) == 1, seen["notes"]
    assert set(everything) == {"가", "나", "a", "b"}


# --- 이 객체를 언급한 문서
# ----------------------------------------------------------------------------------


def _dated(db: Session, reports: list[str]) -> None:
    """문서를 고친 때를 차례대로 벌려 둔다 — 앞의 것이 오래된 것(시계가 흔들려도 차례가
    서게)."""
    base = _now(db) - timedelta(days=1)
    for minutes, report in enumerate(reports):
        db.execute(
            update(ObjectDocument)
            .where(ObjectDocument.object_id == uuid.UUID(report), ObjectDocument.key == "body")
            .values(updated_at=base + timedelta(minutes=minutes))
        )
    db.commit()


def test_언급한_문서는_한_쪽씩_수는_따로_세고_확인_전은_보일_만큼만_읽는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I5 — 객체 상세가 열릴 때마다 링크 · 연결 · 확인 전을 문서를 가진 객체와 함께 **모두**
    읽고, 확인 전은 그 뒤에 50건으로 잘랐다. 3년치 회의록 수천 편에 적힌 부품이면 수천 줄이다.
    이제 언급한 문서는 최근에 고친 문서부터 한 쪽씩(전체 수와 함께), 확인 전은 수만 세고 보일
    만큼만 읽는다. 같은 문서에 링크가 있으면 이름은 빼고 링크 하나로 센다. 질의에는 시간 상한이
    걸린다."""
    case = _case(client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}")
    tag, battery = case.tag, case.objects["battery"]
    link = f"[배터리](/o/{case.part}/{battery})"
    _enable(client, admin, db, case.part)
    linked = [_report(client, admin, case, f"링크 {n}") for n in range(3)]
    for number, report in enumerate(linked):
        _write_to(client, admin, case, report, f"{link} 교체 {number}", 0)
    named, both, *opened = (_report(client, admin, case, label) for label in "가나다라")
    for report in (named, both, *opened):
        _write_to(client, admin, case, report, f"BT-{tag} 팽창", 0)
        _scan(client, admin, case, db, report)
    row = _rows(_names(client, admin, case, named), case)["battery"]
    assert _decide(client, admin, (row["id"], "linked")).status_code == 200
    # 확인 전인 채로 링크가 막 생겼다(다시 찾기 전) — 링크 하나로 센다.
    _write_to(client, admin, case, both, f"{link} BT-{tag} 팽창", 1)
    _dated(db, [linked[0], linked[1], named, linked[2], both, *opened])

    monkeypatch.setattr(services, "MENTIONS_PAGE", 2)
    monkeypatch.setattr(services, "UNCONFIRMED_SHOWN", 1)
    labelled: list[int] = []
    real_labels = display.labels

    def labels(session: Session, user: Any, rows: Any) -> dict[uuid.UUID, str]:
        labelled.append(len(rows))
        return real_labels(session, user, rows)

    monkeypatch.setattr(display, "labels", labels)
    capped: list[Session] = []
    real_cap = querycap.cap

    def cap(session: Session) -> None:
        capped.append(session)
        real_cap(session)

    monkeypatch.setattr(querycap, "cap", cap)

    first = _mentions(client, admin, battery)
    assert (first["mentions_total"], first["offset"], first["limit"]) == (5, 0, 2)
    assert [(one["object_id"], one["via"]) for one in first["mentions"]] == [
        (both, "link"),
        (linked[2], "link"),
    ]
    assert "교체 2" in first["mentions"][1]["snippet"]
    assert first["unconfirmed_total"] == 2
    assert [one["object_id"] for one in first["unconfirmed"]] == [opened[1]]
    assert any("확인 전이 2건" in one for one in first["notes"]), first["notes"]
    # 보일 줄의 문서를 가진 객체만 읽었다 — 한 쪽(2) + 확인 전(1).
    assert labelled == [3], labelled
    assert len(capped) == 1

    second = _mentions(client, admin, battery, offset=2)
    assert [(one["object_id"], one["via"]) for one in second["mentions"]] == [
        (named, "name"),
        (linked[1], "link"),
    ]
    assert second["mentions"][0]["status"] == "linked"
    assert second["mentions"][0]["can_decide"] is True
    last = _mentions(client, admin, battery, offset=4)
    assert [one["object_id"] for one in last["mentions"]] == [linked[0]]
    assert _mentions(client, admin, battery, offset=10)["mentions"] == []
    assert _mentions(client, admin, battery, limit=1)["limit"] == 1
    assert _mentions(client, admin, battery, limit=500)["limit"] == 2  # 한 쪽의 상한으로


def test_링크한_문서의_문장은_본문을_통째로_읽지_않고_뽑는다(
    client: TestClient,
    admin: Signed,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I4 — 링크 언급의 문장 하나를 뽑으려고 본문을 100편까지 통째로 받고 편마다 소문자 사본을
    만들었다. 20만 자 백서 100편이 한 객체를 링크하면 상세를 열 때마다 2,000만 자다. 이제 DB 가
    링크 둘레만 잘라 주고, 문장은 본문 전체로 뽑은 것과 같다(긴 줄의 「…」 · 대문자 id 링크
    까지)."""
    case = _case(client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}")
    battery = case.objects["battery"]
    address = f"/o/{case.part}/{battery}"
    bodies = {
        # 아주 긴 줄의 한가운데 — 앞뒤를 자르고 「…」.
        "middle": "가" * 30_000
        + "\n"
        + "앞 문장 " * 300
        + f"[배터리]({address}) 가 문제였다"
        + " 뒤 문장" * 300
        + "\n"
        + "나" * 30_000,
        # 본문 맨 앞의 짧은 줄 — 자르지 않는다.
        "start": f"[배터리 셀]({address}) 교체.\n" + "다" * 50_000,
        # 대문자로 적은 id 의 링크.
        "upper": "라" * 20_000 + f"\n점검 [배터리](/o/{case.part}/{battery.upper()}) 끝\n",
    }
    reports = {name: _report(client, admin, case, name) for name in bodies}
    for name, body in bodies.items():
        _write_to(client, admin, case, reports[name], body, 0)

    lengths: list[int] = []
    real_span = services._link_span

    def span(body: str, target: uuid.UUID) -> tuple[int, int] | None:
        lengths.append(len(body))
        return real_span(body, target)

    monkeypatch.setattr(services, "_link_span", span)
    seen = _mentions(client, admin, battery)
    got = {one["object_id"]: one["snippet"] for one in seen["mentions"]}
    # 문장을 뽑는 데 받은 글은 링크 둘레뿐이다 — 본문(5만~6만 자)이 아니다.
    assert len(lengths) == 3
    assert max(lengths) <= 2 * services.LINK_WINDOW + len(battery), lengths
    for name, body in bodies.items():
        whole = real_span(body, uuid.UUID(battery))
        assert whole is not None
        assert got[reports[name]] == finder.snippet(body, *whole), name
    assert got[reports["middle"]].startswith("…") and got[reports["middle"]].endswith("…")
    assert "배터리 가 문제였다" in got[reports["middle"]]
    assert got[reports["start"]] == "배터리 셀 교체."
    assert got[reports["upper"]] == "점검 배터리 끝"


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
    row = _rows(_scan(client, admin, case, db), case)["cover"]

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
    rows = _rows(_scan(client, admin, case, db), case)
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
    rows = _rows(_scan(client, admin, case, db), case)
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


def test_검토함은_못_보는_객체를_근거에도_추천에도_넣지_않는다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    chosen: list[str],
    department_scope: None,
) -> None:
    """A21 — 검토함이 같은 말에 맞은 못 보는 객체를 「볼 수 없는 객체 N개」 로 세어 근거에
    싣고 추천도 뺐다. 그러면 남의 부서 · 가려진 객체 가운데 그 말(느슨한 비교키 — 식별자 ·
    이름 · 별칭)인 것이 있다는 것이 샌다(ADR 0122 §5). 문서 칸처럼 보이는 객체로만 근거 ·
    추천을 정하고, 화면에서 정한 결정 기록의 추천도 그 사람에게 보였을 것으로 남긴다."""
    case = _case(client, admin, chosen, near="프로젝트 블루 {tag}")
    far = _make_object(
        client,
        admin,
        case.part,
        label=f"프로젝트-블루 {case.tag}",
        workspace_slug=_elsewhere(client, admin),
    )
    case.objects["far"] = str(far["id"])
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"프로젝트 블루 {case.tag} 일정을 정했다.", 0)
    rows = _rows(_scan(client, admin, case, db), case)
    assert set(rows) == {"near", "far"}
    near = rows["near"]["id"]

    # 다 보는 사람에게는 겹친 객체가 그대로 서고 추천하지 않는다.
    everything = _items(client, admin, case)[near]
    assert everything["recommended"] is None
    assert any(f"「프로젝트-블루 {case.tag}」" in line for line in everything["evidence"])

    mine = _items(client, manager, case)
    assert set(mine) == {near}  # 가리킨 객체를 못 보는 줄은 항목이 아니다
    item = mine[near]
    assert not any("같은 말에 맞은 다른 객체" in line for line in item["evidence"]), item
    assert not any("볼 수 없는" in line for line in item["evidence"]), item
    assert (item["recommended"], item["confidence"]) == ("linked", 0.85)
    assert "다른 객체에도" not in item["reason"]
    # 문서 칸과 같은 모습이다.
    assert _rows(_names(client, manager, case), case)["near"]["rivals"] == []

    assert _decide(client, manager, (near, "linked")).status_code == 200
    decision = db.scalar(
        select(ReviewDecision).where(
            ReviewDecision.kind == "document_name", ReviewDecision.item_id == near
        )
    )
    assert decision is not None
    assert (decision.recommended, decision.followed) == ("linked", True)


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
    row = _rows(_scan(client, admin, case, db), case)["loser"]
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


def test_병합하면_진_쪽_문서에서_정한_것도_이긴_쪽_문서로(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    """I3 — 병합은 진 쪽 본문을 이긴 쪽의 같은 칸으로 옮기거나 뒤에 붙인다(ADR 0106). 그런데 진
    쪽 문서에서 사람이 정한 연결 · 아님은 진 쪽(되살릴 수 없다)에 남아, 이긴 쪽 문서를 다시
    찾으면 그 이름이 모두 「확인 전」 으로 다시 섰다. 이제 판단도 이긴 쪽의 같은 문서로 간다 —
    이긴 쪽에 같은 이름의 줄이 있으면 그 줄이 확인 전일 때만 판단을 받고, 이긴 쪽 자신을
    가리키게 된 줄은 지운다."""
    case = _case(
        client,
        admin,
        chosen,
        battery="BT-{tag}|배터리 셀 {tag}",
        cover="후면 커버 {tag}",
        case_="케이스 {tag}",
    )
    tag, objects = case.tag, case.objects
    winner = _report(client, admin, case, "설계 메모")
    objects["memo"] = winner
    # 보고서 타입도 켠다 — 진 쪽 본문이 이긴 쪽(보고서)의 이름을 적었다.
    chosen.append(case.paper)
    _enable(client, admin, db, case.part, case.paper)
    _write_to(client, admin, case, winner, f"후면 커버 {tag} 교체 예정. 케이스 {tag} 도.", 0)
    mine = _rows(_scan(client, admin, case, db, winner), case)
    assert set(mine) == {"cover", "case_"}
    assert _decide(client, admin, (mine["case_"]["id"], "linked")).status_code == 200

    _write(
        client,
        admin,
        case,
        f"BT-{tag} 팽창. 후면 커버 {tag} 들뜸. 케이스 {tag} 확인. 설계 메모 {tag} 참고.",
        0,
    )
    theirs = _rows(_scan(client, admin, case, db), case)
    assert set(theirs) == {"battery", "cover", "case_", "memo"}
    decided = _decide(
        client,
        admin,
        (theirs["battery"]["id"], "linked"),
        (theirs["cover"]["id"], "dismissed"),
        (theirs["case_"]["id"], "dismissed"),
        (theirs["memo"]["id"], "dismissed"),
    )
    assert decided.status_code == 200, decided.text

    merged = client.post(
        f"/api/objects/{case.paper}/{case.report}/merge",
        json={"into": winner},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["documents_appended"] == 1
    # 이긴 쪽 자신을 가리키게 된 줄은 남지 않는다.
    assert (
        db.scalar(
            select(func.count())
            .select_from(DocumentNameLink)
            .where(DocumentNameLink.target_id == uuid.UUID(winner))
        )
        == 0
    )

    # 붙은 본문(새 판)을 다시 찾아도 다시 묻지 않는다 — 진 쪽에서 정한 것이 이긴 쪽 문서에
    # 선다.
    found = _scan(client, admin, case, db, winner)
    assert found["revision"] == found["scanned_revision"] == 2
    rows = _rows(found, case)
    assert {name: one["status"] for name, one in rows.items()} == {
        "battery": "linked",  # 진 쪽의 연결이 옮겨 왔다
        "cover": "dismissed",  # 이긴 쪽의 확인 전이 진 쪽의 판단을 받았다
        "case_": "linked",  # 이긴 쪽이 이미 정한 것은 그대로
    }
    assert rows["battery"]["decided_by"] is not None
    assert "팽창" in rows["battery"]["snippet"]
    seen = _mentions(client, admin, objects["battery"])
    assert [(one["object_id"], one["via"]) for one in seen["mentions"]] == [(winner, "name")]


def test_병합에서_진_쪽에_남긴_문서의_판단은_숨겨_옮긴다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I3 — 붙이면 문서 상한을 넘는 칸은 진 쪽에 남는다(ADR 0106). 그 칸의 판단도 이긴 쪽
    문서로 옮기되 숨긴다 — 이긴 쪽 본문에 없는 문장이 「본문에서 찾은 이름」 · 「이 객체를
    언급한 문서」 에 서지 않게. 그 이름이 이긴 쪽 문서에 적히면 판단이 그대로 돌아온다."""
    case = _case(client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}")
    winner = _report(client, admin, case, "설계 메모")
    _enable(client, admin, db, case.part)
    _write_to(client, admin, case, winner, "이긴 쪽 본문", 0)
    _write(client, admin, case, f"BT-{case.tag} 팽창", 0)
    row = _rows(_scan(client, admin, case, db), case)["battery"]
    assert _decide(client, admin, (row["id"], "linked")).status_code == 200

    with monkeypatch.context() as patched:
        patched.setattr(documents, "MAX_CHARS", 20)  # 붙이면 넘는다 — 진 쪽에 남는다
        merged = client.post(
            f"/api/objects/{case.paper}/{case.report}/merge",
            json={"into": winner},
            headers=admin.headers,
        )
    assert merged.status_code == 200, merged.text
    assert merged.json()["documents_kept"] == 1
    assert _names(client, admin, case, winner)["rows"] == []
    assert _mentions(client, admin, case.objects["battery"])["mentions"] == []

    _write_to(client, admin, case, winner, f"이긴 쪽 본문. BT-{case.tag} 도 본다.", 1)
    rows = _rows(_scan(client, admin, case, db, winner), case)
    assert rows["battery"]["status"] == "linked"


def test_끈_타입은_확인_전만_지우고_판단은_남긴다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(client, admin, chosen, cover="후면 커버 {tag}", case_="케이스 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag} 와 케이스 {case.tag}", 0)
    rows = _rows(_scan(client, admin, case, db), case)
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


def test_문서_속성을_지우면_이름을_묻지_않고_다시_만들면_판단과_함께_돌아온다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I2 — 문서 속성을 지워도 본문은 남는다(같은 키로 다시 만들면 돌아오게). 그런데 찾기 ·
    읽기 어디에도 그 속성이 아직 있는지 보는 조건이 없어, 열 수 없는 문서(OBJECTS-0148)의
    문장이 「이 객체를 언급한 문서」 · 확인 전 · 검토함에 계속 섰고 워커는 그 본문을 날마다
    다시 찾았다. 이제 속성이 없는 문서는 찾지도 보이지도 않고, 다음 차례가 확인 전과 찾아 본
    기록을 지운다 — 판단은 남아, 속성을 다시 만들면 그 문서를 다시 찾고 그대로 돌아온다."""
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: False)
    case = _case(
        client,
        admin,
        chosen,
        battery="BT-{tag}|배터리 셀 {tag}",
        cover="후면 커버 {tag}",
        bracket="브래킷 {tag}",
    )
    objects = case.objects
    _enable(client, admin, db, case.part)
    _write(
        client,
        admin,
        case,
        f"BT-{case.tag} 팽창. 후면 커버 {case.tag} 들뜸. "
        f"[브래킷](/o/{case.part}/{objects['bracket']}) 확인.",
        0,
    )
    rows = _rows(_scan(client, admin, case, db), case)
    assert set(rows) == {"battery", "cover"}
    assert _decide(client, admin, (rows["battery"]["id"], "linked")).status_code == 200

    def vias(name: str) -> list[str]:
        return [one["via"] for one in _mentions(client, admin, objects[name])["mentions"]]

    assert (vias("battery"), vias("bracket")) == (["name"], ["link"])
    assert _mentions(client, admin, objects["cover"])["unconfirmed_total"] == 1
    assert rows["cover"]["id"] in _items(client, admin, case)

    gone = client.delete(
        f"/api/ontology/types/{case.paper}/properties/body", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text
    opened = client.get(
        f"/api/objects/{case.paper}/{case.report}/documents/body", headers=admin.headers
    )
    assert opened.status_code == 404  # 그 문서는 열 수 없다 — 문장도 어디에도 서지 않는다
    for name in ("battery", "bracket", "cover"):
        assert _mentions(client, admin, objects[name]) == NOTHING, name
    assert _items(client, admin, case) == {}
    left = _names(client, admin, case)
    assert (left["rows"], left["can_scan"]) == ([], False)
    document = (uuid.UUID(case.report), "body")
    everything = _now(db)
    assert document not in scan.due_documents(db, everything, limit=1_000_000)

    # 다음 차례가 확인 전과 찾아 본 기록을 지운다 — 판단은 남는다.
    scan.run(db, mark=None, progress=lambda *_a: None, commit=db.commit)
    db.expire_all()
    kept = db.execute(
        select(DocumentNameLink.target_id, DocumentNameLink.status).where(
            DocumentNameLink.object_id == document[0]
        )
    ).all()
    assert [tuple(one) for one in kept] == [(uuid.UUID(objects["battery"]), "linked")]
    assert db.get(DocumentNameScan, document) is None

    # 같은 키로 다시 만들면 「안 본 문서」 — 워커가 1분 안에 다시 찾고, 판단이 그대로 선다.
    _make_property(client, admin, case.paper, key="body", label="본문", data_type="document")
    db.expire_all()
    assert document in scan.due_documents(db, None, limit=1_000_000)
    rows = _rows(_scan(client, admin, case, db), case)
    assert (rows["battery"]["status"], rows["cover"]["status"]) == ("linked", "open")
    assert (vias("battery"), vias("bracket")) == (["name"], ["link"])


def test_서버_화면의_수는_어디에도_서지_않는_문서의_줄과_문서를_세지_않는다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    """I2 의 남은 어긋남 — 문서를 가진 객체를 지우거나 그 문서 속성을 지우면, 그 문서의 이름은
    찾지도 보이지도 않는다(문서 칸 · 「이 객체를 언급한 문서」 · 검토함). 그런데 서버 화면
    「문서 속 이름 찾기」 의 찾은 줄 수(확인 전 · 연결 · 아님)와 문서 수에는 그대로 남았다."""
    case = _case(
        client, admin, chosen, battery="BT-{tag}|배터리 셀 {tag}", cover="후면 커버 {tag}"
    )
    _enable(client, admin, db, case.part)
    other = _report(client, admin, case, "둘째 회의록")
    for report in (case.report, other):
        _write_to(client, admin, case, report, f"BT-{case.tag} 팽창. 후면 커버 {case.tag}.", 0)
        battery = _rows(_scan(client, admin, case, db, report), case)["battery"]
        assert _decide(client, admin, (battery["id"], "linked")).status_code == 200

    def counted() -> tuple[tuple[int, int, int], int]:
        got = client.get("/api/mentions/targets", headers=admin.headers)
        assert got.status_code == 200, got.text
        mine = next(one for one in got.json()["types"] if one["slug"] == case.part)
        return (mine["open"], mine["linked"], mine["dismissed"]), got.json()["documents"]

    states, documents = counted()
    assert states == (2, 2, 0)  # 두 편마다 배터리 연결 · 커버 확인 전
    # 둘째 회의록(객체)을 지운다 — 되살릴 수 있어 줄은 남지만 어디에도 서지 않는다.
    gone = client.delete(f"/api/objects/{case.paper}/{other}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    assert counted() == ((1, 1, 0), documents - 1)
    # 문서 속성을 지운다 — 남은 문서도 빠진다. 같은 키로 다시 만들면 돌아온다.
    gone = client.delete(
        f"/api/ontology/types/{case.paper}/properties/body", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text
    assert counted() == ((0, 0, 0), documents - 2)
    _make_property(client, admin, case.paper, key="body", label="본문", data_type="document")
    assert counted() == ((1, 1, 0), documents - 1)


def test_이관_꾸러미는_판단을_담지_않았다고_말한다(
    client: TestClient, admin: Signed, db: Session, chosen: list[str]
) -> None:
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _enable(client, admin, db, case.part)
    _write(client, admin, case, f"후면 커버 {case.tag}", 0)
    row = _rows(_scan(client, admin, case, db), case)["cover"]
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


def _report(client: TestClient, admin: Signed, case: Case, label: str) -> str:
    """보고서 타입의 객체를 하나 더 — 그 id."""
    return str(_make_object(client, admin, case.paper, label=f"{label} {case.tag}")["id"])


def _scanned_before_all(db: Session, reports: list[str]) -> None:
    """그 문서들을 찾은 때를 시험 DB 의 어느 문서보다도 앞으로, 차례대로 박는다(앞의 것이 가장
    오래전) — 찾은 때는 DB 의 `now()` 라, 잇따른 차례에 맡기면 시계가 뒤로 뛸 때 뒤집힌다."""
    oldest = db.scalar(select(func.min(DocumentNameScan.scanned_at)))
    assert oldest is not None
    for minutes, report in enumerate(reports):
        db.execute(
            update(DocumentNameScan)
            .where(
                DocumentNameScan.object_id == uuid.UUID(report), DocumentNameScan.key == "body"
            )
            .values(scanned_at=oldest - timedelta(minutes=len(reports) - minutes))
        )
    db.commit()


def test_전부를_도는_중에_고친_문서는_남은_차례보다_먼저_다시_찾는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I7 — 찾을 차례를 마지막으로 찾은 시각 하나로만 세웠다. 「전부」 가 여러 차례에 걸쳐 도는
    동안 고친 문서는 이번 「전부」 에서 이미 찾은 자리(맨 뒤)에서 남은 문서를 다 기다렸다 —
    화면은 「1분 안에 다시 찾습니다」 라고 하는데. 이제 안 본 문서 · 판이 바뀐 문서가 늘 맨
    앞이고, 뽑아 둔 차례를 30초 넘게 썼으면 다시 뽑아 그 사이 고친 문서를 앞에 세운다."""
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: False)
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _write(client, admin, case, f"후면 커버 {case.tag} 들뜸", 0)
    # 첫 회의록보다 먼저 찾은 문서가 첫 묶음 뒤에도 남게 둘 — 시험 DB 에 이 시험의 문서만
    # 있어도 옛 차례(찾은 시각 하나)라면 고친 문서가 그 뒤에 선다.
    others: list[str] = []
    for label in ("둘째 회의록", "셋째 회의록"):
        others.append(_report(client, admin, case, label))
        _write_to(client, admin, case, others[-1], f"{label} 본문", 0)
    _enable(client, admin, db, case.part)  # 처음 「전부」 — 시험 DB 의 문서를 모두 찾는다
    # 첫 회의록을 고쳐 바뀐 문서만 찾는다 — 그 문서가 가장 최근에 찾은 문서가 된다.
    _write(client, admin, case, f"후면 커버 {case.tag} 다시 들뜸", 1)
    scan.run(db, mark=None, progress=lambda *_a: None, commit=db.commit)
    # 둘은 가장 오래전에 찾은 문서로 박는다 — 찾은 시각(DB 의 now())을 잇따른 차례에 맡기면,
    # 시계가 뒤로 뛸 때 방금 찾은 첫 회의록이 가장 오래전 것으로 찍혀 맨 앞에 섰다.
    _scanned_before_all(db, others)

    # 새 「전부」 — 모든 문서가 차례다. 한 편을 찾은 뒤 첫 회의록을 또 고치고 31초가 지난다.
    everything = _now(db)
    order, clock = _one_by_one(monkeypatch)

    def progress(_label: str, done: int, _total: int) -> None:
        if done == 1:
            _write(client, admin, case, f"후면 커버 {case.tag} 세 번째", 2)
            clock[0] += 31.0

    result = scan.run(db, mark=everything, progress=progress, commit=db.commit)
    assert result["documents"] >= 3 and order[0] != case.report, order
    # 고친 문서가 남은 차례(어제 찾은 문서들)보다 먼저 — 바로 다음 묶음이다.
    assert order[1] == case.report, order
    db.expire_all()
    seen = db.get(DocumentNameScan, (uuid.UUID(case.report), "body"))
    assert seen is not None and seen.revision == 3


def test_처음_찾는_날에도_그사이_고친_문서가_안_본_문서들보다_먼저다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I7 — 타입을 처음 선택한 날의 「전부」 는 모든 문서가 「안 본 문서」 다. 그 무리를 객체
    id 차례로 돌면, 그사이 고친 문서가 수만 편 뒤에 서서 「아직 찾지 않았습니다 — 1분 안에
    찾습니다」 가 틀린다. 안 본 · 바뀐 문서끼리는 최근에 저장한 것부터 찾는다."""
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: False)
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    # 처음 「전부」 는 이 시험의 문서가 생기기 전에 돈다 — 아래 문서는 모두 안 본 문서다.
    _enable(client, admin, db, case.part)
    reports = [case.report, *(_report(client, admin, case, f"회의록 {n}") for n in range(3))]
    # 고칠 문서는 id 가 가장 큰 것 — id 차례라면 남은 문서 뒤에 선다. 가장 먼저 썼다.
    edited = max(reports, key=uuid.UUID)
    written = [edited, *(one for one in reports if one != edited)]
    for report in written:
        _write_to(client, admin, case, report, f"후면 커버 {case.tag} — {report}", 0)
    # 쓴 때는 박는다 — 잇따른 저장의 시각에 맡기면 시계가 뒤로 뛸 때 차례가 뒤집혔다.
    _dated(db, written)

    order, clock = _one_by_one(monkeypatch)

    def progress(_label: str, done: int, _total: int) -> None:
        if done == 1:
            _write_to(client, admin, case, edited, f"후면 커버 {case.tag} 고침", 1)
            # 고친 때도 — 하루 전으로 벌려 둔 다른 문서들보다 뒤.
            db.execute(
                update(ObjectDocument)
                .where(
                    ObjectDocument.object_id == uuid.UUID(edited), ObjectDocument.key == "body"
                )
                .values(updated_at=_now(db))
            )
            db.commit()
            clock[0] += 31.0

    scan.run(db, mark=None, progress=progress, commit=db.commit)
    # 처음엔 가장 최근에 쓴 문서, 그다음은 방금 고친 문서.
    assert order[0] != edited and order[1] == edited, order


def test_무거운_문서가_이어져도_한_묶음은_시간을_넘기면_끊고_비켜_준다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2 보완 — 다른 작업이 기다리는지는 묶음(20편) 사이에서만 봤다. 무거운 문서가 이어지면
    한 묶음 내내 다른 작업이 기다렸다. 이제 한 묶음이 `BATCH_SECONDS` 를 넘기면 그 편까지
    커밋하고 다른 작업이 기다리는지 본다 — 한 편은 늘 끝까지 찾는다."""
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _enable(client, admin, db, case.part)
    for number in range(3):
        made = _report(client, admin, case, f"회의록 {number}")
        _write_to(client, admin, case, made, f"후면 커버 {case.tag} — {number}", 0)
    clock = [0.0]
    monkeypatch.setattr(scan, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    real = scan.scan_document

    def heavy(session: Session, document: Any, names: Any) -> int:
        clock[0] += scan.BATCH_SECONDS + 1.0  # 한 편이 한 묶음의 시간을 넘긴다
        return real(session, document, names)

    monkeypatch.setattr(scan, "scan_document", heavy)
    # 다른 작업이 기다린다.
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: True)
    result = scan.run(db, mark=None, progress=lambda *_a: None, commit=db.commit)
    assert (result["documents"], result["stopped"]) == (1, "yield"), result
    assert result["left"] >= 2, result


def _one_by_one(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[float]]:
    """찾기를 한 편씩 하고(묶음 1), 찾은 문서의 차례와 손으로 돌리는 시계를 돌려준다."""
    monkeypatch.setattr(scan, "BATCH", 1)
    clock = [0.0]
    monkeypatch.setattr(scan, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    order: list[str] = []
    real = scan.scan_document

    def scanning(session: Session, document: Any, names: Any) -> int:
        order.append(str(document.object_id))
        return real(session, document, names)

    monkeypatch.setattr(scan, "scan_document", scanning)
    return order, clock


def test_한_차례는_묶음마다_문서_전부를_다시_줄_세우지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    chosen: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """I6 — 묶음(20편)마다 찾을 차례를 처음부터 다시 뽑았다. 그 질의는 문서 전부를 찾아 본
    기록에 바깥 조인해 줄 세우므로(색인으로 앞 몇 개를 못 집는다) 「전부」 한 바퀴가 문서 수의
    제곱이 됐다 — 10만 편이면 그 질의가 5,000번. 이제 한 번에 수천 편을 뽑아 두고 묶음마다
    꺼내 쓴다."""
    monkeypatch.setattr(scan, "_others_waiting", lambda _db: False)
    case = _case(client, admin, chosen, cover="후면 커버 {tag}")
    _write(client, admin, case, f"후면 커버 {case.tag}", 0)
    for number in range(5):
        made = _report(client, admin, case, f"회의록 {number}")
        _write_to(client, admin, case, made, f"후면 커버 {case.tag} — {number}", 0)
    _enable(client, admin, db, case.part)

    everything = _now(db)
    monkeypatch.setattr(scan, "BATCH", 1)
    monkeypatch.setattr(scan, "time", SimpleNamespace(monotonic=lambda: 0.0))
    statements: list[str] = []

    def seen(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        statements.append(statement)

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", seen)
    try:
        result = scan.run(db, mark=everything, progress=lambda *_a: None, commit=db.commit)
    finally:
        event.remove(bind, "before_cursor_execute", seen)
    documents = int(result["documents"])
    assert documents >= 6 and result["left"] == 0, result
    ordered = [
        one
        for one in statements
        if "FROM object_documents" in one and "ORDER BY" in one and "LIMIT" in one
    ]
    # 뽑아 둔 차례를 다 쓸 때마다 한 번, 남은 것이 없음을 한 번 — 묶음 수(문서 수)가 아니다.
    assert len(ordered) == -(-documents // scan.CHUNK) + 1, len(ordered)
