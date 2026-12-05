"""데이터 이관 꾸러미를 **데이터가 이미 있는 설치**에 넣을 때(ADR 0104 보강, 2026-12-05 검토).

꾸러미에 없는 데이터는 지우지도 덮지도 않는다 — 검토가 시험으로 재현한 것들:

- 「고침」 은 합치기다 — 받는 쪽에만 있는 속성 칸 · 별칭이 남는다. 고친 때는 적용한 때.
- 식별자 범위가 부서인 타입은 그 부서 안에서만 맞추고, 이미 있는 객체의 부서는 옮기지 않는다.
- 받는 쪽에서 지운 객체 · 첨부는 되살리지 않고, 병합된 객체는 참조를 남은 객체로 잇는다.
  번호로 맞춘 객체의 식별자가 다른 객체와 겹치면 충돌.
- 저장소에서 본체만 사라진 첨부는 꾸러미의 본체로 되살린다(밝힌 크기까지만 푼다).
- 원천 잠금이 걸린 관계 종류 · 꾸러미 안의 같은 번호는 충돌.
- 결과 파일은 한 번 쓰는 표로 브라우저가 바로 받는다.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.modules.files.models import Attachment
from app.modules.migration import package
from app.modules.objects.models import ObjectAlias, ObjectInstance, ObjectRelation
from app.modules.ontology.models import RelationType
from app.modules.workspaces.models import Workspace
from app.shared import filestore
from app.shared.errors import code
from tests.api.conftest import Signed, finish_job
from tests.api.test_migration import _apply, _export, _repack, _uniq, _upload, _world


def _rows(name: str, body: bytes, change: Any) -> bytes:
    """줄 파일의 줄마다 `change(row)` — None 을 돌려주면 그 줄을 그대로."""
    del name
    lines = []
    for line in body.decode("utf-8").splitlines():
        row = json.loads(line)
        changed = change(row)
        lines.append(json.dumps(changed if changed is not None else row, ensure_ascii=False))
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_받는_쪽에만_있는_속성과_별칭은_남고_고친_때는_적용한_때다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "types": [
                {
                    "slug": w["author"],
                    "label": "저자",
                    "nav_group_slug": w["group"],
                    "key_policy": "required",
                    "properties": [
                        {"key": "affil", "label": "소속", "data_type": "text"},
                        {"key": "note", "label": "메모", "data_type": "text"},
                    ],
                }
            ]
        },
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None
    author.properties = {**author.properties, "affil": "바뀐 소속", "note": "받는 쪽에만"}
    db.commit()
    named = client.put(
        f"/api/objects/{w['author']}/{w['author_id']}/aliases",
        json={"aliases": ["길동 홍", "받는 쪽 별칭"]},
        headers=admin.headers,
    )
    assert named.status_code == 200, named.text
    db.expire_all()
    cited = db.get(ObjectInstance, uuid.UUID(w["cited_id"]))
    assert cited is not None
    cited_at = cited.updated_at

    plan = _upload(client, admin, data)
    assert plan["status"] == "done", plan
    assert plan["result"]["counts"]["objects"]["update"] == 1, plan["result"]
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    started = datetime.now(UTC)

    db.expire_all()
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None
    # 꾸러미의 칸은 꾸러미 값, 받는 쪽에만 있는 칸은 그대로.
    assert author.properties["affil"] == "연구소"
    assert author.properties["note"] == "받는 쪽에만"
    names = set(
        db.scalars(select(ObjectAlias.value).where(ObjectAlias.object_id == author.id))
    )
    assert names == {"길동 홍", "G. Hong", "받는 쪽 별칭"}, names
    # 고친 줄의 고친 때는 적용한 때 — 그대로인 줄은 손대지 않는다.
    assert abs((author.updated_at - started).total_seconds()) < 60
    cited = db.get(ObjectInstance, uuid.UUID(w["cited_id"]))
    assert cited is not None and cited.updated_at == cited_at

    again = _upload(client, admin, data)
    for name in ("objects", "relations", "documents", "attachments"):
        section = again["result"]["counts"][name]
        assert section["create"] == 0 and section["update"] == 0, (name, again["result"])


def test_부서_범위_식별자는_그_부서_안에서만_맞추고_부서를_옮기지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    group, kind = _uniq("mrg"), _uniq("mrk")
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "groups": [{"slug": group, "label": "부서 범위"}],
            "types": [
                {
                    "slug": kind,
                    "label": "부서 식별자",
                    "nav_group_slug": group,
                    "key_policy": "required",
                    "key_scope": "workspace",
                    "properties": [],
                }
            ],
        },
        headers=admin.headers,
    )
    assert made.status_code == 200 and not made.json()["errors"], made.text
    other = Workspace(slug=_uniq("mrw"), name="B팀")
    db.add(other)
    db.commit()
    got = client.post(
        f"/api/objects/{kind}",
        json={"key": "K-1", "label": "A팀 것", "workspace_slug": admin.workspace},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    original = got.json()["id"]
    started = client.post(
        "/api/migration/export", json={"groups": [group]}, headers=admin.headers
    )
    done = finish_job(client, admin, started.json())
    data = bytes(client.get(f"/api/jobs/{done['id']}/download", headers=admin.headers).content)

    # 1) 번호가 다른 B팀의 K-1 — A팀의 K-1 과 다른 객체다(새로 만든다).
    fresh = str(uuid.uuid4())

    def to_b(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "id": fresh, "workspace": other.slug, "label": "B팀 것"}

    plan = _upload(
        client,
        admin,
        _repack(
            data,
            lambda name, body: (
                _rows(name, body, to_b) if name.startswith(package.OBJECTS_DIR) else body
            ),
        ),
    )
    assert plan["result"]["counts"]["objects"]["create"] == 1, plan["result"]
    assert _apply(client, admin, plan, {})["status"] == "done"
    db.expire_all()
    kept = db.get(ObjectInstance, uuid.UUID(original))
    assert kept is not None and kept.label == "A팀 것"
    a_team = db.scalar(select(Workspace).where(Workspace.slug == admin.workspace))
    assert a_team is not None and kept.owner_workspace_id == a_team.id
    made_b = db.get(ObjectInstance, uuid.UUID(fresh))
    assert made_b is not None and made_b.owner_workspace_id == other.id

    # 2) 같은 번호인데 꾸러미의 부서만 다르다 — 부서는 옮기지 않고 수를 경고한다.
    def moved(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "workspace": other.slug}

    plan = _upload(
        client,
        admin,
        _repack(
            data,
            lambda name, body: (
                _rows(name, body, moved) if name.startswith(package.OBJECTS_DIR) else body
            ),
        ),
    )
    result = plan["result"]
    assert result["counts"]["objects"] == {"create": 0, "update": 0, "unchanged": 1}, result
    assert any("소유 부서는 그대로" in one for one in result["warnings"]), result["warnings"]


def test_지운_객체는_되살리지_않고_병합된_객체는_남은_객체로_잇고_식별자가_겹치면_충돌(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None
    type_id = author.type_id

    # 지운 저자를 같은 식별자로 다시 만들었다 — 꾸러미의 저자는 되살리지 않는다.
    author.deleted_at = datetime.now(UTC)
    db.commit()
    again = client.post(
        f"/api/objects/{w['author']}",
        json={"key": "A-1", "label": "다시 만든 홍길동", "workspace_slug": w["ws_a"]},
        headers=admin.headers,
    )
    assert again.status_code == 201, again.text
    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert any("되살리지 않고" in one for one in plan["result"]["warnings"]), plan["result"]
    assert _apply(client, admin, plan, {})["status"] == "done"
    db.expire_all()
    live = db.scalar(
        select(func.count())
        .select_from(ObjectInstance)
        .where(
            ObjectInstance.type_id == type_id,
            ObjectInstance.key == "A-1",
            ObjectInstance.deleted_at.is_(None),
        )
    )
    assert live == 1
    gone = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert gone is not None and gone.deleted_at is not None

    # 병합 — 꾸러미의 저자는 남은 객체(again)에 합쳐졌다. 참조는 남은 객체로, 남은 객체는
    # 그대로.
    winner = again.json()["id"]
    db.execute(
        update(ObjectInstance)
        .where(ObjectInstance.id == uuid.UUID(w["author_id"]))
        .values(merged_into_id=uuid.UUID(winner))
    )
    db.commit()
    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    assert any("병합된 객체" in one for one in plan["result"]["warnings"]), plan["result"]
    assert _apply(client, admin, plan, {})["status"] == "done"
    db.expire_all()
    paper = db.get(ObjectInstance, uuid.UUID(w["paper_id"]))
    assert paper is not None and paper.properties["authors"] == [winner]
    kept = db.get(ObjectInstance, uuid.UUID(winner))
    assert kept is not None and kept.label == "다시 만든 홍길동"

    # 번호로 맞춘 논문의 식별자를 꾸러미 값(P-1)으로 되돌리면 그 사이 생긴 다른 P-1 과 겹친다.
    paper.key = "P-9"
    db.commit()
    other = client.post(
        f"/api/objects/{w['paper']}",
        json={"key": "P-1", "label": "다른 P-1", "workspace_slug": w["ws_a"]},
        headers=admin.headers,
    )
    assert other.status_code == 201, other.text
    plan = _upload(client, admin, data)
    kinds = [one["kind"] for one in plan["result"]["conflicts"]]
    assert "object_key" in kinds and plan["result"]["errors"], plan["result"]


def test_지운_첨부는_되살리지_않고_본체가_사라진_첨부는_꾸러미로_되살린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    picture = db.get(Attachment, uuid.UUID(w["picture_id"]))
    pdf = db.get(Attachment, uuid.UUID(w["pdf_id"]))
    assert picture is not None and pdf is not None
    # 그림은 삭제(행만) — 되살리지 않는다. PDF 는 본체만 저장소에서 사라졌다 — 되살린다.
    picture.deleted_at = datetime.now(UTC)
    db.commit()
    path = filestore.resolve(pdf.relative_path)
    assert path is not None
    path.unlink()

    # 밝힌 크기보다 큰 본체는 풀다가 멈춘다(zip 폭탄) — 아무것도 안 바뀐다.
    def lie(row: dict[str, Any]) -> dict[str, Any] | None:
        return {**row, "size_bytes": 8} if row["id"] == w["pdf_id"] else None

    lying = _repack(
        data,
        lambda name, body: _rows(name, body, lie) if name == package.ATTACHMENTS else body,
    )
    plan = _upload(client, admin, lying)
    failed = _apply(client, admin, plan, {})
    assert failed["status"] == "failed" and code("MIGRATION", 1) in failed["error"], failed

    plan = _upload(client, admin, data)
    result = plan["result"]
    assert result["counts"]["attachments"] == {"create": 0, "update": 1, "unchanged": 0}, (
        result
    )
    assert any("되살리지 않고" in one for one in result["warnings"]), result["warnings"]
    assert any("본체로 되살립니다" in one for one in result["warnings"]), result["warnings"]
    assert _apply(client, admin, plan, {})["status"] == "done"
    db.expire_all()
    picture = db.get(Attachment, uuid.UUID(w["picture_id"]))
    pdf = db.get(Attachment, uuid.UUID(w["pdf_id"]))
    assert picture is not None and picture.deleted_at is not None
    assert pdf is not None and filestore.resolve(pdf.relative_path) is not None


def test_원천_잠금_관계_종류와_꾸러미의_같은_번호는_충돌이다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    db.execute(
        update(RelationType).where(RelationType.slug == w["cites"]).values(managed_by="hub")
    )
    db.commit()

    def heavier(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "properties": {"weight": 9}}

    plan = _upload(
        client,
        admin,
        _repack(
            data,
            lambda name, body: (
                _rows(name, body, heavier) if name.startswith(package.RELATIONS_DIR) else body
            ),
        ),
    )
    kinds = [one["kind"] for one in plan["result"]["conflicts"]]
    assert kinds == ["managed"] and plan["result"]["errors"], plan["result"]
    edge = db.scalar(
        select(ObjectRelation).where(ObjectRelation.src_object_id == uuid.UUID(w["paper_id"]))
    )
    assert edge is not None and edge.properties == {"weight": 3}

    def doubled(name: str, body: bytes) -> bytes:
        if name.startswith((package.OBJECTS_DIR, package.RELATIONS_DIR)):
            first = body.decode("utf-8").splitlines()[0]
            return body + (first + "\n").encode("utf-8")
        return body

    plan = _upload(client, admin, _repack(data, doubled))
    assert plan["status"] == "done", plan
    kinds = [one["kind"] for one in plan["result"]["conflicts"]]
    # 객체 줄 파일 둘(저자 · 논문)과 관계 줄 파일 하나에서 하나씩 — 번호마다 한 번만 말한다.
    assert kinds.count("duplicate") == 3 and plan["result"]["errors"], plan["result"]


def test_결과_파일은_한_번_쓰는_표로_머리_없이_받는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    started = client.post(
        "/api/migration/export", json={"groups": [w["group"]]}, headers=admin.headers
    )
    done = finish_job(client, admin, started.json())
    assert done["status"] == "done", done
    # 남의(볼 수 없는) 작업에는 표를 내지 않는다.
    assert (
        client.post(
            f"/api/jobs/{done['id']}/download-ticket", headers=member.headers
        ).status_code
        == 404
    )
    issued = client.post(f"/api/jobs/{done['id']}/download-ticket", headers=admin.headers)
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["url"].endswith(f"/api/jobs/{done['id']}/download?ticket={body['ticket']}")
    assert body["expires_in_seconds"] == 120
    shown = client.get(f"/api/jobs/{done['id']}", headers=admin.headers).json()
    assert not any(key.startswith("_") for key in shown["params"]), shown["params"]

    got = client.get(f"/api/jobs/{done['id']}/download", params={"ticket": body["ticket"]})
    assert got.status_code == 200, got.text
    assert got.content[:2] == b"PK"
    assert "filename*=UTF-8''" in got.headers["content-disposition"]
    again = client.get(f"/api/jobs/{done['id']}/download", params={"ticket": body["ticket"]})
    assert again.status_code == 401 and again.json()["error"]["code"] == code("JOBS", 34)
    wrong = client.get(f"/api/jobs/{done['id']}/download", params={"ticket": "x" * 43})
    assert wrong.status_code == 401
    assert client.get(f"/api/jobs/{done['id']}/download").status_code == 401
