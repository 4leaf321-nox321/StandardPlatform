"""MCP 도구를 **진짜 앱에 붙여** 본다 — 붙여 보기 전에 도는지 아는 유일한 방법.

`mcp_server/server.py` 는 한 파일이고 `mcp` 패키지를 쓴다. 그 패키지를 백엔드
환경에 깔면 `starlette.testclient` 의 HTTP 스택이 바뀌어 다른 시험이 흔들리므로
(실측), 여기서는 **가짜 `mcp` 를 끼워** 도구 함수만 꺼낸다. 도구는 백엔드에
`httpx` 로 말하고, 그 자리를 이 프로세스 안의 앱(ASGI)으로 돌린다 — **라우터·
권한·검증이 통째로 돈다**(서비스 함수를 직접 부르면 그것이 전부 빠진다).

**규칙이 두 벌이 아닌지도 여기서 본다.** 서버가 막는 것을 MCP 가 통과시키면
「MCP 로는 되는데 화면에서는 안 되는」 상태가 되고, 그때 어느 쪽이 맞는지 알
방법이 없다.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
import uuid
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app as fastapi_app
from tests.api.conftest import Signed
from tests.api.test_delete_plan import _only
from tests.api.test_slides import world  # noqa: F401 — 장표 시험과 같은 세상

SERVER_PY = Path(__file__).resolve().parents[3] / "mcp_server" / "server.py"


class _FakeFastMCP:
    """`FastMCP` 의 자리 — 도구 등록을 **그냥 통과**시킨다. 여기서 보는 것은 등록이
    아니라 도구가 백엔드에 무엇을 보내고 무엇을 돌려주는가다."""

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.settings = SimpleNamespace()

    def tool(self, **_kwargs: Any) -> Callable[[Any], Any]:
        return lambda function: function


class _FakeModel:
    """`mcp.types` 의 모델 자리(`ToolAnnotations` · `CallToolResult` · `TextContent`) —
    받은 칸을 그대로 든다. 자동 파이프라인 도구의 힌트 · 실패 꼴은 MCP 쪽 시험이 진짜
    라이브러리로 본다."""

    def __init__(self, **fields: Any) -> None:
        self.__dict__.update(fields)


def _load_server() -> Any:
    fake = types.ModuleType("mcp.server.fastmcp")
    fake.FastMCP = _FakeFastMCP  # type: ignore[attr-defined]
    fake.Context = object  # type: ignore[attr-defined]
    for name in ("mcp", "mcp.server"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["mcp.server.fastmcp"] = fake
    if "mcp.types" not in sys.modules:
        models = types.ModuleType("mcp.types")
        for name in ("CallToolResult", "TextContent", "ToolAnnotations"):
            setattr(models, name, _FakeModel)
        sys.modules["mcp.types"] = models
    spec = importlib.util.spec_from_file_location("mcp_server_under_test", SERVER_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = _load_server()


def _ctx(token: str) -> Any:
    """들어온 MCP HTTP 요청 흉내 — 서버는 그 헤더를 백엔드로 그대로 넘긴다."""
    request = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    return SimpleNamespace(request_context=SimpleNamespace(request=request))


class Bot:
    """기계 자격 하나로 도구를 부르는 손. **사람 세션이 아니라 PAT 로 붙는다.**"""

    def __init__(self, token: str) -> None:
        self.ctx = _ctx(token)

    def call(
        self, tool: Callable[..., Coroutine[Any, Any, Any]], *args: Any, **kw: Any
    ) -> Any:
        got = asyncio.run(tool(self.ctx, *args, **kw))
        if isinstance(got, dict) and "error" in got:
            raise ToolError(str(got["error"]))
        return got


class ToolError(RuntimeError):
    """도구가 돌려준 `{"error": ...}` — 서버의 말 그대로."""


def _uniq(base: str) -> str:
    # 6자리면 한 번의 전체 시험에서 만드는 수천 개끼리 부딪친다(2026-10-05, 409) — 12자리.
    return f"{base}_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def bot(client: TestClient, admin: Signed) -> Iterator[Bot]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("bot"), "scopes": ["read", "objects:write", "ontology:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    # 도구의 httpx 를 이 프로세스 안의 앱으로 돌린다. 진짜 HTTP 스택을 타되 소켓은 없다.
    server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)
    # 여러 행 넣기 · 묶음은 **작업**이라 도구가 `GET /api/jobs/{id}` 를 되풀이한다 — 시험에는
    # 워커 프로세스가 없으니 물을 때마다 한 바퀴 돌린다(그것이 곧 워커다).
    from app.modules.jobs import services as job_services

    original_get = server._get

    async def get_with_worker(ctx: Any, path: str, params: Any = None) -> Any:
        if path.startswith("/api/jobs/") and not path.endswith("/workers"):
            job_services.process_one("test-worker")
        return await original_get(ctx, path, params)

    server._get = get_with_worker
    try:
        yield Bot(made.json()["token"])
    finally:
        server._get = original_get
        server._TRANSPORT = None


def test_토큰이_없으면_서버의_말이_그대로_온다(client: TestClient) -> None:
    """**「인증 실패」 만 뜨면 무엇을 해야 하는지 알 수 없다** — 백엔드의 오류
    코드와 문구가 그대로 와야 README 의 표로 찾을 수 있다.

    401 은 결과가 아니라 **오류**로 온다 — HWAX 게이트웨이가 그 모양(`<METHOD> <경로> → HTTP
    401`)을 보고 위임 토큰을 다시 받는다(ADR 0028). 경로는 진짜 앱이 받은 그대로다."""
    server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)
    try:
        with pytest.raises(server.BackendUnauthorized) as caught:
            asyncio.run(server.ontology_schema(_ctx("")))
    finally:
        server._TRANSPORT = None
    assert str(caught.value).startswith("GET /api/ontology/schema → HTTP 401: [APP-AUTH-0100]")


def test_스키마부터_읽는다(bot: Bot) -> None:
    """**다른 도구를 부르기 전에 이것부터.** 무엇을 만들 수 있고 각 타입이 어떤
    값을 받는지가 여기 다 있다."""
    got = bot.call(server.ontology_schema)
    assert {"groups", "types", "relation_types", "data_types"} <= set(got)


def test_가이드가_먼저다(bot: Bot) -> None:
    """도구 설명이 「먼저 부르라」 고 하는 것이 실제로 읽혀야 한다 — 빠지면 AI 는
    도구 설명만으로 헤맨다."""
    got = bot.call(server.get_guide)
    assert got["topic"] == "overview" and "ontology_import" in got["content"]


def test_정의를_넣고_객체를_채운다(bot: Bot) -> None:
    slug = _uniq("mach")
    schema = {
        "types": [
            {
                "slug": slug,
                "label": "설비",
                "key_policy": "required",
                "properties": [
                    {
                        "key": "power",
                        "label": "출력",
                        "data_type": "number",
                        "unit": "kW",
                        "min_value": 0,
                        "max_value": 500,
                    },
                ],
            }
        ]
    }

    # **기본은 미리 보기다.** 아무것도 안 바뀐다.
    plan = bot.call(server.ontology_import, schema)
    assert plan["applied"] is False
    assert all(t["slug"] != slug for t in bot.call(server.ontology_schema)["types"])

    done = bot.call(server.ontology_import, schema, apply=True)
    assert done["applied"] is True
    assert done["snapshot_id"], "되돌릴 자리가 남아야 한다"

    made = bot.call(
        server.object_create, slug, label="1호기", key="M-001", properties={"power": 15}
    )
    assert made["properties"]["power"] == 15

    listed = bot.call(server.objects_list, slug, q="1호기")
    assert [one["label"] for one in listed["items"]] == ["1호기"]

    got = bot.call(server.object_get, slug, made["id"])
    assert got["object"]["key"] == "M-001"
    assert [p["key"] for p in got["properties_schema"]] == ["power"]


def test_서버가_막는_것을_그대로_전한다(bot: Bot) -> None:
    """**규칙이 두 벌이 아니다.** MCP 가 통과시키면 「MCP 로는 되는데 화면에서는
    안 되는」 상태가 되고, 그때 어느 쪽이 맞는지 알 방법이 없다.

    그리고 **서버의 말을 그대로 전한다** — 오류 문구에 무엇을 고쳐야 하는지가
    적혀 있고, 여기서 고쳐 쓰면 그것을 잃는다.
    """
    slug = _uniq("mach")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "설비",
                    "properties": [
                        {
                            "key": "power",
                            "label": "출력",
                            "data_type": "number",
                            "unit": "kW",
                            "min_value": 0,
                            "max_value": 500,
                        }
                    ],
                }
            ]
        },
        apply=True,
    )

    with pytest.raises(ToolError) as over:
        bot.call(server.object_create, slug, label="터빈", properties={"power": 9000})
    assert "kW" in str(over.value) and "9000" in str(over.value)

    with pytest.raises(ToolError) as unknown:
        bot.call(server.object_create, slug, label="터빈", properties={"없는키": 1})
    assert "정의되지 않은 속성" in str(unknown.value)


def test_부분_수정은_다른_속성을_안_건드린다(bot: Bot) -> None:
    slug = _uniq("mach")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "설비",
                    "properties": [
                        {"key": "power", "label": "출력", "data_type": "number"},
                        {"key": "memo", "label": "메모", "data_type": "text"},
                    ],
                }
            ]
        },
        apply=True,
    )
    made = bot.call(
        server.object_create, slug, label="1호기", properties={"power": 10, "memo": "점검함"}
    )
    patched = bot.call(server.object_update, slug, made["id"], properties={"power": 20})
    assert patched["properties"] == {"power": 20, "memo": "점검함"}


def _stage_type(bot: Bot) -> str:
    """칸 하나(`stage` 단계)만 있는 부품 타입."""
    slug = _uniq("part")
    stage = {"key": "stage", "label": "단계", "data_type": "text"}
    bot.call(
        server.ontology_import,
        {"types": [{"slug": slug, "label": "부품", "properties": [stage]}]},
        apply=True,
    )
    return slug


def test_고치기가_거절되면_별칭도_그대로고_별칭만_거절되면_저장된_칸을_함께_말한다(
    client: TestClient, admin: Signed, bot: Bot
) -> None:
    """2026-12-19 점검 B6 — 진짜 앱에서. 읽은 뒤 남이 고친 객체에 낡은 `base_updated_at` 으로
    단계와 별칭을 함께 보내면 고치기(PATCH)는 409(OBJECTS-0162)인데 별칭(PUT)은 저장됐고,
    도구는 그 답(옛 단계가 든 객체)을 오류 없이 돌려줬다. 별칭만 거절되면 저장된 단계가
    가려졌다."""
    slug = _stage_type(bot)
    bolt = bot.call(server.object_create, slug, label="BT-2041", properties={"stage": "양산"})
    read_at = bolt["updated_at"]
    person = client.patch(
        f"/api/objects/{slug}/{bolt['id']}",
        json={"description": "그 사이 사람이 화면에서 수정"},
        headers=admin.headers,
    )
    assert person.status_code == 200, person.text

    got = asyncio.run(
        server.object_update(
            bot.ctx,
            slug,
            bolt["id"],
            properties={"stage": "단종"},
            aliases=["BT2041"],
            base_updated_at=read_at,
        )
    )
    assert "OBJECTS-0162" in str(got.get("error")), got
    now = bot.call(server.object_get, slug, bolt["id"])["object"]
    assert now["properties"]["stage"] == "양산"
    assert now["aliases"] == [], "거절된 고치기와 함께 보낸 별칭이 저장됐다"

    # 별칭만 거절 — 같은 타입의 다른 객체가 이미 쓰는 별칭.
    other = bot.call(server.object_create, slug, label="BT-2042")
    bot.call(server.object_update, slug, other["id"], aliases=["BT2041"])
    got = asyncio.run(
        server.object_update(
            bot.ctx, slug, bolt["id"], properties={"stage": "단종"}, aliases=["BT2041"]
        )
    )
    assert "OBJECTS-0080" in str(got.get("error")), got
    assert got["saved"]["properties"]["stage"] == "단종"
    assert "별칭만 거절" in got["note"]
    now = bot.call(server.object_get, slug, bolt["id"])["object"]
    assert now["properties"]["stage"] == "단종" and now["aliases"] == []


def test_멱등_키는_서버와_같은_모양으로_보내기_전에_본다(bot: Bot) -> None:
    """2026-12-19 점검 B11 — 진짜 앱에서. 도구 설명의 예시대로 한글 키를 달면 요청이 나가기도
    전에 httpx 가 `UnicodeEncodeError` 로 깨져, 서버의 안내(OBJECTS-0170)조차 못 받았다. 이제
    도구가 서버와 같은 모양으로 미리 보고 읽을 수 있는 오류를 돌려주며, 아무것도 안 만든다."""
    from app.modules.objects import idempotency

    # 규칙이 두 벌이 아니다 — 모양이 갈리면 도구가 막거나 서버가 막는 키가 생긴다.
    assert server._IDEMPOTENCY_KEY_SHAPE.pattern == idempotency._KEY_SHAPE.pattern
    slug = _stage_type(bot)
    for bad in ("점검기록-2026-12-19-1", "test record 1"):
        got = asyncio.run(
            server.object_create(bot.ctx, slug, label="12월 19일 점검", idempotency_key=bad)
        )
        assert "idempotency_key" in str(got.get("error")), got
    assert bot.call(server.objects_list, slug)["total"] == 0

    key = f"test-record-{uuid.uuid4().hex[:8]}"
    first = bot.call(server.object_create, slug, label="12월 19일 점검", idempotency_key=key)
    again = bot.call(server.object_create, slug, label="12월 19일 점검", idempotency_key=key)
    assert again["id"] == first["id"]


def test_이을_때_근거를_남긴다(bot: Bot) -> None:
    """**근거 없는 연결은 시간이 지나면 아무도 못 믿는다** — 기계가 이은 것이면
    더 그렇다."""
    machine, site = _uniq("mach"), _uniq("site")
    relation = _uniq("installed")
    bot.call(
        server.ontology_import,
        {
            "types": [{"slug": machine, "label": "설비"}, {"slug": site, "label": "현장"}],
            "relation_types": [
                {
                    "slug": relation,
                    "label": "설치",
                    "src_type_slugs": [machine],
                    "dst_type_slugs": [site],
                }
            ],
        },
        apply=True,
    )
    m = bot.call(server.object_create, machine, label="1호기")
    s = bot.call(server.object_create, site, label="부산")
    bot.call(
        server.relation_add, machine, m["id"], relation, s["id"], evidence_note="설치 대장 3쪽"
    )

    got = bot.call(server.object_get, machine, m["id"])
    assert [(r["label"], r["object_label"], r["evidence_note"]) for r in got["related"]] == [
        ("설치", "부산", "설치 대장 3쪽")
    ]


def test_여러_행은_계획이_먼저고_전부_아니면_무다(bot: Bot) -> None:
    """**한 행이라도 오류면 아무것도 안 넣는다.** 절반만 들어간 파일은 어느 절반인지
    아무도 모른다."""
    slug = _uniq("mach")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "설비",
                    "key_policy": "required",
                    "properties": [
                        {
                            "key": "power",
                            "label": "출력",
                            "data_type": "number",
                            "max_value": 500,
                        }
                    ],
                }
            ]
        },
        apply=True,
    )
    rows: list[dict[str, Any]] = [
        {"key": "M-001", "label": "1호기", "power": 10},
        {"key": "M-002", "label": "2호기", "power": 9000},
    ]
    # 작업이 된다 — 도구는 끝나기를 기다렸다가 계획을 돌려준다. 아직 아무것도 안 들어갔다.
    seen = bot.call(server.objects_import, slug, rows)
    assert seen["status"] == "done" and "job_apply" not in seen["next"]
    plan = seen["result"]
    assert plan["applied"] is False
    assert [r["action"] for r in plan["rows"]] == ["create", "error"]

    # 오류가 있는 계획은 적용 작업 자체가 안 만들어진다.
    with pytest.raises(ToolError, match="JOBS-0011"):
        bot.call(server.job_apply, seen["job_id"])
    assert bot.call(server.objects_list, slug)["items"] == []

    rows[1]["power"] = 20
    planned = bot.call(server.objects_import, slug, rows)
    assert "job_apply" in planned["next"]
    done = bot.call(server.job_apply, planned["job_id"])
    assert done["status"] == "done" and done["result"]["applied"] is True
    assert {o["key"] for o in bot.call(server.objects_list, slug)["items"]} == {
        "M-001",
        "M-002",
    }
    assert bot.call(server.job_status, planned["job_id"])["status"] == "done"
    listed = bot.call(server.jobs_list)
    assert any(one["job_id"] == done["job_id"] for one in listed["items"])


def test_읽기_토큰으로는_못_쓴다(client: TestClient, admin: Signed) -> None:
    """범위를 셋으로 가른 이유 — 한 범위로 묶으면 「객체만 넣게」 하려던 토큰이
    **타입까지 지울 수 있다.**"""
    made = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("reader"), "scopes": ["read"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    server._TRANSPORT = httpx.ASGITransport(app=fastapi_app)
    try:
        reader = Bot(made.json()["token"])
        assert "types" in reader.call(server.ontology_schema)
        with pytest.raises(ToolError) as denied:
            reader.call(server.ontology_import, {"types": []}, apply=True)
        assert "ontology:write" in str(denied.value)
    finally:
        server._TRANSPORT = None


def test_읽기가_화면과_대칭이다(bot: Bot) -> None:
    """조건 거르기·이력·가리키는 것·품질 — 화면이 보는 것을 MCP 도 본다. 한쪽만 보이면
    「화면에서는 보이는데 도구로는 못 찾는」 상태가 되고, 모델은 없다고 답한다."""
    slug = _uniq("mach")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "설비",
                    "key_policy": "required",
                    "properties": [{"key": "power", "label": "출력", "data_type": "number"}],
                }
            ]
        },
        apply=True,
    )
    small = bot.call(
        server.object_create, slug, label="1호기", key="M-1", properties={"power": 5}
    )
    bot.call(server.object_create, slug, label="2호기", key="M-2", properties={"power": 50})

    strong = bot.call(
        server.objects_list,
        slug,
        conditions=[{"field": "power", "op": "gte", "value": "10"}],
    )
    assert [one["key"] for one in strong["items"]] == ["M-2"]

    bot.call(server.object_update, slug, small["id"], properties={"power": 7})
    history = bot.call(server.object_history, slug, small["id"])
    first = history["items"][0]
    assert first["kind"] == "object" and "properties.power" in first["changes"]
    # 쪽으로 온다 — 수가 먼저 오고, 더 오래된 기록은 `next_before` 로 넘긴다.
    assert history["total"] == 2 and history["counts"] == {"object": 2, "relation": 0}
    page = bot.call(server.object_history, slug, small["id"], limit=1, kind="object")
    assert len(page["items"]) == 1 and page["next_before"] == page["items"][0]["id"]
    older = bot.call(server.object_history, slug, small["id"], before=page["next_before"])
    assert [one["action"] for one in older["items"]] == ["object.create"]
    assert older["next_before"] is None

    refs = bot.call(server.object_references, slug, small["id"])
    assert refs["property_refs"] == [] and refs["relations"] == []

    report = bot.call(server.quality_report, kind="orphan")
    assert "findings" in report


def test_통계와_다른_타입의_칸을_도구로도_센다(bot: Bot) -> None:
    """「개발사 국가별 툴 수」 — 목록을 전부 받아 세게 두면 쪽 상한에서 틀린다. 화면의
    통계와 **같은 서버의 셈**을 도구가 받아야 모델의 답과 화면의 숫자가 같다."""
    company, tool = _uniq("company"), _uniq("tool")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": company,
                    "label": "기업",
                    "properties": [
                        {
                            "key": "country",
                            "label": "국가",
                            "data_type": "enum",
                            "enum_options": ["미국", "한국"],
                        }
                    ],
                },
                {
                    "slug": tool,
                    "label": "툴",
                    "properties": [
                        {
                            "key": "vendor",
                            "label": "개발사",
                            "data_type": "object_ref",
                            "ref_type_slug": company,
                        }
                    ],
                },
            ]
        },
        apply=True,
    )
    us = bot.call(
        server.object_create, company, label="미국사", properties={"country": "미국"}
    )
    kr = bot.call(
        server.object_create, company, label="한국사", properties={"country": "한국"}
    )
    for label, vendor in (("툴1", us), ("툴2", us), ("툴3", kr)):
        bot.call(server.object_create, tool, label=label, properties={"vendor": vendor["id"]})

    fields = {one["field"]: one for one in bot.call(server.object_fields, tool)}
    assert fields["ref.vendor.country"]["label"] == "개발사 › 국가"

    found = bot.call(server.objects_summary, tool, group_by="ref.vendor.country")
    assert {one["label"]: one["count"] for one in found["buckets"]} == {"미국": 2, "한국": 1}
    assert found["total"] == 3 and found["overlap"] is False

    # **거르기가 목록과 같다** — 같은 조건이면 total 이 같다.
    american = [{"field": "ref.vendor.country", "op": "eq", "value": "미국"}]
    narrowed = bot.call(server.objects_summary, tool, group_by="status", conditions=american)
    listed = bot.call(server.objects_list, tool, conditions=american)
    assert narrowed["total"] == listed["total"] == 2


def test_인터페이스로_여러_타입을_한_번에_읽고_쓰기는_타입으로_한다(bot: Bot) -> None:
    """「설비 중 한국산」 — 시험장비 · 계측기를 따로 묻고 더하게 두면 하나를 빠뜨린다. 화면의
    인터페이스 목록과 **같은 서버의 범위**를 도구가 받는다(ADR 0006)."""
    equip, tester, meter = _uniq("equip"), _uniq("tester"), _uniq("meter")
    bot.call(
        server.ontology_import,
        {
            "interfaces": [
                {
                    "slug": equip,
                    "label": "설비",
                    "properties": [
                        {
                            "key": "country",
                            "label": "국가",
                            "data_type": "enum",
                            "enum_options": ["KR", "US"],
                        }
                    ],
                }
            ],
            "types": [
                {"slug": tester, "label": "시험장비", "interface_slugs": [equip]},
                {"slug": meter, "label": "계측기", "interface_slugs": [equip]},
            ],
        },
        apply=True,
    )
    bot.call(server.object_create, tester, label="시험기", properties={"country": "KR"})
    bot.call(server.object_create, meter, label="계측기", properties={"country": "KR"})
    bot.call(server.object_create, meter, label="수입 계측기", properties={"country": "US"})

    korean = [{"field": "country", "op": "eq", "value": "KR"}]
    listed = bot.call(server.objects_list, equip, conditions=korean)
    assert {(one["label"], one["type_slug"]) for one in listed["items"]} == {
        ("시험기", tester),
        ("계측기", meter),
    }
    by_type = bot.call(server.objects_summary, equip, group_by="type")
    assert {one["label"]: one["count"] for one in by_type["buckets"]} == {
        "시험장비": 1,
        "계측기": 2,
    }
    # **쓰기는 타입으로** — 어느 타입에 넣을지 서버가 짐작하지 않는다.
    with pytest.raises(ToolError, match="OBJECTS-0092"):
        bot.call(server.object_create, equip, label="새 설비")


def test_묶음을_도구로_미리_본다(bot: Bot) -> None:
    """AI 가 만든 묶음이 어떻게 들어갈지 **스스로** 확인하는 자리 — 아무것도 안 남는다."""
    slug = _uniq("memo")
    bundle = {
        "ontology": {"types": [{"slug": slug, "label": "메모", "properties": []}]},
        "objects": [{"type_slug": slug, "rows": [{"label": "첫 메모"}]}],
    }
    seen = bot.call(server.bundle_import, bundle)
    assert seen["status"] == "done", seen
    result = seen["result"]
    assert result["ok"] is True and result["applied"] is False
    assert result["counts"]["objects_create"] == 1
    with pytest.raises(ToolError):
        bot.call(server.objects_list, slug)


def test_이름은_해소하고_쓴다(bot: Bot) -> None:
    """**AI 는 첫 줄을 집는다 — 틀린 줄도 첫 줄이면 집는다.** 그래서 이름으로 가리키는
    자리에는 목록이 아니라 판정을 준다."""
    slug = _uniq("vendor")
    bot.call(
        server.ontology_import,
        {"types": [{"slug": slug, "label": "공급사", "key_policy": "optional"}]},
        apply=True,
    )
    ansys = bot.call(server.object_create, slug, label="Ansys", key="V-001")
    bot.call(server.object_create, slug, label="Ansys Korea")

    exact = bot.call(server.object_resolve, slug, "V-001")
    assert exact["match"] == "exact" and exact["object"]["id"] == ansys["id"]

    # 포함으로 둘이 걸린다 — 하나를 고르지 않는다.
    many = bot.call(server.object_resolve, slug, "Ans")
    assert many["match"] == "candidates" and many["object"] is None
    assert {one["label"] for one in many["candidates"]} == {"Ansys", "Ansys Korea"}

    assert bot.call(server.object_resolve, slug, "없는회사")["match"] == "none"


def test_빈_목록에는_이유가_붙는다(bot: Bot) -> None:
    """0건을 「없다」 로 읽으면 사람은 없는 것을 새로 만든다. 무엇 때문에 0건인지
    **목록과 같은 응답에** 붙어야 모델이 그것을 읽는다."""
    slug = _uniq("part")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "부품",
                    "key_policy": "optional",
                    "properties": [{"key": "grade", "label": "등급", "data_type": "text"}],
                }
            ]
        },
        apply=True,
    )

    empty = bot.call(server.objects_list, slug)
    assert empty["total"] == 0
    assert empty["diagnosis"]["reason"] == "empty_type"

    bot.call(server.object_create, slug, label="볼트", properties={"grade": "A"})
    bot.call(server.object_create, slug, label="너트")  # 등급이 비어 있다

    narrow = bot.call(
        server.objects_list,
        slug,
        conditions=[{"field": "grade", "op": "eq", "value": "Z"}],
    )
    assert narrow["total"] == 0
    found = narrow["diagnosis"]
    assert found["reason"] == "filters" and found["type_total"] == 2
    # 「조건에 안 맞음」 과 「값이 없음」 을 가른다.
    assert found["filters"][0]["remaining"] == 2
    assert found["filters"][0]["unknown"] == 1

    # 있으면 진단은 안 붙는다 — 덤이 답을 가리지 않는다.
    assert "diagnosis" not in bot.call(server.objects_list, slug)


def test_타입을_모르면_search_부서를_모르면_whoami(bot: Bot) -> None:
    """`objects_list` 도 `object_resolve` 도 타입이 필수다 — 타입을 모르는 물음의 첫 걸음이
    없으면 모델은 스키마를 읽고 타입마다 돈다. 부서도 같다 — 짐작해 넣으면 거절되거나
    엉뚱한 부서 것이 된다."""
    vendor = _uniq("vendor")
    bot.call(
        server.ontology_import,
        {"types": [{"slug": vendor, "label": "공급사", "key_policy": "optional"}]},
        apply=True,
    )
    me = bot.call(server.whoami)
    assert me["home_workspace_slug"] and isinstance(me["memberships"], list)

    # **고유한 말로 찾는다.** 「ansys」 로 찾으면 다른 시험들이 남긴 「ANSYS Inc.」 들이 이름순
    # 상한(20줄) 안을 먼저 채워 이 줄이 밀려난다 — 시험 DB 를 스위트가 함께 쓰므로 수가 변한다.
    label = f"Ansys {vendor}"
    bot.call(
        server.object_create,
        vendor,
        label=label,
        workspace_slug=me["home_workspace_slug"],
    )
    found = bot.call(server.search, vendor)
    assert any(t["type_slug"] == vendor and t["count"] == 1 for t in found["types"])
    assert any(one["label"] == label for one in found["items"])


def test_잘못_이은_관계는_고치고_끊는다(bot: Bot) -> None:
    """잇기만 되고 고치지도 끊지도 못하면, 틀리게 이은 것을 되돌리려고 사람이 화면으로
    가야 한다 — 그 사이 그 선은 「맞는 선」 으로 읽힌다."""
    machine, site = _uniq("mach"), _uniq("site")
    relation = _uniq("installed")
    bot.call(
        server.ontology_import,
        {
            "types": [{"slug": machine, "label": "설비"}, {"slug": site, "label": "현장"}],
            "relation_types": [
                {
                    "slug": relation,
                    "label": "설치",
                    "src_type_slugs": [machine],
                    "dst_type_slugs": [site],
                }
            ],
        },
        apply=True,
    )
    m = bot.call(server.object_create, machine, label="1호기")
    s = bot.call(server.object_create, site, label="부산")
    bot.call(server.relation_add, machine, m["id"], relation, s["id"], evidence_note="추정")
    rid = bot.call(server.object_get, machine, m["id"])["related"][0]["relation_id"]

    fixed = bot.call(
        server.relation_update, machine, m["id"], rid, evidence_note="설치 대장 3쪽"
    )
    assert fixed["evidence_note"] == "설치 대장 3쪽"

    cut = bot.call(server.relation_remove, machine, m["id"], rid)
    assert cut["ok"] is True  # 204 를 빈 문자열로 흘리지 않는다
    assert bot.call(server.object_get, machine, m["id"])["related"] == []


def test_한_칸_일괄_수정은_계획_먼저고_묶음으로_되돌린다(bot: Bot) -> None:
    part = _uniq("part")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "key_policy": "optional",
                    "properties": [{"key": "grade", "label": "등급", "data_type": "text"}],
                }
            ]
        },
        apply=True,
    )
    ids = [
        bot.call(server.object_create, part, label=name, properties={"grade": "A"})["id"]
        for name in ("볼트", "너트")
    ]

    plan = bot.call(server.bulk_edit, part, ids, "properties.grade", "B")
    assert plan["applied"] is False
    assert {row["action"] for row in plan["rows"]} == {"change"}

    done = bot.call(server.bulk_edit, part, ids, "properties.grade", "B", apply=True)
    assert done["applied"] is True and done["batch_id"]
    assert bot.call(server.object_get, part, ids[0])["object"]["properties"]["grade"] == "B"

    back = bot.call(server.bulk_edit_undo, part, done["batch_id"], apply=True)
    assert back["applied"] is True
    assert bot.call(server.object_get, part, ids[0])["object"]["properties"]["grade"] == "A"


def test_트리와_감사_기록을_도구로도_본다(bot: Bot) -> None:
    part = _uniq("part")
    bot.call(
        server.ontology_import,
        {"types": [{"slug": part, "label": "부품", "key_policy": "optional"}]},
        apply=True,
    )
    # 트리 관계가 안 정해진 타입은 빈 트리 — 오류가 아니다.
    assert bot.call(server.object_tree, part) == {
        "nodes": [],
        "orphan_count": 0,
        "as_of": None,
    }

    bot.call(server.object_create, part, label="볼트")
    recent = bot.call(server.audit_recent, action="object.create", limit=5)
    assert recent["total"] >= 1
    assert recent["items"][0]["action"] == "object.create"


def test_유효_기간을_도구로_적고_기준일로_읽는다(bot: Bot) -> None:
    """「3월 1일부터 A1 이 A2 로 바뀜」 — 도구로 기간을 적고(ADR 0039), 트리 · 길 · 롤업 ·
    상세가 기준일로 그 날의 구성을 읽는다. 기본은 오늘이다."""
    part, bom = _uniq("part"), _uniq("bom")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "key_policy": "optional",
                    "properties": [{"key": "w", "label": "무게", "data_type": "number"}],
                }
            ],
            "relation_types": [
                {
                    "slug": bom,
                    "label": "구성",
                    "inverse_label": "구성품",
                    "transitive": True,
                    "acyclic": True,
                    "effectivity": True,
                    "src_type_slugs": [part],
                    "dst_type_slugs": [part],
                }
            ],
        },
        apply=True,
    )
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "list_view": {
                        "tree": {"relation": bom, "parent": "dst"},
                        "rollups": [{"property": "w", "fn": "sum"}],
                    },
                }
            ]
        },
        apply=True,
    )
    schema = bot.call(server.ontology_schema)
    kind = next(one for one in schema["relation_types"] if one["slug"] == bom)
    assert kind["effectivity"] is True

    top = bot.call(server.object_create, part, label="제품")
    old = bot.call(server.object_create, part, label="A1", properties={"w": 1})
    new = bot.call(server.object_create, part, label="A2", properties={"w": 2})
    bot.call(
        server.relation_add,
        part,
        old["id"],
        bom,
        top["id"],
        evidence_note="ECO-1",
        valid_to="2026-03-01",
    )
    added = bot.call(
        server.relation_add,
        part,
        new["id"],
        bom,
        top["id"],
        evidence_note="ECO-1",
        valid_from="2026-03-01",
    )
    assert added["valid_from"] == "2026-03-01" and added["valid_to"] is None

    def children(as_of: str) -> set[str]:
        tree = bot.call(server.object_tree, part, parent=top["id"], as_of=as_of)
        assert tree["as_of"] == as_of
        return {one["label"] for one in tree["nodes"]}

    assert children("2026-02-15") == {"A1"}
    assert children("2026-04-15") == {"A2"}

    feb = bot.call(server.graph_path, old["id"], top["id"], as_of="2026-02-15")
    assert feb["found"] is True and feb["edges"][0]["valid_to"] == "2026-03-01"
    assert (
        bot.call(server.graph_path, old["id"], top["id"], as_of="2026-04-15")["found"] is False
    )
    rollup = bot.call(server.object_rollup, part, top["id"], as_of="2026-02-15")
    assert rollup[0]["value"] == 1

    # 오늘(2026-03-01 뒤)의 상세에는 A2 만, 지난 선까지 보면 A1 이 `past` 로.
    now = bot.call(server.object_get, part, top["id"])
    assert {one["object_label"] for one in now["related"]} == {"A2"}
    every = bot.call(server.object_get, part, top["id"], all_periods=True)
    states = {one["object_label"]: one["period_state"] for one in every["related"]}
    assert states == {"A1": "past", "A2": "current"}

    # 기간만 고친다 — 빈 글자는 그쪽 끝을 연다.
    fixed = bot.call(
        server.relation_update,
        part,
        new["id"],
        added["relation_id"],
        valid_to="2027-01-01",
    )
    assert fixed["valid_to"] == "2027-01-01" and fixed["valid_from"] == "2026-03-01"
    opened = bot.call(
        server.relation_update, part, new["id"], added["relation_id"], valid_to=""
    )
    assert opened["valid_to"] is None

    # 겹치는 기간은 서버가 막는다 — 도구가 그 말을 그대로 전한다.
    with pytest.raises(ToolError, match="겹치는"):
        bot.call(server.relation_add, part, new["id"], bom, top["id"], valid_from="2026-06-01")


def test_수량_칸을_정의하고_전개를_도구로_본다(bot: Bot) -> None:
    """BOM 전개(ADR 0040) — 정의 파일 하나로 관계 속성과 수량 칸을 함께 적고, 관계마다 수량을
    싣고, `object_explode` 가 경로 따라 곱한다. 롤업의 수량 반영도 같은 수다."""
    part, bom = _uniq("part"), _uniq("bom")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "key_policy": "optional",
                    "properties": [{"key": "w", "label": "무게", "data_type": "number"}],
                }
            ],
            "relation_types": [
                {
                    "slug": bom,
                    "label": "구성",
                    "transitive": True,
                    "acyclic": True,
                    "quantity_key": "qty",
                    "src_type_slugs": [part],
                    "dst_type_slugs": [part],
                    "properties": [{"key": "qty", "label": "수량", "data_type": "number"}],
                }
            ],
        },
        apply=True,
    )
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": part,
                    "label": "부품",
                    "list_view": {
                        "tree": {"relation": bom, "parent": "dst"},
                        "rollups": [{"property": "w", "fn": "sum", "weighted": True}],
                    },
                }
            ]
        },
        apply=True,
    )
    kind = next(
        one for one in bot.call(server.ontology_schema)["relation_types"] if one["slug"] == bom
    )
    assert kind["quantity_key"] == "qty"
    assert [one["key"] for one in kind["properties"]] == ["qty"]

    made = {
        name: bot.call(server.object_create, part, label=name, properties=props)
        for name, props in (("P", {}), ("A", {}), ("BOLT", {"w": 0.5}))
    }
    for child, parent, qty in (("A", "P", 2), ("BOLT", "A", 3)):
        bot.call(
            server.relation_add,
            part,
            made[child]["id"],
            bom,
            made[parent]["id"],
            evidence_note="도면",
            properties={"qty": qty},
        )

    found = bot.call(server.object_explode, part, made["P"]["id"])
    assert {one["label"]: one["total"] for one in found["lines"]} == {"A": 2, "BOLT": 6}
    assert found["quantity_key"] == "qty" and found["totals"]["missing"] == 0
    used = bot.call(server.object_explode, part, made["BOLT"]["id"], mode="where_used")
    assert [(one["label"], one["total"]) for one in used["tops"]] == [("P", 6)]
    rollup = bot.call(server.object_rollup, part, made["P"]["id"])
    assert rollup[0]["weighted"] is True and rollup[0]["value"] == 3

    # 숫자 아닌 칸을 수량 칸으로 — 계획이 막는다(서버의 말 그대로).
    plan = bot.call(
        server.ontology_import,
        {
            "relation_types": [
                {
                    "slug": bom,
                    "label": "구성",
                    "quantity_key": "memo",
                    "properties": [{"key": "memo", "label": "메모", "data_type": "text"}],
                }
            ]
        },
    )
    assert any("숫자 관계 속성" in one for one in plan["errors"])


def test_선의_칸으로_거르고_이어진_칸을_한_번에_싣는다(bot: Bot) -> None:
    """ADR 0043 — `object_fields` 가 선의 칸 주소(`edge: true`)를 주고, 같은 `edge` 번호로 묶은
    조건만 같은 선 하나에서 맞는다. 상대의 값은 `columns` 로 한 번에 — 줄마다 `object_get` 하지
    않는다."""
    part, product, bom = _uniq("part"), _uniq("prod"), _uniq("bom")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {"slug": part, "label": "부품", "key_policy": "optional"},
                {"slug": product, "label": "제품", "key_policy": "optional"},
            ],
            "relation_types": [
                {
                    "slug": bom,
                    "label": "구성품",
                    "src_type_slugs": [product],
                    "dst_type_slugs": [part],
                    "properties": [{"key": "qty", "label": "수량", "data_type": "number"}],
                }
            ],
        },
        apply=True,
    )
    parts = {name: bot.call(server.object_create, part, label=name) for name in ("X", "Y")}
    products = {
        name: bot.call(server.object_create, product, label=name) for name in ("P1", "P2")
    }
    for src, dst, qty in (("P1", "X", 1), ("P1", "Y", 5), ("P2", "X", 4)):
        bot.call(
            server.relation_add,
            product,
            products[src]["id"],
            bom,
            parts[dst]["id"],
            evidence_note="BOM",
            properties={"qty": qty},
        )
    fields = {one["field"]: one for one in bot.call(server.object_fields, product)}
    assert fields[f"out.{bom}~qty"]["edge"] is True
    x = parts["X"]["id"]
    loose = [
        {"field": f"out.{bom}", "op": "eq", "value": x},
        {"field": f"out.{bom}~qty", "op": "gte", "value": "4"},
    ]
    listed = bot.call(server.objects_list, product, conditions=loose)
    assert sorted(one["label"] for one in listed["items"]) == ["P1", "P2"]
    tight = [{**one, "edge": 1} for one in loose]
    listed = bot.call(server.objects_list, product, conditions=tight)
    assert [one["label"] for one in listed["items"]] == ["P2"]

    listed = bot.call(
        server.objects_list, product, columns=[f"out.{bom}.label", f"out.{bom}~qty"]
    )
    p1 = listed["linked"][products["P1"]["id"]]
    assert [one["label"] for one in p1[f"out.{bom}.label"]["values"]] == ["X", "Y"]
    assert sorted(one["value"] for one in p1[f"out.{bom}~qty"]["values"]) == [1, 5]
    assert [one["field"] for one in listed["linked_columns"]] == [
        f"out.{bom}.label",
        f"out.{bom}~qty",
    ]


def test_계보를_정의하고_낡음을_도구로_보고_다시_고정한다(
    client: TestClient, manager: Signed, bot: Bot
) -> None:
    """계보(ADR 0041) — 정의 파일 하나로 개정 칸과 계보 종류를 세우고, 도구로 이은 선에 고정이
    박힌다. 원천의 개정이 바뀌면 파생물이 바로 낡고 그 아래가 위에서 낡는다. 다시 고정은 그
    객체의 원천 선만 옮긴다 — **위에서 낡음은 그 객체를 다시 고정해도 안 풀리고**, 원천부터
    풀면 함께 풀린다."""
    cad, mesh, result, made = _uniq("cad"), _uniq("mesh"), _uniq("result"), _uniq("made")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": cad,
                    "label": "도면",
                    "key_policy": "optional",
                    "revision_key": "rev",
                    "properties": [{"key": "rev", "label": "개정", "data_type": "text"}],
                },
                {"slug": mesh, "label": "메시", "key_policy": "optional"},
                {"slug": result, "label": "결과", "key_policy": "optional"},
            ],
            "relation_types": [
                {
                    "slug": made,
                    "label": "만든 것",
                    "lineage_source": "src",
                    "src_type_slugs": [cad, mesh],
                    "dst_type_slugs": [mesh, result],
                }
            ],
        },
        apply=True,
    )
    schema = bot.call(server.ontology_schema)
    assert (
        next(one for one in schema["relation_types"] if one["slug"] == made)["lineage_source"]
        == "src"
    )
    assert next(one for one in schema["types"] if one["slug"] == cad)["revision_key"] == "rev"

    drawing = bot.call(server.object_create, cad, label="브래킷", properties={"rev": "B"})
    grid = bot.call(server.object_create, mesh, label="M-12")
    run = bot.call(server.object_create, result, label="R-7")
    bot.call(server.relation_add, cad, drawing["id"], made, grid["id"], evidence_note="메싱")
    bot.call(server.relation_add, mesh, grid["id"], made, run["id"], evidence_note="해석")

    # 맺는 순간 원천의 지금 개정이 박힌다 — 맺기만 해서는 안 낡는다.
    fresh = bot.call(server.object_lineage, mesh, grid["id"])
    assert fresh["state"] == "fresh" and made in fresh["kinds"]
    assert [(one["source"]["label"], one["pinned_revision"]) for one in fresh["up"]] == [
        ("브래킷", "B")
    ]

    bot.call(server.object_update, cad, drawing["id"], properties={"rev": "C"})
    direct = bot.call(server.object_lineage, mesh, grid["id"])
    assert direct["state"] == "direct", direct
    assert any("B → C" in one for one in direct["reasons"]), direct["reasons"]
    below = bot.call(server.object_lineage, result, run["id"])
    assert below["state"] == "upstream", below
    top = bot.call(server.object_lineage, cad, drawing["id"])
    assert top["impact"] == {"derived": 2, "stale": 2}

    # 「낡은 것만」 은 목록의 조건 — 응답이 낡은 줄을 표시한다.
    stale = bot.call(
        server.objects_list,
        result,
        conditions=[{"field": "lineage", "op": "eq", "value": "stale"}],
    )
    assert [one["id"] for one in stale["items"]] == [run["id"]]
    assert stale["lineage"] == {run["id"]: "upstream"}
    only_direct = bot.call(
        server.objects_list,
        result,
        conditions=[{"field": "lineage", "op": "eq", "value": "direct"}],
    )
    assert only_direct["total"] == 0

    # 고칠 수 없는 사람은 다시 고정도 못 한다(전역 객체 — 시스템 관리자만).
    token = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("mgr"), "scopes": ["read", "objects:write"]},
        headers=manager.headers,
    )
    assert token.status_code == 201, token.text
    with pytest.raises(ToolError, match="OBJECTS-0134"):
        Bot(token.json()["token"]).call(server.lineage_repin, mesh, grid["id"])

    # 아래(결과)를 다시 고정해도 위에서 낡음은 안 풀린다 — 그 선은 낡지 않았다.
    kept = bot.call(server.lineage_repin, result, run["id"], note="결과는 그대로")
    assert kept["changed"] == [] and kept["unchanged"] == 1
    assert kept["lineage"]["state"] == "upstream"

    # 원천 쪽(메시)을 「영향 없음 확인」 — 고른 선의 고정이 지금 개정으로 옮겨진다.
    line = direct["up"][0]
    fixed = bot.call(
        server.lineage_repin,
        mesh,
        grid["id"],
        relation_ids=[line["relation_id"]],
        basis="checked",
        note="하중 경로 무관",
    )
    assert [
        (one["before"]["revision"], one["after"]["revision"]) for one in fixed["changed"]
    ] == [("B", "C")]
    assert fixed["lineage"]["state"] == "fresh"
    # 메시 자체는 안 바뀌었으니 그 아래도 함께 풀린다.
    assert bot.call(server.object_lineage, result, run["id"])["state"] == "fresh"

    # 사람이 말한 근거가 감사에 남는다.
    logged = bot.call(server.audit_recent, action="lineage.repin", limit=50)
    mine = [one for one in logged["items"] if one["target_id"] == line["relation_id"]]
    assert len(mine) == 1 and "하중 경로 무관" in (mine[0]["reason"] or ""), mine


def test_확장_기능도_도구_둘로_닿는다(client: TestClient, admin: Signed, bot: Bot) -> None:
    """**확장마다 도구를 만들지 않는다.** 도구 목록이 길어질수록 그것을 읽는 쪽은 엉뚱한
    것을 고른다 — 부를 수 있는 것은 목록 하나가 말하고(`extensions_schema`), 부르는 일은
    한 도구가 한다(`extension_call`).

    꺼진 확장은 목록에 없고 불러도 404 다. 쓰기는 그 확장의 범위를 가진 토큰만 한다.
    """
    client.patch(
        "/api/server/extensions/caegroup", json={"enabled": True}, headers=admin.headers
    )
    try:
        listed = bot.call(server.extensions_schema)
        mine = next(one for one in listed if one["name"] == "caegroup")
        paths = {(one["method"], one["path"]) for one in mine["endpoints"]}
        assert ("GET", "dt/pairs") in paths and ("PUT", "dt/assessments/bulk") in paths
        # 한 줄 설명은 **독스트링 첫 줄**이다(자동 생성된 summary 가 아니다).
        defs_line = next(
            one
            for one in mine["endpoints"]
            if one["path"] == "dt/defs" and one["method"] == "GET"
        )
        assert "정의" in defs_line["summary"]
        # 받는 칸도 함께 온다 — 무엇을 보내야 하는지 짐작하지 않게.
        bulk = next(one for one in mine["endpoints"] if one["path"] == "dt/assessments/bulk")
        assert "axis*" in bulk["body"] and "rows*" in bulk["body"]
        pairs = next(
            one
            for one in mine["endpoints"]
            if one["path"] == "dt/pairs" and one["method"] == "GET"
        )
        assert pairs["query"] == ["workspace", "kind"]

        # 읽기는 `read` 로 된다.
        body = bot.call(server.extension_call, "caegroup", "dt/defs")
        assert body["sector"] == "simulation"

        # **쓰기는 그 확장의 범위가 있어야 한다** — 등록하지 않은 경로는 아무 범위로도 못
        # 고친다(모르는 것은 막는다).
        with pytest.raises(ToolError) as denied:
            bot.call(server.extension_call, "caegroup", "dt/setup", method="POST", body={})
        assert "caegroup:write" in str(denied.value)

        made = client.post(
            "/api/auth/tokens",
            json={"name": _uniq("dt"), "scopes": ["read", "caegroup:write"]},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        writer = Bot(made.json()["token"])
        ready = writer.call(server.extension_call, "caegroup", "dt/setup", method="POST")
        assert ready["ready"] is True

        # 꺼면 목록에서도 사라지고, 불러도 문이 404 로 답한다.
        client.patch(
            "/api/server/extensions/caegroup", json={"enabled": False}, headers=admin.headers
        )
        assert all(one["name"] != "caegroup" for one in bot.call(server.extensions_schema))
        with pytest.raises(ToolError) as gone:
            bot.call(server.extension_call, "caegroup", "dt/defs")
        assert "404" in str(gone.value) or "없" in str(gone.value)
    finally:
        client.patch(
            "/api/server/extensions/caegroup", json={"enabled": False}, headers=admin.headers
        )


def test_확장_호출은_뿌리_밖으로_안_나간다(bot: Bot) -> None:
    """경로를 글자로 받는 도구다 — `..` 나 절대 주소가 통하면 이 도구가 확장과 무관한
    자리를 부르는 문이 된다(코어의 쓰기까지 닿는다)."""
    for bad in ("../../ontology/schema", "https://example.test/x", "dt/pairs?workspace=x"):
        got = asyncio.run(server.extension_call(bot.ctx, "caegroup", bad))
        assert "error" in got, bad


def test_이어진_것을_질의어_없이_훑는다(bot: Bot) -> None:
    """**「이것과 이어진 것들」 은 목록으로는 한 걸음까지다.** 그보다 멀면 질의어를 써야
    했고, 질의문을 틀리면 0건이 나와 「없다」 로 잘못 읽힌다.

    화면의 지식 그래프가 쓰는 길을 도구로도 연다 — 답이 화면과 같다.
    """
    part, relation = _uniq("part"), _uniq("uses")
    bot.call(
        server.ontology_import,
        {
            "types": [{"slug": part, "label": "부품", "key_policy": "required"}],
            "relation_types": [{"slug": relation, "label": "사용", "inverse_label": "쓰임"}],
        },
        apply=True,
    )
    # 이름(「사용」)으로 찾지 않는다 — 시험 DB 는 스위트가 함께 써서 같은 이름이 여럿이다.
    schema = bot.call(server.ontology_schema)
    assert relation in {one["slug"] for one in schema["relation_types"]}
    top = bot.call(server.object_create, part, label="상위", key="P-TOP")
    middle = bot.call(server.object_create, part, label="중간", key="P-MID")
    leaf = bot.call(server.object_create, part, label="말단", key="P-LEAF")
    bot.call(
        server.relation_add, part, top["id"], relation, middle["id"], evidence_note="도면"
    )
    bot.call(
        server.relation_add, part, middle["id"], relation, leaf["id"], evidence_note="도면"
    )

    # 한 걸음 — 바로 이웃만.
    near = bot.call(server.graph_neighbors, top["id"], depth=1)
    assert {one["label"] for one in near["nodes"]} == {"상위", "중간"}

    # 두 걸음 — 목록 도구로는 닿지 않던 자리.
    far = bot.call(server.graph_neighbors, top["id"], depth=2)
    assert {one["label"] for one in far["nodes"]} == {"상위", "중간", "말단"}
    assert all(one["relation"] == relation for one in far["edges"])
    # **잘렸으면 잘렸다고 말한다** — 「이게 전부」 로 읽지 않게.
    assert far["truncated"] is False

    # 관계로 좁히면 그 관계만 — 이름을 틀리면 이웃이 안 온다(짐작하지 말라는 뜻).
    only = bot.call(server.graph_neighbors, top["id"], depth=2, relations=[relation])
    assert len(only["nodes"]) == 3
    none = bot.call(server.graph_neighbors, top["id"], depth=2, relations=["없는관계"])
    assert [one["label"] for one in none["nodes"]] == ["상위"]

    # 두 객체 사이의 길 — 양 끝을 알면 펼쳐 이어 붙이지 않고 한 번에.
    path = bot.call(server.graph_path, leaf["id"], top["id"])
    assert path["found"] is True and path["length"] == 2
    assert path["paths"][0]["nodes"] == [leaf["id"], middle["id"], top["id"]]
    assert bot.call(server.graph_path, leaf["id"], top["id"], max_depth=1)["found"] is False

    # 타입 지형 — 질의를 쓰기 전에 어디로 갈 수 있는지 본다.
    shape = bot.call(server.graph_overview)
    assert any(one["slug"] == part for one in shape["nodes"])


# --- 지우기 · 되돌리기 · 값까지 바꾸는 수정 ------------------------------------------
#
# 시스템 관리자는 MCP 로도 지우고 고친다 — **화면과 같은 규칙 · 같은 권한**으로. 미리 보기가
# 기본이고, 서버가 막는 것은 MCP 도 막는다(서버의 말 그대로).


def _part_type(bot: Bot, **extra: Any) -> str:
    slug = _uniq("part")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "부품",
                    "properties": [
                        {"key": "w", "label": "무게", "data_type": "text"},
                        {
                            "key": "grade",
                            "label": "등급",
                            "data_type": "enum",
                            "enum_options": ["상", "하"],
                        },
                    ],
                    **extra,
                }
            ]
        },
        apply=True,
    )
    return slug


def test_정의_지우기는_미리_보기가_먼저고_지운_것은_스냅샷이_되살린다(
    bot: Bot, db: Session
) -> None:
    kind = _part_type(bot)
    bolt = bot.call(server.object_create, kind, label="볼트", properties={"w": "3"})

    # 객체가 든 타입은 계획이 막고, 적용해도 서버의 말 그대로 거절된다.
    plan = bot.call(server.ontology_delete, "type", kind)
    assert plan["allowed"] is False and plan["blocking"][0]["code"].endswith("ONTOLOGY-0038")
    with pytest.raises(ToolError, match="ONTOLOGY-0038"):
        bot.call(server.ontology_delete, "type", kind, apply=True)

    # 속성은 지울 수 있다 — 저장값이 남는다는 것을 미리 말한다. 미리 보기는 아무것도 안 바꾼다.
    planned = bot.call(server.ontology_delete, "property", kind, key="w")
    assert planned["allowed"] is True and planned["keeps"][0].startswith("저장값 1개")
    assert "w" in {
        p["key"] for p in bot.call(server.object_get, kind, bolt["id"])["properties_schema"]
    }
    done = bot.call(server.ontology_delete, "property", kind, key="w", apply=True)
    assert done["ok"] is True
    assert "w" not in {
        p["key"] for p in bot.call(server.object_get, kind, bolt["id"])["properties_schema"]
    }

    # 되살릴 자리 — 지우기 직전 스냅샷. 미리 보기 → 적용. (시험 DB 는 스위트가 함께 써서
    # 통째 스냅샷은 남의 정의에 걸린다 — 그 스냅샷에서 이 타입만 덜어 되돌린다.)
    # **맨 앞이 내 것이라고 믿지 않는다** — 나란히 도는 다른 시험(옮기기 · 이름 바꾸기 ·
    # 삭제)도 그 사이 스냅샷을 남긴다. 까닭으로 찾는다.
    snapshots = bot.call(server.ontology_restore)["snapshots"]
    mine = [one for one in snapshots if one["reason"] == f"삭제 직전: 속성 {kind}.w"]
    assert len(mine) == 1, snapshots[:5]
    only = _only(db, mine[0]["id"], kind)
    preview = bot.call(server.ontology_restore, only)
    assert preview["applied"] is False
    back = bot.call(server.ontology_restore, only, apply=True)
    assert back["applied"] is True
    got = bot.call(server.object_get, kind, bolt["id"])
    assert got["object"]["properties"]["w"] == "3", "되살린 정의로 남아 있던 값이 다시 보인다"

    # 지운 객체만 남은 타입 — 계획이 수를 말하고, 확인을 적어야 영구 삭제하며 지운다.
    bot.call(server.objects_delete, kind, [bolt["id"]], apply=True)
    plan = bot.call(server.ontology_delete, "type", kind)
    assert plan["allowed"] is True and plan["purge_deleted"] == 1
    with pytest.raises(ToolError, match="ONTOLOGY-0084"):
        bot.call(server.ontology_delete, "type", kind, apply=True)
    gone = bot.call(server.ontology_delete, "type", kind, apply=True, purge_deleted=True)
    assert gone["ok"] is True
    assert kind not in {one["slug"] for one in bot.call(server.ontology_schema)["types"]}

    with pytest.raises(ToolError, match="key"):
        bot.call(server.ontology_delete, "property", kind)
    with pytest.raises(ToolError, match="kind"):
        bot.call(server.ontology_delete, "table", kind)


def test_원천이_잠근_정의는_그_원천의_이름으로_지운다(bot: Bot) -> None:
    """ADR 0090 보강 — 계획이 잠근 원천(`managed_by`)을 싣고, 같은 `source` 면 지운다."""
    kind = _uniq("relayed")
    bot.call(
        server.ontology_import,
        {"types": [{"slug": kind, "label": "받은 타입"}]},
        apply=True,
        source="relay-y",
    )
    plan = bot.call(server.ontology_delete, "type", kind)
    assert plan["managed_by"] == "relay-y" and plan["allowed"] is False, plan
    assert plan["blocking"][0]["code"].endswith("ONTOLOGY-0082")
    with pytest.raises(ToolError, match="ONTOLOGY-0082"):
        bot.call(server.ontology_delete, "type", kind, apply=True, source="relay-z")

    named = bot.call(server.ontology_delete, "type", kind, source="relay-y")
    assert named["allowed"] is True, named
    gone = bot.call(server.ontology_delete, "type", kind, apply=True, source="relay-y")
    assert gone["ok"] is True and "source=relay-y" in gone["message"]
    assert kind not in {one["slug"] for one in bot.call(server.ontology_schema)["types"]}


def test_정의_가져오기는_비슷한_정의를_싣고_정의_점검은_후보를_준다(bot: Bot) -> None:
    """ADR 0091 · 0092 — 기계가 사람에게 보일 것을 받는다."""
    label = f"집진 설비 {uuid.uuid4().hex[:8]}"
    had = _uniq("dust")
    bot.call(server.ontology_import, {"types": [{"slug": had, "label": label}]}, apply=True)
    twin = _uniq("dust")
    plan = bot.call(server.ontology_import, {"types": [{"slug": twin, "label": label}]})
    [found] = [one for one in plan["similar"] if one["slug"] == twin]
    assert found["near"][0]["slug"] == had and found["near"][0]["why"] == "이름이 같음"

    report = bot.call(server.ontology_check, kind="interface_candidate")
    assert set(report["counts"]) <= {"interface_candidate"}
    assert report["kinds"]["empty_type"] == "빈 타입"


def test_키와_slug_는_계획을_보고_바꾸고_옛_slug_는_새_slug_를_말한다(bot: Bot) -> None:
    """ADR 0093 — 기계가 사람에게 보일 계획을 받고, 적용 뒤에는 새 이름으로 부른다."""
    kind = _part_type(bot)
    bolt = bot.call(server.object_create, kind, label="볼트", properties={"w": "3"})
    plan = bot.call(server.ontology_rename, "property", kind, "weight", key="w")
    assert plan["applied"] is False and plan["objects"] == 1, plan
    done = bot.call(server.ontology_rename, "property", kind, "weight", key="w", apply=True)
    assert done["applied"] is True
    got = bot.call(server.object_get, kind, bolt["id"])
    assert got["object"]["properties"] == {"weight": "3"}

    new_slug = _uniq("component")
    bot.call(server.ontology_rename, "type", kind, new_slug, apply=True)
    with pytest.raises(ToolError, match=new_slug):
        bot.call(server.object_get, kind, bolt["id"])
    assert bot.call(server.object_get, new_slug, bolt["id"])["object"]["label"] == "볼트"


def test_같은_개념의_두_타입을_계획을_보고_합친다(bot: Bot) -> None:
    """ADR 0094 — 칸 대응을 보고 옮긴다. 원 타입은 빈 채로 남는다."""
    source, target = _part_type(bot), _part_type(bot)
    bolt = bot.call(server.object_create, source, label="볼트", properties={"w": "3"})
    plan = bot.call(server.ontology_move, source, target)
    assert plan["applied"] is False and plan["errors"] == [], plan
    assert {one["source"]: one["action"] for one in plan["fields"]}["w"] == "same"
    done = bot.call(server.ontology_move, source, target, apply=True)
    assert done["applied"] is True and done["moved"] == 1
    got = bot.call(server.object_get, target, bolt["id"])
    assert got["object"]["properties"] == {"w": "3"}


def test_구성원의_AI_는_정의를_제안하고_결과를_본다(
    client: TestClient, admin: Signed, member: Signed, bot: Bot
) -> None:
    """ADR 0096 — `ontology:write` 없는 토큰으로 낸다. 도구는 적용하지 않는다."""
    made = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("proposer"), "scopes": ["read", "objects:write"]},
        headers=member.headers,
    )
    assert made.status_code == 201, made.text
    proposer = Bot(made.json()["token"])
    slug = _uniq("vendor")
    schema = {"types": [{"slug": slug, "label": "협력사", "key_policy": "optional"}]}
    with pytest.raises(ToolError, match="ontology:write"):
        proposer.call(server.ontology_import, schema, apply=True)
    got = proposer.call(
        server.ontology_propose, schema, note="계약서 3건", origin_ref="계약서.docx"
    )
    assert got["status"] == "proposed" and got["summary"] == f"타입 새로 1({slug})", got
    assert got["tool"] == "ontology_propose", "MCP 가 실은 도구 이름이 남는다"
    listed = proposer.call(server.ontology_proposals)
    assert [one["id"] for one in listed if one["id"] == got["id"]] == [got["id"]]
    one = proposer.call(server.ontology_proposals, proposal_id=got["id"])
    assert one["plan"]["changes"][0]["slug"] == slug
    assert slug not in {t["slug"] for t in bot.call(server.ontology_schema)["types"]}

    # 시스템 관리자의 토큰(ontology:write 까지)이어도 도구로는 정하지 못한다 — 사람만.
    item = next(
        one
        for one in client.get(
            "/api/review/items",
            params={"kind": "definition_proposal"},
            headers=admin.headers,
        ).json()["items"]
        if one["id"] == got["id"]
    )
    decision = {
        "kind": "definition_proposal",
        "item_id": got["id"],
        "action": "choose",
        "value": item["choices"][0]["value"],
    }
    tried = bot.call(server.review_decide, decisions=[decision])
    assert tried["counts"].get("blocked") == 1 and not tried["counts"].get("apply"), tried


def test_종류_변경은_사람이_정한_대체_값으로_적용된다(bot: Bot) -> None:
    kind = _part_type(bot)
    light = bot.call(server.object_create, kind, label="볼트", properties={"w": "1,200"})
    odd = bot.call(server.object_create, kind, label="너트", properties={"w": "12 kg"})

    plan = bot.call(server.ontology_retype, kind, "w", "number")
    assert plan["applied"] is False
    assert [one["value"] for one in plan["failures"]] == ["12 kg"]
    # 대체 값 없이 적용하면 아무것도 안 바뀐다.
    refused = bot.call(server.ontology_retype, kind, "w", "number", apply=True)
    assert refused["applied"] is False and refused["errors"]

    done = bot.call(
        server.ontology_retype, kind, "w", "number", mapping={"12 kg": "12"}, apply=True
    )
    assert done["applied"] is True and done["snapshot_id"]
    assert bot.call(server.object_get, kind, light["id"])["object"]["properties"]["w"] == 1200
    assert bot.call(server.object_get, kind, odd["id"])["object"]["properties"]["w"] == 12

    with pytest.raises(ToolError, match="owner"):
        bot.call(server.ontology_retype, kind, "w", "text", owner="relation")


def test_고를_값_이름은_저장값과_함께_바뀐다(bot: Bot) -> None:
    kind = _part_type(bot)
    bolt = bot.call(server.object_create, kind, label="볼트", properties={"grade": "상"})

    plan = bot.call(server.ontology_rename_option, kind, "grade", "상", "A")
    assert plan["applied"] is False and plan["objects_with_value"] == 1
    assert (
        bot.call(server.object_get, kind, bolt["id"])["object"]["properties"]["grade"] == "상"
    )

    done = bot.call(server.ontology_rename_option, kind, "grade", "상", "A", apply=True)
    assert done["applied"] is True
    assert (
        bot.call(server.object_get, kind, bolt["id"])["object"]["properties"]["grade"] == "A"
    )


def test_객체_지우기는_계획이_먼저고_가리키는_것이_있으면_막는다(bot: Bot) -> None:
    kind = _part_type(bot)
    holder = _uniq("asm")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": holder,
                    "label": "조립",
                    "properties": [
                        {
                            "key": "part",
                            "label": "부품",
                            "data_type": "object_ref",
                            "ref_type_slug": kind,
                        }
                    ],
                }
            ]
        },
        apply=True,
    )
    bolt = bot.call(server.object_create, kind, label="볼트")
    loose = bot.call(server.object_create, kind, label="와셔")
    bot.call(server.object_create, holder, label="조립1", properties={"part": bolt["id"]})

    plan = bot.call(server.objects_delete, kind, [bolt["id"], loose["id"]])
    assert plan["applied"] is False
    assert {one["label"]: one["action"] for one in plan["rows"]} == {
        "볼트": "error",
        "와셔": "delete",
    }
    assert len(bot.call(server.objects_list, kind)["items"]) == 2, "미리 보기는 안 지운다"

    # 적용은 지울 수 있는 줄만 — 가리키는 것이 있는 줄은 남고 이유가 줄에 남는다.
    partial = bot.call(server.objects_delete, kind, [bolt["id"], loose["id"]], apply=True)
    assert partial["applied"] is True and partial["counts"] == {"delete": 1, "error": 1}
    assert [one["label"] for one in bot.call(server.objects_list, kind)["items"]] == ["볼트"]

    # 사람이 「참조를 비우고 지운다」 고 정했을 때만.
    done = bot.call(server.objects_delete, kind, [bolt["id"]], mode="detach", apply=True)
    assert done["applied"] is True
    assert bot.call(server.objects_list, kind)["items"] == []

    with pytest.raises(ToolError, match="mode"):
        bot.call(server.objects_delete, kind, [bolt["id"]], mode="force")


def test_합치기는_미리_보기가_두_객체와_걸린_것을_보인다(bot: Bot) -> None:
    kind = _part_type(bot)
    keep = bot.call(server.object_create, kind, label="볼트 M8")
    dup = bot.call(server.object_create, kind, label="M8 볼트")

    preview = bot.call(server.object_merge, kind, dup["id"], keep["id"])
    assert preview["applied"] is False
    assert (preview["from"]["label"], preview["into"]["label"]) == ("M8 볼트", "볼트 M8")
    assert "references" in preview
    assert len(bot.call(server.objects_list, kind)["items"]) == 2

    merged = bot.call(server.object_merge, kind, dup["id"], keep["id"], apply=True)
    assert merged["into"] == keep["id"]
    assert [one["label"] for one in bot.call(server.objects_list, kind)["items"]] == [
        "볼트 M8"
    ]


def test_이력의_그_값으로_되돌리고_상태도_고친다(bot: Bot) -> None:
    kind = _part_type(bot, key_policy="optional")
    bolt = bot.call(server.object_create, kind, label="볼트", properties={"w": "3"})
    bot.call(server.object_update, kind, bolt["id"], label="볼트(수정)", properties={"w": "4"})

    first = bot.call(server.object_history, kind, bolt["id"])["items"][-1]
    back = bot.call(server.object_restore, kind, bolt["id"], first["id"])
    assert (back["label"], back["properties"]["w"]) == ("볼트", "3")

    retired = bot.call(server.object_update, kind, bolt["id"], status="deprecated", key="B-1")
    assert (retired["status"], retired["key"]) == ("deprecated", "B-1")


def test_권한은_화면을_따르되_위험_도구는_시스템_관리자만_쓴다(
    client: TestClient, admin: Signed, manager: Signed, bot: Bot
) -> None:
    """고치기는 화면의 권한 그대로(자기 부서 것만), **위험 도구는 MCP 로는 시스템
    관리자만**(2026-10-15 사용자 결정) — 화면에서는 부서 관리자도 자기 것을 지운다.
    MCP 가 좁힐 뿐 서버의 권한은 그대로다."""
    kind = _part_type(bot)
    made = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("mgr"), "scopes": ["read", "objects:write", "ontology:write"]},
        headers=manager.headers,
    )
    assert made.status_code == 201, made.text
    hand = Bot(made.json()["token"])
    mine = hand.call(
        server.object_create, kind, label="볼트", workspace_slug=manager.workspace
    )
    shared = bot.call(server.object_create, kind, label="전역 볼트")

    assert (
        hand.call(server.object_update, kind, mine["id"], label="내 볼트")["label"]
        == "내 볼트"
    )
    # 전역 객체는 보이지만 고치는 것은 시스템 관리자뿐이다 — 화면과 같은 이유로 막힌다.
    with pytest.raises(ToolError, match="OBJECTS-0016"):
        hand.call(server.object_update, kind, shared["id"], label="남의 볼트")

    # 위험 도구는 미리 보기부터 막는다 — 자기 부서 것이어도, 정의여도.
    for extra in ({}, {"apply": True}):
        with pytest.raises(ToolError, match="시스템 관리자"):
            hand.call(server.objects_delete, kind, [mine["id"]], **extra)
    with pytest.raises(ToolError, match="시스템 관리자"):
        hand.call(server.object_merge, kind, mine["id"], shared["id"], apply=True)
    with pytest.raises(ToolError, match="시스템 관리자"):
        hand.call(server.ontology_delete, "property", kind, key="w")
    assert len(bot.call(server.objects_list, kind)["items"]) == 2

    # 같은 사람이 화면(세션)에서는 그대로 지운다.
    gone = client.delete(f"/api/objects/{kind}/{mine['id']}", headers=manager.headers)
    assert gone.status_code == 204, gone.text
    # 시스템 관리자의 토큰은 그대로 쓴다.
    done = bot.call(server.objects_delete, kind, [shared["id"]], apply=True)
    assert done["applied"] is True
    assert bot.call(server.objects_list, kind)["items"] == []


def test_표에서_기록_타입을_만들고_축에_잇는다(bot: Bot) -> None:
    """`table_infer` 가 열이 가리키는 축을 찾아 제안하고, 그 열 그대로 `table_build` →
    `ontology_import` → `objects_import` 로 이어진다 — 기록마다 따로 개발하지 않는다
    (ADR 0009)."""
    model, tag = _uniq("model"), _uniq("M")
    bot.call(
        server.ontology_import,
        {"types": [{"slug": model, "label": "개발모델", "key_policy": "required"}]},
        apply=True,
    )
    seeded = bot.call(
        server.objects_import,
        model,
        [{"key": f"{tag}-{i}", "label": f"모델 {tag} {i}"} for i in range(1, 6)],
    )
    bot.call(server.job_apply, seeded["job_id"])

    rows = [{"이름": f"건 {i}", "모델": f"{tag}-{i % 5 + 1}"} for i in range(10)]
    got = bot.call(server.table_infer, rows)
    assert "raw_rows" not in got, "보낸 행을 되돌려 받지 않는다"
    column = next(one for one in got["columns"] if one["header"] == "모델")
    assert column["data_type"] == "object_ref" and column["ref_type_slug"] == model
    assert column["ref_candidates"][0]["one"] == 10

    case = _uniq("case")
    built = bot.call(server.table_build, case, "시장 서비스", got["columns"], rows)
    bot.call(server.ontology_import, built["schema"], apply=True)
    planned = bot.call(server.objects_import, case, built["import_rows"])
    assert bot.call(server.job_apply, planned["job_id"])["result"]["applied"] is True
    items = bot.call(server.objects_list, case)["items"]
    pointed = {str(one["properties"][column["key"]]) for one in items}
    assert len(items) == 10 and len(pointed) == 5
    assert all(uuid.UUID(one) for one in pointed), "글자가 아니라 모델의 id 로 들어갔다"


def test_글로_넣은_기록을_종류_변경으로_축에_잇는다(bot: Bot) -> None:
    """이미 글로 넣은 칸을 `ontology_retype(data_type="object_ref", ref_type_slug=)` 로 —
    못 찾은 값은 계획의 `failures` 로 오고, 사람이 정한 대체 값으로만 적용된다(ADR 0009)."""
    model, case, tag = _uniq("model"), _uniq("case"), _uniq("M")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {"slug": model, "label": "개발모델", "key_policy": "required"},
                {
                    "slug": case,
                    "label": "시장 서비스",
                    "properties": [{"key": "model", "label": "모델", "data_type": "text"}],
                },
            ]
        },
        apply=True,
    )
    made = bot.call(server.object_create, model, key=f"{tag}-1", label="모델 1")
    hit = bot.call(server.object_create, case, label="건 1", properties={"model": f"{tag}-1"})
    bot.call(server.object_create, case, label="건 2", properties={"model": "없는 모델"})

    asked = {"data_type": "object_ref", "ref_type_slug": model}
    plan = bot.call(server.ontology_retype, case, "model", **asked)
    assert [one["value"] for one in plan["failures"]] == ["없는 모델"], plan
    done = bot.call(
        server.ontology_retype, case, "model", mapping={"없는 모델": None}, apply=True, **asked
    )
    assert done["applied"] is True, done
    got = bot.call(server.object_get, case, hit["id"])
    assert got["object"]["properties"]["model"] == made["id"]


def test_값이_많은_타입의_종류_변경은_작업이_되고_job_apply_로_적용한다(
    bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.ontology import retype

    monkeypatch.setattr(retype, "RETYPE_INLINE", 1)
    case = _uniq("case")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": case,
                    "label": "시장 서비스",
                    "properties": [{"key": "qty", "label": "수량", "data_type": "text"}],
                }
            ]
        },
        apply=True,
    )
    for n in ("1", "2"):
        bot.call(server.object_create, case, label=f"건 {n}", properties={"qty": n})

    # apply=True 로 불러도 계획부터 — 사람이 결과를 본 뒤에 적용한다.
    planned = bot.call(server.ontology_retype, case, "qty", "number", apply=True)
    assert planned["kind"] == "ontology_retype" and planned["status"] == "done", planned
    assert planned["result"]["applied"] is False and "job_apply" in planned["next"]
    done = bot.call(server.job_apply, planned["job_id"])
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    values = {one["properties"]["qty"] for one in bot.call(server.objects_list, case)["items"]}
    assert values == {1, 2}


def test_가리키는_기록이_많은_객체의_합치기와_지우기는_작업으로_한다(
    bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.objects import lifecycle

    monkeypatch.setattr(lifecycle, "REWRITE_INLINE", 1)
    model, case = _uniq("model"), _uniq("case")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {"slug": model, "label": "개발모델", "key_policy": "required"},
                {
                    "slug": case,
                    "label": "시장 서비스",
                    "usage": "log",
                    "properties": [
                        {
                            "key": "model",
                            "label": "모델",
                            "data_type": "object_ref",
                            "ref_type_slug": model,
                        }
                    ],
                },
            ]
        },
        apply=True,
    )
    old = bot.call(server.object_create, model, key="OLD", label="옛 모델")
    new = bot.call(server.object_create, model, key="NEW", label="새 모델")
    gone = bot.call(server.object_create, model, key="GONE", label="지울 모델")
    for n in range(2):
        bot.call(server.object_create, case, label=f"건 {n}", properties={"model": old["id"]})
        bot.call(
            server.object_create, case, label=f"건 {n}b", properties={"model": gone["id"]}
        )

    merged = bot.call(server.object_merge, model, old["id"], new["id"], apply=True)
    assert merged["kind"] == "objects_rewrite" and merged["status"] == "done", merged
    assert merged["result"]["property_refs"] == 2

    deleted = bot.call(server.objects_delete, model, [gone["id"]], mode="detach", apply=True)
    row = deleted["rows"][0]
    assert row["job"]["status"] == "done" and row["job"]["result"]["op"] == "detach", deleted
    pointed = {
        one["properties"].get("model") for one in bot.call(server.objects_list, case)["items"]
    }
    assert pointed == {new["id"], None}


def test_사진은_curl_명령으로_붙인다_바이트는_도구를_거치지_않는다(
    client: TestClient, admin: Signed, bot: Bot
) -> None:
    """도구는 표와 명령만 준다 — 파일은 셸이 직접 올린다(ADR 0012). 명령을 그대로 흉내 내
    올리면 붙는다. 경로의 빈칸 · 괄호는 셸이 깨지지 않게 감싼다."""
    import shlex

    from tests.api.test_attachment_images import _png, _world

    w = _world(client, admin)
    token = bot.ctx.request_context.request.headers["authorization"]
    behind_nginx = SimpleNamespace(
        request_context=SimpleNamespace(
            request=SimpleNamespace(
                headers={
                    "authorization": token,
                    "host": "sp.example.com",
                    "x-forwarded-proto": "https",
                }
            )
        )
    )
    got = asyncio.run(
        server.attachment_upload_prepare(
            behind_nginx, w["type"], w["id"], "/home/me/현장 사진 (1).png", field="photo"
        )
    )
    assert "error" not in got, got
    words = shlex.split(got["curl"])
    assert words[:3] == ["curl", "-sS", "-T"]
    assert words[3] == "/home/me/현장 사진 (1).png"
    ticket = words[words.index("-H") + 1].removeprefix("X-Upload-Ticket: ")
    url = words[-1]
    assert url.startswith("https://sp.example.com/api/attachments/upload?filename=")
    assert "base64" not in got["next"]

    # 셸이 하는 일 — 토큰 없이 표만 실어 바이트를 그대로.
    done = client.put(
        "/api/attachments/upload?" + url.split("?", 1)[1],
        content=_png(),
        headers={"X-Upload-Ticket": ticket},
    )
    assert done.status_code == 201, done.text
    assert done.json()["original_name"] == "현장 사진 (1).png"
    assert done.json()["is_image"] is True

    # 읽을 때도 바이트는 없다 — 이름 · 크기 · 판정만.
    detail = bot.call(server.object_get, w["type"], w["id"])
    (brief,) = detail["attachments"]
    assert brief["is_image"] is True and "content" not in brief
    removed = bot.call(server.attachment_remove, brief["id"])
    assert removed == {"ok": True, "message": "완료"}


def test_자주검증_칸_사진도_curl_명령으로_붙인다(
    client: TestClient, admin: Signed, bot: Bot, db: Session
) -> None:
    """확장의 칸도 같은 길이다(ADR 0044) — `owner_table="jv_rows"` 로 표를 받고, 셸이 올린 뒤
    AI 는 돌아온 id 로 칸 글에 표시 줄을 넣는다(다음 할 일이 그것을 말한다)."""
    import shlex

    from sqlalchemy import delete

    from app.modules.server.models import ExtensionState
    from tests.api.test_attachment_images import _png

    client.patch(
        "/api/server/extensions/jajuverify", json={"enabled": True}, headers=admin.headers
    )
    try:
        meeting = client.post(
            "/api/ext/jajuverify/meetings",
            json={"kind": "review", "title": "AI 사진", "workspace_slug": admin.workspace},
            headers=admin.headers,
        ).json()
        row = client.post(
            f"/api/ext/jajuverify/meetings/{meeting['id']}/rows",
            json={"topic": "힌지"},
            headers=admin.headers,
        ).json()
        token = bot.ctx.request_context.request.headers["authorization"]
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(
                request=SimpleNamespace(
                    headers={"authorization": token, "host": "sp.example.com"}
                )
            )
        )
        got = asyncio.run(
            server.attachment_upload_prepare(
                ctx, "", row["id"], "/home/me/캡처.png", field="problem", owner_table="jv_rows"
            )
        )
        assert "error" not in got, got
        assert got["owner_table"] == "jv_rows" and "photo:" in got["next"]
        words = shlex.split(got["curl"])
        ticket = words[words.index("-H") + 1].removeprefix("X-Upload-Ticket: ")
        done = client.put(
            "/api/attachments/upload?" + words[-1].split("?", 1)[1],
            content=_png(),
            headers={"X-Upload-Ticket": ticket},
        )
        assert done.status_code == 201, done.text
        sheet = client.get(
            f"/api/ext/jajuverify/meetings/{meeting['id']}", headers=admin.headers
        ).json()
        assert [one["id"] for one in sheet["rows"][0]["photos"]["problem"]] == [
            done.json()["id"]
        ]
        # 칸이 아닌 자리는 표를 안 낸다 — 서버의 말이 그대로 온다.
        wrong = asyncio.run(
            server.attachment_upload_prepare(
                ctx, "", row["id"], "/tmp/a.png", field="schedule", owner_table="jv_rows"
            )
        )
        assert "error" in wrong
    finally:
        db.execute(delete(ExtensionState))
        db.commit()


def test_업로드_주소는_들어온_주소를_따른다() -> None:
    """nginx 뒤면 포트 없이 그 호스트, MCP 포트로 바로 왔으면 앱 포트(-2)."""

    def origin(headers: dict[str, str]) -> Any:
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
        )
        return server._public_origin(ctx)

    assert origin({"host": "sp.example.com", "x-forwarded-proto": "https"}) == (
        "https://sp.example.com"
    )
    assert origin({"host": "10.0.0.5:8042"}) == "http://10.0.0.5:8040"
    assert origin({"host": "10.0.0.5:9000"}) == "http://10.0.0.5:9000"
    assert origin({}) is None


def test_RA_처럼_MCP_직접_주소를_적어도_업로드는_앱_포트로_간다(
    client: TestClient, admin: Signed, bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`.env` 의 MCP_PUBLIC_URL 에 MCP 직접 주소(`http://<IP>:<앱+2>/mcp`)를 적으면 —
    ReportArchive 가 그렇게 쓴다 — 0.4.29 는 그 주소에서 `/mcp` 만 떼어 업로드를 **MCP
    포트**로 보냈다(404). 그 값이면 백엔드는 완전한 주소를 만들지 않고, MCP 가 들어온
    주소(앱 포트)로 만든다. 앱은 접두어가 붙어 오든 벗겨 오든 받는다(PrefixMiddleware)."""
    import shlex

    from app.config import get_settings
    from tests.api.test_attachment_images import _world

    settings = get_settings()
    monkeypatch.setattr(settings, "public_path", "/sp")
    monkeypatch.setattr(settings, "mcp_public_url", f"http://10.0.0.5:{settings.port + 2}/mcp")
    w = _world(client, admin)
    token = bot.ctx.request_context.request.headers["authorization"]
    direct = SimpleNamespace(
        request_context=SimpleNamespace(
            request=SimpleNamespace(
                headers={"authorization": token, "host": f"10.0.0.5:{settings.port + 2}"}
            )
        )
    )
    monkeypatch.setenv("MCP_PORT", str(settings.port + 2))
    got = asyncio.run(
        server.attachment_upload_prepare(
            direct, w["type"], w["id"], "/tmp/a.png", field="photo"
        )
    )
    assert "error" not in got, got
    url = shlex.split(got["curl"])[-1].split("?")[0]
    assert url == f"http://10.0.0.5:{settings.port}/sp/api/attachments/upload"


