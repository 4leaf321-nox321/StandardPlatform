"""정의를 통째로 받아 적용한다 — **기계가 만들 때 필요한 셋.**

사람은 타입 하나를 5분에 만들고, 에이전트는 **타입 20개·속성 200개를 5초에**
만든다. 그러면 사람이 만들 때는 없던 것이 필요해진다
([ADR 0005](../../../../docs/adr/0005-온톨로지-메타모델.md)):

    1. 일괄 적용   한 칸씩이면 200번 왕복하고, 중간에 실패하면
                   **반쯤 만들어진 온톨로지가 남는다**
    2. 미리 보기   무엇이 바뀌는지, **그리고 위험한 것**
    3. 되돌리기    감사 로그는 누가 뭘 했는지는 알려 주지만 되돌려 주지 않는다

## 지우지는 않는다

가져오기는 **더하고 고치기만** 한다. 「스키마에 없으니 지운다」 로 만들면, 부분
스키마를 한 번 보낸 날 **그 타입의 객체가 통째로 갈 곳을 잃는다.** 지우기는
사람이 한 건씩 누르는 일로 남긴다 — 그 자리에는 무엇이 걸렸는지 보여 주는
확인 창이 이미 있다.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, Float, Integer, String, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.checks import services as checks
from app.modules.flows import services as flow_services
from app.modules.flows.models import StateFlow
from app.modules.objects import edges as edge_rule
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.ontology import (
    bounded,
    edited,
    interfaces,
    managed,
    quantity,
    restrictions,
    retype,
    revision,
    revived,
    views,
)
from app.modules.ontology.models import (
    ACCEPTS,
    CARDINALITIES,
    DATA_TYPES,
    ENTRY_POLICIES,
    KEY_POLICIES,
    KEY_SCOPES,
    KIND_CLASSES,
    NAV_AUDIENCES,
    TEMPORAL_KINDS,
    USAGES,
    NavGroup,
    ObjectInterface,
    ObjectType,
    OntologySnapshot,
    PropertyDef,
    RelationType,
)
from app.modules.ontology.services import (
    RESERVED_PROPERTY_KEYS,
    InvalidValue,
    group_color,
    group_color_error,
    group_parent_error,
    require_key,
    require_slug,
    reserved_key_message,
    reserved_slug_error,
    system_source_error,
)
from app.shared import audit
from app.shared.errors import Conflict, code

#: 스키마가 담을 수 있는 것. **모르는 것이 오면 거절한다** — 조용히 무시하면
#: 보낸 쪽은 적용된 줄 안다.
TOP_KEYS = {"groups", "interfaces", "types", "relation_types"}

GROUP_FIELDS = {
    "slug",
    "label",
    "icon",
    "audience",
    # 묶음의 색(`#rrggbb`) — 비우면 순서대로 받는다. 색은 타입이 아니라 **묶음**에 준다.
    "color",
    # **상위 묶음** — 사이드바를 두 단계로. 행에는 `parent_id` 가 있어 `_assign` 이 건드리지
    # 않고(`DERIVED`) 아래에서 slug 로 푼다. 뜻의 계층(「개발모델은 제품이다」)은 묶음이 아니라
    # 인터페이스가 말한다(ADR 0006).
    "parent_slug",
    "sort_order",
    "is_active",
}
TYPE_FIELDS = {
    "slug",
    "label",
    "icon",
    "description",
    "sort_order",
    "nav_group_slug",
    "interface_slugs",
    "kind_class",
    "system_source",
    "entry_policy",
    "key_policy",
    "key_scope",
    "temporal_kind",
    "usage",
    # 개정 칸(ADR 0041) — 그 타입의 글자 · 고르기 · 숫자 속성 하나의 키. 계획이 모양을 본다.
    "revision_key",
    # 자료 범위 표지(ADR 0083) — 설치의 말. 가져오는 쪽 설치의 값이 덮인다(정의와 함께 옮긴다).
    "scope",
    "list_view",
    "form_view",
    "detail_view",
    "title_template",
    # 이름 앞에 붙일 값(앞머리, ADR 0088) — 칸 하나. 계획이 그 타입의 칸인지 본다.
    "label_prefix",
    "is_active",
    "core",
    "properties",
}
"""⚠️ `core` 가 여기 있는 이유: 코어로 열 타입이 열 개를 넘는 설치가 있고, 그때 화면에서
하나씩 켜게 하면 열두 번 누르는 동안 하나가 빠진다 — 그리고 **빠진 것은 아무 데도 안
적힌다**(바깥 시스템이 「그 타입이 없다」 를 볼 때까지)."""
PROPERTY_FIELDS = {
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
    "accept",
    "default_value",
    "unique",
    "section",
    "sort_order",
}
INTERFACE_FIELDS = {
    "slug",
    "label",
    "icon",
    "description",
    "sort_order",
    "extends_slugs",
    "list_view",
    "properties",
}
"""인터페이스 — 공통 속성의 묶음(ADR 0006). **타입보다 먼저 읽는다** — 타입이 구현하는
것이 같은 파일에 함께 올 수 있다."""
RELATION_FIELDS = {
    "slug",
    "label",
    "inverse_label",
    "description",
    "directed",
    "transitive",
    "acyclic",
    "cardinality",
    "effectivity",
    # 수량 칸(ADR 0040) — 그 종류의 숫자 관계 속성 하나의 키. 계획이 모양을 본다(`quantity`).
    "quantity_key",
    # 계보의 원천 끝(ADR 0041) — `""` · `src` · `dst`, 방향 있는 종류만.
    "lineage_source",
    "src_type_slugs",
    "dst_type_slugs",
    "sort_order",
    "is_active",
    # 관계 자체에 붙는 값(근거 건수 · 근거 종류 …). 타입의 `properties` 와 같은 모양이고,
    # `_diff` · `_assign` 은 이 키를 건너뛴다(목록이라 칸이 아니다).
    "properties",
}

CHOICES = {
    "audience": NAV_AUDIENCES,
    "kind_class": KIND_CLASSES,
    "entry_policy": ENTRY_POLICIES,
    "key_policy": KEY_POLICIES,
    "key_scope": KEY_SCOPES,
    "temporal_kind": TEMPORAL_KINDS,
    "usage": USAGES,
    "cardinality": CARDINALITIES,
    "lineage_source": revision.SOURCES,
    "data_type": DATA_TYPES,
    "accept": ACCEPTS,
}


@dataclass
class Change:
    kind: str
    """`group` · `interface` · `interface_property` · `type` · `property` · `relation_type`."""
    slug: str
    action: str
    """`create` · `update` · `unchanged`."""
    fields: list[str] = field(default_factory=list)
    via: str = ""
    """이 변경을 부른 인터페이스 — 파일에 없던 타입의 속성이 **인터페이스를 따라** 바뀔 때.
    사람이 「이건 왜 바뀌지」 를 물을 자리다."""
    owner_kind: str = "type"
    """속성(`property`)이면 그 주인이 타입인가 관계 종류인가 — 둘 다 `<주인>.<키>` 로 적혀
    slug 만으로는 못 가른다. 허브 잠금(`_refuse_managed`)이 주인을 찾는 데 쓴다."""


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    """**적용은 되지만 조용히 무언가를 잃는 것.** 사람이 읽고 판단할 자리다."""
    errors: list[str] = field(default_factory=list)
    """적용하면 실패할 것. 하나라도 있으면 안 적용한다."""
    bindings: list[interfaces.Binding] = field(default_factory=list)
    """구현 타입마다 할 일 — 적용이 계획을 **다시 세지 않고** 그대로 옮긴다."""
    retypes: list[retype.Target] = field(default_factory=list)
    """**종류가 바뀌는** 타입 속성 — 파일이 바꾼 것과 인터페이스를 따라 바뀌는 것(ADR 0007).
    적용이 정의를 고친 뒤 저장값을 같은 규칙으로 변환한다."""
    keep_reserved: bool = False
    """플랫폼 칸과 같은 키(`status` …)의 새 속성을 **경고로만** 둔다 — 옛 스냅샷 복원 ·
    허브에서
    받는 정의(코어 구독)는 그 키를 이미 쓰던 정의라 막으면 복원 · 수신이 통째로 멈춘다."""
    in_request: bool = False
    """요청 안에서 센다 — 값이 많은 종류 변경은 값을 훑지 않고(`deferred`), 남은 값 · 경고의
    수는 상한까지만 센다(`bounded`). 작업(묶음 · 코어 구독)은 거짓 — 끝까지 센다."""
    redact_values: bool = False
    """오류 · 경고의 말에 저장값과 객체 이름을 싣지 않고 건수만 싣는다(`retype.HIDDEN_VALUES`)
    — 변환할 수 없는 값 · 겹치는 유일 값과 이름 · 남은 값의 견본. 계획은 그 타입의 저장값을
    가시성 없이 읽으므로, 모든 객체 · 칸을 보지 못하는 사람의 정의 제안(`proposals`)이 켠다."""
    deferred: list[retype.Target] = field(default_factory=list)
    """**값을 훑지 않은** 종류 변경 — 값이 많거나 타입이 커서 요청 안에서 변환하기에 크다
    (`retype.deferral`). 요청 안의 적용은 막고 작업으로 보낸다(`deferred_refusal`)."""
    deferred_why: dict[str, str] = field(default_factory=dict)
    touched: list[edited.Touched] = field(default_factory=list)
    """사람이 읽는 칸(이름 · 설명 · 도움말 · 단위 · 고를 값)을 바꾸는 수정 — 사람이 화면에서
    고친 값을 되돌리는지 계획 끝에 본다(ADR 0115)."""
    """속성 이름 → 미룬 까닭(「값이 있는 객체가 …건을 넘어 」 · 「객체가 …건인 큰 타입이라
    」)."""


def _reject_unknown(payload: dict[str, Any], allowed: set[str], *, what: str) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(f"{what}에 모르는 항목이 있습니다: {', '.join(unknown)}")


def _check_choices(payload: dict[str, Any], *, what: str, errors: list[str]) -> None:
    for name, allowed in CHOICES.items():
        value = payload.get(name)
        if value is not None and value not in allowed:
            errors.append(
                f"{what}: {name} 은 {', '.join(allowed)} 중 하나여야 합니다 ({value})."
            )


def _require_shape(payload: dict[str, Any]) -> None:
    """**본문의 모양부터** — 목록 자리에 글자가, 항목 자리에 숫자가 오면 아래가 `.get` 에서
    터져 500 이었다(`{"types": ["x"]}`, 2026-10-08). 모양이 틀린 본문은 계획을 세울 수 없으니
    오류 목록이 아니라 422 로 거절한다."""

    def wrong(message: str) -> InvalidValue:
        return InvalidValue(code("ONTOLOGY", 92), f"정의의 모양이 틀렸습니다 — {message}")

    if not isinstance(payload, dict):
        raise wrong("최상위는 표(객체)여야 합니다.")
    for name in sorted(TOP_KEYS):
        items = payload.get(name)
        if items is None:
            continue
        if not isinstance(items, list):
            raise wrong(f"{name} 은(는) 목록이어야 합니다.")
        for one in items:
            if not isinstance(one, dict):
                raise wrong(f"{name} 의 항목은 표(객체)여야 합니다: {str(one)[:60]!r}")
            props = one.get("properties")
            if props is None:
                continue
            if not isinstance(props, list) or not all(isinstance(p, dict) for p in props):
                raise wrong(
                    f"{name} {one.get('slug')!r} 의 properties 는 표의 목록이어야 합니다."
                )


#: 목록이어야 하는 칸 — 표의 칸으로는 JSONB 라 모양을 DB 가 안 본다.
LIST_FIELDS = {
    "interface_slugs",
    "extends_slugs",
    "src_type_slugs",
    "dst_type_slugs",
    "enum_options",
}
#: 표(객체)여야 하는 칸 — 화면 모양. 안의 키는 `views` 가 본다.
DICT_FIELDS = {"list_view", "form_view", "detail_view"}
#: 글자여야 하는 칸 — 행에는 id 로 있고 파일에는 slug 로 온다.
SLUG_FIELDS = {"nav_group_slug", "parent_slug"}


def _field_errors(
    model: type[Any], payload: dict[str, Any], fields: set[str], *, what: str
) -> list[str]:
    """보낸 칸이 **표의 칸에 들어가나** — 종류와 글자 길이.

    계획은 이것을 안 보고 적용이 `_assign` 으로 그대로 넣어서, 64자를 넘는 이름 하나가 미리
    보기는 통과하고 적용에서 `varchar(64)` 로 500 이 났다(표에서 추론한 열 이름이 그랬다,
    2026-10-08). 칸의 정의(`model.__table__`)에서 읽는다 — 길이를 여기 따로 적으면 두 벌이
    된다.

    **종류가 틀린 것(글자 자리의 숫자 · 목록 자리의 글자)은 모양 오류라 422 로 거절한다** —
    뒤의 계획이 그 값을 목록으로 읽다 터진다. 길이 · 비울 수 없음은 계획의 오류로 돌려준다.
    """
    columns = model.__table__.columns
    out: list[str] = []
    wrong: list[str] = []
    for name in sorted(fields & set(payload)):
        if name in ("slug", "key", "properties"):
            continue
        value = payload[name]
        said = f"{what}: {name}"
        if name in LIST_FIELDS:
            if value is not None and (
                not isinstance(value, list) or not all(isinstance(one, str) for one in value)
            ):
                wrong.append(f"{said} 은(는) 글자의 목록이어야 합니다.")
            continue
        if name in DICT_FIELDS:
            if value is not None and not isinstance(value, dict):
                wrong.append(f"{said} 은(는) 표(객체)여야 합니다.")
            continue
        if name in SLUG_FIELDS:
            if value is not None and not isinstance(value, str):
                wrong.append(f"{said} 은(는) 글자여야 합니다.")
            continue
        if name not in columns:
            continue
        column = columns[name]
        kind = column.type
        if value is None:
            if not column.nullable:
                out.append(f"{said} 은(는) 비울 수 없습니다.")
            continue
        if isinstance(kind, String):
            if not isinstance(value, str):
                wrong.append(f"{said} 은(는) 글자여야 합니다.")
            elif kind.length is not None and len(value) > kind.length:
                out.append(f"{said} 은(는) {kind.length}자까지입니다({len(value)}자).")
        elif isinstance(kind, Boolean):
            if not isinstance(value, bool):
                wrong.append(f"{said} 은(는) 참/거짓이어야 합니다.")
        elif isinstance(kind, Integer):
            if isinstance(value, bool) or not isinstance(value, int):
                wrong.append(f"{said} 은(는) 정수여야 합니다.")
        elif isinstance(kind, Float) and (
            isinstance(value, bool) or not isinstance(value, int | float)
        ):
            wrong.append(f"{said} 은(는) 숫자여야 합니다.")
    if wrong:
        raise InvalidValue(
            code("ONTOLOGY", 92), f"정의의 모양이 틀렸습니다 — {' '.join(wrong)}"
        )
    return out


def _diff(
    row: Any,
    payload: dict[str, Any],
    fields: set[str],
    *,
    current: dict[str, Any] | None = None,
) -> list[str]:
    """무엇이 **실제로** 바뀌는가.

    **안 바뀌는 것을 계획에 적으면 사람은 그 목록을 안 읽게 되고, 그때 진짜
    하나가 묻힌다.**

    `current` 는 ORM 에 그 이름의 칸이 없는 것들을 위해서다 — `nav_group_slug` 가
    그렇다(행에는 `nav_group_id` 가 있다). 안 넘겨주면 **늘 바뀐다고 나오고**,
    그것이 정확히 위에서 경계한 그 상태다(실측으로 확인했다).
    """
    changed = []
    for name in sorted(fields):
        if name not in payload or name in ("slug", "key", "properties"):
            continue
        before = (current or {}).get(name, getattr(row, name, None))
        if before != payload[name]:
            changed.append(name)
    return changed


PARENT_GONE = (
    "타입 {slug}: parent_slug(상위 타입)는 없어졌습니다 — 「A 는 B 의 일종」 은 인터페이스로 "
    "적습니다: 최상위 interfaces 에 인터페이스를, 타입의 interface_slugs 에 구현을 적으세요."
)


def _lifted(payload: dict[str, Any]) -> dict[str, Any]:
    """옛 자리의 앞머리(`list_view.tree.prefix`)를 타입의 `label_prefix` 로 옮긴 사본(ADR 0088)
    — 0.4.95 가 내보낸 정의도 그대로 받는다. 계획과 적용이 같은 모양을 본다."""
    types = payload.get("types")
    if not isinstance(types, list):
        return payload
    return {
        **payload,
        "types": [
            views.lift_type_payload(one) if isinstance(one, dict) else one for one in types
        ],
    }


def plan(
    db: Session,
    payload: dict[str, Any],
    *,
    source: str = "",
    keep_reserved: bool = False,
    in_request: bool = False,
    redact_values: bool = False,
) -> Plan:
    """적용하면 무엇이 바뀌는지 — **적용하지 않고** 돌려준다.

    `in_request` — 요청 안에서 센다(가져오기 · 정의 제안 · 스냅샷 복원 · 검토함). 값이 많은
    종류 변경의 저장값을 훑지 않고 경고로 말하며(`Plan.deferred`), 경고의 수는 상한까지만
    센다. 그 계획의 적용은 요청 안에서 막는다 — 2,000만 건 타입의 종류 변경이 요청 안에서 분
    단위로 돌았고, 검토함은 고를 때마다 같은 일을 다시 했다(2026-11-28 점검).

    `redact_values` — 말에 저장값 · 객체 이름을 싣지 않는다(`Plan.redact_values`, 정의 제안).

    `source` 는 허브에서 받는 묶음만 적는다 — 그 허브가 관리하는 정의를 고칠 수 있고,
    새로 들이거나 고친 타입 · 관계 종류는 그 허브의 관리가 된다.

    **인터페이스는 타입보다 먼저 읽는다** — 타입이 구현하는 것이 같은 파일에 올 수 있다. 공통
    속성이 바뀌면 파일에 없던 구현 타입의 속성도 따라 바뀐다: 바뀌기 전과 뒤의 정의를 만들어
    `interfaces.plan_bindings` 가 할 일을 낸다(화면과 같은 함수다).

    **적용이 거절할 것은 여기서 다 본다**(칸의 종류 · 길이, 화면 모양) — 미리 보기가 오류
    없이 통과한 파일이 적용에서 422 · 500 이 나면, 미리 보기를 믿을 수 없다."""
    _require_shape(payload)
    payload = _lifted(payload)
    _reject_unknown(payload, TOP_KEYS, what="스키마")
    out = Plan(keep_reserved=keep_reserved, in_request=in_request, redact_values=redact_values)

    groups = {row.slug: row for row in db.scalars(select(NavGroup))}
    types = {row.slug: row for row in db.scalars(select(ObjectType))}
    relations = {row.slug: row for row in db.scalars(select(RelationType))}
    iface_rows = {row.slug: row for row in db.scalars(select(ObjectInterface))}
    #: 행에는 `nav_group_id` 가 있고 스키마에는 slug 가 온다 — 비교할 값을 만든다.
    group_slug_of = {row.id: row.slug for row in groups.values()}

    #: 바뀌기 전과 뒤 — 뒤는 이 파일이 보내는 것을 덧씌워 만든다.
    before = interfaces.load(db)
    after = before.clone()
    incoming_types = {str(t["slug"]) for t in payload.get("types") or [] if t.get("slug")}
    incoming_ifaces = {
        str(i["slug"]) for i in payload.get("interfaces") or [] if i.get("slug")
    }
    known_ifaces = set(iface_rows) | incoming_ifaces
    #: 참조 대상이 될 수 있는 것 — 타입 · 인터페이스(있는 것과 이 파일이 보내는 것).
    ref_targets = set(types) | incoming_types | known_ifaces

    # 상위 묶음 검사에 쓸 지도 — **있는 것과 이 파일이 함께 보내는 것을 합쳐** 본다.
    incoming_groups = [one for one in payload.get("groups") or [] if one.get("slug")]
    known_groups = {row.slug for row in groups.values()} | {
        str(one["slug"]) for one in incoming_groups
    }
    parents_of: dict[str, str | None] = {row.slug: row.parent_slug for row in groups.values()}
    for one in incoming_groups:
        if "parent_slug" in one:
            parents_of[str(one["slug"])] = one["parent_slug"] or None
    children_of: dict[str, list[str]] = {}
    for child, parent in parents_of.items():
        if parent:
            children_of.setdefault(parent, []).append(child)

    for one in payload.get("groups") or []:
        _reject_unknown(one, GROUP_FIELDS, what="묶음")
        slug = one["slug"] = require_slug(one.get("slug", ""), what="묶음 slug")
        _check_choices(one, what=f"묶음 {slug}", errors=out.errors)
        # 색은 아래 `group_color_error` 가 본다(같은 칸을 두 번 말하지 않는다).
        out.errors.extend(
            _field_errors(NavGroup, one, GROUP_FIELDS - {"color"}, what=f"묶음 {slug}")
        )
        if "color" in one:
            # 화면이 막는 것을 파일이 통과시키면, 그 색은 캔버스에서 검정으로 나온다.
            wrong_color = group_color_error(slug, one["color"])
            if wrong_color:
                out.errors.append(wrong_color)
            else:
                # **담을 꼴로 여기서 한 번** 맞춘다(소문자). `apply` 는 이 `plan` 을 지나온
                # 같은 payload 를 읽으므로, 두 번 맞추지 않는다 — 안 맞추면 파일의 `#8B5CF6`
                # 이 저장된 `#8b5cf6` 과 달라 보여 매번 「바뀜」 으로 나온다.
                one["color"] = group_color(slug, one["color"])
        if "parent_slug" in one:
            wrong = group_parent_error(
                slug=slug,
                parent=str(one["parent_slug"] or ""),
                known=known_groups,
                parents_of=parents_of,
                children_of=children_of,
            )
            if wrong:
                out.errors.append(wrong)
        group = groups.get(slug)
        if group is None:
            out.changes.append(Change("group", slug, "create"))
        else:
            fields = _diff(
                group, one, GROUP_FIELDS, current={"parent_slug": group.parent_slug}
            )
            out.changes.append(
                Change("group", slug, "update" if fields else "unchanged", fields)
            )

    _plan_interfaces(
        db,
        payload.get("interfaces") or [],
        iface_rows,
        set(types) | incoming_types,
        known_ifaces,
        after,
        out,
    )

    for one in payload.get("types") or []:
        if "parent_slug" in one:
            # **조용히 무시하지 않는다** — 무시하면 보낸 쪽은 계층이 적용된 줄 안다.
            raise ValueError(PARENT_GONE.format(slug=one.get("slug", "?")))
        _reject_unknown(one, TYPE_FIELDS, what="타입")
        slug = one["slug"] = require_slug(one.get("slug", ""), what="타입 slug")
        _check_choices(one, what=f"타입 {slug}", errors=out.errors)
        out.errors.extend(_field_errors(ObjectType, one, TYPE_FIELDS, what=f"타입 {slug}"))
        object_type = types.get(slug)
        clash = interfaces.namespace_error(
            slug, as_kind="type", types=(), interfaces=known_ifaces
        )
        if clash:
            out.errors.append(clash)
        reserved = reserved_slug_error(slug, what="타입") if object_type is None else None
        if reserved:
            # 새로 만드는 것만 — 이미 있는 그 이름의 타입은 그대로 고칠 수 있다.
            out.errors.append(reserved)

        # 같은 스키마 안에서 함께 만들어지는 묶음도 인정한다 — **한 번에 보내는
        # 것이 이 엔드포인트의 요점**이라, 순서를 사람이 맞추게 하면 안 된다.
        incoming = {g.get("slug") for g in payload.get("groups") or []}
        wanted = one.get("nav_group_slug")
        if wanted and wanted not in groups and wanted not in incoming:
            out.errors.append(f"타입 {slug}: 없는 묶음을 가리킵니다: {wanted}")

        # 투영 타입은 비출 표가 등록돼 있어야 한다 — 보낸 것과 있는 것을 합쳐 본다.
        kind = one.get("kind_class", object_type.kind_class if object_type else "record")
        source_of = one.get("system_source", object_type.system_source if object_type else "")
        source_error = system_source_error(str(kind or "record"), str(source_of or ""))
        if source_error:
            out.errors.append(f"타입 {slug}: {source_error}")
        already = (
            object_type is not None and object_type.kind_class == "system" and object_type.core
        )
        if (
            kind == "system"
            and one.get("core", object_type.core if object_type else False)
            and not already
        ):
            # 화면의 타입 수정(ONTOLOGY-45)과 같은 문턱 — 원 표(부서 · 계정)의 사람 정보를
            # 바깥에 여는 일은 온톨로지 공개가 아니다. 파일로는 열렸다(2026-10-08). 이미 그런
            # 타입(이 문턱 전에 생긴 것)은 막지 않는다 — 스냅샷 되돌리기가 통째로 막힌다.
            out.errors.append(
                f"타입 {slug}: 다른 표를 비추는 타입(system)은 외부에 공개(core)할 수 "
                "없습니다."
            )

        normalized = dict(one)
        if "interface_slugs" in one:
            normalized["interface_slugs"] = interfaces.normalized_slugs(one["interface_slugs"])
        if object_type is None:
            out.changes.append(Change("type", slug, "create"))
        else:
            fields = _diff(
                object_type,
                normalized,
                TYPE_FIELDS,
                current={
                    "nav_group_slug": group_slug_of.get(object_type.nav_group_id)
                    if object_type.nav_group_id
                    else None
                },
            )
            out.changes.append(
                Change("type", slug, "update" if fields else "unchanged", fields)
            )
            _touch(out, "object_types", object_type, slug, fields)
            _warn_type_risks(db, object_type, one, out)

        _plan_properties(
            db,
            slug,
            object_type,
            one.get("properties") or [],
            out,
            ref_targets=ref_targets,
            source=source,
        )
        _overlay_type(after, slug, one, normalized, source)
        _plan_revision(slug, object_type, one, after, out)

    for one in payload.get("relation_types") or []:
        _reject_unknown(one, RELATION_FIELDS, what="관계 종류")
        slug = one["slug"] = require_slug(one.get("slug", ""), what="관계 slug")
        _check_choices(one, what=f"관계 {slug}", errors=out.errors)
        out.errors.extend(
            _field_errors(RelationType, one, RELATION_FIELDS, what=f"관계 {slug}")
        )
        relation = relations.get(slug)
        # **적용이 만들 상태 그대로** 본다(`_relation_flags`) — 예전에는 여기서만 acyclic 을
        # transitive 로 쳐 주고 적용은 모델 기본값(거짓)을 써서, 계획은 통과하고 API 가 막는
        # 상태(ONTOLOGY-42)가 그대로 들어갔다. 있는 관계에 transitive 만 켜는 파일도 같았다.
        transitive, acyclic = _relation_flags(relation, one)
        if transitive and not acyclic:
            out.errors.append(
                f"관계 {slug}: 재귀로 펼치는 관계는 순환을 막아야 합니다 — "
                "안 그러면 트리가 무한히 돕니다."
            )
        if (
            relation is not None
            and relation.effectivity
            and one.get("effectivity") is False
            and (dated := edge_rule.dated_count(db, relation.slug))
        ):
            # 적용에서 DB 트리거가 막는다 — 계획에서 먼저 말한다(ADR 0039).
            out.errors.append(
                f"관계 {slug}: 유효 기간을 끌 수 없습니다 — 기간이 든 관계가 {dated}개 "
                "있습니다. 그 관계들의 기간을 먼저 비우거나 정리하세요."
            )
        if relation is None:
            out.changes.append(Change("relation_type", slug, "create"))
        else:
            fields = _diff(relation, one, RELATION_FIELDS)
            out.changes.append(
                Change("relation_type", slug, "update" if fields else "unchanged", fields)
            )
            _touch(out, "relation_types", relation, slug, fields)
            _warn_relation_risks(db, relation, one, out)
        _plan_properties(
            db,
            slug,
            relation,
            one.get("properties") or [],
            out,
            owner_kind="relation",
            ref_targets=ref_targets,
        )
        _plan_quantity(db, slug, relation, one, out)
        directed = one.get("directed", relation.directed if relation is not None else True)
        lineage = one.get("lineage_source", relation.lineage_source if relation else "")
        if isinstance(lineage, str) and lineage in revision.SOURCES:
            wrong_source = revision.source_problem(
                lineage, directed=bool(directed), kind_label=f"관계 {slug}"
            )
            if wrong_source:
                out.errors.append(wrong_source)

    # 이 파일에 없는 타입의 개정 칸도 — 구현한 인터페이스의 공통 속성이 바뀌면 그 칸이 개정
    # 칸이 될 수 없게 될 수 있다(ADR 0041).
    _plan_untouched_revisions(types, incoming_types, after, out)

    # **인터페이스를 따라 바뀌는 구현 타입의 속성** — 파일에 없던 타입도 걸린다.
    out.bindings = interfaces.plan_bindings(before, after, source=source)
    out.errors.extend(interfaces.conflicts(out.bindings))
    planned = {change.slug for change in out.changes if change.kind == "property"}
    for todo in out.bindings:
        if todo.action not in ("create", "sync"):
            continue
        name = f"{todo.type_slug}.{todo.key}"
        if name in planned:
            continue
        out.changes.append(
            Change(
                "property",
                name,
                "create" if todo.action == "create" else "update",
                list(todo.changed),
                via=todo.interface,
            )
        )
        owner = types.get(todo.type_slug)
        if todo.action == "create" and owner is not None and todo.shape is not None:
            # 인터페이스를 따라 새로 생기는 칸도 — 예전에 지운 같은 키의 값이 살아난다.
            label = (todo.defaults.label if todo.defaults is not None else "") or todo.key
            _plan_revived(db, owner, todo.key, todo.shape.written(), label, out)
    out.warnings.extend(interfaces.risks(db, out.bindings))

    # **종류가 바뀌는 속성의 저장값** — 파일이 바꾼 것과 인터페이스를 따라 바뀌는 것을 함께
    # 센다.
    following, notes = retype.targets_from_bindings(
        db, out.bindings, skip={one.name for one in out.retypes}, source=source
    )
    out.retypes.extend(following)
    out.warnings.extend(notes)
    # 인터페이스를 따라 여러 값이 되는 구현 타입의 속성에 상태 흐름이 있으면 막는다(ADR 0121
    # §8) — 종류가 바뀌는 것은 종류 변경의 계획이 같은 말로 막는다.
    out.errors.extend(
        interfaces.flow_refusals(db, out.bindings, skip={one.name for one in out.retypes})
    )
    _plan_retypes(db, payload, out)
    _check_type_views(payload, types, after, out)

    _refuse_managed(out, types, relations, iface_rows, source)
    # 사람이 화면에서 고친 값을 되돌리는 수정 — 막지 않고 말한다(ADR 0115).
    out.warnings.extend(edited.reverts(db, out.touched))
    # 사람이 뜻을 확인한 타입을 바꾸는 수정 — 적용하면 「검증 뒤 바뀜」 이 된다(ADR 0118).
    out.warnings.extend(checks.import_warnings(db, out.changes))
    return out


def _touch(out: Plan, table: str, row: Any, name: str, fields: list[str]) -> None:
    line = edited.touched(table, row, name, fields)
    if line is not None:
        out.touched.append(line)


@dataclass(frozen=True)
class _Field:
    """화면 모양 검증이 읽는 속성 — 계획은 아직 안 적은 속성으로 본다."""

    key: str
    data_type: str
    section: str


def _fields_after(
    after: interfaces.Catalog, bindings: list[interfaces.Binding], slug: str
) -> list[_Field]:
    """적용한 뒤 이 타입이 가질 속성 — 파일이 보낸 것 · 있던 것 · 인터페이스를 따라 생기거나
    바뀌는 것(`apply_bindings`)."""
    entry = after.types.get(slug)
    out = {
        key: _Field(key, prop.shape.data_type, prop.section)
        for key, prop in (entry.props.items() if entry is not None else ())
    }
    for todo in bindings:
        if (
            todo.type_slug != slug
            or todo.action not in ("create", "sync")
            or todo.shape is None
        ):
            continue
        have = out.get(todo.key)
        section = have.section if have else (todo.defaults.section if todo.defaults else "")
        out[todo.key] = _Field(todo.key, todo.shape.data_type, section)
    return list(out.values())


def _views_of(
    one: dict[str, Any],
    row: ObjectType | None,
    defs: list[_Field],
    numeric_gone: set[str],
) -> dict[str, dict[str, Any]]:
    """적용이 검증할 화면 모양 — 보낸 것은 그대로, 안 보낸 것은 지금 값을 **적용이 하는 대로
    정리해서**(숫자가 아니게 된 칸의 롤업 · 속성이 없는 묶음을 걷는다). 계획과 적용이 같은
    규칙(`_heals`)을 쓴다."""
    out: dict[str, dict[str, Any]] = {}
    for name in ("list_view", "form_view", "detail_view"):
        stored: dict[str, Any] = dict(getattr(row, name) or {}) if row is not None else {}
        spec: dict[str, Any] = (one[name] or {}) if name in one else stored
        if name == "list_view":
            if name not in one:
                for key in numeric_gone:
                    spec = views.prune_rollups(spec, key)
        elif _heals(one, name, stored):
            spec = views.prune_sections(spec, defs)
        out[name] = spec
    return out


def _heals(one: dict[str, Any], name: str, stored: dict[str, Any]) -> bool:
    """폼 · 상세의 빈 묶음을 **걷고** 볼 것인가 — 안 보냈거나, 저장된 그대로 돌아왔을 때.

    속성을 지울 때 빈 묶음을 걷기 전에 남은 것이 저장값 · 스냅샷 · 허브의 묶음에 실려 있다 —
    그것을 그대로 거절하면 그 타입을 담은 가져오기 · 복원이 통째로 막힌다. 보낸 사람이 새로
    적은 빈 묶음은 여전히 거절한다(화면의 타입 수정과 같은 규칙, 2026-10-08)."""
    return name not in one or (one[name] or {}) == stored


def _check_type_views(
    payload: dict[str, Any],
    types: dict[str, ObjectType],
    after: interfaces.Catalog,
    out: Plan,
) -> None:
    """타입의 화면 모양(목록 · 폼 · 상세)을 **적용과 같은 정의로** 본다.

    예전에는 적용만 검증해서(보내지 않은 기존 값까지) 미리 보기는 오류 0 인데 적용은 422
    였다 — 모양이 틀린 스펙(`{"sort": 1}`)은 500 이었다(2026-10-08).
    """
    for one in payload.get("types") or []:
        slug = str(one["slug"])
        defs = _fields_after(after, out.bindings, slug)
        gone = {
            target.key
            for target in out.retypes
            if target.type_slug == slug
            and target.before == "number"
            and target.after.data_type != "number"
        }
        specs = _views_of(one, types.get(slug), defs, gone)
        current = types.get(slug)
        prefix = one.get("label_prefix", current.label_prefix if current is not None else "")
        try:
            views.validate_list_view(specs["list_view"], defs)
            views.validate_label_prefix(prefix, defs)
            views.validate_form_view(specs["form_view"], defs, what="폼 화면")
            views.validate_form_view(specs["detail_view"], defs, what="상세 화면")
        except InvalidValue as caught:
            out.errors.append(f"타입 {slug}: {caught.message}")


def _relation_flags(relation: RelationType | None, one: dict[str, Any]) -> tuple[bool, bool]:
    """이 파일을 적용한 뒤의 (transitive, acyclic) — **계획과 적용이 같은 함수를 쓴다.**

    새 관계에서 acyclic 을 안 적으면 transitive 를 따른다(재귀로 펼치는 관계는 늘 순환을
    막아야 하니, 그것을 매번 적게 하지 않는다). 있는 관계는 안 보낸 칸이 그대로다.
    """
    if relation is None:
        transitive = bool(one.get("transitive", False))
        return transitive, bool(one.get("acyclic", transitive))
    return (
        bool(one.get("transitive", relation.transitive)),
        bool(one.get("acyclic", relation.acyclic)),
    )


def _plan_retypes(db: Session, payload: dict[str, Any], out: Plan) -> None:
    """종류 변경의 계획 — 화면과 **같은 함수**(`retype.plan`). 가져오기에는 대체 값을 적을
    자리가 없으니 변환할 수 없는 값은 오류다(화면의 「종류 변경」 에서 대체 값을 정한 뒤
    다시)."""
    if not out.retypes:
        return
    why = retype.deferral(db, out.retypes) if out.in_request else {}
    if why:
        # **요청 안에서 값을 훑지 않는다** — 까닭만 말하고, 적용은 작업으로
        # (`deferred_refusal`).
        out.deferred = list(out.retypes)
        out.deferred_why = why
        out.warnings.extend(
            _deferred_warning(target, why[target.name]) for target in out.retypes
        )
        # 열람 제한이 뜻을 잃는 종류 변경은 값을 안 훑어도 안다 — 작업에서야 막히지 않게 지금.
        out.errors.extend(retype.restriction_refusals(db, out.retypes))
        # 상태 흐름이 있는 칸의 종류 변경도 — 작업의 계획(`retype.plan`)이 같은 말로 막는다.
        out.errors.extend(retype.flow_refusals(db, out.retypes))
        out.warnings.extend(retype.downstream(db, out.retypes))
        _check_numeric_rollups(payload, out)
        return
    planned = retype.plan(db, out.retypes, redact=out.redact_values)
    for count in planned.counts:
        target = next(
            one for one in out.retypes if one.name == f"{count.type_slug}.{count.key}"
        )
        out.warnings.append(
            f"속성 {target.name}: 종류를 {retype.kind_label(target.before)} → "
            f"{retype.kind_label(target.after.data_type)}(으)로 바꿉니다 — 저장값 "
            f"{count.converted}개 변환 · {count.unchanged}개 그대로 · {count.cleared}개 비움"
            + (f"(인터페이스 {target.via} 를 따라)" if target.via else "")
            + "."
        )
    out.errors.extend(
        f"{one} 화면의 「종류 변경」 에서 대체 값을 정한 뒤 다시 가져오세요."
        for one in planned.errors
        if "변환할 수 없는 값" in one
    )
    out.errors.extend(one for one in planned.errors if "변환할 수 없는 값" not in one)
    out.warnings.extend(planned.warnings)
    out.warnings.extend(retype.downstream(db, out.retypes))
    _check_numeric_rollups(payload, out)


def retype_job_path(target: retype.Target) -> str:
    """그 속성의 「종류 변경」 작업 — 인터페이스를 따라 바뀌면 그 공통 속성의 것."""
    if target.via:
        return f"/api/ontology/interfaces/{target.via}/properties/{target.key}/retype/job"
    return f"/api/ontology/types/{target.type_slug}/properties/{target.key}/retype/job"


def _deferred_warning(target: retype.Target, why: str) -> str:
    return (
        f"속성 {target.name}: 종류를 {retype.kind_label(target.before)} → "
        f"{retype.kind_label(target.after.data_type)}(으)로 바꿉니다 — {why}요청 안에서 "
        "저장값을 검사하지 않았습니다(변환 · 비움 · 변환할 수 없는 값을 세지 않음). 적용 "
        "작업에서 검사합니다 — "
        f"「종류 변경」 작업(POST {retype_job_path(target)})으로 먼저 바꾸거나, 정의 "
        "가져오기는 같은 정의를 묶음 가져오기 작업(POST /api/bundles/import)으로 보냅니다"
        + (f"(인터페이스 {target.via} 를 따라)" if target.via else "")
        + "."
    )


#: 정의 가져오기가 요청 안에서 막힐 때 덧붙이는 길 — 같은 정의를 묶음 작업으로.
BUNDLE_HINT = (
    " 정의 가져오기는 같은 정의를 묶음 가져오기 작업(POST /api/bundles/import 에 "
    '{"ontology": <이 정의>})으로 보내면 작업이 값을 세어 계획을 보인 뒤 적용합니다.'
)


def deferred_refusal(prepared: Plan, *, hint: str = "") -> Conflict:
    """값이 많은 종류 변경이 든 계획을 요청 안에서 적용하지 않는다는 오류(ONTOLOGY-115)."""
    names = [one.name for one in prepared.deferred]
    paths = [retype_job_path(one) for one in prepared.deferred]
    shown = ", ".join(names[:5]) + (f" 외 {len(names) - 5}개" if len(names) > 5 else "")
    why = prepared.deferred_why.get(names[0], "")
    return Conflict(
        code("ONTOLOGY", 115),
        f"큰 종류 변경({shown})이 들어 있어 요청 안에서 적용하지 않습니다 — {why}변환할 수 "
        "없는 값 · 비우는 값을 요청 안에서 세지 못합니다. 그 속성을 「종류 변경」 작업"
        f"(POST {paths[0]})으로 먼저 바꾼 뒤 다시 하세요(계획을 본 뒤 적용).{hint} 아무것도 "
        "바꾸지 않았습니다.",
        details={"limit": retype.RETYPE_INLINE, "properties": names, "job_paths": paths},
    )


def _check_numeric_rollups(payload: dict[str, Any], out: Plan) -> None:
    # 파일이 **명시한** 롤업이 숫자가 아니게 되는 칸을 모으면 오류 — 조용히 걷으면 보낸 것이
    # 사라진다.
    numeric_gone = {
        one.name
        for one in out.retypes
        if one.before == "number" and one.after.data_type != "number"
    }
    for one in payload.get("types") or []:
        for rollup in (one.get("list_view") or {}).get("rollups") or []:
            name = f"{one.get('slug')}.{(rollup or {}).get('property')}"
            if name in numeric_gone:
                out.errors.append(
                    f"타입 {one.get('slug')}: 롤업이 {name} 을(를) 모으는데 그 속성이 숫자가 "
                    "아니게 됩니다 — 롤업을 빼고 보내세요."
                )


def _plan_interfaces(
    db: Session,
    payloads: list[dict[str, Any]],
    rows: dict[str, ObjectInterface],
    type_slugs: set[str],
    known: set[str],
    after: interfaces.Catalog,
    out: Plan,
) -> None:
    """인터페이스의 계획 — 공통 속성 · 상위 인터페이스 · 목록 모양. `after` 에 덧씌운다."""
    for one in payloads:
        _reject_unknown(one, INTERFACE_FIELDS, what="인터페이스")
        slug = one["slug"] = require_slug(one.get("slug", ""), what="인터페이스 slug")
        out.errors.extend(
            _field_errors(ObjectInterface, one, INTERFACE_FIELDS, what=f"인터페이스 {slug}")
        )
        clash = interfaces.namespace_error(
            slug, as_kind="interface", types=type_slugs, interfaces=()
        )
        if clash:
            out.errors.append(clash)
        row = rows.get(slug)
        reserved = reserved_slug_error(slug, what="인터페이스") if row is None else None
        if reserved:
            out.errors.append(reserved)
        normalized = dict(one)
        if "extends_slugs" in one:
            normalized["extends_slugs"] = interfaces.normalized_slugs(one["extends_slugs"])
        if row is None:
            out.changes.append(Change("interface", slug, "create"))
        else:
            fields = _diff(row, normalized, INTERFACE_FIELDS)
            out.changes.append(
                Change("interface", slug, "update" if fields else "unchanged", fields)
            )
            _touch(out, "object_interfaces", row, slug, fields)
        _plan_properties(
            db,
            slug,
            row,
            one.get("properties") or [],
            out,
            owner_kind="interface",
            ref_targets=type_slugs | known,
        )

        existing = (
            {
                prop.key: prop
                for prop in db.scalars(
                    select(PropertyDef).where(
                        PropertyDef.owner_kind == "interface", PropertyDef.owner_id == row.id
                    )
                )
            }
            if row is not None
            else {}
        )
        entry = after.interfaces.get(slug)
        if entry is None:
            entry = interfaces.Iface(slug=slug, label=str(one.get("label", slug)))
            after.interfaces[slug] = entry
        if "label" in one:
            entry.label = str(one["label"])
        if "extends_slugs" in normalized:
            entry.extends = list(normalized["extends_slugs"])
        for prop in one.get("properties") or []:
            key = str(prop.get("key", ""))
            found = existing.get(key)
            merged = {
                **(
                    {name: getattr(found, name) for name in PROPERTY_FIELDS}
                    if found is not None
                    else {}
                ),
                **prop,
            }
            wrong = interfaces.interface_property_error(key, merged)
            if wrong:
                out.errors.append(f"인터페이스 {slug}: {wrong}")
            have = entry.props.get(key)
            entry.props[key] = interfaces.Prop(
                key=key,
                shape=interfaces.shape_of(prop, have.shape if have else None),
                label=str(merged.get("label") or key),
                help=str(merged.get("help") or ""),
                section=str(merged.get("section") or ""),
                sort_order=int(merged.get("sort_order") or 0),
            )

    # 상위 인터페이스와 목록 모양은 **다 읽은 뒤에** 본다 — 파일 안에서 뒤에 오는 인터페이스를
    # 가리킬 수 있다.
    extends_of = after.extends_of()
    for one in payloads:
        slug = str(one.get("slug", ""))
        if slug not in after.interfaces:
            continue
        if "extends_slugs" in one:
            wrong = interfaces.extends_error(
                slug, extends_of[slug], extends_of, set(after.interfaces)
            )
            if wrong:
                out.errors.append(wrong)
        if one.get("list_view"):
            try:
                views.validate_list_view(
                    one["list_view"],
                    interfaces.interface_fields(after, slug),
                    allowed=views.INTERFACE_LIST_KEYS,
                    extra_fields=views.INTERFACE_FIELDS,
                )
            except InvalidValue as caught:
                out.errors.append(f"인터페이스 {slug}: {caught.message}")


def _overlay_type(
    after: interfaces.Catalog,
    slug: str,
    one: dict[str, Any],
    normalized: dict[str, Any],
    source: str,
) -> None:
    """이 파일이 보내는 타입을 `after` 에 덧씌운다. 속성의 모양 칸을 **직접 보냈으면** 그
    속성은 인터페이스의 전파로 덮지 않고 견준다(`Prop.explicit`)."""
    entry = after.types.get(slug)
    if entry is None:
        entry = interfaces.TypeDef(slug=slug, label=str(one.get("label", slug)))
        after.types[slug] = entry
    if "kind_class" in one:
        entry.kind_class = str(one["kind_class"] or "record")
    if "interface_slugs" in normalized:
        entry.interfaces = list(normalized["interface_slugs"])
    if source:
        entry.managed_by = source
    shape_names = (*interfaces.SHAPE_FIELDS, "required")
    for prop in one.get("properties") or []:
        key = str(prop.get("key", ""))
        have = entry.props.get(key)
        entry.props[key] = interfaces.Prop(
            key=key,
            shape=interfaces.shape_of(prop, have.shape if have else None),
            label=str(prop.get("label", have.label if have else key)),
            help=str(prop.get("help", have.help if have else "")),
            section=str(prop.get("section", have.section if have else "")),
            sort_order=int(prop.get("sort_order", have.sort_order if have else 0) or 0),
            explicit=any(name in prop for name in shape_names),
        )


def _refuse_managed(
    out: Plan,
    types: dict[str, ObjectType],
    relations: dict[str, RelationType],
    ifaces: dict[str, ObjectInterface],
    source: str,
) -> None:
    """허브가 관리하는 정의는 **그 허브의 묶음으로만** 바뀐다 — 받는 쪽에서 고치면 다음 받기가
    덮어쓰거나, 덮어쓰지 못해 둘이 갈린다. 아무것도 안 바뀌는 줄(되돌리기 스냅샷)은 막지
    않는다.

    **인터페이스를 따라 바뀌는 속성(`via`)은 여기서 안 본다** — 그 타입은 파일에 없었고 주인도
    그대로다(구현한 쪽이 계약을 받아들인 것이다). 주인이 다른 구현 타입은
    `interfaces.plan_bindings` 가 이미 막았다."""
    warned: set[str] = set()
    for change in out.changes:
        if change.action == "unchanged" or change.via:
            continue
        row: ObjectType | RelationType | ObjectInterface | None
        if change.kind == "property" and change.owner_kind == "relation":
            # 관계 종류의 속성 — 타입에서 찾으면 늘 없어서 허브 관계에 속성을 만들거나
            # 고칠 수 있었다(2026-10-08).
            row = relations.get(change.slug.split(".", 1)[0])
        elif change.kind in ("type", "property"):
            row = types.get(change.slug.split(".", 1)[0])
        elif change.kind == "relation_type":
            row = relations.get(change.slug)
        elif change.kind in ("interface", "interface_property"):
            row = ifaces.get(change.slug.split(".", 1)[0])
        else:
            continue
        if row is None:
            continue
        owner = managed.owner_of(row)
        if owner and owner != source:
            out.errors.append(
                f"{change.slug}: {owner} 가 관리하는 정의라 여기서 바꾸지 않습니다 — "
                f"{owner} 에서 고친 뒤 받으세요."
            )
        elif source and not owner and row.slug not in warned:
            warned.add(row.slug)
            out.warnings.append(
                f"{row.slug}: 이 설치에서 만든 정의를 {source} 가 관리하게 됩니다 — "
                "그 뒤로 여기서는 못 고칩니다."
            )


def _plan_properties(
    db: Session,
    type_slug: str,
    owner: ObjectType | RelationType | ObjectInterface | None,
    payloads: list[dict[str, Any]],
    out: Plan,
    *,
    owner_kind: str = "type",
    ref_targets: set[str] | None = None,
    source: str = "",
) -> None:
    """속성 정의의 계획 — **타입 · 관계 종류 · 인터페이스가 같은 길을 쓴다.**

    관계에도 붙는 값이 있다(인과 관계의 근거 건수 · 근거 종류). 정의 자리를 따로 만들면
    두 벌이 되고, 언젠가 한쪽만 고쳐진다.
    """
    kind_name = {
        "type": "property",
        "relation": "property",
        "interface": "interface_property",
    }[owner_kind]
    existing: dict[str, PropertyDef] = {}
    if owner is not None:
        existing = {
            row.key: row
            for row in db.scalars(
                select(PropertyDef).where(
                    PropertyDef.owner_kind == owner_kind, PropertyDef.owner_id == owner.id
                )
            )
        }

    for one in payloads:
        _reject_unknown(one, PROPERTY_FIELDS, what="속성")
        key = one["key"] = require_key(one.get("key", ""))
        _check_choices(one, what=f"속성 {type_slug}.{key}", errors=out.errors)
        out.errors.extend(
            _field_errors(PropertyDef, one, PROPERTY_FIELDS, what=f"속성 {type_slug}.{key}")
        )
        found = existing.get(key)
        name = f"{type_slug}.{key}"
        if one.get("accept") is not None:
            kind = one.get("data_type") or (found.data_type if found is not None else None)
            if kind != "file":
                out.errors.append(
                    f"속성 {name}: accept(사진만 허용)는 파일 속성에만 설정합니다."
                )
        if owner_kind == "relation" and one.get("data_type") == "document":
            # 문서는 객체에 붙는다(문서 표의 열쇠가 객체다) — 관계의 칸이 될 수 없다.
            out.errors.append(f"속성 {name}: 문서 속성은 관계의 속성이 될 수 없습니다.")
        target = one.get("ref_type_slug")
        if ref_targets is not None and target and target not in ref_targets:
            # **경고만** — 옛 스냅샷을 되돌릴 때 사라진 대상 하나가 복원 전체를 막으면 안 된다.
            out.warnings.append(
                f"속성 {name}: 참조 대상 {target} 은(는) 없는 타입 · 인터페이스입니다 — "
                "이 칸은 아무것도 고르지 못합니다."
            )

        if found is None:
            if owner_kind != "relation" and key in RESERVED_PROPERTY_KEYS:
                # 관계의 칸은 행의 `properties` 안에 있어 겹치지 않는다 — 타입 · 공통 속성만.
                if out.keep_reserved:
                    out.warnings.append(
                        f"속성 {name}: 플랫폼 칸과 같은 키라 일괄 입력 · 묶음의 행에서는 이 "
                        "칸을 "
                        "채우지 못합니다(행의 그 열은 객체의 칸으로 읽힌다) — 「키 변경」 "
                        "으로 "
                        "다른 키를 권합니다"
                    )
                else:
                    out.errors.append(f"속성 {name}: {reserved_key_message(key)}")
            out.changes.append(Change(kind_name, name, "create", owner_kind=owner_kind))
            if isinstance(owner, ObjectType) and owner_kind == "type":
                # **예전에 지운 같은 키의 값이 살아난다** — 세고, 새 정의에 맞는지 본다.
                written = interfaces.shape_of(one).written()
                _plan_revived(db, owner, key, written, str(one.get("label") or key), out)
            continue

        retyping = bool(one.get("data_type")) and one["data_type"] != found.data_type
        if retyping:
            # **종류 변경**(ADR 0007) — 저장값을 같은 규칙으로 변환한다. 안 되는 쌍 · 관계
            # 속성은 오류다(관계 속성의 값은 객체가 아니라 관계 줄에 있다).
            wrong = retype.unsupported(found.data_type, str(one["data_type"]))
            if owner_kind == "relation":
                wrong = "관계 종류의 속성은 종류를 바꾸지 않습니다(값이 관계 줄에 있습니다)."
            if wrong:
                out.errors.append(f"속성 {name}: {wrong}")
                continue
            if isinstance(owner, ObjectType):
                target, notes = retype.target_for(
                    owner,
                    found,
                    one,
                    clear_failures=bool(source) and owner.managed_by == source,
                )
                out.retypes.append(target)
                out.warnings.extend(notes)
        elif owner_kind == "type":
            refused = _flow_shape_refusal(db, found, one)
            if refused:
                out.errors.append(f"속성 {name}: {refused}")

        fields = _diff(found, one, PROPERTY_FIELDS)
        out.changes.append(
            Change(
                kind_name,
                name,
                "update" if fields else "unchanged",
                fields,
                owner_kind=owner_kind,
            )
        )
        _touch(out, "property_defs", found, name, fields)
        if isinstance(owner, ObjectType) and not retyping:
            # 저장된 값이 걸리는 위험은 타입 속성에서만 센다(관계 속성은 셈이 다르다). 종류가
            # 바뀌면 종류 변경의 계획이 말한다 — 「고를 값에서 뺍니다」 는 거기서는 틀린
            # 말이다.
            _warn_property_risks(db, owner, found, one, out)


def _flow_shape_refusal(db: Session, found: PropertyDef, one: dict[str, Any]) -> str:
    """상태 흐름(ADR 0121)이 있는 타입 속성을 여러 값으로 바꾸는 정의면 그 말 — 화면의 속성
    수정(ONTOLOGY-124)과 같은 말이다. 종류가 바뀌는 것은 종류 변경의 계획(`retype.plan`)이 같은
    말로 막는다.

    예전에는 경고(「여러 값 설정을 바꿉니다」)만 내고 적용해, 흐름이 판정에서 말없이 빠졌다 —
    그 뒤 흐름 밖 수정이 모두 저장되고 기록도 남지 않았다(옛 스냅샷 복원 · 원천의 정의,
    2026-12-19 점검). **바뀔 때만** 본다 — 이미 여러 값인 칸에 남은 흐름이 그 타입을 담은
    가져오기 · 복원을 통째로 막지 않게."""
    multi = one.get("multi")
    if not isinstance(multi, bool) or multi == found.multi:
        return ""
    refused = flow_services.shape_refusal(found.label, data_type=found.data_type, multi=multi)
    if not refused or flow_services.of_property(db, found.id) is None:
        return ""
    return refused


def _follow_flows(db: Session, owners: list[ObjectType]) -> None:
    """선택할 값에서 뺀 값의 걸음 · 처음 값은 상태 흐름에서도 뺀다(ADR 0121 §8) — 화면의 속성
    수정과 같은 `follow_options`. 안 빼면 흐름의 처음 값에 남은 옛 값 때문에 막기에서 새 값으로
    만들기와 빈 값에서의 수정이 모두 거절됐다(원천이 선택할 값 「접수」 를 「신규」 로 바꾼
    정의, 2026-12-19 점검). 흐름이 있는 속성만 읽는다(흐름은 타입마다 몇 개뿐이다)."""
    ids = [one.id for one in owners]
    if not ids:
        return
    for definition in db.scalars(
        select(PropertyDef)
        .join(StateFlow, StateFlow.property_id == PropertyDef.id)
        .where(StateFlow.type_id.in_(ids))
    ):
        flow_services.follow_options(db, definition)


def _plan_revived(
    db: Session,
    owner: ObjectType,
    key: str,
    shape: dict[str, Any],
    label: str,
    out: Plan,
) -> None:
    """새로 만드는 타입 속성의 키에 **남은 저장값** — 있으면 경고, 새 정의에 안 맞으면 오류
    (`revived`)."""
    definition = PropertyDef(
        owner_kind="type", owner_id=owner.id, key=key, label=label, **shape
    )
    found = revived.leftover(db, owner, definition, in_request=out.in_request)
    if found is None:
        return
    name = f"{owner.slug}.{key}"
    if found.misfits:
        out.errors.append(revived.refusal(name, definition, found, redact=out.redact_values))
    else:
        out.warnings.append(revived.warning(name, found))


def _count_with_value(db: Session, type_id: uuid.UUID, key: str) -> int:
    """값이 있는 살아 있는 객체 — 상한까지만(`bounded`, 넘으면 상한 + 1)."""
    return bounded.count(
        db,
        select(ObjectInstance.id).where(
            ObjectInstance.type_id == type_id,
            ObjectInstance.deleted_at.is_(None),
            ObjectInstance.properties.has_key(key),
        ),
    )


def _warn_property_risks(
    db: Session,
    owner: ObjectType | None,
    found: PropertyDef,
    one: dict[str, Any],
    out: Plan,
) -> None:
    """**적용은 되지만 조용히 무언가를 잃는 것**을 사람이 읽을 말로 적는다."""
    if owner is None:
        return
    name = f"{owner.slug}.{found.key}"

    if "enum_options" in one and found.enum_options:
        removed = sorted(set(found.enum_options) - set(one["enum_options"] or []))
        if removed:
            out.warnings.append(
                f"속성 {name}: 고를 값에서 {', '.join(removed)} 을(를) 뺍니다. "
                "그 값을 가진 객체는 **고칠 때 거절**됩니다."
                + (
                    " 상태 흐름의 걸음 · 처음 값에서도 그 값을 뺍니다."
                    if flow_services.of_property(db, found.id) is not None
                    else ""
                )
            )

    if one.get("required") and not found.required:
        count = _count_with_value(db, owner.id, found.key)
        out.warnings.append(
            f"속성 {name}: 필수로 바꿉니다. 지금 값이 있는 객체는 "
            f"{bounded.shown(count, unit='개')}입니다 — 없는 객체는 그대로 두지만, 그 객체의 "
            "속성을 고칠 때 걸립니다."
        )

    if one.get("multi") is not None and one["multi"] != found.multi:
        out.warnings.append(
            f"속성 {name}: 여러 값 설정을 바꿉니다. **이미 저장된 값이 새 모양에 안 맞아** "
            "그 객체는 고칠 때 거절됩니다."
        )

    if one.get("unique") and not found.unique:
        out.warnings.append(
            f"속성 {name}: 유일하게 바꿉니다. **이미 겹친 값이 있어도 지금은 안 막습니다** — "
            "다음에 그 객체를 고칠 때 걸립니다."
        )


def _live_objects(db: Session, found: ObjectType) -> int:
    """살아 있는 객체 — 상한까지만(`bounded`)."""
    return bounded.count(
        db,
        select(ObjectInstance.id).where(
            ObjectInstance.type_id == found.id, ObjectInstance.deleted_at.is_(None)
        ),
    )


def _warn_type_risks(db: Session, found: ObjectType, one: dict[str, Any], out: Plan) -> None:
    if one.get("kind_class") == "system" and found.kind_class != "system":
        count = _live_objects(db, found)
        if count:
            # 행이 있는 타입을 투영으로 돌리면 그 행이 화면에서 사라진다 — 경고가
            # 아니라 오류다. 승격은 절차가 따로 있다.
            out.errors.append(
                f"타입 {found.slug}: 객체가 {bounded.shown(count, unit='개')} 있어 "
                "투영(system)으로 바꿀 수 없습니다. 전용 표로 옮기는 절차"
                "(docs/승격-경로.md)를 따르세요."
            )
    if one.get("is_active") is False and found.is_active:
        count = _live_objects(db, found)
        out.warnings.append(
            f"타입 {found.slug}: 비활성으로 바꿉니다. "
            f"객체({bounded.shown(count, unit='개')})는 남지만 메뉴와 만들기에서 빠집니다."
        )
    if one.get("key_policy") == "required" and found.key_policy != "required":
        out.warnings.append(
            f"타입 {found.slug}: 식별자를 필수로 바꿉니다. **식별자가 없는 기존 객체는 "
            "고칠 때 걸립니다.**"
        )
    if "interface_slugs" in one:
        out.warnings.extend(
            interfaces.unimplement_risks(
                db,
                found.slug,
                found.interface_slugs or [],
                interfaces.normalized_slugs(one["interface_slugs"]),
            )
        )


def _revision_shape(after: interfaces.Catalog, slug: str, key: str) -> revision.Shape | None:
    """적용이 만들 상태에서 그 타입의 그 속성 모양 — 타입의 속성 위에 구현 인터페이스의 공통
    속성을 얹어 본다."""
    entry = after.types.get(slug)
    if entry is None:
        return None
    props = dict(entry.props)
    if entry.interfaces:
        try:
            wanted, _collisions = interfaces.contract(after, entry.interfaces)
        except KeyError:
            # 없는 인터페이스 — 그 오류는 인터페이스 검사가 말한다.
            wanted = {}
        props.update({name: prop for name, (prop, _iface) in wanted.items()})
    found = props.get(key)
    if found is None:
        return None
    return revision.Shape(
        label=found.label or key, data_type=found.shape.data_type, multi=found.shape.multi
    )


def _plan_revision(
    slug: str,
    object_type: ObjectType | None,
    one: dict[str, Any],
    after: interfaces.Catalog,
    out: Plan,
) -> None:
    """개정 칸(ADR 0041) — **적용이 만들 상태 그대로** 본다(수량 칸과 같은 무늬). 파일이 개정
    칸을 새로 정했으면 「될 수 없는 칸」, 지금의 개정 칸을 파일의 속성이 바꾸면 「개정 칸이라
    못 바꾼다」."""
    current = object_type.revision_key if object_type is not None else ""
    key = one.get("revision_key", current)
    if not isinstance(key, str) or not key:
        return
    label = str(one.get("label") or (object_type.label if object_type is not None else slug))
    found = _revision_shape(after, slug, key)
    if key != current:
        message = revision.problem(key, found, type_label=label)
    else:
        message = revision.breaking(key, found, type_label=label)
    if message:
        out.errors.append(f"타입 {slug}: {message}")


def _plan_untouched_revisions(
    types: dict[str, ObjectType],
    incoming: set[str],
    after: interfaces.Catalog,
    out: Plan,
) -> None:
    for slug, object_type in sorted(types.items()):
        if slug in incoming or not object_type.revision_key:
            continue
        key = object_type.revision_key
        message = revision.breaking(
            key, _revision_shape(after, slug, key), type_label=object_type.label
        )
        if message:
            out.errors.append(f"타입 {slug}: {message}")


def _plan_quantity(
    db: Session, slug: str, relation: RelationType | None, one: dict[str, Any], out: Plan
) -> None:
    """수량 칸(ADR 0040) — **적용이 만들 상태 그대로** 본다: 지금 속성 위에 파일의 속성을 얹고,
    파일이 적은(또는 지금의) 수량 칸이 그중 숫자 · 값 하나인 속성인가. 파일이 수량 칸을 새로
    정했으면 「될 수 없는 칸」, 지금의 수량 칸을 파일의 속성이 바꾸면 「수량 칸이라 못
    바꾼다」."""
    current = relation.quantity_key if relation is not None else ""
    key = one.get("quantity_key", current)
    if not isinstance(key, str) or not key:
        return
    after = quantity.shapes(db, relation.id) if relation is not None else {}
    for prop in one.get("properties") or []:
        name = prop.get("key")
        if not isinstance(name, str):
            continue
        before = after.get(name)
        after[name] = quantity.Shape(
            label=str(prop.get("label") or (before.label if before else name)),
            data_type=str(prop.get("data_type") or (before.data_type if before else "text")),
            multi=bool(prop.get("multi", before.multi if before else False)),
        )
    label = str(one.get("label") or (relation.label if relation is not None else slug))
    if key != current:
        message = quantity.problem(key, after.get(key), kind_label=label)
    else:
        message = quantity.breaking(key, after.get(key), kind_label=label)
    if message:
        out.errors.append(f"관계 {slug}: {message}")


def _warn_relation_risks(
    db: Session, found: RelationType, one: dict[str, Any], out: Plan
) -> None:
    tightening = {
        "many_to_many": 0,
        "one_to_many": 1,
        "many_to_one": 1,
        "one_to_one": 2,
    }
    new = one.get("cardinality")
    if new and tightening.get(new, 0) > tightening.get(found.cardinality, 0):
        count = bounded.count(
            db, select(ObjectRelation.id).where(ObjectRelation.relation == found.slug)
        )
        out.warnings.append(
            f"관계 {found.slug}: 개수 제약을 조입니다({found.cardinality} -> {new}). "
            f"이미 맺힌 관계({bounded.shown(count, unit='개')})는 **그대로 남고, 새로 맺을 "
            "때만** 걸립니다 — 이미 어긴 것이 있는지 먼저 보세요."
        )


# --- 적용 -------------------------------------------------------------------


def take_snapshot(db: Session, user: User, *, reason: str) -> OntologySnapshot:
    """지금 정의를 통째로 남긴다. **부르는 쪽이 커밋한다.**

    가져오기 화면과 묶음 가져오기가 같이 쓴다 — 따로 적으면 한쪽 스냅샷에만 빠지는 칸이
    생기고, 그 차이는 되돌리는 날에야 드러난다.
    """
    row = OntologySnapshot(
        actor_id=user.id,
        # **그때의 이름을 박는다.** 계정이 지워지면 누가 했는지 모르게 되는데,
        # 그건 되돌릴 자리가 존재하는 이유와 정면으로 어긋난다.
        actor_label=user.display_name or user.email,
        reason=reason,
        schema=capture(db),
    )
    db.add(row)
    db.flush()
    return row


def capture(db: Session) -> dict[str, Any]:
    """지금 정의 전부를 한 덩어리로 — **되돌릴 자리에 담을 것.**"""
    groups = [
        {name: getattr(row, name) for name in sorted(GROUP_FIELDS)}
        # `parent_slug` 는 모델의 property 라 위 한 줄로 함께 담긴다 — 되돌릴 때 그대로
        # 다시 읽힌다(`apply` 가 slug 로 푼다).
        for row in db.scalars(select(NavGroup).order_by(NavGroup.sort_order))
    ]
    group_slugs = {row.id: row.slug for row in db.scalars(select(NavGroup))}

    # 인터페이스는 **타입보다 앞에** 담는다 — 되돌릴 때 구현하는 쪽보다 먼저 서야 한다.
    ifaces: list[dict[str, Any]] = []
    for iface in db.scalars(
        select(ObjectInterface).order_by(ObjectInterface.sort_order, ObjectInterface.slug)
    ):
        one = {
            name: getattr(iface, name) for name in sorted(INTERFACE_FIELDS - {"properties"})
        }
        one["properties"] = _captured_properties(db, "interface", iface.id)
        ifaces.append(one)

    types = []
    for row in db.scalars(select(ObjectType).order_by(ObjectType.sort_order)):
        one = {
            name: getattr(row, name)
            for name in sorted(TYPE_FIELDS - {"nav_group_slug", "properties"})
        }
        one["nav_group_slug"] = group_slugs.get(row.nav_group_id) if row.nav_group_id else None
        one["properties"] = _captured_properties(db, "type", row.id)
        types.append(one)

    relations: list[dict[str, Any]] = []
    for kind in db.scalars(select(RelationType).order_by(RelationType.sort_order)):
        one = {name: getattr(kind, name) for name in sorted(RELATION_FIELDS - {"properties"})}
        # 관계에 붙은 속성 정의도 함께 담는다 — 안 담으면 되돌릴 때 그것만 안 돌아온다.
        one["properties"] = _captured_properties(db, "relation", kind.id)
        relations.append(one)
    return {
        "groups": groups,
        "interfaces": ifaces,
        "types": types,
        "relation_types": relations,
    }


def _captured_properties(
    db: Session, owner_kind: str, owner_id: uuid.UUID
) -> list[dict[str, Any]]:
    return [
        {name: getattr(prop, name) for name in sorted(PROPERTY_FIELDS)}
        for prop in db.scalars(
            select(PropertyDef)
            .where(PropertyDef.owner_kind == owner_kind, PropertyDef.owner_id == owner_id)
            .order_by(PropertyDef.sort_order)
        )
    ]


def upgrade_snapshot(schema: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """옛 스냅샷을 지금 모양으로 — **되돌리기만 쓴다.**

    인터페이스 전의 스냅샷은 타입마다 `parent_slug` 를 담고 있다. 가져오기는 그 칸을 거절하므로
    (조용히 무시하면 보낸 쪽은 계층이 적용된 줄 안다) 그대로 되돌리면 **옛 스냅샷이 전부 못
    쓰게 된다.** 되돌리기에서만 떼고, 뗀 것을 경고로 말한다 — 정의 파일 · 묶음은 여전히
    거절한다.
    """
    notes: list[str] = []
    types: list[dict[str, Any]] = []
    for one in schema.get("types") or []:
        if "parent_slug" in one:
            one = dict(one)
            parent = one.pop("parent_slug")
            if parent:
                notes.append(
                    f"타입 {one.get('slug')}: 옛 상위 타입 {parent} 는 되돌리지 않습니다 — "
                    "상위 타입은 없어졌습니다(인터페이스로 다시 적으세요)."
                )
        types.append(one)
    return {**schema, "types": types}, notes


def _assign(
    row: Any,
    payload: dict[str, Any],
    fields: set[str],
    *,
    position: int | None = None,
    derived: tuple[str, ...] = (),
) -> None:
    """**보낸 것만 바꾼다.** 안 보낸 칸은 그대로다.

    `position` 은 **새로 만들 때만** 쓴다: 순서를 안 적었으면 **적은 차례를 그대로
    쓴다.** 안 그러면 전부 0 이 되어 이름순으로 서고, 스키마에 적어 둔 순서(대개
    사람이 읽는 차례)가 조용히 뒤집힌다 — 기계가 200개를 보내면서 매번 번호를
    매기게 하는 것도 답이 아니다.
    """
    # `derived` 는 **그대로 대입하면 안 되는** 칸이다 — 스키마에는 slug 로 오고 행에는 id 로
    # 있거나(묶음의 `parent_slug`, 타입의 `nav_group_slug`), 담기 전에 정리해야 하는 것
    # (`interface_slugs` · `extends_slugs` 는 정렬해서 담는다).
    for name in fields:
        if name in payload and name not in ("slug", "key", "properties", *derived):
            setattr(row, name, payload[name])
    if position is not None and "sort_order" not in payload:
        row.sort_order = position * 10


def _apply_properties(
    db: Session, owner_kind: str, owner_id: uuid.UUID, payloads: list[dict[str, Any]]
) -> None:
    """속성 정의를 적는다 — 타입 · 관계 종류 · 인터페이스가 같은 길이다."""
    for at, prop in enumerate(payloads):
        key = prop["key"]
        prop_row = db.scalar(
            select(PropertyDef).where(
                PropertyDef.owner_kind == owner_kind,
                PropertyDef.owner_id == owner_id,
                PropertyDef.key == key,
            )
        )
        if prop_row is None:
            prop_row = PropertyDef(
                owner_kind=owner_kind,
                owner_id=owner_id,
                key=key,
                label=prop.get("label", key),
                data_type=prop.get("data_type", "text"),
            )
            db.add(prop_row)
            _assign(prop_row, prop, PROPERTY_FIELDS, position=at)
        else:
            _assign(prop_row, prop, PROPERTY_FIELDS)
    db.flush()


def apply(
    db: Session,
    payload: dict[str, Any],
    *,
    source: str = "",
    actor: User | None = None,
    reason: str = "정의 가져오기",
    keep_reserved: bool = False,
    in_request: bool = False,
    before_apply: Callable[[Plan], None] | None = None,
    hint: str = "",
) -> Plan:
    """**한 트랜잭션으로** 적용한다. 부르는 쪽이 커밋한다.

    `before_apply` 는 계획을 세운 뒤 · 쓰기 전에 그 계획을 본다 — 미리 본 지문과 견준다
    (`planview.require_fingerprint`). `in_request` 면 값이 많은 종류 변경이 든 계획을 쓰지 않고
    ONTOLOGY-115 를 낸다(`deferred_refusal` — `hint` 를 덧붙인다).

    중간에 실패하면 반쯤 만들어진 온톨로지가 남지 않는다 — 그것이 이 함수가
    존재하는 이유다.

    순서: 묶음 → 인터페이스 → 타입(과 파일에 적힌 속성) → **인터페이스를 따라 바뀌는 속성** →
    타입의 화면 모양 검증 → 관계 종류. 화면 모양은 구현으로 생긴 속성을 가리킬 수 있어 그 뒤다.
    """
    prepared = plan(
        db, payload, source=source, keep_reserved=keep_reserved, in_request=in_request
    )
    if prepared.errors:
        return prepared
    if before_apply is not None:
        before_apply(prepared)
    if prepared.deferred:
        raise deferred_refusal(prepared, hint=hint)
    payload = _lifted(payload)

    for index, one in enumerate(payload.get("groups") or []):
        slug = one["slug"]
        group_row = db.scalar(select(NavGroup).where(NavGroup.slug == slug))
        fresh = group_row is None
        if group_row is None:
            group_row = NavGroup(slug=slug, label=one.get("label", slug))
            db.add(group_row)
        _assign(
            group_row,
            one,
            GROUP_FIELDS,
            position=index if fresh else None,
            derived=("parent_slug",),
        )
    db.flush()

    groups = {row.slug: row for row in db.scalars(select(NavGroup))}
    # **상위는 두 번째 바퀴에 앉힌다** — 상위 묶음이 파일에서 뒤에 올 수 있다(한 번에 보내는
    # 것이 이 엔드포인트의 요점이라 순서를 사람이 맞추게 하지 않는다).
    for one in payload.get("groups") or []:
        if "parent_slug" not in one:
            continue
        row = groups[one["slug"]]
        wanted = one["parent_slug"]
        parent = groups.get(wanted) if wanted else None
        row.parent_id = parent.id if parent else None
    db.flush()

    written_ifaces: list[tuple[ObjectInterface, dict[str, Any]]] = []
    for index, one in enumerate(payload.get("interfaces") or []):
        slug = one["slug"]
        iface = db.scalar(select(ObjectInterface).where(ObjectInterface.slug == slug))
        fresh = iface is None
        if iface is None:
            iface = ObjectInterface(slug=slug, label=one.get("label", slug))
            db.add(iface)
        _assign(
            iface,
            one,
            INTERFACE_FIELDS,
            position=index if fresh else None,
            derived=("extends_slugs", "list_view"),
        )
        if "extends_slugs" in one:
            iface.extends_slugs = interfaces.normalized_slugs(one["extends_slugs"])
        if source:
            iface.managed_by = source
        # 공통 속성만 바뀌어도 인터페이스가 바뀐 것이다 — RDF 캐시가 이 시각으로 안다.
        iface.updated_at = datetime.now(UTC)
        db.flush()
        _apply_properties(db, "interface", iface.id, one.get("properties") or [])
        written_ifaces.append((iface, one))
    if written_ifaces:
        # 목록 모양은 공통 속성이 **다 선 뒤에** — 상위 인터페이스에서 이어받은 것도 가리킨다.
        catalog = interfaces.load(db)
        for iface, one in written_ifaces:
            if "list_view" in one:
                iface.list_view = views.validate_list_view(
                    one["list_view"] or {},
                    interfaces.interface_fields(catalog, iface.slug),
                    allowed=views.INTERFACE_LIST_KEYS,
                    extra_fields=views.INTERFACE_FIELDS,
                )

    written_types: list[ObjectType] = []
    #: 고치기 전의 폼 · 상세 — 저장된 그대로 돌아온 것인지(`_heals`) 견줄 값.
    stored_views: dict[str, dict[str, dict[str, Any]]] = {}
    for index, one in enumerate(payload.get("types") or []):
        slug = one["slug"]
        object_type = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
        fresh = object_type is None
        if object_type is None:
            object_type = ObjectType(slug=slug, label=one.get("label", slug))
            db.add(object_type)
        else:
            stored_views[slug] = {
                name: dict(getattr(object_type, name) or {})
                for name in ("form_view", "detail_view")
            }
        core_was = bool(object_type.core)
        _assign(
            object_type,
            one,
            TYPE_FIELDS,
            position=index if fresh else None,
            derived=("nav_group_slug", "interface_slugs"),
        )
        if "interface_slugs" in one:
            object_type.interface_slugs = interfaces.normalized_slugs(one["interface_slugs"])
        if "core" in one and bool(object_type.core) != core_was:
            # **공개를 켜고 끈 일은 화면과 같은 기록을 남긴다**(`ontology.type.core`).
            # 파일로 켠 것만 기록이 없으면, 「언제 누가 이 타입을 밖에 열었나」 를 물었을 때
            # 어떤 길로 열렸느냐에 따라 답이 있기도 없기도 하다.
            audit.record(
                db,
                action="ontology.type.core",
                actor=actor,
                target_table="object_types",
                target_id=object_type.id,
                target_label=slug,
                changes={"core": bool(object_type.core), "was": core_was},
                reason="정의 가져오기",
            )
        if source:
            object_type.managed_by = source
        if "nav_group_slug" in one:
            group = groups.get(one["nav_group_slug"]) if one["nav_group_slug"] else None
            object_type.nav_group_id = group.id if group else None
        db.flush()
        _apply_properties(db, "type", object_type.id, one.get("properties") or [])
        written_types.append(object_type)

    # **인터페이스를 따라 바뀌는 속성** — 계획이 낸 그대로. 파일에 없던 구현 타입도 여기서
    # 바뀐다(뺀 고를 값은 그 상태 흐름에서도 뺀다 — `apply_bindings`).
    interfaces.apply_bindings(db, prepared.bindings)
    # 파일이 고친 타입 속성의 고를 값 — 뺀 값은 상태 흐름에서도 뺀다(ADR 0121 §8).
    _follow_flows(db, written_types)

    # **종류가 바뀐 속성의 저장값** — 정의를 다 고친 뒤, 화면 모양을 검증하기 전에(숫자가
    # 아니게 된 칸의 롤업을 여기서 걷는다).
    if prepared.retypes:
        converted = retype.apply(db, actor, prepared.retypes, reason=reason)
        if converted.errors:
            prepared.errors.extend(converted.errors)
            return prepared

    # **속성을 다 세우고 뷰를 검증한다** — 뷰가 그 속성(구현으로 생긴 것까지)을 가리킨다.
    # 계획(`_check_type_views`)이 같은 값을 이미 봤다 — 여기서 거절되면 둘이 갈린 것이다.
    sent_views = {str(one["slug"]): one for one in payload.get("types") or []}
    for object_type in written_types:
        defs = list(
            db.scalars(
                select(PropertyDef).where(
                    PropertyDef.owner_kind == "type", PropertyDef.owner_id == object_type.id
                )
            )
        )
        for name in ("form_view", "detail_view"):
            stored = stored_views.get(object_type.slug, {}).get(name, {})
            if _heals(sent_views.get(object_type.slug, {}), name, stored):
                # 안 보냈거나 저장된 그대로면 빈 묶음을 걷고 본다(`_views_of` 와 같다).
                setattr(
                    object_type,
                    name,
                    views.prune_sections(getattr(object_type, name) or {}, defs),
                )
        object_type.list_view = views.validate_list_view(object_type.list_view or {}, defs)
        object_type.label_prefix = views.validate_label_prefix(object_type.label_prefix, defs)
        restrictions.require_names_open(db, object_type)
        object_type.form_view = views.validate_form_view(
            object_type.form_view or {}, defs, what="폼 화면"
        )
        object_type.detail_view = views.validate_form_view(
            object_type.detail_view or {}, defs, what="상세 화면"
        )

    for index, one in enumerate(payload.get("relation_types") or []):
        slug = one["slug"]
        relation = db.scalar(select(RelationType).where(RelationType.slug == slug))
        fresh = relation is None
        flags = _relation_flags(relation, one)
        if relation is None:
            relation = RelationType(slug=slug, label=one.get("label", slug))
            db.add(relation)
        _assign(relation, one, RELATION_FIELDS, position=index if fresh else None)
        relation.transitive, relation.acyclic = flags
        db.flush()
        # **관계에도 속성이 붙는다** — 근거 건수 · 근거 종류처럼 선 자체에 딸린 값.
        _apply_properties(db, "relation", relation.id, one.get("properties") or [])
        if source:
            relation.managed_by = source

    db.flush()
    return prepared
