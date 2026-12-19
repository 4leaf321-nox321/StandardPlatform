"""객체 API 형태."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.jobs.schemas import JobOut
from app.modules.ontology.schemas import PropertyDefOut
from app.shared.pagination import Page


class ObjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type_slug: str
    key: str | None
    label: str
    display_label: str = ""
    """**보여 줄 이름**(ADR 0088) — 타입의 앞머리(`label_prefix`, 문서의 절이면 절 번호)를 이름
    앞에 붙인 「3.2 측정 방법」. 앞머리가 없으면 `label` 과 같다. 저장 · 수정 · 이름으로 찾기는
    `label` 이다."""
    description: str
    properties: dict[str, Any]
    hidden_properties: list[str] = Field(default_factory=list)
    """**볼 수 없는 칸**(열람 제한, ADR 0112) — 이 타입에서 묻는 사람에게 가려진 칸의 키. 값이
    있든 없든 싣는다(있는지도 말하지 않게). 여기 든 칸은 `properties` 에 없다 — 「비었다」 가
    아니라 「볼 수 없다」 로 말한다."""
    ref_labels: dict[str, str] = Field(default_factory=dict)
    ref_display_labels: dict[str, str] = Field(default_factory=dict)
    """참조 칸이 가리키는 것의 **보여 줄 이름**(앞머리 + 이름, ADR 0088) — `ref_labels` 와
    **다른 것만**(앞머리를 쓰는 타입의 객체). 화면 · 사람에게 말할 때는 이것을 먼저, 없으면
    `ref_labels`. 견주기 · 찾기는 `ref_labels`(이름 그대로)."""
    aliases: list[str] = Field(default_factory=list)
    """사람이 붙인 다른 이름. 찾기·참조 풀이·파일이 이것으로도 찾는다."""
    external_ids: dict[str, str] = Field(default_factory=dict)
    """{데이터 소스 slug: 그쪽 식별자}. 동기화가 남긴다 — 화면에서는 보기만."""
    external_seen_at: dict[str, datetime | None] = Field(default_factory=dict)
    """{데이터 소스 slug: 그 소스가 이 객체를 **마지막으로 보낸 때**}(ADR 0116) —
    `external_ids` 와 같은 키. 안 바뀐 행도 받을 때마다 밀린다(`updated_at` 은 값이 바뀔
    때만). 두 플랫폼의 답을 합칠 때 「받는 쪽 값은 언제 받은 것인가」 를 객체마다 말한다 —
    소스 전체의 마지막 성공은 `freshness`. `null` 은 모른다(0.4.118 전에 받고 그 뒤로 안
    받음). 오래됐으면 그 소스가 더는 이 객체를 안 보낸다는 뜻일 수 있다."""
    """`object_ref` 속성이 가리키는 객체의 **이름**(id -> 이름).

    **값에는 id 만 있다.** 그대로 그리면 목록에 UUID 가 뜨고, 그 열은 아무것도
    말해 주지 못한다 — 그러면 「참조를 열로 보이기」 기능 자체가 쓸모없어진다.
    화면이 객체마다 이름을 물으러 가면 목록 한 쪽에 요청이 수십 개 붙으므로,
    **서버가 한 번에 모아 실어 준다.**"""

    status: str
    owner_workspace_slug: str | None
    """NULL 은 전역이다 — 여러 부서가 함께 쓰므로 고치는 것은 시스템 관리자뿐이다."""
    owner_workspace_name: str | None = None
    """부서 이름. **화면은 이것을 쓴다** — slug 만 주면 「hq 부서」 라고 쓰게 된다."""
    valid_from_year: int | None
    valid_to_year: int | None
    created_at: datetime
    updated_at: datetime


class ObjectRuleWarningOut(BaseModel):
    """방금 저장한 객체가 맞지 않는 데이터 규칙 하나(ADR 0120 2단계) — 막지 않고 알린다."""

    rule_id: uuid.UUID
    name: str
    basis: str
    severity: str
    """warning(경고) · info(주의)."""
    summary: str
    """조건을 사람의 말로 — 「단계 = 양산 · 규격서 = ∅」."""


class ObjectFlowWarningOut(BaseModel):
    """흐름 밖 변경 하나(ADR 0121) — 저장은 됐고 기록에 남았다."""

    property: str
    label: str
    before: str | None
    after: str | None
    kind: str
    """`not_in_flow`(흐름에 없음) · `not_initial`(처음 값 아님) · `cleared`(비움) ·
    `action_only`(행동으로만)."""
    mode: str
    """`warn`(경고만) · `block`(막기 — 관리자 사유로 넘은 것)."""
    message: str


class ObjectSavedOut(ObjectOut):
    """만들기 · 고치기의 답 — 객체와 함께 **저장 때 경고**(ADR 0120 2단계)."""

    rule_warnings: list[ObjectRuleWarningOut] = Field(default_factory=list)
    """이 객체가 지금 맞지 않는 그 타입의 켜진 데이터 규칙(그 사람의 눈) — 저장은 됐다.
    사람에게 알리고 고칠지 묻는다. 다른 객체의 변경이 만드는 위반은 밤 확인이 센다."""
    rule_warnings_note: str = ""
    """규칙을 시간(0.5초) 안에 다 보지 못했으면 그 말 — 못 본 규칙은 오늘 밤 확인이 센다."""
    flow_warnings: list[ObjectFlowWarningOut] = Field(default_factory=list)
    """**흐름 밖 변경**(상태 흐름, ADR 0121) — 경고만인 흐름에서 받은 것과 관리자 사유로 막기를
    넘은 것. 저장은 됐고 기록에 남았다. 사람에게 알린다."""


class ObjectCreateRequest(BaseModel):
    key: str | None = None
    label: str = Field(min_length=1, max_length=200)
    description: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    workspace_slug: str | None = None
    """어느 부서 것으로 만들 것인가. **NULL 이면 전역이고 시스템 관리자만** 만든다."""
    valid_from_year: int | None = None
    valid_to_year: int | None = None
    flow_override_reason: str | None = Field(default=None, max_length=500)
    """**만들기에서는 쓰지 않는다**(보내도 무시한다) — 만들기는 관리자 사유로도 상태 흐름의
    막기를 넘지 않는다(ADR 0121 §2). 처음 값으로 만든 뒤 수정 요청(`PATCH`)의
    `flow_override_reason` 으로 넘는다. 예전에 받던 칸이라 보내도 오류 없이 받기만 한다."""


class ObjectPatchRequest(BaseModel):
    """**「안 보낸 것」 과 「비운 것」 을 구별한다.**

    안 보낸 필드는 그대로 둔다. `properties` 는 보낸 키만 병합하고, 값을
    지우려면 그 키에 `null` 을 명시한다 — 통째로 덮으면 이름 하나 바꿀 때마다
    다른 속성이 함께 날아가고 **그 손실은 저장한 사람 눈에 안 보인다.**
    """

    key: str | None = None
    label: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    properties: dict[str, Any] | None = None
    status: str | None = None
    valid_from_year: int | None = None
    """유효 시작 연도 — 안 보내면 그대로, `null` 을 보내면 비운다(「처음부터」 유효)."""
    valid_to_year: int | None = None
    """유효 끝 연도(그해까지 유효) — 안 보내면 그대로, `null` 을 보내면 비운다(「지금도
    유효」). 고친 뒤 시작이 끝보다 늦으면 422(OBJECTS-0175)."""
    base_updated_at: datetime | None = None
    """**읽은 뒤 그 사이 누가 수정했으면 덮지 않는다** — 마지막으로 읽은 객체의 `updated_at` 을
    그대로 돌려보낸다. 지금 값과 다르면 409(OBJECTS-0162, `details.updated_at` 이 지금 값). 안
    보내면 예전처럼 받는다(보낸 칸만 지금 값에 병합). 화면의 수정 폼은 늘 보낸다 — 폼은 칸
    전부를 실어 보내므로, 안 보내면 그 사이 AI 가 바꾼 칸을 폼을 연 때의 값으로 되돌린다."""
    flow_override_reason: str | None = Field(default=None, max_length=500)
    """**막기를 넘는 사유**(상태 흐름, ADR 0121) — 그 객체의 관리자(소유 부서 관리자 · 시스템
    관리자)가 **화면에서** 흐름 밖으로 수정할 때 적는다. 사유는 기록에 남는다. 토큰(AI ·
    스크립트)으로는 넘지 못한다(FLOWS-0001). 흐름 밖이 아니면 쓰지 않는다."""


class AttachmentBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_field: str | None
    original_name: str
    content_type: str
    size_bytes: int
    created_at: datetime
    is_image: bool = False
    """서버가 열어 보고 이미지로 읽은 것(ADR 0012). **바이트는 여기 없다** — 화면은
    `/api/attachments/{id}/thumbnail` 을 받고, MCP 는 이름 · 크기만 본다."""
    width: int | None = None
    height: int | None = None


class FileCellOut(BaseModel):
    """목록의 파일 칸 한 칸(2026-10-08). 화면은 `first` 가 이미지면 미리보기를, 아니면 아이콘 ·
    이름을 보이고, 여럿이면 수를 곁에 적는다."""

    count: int
    """이 칸에 붙은 첨부의 수."""
    first: AttachmentBrief
    """사진이 있으면 가장 먼저 올라온 사진, 없으면 가장 먼저 올라온 파일."""


class LinkedValueOut(BaseModel):
    """이어진 칸의 값 하나 — 이어진 것 하나의 값(여러 값 칸이면 원소 하나)."""

    value: Any
    """원래 값 — 숫자는 숫자, 객체(관계로 이어진 것 자체 · 참조 칸)면 그 id."""
    label: str
    """사람이 읽는 말 — 객체면 이름(볼 수 없으면 「(볼 수 없는 객체)」)."""


class LinkedCellOut(BaseModel):
    """한 줄의 이어진 칸 하나(ADR 0043) — 상한(20)까지만 싣는다."""

    values: list[LinkedValueOut]
    more: bool = False
    """상한보다 많이 이어져 있다 — 실린 것이 전부가 아니다. **몇 개인지는 세지 않았다**(정확한
    수는 통계 · 조건으로)."""


class LinkedColumnOut(BaseModel):
    """요청한 이어진 칸 하나 — 열 머리에 쓸 이름과 모양."""

    field: str
    label: str
    """「기본 모델 › 이름」 · 「구성품 관계 › 수량」."""
    data_type: str
    """끝 칸의 종류 — 관계로 이어진 것 자체면 `object`."""
    multi: bool
    """한 줄에 값이 여럿일 수 있다(여럿과 이어진 걸음 · 여러 값 칸)."""


class FreshnessOut(BaseModel):
    """이 타입에 넣는 **데이터 소스** 하나(꺼 둔 것도) — 그 원천의 자료가 언제까지 들어왔나.

    원천 하나가 멎어도 목록 · 통계의 숫자는 맞아 보인다 — 틀린 값이 아니라 옛 값이라서다.
    읽는 쪽(사람 · AI)이 「이 수는 언제 것인가」 를 답과 함께 받게 싣는다."""

    slug: str
    name: str
    kind: str
    """odata · rest · file · sp_core(형제 코어) · ra_reports(RA 보고서)."""
    type_slug: str
    """이 소스가 넣는 타입 — 인터페이스의 목록 · 통계면 구현 타입마다 다르다."""
    interval_minutes: int
    """동기화 간격(분). 0 이면 손으로만 돌린다 — 그때는 멎음(`stale`)이 서지 않는다."""
    last_success_at: datetime | None
    """받아서 **적용까지 성공한** 마지막 실행이 끝난 때 — 이 원천의 자료는 이때까지 들어왔다.
    비면 아직 한 번도 성공하지 않았다."""
    last_run_at: datetime | None
    """마지막 실행이 끝난 때 — 실패해도 옮겨 간다(계획만 본 실행은 실패일 때만)."""
    failing: bool
    """마지막 실행이 실패했다 — 그 뒤의 바깥 변경은 아직 안 들어왔다."""
    stale: bool
    """정해진 간격의 3배를 넘도록 안 돌았다(타이머 · 워커가 멎었다, 화면의 「수집 지연」) — 홈
    「남은 일」 의 「수집 지연 데이터 소스」 와 같은 규칙. 실패 중이면 `failing` 만 선다."""
    active: bool = True
    """꺼 둔 소스면 거짓 — 그 타입의 자료는 그 소스의 마지막 성공까지다(실패 · 멎음은 안
    선다)."""
    catching_up: bool = False
    """형제 코어가 끊은 자리를 들고 있다 — 마지막 성공이 방금이어도 처음 받기 · 큰 따라잡기가
    아직 다 안 들어왔다(목록의 수는 덜 든 수다)."""


class ObjectPageOut(Page[ObjectOut]):
    """객체 목록 한 쪽. 목록 화면(`list_view.columns`)에 파일 속성이 있으면 그 칸들이
    `files` 로 함께 온다 — 줄마다 첨부를 물으러 가면 한 쪽에 요청이 수십 개 붙는다.

    줄(`ObjectOut`)이 아니라 쪽에 싣는다 — 파일 칸이 없는 목록(대부분이다)에서 줄마다 빈
    칸을 싣지 않게."""

    files: dict[str, dict[str, FileCellOut]] = Field(default_factory=dict)
    """{객체 id: {속성 키: 칸}}. 첨부가 없는 칸은 없다(빈 칸)."""
    lineage: dict[str, str] = Field(default_factory=dict)
    """{객체 id: 낡음} — **낡은 줄만**(ADR 0041). `direct`(바로 낡음 — 원천이 고정 뒤에 바뀜) ·
    `upstream`(위에서 낡음 — 원천이 낡음). 계보 관계 종류가 없는 설치는 늘 비어 있다."""
    linked_columns: list[LinkedColumnOut] = Field(default_factory=list)
    """요청한 이어진 칸(`columns`)의 머리 — 받은 차례대로."""
    linked: dict[str, dict[str, LinkedCellOut]] = Field(default_factory=dict)
    """{객체 id: {주소: 칸}} — 이어진 칸의 값(ADR 0043). 이어진 것이 없는 칸은 없다."""
    link: str | None = None
    """같은 조건의 **목록 화면 주소** — 라우터 기준의 상대 경로(`/o/<slug>?…`, 앞에 설치의
    `base_path` 없음). 답을 받은 쪽(MCP 의 AI)이 사람에게 내밀어, 눌러서 같은 목록을 확인하게
    한다. `p.<칸>` 은 `f.<칸>.eq` 로 옮기고, 연도를 안 줬으면 `year=all` 이 붙는다(화면의
    기본은 올해다)."""
    link_missing: list[str] = Field(default_factory=list)
    """요청에 있었지만 **화면이 주소로 받지 못해 주소에서 빠진 인자 이름**(`under` · `deep`,
    인터페이스 목록이면 `status` · `as_of` …). 비어 있지 않으면 연 화면이 답보다 넓을 수
    있다 — 그 사실을 함께 말한다."""
    freshness: list[FreshnessOut] = Field(default_factory=list)
    """그 타입에 들어오는 원천의 마지막 성공 · 실패 중 · 멎음 — 이름 순. 비면 들어오는 원천이
    없다(손으로 · MCP 로 넣는 타입). 인터페이스면 구현 타입 전부의 원천, 다른 표를 비추는
    타입(system)은 늘 빈 목록."""
    scope: str | None = None
    """자료 범위 표지(ADR 0083) — 이 목록의 타입(인터페이스면 고른 구현 타입들)에 적힌 `scope`.
    모두 같으면 그 값, 섞였으면 `mixed`(무엇이 섞였는지는 `scope_mix`), 모두 미지정이면
    null."""
    scope_mix: list[str] = Field(default_factory=list)
    """`scope` 가 `mixed` 일 때 섞인 값들(미지정은 「(미지정)」). 아니면 빈 목록."""
    next_cursor: str | None = None
    """커서로 넘길 때(ADR 0079) **다음 쪽의 커서** — 그대로 `cursor` 로 넘긴다. 마지막 쪽이면
    null. `offset` 으로 넘긴 응답에는 늘 null. 커서 쪽의 `total` 은 첫 쪽에서 센 수 · `offset`
    은 앞 쪽들에서 받은 줄 수다."""
    restricted_types: list[str] = Field(default_factory=list)
    """**열람 제한의 타입 규칙**(ADR 0112)으로 묻는 사람에게 가려진 타입의 slug — 이 목록의
    타입(인터페이스면 구현 타입 전부) 가운데. 비면 가려진 타입이 없다. 가려진 타입에서 보이는
    것은 내 부서가 가진 객체뿐이라 0건이면 「없다」 가 아니라 「볼 수 없다」 이고, 그 타입에는
    추가할 수 없다(OBJECTS-0171). 목록 화면은 빈 안내 · 「생성」 대신 이것을 표시한다."""


class RelatedObjectOut(BaseModel):
    """「관련 객체」 한 줄.

    **방향을 함께 준다.** 어느 쪽으로 읽느냐에 따라 말이 달라지는데(속함 <-> 포함),
    화면이 그것을 스스로 알 방법이 없다.
    """

    relation_id: uuid.UUID
    relation: str
    """관계 종류의 slug."""
    label: str
    """이 줄에 적을 말. 방향에 맞는 쪽(정방향이면 label, 역방향이면 inverse_label)."""
    outgoing: bool
    """내가 출발점인가. 거짓이면 저쪽이 나를 가리킨다."""

    object_id: uuid.UUID
    object_label: str
    object_display_label: str = ""
    """상대의 보여 줄 이름(앞머리 + 이름, ADR 0088). 비면 `object_label`."""
    object_key: str | None
    object_type_slug: str
    object_type_label: str

    properties: dict[str, Any]
    evidence_note: str
    created_at: datetime
    stored_as: str = "relation"
    """`relation`(관계 줄) · `field`(참조 칸 — 칸에 저장한 관계). 칸이면 끊는 단추 대신 그 칸을
    고치라고 화면이 안내한다."""
    field_key: str | None = None
    """`stored_as='field'` 일 때 어느 칸인가(가리키는 쪽 객체의 속성 키)."""
    valid_from: date | None = None
    """유효 기간의 시작일(포함, ADR 0039) — 유효 기간을 받는 관계 종류의 선만. 비면
    처음부터."""
    valid_to: date | None = None
    """유효 기간의 끝날(**제외** — 그날부터 무효). 비면 끝없이."""
    period_state: str = "current"
    """기준일에 이 선이 어디인가 — `current`(유효) · `past`(지난 선) · `future`(앞으로의 선).
    기본 화면에는 `current` 만 온다 — 「지난 · 앞으로의 선 포함」(`all_periods`)이면 셋 다."""


class TreeNodeOut(BaseModel):
    """트리 한 줄."""

    id: uuid.UUID
    label: str
    key: str | None
    status: str
    child_count: int
    """**자식 수를 미리 준다.** 없는데 펼침 화살표가 보이면 눌러 보고서야 빈 것을
    안다 — 그 한 번이 매 노드마다 반복된다."""
    prefix: str | None = None
    """**앞머리** — 그 노드 타입의 「이름 앞에 붙일 값」(`label_prefix`, ADR 0088 — 0.4.95 의
    `list_view.tree.prefix` 를 넓힌 것)으로 정한 칸의 값(문서의 절이면 절 번호 「3.2」). 이름
    앞에 붙여 보인다. 정하지 않았거나 값이 없으면 null."""
    display_label: str = ""
    """앞머리 + 이름(「3.2 측정 방법」) — 다른 응답의 `display_label` 과 같다."""


class TreeOut(BaseModel):
    nodes: list[TreeNodeOut]
    as_of: date | None = None
    """이 트리의 기준일(ADR 0039) — 안 주면 오늘이 여기 실린다."""
    orphan_count: int
    """부모도 자식도 없는 것의 수.

    **트리에 안 보이는 채로 남으면 눈에서 사라진다.** 뿌리와 가르는 이유는,
    트리를 아직 안 만든 타입에서는 거의 모두가 부모가 없어 안 가르면 뿌리
    목록이 곧 전체 목록이 되기 때문이다."""


class RelationCreateRequest(BaseModel):
    relation: str
    dst_object_id: uuid.UUID
    properties: dict[str, Any] = Field(default_factory=dict)
    evidence_note: str = Field(default="", max_length=500)
    valid_from: date | None = None
    """유효 기간의 시작일(포함) — 유효 기간을 받는 관계 종류에만(ADR 0039). 비면 처음부터."""
    valid_to: date | None = None
    """유효 기간의 끝날(**제외** — 그날부터 무효). 비면 끝없이."""


class RelationPatchRequest(BaseModel):
    """**보낸 것만 바꾼다.** 양끝과 종류는 못 바꾼다 — 그건 다른 관계다. 기간은 `null` 을
    보내면 비운다(그쪽 끝이 열린다), 안 보내면 그대로."""

    properties: dict[str, Any] | None = None
    evidence_note: str | None = Field(default=None, max_length=500)
    valid_from: date | None = None
    valid_to: date | None = None


ProposalOrigin = Literal["user", "mcp", "rule", "datasource", "import"]
ProposalOutcome = Literal["created", "open", "connected", "rejected_before", "error"]


class RelationProposalCreateRequest(BaseModel):
    """**제안** 하나 — 이 객체에서 출발하는 선(ADR 0042). 「관계 추가」 와 같은 칸에 확신도 ·
    출처를 더한다. 양 끝을 **볼 수만 있으면** 된다(확정은 출발 객체를 고칠 수 있는 사람)."""

    relation: str
    dst_object_id: uuid.UUID
    properties: dict[str, Any] = Field(default_factory=dict)
    evidence_note: str = Field(default="", max_length=500)
    """**근거** — 검토자가 읽는다(어느 문서의 어느 줄 · 왜 그렇게 봤나). 확정하면 선의 근거."""
    valid_from: date | None = None
    valid_to: date | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    """**확신도**(0 ~ 1) — 비우면 「모름」(검토함이 추천을 안 낸다)."""
    origin: ProposalOrigin = "user"
    """누가 · 무엇이 — 사람 · AI(MCP) · 규칙 · 데이터 소스 · 파일 가져오기."""
    origin_ref: str = Field(default="", max_length=200)
    """어느 대화 · 규칙 · 소스 · 파일인지 짧은 글 — 검토함이 같은 출처끼리 묶는다."""
    again: bool = False
    """**거절된 적 있는 같은 제안**도 다시 만든다. 거짓이면 「언제 누가 왜 거절했나」 만
    돌려준다."""


class RelationProposalRowIn(BaseModel):
    """여러 건 제안의 한 줄 — 출발 객체를 줄마다 적는다."""

    src_object_id: uuid.UUID
    relation: str
    dst_object_id: uuid.UUID
    properties: dict[str, Any] = Field(default_factory=dict)
    evidence_note: str = Field(default="", max_length=500)
    valid_from: date | None = None
    valid_to: date | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    origin: ProposalOrigin = "user"
    origin_ref: str = Field(default="", max_length=200)


class RelationProposalBulkRequest(BaseModel):
    rows: list[RelationProposalRowIn] = Field(min_length=1, max_length=500)
    again: bool = False
    """거절된 적 있는 같은 제안도 다시 만든다(모든 줄에)."""


class RelationProposalOut(BaseModel):
    """제안 한 줄 — 양 끝 · 근거 · 확신도 · 누가/무엇이 · 상태 · 이 사람이 할 수 있는 것."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    relation: str
    relation_label: str
    label: str
    """보는 객체 쪽에서 읽는 말 — 정방향이면 종류 이름, 역방향이면 반대 이름."""
    outgoing: bool
    """보는 객체가 출발점인가(객체 화면). 전체 목록에서는 늘 참."""
    status: Literal["proposed", "accepted", "rejected"]
    src_object_id: uuid.UUID
    src_label: str
    """못 보는 객체면 「(볼 수 없는 객체)」."""
    src_key: str | None
    src_type_slug: str
    src_type_label: str
    dst_object_id: uuid.UUID
    dst_label: str
    dst_key: str | None
    dst_type_slug: str
    dst_type_label: str
    properties: dict[str, Any]
    valid_from: date | None
    valid_to: date | None
    evidence_note: str
    confidence: float | None
    origin: str
    origin_ref: str
    proposed_by_label: str
    created_at: datetime
    decided_by_label: str
    decided_at: datetime | None
    decision_note: str
    relation_id: uuid.UUID | None
    """확정으로 생긴 선 — 그 선이 해제되면 비어 있다."""
    can_decide: bool
    """이 사람이 확정 · 거절할 수 있나(출발 객체를 수정할 수 있나)."""
    can_withdraw: bool
    """이 사람이 철회할 수 있나(제안한 사람 · 시스템 관리자)."""