def test_표준이_아닌_포트의_프록시_뒤는_MCP_공개_주소로_만든다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """그 포트(8443)는 프록시가 넘기는 `Host` 에 없다 — 그래서 MCP_PUBLIC_URL 이 있는
    자리다."""
    from app.config import get_settings
    from app.modules.files import services as file_services

    settings = get_settings()
    monkeypatch.setattr(settings, "public_path", "/sp")
    monkeypatch.setattr(settings, "mcp_public_url", "https://hwax.example.com:8443/sp/mcp")
    assert file_services._public_upload_url("/sp/api/attachments/upload") == (
        "https://hwax.example.com:8443/sp/api/attachments/upload"
    )
    monkeypatch.setattr(settings, "mcp_public_url", "")
    assert file_services._public_upload_url("/sp/api/attachments/upload") is None


def test_지표를_도구로_정의하고_읽으면_통계와_같은_수(bot: Bot) -> None:
    """**세는 일은 목록으로 받아 직접 하지 않는다**(ADR 0013) — 계획 → 저장하고 세기 → 읽기가
    진짜 라우터를 타고, 읽은 수가 그때그때 센 통계와 같다."""
    kind = _uniq("case")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": kind,
                    "label": "기록",
                    "usage": "log",
                    "properties": [
                        {"key": "received", "label": "접수일", "data_type": "date"},
                        {
                            "key": "symptom",
                            "label": "증상",
                            "data_type": "enum",
                            "enum_options": ["소음", "발열"],
                        },
                    ],
                }
            ]
        },
        apply=True,
    )
    for received, symptom in [
        ("2026-01-05", "소음"),
        ("2026-01-20", "발열"),
        ("2026-02-03", "소음"),
        ("2026-03-11", "소음"),
    ]:
        bot.call(
            server.object_create,
            kind,
            label=f"{received} {symptom}",
            properties={"received": received, "symptom": symptom},
        )
    slug = _uniq("m")
    spec = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "dimensions": [{"name": "symptom", "address": "properties.symptom"}],
    }
    planned = bot.call(server.metric_define, slug, "월별 증상", kind, spec)
    assert planned["ok"] is True and planned["rows"] == 4
    assert [one["name"] for one in planned["dims"]] == ["symptom"]
    # 계획이 거절 사유를 모아 말한다 — 저장되지 않는다.
    bad = bot.call(
        server.metric_define,
        slug,
        "x",
        kind,
        {
            "measure": "count",
            "dimensions": [
                {"name": "period", "address": "properties.symptom"},  # 예약어
                {"name": "gone", "address": "properties.nope"},  # 없는 칸
            ],
        },
    )
    assert bad["ok"] is False and len(bad["errors"]) == 2

    saved = bot.call(server.metric_define, slug, "월별 증상", kind, spec, apply=True)
    assert saved["metric"]["slug"] == slug and saved["updated"] is False
    assert saved["job"]["status"] == "done", saved["job"]
    listed = bot.call(server.metric_list)
    mine = next(one for one in listed["metrics"] if one["slug"] == slug)
    assert mine["grain"] == "month" and mine["last_status"] == "ok" and mine["stale"] is False

    table = bot.call(server.metric_query, slug, dims=["symptom"])
    counts = {one["labels"]["symptom"]: one["count"] for one in table["cells"]}
    summary = bot.call(server.objects_summary, kind, group_by="properties.symptom")
    assert (
        counts
        == {one["label"]: one["count"] for one in summary["buckets"]}
        == {
            "소음": 3,
            "발열": 1,
        }
    )
    assert table["total"] == 4 and table["computed_at"] is not None
    series = bot.call(server.metric_query, slug, shape="series", period_to="2026-04-01")
    assert [one["count"] for one in series["lines"][0]["points"]] == [2, 1, 1]
    # 셀의 건 보기 조건을 목록 조건으로 풀면 같은 수.
    cell = next(one for one in table["cells"] if one["labels"]["symptom"] == "소음")
    conditions = [
        {"field": key[2:].rsplit(".", 1)[0], "op": key.rsplit(".", 1)[1], "value": value}
        for key, value in cell["drill"]["params"].items()
    ]
    assert bot.call(server.objects_list, kind, conditions=conditions)["total"] == 3
    # 같은 slug 로 다시 정의하면 고친다.
    again = bot.call(
        server.metric_define, slug, "월별 증상(고침)", kind, spec, apply=True, description="d"
    )
    assert again["updated"] is True and again["metric"]["label"] == "월별 증상(고침)"
    with pytest.raises(ToolError, match="shape"):
        bot.call(server.metric_query, slug, shape="pie")
    # 분석 — 지표 목록이 되는 분석을 말하고, 셀 위의 통계는 플랫폼이 낸다.
    listed = bot.call(server.metric_list)
    mine = next(one for one in listed["metrics"] if one["slug"] == slug)
    analyses = {one["recipe"]: one for one in mine["analyses"]}
    assert analyses["pareto"]["ok"] is True and analyses["life"]["ok"] is False
    pareto = bot.call(server.metric_analyze, slug, "pareto", options={"dim": "symptom"})
    assert [(one["label"], one["count"]) for one in pareto["items"]] == [
        ("소음", 3),
        ("발열", 1),
    ]
    assert pareto["method"].startswith("파레토") and pareto["computed_at"] is not None
    with pytest.raises(ToolError, match="METRICS-0024"):
        bot.call(server.metric_analyze, slug, "life")
    with pytest.raises(ToolError, match="options"):
        bot.call(server.metric_analyze, slug, "pareto", options={"dim": "symptom", "x": 1})
    # 경보 — 읽기만. 만든 것이 없으면 빈 목록이다.
    assert bot.call(server.metric_alerts, slug) == {"alerts": [], "events": []}

    # 거르기에 넣을 값 — 기준 하나의 값과 건수.
    values = bot.call(server.metric_query, slug, shape="dim_values", dims=["symptom"])
    assert {one["label"]: one["count"] for one in values["values"]} == {"소음": 3, "발열": 1}
    # 사람의 「다시 세기」 는 전부 센다 — 계산 기록이 방식과 까닭을 말한다.
    job = bot.call(server.metric_recompute, slug)
    assert job["status"] == "done" and job["result"]["applied"] is True, job
    # 그 작업의 기록으로 찾는다 — 맨 위 줄로 보면 기록이 시각 차례라, WSL 시계가 뒤로 뛸 때
    # 앞 계산(처음 센다)이 위로 와 15번에 1번꼴로 떨어졌다(2026-12-13).
    runs = bot.call(server.metric_runs, slug)
    [run] = [one for one in runs if one["job_id"] == job["job_id"]]
    assert run["mode"] == "full" and run["note"] == "전량 요청"
    assert run["status"] == "ok" and run["rows"] == 4
    found = bot.call(server.jobs_list, kind="metrics_recompute", status="done")
    assert any(one["job_id"] == job["job_id"] for one in found["items"])
    assert all(one["kind"] == "metrics_recompute" for one in found["items"])
    # 끝난 작업은 못 멈춘다 — 서버의 말이 그대로 온다.
    with pytest.raises(ToolError, match="JOBS-0007"):
        bot.call(server.job_cancel, job["job_id"])


