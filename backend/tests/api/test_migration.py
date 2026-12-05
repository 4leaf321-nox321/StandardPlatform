"""데이터 이관 꾸러미(ADR 0104) — 내보내기 → 받는 쪽 미리 보기 → 적용.

- **다른 DB 로 그대로**: 참조 칸 · 관계(속성) · 별칭 · 그림이 든 문서 · 파일 첨부 · 부서
  둘(하나는 받는 쪽에 없어 맞춤표로)이 같은 id 로 선다. 다시 적용하면 전부 「그대로」.
- 같은 타입 · 식별자를 받는 쪽이 다른 id 로 가졌으면 그것을 고치고 참조를 그 id 로 옮긴다.
- 같은 id 가 다른 타입이면 충돌 — 계획의 `errors` 에 오르고 아무것도 적용하지 않는다.
- 원천이 더 새 판 · 모르는 형식이면 거절. 시스템 관리자만, 토큰 · 일반 적용 경로로는 안 된다.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import uuid
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import Base, engine
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.files.models import Attachment
from app.modules.migration import applier, package, planner
from app.modules.objects.models import (
    ObjectAlias,
    ObjectDocument,
    ObjectDocumentMention,
    ObjectDocumentRevision,
    ObjectInstance,
    ObjectRelation,
)
from app.modules.workspaces.models import Workspace
from app.shared import filestore
from app.shared.errors import code
from tests.api.conftest import Signed, finish_job


def _uniq(base: str) -> str:
    return f"{base}_{uuid.uuid4().hex[:10]}"


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (20, 120, 200)).save(out, format="PNG")
    return out.getvalue()


def _world(client: TestClient, admin: Signed, db: Session) -> dict[str, Any]:
    """묶음 하나 — 저자 · 논문(참조 칸 · 파일 칸 · 문서 칸) · 인용(속성). 부서 둘."""
    names = {
        "group": _uniq("migg"),
        "author": _uniq("mauthor"),
        "paper": _uniq("mpaper"),
        "cites": _uniq("mcites"),
    }
    made = client.post(
        "/api/ontology/import",
        params={"dry_run": "false"},
        json={
            "groups": [{"slug": names["group"], "label": "이관 시험"}],
            "types": [
                {
                    "slug": names["author"],
                    "label": "저자",
                    "nav_group_slug": names["group"],
                    "key_policy": "required",
                    "properties": [{"key": "affil", "label": "소속", "data_type": "text"}],
                },
                {
                    "slug": names["paper"],
                    "label": "논문",
                    "nav_group_slug": names["group"],
                    "key_policy": "required",
                    "properties": [
                        {"key": "title", "label": "제목", "data_type": "text"},
                        {
                            "key": "authors",
                            "label": "저자",
                            "data_type": "object_ref",
                            "ref_type_slug": names["author"],
                            "multi": True,
                        },
                        {"key": "pdf", "label": "PDF", "data_type": "file"},
                        {"key": "body", "label": "본문", "data_type": "document"},
                    ],
                },
            ],
            "relation_types": [
                {
                    "slug": names["cites"],
                    "label": "인용",
                    "src_type_slugs": [names["paper"]],
                    "dst_type_slugs": [names["paper"]],
                    "properties": [{"key": "weight", "label": "가중", "data_type": "number"}],
                }
            ],
        },
        headers=admin.headers,
    )
    assert made.status_code == 200, made.text
    assert not made.json()["errors"], made.json()
    other = Workspace(slug=_uniq("mws"), name="두 번째 팀")
    db.add(other)
    db.commit()
    names["ws_a"] = admin.workspace
    names["ws_b"] = other.slug

    def create(slug: str, body: dict[str, Any]) -> dict[str, Any]:
        got = client.post(f"/api/objects/{slug}", json=body, headers=admin.headers)
        assert got.status_code == 201, got.text
        return dict(got.json())

    author = create(
        names["author"],
        {
            "key": "A-1",
            "label": "홍길동",
            "properties": {"affil": "연구소"},
            "workspace_slug": names["ws_a"],
        },
    )
    named = client.put(
        f"/api/objects/{names['author']}/{author['id']}/aliases",
        json={"aliases": ["길동 홍", "G. Hong"]},
        headers=admin.headers,
    )
    assert named.status_code == 200, named.text
    paper = create(
        names["paper"],
        {
            "key": "P-1",
            "label": "첫 논문",
            "properties": {"title": "이관의 이론", "authors": [author["id"]]},
            "workspace_slug": names["ws_b"],
        },
    )
    cited = create(
        names["paper"],
        {"key": "P-2", "label": "둘째 논문", "workspace_slug": names["ws_a"]},
    )
    edge = client.post(
        f"/api/objects/{names['paper']}/{paper['id']}/relations",
        json={
            "relation": names["cites"],
            "dst_object_id": cited["id"],
            "properties": {"weight": 3},
        },
        headers=admin.headers,
    )
    assert edge.status_code == 201, edge.text

    def attach(field: str, name: str, content: bytes) -> str:
        got = client.post(
            "/api/attachments",
            data={"owner_table": "objects", "owner_id": paper["id"], "owner_field": field},
            files={"file": (name, io.BytesIO(content), "application/octet-stream")},
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    picture = attach("body", "그림.png", _png())
    pdf = attach("pdf", "논문.pdf", b"%PDF-1.4 migration test " + uuid.uuid4().bytes)
    body = (
        "# 이관의 이론\n\n"
        f"![그림 1](photo:{picture}?w=50)\n\n"
        f"저자는 [홍길동](/o/{names['author']}/{author['id']}) 이다.\n"
    )
    written = client.put(
        f"/api/objects/{names['paper']}/{paper['id']}/documents/body",
        json={"body": body, "base_revision": 0},
        headers=admin.headers,
    )
    assert written.status_code == 200, written.text
    return {
        **names,
        "author_id": author["id"],
        "paper_id": paper["id"],
        "cited_id": cited["id"],
        "picture_id": picture,
        "pdf_id": pdf,
        "body": body,
    }


def _export(client: TestClient, admin: Signed, group: str, **extra: Any) -> bytes:
    started = client.post(
        "/api/migration/export", json={"groups": [group], **extra}, headers=admin.headers
    )
    assert started.status_code == 202, started.text
    done = finish_job(client, admin, started.json())
    assert done["status"] == "done", done
    counts = done["result"]["counts"]
    assert counts["objects"] == 3 and counts["relations"] == 1, done["result"]
    got = client.get(f"/api/jobs/{done['id']}/download", headers=admin.headers)
    assert got.status_code == 200, got.text
    disposition = got.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition and ".zip" in disposition, disposition
    assert "%EC%9D%B4%EA%B4%80" in disposition  # 「이관」
    return bytes(got.content)


def _repack(
    data: bytes,
    change: Callable[[str, bytes], bytes] = lambda _name, body: body,
    manifest: Callable[[dict[str, Any]], None] | None = None,
) -> bytes:
    """꾸러미를 고쳐 다시 묶는다 — 목록의 sha256 · 크기도 맞춰서(깨진 꾸러미가 아니게)."""
    source = zipfile.ZipFile(io.BytesIO(data))
    listed = json.loads(source.read(package.MANIFEST))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            if name == package.MANIFEST:
                continue
            body = change(name, source.read(name))
            entry = dict(listed["entries"].get(name) or {})
            entry.update({"sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)})
            listed["entries"][name] = entry
            target.writestr(name, body)
        if manifest is not None:
            manifest(listed)
        target.writestr(package.MANIFEST, json.dumps(listed, ensure_ascii=False))
    return out.getvalue()


def _upload(client: TestClient, who: Signed, data: bytes) -> dict[str, Any]:
    started = client.post(
        "/api/migration/import",
        files={"file": ("꾸러미.zip", io.BytesIO(data), "application/zip")},
        headers=who.headers,
    )
    assert started.status_code == 202, started.text
    return finish_job(client, who, started.json())


def _apply(
    client: TestClient, who: Signed, plan: dict[str, Any], workspace_map: dict[str, Any]
) -> dict[str, Any]:
    started = client.post(
        f"/api/migration/plans/{plan['id']}/apply",
        json={"workspace_map": workspace_map, "fingerprint": plan["result"]["fingerprint"]},
        headers=who.headers,
    )
    assert started.status_code == 202, started.text
    assert started.json()["kind"] == "migration_apply"
    return finish_job(client, who, started.json())


# --- 다른 DB 로 그대로 ------------------------------------------------------------------


def _template(admin: Any, stem: str) -> str:
    """새 DB 를 세울 틀 — 시험 DB 이름의 앞머리에서 짧은 것부터(`<앞머리>_template`). 개발
    PC 는 pgvector 확장을 든 틀이 있다(시험 conftest 와 같은 사정), CI 는 없다(superuser)."""
    parts = stem.split("_")
    wanted = [f"{'_'.join(parts[:n])}_template" for n in range(1, len(parts) + 1)]
    with admin.connect() as connection:
        known = set(
            connection.scalars(
                text("SELECT datname FROM pg_database WHERE datname = ANY(:names)"),
                {"names": wanted},
            )
        )
    return next((one for one in wanted if one in known), "")


@pytest.fixture
def target_db() -> Iterator[Session]:
    """**받는 쪽 설치** — 이 시험만의 빈 DB(같은 모델로 표를 세운다). 끝나면 지운다."""
    stem = (engine.url.database or "test").removesuffix("_test")
    name = f"{stem}_dst_{uuid.uuid4().hex[:8]}"
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    template = _template(admin, stem)
    with admin.connect() as connection:
        connection.execute(
            text(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else ""))
        )
    target = create_engine(make_url(engine.url).set(database=name))
    try:
        Base.metadata.create_all(bind=target)
        with Session(bind=target) as session:
            yield session
    finally:
        target.dispose()
        _drop(admin, name)
        admin.dispose()


def _drop(admin: Any, name: str) -> None:
    """받는 쪽 DB 를 지운다 — **잠깐 기다리며 다시.** 막 만든 DB 에는 autovacuum 이 붙어 있을
    수 있고(superuser 의 프로세스라 앱 계정의 `WITH (FORCE)` 로는 못 끊는다), 그때 한 번에
    지우면 「permission denied to terminate process」 로 떨어졌다(실측)."""
    for _ in range(40):
        try:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            return
        except (ProgrammingError, OperationalError):
            time.sleep(0.25)
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def test_다른_설치로_id_그대로_옮기고_다시_적용하면_전부_그대로다(
    client: TestClient,
    admin: Signed,
    db: Session,
    target_db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    source_sha = {
        one.id: one.sha256
        for one in db.scalars(
            select(Attachment).where(
                Attachment.id.in_([uuid.UUID(w["picture_id"]), uuid.UUID(w["pdf_id"])])
            )
        )
    }

    # 받는 쪽 — 빈 DB, 다른 파일스토어. 같은 slug 의 부서 하나와 맞춤표로 고를 부서 하나.
    monkeypatch.setattr(get_settings(), "filestore_dir", tmp_path / "target-filestore")
    receiver = User(
        email="receiver@example.local",
        password_hash="x",
        display_name="받는 관리자",
        status="active",
        is_system_admin=True,
    )
    same = Workspace(slug=w["ws_a"], name="같은 팀")
    chosen = Workspace(slug=_uniq("chosen"), name="고른 팀")
    target_db.add_all([receiver, same, chosen])
    target_db.commit()

    reader = package.Reader(io.BytesIO(data))
    plan = planner.analyze(target_db, reader)
    result = plan.result
    assert result["errors"] == [], result
    assert result["counts"]["objects"] == {"create": 3, "update": 0, "unchanged": 0}, result
    assert result["counts"]["relations"]["create"] == 1, result
    assert result["counts"]["documents"]["create"] == 1, result
    assert result["counts"]["attachments"]["create"] == 2, result
    targets = {one["slug"]: one["target"] for one in result["workspaces"]}
    assert targets == {w["ws_a"]: w["ws_a"], w["ws_b"]: None}, result["workspaces"]
    assert result["definitions"]["errors"] == [], result["definitions"]
    target_db.rollback()

    done = applier.apply_package(
        target_db,
        receiver,
        package.Reader(io.BytesIO(data)),
        fingerprint=plan.fingerprint,
        workspace_map={w["ws_b"]: chosen.slug},
    )
    target_db.commit()
    assert done["counts"]["objects"] == {"created": 3, "updated": 0, "unchanged": 0}, done
    assert done["counts"]["aliases"]["created"] == 2, done
    assert done["workspace_map"] == {w["ws_a"]: w["ws_a"], w["ws_b"]: chosen.slug}, done

    rows = {
        str(one.id): one
        for one in target_db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(
                    [uuid.UUID(w[k]) for k in ("author_id", "paper_id", "cited_id")]
                )
            )
        )
    }
    assert set(rows) == {w["author_id"], w["paper_id"], w["cited_id"]}
    paper = rows[w["paper_id"]]
    assert paper.key == "P-1" and paper.label == "첫 논문"
    assert paper.properties["authors"] == [w["author_id"]]
    assert paper.properties["title"] == "이관의 이론"
    assert paper.owner_workspace_id == chosen.id
    assert rows[w["author_id"]].owner_workspace_id == same.id
    assert paper.created_by_id == receiver.id
    source_paper = db.get(ObjectInstance, uuid.UUID(w["paper_id"]))
    assert source_paper is not None and paper.created_at == source_paper.created_at
    names = set(
        target_db.scalars(
            select(ObjectAlias.value).where(ObjectAlias.object_id == uuid.UUID(w["author_id"]))
        )
    )
    assert names == {"길동 홍", "G. Hong"}

    edge = target_db.scalar(
        select(ObjectRelation).where(ObjectRelation.src_object_id == paper.id)
    )
    assert edge is not None and str(edge.dst_object_id) == w["cited_id"]
    assert edge.properties == {"weight": 3}
    source_edge = db.scalar(
        select(ObjectRelation).where(ObjectRelation.src_object_id == uuid.UUID(w["paper_id"]))
    )
    assert source_edge is not None and edge.id == source_edge.id

    document = target_db.get(ObjectDocument, (paper.id, "body"))
    assert document is not None and document.body == w["body"] and document.revision == 1
    assert (
        target_db.scalar(
            select(func.count())
            .select_from(ObjectDocumentRevision)
            .where(ObjectDocumentRevision.object_id == paper.id)
        )
        == 1
    )
    mentioned = set(
        target_db.scalars(
            select(ObjectDocumentMention.target_id).where(
                ObjectDocumentMention.object_id == paper.id
            )
        )
    )
    assert mentioned == {uuid.UUID(w["author_id"])}

    attached = {
        one.id: one
        for one in target_db.scalars(select(Attachment).where(Attachment.owner_id == paper.id))
    }
    assert set(attached) == set(source_sha)
    for attachment_id, sha in source_sha.items():
        one = attached[attachment_id]
        assert one.sha256 == sha and one.workspace_id == chosen.id
        path = filestore.resolve(one.relative_path)
        assert path is not None and str(path).startswith(str(tmp_path))
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
    assert attached[uuid.UUID(w["picture_id"])].media == "image"

    summary = list(
        target_db.scalars(select(AuditEntry).where(AuditEntry.action == "migration.import"))
    )
    assert len(summary) == 1
    assert target_db.scalar(select(func.count()).select_from(AuditEntry)) == 1

    # **다시 적용하면 전부 「그대로」** — 계획도, 적용도.
    again = planner.analyze(target_db, package.Reader(io.BytesIO(data)))
    for name in ("objects", "relations", "documents", "attachments"):
        section = again.result["counts"][name]
        assert section["create"] == 0 and section["update"] == 0, (name, again.result)
    target_db.rollback()
    second = applier.apply_package(
        target_db,
        receiver,
        package.Reader(io.BytesIO(data)),
        fingerprint=again.fingerprint,
        workspace_map={w["ws_b"]: chosen.slug},
    )
    target_db.commit()
    for name, section in second["counts"].items():
        if name == "definitions":
            continue
        assert section["created"] == 0 and section["updated"] == 0, (name, second)
    final = target_db.get(ObjectDocument, (paper.id, "body"))
    assert final is not None and final.revision == 1


# --- 같은 화면(API) — 같은 DB 에서 -------------------------------------------------------


def test_같은_식별자는_받는_쪽_객체를_고치고_참조를_그_번호로_옮긴다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    stranger = str(uuid.uuid4())
    other_picture = str(uuid.uuid4())
    edge = db.scalar(
        select(ObjectRelation).where(ObjectRelation.src_object_id == uuid.UUID(w["paper_id"]))
    )
    assert edge is not None
    other_edge = str(uuid.uuid4())

    def change(name: str, body: bytes) -> bytes:
        # 저자 · 그림 · 선의 번호를 받는 쪽이 모르는 것으로 — 식별자(A-1) · 주인과 내용 · 끝과
        # 종류는 그대로. 논문의 참조 · 문서의 링크와 그림도 그 번호를 가리키게 된다.
        raw = (
            body.decode("utf-8", "surrogateescape")
            .replace(w["author_id"], stranger)
            .replace(w["picture_id"], other_picture)
            .replace(str(edge.id), other_edge)
        )
        if name.startswith(package.RELATIONS_DIR):
            raw = raw.replace('"weight":3', '"weight":5')
        if name == package.ATTACHMENTS:
            raw = raw.replace("논문.pdf", "고친 이름.pdf")
        if name.startswith(package.OBJECTS_DIR):
            lines = []
            for line in raw.splitlines():
                row = json.loads(line)
                if row["id"] == stranger:
                    row["label"] = "홍길동(고침)"
                if row["key"] == "P-1":
                    row["properties"]["title"] = "이관의 이론 2판"
                lines.append(json.dumps(row, ensure_ascii=False))
            raw = "\n".join(lines) + "\n"
        return raw.encode("utf-8", "surrogateescape")

    plan = _upload(client, admin, _repack(data, change))
    assert plan["status"] == "done", plan
    result = plan["result"]
    assert result["errors"] == [], result
    assert result["counts"]["objects"] == {"create": 0, "update": 2, "unchanged": 1}, result
    assert result["counts"]["documents"] == {"create": 0, "update": 0, "unchanged": 1}, result
    assert result["counts"]["relations"] == {"create": 0, "update": 1, "unchanged": 0}, result
    assert result["counts"]["attachments"] == {"create": 0, "update": 1, "unchanged": 1}, (
        result
    )
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    assert done["result"]["counts"]["objects"]["updated"] == 2, done["result"]

    db.expire_all()
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None and author.label == "홍길동(고침)"
    assert db.get(ObjectInstance, uuid.UUID(stranger)) is None
    paper = db.get(ObjectInstance, uuid.UUID(w["paper_id"]))
    assert paper is not None
    assert paper.properties["authors"] == [w["author_id"]]
    assert paper.properties["title"] == "이관의 이론 2판"
    document = db.get(ObjectDocument, (paper.id, "body"))
    assert document is not None and w["author_id"] in document.body
    assert stranger not in document.body
    assert w["picture_id"] in document.body and other_picture not in document.body
    db.refresh(edge)
    assert edge.properties == {"weight": 5}
    assert db.get(ObjectRelation, uuid.UUID(other_edge)) is None
    assert db.get(Attachment, uuid.UUID(other_picture)) is None
    pdf = db.get(Attachment, uuid.UUID(w["pdf_id"]))
    assert pdf is not None and pdf.original_name == "고친 이름.pdf"
    applied = client.get(f"/api/jobs/{plan['id']}", headers=admin.headers).json()
    assert applied["applied_by"] == done["id"], applied


def test_같은_번호가_다른_타입이면_충돌이고_아무것도_적용하지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])

    def change(name: str, body: bytes) -> bytes:
        if not name.startswith(package.OBJECTS_DIR):
            return body
        lines = []
        for line in body.decode("utf-8").splitlines():
            row = json.loads(line)
            if row["id"] == w["author_id"]:
                row["type"] = w["paper"]
                row["label"] = "타입이 바뀐 저자"
            lines.append(json.dumps(row, ensure_ascii=False))
        return ("\n".join(lines) + "\n").encode("utf-8")

    broken = _repack(data, change)
    plan = _upload(client, admin, broken)
    assert plan["status"] == "done", plan
    result = plan["result"]
    assert [one["kind"] for one in result["conflicts"]] == ["object_type"], result
    assert result["errors"] and "충돌" in result["errors"][0], result
    refused = client.post(
        f"/api/migration/plans/{plan['id']}/apply",
        json={"workspace_map": {}, "fingerprint": result["fingerprint"]},
        headers=admin.headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == code("JOBS", 11)

    # 서버의 스크립트 길(같은 코드)도 막는다 — 아무것도 바뀌지 않는다.
    from app.modules.migration import applier as applier_module
    from app.shared.errors import Conflict

    me = db.scalar(select(User).where(User.email == admin.email))
    assert me is not None
    with pytest.raises(Conflict) as caught:
        applier_module.apply_package(
            db, me, package.Reader(io.BytesIO(broken)), fingerprint=None, workspace_map={}
        )
    assert caught.value.code == code("MIGRATION", 7)
    db.rollback()
    author = db.get(ObjectInstance, uuid.UUID(w["author_id"]))
    assert author is not None and author.label == "홍길동"


def test_원천이_더_새_판이거나_모르는_형식이면_거절한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])

    def newer(listed: dict[str, Any]) -> None:
        listed["source"]["head"] = "9999_from_the_future"

    failed = _upload(client, admin, _repack(data, manifest=newer))
    assert failed["status"] == "failed", failed
    assert code("MIGRATION", 5) in failed["error"] and "새 판" in failed["error"], failed

    def unknown(listed: dict[str, Any]) -> None:
        listed["format"] = "sp-migration/9"

    failed = _upload(client, admin, _repack(data, manifest=unknown))
    assert failed["status"] == "failed", failed
    assert code("MIGRATION", 2) in failed["error"], failed

    def damaged(name: str, body: bytes) -> bytes:
        return body

    broken = _repack(
        data,
        damaged,
        manifest=lambda listed: listed["entries"].update(
            {package.DEFINITIONS: {"sha256": "0" * 64, "bytes": 1}}
        ),
    )
    failed = _upload(client, admin, broken)
    assert failed["status"] == "failed" and code("MIGRATION", 1) in failed["error"], failed


def test_시스템_관리자만_하고_토큰과_일반_적용_경로로는_안_된다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    for path, kwargs in (
        ("/api/migration/export", {"json": {}}),
        (
            "/api/migration/import",
            {"files": {"file": ("x.zip", io.BytesIO(b"PK"), "application/zip")}},
        ),
        (
            f"/api/migration/plans/{uuid.uuid4()}/apply",
            {"json": {"workspace_map": {}, "fingerprint": "x"}},
        ),
    ):
        refused = client.post(path, headers=member.headers, **kwargs)
        assert refused.status_code == 403, (path, refused.text)

    data = _export(client, admin, w["group"])
    plan = _upload(client, admin, data)
    assert plan["status"] == "done", plan
    # 일반 적용 경로는 이관의 계획을 받지 않는다 — 맞춤표 · 지문이 없다.
    generic = client.post(f"/api/jobs/{plan['id']}/apply", headers=admin.headers)
    assert generic.status_code == 409, generic.text
    assert generic.json()["error"]["code"] == code("JOBS", 33)
    # 토큰은 어떤 범위로도 이 경로를 못 부른다(범위를 등록하지 않았다).
    made = client.post(
        "/api/auth/tokens",
        json={"name": "이관 봇", "scopes": ["read", "objects:write", "ontology:write"]},
        headers=admin.headers,
    )
    assert made.status_code in (200, 201), made.text
    token = {"Authorization": f"Bearer {made.json()['token']}"}
    by_token = client.post(
        f"/api/migration/plans/{plan['id']}/apply",
        json={"workspace_map": {}, "fingerprint": plan["result"]["fingerprint"]},
        headers=token,
    )
    assert by_token.status_code == 403, by_token.text
    # 보낸 지문이 계획의 것이 아니면 409, 없는 부서로 맞추면 422.
    wrong = client.post(
        f"/api/migration/plans/{plan['id']}/apply",
        json={"workspace_map": {}, "fingerprint": "0" * 64},
        headers=admin.headers,
    )
    assert wrong.status_code == 409 and wrong.json()["error"]["code"] == code("MIGRATION", 12)
    nowhere = client.post(
        f"/api/migration/plans/{plan['id']}/apply",
        json={
            "workspace_map": {w["ws_b"]: _uniq("nowhere")},
            "fingerprint": plan["result"]["fingerprint"],
        },
        headers=admin.headers,
    )
    assert nowhere.status_code == 422 and nowhere.json()["error"]["code"] == code(
        "MIGRATION", 13
    )

    kinds = {one["name"]: one for one in client.get("/api/jobs/kinds").json()}
    assert kinds["migration_plan"]["max_file_bytes"] == get_settings().job_migration_max_bytes
    assert kinds["migration_plan"]["two_step"] is True


def test_받는_쪽이_그_사이_바뀌면_적용을_거절한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    data = _export(client, admin, w["group"])
    plan = _upload(client, admin, data)
    assert plan["status"] == "done", plan
    assert plan["result"]["counts"]["objects"]["unchanged"] == 3, plan["result"]
    changed = client.patch(
        f"/api/objects/{w['author']}/{w['author_id']}",
        json={"label": "그 사이 고친 이름"},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text
    done = _apply(client, admin, plan, {})
    assert done["status"] == "failed", done
    assert code("MIGRATION", 8) in done["error"], done


def test_덧붙임_지표_정의와_장표도_옮기고_장표의_주인은_적용한_사람이다(
    client: TestClient,
    admin: Signed,
    db: Session,
    target_db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.modules.metrics.models import MetricDef
    from app.modules.slides.models import Slide, SlideTemplate

    w = _world(client, admin, db)
    metric = client.post(
        "/api/metrics",
        params={"recompute": False},
        json={
            "slug": _uniq("mm"),
            "label": "제목별 논문 수",
            "source_type_slug": w["paper"],
            "spec": {
                "measure": "count",
                "dimensions": [{"name": "title", "address": "properties.title"}],
            },
        },
        headers=admin.headers,
    )
    assert metric.status_code == 201, metric.text
    slug = metric.json()["metric"]["slug"]
    template = client.post(
        "/api/slides/templates",
        json={
            "name": _uniq("이관 틀"),
            "subject_type_slug": w["paper"],
            "rows": 1,
            "cols": 1,
            "areas": [{"key": "note", "title": "의견", "row": 0, "col": 0, "kind": "text"}],
        },
        headers=admin.headers,
    )
    assert template.status_code == 201, template.text
    slide = client.post(
        "/api/slides",
        json={"template_id": template.json()["id"], "subject_id": w["paper_id"]},
        headers=admin.headers,
    )
    assert slide.status_code == 201, slide.text
    # 옛 판이 저장한 정의처럼 기본값 칸이 빠진 모양 — 받는 쪽은 저장하며 채운다. 다시 계획해도
    # 「그대로」 여야 한다(날것으로 견주던 때는 다시 적용할 때마다 「고침」 이었다).
    stored = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert stored is not None
    stored.spec = {
        "measure": "count",
        "dimensions": [{"name": "title", "address": "properties.title"}],
    }
    db.commit()
    data = _export(client, admin, w["group"], extras=["metrics", "slides"])

    monkeypatch.setattr(get_settings(), "filestore_dir", tmp_path / "target-filestore")
    receiver = User(
        email="receiver@example.local",
        password_hash="x",
        display_name="받는 관리자",
        status="active",
        is_system_admin=True,
    )
    target_db.add(receiver)
    target_db.commit()
    plan = planner.analyze(target_db, package.Reader(io.BytesIO(data)))
    assert plan.result["errors"] == [], plan.result
    assert plan.result["counts"]["metrics"]["create"] == 1, plan.result
    assert plan.result["counts"]["slide_templates"]["create"] == 1, plan.result
    assert plan.result["counts"]["slides"]["create"] == 1, plan.result
    target_db.rollback()
    done = applier.apply_package(
        target_db, receiver, package.Reader(io.BytesIO(data)), fingerprint=plan.fingerprint
    )
    target_db.commit()
    assert done["counts"]["metrics"]["created"] == 1, done
    assert slug in done["recompute"]["metrics"], done["recompute"]

    made = target_db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    assert made is not None and made.spec == metric.json()["metric"]["spec"]
    placed = target_db.get(SlideTemplate, uuid.UUID(template.json()["id"]))
    assert placed is not None and placed.created_by_id == receiver.id
    sheet = target_db.get(Slide, uuid.UUID(slide.json()["id"]))
    assert sheet is not None and str(sheet.subject_id) == w["paper_id"]
    assert sheet.author_id == receiver.id and sheet.author_name == "받는 관리자"

    # 받는 쪽에서 계산까지 돌린 뒤에도(계산 기록 · 셀 수가 바뀐다) 정의는 「그대로」.
    from app.modules.metrics import services as metrics_services

    ran = metrics_services.run_recompute(
        target_db, [slug], job_id=None, progress=lambda *_args: None, full=True
    )
    assert not ran.get("failed"), ran
    target_db.commit()
    again = planner.analyze(target_db, package.Reader(io.BytesIO(data)))
    for name in ("metrics", "slide_templates", "slides"):
        section = again.result["counts"][name]
        assert section["create"] == 0 and section["update"] == 0, (name, again.result)
    target_db.rollback()
    second = applier.apply_package(
        target_db, receiver, package.Reader(io.BytesIO(data)), fingerprint=again.fingerprint
    )
    target_db.rollback()
    for name in ("metrics", "slide_templates", "slides"):
        assert second["counts"][name]["created"] == 0, (name, second)
        assert second["counts"][name]["updated"] == 0, (name, second)


def test_지표는_분모가_먼저_들어가고_없는_분모와_순환은_계획이_말한다(
    client: TestClient,
    admin: Signed,
    db: Session,
    target_db: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """slug 차례로 넣던 때는 비율 지표(`aa_…`)가 분모(`zz_…`)보다 먼저 와 「분모 지표가
    없습니다」 로 빠졌고, 계획은 「새로 2」 라고만 말했다(2026-12-05 실측)."""
    from app.modules.metrics.models import MetricDef

    w = _world(client, admin, db)
    tail = uuid.uuid4().hex[:8]
    units, rate = f"zz_units_{tail}", f"aa_rate_{tail}"
    for slug, spec in (
        (units, {"measure": "count"}),
        (rate, {"measure": "count", "denominator": {"metric": units, "time": None}}),
    ):
        made = client.post(
            "/api/metrics",
            params={"recompute": False},
            json={"slug": slug, "label": slug, "source_type_slug": w["paper"], "spec": spec},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
    data = _export(client, admin, w["group"], extras=["metrics"])

    monkeypatch.setattr(get_settings(), "filestore_dir", tmp_path / "target-filestore")
    receiver = User(
        email="receiver@example.local",
        password_hash="x",
        display_name="받는 관리자",
        status="active",
        is_system_admin=True,
    )
    target_db.add(receiver)
    target_db.commit()
    plan = planner.analyze(target_db, package.Reader(io.BytesIO(data)))
    assert plan.result["counts"]["metrics"] == {"create": 2, "update": 0, "unchanged": 0}
    assert not [one for one in plan.result["warnings"] if "지표" in one], plan.result
    target_db.rollback()
    done = applier.apply_package(
        target_db, receiver, package.Reader(io.BytesIO(data)), fingerprint=plan.fingerprint
    )
    target_db.commit()
    assert done["counts"]["metrics"]["created"] == 2, done
    assert not [one for one in done["warnings"] if "지표" in one], done["warnings"]
    made = set(
        target_db.scalars(select(MetricDef.slug).where(MetricDef.slug.in_([units, rate])))
    )
    assert made == {units, rate}

    def edit(change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]) -> bytes:
        def rewrite(name: str, body: bytes) -> bytes:
            if name != package.METRICS:
                return body
            rows = change(json.loads(body))
            return json.dumps(rows, ensure_ascii=False).encode("utf-8")

        return _repack(data, rewrite)

    # 분모가 꾸러미에도 이 설치에도 없다 — 계획이 「넣지 않습니다」 로 말하고 세지 않는다.
    missing = f"nope_{tail}"

    def orphan(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for row in rows:
            if row["slug"] == rate:
                row["spec"]["denominator"]["metric"] = missing
        return rows

    planned = planner.analyze(target_db, package.Reader(io.BytesIO(edit(orphan))))
    assert planned.result["errors"] == [], planned.result
    assert planned.result["counts"]["metrics"]["update"] == 0, planned.result
    assert any(rate in one and missing in one for one in planned.result["warnings"]), planned
    target_db.rollback()

    # 분모가 서로를 가리킨다 — 넣을 차례가 없다(계획의 오류).
    def cycle(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for row in rows:
            if row["slug"] == units:
                row["spec"]["denominator"] = {"metric": rate, "time": None}
        return rows

    looped = planner.analyze(target_db, package.Reader(io.BytesIO(edit(cycle))))
    assert any("순환" in one for one in looped.result["errors"]), looped.result
    target_db.rollback()
