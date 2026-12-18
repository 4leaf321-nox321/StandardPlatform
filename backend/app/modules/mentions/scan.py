"""문서 속 이름 찾기(ADR 0122) — 켠 타입의 이름으로 사전을 짓고 문서를 훑어
`document_name_links` 에 적는다.

    targets        켠 타입 → 어느 이름(식별자 · 이름 · 별칭)으로 찾나
    dictionary     그 이름들의 사전 — 작업 한 차례에 한 번 짓는다
    scan_document  문서 하나를 훑어 적는다(「지금 찾기」 와 작업이 같은 함수)
    run            작업(`mention_scan`)의 본문 — 찾을 차례인 문서를 오래 안 본 것부터
    schedule       워커가 1분마다 — 찾을 차례인 문서가 있으면 작업을 넣는다

**본문은 고치지 않는다** — 찾은 것과 사람의 판단은 따로 둔다. 저장(`documents.write_body`)이
본문의 링크 언급을 통째로 다시 적으므로, 거기 섞으면 다음 저장에 사람의 판단이 사라진다.

찾을 차례 — 한 번도 안 본 문서, 본 뒤에 판이 바뀐 문서, 그리고 「전부」 의 표시(`mark`)보다
먼저 본 문서. 「전부」 는 하루 한 번과 켠 타입 · 이름을 바꿨을 때 — 그사이 생긴 객체 · 바뀐
이름 · 새 별칭으로 옛 문서를 다시 본다. 표시는 작업의 `params.mark` 에 있고, 한 차례가 시간에
걸려 멈추면 다음 차례가 같은 표시로 이어 간다.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.modules.accounts.models import User
from app.modules.mentions import finder
from app.modules.mentions.models import (
    NAME_KINDS,
    DocumentNameLink,
    DocumentNameScan,
    MentionTarget,
)
from app.modules.objects.models import ObjectAlias, ObjectDocument, ObjectInstance
from app.modules.ontology.models import ObjectType

log = logging.getLogger(__name__)

KIND = "mention_scan"
#: 하루 한 번은 전부 — 그사이 생긴 객체 · 바뀐 이름 · 새 별칭으로 옛 문서를 다시 본다.
FULL_EVERY = timedelta(hours=24)
#: 지난 차례가 실패했으면 이만큼은 다시 넣지 않는다 — 같은 실패를 1분마다 쌓지 않게.
RETRY_AFTER = timedelta(hours=1)
#: 한 차례의 시간(초) — 넘으면 거기서 멈추고 남은 것은 다음 차례(1분 뒤).
RUN_SECONDS = 600.0
#: 이만큼의 문서마다 커밋한다 — 백만 자 문서 스무 편이 20초쯤이다.
BATCH = 20


def eligible(object_type: ObjectType) -> bool:
    """이름을 찾을 수 있는 타입인가 — 축(부품 · 모델 · 공정)만. 기록은 이름이 「2026-12-01
    점검」 처럼 문장이고 수가 수백만이다. 원 표(부서 · 계정)는 객체 행이 없다."""
    return object_type.usage == "axis" and object_type.kind_class != "system"


def targets(db: Session) -> dict[uuid.UUID, list[str]]:
    """켠 타입 → 찾는 이름의 종류(`NAME_KINDS` 의 일부)."""
    rows = db.execute(
        select(MentionTarget.type_id, MentionTarget.names)
        .join(ObjectType, ObjectType.id == MentionTarget.type_id)
        .where(
            MentionTarget.enabled.is_(True),
            ObjectType.usage == "axis",
            ObjectType.kind_class != "system",
        )
    ).tuples()
    out: dict[uuid.UUID, list[str]] = {}
    for type_id, names in rows:
        kinds = [one for one in NAME_KINDS if one in (names or [])]
        if kinds:
            out[type_id] = kinds
    return out


def dictionary(db: Session, chosen: dict[uuid.UUID, list[str]]) -> finder.Dictionary:
    """켠 타입의 지우지 않은 객체의 이름 — 식별자 · 이름 · 별칭(사람이 정한 것만, 원천 id 는
    아니다). 축은 2천만 건 설치에서도 1만 3천 개쯤이라 통째로 메모리에 둔다."""
    out = finder.Dictionary()
    if not chosen:
        return out
    rows = db.execute(
        select(
            ObjectInstance.id, ObjectInstance.type_id, ObjectInstance.key, ObjectInstance.label
        )
        .where(ObjectInstance.type_id.in_(list(chosen)), ObjectInstance.deleted_at.is_(None))
        .execution_options(yield_per=5000)
    ).tuples()
    for object_id, type_id, key, label in rows:
        kinds = chosen[type_id]
        if key and "key" in kinds:
            out.add(object_id, "key", key)
        if label and "label" in kinds:
            out.add(object_id, "label", label)
    with_alias = [type_id for type_id, kinds in chosen.items() if "alias" in kinds]
    if with_alias:
        aliases = db.execute(
            select(ObjectAlias.object_id, ObjectAlias.value)
            .join(ObjectInstance, ObjectInstance.id == ObjectAlias.object_id)
            .where(
                ObjectAlias.type_id.in_(with_alias),
                ObjectAlias.kind == "alias",
                ObjectInstance.deleted_at.is_(None),
            )
            .execution_options(yield_per=5000)
        ).tuples()
        for object_id, value in aliases:
            out.add(object_id, "alias", value)
    return out


def lock_document(db: Session, object_id: uuid.UUID, key: str) -> None:
    """문서 하나의 찾기 · 판단을 차례로 — 작업과 「지금 찾기」 와 「연결」 이 같은 줄을 함께
    적지 않게(트랜잭션이 끝나면 풀린다)."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"mention:{object_id}:{key}"},
    )