def test_지표를_부서_홈에_올리고_내린다(bot: Bot, admin: Signed) -> None:
    kind = _uniq("case")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": kind,
                    "label": "기록",
                    "usage": "log",
                    "properties": [
                        {"key": "received", "label": "접수일", "data_type": "date"},
                        {"key": "symptom", "label": "증상", "data_type": "text"},
                    ],
                }
            ]
        },
        apply=True,
    )
    slug = _uniq("m")
    spec = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "dimensions": [{"name": "symptom", "address": "properties.symptom"}],
    }
    saved = bot.call(
        server.metric_define, slug, "홈 지표", kind, spec, apply=True, interval_hours=6
    )
    assert saved["metric"]["interval_hours"] == 6
    # 고칠 때 주기를 안 주면 그대로 둔다.
    again = bot.call(server.metric_define, slug, "홈 지표", kind, spec, apply=True)
    assert again["metric"]["interval_hours"] == 6

    pinned = bot.call(server.metric_home, slug, admin.workspace, split="symptom")
    assert pinned["workspace_slug"] == admin.workspace and pinned["split"] == "symptom"
    assert [one["workspace_slug"] for one in bot.call(server.metric_home, slug)] == [
        admin.workspace
    ]
    with pytest.raises(ToolError, match="METRICS-0046"):
        bot.call(server.metric_home, slug, admin.workspace, split="nope")
    assert bot.call(server.metric_home, slug, admin.workspace, remove=True)["ok"] is True
    assert bot.call(server.metric_home, slug) == []


