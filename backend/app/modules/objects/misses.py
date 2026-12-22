"""별칭 후보 — **못 찾은 말을 모아, 사람이 별칭으로 붙이면 다음부터 찾힌다.**

이름으로 찾는 자리(이름 풀이 `object_resolve` · 통합 검색 · 목록의 검색어)에서 아무것도 못
찾으면, 찾던 쪽은(사람이든 AI 든) 없는 줄 알고 새로 만든다 — 그러면 같은 것이 둘이 된다. 그
말이 어떤 객체의 다른 이름이었다면 별칭으로 붙이는 순간 다음부터 찾힌다. 그 말을 여기 모은다
(ADR 0025).

## 남기는 것과 안 남기는 것

    남긴다     정규화한 말 · 어디서 찾았나(타입 · 인터페이스, 비면 통합 검색) · 횟수 ·
               몇 사람인가(지문) · 어느 자리(풀이 · 검색 · 목록) · 처음 / 마지막
    안 남긴다  누가 찾았나 · 두 글자 미만 · 숫자뿐 · id · 메일 주소 · 비밀번호 같은 것 ·
               긴 글(이름이 아니라 문장이다) · **있지만 그 사람에게 안 보였던 것**

마지막이 중요하다 — 남의 부서 객체의 이름을 친 사람은 「못 찾았」 지만, 그것은 별칭으로
고칠 일이 아니라 권한의 일이다. 그런 말이 후보에 쌓이면 고칠 수 없는 줄이 목록을 덮는다.

## 찾기를 늦추지도 실패시키지도 않는다

기록은 응답을 보낸 **뒤에** 따로 연 세션으로 한다(`BackgroundTasks`). 실패하면 로그에 한 줄
남기고 삼킨다 — 기록 때문에 찾기가 실패하면 그것은 고치려던 일보다 큰 고장이다. 같은 말은
upsert 한 번으로 횟수만 올린다(동시에 여럿이 못 찾아도 한 줄).

## 치는 중의 글자

목록 검색 · 고르개는 치는 대로 묻는다 — 「앤시」 「앤시스」 가 차례로 못 찾으면 둘 다 남는다.
**방금(30초 안) 한 번 남은 말이 새 말의 앞부분이면 지운다** — 치는 중의 글자였다.

## 원천이 보낸 코드(ADR 0119)

다른 시스템에서 받은 자료의 참조 칸(「품목코드 BT2041」)이 가리키는 것을 못 찾으면, 데이터
소스는 그 칸만 비우고 기다리고(참조 대기, ADR 0089) 묶음 입력은 `missing_refs=blank` 면 그 칸만
비운다. 그 코드가 플랫폼에 있는 것(「BT-2041」)의 다른 이름이면 별칭 하나로 다음 받기부터
이어진다 — 사람이 못 찾은 말과 같은 줄에 쌓는다(`remember_sources`).

다만 **횟수를 쌓지 않는다.** 5분마다 도는 동기화가 같은 코드를 차례마다 세면 하루에 288번이
되고, 그 수는 아무것도 말하지 않는다. 원천마다 **지금 그 코드를 가리키는 줄 수**로 덮고
(`origins`), 풀리면 그 원천을 뺀다. 원천이 보낸 코드는 사람의 문턱(세 번 · 두 사람)을 안 보고
바로 검토함에 선다 — 오타가 아니라 시스템이 보낸 값이고, 연계의 첫 걸림이다.

적는 것은 받기가 **커밋한 뒤에** 따로 연 짧은 세션으로 한다(`record_sources`) — 받기의 트랜잭션
안에서 적으면 그 줄 잠금이 받기가 끝날 때까지 남아, 그동안 검토함의 「연결」 이 멈춘다.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    case,
    delete,
    event,
    func,
    literal,
    literal_column,
    or_,
    select,
    true,
    tuple_,
    union,
    update,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.modules.accounts.models import User
from app.modules.objects import aliases, system
from app.modules.objects.models import (
    NORMALIZED_KEY_SQL,
    ObjectAlias,
    ObjectInstance,
    SearchMiss,
)
from app.modules.objects.scope import find as find_scope
from app.modules.ontology import interfaces, managed
from app.modules.ontology.models import ObjectInterface, ObjectType, PropertyDef
from app.shared import audit, extensions
from app.shared.batches import chunks
from app.shared.errors import AppError, Conflict, Forbidden, NotFound, code
from app.shared.permissions import is_any_manager, require_owner_edit, visible_owner_clause
from app.shared.text import clean, compare_key

log = logging.getLogger(__name__)

#: 이 글자 수 미만은 안 남긴다 — 통합 검색이 찾기를 시작하는 길이와 같다.
MIN_LEN = 2
#: 이보다 긴 것은 이름이 아니라 문장 · 붙여 넣은 글이다. 별칭(200자)보다 짧게 끊는다.
MAX_LEN = 100
#: 몇 사람인지 셀 지문의 상한 — 스물을 넘으면 「많이」 로 충분하다.
ASKERS_MAX = 20
#: 못 찾은 자리.
VIAS = {"resolve": "이름 풀이", "search": "통합 검색", "list": "목록 검색"}
#: 치는 중의 글자로 볼 시간.
TYPING_SECONDS = 30
#: 정리 — 처리한 줄(붙임 · 무시)은 이만큼 아무도 안 찾으면 지운다.
KEEP_DECIDED_DAYS = 90
#: 정리 — 대기 줄은 **횟수와 상관없이** 이만큼 아무도 안 찾으면 지운다(ADR 0075). 예전에는
#: 몇 번 안 찾은 줄만 180일 뒤에 지워, 세 번을 넘긴 줄은 처리하기 전까지 영영 남아 쌓였다
#: (운영에서 몇만 건 — 2026-11-16). 또 찾으면 새로 선다.
KEEP_PENDING_DAYS = 90
#: 대기 줄의 상한. 넘으면 적게 · 오래전에 찾은 것부터 지운다 — 무작위 말을 퍼붓는 스크립트가
#: 표를 끝없이 키우지 않게.
PENDING_MAX = 100_000
#: 프로세스마다 정리를 몇 초에 한 번.
PURGE_EVERY = 3600.0
#: 홈 「남은 일」 · 검토함에 올리는 문턱 — 이만큼 찾은 말만. 한 번 친 오타까지 세면 그 수는
#: 늘 크고, 늘 큰 수는 아무도 안 읽는다. 사람 수 · 최근도 함께 본다(`shown_clause`).
REPEAT_MIN = 3
#: 한 사람이 찾은 말도 **처음과 마지막이 이만큼 떨어지면**(다른 날 또 찾았다) 세운다 — 한 번에
#: 몰아 친 것(오타를 고쳐 가며 · AI 가 한 대화에서 되물음)과 가른다.
RETURN_AFTER = timedelta(days=1)
#: 후보마다 「이것 아닐까」 몇 개.
SUGGEST = 3
#: 비슷함(pg_trgm) 문턱 — 이 아래는 제안하지 않는다.
SIMILARITY_MIN = 0.3
#: 제안을 찾는 타입(들)의 객체가 이보다 많으면 건너뛴다 — 비슷함은 인덱스를 못 타서 행을 다
#: 본다. 건너뛴 사실은 그 줄에 적는다.
SUGGEST_MAX_ROWS = 50_000
#: 후보 한 쪽(별칭 후보 창)에서 **아직 미리 셈하지 않은 줄**의 「이것 아닐까」 를 그 자리에서
#: 셈하는 시간(초) — 줄마다 수십 ~ 수백 ms 라(`similar`) 50줄이면 운영에서 30초를 넘는다.
#: 넘으면 나머지 줄은 셈하지 않고 그렇다고 적는다(「다른 객체 선택」 으로 고른다). 미리 셈한
#: 줄은 읽기만 한다(ADR 0074).
PAGE_SUGGEST_SECONDS = 10.0

# --- 미리 셈(ADR 0074) — 워커가 1분마다 차례를 보고 작업을 넣는다(`schedule`) ---------------

#: 작업의 종류 이름(`jobs/kinds.py`).
SUGGEST_KIND = "alias_suggest"
#: 미리 셈할 때 적어 두는 제안 수 — 보여 주는 것(`SUGGEST`)보다 넉넉히. 부서로 좁힌 설치에서 그
#: 사람에게 안 보이는 것 · 셈한 뒤에 지워진 것을 빼고도 셋이 남게. 그 자리에서 셀 때도 같은
#: 수를 셈해 앞의 셋을 보인다 — 미리 셈한 것과 같은 셋이 나오게.
SUGGEST_KEEP = 6
#: **뜻으로 찾은** 「이것 아닐까」 몇 개를 적어 두나(ADR 0076) — 글자로 찾은 것과 따로. 보여 줄
#: 때 적어도 한 자리를 준다(`pick`).
MEANING_KEEP = 3
#: 작업 하나가 셈하는 시간의 상한(초). **다른 작업이 기다리면 그 전에도 멈춘다**(하던 묶음까지)
#: — 워커는 작업을 하나씩 돌리므로, 오래 쥐면 사람이 넣은 일괄 입력이 그 뒤에 선다.
SUGGEST_RUN_SECONDS = 600.0
#: 몇 줄마다 적나(커밋) — 셈은 읽기만 하고, 적을 때만 그 줄들을 잠근다(못 찾은 말을 남기는 길이
#: 같은 줄을 기다리지 않게).
SUGGEST_BATCH = 20
#: 몇 번 안 찾은 줄(`REPEAT_MIN` 미만)은 며칠마다 다시 셈하나 — 검토함에 서지 않고 별칭 후보
#: 창의 뒤쪽에만 있는 줄이라 날마다 셀 까닭이 없다(대기의 대부분이 이 줄이다).
RARE_REFRESH_DAYS = 7
#: 지난 차례가 실패 · 취소됐으면 이만큼 기다린다 — 같은 실패를 1분마다 쌓지 않게.
SUGGEST_RETRY_AFTER = timedelta(hours=1)

_DIGITS = re.compile(r"[\d\s.,:;/\\\-+_#()\[\]%]+")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


# --- 거르기 ---------------------------------------------------------------------


def skip_reason(text: str) -> str | None:
    """남기지 않을 말이면 그 까닭, 남길 말이면 None.

    **비밀번호처럼 보이는 것** — 검색 칸에 비밀번호를 잘못 붙여 넣는 일은 실제로 있다. 띄어쓰기
    없이 여덟 자 이상이고 소문자 · 대문자 · 숫자 · 기호를 다 쓴 것, 그리고 토큰 표식(`_pat_`)이
    든 것은 남기지 않는다. 부품번호(`BT-2041`)는 소문자가 없어 걸리지 않는다."""
    if len(text) < MIN_LEN:
        return "짧음"
    if len(text) > MAX_LEN:
        return "김"
    if _DIGITS.fullmatch(text):
        return "숫자뿐"
    try:
        uuid.UUID(text)
    except ValueError:
        pass
    else:
        return "id"
    if _EMAIL.fullmatch(text):
        return "메일 주소"
    if _secret_like(text):
        return "비밀번호 같음"
    return None


def _secret_like(text: str) -> bool:
    if "_pat_" in text:
        return True
    if " " in text or len(text) < 8:
        return False
    kinds = (
        any(one.islower() for one in text),
        any(one.isupper() for one in text),
        any(one.isdigit() for one in text),
        any(not one.isalnum() for one in text),
    )
    return all(kinds)


def asker_of(user_id: uuid.UUID) -> str:
    """사람의 **지문** — 몇 사람인지 세려고. 이름 · id 를 남기지 않는다(설치의 비밀로
    섞는다)."""
    secret = get_settings().jwt_secret
    return hashlib.sha256(f"{secret}:miss:{user_id}".encode()).hexdigest()[:12]


# --- 남기기 ---------------------------------------------------------------------


def note(background: BackgroundTasks, user: User, scope: str, text: str, via: str) -> None:
    """찾기가 못 찾았다 — **응답 뒤에** 남긴다. 걸러질 말이면 아무것도 안 한다."""
    word = clean(text or "")
    if skip_reason(word) is not None:
        return
    background.add_task(record, scope, word, via, asker_of(user.id))


def record(scope: str, text: str, via: str, asker: str) -> None:
    """따로 연 세션으로 남긴다 — **던지지 않는다**(찾기는 이미 답했다)."""
    try:
        with SessionLocal() as db:
            if remember(db, scope, text, via, asker):
                db.commit()
            _maybe_purge(db)
    except Exception:
        log.warning("못 찾은 말을 남기지 못했습니다 — 찾기 응답과는 무관합니다", exc_info=True)


def scope_types(db: Session, scope: str) -> list[ObjectType] | None:
    """그 범위의 타입들 — 비면 객체를 갖는 타입 전부. 모르는 범위 · 원 표를 비추는 타입은
    None(별칭을 붙일 수 없다)."""
    if not scope:
        return [
            one
            for one in db.scalars(select(ObjectType).where(ObjectType.is_active.is_(True)))
            if not system.is_system(one)
        ]
    found = find_scope(db, scope)
    if found is None or not found.types:
        return None
    kinds = [one for one in found.types if not system.is_system(one)]
    return kinds or None


def _known(db: Session, type_ids: list[uuid.UUID], norm: str, text: str) -> bool:
    """그 말이 **있기는 한가** — 보이는지와 상관없이. 있으면 못 찾은 까닭은 이름이 아니라
    권한(부서 밖 · 시스템 관리자가 정한 열람 제한)이고, 별칭으로 고칠 일이 아니다.

    타입 목록을 꼭 준다 — 인덱스(`type_id` 가 앞인 이름 · 식별자 · 별칭 인덱스)를 타게."""
    if not type_ids:
        return False
    alive = (ObjectInstance.type_id.in_(type_ids), ObjectInstance.deleted_at.is_(None))
    by_label = select(ObjectInstance.id).where(
        *alive, func.lower(ObjectInstance.label) == text.lower()
    )
    # 식별자는 비교키 인덱스로(`resolve.by_name` 과 같은 식).
    by_key = select(ObjectInstance.id).where(
        *alive,
        ObjectInstance.key.isnot(None),
        literal_column(NORMALIZED_KEY_SQL.replace("key", "objects.key"), String)
        == unicodedata.normalize("NFKC", clean(text)).lower(),
    )
    by_alias = select(ObjectAlias.id).where(
        ObjectAlias.type_id.in_(type_ids), ObjectAlias.norm == norm
    )
    return any(db.scalar(stmt.limit(1)) is not None for stmt in (by_label, by_key, by_alias))


def remember(db: Session, scope: str, text: str, via: str, asker: str) -> bool:
    """한 줄 upsert — 있으면 횟수 · 마지막 · 사람 · 자리만. **부르는 쪽이 커밋한다.**

    남겼으면 True. 모르는 범위 · 있는데 안 보였던 말이면 False."""
    types = scope_types(db, scope)
    if types is None:
        return False
    norm = compare_key(text)[:200]
    if _known(db, [one.id for one in types], norm, text):
        return False
    table = SearchMiss.__table__
    stmt = pg_insert(SearchMiss).values(
        id=uuid.uuid4(),
        scope=scope,
        norm=norm,
        text=text[:200],
        hits=1,
        askers=[asker],
        vias=[via],
        status="pending",
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_search_misses_scope_norm",
        set_={
            "hits": table.c.hits + 1,
            "last_at": func.now(),
            "askers": case(
                (
                    or_(
                        table.c.askers.has_key(asker),
                        func.jsonb_array_length(table.c.askers) >= ASKERS_MAX,
                    ),
                    table.c.askers,
                ),
                else_=table.c.askers.op("||", return_type=JSONB)(
                    func.jsonb_build_array(asker)
                ),
            ),
            "vias": case(
                (table.c.vias.has_key(via), table.c.vias),
                else_=table.c.vias.op("||", return_type=JSONB)(func.jsonb_build_array(via)),
            ),
            # 붙였던 말을 **또** 못 찾았다 — 그 별칭이 빠졌다(있으면 위에서 「있다」 로
            # 걸렀다). 다시 대기로. 무시한 말은 무시한 채 횟수만 오른다.
            "status": case((table.c.status == "attached", "pending"), else_=table.c.status),
        },
    )
    db.execute(stmt)
    # 치는 중의 글자 — 방금 한 번 남은 말이 이 말의 앞부분이면 지운다.
    db.execute(
        delete(SearchMiss).where(
            SearchMiss.scope == scope,
            SearchMiss.status == "pending",
            SearchMiss.hits == 1,
            SearchMiss.norm != norm,
            SearchMiss.last_at > func.now() - timedelta(seconds=TYPING_SECONDS),
            func.starts_with(literal(norm, String), SearchMiss.norm),
        )
    )
    return True


# --- 원천이 보낸 코드(ADR 0119) ------------------------------------------------------

#: 원천의 갈래 — `origins` 키의 앞머리이자 `vias` 에 남는 자리.
SOURCE_KINDS = {"datasource": "데이터 소스", "bundle": "묶음 입력"}
#: 한 차례가 남기는 코드 수의 상한 — 많이 가리킨 것부터. 넘는 것은 그 차례에 안 남지만 이미
#: 있던 줄을 「풀렸다」 로 빼지도 않는다.
SOURCE_CODES_MAX = 500
#: 원천 하나의 이름 길이 상한(`origins` 의 키).
ORIGIN_MAX = 120

VIAS.update(SOURCE_KINDS)


def datasource_origin(slug: str) -> str:
    """데이터 소스의 원천 이름 — `datasource:<slug>`."""
    return f"datasource:{slug}"[:ORIGIN_MAX]


def bundle_origin(source: str = "", system: str = "", pipeline: str = "") -> str:
    """묶음 입력의 원천 이름 — 파이프라인 실행(`origin`)이 있으면 `시스템/파이프라인`, 허브의
    묶음이면 `source`, 둘 다 없으면 빈 꼬리(사람 · AI 가 보낸 묶음)."""
    name = "/".join(part for part in (system.strip(), pipeline.strip()) if part)
    return f"bundle:{name or source.strip()}"[:ORIGIN_MAX]


def source_skip(text: str) -> bool:
    """원천의 코드로 안 남길 것 — 비었거나 너무 길거나 id · 비밀 같은 것. **숫자뿐인 것은
    남긴다** — 사람이 친 말과 달리 참조 칸의 값이라 숫자 코드(「100234」)가 흔하다."""
    if not text or len(text) > MAX_LEN:
        return True
    try:
        uuid.UUID(text)
    except ValueError:
        pass
    else:
        return True
    return _secret_like(text)


def unfound_codes(
    defs: Iterable[PropertyDef], rows: Iterable[Iterable[tuple[str, Any]]]
) -> Counter[tuple[str, str]]:
    """줄마다의 (속성 키, 칸 값) — 못 찾아 비운 참조 칸 → (가리키는 타입 · 인터페이스, 코드)
    마다 **몇 줄이** 가리켰나. 한 줄이 같은 코드를 두 번 가리켜도 한 번이다.

    여러 값 칸(`A;B`)은 나눠 센다 — 그중 찾히는 것은 남길 때 거른다(`remember_sources`)."""
    from app.modules.objects.bulk import MULTI_SEP, NULL_MARK

    targets = {
        one.key: (one.ref_type_slug or "", bool(one.multi))
        for one in defs
        if one.data_type == "object_ref"
    }
    out: Counter[tuple[str, str]] = Counter()
    for fields in rows:
        seen: set[tuple[str, str]] = set()
        for key, raw in fields:
            found = targets.get(key)
            if found is None or not found[0]:
                continue
            scope, multi = found
            for item in raw if isinstance(raw, list) else [raw]:
                if item is None or isinstance(item, (dict, bool)):
                    continue
                text = str(item)
                for part in text.split(MULTI_SEP) if multi else [text]:
                    word = clean(part)
                    if word and word != NULL_MARK and not source_skip(word):
                        seen.add((scope, word))
        out.update(seen)
    return out


def remember_sources(
    db: Session,
    origin: str,
    codes: Counter[tuple[str, str]],
    *,
    settle: str,
) -> int:
    """원천 하나가 **지금** 못 찾는 코드를 적는다 — (범위, 코드)마다 그 원천의 줄 수로 덮는다.
    남긴 줄 수. **부르는 쪽이 커밋한다** — 묶음 · 동기화는 본 트랜잭션이 아니라 커밋한 뒤의
    짧은 세션으로 부른다(`record_sources`).

    이 원천이 전에 적었는데 이번에 안 온 코드는 `settle` 대로 —
    `drop`: 뺀다(데이터 소스 — 참조 대기가 그 원천의 전부라, 안 온 것은 풀린 것이다),
    `known`: 이제 찾히는 것만 뺀다(묶음 — 한 번에 일부만 보낸다).
    사람도 안 찾았고 원천도 다 빠진 대기 줄은 지운다.

    **남이 잠근 줄은 기다리지 않고 건너뛴다**(`SKIP LOCKED`) — 사람이 그 후보를 「연결」 하는
    중이면 그 줄은 다음 차례에 적는다. 새 줄을 넣고 잠그는 차례는 (범위, 코드) 순이다 — 함께
    도는 둘이 서로 다른 순서로 잡아 교착하지 않게.

    있지만 그 원천의 자격에 안 보였던 코드는 남기지 않는다(`_known`) — 별칭이 아니라 권한의
    일이다."""
    kind = origin.split(":", 1)[0]
    types_of: dict[str, list[ObjectType] | None] = {}

    def types_for(scope: str) -> list[ObjectType] | None:
        if scope not in types_of:
            types_of[scope] = scope_types(db, scope)
        return types_of[scope]

    present = {(scope, compare_key(text)[:200]) for scope, text in codes}
    wanted: dict[tuple[str, str], tuple[str, int]] = {}
    for (scope, text), rows in codes.most_common(SOURCE_CODES_MAX):
        types = types_for(scope)
        if types is None:
            continue
        norm = compare_key(text)[:200]
        if _known(db, [one.id for one in types], norm, text):
            continue
        wanted[(scope, norm)] = (text[:200], rows)
    now = datetime.now(UTC)
    for batch in chunks(sorted(wanted)):
        db.execute(
            pg_insert(SearchMiss)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "scope": scope,
                        "norm": norm,
                        "text": wanted[(scope, norm)][0],
                        "hits": 0,
                        "askers": [],
                        "vias": [kind],
                        "status": "pending",
                        "origins": {},
                        "source_rows": 0,
                    }
                    for scope, norm in batch
                ]
            )
            .on_conflict_do_nothing(constraint="uq_search_misses_scope_norm")
        )
    written = 0
    for batch in chunks(sorted(wanted)):
        for row in db.scalars(
            select(SearchMiss)
            .where(tuple_(SearchMiss.scope, SearchMiss.norm).in_(batch))
            .with_for_update(skip_locked=True)
        ):
            _text, rows = wanted[(row.scope, row.norm)]
            _set_origin(row, origin, rows)
            row.last_at = now
            if kind not in (row.vias or []):
                row.vias = [*(row.vias or []), kind]
            if row.status == "attached":
                # 붙였던 별칭이 빠졌다(있으면 위에서 「있다」 로 걸렀다) — 다시 대기로.
                row.status = "pending"
            written += 1
    for row in db.scalars(
        select(SearchMiss)
        .where(SearchMiss.origins.has_key(origin))
        .with_for_update(skip_locked=True)
    ):
        if (row.scope, row.norm) in present:
            continue
        if settle == "known":
            types = types_for(row.scope)
            if types is not None and not _known(
                db, [one.id for one in types], row.norm, row.text
            ):
                continue
        _set_origin(row, origin, 0)
    db.flush()
    emptied = (
        select(SearchMiss.id)
        .where(
            SearchMiss.status == "pending",
            SearchMiss.hits == 0,
            SearchMiss.source_rows == 0,
        )
        .with_for_update(skip_locked=True)
    )
    db.execute(delete(SearchMiss).where(SearchMiss.id.in_(emptied.scalar_subquery())))
    return written


def _set_origin(row: SearchMiss, origin: str, rows: int) -> None:
    """원천 하나의 줄 수를 덮는다(0 이면 뺀다) — 새 dict 로 바꿔야 ORM 이 바뀐 것을 안다."""
    origins = {key: int(value) for key, value in (row.origins or {}).items() if key != origin}
    if rows > 0:
        origins[origin] = rows
    row.origins = origins
    row.source_rows = sum(origins.values())


#: 원천 코드를 적는 짧은 트랜잭션이 남의 잠금을 기다리는 상한 — 넘으면 그 차례는 그만두고
#: 로그에 한 줄 남긴다(다음 받기가 같은 코드를 다시 적는다).
SOURCE_LOCK_TIMEOUT = "2s"
#: 세션이 커밋하면 적을 원천 코드 — `note_sources` 가 `Session.info` 에 모은다.
_SOURCES_LATER = "misses_sources_later"


def record_sources(origin: str, codes: Counter[tuple[str, str]], *, settle: str) -> None:
    """`remember_sources` 를 **따로 연 짧은 세션으로** — 묶음 · 동기화의 본 트랜잭션이 커밋한
    **뒤에** 부른다. 던지지 않는다(받기는 이미 끝났다).

    본 트랜잭션 안에서 적던 때는(세이브포인트로 실패만 막았다) 그 줄 잠금(`FOR UPDATE`)이
    세이브포인트를 놓아도 바깥 트랜잭션이 끝날 때까지 남았다 — 수십만 줄 묶음이 관계 ·
    문서 단계를 도는 몇 분 동안, 검토함에서 그 후보를 「연결」 · 「무시」 하는 요청과 응답
    뒤의 못 찾은 말 기록, 같은 코드를 못 찾은 다른 동기화 · 묶음이 함께 멈췄다(2026-12-19
    점검). 여기서도 남의 잠금은 `SOURCE_LOCK_TIMEOUT` 까지만 기다리고, 잠긴 줄은
    건너뛴다(`remember_sources`).

    작업의 `still_mine` 을 거치지 않는다 — 코드마다 그 원천의 줄 수로 **덮으므로** 빼앗긴
    작업이 한 번 더 적어도 결과가 같다(같은 적용이 두 번 들어가는 일이 아니다)."""
    try:
        with SessionLocal() as db:
            db.execute(sql_text(f"SET LOCAL lock_timeout = '{SOURCE_LOCK_TIMEOUT}'"))
            remember_sources(db, origin, codes, settle=settle)
            db.commit()
    except Exception:
        log.warning(
            "못 찾은 참조 코드를 별칭 후보로 남기지 못했습니다(%s) — 받기와는 무관합니다",
            origin,
            exc_info=True,
        )


def note_sources(
    db: Session, origin: str, codes: Counter[tuple[str, str]], *, settle: str
) -> None:
    """`record_sources` 를 **이 세션이 커밋한 뒤로** 미룬다 — 롤백되면 적지 않는다.
    세이브포인트를 놓는 것은 커밋이 아니라 그대로 기다린다.

    제 트랜잭션을 쥔 세션(`SessionLocal` — 데이터 소스 동기화)에만 쓰고, 세이브포인트
    밖에서 맡긴다. 바깥 트랜잭션에 세이브포인트로 붙은 세션(묶음)은 그 세션의 커밋이 진짜
    커밋이 아니라 — 바깥을 커밋한 뒤에 `record_sources` 를 직접 부른다."""
    db.info.setdefault(_SOURCES_LATER, []).append((origin, codes, settle))


@event.listens_for(Session, "after_commit")
def _sources_after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return  # 세이브포인트를 놓았을 뿐 — 바깥은 아직 커밋 전이다
    for origin, codes, settle in session.info.pop(_SOURCES_LATER, []):
        record_sources(origin, codes, settle=settle)


@event.listens_for(Session, "after_rollback")
def _sources_after_rollback(session: Session) -> None:
    if session.in_nested_transaction():
        return  # 세이브포인트만 되돌렸다 — 바깥이 커밋하면 적는다
    session.info.pop(_SOURCES_LATER, None)


@dataclass
class Origin:
    key: str
    kind: str
    """`datasource` · `bundle`."""
    label: str
    """사람이 읽는 이름 — 「데이터 소스 「MES 생산실적」」."""
    rows: int


def origins_of(db: Session, rows: Iterable[SearchMiss]) -> dict[uuid.UUID, list[Origin]]:
    """줄마다 원천 — 줄 수가 많은 것부터. 데이터 소스는 지금의 이름으로(지운 소스는 slug)."""
    from app.modules.datasources.models import DataSource

    listed = [one for one in rows if one.origins]
    slugs = {
        key.split(":", 1)[1]
        for one in listed
        for key in one.origins
        if key.startswith("datasource:")
    }
    names: dict[str, str] = {}
    if slugs:
        names = {
            slug: name
            for slug, name in db.execute(
                select(DataSource.slug, DataSource.name).where(DataSource.slug.in_(slugs))
            ).tuples()
        }
    out: dict[uuid.UUID, list[Origin]] = {}
    for one in listed:
        found: list[Origin] = []
        for key, count in sorted(one.origins.items(), key=lambda item: -int(item[1])):
            kind, _, name = key.partition(":")
            if kind == "datasource":
                label = f"데이터 소스 「{names.get(name, name)}」"
            else:
                label = SOURCE_KINDS.get(kind, kind) + (f" 「{name}」" if name else "")
            found.append(Origin(key=key, kind=kind, label=label, rows=int(count)))
        out[one.id] = found
    return out


def origins_line(origins: list[Origin], scope_label: str) -> str:
    """검토함 · 알림에 싣는 한 줄 — 「데이터 소스 「MES 생산실적」 12줄이 가리켰으나 부품에서
    못 찾음」. 원천이 없으면 빈 글자."""
    if not origins:
        return ""
    shown = " · ".join(f"{one.label} {one.rows:,}줄" for one in origins[:3])
    more = f" 외 {len(origins) - 3}곳" if len(origins) > 3 else ""
    return f"원천이 보낸 코드 — {shown}{more}이 가리켰으나 {scope_label}에서 못 찾음"


def weight() -> ColumnElement[int]:
    """줄의 무게 — 사람이 찾은 횟수와 원천이 가리킨 줄 수. 검토함 · 후보 창의 차례."""
    return SearchMiss.hits + SearchMiss.source_rows


_last_purge = [0.0]


def _maybe_purge(db: Session) -> None:
    """정리는 **프로세스마다 한 시간에 한 번**, 남기는 길에 얹는다 — 따로 타이머를 두면 그것이
    멎은 날 표가 자라는 것을 아무도 모른다."""
    now = time.monotonic()
    if _last_purge[0] and now - _last_purge[0] < PURGE_EVERY:
        return
    _last_purge[0] = now
    gone = purge(db)
    db.commit()
    if gone:
        log.info("못 찾은 말 정리: %d줄", gone)


def purge(db: Session) -> int:
    """오래된 것을 지운다 — 지운 줄 수. **부르는 쪽이 커밋한다.**

    처리한 것(붙임 · 무시)도 대기도 90일 아무도 안 찾으면 간다(대기는 횟수와 상관없이 — ADR
    0075). 계속 찾는 말은 남는다 — 무시한 말을 또 찾아도 무시한 채로 남아야 다시 안 뜬다. 지운
    타입의 줄도 간다.
    """
    total = 0
    total += extensions.rows_changed(
        db.execute(
            delete(SearchMiss).where(
                SearchMiss.status != "pending",
                SearchMiss.last_at < func.now() - timedelta(days=KEEP_DECIDED_DAYS),
            )
        )
    )
    total += extensions.rows_changed(
        db.execute(
            delete(SearchMiss).where(
                SearchMiss.status == "pending",
                SearchMiss.last_at < func.now() - timedelta(days=KEEP_PENDING_DAYS),
            )
        )
    )
    known = union(select(ObjectType.slug), select(ObjectInterface.slug))
    total += extensions.rows_changed(
        db.execute(
            delete(SearchMiss).where(SearchMiss.scope != "", SearchMiss.scope.not_in(known))
        )
    )
    waiting = int(db.scalar(select(func.count()).where(SearchMiss.status == "pending")) or 0)
    if waiting > PENDING_MAX:
        victims = (
            select(SearchMiss.id)
            .where(SearchMiss.status == "pending")
            .order_by(weight(), SearchMiss.last_at)
            .limit(waiting - PENDING_MAX)
        )
        total += extensions.rows_changed(
            db.execute(delete(SearchMiss).where(SearchMiss.id.in_(victims.scalar_subquery())))
        )
    return total


# --- 보기 -----------------------------------------------------------------------


def shown_clause() -> ColumnElement[bool]:
    """**검토함 · 홈 「남은 일」 에 세우는 줄**(대기 줄 중 — ADR 0075): 세 번 이상 찾았고
    (`REPEAT_MIN`), 두 사람 이상이 찾았거나 한 사람이라도 다른 날에 또 찾았고
    (`ALIAS_CANDIDATE_MIN_PEOPLE` · `RETURN_AFTER`), 최근에 찾은 것
    (`ALIAS_CANDIDATE_RECENT_DAYS`).

    예전에는 횟수만 봤다 — 한 사람이 오타를 고쳐 가며 세 번 친 것 · AI 가 한 대화에서 같은
    이름을 세 번 물은 것 · 1년 전에만 찾던 말이 다 서서 운영에서 몇만 건이 쌓였다(2026-11-16).
    빠진 줄은 별칭 후보 창에 그대로 있다.

    **원천이 보낸 코드**(`source_rows` — ADR 0119)는 횟수 · 사람의 문턱을 안 본다 — 오타가
    아니라 시스템이 보낸 값이다. 최근만 본다(데이터 소스는 차례마다 덮으니 기다리는 동안은 늘
    최근이다)."""
    settings = get_settings()
    parts: list[ColumnElement[bool]] = [SearchMiss.hits >= REPEAT_MIN]
    people = settings.alias_candidate_min_people
    if people > 1:
        parts.append(
            or_(
                func.jsonb_array_length(SearchMiss.askers) >= people,
                SearchMiss.last_at - SearchMiss.first_at >= RETURN_AFTER,
            )
        )
    days = settings.alias_candidate_recent_days
    recent = SearchMiss.last_at >= func.now() - timedelta(days=days) if days > 0 else true()
    return or_(and_(*parts, recent), and_(SearchMiss.source_rows > 0, recent))


def hidden_count(db: Session, scope: str | None = None) -> int:
    """세 번 넘게 찾았지만 검토함에 세우지 않은 대기 줄 수(`shown_clause` 밖) — 검토함이 「없는
    것이 아니라 올리지 않았다」 고 말할 때."""
    where = [
        SearchMiss.status == "pending",
        SearchMiss.hits >= REPEAT_MIN,
        ~shown_clause(),
    ]
    if scope is not None:
        where.append(SearchMiss.scope == scope)
    return int(db.scalar(select(func.count()).where(*where)) or 0)


#: 범위 → (그 범위의 축 타입들, 그 객체 수) — 목록 한 번 안에서 같은 범위(대개 몇 개뿐이다)를
#: 줄마다 다시 묻지 않는다(별칭 후보 200줄이면 타입 · 수 질의가 400번이었다).
Axes = dict[str, tuple[list[ObjectType], int]]


@dataclass
class Suggestion:
    id: uuid.UUID
    type_slug: str
    type_label: str
    label: str
    key: str | None
    matched: str
    """label · key · alias — 어디가 비슷했나. `meaning` 이면 글자가 아니라 **뜻이** 가까웠다
    (ADR 0076 — 「액정 깨짐」 → 「화면 파손」)."""
    matched_text: str
    score: float
    """글자로 찾았으면 비슷함(pg_trgm, 0 ~ 1). 뜻으로 찾았으면 `scored_by` 의 값 — 눈금이 달라
    둘을 한 줄로 견주지 않는다."""
    scored_by: str = ""
    """뜻으로 찾은 것의 점수가 무엇인가 — `rerank`(리랭커가 말과 함께 읽은 관련도) ·
    `distance`(뜻의 거리로 잰 코사인 유사도). 글자로 찾았으면 빈 글자."""


@dataclass
class Candidate:
    row: SearchMiss
    scope_label: str
    scope_kind: str
    """`type` · `interface` · 빈 값(통합 검색)."""
    object_label: str | None = None
    object_type_slug: str | None = None
    suggestions: list[Suggestion] = field(default_factory=list)
    suggest_note: str = ""
    """제안을 못 낸 까닭 — 「기록 타입」 · 「객체가 많아 건너뜀」."""
    suggested_at: datetime | None = None
    """제안이 **미리 셈한 것**이면 셈한 때(ADR 0074). 비면 지금 셈했거나 셈하지 않았다."""
    origins: list[Origin] = field(default_factory=list)
    """이 코드를 보낸 원천(ADR 0119) — 줄 수가 많은 것부터. 사람만 찾은 말이면 비었다."""


def require_reviewer(db: Session, user: User) -> None:
    """후보를 보고 처리하는 것은 **부서 관리자 이상**이다 — 붙이는 일이 객체를 고치는 일이라,
    못 고치는 사람에게 목록을 주면 못 지우는 숫자가 된다(홈 「남은 일」 과 같은 문턱)."""
    if not is_any_manager(db, user):
        raise Forbidden(
            code("OBJECTS", 111),
            "별칭 후보는 부서 관리자 이상이 봅니다 — 별칭을 붙이는 것은 객체를 수정하는 "
            "일입니다.",
        )


def _labels(db: Session) -> dict[str, tuple[str, str]]:
    out = {
        slug: (label, "interface")
        for slug, label in db.execute(select(ObjectInterface.slug, ObjectInterface.label))
    }
    out.update(
        {
            slug: (label, "type")
            for slug, label in db.execute(select(ObjectType.slug, ObjectType.label))
        }
    )
    return out


def page(
    db: Session,
    user: User,
    *,
    scope: str | None,
    status: str,
    limit: int,
    offset: int,
    suggest: bool,
) -> tuple[list[Candidate], int]:
    """후보 한 쪽 — **많이 · 여럿이 찾은 것부터.** 전체 수와 함께."""
    base = select(SearchMiss)
    if status != "all":
        base = base.where(SearchMiss.status == status)
    if scope is not None:
        base = base.where(SearchMiss.scope == scope)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(
        db.scalars(
            base.order_by(
                weight().desc(),
                func.jsonb_array_length(SearchMiss.askers).desc(),
                SearchMiss.last_at.desc(),
                SearchMiss.id,
            )
            .limit(limit)
            .offset(offset)
        )
    )
    labels = _labels(db)
    axes: Axes = {}
    ready = stored(db, user, rows) if suggest else {}
    sources = origins_of(db, rows)
    until = time.monotonic() + PAGE_SUGGEST_SECONDS
    out: list[Candidate] = []
    for one in rows:
        # 미리 셈한 줄은 읽기만 한다 — 시간은 아직 안 셈한 줄을 그 자리에서 셀 때만 본다.
        late = (
            suggest
            and one.status == "pending"
            and one.id not in ready
            and time.monotonic() >= until
        )
        found = describe(
            db,
            user,
            one,
            suggest=suggest and not late,
            labels=labels,
            axes=axes,
            ready=ready,
        )
        if late:
            found.suggest_note = LATE_NOTE
        found.origins = sources.get(one.id, [])
        out.append(found)
    return out, total


#: 아직 미리 셈하지 않았고, 그 자리에서 셀 시간도 다 된 줄.
LATE_NOTE = (
    "「이것 아닐까」 를 아직 계산해 두지 않았고 계산에 시간이 걸려 이 줄은 건너뛰었습니다 — "
    "워커가 계산해 두면 표시됩니다(몇 분). 「다른 객체 선택」 으로 찾을 수 있습니다."
)
#: 미리 셈한 제안이 다 지워졌거나 이 사람에게 안 보인다.
GONE_NOTE = (
    "제안했던 객체가 지워졌거나 보이지 않습니다 — 「다른 객체 선택」 으로 찾으세요(밤에 다시 "
    "계산합니다)."
)


def describe(
    db: Session,
    user: User,
    row: SearchMiss,
    *,
    suggest: bool,
    labels: dict[str, tuple[str, str]] | None = None,
    axes: Axes | None = None,
    ready: dict[uuid.UUID, tuple[list[Suggestion], str]] | None = None,
) -> Candidate:
    """후보 한 줄 — `suggest` 면 「이것 아닐까」 도. **미리 셈한 것이 있으면 그것을 읽고**
    (`ready` — 여러 줄이면 `stored` 로 한 번에 읽어 넘긴다), 없으면 그 자리에서 센다."""
    known = labels if labels is not None else _labels(db)
    label, kind = known.get(row.scope, ("통합 검색" if not row.scope else row.scope, ""))
    out = Candidate(row=row, scope_label=label, scope_kind=kind if row.scope else "")
    if row.scope and row.scope not in known:
        out.scope_label = f"{row.scope}(없는 타입)"
    if row.object_id is not None:
        found = db.execute(
            select(ObjectInstance.label, ObjectType.slug)
            .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
            .where(
                ObjectInstance.id == row.object_id,
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        ).first()
        if found is not None:
            out.object_label, out.object_type_slug = found[0], found[1]
    if suggest and row.status == "pending":
        if ready is None and row.suggested_at is not None:
            ready = stored(db, user, [row])
        if ready is not None and row.id in ready:
            out.suggestions, out.suggest_note = ready[row.id]
            out.suggested_at = row.suggested_at
        else:
            out.suggestions, out.suggest_note = suggestions(db, user, row, axes)
    return out


def suggestions(
    db: Session,
    user: User | None,
    row: SearchMiss,
    axes: Axes | None = None,
    *,
    meaning: Meaning | None = None,
) -> tuple[list[Suggestion], str]:
    """「이것 아닐까」 를 **지금 셈한다** — 그 범위의 **축** 타입에서 이름 · 식별자 · 별칭이
    비슷한 것(pg_trgm). 화면은 대개 미리 셈한 것을 읽는다(`stored`).

    기록 타입(시장 서비스 건 · 시험 결과)에는 제안하지 않는다 — 별칭은 사람이 이름으로 부르는
    것(모델 · 부품 · 공급사)에 붙는다. **짐작이다** — 사람이 고른 것만 붙는다. 여러 줄을
    잇달아 보면 `axes` 를 함께 넘긴다(범위마다 한 번만 묻는다). `user` 가 없으면(워커의 미리
    셈) 부서를 가리지 않고 `SUGGEST_KEEP` 개를 낸다.

    `meaning` 을 주면(워커가 검토함에 서는 줄을 셀 때) **뜻이 가까운 것**도 더한다(ADR 0076 —
    글자로 찾은 것 뒤에, `MEANING_KEEP` 개까지). 그 자리에서 셀 때(화면)는 주지 않는다 — 줄마다
    모델을 두 번(뜻 · 리랭커) 부르면 한 쪽이 수십 초가 된다."""
    found, size = _axes_of(db, row.scope, axes)
    if not found:
        return [], RECORD_NOTE
    hits, note = similar(db, user, found, row.norm, size=size, keep=SUGGEST_KEEP)
    if meaning is not None:
        extra, why = meaning.find(db, found, row.text, exclude=[one.id for one in hits])
        if extra and note:
            # 글자로는 축이 커서 건너뛰었다(`SUGGEST_MAX_ROWS`) — 뜻은 색인으로 찾는다.
            note = f"찾을 객체가 {size:,}건이라 글자로는 건너뛰고 뜻으로만 찾았습니다."
        elif not hits and not extra and why:
            note = f"{note} {why}".strip()
        hits = hits + extra
    return (hits if user is None else pick(hits, SUGGEST)), note


RECORD_NOTE = "기록 타입이라 제안하지 않습니다 — 별칭은 이름으로 부르는 축에 붙습니다."

#: 이 범위의 축이 뜻으로 찾기 대상이 아니다(설치는 뜻으로 찾기를 쓴다).
MEANING_OFF_NOTE = (
    "이 범위의 축 타입은 뜻으로 찾기 대상이 아니라 글자로만 찾았습니다(온톨로지 › 찾기 "
    "설정에서 대상을 추가하면 뜻이 가까운 것도 제안합니다)."
)
#: 뜻으로 찾기를 못 불렀다(Ollama 가 꺼졌다 …).
MEANING_DOWN_NOTE = "뜻으로 찾기를 부르지 못해 글자로만 찾았습니다 — 밤에 다시 계산합니다."


@dataclass
class Meaning:
    """**한 차례(작업 하나)의 뜻으로 찾기**(ADR 0076) — 대상 타입은 한 번만 읽고, 한 번 못
    부르면 그 차례의 나머지 줄은 다시 부르지 않는다(줄마다 시간 상한 — 몇 초 — 을 기다리게
    된다). 수는 작업의 요약에 싣는다."""

    targets: set[uuid.UUID] | None = None
    """뜻으로 찾기 대상 타입 — 비면 설치가 뜻으로 찾기를 안 쓴다(그때는 아무 말도 안 한다)."""
    unavailable: bool = False
    asked: int = 0
    found: int = 0

    def find(
        self, db: Session, axes: list[ObjectType], text: str, *, exclude: list[uuid.UUID]
    ) -> tuple[list[Suggestion], str]:
        """`axes` 에서 `text` 와 뜻이 가까운 것 — 글자로 이미 찾은 것(`exclude`)은 빼고. 부서를
        가리지 않는다(읽을 때 거른다, `stored`). 리랭커가 있으면 관련도, 없으면 뜻의 거리."""
        from app.modules.semantic import services as semantic
        from app.shared import embedding

        if self.unavailable:
            return [], MEANING_DOWN_NOTE
        if self.targets is None:
            self.targets = semantic.target_ids(db) if embedding.enabled() else set()
        if not self.targets:
            return [], ""
        ids = {one.id for one in axes} & self.targets
        if not ids:
            return [], MEANING_OFF_NOTE
        self.asked += 1
        got = semantic.nearest(db, None, text, among=ids, exclude=exclude, limit=MEANING_KEEP)
        if got.state == "unavailable":
            self.unavailable = True
            return [], MEANING_DOWN_NOTE
        if got.state != "ready":
            return [], ""
        out = [
            Suggestion(
                id=one.row.id,
                type_slug=one.object_type.slug,
                type_label=one.object_type.label,
                label=one.row.label,
                key=one.row.key,
                matched="meaning",
                matched_text=one.heading,
                score=one.relevance if one.relevance is not None else one.similarity,
                scored_by="rerank" if one.relevance is not None else "distance",
            )
            for one in got.rows
        ]
        if out:
            self.found += 1
        return out, ""

    def state(self) -> str:
        """`off`(안 씀 · 대상 아님) · `unavailable`(못 부름) · `ready`(찾았다)."""
        if self.unavailable:
            return "unavailable"
        return "ready" if self.asked else "off"


def _axes_of(db: Session, scope: str, axes: Axes | None) -> tuple[list[ObjectType], int]:
    memo: Axes = axes if axes is not None else {}
    if scope not in memo:
        types = scope_types(db, scope) or []
        found = [one for one in types if one.usage == "axis"]
        memo[scope] = (found, _size(db, found) if found else 0)
    return memo[scope]


def stored(
    db: Session, user: User, rows: list[SearchMiss]
) -> dict[uuid.UUID, tuple[list[Suggestion], str]]:
    """**미리 셈해 둔** 「이것 아닐까」(ADR 0074) — 셈한 줄(`suggested_at`)만, 줄 id 마다.

    이름 · 식별자 · 타입은 지금의 객체에서 읽는다(바꾼 이름이 보인다). **지워진 것 · 이
    사람에게 안 보이는 것은 뺀다** — 워커는 부서를 가리지 않고 넉넉히(`SUGGEST_KEEP`) 셈해
    두었다. 다 빠지면 그렇다고 말한다(`GONE_NOTE`)."""
    ready = [one for one in rows if one.suggested_at is not None]
    wanted: set[uuid.UUID] = set()
    for one in ready:
        for got in one.suggested or []:
            try:
                wanted.add(uuid.UUID(str(got.get("id"))))
            except ValueError:
                continue
    alive: dict[uuid.UUID, tuple[str, str | None, str, str]] = {}
    seen = visible_owner_clause(user, ObjectInstance.owner_workspace_id)
    for batch in chunks(sorted(wanted, key=str)):
        for object_id, label, key, slug, type_label in db.execute(
            select(
                ObjectInstance.id,
                ObjectInstance.label,
                ObjectInstance.key,
                ObjectType.slug,
                ObjectType.label,
            )
            .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
            .where(ObjectInstance.id.in_(batch), ObjectInstance.deleted_at.is_(None), seen)
        ):
            alive[object_id] = (label, key, slug, type_label)
    out: dict[uuid.UUID, tuple[list[Suggestion], str]] = {}
    for one in ready:
        kept: list[Suggestion] = []
        for got in one.suggested or []:
            try:
                object_id = uuid.UUID(str(got.get("id")))
            except ValueError:
                continue
            found = alive.get(object_id)
            if found is None:
                continue
            label, key, slug, type_label = found
            kept.append(
                Suggestion(
                    id=object_id,
                    type_slug=slug,
                    type_label=type_label,
                    label=label,
                    key=key,
                    matched=str(got.get("matched") or "label"),
                    matched_text=str(got.get("matched_text") or ""),
                    score=float(got.get("score") or 0.0),
                    scored_by=str(got.get("scored_by") or ""),
                )
            )
        note = one.suggest_note or ""
        if not kept and one.suggested:
            note = GONE_NOTE
        out[one.id] = (pick(kept, SUGGEST), note)
    return out


def pick(hits: list[Suggestion], size: int) -> list[Suggestion]:
    """보여 줄 「이것 아닐까」 — **글자로 찾은 것 먼저, 뜻으로 찾은 것은 적어도 한 자리**
    (ADR 0076). 둘은 점수의 눈금이 달라(비슷함 · 관련도) 한 줄로 섞어 세우지 않는다. 글자로
    찾은 것이 자리를 다 채워도 뜻으로 찾은 것 하나는 보인다 — 글자가 다른 짝(「뒷면 커버」 ·
    「후면 커버」)은 글자로는 늘 뒤로 밀린다."""
    glyph = [one for one in hits if one.matched != "meaning"]
    meaning = [one for one in hits if one.matched == "meaning"]
    if not meaning:
        return glyph[:size]
    head = glyph[: size - 1]
    return head + meaning[: size - len(head)]


def _size(db: Session, axes: list[ObjectType]) -> int:
    return int(
        db.scalar(
            select(func.count()).where(
                ObjectInstance.type_id.in_([one.id for one in axes]),
                ObjectInstance.deleted_at.is_(None),
            )
        )
        or 0
    )


def similar(
    db: Session,
    user: User | None,
    axes: list[ObjectType],
    norm: str,
    *,
    size: int | None = None,
    keep: int = SUGGEST,
) -> tuple[list[Suggestion], str]:
    """`axes` 타입에서 이름 · 식별자 · 별칭이 `norm`(`compare_key`) 과 비슷한 것(pg_trgm) —
    별칭 후보의 「이것 아닐까」 와 이름 풀이가 없을 때의 `near` 가 함께 쓴다. **짐작이다.**
    `user` 가 없으면 부서를 가리지 않는다(워커의 미리 셈 — 읽을 때 거른다).

    **한 번에 수십 ms ~ 수백 ms 다** — 문턱(0.3)이 낮아 한 말에 축 객체의 절반 넘게 걸리기도
    해서(모델 코드처럼 앞부분이 같은 이름) 계획기가 trigram 인덱스를 버리고 다 훑는다. 축 객체
    1.3만 건에 45ms, 별칭 13만 건이 함께면 0.47초(2026-11-16 실측, ADR 0073) — 그래서 별칭
    후보는 워커가 미리 셈한다(ADR 0074). 같은 점수는 이름 · id 차례로 — 미리 보기와 적용이 같은
    추천을 고르게(지문)."""
    ids = [one.id for one in axes]
    if size is None:
        size = _size(db, axes)
    if size > SUGGEST_MAX_ROWS:
        return [], (
            f"찾을 객체가 {size:,}건이라 제안을 건너뛰었습니다 — 타입을 정해 찾거나 "
            "객체를 직접 고르세요."
        )
    seen = (
        visible_owner_clause(user, ObjectInstance.owner_workspace_id)
        if user is not None
        else true()
    )
    alive = (ObjectInstance.type_id.in_(ids), ObjectInstance.deleted_at.is_(None), seen)
    label_score = func.greatest(
        func.similarity(func.lower(ObjectInstance.label), norm),
        func.word_similarity(norm, func.lower(ObjectInstance.label)),
    )
    key_score = func.coalesce(func.similarity(func.lower(ObjectInstance.key), norm), 0.0)
    best: dict[uuid.UUID, tuple[float, str, str, ObjectInstance]] = {}
    for one, by_label, by_key in db.execute(
        select(ObjectInstance, label_score, key_score)
        .where(*alive, func.greatest(label_score, key_score) >= SIMILARITY_MIN)
        .order_by(
            func.greatest(label_score, key_score).desc(),
            ObjectInstance.label,
            ObjectInstance.id,
        )
        .limit(keep)
    ):
        if by_key > by_label:
            best[one.id] = (float(by_key), "key", one.key or "", one)
        else:
            best[one.id] = (float(by_label), "label", "", one)
    alias_score = func.greatest(
        func.similarity(func.lower(ObjectAlias.value), norm),
        func.word_similarity(norm, func.lower(ObjectAlias.value)),
    )
    for one, value, score in db.execute(
        select(ObjectInstance, ObjectAlias.value, alias_score)
        .join(ObjectInstance, ObjectInstance.id == ObjectAlias.object_id)
        .where(ObjectAlias.type_id.in_(ids), *alive, alias_score >= SIMILARITY_MIN)
        .order_by(alias_score.desc(), ObjectInstance.label, ObjectInstance.id)
        .limit(keep)
    ):
        if float(score) > best.get(one.id, (0.0, "", "", one))[0]:
            best[one.id] = (float(score), "alias", value, one)
    by_id = {one.id: one for one in axes}
    ranked = sorted(best.values(), key=lambda got: (-got[0], got[3].label, str(got[3].id)))[
        :keep
    ]
    return [
        Suggestion(
            id=one.id,
            type_slug=by_id[one.type_id].slug,
            type_label=by_id[one.type_id].label,
            label=one.label,
            key=one.key,
            matched=how,
            matched_text=text,
            score=round(score, 2),
        )
        for score, how, text, one in ranked
    ], ""


def get(db: Session, miss_id: uuid.UUID) -> SearchMiss:
    row = db.get(SearchMiss, miss_id)
    if row is None:
        raise NotFound(
            code("OBJECTS", 112), "그 별칭 후보가 없습니다 — 이미 정리됐을 수 있습니다."
        )
    return row


# --- 미리 셈(ADR 0074) -----------------------------------------------------------


def night_mark(now: datetime) -> datetime:
    """가장 최근의 밤 시각(`ALIAS_SUGGEST_NIGHT_HOUR`, 서버 현지) — 그 전에 셈한 것은 그 밤에
    다시 센다(그 사이에 생긴 객체 · 별칭이 제안에 들게)."""
    local = now.astimezone()
    mark = local.replace(
        hour=get_settings().alias_suggest_night_hour, minute=0, second=0, microsecond=0
    )
    if mark > local:
        mark -= timedelta(days=1)
    return mark


def due_clause(mark: datetime) -> ColumnElement[bool]:
    """셈할 대기 줄 — **검토함에 서는 줄**(`shown_clause`)은 안 셈했거나 이 밤 전에 셈한
    것(새로 세 번을 넘기면 곧), 나머지는 이 밤 전에 생겨 안 셈했거나 7일 넘게 지난 것.

    몇 번 안 찾은 줄을 생기자마자 세지 않는 까닭: 오타 하나마다 작업이 하나씩 들어간다(그 줄은
    별칭 후보 창의 뒤쪽에만 있고, 그 자리에서도 시간 안에서 센다)."""
    shown = shown_clause()
    never = SearchMiss.suggested_at.is_(None)
    return and_(
        SearchMiss.status == "pending",
        or_(
            and_(shown, or_(never, SearchMiss.suggested_at < mark)),
            and_(
                ~shown,
                or_(
                    and_(never, SearchMiss.first_at < mark),
                    SearchMiss.suggested_at < mark - timedelta(days=RARE_REFRESH_DAYS - 1),
                ),
            ),
        ),
    )


def _others_waiting(db: Session) -> bool:
    """다른 작업이 기다리나 — 그러면 하던 묶음까지만 하고 비켜 준다(남은 것은 다음 차례)."""
    from app.modules.jobs.models import Job

    return (
        db.scalar(
            select(Job.id).where(Job.status == "queued", Job.kind != SUGGEST_KIND).limit(1)
        )
        is not None
    )


def refresh(
    db: Session,
    *,
    progress: Callable[[str, int, int], None],
    commit: Callable[[], None],
    seconds: float = SUGGEST_RUN_SECONDS,
    now: datetime | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """**셈할 줄의 「이것 아닐까」 를 셈해 적는다** — 검토함에 서는 줄(많이 찾은 것)부터. 작업
    (`alias_suggest`)의 본문이다.

    `SUGGEST_BATCH` 줄마다 적고 커밋한다 — 셈하는 동안은 읽기만 하고, 적을 때만 그 줄들이
    잠긴다. `seconds` 가 지나거나 **다른 작업이 기다리면** 거기서 멈춘다(남은 것은 다음 차례 —
    워커가 1분마다 다시 넣는다). 부서를 가리지 않고 넉넉히(`SUGGEST_KEEP`) 센다 — 읽을 때 그
    사람에게 보이는 것만 남긴다(`stored`). `scope` 를 주면 그 범위(타입 · 인터페이스 slug)의
    줄만."""
    started = time.monotonic()
    mark = night_mark(now or datetime.now(UTC))
    due = due_clause(mark)
    if scope is not None:
        due = and_(due, SearchMiss.scope == scope)
    order = (
        shown_clause().desc(),
        SearchMiss.suggested_at.is_(None).desc(),
        weight().desc(),
        func.jsonb_array_length(SearchMiss.askers).desc(),
        SearchMiss.last_at.desc(),
        SearchMiss.id,
    )
    total = int(db.scalar(select(func.count()).where(due)) or 0)
    axes: Axes = {}
    meaning = Meaning()
    done = suggested = 0
    stopped = ""
    progress("「이것 아닐까」 셈", 0, total)
    while True:
        rows = list(
            db.execute(
                select(SearchMiss, shown_clause())
                .where(due)
                .order_by(*order)
                .limit(SUGGEST_BATCH)
            ).tuples()
        )
        if not rows:
            break
        results: list[tuple[uuid.UUID, list[dict[str, Any]], str]] = []
        for row, shown in rows:
            # 뜻으로도 찾는 것은 **검토함에 서는 줄만**(ADR 0076) — 사람이 처리하는 줄이다. 몇
            # 번 안 찾은 줄(대기의 대부분)까지 모델을 부르면 밤 차례가 몇 배로 길어진다.
            hits, note = suggestions(db, None, row, axes, meaning=meaning if shown else None)
            results.append(
                (
                    row.id,
                    [
                        {
                            "id": str(one.id),
                            "matched": one.matched,
                            "matched_text": one.matched_text[:200],
                            "score": one.score,
                            **({"scored_by": one.scored_by} if one.scored_by else {}),
                        }
                        for one in hits
                    ],
                    note[:300],
                )
            )
        # 셈한 때 — `now` 를 받았으면 그것(밤 시각보다 앞서지 않게: 그러면 같은 줄을 또 센다).
        stamp = now if now is not None else datetime.now(UTC)
        # 적는 차례는 id 차례 — 다른 쓰기(못 찾은 말 남기기)와 잠금 차례가 엇갈리지 않게.
        for row_id, found, note in sorted(results, key=lambda got: str(got[0])):
            db.execute(
                update(SearchMiss)
                .where(SearchMiss.id == row_id)
                .values(suggested=found, suggested_at=stamp, suggest_note=note)
            )
        commit()
        done += len(results)
        suggested += sum(1 for _, found, _ in results if found)
        progress("「이것 아닐까」 셈", done, max(total, done))
        if time.monotonic() - started >= seconds:
            stopped = "time"
            break
        if _others_waiting(db):
            stopped = "yield"
            break
    left = int(db.scalar(select(func.count()).where(due)) or 0)
    took = time.monotonic() - started
    if done:
        log.info(
            "별칭 후보 「이것 아닐까」 셈: %d줄(제안 있음 %d) · %.1f초 · 남은 %d",
            done,
            suggested,
            took,
            left,
        )
    why = {"time": " · 시간이 다 돼 멈춤", "yield": " · 다른 작업에 비켜 멈춤"}.get(
        stopped, ""
    )
    by_meaning = {
        "ready": f" · 뜻으로 찾은 것 있음 {meaning.found:,}",
        "unavailable": " · 뜻으로 찾기를 못 불러 글자로만",
    }.get(meaning.state(), "")
    counted = f"「이것 아닐까」 {done:,}줄 계산(제안 있음 {suggested:,}{by_meaning})"
    return {
        "summary": (
            f"{counted} · 남은 {left:,}{why} — 남은 것은 다음 차례에"
            if left
            else f"{counted} · 남은 것 없음"
        ),
        "done": done,
        "suggested": suggested,
        "meaning": meaning.found,
        "meaning_state": meaning.state(),
        "left": left,
        "seconds": round(took, 1),
        "stopped": stopped,
        "night_mark": mark.isoformat(),
    }


def schedule(db: Session, now: datetime | None = None) -> bool:
    """**워커가 1분마다 부른다** — 셈할 줄(`due_clause`)이 있으면 작업을 넣는다(넣었으면 True).

    두 워커가 같은 때 봐도 하나만 넣고(자문 잠금), 이미 기다리거나 돌면 안 넣는다. 지난 차례가
    실패 · 취소됐으면 한 시간 기다린다 — 같은 실패를 1분마다 쌓지 않게."""
    from app.modules.jobs import services as job_services
    from app.modules.jobs.models import Job

    if not db.scalar(
        sql_text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
        {"key": SUGGEST_KIND + ":schedule"},
    ):
        return False
    if db.scalar(
        select(Job.id)
        .where(Job.kind == SUGGEST_KIND, Job.status.in_(("queued", "running")))
        .limit(1)
    ):
        return False
    now = now or datetime.now(UTC)
    last = db.scalar(
        select(Job)
        .where(Job.kind == SUGGEST_KIND, Job.status.in_(("done", "failed", "cancelled")))
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if last is not None and last.status != "done":
        failed_at = last.finished_at or last.created_at
        if now - failed_at < SUGGEST_RETRY_AFTER:
            return False
    if db.scalar(select(SearchMiss.id).where(due_clause(night_mark(now))).limit(1)) is None:
        return False
    job_services.enqueue(
        db, kind=SUGGEST_KIND, params={"reason": "timer"}, user=None, workspace_id=None
    )
    db.commit()
    return True


def suggest_state(
    db: Session, now: datetime | None = None, scope: str | None = None
) -> dict[str, int]:
    """미리 셈이 어디까지 왔나 — 대기 줄 중 셈한 것 · 셈할 것(검토함에 서는 줄은 따로).
    `scope` 를 주면 그 범위만(검토함을 타입으로 거른 때)."""
    mark = night_mark(now or datetime.now(UTC))
    shown = shown_clause()
    where = [SearchMiss.status == "pending"]
    if scope is not None:
        where.append(SearchMiss.scope == scope)
    row = db.execute(
        select(
            func.count().filter(shown),
            func.count().filter(shown, SearchMiss.suggested_at.isnot(None)),
            func.count(),
            func.count().filter(SearchMiss.suggested_at.isnot(None)),
            func.count().filter(due_clause(mark)),
        ).where(*where)
    ).one()
    return {
        "shown": int(row[0]),
        "shown_ready": int(row[1]),
        "pending": int(row[2]),
        "ready": int(row[3]),
        "due": int(row[4]),
    }


# --- 붙이기 · 무시 ----------------------------------------------------------------


@dataclass
class AttachPlan:
    miss: SearchMiss
    target: ObjectInstance
    object_type: ObjectType
    value: str
    before: list[str]
    after: list[str]
    warnings: list[str] = field(default_factory=list)
    blocking: list[str] = field(default_factory=list)
    """이것이 있으면 붙이지 않는다 — 사람이 먼저 할 일."""


def plan_attach(
    db: Session, user: User, miss: SearchMiss, object_id: uuid.UUID, value: str | None
) -> AttachPlan:
    """그 말을 이 객체의 별칭으로 붙이면 **무엇이 바뀌나.** 아무것도 안 바꾼다.

    권한(그 객체를 고칠 수 있나)과 범위(그 말을 찾은 타입의 객체인가)는 여기서 거절한다 —
    계획을 보여 준 뒤에 막히면 사람은 왜 보여 줬는지 묻는다."""
    target = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == object_id,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if target is None:
        raise NotFound(code("OBJECTS", 11), "객체를 찾을 수 없습니다.")
    object_type = db.get(ObjectType, target.type_id)
    if object_type is None:  # pragma: no cover - FK 가 막는다
        raise NotFound(code("OBJECTS", 10), "타입을 찾을 수 없습니다.")
    allowed = scope_types(db, miss.scope) or []
    if object_type.id not in {one.id for one in allowed}:
        where = describe(db, user, miss, suggest=False).scope_label
        raise AppError(
            code("OBJECTS", 113),
            f"「{miss.text}」 은(는) {where}에서 못 찾은 말입니다 — "
            f"{object_type.label}의 객체에는 붙이지 않습니다(그 범위의 객체를 고르세요).",
            status=422,
        )
    managed.require_objects_editable(object_type, what="별칭을 붙이지")
    require_owner_edit(
        db, user, target.owner_workspace_id, what="객체", code_value=code("OBJECTS", 12)
    )
    word = clean(value if value is not None else miss.text)
    if not word or len(word) > aliases.MAX_VALUE:
        raise AppError(
            code("OBJECTS", 89),
            f"별칭은 1~{aliases.MAX_VALUE}자입니다: 「{word[:40]}」",
            status=422,
        )
    norm = compare_key(word)
    before = aliases.human_of(db, [target.id]).get(target.id, [])
    plan = AttachPlan(
        miss=miss,
        target=target,
        object_type=object_type,
        value=word,
        before=before,
        after=list(before),
    )
    if norm in {compare_key(one) for one in before}:
        plan.warnings.append("이미 이 객체의 별칭입니다 — 붙일 것이 없습니다.")
    else:
        plan.after = [*before, word]
    holder = aliases.taken_by(db, object_type, aliases.HUMAN, [word]).get(norm)
    if holder is not None and holder != target.id:
        # 임자의 이름은 이 사람이 그 객체를 볼 수 있을 때만(`aliases.holder_name`). 검토함의
        # 결정 기록은 이 말의 이름을 읽는 사람의 눈으로 다시 정한다
        # (`review._CANDIDATE_NAMED` — 말을 바꾸면 함께).
        plan.blocking.append(
            f"「{word}」 은(는) 이미 {aliases.holder_name(db, holder, user)}의 별칭입니다 — "
            "같은 별칭이 둘이면 어느 쪽인지 아무도 모릅니다. 그쪽 별칭을 먼저 정리하세요."
        )
    if norm in (compare_key(target.label), compare_key(target.key or "")):
        # 찾은 사람이 못 본 까닭은 부서 범위만이 아니다 — 열람 제한(ADR 0112)의 타입 · 값
        # 규칙일 수도 있고, 그것은 시스템 관리자가 정한다. 「부서 밖」 으로만 말하면 검토자가
        # 부서 일로 읽는다(2026-12-19 점검, A25 와 같은 모양).
        plan.warnings.append(
            "이 객체의 이름(식별자)과 같습니다 — 찾은 사람에게 안 보였을 수 있습니다(부서 "
            "밖이거나 시스템 관리자가 정한 열람 제한)."
        )
    clash = db.scalar(
        select(ObjectInstance.id).where(
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.id != target.id,
            ObjectInstance.deleted_at.is_(None),
            or_(
                func.lower(ObjectInstance.label) == word.lower(),
                func.lower(ObjectInstance.key) == word.lower(),
            ),
        )
    )
    if clash is not None:
        # 그 객체의 이름도 이 사람이 볼 수 있을 때만 — 식별자로 맞았으면 이름이 새 말이다.
        # 검토함의 결정 기록은 이 이름을 읽는 사람의 눈으로 다시 정한다
        # (`review._CANDIDATE_NAMED` — 말을 바꾸면 함께).
        named = aliases.holder_name(db, clash, user)
        plan.warnings.append(
            f"같은 타입의 「{named}」 의 이름(식별자)과 같습니다 — 그 표기로 찾으면 둘이 "
            "나옵니다(데이터 품질의 「별칭이 다른 객체의 이름과 같음」)."
        )
    return plan


def attach(db: Session, user: User, plan: AttachPlan) -> int:
    """계획대로 붙이고 그 말을 「별칭으로 붙임」 으로 — 함께 닫은 줄 수(같은 말을 통합 검색 ·
    인터페이스에서 못 찾은 줄도 이제 찾힌다). **부르는 쪽이 커밋한다.**"""
    if plan.blocking:
        raise Conflict(code("OBJECTS", 114), plan.blocking[0])
    miss, target, object_type = plan.miss, plan.target, plan.object_type
    before, after = aliases.set_human(
        db,
        target,
        object_type,
        [
            aliases.Incoming(
                value=plan.value,
                source="별칭 후보",
                note=(
                    f"원천이 보낸 코드 · {miss.source_rows}줄"
                    if miss.source_rows and not miss.hits
                    else f"못 찾은 말 · {miss.hits}번"
                ),
            )
        ],
        mode="add",
        verified=user,
    )
    if before != after:
        audit.record(
            db,
            action="object.update",
            actor=user,
            target_table="objects",
            target_id=target.id,
            target_label=f"{object_type.slug}:{target.label}",
            workspace_id=target.owner_workspace_id,
            changes={"aliases": {"before": before, "after": after}},
            reason=f"별칭 후보 — 못 찾은 말 「{miss.text}」 을(를) 별칭으로",
        )
    reach = interfaces.load_ends(db).reach_of(object_type.slug)
    now = datetime.now(UTC)
    closed = 0
    for one in db.scalars(
        select(SearchMiss).where(
            SearchMiss.norm == compare_key(plan.value),
            SearchMiss.status == "pending",
            SearchMiss.scope.in_(["", *reach]),
        )
    ):
        if one.id != miss.id:
            closed += 1
        _decide(one, "attached", user, now, target.id)
    _decide(miss, "attached", user, now, target.id)
    return closed


def _decide(
    row: SearchMiss, status: str, user: User | None, now: datetime, object_id: Any = None
) -> None:
    row.status = status
    row.decided_by_id = user.id if user is not None else None
    row.decided_at = now if user is not None else None
    row.object_id = object_id


def decide(
    db: Session, user: User, ids: list[uuid.UUID], action: str
) -> tuple[int, list[str]]:
    """무시(`ignore`)하거나 대기로 되돌린다(`restore`) — `(한 것, 못 한 줄의 이유)`.
    **부르는 쪽이 커밋한다.** 하나가 막혀도 나머지는 간다."""
    rows = {
        one.id: one for one in db.scalars(select(SearchMiss).where(SearchMiss.id.in_(ids)))
    }
    refused = [f"{one} 은(는) 이미 없습니다" for one in ids if one not in rows]
    now = datetime.now(UTC)
    done = 0
    for one in rows.values():
        if action == "ignore":
            if one.status == "attached":
                refused.append(f"「{one.text}」: 이미 별칭으로 붙인 말입니다")
                continue
            _decide(one, "ignored", user, now)
        else:
            _decide(one, "pending", None, now)
        done += 1
    return done, refused


# --- 홈 「남은 일」 ----------------------------------------------------------------


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """**여러 번 찾았는데 못 찾은 이름 · 원천이 보낸 코드** — 부서 관리자 이상에게. 검토함과
    같은 줄만 센다(`shown_clause` — 세 번 이상 · 두 사람이거나 다른 날 또 · 최근, 원천의 코드는
    최근만) — 한 번 친 오타 · 한 번에 몰아 친 것까지 세면 그 수는 늘 크고, 늘 큰 수는 아무도 안
    읽는다."""
    if not is_any_manager(db, viewer):
        return []
    count = int(
        db.scalar(select(func.count()).where(SearchMiss.status == "pending", shown_clause()))
        or 0
    )
    return [
        extensions.MaintenanceItem(
            key="alias_candidates",
            label="못 찾은 이름 · 원천이 보낸 코드(별칭 후보)",
            count=count,
            link="/quality#alias_candidates",
        )
    ]


def pending_by_scope(db: Session) -> dict[str, int]:
    """범위마다 대기 수 — 채울 곳(`fill.py`)이 「별칭 없는 객체」 의 무게로 쓴다."""
    return {
        scope: int(count)
        for scope, count in db.execute(
            select(SearchMiss.scope, func.count())
            .where(SearchMiss.status == "pending")
            .group_by(SearchMiss.scope)
        )
    }
