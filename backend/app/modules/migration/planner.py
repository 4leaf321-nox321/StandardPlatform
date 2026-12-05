"""이관 꾸러미의 계획(ADR 0104) — 받는 쪽에 무엇이 새로 서고 · 고쳐지고 · 그대로인지.

**아무것도 바꾸지 않는다.** 정의는 정의 가져오기의 계획(`ontology/importer.plan`)을 그대로
쓰고, 객체 · 관계 · 문서 · 첨부는 꾸러미를 한 줄씩 읽으며 받는 쪽과 견준다.
적용(`applier.py`)도 같은 판정(아래 `*_decisions`)을 거쳐 쓴다 — 계획과 적용이 다른 규칙을
쓰면 미리 본 것이 들어간 것과 다르다.

## 맞추는 규칙(ADR 0104 §결정 1)

1. 객체 · 관계 · 첨부는 **같은 id** 면 그것을 고친다.
2. id 가 없으면 **같은 타입 · 같은 식별자(key)** — 식별자 범위가 부서인 타입은 **그 부서
   안에서만**(관계는 같은 끝 · 종류 · 기간, 첨부는 같은 주인 · 칸 · 내용) — 를 고치고, 꾸러미
   안의 참조(속성 · 관계 · 문서 · 장표)를 그 id 로 옮겨 잇는다(번호 맞춤표 `remap`).
3. 둘 다 없으면 꾸러미의 id 로 새로 만든다.
4. 같은 id 가 **다른 타입**의 객체면 충돌이다 — 충돌은 `errors` 에도 올라 적용을 막는다. 번호로
   맞춘 객체의 식별자를 바꾸면 이 설치의 다른 객체와 겹칠 때, 꾸러미에 같은 번호가 둘일 때,
   원천 잠금(`managed_by`)이 걸린 타입 · 관계 종류에 쓸 때도 충돌이다.

## 「고침」 은 합치기다 — 받는 쪽에만 있는 것은 지우지 않는다

- 속성: 꾸러미에 있는 칸만 꾸러미 값으로, 받는 쪽에만 있는 칸은 그대로(관계 · 장표의 영역도).
- 별칭 · 연도 · 사람이 고친 칸(`human_edits`) · 옛 식별자: 꾸러미의 것을 **더한다**(받는 쪽에만
  있는 것은 남긴다). 같은 별칭의 메모 · 출처는 꾸러미 값, 확인 여부는 둘 중 하나라도 확인이면
  확인.
- 이름 · 식별자 · 설명 · 상태 · 유효 연도 · 문서 본문처럼 값이 하나인 칸은 꾸러미 값(문서의 앞
  본문은 지난 판으로 남는다).
- **소유 부서는 옮기지 않는다** — 이미 있는 객체는 제 부서 그대로다(다르면 수를 경고한다).
  부서 맞춤표는 새로 만드는 객체에만 쓴다.

## 지운 것 · 합쳐진 것은 되살리지 않는다

받는 쪽에서 지운 객체와 같은 번호면 그 객체 · 그 관계 · 문서 · 첨부를 **건너뛴다**(수를 경고).
합쳐져 사라진 객체와 같은 번호면 참조를 **이긴 쪽**(`merged_into`, 사슬을 끝까지)으로 옮기고,
이긴 쪽을 진 쪽의 값으로 덮지 않는다(그 객체의 줄 · 문서는 건너뛰고 관계 · 첨부만 이긴 쪽에
잇는다). 받는 쪽에서 지운 첨부도 되살리지 않는다.

## 관계 · 별칭 · 참조 — 받는 쪽이 이미 정한 것을 거스르지 않는다

- 받는 쪽 병합으로 끝이 같아진 선은 잇지 않고, 선 둘이 하나(종류 · 끝 · 기간)로 모이면 꾸러미의
  **앞 줄 하나만** 남긴다(그 선의 번호를 가진 줄이 있으면 그 줄) — 다시 적용해도 값이 오가지
  않는다. 받는 쪽에서 **끊은** 선(무덤)은 되살리지 않는다.
- 새 선은 보통의 잇기와 같은 규칙(개수 제약 · 순환 금지 — `objects.relations`)을 지킬 때만
  잇는다. 어기면 그 선만 건너뛴다(경고) — 판정이 앞서 이을 선까지 보아 계획과 적용의 수가 같다.
- 같은 타입의 다른 객체가 이미 쓰는 별칭은 할 일이 아니다(경고만 — 「고침」 으로 세지 않는다).
  이미 확인된 별칭의 확인 이력은 그대로 둔다.
- 받는 쪽에서 삭제한(건너뛰는) 객체를 가리키는 참조는 뺀다 — 하나만 받는 칸은 비우고, 여럿
  받는 칸은 그 하나를 뺀다. 장표의 주제도 비운다.
- 부서 맞춤 뒤 꾸러미의 새 객체 둘이 같은 자리(전사 범위면 타입 전체, 부서 범위면 그 부서)에
  같은 식별자로 가면 적용을 거절한다(MIGRATION-0016) — 계획은 알 수 있을 때 미리 말한다.

## 지문

미리 본 계획과 적용 직전의 계획이 같은지 — 줄마다 (id · 맞춘 id · 무엇이 되나)와 정의 계획의
지문 · 충돌 · 오류를 흘려 넣어 센다. 받는 쪽이 그 사이 바뀌면 달라져 적용이 거절된다(다시
미리 본다). 부서 맞춤표는 지문에 안 든다 — 사람이 미리 보기를 **본 뒤에** 고르는 것이다.
「고친 때」 는 견주지 않는다(적용이 그것을 적용한 때로 적는다).

## 크기

꾸러미의 객체 · 관계 · 첨부 id 는 임시 표(`mig_package_*`)에 둔다 — 「이 참조가 꾸러미 안을
가리키나」 · 「꾸러미에 같은 번호가 둘인가」 를 DB 가 답한다. 파이썬에 두면 200만 개가 수백
MB 다. 번호 맞춤표는 맞춘 것(대개 적다)만 든다.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import Session

from app.modules.files.models import Attachment
from app.modules.metrics.models import MetricDef
from app.modules.migration import package
from app.modules.objects.documents import MENTION
from app.modules.objects.models import (
    ObjectAlias,
    ObjectDocument,
    ObjectInstance,
    ObjectLink,
    ObjectRelation,
    ObjectRelationTombstone,
    ObjectYear,
)
from app.modules.ontology import importer, planview
from app.modules.ontology.models import ObjectType, RelationType
from app.modules.slides.models import Slide, SlideTemplate
from app.modules.workspaces.models import Workspace
from app.shared import filestore
from app.shared.batches import any_of
from app.shared.errors import AppError, Conflict, code
from app.shared.text import compare_key

Progress = Callable[[str, int, int], None]

#: 한 번에 견주는 줄 수.
BATCH = 1000
#: 결과에 싣는 충돌 줄의 상한 — 나머지는 수로(`conflicts_total`).
CONFLICTS_SHOWN = 200
#: 충돌을 `errors` 에 한 줄씩 올리는 상한 — 넘으면 「외 N건」 한 줄.
CONFLICT_ERRORS_SHOWN = 20
#: 문서 본문의 그림 자리(`photo:<첨부 id>`) — 첨부 번호를 옮길 때.
PHOTO = re.compile(r"photo:([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})")
#: 꾸러미의 id 를 두는 임시 표(트랜잭션이 끝나면 사라진다) — 객체 · 관계 · 첨부.
IDS_TABLE = "mig_package_ids"
RELATION_IDS_TABLE = "mig_package_relation_ids"
ATTACHMENT_IDS_TABLE = "mig_package_attachment_ids"
#: 새로 만들 객체의 (타입, 식별자, 꾸러미 부서) — 꾸러미 안에서 같은 식별자가 같은 자리로 가나.
CREATE_KEYS_TABLE = "mig_create_keys"
#: 판정 중에 「남길」 관계의 정체(종류 · 끝 · 기간)와 새로 이을 선 — 계획과 적용이 같은 것을
#: 본다.
EDGE_KEYS_TABLE = "mig_edge_keys"
NEW_EDGES_TABLE = "mig_new_edges"
#: 합쳐진 객체의 사슬을 따라가는 상한 — 넘으면 (돌고 있는 사슬로 보고) 지운 것으로 친다.
MERGE_CHAIN_MAX = 30


def _quiet(_stage: str, _done: int, _total: int) -> None:
    return None


def parse_uuid(value: Any, where: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise package.damaged(f"{where} 의 id 가 uuid 가 아닙니다: {value!r}") from None


def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# --- 맥락 ---------------------------------------------------------------------------


@dataclass
class TargetType:
    id: uuid.UUID
    slug: str
    label: str
    kind_class: str
    managed_by: str
    key_scope: str


@dataclass
class Context:
    """꾸러미와 받는 쪽에서 한 번 읽어 두는 것."""

    reader: package.Reader
    definitions: dict[str, Any] | None
    #: 타입 slug → {참조 칸 키: 가리키는 타입 slug}(꾸러미의 정의 · 구현한 인터페이스까지).
    ref_keys: dict[str, dict[str, str]]
    #: 관계 종류 slug → {참조 칸 키: 가리키는 타입 slug}.
    relation_ref_keys: dict[str, dict[str, str]]
    type_labels: dict[str, str]
    package_kinds: set[str]
    targets: dict[str, TargetType] = field(default_factory=dict)
    target_slug_of: dict[uuid.UUID, str] = field(default_factory=dict)
    target_kinds: set[str] = field(default_factory=set)
    #: 받는 쪽 관계 종류 slug → 그것을 관리하는 원천(원천 잠금이 걸린 것만).
    kind_owner: dict[str, str] = field(default_factory=dict)
    #: 꾸러미 부서 slug → 이름.
    workspace_names: dict[str, str] = field(default_factory=dict)
    #: 받는 쪽 부서 slug → (id, 활성인가).
    target_workspaces: dict[str, tuple[uuid.UUID, bool]] = field(default_factory=dict)
    #: 받는 쪽 부서 id → slug.
    workspace_slug_of: dict[uuid.UUID, str] = field(default_factory=dict)
    #: 꾸러미 정의의 타입 slug → 식별자 범위 · 관계 종류 slug → (개수 제약, 순환 금지). 정의를
    #: 적용한 **뒤의** 규칙으로 판정한다(꾸러미 정의가 이기고, 없으면 받는 쪽의 것) — 계획과
    #: 적용이 같은 규칙을 본다.
    package_scopes: dict[str, str] = field(default_factory=dict)
    package_rules: dict[str, tuple[str, bool]] = field(default_factory=dict)
    kind_rules: dict[str, tuple[str, bool]] = field(default_factory=dict)

    def refresh(self, db: Session) -> None:
        """받는 쪽의 타입 · 관계 종류 — 정의를 적용한 뒤 다시 읽는다."""
        self.targets = {
            row.slug: TargetType(
                row.id,
                row.slug,
                row.label,
                row.kind_class,
                (row.managed_by or "").strip(),
                row.key_scope or "global",
            )
            for row in db.scalars(select(ObjectType))
        }
        self.target_slug_of = {one.id: one.slug for one in self.targets.values()}
        kinds = list(
            db.execute(
                select(
                    RelationType.slug,
                    RelationType.managed_by,
                    RelationType.cardinality,
                    RelationType.acyclic,
                )
            )
        )
        self.target_kinds = {one.slug for one in kinds}
        self.kind_rules = {
            **{one.slug: (str(one.cardinality or ""), bool(one.acyclic)) for one in kinds},
            **self.package_rules,
        }
        self.kind_owner = {
            one.slug: str(one.managed_by).strip()
            for one in kinds
            if (one.managed_by or "").strip()
        }

    def system_slugs(self) -> set[str]:
        return {one.slug for one in self.targets.values() if one.kind_class == "system"}

    def default_workspace(self, slug: str | None) -> uuid.UUID | None:
        """부서 맞춤의 기본 — 같은 slug 의 부서, 없으면 전역(새로 만드는 객체에만 쓴다)."""
        if not slug:
            return None
        found = self.target_workspaces.get(slug)
        return found[0] if found is not None else None

    def key_scope(self, slug: str) -> str:
        """정의를 적용한 뒤의 식별자 범위 — 꾸러미 정의가 이기고, 없으면 받는 쪽의 것."""
        if slug in self.package_scopes:
            return self.package_scopes[slug]
        found = self.targets.get(slug)
        return found.key_scope if found is not None else "global"

    def owner_of_type(self, type_id: uuid.UUID) -> str:
        """받는 쪽 타입의 원천 잠금 — 없으면 빈 글자."""
        slug = self.target_slug_of.get(type_id)
        found = self.targets.get(slug) if slug else None
        return found.managed_by if found is not None else ""


def _refs_of(properties: list[dict[str, Any]], into: dict[str, str]) -> dict[str, str]:
    for one in properties or []:
        if one.get("data_type") == "object_ref" and one.get("key"):
            into[str(one["key"])] = str(one.get("ref_type_slug") or "")
    return into


def load_context(db: Session, reader: package.Reader) -> Context:
    raw = reader.json(package.DEFINITIONS, limit=package.DEFINITIONS_MAX_BYTES)
    definitions = raw if isinstance(raw, dict) else None
    ifaces: dict[str, dict[str, Any]] = {
        str(one.get("slug")): one for one in (definitions or {}).get("interfaces") or []
    }

    def iface_closure(slugs: list[str]) -> list[str]:
        seen: list[str] = []
        todo = list(slugs)
        while todo:
            one = todo.pop()
            if one in seen or one not in ifaces:
                continue
            seen.append(one)
            todo.extend(str(x) for x in ifaces[one].get("extends_slugs") or [])
        return seen

    ref_keys: dict[str, dict[str, str]] = {}
    labels: dict[str, str] = {}
    for one in (definitions or {}).get("types") or []:
        slug = str(one.get("slug"))
        labels[slug] = str(one.get("label") or slug)
        keys: dict[str, str] = {}
        for iface in iface_closure([str(x) for x in one.get("interface_slugs") or []]):
            _refs_of(ifaces[iface].get("properties") or [], keys)
        ref_keys[slug] = _refs_of(one.get("properties") or [], keys)
    relation_keys = {
        str(one.get("slug")): _refs_of(one.get("properties") or [], {})
        for one in (definitions or {}).get("relation_types") or []
    }
    names = reader.json(package.WORKSPACES)
    scopes = {
        str(one.get("slug")): str(one.get("key_scope") or "global")
        for one in (definitions or {}).get("types") or []
        if "key_scope" in one
    }
    rules = {
        str(one.get("slug")): (str(one.get("cardinality") or ""), bool(one.get("acyclic")))
        for one in (definitions or {}).get("relation_types") or []
    }
    context = Context(
        reader=reader,
        definitions=definitions,
        ref_keys=ref_keys,
        relation_ref_keys=relation_keys,
        type_labels=labels,
        package_kinds=set(relation_keys),
        workspace_names={
            str(one.get("slug")): str(one.get("name") or one.get("slug"))
            for one in (names if isinstance(names, list) else [])
            if isinstance(one, dict) and one.get("slug")
        },
        package_scopes=scopes,
        package_rules=rules,
    )
    context.refresh(db)
    rows = list(db.scalars(select(Workspace)))
    context.target_workspaces = {row.slug: (row.id, bool(row.is_active)) for row in rows}
    context.workspace_slug_of = {row.id: row.slug for row in rows}
    return context


def check_head(reader: package.Reader) -> None:
    """원천의 마이그레이션 머리가 **이 코드가 모르는 판**이면 거절한다 — 원천이 더 새
    판이다(받는 쪽에 없는 칸이 있을 수 있다). 같거나 옛 판이면 받는다(준비됨과 같은 규칙,
    `readiness`)."""
    from app import schema_version

    head = str(reader.manifest.source.get("head") or "")
    known = schema_version.known_revisions()
    if head and known and head not in known:
        source = reader.manifest.source
        name = source.get("app_name") or source.get("app_slug") or "?"
        raise Conflict(
            code("MIGRATION", 5),
            f"꾸러미를 내보낸 인스턴스({name} {source.get('version') or ''})가 이 설치보다 새 "
            f"판입니다(마이그레이션 {head}) — "
            "이 설치를 먼저 같은 판 이상으로 갱신한 뒤 다시 가져오세요. 아무것도 바꾸지 "
            "않았습니다.",
            details={"source_head": head, "target_head": schema_version.code_head()},
        )


# --- 번호 맞춤(객체) -------------------------------------------------------------------


@dataclass
class Remaps:
    """꾸러미 번호 → 받는 쪽 번호 — 맞춘 것만(같은 번호는 안 든다)."""

    objects: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    """식별자로 맞춘 것과 합쳐진 것(→ 이긴 쪽)."""
    keyed: set[uuid.UUID] = field(default_factory=set)
    """식별자로 맞춘 꾸러미 객체."""
    merged: set[uuid.UUID] = field(default_factory=set)
    """받는 쪽에서 **합쳐져 사라진** 객체와 같은 번호 — 참조만 이긴 쪽으로, 줄 · 문서는 안
    쓴다."""
    deleted: set[uuid.UUID] = field(default_factory=set)
    """받는 쪽에서 **지운** 객체와 같은 번호 — 그 객체 · 관계 · 문서 · 첨부를 건너뛴다."""
    relations: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    attachments: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    templates: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    conflicted: set[uuid.UUID] = field(default_factory=set)
    """충돌한 꾸러미 객체 — 그 객체의 줄 · 관계 · 문서 · 첨부는 쓰지 않는다."""
    scoped_creates: dict[str, list[tuple[uuid.UUID, str]]] = field(default_factory=dict)
    """식별자 범위가 부서인 타입의 새 객체 가운데 **이 설치에 없는 부서**의 것 — 꾸러미 부서
    slug → [(타입 id, 식별자)]. 적용할 때 부서 맞춤표로 넣을 부서에 같은 식별자가 이미 있으면
    거절한다(`applier.workspace_resolver`)."""

    key_groups: list[tuple[str, str, str, list[str]]] = field(default_factory=list)
    """꾸러미 안에서 같은 식별자로 새로 만들 객체 묶음(`create_key_groups`) — 적용할 때 부서
    맞춤으로 같은 자리에 둘이 가면 거절한다."""
    dup_relations: set[uuid.UUID] = field(default_factory=set)
    """꾸러미에 둘 이상인 관계 번호 — 먼저 한 번 훑어 안다(`scan_ids`)."""
    dup_attachments: set[uuid.UUID] = field(default_factory=set)

    def obj(self, value: uuid.UUID) -> uuid.UUID:
        return self.objects.get(value, value)

    def gone(self, value: uuid.UUID) -> bool:
        """그 꾸러미 객체에 딸린 것(관계 · 문서 · 첨부)을 건너뛰나."""
        return value in self.conflicted or value in self.deleted


@dataclass
class Findings:
    conflicts: list[dict[str, str]] = field(default_factory=list)
    conflicts_total: int = 0
    warnings: list[str] = field(default_factory=list)

    def conflict(self, kind: str, ident: Any, message: str) -> None:
        self.conflicts_total += 1
        if len(self.conflicts) < CONFLICTS_SHOWN:
            self.conflicts.append({"kind": kind, "id": str(ident), "message": message})


def _ensure_ids_tables(db: Session) -> None:
    for table in (IDS_TABLE, RELATION_IDS_TABLE, ATTACHMENT_IDS_TABLE):
        db.execute(
            text(
                f"CREATE TEMPORARY TABLE IF NOT EXISTS {table} (id uuid PRIMARY KEY) "
                "ON COMMIT DROP"
            )
        )
        db.execute(text(f"TRUNCATE {table}"))
    db.execute(
        text(
            f"CREATE TEMPORARY TABLE IF NOT EXISTS {CREATE_KEYS_TABLE} "
            "(type_slug text, key text, workspace text) ON COMMIT DROP"
        )
    )
    db.execute(
        text(
            f"CREATE TEMPORARY TABLE IF NOT EXISTS {EDGE_KEYS_TABLE} "
            "(edge text PRIMARY KEY) ON COMMIT DROP"
        )
    )
    db.execute(
        text(
            f"CREATE TEMPORARY TABLE IF NOT EXISTS {NEW_EDGES_TABLE} (relation text, "
            "src uuid, dst uuid, valid_from date, valid_to date) ON COMMIT DROP"
        )
    )
    for table in (CREATE_KEYS_TABLE, EDGE_KEYS_TABLE, NEW_EDGES_TABLE):
        db.execute(text(f"TRUNCATE {table}"))


def _claim(db: Session, table: str, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """꾸러미의 id 를 임시 표에 둔다 — **이미 있던(꾸러미에 둘 이상인) id** 를 돌려준다."""
    if not ids:
        return set()
    added = set(
        db.scalars(
            text(
                f"INSERT INTO {table} (id) SELECT unnest(CAST(:ids AS uuid[])) "
                "ON CONFLICT DO NOTHING RETURNING id"
            ),
            {"ids": [str(one) for one in ids]},
        )
    )
    twice = {one for one, count in Counter(ids).items() if count > 1}
    return {one for one in ids if one not in added} | twice


def _in_package(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(
        db.scalars(
            text(f"SELECT id FROM {IDS_TABLE} WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": [str(one) for one in ids]},
        )
    )


def _in_target(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """받는 쪽에 **살아 있는** 객체 — 지운 객체는 없는 것으로 친다(그것을 가리키는 관계 · 첨부
    · 참조를 「있는 것」 에 잇지 않는다)."""
    if not ids:
        return set()
    return set(
        db.scalars(
            select(ObjectInstance.id).where(
                any_of(ObjectInstance.id, ids), ObjectInstance.deleted_at.is_(None)
            )
        )
    )


def _in_table(db: Session, table: str, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not ids:
        return set()
    return set(
        db.scalars(
            text(f"SELECT id FROM {table} WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": [str(one) for one in ids]},
        )
    )


def scan_ids(db: Session, ctx: Context, remaps: Remaps, found: Findings) -> None:
    """관계 · 첨부의 꾸러미 번호를 **먼저 한 번** 훑어 임시 표에 둔다 — 판정이 「이 받는 쪽 선
    · 첨부는 꾸러미의 다른 줄의 것인가」 를 묻고(뒤 묶음의 줄까지), 같은 번호가 둘인 줄을
    안다. 판정 도중에 채우면 계획(앞 묶음만 앎)과 적용(다 앎)이 다르게 본다."""
    for prefix, table, dups, what in (
        (package.RELATIONS_DIR, RELATION_IDS_TABLE, remaps.dup_relations, "관계"),
        ("", ATTACHMENT_IDS_TABLE, remaps.dup_attachments, "첨부"),
    ):
        if prefix:
            batches = ctx.reader.batches(prefix, BATCH * 10)
        elif ctx.reader.has(package.ATTACHMENTS):
            batches = _batched(ctx.reader.lines(package.ATTACHMENTS), BATCH * 10)
        else:
            continue
        for batch in batches:
            ids = [parse_uuid(row.get("id"), what) for row in batch]
            for twice in _claim(db, table, ids):
                if twice not in dups:
                    dups.add(twice)
                    found.conflict(
                        "duplicate", twice, f"꾸러미에 같은 번호의 {what}가 둘 이상 있습니다"
                    )


def _batched(rows: Iterator[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _type_owner(db: Session, ctx: Context, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """받는 쪽 객체 → 그 타입의 원천 잠금(걸린 것만)."""
    if not ids or not any(one.managed_by for one in ctx.targets.values()):
        return {}
    out: dict[uuid.UUID, str] = {}
    for object_id, type_id in db.execute(
        select(ObjectInstance.id, ObjectInstance.type_id).where(any_of(ObjectInstance.id, ids))
    ):
        owner = ctx.owner_of_type(type_id)
        if owner:
            out[object_id] = owner
    return out


def match_objects(
    db: Session, ctx: Context, found: Findings, progress: Progress = _quiet
) -> Remaps:
    """첫 바퀴 — 꾸러미 객체마다 받는 쪽의 짝을 찾는다(같은 id → 같은 타입 · 식별자). 꾸러미의
    id 는 임시 표에 둔다."""
    _ensure_ids_tables(db)
    remaps = Remaps()
    claimed: dict[uuid.UUID, uuid.UUID] = {}
    seen = 0
    total = int(sum(int(one.get("lines") or 0) for one in _object_entries(ctx)))
    for batch in ctx.reader.batches(package.OBJECTS_DIR, BATCH):
        ids = [parse_uuid(row.get("id"), "객체") for row in batch]
        for twice in _claim(db, IDS_TABLE, ids):
            if twice not in remaps.conflicted:
                remaps.conflicted.add(twice)
                found.conflict(
                    "duplicate", twice, "꾸러미에 같은 번호의 객체가 둘 이상 있습니다"
                )
        existing = {
            row.id: row
            for row in db.execute(
                select(
                    ObjectInstance.id,
                    ObjectInstance.type_id,
                    ObjectInstance.key,
                    ObjectInstance.owner_workspace_id,
                    ObjectInstance.deleted_at,
                    ObjectInstance.merged_into_id,
                ).where(any_of(ObjectInstance.id, ids))
            )
        }
        keyed: list[tuple[uuid.UUID, dict[str, Any]]] = []
        rekeyed: list[tuple[uuid.UUID, Any, dict[str, Any]]] = []
        merged: dict[uuid.UUID, uuid.UUID] = {}
        for object_id, row in zip(ids, batch, strict=True):
            type_slug = str(row.get("type") or "")
            hit = existing.get(object_id)
            if hit is None:
                if row.get("key") and type_slug in ctx.targets:
                    keyed.append((object_id, row))
                continue
            if hit.merged_into_id is not None:
                merged[object_id] = hit.merged_into_id
                continue
            if hit.deleted_at is not None:
                remaps.deleted.add(object_id)
                continue
            now = ctx.target_slug_of.get(hit.type_id, "?")
            if now != type_slug:
                remaps.conflicted.add(object_id)
                found.conflict(
                    "object_type",
                    object_id,
                    f"같은 번호의 객체가 이 설치에서는 다른 타입({now})입니다 — 꾸러미는 "
                    f"{type_slug}",
                )
                continue
            if row.get("key") and row.get("key") != hit.key:
                rekeyed.append((object_id, hit, row))
        if merged:
            _follow_merges(db, merged, remaps)
        if rekeyed:
            _check_rekeys(db, ctx, rekeyed, remaps, found)
        if keyed:
            _match_keys(db, ctx, keyed, remaps, claimed, found)
        seen += len(batch)
        progress("객체 맞추기", seen, total)
    # 식별자로 맞춘 받는 쪽 번호가 **꾸러미의 다른 객체 번호**면 둘이 한 객체로 간다 — 충돌.
    # (합쳐진 것의 이긴 쪽은 꾸러미에 함께 있어도 된다 — 진 쪽은 줄을 쓰지 않는다.)
    clash = _in_package(db, list({remaps.objects[one] for one in remaps.keyed}))
    for source in sorted(remaps.keyed):
        target = remaps.objects[source]
        if target in clash:
            remaps.conflicted.add(source)
            found.conflict(
                "object_key",
                source,
                f"같은 식별자로 맞춘 이 설치의 객체({target})가 꾸러미의 다른 객체와 번호가 "
                "같습니다",
            )
    return remaps


def _follow_merges(db: Session, merged: dict[uuid.UUID, uuid.UUID], remaps: Remaps) -> None:
    """합쳐져 사라진 객체 → **살아 있는 이긴 쪽**(사슬을 끝까지). 끝이 지운 객체면 지운
    것으로."""
    current = dict(merged)
    for _ in range(MERGE_CHAIN_MAX):
        if not current:
            return
        rows = {
            row.id: row
            for row in db.execute(
                select(
                    ObjectInstance.id, ObjectInstance.deleted_at, ObjectInstance.merged_into_id
                ).where(any_of(ObjectInstance.id, list(set(current.values()))))
            )
        }
        following: dict[uuid.UUID, uuid.UUID] = {}
        for source, winner in current.items():
            row = rows.get(winner)
            if row is None:
                remaps.deleted.add(source)
            elif row.merged_into_id is not None:
                following[source] = row.merged_into_id
            elif row.deleted_at is not None:
                remaps.deleted.add(source)
            else:
                remaps.objects[source] = winner
                remaps.merged.add(source)
        current = following
    remaps.deleted.update(current)


def _check_rekeys(
    db: Session,
    ctx: Context,
    rekeyed: list[tuple[uuid.UUID, Any, dict[str, Any]]],
    remaps: Remaps,
    found: Findings,
) -> None:
    """번호로 맞춘 객체의 식별자를 꾸러미 값으로 바꾸면 **이 설치의 다른 살아 있는 객체와
    겹치나** — 겹치면 충돌(식별자 범위가 부서면 그 객체의 부서 안에서만 — 부서는 옮기지
    않는다)."""
    type_ids = list({hit.type_id for _source, hit, _row in rekeyed})
    keys = list({str(row["key"]) for _source, _hit, row in rekeyed})
    others: dict[tuple[uuid.UUID, str], list[Any]] = {}
    for one in db.execute(
        select(
            ObjectInstance.id,
            ObjectInstance.type_id,
            ObjectInstance.key,
            ObjectInstance.owner_workspace_id,
        ).where(
            any_of(ObjectInstance.type_id, type_ids),
            any_of(ObjectInstance.key, keys),
            ObjectInstance.deleted_at.is_(None),
        )
    ):
        others.setdefault((one.type_id, str(one.key)), []).append(one)
    for source, hit, row in rekeyed:
        scope = ctx.key_scope(ctx.target_slug_of[hit.type_id])
        clash = [
            one
            for one in others.get((hit.type_id, str(row["key"])), [])
            if one.id != hit.id
            and (scope != "workspace" or one.owner_workspace_id == hit.owner_workspace_id)
        ]
        if clash:
            remaps.conflicted.add(source)
            found.conflict(
                "object_key",
                source,
                f"번호로 맞춘 객체의 식별자를 {row['key']} 로 바꾸면 이 설치의 다른 객체"
                f"({clash[0].id})와 겹칩니다",
            )


def _object_entries(ctx: Context) -> list[dict[str, Any]]:
    return [
        entry
        for name, entry in ctx.reader.manifest.entries.items()
        if name.startswith(package.OBJECTS_DIR) and isinstance(entry, dict)
    ]


def _match_keys(
    db: Session,
    ctx: Context,
    keyed: list[tuple[uuid.UUID, dict[str, Any]]],
    remaps: Remaps,
    claimed: dict[uuid.UUID, uuid.UUID],
    found: Findings,
) -> None:
    """id 가 없는 것 — 같은 타입 · 같은 식별자의 살아 있는 객체. **식별자 범위가 부서인 타입은
    새로 만들 때 들어갈 부서 안에서만**(같은 slug 의 부서, 없으면 전역) — 남의 부서의 같은
    식별자는 다른 객체다. 전사 범위에서 여럿이면 같은 부서의 것, 그래도 여럿이면 충돌(짐작으로
    고르지 않는다)."""
    type_ids = list({ctx.targets[str(row["type"])].id for _id, row in keyed})
    keys = list({str(row["key"]) for _id, row in keyed})
    candidates: dict[tuple[uuid.UUID, str], list[Any]] = {}
    for hit in db.execute(
        select(
            ObjectInstance.id,
            ObjectInstance.type_id,
            ObjectInstance.key,
            ObjectInstance.owner_workspace_id,
        ).where(
            any_of(ObjectInstance.type_id, type_ids),
            any_of(ObjectInstance.key, keys),
            ObjectInstance.deleted_at.is_(None),
        )
    ):
        candidates.setdefault((hit.type_id, str(hit.key)), []).append(hit)
    for object_id, row in keyed:
        target_type = ctx.targets[str(row["type"])]
        hits = candidates.get((target_type.id, str(row["key"])), [])
        wanted = ctx.default_workspace(row.get("workspace"))
        if ctx.key_scope(target_type.slug) == "workspace":
            hits = [one for one in hits if one.owner_workspace_id == wanted]
            slug = str(row.get("workspace") or "")
            if not hits and slug and slug not in ctx.target_workspaces:
                remaps.scoped_creates.setdefault(slug, []).append(
                    (target_type.id, str(row["key"]))
                )
        elif len(hits) > 1:
            hits = [one for one in hits if one.owner_workspace_id == wanted]
        if not hits:
            continue
        if len(hits) > 1:
            remaps.conflicted.add(object_id)
            found.conflict(
                "object_key",
                object_id,
                f"{row['type']} 식별자 {row['key']} 의 객체가 이 설치에 여럿입니다 — 어느 "
                "것인지 정할 수 없습니다",
            )
            continue
        target = hits[0].id
        other = claimed.get(target)
        if other is not None:
            remaps.conflicted.add(object_id)
            found.conflict(
                "object_key",
                object_id,
                f"이 설치의 객체 하나({target})에 꾸러미의 객체 둘({other} · {object_id})이 "
                "맞습니다",
            )
            continue
        claimed[target] = object_id
        remaps.objects[object_id] = target
        remaps.keyed.add(object_id)


# --- 다시 쓰기 -----------------------------------------------------------------------


def _dropped(raw: Any, remaps: Remaps) -> bool:
    """받는 쪽에서 **지운** 꾸러미 객체를 가리키는 값인가 — 그 객체는 건너뛰므로 참조도
    뺀다."""
    if not remaps.deleted or not isinstance(raw, str):
        return False
    try:
        return uuid.UUID(raw) in remaps.deleted
    except ValueError:
        return False


def remap_value(raw: Any, remaps: Remaps, dropped: Counter[str] | None = None) -> Any:
    """참조 값을 맞춘 번호로 — 받는 쪽에서 지운 객체를 가리키면 뺀다(하나면 비우고, 여럿이면 그
    하나를 뺀다). `dropped` 에 뺀 수를 센다."""
    if isinstance(raw, list):
        kept = [one for one in raw if not _dropped(one, remaps)]
        if dropped is not None and len(kept) != len(raw):
            dropped["refs"] += len(raw) - len(kept)
        return [remap_value(one, remaps) for one in kept]
    if isinstance(raw, str):
        if _dropped(raw, remaps):
            if dropped is not None:
                dropped["refs"] += 1
            return None
        try:
            found = uuid.UUID(raw)
        except ValueError:
            return raw
        mapped = remaps.objects.get(found)
        return str(mapped) if mapped is not None else raw
    return raw


def remap_properties(
    properties: dict[str, Any],
    keys: dict[str, str],
    remaps: Remaps,
    dropped: Counter[str] | None = None,
) -> dict[str, Any]:
    """참조 칸의 값(상대 id)을 번호 맞춤표로 — 맞춘 것 · 뺄 것이 없으면 그대로."""
    if (not remaps.objects and not remaps.deleted) or not keys:
        return dict(properties)
    return {
        name: remap_value(value, remaps, dropped) if name in keys else value
        for name, value in properties.items()
    }


def ref_ids(properties: dict[str, Any], keys: dict[str, str], skip: set[str]) -> list[str]:
    out: list[str] = []
    for name, target in keys.items():
        if target in skip:
            continue
        value = properties.get(name)
        for one in value if isinstance(value, list) else [value]:
            if isinstance(one, str) and one:
                out.append(one)
    return out


def rewrite_body(body: str, remaps: Remaps) -> str:
    """문서 본문 — 객체 링크(`/o/<타입>/<id>`)와 그림(`photo:<첨부 id>`)의 번호를 맞춘다. id 를
    그대로 두었으므로 맞춘 것이 없으면 본문은 그대로다."""
    out = body.replace("\r\n", "\n")
    if remaps.objects:

        def obj(hit: re.Match[str]) -> str:
            mapped = remaps.objects.get(uuid.UUID(hit.group(2)))
            return f"/o/{hit.group(1)}/{mapped}" if mapped is not None else hit.group(0)

        out = MENTION.sub(obj, out)
    if remaps.attachments:

        def photo(hit: re.Match[str]) -> str:
            mapped = remaps.attachments.get(uuid.UUID(hit.group(1)))
            return f"photo:{mapped}" if mapped is not None else hit.group(0)

        out = PHOTO.sub(photo, out)
    return out


# --- 객체 판정 -----------------------------------------------------------------------


@dataclass
class AliasOp:
    """별칭 하나를 어떻게 — 새로(`alias_id` 없음) · 고침(받는 쪽 별칭의 메모 · 출처 · 확인)."""

    kind: str
    value: str
    source: str
    note: str
    set_verified: bool
    """**이번 적용으로** 확인이 된다 — 확인한 사람 · 때를 적는다. 이미 확인된 별칭은 그 이력을
    그대로 둔다(덮지 않는다)."""
    verified_at: datetime | None
    alias_id: uuid.UUID | None = None


@dataclass
class ObjectDecision:
    source_id: uuid.UUID
    target_id: uuid.UUID
    type_slug: str
    action: str
    """`create` · `update` · `unchanged` · `conflict` · `skip`(지운 것 · 합쳐진 것)."""
    row: dict[str, Any]
    values: dict[str, Any]
    """쓸 값 — 고칠 때는 받는 쪽과 **합친** 값(속성 · 사람이 고친 칸 · 옛 식별자)."""
    workspace_id: uuid.UUID | None
    """새로 만들 때의 소유 부서(이미 있는 객체는 제 부서 그대로)."""
    core: bool = False
    """객체 줄을 쓴다."""
    aliases: list[AliasOp] = field(default_factory=list)
    unchanged_aliases: int = 0
    years: list[int] = field(default_factory=list)
    """더할 연도."""


def _alias_ops(
    wanted: list[dict[str, Any]],
    held: list[Any],
    taken: Callable[[str, str], bool] = lambda _kind, _norm: False,
) -> tuple[list[AliasOp], int, int]:
    """꾸러미의 별칭을 **더한다** — 같은 것(종류 · 비교키)은 메모 · 출처를 꾸러미 값으로,
    확인은 둘 중 하나라도 확인이면 확인(이미 확인된 것은 그 이력 그대로). 받는 쪽에만 있는
    별칭은 그대로 둔다. 같은 타입의 **다른 객체**가 이미 쓰는 별칭(`taken`)은 할 일이 아니다 —
    붙일 수 없으니 「고침」 으로 세지 않는다(다시 적용할 때마다 「고침」 이 되던 것). (할 일,
    그대로인 수, 남이 쓰는 수)."""
    by_norm = {(one.kind, one.norm): one for one in held}
    ops: list[AliasOp] = []
    same = 0
    blocked = 0
    seen: set[tuple[str, str]] = set()
    for one in wanted:
        if not isinstance(one, dict):
            continue
        value = str(one.get("value") or "").strip()[:200]
        if not value:
            continue
        kind = str(one.get("kind") or "alias")[:80]
        norm = compare_key(value)[:200]
        if (kind, norm) in seen:
            continue
        seen.add((kind, norm))
        source = str(one.get("source") or "")[:80]
        note = str(one.get("note") or "")[:200]
        verified = bool(one.get("verified"))
        at = parse_time(one.get("verified_at"))
        hit = by_norm.get((kind, norm))
        if hit is None:
            if taken(kind, norm):
                blocked += 1
                continue
            ops.append(AliasOp(kind, value, source, note, verified, at))
            continue
        becomes = verified and hit.verified_at is None
        if (hit.source, hit.note) == (source, note) and not becomes:
            same += 1
            continue
        ops.append(AliasOp(kind, hit.value, source, note, becomes, at, hit.id))
    return ops, same, blocked


def _record_create_keys(db: Session, ctx: Context, out: list[ObjectDecision]) -> None:
    """새로 만들 객체의 식별자를 적어 둔다 — 꾸러미 안의 두 객체가 같은 자리(전사 범위면 타입
    전체, 부서 범위면 들어갈 부서)에 같은 식별자로 가는지 묶어 본다(`create_key_groups`)."""
    rows = [
        (one.type_slug, str(one.row["key"]), str(one.row.get("workspace") or ""))
        for one in out
        if one.action == "create" and one.row.get("key")
    ]
    if not rows:
        return
    db.execute(
        text(
            f"INSERT INTO {CREATE_KEYS_TABLE} (type_slug, key, workspace) "
            "SELECT * FROM unnest(CAST(:types AS text[]), CAST(:keys AS text[]), "
            "CAST(:spaces AS text[]))"
        ),
        {
            "types": [one[0] for one in rows],
            "keys": [one[1] for one in rows],
            "spaces": [one[2] for one in rows],
        },
    )


def create_key_groups(db: Session, ctx: Context) -> list[tuple[str, str, str, list[str]]]:
    """꾸러미 안에서 같은 식별자로 새로 만들 객체가 둘 이상인 것 — (타입, 식별자, 범위, 꾸러미
    부서들). 대개 없다(원천이 이미 막았다 — 부서 맞춤 · 병합 · 손으로 고친 꾸러미에서
    생긴다)."""
    return [
        (str(row[0]), str(row[1]), ctx.key_scope(str(row[0])), [str(one) for one in row[2]])
        for row in db.execute(
            text(
                f"SELECT type_slug, key, array_agg(workspace ORDER BY workspace) "
                f"FROM {CREATE_KEYS_TABLE} GROUP BY type_slug, key HAVING count(*) > 1"
            )
        )
    ]


def key_clashes(
    groups: list[tuple[str, str, str, list[str]]],
    workspace_of: Callable[[str | None], uuid.UUID | None],
) -> list[str]:
    """그 부서 맞춤으로 넣으면 같은 자리에 같은 식별자가 둘이 되는 것 — 「타입 식별자」
    목록."""
    out: list[str] = []
    for type_slug, key, scope, spaces in groups:
        if scope != "workspace":
            out.append(f"{type_slug} {key}")
            continue
        places = [workspace_of(one or None) for one in spaces]
        if len(set(places)) < len(places):
            out.append(f"{type_slug} {key}")
    return out


def _alias_holders(
    db: Session, ctx: Context, batch: list[dict[str, Any]]
) -> dict[tuple[uuid.UUID, str, str], uuid.UUID]:
    """이 묶음의 별칭(비교키)을 이미 쓰는 받는 쪽 객체 — (타입 id, 종류, 비교키) → 객체 id."""
    type_ids: set[uuid.UUID] = set()
    norms: set[str] = set()
    for row in batch:
        found = ctx.targets.get(str(row.get("type") or ""))
        if found is None:
            continue
        for one in row.get("aliases") or []:
            if isinstance(one, dict) and str(one.get("value") or "").strip():
                type_ids.add(found.id)
                norms.add(compare_key(str(one["value"]).strip()[:200])[:200])
    if not norms:
        return {}
    return {
        (row.type_id, row.kind, row.norm): row.object_id
        for row in db.execute(
            select(
                ObjectAlias.type_id, ObjectAlias.kind, ObjectAlias.norm, ObjectAlias.object_id
            ).where(
                any_of(ObjectAlias.type_id, list(type_ids)),
                any_of(ObjectAlias.norm, list(norms)),
            )
        )
    }


def object_decisions(
    db: Session,
    ctx: Context,
    remaps: Remaps,
    workspace_of: Callable[[str | None], uuid.UUID | None],
    found: Findings | None = None,
    progress: Progress = _quiet,
) -> Iterator[list[ObjectDecision]]:
    """꾸러미 객체마다 무엇이 되나 — `BATCH` 줄씩. `workspace_of` 는 새 객체의 소유 부서.
    `found` 를 주면 꾸러미 밖을 가리키는 참조 · 원천이 잠근 타입 · 부서가 다른 객체 · 지운 것 ·
    합쳐진 것을 거기 적는다(계획)."""
    system = ctx.system_slugs()
    dangling: dict[str, int] = {}
    system_refs: dict[str, int] = {}
    tally = Counter[str]()
    db.execute(text(f"TRUNCATE {CREATE_KEYS_TABLE}"))
    seen = 0
    for batch in ctx.reader.batches(package.OBJECTS_DIR, BATCH):
        sources = [parse_uuid(row.get("id"), "객체") for row in batch]
        targets = [remaps.obj(one) for one in sources]
        now = {
            row.id: row
            for row in db.execute(
                select(
                    ObjectInstance.id,
                    ObjectInstance.type_id,
                    ObjectInstance.key,
                    ObjectInstance.label,
                    ObjectInstance.description,
                    ObjectInstance.status,
                    ObjectInstance.properties,
                    ObjectInstance.owner_workspace_id,
                    ObjectInstance.valid_from_year,
                    ObjectInstance.valid_to_year,
                    ObjectInstance.human_edits,
                    ObjectInstance.previous_keys,
                ).where(any_of(ObjectInstance.id, targets))
            )
        }
        years: dict[uuid.UUID, set[int]] = {}
        for object_id, year in db.execute(
            select(ObjectYear.object_id, ObjectYear.year).where(
                any_of(ObjectYear.object_id, targets)
            )
        ):
            years.setdefault(object_id, set()).add(int(year))
        names: dict[uuid.UUID, list[Any]] = {}
        for alias in db.execute(
            select(
                ObjectAlias.id,
                ObjectAlias.object_id,
                ObjectAlias.kind,
                ObjectAlias.value,
                ObjectAlias.norm,
                ObjectAlias.source,
                ObjectAlias.note,
                ObjectAlias.verified_at,
            ).where(any_of(ObjectAlias.object_id, targets))
        ):
            names.setdefault(alias.object_id, []).append(alias)
        holders = _alias_holders(db, ctx, batch)
        out: list[ObjectDecision] = []
        pointing: dict[str, list[str]] = {}
        for source, target, row in zip(sources, targets, batch, strict=True):
            type_slug = str(row.get("type") or "")
            keys = ctx.ref_keys.get(type_slug, {})
            properties = remap_properties(
                dict(row.get("properties") or {}), keys, remaps, tally
            )
            hit = now.get(target)
            type_id = ctx.targets[type_slug].id if type_slug in ctx.targets else None

            def taken(
                kind: str,
                norm: str,
                mine: uuid.UUID = target,
                held: dict[tuple[uuid.UUID, str, str], uuid.UUID] = holders,
                type_id: uuid.UUID | None = type_id,
            ) -> bool:
                holder = held.get((type_id, kind, norm)) if type_id else None
                return holder is not None and holder != mine

            decision = ObjectDecision(
                source,
                target,
                type_slug,
                "create",
                row,
                {},
                workspace_of(row.get("workspace")),
            )
            out.append(decision)
            if source in remaps.conflicted:
                decision.action = "conflict"
                continue
            if source in remaps.deleted or source in remaps.merged:
                decision.action = "skip"
                tally["deleted" if source in remaps.deleted else "merged"] += 1
                continue
            if type_slug not in ctx.targets and type_slug not in ctx.ref_keys:
                remaps.conflicted.add(source)
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "type",
                        source,
                        f"타입 {type_slug} 이(가) 이 설치에도 꾸러미의 정의에도 없습니다",
                    )
                continue
            if found is not None:
                for name, ref_type in keys.items():
                    label = f"{type_slug}.{name}"
                    if ref_type in system:
                        if properties.get(name):
                            system_refs[label] = system_refs.get(label, 0) + 1
                        continue
                    for value in ref_ids(properties, {name: ref_type}, set()):
                        pointing.setdefault(value, []).append(label)
            wanted_years = {int(one) for one in row.get("years") or []}
            fixed = {
                "key": row.get("key") or None,
                "label": str(row.get("label") or ""),
                "description": str(row.get("description") or ""),
                "status": str(row.get("status") or "active"),
                "valid_from_year": row.get("valid_from_year"),
                "valid_to_year": row.get("valid_to_year"),
            }
            if hit is None:
                decision.values = {
                    **fixed,
                    "properties": properties,
                    "human_edits": dict(row.get("human_edits") or {}),
                    "previous_keys": list(row.get("previous_keys") or []),
                }
                decision.core = True
                decision.aliases, _same, held = _alias_ops(
                    list(row.get("aliases") or []), [], taken
                )
                tally["alias_held"] += held
                decision.years = sorted(wanted_years)
                continue
            # **합친다** — 꾸러미에 있는 칸은 꾸러미 값, 받는 쪽에만 있는 것은 그대로.
            stored_props = dict(hit.properties or {})
            stored_edits = dict(hit.human_edits or {})
            stored_keys = list(hit.previous_keys or [])
            merged_keys = stored_keys + [
                one for one in row.get("previous_keys") or [] if one not in stored_keys
            ]
            decision.values = {
                **fixed,
                "properties": {**stored_props, **properties},
                "human_edits": {**stored_edits, **dict(row.get("human_edits") or {})},
                "previous_keys": merged_keys,
            }
            stored = {
                "key": hit.key or None,
                "label": hit.label,
                "description": hit.description or "",
                "status": hit.status,
                "valid_from_year": hit.valid_from_year,
                "valid_to_year": hit.valid_to_year,
                "properties": stored_props,
                "human_edits": stored_edits,
                "previous_keys": stored_keys,
            }
            decision.workspace_id = hit.owner_workspace_id
            decision.core = stored != decision.values
            decision.aliases, decision.unchanged_aliases, held = _alias_ops(
                list(row.get("aliases") or []), names.get(target, []), taken
            )
            tally["alias_held"] += held
            decision.years = sorted(wanted_years - years.get(target, set()))
            changed = decision.core or bool(decision.aliases) or bool(decision.years)
            decision.action = "update" if changed else "unchanged"
            if found is not None:
                mine = str(row.get("workspace") or "") or None
                theirs = (
                    ctx.workspace_slug_of.get(hit.owner_workspace_id)
                    if hit.owner_workspace_id
                    else None
                )
                if mine != theirs:
                    tally["owner"] += 1
            managed = ctx.targets.get(type_slug)
            if decision.action != "unchanged" and managed is not None and managed.managed_by:
                remaps.conflicted.add(source)
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "managed",
                        source,
                        f"{managed.label}은(는) {managed.managed_by} 가 관리하는(원천 잠금) "
                        "타입이라 이관으로 수정하지 않습니다 — 원천에서 받거나 원천 잠금을 "
                        "해제하세요",
                    )
        _record_create_keys(db, ctx, out)
        for one in out:
            # 새로 만들 객체도 원천 잠금 타입이면 충돌이다(위는 이미 있는 객체만 본다).
            managed = ctx.targets.get(one.type_slug)
            if one.action == "create" and managed is not None and managed.managed_by:
                remaps.conflicted.add(one.source_id)
                one.action = "conflict"
                if found is not None:
                    found.conflict(
                        "managed",
                        one.source_id,
                        f"{managed.label}은(는) {managed.managed_by} 가 관리하는(원천 잠금) "
                        "타입이라 이관으로 만들지 않습니다",
                    )
        if found is not None and pointing:
            texts = [one for one in pointing if _is_uuid(one)]
            parsed = [uuid.UUID(one) for one in texts]
            known = _in_package(db, parsed) | _in_target(db, parsed)
            for ref_text, ref_id in zip(texts, parsed, strict=True):
                if ref_id not in known:
                    for label in pointing[ref_text]:
                        dangling[label] = dangling.get(label, 0) + 1
        seen += len(batch)
        progress("객체 견주기", seen, 0)
        yield out
    if found is not None:
        for label, count in sorted(dangling.items()):
            found.warnings.append(
                f"{label}: 꾸러미에도 이 설치에도 없는 객체를 가리키는 값 {count:,}개 — "
                "그대로 옮깁니다(끊긴 참조로 보입니다)"
            )
        for label, count in sorted(system_refs.items()):
            found.warnings.append(
                f"{label}: 원 표(부서 · 계정)를 가리키는 값 {count:,}개는 id 그대로 옮깁니다 "
                "— 이 설치의 부서 · 계정과 id 가 다르면 끊깁니다"
            )
        if tally["deleted"]:
            found.warnings.append(
                f"이 설치에서 삭제한 객체와 같은 번호 {tally['deleted']:,}개는 되살리지 않고 "
                "건너뜁니다(그 객체의 관계 · 문서 · 첨부도)"
            )
        if tally["merged"]:
            found.warnings.append(
                f"이 설치에서 병합된 객체와 같은 번호 {tally['merged']:,}개는 남은 객체를 "
                "수정하지 않고, 그것을 가리키는 참조 · 관계 · 첨부만 남은 객체로 연결합니다"
            )
        if tally["refs"]:
            found.warnings.append(
                f"이 설치에서 삭제한 객체를 가리키는 참조 값 {tally['refs']:,}개는 "
                "뺍니다(하나만 "
                "받는 칸은 비웁니다)"
            )
        if tally["alias_held"]:
            found.warnings.append(
                f"별칭 {tally['alias_held']:,}개는 같은 타입의 다른 객체가 이미 쓰고 있어 "
                "추가하지 않습니다"
            )
        if tally["owner"]:
            found.warnings.append(
                f"이미 있는 객체 {tally['owner']:,}개는 이 설치의 소유 부서가 꾸러미와 "
                "다릅니다 — 소유 부서는 그대로 둡니다"
            )


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


# --- 관계 판정 -----------------------------------------------------------------------


@dataclass
class RelationDecision:
    source_id: uuid.UUID
    target_id: uuid.UUID
    action: str
    row: dict[str, Any]
    src: uuid.UUID
    dst: uuid.UUID
    properties: dict[str, Any]
    """쓸 속성 — 고칠 때는 받는 쪽과 **합친** 값."""
    valid_from: date | None
    valid_to: date | None


_RELATION_COLUMNS = (
    ObjectRelation.id,
    ObjectRelation.src_object_id,
    ObjectRelation.dst_object_id,
    ObjectRelation.relation,
    ObjectRelation.valid_from,
    ObjectRelation.valid_to,
    ObjectRelation.properties,
    ObjectRelation.evidence_note,
    ObjectRelation.pinned_revision,
    ObjectRelation.pinned_at,
)


def _edge_key(
    kind: str, src: uuid.UUID, dst: uuid.UUID, vf: date | None, vt: date | None
) -> str:
    return f"{kind}|{src}|{dst}|{vf or ''}|{vt or ''}"


def _claim_edges(db: Session, keys: list[str]) -> set[str]:
    """남길 선의 정체(종류 · 끝 · 기간)를 차례로 맡는다 — **이미 맡은** 것을 돌려준다(꾸러미의
    앞 줄이 같은 선으로 모였다). 판정마다 처음부터 채우므로 계획과 적용이 같은 줄을 남긴다."""
    if not keys:
        return set()
    added = set(
        db.scalars(
            text(
                f"INSERT INTO {EDGE_KEYS_TABLE} (edge) SELECT unnest(CAST(:keys AS text[])) "
                "ON CONFLICT DO NOTHING RETURNING edge"
            ),
            {"keys": keys},
        )
    )
    return {one for one in keys if one not in added}


def _tombstoned(
    db: Session, wanted: list[tuple[str, uuid.UUID, uuid.UUID, date | None, date | None]]
) -> set[tuple[str, uuid.UUID, uuid.UUID, date | None, date | None]]:
    """받는 쪽에서 **끊은** 선(무덤) — 같은 종류 · 끝 · 기간. 되살리지 않는다."""
    if not wanted:
        return set()
    found: set[tuple[str, uuid.UUID, uuid.UUID, date | None, date | None]] = set()
    for grave in db.execute(
        select(
            ObjectRelationTombstone.relation,
            ObjectRelationTombstone.src_object_id,
            ObjectRelationTombstone.dst_object_id,
            ObjectRelationTombstone.valid_from,
            ObjectRelationTombstone.valid_to,
        ).where(
            tuple_(
                ObjectRelationTombstone.src_object_id,
                ObjectRelationTombstone.dst_object_id,
                ObjectRelationTombstone.relation,
            ).in_([(one[1], one[2], one[0]) for one in wanted])
        )
    ):
        found.add(
            (
                grave.relation,
                grave.src_object_id,
                grave.dst_object_id,
                grave.valid_from,
                grave.valid_to,
            )
        )
    return found


#: 선의 무리 — 받는 쪽의 선과 이 판정이 새로 이을 선(계획에서는 아직 표에 없다).
_EDGES_SQL = f"""
    SELECT src_object_id AS src, dst_object_id AS dst, valid_from, valid_to
      FROM object_relations WHERE relation = :rel
    UNION ALL
    SELECT src, dst, valid_from, valid_to FROM {NEW_EDGES_TABLE} WHERE relation = :rel