def test_어디부터_채우나와_못_찾은_말을_도구로_다룬다(bot: Bot) -> None:
    """AI 가 「어디부터 채우나」 에 답하고, 자기가 못 찾은 말을 사람의 확인을 받아 별칭으로
    붙인다 — 붙이기는 미리 보기가 먼저고, 붙인 뒤에는 그 말로 찾힌다."""
    slug = _uniq("tool")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "툴",
                    "properties": [{"key": "vendor", "label": "개발사", "data_type": "text"}],
                }
            ]
        },
        apply=True,
    )
    abaqus = bot.call(server.object_create, slug, label="Abaqus Standard")
    bot.call(server.object_create, slug, label="Nastran", properties={"vendor": "MSC"})

    report = bot.call(server.fill_priorities, type_slug=slug)
    (row,) = [one for one in report["priorities"] if one["target"] == "vendor"]
    assert row["missing"] == 1 and row["total"] == 2 and row["gain"]
    assert report["types"][0]["fields"][0]["rate"] == 0.5

    assert bot.call(server.object_resolve, slug, "Abaqus Standrd")["match"] == "none"
    (miss,) = bot.call(server.alias_candidates, type_slug=slug)["items"]
    assert miss["text"] == "Abaqus Standrd" and miss["suggestions"][0]["id"] == abaqus["id"]

    plan = bot.call(server.alias_candidate_apply, miss["id"], object_id=abaqus["id"])
    assert plan["applied"] is False and plan["aliases_after"] == ["Abaqus Standrd"]
    assert bot.call(server.object_resolve, slug, "Abaqus Standrd")["match"] == "none"
    done = bot.call(
        server.alias_candidate_apply, miss["id"], object_id=abaqus["id"], apply=True
    )
    assert done["applied"] is True and done["candidate"]["status"] == "attached"
    found = bot.call(server.object_resolve, slug, "Abaqus Standrd")
    assert found["match"] == "exact" and found["object"]["id"] == abaqus["id"]

    # 무시도 미리 보기가 먼저다.
    assert bot.call(server.object_resolve, slug, "엉뚱한이름")["match"] == "none"
    (other,) = bot.call(server.alias_candidates, type_slug=slug)["items"]
    preview = bot.call(server.alias_candidate_apply, other["id"], action="ignore")
    assert preview["applied"] is False and preview["candidate"]["status"] == "pending"
    ignored = bot.call(server.alias_candidate_apply, other["id"], action="ignore", apply=True)
    assert ignored["done"] == 1
    assert bot.call(server.alias_candidates, type_slug=slug)["items"] == []


