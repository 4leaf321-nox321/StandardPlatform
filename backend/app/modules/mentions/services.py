"""문서 속 이름(ADR 0122) — 읽기 · 판단 · 설정.

    document_names   문서 하나의 「본문에서 찾은 이름」
    object_mentions  객체 하나의 「이 객체를 언급한 문서」(링크 + 연결한 이름)와 확인 전
    decide_row       연결 · 아님 · 되돌리기 — 문서나 가리킨 객체를 수정할 수 있는 사람
    scan_now         문서 하나를 지금 찾는 작업을 넣는다(그 문서를 수정할 수 있는 사람)
    target_states    서버 화면 — 축 타입마다 켬 · 이름 · 수
    set_targets      켬 · 이름을 바꾼다(시스템 관리자)
    move_on_merge    병합 — 진 객체를 가리킨 줄과 진 객체 문서의 판단을 이긴 객체로(ADR 0106)

**보이는 것** — 문서를 가진 객체와 가리킨 객체를 **둘 다** 볼 수 있을 때만. 문서 칸에는 칸
규칙(열람 제한)을 걸 수 없으므로(ONTOLOGY-0120) 문서를 가진 객체가 보이면 본문도 보인다. 그리고
**문서 속성이 아직 있을 때만**(`scan.document_defined`) — 속성을 지우면 본문 · 줄은 남지만(다시
만들면 돌아온다) 그 문서는 열 수 없다(OBJECTS-0148).
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Iterable
from typing import Any

from sqlalchemy import (
    Integer,
    Select,
    String,
    Subquery,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    null,
    select,
    tuple_,
    union_all,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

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
#: 「이 객체를 언급한 문서」 의 확인 전 — 최근 것부터 이만큼만 싣고 나머지는 수로.
UNCONFIRMED_SHOWN = 50
#: 「이 객체를 언급한 문서」 한 쪽의 수(링크 + 연결한 이름, 최근에 고친 문서부터) — 넘으면 쪽을
#: 넘긴다(`offset`). 링크마다 그 문장을 본문에서 잘라 받는 수이기도 하다(전에는 문장만 100편
#: 까지였고 줄은 상한이 없었다).
MENTIONS_PAGE = 100
#: 링크 언급의 문장을 뽑을 때 DB 에서 받는 링크 앞뒤의 글자 수 — 문장(`finder.SNIPPET_MAX`)보다
#: 넉넉히. 본문은 통째로 받지 않는다(I4).
LINK_WINDOW = 1000

_STATUS_ORDER = {"open": 0, "linked": 1, "dismissed": 2}


def recommend(row: DocumentNameLink, rivals: int) -> tuple[str | None, float | None]:
    """추천과 확신도 — 같은 말에 맞은 다른 객체가 없을 때만 「연결」.

    `rivals` 는 **보는 사람이 볼 수 있는** 다른 객체의 수다(`rival_objects`). 못 보는 객체로
    추천이 빠지면 그 빠짐이 「같은 말에 맞은 숨은 객체가 있다」 를 알린다 — 있다는 것 자체가
    샌다(ADR 0122 §5). 문서 칸의 「모두 연결」 도 보이는 다른 객체가 없는 줄을 고른다."""
    if rivals:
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


def rival_objects(
    db: Session, user: User, rows: Iterable[DocumentNameLink]
) -> dict[uuid.UUID, ObjectInstance]:
    """줄들의 「같은 말에 맞은 다른 객체」 가운데 **보이는 것**(지우지 않은). 못 보는 것은
    「볼 수 없는 객체」 로도 세지 않는다 — 문서 칸 · 검토함 · 추천이 이것만 쓴다
    (ADR 0122 §5)."""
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
    객체를 볼 수 있는 것만. 확인 전 → 연결 → 아님 차례. 문서 속성을 지웠으면 줄이 없다(그
    문서는 열 수 없다). 보이는 확인 전이 한 무리(가리킨 객체의 소유 부서 · 타입)의 상한
    (`scan.OPEN_PER_DOCUMENT`)에 닿았으면 `notes` 에 그 말."""
    owner, owner_type = _visible_object(db, user, object_id)
    document = db.get(ObjectDocument, (owner.id, key))
    scanned = db.get(DocumentNameScan, (owner.id, key))
    defined = _defined(db, owner, key)
    target = aliased(ObjectInstance)
    found = (
        list(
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
        if defined
        else []
    )
    editor = access.Editor(db, user)
    mine = editor(owner_type, owner)
    rivals = rival_objects(db, user, (row for row, _t in found))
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
    notes: list[str] = []
    # 확인 전이 한 편의 상한에 닿았으면 그렇다고 — 목록이 전부라고 읽지 않게. 상한은 가리킨
    # 객체의 (소유 부서, 타입)마다라(`scan._beyond_cap`) 이 사람에게 보이는 줄을 그 무리마다
    # 센다. 조회 범위 · 타입 규칙은 무리를 통째로 보이거나 가리므로 보이는 무리의 자리는 보이는
    # 객체만 채운다 — 못 보는 객체의 이름이 몇 개 적혔는지는 줄 수로도 이 말로도 새지 않는다
    # (ADR 0122 §5). 값 규칙으로만 가려지는 객체는 같은 무리에 들어 남는 틈이다.
    opened = Counter(
        (one.owner_workspace_id, one.type_id) for row, one in found if row.status == "open"
    )
    if any(count >= scan.OPEN_PER_DOCUMENT for count in opened.values()):
        notes.append(
            "「확인 전」 은 한 문서에서 소유 부서 · 타입이 같은 객체마다 처음 나온 이름부터 "
            f"{scan.OPEN_PER_DOCUMENT}개까지입니다 — 정한 뒤 다시 찾으면(「지금 찾기」 · "
            "문서 저장 · 하루 한 번) 다음 이름이 「확인 전」 으로 섭니다."
        )
    return DocumentNamesOut(
        object_id=owner.id,
        key=key,
        revision=document.revision if document is not None else 0,
        scanned_revision=scanned.revision if scanned is not None else None,
        scanned_at=scanned.scanned_at if scanned is not None else None,
        enabled=bool(scan.targets(db)),
        can_scan=mine and session and defined,
        rows=rows,
        notes=notes,
    )


def _defined(db: Session, owner: ObjectInstance, key: str) -> bool:
    """그 객체의 타입에 문서 속성 `key` 가 아직 있나(`scan.document_defined`)."""
    return bool(db.scalar(select(scan.document_defined(owner.type_id, key))))


def _uuid_or_none(raw: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def scan_now(db: Session, user: User, object_id: uuid.UUID, key: str) -> Any:
    """문서 하나를 지금 찾는 **작업**을 넣는다(`scan.enqueue_document`) — 그 문서를 수정할
    수 있는 사람. 넣은 작업(아직 쓴 적 없는 문서 · 문서 속성을 지운 문서면 찾을 것이 없어
    None). **부르는 쪽이 커밋한다.**

    요청 안에서 찾지 않는다 — 찾기는 본문 길이에 비례하지만 100만 자 문서 하나가 몇 초를
    쓰고, 그동안 요청을 받은 웹 프로세스가 묶인다(C2, 2026-12-19 — 그때의 이차 시간
    정규식으로는 한 번의 클릭이 uvicorn 프로세스 하나를 감독자의 5초 확인에 걸려 죽게
    했다)."""
    owner, owner_type = _visible_object(db, user, object_id)
    if not access.can_edit(db, user, owner_type, owner):
        raise Forbidden(
            code("MENTIONS", 2),
            "이 문서를 수정할 수 있는 사람만 「지금 찾기」 를 합니다 — 다른 사람은 1분 안에 "
            "워커가 찾은 것을 봅니다.",
        )
    if not scan.targets(db):
        raise Conflict(
            code("MENTIONS", 3),
            "이름을 찾을 타입이 없습니다 — 시스템 관리자가 서버 화면의 「문서 속 이름 찾기」 "
            "에서 타입을 선택합니다.",
        )
    if db.get(ObjectDocument, (owner.id, key)) is None or not _defined(db, owner, key):
        return None
    return scan.enqueue_document(db, user, owner.id, key)


# --- 객체 하나
# ----------------------------------------------------------------------------------


def _link_span(body: str, target_id: uuid.UUID) -> tuple[int, int] | None:
    """본문(또는 그 둘레)에서 그 객체를 가리킨 첫 링크의 자리 — `[글](/o/타입/id)` 통째로
    (없으면 주소만). id 는 대소문자를 가리지 않고 찾되 본문을 소문자로 베끼지 않는다."""
    found = re.search(re.escape(str(target_id)), body, re.IGNORECASE)
    if found is None:
        return None
    at, end = found.start(), found.end()
    line_start = body.rfind("\n", 0, at) + 1
    opener = body.rfind("](", line_start, at)
    bracket = body.rfind("[", line_start, opener) if opener >= 0 else -1
    closer = body.find(")", end)
    if bracket >= 0 and closer >= 0:
        return bracket, closer + 1
    return max(body.rfind("/o/", line_start, at), line_start), end


def _link_excerpts(
    db: Session, target_id: uuid.UUID, documents: set[tuple[uuid.UUID, str]]
) -> dict[tuple[uuid.UUID, str], str]:
    """문서마다 그 객체를 가리킨 첫 링크의 둘레(앞뒤 `LINK_WINDOW` 자) — **DB 에서 잘라
    받는다.**

    전에는 문장 하나를 뽑으려고 본문을 100편까지 통째로 받아 편마다 소문자 사본을 만들었다 —
    20만 자 백서 100편이 한 객체를 링크하면 상세를 열 때마다 2,000만 자(I4, 2026-12-19). 둘레가
    문장(`finder.SNIPPET_MAX`)보다 넉넉해 문장은 본문 전체로 뽑은 것과 같다 — 줄이 둘레 밖으로
    이어지면 둘레 안의 그 줄이 문장보다 길어 「…」 가 그대로 붙는다."""
    if not documents:
        return {}
    needle = str(target_id)
    body = ObjectDocument.body
    # 링크의 id 는 보통 소문자다 — 그대로 못 찾았을 때만 소문자로 베껴 찾는다.
    at = func.coalesce(
        func.nullif(func.strpos(body, needle, type_=Integer), 0),
        func.strpos(func.lower(body), needle, type_=Integer),
        type_=Integer,
    )
    excerpt = func.substr(
        body, func.greatest(at - LINK_WINDOW, 1), 2 * LINK_WINDOW + len(needle)
    )
    return {
        (object_id, key): text or ""
        for object_id, key, text in db.execute(
            select(ObjectDocument.object_id, ObjectDocument.key, excerpt).where(
                tuple_(ObjectDocument.object_id, ObjectDocument.key).in_(sorted(documents))
            )
        ).tuples()
    }


def _has_link(target_id: uuid.UUID) -> ColumnElement[bool]:
    """그 줄의 문서가 본문에서 이 객체를 링크로도 가리켰나 — 그러면 이름은 빼고 링크 하나로
    (저장으로 링크가 막 생겼고 아직 다시 찾기 전)."""
    return exists().where(
        ObjectDocumentMention.object_id == DocumentNameLink.object_id,
        ObjectDocumentMention.key == DocumentNameLink.key,
        ObjectDocumentMention.target_id == target_id,
    )


def _named(user: User, target_id: uuid.UUID, status: str, *columns: Any) -> Select[Any]:
    """이 객체를 가리킨 이름 줄(상태 하나) — 본문에 있고, 문서를 볼 수 있고, 문서 속성이 아직
    있고, 같은 문서에 링크가 없는 것. `columns` 를 주면 그 칸만(안 주면 줄과 문서를 가진
    객체)."""
    source = aliased(ObjectInstance)
    return (
        (select(*columns) if columns else select(DocumentNameLink, source))
        .select_from(DocumentNameLink)
        .join(source, source.id == DocumentNameLink.object_id)
        .where(
            DocumentNameLink.target_id == target_id,
            DocumentNameLink.present.is_(True),
            DocumentNameLink.status == status,
            source.deleted_at.is_(None),
            visible_owner_clause(user, source.owner_workspace_id),
            scan.document_defined(source.type_id, DocumentNameLink.key),
            ~_has_link(target_id),
        )
    )


def _listed(user: User, target_id: uuid.UUID) -> Subquery:
    """「이 객체를 언급한 문서」 의 줄 — 링크(`link`)와 연결한 이름(`name`)을 한 표로: (문서를
    가진 객체, 키, via, 이름 줄 id)."""
    source = aliased(ObjectInstance)
    links = (
        select(
            ObjectDocumentMention.object_id.label("object_id"),
            ObjectDocumentMention.key.label("key"),
            literal("link", String).label("via"),
            cast(null(), PgUUID(as_uuid=True)).label("link_id"),
        )
        .join(source, source.id == ObjectDocumentMention.object_id)
        .where(
            ObjectDocumentMention.target_id == target_id,
            source.deleted_at.is_(None),
            visible_owner_clause(user, source.owner_workspace_id),
            scan.document_defined(source.type_id, ObjectDocumentMention.key),
        )
    )
    names = _named(
        user,
        target_id,
        "linked",
        DocumentNameLink.object_id,
        DocumentNameLink.key,
        literal("name", String),
        DocumentNameLink.id,
    )
    return union_all(links, names).subquery()


def _recent(object_id: Any, key: Any) -> tuple[Any, ...]:
    """최근에 고친 문서부터 — 같으면 문서를 가진 객체 · 키 차례(쪽이 흔들리지 않게)."""
    return (ObjectDocument.updated_at.desc().nulls_last(), object_id, key)


def object_mentions(
    db: Session,
    user: User,
    object_id: uuid.UUID,
    *,
    offset: int = 0,
    limit: int | None = None,
) -> ObjectMentionsOut:
    """이 객체를 언급한 문서 — 본문의 링크와 사람이 연결한 이름(둘 다 문서를 볼 수 있는
    것만)을 **최근에 고친 문서부터 한 쪽씩**(`MENTIONS_PAGE` 까지, 전체 수는 `mentions_total`),
    그리고 이 객체의 이름이 적혔는데 아직 확인 전인 문서(최근 것부터 `UNCONFIRMED_SHOWN` 건,
    전체 수는 `unconfirmed_total`). 문서 속성을 지운 문서는 어느 쪽에도 없다 — 따라가도 열 수
    없다(OBJECTS-0148).

    수는 세기만 하고 줄은 보일 만큼만 읽는다 — 전에는 연결 · 확인 전 · 링크를 문서를 가진
    객체와 함께 모두 읽은 뒤 잘랐다(I5, 2026-12-19: 3년치 회의록 수천 편에 적힌 부품은 상세를
    열 때마다 수천 줄). 링크의 문장은 그 둘레만 DB 에서 받는다(`_link_excerpts`, I4)."""
    row, row_type = _visible_object(db, user, object_id)
    size = MENTIONS_PAGE if limit is None else max(1, min(limit, MENTIONS_PAGE))
    start = max(0, offset)
    listed = _listed(user, row.id)
    mentions_total = int(db.scalar(select(func.count()).select_from(listed)) or 0)
    page: list[tuple[uuid.UUID, str, str, uuid.UUID | None]] = []
    if mentions_total > start:
        page = [
            (source_id, key, via, link_id)
            for source_id, key, via, link_id in db.execute(
                select(listed.c.object_id, listed.c.key, listed.c.via, listed.c.link_id)
                .outerjoin(
                    ObjectDocument,
                    and_(
                        ObjectDocument.object_id == listed.c.object_id,
                        ObjectDocument.key == listed.c.key,
                    ),
                )
                .order_by(*_recent(listed.c.object_id, listed.c.key), listed.c.via)
                .offset(start)
                .limit(size)
            ).tuples()
        ]
    unconfirmed_total = int(
        db.scalar(
            select(func.count()).select_from(
                _named(user, row.id, "open", DocumentNameLink.id).subquery()
            )
        )
        or 0
    )
    opened: list[tuple[DocumentNameLink, ObjectInstance]] = []
    if unconfirmed_total:
        opened = list(
            db.execute(
                _named(user, row.id, "open")
                .outerjoin(
                    ObjectDocument,
                    and_(
                        ObjectDocument.object_id == DocumentNameLink.object_id,
                        ObjectDocument.key == DocumentNameLink.key,
                    ),
                )
                .order_by(*_recent(DocumentNameLink.object_id, DocumentNameLink.key))
                .limit(UNCONFIRMED_SHOWN)
            ).tuples()
        )

    named_ids = [link_id for *_rest, link_id in page if link_id is not None]
    links_by_id = (
        {
            one.id: one
            for one in db.scalars(
                select(DocumentNameLink).where(DocumentNameLink.id.in_(named_ids))
            )
        }
        if named_ids
        else {}
    )
    wanted = {source_id for source_id, *_rest in page} - {s.id for _l, s in opened}
    sources = {s.id: s for _l, s in opened}
    if wanted:
        sources.update(
            (one.id, one)
            for one in db.scalars(select(ObjectInstance).where(ObjectInstance.id.in_(wanted)))
        )
    types = _types(db, (s.type_id for s in sources.values()))
    shown = display.labels(db, user, list(sources.values()))
    labels = _property_labels(
        db,
        [
            *((sources[s].type_id, key) for s, key, *_r in page if s in sources),
            *((s.type_id, link.key) for link, s in opened),
        ],
    )
    excerpts = _link_excerpts(
        db, row.id, {(s, key) for s, key, via, _l in page if via == "link"}
    )
    editor = access.Editor(db, user)
    mine = editor(row_type, row)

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

    def by_name(link: DocumentNameLink, source_row: ObjectInstance) -> MentionOut:
        source_type = types.get(source_row.type_id)
        return MentionOut(
            **base(source_row, link.key),
            via="name",
            surfaces=[str(s) for s in link.surfaces or []],
            snippet=link.snippet,
            link_id=link.id,
            status=link.status,  # type: ignore[arg-type]
            can_decide=mine or (source_type is not None and editor(source_type, source_row)),
        )

    mentions: list[MentionOut] = []
    for source_id, key, via, link_id in page:
        source_row = sources.get(source_id)
        if source_row is None:
            continue
        if via == "link":
            excerpt = excerpts.get((source_id, key), "")
            span = _link_span(excerpt, row.id) if excerpt else None
            mentions.append(
                MentionOut(
                    **base(source_row, key),
                    via="link",
                    snippet=finder.snippet(excerpt, *span) if span else "",
                )
            )
            continue
        link = links_by_id.get(link_id) if link_id is not None else None
        if link is not None:
            mentions.append(by_name(link, source_row))
    notes: list[str] = []
    if unconfirmed_total > UNCONFIRMED_SHOWN:
        notes.append(
            f"확인 전이 {unconfirmed_total:,}건이라 최근 문서의 {UNCONFIRMED_SHOWN}건만 "
            "보입니다 — 검토함의 「문서 속 이름」 에서 모두 볼 수 있습니다."
        )
    return ObjectMentionsOut(
        mentions=mentions,
        mentions_total=mentions_total,
        offset=start,
        limit=size,
        unconfirmed=[by_name(link, source_row) for link, source_row in opened],
        unconfirmed_total=unconfirmed_total,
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
        # 이 사람에게 보였을 추천 — 검토함과 같게 보이는 다른 객체로만 정한다.
        recommended, confidence = recommend(row, len(rival_objects(db, user, [row])))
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
    """축 타입마다 — 찾나 · 어느 이름으로 · 객체 수 · 찾은 줄 수(본문에 있고, 문서를 가진
    객체와 문서 속성이 남은 것)."""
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
    # 줄 수 · 문서 수는 다른 곳(문서 칸 · 언급 · 검토함)에 서는 문서의 것만 센다 — 문서를 가진
    # 객체를 지웠거나 그 문서 속성을 지운 문서는 찾지도 보이지도 않는데(I2), 여기서만 세던 때는
    # 서버 화면의 수가 어디에도 없는 줄 · 문서를 말했다(2026-12-19).
    source = aliased(ObjectInstance)
    counts: dict[tuple[uuid.UUID, str], int] = {
        (type_id, status): int(total)
        for type_id, status, total in db.execute(
            select(ObjectInstance.type_id, DocumentNameLink.status, func.count())
            .join(ObjectInstance, ObjectInstance.id == DocumentNameLink.target_id)
            .join(source, source.id == DocumentNameLink.object_id)
            .where(
                DocumentNameLink.present.is_(True),
                ObjectInstance.deleted_at.is_(None),
                source.deleted_at.is_(None),
                scan.document_defined(source.type_id, DocumentNameLink.key),
            )
            .group_by(ObjectInstance.type_id, DocumentNameLink.status)
        ).tuples()
    }
    documents = int(
        db.scalar(
            select(func.count())
            .select_from(ObjectDocument)
            .join(ObjectInstance, ObjectInstance.id == ObjectDocument.object_id)
            .where(
                ObjectInstance.deleted_at.is_(None),
                scan.document_defined(ObjectInstance.type_id, ObjectDocument.key),
            )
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
    """객체 병합(ADR 0106) — 진 쪽을 가리킨 줄을 이긴 쪽으로, 진 쪽 문서에서 사람이 정한 것
    (연결 · 아님)을 이긴 쪽의 같은 문서로. 옮긴 줄 수. **커밋하지 않는다**(병합과 같은
    트랜잭션).

    - 같은 자리(문서 · 키 · 가리킨 객체)에 이긴 쪽의 줄이 이미 있으면 그 줄을 두고(확인 전이면
      진 쪽의 판단을 받는다) 진 쪽의 줄을 지운다.
    - 병합 뒤 자기 언급이 되는 줄(이긴 쪽 문서가 진 쪽을, 진 쪽 문서가 이긴 쪽을 적은 것)은
      지운다.
    - 진 쪽 문서의 **판단**도 옮긴다. 병합은 진 쪽 본문을 이긴 쪽의 같은 칸으로 옮기거나 뒤에
      붙이므로(`lifecycle._carry_rest`) 이긴 쪽 문서를 다시 찾으면 같은 이름이 다시 나온다 —
      판단을 진 쪽(되살릴 수 없다, OBJECTS-0164)에 두면 그 이름을 처음부터 다시 물었다(I3,
      2026-12-19). 확인 전은 옮기지 않는다 — 다시 찾으면 본문에 있는 것만 다시 선다. 진 쪽
      본문이 이긴 쪽 문서에 실리지 않은 칸(붙이면 상한을 넘어 진 쪽에 남긴 칸)의 판단은 숨겨
      옮긴다(`present` 거짓) — 그 이름이 이긴 쪽 문서에 적히면 그대로 돌아온다."""
    moved = 0
    for row in list(
        db.scalars(select(DocumentNameLink).where(DocumentNameLink.target_id == loser_id))
    ):
        if row.object_id == winner_id:
            db.delete(row)
            continue
        if _folded(db, row, row.object_id, winner_id):
            continue
        row.target_id = winner_id
        moved += 1
    judged = list(
        db.scalars(
            select(DocumentNameLink).where(
                DocumentNameLink.object_id == loser_id, DocumentNameLink.status != "open"
            )
        )
    )
    carried = _carried(db, loser_id, winner_id, {row.key for row in judged})
    for row in judged:
        if row.target_id in (winner_id, loser_id):
            db.delete(row)
            continue
        if _folded(db, row, winner_id, row.target_id):
            continue
        row.object_id = winner_id
        row.present = bool(row.present) and row.key in carried
        moved += 1
    db.flush()
    return moved


def _folded(
    db: Session, row: DocumentNameLink, object_id: uuid.UUID, target_id: uuid.UUID
) -> bool:
    """병합으로 `row` 가 갈 자리(`object_id` 의 같은 키 · `target_id`)에 줄이 이미 있으면 그
    줄을 두고 `row` 를 지운다 — 그 줄이 확인 전이면 `row` 의 판단을 넘긴다. 있었으면 참."""
    kept = db.scalar(
        select(DocumentNameLink).where(
            DocumentNameLink.object_id == object_id,
            DocumentNameLink.key == row.key,
            DocumentNameLink.target_id == target_id,
        )
    )
    if kept is None:
        return False
    if kept.status == "open" and row.status != "open":
        kept.status = row.status
        kept.decided_by_id = row.decided_by_id
        kept.decided_at = row.decided_at
    db.delete(row)
    return True


def _carried(
    db: Session, loser_id: uuid.UUID, winner_id: uuid.UUID, keys: set[str]
) -> set[str]:
    """진 쪽 본문이 이긴 쪽의 같은 문서에 실린 칸 — 병합이 빈 칸에 옮겼거나 뒤에 붙였거나
    처음부터 같았다(`lifecycle._carry_rest` 가 이 갈고리보다 먼저 쓴다). 붙이면 상한을 넘어 진
    쪽에 남긴 칸은 아니다."""
    if not keys:
        return set()
    bodies = {
        (one.object_id, one.key): one.body or ""
        for one in db.scalars(
            select(ObjectDocument).where(
                ObjectDocument.object_id.in_((loser_id, winner_id)),
                ObjectDocument.key.in_(sorted(keys)),
            )
        )
    }
    out: set[str] = set()
    for key in keys:
        body = bodies.get((loser_id, key), "").replace("\r\n", "\n")
        if body.strip() and body in bodies.get((winner_id, key), ""):
            out.add(key)
    return out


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
