"""AI 활용 현황(ADR 0115) — 통로마다 만든 수 · 사람이 고친 몫 · 계획의 끝 · 출처마다 추천.

「AI 로 만든다」 의 효과를 이미 남는 기록으로 센다. 시험 DB 는 다른 시험의 자료도 들고 있어
보고서를 앞뒤로 불러 **늘어난 만큼**을 본다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.modules.jobs.models import Job
from app.modules.objects.models import ObjectInstance
from app.modules.review.models import ReviewDecision
from tests.api.conftest import Signed, bundle_import
from tests.api.test_ontology import _make_object, _make_relation, _make_type


def _token(client: TestClient, admin: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"ai-{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


def _usage(client: TestClient, admin: Signed) -> dict[str, Any]:
    got = client.get("/api/objects/quality/ai-usage", headers=admin.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _made(usage: dict[str, Any], month: str) -> dict[str, tuple[int, int]]:
    return {
        one["channel"]: (one["objects"], one["relations"])
        for one in usage["made"]
        if one["month"] == month
    }


def _grew(
    before: dict[str, Any], after: dict[str, Any], key: str, field: str = "made"
) -> dict[str, tuple[int, int]]:
    old = {one["key"]: (one["made"], one["corrected"]) for one in before[field]}
    new = {one["key"]: (one["made"], one["corrected"]) for one in after[field]}
    return {
        name: (made - old.get(name, (0, 0))[0], fixed - old.get(name, (0, 0))[1])
        for name, (made, fixed) in new.items()
        if name == key
    }


def test_통로마다_만든_수를_달마다_센다(client: TestClient, admin: Signed) -> None:
    before = _usage(client, admin)
    month = before["months"][-1]
    part = _make_type(client, admin, label="부품", key_policy="required")
    token = _token(client, admin)
    _make_object(client, admin, part, key="S-1", label="화면에서")
    for client_name, key in (("sp-mcp", "M-1"), ("sp-pipeline", "K-1")):
        made = client.post(
            f"/api/objects/{part}",
            json={"workspace_slug": admin.workspace, "key": key, "label": key},
            headers={**token, "X-Client": client_name},
        )
        assert made.status_code == 201, made.text
    plain = client.post(
        f"/api/objects/{part}",
        json={"workspace_slug": admin.workspace, "key": "T-1", "label": "토큰"},
        headers=token,
    )
    assert plain.status_code == 201, plain.text

    after = _usage(client, admin)
    old, new = _made(before, month), _made(after, month)
    grew = {name: new[name][0] - old.get(name, (0, 0))[0] for name in new}
    assert grew.get("screen") == 1 and grew.get("mcp") == 1
    assert grew.get("kit") == 1 and grew.get("token") == 1
    labels = {one["channel"]: one["label"] for one in after["made"]}
    assert labels["kit"] == "정제 키트" and labels["mcp"] == "MCP(AI)"
    assert len(after["months"]) == 6 and after["months"][-1] == month


def test_키트의_묶음_작업도_넣은_요청의_통로를_잇는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """작업은 워커가 돌려 예전에는 감사 기록에 통로가 없었다 — 키트의 묶음과 화면의 파일이
    갈리지 않았다. 이제 넣은 요청의 통로 · 토큰을 작업이 들고 간다."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    token = {**_token(client, admin), "X-Client": "sp-pipeline"}
    body = {
        "apply": True,
        "objects": [
            {
                "type_slug": part,
                "rows": [{"key": "B-1", "label": "묶음 하나"}],
            }
        ],
    }
    assert bundle_import(client, admin, body, headers=token)["applied"] is True
    job = db.scalars(
        select(Job).where(Job.kind == "bundle_import").order_by(Job.created_at.desc())
    ).first()
    assert job is not None and job.actor_client == "sp-pipeline" and job.actor_token
    listed = client.get(f"/api/objects/{part}", headers=admin.headers).json()["items"]
    made = db.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "object.create",
            AuditEntry.target_id == uuid.UUID(listed[0]["id"]),
        )
    ).first()
    assert made is not None
    assert made.actor_client == "sp-pipeline" and made.actor_token == job.actor_token


