"""옮기기(ADR 0094)는 원 타입의 열람 제한(ADR 0112)을 대상이 덮을 때만 — 2026-12-19 점검 A8.

규칙은 타입에 붙고 판정도 객체의 지금 타입으로 한다. 옮기기는 객체의 타입과 칸 키를 대상의
것으로 바꾸면서 규칙을 세지도 알리지도 않아, 규칙 없는 대상으로 옮기면 원 타입에서 가려 두었던
객체 · 칸이 모든 사용자 · AI 토큰 · 내보내기 · 검색에 열렸다.

- 계획은 원 타입의 열람 제한 수를 「바뀌는 자리」 에 늘 보인다.
- 원 규칙마다 대상에 같은 자리를 가리는 규칙(타입 전부 · 대응하는 칸 · 같은 값)이 있고 그 볼 수
  있는 부서가 원 규칙의 부서와 같거나 그 일부가 아니면 막고, 대상에 먼저 추가할 규칙을 말한다.
  규칙을 대상으로 베끼지는 않는다. 넓은 규칙(원 규칙에 없는 부서까지)은 덮지 않는다.
- 칸을 버려도 그 값은 이력(옮기기 전 기록)에 원 키 그대로 남는다 — 버리는 칸 · 정의 없는
  칸의 칸 규칙도 그 키를 가리는 대상의 「칸」 규칙이 덮어야 옮긴다. 값 규칙의 칸을 버리면
  대상의 타입 규칙만 덮는다.
- 대상에 규칙이 있으면 옮긴 객체가 따를 대상의 규칙을 알린다.
- 원 타입에서 키 · slug 를 바꾸기 전의 기록(옛 키 · 옛 slug 의 이름표)도 옮긴 뒤 이력 · 변경
  이력이 지금 키로 읽어 대상의 「칸」 규칙이 가린다 — 두 번 옮겼으면 가운데 타입에서 바꾼
  키까지, 원 타입을 지웠으면 지운 타입의 키 변경까지. 옮기기 전에 지운, 같은 slug 를 쓰던
  다른 타입의 키 변경은 섞지 않는다. 원 타입이 내놓은 slug 를 다른 타입이 받아 쓰다 먼저 같은
  대상으로 옮겨 가도, 그 타입의 키 변경 · 칸 대응은 원 타입의 옛 기록에 걸지 않는다(slug 를 쓴
  동안의 앞은 다른 타입이 그 slug 를 마지막으로 내놓은 때).

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.modules.ontology.models import ViewRestriction
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type

#: 옮기기 계획의 「바뀌는 자리」 이름.
PLACE = "원 타입의 열람 제한(옮긴 객체는 대상의 규칙을 따름)"


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _hex() -> str:
    return uuid.uuid4().hex[:6]


def _department(client: TestClient, admin: Signed, name: str) -> str:
    """내가 속하지 않은 부서 — 문구로 가려 보려고 이름을 따로 준다."""
    slug = f"dept-{_hex()}"
    made = client.post(
        "/api/workspaces", json={"slug": slug, "name": name}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    return slug


def _rule(client: TestClient, admin: Signed, **body: Any) -> dict[str, Any]:
    made = client.post("/api/ontology/view-restrictions", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text
    return dict(made.json())


def _plan(client: TestClient, admin: Signed, source: str, target: str, **body: Any) -> Any:
    got = client.post(
        f"/api/ontology/types/{source}/move",
        json={"to": target, **body},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    return got.json()


def _places(plan: dict[str, Any]) -> dict[str, int]:
    return {one["what"]: one["count"] for one in plan["places"]}


def _labels(client: TestClient, who: Signed, slug: str) -> set[str]:
    got = client.get(f"/api/objects/{slug}", headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["label"] for one in got.json()["items"]}


def _history(client: TestClient, who: Signed, slug: str, oid: str) -> str:
    """그 사람이 받는 이력(바뀐 칸 · 그때의 값) 원문 — 값 글자가 실렸나 본다."""
    got = client.get(f"/api/objects/{slug}/{oid}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    return str(got.text)


def _limited(plan: dict[str, Any]) -> list[str]:
    return [one for one in plan["errors"] if one.startswith("열람 제한")]


def test_타입_규칙을_대상이_덮지_않으면_막고_같은_규칙을_두면_옮긴_뒤에도_가린다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = _hex()
    hr = _department(client, admin, f"인사팀{tag}")
    old = _make_type(client, admin, label=f"인사평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="score", label="점수", data_type="number")
    new = _make_type(client, admin, label=f"인사평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="score", label="점수", data_type="number")
    _make_object(
        client, admin, old, label=f"평가{tag}", workspace_slug=None, properties={"score": 90}
    )
    _rule(client, admin, type_slug=old, kind="type", workspaces=[hr])
    assert _labels(client, member, old) == set()

    plan = _plan(client, admin, old, new)
    assert _places(plan)[PLACE] == 1, plan["places"]
    [error] = _limited(plan)
    assert "「타입 전부」" in error and f"인사팀{tag}" in error, error
    assert f"옮기기 전에 대상 인사평가 {tag}에 「타입 전부」 규칙" in error, error
    assert "추가하십시오" in error, error
    refused = _plan(client, admin, old, new, apply=True)
    assert refused["applied"] is False and _limited(refused), refused
    assert _labels(client, member, new) == set() and _labels(client, admin, new) == set()

    # 대상의 넓은 규칙(내 부서까지)은 덮지 않는다 — 타입 규칙은 타입마다 하나라 수정을 말한다.
    wide = _rule(client, admin, type_slug=new, kind="type", workspaces=[hr, member.workspace])
    [wider] = _limited(_plan(client, admin, old, new))
    assert "「타입 전부」 규칙의 볼 수 있는 부서를" in wider and "수정하십시오" in wider, wider
    assert "대상의 원래 객체도 함께 좁아집니다" in wider, wider

    # 같은 부서로 좁히면 옮긴다 — 원 타입의 규칙 수는 그래도 보이고, 따를 규칙을 알린다.
    narrowed = client.patch(
        f"/api/ontology/view-restrictions/{wide['id']}",
        json={"workspaces": [hr]},
        headers=admin.headers,
    )
    assert narrowed.status_code == 200, narrowed.text
    ready = _plan(client, admin, old, new)
    assert ready["errors"] == [], ready["errors"]
    assert _places(ready)[PLACE] == 1
    said = " / ".join(ready["warnings"])
    assert f"대상 인사평가 {tag}의 열람 제한을 따릅니다" in said, said
    done = _plan(client, admin, old, new, apply=True)
    assert done["applied"] is True, done
    assert _labels(client, member, new) == set(), "옮긴 객체는 대상의 규칙으로 여전히 가려진다"
    assert _labels(client, admin, new) == {f"평가{tag}"}


def test_칸_규칙은_대응하는_대상_칸에_규칙이_있어야_옮기고_버리는_칸도_막는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = _hex()
    buyers = _department(client, admin, f"구매팀{tag}")
    old = _make_type(client, admin, label=f"부품_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="unit_price", label="단가", data_type="number")
    _make_property(client, admin, old, key="memo", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"부품 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="price", label="단가", data_type="number")
    bolt = _make_object(
        client,
        admin,
        old,
        label=f"볼트{tag}",
        workspace_slug=None,
        properties={"unit_price": 1200, "memo": "계약 단가"},
    )
    for key in ("unit_price", "memo"):
        _rule(client, admin, type_slug=old, kind="field", key=key, workspaces=[buyers])

    plan = _plan(client, admin, old, new)
    fields = {one["source"]: (one["action"], one["target"]) for one in plan["fields"]}
    assert fields == {"unit_price": ("map", "price"), "memo": ("create", "memo")}
    assert _places(plan)[PLACE] == 2
    errors = _limited(plan)
    price = next(one for one in errors if "단가(unit_price)" in one)
    assert f"칸 단가(price)에 「칸」 규칙(볼 수 있는 부서: 구매팀{tag}" in price, price
    memo = next(one for one in errors if "메모(memo)" in one)
    assert "칸 memo 이(가) 아직 없습니다" in memo, memo

    # 버려도 그 값은 이력에 원 키 그대로 남는다 — 버리라고 권하지도, 버린다고 통과시키지도
    # 않는다.
    assert all("null" not in one for one in errors), errors
    dropped = _plan(client, admin, old, new, mapping={"memo": None})
    [gone] = [one for one in _limited(dropped) if "memo" in one]
    assert "버려도 이력에 남은 그 값은" in gone and "삭제한 뒤 옮기십시오" in gone, gone
    assert [one for one in _limited(dropped) if "unit_price" in one], dropped["errors"]

    # 넓은 규칙(내 부서까지)은 덮지 않는다 — 내가 옮긴 단가를 새로 보게 된다.
    wide = _rule(
        client,
        admin,
        type_slug=new,
        kind="field",
        key="price",
        workspaces=[buyers, member.workspace],
    )
    still = _plan(client, admin, old, new, mapping={"memo": None})
    [wider] = [one for one in _limited(still) if "unit_price" in one]
    assert "「칸」 규칙의 볼 수 있는 부서를" in wider and "수정하십시오" in wider, wider
    narrowed = client.patch(
        f"/api/ontology/view-restrictions/{wide['id']}",
        json={"workspaces": [buyers]},
        headers=admin.headers,
    )
    assert narrowed.status_code == 200, narrowed.text
    _make_property(client, admin, new, key="memo", label="메모", data_type="text")
    _rule(client, admin, type_slug=new, kind="field", key="memo", workspaces=[buyers])
    ready = _plan(client, admin, old, new)
    assert ready["errors"] == [], ready["errors"]
    assert _plan(client, admin, old, new, apply=True)["applied"] is True

    got = client.get(f"/api/objects/{new}/{bolt['id']}", headers=member.headers)
    assert got.status_code == 200, got.text
    shown = got.json()["object"]
    assert sorted(shown["hidden_properties"]) == ["memo", "price"], shown
    assert "price" not in shown["properties"] and "memo" not in shown["properties"]


def test_값_규칙은_값마다_대상의_같거나_좁은_규칙이_덮어야_한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = _hex()
    security = _department(client, admin, f"보안팀{tag}")
    board = _department(client, admin, f"임원실{tag}")
    levels = ["공개", "대외비", "극비"]
    old = _make_type(client, admin, label=f"과제_구 {tag}", key_policy="optional")
    new = _make_type(client, admin, label=f"과제 {tag}", key_policy="optional")
    for slug in (old, new):
        _make_property(
            client,
            admin,
            slug,
            key="level",
            label="보안등급",
            data_type="enum",
            enum_options=levels,
        )
    for level in levels:
        _make_object(
            client,
            admin,
            old,
            label=f"{level}{tag}",
            workspace_slug=None,
            properties={"level": level},
        )
    _rule(
        client,
        admin,
        type_slug=old,
        kind="row",
        key="level",
        values=["대외비", "극비"],
        workspaces=[security, board],
    )
    assert _labels(client, member, old) == {f"공개{tag}"}

    # 대상의 값 규칙이 대외비만 덮는다(부서는 원 규칙의 일부) — 극비가 열린다.
    _rule(
        client,
        admin,
        type_slug=new,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[security],
    )
    [error] = _limited(_plan(client, admin, old, new))
    assert "「값이 맞는 객체」 보안등급(level) = 대외비 · 극비" in error, error
    assert "규칙(값 극비, 볼 수 있는 부서:" in error, error

    # 값 규칙의 칸을 버리면 맞출 값이 사라진다 — 대상의 타입 규칙만 덮는다.
    [gone] = _limited(_plan(client, admin, old, new, mapping={"level": None}))
    assert "버리면" in gone and "「타입 전부」 규칙" in gone, gone

    # 대상의 극비 규칙이 생기면 덮는다.
    _rule(
        client,
        admin,
        type_slug=new,
        kind="row",
        key="level",
        values=["극비"],
        workspaces=[security, board],
    )
    ready = _plan(client, admin, old, new)
    assert ready["errors"] == [], ready["errors"]
    said = " / ".join(ready["warnings"])
    assert "「값이 맞는 객체」 보안등급(level) = 대외비(볼 수 있는 부서: 보안팀" in said, said
    assert _plan(client, admin, old, new, apply=True)["applied"] is True
    assert _labels(client, member, new) == {f"공개{tag}"}, (
        "옮긴 뒤에도 대외비 · 극비는 가려진다"
    )


def test_삭제한_속성에_남은_칸_규칙은_대상이_같은_키를_가리거나_규칙을_정리해야_옮긴다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """속성을 삭제해도 규칙과 저장값 · 이력은 남고 규칙이 그 값을 계속 가린다 — 옮기면 남은
    값과 이력의 값이 키 그대로 대상으로 간다(버려도 이력에는 남는다). 지금 저장값이 없는 칸도
    이력에는 값이 있을 수 있어 막는다. 전에는 남은 값을 버리라고 권하고 버리면 통과시켜, 이력에
    남은 그 값이 옮긴 뒤 열렸다(2026-12-19 검토)."""
    tag = _hex()
    auditors = _department(client, admin, f"감사팀{tag}")
    old = _make_type(client, admin, label=f"메모_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="secret", label="비밀", data_type="text")
    _make_property(client, admin, old, key="draft", label="초안", data_type="text")
    new = _make_type(client, admin, label=f"메모 {tag}", key_policy="optional")
    made = _make_object(
        client,
        admin,
        old,
        label=f"비밀{tag}",
        workspace_slug=None,
        properties={"secret": "기밀비밀값1", "draft": "기밀초안값"},
    )
    # 초안은 비운다 — 지금 저장값은 없고 이력에만 남는다.
    cleared = client.patch(
        f"/api/objects/{old}/{made['id']}",
        json={"properties": {"secret": "기밀비밀값2", "draft": None}},
        headers=admin.headers,
    )
    assert cleared.status_code == 200, cleared.text
    for key in ("secret", "draft"):
        _rule(client, admin, type_slug=old, kind="field", key=key, workspaces=[auditors])
        gone = client.delete(
            f"/api/ontology/types/{old}/properties/{key}", headers=admin.headers
        )
        assert gone.status_code in (200, 204), gone.text
    assert "기밀" not in _history(client, member, old, made["id"]), "옮기기 전에는 가려진다"

    plan = _plan(client, admin, old, new)
    assert _places(plan)[PLACE] == 2
    errors = _limited(plan)
    assert len(errors) == 2, errors
    for key in ("secret", "draft"):
        said = next(one for one in errors if f"원 타입에 칸 {key} 의 정의가 없습니다" in one)
        assert "규칙이 필요 없으면 원 타입에서 삭제한 뒤 옮기" in said, said
        assert "null" not in said, said
    dropped = _plan(client, admin, old, new, mapping={"secret": None})
    assert len(_limited(dropped)) == 2, dropped["errors"]
    refused = _plan(client, admin, old, new, mapping={"secret": None}, apply=True)
    assert refused["applied"] is False, refused
    assert "기밀" not in _history(client, member, old, made["id"])

    # 대상에 같은 키의 칸과 그 칸을 가리는 「칸」 규칙이 있으면 이력의 원 키를 그 규칙이
    # 가린다 — 남은 값이 대상의 칸과 겹치면 버려야 하고(그 오류가 따로 막는다), 버려도
    # 통과한다.
    for key in ("secret", "draft"):
        _make_property(client, admin, new, key=key, label=key, data_type="text")
        _rule(client, admin, type_slug=new, kind="field", key=key, workspaces=[auditors])
    clash = _plan(client, admin, old, new)
    assert _limited(clash) == [], clash["errors"]
    assert any("겹칩니다" in one for one in clash["errors"]), clash["errors"]
    ready = _plan(client, admin, old, new, mapping={"secret": None})
    assert ready["errors"] == [], ready["errors"]
    assert _plan(client, admin, old, new, mapping={"secret": None}, apply=True)["applied"]
    assert "기밀" not in _history(client, member, new, made["id"]), "옮긴 뒤에도 가려진다"
    shown = _history(client, admin, new, made["id"])
    assert "기밀비밀값1" in shown and "기밀초안값" in shown, "값은 이력에 남아 있다"


def test_칸을_버려도_이력에_남은_값_때문에_막고_대응한_칸을_가리면_옮긴_뒤에도_가린다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """버린 칸의 값은 옮기기 전 기록에 남는다. 이력은 칸 대응에 있는 키만 대상의 키로 읽어
    버린 칸은 원 키 그대로 보이고(`history.KeyReader` — `_hops`), 가리기는 대상의 규칙으로만
    한다(`history._masked`). 그래서 버리기만 하면 원 타입에서 가려 두었던 값이 허용 부서 밖
    구성원의 이력(바뀐 칸 · 그때의 값)에 열렸다(2026-12-19 검토)."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    old = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="memo", label="메모", data_type="text")
    _make_property(client, admin, old, key="score", label="점수", data_type="number")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="score", label="점수", data_type="number")
    made = _make_object(
        client,
        admin,
        old,
        label=f"평가{tag}",
        workspace_slug=None,
        properties={"memo": "기밀메모X", "score": 1},
    )
    patched = client.patch(
        f"/api/objects/{old}/{made['id']}",
        json={"properties": {"memo": "기밀메모Y", "score": 2}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    _rule(client, admin, type_slug=old, kind="field", key="memo", workspaces=[far])
    assert "기밀메모" not in _history(client, member, old, made["id"]), (
        "옮기기 전에는 가려진다"
    )

    dropped = {"memo": None}
    [error] = _limited(_plan(client, admin, old, new, mapping=dropped))
    assert "칸 메모(memo)을(를) 버려도 이력에 남은 그 값은" in error, error
    refused = _plan(client, admin, old, new, mapping=dropped, apply=True)
    assert refused["applied"] is False, refused
    assert "기밀메모" not in _history(client, member, old, made["id"])

    # 대상의 칸에 대응하고 그 칸에 「칸」 규칙을 두면 옮긴다 — 이력은 옛 값을 대상의 키로 읽고
    # 대상의 규칙이 가린다.
    _make_property(client, admin, new, key="note", label="메모", data_type="text")
    _rule(client, admin, type_slug=new, kind="field", key="note", workspaces=[far])
    ready = _plan(client, admin, old, new, mapping={"memo": "note"})
    assert ready["errors"] == [], ready["errors"]
    done = _plan(client, admin, old, new, mapping={"memo": "note"}, apply=True)
    assert done["applied"] is True, done
    assert "기밀메모" not in _history(client, member, new, made["id"]), "옮긴 뒤에도 가려진다"
    assert "기밀메모Y" in _history(client, admin, new, made["id"]), "값은 이력에 남아 있다"


def test_버린_칸의_원_키를_대상의_칸_규칙이_가리면_옮긴다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """버린 칸은 이력에 원 키 그대로 남으므로, 대상에 같은 키의 칸과 그 칸을 가리는 「칸」
    규칙이 있으면 이력의 그 값도 가려진다 — 막을 까닭이 없다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    old = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="memo", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="memo", label="메모", data_type="number")
    made = _make_object(
        client,
        admin,
        old,
        label=f"평가{tag}",
        workspace_slug=None,
        properties={"memo": "기밀Z"},
    )
    patched = client.patch(
        f"/api/objects/{old}/{made['id']}",
        json={"properties": {"memo": "기밀W"}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    _rule(client, admin, type_slug=old, kind="field", key="memo", workspaces=[far])
    _rule(client, admin, type_slug=new, kind="field", key="memo", workspaces=[far])

    # 모양이 달라(글 → 수) 대응할 수 없는 칸을 버린다.
    ready = _plan(client, admin, old, new, mapping={"memo": None})
    assert ready["errors"] == [], ready["errors"]
    assert _plan(client, admin, old, new, mapping={"memo": None}, apply=True)["applied"]
    assert "기밀" not in _history(client, member, new, made["id"])
    shown = _history(client, admin, new, made["id"])
    assert "기밀Z" in shown and "기밀W" in shown, "값은 이력에 남아 있다"


# --- 원 타입에서 키 · slug 를 바꾸기 전의 기록 ----------------------------------------------
#
# 칸 대응은 옮길 때의 키로, 옮기기 기록은 옮길 때의 slug 로 적힌다. 원 타입에서 키나 slug 를
# 바꾸기 전에 남은 기록은 옛 키 · 옛 slug 의 이름표라, 이력이 그 기록을 칸 대응에 맞추지 못해
# 정의에 없는 옛 키로 읽었다 — 가리기는 대상의 지금 키로 하므로(`viewlimits.masked_keys`) 그
# 값이 허용 부서 밖 사람의 이력 · 변경 이력에 열렸다. 계획은 오류 없이 「덮였다」 고 했다
# (2026-12-19 점검). 이제 원 타입의 키 변경 · slug 변경까지 거쳐 지금 키로 읽는다
# (`objects/history.KeyReader`).


def _seen(client: TestClient, who: Signed, slug: str, oid: str) -> str:
    """그 사람이 받는 이력(전부 · 쪽)과 변경 이력(감사 목록)에서 그 객체의 줄 — 값 글자가
    실렸나 본다. 변경 이력은 부서 관리자가 자기 부서 기록을 본다."""
    page = client.get(f"/api/objects/{slug}/{oid}/history/page", headers=who.headers)
    assert page.status_code == 200, page.text
    audit = client.get(
        "/api/audit/entries",
        params={"target_table": "objects", "limit": 200},
        headers=who.headers,
    )
    assert audit.status_code == 200, audit.text
    rows = [one for one in audit.json()["items"] if one["target_id"] == oid]
    assert any(one["action"] == "object.update" for one in rows), rows
    return "\n".join(
        [_history(client, who, slug, oid), page.text, json.dumps(rows, ensure_ascii=False)]
    )


def _edited_keys(client: TestClient, who: Signed, slug: str, oid: str) -> set[str]:
    """이력의 고친 기록에 선 칸 · 그 시점의 값의 칸 — 지금 키로 읽혔나 본다."""
    got = client.get(f"/api/objects/{slug}/{oid}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    keys = {key for one in got.json() for key in one["changes"]}
    keys |= {
        f"snapshot.{key}"
        for one in got.json()
        if one["snapshot"]
        for key in one["snapshot"]["properties"]
    }
    return keys


def _secret_object(
    client: TestClient, admin: Signed, slug: str, key: str, workspace: str, tag: str
) -> str:
    """값을 한 번 고친 객체 — 만든 값 · 고친 값이 이력에 남는다(`기밀값가` → `기밀값나`)."""
    made = _make_object(
        client,
        admin,
        slug,
        label=f"평가{tag}",
        workspace_slug=workspace,
        properties={key: "기밀값가"},
    )
    patched = client.patch(
        f"/api/objects/{slug}/{made['id']}",
        json={"properties": {key: "기밀값나"}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    return str(made["id"])


def _rename_key(client: TestClient, admin: Signed, slug: str, old: str, new: str) -> None:
    done = client.post(
        f"/api/ontology/types/{slug}/properties/{old}/rename-key",
        json={"to": new, "apply": True},
        headers=admin.headers,
    )
    assert done.status_code == 200 and done.json()["applied"] is True, done.text


def _move_now(
    client: TestClient, admin: Signed, source: str, target: str, **body: Any
) -> None:
    ready = _plan(client, admin, source, target, **body)
    assert ready["errors"] == [], ready["errors"]
    assert _plan(client, admin, source, target, apply=True, **body)["applied"] is True


def _as_old_record(db: Session, source: str, target: str) -> None:
    """그 옮기기 기록을 이 판 전의 모양으로 — 원 타입의 id(`from_id`)를 뺀다."""
    db.execute(
        text(
            "UPDATE audit_entries SET changes = changes - 'from_id' "
            "WHERE action = 'ontology.type.move' AND target_label = :label"
        ),
        {"label": f"{source} → {target}"},
    )
    db.commit()


def test_원_타입에서_키를_바꾸기_전의_기록도_옮긴_뒤_대상의_칸_규칙으로_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    old = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="memo0", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="memo", label="메모", data_type="text")
    oid = _secret_object(client, admin, old, "memo0", manager.workspace, tag)
    _rename_key(client, admin, old, "memo0", "memo")
    for slug in (old, new):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    assert "기밀값" not in _seen(client, manager, old, oid), "옮기기 전에는 가려진다"

    _move_now(client, admin, old, new)
    assert "기밀값" not in _seen(client, manager, new, oid), "옮긴 뒤에도 가려진다"
    # 시스템 관리자는 키를 바꾸기 전의 값도 지금 키로 본다 — 정의에 없는 옛 키로 보이지 않는다.
    keys = _edited_keys(client, admin, new, oid)
    assert "properties.memo" in keys and "snapshot.memo" in keys, keys
    assert not {one for one in keys if one.endswith("memo0")}, keys
    shown = _history(client, admin, new, oid)
    assert "기밀값가" in shown and "기밀값나" in shown, "값은 이력에 남아 있다"


def test_옛_판의_옮기기_기록이어도_지운_원_타입의_키_변경을_거쳐_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """이 판 전의 옮기기 기록에는 원 타입의 id(`from_id`)가 없어 원 타입을 slug 로 찾는다 —
    옮긴 뒤 빈 원 타입을 지우는 것이 정리의 길이라(ADR 0094) 지운 원 타입의 키 변경까지 찾아야
    키를 바꾸기 전의 기록이 가려진다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    old = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="memo0", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="memo", label="메모", data_type="text")
    oid = _secret_object(client, admin, old, "memo0", manager.workspace, tag)
    _rename_key(client, admin, old, "memo0", "memo")
    for slug in (old, new):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    _move_now(client, admin, old, new)
    _as_old_record(db, old, new)
    gone = client.delete(f"/api/ontology/types/{old}", headers=admin.headers)
    assert gone.status_code == 204, gone.text

    assert "기밀값" not in _seen(client, manager, new, oid), "원 타입을 지운 뒤에도 가려진다"
    keys = _edited_keys(client, admin, new, oid)
    assert "properties.memo" in keys and "snapshot.memo" in keys, keys
    assert not {one for one in keys if one.endswith("memo0")}, keys


def test_옛_판의_옮기기_기록은_옮기기_전에_지운_같은_slug_타입의_키_변경을_섞지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """이 판 전의 옮기기 기록은 원 타입을 slug 로 찾는다 — 그 slug 를 옮기기 **전에** 쓰다 지운
    다른 타입은 옮길 때 없었으니 원 타입이 아니다. 후보에 넣던 때는 그 타입에서 바꾼 키(memo →
    memox)가 원 타입의 기록에 걸려, 그 값이 정의에 없는 키로 읽히고 대상의 「칸」 규칙(memo)을
    비켜 허용 부서 밖 사람에게 열렸다(2026-12-19 검토)."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    origin = _make_type(
        client, admin, slug=f"ow{tag}", label=f"원 {tag}", key_policy="optional"
    )
    _make_property(client, admin, origin, key="memo", label="메모", data_type="text")
    oid = _secret_object(client, admin, origin, "memo", manager.workspace, tag)
    # 같은 slug 를 먼저 쓰다 지운 타입 — 원 타입의 기록 뒤에 memo → memox 로 키를 바꿨다.
    shared = _make_type(
        client, admin, slug=f"ps{tag}", label=f"옛 {tag}", key_policy="optional"
    )
    _make_property(client, admin, shared, key="memo", label="메모", data_type="text")
    _rename_key(client, admin, shared, "memo", "memox")
    gone = client.delete(f"/api/ontology/types/{shared}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    # 원 타입이 그 slug 를 받아 옮긴다.
    renamed = client.post(
        f"/api/ontology/types/{origin}/rename",
        json={"to": shared, "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    target = _make_type(client, admin, label=f"대상 {tag}", key_policy="optional")
    _make_property(client, admin, target, key="memo", label="메모", data_type="text")
    for slug in (shared, target):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    assert "기밀값" not in _seen(client, manager, shared, oid), "옮기기 전에는 가려진다"
    _move_now(client, admin, shared, target)
    _as_old_record(db, shared, target)

    assert "기밀값" not in _seen(client, manager, target, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, target, oid)
    assert "properties.memo" in keys and "snapshot.memo" in keys, keys
    assert not {one for one in keys if one.endswith("memox")}, keys


def test_원_타입에서_키를_바꾼_칸을_버려도_옮길_때의_키로_읽어_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """버린 칸은 옮길 때의 원 키로 읽는다 — 그 키를 대상의 「칸」 규칙이 가리면 옮긴다
    (`move._uncovered`). 키를 바꾸기 전의 기록(옛 키)도 그 키로 읽혀야 그 규칙에 걸린다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    old = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, old, key="memo0", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    # 모양이 달라(글 → 수) 대응할 수 없는 칸이라 버린다.
    _make_property(client, admin, new, key="memo", label="메모", data_type="number")
    oid = _secret_object(client, admin, old, "memo0", manager.workspace, tag)
    _rename_key(client, admin, old, "memo0", "memo")
    for slug in (old, new):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])

    _move_now(client, admin, old, new, mapping={"memo": None})
    assert "기밀값" not in _seen(client, manager, new, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, new, oid)
    assert "properties.memo" in keys and not {one for one in keys if one.endswith("memo0")}
    assert "기밀값가" in _history(client, admin, new, oid), "값은 이력에 남아 있다"


