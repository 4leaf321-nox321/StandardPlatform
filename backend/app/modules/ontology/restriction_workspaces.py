"""열람 제한의 「볼 수 있는 부서」 와 부서의 일생 — 통폐합 · 보관(ADR 0112 보강, 2026-12-19).

규칙은 볼 수 있는 부서를 **id 글자로** 적고(`view_restrictions.workspace_ids` — FK 없음),
판정은 지금 소속과의 교집합뿐이다(`shared/viewlimits.load`). 그래서 부서 통폐합이 멤버를 받을
부서로 옮기면, 원본 부서만 적은 규칙은 그 순간부터 시스템 관리자 말고는 아무에게도 안 맞는다 —
옮겨 간 사람은 방금 받을 부서로 옮겨 온 자기 부품의 단가까지 잃는다(칸 규칙에는 소유 부서
예외가 없다). 막히는 쪽이라 새지는 않지만, 그 팀이 맡던 일이 관리자가 알아챌 때까지 멈췄고,
정의 › 열람 제한 화면은 보관 · 0명인 부서도 이름만 보여 원인을 찾기 어려웠다.

    workspace_content   통폐합(자료 이동)의 종류 「열람 제한」 — 고르면 같은 트랜잭션에서 받을
                        부서를 그 규칙의 볼 수 있는 부서에 **추가**한다(미리 선택하지 않는다)
    _reassign_effects   계획이 말한다 — 멤버만 옮기면 어느 규칙이 누구에게서 사라지나, 받을
                        부서를 추가하면 몇 명이 새로 보나(넓어지는 범위)
    workspace_states    부서마다 보관인가 · 구성원 몇 명 — 목록 · 창이 보인다
    stranded            볼 수 있는 부서가 모두 보관 · 0명인 규칙 — 목록이 경고하고 홈에 한 줄

**구성원은 한 셈으로 센다**(`_viewers`) — 시스템 관리자(규칙과 상관없이 늘 본다)와 삭제된
계정(로그인할 수 없다 — 지워도 멤버십 줄은 남는다)은 뺀다. 계획의 「확인할 것」 과 목록의
구성원 수 · 아무에게도 안 맞는 규칙 · 창이 고를 부서가 모두 이 셈이다. 갈리면 계획은
「아무에게도 맞지 않습니다」 라는데 목록은 「구성원 1명」 으로 멀쩡해 보인다 — 화면으로 만든
부서에는 만든 시스템 관리자가 늘 관리자로 들어 있다(2026-12-19 검토). 그래서 부서 화면의
구성원 수(`WorkspaceOut.member_count` — 멤버십 줄 전부)와 다를 수 있다.

**원본 부서는 규칙에서 빼지 않는다** — 멤버를 옮기지 않은 통폐합(객체만 넘김)이면 원본의
구성원이 그대로 남아 있고, 빼면 그 사람들이 말없이 못 보게 된다. 보관 · 0명이 된 원본은 목록이
「보관 · 구성원 0명」 으로 보이므로 시스템 관리자가 나중에 정리한다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects.services import properties_of
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.ontology.restrictions import (
    KIND_LABELS,
    WORKSPACES_MAX,
    _named,
    _state,
    label_of,
)
from app.modules.ontology.services import InvalidValue
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared import audit, extensions
from app.shared.errors import code

#: 통폐합(자료 이동)의 종류 이름 — 화면 · 요청 · 작업 결과가 쓴다.
REASSIGN_KIND = "view_restrictions"
#: 멤버를 옮기는 종류(부서 모듈 자신의 것 — `workspaces/services.own_content`).
MEMBERS_KIND = "members"


@dataclass(frozen=True)
class WorkspaceState:
    """규칙이 적은 부서 하나의 지금."""

    slug: str
    name: str
    is_active: bool
    members: int
    """그 부서로 볼 사람 수(`_viewers` — 시스템 관리자 · 삭제된 계정 제외)."""


def _ids(values: Iterable[str]) -> list[uuid.UUID]:
    found: list[uuid.UUID] = []
    for one in values:
        try:
            found.append(uuid.UUID(one))
        except ValueError:
            continue
    return found


def _viewers(query: Select[Any]) -> Select[Any]:
    """멤버십 줄 가운데 **그 부서로 볼 사람**만 — 시스템 관리자와 삭제된 계정을 뺀다(머리말).
    정지한 계정은 센다 — 다시 활성화하면 그대로 본다(정지는 잠시 막는 것이다)."""
    return query.join(User, User.id == WorkspaceMember.user_id).where(
        User.is_system_admin.is_(False), User.deleted_at.is_(None)
    )


def workspace_states(
    db: Session, ids: Iterable[str] | None = None
) -> dict[str, WorkspaceState]:
    """부서 id 글자 → 지금(보관인가 · 구성원 몇 명 — `_viewers` 의 셈). **지워진 부서는
    빠진다** — 부르는 쪽이 「(삭제된 부서)」 로 보인다. `ids` 를 안 주면 모든 부서(보관 포함) —
    규칙 창이 고를 부서마다 목록과 같은 셈을 보인다."""
    wanted = None if ids is None else set(_ids(ids))
    if wanted is not None and not wanted:
        return {}
    counted = _viewers(
        select(WorkspaceMember.workspace_id, func.count()).group_by(
            WorkspaceMember.workspace_id
        )
    )
    found = select(Workspace)
    if wanted is not None:
        counted = counted.where(WorkspaceMember.workspace_id.in_(wanted))
        found = found.where(Workspace.id.in_(wanted))
    counts = {workspace_id: int(total) for workspace_id, total in db.execute(counted)}
    return {
        str(row.id): WorkspaceState(
            slug=row.slug,
            name=row.name,
            is_active=row.is_active,
            members=counts.get(row.id, 0),
        )
        for row in db.scalars(found)
    }


def live(state: WorkspaceState | None) -> bool:
    """그 부서로 지금 볼 사람이 있나 — 보관하지 않았고 구성원이 있다."""
    return state is not None and state.is_active and state.members > 0


def stranded(row: ViewRestriction, states: Mapping[str, WorkspaceState]) -> bool:
    """볼 수 있는 부서가 **모두 보관됐거나 구성원이 없나**(지워진 부서 포함).

    그러면 그 규칙은 시스템 관리자 말고는 아무에게도 안 맞거나(구성원 0명), 없어진 조직에만
    남았다(보관 — 그 부서의 옛 구성원만 본다). 통폐합 · 보관 뒤에 받은 부서를 추가해야 하는
    규칙이다."""
    return not any(live(states.get(one)) for one in row.workspace_ids)


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """볼 수 있는 부서가 모두 보관 · 0명인 규칙 — 고칠 수 있는 사람(시스템 관리자)의 홈에.

    안 띄우면 그 규칙에 걸린 사람들이 「왜 안 보이지」 를 물어 올 때까지 아무도 모른다."""
    if not viewer.is_system_admin:
        return []
    rows = list(db.scalars(select(ViewRestriction)))
    if not rows:
        return []
    states = workspace_states(db, {one for row in rows for one in row.workspace_ids})
    return [
        extensions.MaintenanceItem(
            key="view_restrictions_stranded",
            label="볼 수 있는 부서가 모두 보관됐거나 구성원이 없는 열람 제한",
            count=sum(1 for row in rows if stranded(row, states)),
            link="/admin/ontology/restrictions",
            severity="warning",
        )
    ]


# --- 통폐합(자료 이동) ------------------------------------------------------------


def naming(db: Session, workspace_id: uuid.UUID) -> list[ViewRestriction]:
    """그 부서를 볼 수 있는 부서로 적은 규칙들(만든 차례)."""
    return list(
        db.scalars(
            select(ViewRestriction)
            .where(ViewRestriction.workspace_ids.contains([str(workspace_id)]))
            .order_by(ViewRestriction.created_at, ViewRestriction.id)
        )
    )


def shown_label(db: Session, row: ViewRestriction) -> str:
    """사람이 읽는 규칙 이름 — 「부품 · 단가(칸)」 · 「인사 평가(타입 전부)」 ·
    「과제 · 보안등급 = 대외비(값이 맞는 객체)」."""
    object_type = db.get(ObjectType, row.type_id)
    name = object_type.label if object_type else str(row.type_id)
    kind = KIND_LABELS.get(row.kind, row.kind)
    if row.kind == "type":
        return f"{name}({kind})"
    key = next(
        (one.label for one in properties_of(db, row.type_id) if one.key == row.key), row.key
    )
    if row.kind == "row":
        return f"{name} · {key} = {' · '.join(row.values or [])}({kind})"
    return f"{name} · {key}({kind})"


def _members(db: Session, workspace_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """그 부서들의 구성원 — 목록과 같은 셈(`_viewers`). 시스템 관리자는 규칙과 상관없이 늘
    보고, 삭제된 계정은 아무것도 못 본다 — 둘 다 새로 보거나 못 보게 되는 사람이 아니다."""
    ids = list(workspace_ids)
    if not ids:
        return set()
    return set(
        db.scalars(
            _viewers(select(WorkspaceMember.user_id)).where(
                WorkspaceMember.workspace_id.in_(ids)
            )
        )
    )


def _reassign_effects(
    db: Session, source: uuid.UUID, target: uuid.UUID, picked: frozenset[str]
) -> list[str]:
    """통폐합의 계획이 말하는 것 — 원본 부서를 적었고 받을 부서는 안 적은 규칙마다.

    - 「열람 제한」 을 고르면: 받을 부서가 볼 수 있는 부서가 된다 — 받을 부서의 지금 구성원 중
      그 규칙에 걸리던 사람이 **새로 본다**(넓어지는 범위 — 옮겨 오는 멤버는 이미 보던 사람).
    - 안 고르고 멤버를 옮기면: 옮겨 간 멤버가 그 규칙에 걸린다(그 규칙의 다른 부서 구성원이
      아니면) — 다른 부서에 구성원이 없으면 그 규칙은 **아무에게도 안 맞는다**.

    멤버를 옮기기 **전에** 센다(통폐합이 옮기기 전에 부른다)."""
    rules = [row for row in naming(db, source) if str(target) not in row.workspace_ids]
    if not rules:
        return []
    if REASSIGN_KIND in picked:
        found = db.get(Workspace, target)
        target_name = found.name if found else str(target)
        joining = _members(db, [target])
        widened: list[str] = []
        for row in rules:
            newcomers = len(joining - _members(db, _ids(row.workspace_ids)))
            tail = (
                f"그 부서 구성원 {newcomers}명이 새로 이 자료를 봅니다."
                if newcomers
                else "새로 보는 사람은 없습니다."
            )
            widened.append(
                f"「{shown_label(db, row)}」 — 받을 부서({target_name})도 볼 수 있는 부서가 "
                f"됩니다. {tail}"
            )
        return widened
    if MEMBERS_KIND not in picked:
        return []
    moving = _members(db, [source])
    if not moving:
        return []
    lost: list[str] = []
    for row in rules:
        staying = _members(db, [one for one in _ids(row.workspace_ids) if one != source])
        losing = len(moving - staying)
        if not staying:
            lost.append(
                f"「{shown_label(db, row)}」 — 멤버를 이동하면 이 규칙은 아무에게도 맞지 "
                f"않습니다. 이동한 멤버 {losing}명도 이 자료를 볼 수 없게 되고, 시스템 "
                "관리자만 봅니다."
            )
        elif losing:
            lost.append(
                f"「{shown_label(db, row)}」 — 멤버를 이동하면 이동한 멤버 {losing}명이 이 "
                "자료를 볼 수 없게 됩니다."
            )
    # 어떻게 피하나(「열람 제한」 도 선택)는 여기 섞지 않는다 — `WorkspaceContent.effects_note`
    # 가 따로 싣는다. 섞으면 「확인할 것」 의 수가 규칙 수보다 하나 많았다(2026-12-19 검토).
    return lost


def _extend_blockers(db: Session, source: uuid.UUID, target: uuid.UUID) -> list[str]:
    """받을 부서를 추가하면 규칙 하나의 부서가 상한(`WORKSPACES_MAX`)을 넘는 것 — 넘긴 채로
    두면 그 규칙을 화면에서 수정할 때마다 「부서는 20개까지」 로 거절된다."""
    out: list[str] = []
    for row in naming(db, source):
        ids = set(row.workspace_ids)
        if str(target) not in ids and len(ids) >= WORKSPACES_MAX:
            out.append(
                f"「{shown_label(db, row)}」 — 볼 수 있는 부서가 이미 {WORKSPACES_MAX}개라 "
                "받을 부서를 추가할 수 없습니다. 그 규칙의 부서를 먼저 정리하세요."
            )
    return out


def _extend(
    db: Session, source: uuid.UUID, target: uuid.UUID, actor: User | None = None
) -> int:
    """원본 부서를 적은 규칙마다 받을 부서를 볼 수 있는 부서에 **추가**한다 — 추가한 규칙 수.

    규칙마다 `view_restriction.update`(앞 · 뒤 · 사유 「부서 통폐합 — A → B」)를 남긴다 —
    화면에서 부서를 고친 것과 같은 기록이다. **커밋하지 않는다** — 통폐합의 한 트랜잭션이다.
    뜻으로 찾기는 다시 계산하지 않는다 — 그 재료는 규칙이 있는 것을 누구에게나 빼고 싣는다(볼
    수 있는 부서와 상관없다)."""
    blocked = _extend_blockers(db, source, target)
    if blocked:
        raise InvalidValue(code("ONTOLOGY", 119), blocked[0])
    names = {
        one: name
        for one, name in db.execute(
            select(Workspace.id, Workspace.name).where(Workspace.id.in_((source, target)))
        )
    }
    reason = f"부서 통폐합 — {names.get(source, '?')} → {names.get(target, '?')}"
    added = 0
    for row in naming(db, source):
        if str(target) in row.workspace_ids:
            continue
        object_type = db.get(ObjectType, row.type_id)
        before = _state(row, _named(db, row.workspace_ids))
        row.workspace_ids = [*row.workspace_ids, str(target)]
        db.flush()
        audit.record(
            db,
            action="view_restriction.update",
            actor=actor,
            target_table="view_restrictions",
            target_id=row.id,
            target_label=label_of(object_type, row) if object_type else str(row.id),
            changes={"before": before, "after": _state(row, _named(db, row.workspace_ids))},
            reason=reason,
        )
        added += 1
    return added


def workspace_content(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceContent]:
    """통폐합(자료 이동)의 종류 「열람 제한」 — 이 부서를 볼 수 있는 부서로 적은 규칙 수.

    **미리 선택하지 않는다**(`opt_in`) — 받을 부서를 추가하면 그 부서의 구성원 **모두**가
    가려진 자료를 보게 된다. 통폐합하는 사람이 계획의 넓어지는 범위를 읽고 고른다."""
    count = int(
        db.scalar(
            select(func.count())
            .select_from(ViewRestriction)
            .where(ViewRestriction.workspace_ids.contains([str(workspace_id)]))
        )
        or 0
    )
    return [
        extensions.WorkspaceContent(
            kind=REASSIGN_KIND,
            label="열람 제한",
            count=count,
            move=_extend,
            move_by=_extend,
            check=_extend_blockers,
            effects=_reassign_effects,
            effects_note=(
                "받을 부서를 위 규칙의 볼 수 있는 부서에 추가하려면 「열람 제한」 도 "
                "선택하세요."
            ),
            opt_in=True,
            hint=(
                "선택하면 이 부서를 볼 수 있는 부서로 정한 열람 제한에 받을 부서도 추가합니다 "
                "— 받을 부서의 구성원 모두가 그 자료를 보게 됩니다."
            ),
        )
    ]
