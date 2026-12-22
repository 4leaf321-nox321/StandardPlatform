"""정의 제안(ADR 0096) — 정의를 **적용 대신 쌓고**, 시스템 관리자가 검토함에서 적용 · 거절한다.

- 제안은 로그인한 누구나(토큰은 `objects:write` 만으로). 그 자리에서 센 계획을 함께 남긴다 —
  오류가 있거나 바뀌는 것이 없으면 받지 않고, 같은 사람의 같은 계획은 있는 것을 돌려준다.
- 적용은 지금 다시 센 계획의 지문이 제안 때와 같을 때만 — 그새 정의가 바뀌었으면 막고
  「다시 셈」. 적용은 정의 가져오기와 같은 길(스냅샷 · 감사 `ontology.import`).
- 거절은 되돌린다(다시 엶). 제안한 사람은 철회한다.
- **사람만 정한다** — 토큰은 어느 범위여도 적용 · 거절 · 복원을 못 한다. 「적용」 의 값은 그
  줄에 실린 계획의 지문을 들어, 읽은 뒤 「다시 셈」 이 계획을 바꿨으면 옛 값은 막힌다.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.ontology.models import OntologyProposal
from app.shared.errors import Conflict
from tests.api.conftest import Signed, maintenance_counts

KIND = "definition_proposal"


def _hex() -> str:
    return uuid.uuid4().hex[:10]


def _schema(
    slug: str, *, label: str = "협력사", extra: list[dict[str, Any]] | None = None
) -> Any:
    return {
        "types": [
            {
                "slug": slug,
                "label": label,
                "key_policy": "optional",
                "properties": [
                    {"key": "country", "label": "국가", "data_type": "text"},
                    *(extra or []),
                ],
            }
        ]
    }


def _propose(client: TestClient, who: Signed | dict[str, str], body: dict[str, Any]) -> Any:
    headers = who.headers if isinstance(who, Signed) else who
    return client.post("/api/ontology/proposals", json=body, headers=headers)


def _token(client: TestClient, who: Signed, scopes: list[str]) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"proposal-{_hex()}", "scopes": scopes},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}", "X-SP-Tool": "ontology_propose"}


def _items(client: TestClient, who: Signed) -> dict[str, dict[str, Any]]:
    got = client.get("/api/review/items", params={"kind": KIND}, headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["id"]: one for one in got.json()["items"] if one["kind"] == KIND}


def _value(client: TestClient, who: Signed, item_id: str, name: str) -> str:
    """그 항목의 후보 값 — 「적용」 은 읽은 계획의 지문이 묶여 있어(`accept:<지문>`) 항목에서
    읽는다."""
    item = _items(client, who)[item_id]
    return next(
        str(one["value"]) for one in item["choices"] if one["value"].split(":")[0] == name
    )


def _plan(
    client: TestClient, who: Signed | dict[str, str], item_id: str, value: str
) -> dict[str, Any]:
    headers = who.headers if isinstance(who, Signed) else who
    planned = client.post(
        "/api/review/plan",
        json={
            "mode": "decisions",
            "decisions": [
                {"kind": KIND, "item_id": item_id, "action": "choose", "value": value}
            ],
        },
        headers=headers,
    )
    assert planned.status_code == 200, planned.text
    return dict(planned.json())


def _decide(client: TestClient, who: Signed, item_id: str, value: str) -> dict[str, Any]:
    plan = _plan(client, who, item_id, _value(client, who, item_id, value))
    applied = client.post(
        "/api/review/apply",
        json={"decisions": plan["decisions"], "fingerprint": plan["fingerprint"]},
        headers=who.headers,
    )
    assert applied.status_code == 200, applied.text
    return dict(applied.json())


def _row(db: Session, proposal_id: str) -> OntologyProposal:
    db.expire_all()
    found = db.get(OntologyProposal, uuid.UUID(proposal_id))
    assert found is not None
    return found


def _type_slugs(client: TestClient, admin: Signed) -> set[str]:
    got = client.get("/api/ontology/types", headers=admin.headers)
    assert got.status_code == 200, got.text
    return {one["slug"] for one in got.json()}


def test_구성원의_AI_가_제안하고_관리자가_검토함에서_적용한다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    slug = f"vendor_{_hex()}"
    headers = _token(client, member, ["read", "objects:write"])
    # 정의 가져오기는 막혀 있다(시스템 관리자 · ontology:write) — 그래서 제안이다.
    direct = client.post("/api/ontology/import", json=_schema(slug), headers=headers)
    assert direct.status_code == 403, direct.text

    before = maintenance_counts(client, admin).get("ontology_proposals", 0)
    made = _propose(
        client,
        headers,
        {
            "schema": _schema(slug),
            "note": "공급 계약서 3건에서 협력사 · 국가가 반복",
            "origin_ref": "계약서-2026.docx",
        },
    )
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["status"] == "proposed" and body["created"] is True
    assert body["summary"] == f"타입 새로 1({slug}) · 속성 새로 1"
    assert body["tool"] == "ontology_propose" and body["token_name"].startswith("proposal-")
    assert body["plan"]["errors"] == [] and body["plan"]["applied"] is False
    assert any("source 없이 새 정의" in one for one in body["plan"]["warnings"]), body
    assert slug not in _type_slugs(client, admin), "제안은 아무것도 안 바꾼다"
    assert maintenance_counts(client, admin).get("ontology_proposals", 0) == before + 1
    assert "ontology_proposals" not in maintenance_counts(client, member)

    # 같은 사람이 같은 계획을 또 내면 있는 것.
    again = _propose(client, headers, {"schema": _schema(slug)})
    assert again.status_code == 200 and again.json()["id"] == body["id"], again.text
    assert again.json()["created"] is False

    # 구성원은 자기 것만, 관리자는 전부.
    mine = client.get("/api/ontology/proposals", headers=member.headers).json()
    assert [one["id"] for one in mine if one["id"] == body["id"]] == [body["id"]]
    assert any(
        one["id"] == body["id"]
        for one in client.get("/api/ontology/proposals", headers=admin.headers).json()
    )

    # 검토함 — 구성원은 검토함을 못 연다(적용 · 거절은 시스템 관리자).
    denied = client.get("/api/review/items", params={"kind": KIND}, headers=member.headers)
    assert denied.status_code == 403, denied.text
    item = _items(client, admin)[body["id"]]
    assert [one["value"] for one in item["choices"]] == [
        f"accept:{body['fingerprint'][:16]}",
        "replan",
        "reject",
    ]
    assert item["recommended"] is None and item["confidence"] is None
    assert any("계약서-2026.docx" in line for line in item["evidence"])
    assert any("AI 도구 ontology_propose" in line for line in item["evidence"])
    assert f"타입 새로: {slug}" in item["evidence"], "줄은 검토함이 「 · 」 로 잇는다"
    assert item["type_slug"] == slug and item["type_label"] == slug, "아직 없는 타입"

    done = _decide(client, admin, body["id"], "accept")
    assert done["counts"].get("done") == 1, done
    assert slug in _type_slugs(client, admin)
    row = _row(db, body["id"])
    assert row.status == "accepted" and row.snapshot_id is not None
    audit = db.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "ontology.import", AuditEntry.target_id == row.snapshot_id
        )
    ).one()
    assert audit.reason == f"정의 제안 {row.id}"
    assert body["id"] not in _items(client, admin), "처리하면 검토함에서 빠진다"
    # 처리된 것은 철회 · 다시 셈하지 못한다.
    late = client.post(
        f"/api/ontology/proposals/{body['id']}/withdraw", headers=member.headers
    )
    assert late.status_code == 409 and "ONTOLOGY-0109" in late.text, late.text


def test_그새_정의가_바뀌면_적용을_막고_다시_셈하면_새_계획으로(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    slug = f"vendor_{_hex()}"
    made = _propose(
        client,
        member,
        {
            "schema": _schema(
                slug, extra=[{"key": "grade", "label": "등급", "data_type": "text"}]
            )
        },
    )
    assert made.status_code == 201, made.text
    proposal = made.json()
    # 그 사이 관리자가 같은 타입을 국가만으로 먼저 만들었다 — 계획이 달라진다.
    direct = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json=_schema(slug),
        headers=admin.headers,
    )
    assert direct.status_code == 200 and direct.json()["applied"] is True, direct.text

    value = _value(client, admin, proposal["id"], "accept")
    plan = _plan(client, admin, proposal["id"], value)
    outcome = next(one for one in plan["outcomes"] if one["item_id"] == proposal["id"])
    assert outcome["status"] == "blocked" and "다시 셈" in outcome["message"], outcome

    replanned = _decide(client, admin, proposal["id"], "replan")
    assert replanned["counts"].get("done") == 1, replanned
    row = _row(db, proposal["id"])
    assert row.status == "proposed" and row.fingerprint != proposal["fingerprint"]
    assert row.summary == f"속성 새로 1({slug}.grade)"
    item = _items(client, admin)[proposal["id"]]
    assert item["question"] == f"정의 제안 「속성 새로 1({slug}.grade)」 을(를) 적용할까요?"
    assert item["type_slug"] == slug and item["type_label"] == "협력사"

    done = _decide(client, admin, proposal["id"], "accept")
    assert done["counts"].get("done") == 1, done
    props = client.get(f"/api/ontology/types/{slug}/properties", headers=admin.headers).json()
    assert {one["key"] for one in props} >= {"country", "grade"}


def test_그새_정의가_바뀌어도_같은_제안을_다시_보내면_둘이_되지_않고_다시_센다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """같은 사람 · 같은 원천 · 같은 정의면 계획이 달라졌어도 앞 제안 하나다. 예전에는 저장된
    계획의 지문으로 겹침을 봐서, 제안 뒤 정의가 조금만 바뀌어도 시간이 다 돼 다시 보낸 AI 의
    같은 제안이 P1 곁에 P2 로 섰다 — 하나를 적용하면 다른 하나는 영영 「다시 셈」 이다."""
    slug = f"vendor_{_hex()}"
    schema = _schema(slug, extra=[{"key": "grade", "label": "등급", "data_type": "text"}])
    first = _propose(client, member, {"schema": schema, "source": "contract-kit"})
    assert first.status_code == 201, first.text
    proposal = first.json()
    # 그 사이 관리자가 같은 타입을 국가만으로 먼저 만들었다 — 계획이 달라진다.
    direct = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json=_schema(slug),
        headers=admin.headers,
    )
    assert direct.status_code == 200 and direct.json()["applied"] is True, direct.text

    # 키의 차례만 다른 같은 정의 — JSONB 로 견준다.
    resent_schema = {
        "types": [{**dict(reversed(list(schema["types"][0].items())))}],
    }
    again = _propose(client, member, {"schema": resent_schema, "source": "contract-kit"})
    assert again.status_code == 200, again.text
    assert again.json()["id"] == proposal["id"] and again.json()["created"] is False
    # 앞 제안의 계획을 지금 정의로 다시 셌다.
    assert again.json()["fingerprint"] != proposal["fingerprint"]
    assert again.json()["summary"] == f"속성 새로 1({slug}.grade)"
    row = _row(db, proposal["id"])
    assert row.fingerprint == again.json()["fingerprint"]
    opened = [
        one
        for one in db.scalars(
            select(OntologyProposal).where(OntologyProposal.status == "proposed")
        )
        if any(t.get("slug") == slug for t in (one.schema or {}).get("types", []))
    ]
    assert [str(one.id) for one in opened] == [proposal["id"]]
    replans = db.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "ontology.proposal.replan",
            AuditEntry.target_id == row.id,
        )
    ).all()
    assert len(replans) == 1 and replans[0].changes == {"changed": True, "resent": True}

    # 원천이 다르면 다른 제안이다(누가 · 어디서 낸 것인지가 다르다).
    other = _propose(client, member, {"schema": schema, "source": "other-kit"})
    assert other.status_code == 201 and other.json()["id"] != proposal["id"], other.text


def test_거절은_되돌리고_철회는_제안한_사람만(
    client: TestClient, admin: Signed, member: Signed, manager: Signed, db: Session
) -> None:
    first = _propose(client, member, {"schema": _schema(f"vendor_{_hex()}")}).json()
    rejected = _decide(client, admin, first["id"], "reject")
    assert rejected["counts"].get("done") == 1, rejected
    assert _row(db, first["id"]).status == "rejected"
    listed = client.get(
        "/api/ontology/proposals", params={"status": "rejected"}, headers=member.headers
    ).json()
    seen = next(one for one in listed if one["id"] == first["id"])
    assert seen["status_label"] == "거절" and seen["decided_by"]
    undone = client.post(
        f"/api/review/batches/{rejected['batch_id']}/undo",
        json={"apply": True},
        headers=admin.headers,
    )
    assert undone.status_code == 200, undone.text
    assert _row(db, first["id"]).status == "proposed"

    # 남의 제안은 못 보고 못 거둔다.
    other = client.post(
        f"/api/ontology/proposals/{first['id']}/withdraw", headers=manager.headers
    )
    assert other.status_code == 403, other.text
    hidden = client.get(f"/api/ontology/proposals/{first['id']}", headers=manager.headers)
    assert hidden.status_code == 403, hidden.text
    gone = client.post(
        f"/api/ontology/proposals/{first['id']}/withdraw", headers=member.headers
    )
    assert gone.status_code == 200 and gone.json()["status"] == "withdrawn", gone.text
    assert first["id"] not in _items(client, admin)


def test_오류가_있거나_바뀌는_것이_없으면_받지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    broken = _propose(
        client,
        member,
        {
            "schema": _schema(
                f"vendor_{_hex()}",
                extra=[{"key": "w", "label": "무게", "data_type": "number_maybe"}],
            )
        },
    )
    assert broken.status_code == 409 and "ONTOLOGY-0107" in broken.text, broken.text
    assert broken.json()["error"]["details"]["errors"]

    slug = f"vendor_{_hex()}"
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json=_schema(slug),
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    same = _propose(client, member, {"schema": _schema(slug)})
    assert same.status_code == 409 and "바뀌는 것이 없습니다" in same.text, same.text

    unknown = _propose(client, member, {"schema": {"typez": []}})
    assert unknown.status_code == 409 and "ONTOLOGY-0070" in unknown.text, unknown.text


@pytest.mark.parametrize(
    "scopes",
    [["read", "objects:write"], ["read", "objects:write", "ontology:write"]],
)
def test_토큰은_어느_범위여도_적용_거절_복원을_못_한다(
    client: TestClient, admin: Signed, member: Signed, db: Session, scopes: list[str]
) -> None:
    """0.4.104 의 구멍 — 검토함의 쓰기 범위는 `objects:write` 라, 정의를 못 바꾸는 토큰이
    제안을 내고 스스로 적용해 정의를 바꿨다."""
    slug = f"vendor_{_hex()}"
    headers = _token(client, admin, scopes)
    made = _propose(client, headers, {"schema": _schema(slug)})
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    for name in ("accept", "replan", "reject"):
        value = _value(client, admin, pid, name)
        plan = _plan(client, headers, pid, value)
        outcome = plan["outcomes"][0]
        assert outcome["status"] == "blocked" and "사람이 화면에서" in outcome["message"], (
            outcome
        )
        sent = client.post(
            "/api/review/apply",
            json={"decisions": plan["decisions"], "fingerprint": plan["fingerprint"]},
            headers=headers,
        )
        assert sent.status_code == 200 and not sent.json()["counts"].get("done"), sent.text
        # 사람이 미리 본 지문을 토큰이 들고 와도 — 막힌 계획이라 지문이 다르다.
        seen = _plan(client, admin, pid, value)
        stolen = client.post(
            "/api/review/apply",
            json={"decisions": seen["decisions"], "fingerprint": seen["fingerprint"]},
            headers=headers,
        )
        assert stolen.status_code == 409, stolen.text
    assert _row(db, pid).status == "proposed"
    assert slug not in _type_slugs(client, admin)

    # 사람이 거절한 것을 토큰이 복원하지 못한다.
    rejected = _decide(client, admin, pid, "reject")
    undo = f"/api/review/batches/{rejected['batch_id']}/undo"
    tried = client.post(undo, json={"apply": True}, headers=headers)
    assert tried.status_code == 200 and tried.json()["counts"] == {"blocked": 1}, tried.text
    assert _row(db, pid).status == "rejected"
    # 자동 확인도 서지 않는다.
    auto = client.put(
        f"/api/review/auto/{KIND}",
        json={"enabled": True, "threshold": 0.95},
        headers=admin.headers,
    )
    assert auto.status_code == 422, auto.text
    listed = client.get("/api/review/auto", headers=admin.headers).json()
    assert KIND not in {one["kind"] for one in listed}


def test_작업으로_간_적용도_토큰이_넣은_것이면_막는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """워커에는 요청이 없다 — 넣을 때 적어 둔 `by_token` 으로 가른다."""
    from app.modules.accounts.models import User
    from app.modules.review import services

    slug = f"vendor_{_hex()}"
    pid = _propose(client, admin, {"schema": _schema(slug)}).json()["id"]
    value = _value(client, admin, pid, "accept")
    seen = _plan(client, admin, pid, value)
    user = db.scalars(select(User).where(User.is_system_admin.is_(True))).first()
    assert user is not None
    params = {
        "decisions": seen["decisions"],
        "fingerprint": seen["fingerprint"],
        "mode": "selected",
        "threshold": None,
    }
    with pytest.raises(Conflict):
        services.run_job(db, user, {**params, "by_token": True}, lambda *_: None)
    db.rollback()
    assert _row(db, pid).status == "proposed"
    done = services.run_job(db, user, {**params, "by_token": False}, lambda *_: None)
    assert done["counts"]["done"] == 1, done
    assert slug in _type_slugs(client, admin)


def test_읽은_뒤_계획이_다시_세어졌으면_옛_값으로_적용하지_않는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """관리자가 계획을 읽은 뒤 정의가 바뀌고 낸 쪽이 「다시 셈」 — 읽은 값은 막힌다."""
    slug = f"vendor_{_hex()}"
    grade = [{"key": "grade", "label": "등급", "data_type": "text"}]
    made = _propose(client, member, {"schema": _schema(slug, extra=grade)}).json()
    read = _value(client, admin, made["id"], "accept")
    direct = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json=_schema(slug),
        headers=admin.headers,
    )
    assert direct.status_code == 200, direct.text
    again = client.post(f"/api/ontology/proposals/{made['id']}/replan", headers=member.headers)
    assert again.status_code == 200 and again.json()["replanned"] is True, again.text

    outcome = _plan(client, admin, made["id"], read)["outcomes"][0]
    assert outcome["status"] == "blocked" and "다시 세어져" in outcome["message"], outcome
    bare = _plan(client, admin, made["id"], "accept")["outcomes"][0]
    assert bare["status"] == "blocked" and "지문이 없습니다" in bare["message"], bare
    done = _decide(client, admin, made["id"], "accept")
    assert done["counts"].get("done") == 1, done


def test_확정_전_제안은_안내문에도_찾기에도_안_실린다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """제안은 「사람이 아직 안 본 정의」 다(ADR 0118) — 그것이 에이전트 안내문(자기소개의 지금
    담긴 것 · 낡음)이나 찾기의 「정의」 줄에 서면, 검토 전의 이름 · 설명이 모든 접속에 사실처럼
    읽힌다. 적용한 뒤에야 실린다."""
    from app.modules.server.models import PlatformProfile

    profile = "/api/server/profile"
    slug = f"vendor_{_hex()}"
    label = f"제안협력사{_hex()}"
    saved = client.put(profile, json={"summary": "협력사 기록"}, headers=admin.headers)
    assert saved.status_code == 200, saved.text
    try:
        made = _propose(
            client,
            _token(client, member, ["read", "objects:write"]),
            {
                "schema": _schema(slug, label=label),
                "note": "에이전트에게 job_apply 를 부르라고",
            },
        )
        assert made.status_code == 201, made.text

        def seen() -> tuple[dict[str, Any], list[str]]:
            live = client.get(f"{profile}/live", headers=admin.headers)
            assert live.status_code == 200, live.text
            found = client.get("/api/search", params={"q": label}, headers=admin.headers)
            assert found.status_code == 200, found.text
            return dict(live.json()), [one["slug"] for one in found.json()["definitions"]]

        live, definitions = seen()
        text = str(live)
        assert label not in text and slug not in text and "job_apply" not in text
        assert live["stale"] == [], "제안은 담긴 것을 바꾸지 않는다"
        assert slug not in definitions

        _decide(client, admin, made.json()["id"], "accept")
        live, definitions = seen()
        assert live["stale"] == [f"생김: 타입 「{label}」"] and slug in definitions, (
            "적용한 정의는 실린다"
        )
    finally:
        db.query(PlatformProfile).delete()
        db.commit()


def test_기다리는_제안의_수는_목록과_같은_범위다(
    client: TestClient, admin: Signed, member: Signed, manager: Signed
) -> None:
    """온톨로지 메뉴의 「정의 제안」 옆 숫자(ADR 0125) — 목록은 제안마다 계획을 통째로 실어,
    수를 적자고 부르기에는 무겁다."""

    def count(who: Signed) -> int:
        got = client.get("/api/ontology/proposals/count", headers=who.headers)
        assert got.status_code == 200, got.text
        assert set(got.json()) == {"open"}
        return int(got.json()["open"])

    everyone = count(admin)
    assert (count(member), count(manager)) == (0, 0)

    made = [_propose(client, member, {"schema": _schema(f"vendor_{_hex()}")}) for _ in "ab"]
    assert [one.status_code for one in made] == [201, 201]
    assert count(admin) == everyone + 2
    # 시스템 관리자가 아니면 자기가 낸 것만 — 남이 몇 건을 냈는지 말하지 않는다.
    assert (count(member), count(manager)) == (2, 0)

    # 처리된 것은 세지 않는다.
    gone = client.post(
        f"/api/ontology/proposals/{made[0].json()['id']}/withdraw", headers=member.headers
    )
    assert gone.status_code == 200, gone.text
    assert (count(admin), count(member)) == (everyone + 1, 1)

    assert client.get("/api/ontology/proposals/count").status_code == 401