def test_원_타입의_slug_를_바꾸기_전의_기록도_칸_대응대로_읽어_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """옮기기 기록의 원 타입은 옮길 때의 slug 다 — slug 를 바꾸기 전의 기록(이름표
    `<옛 slug>:…`)도 그 원 타입의 기록으로 알아보고 칸 대응(memo → note)대로 읽는다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    first = _make_type(client, admin, label=f"평가_구 {tag}", key_policy="optional")
    _make_property(client, admin, first, key="memo", label="메모", data_type="text")
    new = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, new, key="note", label="비고", data_type="text")
    oid = _secret_object(client, admin, first, "memo", manager.workspace, tag)
    old = f"{first}x"
    renamed = client.post(
        f"/api/ontology/types/{first}/rename",
        json={"to": old, "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    _rule(client, admin, type_slug=old, kind="field", key="memo", workspaces=[far])
    _rule(client, admin, type_slug=new, kind="field", key="note", workspaces=[far])
    assert "기밀값" not in _seen(client, manager, old, oid), "옮기기 전에는 가려진다"

    _move_now(client, admin, old, new, mapping={"memo": "note"})
    assert "기밀값" not in _seen(client, manager, new, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, new, oid)
    assert "properties.note" in keys and "snapshot.note" in keys, keys
    assert not {one for one in keys if one.endswith(".memo")}, keys
    assert "기밀값나" in _history(client, admin, new, oid), "값은 이력에 남아 있다"


def test_두_번_옮긴_객체의_기록은_가운데_타입에서_바꾼_키까지_거쳐_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """A → B 뒤 B 에서 키를 바꾸고(memo → memo2) B → C 로 옮긴다 — A 에서 적힌 기록과 B 에서
    키를 바꾸기 전에 적힌 기록 둘 다 C 의 키(memo2)로 읽어야 C 의 「칸」 규칙이 가린다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    first = _make_type(client, admin, label=f"평가_처음 {tag}", key_policy="optional")
    second = _make_type(client, admin, label=f"평가_둘째 {tag}", key_policy="optional")
    for slug in (first, second):
        _make_property(client, admin, slug, key="memo", label="메모", data_type="text")
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    third = _make_type(client, admin, label=f"평가 {tag}", key_policy="optional")
    _make_property(client, admin, third, key="memo2", label="메모", data_type="text")
    _rule(client, admin, type_slug=third, kind="field", key="memo2", workspaces=[far])
    oid = _secret_object(client, admin, first, "memo", manager.workspace, tag)
    _move_now(client, admin, first, second)
    # B 에서 한 번 더 고친다 — B 의 옛 키(memo)로 남는 기록.
    patched = client.patch(
        f"/api/objects/{second}/{oid}",
        json={"properties": {"memo": "기밀값다"}},
        headers=admin.headers,
    )
    assert patched.status_code == 200, patched.text
    _rename_key(client, admin, second, "memo", "memo2")

    _move_now(client, admin, second, third)
    assert "기밀값" not in _seen(client, manager, third, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, third, oid)
    assert "properties.memo2" in keys and "snapshot.memo2" in keys, keys
    assert not {one for one in keys if one.endswith(".memo")}, keys
    shown = _history(client, admin, third, oid)
    assert all(one in shown for one in ("기밀값가", "기밀값나", "기밀값다")), "값은 남아 있다"


