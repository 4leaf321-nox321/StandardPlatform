"""검토함 결정 기록의 이름 — **보는 사람이 지금 못 보는 객체의 이름은 가린다**(ADR 0112).

결정 기록(`GET /api/review/decisions` — 화면 「결정 기록」 · MCP)과 묶음 복원의 미리 보기는
정한 때의 물음(`question`)과 고른 값 이름(`choice_label`)을 낸다. 결정 기록은 처리 결과의
말(`message` — 정한 사람의 눈으로 지은 경고 · 거절 까닭)도 낸다. 셋 다 그때의 객체 이름을
박아 두고, 기록은 정한 사람 말고도 그 항목의 부서 관리자가 본다. 시스템 관리자가 정한 것이면
그 관리자가 못 보는 다른 부서 · 가려진 타입의 객체 이름이 그대로 섰다 — 관계 제안의 도착,
병합에서 남긴 객체, 지워진 대상과 대신 넣은 객체, 별칭을 추가한 객체, 별칭 경고에 든 객체, 그
뒤에 옮겨 간 객체(2026-12-19 점검). 문서 속 이름은 `test_view_restrictions.py` 가 본다.

계획과 적용 사이에만 생기는 거절(그 사이 끝이 삭제됨 · 다른 객체가 그 별칭을 가짐 …)은 API 로
다시 만들 수 없다 — 그 말은 결정 기록을 그 모양으로 바꿔 두고 본다(`_recorded`).

- 가릴 것이 있을 수 있는 사람(부서로 좁힌 설치 · 타입 · 값 규칙에 걸리는 사람)에게만 가린다.
  시스템 관리자와 기본 설치(전원 조회 · 규칙 없음)의 사람은 기록 그대로 본다.
- 가리는 법을 말하지 않은 종류의 기록은 그런 사람에게 이름 없이 낸다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.objects import lifecycle
from app.modules.objects import review as objreview
from app.modules.objects.models import ObjectAlias, RelationProposal
from app.modules.objects.proposal_review import GONE_QUESTION
from app.modules.ontology.models import ViewRestriction
from app.modules.review.models import ReviewDecision
from app.modules.review.services import UNSHOWN_QUESTION
from app.modules.workspaces.models import Workspace
from tests.api.conftest import Signed, clock_settled
from tests.api.test_lineage import _patch, _world
from tests.api.test_ontology import _make_object, _make_type
from tests.api.test_relation_proposals import _decide, _pair, _propose
from tests.api.test_review import _delete_quietly, _machine_alias, _miss, _vendor_part
from tests.api.test_view_scope import _elsewhere

HIDDEN = "(볼 수 없는 객체)"


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _department(monkeypatch: pytest.MonkeyPatch) -> None:
    """여기서부터 조회를 **전역 + 내 부서**로 좁힌 설치(`VIEW_SCOPE=department`)."""
    monkeypatch.setattr(get_settings(), "view_scope", "department")


def _items(client: TestClient, who: Signed, kind: str, type_slug: str) -> list[dict[str, Any]]:
    got = client.get(
        "/api/review/items", params={"kind": kind, "type": type_slug}, headers=who.headers
    )
    assert got.status_code == 200, got.text
    return [one for one in got.json()["items"] if one["kind"] == kind]


def _applied(
    client: TestClient,
    who: Signed,
    decisions: list[dict[str, Any]],
    *,
    done: int | None = None,
) -> str:
    """검토함에서 정한다 — 묶음 번호. `done` 은 처리될 수(기본은 전부)."""
    planned = client.post(
        "/api/review/plan", json={"decisions": decisions}, headers=who.headers
    )
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert plan["counts"]["blocked"] == 0, plan
    applied = client.post(
        "/api/review/apply",
        json={
            "decisions": plan["decisions"],
            "fingerprint": plan["fingerprint"],
            "mode": "selected",
        },
        headers=who.headers,
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["counts"]["done"] == (len(decisions) if done is None else done), body
    return str(body["batch_id"])


def _decided(client: TestClient, who: Signed, kind: str, batch: str) -> dict[str, Any]:
    got = client.get(
        "/api/review/decisions", params={"kind": kind, "batch": batch}, headers=who.headers
    )
    assert got.status_code == 200, got.text
    (one,) = got.json()["items"]
    return dict(one)


def _undo_line(client: TestClient, who: Signed, batch: str) -> dict[str, Any]:
    got = client.post(
        f"/api/review/batches/{batch}/undo", json={"apply": False}, headers=who.headers
    )
    assert got.status_code == 200, got.text
    (line,) = got.json()["lines"]
    return dict(line)


def _moved(client: TestClient, admin: Signed, type_slug: str, object_id: str, to: str) -> None:
    """객체를 다른 부서로 옮긴다 — 결정은 그때의 부서에 남아 그 관리자가 계속 본다."""
    got = client.post(
        f"/api/objects/{type_slug}/bulk-edit",
        json={"ids": [object_id], "field": "workspace", "value": to, "apply": True},
        headers=admin.headers,
    )
    assert got.status_code == 200 and got.json()["applied"] is True, got.text


def _said(one: dict[str, Any]) -> str:
    return json.dumps(one, ensure_ascii=False)


def _recorded(db: Session, batch: str, message: str) -> None:
    """그 묶음의 결정 기록에 이 말이 남은 것으로 — 계획과 적용 사이에만 생기는 거절의 말."""
    db.execute(
        update(ReviewDecision)
        .where(ReviewDecision.batch_id == uuid.UUID(batch))
        .values(message=message)
    )
    db.commit()


def test_관계_제안의_결정_기록은_못_보는_도착의_이름을_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """시스템 관리자가 확정한 제안의 결정은 출발 객체의 부서에 적힌다 — 그 부서 관리자가 못
    보는 도착 객체의 이름이 물음과 묶음 복원의 말(「… 관계를 해제하고 제안을 다시 엶」)에
    섰다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part, vendor, kind = _pair(client, admin)
    bolt = _make_object(client, admin, part, label=f"볼트{tag}")
    secret = _make_object(client, admin, vendor, label=f"비밀공급사{tag}", workspace_slug=far)
    other = _make_object(client, admin, vendor, label=f"딴공급사{tag}", workspace_slug=far)
    proposal = _propose(client, admin, part, bolt["id"], kind, secret["id"])["proposal"]
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "proposed_relation",
                "item_id": proposal["id"],
                "action": "choose",
                "value": "accept",
            }
        ],
    )
    # 객체 화면에서 거절한 것도 결정 기록에 선다 — 그 물음은 관계 종류뿐이다.
    outside = _propose(client, admin, part, bolt["id"], kind, other["id"])["proposal"]
    assert _decide(client, admin, outside["id"], "reject").status_code == 200

    stored = f"「볼트{tag}」 —공급받음→ 「비밀공급사{tag}」 을(를) 이을까요?"
    masked = f"「볼트{tag}」 —공급받음→ 「{HIDDEN}」 을(를) 이을까요?"

    def outside_question() -> str:
        got = client.get(
            "/api/review/decisions",
            params={"kind": "proposed_relation"},
            headers=manager.headers,
        )
        assert got.status_code == 200, got.text
        (one,) = [row for row in got.json()["items"] if row["item_id"] == outside["id"]]
        return str(one["question"])

    # 기본 설치(전원 조회 · 규칙 없음)는 기록 그대로다.
    assert _decided(client, manager, "proposed_relation", batch)["question"] == stored

    # 타입 규칙(공급사는 먼 부서만)에 걸리는 관리자 — 전원 조회 설치여도 가린다.
    ruled = client.post(
        "/api/ontology/view-restrictions",
        json={"type_slug": vendor, "kind": "type", "workspaces": [far]},
        headers=admin.headers,
    )
    assert ruled.status_code == 201, ruled.text
    seen = _decided(client, manager, "proposed_relation", batch)
    assert seen["question"] == masked and seen["choice_label"] == "확정", seen
    db.execute(delete(ViewRestriction))
    db.commit()

    _department(monkeypatch)
    seen = _decided(client, manager, "proposed_relation", batch)
    assert seen["question"] == masked and f"비밀공급사{tag}" not in _said(seen), seen
    line = _undo_line(client, manager, batch)
    assert line["status"] == "undo", line
    assert line["question"] == masked, line
    # 복원의 말도 이 사람에게 — 도착의 이름 대신 가린 이름.
    assert f"비밀공급사{tag}" not in _said(line) and HIDDEN in line["message"], line
    assert outside_question() == f"관계 제안 — {kind}"
    # 시스템 관리자는 그대로 본다.
    assert _decided(client, admin, "proposed_relation", batch)["question"] == stored
    assert f"비밀공급사{tag}" in _undo_line(client, admin, batch)["message"]

    # 확정하려는 사이 끝이 삭제돼 거절된 말(OBJECTS-141)에도 그 끝의 이름이 든다 — 못 보는
    # 도착은 가리고, 보이는 출발은 그대로.
    deleted = (
        f"도착 객체 「비밀공급사{tag}」 이(가) 삭제돼 확정할 수 없습니다 — 거절하거나, 객체를 "
        "되살린 뒤 확정하세요."
    )
    _recorded(db, batch, deleted)
    seen = _decided(client, manager, "proposed_relation", batch)
    assert seen["message"] == deleted.replace(f"비밀공급사{tag}", HIDDEN), seen
    assert _decided(client, admin, "proposed_relation", batch)["message"] == deleted
    # 이름에 줄바꿈이 들어도 가린다 — 이름 검사는 길이만 봐서 줄바꿈이 든 이름이 저장된다.
    _recorded(db, batch, deleted.replace(f"비밀공급사{tag}", f"비밀\n공급사{tag}"))
    seen = _decided(client, manager, "proposed_relation", batch)
    assert seen["message"] == deleted.replace(f"비밀공급사{tag}", HIDDEN), seen
    source_deleted = deleted.replace("도착", "출발").replace(f"비밀공급사{tag}", f"볼트{tag}")
    _recorded(db, batch, source_deleted)
    assert _decided(client, manager, "proposed_relation", batch)["message"] == source_deleted

    # 그 제안이 지금 없으면 끝을 확인할 수 없다 — 물음은 이름 없이, 말의 끝 이름은 가려서.
    db.execute(
        delete(RelationProposal).where(RelationProposal.id == uuid.UUID(proposal["id"]))
    )
    db.commit()
    seen = _decided(client, manager, "proposed_relation", batch)
    assert seen["question"] == GONE_QUESTION, seen
    assert seen["message"] == source_deleted.replace(f"볼트{tag}", HIDDEN), seen
    seen = _decided(client, admin, "proposed_relation", batch)
    assert seen["question"] == stored and seen["message"] == source_deleted


