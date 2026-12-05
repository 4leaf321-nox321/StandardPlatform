"""식별자 · 유일 속성의 **겹침을 막는 잠금**(트랜잭션 자문 잠금, `pg_advisory_xact_lock`).

확인(`services.require_key_free` · `require_unique_properties` · 파일의 미리 읽기)과 넣기
사이에 남이 끼면 둘 다 「없다」 를 보고 둘 다 넣는다 — 시간이 다 돼 다시 보낸 AI 의 POST 두
개가 같은 식별자의 객체 둘을 만들었다(2026-12-05 점검). 범위가 타입마다 달라(`key_scope`) DB
유일 제약으로는 못 건다(`models.ObjectInstance.key`). 그래서 확인하기 **전에** (타입, 범위,
값)을 잠근다 — 같은 값을 넣으려는 둘째는 첫째가 끝날 때까지 기다렸다가, 확인에서 첫째의 객체를
보고 409 를 받는다. 잠금은 트랜잭션이 끝나면(커밋 · 되돌림) 저절로 풀린다.

## 차례 — 교착을 막는다

1. **타입 잠금** — 객체 하나를 만들거나 고치는 길은 **함께 쓰기**(shared)로 잡고 값마다
   잠근다. 값이 많은 일괄(파일 · 행으로 넣기 · 데이터 소스 · 일괄 수정의 유일 칸 · 부서
   옮기기 · 옮기기 · 되돌리기)은 **혼자 쓰기**(exclusive)로 타입을 통째로 잡는다 — 값마다
   수천 개를 잡으면 DB 의 잠금 표가 넘친다(`max_locks_per_transaction` 64 x 연결 수, 넘으면
   「out of shared memory」).
2. **값 잠금** — 잠금 번호 차례로, 한 문장에.
3. 그 **뒤에** 줄 잠금(`FOR UPDATE`) · 쓰기. 줄을 먼저 잠근 채 자문 잠금을 기다리면, 자문
   잠금을 쥔 일괄이 그 줄을 고치려 할 때 서로 기다린다(DB 가 하나를 끊어 500 이 된다).

식별자도 유일 칸도 없는 타입(`key_policy="none"` · 유일 칸 없음)은 아무것도 안 잠근다 — 지킬
값이 없고, 잠그면 그 타입의 쓰기가 괜히 줄을 선다.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.modules.objects.services import stored_text
from app.modules.ontology.models import ObjectType, PropertyDef
from app.modules.ontology.services import validate_properties
from app.shared.errors import AppError

#: 빈 값 — 유일 검사가 보지 않는다(`services.require_unique_properties`).
_EMPTY: tuple[Any, ...] = (None, "", [])

_SHARED = text("SELECT pg_advisory_xact_lock_shared(:k)")
_EXCLUSIVE = text("SELECT pg_advisory_xact_lock(:k)")
#: 값 잠금 여럿 — 배열 차례(번호 차례로 넘긴다)대로 하나씩 잡는다.
_EACH = text("SELECT count(pg_advisory_xact_lock(k)) FROM unnest(CAST(:ks AS bigint[])) AS k")


def _number(token: str) -> int:
    """잠금 번호 — 64비트(부호 있는). `hashtext` 의 32비트보다 우연히 겹칠 일이 훨씬 적다."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _scope(object_type: ObjectType, owner_workspace_id: uuid.UUID | None) -> str:
    """유일의 범위 — 전사면 하나, 부서면 부서마다(`key_scope`)."""
    if object_type.key_scope != "workspace":
        return "*"
    return str(owner_workspace_id) if owner_workspace_id is not None else "-"


def _type_token(object_type: ObjectType) -> int:
    return _number(f"objects:type:{object_type.id}")


def key_token(
    object_type: ObjectType, key: str | None, owner_workspace_id: uuid.UUID | None
) -> str | None:
    if not key:
        return None
    return f"objects:key:{object_type.id}:{_scope(object_type, owner_workspace_id)}:{key}"