def test_남은_일_알림_고아_파일을_도구로_본다(bot: Bot) -> None:
    items = bot.call(server.server_maintenance)
    assert isinstance(items, list) and all("key" in one and "count" in one for one in items)
    assert isinstance(bot.call(server.notifications), list)
    # 고아 파일 정리는 계획만 — 지울 것이 있으면 job_apply, 없으면 그렇다고 말한다.
    planned = bot.call(server.filestore_gc)
    assert planned["kind"] == "filestore_gc" and planned["status"] == "done", planned
    assert planned["result"]["applied"] is False and planned["result"]["summary"]
    if planned["result"]["ok"]:
        assert "job_apply" in planned["next"]
    else:
        assert "적용할 것이 없는" in planned["next"]


def test_자기소개는_서버가_아는_사실로_쓰고_whoami_가_싣는다(bot: Bot, db: Session) -> None:
    """같은 틀로 띄운 플랫폼 여럿이 붙으면 도구가 전부 같다 — 에이전트가 어디에 물을지 고르는
    단서가 이 소개다. 관리자 에이전트가 사실을 모아 초안을 쓰고, 미리 보기 뒤에 저장한다."""
    from app.modules.server.models import PlatformProfile

    db.query(PlatformProfile).delete()
    db.commit()
    try:
        got = bot.call(server.platform_profile)
        assert got["summary"] == "" and got["stale"] == ["자기소개를 아직 안 적었다"]
        assert any(one["key"] == "types" for one in got["facts"])  # 읽을 때 센 것
        plan = bot.call(server.platform_profile_update, summary="보고서 쌍둥이")
        assert plan["applied"] is False
        assert bot.call(server.whoami)["platform"]["summary"] == ""  # 미리 보기는 안 바꾼다
        done = bot.call(server.platform_profile_update, summary="보고서 쌍둥이", apply=True)
        assert done["profile"]["summary"] == "보고서 쌍둥이"
        platform = bot.call(server.whoami)["platform"]
        assert platform["summary"] == "보고서 쌍둥이" and platform["stale"] == []
    finally:
        db.query(PlatformProfile).delete()
        db.commit()


