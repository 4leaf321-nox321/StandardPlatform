"""저장한 분석의 다음 걸음(ADR 0119) — 결과 남기기 · 부서 홈 · 경보로 잇기, 진짜 앱으로.

- **결과 남기기** — 서버가 그 인자로 지금 세어 통째로 남긴다(화면이 본 것을 받아 적지 않는다).
  남긴 사람이 보던 부서를 다 보는 사람만 연다 — 못 여는 것은 수만 알린다.
- **부서 홈** — 부서와 함께 쓰는 것만, 그 부서의 관리자가 올린다. 뷰 · 지표와 한 줄에 선다.
  부서를 합치면 함께 쓰는 저장한 분석도(홈 자리째) 옮겨 간다.
- **경보로 잇기** — 순차 검정 · 관리도 · 변화점이면 그 인자 그대로 경보를 만든다. 경보만의
  인자만 더하고, 다른 인자를 바꾸면 거절한다. 저장한 분석을 지워도 경보는 돈다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user
from tests.api.test_metric_analysis import _monthly, _plant_months
from tests.api.test_metric_home import _pin
from tests.api.test_metric_saved_analyses import _code, _path, _save
from tests.api.test_metrics import _world
from tests.api.test_workspace_reassign_job import reassign


def _planted(client: TestClient, admin: Signed) -> tuple[dict[str, Any], dict[str, Any]]:
    w = _world(client, admin)
    sales, monthly = _monthly(client, admin, w)
    counts = [round(200 * (1 + 0.1 * np.sin(i * 1.7))) for i in range(30)]
    counts[20] = 320
    _plant_months(w, sales, monthly, counts, 20000.0, datetime(2028, 8, 15, tzinfo=UTC))
    return w, monthly


def _results(client: TestClient, who: Signed, slug: str, saved_id: str) -> Any:
    got = client.get(f"{_path(slug)}/{saved_id}/results", headers=who.headers)
    assert got.status_code == 200, got.text
    return got.json()


def _home(client: TestClient, who: Signed, workspace: str) -> list[dict[str, Any]]:
    got = client.get(f"/api/objects/home?workspace={workspace}", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def test_결과를_남기면_서버가_세어_그대로_두고_남긴_사람만큼_보는_사람만_연다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    member: Signed,
    department_scope: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    saved_id = shared.json()["id"]
    assert shared.json()["kept"] == 0

    live = client.get(
        f"/api/metrics/{slug}/analysis/control?window=6", headers=member.headers
    ).json()
    kept = client.post(
        f"{_path(slug)}/{saved_id}/results",
        json={"note": "11월 대책 회의"},
        headers=member.headers,
    )
    assert kept.status_code == 201, kept.text
    body = kept.json()
    assert body["note"] == "11월 대책 회의" and body["mine"] is True
    assert body["can_delete"] is True and body["recipe"] == "control"
    assert body["params"] == {"window": "6"}
    # 분석 경로의 응답 그대로 — 화면이 같은 보기로 다시 그린다.
    assert set(body["result"]) == set(live)
    assert body["result"]["link"] == live["link"]
    assert body["result"]["charts"] == live["charts"]

    listed = _results(client, member, slug, saved_id)
    assert listed["hidden"] == 0 and listed["limit"] == 100
    (one,) = listed["items"]
    assert one["result"] is None, "목록은 본문 없이"
    assert one["created_by_label"]
    opened = client.get(
        f"{_path(slug)}/{saved_id}/results/{one['id']}", headers=manager.headers
    )
    assert opened.status_code == 200 and opened.json()["result"] == body["result"]
    saved_now = client.get(f"{_path(slug)}/{saved_id}", headers=member.headers).json()
    assert saved_now["kept"] == 1

    # 시스템 관리자가 남긴 것 — 모든 부서로 센 수라 부서 사람은 못 연다(수만 안다).
    by_admin = client.post(f"{_path(slug)}/{saved_id}/results", json={}, headers=admin.headers)
    assert by_admin.status_code == 201, by_admin.text
    as_member = _results(client, member, slug, saved_id)
    assert as_member["hidden"] == 1 and len(as_member["items"]) == 1
    hidden = client.get(
        f"{_path(slug)}/{saved_id}/results/{by_admin.json()['id']}", headers=member.headers
    )
    assert _code(hidden, 403) == code("METRICS", 107)
    assert len(_results(client, admin, slug, saved_id)["items"]) == 2

    # 지우기 — 남긴 사람, 또는 저장한 분석을 고칠 수 있는 사람(부서 관리자).
    other = client.post(
        f"{_path(slug)}/{saved_id}/results", json={"note": "멤버 둘째"}, headers=member.headers
    ).json()
    by_manager = client.post(
        f"{_path(slug)}/{saved_id}/results", json={"note": "관리자"}, headers=manager.headers
    ).json()
    refused = client.delete(
        f"{_path(slug)}/{saved_id}/results/{by_manager['id']}", headers=member.headers
    )
    assert _code(refused, 403) == code("METRICS", 108)
    gone = client.delete(
        f"{_path(slug)}/{saved_id}/results/{other['id']}", headers=manager.headers
    )
    assert gone.status_code == 204

    # 상한 — 넘으면 지우고 남기라고 말한다.
    from app.modules.metrics import kept as kept_module

    monkeypatch.setattr(kept_module, "KEPT_RESULTS_PER_ANALYSIS", 3)
    full = client.post(f"{_path(slug)}/{saved_id}/results", json={}, headers=member.headers)
    assert _code(full, 409) == code("METRICS", 105)
    monkeypatch.setattr(kept_module, "KEPT_RESULT_MAX_BYTES", 10)
    monkeypatch.setattr(kept_module, "KEPT_RESULTS_PER_ANALYSIS", 100)
    large = client.post(f"{_path(slug)}/{saved_id}/results", json={}, headers=member.headers)
    assert _code(large) == code("METRICS", 106) and "top" in large.text

    # 저장한 분석을 지우면 남긴 결과도 함께.
    assert (
        client.delete(f"{_path(slug)}/{saved_id}", headers=manager.headers).status_code == 204
    )
    from app.database import SessionLocal
    from app.modules.metrics.models import MetricAnalysisResult

    with SessionLocal() as check:
        assert check.get(MetricAnalysisResult, uuid.UUID(body["id"])) is None


def test_남긴_결과_목록은_결과_본문을_읽지_않고_내_부서는_한_번만_읽는다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    member: Signed,
    department_scope: None,
) -> None:
    """「남긴 결과 보기」 · MCP `kept="list"` 는 본문 없이 나간다. 본문(결과 하나 100만 자 ·
    100개 상한)까지 읽어 풀었다 버리던 때는 한 번 열 때마다 최대 1억 자를 읽었고, 부서로 좁힌
    설치는 줄마다 내 부서를 다시 물었다(2026-12-19 점검)."""
    from sqlalchemy import event, select
    from sqlalchemy import inspect as sa_inspect

    from app.database import SessionLocal
    from app.modules.accounts.models import User
    from app.modules.metrics import kept
    from app.modules.metrics.models import MetricSavedAnalysis

    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    shared = _save(
        client,
        manager,
        slug,
        "changes",
        {},
        name="팀 변화점",
        workspace_slug=manager.workspace,
    ).json()
    for note in ("하나", "둘", "셋", "넷"):
        made = client.post(
            f"{_path(slug)}/{shared['id']}/results",
            json={"note": note},
            headers=member.headers,
        )
        assert made.status_code == 201, made.text

    statements: list[str] = []

    def heard(_c: Any, _cur: Any, statement: str, _p: Any, _ctx: Any, _many: bool) -> None:
        statements.append(statement)

    with SessionLocal() as fresh:
        user = fresh.scalars(select(User).where(User.email == member.email)).one()
        row = fresh.get(MetricSavedAnalysis, uuid.UUID(shared["id"]))
        assert row is not None
        engine = fresh.get_bind()
        event.listen(engine, "before_cursor_execute", heard)
        try:
            shown, hidden = kept.listing(fresh, user, row)
        finally:
            event.remove(engine, "before_cursor_execute", heard)
        assert len(shown) == 4 and hidden == 0
        assert all("result" in sa_inspect(one).unloaded for one in shown), "본문은 안 읽는다"
    reads = [one for one in statements if "FROM metric_analysis_results" in one]
    assert reads and not any("metric_analysis_results.result" in one for one in reads)
    # 내 부서 한 번 — 열람 제한 규칙이 있는 DB 면 규칙의 소속 판정이 한 번 더 묻는다.
    asked = [one for one in statements if "FROM workspace_members" in one]
    assert len(asked) <= 2, asked
    listed = _results(client, member, slug, shared["id"])
    assert sorted(one["note"] for one in listed["items"]) == sorted(["하나", "둘", "셋", "넷"])
    assert all(one["result"] is None for one in listed["items"])


def test_부서와_함께_쓰는_분석은_부서_관리자가_홈에_올리고_뷰_지표와_한_줄에_선다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed
) -> None:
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
    ).json()
    mine = _save(client, member, slug, "changes", {}, name="내 변화점").json()
    assert shared["can_pin"] is True and shared["on_home"] is False
    assert mine["can_pin"] is False

    assert _pin(client, manager, slug, workspace_slug=manager.workspace).status_code == 200
    refused = client.put(f"{_path(slug)}/{shared['id']}/home", json={}, headers=member.headers)
    assert refused.status_code == 403, refused.text
    private = client.put(f"{_path(slug)}/{mine['id']}/home", json={}, headers=member.headers)
    assert _code(private, 409) == code("METRICS", 103)

    pinned = client.put(
        f"{_path(slug)}/{shared['id']}/home", json={"position": 0}, headers=manager.headers
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["on_home"] is True
    widgets = _home(client, member, manager.workspace)
    assert [one["kind"] for one in widgets] == ["analysis", "metric"], "자리 0 에 섰다"
    analysis = widgets[0]["analysis"]
    assert analysis["id"] == shared["id"] and analysis["name"] == "팀 관리도"
    assert analysis["params"] == {"window": "6"} and analysis["recipe"] == "control"
    assert analysis["metric_slug"] == slug and analysis["recipe_label"]
    assert analysis["link"].startswith(f"/metrics/{slug}?tab=analysis&recipe=control")
    assert widgets[0]["type_label"] and widgets[0]["workspace_slug"] == manager.workspace

    gone = client.delete(f"{_path(slug)}/{shared['id']}/home", headers=manager.headers)
    assert gone.status_code == 204
    assert [one["kind"] for one in _home(client, member, manager.workspace)] == ["metric"]
    again = client.delete(f"{_path(slug)}/{shared['id']}/home", headers=manager.headers)
    assert _code(again, 404) == code("METRICS", 111)


def test_부서를_합치면_함께_쓰는_저장한_분석도_홈_자리째_옮겨_간다(
    client: TestClient, admin: Signed
) -> None:
    """0118 에서 빠졌던 것 — 통폐합의 「자료 이동」 에 없으면 원본 부서를 지울 때 부서가 함께
    쓰던 저장한 분석이 말없이 사라진다(외래키 CASCADE)."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    tag = uuid.uuid4().hex[:6]
    for name in (f"s{tag}", f"g{tag}"):
        made = client.post(
            "/api/workspaces", json={"slug": name, "name": name}, headers=admin.headers
        )
        assert made.status_code == 201, made.text
    source, target = f"s{tag}", f"g{tag}"
    on_home = _save(
        client, admin, slug, "control", {}, name="홈의 관리도", workspace_slug=source
    ).json()
    plain = _save(client, admin, slug, "changes", {}, name="변화점", workspace_slug=source)
    assert plain.status_code == 201, plain.text
    put = client.put(f"{_path(slug)}/{on_home['id']}/home", json={}, headers=admin.headers)
    assert put.status_code == 200, put.text
    assert _pin(client, admin, slug, workspace_slug=target).status_code == 200

    kinds = {
        one["kind"]: one["count"]
        for one in client.get(
            f"/api/workspaces/{source}/contents", headers=admin.headers
        ).json()
    }
    assert kinds["saved_analyses"] == 2
    done = reassign(client, admin, source, target, ["saved_analyses"])
    assert done["moved"] == {"saved_analyses": 2}
    listed = {
        one["name"]: one for one in client.get(_path(slug), headers=admin.headers).json()
    }
    assert listed["홈의 관리도"]["workspace_slug"] == target
    assert listed["변화점"]["workspace_slug"] == target
    assert [one["kind"] for one in _home(client, admin, target)] == ["metric", "analysis"]


