"""RA 보고서를 기록으로(ADR 0018) — 가짜 RA 를 httpx 에 끼워 소켓 없이 본다.

지키는 것: 조직 하나와 그 하위의 발행본만 · 본문까지 · 같은 제목이어도 따로 · 축 태그는
있는 SP 객체에만 · 증분은 커서에서 겹쳐 · 전량 대조에서 사라진 것은 지우지 않고 「원본에서
내려감」 · 다시 오면 돌아옴 · 한꺼번에 사라지면 표시하지 않고 멈춤.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update

from app.modules.datasources import services
from tests.api.conftest import Signed, finish_job
from tests.api.test_ontology import _make_object, _make_type, _uniq

BASE = "http://ra.local"
TOKEN = "Bearer ra_pat_test"


def _at(minutes: int) -> str:
    return (datetime(2026, 10, 1, 9, 0, tzinfo=UTC) + timedelta(minutes=minutes)).isoformat()


class FakeRA:
    """RA 흉내 — 조직 트리(`/api/workspaces`)와 발행 보고서 피드. 피드는 RA 와 같은 규칙으로
    거르고(게시판 · 하위 · 단계) `(changed_at, id)` 로 넘긴다."""

    def __init__(self, own_dept: str) -> None:
        self.orgs: list[dict[str, Any]] = [
            {
                "slug": "hq",
                "name": "본사",
                "parent_slug": None,
                "kind": "org",
                "virtual": False,
            },
            {
                "slug": "cae",
                "name": "CAE그룹",
                "parent_slug": "hq",
                "kind": "org",
                "virtual": False,
            },
            {
                "slug": own_dept,
                "name": "해석1팀",
                "parent_slug": "cae",
                "kind": "org",
                "virtual": False,
            },
            {
                "slug": "cae-2",
                "name": "해석2팀",
                "parent_slug": "cae",
                "kind": "org",
                "virtual": False,
            },
            {
                "slug": "sales",
                "name": "영업",
                "parent_slug": "hq",
                "kind": "org",
                "virtual": False,
            },
            {
                "slug": "vt",
                "name": "가상",
                "parent_slug": None,
                "kind": "org",
                "virtual": True,
            },
            {
                "slug": "me",
                "name": "나 (개인)",
                "parent_slug": None,
                "kind": "personal",
                "virtual": False,
            },
        ]
        self.reports: dict[int, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []

    def add(
        self,
        rid: int,
        title: str,
        *,
        board: str,
        changed: int,
        phase: str = "finalized",
        text: str | None = "본문",
        entities: list[dict[str, Any]] | None = None,
        workspace: str | None = None,
    ) -> None:
        names = {one["slug"]: one["name"] for one in self.orgs}
        self.reports[rid] = {
            "id": rid,
            "title": title,
            "url": f"{BASE}/w/{board}/reports/{rid}",
            "report_date": "2026-09-30",
            "created_at": _at(0),
            "changed_at": _at(changed),
            "revision": 1,
            "phase": phase,
            "report_type": "해석 보고서",
            "author": {"name": "홍길동", "email": "hong@example.com"},
            "workspace": {"slug": workspace or board, "name": names.get(workspace or board)},
            "boards": [{"slug": board, "name": names.get(board)}],
            "collab_workspaces": [],
            "tags": ["강성"],
            "entities": entities or [],
            "text": text,
        }

    def _subtree(self, root: str) -> set[str]:
        out = {root}
        grew = True
        while grew:
            grew = False
            for one in self.orgs:
                if one["parent_slug"] in out and one["slug"] not in out:
                    out.add(one["slug"])
                    grew = True
        return out

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("Authorization") != TOKEN:
            return httpx.Response(401, json={"success": False, "message": "no"})
        if request.url.path == "/api/workspaces":
            return httpx.Response(200, json={"success": True, "data": self.orgs})
        if request.url.path != "/api/feeds/published-reports":
            return httpx.Response(404, json={"success": False})
        query = {
            key: values[0] for key, values in parse_qs(request.url.query.decode()).items()
        }
        boards = (
            self._subtree(query["board"])
            if query.get("include_descendants") == "true"
            else {query["board"]}
        )
        phases = (
            {"finalized"} if query.get("phase") == "finalized" else {"reviewing", "finalized"}
        )
        rows = sorted(
            (
                one
                for one in self.reports.values()
                if one["phase"] in phases and {b["slug"] for b in one["boards"]} & boards
            ),
            key=lambda one: (one["changed_at"], one["id"]),
        )
        since = query.get("updated_since")
        if since:
            after = int(query.get("after_id") or 0)
            rows = [
                one
                for one in rows
                if one["changed_at"] > since
                or (one["changed_at"] == since and "after_id" in query and one["id"] > after)
            ]
        limit = int(query.get("limit") or 200)
        page, has_more = rows[:limit], len(rows) > limit
        items = []
        for one in page:
            item = dict(one)
            if query.get("include_text") != "true":
                item.pop("text")
            items.append(item)
        last = page[-1] if page else None
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": items,
                    "count": len(items),
                    "has_more": has_more,
                    "next": (
                        {"updated_since": last["changed_at"], "after_id": last["id"]}
                        if last
                        else None
                    ),
                    "mode": "incremental" if since else "full",
                },
            },
        )

    def feed_requests(self) -> list[dict[str, str]]:
        return [
            {k: v[0] for k, v in parse_qs(one.url.query.decode()).items()}
            for one in self.requests
            if one.url.path == "/api/feeds/published-reports"
        ]


@pytest.fixture
def ra(admin: Signed) -> Iterator[FakeRA]:
    fake = FakeRA(own_dept=admin.workspace)
    services.transport = httpx.MockTransport(fake)
    try:
        yield fake
    finally:
        services.transport = None


def _sync(client: TestClient, who: Signed, slug: str, *, apply: bool = True) -> dict[str, Any]:
    started = client.post(
        f"/api/datasources/{slug}/sync",
        params={"apply": "true" if apply else "false"},
        headers=who.headers,
    )
    assert started.status_code == 202, started.text
    done = finish_job(client, who, started.json())
    assert done["status"] == "done", done
    return dict(done["result"])


def _setup(client: TestClient, admin: Signed, **options: Any) -> dict[str, Any]:
    """개발모델(축) 하나와 보고서 기록 타입(틀) · RA 보고서 소스."""
    model = _make_type(client, admin, label="개발모델", key_policy="required")
    made = client.post(
        "/api/datasources/ra-report-type",
        json={"slug": _uniq("report"), "label": "보고서", "axes": [model]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    report = made.json()["type_slug"]
    source = client.post(
        "/api/datasources",
        json={
            "slug": _uniq("ra"),
            "name": "RA 보고서",
            "kind": "ra_reports",
            "base_url": BASE,
            "entity_set": "/api/feeds/published-reports",
            "auth_kind": "bearer",
            "auth_secret": TOKEN.removeprefix("Bearer "),
            "type_slug": report,
            "options": {"board": "cae", **options},
        },
        headers=admin.headers,
    )
    assert source.status_code == 201, source.text
    return {"model": model, "report": report, "source": source.json()["slug"]}


def _records(client: TestClient, who: Signed, report: str) -> dict[str, dict[str, Any]]:
    got = client.get(f"/api/objects/{report}", params={"limit": 200}, headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["key"]: one for one in got.json()["items"]}


def _full(client: TestClient, admin: Signed, report: str, key: str) -> dict[str, Any]:
    listed = _records(client, admin, report)
    got = client.get(f"/api/objects/{report}/{listed[key]['id']}", headers=admin.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["object"])


def _when(text: str | None) -> datetime | None:
    """응답의 시각 — 글자로 견주지 않는다(작업 결과는 UTC, 다시 읽은 것은 DB 의 시간대로
    온다)."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _age_reconcile(source_slug: str) -> None:
    """하루가 지난 것처럼 — 다음 동기화가 전량 대조를 한다."""
    from app.database import SessionLocal
    from app.modules.datasources.models import DataSource

    with SessionLocal() as db:
        db.execute(
            update(DataSource)
            .where(DataSource.slug == source_slug)
            .values(reconciled_at=datetime.now(UTC) - timedelta(days=2))
        )
        db.commit()