class RelationProposalResultOut(BaseModel):
    """제안 하나의 결과 — **만들지 않은 까닭도 결과다**(이미 이어짐 · 이미 열림 · 거절된 적
    있음). 여러 건이면 줄마다 하나(`index` 는 보낸 차례)."""

    index: int = 0
    status: ProposalOutcome
    message: str
    proposal: RelationProposalOut | None = None
    """만든 · 이미 열린 · 거절된 그 제안. `connected` · `error` 면 비어 있다."""
    relation_id: uuid.UUID | None = None
    """`connected` 면 이미 있는 그 선."""
    updated: bool = False
    """`open` 이고 더 높은 확신도로 근거 · 확신도를 바꿨으면 참."""
    error_code: str | None = None


class RelationProposalBulkOut(BaseModel):
    rows: list[RelationProposalResultOut]
    counts: dict[str, int]
    """결과마다의 수 — created · open · connected · rejected_before · error."""


class RelationProposalDecisionRequest(BaseModel):
    note: str = Field(default="", max_length=500)
    """까닭 — 거절이면 다음에 같은 제안이 올 때 그대로 보인다."""


class RelationProposalPage(BaseModel):
    items: list[RelationProposalOut]
    total: int
    limit: int
    offset: int


class RelationProposalReopenOut(BaseModel):
    reopened: bool
    message: str
    proposal: RelationProposalOut | None = None


