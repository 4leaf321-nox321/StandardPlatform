"""찾기 길 — 글자 · 이름 · 값으로 객체를 고르는 API 의 목록(ADR 0113).

보는 범위의 판정이 둘이다 — 부서 범위(`VIEW_SCOPE=department`, ADR 0034)와 열람 제한(ADR 0112).
둘 다 `visible_owner_clause` 하나를 지나지만, 새 찾기 길이 그것을 빠뜨리면 가려야 할 객체의
이름 · 값이 그 길로 샌다. 그래서 찾기 길을 **여기 한 곳에** 적고, 두 판정마다 「못 보는 것이 안
나온다」 를 길마다 돌린다(`test_object_visibility.py` · `test_view_restrictions.py`). 뜻으로
찾기는 뜻의 자리가 있어야 해 `test_semantic.py` 가 따로 본다.
**새 찾기 길이 생기면 여기 적는다** — `test_object_visibility.py` 의 구조 시험이
명세(openapi)에서 찾는 인자(`q` · `name` · `query` · `meaning`)를 받거나 이름이
찾기인(`resolve` · `search` · `similar` ·
`candidates`) 길을 모아, 여기(`FINDERS` · `ELSEWHERE` · `NOT_OBJECTS`) 없으면 떨어진다.
숨은 객체가 샜는지는 **그 객체의 id 와 칸 값**으로 본다 — 이름은 묻는 말 그대로라 답이 묻는
말을
되풀이하면(진단의 `q`) 샌 것처럼 보인다.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi.testclient import TestClient

from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type


@dataclass(frozen=True)
class World:
    """찾을 거리 — 보이는 객체 하나와, 숨은 객체 둘(산 것 · 지운 것)."""

    type_slug: str
    secret: str  # 숨은 객체의 이름 — 찾는 말
    visible_id: str
    part_id: str  # 둘이 함께 가리키는 축 객체(비슷한 기록의 태그)
    hidden_ids: tuple[str, ...]
    hidden_values: tuple[str, ...]  # 숨은 객체의 칸 값 — 찾는 말과 다르다

    def leaked(self, text: str) -> list[str]:
        return [one for one in (*self.hidden_ids, *self.hidden_values) if one in text]


def build_world(
    client: TestClient,
    admin: Signed,
    *,
    hidden_workspace: str | None,
    hidden_level: str = "공개",
) -> World:
    """타입 하나(칸: 코드 · 점수 · 보안등급 · 부품)와 객체 넷. 숨은 둘은 `hidden_workspace`
    소유이고 보안등급이 `hidden_level` 이다 — 부서 범위면 남의 부서로, 열람 제한이면 값
    규칙으로 가린다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    task = _make_type(client, admin, label="과제", usage="log")
    _make_property(client, admin, task, key="code", label="코드", data_type="text")
    _make_property(client, admin, task, key="score", label="점수", data_type="number")
    _make_property(
        client,
        admin,
        task,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    _make_property(
        client,
        admin,
        task,
        key="part",
        label="부품",
        data_type="object_ref",
        ref_type_slug=part,
        multi=True,
    )
    axis = str(_make_object(client, admin, part, label=f"부품{tag}")["id"])
    visible = _make_object(
        client,
        admin,
        task,
        label=f"공개과제{tag}",
        properties={"code": f"V{tag}", "score": 1, "level": "공개", "part": [axis]},
    )
    # 태그를 안 가진 기록 — 모두가 가진 태그는 무게가 0 이라(ln(N/df)) 비슷한 기록이 비게 된다.
    _make_object(client, admin, task, label=f"딴과제{tag}", properties={"code": f"X{tag}"})
    secret = f"숨은과제{tag}"
    hidden = _make_object(
        client,
        admin,
        task,
        label=secret,
        workspace_slug=hidden_workspace,
        properties={"code": f"H{tag}비밀", "score": 2, "level": hidden_level, "part": [axis]},
    )
    gone = _make_object(
        client,
        admin,
        task,
        label=f"{secret} 옛것",
        workspace_slug=hidden_workspace,
        properties={"code": f"D{tag}비밀", "score": 3, "level": hidden_level, "part": [axis]},
    )
    dropped = client.delete(f"/api/objects/{task}/{gone['id']}", headers=admin.headers)
    assert dropped.status_code in (200, 204), dropped.text
    return World(
        type_slug=task,
        secret=secret,
        visible_id=str(visible["id"]),
        part_id=axis,
        hidden_ids=(str(hidden["id"]), str(gone["id"])),
        hidden_values=(f"H{tag}비밀", f"D{tag}비밀"),
    )


Call = Callable[[TestClient, dict[str, str], World], httpx.Response]


@dataclass(frozen=True)
class Finder:
    route: str  # 명세의 「메서드 경로」 — 구조 시험이 대조한다
    call: Call
    #: 시스템 관리자의 답에 숨은 것이 나와야 한다 — 이 길이 정말 그것을 찾는다는 증거(아니면 못
    #: 보는 사람의 답이 비어 통과하는 것이 아무것도 아니다). 수만 내는 길은 끈다.
    admin_sees: bool = True
    note: str = field(default="", compare=False)

    @property
    def name(self) -> str:
        return self.route


def _get(path: str, **params: Any) -> Call:
    def call(client: TestClient, headers: dict[str, str], w: World) -> httpx.Response:
        filled = {
            key: value.format(w=w) if isinstance(value, str) else value
            for key, value in params.items()
        }
        got: httpx.Response = client.get(path.format(w=w), params=filled, headers=headers)
        return got

    return call


def _post(path: str, body: Callable[[World], Any]) -> Call:
    def call(client: TestClient, headers: dict[str, str], w: World) -> httpx.Response:
        got: httpx.Response = client.post(path.format(w=w), json=body(w), headers=headers)
        return got

    return call


OBJECTS = "/api/objects/{w.type_slug}"

FINDERS: tuple[Finder, ...] = (
    Finder("GET /api/objects/{type_slug}", _get(OBJECTS, q="{w.secret}")),
    Finder(
        "GET /api/objects/{type_slug}/census",
        _get(f"{OBJECTS}/census", group_by="properties.code", q="{w.secret}"),
    ),
    Finder("GET /api/objects/{type_slug}/deleted", _get(f"{OBJECTS}/deleted", q="{w.secret}")),
    Finder(
        "GET /api/objects/{type_slug}/diagnose",
        _get(f"{OBJECTS}/diagnose", q="{w.secret}"),
        admin_sees=False,
        note="수와 까닭만 낸다",
    ),
    Finder(
        "GET /api/objects/{type_slug}/points",
        _get(
            f"{OBJECTS}/points",
            x="properties.score",
            group_by="properties.code",
            q="{w.secret}",
        ),
    ),
    Finder(
        "GET /api/objects/{type_slug}/points/export",
        _get(
            f"{OBJECTS}/points/export",
            format="csv",
            x="properties.score",
            group_by="properties.code",
            q="{w.secret}",
        ),
    ),
    Finder(
        "GET /api/objects/{type_slug}/summary",
        _get(f"{OBJECTS}/summary", group_by="properties.code", q="{w.secret}"),
    ),
    Finder(
        "GET /api/objects/{type_slug}/summary/export",
        _get(
            f"{OBJECTS}/summary/export",
            format="csv",
            group_by="properties.code",
            q="{w.secret}",
        ),
    ),
    Finder(
        "GET /api/objects/{type_slug}/resolve", _get(f"{OBJECTS}/resolve", name="{w.secret}")
    ),
    Finder(
        "POST /api/objects/{type_slug}/resolve-many",
        _post(f"{OBJECTS}/resolve-many", lambda w: {"names": [w.secret]}),
    ),
    Finder(
        "POST /api/objects/{type_slug}/similar",
        _post(f"{OBJECTS}/similar", lambda w: {"tags": {"part": [w.part_id]}}),
    ),
    Finder(
        "GET /api/objects/{type_slug}/{object_id}/similar",
        _get(OBJECTS + "/{w.visible_id}/similar"),
    ),
    Finder("GET /api/search", _get("/api/search", q="{w.secret}", type="{w.type_slug}")),
    Finder("GET /api/graph/search", _get("/api/graph/search", q="{w.secret}")),
    Finder(
        "GET /api/graph/subgraph",
        _get("/api/graph/subgraph", types="{w.type_slug}", q="{w.secret}"),
    ),
)

#: 따로 시험하는 찾기 길 — 차리기가 커서(장표 틀 · 지표 계산 · 검토함) 그 파일에서 본다.
_SPARQL = "test_rdf.py::test_SPARQL_은_읽기_토큰으로도_묻되_쓰는_말은_막고_보이는_것만"
ELSEWHERE: dict[str, str] = {
    "GET /api/slides/{slide_id}/areas/{area_key}/candidates": (
        "test_slides.py::"
        "test_주제를_못_보게_된_작성자는_후보도_저장도_막히고_아무것도_남지_않는다"
    ),
    "GET /api/metrics/{slug}/dims": "test_metrics.py::test_보이는_부서의_셀만_더한다",
    "GET /api/rdf/sparql": _SPARQL,
    "POST /api/rdf/sparql": _SPARQL,
    "GET /api/objects/alias-candidates": (
        "test_alias_suggest.py::"
        "test_부서를_가리지_않고_셈해_두고_읽을_때_그_사람에게_보이는_것만_남긴다"
    ),
    "GET /api/objects/alias-candidates/{candidate_id}": (
        "test_review.py::test_못_보는_부서의_항목은_안_보이고_멤버는_못_연다"
    ),
}

#: 이름이 찾기 같지만 객체를 고르지 않는 길 — 까닭과 함께.
NOT_OBJECTS: dict[str, str] = {
    "GET /api/accounts": "계정 목록 — 시스템 관리자가 아이디 · 이름으로 찾는다",
    "GET /api/board/posts": "게시판 글",
    "GET /api/call-examples": "AI 호출 예시(ADR 0111) — 사람이 적은 글",
    "GET /api/ext/jajuverify/meetings": "확장의 회의 기록",
    "GET /api/slides": "장표 목록 — 주제 제목의 가림은 test_slides.py 가 본다",
    "POST /api/objects/alias-candidates/decide": "검토함의 결정(쓰기)",
    "POST /api/objects/alias-candidates/{candidate_id}/attach": "검토함의 붙이기(쓰기)",
}