def test_규칙_기준을_도구로_정의하고_구성비를_읽고_건_보기를_제외로_푼다(bot: Bot) -> None:
    """열 가지 물음 ⑧(ADR 0015) — `metric_define` 이 규칙 기준을 받아 계획(규칙마다의 수 · 막힌
    규칙 · 기타)을 말하고, `metric_query` 가 구성비를 내고, 셀의 건 보기(`nf<번호>.` 제외
    묶음)를 `objects_list` 의 `exclude` 로 풀면 같은 수다."""
    kind = _uniq("case")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": kind,
                    "label": "기록",
                    "usage": "log",
                    "properties": [
                        {"key": "received", "label": "접수일", "data_type": "date"},
                        {"key": "action", "label": "조치 코드", "data_type": "text"},
                        {"key": "diag", "label": "진단 코드", "data_type": "text"},
                    ],
                }
            ]
        },
        apply=True,
    )
    for received, action, diag in [
        ("2026-01-05", "SW1", "C01"),  # SW(고객과실보다 앞)
        ("2026-01-20", "R10", "C01"),  # 고객과실
        ("2026-02-03", None, "C09"),  # 기타 — 조치 코드가 비었다
        ("2026-02-11", "SW2", None),  # SW
    ]:
        properties: dict[str, Any] = {"received": received}
        if action is not None:
            properties["action"] = action
        if diag is not None:
            properties["diag"] = diag
        bot.call(server.object_create, kind, label=received, properties=properties)
    slug = _uniq("m")
    spec = {
        "measure": "count",
        "time": {"address": "properties.received", "grain": "month"},
        "dimensions": [
            {
                "name": "nature",
                "label": "성격",
                "rules": [
                    {
                        "label": "SW",
                        "when": [{"field": "action", "op": "starts", "value": "SW"}],
                    },
                    {
                        "label": "고객과실",
                        "when": [{"field": "diag", "op": "eq", "value": "C01"}],
                    },
                    {
                        "label": "재작업",
                        "when": [{"field": "action", "op": "eq", "value": "SW1"}],
                    },
                ],
                "else": "기타",
            }
        ],
    }
    planned = bot.call(server.metric_define, slug, "성격", kind, spec)
    assert planned["ok"] is True, planned
    (rules,) = planned["rules"]
    assert [one["won"] for one in rules["rules"]] == [2, 1, 0]
    assert rules["rules"][2]["blocked"] is True and rules["other_count"] == 1
    saved = bot.call(server.metric_define, slug, "성격", kind, spec, apply=True)
    assert saved["job"]["status"] == "done", saved["job"]

    series = bot.call(
        server.metric_query, slug, shape="series", split="nature", composition=True
    )
    feb = {
        line["key"]: point["composition"]
        for line in series["lines"]
        for point in line["points"]
        if point["period"] == "2026-02-01"
    }
    assert feb == {"SW": 50.0, "기타": 50.0, "고객과실": 0.0}
    table = bot.call(server.metric_query, slug, dims=["nature"])
    for cell in table["cells"]:
        conditions: list[dict[str, Any]] = []
        for key, value in cell["drill"]["params"].items():
            head, rest = key.split(".", 1)
            field, op = rest.rsplit(".", 1)
            one: dict[str, Any] = {"field": field, "op": op, "value": value}
            if head.startswith("nf"):
                one["exclude"] = int(head[2:])
            conditions.append(one)
        listed = bot.call(server.objects_list, kind, conditions=conditions)
        assert listed["total"] == cell["count"], cell
    runs = bot.call(server.metric_runs, slug)
    assert runs[0]["rules"][0]["name"] == "nature"


