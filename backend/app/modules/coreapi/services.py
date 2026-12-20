"""코어 — **바깥에 연 타입만** 골라, 지난번 이후 바뀐 것을 준다.

## 왜 목록 API(`/api/objects/...`)를 쓰라고 하지 않나

세 가지가 다르다.

    무엇이 열렸나   목록은 그 계정이 볼 수 있는 **전부**를 연다. 여기는 `core` 를 켠 타입만.
    증분            목록에는 「지난번 이후」 가 없다. 주기 동기화는 그것이 핵심이다.
    사라진 것       목록은 살아 있는 것만 준다. 그러면 받는 쪽은 **삭제를 영영 모른다.**

## 시각은 우리가 준다

응답의 `as_of` 를 다음 호출에 그대로 넣게 한다. 받는 쪽 시계를 쓰면 몇 초 차이로 그 사이
행이 샌다 — 그리고 샌 줄을 아무도 모른다.

경계는 `updated_at > since` 로 **연다**(같은 값은 뺀다). 같은 밀리초에 둘이 바뀌면 한 번 더
받을 뿐이고, 받는 쪽은 같은 값을 덮어쓰므로 해가 없다 — 반대로 닫으면 잃는다.

쪽을 넘기는 동안의 `as_of` 는 **첫 쪽의 시각**이다(커서에 실어 다닌다). 마지막 쪽의 시각을
주면 그 사이 커밋된 긴 적재(시각은 시작 때 — 커서보다 앞)를 이번에도 다음에도 못 받는다.

## 더 이상 안 보이는 것

보이던 부서에서 안 보이는 부서로 옮긴 객체는 그 자격에게 **사라진 것**이다 — 무덤(`deleted`
· `hidden`)으로 알린다. 안 그러면 받는 쪽은 그 행을 영영 살아 있는 것으로 든다.

## 다른 타입으로 옮긴 것(ADR 0094)

타입 옮기기는 객체 id 를 그대로 둔 채 타입을 바꾼다. 옮긴 객체는 바뀐 때가 옮긴 때로 올라
**대상 타입의 `since` 로 온다.** 원 타입에는 물을 행이 없다 — 객체가 떠났다. 그대로 두면 원
타입의 받는 쪽은 떠난 행을 영영 살아 있는 것으로 들고, 처음부터 다시 받으면 0건이라 「전부 안
오면 멈춤」 에 걸렸다(2026-11-28 점검). 그래서 원 타입의 카탈로그 · 쪽에 **떠난 때와 간 곳**
(`moved_at` · `moved_to`)을 싣는다 — 받는 쪽은 그 때 앞의 행을 `moved_to` 로 옮겨 놓는다. 옮긴
일은 판(`revision`)에도 든다: 옛 키트는 판이 바뀌면 처음부터 다시 받고, 원 타입이 비어 와서
**지우지 않고 「확인 필요」 로 멈춘다**(모르는 칸으로 무엇을 지우게 하지 않는다).

옮기면서 대상의 같은 식별자 객체로 병합된 것(`merge_duplicates`)은 진 쪽이 **같은 `key`** 의
무덤(`merged_into` 가 제 `key`)이 된다 — 그대로 보내면 받는 쪽은 이긴 쪽의 행을 비활성으로
만든다. 그 무덤은 빼고, 이긴 쪽이 이 흐름에 따로 오지 않을 때만 그 자리에 이긴 쪽의 지금 행을
한 번 보낸다(`_without_same_key_graves` — 두 번 보내면 형제 SP 가 같은 식별자로 거절한다).

## 이름을 바꾼 것(ADR 0108)

타입 slug · 속성 키 · 관계 종류 slug 를 바꾸면(ADR 0093 · 0108) 카탈로그에서 옛 이름이
사라지고 새 이름이 처음 보는 것으로 선다. 받는 쪽은 옛 것을 「공개 해제」 로, 새 것을 새 타입 ·
칸으로 읽어 같은 객체를 처음부터 다시 받았다. 그래서 바꾼 적이 있는 것에 **옛 이름**
(`previous_slugs` · `previous_keys`, 옛 것부터)을 싣는다 — 근거는 이름 바꾸기의 감사 기록이고
한 번의 질의로 읽는다(`renames`). 옛 이름은 판(`revision`)에 든다. 정의 창구도 같은 것을
싣는다(`previous_names` — 인터페이스와 그 칸까지). 감사 기록이 보관 기한으로 지워지면 그만큼
짧아진다.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    DateTime,
    Select,
    String,
    and_,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    text,
    tuple_,
    union_all,
)
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app import api_reference, version
from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.coreapi.schemas import (
    CoreAliasOut,
    CoreCatalogOut,
    CoreConsumerOut,
    CoreDefinitionsOut,
    CoreGroupOut,
    CorePageOut,
    CorePeriodOut,
    CorePreviousNamesOut,
    CorePropertyOut,
    CorePullOut,
    CoreRelationEndOut,
    CoreRelationKindOut,
    CoreRelationOut,
    CoreRelationPageOut,
    CoreRowExtraOut,
    CoreRowOut,
    CoreStatusOut,
    CoreTypeOut,
    CoreWithheldReferenceOut,
    CoreWithheldRelationOut,
)
from app.modules.objects import aliases, edges, lineage, typecounts
from app.modules.objects import keys as key_history
from app.modules.objects.bulk import relation_defs
from app.modules.objects.models import (
    ObjectAlias,
    ObjectInstance,
    ObjectRelation,
    ObjectRelationTombstone,
)
from app.modules.objects.services import properties_of
from app.modules.ontology import interfaces
from app.modules.ontology.interfaces import Ends, load_ends
from app.modules.ontology.models import (
    DETACHED_KINDS,
    NavGroup,
    ObjectInterface,
    ObjectType,
    PropertyDef,
    RelationType,
)
from app.modules.workspaces.models import WorkspaceMember
from app.shared import audit, viewlimits
from app.shared.errors import NotFound, code
from app.shared.permissions import sees_everything, visible_owner_clause

if TYPE_CHECKING:
    from app.modules.ontology import move

#: 한 번에 줄 행의 기본·상한. 상한을 서버가 강제하는 이유는 목록과 같다 — 받는 쪽이
#: `limit=1000000` 을 넣는 날 이쪽이 죽는다.
DEFAULT_LIMIT = 500
MAX_LIMIT = 2_000

#: 이 창구를 읽는 범위. 좁은 것과 넓은 것 둘 다 읽을 수 있으므로 둘 다 센다.
CORE_SCOPE = "core:read"
READ_SCOPE = "read"


def watermark(db: Session) -> datetime:
    """밖에 주는 「여기까지 봤다」(`as_of`) — **아직 안 끝난 적재보다 앞서지 않는다.**

    ⚠️ 왜 그냥 지금이 아닌가: `objects.updated_at` 은 `now()`, 곧 **트랜잭션이 시작한**
       시각이다. 2만 줄 적재가 T0 에 시작해 T2 에 끝나면 그 행들의 시각은 전부 T0 다.
       그 사이(T1)에 받아 간 쪽은 **그 적재를 못 보고** `as_of=T1` 을 적어 둔다 — 다음
       호출은 `updated_at > T1` 이라, **그 적재분을 영영 못 받는다**(0.4.16 부터 있던 구멍).

    그래서 지금 도는 트랜잭션 중 **가장 먼저 시작한 것보다 한 틱 앞**을 준다. 받는 쪽은
    같은 행을 한 번 더 받을 뿐이고(덮어쓰기라 해가 없다), 잃지는 않는다.

    ⚠️ **도는 것과 붙잡힌 것을 가른다.** 트랜잭션이 얼마나 **오래됐나**로 자르면(예: 10분)
       한 시간 도는 백필이 셈에서 빠져 **그 구멍이 그대로 돌아온다.** 그래서 자를 「시작한
       때」 가 아니라 **「마지막으로 무엇이라도 한 때」**(`state_change`)에 건다 — 백필은
       문장 사이가 밀리초이므로 늘 센다. 열어 두고 잊은 세션만 빠진다.

       (`state='active'` 하나로 가를 수는 없다 — 문장이 도는 순간에만 그렇고, 백필은 문장
       사이에 `idle in transaction` 이 된다. 그 순간에 물으면 빠진다.)

    그래서 **긴 백필 동안 받기를 멈출 필요가 없다.** `as_of` 가 그 자리에 머물러 있으므로
    받는 쪽은 같은 지점을 되풀이해 물을 뿐이고, 백필이 끝나면 그때부터 전부 따라온다.
    얼마나 뒤처져 있는지는 **코어 현황**(`watermark_lag_seconds`)이 말한다.
    """
    floor = get_settings().core_watermark_floor_seconds
    found = db.execute(
        text(
            """
            SELECT least(
              clock_timestamp(),
              coalesce((
                SELECT min(xact_start) - interval '1 microsecond'
                  FROM pg_stat_activity
                 WHERE datname = current_database()
                   AND xact_start IS NOT NULL
                   AND (
                     state = 'active'
                     OR coalesce(state_change, xact_start)
                        > clock_timestamp() - make_interval(secs => :floor)
                   )
              ), clock_timestamp())
            )
            """
        ),
        {"floor": float(floor)},
    ).scalar()
    return found if isinstance(found, datetime) else datetime.now(UTC)


def _stamp(when: datetime | None) -> str | None:
    if when is None:
        return None
    # **초로 자르지 않는다.** 자르면 그 초 안에 바뀐 행이 다음 호출에 다시 오고(해는 없지만
    # 「받아 갈 것 없음」 을 말할 수 없다), 경계가 흐려진다.
    return when.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def core_types(db: Session) -> list[ObjectType]:
    """열린 타입 — 켜 둔 것 중 **쓰는 것만.** 사용 중지한 타입까지 내보내면 받는 쪽은
    그것이 아직 쓰이는 줄 안다."""
    return list(
        db.scalars(
            select(ObjectType)
            .where(
                ObjectType.core.is_(True),
                ObjectType.is_active.is_(True),
                ObjectType.kind_class != "system",
            )
            .order_by(ObjectType.sort_order, ObjectType.slug)
        )
    )


def find_core_type(db: Session, slug: str) -> ObjectType:
    found = next((one for one in core_types(db) if one.slug == slug), None)
    if found is None:
        # **「없다」 와 「안 열었다」 를 같은 말로 답한다** — 어느 타입이 있는지가 바깥에
        # 새면 그것 자체가 정보다. 열린 것은 카탈로그가 말한다.
        raise NotFound(
            code("CORE", 1),
            f"열려 있는 코어 타입이 아닙니다: {slug}. 「GET /api/core」 로 목록을 보세요.",
        )
    return found


def consumers(db: Session) -> list[CoreConsumerOut]:
    """이 창구를 읽을 수 있는 **살아 있는 자격**들.

    「몇 개 시스템이 이 이름을 쓰는가」 를 말할 근거다. 정확히는 「읽을 수 있는 자격」 이지
    「지금 읽고 있는 시스템」 이 아니다 — 그래서 마지막 사용 시각을 함께 준다. 한 번도 안
    쓴 토큰과 어제도 받아 간 토큰은 다른 무게다.

    **정지 · 삭제된 계정의 토큰은 세지 않는다** — 인증(`resolve_pat`)이 이미 막으므로 읽을 수
    없는 자격이다. 세면 「이 이름을 쓰는 연동이 있다」 로 읽혀 아무도 못 지운다(2026-10-08).
    """
    from app.modules.auth.models import PersonalAccessToken

    now = datetime.now(UTC)
    rows = db.execute(
        select(PersonalAccessToken, User)
        .join(User, User.id == PersonalAccessToken.user_id)
        .where(
            PersonalAccessToken.revoked_at.is_(None),
            User.deleted_at.is_(None),
            User.status == "active",
        )
        .order_by(PersonalAccessToken.created_at)
    ).all()
    out: list[CoreConsumerOut] = []
    for pat, owner in rows:
        scopes = list(pat.scopes or [])
        if CORE_SCOPE not in scopes and READ_SCOPE not in scopes:
            continue
        if pat.expires_at is not None and pat.expires_at <= now:
            continue
        out.append(
            CoreConsumerOut(
                id=pat.id,
                name=pat.name,
                owner=owner.display_name or owner.email,
                owner_id=owner.id,
                last_used_at=pat.last_used_at,
                expires_at=pat.expires_at,
                narrow=CORE_SCOPE in scopes and READ_SCOPE not in scopes,
                created_at=pat.created_at,
            )
        )
    return out


def _property_out(
    definition: PropertyDef, previous: list[str] | None = None
) -> CorePropertyOut:
    return CorePropertyOut(
        key=definition.key,
        label=definition.label,
        data_type=definition.data_type,
        unit=definition.unit,
        required=definition.required,
        multi=definition.multi,
        enum_options=list(definition.enum_options or []),
        ref_type_slug=definition.ref_type_slug,
        help=definition.help,
        previous_keys=list(previous or []),
    )


#: 이름 바꾸기의 감사 기록(ADR 0093 · 0108) → 그 기록이 말하는 정의의 갈래. 대상(`target_id`)은
#: 갈래의 정의 id 다 — 속성 키는 그 속성의 주인(타입 · 인터페이스)의 id.
RENAME_ACTIONS = {
    "ontology.type.rename": "type",
    "ontology.property.rename": "type_property",
    "ontology.interface.rename": "interface",
    "ontology.interface_property.rename": "interface_property",
    "ontology.relation.rename": "relation",
}

#: 이름 바꾸기 한 번 — (차례, 때, 옛 이름, 새 이름).
Renamed = tuple[int, datetime, str, str]


@dataclass
class Renames:
    """이름 바꾸기의 감사 기록을 **한 번** 읽어 둔 것 — 받는 쪽에 옛 이름을 싣는 데 쓴다
    (ADR 0108).

    정의마다 묻지 않는다 — 공개 타입이 2천 개인 설치가 있고, 카탈로그는 코어 구독이 확인할
    때마다 부른다. 기록은 이름을 바꿀 때마다 한 줄이라 몇 줄 안 된다. 감사 기록은 보관 기한으로
    지워질 수 있다 — 지워진 만큼 옛 이름이 짧아진다(없으면 빈 목록)."""

    trail: dict[tuple[str, uuid.UUID], list[Renamed]] = field(default_factory=dict)
    bound: dict[str, dict[str, uuid.UUID]] | None = None
    """타입 slug → (공통 속성 키 → 그 키를 정한 인터페이스 id) — 인터페이스에서 키를 바꾼
    기록이 있을 때만 센다(`interfaces.load` 는 정의 전부를 읽는다)."""

    def of(self, kind: str, target: uuid.UUID, current: str) -> list[str]:
        """그 정의의 옛 이름들 — 옛 것부터, 지금 이름은 빼고."""
        return walk_back(self.trail.get((kind, target), []), current)

    def keys_of(self, db: Session, owner: ObjectType, definition: PropertyDef) -> list[str]:
        """타입 속성의 옛 키 — 그 타입에서 바꾼 기록과, 공통 속성이면 그것을 정한
        인터페이스에서 바꾼 기록을 차례대로 합쳐 거꾸로 따라간다. 속성이 생기기 전의 기록은
        보지 않는다 — 같은 키를 예전에 다른 속성이 쓰다 바꿨을 수 있다(삭제 뒤 같은 키로 다시
        만든 속성)."""
        chain = list(self.trail.get(("type_property", owner.id), []))
        iface = self._bound(db).get(owner.slug, {}).get(definition.key)
        if iface is not None:
            chain = sorted(chain + self.trail.get(("interface_property", iface), []))
        return walk_back(chain, definition.key, floor=definition.created_at)

    def _bound(self, db: Session) -> dict[str, dict[str, uuid.UUID]]:
        if self.bound is not None:
            return self.bound
        self.bound = {}
        if not any(kind == "interface_property" for kind, _ in self.trail):
            return self.bound
        catalog = interfaces.load(db)
        ids = dict(db.execute(select(ObjectInterface.slug, ObjectInterface.id)).tuples().all())
        for slug in catalog.types:
            self.bound[slug] = {
                key: ids[owner]
                for key, owner in interfaces.bound_keys(catalog, slug).items()
                if owner in ids
            }
        return self.bound


def renames(db: Session) -> Renames:
    """이름 바꾸기의 감사 기록 전부를 한 질의로(`action` 색인) — 차례(`seq`)대로."""
    out = Renames()
    for seq, action, target, at, old, new in db.execute(
        select(
            AuditEntry.seq,
            AuditEntry.action,
            AuditEntry.target_id,
            AuditEntry.created_at,
            AuditEntry.changes["from"].astext,
            AuditEntry.changes["to"].astext,
        )
        .where(AuditEntry.action.in_(tuple(RENAME_ACTIONS)), AuditEntry.target_id.is_not(None))
        .order_by(AuditEntry.seq)
    ):
        if old and new and old != new:
            out.trail.setdefault((RENAME_ACTIONS[action], target), []).append(
                (int(seq), at, str(old), str(new))
            )
    return out


def walk_back(
    chain: list[Renamed], current: str, *, floor: datetime | None = None
) -> list[str]:
    """지금 이름에서 **거꾸로** 따라간 옛 이름들 — 옛 것부터, 지금 이름과 겹친 것은 빼고.

    한 주인의 기록에는 여러 칸의 바꾸기가 섞여 있다(`w→weight`, `x→y`, `weight→kg`) — 지금
    이름(`kg`)으로 온 기록만 골라 그 옛 이름으로 갈아타며 앞으로 간다(`[w, weight]`). 되돌려
    바꾼 것(`a→b→a`)은 지금 이름을 빼 `[b]` 다. `floor` 보다 앞선 기록은 보지 않는다."""
    name = current
    found: list[str] = []
    for _, at, old, new in reversed(chain):
        if floor is not None and at < floor:
            break
        if new == name:
            name = old
            found.append(old)
    out: list[str] = []
    for one in reversed(found):
        if one != current and one not in out:
            out.append(one)
    return out


def _was(previous: list[str]) -> str:
    """판의 재료에 붙일 옛 이름 — 바뀐 적 없으면 빈 글(예전 판 그대로)."""
    return f"<{'/'.join(previous)}" if previous else ""


def _mark(
    object_type: ObjectType,
    defs: list[PropertyDef],
    kinds: list[str],
    previous: CoreTypeOut | None = None,
) -> str:
    """타입 하나의 **받는 쪽 코드가 기대는 모양** — 판(`revision`)의 재료.

    칸 이름과 자료형만으로는 모자란다. 한 값이 배열이 되거나(`multi`), 참조가 다른 타입을
    가리키거나, 고를 값이 늘거나, 선이 하나 더 열리면 받는 쪽은 해석을 바꿔야 한다 — 그런데
    판이 그대로면 「구조가 그대로다」 로 읽는다. 이름 · 설명 같은 표시 문구는 넣지 않는다:
    그것이 바뀔 때마다 판이 달라지면 받는 쪽은 곧 이 값을 안 본다.

    ⚠️ **칸의 차례는 키로 정한다** — 받은 차례(`sort_order` · 이름순)를 쓰면 표시 문구가
       차례를 통해 새어 든다. 이름만 바꿔도 차례가 바뀌어 판이 바뀌고, 이름의 정렬은 DB 의
       정렬 규칙(`C.UTF-8` · `en_US.utf8`)마다 달라 같은 정의가 설치마다 다른 판이 된다 —
       CI 에서 「이름만 바꿨는데 판이 바뀌었다」 로 깨졌다(로컬에서는 통과). 화면에서 칸
       순서를 바꾼 것도 판을 바꿨다.

    **옛 이름도 든다**(`previous` — 그 타입의 카탈로그 한 줄, ADR 0108) — 받는 쪽은 판이 바뀌면
    정의를 다시 읽고, 거기서 옛 이름으로 받던 것을 새 이름으로 이어 받는다. 바뀐 적 없는 타입 ·
    칸의 재료는 예전 그대로다(올리기만 해서 모든 받는 쪽이 처음부터 다시 받지 않게).
    """
    was = {one.key: one.previous_keys for one in previous.properties} if previous else {}
    columns = ",".join(
        f"{one.key}:{one.data_type}"
        + ("[]" if one.multi else "")
        + (f">{one.ref_type_slug}" if one.ref_type_slug else "")
        + ("=" + "/".join(one.enum_options) if one.enum_options else "")
        + _was(was.get(one.key) or [])
        for one in sorted(defs, key=lambda one: one.key)
    )
    slug = object_type.slug + _was(previous.previous_slugs if previous else [])
    return f"{slug}:{columns};{','.join(sorted(kinds))}"


def revision_of(marks: list[str]) -> str:
    """열린 정의의 판 — **같은 구조면 어느 프로세스에서 물어도 같은 값.**

    ⚠️ 내장 `hash()` 를 쓰지 않는다. 문자열 해시는 프로세스마다 씨가 달라서(PYTHONHASHSEED)
       허브를 다시 띄울 때마다, 워커가 여럿이면 요청마다 판이 바뀌었다 — 받는 쪽은 구조가
       그대로인데도 「구조 변경」 을 통지받았다(0.4.40 까지, 같은 입력이 두 프로세스에서
       6120845454 · 8701402863 으로 실측).
    """
    # 타입의 차례도 slug 로 — 받은 차례는 사이드바 순서(`sort_order`)라 표시다.
    digest = hashlib.sha256("|".join(sorted(marks)).encode("utf-8")).hexdigest()
    return f"{len(marks)}-{int(digest, 16) % 10**10:010d}"


def _shown_defs(db: Session, object_type: ObjectType) -> list[PropertyDef]:
    """나가는 칸 — 첨부(`file`)는 뺀다. 파일은 이 길로 옮길 수 없고, 목록에 이름만 남으면
    받는 쪽은 그 파일이 있는 줄 안다."""
    return [
        one for one in properties_of(db, object_type.id) if one.data_type not in DETACHED_KINDS
    ]


def catalog(db: Session, user: User, *, base: str) -> CoreCatalogOut:
    """**무엇이 열려 있나.** 처음 붙는 쪽은 이것 하나만 읽으면 된다."""
    types = core_types(db)
    out: list[CoreTypeOut] = []
    marks: list[str] = []

    # **타입마다 세지 않는다 — 한 번에 센다.** 타입별로 질의를 돌리면 공개 타입이 늘어날수록
    # 카탈로그가 느려지고, 느려진 이유는 화면 어디에도 안 적힌다.
    #
    # 그리고 **집계를 서브쿼리로 감싸지 않는다.** `select(max(objects.updated_at))
    # .select_from(<objects 서브쿼리>)` 는 바깥 `objects` 와 조인 조건이 없어 **교차곱**이
    # 된다 — 6천 행이 3천7백만 행이 되어 2초가 걸렸다(실측). 조건은 `where` 로 적는다.
    visible = visible_owner_clause(user, ObjectInstance.owner_workspace_id)
    ids = [one.id for one in types]
    counts: dict[uuid.UUID, int] = {}
    latest_of: dict[uuid.UUID, datetime] = {}
    if ids and sees_everything(user):
        # 모든 부서를 보면 계수표(ADR 0038) — 객체 표를 세지 않는다.
        everything = typecounts.counts(db)
        counts = {type_id: everything[type_id] for type_id in ids if type_id in everything}
    elif ids:
        counts = {
            type_id: total
            for type_id, total in db.execute(
                select(ObjectInstance.type_id, func.count())
                .where(
                    ObjectInstance.type_id.in_(ids),
                    ObjectInstance.deleted_at.is_(None),
                    visible,
                )
                .group_by(ObjectInstance.type_id)
            )
        }
    if ids:
        latest_of = {
            type_id: when
            for type_id, when in db.execute(latest_changes(ids, visible))
            if when is not None
        }

    open_slugs = {one.slug for one in types}
    ends = load_ends(db)
    trail = _trail(db)
    # 옛 이름(ADR 0108) — 감사 기록을 한 번 읽어 타입 · 칸 · 관계 종류가 함께 쓴다.
    renamed = renames(db)
    for object_type in types:
        defs = _shown_defs(db, object_type)
        count = counts.get(object_type.id, 0)
        latest = latest_of.get(object_type.id)
        opened = open_relation_kinds(db, object_type, open_slugs, ends, renamed=renamed)
        kinds = [one.slug for one in opened]
        moved_to, moved_at = moved_of(trail, object_type, set(ids))
        item = CoreTypeOut(
            slug=object_type.slug,
            label=object_type.label,
            description=object_type.description,
            count=count,
            updated_at=_stamp(latest),
            properties=[
                _property_out(one, renamed.keys_of(db, object_type, one)) for one in defs
            ],
            endpoint=f"{base}/{object_type.slug}",
            relations_endpoint=(f"{base}/{object_type.slug}/relations" if kinds else None),
            relations=kinds,
            relation_kinds=opened,
            moved_at=moved_at,
            moved_to=moved_to,
            previous_slugs=renamed.of("type", object_type.id, object_type.slug),
        )
        out.append(item)
        mark = _mark(object_type, defs, [_kind_mark(one) for one in opened], item)
        if moved_at:
            # **옮긴 일은 판에 든다** — 받는 쪽이 가진 행이 있는 곳이 바뀌었다. 옮긴 적 없는
            # 타입의 판 재료는 예전 그대로다(올리기만 해서 모든 받는 쪽이 처음부터 다시 받지
            # 않게).
            mark += f";moved>{moved_to or '-'}@{moved_at}"
        marks.append(mark)

    return CoreCatalogOut(
        system=get_settings().app_slug,
        # **구조가 바뀌면 값이 바뀐다.** 날짜로 두면 칸이 안 바뀐 날에도 달라져서, 받는 쪽은
        # 곧 그것을 안 보게 된다.
        revision=revision_of(marks),
        as_of=_stamp(datetime.now(UTC)) or "",
        types=out,
        kit_version=kit_version(),
    )


def _trail(db: Session) -> move.Trail:
    """옮기기 · slug 변경의 감사 기록(`ontology/move.Trail`) — 카탈로그 · 쪽이 함께 쓴다.
    부를 때 불러온다 — `ontology.move` 는 객체 · 지표 쪽을 함께 불러, 맨 위에서 부르면 지표의
    계산(`metrics/compute` 가 이 모듈을 부른다)과 차례가 꼬일 수 있다."""
    from app.modules.ontology import move as move_module

    return move_module.Trail(db)


def moved_of(
    trail: move.Trail, object_type: ObjectType, open_ids: set[uuid.UUID]
) -> tuple[str | None, str | None]:
    """(`moved_to`, `moved_at`) — 이 타입의 객체를 다른 타입으로 옮겼으면(ADR 0094).

    간 곳이 공개 타입이 아니면 `moved_to` 는 비운다 — 「없다」 와 「안 열었다」 를 같은 말로
    답하는 창구라 어느 타입인지 밝히지 않는다(`find_core_type`). 떠난 때는 준다: 받는 쪽이 그
    행들을 사라진 것으로 다루게."""
    gone = trail.left(object_type)
    if gone is None:
        return None, None
    to = gone.to_slug if gone.to_id is not None and gone.to_id in open_ids else None
    return to, _stamp(gone.at)


def latest_changes(ids: list[uuid.UUID], visible: ColumnElement[bool]) -> Select[Any]:
    """타입마다 **가장 늦은 수정 시각** — 한 질의로, 그러나 타입마다 색인(`type_id,
    updated_at`)의 끝 한 줄만 읽는다.

    ⚠️ `GROUP BY type_id` 의 `max(updated_at)` 으로 쓰지 않는다. PostgreSQL 은 그것을 색인의
       끝에서 집지 못하고(묶음마다 건너뛰는 훑기가 없다) 공개 타입의 행을 **전부** 읽는다 —
       2,000만 건 타입에서 객체 표 20GB 를 읽어 14.5초가 걸렸다(2026-11-18 규모 DB 실측).
       카탈로그는 바깥 시스템이 처음 붙을 때와 코어 구독이 확인할 때마다(ADR 0085) 부른다.
       타입마다의 하위 질의는 색인 끝에서 한 줄을 집어 0.2초다."""
    found = (
        select(func.max(ObjectInstance.updated_at))
        .where(ObjectInstance.type_id == ObjectType.id, visible)
        .correlate(ObjectType)
        .scalar_subquery()
    )
    return select(ObjectType.id, found).where(ObjectType.id.in_(ids))


def definitions(
    db: Session, *, groups: list[str] | None = None, known: str = ""
) -> CoreDefinitionsOut:
    """**공개 타입의 정의** — 형제 SP 의 코어 구독이 제 정의를 맞추는 자리(ADR 0085).

    정의 묶음과 같은 규칙으로 싣는다(`bundles/export.definitions_of`) — 길이 둘이면 같은 허브의
    정의가 길마다 달라진다. 다른 것은 셋: 타입을 사이드바 묶음이 아니라 **공개 여부**로 고르고
    (`groups` 를 주면 그 묶음 · 하위 묶음 안의 것만), 묶음은 공개 타입이 든 것과 그 상위를
    싣고, 밖을 가리키는 참조 칸은 막지 않고 알린다(`outside` — 그 값은 어차피 코어로 안
    나간다).

    `known` 이 지금 지문과 같으면 본문 없이 답한다 — 받는 쪽은 동기화 간격마다 묻는다.
    """
    from app.modules.bundles import export as bundle_export

    rows = list(db.scalars(select(NavGroup)))
    by_id = {one.id: one for one in rows}
    types = core_types(db)
    if groups:
        wanted = {one.strip() for one in groups if one.strip()}
        unknown = sorted(wanted - {group.slug for group in rows})
        if unknown:
            raise NotFound(
                code("CORE", 4),
                f"이 설치에 없는 사이드바 묶음입니다: {', '.join(unknown)}",
            )
        inside = {group.id for group in rows if group.slug in wanted}
        # 하위 묶음까지 — 두 단계 사이드바에서 위 묶음을 고르면 그 아래 타입도 든다.
        grew = True
        while grew:
            grew = False
            for group in rows:
                if group.parent_id in inside and group.id not in inside:
                    inside.add(group.id)
                    grew = True
        types = [one for one in types if one.nav_group_id in inside]

    # 공개 타입이 든 묶음과 그 상위 — 상위가 없으면 받는 쪽이 하위 묶음을 못 세운다.
    carried: dict[uuid.UUID, NavGroup] = {}
    for one in types:
        at = by_id.get(one.nav_group_id) if one.nav_group_id else None
        while at is not None and at.id not in carried:
            carried[at.id] = at
            at = by_id.get(at.parent_id) if at.parent_id else None
    found = bundle_export.definitions_of(db, types, {one.slug for one in carried.values()})
    added = {
        f"{one.slug}.{d.key}": _stamp(d.created_at) or ""
        for one in types
        for d in found.defs_of[one.slug]
    }
    mark = hashlib.sha256(
        json.dumps(found.ontology, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:32]
    changed = known != mark
    return CoreDefinitionsOut(
        system=get_settings().app_slug,
        mark=mark,
        changed=changed,
        ontology=found.ontology if changed else None,
        added=added if changed else {},
        previous=(
            previous_names(db, types, found.defs_of, found.ontology)
            if changed
            else CorePreviousNamesOut()
        ),
        outside=found.outside,
        groups=[
            CoreGroupOut(
                slug=one.slug,
                label=one.label,
                parent_slug=by_id[one.parent_id].slug if one.parent_id in by_id else None,
            )
            for one in sorted(carried.values(), key=lambda one: (one.sort_order, one.slug))
        ],
    )


def previous_names(
    db: Session,
    types: list[ObjectType],
    defs_of: dict[str, list[PropertyDef]],
    ontology: dict[str, Any],
) -> CorePreviousNamesOut:
    """정의 창구에 실린 것의 옛 이름(ADR 0108) — 카탈로그와 같은 기록 · 같은 규칙(`Renames`).

    카탈로그에 없는 둘을 더 싣는다: **인터페이스**의 옛 slug 와 **인터페이스의 칸**(공통
    속성)의 옛 키 — 받는 쪽은 정의를 그 설치의 이름으로 옮겨 맞추므로
    (`subscriptions.localize`) 인터페이스 쪽도 알아야 새 이름의 인터페이스 · 칸을 새로 더하지
    않는다."""
    renamed = renames(db)
    out = CorePreviousNamesOut()
    if not renamed.trail:
        return out
    for one in types:
        if was := renamed.of("type", one.id, one.slug):
            out.types[one.slug] = was
        for definition in defs_of.get(one.slug, []):
            if was := renamed.keys_of(db, one, definition):
                out.properties[f"{one.slug}.{definition.key}"] = was
    carried = {str(one.get("slug")) for one in ontology.get("interfaces") or []}
    rows = list(db.scalars(select(ObjectInterface).where(ObjectInterface.slug.in_(carried))))
    for row in rows:
        if was := renamed.of("interface", row.id, row.slug):
            out.interfaces[row.slug] = was
    by_id = {row.id: row.slug for row in rows}
    for definition in db.scalars(
        select(PropertyDef).where(
            PropertyDef.owner_kind == "interface", PropertyDef.owner_id.in_(list(by_id))
        )
    ):
        chain = renamed.trail.get(("interface_property", definition.owner_id), [])
        if was := walk_back(chain, definition.key, floor=definition.created_at):
            out.properties[f"{by_id[definition.owner_id]}.{definition.key}"] = was
    kinds = {str(one.get("slug")) for one in ontology.get("relation_types") or []}
    for kind in db.scalars(select(RelationType).where(RelationType.slug.in_(kinds))):
        if was := renamed.of("relation", kind.id, kind.slug):
            out.relation_types[kind.slug] = was
    return out


def _ref_keys(
    db: Session, user: User, defs: list[PropertyDef], values_of: list[dict[str, Any]]
) -> dict[str, str | None]:
    """참조 값(id) → 상대의 `key`. **id 로 주면 받는 쪽에서 아무것도 못 가리킨다.**

    `values_of` 는 객체 · 선의 `properties` 들이다 — 선에 붙은 참조 칸도 같은 규칙이다(예전에는
    선의 값을 그대로 내보내 참조 칸이 uuid 로 나갔다).

    **토큰 주인이 못 보는 상대는 None** — 그 값은 내보내지 않는다(`_properties_out`). 상대의
    부서를 보지 않고 풀었더니 안 보이는 부서 객체의 식별자 · 이름이 참조 칸으로 샜다
    (2026-10-08)."""
    wanted: set[uuid.UUID] = set()
    for values in values_of:
        for definition in defs:
            if definition.data_type != "object_ref":
                continue
            raw = values.get(definition.key)
            for item in raw if isinstance(raw, list) else [raw]:
                if isinstance(item, str):
                    try:
                        wanted.add(uuid.UUID(item))
                    except ValueError:
                        continue
    if not wanted:
        return {}
    seen = visible_owner_clause(user, ObjectInstance.owner_workspace_id)
    found = db.execute(
        select(
            ObjectInstance.id, ObjectInstance.key, ObjectInstance.label, seen.label("seen")
        ).where(ObjectInstance.id.in_(wanted))
    )
    return {str(one.id): (one.key or one.label) if one.seen else None for one in found}


def _properties_out(
    values: dict[str, Any], defs: list[PropertyDef], ref_keys: dict[str, str | None]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for definition in defs:
        raw = values.get(definition.key)
        if raw is None or raw == "" or raw == []:
            # **빈 값은 키를 뺀다.** 「비었다」 와 「그 칸이 없다」 를 가르는 일은 받는 쪽의
            # 몫이 아니다 — 카탈로그에 칸 목록이 있다.
            continue
        items = raw if isinstance(raw, list) else [raw]
        if definition.data_type == "object_ref":
            # 못 보는 상대(None)는 뺀다 — 다 빠지면 빈 값처럼 키를 뺀다.
            resolved = [ref_keys.get(str(one), str(one)) for one in items]
            items = [one for one in resolved if one is not None]
            if not items:
                continue
        out[definition.key] = items if definition.multi else items[0]
    return out


def _extra_of(row: ObjectInstance, found: list[ObjectAlias]) -> CoreRowExtraOut:
    """`shape=sp` 의 칸 — 묶음 내보내기의 행(`bundles/export._row`)과 같은 것을 싣는다."""
    return CoreRowExtraOut(
        description=row.description or None,
        valid_from_year=row.valid_from_year,
        valid_to_year=row.valid_to_year,
        aliases=[
            CoreAliasOut(
                value=one.value,
                source=one.source or "",
                note=one.note or "",
                verified=one.verified_at is not None,
            )
            for one in found
            if one.kind == aliases.HUMAN
        ],
    )


@dataclass(frozen=True)
class Changed:
    """바뀐 행 한 쪽(`changed_rows`) — 코어 API 의 쪽과 자동 파이프라인의 `auto_changes`
    (ADR 0124)가 함께 쓴다. 모양(무덤 · 칸 · 감사 기록)은 부르는 쪽이 정한다."""

    rows: list[ObjectInstance]
    """쪽의 행 — 정렬(바뀐 때 · id) 그대로. 지운 것 · 더 이상 안 보이는 것도 든다."""
    hidden: set[uuid.UUID]
    """그 가운데 **이 자격에게 더 이상 안 보이는 것**(보이던 부서에서 옮겨 간 것)."""
    more: bool
    as_of: datetime
    """첫 쪽의 시계 — 끝까지 받았을 때만 밖에 준다(`more` 가 거짓일 때)."""
    next: str | None
    """다음 쪽 커서 — 쪽이 남았을 때만."""


def changed_rows(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    since: datetime | None,
    cursor: str | None,
    limit: int,
) -> Changed:
    """그 타입에서 `since` 뒤에 바뀐 행 한 쪽 — **시계 · 커서 · 보이는 범위를 한 곳에서.**

    코어 API 의 쪽(`page`)과 자동 파이프라인의 `auto_changes`(ADR 0124)가 이것 하나를
    부른다 — 「도는 적재보다 앞서지 않는 시계」(`watermark`) · 「첫 쪽의 시계를 커서에
    싣기」(`_cursor`) · 「옮겨 가 안 보이게 된 것도 무덤으로」(`_moved_away`)를 두 벌로 적으면
    한쪽만 고쳐진다."""
    # **시계는 DB 것을 쓰고, 도는 적재보다 앞서지 않는다**(`watermark` 의 설명). 쪽을 넘기는
    # 중이면 첫 쪽의 시각이 커서에 실려 온다.
    started = _cursor(cursor)[2] if cursor else None
    now = watermark(db)
    as_of = min(started, now) if started is not None else now
    seen = visible_owner_clause(user, ObjectInstance.owner_workspace_id)
    shown: ColumnElement[bool] = seen
    if since is not None and not user.is_system_admin:
        shown = or_(seen, _moved_away(user, since))
    stmt = select(ObjectInstance, seen.label("seen")).where(
        ObjectInstance.type_id == object_type.id, shown
    )
    if since is not None:
        stmt = stmt.where(ObjectInstance.updated_at > since)
    else:
        # 처음 받아 가는 쪽에는 **지워진 것을 보내지 않는다** — 없던 것을 지우라고 할 이유가
        # 없고, 오래된 무덤이 첫 적재를 채운다.
        stmt = stmt.where(ObjectInstance.deleted_at.is_(None))
    if cursor:
        mark, last, _ = _cursor(cursor)
        # ⚠️ **행 비교로 쓴다** — `(시각 > m) OR (시각 = m AND id > l)` 와 뜻은 같지만, OR 로
        #    쓰면 PostgreSQL 이 색인(`ix_objects_type_updated`)을 **처음부터** 훑었다: 200만 행
        #    타입의 150만 번째 뒤 한 쪽이 질의만 0.65초(API 4.2초), 깊이에 비례해 늘었다. 행
        #    비교는 그 자리에서 시작해 1ms 다(2026-11-06 실측, ADR 0055).
        stmt = stmt.where(
            tuple_(ObjectInstance.updated_at, ObjectInstance.id)
            > tuple_(literal(mark), literal(last))
        )

    # **정렬을 고정한다** — 쪽을 넘기는 사이 순서가 바뀌면 행이 빠지거나 두 번 온다.
    picked = db.execute(
        stmt.order_by(ObjectInstance.updated_at, ObjectInstance.id).limit(limit + 1)
    ).all()
    more = len(picked) > limit
    picked = picked[:limit]
    last_row = picked[-1][0] if picked else None
    return Changed(
        rows=[one for one, _ in picked],
        hidden={one.id for one, visible in picked if not visible},
        more=more,
        as_of=as_of,
        next=(
            _next_cursor(last_row.updated_at, last_row.id, as_of)
            if more and last_row
            else None
        ),
    )


def page(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    since: datetime | None,
    cursor: str | None,
    limit: int,
    shape: str = "core",
) -> CorePageOut:
    """한 쪽 — 바뀐 것과 **사라진 것**(지운 것 · 더 이상 안 보이는 것)을 함께.

    `shape="sp"` 면 행마다 `extra`(설명 · 유효 연도 · 별칭의 출처와 확인 표시)를 싣는다 —
    형제 SP 가 기준정보를 묶음 없이 받는 길이다(ADR 0055)."""
    changed = changed_rows(db, user, object_type, since=since, cursor=cursor, limit=limit)
    # 토큰 주인에게 가려진 칸(열람 제한, ADR 0112)은 줄에 싣지 않는다 — 카탈로그의 칸 목록은
    # 그대로다(정의는 누구나 본다). 받는 쪽에는 그 칸이 비어 온다.
    masked = viewlimits.limits_of(user).masked_keys(object_type.id)
    defs = [one for one in _shown_defs(db, object_type) if one.key not in masked]
    hidden = changed.hidden
    # 병합으로 같은 `key` 의 이긴 쪽이 있는 무덤은 빼거나 이긴 쪽의 지금 행으로(머리말). 쪽의
    # 자리(커서)는 받은 행 그대로다.
    found = _without_same_key_graves(
        _same_key_winners(
            db, user, object_type, [one for one in changed.rows if one.id not in hidden]
        ),
        changed.rows,
        since,
    )
    shown_rows = [one for one in found if one.id not in hidden]

    ref_keys = _ref_keys(db, user, defs, [one.properties or {} for one in shown_rows])
    human = aliases.human_of(db, [one.id for one in shown_rows])
    # 형제 SP 가 기준정보를 온전히 받는 모양(ADR 0055) — 별칭의 출처 · 확인 표시까지.
    detailed = (
        aliases.of(db, [one.id for one in shown_rows if one.deleted_at is None])
        if shape == "sp"
        else {}
    )
    merged_keys = _merged_keys(db, user, shown_rows)
    items = [
        _gone_out(one)
        if one.id in hidden
        else CoreRowOut(
            key=one.key or one.label,
            label=one.label,
            status=one.status,
            updated_at=_stamp(one.updated_at) or "",
            deleted=one.deleted_at is not None,
            merged_into=merged_keys.get(one.merged_into_id) if one.merged_into_id else None,
            renamed_from=key_history.latest(one),
            previous_keys=[x for x in (one.previous_keys or []) if x and x != one.key],
            properties=(
                {}
                if one.deleted_at is not None
                else _properties_out(one.properties or {}, defs, ref_keys)
                | _aliases_of(human, one)
            ),
            extra=(
                _extra_of(one, detailed.get(one.id, []))
                if shape == "sp" and one.deleted_at is None
                else None
            ),
        )
        for one in found
    ]
    if items:
        # **누가 언제 무엇을 가져갔나.** 토큰의 「마지막 사용」 만으로는 어느 타입을 받아
        # 갔는지 알 수 없고, 바깥에 연 창구에서 그것을 모르면 무엇을 고쳐도 되는지 판단할
        # 근거가 없다. 감사 기록이 통로(토큰 이름)를 이미 남기므로 거기에 붙인다.
        #
        # **빈 응답은 안 남긴다.** 새벽마다 「받아 갈 것 없음」 이 쌓이면 그 목록은 곧 아무도
        # 안 읽는다 — 그때 이 기록은 없는 것과 같다.
        audit.record(
            db,
            action="core.pull",
            actor=user,
            target_table="object_types",
            target_id=object_type.id,
            target_label=object_type.slug,
            changes={
                "rows": len(items),
                "deleted": sum(1 for one in items if one.deleted),
                "since": _stamp(since) or "(처음부터)",
            },
        )
        db.commit()

    # 옮긴 타입은 빈 쪽을 준다 — 쪽마다 떠난 때 · 간 곳을 실어 「바뀐 것 없음」 으로 안 읽게.
    moved_to, moved_at = moved_of(_trail(db), object_type, {one.id for one in core_types(db)})
    return CorePageOut(
        type_slug=object_type.slug,
        # **끝까지 받았을 때만 시계가 온다.** 쪽이 남았는데 `as_of` 를 주면, 거기서 멈춘 쪽은
        # 남은 쪽을 영영 안 받는다 — 그래서 남았으면 아예 안 준다(null). 주는 시계는 **첫 쪽의
        # 것**이다(`_cursor`).
        as_of=None if changed.more else _stamp(changed.as_of),
        since=_stamp(since),
        next=changed.next,
        items=items,
        moved_at=moved_at,
        moved_to=moved_to,
    )


def _cursor(raw: str) -> tuple[datetime, uuid.UUID, datetime | None]:
    """커서 → (마지막 행의 시각, 그 id, 첫 쪽의 `as_of`).

    **첫 쪽의 시계를 커서에 실어 다닌다.** 마지막 쪽을 부른 때의 시계를 주면 이런 일이 났다:
    긴 적재 A 가 T0 에 시작해 도는 동안 뒤에 시작한 짧은 적재들의 행이 쪽을 넘어 커서가 T0 를
    지나고, 그 사이 A 가 커밋하면 A 의 행(시각 T0 < 커서)은 이번 쪽 넘김에서 건너뛰어지는데
    마지막 쪽의 시계는 T0 보다 뒤라 다음 주기의 `since` 로도 못 받는다 — **영영 못 받는다**
    (2026-10-08). 첫 쪽의 시계는 그때 도는 A 보다 앞이므로 다음 주기가 A 를 받는다.

    옛 커서(`시각|id`, 시계 없음)도 받는다 — 그때는 지금 시계를 쓴다(예전과 같다)."""
    at, _, tail = raw.partition("|")
    last, _, started = tail.partition("|")
    try:
        return (
            datetime.fromisoformat(at),
            uuid.UUID(last),
            datetime.fromisoformat(started) if started else None,
        )
    except ValueError:
        raise NotFound(
            code("CORE", 2), "커서를 읽을 수 없습니다. 처음부터 받으세요."
        ) from None


def _next_cursor(at: datetime, last: uuid.UUID, as_of: datetime) -> str:
    return f"{at.isoformat()}|{last}|{as_of.isoformat()}"


def _moved_away(user: User, since: datetime) -> ColumnElement[bool]:
    """`since` 뒤에 **보이던 부서에서 옮겨 간** 객체 — 감사 기록에 소유 부서가 보이는 쪽(전역 ·
    내 부서)에서 바뀐 것이 있다. 지금 안 보이면 그 자격에게는 사라진 것이다(무덤으로 보낸다).

    「보이던 쪽」 은 **토큰 주인의 지금 소속**으로 가른다 — 옮겨 오기 전 부서를 못 보던
    자격에게는 그 객체가 처음 보이는 것이고(보통 행으로 온다), 둘 다 못 보면 아무것도 안
    간다(식별자도 안 샌다).

    **전역에서 옮겨 간 것은 지금 행이 그 사람의 타입 · 값 규칙(열람 제한, ADR 0112)에 안 걸릴
    때만** 보이던 것으로 친다. 규칙의 소유 부서 예외는 내 부서 객체에만 있어 전역 객체도 규칙에
    가려지는데, 「전역은 누구나 보던 것」 으로 쳤더니 규칙으로 한 번도 못 보던 전역 객체를
    부서로 옮긴 뒤 since 로 부르면 그 식별자 · 옛 식별자 · 상태가 무덤으로 나갔다 — since 에
    아무 시각이나 넣어 그동안 옮긴 것 전부를 훑을 수 있었다(2026-12-19 점검). 지금 규칙에
    걸리는 것은 무덤을 안 보낸다 — 값 규칙으로 새로 가려진 객체에 빠짐 표식을 안 보내는
    것(ADR 0112 「하지 않은 것」)과 같은 쪽이다. 내 부서에서 옮겨 간 것은 그대로다 — 내 부서
    객체는 규칙과 상관없이 보였다.

    부서 통폐합(`objects/services._move_objects`)도 옮긴 객체마다 기록을 남긴다 — 예전에는
    통폐합 한 줄뿐이라 여기 안 걸렸고, 원본 부서만 보던 수신 측은 옮겨 간 객체를 영영 살아
    있는 것으로 들었다(2026-10-08). 객체마다의 기록이라 이 물음은 객체 id 하나로 감사 기록의
    색인(`target_id`)을 탄다 — 통폐합 한 줄의 「언제 · 어디서 어디로」 를 풀어 그때 옮긴
    객체를 되짚는 길은 없다(옮긴 뒤에는 원래 그 부서에 있던 것과 옮겨 온 것이 안 갈린다)."""
    mine = select(cast(WorkspaceMember.workspace_id, String)).where(
        WorkspaceMember.user_id == user.id
    )
    change = AuditEntry.changes["owner_workspace_id"]
    before = change["before"].astext
    kept = viewlimits.limits_of(user).rules_clause(ObjectInstance)
    from_global = before.is_(None) if kept is None else and_(before.is_(None), kept)
    return exists().where(
        AuditEntry.target_table == "objects",
        AuditEntry.target_id == ObjectInstance.id,
        AuditEntry.created_at > since,
        AuditEntry.changes.has_key("owner_workspace_id"),
        or_(from_global, before.in_(mine)),
    )


def _same_key_winners(
    db: Session, user: User, object_type: ObjectType, rows: list[ObjectInstance]
) -> dict[uuid.UUID, ObjectInstance]:
    """병합된 무덤 가운데 **이긴 쪽이 같은 `key`** 인 것 → 그 이긴 쪽(살아 있고 · 같은
    타입이고 · 보이는 것만).

    받는 쪽은 행을 (타입, `key`) 로 쥔다. 다른 타입에서 옮겨 와(ADR 0094) 대상의 같은 식별자
    객체로 병합된 진 쪽은 `key` 가 이긴 쪽과 같다 — 그 무덤(`deleted`, `merged_into` 가 제
    `key`)을 보내면 받는 쪽은 이긴 쪽의 행을 비활성으로 만든다. 같은 쪽에 이긴 쪽이 함께 와도
    차례(바뀐 때 · id)에 따라 무덤이 뒤에 설 수 있다. 그래서 그 자리에 이긴 쪽의 지금 행을
    보낸다 — 받는 쪽에는 같은 행을 한 번 더 받는 것뿐이다."""
    graves = {
        one.id: one
        for one in rows
        if one.deleted_at is not None and one.merged_into_id is not None and one.key
    }
    if not graves:
        return {}
    winners = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_({one.merged_into_id for one in graves.values()}),
                ObjectInstance.type_id == object_type.id,
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }
    out: dict[uuid.UUID, ObjectInstance] = {}
    for grave_id, grave in graves.items():
        winner = winners.get(grave.merged_into_id) if grave.merged_into_id else None
        if winner is not None and winner.key == grave.key:
            out[grave_id] = winner
    return out


def _without_same_key_graves(
    twins: dict[uuid.UUID, ObjectInstance],
    rows: list[ObjectInstance],
    since: datetime | None,
) -> list[ObjectInstance]:
    """쪽의 행 — 같은 `key` 의 이긴 쪽이 있는 무덤(`_same_key_winners`)은 **빼고**, 이긴
    쪽이 이 흐름에 안 오면 그 자리에 이긴 쪽의 지금 행을 한 번만 둔다.

    이긴 쪽은 진 쪽의 빈 칸을 채우면(병합) 함께 바뀌어 같은 `since` 의 흐름에 따로 온다 —
    그때 무덤 자리에도 이긴 쪽을 두면 **같은 행이 두 번** 갔고(같은 쪽이면 한 쪽 안에서),
    형제 SP 의 받기는 「같은 식별자가 N행에도 있습니다」 로 그 조각을 거절해 시계가 영영 안
    움직였다(2026-11-28 검토). 그래서 이긴 쪽이 이 쪽에 있거나 `since` 뒤에 바뀌었으면(이
    흐름의 어딘가에 온다) 무덤만 뺀다. 이긴 쪽이 안 바뀌었으면 이 흐름에 오지 않으므로 무덤
    자리에 한 번 둔다 — 같은 이긴 쪽을 가리키는 무덤이 여럿이어도 한 번."""
    present = {one.id for one in rows}
    placed: set[uuid.UUID] = set()
    out: list[ObjectInstance] = []
    for one in rows:
        winner = twins.get(one.id)
        if winner is None:
            out.append(one)
            continue
        coming = since is not None and winner.updated_at > since
        if winner.id in present or winner.id in placed or coming:
            continue
        placed.add(winner.id)
        out.append(winner)
    return out


def _gone_out(row: ObjectInstance) -> CoreRowOut:
    """더 이상 안 보이는 객체의 무덤 — 받는 쪽이 제 행을 찾을 식별자만. 옮겨 간 뒤의 이름 ·
    칸은 그 자격이 볼 수 없는 것이라 싣지 않는다."""
    key = row.key or row.label
    return CoreRowOut(
        key=key,
        label=key,
        status=row.status,
        updated_at=_stamp(row.updated_at) or "",
        deleted=True,
        hidden=True,
        renamed_from=key_history.latest(row),
        previous_keys=[x for x in (row.previous_keys or []) if x and x != row.key],
        properties={},
    )


def _open_end(
    slugs: list[str] | None, open_slugs: set[str], ends: Ends
) -> list[CoreRelationEndOut] | None:
    """관계 종류의 한쪽 끝 → 그 끝의 **약속**(적힌 것과 거기 설 수 있는 열린 타입). 못 열면
    None.

    - 끝을 안 적었으면(NULL = 제약 없음) 못 연다 — 무엇이 올지 우리도 모르는 선을 밖으로
      내보낼 수는 없다.
    - 적힌 **타입**이 하나라도 안 열렸으면 못 연다(예전 그대로). 타입 목록은 종류를 고쳐야만
      바뀌는 약속이라, 일부만 연 채로 내보내면 그 약속의 반쪽만 나간다.
    - **인터페이스**는 구현한 타입 중 **열린 것만** 그 끝에 선다(선마다 끝 객체의 타입을 본다
      — `relations`). 구현 타입이 **전부** 열려야 열리게 하면, 누가 새 타입에 그 인터페이스를
      구현하는 순간 그 종류가 바깥에서 통째로 닫히고, 그 일은 화면 어디에도 안 적힌다
      (2026-10-08 — 그 전에는 끝이 인터페이스면 아예 안 열어, 허브 → 쌍둥이에서 그 선이
      통째로 빠졌다).
    - 그 끝에 설 열린 타입이 하나도 없으면 못 연다 — 나갈 선이 없는 약속은 헛말이다.
    """
    if not slugs:
        return None
    out: list[CoreRelationEndOut] = []
    for one in slugs:
        if one in ends.interfaces:
            opened = sorted(slug for slug in ends.types_of([one]) if slug in open_slugs)
            out.append(CoreRelationEndOut(slug=one, interface=True, types=opened))
        elif one in open_slugs:
            out.append(CoreRelationEndOut(slug=one, types=[one]))
        else:
            return None
    if not any(end.types for end in out):
        return None
    return out


def open_relation_kinds(
    db: Session,
    object_type: ObjectType,
    open_slugs: set[str],
    ends: Ends | None = None,
    *,
    renamed: Renames | None = None,
) -> list[CoreRelationKindOut]:
    """이 타입에서 **출발하는, 양끝을 열 수 있는** 관계 종류와 그 약속(`_open_end`).

    한쪽 끝을 못 열면 보내지 않는다 — 받는 쪽은 찾을 수 없는 끝점을 쥐게 되고, 그것은
    「우리 쪽 데이터가 이상하다」 로 읽힌다. 끝에 **인터페이스**를 적은 종류는 구현한 타입 중
    열린 것이 있으면 열고, 선마다 끝 객체의 타입이 열렸는지 본다(`relations`).

    `ends` 는 타입 · 인터페이스를 펴는 표(`interfaces.load_ends`) — 카탈로그는 타입마다 이것을
    부르므로 한 번 읽어 넘긴다. `renamed` 를 주면 종류마다 옛 slug 를 싣는다(카탈로그,
    ADR 0108).
    """
    ends = ends if ends is not None else load_ends(db)
    out: list[CoreRelationKindOut] = []
    for kind in db.scalars(select(RelationType).order_by(RelationType.slug)):
        if not kind.is_active:
            continue
        src = _open_end(kind.src_type_slugs, open_slugs, ends)
        dst = _open_end(kind.dst_type_slugs, open_slugs, ends)
        if src is None or dst is None:
            continue
        if not any(object_type.slug in end.types for end in src):
            continue
        out.append(
            CoreRelationKindOut(
                slug=kind.slug,
                label=kind.label,
                src=src,
                dst=dst,
                effectivity=bool(kind.effectivity),
                quantity_key=kind.quantity_key or "",
                lineage_source=kind.lineage_source or "",
                previous_slugs=renamed.of("relation", kind.id, kind.slug) if renamed else [],
            )
        )
    return out


def _kind_mark(kind: CoreRelationKindOut) -> str:
    """판(`revision`)에 싣는 관계 종류 하나 — 끝이 타입뿐이면 slug 그대로(예전 판과 같은 값),
    **끝에 인터페이스가 있으면 도착에 설 수 있는 열린 타입까지.** 구현한 타입이 하나 더
    열리거나 구현을 해제하면 `dst_type` 에 올 수 있는 것이 달라지는데, 판이 그대로면 받는 쪽은
    「구조가 그대로다」 로 읽는다."""
    # 유효 기간을 켜면 선에 기간 칸이 실린다 — 구조가 바뀐 것이라 판에 든다(끈 종류는 예전
    # 값 그대로, ADR 0039).
    slug = f"{kind.slug}@period" if kind.effectivity else kind.slug
    # 옛 slug(ADR 0108)도 — 바뀐 적 없는 종류는 예전 값 그대로.
    slug += _was(kind.previous_slugs)
    if not any(end.interface for end in kind.src + kind.dst):
        return slug
    dst = sorted({one for end in kind.dst for one in end.types})
    return f"{slug}>{'/'.join(dst)}"


def relations(
    db: Session,
    user: User,
    object_type: ObjectType,
    *,
    since: datetime | None,
    cursor: str | None,
    limit: int,
    shape: str = "core",
) -> CoreRelationPageOut:
    """이 타입에서 출발하는 선 — **바뀐 것과 끊긴 것**을 한 흐름으로.

    객체 쪽과 같은 규칙이다(`since` · `next` · `as_of`, 시계는 DB 것). 끊긴 선은 무덤
    (`object_relation_tombstones`)에서 온다 — 선은 행을 정말 지우기 때문이다. 둘을 시각으로
    한 줄에 세워 보내므로, 받는 쪽은 **온 차례대로 적용하면** 마지막 상태가 맞는다.

    **양 끝이 모두 보이는 선만** 나간다 — 출발점만 보고 도착점의 부서를 안 봤더니 못 보는
    부서 객체의 식별자가 `dst` 로 샜다(2026-10-08).

    **도착 객체의 타입이 열린 선만** 나간다 — 끝이 인터페이스인 종류는 구현한 타입 중 안 열린
    것의 객체도 잇는다. 그 선을 보내면 받는 쪽이 못 찾는 끝점을 쥔다(무덤도 같은 규칙 — 받은
    적 없는 선을 끊으라고 할 이유가 없다).

    ## 오늘 유효한 선만(ADR 0039)

    받는 쪽은 선을 `(src, relation, dst, dst_type)` 하나로 쥔다 — 그래서 **오늘 유효한 선만**
    보낸다(기간이 겹치지 않으므로 같은 두 객체 사이에 하나다). 선마다 기간(`valid_from` ·
    `valid_to`)을 싣는다. 흐름에 드는 일은 셋이다 — 선이 바뀜(`updated_at`), 끊김(무덤),
    **유효 기간의 경계일이 지남**(그날 0시를 시각으로). 무엇이 들었든 그 선의 **지금 상태**를
    보낸다: 오늘 유효한 같은 선이 있으면 그 선을, 없으면 `deleted` 를. 지난 선을 고치거나 지운
    일, 앞으로의 선을 만든 일도 그래서 받는 쪽의 선을 흔들지 않는다(지금 상태 그대로가 온다).

    ## `shape="sp"` — 기간 전부, 쌍으로(ADR 0055)

    형제 SP 는 기간이 다른 같은 선을 여럿 쥘 수 있다(BOM 의 「3월 1일부터 A1 → A2」). 그쪽에는
    오늘 유효한 선만으로는 지난 구성 · 앞으로의 구성이 사라진다 — 그래서 기준정보는 묶음으로만
    온전히 갔다. 이 모양은 일이 든 **`(src, relation, dst, dst_type)` 쌍마다 그 쌍의 기간
    전부**(`periods`, 계보 고정 포함)를 보낸다. 받는 쪽은 그 쌍을 목록대로 맞춘다 — 기간을 고친
    일 · 끊은 일 · 다시 이은 일이 다 「그 쌍의 지금 목록」 하나로 온다. 경계일이 지나는 일은
    없다(기간이 바뀐 것이 아니다 — 받는 쪽이 그날의 선을 스스로 고른다).
    """
    started = _cursor(cursor)[2] if cursor else None
    now = watermark(db)
    as_of = min(started, now) if started is not None else now
    opened_types = core_types(db)
    open_slugs = {one.slug for one in opened_types}
    open_ids = [one.id for one in opened_types]
    kinds = open_relation_kinds(db, object_type, open_slugs)
    if not kinds:
        return CoreRelationPageOut(
            type_slug=object_type.slug, as_of=_stamp(as_of), since=_stamp(since), items=[]
        )
    horizon = now - timedelta(days=get_settings().tombstone_ttl_days)
    if since is not None and since < horizon:
        # **모른다고 말한다.** 그 시각 이후에 끊긴 선 중 일부는 이미 정리됐다(무덤은 한동안만
        # 들고 있다). 빈 쪽을 주면 받는 쪽은 「바뀐 것 없음」 으로 읽고 끊긴 선을 영영 들고
        # 있는다 — 그것이 가장 나쁜 답이다.
        return CoreRelationPageOut(
            type_slug=object_type.slug,
            as_of=None,
            since=_stamp(since),
            items=[],
            reset=True,
            reset_reason=(
                f"{get_settings().tombstone_ttl_days}일보다 오래된 시점부터는 "
                "끊긴 선을 알려 줄 수 없습니다 — `since` 를 비우고 처음부터 받으세요."
            ),
        )
    slugs = [one.slug for one in kinds]
    today = edges.today()
    rel = ObjectRelation
    visible = visible_owner_clause(user, ObjectInstance.owner_workspace_id)
    src = ObjectInstance
    dst = aliased(ObjectInstance)
    reachable = visible_owner_clause(user, dst.owner_workspace_id)

    def edge_events(at: Any, *where: Any) -> Any:
        """선에서 오는 일 — 출발점이 이 타입인 것만, 양 끝이 보이는 부서의 것만(객체 쪽과 같은
        규칙), **양 끝이 살아 있는 것만**(도착이 지워진 선을 보내면 처음 받는 쪽은 받은 적 없는
        key 를 끝으로 쥔다. 지운 객체의 선은 무덤 없이 빠지고, 받는 쪽이 객체 무덤을 보고
        끊는다 — 지침서 §4.2)."""
        return (
            select(rel.id.label("id"), at.label("at"), literal(False).label("gone"))
            .join(src, src.id == rel.src_object_id)
            .join(dst, dst.id == rel.dst_object_id)
            .where(
                rel.relation.in_(slugs),
                src.type_id == object_type.id,
                src.deleted_at.is_(None),
                dst.deleted_at.is_(None),
                dst.type_id.in_(open_ids),
                visible,
                reachable,
                *where,
            )
        )

    sets = shape == "sp"
    streams: list[Any] = []
    if since is None:
        # 처음 받는 쪽 — 오늘 유효한 선 전부(`sp` 면 기간을 가리지 않고 전부).
        streams.append(
            edge_events(rel.updated_at)
            if sets
            else edge_events(rel.updated_at, edges.alive(rel, today))
        )
    else:
        streams.append(edge_events(rel.updated_at, rel.updated_at > since))
        # **무덤도 출발 타입으로 거른다.** 안 그러면 같은 관계 종류를 쓰는 다른 타입의 끊긴
        # 선이 섞여 오고, 받는 쪽은 제 것이 아닌 선을 끊으려다 「없다」 만 본다. 처음 받는
        # 쪽에는 무덤을 보내지 않는다 — 없던 선을 끊으라고 할 이유가 없다.
        grave = ObjectRelationTombstone
        streams.append(
            select(
                grave.id.label("id"),
                grave.removed_at.label("at"),
                literal(True).label("gone"),
            )
            .join(src, src.id == grave.src_object_id)
            .join(dst, dst.id == grave.dst_object_id)
            .where(
                grave.relation.in_(slugs),
                src.type_id == object_type.id,
                dst.type_id.in_(open_ids),
                visible,
                reachable,
                grave.removed_at > since,
            )
        )
        # 유효 기간의 경계일이 (지난번, 오늘] 에 든 선 — 그날 0시가 그 일의 시각이다. 선도
        # 기록도 안 바뀌어 `updated_at` 으로는 안 보인다.
        after = since.astimezone().date()
        if after < today and not sets:
            for column in (rel.valid_from, rel.valid_to):
                streams.append(
                    edge_events(
                        cast(column, DateTime(timezone=True)),
                        column > after,
                        column <= today,
                    )
                )

    # **쪽 넘김은 SQL 이 한다.** 예전에는 둘을 전부 읽어 파이썬에서 세웠다 — 쪽을 넘길
    # 때마다 처음부터 다시 읽는 셈이라, 선이 몇만이면 마지막 쪽이 가장 느렸다.
    stream = union_all(*streams).subquery()
    ordered = select(stream).order_by(stream.c.at, stream.c.id)
    if cursor:
        mark, last, _ = _cursor(cursor)
        # 객체 쪽과 같이 **행 비교로** — OR 로 쓰면 깊은 쪽일수록 처음부터 다시 훑는다.
        ordered = ordered.where(
            tuple_(stream.c.at, stream.c.id) > tuple_(literal(mark), literal(last))
        )
    picked = db.execute(ordered.limit(limit + 1)).all()
    more = len(picked) > limit
    picked = picked[:limit]

    rows_by_id: dict[uuid.UUID, Any] = {}
    live_ids = [one.id for one in picked if not one.gone]
    grave_ids = [one.id for one in picked if one.gone]
    if live_ids:
        rows_by_id.update(
            {one.id: one for one in db.scalars(select(rel).where(rel.id.in_(live_ids)))}
        )
    if grave_ids:
        rows_by_id.update(
            {
                one.id: one
                for one in db.scalars(
                    select(ObjectRelationTombstone).where(
                        ObjectRelationTombstone.id.in_(grave_ids)
                    )
                )
            }
        )
    marks: list[tuple[datetime, uuid.UUID, Any]] = [
        (one.at, one.id, rows_by_id[one.id]) for one in picked if one.id in rows_by_id
    ]
    # 일마다 그 선의 **지금 상태** — 오늘 유효한 같은 선(같은 두 객체 · 같은 종류)이 있나.
    # `sp` 면 그 쌍의 기간 전부.
    triples = {(row.src_object_id, row.relation, row.dst_object_id) for _, _, row in marks}
    current: dict[tuple[uuid.UUID, str, uuid.UUID], ObjectRelation] = {}
    every: dict[tuple[uuid.UUID, str, uuid.UUID], list[ObjectRelation]] = {}
    if triples:
        for one in db.scalars(
            select(rel)
            .where(
                tuple_(rel.src_object_id, rel.relation, rel.dst_object_id).in_(list(triples)),
                *([] if sets else [edges.alive(rel, today)]),
            )
            .order_by(rel.valid_from.nulls_first(), rel.id)
        ):
            triple = (one.src_object_id, one.relation, one.dst_object_id)
            current[triple] = one
            every.setdefault(triple, []).append(one)
    # 선에 붙은 참조 칸은 상대의 `key` 로 — 받는 쪽의 uuid 는 우리 것과 다르다.
    kind_defs = {
        one.slug: relation_defs(db, one)
        for one in db.scalars(select(RelationType).where(RelationType.slug.in_(slugs)))
    }
    shown_edges = [one for group in every.values() for one in group]
    edge_refs = _ref_keys(
        db,
        user,
        [one for group in kind_defs.values() for one in group],
        [one.properties or {} for one in shown_edges],
    )
    pins = (
        lineage.pin_states(db, [one.id for one in shown_edges if one.pinned_at is not None])
        if sets
        else {}
    )

    def values_of(edge: ObjectRelation) -> dict[str, Any]:
        return _properties_out(
            edge.properties or {}, kind_defs.get(edge.relation, []), edge_refs
        )

    def period_of(edge: ObjectRelation) -> CorePeriodOut:
        pinned = pins.get(edge.id)
        return CorePeriodOut(
            valid_from=_day(edge.valid_from),
            valid_to=_day(edge.valid_to),
            evidence_note=edge.evidence_note or "",
            properties=values_of(edge),
            pinned_revision=edge.pinned_revision if pinned is not None else None,
            pinned_at=_stamp(edge.pinned_at) if pinned is not None else None,
            pinned_stale=bool(pinned is not None and pinned.stale),
        )

    wanted: set[uuid.UUID] = set()
    for _, _, row in marks:
        wanted.add(row.src_object_id)
        wanted.add(row.dst_object_id)
    ends = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(ObjectInstance.id.in_(wanted or {uuid.uuid4()}))
        )
    }
    type_slugs = {
        one.id: one.slug
        for one in db.scalars(
            select(ObjectType).where(
                ObjectType.id.in_({one.type_id for one in ends.values()} or {uuid.uuid4()})
            )
        )
    }
    items: list[CoreRelationOut] = []
    #: `sp` 는 쌍마다 한 줄 — 한 쪽 안에서 같은 쌍의 일이 여럿이면 마지막 일의 자리에 선다.
    last_of = {
        (row.src_object_id, row.relation, row.dst_object_id): index
        for index, (_, _, row) in enumerate(marks)
    }
    for index, (when, _, row) in enumerate(marks):
        start, end = ends.get(row.src_object_id), ends.get(row.dst_object_id)
        if start is None or end is None:
            # 끝점까지 정말 사라진 줄 — 그 객체의 무덤이 이미 그것을 말한다.
            continue
        triple = (row.src_object_id, row.relation, row.dst_object_id)
        if sets:
            if last_of[triple] != index:
                continue
            periods = [period_of(one) for one in every.get(triple, [])]
            items.append(
                CoreRelationOut(
                    src=start.key or start.label,
                    relation=row.relation,
                    dst=end.key or end.label,
                    dst_type=type_slugs.get(end.type_id, ""),
                    updated_at=_stamp(when) or "",
                    deleted=not periods,
                    periods=periods,
                )
            )
            continue
        live = current.get(triple)
        items.append(
            CoreRelationOut(
                src=start.key or start.label,
                relation=row.relation,
                dst=end.key or end.label,
                dst_type=type_slugs.get(end.type_id, ""),
                evidence_note="" if live is None else (live.evidence_note or ""),
                properties={} if live is None else values_of(live),
                valid_from=_day(live.valid_from) if live is not None else None,
                valid_to=_day(live.valid_to) if live is not None else None,
                updated_at=_stamp(when) or "",
                deleted=live is None,
            )
        )
    last_mark = marks[-1] if marks else None
    return CoreRelationPageOut(
        type_slug=object_type.slug,
        # 객체 쪽과 같이 **첫 쪽의 시계**(`_cursor`).
        as_of=None if more else _stamp(as_of),
        since=_stamp(since),
        next=(_next_cursor(last_mark[0], last_mark[1], as_of) if more and last_mark else None),
        items=items,
    )


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _aliases_of(human: dict[uuid.UUID, list[str]], row: ObjectInstance) -> dict[str, Any]:
    """다른 이름들 — 받는 쪽이 제 데이터와 맞춰 볼 때 쓴다. 없으면 키를 안 만든다."""
    names = human.get(row.id) or []
    return {"aliases": names} if names else {}


def _merged_keys(db: Session, user: User, rows: list[ObjectInstance]) -> dict[uuid.UUID, str]:
    """합쳐진 것의 이긴 쪽 `key` — **보이는 것만**(참조 칸과 같은 규칙, `_ref_keys`)."""
    wanted = {one.merged_into_id for one in rows if one.merged_into_id}
    if not wanted:
        return {}
    return {
        one.id: one.key or one.label
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(wanted),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }


def status(db: Session, user: User, *, base: str, limit: int = 20) -> CoreStatusOut:
    """관리 화면이 읽는 한 판 — 연 것 · 읽을 수 있는 자격 · 최근에 받아 간 기록.

    **이 응답은 `/api/core` 아래에 두지 않는다.** 그 아래는 좁은 토큰(`core:read`)이 읽을 수
    있어서, 여기에 두면 받아 가는 쪽이 **다른 연동의 이름까지** 보게 된다.
    """
    from app.modules.audit.models import AuditEntry

    # `seq` 로 거꾸로 — `created_at` 은 트랜잭션 시작 시각이라 한 번에 남은 여러 줄이 같다.
    rows = db.scalars(
        select(AuditEntry)
        .where(AuditEntry.action == "core.pull")
        .order_by(AuditEntry.seq.desc())
        .limit(limit)
    )
    return CoreStatusOut(
        types=catalog(db, user, base=base).types,
        consumers=consumers(db),
        recent=[
            CorePullOut(
                at=one.created_at,
                actor=one.actor_label,
                token=one.actor_token,
                type_slug=one.target_label,
                rows=int((one.changes or {}).get("rows") or 0),
                since=str((one.changes or {}).get("since") or ""),
            )
            for one in rows
        ],
        base=base,
        withheld_relations=withheld_relations(db),
        withheld_references=withheld_references(db),
        # **받아 가는 쪽이 지금 어디까지 볼 수 있나.** 긴 적재가 도는 동안 커지고 끝나면
        # 0 으로 돌아온다 — 줄지 않으면 열어 두고 잊은 세션이 있다는 뜻이다.
        watermark_lag_seconds=max(
            0,
            int(
                (
                    (db.scalar(select(func.clock_timestamp())) or datetime.now(UTC))
                    - watermark(db)
                ).total_seconds()
            ),
        ),
    )


def withheld_relations(db: Session) -> list[CoreWithheldRelationOut]:
    """공개 타입에 닿지만 **바깥에 안 나가는** 관계 종류 — 이유와 공개하면 나가는 타입.

    카탈로그(`relation_kinds`)는 나가는 것만 말한다. 끝에 적힌 타입 하나를 공개하지 않아 관계
    종류가 통째로 빠져도 그 사실은 어디에도 안 적혀, 받는 쪽은 「그런 관계가 없다」 로 읽고
    공개한 쪽은 보냈다고 여긴다(2026-10-14 사용자 질문 — 「관계까지 모두 보내지고 있나」).

    공개 타입에 안 닿는 종류(양끝이 모두 비공개)는 싣지 않는다 — 빠지는 게 당연하다. 끝을 안
    적은 종류는 공개 타입 객체에 닿는 선이 있을 때만 싣는다. 판정은 `open_relation_kinds` 와
    같은 함수(`_open_end`)가 한다 — 두 벌의 규칙을 두지 않는다.
    """
    opened = core_types(db)
    open_slugs = {one.slug for one in opened}
    if not open_slugs:
        return []
    open_ids = [one.id for one in opened]
    ends = load_ends(db)
    found: list[tuple[RelationType, str, list[str], bool]] = []
    openable: list[str] = []
    for kind in db.scalars(
        select(RelationType)
        .where(RelationType.is_active.is_(True))
        .order_by(RelationType.slug)
    ):
        declared = [*(kind.src_type_slugs or []), *(kind.dst_type_slugs or [])]
        reach = ends.types_of(declared)
        touches = any(one in open_slugs for one in reach)
        if not kind.src_type_slugs or not kind.dst_type_slugs:
            found.append((kind, "unconstrained", [], touches))
            continue
        src = _open_end(kind.src_type_slugs, open_slugs, ends)
        dst = _open_end(kind.dst_type_slugs, open_slugs, ends)
        missing = list(dict.fromkeys(one for one in reach if one not in open_slugs))
        if src is not None and dst is not None:
            openable.append(kind.slug)
            if missing:
                found.append((kind, "partial", missing, touches))
            continue
        closed = [
            one for one in declared if one not in ends.interfaces and one not in open_slugs
        ]
        if closed:
            found.append((kind, "closed_types", list(dict.fromkeys(closed)), touches))
        else:
            found.append((kind, "no_open_implementer", missing, touches))
    if not found:
        return []

    # **빠지는 선을 센다** — 공개 타입 객체에 닿는데 안 나가는 것. 나가는 종류(`partial`)는
    # 양끝이 모두 공개 타입인 선이 나가므로 그것을 뺀다.
    start, end = aliased(ObjectInstance), aliased(ObjectInstance)
    sent = and_(
        ObjectRelation.relation.in_(openable),
        start.type_id.in_(open_ids),
        end.type_id.in_(open_ids),
    )
    counts: dict[str, int] = {
        relation: total
        for relation, total in db.execute(
            select(ObjectRelation.relation, func.count())
            .join(start, start.id == ObjectRelation.src_object_id)
            .join(end, end.id == ObjectRelation.dst_object_id)
            .where(
                ObjectRelation.relation.in_([kind.slug for kind, *_ in found]),
                start.deleted_at.is_(None),
                end.deleted_at.is_(None),
                or_(start.type_id.in_(open_ids), end.type_id.in_(open_ids)),
                ~sent,
                # 창구는 오늘 유효한 선만 보낸다(ADR 0039) — 빠지는 수도 같은 것을 센다.
                edges.alive(ObjectRelation, edges.today()),
            )
            .group_by(ObjectRelation.relation)
        )
    }
    return [
        CoreWithheldRelationOut(
            slug=kind.slug,
            label=kind.label,
            reason=reason,
            missing=missing,
            missing_labels=[ends.labels.get(one, one) for one in missing],
            edges=counts.get(kind.slug, 0),
        )
        for kind, reason, missing, touches in found
        if touches or counts.get(kind.slug, 0)
    ]


def withheld_references(db: Session) -> list[CoreWithheldReferenceOut]:
    """공개 타입의 참조 속성 중 **공개 안 한 타입을 가리키는 것.**

    값(상대의 식별자)은 행에 실려 나가지만, 받는 쪽은 그 상대를 받아 올 창구가 없다 — 식별자만
    쥔 채 무엇인지 모른다. 대상이 인터페이스면 그 구현 타입 중 공개 안 한 것을 적는다."""
    opened = core_types(db)
    open_slugs = {one.slug for one in opened}
    ends = load_ends(db)
    out: list[CoreWithheldReferenceOut] = []
    for object_type in opened:
        for definition in _shown_defs(db, object_type):
            target = definition.ref_type_slug
            if definition.data_type != "object_ref" or not target:
                continue
            missing = [one for one in ends.types_of([target]) if one not in open_slugs]
            if not missing:
                continue
            out.append(
                CoreWithheldReferenceOut(
                    type_slug=object_type.slug,
                    type_label=object_type.label,
                    key=definition.key,
                    label=definition.label,
                    ref_type_slug=target,
                    ref_type_label=ends.labels.get(target, target),
                    missing=missing,
                )
            )
    return out


# --- 연동 키트 --------------------------------------------------------------------
#
# 수신 측이 코드를 작성하지 못하는 경우가 많다. 그때 「개발해 주십시오」 는 대화를 몇 달
# 늘리지만, 「이것을 실행하십시오」 는 그날 끝난다. 그래서 **주소와 공개 타입을 채워 넣은**
# 한 벌을 우리가 만들어 준다 — 수신 측이 고치는 것은 토큰 한 줄이다.

#: 키트 파일이 있는 자리. 패키지 안에 두어 배포본에 항상 포함된다.
KIT_DIR = Path(__file__).resolve().parent / "kit"

#: zip 에 담을 파일과 그 안에서의 이름. 받는 쪽은 대개 이것을 **자기 AI 코딩 도우미에게**
#: 준다 — 사람용 안내 · AI 용 지시서 · 정답 구현 · 시험장(가짜 SP)이 한 벌이다.
KIT_FILES = (
    "00-START-HERE.md",
    "01-AI-GUIDE.md",
    "UPGRADE.md",
    "CHANGES.md",
    "README.md",
    "config.example.ini",
    "sp_core_pull.py",
    "check.sh",
    "testbed/fake_sp.py",
    "testbed/compare.py",
    "testbed/dump_reference.py",
)


#: 키트에 함께 넣는 **한 파일 API 문서** — 그 설치의 명세에서 코어 창구만 추린다(ADR 0116).
#: 파일로 두지 않고 그때 만든다: 서버가 칸을 더하면 다음에 받는 키트의 문서가 저절로 따라온다.
KIT_API_DOC = "API-문서.html"


def _core_path(path: str) -> bool:
    return path in ("/api/health", "/api/core") or path.startswith("/api/core/")


def kit_api_doc(spec: dict[str, Any], *, api_root: str, system_name: str) -> str:
    """코어 창구의 연산 · 칸 · 토큰 범위 — 키트의 수신 스크립트가 부르는 것만."""
    lead = (
        "이 키트의 수신 스크립트(`sp_core_pull.py`)가 부르는 연산이다. 주소는 "
        f"`{api_root}` 아래다 — 아래 경로의 `/api` 가 그 자리. 토큰은 `core:read` 하나면 "
        "된다(공개 측 관리자가 시스템마다 발급한다). 받는 규칙(쪽 넘기기 · `since` · 지운 "
        "행)은 `01-AI-GUIDE.md` §5 가 정본이다."
    )
    return api_reference.render(
        spec,
        title=f"{system_name} 코어 API",
        version=version.current(),
        keep=_core_path,
        lead=lead,
    )


def kit_version() -> str:
    """키트의 판 — **수신 스크립트가 정본이다.** 안내서에 따로 적으면 둘이 어긋난다."""
    text = (KIT_DIR / "sp_core_pull.py").read_text(encoding="utf-8")
    found = re.search(r'^KIT_VERSION = "([^"]+)"', text, re.MULTILINE)
    return found.group(1) if found else "unknown"


def kit_zip(
    db: Session, user: User, *, base: str, spec: dict[str, Any] | None = None
) -> bytes:
    """연동 키트 한 벌 — **주소와 공개 타입이 이미 채워진 상태로.**

    비워 두고 「여기에 주소를 적으십시오」 라고 하면, 수신 측은 그 주소를 메일에서 찾아
    옮겨 적다가 오타를 낸다. 우리가 아는 값은 우리가 채운다. `spec`(그 설치의 명세)을 주면
    코어 창구만 추린 API 문서(`KIT_API_DOC`)를 함께 넣는다.
    """
    catalog_out = catalog(db, user, base=base)
    slugs = [one.slug for one in catalog_out.types]
    # **키트가 쓰는 것은 API 루트다**(`…/api`). 클라이언트가 `{base}/core/<타입>` 으로
    # 조립하므로 여기에 창구 주소(`…/api/core`)를 넣으면 `/core/core/…` 가 된다 — 실측으로
    # 그렇게 나왔다.
    api_root = base[: -len("/core")] if base.endswith("/core") else base
    fill = {
        "{BASE}": api_root,
        "{SYSTEM}": catalog_out.system,
        "{SYSTEM_NAME}": get_settings().app_name,
        "{REVISION}": catalog_out.revision,
        "{KIT_VERSION}": kit_version(),
        "{AT}": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "{TYPES}": ", ".join(slugs),
        "{TYPES_LONG}": (
            ", ".join(
                f"{one.label}(`{one.slug}`, {one.count:,}건)" for one in catalog_out.types
            )
            or "없음 — 공개된 타입이 없습니다"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name in KIT_FILES:
            text = (KIT_DIR / name).read_text(encoding="utf-8")
            # 스크립트는 채우지 않는다 — 주소는 config.ini 가 들고, f-문자열의 `{KIT_VERSION}`
            # 같은 이름이 자리표시와 겹친다.
            if not name.endswith(".py"):
                for token, value in fill.items():
                    text = text.replace(token, value)
            info = zipfile.ZipInfo(f"sp-core-client/{name}")
            # 실행 권한을 살려 둔다 — 풀자마자 `./check.sh` 가 되게.
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            bundle.writestr(info, text)
        if spec is not None:
            # 자리표시를 채우지 않는다 — 명세의 글(`{type_slug}` 같은 경로 틀)이 겹친다.
            page = kit_api_doc(spec, api_root=api_root, system_name=fill["{SYSTEM_NAME}"])
            info = zipfile.ZipInfo(f"sp-core-client/{KIT_API_DOC}")
            info.external_attr = 0o644 << 16
            bundle.writestr(info, page)
    return buffer.getvalue()
