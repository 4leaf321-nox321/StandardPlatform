"""데이터 이관 꾸러미의 적용(ADR 0104 보강, 2026-12-19 코드 점검 J3 · J4).

- **부서 맞춤표는 받는 쪽에 있는 부서도 다른 부서 · 전역으로 보낼 수 있고, 그때도 넣을 자리의
  같은 식별자를 본다**(식별자 범위가 부서인 타입, MIGRATION-0014). 계획은 새 객체를 맞춤 전의
  자리(같은 slug 의 부서, 없으면 전역)에서만 같은 식별자로 맞춰 본다. 예전에는 적용이 받는 쪽에
  **없는** 부서의 맞춤만 다시 보아, 있는 부서를 다른 부서로 보내면 그 부서에 같은 식별자가 둘
  생겼다.
- **연도 줄은 나눠 넣는다** — 객체 1,000개 묶음의 연도를 한 문장에 넣어, 묶음의 연도 줄이
  21,845개를 넘으면(객체당 평균 22해 이상) 바인드 상한(65,535개)에 걸려 적용 전체가 실패했다.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.migration import applier, package, planner
from app.modules.objects.models import ObjectInstance, ObjectYear
from app.modules.ontology.models import ObjectType
from app.modules.workspaces.models import Workspace
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_migration import _apply, _uniq, _upload


def _type(client: TestClient, admin: Signed, **extra: Any) -> str:
    slug = _uniq("mjt")
    got = client.post(
        "/api/ontology/types",
        json={"slug": slug, "label": "시험 항목", "key_policy": "required", **extra},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    return slug


def _object(
    client: TestClient, admin: Signed, kind: str, key: str, workspace: str | None
) -> str:
    got = client.post(
        f"/api/objects/{kind}",
        json={"key": key, "label": f"받는 쪽 {key}", "workspace_slug": workspace},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    return str(got.json()["id"])


def _same_key(db: Session, kind: str, key: str, place: uuid.UUID | None) -> int:
    """그 자리(부서 · 전역)에 살아 있는 같은 식별자의 객체 수."""
    db.expire_all()
    owner = (
        ObjectInstance.owner_workspace_id.is_(None)
        if place is None
        else ObjectInstance.owner_workspace_id == place
    )
    return int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
            .where(
                ObjectType.slug == kind,
                ObjectInstance.key == key,
                ObjectInstance.deleted_at.is_(None),
                owner,
            )
        )
        or 0
    )


def _write(path: Path, objects: list[dict[str, Any]], workspaces: list[str]) -> None:
    """꾸러미를 직접 쓴다 — 정의 없이(받는 쪽의 타입을 쓴다), 객체와 꾸러미 부서만."""
    writer = package.Writer(path)
    writer.write_json(package.WORKSPACES, [{"slug": one, "name": one} for one in workspaces])
    rows = writer.lines(f"{package.OBJECTS_DIR}part-")
    for row in objects:
        rows.write(row)
    rows.close()
    writer.close(
        {
            "format": package.FORMAT,
            "source": {"app_slug": "src", "app_name": "원천", "head": ""},
            "groups": [],
            "files": False,
            "extras": [],
            "counts": {"objects": len(objects)},
        }
    )


def _one_new(tmp_path: Path, kind: str, key: str, workspace: str) -> tuple[bytes, uuid.UUID]:
    """꾸러미 — 그 꾸러미 부서의 새 객체 하나(이 설치에 없는 번호)."""
    fresh = uuid.uuid4()
    path = tmp_path / f"{uuid.uuid4().hex}.zip"
    row = {
        "id": str(fresh),
        "type": kind,
        "key": key,
        "label": f"원천 {workspace} 의 {key}",
        "workspace": workspace,
        "properties": {},
    }
    _write(path, [row], [workspace])
    return path.read_bytes(), fresh


def test_받는_쪽에_있는_부서를_맞춤표로_옮겨도_넣을_자리의_같은_식별자를_본다(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    kind = _type(client, admin, key_scope="workspace")
    rnd, lab, spare = (
        Workspace(slug=_uniq(base), name=name)
        for base, name in (("mjr", "연구"), ("mjl", "연구 실험실"), ("mjs", "빈 팀"))
    )
    db.add_all([rnd, lab, spare])
    db.commit()
    # 받는 쪽의 T-001 은 실험실과 전역에만 있다 — 연구 부서에는 없다.
    _object(client, admin, kind, "T-001", lab.slug)
    _object(client, admin, kind, "T-001", None)
    data, fresh = _one_new(tmp_path, kind, "T-001", rnd.slug)
    plan = _upload(client, admin, data)
    assert plan["status"] == "done", plan
    assert plan["result"]["errors"] == [], plan["result"]
    # 계획은 연구 부서에서만 맞춰 본다 — 없으니 새로.
    assert plan["result"]["counts"]["objects"]["create"] == 1, plan["result"]["counts"]

    for mapping, place, shown in (
        ({rnd.slug: lab.slug}, lab.id, lab.slug),
        ({rnd.slug: None}, None, "전역"),
    ):
        refused = _apply(client, admin, plan, mapping)
        assert refused["status"] == "failed", (mapping, refused)
        assert code("MIGRATION", 14) in refused["error"], (mapping, refused["error"])
        assert f"{kind} T-001({rnd.slug} → {shown})" in refused["error"], refused["error"]
        assert _same_key(db, kind, "T-001", place) == 1, mapping
        assert db.get(ObjectInstance, fresh) is None

    # 같은 식별자가 없는 부서로는 옮길 수 있다 — 있는 부서도 맞춤표를 따른다(새 객체만).
    done = _apply(client, admin, plan, {rnd.slug: spare.slug})
    assert done["status"] == "done", done
    assert done["result"]["workspace_map"][rnd.slug] == spare.slug, done["result"]
    db.expire_all()
    made = db.get(ObjectInstance, fresh)
    assert made is not None and made.owner_workspace_id == spare.id
    assert _same_key(db, kind, "T-001", rnd.id) == 0


def test_받는_쪽에_없는_부서도_같은_식별자가_있는_부서로는_맞추지_않는다(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    kind = _type(client, admin, key_scope="workspace")
    lab = Workspace(slug=_uniq("mjl"), name="연구 실험실")
    db.add(lab)
    db.commit()
    _object(client, admin, kind, "T-002", lab.slug)
    ghost = _uniq("ghost")
    data, fresh = _one_new(tmp_path, kind, "T-002", ghost)
    plan = _upload(client, admin, data)
    assert plan["result"]["errors"] == [], plan["result"]
    refused = _apply(client, admin, plan, {ghost: lab.slug})
    assert refused["status"] == "failed", refused
    assert code("MIGRATION", 14) in refused["error"], refused["error"]
    assert _same_key(db, kind, "T-002", lab.id) == 1
    # 맞추지 않으면 전역으로 간다 — 계획이 전역에서 이미 맞춰 본 자리다.
    done = _apply(client, admin, plan, {})
    assert done["status"] == "done", done
    db.expire_all()
    made = db.get(ObjectInstance, fresh)
    assert made is not None and made.owner_workspace_id is None


def test_연도가_많은_객체도_적용이_바인드_상한에_걸리지_않는다(
    client: TestClient, admin: Signed, db: Session, tmp_path: Path
) -> None:
    kind = _type(client, admin, temporal_kind="yearly")
    years = list(range(2000, 3000))
    # 한 묶음(객체 1,000개 이하)에 연도 줄 24,000개 — 한 문장이면 바인드 72,000개다.
    objects: list[dict[str, Any]] = [
        {
            "id": str(uuid.uuid4()),
            "type": kind,
            "key": f"S-{n:03d}",
            "label": f"규격 {n}",
            "properties": {},
            "years": years,
        }
        for n in range(24)
    ]
    assert len(objects) * len(years) * 3 > 65_535
    path = tmp_path / "연도.zip"
    _write(path, objects, [])
    user = db.scalar(select(User).where(User.email == admin.email))
    assert user is not None
    reader = package.Reader(path)
    try:
        done = applier.apply_package(db, user, reader, fingerprint=None)
        assert done["counts"]["objects"]["created"] == len(objects), done["counts"]
        ids = [uuid.UUID(one["id"]) for one in objects]
        stored = db.scalar(
            select(func.count()).select_from(ObjectYear).where(ObjectYear.object_id.in_(ids))
        )
        assert stored == len(objects) * len(years)
        # 다시 미리 보면 전부 그대로다 — 연도가 다 들어갔다.
        again = planner.analyze(db, reader).result
        assert again["counts"]["objects"] == {
            "create": 0,
            "update": 0,
            "unchanged": len(objects),
        }, again["counts"]
    finally:
        reader.close()
        db.rollback()