def test_보고서_기록_타입의_틀은_표준_칸과_축의_참조_칸을_한_번에_짓는다(
    client: TestClient, admin: Signed
) -> None:
    w = _setup(client, admin)
    listed = client.get("/api/ontology/types", headers=admin.headers)
    assert listed.status_code == 200, listed.text
    kind = next(one for one in listed.json() if one["slug"] == w["report"])
    props = client.get(f"/api/ontology/types/{w['report']}/properties", headers=admin.headers)
    keys = {one["key"]: one for one in props.json()}
    for key in ("ra_id", "url", "report_date", "phase", "body", "origin_state", "removed_on"):
        assert key in keys, key
    assert keys["body"]["data_type"] == "text_long"
    # 본문은 RA 의 검색용 평문이다 — 첨부 파일 이름을 본문 내용으로 읽지 않게 칸이 말한다.
    assert "첨부 파일 이름" in keys["body"]["help"]
    assert keys[f"ref_{w['model']}"]["ref_type_slug"] == w["model"]
    assert keys[f"ref_{w['model']}"]["multi"] is True
    assert kind["usage"] == "log"
    assert "properties.body" in kind["list_view"]["search"]
    # 다시 눌러도 된다 — 모자란 칸만 더한다.
    again = client.post(
        "/api/datasources/ra-report-type",
        json={"slug": w["report"], "label": "보고서", "axes": [w["model"]]},
        headers=admin.headers,
    )
    assert again.status_code == 201 and again.json()["created"] is False


