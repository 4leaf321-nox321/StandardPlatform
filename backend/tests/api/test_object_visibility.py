"""남의 부서 객체가 **새지 않는다** — 목록 · 상세가 숨기는 것을 다른 자리도 숨기나.

이 틀의 규칙은 「없는 것과 안 보이는 것을 같은 말로」 다. 목록 · 상세 · 관련 객체는 지키는데,
그 옆 자리(이력 · 묶음 막대 · 트리 수 · 파일 가져오기 · 알림 · 변경 이력)가 저장된 이름이나
가시성 없는 수를 그대로 내보내고 있었다(2026-10-08 점검). 자리마다 하나씩 붙잡는다.

    내 부서(workspace) — admin · manager · member 가 함께 있다
    다른 부서(other)    — 시스템 관리자(admin)만 그 안의 객체를 본다

**조회를 부서로 좁힌 설치(`VIEW_SCOPE=department`)의 이야기다.** 기본은 누구나 전부 본다
(ADR 0034) — 그때는 가릴 것이 없다. 이 파일의 시험은 모두 좁힌 설치에서 돈다.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.modules.objects.models import ObjectInstance
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed, notifications_of
from tests.api.finders import ELSEWHERE, FINDERS, NOT_OBJECTS, Finder, build_world
from tests.api.test_ontology import (
    _link,
    _make_object,
    _make_property,
    _make_relation,
    _make_type,
    _tree,
    _tree_type,
)
from tests.api.test_watches import _watch

pytestmark = pytest.mark.usefixtures("department_scope")

HIDDEN = "(볼 수 없는 객체)"
#: 찾기 길을 가르는 기준 — 찾는 인자 · 찾기인 이름(`_finder_routes`).
FINDER_PARAMS = {"q", "name", "query", "meaning"}
FINDER_PATH = re.compile(r"resolve|search|similar|candidates")


def _other(db: Session) -> Workspace:
    """내가 속하지 않은 부서 — 그 안의 객체는 시스템 관리자만 본다."""
    row = Workspace(slug=f"o-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(row)
    db.commit()
    return row


def _hidden(
    client: TestClient, admin: Signed, slug: str, other: Workspace, **kw: Any
) -> dict[str, Any]:
    return _make_object(client, admin, slug, workspace_slug=other.slug, **kw)


def _labels(client: TestClient, who: Signed, slug: str, **params: Any) -> list[str]:
    got = client.get(f"/api/objects/{slug}", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return sorted(one["label"] for one in got.json()["items"])


def _buckets(client: TestClient, who: Signed, slug: str, group_by: str) -> list[str]:
    got = client.get(
        f"/api/objects/{slug}/summary", params={"group_by": group_by}, headers=who.headers
    )
    assert got.status_code == 200, got.text
    return [one["label"] for one in got.json()["buckets"]]


# --- 이력 ---------------------------------------------------------------------


def test_이력의_관계_기록은_못_보는_끝의_이름을_가린다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """기록은 맺을 때의 양 끝 이름을 박아 둔다 — 「관련 객체」 는 숨기는 줄인데 이력은 그
    이름을 그대로 보였다."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    kind = _make_relation(client, admin, "uses", label="씀")
    mine = _make_object(client, admin, part, label="내 부품")
    secret = _hidden(client, admin, part, other, label="비밀 부품")
    assert _link(client, admin, part, mine["id"], kind, secret["id"]).status_code == 201

    def others(who: Signed) -> list[str]:
        got = client.get(f"/api/objects/{part}/{mine['id']}/history", headers=who.headers)
        assert got.status_code == 200, got.text
        return [
            one["relation"]["other_label"] for one in got.json() if one["kind"] == "relation"
        ]

    assert others(admin) == ["비밀 부품"]
    assert others(member) == [HIDDEN]


# --- 이어진 것 너머 — 조건 · 묶음 ---------------------------------------------------


