"""그래프 사본(4단계) — 싣는 파일의 모양 · 질의 경로의 지키기.

사본(Neo4j)은 시험 DB 에 없다 — 사본에 실제로 묻는 시험은 `NEO4J_TEST_URL` ·
`NEO4J_TEST_PASSWORD` 가 있을 때만 돈다(개발 PC 의 견주기 사본 등). 나머지는 사본 없이 —
없는 설치가 무엇을 말하는지, 무엇을 막는지, 내보낸 CSV 가 `neo4j-admin import` 의 모양인지.
"""

from __future__ import annotations

import csv
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from neo4j import Query
from neo4j import exceptions as neo4j_errors
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.graph import copyexport, cypher
from app.shared.errors import AppError, code
from tests.api.conftest import Signed
from tests.api.test_edge_fields import _bom_kind
from tests.api.test_ontology import _link, _make_object, _make_property, _make_type


@pytest.fixture
def world(client: TestClient, admin: Signed, db: Session) -> dict[str, Any]:
    vendor = _make_type(client, admin, label="업체", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    _make_property(
        client, admin, part, key="tags", label="꼬리표", data_type="text", multi=True
    )
    # 객체의 이름과 겹치는 칸 이름 — 새로 만들 수는 없지만(ONTOLOGY-113) 그 전에 만든 설치에
    # 남아 있을 수 있다. 사본이 둘을 가르는지 본다 — 정의 표에 바로 넣는다.
    from app.modules.ontology.models import ObjectType, PropertyDef

    part_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == part))
    db.add(
        PropertyDef(
            owner_kind="type",
            owner_id=part_id,
            key="label",
            label="이름 칸",
            data_type="text",
            sort_order=30,
        )
    )
    db.commit()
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
    kr = _make_object(client, admin, vendor, label="한국 업체")
    x = _make_object(
        client,
        admin,
        part,
        label="X",
        properties={
            "weight": 2.5,
            "tags": ["a", "b"],
            "label": "겹치는 이름",
            "vendor": kr["id"],
        },
    )
    y = _make_object(client, admin, part, label="Y")
    p1 = _make_object(client, admin, product, label="P1")
    for target, qty in ((x, 3), (y, 1)):
        got = _link(
            client, admin, product, p1["id"], kind, target["id"], properties={"qty": qty}
        )
        assert got.status_code == 201, got.text
    return {
        "vendor": vendor,
        "part": part,
        "product": product,
        "kind": kind,
        "ids": {"X": x["id"], "Y": y["id"], "P1": p1["id"], "KR": kr["id"]},
    }