def unique_tokens(
    object_type: ObjectType,
    defs: Iterable[PropertyDef],
    values: Mapping[str, Any],
    owner_workspace_id: uuid.UUID | None,
) -> list[str]:
    """유일 칸의 값마다 하나 — 값은 **저장된 글자의 모양**(`services.stored_text`)으로 적는다.
    확인이 그 글자로 견주므로, 같은 값이면 같은 잠금이어야 한다."""
    scope = _scope(object_type, owner_workspace_id)
    out: list[str] = []
    for definition in defs:
        value = values.get(definition.key)
        if not definition.unique or definition.key not in values or value in _EMPTY:
            continue
        out.append(
            f"objects:unique:{object_type.id}:{definition.key}:{scope}:{stored_text(value)}"
        )
    return out


def cleaned_unique(defs: Iterable[PropertyDef], raw: Mapping[str, Any]) -> dict[str, Any]:
    """보낸 값 가운데 **유일 칸**의 것을 저장할 모양으로(칸 하나씩 검증) — 줄을 잠그기 전에
    값 잠금을 정하려고. 틀린 값은 뺀다(뒤의 검증이 같은 말로 거절한다)."""
    out: dict[str, Any] = {}
    for definition in defs:
        if not definition.unique or definition.key not in raw:
            continue
        if raw[definition.key] in _EMPTY:
            continue
        try:
            cleaned = validate_properties([definition], {definition.key: raw[definition.key]})
        except AppError:
            continue
        if definition.key in cleaned:
            out[definition.key] = cleaned[definition.key]
    return out


def guarded(object_type: ObjectType, defs: Iterable[PropertyDef]) -> bool:
    """지킬 값이 있는 타입인가 — 식별자를 쓰거나 유일 칸이 있다."""
    return object_type.key_policy != "none" or any(one.unique for one in defs)


def hold(db: Session, object_type: ObjectType, tokens: Iterable[str | None]) -> None:
    """값 몇 개 — 타입을 함께 쓰기로 잡고, 값마다 번호 차례로 잠근다. 값이 없으면 아무것도
    안 한다."""
    numbers = sorted({_number(one) for one in tokens if one})
    if not numbers:
        return
    db.execute(_SHARED, {"k": _type_token(object_type)})
    db.execute(_EACH, {"ks": numbers})


def hold_type_shared(db: Session, object_type: ObjectType) -> None:
    """타입만 함께 쓰기로 — 값을 정하기 전에 읽을 것(객체의 부서)이 있을 때 먼저 잡는다.
    그동안 그 타입을 혼자 쓰기로 잡는 일괄(부서 옮기기 · 일괄 수정)이 끼지 못한다. 같은
    트랜잭션이 다시 잡아도(`hold`) 막히지 않는다."""
    db.execute(_SHARED, {"k": _type_token(object_type)})


def hold_values(
    db: Session,
    object_type: ObjectType,
    *,
    owner_workspace_id: uuid.UUID | None,
    key: str | None = None,
    defs: Iterable[PropertyDef] = (),
    values: Mapping[str, Any] | None = None,
) -> None:
    """객체 하나가 쓰려는 식별자 · 유일 값 — **확인하기 전에, 줄을 잠그기 전에** 부른다."""
    hold(
        db,
        object_type,
        [
            key_token(object_type, key, owner_workspace_id),
            *unique_tokens(object_type, defs, values or {}, owner_workspace_id),
        ],
    )


def hold_type(
    db: Session, object_type: ObjectType, defs: Iterable[PropertyDef] | None = None
) -> None:
    """값이 많은 일괄 — 타입을 **혼자 쓰기**로 잡는다(그 타입의 식별자 · 유일 값을 쓰는 다른
    쓰기는 이 트랜잭션이 끝날 때까지 기다린다). `defs` 를 주면 지킬 값이 없는 타입은
    건너뛴다."""
    if defs is not None and not guarded(object_type, defs):
        return
    db.execute(_EXCLUSIVE, {"k": _type_token(object_type)})


def hold_types(db: Session, object_types: Iterable[ObjectType]) -> None:
    """타입 여럿을 혼자 쓰기로 — **잠금 번호 차례로**(두 타입을 서로 반대로 잡는 둘이 서로
    기다리지 않게. 옮기기 A → B 와 B → A 가 함께 들 때)."""
    for number in sorted({_type_token(one) for one in object_types}):
        db.execute(_EXCLUSIVE, {"k": number})