class LogCountOut(BaseModel):
    """이 객체를 가리키는 **기록**(ADR 0011) — 타입 · 칸 하나의 수. 축의 상세는 기록을 줄로
    싣지 않는다(인기 모델은 10만 건). 화면은 그 칸으로 걸러진 목록으로 잇는다."""

    type_slug: str
    type_label: str
    key: str
    """가리키는 칸 — 목록 거르기 `f.<key>.eq=<이 객체 id>`."""
    label: str
    """칸 이름(「모델」)."""
    inverse_label: str
    """상대 쪽에서 읽는 말(「시장 서비스」) — 비어 있을 수 있다."""
    count: int


class ObjectProfileOut(BaseModel):
    """객체 하나에 착지하면 **연결된 것이 모인다.**

    타입 정의를 함께 주는 이유: 화면이 폼을 그리려면 속성 정의가 필요한데, 따로
    받게 하면 두 번 왕복하고 그 사이에 정의가 바뀔 수 있다.
    """

    object: ObjectOut
    type_label: str
    properties_schema: list[PropertyDefOut]
    attachments: list[AttachmentBrief]
    related: list[RelatedObjectOut]
    """이 객체에 걸린 관계들. **양방향 다 온다** — 「이것이 가리키는 것」 만 주면
    「이것을 가리키는 것」 을 물을 자리가 없어진다. 나를 가리키는 **기록**은 여기 없고
    `log_counts` 에 수로 온다."""
    log_counts: list[LogCountOut] = []
    """이 객체를 가리키는 기록 — 타입 · 칸마다의 수(ADR 0011)."""

    can_edit: bool
    can_link: bool = False
    """관계를 맺고 끊을 수 있나 — 보통 `can_edit` 와 같다. 허브가 관리하는 객체는 값을 못
    고쳐도(`can_edit` 거짓) 이 설치의 관계로 가리키는 것은 된다(과제의 산출 문서 등)."""
    """**서버가 판정한 것을 화면에 알려 준다.** 화면이 스스로 정하면 어떤 화면은
    단추를 보이고 어떤 화면은 안 보이는 상태가 되고, 그 차이는 설명할 수 없다."""

    watching: bool = False
    """내가 이것을 지켜보고 있나 — 바뀌면 알림이 온다."""
    watcher_count: int = 0
    """몇 사람이 지켜보나. **혼자가 아니라는 것을 아는 것**이 고칠 때의 조심을 만든다."""
    freshness: list[FreshnessOut] = Field(default_factory=list)
    """그 타입에 들어오는 원천의 마지막 성공 · 실패 중 · 멎음 — 이름 순. 비면 들어오는 원천이
    없다(손으로 · MCP 로 넣는 타입). 이 객체가 그 원천에서 왔는지는 `external_ids` 가 말한다.
    다른 표를 비추는 타입(system)은 늘 빈 목록."""


class AliasesRequest(BaseModel):
    """사람이 붙인 별칭을 통째로 — 빈 목록이면 전부 지운다."""

    aliases: list[str] = Field(max_length=50)


class RollupOut(BaseModel):
    """「아래 전부」 를 모은 수 하나 — 볼 때마다 센다(저장하지 않는다)."""

    property: str
    label: str
    fn: str
    value: float | None
    """값이 하나도 없으면 null. 0 으로 두면 「합이 0」 으로 읽힌다."""
    count: int
    missing: int
    """아래에 있지만 값이 빈 객체 수. **이것이 붙어야 합계가 「전부의 합」 으로 안 읽힌다.**"""
    descendants: int
    """모은 대상 객체 수 — 「말단만」 이면 말단의 수."""
    weighted: bool = False
    """「수량 반영」(ADR 0040) — 아래 객체마다 총수량만큼 셌다."""
    leaves_only: bool = False
    """「말단만」 — 그 기준일의 트리에서 아래가 없는 객체만 모았다."""
    quantity_missing: int = 0
    """「수량 반영」 일 때 아래 선 중 수량 칸이 빈 것 — 1개로 셌다."""
    note: str = ""
    """값을 못 낸 까닭(트리의 순환 등) — 비었으면 없다."""


# --- BOM 전개 (ADR 0040) ----------------------------------------------------


class ExplodeObjectOut(BaseModel):
    """전개의 객체 하나. **못 보거나 삭제된 것은 가린다** — id 가 null 이고 이름이 「(볼 수
    없는 객체)」 · 「(삭제된 객체)」. 그 객체를 지나 아래(위)는 센다."""

    id: uuid.UUID | None
    label: str
    key: str | None = None
    type_slug: str | None = None
    status: str | None = None
    hidden: bool = False
    deleted: bool = False


class ExplodeLineOut(ExplodeObjectOut):
    """전개의 줄 하나 — 보기마다 쓰는 칸이 다르다."""

    level: int
    """단계 — 단계별 · 어디에 쓰였나는 그 줄의 깊이(시작 객체가 0), 정리는 가장 얕은 단계."""
    total: float
    """단계별: 누적 수량(뿌리에서 이 줄까지 곱한 것) · 정리: 총수량(모든 경로의 합) · 어디에
    쓰였나: 이 객체 하나에 시작 객체가 몇 개(이 줄까지의 경로)."""
    quantity: float | None = None
    """단계별 · 어디에 쓰였나 — 그 줄로 오는 관계에 적힌 수량. null 이면 1개로 셌다."""
    quantity_missing: bool = False
    """그 관계의 수량 칸이 비었거나 숫자가 아니다(1개로 셌다)."""
    depth_max: int | None = None
    """정리 — 가장 깊은 단계."""
    paths: int | None = None
    """정리 — 뿌리에서 이 객체까지의 경로 수."""
    missing: int | None = None
    """정리 — 이 객체로 오는 관계 중 수량 없음인 것."""


class ExplodeTopOut(ExplodeObjectOut):
    """어디에 쓰였나의 맨 위 객체(부모가 없는 것) — 「그것 하나에 시작 객체가 총 몇 개」."""

    total: float
    paths: int
    level: int
    """가장 먼 단계."""


class ExplodeTotalsOut(BaseModel):
    objects: int
    """서로 다른 보이는 객체 수(시작 객체는 뺀다)."""
    lines: int
    """실린 줄 수."""
    lines_total: int
    """자르기 전의 전체 줄 수 — 단계별은 경로 수의 합."""
    links: int
    """따라간 관계 수."""
    missing: int
    """수량 없음 — 수량 칸이 비었거나 숫자가 아닌 관계 수(1개로 셌다)."""
    hidden: int
    """지나간 볼 수 없는 객체 수(조회를 부서로 좁힌 설치의 남의 부서) — 줄로는 가린다."""
    deleted: int
    """지나간 삭제된 객체 수 — 롤업 · 하위 포함과 같이 그 아래는 센다."""