def test_조직_하위의_발행본을_본문까지_넣고_같은_제목도_따로_둔다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    w = _setup(client, admin)
    model = w["model"]
    _make_object(client, admin, model, key="M-100", label="모델 100")
    ra.add(
        1,
        "주간 보고",
        board=admin.workspace,
        changed=1,
        text="해석 결과: 응력 120MPa",
        entities=[
            {
                "type": "model",
                "type_label": "모델",
                "value": "모델 100",
                "code": "M-100",
                "sp": {"type": model, "key": "M-100"},
            },
            {
                "type": "model",
                "type_label": "모델",
                "value": "모델 999",
                "code": "M-999",
                "sp": {"type": model, "key": "M-999"},
            },
            {
                "type": "part",
                "type_label": "부품",
                "value": "브래킷",
                "code": None,
                "sp": None,
            },
        ],
    )
    ra.add(2, "주간 보고", board="cae-2", changed=2, workspace="cae-2")
    ra.add(3, "영업 보고", board="sales", changed=3)  # CAE 밖
    ra.add(
        4, "검토 중 보고", board="cae", changed=4, phase="reviewing"
    )  # 게시 — 기본이라 온다

    preview = client.post(
        f"/api/datasources/{w['source']}/preview", headers=admin.headers
    ).json()
    assert preview["mapping_error"] is None
    assert {one["external_id"] for one in preview["mapped"]} == {"1", "2", "4"}

    done = _sync(client, admin, w["source"])
    assert done["applied"] is True, done
    assert done["counts"]["create"] == 3 and done["counts"]["full_read"] == 1
    records = _records(client, admin, w["report"])
    assert set(records) == {"RA-1", "RA-2", "RA-4"}  # 같은 제목이어도 둘
    assert records["RA-4"]["properties"]["phase"] == "검토 중"
    one = _full(client, admin, w["report"], "RA-1")
    props = one["properties"]
    assert props["body"] == "해석 결과: 응력 120MPa"
    assert props["origin_state"] == "게시 중" and props["phase"] == "발행"
    assert props["url"] == f"{BASE}/w/{admin.workspace}/reports/1"
    # 축 태그 — 있는 모델에만 참조, 없는 모델 · RA 전용 축은 글자로.
    assert len(props[f"ref_{model}"]) == 1
    assert set(props["ra_tags"]) == {"개발모델: M-999", "부품: 브래킷"}
    # 소유 부서 — RA 작성 부서와 같은 slug 의 SP 부서, 없으면 소스의 기본(전역).
    assert one["owner_workspace_slug"] == admin.workspace
    assert _full(client, admin, w["report"], "RA-2")["owner_workspace_slug"] is None
    # 모델에서 거꾸로 — 「이 모델의 보고서」(ADR 0017).
    fields = client.get(f"/api/objects/{model}/fields", headers=admin.headers).json()
    assert any(f["field"] == f"in.{w['report']}:ref_{model}" for f in fields)
    first = ra.feed_requests()[-1]
    assert first["board"] == "cae" and first["include_descendants"] == "true"
    assert first["phase"] == "published" and first["include_text"] == "true"


