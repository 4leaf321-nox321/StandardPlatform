"""열람 제한(ADR 0112)의 칸 규칙 — 일괄 수정 되돌리기 · 템플릿 · 「데이터까지」 내보내기 ·
파일 입력.

- 일괄 수정의 묶음 되돌리기는 일괄 수정 계획과 같이 볼 수 없는 칸이면 403 OBJECTS-0173
  이다. 고칠 수 없는 줄에는 「그대로」 · 「그 뒤에 다시 바뀜」 줄이라도 값을 싣지 않는다.
  객체 이력은 볼 수 없는 칸의 묶음 정보(묶음 번호 · 칸 이름)를 싣지 않는다 — 키를 바꾼
  칸의 옛 묶음도.
- 템플릿과 「데이터까지」 엑셀은 객체 내보내기처럼 볼 수 없는 칸의 열을 뺀다(엑셀은 개요가
  그 칸을 말한다 — 값이 비어 있는 것이 아니다).
- 파일 입력은 값이 모두 빈 볼 수 없는 칸의 열을 건너뛴다(빈 칸은 「안 보냄」). 값이
  하나라도 있으면(비움 표시 · JSON null 도) 그 칸을 다루는 일이라 거절한다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(`test_view_restrictions` 와 같다).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.modules.ontology.models import ViewRestriction
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_ontology_export import _full
from tests.api.test_rename import _rename_key
from tests.api.test_view_restrictions import _made
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _world(client: TestClient, admin: Signed) -> dict[str, Any]:
    """부품(단가 · 메모) 두 건 — 소유 부서는 관리자의 부서다(`manager` 가 그 부서 관리자,
    `member` 는 구성원). `far` 는 아무도 속하지 않은 부서."""
    tag = uuid.uuid4().hex[:6]
    label = f"단가부품{tag}"
    part = _make_type(client, admin, label=label, key_policy="optional")
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="note", label="메모", data_type="text")
    made = [
        _make_object(
            client,
            admin,
            part,
            label=f"부품{tag}-{i}",
            key=f"P{tag}-{i}",
            properties={"price": 100 + i, "note": "처음"},
        )
        for i in range(2)
    ]
    return {
        "part": part,
        "label": label,
        "far": _elsewhere(client, admin),
        "ids": [one["id"] for one in made],
        "keys": [one["key"] for one in made],
    }


def _hide_price(client: TestClient, admin: Signed, w: dict[str, Any]) -> None:
    """단가는 아무도 속하지 않은 부서만 본다 — 시스템 관리자 말고는 모두에게 「볼 수 없는
    칸」."""
    _made(client, admin, type_slug=w["part"], kind="field", key="price", workspaces=[w["far"]])


def _bulk(
    client: TestClient, who: Signed, part: str, ids: list[str], field: str, value: Any
) -> dict[str, Any]:
    done = client.post(
        f"/api/objects/{part}/bulk-edit",
        json={"ids": ids, "field": field, "value": value, "apply": True},
        headers=who.headers,
    )
    assert done.status_code == 200, done.text
    body = dict(done.json())
    assert body["applied"] is True and body["batch_id"], body
    return body


def _undo(client: TestClient, who: Signed, part: str, batch: str, apply: bool = False) -> Any:
    return client.post(
        f"/api/objects/{part}/bulk-edit/{batch}/undo",
        json={"apply": apply},
        headers=who.headers,
    )


def _history(
    client: TestClient, who: Signed, part: str, object_id: str
) -> list[dict[str, Any]]:
    got = client.get(f"/api/objects/{part}/{object_id}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def _object(client: TestClient, who: Signed, part: str, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{part}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["object"])


# --- 일괄 수정 되돌리기 ---------------------------------------------------------------


def test_볼_수_없는_칸의_묶음은_되돌리지_못하고_이력에_묶음이_안_보인다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed
) -> None:
    """일괄 수정 계획은 볼 수 없는 칸이면 403 인데, 같은 칸을 다시 쓰는 묶음 되돌리기는 칸
    규칙을 안 봐서 부서 관리자가 계획에서 지금 단가 → 예전 단가를 보고 적용으로 덮어썼다
    (2026-12-19 점검). 묶음 번호는 객체 이력이 그대로 내주었다."""
    w = _world(client, admin)
    part, ids = w["part"], w["ids"]
    _hide_price(client, admin, w)
    # 단가를 볼 수 있는 사람(시스템 관리자)이 단가를 일괄 수정했다.
    batch = _bulk(client, admin, part, ids, "properties.price", 999)["batch_id"]

    # 이력 — 그 칸을 못 보는 사람에게는 묶음(되돌리기의 입구 · 칸 이름)이 없다.
    assert all(entry["batch"] is None for entry in _history(client, manager, part, ids[0]))
    seen = [
        entry["batch"] for entry in _history(client, admin, part, ids[0]) if entry["batch"]
    ]
    assert seen and seen[0]["id"] == batch and seen[0]["field_label"] == "단가"

    # 되돌리기 — 계획(미리 보기)도 적용도 403, 값은 한 줄도 안 나간다.
    for who in (manager, member):
        for apply in (False, True):
            refused = _undo(client, who, part, batch, apply=apply)
            assert refused.status_code == 403, (who.email, apply, refused.text)
            assert refused.json()["error"]["code"] == code("OBJECTS", 173)
            assert "999" not in refused.text and "100" not in refused.text
    assert [_object(client, admin, part, one)["properties"]["price"] for one in ids] == [
        999,
        999,
    ]

    # 그 칸을 볼 수 있는 사람은 그대로 되돌린다.
    planned = _undo(client, admin, part, batch)
    assert planned.status_code == 200, planned.text
    assert planned.json()["counts"]["change"] == 2


def test_되돌리기_계획은_고칠_수_없는_줄에_값을_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """「그대로」 · 「그 뒤에 다시 바뀜」 줄은 고칠 권한을 보기 전에 지금 값 · 그때 값을
    실었다 — 객체를 볼 수만 있는 사람도 계획을 직접 부르면 받았다. 일괄 수정 계획처럼 고칠
    수 없는 줄은 이유만 적는다."""
    w = _world(client, admin)
    part, ids = w["part"], w["ids"]
    batch = _bulk(client, admin, part, ids, "properties.note", "일괄")["batch_id"]
    # 하나는 그 뒤에 다시 바뀌고(「그 뒤에 다시 바뀜」), 하나는 그때 값으로 돌아갔다
    # (「그대로」).
    for object_id, note in ((ids[0], "나중"), (ids[1], "처음")):
        patched = client.patch(
            f"/api/objects/{part}/{object_id}",
            json={"properties": {"note": note}},
            headers=admin.headers,
        )
        assert patched.status_code == 200, patched.text

    planned = _undo(client, member, part, batch)
    assert planned.status_code == 200, planned.text
    rows = planned.json()["rows"]
    assert len(rows) == 2
    for one in rows:
        assert one["action"] == "error", one
        assert one["before"] == "" and one["after"] == "", one
        assert "고칠 수 없습니다" in one["message"], one

    # 고칠 수 있는 사람에게는 그대로 보인다.
    mine = {one["id"]: one for one in _undo(client, admin, part, batch).json()["rows"]}
    assert mine[ids[0]]["action"] == "error"
    assert (mine[ids[0]]["before"], mine[ids[0]]["after"]) == ("나중", "처음")
    assert mine[ids[1]]["action"] == "unchanged"


def test_키를_바꾼_볼_수_없는_칸의_옛_묶음도_이력에_안_보인다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """묶음 표식에는 그때의 키가 적혀 있다 — 이력은 바꾸기 전 기록을 새 키로 읽으므로
    (ADR 0093) 묶음의 칸도 새 키로 읽어야 지금 키에 걸린 칸 규칙이 그 묶음을 가린다."""
    w = _world(client, admin)
    part, ids = w["part"], w["ids"]
    _bulk(client, admin, part, ids, "properties.price", 500)
    renamed = _rename_key(client, admin, part, "price", "unit_price", apply=True)
    assert renamed.status_code == 200, renamed.text
    _made(client, admin, type_slug=part, kind="field", key="unit_price", workspaces=[w["far"]])

    assert all(entry["batch"] is None for entry in _history(client, manager, part, ids[0]))
    assert any(entry["batch"] for entry in _history(client, admin, part, ids[0]))


# --- 템플릿 · 데이터까지 내보내기 · 파일 입력 ----------------------------------------------


def _template_header(client: TestClient, who: Signed, part: str) -> list[str]:
    got = client.get(f"/api/objects/{part}/template", headers=who.headers)
    assert got.status_code == 200, got.text
    return next(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))


def _import(
    client: TestClient, who: Signed, part: str, rows: list[dict[str, Any]], apply: bool = False
) -> dict[str, Any]:
    got = client.post(
        f"/api/objects/{part}/import-rows",
        json={"rows": rows, "workspace_slug": who.workspace, "apply": apply},
        headers=who.headers,
    )
    assert got.status_code in (200, 422), got.text
    return dict(got.json())


def test_템플릿과_데이터까지_내보내기는_볼_수_없는_칸의_열을_싣지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """두 파일이 볼 수 없는 칸까지 모든 속성 열을 실어, 받은 템플릿을 그대로 채워 올리면
    「볼 수 없는 칸에는 값을 넣을 수 없습니다」 로 한 줄도 안 들어갔고, 엑셀은 그 칸을 빈
    칸으로 보여 「미입력」 으로 읽혔다(2026-12-19 점검). 객체 내보내기 작업은 이미 그 열을
    뺐다."""
    w = _world(client, admin)
    part, label = w["part"], w["label"]
    _hide_price(client, admin, w)

    header = _template_header(client, manager, part)
    assert "note" in header and "price" not in header
    assert "price" in _template_header(client, admin, part)

    # 받은 그대로 채워 올리면 들어간다(빈 칸은 「안 보냄」).
    row = {name: "" for name in header} | {"label": "템플릿 부품", "note": "템플릿"}
    planned = _import(client, manager, part, [row])
    assert planned["errors"] == [] and planned["counts"]["create"] == 1, planned

    # 데이터까지 — 열째 빠지고, 개요가 「볼 수 없는 칸」 을 말한다.
    book = load_workbook(io.BytesIO(_full(client, manager, "xlsx").content))
    lines = [list(one) for one in book[label].values]
    assert "price" not in lines[0] and "note" in lines[0]
    assert len(lines) == 3  # 머리줄 + 두 건 — 객체 행은 그대로 나간다.
    overview = {one[0]: one[1] for one in book["개요"].values}
    assert label in str(overview["볼 수 없는 칸"]) and "단가" in str(overview["볼 수 없는 칸"])

    everything = load_workbook(io.BytesIO(_full(client, admin, "xlsx").content))
    full = [list(one) for one in everything[label].values]
    assert "price" in full[0]
    assert {line[full[0].index("price")] for line in full[1:]} == {100, 101}
    assert "볼 수 없는 칸" not in {one[0] for one in everything["개요"].values}


def test_파일_입력은_값이_모두_빈_볼_수_없는_칸의_열을_건너뛰고_값이_있으면_거절한다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """정의로 열을 세우는 붙여넣기 표와, 그 칸을 볼 수 있는 사람이 받은 템플릿은 그 열을 싣고
    온다 — 값이 모두 비었으면 그 칸을 읽지도 쓰지도 않으므로 열이 없는 것과 같다. 열이 있다는
    것만으로 통째로 거절하던 때는 붙여넣기 표로는 그 타입에 한 줄도 넣을 수 없었다(열을 뺄
    길이 없다)."""
    w = _world(client, admin)
    part, ids, keys = w["part"], w["ids"], w["keys"]
    _hide_price(client, admin, w)

    rows = [
        {"key": keys[0], "label": "고친 부품", "note": "고침", "price": ""},
        {"key": "", "label": "새 부품", "note": "새", "price": "  "},
    ]
    planned = _import(client, manager, part, rows)
    assert planned["errors"] == [], planned
    assert planned["counts"]["update"] == 1 and planned["counts"]["create"] == 1, planned
    applied = _import(client, manager, part, rows, apply=True)
    assert applied["applied"] is True, applied
    # 빈 칸은 「안 보냄」 — 가린 값은 그대로 남는다.
    kept = _object(client, admin, part, ids[0])["properties"]
    assert kept == {"price": 100, "note": "고침"}

    # 값이 하나라도 있으면 그 칸을 다루는 일이다 — 비움 표시 · JSON null 도 「비움」 이라는
    # 값이다.
    for value in ("5", None, "\\null"):
        refused = _import(
            client,
            manager,
            part,
            [{"label": "거절", "price": ""}, {"label": "거절2", "price": value}],
        )
        assert any("볼 수 없는 칸" in one for one in refused["errors"]), (value, refused)
    # 라벨로 적은 열도 같다.
    by_label = _import(client, manager, part, [{"label": "라벨 열", "단가": "7"}])
    assert any("볼 수 없는 칸" in one for one in by_label["errors"]), by_label
    assert _import(client, manager, part, [{"label": "라벨 열", "단가": ""}])["errors"] == []
