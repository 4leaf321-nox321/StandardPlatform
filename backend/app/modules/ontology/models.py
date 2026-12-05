"""온톨로지 메타모델 — **도메인을 코드가 아니라 데이터로 정의한다.**

    그룹을 정의하면      -> 사이드바에 묶음이 생기고
    타입을 정의하면      -> 그 묶음 안에 목록·프로필 화면이 생기고
    속성을 정의하면      -> 그 화면의 폼이 생긴다

배경과 결정은 [ADR 0005](../../../../docs/adr/0005-온톨로지-메타모델.md), 절차는
[설계 문서](../../../../docs/온톨로지-메타모델-설계.md) 가 정본이다.

## 여기 있는 셋

    NavGroup      표시 — 사이드바 묶음
    ObjectType    의미 — 객체의 종류(= 축)
    PropertyDef   속성 정의 — 타입에도 붙고 **관계 종류에도** 붙는다

**표시와 의미를 나눈 이유**: 한 표로 두면 「이 타입을 두 그룹에」 「그룹을 부서마다
다르게」 가 반드시 오고, 그때는 데이터가 이미 쌓여 있다.

## 타입은 전역이다

`owner_workspace_id` 를 두지 않는다. 타입까지 부서별로 열면 같은 개념이 부서마다
갈리고, **연결하려고 만든 것이 칸막이가 된다.** 객체만 부서가 소유한다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

#: 사이드바 항목이 누구에게 보이는가. **표시일 뿐 권한이 아니다** — 권한은 서버가
#: 판정한다. 사이드바를 고쳐 우회할 수 있으면 그건 애초에 보안이 아니다.
NAV_AUDIENCES = ("everyone", "manager", "system_admin")

#: 타입의 **객체 분류.**
#:
#:   reference  어휘/enum. 속성 거의 없음, picker 선택용 (불량 종류·개발 단계)
#:   record     속성을 가진 객체 객체 (부품·과제·공급사)
#:   system     이미 있는 1급 표의 **투영** (부서·계정·공지)
#:
#: **system 이 핵심이다.** 부서를 온톨로지에 넣겠다고 `objects` 에 행을 복제하면
#: 두 벌이 되고 **반드시 갈린다** — 한쪽에서 이름을 바꾸면 다른 쪽은 옛 이름으로
#: 남고, 그 어긋남은 아무 데도 안 뜬다. 행을 만들지 않고 원 표에서 라벨을 읽는다.
KIND_CLASSES = ("reference", "record", "system")

#: 값을 누가 더할 수 있는가.
#:   open    picker 에서 즉석 추가 — 어휘 축이 자라는 자연스러운 길
#:   closed  관리자가 등록한 값만. 정형 마스터(부품번호·BOM)를 잠근다
ENTRY_POLICIES = ("open", "closed")

#: 객체 식별자(`key`) 정책. 사람이 정하는 값(부품번호·과제코드)이다.
#:   none      쓰지 않는다. label 만으로 산다 (어휘 축)
#:   optional  있으면 유니크, 없어도 된다
#:   required  반드시 있고 유니크
KEY_POLICIES = ("none", "optional", "required")

#: `key` 의 유니크 범위.
#:
#: **외부 시스템과 맞물리는 축은 global 이어야 한다.** 부서마다 같은 부품번호가
#: 다른 것을 가리키면, 그 데이터로는 아무 질문에도 답할 수 없다.
KEY_SCOPES = ("global", "workspace")

#: 축의 **시간 차원** 정책. 연도 필터(`year=Y`)가 걸렸을 때 무엇이 보이는가.
#:
#:   evergreen  연도 무관, 항상 보인다. 필터를 무시한다 (기본값)
#:   lifecycle  valid_from_year ~ valid_to_year 에 Y 가 들면. NULL 끝 = 진행 중
#:   yearly     object_years 에 Y 가 배정돼 있으면 (불연속 가능)
#:   derived    **도메인이 답한다** — extensions.register_temporal_source
#:
#: **칼럼만 잡고 미루지 않는다.** 미루면 나중에 모든 타입을 건드리게 되고, 그때는
#: 데이터가 이미 쌓여 있다.
TEMPORAL_KINDS = ("evergreen", "lifecycle", "yearly", "derived")

#: 타입의 **쓰임새** — 축인가 기록인가(ADR 0011).
#:
#:   axis  가리켜지는 쪽 — 개발모델 · 과제 · 부서. 사람이 이름으로 찾고 그래프의 마디가 된다
#:   log   가리키는 쪽 — 시장 서비스 건 · 시험 결과. 수십만 ~ 수백만 건이 쌓인다
#:
#: 저장 · 권한 · 값은 똑같다(둘 다 `objects` 의 행이다). 다른 것은 **기본 동작**뿐이다 — 기록은
#: 통합 검색에서 건수로, 축의 상세 · 그래프에서는 「가리키는 기록」 건수로 서고, 참조 후보로
#: 제안되지 않는다. 크기로 자동으로 가르지 않는다: 문턱을 넘는 순간 화면이 말없이 바뀌고,
#: 시험 결과 300건도 기록이다.
USAGES = ("axis", "log")

#: 속성의 값 종류 열.
#:
#: `file` 은 첨부 모듈을 재사용한다(`attachments.owner_field`). JSONB 에 첨부 id 를
#: 넣지 않는 이유는, 첨부를 지우면 **유령 id 가 남고 그것은 깨진 링크로만**
#: 드러나기 때문이다. 이미지도 `file` 이다 — 칸의 `accept` 가 「이미지만」 을 정하고,
#: 화면은 서버가 이미지로 읽은 첨부를 미리보기로 띄운다(ADR 0012).
#:
#: `text_long` 과 `text` 를 가르는 이유는 **위젯이 다르기 때문**이다 — 여러 줄
#: 글을 한 줄 칸에 넣으면 사람은 자기가 쓴 것을 못 본다. `url` 은 링크로 뜬다.
#: `datetime` 은 날짜만으로 시각을 못 담는 자리(측정·기록 시각)에 쓴다.
#:
#: `document` 는 **마크다운 문서**(백서 · 위키 페이지, ADR 0053) — 본문은 `properties` 가
#: 아니라 따로 된 표(`object_documents`)에 판과 함께 담는다. 수만 자를 한 칸(JSONB)에 두면
#: 목록을 열 때마다 그것을 함께 읽고, 수정 이력에도 통째로 쌓인다.
DATA_TYPES = (
    "text",
    "text_long",
    "number",
    "date",
    "datetime",
    "bool",
    "enum",
    "url",
    "object_ref",
    "file",
    "document",
)

#: **값이 `properties` 에 없는 종류** — 파일은 첨부 표, 문서는 문서 표에 산다. 이 둘은 값으로
#: 거르거나 세거나 표 파일로 주고받지 못하고(목록 · 조건 · 지표 · 일괄 입력 · 동기화 · 코어),
#: 필수 검사도 객체를 만들 때 하지 않는다(값이 나중에 따로 들어온다).
DETACHED_KINDS = frozenset({"file", "document"})

#: `file` 칸이 받는 것(`PropertyDef.accept`). 비우면 무엇이든 — 지금은 「이미지만」 하나다.
ACCEPTS = ("image",)

#: 속성 정의가 무엇에 붙는가. **타입의 폼과 관계의 폼이 같은 컴포넌트여야 한다** —
#: 두 벌로 만들면 위젯이 갈리고, 갈린 것은 한쪽만 고쳐진다. 인터페이스의 공통 속성도 같은
#: 표 · 같은 편집기를 쓴다(ADR 0006).
PROPERTY_OWNER_KINDS = ("type", "relation", "interface")

#: slug 는 **바뀌면 안 되는 식별자**다. 관계·URL·MCP 도구 이름이 여기 물린다.
SLUG_MAX = 32
#: 자료 범위 표지(`ObjectType.scope`, ADR 0083)의 길이 — 「국내」 · 「해외」 · 「plm」 같은
#: 짧은 말.
SCOPE_MAX = 40


class NavGroup(Base):
    """사이드바 묶음 — **표시**.

    정적 메뉴(`navigation.ts`)를 대체하지 않는다. 그 아래 합류한다 — 정적 화면의
    정본은 여전히 파일이고, 동적 화면의 정본이 이 표다.
    """

    __tablename__ = "nav_groups"
    __table_args__ = (UniqueConstraint("slug", name="uq_nav_groups_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(SLUG_MAX))
    label: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """lucide 아이콘 이름. 모르는 이름이면 화면이 기본 아이콘으로 떨어진다 —
    **메뉴가 안 뜨는 것보다 낫다.**"""

    audience: Mapped[str] = mapped_column(
        String(20), default="everyone", server_default="everyone"
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("nav_groups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    """상위 묶음 — 사이드바를 **두 단계로** 세운다(「설계 기준정보 › 기계 부품 › 부품」).

    타입이 백 개가 되면 묶음 열 개가 평평하게 늘어서고, 그때 「어디에 속한 것인가」 를
    화면이 말해 주지 못한다. 계층으로 찾는 사람에게는 그 말이 지도다.

    ⚠️ **한 단계만이다.** 부모의 부모는 막는다(`parent_error`): 접힘 상태 · 현재 경로 표시 ·
       들여쓰기가 단계마다 곱해지고, 무엇보다 「이건 어디에 넣지」 가 애매해지기 시작하는
       지점이 3단계다. 타입까지 세면 화면에 보이는 단계는 이미 셋이다.

    이것은 **화면 정리**다. 「개발모델은 제품이다」 같은 뜻의 계층은 인터페이스가 말한다
    (`ObjectType.interface_slugs`, ADR 0006) — 메뉴를 옮겨도 뜻은 안 바뀐다."""
    color: Mapped[str] = mapped_column(String(7), default="", server_default="")
    """이 묶음의 색 — `#rrggbb`. 비우면 **순서대로** 팔레트에서 받는다.

    색은 **타입이 아니라 묶음에 준다.** 타입이 백 개면 색 백 개가 필요한데 사람은 그만큼을
    구별하지 못한다(열둘도 많은 편이다) — 그래서 색은 「어느 영역의 것인가」 만 말하고, 어느
    타입인지는 라벨이 말한다. 그 영역이 바로 묶음이다.

    적어 두면 사내 관례를 고정할 수 있다(「시뮬레이션은 늘 주황」). 상위 묶음이 있으면 그
    색을 물려받고 농도만 달라진다 — 같은 계열로 보여야 한 영역으로 읽힌다."""
    parent: Mapped[NavGroup | None] = relationship(
        remote_side=[id], lazy="joined", foreign_keys=[parent_id]
    )

    @property
    def parent_slug(self) -> str | None:
        """API · 정의 파일이 쓰는 이름 — 사람과 문서는 slug 로 가리킨다."""
        return self.parent.slug if self.parent else None

    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    """지우지 않는다. 이 그룹에 걸린 타입들이 밖에 남아 있다."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ObjectType(Base):
    """객체의 종류(= 축) — **의미**."""

    __tablename__ = "object_types"
    __table_args__ = (UniqueConstraint("slug", name="uq_object_types_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(SLUG_MAX))
    """**바뀌면 안 된다.** URL(`/o/<slug>`)·관계의 허용 타입·MCP 도구 이름이 이
    값에 물린다. 바꾸면 그 셋이 조용히 어긋난다."""

    label: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(40), default="", server_default="")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    nav_group_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("nav_groups.id", ondelete="SET NULL"), nullable=True
    )
    """NULL 이면 사이드바에 안 선다. **어휘 축은 대개 그렇다** — 그 자체로 여는
    화면이 아니라 다른 타입의 picker 에서 쓰인다."""

    kind_class: Mapped[str] = mapped_column(
        String(20), default="record", server_default="record"
    )
    system_source: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """`kind_class='system'` 일 때 **어느 원 표를 비추는가** — `workspace` · `user`,
    또는 승격한 전용 표가 `shared/system_sources.py` 에 등록한 키. 행을 복제하지
    않으므로 이 타입에는 `objects` 행이 없다. system 이 아니면 빈 문자열."""
    entry_policy: Mapped[str] = mapped_column(
        String(20), default="open", server_default="open"
    )
    interface_slugs: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    """구현하는 인터페이스 — 「시험장비는 설비이고 교정 대상이다」(ADR 0006). **여럿이다.**

    구현하면 그 인터페이스(와 상위 인터페이스)의 공통 속성을 **같은 키 · 같은 모양**으로 이
    타입이 가진다(`ontology/interfaces.py`). 정렬하고 겹친 것을 빼서 담는다 — 순서만 다른
    목록이 「바뀌었다」 로 읽히면 계획을 아무도 안 읽는다.

    옛 `parent_slug`(상위 타입 하나, RDF 에만 쓰이던 것)를 대신한다 — 계층을 적는 자리가 둘이면
    사람마다 다른 쪽에 적는다."""
    core: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """**바깥 시스템에 여는 타입인가.** 켜면 `/api/core` 로 나간다.

    사이드바 묶음을 공유 경계로 쓰지 않는 이유: 묶음은 화면 정리용이라, 누가 메뉴를
    옮기는 순간 바깥에 열린 범위가 조용히 바뀐다. 공개는 화면 배치와 따로 정한다.

    **켜면 계약이 된다** — 이 타입의 slug 와 속성 key 가 남의 시스템 코드에 박힌다.
    바꾸거나 지울 때 문턱이 서는 이유다.
    """

    managed_by: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """**누가 이 정의와 그 객체를 관리하나** — 빈 값이면 이 설치, `hub` 면 허브. 허브 것은
    묶음 가져오기에 같은 `source` 를 적어서만 바뀐다(`ontology/managed.py`). 가져오기가
    채우고 사람이 고치지 않는다 — 그래서 정의 가져오기의 칸이 아니다."""
    key_policy: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    key_scope: Mapped[str] = mapped_column(
        String(20), default="global", server_default="global"
    )
    temporal_kind: Mapped[str] = mapped_column(
        String(20), default="evergreen", server_default="evergreen"
    )
    usage: Mapped[str] = mapped_column(String(16), default="axis", server_default="axis")
    """축(`axis`)인가 기록(`log`)인가 — `USAGES`. 표에서 만든 타입은 기본이 기록이다."""

    revision_key: Mapped[str] = mapped_column(String(48), default="", server_default="")
    """**개정 칸**(ADR 0041) — 이 타입의 판(「Rev.C」 · 「3」)을 적는 속성 하나의 키(글자 ·
    고르기 · 숫자, 값 하나). 비우면 개정 칸 없음.

    계보 관계(`RelationType.lineage_source`)로 이 타입의 객체에서 무엇을 만들면, 선을 맺는 순간
    이 칸의 값을 선에 박는다(`object_relations.pinned_revision`). 뒤에 이 값이 바뀌면 그
    파생물이 「낡음」 이다 — 이름 · 설명 · 다른 칸을 고친 것으로는 안 낡는다. **없으면 객체의
    바뀐 때(`updated_at`)로 대신 판정한다** — 무엇을 고쳐도(별칭 하나를 더해도) 낡음이 되는
    잡음이 있다. 검사는 `ontology/revision.py` 한 곳이다."""

    scope: Mapped[str] = mapped_column(String(SCOPE_MAX), default="", server_default="")
    """**자료 범위 표지**(ADR 0083) — 이 타입의 기록이 어느 범위의 자료인가(설치가 정하는 말 —
    예: 「국내」 · 「해외」 · 「plm」). 비우면 미지정. 목록 · 통계 · 지표 · 분석의 응답이 관련
    타입들의 이 값을 모아 `scope` 로 싣고, 여럿이 섞이면 `mixed` 다(`ontology/datascope.py`) —
    국내 판매로 해외 인입을 나눈 비율을 AI 가 국내 자료로 옮기지 않게. 값을 채우는 일은 데이터
    작업이다(정해진 목록이 없다)."""

    list_view: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """목록 화면의 모양 — 열·정렬·검색·필터.

    **없으면 모든 목록이 똑같아지고, 똑같으면 아무도 안 쓴다.** 부품 목록과 과제
    목록은 보여야 할 열이 다르다. 비어 있으면 화면이 기본형(key·label·수정시각)
    으로 떨어진다 — 빈 화면이 되지는 않는다.
    """

    form_view: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """만들기·고치기 폼의 모양 — 섹션·순서·열 수·접힘.

    **동작은 3단계지만 칸은 지금 둔다.** 속성이 40개인 타입에서 폼이 일렬로 서면
    사람은 그 폼을 안 채운다. 비어 있으면 화면이 속성 순서대로 그린다."""

    detail_view: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    """객체 상세의 배치. **폼과 같은 `section` 을 쓴다** — 두 벌로 두면 갈리고,
    갈린 것은 한쪽만 고쳐진다."""

    title_template: Mapped[str] = mapped_column(String(200), default="", server_default="")
    """이름을 속성에서 조합한다 — `"{model} {size}"`.

    기계가 객체를 대량으로 만들 때 `label` 을 매번 정하는 것보다 **타입이 규칙을
    갖는 편이 낫다.** 비어 있으면 사람이 적은 `label` 을 그대로 쓴다."""

    label_prefix: Mapped[str] = mapped_column(String(80), default="", server_default="")
    """**이름 앞에 붙일 값(앞머리)**(ADR 0088) — 칸 하나(`properties.section_no` · 기본 칸).
    문서의 절이면 절 번호 — 이름(`label`)에 넣지 않고 목록 · 상세 제목 · 참조 링크 · 관계
    목록 · 검색 · 검토함 · 트리에서 「3.2 측정 방법」 으로 보인다(응답의 `display_label`).
    저장된 이름 · 이름으로 찾기 · 별칭 · 내보내기 · 코어 API 는 `label` 그대로. 비우면 없음.
    0.4.95 의 `list_view.tree.prefix` 를 넓힌 것이다(옛 자리의 값은 여기로 옮긴다)."""

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ObjectInterface(Base):
    """여러 타입이 따르는 **공통 모양** — 공통 속성의 묶음(ADR 0006).

    **객체를 갖지 않는다.** 타입이 구현하면(`ObjectType.interface_slugs`) 이 인터페이스의 공통
    속성과 **같은 키 · 같은 모양**의 속성을 그 타입이 가진다 — 그래서 타입의 속성을 읽는 곳
    (검증 · 폼 · 일괄 · 코어 · RDF)은 그대로 돌고, 여러 타입을 묻는 곳만 `type_id IN (…)` 으로
    넓힌다. 모양의 정본은 여기다: 공통 속성을 고치면 구현 타입들의 속성도 함께 바뀐다.

    slug 는 타입과 **한 이름 공간**을 쓴다 — 참조 대상 · 관계 끝 · 주소(`/o/<slug>`) · RDF
    클래스가 전부 「slug 하나」 를 받으므로, 겹치면 어느 쪽인지 말할 수 없다.
    """

    __tablename__ = "object_interfaces"
    __table_args__ = (UniqueConstraint("slug", name="uq_object_interfaces_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(SLUG_MAX))
    """**바뀌면 안 된다.** 구현한 타입 · 참조 대상 · 관계 끝이 이 값을 문자열로 들고 있다."""

    label: Mapped[str] = mapped_column(String(64))
    icon: Mapped[str] = mapped_column(String(40), default="", server_default="")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    extends_slugs: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    """상위 인터페이스 — 그 공통 속성을 이어받는다. 순환은 막는다(자기 자신을 이어받으면
    공통 속성을 모으는 셈이 끝나지 않는다). 정렬해서 담는다."""

    list_view: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """인터페이스 목록의 모양 — 열 · 정렬 · 검색 · 거르기. 타입의 `list_view` 와 같은 말이되
    트리 · 롤업은 없고(타입마다 다르다), 「타입」 열이 하나 더 있다."""

    managed_by: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """누가 이 정의를 관리하나 — `ObjectType.managed_by` 와 같다. 허브의 인터페이스는 허브
    묶음으로만 바뀌고, 그때 **이 설치의 구현 타입도 따라 바뀐다**(구현한 쪽이 계약을
    받아들인 것이다)."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    """공통 속성을 고칠 때도 올린다 — RDF 캐시가 이것으로 「바뀌었나」 를 안다(속성 행만
    바뀌면 인터페이스 행은 그대로라 안 올라간다)."""


class PropertyDef(Base):
    """속성 정의 — **폴리모픽**. 타입 · 관계 종류 · 인터페이스에 붙는다.

    `owner_kind='relation'` 은 2단계에서 쓰인다. 칸을 지금 두는 이유는, 나중에
    더하면 **이미 쌓인 정의를 옮겨야** 하기 때문이다.
    """

    __tablename__ = "property_defs"
    __table_args__ = (
        UniqueConstraint("owner_kind", "owner_id", "key", name="uq_property_defs_owner_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_kind: Mapped[str] = mapped_column(String(20), default="type", server_default="type")
    owner_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), index=True)
    """FK 를 걸지 않는다 — 가리키는 표가 셋(object_types · relation_types ·
    object_interfaces)이라 걸 수 없다. 정합은 서비스 레이어가 지킨다."""

    key: Mapped[str] = mapped_column(String(48))
    """`properties` JSONB 의 키. **바뀌면 안 된다** — 바꾸면 이미 저장된 값이
    전부 고아가 되고, 화면은 그 값을 안 보여 줄 뿐 아무 말도 안 한다."""

    label: Mapped[str] = mapped_column(String(64))
    data_type: Mapped[str] = mapped_column(String(20))
    unit: Mapped[str] = mapped_column(String(24), default="", server_default="")
    help: Mapped[str] = mapped_column(String(200), default="", server_default="")

    required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    multi: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    enum_options: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    """`data_type='enum'` 일 때의 고를 것들."""

    ref_type_slug: Mapped[str | None] = mapped_column(String(SLUG_MAX), nullable=True)
    """`data_type='object_ref'` 일 때 가리키는 타입. NULL 이면 아무 타입이나. 인터페이스를
    가리키는 것은 아직 막는다(ADR 0006 — 저장할 때 대상 타입을 확인하는 길이 먼저다)."""

    inverse_label: Mapped[str] = mapped_column(String(64), default="", server_default="")
    """`object_ref` 의 **역방향 이름** — 「과제」 칸을 과제 쪽에서 읽으면 「개발모델」. 참조
    칸은 칸에 저장한 많대일 관계라, 관계 종류의 `inverse_label` 과 같은 자리다
    (`objects/refedges.py`). 비어 있으면 화면이 「<타입 이름>」 으로 대신 말한다."""

    min_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    """`number` 의 아래·위 끝. **없으면 두께가 -5mm 여도 통과한다** — 그 값은
    나중에 집계에 섞여 들어가 어디서 온 것인지 아무도 못 찾는다."""

    decimals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """소수 자릿수. 넘으면 거절한다 — **반올림해서 저장하지 않는다.** 조용히
    바꾸면 사람이 넣은 값과 저장된 값이 달라지고, 그 차이는 아무 데도 안 뜬다."""

    pattern: Mapped[str | None] = mapped_column(String(200), nullable=True)
    """`text` 계열의 정규식. 사번·도번처럼 **모양이 정해진 값**에 쓴다."""

    accept: Mapped[str | None] = mapped_column(String(16), nullable=True)
    """`file` 칸이 받는 것 — `image` 면 서버가 이미지로 읽은 것만(ADR 0012). 비우면 무엇이든.

    「사진」 칸에 엑셀이 붙으면 갤러리에 파일 아이콘이 섞이고, 사람은 사진이 깨졌다고 읽는다.
    판정은 브라우저의 말이 아니라 서버가 열어 본 결과다(`shared/images`)."""

    default_value: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    """안 채웠을 때 들어가는 값. **기계가 대량으로 만들 때** 특히 쓸모 있다."""

    unique: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """이 값이 유일해야 하는가. 범위는 타입의 `key_scope` 를 따른다 —
    **두 벌의 규칙을 만들지 않는다.**

    DB 유니크로 못 거는 이유는 `key` 와 같다: 범위가 타입마다 다르고, 값이 JSONB
    안에 있다. 그래서 서비스 레이어가 지킨다."""

    section: Mapped[str] = mapped_column(String(48), default="", server_default="")
    """속성 묶음의 이름 — 「치수」·「재질」·「이력」. 폼과 상세가 **함께 쓴다.**

    **동작은 3단계지만 칸은 지금 둔다.** 나중에 넣으면 이미 정의된 속성 전부를
    다시 분류해야 하고, 그 일은 아무도 정확히 못 한다."""

    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


#: 관계의 **개수 제약.** 한쪽 끝에 몇 개가 붙을 수 있는가.
#:
#:   one_to_one    둘 다 하나씩
#:   one_to_many   출발 하나 -> 도착 여럿
#:   many_to_one   출발 여럿 -> 도착 하나 (부품 -> 공급사)
#:   many_to_many  제약 없음
#:
#: **없으면 「한 부품의 공급사는 하나」 를 표현할 방법이 없고**, 데이터가 조용히
#: 여러 개를 갖는다. 나중에 넣으면 이미 어긴 데이터가 쌓여 있어 **켤 수가 없다** —
#: 그래서 처음부터 둔다.
CARDINALITIES = ("one_to_one", "one_to_many", "many_to_one", "many_to_many")


class RelationType(Base):
    """관계의 종류 — **엣지의 의미를 데이터로 정의한다.**

    코드에 암묵이면 화면도 MCP 도 그 의미를 알 방법이 없다. ReportArchive 가
    `p55` 에서 뒤늦게 깨달은 자리다: *「관계 타입의 의미가 코드에 암묵 — AI 가
    스키마를 인지하거나 질의를 생성할 근거가 없음」*.
    """

    __tablename__ = "relation_types"
    __table_args__ = (UniqueConstraint("slug", name="uq_relation_types_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(SLUG_MAX))
    """**바뀌면 안 된다.** 이미 맺힌 관계가 이 값을 문자열로 들고 있다."""

    label: Mapped[str] = mapped_column(String(64))
    inverse_label: Mapped[str] = mapped_column(String(64), default="", server_default="")
    """역방향의 말. `part_of` <-> 「포함」. **화면이 양쪽에서 읽히게 하려면 필요하다** —
    없으면 도착 쪽 객체의 「관련 객체」 에 「part_of 의 반대」 라고 적힐 수밖에 없다."""

    description: Mapped[str] = mapped_column(Text, default="", server_default="")

    directed: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    """방향이 있나. 없으면(`false`) 양쪽이 같은 말로 읽힌다(「비슷함」)."""

    transitive: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """**재귀 펼침 대상인가.** 트리와 롤업이 이것으로 갈린다 — `part_of` 는 참이고
    「시험함」 은 거짓이다(시험의 시험은 시험이 아니다)."""

    acyclic: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """순환 금지. 참이면 맺을 때 가드가 붙는다 — **자기 조상을 자식으로 넣는 순간
    트리 렌더가 무한히 돈다.**"""

    cardinality: Mapped[str] = mapped_column(
        String(20), default="many_to_many", server_default="many_to_many"
    )

    effectivity: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    """**유효 기간을 받는가**(ADR 0039). 켜면 이 종류의 선이 `valid_from`(포함) · `valid_to`
    (제외) 날짜를 받고, 같은 두 객체 사이에 기간을 달리한 선이 여럿일 수 있다 — BOM 에서 같은
    부품이 기간을 바꿔 다시 들어온다. 끄면 예전 그대로 같은 선은 하나다.

    선마다 이 값의 사본(`object_relations.effectivity`)을 DB 트리거가 맞춘다 — 두 제약(같은 선
    하나 · 기간 겹침 금지)이 그 사본으로 갈린다(`objects/effectivity.py`)."""

    quantity_key: Mapped[str] = mapped_column(String(48), default="", server_default="")
    """**수량 칸**(ADR 0040) — 이 종류의 **숫자** 관계 속성 하나의 키. 전개(BOM)가 선마다
    「부모 하나에 자식 몇 개」 로 읽고 경로를 따라 곱한다(`objects/explode.py`). 비우면 모든
    선이 1개다.

    저장할 때 그 칸이 이 종류의 숫자 · 단일 값 속성인지 본다(`ontology/quantity.py`). 그 속성을
    숫자 아닌 것으로 바꾸거나 여러 값으로 바꾸는 정의는 거절한다 — 바꾸면 전개가 모든 선을
    「수량 없음」(1개)으로 세고, 그 총수량은 틀린 수인데 아무 데도 안 뜬다."""

    lineage_source: Mapped[str] = mapped_column(String(8), default="", server_default="")
    """**계보 관계인가, 어느 끝이 원천인가**(ADR 0041) — `""`(계보 아님) · `"src"` · `"dst"`.
    원천은 만드는 데 쓰인 것(도면 · 메시)이고 다른 끝이 파생물(메시 · 해석 결과)이다.

    계보 관계의 선은 맺는 순간 원천의 지금 개정 값과 바뀐 때를 박고(`pinned_revision` ·
    `pinned_at` — DB 트리거, `objects/effectivity.py`), 원천이 그 뒤에 바뀌면 파생물이 낡음이
    된다(`objects/lineage.py`). 방향이 있는 종류만 된다 — 방향 없는 선은 어느 끝이 원천인지
    정할 수 없다."""

    src_type_slugs: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    dst_type_slugs: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    """허용 출발/도착 타입. NULL 이면 제약 없음.

    **없으면 「공급사를 시험함」 같은 말이 안 되는 관계가 남고**, 그 뒤로 그
    데이터로는 아무것도 못 믿는다."""

    managed_by: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """누가 이 관계 종류와 그 줄을 관리하나 — `ObjectType.managed_by` 와 같다."""

    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class OntologySnapshot(Base):
    """정의 전체를 한 행에 담아 둔 것 — **되돌릴 자리.**

    **감사 로그는 「누가 뭘 했나」 는 알려 주지만 되돌려 주지는 않는다.** 사람이
    한 칸씩 고칠 때는 그것으로 충분했지만, 기계는 타입 20개·속성 200개를 5초에
    만든다 — 그 실수도 같은 속도로 반영된다.

    적용 **직전**의 스키마를 통째로 남긴다. 되돌리기는 그 스키마를 다시 덮어
    씌우는 일이다. **그 뒤에 새로 만든 것은 안 지운다** — 지우면 그 사이에 쌓인
    객체가 고아가 된다(그 사실은 설명 문구가 말한다).
    """

    __tablename__ = "ontology_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    taken_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        nullable=False,
        index=True,
    )
    """**`clock_timestamp()` 다**(`now()` 가 아니다). 복원은 한 요청에서 스냅샷을 둘 남기고
    (「복원 직전 …」 과 가져오기), `now()` 는 트랜잭션 시작 시각이라 그 둘이 같은 시각이 된다 —
    그러면 「최근 것부터」 목록의 순서가 질의마다 달라진다(실측 2026-09-28)."""
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(120), default="", server_default="")
    """**그때의 이름을 박는다.** 계정이 지워지면 누가 했는지 모르게 되는데, 그건
    되돌릴 자리가 존재하는 이유와 정면으로 어긋난다."""

    reason: Mapped[str] = mapped_column(String(200), default="", server_default="")
    """무엇을 하기 직전인가 — 「가져오기」·「되돌리기」."""

    schema: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """그 시점의 그룹·타입·속성·관계 종류 전부."""


#: 정의 제안의 상태(ADR 0096). 열린 것은 `proposed` 하나 — 나머지는 이력이다.
PROPOSAL_STATUSES = ("proposed", "accepted", "rejected", "withdrawn")


class OntologyProposal(Base):
    """**정의 제안** — 적용 대신 쌓아 두고 시스템 관리자가 검토함에서 적용 · 거절한다
    (ADR 0096).

    바깥 AI 가 문서에서 뽑은 정의를 곧바로 넣으면 확인은 그 대화창의 한 사람뿐이다. 제안은
    보낸 정의(`schema` — 정의 가져오기의 본문)와 **그때의 계획**(`plan`)과 계획의 지문을 함께
    남긴다. 적용은 지금 정의로 다시 센 계획의 지문이 같을 때만 한다 — 그새 정의가 바뀌었으면
    「다시 셈」 으로 새 계획을 보인다. 적용은 정의 가져오기와 같은 길(스냅샷 · 감사)이다.
    """

    __tablename__ = "ontology_proposals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('proposed', 'accepted', 'rejected', 'withdrawn')", name="status"
        ),
        # 검토함 · 홈 「남은 일」 — 열린 것을 오래된 것부터.
        Index(
            "ix_ontology_proposals_open",
            "created_at",
            postgresql_where=text("status = 'proposed'"),
        ),
        Index("ix_ontology_proposals_by", "proposed_by_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    status: Mapped[str] = mapped_column(
        String(16), default="proposed", server_default="proposed"
    )
    schema: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """보낸 정의 — 정의 가져오기(`POST /api/ontology/import`)의 본문 그대로."""
    source: Mapped[str] = mapped_column(String(40), default="", server_default="")
    """원천 잠금의 이름(`managed_by`, ADR 0087) — 가져오기의 `source` 와 같다."""
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    """마지막으로 센 계획 — 정의 가져오기 미리 보기의 응답 모양(바뀌는 것 · 경고 · 오류 ·
    비슷한 정의)."""
    fingerprint: Mapped[str] = mapped_column(String(64), default="", server_default="")
    """`plan` 의 지문 — 적용할 때 다시 센 계획과 견준다."""
    planned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    summary: Mapped[str] = mapped_column(String(300), default="", server_default="")
    """「타입 새로 2 · 속성 새로 12」 — 목록 · 검토함의 한 줄."""
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    """**근거** — 왜 이 정의인가(어느 문서에서 무엇을 보고)."""
    origin_ref: Mapped[str] = mapped_column(String(300), default="", server_default="")
    """근거 문서 · 대화 — 짧은 글(파일 이름 · 주소)."""
    tool: Mapped[str] = mapped_column(String(64), default="", server_default="")
    """MCP 도구 이름(`X-SP-Tool`, ADR 0078) — 사람이 화면에서 냈으면 빈 값."""
    token_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    """토큰으로 냈으면 그 토큰의 이름 — 사람이 낸 것과 기계가 낸 것을 가른다."""
    proposed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("ontology_snapshots.id", ondelete="SET NULL"),
        nullable=True,
    )
    """적용 직전에 남긴 스냅샷 — 되돌릴 자리."""


#: 열람 제한의 종류(ADR 0112) — 타입 전부 · 값이 맞는 객체 · 칸 하나.
VIEW_RESTRICTION_KINDS = ("type", "row", "field")


class ViewRestriction(Base):
    """**열람 제한**(ADR 0112) — 타입 하나에 붙는 규칙. 정한 부서의 구성원과 시스템 관리자만
    본다.

        type   그 타입의 객체 전부                  (인사 평가 → 인사팀)
        row    칸 `key` 의 값이 `values` 인 객체      (보안등급 = 대외비 → 보안팀)
        field  칸 `key` 의 값                       (부품의 단가 → 구매팀)

    **설치의 것이다** — 정의 내보내기 · 가져오기 · 코어 카탈로그 · 키트에 실리지 않는다. 부서는
    설치마다 달라서, 정의에 실으면 허브의 규칙이 쌍둥이의 없는 부서를 가리킨다. 판정은
    `app/shared/viewlimits.py` 한 곳이다.
    """

    __tablename__ = "view_restrictions"
    __table_args__ = (
        CheckConstraint("kind IN ('type', 'row', 'field')", name="kind"),
        # 타입 규칙은 타입마다 하나, 칸 규칙은 (타입, 칸)마다 하나 — 같은 것이 둘이면 어느 쪽의
        # 부서가 맞는지 아무도 모른다. 값 규칙은 같은 칸에 여럿(「대외비 → 보안팀」 · 「극비 →
        # 임원실」).
        Index(
            "uq_view_restrictions_type",
            "type_id",
            unique=True,
            postgresql_where=text("kind = 'type'"),
        ),
        Index(
            "uq_view_restrictions_field",
            "type_id",
            "key",
            unique=True,
            postgresql_where=text("kind = 'field'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("object_types.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(8))
    key: Mapped[str] = mapped_column(String(48), default="", server_default="")
    """값 · 칸 규칙의 속성 키. 타입 규칙이면 빈 값."""
    values: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """값 규칙의 값들 — 글자로 견준다(참/거짓은 `true` · `false`)."""
    workspace_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    """볼 수 있는 부서들(id 글자). FK 를 못 건다 — 부서가 지워지면 그 id 는 아무도 안 맞아 더
    좁아질 뿐이다(화면이 「삭제된 부서」 로 보인다)."""
    note: Mapped[str] = mapped_column(String(300), default="", server_default="")
    """왜 가리나 — 「개인정보」 · 「단가는 구매 계약」."""
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