"""


def _edge_rule(
    db: Session,
    kind: str,
    rules: tuple[str, bool],
    src: uuid.UUID,
    dst: uuid.UUID,
    valid_from: date | None,
    valid_to: date | None,
) -> str:
    """새 선이 **보통의 잇기와 같은 규칙**(`objects.relations.require_cardinality` ·
    `require_no_cycle`)을 지키나 — 어기면 그 까닭, 지키면 빈 글자. 받는 쪽의 선에 더해 이
    판정이 앞서 이을 선(`NEW_EDGES_TABLE`)까지 본다 — 계획(아직 안 넣음)과 적용(넣는 중)이
    같은 답을 낸다. 기간이 빈 끝은 열린 끝이다(배제 제약과 같은 뜻)."""
    cardinality, acyclic = rules
    period = {"rel": kind, "vf": valid_from, "vt": valid_to}
    overlap = "daterange(valid_from, valid_to, '[)') && daterange(:vf, :vt, '[)')"
    for end, limited in (
        ("src", cardinality in ("one_to_one", "many_to_one")),
        ("dst", cardinality in ("one_to_one", "one_to_many")),
    ):
        if not limited:
            continue
        mine = src if end == "src" else dst
        busy = db.scalar(
            text(f"SELECT 1 FROM ({_EDGES_SQL}) e WHERE e.{end} = :me AND {overlap} LIMIT 1"),
            {**period, "me": mine},
        ) or db.scalar(
            select(ObjectLink.id).where(
                ObjectLink.relation == kind,
                (ObjectLink.src_id if end == "src" else ObjectLink.dst_id) == mine,
            )
        )
        if busy:
            side = "출발" if end == "src" else "도착"
            return f"개수 제약({cardinality}) — {side} 쪽에 이미 선이 있습니다"
    if acyclic:
        if src == dst:
            return "자기 자신과는 이을 수 없습니다(순환 금지)"
        loop = db.scalar(
            text(f"""
                WITH RECURSIVE every AS ({_EDGES_SQL}),
                walk(id) AS (
                    SELECT dst FROM every WHERE src = :dst
                    UNION
                    SELECT e.dst FROM every e JOIN walk w ON e.src = w.id
                )
                SELECT 1 FROM walk WHERE id = :src LIMIT 1
            """),
            {**period, "src": src, "dst": dst},
        )
        if loop:
            return "이으면 순환이 생깁니다"
    return ""


def relation_decisions(
    db: Session,
    ctx: Context,
    remaps: Remaps,
    found: Findings | None = None,
    progress: Progress = _quiet,
) -> Iterator[list[RelationDecision]]:
    """관계마다 — 같은 id, 아니면 같은 끝 · 종류 · 기간의 선. 같은 id 가 다른 선이면 충돌, 원천
    잠금이 걸린 관계 종류에 쓰면 충돌. 끝이 지운 객체 · 충돌한 객체면 건너뛰고, 병합된 객체면
    남은 객체로 잇는다.

    병합으로 끝이 옮겨 와 **선 둘이 하나로 모이면 꾸러미의 앞 줄 하나만** 남기고(번호로 맞은
    줄이 있으면 그것), 끝이 같아진 선(자기 자신으로 가는 선)은 건너뛴다. 받는 쪽에서 끊은 선은
    되살리지 않고, 새 선은 보통의 잇기와 같은 규칙(개수 제약 · 순환)을 지킬 때만 잇는다 —
    어기면 그 선만 건너뛴다(경고). 판정마다 임시 표를 처음부터 채워 계획과 적용이 같은 줄을
    남긴다."""
    db.execute(text(f"TRUNCATE {EDGE_KEYS_TABLE}"))
    db.execute(text(f"TRUNCATE {NEW_EDGES_TABLE}"))
    tally = Counter[str]()
    seen = 0
    for batch in ctx.reader.batches(package.RELATIONS_DIR, BATCH):
        sources = [parse_uuid(row.get("id"), "관계") for row in batch]
        ends_raw = [
            (parse_uuid(row.get("src"), "관계 끝"), parse_uuid(row.get("dst"), "관계 끝"))
            for row in batch
        ]
        every = list({one for pair in ends_raw for one in pair})
        alive = _in_package(db, every) | _in_target(db, [remaps.obj(one) for one in every])
        by_id = {
            row.id: row
            for row in db.execute(
                select(*_RELATION_COLUMNS).where(any_of(ObjectRelation.id, sources))
            )
        }
        wanted = [
            (remaps.obj(src), remaps.obj(dst), str(row.get("relation") or ""))
            for (src, dst), row, rid in zip(ends_raw, batch, sources, strict=True)
            if rid not in by_id
        ]
        by_edge: dict[tuple[uuid.UUID, uuid.UUID, str], list[Any]] = {}
        if wanted:
            for edge_hit in db.execute(
                select(*_RELATION_COLUMNS).where(
                    tuple_(
                        ObjectRelation.src_object_id,
                        ObjectRelation.dst_object_id,
                        ObjectRelation.relation,
                    ).in_(wanted)
                )
            ):
                by_edge.setdefault(
                    (edge_hit.src_object_id, edge_hit.dst_object_id, edge_hit.relation), []
                ).append(edge_hit)
        # 받는 쪽 선 가운데 **꾸러미의 다른 줄의 번호**인 것 — 그 줄이 맡는다(번호가 먼저다).
        owned = _in_table(
            db, RELATION_IDS_TABLE, [one.id for group in by_edge.values() for one in group]
        )
        out: list[RelationDecision] = []
        for rid, (src_raw, dst_raw), row in zip(sources, ends_raw, batch, strict=True):
            kind = str(row.get("relation") or "")
            src, dst = remaps.obj(src_raw), remaps.obj(dst_raw)
            keys = ctx.relation_ref_keys.get(kind, {})
            properties = remap_properties(dict(row.get("properties") or {}), keys, remaps)
            valid_from = parse_date(row.get("valid_from"))
            valid_to = parse_date(row.get("valid_to"))
            decision = RelationDecision(
                rid, rid, "create", row, src, dst, properties, valid_from, valid_to
            )
            out.append(decision)
            if rid in remaps.dup_relations:
                decision.action = "conflict"
                continue
            if (
                remaps.gone(src_raw)
                or remaps.gone(dst_raw)
                or (src_raw not in alive and src not in alive)
                or (dst_raw not in alive and dst not in alive)
                or (kind not in ctx.package_kinds and kind not in ctx.target_kinds)
            ):
                decision.action = "skip"
                tally["skipped"] += 1
                continue
            if src == dst and src_raw != dst_raw:
                # 병합으로 끝이 같아졌다 — 병합이 그런 선을 지우듯 잇지 않는다.
                decision.action = "skip"
                tally["self"] += 1
                continue
            hit: Any = by_id.get(rid)
            if hit is not None and (
                hit.src_object_id != src or hit.dst_object_id != dst or hit.relation != kind
            ):
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "relation",
                        rid,
                        f"같은 번호의 관계가 이 설치에서는 다른 선입니다({hit.relation})",
                    )
                continue
            collapsed = False
            if hit is None:
                for one in by_edge.get((src, dst, kind), []):
                    if one.valid_from == valid_from and one.valid_to == valid_to:
                        if one.id in owned and one.id != rid:
                            collapsed = True  # 그 선은 제 번호의 줄이 맡는다
                        else:
                            hit = one
                        break
            if collapsed or _claim_edges(
                db, [_edge_key(kind, src, dst, valid_from, valid_to)]
            ):
                decision.action = "skip"
                tally["collapsed"] += 1
                continue
            if hit is not None:
                if hit.id != rid:
                    remaps.relations[rid] = hit.id
                    decision.target_id = hit.id
                stored = dict(hit.properties or {})
                decision.properties = {**stored, **properties}
                pinned = row.get("pinned_revision"), parse_time(row.get("pinned_at"))
                same = (
                    decision.properties == stored
                    and (hit.evidence_note or "") == str(row.get("evidence_note") or "")
                    and hit.valid_from == valid_from
                    and hit.valid_to == valid_to
                    # 고정이 비어 온 선은 받는 쪽 트리거가 박은 것을 그대로 둔다(견주지
                    # 않는다).
                    and (
                        pinned == (None, None)
                        or (hit.pinned_revision, hit.pinned_at) == pinned
                    )
                )
                decision.action = "unchanged" if same else "update"
            else:
                if _tombstoned(db, [(kind, src, dst, valid_from, valid_to)]):
                    decision.action = "skip"
                    tally["cut"] += 1
                    continue
                rules = ctx.kind_rules.get(kind, ("", False))
                why = (
                    _edge_rule(db, kind, rules, src, dst, valid_from, valid_to)
                    if rules[0] in ("one_to_one", "many_to_one", "one_to_many") or rules[1]
                    else ""
                )
                if why:
                    decision.action = "skip"
                    tally["rule"] += 1
                    if found is not None and tally["rule"] <= 5:
                        found.warnings.append(f"관계 {rid}({kind}): 잇지 않습니다 — {why}")
                    continue
            owner = ctx.kind_owner.get(kind)
            if decision.action != "unchanged" and owner:
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "managed",
                        rid,
                        f"관계 종류 {kind} 는 {owner} 가 관리하는(원천 잠금) 종류라 이관으로 "
                        "연결하거나 수정하지 않습니다",
                    )
                continue
            if decision.action == "create":
                db.execute(
                    text(
                        f"INSERT INTO {NEW_EDGES_TABLE} (relation, src, dst, valid_from, "
                        "valid_to) VALUES (:rel, :src, :dst, :vf, :vt)"
                    ),
                    {"rel": kind, "src": src, "dst": dst, "vf": valid_from, "vt": valid_to},
                )
        seen += len(batch)
        progress("관계 견주기", seen, 0)
        yield out
    if found is not None:
        for name, message in (
            ("skipped", "끝 객체나 관계 종류가 없거나, 끝이 삭제 · 충돌한 객체라 건너뜁니다"),
            ("self", "병합으로 양끝이 같은 객체가 되어 잇지 않습니다"),
            (
                "collapsed",
                "병합 · 식별자 맞춤으로 다른 줄과 같은 선(종류 · 끝 · 기간)이 되어 앞 줄 "
                "하나만 "
                "남깁니다",
            ),
            ("cut", "이 설치에서 끊은 선이라 되살리지 않습니다"),
            ("rule", "개수 제약 · 순환 금지를 어겨 잇지 않습니다"),
        ):
            if tally[name]:
                found.warnings.append(f"관계 {tally[name]:,}개는 {message}")


# --- 첨부 판정 -----------------------------------------------------------------------


@dataclass
class AttachmentDecision:
    source_id: uuid.UUID
    target_id: uuid.UUID
    action: str
    row: dict[str, Any]
    owner_id: uuid.UUID
    entry: str | None
    """꾸러미 안의 파일 본체 항목 — 없으면 받는 쪽 저장소에 같은 내용이 있어야 한다."""
    restore: bool = False
    """받는 쪽 저장소에서 본체가 사라진 첨부 — 꾸러미의 본체로 되살린다."""


def stored_path(sha: str) -> str:
    """내용 주소의 상대 경로 — `filestore._path_for` 와 같은 모양."""
    return f"{sha[:2]}/{sha[2:4]}/{sha}"


def attachment_decisions(
    db: Session,
    ctx: Context,
    remaps: Remaps,
    found: Findings | None = None,
    progress: Progress = _quiet,
) -> Iterator[list[AttachmentDecision]]:
    """첨부마다 — 같은 id, 아니면 같은 주인 · 칸 · 내용(sha256). 받는 쪽에서 지운 첨부는
    되살리지 않는다. 본체가 꾸러미에도 받는 쪽 저장소에도 없으면 건너뛴다. 받는 쪽 저장소에서
    본체만 사라진 첨부는 꾸러미의 본체로 되살린다."""
    if not ctx.reader.has(package.ATTACHMENTS):
        return
    tally = Counter[str]()
    claimed: dict[uuid.UUID, uuid.UUID] = {
        target: source for source, target in remaps.attachments.items()
    }
    """받는 쪽 첨부 → 그것에 맞춘 꾸러미 첨부 — 같은 내용의 첨부가 꾸러미에 둘이면 둘째는 새로
    만든다. 계획 때 맞춘 것(적용은 그 맞춤표로 다시 돈다)에서 시작한다."""

    def flush(rows: list[dict[str, Any]]) -> list[AttachmentDecision]:
        sources = [parse_uuid(row.get("id"), "첨부") for row in rows]
        owners_raw = [parse_uuid(row.get("owner_id"), "첨부 주인") for row in rows]
        mapped = [remaps.obj(one) for one in owners_raw]
        alive = _in_package(db, owners_raw) | _in_target(db, mapped)
        locked = _type_owner(db, ctx, mapped)
        by_id = {
            one.id: one
            for one in db.execute(
                select(
                    Attachment.id,
                    Attachment.owner_table,
                    Attachment.owner_id,
                    Attachment.owner_field,
                    Attachment.sha256,
                    Attachment.original_name,
                    Attachment.content_type,
                    Attachment.relative_path,
                    Attachment.deleted_at,
                ).where(any_of(Attachment.id, sources))
            )
        }
        by_content: dict[tuple[uuid.UUID, str | None, str], list[Any]] = {}
        for one in db.execute(
            select(
                Attachment.id,
                Attachment.owner_id,
                Attachment.owner_field,
                Attachment.sha256,
                Attachment.original_name,
                Attachment.content_type,
                Attachment.relative_path,
            )
            .where(
                Attachment.owner_table == "objects",
                any_of(Attachment.owner_id, list(set(mapped))),
                Attachment.deleted_at.is_(None),
            )
            .order_by(Attachment.created_at, Attachment.id)
        ):
            by_content.setdefault((one.owner_id, one.owner_field, one.sha256), []).append(one)
        owned = _in_table(
            db,
            ATTACHMENT_IDS_TABLE,
            [one.id for group in by_content.values() for one in group],
        )
        out: list[AttachmentDecision] = []
        for aid, owner_raw, owner, row in zip(sources, owners_raw, mapped, rows, strict=True):
            sha = str(row.get("sha256") or "")
            field_key = row.get("owner_field")
            decision = AttachmentDecision(aid, aid, "create", row, owner, ctx.reader.file(sha))
            out.append(decision)
            if aid in remaps.dup_attachments:
                decision.action = "conflict"  # `scan_ids` 가 충돌로 적었다
                continue
            if (
                row.get("owner_table") != "objects"
                or remaps.gone(owner_raw)
                or (owner_raw not in alive and owner not in alive)
                or not package.SHA256.match(sha)
            ):
                decision.action = "skip"
                tally["skipped"] += 1
                continue
            hit = by_id.get(aid)
            if hit is not None:
                if hit.deleted_at is not None:
                    decision.action = "skip"
                    tally["deleted"] += 1
                    continue
                if hit.sha256 != sha or hit.owner_table != "objects" or hit.owner_id != owner:
                    decision.action = "conflict"
                    if found is not None:
                        found.conflict(
                            "attachment",
                            aid,
                            "같은 번호의 첨부가 이 설치에서는 다른 파일 · 다른 주인입니다",
                        )
                    continue
                same = (
                    hit.owner_field == field_key
                    and hit.original_name == row.get("original_name")
                    and hit.content_type == row.get("content_type")
                )
                decision.action = "unchanged" if same else "update"
                _restore(decision, hit.relative_path, tally)
            else:
                for one in by_content.get((owner, field_key, sha), []):
                    # 꾸러미의 **다른 첨부 번호**인 받는 쪽 첨부는 그 줄이 맡는다(번호가
                    # 먼저다 — 뒤 묶음의 줄이어도, `scan_ids`).
                    if one.id in owned and one.id != aid:
                        continue
                    if claimed.get(one.id, aid) == aid:
                        claimed[one.id] = aid
                        remaps.attachments[aid] = one.id
                        decision.target_id = one.id
                        same = one.original_name == row.get(
                            "original_name"
                        ) and one.content_type == row.get("content_type")
                        decision.action = "unchanged" if same else "update"
                        _restore(decision, one.relative_path, tally)
                        break
            if (
                decision.action == "create"
                and decision.entry is None
                and filestore.resolve(stored_path(sha)) is None
            ):
                decision.action = "skip"
                tally["no_file"] += 1
                continue
            if decision.action in ("create", "update") and owner in locked:
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "managed",
                        aid,
                        f"첨부의 주인 객체가 {locked[owner]} 가 관리하는(원천 잠금) 타입이라 "
                        "이관으로 첨부하지 않습니다",
                    )
        return out

    seen = 0
    batch: list[dict[str, Any]] = []
    for row in ctx.reader.lines(package.ATTACHMENTS):
        batch.append(row)
        if len(batch) >= BATCH:
            seen += len(batch)
            yield flush(batch)
            batch = []
            progress("첨부 견주기", seen, 0)
    if batch:
        yield flush(batch)
    if found is not None:
        if tally["no_file"]:
            found.warnings.append(
                f"첨부 {tally['no_file']:,}개는 파일 본체가 꾸러미에도 이 설치의 저장소에도 "
                "없어 건너뜁니다"
            )
        if tally["deleted"]:
            found.warnings.append(
                f"이 설치에서 삭제한 첨부와 같은 번호 {tally['deleted']:,}개는 되살리지 않고 "
                "건너뜁니다"
            )
        if tally["restored"]:
            found.warnings.append(
                f"첨부 {tally['restored']:,}개는 이 설치의 저장소에 파일 본체가 없어 꾸러미의 "
                "본체로 되살립니다"
            )
        if tally["lost"]:
            found.warnings.append(
                f"첨부 {tally['lost']:,}개는 이 설치의 저장소에 파일 본체가 없는데 꾸러미에도 "
                "없습니다 — 그대로 둡니다"
            )
        if tally["skipped"]:
            found.warnings.append(
                f"첨부 {tally['skipped']:,}개는 주인 객체가 없거나 삭제 · 충돌한 객체라 "
                "건너뜁니다"
            )


def _restore(decision: AttachmentDecision, relative: str, tally: Counter[str]) -> None:
    """이미 있는 첨부의 본체가 받는 쪽 저장소에 없으면 — 꾸러미에 있으면 되살린다."""
    if filestore.resolve(relative) is not None:
        return
    if decision.entry is None:
        tally["lost"] += 1
        return
    decision.restore = True
    decision.action = "update"
    tally["restored"] += 1


# --- 문서 판정 -----------------------------------------------------------------------


@dataclass
class DocumentDecision:
    object_id: uuid.UUID
    key: str
    action: str
    body: str


def document_decisions(
    db: Session,
    ctx: Context,
    remaps: Remaps,
    found: Findings | None = None,
    progress: Progress = _quiet,
) -> Iterator[list[DocumentDecision]]:
    """문서 칸의 지금 본문 — 본문이 같으면 그대로(판을 올리지 않는다). 주인이 지운 · 합쳐진 ·
    충돌한 객체면 건너뛰고(합쳐진 것은 이긴 쪽 문서를 덮지 않는다), 원천 잠금 타입이면 충돌."""
    skipped = 0
    seen = 0
    for batch in ctx.reader.batches(package.DOCUMENTS_DIR, 200):
        raw_ids = [parse_uuid(row.get("object_id"), "문서") for row in batch]
        mapped = [remaps.obj(one) for one in raw_ids]
        alive = _in_package(db, raw_ids) | _in_target(db, mapped)
        locked = _type_owner(db, ctx, mapped)
        pairs = [
            (object_id, str(row.get("key") or ""))
            for object_id, row in zip(mapped, batch, strict=True)
        ]
        now = {
            (one.object_id, one.key): one.body
            for one in db.execute(
                select(
                    ObjectDocument.object_id, ObjectDocument.key, ObjectDocument.body
                ).where(tuple_(ObjectDocument.object_id, ObjectDocument.key).in_(pairs))
            )
        }
        out: list[DocumentDecision] = []
        for raw, (object_id, key), row in zip(raw_ids, pairs, batch, strict=True):
            body = rewrite_body(str(row.get("body") or ""), remaps)
            decision = DocumentDecision(object_id, key, "create", body)
            out.append(decision)
            if (
                not key
                or remaps.gone(raw)
                or raw in remaps.merged
                or (raw not in alive and object_id not in alive)
            ):
                decision.action = "skip"
                skipped += 1
                continue
            stored = now.get((object_id, key))
            if stored is not None:
                decision.action = "unchanged" if stored == body else "update"
            if decision.action != "unchanged" and object_id in locked:
                decision.action = "conflict"
                if found is not None:
                    found.conflict(
                        "managed",
                        object_id,
                        f"문서 칸 {key} 의 객체가 {locked[object_id]} 가 관리하는(원천 잠금) "
                        "타입이라 이관으로 저장하지 않습니다",
                    )
        seen += len(batch)
        progress("문서 견주기", seen, 0)
        yield out
    if found is not None and skipped:
        found.warnings.append(
            f"문서 {skipped:,}개는 주인 객체가 없거나 삭제 · 병합 · 충돌한 객체라 건너뜁니다"
        )


# --- 덧붙임 판정 ----------------------------------------------------------------------


def _denominator(row: dict[str, Any]) -> str:
    """지표가 가리키는 다른 지표 — 지금은 분모(`spec.denominator.metric`) 하나다(`metrics.spec`
    의 `DenominatorIn`). 지표가 지표를 가리키는 칸이 더 생기면 여기에 더한다."""
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    found = (spec or {}).get("denominator")
    return str(found.get("metric") or "") if isinstance(found, dict) else ""


def metric_order(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """**가리켜지는 지표가 먼저** — 지표를 저장할 때 분모 지표가 이미 있어야 한다
    (`spec._denominator`). slug 차례로 넣던 때는 `svc_rate_uiw` 가 분모 `warranty_units` 보다
    먼저 와 「분모 지표가 없습니다」 로 빠졌다(2026-12-05, 실측 13개 중 12개). 꾸러미 안에서만
    잇는다(밖의 분모는 이미 있어야 하는 것). (차례, 순환에 걸린 slug)."""
    by_slug = {str(row["slug"]): row for row in rows}
    # 제 자신을 가리키면 영영 차례가 안 와 순환으로 남는다.
    waiting = {slug: {_denominator(row)} & set(by_slug) for slug, row in by_slug.items()}
    placed: list[dict[str, Any]] = []
    done: set[str] = set()
    while True:
        ready = [slug for slug in by_slug if slug not in done and waiting[slug] <= done]
        if not ready:
            break
        for slug in ready:
            placed.append(by_slug[slug])
            done.add(slug)
    return placed, sorted(set(by_slug) - done)


def metric_spec(raw: Any) -> Any:
    """지표 정의의 **옮길 수 있는 모양** — 정의 화면 · 저장(`MetricIn` · `MetricPatch`)과 같은
    모양으로 맞춘다. 옛 판이 저장한 정의는 칸이 빠져 있고 저장하면 기본값이 채워져, 날것으로
    견주면 다시 적용할 때마다 「고침」 이었다(실측 13개 중 11개, 2026-12-05). 못 읽는 정의는
    그대로(그 지표는 적용에서 걸린다)."""
    from pydantic import ValidationError

    from app.modules.metrics.spec import MetricSpec

    try:
        return MetricSpec.model_validate(raw or {}).model_dump(mode="json")
    except ValidationError:
        return raw or {}


def metric_definition(
    label: Any,
    description: Any,
    source_type_slug: Any,
    spec: Any,
    interval_hours: Any,
    is_active: Any,
) -> tuple[Any, ...]:
    """지표에서 **견주는 것** — 정의의 칸만(계산 기록 · 셀 수 · 마지막 계산 · 만든 사람 · 때는
    받는 쪽의 것이라 안 본다)."""
    return (
        str(label or ""),
        str(description or ""),
        str(source_type_slug or ""),
        metric_spec(spec),
        int(interval_hours or 0),
        bool(is_active),
    )


def metric_decisions(
    db: Session,
    ctx: Context,
    found: Findings | None = None,
    errors: list[str] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """지표 정의마다 무엇이 되나 — **넣을 차례로**(`metric_order`). 분모 지표가 꾸러미에도 이
    설치에도 없거나(비활성 포함) 원천 타입이 없으면 `skip`(계획이 경고로 말한다 — 적용하다가
    조용히 빠지지 않게). 분모가 서로를 가리키면(순환) 계획의 오류다."""
    raw = ctx.reader.json(package.METRICS)
    if not isinstance(raw, list):
        return []
    rows = [one for one in raw if isinstance(one, dict) and one.get("slug")]
    known = {one.slug: one for one in db.scalars(select(MetricDef))}
    by_slug = {str(row["slug"]): row for row in rows}
    ordered, cyclic = metric_order(rows)
    if cyclic and errors is not None:
        errors.append(
            "지표 정의의 분모가 서로를 가리킵니다(순환): " + ", ".join(cyclic) + " — 넣을 "
            "차례를 정할 수 없어 적용할 수 없습니다"
        )
    skipped: set[str] = set(cyclic)
    out: list[tuple[dict[str, Any], str]] = []
    for row in ordered:
        slug = str(row["slug"])
        hit = known.get(slug)
        action = "create"
        if hit is not None:
            same = metric_definition(
                hit.label,
                hit.description,
                ctx.target_slug_of.get(hit.source_type_id),
                hit.spec,
                hit.interval_hours,
                hit.is_active,
            ) == metric_definition(
                row.get("label"),
                row.get("description"),
                row.get("source_type_slug"),
                row.get("spec"),
                row.get("interval_hours"),
                row.get("is_active", True),
            )
            action = "unchanged" if same else "update"
        why = (
            "" if action == "unchanged" else _metric_blocked(ctx, row, by_slug, known, skipped)
        )
        if why:
            skipped.add(slug)
            out.append((row, "skip"))
            if found is not None:
                found.warnings.append(f"지표 {slug}: 넣지 않습니다 — {why}")
            continue
        out.append((row, action))
    out.extend((by_slug[slug], "skip") for slug in cyclic)
    return out


def _metric_blocked(
    ctx: Context,
    row: dict[str, Any],
    by_slug: dict[str, dict[str, Any]],
    known: dict[str, MetricDef],
    skipped: set[str],
) -> str:
    """그 지표를 세울 수 없는 까닭(없으면 빈 글자) — 적용의 `metrics.services.create` 가
    거절할 것 가운데 계획이 미리 알 수 있는 것."""
    source = str(row.get("source_type_slug") or "")
    if source not in ctx.targets and source not in ctx.ref_keys:
        return f"원천 타입 {source} 이(가) 이 설치에도 꾸러미의 정의에도 없습니다"
    denominator = _denominator(row)
    if not denominator:
        return ""
    if denominator in skipped:
        return f"분모 지표 {denominator} 을(를) 넣지 못합니다"
    carried = by_slug.get(denominator)
    if carried is not None:
        return (
            ""
            if carried.get("is_active", True)
            else f"분모 지표 {denominator} 이(가) 비활성입니다"
        )
    here = known.get(denominator)
    if here is None:
        return f"분모 지표 {denominator} 이(가) 꾸러미에도 이 설치에도 없습니다"
    return "" if here.is_active else f"분모 지표 {denominator} 이(가) 이 설치에서 비활성입니다"


def template_areas(raw: Any) -> Any:
    """장표 틀 영역의 옮길 수 있는 모양 — 틀 저장(`AreaIn`)과 같은 모양으로 맞춰 견준다(옛 판이
    저장한 영역은 기본값 칸이 빠져 있다). 못 읽는 영역은 그대로."""
    from pydantic import ValidationError

    from app.modules.slides.schemas import AreaIn

    try:
        return [AreaIn.model_validate(one).model_dump(mode="json") for one in raw or []]
    except (ValidationError, TypeError):
        return list(raw or [])


def slide_subject(db: Session, row: dict[str, Any], remaps: Remaps) -> uuid.UUID | None:
    """장표의 주제 — 맞춘 번호로, **꾸러미에도 이 설치에도 없는 객체면 비운다**(지운 객체가
    주제였던 장표는 꾸러미에 그 객체가 없다). 비우지 않으면 외래키가 적용을 통째로 무른다."""
    raw = remap_value(row.get("subject_id"), remaps)
    if not raw:
        return None
    subject = parse_uuid(raw, "장표 주제")
    if subject in remaps.deleted:
        return None  # 이 설치에서 삭제한 객체 — 주제 없이 둔다
    known = _in_package(db, [subject]) | _in_target(db, [subject])
    return subject if subject in known else None


def slide_decisions(
    db: Session, ctx: Context, remaps: Remaps, found: Findings | None = None
) -> tuple[list[tuple[dict[str, Any], str]], list[tuple[dict[str, Any], str]]]:
    """장표 틀과 장표 — **틀이 먼저**(장표가 틀을 가리킨다). 틀은 같은 id 로 맞추고, id 가
    없으면
    **같은 이름 · 같은 주제 타입**일 때만 그 틀로 맞춘다(경고로 말한다 — 이름이 같아도 주제
    타입이 다르면 다른 틀이고, 이름이 유일해 새로 만들 수도 없어 건너뛴다). 주제 타입이 없는
    틀, 틀을 넣지 못하는 장표는 `skip`(계획이 경고로 말한다). 장표의 영역 글은 받는 쪽과
    합친다."""
    raw = ctx.reader.json(package.SLIDES)
    if not isinstance(raw, dict):
        return [], []
    templates: list[tuple[dict[str, Any], str]] = []
    by_name = {one.name: one for one in db.scalars(select(SlideTemplate))}
    by_id = {one.id: one for one in by_name.values()}
    usable: set[uuid.UUID] = set(by_id)

    def warn(message: str) -> None:
        if found is not None:
            found.warnings.append(message)

    for row in raw.get("templates") or []:
        if not isinstance(row, dict):
            continue
        tid = parse_uuid(row.get("id"), "장표 틀")
        name = str(row.get("name") or "")
        subject_type = str(row.get("subject_type_slug") or "")
        if subject_type not in ctx.targets and subject_type not in ctx.ref_keys:
            templates.append((row, "skip"))
            warn(
                f"장표 틀 {name}: 넣지 않습니다 — 주제 타입 {subject_type} 이(가) 이 설치에도 "
                "꾸러미의 정의에도 없습니다"
            )
            continue
        hit = by_id.get(tid)
        if hit is None and name in by_name:
            same_name = by_name[name]
            if ctx.target_slug_of.get(same_name.subject_type_id) != subject_type:
                templates.append((row, "skip"))
                warn(
                    f"장표 틀 {name}: 넣지 않습니다 — 이 설치에 같은 이름의 다른 틀(주제 타입 "
                    f"{ctx.target_slug_of.get(same_name.subject_type_id)})이 있습니다"
                )
                continue
            hit = same_name
            remaps.templates[tid] = hit.id
            warn(
                f"장표 틀 {name}: 번호가 다른 이 설치의 같은 이름 · 같은 주제 타입 틀에 "
                "맞춥니다"
            )
        usable.add(tid)
        if hit is None:
            templates.append((row, "create"))
            continue
        same = (
            hit.name == name
            and (hit.description or "") == (row.get("description") or "")
            and ctx.target_slug_of.get(hit.subject_type_id) == subject_type
            and hit.rows == row.get("rows")
            and hit.cols == row.get("cols")
            and template_areas(hit.areas) == template_areas(row.get("areas"))
        )
        templates.append((row, "unchanged" if same else "update"))
    slides: list[tuple[dict[str, Any], str]] = []
    rows = [one for one in raw.get("slides") or [] if isinstance(one, dict)]
    ids = [parse_uuid(one.get("id"), "장표") for one in rows]
    known = {one.id: one for one in db.scalars(select(Slide).where(any_of(Slide.id, ids)))}
    lost = 0
    removed = 0
    for sid, row in zip(ids, rows, strict=True):
        template = parse_uuid(row.get("template_id"), "장표 틀")
        if template not in usable:
            slides.append((row, "skip"))
            warn(
                f"장표 {row.get('title')}: 넣지 않습니다 — 틀({template})이 꾸러미에도 이 "
                "설치에도 없습니다"
            )
            continue
        subject = slide_subject(db, row, remaps)
        if row.get("subject_id") and subject is None:
            lost += 1
        slide = known.get(sid)
        if slide is None:
            slides.append((row, "create"))
            continue
        if slide.deleted_at is not None:
            # 이 설치에서 삭제한 장표 — 되살리지 않는다(객체 · 첨부와 같다).
            slides.append((row, "skip"))
            removed += 1
            continue
        content = dict(slide.content or {})
        same = (
            slide.template_id == remaps.templates.get(template, template)
            and slide.subject_id == subject
            and slide.title == row.get("title")
            and content == {**content, **slide_content(row.get("content") or {}, remaps)}
        )
        slides.append((row, "unchanged" if same else "update"))
    if lost:
        warn(f"장표 {lost:,}개는 주제 객체가 꾸러미에도 이 설치에도 없어 주제 없이 넣습니다")
    if removed:
        warn(f"이 설치에서 삭제한 장표와 같은 번호 {removed:,}개는 되살리지 않고 건너뜁니다")
    return templates, slides


def slide_content(content: dict[str, Any], remaps: Remaps) -> dict[str, Any]:
    """장표의 영역 글 · 고른 기록 — 고른 기록의 번호를 맞춘다."""
    if not remaps.objects:
        return dict(content)
    out: dict[str, Any] = {}
    for key, area in content.items():
        if isinstance(area, dict) and isinstance(area.get("picks"), list):
            out[key] = {**area, "picks": remap_value(area["picks"], remaps)}
        else:
            out[key] = area
    return out


# --- 계획 ---------------------------------------------------------------------------


@dataclass
class Analysis:
    result: dict[str, Any]
    fingerprint: str
    remaps: Remaps
    context: Context
    definitions: importer.Plan | None
    errors: list[str]


def _section() -> dict[str, int]:
    return {"create": 0, "update": 0, "unchanged": 0}


def analyze(db: Session, reader: package.Reader, progress: Progress = _quiet) -> Analysis:
    """계획 — 결과(화면이 읽는 모양) · 지문 · 번호 맞춤표. **아무것도 바꾸지 않는다**(꾸러미
    id 의 임시 표만 — 트랜잭션이 끝나면 사라진다)."""
    check_head(reader)
    ctx = load_context(db, reader)
    digest = hashlib.sha256()

    def mark(*parts: Any) -> None:
        digest.update(json.dumps(parts, ensure_ascii=False, default=str).encode("utf-8"))
        digest.update(b"\n")

    manifest = reader.manifest
    mark("format", manifest.format, manifest.source.get("head"))
    errors: list[str] = []
    found = Findings()

    progress("정의", 0, 0)
    defs_plan: importer.Plan | None = None
    definitions_out: dict[str, Any] | None = None
    if ctx.definitions is not None:
        try:
            defs_plan = importer.plan(db, ctx.definitions, source="", keep_reserved=True)
        except (AppError, ValueError) as caught:
            message = caught.message if isinstance(caught, AppError) else str(caught)
            errors.append(f"정의: {message}")
        else:
            definitions_out = planview.plan_out(
                defs_plan, applied=False, snapshot_id=None
            ).model_dump(mode="json")
            mark("definitions", planview.fingerprint(defs_plan))
            errors.extend(f"정의: {one}" for one in defs_plan.errors)

    remaps = match_objects(db, ctx, found, progress)
    scan_ids(db, ctx, remaps, found)
    counts: dict[str, dict[str, int]] = {
        name: _section() for name in ("objects", "relations", "documents", "attachments")
    }
    per_type: dict[str, dict[str, int]] = {}
    per_workspace: dict[str, int] = {}
    for batch in object_decisions(db, ctx, remaps, ctx.default_workspace, found, progress):
        for one in batch:
            mark("o", one.source_id, one.target_id, one.action)
            if one.row.get("workspace"):
                slug = str(one.row["workspace"])
                per_workspace[slug] = per_workspace.get(slug, 0) + 1
            if one.action not in counts["objects"]:
                continue  # 충돌 · 건너뜀(지운 것 · 병합된 것)은 경고 · 오류가 말한다
            counts["objects"][one.action] += 1
            slot = per_type.setdefault(one.type_slug, _section())
            slot[one.action] += 1
    remaps.key_groups = create_key_groups(db, ctx)
    for clash in key_clashes(remaps.key_groups, ctx.default_workspace)[:10]:
        found.warnings.append(
            f"새로 만들 객체 둘 이상이 같은 자리에 같은 식별자({clash})로 갑니다 — 부서 "
            "맞춤표로 "
            "다른 부서를 선택하지 않으면 적용이 거절됩니다"
        )
    for relation_batch in relation_decisions(db, ctx, remaps, found, progress):
        for edge in relation_batch:
            mark("r", edge.source_id, edge.target_id, edge.action)
            if edge.action in counts["relations"]:
                counts["relations"][edge.action] += 1
    for attachment_batch in attachment_decisions(db, ctx, remaps, found, progress):
        for att in attachment_batch:
            mark("a", att.source_id, att.target_id, att.action)
            if att.action in counts["attachments"]:
                counts["attachments"][att.action] += 1
    for document_batch in document_decisions(db, ctx, remaps, found, progress):
        for doc in document_batch:
            mark("d", doc.object_id, doc.key, doc.action)
            if doc.action in counts["documents"]:
                counts["documents"][doc.action] += 1
    if reader.has(package.METRICS):
        counts["metrics"] = _section()
        for row, action in metric_decisions(db, ctx, found, errors):
            mark("m", row.get("slug"), action)
            if action in counts["metrics"]:
                counts["metrics"][action] += 1
    if reader.has(package.SLIDES):
        counts["slide_templates"] = _section()
        counts["slides"] = _section()
        templates, slides = slide_decisions(db, ctx, remaps, found)
        for row, action in templates:
            mark("t", row.get("id"), action)
            if action in counts["slide_templates"]:
                counts["slide_templates"][action] += 1
        for row, action in slides:
            mark("s", row.get("id"), action)
            if action in counts["slides"]:
                counts["slides"][action] += 1

    workspaces: list[dict[str, Any]] = []
    for slug in sorted(set(ctx.workspace_names) | set(per_workspace)):
        target = ctx.target_workspaces.get(slug)
        workspaces.append(
            {
                "slug": slug,
                "name": ctx.workspace_names.get(slug, slug),
                "objects": per_workspace.get(slug, 0),
                "target": slug if target is not None else None,
            }
        )
        mark("w", slug, target is not None)
        if target is not None and not target[1]:
            found.warnings.append(
                f"부서 {slug} 은(는) 이 설치에서 보관(비활성)된 부서입니다 — 그 부서로 "
                "넣습니다"
            )
    missing = [one["slug"] for one in workspaces if one["target"] is None]
    if missing:
        found.warnings.append(
            "이 설치에 없는 부서: "
            + ", ".join(missing)
            + " — 적용할 때 넣을 부서를 선택합니다"
            "(선택하지 않으면 전역 — 이미 있는 객체는 소유 부서를 옮기지 않습니다)"
        )
    if found.conflicts_total:
        # **충돌은 적용을 막는다** — 화면은 `errors` 만 보고 적용을 막는다.
        for shown in found.conflicts[:CONFLICT_ERRORS_SHOWN]:
            errors.append(f"번호 충돌({shown['kind']}) {shown['id']}: {shown['message']}")
        more = found.conflicts_total - min(found.conflicts_total, CONFLICT_ERRORS_SHOWN)
        if more:
            errors.append(f"번호 충돌 {more:,}건이 더 있습니다 — 「번호 충돌」 표를 보세요")
    for shown in found.conflicts:
        mark("c", shown["kind"], shown["id"])
    mark("errors", errors)
    mark("warnings", found.warnings)
    fingerprint = digest.hexdigest()
    result: dict[str, Any] = {
        "format": manifest.format,
        "source": {
            "app_slug": str(manifest.source.get("app_slug") or ""),
            "app_name": str(manifest.source.get("app_name") or ""),
            "version": str(manifest.source.get("version") or ""),
            "head": str(manifest.source.get("head") or ""),
            "exported_at": str(manifest.source.get("exported_at") or ""),
        },
        "groups": manifest.groups,
        "files": manifest.files,
        "fingerprint": fingerprint,
        "counts": counts,
        "definitions": definitions_out,
        "types": [
            {"slug": slug, "label": ctx.type_labels.get(slug, slug), **slot}
            for slug, slot in per_type.items()
        ],
        "workspaces": workspaces,
        "conflicts": found.conflicts,
        "conflicts_total": found.conflicts_total,
        "warnings": found.warnings,
        "errors": errors,
    }
    progress("계획", 1, 1)
    return Analysis(result, fingerprint, remaps, ctx, defs_plan, errors)