def _rows(root: Path, name: str) -> tuple[list[str], list[list[str]]]:
    header = (root / f"{name}.h.csv").read_text(encoding="utf-8").strip().split(",")
    with (root / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
        return header, list(csv.reader(handle))


def test_싣는_파일은_import_의_모양이다(
    db: Session, world: dict[str, Any], tmp_path: Path
) -> None:
    """노드는 타입마다 · 관계는 slug 마다 · 참조 칸은 `ref_<칸>` — 이름 규칙은 `copyschema` 와
    같다. 못 읽는 값(숫자 칸의 「모름」 — 옛 자료 · 손으로 고친 값)은 비운다 — 가져오기가 그
    줄에서 멈추지 않게."""
    db.execute(
        text(
            "UPDATE objects SET properties = properties || CAST(:raw AS jsonb) WHERE id = :id"
        ),
        {"raw": '{"weight": "모름"}', "id": world["ids"]["Y"]},
    )
    manifest = copyexport.export(db, tmp_path)
    copyexport.write_args(manifest, tmp_path, Path("/data/graphdb/import"))
    db.rollback()
    ids = world["ids"]
    header, rows = _rows(tmp_path, f"n_{world['part']}")
    assert header[:5] == ["id:ID", "key", "label", "status", "ws"]
    assert set(header[5:]) == {"weight:double", "tags:string[]", "p_label:string"}
    at = {name.split(":")[0]: n for n, name in enumerate(header)}
    by_id = {row[0]: row for row in rows}
    x, y = by_id[ids["X"]], by_id[ids["Y"]]
    assert x[at["label"]] == "X" and x[at["weight"]] == "2.5"
    assert x[at["tags"]] == f"a{copyexport.ARRAY_DELIMITER}b"
    assert x[at["p_label"]] == "겹치는 이름"
    assert y[at["weight"]] == ""  # 「모름」 은 숫자가 아니다
    header, rows = _rows(tmp_path, f"r_{world['kind']}")
    assert header[:4] == [":START_ID", ":END_ID", "valid_from", "valid_to"]
    assert "qty:double" in header
    qty = header.index("qty:double")
    assert sorted((row[1], row[qty]) for row in rows) == sorted(
        [(ids["X"], "3"), (ids["Y"], "1")]
    )
    _header, refs = _rows(tmp_path, f"f_{world['part']}__vendor")
    assert refs == [[ids["X"], ids["KR"]]]
    args = (tmp_path / "import.args").read_text(encoding="utf-8").splitlines()
    assert (
        f"--relationships=ref_vendor=/data/graphdb/import/f_{world['part']}__vendor.h.csv,"
        f"/data/graphdb/import/f_{world['part']}__vendor.csv" in args
    )
    assert any(one.startswith(f"--nodes=Obj:{world['part']}=") for one in args)
    assert any(one.startswith("--nodes=_SPCopy=") for one in args)
    assert manifest.nodes >= 4 and manifest.relationships >= 3


def test_모양은_SP_의_정의에서_그대로(
    client: TestClient, admin: Signed, world: dict[str, Any]
) -> None:
    got = client.get("/api/graph/cypher/schema", headers=admin.headers)
    assert got.status_code == 200, got.text
    body = got.json()
    labels = {one["label"]: one for one in body["labels"]}
    part = labels[world["part"]]
    assert {(one["name"], one["kind"]) for one in part["props"]} >= {
        ("weight", "double"),
        ("tags", "string[]"),
        ("p_label", "string"),
    }
    rels = {one["type"]: one for one in body["relationships"] if one["kind"] == "relation"}
    assert [one["name"] for one in rels[world["kind"]]["props"]] == ["memo", "opts", "qty"]
    # 참조 칸은 타입마다 한 줄 — 관계 종류 이름(`ref_<칸>`)은 같은 키의 칸끼리 같다.
    refs = [
        one
        for one in body["relationships"]
        if one["kind"] == "ref" and world["part"] in one["start"]
    ]
    assert [(one["type"], one["end"]) for one in refs] == [("ref_vendor", [world["vendor"]])]
    assert any("오늘 유효한 선만" in one for one in body["rules"])


def test_사본이_없는_설치는_그렇다고_말한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "graphdb_url", "")
    cypher.close()
    status = client.get("/api/graph/cypher", headers=admin.headers).json()
    assert status["enabled"] is False and status["reachable"] is False
    asked = client.post(
        "/api/graph/cypher", json={"query": "MATCH (n) RETURN n"}, headers=admin.headers
    )
    assert asked.status_code == 503
    assert "그래프 사본" in asked.json()["error"]["message"]


def test_닿지_않으면_503_이고_상태는_까닭을_적는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """새벽에 다시 싣는 중 · 꺼짐 — 질의는 503 으로 SP 도구를 권하고, 상태는 200 으로
    까닭을."""
    monkeypatch.setattr(get_settings(), "graphdb_url", "bolt://127.0.0.1:1")
    cypher.close()
    status = client.get("/api/graph/cypher", headers=admin.headers).json()
    assert status["enabled"] is True and status["reachable"] is False
    assert "닿지 않습니다" in status["error"]
    asked = client.post(
        "/api/graph/cypher", json={"query": "MATCH (n) RETURN n"}, headers=admin.headers
    )
    assert asked.status_code == 503
    cypher.close()


def test_부서로_좁힌_설치에서는_모든_부서를_보는_사람만(
    client: TestClient, member: Signed, department_scope: None
) -> None:
    denied = client.get("/api/graph/cypher/schema", headers=member.headers)
    assert denied.status_code == 403
    assert "모든 부서" in denied.json()["error"]["message"]


