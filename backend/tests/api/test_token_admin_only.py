"""위험한 쓰기는 토큰이면 시스템 관리자만 — **서버가 막는다**(ADR 0030 을 서버로).

MCP 서버가 위험 도구(`DESTRUCTIVE_TOOLS`)를 시스템 관리자만 쓰게 해도, 같은 토큰으로 REST 를
바로 부르면 부서 관리자의 토큰이 자기 부서 객체를 지우고 병합하고 계획을 적용했다(2026-12-05
점검). 막는 자리가 부르는 쪽(MCP)에만 있으면 그 쪽을 안 거치는 길(스크립트 · 다른 AI
클라이언트)이 남는다.

지키는 것: 관리자 아닌 토큰은 등록된 자리마다 403(AUTH-0109) · 같은 사람의 화면(세션)과 시스템
관리자의 토큰은 그대로 · **정제 키트가 사람의 확인 뒤에 넣는 적용**(묶음 가져오기 · 되돌리기 ·
문서 올리기, ADR 0099 · 0100)은 관리자가 아닌 토큰으로도 된다 · 등록한 모양이 진짜 경로이고
MCP 의 위험 도구마다 서버의 자리가 있다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app as fastapi_app
from app.shared import scopes
from tests.api.conftest import Signed, bundle_import, finish_job, import_file, patched_pipeline
from tests.api.test_document_push import BODY, SERVER, _draft, _png, sp_docpush, sp_pipeline
from tests.api.test_document_push import _world as _document_world
from tests.api.test_mcp_tools import server as mcp_server
from tests.api.test_metric_saved_analyses import _path as _saved_path
from tests.api.test_metric_saved_analyses import _save
from tests.api.test_metric_saved_follow import _planted

ALL = ["read", "objects:write", "ontology:write"]
DENIED = "AUTH-0109"


def _uniq(base: str) -> str:
    return f"{base}_{uuid.uuid4().hex[:12]}"


def _token(client: TestClient, who: Signed, scopes_: list[str] = ALL) -> Signed:
    """그 사람의 액세스 토큰을 하나 — 헤더 모양은 사람과 같게(`Signed`)."""
    made = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("tok"), "scopes": scopes_},
        headers=who.headers,
    )
    assert made.status_code == 201, made.text
    return Signed(email=who.email, token=made.json()["token"], workspace=who.workspace)


def _routes() -> list[tuple[str, tuple[str, ...]]]:
    """앱의 (메서드, 경로 마디) 전부 — 모양을 진짜 경로에 맞춰 본다."""
    return [
        (method.upper(), tuple(path.strip("/").split("/")))
        for path, operations in fastapi_app.openapi()["paths"].items()
        for method in operations
    ]


def _route_for(rule: scopes.AdminOnly) -> tuple[str, ...] | None:
    """모양에 맞는 앱의 경로 — `*` 자리가 변수(`{…}`)인 것을 먼저(고정 경로는 뒤)."""
    fits = [
        parts
        for method, parts in _routes()
        if method == rule.method
        and len(parts) == len(rule.pattern)
        and all(want in ("*", got) for want, got in zip(rule.pattern, parts, strict=True))
    ]
    fits.sort(key=lambda parts: -sum(one.startswith("{") for one in parts))
    return fits[0] if fits else None


def _concrete(rule: scopes.AdminOnly) -> str:
    """그 경로의 변수를 있을 리 없는 값으로 — 막히지 않으면 그 경로가 404 · 422 로 답한다.
    라우터가 경로를 찾아야 인증(`current_user`)이 돈다 — 없는 경로는 405 다."""
    route = _route_for(rule)
    assert route is not None, rule

    def fill(part: str) -> str:
        if not part.startswith("{"):
            return part
        if part.endswith("_id}"):
            return str(uuid.uuid4())
        return f"none{uuid.uuid4().hex[:8]}"

    return "/" + "/".join(fill(part) for part in route)


def _code(response: Any) -> str:
    try:
        return str(response.json().get("error", {}).get("code") or "")
    except ValueError:
        return ""


#: 한 건 적용은 종류에 따라 갈린다 — 아래에서 진짜 계획으로 본다.
_APPLY_ONE = ("POST", ("api", "jobs", "*", "apply"))
RULES = [rule for rule in scopes.token_admin_only_rules() if rule.key != _APPLY_ONE]


@pytest.mark.parametrize(
    "rule", RULES, ids=lambda rule: f"{rule.method} /{'/'.join(rule.pattern)}"
)
def test_관리자가_아닌_토큰은_위험한_쓰기를_서버에서_막는다(
    client: TestClient, admin: Signed, manager: Signed, rule: scopes.AdminOnly
) -> None:
    path = _concrete(rule)
    hand = _token(client, manager)
    refused = client.request(rule.method, path, headers=hand.headers, json={})
    assert refused.status_code == 403, refused.text
    assert _code(refused).endswith(DENIED), refused.text
    assert "시스템 관리자" in refused.json()["error"]["message"]

    # 같은 사람이 화면(세션)으로 부르면 이 규칙은 없다 — 권한 · 없는 것은 그 경로가 답한다.
    by_screen = client.request(rule.method, path, headers=manager.headers, json={})
    assert not _code(by_screen).endswith(DENIED), by_screen.text
    if rule.pattern[-1] == "purge":
        return  # 관리자 토큰으로 부르면 시험 DB 의 작업 파일을 정말 지운다
    by_admin = client.request(
        rule.method, path, headers=_token(client, admin).headers, json={}
    )
    assert not _code(by_admin).endswith(DENIED), by_admin.text


def test_관계_제안의_철회는_같은_모양이어도_막지_않는다(
    client: TestClient, manager: Signed
) -> None:
    """`DELETE /api/objects/relation-proposals/{id}` 는 객체 삭제와 마디 수가 같은 고정
    경로다 — 철회는 지우기가 아니다."""
    hand = _token(client, manager)
    got = client.delete(
        f"/api/objects/relation-proposals/{uuid.uuid4()}", headers=hand.headers
    )
    assert not _code(got).endswith(DENIED), got.text


def test_자기_부서_객체도_토큰으로는_못_지우고_화면과_관리자_토큰은_지운다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """모양만이 아니라 진짜 객체로 — 부서 관리자가 화면에서 지우는 자기 부서 객체를 그 사람의
    토큰으로는 못 지운다(전에는 REST 로 바로 지웠다)."""
    slug = _uniq("part")
    bundle_import(
        client,
        admin,
        {"ontology": {"types": [{"slug": slug, "label": "부품"}]}, "apply": True},
    )

    def made() -> str:
        got = client.post(
            f"/api/objects/{slug}",
            json={"label": _uniq("볼트"), "workspace_slug": manager.workspace},
            headers=manager.headers,
        )
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    hand = _token(client, manager)
    mine = made()
    refused = client.delete(f"/api/objects/{slug}/{mine}", headers=hand.headers)
    assert refused.status_code == 403 and _code(refused).endswith(DENIED), refused.text
    many = client.post(
        f"/api/objects/{slug}/bulk-delete",
        json={"ids": [mine], "mode": "block", "apply": True},
        headers=hand.headers,
    )
    assert many.status_code == 403 and _code(many).endswith(DENIED), many.text
    # 고치기는 화면과 같다 — 위험한 쓰기만 막는다.
    edited = client.patch(
        f"/api/objects/{slug}/{mine}", json={"label": "내 볼트"}, headers=hand.headers
    )
    assert edited.status_code == 200, edited.text

    assert (
        client.delete(f"/api/objects/{slug}/{mine}", headers=manager.headers).status_code
        == 204
    )
    other = made()
    by_admin = client.delete(
        f"/api/objects/{slug}/{other}", headers=_token(client, admin).headers
    )
    assert by_admin.status_code == 204, by_admin.text


@pytest.fixture
def kit(client: TestClient) -> Iterator[None]:
    """정제 키트(`pipeline/`)의 HTTP 를 이 앱으로 — 키트가 부르는 그 함수로 본다."""
    with patched_pipeline(sp_pipeline, client):
        yield


def test_계획의_적용은_키트가_넣는_종류만_관리자가_아닌_토큰에_열린다(
    client: TestClient, admin: Signed, manager: Signed, kit: None
) -> None:
    """일괄 입력의 계획은 토큰이면 관리자만 적용한다(사람은 화면 「작업」 에서). 묶음
    가져오기 · 되돌리기는 키트의 `run_apply` · `run_undo_apply` 가 사람의 확인 뒤에 넣는
    길이라 부서 관리자의 토큰으로도 된다(ADR 0100)."""
    slug = _uniq("tool")
    bundle_import(
        client,
        admin,
        {
            "ontology": {"types": [{"slug": slug, "label": "툴", "key_policy": "required"}]},
            "apply": True,
        },
    )
    hand = _token(client, manager, ["read", "objects:write"])

    # 일괄 입력 — 계획은 세우되 토큰으로는 적용하지 않는다. 같은 사람의 화면은 적용한다.
    planned = client.post(
        f"/api/objects/{slug}/import",
        files={"file": ("rows.csv", b"key,label\nI-1,import one\n", "text/csv")},
        data={"workspace_slug": manager.workspace},
        headers=hand.headers,
    )
    assert planned.status_code == 202, planned.text
    plan = finish_job(client, hand, planned.json())
    assert plan["status"] == "done", plan
    refused = client.post(f"/api/jobs/{plan['id']}/apply", headers=hand.headers)
    assert refused.status_code == 403 and _code(refused).endswith(DENIED), refused.text
    many = client.post("/api/jobs/apply", json={"ids": [plan["id"]]}, headers=hand.headers)
    assert many.status_code == 403 and _code(many).endswith(DENIED), many.text
    by_screen = client.post(f"/api/jobs/{plan['id']}/apply", headers=manager.headers)
    assert by_screen.status_code == 202, by_screen.text
    assert finish_job(client, manager, by_screen.json())["status"] == "done"

    # 시스템 관리자의 토큰은 그대로 적용한다.
    boss = _token(client, admin)
    assert import_file(client, boss, slug, "key,label\nI-2,import two\n", apply=True)[
        "applied"
    ]

    # 묶음 가져오기 — 키트가 미리 보기(계획 작업)를 세우고 사람이 「좋다」 한 뒤 적용한다.
    previewed = client.post(
        "/api/bundles/import",
        json={
            "objects": [
                {
                    "type_slug": slug,
                    "workspace_slug": manager.workspace,
                    "rows": [{"key": "K-1", "label": "키트 툴"}],
                }
            ],
            "apply": False,
        },
        headers=hand.headers,
    )
    assert previewed.status_code == 202, previewed.text
    preview = finish_job(client, hand, previewed.json())
    assert preview["status"] == "done", preview
    applied = sp_pipeline.apply_plan(SERVER, hand.token, preview["id"])
    assert applied["state"] == "applied", applied
    keys = {
        one["key"]
        for one in client.get(f"/api/objects/{slug}", headers=admin.headers).json()["items"]
    }
    assert "K-1" in keys
    run_id = applied["result"]["run_id"]

    # 되돌리기 — 계획(`run_undo`)을 보이고 「되돌려」 한 뒤 그 계획을 적용한다
    # (`run_undo_apply`).
    ok, _text, undo_plan = sp_pipeline.undo_job(run_id, server=SERVER, token=hand.token)
    assert ok, _text
    undone = sp_pipeline.apply_plan(SERVER, hand.token, undo_plan)
    assert undone["state"] == "applied", undone
    keys = {
        one["key"]
        for one in client.get(f"/api/objects/{slug}", headers=admin.headers).json()["items"]
    }
    assert "K-1" not in keys


def test_문서_올리기는_관리자가_아닌_토큰으로도_적용한다(
    client: TestClient, admin: Signed, manager: Signed, kit: None, tmp_path: Path
) -> None:
    """키트의 `document_push` → 사람이 「좋다」 → `document_apply`(ADR 0099) — 담당자의
    토큰으로."""
    slug, oid = _document_world(client, admin)
    hand = _token(client, manager, ["read", "objects:write"])
    path = _draft(tmp_path, BODY, image=_png())
    items = [sp_docpush.Item(slug, oid, "paper", path)]

    planned = sp_docpush.push(tmp_path, items, server=SERVER, token=hand.token)
    assert planned["ok"] is True, planned
    applied = sp_docpush.apply(
        tmp_path, sp_docpush.latest(tmp_path), server=SERVER, token=hand.token
    )
    assert applied["all_applied"] is True, applied


def test_등록한_모양은_모두_진짜_경로다() -> None:
    """경로를 바꾸고 여기를 안 고치면 그 자리는 **조용히** 다시 열린다 — 모양마다 같은 메서드의
    경로가 앱에 있어야 한다."""
    for rule in scopes.token_admin_only_rules():
        assert _route_for(rule) is not None, f"{rule.method} /{'/'.join(rule.pattern)}"


#: `config_delete` 가 지우는 종류마다 그 서버의 자리. 종류를 더하면 여기도 — 아래 시험이 MCP 의
#: 종류 목록과 견준다. 종류마다 적지 않던 때는 저장한 분석(ADR 0118)이 목록(ADR 0105)보다 늦게
#: 생기면서 빠진 것을 못 잡았다 — 같은 토큰의 REST 로 부서가 함께 쓰던 분석과 거기 남긴 결과가
#: 204 로 사라졌다(2026-12-19 점검).
CONFIG_DELETE_ROUTES: dict[str, tuple[str, str]] = {
    "metric": ("DELETE", "/api/metrics/*"),
    "metric_alert": ("DELETE", "/api/metrics/*/alerts/*"),
    "metric_saved_analysis": ("DELETE", "/api/metrics/*/saved-analyses/*"),
    "datasource": ("DELETE", "/api/datasources/*"),
    "view": ("DELETE", "/api/objects/*/views/*"),
    "slide": ("DELETE", "/api/slides/*"),
    "slide_template": ("DELETE", "/api/slides/templates/*"),
    "data_rule": ("DELETE", "/api/data-rules/*"),
}

#: MCP 의 위험 도구 → 그 도구가 부르는 서버의 자리(또는 일부러 안 막는 까닭). 위험 도구를
#: 더하면 여기도 — 안 더하면 MCP 는 막는데 같은 토큰의 REST 는 열린 채로 남는다.
MCP_TOOL_ROUTES: dict[str, list[tuple[str, str]] | str] = {
    "objects_delete": [
        ("POST", "/api/objects/*/bulk-delete"),
        ("POST", "/api/objects/*/*/detach/job"),
    ],
    "object_merge": [
        ("POST", "/api/objects/*/*/merge"),
        ("POST", "/api/objects/*/*/merge/job"),
    ],
    "object_restore": [("POST", "/api/objects/*/*/restore")],
    "attachment_remove": [("DELETE", "/api/attachments/*")],
    "relation_remove": [("DELETE", "/api/objects/*/*/relations/*")],
    "ontology_delete": [
        ("DELETE", "/api/ontology/groups/*"),
        ("DELETE", "/api/ontology/types/*"),
        ("DELETE", "/api/ontology/interfaces/*"),
        ("DELETE", "/api/ontology/relation-types/*"),
        ("DELETE", "/api/ontology/types/*/properties/*"),
        ("DELETE", "/api/ontology/interfaces/*/properties/*"),
    ],
    "ontology_restore": [("POST", "/api/ontology/snapshots/*/restore")],
    "ontology_retype": [
        ("POST", "/api/ontology/*/*/properties/*/retype"),
        ("POST", "/api/ontology/*/*/properties/*/retype/job"),
    ],
    "ontology_rename_option": [
        ("POST", "/api/ontology/*/*/properties/*/rename-option"),
        ("POST", "/api/ontology/*/*/properties/*/rename-option/job"),
    ],
    "ontology_rename": [
        ("POST", "/api/ontology/types/*/rename"),
        ("POST", "/api/ontology/types/*/properties/*/rename-key"),
        ("POST", "/api/ontology/types/*/properties/*/rename-key/job"),
    ],
    "ontology_move": [
        ("POST", "/api/ontology/types/*/move"),
        ("POST", "/api/ontology/types/*/move/job"),
    ],
    "bulk_edit": [("POST", "/api/objects/*/bulk-edit")],
    "bulk_edit_undo": [("POST", "/api/objects/*/bulk-edit/*/undo")],
    "bundle_undo": "정제 키트의 run_undo · 명령 창의 undo --apply 가 쓴다(ADR 0100)",
    "job_apply": [("POST", "/api/jobs/apply"), ("POST", "/api/jobs/*/apply")],
    "job_cancel": [("POST", "/api/jobs/cancel"), ("POST", "/api/jobs/*/cancel")],
    "filestore_gc": "작업 종류가 admin_only — 넣는 길이 몇이든 워커가 관리자인지 본다",
    "review_decide": [("POST", "/api/review/apply")],
    "review_undo": [("POST", "/api/review/batches/*/undo")],
    "config_delete": list(CONFIG_DELETE_ROUTES.values()),
    "jobs_purge": [("POST", "/api/jobs/maintenance/purge")],
    "extension_call": "확장은 제 범위로 연다 — MCP 의 extension_call 은 그대로 막는다",
}


def test_MCP_의_위험_도구마다_서버의_자리가_있다() -> None:
    assert set(MCP_TOOL_ROUTES) == set(mcp_server.DESTRUCTIVE_TOOLS)
    registered = {rule.key for rule in scopes.token_admin_only_rules()}
    for tool, routes in MCP_TOOL_ROUTES.items():
        if isinstance(routes, str):
            continue
        for method, pattern in routes:
            assert (method, tuple(pattern.strip("/").split("/"))) in registered, (
                tool,
                pattern,
            )


def test_config_delete_의_종류마다_서버의_자리가_있다() -> None:
    """종류 하나가 빠지면 그 종류만 MCP 를 거칠 때 막히고 REST 로는 열린다."""
    assert set(CONFIG_DELETE_ROUTES) == set(mcp_server._CONFIG_KINDS)


def test_저장한_분석과_남긴_결과는_토큰이면_시스템_관리자만_지운다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """부서 관리자의 정의 쓰기 토큰이 REST 를 바로 부르면 부서가 함께 쓰던 저장한 분석과 거기
    남긴 결과(그때 센 답이라 다시 셀 수 없다)가 204 로 사라졌다 — 막힘은 MCP 의
    `config_delete` 를 거칠 때만 걸렸다(2026-12-19 점검). 남기기는 그대로 정의 쓰기 범위의
    토큰에 열려 있다(ADR 0118)."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    shared = _save(
        client,
        manager,
        slug,
        "control",
        {"window": "6"},
        name="팀 관리도",
        workspace_slug=manager.workspace,
    )
    assert shared.status_code == 201, shared.text
    analysis = f"{_saved_path(slug)}/{shared.json()['id']}"
    hand = _token(client, manager, ["read", "ontology:write"])

    kept = client.post(f"{analysis}/results", json={"note": "남김"}, headers=hand.headers)
    assert kept.status_code == 201, kept.text
    result = f"{analysis}/results/{kept.json()['id']}"

    for path in (result, analysis):
        refused = client.delete(path, headers=hand.headers)
        assert refused.status_code == 403 and _code(refused).endswith(DENIED), refused.text
    # 아무것도 안 사라졌다.
    assert client.get(result, headers=manager.headers).status_code == 200

    # 같은 사람의 화면과 시스템 관리자의 토큰은 그대로 지운다.
    assert client.delete(result, headers=manager.headers).status_code == 204
    by_admin = client.delete(analysis, headers=_token(client, admin).headers)
    assert by_admin.status_code == 204, by_admin.text
    assert client.get(analysis, headers=manager.headers).status_code == 404
