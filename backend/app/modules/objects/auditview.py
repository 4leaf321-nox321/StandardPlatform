"""변경 이력(감사 목록)을 **보는 사람의 눈으로** — 가린 칸의 값과 못 보는 객체의 이름을
뺀다(ADR 0112).

감사 기록은 쓴 그대로 남는다(고칠 수 있으면 감사가 아니다). 객체를 고친 기록은 속성
**전체**의 전 · 후를 담는다 — `audit_state` 를 `audit.diff` 한 것이라 속성이 하나만
바뀌어도 통째다. 관계 · 문서 속 이름 · 병합 기록은 그때 본 끝의 이름을 박아 둔다. 객체
이력(`history`)은 이것을 보는 사람에 맞게 가리는데, 변경 이력 화면
(`GET /api/audit/entries`)과 MCP `audit_recent` 는 그대로 냈다 — 칸 규칙으로 「단가」 를
못 보는 설계팀 관리자가 자기 부서 부품의 재질만 고친 기록에서 단가의 전 · 후를 읽었고,
대외비 과제를 이은 기록에서 그 과제의 이름을 읽었다(2026-12-19 점검). ADR 0112 는 칸
규칙에 소유 부서 예외를 두지 않고, 가린 칸은 「변경 이력」 에서도 빠진다고 정했다.

그래서 응답하기 전에 여기서 거른다 — **객체 이력과 같은 판정**으로(못 보는 객체는
`system.hidden_objects`, 키를 바꾸거나 다른 타입에서 옮겨 온 칸은 이력의
`history.key_reader`, 근거는 `history.guard_evidence` · `guard_relation`, 이름을 까닭에 박던
옛 기록은 이력의 `_old_lifecycle` · `_old_involved`):

- 객체 기록 — 그 타입에서 보는 사람에게 가려진 칸을 속성 전 · 후(`properties`, 바뀐
  칸만 담은 기록의 `keys` 도)와 일괄 수정의 묶음 표식(`_batch` 의 전 · 후)에서 뺀다.
  보이는 칸이 하나도 안 바뀐 기록은 속성째 뺀다 — 이력처럼 「누가 언제 고쳤나」 만
  남는다. 무엇을 뺐는지는 `hidden_properties` 가 말한다. 근거(`_evidence`)는 가린 칸만
  바뀐 기록이면 통째로 빼고, 가린 칸이 바뀌었거나 그 시점의 값에 가린 칸이 있었으면(모르면
  있었다고 본다 — `_held`) 인용을 뺀다(인용은 그 값을 뽑은 원문이다).
- 관계 기록 — 보는 사람이 지금 못 보는 끝의 이름을 「(볼 수 없는 객체)」 로 바꾸고,
  이름표(`target_label`)도 그 끝을 가린 모양으로 다시 짓고, 근거와 그 관계의 근거 메모 ·
  고친 앞뒤를 뺀다(`history.guard_relation`). 문서 속 이름의 판단은 가리킨 객체의 이름,
  병합은 진 쪽의 이름을 같게 가린다.
- 지우기 · 합치기가 이름을 까닭에 박던 때의 옛 기록은 걸린 객체를 못 보면 이름 없는
  까닭으로.

시스템 관리자와 가릴 것이 없는 사람(전원 조회 설치에서 규칙에 안 걸리는 사람)에게는
질의를 하나도 더하지 않는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.objects import history, system
from app.modules.objects.bulkedit import BATCH_KEY, FIXED_FIELDS
from app.modules.objects.models import ObjectInstance
from app.shared import viewlimits
from app.shared.batches import chunks
from app.shared.extensions import AuditView
from app.shared.permissions import sees_every_department

#: 관계를 맺고 끊고 고친 기록이 서는 표 — 양 끝을 id(`src` · `dst`)와 그때의 이름(`src_label` ·
#: `dst_label`)으로 남긴다(`audit.relation_ends`). 객체 이력도 이 표들에서 찾는다.
RELATION_TABLES = frozenset({"object_relations", "object_links", "relation_proposals"})
#: 줄마다의 근거(ADR 0110) — 원문 인용(`quote`)에 뽑은 값이 그대로 든다. 무엇을 남길지는
#: 객체 이력과 같은 판정이다(`history.guard_evidence`).
EVIDENCE = "_evidence"


@dataclass(frozen=True)
class _Keys:
    """한 객체 기록의 가린 칸 판정 — 기록에 적힌 키를 **지금 키로 읽어** 견준다(이력과 같은
    `history.KeyReader`)."""

    hidden: frozenset[str]
    """그 타입에서 보는 사람에게 가려진 칸(지금 키)."""
    alias: dict[str, str]
    """이 기록에 적힌 키 → 지금 키 — 이 기록 뒤에 바꾼 키(ADR 0093), 다른 타입에서 옮겨 오기
    전의 기록이면 원 타입에서 바꾼 키 · 칸 대응까지(ADR 0094)."""

    def masks(self, key: str) -> bool:
        return self.alias.get(key, key) in self.hidden


def shown(db: Session, viewer: User, rows: Sequence[AuditEntry]) -> dict[uuid.UUID, AuditView]:
    """`extensions.register_audit_view(shown)` 로 등록된다 — 손댄 기록만 싣는다."""
    if viewer.is_system_admin or not rows:
        return {}
    limits = viewlimits.limits_of(viewer)
    # 못 보는 객체가 있을 수 있나 — 부서로 좁힌 설치이거나 타입 · 값 규칙에 걸리는 사람.
    hides_objects = limits.hides_objects or not sees_every_department(viewer)
    if not hides_objects and not limits.masked:
        return {}
    hidden = _hidden(db, viewer, rows) if hides_objects else set()
    keys = _keys(db, limits, rows) if limits.masked else {}
    names = _names(db, rows, hidden)
    out: dict[uuid.UUID, AuditView] = {}
    for row in rows:
        view = _view(row, hidden, keys.get(row.id), names)
        if view is not None:
            out[row.id] = view
    return out


def _id(value: Any) -> str | None:
    """객체 id 모양이면 그 글자(대소문자 · 모양을 맞춘 것), 아니면 None."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _own(row: AuditEntry) -> str:
    """기록의 주인 객체 — 객체 기록이면 그 객체(보는 사람의 부서 객체다), 아니면 없음."""
    return str(row.target_id) if row.target_table == "objects" and row.target_id else ""


