"""문서 속 이름 찾기(ADR 0122) — 켠 타입의 이름으로 사전을 짓고 문서를 훑어
`document_name_links` 에 적는다.

    targets           켠 타입 → 어느 이름(식별자 · 이름 · 별칭)으로 찾나
    dictionary        그 이름들의 사전 — 작업 한 차례에 한 번 짓는다
    scan_document     문서 하나를 훑어 적는다(「지금 찾기」 와 작업이 같은 함수)
    run               작업(`mention_scan`)의 본문 — 찾을 차례인 문서를 차례(`due_order`)대로
    run_document      작업(`mention_scan_document`)의 본문 — 「지금 찾기」 의 문서 하나
    enqueue_document  「지금 찾기」 — 문서 하나를 찾는 작업을 넣는다(요청 안에서 찾지 않는다)
    schedule          워커가 1분마다 — 찾을 차례인 문서가 있으면 작업을 넣는다

**본문은 고치지 않는다** — 찾은 것과 사람의 판단은 따로 둔다. 저장(`documents.write_body`)이
본문의 링크 언급을 통째로 다시 적으므로, 거기 섞으면 다음 저장에 사람의 판단이 사라진다.

찾을 문서 — 지우지 않은 객체의, **문서 속성이 아직 있는** 문서(`document_defined`). 속성을
지워도 본문은 남지만(다시 만들면 돌아온다) 그 문서는 열 수 없다(OBJECTS-0148) — 찾지도, 묻지도
않는다.

한 편에서 「확인 전」 으로 두는 이름은 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로
`OPEN_PER_DOCUMENT` 개까지다 — 찾기는 본문 길이에 비례하지만 적기는 이름마다 한 줄이라, 상한이
없으면 이름이 수만 개 적힌 문서 한 편이 워커를 몇십 초씩 쥐었다. 정하면 다음 찾기에서 다음 것이
선다. 무리마다 세는 까닭은 `_beyond_cap`.

찾을 차례 — 한 번도 안 본 문서, 본 뒤에 판이 바뀐 문서, 그리고 「전부」 의 표시(`mark`)보다
먼저 본 문서. 앞의 둘이 늘 먼저다 — 「전부」 를 도는 중에 고친 문서도 1분 안에 다시 찾는다.
「전부」 는 하루 한 번과 켠 타입 · 이름을 바꿨을 때 — 그사이 생긴 객체 · 바뀐 이름 · 새
별칭으로 옛 문서를 오래 안 본 것부터 다시 본다. 표시는 작업의 `params.mark` 에 있고, 한 차례가
시간에 걸려 멈추면 다음 차례가 같은 표시로 이어 간다.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, exists, func, or_, select, text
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
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import batches

log = logging.getLogger(__name__)

KIND = "mention_scan"
#: 「지금 찾기」 의 작업 — 문서 하나. `KIND` 와 따로라 차례(`busy` · `current_mark` · 마지막
#: 차례)에 섞이지 않고, 도는 `KIND` 는 이것이 기다리면 하던 묶음까지만 하고 비켜 준다.
DOCUMENT_KIND = "mention_scan_document"
#: 하루 한 번은 전부 — 그사이 생긴 객체 · 바뀐 이름 · 새 별칭으로 옛 문서를 다시 본다.
FULL_EVERY = timedelta(hours=24)
#: 지난 차례가 실패했으면 이만큼은 다시 넣지 않는다 — 같은 실패를 1분마다 쌓지 않게.
RETRY_AFTER = timedelta(hours=1)
#: 한 차례의 시간(초) — 넘으면 거기서 멈추고 남은 것은 다음 차례(1분 뒤).
RUN_SECONDS = 600.0
#: 이만큼의 문서마다 커밋한다 — 백만 자 문서 스무 편이 20초쯤이다.
BATCH = 20
#: 한 묶음이 이만큼(초)을 넘기면 남은 편은 다음 묶음으로 — 커밋하고 다른 작업이 기다리는지
#: 본다(`_others_waiting`). 묶음 사이에서만 보던 때는 무거운 문서 스무 편이 한 묶음이면 그동안
#: 다른 작업이 모두 기다렸다(C2 보완, 2026-12-19). 한 편은 늘 끝까지 찾는다.
BATCH_SECONDS = 10.0
#: 한 편에 세우는 「확인 전」 의 수 — 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로
#: (`_beyond_cap`). 넘는 이름은 이번에는 묻지 않는다(찾지 않은 것과 같다). 사람이 정해 확인
#: 전이 줄면 다음 찾기(「지금 찾기」 · 문서 저장 · 하루 한 번의 「전부」)에서 다음 것이 선다.
#: 정한 줄(연결 · 아님)은 세지 않고 늘 남긴다.
#:
#: 찾기는 본문 길이에 비례하지만 적기는 이름마다 한 줄이다 — 실측 한 줄에 0.6ms 남짓, 서로 다른
#: 이름 1만 3천 개가 적힌 한 편이 8.5초, 사전이 9만 건이면 한 편이 1분을 넘는다. 상한이 없던
#: 때는 문서를 수정할 수 있는 사람이 그런 문서를 몇 편 저장하면 워커가 그만큼 다른 작업을 못
#: 했고, 문서 칸 · 검토함이 한 편의 수천 줄로 덮였다(C2 보완, 2026-12-19). 무리마다라 한 편의
#: 줄은 무리 수만큼 늘 수 있다 — 그래도 사전의 객체 수를 넘지 않고, 묶음은 `BATCH_SECONDS` 에서
#: 끊는다.
OPEN_PER_DOCUMENT = 500
#: 찾을 차례를 한 번에 이만큼 뽑아 두고 `BATCH` 편씩 쓴다. 차례를 뽑는 질의는 문서 전부를
#: 찾아 본 기록에 바깥 조인해 줄 세우므로(색인으로 앞 몇 개를 못 집는다) 묶음마다 다시 뽑으면
#: 「전부」 한 바퀴가 문서 수의 제곱이 됐다 — 10만 편이면 그 질의가 5,000번(I6, 2026-12-19).
#: 이제 50번.
CHUNK = 2000
#: 뽑아 둔 차례를 이만큼(초) 썼으면 남았어도 다시 뽑는다 — 그 사이 고치거나 새로 쓴 문서가
#: 뽑아 둔 수천 편 뒤가 아니라 맨 앞에 선다. 화면이 말하는 「1분 안」 을 지키는 간격이다(I7).
REFRESH_SECONDS = 30.0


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

    - 새로 찾은 것은 「확인 전」 — 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로
      `OPEN_PER_DOCUMENT` 개까지(넘는 것은 이번에는 묻지 않는다, `_beyond_cap`).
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
    # 확인 전으로 둘 것은 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로 상한까지 — 넘는
    # 것은 찾지 않은 것과 같다(있던 확인 전 줄은 아래에서 지운다). 정한 줄은 세지 않는다. 모두
    # 합쳐 상한 아래면 어느 무리도 넘지 않으므로 무리를 묻지 않는다.
    asking = [
        target for target in found if target not in rows or rows[target].status == "open"
    ]
    if len(asking) > OPEN_PER_DOCUMENT:
        for target in _beyond_cap(db, asking, found):
            del found[target]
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


def _beyond_cap(
    db: Session, asking: list[uuid.UUID], found: dict[uuid.UUID, finder.Found]
) -> list[uuid.UUID]:
    """상한을 넘는 「확인 전」 — 가리킨 객체의 (소유 부서, 타입)마다 처음 나온 차례로
    `OPEN_PER_DOCUMENT` 개 뒤의 것.

    무리마다 세는 까닭 — 객체를 보이거나 가리는 판정 가운데 조회 범위
    (`VIEW_SCOPE=department`)는 소유 부서로, 열람 제한의 타입 규칙은 타입으로 정해져, 한 무리는
    보는 사람에게 통째로 보이거나 통째로 가려진다. 그래서 보이는 무리의 자리는 보이는 객체만
    채운다. 모든 객체를 한 번에 세던 때는 앞에 적힌 못 보는 객체의 이름이 자리를 먹은 만큼
    보이는 확인 전이 줄어, 문서를 수정할 수 있는 사람이 알아보려는 말을 맨 앞에 적고 보이는
    이름 500개를 뒤에 적으면 문서 칸의 「확인 전」 수로 그 말에 맞은 못 보는 객체의 수를 셀 수
    있었다(C2 최종 확인, 2026-12-19 — ADR 0122 §5 가 막는 것과 같은 정보). 값 규칙으로만
    가려지는 객체는 보이는 객체와 같은 무리에 든다 — 남는 틈이다(한 무리에 이름이 상한만큼
    적힌 문서에서만)."""
    groups = {
        object_id: (owner_id, type_id)
        for object_id, owner_id, type_id in db.execute(
            select(
                ObjectInstance.id, ObjectInstance.owner_workspace_id, ObjectInstance.type_id
            ).where(batches.any_of(ObjectInstance.id, asking))
        ).tuples()
    }
    by_group: dict[tuple[uuid.UUID | None, uuid.UUID] | None, list[uuid.UUID]] = {}
    for target in asking:
        by_group.setdefault(groups.get(target), []).append(target)
    beyond: list[uuid.UUID] = []
    for members in by_group.values():
        if len(members) > OPEN_PER_DOCUMENT:
            members.sort(key=lambda target: (found[target].first, str(target)))
            beyond.extend(members[OPEN_PER_DOCUMENT:])
    return beyond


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


def document_defined(type_id: Any, key: Any) -> ColumnElement[bool]:
    """그 타입에 문서 속성 `key` 가 아직 있나 — 칸(바깥 질의와 묶을 때)이든 값이든 받는다.

    속성을 지워도 본문(`object_documents`)과 찾은 줄은 남는다 — 같은 키로 다시 만들면
    돌아오게. 그동안 그 문서는 열 수 없으므로(OBJECTS-0148) 찾지도(`_documents`), 보이지도(문서
    칸 · 「이 객체를 언급한 문서」 · 검토함) 않는다. 전에는 이 조건이 어디에도 없어 열 수 없는
    문서의 문장으로 「연결」 · 「아님」 을 계속 물었다(I2, 2026-12-19)."""
    return exists().where(
        PropertyDef.owner_kind == "type",
        PropertyDef.owner_id == type_id,
        PropertyDef.key == key,
        PropertyDef.data_type == "document",
    )


def drop_undefined(db: Session) -> int:
    """문서 속성을 지운 문서의 「확인 전」 줄과 찾아 본 기록을 지운다 — 더는 묻지 않는다. 지운
    「확인 전」 수.

    판단한 줄(연결 · 아님)은 남긴다(보이지만 않는다). 찾아 본 기록도 지우므로 같은 키로 속성을
    다시 만들면 그 문서는 「안 본 문서」 가 되어 1분 안에 다시 찾고, 판단은 그대로 돌아온다.
    지운 객체(되살릴 수 있다)의 문서는 건드리지 않는다 — 속성만 본다."""

    def defined(object_id: Any, key: Any) -> ColumnElement[bool]:
        # 한 겹으로 — `document_defined` 를 한 겹 더 싸면 그 안쪽은 지우는 표와 묶이지 않는다
        # (SQLAlchemy 의 자동 묶기는 바로 바깥 SELECT 까지라, 지우는 표를 FROM 에 다시 넣는다).
        return exists().where(
            ObjectInstance.id == object_id,
            PropertyDef.owner_kind == "type",
            PropertyDef.owner_id == ObjectInstance.type_id,
            PropertyDef.key == key,
            PropertyDef.data_type == "document",
        )

    links = db.execute(
        delete(DocumentNameLink)
        .where(
            DocumentNameLink.status == "open",
            ~defined(DocumentNameLink.object_id, DocumentNameLink.key),
        )
        .execution_options(synchronize_session=False)
    )
    db.execute(
        delete(DocumentNameScan)
        .where(~defined(DocumentNameScan.object_id, DocumentNameScan.key))
        .execution_options(synchronize_session=False)
    )
    return int(getattr(links, "rowcount", 0) or 0)


def _fresh() -> ColumnElement[bool]:
    """안 본 문서 · 본 뒤에 판이 바뀐 문서 — 찾을 차례의 맨 앞."""
    return or_(
        DocumentNameScan.object_id.is_(None),
        DocumentNameScan.revision != ObjectDocument.revision,
    )


def due_clause(mark: datetime | None) -> ColumnElement[bool]:
    """찾을 차례인 문서 — 안 본 것 · 판이 바뀐 것 · 「전부」 의 표시보다 먼저 본 것."""
    if mark is None:
        return _fresh()
    return or_(_fresh(), DocumentNameScan.scanned_at < mark)


def due_order() -> tuple[Any, ...]:
    """찾을 차례의 줄 — **안 본 문서 · 판이 바뀐 문서가 맨 앞**(그 안에서는 최근에 저장한
    것부터), 나머지(「전부」 의 표시보다 먼저 본 문서)는 오래 안 본 것부터.

    전에는 마지막으로 찾은 시각 하나로만 줄을 세워, 「전부」 가 여러 차례에 걸쳐 도는 동안
    고친 문서가 어제 찾은 자리(또는 이번 「전부」 에서 이미 찾은 자리 — 맨 뒤)에서 수만 편을
    기다렸다 — 화면은 「1분 안에 다시 찾습니다」 라고 하는데(I7, 2026-12-19). 앞의 무리 안에서
    최근에 저장한 것부터인 까닭도 같다 — 처음 켠 날의 「전부」 는 모든 문서가 「안 본 문서」
    라, 그사이 고친 문서가 그 무리의 뒤에 서지 않게."""
    fresh = _fresh()
    return (
        case((fresh, 0), else_=1),
        case((fresh, ObjectDocument.updated_at)).desc().nulls_last(),
        DocumentNameScan.scanned_at.asc().nulls_first(),
        ObjectDocument.object_id,
        ObjectDocument.key,
    )


def _documents(*columns: Any) -> Any:
    """지우지 않은 객체의, 문서 속성이 아직 있는 문서 — 그 문서를 본 기록과 함께(없으면 비어).
    `columns` 를 주면 그 칸만(안 주면 문서 행)."""
    return (
        select(*(columns or (ObjectDocument,)))
        .select_from(ObjectDocument)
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
        .where(document_defined(ObjectInstance.type_id, ObjectDocument.key))
    )


def due_documents(
    db: Session, mark: datetime | None, limit: int = CHUNK
) -> list[tuple[uuid.UUID, str]]:
    """찾을 차례인 문서의 (객체, 키) — 차례(`due_order`)대로 `limit` 개까지. 본문은 읽지 않는다
    (찾기 직전에 문서마다 잠그고 읽는다)."""
    return [
        (object_id, key)
        for object_id, key in db.execute(
            _documents(ObjectDocument.object_id, ObjectDocument.key)
            .where(due_clause(mark))
            .order_by(*due_order())
            .limit(limit)
        ).tuples()
    ]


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
    """작업(`mention_scan`)의 본문 — 찾을 차례인 문서를 차례(`due_order` — 안 본 것 · 판이 바뀐
    것이 먼저, 나머지는 오래 안 본 것부터)대로 `BATCH` 편씩(그 전에 `BATCH_SECONDS` 가 지나면
    그 편까지) 훑고 커밋한다. 차례는 `CHUNK` 개씩 뽑아 두고 다 썼거나 `REFRESH_SECONDS` 가
    지나면 다시 뽑는다. `seconds` 가 지나거나 다른 작업이 기다리면 거기서 멈춘다(남은 것은 다음
    차례)."""
    started = time.monotonic()
    chosen = targets(db)
    names = dictionary(db, chosen)
    dropped = drop_unchosen(db, chosen) + drop_undefined(db)
    commit()
    if not chosen:
        return {"documents": 0, "found": 0, "left": 0, "names": 0, "dropped": dropped}
    due = due_clause(mark)
    total = pending(db, mark)
    done = found = 0
    stopped = ""
    label = "문서 속 이름 찾기"
    progress(label, 0, total)
    queue: deque[tuple[uuid.UUID, str]] = deque()
    fetched = 0.0
    while True:
        if not queue or time.monotonic() - fetched >= REFRESH_SECONDS:
            queue = deque(due_documents(db, mark))
            fetched = time.monotonic()
            if not queue:
                break
        batch_started = time.monotonic()
        for _ in range(min(BATCH, len(queue))):
            object_id, key = queue.popleft()
            lock_document(db, object_id, key)
            # 잠근 뒤 지금의 것을 읽는다 — 뽑아 둔 사이에 「지금 찾기」 가 찾았거나 객체 ·
            # 속성이 지워졌으면 차례가 아니다.
            document = db.scalar(
                _documents()
                .where(due, ObjectDocument.object_id == object_id, ObjectDocument.key == key)
                .execution_options(populate_existing=True)
            )
            if document is None:
                continue
            found += scan_document(db, document, names)
            done += 1
            if time.monotonic() - batch_started >= BATCH_SECONDS:
                break
        commit()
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


def run_document(db: Session, object_id: uuid.UUID, key: str) -> dict[str, Any]:
    """작업(`mention_scan_document`)의 본문 — 「지금 찾기」 가 넣은 문서 하나를 찾는다. 사전은
    이 차례에 새로 짓는다(방금 더한 별칭도 맞는다). 그 사이 문서 · 객체가 지워졌거나 켠 타입이
    없어졌으면 아무것도 하지 않는다. **커밋은 워커가 한다.**

    결과에 찾은 이름의 수를 싣지 않는다 — 시킨 사람은 작업을 볼 수 있는데, 그 수에는 그 사람이
    못 보는 객체를 가리킨 이름도 든다(ADR 0122 §5). 찾은 것은 문서 칸이 보이는 것만 보인다."""
    chosen = targets(db)
    if not chosen:
        return {"documents": 0}
    lock_document(db, object_id, key)
    document = db.scalar(
        _documents()
        .where(ObjectDocument.object_id == object_id, ObjectDocument.key == key)
        .execution_options(populate_existing=True)
    )
    if document is None:
        return {"documents": 0}
    scan_document(db, document, dictionary(db, chosen))
    return {"documents": 1}


# --- 작업 넣기
# ----------------------------------------------------------------------------------


def enqueue_document(db: Session, user: User, object_id: uuid.UUID, key: str) -> Any:
    """「지금 찾기」 — 문서 하나를 찾는 작업(`DOCUMENT_KIND`)을 넣는다. 이 사람이 같은 문서로
    넣은 작업이 아직 기다리면 그것을 돌려준다(여러 번 눌러도 하나 — 도는 것은 그 사이 저장한
    판을 못 봤을 수 있어 새로 넣는다). **부르는 쪽이 커밋한다.**"""
    from app.modules.jobs import services as job_services
    from app.modules.jobs.models import Job

    waiting = db.scalar(
        select(Job)
        .where(
            Job.kind == DOCUMENT_KIND,
            Job.status == "queued",
            Job.requested_by_id == user.id,
            Job.params["object_id"].astext == str(object_id),
            Job.params["key"].astext == key,
        )
        .limit(1)
    )
    if waiting is not None:
        return waiting
    return job_services.enqueue(
        db,
        kind=DOCUMENT_KIND,
        params={"object_id": str(object_id), "key": key},
        user=user,
        workspace_id=None,
    )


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