@pytest.mark.parametrize(
    "query",
    [
        "LOAD CSV FROM 'file:///etc/passwd' AS line RETURN line",
        "CALL dbms.listConfig() YIELD name RETURN name",
        "CALL apoc.cypher.run('MATCH (n) DETACH DELETE n', {}) YIELD value RETURN value",
        "CALL apoc.load.json('http://example.local/x') YIELD value RETURN value",
        "USE system SHOW USERS",
        "MATCH (n) RETURN n; MATCH (m) RETURN m",
        "   ",
    ],
)
def test_읽기_밖의_것은_사본에_닿기_전에_막는다(query: str) -> None:
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422


def test_읽기_질의는_그대로_간다() -> None:
    text = "MATCH (m:gb_model)-[:gb_bom*1..20]->(p) WHERE p.label CONTAINS $q RETURN count(p);"
    assert cypher.check(text) == text.rstrip(";")
    assert cypher.check(
        "CALL apoc.path.expand($s, 'gb_bom>', null, 1, 5) YIELD path RETURN path"
    )
    # 앞의 PROFILE · EXPLAIN 은 뗀다 — 늘 EXPLAIN 으로 먼저 본다.
    assert cypher.check("PROFILE MATCH (n) RETURN n") == "MATCH (n) RETURN n"
    assert cypher.check("  explain MATCH (n) RETURN n") == "MATCH (n) RETURN n"