# --- 못 보는 객체 ---------------------------------------------------------------------


def _named(row: AuditEntry) -> set[str]:
    """이 기록에 이름이 박혔을 수 있는 객체의 id — 관계의 양 끝, 문서 속 이름이 가리킨 객체,
    병합에서 진 쪽, 이름을 까닭에 박던 때의 지우기 · 합치기에 걸린 객체."""
    changes = row.changes or {}
    found: set[str] = set()
    if row.target_table in RELATION_TABLES:
        found |= history._ids_in(changes.get("src")) | history._ids_in(changes.get("dst"))
    elif row.action == history.MENTION_DECIDE:
        found |= history._ids_in(changes.get("target"))
    found |= history._ids_in(changes.get("merged_from"))
    if history._old_lifecycle(row) is not None:
        found |= history._old_involved(row, _own(row))
    return found


def _hidden(db: Session, viewer: User, rows: Sequence[AuditEntry]) -> set[str]:
    """기록들에 이름이 박힌 객체 중 **보는 사람이 지금 못 보는 것** — 한 번에 묻는다."""
    wanted = {uuid.UUID(one) for row in rows for one in _named(row)}
    return {str(one) for one in system.hidden_objects(db, viewer, wanted)}


def _names(db: Session, rows: Sequence[AuditEntry], hidden: set[str]) -> dict[str, str]:
    """끝을 가려 이름표를 다시 지을 관계 기록에서, **이름을 안 남긴 보이는 끝**의 지금 이름 —
    지우기가 끊은 선 · 파일대로 끊은 선은 끝의 이름을 비워 두고 이름표에만 적었다."""
    if not hidden:
        return {}
    wanted: set[uuid.UUID] = set()
    for row in rows:
        if row.target_table not in RELATION_TABLES:
            continue
        changes = row.changes or {}
        ends = {side: _id(changes.get(side)) for side in ("src", "dst")}
        if not any(one in hidden for one in ends.values()):
            continue
        for side, one in ends.items():
            if one is not None and one not in hidden and not changes.get(f"{side}_label"):
                wanted.add(uuid.UUID(one))
    out: dict[str, str] = {}
    for part in chunks(sorted(wanted)):
        for found_id, label in db.execute(
            select(ObjectInstance.id, ObjectInstance.label).where(ObjectInstance.id.in_(part))
        ):
            out[str(found_id)] = label
    return out


# --- 가린 칸 ----------------------------------------------------------------------------


def _carries_values(changes: dict[str, Any]) -> bool:
    """칸의 값을 담은 기록인가 — 속성 전 · 후, 또는 일괄 수정의 묶음 표식."""
    return isinstance(changes.get("properties"), dict) or isinstance(
        changes.get(BATCH_KEY), dict
    )