def test_관계_걸음으로_묶거나_걸러도_못_보는_객체는_안_나온다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """`group_by=in.<관계>` 로 묶으면 남의 부서 객체 이름이 막대로 섰다 — 들어오는 참조
    걸음에만 가시성이 걸려 있었다."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    kind = _make_relation(
        client,
        admin,
        "supplies",
        label="공급",
        inverse_label="공급받음",
        src_type_slugs=[part],
        dst_type_slugs=[part],
    )
    mine = _make_object(client, admin, part, label="내 부품")
    secret = _hidden(client, admin, part, other, label="비밀 공급처")
    assert _link(client, admin, part, secret["id"], kind, mine["id"]).status_code == 201

    assert "비밀 공급처" in _buckets(client, admin, part, f"in.{kind}")
    assert "비밀 공급처" not in _buckets(client, member, part, f"in.{kind}")
    # 이어진 것이 못 보는 것뿐이면 「이어져 있음」 에도 안 걸린다 — 있다는 사실도 샌다.
    assert _labels(client, admin, part, **{f"f.in.{kind}.notempty": ""}) == ["내 부품"]
    assert _labels(client, member, part, **{f"f.in.{kind}.notempty": ""}) == []
    assert _labels(client, member, part, **{f"f.in.{kind}.eq": secret["id"]}) == []
    assert _labels(client, member, part, **{f"f.in.{kind}.label.eq": "비밀 공급처"}) == []


def test_참조_칸이_못_보는_객체를_가리키면_이름을_가린다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """가리킨 뒤에 상대가 다른 부서로 갔을 수 있다 — 칸의 이름표 · 묶음 막대 · 참조 너머의
    조건이 그 이름과 값을 보였다."""
    other = _other(db)
    company = _make_type(client, admin, label="기업")
    _make_property(client, admin, company, key="country", label="국가", data_type="text")
    tool = _make_type(client, admin, label="툴")
    _make_property(
        client,
        admin,
        tool,
        key="maker",
        label="만든 곳",
        data_type="object_ref",
        ref_type_slug=company,
    )
    secret = _hidden(
        client, admin, company, other, label="비밀사", properties={"country": "US"}
    )
    made = _make_object(client, admin, tool, label="툴1", properties={"maker": secret["id"]})

    profile = client.get(f"/api/objects/{tool}/{made['id']}", headers=member.headers).json()
    assert profile["object"]["ref_labels"][secret["id"]] == HIDDEN
    seen = client.get(f"/api/objects/{tool}/{made['id']}", headers=admin.headers).json()
    assert seen["object"]["ref_labels"][secret["id"]] == "비밀사"

    assert "비밀사" not in _buckets(client, member, tool, "properties.maker")
    assert HIDDEN in _buckets(client, member, tool, "properties.maker")
    assert "비밀사" not in _buckets(client, member, tool, "ref.maker.label")
    assert "비밀사" in _buckets(client, admin, tool, "ref.maker.label")
    # 못 보는 객체의 값을 조건으로 떠볼 수 없다.
    assert _labels(client, admin, tool, **{"f.ref.maker.country.eq": "US"}) == ["툴1"]
    assert _labels(client, member, tool, **{"f.ref.maker.country.eq": "US"}) == []


# --- 트리 ---------------------------------------------------------------------


def test_트리의_수는_보이는_것만_센다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """「자식 2」 를 눌러 하나만 열리고, 「어디에도 안 걸린 것 2」 를 눌러 하나만 나오면 — 그
    차이가 남의 부서에 무엇이 있는지 말한다."""
    other = _other(db)
    part, kind = _tree_type(client, admin)
    top = _make_object(client, admin, part, label="구동부")
    motor = _make_object(client, admin, part, label="모터")
    secret = _hidden(client, admin, part, other, label="비밀 모터")
    _link(client, admin, part, motor["id"], kind, top["id"])
    _link(client, admin, part, secret["id"], kind, top["id"])
    _make_object(client, admin, part, label="내 외톨이")
    _hidden(client, admin, part, other, label="비밀 외톨이")

    mine = _tree(client, member, part)
    assert [one["label"] for one in mine["nodes"]] == ["구동부"]
    assert mine["nodes"][0]["child_count"] == 1
    assert mine["orphan_count"] == 1
    assert _tree(client, member, part, parent=top["id"])["nodes"][0]["label"] == "모터"

    everything = _tree(client, admin, part)
    assert everything["nodes"][0]["child_count"] == 2
    assert everything["orphan_count"] == 2


# --- 파일 가져오기의 참조 풀이 · 저장의 참조 검사 ---------------------------------------


def _vendor_world(client: TestClient, admin: Signed) -> tuple[str, str]:
    vendor = _make_type(client, admin, label="공급사")
    part = _make_type(client, admin, label="부품")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    return vendor, part


def test_파일의_참조는_못_보는_객체의_별칭에_가려지지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """별칭이 이름보다 먼저 맞는다 — 남의 부서 객체의 별칭 「ACME」 가 보이는 「ACME」 를
    가리고, 그 뒤 「찾을 수 없습니다: <id>」 로 못 보는 객체의 id 가 샜다."""
    other = _other(db)
    vendor, part = _vendor_world(client, admin)
    visible = _make_object(client, admin, vendor, label="ACME")
    secret = _hidden(client, admin, vendor, other, label="비밀사")
    named = client.put(
        f"/api/objects/{vendor}/{secret['id']}/aliases",
        json={"aliases": ["ACME"]},
        headers=admin.headers,
    )
    assert named.status_code == 200, named.text

    body = {"rows": [{"label": "볼트", "vendor": "ACME"}], "workspace_slug": manager.workspace}
    plan = client.post(f"/api/objects/{part}/import-rows", json=body, headers=manager.headers)
    assert plan.status_code == 200, plan.text
    assert plan.json()["counts"]["error"] == 0, plan.json()
    assert secret["id"] not in json.dumps(plan.json())

    applied = client.post(
        f"/api/objects/{part}/import-rows",
        json={**body, "apply": True},
        headers=manager.headers,
    ).json()
    assert applied["applied"] is True, applied
    made = applied["rows"][0]["object_id"]
    got = client.get(f"/api/objects/{part}/{made}", headers=manager.headers).json()
    assert got["object"]["properties"]["vendor"] == visible["id"]


def test_id_만_알아도_못_보는_객체를_칸에_넣지_못한다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """파일 가져오기 · 관계 잇기는 보이는 것만 찾는데, 만들기 · 고치기는 id 가 있기만 하면
    받았다 — 그리고 상세의 이름표가 그 이름을 보였다."""
    other = _other(db)
    vendor, part = _vendor_world(client, admin)
    secret = _hidden(client, admin, vendor, other, label="비밀사")

    denied = client.post(
        f"/api/objects/{part}",
        json={
            "label": "볼트",
            "workspace_slug": manager.workspace,
            "properties": {"vendor": secret["id"]},
        },
        headers=manager.headers,
    )
    assert denied.status_code == 422, denied.text
    assert "찾을 수 없습니다" in denied.json()["error"]["message"]

    mine = _make_object(client, manager, part, label="너트")
    patched = client.patch(
        f"/api/objects/{part}/{mine['id']}",
        json={"properties": {"vendor": secret["id"]}},
        headers=manager.headers,
    )
    assert patched.status_code == 422, patched.text

    # 이미 들어 있던 값(시스템 관리자가 넣었다)은 **다른 칸을 고치는 저장**을 막지 않는다.
    held = _make_object(client, admin, part, label="와셔", properties={"vendor": secret["id"]})
    renamed = client.patch(
        f"/api/objects/{part}/{held['id']}", json={"label": "평와셔"}, headers=manager.headers
    )
    assert renamed.status_code == 200, renamed.text


# --- 지켜보기 알림 ---------------------------------------------------------------


def test_못_보게_된_사람에게는_알림이_안_간다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """`/watching` 목록은 거르는데 알림은 객체 이름과 바뀐 칸을 그대로 실어 보냈다."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    bolt = _make_object(client, admin, part, label="볼트")
    assert _watch(client, manager, part, bolt["id"], True).status_code == 200
    before = len(notifications_of(client, manager, "object.changed"))

    moved = client.post(
        f"/api/objects/{part}/bulk-edit",
        json={"ids": [bolt["id"]], "field": "workspace", "value": other.slug, "apply": True},
        headers=admin.headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["applied"] is True, moved.json()
    edited = client.patch(
        f"/api/objects/{part}/{bolt['id']}", json={"label": "비밀 볼트"}, headers=admin.headers
    )
    assert edited.status_code == 200, edited.text

    after = notifications_of(client, manager, "object.changed")
    assert len(after) == before
    assert not any("비밀 볼트" in one["title"] for one in after)


def test_관계_알림은_못_보는_다른_끝의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """선의 알림은 다른 끝을 이름으로 싣는다 — 받는 사람이 그 끝을 못 보면 「(볼 수 없는
    객체)」. 감사 기록에 박힌 끝의 이름(한 사람이 볼 때 지은 것)을 그대로 싣지 않는다."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    kind = _make_relation(client, admin, "uses", label="씀")
    bolt = _make_object(client, admin, part, label="볼트")
    secret = _hidden(client, admin, part, other, label="비밀 부품")
    assert _watch(client, manager, part, bolt["id"], True).status_code == 200
    before = len(notifications_of(client, manager, "object.changed"))

    for src, dst in ((bolt, secret), (secret, bolt)):
        made = _link(client, admin, part, src["id"], kind, dst["id"])
        assert made.status_code == 201, made.text
    got = notifications_of(client, manager, "object.changed")[:2]
    assert len(notifications_of(client, manager, "object.changed")) == before + 2
    for one in got:
        assert one["title"] == "볼트 — 관계가 추가됐습니다"
        assert HIDDEN in one["body"] and "비밀" not in one["body"], one


# --- 변경 이력(감사) ---------------------------------------------------------------


def test_부서_관리자는_자기_부서의_변경_이력만_본다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """어느 부서든 관리자이기만 하면 **모든 부서**의 기록 — 남의 부서 객체 이름 · 바뀐 값 —
    이 다 보였다."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    mine = _make_object(client, admin, part, label="내 부품")
    secret = _hidden(client, admin, part, other, label="비밀 부품")

    def created(who: Signed) -> set[str]:
        got = client.get(
            "/api/audit/entries",
            params={"action": "object.create", "limit": 200},
            headers=who.headers,
        )
        assert got.status_code == 200, got.text
        return {one["target_id"] for one in got.json()["items"]}

    assert {mine["id"], secret["id"]} <= created(admin)
    seen = created(manager)
    assert mine["id"] in seen
    assert secret["id"] not in seen
    # 부서가 없는 기록(타입 정의)은 시스템 관리자의 일이다.
    defs = client.get(
        "/api/audit/entries",
        params={"target_table": "object_types", "limit": 200},
        headers=manager.headers,
    )
    assert defs.status_code == 200, defs.text
    assert defs.json()["items"] == []


def test_변경_이력의_관계_기록은_못_보는_끝의_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """자기 부서의 기록이라도 관계 기록은 맺을 때의 양 끝 이름을 박아 둔다 — 객체 이력은
    가리는데 변경 이력은 남의 부서 객체의 이름을 그대로 냈다(2026-12-19 점검)."""
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    kind = _make_relation(client, admin, "uses", label="씀")
    mine = _make_object(client, admin, part, label="내 부품")
    secret = _hidden(client, admin, part, other, label="비밀 부품")
    assert _link(client, admin, part, mine["id"], kind, secret["id"]).status_code == 201

    def added(who: Signed) -> dict[str, Any]:
        got = client.get(
            "/api/audit/entries",
            params={"action": "object.relation.add", "limit": 200},
            headers=who.headers,
        )
        assert got.status_code == 200, got.text
        (one,) = [
            one for one in got.json()["items"] if one["changes"].get("src") == mine["id"]
        ]
        return dict(one)

    assert added(admin)["changes"]["dst_label"] == "비밀 부품"
    seen = added(manager)
    assert seen["changes"]["dst_label"] == HIDDEN
    assert seen["changes"]["src_label"] == "내 부품"
    assert seen["target_label"] == f"내 부품 -{kind}-> {HIDDEN}"
    assert "비밀" not in json.dumps(seen, ensure_ascii=False), seen


# --- 합쳐진 것 · 끊을 선 · 깨진 참조 -----------------------------------------------------


def test_합쳐진_남의_객체를_열어도_그_이름이_안_나온다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    winner = _make_object(client, admin, part, label="남은 것")
    loser = _hidden(client, admin, part, other, label="비밀 이름")
    merged = client.post(
        f"/api/objects/{part}/{loser['id']}/merge",
        json={"into": winner["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    opened = client.get(f"/api/objects/{part}/{loser['id']}", headers=member.headers)
    assert opened.status_code == 404
    assert "비밀 이름" not in opened.text
    # 볼 수 있던 사람에게는 어디로 갔는지 말한다(옛 링크가 새 것으로 간다).
    told = client.get(f"/api/objects/{part}/{loser['id']}", headers=admin.headers)
    assert told.json()["error"]["details"]["merged_into"] == winner["id"]


def test_파일대로_맞출_때_끊을_선의_못_보는_끝은_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    other = _other(db)
    part = _make_type(client, admin, label="부품")
    kind = _make_relation(client, admin, "uses", label="씀")
    mine = _make_object(client, admin, part, label="내 부품")
    friend = _make_object(client, admin, part, label="이웃 부품")
    secret = _hidden(client, admin, part, other, label="비밀 부품")
    assert _link(client, admin, part, mine["id"], kind, secret["id"]).status_code == 201

    plan = client.post(
        f"/api/objects/{part}/relations/import-rows",
        json={
            "rows": [{"src": mine["id"], "relation": kind, "dst": friend["id"]}],
            "relations_mode": "replace",
        },
        headers=manager.headers,
    )
    assert plan.status_code == 200, plan.text
    unlinks = [one["label"] for one in plan.json()["rows"] if one["action"] == "unlink"]
    assert unlinks == [f"내 부품 -{kind}-> {HIDDEN}"]


def test_깨진_참조의_지워진_남의_객체는_이름을_가린다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    other = _other(db)
    vendor, part = _vendor_world(client, admin)
    secret = _hidden(client, admin, vendor, other, label="비밀사")
    mine = _make_object(client, admin, part, label="볼트", properties={"vendor": secret["id"]})
    # 참조를 비우지 않고 지워진 상태 — 옛 데이터 · 원 SQL 이 남기는 모양이다.
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(secret["id"]))
        .values(deleted_at=func.now())
    )
    db.commit()

    def detail(who: Signed) -> str:
        got = client.get(
            "/api/objects/quality/report", params={"kind": "broken_ref"}, headers=who.headers
        )
        assert got.status_code == 200, got.text
        found = next(one for one in got.json()["findings"] if one["type_slug"] == part)
        return str(next(hit for hit in found["hits"] if hit["id"] == mine["id"])["detail"])

    assert "비밀사" in detail(admin)
    shown = detail(manager)
    assert "비밀사" not in shown
    assert HIDDEN in shown


def test_내보내기는_못_보는_객체를_가리키는_칸을_비운다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """화면에서 가린 이름이 파일로는 나갔다 — 참조 칸에 상대의 식별자 · 이름(없으면 id)을
    그대로 썼다(2026-10-08). 비운 칸은 다시 넣을 때 「안 건드림」 이라 값을 지우지 않는다."""
    from tests.api.conftest import finish_job

    other = _other(db)
    company = _make_type(client, admin, label="기업")
    tool = _make_type(client, admin, label="툴")
    _make_property(
        client,
        admin,
        tool,
        key="maker",
        label="만든 곳",
        data_type="object_ref",
        ref_type_slug=company,
    )
    secret = _hidden(client, admin, company, other, label="비밀사")
    _make_object(client, admin, tool, label="툴1", properties={"maker": secret["id"]})

    def exported(who: Signed) -> str:
        started = client.post(f"/api/objects/{tool}/export", headers=who.headers)
        assert started.status_code == 202, started.text
        done = finish_job(client, who, started.json())
        assert done["status"] == "done", done
        got = client.get(f"/api/jobs/{done['id']}/download", headers=who.headers)
        assert got.status_code == 200, got.text
        return str(got.text)

    mine = exported(member)
    assert "툴1" in mine
    assert "비밀사" not in mine and secret["id"] not in mine
    assert "비밀사" in exported(admin)


# --- 별칭 겹침 · 지우기 · 합치기의 까닭 (2026-11-28 점검) ---------------------------------


def _set_aliases(
    client: TestClient, who: Signed, slug: str, object_id: str, values: list[str]
) -> Any:
    return client.put(
        f"/api/objects/{slug}/{object_id}/aliases",
        json={"aliases": values},
        headers=who.headers,
    )


def test_별칭이_겹치면_거절하되_못_보는_임자의_이름은_말하지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """겹침은 타입 전체에서 본다(못 보는 객체의 별칭이어도 막는다) — 그 오류 말이 임자의 이름을
    그대로 적어, 남의 부서 객체 이름이 샜다."""
    other = _other(db)
    tool = _make_type(client, admin, label="툴")
    secret = _hidden(client, admin, tool, other, label="비밀 해석기")
    assert _set_aliases(client, admin, tool, secret["id"], ["다이나"]).status_code == 200
    mine = _make_object(client, manager, tool, label="LS-DYNA")

    refused = _set_aliases(client, manager, tool, mine["id"], ["다이나"])
    assert refused.status_code == 422, refused.text
    error = refused.json()["error"]
    assert error["code"] == code("OBJECTS", 80)
    assert "비밀 해석기" not in refused.text
    assert "볼 수 없는 객체의 별칭" in error["message"]
    # 그 객체를 보는 사람에게는 이름으로 말한다.
    seen = _set_aliases(client, admin, tool, mine["id"], ["다이나"])
    assert seen.status_code == 422 and "비밀 해석기의 별칭" in seen.json()["error"]["message"]


def test_별칭_후보를_붙이는_계획도_못_보는_객체의_이름을_말하지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    from tests.api.test_alias_candidates import _candidates, _resolve

    other = _other(db)
    tool = _make_type(client, admin, label="툴", key_policy="optional")
    mine = _make_object(client, manager, tool, label="LS-DYNA")
    assert _resolve(client, manager, tool, "다이나") == "none"
    (row,) = _candidates(client, manager, type=tool)
    # 못 찾은 말이 남은 **뒤에** 남의 부서 객체가 그 말을 별칭으로 가졌다(있는 말은 후보로 안
    # 남는다).
    holder = _hidden(client, admin, tool, other, label="비밀 해석기")
    assert _set_aliases(client, admin, tool, holder["id"], ["다이나"]).status_code == 200
    # 식별자가 그 말과 같은 남의 객체 — 「이름(식별자)과 같습니다」 경고가 이름을 적었다.
    _hidden(client, admin, tool, other, label="비밀 툴", key="다이나")

    def planned(who: Signed) -> dict[str, Any]:
        got = client.post(
            f"/api/objects/alias-candidates/{row['id']}/attach",
            json={"object_id": mine["id"]},
            headers=who.headers,
        )
        assert got.status_code == 200, got.text
        return dict(got.json())

    plan = planned(manager)
    text = json.dumps(plan, ensure_ascii=False)
    assert "비밀 해석기" not in text and "비밀 툴" not in text
    assert "볼 수 없는 객체의 별칭" in plan["blocking"][0]
    assert any("「볼 수 없는 객체」 의 이름" in one for one in plan["warnings"])
    shown = json.dumps(planned(admin), ensure_ascii=False)
    assert "비밀 해석기의 별칭" in shown and "「비밀 툴」" in shown


def _reasons(client: TestClient, who: Signed, slug: str, object_id: str) -> list[str]:
    got = client.get(f"/api/objects/{slug}/{object_id}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    return [str(one["reason"] or "") for one in got.json()]


def _supplied(client: TestClient, admin: Signed) -> tuple[str, str, str]:
    """공급사 · 부품(공급사를 가리키는 칸) · 둘을 잇는 관계 종류."""
    vendor = _make_type(client, admin, label="공급사")
    part = _make_type(client, admin, label="부품")
    _make_property(
        client,
        admin,
        part,
        key="vendor",
        label="공급사",
        data_type="object_ref",
        ref_type_slug=vendor,
    )
    kind = _make_relation(
        client,
        admin,
        "supplied",
        label="공급받음",
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
    )
    return vendor, part, kind


def test_못_보는_객체를_지우며_비운_칸_끊은_선의_까닭에_그_이름이_없다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """참조를 비우고 지우면 가리키던 객체(남의 부서 것일 수 있다)마다 기록이 남는데, 그 까닭에
    지운 객체의 이름을 박았다(「비밀 공급사 을 삭제하면서 참조를 비움」). 이력은 관계의 끝
    이름만 가려 까닭으로 이름이 샜다."""
    from app.modules.audit.models import AuditEntry
    from app.modules.objects import lifecycle

    other = _other(db)
    vendor, part, kind = _supplied(client, admin)
    secret = _hidden(client, admin, vendor, other, label="비밀 공급사")
    bolt = _make_object(client, admin, part, label="볼트", properties={"vendor": secret["id"]})
    nut = _make_object(client, admin, part, label="너트")
    assert _link(client, admin, part, nut["id"], kind, secret["id"]).status_code == 201
    gone = client.delete(
        f"/api/objects/{vendor}/{secret['id']}",
        params={"mode": "detach"},
        headers=admin.headers,
    )
    assert gone.status_code == 204, gone.text

    told = f"{HIDDEN} 을 삭제하면서 참조를 비움"
    for target in (bolt, nut):
        mine = _reasons(client, member, part, target["id"])
        assert "비밀 공급사" not in "".join(mine)
        assert told in mine
        assert "비밀 공급사 을 삭제하면서 참조를 비움" in _reasons(
            client, admin, part, target["id"]
        )
    # 저장된 까닭에도 이름이 없다 — 그 부서의 변경 이력에 그대로 선다.
    stored = db.scalars(
        select(AuditEntry.reason).where(AuditEntry.target_id == uuid.UUID(bolt["id"]))
    ).all()
    assert lifecycle.DETACHED in stored and not any("비밀" in (one or "") for one in stored)

    # **옛 기록**(이름을 박던 때) — 걸린 객체를 못 보면 이름 없는 까닭으로 바꾼다.
    entry = db.scalar(
        select(AuditEntry).where(
            AuditEntry.target_id == uuid.UUID(bolt["id"]),
            AuditEntry.reason == lifecycle.DETACHED,
        )
    )
    assert entry is not None
    entry.reason = "비밀 공급사 을 삭제하면서 참조를 비움"
    entry.changes = {k: v for k, v in entry.changes.items() if k != lifecycle.BECAUSE}
    db.commit()
    mine = _reasons(client, member, part, bolt["id"])
    assert "비밀 공급사" not in "".join(mine) and lifecycle.DETACHED in mine
    assert "비밀 공급사 을 삭제하면서 참조를 비움" in _reasons(client, admin, part, bolt["id"])


def test_못_보는_객체를_합친_기록의_까닭에_그_이름이_없다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    other = _other(db)
    vendor, part, _kind = _supplied(client, admin)
    loser = _hidden(client, admin, vendor, other, label="비밀 공급사")
    hidden_winner = _hidden(client, admin, vendor, other, label="비밀 본사")
    bolt = _make_object(client, admin, part, label="볼트", properties={"vendor": loser["id"]})
    merged = client.post(
        f"/api/objects/{vendor}/{loser['id']}/merge",
        json={"into": hidden_winner["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    mine = _reasons(client, member, part, bolt["id"])
    assert "비밀" not in "".join(mine)
    assert f"{HIDDEN} 을 {HIDDEN} 에 병합" in mine
    assert "비밀 공급사 을 비밀 본사 에 병합" in _reasons(client, admin, part, bolt["id"])

    # 이긴 쪽이 보이는 객체여도, 진 쪽의 이름은 이긴 쪽의 이력에 서지 않는다.
    seen_winner = _make_object(client, admin, vendor, label="본사")
    second = _hidden(client, admin, vendor, other, label="비밀 지사")
    assert (
        client.post(
            f"/api/objects/{vendor}/{second['id']}/merge",
            json={"into": seen_winner["id"]},
            headers=admin.headers,
        ).status_code
        == 200
    )
    mine = _reasons(client, member, vendor, seen_winner["id"])
    assert "비밀 지사" not in "".join(mine)
    assert f"{HIDDEN} 을 본사 에 병합" in mine


# --- 찾기 길마다(ADR 0113) ---------------------------------------------------------


@pytest.mark.parametrize("finder", FINDERS, ids=lambda one: one.name)
def test_찾기_길마다_남의_부서_객체가_안_나온다(
    client: TestClient, admin: Signed, member: Signed, db: Session, finder: Finder
) -> None:
    """글자 · 이름 · 값으로 고르는 길 하나하나 — 남의 부서 객체의 id · 칸 값이 답에 없다.
    시스템 관리자의 답에는 있어야 한다(그 길이 정말 그것을 찾는다는 증거)."""
    world = build_world(client, admin, hidden_workspace=_other(db).slug)
    mine = finder.call(client, member.headers, world)
    assert mine.status_code == 200, mine.text
    assert world.leaked(mine.text) == [], f"{finder.name} 이 남의 부서 객체를 냈다"
    if finder.admin_sees:
        theirs = finder.call(client, admin.headers, world)
        assert theirs.status_code == 200, theirs.text
        assert world.leaked(theirs.text), (
            f"{finder.name} 이 숨은 객체를 찾지 못한다 — 시험이 빈다"
        )


def _finder_routes() -> set[str]:
    """명세에서 찾기 길 — 찾는 인자를 받거나 이름이 찾기인 것."""
    spec = json.loads(
        (Path(__file__).resolve().parents[2] / "openapi.json").read_text("utf-8")
    )
    found: set[str] = set()
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if method not in ("get", "post"):
                continue
            params = {one["name"] for one in op.get("parameters", []) if one["in"] == "query"}
            if params & FINDER_PARAMS or FINDER_PATH.search(path):
                found.add(f"{method.upper()} {path}")
    return found


def test_찾기_길은_모두_범위_시험에_든다() -> None:
    """새 찾기 길이 범위 판정을 빠뜨리면 가려야 할 이름이 그 길로 샌다 — 길을 더하면 여기서
    떨어지고, `tests/api/finders.py` 에 적어야(시험 · 다른 파일의 시험 · 객체가 아님)
    지나간다."""
    routes = _finder_routes()
    listed = {one.route for one in FINDERS} | set(ELSEWHERE) | set(NOT_OBJECTS)
    assert routes - listed == set(), (
        "범위 시험이 없는 찾기 길 — tests/api/finders.py 에 적는다"
    )
    assert listed - routes == set(), "명세에 없는(사라진 · 이름이 바뀐) 길이 목록에 남았다"
