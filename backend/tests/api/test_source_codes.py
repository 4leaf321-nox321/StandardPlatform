"""원천이 보낸 못 찾은 코드(ADR 0119) — 다른 시스템의 코드를 별칭 후보로.

생산실적 원천의 「제조사」 칸에 `M404` 가 오는데 플랫폼에는 `M-0404` 로 있다. 데이터 소스는 그
칸만 비우고 기다리고(참조 대기, ADR 0089), 묶음 입력은 `missing_refs=blank` 면 그 칸만 비운다.
그 코드가 어디에도 모이지 않아, 사람은 무엇을 이어야 하는지 몰랐다.

- `REF_WAIT_LIMIT` 번 연속 못 찾은 코드는 검토함 · 별칭 후보에 선다 — 사람의 문턱(세 번 · 두
  사람) 없이. 어느 원천이 몇 줄로 보냈는지 함께 보인다.
- 5분마다 도는 소스도 수가 불지 않는다 — 원천마다 지금 그 코드를 가리키는 줄 수로 덮는다.
- 별칭을 붙이면 다음 동기화가 비운 칸을 채운다. 가리키는 것이 다른 길로 들어와 풀리면 그
  줄이 저절로 사라진다.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi.testclient import TestClient

from app.modules.datasources import services
from app.modules.objects import misses
from app.modules.ontology.models import PropertyDef
from tests.api.conftest import Signed, bundle_import
from tests.api.test_alias_candidates import _candidates
from tests.api.test_datasource_core import FakeCore, _source, _sync, _vendor_type, sibling
from tests.api.test_datasource_refs import _by_key, _item
from tests.api.test_ontology import _make_object, _make_property, _make_type, _uniq

_ = sibling
AT = "2026-09-01T00:00:00.000000Z"


def _with_maker(client: TestClient, admin: Signed) -> tuple[str, str]:
    """공급사(원천이 채운다)와 제조사(사람이 관리한다) — 공급사의 「제조사」 칸이 가리킨다."""
    vendor = _vendor_type(client, admin)
    maker = _make_type(client, admin, label="제조사", key_policy="optional")
    _make_property(
        client,
        admin,
        vendor,
        key="maker",
        label="제조사",
        data_type="object_ref",
        ref_type_slug=maker,
    )
    return vendor, maker


def _maker_source(client: TestClient, admin: Signed, vendor: str) -> dict[str, Any]:
    return _source(
        client,
        admin,
        vendor,
        name="생산실적 원천",
        mapping={
            "external_key": "key",
            "columns": [
                {"source": "key", "target": "key"},
                {"source": "label", "target": "label"},
                {"source": "maker", "target": "properties.maker"},
            ],
        },
    )


def _code(client: TestClient, admin: Signed, scope: str, text: str) -> dict[str, Any] | None:
    found = [one for one in _candidates(client, admin, type=scope) if one["text"] == text]
    return found[0] if found else None


def test_세_번_연속_못_찾은_원천_코드는_검토함에_서고_수가_불지_않으며_별칭으로_이어진다(
    client: TestClient, admin: Signed, sibling: FakeCore
) -> None:
    vendor, maker = _with_maker(client, admin)
    real = _make_object(client, admin, maker, key="M-0404", label="정식 제조사")
    sibling.items = [
        _item("V-001", "부품", AT, maker="M404"),
        _item("V-002", "다른 부품", AT, maker="M404"),
        _item("V-003", "셋째 부품", AT),
    ]
    source = _maker_source(client, admin, vendor)

    # 갓 기다리기 시작한 코드는 아직 안 세운다 — 다음 차례에 상대가 올 수 있다.
    for _round in range(services.REF_WAIT_LIMIT - 1):
        got = _sync(client, admin, source["slug"])
        assert got["counts"]["refs_waiting"] == 2, got["counts"]
        assert _code(client, admin, maker, "M404") is None

    late = _sync(client, admin, source["slug"])
    assert late["counts"]["refs_error"] == 2, late["counts"]
    row = _code(client, admin, maker, "M404")
    assert row is not None
    # 사람이 찾은 적은 없다 — 원천이 두 줄로 보냈다.
    assert row["hits"] == 0 and row["people"] == 0 and row["vias"] == ["datasource"]
    assert row["source_rows"] == 2
    (origin,) = row["origins"]
    assert origin["kind"] == "datasource" and origin["rows"] == 2
    assert origin["key"] == f"datasource:{source['slug']}"
    assert origin["label"] == "데이터 소스 「생산실적 원천」"

    # 5분마다 돌아도 같은 코드의 수는 그대로다(지금 가리키는 줄 수로 덮는다).
    for _round in range(2):
        _sync(client, admin, source["slug"])
    again = _code(client, admin, maker, "M404")
    assert again is not None and again["source_rows"] == 2 and again["hits"] == 0

    # 검토함에 바로 선다 — 사람의 문턱(세 번 · 두 사람)을 안 본다.
    items = client.get(
        "/api/review/items",
        params={"kind": "alias_candidate", "type": maker},
        headers=admin.headers,
    )
    assert items.status_code == 200, items.text
    (item,) = [one for one in items.json()["items"] if one["id"] == row["id"]]
    assert any(
        "원천이 보낸 코드 — 데이터 소스 「생산실적 원천」 2줄이 가리켰으나" in one
        for one in item["evidence"]
    ), item["evidence"]
    assert not any("번 · " in one and "명이 찾았으나" in one for one in item["evidence"])

    # 별칭으로 붙이면 다음 동기화가 비운 칸을 채운다.
    done = client.post(
        f"/api/objects/alias-candidates/{row['id']}/attach",
        json={"object_id": real["id"], "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["candidate"]["status"] == "attached"
    filled = _sync(client, admin, source["slug"])
    assert filled["run"]["status"] == "ok", filled["run"]
    assert filled["counts"]["refs_resolved"] == 2, filled["counts"]
    rows = _by_key(client, admin, vendor)
    assert rows["V-001"]["properties"]["maker"] == real["id"]
    assert rows["V-002"]["properties"]["maker"] == real["id"]
    # 붙인 줄은 「붙임」 으로 남고 원천은 빠진다(더 기다리는 줄이 없다).
    (closed,) = [
        one
        for one in _candidates(client, admin, type=maker, status="attached")
        if one["text"] == "M404"
    ]
    assert closed["origins"] == [] and closed["source_rows"] == 0


def test_가리키는_것이_다른_길로_들어와_풀리면_그_줄은_저절로_사라진다(
    client: TestClient, admin: Signed, sibling: FakeCore
) -> None:
    vendor, maker = _with_maker(client, admin)
    sibling.items = [_item("V-001", "부품", AT, maker="M-77")]
    source = _maker_source(client, admin, vendor)
    for _round in range(services.REF_WAIT_LIMIT):
        _sync(client, admin, source["slug"])
    assert _code(client, admin, maker, "M-77") is not None

    # 사람이 그 제조사를 넣는다 — 다음 차례의 참조 대기 풀이가 찾는다.
    made = _make_object(client, admin, maker, key="M-77", label="새 제조사")
    resolved = _sync(client, admin, source["slug"])
    assert resolved["counts"]["refs_resolved"] == 1, resolved["counts"]
    assert _by_key(client, admin, vendor)["V-001"]["properties"]["maker"] == made["id"]
    assert _code(client, admin, maker, "M-77") is None
    assert not [
        one
        for one in _candidates(client, admin, type=maker, status="all")
        if one["text"] == "M-77"
    ]


def test_못_찾으면_비우는_묶음의_코드도_별칭_후보로_남고_다시_올려도_수가_불지_않는다(
    client: TestClient, admin: Signed
) -> None:
    company, tool = _uniq("company"), _uniq("tool")
    body = {
        "ontology": {
            "types": [
                {"slug": company, "label": "기업", "key_policy": "required"},
                {
                    "slug": tool,
                    "label": "툴",
                    "key_policy": "required",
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
        "objects": [
            {"type_slug": company, "rows": [{"key": "C-1", "label": "기업1"}]},
            {
                "type_slug": tool,
                "rows": [
                    {"key": "T-1", "label": "툴1", "vendor": "C-1"},
                    {"key": "T-2", "label": "툴2", "vendor": "100234"},
                    {"key": "T-3", "label": "툴3", "vendor": "100234"},
                ],
            },
        ],
        "origin": {"system": "datarelay", "pipeline": "mes-tools"},
        "missing_refs": "blank",
        "apply": True,
    }
    first = bundle_import(client, admin, body)
    assert first["ok"] is True and first["applied"] is True, first
    # 숫자뿐인 코드도 남긴다 — 사람이 친 말과 달리 참조 칸의 값이다.
    row = _code(client, admin, company, "100234")
    assert row is not None and row["source_rows"] == 2 and row["vias"] == ["bundle"]
    (origin,) = row["origins"]
    assert origin["key"] == "bundle:datarelay/mes-tools"
    assert origin["label"] == "묶음 입력 「datarelay/mes-tools」"
    # 찾은 코드(C-1)는 안 남는다.
    assert _code(client, admin, company, "C-1") is None

    # 같은 파일을 다시 올려도 수가 그대로다.
    bundle_import(client, admin, body)
    again = _code(client, admin, company, "100234")
    assert again is not None and again["source_rows"] == 2

    # 다음 묶음이 그 기업을 넣는다 — 이제 찾히는 코드는 빠진다(묶음은 일부만 보내므로 안 온
    # 것을 다 빼지는 않는다).
    later = {
        "objects": [{"type_slug": company, "rows": [{"key": "100234", "label": "기업2"}]}],
        "origin": {"system": "datarelay", "pipeline": "mes-tools"},
        "missing_refs": "blank",
        "apply": True,
    }
    bundle_import(client, admin, later)
    assert _code(client, admin, company, "100234") is None


def test_원천_코드는_여러_값_칸을_나눠_줄마다_한_번_센다() -> None:
    maker = PropertyDef(
        key="makers", label="제조사", data_type="object_ref", ref_type_slug="maker", multi=True
    )
    plain = PropertyDef(key="note", label="메모", data_type="text")
    codes = misses.unfound_codes(
        [maker, plain],
        [
            [("makers", "M-1; M-2;M-1"), ("note", "M-1")],
            [("makers", ["M-2", "\\null"])],
            [("makers", "00012345")],
        ],
    )
    assert codes == Counter(
        {("maker", "M-1"): 1, ("maker", "M-2"): 2, ("maker", "00012345"): 1}
    )
