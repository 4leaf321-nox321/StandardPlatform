"""열람 제한의 규칙을 만들고 고친다(ADR 0112) — 판정은 `app/shared/viewlimits.py` 다.

    type   그 타입의 객체 전부        (인사 평가 → 인사팀)
    row    칸 값이 맞는 객체           (보안등급 = 대외비 → 보안팀)
    field  칸 하나의 값                (부품의 단가 → 구매팀)

고치는 사람은 시스템 관리자뿐이다(라우트). 여기는 **말이 되는 규칙인가**만 본다 — 없는 칸 ·
고를 수 없는 값 · 이름에 쓰이는 칸. 고를 수 없는 값(오타)을 받으면 그 규칙은 아무것도 안
가리고, 가렸다고 믿은 사람만 남는다.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.objects.services import properties_of
from app.modules.ontology.models import ObjectType, PropertyDef, ViewRestriction
from app.modules.ontology.services import InvalidValue
from app.modules.workspaces.models import Workspace
from app.shared import audit
from app.shared.errors import Conflict, NotFound, code

#: 칸 규칙을 받는 종류 — 값이 `properties` 에 있는 것. 파일 · 문서 · 참조는 값이 다른 표(첨부 ·
#: 문서 · 참조 색인)에도 있어, 그 표를 읽는 길을 모두 막기 전에는 가렸다고 말할 수 없다.
MASKABLE = frozenset(
    {"text", "text_long", "number", "date", "datetime", "bool", "enum", "url"}
)
#: 값 규칙이 견주는 종류 — 글자로 맞춰 보는 것.
ROW_KINDS = frozenset({"text", "enum", "bool"})
#: 규칙 하나의 값 · 부서 수.
VALUES_MAX = 50
WORKSPACES_MAX = 20
VALUE_MAX = 200

KIND_LABELS = {"type": "타입 전부", "row": "값이 맞는 객체", "field": "칸"}

_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


@dataclass(frozen=True)
class RuleIn:
    type_slug: str
    kind: str
    key: str
    values: list[str]
    workspaces: list[str]
    note: str


def name_keys(object_type: ObjectType) -> set[str]:
    """이름에 쓰이는 칸 — 이름 틀 · 앞머리 · 개정 칸. 이름은 볼 수 없는 객체가 아니면
    누구에게나 나가므로(목록 · 참조 · 검색 · 알림), 여기 든 칸의 값은 가릴 수 없다."""
    found = {one.strip() for one in _PLACEHOLDER.findall(object_type.title_template or "")}
    prefix = object_type.label_prefix or ""
    if prefix.startswith("properties."):
        found.add(prefix.split(".", 1)[1])
    if object_type.revision_key:
        found.add(object_type.revision_key)
    return {one for one in found if one}


def require_names_open(db: Session, object_type: ObjectType) -> None:
    """이름 틀 · 앞머리 · 개정 칸에 칸 규칙이 있는 칸이 들면 거절 — 타입을 고치거나 정의를
    가져올 때. 칸 규칙을 만들 때는 거꾸로 같은 것을 본다(`_require_maskable`)."""
    keys = name_keys(object_type)
    if not keys:
        return
    masked = set(
        db.scalars(
            select(ViewRestriction.key).where(
                ViewRestriction.type_id == object_type.id,
                ViewRestriction.kind == "field",
                ViewRestriction.key.in_(sorted(keys)),
            )
        )
    )
    if masked:
        raise Conflict(
            code("ONTOLOGY", 121),
            f"{object_type.label}: {', '.join(sorted(masked))} 은(는) 열람 제한이 걸린 "
            "칸이라 이름 틀 · 앞머리 · 개정 칸에 넣을 수 없습니다 — 이름은 누구에게나 "
            "나갑니다.",
        )


def _type(db: Session, slug: str) -> ObjectType:
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None:
        raise NotFound(code("ONTOLOGY", 123), f"타입을 찾을 수 없습니다: {slug}")
    if found.kind_class == "system":
        raise InvalidValue(
            code("ONTOLOGY", 119),
            f"{found.label}은(는) 원 표를 비추는 타입이라 열람 제한을 걸지 않습니다 — 그 표의 "
            "권한이 따로 있습니다.",
        )
    return found


def _workspaces(db: Session, slugs: list[str]) -> list[Workspace]:
    wanted = [one.strip() for one in slugs if one and one.strip()]
    if not wanted:
        raise InvalidValue(
            code("ONTOLOGY", 119),
            "볼 수 있는 부서를 하나 이상 고르세요 — 없으면 아무도 못 봅니다.",
        )
    if len(set(wanted)) > WORKSPACES_MAX:
        raise InvalidValue(code("ONTOLOGY", 119), f"부서는 {WORKSPACES_MAX}개까지 고릅니다.")
    found = {
        row.slug: row
        for row in db.scalars(select(Workspace).where(Workspace.slug.in_(wanted)))
    }
    missing = sorted(set(wanted) - set(found))
    if missing:
        raise InvalidValue(code("ONTOLOGY", 119), f"없는 부서: {', '.join(missing)}")
    return [found[one] for one in dict.fromkeys(wanted)]


def _definition(db: Session, object_type: ObjectType, key: str) -> PropertyDef:
    found = next((one for one in properties_of(db, object_type.id) if one.key == key), None)
    if found is None:
        raise InvalidValue(
            code("ONTOLOGY", 119),
            f"{object_type.label}에 칸 {key or '(비었음)'} 이(가) 없습니다.",
        )
    return found


def _require_maskable(object_type: ObjectType, definition: PropertyDef) -> None:
    if definition.data_type not in MASKABLE:
        raise InvalidValue(
            code("ONTOLOGY", 120),
            f"{definition.label}({definition.data_type}) 은(는) 칸 규칙으로 가리지 못합니다 — "
            "파일 · 문서 · 참조 칸은 값이 다른 표에도 있습니다. 민감하면 타입이나 값 규칙으로 "
            "객체를 가리세요.",
        )
    if definition.key in name_keys(object_type):
        raise Conflict(
            code("ONTOLOGY", 121),
            f"{definition.label} 은(는) 이름 틀 · 앞머리 · 개정 칸에 쓰여 가릴 수 없습니다 "
            "— 이름은 누구에게나 나갑니다. 그 자리에서 먼저 빼세요.",
        )


def _row_values(definition: PropertyDef, values: list[str]) -> list[str]:
    cleaned = list(dict.fromkeys(one.strip() for one in values if one and one.strip()))
    if not cleaned:
        raise InvalidValue(code("ONTOLOGY", 119), "가릴 값을 하나 이상 적으세요.")
    if len(cleaned) > VALUES_MAX:
        raise InvalidValue(code("ONTOLOGY", 119), f"값은 {VALUES_MAX}개까지 적습니다.")
    if any(len(one) > VALUE_MAX for one in cleaned):
        raise InvalidValue(code("ONTOLOGY", 119), f"값 하나는 {VALUE_MAX}자까지입니다.")
    if definition.data_type == "bool":
        strangers = sorted(set(cleaned) - {"true", "false"})
        if strangers:
            raise InvalidValue(
                code("ONTOLOGY", 119),
                f"{definition.label}은(는) 참/거짓 칸이라 값은 true · false 입니다: "
                f"{', '.join(strangers)}",
            )
    if definition.data_type == "enum":
        options = set(definition.enum_options or [])
        strangers = sorted(set(cleaned) - options)
        if strangers:
            raise InvalidValue(
                code("ONTOLOGY", 119),
                f"{definition.label}의 고를 것이 아닙니다: {', '.join(strangers)} — 오타면 "
                "그 규칙은 아무것도 가리지 않습니다.",
            )
    return cleaned


def create(db: Session, user: User, body: RuleIn) -> ViewRestriction:
    object_type = _type(db, body.type_slug)
    if body.kind not in KIND_LABELS:
        raise InvalidValue(
            code("ONTOLOGY", 119),
            f"종류는 {', '.join(KIND_LABELS)} 중 하나입니다: {body.kind}",
        )
    workspaces = _workspaces(db, body.workspaces)
    key = body.key.strip()
    values: list[str] = []
    if body.kind == "type":
        if key or body.values:
            raise InvalidValue(code("ONTOLOGY", 119), "타입 규칙에는 칸 · 값을 적지 않습니다.")
    else:
        definition = _definition(db, object_type, key)
        if body.kind == "field":
            if body.values:
                raise InvalidValue(code("ONTOLOGY", 119), "칸 규칙에는 값을 적지 않습니다.")
            _require_maskable(object_type, definition)
        else:
            if definition.data_type not in ROW_KINDS:
                raise InvalidValue(
                    code("ONTOLOGY", 119),
                    f"값 규칙은 글 · 고르기 · 참/거짓 칸에 겁니다 — {definition.label}"
                    f"({definition.data_type}).",
                )
            values = _row_values(definition, body.values)
    if body.kind in ("type", "field"):
        clash = db.scalar(
            select(ViewRestriction.id).where(
                ViewRestriction.type_id == object_type.id,
                ViewRestriction.kind == body.kind,
                ViewRestriction.key == key,
            )
        )
        if clash is not None:
            raise Conflict(
                code("ONTOLOGY", 122),
                f"{object_type.label}에 같은 {KIND_LABELS[body.kind]} 규칙이 이미 있습니다 "
                "— 그 규칙의 부서를 수정하세요.",
                details={"id": str(clash)},
            )
    row = ViewRestriction(
        type_id=object_type.id,
        kind=body.kind,
        key=key,
        values=values,
        workspace_ids=[str(one.id) for one in workspaces],
        note=body.note.strip(),
        created_by_id=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        action="view_restriction.create",
        actor=user,
        target_table="view_restrictions",
        target_id=row.id,
        target_label=label_of(object_type, row),
        changes={"after": _state(row, workspaces)},
    )
    return row


def update(
    db: Session,
    user: User,
    row: ViewRestriction,
    *,
    values: list[str] | None,
    workspaces: list[str] | None,
    note: str | None,
) -> ViewRestriction:
    object_type = db.get(ObjectType, row.type_id)
    if object_type is None:  # 타입을 지우면 규칙도 지워진다(CASCADE) — 그새 지운 경우.
        raise NotFound(code("ONTOLOGY", 123), "규칙의 타입이 없습니다.")
    before = _state(row, _named(db, row.workspace_ids))
    if values is not None:
        if row.kind != "row":
            raise InvalidValue(code("ONTOLOGY", 119), "값은 값 규칙에만 있습니다.")
        row.values = _row_values(_definition(db, object_type, row.key), values)
    if workspaces is not None:
        row.workspace_ids = [str(one.id) for one in _workspaces(db, workspaces)]
    if note is not None:
        row.note = note.strip()
    db.flush()
    audit.record(
        db,
        action="view_restriction.update",
        actor=user,
        target_table="view_restrictions",
        target_id=row.id,
        target_label=label_of(object_type, row),
        changes={"before": before, "after": _state(row, _named(db, row.workspace_ids))},
    )
    return row


def delete(db: Session, user: User, row: ViewRestriction) -> None:
    object_type = db.get(ObjectType, row.type_id)
    audit.record(
        db,
        action="view_restriction.delete",
        actor=user,
        target_table="view_restrictions",
        target_id=row.id,
        target_label=label_of(object_type, row) if object_type else str(row.id),
        changes={"before": _state(row, _named(db, row.workspace_ids))},
    )
    db.delete(row)
    db.flush()


def find(db: Session, rule_id: uuid.UUID) -> ViewRestriction:
    row = db.get(ViewRestriction, rule_id)
    if row is None:
        raise NotFound(code("ONTOLOGY", 123), "열람 제한 규칙을 찾을 수 없습니다.")
    return row


def label_of(object_type: ObjectType, row: ViewRestriction) -> str:
    if row.kind == "type":
        return f"{object_type.slug}"
    if row.kind == "row":
        return f"{object_type.slug}.{row.key} ∈ {{{', '.join(row.values)}}}"
    return f"{object_type.slug}.{row.key}"


def _named(db: Session, ids: list[str]) -> list[Workspace]:
    wanted = []
    for one in ids:
        try:
            wanted.append(uuid.UUID(one))
        except ValueError:
            continue
    if not wanted:
        return []
    return list(db.scalars(select(Workspace).where(Workspace.id.in_(wanted))))


def _state(row: ViewRestriction, workspaces: list[Workspace]) -> dict[str, object]:
    return {
        "kind": row.kind,
        "key": row.key,
        "values": list(row.values or []),
        "workspaces": sorted(one.slug for one in workspaces),
        "note": row.note,
    }