class ExplodeOut(BaseModel):
    """BOM 전개(ADR 0040) — 관계의 수량을 경로 따라 곱한 것."""

    mode: str
    """summary(정리) · indented(단계별) · where_used(어디에 쓰였나)."""
    root: ExplodeObjectOut
    """시작 객체 — 전개면 뿌리, 어디에 쓰였나면 그 객체."""
    as_of: date
    relation: str
    relation_label: str
    parent_end: str
    quantity_key: str
    """관계 종류의 수량 칸 — 비었으면 모든 관계를 1개로 셌다(참조 칸 트리도 그렇다)."""
    quantity_label: str
    lines: list[ExplodeLineOut]
    tops: list[ExplodeTopOut] = Field(default_factory=list)
    """어디에 쓰였나 — 맨 위 객체마다 그것 하나에 시작 객체가 총 몇 개."""
    totals: ExplodeTotalsOut
    truncated: bool
    """줄 상한(`limit`)에 닿아 다 싣지 않았다 — `totals.lines_total` 이 전체 줄 수."""


# --- 일괄 -------------------------------------------------------------------


class ImportRowOut(BaseModel):
    row: int
    """파일의 몇 번째 행인가(헤더 다음이 1). 오류를 고치러 갈 자리."""
    action: str
    """`create` · `update` · `unchanged` · `error`."""
    label: str
    key: str | None
    object_id: uuid.UUID | None
    changes: list[str]
    """바뀌는 칸. 「고침」 이 무엇을 고치는지 보여 준다 — 안 보여 주면 사람은 안 누른다."""
    message: str


class ImportPlanOut(BaseModel):
    applied: bool
    rows: list[ImportRowOut]
    errors: list[str]
    """행과 무관한 오류(모르는 열, 상한). 하나라도 있으면 **아무것도 안 넣는다.**"""
    counts: dict[str, int]


class ImportRowsRequest(BaseModel):
    """파일 대신 JSON 으로 — MCP 가 쓴다. 규칙은 파일과 같다."""

    rows: list[dict[str, Any]]
    workspace_slug: str | None = None
    apply: bool = False
    aliases_mode: Literal["add", "replace"] = "add"
    """별칭 칸을 **더할지 맞출지.** 기본은 더하기 — 다시 적재할 때 사람이 화면에서 붙인
    별칭이 사라지지 않게. `replace` 는 파일을 정본으로 볼 때만(허브 → 쌍둥이)."""
    human_edits: Literal["keep", "overwrite"] = "keep"
    """**사람이 화면에서 고친 칸**을 비켜 갈지 덮을지. 기본은 비켜 가고 줄에 적는다 —
    적재가 사람의 수정을 조용히 되돌리면, 사람은 고치기를 그만둔다."""
    relations_mode: Literal["add", "replace", "replace_type"] = "add"
    """관계 파일을 **더할지 맞출지.** `replace` 는 파일에 나온 (출발 객체 · 관계 종류)
    범위에서, `replace_type` 은 (출발 타입 · 관계 종류) **전체**에서 파일에 없는 선을
    계획에 「끊음」 으로 올린다. 넓은 쪽은 파일이 그 타입의 전부일 때만 쓴다."""


# --- 별칭 검수 ---------------------------------------------------------------


class AliasReviewOut(BaseModel):
    """검수 대기 별칭 한 줄 — **어느 객체의 무엇이고 어디서 왔나.**"""

    id: uuid.UUID
    object_id: uuid.UUID
    object_label: str
    object_key: str | None
    value: str
    kind: str
    source: str = ""
    """어디서 온 이름인가 — 적재가 적어 둔다(「고장모드 리스트 v3」)."""
    note: str = ""
    created_at: datetime


class AliasReviewPage(BaseModel):
    items: list[AliasReviewOut]
    total: int


class AliasReviewRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["approve", "remove"] = "approve"
    """확인하거나 지운다. **둘 다 둔다** — 확인만 되면 「아니다」 를 말할 자리가 없어
    사람은 둘 다 안 한다."""


class AliasReviewResult(BaseModel):
    done: int
    refused: list[str] = Field(default_factory=list)
    """못 한 줄과 이유 — 하나가 막혀도 나머지는 간다."""


# --- 지우기 전에 -------------------------------------------------------------


class RefHitOut(BaseModel):
    """이 객체를 **속성으로** 가리키는 객체 하나."""

    object_id: uuid.UUID
    label: str
    key: str | None
    type_slug: str
    type_label: str
    property_key: str
    property_label: str


class RelationHitOut(BaseModel):
    relation_id: uuid.UUID
    relation: str
    outgoing: bool
    other_id: uuid.UUID
    other_label: str
    other_type_slug: str
    valid_from: date | None = None
    valid_to: date | None = None


class ReferencesOut(BaseModel):
    property_refs: list[RefHitOut]
    relations: list[RelationHitOut]
    hidden_property_refs: int
    """볼 수 없는 부서의 참조 수. **수만 말한다** — 안 말하면 「아무것도 안 걸렸다」 로
    읽는다."""
    hidden_relations: int
    more_property_refs: int = 0
    """보이지만 목록에 다 싣지 않은 참조 수 — 인기 객체는 수만 건이 가리킨다. 「외 N개」 로
    말한다."""
    total: int


class MergeRequest(BaseModel):
    into: uuid.UUID
    """이긴 쪽. 같은 타입이어야 한다."""


class MergeUnfilledOut(BaseModel):
    """병합이 채우지 않은 이긴 쪽의 빈 칸 하나 — 값은 싣지 않는다(읽는 사람이 열람 제한으로 그
    칸을 못 볼 수 있다). 진 쪽의 값은 지운 진 쪽에 남는다."""

    key: str
    label: str
    reason: str
    """「이긴 쪽의 부서에 같은 값이 이미 있습니다」 등."""


class MergeResultOut(BaseModel):
    into: uuid.UUID
    property_refs: int
    relations_moved: int
    relations_dropped: int
    """겹쳐서 버린 관계 — 두 겹으로 남기면 병합이 아니라 복제다."""
    documents_moved: int = 0
    """진 쪽 문서 본문을 이긴 쪽의 빈 문서 칸에 쓴 수(ADR 0106)."""
    documents_appended: int = 0
    """둘 다 본문이 있어 이긴 쪽 본문 뒤에 붙인 수 — 이긴 쪽의 앞 판이 남는다."""
    documents_kept: int = 0
    """붙이면 상한을 넘어 진 쪽에 남긴 문서 칸 수."""
    mentions_moved: int = 0
    watches_moved: int = 0
    elsewhere_moved: int = 0
    """다른 모듈(장표의 주제 · 고른 기록)이 이긴 쪽으로 옮긴 행 수."""
    unfilled: list[MergeUnfilledOut] = []
    """채우지 않은 칸 — 범위가 부서인 타입을 부서를 넘어 병합할 때, 진 쪽의 유일 값으로 이긴 쪽
    빈 칸을 채우면 이긴 쪽 부서에 같은 값이 둘이 되는 칸. 병합은 막지 않는다."""


# --- 이력 -------------------------------------------------------------------


class SnapshotOut(BaseModel):
    """그 시점의 값 전체 — 지금 값에서 기록을 거꾸로 대어 재구성한 것."""

    key: str | None
    label: str
    status: str
    properties: dict[str, Any]
    description: str = ""
    valid_from_year: int | None = None
    valid_to_year: int | None = None


class HistoryBatchOut(BaseModel):
    id: uuid.UUID
    field_label: str
    size: int
    """그때 같이 바뀐 행 수."""


class HistoryRunOut(BaseModel):
    """이 기록을 남긴 **묶음 판**과 그 원천(ADR 0087)."""

    id: uuid.UUID
    """묶음 판 번호 — 그 판을 통째로 되돌리는 자리(`POST /bundles/runs/{id}/undo`)."""
    at: datetime
    source: str = ""
    """그 묶음의 관리 이름(잠금) — 비면 잠금 없이 넣었다."""
    label: str = ""
    origin: dict[str, Any] = Field(default_factory=dict)
    """원천 파이프라인의 실행 `{system, pipeline, run, url, trace}` — 비면 직접 넣은 묶음."""
    trace_url: str | None = None
    """이 객체 하나의 출처를 원천에서 거꾸로 보는 주소 — `origin.trace` 의 `{type}` ·
    `{key}` 를 채운 것. 식별자가 없거나 원천이 틀을 안 줬으면 없다."""


class HistoryEntryOut(BaseModel):
    id: uuid.UUID
    at: datetime
    actor_label: str
    action: str
    reason: str | None
    kind: str
    """`object` 는 값이 바뀐 기록, `relation` 은 관계가 걸리거나 끊긴 기록."""
    changes: dict[str, Any]
    """칸별 `{before, after}`. 속성은 `properties.<키>` 로 풀어서."""
    relation: dict[str, Any] | None
    snapshot: SnapshotOut | None
    """값 기록에만 있다. 되돌리기의 목표."""
    batch: HistoryBatchOut | None = None
    """여럿 골라 고치기로 **같이 바뀐** 기록이면 그 묶음. 한 번에 되돌리는 입구다."""
    run: HistoryRunOut | None = None
    """묶음 가져오기로 남은 기록이면 그 판과 원천(어느 시스템의 어느 실행에서 왔나)."""
    evidence: dict[str, Any] | None = None
    """그 줄의 **근거**(ADR 0110) — 묶음이 행마다 실어 온 원천의 자리: `file` · `sheet` ·
    `row` · `rows` · `page` · `slide` · `quote`(원문 인용) · `confidence` · `sha256`. 근거 없이
    들어왔거나 사람이 고친 기록이면 없다."""
    document: dict[str, Any] | None = None
    """문서를 고친 기록(ADR 0053)이면 `{key, revision, chars, via, note}` — 되돌리기는 문서의
    판 이력에서."""


class HistoryPageOut(BaseModel):
    """이력의 한 쪽 — 최근 것이 앞(`GET .../history/page`)."""

    items: list[HistoryEntryOut]
    total: int
    """이 갈래(`kind`)의 전체 기록 수 — 쪽과 상관없이."""
    counts: dict[str, int]
    """갈래마다 기록 수 — `object`(값 기록 — 이 객체의 값 · 문서 · 첨부 · 문서 속 이름) ·
    `relation`(관계 기록 — 이 객체가 한쪽 끝인 관계 · 링크 · 관계 제안)."""
    limit: int
    next_before: uuid.UUID | None = None
    """더 오래된 기록이 있으면 다음 쪽의 `before`(이 쪽의 맨 끝 기록), 없으면 null — 이것이
    없어야 이력의 끝이다."""