@pytest.mark.parametrize(
    "query",
    [
        # Cypher 는 주석(`/* */` · `//`)을 공백으로 읽는다 — 두 낱말 사이에 끼워도 같은 절이고,
        # 사본(Neo4j)이 사내 주소를 읽어 돌려준다(2026-12-19 점검).
        "LOAD/**/CSV FROM 'http://169.254.169.254/latest/meta-data/' AS r RETURN r",
        "LOAD /* 설명 */ CSV FROM 'http://10.1.2.3:8080/admin' AS r RETURN r",
        "LOAD // 줄 주석\nCSV FROM 'http://10.1.2.3:8080/admin' AS r RETURN r",
        "LOAD // 줄 주석\rCSV FROM 'http://10.1.2.3:8080/admin' AS r RETURN r",
        "load /* 여러\n줄 */ csv WITH HEADERS FROM 'http://x' AS r RETURN r",
        # 눈에 안 보이는 띄어쓰기 글자.
        "LOAD\u180eCSV FROM 'http://x' AS r RETURN r",
        "LOAD\u200bCSV FROM 'http://x' AS r RETURN r",
        "CALL dbms/**/.listConfig() YIELD name RETURN name",
        "CALL dbms // x\n.listConfig() YIELD name RETURN name",
        # 이름을 `…` 로 감싸도 같은 프로시저다 — 앞 낱말에 붙여 써도.
        "CALL `dbms`.listConfig() YIELD name RETURN name",
        "CALL`dbms`.`listConfig`() YIELD name RETURN name",
        "CALL apoc/**/./**/load.json('http://x') YIELD value RETURN value",
        "CALL `apoc`.`load`.json('http://x') YIELD value RETURN value",
        "CALL `apoc.load.json`('http://x') YIELD value RETURN value",
        "USE/**/system SHOW USERS",
        "USE `system` SHOW USERS",
        # 글(따옴표)을 가르는 해석이 Neo4j 와 한 글자라도 어긋나도 새지 않게 — 글 안의 주석
        # 모양도 걷어 본다(이 줄은 글 속 말이라 막을 까닭이 없지만 막는다).
        "RETURN 'a\\\\' + ' LOAD/**/CSV'",
        # 주석 안의 금지어도 막는다 — 주석의 끝을 달리 읽어도 새지 않게.
        "MATCH (n) RETURN n // LOAD CSV FROM 'http://x'",
        # 사본(Neo4j)은 어휘를 나누기 전에 질의 전체(글 · 주석 안도)의 \uXXXX 를 그 글자로
        # 바꾼다 — 글자 번호로 써도 같은 말이다(JSON 몸통으로는 `\\u` 로 보낸다).
        "\\u004cOAD CSV FROM 'http://10.1.2.3:8080/admin' AS r RETURN r",
        "LOAD\\u0020CSV FROM 'http://10.1.2.3:8080/admin' AS r RETURN r",
        "LOAD\\u002f**\\u002fCSV FROM 'http://10.1.2.3/' AS r RETURN r",
        "CALL dbms\\u002elistConfig() YIELD name RETURN name",
        "CALL apoc\\u002eload.json('http://x') YIELD value RETURN value",
        "\\u0055SE system SHOW USERS",
        # 글자 번호로 쓴 따옴표는 글을 닫는다 — 푼 글을 Cypher 어휘대로 읽어야 보인다(원문을
        # 어휘대로 읽으면 LOAD 가 글 안이고, 글을 가리지 않고 주석을 걷으면 주석에 먹힌다).
        "WITH '\\u0027 AS a, '/*' AS b LOAD/**/CSV FROM 'http://x' AS r RETURN r",
        # 글자 번호로 쓴 줄바꿈은 줄 주석을 끝낸다.
        "WITH 1 AS x // \\u000aLOAD/**/CSV FROM 'http://x' AS r RETURN r",
        # 바꿔 넣은 역슬래시는 다음 \u 를 잇지 않는다(Neo4j 와 같이 — 다음 것도 푼다).
        "\\u005c\\u004cOAD CSV FROM 'http://x' AS r RETURN r",
        # USE 뒤의 그래프 이름은 괄호로 감쌀 수 있다(`graphReference`).
        "USE (system) SHOW USERS",
        "USE(system) MATCH (n) RETURN n",
        "USE/**/(system) MATCH (n) RETURN n",
    ],
)
def test_주석_줄바꿈_따옴표_이름으로_감싸도_막는다(query: str) -> None:
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422
    assert caught.value.code == code("GRAPH", 53), caught.value.message


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (n) /* RETURN n",
        "MATCH (n) WHERE n.label = 'x RETURN n",
        'MATCH (n) WHERE n.label = "x RETURN n',
        "MATCH (n) WHERE n.label = 'x\\' RETURN n",
        "MATCH (`n) RETURN 1",
    ],
)
def test_닫히지_않은_주석_글_이름은_거절한다(query: str) -> None:
    """닫히지 않은 주석 · 글 · 이름의 뒤를 어떻게 읽을지는 해석기마다 다를 수 있다 — 짐작해
    보내지 않고 거절한다(Neo4j 도 문법 오류로 거절한다)."""
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422
    assert caught.value.code == code("GRAPH", 52), caught.value.message


def test_주석이_든_읽기_질의는_그대로_간다() -> None:
    """주석 · 글 속의 `//` · `/*` · 백틱으로 감싼 이름은 읽기 질의의 일부다 — 막지 않고, 보내는
    글도 그대로다(주석을 걷는 것은 검사할 때뿐이다)."""
    for query in (
        "MATCH (n) // 부품만\nWHERE n.label CONTAINS 'http://x/*y*/' RETURN n",
        "MATCH (n:`부품`) /* 무게 */ WHERE n.`무게` > 1 RETURN n.label AS `이름`",
        "MATCH (n) WHERE n.label = 'it\\'s' OR n.key = \"a\\\"b\" RETURN n",
        "MATCH (n) WHERE n.note CONTAINS 'load' RETURN n.load AS `하중 ``kg``` ",
    ):
        assert cypher.check(query) == query.strip()


@pytest.mark.parametrize(
    "query",
    [
        # Neo4j(2026.10.1)는 \u 뒤 네 글자를 자바 `Integer.parseInt` 로 읽는다 — 부호도 받아
        # `\u+04c` 가 `L` 이고, 전각 숫자도 숫자라 네 자리(004c)를 전각으로 써도 `L` 이다.
        "\\u+04cOAD CSV FROM 'http://x' AS r RETURN r",
        "\\u\N{FULLWIDTH DIGIT ZERO}\N{FULLWIDTH DIGIT ZERO}\N{FULLWIDTH DIGIT FOUR}"
        "\N{FULLWIDTH LATIN SMALL LETTER C}OAD CSV FROM 'http://x' AS r RETURN r",
        # 질의 끝에서는 모자란 자리도 받는다(`\u41` 이 `A`).
        "MATCH (n) RETURN n // \\u41",
        # 글 안이어도 푼다 — Neo4j 도 이 질의를 거절한다(`\\` 로 써야 한다).
        "MATCH (n) WHERE n.path = 'C:\\users' RETURN n",
    ],
)
def test_네_자리_16진수가_아닌_글자_번호는_거절한다(query: str) -> None:
    """읽는 법이 갈릴 수 있는 글자 번호는 짐작해 풀어 보지 않고 거절한다 — 여기서 본 글과
    사본이 읽는 글이 같아야 검사가 뜻이 있다."""
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422
    assert caught.value.code == code("GRAPH", 52), caught.value.message
    assert "16진수 네 자리" in caught.value.message


