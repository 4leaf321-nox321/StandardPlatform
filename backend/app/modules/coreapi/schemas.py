"""코어 API 의 모양 — **봉투는 고정, 알맹이는 온톨로지가 정한다.**

바깥 시스템이 코드를 짜는 자리라, 여기서 정한 이름은 그쪽 코드에 박힌다. 그래서 두 층으로
가른다:

    봉투    `as_of` · `next` · `items`, 행의 `key` · `label` · `status` · `updated_at` ·
            `deleted` · `merged_into`. **어느 타입이든 같다.** 받는 쪽의 반복문은 이것만 안다.
    알맹이  `properties` 안. 타입이 정한 칸이라 설치마다 다르고, 온톨로지가 자라면 늘어난다.
            무엇이 있는지는 카탈로그(`/api/core`)가 스스로 설명한다.

**속성을 행에 펼치지 않는 이유**가 여기 있다. 펼치면(`{key, label, density}`) 누가 속성 키를
`label` 이나 `deleted` 로 만드는 날 봉투와 부딪힌다. 한 겹 넣어 두면 온톨로지가 무엇을 하든
봉투는 안전하다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CorePropertyOut(BaseModel):
    """칸 하나의 설명 — 받는 쪽이 **하드코딩하지 않게** 하는 자리."""

    key: str
    label: str
    data_type: str
    """text · text_long · number · date · datetime · bool · enum · url · object_ref."""
    unit: str = ""
    required: bool = False
    multi: bool = False
    """참이면 `properties` 의 그 칸은 **배열**이다."""
    enum_options: list[str] = Field(default_factory=list)
    ref_type_slug: str | None = None
    """`object_ref` 면 가리키는 코어 타입. 값은 그 타입의 **`key`** 로 나간다 — id 로 주면
    받는 쪽에서 아무것도 못 가리킨다."""
    help: str = ""
    previous_keys: list[str] = Field(default_factory=list)
    """이 칸의 **옛 키**(옛 것부터, 지금 키는 제외) — 허브가 키를 바꾼 적이 있으면(ADR 0093 ·
    0108). 받는 쪽은 옛 키로 받던 칸을 이 키로 이어 받는다 — 없으면 새 키가 처음 보는 칸이 되어
    옛 칸의 값이 거기서 멈춘다. 공통 속성(인터페이스의 칸)은 인터페이스에서 바꾼 기록을 따른다.
    감사 기록이 보관 기한으로 지워지면 비어 온다. 판(`revision`)에 든다."""


class CoreRelationEndOut(BaseModel):
    """관계 종류의 끝에 적힌 것 하나 — **타입이거나 인터페이스**(ADR 0006).

    인터페이스는 여러 타입이 따르는 공통 모양이라 객체를 갖지 않는다. 끝에 인터페이스를 적은
    종류의 선은 **그것을 구현한 타입의 객체**를 잇는다 — 그래서 받는 쪽은 「이 끝에 무엇이
    올 수 있나」 를 slug 하나로는 모른다. `types` 가 그것을 말한다."""

    slug: str
    interface: bool = False
    """참이면 `slug` 는 인터페이스다 — 그 끝에는 그것을 구현한 타입 중 **열린 것**만 선다."""
    types: list[str] = Field(default_factory=list)
    """이 끝에 설 수 있는 **열린** 타입 slug. 타입이면 자기 하나다. 선의 `dst_type` 은 늘 이
    가운데 하나다 — 구현했어도 안 열린 타입의 객체를 가리키는 선은 안 나간다(받는 쪽이 못
    찾는 끝점을 쥐게 된다). 인터페이스를 구현한 타입이 새로 열리면 여기에 늘고 판이 바뀐다."""


class CoreRelationKindOut(BaseModel):
    """이 타입에서 출발하는 관계 종류 하나의 **약속** — 양끝에 무엇이 서나."""

    slug: str
    label: str
    src: list[CoreRelationEndOut]
    dst: list[CoreRelationEndOut]
    effectivity: bool = False
    """유효 기간을 받는 종류인가(ADR 0039) — 참이면 선마다 `valid_from` · `valid_to` 가 실린다.
    창구는 오늘 유효한 선만 보낸다."""
    quantity_key: str = ""
    """수량 칸(ADR 0040) — 선의 `properties` 중 「부모 하나에 자식 몇 개」 인 숫자 칸의 키.
    비었으면 없다(그 종류의 선은 모두 1개로 읽는다). 선의 모양은 그대로라 판(`revision`)에 들지
    않는다."""
    lineage_source: str = ""
    """계보 관계인가(ADR 0041) — `src`(출발이 원천) · `dst`(도착이 원천) · 빈 값(계보 아님).
    원천은 만드는 데 쓰인 것이고 다른 끝이 파생물이다(W3C PROV 의 `wasDerivedFrom` 과 같은 뜻 —
    파생물 → 원천). 선의 모양은 그대로라 판(`revision`)에 들지 않는다."""
    previous_slugs: list[str] = Field(default_factory=list)
    """이 종류의 **옛 slug**(옛 것부터, 지금 slug 는 제외) — 허브가 slug 를 바꾼 적이 있으면
    (ADR 0108). 받는 쪽은 옛 slug 로 받던 선을 이 종류로 이어 받는다. 판(`revision`)에 든다."""


class CoreTypeOut(BaseModel):
    slug: str
    label: str
    description: str = ""
    count: int
    """지금 볼 수 있는 건수 — 처음 붙는 쪽이 규모를 가늠하는 자리."""
    updated_at: str | None = None
    """이 타입에서 **가장 최근에 바뀐 때.** 이 값이 그대로면 받아 갈 것이 없다."""
    properties: list[CorePropertyOut]
    endpoint: str
    """이 타입의 행을 가져가는 자리. 주소를 짐작하지 않게 **우리가 적어 준다.**"""
    relations_endpoint: str | None = None
    """이 타입에서 **출발하는 선**을 가져가는 자리 — 열린 관계 종류가 있을 때만."""
    relations: list[str] = Field(default_factory=list)
    """그 창구에 오는 관계 종류의 slug 들. **선의 양끝 객체가 모두 열린 타입인 것만 온다** —
    한쪽이 안 열린 선을 보내면 받는 쪽이 못 찾는 끝점을 쥔다. 끝에 타입을 적은 종류는 적힌
    타입이 모두 열려야 열리고, 끝에 인터페이스를 적은 종류는 구현한 타입 중 열린 것이 있으면
    열린다(선마다 끝 객체의 타입을 본다) — 자세한 것은 `relation_kinds`."""
    relation_kinds: list[CoreRelationKindOut] = Field(default_factory=list)
    """`relations` 를 풀어 쓴 것 — 종류마다 양끝에 적힌 타입 · 인터페이스와 **그 끝에 설 수
    있는 열린 타입**. 끝이 인터페이스인 선을 받는 쪽은 `dst_type` 으로 어느 표에서 찾을지
    가른다(같은 `key` 가 두 구현 타입에 있을 수 있다)."""
    moved_at: str | None = None
    """이 타입의 객체를 **다른 타입으로 옮긴 때**(ADR 0094 — 타입 합치기). 비었으면 옮긴 적이
    없다. 옮기기는 객체 전부를 옮긴다 — 받는 쪽이 이 타입으로 가진 행 가운데 `updated_at` 이
    이 때보다 앞선 것은 이제 `moved_to` 에 있다(그 뒤에 이 타입에 새로 생긴 것만 여기서 온다).
    옮긴 때가 바뀌면(또 옮김) 판(`revision`)도 바뀐다."""
    moved_to: str | None = None
    """옮겨 간 **공개 타입**의 slug — 그 뒤에 또 옮겼으면 마지막에 닿은 곳. 옮긴 객체는 그
    타입의 행으로 온다(바뀐 때가 옮긴 때로 올라 `since` 로도 온다). 받는 쪽은 이 타입의 그
    행을 지우지 말고 비활성으로 두고, 그 행을 가리키던 선 · 참조를 `moved_to` 의 같은
    `key` 로 옮긴다. `moved_at` 이 있는데 이 칸이 비었으면 **공개하지 않은 타입으로 옮겨**
    이 창구로는 더 받을 수 없다 — 그 행들은 사라진 것(`hidden`)처럼 다룬다."""
    previous_slugs: list[str] = Field(default_factory=list)
    """이 타입의 **옛 slug**(옛 것부터, 지금 slug 는 제외) — 허브가 slug 를 바꾼 적이 있으면
    (ADR 0093 · 0108). 받는 쪽은 옛 slug 로 받던 것을 이 타입으로 이어 받는다 — 없으면 옛
    slug 는 「공개 해제」 로, 새 slug 는 처음 보는 타입으로 읽혀 같은 객체를 처음부터 다시
    받는다. 같은 slug 를 다른 타입이 다시 쓸 수 있으니(ADR 0093 §4) 옛 slug 가 지금
    카탈로그에 없을 때만 따라간다. 감사 기록이 보관 기한으로 지워지면 비어 온다. 판
    (`revision`)에 든다."""


class CoreCatalogOut(BaseModel):
    """**무엇이 열려 있나.** 처음 붙는 쪽은 이것 하나만 읽으면 된다."""

    system: str
    """이 설치의 이름(`app_slug`) — 받는 쪽이 어디서 온 것인지 적어 두게."""
    revision: str
    """열린 정의의 판. **구조가 바뀌면 이 값이 바뀐다** — 받는 쪽이 「칸이 달라졌네」 를
    코드로 알아챌 수 있다."""
    as_of: str
    types: list[CoreTypeOut]
    shapes: list[str] = Field(default_factory=lambda: ["core", "sp"])
    """이 창구가 주는 모양 — `core`(기본, 바깥 시스템) · `sp`(형제 SP 가 기준정보를 온전히 받는
    모양, ADR 0055). 0.4.77 까지의 설치는 이 칸이 없다 — `sp` 를 청해도 기본 모양이 온다."""
    kit_version: str = ""
    """이 설치가 나눠 주는 연동 키트의 판(`sp_core_pull.KIT_VERSION`, 날짜) — 받는 쪽 키트가
    자기 판보다 새것이면 「새 패키지를 받아 UPGRADE.md 의 그 판 절대로」 를 알린다(ADR 0113).
    정의 판 (`revision`)에는 안 든다. 0.4.113 까지의 설치는 이 칸이 없다."""


class CoreGroupOut(BaseModel):
    slug: str
    label: str
    parent_slug: str | None = None


class CorePreviousNamesOut(BaseModel):
    """정의 창구에 싣는 **옛 이름**(ADR 0108) — 지금 이름 → 옛 이름들(옛 것부터, 지금 이름은
    제외). 바뀐 적 없는 것은 싣지 않는다.

    정의(`ontology`)는 가져오기와 같은 모양이라 칸을 더하지 않는다 — 0.4.96 까지의 받는 쪽은
    모르는 칸을 거절한다(`bundles/export._shared`). 그래서 옆에 따로 싣는다."""

    types: dict[str, list[str]] = Field(default_factory=dict)
    interfaces: dict[str, list[str]] = Field(default_factory=dict)
    relation_types: dict[str, list[str]] = Field(default_factory=dict)
    properties: dict[str, list[str]] = Field(default_factory=dict)
    """`<타입 · 인터페이스 slug>.<지금 키>` → 옛 키들."""


class CoreDefinitionsOut(BaseModel):
    """**공개 타입의 정의** — 형제 SP 의 코어 구독이 제 정의를 맞추는 데 쓴다(ADR 0085).

    정의 묶음(「정의만」)과 같은 모양이다(`bundles/export.definitions_of`). 묶음 내보내기는
    시스템 관리자 토큰만 받지만 이것은 `core:read` 로 읽는다 — 공개 타입의 칸은 카탈로그가 이미
    말하고, 여기는 그 정의를 받는 쪽이 그대로 세울 만큼 더 싣는다(고를 값 · 화면 모양 · 관계
    종류 · 인터페이스). 객체는 싣지 않는다."""

    system: str
    mark: str
    """정의의 지문 — **표시 문구까지** 같으면 같은 값. 카탈로그의 `revision` 은 구조만 보므로
    이름 · 설명을 바꿔도 그대로다. 받는 쪽은 이것을 `known` 으로 돌려보내 같으면 본문 없이
    받는다."""
    changed: bool
    """`known` 이 지금 지문과 다르면(또는 안 보냈으면) 참 — 거짓이면 `ontology` 가 비어
    온다."""
    ontology: dict[str, Any] | None = None
    """가져오기(`POST /api/ontology/import` · 묶음의 `ontology`)와 같은 모양."""
    added: dict[str, str] = Field(default_factory=dict)
    """타입 속성마다 **이 설치에서 생긴 때**(`<타입>.<키>` → 시각) — 받는 쪽이 새로 잇는 칸을
    처음부터 다시 받아야 하는지 가른다(이미 받은 행에도 그 칸의 값이 있을 수 있는가)."""
    outside: list[str] = Field(default_factory=list)
    """공개 타입 밖을 가리키는 참조 칸(`<타입>.<키> → <대상>`) — 그 값은 코어로 나가지 않는다
    (`withheld_references`). 받는 쪽은 제게 그 대상이 없으면 그 칸을 빼고 세운다."""
    groups: list[CoreGroupOut] = Field(default_factory=list)
    """이 설치의 사이드바 묶음 중 공개 타입이 든 것(상위 묶음까지) — 구독의 범위를 고르는
    자리."""
    previous: CorePreviousNamesOut = Field(default_factory=CorePreviousNamesOut)
    """실린 타입 · 인터페이스 · 관계 종류 · 속성의 옛 이름 — 받는 쪽이 옛 이름으로 받아 둔
    정의를 새 이름의 것으로 이어 맞춘다(새로 더하지 않는다). `changed` 가 거짓이면 비어
    온다."""


class CoreConsumerOut(BaseModel):
    """이 창구를 쓰는 자격 하나 — **누가 무엇을 가져가는지 사람이 볼 자리.**

    바깥에 연 이름은 남의 코드에 박힌다. 그것을 지우거나 바꾸려 할 때 「누가 쓰는가」 가
    화면에 없으면, 사람은 아무도 안 쓴다고 여기고 누른다.
    """

    id: uuid.UUID
    """토큰의 id — 관리자가 이 화면에서 폐기할 때 쓴다
    (`POST /api/accounts/{owner_id}/tokens/{id}/revoke`)."""
    name: str
    """토큰 이름 — 발급할 때 적은 용도(「MatNexus 야간 동기화」)."""
    owner: str
    """토큰이 붙은 계정."""
    owner_id: uuid.UUID
    last_used_at: datetime | None = None
    """**한 번도 안 쓴 토큰은 여기가 비어 있다** — 아직 안 붙은 연동이라는 뜻이다."""
    expires_at: datetime | None = None
    """없으면 만료가 없다 — 연동이 끝난 뒤에도 살아 있는 자격이 가장 오래 남는 구멍이다."""
    narrow: bool = False
    """`core:read` 만 가진 좁은 자격인가. 거짓이면 `read` 라 **코어 밖도 읽는다.**"""
    created_at: datetime


class CoreAliasOut(BaseModel):
    """사람이 붙인 별칭 하나 — 어디서 왔나 · 사람이 봤나까지(`shape=sp`)."""

    value: str
    source: str = ""
    note: str = ""
    verified: bool = False
    """참이면 사람이 확인한 별칭이다 — 빠지면 허브에서 확인한 것이 쌍둥이에는 영영 검수 대기로
    남는다(묶음에서 겪었다)."""


class CoreRowExtraOut(BaseModel):
    """**형제 SP 가 기준정보를 온전히 받는 칸**(`shape=sp`, ADR 0055) — 묶음의 행과 같은 것.

    기본 모양에 안 싣는 이유: 바깥 시스템에는 쓸모가 적고, 그쪽 코드에 박힌 봉투를 늘리지
    않는다. 빈 값도 싣는다(`None`) — 받는 쪽은 거울이라 비운 것을 비운다."""

    description: str | None = None
    valid_from_year: int | None = None
    valid_to_year: int | None = None
    aliases: list[CoreAliasOut] = Field(default_factory=list)


class CoreRowOut(BaseModel):
    """행 하나 — **봉투는 고정.** `extra` 는 `shape=sp` 일 때만 찬다."""

    key: str
    """이 시스템에서 이 객체를 가리키는 값. **받는 쪽은 이것을 저장해 둔다** — 그래야 다음
    동기화가 「고침」 이 되지 「새로 만들기」 가 안 된다. 식별자가 없는 객체는 이름이 온다."""
    label: str
    status: str = "active"
    """active · deprecated. **지운 것이 아니라 그만 쓰는 것**은 이 값으로 온다."""
    updated_at: str
    deleted: bool = False
    """참이면 이 시스템에서 사라졌다 — 받는 쪽은 자기 것을 비활성으로 둔다."""
    hidden: bool = False
    """참이면 지운 것이 아니라 **이 자격으로는 더 이상 안 보인다**(소유 부서가 보는 범위
    밖으로 옮겨 갔다). `deleted` 도 참이다 — 받는 쪽은 사라진 것처럼 다룬다. 이름 · 칸은 싣지
    않는다(식별자만)."""
    merged_into: str | None = None
    """다른 것에 합쳐져서 사라졌으면 이긴 쪽의 `key`. **받는 쪽이 제 참조를 옮길 수 있다.**"""
    renamed_from: str | None = None
    """식별자가 바뀌었으면 **가장 마지막 옛 식별자**. 받는 쪽은 이 값으로 제가 가진 행을
    찾아 키를 옮긴다 — 없으면 새 식별자가 처음 보는 것이라 같은 것이 둘이 된다."""
    previous_keys: list[str] = Field(default_factory=list)
    """옛 식별자 **전부**(오래된 것부터). 받는 쪽이 오래 잠들어 있었으면 가진 것이 마지막
    것이 아니다 — 두 번 바뀌었으면(A→B→C) 이 목록으로만 A 를 따라갈 수 있다."""
    properties: dict[str, Any] = Field(default_factory=dict)
    """타입이 정한 칸. 참조는 상대의 `key`, 여러 값은 배열, 날짜는 `YYYY-MM-DD`,
    일시는 `...Z`. **빈 값은 키를 뺀다.**"""
    extra: CoreRowExtraOut | None = None
    """`shape=sp` 일 때만 — 설명 · 유효 연도 · 별칭의 출처와 확인 표시. 사라진 행에는 없다."""


class CorePageOut(BaseModel):
    """한 쪽 — `next` 가 빌 때까지 부른다."""

    type_slug: str
    as_of: str | None = None
    """**다음 호출에 이 값을 `since` 로 그대로 넣는다.** 받는 쪽 시계를 쓰면 시계가 몇 초만
    달라도 그 사이 행이 샌다.

    **쪽이 남아 있으면(`next` 가 있으면) `null` 이다** — 끝까지 받은 뒤에만 시계를 옮긴다.
    안 그러면 중간에서 멈춘 쪽이 남은 쪽을 영영 안 받는다. 쪽을 넘겨 받았으면 **첫 쪽을 부른
    때의 시계**다 — 쪽을 넘기는 사이에 커밋된 긴 적재를 다음 주기에 받게."""
    since: str | None = None
    next: str | None = None
    """다음 쪽의 커서 — **그대로 돌려준다**(모양은 약속이 아니다). 없으면 끝이다."""
    items: list[CoreRowOut]
    moved_at: str | None = None
    """카탈로그의 같은 칸 — 이 타입의 객체를 다른 타입으로 옮긴 때. 옮긴 타입은 빈 쪽을 주므로,
    그것을 「바뀐 것 없음」 · 「공개 측 장애」 로 읽지 않게 쪽마다 싣는다."""
    moved_to: str | None = None
    """카탈로그의 같은 칸 — 옮겨 간 공개 타입(비었으면 공개하지 않은 타입으로 옮겼다)."""


class CorePeriodOut(BaseModel):
    """같은 두 객체 사이 선의 **기간 하나**(`shape=sp`) — 지난 · 앞으로의 선까지."""

    valid_from: str | None = None
    valid_to: str | None = None
    evidence_note: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    """그 선에 붙은 값 — 참조 칸은 상대의 `key`."""
    pinned_revision: str | None = None
    """계보 선의 고정(ADR 0041) — 받는 쪽은 새로 박지 않고 이 기준을 쓴다."""
    pinned_at: str | None = None
    pinned_stale: bool = False
    """바뀐 때로 판정하는 고정은 시각이 이 설치의 시계라, 판정을 함께 싣는다."""


class CoreRelationOut(BaseModel):
    """선 하나 — **끝점은 `key` 로.** 받는 쪽의 uuid 는 우리 것과 다르다."""

    src: str
    relation: str
    """관계 종류의 slug."""
    dst: str
    dst_type: str
    """도착점의 타입 slug — 받는 쪽이 어느 표에서 찾을지 안다. 끝이 인터페이스인 종류면
    선마다 다르다(구현한 타입 중 열린 것). **`key` 는 타입 안에서만 하나**라, 받는 쪽은 선을
    `(src, relation, dst, dst_type)` 으로 가린다."""
    evidence_note: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    """선 자체에 붙은 값(근거 건수처럼). **빈 값은 키를 뺀다.**"""
    valid_from: str | None = None
    """유효 기간의 시작일(포함, `YYYY-MM-DD`, ADR 0039) — 유효 기간을 받는 관계 종류의 선만.
    **이 창구는 오늘 유효한 선만 준다** — 같은 `(src, relation, dst, dst_type)` 은 한 줄이다.
    기간은 받는 쪽이 「언제까지인가」 를 알게 싣는다."""
    valid_to: str | None = None
    """유효 기간의 끝날(**제외** — 그날부터 무효). 그날이 지나면 이 창구가 그 선을
    `deleted` 로 알린다(다른 기간의 같은 선이 그날 시작하면 그 선으로 바꿔 준다)."""
    updated_at: str
    deleted: bool = False
    """참이면 **끊긴 선**이다 — 받는 쪽은 자기 쪽에서도 끊는다. 유효 기간이 끝나 오늘 유효하지
    않게 된 선도 이것으로 온다."""
    periods: list[CorePeriodOut] | None = None
    """`shape=sp` 일 때만 — **이 `(src, relation, dst, dst_type)` 쌍의 기간 전부.** 받는 쪽은
    그 쌍을 이 목록대로 맞춘다(없는 기간은 끊고, 있는 것은 넣거나 고친다). 비었으면 그 쌍의
    선이 다 끊겼다(`deleted` 도 참). 그때 위의 `valid_from` · `valid_to` 는 비운다."""


class CoreRelationPageOut(BaseModel):
    """한 쪽 — 객체 쪽과 같은 규칙(`since` · `next` · `as_of`)."""

    type_slug: str
    as_of: str | None = None
    since: str | None = None
    next: str | None = None
    items: list[CoreRelationOut]
    reset: bool = False
    """**처음부터 다시 받아야 한다.** 끊긴 선의 기록(무덤)은 한동안만 들고 있으므로, 그보다
    오래 안 받아 간 쪽에는 「그 사이에 무엇이 끊겼나」 를 말해 줄 수 없다. 그때 빈 쪽을
    주면 받는 쪽은 「바뀐 것 없음」 으로 읽고 **끊긴 선을 영영 들고 있는다.**"""
    reset_reason: str = ""
    """왜 다시 받아야 하나 — 사람이 읽는 한 줄."""


class CorePullOut(BaseModel):
    """누가 언제 무엇을 받아 갔나 — 감사 기록의 `core.pull` 한 줄."""

    at: datetime
    actor: str
    token: str | None = None
    """통로(토큰 이름). 사람이 화면에서 본 것과 기계가 받아 간 것을 가른다."""
    type_slug: str
    rows: int
    since: str = ""


class CoreWithheldRelationOut(BaseModel):
    """공개 타입에 닿지만 **바깥에 안 나가는** 관계 종류 하나 — 왜 빠지나, 무엇을 열면 나가나.

    카탈로그는 나가는 것만 말한다. 타입 하나를 안 열어 관계 종류가 통째로 빠져도 그 사실은
    어디에도 안 적혀, 받는 쪽은 「그런 관계가 없다」 로 읽고 공개한 쪽은 보냈다고 여긴다."""

    slug: str
    label: str
    reason: str
    """`unconstrained` 끝에 타입을 안 적음 · `closed_types` 적힌 타입 중 공개 안 한 것이 있음 ·
    `no_open_implementer` 끝의 인터페이스를 구현한 공개 타입이 없음 · `partial` 나가지만 끝의
    인터페이스를 구현한 타입 일부가 공개 안 돼 그 객체를 잇는 선은 빠짐."""
    missing: list[str] = Field(default_factory=list)
    """공개하면 이 종류가 나가는(`partial` 이면 더 나가는) 타입 slug. `unconstrained` 면 비어
    있다 — 공개가 아니라 관계 종류에 끝 타입을 적어야 한다."""
    missing_labels: list[str] = Field(default_factory=list)
    edges: int = 0
    """공개 타입의 객체에 닿는 선 가운데 지금 안 나가는 수(지운 객체의 선은 빼고)."""


class CoreWithheldReferenceOut(BaseModel):
    """공개 타입의 참조 속성 중 **공개 안 한 타입을 가리키는 것** — 값(상대 식별자)은 나가지만
    받는 쪽이 그 상대를 받아 올 길이 없다."""

    type_slug: str
    type_label: str
    key: str
    label: str
    ref_type_slug: str
    ref_type_label: str
    missing: list[str] = Field(default_factory=list)
    """공개하면 받아 올 수 있게 되는 타입 slug — 대상이 인터페이스면 그 구현 타입 중 공개 안 한
    것."""


class CoreStatusOut(BaseModel):
    """**무엇이 열려 있고, 누가 읽을 수 있고, 누가 받아 갔나** — 한 화면.

    셋이 흩어져 있으면(타입 목록 · 토큰 목록 · 감사 기록) 「지금 바깥에 뭐가 나가고 있지」 를
    아무도 한눈에 답할 수 없고, 그러면 열어 둔 것을 잊는다.
    """

    types: list[CoreTypeOut]
    consumers: list[CoreConsumerOut]
    recent: list[CorePullOut]
    base: str
    """이 설치의 코어 창구 주소 — 상대에게 그대로 건넨다."""
    watermark_lag_seconds: int = 0
    """**받아 가는 쪽이 지금 어디까지 볼 수 있나** — 지금과 `as_of` 의 차이(초).

    `as_of` 는 도는 적재보다 앞서지 않는다(그래야 그 적재분을 안 잃는다). 그래서 긴 백필
    동안 이 값이 커지고, 백필이 끝나면 0 으로 돌아온다. **줄지 않고 계속 커지면** 열어 두고
    잊은 세션이 있다는 뜻이다 — 그때는 받아 가는 쪽이 새 값을 못 본다."""
    withheld_relations: list[CoreWithheldRelationOut] = Field(default_factory=list)
    """공개 타입에 닿지만 안 나가는 관계 종류 — 이유와 공개하면 나가는 타입."""
    withheld_references: list[CoreWithheldReferenceOut] = Field(default_factory=list)
    """공개 타입의 참조 속성 중 공개 안 한 타입을 가리키는 것."""