def test_증분은_커서에서_겹쳐_읽고_전량_대조는_지우지_않고_표시한다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    w = _setup(client, admin)
    for rid in (1, 2, 3):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid)
    _sync(client, admin, w["source"])
    ra.requests.clear()

    # 고친 것과 새것만 — 커서에서 5분 겹쳐(경계에서 늦은 것을 놓치지 않게).
    ra.add(2, "보고 2", board="cae-2", changed=10, text="고친 본문")
    ra.add(4, "보고 4", board="cae-2", changed=11)
    done = _sync(client, admin, w["source"])
    asked = ra.feed_requests()[0]
    assert asked["updated_since"] == _at(3 - 5) and asked["include_text"] == "true"
    assert done["counts"]["full_read"] == 0
    assert done["counts"]["create"] == 1 and done["counts"]["update"] == 1
    assert _full(client, admin, w["report"], "RA-2")["properties"]["body"] == "고친 본문"

    # 하루가 지나 전량 대조 — 3 이 RA 에서 사라졌다. 본문 없이 읽어도 본문은 남는다.
    del ra.reports[3]
    _age_reconcile(w["source"])
    ra.requests.clear()
    done = _sync(client, admin, w["source"])
    asked = ra.feed_requests()[0]
    assert "updated_since" not in asked and "include_text" not in asked
    assert done["counts"]["gone"] == 1
    gone = _full(client, admin, w["report"], "RA-3")
    assert gone["status"] == "active"  # 지우지도 사용 중지하지도 않는다
    assert gone["properties"]["origin_state"] == "원본에서 내려감"
    assert gone["properties"]["removed_on"]
    assert _full(client, admin, w["report"], "RA-2")["properties"]["body"] == "고친 본문"

    # 다시 올라오면 「게시 중」 으로 돌아오고 내려간 날이 지워진다(증분으로도).
    ra.add(3, "보고 3", board="cae-2", changed=20)
    done = _sync(client, admin, w["source"])
    assert done["counts"]["back"] == 1
    back = _full(client, admin, w["report"], "RA-3")["properties"]
    assert back["origin_state"] == "게시 중" and "removed_on" not in back