def test_글자_번호를_쓴_읽기_질의는_그대로_간다() -> None:
    """`\\uXXXX` 는 검사할 때만 풀어 본다 — 보내는 글은 받은 그대로다. 이스케이프된 역슬래시
    뒤의 것(`\\\\u004c`)은 Neo4j 도 풀지 않는다 — 글 속 말 그대로다."""
    for query in (
        "MATCH (n) WHERE n.label = 'caf\\u00e9' RETURN n",
        "MATCH (n) WHERE n.note = '\\\\u004cOAD CSV' RETURN n",
        "RETURN '\\uD83D\\uDE00' AS smile",
    ):
        assert cypher.check(query) == query


def test_속성_이름_use_는_대괄호로_쓴다() -> None:
    """`n.use AS u` 는 USE 절 모양이라 막는다 — 백틱으로 감싸도(이름을 벗겨 보므로). 오류가
    `n['use']` 를 알려 주고, 그렇게 쓰면 간다."""
    for query in ("MATCH (n) RETURN n.use AS u", "MATCH (n) RETURN n.`use` AS u"):
        with pytest.raises(AppError) as caught:
            cypher.check(query)
        assert caught.value.code == code("GRAPH", 53)
        assert "n['use']" in caught.value.message
    assert cypher.check("MATCH (n) RETURN n['use'] AS u") == "MATCH (n) RETURN n['use'] AS u"


@pytest.mark.parametrize(
    "query",
    [
        # Cypher 25 의 보간 문자열 `s'…{식}…'` — 식 안의 큰따옴표 글 "'" 를 여기서는
        # 작은따옴표 글이 닫힌 것으로 읽어 뒤를 큰따옴표 글로 보고, 넓게 걷는 보기는 '//'
        # 에서 줄 주석으로 지운다. Cypher 25 는 LOAD CSV 를 읽고 끝의 //" 를 주석으로
        # 본다(2026-12-19 최종 확인).
        "CYPHER 25 WITH s'{\"'\"}' AS a, '//' AS b "
        "LOAD/**/CSV FROM 'http://10.1.2.3/' AS r RETURN r //\"",
        'CYPHER 25 WITH S"{\'"\'}" AS a, "//" AS b '
        "LOAD/**/CSV FROM 'http://10.1.2.3/' AS r RETURN r //'",
        "CYPHER 25 WITH s'{\"'\"}' AS a, '//' AS b "
        'CALL dbms/**/.listConfig() YIELD name RETURN name //"',
        "CYPHER 25 WITH s'{\"'\"}' AS a, '//' AS b "
        "CALL apoc/**/.load.json('http://10.1.2.3/') YIELD value RETURN value //\"",
        'CYPHER 25 WITH s"\'/*\'a/*/1{"//"}" '
        "LOAD/**/CSV FROM 'http://10.1.2.3/' AS r RETURN r",
        # 낱말을 시작하는 s 면 앞이 점 · 달러여도, 글자 번호(\u0073 = s, \u0027 = ')로 써도
        # 같다.
        "CYPHER 25 WITH 1 AS x, n.s'{\"'\"}' AS a, '//' AS b "
        "LOAD/**/CSV FROM 'http://x/' AS r RETURN r //\"",
        "CYPHER 25 RETURN $s'{\"'\"}' AS a, '//' AS b "
        "LOAD/**/CSV FROM 'http://x/' AS r RETURN r //\"",
        "CYPHER 25 WITH \\u0073'{\"'\"}' AS a, '//' AS b "
        "LOAD/**/CSV FROM 'http://10.1.2.3/' AS r RETURN r //\"",
        "CYPHER 25 WITH s\\u0027{\"'\"}' AS a, '//' AS b "
        "LOAD/**/CSV FROM 'http://10.1.2.3/' AS r RETURN r //\"",
    ],
)
def test_Cypher_25_의_보간_문자열은_거절한다(query: str) -> None:
    """보간 문자열을 여는 모양(따옴표 바로 앞의, 낱말을 시작하는 s · S)은 Cypher 5 에서는 늘
    문법 오류이고 Cypher 25 에서는 글의 끝을 달리 읽게 한다 — 짐작해 보내지 않고 거절한다."""
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422
    assert caught.value.code == code("GRAPH", 52), caught.value.message
    assert "보간 문자열" in caught.value.message


