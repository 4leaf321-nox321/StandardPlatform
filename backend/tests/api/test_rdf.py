"""RDF/OWL 내보내기 — 정의 · 데이터가 형식 온톨로지가 되고, **추론기가 상속 · 역관계 · 이행을
푼다.**"""

from __future__ import annotations

import re
import uuid
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from rdflib import DCTERMS, OWL, RDF, RDFS, Graph, URIRef
from sqlalchemy.orm import Session

from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _import, _make_object, _make_property, _make_type, _uniq


def _turtle(client: TestClient, admin: Signed, path: str) -> Graph:
    response = client.get(path, headers=admin.headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/turtle")
    return Graph().parse(data=response.text, format="turtle")


def test_정의와_데이터가_OWL_RDF_로_나가고_추론이_된다(
    client: TestClient, admin: Signed
) -> None:
    # 제품(인터페이스) ⊃ 개발모델. 모델은 과제를 참조하고(역방향 이름 있음), 과제끼리 「선행」
    # 관계(이행). 「개발모델은 제품이다」 는 인터페이스 구현이다(ADR 0006).
    product = _uniq("product")
    client.post(
        "/api/ontology/interfaces",
        json={"slug": product, "label": "제품"},
        headers=admin.headers,
    ).raise_for_status()
    model = _make_type(client, admin, label="개발모델", key_policy="required")
    task = _make_type(client, admin, label="과제", key_policy="required")
    precedes = f"precedes_{task[-6:]}"
    assert (
        client.patch(
            f"/api/ontology/types/{model}",
            json={"interface_slugs": [product]},
            headers=admin.headers,
        ).status_code
        == 200
    )
    client.post(
        f"/api/ontology/types/{model}/properties",
        json={
            "key": "task",
            "label": "과제",
            "data_type": "object_ref",
            "ref_type_slug": task,
            "inverse_label": "개발모델",
        },
        headers=admin.headers,
    ).raise_for_status()
    made = client.post(
        "/api/ontology/relation-types",
        json={
            "slug": precedes,
            "label": "선행",
            "inverse_label": "후행",
            "transitive": True,
            "acyclic": True,
            "src_type_slugs": [task],
            "dst_type_slugs": [task],
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    t1 = _make_object(client, admin, task, label="과제 1", key="T1")
    t2 = _make_object(client, admin, task, label="과제 2", key="T2")
    t3 = _make_object(client, admin, task, label="과제 3", key="T3")
    _make_object(
        client, admin, model, label="모델 A", key="M-A", properties={"task": t2["id"]}
    )
    for src, dst in ((t1, t2), (t2, t3)):
        client.post(
            f"/api/objects/{task}/{src['id']}/relations",
            json={"relation": precedes, "dst_object_id": dst["id"]},
            headers=admin.headers,
        ).raise_for_status()

    schema = _turtle(client, admin, "/api/rdf/schema")
    ns = "http://testserver/ns#"
    cls_model, cls_product = URIRef(ns + model), URIRef(ns + product)
    assert (cls_model, RDF.type, OWL.Class) in schema
    assert (cls_model, RDFS.subClassOf, cls_product) in schema
    ref = URIRef(f"{ns}{model}.task")
    assert (ref, RDF.type, OWL.ObjectProperty) in schema
    assert (ref, RDFS.range, URIRef(ns + task)) in schema
    assert (URIRef(f"{ns}{model}.task.inverse"), OWL.inverseOf, ref) in schema
    rel = URIRef(f"{ns}rel.{precedes}")
    assert (rel, RDF.type, OWL.TransitiveProperty) in schema

    data = _turtle(client, admin, f"/api/rdf/data?type={model}&type={task}")
    iri_m1 = URIRef(f"http://testserver/o/{model}/M-A")
    iri_t1, iri_t2, iri_t3 = (URIRef(f"http://testserver/o/{task}/T{n}") for n in (1, 2, 3))
    assert (iri_m1, RDF.type, cls_model) in data
    assert (iri_m1, ref, iri_t2) in data
    assert (iri_t1, rel, iri_t2) in data and (iri_t2, rel, iri_t3) in data
    # 구현한 인터페이스는 **직접 실린다** — 추론 없이도 「제품인 것 전부」 가 답한다(ADR 0006).
    assert (iri_m1, RDF.type, cls_product) in data
    # 이행은 저장된 것만 — 추론은 여기 없다.
    assert (iri_t1, rel, iri_t3) not in data

    inferred = _turtle(client, admin, f"/api/rdf/inferred?type={model}&type={task}")
    # 역관계: 과제 2 의 개발모델은 모델 A. 이행: 1 → 3.
    # (제품인 것은 이미 실려 있어 추론이 되풀이하지 않는다.)
    assert (iri_m1, RDF.type, cls_product) not in inferred
    assert (iri_t2, URIRef(f"{ns}{model}.task.inverse"), iri_m1) in inferred
    assert (iri_t1, rel, iri_t3) in inferred
    assert (iri_m1, RDF.type, cls_model) not in inferred  # 이미 있던 것은 안 되풀이한다
    # **어휘 공리는 섞이지 않는다.** `rdf:HTML a rdfs:Datatype` 같은 것이 수백 줄 나오면 새로
    # 알게 된 사실이 그 속에 묻힌다(실측).
    vocab = (
        "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "http://www.w3.org/2000/01/rdf-schema#",
    )
    assert not [one for one in inferred.subjects() if str(one).startswith(vocab)]

    # 다른 형식도 같은 내용.
    jsonld = client.get("/api/rdf/schema?format=jsonld", headers=admin.headers)
    assert jsonld.headers["content-type"].startswith("application/ld+json")
    assert (cls_model, RDFS.subClassOf, cls_product) in Graph().parse(
        data=jsonld.text, format="json-ld"
    )


def test_상위_타입은_없어졌다_이유를_말하고_거절한다(
    client: TestClient, admin: Signed
) -> None:
    """**조용히 무시하지 않는다** — 무시하면 보낸 쪽은 계층이 적용된 줄 안다. 화면(타입 수정)과
    파일(정의 가져오기) 둘 다 인터페이스로 가라고 말한다."""
    a = _make_type(client, admin, label="A")
    refused = client.patch(
        f"/api/ontology/types/{a}", json={"parent_slug": "nope"}, headers=admin.headers
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"].endswith("ONTOLOGY-0028")
    assert "인터페이스" in refused.json()["error"]["message"]

    by_file = _import(client, admin, {"types": [{"slug": a, "parent_slug": "nope"}]})
    assert by_file.status_code == 409, by_file.text
    assert "interfaces" in by_file.json()["error"]["message"]

    # 스키마에는 상위 타입 대신 구현 인터페이스가 실린다.
    types = {
        one["slug"]: one
        for one in client.get("/api/ontology/schema", headers=admin.headers).json()["types"]
    }
    assert "parent_slug" not in types[a]
    assert types[a]["interface_slugs"] == []


def test_인터페이스는_클래스이고_공통_속성은_구현_타입_속성의_상위다(
    client: TestClient, admin: Signed
) -> None:
    """**추론 없이도** 「설비인 것 전부」 와 「설비의 제조사」 가 답한다 — 객체에 인터페이스
    `rdf:type` 이 직접 실리고, 타입의 속성은 공통 속성의 `rdfs:subPropertyOf` 다(ADR 0006)."""
    equip = _uniq("equip")
    client.post(
        "/api/ontology/interfaces",
        json={"slug": equip, "label": "설비"},
        headers=admin.headers,
    ).raise_for_status()
    client.post(
        f"/api/ontology/interfaces/{equip}/properties",
        json={"key": "maker", "label": "제조사", "data_type": "text"},
        headers=admin.headers,
    ).raise_for_status()
    tester = _make_type(client, admin, label="시험장비", interface_slugs=[equip])
    meter = _make_type(client, admin, label="계측기", interface_slugs=[equip])
    _make_object(client, admin, tester, label="시험기 1", properties={"maker": "A사"})
    _make_object(client, admin, meter, label="계측기 1", properties={"maker": "B사"})

    ns = "http://testserver/ns#"
    schema = _turtle(client, admin, "/api/rdf/schema")
    assert (URIRef(ns + equip), RDF.type, OWL.Class) in schema
    assert (URIRef(f"{ns}{equip}.maker"), RDFS.domain, URIRef(ns + equip)) in schema
    for kind in (tester, meter):
        assert (URIRef(ns + kind), RDFS.subClassOf, URIRef(ns + equip)) in schema
        assert (
            URIRef(f"{ns}{kind}.maker"),
            RDFS.subPropertyOf,
            URIRef(f"{ns}{equip}.maker"),
        ) in schema

    # 인터페이스 slug 로 고르면 구현 타입 전부 — 추론 없이 `a sp:<인터페이스>`.
    asked = client.post(
        "/api/rdf/query",
        json={
            "query": (
                f"PREFIX sp: <{ns}>\n"
                "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
                "SELECT ?name ?maker WHERE { "
                f"?x a sp:{equip} ; rdfs:label ?name ; ?p ?maker . "
                f"?p rdfs:subPropertyOf sp:{equip}.maker }} ORDER BY ?name"
            ),
            "types": [equip],
        },
        headers=admin.headers,
    )
    assert asked.status_code == 200, asked.text
    rows = asked.json()["rows"]
    assert [(str(one["name"]), str(one["maker"])) for one in rows] == [
        ("계측기 1", "B사"),
        ("시험기 1", "A사"),
    ]

    # **이름을 바꾸면 다음 질의가 새 이름을 본다** — 캐시 판에 인터페이스가 들어 있다.
    client.patch(
        f"/api/ontology/interfaces/{equip}", json={"label": "장비"}, headers=admin.headers
    ).raise_for_status()
    renamed = client.post(
        "/api/rdf/query",
        json={
            "query": (
                f"PREFIX sp: <{ns}>\n"
                "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
                f"SELECT ?label WHERE {{ sp:{equip} rdfs:label ?label }}"
            ),
            "types": [equip],
        },
        headers=admin.headers,
    )
    assert [str(one["label"]) for one in renamed.json()["rows"]] == ["장비"]


@pytest.mark.usefixtures("department_scope")
def test_목록에서_안_보이는_남의_부서_객체는_RDF_로도_안_나간다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """**가린 것은 어느 길로도 가려져야 한다.** 예전에는 `/rdf/data` · `/rdf/query` 가 로그인만
    보고 전부 내서, 목록에서 안 보이는 남의 부서 객체가 RDF · SPARQL(MCP `rdf_query`)로는
    읽혔다."""
    other = Workspace(slug=f"o-{uuid.uuid4().hex[:6]}", name="다른 부서")
    db.add(other)
    db.commit()
    part = _make_type(client, admin, label="부품", key_policy="required")
    for workspace, key in (
        (other.slug, "HIDDEN-1"),
        (member.workspace, "MINE-1"),
        (None, "ALL-1"),
    ):
        made = client.post(
            f"/api/objects/{part}",
            json={"workspace_slug": workspace, "key": key, "label": key},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text

    def keys(who: Signed) -> set[str]:
        graph = _turtle(client, who, f"/api/rdf/data?type={part}")
        return {str(one) for one in graph.objects(None, DCTERMS.identifier)}

    assert keys(member) == {"MINE-1", "ALL-1"}
    assert keys(admin) == {"HIDDEN-1", "MINE-1", "ALL-1"}

    query = {
        "query": "SELECT ?k WHERE { ?x <http://purl.org/dc/terms/identifier> ?k }",
        "types": [part],
    }

    def asked(who: Signed) -> set[str]:
        got = client.post("/api/rdf/query", json=query, headers=who.headers)
        assert got.status_code == 200, got.text
        return {row["k"] for row in got.json()["rows"]}

    # 관리자가 먼저 세운 그래프를 멤버가 받아 가지 않는다(캐시 열쇠에 보이는 범위가 있다).
    assert asked(admin) == {"HIDDEN-1", "MINE-1", "ALL-1"}
    assert asked(member) == {"MINE-1", "ALL-1"}


@pytest.mark.usefixtures("department_scope")
def test_SPARQL_은_읽기_토큰으로도_묻되_쓰는_말은_막고_보이는_것만(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """질의는 POST 지만 읽기다 — 읽기(`read`) 토큰으로 물을 수 있어야 MCP 로 들어온 AI 가 여러
    타입을 잇는 물음을 묻는다. 토큰의 주인이 보는 것만 나오고, 쓰는 말은 토큰이어도 막힌다."""
    other = Workspace(slug=f"o-{uuid.uuid4().hex[:6]}", name="다른 부서")
    db.add(other)
    db.commit()
    part = _make_type(client, admin, label="부품", key_policy="required")
    for workspace, key in ((other.slug, "HIDDEN-1"), (member.workspace, "MINE-1")):
        made = client.post(
            f"/api/objects/{part}",
            json={"workspace_slug": workspace, "key": key, "label": key},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text

    def token(who: Signed, scopes: list[str]) -> dict[str, str]:
        made = client.post(
            "/api/auth/tokens", json={"name": "질의", "scopes": scopes}, headers=who.headers
        )
        assert made.status_code == 201, made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    reading = token(member, ["read"])
    query = {
        "query": "SELECT ?k WHERE { ?x <http://purl.org/dc/terms/identifier> ?k }",
        "types": [part],
    }
    asked = client.post("/api/rdf/query", json=query, headers=reading)
    assert asked.status_code == 200, asked.text
    assert {row["k"] for row in asked.json()["rows"]} == {"MINE-1"}

    # 쓰는 말은 토큰이어도 경로가 거절한다 — 읽기로 연 것은 「묻기」 뿐이다.
    sneaky = client.post(
        "/api/rdf/query",
        json={"query": "DELETE WHERE { ?s ?p ?o } ; SELECT ?s WHERE { ?s ?p ?o }"},
        headers=reading,
    )
    assert sneaky.status_code == 409 and sneaky.json()["error"]["code"] == code("RDF", 2)

    # 코어만 읽는 토큰은 묻지 못한다 — 사내 전체를 읽는 길이라서.
    core_only = client.post("/api/rdf/query", json=query, headers=token(admin, ["core:read"]))
    assert core_only.status_code == 403
    assert core_only.json()["error"]["code"] == code("AUTH", 104)


def test_너무_큰_그래프는_세우기_전에_거절하고_좁히라고_한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """그래프는 메모리에 선다 — 기록 200만 건 타입을 그대로 올리면 질의 하나가 서버 메모리를
    다 쓴다. **세우기 전에** 세어 거절하고, 무엇으로 좁힐지 말한다(ADR 0010)."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    for key in ("P-1", "P-2"):
        _make_object(client, admin, part, key=key, label=key)
    monkeypatch.setattr("app.modules.rdf.export.MAX_OBJECTS", 1)

    asked = client.post(
        "/api/rdf/query",
        json={"query": "SELECT ?x WHERE { ?x ?p ?o }", "types": [part]},
        headers=admin.headers,
    )
    assert asked.status_code == 409
    assert asked.json()["error"]["code"] == code("RDF", 5)
    assert asked.json()["error"]["details"] == {"objects": 2, "limit": 1}
    data = client.get("/api/rdf/data", params={"type": part}, headers=admin.headers)
    assert data.status_code == 409


def test_큰_그래프의_거절은_그_길의_인자로_좁히라고_하고_안내대로_다시_부르면_된다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """내려받기(`GET /data` · `/inferred`)는 주소의 `type`(여러 번), 질의(`POST /query`)는
    몸통의 `types` 로 좁힌다. 예전에는 셋 다 「`types` 로 좁히세요」 여서, 내려받기에서
    안내대로 `?types=` 를 붙이면 모르는 인자라 조용히 버려지고 같은 409 를 되풀이해
    받았다(2026-12-19 점검)."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    for key in ("P-1", "P-2"):
        _make_object(client, admin, part, key=key, label=key)
    small = _make_type(client, admin, label="공정", key_policy="required")
    _make_object(client, admin, small, key="S-1", label="S-1")
    monkeypatch.setattr("app.modules.rdf.export.MAX_OBJECTS", 1)

    def named(refused: httpx.Response) -> str:
        """409 가 좁히라고 말하는 인자 이름 — 「`types` 로」 · 「`?type=<타입>` 을」 어느
        꼴이든."""
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == code("RDF", 5)
        found = re.search(r"`\??(\w+)(?:=[^`]*)?`", refused.json()["error"]["message"])
        assert found is not None, refused.text
        return found.group(1)

    for path in ("/api/rdf/data", "/api/rdf/inferred"):
        param = named(client.get(path, headers=admin.headers))
        followed = client.get(path, params={param: small}, headers=admin.headers)
        assert followed.status_code == 200, (path, param, followed.text)

    query = "SELECT ?x WHERE { ?x ?p ?o }"
    field = named(
        client.post(
            "/api/rdf/query", json={"query": query, "types": [part]}, headers=admin.headers
        )
    )
    answered = client.post(
        "/api/rdf/query", json={"query": query, field: [small]}, headers=admin.headers
    )
    assert answered.status_code == 200, (field, answered.text)


def test_SPARQL_은_types_를_안_주면_기록을_빼고_빠진_기록을_부르면_거절한다(
    client: TestClient, admin: Signed
) -> None:
    """기록은 수천만 건이라 그래프에 올리면 5만 객체 상한에 늘 걸리고, 그러면 축을 건너뛰는
    물음까지 막혔다 — 안 좁히면 기록 타입은 뺀다(ADR 0031). 빠진 기록을 부르는 질의는 0건이
    아니라 거절이다(0건이면 「없다」 로 읽힌다). 좁혀서 물으면 범위 밖 축은 가리키는 것만
    IRI 를 받는다."""
    model = _make_type(client, admin, label="모델", key_policy="required")
    case = _make_type(client, admin, label="기록", usage="log")
    _make_property(
        client,
        admin,
        case,
        key="model",
        label="모델",
        data_type="object_ref",
        ref_type_slug=model,
    )
    made = _make_object(client, admin, model, key="M-1", label="M-1")
    _make_object(client, admin, model, key="M-2", label="M-2")
    _make_object(client, admin, case, label="건1", properties={"model": made["id"]})

    def ask(query: str, **extra: Any) -> Any:
        got = client.post(
            "/api/rdf/query", json={"query": query, **extra}, headers=admin.headers
        )
        return {"status": got.status_code, **got.json()}

    found = ask(f"SELECT ?k WHERE {{ ?x a sp:{model} ; dcterms:identifier ?k }}")
    assert found["status"] == 200, found
    assert {row["k"] for row in found["rows"]} == {"M-1", "M-2"}
    assert case in found["left_out"]

    for sneaky in (
        f"SELECT ?x WHERE {{ ?x a sp:{case} }}",
        f"SELECT ?m WHERE {{ ?x sp:{case}.model ?m }}",
        f"SELECT ?x WHERE {{ ?m ^sp:{case}.model ?x }}",
    ):
        refused = ask(sneaky)
        assert refused["status"] == 409, sneaky
        error = refused["error"]
        assert error["code"] == code("RDF", 6)
        assert error["details"] == {"record_types": [case]}

    # 좁혀서 물으면 기록도 — 범위 밖 모델은 기록이 가리키는 것(M-1)만 IRI 를 받는다.
    narrowed = ask(f"SELECT ?m WHERE {{ ?x sp:{case}.model ?m }}", types=[case])
    assert narrowed["status"] == 200, narrowed
    assert [str(row["m"]).strip("<>").rsplit("/", 1)[-1] for row in narrowed["rows"]] == [
        "M-1"
    ]
    assert narrowed["left_out"] == []


def test_SPARQL_은_표기를_바꿔도_바깥을_부르지_않는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rdflib 은 파싱 전에 `\\uXXXX` 를 펼친다 — 글자로만 막으면 `\\u0053ERVICE <바깥>` 가
    차단어를 지나 **서버가 그 주소를 불렀다**(2026-10-08, 내부 메타데이터 주소까지). 펼친 뒤에
    보고, 파싱한 모양(SERVICE 마디)도 다시 본다."""
    from rdflib.plugins.sparql import evaluate

    called: list[str] = []

    def no_network(request: object, *_args: object, **_kw: object) -> None:
        called.append(str(getattr(request, "full_url", request)))
        raise OSError("시험 — 바깥으로 나가지 않는다")

    monkeypatch.setattr(evaluate, "urlopen", no_network)
    part = _make_type(client, admin, label="부품", key_policy="required")
    escaped = "\\u0053ERVICE"
    for text in (
        f"SELECT * WHERE {{ {escaped} <http://169.254.169.254/latest/> {{ ?s ?p ?o }} }}",
        "SELECT * WHERE { SeRvIcE <http://169.254.169.254/latest/> { ?s ?p ?o } }",
    ):
        asked = client.post(
            "/api/rdf/query", json={"query": text, "types": [part]}, headers=admin.headers
        )
        assert asked.status_code == 409, asked.text
        assert asked.json()["error"]["code"] == code("RDF", 2)
    assert called == []


def test_SPARQL_차단어는_글자_IRI_주석_안에서는_막지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """차단어(`drop` · `load` …)를 질의 전체에서 찾던 때는 `CONTAINS(STR(?l), "Drop")` ·
    이름 `"Load case 1"@ko` · IRI 마디 `/load/` 같은 **읽기**가 409 로 막혔다(2026-11-28).
    글자 · IRI · 주석을 지운 뒤에 찾는다 — 쓰기 · 바깥 호출은 그대로 막힌다."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_object(client, admin, part, key="L-1", label="Load case 1")
    _make_object(client, admin, part, key="D-1", label="Drop 시험")

    def ask(text: str) -> Any:
        got = client.post(
            "/api/rdf/query", json={"query": text, "types": [part]}, headers=admin.headers
        )
        return got.status_code, got.json()

    status, body = ask(
        f"SELECT ?k WHERE {{ ?x a sp:{part} ; rdfs:label ?l ; dcterms:identifier ?k "
        'FILTER(CONTAINS(STR(?l), "Drop")) }'
    )
    assert status == 200, body
    assert [row["k"] for row in body["rows"]] == ["D-1"]
    status, body = ask(
        f'SELECT ?k WHERE {{ ?x a sp:{part} ; rdfs:label "Load case 1"@ko ; '
        "dcterms:identifier ?k }  # with a comment: delete"
    )
    assert status == 200, body
    assert [row["k"] for row in body["rows"]] == ["L-1"]
    status, body = ask("SELECT ?x WHERE { ?x <http://example.org/load/drop> ?o }")
    assert status == 200, body
    assert body["rows"] == []

    for refused in (
        "SELECT * WHERE { SERVICE <http://example.org/load/> { ?s ?p ?o } }",
        "INSERT { ?s ?p 1 } WHERE { SELECT ?s ?p WHERE { ?s ?p ?o } }",
        'SELECT * WHERE { ?s ?p "load" } LOAD <http://example.org/x>',
    ):
        status, body = ask(refused)
        assert status == 409, refused
        assert body["error"]["code"] == code("RDF", 2), refused


def test_SPARQL_그래프는_범위_밖_기록이_늘어도_다시_세우지_않고_범위_안이_바뀌면_다시_세운다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """캐시의 판은 **범위 안 타입의 객체만** 본다 — 예전에는 객체 표 전체의 최근 수정 시각과
    수를 질의마다 세어(200만 건에서 0.45초), 범위에서 빠진 기록이 한 건만 들어와도 그래프를
    처음부터 다시 세웠다(축 1.3만 객체에 5 ~ 8초). 범위 안이 늘거나 고쳐지면 다시 세운다."""
    from app.modules.rdf import export
    from tests.api.conftest import clock_settled

    model = _make_type(client, admin, label="모델", key_policy="required")
    case = _make_type(client, admin, label="기록", usage="log")
    _make_property(
        client,
        admin,
        case,
        key="model",
        label="모델",
        data_type="object_ref",
        ref_type_slug=model,
    )
    first = _make_object(client, admin, model, key="M-1", label="M-1")

    built: list[object] = []
    original = export.data_graph

    def counting(*args: Any, **kwargs: Any) -> Graph:
        built.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(export, "data_graph", counting)

    def ask() -> dict[str, Any]:
        got = client.post(
            "/api/rdf/query",
            json={
                "query": f"SELECT ?k ?l WHERE {{ ?x a sp:{model} ; dcterms:identifier ?k ; "
                "rdfs:label ?l }",
                "types": [model],
            },
            headers=admin.headers,
        )
        assert got.status_code == 200, got.text
        body: dict[str, Any] = got.json()
        return body

    cold = ask()
    warm = ask()
    assert len(built) == 1
    # 캐시에서 꺼내도 트리플 수가 같다 — 예전에는 정의 트리플까지 세어 처음과 달랐다.
    assert warm["triples"] == cold["triples"]

    _make_object(client, admin, case, label="건1", properties={"model": first["id"]})
    ask()
    assert len(built) == 1, "범위 밖 기록이 그래프를 다시 세웠다"

    _make_object(client, admin, model, key="M-2", label="M-2")
    assert {row["k"] for row in ask()["rows"]} == {"M-1", "M-2"}
    assert len(built) == 2

    clock_settled()
    renamed = client.patch(
        f"/api/objects/{model}/{first['id']}",
        json={"label": "M-1 새 이름"},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert {row["l"] for row in ask()["rows"]} == {"M-1 새 이름", "M-2"}
    assert len(built) == 3


def test_SPARQL_의_걸린_시간은_줄을_꺼내는_데까지_잰다(
    client: TestClient, admin: Signed
) -> None:
    """rdflib 은 `query` 에서 질의를 세우기만 하고 줄을 꺼낼 때 계산한다 — 세우기만 재면
    `elapsed_ms` 가 늘 0 이라(200만 건 실측 DB 에서 0.5초 걸린 질의도) AI 가 「빠르다」 로
    읽는다."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    # 곱이 2,000줄을 넘게 **이 시험이 스스로** 채운다 — 예전에는 다른 시험이 먼저 만든 타입
    # 정의(스키마 트리플)에 기대어, 작업자의 앞쪽에서 돌면 줄이 모자랐다(순서에 따라 떨어짐).
    for number in range(20):
        _make_object(client, admin, part, key=f"P-{number}", label=f"P-{number}")
    asked = client.post(
        "/api/rdf/query",
        json={
            "query": "SELECT * WHERE { ?a ?b ?c . ?d ?e ?f }",
            "types": [part],
            "limit": 2000,
        },
        headers=admin.headers,
    )
    assert asked.status_code == 200, asked.text
    body = asked.json()
    assert body["truncated"] is True and len(body["rows"]) == 2000
    assert body["elapsed_ms"] >= 1


def test_관계의_칸이_선의_진술로_나가고_0건이면_까닭을_짐작한다(
    client: TestClient, admin: Signed
) -> None:
    """적용 뒤 값 대조가 안 됐다 — 관계의 칸이 RDF 에 없었다. 꼬리표 없는 글자로 견주면 오류
    없이 0건이었다(값은 "…"@ko) — 0건이면 까닭을 짐작해 말한다."""
    from tests.api.test_edge_fields import _bom_kind
    from tests.api.test_ontology import _link

    product = _make_type(client, admin, label="제품", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(
        client, admin, part, key="grade", label="등급", data_type="enum", enum_options=["A"]
    )
    kind = _bom_kind(client, admin, product, part)
    p1 = _make_object(client, admin, product, label="제품1", key="P-1")
    x = _make_object(client, admin, part, label="볼트", key="X-1", properties={"grade": "A"})
    made = _link(
        client,
        admin,
        product,
        p1["id"],
        kind,
        x["id"],
        properties={"qty": 4, "opts": ["A", "B"], "memo": "주"},
    )
    assert made.status_code == 201, made.text

    def ask(body: str, status: int = 200) -> dict[str, Any]:
        got = client.post(
            "/api/rdf/query",
            json={
                "query": "PREFIX sp: <http://testserver/ns#> "
                "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> "
                "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> " + body,
                "types": [product, part],
            },
            headers=admin.headers,
        )
        assert got.status_code == status, got.text
        return dict(got.json())

    found = ask(
        f"SELECT ?qty ?opt WHERE {{ ?st a rdf:Statement ; rdf:predicate sp:rel.{kind} ; "
        f"sp:rel.{kind}-qty ?qty ; sp:rel.{kind}-opts ?opt }}"
    )
    assert sorted(row["opt"] for row in found["rows"]) == ["A", "B"], found
    assert {str(row["qty"]) for row in found["rows"]} == {"4"}
    assert found["notes"] == []

    # 고를 값은 꼬리표 없는 글자로 맞는다(rdflib 은 "A"^^xsd:string 과 "A" 를 갈랐다).
    graded = ask(f'SELECT ?s WHERE {{ VALUES ?g {{ "A" }} ?s sp:{part}.grade ?g }}')
    assert len(graded["rows"]) == 1, graded
    # 이름은 "…"@ko — 꼬리표 없이 견주면 0건이고, 까닭을 짐작해 말한다. VALUES 의 자리와 무관.
    for body in (
        'SELECT ?s WHERE { VALUES ?l { "볼트" } ?s rdfs:label ?l }',
        'SELECT ?s WHERE { ?s rdfs:label ?l VALUES ?l { "볼트" } }',
        'SELECT ?s WHERE { ?s rdfs:label ?l FILTER(?l = "볼트") }',
    ):
        empty = ask(body)
        assert empty["rows"] == [] and any("@ko" in one for one in empty["notes"]), empty
    tagged = ask('SELECT ?s WHERE { VALUES ?l { "볼트"@ko } ?s rdfs:label ?l }')
    assert len(tagged["rows"]) == 1 and tagged["notes"] == []
    fine = ask('SELECT ?s WHERE { ?s rdfs:label ?l FILTER(STR(?l) = "없는이름") }')
    assert fine["rows"] == [] and fine["notes"] == [], "STR() 로 견준 것은 맞는 꼴이다"
    # 정의에 없는 술어는 0건 + 짐작이 아니라 거절이다(ADR 0115).
    wrong = ask("SELECT ?s WHERE { ?s sp:key ?k }", status=422)
    assert wrong["error"]["code"] == code("RDF", 7)
    assert wrong["error"]["details"]["unknown"][0]["name"] == "sp:key"