def _keys(
    db: Session, limits: viewlimits.ViewLimits, rows: Sequence[AuditEntry]
) -> dict[uuid.UUID, _Keys]:
    """객체 기록마다 가린 칸 판정 — 그 객체의 **지금 타입**에서 보는 사람에게 가려진 칸이
    있을 때만. 값이 없는 기록(만들기 · 지우기 …)도 판정을 받는다 — 무엇을 못 보는지
    (`hidden_properties`)는 한 쪽에 무엇이 함께 실렸든 기록마다 같게 말한다. 키 변경 · 옮기기
    기록(`history.key_reader`)은 값을 담은 기록이 있는 타입만 한 번씩 읽는다."""
    wanted = {
        row.target_id
        for row in rows
        if row.target_table == "objects" and row.target_id is not None
    }
    if not wanted:
        return {}
    types: dict[uuid.UUID, uuid.UUID] = {}
    for part in chunks(sorted(wanted)):
        types.update(
            db.execute(
                select(ObjectInstance.id, ObjectInstance.type_id).where(
                    ObjectInstance.id.in_(part)
                )
            )
            .tuples()
            .all()
        )
    readers: dict[uuid.UUID, history.KeyReader] = {}
    out: dict[uuid.UUID, _Keys] = {}
    for row in rows:
        if row.target_table != "objects" or row.target_id is None:
            continue
        type_id = types.get(row.target_id)
        if type_id is None:
            continue
        hidden = limits.masked_keys(type_id)
        if not hidden:
            continue
        if not _carries_values(row.changes or {}):
            out[row.id] = _Keys(hidden=hidden, alias={})
            continue
        if type_id not in readers:
            readers[type_id] = history.key_reader(db, type_id)
        out[row.id] = _Keys(
            hidden=hidden, alias=readers[type_id].alias(row.created_at, row.target_label)
        )
    return out


def _changed_keys(prop: dict[str, Any]) -> set[str]:
    """속성 기록에서 바뀐 칸 — 바뀐 칸만 담은 기록(종류 변경 · 병합)은 `keys`, 아니면 전 · 후가
    다른 칸(만든 기록은 값이 있는 칸)."""
    listed = prop.get("keys")
    if isinstance(listed, list):
        return {str(one) for one in listed}
    before = prop.get("before")
    after = prop.get("after")
    old = before if isinstance(before, dict) else {}
    new = after if isinstance(after, dict) else {}
    return {key for key in set(old) | set(new) if old.get(key) != new.get(key)}


def _without(prop: dict[str, Any], keys: _Keys) -> dict[str, Any]:
    """속성 기록에서 가린 칸을 뺀 것 — 전 · 후의 칸과 `keys` 목록."""
    out = dict(prop)
    for side in ("before", "after"):
        values = prop.get(side)
        if isinstance(values, dict):
            out[side] = {key: value for key, value in values.items() if not keys.masks(key)}
    listed = prop.get("keys")
    if isinstance(listed, list):
        out["keys"] = [one for one in listed if not keys.masks(str(one))]
    return out


def _held(changes: dict[str, Any], keys: _Keys) -> bool:
    """그 기록 시점의 값에 가린 칸이 있었나 — 객체 이력은 그 시점의 값(스냅샷)으로 센다. 변경
    이력에는 그것이 없어, 속성 **전체**의 전 · 후를 담은 기록이면 그 칸으로 세고, 아니면(만든
    기록 · 속성이 안 바뀐 기록 · 바뀐 칸만 담은 기록) 모르므로 있었다고 본다 — 가린 칸이 있는
    타입에서 인용이 그 값을 담았는지 가릴 수 없다."""
    prop = changes.get("properties")
    if not isinstance(prop, dict) or isinstance(prop.get("keys"), list):
        return True
    return any(
        keys.masks(key)
        for side in ("before", "after")
        if isinstance(prop.get(side), dict)
        for key in prop[side]
    )