def test_따옴표_앞의_s_가_앞_낱말에_이어지면_보통_글이다() -> None:
    """`CONTAINS's'` 의 S 는 CONTAINS 의 끝 글자다 — 사본도 보통 글로 읽는다. 글 안의 s ·
    이름 s 도 그대로 간다."""
    for query in (
        "RETURN 's' AS x",
        "MATCH (n) WHERE n.size = 's' RETURN n",
        "MATCH (n) WHERE n.label CONTAINS's' RETURN n",
        'MATCH (n) WHERE n.label ENDS WITH"S" OR n.key IN [\'s\', "S"] RETURN n.s AS s',
        'WITH "it\'s" AS x RETURN x',
    ):
        assert cypher.check(query) == query


@pytest.mark.parametrize(
    "query",
    [
        "MATCH (s:gb_supplier) WHERE s.label = 'Lowe's' RETURN s",
        "MATCH (n) WHERE n.label IN ['Macy's', 'Kohl's'] RETURN n",
        'MATCH (n) WHERE n.label = "Lowe"s" RETURN n',
        # 글자 번호로 쓴 따옴표도 사본에서는 글을 닫는다 — 이스케이프인 줄 알고 쓰기 쉽다.
        "MATCH (n) WHERE n.label = 'Lowe\\u0027s' RETURN n",
    ],
)
def test_글_안의_아포스트로피는_역슬래시로_쓰라고_알린다(query: str) -> None:
    """`'Lowe's'` 는 글 `'Lowe'` 바로 뒤에 보간 문자열 모양(`s'…'`)이 오는 꼴이다 — 거절하되
    글을 `+` 로 이으라고 하지 않는다. 그 말대로 쓴 `'Lowe' + 's'` 는 「Lowes」 를 찾아 0줄을
    조용히 돌려받고, AI 는 「그런 공급사가 없다」 고 답한다. 글 안의 따옴표를 쓰는 길을
    알린다."""
    with pytest.raises(AppError) as caught:
        cypher.check(query)
    assert caught.value.status == 422
    assert caught.value.code == code("GRAPH", 52), caught.value.message
    assert "\\'" in caught.value.message
    assert "'a' + n.label" not in caught.value.message


def test_알린_길로_쓴_아포스트로피는_그대로_간다() -> None:
    """거절이 알린 세 길 — 역슬래시 · 큰따옴표 글 · `$이름` 매개변수 — 은 검사를 지난다."""
    for query in (
        "MATCH (s:gb_supplier) WHERE s.label = 'Lowe\\'s' RETURN s",
        "MATCH (n) WHERE n.label IN ['Macy\\'s', \"Kohl's\"] RETURN n",
        "MATCH (s:gb_supplier) WHERE s.label = $name RETURN s",
    ):
        assert cypher.check(query) == query


class _Summary:
    query_type = "r"
    summary_notifications: tuple[Any, ...] = ()


class _Result:
    def consume(self) -> _Summary:
        return _Summary()

    def keys(self) -> list[str]:
        return ["n"]

    def __iter__(self) -> Iterator[Any]:
        return iter(())


class _Session:
    """사본 대신 — 보낸 질의 글을 적고, `error` 가 있으면 그것을 던진다(EXPLAIN 에서)."""

    def __init__(self, sent: list[str], error: Exception | None) -> None:
        self.sent, self.error = sent, error

    def __enter__(self) -> _Session:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def run(self, query: Query | str, params: dict[str, Any] | None = None) -> _Result:
        self.sent.append(query.text if isinstance(query, Query) else query)
        if self.error is not None:
            raise self.error
        return _Result()

    def begin_transaction(self, timeout: float | None = None) -> _Session:
        return self

    def rollback(self) -> None:
        return None


