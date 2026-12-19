"""AI 활용 현황(ADR 0115) — 통로마다 만든 수 · 사람이 고친 몫 · 계획의 끝 · 출처마다 추천.

「AI 로 만든다」 의 효과를 이미 남는 기록으로 센다. 시험 DB 는 다른 시험의 자료도 들고 있어
보고서를 앞뒤로 불러 **늘어난 만큼**을 본다. 감사 기록으로 세는 둘은 한 시간 기억하므로
(2026-12-19 점검 L4) 앞뒤로 부를 때마다 기억을 버린다(`aiusage.forget`).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.jobs.models import Job
from app.modules.objects import aiusage
from app.modules.objects.models import ObjectInstance
from app.modules.review.models import ReviewDecision
from app.shared import querycap
from tests.api.conftest import Signed, bundle_import, finish_job
from tests.api.test_datasources import (  # noqa: F401 — plm 은 픽스처
    FakeOData,
    _source,
    _sync,
    _vendor_type,
    plm,
)
from tests.api.test_ontology import _make_object, _make_relation, _make_type


@pytest.fixture(autouse=True)
def _forget_counted() -> Iterator[None]:
    """기억한 수(프로세스에 남는다)를 다음 시험에 넘기지 않는다."""
    yield
    aiusage.forget()


def _token(client: TestClient, admin: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"ai-{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


def _usage(client: TestClient, admin: Signed, *, fresh: bool = True) -> dict[str, Any]:
    """보고서 — `fresh` 면 기억한 수를 버리고 새로 센다."""
    if fresh:
        aiusage.forget()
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


def _channels(
    before: dict[str, Any], after: dict[str, Any], month: str
) -> dict[str, tuple[int, int]]:
    """그 달에 통로마다 늘어난 (객체, 관계) 수 — 늘어난 통로만."""
    old, new = _made(before, month), _made(after, month)
    out = {}
    for name, (objects, relations) in new.items():
        was = old.get(name, (0, 0))
        grew = (objects - was[0], relations - was[1])
        if grew != (0, 0):
            out[name] = grew
    return out


def test_데이터_소스가_만든_객체도_관계처럼_데이터_소스로_센다(
    client: TestClient,
    admin: Signed,
    db: Session,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """동기화가 관계의 기록에만 데이터 소스 표식을 남겨, 같은 동기화의 객체는 「작업(화면에서
    업로드한 파일 · 예약 실행)」 으로 갈렸다(2026-12-19 점검 M4) — 이제 객체 · 관계 모두
    「데이터 소스」 이고, 사람이 수정한 비율에도 데이터 소스 줄이 선다."""
    before = _usage(client, admin)
    month = before["months"][-1]
    vendor = _vendor_type(client, admin)
    objects = _source(client, admin, vendor)
    assert _sync(client, admin, objects["slug"], apply=True).status_code == 200

    kind = f"partner_{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/ontology/import",
        json={
            "relation_types": [
                {
                    "slug": kind,
                    "label": "협력",
                    "src_type_slugs": [vendor],
                    "dst_type_slugs": [vendor],
                }
            ]
        },
        params={"dry_run": "false"},
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    plm.rows = [
        {"VendorNo": "V-001", "Name": "V-002", "Short": "", "CountryCd": "", "Rating": 1}
    ]
    edges = _source(
        client,
        admin,
        vendor,
        mapping={
            "relations": {
                "relation": kind,
                "src": {"column": "VendorNo"},
                "dst": {"column": "Name"},
            }
        },
    )
    done = _sync(client, admin, edges["slug"], apply=True)
    assert done.json()["counts"]["relations_create"] == 1, done.json()

    after = _usage(client, admin)
    # 예전에는 {"job": (3, 0), "datasource": (0, 1)} 이었다.
    assert _channels(before, after, month) == {"datasource": (3, 1)}

    # 만든 뒤 30일이 지난 것으로 — 사람이 수정한 비율에 데이터 소스 줄이 선다.
    listed = client.get(f"/api/objects/{vendor}", headers=admin.headers).json()["items"]
    ids = [uuid.UUID(one["id"]) for one in listed]
    assert len(ids) == 3
    db.execute(
        update(AuditEntry)
        .where(AuditEntry.action == "object.create", AuditEntry.target_id.in_(ids))
        .values(created_at=datetime.now(UTC) - timedelta(days=40))
    )
    db.commit()
    aged = _usage(client, admin)
    assert _grew(after, aged, "datasource", "corrected") == {"datasource": (3, 0)}
    assert _grew(after, aged, "job", "corrected") in ({}, {"job": (0, 0)})


def test_AI_가_실행한_동기화도_데이터_소스로_센다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """만든 것은 바깥 원천이다 — MCP 가 「동기화」 를 실행했다고 AI 가 만든 수로 세면 AI 의
    몫이 부푼다. 데이터 소스 표식이 통로보다 먼저다."""
    before = _usage(client, admin)
    month = before["months"][-1]
    vendor = _vendor_type(client, admin)
    source = _source(client, admin, vendor)
    started = client.post(
        f"/api/datasources/{source['slug']}/sync",
        params={"apply": "true"},
        headers={**_token(client, admin), "X-Client": "sp-mcp"},
    )
    assert started.status_code == 202, started.text
    assert finish_job(client, admin, started.json())["status"] == "done"

    after = _usage(client, admin)
    assert _channels(before, after, month) == {"datasource": (3, 0)}


def test_감사_기록으로_세는_수는_한_시간_동안_다시_세지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """데이터 품질을 열 때마다 감사 기록 반년치를 처음부터 다시 셌다(2026-12-19 점검 L4) —
    한 번 센 수를 한 시간 그대로 쓰고(`counted_at`), 계획 · 검토함은 늘 새로 센다."""
    first = _usage(client, admin)
    month = first["months"][-1]
    part = _make_type(client, admin, label="부품", key_policy="required")
    made = client.post(
        f"/api/objects/{part}",
        json={"workspace_slug": admin.workspace, "key": "L-1", "label": "L-1"},
        headers={**_token(client, admin), "X-Client": "sp-mcp"},
    )
    assert made.status_code == 201, made.text

    assert first["uncounted"] == []
    again = _usage(client, admin, fresh=False)
    assert again["counted_at"] == first["counted_at"]
    assert _made(again, month) == _made(first, month)

    fresh = _usage(client, admin)
    assert fresh["counted_at"] != first["counted_at"]
    assert _channels(first, fresh, month) == {"mcp": (1, 0)}


def test_시간_상한을_넘으면_그_부분만_비우고_까닭을_말한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """상한 없이 몇 분씩 돌며 작업자 하나와 DB 연결 하나를 붙잡았다(L4) — 읽기 상한(`querycap`)
    안에서 세고, 넘으면 그 부분만 비운 채 까닭을 말한다(504 로 구역 전체를 잃지 않게). 비운
    결과도 한 시간 기억해 다시 열 때마다 같은 무거운 질의를 되풀이하지 않는다."""
    calls: list[datetime] = []

    def slow(db: Session, since: datetime) -> list[aiusage.ChannelMonth]:
        calls.append(since)
        db.execute(text("SELECT pg_sleep(5)"))
        return []

    monkeypatch.setattr(aiusage, "_made", slow)
    monkeypatch.setattr(get_settings(), "read_query_seconds", 1.0)
    started = time.monotonic()
    got = _usage(client, admin)
    assert time.monotonic() - started < 4, "상한에서 끊겨야 한다"
    assert got["made"] == [] and got["uncounted"] == ["made"], got
    assert any("세지 못했습니다" in one for one in got["notes"]), got["notes"]
    # 나머지는 그대로 선다.
    assert "plans" in got and "review" in got and got["window"]

    _usage(client, admin, fresh=False)
    assert len(calls) == 1, "비운 결과도 기억한다 — 다시 열어도 다시 세지 않는다"


def test_임시_파일_상한에_걸려도_그_부분만_비우고_까닭을_말한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """감사 기록과 객체를 잇는 셈은 정렬 · 해시가 디스크로 넘칠 수 있다 — 임시 파일 상한
    (`read_temp_limit`)에 걸려도 보고서 전체(507)가 아니라 그 부분만 비운다."""

    class _Full(Exception):
        sqlstate = querycap.TEMP_LIMIT_EXCEEDED

    def full(db: Session, start: datetime, until: datetime) -> Any:
        raise DBAPIError("SELECT …", {}, _Full())

    monkeypatch.setattr(aiusage, "_corrected", full)
    got = _usage(client, admin)
    assert got["corrected"] == [] and got["calibration"] == []
    assert got["uncounted"] == ["corrected"], got
    assert any("임시 파일 상한" in one for one in got["notes"]), got["notes"]
    said = " ".join(got["notes"])
    # 화면은 「읽기 상한」 이라고만 하고 이 줄을 가리킨다 — 무엇을 세지 못했는지 바르게 읽힌다.
    assert "「사람이 수정한 비율」 을 임시 파일 상한" in said, said
    # 세지 못한 것을 「적다 · 없다」 로 말하지 않는다.
    assert "100건이 안 됩니다" not in said, said
    assert "확신도가 있는 객체가 없습니다" not in said, said
    assert isinstance(got["made"], list) and got["window"]