def test_기계가_만든_객체를_사람이_고친_몫과_확신도_구간을_센다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    before = _usage(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="required")
    token = {**_token(client, admin), "X-Client": "sp-mcp"}
    ids = []
    for key in ("C-1", "C-2"):
        made = client.post(
            f"/api/objects/{part}",
            json={"workspace_slug": admin.workspace, "key": key, "label": key},
            headers=token,
        )
        assert made.status_code == 201, made.text
        ids.append(uuid.UUID(made.json()["id"]))
    # 40일 전에 만든 것으로 — 하나는 5일 뒤 사람이 고쳤고, 확신도 0.95 · 0.6 이 근거에 있다.
    born = datetime.now(UTC) - timedelta(days=40)
    for object_id, confidence in zip(ids, (0.95, 0.6), strict=True):
        db.execute(
            update(AuditEntry)
            .where(AuditEntry.action == "object.create", AuditEntry.target_id == object_id)
            .values(
                created_at=born,
                changes={"_evidence": {"file": "a.xlsx", "confidence": confidence}},
            )
        )
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == ids[0])
        .values(human_edits={"label": (born + timedelta(days=5)).isoformat()})
    )
    db.commit()

    after = _usage(client, admin)
    assert _grew(before, after, "mcp", "corrected") == {"mcp": (2, 1)}
    assert _grew(before, after, "0.9 이상", "calibration") == {"0.9 이상": (1, 1)}
    assert _grew(before, after, "0.5 ~ 0.7", "calibration") == {"0.5 ~ 0.7": (1, 0)}
    assert any("최솟값" in one for one in after["notes"])


def test_계획의_끝과_검토함_밖의_확정도_센다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    before = _usage(client, admin)
    now = datetime.now(UTC)
    plan = Job(
        kind="objects_import",
        status="done",
        params={},
        result={"ok": True},
        actor_client="sp-pipeline",
        actor_token="kit",
        progress={},
        created_at=now,
        finished_at=now,
    )
    old = Job(
        kind="objects_import",
        status="done",
        params={},
        result={"ok": True},
        actor_client="sp-pipeline",
        actor_token="kit",
        progress={},
        created_at=now - timedelta(days=10),
        finished_at=now - timedelta(days=10),
    )
    cancelled = Job(
        kind="objects_import",
        status="cancelled",
        params={},
        actor_client="sp-pipeline",
        actor_token="kit",
        progress={},
        created_at=now,
    )
    db.add_all([plan, old, cancelled])
    db.flush()
    db.add(
        Job(
            kind="objects_import",
            status="done",
            params={"apply": True},
            result={"applied": True},
            parent_id=plan.id,
            progress={},
            created_at=now,
        )
    )
    db.commit()

    # MCP 가 낸 관계 제안을 사람이 객체 화면에서 확정한다 — 검토함 밖이어도 결정 기록에.
    part = _make_type(client, admin, label="부품", key_policy="required")
    relation = _make_relation(client, admin)
    a = _make_object(client, admin, part, key="A", label="A")
    b = _make_object(client, admin, part, key="B", label="B")
    proposed = client.post(
        f"/api/objects/{part}/{a['id']}/relation-proposals",
        json={
            "relation": relation,
            "dst_object_id": b["id"],
            "confidence": 0.8,
            "origin": "mcp",
        },
        headers=admin.headers,
    )
    assert proposed.status_code == 200, proposed.text
    proposal_id = proposed.json()["proposal"]["id"]
    accepted = client.post(
        f"/api/objects/relation-proposals/{proposal_id}/accept",
        json={},
        headers=admin.headers,
    )
    assert accepted.status_code == 200, accepted.text
    logged = db.scalars(
        select(ReviewDecision).where(ReviewDecision.item_id == proposal_id)
    ).one()
    assert (logged.origin, logged.recommended, logged.followed) == ("mcp", "accept", True)

    after = _usage(client, admin)
    kit_before = next((one for one in before["plans"] if one["channel"] == "kit"), None)
    kit = next(one for one in after["plans"] if one["channel"] == "kit")
    base = kit_before or {name: 0 for name in kit}
    assert kit["planned"] - base["planned"] == 3
    assert kit["applied"] - base["applied"] == 1
    assert kit["cancelled"] - base["cancelled"] == 1
    assert kit["abandoned"] - base["abandoned"] == 1
    origin = next(
        one
        for one in after["review"]
        if one["kind"] == "proposed_relation" and one["origin"] == "mcp"
    )
    assert origin["label"].endswith("AI(MCP)") and origin["followed"] >= 1

    accuracy = client.get("/api/review/decisions/accuracy", headers=admin.headers).json()
    assert any(one["origin"] == "mcp" for one in accuracy["origins"])


def test_설치_전체를_세므로_시스템_관리자만(client: TestClient, member: Signed) -> None:
    got = client.get("/api/objects/quality/ai-usage", headers=member.headers)
    assert got.status_code == 403
