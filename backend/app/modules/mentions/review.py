"""검토함의 **문서 속 이름**(ADR 0122 · ADR 0027) — 확인 전 줄마다 한 항목.

    document_name   문서 속 이름   document_name_links   services.decide_row

- 항목 = 문서 하나에 적힌 이름 하나가 가리킨 객체 하나. 근거 = 그 문장 · 무엇으로 맞았나 · 몇
  번 · 같은 말에 맞은 다른 객체(보는 사람이 볼 수 있는 것만 — 못 보는 것은 수로도 안
  낸다).
- 후보 둘 — 「연결」(linked) · 「아님」(dismissed). 본문은 고치지 않는다.
- **추천은 같은 말에 맞은 다른 객체가 없을 때만 「연결」** — 그 객체도 보이는 것만
  센다(못 보는 객체로 추천이 빠지면 그 빠짐이 숨은 객체를 알린다, ADR 0122 §5).
  확신도는 무엇으로 맞았나 — 식별자 0.95 · 표기만 다른 식별자 0.9 · 이름 · 별칭 0.85.
  그래서 「추천대로 모두」(문턱 0.9)는 식별자로 맞은 것만 연결한다 — 이름은 「후면 커버」
  처럼 문장의 보통 말과 겹칠 수 있다.
- 같은 문서의 같은 말은 「같은 것끼리 묶기」 로 접힌다(「N10」 이 모델과 판매 모델에 다 맞으면
  둘이 한 묶음 — 맞는 하나를 연결하고 나머지를 아님으로).
- 보는 사람: 검토함과 같은 문턱(부서 관리자 이상). 문서를 가진 객체와 가리킨 객체를 둘 다 볼 수
  있는 줄만 항목이 되고, 둘 다 수정할 수 없으면 막힘이다.
- 「무시」 는 결정 기록에만 기억한다 — 지문은 적힌 모양 · 맞은 종류 · 다른 객체라, 그것이
  바뀌면 다시 뜬다.
- 되돌리기: 연결 · 아님 → 다시 확인 전(그 사이 다른 판단으로 바뀌었으면 건너뜀).
- 결정 기록의 물음: 보는 사람이 지금 못 보는 객체의 이름은 싣지 않는다 — 가리킨 객체는
  「(볼 수 없는 객체)」, 문서를 못 보면 이름 없이(`shown_decisions`, ADR 0112).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.modules.accounts.models import User
from app.modules.mentions import scan, services
from app.modules.mentions.models import DocumentNameLink
from app.modules.objects import access, display, reviewkit, system
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType, PropertyDef
from app.modules.review import registry
from app.modules.review.registry import (
    IGNORE,
    Applied,
    Check,
    Choice,
    Collected,
    Filters,
    Item,
)
from app.shared import viewlimits
from app.shared.batches import chunks
from app.shared.errors import AppError, Conflict, code
from app.shared.permissions import (
    is_any_manager,
    sees_every_department,
    visible_owner_clause,
)

KIND = services.KIND
#: 한 번에 읽는 확인 전 줄 — 추천할 만한 것부터. 처리하면 다음 것이 뜬다.
CAP = 2000

CHOICES = (
    Choice(
        value="linked",
        label="연결",
        detail="이 문서를 그 객체의 「이 객체를 언급한 문서」 에 — 본문은 그대로",
    ),
    Choice(
        value="dismissed",
        label="아님",
        detail="이 말은 그 객체가 아님 — 본문에 계속 적혀 있어도 다시 묻지 않음",
    ),
)


def _manager(db: Session, user: User) -> bool:
    return is_any_manager(db, user)


def _signature(row: DocumentNameLink) -> str:
    return reviewkit.digest(
        str(row.id),
        row.matched,
        "|".join(str(one) for one in row.surfaces or []),
        ",".join(sorted(str(one) for one in row.rivals or [])),
    )


def _is_uuid(raw: str) -> bool:
    try:
        uuid.UUID(raw)
    except ValueError:
        return False
    return True


def collect(db: Session, user: User, flt: Filters) -> Collected:
    """확인 전 줄 — 본문에 있고, 문서를 가진 객체와 가리킨 객체가 살아 있고 둘 다 보이는 것.
    문서 속성을 지운 문서의 줄은 묻지 않는다 — 그 문서는 열 수 없다(I2)."""
    source = aliased(ObjectInstance)
    target = aliased(ObjectInstance)
    stmt = (
        select(DocumentNameLink, source, target)
        .join(source, source.id == DocumentNameLink.object_id)
        .join(target, target.id == DocumentNameLink.target_id)
        .where(
            DocumentNameLink.status == "open",
            DocumentNameLink.present.is_(True),
            source.deleted_at.is_(None),
            target.deleted_at.is_(None),
            visible_owner_clause(user, source.owner_workspace_id),
            visible_owner_clause(user, target.owner_workspace_id),
            scan.document_defined(source.type_id, DocumentNameLink.key),
        )
    )
    if flt.item_ids is not None:
        wanted = [uuid.UUID(one) for one in flt.item_ids if _is_uuid(one)]
        if not wanted:
            return Collected(items=[], total=0)
        stmt = stmt.where(DocumentNameLink.id.in_(wanted))
    if flt.type_slug is not None:
        type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == flt.type_slug))
        if type_id is None:
            return Collected(items=[], total=0)
        stmt = stmt.where(or_(source.type_id == type_id, target.type_id == type_id))
    if flt.workspace_global:
        stmt = stmt.where(source.owner_workspace_id.is_(None))
    elif flt.workspace_id is not None:
        stmt = stmt.where(source.owner_workspace_id == flt.workspace_id)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    if not total:
        return Collected(items=[], total=0)
    rows = list(db.execute(stmt.order_by(*services.review_order()).limit(CAP)).tuples())
    types = {one.id: one for one in db.scalars(select(ObjectType))}
    # 같은 말에 맞은 다른 객체 — **보이는 것만**(문서 칸과 같다). 못 보는 객체는 근거에도,
    # 수에도, 추천에도 들지 않는다 — 「볼 수 없는 객체 N개」 · 빠진 추천이 숨은 객체가
    # 있음을 알렸다(A21, ADR 0122 §5).
    rivals = services.rival_objects(db, user, (row for row, _s, _t in rows))
    shown = display.labels(
        db,
        user,
        [
            *(s for _r, s, _t in rows),
            *(t for _r, _s, t in rows),
            *rivals.values(),
        ],
    )
    keys = sorted({(s.type_id, r.key) for r, s, _t in rows})
    labels = {
        (owner_id, key): label
        for owner_id, key, label in db.execute(
            select(PropertyDef.owner_id, PropertyDef.key, PropertyDef.label).where(
                PropertyDef.owner_kind == "type",
                PropertyDef.owner_id.in_({owner for owner, _k in keys}),
            )
        ).tuples()
        if (owner_id, key) in set(keys)
    }
    ignored = reviewkit.ignored(db, KIND)
    editor = access.Editor(db, user)
    items: list[Item] = []
    for row, s, t in rows:
        signature = _signature(row)
        if (str(row.id), signature) in ignored:
            continue
        s_type = types.get(s.type_id)
        t_type = types.get(t.type_id)
        if s_type is None or t_type is None:
            continue
        document = shown.get(s.id, s.label)
        target_label = shown.get(t.id, t.label)
        surface = services.surface_of(row)
        others: list[str] = []
        for raw in row.rivals or []:
            other = rivals.get(uuid.UUID(str(raw))) if _is_uuid(str(raw)) else None
            if other is None:  # 지운 객체 · 못 보는 객체
                continue
            other_type = types.get(other.type_id)
            others.append(
                f"{other_type.label if other_type else ''} "
                f"「{shown.get(other.id, other.label)}」"
            )
        recommended, confidence = services.recommend(row, len(others))
        evidence = [
            f"문서: {s_type.label} 「{document}」 · "
            f"{labels.get((s.type_id, row.key), row.key)}",
            f"문장: {row.snippet}" if row.snippet else "문장: (없음)",
            f"맞은 이름: {services.MATCH_LABELS.get(row.matched, row.matched)} · "
            f"본문에 {row.count}번"
            + (
                f" · 적힌 모양 {', '.join('「' + str(one) + '」' for one in row.surfaces)}"
                if len(row.surfaces or []) > 1
                else ""
            ),
        ]
        if others:
            evidence.append(f"같은 말에 맞은 다른 객체: {', '.join(others)}")
        reason = (
            f"{services.MATCH_LABELS.get(row.matched, row.matched)}로 맞았고 다른 객체와 "
            "겹치지 않습니다 — 「연결」 을 앞에 둡니다."
            if recommended
            else "같은 말이 다른 객체에도 맞습니다 — 문장을 보고 맞는 것을 연결하세요."
        )
        blocked = None
        if not (editor(s_type, s) or editor(t_type, t)):
            blocked = "문서를 가진 객체나 가리킨 객체를 수정할 수 있는 사람만 정합니다."
        items.append(
            Item(
                kind=KIND,
                id=str(row.id),
                question=services.question(document, row, t_type.label, target_label),
                evidence=evidence,
                choices=list(CHOICES),
                recommended=recommended,
                confidence=confidence,
                reason=reason,
                type_slug=s_type.slug,
                type_label=s_type.label,
                workspace_id=s.owner_workspace_id,
                group=f"{s.id}:{row.key}:{surface.casefold()}",
                group_label=f"「{document}」 의 「{surface}」",
                blocked=blocked,
                link=f"/o/{s_type.slug}/{s.id}",
                signature=signature,
                priority=float(confidence or 0.5),
                payload={"link_id": str(row.id)},
            )
        )
    notes: list[str] = []
    if total > CAP:
        notes.append(
            f"확인 전이 {total:,}건이라 추천할 만한 {CAP:,}건만 읽었습니다 — 처리하면 다음 "
            "것이 표시됩니다."
        )
    return Collected(items=items, total=total, notes=notes)


def _row(db: Session, item: Item) -> DocumentNameLink:
    found = db.get(DocumentNameLink, uuid.UUID(item.id))
    if found is None or not found.present:
        raise Conflict(
            code("REVIEW", 6), "그 이름이 그 사이 본문에서 지워졌거나 다시 찾아 사라졌습니다."
        )
    return found


def check(db: Session, user: User, item: Item, value: str) -> Check:
    if value == IGNORE:
        return Check(
            status="apply",
            effect=f"「{item.question}」 무시 — 적힌 모양 · 다른 객체가 바뀌기 전까지 "
            "표시하지 않음",
            choice_label="무시",
            rows=0,
            undoable=True,
        )
    choice = next((one for one in CHOICES if one.value == value), None)
    if choice is None:
        return Check(
            status="blocked",
            effect="",
            choice_label=value,
            message="연결(linked) · 아님(dismissed) 중에서 선택하세요.",
        )
    effect = item.question.replace(" 에 연결할까요?", "")
    try:
        row = _row(db, item)
    except AppError as gone:
        return Check(
            status="blocked", effect="", choice_label=choice.label, message=gone.message
        )
    if row.status != "open":
        return Check(
            status="blocked",
            effect=effect,
            choice_label=choice.label,
            message=f"그 사이 「{services.STATUS_LABELS.get(row.status, row.status)}」 으로 "
            "정해졌습니다.",
        )
    denied = services.decide_blocker(db, user, row)
    if denied is not None:
        return Check(
            status="blocked", effect=effect, choice_label=choice.label, message=denied.message
        )
    return Check(
        status="apply",
        effect=f"{effect} — {choice.label}",
        choice_label=choice.label,
        rows=1,
        undoable=True,
    )


def apply(db: Session, user: User, item: Item, value: str, _in_job: bool) -> Applied:
    if value == IGNORE:
        return Applied(rows=0, undo={"op": "ignore"})
    if value not in ("linked", "dismissed"):
        raise Conflict(code("REVIEW", 6), "연결(linked) · 아님(dismissed) 중에서 선택하세요.")
    row = _row(db, item)
    services.decide_row(db, user, row.id, value, via="review")
    return Applied(rows=1, undo={"op": value, "link_id": str(row.id)})


def undo(db: Session, user: User, data: dict[str, Any], apply: bool) -> tuple[bool, str]:
    if data.get("op") == "ignore":
        return True, "무시를 거두고 다시 표시"
    if data.get("op") not in ("linked", "dismissed"):
        return False, "복원할 수 없는 결정입니다."
    raw = str(data.get("link_id") or "")
    row = db.get(DocumentNameLink, uuid.UUID(raw)) if _is_uuid(raw) else None
    if row is None:
        return False, "그 이름이 본문에서 지워졌거나 문서가 삭제됐습니다."
    if row.status != data.get("op"):
        return False, "그 사이 다른 판단으로 바뀌었습니다 — 복원할 것이 없음."
    denied = services.decide_blocker(db, user, row)
    if denied is not None:
        return False, denied.message
    if apply:
        services.decide_row(db, user, row.id, "open", via="review")
    return True, "다시 「확인 전」 으로"


#: 결정 기록의 물음 — 이름을 실을 수 없을 때. 그 줄이 지금 없으면(본문에서 사라진 확인 전 ·
#: 영구 삭제된 객체의 줄은 지워진다) 무엇을 가리켰는지 다시 확인할 수 없고, 문서를 가진 객체를
#: 못 보면 적힌 모양과 가리킨 객체도 그 문서의 내용이다.
GONE_QUESTION = (
    "문서 속 이름의 판단 — 그 이름을 지금 찾을 수 없어(본문에서 삭제됐거나 문서가 삭제됨) "
    "문서와 객체의 이름을 표시하지 않습니다"
)
HIDDEN_QUESTION = "문서 속 이름의 판단 — 볼 수 없는 객체의 문서라 이름을 표시하지 않습니다"


def shown_decisions(
    db: Session, viewer: User, decisions: Sequence[Any]
) -> dict[uuid.UUID, registry.Shown]:
    """결정 기록의 물음을 **보는 사람의 눈으로**(ADR 0112, `Provider.shown_decisions`) — 고른
    값 이름은 「연결」 · 「아님」 · 「무시」, 말은 이름 없는 거절 까닭이라 그대로 둔다.

    물음은 정한 때의 문서와 가리킨 객체의 이름을 박아 둔다(`services.question`). 결정 기록은
    정한 사람 말고도 문서 쪽 부서의 관리자가 보는데, 가리킨 객체는 그 관리자에게 타입 · 값
    규칙으로 가려졌을 수 있다 — 상세가 404 인 객체의 이름이 결정 기록 · 묶음 복원의 미리 보기에
    섰다(2026-12-19 점검). 그래서 지금 보이는지로 다시 짓는다:

    - 가리킨 객체를 못 보면 그 이름만 「(볼 수 없는 객체)」 로 — 적힌 모양 · 타입은 객체 이력의
      같은 판단 줄처럼 남긴다(적힌 모양은 보이는 문서의 글이다).
    - 문서를 가진 객체를 못 보면(그 뒤에 다른 부서로 옮겨 가 가려졌으면) 이름 없는 물음 —
      적힌 모양과 가리킨 객체도 그 문서의 내용이다.
    - 그 줄이 지금 없으면 무엇을 가리켰는지 확인할 수 없어 이름 없는 물음.

    못 볼 것이 있을 수 없는 사람(전원 조회 설치에서 타입 · 값 규칙에 안 걸리는 사람)에게는
    아무것도 묻지 않는다."""
    if viewer.is_system_admin or not decisions:
        return {}
    if not viewlimits.limits_of(viewer).hides_objects and sees_every_department(viewer):
        return {}
    wanted = {
        one.id: uuid.UUID(str(one.item_id)) for one in decisions if _is_uuid(str(one.item_id))
    }
    rows: dict[uuid.UUID, DocumentNameLink] = {}
    for part in chunks(sorted(set(wanted.values()))):
        rows.update(
            (row.id, row)
            for row in db.scalars(
                select(DocumentNameLink).where(DocumentNameLink.id.in_(part))
            )
        )
    hidden = system.hidden_objects(
        db, viewer, {one for row in rows.values() for one in (row.object_id, row.target_id)}
    )
    # 가리킨 객체의 이름만 가릴 줄 — 문서의 지금 이름과 가리킨 객체의 타입 이름을 읽는다.
    masked = [
        row for row in rows.values() if row.object_id not in hidden and row.target_id in hidden
    ]
    named: dict[uuid.UUID, ObjectInstance] = {}
    for part in chunks(
        sorted({one for row in masked for one in (row.object_id, row.target_id)})
    ):
        named.update(
            (one.id, one)
            for one in db.scalars(select(ObjectInstance).where(ObjectInstance.id.in_(part)))
        )
    shown = display.labels(db, viewer, [one for one in named.values() if one.id not in hidden])
    types: dict[uuid.UUID, str] = {}
    if named:
        types = dict(
            db.execute(
                select(ObjectType.id, ObjectType.label).where(
                    ObjectType.id.in_({one.type_id for one in named.values()})
                )
            )
            .tuples()
            .all()
        )
    questions: dict[uuid.UUID, str] = {}
    for one in decisions:
        link_id = wanted.get(one.id)
        row = rows.get(link_id) if link_id is not None else None
        if row is None:
            questions[one.id] = GONE_QUESTION
            continue
        if row.object_id in hidden:
            questions[one.id] = HIDDEN_QUESTION
            continue
        if row.target_id not in hidden:
            continue
        document = named.get(row.object_id)
        target = named.get(row.target_id)
        if document is None or target is None:
            # 그 사이 지워졌다(영구 삭제) — 줄도 함께 지워지는 것이라 확인할 수 없는 것과 같다.
            questions[one.id] = GONE_QUESTION
            continue
        questions[one.id] = services.question(
            shown.get(document.id, document.label),
            row,
            types.get(target.type_id, ""),
            system.HIDDEN_LABEL,
        )
    return {
        one.id: registry.Shown(
            question=questions[one.id], choice_label=one.choice_label, message=one.message
        )
        for one in decisions
        if one.id in questions
    }


DOCUMENT_NAME = registry.Provider(
    kind=KIND,
    label="문서 속 이름",
    description="문서 본문에 링크 없이 적힌 객체 이름 — 연결하면 그 객체의 「이 객체를 언급한 "
    "문서」 에 서고, 아님이면 같은 이름을 다시 묻지 않습니다. 본문은 고치지 않습니다.",
    link="/review?kind=document_name",
    can_view=_manager,
    collect=collect,
    check=check,
    apply=apply,
    undo=undo,
    shown_decisions=shown_decisions,
    order=57,
)

PROVIDERS = (DOCUMENT_NAME,)