def scan_document(db: Session, document: ObjectDocument, names: finder.Dictionary) -> int:
    """문서 하나를 훑어 적는다 — 본문에 있는 이름의 수(판단한 것 포함). **부르는 쪽이 잠그고
    (`lock_document`) 커밋한다.**

    - 새로 찾은 것은 「확인 전」.
    - 본문에서 사라진 「확인 전」 은 지운다 — 묻던 것이 없어졌다.
    - 사람이 판단한 것(「연결」 · 「아님」)은 남긴다. 적힌 모양이 아직 본문에 있으면(이름을
      바꿨거나 타입을 껐어도) 그대로 보이고, 없으면 숨겼다가 다시 적히면 같은 판단으로
      돌아온다.
    - 본문이 링크로 가리킨 객체는 묻지 않는다 — 그것은 이미 「언급한 문서」 다.
    """
    body = document.body or ""
    skip = {document.object_id} | finder.linked_ids(body)
    found = finder.find(body, names, skip=skip)
    rows = {
        row.target_id: row
        for row in db.scalars(
            select(DocumentNameLink).where(
                DocumentNameLink.object_id == document.object_id,
                DocumentNameLink.key == document.key,
            )
        )
    }
    # 판단한 줄 가운데 사전으로 못 찾은 것 — 그 줄이 적어 둔 모양으로 한 번 더 본다.
    kept = _still_written(
        body,
        [
            row
            for target, row in rows.items()
            if target not in found and row.status != "open" and target not in skip
        ],
        skip,
    )
    present = 0
    for target, got in (*found.items(), *kept.items()):
        values = {
            "present": True,
            "surfaces": got.surfaces,
            "count": got.count,
            "snippet": finder.snippet(body, got.first, got.first_end),
            "matched": got.matched,
            "rivals": sorted(str(one) for one in got.rivals),
            "revision": document.revision,
            "seen_at": func.now(),
        }
        present += 1
        row = rows.get(target)
        if row is None:
            db.add(
                DocumentNameLink(
                    object_id=document.object_id,
                    key=document.key,
                    target_id=target,
                    status="open",
                    found_at=func.now(),
                    **values,
                )
            )
            continue
        for name, value in values.items():
            setattr(row, name, value)
    for target, row in rows.items():
        if target in found or target in kept:
            continue
        if row.status == "open":
            db.delete(row)
        elif row.present:
            row.present = False
    db.execute(
        pg_insert(DocumentNameScan)
        .values(
            object_id=document.object_id,
            key=document.key,
            revision=document.revision,
            scanned_at=func.now(),
            found=present,
        )
        .on_conflict_do_update(
            index_elements=["object_id", "key"],
            set_={"revision": document.revision, "scanned_at": func.now(), "found": present},
        )
    )
    db.flush()
    return present


