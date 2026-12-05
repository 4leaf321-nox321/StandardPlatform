"""지운 객체 되살리기 · 병합을 끝까지(ADR 0106).

**지운 것을 다시 찾을 수 있나, 되살리면 무엇이 돌아오고 무엇이 안 돌아오는지 말하나, 같은 것을
둘로 만들지 않나. 병합하면 진 쪽의 문서 · 연도 · 지켜보기 · 장표도 이긴 쪽으로 가나.**
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects.models import ObjectDocumentMention, ObjectWatch
from app.modules.ontology.models import ObjectType
from app.modules.slides.models import Slide, SlideTemplate
from tests.api.conftest import Signed, notifications_of
from tests.api.test_ontology import _make_object, _make_property, _make_type


def _delete(
    client: TestClient, who: Signed, type_slug: str, object_id: str, **params: Any
) -> None:
    response = client.delete(
        f"/api/objects/{type_slug}/{object_id}", params=params, headers=who.headers
    )
    assert response.status_code == 204, response.text


def _deleted(client: TestClient, who: Signed, type_slug: str, **params: Any) -> dict[str, Any]:
    response = client.get(
        f"/api/objects/{type_slug}/deleted", params=params, headers=who.headers
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _undelete(client: TestClient, who: Signed, type_slug: str, object_id: str) -> Any:
    return client.post(f"/api/objects/{type_slug}/{object_id}/undelete", headers=who.headers)


def _aliases(client: TestClient, who: Signed, type_slug: str, object_id: str) -> list[str]:
    got = client.get(f"/api/objects/{type_slug}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json()["object"]["aliases"])


def test_지운_객체는_목록에_서고_되살리면_값과_별칭이_돌아온다(
    client: TestClient, admin: Signed
) -> None:
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    bolt = _make_object(client, admin, part, key="P-1", label="볼트", properties={"weight": 3})
    put = client.put(
        f"/api/objects/{part}/{bolt['id']}/aliases",
        json={"aliases": ["육각 볼트", "BOLT-6"]},
        headers=admin.headers,
    )
    assert put.status_code == 200, put.text
    _delete(client, admin, part, bolt["id"])

    # 지운 것은 상세에서 사라지고, 「지운 객체」 목록에 선다 — 누가 · 어떻게 지웠나와 함께.
    assert (
        client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers).status_code
        == 404
    )
    page = _deleted(client, admin, part)
    assert page["total"] == 1
    item = page["items"][0]
    assert item["label"] == "볼트"
    assert item["how"] == "delete"
    assert item["deleted_by"]
    assert item["aliases"] == 2
    assert item["can_undelete"] is True and item["blocked"] is None
    # 글자로 거른다.
    assert _deleted(client, admin, part, q="없는말")["total"] == 0
    assert _deleted(client, admin, part, q="P-1")["total"] == 1

    done = _undelete(client, admin, part, bolt["id"])
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["aliases_restored"] == 2
    assert body["aliases_skipped"] == []
    assert body["notes"] == []
    got = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers)
    assert got.status_code == 200
    assert got.json()["object"]["properties"]["weight"] == 3
    assert sorted(_aliases(client, admin, part, bolt["id"])) == ["BOLT-6", "육각 볼트"]
    assert _deleted(client, admin, part)["total"] == 0
    # 이력에 「되살림」 이 선다.
    history = client.get(
        f"/api/objects/{part}/{bolt['id']}/history", headers=admin.headers
    ).json()
    assert history[0]["action"] == "object.undelete"


def test_그사이_다른_객체가_쓰게_된_별칭은_건너뛰고_말한다(
    client: TestClient, admin: Signed
) -> None:
    part = _make_type(client, admin, label="부품", key_policy="required")
    bolt = _make_object(client, admin, part, key="P-1", label="볼트")
    client.put(
        f"/api/objects/{part}/{bolt['id']}/aliases",
        json={"aliases": ["육각 볼트", "BOLT-6"]},
        headers=admin.headers,
    )
    _delete(client, admin, part, bolt["id"])
    nut = _make_object(client, admin, part, key="P-2", label="너트")
    client.put(
        f"/api/objects/{part}/{nut['id']}/aliases",
        json={"aliases": ["BOLT-6"]},
        headers=admin.headers,
    )
    done = _undelete(client, admin, part, bolt["id"])
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["aliases_restored"] == 1
    assert body["aliases_skipped"] == ["BOLT-6"]
    assert any("별칭 1개는 그사이 다른 객체가 쓰고" in one for one in body["notes"])
    assert _aliases(client, admin, part, bolt["id"]) == ["육각 볼트"]
    assert _aliases(client, admin, part, nut["id"]) == ["BOLT-6"]


def test_같은_식별자의_객체가_그사이_생겼으면_막고_그_객체를_알린다(
    client: TestClient, admin: Signed
) -> None:
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client, admin, part, key="serial", label="시리얼", data_type="text", unique=True
    )
    old = _make_object(client, admin, part, key="P-1", label="옛 볼트")
    _delete(client, admin, part, old["id"])
    new = _make_object(client, admin, part, key="P-1", label="새 볼트")
    blocked = _undelete(client, admin, part, old["id"])
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"].endswith("OBJECTS-0166")
    assert error["details"]["object_id"] == new["id"]
    assert "새 볼트" in error["message"]
    # 안 되살아났다.
    assert _deleted(client, admin, part)["total"] == 1

    # 유일 칸도 같다.
    first = _make_object(
        client, admin, part, key="S-1", label="일", properties={"serial": "X9"}
    )
    _delete(client, admin, part, first["id"])
    _make_object(client, admin, part, key="S-2", label="이", properties={"serial": "X9"})
    clash = _undelete(client, admin, part, first["id"])
    assert clash.status_code == 409
    assert clash.json()["error"]["details"]["what"] == "시리얼 X9"


def test_병합된_객체는_되살리지_않고_남은_객체를_말한다(
    client: TestClient, admin: Signed
) -> None:
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    acme = _make_object(client, admin, vendor, label="ACME")
    inc = _make_object(client, admin, vendor, label="ACME Inc.")
    merged = client.post(
        f"/api/objects/{vendor}/{acme['id']}/merge",
        json={"into": inc["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    item = _deleted(client, admin, vendor)["items"][0]
    assert item["how"] == "merge"
    assert item["merged_into"] == {"id": inc["id"], "label": "ACME Inc."}
    assert item["can_undelete"] is False
    assert "병합된 객체" in (item["blocked"] or "")
    refused = _undelete(client, admin, vendor, acme["id"])
    assert refused.status_code == 409
    assert refused.json()["error"]["code"].endswith("OBJECTS-0164")


def test_참조를_비우고_지운_객체는_비운_것이_안_돌아온다고_말한다(
    client: TestClient, admin: Signed
) -> None:
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    part = _make_type(client, admin, label="부품", key_policy="required")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    acme = _make_object(client, admin, vendor, label="ACME")
    bolt = _make_object(
        client, admin, part, key="P-1", label="볼트", properties={"vendor": acme["id"]}
    )
    _delete(client, admin, vendor, acme["id"], mode="detach")
    assert _deleted(client, admin, vendor)["items"][0]["how"] == "detach"
    done = _undelete(client, admin, vendor, acme["id"])
    assert done.status_code == 200, done.text
    assert any("비운 다른 객체의 칸" in one for one in done.json()["notes"])
    # 남의 칸은 말없이 고치지 않는다.
    got = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers).json()
    assert "vendor" not in got["object"]["properties"]


def test_되살리기는_고칠_수_있는_사람만_하고_목록이_그렇게_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    part = _make_type(client, admin, label="부품", key_policy="required")
    bolt = _make_object(client, admin, part, key="P-1", label="볼트")
    _delete(client, admin, part, bolt["id"])
    page = _deleted(client, member, part)
    if page["total"]:
        assert page["items"][0]["can_undelete"] is False
        assert page["items"][0]["blocked"]
    refused = _undelete(client, member, part, bolt["id"])
    assert refused.status_code in (403, 404)
    assert _deleted(client, admin, part)["total"] == 1


def test_병합하면_진_쪽의_문서_연도_지켜보기_장표가_이긴_쪽으로_간다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    model = _make_type(
        client, admin, label="모델", key_policy="optional", temporal_kind="yearly"
    )
    _make_property(client, admin, model, key="paper", label="백서", data_type="document")
    _make_property(client, admin, model, key="memo", label="메모", data_type="document")
    loser = _make_object(client, admin, model, label="N12")
    winner = _make_object(client, admin, model, label="N12 카메라")
    note = _make_object(client, admin, model, label="설명 노트")

    def write(object_id: str, key: str, body: str) -> None:
        response = client.put(
            f"/api/objects/{model}/{object_id}/documents/{key}",
            json={"body": body, "base_revision": 0},
            headers=admin.headers,
        )
        assert response.status_code == 200, response.text

    write(loser["id"], "paper", "진 쪽 백서")
    write(winner["id"], "paper", "이긴 쪽 백서")
    write(loser["id"], "memo", "진 쪽 메모")
    # 다른 객체의 문서가 진 쪽을 언급한다.
    write(note["id"], "paper", f"[N12](/o/{model}/{loser['id']}) 참고")
    for object_id, years in ((loser["id"], [2024, 2026]), (winner["id"], [2025, 2026])):
        put = client.put(
            f"/api/objects/{model}/{object_id}/years", json=years, headers=admin.headers
        )
        assert put.status_code == 200, put.text
    watched = client.put(
        f"/api/objects/{model}/{loser['id']}/watch", json={"on": True}, headers=member.headers
    )
    assert watched.status_code == 200, watched.text
    template = SlideTemplate(
        name=f"병합 시험 {uuid.uuid4().hex[:6]}",
        subject_type_id=db.scalar(select(ObjectType.id).where(ObjectType.slug == model)),
        rows=1,
        cols=1,
        areas=[],
    )
    db.add(template)
    db.flush()
    slide = Slide(
        template_id=template.id,
        subject_id=uuid.UUID(loser["id"]),
        title="N12 검토",
        content={"a": {"text": "", "picks": [loser["id"], note["id"]]}},
        author_name="시험",
    )
    db.add(slide)
    db.commit()

    merged = client.post(
        f"/api/objects/{model}/{loser['id']}/merge",
        json={"into": winner["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    def body_of(key: str) -> str:
        got = client.get(
            f"/api/objects/{model}/{winner['id']}/documents/{key}", headers=admin.headers
        )
        assert got.status_code == 200, got.text
        text: str = got.json()["body"]
        return text

    # 둘 다 있으면 이긴 쪽 뒤에 붙고, 이긴 쪽에 없으면 그대로 온다.
    assert body_of("paper") == "이긴 쪽 백서\n\n---\n\n진 쪽 백서"
    assert body_of("memo") == "진 쪽 메모"
    revisions = client.get(
        f"/api/objects/{model}/{winner['id']}/documents/paper/revisions", headers=admin.headers
    ).json()
    assert revisions[0]["note"] == "병합한 객체의 본문을 뒤에 붙임"
    # 언급은 이긴 쪽으로.
    db.expire_all()
    targets = set(
        db.scalars(
            select(ObjectDocumentMention.target_id).where(
                ObjectDocumentMention.object_id == uuid.UUID(note["id"])
            )
        )
    )
    assert targets == {uuid.UUID(winner["id"])}
    # 연도는 합집합.
    years = client.get(
        f"/api/objects/{model}/{winner['id']}/years", headers=admin.headers
    ).json()
    assert years == [2024, 2025, 2026]
    # 지켜보던 사람은 이긴 쪽을 지켜본다.
    assert (
        db.scalar(
            select(ObjectWatch.id).where(
                ObjectWatch.object_id == uuid.UUID(winner["id"]),
                ObjectWatch.user_id
                == db.scalar(select(User.id).where(User.email == member.email)),
            )
        )
        is not None
    )
    # 장표의 주제 · 고른 기록도.
    db.refresh(slide)
    assert slide.subject_id == uuid.UUID(winner["id"])
    assert slide.content["a"]["picks"] == [winner["id"], note["id"]]


def test_되살리면_지켜보던_사람에게_알린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    part = _make_type(client, admin, label="부품")
    bolt = _make_object(client, admin, part, label="볼트")
    watched = client.put(
        f"/api/objects/{part}/{bolt['id']}/watch", json={"on": True}, headers=manager.headers
    )
    assert watched.status_code == 200, watched.text
    _delete(client, admin, part, bolt["id"])
    before = len(notifications_of(client, manager, "object.changed"))
    assert _undelete(client, admin, part, bolt["id"]).status_code == 200
    after = notifications_of(client, manager, "object.changed")
    assert len(after) == before + 1
    assert after[0]["title"] == "볼트 — 삭제했던 객체를 되살렸습니다"
    assert after[0]["link"] == f"/o/{part}/{bolt['id']}"


def test_지운_객체의_주소는_없다_대신_지웠다는_것과_되살릴_수_있나를_말한다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    """문서 속 링크 · 알림이 지운 객체를 가리킬 때 「없다」 로 읽으면 같은 것을 새로 만든다
    (OBJECTS-0167). 병합된 것은 지금처럼 이긴 쪽으로 보낸다(OBJECTS-0054)."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    bolt = _make_object(client, admin, part, key="P-1", label="볼트")
    _delete(client, admin, part, bolt["id"])

    got = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers)
    assert got.status_code == 404, got.text
    error = got.json()["error"]
    assert error["code"].endswith("OBJECTS-0167")
    assert error["details"]["label"] == "볼트"
    assert error["details"]["deleted_at"]
    assert error["details"]["can_undelete"] is True
    assert error["details"]["blocked"] is None

    # 고칠 수 없는 사람에게는 「되살릴 수 없다」 와 그 까닭.
    seen = client.get(f"/api/objects/{part}/{bolt['id']}", headers=member.headers)
    assert seen.status_code == 404
    if seen.json()["error"]["code"].endswith("OBJECTS-0167"):
        assert seen.json()["error"]["details"]["can_undelete"] is False
        assert seen.json()["error"]["details"]["blocked"]

    # 병합된 것은 이긴 쪽을 말한다 — 지웠다고만 하지 않는다.
    vendor = _make_type(client, admin, label="공급사", key_policy="optional")
    acme = _make_object(client, admin, vendor, label="ACME")
    inc = _make_object(client, admin, vendor, label="ACME Inc.")
    merged = client.post(
        f"/api/objects/{vendor}/{acme['id']}/merge",
        json={"into": inc["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text
    old = client.get(f"/api/objects/{vendor}/{acme['id']}", headers=admin.headers)
    assert old.json()["error"]["code"].endswith("OBJECTS-0054")

    # 없는 id 는 지금처럼 「찾을 수 없습니다」.
    none = client.get(f"/api/objects/{part}/{uuid.uuid4()}", headers=admin.headers)
    assert none.json()["error"]["code"].endswith("OBJECTS-0011")


def test_값을_잠근_사이_다른_부서로_옮겨졌으면_되살리지_않는다(
    client: TestClient, admin: Signed, monkeypatch: Any
) -> None:
    """잠근 값은 그 타입 · 그 부서의 것이다 — 그사이 옮겨졌으면 그 정의 · 부서로 검사하지
    않은 채 되살리게 된다(2026-12-06 검토). 함께 든 옮기기를 값 잠금 직후에 흉내 낸다."""
    from sqlalchemy import update as sql_update

    from app.database import SessionLocal
    from app.modules.objects import keylock
    from app.modules.objects.models import ObjectInstance

    part = _make_type(client, admin, label="부품", key_policy="required")
    bolt = _make_object(client, admin, part, key="P-1", label="볼트")
    _delete(client, admin, part, bolt["id"])
    real = keylock.hold_values

    def moved_meanwhile(*args: Any, **kwargs: Any) -> None:
        real(*args, **kwargs)
        with SessionLocal() as other:
            other.execute(
                sql_update(ObjectInstance)
                .where(ObjectInstance.id == uuid.UUID(bolt["id"]))
                .values(owner_workspace_id=None)
            )
            other.commit()

    monkeypatch.setattr(keylock, "hold_values", moved_meanwhile)
    refused = _undelete(client, admin, part, bolt["id"])
    assert refused.status_code == 404, refused.text
    assert "옮겨졌습니다" in refused.json()["error"]["message"]