def test_저장한_분석에서_경보를_만들면_인자를_그대로_쓰고_경보만의_것만_더한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    control = _save(client, admin, slug, "control", {"window": "6"}, name="관리도").json()
    pareto = _save(client, admin, slug, "pareto", {"dim": "base_model"}, name="파레토").json()

    def alert(**body: Any) -> Any:
        return client.post(
            f"/api/metrics/{slug}/alerts",
            json={"name": "관리도 경보", **body},
            headers=admin.headers,
        )

    made = alert(recipe="control", params={"recent": "2"}, saved_id=control["id"])
    assert made.status_code == 201, made.text
    assert made.json()["saved_id"] == control["id"]
    assert made.json()["params"] == {"window": "6", "recent": "2"}
    # 화면은 저장한 인자를 그대로 보낸다 — 같으면 받는다.
    same = alert(recipe="control", params={"window": "6"}, saved_id=control["id"])
    assert same.status_code == 201, same.text

    changed = alert(recipe="control", params={"window": "12"}, saved_id=control["id"])
    assert _code(changed) == code("METRICS", 110) and "window" in changed.text
    added = alert(recipe="control", params={"d.base_model": "X"}, saved_id=control["id"])
    assert _code(added) == code("METRICS", 110)
    other = alert(recipe="changes", params={}, saved_id=control["id"])
    assert _code(other) == code("METRICS", 110)
    not_alert = alert(recipe="pareto", params={}, saved_id=pareto["id"])
    assert _code(not_alert) == code("METRICS", 40)

    listed = client.get(f"{_path(slug)}/{control['id']}", headers=admin.headers).json()
    assert listed["alerts"] == 2

    # 저장한 분석을 지워도 경보는 돈다 — 출처만 비워진다.
    assert (
        client.delete(f"{_path(slug)}/{control['id']}", headers=admin.headers).status_code
        == 204
    )
    alerts = {
        one["id"]: one
        for one in client.get(f"/api/metrics/{slug}/alerts", headers=admin.headers).json()
    }
    assert alerts[made.json()["id"]]["saved_id"] is None
    assert alerts[made.json()["id"]]["params"] == {"window": "6", "recent": "2"}