def test_병합_결정_기록은_못_보는_남긴_객체의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """병합 후보의 결정은 남길 것으로 추천한 객체의 부서에 적힌다. 부서를 넘는 묶음에서 사람이
    다른 부서의 객체를 남기면, 고른 값 이름에 그 객체의 이름이 섰다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    # 식별자가 있는 우리 것이 추천(남길 것)이다.
    ours = _make_object(client, admin, vendor, label=f"boltco-{tag}", key=f"K-{tag}")
    theirs = _make_object(client, admin, vendor, label=f"BOLTCO-{tag}", workspace_slug=far)
    (item,) = _items(client, admin, "duplicate", vendor)
    assert item["recommended"] == ours["id"], item
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "duplicate",
                "item_id": item["id"],
                "action": "choose",
                "value": theirs["id"],
            }
        ],
    )
    stored = f"「boltco-{tag}」 2개를 하나로 병합할까요?"
    seen = _decided(client, manager, "duplicate", batch)
    assert seen["question"] == stored and seen["choice_label"] == f"BOLTCO-{tag}", seen

    _department(monkeypatch)
    seen = _decided(client, manager, "duplicate", batch)
    # 추천한 것은 우리 부서 것이라 보인다 — 남긴 다른 부서의 것만 가린다. 이름이 없는 말은
    # 그대로.
    assert seen["question"] == stored, seen
    assert seen["choice_label"] == HIDDEN and f"BOLTCO-{tag}" not in _said(seen), seen
    assert seen["message"] == "병합은 복원할 수 없습니다.", seen
    line = _undo_line(client, manager, batch)
    assert line["choice_label"] == HIDDEN and f"BOLTCO-{tag}" not in _said(line), line
    assert _decided(client, admin, "duplicate", batch)["choice_label"] == f"BOLTCO-{tag}"


def test_병합_결정_기록은_추천한_객체를_못_보게_되면_물음의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """추천한(남길) 객체가 그 뒤에 다른 부서로 옮겨 가면, 결정이 적힌 부서의 관리자에게 물음의
    그 이름을 가린다 — 객체 수는 남긴다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    ours = _make_object(client, admin, vendor, label=f"nutco-{tag}", key=f"N-{tag}")
    _make_object(client, admin, vendor, label=f"NUTCO-{tag}")
    (item,) = _items(client, admin, "duplicate", vendor)
    batch = _applied(
        client, admin, [{"kind": "duplicate", "item_id": item["id"], "action": "accept"}]
    )
    _department(monkeypatch)
    assert _decided(client, manager, "duplicate", batch)["choice_label"] == f"nutco-{tag}"
    _moved(client, admin, vendor, ours["id"], far)
    seen = _decided(client, manager, "duplicate", batch)
    assert seen["question"] == f"「{HIDDEN}」 2개를 하나로 병합할까요?", seen
    assert seen["choice_label"] == HIDDEN and f"nutco-{tag}" not in _said(seen).lower(), seen
    assert _decided(client, admin, "duplicate", batch)["choice_label"] == f"nutco-{tag}"


