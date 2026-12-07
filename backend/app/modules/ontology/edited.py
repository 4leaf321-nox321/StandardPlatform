"""사람이 고친 정의의 칸(ADR 0115) — 가져오기가 그 값을 되돌리면 계획이 말한다.

정의 파일(정제 키트의 `02-정의/ontology.json`, 묶음의 정의)은 **받은 그때의 사본**이다. 그
뒤 온톨로지 담당이 화면에서 이름 · 도움말 · 고를 값을 고치면, 옛 파일을 다시 가져올 때 계획은
「label 이 바뀝니다」 만 적고 그것이 **사람이 고친 것을 되돌리는 일**인지는 말하지 않았다 —
고친 사람도 모른 채 옛 이름으로 돌아갔다.

그래서 화면(로그인 세션)의 정의 수정은 이 칸들의 **바뀐 것**을 감사 기록에 남기고, 가져오기의
계획은 바꾸려는 칸마다 「마지막으로 사람이 고친 값이 지금도 그대로인가」 를 본다. 그대로면
경고 한 줄 — **막지 않는다**(원천이 맞을 수도 있고, 사람이 그것을 보고 고른다).

사람인지는 **개인 토큰 없이 들어온 요청**인가로 가른다(`actor_token` 이 빈 것) — MCP · 키트 ·
게이트웨이는 모두 토큰으로 들어온다. 객체 값의 같은 판정은 `objects/humanedits.py` 다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry
from app.shared import audit

TRACKED: dict[str, tuple[str, ...]] = {
    "object_types": ("label", "description"),
    "property_defs": ("label", "help", "unit", "enum_options"),
    "relation_types": ("label", "description", "inverse_label"),
    "object_interfaces": ("label", "description"),
}
"""표마다 지켜보는 칸 — 사람이 읽는 말이다. 모양(종류 · 필수 · 유일)은 가져오기의 다른 경고가
이미 말한다."""

FIELD_LABELS = {
    "label": "이름",
    "description": "설명",
    "help": "도움말",
    "unit": "단위",
    "enum_options": "고를 값",
    "inverse_label": "역방향 이름",
}

ACTIONS = (
    "ontology.type.update",
    "ontology.property.update",
    "ontology.relation_type.update",
    "ontology.interface.update",
    "ontology.interface_property.update",
)
"""화면의 정의 수정 — 이 기록에만 칸의 전후가 남는다."""

_CHUNK = 1000


@dataclass(frozen=True)
class Touched:
    """가져오기가 바꾸려는 정의 한 줄 — 표 · 행 · 계획에 적는 이름 · 바꾸는 칸."""

    table: str
    row: Any
    name: str
    fields: tuple[str, ...]


def snapshot(row: Any, table: str) -> dict[str, Any]:
    """지켜보는 칸의 지금 값 — 수정 앞뒤로 떠서 `changes` 로 견준다."""
    return {name: _plain(getattr(row, name, None)) for name in TRACKED[table]}


def changes(before: dict[str, Any], row: Any, table: str) -> dict[str, Any] | None:
    """수정 앞의 `snapshot` 과 지금을 견준 바뀐 칸 — 없으면 None(빈 기록을 안 남긴다)."""
    moved = audit.diff(before, snapshot(row, table))
    return moved or None


def touched(table: str, row: Any, name: str, fields: list[str]) -> Touched | None:
    """계획의 수정 한 줄이 지켜보는 칸을 건드리면 그 줄 — 아니면 None."""
    watched = tuple(one for one in TRACKED.get(table, ()) if one in fields)
    return Touched(table, row, name, watched) if watched else None


def reverts(db: Session, lines: list[Touched]) -> list[str]:
    """바꾸려는 칸 가운데 **사람이 마지막으로 고친 값이 지금도 그대로인** 것 — 경고 줄로.

    감사 기록을 새것부터 보고 칸마다 처음 만난 사람의 수정 하나만 본다. 그 뒤 토큰이 다른
    값으로 바꿨으면 지금 값이 그 `after` 와 달라 말하지 않는다 — 되돌리는 것은 사람의 값이
    아니다."""
    if not lines:
        return []
    by_id = {line.row.id: line for line in lines}
    latest: dict[tuple[uuid.UUID, str], tuple[str, Any, Any]] = {}
    ids = list(by_id)
    for start in range(0, len(ids), _CHUNK):
        found = db.execute(
            select(
                AuditEntry.target_id,
                AuditEntry.actor_label,
                AuditEntry.created_at,
                AuditEntry.changes,
            )
            .where(
                AuditEntry.target_id.in_(ids[start : start + _CHUNK]),
                AuditEntry.action.in_(ACTIONS),
                AuditEntry.actor_token.is_(None),
            )
            .order_by(AuditEntry.seq.desc())
        )
        for target_id, who, when, moved in found:
            line = by_id.get(target_id) if target_id is not None else None
            if line is None or not isinstance(moved, dict):
                continue
            for name in line.fields:
                change = moved.get(name)
                if isinstance(change, dict) and (target_id, name) not in latest:
                    latest[(target_id, name)] = (who, when, change.get("after"))

    out: list[str] = []
    for line in lines:
        now = snapshot(line.row, line.table)
        mine = [
            (name, latest[(line.row.id, name)])
            for name in line.fields
            if (line.row.id, name) in latest
            and latest[(line.row.id, name)][2] == now.get(name)
        ]
        if not mine:
            continue
        said = " · ".join(FIELD_LABELS.get(name, name) for name, _ in mine)
        who, when, _after = max((one for _, one in mine), key=lambda one: one[1])
        out.append(
            f"{line.name}: 사람이 고친 값을 되돌립니다 — {said}"
            f"({who or '누군가'} · {when.astimezone().strftime('%Y-%m-%d %H:%M')}에 화면에서 "
            "고침). 정의 파일이 오래됐으면 지금 정의를 다시 받아 고치고, 원천이 맞으면 그대로 "
            "적용한다"
        )
    return out


def _plain(value: Any) -> Any:
    """JSON 으로 남길 수 있는 값 — 고를 값 목록은 목록 그대로."""
    if isinstance(value, (list, tuple)):
        return list(value)
    return value
