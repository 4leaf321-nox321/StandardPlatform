"""API 문서의 범위(ADR 0116) — 명세가 연산마다 **누가 부를 수 있는지** 싣고, 그것이
판정과 같다.

바깥 개발자는 명세를 믿고 토큰을 만든다. 명세의 범위가 판정과 어긋나면 그 사람은 문서대로 한
요청에 403 을 받고, 어느 쪽이 맞는지 알 길이 없다 — 그래서 모든 연산을 판정에 돌려 본다.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.main import app as fastapi_app
from app.shared import scopes
from app.shared.auth import _enforce_token_scope
from app.shared.errors import Forbidden
from tests.api.conftest import Signed

#: 로그인 없이 부르는 연산 — **새로 늘면 여기서 걸린다.** 로그인 의존성을 빠뜨린 라우트는
#: 명세에 「공개」 로 실리고(그리고 실제로 공개다), 그것을 알아챌 자리가 이 목록이다.
PUBLIC = {
    "GET /api/health",
    "GET /api/health/ready",
    "GET /api/jobs/kinds",
    "GET /api/server/profile",
    "GET /api/workspaces/options",
    "POST /api/accounts/signup",
    "POST /api/auth/login",
    "POST /api/auth/logout",
    "POST /api/auth/portal-callback",
    "POST /api/auth/portal-exchange",
    "POST /api/auth/refresh",
    "POST /api/auth/sso",
    "POST /api/auth/sso/revoke",
    "POST /api/auth/sso/verify",
    "PUT /api/attachments/upload",
}


def _ops() -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, operations in fastapi_app.openapi()["paths"].items():
        for method, operation in operations.items():
            yield path, method, operation


def test_명세가_인증_방식과_연산마다_범위를_싣는다() -> None:
    spec = fastapi_app.openapi()
    assert spec["components"]["securitySchemes"]["bearer"]["scheme"] == "bearer"
    assert "x-sp-scope" in spec["info"]["description"]
    paths = spec["paths"]
    objects = paths["/api/objects/{type_slug}"]
    assert objects["get"]["x-sp-scope"] == ["read"]
    assert objects["get"]["security"] == [{"bearer": []}]
    assert objects["post"]["x-sp-scope"] == ["objects:write"]
    # 바깥 시스템에 주는 좁은 읽기 범위로도 읽히는 자리.
    assert paths["/api/core/{type_slug}"]["get"]["x-sp-scope"] == ["read", "core:read"]
    # POST 지만 읽기(검색 · 미리 보기)는 읽기 범위다.
    assert paths["/api/rdf/query"]["post"]["x-sp-scope"] == ["read"]
    # 토큰으로는 못 하는 쓰기(토큰 발급) — 빈 목록.
    assert paths["/api/auth/tokens"]["post"]["x-sp-scope"] == []
    assert paths["/api/ontology/core-kit"]["get"]["x-sp-admin"] == "system"
    assert paths["/api/objects/{type_slug}/bulk-delete"]["post"]["x-sp-admin"] == "token"
    assert paths["/api/jobs/{job_id}/apply"]["post"]["x-sp-admin"] == "token-unless"
    # 같은 모양의 고정 경로(관계 제안 철회)는 지우기가 아니다 — 관리자 표시가 없다.
    assert "x-sp-admin" not in paths["/api/objects/relation-proposals/{proposal_id}"]["delete"]
    health = paths["/api/health"]["get"]
    assert health["security"] == [] and "x-sp-scope" not in health
    upload = paths["/api/attachments/upload"]["put"]
    assert upload["security"] == [] and "X-Upload-Ticket" in upload["x-sp-auth"]
    download = paths["/api/jobs/{job_id}/download"]["get"]
    assert download["security"] == [{}, {"bearer": []}] and download["x-sp-scope"] == ["read"]
    assert "ontology:write" in paths["/api/bundles/import"]["post"]["x-sp-scope-note"]


def test_로그인_없이_부르는_연산은_이_목록뿐이다() -> None:
    got = {f"{method.upper()} {path}" for path, method, op in _ops() if op["security"] == []}
    assert got == PUBLIC


def test_모든_연산이_공개거나_범위가_있다() -> None:
    undecided = [
        f"{method.upper()} {path}"
        for path, method, op in _ops()
        if op.get("security") != [] and "x-sp-scope" not in op
    ]
    assert not undecided


def test_문서의_범위가_토큰_판정과_같다() -> None:
    """**모든 연산** — 문서가 말한 범위 하나만 든 토큰은 범위 검사를 지나고, 그 밖의 범위를
    전부 든 토큰은 막힌다. 경로의 변수 자리에는 아무 값을 넣는다(판정은 진짜 경로로 한다)."""
    everything = {scopes.READ} | {
        one for _p, _m, op in _ops() for one in op.get("x-sp-scope", [])
    }
    checked = 0
    for path, method, op in _ops():
        if "x-sp-scope" not in op:
            continue
        concrete = re.sub(r"\{[^}]+\}", "x0", path)
        request = cast(Request, SimpleNamespace(method=method.upper()))
        for one in op["x-sp-scope"]:
            _enforce_token_scope(request, [one], concrete)
        with pytest.raises(Forbidden):
            _enforce_token_scope(request, sorted(everything - set(op["x-sp-scope"])), concrete)
        checked += 1
    assert checked > 400


def test_문서_화면이_확장_칸을_보인다(client: TestClient) -> None:
    assert '"showExtensions": true' in client.get("/api/docs").text


def test_코어_키트에_코어_창구만_추린_API_문서가_든다(
    client: TestClient, admin: Signed
) -> None:
    got = client.get("/api/ontology/core-kit", headers=admin.headers)
    assert got.status_code == 200, got.text
    bundle = zipfile.ZipFile(io.BytesIO(got.content))
    page = bundle.read("sp-core-client/API-문서.html").decode()
    assert "/api/core/{type_slug}/relations" in page and "core:read" in page
    # 코어 창구 밖의 연산은 싣지 않는다 — 받는 쪽에게는 소음이다.
    assert "/api/objects/{type_slug}" not in page and "/api/ontology/core-kit" not in page
    # 이 설치의 주소를 첫머리에 — 받는 쪽이 주소를 메일에서 찾아 옮겨 적지 않게.
    assert "http://testserver/api" in page
    assert not re.findall(r'(?:src|href)="https?:', page)
