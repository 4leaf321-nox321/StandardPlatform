"""SPARQL 이 조용히 0건을 내지 않게(ADR 0115) — 부르는 이름을 정의와 자리별로 견준다.

틀린 이름 · 범위 밖 타입 · 추론에서만 있는 술어(`….inverse`, 공통 속성)는 그래프에 트리플이
없어 오류 없이 0건이었다 — AI 는 그것을 「없다」 로 읽는다. 0건 · 오류로 끝난 질의는 값을 가린
모양으로 끊긴 질문에 남는다.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import CutQuestion
from app.modules.rdf.export import Names
from app.modules.rdf.routes import masked
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type, _uniq

PREFIXES = (
    "PREFIX sp: <http://testserver/ns#> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> "
)


def _world(client: TestClient, admin: Signed) -> dict[str, str]:
    """모델 —(task, 역방향 이름)→ 과제, 과제 —(선행)→ 과제, 모델은 인터페이스 「제품」 구현."""
    product = _uniq("prd")
    client.post(
        "/api/ontology/interfaces",
        json={"slug": product, "label": "제품"},
        headers=admin.headers,
    ).raise_for_status()
    client.post(
        f"/api/ontology/interfaces/{product}/properties",
        json={"key": "maker", "label": "제조사", "data_type": "text"},
        headers=admin.headers,
    ).raise_for_status()
    model = _make_type(client, admin, label="모델", key_policy="required")
    task = _make_type(client, admin, label="과제", key_policy="required")
    client.patch(
        f"/api/ontology/types/{model}",
        json={"interface_slugs": [product]},
        headers=admin.headers,
    ).raise_for_status()
    _make_property(
        client,
        admin,
        model,
        key="task",
        label="과제",
        data_type="object_ref",
        ref_type_slug=task,
        inverse_label="모델",
    )
    _make_property(
        client,
        admin,
        model,
        key="grade",
        label="등급",
        data_type="enum",
        enum_options=["A", "B"],
    )
    precedes = f"pre_{task[-6:]}"
    client.post(
        "/api/ontology/relation-types",
        json={
            "slug": precedes,
            "label": "선행",
            "inverse_label": "후행",
            "src_type_slugs": [task],
            "dst_type_slugs": [task],
        },
        headers=admin.headers,
    ).raise_for_status()
    t1 = _make_object(client, admin, task, label="과제 1", key="T1")
    _make_object(
        client,
        admin,
        model,
        label="볼트 모델",
        key="M-1",
        properties={"task": t1["id"], "grade": "A", "maker": "가나"},
    )
    return {"product": product, "model": model, "task": task, "precedes": precedes}


def _ask(
    client: TestClient, admin: Signed, query: str, status: int = 200, **extra: Any
) -> dict[str, Any]:
    got = client.post(
        "/api/rdf/query", json={"query": PREFIXES + query, **extra}, headers=admin.headers
    )
    assert got.status_code == status, got.text
    return dict(got.json())


def test_정의에_없는_이름은_자리마다_가까운_이름과_함께_거절한다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    model = w["model"]
    typo = model[:-1] + ("x" if model[-1] != "x" else "y")
    refused = _ask(client, admin, f"SELECT ?m WHERE {{ ?m a sp:{typo} }}", 422)
    assert refused["error"]["code"] == code("RDF", 7)
    (one,) = refused["error"]["details"]["unknown"]
    assert one["name"] == f"sp:{typo}" and f"sp:{model}" in one["near"]

    field = _ask(client, admin, f"SELECT ?g WHERE {{ ?m sp:{model}.grad ?g }}", 422)
    assert f"sp:{model}.grade" in field["error"]["details"]["unknown"][0]["near"]
    relation = _ask(client, admin, f"SELECT ?b WHERE {{ ?a sp:rel.{w['precedes']}x ?b }}", 422)
    assert f"sp:rel.{w['precedes']}" in relation["error"]["details"]["unknown"][0]["near"]
    # 속성 경로 안도 술어 자리다.
    path = _ask(client, admin, f"SELECT ?t WHERE {{ ?t ^sp:{model}.taks ?m }}", 422)
    assert path["error"]["details"]["unknown"][0]["name"] == f"sp:{model}.taks"

    # FILTER · VALUES 안의 IRI 와, 정의를 묻는 주어 자리는 견주지 않는다.
    _ask(client, admin, f"SELECT ?t WHERE {{ ?x a ?t FILTER(?t != sp:{typo}) }}")
    _ask(client, admin, f"SELECT ?l WHERE {{ sp:{model} rdfs:label ?l }}")
    # 맞는 이름이면 그대로 답한다.
    found = _ask(client, admin, f"SELECT ?g WHERE {{ ?m sp:{model}.grade ?g }}")
    assert found["rows"] == [{"g": "A"}]


def test_추론에서만_생기는_술어는_추론_없이_부르면_뒤집는_꼴을_알려_준다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    model, task = w["model"], w["task"]
    inverse = f"SELECT ?m WHERE {{ ?t <http://testserver/ns#{model}.task.inverse> ?m }}"
    refused = _ask(client, admin, inverse, 422)
    assert refused["error"]["code"] == code("RDF", 9)
    assert f"^sp:{model}.task" in refused["error"]["details"]["infer_only"][0]["instead"]
    flipped = _ask(client, admin, f"SELECT ?m WHERE {{ ?t ^sp:{model}.task ?m }}")
    assert len(flipped["rows"]) == 1
    # 추론을 켜면 역방향 이름이 생긴다 — 거절하지 않는다.
    inferred = _ask(client, admin, inverse, infer=True, types=[model, task])
    assert len(inferred["rows"]) == 1

    relation = (
        f"SELECT ?b WHERE {{ ?a <http://testserver/ns#rel.{w['precedes']}.inverse> ?b }}"
    )
    said = _ask(client, admin, relation, 422)["error"]["details"]["infer_only"][0]
    assert f"^sp:rel.{w['precedes']}" in said["instead"]

    # 공통 속성의 값은 구현 타입의 칸에 있다.
    common = _ask(client, admin, f"SELECT ?v WHERE {{ ?m sp:{w['product']}.maker ?v }}", 422)
    assert f"sp:{model}.maker" in common["error"]["details"]["infer_only"][0]["instead"]
    own = _ask(client, admin, f"SELECT ?v WHERE {{ ?m sp:{model}.maker ?v }}")
    assert [str(row["v"]) for row in own["rows"]] == ["가나"]


def test_types_의_모르는_slug_와_범위_밖_타입은_거절하고_더할_것을_말한다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    model, task = w["model"], w["task"]
    unknown = _ask(
        client, admin, f"SELECT ?m WHERE {{ ?m a sp:{model} }}", 422, types=[model + "z"]
    )
    assert unknown["error"]["code"] == code("RDF", 7)
    assert unknown["error"]["details"]["types"] == [model + "z"]
    assert model in unknown["error"]["details"]["near"][model + "z"]

    outside = _ask(
        client,
        admin,
        f"SELECT ?k WHERE {{ ?t a sp:{task} ; sp:rel.{w['precedes']} ?n }}",
        409,
        types=[model],
    )
    assert outside["error"]["code"] == code("RDF", 8)
    assert outside["error"]["details"]["add_types"] == [task]
    # 인터페이스로 좁히면 구현 타입이 범위다.
    fine = _ask(client, admin, f"SELECT ?m WHERE {{ ?m a sp:{model} }}", types=[w["product"]])
    assert len(fine["rows"]) == 1
    # 참조의 도착 쪽은 범위 밖이어도 IRI 로 이어진다 — 거절하지 않는다.
    _ask(client, admin, f"SELECT ?t WHERE {{ ?m sp:{model}.task ?t }}", types=[model])


def test_기록_타입은_부르는_자리에서만_거절한다(client: TestClient, admin: Signed) -> None:
    case = _make_type(client, admin, label="기록", usage="log")
    _make_type(client, admin, label="축", key_policy="required")
    refused = _ask(client, admin, f"SELECT ?x WHERE {{ ?x a sp:{case} }}", 409)
    assert refused["error"]["code"] == code("RDF", 6)
    # 정의를 묻거나 FILTER 로 빼는 것은 기록을 부르는 것이 아니다.
    schema = _ask(client, admin, f"SELECT ?l WHERE {{ sp:{case} rdfs:label ?l }}")
    assert len(schema["rows"]) == 1
    _ask(client, admin, f"SELECT ?x WHERE {{ ?x a ?t FILTER(?t != sp:{case}) }} LIMIT 1")


def test_꼬리표가_맞지_않는_자리는_답이_있어도_말한다(
    client: TestClient, admin: Signed
) -> None:
    w = _world(client, admin)
    model = w["model"]
    body = (
        f'SELECT ?m ?n WHERE {{ ?m a sp:{model} OPTIONAL {{ ?m rdfs:label "볼트 모델" '
        f'BIND(1 AS ?n) }} OPTIONAL {{ ?m sp:{model}.grade "A"@ko }} }}'
    )
    got = _ask(client, admin, body)
    assert len(got["rows"]) == 1, "OPTIONAL 이라 줄은 나오지만 그 패턴은 비었다"
    joined = " ".join(got["notes"])
    assert 'rdfs:label "볼트 모델"' in joined and "@ko" in joined
    assert f'sp:{model}.grade "A"@ko' in joined


def test_0건과_오류는_값을_가린_모양으로_끊긴_질문에_남는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin)
    model = w["model"]
    empty = (
        f'SELECT ?m WHERE {{ ?m a sp:{model} ; rdfs:label "없는 모델"@ko ; '
        f"sp:{model}.grade ?g FILTER(?g > 42) }}"
    )
    assert _ask(client, admin, empty)["rows"] == []
    _ask(client, admin, f"SELECT ?m WHERE {{ ?m a sp:{model}zz }}", 422)
    rows = {
        row.kind: row
        for row in db.scalars(select(CutQuestion).where(CutQuestion.route == "/api/rdf/query"))
        if model in str(row.shape.get("query"))
    }
    shown = str(rows["sparql_empty"].shape["query"])
    # 「42」 만 보면 안 된다 — 시험이 짓는 타입 이름(`part_<hex>`)에 들 수 있다.
    assert "없는 모델" not in shown and "> 42" not in shown
    assert '"…"@ko' in shown and "> 0" in shown
    assert rows["sparql_error"].code == code("RDF", 7)


def test_가린_모양은_이름_변수_꼬리표를_두고_값만_뺀다() -> None:
    names = Names("http://testserver/")
    text = (
        "SELECT ?m WHERE { <http://testserver/o/part/PT-1> ^sp:rel.bom2+ ?m . "
        '?m rdfs:label "볼트"@ko ; sp:part.qty ?q FILTER(?q >= 3.5) } LIMIT 10'
    )
    assert masked(text, names) == (
        "SELECT ?m WHERE { <…/o/part/…> ^sp:rel.bom2+ ?m . "
        '?m rdfs:label "…"@ko ; sp:part.qty ?q FILTER(?q >= 0) } LIMIT 0'
    )
