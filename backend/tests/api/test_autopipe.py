"""자동 파이프라인(ADR 0124) — 과제가 바뀐 것을 알리고, 해석 결과를 허브에 적는다.

- 설정 전에는 `infra` 로 답한다. 서비스 계정을 정하지 않으면 `service_identity: false`.
- `auto_changes` 는 과제를 쪽마다 빠짐 · 겹침 없이 준다. 지운 과제는 싣지 않고, 합쳐진 과제는
  이긴 쪽을 싣는다. 해시는 key · 단계 코드 · 입력 칸만으로 센다 — 결과를 적어도 같다.
- 단계는 대응표 · 계약 코드 그대로 · 그 밖은 null. 모르면 `ready.current` 가 거짓이다.
- `auto_submit` 은 서비스 계정만 — 같은 `idem_key` 면 객체 하나(동시에도). 관계가 실패하면
  객체도 없다. 확정한 결과 · 지운 결과는 다시 불러도 그대로다.
- `auto_check` 는 아무것도 쓰지 않는다. 성공한 답에 `error` 칸이 없다.
- 결과 봉투는 받은 과제 · 단계를 그대로 돌려주고, 판 · 단위가 비지 않는다.
- 서비스 계정의 토큰은 자동 도구만 — 과제를 고치거나 다른 것을 읽으면 403, 화면 로그인은
  AUTH-0111. 사람의 위임 토큰에는 결과 기록 범위가 없다.
- 「표준 모양으로 만들기」 는 타입 · 관계 · 상태 흐름을 한 번에, 같은 slug 면 409.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.main import app as fastapi_app
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.auth.models import PersonalAccessToken
from app.modules.autopipe import policy, services
from app.modules.autopipe.models import AutopipeSetting
from app.modules.objects import relations
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.ontology.models import ObjectType
from app.modules.workspaces.models import Workspace
from app.shared.errors import AppError, code
from tests.api.conftest import PASSWORD, Signed, _make_user, clock_settled
from tests.api.test_ontology import _make_object, _make_property, _make_type

SECRET = "7a" * 32
RUNS = "/api/autopipe/runs"


@pytest.fixture(autouse=True)
def _fresh_setting(db: Session) -> Iterator[None]:
    """설정은 설치에 한 행이다 — 시험마다 비우고 시작해 비우고 끝낸다."""
    db.execute(delete(AutopipeSetting))
    db.commit()
    yield
    db.rollback()
    db.execute(delete(AutopipeSetting))
    db.commit()


@dataclass
class Pipe:
    task: str
    """과제 타입 slug."""
    result: str
    relation: str
    service: Signed
    """서비스 계정 — 게이트웨이 위임으로 받은 토큰."""
    service_email: str


def _service_env(monkeypatch: pytest.MonkeyPatch, email: str) -> None:
    monkeypatch.setenv("AUTOPIPE_SERVICE_EMAIL", email)
    monkeypatch.setenv("HEAX_SSO_SECRET", SECRET)
    monkeypatch.setenv("HEAX_SSO_ALLOWED_IPS", "")
    get_settings.cache_clear()


@pytest.fixture
def service_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    yield monkeypatch
    monkeypatch.undo()
    get_settings.cache_clear()


def _delegated(client: TestClient, email: str) -> str:
    got = client.post(
        "/api/auth/sso",
        headers={
            "X-Heax-Gateway-Secret": SECRET,
            "X-Heax-User-Email": email,
            "X-Hwax-Delegate-Email": email,
            "X-Heax-Client": "gateway",
        },
    )
    assert got.status_code == 200, got.text
    return str(got.json()["access_token"])


def _setup(
    client: TestClient,
    admin: Signed,
    db: Session,
    service_env: pytest.MonkeyPatch,
    *,
    revision_map: dict[str, str] | None = None,
) -> Pipe:
    """과제 타입(식별자 · 단계 칸 · 입력 칸) · 서비스 계정 · 설정 · 표준 결과 타입."""
    task = _make_type(client, admin, "ap_task", label="과제", key_policy="required")
    _make_property(client, admin, task, key="stage", label="단계", data_type="text")
    _make_property(client, admin, task, key="spec", label="사양", data_type="text")
    _make_property(client, admin, task, key="memo", label="메모", data_type="text")
    home = Workspace(slug=f"auto-{uuid.uuid4().hex[:8]}", name="자동 파이프라인")
    db.add(home)
    db.commit()
    user = _make_user(db, home, label="autopipe", is_system_admin=False, role="member")
    _service_env(service_env, user.email)
    token = _delegated(client, user.email)
    saved = client.put(
        "/api/autopipe/settings",
        json={
            "project_type_slug": task,
            "revision_key": "stage",
            "revision_map": revision_map if revision_map is not None else {"DV1": "dv1"},
            "input_keys": ["spec"],
        },
        headers=admin.headers,
    )
    assert saved.status_code == 200, saved.text
    tag = uuid.uuid4().hex[:6]
    made = client.post(
        "/api/autopipe/result-type",
        json={"slug": f"ap_res_{tag}", "label": "해석 결과", "relation_slug": f"ap_of_{tag}"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    assert made.json()["problems"] == [], made.json()["problems"]
    return Pipe(
        task=task,
        result=f"ap_res_{tag}",
        relation=f"ap_of_{tag}",
        service=Signed(email=user.email, token=token, workspace=home.slug),
        service_email=user.email,
    )


def _idem() -> str:
    return uuid.uuid4().hex + uuid.uuid4().hex


def _envelope(
    project: str,
    revision: str | None,
    *,
    app: str = "simengbay",
    verdict: str = "pass",
    run_ref: str = "sb-run-1",
) -> dict[str, Any]:
    return {
        "run_ref": run_ref,
        "subject": {"project": project, "revision": revision, "refs": {}},
        "profile": "modal-check",
        "app_version": "v0.44.0",
        "verdict": verdict,
        "metrics": [
            {
                "name": "mode_1",
                "label": "1차 공진",
                "unit": "Hz",
                "value": 324.5,
                "limit": 300,
                "limit_source": "제품 규격서 3.2",
                "verdict": "pass",
            }
        ],
        "artifacts": [{"kind": f"{app}_study", "location": f"{app}-study-7"}],
        "inputs": [],
        "notes": ["1차 공진이 기준을 넘는다"],
        "finished_at": "2026-12-20T01:02:03Z",
    }


def _body(
    project: str, revision: str | None, idem: str | None = None, **upstream: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "subject": {"project": project, "revision": revision, "refs": {}},
        "profile": policy.PROFILE_ID,
        "upstream": upstream or {"solve": _envelope(project, revision)},
    }
    if idem is not None:
        body["idem_key"] = idem
    return body


def _no_error_key(body: Any) -> None:
    """성공한 답에는 `error` 칸이 없다(계약 3.4)."""
    assert isinstance(body, dict) and "error" not in body


def _changes(client: TestClient, who: Signed, since: str | None = None, **kw: Any) -> Any:
    params: dict[str, Any] = dict(kw)
    if since is not None:
        params["since"] = since
    got = client.get("/api/autopipe/changes", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    _no_error_key(got.json())
    return got.json()


def _all_changes(client: TestClient, who: Signed) -> dict[str, dict[str, Any]]:
    """처음부터 끝까지 — key → 항목."""
    out: dict[str, dict[str, Any]] = {}
    since: str | None = None
    while True:
        page = _changes(client, who, since)
        for one in page["items"]:
            out[one["subject"]["project"]] = one
        since = page["next_since"]
        if page["complete"]:
            return out


def _results(db: Session, slug: str) -> list[ObjectInstance]:
    db.expire_all()
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    assert found is not None
    return list(
        db.scalars(
            select(ObjectInstance)
            .where(ObjectInstance.type_id == found.id)
            .order_by(ObjectInstance.key)
        )
    )


# --- 설정 전 · 준비 상태 -------------------------------------------------------------


def test_설정_전에는_infra_서비스_계정이_없으면_service_identity_거짓(
    client: TestClient, admin: Signed
) -> None:
    got = client.get("/api/autopipe/changes", headers=admin.headers)
    assert got.status_code == 409, got.text
    error = got.json()["error"]
    assert error["code"] == code("AUTOPIPE", 7) and error["details"]["reason"] == "infra"

    catalog = client.get("/api/autopipe/catalog", headers=admin.headers).json()
    assert catalog["service_identity"] is False
    assert catalog["app_version"]
    assert [one["id"] for one in catalog["profiles"]] == [policy.PROFILE_ID]
    assert catalog["profiles"][0]["sync"] is True

    checked = client.post(
        "/api/autopipe/check", json=_body("NONE-1", None), headers=admin.headers
    )
    assert checked.status_code == 200, checked.text
    kinds = {one["kind"] for one in checked.json()["missing"]}
    assert checked.json()["ready"] is False
    assert {"infra", "permission"} <= kinds

    setup = client.get("/api/autopipe/setup", headers=admin.headers).json()
    assert setup["service_identity"] is False and setup["problems"]


def test_서버_화면은_시스템_관리자만(client: TestClient, member: Signed) -> None:
    assert client.get("/api/autopipe/setup", headers=member.headers).status_code == 403
    assert (
        client.put("/api/autopipe/settings", json={}, headers=member.headers).status_code
        == 403
    )


def test_설정은_있는_타입_칸과_계약_코드만_받는다(client: TestClient, admin: Signed) -> None:
    task = _make_type(client, admin, "ap_task", label="과제", key_policy="required")

    def save(**body: Any) -> Any:
        return client.put(
            "/api/autopipe/settings",
            json={"project_type_slug": task, **body},
            headers=admin.headers,
        )

    assert save(revision_map={"양산": "MP"}).status_code == 422
    assert save(revision_map={"양산": "dv"}).status_code == 422
    assert save(revision_key="nothing").status_code == 422
    assert save(input_keys=["nothing"]).status_code == 422
    assert save(result_type_slug="no_such_type").status_code == 422
    ok = save(revision_map={" 양산 ": "mp", "DV 2차": "dv2"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["setting"]["revision_map"] == {"양산": "mp", "DV 2차": "dv2"}


def test_표준_모양은_타입_관계_상태_흐름을_한_번에_같은_slug_면_409(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    setup = client.get("/api/autopipe/setup", headers=admin.headers).json()
    result = setup["setting"]["result_type"]
    assert result["slug"] == pipe.result and result["key_policy"] == "required"
    fields = {one["key"]: one for one in result["fields"]}
    assert set(fields) >= {one[0] for one in policy.RESULT_FIELDS}
    assert fields["review"]["enum_options"] == list(policy.REVIEW_VALUES)
    assert setup["setting"]["relation_slug"] == pipe.relation
    assert setup["service"]["ready"] is True and setup["service_identity"] is True

    flows = client.get(
        "/api/state-flows", params={"type_slug": pipe.result}, headers=admin.headers
    )
    assert flows.status_code == 200, flows.text
    found = [one for one in flows.json() if one["property_key"] == "review"]
    assert found and found[0]["mode"] == "block"

    again = client.post(
        "/api/autopipe/result-type",
        json={"slug": pipe.result, "relation_slug": "ap_other_rel"},
        headers=admin.headers,
    )
    assert again.status_code == 409


# --- auto_changes ---------------------------------------------------------------------


def test_변경_목록은_450건을_200건씩_빠짐_겹침_없이_준다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    task = db.scalar(select(ObjectType).where(ObjectType.slug == pipe.task))
    assert task is not None
    tag = uuid.uuid4().hex[:6].upper()
    db.add_all(
        ObjectInstance(
            type_id=task.id,
            key=f"P{tag}-{n:04d}",
            label=f"과제 {n}",
            properties={"stage": "DV1", "spec": f"s{n}"},
        )
        for n in range(450)
    )
    db.commit()

    seen: list[str] = []
    pages: list[bool] = []
    since: str | None = None
    while True:
        page = _changes(client, pipe.service, since, limit=200)
        seen.extend(one["subject"]["project"] for one in page["items"])
        pages.append(page["complete"])
        since = page["next_since"]
        if page["complete"]:
            break
    mine = [one for one in seen if one.startswith(f"P{tag}-")]
    assert len(mine) == len(set(mine)) == 450
    assert pages == [False, False, True]


def test_해시는_key_단계_입력_칸만_결과를_적어도_같다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    made = _make_object(
        client,
        admin,
        pipe.task,
        key=key,
        label="과제",
        properties={"stage": "DV1", "spec": "A"},
    )
    before = _all_changes(client, pipe.service)[key]
    assert before["subject"] == {
        "project": key,
        "revision": "dv1",
        "refs": {get_settings().app_slug: made["id"]},
    }
    assert before["ready"] == {"current": True}
    assert before["inputs"][0]["kind"] == "hub_task"
    assert before["inputs"][0]["ref"] == f"{pipe.task}:{key}"
    assert before["updated_at"].endswith("Z")

    got = client.post(RUNS, json=_body(key, "dv1", _idem()), headers=pipe.service.headers)
    assert got.status_code == 200, got.text
    # 이름 · 입력 칸이 아닌 칸을 고쳐도 해시는 그대로다.
    patched = client.patch(
        f"/api/objects/{pipe.task}/{made['id']}",
        json={"label": "과제(이름 바꿈)", "properties": {"memo": "회의에서 바뀜"}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    after = _all_changes(client, pipe.service)[key]
    assert after["inputs"][0]["sha256"] == before["inputs"][0]["sha256"]

    # 입력 칸이 바뀌면 해시가 바뀐다.
    client.patch(
        f"/api/objects/{pipe.task}/{made['id']}",
        json={"properties": {"spec": "B"}},
        headers=admin.headers,
    )
    changed = _all_changes(client, pipe.service)[key]
    assert changed["inputs"][0]["sha256"] != before["inputs"][0]["sha256"]


def test_단계는_대응표_계약_코드_그대로_그_밖은_null(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env, revision_map={"DV1": "dv1", "양산": "mp"})
    tag = uuid.uuid4().hex[:6]
    stages = {"a": "dv1", "b": "dv2", "c": "양산", "d": "시험 중", "e": "DV2", "f": " pv3 "}
    for name, stage in stages.items():
        _make_object(
            client,
            admin,
            pipe.task,
            key=f"{tag}-{name}",
            label=name,
            properties={"stage": stage},
        )
    _make_object(client, admin, pipe.task, key=f"{tag}-g", label="g")
    got = _all_changes(client, pipe.service)
    revision = {name: got[f"{tag}-{name}"]["subject"]["revision"] for name in "abcdefg"}
    assert revision == {
        "a": "dv1",  # 대응표(대소문자 무시)
        "b": "dv2",  # 이미 계약 코드
        "c": "mp",
        "d": None,  # 모르는 낱말 — 짐작하지 않는다
        "e": None,  # 대응표에 없는 대문자 코드
        "f": "pv3",  # 앞뒤 공백만 뗀다
        "g": None,  # 값 없음
    }
    current = {name: got[f"{tag}-{name}"]["ready"]["current"] for name in "abcdefg"}
    assert current == {
        "a": True,
        "b": True,
        "c": True,
        "d": False,
        "e": False,
        "f": True,
        "g": False,
    }


def test_지운_과제는_싣지_않고_합쳐진_과제는_이긴_쪽을_한_번(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    tag = uuid.uuid4().hex[:6]
    loser = _make_object(client, admin, pipe.task, key=f"{tag}-lose", label="진 쪽")
    winner = _make_object(client, admin, pipe.task, key=f"{tag}-win", label="이긴 쪽")
    gone = _make_object(client, admin, pipe.task, key=f"{tag}-gone", label="지운 것")
    first = _changes(client, pipe.service, None, limit=500)
    since = first["next_since"]
    while not first["complete"]:
        first = _changes(client, pipe.service, since, limit=500)
        since = first["next_since"]

    clock_settled()
    with SessionLocal() as other:
        now = datetime.now(UTC)
        other.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == uuid.UUID(loser["id"]))
            .values(deleted_at=now, merged_into_id=uuid.UUID(winner["id"]), updated_at=now)
        )
        other.commit()
    deleted = client.delete(f"/api/objects/{pipe.task}/{gone['id']}", headers=admin.headers)
    assert deleted.status_code in (200, 204), deleted.text

    page = _changes(client, pipe.service, since)
    keys = [one["subject"]["project"] for one in page["items"]]
    assert keys.count(f"{tag}-win") == 1
    assert f"{tag}-lose" not in keys and f"{tag}-gone" not in keys


def test_since_를_읽을_수_없으면_400(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    got = client.get(
        "/api/autopipe/changes", params={"since": "%%%"}, headers=pipe.service.headers
    )
    assert got.status_code == 400
    assert got.json()["error"]["details"]["reason"] == "bad_request"


# --- auto_check · auto_submit ---------------------------------------------------------


def test_확인은_아무것도_쓰지_않고_빠진_것을_말한다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제", properties={"stage": "DV1"})

    def counts() -> tuple[int, int, int]:
        with SessionLocal() as fresh:
            return (
                int(fresh.scalar(select(func.count()).select_from(ObjectInstance)) or 0),
                int(fresh.scalar(select(func.count()).select_from(ObjectRelation)) or 0),
                int(fresh.scalar(select(func.count()).select_from(AuditEntry)) or 0),
            )

    before = counts()
    good = client.post(
        "/api/autopipe/check", json=_body(key, "dv1"), headers=pipe.service.headers
    )
    assert good.status_code == 200, good.text
    _no_error_key(good.json())
    assert good.json()["ready"] is True and good.json()["missing"] == []
    kinds = [one["kind"] for one in good.json()["inputs"]]
    assert kinds == ["hub_task", "upstream"]

    unknown = client.post(
        "/api/autopipe/check",
        json=_body("NO-SUCH-TASK", "dv9x"),
        headers=pipe.service.headers,
    ).json()
    assert unknown["ready"] is False
    assert {one["kind"] for one in unknown["missing"]} == {"project_key", "revision"}

    compcore_only = client.post(
        "/api/autopipe/check",
        json=_body(key, "dv1", cad=_envelope(key, "dv1", app="compcore", verdict="unknown")),
        headers=pipe.service.headers,
    ).json()
    assert [one["kind"] for one in compcore_only["missing"]] == ["input"]

    broken = _envelope(key, "dv1")
    broken["app_version"] = ""
    wrong = client.post(
        "/api/autopipe/check",
        json=_body(key, "dv1", solve=broken),
        headers=pipe.service.headers,
    ).json()
    assert [one["name"] for one in wrong["missing"]] == ["upstream.solve"]

    human = client.post("/api/autopipe/check", json=_body(key, "dv1"), headers=admin.headers)
    assert [one["kind"] for one in human.json()["missing"]] == ["permission"]
    assert counts() == before


def test_결과_객체와_관계를_적고_봉투는_받은_값을_그대로(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    project = _make_object(client, admin, pipe.task, key=key, label="과제")
    idem = _idem()
    body = _body(
        key,
        "dv2",
        idem,
        cad=_envelope(key, "dv2", app="compcore", verdict="unknown", run_ref="cc-1"),
        solve=_envelope(key, "dv2"),
    )
    got = client.post(RUNS, json=body, headers=pipe.service.headers)
    assert got.status_code == 200, got.text
    _no_error_key(got.json())
    assert got.json()["state"] == "done" and got.json()["created"] is True
    run_ref = got.json()["run_ref"]

    rows = _results(db, pipe.result)
    mine = [one for one in rows if one.key == f"auto-{idem[:24]}"]
    assert len(mine) == 1 and str(mine[0].id) == run_ref
    row = mine[0]
    values = row.properties or {}
    assert values["verdict"] == "pass" and values["review"] == policy.REVIEW_OPEN
    assert (values["project_key"], values["revision"]) == (key, "dv2")
    assert (values["app"], values["profile"], values["run_ref"]) == (
        "simengbay",
        "modal-check",
        "sb-run-1",
    )
    assert "324.5 Hz" in values["metrics"] and "제품 규격서 3.2" in values["metrics"]
    assert "compcore_study: compcore-study-7" in values["sources"]
    assert row.owner_workspace_id is not None  # 과제의 소유 부서
    with SessionLocal() as fresh:
        edge = fresh.scalar(
            select(ObjectRelation).where(ObjectRelation.src_object_id == row.id)
        )
        assert edge is not None
        assert str(edge.dst_object_id) == project["id"] and edge.relation == pipe.relation
        assert "simengbay" in edge.evidence_note and "sb-run-1" in edge.evidence_note

    status = client.get(f"{RUNS}/{run_ref}/status", headers=pipe.service.headers)
    assert status.status_code == 200 and status.json()["state"] == "done"
    result = client.get(f"{RUNS}/{run_ref}/result", headers=pipe.service.headers)
    assert result.status_code == 200, result.text
    envelope = result.json()
    _no_error_key(envelope)
    assert envelope["run_ref"] == run_ref and envelope["profile"] == policy.PROFILE_ID
    assert envelope["subject"]["project"] == key and envelope["subject"]["revision"] == "dv2"
    assert envelope["subject"]["refs"] == {get_settings().app_slug: project["id"]}
    assert envelope["verdict"] == "unknown" and envelope["app_version"]
    assert all(one["unit"] for one in envelope["metrics"])
    assert envelope["metrics"][0] == {
        "name": "objects_written",
        "label": "기록한 결과",
        "unit": "개",
        "value": 1,
    }
    assert envelope["artifacts"][0]["kind"] == "hub_object"
    assert envelope["artifacts"][0]["location"].endswith(f"/o/{pipe.result}/{run_ref}")
    assert envelope["notes"] == ["기록 단계라 판정하지 않는다. 상태는 확인 전이다"]

    null_revision = client.post(
        RUNS, json=_body(key, None, _idem()), headers=pipe.service.headers
    ).json()
    again = client.get(
        f"{RUNS}/{null_revision['run_ref']}/result", headers=pipe.service.headers
    )
    assert again.json()["subject"]["revision"] is None


def test_판정한_봉투가_둘이면_결과도_둘(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")
    idem = _idem()
    body = _body(
        key,
        "dv1",
        idem,
        b_static=_envelope(key, "dv1", verdict="fail", run_ref="sb-2"),
        a_modal=_envelope(key, "dv1", run_ref="sb-1"),
    )
    got = client.post(RUNS, json=body, headers=pipe.service.headers)
    assert got.status_code == 200, got.text
    mine = [
        one
        for one in _results(db, pipe.result)
        if (one.key or "").startswith(f"auto-{idem[:24]}")
    ]
    by_key = {one.key: one for one in mine}
    first, second = f"auto-{idem[:24]}", f"auto-{idem[:24]}-2"
    assert set(by_key) == {first, second}
    # 단계 id 차례 — a_modal 이 첫째다.
    assert (by_key[first].properties or {})["run_ref"] == "sb-1"
    assert (by_key[second].properties or {})["verdict"] == "fail"
    assert got.json()["run_ref"] == str(by_key[first].id)
    envelope = client.get(
        f"{RUNS}/{got.json()['run_ref']}/result", headers=pipe.service.headers
    ).json()
    assert envelope["metrics"][0]["value"] == 2 and len(envelope["artifacts"]) == 2


def test_같은_idem_key_는_동시에_와도_결과_하나(
    client: TestClient,
    admin: Signed,
    db: Session,
    service_env: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")
    idem = _idem()
    body = _body(key, "dv1", idem)

    real = services._examine

    def slow(*args: Any, **kwargs: Any) -> Any:
        # 잠금을 쥔 채 오래 확인한다 — 함께 온 다른 호출은 잠금에서 기다린다.
        time.sleep(0.4)
        return real(*args, **kwargs)

    monkeypatch.setattr(services, "_examine", slow)
    answers: list[Any] = []

    def call() -> None:
        web = TestClient(fastapi_app)
        answers.append(web.post(RUNS, json=body, headers=pipe.service.headers))

    threads = [threading.Thread(target=call) for _ in range(2)]
    for one in threads:
        one.start()
    for one in threads:
        one.join(timeout=30)
    assert [one.status_code for one in answers] == [200, 200], [one.text for one in answers]
    assert sorted(one.json()["created"] for one in answers) == [False, True]
    assert len({one.json()["run_ref"] for one in answers}) == 1
    mine = [one for one in _results(db, pipe.result) if one.key == f"auto-{idem[:24]}"]
    assert len(mine) == 1

    # 25시간 뒤에 다시 와도 하나다(멱등은 식별자라 기한이 없다).
    with SessionLocal() as other:
        other.execute(
            update(ObjectInstance)
            .where(ObjectInstance.id == mine[0].id)
            .values(created_at=datetime.now(UTC) - timedelta(hours=25))
        )
        other.commit()
    later = client.post(RUNS, json=body, headers=pipe.service.headers)
    assert later.json() == {"run_ref": str(mine[0].id), "state": "done", "created": False}


def test_확정한_결과도_지운_결과도_다시_불러도_그대로(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")
    idem = _idem()
    first = client.post(
        RUNS, json=_body(key, "dv1", idem), headers=pipe.service.headers
    ).json()
    run_ref = first["run_ref"]

    confirmed = client.patch(
        f"/api/objects/{pipe.result}/{run_ref}",
        json={"properties": {"review": policy.REVIEW_CONFIRMED}},
        headers=admin.headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    # 확정을 「확인 전」 으로 되돌리는 것은 상태 흐름(막기)이 거절한다.
    back = client.patch(
        f"/api/objects/{pipe.result}/{run_ref}",
        json={"properties": {"review": policy.REVIEW_OPEN}},
        headers=admin.headers,
    )
    assert back.status_code in (403, 409), back.text

    other = _envelope(key, "dv1", verdict="fail")
    again = client.post(
        RUNS, json=_body(key, "dv1", idem, solve=other), headers=pipe.service.headers
    ).json()
    assert again == {"run_ref": run_ref, "state": "done", "created": False}
    row = db.get(ObjectInstance, uuid.UUID(run_ref))
    db.refresh(row)
    assert row is not None and (row.properties or {})["review"] == policy.REVIEW_CONFIRMED
    assert (row.properties or {})["verdict"] == "pass"
    envelope = client.get(f"{RUNS}/{run_ref}/result", headers=pipe.service.headers).json()
    assert envelope["notes"][0] == "기록 단계라 판정하지 않는다. 상태는 확정이다"

    # 결과는 과제와 관계로 이어져 있다 — 사람은 확인 창에서 「관계를 끊고 지우기」 를 고른다.
    deleted = client.delete(
        f"/api/objects/{pipe.result}/{run_ref}",
        params={"mode": "detach"},
        headers=admin.headers,
    )
    assert deleted.status_code in (200, 204), deleted.text
    after = client.post(
        RUNS, json=_body(key, "dv1", idem), headers=pipe.service.headers
    ).json()
    assert after == {"run_ref": run_ref, "state": "done", "created": False}
    assert (
        len([one for one in _results(db, pipe.result) if one.key == f"auto-{idem[:24]}"]) == 1
    )
    gone = client.get(f"{RUNS}/{run_ref}/result", headers=pipe.service.headers).json()
    assert gone["artifacts"] == [] and any("삭제했다" in one for one in gone["notes"])


def test_관계를_못_만들면_객체도_남지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    service_env: pytest.MonkeyPatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise AppError(code("OBJECTS", 20), "관계를 맺지 못했다(시험)", status=409)

    monkeypatch.setattr(relations, "add_edge", broken)
    idem = _idem()
    got = client.post(RUNS, json=_body(key, "dv1", idem), headers=pipe.service.headers)
    assert got.status_code == 409, got.text
    assert got.json()["error"]["details"]["reason"] == "infra"
    assert not [one for one in _results(db, pipe.result) if one.key == f"auto-{idem[:24]}"]


def test_결과_기록은_서비스_계정만_idem_key_모양을_본다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")
    human = client.post(RUNS, json=_body(key, "dv1", _idem()), headers=admin.headers)
    assert human.status_code == 403
    assert human.json()["error"]["details"]["reason"] == "permission"
    bad = client.post(RUNS, json=_body(key, "dv1", "ABC"), headers=pipe.service.headers)
    assert bad.status_code == 400
    assert bad.json()["error"]["details"]["reason"] == "bad_request"
    missing = client.post(
        RUNS, json=_body("NO-SUCH", "dv1", _idem()), headers=pipe.service.headers
    )
    assert missing.status_code == 409
    details = missing.json()["error"]["details"]
    assert details["reason"] == "not_ready"
    assert [one["kind"] for one in details["missing"]] == ["project_key"]
    unknown = client.get(f"{RUNS}/{uuid.uuid4()}/status", headers=pipe.service.headers)
    assert unknown.status_code == 404
    assert unknown.json()["error"]["details"]["reason"] == "not_found"


# --- 서비스 계정의 범위 ---------------------------------------------------------------


def test_서비스_계정은_자동_도구만_쓰고_화면으로_로그인하지_않는다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    made = _make_object(client, admin, pipe.task, key=key, label="과제")
    headers = pipe.service.headers

    assert client.get("/api/autopipe/catalog", headers=headers).status_code == 200
    assert client.get(f"/api/objects/{pipe.task}", headers=headers).status_code == 403
    assert client.get("/api/auth/me", headers=headers).status_code == 403
    patched = client.patch(
        f"/api/objects/{pipe.task}/{made['id']}",
        json={"label": "고치면 안 된다"},
        headers=headers,
    )
    assert patched.status_code == 403
    created = client.post(
        f"/api/objects/{pipe.result}", json={"key": "auto-x", "label": "x"}, headers=headers
    )
    assert created.status_code == 403
    assert client.get("/api/autopipe/setup", headers=headers).status_code == 403

    login = client.post(
        "/api/auth/login", json={"email": pipe.service_email, "password": PASSWORD}
    )
    assert login.status_code == 403
    assert login.json()["error"]["code"] == code("AUTH", 111)

    with SessionLocal() as fresh:
        account = fresh.scalar(select(User).where(User.email == pipe.service_email))
        assert account is not None
        token = fresh.scalar(
            select(PersonalAccessToken)
            .where(PersonalAccessToken.user_id == account.id)
            .order_by(PersonalAccessToken.created_at.desc())
            .limit(1)
        )
        assert token is not None and token.scopes == list(policy.SERVICE_SCOPES)


def test_사람의_위임_토큰에는_결과_기록_범위가_없다(
    client: TestClient,
    admin: Signed,
    db: Session,
    service_env: pytest.MonkeyPatch,
    workspace: Workspace,
) -> None:
    pipe = _setup(client, admin, db, service_env)
    person = _make_user(db, workspace, label="person", is_system_admin=False, role="member")
    token = _delegated(client, person.email)
    key = f"BT-{uuid.uuid4().hex[:6]}"
    _make_object(client, admin, pipe.task, key=key, label="과제")
    got = client.post(
        RUNS, json=_body(key, "dv1", _idem()), headers={"Authorization": f"Bearer {token}"}
    )
    assert got.status_code == 403
    assert got.json()["error"]["code"] == code("AUTH", 106)
    # 읽기는 사람의 `read` 로도 된다.
    assert (
        client.get(
            "/api/autopipe/catalog", headers={"Authorization": f"Bearer {token}"}
        ).status_code
        == 200
    )


def test_서비스_계정이_시스템_관리자면_결과를_받지_않는다(
    client: TestClient, admin: Signed, db: Session, service_env: pytest.MonkeyPatch
) -> None:
    pipe = _setup(client, admin, db, service_env)
    db.execute(
        update(User).where(User.email == pipe.service_email).values(is_system_admin=True)
    )
    db.commit()
    catalog = client.get("/api/autopipe/catalog", headers=admin.headers).json()
    assert catalog["service_identity"] is False
    setup = client.get("/api/autopipe/setup", headers=admin.headers).json()
    assert any("시스템 관리자" in one for one in setup["service"]["problems"])
