"""문서 속 이름(ADR 0122) — 읽기 · 판단 · 설정.

    document_names   문서 하나의 「본문에서 찾은 이름」
    object_mentions  객체 하나의 「이 객체를 언급한 문서」(링크 + 연결한 이름)와 확인 전
    decide_row       연결 · 아님 · 되돌리기 — 문서나 가리킨 객체를 수정할 수 있는 사람
    scan_now         문서 하나를 지금 찾는다(그 문서를 수정할 수 있는 사람)
    target_states    서버 화면 — 축 타입마다 켬 · 이름 · 수
    set_targets      켬 · 이름을 바꾼다(시스템 관리자)
    move_on_merge    병합 — 진 객체를 가리킨 줄을 이긴 객체로(ADR 0106)

**보이는 것** — 문서를 가진 객체와 가리킨 객체를 **둘 다** 볼 수 있을 때만. 문서 칸에는 칸
규칙(열람 제한)을 걸 수 없으므로(ONTOLOGY-0120) 문서를 가진 객체가 보이면 본문도 보인다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.modules.accounts.models import User
from app.modules.mentions import finder, scan
from app.modules.mentions.models import (
    NAME_KINDS,
    DocumentNameLink,
    DocumentNameScan,
    MentionTarget,
)
from app.modules.mentions.schemas import (
    DocumentNamesOut,
    MentionOut,
    NameLinkOut,
    ObjectMentionsOut,
    ObjectRefOut,
    ScanJobOut,
    TargetIn,
    TargetsOut,
    TargetStateOut,
)
from app.modules.objects import access, display
from app.modules.objects.models import ObjectDocument, ObjectDocumentMention, ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from app.modules.review import elsewhere
from app.shared import audit
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.permissions import visible_owner_clause

KIND = "document_name"
"""검토함의 종류 — 화면 · API 에서 정한 것도 같은 종류로 결정 기록에 남는다(ADR 0115)."""
STATUS_LABELS = {"open": "확인 전", "linked": "연결", "dismissed": "아님"}
MATCH_LABELS = {
    "key": "식별자",
    "key_loose": "식별자(표기 차이)",
    "label": "이름",
    "alias": "별칭",
}
#: 「추천대로 모두」 가 다른 종류와 같은 문턱(0.9)으로 고르게 — 식별자로 맞은 것만 넘는다.
#: 이름 · 별칭은 「후면 커버」 처럼 문장 속 보통 말과 겹칠 수 있다.
CONFIDENCE = {"key": 0.95, "key_loose": 0.9, "label": 0.85, "alias": 0.85}
#: 「이 객체를 언급한 문서」 의 확인 전 — 이만큼만 싣고 나머지는 수로.
UNCONFIRMED_SHOWN = 50
#: 링크 언급의 문장을 본문에서 찾는 문서 수 — 그 뒤는 문장 없이.
LINK_SNIPPETS = 100

_STATUS_ORDER = {"open": 0, "linked": 1, "dismissed": 2}


def recommend(row: DocumentNameLink) -> tuple[str | None, float | None]:
    """추천과 확신도 — 같은 말에 맞은 다른 객체가 없을 때만 「연결」."""
    if row.rivals:
        return None, None
    return "linked", CONFIDENCE.get(row.matched, 0.85)


def surface_of(row: DocumentNameLink) -> str:
    return str((row.surfaces or [""])[0])


def _visible_object(
    db: Session, user: User, object_id: uuid.UUID, *, what: str = "객체"
) -> tuple[ObjectInstance, ObjectType]:
    row = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    object_type = db.get(ObjectType, row.type_id) if row is not None else None
    if row is None or object_type is None:
        # 없는 것과 안 보이는 것을 같은 말로 — 상세와 같다.
        raise NotFound(code("MENTIONS", 1), f"{what}을(를) 찾을 수 없습니다.")
    return row, object_type


def _types(db: Session, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, ObjectType]:
    wanted = set(ids)
    if not wanted:
        return {}
    return {
        one.id: one for one in db.scalars(select(ObjectType).where(ObjectType.id.in_(wanted)))
    }


def _property_labels(
    db: Session, pairs: Iterable[tuple[uuid.UUID, str]]
) -> dict[tuple[uuid.UUID, str], str]:
    """(타입, 문서 칸 키) → 칸 이름. 칸을 지웠으면 없다(부르는 쪽이 키를 쓴다)."""
    wanted = sorted(set(pairs))
    if not wanted:
        return {}
    return {
        (owner_id, key): label
        for owner_id, key, label in db.execute(
            select(PropertyDef.owner_id, PropertyDef.key, PropertyDef.label).where(
                PropertyDef.owner_kind == "type",
                tuple_(PropertyDef.owner_id, PropertyDef.key).in_(wanted),
            )
        ).tuples()
    }


def _people(db: Session, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {one for one in ids if one is not None}
    if not wanted:
        return {}
    return {
        one.id: one.display_name or one.email
        for one in db.scalars(select(User).where(User.id.in_(wanted)))
    }


def _ref(
    row: ObjectInstance, types: dict[uuid.UUID, ObjectType], shown: dict[uuid.UUID, str]
) -> ObjectRefOut:
    object_type = types.get(row.type_id)
    return ObjectRefOut(
        id=row.id,
        type_slug=object_type.slug if object_type else "",
        type_label=object_type.label if object_type else "",
        label=shown.get(row.id, row.label),
        key=row.key,
    )


def _rival_objects(
    db: Session, user: User, rows: Iterable[DocumentNameLink]
) -> dict[uuid.UUID, ObjectInstance]:
    """줄들의 「같은 말에 맞은 다른 객체」 가운데 **보이는 것**(지우지 않은)."""
    wanted: set[uuid.UUID] = set()
    for row in rows:
        for raw in row.rivals or []:
            try:
                wanted.add(uuid.UUID(str(raw)))
            except ValueError:
                continue
    if not wanted:
        return {}
    return {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(wanted),
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }


# --- 문서 하나
# ----------------------------------------------------------------------------------


def document_names(
    db: Session, user: User, object_id: uuid.UUID, key: str, *, session: bool = True
) -> DocumentNamesOut:
    """문서 하나의 「본문에서 찾은 이름」 — 본문에 있는 것만(사라진 판단은 숨긴다), 가리킨
    객체를 볼 수 있는 것만. 확인 전 → 연결 → 아님 차례."""
    owner, owner_type = _visible_object(db, user, object_id)
    document = db.get(ObjectDocument, (owner.id, key))
    scanned = db.get(DocumentNameScan, (owner.id, key))
    target = aliased(ObjectInstance)
    found = list(
        db.execute(
            select(DocumentNameLink, target)
            .join(target, target.id == DocumentNameLink.target_id)
            .where(
                DocumentNameLink.object_id == owner.id,
                DocumentNameLink.key == key,
                DocumentNameLink.present.is_(True),
                target.deleted_at.is_(None),
                visible_owner_clause(user, target.owner_workspace_id),
            )
        ).tuples()
    )
    editor = access.Editor(db, user)
    mine = editor(owner_type, owner)
    rivals = _rival_objects(db, user, (row for row, _t in found))
    types = _types(
        db, [*(t.type_id for _r, t in found), *(one.type_id for one in rivals.values())]
    )
    shown = display.labels(db, user, [*(t for _r, t in found), *rivals.values()])
    people = _people(db, (row.decided_by_id for row, _t in found))
    rows: list[NameLinkOut] = []
    for row, one in found:
        target_type = types.get(one.type_id)
        rows.append(
            NameLinkOut(
                id=row.id,
                target=_ref(one, types, shown),
                status=row.status,  # type: ignore[arg-type]
                surfaces=[str(s) for s in row.surfaces or []],
                count=row.count,
                snippet=row.snippet,
                matched=row.matched,
                rivals=[
                    _ref(rivals[uuid.UUID(str(raw))], types, shown)
                    for raw in row.rivals or []
                    if _uuid_or_none(raw) in rivals
                ],
                decided_by=people.get(row.decided_by_id) if row.decided_by_id else None,
                decided_at=row.decided_at,
                can_decide=mine or (target_type is not None and editor(target_type, one)),
            )
        )
    rows.sort(
        key=lambda out: (
            _STATUS_ORDER.get(out.status, 9),
            finder.loose(out.surfaces[0] if out.surfaces else ""),
            out.target.label,
        )
    )
    return DocumentNamesOut(
        object_id=owner.id,
        key=key,
        revision=document.revision if document is not None else 0,
        scanned_revision=scanned.revision if scanned is not None else None,
        scanned_at=scanned.scanned_at if scanned is not None else None,
        enabled=bool(scan.targets(db)),
        can_scan=mine and session,
        rows=rows,
    )


def _uuid_or_none(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def scan_now(db: Session, user: User, object_id: uuid.UUID, key: str) -> None:
    """문서 하나를 지금 찾는다 — 그 문서를 수정할 수 있는 사람. **부르는 쪽이 커밋한다.**"""
    owner, owner_type = _visible_object(db, user, object_id)
    if not access.can_edit(db, user, owner_type, owner):
        raise Forbidden(
            code("MENTIONS", 2),
            "이 문서를 수정할 수 있는 사람만 「지금 찾기」 를 합니다 — 다른 사람은 1분 안에 "
            "워커가 찾은 것을 봅니다.",
        )
    chosen = scan.targets(db)
    if not chosen:
        raise Conflict(
            code("MENTIONS", 3),
            "이름을 찾을 타입이 없습니다 — 시스템 관리자가 서버 화면의 「문서 속 이름 찾기」 "
            "에서 타입을 선택합니다.",
        )
    if db.get(ObjectDocument, (owner.id, key)) is None:
        return
    scan.lock_document(db, owner.id, key)
    document = db.scalar(
        select(ObjectDocument)
        .where(ObjectDocument.object_id == owner.id, ObjectDocument.key == key)
        .execution_options(populate_existing=True)
    )
    if document is not None:
        scan.scan_document(db, document, scan.dictionary(db, chosen))


# --- 객체 하나
# ----------------------------------------------------------------------------------


def _link_span(body: str, target_id: uuid.UUID) -> tuple[int, int] | None:
    """본문에서 그 객체를 가리킨 첫 링크의 자리 — `[글](/o/타입/id)` 통째로(없으면 주소만)."""
    at = body.lower().find(str(target_id))
    if at < 0:
        return None
    line_start = body.rfind("\n", 0, at) + 1
    end = at + len(str(target_id))
    opener = body.rfind("](", line_start, at)
    bracket = body.rfind("[", line_start, opener) if opener >= 0 else -1
    closer = body.find(")", end)
    if bracket >= 0 and closer >= 0:
        return bracket, closer + 1
    return max(body.rfind("/o/", line_start, at), line_start), end


def object_mentions(db: Session, user: User, object_id: uuid.UUID) -> ObjectMentionsOut:
    """이 객체를 언급한 문서 — 본문의 링크와 사람이 연결한 이름(둘 다 문서를 볼 수 있는 것만),
    그리고 이 객체의 이름이 적혔는데 아직 확인 전인 문서."""
    row, row_type = _visible_object(db, user, object_id)
    editor = access.Editor(db, user)
    mine = editor(row_type, row)
    source = aliased(ObjectInstance)
    seen = visible_owner_clause(user, source.owner_workspace_id)
    links = list(
        db.execute(
            select(ObjectDocumentMention.key, source)
            .join(source, source.id == ObjectDocumentMention.object_id)
            .where(
                ObjectDocumentMention.target_id == row.id,
                source.deleted_at.is_(None),
                seen,
            )
        ).tuples()
    )
    named = list(
        db.execute(
            select(DocumentNameLink, source)
            .join(source, source.id == DocumentNameLink.object_id)
            .where(
                DocumentNameLink.target_id == row.id,
                DocumentNameLink.present.is_(True),
                DocumentNameLink.status.in_(("linked", "open")),
                source.deleted_at.is_(None),
                seen,
            )
        ).tuples()
    )
    sources = [*(s for _k, s in links), *(s for _r, s in named)]
    types = _types(db, (s.type_id for s in sources))
    shown = display.labels(db, user, sources)
    labels = _property_labels(db, ((s.type_id, key) for key, s in links))
    labels.update(_property_labels(db, ((s.type_id, r.key) for r, s in named)))
    by_link = {(s.id, key) for key, s in links}
    bodies = (
        {
            (object_id_, key): body
            for object_id_, key, body in db.execute(
                select(
                    ObjectDocument.object_id, ObjectDocument.key, ObjectDocument.body
                ).where(
                    tuple_(ObjectDocument.object_id, ObjectDocument.key).in_(
                        sorted(by_link)[:LINK_SNIPPETS]
                    )
                )
            ).tuples()
        }
        if by_link
        else {}
    )

    def base(source_row: ObjectInstance, key: str) -> dict[str, Any]:
        source_type = types.get(source_row.type_id)
        return {
            "object_id": source_row.id,
            "type_slug": source_type.slug if source_type else "",
            "type_label": source_type.label if source_type else "",
            "label": shown.get(source_row.id, source_row.label),
            "key": key,
            "property_label": labels.get((source_row.type_id, key), key),
        }

    mentions: list[MentionOut] = []
    for key, source_row in links:
        body = bodies.get((source_row.id, key), "")
        span = _link_span(body, row.id) if body else None
        mentions.append(
            MentionOut(
                **base(source_row, key),
                via="link",
                snippet=finder.snippet(body, *span) if span else "",
            )
        )
    unconfirmed: list[MentionOut] = []
    for link, source_row in named:
        if (source_row.id, link.key) in by_link:
            # 저장으로 링크가 막 생겼고 아직 다시 찾기 전 — 링크 하나로 충분하다.
            continue
        source_type = types.get(source_row.type_id)
        out = MentionOut(
            **base(source_row, link.key),
            via="name",
            surfaces=[str(s) for s in link.surfaces or []],
            snippet=link.snippet,
            link_id=link.id,
            status=link.status,  # type: ignore[arg-type]
            can_decide=mine or (source_type is not None and editor(source_type, source_row)),
        )
        (mentions if link.status == "linked" else unconfirmed).append(out)
    mentions.sort(key=lambda one: (one.label, one.key, one.via))
    unconfirmed.sort(key=lambda one: (one.label, one.key))
    notes: list[str] = []
    if len(unconfirmed) > UNCONFIRMED_SHOWN:
        notes.append(
            f"확인 전이 {len(unconfirmed):,}건이라 {UNCONFIRMED_SHOWN}건만 보입니다 — "
            "검토함의 「문서 속 이름」 에서 모두 볼 수 있습니다."
        )
    return ObjectMentionsOut(
        mentions=mentions,
        unconfirmed=unconfirmed[:UNCONFIRMED_SHOWN],
        unconfirmed_total=len(unconfirmed),
        notes=notes,
    )


# --- 정하기
# ----------------------------------------------------------------------------------


def _ends(
    db: Session, user: User, row: DocumentNameLink
) -> tuple[ObjectInstance, ObjectType, ObjectInstance, ObjectType]:
    """줄의 양 끝 — 문서를 가진 객체와 가리킨 객체. 둘 다 보여야 한다."""
    owner, owner_type = _visible_object(db, user, row.object_id, what="문서를 가진 객체")
    target, target_type = _visible_object(db, user, row.target_id, what="가리킨 객체")
    return owner, owner_type, target, target_type


def decide_blocker(db: Session, user: User, row: DocumentNameLink) -> AppError | None:
    """정할 수 없는 까닭 — 없으면 None."""
    try:
        owner, owner_type, target, target_type = _ends(db, user, row)
    except AppError as gone:
        return gone
    if access.can_edit(db, user, owner_type, owner) or access.can_edit(
        db, user, target_type, target
    ):
        return None
    return Forbidden(
        code("MENTIONS", 4),
        "문서를 가진 객체나 그 이름이 가리키는 객체를 수정할 수 있는 사람만 연결 · 아님을 "
        "정합니다.",
    )


def decide_row(db: Session, user: User, link_id: uuid.UUID, status: str, *, via: str) -> bool:
    """한 줄을 정한다 — 연결(linked) · 아님(dismissed) · 되돌리기(open). 바뀌었으면 참, 이미 그
    상태면 거짓(감사를 남기지 않는다). **부르는 쪽이 커밋한다.** `via` 는 screen · review."""
    if status not in STATUS_LABELS:
        raise AppError(
            code("MENTIONS", 5),
            "연결(linked) · 아님(dismissed) · open 중에서 선택하세요.",
            status=422,
        )
    row = db.get(DocumentNameLink, link_id)
    if row is None:
        raise NotFound(code("MENTIONS", 6), _GONE)
    blocker = decide_blocker(db, user, row)
    if blocker is not None:
        raise blocker
    # 찾기(작업 · 지금 찾기)와 같은 문서를 함께 적지 않게 — 잠근 뒤 다시 읽는다.
    scan.lock_document(db, row.object_id, row.key)
    fresh = db.scalar(
        select(DocumentNameLink)
        .where(DocumentNameLink.id == link_id)
        .execution_options(populate_existing=True)
    )
    if fresh is None:
        raise NotFound(code("MENTIONS", 6), _GONE)
    row = fresh
    before = row.status
    if before == status:
        return False
    owner, owner_type, target, target_type = _ends(db, user, row)
    row.status = status
    if status == "open":
        row.decided_by_id = None
        row.decided_at = None
    else:
        row.decided_by_id = user.id
        row.decided_at = func.now()
    audit.record(
        db,
        action="mention.decide",
        actor=user,
        target_table="objects",
        target_id=owner.id,
        target_label=f"{owner_type.slug}:{owner.label}",
        workspace_id=owner.owner_workspace_id,
        changes={
            "key": row.key,
            "target": str(target.id),
            "target_label": target.label,
            "target_type": target_type.label,
            "surface": surface_of(row),
            "before": before,
            "after": status,
            "via": via,
        },
    )
    if via == "screen" and status != "open":
        recommended, confidence = recommend(row)
        elsewhere.record(
            db,
            user,
            kind=KIND,
            item_id=str(row.id),
            question=question(owner.label, row, target_type.label, target.label),
            choice=status,
            choice_label=STATUS_LABELS[status],
            recommended=recommended,
            confidence=confidence if recommended else None,
            origin="",
            type_slug=owner_type.slug,
            workspace_id=owner.owner_workspace_id,
        )
    db.flush()
    return True


_GONE = "그 이름을 찾을 수 없습니다 — 본문에서 지워졌거나 문서가 삭제됐습니다."


def question(document: str, row: DocumentNameLink, type_label: str, target: str) -> str:
    return (
        f"「{document}」 의 「{surface_of(row)}」 — {type_label} 「{target}」 에 연결할까요?"
    )


# --- 서버 화면
# ----------------------------------------------------------------------------------


def scan_job(job: Any) -> ScanJobOut | None:
    if job is None:
        return None
    return ScanJobOut(
        id=job.id,
        status=job.status,
        full=bool((job.params or {}).get("full")),
        created_at=job.created_at,
        finished_at=job.finished_at,
        result=job.result,
        error=job.error,
    )


def target_states(db: Session) -> TargetsOut:
    """축 타입마다 — 찾나 · 어느 이름으로 · 객체 수 · 찾은 줄 수(본문에 있는 것)."""
    types = [
        one
        for one in db.scalars(
            select(ObjectType).order_by(ObjectType.sort_order, ObjectType.label)
        )
        if scan.eligible(one)
    ]
    ids = [one.id for one in types]
    settings = {one.type_id: one for one in db.scalars(select(MentionTarget))}
    # `dict(결과)` 는 안 된다 — 결과에 `keys()` 가 있어 dict 가 매핑으로 읽으려 든다.
    objects: dict[uuid.UUID, int] = {
        type_id: int(total)
        for type_id, total in (
            db.execute(
                select(ObjectInstance.type_id, func.count())
                .where(ObjectInstance.type_id.in_(ids), ObjectInstance.deleted_at.is_(None))
                .group_by(ObjectInstance.type_id)
            ).tuples()
            if ids
            else []
        )
    }
    counts: dict[tuple[uuid.UUID, str], int] = {
        (type_id, status): int(total)
        for type_id, status, total in db.execute(
            select(ObjectInstance.type_id, DocumentNameLink.status, func.count())
            .join(ObjectInstance, ObjectInstance.id == DocumentNameLink.target_id)
            .where(DocumentNameLink.present.is_(True), ObjectInstance.deleted_at.is_(None))
            .group_by(ObjectInstance.type_id, DocumentNameLink.status)
        ).tuples()
    }
    documents = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectDocument)
            .join(ObjectInstance, ObjectInstance.id == ObjectDocument.object_id)
            .where(ObjectInstance.deleted_at.is_(None))
        )
        or 0
    )
    out: list[TargetStateOut] = []
    for one in types:
        setting = settings.get(one.id)
        out.append(
            TargetStateOut(
                type_id=one.id,
                slug=one.slug,
                label=one.label,
                objects=int(objects.get(one.id, 0)),
                enabled=bool(setting and setting.enabled),
                names=list(setting.names) if setting else list(NAME_KINDS),
                open=counts.get((one.id, "open"), 0),
                linked=counts.get((one.id, "linked"), 0),
                dismissed=counts.get((one.id, "dismissed"), 0),
            )
        )
    return TargetsOut(
        types=out,
        documents=documents,
        pending=scan.pending(db, scan.current_mark(db)) if scan.targets(db) else 0,
        running=scan_job(scan.busy(db)),
        last=scan_job(scan.last_finished(db)),
    )


def set_targets(db: Session, user: User, items: list[TargetIn]) -> int:
    """켬 · 이름을 바꾼다 — 바뀐 타입 수. 끈 타입의 「확인 전」 은 바로 지우고(판단은 남는다),
    바뀐 것이 있으면 워커가 1분 안에 「전부」 를 다시 찾는다. **부르는 쪽이 커밋한다.**"""
    slugs = [one.type_slug for one in items]
    if len(set(slugs)) != len(slugs):
        raise AppError(code("MENTIONS", 7), "같은 타입이 두 번 있습니다.", status=422)
    by_slug = {
        one.slug: one
        for one in db.scalars(select(ObjectType).where(ObjectType.slug.in_(slugs)))
    }
    changes: dict[str, Any] = {}
    for item in items:
        object_type = by_slug.get(item.type_slug)
        if object_type is None:
            raise NotFound(code("MENTIONS", 8), f"타입을 찾을 수 없습니다: {item.type_slug}")
        if not scan.eligible(object_type):
            raise AppError(
                code("MENTIONS", 9),
                f"{object_type.label}은(는) 축 타입이 아니라 이름을 찾지 않습니다 — 축(부품 · "
                "모델 · 공정 같은 기준 목록)만 선택합니다.",
                status=422,
            )
        names: list[str] = [one for one in NAME_KINDS if one in item.names]
        if item.enabled and not names:
            raise AppError(
                code("MENTIONS", 10),
                f"{object_type.label}: 찾을 이름(식별자 · 이름 · 별칭)을 하나 이상 "
                "선택하세요.",
                status=422,
            )
        row = db.get(MentionTarget, object_type.id)
        before = {
            "enabled": bool(row and row.enabled),
            "names": list(row.names) if row else [],
        }
        kept: list[str] = names or (list(row.names) if row else list(NAME_KINDS))
        after = {"enabled": item.enabled, "names": kept}
        if row is not None and before == after:
            continue
        if row is None:
            if not item.enabled:
                continue
            row = MentionTarget(type_id=object_type.id)
            db.add(row)
        row.enabled = item.enabled
        row.names = kept
        row.updated_by_id = user.id
        row.updated_at = func.now()
        changes[object_type.slug] = {"before": before, "after": after}
    if not changes:
        return 0
    db.flush()
    scan.drop_unchosen(db, scan.targets(db))
    audit.record(
        db,
        action="mention.targets",
        actor=user,
        target_table="mention_targets",
        target_id=None,
        target_label="문서 속 이름 찾기",
        changes=changes,
    )
    return len(changes)


# --- 병합
# ----------------------------------------------------------------------------------


def move_on_merge(db: Session, loser_id: uuid.UUID, winner_id: uuid.UUID) -> int:
    """객체 병합(ADR 0106) — 진 쪽을 가리킨 줄을 이긴 쪽으로. 옮긴 줄 수. **커밋하지 않는다**
    (병합과 같은 트랜잭션).

    같은 문서에 이긴 쪽의 줄이 이미 있으면 그 줄을 두고(확인 전이면 진 쪽의 판단을 받는다) 진
    쪽의 줄을 지운다. 이긴 쪽 자신의 문서가 진 쪽을 적은 줄은 자기 언급이 되므로 지운다."""
    moved = 0
    for row in list(
        db.scalars(select(DocumentNameLink).where(DocumentNameLink.target_id == loser_id))
    ):
        if row.object_id == winner_id:
            db.delete(row)
            continue
        kept = db.scalar(
            select(DocumentNameLink).where(
                DocumentNameLink.object_id == row.object_id,
                DocumentNameLink.key == row.key,
                DocumentNameLink.target_id == winner_id,
            )
        )
        if kept is not None:
            if kept.status == "open" and row.status != "open":
                kept.status = row.status
                kept.decided_by_id = row.decided_by_id
                kept.decided_at = row.decided_at
            db.delete(row)
            continue
        row.target_id = winner_id
        moved += 1
    db.flush()
    return moved


def review_order() -> Any:
    """검토함의 차례 — 다른 객체와 겹치지 않는 것, 식별자로 맞은 것, 최근에 찾은 것부터."""
    return (
        func.jsonb_array_length(DocumentNameLink.rivals).asc(),
        case(
            (DocumentNameLink.matched == "key", 0),
            (DocumentNameLink.matched == "key_loose", 1),
            else_=2,
        ),
        DocumentNameLink.found_at.desc(),
        DocumentNameLink.id,
    )