def test_병합_결정_기록은_거절_까닭에_든_못_보는_객체의_이름도_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """진 쪽을 가리키는 것이 많으면 병합은 작업으로 가라며 거절하고, 그 말에 진 쪽의 이름이
    든다(`lifecycle._require_inline`). 추천(가리키는 것이 많은 것) 대신 다른 것을 남기면 요청
    안에서 그렇게 거절된다 — 그 객체가 그 뒤에 다른 부서로 옮겨 가면, 결정이 적힌 부서의
    관리자에게 말의 그 이름도 가린다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor, part = _vendor_part(client, admin)
    popular = _make_object(client, admin, vendor, label=f"bigco-{tag}")
    other = _make_object(client, admin, vendor, label=f"BIGCO-{tag}")
    _make_object(client, admin, part, label=f"볼트{tag}", properties={"vendor": popular["id"]})
    # 가리키는 것이 하나라도 있으면 작업으로 — 추천을 남기면 옮길 것이 없어 요청 안에서 된다.
    monkeypatch.setattr(lifecycle, "REWRITE_INLINE", 0)
    (item,) = _items(client, admin, "duplicate", vendor)
    assert item["recommended"] == popular["id"], item
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "duplicate",
                "item_id": item["id"],
                "action": "choose",
                "value": other["id"],
            }
        ],
        done=0,
    )
    monkeypatch.setattr(lifecycle, "REWRITE_INLINE", 20_000)
    refused = _decided(client, admin, "duplicate", batch)
    assert refused["status"] == "refused", refused
    assert refused["message"].startswith(f"bigco-{tag}을(를) 가리키는 것이 "), refused
    assert _decided(client, manager, "duplicate", batch)["message"] == refused["message"]

    _department(monkeypatch)
    _moved(client, admin, vendor, popular["id"], far)
    seen = _decided(client, manager, "duplicate", batch)
    assert seen["question"] == f"「{HIDDEN}」 2개를 하나로 병합할까요?", seen
    assert seen["message"] == refused["message"].replace(f"bigco-{tag}", HIDDEN, 1), seen
    assert f"bigco-{tag}" not in _said(seen), seen
    # 일부만 병합한 말의 뒤에 선 거절도 같다.
    partial = f"1개만 병합 — 나머지는 막힘: {refused['message']} 채우지 않은 칸: 시리얼(…)"
    _recorded(db, batch, partial)
    seen = _decided(client, manager, "duplicate", batch)
    assert seen["message"] == partial.replace(f"bigco-{tag}", HIDDEN, 1), seen
    assert _decided(client, admin, "duplicate", batch)["message"] == partial


def test_지워진_것을_가리키는_칸의_결정_기록은_못_보는_대상과_대신_넣은_것의_이름을_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """결정은 그 칸을 가진 줄의 부서에 적힌다 — 다른 부서의 지워진 공급사 이름이 물음에, 대신
    넣은 다른 부서 공급사의 이름이 고른 값 이름에 섰다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor, part = _vendor_part(client, admin)
    dead = _make_object(client, admin, vendor, label=f"옛공급사{tag}", workspace_slug=far)
    fresh = _make_object(client, admin, vendor, label=f"새공급사{tag}", workspace_slug=far)
    _make_object(client, admin, part, label=f"볼트{tag}", properties={"vendor": dead["id"]})
    _delete_quietly(db, dead["id"])
    (item,) = _items(client, admin, "broken_ref", part)
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "broken_ref",
                "item_id": item["id"],
                "action": "choose",
                "value": fresh["id"],
            }
        ],
    )
    stored = (
        f"「공급사」 칸 1건이 지워진 「옛공급사{tag}」 을(를) 가리킵니다 — 무엇으로 바꿀까요?"
    )
    seen = _decided(client, manager, "broken_ref", batch)
    assert seen["question"] == stored and seen["choice_label"] == f"새공급사{tag}", seen

    _department(monkeypatch)
    masked = f"「공급사」 칸 1건이 지워진 「{HIDDEN}」 을(를) 가리킵니다 — 무엇으로 바꿀까요?"
    seen = _decided(client, manager, "broken_ref", batch)
    assert seen["question"] == masked and seen["choice_label"] == HIDDEN, seen
    line = _undo_line(client, manager, batch)
    assert line["question"] == masked and line["choice_label"] == HIDDEN, line
    assert "옛공급사" not in _said(line) and "새공급사" not in _said(line), line
    admin_seen = _decided(client, admin, "broken_ref", batch)
    assert admin_seen["question"] == stored and admin_seen["choice_label"] == f"새공급사{tag}"
    # 줄마다의 저장 검사가 그 칸의 대상이 아니라고 뺀 말에는 대신 넣은 것의 이름이 든다.
    wrong = (
        "1건은 저장할 수 없어 제외합니다 — 참조 칸의 대상이 아닌 것을 가리킵니다: 공급사 — "
        f"「새공급사{tag}」(공급사)는 대상이 아닙니다. 부품 만 됩니다"
    )
    _recorded(db, batch, wrong)
    seen = _decided(client, manager, "broken_ref", batch)
    assert seen["message"] == wrong.replace(f"새공급사{tag}", HIDDEN), seen
    assert _decided(client, admin, "broken_ref", batch)["message"] == wrong


