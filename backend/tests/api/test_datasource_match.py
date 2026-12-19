"""데이터 소스가 **처음 만나는 행을 어느 객체에 붙이나** — 다시 찾기(2026-12-19 점검 D2 · D4).

- **D2** — 바깥 식별자로 못 찾은 행은 **우리 식별자로 먼저** 찾고, 이름 · 별칭은 그다음이다.
  행에 식별자가 있으면 이름으로는 **식별자가 빈 객체만** 찾는다. 예전에는 이름을 먼저 봐서,
  엑셀 일괄 입력으로 미리 채운 부품 타입(식별자 = 품번, 「BRACKET」 이 여러 품번에 겹친다)에
  ERP 를 연결하면 식별자가 정확히 맞는 행이 「…개에 맞습니다 — 바깥 식별자가 없어 고를 수
  없습니다」 로 동기화 전체를 매번 막았고, 같은 이름이 하나뿐이면 다른 품번 객체에 붙어 그
  식별자와 값을 덮었다.
- **D4** — 다시 찾기는 **이번에 온 행의 것만** 읽는다. 예전에는 차례마다 이 소스의 외부
  식별자 · 타입의 살아 있는 객체 전부의 이름 · 사람 별칭 전부를 읽어 사전을 만들었다 — 받은
  행이 0건이어도. 부품 200만 건 타입이면 바뀐 것이 몇 건뿐인 매시간 차례마다 수십 초 · 수백
  MB 였다. 이름은 비교키 색인(`ix_objects_type_label_norm`)으로 찾는다 — 저장된 이름이 정리되지
  않은 모양이어도 예전처럼 맞는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.modules.datasources import services
from app.modules.datasources.models import DataSource
from app.modules.objects.models import ObjectAlias
from app.modules.ontology.models import ObjectType
from app.shared.text import compare_key
from tests.api.conftest import Signed
from tests.api.test_datasources import (  # noqa: F401 — plm 은 픽스처
    FakeOData,
    _by_key,
    _source,
    _sync,
    _vendor_type,
    plm,
)
from tests.api.test_ontology import _make_object


def _row(no: str, name: str, rating: int = 1) -> dict[str, Any]:
    return {"VendorNo": no, "Name": name, "Short": "", "CountryCd": "KR", "Rating": rating}


def _said(done: dict[str, Any]) -> str:
    return " ".join(str(one) for one in done["errors"])


# --- D2: 우리 식별자로 먼저 ------------------------------------------------------------


def test_식별자가_맞으면_같은_이름이_여럿이어도_그_객체를_고친다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """엑셀로 먼저 채운 품번 P-0003 · P-0007 이 둘 다 「BRACKET」 이다. 예전에는 P-0003 행이
    이름으로 둘에 맞아 오류 행이 되고, 소스는 아무것도 반영하지 못한 채 매번 실패했다."""
    vendor = _vendor_type(client, admin)
    first = _make_object(client, admin, vendor, key="P-0003", label="BRACKET")
    second = _make_object(client, admin, vendor, key="P-0007", label="BRACKET")
    plm.rows = [_row("P-0003", "BRACKET", 3), _row("P-0007", "BRACKET", 7)]
    source = _source(client, admin, vendor)

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is True, done
    assert done["counts"]["create"] == 0 and done["counts"]["update"] == 2, done["counts"]
    after = _by_key(client, admin, vendor)
    assert after["P-0003"]["id"] == first["id"] and after["P-0007"]["id"] == second["id"]
    assert after["P-0003"]["external_ids"] == {source["slug"]: "P-0003"}
    assert after["P-0007"]["external_ids"] == {source["slug"]: "P-0007"}
    assert after["P-0007"]["properties"]["rating"] == 7


def test_이름이_하나만_맞아도_식별자가_다른_객체는_덮지_않는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """같은 이름이 P-0007 하나뿐일 때 새 품번 P-9001 「BRACKET」 이 오면 — 예전에는 P-0007 에
    붙어 그 식별자가 P-9001 로 바뀌고 값이 덮였다(옛 식별자는 별칭으로만 남았다)."""
    vendor = _vendor_type(client, admin)
    other = _make_object(
        client, admin, vendor, key="P-0007", label="BRACKET", properties={"rating": 7}
    )
    plm.rows = [_row("P-9001", "BRACKET", 1)]
    source = _source(client, admin, vendor)

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is True, done
    assert done["counts"]["create"] == 1 and done["counts"]["update"] == 0, done["counts"]
    after = _by_key(client, admin, vendor)
    assert after["P-0007"]["id"] == other["id"]
    assert after["P-0007"]["properties"]["rating"] == 7
    assert not after["P-0007"]["external_ids"]
    assert after["P-9001"]["id"] != other["id"]
    assert after["P-9001"]["external_ids"] == {source["slug"]: "P-9001"}


def test_식별자가_빈_같은_이름이_여럿이면_까닭을_말하고_식별자를_입력하면_그것에_이어진다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """정말 고를 수 없는 것은 식별자가 빈 「BRACKET」 이 둘일 때뿐이다 — 오류 행의 말이 그
    까닭과 할 일을 말한다(예전에는 식별자가 있는데도 「바깥 식별자가 없어」 라고 했다). 하나에
    그 식별자를 입력하면 다음 동기화가 그 객체를 고친다 — 예전에는 그래도 이름이 둘에 맞아
    같은 오류가 되풀이됐다."""
    vendor = _vendor_type(client, admin)
    first = _make_object(client, admin, vendor, label="BRACKET")
    second = _make_object(client, admin, vendor, label="BRACKET")
    plm.rows = [_row("P-0003", "BRACKET", 3)]
    source = _source(client, admin, vendor)

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is False and done["counts"]["error"] == 1, done
    said = _said(done)
    assert "P-0003" in said and "2개" in said and "식별자가 빈" in said, said
    assert "바깥 식별자가 없어" not in said, said

    keyed = client.patch(
        f"/api/objects/{vendor}/{first['id']}", json={"key": "P-0003"}, headers=admin.headers
    )
    assert keyed.status_code == 200, keyed.text
    again = _sync(client, admin, source["slug"], apply=True).json()
    assert again["applied"] is True, again
    after = _by_key(client, admin, vendor)
    assert after["P-0003"]["id"] == first["id"]
    assert after["P-0003"]["external_ids"] == {source["slug"]: "P-0003"}
    untouched = client.get(f"/api/objects/{vendor}/{second['id']}", headers=admin.headers)
    assert untouched.json()["object"]["key"] is None


def test_식별자를_안_받는_소스는_이름으로_사람이_만든_객체를_채운다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """행에 식별자가 없으면 이름 · 별칭으로 찾는 것은 그대로다 — 바꿀 식별자가 없다(좁히는 것은
    행에 식별자가 있을 때만이다)."""
    vendor = _vendor_type(client, admin)
    ours = _make_object(client, admin, vendor, key="X-1", label="Altair Engineering")
    plm.rows = [_row("V-002", "Altair Engineering", 80)]
    source = _source(
        client,
        admin,
        vendor,
        mapping={
            "external_key": "VendorNo",
            "columns": [
                {"source": "Name", "target": "label"},
                {"source": "Rating", "target": "properties.rating"},
            ],
        },
    )
    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is True, done
    assert done["counts"]["create"] == 0 and done["counts"]["update"] == 1, done["counts"]
    got = client.get(f"/api/objects/{vendor}/{ours['id']}", headers=admin.headers).json()
    assert got["object"]["key"] == "X-1" and got["object"]["properties"]["rating"] == 80
    assert got["object"]["external_ids"] == {source["slug"]: "V-002"}


#: 식별자 열 없이 이름으로 찾는 대응 — 행에 식별자가 없으면 식별자가 있는 객체도 이름 후보다.
_BY_NAME = {
    "external_key": "VendorNo",
    "columns": [
        {"source": "Name", "target": "label"},
        {"source": "Rating", "target": "properties.rating"},
    ],
}


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        ("포스코\uff08주\uff09", "포스코(주)"),  # 전각 괄호
        ("BRACKET  M6", "BRACKET M6"),  # 겹친 공백
        ("\uff21\uff2e\uff33\uff39\uff33 Korea", "ANSYS Korea"),  # 전각 글자
        ("Hexagon", "HEXAGON"),  # 대소문자만
        ("포스코\u321c", "포스코(주)"),  # 호환 글자(괄호 친 「주」 한 글자)
        ("BRACKET\n", "BRACKET"),  # 끝의 줄바꿈 — API 는 이름의 앞뒤를 자르지 않고 저장한다
        # 웹 · 엑셀에서 붙여 넣은 NBSP(U+00A0) — DB 의 공백(`\s`)은 NBSP 를 모른다.
        ("BRACKET\u00a0\u00a0M6\u00a0", "BRACKET M6"),
        ("\u00a0포스코 \u00a0(주)", "포스코 (주)"),
        ("\u0130zmir D\u00f6k\u00fcm", "\u0130zmir D\u00f6k\u00fcm"),  # 점 있는 대문자 I
        ("ANSYS Korea", "\uff21\uff2e\uff33\uff39\uff33  korea"),  # 받은 쪽이 정리 안 됨
        # 낱말 끝 시그마 — DB 의 `lower` 는 Σ 를 늘 σ 로, 파이썬은 낱말 끝이면 ς 로 낮춘다.
        ("\u039f\u0394\u039f\u03a3 Korea", "\u03bf\u03b4\u03bf\u03c2 KOREA"),
        ("\u03bf\u03b4\u03bf\u03c2 Korea", "\u039f\u0394\u039f\u03a3 KOREA"),
    ],
)
def test_저장된_이름이_정리되지_않은_모양이어도_비교키가_같으면_그_객체를_채운다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    stored: str,
    sent: str,
) -> None:
    """사람 · API 가 넣은 이름은 받은 그대로 저장돼 전각 괄호 · 겹친 공백 · 호환 글자 · 붙여
    넣은 NBSP 가 흔하다. 이름 후보를 대소문자만 무시하는 색인(`lower(label)`)으로 좁혔을 때는
    그런 이름을 못 찾아, 받은 「포스코(주)」 가 저장된 전각 괄호의 이름 옆에 같은 이름의 객체를
    말없이 하나 더 만들었다. 공백을 DB 에서 정리하면 NBSP 를 공백으로 못 본다. 받은 이름의
    모양을 파이썬으로만 만들면 점 있는 대문자 I 처럼 DB 의 `lower` 와 파이썬의 소문자가 다른
    글자에서 **똑같은 이름도** 못 찾는다."""
    assert compare_key(stored) == compare_key(sent)
    vendor = _vendor_type(client, admin)
    ours = _make_object(client, admin, vendor, label=stored)
    plm.rows = [_row("V-9", sent, 5)]
    source = _source(client, admin, vendor, mapping=_BY_NAME)

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is True, done
    assert done["counts"]["create"] == 0 and done["counts"]["update"] == 1, done["counts"]
    listed = client.get(f"/api/objects/{vendor}?limit=50", headers=admin.headers).json()
    assert [one["id"] for one in listed["items"]] == [ours["id"]]


@pytest.mark.parametrize(
    ("first", "second", "sent"),
    [
        ("BRACKET  M6", "bracket m6", "BRACKET M6"),
        ("포스코\u321c", "포스코(주)", "포스코(주)"),
    ],
)
def test_정리되지_않은_같은_이름도_후보로_세어_식별자가_빈_객체가_둘이면_고르지_않는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    first: str,
    second: str,
    sent: str,
) -> None:
    """후보를 덜 찾으면 모호함도 못 본다 — 겹친 공백의 「BRACKET  M6」 · 호환 글자의
    「포스코㈜」 를 놓치고 글자가 같은 하나만 찾아, 정할 수 없는 행을 말없이 그것에
    연결했다."""
    vendor = _vendor_type(client, admin)
    _make_object(client, admin, vendor, label=first)
    _make_object(client, admin, vendor, label=second)
    plm.rows = [_row("P-0003", sent, 3)]
    source = _source(client, admin, vendor)

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is False and done["counts"]["error"] == 1, done
    said = _said(done)
    assert "P-0003" in said and "2개" in said and "식별자가 빈" in said, said


def test_이름에_NUL_이_든_행은_그_행의_오류로_말하고_동기화를_멈추지_않는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """다시 찾기가 받은 이름을 DB 에 묻는다 — NUL 이 든 이름 하나가 그 질의를 통째로 거절당하면
    「동기화가 도중에 멈췄습니다 — DataError」 만 남고 어느 행인지 없다(예전에도 그 이름이 실행
    기록에 실리며 같은 말로 멈췄다). 칸 대응이 그 행을 오류로 돌린다 — 계획에서 행 번호와 열
    이름이 보이고, 오류가 있으니 적용하지 않는다."""
    vendor = _vendor_type(client, admin)
    plm.rows = [_row("V-1", "Al\x00pha"), _row("V-2", "Beta")]
    source = _source(client, admin, vendor, mapping=_BY_NAME)

    for apply in (False, True):
        done = _sync(client, admin, source["slug"], apply=apply).json()
        said = _said(done)
        assert "도중에 멈췄습니다" not in said, said
        lines = [str(one) for one in done["errors"] if "NUL" in str(one)]
        assert len(lines) == 1 and lines[0].startswith("1행"), done["errors"]
        assert done["applied"] is False, done


# --- D4: 이번에 온 행의 것만 읽는다 ---------------------------------------------


def _loaded(db: Session, vendor: str, slug: str) -> tuple[ObjectType, DataSource]:
    """`_match` 에 넘길 타입 · 소스 — 칸을 미리 읽어 둔다(지켜보는 동안 다시 읽지 않게)."""
    object_type = db.scalar(select(ObjectType).where(ObjectType.slug == vendor))
    saved = db.scalar(select(DataSource).where(DataSource.slug == slug))
    assert object_type is not None and saved is not None
    _ = (object_type.id, object_type.key_policy, object_type.key_scope)
    _ = (saved.slug, saved.workspace_id)
    return object_type, saved


@contextmanager
def _rows_read(db: Session) -> Iterator[list[int]]:
    """이 안에서 DB 에 보낸 문장마다 돌려받은 행 수."""
    read: list[int] = []

    def tally(_conn: Any, cursor: Any, *_rest: Any) -> None:
        read.append(max(cursor.rowcount or 0, 0))

    engine = db.get_bind()
    event.listen(engine, "after_cursor_execute", tally)
    try:
        yield read
    finally:
        event.remove(engine, "after_cursor_execute", tally)


def test_받은_행이_없으면_다시_찾기가_DB_를_읽지_않는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    db: Session,
) -> None:
    """바뀐 것이 없는 증분 차례 — 예전에는 그래도 질의 셋이 타입 전체를 읽었다."""
    vendor = _vendor_type(client, admin)
    source = _source(client, admin, vendor)
    assert _sync(client, admin, source["slug"], apply=True).json()["applied"] is True
    object_type, saved = _loaded(db, vendor, source["slug"])

    with _rows_read(db) as read:
        empty = services._match(db, object_type, saved, [])
        broken = services._match(
            db, object_type, saved, [services.Mapped(external_id="", error="비었습니다")]
        )
    assert read == []
    assert empty.by_external == {} and broken.by_external == {}


def test_다시_찾기는_이번에_온_행의_것만_읽는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    db: Session,
) -> None:
    """이 소스와 연결된 30건 · 사람이 만든 6건이 있는 타입에 두 행이 온다 — 하나는 바깥
    식별자로, 하나는 이름으로 찾는다. 예전에는 외부 식별자 30줄 · 이름 36줄을 다 읽었다."""
    vendor = _vendor_type(client, admin)
    plm.rows = [_row(f"V-{n:03}", f"공급사 {n}", n) for n in range(1, 31)]
    source = _source(client, admin, vendor)
    assert _sync(client, admin, source["slug"], apply=True).json()["counts"]["create"] == 30
    for n in range(5):
        _make_object(client, admin, vendor, label=f"사람이 만든 것 {n}")
    hexagon = _make_object(client, admin, vendor, label="Hexagon")
    linked = _by_key(client, admin, vendor)["V-002"]
    object_type, saved = _loaded(db, vendor, source["slug"])

    mapped = [
        services.Mapped(external_id="V-002", row={"key": "V-002", "label": "공급사 2"}),
        services.Mapped(external_id="V-100", row={"key": "V-100", "label": "HEXAGON"}),
    ]
    with _rows_read(db) as read:
        known = services._match(db, object_type, saved, mapped)
    assert mapped[0].row["id"] == linked["id"]
    assert mapped[1].row["id"] == hexagon["id"]
    assert set(known.by_external) == {"v-002"}
    assert sum(read) <= 4, read


def test_바깥_식별자가_바뀐_증분_행은_옛_외부_식별자를_갈아_끼운다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    db: Session,
) -> None:
    """다시 찾기가 온 행의 것만 읽어도, 우리 식별자로 다시 찾은 객체가 쥔 이 소스의 옛 외부
    식별자는 적용이 그 객체의 것을 읽어 갈아 끼운다 — 옛 것이 남으면 그 객체가 이 소스의 두
    항목을 쥔 「합친 객체」 로 읽힌다. 옛 행이 이번 차례에 안 와도(증분) 같다."""
    vendor = _vendor_type(client, admin)
    for one in plm.rows:
        one["ExtId"] = f"E-{one['VendorNo']}"
    mapping = {
        "external_key": "ExtId",
        "columns": [
            {"source": "VendorNo", "target": "key"},
            {"source": "Name", "target": "label"},
        ],
    }
    source = _source(client, admin, vendor, mapping=mapping)
    assert _sync(client, admin, source["slug"], apply=True).json()["applied"] is True
    target = _by_key(client, admin, vendor)["V-001"]

    plm.rows = [{**plm.rows[0], "ExtId": "E-NEW-001"}]  # 바뀐 한 행만 온다
    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is True and done["counts"]["create"] == 0, done
    db.expire_all()
    held = db.scalars(
        select(ObjectAlias.value).where(
            ObjectAlias.object_id == uuid.UUID(target["id"]),
            ObjectAlias.kind == f"source:{source['slug']}",
        )
    ).all()
    assert held == ["E-NEW-001"]
