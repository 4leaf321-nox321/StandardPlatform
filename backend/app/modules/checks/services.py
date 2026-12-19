"""정의 · 지표의 「검증됨」 표시(ADR 0118).

AI 가 문서에서 뽑아 적용만 된 정의와 현업이 뜻을 확인한 정의가 지금은 구별되지 않는다.
「불량률」 지표를 품질팀이 확인했어도 남는 곳이 없고, 누가 분모를 바꿔도 아무도 모른다.
그래서:

- **확인은 사람만** — 화면에서, 정의를 책임질 수 있는 사람(시스템 관리자 · 부서 관리자). 토큰
  (AI · 스크립트)의 쓰기는 이 경로를 모르므로 막힌다(`shared/auth` 의 「모르는 것은 막는다」).
- **상태는 읽을 때 센다** — 확인한 때의 지문과 지금 지문을 견준다. 어느 길로 고쳐도 저절로
  「검증 뒤 바뀜」 이다.
- **지문은 뜻만** — 이름 · 설명 · 칸의 종류 · 단위 · 고를 값 · 범위 · 참조 같은 것. 아이콘 ·
  차례 · 화면 배치 · 사이드바 묶음을 바꿔도 검증이 풀리지 않는다.
- **「미검증」 은 그 갈래에 검증이 하나라도 있을 때만 밝힌다** — 아무도 안 쓰는 설치에서 모든
  타입에 「미검증」 이 붙으면 소음이다. 「검증 뒤 바뀜」 은 늘 밝힌다.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.checks.models import NOTE_MAX, DefinitionCheck
from app.modules.metrics.models import MetricDef
from app.modules.ontology.models import ObjectType, PropertyDef
from app.shared import audit, extensions, viewlimits
from app.shared.errors import Conflict, Forbidden, NotFound, code
from app.shared.permissions import is_any_manager

Kind = Literal["type", "metric"]
KINDS: tuple[Kind, ...] = ("type", "metric")
KIND_LABEL = {"type": "타입", "metric": "지표"}

#: 타입의 뜻 — 이것이 바뀌면 「검증 뒤 바뀜」. 아이콘 · 차례 · 화면 배치 · 사이드바 묶음 · 공개
#: 여부는 뜻이 아니다.
TYPE_FIELDS = (
    "slug",
    "label",
    "description",
    "key_policy",
    "key_scope",
    "temporal_kind",
    "usage",
    "revision_key",
    "scope",
)
#: 칸의 뜻 — 칸 차례 · 절(`section`) · 받는 파일 꼴(`accept`)은 뜻이 아니다.
PROPERTY_FIELDS = (
    "key",
    "label",
    "data_type",
    "unit",
    "help",
    "required",
    "multi",
    "enum_options",
    "ref_type_slug",
    "inverse_label",
    "min_value",
    "max_value",
    "decimals",
    "pattern",
    "unique",
    "default_value",
)


def _digest(body: Any) -> str:
    text = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def type_fingerprint(row: ObjectType, properties: Iterable[PropertyDef]) -> str:
    return _digest(
        {
            **{name: getattr(row, name) for name in TYPE_FIELDS},
            "interfaces": sorted(row.interface_slugs or []),
            "properties": sorted(
                ({name: getattr(one, name) for name in PROPERTY_FIELDS} for one in properties),
                key=lambda one: str(one["key"]),
            ),
        }
    )


def metric_fingerprint(row: MetricDef) -> str:
    return _digest(
        {
            "slug": row.slug,
            "label": row.label,
            "description": row.description,
            "source": str(row.source_type_id),
            "spec": row.spec,
        }
    )


def _properties(
    db: Session, type_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[PropertyDef]]:
    out: dict[uuid.UUID, list[PropertyDef]] = {one: [] for one in type_ids}
    if not type_ids:
        return out
    for prop in db.scalars(
        select(PropertyDef).where(
            PropertyDef.owner_kind == "type", PropertyDef.owner_id.in_(list(type_ids))
        )
    ):
        out[prop.owner_id].append(prop)
    return out


@dataclass(frozen=True)
class State:
    state: str
    """`checked`(검증됨) · `changed`(검증 뒤 바뀜) · `unchecked`(미검증)."""
    checked_by: str = ""
    checked_at: datetime | None = None
    note: str = ""


def _names(db: Session, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {one for one in ids if one is not None}
    if not wanted:
        return {}
    return {
        row.id: row.display_name
        for row in db.scalars(select(User).where(User.id.in_(list(wanted))))
    }


def _fingerprints(db: Session, kind: Kind, rows: Sequence[Any]) -> dict[uuid.UUID, str]:
    if kind == "metric":
        return {row.id: metric_fingerprint(row) for row in rows}
    props = _properties(db, [row.id for row in rows])
    return {row.id: type_fingerprint(row, props[row.id]) for row in rows}


def fingerprint_of(db: Session, kind: Kind, row: ObjectType | MetricDef) -> str:
    """지금 뜻의 지문 — 상태 조회가 화면에 주고, 화면은 검증할 때 그대로 돌려보낸다
    (`check` 의 `expected`)."""
    return _fingerprints(db, kind, [row])[row.id]


def states(db: Session, kind: Kind, rows: Sequence[Any]) -> dict[uuid.UUID, State | None]:
    """`rows`(타입 · 지표) 각각의 상태 — 밝히지 않는 것(그 갈래에 검증이 하나도 없는 설치의
    미검증)은 None. 지문은 검증이 있는 대상만 센다(없는 것은 견줄 것이 없다)."""
    checks = {
        one.target_id: one
        for one in db.scalars(select(DefinitionCheck).where(DefinitionCheck.kind == kind))
    }
    if not checks:
        return {row.id: None for row in rows}
    checked_rows = [row for row in rows if row.id in checks]
    now = _fingerprints(db, kind, checked_rows)
    names = _names(db, (one.checked_by_id for one in checks.values()))
    out: dict[uuid.UUID, State | None] = {}
    for row in rows:
        found = checks.get(row.id)
        if found is None:
            out[row.id] = State("unchecked")
            continue
        out[row.id] = State(
            "checked" if now[row.id] == found.fingerprint else "changed",
            checked_by=names.get(found.checked_by_id, "") if found.checked_by_id else "",
            checked_at=found.checked_at,
            note=found.note,
        )
    return out


def state_of(db: Session, kind: Kind, row: Any) -> State:
    """화면의 표시 — 하나만 볼 때는 미검증도 밝힌다(누를 단추가 거기 있다)."""
    return states(db, kind, [row]).get(row.id) or State("unchecked")


def kind_of(value: str) -> Kind:
    if value == "type":
        return "type"
    if value == "metric":
        return "metric"
    raise NotFound(
        code("CHECKS", 1), f"검증할 수 있는 종류가 아닙니다(type · metric): {value}"
    )


def _visible(viewer: User, row: ObjectType | MetricDef) -> bool:
    """그 사람에게 보이는가 — 열람 제한(ADR 0112)에 가려진 타입 · 지표는 그 사람에게 없는
    것이다. 한 대상(`target`)과 바뀐 것 목록(`changed_for` — 목록 · 홈 「남은 일」)이 이 판정
    하나를 쓴다. 따로 거르면 한쪽만 샌다(목록은 거르고 홈은 이름 · 수 · 링크를 그대로 냈다)."""
    if isinstance(row, ObjectType):
        return not viewlimits.limits_of(viewer).hides_type(row.id)
    from app.modules.metrics import access

    return bool(access.open_to(viewer, [row]))


def target(db: Session, viewer: User, kind: Kind, slug: str) -> ObjectType | MetricDef:
    """그 사람에게 보이는 대상 — 열람 제한(ADR 0112)에 가려진 것은 없는 것과 같다."""
    if kind == "type":
        row = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
        if row is not None and _visible(viewer, row):
            return row
    else:
        metric = db.scalar(select(MetricDef).where(MetricDef.slug == slug))
        if metric is not None and _visible(viewer, metric):
            return metric
    raise NotFound(code("CHECKS", 2), f"{KIND_LABEL[kind]} 「{slug}」 이(가) 없습니다.")


def can_check(db: Session, user: User) -> bool:
    """정의를 책임질 수 있는 사람 — 시스템 관리자 · 어느 부서든 관리자. 검증은 「누가
    확인했나」 가 값이라 이름이 남는다."""
    return is_any_manager(db, user)


def _require(db: Session, user: User) -> None:
    if not can_check(db, user):
        raise Forbidden(
            code("CHECKS", 3), "정의의 검증은 시스템 관리자 · 부서 관리자가 화면에서 합니다."
        )


def check(
    db: Session,
    user: User,
    kind: Kind,
    row: ObjectType | MetricDef,
    *,
    note: str,
    expected: str | None = None,
) -> State:
    """확인한다 — 지금 지문을 남긴다. 이미 있으면 덮는다(다시 확인).

    `expected` 는 화면이 읽은 뜻의 지문(상태 조회의 `fingerprint`)이다. 주면 지금 뜻이 그것과
    같을 때만 남긴다 — 검토하는 사이 누가(다른 관리자 · AI 의 키트 적용 · 정의 가져오기) 뜻을
    바꿨으면 거절한다(CHECKS-0004, 아무것도 남기지 않는다). 그대로 남기면 본 적 없는 뜻이
    확인한 사람 이름으로 「검증됨」 이 되고, 그 변경은 한 번도 「검증 뒤 바뀜」 으로 뜨지 않아
    홈에서도 안 보인다. 안 주면(옛 화면) 지금 뜻을 남긴다."""
    _require(db, user)
    fingerprint = fingerprint_of(db, kind, row)
    if expected and expected != fingerprint:
        raise Conflict(
            code("CHECKS", 4),
            "그 사이 이 정의가 바뀌었습니다 — 바뀐 뜻을 다시 보고 검증하세요(검증하지 "
            "않았습니다).",
            details={"expected_fingerprint": expected},
        )
    found = db.execute(
        select(DefinitionCheck.note, DefinitionCheck.fingerprint).where(
            DefinitionCheck.kind == kind, DefinitionCheck.target_id == row.id
        )
    ).first()
    before = {"note": found[0], "fingerprint": found[1]} if found is not None else None
    values: dict[str, Any] = {
        "fingerprint": fingerprint,
        "note": note.strip()[:NOTE_MAX],
        "checked_by_id": user.id,
        "checked_at": datetime.now().astimezone(),
    }
    # 대상마다 한 줄 — 처음 검증을 두 사람이 함께 실행해도 둘 다 새 줄을 넣다 유일 제약에 걸려
    # 500 이 나지 않고, 늦은 쪽이 덮는다(다시 확인과 같다). 이 세션이 그 줄을 이미 읽어 들고
    # 있으면 덮은 값으로 바꿔 둔다(`populate_existing` — 안 하면 바로 뒤 상태가 옛 지문으로
    # 센다).
    db.scalars(
        pg_insert(DefinitionCheck)
        .values(id=uuid.uuid4(), kind=kind, target_id=row.id, **values)
        .on_conflict_do_update(constraint="uq_definition_checks_target", set_=values)
        .returning(DefinitionCheck),
        execution_options={"populate_existing": True},
    ).one()
    audit.record(
        db,
        action="definition.check",
        actor=user,
        target_table="object_types" if kind == "type" else "metric_defs",
        target_id=row.id,
        target_label=f"{KIND_LABEL[kind]} {row.label}",
        changes={
            "before": before,
            "after": {"note": values["note"], "fingerprint": fingerprint},
        },
    )
    db.commit()
    return state_of(db, kind, row)


def uncheck(db: Session, user: User, kind: Kind, row: ObjectType | MetricDef) -> None:
    _require(db, user)
    gone = db.execute(
        delete(DefinitionCheck)
        .where(DefinitionCheck.kind == kind, DefinitionCheck.target_id == row.id)
        .returning(DefinitionCheck.note)
    ).first()
    if gone is None:
        return
    audit.record(
        db,
        action="definition.uncheck",
        actor=user,
        target_table="object_types" if kind == "type" else "metric_defs",
        target_id=row.id,
        target_label=f"{KIND_LABEL[kind]} {row.label}",
        changes={"before": {"note": gone[0]}, "after": None},
    )
    db.commit()


@dataclass(frozen=True)
class Changed:
    kind: Kind
    slug: str
    label: str

    @property
    def link(self) -> str:
        return f"/o/{self.slug}" if self.kind == "type" else f"/metrics/{self.slug}"


def changed_for(db: Session, viewer: User) -> list[Changed]:
    """검증 뒤 바뀐 것 가운데 그 사람에게 보이는 것 — 대상이 지워진 줄은 건너뛴다. 바뀐 것
    목록(`GET /api/definition-checks/changed`)과 홈 「남은 일」 이 이것 하나를 쓴다: 열람
    제한(ADR 0112)에 가려진 타입 · 지표는 그 사람에게 없는 것이라 이름 · 수 · 링크 어디에도
    싣지 않는다."""
    out: list[Changed] = []
    for kind in KINDS:
        ids = list(
            db.scalars(select(DefinitionCheck.target_id).where(DefinitionCheck.kind == kind))
        )
        if not ids:
            continue
        model: Any = ObjectType if kind == "type" else MetricDef
        rows = [
            row
            for row in db.scalars(select(model).where(model.id.in_(ids)).order_by(model.label))
            if _visible(viewer, row)
        ]
        got = states(db, kind, rows)
        out.extend(
            Changed(kind, row.slug, row.label)
            for row in rows
            if (one := got.get(row.id)) is not None and one.state == "changed"
        )
    return out


def maintenance(db: Session, viewer: User) -> list[extensions.MaintenanceItem]:
    """검증 뒤 바뀐 정의 · 지표 — 확인할 수 있는 사람의 홈에. 다시 보고 검증하거나 해제한다.
    그 사람에게 가려진 타입 · 지표는 이름 · 수 · 링크에 안 든다(바뀐 것 목록과 같은 거르기)."""
    if not can_check(db, viewer):
        return []
    found = changed_for(db, viewer)
    if not found:
        return []
    names = " · ".join(f"{KIND_LABEL[one.kind]} 「{one.label}」" for one in found[:3])
    return [
        extensions.MaintenanceItem(
            key="definition_checks",
            label=(
                f"검증 뒤 바뀐 정의 — {names}"
                + (f" 외 {len(found) - 3}" if len(found) > 3 else "")
                + " · 뜻을 다시 보고 검증하거나 해제한다"
            ),
            count=len(found),
            link=found[0].link,
        )
    ]


#: 계획의 바뀌는 칸 가운데 지문에 드는 것 — 이것만 바뀌면(아이콘 · 차례) 검증이 안 풀린다.
_TYPE_MEANING = set(TYPE_FIELDS) | {"interface_slugs"}
_PROPERTY_MEANING = set(PROPERTY_FIELDS)


def import_warnings(db: Session, changes: Iterable[Any]) -> list[str]:
    """정의 가져오기 계획이 **검증된 타입의 뜻을 건드리면** 말한다 — 막지 않는다. 적용하면
    「검증 뒤 바뀜」 이 되어 확인한 사람의 홈에 다시 뜬다."""
    touched: set[str] = set()
    for one in changes:
        if one.kind == "type" and one.action == "update":
            if not one.fields or _TYPE_MEANING & set(one.fields):
                touched.add(one.slug)
        elif (
            one.kind == "property"
            and one.owner_kind == "type"
            and one.action != "unchanged"
            and (
                one.action == "create" or not one.fields or _PROPERTY_MEANING & set(one.fields)
            )
        ):
            touched.add(one.slug.split(".", 1)[0])
    if not touched:
        return []
    rows = list(db.scalars(select(ObjectType).where(ObjectType.slug.in_(sorted(touched)))))
    got = states(db, "type", rows)
    out: list[str] = []
    for row in sorted(rows, key=lambda one: one.slug):
        state = got.get(row.id)
        if state is None or state.state != "checked":
            continue
        who = f"{state.checked_by} · " if state.checked_by else ""
        when = state.checked_at.date().isoformat() if state.checked_at else ""
        out.append(
            f"검증된 타입 「{row.label}」({who}{when}) 의 뜻을 바꿉니다 — 적용하면 「검증 뒤 "
            "바뀜」 이 되어 확인한 사람이 다시 봅니다."
        )
    return out