def test_별칭_후보의_결정_기록은_못_보는_객체의_이름을_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """별칭 후보의 결정은 맨 위 추천의 부서에 적힌다 — 사람이 다른 부서의 객체를 골라 별칭을
    추가하면 고른 값 이름(「객체(타입)」)에 그 객체의 이름이 섰다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    tool = _make_type(client, admin, label="툴")
    # 말은 이 시험만의 것으로 — 붙인 별칭은 시험 DB 에 남아 다른 시험의 통합 검색
    # (「Ansys Fluet」 0건)에 걸린다.
    near = _make_object(client, admin, tool, label=f"Qorvex Fluent {tag}")
    secret = _make_object(client, admin, tool, label=f"Zq Abaqus {tag}", workspace_slug=far)
    _miss(db, tool, f"Qorvex Fluet {tag}")
    (item,) = _items(client, admin, "alias_candidate", tool)
    assert item["recommended"] == near["id"], item
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "alias_candidate",
                "item_id": item["id"],
                "action": "choose",
                "value": secret["id"],
            }
        ],
    )
    question = f"「Qorvex Fluet {tag}」 을(를) 무엇의 별칭으로 추가할까요?"
    chosen = f"Zq Abaqus {tag}(툴)"
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["question"] == question and seen["choice_label"] == chosen, seen

    _department(monkeypatch)
    seen = _decided(client, manager, "alias_candidate", batch)
    # 물음은 못 찾은 말뿐이라 그대로 — 고른 값 이름만 가린다.
    assert seen["question"] == question and seen["choice_label"] == HIDDEN, seen
    line = _undo_line(client, manager, batch)
    assert line["choice_label"] == HIDDEN and "Abaqus" not in _said(line), line
    assert _decided(client, admin, "alias_candidate", batch)["choice_label"] == chosen


def test_별칭_후보의_결정_기록은_말에_든_못_보는_다른_객체의_이름을_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """별칭을 붙인 뒤의 경고(「같은 타입의 「X」 의 이름(식별자)과 같습니다」)는 정한 사람의
    눈으로 X 를 적는다(`aliases.holder_name`). 시스템 관리자가 정하면 남의 부서 객체의 이름이
    그대로 들고, 결정은 고른 객체의 부서에 적혀 그 부서 관리자가 읽었다 — 그 관리자는 그
    객체의 상세에서 404 를 받는다(2026-12-19 반박 검토의 탐침)."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    tool = _make_type(client, admin, label="툴", key_policy="optional")
    word = f"WqPatran{tag}"
    near = _make_object(client, admin, tool, label=f"Wq Patranz {tag}")
    miss = _miss(db, tool, word)
    # 워커가 미리 계산해 둔 「이것 아닐까」 — 그때는 near 뿐이었다(다시 계산하기 전).
    miss.suggested = [{"id": near["id"], "matched": "label", "score": 0.8}]
    miss.suggested_at = datetime.now(UTC)
    db.commit()
    # 그 뒤에 먼 부서에 그 말을 식별자로 쓰는 객체가 생겼다.
    secret = _make_object(
        client, admin, tool, label=f"비밀객체{tag}", key=word, workspace_slug=far
    )
    (item,) = _items(client, admin, "alias_candidate", tool)
    assert item["recommended"] == near["id"], item
    batch = _applied(
        client, admin, [{"kind": "alias_candidate", "item_id": item["id"], "action": "accept"}]
    )
    warned = _decided(client, admin, "alias_candidate", batch)["message"]
    assert f"같은 타입의 「비밀객체{tag}」 의 이름(식별자)과 같습니다" in warned, warned
    # 기본 설치(전원 조회 · 규칙 없음)는 기록 그대로다.
    assert _decided(client, manager, "alias_candidate", batch)["message"] == warned

    _department(monkeypatch)
    hidden = client.get(f"/api/objects/{tool}/{secret['id']}", headers=manager.headers)
    assert hidden.status_code == 404, hidden.text
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == warned.replace(f"비밀객체{tag}", "볼 수 없는 객체"), seen
    assert f"비밀객체{tag}" not in _said(seen), seen
    # 고른 객체는 우리 부서 것이라 그대로.
    assert seen["choice_label"] == f"Wq Patranz {tag}(툴)", seen
    assert _decided(client, admin, "alias_candidate", batch)["message"] == warned

    # 그 사이 다른 객체가 그 별칭을 가져 거절된 말(OBJECTS-114)도 같다 — 보이는 객체(그 별칭을
    # 가진 near)의 이름은 그대로, 못 보는 객체의 이름은 가린다.
    def held(name: str) -> str:
        return (
            f"「{word}」 은(는) 이미 {name}의 별칭입니다 — 같은 별칭이 둘이면 어느 쪽인지 "
            "아무도 모릅니다. 그쪽 별칭을 먼저 정리하세요."
        )

    _recorded(db, batch, held(f"비밀객체{tag}"))
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == held("볼 수 없는 객체"), seen
    _recorded(db, batch, held(f"Wq Patranz {tag}"))
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == held(f"Wq Patranz {tag}"), seen
    # 그 이름을 지금 다시 찾을 수 없으면(그 뒤 이름이 바뀌었다) — 가린다.
    renamed = warned.replace(f"비밀객체{tag}", f"옛이름{tag}")
    _recorded(db, batch, renamed)
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == warned.replace(f"비밀객체{tag}", "볼 수 없는 객체"), seen
    assert _decided(client, admin, "alias_candidate", batch)["message"] == renamed
    # 이름에 줄바꿈이 들어도 가린다(경고 · OBJECTS-114 둘 다).
    _recorded(db, batch, warned.replace(f"비밀객체{tag}", f"비밀\n객체{tag}"))
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == warned.replace(f"비밀객체{tag}", "볼 수 없는 객체"), seen
    _recorded(db, batch, held(f"비밀\n객체{tag}"))
    seen = _decided(client, manager, "alias_candidate", batch)
    assert seen["message"] == held("볼 수 없는 객체"), seen