class _Driver:
    def __init__(self, error: Exception | None) -> None:
        self.sent: list[str] = []
        self.error = error

    def session(self, **_: Any) -> _Session:
        return _Session(self.sent, self.error)


def _fake_copy(monkeypatch: pytest.MonkeyPatch, error: Exception | None = None) -> _Driver:
    fake = _Driver(error)
    monkeypatch.setattr(cypher, "driver", lambda: fake)
    monkeypatch.setattr(cypher, "copy_info", lambda **_: cypher.Copy())
    return fake


def test_사본에는_늘_Cypher_5_를_붙여_보낸다(monkeypatch: pytest.MonkeyPatch) -> None:
    """검사는 Cypher 5 의 어휘로 글을 읽는다 — 판을 붙이지 않으면 질의 앞의 `CYPHER 25` 나
    DB 의 기본 언어가 판을 골라, Cypher 25 에만 있는 어휘(보간 문자열 …)로 글의 끝을 달리
    읽는다. EXPLAIN 과 실제 실행 모두에 붙인다."""
    fake = _fake_copy(monkeypatch)
    answer = cypher.run("PROFILE MATCH (n) RETURN n LIMIT 1;")
    assert fake.sent == [
        "CYPHER 5 EXPLAIN MATCH (n) RETURN n LIMIT 1",
        "CYPHER 5 MATCH (n) RETURN n LIMIT 1",
    ]
    assert answer.columns == ["n"] and answer.rows == []


def test_질의가_다른_판을_적으면_사본은_Cypher_5_로_읽는다고_말한다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neo4j 는 같은 옵션에 값이 둘이면 거절한다 — 붙인 `CYPHER 5` 와 질의의 `CYPHER 25`.
    질의는 판을 하나만 적었으니 Neo4j 의 말(「여러 값을 줄 수 없다」) 대신 까닭을 말한다."""
    conflict = neo4j_errors.Neo4jError._hydrate_neo4j(
        code="Neo.ClientError.Statement.ArgumentError",
        message="Can't specify multiple conflicting values for cypher version",
    )
    fake = _fake_copy(monkeypatch, conflict)
    with pytest.raises(AppError) as caught:
        cypher.run("CYPHER 25 MATCH (n) RETURN n")
    assert fake.sent == ["CYPHER 5 EXPLAIN CYPHER 25 MATCH (n) RETURN n"]
    assert caught.value.status == 422 and caught.value.code == code("GRAPH", 52)
    assert "Cypher 5" in caught.value.message and "CYPHER 25" in caught.value.message


_LIVE = os.environ.get("NEO4J_TEST_URL")


@pytest.mark.skipif(not _LIVE, reason="사본(Neo4j)이 없다 — NEO4J_TEST_URL 이 있을 때만")
def test_실제_사본에_읽기만_묻는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "graphdb_url", _LIVE)
    monkeypatch.setattr(get_settings(), "graphdb_password", os.environ["NEO4J_TEST_PASSWORD"])
    cypher.close()
    got = client.post(
        "/api/graph/cypher",
        json={"query": "MATCH (n:Obj) RETURN n LIMIT 5", "limit": 2},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["truncated"] is True and len(body["rows"]) == 2
    assert body["rows"][0][0]["_node"] is True and body["copy"]["copied_at"]
    wrote = client.post(
        "/api/graph/cypher",
        json={"query": "MATCH (n:Obj) SET n.label = 'x' RETURN n"},
        headers=admin.headers,
    )
    assert wrote.status_code == 422 and "읽기만" in wrote.json()["error"]["message"]
    # 붙인 `CYPHER 5` 와 질의의 `CYPHER 25` — Neo4j 가 같은 옵션의 두 값으로 거절한다.
    versioned = client.post(
        "/api/graph/cypher",
        json={"query": "CYPHER 25 MATCH (n:Obj) RETURN n LIMIT 1"},
        headers=admin.headers,
    )
    assert versioned.status_code == 422, versioned.text
    assert "Cypher 5" in versioned.json()["error"]["message"]
    cypher.close()