def _still_written(
    body: str, rows: Iterable[DocumentNameLink], skip: set[uuid.UUID]
) -> dict[uuid.UUID, finder.Found]:
    """판단한 줄이 적어 둔 모양이 본문에 아직 있나 — 있는 줄만, 그 자리와 함께."""
    names = finder.Dictionary()
    for row in rows:
        for surface in row.surfaces or []:
            names.add(row.target_id, "label", str(surface))
    if not len(names):
        return {}
    found = finder.find(body, names, skip=skip)
    by_target = {row.target_id: row for row in rows}
    for target, got in found.items():
        # 맞은 종류는 처음 찾았을 때의 것을 지킨다 — 적어 둔 모양으로 본 것이라 그 사이
        # 무엇으로 맞았는지 모른다. 견줄 다른 객체도 없다(판단은 이미 났다).
        got.matched = by_target[target].matched or "label"
        got.rivals = set()
    return found


def drop_unchosen(db: Session, chosen: dict[uuid.UUID, list[str]]) -> int:
    """끈 타입의 「확인 전」 줄을 지운다 — 더는 묻지 않는다. 판단한 줄은 남긴다. 지운 수."""
    stmt = delete(DocumentNameLink).where(DocumentNameLink.status == "open")
    if chosen:
        stmt = stmt.where(
            DocumentNameLink.target_id.not_in(
                select(ObjectInstance.id).where(ObjectInstance.type_id.in_(list(chosen)))
            )
        )
    result = db.execute(stmt.execution_options(synchronize_session=False))
    return int(getattr(result, "rowcount", 0) or 0)


def due_clause(mark: datetime | None) -> ColumnElement[bool]:
    """찾을 차례인 문서 — 안 본 것 · 판이 바뀐 것 · 「전부」 의 표시보다 먼저 본 것."""
    conditions: list[ColumnElement[bool]] = [
        DocumentNameScan.object_id.is_(None),
        DocumentNameScan.revision != ObjectDocument.revision,
    ]
    if mark is not None:
        conditions.append(DocumentNameScan.scanned_at < mark)
    return or_(*conditions)


def _documents() -> Any:
    """지우지 않은 객체의 문서 — 그 문서를 본 기록과 함께(없으면 비어)."""
    return (
        select(ObjectDocument)
        .join(
            ObjectInstance,
            and_(
                ObjectInstance.id == ObjectDocument.object_id,
                ObjectInstance.deleted_at.is_(None),
            ),
        )
        .outerjoin(
            DocumentNameScan,
            and_(
                DocumentNameScan.object_id == ObjectDocument.object_id,
                DocumentNameScan.key == ObjectDocument.key,
            ),
        )
    )


def pending(db: Session, mark: datetime | None) -> int:
    """찾을 차례인 문서 수."""
    return int(
        db.scalar(
            select(func.count()).select_from(_documents().where(due_clause(mark)).subquery())
        )
        or 0
    )


def _others_waiting(db: Session) -> bool:
    """다른 작업이 기다리나 — 그러면 하던 묶음까지만 하고 비켜 준다(남은 것은 다음 차례)."""
    from app.modules.jobs.models import Job

    return (
        db.scalar(select(Job.id).where(Job.status == "queued", Job.kind != KIND).limit(1))
        is not None
    )


def run(
    db: Session,
    *,
    mark: datetime | None,
    progress: Callable[[str, int, int], None],
    commit: Callable[[], None],
    seconds: float = RUN_SECONDS,
) -> dict[str, Any]:
    """작업(`mention_scan`)의 본문 — 찾을 차례인 문서를 **오래 안 본 것부터** `BATCH` 편씩 훑고
    커밋한다. `seconds` 가 지나거나 다른 작업이 기다리면 거기서 멈춘다(남은 것은 다음 차례)."""
    started = time.monotonic()
    chosen = targets(db)
    names = dictionary(db, chosen)
    dropped = drop_unchosen(db, chosen)
    commit()
    if not chosen:
        return {"documents": 0, "found": 0, "left": 0, "names": 0, "dropped": dropped}
    due = due_clause(mark)
    total = pending(db, mark)
    done = found = 0
    stopped = ""
    label = "문서 속 이름 찾기"
    progress(label, 0, total)
    while True:
        batch = list(
            db.scalars(
                _documents()
                .where(due)
                .order_by(
                    DocumentNameScan.scanned_at.asc().nulls_first(),
                    ObjectDocument.object_id,
                    ObjectDocument.key,
                )
                .limit(BATCH)
            )
        )
        if not batch:
            break
        for document in batch:
            lock_document(db, document.object_id, document.key)
            db.refresh(document)
            found += scan_document(db, document, names)
        commit()
        done += len(batch)
        progress(label, done, max(total, done))
        if time.monotonic() - started >= seconds:
            stopped = "time"
            break
        if _others_waiting(db):
            stopped = "yield"
            break
    left = pending(db, mark)
    took = time.monotonic() - started
    if done:
        log.info(
            "문서 속 이름 찾기: 문서 %d편 · 이름 %d · %.1f초 · 남은 %d",
            done,
            found,
            took,
            left,
        )
    return {
        "documents": done,
        "found": found,
        "left": left,
        "names": len(names),
        "dropped": dropped,
        "stopped": stopped,
        "seconds": round(took, 1),
    }