def test_원본_상태_맞추기는_고칠_보고서만_본문째_싣는다(
    client: TestClient, admin: Signed, ra: FakeRA, monkeypatch: pytest.MonkeyPatch
) -> None:
    """원본 상태 맞추기(`reconcile`)는 증분 차례마다 이 소스의 보고서 전부를 본문(건당 최대
    1MB)째 객체로 읽었다 — 바뀐 것이 0 ~ 몇 건이어도(2026-12-19 점검 D8). 가벼운 칸(외부
    식별자 · 원본 상태 · 「내려간 날」 이 있나)만 먼저 보고 고칠 줄만 싣는다. 전량이 아니면
    이번에 온 것만 묻는다."""
    from app.database import SessionLocal
    from app.modules.accounts.models import User
    from app.modules.datasources import ra_reports
    from app.modules.datasources.models import DataSource
    from app.modules.objects.models import ObjectInstance
    from app.modules.ontology.models import ObjectType
    from app.shared.text import compare_key

    w = _setup(client, admin)
    for rid in range(1, 6):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid, text="긴 본문 " * 2_000)
    _sync(client, admin, w["source"])
    del ra.reports[5]
    _age_reconcile(w["source"])
    assert _sync(client, admin, w["source"])["counts"]["gone"] == 1  # RA-5 가 내려갔다

    def reconcile(came: set[int], *, full: bool) -> tuple[dict[str, int], list[str]]:
        """새 세션에서 맞춰 보고 되돌린다 — 그사이 객체로 실은 보고서와 함께."""
        loaded: list[str] = []
        with SessionLocal() as db:

            def on_load(target: ObjectInstance, context: Any) -> None:
                if context.session is db:
                    loaded.append(str(target.key))

            source = db.scalars(select(DataSource).where(DataSource.slug == w["source"])).one()
            object_type = db.get(ObjectType, source.type_id)
            assert object_type is not None
            actor = db.scalars(select(User).where(User.email == admin.email)).one()
            seen = {compare_key(str(rid)) for rid in came}
            event.listen(ObjectInstance, "load", on_load)
            try:
                marks = ra_reports.reconcile(db, actor, object_type, source, seen, full=full)
            finally:
                event.remove(ObjectInstance, "load", on_load)
                db.rollback()
        return marks, sorted(loaded)

    # 증분 — 온 것 중 「내려간 날」 이 남은 RA-5 만 싣는다. 바뀌지 않은 RA-1 · 안 온 것은 안
    # 싣는다.
    assert reconcile({1, 5}, full=False) == ({"gone": 0, "back": 1}, ["RA-5"])
    # 아무것도 안 온 증분 — 아무것도 싣지 않는다.
    assert reconcile(set(), full=False) == ({"gone": 0, "back": 0}, [])
    # 전량 — 안 온 게시 중인 RA-4 만 싣는다(이미 내려간 RA-5 · 온 것은 안 싣는다).
    assert reconcile({1, 2, 3}, full=True) == ({"gone": 1, "back": 0}, ["RA-4"])
    # 고칠 것이 많으면 나눠 싣는다 — 셋을 둘 · 하나로.
    monkeypatch.setattr(ra_reports, "RECONCILE_BATCH", 2)
    assert reconcile({1}, full=True) == ({"gone": 3, "back": 0}, ["RA-2", "RA-3", "RA-4"])


def test_전량_대조가_끼어도_그사이_바뀐_본문을_받는다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """**전량 대조는 본문 없이 읽는다 — 그 끝 커서로 옮기면 그사이의 본문이 영영 안 온다.**

    지난 증분 뒤에 새로 오거나 본문이 바뀐 보고서가 대조에서 본문 없이 들어오고, 대조가 커서를
    전량의 끝으로 옮기면 다음 증분은 그 뒤에서 시작한다(5분 겹침보다 먼 것은 놓친다). 대조는
    저장한 커서에서 본문까지 한 번 더 읽고, 커서는 그 읽기로만 옮긴다.
    """
    w = _setup(client, admin)
    for rid in (1, 2):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid)
    _sync(client, admin, w["source"])  # 처음 — 본문까지 전량
    ra.add(3, "보고 3", board="cae-2", changed=5, text="셋째 본문")
    _sync(client, admin, w["source"])  # 증분 — 커서가 5 로
    assert _full(client, admin, w["report"], "RA-3")["properties"]["body"] == "셋째 본문"

    # 증분 뒤에 2 의 본문이 바뀌고 4 가 새로 올라왔다. 그 뒤로 한참 지나 5 가 바뀌었다 —
    # 전량의 끝(60)에서 5분 겹쳐도 30 · 31 에는 닿지 않는다.
    ra.add(2, "보고 2", board="cae-2", changed=30, text="고친 본문")
    ra.add(4, "보고 4", board="cae-2", changed=31, text="넷째 본문")
    ra.add(5, "보고 5", board="cae-2", changed=60, text="다섯째 본문")
    _age_reconcile(w["source"])
    ra.requests.clear()
    done = _sync(client, admin, w["source"])  # 전량 대조
    assert done["applied"] is True and done["counts"]["full_read"] == 1, done
    asked = ra.feed_requests()
    ra.requests.clear()
    _sync(client, admin, w["source"])  # 다음 증분
    for key, body in (("RA-2", "고친 본문"), ("RA-4", "넷째 본문"), ("RA-5", "다섯째 본문")):
        assert _full(client, admin, w["report"], key)["properties"].get("body") == body, key

    # 대조는 본문 없이 전량, 그리고 저장한 커서(5)에서 본문까지 — 다음 증분은 그 끝에서 잇는다.
    assert len(asked) == 2, asked
    assert "updated_since" not in asked[0] and "include_text" not in asked[0]
    assert asked[1]["updated_since"] == _at(5 - 5) and asked[1]["include_text"] == "true"
    assert ra.feed_requests()[0]["updated_since"] == _at(60 - 5)


