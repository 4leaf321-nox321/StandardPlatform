"""SPARQL 사본(ADR 0070) — **메모리 그래프와 같은 트리플**, 묻는 길이 맞게 갈린다.

사본은 밤에 DB 에서 N-Triples 를 흘려 쓰고(`copyexport`) Oxigraph 에 싣는다(`copycli`). 메모리
그래프(`export.data_graph`)와 모양이 어긋나면 같은 SPARQL 이 길에 따라 다른 답을 낸다 — 그래서
같은 세계를 둘로 만들어 견준다.
"""

from __future__ import annotations

import asyncio
import io
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from rdflib import RDF, BNode, Graph, URIRef
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.objects.models import ObjectRelation
from app.modules.rdf import copycli, copyexport, export, store
from app.modules.rdf import routes as rdf_routes
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_aliases import _aliases
from tests.api.test_edge_fields import _bom_kind
from tests.api.test_ontology import _link, _make_object, _make_property, _make_type


@pytest.fixture
def world(client: TestClient, admin: Signed) -> dict[str, Any]:
    vendor = _make_type(client, admin, label="업체", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="optional")
    for key, kind, extra in (
        ("weight", "number", {}),
        ("note", "text", {}),
        ("grade", "enum", {"enum_options": ["A", "B"]}),
        ("made", "date", {}),
        ("ok", "bool", {}),
        ("tags", "text", {"multi": True}),
    ):
        _make_property(client, admin, part, key=key, label=key, data_type=kind, **extra)
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    product = _make_type(client, admin, label="제품", key_policy="optional")
    kind = _bom_kind(client, admin, product, part)
    kr = _make_object(client, admin, vendor, label='한국 "업체"', key="KR-1")
    x = _make_object(
        client,
        admin,
        part,
        label="X 부품\n둘째 줄",
        key="X/1 한",
        properties={
            "weight": 2.5,
            "note": "메모",
            "grade": "A",
            "made": "2026-03-01",
            "ok": True,
            "tags": ["a", "b"],
            "vendor": kr["id"],
        },
    )
    y = _make_object(client, admin, part, label="Y", properties={"weight": 3})
    p1 = _make_object(client, admin, product, label="P1", key="P-1")
    assert _aliases(client, admin, part, x["id"], ["엑스"]).status_code == 200
    plain = _link(client, admin, product, p1["id"], kind, x["id"], properties={"qty": 1})
    dated = _link(
        client,
        admin,
        product,
        p1["id"],
        kind,
        y["id"],
        properties={"qty": 2},
        valid_from="2026-01-01",
    )
    assert plain.status_code == dated.status_code == 201, dated.text
    return {
        "types": [vendor, part, product],
        "kind": kind,
        "ids": {"X": x["id"], "Y": y["id"], "P1": p1["id"], "KR": kr["id"]},
        "edges": {"dated": dated.json()["relation_id"]},
    }


def _ours(graph: Graph, slugs: list[str]) -> tuple[set[Any], set[frozenset[Any]]]:
    """이 세계의 트리플 — 객체 IRI 가 주어인 것, 그리고 구체화한 진술(빈 노드)은 그 몸통의
    모양."""
    prefixes = [f"{store.COPY_BASE}o/{slug}/" for slug in slugs]

    def mine(node: Any) -> bool:
        return isinstance(node, URIRef) and any(str(node).startswith(one) for one in prefixes)

    plain = {(s, p, o) for s, p, o in graph if mine(s)}
    said = set()
    for statement in graph.subjects(RDF.type, RDF.Statement):
        assert isinstance(statement, BNode)
        body = frozenset((p, o) for p, o in graph.predicate_objects(statement))
        if any(mine(o) for _p, o in body):
            said.add(body)
    return plain, said


def test_사본은_메모리_그래프와_같은_트리플을_낸다(
    db: Session, admin: Signed, world: dict[str, Any]
) -> None:
    """객체 · 인터페이스 · 이름 · 식별자 · 값(형마다) · 별칭 · 참조 · 오늘 유효한 관계 ·
    기간 · 고정(구체화한 진술). 이름의 따옴표 · 줄바꿈, 식별자의 `/` · 한글(IRI 에서 퍼센트
    인코딩)도."""
    db.execute(
        update(ObjectRelation)
        .where(ObjectRelation.id == uuid.UUID(world["edges"]["dated"]))
        .values(pinned_revision="B", pinned_at=datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC))
    )
    user = db.scalar(select(User).where(User.email == admin.email))
    assert user is not None
    memory = export.data_graph(db, export.Names(store.COPY_BASE), None, user=user)
    out = io.StringIO()
    written = copyexport.write(db, out)
    db.rollback()
    copied = Graph().parse(data=out.getvalue(), format="nt")
    want_plain, want_said = _ours(memory, world["types"])
    got_plain, got_said = _ours(copied, world["types"])
    assert got_plain == want_plain
    # 진술 둘 — 기간 · 고정이 있는 선, 그리고 칸(수량)만 있는 선(관계의 칸이 진술로 나간다).
    assert got_said == want_said and len(got_said) == 2
    quantities = {str(o) for body in got_said for p, o in body if str(p).endswith("-qty")}
    assert quantities == {"1", "2"}
    # 쓴 줄 수 — 같은 줄이 두 번 나올 수 있다(부서마다 같은 식별자를 쓰는 두 객체는 사본에서
    # IRI 하나다). 사본은 그것을 하나로 친다.
    assert written.triples == out.getvalue().count("\n") >= len(copied)
    # 메모리 그래프가 내는 것을 사본도 낸다 — 몇 가지를 눈으로도.
    texts = {str(o) for _s, _p, o in got_plain}
    assert {"X 부품\n둘째 줄", "엑스", "메모", "2.5", "2026-03-01"} <= texts