# --- 작업 넣기
# ----------------------------------------------------------------------------------


def busy(db: Session) -> Any:
    """기다리거나 도는 차례 — 없으면 None."""
    from app.modules.jobs.models import Job

    return db.scalar(
        select(Job).where(Job.kind == KIND, Job.status.in_(("queued", "running"))).limit(1)
    )


def _last(db: Session, statuses: tuple[str, ...]) -> Any:
    from app.modules.jobs.models import Job

    return db.scalar(
        select(Job)
        .where(Job.kind == KIND, Job.status.in_(statuses))
        .order_by(Job.created_at.desc())
        .limit(1)
    )


def last_finished(db: Session) -> Any:
    """가장 최근에 끝난 차례(성공 · 실패 · 취소)."""
    return _last(db, ("done", "failed", "cancelled"))


def current_mark(db: Session) -> datetime | None:
    """지금의 「전부」 표시 — 가장 최근 작업의 `params.mark`(이어 가는 차례도 같은 표시)."""
    job = _last(db, ("queued", "running", "done", "failed", "cancelled"))
    raw = (job.params or {}).get("mark") if job is not None else None
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw))
    except ValueError:
        return None


def enqueue(db: Session, *, full: bool, reason: str, user: User | None) -> tuple[Any, bool]:
    """한 차례를 넣는다 — 이미 기다리거나 돌면 그 작업과 거짓. 「전부」 면 지금(DB 시각)을 새
    표시로, 아니면 지금의 표시를 그대로 단다. **부르는 쪽이 커밋한다.**"""
    from app.modules.jobs import services as job_services

    running = busy(db)
    if running is not None:
        return running, False
    if full:
        mark: datetime | None = db.scalar(select(func.now()))
    else:
        mark = current_mark(db)
    params: dict[str, Any] = {"full": full, "reason": reason}
    if mark is not None:
        params["mark"] = mark.isoformat()
    job = job_services.enqueue(db, kind=KIND, params=params, user=user, workspace_id=None)
    return job, True


def schedule(db: Session, now: datetime | None = None) -> str | None:
    """**워커가 1분마다 부른다** — 차례면 작업을 넣는다(넣었으면 「full」 · 「changed」).

    두 워커가 같은 때 봐도 하나만 넣고(자문 잠금), 지난 차례가 실패했으면 한 시간 기다린다.
    켠 타입이 없으면 아무것도 넣지 않는다."""
    if not db.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"), {"key": KIND + ":schedule"}
    ):
        return None
    if busy(db) is not None:
        return None
    now = now or db.scalar(select(func.now()))
    assert now is not None
    last = last_finished(db)
    if last is not None and last.status != "done":
        failed_at = last.finished_at or last.created_at
        if now - failed_at < RETRY_AFTER:
            return None
    if not targets(db):
        return None
    mark = current_mark(db)
    changed = db.scalar(select(func.max(MentionTarget.updated_at)))
    if mark is None or now - mark >= FULL_EVERY or (changed is not None and changed > mark):
        enqueue(db, full=True, reason="timer", user=None)
        db.commit()
        return "full"
    if db.scalar(select(exists(_documents().where(due_clause(mark))))):
        enqueue(db, full=False, reason="timer", user=None)
        db.commit()
        return "changed"
    return None