def test_RA_에서_태그를_다_빼면_우리도_비우고_그대로인_것은_그대로다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """일괄 입력은 빈 값을 「안 건드림」 으로 읽는다 — 그대로 두면 RA 에서 태그를 다 뺀
    보고서가 옛 태그로 남는다(RA 가 `sp` 를 채워 글 태그가 전부 참조로 옮겨 갈 때도). 비움을
    실어 보내되, 이미 빈 칸이면 「고침」 이 아니다."""
    w = _setup(client, admin)
    model = w["model"]
    _make_object(client, admin, model, key="M-100", label="모델 100")
    sp = {"type": model, "key": "M-100"}
    tagged: list[dict[str, Any]] = [
        {
            "type": "model",
            "type_label": "모델",
            "value": "모델 100",
            "code": "M-100",
            "sp": sp,
        },
        {"type": "part", "type_label": "부품", "value": "브래킷", "code": None, "sp": None},
    ]
    ra.add(1, "보고 1", board="cae-2", changed=1, entities=tagged)
    ra.add(2, "보고 2", board="cae-2", changed=2)
    ra.reports[2]["tags"] = []
    _sync(client, admin, w["source"])
    before = _full(client, admin, w["report"], "RA-1")["properties"]
    assert before["tags"] == ["강성"] and len(before[f"ref_{model}"]) == 1
    assert before["ra_tags"] == ["부품: 브래킷"]

    # 바뀐 것 없이 다시(커서에서 겹쳐 둘 다 다시 온다) — 둘 다 그대로다.
    again = _sync(client, admin, w["source"])
    assert again["counts"]["unchanged"] == 2 and again["counts"].get("update", 0) == 0

    # RA 에서 태그를 다 뺐다 — 우리도 비운다.
    ra.add(1, "보고 1", board="cae-2", changed=10, entities=[])
    ra.reports[1]["tags"] = []
    done = _sync(client, admin, w["source"])
    assert done["counts"]["update"] == 1
    after = _full(client, admin, w["report"], "RA-1")["properties"]
    assert not after.get("tags") and not after.get("ra_tags")
    assert not after.get(f"ref_{model}")


def test_한꺼번에_사라지면_내려감을_적지_않고_멈춘다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """RA 계정의 권한이 바뀌거나 조직을 잘못 고르면 전량이 텅 빈다 — 그때 가진 것 전부를
    「내려감」 으로 적으면 안 된다."""
    w = _setup(client, admin)
    for rid in range(1, 14):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid)
    first = _sync(client, admin, w["source"])
    assert first["run"]["status"] == "ok", first["run"]
    ra.reports.clear()
    _age_reconcile(w["source"])
    done = _sync(client, admin, w["source"])
    assert done["run"]["status"] == "failed"
    assert done["counts"]["gone_held_back"] == 13 and done["counts"]["gone"] == 0
    assert any("절반이 넘거나 전부라" in str(one) for one in done["errors"])
    # 「언제까지 들어왔나」 는 앞의 성공에 머문다 — 멈춘 대조는 성공이 아니다.
    saved = client.get(f"/api/datasources/{w['source']}", headers=admin.headers).json()
    assert _when(saved["last_success_at"]) == _when(first["run"]["finished_at"])
    assert _when(saved["last_run_at"]) == _when(done["run"]["finished_at"])
    states = {
        one["properties"].get("origin_state")
        for one in _records(client, admin, w["report"]).values()
    }
    assert states == {"게시 중"}