# --- 장표(ADR 0037 4단계) ---------------------------------------------------------------


def test_장표_도구로_틀을_보고_만들고_고르고_글_초안을_쓴다(
    client: TestClient,
    admin: Signed,
    bot: Bot,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """선택 영역은 후보에서, 따라오는 영역은 저절로, 글은 「AI 초안」 으로 — 값은
    플랫폼에서만."""
    from tests.api.test_slides import _one_change_template

    made = client.post(
        "/api/slides/templates", json=_one_change_template(world), headers=admin.headers
    )
    assert made.status_code == 201, made.text
    template = made.json()
    listed = bot.call(server.slide_templates)
    mine = next(one for one in listed if one["id"] == template["id"])
    assert mine["subject_type_slug"] == world["model"]
    assert {one["key"] for one in mine["areas"]} >= {"asis", "tobe", "risks", "opinion"}

    slide = bot.call(server.slide_create, template["id"], world["models"]["A"]["id"])
    found = bot.call(server.slide_candidates, slide["id"], "asis")
    # 후보는 주제(모델 A)의 변경점만.
    assert {one["label"] for one in found["items"]} == {"핀 수", "재질"}
    pin = next(one["id"] for one in found["items"] if one["label"] == "핀 수")

    shown = bot.call(
        server.slide_update,
        slide["id"],
        picks={"asis": [pin]},
        texts={"opinion": "핀 수 변경 — 접촉 불량 · 핀 변형 리스크 확인 필요"},
    )
    areas = {one["key"]: one for one in shown["areas"]}
    assert areas["asis"]["records"][0]["values"] == {"변경 전": "핀 수 전"}
    assert areas["asis"]["records"][0]["line"] == "부품: 커넥터"
    assert [one["label"] for one in areas["risks"]["records"]] == ["접촉 불량", "핀 변형"]
    assert areas["risks"]["follows"] == "AS-IS"
    # AI 가 쓴 글은 초안으로 남는다 — 사람이 화면에서 고치면 풀린다.
    assert areas["opinion"]["ai_draft"] is True

    again = bot.call(server.slide_get, slide["id"])
    assert again["rendered_at"] and again["subject"]["label"] == "A"
    listed_slides = bot.call(server.slides_list, subject_id=world["models"]["A"]["id"])
    assert [one["id"] for one in listed_slides["items"]] == [slide["id"]]


def test_장표_틀을_도구로_세워_보고_만들고_고치고_지운다(
    client: TestClient,
    bot: Bot,
    world: dict[str, Any],  # noqa: F811
) -> None:
    """틀은 주제 하나로 세워 본 모양을 먼저 보이고(저장 안 함), 고칠 때 빠지는 영역 키를
    말한다. 쓰인 장표는 객체로 찾고, 장표가 남은 틀은 지우지 못한다(2026-10-25)."""
    from tests.api.test_slides import _template

    body = _template(world)
    subject = world["models"]["A"]["id"]
    with pytest.raises(ToolError, match="subject_id"):
        bot.call(server.slide_template_save, body)
    seen = bot.call(server.slide_template_save, body, subject_id=subject)
    assert seen["applied"] is False and seen["would"]["action"] == "create"
    areas = {one["key"]: one for one in seen["would"]["areas"]}
    assert {one["label"] for one in areas["asis"]["records"]} == {"핀 수", "재질"}
    assert all(one["name"] != body["name"] for one in bot.call(server.slide_templates))
    made = bot.call(server.slide_template_save, body, apply=True)
    assert made["name"] == body["name"] and made["slides"] == 0

    # 빠지는 영역 키 — 그 영역에 써 둔 글이 장표에서 안 보이게 된다.
    fewer = {**body, "areas": [one for one in body["areas"] if one["key"] != "opinion"]}
    plan = bot.call(
        server.slide_template_save, fewer, template_id=made["id"], subject_id=subject
    )
    assert plan["would"]["dropped_keys"] == ["opinion"]
    assert "opinion" in {one["key"] for one in plan["current"]["areas"]}

    # 쓰인 장표 — 주제로도, 실린 기록으로도(열어 본 뒤의 색인).
    slide = bot.call(server.slide_create, made["id"], subject)
    bot.call(server.slide_get, slide["id"])
    as_subject = bot.call(server.slides_list, object_id=subject)
    assert [(one["slide"]["id"], one["role"]) for one in as_subject] == [
        (slide["id"], "subject")
    ]
    as_record = bot.call(server.slides_list, object_id=world["changes"]["핀 수"]["id"])
    assert [(one["slide"]["id"], one["role"]) for one in as_record] == [
        (slide["id"], "record")
    ]
    assert "AS-IS" in as_record[0]["areas"]

    # 장표가 남은 틀은 지우지 못한다 — 장표를 먼저(미리 보기 → 지우기).
    with pytest.raises(ToolError, match="1장"):
        bot.call(server.config_delete, "slide_template", id=made["id"], apply=True)
    head = bot.call(server.config_delete, "slide", id=slide["id"])
    assert head["applied"] is False and head["current"]["title"] == slide["title"]
    bot.call(server.config_delete, "slide", id=slide["id"], apply=True)
    assert bot.call(server.slides_list, object_id=subject) == []
    bot.call(server.config_delete, "slide_template", id=made["id"], apply=True)
    assert all(one["id"] != made["id"] for one in bot.call(server.slide_templates))


def test_게시판은_도구로_목록과_글을_읽는다(
    client: TestClient, admin: Signed, bot: Bot
) -> None:
    title = _uniq("커넥터 규격")
    made = client.post(
        "/api/board/posts",
        json={"title": title, "body": "핀 규격 문서는 어디 있나요?"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    post = made.json()
    replied = client.post(
        f"/api/board/posts/{post['id']}/comments",
        json={"body": "기준정보 › 부품에 있습니다."},
        headers=admin.headers,
    )
    assert replied.status_code == 201, replied.text
    listed = bot.call(server.board, q=title)
    assert [(one["id"], one["comment_count"]) for one in listed["items"]] == [(post["id"], 1)]
    one = bot.call(server.board, post_id=post["id"])
    assert one["body"] == "핀 규격 문서는 어디 있나요?"
    assert [reply["body"] for reply in one["comments"]] == ["기준정보 › 부품에 있습니다."]


def test_추론한_선은_제안으로_남기고_사람이_정한_것만_확정한다(
    client: TestClient, member: Signed, bot: Bot
) -> None:
    """제안된 관계(ADR 0042) — 출발 객체를 못 고치는 토큰은 `relation_add` 가 거절되고
    `relation_propose` 는 된다(양 끝을 볼 수만 있으면). 줄마다 결과(만듦 · 이미 이어짐), 출처는
    AI(`mcp`) · 도구의 `origin_ref`. 열린 제안은 `object_get` 의 `related` 에 없다 — 확정해야
    관계다. 확정은 출발 객체를 고칠 수 있는 토큰만."""
    part, vendor, supplied = _uniq("part"), _uniq("vendor"), _uniq("supplied")
    bot.call(
        server.ontology_import,
        {
            "types": [{"slug": part, "label": "부품"}, {"slug": vendor, "label": "공급사"}],
            "relation_types": [
                {
                    "slug": supplied,
                    "label": "공급받음",
                    "src_type_slugs": [part],
                    "dst_type_slugs": [vendor],
                }
            ],
        },
        apply=True,
    )
    bolt = bot.call(server.object_create, part, label="볼트")
    acme = bot.call(server.object_create, vendor, label="ACME")
    beta = bot.call(server.object_create, vendor, label="BETA")
    bot.call(server.relation_add, part, bolt["id"], supplied, beta["id"], evidence_note="계약")

    token = client.post(
        "/api/auth/tokens",
        json={"name": _uniq("ai"), "scopes": ["read", "objects:write"]},
        headers=member.headers,
    )
    assert token.status_code == 201, token.text
    ai = Bot(token.json()["token"])
    with pytest.raises(ToolError):
        ai.call(server.relation_add, part, bolt["id"], supplied, acme["id"])
    got = ai.call(
        server.relation_propose,
        [
            {
                "src_object_id": bolt["id"],
                "relation": supplied,
                "dst_object_id": acme["id"],
                "confidence": 0.8,
                "evidence_note": "FMEA 12행",
            },
            {"src_object_id": bolt["id"], "relation": supplied, "dst_object_id": beta["id"]},
        ],
        origin_ref="FMEA.xlsx",
    )
    assert [one["status"] for one in got["rows"]] == ["created", "connected"], got
    proposal = got["rows"][0]["proposal"]
    assert proposal["origin"] == "mcp" and proposal["origin_ref"] == "FMEA.xlsx"
    assert proposal["can_decide"] is False

    # 열린 제안은 아직 관계가 아니다 — 관련 객체에 없고, 제안 목록에 있다.
    related = bot.call(server.object_get, part, bolt["id"])["related"]
    assert {one["object_id"] for one in related} == {beta["id"]}
    seen = ai.call(server.relation_proposals, type_slug=part, object_id=bolt["id"])
    assert [one["id"] for one in seen] == [proposal["id"]]
    mine = ai.call(server.relation_proposals, mine=True, relation=supplied)
    assert mine["total"] == 1

    with pytest.raises(ToolError, match="관리자"):
        ai.call(server.relation_proposal_decide, proposal["id"], "accept")
    accepted = bot.call(
        server.relation_proposal_decide, proposal["id"], "accept", note="사람이 확인"
    )
    assert accepted["status"] == "accepted" and accepted["relation_id"]
    related = bot.call(server.object_get, part, bolt["id"])["related"]
    assert {one["object_id"] for one in related} == {acme["id"], beta["id"]}


def test_문서는_읽은_판으로_쓰고_늦으면_덮지_않는다(bot: Bot) -> None:
    """백서 백필(ADR 0053) — AI 가 MCP 로 문서를 쓴다. 읽은 판을 `base_revision` 으로 보내고,
    그사이 바뀌었으면 서버의 거절이 그대로 온다(덮어쓰지 않는다). 판에는 토큰 이름이 남는다."""
    slug = _uniq("paper")
    bot.call(
        server.ontology_import,
        {
            "types": [
                {
                    "slug": slug,
                    "label": "백서",
                    "properties": [{"key": "body", "label": "본문", "data_type": "document"}],
                }
            ]
        },
        apply=True,
    )
    paper = bot.call(server.object_create, slug, label="힌지 내구 백서")
    empty = bot.call(server.document_read, slug, paper["id"], "body")
    assert empty["revision"] == 0

    written = bot.call(
        server.document_write,
        slug,
        paper["id"],
        "body",
        body="# 힌지 내구\n\n| 항목 | 값 |\n|---|---|\n| 회수 | 20만 |",
        base_revision=empty["revision"],
        note="백서 v1 반영",
    )
    assert written["revision"] == 1 and written["updated_via"].startswith("bot_")

    with pytest.raises(ToolError, match="OBJECTS-0149"):
        bot.call(
            server.document_write, slug, paper["id"], "body", body="덮기", base_revision=0
        )

    history = bot.call(server.document_revisions, slug, paper["id"], "body")
    assert [(one["revision"], one["note"]) for one in history] == [(1, "백서 v1 반영")]
    old = bot.call(server.document_read, slug, paper["id"], "body", revision=1)
    assert "| 회수 | 20만 |" in old["body"]