class FieldEvidenceOut(BaseModel):
    """칸 하나의 지금 값이 **어디서 왔나**(ADR 0110) — 그 칸을 마지막으로 바꾼 기록."""

    evidence: dict[str, Any] | None
    """그 기록의 근거(`HistoryEntryOut.evidence` 와 같은 꼴). None 이면 근거 없이 바뀐 값이다
    (화면 · MCP 로 고침, 근거를 안 보낸 묶음)."""
    at: datetime
    actor_label: str
    action: str
    entry_id: uuid.UUID
    """그 이력 줄 — 되돌리기(`restore`)의 `entry_id` 와 같다."""
    run_id: uuid.UUID | None = None
    """묶음 판이면 그 번호."""


class ObjectEvidenceOut(BaseModel):
    fields: dict[str, FieldEvidenceOut]
    """속성 키(`vendor`) · 고정 칸(`label` · `description` · `status` · `key` · 연도) → 근거.
    값이 없는 칸은 없다."""


class RestoreRequest(BaseModel):
    entry_id: uuid.UUID
    base_updated_at: datetime | None = None
    """고치기(`ObjectPatchRequest.base_updated_at`)와 같다 — 그때와 지금을 견준 화면을 연 뒤 그
    사이 누가 수정했으면 409(OBJECTS-0162). 안 보내면 예전처럼 받는다."""


# --- 저장된 뷰 --------------------------------------------------------------


class ConditionOut(BaseModel):
    field: str
    op: str
    value: str = ""
    exclude: int = Field(default=0, ge=0, le=99)
    """0 이면 보통 조건, 1 이상이면 그 번호의 **제외 묶음**(같은 번호끼리 AND 로 묶어 뺀다 —
    주소의 `nf<번호>.<칸>.<연산>`, ADR 0015)."""
    edge: int = Field(default=0, ge=0, le=99)
    """0 이면 묶지 않음, 1 이상이면 그 번호의 **같은 관계 묶음**(ADR 0043) — 같은 번호의 조건은
    같은 관계 걸음의 **선 하나**(그 선의 칸 · 상대 · 상대의 칸)에서 함께 맞아야 걸린다. 주소의
    `fe<번호>.<칸>.<연산>`(제외 묶음 안이면 `nf<n>.fe<m>.`)."""


class SavedViewQuery(BaseModel):
    """뷰가 담는 것. 열·정렬은 안 담는다 — 그것은 타입 정의(`list_view`)의 몫이고,
    뷰마다 갈리면 「왜 이 뷰만 열이 다르지」 를 아무도 설명 못 한다."""

    q: str = ""
    conditions: list[ConditionOut] = Field(default_factory=list)
    status: str | None = None


class SavedViewSummary(BaseModel):
    """이 뷰를 **그림으로** 볼 때의 설정. 비어 있으면(group_by 가 없으면) 목록일 뿐이다.

    조건과 축은 같은 물음의 두 쪽이다(「영남 공급사를 등급별로」). 따로 두면 뷰를
    불러올 때마다 축을 다시 고르게 되고, 그 수고가 반복되면 사람은 CSV 로 내려받는다.
    """

    group_by: str = ""
    split_by: str = ""
    """세부 기준. 있으면 계열이 여럿이 되고, 쌓은 막대·나란한 막대·히트맵이 뜻을 갖는다."""
    metric: str = "count"
    metric_field: str | None = None
    chart: str = "bar"
    """bar · line · area · pie · heatmap. 그림 모양까지 담는다 — 「원으로 보던 것」 이
    막대로 뜨면 같은 뷰로 안 읽힌다. `heatmap` 은 두 축일 때만 뜻이 있다. **저장할 때 안 주면**
    통계의 `chart_hint` 와 같은 규칙으로 담는다(ADR 0113) — 기준이 날짜 칸이면 `line`, 세부
    기준 값이 여덟을 넘고 막대가 둘 이상이면(그 뷰의 조건으로 센다) `heatmap`, 아니면(셀 수
    없을 때도) `bar`."""

    stacked: bool = False
    """막대를 쌓을지. 여럿을 나란히 두면 「전체가 얼마인지」 를 못 읽는 물음이 있다."""
    order: str = "desc"
    """desc(큰 값부터) · asc(작은 값부터) · key(키 순 — 날짜 축을 시간순으로). 작은 값부터는
    「가장 낮은 것」 을 찾을 때 쓴다. **저장할 때 안 주면** 기준이 날짜 칸이면 `key`, 아니면
    `desc`."""
    grain: str = ""
    """날짜 축의 기간 단위(day · week · month · quarter · year). 비우면 해."""


class SavedViewOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    name: str
    query: SavedViewQuery
    owner_user_id: uuid.UUID
    owner_label: str
    workspace_slug: str | None
    """있으면 그 부서가 함께 쓴다. 없으면 내 것."""
    summary: SavedViewSummary
    home_order: int | None
    """부서 홈에 올린 자리. NULL 이면 홈에 없다."""
    can_edit: bool
    created_at: datetime
    updated_at: datetime


class SavedViewWriteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    query: SavedViewQuery
    workspace_slug: str | None = None
    """부서와 함께 쓸지. 그 부서의 관리자여야 한다."""
    summary: SavedViewSummary | None = None
    on_home: bool = False
    """저장하면서 **바로 부서 홈에 올릴지.**

    한 번에 받는 이유: 화면에서 「홈에 올리기」 는 한 동작인데 요청 둘로 나누면 저장은
    됐는데 안 올라간 상태가 생기고, 그때 사람은 자기가 무엇을 빠뜨렸는지 모른다.
    """


