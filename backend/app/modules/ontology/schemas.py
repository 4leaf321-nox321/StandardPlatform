"""메타모델 API 형태.

**슬러그·키의 규칙은 여기 적지 않는다.** `services.require_slug` 가 정본이다 —
pydantic 패턴에도 적으면 두 벌이 되고, 그때 한쪽만 고쳐지면 「화면에서는 되는데
저장이 안 되는」 값이 생긴다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from app.modules.checks.schemas import DefinitionCheckOut
from app.modules.ontology.models import SCOPE_MAX


class NavGroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    label: str
    icon: str
    audience: str
    parent_slug: str | None = None
    """상위 묶음 — 사이드바를 두 단계로 세운다. 없으면 맨 위 묶음이다."""
    color: str = ""
    """이 묶음의 색(`#rrggbb`) — 비우면 화면이 순서대로 팔레트에서 준다. 그래프의 색은
    타입이 아니라 **묶음**이 정한다(타입이 백 개면 색 백 개를 구별할 수 없다)."""
    sort_order: int
    is_active: bool


class NavGroupWriteRequest(BaseModel):
    slug: str
    label: str = Field(min_length=1, max_length=64)
    icon: str = Field(default="", max_length=40)
    audience: str = "everyone"
    parent_slug: str | None = None
    """상위 묶음의 slug. **두 단계까지다** — 상위가 이미 상위를 가졌으면 거절한다."""
    color: str = ""
    """`#rrggbb` 또는 빈 값(순서대로 받음)."""
    sort_order: int = 0
    is_active: bool = True


class PropertyDefOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_kind: str
    owner_id: uuid.UUID
    key: str
    label: str
    data_type: str
    unit: str
    help: str
    required: bool
    multi: bool
    enum_options: list[str] | None
    ref_type_slug: str | None
    inverse_label: str = ""
    """`object_ref` 를 상대 쪽에서 읽는 말 — 「과제」 칸의 역은 「개발모델」."""
    min_value: float | None
    max_value: float | None
    decimals: int | None
    pattern: str | None
    accept: str | None = None
    """`file` 칸이 받는 것 — `image` 면 이미지만(ADR 0012)."""
    default_value: Any | None
    unique: bool
    section: str
    sort_order: int
    interface_slug: str | None = None
    """이 속성이 **공통 속성**이면 그것을 정한 인터페이스 — 모양(종류 · 고를 값 · 규칙)은
    거기서 수정한다. 타입의 속성에만 붙는다."""


class PropertyCreatedOut(PropertyDefOut):
    """새 속성 — 예전에 지운 같은 키의 속성이 남긴 값이 있으면 그 수와 경고를 함께 싣는다."""

    revived: int = 0
    """그 키에 값이 남아 있던 객체(지운 객체 포함) — 이 속성으로 다시 보인다. 상한(2만)을
    넘으면 상한 + 1."""
    warnings: list[str] = Field(default_factory=list)


class PropertyDefWriteRequest(BaseModel):
    key: str
    label: str = Field(min_length=1, max_length=64)
    data_type: str
    unit: str = Field(default="", max_length=24)
    help: str = Field(default="", max_length=200)
    required: bool = False
    multi: bool = False
    enum_options: list[str] | None = None
    ref_type_slug: str | None = None
    inverse_label: str = Field(default="", max_length=64)
    min_value: float | None = None
    max_value: float | None = None
    decimals: int | None = Field(default=None, ge=0, le=10)
    pattern: str | None = Field(default=None, max_length=200)
    accept: str | None = Field(default=None, max_length=16)
    """`file` 칸만 — `image` 면 서버가 이미지로 읽은 것만 붙는다(ADR 0012)."""
    default_value: Any | None = None
    unique: bool = False
    section: str = Field(default="", max_length=48)
    sort_order: int = 0


class ObjectTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    label: str
    icon: str
    description: str
    sort_order: int
    nav_group_id: uuid.UUID | None
    nav_group_slug: str | None
    kind_class: str
    system_source: str
    """`kind_class='system'` 이면 어느 원 표를 비추는가(`workspace` · `user` …).
    아니면 빈 값."""
    entry_policy: str
    core: bool = False
    """**바깥 시스템에 여는 타입인가** — 켜면 `/api/core` 로 나간다. 켜는 순간 이 타입의
    slug 와 속성 key 가 남의 시스템 코드에 박히는 **약속**이 된다."""
    managed_by: str = ""
    """빈 값이면 이 설치의 정의, `hub` 면 허브가 내려준 것 — 화면은 고치는 단추를 감춘다."""
    interface_slugs: list[str] = Field(default_factory=list)
    """구현하는 인터페이스(ADR 0006) — 그 공통 속성을 같은 키 · 같은 모양으로 가진다."""
    key_policy: str
    key_scope: str
    temporal_kind: str
    usage: str = "axis"
    """`axis`(축) · `log`(기록, ADR 0011) — 기록은 통합 검색 · 축의 상세 · 그래프에서 건수로
    선다."""
    revision_key: str = ""
    """개정 칸(ADR 0041) — 이 타입의 판을 적는 속성(글자 · 고르기 · 숫자, 값 하나)의 키. 계보
    관계의 원천이면 선이 맺힐 때 이 값이 박히고, 바뀌면 파생물이 낡음이다. 비었으면 개정 칸이
    없어 객체의 바뀐 때로 판정한다."""
    scope: str = ""
    """자료 범위 표지(ADR 0083) — 이 타입의 기록이 어느 범위의 자료인가(「국내」 · 「해외」 ·
    「plm」 같은 설치의 말). 비면 미지정. 목록 · 통계 · 지표 · 분석의 응답 `scope` 가 이것을
    모은다."""
    list_view: dict[str, Any]
    form_view: dict[str, Any]
    detail_view: dict[str, Any]
    title_template: str
    label_prefix: str = ""
    """**이름 앞에 붙일 값(앞머리)**(ADR 0088) — 칸 하나(`properties.section_no` · 기본 칸). 그
    타입의 객체가 목록 · 상세 제목 · 참조 링크 · 관계 목록 · 검색 · 검토함 · 트리에서 이 값을
    이름 앞에 붙여 보인다(응답의 `display_label`). 저장된 이름(`label`)은 그대로. 비면 없음."""
    is_active: bool
    object_count: int
    """이 타입의 객체가 몇 개인가. **지우기 전에 무엇이 걸렸는지 알아야 한다** —
    그 물음에 답할 자리가 목록 자체여야 한다."""


class ObjectTypeWriteRequest(BaseModel):
    slug: str
    label: str = Field(min_length=1, max_length=64)
    icon: str = Field(default="", max_length=40)
    description: str = ""
    sort_order: int = 0
    nav_group_slug: str | None = None
    """NULL 이면 사이드바에 안 선다. 어휘 축은 대개 그렇다."""
    interface_slugs: list[str] = Field(default_factory=list)
    """구현할 인터페이스. 없는 공통 속성은 만들고, 같은 모양이면 채택하고, **다르면
    거절한다.**"""
    parent_slug: SkipJsonSchema[str | None] = None
    """**없어진 칸**(상위 타입) — 받으면 이유를 말하고 거절한다(ONTOLOGY-28). 조용히 무시하면
    보낸 쪽은 계층이 적용된 줄 안다. 스키마에는 안 싣는다."""
    kind_class: str = "record"
    system_source: str = ""
    entry_policy: str = "open"
    key_policy: str = "none"
    key_scope: str = "global"
    temporal_kind: str = "evergreen"
    usage: str = "axis"
    """`axis`(축) · `log`(기록)."""
    revision_key: str = Field(default="", max_length=48)
    """개정 칸 — 이 타입의 글자 · 고르기 · 숫자 속성(값 하나)의 키. 만들 때는 속성이 아직
    없으므로 대개 비운다."""
    scope: str = Field(default="", max_length=SCOPE_MAX)
    """자료 범위 표지(ADR 0083) — 비우면 미지정."""
    core: bool = False
    list_view: dict[str, Any] = Field(default_factory=dict)
    form_view: dict[str, Any] = Field(default_factory=dict)
    detail_view: dict[str, Any] = Field(default_factory=dict)
    title_template: str = ""
    label_prefix: str = Field(default="", max_length=80)
    """이름 앞에 붙일 값(앞머리, ADR 0088) — 칸 하나. 만들 때는 속성이 아직 없으므로 기본 칸만
    쓸 수 있다(식별자 · 상태 …). 대개 비우고 속성을 만든 뒤 수정한다."""
    is_active: bool = True


class ObjectTypePatchRequest(BaseModel):
    """타입 부분 수정 — **「안 보낸 것」 과 「비운 것」 을 구별한다.**

    전체 교체로 두면 화면이 `list_view` 를 안 실어 보낸 날 그 설정이 통째로
    날아가고, **그 손실은 저장한 사람 눈에 안 보인다.** 무엇을 보냈는지는
    `model_fields_set` 이 안다 — `None` 을 기본값으로 둔 것과 명시적으로 `null`
    을 보낸 것이 그래야 갈린다(묶음에서 빼기가 그 경우다).
    """

    label: str | None = Field(default=None, min_length=1, max_length=64)
    icon: str | None = Field(default=None, max_length=40)
    description: str | None = None
    sort_order: int | None = None
    nav_group_slug: str | None = None
    """`null` 을 명시하면 사이드바에서 뺀다. 안 보내면 그대로 둔다."""
    interface_slugs: list[str] | None = None
    """구현할 인터페이스 전부(보낸 목록으로 바뀐다). 빼면 **구현 해제** — 속성은 남는다."""
    parent_slug: SkipJsonSchema[str | None] = None
    """없어진 칸 — 받으면 거절한다(ONTOLOGY-28)."""
    kind_class: str | None = None
    system_source: str | None = None
    entry_policy: str | None = None
    key_policy: str | None = None
    key_scope: str | None = None
    temporal_kind: str | None = None
    usage: str | None = None
    revision_key: str | None = Field(default=None, max_length=48)
    """개정 칸 — 빈 글자(`""`)는 개정 칸을 비운다. 바꾸면 그 타입을 원천으로 둔 계보 선의
    고정이 판정을 지키며 옮겨진다(ADR 0041)."""
    scope: str | None = Field(default=None, max_length=SCOPE_MAX)
    """자료 범위 표지(ADR 0083) — 빈 글자(`""`)는 미지정으로 되돌린다."""
    core: bool | None = None
    list_view: dict[str, Any] | None = None
    form_view: dict[str, Any] | None = None
    detail_view: dict[str, Any] | None = None
    title_template: str | None = None
    label_prefix: str | None = Field(default=None, max_length=80)
    """이름 앞에 붙일 값(앞머리, ADR 0088) — 빈 글자(`""`)는 앞머리를 뺀다."""
    is_active: bool | None = None


class NavGroupPatchRequest(BaseModel):
    """묶음 부분 수정. 같은 이유로 전체 교체가 아니다."""

    label: str | None = Field(default=None, min_length=1, max_length=64)
    icon: str | None = Field(default=None, max_length=40)
    audience: str | None = None
    parent_slug: str | None = None
    """빈 문자열(`""`)을 보내면 **맨 위로 올린다** — null 은 「안 보냄」 과 구별되지 않는다."""
    color: str | None = None
    """`#rrggbb`, 또는 빈 문자열로 보내면 **순서대로 받기**로 되돌린다."""
    sort_order: int | None = None
    is_active: bool | None = None


class RelationTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    label: str
    inverse_label: str
    description: str
    directed: bool
    transitive: bool
    acyclic: bool
    cardinality: str
    effectivity: bool = False
    """유효 기간을 받는가(ADR 0039) — 켜면 선마다 `valid_from`(포함) · `valid_to`(제외)."""
    quantity_key: str = ""
    """수량 칸(ADR 0040) — 이 종류의 숫자 관계 속성 하나의 키. 전개(BOM)가 관계마다 「부모
    하나에 자식 몇 개」 로 읽고 경로를 따라 곱한다. 비었으면 모든 관계가 1개다."""
    lineage_source: str = ""
    """계보 관계인가, 어느 끝이 원천인가(ADR 0041) — `""`(계보 아님) · `src`(출발이 원천) ·
    `dst`(도착이 원천). 원천은 만드는 데 쓰인 것이고 다른 끝이 파생물이다."""
    src_type_slugs: list[str] | None
    dst_type_slugs: list[str] | None
    managed_by: str = ""
    sort_order: int
    is_active: bool
    properties: list[PropertyDefOut] = Field(default_factory=list)
    """이 종류의 관계 속성(관계 자체에 붙는 값 — 근거 건수 · 수량 …). 정의 가져오기로
    추가한다."""


class RelationTypeWriteRequest(BaseModel):
    slug: str
    label: str = Field(min_length=1, max_length=64)
    inverse_label: str = Field(default="", max_length=64)
    description: str = ""
    directed: bool = True
    transitive: bool = False
    acyclic: bool = False
    cardinality: str = "many_to_many"
    effectivity: bool = False
    quantity_key: str = Field(default="", max_length=48)
    """수량 칸 — 이 종류의 숫자 관계 속성의 키. 만들 때는 관계 속성이 아직 없으므로 대개
    비운다."""
    lineage_source: str = Field(default="", max_length=8)
    """계보의 원천 끝 — `""` · `src` · `dst`. 방향 있는 종류만."""
    src_type_slugs: list[str] | None = None
    dst_type_slugs: list[str] | None = None
    sort_order: int = 0
    is_active: bool = True


class RelationTypePatchRequest(BaseModel):
    """**보낸 것만 바꾼다.** 허용 타입을 비우려면 `null` 을 명시한다."""

    label: str | None = Field(default=None, min_length=1, max_length=64)
    inverse_label: str | None = Field(default=None, max_length=64)
    description: str | None = None
    directed: bool | None = None
    transitive: bool | None = None
    acyclic: bool | None = None
    cardinality: str | None = None
    effectivity: bool | None = None
    """끄려면 기간이 든 관계가 없어야 한다 — 있으면 거절한다(그 기간이 뜻을 잃는다)."""
    quantity_key: str | None = Field(default=None, max_length=48)
    """수량 칸 — 이 종류의 숫자 · 값 하나 관계 속성의 키. 빈 글자(`""`)는 수량 칸을 비운다."""
    lineage_source: str | None = Field(default=None, max_length=8)
    """계보의 원천 끝 — `""`(계보 끄기) · `src` · `dst`. 켜거나 끝을 바꾸면 이 종류의 선 전부를
    지금 값으로 다시 고정하고, 끄면 고정을 비운다(ADR 0041)."""
    src_type_slugs: list[str] | None = None
    dst_type_slugs: list[str] | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class TypeRuleOut(BaseModel):
    """그 타입의 켜진 데이터 규칙 하나(ADR 0120) — **이 조건에 맞는 객체는 위반**이다. AI 가
    데이터를 넣기 전에 이 설치의 약속을 안다. 위반 수는 `GET /api/data-rules`."""

    name: str
    summary: str
    conditions: list[dict[str, Any]]
    basis: str
    severity: str
    workspace_slug: str | None
    """있으면 그 부서가 가진 객체만 보는 규칙."""


class TypeFlowStepOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source: str = Field(alias="from")
    target: str = Field(alias="to")
    action: str | None = None
    """있으면 그 행동(키)으로만 간다."""


class TypeFlowOut(BaseModel):
    """그 타입의 상태 흐름 하나(ADR 0121) — **이 속성은 이 걸음으로만 바뀐다.** AI 가 값을
    바꾸기 전에 갈 수 있는 값을 안다. 막기(`block`)면 흐름 밖 수정은 409(FLOWS-0001)로
    거절되고, 경고만(`warn`)이면 받되 기록에 남는다."""

    property: str
    label: str
    mode: str
    initial: list[str]
    """만들 때 · 빈 값에서 처음 정할 때 쓸 수 있는 값 — 비면 아무 값."""
    steps: list[TypeFlowStepOut]


class TypeActionInputOut(BaseModel):
    """행동의 입력 칸 하나 — 속성 정의와 같은 모양."""

    key: str
    label: str
    data_type: str
    required: bool = False
    enum_options: list[str] = Field(default_factory=list)
    ref_type_slug: str | None = None
    help: str = ""


class TypeActionOut(BaseModel):
    """그 타입의 켜진 행동 하나(ADR 0121 2단계) — 정해진 변경 여럿을 이름 하나로. AI 는 칸을
    하나씩 바꾸는 대신 행동을 부른다(미리 보기 → 사람의 확인 → 실행)."""

    key: str
    label: str
    description: str = ""
    run_by: str
    """`editors`(그 객체를 수정할 수 있는 사람) · `members`(소유 부서 구성원) ·
    `managers`(소유 부서 관리자 · 시스템 관리자)."""
    inputs: list[TypeActionInputOut]
    when: str
    """실행할 수 있을 때 — 사람의 말. 비면 언제나."""
    effects: list[str]
    """효과마다 한 줄 — 「단계 = 단종」 · 「대체됨 등록 — 입력 「대체 부품」」."""


class ObjectTypeSchema(ObjectTypeOut):
    """타입 하나 + 그 속성 정의 전부. 스키마 응답의 원소."""

    properties: list[PropertyDefOut]
    checked: DefinitionCheckOut | None = None
    """사람이 뜻을 확인했나(ADR 0118) — 「검증 뒤 바뀜」 은 늘, 「미검증」 은 검증된 타입이
    하나라도 있는 설치에서만 싣는다. null 이면 이 설치는 타입 검증을 쓰지 않는다."""
    rules: list[TypeRuleOut] = Field(default_factory=list)
    """켜진 데이터 규칙(ADR 0120) — 보는 사람이 못 보는 칸을 쓰는 규칙은 빠진다."""
    flows: list[TypeFlowOut] = Field(default_factory=list)
    """상태 흐름(ADR 0121) — 보는 사람이 못 보는 칸의 흐름은 빠진다."""
    actions: list[TypeActionOut] = Field(default_factory=list)
    """켜진 행동(ADR 0121 2단계) — 보는 사람이 못 보는 칸을 쓰는 행동은 빠진다."""


# --- 인터페이스 (ADR 0006) ------------------------------------------------------


class DefinitionUnlockOut(BaseModel):
    """원천 잠금을 푼 결과(ADR 0090)."""

    slug: str
    was: str
    """풀기 전에 잠근 원천 — 이미 풀려 있었으면 빈 값(아무것도 안 바뀐다)."""


class ObjectInterfaceOut(BaseModel):
    """여러 타입이 따르는 공통 모양."""

    id: uuid.UUID
    slug: str
    label: str
    icon: str
    description: str
    sort_order: int
    extends_slugs: list[str]
    """상위 인터페이스 — 그 공통 속성을 이어받는다."""
    list_view: dict[str, Any]
    managed_by: str = ""
    implementers: list[str] = Field(default_factory=list)
    """구현한 타입 — 상위 인터페이스를 거쳐 구현한 것까지."""
    object_count: int = 0
    """구현 타입들의 객체 수 합. 인터페이스 목록이 보여 줄 수."""


class ObjectInterfaceSchema(ObjectInterfaceOut):
    properties: list[PropertyDefOut]
    """이 인터페이스가 직접 정한 공통 속성(상위에서 이어받은 것은 그쪽에 있다)."""


class ObjectInterfaceWriteRequest(BaseModel):
    slug: str
    label: str = Field(min_length=1, max_length=64)
    icon: str = Field(default="", max_length=40)
    description: str = ""
    sort_order: int = 0
    extends_slugs: list[str] = Field(default_factory=list)
    list_view: dict[str, Any] = Field(default_factory=dict)


class ObjectInterfacePatchRequest(BaseModel):
    """**보낸 것만 바꾼다.** slug 는 안 바꾼다 — 구현 타입 · 참조가 그 값을 들고 있다."""

    label: str | None = Field(default=None, min_length=1, max_length=64)
    icon: str | None = Field(default=None, max_length=40)
    description: str | None = None
    sort_order: int | None = None
    extends_slugs: list[str] | None = None
    list_view: dict[str, Any] | None = None


class InterfaceUsageOut(BaseModel):
    """**지우기 전에 무엇이 가리키는지.** 하나라도 있으면 지우지 않는다."""

    slug: str
    implementers: list[str]
    """직접 구현한 타입 — 해제해야 지울 수 있다."""
    sub_interfaces: list[str]
    """이 인터페이스를 이어받는 인터페이스."""
    referenced_by: list[str]
    """이 인터페이스를 참조 대상으로 적은 속성(`타입.키`)."""
    relation_types: list[str]
    """관계 끝에 이 인터페이스를 적은 관계 종류."""


DeleteKind = Literal[
    "group", "type", "interface", "relation_type", "property", "interface_property"
]
"""지울 수 있는 정의의 종류 — `property` 는 타입의 속성, `interface_property` 는 공통 속성."""


class DeleteBlockOut(BaseModel):
    """지금 지우면 거절되는 이유 하나 — **삭제 경로가 내는 오류 그대로**(코드 · 문구)."""

    code: str
    message: str


class DeletePlanOut(BaseModel):
    """**지우기 전에 무엇이 막고, 무엇이 함께 사라지고, 무엇이 남는지.**

    삭제 경로와 같은 함수가 센다 — 미리 보기가 따로 세면 「미리 보기는 된다는데 지우면 거절」
    이 되고, 그때 어느 쪽이 맞는지 알 방법이 없다.
    """

    kind: DeleteKind
    slug: str
    key: str | None = None
    label: str
    allowed: bool
    """막는 것이 없다. 외부 공개 타입의 속성이면 `core_consumers` 를 보이고 확인을 받아
    `accept_core` 와 함께 지운다."""
    blocking: list[DeleteBlockOut]
    """먼저 할 일 — 첫째가 지금 지우면 받는 거절이다."""
    removes: list[str]
    """함께 사라지는 것."""
    keeps: list[str]
    """지워도 남는 것(속성의 저장값 · 구현 타입의 속성 …)."""
    warnings: list[str]
    """지울 수는 있지만 사람이 알아야 할 것."""
    core_consumers: list[str] = Field(default_factory=list)
    """외부 공개 타입의 속성이면 그 창구를 읽는 자격 — 비어 있지 않으면 확인이 필요하다."""
    purge_deleted: int = 0
    """타입이 지운 객체만 남겼으면 그 수 — 0 이 아니면 함께 **영구 삭제**되고 되돌릴 수 없다.
    삭제 요청에 `purge_deleted=true` 를 함께 보내야 한다(ADR 0008)."""
    managed_by: str = ""
    """그 정의를 잠근 원천(속성이면 주인 타입 · 인터페이스의) — 비어 있으면 잠금이 없다. 그
    원천이 제 정의를 지울 때는 `source` 에 같은 이름을 적는다(ADR 0090 보강)."""


class CheckItemOut(BaseModel):
    """정의 점검의 한 줄 — **지우거나 묶을 후보**(ADR 0092). 아무것도 안 바꾼다."""

    kind: str
    """`unused_field` · `interface_candidate` · `field_mismatch` · `unused_option` ·
    `empty_type` · `unused_relation` · `undescribed_core`(이름은 `kinds`)."""
    slug: str
    """타입 · 관계 종류의 slug — 인터페이스 후보 · 종류가 다른 같은 속성은 속성 키."""
    key: str | None = None
    label: str
    reason: str
    """왜 후보인가 — 사람에게 그대로 보인다."""
    next: str
    """다음 걸음 — 무엇으로 확인하고 무엇으로 바꾸나(MCP 도구 이름으로)."""
    types: list[str] = Field(default_factory=list)
    count: int | None = None
    estimated: bool = False
    """큰 타입의 표본에서 센 어림 — 표본에서 0건이어도 밖에 있을 수 있다."""
    managed_by: str = ""
    """원천이 잠근 정의 — 그 원천이 `source` 로 지우거나 잠금 해제 뒤에 사람이."""
    action: str = ""
    """화면이 바로 여는 삭제 미리 보기 — `delete_type` · `delete_property` ·
    `delete_relation` · 빈 값."""


class OntologyCheckOut(BaseModel):
    items: list[CheckItemOut]
    counts: dict[str, int]
    """종류마다 전체 수 — 종류마다 앞 100줄만 싣는다(`notes`)."""
    kinds: dict[str, str]
    """종류 → 화면 이름."""
    notes: list[str]


class RenameRequest(BaseModel):
    """속성 키 · 타입 slug 바꾸기(ADR 0093), 관계 종류 · 인터페이스 slug · 공통 속성 · 관계
    칸 키 바꾸기(ADR 0108) — `apply=false`(기본)면 계획만."""

    to: str = Field(min_length=1, max_length=64)
    apply: bool = False
    accept_core: bool = False
    """외부 공개 타입(공개 관계 종류 · 공개 타입이 구현한 인터페이스)이면 수신 시스템에
    통보했음을 확인 — 없으면 적용을 막는다."""
    expected_fingerprint: str | None = Field(default=None, max_length=128)
    """미리 본 계획의 지문(`fingerprint`) — 주면 적용 직전 계획이 그것과 같을 때만 바꾼다
    (다르면 ONTOLOGY-114). 안 주면 지금 계획대로."""


class RenamePlaceOut(BaseModel):
    what: str
    count: int


class RenameOut(BaseModel):
    """이름을 바꾸면 **무엇이 바뀌고(`places`) · 무엇을 알아야 하고(`warnings`) · 무엇이 막나
    (`errors`)**. 막는 것이 하나라도 있으면 적용하지 않는다."""

    kind: str
    """`property` · `type`(ADR 0093) · `relation` · `interface` · `interface_property` ·
    `relation_property`(ADR 0108)."""
    slug: str
    """타입 · 관계 종류 · 인터페이스의 (지금) slug."""
    key: str | None = None
    to: str
    label: str
    applied: bool
    objects: int
    """옮길 것의 수 — 속성 · 공통 속성은 값이 있는 객체, 관계 종류는 선, 관계 칸은 값이 있는
    선. 2만이 넘으면 작업으로(각 주소의 `…/job`)."""
    places: list[RenamePlaceOut]
    warnings: list[str]
    errors: list[str]
    core_consumers: list[str] = Field(default_factory=list)
    core: bool = False
    """외부에 공개된 것을 바꾸나 — 참이면 적용에 `accept_core` 가 있어야 한다(ONTOLOGY-46).
    `core_consumers` 는 읽을 수 있는 토큰이라 비어 있어도 공개일 수 있다."""
    snapshot_id: uuid.UUID | None = None
    fingerprint: str = ""
    """계획의 지문 — 작업의 적용이 「미리 본 것과 같은가」 를 본다. 요청 안에서 적용하면
    `expected_fingerprint` 에 그대로 보낸다(ONTOLOGY-114). 값 · 자리의 수는 안 담는다."""


class MoveRequest(BaseModel):
    """객체를 다른 타입으로 옮기기(ADR 0094) — `apply=false`(기본)면 계획만."""

    to: str = Field(min_length=1, max_length=64)
    """대상 타입 slug."""
    mapping: dict[str, str | None] = Field(default_factory=dict)
    """원 타입의 키 → 대상의 키(`null` 이면 그 값을 버린다). 적지 않은 키는 같은 키 → 같은
    이름 → 새로 만들기 차례로 고른다."""
    merge_duplicates: bool = False
    """대상에 같은 식별자의 객체가 있으면 옮긴 뒤 그 객체로 병합한다."""
    apply: bool = False
    accept_core: bool = False
    expected_fingerprint: str | None = Field(default=None, max_length=128)
    """미리 본 계획의 지문(`fingerprint`) — 주면 적용 직전 계획이 그것과 같을 때만 옮긴다
    (병합할 짝 · 버리는 값의 수 · 경고가 달라졌으면 ONTOLOGY-114). 안 주면 지금 계획대로."""


class MoveFieldOut(BaseModel):
    source: str
    label: str
    target: str | None
    action: str
    """`same` · `map` · `create` · `drop`."""
    values: int
    note: str
    blocked: bool


class MoveOut(BaseModel):
    """옮기면 **무엇이 어디로 가고 · 무엇이 남고 · 무엇이 막나**."""

    source: str
    target: str
    label: str
    applied: bool
    objects: int
    """옮길 객체(지운 것 포함) — 2만 건이 넘으면 작업으로(`…/move/job`)."""
    live: int
    duplicates: int
    """대상에 같은 식별자가 있는 객체."""
    fields: list[MoveFieldOut]
    places: list[RenamePlaceOut]
    warnings: list[str]
    errors: list[str]
    core_consumers: list[str] = Field(default_factory=list)
    snapshot_id: uuid.UUID | None = None
    moved: int = 0
    merged: int = 0
    fingerprint: str = ""
    """계획의 지문 — 칸 대응 · 버리는 값의 수 · 병합할 짝 · 경고를 담는다(옮길 객체 수는 안
    담는다). 요청 안에서 적용하면 `expected_fingerprint` 에 그대로 보낸다(ONTOLOGY-114)."""


class ImplementPlanRequest(BaseModel):
    interface_slugs: list[str]


class ImplementItemOut(BaseModel):
    key: str
    interface: str
    changed: list[str] = Field(default_factory=list)
    """맞추려고 바꾸는 칸(고를 값의 순서 · 필수 등)."""


class ImplementPlanOut(BaseModel):
    """구현하면 무엇이 되는가 — **저장 전에 보는 것.** 아무것도 안 바꾼다."""

    creates: list[ImplementItemOut]
    """없어서 새로 만드는 속성."""
    adopts: list[ImplementItemOut]
    """이미 같은 모양이라 그대로 채택하는 속성."""
    syncs: list[ImplementItemOut]
    """이미 묶여 있고 인터페이스를 따라 바뀌는 속성."""
    conflicts: list[str]
    """모양이 달라 **구현할 수 없는** 곳 — 무엇이 다른지 적혀 있다. 하나라도 있으면 저장이
    거절된다."""
    warnings: list[str]


class ReferenceEdgeOut(BaseModel):
    """참조 칸을 관계처럼 읽은 것 — **길 목록이 한 벌**이 되게. AI 와 그래프가 관계 종류와 함께
    본다. slug 는 `ref:<타입>.<칸>`, 조건 · 통계에서는 `ref.<칸>.…` 로 건넌다."""

    slug: str
    label: str
    inverse_label: str
    src_type_slug: str
    dst_type_slug: str
    field_key: str
    multi: bool


class OntologySchemaOut(BaseModel):
    """**자기 설명적 스키마** — MCP 의 입력.

    이 하나를 읽으면 도구를 동적으로 만들 수 있다. 도메인마다 MCP 서버를 새로
    짤 필요가 없는 이유가 이것이다.
    """

    groups: list[NavGroupOut]
    interfaces: list[ObjectInterfaceSchema] = Field(default_factory=list)
    """여러 타입이 따르는 공통 모양(ADR 0006) — 구현 타입은 `types[].interface_slugs`."""
    types: list[ObjectTypeSchema]
    relation_types: list[RelationTypeOut]
    reference_edges: list[ReferenceEdgeOut] = Field(default_factory=list)
    """참조 칸(`object_ref`)을 관계 모양으로 — 타입 사이의 길은 이것과 `relation_types` 를 합친
    것이다."""
    data_types: list[str]
    system_sources: list[SystemSourceOut] = Field(default_factory=list)
    """투영(system) 타입이 비출 수 있는 원 표들. 이 설치가 등록한 것만."""
    generated_at: datetime


class SystemSourceOut(BaseModel):
    key: str
    label: str


class NavGroupNode(BaseModel):
    """동적 사이드바 한 묶음."""

    slug: str
    label: str
    icon: str
    audience: str
    parent: str | None = None
    """상위 묶음의 slug — 화면이 이것으로 두 단계를 세운다. 없으면 맨 위다.

    **평평한 목록으로 보낸다**(트리로 감싸지 않는다) — 단계가 늘어나도 응답의 모양이
    그대로이고, 화면이 그리는 깊이만 정한다."""
    items: list[dict[str, str]]


class PropertyUsage(BaseModel):
    """**지우기 전에 무엇이 사라지는지.**

    "정말 삭제하시겠습니까" 만 묻는 창은 아무도 안 읽고 예를 누른다 — 읽을 것이
    없어서다. 속성 하나를 지우면 그 값이 전부 사라지므로, 몇 개인지 말해 준다.
    """

    key: str
    label: str
    objects_with_value: int
    core_open: bool = False
    """이 타입이 **바깥에 열려 있나.** 켜져 있으면 이 칸은 남의 시스템 코드에 박혀 있다."""
    core_consumers: list[str] = Field(default_factory=list)
    """그 창구를 읽을 수 있는 자격 — 「이름(마지막 사용)」. **아무도 안 쓴다고 여기고 누르는
    일을 막는 자리다.**"""


class ChangeOut(BaseModel):
    kind: str
    slug: str
    action: str
    fields: list[str]
    via: str = ""
    """이 변경을 부른 인터페이스 — 파일에 없던 타입의 속성이 인터페이스를 따라 바뀔 때."""


class SimilarNearOut(BaseModel):
    kind: str
    """`type` · `relation_type` · `property`."""
    slug: str
    """속성이면 `<타입>.<키>`."""
    label: str
    why: str
    """「이름이 같음」 · 「뜻이 가까움」 · 속성이면 그 칸의 모양(「숫자 · kg」)."""
    score: float | None = None
    """뜻의 가까움(0 ~ 1) — 이름이 같아서 든 것이면 비어 있다."""
    pending: bool = False
    """같은 파일이 함께 만드는 것(아직 없다)."""


class SimilarOut(BaseModel):
    kind: str
    slug: str
    label: str
    shape: str = ""
    """속성이면 이번 것의 모양."""
    near: list[SimilarNearOut]


class ImportPlanOut(BaseModel):
    """가져오기가 무엇을 할 것인가 — **적용 전에 보는 것.**

    이것이 없으면 에이전트의 실수가 **기계 속도로** 반영되고, 온톨로지는 데이터의
    모양이라 그 아래 쌓인 것이 전부 흔들린다.
    """

    applied: bool
    """실제로 적용했나. `dry_run` 이면 거짓."""
    changes: list[ChangeOut]
    warnings: list[str]
    """**적용은 되지만 조용히 무언가를 잃는 것.** 사람이 읽고 판단할 자리다."""
    errors: list[str]
    """적용하면 실패할 것. **하나라도 있으면 아무것도 안 바꾼다.**"""
    snapshot_id: uuid.UUID | None
    """적용 직전에 남긴 스냅샷. 되돌릴 때 쓴다."""
    similar: list[SimilarOut] = Field(default_factory=list)
    """**비슷한 정의**(ADR 0091) — 새로 만드는 타입 · 관계 종류가 이미 있는 것과 이름이 같거나
    뜻이 가깝고, 새 속성이 다른 타입의 같은 칸과 모양이 다른 것. 미리 보기(`dry_run`)에서만
    센다. 막지 않는다 — 같은 것이면 새로 만들지 말고 있는 것을 쓰도록 사람에게 묻는다."""
    similar_meaning: str = "none"
    """뜻으로 견주었나 — `ready` · `off`(꺼둔 설치) · `unavailable`(못 계산함 — 이름으로만,
    까닭은 `warnings`) · `none`(새 타입 · 관계 종류가 없거나 미리 보기가 아님)."""
    fingerprint: str = ""
    """계획의 지문 — 미리 본 이 계획대로 적용하려면 적용 요청의 `expected_fingerprint` 에
    그대로 보낸다(그 사이 계획이 바뀌었으면 ONTOLOGY-114 로 막는다)."""


class SnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    taken_at: datetime
    actor_label: str
    reason: str
    type_count: int
    relation_count: int
    interface_count: int = 0


# --- 코드표 -------------------------------------------------------------------


class RenameOptionRequest(BaseModel):
    from_value: str = Field(alias="from", min_length=1)
    to_value: str = Field(alias="to", min_length=1)
    apply: bool = False

    model_config = ConfigDict(populate_by_name=True)


class RenameOptionOut(BaseModel):
    applied: bool
    from_value: str
    to_value: str
    objects_with_value: int
    """함께 바뀌는(바뀐) 저장값의 수."""
    errors: list[str]
    restrictions: int = 0
    """함께 바뀌는(바뀐) 열람 제한 값 규칙의 수(ADR 0112) — 규칙은 값을 글자로 견주므로 그 값도
    새 이름이 된다."""
    fingerprint: str = ""
    """이 계획의 지문 — 작업(`…/rename-option/job`)의 적용이 미리 본 것과 견준다."""


class PromoteRequest(BaseModel):
    """있는 코드표에 붙이거나(`target_type_slug`), 새로 만든다(`new_slug`·`new_label`)."""

    target_type_slug: str | None = None
    new_slug: str | None = None
    new_label: str | None = None
    nav_group_slug: str | None = None
    apply: bool = False


class PromoteOptionOut(BaseModel):
    value: str
    action: str
    """`create`(코드표에 새로 만듦) · `reuse`(이미 있는 객체에 붙임)."""
    object_id: uuid.UUID | None
    objects_with_value: int


class PromoteOut(BaseModel):
    applied: bool
    target_slug: str
    target_label: str
    target_new: bool
    options: list[PromoteOptionOut]
    errors: list[str]
    warnings: list[str]
    snapshot_id: uuid.UUID | None
    fingerprint: str = ""
    """이 계획의 지문 — 작업(`…/promote/job`)의 적용이 미리 본 것과 견준다."""


# --- 종류 변경 -------------------------------------------------------------------


class RetypeRequest(BaseModel):
    """종류 변경 — 새 종류와 그 종류의 칸, 그리고 값마다의 대체 값(ADR 0007).

    **보낸 칸만 바꾼다**(`None` 은 지금 그대로). 다른 종류에서 남은 칸(패턴 · 최소 · 고를 값)은
    서버가 지운다 — 새 종류에 뜻이 없다.
    """

    data_type: str
    enum_options: list[str] | None = None
    min_value: float | None = None
    max_value: float | None = None
    decimals: int | None = Field(default=None, ge=0, le=10)
    pattern: str | None = Field(default=None, max_length=200)
    unit: str | None = Field(default=None, max_length=24)
    unique: bool | None = None
    """타입의 속성만. 새 종류가 유일을 못 두면(선택 · 예/아니오 · 여러 줄) 꺼진다."""
    ref_type_slug: str | None = Field(default=None, max_length=64)
    """객체 참조로 바꿀 때 가리킬 타입 · 인터페이스 — 값마다 그 안에서 이름 풀이를 한다
    (식별자 → 별칭 → 이름 → id, ADR 0009)."""
    inverse_label: str | None = Field(default=None, max_length=64)
    """객체 참조로 바꿀 때 상대 쪽에서 읽는 말(「이 모델의 시장 서비스」)."""
    mapping: dict[str, str | None] = Field(default_factory=dict)
    """{변환할 수 없는 값: 대체 값 | null(값 삭제)} — 열쇠는 계획이 준 값 그대로. 참조로 바꿀
    때 대체 값은 상대의 식별자 · 이름 · id, 참조에서 바꿀 때 열쇠는 상대의 id."""
    accept_core: bool = False
    """공개 타입이면 수신 시스템에 통보했다는 확인."""
    apply: bool = False


class RetypeSampleOut(BaseModel):
    type_slug: str
    object_id: uuid.UUID | None
    """기본값이면 없다(이름이 「(기본값)」)."""
    label: str


class RetypeValueOut(BaseModel):
    value: str
    count: int
    reason: str
    to: str | None
    """대체 값 목록에서만 뜻이 있다 — `None` 이면 값 삭제."""
    samples: list[RetypeSampleOut]


class RetypeTypeOut(BaseModel):
    type_slug: str
    type_label: str
    key: str
    via: str
    """인터페이스를 따라 바뀌면 그 인터페이스."""
    with_value: int
    converted: int
    unchanged: int
    cleared: int


class RetypeOut(BaseModel):
    applied: bool
    data_type_before: str
    data_type_after: str
    types: list[RetypeTypeOut]
    failures: list[RetypeValueOut]
    failures_total: int
    """변환할 수 없는 값의 종류 수 — 목록은 앞의 몇백 개까지다."""
    mapped: list[RetypeValueOut]
    errors: list[str]
    warnings: list[str]
    core_consumers: list[str]
    """공개 타입이면 조회 가능한 토큰들 — 비어 있지 않으면 `accept_core` 를 받아야 적용된다."""
    snapshot_id: uuid.UUID | None


# --- 표에서 타입 추론 ---------------------------------------------------------


class RefCandidateOut(BaseModel):
    """열의 값이 이 타입(또는 인터페이스)의 객체로 얼마나 풀리나 — 값 단위, 일괄 입력의 이름
    풀이 그대로(ADR 0009)."""

    target_slug: str
    target_label: str
    target_kind: str
    """type · interface."""
    checked: int
    one: int
    """하나로 풀린 값."""
    many: int
    """여럿에 맞은 값 — 넣으면 거절된다(식별자로 적어야 한다)."""
    none: int
    """못 찾은 값."""
    one_values: int
    many_samples: list[str]
    none_samples: list[str]
    short: bool
    """맞은 값이 전부 짧은 숫자 — 우연일 수 있다."""


class InferColumnOut(BaseModel):
    header: str
    role: str
    """label · key · description · aliases · property · ignore."""
    key: str
    label: str
    data_type: str
    multi: bool
    enum_options: list[str]
    decimals: int | None
    filled: int
    distinct: int
    samples: list[str]
    note: str
    ref_type_slug: str | None = None
    """종류가 참조(`object_ref`)면 가리키는 타입 · 인터페이스."""
    ref_candidates: list[RefCandidateOut] = []
    """가리킬 법한 있는 타입 — 하나로 풀리는 값이 많은 것부터, 셋까지. `build` 는 안 읽는다."""
    ref_note: str = ""
    """참조로 제안하지 않은 까닭 · 안 본 것."""


class InferOut(BaseModel):
    rows: int
    columns: list[InferColumnOut]
    suggested_key_policy: str = ""
    """식별자 열이 견본에서 빈 칸 없이 모두 다르면 `required`(ADR 0116) — `build` 의
    `key_policy` 기본값으로 쓴다. 비면 제안하지 않는다."""
    raw_rows: list[dict[str, Any]]
    """읽은 행 그대로 — 화면이 역할·종류를 고친 뒤 `build` 로 다시 보낸다."""


class InferBuildRequest(BaseModel):
    """사람이 고친 열 정의 + 행 → 정의 스키마와 가져올 행."""

    slug: str
    label: str = Field(min_length=1, max_length=64)
    nav_group_slug: str | None = None
    key_policy: str = "optional"
    usage: str = "log"
    """`log`(기록, 기본) · `axis`(축) — 표는 대개 무엇을 가리키는 쪽이다(ADR 0011)."""
    columns: list[InferColumnOut]
    raw_rows: list[dict[str, Any]]


class InferBuildOut(BaseModel):
    schema_: dict[str, Any] = Field(alias="schema")
    """`POST /ontology/import` 에 그대로 보낼 것."""
    import_rows: list[dict[str, Any]]
    """`POST /objects/{slug}/import-rows` 에 그대로 보낼 것."""

    model_config = ConfigDict(populate_by_name=True)


# --- 통째로 비우기 ------------------------------------------------------------


class ResetItemOut(BaseModel):
    """사라질 것 한 줄. **0 건도 나간다** — 여기서는 「없다」 는 답도 정보다."""

    table: str
    label: str
    count: int


class ResetPlanOut(BaseModel):
    """비우기 계획. `applied=false` 면 아직 아무것도 안 지웠다."""

    applied: bool
    items: list[ResetItemOut]
    total: int
    confirm_phrase: str
    """적용하려면 이 문구를 그대로 보내야 한다 — 실수로 누르는 것과 작정하고 하는 것
    사이에 글자 몇 개를 둔다."""
    snapshot_id: uuid.UUID | None = None
    """비우기 직전에 남긴 정의. **정의는 여기서 되돌린다 — 데이터는 안 돌아온다.**"""


class ResetRequest(BaseModel):
    apply: bool = False
    confirm: str = ""


# --- 정의 제안(ADR 0096) ------------------------------------------------------


class ProposalRequest(BaseModel):
    """정의를 **적용 대신 제안**한다 — 시스템 관리자가 검토함에서 적용 · 거절한다."""

    model_config = ConfigDict(extra="forbid")

    schema_: dict[str, Any] = Field(alias="schema")
    """정의 가져오기(`POST /api/ontology/import`)의 본문 그대로."""
    source: str = Field(default="", pattern=r"^([a-z][a-z0-9_-]{0,39})?$")
    """원천 잠금의 이름 — 가져오기의 `source` 와 같다(ADR 0087)."""
    note: str = Field(default="", max_length=4000)
    """**근거** — 왜 이 정의인가(어느 문서에서 무엇을 보고). 검토자가 읽는다."""
    origin_ref: str = Field(default="", max_length=300)
    """근거 문서 · 대화 — 파일 이름 · 주소."""


class ProposalCountOut(BaseModel):
    open: int
    """처리(적용 · 거절)를 기다리는 제안의 수."""


class ProposalOut(BaseModel):
    id: uuid.UUID
    status: str
    """`proposed` · `accepted` · `rejected` · `withdrawn`."""
    status_label: str
    summary: str
    """「타입 새로 2 · 속성 새로 12」."""
    source: str
    note: str
    origin_ref: str
    tool: str
    """MCP 도구 이름 — 화면에서 냈으면 빈 값."""
    token_name: str
    proposed_by: str
    created_at: datetime
    planned_at: datetime
    decided_by: str
    decided_at: datetime | None
    decision_note: str
    snapshot_id: uuid.UUID | None
    plan: ImportPlanOut
    """마지막으로 센 계획 — 제안 때, 또는 「다시 셈」 때."""
    fingerprint: str
    created: bool = False
    """이 요청이 새로 만들었나 — 같은 사람이 같은 계획을 또 내면 있는 것을 돌려준다(거짓)."""
    replanned: bool | None = None
    """「다시 셈」 의 응답에서 — 계획이 달라졌나."""
    review_link: str = "/review?kind=definition_proposal"
    """적용 · 거절하는 곳(시스템 관리자)."""


# --- 열람 제한(ADR 0112) ------------------------------------------------------------------


class ViewRestrictionIn(BaseModel):
    """규칙 하나 — 타입 전부(`type`) · 값이 맞는 객체(`row`) · 칸(`field`). 볼 수 있는 사람은
    고른 부서의 구성원과 시스템 관리자."""

    model_config = ConfigDict(extra="forbid")

    type_slug: str = Field(min_length=1, max_length=64)
    kind: Literal["type", "row", "field"]
    key: str = Field(default="", max_length=48, description="값 · 칸 규칙의 속성 키")
    values: list[str] = Field(
        default_factory=list, max_length=50, description="값 규칙 — 이 값이면 가린다"
    )
    workspaces: list[str] = Field(
        min_length=1, max_length=20, description="볼 수 있는 부서의 slug"
    )
    note: str = Field(default="", max_length=300, description="왜 가리나")


class ViewRestrictionPatch(BaseModel):
    """바꿀 것만 — 종류 · 타입 · 칸은 못 바꾼다(지우고 새로 만든다)."""

    model_config = ConfigDict(extra="forbid")

    values: list[str] | None = Field(default=None, max_length=50)
    workspaces: list[str] | None = Field(default=None, min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=300)


class ViewRestrictionWorkspaceOut(BaseModel):
    slug: str | None
    """지워진 부서면 None."""
    name: str
    is_active: bool | None = None
    """보관한 부서면 false — 지워진 부서면 None."""
    member_count: int | None = None
    """구성원 수 — 시스템 관리자에게만(다른 사람에게는 None). **시스템 관리자와 삭제된 계정은
    세지 않는다** — 시스템 관리자는 규칙과 상관없이 늘 보고, 삭제된 계정은 로그인할 수 없다.
    그래서 부서 화면의 구성원 수(`WorkspaceOut.member_count`)와 다를 수 있다. 0 이면 그
    부서로는 아무도 못 본다(통폐합으로 멤버를 옮긴 원본 부서 · 화면으로 만들어 만든 시스템
    관리자만 남은 부서)."""


class ViewRestrictionOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    kind: str
    kind_label: str
    key: str
    key_label: str
    values: list[str]
    workspaces: list[ViewRestrictionWorkspaceOut]
    note: str
    applies_to_me: bool
    """이 규칙이 묻는 사람에게 걸리나 — 걸리면 그 사람(과 그 사람의 AI)에게 가려진다."""
    stranded: bool = False
    """볼 수 있는 부서가 모두 보관됐거나 구성원이 없다(지워진 부서 포함) — 시스템 관리자
    말고는 아무에게도 안 맞거나 없어진 조직에만 남은 규칙. 부서를 통폐합 · 보관했다면 받은
    부서를 추가한다."""
    created_by_label: str | None
    created_at: datetime
    updated_at: datetime


class ViewRestrictionsOut(BaseModel):
    items: list[ViewRestrictionOut]
    total: int
    workspace_choices: list[ViewRestrictionWorkspaceOut] | None = None
    """볼 수 있는 부서로 고를 수 있는 부서 전부(보관 포함, 이름 차례)와 그 지금 — 시스템
    관리자에게만(다른 사람에게는 None). 규칙의 부서(`workspaces`)와 **같은 셈**이라 규칙 창이
    목록과 같은 구성원 수 · 경고를 보인다 — 부서 목록의 구성원 수는 시스템 관리자까지 세어 같은
    부서가 목록과 창에서 다르게 보였다(2026-12-19 검토)."""
