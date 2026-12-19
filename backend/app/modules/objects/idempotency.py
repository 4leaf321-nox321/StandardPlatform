"""멱등 키 — 같은 요청을 두 번 보내도 한 번만 한다(ADR 0107).

AI · 스크립트가 객체를 만들다 시간이 다 돼 답을 못 받으면, 들어갔는지 모르고 같은 것을
다시 보낸다. 식별자가 있는 타입은 두 번째가 409 로 막히지만(`keylock`), 식별자가 없는 기록
타입은 막을 것이 없어 같은 기록이 둘 생겼다. 요청에 `Idempotency-Key: <키>` 를 붙이면:

- 처음 — 그대로 만들고, 키 · 보낸 내용의 지문 · 만든 객체를 **같은 트랜잭션에** 남긴다(만들기가
  실패하면 키도 안 남는다 — 고쳐서 같은 키로 다시 보내면 된다).
- 같은 사람 · 같은 일 · 같은 키 · **같은 내용** — 새로 만들지 않고 처음 만든 객체를 돌려준다
  (응답 머리 `Idempotent-Replayed: true`).
- 같은 키 · **다른 내용** — 422(OBJECTS-0168). 키를 잘못 다시 쓴 것이다 — 처음 것을 조용히
  돌려주면 보낸 쪽은 새것이 생긴 줄 안다.
- 처음 만든 객체를 그 뒤에 지웠으면 — 409(OBJECTS-0169). 다시 만들지 않는다(지운 것을 되살릴지
  새로 만들지는 사람이 정한다 — 새로 만들려면 새 키).

함께 온 두 요청(시간이 다 되기 직전에 다시 보낸 것)은 **키를 잠그고** 확인한다
(`pg_advisory_xact_lock`) — 둘 다 「처음」 으로 읽어 둘을 만들지 않는다. 이 잠금은 식별자 잠금
(`keylock`)보다 먼저 잡는다 — 차례가 늘 같아 서로 기다리다 멈추지 않는다.

키는 그 사람의 것이다 — 다른 사람이 같은 키를 써도 서로 모른다. 24시간 뒤에는 워커가 지운다
(`purge`) — 그 뒤에 같은 키로 오면 처음으로 읽는다.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects.models import IdempotencyKey, ObjectInstance
from app.shared.errors import AppError, Conflict, code
from app.shared.permissions import visible_owner_clause

#: 요청 머리 이름 — IETF 초안(The Idempotency-Key HTTP Header Field)과 같은 이름.
HEADER = "Idempotency-Key"
#: 다시 보낸 것을 돌려줄 때 응답에 싣는 머리.
REPLAYED_HEADER = "Idempotent-Replayed"
#: 이만큼 남긴다(시간). 다시 보내기는 몇 분 안의 일이다.
KEEP_HOURS = 24
#: 키의 모양 — 공백 없는 보이는 ASCII 1~200자(uuid · `record-2026-12-05-1` 같은 것 — 한글은
#: HTTP 머리에 실리지도 않는다). MCP `object_create` 가 같은 모양으로 보내기 전에 본다
#: (`_IDEMPOTENCY_KEY_SHAPE`, 시험이 둘을 견준다).
_KEY_SHAPE = re.compile(r"[\x21-\x7e]{1,200}")
#: 한 번에 지우는 줄 수(`purge`) — 큰 DELETE 하나로 표를 오래 잠그지 않는다.
_PURGE_BATCH = 5_000


def checked_key(raw: str | None) -> str | None:
    """머리의 키 — 없으면 None, 모양이 아니면 422(OBJECTS-0170)."""
    if raw is None:
        return None
    if not _KEY_SHAPE.fullmatch(raw):
        raise AppError(
            code("OBJECTS", 170),
            f"{HEADER} 는 공백 없는 영문 · 숫자 · 기호 1~200자입니다(예: uuid).",
            status=422,
        )
    return raw


def digest(body: Any) -> str:
    """보낸 내용의 지문 — 키 차례 · 공백과 상관없이 같은 내용이면 같다."""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def object_create_scope(type_id: uuid.UUID) -> str:
    return f"object.create:{type_id}"


def claim(
    db: Session, user: User, scope: str, key: str, request_digest: str
) -> ObjectInstance | None:
    """이 키로 이미 만든 객체 — 처음이면 None.

    키를 잠근 뒤에 읽는다(트랜잭션이 끝날 때 풀린다). 같은 키로 함께 온 다른 요청은 앞의
    것이 커밋할 때까지 여기서 기다렸다가 그 결과를 본다. 24시간이 지난 기록은 지우고 처음으로
    읽는다.

    **그 객체를 지금 볼 수 있나를 먼저 본다** — 만든 뒤 남의 부서로 옮겨졌으면 그 id · 지운
    때를 싣지 않는다(그 부서의 일이 새지 않게, 2026-12-06 검토).
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock, 0))"),
        {"lock": f"idempotency:{user.id}:{scope}:{key}"},
    )
    mine = (
        IdempotencyKey.user_id == user.id,
        IdempotencyKey.scope == scope,
        IdempotencyKey.key == key,
    )
    db.execute(
        delete(IdempotencyKey).where(
            *mine, IdempotencyKey.created_at <= func.now() - timedelta(hours=KEEP_HOURS)
        )
    )
    found = db.scalar(select(IdempotencyKey).where(*mine))
    if found is None:
        return None
    row = db.scalar(
        select(ObjectInstance).where(
            ObjectInstance.id == found.object_id,
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    )
    if found.request_digest != request_digest:
        raise AppError(
            code("OBJECTS", 168),
            f"이 {HEADER} 는 다른 내용의 요청에 이미 썼습니다 — 새로 만들려면 새 키를 쓰세요.",
            status=422,
            details={"object_id": str(row.id) if row is not None else None},
        )
    if row is None:
        raise Conflict(
            code("OBJECTS", 169),
            f"이 {HEADER} 로 만든 객체를 지금은 볼 수 없습니다 — 새 키를 쓰세요.",
            details={"object_id": None, "deleted_at": None},
        )
    if row.deleted_at is not None:
        raise Conflict(
            code("OBJECTS", 169),
            f"이 {HEADER} 로 만든 객체는 그 뒤에 삭제됐습니다 — 다시 만들려면 새 키를 쓰세요.",
            details={"object_id": str(row.id), "deleted_at": row.deleted_at.isoformat()},
        )
    return row


def remember(
    db: Session,
    user_id: uuid.UUID,
    scope: str,
    key: str,
    request_digest: str,
    object_id: uuid.UUID,
) -> None:
    """처음 한 것을 남긴다 — 만든 것과 **같은 트랜잭션**에서(커밋은 부른 쪽이)."""
    db.add(
        IdempotencyKey(
            user_id=user_id,
            scope=scope,
            key=key,
            request_digest=request_digest,
            object_id=object_id,
        )
    )


def purge(db: Session, now: datetime | None = None) -> int:
    """24시간이 지난 키를 지운다 — 지운 수. 워커의 「오래된 기록 정리」 가 부른다. 묶음마다
    커밋한다 — 큰 DELETE 하나로 표를 오래 잠그지 않는다."""
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=KEEP_HOURS)
    total = 0
    while True:
        batch = (
            select(IdempotencyKey.id)
            .where(IdempotencyKey.created_at <= cutoff)
            .limit(_PURGE_BATCH)
            .scalar_subquery()
        )
        result = db.execute(delete(IdempotencyKey).where(IdempotencyKey.id.in_(batch)))
        gone = int(getattr(result, "rowcount", 0) or 0)
        db.commit()
        total += gone
        if not gone or gone < _PURGE_BATCH:
            return total
