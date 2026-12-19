"""열람 제한(ADR 0112) — 이력의 근거(ADR 0110)가 가린 것을 내보이지 않는다.

근거의 인용(`quote`)은 값을 뽑은 원문 문장이라 그 줄이 실어 온 값을 그대로 담는다. 이력이 가린
칸 · 가린 끝의 이름을 빼도 인용이 남으면 값이 인용으로 샌다(2026-12-19 점검 A12).

- 칸 규칙: 기록이 가린 칸을 바꿨거나 그 기록 시점의 값(스냅샷)에 가린 칸이 있으면, 그 칸을 못
  보는 사람에게는 그 기록의 근거에서 인용을 뺀다(파일 · 시트 · 행 · 쪽은 남는다). 그 시점에
  값이 있었으면 줄이 그 값을 함께 실어 왔을 수 있다 — 다른 칸만 바뀐 줄이라도. 가린 칸만 바꾼
  기록은 근거를 싣지 않는다. 칸마다 지금 값의 근거(`/evidence`)도 이렇게 거른 기록을 쓴다.
- 관계 기록의 저쪽 끝을 못 보는 사람에게는 그 기록의 근거를 싣지 않는다 — 이름을 가린 끝이
  인용 · 파일 이름으로 보인다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(`test_view_restrictions` 와 같다).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.modules.objects.system import HIDDEN_LABEL
from app.modules.ontology.models import ViewRestriction
from tests.api.conftest import Signed, bundle_import
from tests.api.test_ontology import _make_object, _make_property, _make_relation, _make_type
from tests.api.test_view_restrictions import _made
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _history(
    client: TestClient, who: Signed, part: str, object_id: str
) -> list[dict[str, Any]]:
    got = client.get(f"/api/objects/{part}/{object_id}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def _fields(client: TestClient, who: Signed, part: str, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{part}/{object_id}/evidence", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["fields"])


def _send(
    client: TestClient,
    admin: Signed,
    part: str,
    rows: list[dict[str, Any]],
    sources: list[dict[str, Any] | None],
) -> None:
    body = {
        "objects": [
            {
                "type_slug": part,
                "workspace_slug": admin.workspace,
                "rows": rows,
                "sources": sources,
            }
        ],
        "apply": True,
    }
    done = bundle_import(client, admin, body)
    assert done["ok"] is True, done


def _id_of(client: TestClient, who: Signed, part: str, key: str) -> str:
    rows = client.get(f"/api/objects/{part}", headers=who.headers).json()["items"]
    return str(next(one["id"] for one in rows if one["key"] == key))


def test_가린_칸을_실어_온_줄의_인용은_그_칸을_못_보는_사람에게_빠진다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label=f"견적부품{tag}", key_policy="optional")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="note", label="메모", data_type="text")
    # 단가는 아무도 속하지 않은 부서만 본다 — 시스템 관리자 말고는 모두에게 「볼 수 없는 칸」.
    _made(
        client,
        admin,
        type_slug=part,
        kind="field",
        key="price",
        workspaces=[_elsewhere(client, admin)],
    )
    bolt, nut = f"BT{tag}", f"NT{tag}"

    # 만든 줄 — 볼트는 단가와 함께, 너트는 단가 없이.
    _send(
        client,
        admin,
        part,
        [
            {"key": bolt, "label": "볼트", "price": 12300, "note": "보통"},
            {"key": nut, "label": "너트", "note": "처음"},
        ],
        [
            {
                "file": "견적서-2026Q4.pdf",
                "page": 3,
                "quote": f"{bolt} 단가 12,300원(VAT 별도)",
            },
            {"file": "메모.pdf", "page": 1, "quote": f"{nut} 메모 처음"},
        ],
    )
    # 단가만 바꾼 줄.
    _send(
        client,
        admin,
        part,
        [{"key": bolt, "label": "볼트", "price": 13000}],
        [{"file": "견적서-2027Q1.pdf", "page": 1, "quote": f"{bolt} 단가 13,000원"}],
    )
    # 메모만 바뀐 줄 — 단가는 같은 값을 다시 실어 왔다(「그대로」 라 바뀐 칸에는 없다).
    _send(
        client,
        admin,
        part,
        [{"key": bolt, "label": "볼트", "price": 13000, "note": "올림"}],
        [
            {
                "file": "견적서-2027Q2.xlsx",
                "sheet": "부품",
                "row": 7,
                "quote": "13,000원 · 올림",
            }
        ],
    )
    # 단가가 한 번도 없던 너트의 메모만 바뀐 줄.
    _send(
        client,
        admin,
        part,
        [{"key": nut, "label": "너트", "note": "다시"}],
        [{"file": "메모.pdf", "page": 2, "quote": f"{nut} 메모 다시"}],
    )
    bolt_id, nut_id = _id_of(client, admin, part, bolt), _id_of(client, admin, part, nut)

    # 시스템 관리자는 인용까지 그대로 본다.
    seen = _history(client, admin, part, bolt_id)
    assert [one["action"] for one in seen] == [
        "object.update",
        "object.update",
        "object.create",
    ]
    assert [one["evidence"]["quote"] for one in seen] == [
        "13,000원 · 올림",
        f"{bolt} 단가 13,000원",
        f"{bolt} 단가 12,300원(VAT 별도)",
    ]

    latest, price_only, made = _history(client, member, part, bolt_id)
    # 만든 기록 — 그 시점의 값에 단가가 있다: 자리는 남고 인용은 빠진다.
    assert made["evidence"] == {"file": "견적서-2026Q4.pdf", "page": 3}
    assert "price" not in made["snapshot"]["properties"]
    # 단가만 바꾼 기록 — 「고침」 만 남고 근거도 없다(파일 이름도 그 값의 자리다).
    assert price_only["changes"] == {} and price_only["evidence"] is None
    # 메모만 바뀐 기록이라도 그때 단가가 있었다 — 줄이 단가를 함께 실어 왔을 수 있다.
    assert set(latest["changes"]) == {"properties.note"}
    assert latest["evidence"] == {"file": "견적서-2027Q2.xlsx", "sheet": "부품", "row": 7}

    # 단가가 없던 객체의 기록은 인용이 그대로다 — 가린 값이 실릴 자리가 없었다.
    assert [one["evidence"]["quote"] for one in _history(client, member, part, nut_id)] == [
        f"{nut} 메모 다시",
        f"{nut} 메모 처음",
    ]

    # 칸마다 지금 값의 근거도 같다 — 단가는 아예 없고, 다른 칸의 근거에 인용이 없다.
    fields = _fields(client, member, part, bolt_id)
    assert "price" not in fields
    assert fields["note"]["evidence"] == {
        "file": "견적서-2027Q2.xlsx",
        "sheet": "부품",
        "row": 7,
    }
    assert fields["label"]["evidence"] == {"file": "견적서-2026Q4.pdf", "page": 3}
    assert all("quote" not in (one["evidence"] or {}) for one in fields.values())
    # 관리자의 단가 근거는 단가를 마지막으로 바꾼 줄의 인용이다.
    assert _fields(client, admin, part, bolt_id)["price"]["evidence"]["quote"] == (
        f"{bolt} 단가 13,000원"
    )


def test_가린_끝과_맺은_관계_기록의_근거는_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    vendor = _make_type(client, admin, label=f"비밀공급사{tag}", key_policy="optional")
    part = _make_type(client, admin, label=f"공급부품{tag}", key_policy="optional")
    supplied = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
    )
    # 전역 객체 — 타입 규칙은 소유 부서가 자기 것을 보게 두므로 전역이어야 가려진다.
    secret = _make_object(
        client, admin, vendor, label="흑룡상사", key=f"V{tag}", workspace_slug=None
    )
    bolt = _make_object(client, admin, part, label="볼트", key=f"B{tag}")
    done = bundle_import(
        client,
        admin,
        {
            "relations": [
                {
                    "type_slug": part,
                    "rows": [{"src": bolt["key"], "relation": supplied, "dst": secret["key"]}],
                    "sources": [
                        {
                            "file": "흑룡상사-계약.pdf",
                            "page": 2,
                            "quote": "볼트는 흑룡상사에서 전량 받는다.",
                        }
                    ],
                }
            ],
            "apply": True,
        },
    )
    assert done["ok"] is True, done
    # 공급사 타입은 아무도 속하지 않은 부서만 본다.
    _made(client, admin, type_slug=vendor, kind="type", workspaces=[_elsewhere(client, admin)])

    seen = next(
        one for one in _history(client, admin, part, bolt["id"]) if one["kind"] == "relation"
    )
    assert seen["relation"]["other_label"] == "흑룡상사"
    assert seen["evidence"]["quote"] == "볼트는 흑룡상사에서 전량 받는다."

    hidden = next(
        one for one in _history(client, member, part, bolt["id"]) if one["kind"] == "relation"
    )
    assert hidden["relation"]["other_label"] == HIDDEN_LABEL
    assert hidden["evidence"] is None