def test_원_타입이_내놓은_slug_를_받은_타입이_먼저_옮겨_가도_그_키_변경을_섞지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """원 타입 A 가 slug 를 바꾼 뒤 다른 타입 B 가 그 slug 를 받아 키를 바꾸고(memo →
    memox) A 보다 먼저 같은 대상으로 옮겨 가면, B 의 단계가 A 의 옛 기록(그 slug 의 이름표)까지
    잡았다 — slug 를 쓴 동안의 앞이 열려 있었기 때문이다. 그래서 A 의 값이 정의에 없는 memox
    로 읽혀 대상의 「칸」 규칙(memo)을 비켜 허용 부서 밖 사람에게 열렸다(2026-12-19 최종
    확인). 이제 동안의 앞을 다른 타입이 그 slug 를 마지막으로 내놓은 때로 막는다(move.Trail
    과 같은 규칙)."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    first = f"aa{tag}"
    origin = _make_type(client, admin, slug=first, label=f"원 {tag}", key_policy="optional")
    _make_property(client, admin, origin, key="memo", label="메모", data_type="text")
    oid = _secret_object(client, admin, origin, "memo", manager.workspace, tag)
    moved_away = f"{first}x"
    renamed = client.post(
        f"/api/ontology/types/{first}/rename",
        json={"to": moved_away, "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    # 다른 타입이 그 slug 를 받아 키를 바꾸고 먼저 대상으로 옮겨 간다(memox 는 버린다).
    taker = _make_type(client, admin, slug=first, label=f"옛 {tag}", key_policy="optional")
    assert taker == first
    _make_property(client, admin, taker, key="memo", label="메모", data_type="text")
    _rename_key(client, admin, taker, "memo", "memox")
    target = _make_type(
        client, admin, slug=f"tg{tag}", label=f"대상 {tag}", key_policy="optional"
    )
    _make_property(client, admin, target, key="memo", label="메모", data_type="text")
    _move_now(client, admin, taker, target, mapping={"memox": None})
    for slug in (moved_away, target):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    assert "기밀값" not in _seen(client, manager, moved_away, oid), "옮기기 전에는 가려진다"
    _move_now(client, admin, moved_away, target)

    assert "기밀값" not in _seen(client, manager, target, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, target, oid)
    assert "properties.memo" in keys and "snapshot.memo" in keys, keys
    assert not {one for one in keys if one.endswith("memox")}, keys


def test_원_타입이_내놓은_slug_를_받은_타입이_먼저_옮겨_가도_그_칸_대응을_섞지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """같은 모양에서 받은 타입이 키를 바꾸지 않고 칸 대응(memo → zz)으로 먼저 옮겨 가면, 원
    타입의 옛 기록이 그 대응을 따라 zz 로 읽혀 대상의 「칸」 규칙(memo)을 비켰다 — 이번 묶음
    전부터 있던 길이고, slug 동안의 앞을 막는 같은 고침으로 닫힌다."""
    tag = _hex()
    far = _department(client, admin, f"먼부서{tag}")
    first = f"aa{tag}"
    origin = _make_type(client, admin, slug=first, label=f"원 {tag}", key_policy="optional")
    _make_property(client, admin, origin, key="memo", label="메모", data_type="text")
    oid = _secret_object(client, admin, origin, "memo", manager.workspace, tag)
    moved_away = f"{first}x"
    renamed = client.post(
        f"/api/ontology/types/{first}/rename",
        json={"to": moved_away, "apply": True},
        headers=admin.headers,
    )
    assert renamed.status_code == 200 and renamed.json()["applied"] is True, renamed.text
    taker = _make_type(client, admin, slug=first, label=f"옛 {tag}", key_policy="optional")
    _make_property(client, admin, taker, key="memo", label="메모", data_type="text")
    target = _make_type(
        client, admin, slug=f"tg{tag}", label=f"대상 {tag}", key_policy="optional"
    )
    _make_property(client, admin, target, key="memo", label="메모", data_type="text")
    _make_property(client, admin, target, key="zz", label="기타", data_type="text")
    _move_now(client, admin, taker, target, mapping={"memo": "zz"})
    for slug in (moved_away, target):
        _rule(client, admin, type_slug=slug, kind="field", key="memo", workspaces=[far])
    _move_now(client, admin, moved_away, target)

    assert "기밀값" not in _seen(client, manager, target, oid), "옮긴 뒤에도 가려진다"
    keys = _edited_keys(client, admin, target, oid)
    assert "properties.memo" in keys and "snapshot.memo" in keys, keys
    assert not {one for one in keys if one.endswith("zz")}, keys
