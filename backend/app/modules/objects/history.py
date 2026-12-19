"""객체의 이력 — **「작년엔 뭐였지」 에 그 객체 화면에서 답한다.**

감사 로그에는 「누가 어느 칸을 무엇에서 무엇으로」 가 이미 다 남아 있다. 다만 전사
목록 하나뿐이라 그 객체를 보면서는 못 읽는다. 여기서는 그 객체에 걸린 기록만 모아
시간순으로 주고, 각 기록에 **그 시점의 값 전체**를 붙인다.

## 그 시점의 값을 어떻게 아나

기록은 바뀐 것만 남긴다(`audit.diff`). 그래서 지금 값에서 **거꾸로** 간다: 마지막
기록의 「뒤」 는 지금 값이고, 그 기록의 `before` 를 대면 그 「앞」 이 나오고, 그것이
바로 전 기록의 「뒤」 다. 처음까지 가면 만들 때의 값이다. 스냅샷을 따로 저장하지 않는
이유는 그것 — 있는 기록으로 다 나온다.

## 되돌리기는 저장이다

「그 시점 값으로 되돌리기」 는 고치기와 **같은 검증**을 거친다. 그때 가리키던 객체가
지금은 지워졌거나, 그 사이 「무게는 1 이상」 규칙이 생겼으면 막고 이유를 말한다.
검증을 건너뛰면 되돌린 값이 화면에서 빈 칸으로 뜨고, 그것이 「없는 값」 인지 「지워진
것을 가리키는 값」 인지 아무도 모른다.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.flows import services as flow_services
from app.modules.objects import humanedits, lifecycle, system
from app.modules.objects import keys as key_history
from app.modules.objects.models import ObjectInstance
from app.modules.objects.services import (
    audit_state,
    leftover_properties,
    normalize_key,
    properties_of,
    require_key_free,
    require_refs_exist,
    require_unique_properties,
)
from app.modules.ontology import conversion, retype
from app.modules.ontology.models import DETACHED_KINDS, ObjectType, PropertyDef
from app.modules.ontology.services import InvalidValue, validate_properties
from app.modules.workspaces.models import Workspace
from app.shared import audit, viewlimits
from app.shared.errors import AppError, Conflict, NotFound, code

#: 값 기록에서 스냅샷을 구성하는 칸. 기록의 `changes` 키와 같다.
STATE_FIELDS = (
    "key",
    "label",
    "description",
    "status",
    "valid_from_year",
    "valid_to_year",
    "owner_workspace_id",
    "properties",
)


@dataclass
class Snapshot:
    key: str | None
    label: str
    status: str
    properties: dict[str, Any]
    description: str = ""
    valid_from_year: int | None = None
    valid_to_year: int | None = None
    """소유 부서는 **싣지 않는다** — 이력에는 서지만 되돌리기로 부서를 옮기지는 않는다.
    부서를 옮기는 일은 권한이 실린 일이라 그 화면(여럿 고치기·부서 통폐합)에서 한다."""


@dataclass
class Entry:
    id: uuid.UUID
    at: datetime
    actor_label: str
    action: str
    reason: str | None
    """`object` 면 이 객체의 값이 바뀐 기록, `relation` 이면 관계가 걸리거나 끊긴 기록."""
    kind: str
    changes: dict[str, Any] = field(default_factory=dict)
    """속성은 **칸별로** 풀어 준다 — 통째 diff 는 사람이 못 읽는다."""
    relation: dict[str, Any] | None = None
    snapshot: Snapshot | None = None
    batch: dict[str, Any] | None = None
    """여럿 골라 고치기로 같이 바뀐 기록이면 `{id, field_label, size}`."""
    document: dict[str, Any] | None = None
    """문서를 고친 기록(ADR 0053)이면 `{key, revision, chars, via, note}` — 값이 아니라 판이라
    그 시점의 값(되돌리기)이 없다. 옛 판은 문서의 「판 이력」 에서 연다."""
    run: dict[str, Any] | None = None
    """묶음 가져오기로 남은 기록이면 그 판과 원천 — `{id, at, source, label, origin,
    trace_url}`(ADR 0087)."""
    evidence: dict[str, Any] | None = None
    """그 줄의 근거(ADR 0110) — 묶음이 행마다 실어 온 `{file, sheet, row, page, slide,
    quote, …}`. 묶음이 근거를 안 보냈거나 사람이 고친 기록이면 없다."""


def _workspace_names(db: Session, rows: list[AuditEntry]) -> dict[str, str]:
    """기록에 남은 소유 부서 id → 이름. **기록은 id 로 남기고 보여 줄 때 이름으로** —
    부서 이름은 바뀌므로 이름으로 남기면 옛 기록이 지금 없는 이름을 가리킨다."""
    ids: set[uuid.UUID] = set()
    for entry in rows:
        change = (entry.changes or {}).get("owner_workspace_id")
        if not isinstance(change, dict):
            continue
        for value in (change.get("before"), change.get("after")):
            try:
                ids.add(uuid.UUID(str(value)))
            except ValueError:
                continue
    if not ids:
        return {}
    return {
        str(one.id): one.name
        for one in db.scalars(select(Workspace).where(Workspace.id.in_(ids)))
    }


def _split_properties(
    changes: dict[str, Any], workspaces: dict[str, str] | None = None
) -> dict[str, Any]:
    """통째 속성 diff 를 칸별로 — `properties` 하나를 `properties.<키>` 여럿으로. 소유
    부서는 id 대신 이름으로(전역이면 「(전역)」, 지워졌으면 「(지워진 부서)」)."""
    out: dict[str, Any] = {}
    names = workspaces or {}

    def workspace(value: Any) -> str:
        if value is None:
            return "(전역)"
        return names.get(str(value), "(지워진 부서)")

    for key, value in changes.items():
        # `_` 로 시작하는 키는 기록에 붙인 표식(묶음 번호 등)이다 — 사람이 읽을 칸이 아니다.
        if key.startswith("_"):
            continue
        # 「전→후」 꼴만 — 합치기의 merged_from 같은 메모는 사람이 읽을 칸이 아니다.
        if not isinstance(value, dict) or "after" not in value:
            continue
        if key == "owner_workspace_id":
            out[key] = {
                "before": workspace(value.get("before")),
                "after": workspace(value.get("after")),
            }
            continue
        if key != "properties":
            out[key] = value
            continue
        before = value.get("before") or {}
        after = value.get("after") or {}
        for prop in sorted(set(before) | set(after)):
            if before.get(prop) != after.get(prop):
                out[f"properties.{prop}"] = {
                    "before": before.get(prop),
                    "after": after.get(prop),
                }
    return out


#: 관계 기록이 남는 표 — 양 끝 id(`src` · `dst`)로 남는다. 원 표와 이은 선(`object_links`) ·
#: 제안된 관계(`relation_proposals`, ADR 0042)도 같은 모양이라 이력에 함께 선다.
RELATION_TABLES = ("object_relations", "object_links", "relation_proposals")
#: 이력을 고르는 갈래 — 전부 · 값 기록(이 객체의 기록 — 값 · 문서 · 첨부 · 문서 속 이름) ·
#: 관계 기록(이 객체가 한쪽 끝인 관계 · 링크 · 관계 제안). 줄의 `kind` 와 같은 말이다.
KINDS = ("all", "object", "relation")


def _where(row: ObjectInstance, kind: str = "all") -> ColumnElement[bool]:
    """이 객체에 걸린 기록 — `kind` 갈래(`KINDS`)만."""
    own = (AuditEntry.target_table == "objects") & (AuditEntry.target_id == row.id)
    if kind == "object":
        return own
    mine = str(row.id)
    ends = AuditEntry.target_table.in_(RELATION_TABLES) & or_(
        AuditEntry.changes["src"].astext == mine,
        AuditEntry.changes["dst"].astext == mine,
    )
    if kind == "relation":
        return ends
    return or_(own, ends)


def _entries(db: Session, row: ObjectInstance, kind: str = "all") -> list[AuditEntry]:
    """이 객체에 걸린 기록 전부, 오래된 것부터."""
    stmt = (
        select(AuditEntry)
        .where(_where(row, kind))
        # created_at 은 트랜잭션 시작 시각이라 한 트랜잭션 안에서는 같다 — 넣은 차례(seq)로.
        .order_by(AuditEntry.seq.asc())
    )
    return list(db.scalars(stmt))


def _hidden_ends(db: Session, viewer: User | None, rows: list[AuditEntry]) -> set[str]:
    """관계 기록의 끝 중 **보는 사람이 지금 못 보는 객체**의 id.

    기록은 맺을 때의 양 끝 이름(`src_label` · `dst_label`)을 박아 둔다. 그대로 내보내면 상세의
    「관련 객체」 는 숨기는 남의 부서 객체 이름이 이력에서는 보인다(2026-10-08). 객체 표에
    없는 끝(원 표 — 부서 · 계정)은 부서 소유가 아니라 늘 보인다."""
    if viewer is None or viewer.is_system_admin:
        return set()
    ends: set[uuid.UUID] = set()
    for entry in rows:
        if entry.action == MENTION_DECIDE:
            # 문서 속 이름(ADR 0122)의 판단 — 가리킨 객체의 이름을 박아 둔다.
            names: tuple[str, ...] = ("target",)
        elif entry.target_table == "objects":
            continue
        else:
            names = ("src", "dst")
        for name in names:
            with contextlib.suppress(ValueError):
                ends.add(uuid.UUID(str((entry.changes or {}).get(name))))
    return {str(one) for one in system.hidden_objects(db, viewer, ends)}


#: 문서 속 이름의 판단(ADR 0122) — 문서를 가진 객체의 이력에 선다. 값이 아니라 그 시점의 값이
#: 없다.
MENTION_DECIDE = "mention.decide"
_MENTION_STATUS = {"open": "확인 전", "linked": "연결", "dismissed": "아님"}


def _mention_reason(changes: dict[str, Any], hidden: set[str]) -> str:
    """「BT2041」 → 부품 「BT-2041」: 확인 전 → 연결 — 못 보는 객체는 이름을 가린다."""
    target = str(changes.get("target") or "")
    label = system.HIDDEN_LABEL if target in hidden else str(changes.get("target_label") or "")
    kind = str(changes.get("target_type") or "")
    before = _MENTION_STATUS.get(str(changes.get("before")), str(changes.get("before")))
    after = _MENTION_STATUS.get(str(changes.get("after")), str(changes.get("after")))
    return f"「{changes.get('surface') or ''}」 → {kind} 「{label}」: {before} → {after}"


def _ids_in(value: Any) -> set[str]:
    """값 안의 객체 id 모양 글자 — 글자 하나 · 목록 · 칸 묶음(dict)을 훑는다."""
    if isinstance(value, str):
        try:
            return {str(uuid.UUID(value))}
        except ValueError:
            return set()
    if isinstance(value, list):
        return {one for item in value for one in _ids_in(item)}
    if isinstance(value, dict):
        return {one for item in value.values() for one in _ids_in(item)}
    return set()


def _old_lifecycle(entry: AuditEntry) -> str | None:
    """**이름을 박던 때**의 지우기 · 합치기 기록이면 그 자리에 쓸 이름 없는 까닭 — 아니면
    None.

    그때의 까닭은 「<지운 것> 을 삭제하면서 참조를 비움」 · 「<진 쪽> 을 <이긴 쪽> 에 합침」
    이었다. 이름이 어디서 끝나는지 글자로는 못 가르므로 이름만 덜어 내지 않고 통째로 바꾼다."""
    reason = entry.reason or ""
    if reason.endswith(" 을 삭제하면서 참조를 비움"):
        return lifecycle.DETACHED
    if " 을 " in reason and reason.endswith(" 에 합침"):
        return lifecycle.MERGED_INTO if entry.action == "object.merge" else lifecycle.MERGED
    return None


def _old_involved(entry: AuditEntry, own: str) -> set[str]:
    """옛 기록에 이름이 박혔을 수 있는 객체 — 관계 기록은 양 끝, 합침 기록은 진 쪽, 칸을
    고친 기록은 그 칸의 앞뒤 값에 든 id 전부(여러 값 칸의 다른 값도 들어 넉넉히 가린다). 이
    객체 자신은 뺀다(보고 있는 객체다)."""
    changes = entry.changes or {}
    if changes.get("merged_from"):
        found = _ids_in(changes["merged_from"])
    elif entry.target_table != "objects":
        found = _ids_in(changes.get("src")) | _ids_in(changes.get("dst"))
    else:
        prop = changes.get("properties")
        found = (
            _ids_in(prop.get("before")) | _ids_in(prop.get("after"))
            if isinstance(prop, dict)
            else set()
        )
    return found - {own}


def _told(
    db: Session, viewer: User | None, row: ObjectInstance, rows: list[AuditEntry]
) -> dict[uuid.UUID, str]:
    """지우기 · 합치기가 남긴 기록의 까닭을 **보는 사람에 맞게** — 기록 id → 보일 까닭.

    새 기록은 까닭에 이름이 없고 표식(`lifecycle.BECAUSE`)에 id 가 있다 — 그 id 의 이름을
    붙이되 보는 사람이 못 보는 객체는 「(볼 수 없는 객체)」 로. 옛 기록은 까닭에 이름이 박혀
    있다 — 걸린 객체 중 하나라도 못 보면 이름 없는 까닭으로 바꾼다. 관계 기록의 끝 이름은
    `_hidden_ends` 가 가리는데 까닭은 그대로 나가, 남의 부서 객체 이름이 이력으로 샜다
    (2026-11-28 점검)."""
    markers: dict[uuid.UUID, dict[str, Any]] = {}
    old: dict[uuid.UUID, tuple[str, set[str]]] = {}
    named: set[str] = set()
    for entry in rows:
        marker = (entry.changes or {}).get(lifecycle.BECAUSE)
        if isinstance(marker, dict) and marker.get("object"):
            markers[entry.id] = marker
            named |= _ids_in(marker.get("object")) | _ids_in(marker.get("into"))
            continue
        plain = _old_lifecycle(entry)
        if plain is not None:
            involved = _old_involved(entry, str(row.id))
            old[entry.id] = (plain, involved)
            named |= involved
    if not named:
        return {}
    wanted = {uuid.UUID(one) for one in named}
    hidden = {str(one) for one in system.hidden_objects(db, viewer, wanted)}
    labels = {
        str(found_id): label
        for found_id, label in db.execute(
            select(ObjectInstance.id, ObjectInstance.label).where(
                ObjectInstance.id.in_(sorted(wanted))
            )
        )
    }

    def name(raw: Any) -> str | None:
        key = str(raw or "")
        if key in hidden:
            return system.HIDDEN_LABEL
        return labels.get(key)

    out: dict[uuid.UUID, str] = {}
    for entry_id, (plain, involved) in old.items():
        if involved & hidden:
            out[entry_id] = plain
    for entry_id, marker in markers.items():
        gone = name(marker.get("object"))
        if gone is None:
            # 그 객체가 영구 삭제됐다(ADR 0008) — 이름 없는 까닭 그대로.
            continue
        if marker.get("kind") == "detach":
            out[entry_id] = f"{gone} 을 삭제하면서 참조를 비움"
        elif marker.get("kind") == "merge" and (into := name(marker.get("into"))):
            # 동사는 용어집의 「병합」 — 옛 기록의 「… 에 합침」 은 `_old_lifecycle` 이
            # 알아본다.
            out[entry_id] = f"{gone} 을 {into} 에 병합"
    return out


#: 값은 그대로인 값 기록 — 그 시점의 값이 없고, 거꾸로 되짚을 때도 지나가기만 한다.
_NO_VALUE = frozenset({MENTION_DECIDE, "object.document"})

#: 키 변경 하나 — (때, 옛 키, 새 키).
Renamed = tuple[datetime, str, str]


@dataclass(frozen=True)
class Hop:
    """다른 타입에서 옮겨 온 한 단계(ADR 0094) — 그 원 타입에 있을 때 적힌 기록을 지금 키로
    읽는 법(`_hops`)."""

    at: datetime
    """옮긴 때 — 이보다 앞의 기록만 이 단계로 읽는다."""
    slugs: tuple[tuple[str, datetime | None, datetime | None], ...]
    """원 타입이 옮길 때까지 쓴 slug 와 그 동안(부터 · 까지, 모르면 None). 기록의 이름표
    (`<slug>:…`)는 **그때의** slug 로 적힌다 — 옮길 때의 slug 만 맞추던 때는 원 타입의 slug 를
    바꾸기 전 기록이 칸 대응을 타지 않아 원 타입의 키로 남았다(2026-12-19 점검)."""
    renames: tuple[Renamed, ...]
    """원 타입에서 옮기기 **전에** 바꾼 키(ADR 0093) — 최근 것이 앞. 칸 대응은 옮길 때의 키로
    적혀, 그보다 앞의 기록(옛 키)은 이것을 먼저 거쳐야 칸 대응에 맞는다. 안 거치던 때는 원
    타입에서 키를 바꾸기 전의 값이 옮긴 뒤 정의에 없는 옛 키로 보였고, 지금 키로 정하는 칸
    규칙(`viewlimits.masked_keys`)에도 안 걸려 허용 부서 밖 사람에게 열렸다(2026-12-19
    점검)."""
    keys: dict[str, str]
    """옮길 때의 원 키 → 지금 타입에 닿을 때의 키 — 앞 단계면 뒤 단계(와 그 사이 가운데 타입의
    키 변경)를 이어 붙인 것. 버린 칸은 싣지 않는다(원 키 그대로 읽는다)."""
    landed: datetime
    """지금 타입에 닿은 때 — 지금 타입의 키 변경은 이 뒤의 것만 이 기록에 적용한다."""

    def holds(self, at: datetime, label: str) -> bool:
        """그 기록(때 · 이름표)이 이 원 타입에 있을 때 — 옮기기 전에 — 적힌 것인가."""
        return at < self.at and any(
            label.startswith(f"{slug}:")
            and (since is None or at >= since)
            and (until is None or at <= until)
            for slug, since, until in self.slugs
        )


@dataclass(frozen=True)
class KeyReader:
    """기록에 적힌 키를 **지금 키로** 읽는 법 — 한 타입에 한 번 세운다(`key_reader`).

    값 기록은 고치지 않는다 — 키를 바꾸기 전(ADR 0093) · 다른 타입에서 옮겨 오기 전(ADR 0094)의
    기록은 그때의 키로 남는다. 객체 이력(`_Walk`)과 변경 이력의 가리기(`auditview`)가 이것
    하나로 읽는다: 가린 칸은 지금 키로 정하므로(`viewlimits.masked_keys`), 옛 키로 남은 기록을
    지금 키로 못 읽으면 그 값이 가려지지 않는다."""

    renames: tuple[Renamed, ...]
    """이 타입의 키 변경 — 최근 것이 앞."""
    hops: tuple[Hop, ...]
    """이 타입으로 옮겨 온 단계(`_hops`)."""

    def alias(self, at: datetime, label: str | None) -> dict[str, str]:
        """그 기록(때 · 이름표)에 적힌 키 → 지금 키. 그대로인 키는 싣지 않는다.

        옮기기 전 기록이면 그 원 타입에서 **처음 떠난** 단계로(그 객체는 그때 함께 떠났다) — 원
        타입에서 그 뒤에 바꾼 키 → 칸 대응 → 이 타입에 닿은 뒤에 바꾼 키 차례로 잇는다. 아니면
        이 타입에서 그 뒤에 바꾼 키로."""
        hop = min(
            (one for one in self.hops if one.holds(at, label or "")),
            key=lambda one: one.at,
            default=None,
        )
        if hop is None:
            return _composed(_chained(self.renames, at))
        return _composed(
            _chained(hop.renames, at), hop.keys, _chained(self.renames, hop.landed)
        )


def key_reader(db: Session, type_id: uuid.UUID) -> KeyReader:
    """이 타입의 객체 기록을 지금 키로 읽는 법(`KeyReader`) — 키 변경 · 옮기기 기록으로."""
    return KeyReader(renames=tuple(_renames(db, {type_id})), hops=tuple(_hops(db, type_id)))


def _chained(renames: Sequence[Renamed], at: datetime) -> dict[str, str]:
    """`at` **뒤에** 바꾼 키(최근 것이 앞) — 옛 키 → 그 뒤의 마지막 키. 최근 것부터 거꾸로
    이어 붙인다(a → b 뒤에 b → c 면 a 는 c)."""
    alias: dict[str, str] = {}
    for when, old, new in renames:
        if at >= when:
            break
        alias[old] = alias.get(new, new)
    return alias


def _composed(*maps: Mapping[str, str]) -> dict[str, str]:
    """키 대응 여럿을 앞에서부터 차례로 거친 하나 — 그대로인 키는 싣지 않는다."""
    out: dict[str, str] = {}
    for key in {key for one in maps for key in one}:
        found = key
        for one in maps:
            found = one.get(found, found)
        if found != key:
            out[key] = found
    return out


@dataclass
class _Walk:
    """지금 값에서 **거꾸로** — 값 기록을 하나 지날 때마다 그 기록의 앞 값이 된다.

    기록은 그때의 키로 적혀 있다 — 키를 바꾸기 전(ADR 0093) · 다른 타입에서 옮겨 오기 전(ADR
    0094, 원 타입에서 키 · slug 를 바꾸기 전까지)의 기록을 지금 키로 읽는다(`KeyReader`)."""

    running: dict[str, Any]
    keys: KeyReader

    def changes_of(
        self, at: datetime, target_label: str | None, raw: dict[str, Any] | None
    ) -> dict[str, Any]:
        """그 기록의 `changes` 를 지금 키로."""
        changes = raw or {}
        alias = self.keys.alias(at, target_label)
        return _translated(changes, alias) if alias else changes

    def back(self, changes: dict[str, Any]) -> Snapshot:
        """그 기록 **직후**의 값 — 그리고 그 기록의 앞으로 간다."""
        running = self.running
        snapshot = Snapshot(
            key=running["key"],
            label=running["label"],
            status=running["status"],
            properties=dict(running["properties"]),
            description=running["description"] or "",
            valid_from_year=running["valid_from_year"],
            valid_to_year=running["valid_to_year"],
        )
        for name in STATE_FIELDS:
            change = changes.get(name)
            if isinstance(change, dict) and "before" in change:
                running[name] = (
                    _properties_before(running["properties"], change)
                    if name == "properties"
                    else change["before"]
                )
        return snapshot


def _newer_values(
    db: Session, row: ObjectInstance, after_seq: int
) -> Sequence[tuple[datetime, str, str, dict[str, Any]]]:
    """`after_seq` 보다 뒤의 **값 기록**(최근 것이 앞) — 지금 값에서 그 자리까지 되짚는 데 쓸
    칸만(`created_at` · `target_label` · `action` · `changes`). 관계 기록은 값을 안 바꿔 읽지
    않는다 — 관계가 수만 건인 객체의 뒤쪽 쪽에서도 이것은 값 기록 수만큼이다."""
    found = db.execute(
        select(
            AuditEntry.created_at,
            AuditEntry.target_label,
            AuditEntry.action,
            AuditEntry.changes,
        )
        .where(_where(row, "object"), AuditEntry.seq > after_seq)
        .order_by(AuditEntry.seq.desc())
    )
    return [(at, label, action, changes) for at, label, action, changes in found]


def history_of(
    db: Session, row: ObjectInstance, *, viewer: User | None = None, kind: str = "all"
) -> list[Entry]:
    """이력 **전부** — 최근 것이 앞. 값 기록마다 그 시점의 값을 붙인다. `viewer` 를 주면 관계
    기록의 저쪽 끝이 그 사람이 못 보는 객체일 때 이름을 가린다.

    상한이 없다 — 화면 · API 는 쪽으로 읽는다(`history_page`). 이것은 값 기록만 읽는 칸마다의
    근거(`kind="object"`, `field_evidence`)가 쓴다."""
    return _build(db, row, viewer, _entries(db, row, kind))


@dataclass
class HistoryPage:
    """이력의 한 쪽(`history_page`)."""

    entries: list[Entry]
    """최근 것이 앞 — `limit` 건까지."""
    total: int
    """그 갈래(`kind`)의 기록 수 — 쪽과 상관없이 전부."""
    counts: dict[str, int]
    """갈래마다 기록 수 — `object`(값 기록) · `relation`(관계 기록)."""
    next_before: uuid.UUID | None
    """더 오래된 기록이 있으면 다음 쪽의 `before`(이 쪽의 맨 끝 기록), 없으면 None."""


def history_page(
    db: Session,
    row: ObjectInstance,
    *,
    viewer: User | None = None,
    limit: int,
    before: uuid.UUID | None = None,
    kind: str = "all",
) -> HistoryPage:
    """이력의 **한 쪽** — 최근 것부터 `limit` 건, `before` 를 주면 그 기록보다 오래된 것부터.

    많이 이어진 객체(여러 조립품에 드는 공통 부품 · 공급사)는 관계 기록이 수만 건이다 — 전에는
    이력을 열 때마다 그 전부를 읽고 줄마다 그 시점의 값과 이름 가리기를 셈해 한 응답에
    실었다(2026-12-19 점검). 이제 고르는 것은 그 쪽의 기록뿐이고, 그 시점의 값은 지금 값에서
    **그 쪽까지만** 거꾸로 되짚는다(그 사이의 값 기록만 가볍게 읽는다, `_newer_values`).
    `kind` 로 값 기록 · 관계 기록을 따로 넘긴다 — 관계 기록에 묻힌 값 기록을 찾으러 수만 줄을
    넘기지 않게. 수(`total` · `counts`)는 쪽마다 센다."""
    cut: int | None = None
    if before is not None:
        cut = db.scalar(select(AuditEntry.seq).where(AuditEntry.id == before, _where(row)))
        if cut is None:
            raise NotFound(
                code("OBJECTS", 61),
                "그 기록을 찾을 수 없습니다 — `before` 는 이 객체 이력의 기록 id(앞 쪽의 "
                "`next_before`)입니다.",
            )
    picked = select(AuditEntry.seq).where(_where(row, kind))
    if cut is not None:
        picked = picked.where(AuditEntry.seq < cut)
    # `OFFSET 0` — 맞는 기록을 먼저 찾고(객체 id · 양 끝 색인, 마이그레이션 0013) 그 안에서
    # 최근 것을 자른다. 감싸지 않으면 플래너가 seq 색인을 거꾸로 훑으며 맞는 줄을 찾을 수
    # 있고, 기록이 오래전에만 있는 객체면 그 뒤에 쌓인 감사 기록 전부를 지난다.
    found = picked.offset(0).subquery()
    seqs = list(db.scalars(select(found.c.seq).order_by(found.c.seq.desc()).limit(limit + 1)))
    more = len(seqs) > limit
    seqs = seqs[:limit]
    rows = (
        list(
            db.scalars(
                select(AuditEntry)
                .where(AuditEntry.seq.in_(seqs))
                .order_by(AuditEntry.seq.asc())
            )
        )
        if seqs
        else []
    )
    newer: Sequence[tuple[datetime, str, str, dict[str, Any]]] = ()
    if any(one.target_table == "objects" and one.action not in _NO_VALUE for one in rows):
        newer = _newer_values(db, row, seqs[0])
    entries = _build(db, row, viewer, rows, newer)
    counts = {
        name: int(
            db.scalar(select(func.count()).select_from(AuditEntry).where(_where(row, name)))
            or 0
        )
        for name in ("object", "relation")
    }
    return HistoryPage(
        entries=entries,
        total=sum(counts.values()) if kind == "all" else counts[kind],
        counts=counts,
        next_before=entries[-1].id if more and entries else None,
    )


def _build(
    db: Session,
    row: ObjectInstance,
    viewer: User | None,
    rows: list[AuditEntry],
    newer: Sequence[tuple[datetime, str, str, dict[str, Any]]] = (),
) -> list[Entry]:
    """`rows`(오래된 것부터)를 이력 줄로 — 최근 것이 앞. `newer` 는 `rows` 보다 뒤의 값
    기록(`_newer_values`)이다 — 지금 값에서 `rows` 의 맨 뒤 기록까지 거꾸로 되짚는 데만
    쓴다."""
    # 보는 사람에게 가려진 칸(열람 제한, ADR 0112) — 바뀐 칸 · 그 시점의 값(`_masked`)과 묶음
    # 정보(`_batch_of`), 근거의 인용(`_guarded_evidence`)에서 뺀다.
    masked = viewlimits.limits_of(viewer).masked_keys(row.type_id)
    # 거꾸로 — 지금 값에서 출발해 각 기록의 before 를 대며 앞으로 간다.
    walk = _Walk(audit_state(row), key_reader(db, row.type_id))
    for at, label, action, raw in newer:
        changes = walk.changes_of(at, label, raw)
        if action not in _NO_VALUE:
            walk.back(changes)
    workspaces = _workspace_names(db, rows)
    hidden = _hidden_ends(db, viewer, rows)
    told = _told(db, viewer, row, rows)
    runs = _runs_of(db, row, rows)
    out: list[Entry] = []
    for entry in reversed(rows):
        is_object = entry.target_table == "objects"
        changes = walk.changes_of(entry.created_at, entry.target_label, entry.changes)
        snapshot: Snapshot | None = None
        if entry.action == MENTION_DECIDE:
            # 문서 속 이름의 판단 — 값은 그대로라 그 시점의 값을 붙이지 않는다.
            out.append(
                Entry(
                    id=entry.id,
                    at=entry.created_at,
                    actor_label=entry.actor_label,
                    action=entry.action,
                    reason=_mention_reason(changes, hidden),
                    kind="object",
                )
            )
            continue
        if entry.action == "object.document":
            # 문서의 판 — 속성 값은 그대로라 그 시점의 값을 붙이지 않는다(눌러도 열 것이 없다).
            out.append(
                Entry(
                    id=entry.id,
                    at=entry.created_at,
                    actor_label=entry.actor_label,
                    action=entry.action,
                    reason=told.get(entry.id, entry.reason),
                    kind="object",
                    document={
                        name: changes.get(name)
                        for name in ("key", "revision", "chars", "via", "note")
                    },
                    run=runs.get(str(changes.get("_run") or "")),
                )
            )
            continue
        if is_object:
            snapshot = walk.back(changes)
        relation = None
        if not is_object:
            outgoing = changes.get("src") == str(row.id)
            other_id = changes.get("dst") if outgoing else changes.get("src")
            unseen = str(other_id) in hidden
            relation = {
                "relation": changes.get("relation"),
                "outgoing": outgoing,
                "other_id": other_id,
                "other_label": system.HIDDEN_LABEL
                if unseen
                else (changes.get("dst_label") if outgoing else changes.get("src_label"))
                or "",
                # 유효 기간(ADR 0039) — 기간을 달리한 같은 선이 여럿일 때 어느 선인지. 고친
                # 기록이면 무엇이 바뀌었나(속성 · 근거 · 기간의 앞뒤) — 못 보는 끝과 맺은
                # 관계면 싣지 않는다(`guard_relation`).
                "valid_from": changes.get("valid_from"),
                "valid_to": changes.get("valid_to"),
                "changed": guard_relation(changes, end_hidden=unseen).get("changed") or {},
            }
        out.append(
            Entry(
                id=entry.id,
                at=entry.created_at,
                actor_label=entry.actor_label,
                action=entry.action,
                reason=told.get(entry.id, entry.reason),
                kind="object" if is_object else "relation",
                changes=_split_properties(changes, workspaces) if is_object else {},
                relation=relation,
                snapshot=snapshot,
                batch=_batch_of(changes, masked) if is_object else None,
                run=runs.get(str(changes.get("_run") or "")),
                evidence=evidence_of(changes),
            )
        )
    return _masked(_guarded_evidence(out, masked, hidden), masked)


def guard_evidence(
    evidence: dict[str, Any] | None,
    *,
    end_hidden: bool = False,
    only_masked: bool = False,
    touched: bool = False,
    held: bool = False,
) -> dict[str, Any] | None:
    """기록 한 줄의 근거(ADR 0110)를 보는 사람에 맞게 — 남길 근거, 싣지 않으면 None.

    **판정은 여기 한 벌이다** — 객체 이력(`_guarded_evidence`)과 변경 이력(`auditview`)이
    각자의 재료로 넷을 세어 이것을 부른다. 두 벌이던 때는 변경 이력이 「그 시점의 값」 규칙과
    관계 기록의 근거를 몰라, 객체 이력에서 가린 인용 · 가려진 상대의 근거가 같은 기록의 변경
    이력으로 나갔다(2026-12-19 검토).

    인용(`quote`)은 값을 뽑은 원문 문장이라 그 줄이 실어 온 값을 그대로 담는다. 바뀐 칸 · 그
    시점의 값에서 가린 칸을 빼도 인용이 남아 「단가 12,300원」 이 근거 줄로 샜고, 같은 줄의
    보이는 칸 근거(`/evidence`)에도 실렸다(2026-12-19 점검).

    - `end_hidden` — 관계 기록의 끝을 못 본다: 싣지 않는다. 그 끝과 맺은 일의 근거라 인용 ·
      파일 이름이 가린 이름을 담는다.
    - `only_masked` — 가린 칸만 바꾼 값 기록이다: 싣지 않는다. 그 근거는 가린 값의 자리다.
    - `touched` · `held` — 가린 칸을 바꿨거나 **그 기록 시점의 값에 가린 칸이 있다**: 인용만
      뺀다(파일 · 시트 · 행 · 쪽은 남는다). 그 시점에 값이 있었으면 다른 칸만 바뀐 줄도 같은
      값을 다시 실어 왔을 수 있다 — 「그대로」 인 칸은 기록의 바뀐 칸에 없다."""
    if not evidence:
        return evidence
    if end_hidden or only_masked:
        return None
    if touched or held:
        return {key: value for key, value in evidence.items() if key != "quote"}
    return evidence


#: 관계 기록이 실은 그 관계의 근거 메모 · 값 — 고친 기록의 앞뒤(`changed`: 속성 · 근거 메모 ·
#: 기간)와 관계 제안의 근거 메모(`evidence_note`).
RELATION_DETAILS = frozenset({"changed", "evidence_note"})


def guard_relation(changes: dict[str, Any], *, end_hidden: bool) -> dict[str, Any]:
    """관계 기록 한 줄을 보는 사람에 맞게 — 끝을 못 보면 그 관계의 근거(`guard_evidence`)와
    근거 메모 · 값(`RELATION_DETAILS`)을 뺀 새 기록, 아니면 그대로. 객체 이력과 변경
    이력(`auditview`)이 같이 부른다.

    상세의 「관련 객체」 는 못 보는 끝과 맺은 관계를 줄째 싣지 않는다. 이력 · 변경 이력은 그
    관계를 「(볼 수 없는 객체)」 로 남기되 근거 메모와 속성의 앞뒤까지 실어, 가린 상대의 이름 ·
    값이 그리로 나갔다(2026-12-19 검토). 근거를 빼는 것과 같은 까닭이다 — 그 끝과 맺은 일의
    기록이다. 누가 언제 맺고 고쳤는지는 남는다."""
    if not end_hidden:
        return changes
    out = {key: value for key, value in changes.items() if key not in RELATION_DETAILS}
    if guard_evidence(evidence_of(out), end_hidden=True) is None:
        out.pop("_evidence", None)
    return out


def _guarded_evidence(
    entries: list[Entry], masked: frozenset[str], hidden: set[str]
) -> list[Entry]:
    """이력 줄의 근거를 보는 사람에 맞게(`guard_evidence`) — **가리기(`_masked`) 전에** 부른다
    (가리기 전의 바뀐 칸 · 그 시점의 값으로 정한다). `hidden` 은 그 사람이 못 보는 관계
    끝(`_hidden_ends`)."""
    for entry in entries:
        if not entry.evidence:
            continue
        if entry.relation is not None:
            entry.evidence = guard_evidence(
                entry.evidence, end_hidden=str(entry.relation.get("other_id")) in hidden
            )
            continue
        if not masked:
            continue
        touched = {
            name.removeprefix("properties.")
            for name in entry.changes
            if name.startswith("properties.")
        } & masked
        entry.evidence = guard_evidence(
            entry.evidence,
            only_masked=bool(entry.changes) and len(touched) == len(entry.changes),
            touched=bool(touched),
            held=bool(masked & set(entry.snapshot.properties if entry.snapshot else ())),
        )
    return entries


def _masked(entries: list[Entry], hidden: frozenset[str]) -> list[Entry]:
    """보는 사람에게 가려진 칸(열람 제한, ADR 0112)을 이력에서 뺀다 — 바뀐 칸에서도, 그 시점의
    값(스냅샷)에서도. 그 칸만 바뀐 기록은 「고침」 만 남는다(누가 언제 고쳤는지는 보인다)."""
    if not hidden:
        return entries
    names = {f"properties.{one}" for one in hidden}
    for entry in entries:
        if entry.changes:
            entry.changes = {k: v for k, v in entry.changes.items() if k not in names}
        if entry.snapshot is not None:
            entry.snapshot.properties = {
                k: v for k, v in (entry.snapshot.properties or {}).items() if k not in hidden
            }
    return entries


def evidence_of(changes: dict[str, Any]) -> dict[str, Any] | None:
    """기록에 실린 근거(`_evidence`, ADR 0110) — 모양이 틀렸으면 없는 것으로."""
    found = changes.get("_evidence")
    return dict(found) if isinstance(found, dict) and found else None


def _runs_of(
    db: Session, row: ObjectInstance, rows: list[AuditEntry]
) -> dict[str, dict[str, Any]]:
    """기록에 찍힌 묶음 판(`_run`, `bundles/journal.start`)과 그 원천 — 판 id → 이력에 실을 것.

    원천이 객체 하나의 출처를 보는 주소의 틀(`origin.trace`)을 줬으면 `{type}` · `{key}` 를 이
    객체로 채워 둔다 — 이력의 한 줄이 원천의 추적으로 바로 간다. 30일 뒤 지워지는 것은 판의
    되돌릴 줄뿐이고(`jobs/files.purge_old_undo_journals`) 판 · 원천은 남는다."""
    from app.modules.bundles.models import BundleRun
    from app.modules.ontology.models import ObjectType

    wanted: set[uuid.UUID] = set()
    for entry in rows:
        raw = (entry.changes or {}).get("_run")
        with contextlib.suppress(ValueError, TypeError):
            wanted.add(uuid.UUID(str(raw)))
    if not wanted:
        return {}
    type_slug = db.scalar(select(ObjectType.slug).where(ObjectType.id == row.type_id)) or ""
    out: dict[str, dict[str, Any]] = {}
    for run in db.scalars(select(BundleRun).where(BundleRun.id.in_(wanted))):
        origin = dict(run.origin or {})
        template = str(origin.get("trace") or "")
        trace_url = None
        if template and row.key:
            trace_url = template.replace("{type}", quote(type_slug, safe="")).replace(
                "{key}", quote(row.key, safe="")
            )
        out[str(run.id)] = {
            "id": run.id,
            "at": run.at,
            "source": run.source,
            "label": run.label,
            "origin": origin,
            "trace_url": trace_url,
        }
    return out


def _renames(db: Session, type_ids: Collection[uuid.UUID]) -> list[Renamed]:
    """그 타입(들)의 속성 키 변경(`ontology.property.rename`) — 최근 것이 앞."""
    if not type_ids:
        return []
    rows = db.execute(
        select(AuditEntry.created_at, AuditEntry.changes)
        .where(
            AuditEntry.action == "ontology.property.rename",
            AuditEntry.target_table == "object_types",
            AuditEntry.target_id.in_(sorted(type_ids)),
        )
        .order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc())
    )
    return [
        (at, str(changes["from"]), str(changes["to"]))
        for at, changes in rows
        if isinstance(changes, dict) and changes.get("from") and changes.get("to")
    ]


#: 옮겨 온 길을 거슬러 볼 단계 — A → B → C … 의 끝에서 앞으로.
MOVE_HOPS = 6


@dataclass(frozen=True)
class _Moved:
    """옮기기 기록 하나(`ontology.type.move`)."""

    at: datetime
    seq: int
    """그 기록의 차례(`AuditEntry.seq`) — 옮기기 전에 지운 타입을 원 타입 후보에서 뺀다."""
    origin: str
    """그때의 원 타입 slug."""
    origin_id: uuid.UUID | None
    """원 타입의 id(`from_id`) — 그 전 판의 기록에는 없다(그때는 slug 로 찾는다)."""
    target_id: uuid.UUID | None
    keys: dict[str, str]
    """원 키 → 대상 키 — 버린 칸은 싣지 않는다(원 키 그대로 읽는다)."""


def _hops(db: Session, type_id: uuid.UUID) -> list[Hop]:
    """이 타입으로 옮겨 온 단계(`ontology.type.move`) — 단계마다 그 원 타입의 기록을 지금 키로
    읽는 법(`Hop`).

    **거슬러 끝까지** — A → B 로 옮긴 뒤 B → C 로 또 옮기면 C 의 객체에 「A:…」 로 적힌 기록이
    있다. 전에는 한 단계(B → C)만 봐 그 기록을 A 의 키로 읽었다. 앞 단계의 칸 대응을 뒤 단계와
    이어 붙인다(A 의 키 → B 의 키 → C 의 키) — 그 사이에 B 에서 바꾼 키도 함께.

    **원 타입에서 옮기기 전에 바꾼 키 · slug 까지** — 칸 대응은 옮길 때의 키로, 옮기기 기록은
    옮길 때의 slug 로 적힌다. 그보다 앞의 기록은 옛 키 · 옛 slug 의 이름표로 남아 있어, 원
    타입의 키 변경 · slug 변경 기록으로 잇는다 — 원 타입은 id(`from_id`)로, 그 전 판의 옮기기
    기록이면 그 slug 를 쓴 타입으로 찾는다(2026-12-19 점검)."""

    def into(where: Any) -> list[_Moved]:
        found: list[_Moved] = []
        for at, seq, target_id, changes in db.execute(
            select(
                AuditEntry.created_at, AuditEntry.seq, AuditEntry.target_id, AuditEntry.changes
            ).where(
                AuditEntry.action == "ontology.type.move",
                AuditEntry.target_table == "object_types",
                where,
            )
        ):
            if not isinstance(changes, dict) or not changes.get("from"):
                continue
            origin_id: uuid.UUID | None = None
            with contextlib.suppress(ValueError, TypeError):
                origin_id = uuid.UUID(str(changes.get("from_id")))
            keys = {
                str(src): str(dst)
                for src, dst in (changes.get("keys") or {}).items()
                if isinstance(dst, str)
            }
            found.append(
                _Moved(at, int(seq), str(changes["from"]), origin_id, target_id, keys)
            )
        return found

    names: dict[str, set[uuid.UUID]] = {}

    def named(slug: str) -> set[uuid.UUID]:
        """그 slug 를 지금 쓰거나 한때 썼던 타입의 id — slug 변경 기록
        (`ontology.type.rename`)의 앞 · 뒤 이름으로. 옮기기 기록의 원 타입은 그때의 slug 로만
        적혀 있어, 가운데 타입의 slug 를 바꾼 뒤에는 앞 단계의 「… → <옛 slug>」 와 글자로
        이어지지 않았다(2026-11-27 점검)."""
        if slug not in names:
            ids = set(db.scalars(select(ObjectType.id).where(ObjectType.slug == slug)))
            ids |= {
                found
                for found in db.scalars(
                    select(AuditEntry.target_id).where(
                        AuditEntry.action == "ontology.type.rename",
                        or_(
                            AuditEntry.changes["from"].astext == slug,
                            AuditEntry.changes["to"].astext == slug,
                        ),
                    )
                )
                if found is not None
            }
            names[slug] = ids
        return names[slug]

    renamed_keys: dict[frozenset[uuid.UUID], list[Renamed]] = {}

    def keys_before(ids: frozenset[uuid.UUID], until: datetime) -> tuple[Renamed, ...]:
        """그 타입(들)에서 `until` 전에 바꾼 키 — 최근 것이 앞."""
        if ids not in renamed_keys:
            renamed_keys[ids] = _renames(db, ids)
        return tuple(one for one in renamed_keys[ids] if one[0] < until)

    renamed_slugs: dict[uuid.UUID, list[tuple[datetime, str]]] = {}

    def slug_renames(one: uuid.UUID) -> list[tuple[datetime, str]]:
        """그 타입의 slug 변경 — (때, 옛 slug), 차례대로."""
        if one not in renamed_slugs:
            renamed_slugs[one] = [
                (at, str(old))
                for at, old in db.execute(
                    select(AuditEntry.created_at, AuditEntry.changes["from"].astext)
                    .where(
                        AuditEntry.action == "ontology.type.rename",
                        AuditEntry.target_id == one,
                    )
                    .order_by(AuditEntry.created_at, AuditEntry.seq)
                )
                if old
            ]
        return renamed_slugs[one]

    def slugs_before(
        ids: frozenset[uuid.UUID], origin: str, until: datetime
    ) -> tuple[tuple[str, datetime | None, datetime | None], ...]:
        """그 타입(들)이 `until`(옮긴 때)까지 쓴 slug 와 그 동안 — 옮길 때의 slug(`origin`)는
        마지막으로 바꾼 때부터."""
        spans: list[tuple[str, datetime | None, datetime | None]] = []
        for one in sorted(ids):
            since: datetime | None = None
            for at, old in slug_renames(one):
                if at >= until:
                    break
                spans.append((old, floor(old, one, since, at), at))
                since = at
            spans.append((origin, floor(origin, one, since, until), None))
        return tuple(dict.fromkeys(spans)) or ((origin, None, None),)

    released: dict[str, list[tuple[datetime, uuid.UUID]]] = {}

    def floor(
        slug: str, one: uuid.UUID, since: datetime | None, before: datetime
    ) -> datetime | None:
        if slug not in released:
            released[slug] = [
                (at, who)
                for at, who in db.execute(
                    select(AuditEntry.created_at, AuditEntry.target_id).where(
                        or_(
                            and_(
                                AuditEntry.action == "ontology.type.rename",
                                AuditEntry.changes["from"].astext == slug,
                            ),
                            and_(
                                AuditEntry.action == "ontology.type.delete",
                                AuditEntry.target_label == slug,
                            ),
                        )
                    )
                )
                if who is not None
            ]
        others = [at for at, who in released[slug] if who != one and at < before]
        return max([x for x in (since, *others) if x is not None], default=None)

    def state(one: uuid.UUID) -> tuple[str | None, int | None]:
        """그 타입의 지금 slug 와 지운 차례 — 있는 타입이면 (slug, None), 지운 타입이면 지울
        때의 slug(삭제 기록의 이름표)와 그 기록의 차례. 타입 id 는 다시 쓰이지 않는다(지운
        타입은 되살리지 않고, 스냅샷 복원도 새 id 로 만든다)."""
        slug = db.scalar(select(ObjectType.slug).where(ObjectType.id == one))
        if slug is not None:
            return slug, None
        found = db.execute(
            select(AuditEntry.target_label, AuditEntry.seq)
            .where(AuditEntry.action == "ontology.type.delete", AuditEntry.target_id == one)
            .order_by(AuditEntry.seq.desc())
            .limit(1)
        ).first()
        return (None, None) if found is None else (found[0], int(found[1]))

    def origins(moved: _Moved) -> frozenset[uuid.UUID]:
        """그 옮기기의 원 타입 — 기록의 id(`from_id`)로. 그 전 판의 기록이면 옮길 때 그 slug 를
        쥐었던 타입으로 찾는다: 그 slug 를 지금 쓰거나 한때 썼던 타입(`named`)과 그 slug 로
        지운 타입 가운데. 옮긴 뒤 빈 원 타입을 지우는 것이 정리의 길이라(ADR 0094) 지운 타입을
        빼면 지금 설치의 옮기기(모두 `from_id` 가 없다)에서 원 타입의 키 변경을 못 찾는다.

        그 타입의 키 변경이 섞이지 않게 둘을 뺀다 — 옮길 때 다른 slug 였던 타입, 그리고
        **옮기기 전에 지운 타입**(옮길 때 없었다 — `move.Trail._spans` 가 지운 타입의 동안을
        지운 차례에서 끊는 것과 같다). 지운 타입을 그 slug 로만 넣던 때는 같은 slug 를 먼저
        쓰다 지운 타입의 키 변경이 원 타입의 기록에 걸려, 그 값이 정의에 없는 키로 읽히고
        대상의 「칸」 규칙을 비켜 갔다(2026-12-19 검토). 차례는 기록의 `seq` 로 견준다."""
        if moved.origin_id is not None:
            return frozenset({moved.origin_id})
        gone = {
            found
            for found in db.scalars(
                select(AuditEntry.target_id).where(
                    AuditEntry.action == "ontology.type.delete",
                    AuditEntry.target_label == moved.origin,
                )
            )
            if found is not None
        }
        held: set[uuid.UUID] = set()
        for one in (named(moved.origin) | gone) - {moved.target_id}:
            slug, dropped = state(one)
            if dropped is not None and dropped < moved.seq:
                continue
            later = [old for at, old in slug_renames(one) if at > moved.at]
            then = later[0] if later else slug
            if then is None or then == moved.origin:
                held.add(one)
        return frozenset(held)

    out: list[Hop] = []
    # (그 단계, 원 키 → 지금 키, 지금 타입에 닿은 때) — 여기서 앞 단계를 찾는다.
    frontier = [(one, one.keys, one.at) for one in into(AuditEntry.target_id == type_id)]
    seen: set[str] = set()
    for _hop in range(MOVE_HOPS):
        if not frontier:
            break
        following: list[tuple[_Moved, dict[str, str], datetime]] = []
        for moved, after, landed in frontier:
            origin_ids = origins(moved)
            out.append(
                Hop(
                    at=moved.at,
                    slugs=slugs_before(origin_ids, moved.origin, moved.at),
                    renames=keys_before(origin_ids, moved.at),
                    keys=after,
                    landed=landed,
                )
            )
            if moved.origin in seen:
                continue
            seen.add(moved.origin)
            ids = named(moved.origin)
            by_label = AuditEntry.target_label.endswith(f" → {moved.origin}", autoescape=True)
            for earlier in into(
                or_(by_label, AuditEntry.target_id.in_(ids)) if ids else by_label
            ):
                if earlier.at >= moved.at:
                    continue
                # 가운데 타입(앞 단계의 대상)에서 두 옮기기 사이에 바꾼 키.
                between = (
                    _chained(keys_before(frozenset({earlier.target_id}), moved.at), earlier.at)
                    if earlier.target_id is not None
                    else {}
                )
                following.append((earlier, _composed(earlier.keys, between, after), landed))
        frontier = following
    return out


def _translated(changes: dict[str, Any], alias: dict[str, str]) -> dict[str, Any]:
    """속성 기록의 옛 키를 지금 키로 — `before` · `after` 의 칸과 `keys` 목록, 그리고 묶음
    표식(`_batch`)의 칸. 묶음의 칸은 지금 키로 읽어야 지금 키에 걸린 칸 규칙이 그 묶음을 가린다
    (`_batch_of`)."""
    out = changes
    batch = changes.get("_batch")
    if isinstance(batch, dict):
        field_name = str(batch.get("field") or "")
        held = field_name.removeprefix("properties.")
        if held != field_name and held in alias:
            out = {**changes, "_batch": {**batch, "field": f"properties.{alias[held]}"}}
    prop = changes.get("properties")
    if not isinstance(prop, dict):
        return out
    moved: dict[str, Any] = dict(prop)
    for side in ("before", "after"):
        values = prop.get(side)
        if isinstance(values, dict):
            moved[side] = {alias.get(key, key): value for key, value in values.items()}
    if isinstance(prop.get("keys"), list):
        moved["keys"] = [alias.get(key, key) for key in prop["keys"]]
    return {**out, "properties": moved}


def _properties_before(now: dict[str, Any], change: dict[str, Any]) -> dict[str, Any]:
    """속성 기록 하나 앞의 값. 보통은 기록이 속성 전체를 담는다. **바뀐 칸만** 담은 기록
    (`keys` — 종류 변경 · 병합, `rewrite.changed_property`)은 그 칸만 되짚고 나머지는 지금 값
    그대로다."""
    keys = change.get("keys")
    if not isinstance(keys, list):
        return dict(change["before"] or {})
    before = change["before"] or {}
    out = dict(now)
    for key in keys:
        if key in before:
            out[key] = before[key]
        else:
            out.pop(key, None)
    return out


def _batch_of(
    changes: dict[str, Any], masked: frozenset[str] = frozenset()
) -> dict[str, Any] | None:
    """일괄 수정 묶음 — `masked`(보는 사람에게 가려진 칸, ADR 0112)의 묶음이면 없다. 묶음
    번호는 그 칸을 한 번에 되돌리는 입구이고 칸 이름은 그 기록이 무엇을 바꿨는지 연다 — 바뀐
    칸에서 그 칸을 빼도 묶음이 남아 있던 때는 그 칸을 못 보는 관리자에게 「복원」 단추가
    섰다(2026-12-19 점검)."""
    meta = changes.get("_batch")
    if not isinstance(meta, dict) or not meta.get("id"):
        return None
    field_name = str(meta.get("field") or "")
    if field_name.startswith("properties.") and field_name.split(".", 1)[1] in masked:
        return None
    return {
        "id": meta["id"],
        "field_label": str(meta.get("field_label") or meta.get("field") or ""),
        "size": int(meta.get("size") or 0),
    }


def snapshot_at(
    db: Session, row: ObjectInstance, entry_id: uuid.UUID
) -> tuple[Entry, Snapshot]:
    """그 기록 직후의 값 — 지금 값에서 **그 기록까지만** 거꾸로 되짚는다(그 뒤의 값 기록만
    읽는다). 전에는 이력 전부(관계 기록까지)를 읽고 그중에서 찾았다."""
    found = db.scalar(select(AuditEntry).where(AuditEntry.id == entry_id, _where(row)))
    if found is None:
        raise NotFound(code("OBJECTS", 61), "그 기록을 찾을 수 없습니다.")
    if found.action == "object.document":
        raise Conflict(code("OBJECTS", 60), "문서는 그 문서의 「판 이력」 에서 복원합니다.")
    if found.action == MENTION_DECIDE:
        raise Conflict(
            code("OBJECTS", 60),
            "문서 속 이름의 판단은 값을 바꾸지 않아 되돌릴 값이 없습니다.",
        )
    if found.target_table != "objects":
        raise Conflict(code("OBJECTS", 60), "관계 기록에는 되돌릴 값이 없습니다.")
    entry = _build(db, row, None, [found], _newer_values(db, row, found.seq))[0]
    assert entry.snapshot is not None  # 값 기록이면 늘 있다(`_build`)
    return entry, entry.snapshot


#: 저장값의 파이썬 모양 — 종류마다. 그때 값이 지금 종류의 모양이 아니면 종류가 바뀐 것이다.
_SHAPE_OF: dict[str, tuple[type, ...]] = {
    "number": (int, float),
    "bool": (bool,),
}


def _kind_changed(definition: PropertyDef, raw: Any) -> bool:
    """그때 값이 **지금 종류의 모양이 아닌가** — 그러면 그 사이 종류가 변경된 것이다
    (ADR 0007)."""
    items = raw if isinstance(raw, list) else [raw]
    if definition.data_type == "object_ref":
        # 참조 칸에 id 가 아닌 글자 — 그 사이 글 → 참조로 바뀌었다(ADR 0009).
        return any(item is not None and not _is_id(item) for item in items)
    wanted = _SHAPE_OF.get(definition.data_type, (str,))
    for item in items:
        if item is None:
            continue
        if isinstance(item, bool) and bool not in wanted:
            return True
        if not isinstance(item, wanted):
            return True
    return False


def _is_id(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _then_converted(
    definition: PropertyDef,
    raw: Any,
    values: dict[str, Any],
    linker: retype.RefLinker,
    *,
    from_ref: bool = False,
) -> None:
    """그때 값 하나를 지금 종류로 — `values` 를 고친다. 안 되면 OBJECTS-95."""
    result = conversion.convert_stored(definition, raw, linker=linker, from_ref=from_ref)
    if result.failures:
        raise AppError(
            code("OBJECTS", 95),
            f"{definition.label}: 그때 값 {raw!r} 은(는) 지금 종류"
            f"로 변환할 수 없습니다 — {result.failures[0][1]}",
            status=422,
        ) from None
    if result.remove:
        values.pop(definition.key, None)
    else:
        values[definition.key] = result.value


def _then_values(
    db: Session,
    defs: list[PropertyDef],
    values: dict[str, Any],
    *,
    from_ref: set[str] | None = None,
) -> dict[str, Any]:
    """그때 값을 **지금 정의로** 검사한다. 그 사이 종류가 변경됐으면(글 → 숫자) 종류 변경과
    같은 규칙으로 변환해 넣는다 — 안 그러면 종류를 바꾼 뒤로는 그 전 이력으로 되돌릴 수 없다.

    글 → 참조로 바뀐 칸은 그때 글자를 이름 풀이로, 참조 → 글로 바뀐 칸(`from_ref` — 그때 값은
    상대의 id 라 글로도 검사를 통과한다)은 상대의 식별자로 바꾼다(ADR 0009).

    변환할 수 없으면 그렇다고 말한다(OBJECTS-95). 종류가 그대로인데 안 맞는 것(고를 값에서 빠진
    값 등)은 예전처럼 저장할 때의 오류를 그대로 낸다.
    """
    linker = retype.RefLinker(db)
    values = dict(values)
    for definition in defs:
        if (
            definition.key in (from_ref or set())
            and definition.data_type in conversion.LINKABLE
            and definition.key in values
        ):
            _then_converted(definition, values[definition.key], values, linker, from_ref=True)
    try:
        return validate_properties(defs, values)
    except InvalidValue as original:
        converted = dict(values)
        for definition in defs:
            if definition.key not in values or not _kind_changed(
                definition, values[definition.key]
            ):
                continue
            _then_converted(definition, values[definition.key], converted, linker)
        if converted == values:
            raise original from None
        return validate_properties(defs, converted)


def _retyped_from_ref(db: Session, object_type: ObjectType, entry_id: uuid.UUID) -> set[str]:
    """그 기록 **뒤에** 참조 → 다른 종류로 바뀐 이 타입의 속성 키 — 그때 값은 상대의 id 다."""
    since = db.scalar(select(AuditEntry.seq).where(AuditEntry.id == entry_id))
    if since is None:
        return set()
    labels = db.scalars(
        select(AuditEntry.target_label).where(
            AuditEntry.action == "ontology.property.retype",
            AuditEntry.seq > since,
            # slug 의 `_` 는 LIKE 의 아무 한 글자다 — `a_1` 의 이력이 `a11` 의 종류 변경을
            # 읽었다.
            AuditEntry.target_label.startswith(f"{object_type.slug}.", autoescape=True),
            AuditEntry.changes["data_type"]["before"].astext == "object_ref",
        )
    )
    return {label.split(".", 1)[1] for label in labels if label}


def restore(
    db: Session,
    user: User,
    row: ObjectInstance,
    object_type: ObjectType,
    entry_id: uuid.UUID,
) -> None:
    """그 시점의 값으로 **고친다** — 저장과 같은 검증을 거쳐서."""
    entry, wanted = snapshot_at(db, row, entry_id)
    if wanted.status == "deleted":  # pragma: no cover - 상태값에 없다
        raise Conflict(code("OBJECTS", 62), "지워진 상태로는 되돌리지 않습니다.")

    before = audit_state(row)
    defs = properties_of(db, object_type.id)
    key = normalize_key(object_type, wanted.key)
    if key != row.key:
        require_key_free(
            db, object_type, key, owner_workspace_id=row.owner_workspace_id, exclude_id=row.id
        )
    # 그때는 있었는데 지금은 없는 속성 정의는 **빼고** 되돌린다 — 정의를 지운 것은
    # 그 값을 더는 안 쓴다는 뜻이고, 되살리면 어느 화면에도 안 나오는 값이 된다.
    known = {d.key for d in defs if d.data_type not in DETACHED_KINDS}
    dropped = sorted(set(wanted.properties) - known)
    # 되돌리는 사람에게 가려진 칸(열람 제한, ADR 0112)은 **지금 값 그대로** — 못 보는 값을 옛
    # 값으로 덮는 것도 그 값을 다루는 일이다.
    masked = viewlimits.limits_of(user).masked_keys(object_type.id)
    properties = _then_values(
        db,
        defs,
        {k: v for k, v in wanted.properties.items() if k in known and k not in masked},
        from_ref=_retyped_from_ref(db, object_type, entry.id),
    )
    current = row.properties or {}
    properties.update({k: current[k] for k in masked if k in current})
    # 지금 정의에 없는 저장값(지운 속성의 값)도 **지금 값 그대로** — 되돌리기는 지금 정의의
    # 칸만 그때 값으로 바꾼다. 안 남기면 같은 키로 정의를 되살려도 이 객체의 값만 안
    # 돌아온다(고치기와 같다, `patched_properties`).
    properties.update(leftover_properties(defs, current))
    require_refs_exist(db, defs, properties, row.properties or {}, user=user)
    require_unique_properties(
        db,
        object_type,
        defs,
        properties,
        owner_workspace_id=row.owner_workspace_id,
        exclude_id=row.id,
    )

    if row.key and key and row.key != key:
        # 되돌리기로 키가 바뀌어도 옛 키를 남긴다 — 화면 · 파일로 바꿀 때와 같다.
        key_history.remember(row, row.key, key)
    row.key = key
    row.label = wanted.label
    row.status = wanted.status
    row.properties = properties
    row.description = wanted.description
    row.valid_from_year = wanted.valid_from_year
    row.valid_to_year = wanted.valid_to_year
    after = audit_state(row)
    # 되돌리기도 **사람이 고친 것**이다 — 그 값이 다음 적재에 또 덮이면 되돌린 뜻이 없다.
    humanedits.record(row, before, after)
    stamp = entry.at.strftime("%Y-%m-%d %H:%M")
    note = f"{stamp} 시점 값으로 되돌림"
    if dropped:
        note += f" (지금은 없는 속성은 뺌: {', '.join(dropped)})"
    audit.record(
        db,
        action="object.update",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes={**audit.diff(before, after), "restored_from": str(entry.id)},
        reason=note,
    )
    # 상태 흐름(ADR 0121) — 예전 값으로 돌아가는 일이라 막지 않고 적기만 한다.
    recorder = flow_services.Recorder(db, object_type.id, path="revert", user=user)
    recorder.add(row.id, before["properties"], after["properties"])
    recorder.flush()
    db.commit()


#: 근거를 세는 고정 칸 — 속성 말고 사람이 읽는 값.
_EVIDENCE_FIXED = ("key", "label", "description", "status", "valid_from_year", "valid_to_year")


def field_evidence(entries: list[Entry]) -> dict[str, dict[str, Any]]:
    """**칸마다 지금 값의 근거**(ADR 0110) — 그 칸을 마지막으로 바꾼 기록의 근거.

    이력(최근 것이 앞)을 차례로 읽어 처음 만나는 칸에 그 기록을 붙인다. 만든 기록은 그때
    적힌 칸 전부에. 근거 없이 바뀐 칸(화면 · MCP 로 고침)은 `evidence=None` — 그 뒤의 값은
    앞의 근거에서 오지 않았다. 속성은 키 그대로(`vendor`), 고정 칸은 그 이름(`label`)."""
    out: dict[str, dict[str, Any]] = {}

    def put(name: str, entry: Entry) -> None:
        if name in out:
            return
        out[name] = {
            "evidence": entry.evidence,
            "at": entry.at,
            "actor_label": entry.actor_label,
            "action": entry.action,
            "entry_id": entry.id,
            "run_id": (entry.run or {}).get("id"),
        }

    for entry in entries:
        if entry.kind != "object" or entry.document is not None:
            continue
        if entry.action == "object.create":
            shot = entry.snapshot
            if shot is None:
                continue
            for key, value in (shot.properties or {}).items():
                if value not in (None, "", []):
                    put(key, entry)
            for name in _EVIDENCE_FIXED:
                if getattr(shot, name, None) not in (None, ""):
                    put(name, entry)
            continue
        for name in entry.changes:
            if name.startswith("properties."):
                put(name.removeprefix("properties."), entry)
            elif name in _EVIDENCE_FIXED:
                put(name, entry)
    return out