def test_검수_대기_별칭의_결정_기록은_객체를_못_보게_되면_이름_없이(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """물음의 별칭과 이름은 둘 다 그 객체의 것이다 — 객체가 그 뒤에 다른 부서로 옮겨 가면,
    결정이 적힌 부서의 관리자에게 둘 다 빼고 말한다. 무엇이었는지 다시 찾을 수 없어도 이름
    없이."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    ansys = _make_object(client, admin, vendor, label=f"Ansys{tag}")
    alias_id = _machine_alias(db, vendor, ansys["id"], f"앤시스{tag}")
    batch = _applied(
        client,
        admin,
        [
            {
                "kind": "alias_review",
                "item_id": alias_id,
                "action": "choose",
                "value": "approve",
            }
        ],
    )
    stored = f"「앤시스{tag}」 이(가) Ansys{tag}의 별칭이 맞나요?"
    _department(monkeypatch)
    # 자기 부서 객체는 보인다 — 그대로.
    assert _decided(client, manager, "alias_review", batch)["question"] == stored

    _moved(client, admin, vendor, ansys["id"], far)
    seen = _decided(client, manager, "alias_review", batch)
    assert seen["question"] == objreview.ALIAS_HIDDEN_QUESTION, seen
    assert seen["choice_label"] == "확인" and tag not in _said(seen), seen
    assert _decided(client, admin, "alias_review", batch)["question"] == stored
    # 그 줄만 막힌 거절의 말은 앞에 별칭을 단다(`aliases.review`) — 물음처럼 그 별칭을 뗀다.
    refused = f"「앤시스{tag}」: 부서 관리자만 할 수 있습니다."
    _recorded(db, batch, refused)
    seen = _decided(client, manager, "alias_review", batch)
    assert seen["message"] == "부서 관리자만 할 수 있습니다." and tag not in _said(seen), seen
    assert _decided(client, admin, "alias_review", batch)["message"] == refused

    # 처리 기록에 객체가 없고(막힌 결정의 모양) 별칭도 지금 없으면 — 확인할 수 없어 이름 없이.
    db.execute(
        update(ReviewDecision)
        .where(ReviewDecision.batch_id == uuid.UUID(batch))
        .values(undo={})
    )
    db.execute(delete(ObjectAlias).where(ObjectAlias.id == uuid.UUID(alias_id)))
    db.commit()
    seen = _decided(client, manager, "alias_review", batch)
    assert seen["question"] == objreview.ALIAS_GONE_QUESTION, seen
    assert seen["message"] == "부서 관리자만 할 수 있습니다." and tag not in _said(seen), seen
    assert _decided(client, admin, "alias_review", batch)["question"] == stored


def test_낡은_파생물의_결정_기록은_파생물을_못_보게_되면_이름을_가린다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    far = _elsewhere(client, admin)
    world, ids = _world(client, admin)
    clock_settled()
    _patch(client, admin, world.cad, ids["cad"]["id"], properties={"rev": "C"})
    (item,) = _items(client, admin, "stale_lineage", world.mesh)
    batch = _applied(
        client, admin, [{"kind": "stale_lineage", "item_id": item["id"], "action": "accept"}]
    )
    stored = "「M-12」 의 원천이 바뀌었습니다 — 영향을 확인할까요?"
    # 다시 고정이 그 사이 해제된 선을 만나 거절한 말(OBJECTS-135)에는 파생물의 이름이 든다.
    stranger = (
        f"M-12의 원천 계보 선이 아닙니다: {uuid.uuid4()} — 계보 화면의 위(원천) 줄에서 "
        "고르세요."
    )
    _recorded(db, batch, stranger)
    _department(monkeypatch)
    seen = _decided(client, manager, "stale_lineage", batch)
    assert seen["question"] == stored and seen["message"] == stranger, seen

    _moved(client, admin, world.mesh, ids["mesh"]["id"], far)
    seen = _decided(client, manager, "stale_lineage", batch)
    assert seen["question"] == f"「{HIDDEN}」 의 원천이 바뀌었습니다 — 영향을 확인할까요?"
    assert seen["choice_label"] == "영향 없음 확인", seen
    assert seen["message"] == stranger.replace("M-12", HIDDEN, 1), seen
    seen = _decided(client, admin, "stale_lineage", batch)
    assert seen["question"] == stored and seen["message"] == stranger


def test_가리는_법을_말하지_않은_종류의_결정은_가릴_것이_있을_수_있는_사람에게_이름_없이(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """무엇을 박았는지 모르는 종류(등록되지 않았거나 `Provider.shown_decisions` 가 없는 종류)의
    기록을 그대로 내면 새 종류 하나가 가린 이름을 낸다 — 가릴 것이 있을 수 있는 사람에게는
    물음을 이름 없이, 고른 값 이름과 말을 비워 낸다."""
    kind = f"zz_{uuid.uuid4().hex[:8]}"
    workspace_id = db.scalar(select(Workspace.id).where(Workspace.slug == manager.workspace))
    row = ReviewDecision(
        batch_id=uuid.uuid4(),
        kind=kind,
        item_id="x",
        question="「비밀과제」 을(를) 정할까요?",
        action="accept",
        choice="c",
        choice_label="비밀값",
        status="done",
        message="「비밀과제」 를 처리했습니다.",
        workspace_id=workspace_id,
    )
    db.add(row)
    db.commit()
    batch = str(row.batch_id)
    try:
        # 기본 설치는 기록 그대로다.
        seen = _decided(client, manager, kind, batch)
        assert (
            seen["question"] == "「비밀과제」 을(를) 정할까요?"
            and seen["choice_label"] == "비밀값"
            and seen["message"] == "「비밀과제」 를 처리했습니다."
        )

        _department(monkeypatch)
        seen = _decided(client, manager, kind, batch)
        assert seen["question"] == UNSHOWN_QUESTION.format(label=kind), seen
        assert seen["choice_label"] == "" and seen["message"] == "", seen
        assert "비밀" not in _said(seen), seen
        seen = _decided(client, admin, kind, batch)
        assert (
            seen["question"] == "「비밀과제」 을(를) 정할까요?"
            and seen["choice_label"] == "비밀값"
            and seen["message"] == "「비밀과제」 를 처리했습니다."
        )
    finally:
        # 등록되지 않은 종류의 기록을 시험 DB 에 남기지 않는다(다른 시험의 결정 기록 · 정확도).
        db.rollback()
        db.execute(delete(ReviewDecision).where(ReviewDecision.kind == kind))
        db.commit()
