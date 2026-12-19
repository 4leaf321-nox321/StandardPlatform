"""저장한 분석(ADR 0118) — 진짜 앱으로.

- 분석 탭에서 본 인자를 이름 붙여 저장한다. 인자는 분석 경로가 받는 그대로 검사하고(이름 ·
  종류 · 범위), 기준 이름이 이 지표에 있는지 본다 — 저장은 됐는데 열면 422 인 것을 안 만든다.
- 내 것은 나만, 부서 것은 그 부서 사람이 본다. 부서와 함께 쓰는 것은 부서 관리자가 만들고
  지운다. 토큰(AI)은 정의 쓰기 범위(`ontology:write`)가 있어야 저장한다 — 경보와 같다.
- 지표 정의가 바뀌어 안 맞게 되면 읽을 때마다 「안 맞음」 을 말하고, 주인에게는 한 번 알린다.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user
from tests.api.test_metric_analysis import _monthly
from tests.api.test_metrics import _world


def _path(slug: str) -> str:
    return f"/api/metrics/{slug}/saved-analyses"


def _save(
    client: TestClient,
    who: Signed | dict[str, str],
    slug: str,
    recipe: str,
    params: dict[str, str],
    **extra: Any,
) -> Any:
    headers = who.headers if isinstance(who, Signed) else who
    body = {"name": extra.pop("name", "저장한 분석"), "recipe": recipe, "params": params}
    return client.post(_path(slug), json={**body, **extra}, headers=headers)


def _code(got: Any, status: int = 422) -> str:
    assert got.status_code == status, got.text
    return str(got.json()["error"]["code"])


def _names(client: TestClient, who: Signed, slug: str) -> list[str]:
    got = client.get(_path(slug), headers=who.headers)
    assert got.status_code == 200, got.text
    return [one["name"] for one in got.json()]


def test_본_인자를_이름_붙여_저장하고_틀린_인자는_저장하기_전에_거절한다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    _, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]

    made = _save(
        client,
        admin,
        slug,
        "control",
        {"window": "6", "d.base_model": w["s_base"], "compact": "true", "split": ""},
        name="S 기본 월 인입률 관리도",
        description="대책 회의에서 매달 보는 것",
    )
    assert made.status_code == 201, made.text
    body = made.json()
    # 줄인 답 · 빈 값은 저장하지 않는다 — 거르기는 그대로.
    assert body["params"] == {"window": "6", "d.base_model": w["s_base"]}
    assert body["recipe_label"] and body["mine"] is True and body["can_edit"] is True
    assert body["workspace_slug"] is None and body["problem"] is None
    assert body["link"].startswith(f"/metrics/{slug}?tab=analysis&recipe=control")
    assert "d.base_model=" in body["link"] and "window=6" in body["link"]

    # 지표 상세 · 목록에도 그 사람에게 보이는 것이 실린다(AI 의 metric_list 가 읽는다).
    detail = client.get(f"/api/metrics/{slug}", headers=admin.headers).json()
    assert [one["name"] for one in detail["saved_analyses"]] == ["S 기본 월 인입률 관리도"]
    listed = next(
        one
        for one in client.get("/api/metrics", headers=admin.headers).json()
        if one["slug"] == slug
    )
    assert [one["id"] for one in listed["saved_analyses"]] == [body["id"]]

    # 같은 지표에 같은 이름은 내 것끼리 겹치지 않는다.
    assert _code(
        _save(client, admin, slug, "changes", {}, name="S 기본 월 인입률 관리도"), 409
    ) == code("METRICS", 100)

    assert _code(_save(client, admin, slug, "nothing", {})) == code("METRICS", 95)
    # 코호트가 없는 지표 — 수명은 안 된다(분석 탭이 끄는 이유 그대로).
    refused = _save(client, admin, slug, "life", {})
    assert _code(refused) == code("METRICS", 96) and "수명" in refused.text
    unknown = _save(client, admin, slug, "control", {"windw": "6"})
    assert _code(unknown) == code("METRICS", 97) and "windw" in unknown.text
    wrong = _save(client, admin, slug, "control", {"window": "abc"})
    assert _code(wrong) == code("METRICS", 97) and "window" in wrong.text
    over = _save(client, admin, slug, "control", {"window": "500"})
    assert _code(over) == code("METRICS", 97)
    required = _save(client, admin, slug, "pareto", {})
    assert _code(required) == code("METRICS", 97) and "dim" in required.text
    for params in ({"d.nothing": "x"}, {"split": "nothing"}):
        missing = _save(client, admin, slug, "control", params)
        assert _code(missing) == code("METRICS", 98) and "nothing" in missing.text
    # 값마다 훑기는 훑기 경로가 받는 인자로 검사한다.
    scan = _save(client, admin, slug, "changes", {"by": "base_model", "top": "5"}, name="훑기")
    assert scan.status_code == 201, scan.text
    assert "recipe=changes" in scan.json()["link"] and "by=base_model" in scan.json()["link"]

    renamed = client.patch(
        f"{_path(slug)}/{body['id']}", json={"name": "관리도(S)"}, headers=admin.headers
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "관리도(S)"
    gone = client.delete(f"{_path(slug)}/{body['id']}", headers=admin.headers)
    assert gone.status_code == 204
    assert _names(client, admin, slug) == ["훑기"]


def test_내_것은_나만_부서_것은_그_부서가_보고_부서_관리자가_지운다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    member: Signed,
    db: Session,
) -> None:
    w = _world(client, admin)
    _, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    other_space = Workspace(slug=f"other-{uuid.uuid4().hex[:8]}", name="다른 팀")
    db.add(other_space)
    db.commit()
    outsider_user = _make_user(
        db, other_space, label="outsider", is_system_admin=False, role="member"
    )
    outsider = Signed(
        email=outsider_user.email,
        token=_login(client, outsider_user.email),
        workspace=other_space.slug,
    )

    private = _save(client, member, slug, "changes", {}, name="내 변화점")
    assert private.status_code == 201, private.text
    # 멤버는 부서와 함께 쓰지 못한다 — 부서 목록은 관리자가 고른다(저장된 뷰와 같다).
    refused = _save(
        client, member, slug, "changes", {}, name="팀 변화점", workspace_slug=member.workspace
    )
    assert refused.status_code == 403, refused.text
    shared = _save(
        client,
        manager,
        slug,
        "control",
        {},
        name="팀 관리도",
        workspace_slug=manager.workspace,
    )
    assert shared.status_code == 201, shared.text
    assert shared.json()["workspace_slug"] == manager.workspace
    assert shared.json()["workspace_label"] == "시험팀"

    assert _names(client, member, slug) == ["팀 관리도", "내 변화점"]
    assert _names(client, manager, slug) == ["팀 관리도"], "남의 개인 것은 안 보인다"
    assert _names(client, outsider, slug) == [], "다른 부서는 못 본다"
    assert _names(client, admin, slug) == ["팀 관리도"], "개인 것은 시스템 관리자에게도"
    hidden = client.get(f"{_path(slug)}/{private.json()['id']}", headers=manager.headers)
    assert _code(hidden, 404) == code("METRICS", 99)

    team = shared.json()["id"]
    as_member = client.get(_path(slug), headers=member.headers).json()
    assert next(one for one in as_member if one["id"] == team)["can_edit"] is False
    blocked = client.delete(f"{_path(slug)}/{team}", headers=member.headers)
    assert _code(blocked, 403) == code("METRICS", 101)

    # 토큰(AI) — 읽기 범위로는 읽기만, 정의 쓰기 범위가 있으면 그 사람 것으로 저장한다(경보와
    # 같다). 부서와 함께 쓰는 규칙은 사람과 같다.
    def token_of(*scopes: str) -> dict[str, str]:
        made = client.post(
            "/api/auth/tokens",
            json={"name": f"saved-{uuid.uuid4().hex[:8]}", "scopes": list(scopes)},
            headers=member.headers,
        )
        assert made.status_code == 201, made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    reader = token_of("read")
    read = client.get(f"{_path(slug)}/{team}", headers=reader)
    assert read.status_code == 200 and read.json()["recipe"] == "control"
    by_reader = _save(client, reader, slug, "changes", {}, name="AI 가 저장")
    assert by_reader.status_code == 403 and code("AUTH", 106) in by_reader.text, by_reader.text
    writer = token_of("read", "ontology:write")
    by_writer = _save(client, writer, slug, "changes", {}, name="AI 가 저장")
    assert by_writer.status_code == 201 and by_writer.json()["mine"] is True
    assert "AI 가 저장" in _names(client, member, slug)

    assert client.delete(f"{_path(slug)}/{team}", headers=manager.headers).status_code == 204


def test_관리자가_남의_분석_이름을_만든_사람이_쓰는_이름으로_바꾸면_409(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """부서 관리자 · 시스템 관리자는 남의 부서 공유 분석을 수정한다 — 이름이 겹치는지는 만든
    사람(주인)의 이름 가운데서 본다(유일 제약이 지표 · 주인 · 이름). 수정하는 사람이 주인일
    때만 그 사람의 이름 가운데서 보던 때는, 관리자가 바꾸면 검사 없이 커밋이 유일 제약에 걸려
    409 대신 500 이 났다(2026-12-19 점검) — 주인의 그 분석이 개인 것이라 관리자에게 안 보여도
    같다. 겹친다는 것만 말하고 그 분석이 개인 것인지는 말하지 않는다."""
    w = _world(client, admin)
    _, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    team = db.query(Workspace).filter(Workspace.slug == manager.workspace).one()
    second = _make_user(db, team, label="manager2", is_system_admin=False, role="manager")
    other = Signed(email=second.email, token=_login(client, second.email), workspace=team.slug)

    def save(who: Signed, name: str, **extra: Any) -> str:
        made = _save(client, who, slug, "changes", {}, name=name, **extra)
        assert made.status_code == 201, made.text
        return str(made.json()["id"])

    save(manager, "월간 요약", workspace_slug=manager.workspace)
    weekly = save(manager, "주간 요약", workspace_slug=manager.workspace)
    save(manager, "분기 검토")  # 만든 사람의 개인 것 — 관리자에게 안 보인다
    save(other, "둘째 관리자 것")
    assert "분기 검토" not in _names(client, other, slug)

    target = f"{_path(slug)}/{weekly}"
    for who in (other, admin):
        for taken in ("월간 요약", "분기 검토"):
            got = client.patch(target, json={"name": taken}, headers=who.headers)
            assert _code(got, 409) == code("METRICS", 100), (who.email, taken)
            message = got.json()["error"]["message"]
            assert taken in message and "개인" not in message, message
    # 수정하는 사람 자신의 이름과는 겹쳐도 된다 — 이름은 만든 사람마다 유일하다.
    renamed = client.patch(target, json={"name": "둘째 관리자 것"}, headers=other.headers)
    assert renamed.status_code == 200 and renamed.json()["name"] == "둘째 관리자 것"
    # 이름을 그대로 두는 수정 · 만든 사람 자신의 수정은 전과 같다.
    same = client.patch(target, json={"name": "둘째 관리자 것 "}, headers=admin.headers)
    assert same.status_code == 200, same.text
    own = client.patch(target, json={"name": "월간 요약"}, headers=manager.headers)
    assert _code(own, 409) == code("METRICS", 100) and "내 저장한 분석" in own.text


def test_지표_정의가_바뀌어_안_맞게_되면_말하고_주인에게_한_번_알린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    w = _world(client, admin)
    _, monthly = _monthly(client, admin, w)
    slug = monthly["slug"]
    made = _save(
        client, manager, slug, "control", {"d.base_model": w["s_base"]}, name="S 관리도"
    )
    assert made.status_code == 201, made.text
    spec = client.get(f"/api/metrics/{slug}", headers=admin.headers).json()["spec"]

    def notes() -> list[dict[str, Any]]:
        got = client.get("/api/notifications", headers=manager.headers).json()
        return [one for one in got if one["kind"] == "metric.saved_analysis.broken"]

    # 기준을 뺀 정의 — 분모 짝도 함께 뺀다.
    narrowed = {**spec, "dimensions": [], "denominator": None}
    changed = client.patch(
        f"/api/metrics/{slug}", json={"spec": narrowed}, headers=admin.headers
    )
    assert changed.status_code == 200, changed.text
    (listed,) = client.get(_path(slug), headers=manager.headers).json()
    assert listed["problem"] and "base_model" in listed["problem"]
    (note,) = notes()
    assert "S 관리도" in note["title"] and note["link"].startswith(f"/metrics/{slug}?")

    # 한 번만 — 다시 고쳐도 아직 안 맞으면 또 알리지 않는다.
    again = client.patch(
        f"/api/metrics/{slug}",
        json={"spec": {**narrowed, "settle_days": 10}},
        headers=admin.headers,
    )
    assert again.status_code == 200, again.text
    assert len(notes()) == 1

    # 다시 맞게 되면 조용히 돌아온다.
    back = client.patch(f"/api/metrics/{slug}", json={"spec": spec}, headers=admin.headers)
    assert back.status_code == 200, back.text
    (listed,) = client.get(_path(slug), headers=manager.headers).json()
    assert listed["problem"] is None
    assert len(notes()) == 1
