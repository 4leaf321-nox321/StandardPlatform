"""사람이 고친 정의를 가져오기가 되돌리면 계획이 말한다(ADR 0115).

정의 파일은 받은 그때의 사본이라, 그 뒤 화면에서 고친 이름 · 도움말을 옛 파일이 조용히
되돌렸다.
막지 않는다 — 경고 한 줄로 누가 · 언제 고쳤는지를 보인다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.modules.audit.models import AuditEntry
from tests.api.conftest import Signed


def _tag() -> str:
    return uuid.uuid4().hex[:6]


def _token(client: TestClient, admin: Signed) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"kit-{_tag()}", "scopes": ["read", "ontology:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


def _plan(client: TestClient, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    got = client.post("/api/ontology/import?dry_run=true", json=body, headers=headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _schema(slug: str, *, label: str, help_text: str, description: str) -> dict[str, Any]:
    return {
        "types": [
            {
                "slug": slug,
                "label": "부품",
                "description": description,
                "properties": [
                    {"key": "spec", "label": label, "data_type": "text", "help": help_text}
                ],
            }
        ]
    }


def _patch_property(
    client: TestClient, headers: dict[str, str], slug: str, **changed: Any
) -> None:
    body = {"key": "spec", "label": "규격", "data_type": "text", "help": "", **changed}
    got = client.patch(
        f"/api/ontology/types/{slug}/properties/spec", json=body, headers=headers
    )
    assert got.status_code == 200, got.text


def test_화면에서_고친_칸을_옛_파일이_되돌리면_누가_언제를_경고한다(
    client: TestClient, admin: Signed
) -> None:
    slug = f"he{_tag()}"
    old = _schema(slug, label="규격", help_text="", description="부품 하나")
    made = client.post("/api/ontology/import?dry_run=false", json=old, headers=admin.headers)
    assert made.status_code == 200, made.text

    # 온톨로지 담당이 화면에서 이름 · 도움말 · 타입 설명을 고친다.
    _patch_property(client, admin.headers, slug, label="사양", help="도면의 사양 칸")
    renamed = client.patch(
        f"/api/ontology/types/{slug}",
        json={"description": "다른 이름: 파트\n부품 하나"},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    with SessionLocal() as db:
        logged = db.scalars(
            select(AuditEntry.changes)
            .where(AuditEntry.action == "ontology.property.update")
            .where(AuditEntry.target_label == f"{slug}.spec")
        ).all()
    assert logged == [
        {
            "label": {"before": "규격", "after": "사양"},
            "help": {"before": "", "after": "도면의 사양 칸"},
        }
    ], "사람이 읽는 칸의 전후만 남는다"

    # 키트가 옛 정의 파일로 다시 가져오면 — 막지 않고 말한다.
    machine = _token(client, admin)
    plan = _plan(client, machine, old)
    assert not plan["errors"]
    changed = {(one["slug"], tuple(one["fields"])) for one in plan["changes"]}
    assert (f"{slug}.spec", ("help", "label")) in changed
    (spec,) = [one for one in plan["warnings"] if one.startswith(f"{slug}.spec:")]
    assert "사람이 고친 값을 되돌립니다 — 이름 · 도움말" in spec
    assert "화면에서 고침" in spec
    (described,) = [one for one in plan["warnings"] if one.startswith(f"{slug}:")]
    assert "설명" in described

    # 지금 정의를 받아 고친 파일이면 아무 말도 없다.
    fresh = _schema(
        slug,
        label="사양",
        help_text="도면의 사양 칸",
        description="다른 이름: 파트\n부품 하나",
    )
    assert not [one for one in _plan(client, machine, fresh)["warnings"] if "사람이" in one]


def test_토큰이_나중에_바꾼_값은_사람의_값이_아니라서_말하지_않는다(
    client: TestClient, admin: Signed
) -> None:
    slug = f"he{_tag()}"
    old = _schema(slug, label="규격", help_text="", description="")
    assert (
        client.post(
            "/api/ontology/import?dry_run=false", json=old, headers=admin.headers
        ).status_code
        == 200
    )
    _patch_property(client, admin.headers, slug, label="사양")
    machine = _token(client, admin)
    # 그 뒤 MCP(토큰)가 다시 바꿨다 — 지금 값은 사람이 고친 값이 아니다.
    _patch_property(client, machine, slug, label="규격 사양")
    plan = _plan(client, machine, old)
    assert [one["fields"] for one in plan["changes"] if one["slug"] == f"{slug}.spec"] == [
        ["label"]
    ]
    assert not [one for one in plan["warnings"] if "사람이 고친" in one]