def test_다른_부서_사람이_남긴_결과는_내_부서만_보는_사람이_못_연다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    db: Session,
    department_scope: None,
) -> None:
    """남긴 범위가 다르면 — 두 부서를 보는 사람이 남긴 것은 한 부서만 보는 사람이 못 연다."""
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    shared = _save(
        client,
        manager,
        slug,
        "changes",
        {},
        name="팀 변화점",
        workspace_slug=manager.workspace,
    ).json()
    team = db.query(Workspace).filter(Workspace.slug == manager.workspace).one()
    other_space = Workspace(slug=f"other-{uuid.uuid4().hex[:8]}", name="다른 팀")
    db.add(other_space)
    db.commit()
    both_user = _make_user(db, team, label="both", is_system_admin=False, role="member")
    from app.modules.workspaces.models import WorkspaceMember

    db.add(WorkspaceMember(workspace_id=other_space.id, user_id=both_user.id, role="member"))
    db.commit()
    both = Signed(
        email=both_user.email, token=_login(client, both_user.email), workspace=team.slug
    )

    wide = client.post(f"{_path(slug)}/{shared['id']}/results", json={}, headers=both.headers)
    assert wide.status_code == 201, wide.text
    narrow = client.post(
        f"{_path(slug)}/{shared['id']}/results", json={}, headers=manager.headers
    )
    assert narrow.status_code == 201, narrow.text
    as_manager = _results(client, manager, slug, shared["id"])
    assert [one["id"] for one in as_manager["items"]] == [narrow.json()["id"]]
    assert as_manager["hidden"] == 1
    as_both = _results(client, both, slug, shared["id"])
    assert {one["id"] for one in as_both["items"]} == {wide.json()["id"], narrow.json()["id"]}
