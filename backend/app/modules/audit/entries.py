"""변경 이력을 **찾는** 길 — 무엇을(일) · 누가 · 언제(ADR 0125).

목록이 최근 것부터 50건씩뿐이던 때는, 기록이 십만 줄을 넘는 설치에서 「지난주에 이 타입을
누가 고쳤나」 를 답할 수 없었다 — 객체 생성 기록이 나머지를 모두 덮는다.

**대상의 이름으로는 거르지 않는다.** 기록은 못 보는 객체의 이름도 담고, 응답에서만 가린다
(`extensions.audit_views`). 이름으로 거르게 두면 가린 줄도 **건수**에는 세어져, 이름을 바꿔
가며 물으면 못 보는 객체가 있는지 알 수 있다.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta

from sqlalchemy import ColumnElement, and_, false, func, or_, select, true
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit import labels
from app.modules.audit.models import AuditEntry
from app.modules.workspaces.models import WorkspaceMember
from app.shared import audit
from app.shared.errors import AppError, code

#: 이 밖의 날짜는 거르지 않는 것과 같다 — 기록은 설치한 날부터 오늘까지뿐이다. 그대로 셈하면
#: 9999-12-31 의 다음 날 · 1년의 시간대 옮김이 달력을 넘어 500 이 난다.
EARLIEST = date(1970, 1, 2)
LATEST = date(9000, 1, 1)


def managed_ids(db: Session, viewer: User) -> list[uuid.UUID] | None:
    """기록을 볼 수 있는 부서들 — None 이면 전부(시스템 관리자). 판정은
    `permissions.editable_owner_clause` 와 같다(관리자인 부서)."""
    if viewer.is_system_admin:
        return None
    return list(
        db.scalars(
            select(WorkspaceMember.workspace_id).where(
                WorkspaceMember.user_id == viewer.id, WorkspaceMember.role == "manager"
            )
        )
    )


def present_actions(db: Session, managed: Sequence[uuid.UUID] | None) -> list[str]:
    """볼 수 있는 기록에 **있는** 일 — 고르는 자리가 0건인 것을 늘어놓지 않게.

    표를 통째로 묶지(`distinct`) 않고 색인에서 다음 이름을 하나씩 짚는다. 이 표는 지우지 않아
    계속 자라는데(객체 하나에 한 줄), 일의 종류는 백 몇십 개를 넘지 않는다.
    """
    found: list[str] = []
    last: str | None = None
    while True:
        after = select(func.min(AuditEntry.action))
        if last is not None:
            after = after.where(AuditEntry.action > last)
        last = db.scalar(after)
        if last is None:
            return found
        if managed is not None:
            # 부서 id 를 값으로 넘긴다 — 하위 질의로 두면 DB 가 부서의 기록이 드문 것을 모르고
            # 그 일의 줄을 처음부터 훑는다.
            mine = select(AuditEntry.id).where(
                AuditEntry.action == last, AuditEntry.workspace_id.in_(managed)
            )
            if db.scalar(mine.limit(1)) is None:
                continue
        found.append(last)


def group_clause(db: Session, key: str) -> ColumnElement[bool]:
    """그 묶음의 일들 — 「정의를 누가 바꿨나」 처럼 일 하나보다 넓게 볼 때."""
    if not labels.is_group(key):
        raise AppError(
            code("AUDIT", 2),
            f"모르는 묶음입니다: {key}",
            status=422,
            details={"allowed": [one.key for one in labels.groups()] + [labels.OTHER_KEY]},
        )
    if key == labels.OTHER_KEY:
        names = [
            name
            for name in present_actions(db, None)
            if labels.group_of(name) == labels.OTHER_KEY
        ]
    else:
        names = [name for one in labels.groups() if one.key == key for name in one.actions]
    return AuditEntry.action.in_(names) if names else false()


def actor_clause(raw: str) -> ColumnElement[bool]:
    """그 이름의 사람이 한 일 — 이름의 일부로.

    기록의 이름 칸(`actor_label`)을 훑지 않고 **계정에서 찾아 id 로** 거른다 — 색인을 타고,
    그 뒤 이름을 바꾼 사람의 옛 기록도 함께 나온다. 계정이 없는 기록(시스템이 한 일 · 지워진
    계정)은 박아 둔 이름으로 본다.

    **「시스템」 이라고만 적으면 사람 없이 한 일만이다.** 설치의 첫 관리자 이름이 「시스템
    관리자」 라, 일부로 찾으면 그 사람의 기록이 워커의 것을 모두 덮는다.
    """
    needle = raw.strip()
    if not needle:
        return true()
    if needle == audit.SYSTEM_LABEL:
        return and_(
            AuditEntry.actor_id.is_(None), AuditEntry.actor_label == audit.SYSTEM_LABEL
        )
    people = select(User.id).where(
        or_(
            User.display_name.icontains(needle, autoescape=True),
            # 이름이 빈 계정은 기록에도 아이디로 남는다.
            and_(User.display_name == "", User.email.icontains(needle, autoescape=True)),
        )
    )
    return or_(
        AuditEntry.actor_id.in_(people),
        and_(
            AuditEntry.actor_id.is_(None),
            AuditEntry.actor_label.icontains(needle, autoescape=True),
        ),
    )


def period_clause(since: date | None, until: date | None) -> ColumnElement[bool]:
    """그 날짜들 — 서버의 시간대로, **끝 날짜도 그날 끝까지** 든다."""
    where: list[ColumnElement[bool]] = []
    if since is not None and since >= EARLIEST:
        # 먼 뒤의 날짜부터는 답이 0건이다 — 셈이 넘치지 않게 끝에서 멈춘다.
        where.append(AuditEntry.created_at >= _midnight(min(since, LATEST)))
    if until is not None and until <= LATEST:
        first = max(until, EARLIEST)
        where.append(AuditEntry.created_at < _midnight(first + timedelta(days=1)))
    return and_(*where) if where else true()


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone()