class SavedViewPatchRequest(BaseModel):
    """**안 보낸 것은 그대로다.** `home_order` 만 보내 홈에 올리거나 내린다."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    query: SavedViewQuery | None = None
    summary: SavedViewSummary | None = None
    on_home: bool | None = None
    """true 면 부서 홈 맨 끝에 올리고, false 면 내린다."""
    home_position: int | None = Field(default=None, ge=0)
    """부서 홈에서 몇 번째 자리로. 서버가 그 부서의 홈 뷰들을 **통째로 다시 매긴다** —
    화면이 자리를 제 손으로 매겨 여러 번 저장하면 중간 실패가 순서를 뒤섞는다."""


class HomeMetricOut(BaseModel):
    """부서 홈에 올린 지표 하나 — 값은 화면이 지표의 추이(`/metrics/<slug>/series`)로
    읽는다."""

    id: uuid.UUID
    metric_slug: str
    metric_label: str
    split: str | None
    """선을 나눌 기준 이름 — 없으면 합계 한 줄."""
    home_order: int


class HomeAnalysisOut(BaseModel):
    """부서 홈에 올린 저장한 분석 하나(ADR 0119) — 값은 화면이 그 인자로 분석 경로를 불러
    **보는 사람의 범위로** 지금 센다(남긴 결과가 아니다)."""

    id: uuid.UUID
    """저장한 분석의 id."""
    metric_slug: str
    metric_label: str
    name: str
    description: str
    recipe: str
    recipe_label: str
    params: dict[str, str]
    link: str
    """분석 탭을 이 인자로 연다."""
    home_order: int


class HomeWidgetOut(BaseModel):
    """부서 홈에 올라간 것 하나 — **저장된 뷰 · 지표 · 저장한 분석**(`kind`). 홈 화면은 타입을
    모르므로 여기서 다 실어 준다. 셋은 한 줄에 선다(자리 값을 함께 매긴다)."""

    kind: str = "view"
    """`view` · `metric` · `analysis`."""
    view: SavedViewOut | None = None
    metric: HomeMetricOut | None = None
    analysis: HomeAnalysisOut | None = None
    type_label: str
    """뷰는 그 타입, 지표 · 저장한 분석은 지표의 원천 기록 타입의 이름."""
    icon: str
    workspace_slug: str
    workspace_name: str
    """어느 부서의 것인가. 여러 부서를 한 화면에 놓을 때 **어디 것인지 안 적으면
    같은 이름의 위젯 둘이 나란히 서고 아무도 구별 못 한다.**"""


class WatchedOut(BaseModel):
    """내가 지켜보는 것 한 줄 — **최근 바뀐 것부터.**"""

    id: uuid.UUID
    type_slug: str
    type_label: str
    icon: str
    label: str
    key: str | None
    status: str
    updated_at: datetime


# --- 품질 -------------------------------------------------------------------


class QualityHitOut(BaseModel):
    id: uuid.UUID
    label: str
    key: str | None
    detail: str
    """왜 걸렸나."""


class QualityFindingOut(BaseModel):
    kind: str
    kind_label: str
    type_slug: str
    type_label: str
    count: int
    """전부 센 수. 아래 목록은 상한까지만."""
    hits: list[QualityHitOut]


class QualityReportOut(BaseModel):
    findings: list[QualityFindingOut]
    sample_limit: int
    skipped: list[str] = Field(default_factory=list)
    """**너무 커서 훑지 않은 타입**(이름과 건수). 검사 셋(중복 · 별칭 충돌 · 깨진 참조)은
    값을 정규화해 견주므로 행을 파이썬으로 읽어야 한다 — 몇십만이면 화면이 멎는다.
    안 센 것을 말하지 않으면 사람은 「걸린 것이 없다」 로 읽는다."""


class AiUsageMadeOut(BaseModel):
    month: str
    """`YYYY-MM`(UTC)."""
    channel: str
    """`screen` · `kit` · `mcp` · `gateway` · `token` · `datasource` · `job` · `other`."""
    label: str
    objects: int
    relations: int


class AiUsageCorrectedOut(BaseModel):
    key: str
    """통로(`corrected`) 또는 확신도 구간(`calibration`)."""
    label: str
    made: int
    corrected: int
    """만든 뒤 30일 안에 사람이 화면에서 칸을 고친 수 — 하한."""


class AiUsagePlanOut(BaseModel):
    channel: str
    label: str
    planned: int
    applied: int
    cancelled: int
    failed: int
    waiting: int
    abandoned: int
    """파일 보관 기간이 지나 이제 적용할 수 없는 계획."""
    working: int


class AiUsageReviewOut(BaseModel):
    kind: str
    origin: str
    label: str
    decided: int
    recommended: int
    followed: int


class QualityAiUsageOut(BaseModel):
    """AI 활용 현황(ADR 0115) — 수만. 이름 · 값은 없다."""

    months: list[str]
    made: list[AiUsageMadeOut]
    """달마다 · 통로마다 만든 객체 · 관계 수."""
    corrected: list[AiUsageCorrectedOut]
    """기계가 만든 객체 가운데 사람이 고친 몫 — 통로마다."""
    calibration: list[AiUsageCorrectedOut]
    """같은 몫을 확신도 구간마다 — 보정 곡선."""
    plans: list[AiUsagePlanOut]
    """최근 30일 계획의 끝 — 통로마다."""
    review: list[AiUsageReviewOut]
    """검토함 결정의 출처마다 추천을 따른 수 — 사람이 하나씩 정한 결정만."""
    window: str
    """고친 몫을 센 객체를 만든 기간."""
    notes: list[str]
    counted_at: datetime
    """달마다 만든 수 · 고친 몫을 감사 기록에서 센 때 — 한 시간 동안 그 수를 그대로 쓴다(감사
    기록 반년치를 열 때마다 다시 세지 않게). 계획 · 검토함은 늘 지금 것이다."""
    uncounted: list[str] = Field(default_factory=list)
    """읽기 상한에 걸려 세지 못한 부분 — `made`(달마다 만든 수) · `corrected`(사람이 수정한
    비율 · 확신도 구간). 그 부분의 빈 목록은 「없다」 가 아니라 「못 셌다」 이고, 까닭은
    `notes` 에 있다."""


# --- 통계 ----------------------------------------------------------------


class FieldOptionOut(BaseModel):
    """이어진 것 너머의 칸 하나 — 조건 고르개와 통계 기준이 **같은 주소**를 쓴다."""

    field: str
    """`ref.<참조 칸>.<칸>` · `out.<관계>` · `out.<관계>.<칸>` · `in.<관계>[.<칸>]`."""
    label: str
    """「개발사 › 국가」."""
    heading: str
    """고르개에서 묶어 보여 줄 제목 — 「개발사 (시뮬레이션 기업)」 · 「관계 · 사용 부서」."""
    data_type: str
    """`relation` 이면 상대 타입이 하나로 정해지지 않아 있음/없음만 걸 수 있다."""
    multi: bool = False
    enum_options: list[str] | None = None
    ref_type_slug: str | None = None
    edge: bool = False
    """**선의 칸**(`out.<관계>~<관계 속성>` — 관계 속성 · 시작일 · 끝날, ADR 0043). 같은 선에서
    함께 맞아야 하는 조건은 같은 관계 묶음(`edge` 번호)으로 묶는다."""


class GroupOptionOut(BaseModel):
    """기준으로 쓸 수 있는(또는 집계할 수 있는) 칸 하나. 화면의 고르개가 이것만 보여 준다."""

    field: str
    label: str
    kind: str
    multi: bool = False
    """여러 값 칸 — 한 행이 여러 막대에 든다."""
    heading: str = ""
    """이어진 것 너머의 기준이면 그 제목. 자기 칸은 비어 있다."""


class PartOut(BaseModel):
    """세부 기준으로 나눈 조각 하나 — 세부 기준의 값별로. 합은 그 칸의 `count` 와 맞는다."""

    key: str | None
    label: str
    count: int
    value: float | None = None


class DrillOut(BaseModel):
    """막대를 누를 때 거는 조건 — 계층 축(ADR 0035)이면 `f.<field>.<op>=<key>`. 기준의 주소
    (`…@<단계>`)는 조건의 칸이 아니라서 따로 준다."""

    field: str
    op: str


class RangeOut(BaseModel):
    """날짜 칸의 범위 조건 — `f.<칸>.gte` · `f.<칸>.lt` 로 그대로 쓴다."""

    gte: str
    lt: str | None = None
    """「앞까지」 의 끝. **null 이면 끝이 열렸다** — 9999년의 마지막 기간(「종료 없음」
    9999-12-31 의 막대)은 다음 기간이 없어 `gte` 하나가 그 기간 전부다."""


class BucketOut(BaseModel):
    key: str | None
    """거르기에 그대로 넣을 수 있는 값. 빈 칸이면 null. 날짜 축이면 **기간의 시작일**이다."""
    label: str
    count: int
    value: float | None = None
    range: RangeOut | None = None
    """날짜 축이면 이 칸의 범위 — 막대를 누르면 `gte` · `lt` 두 조건이 된다. 키 하나를 `eq` 로
    걸면 0건이다(저장값은 날짜 하나하나다)."""
    drill: DrillOut | None = None
    """계층 축이면 누를 때 거는 조건(그 단계의 조상이면 「하위 전체」, 얕은 것이면
    「같음」)."""
    parts: list[PartOut] = Field(default_factory=list)
    """세부 기준을 줬을 때 이 쪽의 값(`splits`)마다의 조각."""
    other_part: PartOut | None = None
    """이 쪽에 없는 세부 기준 값들(앞 쪽 · 뒤 쪽)을 묶은 「그 밖에 N종류」 조각 — 그런 값이 이
    막대에 있을 때만(ADR 0079). `parts` 와 이것의 건수 합이 `count` 다(여러 값 칸이면 더 클 수
    있다). 값(`value`)은 합 · 최솟값 · 최댓값만(평균은 비운다)."""


class SummaryOut(BaseModel):
    """묶어 센 결과. **막대의 합이 total 과 다르면 그 차이가 「그 밖에」 다** —
    숨기면 사람은 그 차이를 오류로 읽는다."""

    group_field: str
    group_label: str
    order: str
    grain: str | None = None
    """날짜 축이면 묶은 기간 단위."""
    split_field: str
    split_label: str
    splits: list[str]
    """세부 기준 값들의 차례. 화면이 계열 순서를 여기서 가져간다 — 칸마다 나오는 대로
    만들면 첫 칸에 없던 값이 뒤에서 튀어나와 색이 밀린다."""
    other_splits: int
    """이 쪽에 없는 세부 기준 값의 수 — 막대마다 `other_part` 로 묶인다."""
    split_total: int = 0
    """세부 기준 값의 전체 수(보여 준 막대 안에서) — `split_offset + len(splits) < split_total`
    면 다음 쪽이 있다(`split_offset` 을 늘려 다시 부른다)."""
    split_offset: int = 0
    metric: str
    metric_field: str | None
    metric_label: str
    total: int
    buckets: list[BucketOut]
    other_groups: int
    other_count: int
    """이 쪽에 없는 막대의 수와 그 건수(앞 쪽 · 뒤 쪽) — 문턱에 못 미친 것은 `below_*`, 그 뒤
    기간은 `later_*`."""
    later_groups: int = 0
    later_count: int = 0
    """**그 뒤** — 날짜 축 시간순 창(`recent`)에서 그럴듯한 해 뒤(`later_from` 부터 — 「종료
    없음」 9999-12-31 · 먼 미래 오타)의 기간 수와 그 건수. 창의 끝을 정하지 않고 막대로도
    세우지 않는다(그 값 하나가 창을 9999년에 붙이지 않게). 보려면 기간 조건(`gte` =
    `later_from`)을 건다 — 그러면 막대로 선다. 그 밖의 차례 · 문턱이 있으면 0."""
    later_from: str | None = None
    """그 뒤의 시작일(2100-01-01) — 그 뒤가 있을 때만."""
    recent: bool = False
    """날짜 축을 시간순(`order=key`)으로 세웠다 — **최근 기간부터** 잘랐다(ADR 0113). 첫 쪽이면
    접힌 것(`other_*`)은 모두 그보다 앞 기간이고, 문턱이 없으면 남긴 기간 안의 빈 기간이 건수 0
    칸으로 선다. 더 앞을 보려면 기간 거르기를 걸거나 `next_offset` 으로."""
    next_offset: int | None = None
    """다음 쪽을 받을 `offset` — null 이면 이 쪽이 끝이다. 날짜 축 시간순은 빈 기간까지 칸으로
    세므로 `offset + len(buckets)` 로 셈하지 않는다."""
    chart_hint: str = "bar"
    """규칙으로 정한 그림 모양 — 날짜 축은 `line`, 세부 기준 값이 여덟을 넘고 막대가 둘
    이상이면 `heatmap`, 막대 하나뿐이면 `count`, 나머지는 `bar`. 그림 모양을 고르지 않은
    화면 · 뷰가 쓴다."""
    offset: int = 0
    """이 쪽이 몇 번째 막대부터인가(0 부터). 날짜 축 시간순이면 최근에서 몇 기간 앞부터인가."""
    groups: int = 0
    """문턱(`min_value` · `max_value`)을 넘은 막대의 **전체** 수(빈 기간 0 칸은 안 센다) — 다음
    쪽은 `next_offset` 을 본다."""
    below_groups: int = 0
    below_count: int = 0
    """문턱에 못 미쳐 뺀 막대의 수와 그 건수(문턱이 없으면 0)."""
    overlap: bool = False
    """기준·세부 기준이 여러 값 칸이면 True — **막대의 합이 total 보다 클 수 있다.**
    한 행이 여러 막대에 들기 때문이다. 화면이 그 사실을 적는다."""
    group_options: list[GroupOptionOut]
    metric_options: list[GroupOptionOut]
    link: str | None = None
    """같은 거르기 · 같은 통계 설정으로 **통계를 펼쳐 연 목록 화면 주소**
    (`/o/<slug>?…&group=1&group_by=…`) — 라우터 기준의 상대 경로(앞에 `base_path` 없음).
    주소의 규칙은 목록(`ObjectPageOut.link`)과 같고, 통계 설정(group_by · split_by · metric ·
    metric_field · order · grain)은 요청에 온 것만 싣는다(안 온 것은 화면의 기본이 API 의
    기본과 같다)."""
    link_missing: list[str] = Field(default_factory=list)
    """요청에 있었지만 화면이 주소로 받지 못해 빠진 인자 이름 — 목록과 같은 규칙에,
    인터페이스의 통계면 통계 설정도(인터페이스 목록 화면은 통계 설정을 주소로 안 받는다)."""
    freshness: list[FreshnessOut] = Field(default_factory=list)
    """그 타입에 들어오는 원천의 마지막 성공 · 실패 중 · 멎음 — 이름 순. 비면 들어오는 원천이
    없다(손으로 · MCP 로 넣는 타입). 인터페이스면 구현 타입 전부의 원천, 다른 표를 비추는
    타입(system)은 통계가 없다."""
    scope: str | None = None
    """자료 범위 표지(ADR 0083) — 센 타입(인터페이스면 고른 구현 타입들)에 적힌 `scope`. 모두
    같으면 그 값, 섞였으면 `mixed`(무엇이 섞였는지는 `scope_mix`), 모두 미지정이면 null."""
    scope_mix: list[str] = Field(default_factory=list)
    """`scope` 가 `mixed` 일 때 섞인 값들(미지정은 「(미지정)」). 아니면 빈 목록."""


class CensusRowOut(BaseModel):
    """전수 집계의 묶음 하나(ADR 0079) — 통계의 막대와 같은 모양(조각 없이)."""

    key: str | None
    """거르기에 그대로 넣을 수 있는 값. 빈 칸이면 null. 날짜 축이면 기간의 시작일."""
    label: str
    count: int
    value: float | None = None
    """`metric` 이 count 가 아닐 때의 값."""
    range: RangeOut | None = None
    drill: DrillOut | None = None


class CensusCheckOut(BaseModel):
    """**묶음의 합이 전체와 맞는가** — 받은 쪽이 다시 더해 보지 않아도 되게."""

    total: int
    """거르기를 통과한 기록 수."""
    group_sum: int
    """묶음 건수의 합."""
    difference: int
    """`group_sum - total`. 0 이면 빠지거나 겹친 것이 없다."""
    matches: bool
    multi: bool
    """여러 값 기준 — 한 기록이 여러 묶음에 들어 합이 더 클 수 있다(틀린 것이 아니다)."""
    message: str
    """사람이 읽는 판정 — 그대로 옮긴다."""


class CensusOut(BaseModel):
    """전수 집계(ADR 0079) — 묶음을 **접지도 자르지도 않고 전부**, 합의 검증값과 함께.

    묶음이 `INLINE_MAX`(5,000) 개 이하면 `rows` 가 전부다(`complete` 참). 넘으면 수 · 검증값만
    오고 작업(`job`)이 전부를 만든다 — 끝나면 `GET .../census/rows?cursor=<next_cursor>` 로
    나눠 받는다."""

    group_field: str
    group_label: str
    metric: str
    metric_field: str | None
    metric_label: str
    order: str
    grain: str | None = None
    total: int
    groups: int
    """묶음의 전체 수."""
    check: CensusCheckOut
    rows: list[CensusRowOut] = Field(default_factory=list)
    complete: bool
    """`rows` 가 묶음 전부인가."""
    job: JobOut | None = None
    """묶음이 많아 작업으로 돌렸으면 그 작업 — 끝나면 `next_cursor` 로 줄을 받는다."""
    next_cursor: str | None = None
    """다음에 받을 줄의 커서(작업의 결과에서) — `GET .../census/rows?cursor=`."""
    link: str | None = None
    """같은 거르기 · 같은 기준으로 통계를 펼쳐 연 목록 화면 주소(통계와 같은 규칙)."""
    link_missing: list[str] = Field(default_factory=list)
    freshness: list[FreshnessOut] = Field(default_factory=list)
    scope: str | None = None
    """자료 범위 표지(ADR 0083) — 목록 · 통계와 같다."""
    scope_mix: list[str] = Field(default_factory=list)


class CensusRowsOut(BaseModel):
    """작업이 만든 전수 집계의 한 쪽 — 커서로 넘긴다."""

    job_id: uuid.UUID
    status: str
    """작업 상태 — `done` 이 아니면 줄이 없다(끝나면 다시 부른다)."""
    group_field: str = ""
    group_label: str = ""
    metric: str = "count"
    metric_label: str = ""
    total: int = 0
    groups: int = 0
    check: CensusCheckOut | None = None
    """작업이 센 검증값 — 작업이 센 때의 것이다."""
    offset: int = 0
    """이 쪽이 몇 번째 묶음부터인가."""
    rows: list[CensusRowOut] = Field(default_factory=list)
    next_cursor: str | None = None
    """다음 쪽의 커서 — 마지막 쪽이면 null."""


class WatchRequest(BaseModel):
    """지켜보기 켜고 끄기. **여러 번 눌러도 같은 결과다.**"""

    on: bool


class WatchOut(BaseModel):
    watching: bool
    watcher_count: int


# --- 여럿 골라 한 칸 바꾸기 ----------------------------------------------------


class BulkEditRow(BaseModel):
    id: uuid.UUID
    label: str
    action: str
    """change · unchanged · error."""
    before: str
    after: str
    message: str
    job_path: str | None = None
    """여기서 못 하고 작업으로 해야 하는 행 — 그 주소(가리키는 기록이 많은 객체의 지우기)."""


class BulkEditPlanOut(BaseModel):
    """**계획 먼저.** 몇 건이 바뀌고, 몇 건이 이미 그 값이고, 몇 건은 왜 안 되나."""

    applied: bool
    batch_id: uuid.UUID | None = None
    """적용했을 때만 — 같이 바뀐 것을 한 번에 되돌릴 때 이 번호를 쓴다."""
    field: str
    field_label: str
    rows: list[BulkEditRow]
    counts: dict[str, int]
    fields: list[dict[str, str]]
    """고를 수 있는 칸 — 화면의 고르개가 이것만 보여 준다."""


class BulkEditRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1)
    field: str
    """status · description · workspace · properties.<칸>."""
    value: Any = None
    apply: bool = False


class BulkUndoRequest(BaseModel):
    apply: bool = False


# --- 여럿 골라 지우기 ---------------------------------------------------------


class BulkDeletePlanOut(BaseModel):
    """**계획 먼저.** 몇 건이 지워지고, 몇 건은 왜 안 되나."""

    applied: bool
    mode: str
    """block · detach."""
    rows: list[BulkEditRow]
    counts: dict[str, int]


class BulkDeleteRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1)
    mode: Literal["block", "detach"] = "block"
    """`block` — 가리키는 것이 있으면 그 행은 거절.
    `detach` — 참조를 비우고 관계를 끊고 지운다. 한 건씩 지우는 길과 같은 두 갈래다."""
    apply: bool = False


class PointOut(BaseModel):
    """점 하나 — 상자 그림의 값, 산점도의 좌표."""

    id: uuid.UUID
    label: str
    group: str
    x: float | None
    y: float | None = None


class PointsOut(BaseModel):
    """**안 센 값들.** 분포는 집계로 안 보인다 — 평균이 같은 두 공정이 전혀 다른
    모양일 수 있고, 그 차이가 대개 문제의 자리다."""

    x_label: str
    y_label: str
    group_label: str
    rows: list[PointOut]
    total: int
    truncated: bool
    """상한을 넘어 잘렸나. **잘렸는데 말 안 하면 그 그림은 「이게 전부」 로 읽힌다.**"""
    number_fields: list[GroupOptionOut]
    """숫자 칸 — 화면의 고르개가 이것만 보여 준다."""
    group_options: list[GroupOptionOut]


# --- 해소 · 진단 --------------------------------------------------------------


class ResolveHit(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    key: str | None
    label: str
    aliases: list[str] = Field(default_factory=list)
    status: str
    matched_by: str
    """무엇으로 맞았나 — `id` · `key` · `alias` · `label` · `contains` · `near`(글자가 비슷한
    짐작 — `ResolveOut.near` 에만)."""
    hint: str = ""
    type_slug: str = ""
    """어느 타입의 객체인가 — 인터페이스로 물으면 후보가 여러 타입에서 온다."""
    score: float | None = None
    """`near` 의 비슷함(pg_trgm, 0~1)."""


class ResolveOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    match: str
    """`exact` 면 `object` 를 쓴다. `candidates` 면 **쓰지 말고 사람에게 묻는다.**
    `none` 이면 없다."""
    object: ResolveHit | None = None
    candidates: list[ResolveHit] = Field(default_factory=list)
    hint: str = ""
    truncated: bool = False
    near: list[ResolveHit] = Field(default_factory=list)
    """`none` 일 때만 — 축 타입에서 이름 · 식별자 · 별칭의 **글자가 비슷한 것**(최대 3, 비슷한
    차례). **짐작이다** — `candidates` 가 아니므로 그대로 쓰지 않고 사람에게 보여 고르게
    한다."""


class ResolveManyIn(BaseModel):
    """이름 여럿을 **한 번에** — 한 줄에 한 번 물으면 왕복이 줄 수만큼 늘어난다."""

    names: list[str] = Field(min_length=1, max_length=500)
    near: bool = False
    """`none` 인 줄에 글자가 비슷한 짐작(`near`)도 — 기본은 끈다(줄마다 비슷함을 세면 느리다).
    `none` 인 줄만 다시 물을 때 켠다."""


class ResolveOneOut(ResolveOut):
    """`ResolveOut` 에 **무엇을 물었는지**를 붙인다 — 차례로만 맞추면 어긋난다."""

    name: str


class ResolveManyOut(BaseModel):
    items: list[ResolveOneOut]
    counts: dict[str, int]
    """`exact` · `candidates` · `none` 이 각각 몇 개인가 — 「몇 개가 안 풀렸나」 가
    한 줄로 보여야 한다."""


class FilterEffectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    label: str
    remaining: int
    """이 조건 하나만 빼면 몇 건."""
    unknown: int | None = None
    """그 칸에 **값이 없어서** 빠진 수 — 조건에 안 맞아 빠진 것과 다르다.
    `null` 은 0 이 아니라 **못 셌다**는 뜻이다."""


class ValueMissOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    """조건 이름 — `filters[].name` 과 같다."""
    label: str
    value: str
    """고를 값에 없는 값 — 건 그대로."""
    near: list[str] = Field(default_factory=list)
    """가까운 고를 값(최대 3) — **짐작이다**, 사람에게 확인한다."""
    options: list[str] = Field(default_factory=list)
    """그 칸의 고를 값(앞 20개)."""


class DiagnosisOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total: int
    reason: str
    """`has_rows` · `empty_type` · `not_visible` · `filters` · `no_implementers`(인터페이스를
    구현한 타입이 없다)."""
    message: str
    type_total: int | None
    """조건을 다 뺐을 때 내게 보이는 수. 가벼운 진단에서 부서로 좁힌 사람이면 null(세지 않았다
    — 0 이 아니라 모른다)."""
    hidden: int | None
    """있지만 안 보이는 수(내 부서 밖 · 열람 제한 — 까닭은 `hidden_by`). 가벼운 진단에서 보이는
    것이 있으면 null(세지 않았다)."""
    hidden_by: list[str] = Field(default_factory=list)
    """안 보이는 것의 까닭 — `department`(조회가 부서로 좁혀진 설치의 남의 부서 — 그 부서의
    관리자에게 요청) · `view_restriction`(시스템 관리자가 정한 열람 제한 — 시스템 관리자에게
    요청). 안 보이는 것이 없으면 빈다. 가벼운 진단처럼 세지 않았으면 걸릴 수 있는 까닭이다."""
    filters: list[FilterEffectOut] = Field(default_factory=list)
    """조건마다 「그것만 빼면 몇 건」 — **가벼운 진단(`mode=light`)에는 없다**(다시 세지
    않았다)."""
    next_steps: list[str] = Field(default_factory=list)
    values: list[ValueMissOut] = Field(default_factory=list)
    """**고를 값 밖의 값**으로 건 조건 — 「상태 = 양산중」 처럼 철자 · 띄어쓰기 · 다른 말로
    0건이 된 것. 조건 때문에 0건일 때만 싣고, `message` 가 먼저 말한다."""
    mode: str = "full"
    """`full`(조건마다 빼고 다시 센다) · `light`(다시 세지 않는다 — 계수표와 「보이는 것이
    있나」 만, 큰 타입의 기본, ADR 0081)."""


# --- 비슷한 기록(ADR 0022) -------------------------------------------------------------


class SimilarTagOut(BaseModel):
    """태그 하나 — 참조 칸과 가리키는 객체, 그 무게(ln(N / 그 태그를 가진 기록 수))."""

    field: str
    field_label: str
    value: str
    value_label: str | None
    """안 보이는 객체면 이름이 없다."""
    weight: float
    records: int


class SimilarItemOut(BaseModel):
    id: uuid.UUID
    key: str | None
    label: str
    status: str
    score: float
    """무게를 단 자카드 — 겹친 무게 / 합친 무게(0 ~ 1)."""
    shared: list[SimilarTagOut]
    """겹친 태그 — 무게 큰 것부터. 「왜 비슷한가」."""
    extra: int
    """이 기록에만 있는 태그 수."""


class SimilarOut(BaseModel):
    """비슷한 기록 — 축 태그가 많이 겹치는 기록(드문 태그가 겹칠수록 비슷하다)."""

    type_slug: str
    total: int
    """보이는 기록 수(무게의 N)."""
    fields: list[str]
    query: list[SimilarTagOut]
    items: list[SimilarItemOut]


class SimilarAskRequest(BaseModel):
    """태그 묶음으로 묻기 — {참조 칸: [객체 id, …]}. 기록이 아직 없는 이슈에서 찾을 때."""

    tags: dict[str, list[uuid.UUID]]
    fields: list[str] | None = None
    limit: int = Field(default=10, ge=1, le=50)


# --- 채울 곳 -------------------------------------------------------------------


class FillFieldOut(BaseModel):
    key: str
    label: str
    data_type: str
    required: bool
    filled: int
    missing: int
    rate: float
    """채움률 0 ~ 1."""
    uses: list[str]
    """쓰는 곳 — 「필수」 「지표 「월별 인입률」」 「코어 공개」 「뷰 2개」."""


class FillRelationOut(BaseModel):
    relation: str
    label: str
    side: str
    """`out`(이 타입이 출발) · `in`(도착) · `both`(방향 없음)."""
    one: bool
    """개수 제약으로 이 쪽은 「하나」 — 하나씩은 있어야 할 자리."""
    missing: int
    uses: list[str]


class FillTypeOut(BaseModel):
    type_slug: str
    type_label: str
    usage: str
    core: bool
    objects: int
    estimated: bool
    """표본에서 세어 늘린 어림인가."""
    sample_rows: int | None
    required_missing: int
    fields: list[FillFieldOut]
    """채움률이 낮은 칸부터 — 타입을 좁히지 않으면 몇 개까지만(`fields_more`)."""
    fields_more: int
    relations: list[FillRelationOut]
    unresolved_refs: int
    waiting_relations: int
    no_alias: int | None
    """별칭 없는 객체 — 축만(기록은 null)."""
    alias_candidates: int
    uses: list[str]


class FillPriorityOut(BaseModel):
    kind: str
    """`empty_type` · `field` · `relation` · `refs` · `waiting` · `aliases`."""
    type_slug: str
    type_label: str
    target: str
    target_label: str
    missing: int
    total: int
    score: float
    weight: int
    uses: list[str]
    gain: str
    """**이것을 채우면 무엇이 좋아지나.**"""
    link: str
    """화면 주소 — 빈 것만 거른 목록 등."""
    estimated: bool


class FillReportOut(BaseModel):
    """채울 곳 — 타입마다 비어 있는 것과, 쓰는 곳으로 가중해 줄 세운 것."""

    priorities: list[FillPriorityOut]
    types: list[FillTypeOut]
    notes: list[str]
    """표본 · 안 보이는 타입 · 셈의 규칙 — **어림이면 어림이라고 말한다.**"""


# --- 별칭 후보(못 찾은 말) -------------------------------------------------------


class AliasSuggestionOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    label: str
    key: str | None
    matched: str
    """label · key · alias — 어디가 비슷했나. `meaning` 이면 글자가 아니라 뜻이 가까웠다
    (ADR 0076)."""
    matched_text: str
    score: float
    """글자로 찾았으면 비슷함(0 ~ 1). 뜻으로 찾았으면 `scored_by` 의 값 — 눈금이 다르다."""
    scored_by: str = ""
    """뜻으로 찾은 것의 점수 — `rerank`(리랭커의 관련도) · `distance`(뜻의 거리). 글자로
    찾았으면 빈 글자."""


class AliasOriginOut(BaseModel):
    """이 코드를 보낸 원천 하나(ADR 0119)."""

    key: str
    """`datasource:<slug>` · `bundle:<출처>`."""
    kind: str
    """`datasource` · `bundle`."""
    label: str
    rows: int
    """지금 이 코드를 가리키는 그 원천의 줄 수 — 차례마다 덮는다(쌓지 않는다)."""


class AliasCandidateOut(BaseModel):
    id: uuid.UUID
    text: str
    """못 찾은 말 — 처음 친 표기 그대로."""
    scope: str
    """찾은 타입 · 인터페이스 slug. 비면 통합 검색."""
    scope_label: str
    scope_kind: str
    hits: int
    people: int
    """몇 사람이 찾았나(스물까지 센다)."""
    vias: list[str]
    """`resolve` · `search` · `list` — 사람이 못 찾은 자리. `datasource` · `bundle` — 원천이
    보낸 코드(ADR 0119)."""
    source_rows: int = 0
    """원천이 보낸 코드면 지금 그것을 가리키는 줄 수의 합(`origins`). 사람만 찾은 말이면 0."""
    origins: list[AliasOriginOut] = []
    """이 코드를 보낸 원천 — 줄 수가 많은 것부터."""
    status: str
    """`pending` · `attached` · `ignored`."""
    object_id: uuid.UUID | None
    object_label: str | None
    object_type_slug: str | None
    first_at: datetime
    last_at: datetime
    decided_at: datetime | None
    suggestions: list[AliasSuggestionOut]
    """「이것 아닐까」 — 짐작이다. 사람이 고른 것만 붙인다."""
    suggest_note: str
    suggested_at: datetime | None = None
    """「이것 아닐까」 를 **미리 셈한 때**(ADR 0074 — 워커가 세고 밤마다 다시 센다). 비면 지금
    셈했거나(아직 미리 셈하지 않은 줄) 셈하지 않았다."""


class AliasCandidatePage(BaseModel):
    items: list[AliasCandidateOut]
    total: int
    limit: int
    offset: int


class AliasAttachRequest(BaseModel):
    object_id: uuid.UUID
    value: str | None = Field(default=None, max_length=200)
    """붙일 글자 — 비우면 못 찾은 말 그대로."""
    apply: bool = False
    """거짓이면 **아무것도 안 바꾸고** 계획만."""


class AliasAttachObjectOut(BaseModel):
    id: uuid.UUID
    type_slug: str
    type_label: str
    label: str
    key: str | None


class AliasAttachPlanOut(BaseModel):
    applied: bool
    candidate: AliasCandidateOut
    object: AliasAttachObjectOut
    value: str
    aliases_before: list[str]
    aliases_after: list[str]
    warnings: list[str]
    blocking: list[str]
    """이것이 있으면 붙이지 않는다 — 사람이 먼저 할 일."""
    closed: int = 0
    """함께 닫은 줄 — 같은 말을 통합 검색 · 인터페이스에서 못 찾은 것."""


class AliasCandidateDecision(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["ignore", "restore"] = "ignore"


class AliasCandidateDecisionOut(BaseModel):
    done: int
    refused: list[str]


# --- 파생 · 계보(ADR 0041) -------------------------------------------------------


class LineageEndOut(BaseModel):
    """계보 줄의 한 끝 — 못 보는 객체는 가린다(id 없음 · 「(볼 수 없는 객체)」)."""

    id: uuid.UUID | None
    label: str
    key: str | None = None
    type_slug: str = ""
    type_label: str = ""
    state: str = "fresh"
    """그 객체의 낡음 — `fresh` · `direct`(바로 낡음) · `upstream`(위에서 낡음)."""
    hidden: bool = False


class LineageLineOut(BaseModel):
    """계보 선 하나 — **원천 → 파생물**로 돌려 세운 것(관계 종류의 방향과 상관없이)."""

    relation_id: uuid.UUID
    relation: str
    relation_label: str
    """파생물 쪽에서 읽는 말이 아니라 관계 종류의 이름 그대로."""
    depth: int
    """시작 객체에서 몇 걸음(1 이 바로 붙은 선)."""
    source: LineageEndOut
    derived: LineageEndOut
    revision_key: str = ""
    """원천 타입의 개정 칸 — 비었으면 바뀐 때로 판정한 선이다."""
    pinned_revision: str | None = None
    """고정한 개정(맺을 때 · 다시 고정할 때의 원천 개정 값)."""
    pinned_at: datetime | None = None
    """고정한 때(그 순간 원천의 바뀐 때)."""
    revision: str | None = None
    """원천의 지금 개정 값."""
    source_updated_at: datetime | None = None
    stale: bool = False
    """이 선이 바로 낡았나 — 원천이 고정 뒤에 바뀌었다."""
    reason: str = ""
    """낡았으면 그 까닭 — 「메시 M-12 의 개정 Rev.B → Rev.C」."""


class LineageImpactOut(BaseModel):
    derived: int
    """이것으로 만든 것(아래 사슬, 지우지 않은 것 — 깊이 20 안)."""
    stale: int
    """그중 낡은 것(바로 · 위에서)."""


class LineageOut(BaseModel):
    """객체 하나의 계보 — 위(원천 사슬) · 아래(파생물 사슬), 줄마다 낡음과 까닭."""

    object_id: uuid.UUID
    type_slug: str
    label: str
    state: str
    """이 객체의 낡음 — `fresh` · `direct` · `upstream`."""
    reasons: list[str]
    """낡았으면 까닭들 — 바로(선마다) · 위에서(낡은 원천마다)."""
    revision_key: str = ""
    """이 타입의 개정 칸."""
    revision: str | None = None
    """이 객체의 지금 개정 값."""
    up: list[LineageLineOut]
    """원천 사슬 — 얕은 것부터."""
    up_total: int
    down: list[LineageLineOut]
    """파생물 사슬 — 얕은 것부터."""
    down_total: int
    truncated: bool = False
    """위 · 아래 중 하나라도 줄 상한(500)에서 잘렸다 — 전체 수는 `up_total` · `down_total`."""
    impact: LineageImpactOut
    """이것으로 만든 것 n개(낡음 m개)."""
    can_repin: bool = False
    """이 사람이 이 객체의 원천 선을 다시 고정할 수 있나(표시일 뿐 — 서버가 다시 본다)."""
    kinds: list[str] = Field(default_factory=list)
    """이 설치의 계보 관계 종류(slug) — 비었으면 계보가 없는 설치다."""
    note: str = ""
    """빈 결과의 까닭 — 「계보 관계 종류가 없습니다」 처럼."""


class LineageRepinRequest(BaseModel):
    """다시 고정 — 원천 선(`relation_ids`, 비우면 전부)의 고정을 지금 값으로."""

    relation_ids: list[uuid.UUID] | None = None
    basis: Literal["checked", "rebuilt"] = "checked"
    """`checked`(영향 없음 확인) · `rebuilt`(다시 만들었음) — 감사 기록의 까닭이 된다."""
    note: str = Field(default="", max_length=500)


class LineagePinOut(BaseModel):
    revision: str | None = None
    at: datetime | None = None


class LineageRepinnedOut(BaseModel):
    relation_id: uuid.UUID
    relation: str
    source_id: uuid.UUID
    source_label: str
    before: LineagePinOut
    after: LineagePinOut


class LineageRepinOut(BaseModel):
    changed: list[LineageRepinnedOut]
    """고정이 바뀐 선 — 이미 지금 값이던 선은 안 든다."""
    unchanged: int
    lineage: LineageOut
    """다시 고정한 뒤의 계보."""
