"""묶음 가져오기 — **정의 · 객체 · 관계를 한 트랜잭션으로.**

로컬 정제 도구(`pipeline/`)가 AI 로 만든 결과물을 사람이 검토하고 넣는 자리다.

## 왜 한 번에 미리 보나

정의 가져오기와 객체 가져오기가 따로면, 새 타입에 넣을 객체의 계획은 **정의를 적용한 뒤에야**
볼 수 있다. 그러면 검토가 둘로 쪼개지고, 두 번째 검토에서 틀린 것을 찾았을 때 정의는 이미
들어가 있다.

## 어떻게 — 바깥 트랜잭션 하나

기존 서비스(정의 가져오기 · 객체 · 관계)를 **그대로** 부른다. 규칙을 새로 적지 않는다 — 두 벌이
되면 「묶음으로는 되는데 파일로는 안 되는」 상태가 생긴다. 그 서비스들은 저마다 커밋하므로,
바깥 트랜잭션 안에서 세션을 `create_savepoint` 로 열어 **그 커밋을 세이브포인트로 만든다.**
미리 보기는 끝에 전부 롤백하고, 적용은 한 곳이라도 오류면 롤백한다.

**바깥에 알리는 것(웹훅 · 지켜보기 알림)은 모았다가 진짜 커밋 뒤에만** 내보낸다
(`events.hold`). 안 그러면 미리 보기가 일어나지 않은 변경을 알린다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import engine
from app.modules.accounts.models import User
from app.modules.bundles import evidence, journal
from app.modules.bundles import tombstones as graves
from app.modules.bundles.schemas import BatchOut, BundleIn, BundleOut, DocumentPlanOut
from app.modules.objects import access, bulk, keylock, misses
from app.modules.objects import documents as object_documents
from app.modules.objects.models import ObjectDocument, ObjectInstance
from app.modules.objects.schemas import ImportPlanOut as RowsPlanOut
from app.modules.objects.schemas import ImportRowOut
from app.modules.objects.services import properties_of
from app.modules.ontology import importer, managed, planview, similar
from app.modules.ontology.models import ObjectType
from app.modules.ontology.schemas import ChangeOut
from app.modules.ontology.schemas import ImportPlanOut as SchemaPlanOut
from app.modules.workspaces.models import Workspace
from app.shared import audit, events
from app.shared.errors import AppError, code
from app.shared.permissions import resolve_owner_workspace

log = logging.getLogger(__name__)


@dataclass
class Batch:
    type_slug: str
    plan: bulk.Plan | None
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and self.plan is not None and self.plan.ok


#: 묶음이 쓴 문서 판의 「어디서」 — 판 목록에서 사람이 쓴 판과 가른다.
BUNDLE_VIA = "묶음 가져오기"


def _note_unfound(
    db: Session, bundle: BundleIn, batches: list[Batch], types: dict[str, ObjectType]
) -> tuple[str, Counter[tuple[str, str]]]:
    """**못 찾아 비운 참조 칸의 코드를 별칭 후보로**(ADR 0119) — 적용할 때만
    (`missing_refs=blank`). 코드마다 이 묶음에서 그것을 가리킨 줄 수로 덮는다 — 같은 파일을
    매일 다시 올려도 수가 불지 않는다. 이 원천이 전에 남긴 코드는 **이제 찾히는 것만** 뺀다
    (묶음은 한 번에 일부만 보낸다). (원천 이름, 코드마다 줄 수).

    여기서는 세기만 하고, 적는 것은 묶음이 **커밋한 뒤에** 따로 연 짧은 세션으로 한다(`run` →
    `misses.record_sources`) — 이 트랜잭션 안에서 적던 때는 그 줄 잠금이 관계 · 문서 단계가
    끝날 때까지 남아, 그 후보를 「연결」 하는 사람과 같은 코드를 못 찾은 동기화가 몇 분씩
    멈췄다(2026-12-19 점검). 실패해도 묶음은 그대로다."""
    codes: Counter[tuple[str, str]] = Counter()
    for one in batches:
        object_type = types.get(one.type_slug)
        if one.plan is None or object_type is None or not one.plan.missed:
            continue
        # 타입마다 따로 센다 — 속성 키는 타입마다라 같은 키가 다른 것을 가리킬 수 있다.
        codes.update(
            misses.unfound_codes(properties_of(db, object_type.id), one.plan.missed.values())
        )
    origin = bundle.origin
    name = misses.bundle_origin(
        bundle.source,
        origin.system if origin is not None else "",
        origin.pipeline if origin is not None else "",
    )
    return name, codes


@dataclass
class DocumentPlan:
    type_slug: str
    key: str
    property: str
    action: str
    chars: int
    digest: str
    message: str = ""
    workspace_slug: str = ""


@dataclass
class Outcome:
    ontology: importer.Plan | None = None
    objects: list[Batch] = field(default_factory=list)
    relations: list[Batch] = field(default_factory=list)
    tombstones: bulk.Plan | None = None
    """허브에서 사라진 것 — 사용 중지 · 합치기 · 끊기."""
    documents: list[DocumentPlan] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    snapshot_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    """적용한 판의 번호 — 되돌릴 자리(`bundles/undo.py`)."""
    applied: bool = False
    unfound: tuple[str, Counter[tuple[str, str]]] | None = None
    """못 찾아 비운 참조 칸의 코드(원천 이름, 코드마다 줄 수) — 커밋한 뒤에 별칭 후보로 적는다
    (`_note_unfound`)."""

    @property
    def ok(self) -> bool:
        if self.errors or (self.ontology is not None and self.ontology.errors):
            return False
        if self.tombstones is not None and not self.tombstones.ok:
            return False
        if any(one.action == "error" for one in self.documents):
            return False
        return all(one.ok for one in [*self.objects, *self.relations])

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {
            "ontology_changes": len(
                [
                    c
                    for c in (self.ontology.changes if self.ontology else [])
                    if c.action != "unchanged"
                ]
            )
        }
        for name, batches in (("objects", self.objects), ("relations", self.relations)):
            for one in batches:
                for action, count in (one.plan.counts if one.plan else {}).items():
                    out[f"{name}_{action}"] = out.get(f"{name}_{action}", 0) + count
                if one.error:
                    out[f"{name}_error"] = out.get(f"{name}_error", 0) + 1
        for action, count in (self.tombstones.counts if self.tombstones else {}).items():
            if count:
                out[f"tombstones_{action}"] = count
        for doc in self.documents:
            out[f"documents_{doc.action}"] = out.get(f"documents_{doc.action}", 0) + 1
        return out


def run(
    user: User,
    bundle: BundleIn,
    *,
    max_rows: int = bulk.MAX_ROWS,
    on_progress: bulk.Progress = None,
    before_commit: Callable[[Outcome], None] | None = None,
    commit_check: Callable[[Session], None] | None = None,
    keep_reserved: bool = False,
) -> Outcome:
    """미리 보기(`apply` 거짓)는 늘 롤백, 적용은 **전부 괜찮을 때만** 커밋.

    `before_commit` 은 적용 직전에 결과를 보는 자리다 — 워커가 미리 본 지문과 견준다.
    거기서 예외가 나면 롤백된다.

    `commit_check` 는 바깥 트랜잭션을 **커밋하기 바로 앞**, 그 트랜잭션 안에서 부른다 — 워커가
    「아직 이 작업을 쥐었나」 를 본다(`jobs/services.still_mine`). 거기서 잡은 잠금은 이
    커밋까지 쥐므로 사이에 아무것도 끼우지 않는다. 예외면 롤백된다."""
    connection = engine.connect()
    outer = connection.begin()
    db = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )
    events.hold(db)
    outcome = Outcome()
    try:
        if bundle.apply:
            # **넣으면서 되돌릴 것을 적는다.** 미리 보기에는 안 켠다(아무것도 안 바뀐다).
            # 백필은 `audit="summary"` 로 도니 줄마다의 감사 기록으로는 되돌릴 수 없다 —
            # 그것이 이 기록이 따로 있는 이유다.
            journal.start(
                db,
                user,
                source=bundle.source,
                label=_label_of(bundle),
                origin=bundle.origin.model_dump() if bundle.origin else None,
            )
        _stages(
            db,
            user,
            bundle,
            outcome,
            max_rows=max_rows,
            on_progress=on_progress,
            keep_reserved=keep_reserved,
        )
        if bundle.apply and outcome.ok and before_commit is not None:
            before_commit(outcome)
        if bundle.apply and outcome.ok:
            audit.record(
                db,
                # 묶음 한 줄 — `audit="summary"` 로 줄마다 남기기를 멈춰도 이것은 남는다.
                summary=True,
                action="bundle.import",
                actor=user,
                target_table="bundles",
                target_id=None,
                target_label=", ".join(sorted({b.type_slug for b in outcome.objects}))
                or "정의",
                changes={
                    **outcome.counts,
                    **({"source": bundle.source} if bundle.source else {}),
                    # 줄마다 남기지 않은 묶음 — 「AI 활용 현황」 이 이 줄의 수로 센다
                    # (ADR 0115).
                    **({"audit": "summary"} if bundle.audit == "summary" else {}),
                },
            )
            outcome.run_id = journal.finish(db, counts=outcome.counts)
            if commit_check is not None:
                commit_check(db)
            db.commit()
            outer.commit()
            outcome.applied = True
            events.release(db, _summary_event(user, bundle, outcome))
        else:
            journal.drop(db)
            events.drop_held(db)
            outer.rollback()
    except Exception:
        journal.drop(db)
        events.drop_held(db)
        outer.rollback()
        raise
    finally:
        db.close()
        connection.close()
    if not outcome.applied:
        # 롤백된 스냅샷을 가리키면 없는 되돌릴 자리를 약속하는 것이다.
        outcome.snapshot_id = None
    elif outcome.unfound is not None:
        # 못 찾은 코드는 커밋한 **뒤에** 따로 연 짧은 세션으로(`_note_unfound`).
        name, codes = outcome.unfound
        misses.record_sources(name, codes, settle="known")
    return outcome


def _label_of(bundle: BundleIn) -> str:
    """이 판을 목록에서 알아보는 줄 — 들어간 타입들."""
    slugs = sorted(
        {one.type_slug for one in bundle.objects} | {one.type_slug for one in bundle.relations}
    )
    if not slugs:
        return "정의" if bundle.ontology is not None else "사라진 것"
    return ", ".join(slugs)


def _summary_event(
    user: User, bundle: BundleIn, outcome: Outcome
) -> events.ChangeEvent | None:
    """`events="summary"` 면 **묶음 한 건**으로 알린다 — 아니면 None(줄마다 그대로)."""
    if bundle.events != "summary":
        return None
    return events.ChangeEvent(
        action="bundle.import",
        target_table="bundles",
        target_id=None,
        target_label=", ".join(sorted({one.type_slug for one in outcome.objects})) or "정의",
        workspace_id=None,
        actor_id=user.id,
        actor_label=user.display_name or user.email,
        actor_client=None,
        actor_token=None,
        changes=dict(outcome.counts),
    )


def _pending_of(bundle: BundleIn) -> dict[str, set[str]]:
    """이 묶음이 **만들** 것의 식별자 · 이름 — 타입마다.

    가벼운 미리 보기(`preview="plan"`)가 쓴다. 그것을 가리키는 칸 · 끝점은 지금 없어도
    오류가 아니다 — 적용할 때 앞 단계가 만든다.
    """
    out: dict[str, set[str]] = {}
    for batch in bundle.objects:
        for row in batch.rows:
            if not isinstance(row, dict):
                continue
            for name in ("key", "label"):
                value = str(row.get(name) or "").strip()
                if value:
                    out.setdefault(batch.type_slug, set()).add(value)
    return out


def _stages(
    db: Session,
    user: User,
    bundle: BundleIn,
    out: Outcome,
    *,
    max_rows: int = bulk.MAX_ROWS,
    on_progress: bulk.Progress = None,
    keep_reserved: bool = False,
) -> None:
    if bundle.source and not user.is_system_admin:
        out.errors.append(
            f"받은 묶음(source={bundle.source})은 시스템 관리자만 넣습니다 — "
            "허브의 것을 고칠 수 있는 길이라서다."
        )
        return
    if bundle.apply:
        # **넣을 타입을 처음에 한꺼번에, 번호 차례로 잡는다**(`keylock.hold_types`). 묶음은
        # 바깥 트랜잭션 하나라 타입마다 잡은 잠금이 끝까지 간다 — 묶음의 차례대로 잡으면 반대
        # 차례로 잡는 옮기기 · 다른 묶음과 서로 기다렸고, 정의 단계의 종류 변경이 줄을 먼저
        # 잠근 뒤 객체 단계가 타입을 기다려 그 줄을 기다리는 고치기와 엇갈렸다(2026-12-06
        # 검토). 정의 단계보다 앞이라 줄 잠금보다 늘 먼저다.
        wanted = {batch.type_slug for batch in bundle.objects}
        if wanted:
            keylock.hold_types(
                db, db.scalars(select(ObjectType).where(ObjectType.slug.in_(wanted)))
            )
    if bundle.ontology is not None:
        if not user.is_system_admin:
            out.errors.append(
                "정의(ontology)가 든 묶음은 시스템 관리자만 넣습니다 — 정의를 빼고 보내거나 "
                "시스템 관리자에게 맡기세요."
            )
            return
        if bundle.apply:
            out.snapshot_id = importer.take_snapshot(db, user, reason="묶음 가져오기").id
        try:
            planned = importer.apply(
                db,
                bundle.ontology,
                source=bundle.source,
                actor=user,
                reason="묶음 가져오기",
                keep_reserved=keep_reserved,
            )
        except ValueError as caught:
            out.errors.append(f"정의: {caught}")
            return
        except AppError as caught:
            # 모양이 틀린 정의(목록 자리의 글자 · 숫자 slug)는 422 로 거절된다 — 묶음에서는
            # 작업 전체를 실패로 끝내지 않고 정의의 오류로 보인다(바깥이 롤백한다).
            out.errors.append(f"정의: {caught.message}")
            return
        out.ontology = planned
        if not bundle.apply:
            # **미리 보기는 비슷한 정의를 함께 말한다**(ADR 0091) — 정의 가져오기와 같다.
            found = similar.check(db, bundle.ontology, planned.changes)
            planned.warnings.extend(found.lines())
        if planned.errors:
            # **정의가 안 서면 객체를 맞춰 볼 수 없다** — 거기서 멈추고 정의의 오류를 보인다.
            return
        if bundle.apply and out.snapshot_id is not None:
            audit.record(
                db,
                action="ontology.import",
                actor=user,
                target_table="ontology_snapshots",
                target_id=out.snapshot_id,
                target_label="묶음 가져오기",
            )
        # 뒤 단계가 새 정의를 보게 한다 — 이 세션은 스스로 flush 하지 않는다.
        db.flush()

    # **가벼운 미리 보기**인가 — 적용이 아니고, 부르는 쪽이 계획만 보자고 했을 때.
    light = not bundle.apply and bundle.preview == "plan"
    pending = _pending_of(bundle) if light else None
    if bundle.audit == "summary":
        # **줄마다 남기지 않는다** — 아래 `bundle.import` 한 줄이 무엇이 몇 건인지 말한다.
        audit.quiet(db)

    types = {row.slug: row for row in db.scalars(select(ObjectType))}
    for batch in bundle.objects:
        object_type = types.get(batch.type_slug)
        if object_type is None:
            out.objects.append(
                Batch(batch.type_slug, None, f"타입을 찾을 수 없습니다: {batch.type_slug}")
            )
            continue
        proofs = evidence.of_batch(batch.sources, len(batch.rows))
        if isinstance(proofs, str):
            out.objects.append(Batch(batch.type_slug, None, proofs))
            continue
        try:
            owner = resolve_owner_workspace(
                db, user, batch.workspace_slug, what="객체", code_value=code("BUNDLES", 10)
            )
            # 미리 보기에서도 **적용한다** — 그래야 뒤 묶음(참조 · 관계)이 이 객체를 찾는다.
            # 바깥이 롤백되므로 남지 않는다. 다만 대량 백필은 그 때문에 시간이 두 배라,
            # `preview="plan"` 은 계획만 본다(만들 것을 가리키는 칸은 줄에 적는다).
            planned_rows = (
                bulk.plan_objects(
                    db,
                    user,
                    object_type,
                    batch.rows,
                    owner_workspace_id=owner,
                    source=bundle.source,
                    aliases_mode=batch.aliases_mode,
                    pending=pending,
                    blank_missing=bundle.missing_refs == "blank",
                    human_edits=bundle.human_edits,
                    max_rows=max_rows,
                    on_progress=_staged(on_progress, f"객체 {batch.type_slug}"),
                )
                if light
                else bulk.apply_objects(
                    db,
                    user,
                    object_type,
                    batch.rows,
                    owner_workspace_id=owner,
                    source=bundle.source,
                    aliases_mode=batch.aliases_mode,
                    blank_missing=bundle.missing_refs == "blank",
                    human_edits=bundle.human_edits,
                    max_rows=max_rows,
                    on_progress=_staged(on_progress, f"객체 {batch.type_slug}"),
                    # 미리 보기는 바깥이 롤백한다 — 남지 않을 쓰기로 타입을 세우지 않는다.
                    lock=bundle.apply,
                    evidence=proofs,
                    flow_path="bundle",
                )
            )
        except AppError as caught:
            out.objects.append(Batch(batch.type_slug, None, caught.message))
            continue
        out.objects.append(Batch(batch.type_slug, planned_rows))

    if bundle.apply and bundle.missing_refs == "blank":
        out.unfound = _note_unfound(db, bundle, out.objects, types)

    for links in bundle.relations:
        source_type = types.get(links.type_slug)
        if source_type is None:
            out.relations.append(
                Batch(links.type_slug, None, f"타입을 찾을 수 없습니다: {links.type_slug}")
            )
            continue
        link_proofs = evidence.of_batch(links.sources, len(links.rows))
        if isinstance(link_proofs, str):
            out.relations.append(Batch(links.type_slug, None, link_proofs))
            continue
        try:
            planned_links = (
                bulk.plan_relations(
                    db,
                    user,
                    source_type,
                    links.rows,
                    source=bundle.source,
                    mode=links.mode,
                    pending=pending,
                    skip_missing=bundle.missing_refs == "blank",
                    max_rows=max_rows,
                    on_progress=_staged(on_progress, f"관계 {links.type_slug}"),
                )
                if light
                else bulk.apply_relations(
                    db,
                    user,
                    source_type,
                    links.rows,
                    source=bundle.source,
                    mode=links.mode,
                    skip_missing=bundle.missing_refs == "blank",
                    max_rows=max_rows,
                    on_progress=_staged(on_progress, f"관계 {links.type_slug}"),
                    evidence=link_proofs,
                )
            )
        except AppError as caught:
            out.relations.append(Batch(links.type_slug, None, caught.message))
            continue
        out.relations.append(Batch(links.type_slug, planned_links))

    if bundle.documents:
        _documents(db, user, bundle, out, types, light=light, pending=pending)

    if bundle.tombstones is not None and (
        bundle.tombstones.objects or bundle.tombstones.relations
    ):
        if not bundle.source:
            # **무덤은 허브가 말하는 것이다.** `source` 가 붙은 묶음은 시스템 관리자만
            # 넣을 수 있는데(위), 무덤만 담아 보내면 그 문을 지나지 않는다 — 그러면 아무나
            # 전역 객체를 사용 중지 · 합치기 · 끊기 할 수 있다(실측으로 열려 있었다).
            out.errors.append(
                "사라진 것(tombstones)은 **허브에서 받은 묶음**에만 있습니다 — "
                "`source` 를 붙여 보내세요(시스템 관리자)."
            )
            return
        # **맨 뒤다.** 합치기는 이긴 쪽이 이미 있어야 하고, 그것은 앞의 객체 단계가 넣는다.
        # 미리 보기에서도 적용한다(바깥이 롤백한다) — 안 그러면 「무엇이 될지」 를 못 본다.
        out.tombstones = graves.run(
            db, user, bundle.tombstones, source=bundle.source, apply=True
        )


def _documents(
    db: Session,
    user: User,
    bundle: BundleIn,
    out: Outcome,
    types: dict[str, ObjectType],
    *,
    light: bool,
    pending: dict[str, set[str]] | None,
) -> None:
    """**문서 본문을 쓴다**(ADR 0053) — 객체 · 관계 단계 뒤라 이 묶음이 만든 객체에도 쓴다.
    미리 보기도 쓴다(바깥이 롤백한다 — 적용과 같은 판정). 가벼운 미리 보기는 쓰지 않고, 이
    묶음이 만들 객체는 `pending` 이다. 권한은 화면의 문서 수정과 같다(그 객체를 고칠 수 있는
    사람 · 원천 잠금)."""
    defs: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str, str, str]] = set()
    spaces: dict[str, uuid.UUID | None] = {}
    # 객체 단계(COPY)가 적은 「고친 때」 와 같은 시각 — 묶음 되돌리기가 이 묶음이 만든 객체를
    # 「그 뒤에 고쳐졌다」 로 보지 않게(ADR 0097 보강).
    touched_at = db.scalar(select(func.now()))
    for doc in bundle.documents:
        body = doc.body.replace("\r\n", "\n")
        plan = DocumentPlan(
            doc.type_slug,
            doc.key,
            doc.property,
            "error",
            len(body),
            hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
            workspace_slug=doc.workspace_slug or "",
        )
        out.documents.append(plan)
        mark = (doc.type_slug, doc.workspace_slug or "", doc.key, doc.property)
        if mark in seen:
            # 같은 칸에 본문 둘 — 어느 것이 남을지 모른다. 전에는 둘째가 아직 안 내린 첫째를 못
            # 봐 같은 판을 두 번 넣어 작업 전체가 DB 오류로 죽었다.
            plan.message = (
                "같은 객체 · 문서 칸의 본문이 이 묶음에 또 있습니다 — 하나만 보냅니다"
            )
            continue
        seen.add(mark)
        object_type = types.get(doc.type_slug)
        if object_type is None:
            plan.message = f"타입을 찾을 수 없습니다: {doc.type_slug}"
            continue
        if doc.type_slug not in defs:
            defs[doc.type_slug] = {one.key: one for one in properties_of(db, object_type.id)}
        definition = defs[doc.type_slug].get(doc.property)
        if definition is None or definition.data_type != "document":
            plan.message = f"{doc.type_slug} 에 문서 칸 {doc.property!r} 이 없습니다"
            continue
        refused = managed.objects_refusal(
            object_type, source=bundle.source or "", what="문서를 고치지"
        )
        if refused:
            plan.message = refused
            continue
        where: list[Any] = [
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.key == doc.key,
            ObjectInstance.deleted_at.is_(None),
        ]
        if object_type.key_scope == "workspace" and doc.workspace_slug:
            # 범위가 부서면 **그 부서 안에서만** 같은 식별자다(객체 단계와 같다).
            if doc.workspace_slug not in spaces:
                spaces[doc.workspace_slug] = db.scalar(
                    select(Workspace.id).where(Workspace.slug == doc.workspace_slug)
                )
            space = spaces[doc.workspace_slug]
            if space is None:
                plan.message = f"부서를 찾을 수 없습니다: {doc.workspace_slug}"
                continue
            where.append(ObjectInstance.owner_workspace_id == space)
        rows = list(db.scalars(select(ObjectInstance).where(*where).limit(2)))
        if len(rows) > 1:
            plan.message = (
                f"식별자 {doc.key} 인 {doc.type_slug} 가 부서 여럿에 있습니다 — "
                "workspace_slug 로 어느 부서의 것인지 적어 주세요"
            )
            continue
        row = rows[0] if rows else None
        if row is None:
            if light and doc.key in (pending or {}).get(doc.type_slug, set()):
                plan.action = "pending"
                plan.message = "이 묶음이 만들 객체 — 적용할 때 씁니다"
            else:
                plan.message = f"객체를 찾을 수 없습니다: {doc.type_slug} {doc.key}"
            continue
        try:
            access.require_edit(db, user, object_type, row, code_value=code("BUNDLES", 35))
        except AppError as denied:
            plan.message = denied.message
            continue
        found = db.scalar(
            select(ObjectDocument).where(
                ObjectDocument.object_id == row.id, ObjectDocument.key == doc.property
            )
        )
        if found is not None and found.body == body:
            plan.action = "unchanged"
            continue
        plan.action = "create" if found is None else "update"
        if light:
            continue
        object_documents.write_body(
            db,
            user,
            row,
            doc.property,
            body,
            note=doc.note or f"묶음 가져오기 — {_label_of(bundle)}",
            found=found,
            # 묶음은 작업(워커)이 쓴다 — 요청의 토큰이 없고, 화면에서 사람이 적용하기도 한다.
            # 누가 적용했는지는 묶음의 판(`run_id`)이 남긴다.
            via=BUNDLE_VIA,
            touched_at=touched_at,
        )
        # 세션은 저절로 내리지 않는다 — 다음 줄의 질의가 이 판 · 언급을 보게 바로 내린다.
        db.flush()


def _staged(on_progress: bulk.Progress, prefix: str) -> bulk.Progress:
    """묶음은 타입마다 한 단계다 — 「객체 part · 계획 1,200 / 5,000」 처럼 어느 타입인지
    붙인다."""
    if on_progress is None:
        return None

    def tick(stage: str, done: int, total: int) -> None:
        assert on_progress is not None
        on_progress(f"{prefix} · {stage}", done, total)

    return tick


# --- 응답 모양 -------------------------------------------------------------------


def outcome_out(outcome: Outcome) -> BundleOut:
    """결과를 API 모양으로 — 라우터와 워커가 **같은 것**을 돌려준다."""
    return BundleOut(
        applied=outcome.applied,
        ok=outcome.ok,
        ontology=_schema_out(outcome) if outcome.ontology is not None else None,
        objects=[_batch_out(one, outcome.applied) for one in outcome.objects],
        relations=[_batch_out(one, outcome.applied) for one in outcome.relations],
        tombstones=(
            _rows_out(outcome.tombstones, outcome.applied)
            if outcome.tombstones is not None
            else None
        ),
        documents=[
            DocumentPlanOut(
                type_slug=one.type_slug,
                workspace_slug=one.workspace_slug or None,
                key=one.key,
                property=one.property,
                action=one.action,  # type: ignore[arg-type]
                chars=one.chars,
                message=one.message,
            )
            for one in outcome.documents
        ],
        errors=outcome.errors,
        snapshot_id=outcome.snapshot_id,
        run_id=outcome.run_id,
        counts=outcome.counts,
    )


def fingerprint(outcome: Outcome) -> str:
    """미리 본 결과와 적용 직전 결과가 **같은 계획**인지. id · 스냅샷은 뺀다.

    정의 쪽은 바뀌는 것(종류 · 이름 · 어떻게 · 칸)에 더해 **잃는 값의 수**를 본다
    (`planview.losses` — 종류 변경의 「N개 비움」 · 시각을 버리는 값 …, 정의 제안과 같은 규칙,
    ADR 0101). 전에는 바뀌는 것만 봐, 1개를 비우는 계획 작업을 읽고 고른 적용(키트의
    `run_apply` 포함)이 그 사이 값이 늘어 1만 2천 개를 비우는 적용에도 그대로 통했다. 잃는
    것이 없는 묶음의 지문은 예전과 같다."""
    body: dict[str, Any] = {
        "ontology": [
            (c.kind, c.slug, c.action, sorted(c.fields))
            for c in (outcome.ontology.changes if outcome.ontology else [])
        ],
        "objects": [
            (
                one.type_slug,
                one.error,
                [
                    (r.row, r.action, r.label, r.key, sorted(r.changes), r.message)
                    for r in (one.plan.rows if one.plan else [])
                ],
            )
            for one in outcome.objects
        ],
        "relations": [
            (
                one.type_slug,
                one.error,
                [
                    (r.row, r.action, r.label, r.key, sorted(r.changes), r.message)
                    for r in (one.plan.rows if one.plan else [])
                ],
            )
            for one in outcome.relations
        ],
        "tombstones": [
            (r.row, r.action, r.label, r.message)
            for r in (outcome.tombstones.rows if outcome.tombstones else [])
        ],
        # 본문의 지문까지 — 미리 본 뒤 본문이 바뀌면 다른 계획이다.
        "documents": [
            (
                one.type_slug,
                one.workspace_slug,
                one.key,
                one.property,
                one.action,
                one.digest,
                one.message,
            )
            for one in outcome.documents
        ],
        "errors": outcome.errors,
    }
    lost = planview.losses_in(outcome.ontology.warnings) if outcome.ontology else []
    if lost:
        body["ontology_losses"] = lost
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _schema_out(outcome: Outcome) -> SchemaPlanOut:
    planned = outcome.ontology
    assert planned is not None
    return SchemaPlanOut(
        applied=outcome.applied,
        changes=[
            ChangeOut(kind=c.kind, slug=c.slug, action=c.action, fields=c.fields)
            for c in planned.changes
        ],
        warnings=planned.warnings,
        errors=planned.errors,
        snapshot_id=outcome.snapshot_id,
    )


def _batch_out(batch: Batch, applied: bool) -> BatchOut:
    return BatchOut(
        type_slug=batch.type_slug,
        plan=_rows_out(batch.plan, applied) if batch.plan is not None else None,
        error=batch.error,
    )


def _rows_out(plan: bulk.Plan, applied: bool) -> RowsPlanOut:
    return RowsPlanOut(
        applied=applied,
        rows=[
            ImportRowOut(
                row=one.row,
                action=one.action,
                label=one.label,
                key=one.key,
                object_id=one.object_id,
                changes=one.changes,
                message=one.message,
            )
            for one in plan.rows
        ],
        errors=plan.errors,
        counts=plan.counts,
    )
