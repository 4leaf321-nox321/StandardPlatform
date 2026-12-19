"""플랫폼 자기소개의 자동 요약 — **무엇이 담겼나**(ADR 0019).

타입별 건수를 읽을 때마다 센다. 사람이 쓴 소개는 쓴 날에 멈추지만 이것은 늘 지금이다 —
에이전트는 이것으로 「여기에 보고서가 있나」 를 가른다. 낡음 표시는 **타입이 생기고 없어지는
것**과 정본이 바깥인지(`managed_by`)뿐이다 — 건수는 늘 변해서 표시로 쓰면 소개가 매일 낡는다.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects import typecounts
from app.modules.objects.models import ObjectInstance
from app.modules.ontology.models import ObjectType
from app.shared import querycap, viewlimits
from app.shared.extensions import PROFILE_SHOWN, ProfileFact, count_text, listed
from app.shared.permissions import visible_owner_clause

log = logging.getLogger(__name__)

#: 한 줄에 늘어놓는 타입 수 — 그 밖은 「그 밖에 N종」.
SHOWN = PROFILE_SHOWN

#: 열람 제한 값 규칙이 걸린 사람에게 그 타입을 그 자리에서 세는 시간(초) — 한 번 읽는 데
#: **모두 합쳐서**(ADR 0112 §4, 계수표는 전부의 수라 못 쓴다). MCP 는 접속 때 이 답을
#: 2초까지만 기다리고, 넘으면 안내문에서 자기소개를 통째로 뺀다. 상한 없이 세던 때는 200만 건
#: 타입 하나에 0.58초였고 2,000만 건이면 그 기다림을 넘었다 — 끊긴 요청의 셈은 백엔드에서
#: 끝까지 돌고, 실패는 붙들어 두지 않아 접속마다 같은 셈이 다시 돌았다(2026-12-19 점검).
#: 넘으면 그 타입만 「셀 수 없음」 이고 자기소개의 나머지는 그대로다.
COUNT_SECONDS = 1.0

#: 시간 안에 못 센 타입의 건수 자리 — 0 으로 쓰면 읽는 쪽(사람이든 AI 든)이 「없다」 로 읽는다.
UNCOUNTED = "셀 수 없음"


def _counts(db: Session) -> dict[uuid.UUID, int]:
    """타입별 객체 수 — 계수표(ADR 0038). 1분씩 붙들어 두던 것(그래도 비면 운영에서 수십 초 —
    MCP 접속이 그만큼 늦었다)을 걷었다."""
    return typecounts.counts(db)


def _visible_counts(
    db: Session, user: User, type_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int | None]:
    """그 사람에게 보이는 객체 수 — 타입마다 그 자리에서, 주어진 차례로 **모두 합쳐
    `COUNT_SECONDS` 안에서** 센다. 시간 안에 못 센 타입은 None(「셀 수 없음」).

    값 규칙은 행마다 `properties` 를 봐야 해서 계수표 · 색인만으로는 못 센다. 상한은
    `set_config(…, true)`(그 트랜잭션에만)라 저장점 안에서 걸고 끝나면 앞 값으로 되돌린다 —
    그대로 두면 같은 요청의 뒤 질의(지표 · 소개)까지 묶인다. 끊기면 저장점을 되돌리며 상한도
    함께 돌아가고, 트랜잭션의 나머지는 그대로 읽힌다. 요청의 상한이 더 짧으면 그것을 따른다."""
    if not type_ids:
        return {}
    previous, current = db.execute(
        text(
            "SELECT current_setting('statement_timeout'), setting::bigint "
            "FROM pg_settings WHERE name = 'statement_timeout'"
        )
    ).one()
    deadline = time.monotonic() + COUNT_SECONDS
    out: dict[uuid.UUID, int | None] = {}
    for type_id in type_ids:
        left = round((deadline - time.monotonic()) * 1000)
        if current and 0 < int(current) < left:
            left = int(current)
        if left < 1:
            out[type_id] = None
            continue
        try:
            with db.begin_nested():
                db.execute(select(func.set_config("statement_timeout", str(left), True)))
                out[type_id] = int(
                    db.scalar(
                        select(func.count())
                        .select_from(ObjectInstance)
                        .where(
                            ObjectInstance.type_id == type_id,
                            ObjectInstance.deleted_at.is_(None),
                            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
                        )
                    )
                    or 0
                )
                db.execute(select(func.set_config("statement_timeout", str(previous), True)))
        except DBAPIError as caught:
            if not querycap.cancelled(caught):
                raise
            log.info(
                "자기소개: 타입 %s 의 보이는 수를 %dms 안에 세지 못해 「%s」 으로 싣습니다"
                "(열람 제한 값 규칙)",
                type_id,
                left,
                UNCOUNTED,
            )
            out[type_id] = None
    return out


def _listed(rows: list[tuple[ObjectType, int | None]]) -> str:
    return listed(
        [
            f"{row.label}({UNCOUNTED})"
            if count is None
            else f"{row.label} {count_text(count)}"
            for row, count in rows
        ],
        "종",
        SHOWN,
    )


def facts(db: Session, user: User | None = None) -> list[ProfileFact]:
    """`user` 를 주면 그 사람에게 가려진 것(열람 제한, ADR 0112)을 뺀다 — 타입 규칙에 걸린
    타입은 싣지 않고, 값 규칙에 걸린 타입은 그 자리에서 보이는 것만 센다(계수표는 전부의
    수다). 그 셈은 실을 타입만, 계수표의 수가 작은 것부터 모두 합쳐 `COUNT_SECONDS` 안에서 —
    큰 타입 하나가 시간을 다 써서 작은 타입까지 못 세는 일이 없게. 못 센 타입은
    「셀 수 없음」 이다."""
    totals = _counts(db)
    counts: dict[uuid.UUID, int | None] = dict(totals)
    limits = viewlimits.limits_of(user)
    kinds = [
        row
        for row in db.scalars(select(ObjectType).order_by(ObjectType.sort_order))
        if row.is_active and row.kind_class != "system" and not limits.hides_type(row.id)
    ]
    if user is not None and limits.rows:
        ruled = {one.type_id for one in limits.rows} & {row.id for row in kinds}
        order = sorted(ruled, key=lambda one: (totals.get(one, 0), str(one)))
        counts.update(_visible_counts(db, user, order))
    ranked = sorted(
        ((row, counts.get(row.id, 0)) for row in kinds),
        # 못 센 타입은 뒤로 — 계수표의 수(가려진 것까지)로 줄을 세우면 그 자리가 크기를 말한다.
        key=lambda one: 1 if one[1] is None else -one[1],
    )
    logs = [one for one in ranked if one[0].usage == "log"]
    axes = [one for one in ranked if one[0].usage != "log"]
    marks = {f"type:{row.slug}": f"타입 「{row.label}」" for row in kinds}
    lines: list[str] = []
    if logs:
        lines.append(f"기록 — {_listed(logs)}")
    if axes:
        lines.append(f"축 — {_listed(axes)}")
    uncounted = [row.label for row, count in ranked if count is None]
    if uncounted:
        lines.append(
            f"{UNCOUNTED} — {listed(uncounted, '종', SHOWN)}: 이번 조회의 시간 안에 다 세지 "
            "못했다(0건이 아니다 — 수는 그 타입의 목록으로 본다)"
        )
    outside = [row for row in kinds if row.managed_by]
    if outside:
        lines.append(
            "정본이 바깥인 타입(여기서 못 고친다) — "
            + listed([f"{row.label}({row.managed_by})" for row in outside], "종", SHOWN)
        )
        marks.update(
            {
                f"managed:{row.slug}={row.managed_by}": (
                    f"「{row.label}」 의 정본이 {row.managed_by}"
                )
                for row in outside
            }
        )
    opened = [row.label for row in kinds if row.core]
    if opened:
        lines.append("코어 공개(바깥 시스템이 받아 간다) — " + listed(opened, "종", SHOWN))
    return [ProfileFact(key="types", label="담긴 것", lines=lines, marks=marks)]


def hidden_marks(db: Session, user: User, keys: Sequence[str]) -> set[str]:
    """낡음 표시(`type:` · `managed:`) 가운데 그 사람의 「없어짐」 줄에 이름을 싣지 않을
    것 — 타입 규칙(ADR 0112)으로 그 사람에게 가려진 타입의 것과, 그 slug 의 타입이 이제 없어
    가려졌는지 알 수 없는 것(삭제한 타입 · slug 를 바꾸기 전의 표시). 비활성으로 돌린 타입 ·
    정본이 바뀌기 전의 표시처럼 「담긴 것」 에 안 서는 표시도 slug 로 찾는다. 그 사람에게
    걸리는 타입 규칙이 없으면 빈 것이다."""
    limits = viewlimits.limits_of(user)
    if not limits.hidden_types:
        return set()
    slug_of: dict[str, str] = {}
    for key in keys:
        kind, _, rest = key.partition(":")
        if kind == "type":
            slug_of[key] = rest
        elif kind == "managed":
            slug_of[key] = rest.partition("=")[0]
    if not slug_of:
        return set()
    shown = {
        slug
        for type_id, slug in db.execute(
            select(ObjectType.id, ObjectType.slug).where(
                ObjectType.slug.in_(sorted(set(slug_of.values())))
            )
        )
        if not limits.hides_type(type_id)
    }
    return {key for key, slug in slug_of.items() if slug not in shown}