def test_이미_내려간_것이_있어도_전부_안_오면_멈춘다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """멈춤 규칙이 「가진 것」 에 이미 내려간 기록까지 셌다 — 8건 중 1건이 내려간 뒤 RA 가 한
    번 빈 목록을 주면 「7 / 8」 이라 「전부 안 옴」 이 아니게 되어 남은 7건이 다 「내려감」 이
    됐다(2026-11-27 점검)."""
    w = _setup(client, admin)
    for rid in range(1, 9):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid)
    _sync(client, admin, w["source"])

    def gone_keys() -> list[str]:
        return sorted(
            key
            for key, one in _records(client, admin, w["report"]).items()
            if one["properties"].get("origin_state") == "원본에서 내려감"
        )

    # 하나가 내려갔다 — 보통대로 적는다.
    kept = dict(ra.reports)
    del ra.reports[8]
    _age_reconcile(w["source"])
    done = _sync(client, admin, w["source"])
    assert done["run"]["status"] == "ok" and done["counts"]["gone"] == 1, done
    assert gone_keys() == ["RA-8"]

    # RA 가 한 번 빈 목록을 준다 — 아직 게시 중인 7건이 전부 안 왔다. 적지 않고 멈춘다.
    ra.reports.clear()
    _age_reconcile(w["source"])
    done = _sync(client, admin, w["source"])
    assert done["run"]["status"] == "failed", done["run"]
    assert done["counts"]["gone_held_back"] == 7 and done["counts"]["gone"] == 0
    assert gone_keys() == ["RA-8"]

    # 다시 제대로 온다 — 그중 하나만 빠졌으면(이미 내려간 것이 있어도) 그 하나를 적는다.
    ra.reports.update({rid: one for rid, one in kept.items() if rid not in (7, 8)})
    _age_reconcile(w["source"])
    done = _sync(client, admin, w["source"])
    assert done["run"]["status"] == "ok" and done["counts"]["gone"] == 1, done
    assert gone_keys() == ["RA-7", "RA-8"]


def test_조직_트리와_설정을_거르고_사용_중지는_켤_수_없다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    w = _setup(client, admin)
    boards = client.get(f"/api/datasources/{w['source']}/ra-boards", headers=admin.headers)
    assert boards.status_code == 200, boards.text
    shown = {one["slug"]: one for one in boards.json()}
    assert set(shown) == {"hq", "cae", admin.workspace, "cae-2", "sales"}  # 가상 · 개인 빼고
    assert (
        shown["cae-2"]["depth"] == 2 and shown["cae-2"]["path"] == "본사 / CAE그룹 / 해석2팀"
    )

    base = f"/api/datasources/{w['source']}"
    refused = client.patch(base, json={"deprecate_missing": True}, headers=admin.headers)
    assert refused.status_code == 422 and refused.json()["error"]["code"].endswith("0059")
    wrong = client.patch(
        base, json={"options": {"board": "cae", "phase": "draft"}}, headers=admin.headers
    )
    assert wrong.status_code == 422 and wrong.json()["error"]["code"].endswith("0050")
    mapped = client.patch(
        base, json={"mapping": {"external_key": "id"}}, headers=admin.headers
    )
    assert mapped.status_code == 422
    # 비밀이 틀리면 무엇을 고칠지 말한다.
    client.patch(base, json={"auth_secret": "wrong"}, headers=admin.headers)
    failed = _sync(client, admin, w["source"])
    assert failed["run"]["status"] == "failed"
    assert "토큰을 거절" in str(failed["errors"])
    # 한글이 섞인 토큰은 보내기 전에 깨진다 — 500 이 아니라 무엇을 고칠지.
    client.patch(base, json={"auth_secret": "토큰"}, headers=admin.headers)
    garbled = client.get(f"{base}/ra-boards", headers=admin.headers)
    assert garbled.status_code == 422 and garbled.json()["error"]["code"].endswith("0051")
    assert "영문" in str(_sync(client, admin, w["source"])["errors"])
    # 게시된 것 전부가 기본 — 발행본만으로 좁힐 수 있다(코드 변경 없이, 조직마다).
    narrowed = client.patch(
        base,
        json={"options": {"board": "cae", "phase": "finalized"}, "auth_secret": "ra_pat_test"},
        headers=admin.headers,
    )
    assert narrowed.status_code == 200, narrowed.text
    ra.add(9, "검토 중", board="cae", changed=1, phase="reviewing")
    ra.add(10, "발행", board="cae", changed=2)
    _sync(client, admin, w["source"])
    assert ra.feed_requests()[-1]["phase"] == "finalized"
    got = _records(client, admin, w["report"])
    assert "RA-10" in got and "RA-9" not in got