def test_사본이_있으면_사본으로_묻고_없거나_추론이면_메모리로(
    client: TestClient,
    admin: Signed,
    world: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    part = world["types"][1]
    asked = {
        "query": (
            "PREFIX sp: <http://testserver/ns#> SELECT ?l WHERE { ?p a sp:"
            + part
            + " ; <http://www.w3.org/2000/01/rdf-schema#label> ?l } ORDER BY ?l"
        ),
        "types": [part],
    }
    memory = client.post("/api/rdf/query", json=asked, headers=admin.headers).json()
    assert memory["source"] == "memory"

    assert copycli.load(tmp_path) == 0
    monkeypatch.setattr(get_settings(), "rdf_store_dir", str(tmp_path))
    copied = client.post("/api/rdf/query", json=asked, headers=admin.headers).json()
    assert copied["source"] == "copy" and copied["copied_at"]
    assert copied["rows"] == memory["rows"] == [{"l": "X 부품\n둘째 줄"}, {"l": "Y"}]
    # IRI 는 요청의 바탕으로 돌아온다(사본의 바탕이 안 보인다).
    iri = client.post(
        "/api/rdf/query",
        json={"query": asked["query"].replace("SELECT ?l", "SELECT ?p ?l")},
        headers=admin.headers,
    ).json()
    assert all(row["p"].startswith("http://testserver/o/") for row in iri["rows"])
    # 추론은 메모리로(사본에는 추론이 없다).
    inferred = client.post(
        "/api/rdf/query", json={**asked, "infer": True}, headers=admin.headers
    ).json()
    assert inferred["source"] == "memory"
    # 두 번째 싣기는 반대쪽 폴더 — 바꿔 끼운다.
    assert copycli.load(tmp_path) == 0
    assert (tmp_path / store.ACTIVE).resolve().name == "slot-b"


def test_표준_SPARQL_창구는_사본에_묻고_JSON_결과를_준다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    world: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = (
        "PREFIX sp: <http://testserver/ns#> SELECT ?k WHERE { ?p a sp:"
        + world["types"][2]
        + " ; <http://purl.org/dc/terms/identifier> ?k }"
    )
    monkeypatch.setattr(get_settings(), "rdf_store_dir", str(tmp_path / "없음"))
    missing = client.get("/api/rdf/sparql", params={"query": query}, headers=admin.headers)
    assert (
        missing.status_code == 503 and "사본이 없습니다" in missing.json()["error"]["message"]
    )

    assert copycli.load(tmp_path) == 0
    monkeypatch.setattr(get_settings(), "rdf_store_dir", str(tmp_path))
    got = client.get("/api/rdf/sparql", params={"query": query}, headers=admin.headers)
    assert got.status_code == 200, got.text
    assert got.headers["content-type"].startswith("application/sparql-results+json")
    assert got.headers["x-sp-copied-at"] and got.headers["x-sp-truncated"] == "false"
    assert got.json() == {
        "head": {"vars": ["k"]},
        "results": {"bindings": [{"k": {"type": "literal", "value": "P-1"}}]},
    }
    body = client.post(
        "/api/rdf/sparql",
        content=query.encode(),
        headers={**admin.headers, "Content-Type": "application/sparql-query"},
    )
    form = client.post(
        "/api/rdf/sparql",
        data={"query": query},
        headers=admin.headers,
    )
    assert body.json() == form.json() == got.json()
    ask = client.get(
        "/api/rdf/sparql", params={"query": "ASK { ?s ?p ?o }"}, headers=admin.headers
    )
    assert ask.json() == {"head": {}, "boolean": True}
    for bad in (
        "DELETE WHERE { ?s ?p ?o }",
        "SELECT * WHERE { SERVICE <http://x> { ?s ?p ?o } }",
    ):
        refused = client.get("/api/rdf/sparql", params={"query": bad}, headers=admin.headers)
        assert refused.status_code == 409, bad
    # 차단어가 글자 · IRI 안에 있을 뿐인 읽기는 통과한다(2026-11-28 — 전에는 409).
    for fine in (
        "SELECT ?l WHERE { ?x <http://www.w3.org/2000/01/rdf-schema#label> ?l "
        'FILTER(CONTAINS(STR(?l), "Drop")) }',
        'ASK { ?x <http://www.w3.org/2000/01/rdf-schema#label> "Load case 1"@ko }',
        "SELECT ?x WHERE { ?x <http://example.org/load/p> ?o }",
    ):
        passed = client.get("/api/rdf/sparql", params={"query": fine}, headers=admin.headers)
        assert passed.status_code == 200, (fine, passed.text)
    assert client.get("/api/rdf/sparql", params={"query": query}).status_code == 401
    # 일반 사용자도 묻는다(보는 범위가 전부인 설치).
    assert (
        client.get(
            "/api/rdf/sparql", params={"query": query}, headers=member.headers
        ).status_code
        == 200
    )


def _fake_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """사본을 흉내 낸다 — 창구가 사본에 넘긴 질의를 적고, 묻는 것마다 참으로 답한다."""
    asked: list[str] = []
    found = store.Copy(
        path=tmp_path,
        copied_at="2026-12-19T00:00:00+00:00",
        triples=0,
        objects=0,
        sp_version=None,
    )
    monkeypatch.setattr(store, "available", lambda: found)

    def run(
        copy: store.Copy, query: str, *, base: str, prefixes: dict[str, str], limit: int
    ) -> dict[str, Any]:
        asked.append(query)
        return {"kind": "ask", "answer": True}

    monkeypatch.setattr(store, "run", run)
    return asked


def _ask_of(length: int) -> str:
    """정확히 `length` 자인 ASK — 부품 번호를 `VALUES` 에 담은 꼴(바깥 도구가 보내는 모양)."""
    head = "ASK { VALUES ?k { "
    tail = " } ?x <http://purl.org/dc/terms/identifier> ?k }"
    room = length - len(head) - len(tail)
    values = "".join(f'"PT-{n:05d}" ' for n in range(room // 11))
    return head + values.ljust(room) + tail


def _sparql(client: TestClient, admin: Signed, shape: str, query: str) -> httpx.Response:
    """SPARQL 1.1 Protocol 의 세 모양으로 묻는다 — `get` · `body` · `form`."""
    got: httpx.Response
    if shape == "get":
        got = client.get("/api/rdf/sparql", params={"query": query}, headers=admin.headers)
    elif shape == "body":
        got = client.post(
            "/api/rdf/sparql",
            content=query.encode(),
            headers={**admin.headers, "Content-Type": "application/sparql-query"},
        )
    else:
        got = client.post("/api/rdf/sparql", data={"query": query}, headers=admin.headers)
    return got


def test_표준_SPARQL_창구는_2만_자를_넘는_질의를_파싱하기_전에_413_으로_거절한다(
    client: TestClient, admin: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`/query` 에는 2만 자 상한이 있는데 바깥 창구에는 없었다 — 부품 번호 수만 개를
    `VALUES` 에 담은 질의 하나가 파싱에만 수 초 ~ 수십 초를 썼다(2026-12-19 점검: 2만 줄에
    9.8초). 세 모양(GET · 몸통 · 폼) 모두 같은 상한이고, 넘으면 검사(파싱)에 들어가지
    않는다."""
    asked = _fake_copy(monkeypatch, tmp_path)
    checked: list[int] = []
    real = rdf_routes._check

    def check(text: str, names: export.Names) -> None:
        checked.append(len(text))
        real(text, names)

    monkeypatch.setattr(rdf_routes, "_check", check)
    fits, over = _ask_of(rdf_routes.MAX_QUERY), _ask_of(rdf_routes.MAX_QUERY + 1)
    for shape in ("get", "body", "form"):
        passed = _sparql(client, admin, shape, fits)
        assert passed.status_code == 200, (shape, passed.text)
        refused = _sparql(client, admin, shape, over)
        assert refused.status_code == 413, (shape, refused.text)
        error = refused.json()["error"]
        assert error["code"] == code("RDF", 16)
        assert error["details"] == {"max_chars": 20_000, "chars": 20_001}
    assert checked == [20_000] * 3
    assert asked == [fits] * 3


def test_표준_SPARQL_창구는_몸통을_상한까지만_받는다(
    client: TestClient, admin: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """앱에는 몸통 크기 상한이 없다(이중화 nginx 는 512MB 까지 들인다) — 글자 상한을 넘는 것이
    확실한 몸통은 다 받지 않고 413 이다. 밝힌 크기가 넘으면 받기 전에, 안 밝혔으면 받다가.
    로그인은 그보다 먼저 본다."""
    asked = _fake_copy(monkeypatch, tmp_path)
    big = b"ASK {}" + b" " * rdf_routes._MAX_BODY
    sparql = {"Content-Type": "application/sparql-query"}
    anonymous = client.post("/api/rdf/sparql", content=big, headers=sparql)
    assert anonymous.status_code == 401, anonymous.text
    declared = client.post("/api/rdf/sparql", content=big, headers={**admin.headers, **sparql})
    assert declared.status_code == 413, declared.text
    assert declared.json()["error"]["details"] == {
        "max_chars": 20_000,
        "body_bytes": len(big),
    }
    # 크기를 안 밝힌 몸통(chunked) — 받으며 세다가 끊는다.
    streamed = client.post(
        "/api/rdf/sparql",
        content=iter([big[:1_000], big[1_000:]]),
        headers={**admin.headers, **sparql},
    )
    assert streamed.status_code == 413, streamed.text
    assert streamed.json()["error"]["code"] == code("RDF", 16)
    assert asked == []


def test_표준_SPARQL_창구의_검사는_이벤트_루프_밖에서_돈다(
    client: TestClient, admin: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """검사(정규식 + rdflib 파싱)는 2만 자 안에서도 수 초가 걸릴 수 있다 — 이벤트 루프에서 돌면
    그동안 그 웹 프로세스의 화면 · API 요청이 모두 멈춘다(2026-12-19 점검: `async def` 경로가
    파싱을 루프에서 돌렸다)."""
    _fake_copy(monkeypatch, tmp_path)
    where: list[str] = []
    real = rdf_routes._check

    def check(text: str, names: export.Names) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            where.append("thread")
        else:
            where.append("event loop")
        real(text, names)

    monkeypatch.setattr(rdf_routes, "_check", check)
    for shape in ("get", "body", "form"):
        got = _sparql(client, admin, shape, "ASK { ?s ?p ?o }")
        assert got.status_code == 200, (shape, got.text)
    assert where == ["thread"] * 3


def test_표준_SPARQL_창구는_UTF8_이_아닌_몸통을_409_로_거절한다(
    client: TestClient, admin: Signed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """몸통의 잘못된 바이트(0xff …)는 디코드 오류가 그대로 500 이었다(2026-12-19 점검) — 보낸
    쪽이 고칠 일이라 409 로, 몇 번째 바이트인지 말한다."""
    _fake_copy(monkeypatch, tmp_path)
    for kind, sent in (
        ("application/sparql-query", b"ASK { ?s ?p \xff }"),
        ("application/x-www-form-urlencoded", b"query=ASK { ?s ?p \xff }"),
    ):
        got = client.post(
            "/api/rdf/sparql", content=sent, headers={**admin.headers, "Content-Type": kind}
        )
        assert got.status_code == 409, (kind, got.text)
        error = got.json()["error"]
        assert error["code"] == code("RDF", 13)
        at = sent.index(b"\xff") + 1
        assert f"{at}번째 바이트" in error["message"], error


def test_부서로_좁힌_설치에서는_사본에_못_묻고_메모리로_간다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    world: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    department_scope: None,
) -> None:
    assert copycli.load(tmp_path) == 0
    monkeypatch.setattr(get_settings(), "rdf_store_dir", str(tmp_path))
    part = world["types"][1]
    asked = {
        "query": f"PREFIX sp: <http://testserver/ns#> SELECT ?p WHERE {{ ?p a sp:{part} }}",
        "types": [part],
    }
    answered = client.post("/api/rdf/query", json=asked, headers=member.headers)
    assert answered.status_code == 200 and answered.json()["source"] == "memory"
    denied = client.get(
        "/api/rdf/sparql", params={"query": asked["query"]}, headers=member.headers
    )
    assert denied.status_code == 403 and "모든 부서" in denied.json()["error"]["message"]


def test_사본의_질의는_시간_상한에서_끊긴다(
    client: TestClient,
    admin: Signed,
    world: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oxigraph 의 질의에는 시간 상한이 없다 — 따로 도는 프로세스로 돌려 끊는다."""
    assert copycli.load(tmp_path) == 0
    monkeypatch.setattr(get_settings(), "rdf_store_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "rdf_query_seconds", 1)
    endless = (
        "SELECT (COUNT(*) AS ?n) WHERE "
        "{ ?a ?b ?c . ?d ?e ?f . ?g ?h ?i . ?j ?k ?l . ?m ?n2 ?o }"
    )
    cut = client.post("/api/rdf/query", json={"query": endless}, headers=admin.headers)
    assert cut.status_code == 504, cut.text
    assert "초 안에 끝나지 않았습니다" in cut.json()["error"]["message"]