def _masked(changes: dict[str, Any], keys: _Keys) -> dict[str, Any]:
    """객체 기록 하나에서 가린 칸을 뺀 것. 기록(`changes`)은 고치지 않고 새로 만든다."""
    out = dict(changes)
    # 속성 말고 바뀐 칸(이름 · 상태 · 설명 · 소유 부서 …) — 근거를 통째로 뺄지 가른다.
    changed_fixed = any(
        key != "properties"
        and not key.startswith("_")
        and isinstance(value, dict)
        and "after" in value
        for key, value in changes.items()
    )
    masked_changed: set[str] = set()
    visible_changed = changed_fixed
    prop = changes.get("properties")
    if isinstance(prop, dict):
        changed = _changed_keys(prop)
        masked_changed = {key for key in changed if keys.masks(key)}
        visible_changed = visible_changed or bool(changed - masked_changed)
        if masked_changed and not changed - masked_changed:
            # 보이는 칸은 하나도 안 바뀌었다 — 같은 값 둘을 「전 → 후」 로 보이면 가린 칸이
            # 그때 바뀌었다는 것만 도드라진다. 이력처럼 「누가 언제 고쳤나」 만 남긴다.
            out.pop("properties")
        else:
            out["properties"] = _without(prop, keys)
    batch = changes.get(BATCH_KEY)
    if isinstance(batch, dict):
        field = str(batch.get("field") or "")
        # 일괄 수정의 칸 이름은 `status` · `description` · `workspace` 아니면 `properties.<키>`
        # (`bulkedit` 과 같은 읽기).
        if field and field not in FIXED_FIELDS and keys.masks(field.split(".", 1)[-1]):
            out[BATCH_KEY] = {
                name: value for name, value in batch.items() if name not in ("before", "after")
            }
    evidence = changes.get(EVIDENCE)
    if isinstance(evidence, dict) and evidence:
        # 객체 이력과 같은 판정(`history.guard_evidence`) — 「그 시점의 값」 은 `_held`.
        guarded = history.guard_evidence(
            evidence,
            only_masked=bool(masked_changed) and not visible_changed,
            touched=bool(masked_changed),
            held=_held(changes, keys),
        )
        if guarded is None:
            out.pop(EVIDENCE)
        else:
            out[EVIDENCE] = guarded
    return out


# --- 한 줄 -----------------------------------------------------------------------------


def _relation(
    changes: dict[str, Any], hidden: set[str], names: dict[str, str]
) -> tuple[dict[str, Any], str] | None:
    """관계 기록의 끝 중 못 보는 것이 있으면 (가린 기록, 다시 지은 이름표), 없으면 None.

    이름표는 쓰는 자리마다 꼴이 다르다(「A -uses-> B」 · 「A · uses」 · 파일에 적힌 글자 · 끝의
    id) — 이름만 덜어 낼 수 없어 가린 끝으로 다시 짓는다. 근거(일괄 가져오기가 실은
    `_evidence`)와 그 관계의 근거 메모 · 값(고친 기록의 앞뒤 `changed`, 제안의
    `evidence_note`)은 그 끝과 맺은 일의 기록이라 인용 · 파일 이름 · 메모가 가린 이름을
    담는다 — 객체 이력과 같이 싣지 않는다(`history.guard_relation`). 이름만 가리던 때는 근거 ·
    근거 메모로 그 이름이 나갔다(2026-12-19 검토)."""
    ends = {side: _id(changes.get(side)) for side in ("src", "dst")}
    if not any(one in hidden for one in ends.values()):
        return None
    out = history.guard_relation(changes, end_hidden=True)
    shown: dict[str, str] = {}
    for side, one in ends.items():
        if one is not None and one in hidden:
            out[f"{side}_label"] = system.HIDDEN_LABEL
            shown[side] = system.HIDDEN_LABEL
        else:
            shown[side] = str(changes.get(f"{side}_label") or "") or names.get(one or "", "?")
    relation = str(changes.get("relation") or "")
    return out, f"{shown['src']} -{relation}-> {shown['dst']}"


def _view(
    row: AuditEntry, hidden: set[str], keys: _Keys | None, names: dict[str, str]
) -> AuditView | None:
    """기록 한 줄을 보는 사람에게 보일 모양 — 손댈 것이 없으면 None(그대로 낸다)."""
    changes: dict[str, Any] = dict(row.changes or {})
    target_label = row.target_label
    reason = row.reason
    touched = False
    hidden_properties: tuple[str, ...] = ()
    if keys is not None:
        changes = _masked(changes, keys)
        # 그 타입에서 못 보는 칸 전부 — 이 기록에 값이 있었는지도 말하지 않게(객체 응답과
        # 같다).
        hidden_properties = tuple(sorted(keys.hidden))
        touched = True
    if hidden:
        if row.target_table in RELATION_TABLES:
            relabeled = _relation(changes, hidden, names)
            if relabeled is not None:
                changes, target_label = relabeled
                touched = True
        elif row.action == history.MENTION_DECIDE and _id(changes.get("target")) in hidden:
            changes["target_label"] = system.HIDDEN_LABEL
            touched = True
        if "merged_from_label" in changes and _id(changes.get("merged_from")) in hidden:
            changes["merged_from_label"] = system.HIDDEN_LABEL
            touched = True
        plain = history._old_lifecycle(row)
        if plain is not None and history._old_involved(row, _own(row)) & hidden:
            reason = plain
            touched = True
    if not touched:
        return None
    return AuditView(
        target_label=target_label,
        changes=changes,
        reason=reason,
        hidden_properties=hidden_properties,
    )