def test_보고서_기록_타입이_아니면_저장도_동기화도_거절한다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """「넣을 타입」 에는 첫 타입(「프로젝트」)이 기본으로 서 있다 — 「보고서 기록 타입
    생성」 을 안 누르고 저장하면 보고서 수천 건이 프로젝트 객체로 생긴다. RA 번호 칸이 없는
    타입은 거절한다."""
    w = _setup(client, admin)
    project = _make_type(client, admin, label="프로젝트")
    body = {
        "slug": _uniq("ra"),
        "name": "RA 보고서",
        "kind": "ra_reports",
        "base_url": BASE,
        "entity_set": "/api/feeds/published-reports",
        "auth_kind": "bearer",
        "auth_secret": "ra_pat_test",
        "type_slug": project,
        "options": {"board": "cae"},
    }
    made = client.post("/api/datasources", json=body, headers=admin.headers)
    assert made.status_code == 422, made.text
    assert made.json()["error"]["code"].endswith("0060")
    assert "보고서 기록 타입 생성" in made.json()["error"]["message"]
    base = f"/api/datasources/{w['source']}"
    moved = client.patch(base, json={"type_slug": project}, headers=admin.headers)
    assert moved.status_code == 422 and moved.json()["error"]["code"].endswith("0060")
    # 이 판 전에 엉뚱한 타입으로 저장된 소스 — 동기화가 RA 를 부르기 전에 실패로 적는다.
    from app.database import SessionLocal
    from app.modules.datasources.models import DataSource
    from app.modules.ontology.models import ObjectType

    with SessionLocal() as db:
        wrong = db.scalars(select(ObjectType.id).where(ObjectType.slug == project)).one()
        db.execute(
            update(DataSource).where(DataSource.slug == w["source"]).values(type_id=wrong)
        )
        db.commit()
    ra.add(1, "보고 1", board="cae", changed=1)
    failed = _sync(client, admin, w["source"])
    assert failed["run"]["status"] == "failed"
    assert "보고서 기록 타입이 아닙니다" in str(failed["errors"])
    assert ra.feed_requests() == []
    listed = client.get(f"/api/objects/{project}", headers=admin.headers)
    assert listed.status_code == 200 and listed.json()["items"] == []


def test_소스를_지우면_객체는_남는다(client: TestClient, admin: Signed, ra: FakeRA) -> None:
    w = _setup(client, admin)
    ra.add(1, "보고 1", board="cae-2", changed=1)
    _sync(client, admin, w["source"])
    assert (
        client.delete(f"/api/datasources/{w['source']}", headers=admin.headers).status_code
        == 204
    )
    assert set(_records(client, admin, w["report"])) == {"RA-1"}


def test_전량_대조에서_제목만_빈_보고서는_내려감이_아니다(
    client: TestClient, admin: Signed, ra: FakeRA
) -> None:
    """제목이 빈 보고서는 깨진 행으로 건너뛴다 — 그런데 「이번에 온 것」 에서도 빠져, 전량
    대조가 그것을 「원본에서 내려감」 으로 잘못 적었다(2026-10-08). RA 에는 그대로 있다."""
    w = _setup(client, admin)
    for rid in (1, 2, 3):
        ra.add(rid, f"보고 {rid}", board="cae-2", changed=rid)
    _sync(client, admin, w["source"])

    ra.reports[2]["title"] = ""
    _age_reconcile(w["source"])
    done = _sync(client, admin, w["source"])
    assert done["counts"]["full_read"] == 1, done["counts"]
    assert done["counts"].get("gone", 0) == 0, done["counts"]
    assert _full(client, admin, w["report"], "RA-2")["properties"]["origin_state"] == "게시 중"
