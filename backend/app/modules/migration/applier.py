"""이관 꾸러미의 적용(ADR 0104) — 미리 본 계획 그대로 받는 쪽에 쓴다.

**한 트랜잭션이다**(작업이면 워커가 끝에서 한 번 커밋한다, `docs/작업-워커-설계.md`). 중간에
끊기면 아무것도 안 남고(첨부 파일 본체만 저장소에 남아 고아 정리가 하루 뒤 지운다), 다시
적용하면 처음부터 넣는다. 다 들어간 꾸러미를 다시 적용하면 전부 「그대로」 다 — id · 식별자로
맞춘다.

## 무엇을 쓰나 — 「고침」 은 합치기다

판정은 계획과 같다(`planner.*_decisions`). **꾸러미에 없는 데이터는 지우지 않는다** — 받는
쪽에만 있는 속성 칸 · 별칭 · 연도 · 관계 · 문서 · 첨부는 그대로 남는다. 이미 있는 객체의 소유
부서는 옮기지 않는다(부서 맞춤표는 새 객체에만). 받는 쪽에서 지운 · 합쳐진 객체 · 지운 첨부는
되살리지 않는다.

## 순서

1. 계획을 **다시 세워** 미리 본 지문과 견준다 — 다르면(그 사이 받는 쪽이 바뀜) 거절, 다시 미리
   본다. 부서 맞춤표로 넣을 자리(받는 쪽에 있는 부서를 다른 부서 · 전역으로 보낸 것까지)에 같은
   식별자(부서 범위)가 이미 있으면 거절.
2. 정의 — 정의 가져오기(`importer.apply`)를 **원천 잠금 없이**(`source=""`) 부른다. 되돌릴
   스냅샷을 남긴다.
3. 객체(id 그대로, 맞춘 것은 그 id 로) · 별칭 · 연도 → 관계 → 첨부(파일 본체) → 문서(지금
   본문을 새 판 하나로) → 지표 정의 · 장표.
4. 감사는 **요약 한 줄**(`migration.import`) — 줄마다 남기지 않는다(`audit.quiet`). 만든 사람은
   적용한 관리자, **만든 때는 꾸러미의 것, 고친 때는 적용한 때**(새로 만들거나 고친 줄만 —
   그대로인 줄은 손대지 않는다). 그래야 「지난번 이후 바뀐 것」 으로 따라오는 쪽(코어 API ·
   코어 구독 · 데이터 소스 · 지도 점 표)이 들어온 것을 본다.
5. 파생 자료가 곧 따라오게 — 지표 다시 세기 · 뜻으로 찾기 전부 · 지도 점 표를 넣는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.files.models import Attachment
from app.modules.flows import services as flow_services
from app.modules.migration import package, planner
from app.modules.objects import documents as object_documents
from app.modules.objects.models import (
    ObjectAlias,
    ObjectDocument,
    ObjectDocumentMention,
    ObjectDocumentRevision,
    ObjectInstance,
    ObjectRelation,
    ObjectYear,
)
from app.modules.ontology import importer
from app.modules.slides.models import Slide, SlideTemplate
from app.shared import audit, filestore
from app.shared.batches import any_of
from app.shared.errors import AppError, Conflict, code
from app.shared.text import compare_key

Progress = Callable[[str, int, int], None]

#: 감사 · 스냅샷 · 문서 판의 「까닭」.
REASON = "데이터 이관"
#: 문서 판의 「어디서」 — 판 목록에서 사람이 쓴 판과 가른다.
VIA = "데이터 이관"
#: 연도 줄을 한 문장에 넣는 상한 — 줄마다 바인드 셋(id · 객체 · 해)이라 15,000개다(한 문장의
#: 상한은 65,535개).
YEAR_ROWS = 5000


def _quiet(_stage: str, _done: int, _total: int) -> None:
    return None


def _section() -> dict[str, int]:
    return {"created": 0, "updated": 0, "unchanged": 0}


_DONE = {"create": "created", "update": "updated", "unchanged": "unchanged"}


def workspace_resolver(
    db: Session,
    ctx: planner.Context,
    remaps: planner.Remaps,
    workspace_map: dict[str, str | None],
) -> tuple[Callable[[str | None], uuid.UUID | None], dict[str, str | None]]:
    """**새로 만드는 객체**의 소유 부서 — 맞춤표에 적힌 것은 그대로(`null` 은 전역 — 받는
    쪽에 있는 부서도 다른 부서로 보낼 수 있다), 안 적힌 것은 같은 slug 의 부서, 없으면 전역.
    이미 있는 객체는 제 부서 그대로다(계획이 정한다). 맞춤표의 부서는 이 설치에 있어야 하고,
    맞춤표가 식별자 범위가 부서인 타입의 새 객체를 넣을 자리(부서 · 전역)에 **같은 식별자가
    이미 있으면** 거절한다(같은 자리에 같은 식별자가 둘이 된다). (풀이 함수, 꾸러미 부서마다
    정해진 slug)."""
    unknown = sorted(
        {str(dst) for dst in workspace_map.values() if dst} - set(ctx.target_workspaces)
    )
    if unknown:
        raise Conflict(
            code("MIGRATION", 6),
            "부서 맞춤표의 부서가 이 설치에 없습니다: " + ", ".join(unknown),
            details={"unknown": unknown},
        )

    def resolve(slug: str | None) -> uuid.UUID | None:
        if not slug:
            return None
        if slug in workspace_map:
            target = workspace_map[slug]
            return ctx.target_workspaces[target][0] if target else None
        return ctx.default_workspace(slug)

    # 계획은 새 객체를 맞춤 전의 자리(같은 slug 의 부서, 없으면 전역)에서만 같은 식별자로 맞춰
    # 보았다 — 맞춤표가 **다른 자리**로 보내는 부서는 그 자리에서 다시 본다. 예전에는 받는 쪽에
    # 없는 부서만 다시 보아, 있는 부서를 다른 부서 · 전역으로 보내면 같은 식별자가 둘 생겼다
    # (2026-12-19 점검 J3).
    moved = {
        slug: resolve(slug)
        for slug in workspace_map
        if slug and resolve(slug) != ctx.default_workspace(slug)
    }
    placed, total = planner.placed_key_clashes(db, ctx, moved)
    if total:
        clashes = [
            f"{type_slug} {key}({slug} → {workspace_map.get(slug) or '전역'})"
            for slug, type_slug, key in placed
        ]
        raise Conflict(
            code("MIGRATION", 14),
            "부서 맞춤표에 따라 새 객체가 들어갈 자리(부서 · 전역)에 같은 식별자의 객체가 "
            "이미 있습니다(식별자 범위가 부서인 타입) — 다른 부서를 선택하거나 「맞추지 "
            "않음」 으로 두세요(같은 slug 의 부서, 없으면 전역 — 미리 보기가 확인한 자리로 "
            "갑니다): "
            + ", ".join(clashes[:10])
            + (f" 외 {total - 10}건" if total > 10 else ""),
            details={"clashes": clashes[:100]},
        )

    twins = planner.key_clashes(remaps.key_groups, resolve)
    if twins:
        raise Conflict(
            code("MIGRATION", 16),
            "꾸러미의 새 객체 둘 이상이 같은 자리에 같은 식별자로 들어갑니다(부서 맞춤 후) — "
            f"부서 맞춤표에서 다른 부서를 선택하세요: {', '.join(twins[:10])}"
            + (f" 외 {len(twins) - 10}건" if len(twins) > 10 else ""),
            details={"clashes": twins[:100]},
        )

    chosen: dict[str, str | None] = {}
    for slug in sorted(ctx.workspace_names):
        if slug in workspace_map:
            chosen[slug] = workspace_map[slug] or None
        else:
            chosen[slug] = slug if slug in ctx.target_workspaces else None
    return resolve, chosen


def apply_package(
    db: Session,
    user: User,
    reader: package.Reader,
    *,
    fingerprint: str | None,
    workspace_map: dict[str, str | None] | None = None,
    progress: Progress = _quiet,
) -> dict[str, Any]:
    """꾸러미를 적용한다 — **커밋하지 않는다**(작업은 워커가, 스크립트는 스스로). 결과는 절마다
    `{created, updated, unchanged}`(`counts` 아래)와 `warnings`."""
    analysis = planner.analyze(db, reader, progress)
    if analysis.errors:
        raise Conflict(
            code("MIGRATION", 7),
            "계획에 오류가 있어 적용하지 않습니다 — 미리 보기의 오류를 해결한 뒤 다시 "
            "가져오세요: " + " / ".join(analysis.errors[:5]),
            details={"errors": analysis.errors[:50]},
        )
    if fingerprint and fingerprint != analysis.fingerprint:
        raise Conflict(
            code("MIGRATION", 8),
            "미리 본 뒤 이 설치의 데이터가 바뀌었습니다 — 적용하지 않았습니다. 꾸러미를 다시 "
            "업로드해 미리 보세요.",
            details={"expected_fingerprint": fingerprint},
        )
    ctx, remaps = analysis.context, analysis.remaps
    resolve, chosen = workspace_resolver(db, ctx, remaps, dict(workspace_map or {}))
    warnings = list(analysis.result.get("warnings") or [])
    counts: dict[str, dict[str, int]] = {}
    snapshot_id: uuid.UUID | None = None
    #: 고친 때 — 새로 만들거나 고친 줄에 적는다(한 적용에 한 시각).
    now = datetime.now(UTC)
    audit.quiet(db)
    try:
        if ctx.definitions is not None and analysis.definitions is not None:
            section = _section()
            for change in analysis.definitions.changes:
                section[_DONE.get(change.action, "updated")] += 1
            counts["definitions"] = section
            if section["created"] or section["updated"]:
                progress("정의 적용", 0, 0)
                snapshot_id = importer.take_snapshot(db, user, reason=REASON).id
                applied = importer.apply(
                    db,
                    ctx.definitions,
                    source="",
                    actor=user,
                    reason=REASON,
                    keep_reserved=True,
                )
                if applied.errors:
                    raise Conflict(
                        code("MIGRATION", 9),
                        "정의를 적용하지 못했습니다: " + " / ".join(applied.errors[:5]),
                    )
                db.flush()
                ctx.refresh(db)
        counts["objects"], counts["aliases"] = _objects(
            db, user, ctx, remaps, resolve, now, warnings, progress
        )
        counts["relations"] = _relations(db, user, ctx, remaps, now, progress)
        counts["attachments"] = _attachments(db, user, ctx, remaps, progress)
        counts["documents"] = _documents(db, user, ctx, remaps, now, progress)
        metric_slugs: set[str] = set()
        if reader.has(package.METRICS):
            counts["metrics"] = _metrics(db, user, ctx, warnings, metric_slugs)
        if reader.has(package.SLIDES):
            counts["slide_templates"], counts["slides"] = _slides(
                db, user, ctx, remaps, warnings
            )
    finally:
        audit.quiet(db, False)
    changed = any(
        one["created"] or one["updated"]
        for name, one in counts.items()
        if name not in ("metrics", "slide_templates", "slides")
    )
    source = analysis.result.get("source") or {}
    audit.record(
        db,
        summary=True,
        action="migration.import",
        actor=user,
        target_table="migration",
        target_id=None,
        target_label=f"{source.get('app_name') or source.get('app_slug') or '?'} "
        f"({source.get('exported_at') or ''})",
        changes={
            "source": source,
            "groups": reader.manifest.groups,
            "counts": counts,
            "workspace_map": chosen,
            "fingerprint": analysis.fingerprint,
            "snapshot_id": str(snapshot_id) if snapshot_id else None,
        },
        reason=REASON,
    )
    recompute = catch_up(db, ctx, changed=changed, metric_slugs=metric_slugs)
    progress("마침", 1, 1)
    return {
        "applied": True,
        "format": package.FORMAT,
        "source": source,
        "fingerprint": analysis.fingerprint,
        "counts": counts,
        "workspace_map": chosen,
        "snapshot_id": str(snapshot_id) if snapshot_id else None,
        "recompute": recompute,
        "warnings": warnings,
    }


def _now() -> datetime:
    return datetime.now(UTC)


def _objects(
    db: Session,
    user: User,
    ctx: planner.Context,
    remaps: planner.Remaps,
    resolve: Callable[[str | None], uuid.UUID | None],
    now: datetime,
    warnings: list[str],
    progress: Progress,
) -> tuple[dict[str, int], dict[str, int]]:
    """객체 줄 · 별칭 · 연도 — 바뀐 것만, **더하기만** 한다(받는 쪽에만 있는 별칭 · 연도는
    남는다). 별칭이 같은 타입의 **다른 객체**(꾸러미 밖이거나 꾸러미에서 옮겨 간 것)에 이미
    있으면 그 하나는 건너뛰고 수를 말한다 — 같은 이름이 두 객체의 별칭이면 어느 쪽인지 아무도
    모른다. (객체 셈, 별칭 셈)."""
    out = _section()
    names = _section()
    blocked = 0
    # 상태 흐름(ADR 0121) — 타입마다 한 번 읽는다. 흐름이 있는 타입만 고치기 전 값을 읽는다.
    recorders: dict[uuid.UUID, flow_services.Recorder] = {}

    def flows_of(type_id: uuid.UUID) -> flow_services.Recorder:
        found = recorders.get(type_id)
        if found is None:
            found = flow_services.Recorder(db, type_id, path="migration", user=user)
            recorders[type_id] = found
        return found

    for batch in planner.object_decisions(db, ctx, remaps, resolve, None, progress):
        creates: list[dict[str, Any]] = []
        updates: list[dict[str, Any]] = []
        touched: list[dict[str, Any]] = []
        years: list[dict[str, Any]] = []
        alias_rows: list[dict[str, Any]] = []
        alias_updates: list[dict[str, Any]] = []
        verify_updates: list[dict[str, Any]] = []
        for one in batch:
            if one.action not in _DONE:
                continue
            out[_DONE[one.action]] += 1
            names["unchanged"] += one.unchanged_aliases
            if one.action == "unchanged":
                continue
            type_id = ctx.targets[one.type_slug].id
            if one.action == "create":
                creates.append(
                    {
                        "id": one.target_id,
                        "type_id": type_id,
                        "owner_workspace_id": one.workspace_id,
                        "created_by_id": user.id,
                        "created_at": planner.parse_time(one.row.get("created_at")) or now,
                        "updated_at": now,
                        **one.values,
                    }
                )
            elif one.core:
                updates.append({"id": one.target_id, "updated_at": now, **one.values})
            else:
                # 별칭 · 연도만 더한다 — 그래도 「바뀐 것」 이다(코어 API 가 별칭을 싣는다).
                touched.append({"id": one.target_id, "updated_at": now})
            years.extend(
                {"id": uuid.uuid4(), "object_id": one.target_id, "year": year}
                for year in one.years
            )
            for alias in one.aliases:
                if alias.alias_id is not None:
                    # 이미 있는 별칭 — 메모 · 출처만, 확인은 **이번에 확인이 될 때만** 적는다
                    # (이미 확인된 별칭의 확인한 사람 · 때는 그대로 둔다).
                    change: dict[str, Any] = {
                        "id": alias.alias_id,
                        "source": alias.source,
                        "note": alias.note,
                    }
                    if alias.set_verified:
                        change["verified_by_id"] = user.id
                        change["verified_at"] = alias.verified_at or now
                        verify_updates.append(change)
                    else:
                        alias_updates.append(change)
                    continue
                alias_rows.append(
                    {
                        "id": uuid.uuid4(),
                        "object_id": one.target_id,
                        "type_id": type_id,
                        "kind": alias.kind,
                        "value": alias.value,
                        "norm": compare_key(alias.value)[:200],
                        "source": alias.source,
                        "note": alias.note,
                        "verified_by_id": user.id if alias.set_verified else None,
                        "verified_at": (alias.verified_at or now)
                        if alias.set_verified
                        else None,
                    }
                )
        flowed = _flowed_before(db, batch, ctx, flows_of)
        if creates:
            db.execute(insert(ObjectInstance), creates)
        for group in (updates, touched):
            if group:
                db.execute(update(ObjectInstance), group)
        for one in batch:
            if one.action == "create" or (one.action == "update" and one.core):
                recorder = flows_of(ctx.targets[one.type_slug].id)
                if not recorder.flows or "properties" not in one.values:
                    continue
                recorder.add(
                    one.target_id,
                    flowed.get(one.target_id),
                    one.values["properties"] or {},
                    creating=one.action == "create",
                )
        for recorder in recorders.values():
            recorder.flush()
        # 연도도 나눠 넣는다 — 연도 수에는 상한이 없어, 객체 묶음의 연도를 한 문장에 넣으면
        # 객체당 평균 22해를 넘을 때 바인드가 65,535개를 넘어 적용 전체가 실패했다
        # (2026-12-19 점검 J4).
        for at in range(0, len(years), YEAR_ROWS):
            db.execute(
                pg_insert(ObjectYear)
                .values(years[at : at + YEAR_ROWS])
                .on_conflict_do_nothing(constraint="uq_object_years_object_year")
            )
        for group in (alias_updates, verify_updates):
            if group:
                db.execute(update(ObjectAlias), group)
                names["updated"] += len(group)
        for at in range(0, len(alias_rows), 1000):
            chunk = alias_rows[at : at + 1000]
            made = db.execute(
                pg_insert(ObjectAlias)
                .values(chunk)
                .on_conflict_do_nothing(constraint="uq_object_aliases_value")
                .returning(ObjectAlias.id)
            ).all()
            names["created"] += len(made)
            blocked += len(chunk) - len(made)
    if blocked:
        warnings.append(
            f"별칭 {blocked:,}개는 같은 타입의 다른 객체가 이미 쓰고 있어 추가하지 않았습니다"
        )
    return out, names


def _flowed_before(
    db: Session,
    batch: list[planner.ObjectDecision],
    ctx: planner.Context,
    flows_of: Callable[[uuid.UUID], flow_services.Recorder],
) -> dict[uuid.UUID, dict[str, Any]]:
    """고칠 객체 중 상태 흐름이 있는 타입의 것 — 고치기 전 속성(질의 하나, 없으면
    질의 없음)."""
    ids = [
        one.target_id
        for one in batch
        if one.action == "update"
        and one.core
        and "properties" in one.values
        and flows_of(ctx.targets[one.type_slug].id).flows
    ]
    if not ids:
        return {}
    found = db.execute(
        select(ObjectInstance.id, ObjectInstance.properties).where(ObjectInstance.id.in_(ids))
    )
    return {object_id: dict(properties or {}) for object_id, properties in found}


def _relations(
    db: Session,
    user: User,
    ctx: planner.Context,
    remaps: planner.Remaps,
    now: datetime,
    progress: Progress,
) -> dict[str, int]:
    """관계 — 새 선은 만든 때를 꾸러미의 것으로, 고친 선은 속성을 **합쳐**(받는 쪽에만 있는
    칸은 남긴다) 쓴다. 고친 때는 적용한 때.

    묶음마다 기간이 그대로인 고침 → **기간을 바꾸는 고침(줄 차례대로 하나씩)** → 새 선 차례로
    쓴다. 판정이 그 차례로 앞의 결과를 보고 겹침을 걸렀으니(`planner.relation_decisions`),
    같은 차례로 써야 줄이기 전의 기간과 새 선이 잠깐이라도 겹쳐 배제 제약
    (`ex_object_relations_period`)이 적용 전체를 거절하는 일이 없다(2026-12-19 점검 J2)."""
    out = _section()
    # 개수 제약을 셀 끝은 판정이 세기 전에 잠근다(`lock_ends` — 화면의 관계 추가와 같은 잠금).
    for batch in planner.relation_decisions(db, ctx, remaps, None, progress, lock_ends=True):
        creates: list[dict[str, Any]] = []
        plain: list[dict[str, Any]] = []
        pinned: list[dict[str, Any]] = []
        moved: list[dict[str, Any]] = []
        for one in batch:
            if one.action not in _DONE:
                continue
            out[_DONE[one.action]] += 1
            if one.action == "unchanged":
                continue
            row = one.row
            values: dict[str, Any] = {
                "properties": one.properties,
                "evidence_note": str(row.get("evidence_note") or "")[:500],
                "valid_from": one.valid_from,
                "valid_to": one.valid_to,
                "updated_at": now,
            }
            pins = {
                "pinned_revision": row.get("pinned_revision"),
                "pinned_at": planner.parse_time(row.get("pinned_at")),
            }
            if one.action == "create":
                creates.append(
                    {
                        "id": one.target_id,
                        "src_object_id": one.src,
                        "dst_object_id": one.dst,
                        "relation": str(row.get("relation") or ""),
                        "created_by_id": user.id,
                        "created_at": planner.parse_time(row.get("created_at")) or now,
                        **values,
                        **pins,
                    }
                )
            elif pins["pinned_revision"] is None and pins["pinned_at"] is None:
                # 고정이 비어 온 선 — 받는 쪽 트리거가 박은 것을 그대로 둔다.
                (moved if one.moved else plain).append({"id": one.target_id, **values})
            else:
                (moved if one.moved else pinned).append(
                    {"id": one.target_id, **values, **pins}
                )
        for group in (plain, pinned):
            if group:
                db.execute(update(ObjectRelation), group)
        for change in moved:
            # 하나씩 — 칸이 다른 줄을 한 번에 넘기면 칸 모양마다 따로 모아 차례가 섞인다.
            db.execute(update(ObjectRelation), [change])
        if creates:
            db.execute(insert(ObjectRelation), creates)
    return out


def _file_body(ctx: planner.Context, entry: str, sha: str, declared: int) -> Any:
    """꾸러미의 파일 본체를 저장소로 — 밝힌 크기(첨부 줄의 `size_bytes`)까지만 푼다(zip 폭탄).
    sha256 이 이름과 다르면 깨진 꾸러미다."""
    cap = get_settings().job_migration_max_bytes
    limit = min(declared, cap) if declared > 0 else cap
    with ctx.reader.open_limited(entry, limit) as handle:
        stored = filestore.save(handle)
    if stored.sha256 != sha:
        raise package.damaged(f"첨부 파일 {sha} 의 내용이 이름(sha256)과 다릅니다")
    return stored


def _attachments(
    db: Session,
    user: User,
    ctx: planner.Context,
    remaps: planner.Remaps,
    progress: Progress,
) -> dict[str, int]:
    """첨부 — id 그대로(문서의 `photo:<id>` 가 그대로 산다). 본체는 꾸러미에서 저장소로 흘려
    옮기고(내용 주소라 같은 것은 한 번), 이미 있는 첨부의 본체가 저장소에서 사라졌으면 꾸러미의
    것으로 되살린다. 부서는 주인 객체의 부서."""
    out = _section()
    for batch in planner.attachment_decisions(db, ctx, remaps, None, progress):
        owners = list({one.owner_id for one in batch})
        workspace_of = {
            row.id: row.owner_workspace_id
            for row in db.execute(
                select(ObjectInstance.id, ObjectInstance.owner_workspace_id).where(
                    any_of(ObjectInstance.id, owners)
                )
            )
        }
        creates: list[dict[str, Any]] = []
        updates: list[dict[str, Any]] = []
        for one in batch:
            if one.action not in _DONE:
                continue
            out[_DONE[one.action]] += 1
            row = one.row
            sha = str(row["sha256"])
            declared = int(row.get("size_bytes") or 0)
            names = {
                "owner_field": row.get("owner_field"),
                "original_name": str(row.get("original_name") or "이름없음")[:255],
                "content_type": str(row.get("content_type") or "application/octet-stream")[
                    :120
                ],
            }
            if one.action == "update":
                values: dict[str, Any] = {"id": one.target_id, **names}
                if one.restore and one.entry is not None:
                    stored = _file_body(ctx, one.entry, sha, declared)
                    values["relative_path"] = stored.relative_path
                updates.append(values)
                continue
            if one.action != "create":
                continue
            size = declared
            relative = planner.stored_path(sha)
            if one.entry is not None:
                stored = _file_body(ctx, one.entry, sha, declared)
                relative, size = stored.relative_path, stored.size
            creates.append(
                {
                    "id": one.target_id,
                    "owner_table": "objects",
                    "owner_id": one.owner_id,
                    "workspace_id": workspace_of.get(one.owner_id),
                    "media": row.get("media"),
                    "width": row.get("width"),
                    "height": row.get("height"),
                    "sha256": sha,
                    "size_bytes": size,
                    "relative_path": relative,
                    "uploaded_by_id": user.id,
                    "created_at": planner.parse_time(row.get("created_at")) or _now(),
                    **names,
                }
            )
        if creates:
            db.execute(insert(Attachment), creates)
        for values in updates:
            db.execute(update(Attachment), [values])
    return out


_DOCUMENT_ROWS = (
    ObjectInstance,
    ObjectDocument,
    ObjectDocumentRevision,
    ObjectDocumentMention,
)


def _documents(
    db: Session,
    user: User,
    ctx: planner.Context,
    remaps: planner.Remaps,
    now: datetime,
    progress: Progress,
) -> dict[str, int]:
    """문서 — 지금 본문을 **새 판 하나로** 쓴다(`documents.write_body` — 판 · 언급의 셈이
    화면의 저장과 같다). 받는 쪽의 앞 본문은 지난 판으로 남는다. 꾸러미의 지난 판은 옮기지
    않는다. 객체 · 문서의 고친 때는 적용한 때."""
    out = _section()
    for batch in planner.document_decisions(db, ctx, remaps, None, progress):
        held = {id(one) for one in db.identity_map.values()}
        for one in batch:
            if one.action not in _DONE:
                continue
            out[_DONE[one.action]] += 1
            if one.action == "unchanged":
                continue
            owner = db.get(ObjectInstance, one.object_id)
            if owner is None:  # 계획이 본 객체다 — 같은 트랜잭션이라 없을 수 없다
                continue
            object_documents.write_body(
                db, user, owner, one.key, one.body, note=REASON, via=VIA, touched_at=now
            )
        db.flush()
        # 다음 묶음이 메모리를 그대로 쓰게 — **이 묶음이 불러온** 객체 · 문서 · 판 · 언급을
        # 세션에서 뗀다(부르는 쪽이 이미 쥐고 있던 것은 그대로 둔다).
        for loaded in list(db.identity_map.values()):
            if isinstance(loaded, _DOCUMENT_ROWS) and id(loaded) not in held:
                db.expunge(loaded)
    return out


def _metrics(
    db: Session,
    user: User,
    ctx: planner.Context,
    warnings: list[str],
    touched: set[str],
) -> dict[str, int]:
    """지표 정의 — 지표 화면과 같은 길(`metrics.services.create` · `update`)로, 계획이 통과할
    때만. 못 세운 지표는 건너뛰고 까닭을 말한다(나머지는 넣는다)."""
    from app.modules.metrics import services as metrics_services
    from app.modules.metrics.models import MetricDef
    from app.modules.metrics.schemas import MetricIn, MetricPatch

    out = _section()
    # **가리켜지는 지표(분모)가 먼저** 오는 차례다(`planner.metric_order`). 넣을 수 없는 것
    # (`skip`)은 계획이 이미 경고로 말했다.
    for row, action in planner.metric_decisions(db, ctx):
        if action == "skip":
            continue
        if action == "unchanged":
            out["unchanged"] += 1
            continue
        slug = str(row.get("slug"))
        try:
            with db.begin_nested():
                if action == "create":
                    made = metrics_services.create(
                        db,
                        user,
                        MetricIn.model_validate(
                            {
                                name: row.get(name)
                                for name in (
                                    "slug",
                                    "label",
                                    "description",
                                    "source_type_slug",
                                    "spec",
                                    "interval_hours",
                                    "is_active",
                                )
                            }
                        ),
                    )
                    made.created_at = planner.parse_time(row.get("created_at")) or _now()
                else:
                    metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
                    assert metric is not None
                    source = ctx.target_slug_of.get(metric.source_type_id)
                    if source != row.get("source_type_slug"):
                        warnings.append(
                            f"지표 {slug}: 원천 타입이 다릅니다(이 설치 {source} · 꾸러미 "
                            f"{row.get('source_type_slug')}) — 건너뜁니다"
                        )
                        continue
                    metrics_services.update(
                        db,
                        user,
                        metric,
                        MetricPatch.model_validate(
                            {
                                name: row.get(name)
                                for name in (
                                    "label",
                                    "description",
                                    "spec",
                                    "interval_hours",
                                    "is_active",
                                )
                            }
                        ),
                    )
        except (AppError, ValidationError) as caught:
            message = caught.message if isinstance(caught, AppError) else str(caught)[:300]
            warnings.append(f"지표 {slug}: 넣지 못했습니다 — {message}")
            continue
        touched.add(slug)
        out["created" if action == "create" else "updated"] += 1
    return out


def _slides(
    db: Session,
    user: User,
    ctx: planner.Context,
    remaps: planner.Remaps,
    warnings: list[str],
) -> tuple[dict[str, int], dict[str, int]]:
    """장표 틀 · 장표 — 틀은 장표 화면과 같은 세워 보기(`slides.services.validate`)를 거친다.
    주인(작성자)은 적용한 관리자다 — 계정을 옮기지 않는다."""
    from app.modules.slides import services as slides_services
    from app.modules.slides.schemas import TemplateIn

    template_out = _section()
    slide_out = _section()
    templates, slides = planner.slide_decisions(db, ctx, remaps)
    for row, action in templates:
        if action == "skip":
            continue
        if action == "unchanged":
            template_out["unchanged"] += 1
            continue
        tid = planner.parse_uuid(row.get("id"), "장표 틀")
        try:
            with db.begin_nested():
                subject = slides_services.validate(
                    db,
                    TemplateIn.model_validate(
                        {
                            name: row.get(name)
                            for name in (
                                "name",
                                "description",
                                "subject_type_slug",
                                "rows",
                                "cols",
                                "areas",
                            )
                        }
                    ),
                )
                values = {
                    "name": str(row.get("name")),
                    "description": str(row.get("description") or ""),
                    "subject_type_id": subject.id,
                    "rows": int(row.get("rows") or 1),
                    "cols": int(row.get("cols") or 1),
                    "areas": list(row.get("areas") or []),
                    "updated_at": planner.parse_time(row.get("updated_at")) or _now(),
                }
                if action == "create":
                    db.add(
                        SlideTemplate(
                            id=tid,
                            created_by_id=user.id,
                            created_at=planner.parse_time(row.get("created_at")) or _now(),
                            **values,
                        )
                    )
                else:
                    found = db.get(SlideTemplate, remaps.templates.get(tid, tid))
                    assert found is not None
                    for name, value in values.items():
                        setattr(found, name, value)
                db.flush()
        except (AppError, ValidationError) as caught:
            message = caught.message if isinstance(caught, AppError) else str(caught)[:300]
            warnings.append(f"장표 틀 {row.get('name')}: 넣지 못했습니다 — {message}")
            continue
        template_out["created" if action == "create" else "updated"] += 1
    for row, action in slides:
        if action == "skip":
            continue
        if action == "unchanged":
            slide_out["unchanged"] += 1
            continue
        sid = planner.parse_uuid(row.get("id"), "장표")
        template = planner.parse_uuid(row.get("template_id"), "장표 틀")
        template = remaps.templates.get(template, template)
        if db.get(SlideTemplate, template) is None:
            warnings.append(f"장표 {row.get('title')}: 틀이 없어 건너뜁니다")
            continue
        content = planner.slide_content(row.get("content") or {}, remaps)
        sheet: dict[str, Any] = {
            "template_id": template,
            "subject_id": planner.slide_subject(db, row, remaps),
            "title": str(row.get("title") or "")[:200],
            "content": content,
            "edited_at": planner.parse_time(row.get("edited_at")),
        }
        if action == "create":
            db.add(
                Slide(
                    id=sid,
                    author_id=user.id,
                    author_name=(user.display_name or user.email)[:100],
                    created_at=planner.parse_time(row.get("created_at")) or _now(),
                    **sheet,
                )
            )
        else:
            slide = db.get(Slide, sid)
            assert slide is not None
            # 영역 글은 **합친다** — 꾸러미에 없는 영역의 글은 받는 쪽 그대로.
            sheet["content"] = {**dict(slide.content or {}), **content}
            for name, value in sheet.items():
                setattr(slide, name, value)
        slide_out["created" if action == "create" else "updated"] += 1
    db.flush()
    return template_out, slide_out


def catch_up(
    db: Session, ctx: planner.Context, *, changed: bool, metric_slugs: set[str]
) -> dict[str, Any]:
    """파생 자료가 따라오게 — **작업 본문에서 넣는다**(워커에는 이벤트 리스너가 없다, ADR
    0013).

    - 지표: 꾸러미 타입을 원천으로 쓰는 켠 지표 · 들여온 지표를 **전량으로** 다시
      센다(`migration` 까닭) — 꾸러미의 만든 때가 옛 기간에 걸쳐 있어 바뀐 기간만으로는
      모자란다.
    - 뜻으로 찾기: 대상 타입이 있으면 「전부」 한 차례(해시로 맞춘다 — 같은 글은 다시 안
    바꾼다).
    - 지식 그래프 지도: 점 표의 「마지막 맞춤」 을 비운다 — 다음 집계(한 시간 안)가 통째로 다시
      채운다(한꺼번에 많이 들어온다 — 바뀐 것만 맞추는 길보다 낫다). 새 기준정보는 밤의
      덧붙임이 놓는다.
    - 검색은 따로 할 것이 없다(색인이 표에 붙어 있다)."""
    out: dict[str, Any] = {"metrics": [], "semantic": False, "graph_map": False}
    if not changed and not metric_slugs:
        return out
    from app.modules.graph.models import MapCounted
    from app.modules.metrics import services as metrics_services
    from app.modules.metrics.models import MetricDef
    from app.modules.semantic import services as semantic_services
    from app.shared import embedding

    type_ids = [ctx.targets[slug].id for slug in ctx.ref_keys if slug in ctx.targets]
    picked = select(MetricDef).where(MetricDef.is_active.is_(True))
    if changed:
        picked = picked.where(
            any_of(MetricDef.source_type_id, type_ids) | MetricDef.slug.in_(metric_slugs)
        )
    else:
        picked = picked.where(MetricDef.slug.in_(metric_slugs))
    for metric in db.scalars(picked.order_by(MetricDef.slug)):
        metrics_services.enqueue_recompute(db, metric, user=None, reason="migration")
        out["metrics"].append(metric.slug)
    if changed and embedding.enabled() and semantic_services.target_ids(db):
        out["semantic"] = (
            semantic_services.enqueue(db, full=True, reason="migration", user=None) is not None
        )
    if changed:
        done = db.execute(update(MapCounted).values(points_at=None))
        out["graph_map"] = bool(getattr(done, "rowcount", 0))
    return out
