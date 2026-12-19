"""일괄 — 파일로 넣고, 파일로 뺀다.

사람은 폼으로 한 건을 만들고, 현실의 데이터는 엑셀에 300건이 있다. 그 사이의 길이
이것이다. 정의 가져오기(`ontology/importer.py`)와 같은 무늬를 쓴다:

    1. 계획 먼저   `apply=False` 면 아무것도 안 바꾸고 행마다 무엇이 될지 돌려준다
    2. 전부 아니면 무   한 행이라도 틀리면 **아무것도 안 넣는다** — 반쯤 들어간 파일은
                        어디까지 들어갔는지를 사람이 챙겨야 하고, 아무도 안 챙긴다
    3. 부분 수정 규칙   파일에 없는 열은 안 건드리고, 빈 칸은 「안 보냄」 이다.
                        비우려면 `\\null` 을 적는다. 안 그러면 열 하나 빠진 파일로
                        300개 속성이 날아가고, 그 손실은 올린 사람 눈에 안 보인다

## 행의 모양

고정 열은 `id` · `key` · `label` · `description` · `status` · `valid_from_year` ·
`valid_to_year`. 나머지 열은 속성 **키**다(정의의 라벨로 적어도 받는다 — 겹치지
않을 때만). 여러 값은 `;` 로 가르고, 참조는 상대의 **식별자**(없으면 이름)로 적는다.
이름이 둘 이상에 맞으면 짐작하지 않고 거절한다.

## 어느 행이 어느 객체인가

`id` 가 있으면 그것. 없으면 타입이 식별자를 쓰고 `key` 가 있으면 그것. 둘 다 없으면
새로 만든다. 그래서 같은 파일을 두 번 올려도 두 벌이 안 된다(upsert).
"""

from __future__ import annotations

import contextlib
import csv
import io
import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, cast

from sqlalchemy import Table, and_, func, or_, select, true
from sqlalchemy.orm import Session, load_only

from app.modules.accounts.models import User
from app.modules.bundles import journal
from app.modules.flows import services as flow_services
from app.modules.objects import (
    aliases,
    edges,
    humanedits,
    keylock,
    lineage,
    links,
    system,
    uniqueindex,
)
from app.modules.objects import keys as key_history
from app.modules.objects import relations as rel
from app.modules.objects.models import (
    OBJECT_STATUSES,
    ObjectAlias,
    ObjectInstance,
    ObjectLink,
    ObjectRelation,
)
from app.modules.objects.services import (
    audit_state,
    normalize_key,
    patched_properties,
    properties_of,
    require_key_free,
    require_label_fits,
    require_no_nul,
    stored_text,
)
from app.modules.ontology import conversion, interfaces, managed
from app.modules.ontology.models import DETACHED_KINDS, ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import InvalidValue, validate_properties
from app.shared import audit, copyin, tabular, viewlimits
from app.shared.batches import any_of, chunks
from app.shared.errors import AppError, Conflict, code
from app.shared.permissions import (
    editable_owner_clause,
    require_owner_edit,
    visible_owner_clause,
)
from app.shared.system_sources import SystemRef
from app.shared.text import compare_key

#: 비움 표시. 빈 칸은 「안 보냄」 이라, 지우려면 이것을 적는다.
NULL_MARK = "\\null"
#: 여러 값의 구분자.
MULTI_SEP = ";"
FIXED_COLUMNS = (
    "id",
    "key",
    "label",
    "description",
    "aliases",
    "status",
    "valid_from_year",
    "valid_to_year",
    "renamed_from",
    "previous_keys",
)

RELATION_MODES = ("add", "replace", "replace_type")
"""관계 파일을 **더할지 맞출지.**

    add            기본 — 더하기만 한다(예전 동작)
    replace        파일에 나온 **(출발 객체 · 관계 종류)** 범위에서 파일에 없는 선을 끊는다
    replace_type   파일에 나온 **(출발 타입 · 관계 종류)** 전체에서 끊는다

`replace` 는 파일에서 **통째로 빠진 객체**의 옛 선을 남긴다 — 그 객체가 파일에 없으니
범위에 안 들어온다. 원천에서 그 객체의 선이 다 사라진 경우가 그것이고, 그때는
`replace_type` 이 맞다. **범위가 넓은 만큼 위험도 크다** — 일부만 담은 파일로 돌리면
나머지 전부가 끊긴다. 그래서 기본이 아니고, 계획에 `unlink` 로 먼저 보인다.

원 표면 선(`object_links`)은 어느 쪽도 건드리지 않는다."""

ALIAS_MODES = ("add", "replace")
"""별칭 칸을 **더할지 맞출지.** 기본은 `add` — 다시 적재할 때 사람이 화면에서 붙인 별칭이
조용히 사라지지 않게. 파일을 정본으로 보는 자리(허브 → 쌍둥이)만 `replace` 를 적는다."""
#: 한 파일의 상한. 넘으면 나눠 올린다 — 한 트랜잭션이 너무 커지면 실패했을 때
#: 되돌리는 시간도 그만큼 길어진다.
MAX_ROWS = 5000
"""요청 경로의 행 상한. 워커 경로(`jobs`)는 `max_rows` 로 더 크게 넘긴다 — 이 수는
요청 시간 때문이지 트랜잭션 크기 때문이 아니다."""

#: (단계, 처리한 수, 전체) — 워커가 진행률을 표에 쓴다. 없으면 조용히.
Progress = Callable[[str, int, int], None] | None
PROGRESS_EVERY = 200


def _tick(on_progress: Progress, stage: str, done: int, total: int) -> None:
    if on_progress is not None and (done % PROGRESS_EVERY == 0 or done == total):
        on_progress(stage, done, total)


#: 참/거짓 어휘 · 숫자 해석은 종류 변경과 **한 벌**이다(`ontology/conversion.py`) — 두 벌이면
#: 같은 「1,234」 가 파일로는 거절되고 종류 변경으로는 받아진다.
TRUE_WORDS = conversion.TRUE_WORDS
FALSE_WORDS = conversion.FALSE_WORDS


@dataclass
class RowPlan:
    row: int
    """파일의 몇 번째 행인가(헤더 다음이 1)."""
    action: str
    """`create` · `update` · `unchanged` · `unlink` · `error`.

    `unlink` 는 **파일에 없어 끊을 선**이다 — 파일에서 온 줄이 아니라 `row` 가 0 이다."""
    label: str = ""
    key: str | None = None
    object_id: uuid.UUID | None = None
    changes: list[str] = field(default_factory=list)
    message: str = ""
    skipped: bool = False
    """`skip_missing` 로 **끝점을 못 찾아 건너뛴** 관계 줄 — `action` 은 `unchanged` 다. 부르는
    쪽이 그 줄을 모아 다음에 다시 넣는다(데이터 소스의 「기다리는 선」). 객체 줄이면 **필수
    참조를 못 찾아 건너뛴 줄**이다(`blank_missing` — 데이터 소스가 줄째 기다린다)."""


def _proof(
    evidence: Sequence[dict[str, Any] | None] | None, row: int
) -> dict[str, Any] | None:
    """`row`(1부터) 줄의 근거를 감사 기록에 붙일 꼴로 — `{"_evidence": …}`(ADR 0110)."""
    if not evidence or row < 1 or row > len(evidence):
        return None
    found = evidence[row - 1]
    return {"_evidence": found} if found else None


@dataclass
class Plan:
    rows: list[RowPlan] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    """행과 무관한 오류(모르는 열, 상한 초과). 하나라도 있으면 안 적용한다."""
    index: Any = None
    """계획이 미리 읽은 것(`_Index`) — **적용이 그대로 쓴다.** 밖으로는 안 나간다
    (API 는 `rows` · `errors` · `counts` 만 본다)."""
    deferred: dict[int, list[tuple[str, Any]]] = field(default_factory=dict)
    """줄 → (속성 키, 칸 값) — **이 묶음이 만들 객체**를 가리켜 계획에서 뺀 칸(`pending`).
    부르는 쪽이 객체를 다 넣은 뒤 채운다(데이터 소스의 같은 동기화 참조, ADR 0089)."""
    missed: dict[int, list[tuple[str, Any]]] = field(default_factory=dict)
    """줄 → (속성 키, 칸 값) — 가리키는 것을 **못 찾아 비운** 칸(`blank_missing`). 필수 칸이라
    줄째 건너뛴 것도 여기 있다(`RowPlan.skipped`)."""

    @property
    def counts(self) -> dict[str, int]:
        # 네 가지는 **없어도 0 으로** 온다 — 화면이 「새로 0 · 고침 0」 을 그리려면 키가
        # 있어야 한다. 그 밖의 것(`merge` · `deprecate` 처럼 무덤 단계가 쓰는 말)은 있을
        # 때만 붙는다 — 여기에 다 적어 두면 새 말을 더할 때마다 이 줄을 고쳐야 한다.
        out = {"create": 0, "update": 0, "unchanged": 0, "unlink": 0, "error": 0}
        for one in self.rows:
            out[one.action] = out.get(one.action, 0) + 1
        return out

    @property
    def ok(self) -> bool:
        return not self.errors and self.counts["error"] == 0


# --- 파일 읽기 ----------------------------------------------------------------


def parse_file(name: str, raw: bytes) -> list[dict[str, Any]]:
    """CSV·탭 구분·JSON 을 행 목록으로 — `shared/tabular.py` 가 읽고, 여기서는 오류 코드만
    붙인다."""
    try:
        return tabular.parse_rows(name, raw)
    except tabular.TabularError as caught:
        raise InvalidValue(code("OBJECTS", 40), str(caught)) from None


# --- 값 읽기 -------------------------------------------------------------------


class MissingRef(Exception):
    """가리키는 것을 **못 찾았다** — 그 칸만 비우고 줄에 적기로 했을 때.

    기본은 줄 오류다(전부 아니면 무). 그런데 백필에서는 **한 줄이 묶음 전체를 막는다** —
    PLM 에 없는 모델을 가리키는 행 하나 때문에 수만 줄이 안 들어간다. 별칭이 겹칠 때와 같은
    규칙으로, 그 칸만 비우고 무엇이 빠졌는지 적는다.
    """

    def __init__(self, text: str, label: str) -> None:
        super().__init__(text)
        self.text = text
        self.label = label


class PendingRef(Exception):
    """**이 묶음이 만들 객체**를 가리킨다 — 지금은 없지만 적용할 때 풀린다.

    가벼운 미리 보기(계획만)에서 쓴다. 예전에는 미리 보기가 **적용을 끝까지 돌린 뒤
    되돌렸다** — 그래야 뒤 묶음이 앞 묶음의 객체를 찾는데, 그 때문에 대량 백필은 시간이
    두 배였다(실측). 계획만 볼 때는 「이 묶음이 만든다」 를 아는 것으로 충분하다.
    """

    def __init__(self, text: str, type_slug: str) -> None:
        super().__init__(text)
        self.text = text
        self.type_slug = type_slug


@dataclass(frozen=True)
class RefMatch:
    """글자 하나를 참조 대상에서 찾은 결과 — 하나로 풀림 · 여럿에 맞음 · 못 찾음."""

    kind: str
    """`one` · `many` · `none`."""
    id: str | None = None
    how: str = ""
    """어디로 맞았나 — `key` · `alias` · `label` · `id`(여럿이면 `key` 는 구현 타입 여럿의
    식별자, `label` 은 같은 이름 여럿)."""
    count: int = 0
    """이름이 여럿에 맞을 때 몇 개에."""
    shadowed: bool = False
    """별칭으로 풀렸는데 그 글자가 **다른 객체의 이름**이기도 하다."""


@dataclass
class _RefIndex:
    """한 참조 대상(타입, 또는 인터페이스의 구현 타입 전부)의 식별자 · 별칭 · 이름 → id."""

    by_key: dict[str, uuid.UUID] = field(default_factory=dict)
    by_alias: dict[str, uuid.UUID] = field(default_factory=dict)
    by_label: dict[str, list[uuid.UUID]] = field(default_factory=dict)
    ids: set[str] = field(default_factory=set)
    clashing: set[str] = field(default_factory=set)
    """**두 구현 타입에 같은 식별자**가 있다 — 식별자는 타입마다 따로라 그 글자만으로는 어느
    것인지 정해지지 않는다. 짐작하지 않고 그 줄을 거절한다."""
    lazy: bool = False
    """대상이 **큰 타입**이다(`BIG_TARGET` 넘음) — 통째로 안 읽고, 물은 글자만 채운다
    (`Refs.prefetch`). 위 사전들은 물은 글자에 대해서만 맞다."""
    member_ids: list[uuid.UUID] = field(default_factory=list)
    """나중에 물을 타입들(원 표가 아닌 것)."""
    asked: set[str] = field(default_factory=set)
    """이미 물은 글자."""


#: 이보다 큰 참조 대상은 통째로 안 읽는다 — 넣을 값만 덩어리로 묻는다. 기록이 기록(200만 건)을
#: 가리키면 그 식별자 · 이름을 다 읽어 메모리에 들게 된다.
BIG_TARGET = 100_000

_UUID_SHAPE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class Refs:
    """참조 풀이 — 상대 타입의 식별자·이름을 id 로. 대상마다 한 번만 읽는다.

    대상이 인터페이스면 그것을 구현한 타입 전부에서 찾는다(ADR 0006). 저장할 때의 대상 검사와
    같은 범위다 — 여기서 넓게 찾아 놓고 저장에서 거절하면 사람은 왜 막혔는지 모른다.

    대상이 **큰 타입**(`BIG_TARGET` 넘음)이면 통째로 안 읽는다 — 부르는 쪽이 넣을 값을 모아
    `prefetch` 로 덩어리째 묻고, 묻지 않은 글자가 오면 그것만 묻는다. 판정(`classify`)은 같다.
    """

    def __init__(
        self,
        db: Session,
        user: User | None,
        pending: dict[str, set[str]] | None = None,
        blank_missing: bool = False,
    ) -> None:
        self.db = db
        self.user = user
        """`None` 이면 보이는 범위를 안 건다 — 종류 변경(시스템 관리자 · 허브의 일)만 그렇게
        쓴다."""
        self.pending = pending or {}
        """타입 slug → **이 묶음이 만들 것**의 식별자 · 이름. 계획만 볼 때만 채운다."""
        self.blank_missing = blank_missing
        """참이면 못 찾은 참조를 **줄 오류로 만들지 않고** 그 칸만 비운다(`MissingRef`)."""
        self.notes: list[str] = []
        """줄에 적을 말 — **별칭으로 풀렸는데 그 글자가 다른 객체의 이름이기도** 할 때.
        부르는 쪽이 줄마다 비우고 읽는다(`_plan_row`)."""
        self.blanked_required: list[tuple[str, str]] = []
        self.deferred: list[tuple[str, Any]] = []
        """(속성 키, 칸 값) — 이 묶음이 만들 객체를 가리켜 뺀 칸. 줄마다 비우고 읽는다."""
        self.missed: list[tuple[str, Any]] = []
        """(속성 키, 칸 값) — 못 찾아 비운 칸(필수 칸 포함). 줄마다 비우고 읽는다."""
        """**필수 참조 칸**인데 가리키는 것을 못 찾았다 — (속성 키, 사람이 읽는 말).

        빈 값으로 둘 수 없는 칸이라(「값이 필요합니다」) 비우기로는 안 풀린다. 부르는 쪽이
        그 줄을 건너뛸지(새로 만드는 줄) 그대로 둘지(이미 값이 있는 줄) 정한다."""
        self.cache: dict[str, _RefIndex] = {}
        self._ends: interfaces.Ends | None = None
        self._big: dict[uuid.UUID, bool] = {}

    def _members(self, target: str) -> list[str]:
        """대상이 담는 타입들 — 타입이면 그것 하나, 인터페이스면 구현 타입 전부."""
        if self._ends is None:
            self._ends = interfaces.load_ends(self.db)
        if target in self._ends.interfaces:
            return sorted(self._ends.expand([target]) or ())
        return [target]

    def _load_type(self, type_slug: str) -> _RefIndex:
        out = _RefIndex()
        object_type = self.db.scalar(select(ObjectType).where(ObjectType.slug == type_slug))
        if object_type is not None and system.is_system(object_type):
            # 원 표를 비추는 타입 — 식별자는 그 표의 것(부서 slug · 로그인 아이디).
            for ref in system.source_of(object_type).list_all(self.db):
                out.ids.add(str(ref.id))
                out.by_key[ref.key] = ref.id
                out.by_label.setdefault(ref.label.strip(), []).append(ref.id)
        elif object_type is not None:
            # 칸 셋만 읽는다 — 행 전체(속성 JSONB)를 읽으면 대상이 큰 타입일 때 메모리가 먼저
            # 바닥난다.
            rows = self.db.execute(
                select(ObjectInstance.id, ObjectInstance.key, ObjectInstance.label).where(
                    ObjectInstance.type_id == object_type.id,
                    ObjectInstance.deleted_at.is_(None),
                    self._visible(),
                )
            )
            for row_id, row_key, row_label in rows:
                out.ids.add(str(row_id))
                if row_key:
                    out.by_key[row_key] = row_id
                out.by_label.setdefault(row_label.strip(), []).append(row_id)
            # 별칭·외부 식별자도 식별자처럼 — 「앤시스」 로 적어도 「Ansys」 로 풀린다.
            # **보이는 객체의 별칭만** — 남의 부서 객체의 별칭이 보이는 객체의 이름을
            # 가리고(별칭이 이름보다 먼저 맞는다), 그 뒤 「찾을 수 없습니다: <id>」 로 못 보는
            # 객체의 id 가 샜다(2026-10-08). 이름 풀이(`resolve.by_name`)도 보이는 것 중에서
            # 고른다.
            for norm, hits in aliases.index_of(self.db, object_type).items():
                seen = [one for one in hits if str(one) in out.ids]
                if len(seen) == 1 and norm not in out.by_key:
                    out.by_alias[norm] = seen[0]
        return out

    def _visible(self) -> Any:
        if self.user is None:
            return true()
        return visible_owner_clause(self.user, ObjectInstance.owner_workspace_id)

    def _is_big(self, object_type: ObjectType) -> bool:
        """`BIG_TARGET` 를 넘나 — 거기서 멈추고 센다(200만 건을 다 세지 않는다)."""
        if object_type.id not in self._big:
            bounded = (
                select(ObjectInstance.id)
                .where(
                    ObjectInstance.type_id == object_type.id,
                    ObjectInstance.deleted_at.is_(None),
                )
                .limit(BIG_TARGET + 1)
                .subquery()
            )
            size = self.db.scalar(select(func.count()).select_from(bounded)) or 0
            self._big[object_type.id] = size > BIG_TARGET
        return self._big[object_type.id]

    def _load_lazy(self, kinds: list[ObjectType]) -> _RefIndex | None:
        """구현 타입 중 하나라도 크면 **물을 때 채우는** 사전 — 원 표(부서 · 계정)는 작아서
        그대로 읽어 넣는다."""
        regular = [one for one in kinds if not system.is_system(one)]
        if not any(self._is_big(one) for one in regular):
            return None
        out = _RefIndex(lazy=True, member_ids=[one.id for one in regular])
        for one in kinds:
            if system.is_system(one):
                part = self._load_type(one.slug)
                out.by_key.update(part.by_key)
                for label, hits in part.by_label.items():
                    out.by_label.setdefault(label, []).extend(hits)
                out.ids |= part.ids
        return out

    def prefetch(self, target: str, texts: Iterable[str]) -> None:
        """큰 대상이면 이 글자들을 **덩어리째** 물어 둔다 — 식별자 · 이름 · 별칭 · id. 작은
        대상은 이미 다 읽었으니 아무것도 안 한다."""
        index = self._load(target)
        if not index.lazy:
            return
        wanted = sorted({one.strip() for one in texts if one and one.strip()} - index.asked)
        for batch in chunks(wanted):
            index.asked.update(batch)
            self._fetch(index, batch)

    def _fetch(self, index: _RefIndex, batch: list[str]) -> None:
        where = (
            ObjectInstance.type_id.in_(index.member_ids),
            ObjectInstance.deleted_at.is_(None),
            self._visible(),
        )
        for row_id, row_key in self.db.execute(
            select(ObjectInstance.id, ObjectInstance.key).where(
                *where, ObjectInstance.key.in_(batch)
            )
        ):
            index.ids.add(str(row_id))
            if row_key in index.by_key and index.by_key[row_key] != row_id:
                index.clashing.add(row_key)
            index.by_key.setdefault(row_key, row_id)
        for row_id, row_label in self.db.execute(
            select(ObjectInstance.id, ObjectInstance.label).where(
                *where, ObjectInstance.label.in_(batch)
            )
        ):
            index.ids.add(str(row_id))
            hits = index.by_label.setdefault(row_label.strip(), [])
            if row_id not in hits:
                hits.append(row_id)
        # 별칭 — 통째로 읽을 때와 같은 규칙: 한 타입 안에서 그 별칭이 **보이는** 객체 하나여야
        # 하고, 두 타입이 서로 다른 것을 가리키면 별칭으로는 안 정해진다.
        norms = {compare_key(one) for one in batch}
        by_type: dict[tuple[str, uuid.UUID], set[uuid.UUID]] = {}
        for norm, object_id, type_id in self.db.execute(
            select(ObjectAlias.norm, ObjectAlias.object_id, ObjectAlias.type_id)
            .join(ObjectInstance, ObjectInstance.id == ObjectAlias.object_id)
            .where(
                ObjectAlias.type_id.in_(index.member_ids),
                ObjectAlias.norm.in_(norms),
                ObjectInstance.deleted_at.is_(None),
                self._visible(),
            )
        ):
            by_type.setdefault((norm, type_id), set()).add(object_id)
        single: dict[str, set[uuid.UUID]] = {}
        for (norm, _type_id), found in by_type.items():
            if len(found) == 1:
                single.setdefault(norm, set()).update(found)
        for norm, found in single.items():
            if len(found) == 1:
                index.by_alias[norm] = next(iter(found))
        shaped = [uuid.UUID(one) for one in batch if _UUID_SHAPE.match(one)]
        if shaped:
            index.ids.update(
                str(one)
                for one in self.db.scalars(
                    select(ObjectInstance.id).where(*where, ObjectInstance.id.in_(shaped))
                )
            )

    def _load(self, target: str) -> _RefIndex:
        if target not in self.cache:
            members = self._members(target)
            kinds = list(
                self.db.scalars(select(ObjectType).where(ObjectType.slug.in_(members)))
            )
            lazy = self._load_lazy(kinds)
            if lazy is not None:
                self.cache[target] = lazy
            elif len(members) == 1:
                self.cache[target] = self._load_type(members[0])
            else:
                merged = _RefIndex()
                shared_aliases: set[str] = set()
                for one in members:
                    part = self._load_type(one)
                    for key, found in part.by_key.items():
                        if key in merged.by_key and merged.by_key[key] != found:
                            merged.clashing.add(key)
                        merged.by_key.setdefault(key, found)
                    for norm, found in part.by_alias.items():
                        if norm in merged.by_alias and merged.by_alias[norm] != found:
                            shared_aliases.add(norm)
                        merged.by_alias.setdefault(norm, found)
                    for label, hits in part.by_label.items():
                        merged.by_label.setdefault(label, []).extend(hits)
                    merged.ids |= part.ids
                # 두 타입에 같은 별칭이면 별칭으로는 안 정해진다 — 이름 풀이로 넘긴다.
                for norm in shared_aliases:
                    merged.by_alias.pop(norm, None)
                self.cache[target] = merged
        return self.cache[target]

    def missing(self, defs: list[PropertyDef], values: dict[str, Any]) -> list[str]:
        """가리키는 것이 **없는**(또는 대상 밖인) 값들 — 캐시로 본다(질의 없음).

        예전에는 줄마다 `require_refs_exist` 가 질의를 돌았다. 이 캐시는 그 대상의 살아
        있는 id 를 이미 들고 있다(이름 풀이가 그것으로 맞춘다) — 같은 사실을 두 번 묻던
        셈이다.
        """
        out: list[str] = []
        for definition in defs:
            if definition.data_type != "object_ref" or definition.key not in values:
                continue
            raw = values[definition.key]
            items = raw if isinstance(raw, list) else [raw]
            index = self._load(definition.ref_type_slug or "")
            if index.lazy:
                # 큰 대상 — 모르는 id 만 물어 본다(풀이로 얻은 id 는 이미 들어 있다).
                unknown = [str(one) for one in items if one and str(one) not in index.ids]
                self.prefetch(definition.ref_type_slug or "", unknown)
            out.extend(str(one) for one in items if one and str(one) not in index.ids)
        return out

    def classify(self, target: str, raw: str) -> RefMatch:
        """`raw` 가 `target` 의 무엇으로 풀리나 — 식별자 → 별칭 → 이름 → uuid 차례.

        **판정은 여기 한 벌이다.** 넣을 때(`resolve`)도, 표에서 타입을 만들 때 열이 어느 타입을
        가리키나 셀 때(`ontology.linking`)도 이것을 쓴다 — 따로 세면 후보는 97% 라는데 넣으면
        거절된다(ADR 0009)."""
        index = self._load(target)
        text = raw.strip()
        if index.lazy and text not in index.asked:
            # 미리 묻지 않은 글자 — 그것만 묻는다(부르는 쪽이 `prefetch` 하면 오지 않는다).
            self.prefetch(target, [text])
        if text in index.clashing:
            return RefMatch("many", how="key")
        if text in index.by_key:
            return RefMatch("one", str(index.by_key[text]), how="key")
        norm = compare_key(text)
        if norm in index.by_alias:
            found = index.by_alias[norm]
            shadowed = any(one != found for one in index.by_label.get(text, []))
            return RefMatch("one", str(found), how="alias", shadowed=shadowed)
        hits = index.by_label.get(text, [])
        if len(hits) == 1:
            return RefMatch("one", str(hits[0]), how="label")
        if len(hits) > 1:
            return RefMatch("many", how="label", count=len(hits))
        # uuid 로 적었어도 **있는 것이어야** 한다 — 모양만 보고 받으면 없는 것을 가리키는
        # 참조가 저장되고, 화면에는 빈 칸으로 뜬다.
        if text in index.ids:
            return RefMatch("one", text, how="id")
        return RefMatch("none")

    def resolve(self, definition: PropertyDef, raw: str) -> str:
        """식별자 → 별칭 → 이름 → uuid 순으로 맞춘다. 이름이 여럿에 맞으면 거절."""
        target = definition.ref_type_slug or ""
        text = raw.strip()
        match = self.classify(target, text)
        if match.kind == "one" and match.id is not None:
            if match.shadowed:
                # **조용히 별칭 쪽에 붙는다** — 이름 풀이는 식별자 → 별칭 → 이름 차례이기
                # 때문이다. 어느 쪽인지 사람이 정해야 할 자리라 줄에 적는다(품질 보고서의
                # `alias_clash` 가 같은 사실을 목록으로 본다).
                self.notes.append(
                    f"{definition.label}: 「{text}」 은 다른 객체의 **이름**이기도 합니다 — "
                    "별칭 쪽에 붙였습니다"
                )
            return match.id
        if match.kind == "many" and match.how == "key":
            raise InvalidValue(
                code("OBJECTS", 41),
                f"{definition.label}: 식별자 「{text}」 이 {target} 를 구현한 타입 여럿에 "
                "있습니다 — 식별자는 타입마다 따로라 어느 것인지 정해지지 않습니다. id 로 "
                "적으세요.",
            )
        if match.kind == "many":
            raise InvalidValue(
                code("OBJECTS", 41),
                f"{definition.label}: 「{text}」 이름이 {match.count}개에 맞습니다. "
                "식별자로 적으세요.",
            )
        if any(text in self.pending.get(one, set()) for one in self._members(target)):
            raise PendingRef(text, target)
        if self.blank_missing:
            raise MissingRef(text, definition.label)
        raise InvalidValue(
            code("OBJECTS", 41),
            f"{definition.label}: 「{text}」 을 {target} 에서 찾을 수 없습니다.",
        )


def prefetch_cells(
    refs: Refs,
    by_key: dict[str, PropertyDef],
    mapping: dict[str, str],
    rows: list[dict[str, Any]],
) -> None:
    """이 파일의 참조 칸 글자를 **대상마다 모아 한 번에** 묻는다 — 큰 대상은 통째로 안 읽으니,
    줄마다 묻지 않게 미리 덩어리로(작은 대상은 아무것도 안 한다)."""
    wanted: dict[str, set[str]] = {}
    for header, prop_key in mapping.items():
        definition = by_key.get(prop_key)
        if definition is None or definition.data_type != "object_ref":
            continue
        bucket = wanted.setdefault(definition.ref_type_slug or "", set())
        for row in rows:
            raw = row.get(header)
            for item in raw if isinstance(raw, list) else [raw]:
                if not isinstance(item, str):
                    continue
                parts = item.split(MULTI_SEP) if definition.multi else [item]
                bucket.update(
                    part.strip()
                    for part in parts
                    if part.strip() and part.strip() != NULL_MARK
                )
    for target, texts in wanted.items():
        refs.prefetch(target, texts)


def _one_from_text(definition: PropertyDef, raw: Any, refs: Refs) -> Any:
    """칸 하나를 그 속성의 모양으로. JSON 으로 온 값(이미 숫자·불)은 그대로 둔다."""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    kind = definition.data_type
    if kind == "number":
        try:
            return conversion.parse_number(text)
        except conversion.Unconvertible:
            raise InvalidValue(
                code("ONTOLOGY", 11), f"{definition.label}: 숫자여야 합니다: {text!r}"
            ) from None
    if kind == "bool":
        low = text.lower()
        if low in TRUE_WORDS:
            return True
        if low in FALSE_WORDS:
            return False
        raise InvalidValue(
            code("ONTOLOGY", 12), f"{definition.label}: 예/아니오 값이어야 합니다: {text!r}"
        )
    if kind == "object_ref":
        return refs.resolve(definition, text)
    if kind in ("date", "datetime"):
        return _moment_text(definition, text)
    return text


def _moment_text(definition: PropertyDef, text: str) -> str:
    """날짜 · 시각 칸의 글자 — **ISO 는 그대로**, 그 밖의 표기(`2024.3.5` · `2024년 3월 5일` ·
    월 집계 표의 `2026-09`)는 ISO 로 바꾼다. 종류 변경과 한 벌이다(`conversion.parse_date`).

    못 읽는 값은 그대로 두어 검증이 늘 하던 말로 거절한다. 바꾸면서 무엇을 버려야 하는 값(날짜
    칸에 붙은 시각)은 **조용히 버리지 않는다** — 그 행을 오류로 둔다.
    """
    dated = definition.data_type == "date"
    try:
        (date.fromisoformat if dated else datetime.fromisoformat)(text)
        return text
    except ValueError:
        pass
    try:
        value, dropped = (conversion.parse_date if dated else conversion.parse_datetime)(text)
    except conversion.Unconvertible:
        return text
    if dropped:
        if dated:
            raise InvalidValue(
                code("ONTOLOGY", 13),
                f"{definition.label}: 날짜 칸에 시각이 붙어 있습니다 — 날짜만 적거나 "
                f"시각 칸으로 받습니다: {text!r}",
            )
        raise InvalidValue(
            code("ONTOLOGY", 19),
            f"{definition.label}: 초 아래까지 적힌 시각입니다 — "
            f"ISO(2026-09-11T13:05:07.123)로 적으면 그대로 받습니다: {text!r}",
        )
    return value


def cell_to_value(definition: PropertyDef, raw: Any, refs: Refs) -> Any:
    """칸 → 저장할 값. 빈 칸은 「안 보냄」(생략), `\\null` 은 「비움」(None)."""
    if isinstance(raw, str):
        text = raw.strip()
        if text == NULL_MARK:
            return None
        if definition.multi:
            parts = [one.strip() for one in text.split(MULTI_SEP) if one.strip()]
            return [_one_from_text(definition, one, refs) for one in parts]
        return _one_from_text(definition, text, refs)
    if definition.multi and isinstance(raw, list):
        return [_one_from_text(definition, one, refs) for one in raw]
    return raw


def _alias_note(taken: list[str], long: list[str]) -> str:
    """빠진 별칭을 계획에 적는 말 — **조용히 버리지 않는다.**

    사람은 넣은 것이 다 들어간 줄 알고, 나중에 「그 이름으로 검색이 안 된다」 로 만난다.
    막지는 않는다(파일 하나가 한 별칭 때문에 통째로 거절되면 수백 줄이 안 들어간다) —
    대신 뺀 것을 줄마다 적는다.
    """
    parts: list[str] = []
    if taken:
        parts.append(
            f"별칭 {len(taken)}개는 다른 객체가 쓰고 있어 건너뜁니다: {', '.join(taken)}"
        )
    if long:
        parts.append(
            f"별칭 {len(long)}개는 {aliases.MAX_VALUE}자를 넘어 건너뜁니다: "
            + ", ".join(f"{one[:20]}…({len(one)}자)" for one in long)
        )
    return " / ".join(parts)


def _only(asked: list[aliases.Incoming], values: list[str]) -> list[aliases.Incoming]:
    """이 값들만 남긴다 — 겹침 판정은 글자로 하고(`split_free`), 출처 · 메모는 여기서
    다시 잇는다."""
    keep = {compare_key(one) for one in values}
    return [one for one in asked if compare_key(one.value) in keep]


def _same_file_note(double: list[str]) -> str:
    """같은 파일의 앞줄이 먼저 쓴 별칭 — **미리 보기에서 말해야** 사람이 파일을 고친다."""
    if not double:
        return ""
    return f"별칭 {len(double)}개는 이 파일의 앞줄이 먼저 씁니다: {', '.join(double)}"


def _joined(*parts: str) -> str:
    """줄에 적을 말 여럿을 한 줄로 — 빈 것은 뺀다."""
    return " / ".join(one for one in parts if one)


def alias_values(raw: Any) -> tuple[list[aliases.Incoming], list[str]]:
    """별칭 칸 → (쓸 수 있는 것, 너무 길어 뺀 것).

    한 칸은 **글자**이거나 **`{value, source, note}`** 다. 뒤쪽은 적재가 「어디서 온
    이름인가」 를 남기는 자리다 — 수천 개가 붙은 뒤에 그것을 물을 자리가 없으면, 사람은
    지워도 되는지 판단할 수 없어서 아무것도 안 지운다.

    ⚠️ **목록으로 오면 쪼개지 않는다.** 예전에는 `str(raw).split(";")` 이라, JSON 으로 온
       `["박리", "코팅 박리"]` 가 `"['박리', '코팅 박리']"` **한 덩어리**로 저장됐다(실측).
    ⚠️ 글 하나로 오면 `;` 로 가른다(CSV 한 칸에 여럿을 적는 길). 그래서 **별칭 안에 `;` 가
       든 것은 목록으로 보내야 살아남는다** — 고장 모드 80건 · 메커니즘 482건이 그렇다.
    """
    if raw is None:
        return [], []
    items = raw if isinstance(raw, list | tuple) else str(raw).split(MULTI_SEP)
    asked: list[aliases.Incoming] = []
    for one in items:
        require_no_nul("별칭", *(_texts(one)))
        if isinstance(one, dict):
            value = str(one.get("value") or "").strip()
            kind = str(one.get("kind") or aliases.HUMAN).strip()
            if kind != aliases.HUMAN:
                # 외부 식별자(`source:<slug>`)는 **동기화가 남긴다** — 파일로 받으면 다음
                # 동기화가 그것으로 엉뚱한 객체를 찾는다.
                raise InvalidValue(
                    code("OBJECTS", 91),
                    f"별칭의 kind 는 {aliases.HUMAN} 만 받습니다: {kind}. "
                    "외부 식별자는 데이터 소스가 남깁니다.",
                )
            if value:
                asked.append(
                    aliases.Incoming(
                        value=value,
                        source=str(one.get("source") or "").strip(),
                        note=str(one.get("note") or "").strip(),
                        verified=bool(one.get("verified")),
                    )
                )
            continue
        asked.append(aliases.Incoming(value=str(one)))
    # 빈 것 · 겹치는 것을 거르는 규칙은 한 곳이다(`aliases.clean`) — 여기서 따로 적으면
    # 화면과 파일이 다르게 판정한다.
    keep = {compare_key(one) for one in aliases.clean([one.value for one in asked])}
    kept = [one for one in asked if compare_key(one.value) in keep]
    seen: set[str] = set()
    unique: list[aliases.Incoming] = []
    for one in kept:
        norm = compare_key(one.value)
        if norm in seen:
            continue
        seen.add(norm)
        unique.append(one)
    long = [one.value for one in unique if len(one.value) > aliases.MAX_VALUE]
    return [one for one in unique if len(one.value) <= aliases.MAX_VALUE], long


def _texts(one: Any) -> list[str]:
    """별칭 칸 하나의 글자들 — 글자이거나 `{value, source, note}`."""
    if isinstance(one, dict):
        return [str(value) for value in one.values() if value is not None]
    return [str(one)]


def _is_blank(raw: Any) -> bool:
    return raw is None or (isinstance(raw, str) and raw.strip() == "")


def renamed_history(object_type: ObjectType, row: dict[str, Any]) -> list[str]:
    """이 행이 말하는 **옛 식별자 전부** — 오래된 것부터.

    `renamed_from` 한 칸과 `previous_keys` 목록을 함께 읽는다. 받는 쪽이 오래 잠들어
    있었으면 가진 것은 마지막 옛 식별자가 아니다(A→B→C 에서 A 를 들고 있다).
    """
    out: list[str] = []
    raw = row.get("previous_keys")
    if isinstance(raw, list | tuple):
        out.extend(
            one
            for one in (normalize_key(object_type, str(x)) for x in raw if str(x).strip())
            if one
        )
    last = renamed_from(object_type, row)
    if last and last not in out:
        out.append(last)
    return out


def renamed_from(object_type: ObjectType, row: dict[str, Any]) -> str | None:
    """이 행이 **바꾸려는 옛 식별자** — 없으면 None.

    키 체계가 바뀌는 일은 실제로 일어난다(`FM-001` → `FM-BRK-001`). 옛 식별자로 찾을 길이
    없으면 같은 것이 새 객체로 하나 더 생기고, 그때 관계 · 참조는 옛 쪽에 남는다.
    """
    raw = _fixed(row, "renamed_from")
    if raw in (_MISSING, None) or not str(raw).strip():
        return None
    return normalize_key(object_type, str(raw))


def _patch_of(
    row: dict[str, Any],
    mapping: dict[str, str],
    by_key: dict[str, PropertyDef],
    refs: Refs,
) -> dict[str, Any]:
    """행 → 속성 패치. **없는 열과 빈 칸은 「안 보냄」, JSON 의 null 과 `\\null` 은 「비움」.**

    CSV 는 빈 칸으로 「비움」 을 말할 수 없어 표시(`\\null`)를 쓰고, JSON 은 null 로
    말한다 — MCP 가 그렇게 약속했다. 둘 다 None 으로 모여 merge 에서 그 키를 지운다.
    """
    patch: dict[str, Any] = {}
    for header, prop_key in mapping.items():
        if header not in row:
            continue
        raw = row[header]
        if raw is None:
            patch[prop_key] = None
            continue
        if isinstance(raw, str) and raw.strip() == "":
            continue
        try:
            patch[prop_key] = cell_to_value(by_key[prop_key], raw, refs)
        except PendingRef as later:
            # **이 묶음이 만들 것**을 가리킨다 — 계획만 볼 때는 오류가 아니다. 그 칸은
            # 여기서 빼고(값을 지어내지 않는다) 줄에 적는다. 부르는 쪽이 객체를 다 넣은 뒤
            # 채울 수 있게 칸 값을 함께 든다(`Plan.deferred`).
            refs.deferred.append((prop_key, raw))
            refs.notes.append(
                f"{by_key[prop_key].label}: 「{later.text}」 은 이 묶음이 만드는 "
                "객체입니다 — 적용할 때 풀립니다"
            )
        except MissingRef as gone:
            refs.missed.append((prop_key, raw))
            if by_key[prop_key].required:
                # **필수 칸은 비울 수 없다.** 비우면 그 줄이 「값이 필요합니다」 오류가 되고,
                # 오류 한 줄이 묶음 전체를 막는다 — `missing_refs=blank` 는 바로 그것을
                # 막으려고 켠 것인데 필수 칸에서는 아무 소용이 없었다(실측). 여기서는 그
                # 칸을 **안 보낸 것으로** 두고, 부르는 쪽이 줄을 건너뛸지 정한다.
                refs.blanked_required.append((prop_key, f"{gone.label}: 「{gone.text}」"))
                continue
            # **한 줄이 묶음 전체를 막지 않게** 그 칸만 비운다 — 무엇이 빠졌는지는 적는다.
            refs.notes.append(f"{gone.label}: 「{gone.text}」 을 찾지 못해 비웁니다")
    return patch


# --- 객체 -----------------------------------------------------------------------


#: 파일의 앞줄이 쓰기로 한 유일 값 하나 — (줄, 객체 — 새로 만들면 None, 그 객체의 부서).
_Claim = tuple[int, uuid.UUID | None, uuid.UUID | None]


@dataclass
class _Index:
    """파일 한 장을 판정하는 데 필요한 것을 **한 번에 미리 읽는다.**

    ⚠️ 왜 있나: 줄마다 개수 질의를 돌았다 — 2만 줄에서 계획 29초 · 새로 적용 92초 ·
       **다시 적용(전부 그대로) 193초**(실측). 표가 커질수록 느려지고, 재적재는 흔한 일이라
       그 수는 그대로 사람이 기다리는 시간이 된다.

    담는 것은 **이 파일에 나온 것**뿐이다(식별자 · 별칭 값 · 유일 속성 값) — 표 전체를
    들고 오면 객체가 몇십만인 날 이쪽이 죽는다.
    """

    by_key: dict[str, ObjectInstance] = field(default_factory=dict)
    """식별자 → 객체. **부서 범위까지 맞춘 것**(`key_scope`)."""
    by_id: dict[uuid.UUID, ObjectInstance] = field(default_factory=dict)
    visible: set[uuid.UUID] = field(default_factory=set)
    """이 사람이 볼 수 있는 것 — 목록과 같은 규칙."""
    human: dict[uuid.UUID, list[ObjectAlias]] = field(default_factory=dict)
    """객체 → 지금 붙어 있는 사람 별칭(행 그대로). **값만 들고 있으면** 「검수했다」 가
    바뀐 것을 못 본다 — 허브에서 확인한 줄이 쌍둥이에 영영 검수 대기로 남는다."""
    alias_owner: dict[str, uuid.UUID] = field(default_factory=dict)
    """별칭 비교키 → 그것을 쓰는 객체(사람 별칭만)."""
    unique: dict[str, dict[str, list[tuple[uuid.UUID, uuid.UUID | None]]]] = field(
        default_factory=dict
    )
    """유일 속성 키 → 값 → [(객체, 그 객체의 부서)]. **부서는 파이썬에서 가른다** —
    범위(`key_scope`)가 줄마다 다른 객체를 가리킬 수 있어서다."""
    editable: dict[uuid.UUID | None, AppError | None] = field(default_factory=dict)
    """부서마다 한 번만 판정한다 — 같은 부서의 오천 줄에 오천 번 물을 이유가 없다."""
    unique_claims: dict[str, dict[str, list[_Claim]]] = field(default_factory=dict)
    """이 파일의 **앞줄이 쓰게 될 유일 값** — 속성 키 → 값(`stored_text`) → [(줄, 객체 —
    새로 만들면 None, 부서)]. DB 에는 아직 없는 값이라 `unique` 로는 못 본다."""
    keys_taken: dict[tuple[uuid.UUID | None, str], int] = field(default_factory=dict)
    """이 파일의 앞줄이 **새로 쓰게 될 식별자** — (부서 범위, 식별자) → 그 줄 번호. 범위가
    전사면 부서 자리는 None 이다."""
    claimed: dict[str, int] = field(default_factory=dict)
    """이 파일의 **앞줄이 먼저 쓴 별칭** — 비교키 → 그 줄 번호.

    ⚠️ 표의 유일 제약은 「한 별칭은 한 객체」 다. 같은 파일에 같은 별칭이 둘이면 뒷줄 것이
       조용히 빠지는데, 예전에는 **미리 보기에 그 말이 없었다** — 적용하고 나서야 없는 것을
       본다(실측)."""
    patches: list[dict[str, Any] | AppError] = field(default_factory=list)
    """줄마다 읽은 칸 값(패치, 줄 순서) — **적용이 그대로 쓴다.**

    ⚠️ 예전에는 같은 줄을 세 번 읽었다 — 계획의 첫 바퀴 · 둘째 바퀴(줄에 붙은 말을 모으려고) ·
       적용(참조 대상을 처음부터 다시 읽고). 같은 트랜잭션의 같은 사실이라 답도 같다 — 5만 줄
       적용에서 그 되풀이가 수 초였다(2026-10-09)."""
    notes: dict[int, tuple[list[str], list[tuple[str, str]]]] = field(default_factory=dict)
    """줄 번호 → 칸 값을 읽을 때 붙은 말(`Refs.notes`) · 못 찾은 필수 참조
    (`Refs.blanked_required`). 있는 줄만 — 둘째 바퀴가 다시 읽는 대신 이것을 되살린다."""
    ref_defs: list[PropertyDef] = field(default_factory=list)
    unique_defs: list[PropertyDef] = field(default_factory=list)
    """참조 칸 · 유일 칸만 — 줄마다 정의 전부를 훑어 그 둘을 고르던 자리다(정의의 칸 읽기는
    ORM 속성이라 싸지 않다 — 5만 줄에 정의 17개를 세 번씩)."""
    fresh: dict[int, dict[str, Any]] = field(default_factory=dict)
    """새로 만드는 줄 번호 → 검증한 속성(기본값까지). 적용이 그대로 넣는다 — 같은 값을 같은
    정의로 다시 검증하던 자리다."""
    checked: dict[int, dict[str, Any]] = field(default_factory=dict)
    """고치는 줄 번호 → 계획이 검증한 속성(지금 값 + 패치). 사람이 고친 칸을 비켜 가지 않고 그
    객체를 이 파일의 앞줄이 고치지 않았으면 적용이 그대로 쓴다 — 5만 줄 고치기에서 같은 검증을
    두 번 하던 자리다(2026-10-10)."""


def _read_index(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    defs: list[PropertyDef],
    patches: list[dict[str, Any] | AppError],
    *,
    owner_workspace_id: uuid.UUID | None,
) -> _Index:
    """계획이 물을 것을 미리 한 번에 — 줄마다 돌던 질의를 없앤다."""
    index = _Index()

    keys: set[str] = set()
    ids: set[uuid.UUID] = set()
    for row in rows:
        raw_key = _fixed(row, "key")
        try:
            if raw_key not in (_MISSING, None):
                wanted = normalize_key(object_type, str(raw_key))
                if wanted:
                    keys.add(wanted)
            for old in renamed_history(object_type, row):
                keys.add(old)
        except AppError:
            # 식별자가 틀린 줄(식별자를 안 쓰는 타입 · 너무 긴 식별자)은 **줄 오류**다 — 여기서
            # 터뜨리면 파일 전체가 422 로 거절되고 그 줄이 어느 줄인지 안 적힌다
            # (2026-10-08). 계획이 줄마다 다시 읽어 그 줄에 적는다.
            pass
        raw_id = _fixed(row, "id")
        if raw_id not in (_MISSING, None):
            try:
                ids.add(uuid.UUID(str(raw_id)))
            except ValueError:
                continue

    # **나눠 묻는다** — 10만 행 파일이면 식별자 · id 가 바인드 한도(65,535)를 넘어 질의가
    # 보내지지도 않았다(실측).
    alive = (ObjectInstance.type_id == object_type.id, ObjectInstance.deleted_at.is_(None))
    by_id_found: dict[uuid.UUID, ObjectInstance] = {}
    for batch in chunks(sorted(keys)):
        by_key_clause: Any = any_of(ObjectInstance.key, batch)
        if object_type.key_scope == "workspace":
            # 범위가 부서면 **그 부서 안에서만** 같은 식별자다.
            by_key_clause = and_(
                by_key_clause,
                ObjectInstance.owner_workspace_id.is_(None)
                if owner_workspace_id is None
                else ObjectInstance.owner_workspace_id == owner_workspace_id,
            )
        for one in db.scalars(select(ObjectInstance).where(*alive, by_key_clause)):
            by_id_found[one.id] = one
    for id_batch in chunks(sorted(ids)):
        for one in db.scalars(
            select(ObjectInstance).where(*alive, any_of(ObjectInstance.id, id_batch))
        ):
            by_id_found[one.id] = one
    found = list(by_id_found.values())
    for one in found:
        index.by_id[one.id] = one
        if one.key:
            index.by_key.setdefault(one.key, one)
    if found:
        for found_batch in chunks([one.id for one in found]):
            index.visible.update(
                db.scalars(
                    select(ObjectInstance.id).where(
                        any_of(ObjectInstance.id, found_batch),
                        visible_owner_clause(user, ObjectInstance.owner_workspace_id),
                    )
                )
            )
        index.human = {
            object_id: [one for one in rows if one.kind == aliases.HUMAN]
            for object_id, rows in aliases.of(db, [one.id for one in found]).items()
        }

    values: list[str] = []
    for row in rows:
        raw_aliases = _fixed(row, "aliases")
        if raw_aliases is _MISSING or raw_aliases is None:
            # 별칭 칸이 없는 줄 — **표식(`_MISSING`)을 글자로 읽지 않는다.** 예전에는 이것을
            # 빠뜨려 줄마다 「<object object at 0x…>」 라는 별칭 하나를 물었다(5만 줄이면 5만
            # 개를 덩어리 다섯으로, 2026-10-09). 계획 · 적용과 같은 거르기다.
            continue
        try:
            asked, _ = alias_values(raw_aliases)
        except AppError:
            # 모양이 틀린 칸은 **줄 오류**다 — 여기서 터뜨리면 파일 전체가 거절되고,
            # 그 줄이 어느 줄인지 아무 데도 안 적힌다. 계획이 줄마다 다시 읽는다.
            continue
        values.extend(one.value for one in asked)
    if values:
        index.alias_owner = aliases.taken_by(db, object_type, aliases.HUMAN, values)

    for definition in [one for one in defs if one.unique]:
        # 저장된 글자와 **같은 모양으로** 견준다(`stored_text`) — `str()` 이면 예/아니오 · 여러
        # 값이 영영 안 맞았다.
        wanted_values = {
            stored_text(patch[definition.key])
            for patch in patches
            if isinstance(patch, dict) and patch.get(definition.key) not in (None, "", [])
        }
        if not wanted_values:
            continue
        hits: dict[str, list[tuple[uuid.UUID, uuid.UUID | None]]] = {}
        # 타입 · 칸 키를 글자로 박은 식 — 큰 타입의 유일 칸 색인(`uniqueindex`)을 탄다.
        stored = uniqueindex.value_of(definition.key)
        for batch in chunks(sorted(wanted_values)):
            for object_id, workspace_id, value in db.execute(
                select(ObjectInstance.id, ObjectInstance.owner_workspace_id, stored).where(
                    uniqueindex.in_type(object_type.id),
                    uniqueindex.among(definition.key, batch),
                )
            ):
                hits.setdefault(str(value), []).append((object_id, workspace_id))
        index.unique[definition.key] = hits
    return index


def _remember(index: _Index, values: list[str], object_id: uuid.UUID) -> None:
    """방금 붙인 별칭을 미리 읽은 것에 적어 둔다 — **같은 파일의 뒷줄이 그것을 봐야 한다.**
    안 적으면 한 파일에 같은 별칭이 둘일 때 둘 다 붙이려다 표의 유일 제약에 걸린다."""
    for value in values:
        index.alias_owner[compare_key(value)] = object_id


def _forget(index: _Index, values: list[str]) -> None:
    """이 파일에서 **뺀** 별칭을 미리 읽은 목록에서도 지운다 — 뒷줄이 그것을 가져간다."""
    for value in values:
        index.alias_owner.pop(compare_key(value), None)


def _require_refs(refs: Refs, defs: list[PropertyDef], values: dict[str, Any]) -> None:
    """가리키는 것이 있나 — 캐시로 본다. 없는 것을 가리키면 화면에 빈 칸으로 나오고,
    그것이 「값 없음」 인지 「사라짐」 인지 구별할 수 없다."""
    missing = refs.missing(defs, values)
    if missing:
        raise InvalidValue(
            code("OBJECTS", 4), f"가리키는 객체를 찾을 수 없습니다: {', '.join(missing)}"
        )


def _split_free(
    index: _Index,
    asked: list[aliases.Incoming],
    *,
    exclude_id: uuid.UUID | None,
    row: int = 0,
) -> tuple[list[str], list[str], list[str]]:
    """쓸 수 있는 별칭 · 남이 쓰는 별칭 · **이 파일의 앞줄이 먼저 쓴 별칭.**

    판정은 `aliases.split_free` 와 **같아야 한다**(비교키로 보고, 자기 것은 뺀다).
    `row` 를 주면 같은 파일 안의 겹침도 가른다 — 계획이 그것을 말해야 사람이 파일을 고친다.
    """
    free: list[str] = []
    taken: list[str] = []
    mine: list[str] = []
    for one in asked:
        norm = compare_key(one.value)
        holder = index.alias_owner.get(norm)
        earlier = index.claimed.get(norm)
        if holder is not None and holder != exclude_id:
            taken.append(one.value)
        elif row and earlier is not None and earlier != row:
            mine.append(f"{one.value}({earlier}행)")
        else:
            if row:
                index.claimed[norm] = row
            free.append(one.value)
    return free, taken, mine


def _require_editable(
    db: Session, user: User, index: _Index, owner_workspace_id: uuid.UUID | None
) -> None:
    """고칠 수 있나 — **부서마다 한 번만** 판정하고 그 답을 되쓴다."""
    if owner_workspace_id not in index.editable:
        try:
            require_owner_edit(
                db, user, owner_workspace_id, what="객체", code_value=code("OBJECTS", 16)
            )
        except AppError as caught:
            index.editable[owner_workspace_id] = caught
        else:
            index.editable[owner_workspace_id] = None
    refused = index.editable[owner_workspace_id]
    if refused is not None:
        raise refused


def _unique_clash(
    object_type: ObjectType,
    defs: list[PropertyDef],
    index: _Index,
    values: dict[str, Any],
    *,
    owner_workspace_id: uuid.UUID | None,
    exclude_id: uuid.UUID | None,
    row: int = 0,
) -> None:
    """유일 속성이 이미 쓰이고 있나 — 미리 읽은 것으로 본다(질의 없음).

    판정 규칙은 `services.require_unique_properties` 와 **같아야 한다** — 범위는
    `key_scope` 를 따르고, 자기 자신은 뺀다.

    `row` 를 주면 **이 파일의 앞줄이 먼저 쓴 값**(`unique_claims`)도 본다 — DB 만 보면 새로
    만드는 두 줄이 같은 값이면 둘 다 만들어졌다(2026-10-08).
    """
    for definition in defs:
        if not definition.unique or definition.key not in values:
            continue
        value = values.get(definition.key)
        if value in (None, "", []):
            continue
        token = stored_text(value)
        for other_id, other_workspace in index.unique.get(definition.key, {}).get(token, []):
            if exclude_id is not None and other_id == exclude_id:
                continue
            if object_type.key_scope == "workspace" and other_workspace != owner_workspace_id:
                continue
            where = "이 부서에" if object_type.key_scope == "workspace" else "이미"
            raise Conflict(
                code("OBJECTS", 5),
                f"{definition.label}에 같은 값이 {where} 있습니다: {value}. "
                "같은 것이 둘이 되면 둘 다 못 믿게 됩니다 — 찾아서 수정하는 편이 낫습니다.",
            )
        for earlier, claimer, claimer_workspace in index.unique_claims.get(
            definition.key, {}
        ).get(token, []):
            if not row or earlier == row:
                continue
            if exclude_id is not None and claimer == exclude_id:
                continue
            if (
                object_type.key_scope == "workspace"
                and claimer_workspace != owner_workspace_id
            ):
                continue
            raise Conflict(
                code("OBJECTS", 5),
                f"{definition.label}에 같은 값을 이 파일의 {earlier}행도 씁니다: {value}. "
                "같은 것이 둘이 되면 둘 다 못 믿게 됩니다 — 한 줄로 고치세요.",
            )


def _claim_unique(
    index: _Index,
    defs: list[PropertyDef],
    values: dict[str, Any],
    *,
    row: int,
    object_id: uuid.UUID | None,
    owner_workspace_id: uuid.UUID | None,
) -> None:
    """이 줄이 **쓰게 될** 유일 값을 적어 둔다 — 같은 파일의 뒷줄이 그것을 봐야 한다
    (`_unique_clash`). 새로 만드는 줄은 `object_id` 가 없다."""
    for definition in defs:
        value = values.get(definition.key)
        if not definition.unique or value in (None, "", []):
            continue
        index.unique_claims.setdefault(definition.key, {}).setdefault(
            stored_text(value), []
        ).append((row, object_id, owner_workspace_id))


def _column_map(
    defs: list[PropertyDef], headers: set[str]
) -> tuple[dict[str, str], list[str]]:
    """열 이름 → 속성 키. 라벨로 적은 열도 받되, 겹치면 거절한다."""
    by_key = {d.key: d.key for d in defs}
    by_label: dict[str, list[str]] = {}
    for d in defs:
        by_label.setdefault(d.label, []).append(d.key)
    mapping: dict[str, str] = {}
    unknown: list[str] = []
    for header in headers:
        if header in FIXED_COLUMNS or header == "":
            continue
        if _linked_header(header):
            # 내보내기의 이어진 칸(ADR 0043) — 다른 객체의 값이라 읽기 전용이다. 내보낸 파일을
            # 고쳐 그대로 다시 올리는 길이 막히지 않게 건너뛴다.
            continue
        if header in by_key:
            mapping[header] = header
        elif header in by_label and len(by_label[header]) == 1:
            mapping[header] = by_label[header][0]
        else:
            unknown.append(header)
    return mapping, sorted(unknown)


def _unsent(row: dict[str, Any], header: str) -> bool:
    """그 칸이 「안 보냄」 인가 — 없는 열과 빈 칸(`_patch_of` 와 같은 판정). JSON 의 null 과
    `\\null` 은 「비움」 이라는 값을 보낸 것이다."""
    if header not in row:
        return True
    raw = row[header]
    return isinstance(raw, str) and raw.strip() == ""


def _linked_header(header: str) -> bool:
    """이어진 칸의 열인가 — `ref.` · `out.` · `in.` 로 시작하는 주소(속성 키에는 점이 없다)."""
    head, dot, rest = header.partition(".")
    return bool(dot) and head in ("ref", "out", "in") and bool(rest)


def _fixed(row: dict[str, Any], name: str) -> Any:
    raw = row.get(name)
    if isinstance(raw, str):
        text = raw.strip()
        if text == NULL_MARK:
            return None
        if text == "":
            return _MISSING
        return text
    return _MISSING if raw is None else raw


_MISSING = object()


def plan_objects(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    *,
    owner_workspace_id: uuid.UUID | None,
    source: str = "",
    aliases_mode: str = "add",
    pending: dict[str, set[str]] | None = None,
    blank_missing: bool = False,
    human_edits: str = "keep",
    max_rows: int = MAX_ROWS,
    on_progress: Progress = None,
    system_feed: bool = False,
) -> Plan:
    """행마다 무엇이 될지 — **아무것도 안 바꾼다.** `source` 는 허브에서 받는 묶음만 적는다.

    열람 제한(ADR 0112) — 넣는 사람에게 가려진 타입이면 넣지 못하고, 가려진 칸의 열에 값이
    하나라도 있으면 그 파일을 받지 않는다(못 보는 값을 덮거나 지우는 것도 그 값을 다루는
    일이다). 값이 모두 빈 가린 칸의 열은 「안 보냄」 이라 건너뛴다. `system_feed`
    (데이터 소스 동기화 — 원천이 보낸 것을 그대로 넣는 시스템 일)는 칸 검사를 건너뛴다.

    `human_edits` 는 **사람이 화면에서 고친 칸**을 어떻게 할지다. 기본 `keep` 은 비켜 가고 줄에
    적는다 — 원천을 다시 정제해 넣을 때마다 사람의 수정이 사라지면, 사람은 고치기를 그만둔다.
    `overwrite` 는 덮고 표시를 지운다(사람이 그렇게 정했을 때만).
    """
    plan = Plan()
    if len(rows) > max_rows:
        plan.errors.append(
            f"한 번에 {max_rows}행까지 넣습니다 (넣은 행 {len(rows)}). 나눠 올리세요."
        )
        return plan
    if not object_type.is_active or object_type.kind_class == "system":
        plan.errors.append(f"{object_type.label}에는 파일로 넣지 않습니다.")
        return plan
    refused = managed.objects_refusal(object_type, source=source, what="넣지")
    if refused:
        plan.errors.append(refused)
        return plan

    limits = viewlimits.limits_of(user)
    if not system_feed and limits.hides_type(object_type.id):
        plan.errors.append(
            f"{object_type.label}은(는) 열람 제한이 걸린 타입이라 넣을 수 없습니다(ADR 0112)."
        )
        return plan
    defs = [d for d in properties_of(db, object_type.id) if d.data_type not in DETACHED_KINDS]
    headers = {key for row in rows for key in row}
    mapping, unknown = _column_map(defs, headers)
    if unknown:
        plan.errors.append(
            f"모르는 열: {', '.join(unknown)}. 속성 키나 라벨로 적으세요 — "
            "템플릿을 받으면 열 이름이 있습니다."
        )
        return plan
    hidden = limits.masked_keys(object_type.id)
    if hidden and not system_feed:
        # 값이 모두 빈 가린 칸의 열은 그 열이 없는 것과 같다(빈 칸은 「안 보냄」 — 그
        # 칸을 읽지도 쓰지도 않는다). 정의로 열을 세우는 붙여넣기 표와 그 칸을 볼 수 있는
        # 사람이 받은 템플릿이 그 열을 싣고 오는데, 열이 있다는 것만으로 통째로 거절하던
        # 때는 붙여넣기 표로는 그 타입에 한 줄도 못 넣었다(2026-12-19 점검). 값이 하나라도
        # 있으면 아래에서 거절한다.
        for header, key in list(mapping.items()):
            if key in hidden and all(_unsent(row, header) for row in rows):
                del mapping[header]
    masked = sorted(hidden & set(mapping.values()))
    if masked and not system_feed:
        plan.errors.append(
            f"볼 수 없는 칸에는 값을 넣을 수 없습니다: {', '.join(masked)}(열람 제한) — "
            "그 열을 빼고 올리세요."
        )
        return plan
    by_key = {d.key: d for d in defs}
    refs = Refs(db, user, pending, blank_missing)
    prefetch_cells(refs, by_key, mapping, rows)

    # 이 파일 안에서 같은 식별자가 둘이면 어느 쪽이 맞는지 알 수 없다.
    seen_keys: dict[str, int] = {}
    seen_ids: dict[str, int] = {}

    # **칸 값을 먼저 한 바퀴 읽는다** — 그래야 유일 속성을 미리 물을 수 있다. 줄마다
    # 나는 오류(값 모양 · 참조 못 찾음)는 그 줄의 것으로 들고 있다가 아래에서 낸다.
    patches: list[dict[str, Any] | AppError] = []
    notes: dict[int, tuple[list[str], list[tuple[str, str]]]] = {}
    for number, row in enumerate(rows, start=1):
        refs.notes.clear()
        refs.blanked_required.clear()
        refs.deferred.clear()
        refs.missed.clear()
        try:
            patches.append(_patch_of(row, mapping, by_key, refs))
        except AppError as caught:
            patches.append(caught)
        if refs.notes or refs.blanked_required:
            notes[number] = (list(refs.notes), list(refs.blanked_required))
        if refs.deferred:
            plan.deferred[number] = list(refs.deferred)
        if refs.missed:
            plan.missed[number] = list(refs.missed)
    index_data = _read_index(
        db, user, object_type, rows, defs, patches, owner_workspace_id=owner_workspace_id
    )
    index_data.patches = patches
    index_data.notes = notes
    index_data.ref_defs = [one for one in defs if one.data_type == "object_ref"]
    index_data.unique_defs = [one for one in defs if one.unique]
    plan.index = index_data

    for index, (row, patch) in enumerate(zip(rows, patches, strict=True), start=1):
        _tick(on_progress, "계획", index, len(rows))
        try:
            if isinstance(patch, AppError):
                raise patch
            plan.rows.append(
                _plan_row(
                    db,
                    user,
                    object_type,
                    defs,
                    by_key,
                    refs,
                    row,
                    index,
                    patch=patch,
                    index_data=index_data,
                    owner_workspace_id=owner_workspace_id,
                    aliases_mode=aliases_mode,
                    seen_keys=seen_keys,
                    seen_ids=seen_ids,
                    human_edits=human_edits,
                )
            )
        except AppError as caught:
            plan.rows.append(
                RowPlan(
                    row=index,
                    action="error",
                    label=str(row.get("label") or ""),
                    message=caught.message,
                )
            )
    return plan


def _plan_row(
    db: Session,
    user: User,
    object_type: ObjectType,
    defs: list[PropertyDef],
    by_key: dict[str, PropertyDef],
    refs: Refs,
    row: dict[str, Any],
    index: int,
    *,
    patch: dict[str, Any],
    index_data: _Index,
    owner_workspace_id: uuid.UUID | None,
    aliases_mode: str,
    seen_keys: dict[str, int],
    seen_ids: dict[str, int],
    human_edits: str = "keep",
) -> RowPlan:
    # 칸 값은 이미 읽었다 — 그때 붙은 말(별칭이 남의 이름이기도 하다 · 못 찾은 참조)을
    # 되살린다. 예전에는 그 말을 모으려고 줄을 **처음부터 다시 읽었다**(참조 풀이까지).
    said, blanked = index_data.notes.get(index, ([], []))
    refs.notes[:] = said
    refs.blanked_required[:] = blanked

    raw_id = _fixed(row, "id")
    raw_key = _fixed(row, "key")
    raw_label = _fixed(row, "label")
    raw_status = _fixed(row, "status")
    raw_description = _fixed(row, "description")
    raw_from = _fixed(row, "valid_from_year")
    raw_to = _fixed(row, "valid_to_year")
    raw_aliases = _fixed(row, "aliases")
    wanted_aliases: list[aliases.Incoming] | None = None
    long_aliases: list[str] = []
    if raw_aliases is not _MISSING:
        wanted_aliases, long_aliases = alias_values(raw_aliases)

    if (
        raw_status is not _MISSING
        and raw_status is not None
        and raw_status not in OBJECT_STATUSES
    ):
        raise InvalidValue(
            code("OBJECTS", 42),
            f"상태는 {', '.join(OBJECT_STATUSES)} 중 하나입니다: {raw_status}",
        )
    for name, raw in (("valid_from_year", raw_from), ("valid_to_year", raw_to)):
        if raw is not _MISSING and raw is not None:
            try:
                int(raw)
            except (TypeError, ValueError):
                raise InvalidValue(
                    code("OBJECTS", 42), f"{name}: 연도(숫자)여야 합니다: {raw}"
                ) from None

    # 어느 객체인가.
    existing: ObjectInstance | None = None
    if raw_id is not _MISSING and raw_id is not None:
        try:
            wanted = uuid.UUID(str(raw_id))
        except ValueError:
            raise InvalidValue(
                code("OBJECTS", 43), f"id 가 uuid 가 아닙니다: {raw_id}"
            ) from None
        if str(wanted) in seen_ids:
            raise InvalidValue(
                code("OBJECTS", 44), f"같은 id 가 {seen_ids[str(wanted)]}행에도 있습니다."
            )
        seen_ids[str(wanted)] = index
        existing = index_data.by_id.get(wanted)
        if existing is None or existing.id not in index_data.visible:
            raise InvalidValue(code("OBJECTS", 43), f"id 에 맞는 객체가 없습니다: {raw_id}")
    key = normalize_key(object_type, None if raw_key in (_MISSING, None) else str(raw_key))
    if existing is None and key is not None:
        if key in seen_keys:
            raise InvalidValue(
                code("OBJECTS", 44), f"같은 식별자가 {seen_keys[key]}행에도 있습니다: {key}"
            )
        seen_keys[key] = index
        existing = index_data.by_key.get(key)
        if existing is not None and existing.id not in index_data.visible:
            # 같은 식별자가 남의 부서에 있다 — 없는 것과 같은 말로 답하되 만들지도 못한다.
            raise InvalidValue(code("OBJECTS", 3), f"같은 식별자가 이미 있습니다: {key}")

    old_keys = renamed_history(object_type, row)
    old_key = old_keys[-1] if old_keys else None
    if old_key is not None:
        if key is None:
            raise InvalidValue(
                code("OBJECTS", 90),
                "renamed_from 을 적으면 key 에 **새 식별자**를 적어야 합니다.",
            )
        # **이력을 거꾸로 훑는다** — 받는 쪽이 들고 있는 것이 어느 판인지 모른다.
        previous = next(
            (found for one in reversed(old_keys) if (found := index_data.by_key.get(one))),
            None,
        )
        if previous is not None and previous.id not in index_data.visible:
            raise InvalidValue(
                code("OBJECTS", 90), f"옛 식별자의 객체를 볼 수 없습니다: {old_key}"
            )
        if existing is not None and previous is not None and previous.id != existing.id:
            # 둘을 하나로 만드는 것은 **합치기**가 할 일이다 — 파일이 조용히 하면 안 된다.
            raise InvalidValue(
                code("OBJECTS", 90),
                f"{old_key} 와 {key} 가 서로 다른 객체입니다 — 합치기(merge)로 하세요.",
            )
        if existing is None and previous is not None:
            existing = previous

    # 이 줄이 **새로 쓰게 될** 식별자(새로 만들거나 바꾸는 줄) — 같은 파일의 앞줄이 이미 그것을
    # 쓰기로 했으면 거절한다. 위의 `seen_keys` 는 식별자로 찾는 줄만 적어서, 「id 로 찾아 키를
    # 바꾸는 줄」 과 「그 키로 새로 만드는 줄」(또는 키를 바꾸는 두 줄)이 함께 통과해 같은
    # 식별자가 둘이 됐다(2026-10-08). 범위가 부서면 부서마다 따로 센다.
    key_slot: tuple[uuid.UUID | None, str] | None = None
    if key is not None and (existing is None or key != existing.key):
        key_slot = (
            (owner_workspace_id if existing is None else existing.owner_workspace_id)
            if object_type.key_scope == "workspace"
            else None,
            key,
        )
        earlier = index_data.keys_taken.get(key_slot)
        if earlier is not None and earlier != index:
            raise InvalidValue(
                code("OBJECTS", 44), f"같은 식별자를 이 파일의 {earlier}행도 씁니다: {key}"
            )
    if raw_label not in (_MISSING, None):
        require_label_fits(str(raw_label).strip())
    if raw_description not in (_MISSING, None):
        require_no_nul("설명", str(raw_description))

    if existing is None:
        if raw_label is _MISSING or raw_label is None or not str(raw_label).strip():
            raise InvalidValue(
                code("OBJECTS", 45), "새로 만들 행에는 label(이름)이 있어야 합니다."
            )
        if refs.blanked_required:
            # 새로 만드는 줄은 그 칸에 들어갈 값이 없다 — **이 줄만 건너뛴다.**
            return RowPlan(
                row=index,
                action="unchanged",
                label=str(raw_label).strip(),
                key=key,
                message=_joined(
                    "필수 참조를 찾지 못해 이 줄을 건너뜁니다 — "
                    + " · ".join(text for _key, text in refs.blanked_required),
                    *refs.notes,
                ),
                skipped=True,
            )
        properties = validate_properties(
            defs, {k: v for k, v in patch.items() if v is not None}, apply_defaults=True
        )
        _require_refs(refs, index_data.ref_defs, properties)
        _unique_clash(
            object_type,
            index_data.unique_defs,
            index_data,
            properties,
            owner_workspace_id=owner_workspace_id,
            exclude_id=None,
            row=index,
        )
        _claim_unique(
            index_data,
            index_data.unique_defs,
            properties,
            row=index,
            object_id=None,
            owner_workspace_id=owner_workspace_id,
        )
        if key_slot is not None:
            index_data.keys_taken[key_slot] = index
        skipped: list[str] = []
        double: list[str] = []
        if wanted_aliases:
            free, skipped, double = _split_free(
                index_data, wanted_aliases, exclude_id=None, row=index
            )
            wanted_aliases = _only(wanted_aliases, free)
        index_data.fresh[index] = properties
        return RowPlan(
            row=index,
            action="create",
            label=str(raw_label).strip(),
            key=key,
            changes=sorted(properties) + (["aliases"] if wanted_aliases else []),
            message=_joined(
                *refs.notes, _alias_note(skipped, long_aliases), _same_file_note(double)
            ),
        )

    # 고침 — 보낸 것만.
    _require_editable(db, user, index_data, existing.owner_workspace_id)
    if refs.blanked_required:
        current_props = existing.properties or {}
        empty = [
            text
            for prop_key, text in refs.blanked_required
            if current_props.get(prop_key) in (None, "", [])
        ]
        if empty:
            # 지금도 비어 있고 채울 것도 못 찾았다 — **이 줄만 건너뛴다**(필수 칸이라
            # 빈 채로는 저장이 안 된다).
            return RowPlan(
                row=index,
                action="unchanged",
                label=existing.label,
                key=existing.key,
                object_id=existing.id,
                message=_joined(
                    "필수 참조를 찾지 못해 이 줄을 건너뜁니다 — " + " · ".join(empty),
                    *refs.notes,
                ),
                skipped=True,
            )
        refs.notes.append(
            "찾지 못한 필수 참조는 그대로 둡니다 — "
            + " · ".join(text for _key, text in refs.blanked_required)
        )
    changes: list[str] = []
    if (
        raw_label is not _MISSING
        and raw_label is not None
        and str(raw_label).strip() != existing.label
    ):
        changes.append("label")
    if raw_description is not _MISSING and (raw_description or "") != (
        existing.description or ""
    ):
        changes.append("description")
    if raw_status is not _MISSING and raw_status is not None and raw_status != existing.status:
        changes.append("status")
    if (
        raw_from is not _MISSING
        and (None if raw_from is None else int(raw_from)) != existing.valid_from_year
    ):
        changes.append("valid_from_year")
    if (
        raw_to is not _MISSING
        and (None if raw_to is None else int(raw_to)) != existing.valid_to_year
    ):
        changes.append("valid_to_year")
    alias_skipped: list[str] = []
    alias_double: list[str] = []
    if wanted_aliases is not None:
        free, alias_skipped, alias_double = _split_free(
            index_data, wanted_aliases, exclude_id=existing.id, row=index
        )
        wanted_aliases = _only(wanted_aliases, free)
        current_aliases = index_data.human.get(existing.id, [])
        have = {compare_key(one.value) for one in current_aliases}
        unseen = {compare_key(one.value) for one in current_aliases if one.verified_at is None}
        if aliases_mode == "add":
            if [one for one in wanted_aliases if compare_key(one.value) not in have]:
                changes.append("aliases")
        elif [compare_key(a.value) for a in wanted_aliases] != [
            compare_key(a.value) for a in current_aliases
        ]:
            changes.append("aliases")
        if "aliases" not in changes and [
            one for one in wanted_aliases if one.verified and compare_key(one.value) in unseen
        ]:
            # **보낸 쪽에서 사람이 본 것**이 이쪽에는 아직 검수 대기다 — 값은 같아도 바뀐다.
            changes.append("aliases")
    rename_note = ""
    if key is not None and key != existing.key:
        require_key_free(
            db,
            object_type,
            key,
            owner_workspace_id=existing.owner_workspace_id,
            exclude_id=existing.id,
        )
        changes.append("key")
        if old_key is not None:
            rename_note = (
                f"식별자를 {existing.key} → {key} 로 바꾸고 옛 것을 별칭으로 남깁니다"
            )
    cleaned: dict[str, Any] = {}
    if patch:
        # 지금 정의에 없는 저장값(지운 속성의 값)은 검사에서 빼고 그대로 남긴다.
        cleaned = patched_properties(defs, existing.properties, patch)
        index_data.checked[index] = cleaned
        _require_refs(refs, index_data.ref_defs, cleaned)
        _unique_clash(
            object_type,
            index_data.unique_defs,
            index_data,
            cleaned,
            owner_workspace_id=existing.owner_workspace_id,
            exclude_id=existing.id,
            row=index,
        )
        current = existing.properties or {}
        for prop_key in patch:
            if current.get(prop_key) != cleaned.get(prop_key):
                changes.append(prop_key)
    # **사람이 고친 칸은 비켜 간다.** 파일로 넣기는 같은 식별자면 덮으므로, 원천을 다시 정제해
    # 넣으면 사람이 화면에서 고친 값이 조용히 사라진다 — 고친 사람은 그 사실을 모른다.
    # 무엇을 안 덮었는지 줄에 적는다(수만 말하면 자기 칸이 그중에 있는지 알 수 없다).
    kept: list[str] = []
    if human_edits == "keep" and changes:
        kept = humanedits.protected(existing, _markers(changes, by_key))
        if kept:
            bare = {_bare(one) for one in kept}
            changes = [one for one in changes if one not in bare]
    # 실제로 쓰게 될 것만 적어 둔다 — 같은 파일의 뒷줄이 본다(비켜 간 칸은 안 쓴다).
    _claim_unique(
        index_data,
        index_data.unique_defs,
        {one: cleaned.get(one) for one in changes if one in cleaned},
        row=index,
        object_id=existing.id,
        owner_workspace_id=existing.owner_workspace_id,
    )
    if key_slot is not None and "key" in changes:
        index_data.keys_taken[key_slot] = index
    return RowPlan(
        row=index,
        action="update" if changes else "unchanged",
        label=existing.label,
        # 바꿀 식별자가 있으면 그것 — 적용이 이 값을 쓴다.
        key=key if key is not None else existing.key,
        object_id=existing.id,
        changes=changes,
        message=_joined(
            rename_note,
            *refs.notes,
            humanedits.note(kept, defs),
            _alias_note(alias_skipped, long_aliases),
            _same_file_note(alias_double),
        ),
    )


def _markers(changes: list[str], by_key: dict[str, PropertyDef]) -> list[str]:
    """바뀔 칸 이름 → **표시의 이름**(`properties.<키>`). 고정 칸 이름이 이긴다 —
    `label` 이라는 속성이 있으면 둘이 같은 글자가 되는데, 그때는 고정 칸 쪽으로 읽는다."""
    out: list[str] = []
    for one in changes:
        if one in humanedits.FIXED:
            out.append(one)
        elif one in by_key:
            out.append(f"{humanedits.PROP}{one}")
    return out


def _bare(marker: str) -> str:
    return marker[len(humanedits.PROP) :] if marker.startswith(humanedits.PROP) else marker


def _can_see(db: Session, user: User, row: ObjectInstance) -> bool:
    return (
        db.scalar(
            select(ObjectInstance.id).where(
                ObjectInstance.id == row.id,
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
        is not None
    )


#: 새 줄을 이만큼 모으면 넣는다 — 다 모았다가 끝에 한 번 넣으면 5만 줄의 속성이 끝까지
#: 메모리에 있고, 진행률이 「적용」 끝에서 한참 멈춘다.
WRITE_EVERY = 5000


class _Writes:
    """적용이 쓰는 줄 — **새** 객체(또는 선) · 감사 · 되돌릴 기록을 모았다가 COPY 로 넣고,
    **고친** 객체(선)는 모았다가 덩어리 UPDATE 로 쓴다(`shared/copyin.py`). 고치는 줄의 값은
    예전처럼 ORM 객체에서 읽고 고친다(속성 · 이력 표시 · 별칭의 「바뀐 때」) — 쓰기만 묶는다.

    ⚠️ 왜: 줄마다 ORM 객체를 두면 flush 가 그것을 1,000줄짜리 `INSERT … RETURNING` 으로
       보내는데, psycopg 가 그 긴 문장을 덩어리마다 다시 쪼갰다 — 5만 줄 객체 적용 40초 중
       flush 가 25초, 관계 적용은 22~25초 중 대부분이었다(2026-10-09 실측).
    ⚠️ 고친 줄도 flush 에 맡기면 줄마다 UPDATE 한 문장이고, `objects` 의 문장 단위 트리거(참조
       색인)가 **줄마다** 돈다 — 5만 줄 한 칸 고치기 41초 중 UPDATE 가 25초였다(2026-10-10).
       덩어리 UPDATE 는 감사 기록보다 **먼저** 쓴다 — `audit.Batch.write` 의 flush 가 고친
       객체를 줄마다 보내기 전에.
    ⚠️ 새 줄이 **먼저** 들어간다 — 별칭(외래키)은 그 뒤에 붙인다. 감사 기록은 부른 차례
       그대로 들어간다 — 그래서 모아 둔 줄보다 **뒤에** 부른 `audit.record`(ORM)가 있으면 그
       앞에서 쓴다(관계의 원 표 선 · 끊을 선). 되돌릴 기록의 차례(`seq`)는 부를 때 매긴다
       (`journal.Batch`).
    ⚠️ 표를 보는 검사(개수 제약 · 순환)는 쓰지 않은 줄을 못 본다 — 그 앞에서 `write` 한다.

    검토함의 「지워진 것을 가리키는 칸」 도 이 길로 쓴다(`objects/review.py` 의
    `_write_ref_changes` — 줄당 5ms 이던 일괄 수정의 쓰기를 갈아 끼웠다, 2026-10-10).
    """

    def __init__(self, db: Session, table: Any) -> None:
        self.db = db
        self.table = cast("Table", table)
        self.rows: list[dict[str, Any]] = []
        self.changed: list[Any] = []
        """고친 ORM 객체(선) — 바뀐 칸이 없는 것은 `update_rows` 가 건너뛴다(flush 와 같다)."""
        self.audit = audit.Batch(db)
        self.undo = journal.Batch(db)

    def maybe(self) -> None:
        """`WRITE_EVERY` 를 넘었으면 넣는다."""
        if (
            max(len(self.rows), len(self.changed), len(self.audit.rows), len(self.undo.rows))
            >= WRITE_EVERY
        ):
            self.write()

    def write(self) -> None:
        copyin.copy_rows(self.db, self.table, self.rows)
        self.rows.clear()
        self.write_changed()
        self.audit.write()
        self.undo.write()

    def write_changed(self) -> None:
        """고친 객체만 지금 쓴다 — 곧 flush 할 자리(별칭 맞추기) 앞에서. flush 는 고친 객체를
        줄마다 보내므로, 그 전에 덩어리로 써 두면 flush 에는 그 뒤에 고친 것만 남는다."""
        copyin.update_rows(self.db, self.changed)
        self.changed.clear()


def apply_objects(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    *,
    owner_workspace_id: uuid.UUID | None,
    source: str = "",
    aliases_mode: str = "add",
    blank_missing: bool = False,
    pending: dict[str, set[str]] | None = None,
    human_edits: str = "keep",
    max_rows: int = MAX_ROWS,
    on_progress: Progress = None,
    before_apply: Callable[[Plan], None] | None = None,
    commit: bool = True,
    lock: bool = True,
    evidence: Sequence[dict[str, Any] | None] | None = None,
    system_feed: bool = False,
    flow_path: str = "import",
    mark: dict[str, Any] | None = None,
) -> Plan:
    """계획을 다시 세우고, 오류가 없을 때만 **한 트랜잭션으로** 넣는다.

    `flow_path` 는 상태 흐름(ADR 0121)의 기록에 적을 길 — 파일 가져오기(`import`) · 묶음
    (`bundle`) · 데이터 소스(`datasource`). 이 길은 흐름 밖이어도 막지 않고 적기만 한다.

    `mark` 는 만든 · 고친 객체의 기록에 붙이는 표식(`apply_relations` 의 것과 같다 — `_` 로
    시작하는 키라 이력 · 알림이 칸으로 안 읽는다). 데이터 소스가 제 표식(`_datasource`)을 달아
    AI 활용 현황이 그 객체를 「데이터 소스」 로 센다 — 예전에는 선에만 달아 같은 동기화의
    객체가 「작업」 으로 갈렸다(2026-12-19 점검 M4).

    `evidence` 는 행과 같은 차례의 근거(ADR 0110 — 묶음의 `sources`) — 그 줄이 만든 · 고친
    객체의 감사 기록에 `_evidence` 로 싣는다. 「그대로」 인 줄은 기록이 없어 안 남는다.

    `pending` 을 주면 이 묶음이 만들 객체를 가리키는 칸은 빼고 넣는다(`Plan.deferred` — 부르는
    쪽이 다 넣은 뒤 채운다). `commit` 이 거짓이면 끝에서 커밋하지 않고 보내기만 한다(`flush`)
    — 부르는 쪽이 여러 조각과 그 뒤의 일을 한 트랜잭션으로 묶는다(데이터 소스, ADR 0089).

    계획을 다시 세우는 이유: 미리 보기와 적용 사이에 다른 사람이 무엇을 바꿨을 수
    있다. 그때 옛 계획대로 넣으면 그 사람의 변경이 조용히 덮인다. `before_apply` 는
    그 새 계획을 **쓰기 전에** 보는 자리다 — 워커가 미리 본 지문과 견준다. 끝에서
    커밋하므로, 쓰고 난 뒤에 견주면 늦다.

    **계획을 다시 세우기 전에 타입을 혼자 쓰기로 잡는다**(`keylock`) — 계획이 본 「없음」 과
    넣기 사이에 같은 식별자 · 유일 값이 끼지 못하게. 시간이 다 돼 다시 보낸 행으로 넣기 둘이
    함께 들면, 둘째는 첫째가 끝난 뒤에 계획을 세워 첫째가 만든 것을 「그대로」 로 본다.
    `lock=False` 는 **되돌릴 미리 보기**(묶음 가져오기의 미리 보기 — 바깥이 롤백한다)만 쓴다 —
    남지 않을 쓰기로 그 타입의 만들기 · 고치기를 몇 분씩 세우지 않는다.
    """
    if lock:
        keylock.hold_type(db, object_type, properties_of(db, object_type.id))
    plan = plan_objects(
        db,
        user,
        object_type,
        rows,
        owner_workspace_id=owner_workspace_id,
        source=source,
        aliases_mode=aliases_mode,
        pending=pending,
        blank_missing=blank_missing,
        human_edits=human_edits,
        max_rows=max_rows,
        on_progress=on_progress,
        system_feed=system_feed,
    )
    if not plan.ok:
        return plan
    if before_apply is not None:
        before_apply(plan)

    defs = [d for d in properties_of(db, object_type.id) if d.data_type not in DETACHED_KINDS]
    # 계획이 미리 읽은 것을 그대로 쓴다 — 방금 세운 계획이라 같은 트랜잭션의 같은 사실이다.
    # 칸 값(패치)도 그렇다: 예전에는 여기서 참조 대상을 처음부터 다시 읽고 줄마다 다시 풀었다.
    index_data = plan.index if isinstance(plan.index, _Index) else _Index()
    # 새로 만든 객체의 별칭은 **모았다가 한 번에** 넣는다(아래) — 객체가 먼저 들어가야
    # 외래키가 선다.
    fresh_aliases: list[tuple[uuid.UUID, list[aliases.Incoming]]] = []
    # **새 줄은 모았다가 COPY 로, 고친 줄은 덩어리 UPDATE 로 쓴다**(`_Writes`).
    writes = _Writes(db, ObjectInstance.__table__)
    # 이 적용에서 이미 고친 객체 — 같은 객체를 두 줄이 가리키면(id 로 하나, 식별자로 하나)
    # 뒷줄은 앞줄이 고친 값 위에 다시 맞춘다(계획이 검증한 것은 앞줄 전의 값이다).
    touched: set[uuid.UUID] = set()
    # 상태 흐름의 기록 — 흐름이 없는 타입이면 질의 하나 뒤로 아무 일도 없다.
    flows = flow_services.Recorder(db, object_type.id, path=flow_path, user=user)

    for row_plan, row in zip(plan.rows, rows, strict=True):
        _tick(on_progress, "적용", row_plan.row, len(rows))
        if row_plan.action == "unchanged":
            continue
        proof = _proof(evidence, row_plan.row)
        patch = index_data.patches[row_plan.row - 1]
        if isinstance(patch, AppError):  # pragma: no cover - 오류 줄이 있으면 적용하지 않는다
            raise patch
        raw_label = _fixed(row, "label")
        raw_description = _fixed(row, "description")
        raw_status = _fixed(row, "status")
        raw_from = _fixed(row, "valid_from_year")
        raw_to = _fixed(row, "valid_to_year")

        if row_plan.action == "create":
            # **id 를 여기서 정한다** — 그래야 별칭 · 감사 기록이 객체가 들어가기를 기다리지
            # 않는다.
            made = uuid.uuid4()
            name = f"{object_type.slug}:{row_plan.label}"
            writes.rows.append(
                {
                    "id": made,
                    "type_id": object_type.id,
                    "key": row_plan.key,
                    "label": row_plan.label,
                    "description": ""
                    if raw_description in (_MISSING, None)
                    else str(raw_description),
                    # 계획이 검증한 그대로(기본값까지) — 같은 값을 다시 검증하던 자리다.
                    "properties": index_data.fresh[row_plan.row],
                    "status": "active" if raw_status in (_MISSING, None) else str(raw_status),
                    "owner_workspace_id": owner_workspace_id,
                    "valid_from_year": None if raw_from in (_MISSING, None) else int(raw_from),
                    "valid_to_year": None if raw_to in (_MISSING, None) else int(raw_to),
                    "created_by_id": user.id,
                }
            )
            row_plan.object_id = made
            # **되돌릴 자리를 적는다** — 판이 열려 있을 때만(묶음). `audit="summary"` 로
            # 줄마다의 기록을 끈 백필도 이것으로 되돌린다.
            writes.undo.created("objects", made, label=name)
            raw_aliases = _fixed(row, "aliases")
            if raw_aliases is not _MISSING and raw_aliases is not None:
                # 계획에서 가른 대로 — 남이 쓰는 별칭은 여기서도 빠진다. **미리 읽은 것으로**
                # 가르고, 붙인 것은 거기에 적어 둔다: 같은 파일의 뒷줄이 그것을 봐야 한다.
                asked = alias_values(raw_aliases)[0]
                free, _taken, _double = _split_free(index_data, asked, exclude_id=made)
                if free:
                    fresh_aliases.append((made, _only(asked, free)))
                    _remember(index_data, free, made)
            writes.audit.record(
                action="object.create",
                actor=user,
                target_table="objects",
                target_id=made,
                target_label=name,
                workspace_id=owner_workspace_id,
                changes={**(mark or {}), **(proof or {})} or None,
                reason="일괄 가져오기",
            )
            flows.add(made, None, index_data.fresh[row_plan.row], creating=True)
            writes.maybe()
            continue

        found = db.get(ObjectInstance, row_plan.object_id)
        if found is None:  # pragma: no cover - 방금 계획에서 찾았다
            continue
        target = found
        before = audit_state(target)
        # **계획과 같은 판정을 한다.** 계획이 「그대로 둡니다」 라고 적은 칸을 적용이 덮으면,
        # 사람이 읽은 계획과 들어간 것이 다르다 — 그것이 가장 나쁜 어긋남이다.
        guard: set[str] = set()
        if human_edits == "keep":
            guard = set(
                humanedits.protected(
                    target,
                    [*humanedits.FIXED, *(f"{humanedits.PROP}{one}" for one in patch)],
                )
            )
        if "label" not in guard and raw_label not in (_MISSING, None):
            target.label = str(raw_label).strip()
        if "description" not in guard and raw_description is not _MISSING:
            target.description = raw_description or ""
        if "status" not in guard and raw_status not in (_MISSING, None):
            target.status = str(raw_status)
        if "valid_from_year" not in guard and raw_from is not _MISSING:
            target.valid_from_year = None if raw_from is None else int(raw_from)
        if "valid_to_year" not in guard and raw_to is not _MISSING:
            target.valid_to_year = None if raw_to is None else int(raw_to)
        keep_old_key: str | None = None
        if row_plan.key is not None and "key" in row_plan.changes:
            if target.key:
                # **옛 식별자를 남긴다.** 별칭으로(그 번호로 적힌 문서 · 사람의 기억이 있다)
                # 그리고 목록으로도 — 그래야 쌍둥이 · 코어 API 가 같은 것이 둘이 되지 않게
                # 제 식별자를 옮긴다. 목록인 이유: 동기화 사이에 두 번 바뀔 수 있다.
                key_history.remember(target, target.key, row_plan.key)
                if renamed_from(object_type, row) is not None:
                    keep_old_key = target.key
            target.key = row_plan.key
        if "aliases" in row_plan.changes:
            raw_aliases = _fixed(row, "aliases")
            asked = alias_values(raw_aliases)[0]
            free, _taken, _double = _split_free(index_data, asked, exclude_id=target.id)
            before_names = [one.value for one in index_data.human.get(target.id, [])]
            kept = aliases.dump(index_data.human.get(target.id, []))
            # 별칭 맞추기는 끝에서 flush 한다 — 그 앞에 모아 둔 고친 객체를 덩어리로 쓴다(안
            # 쓰면 그 flush 가 앞줄들을 줄마다 보낸다).
            writes.write_changed()
            _was, became = aliases.set_human(
                db, target, object_type, _only(asked, free), mode=aliases_mode
            )
            # 별칭은 다른 표의 행이라 `audit_state` 에 없다 — 되돌릴 기록에 따로 적는다.
            # 출처 · 메모 · 검수 여부까지 적어야 되돌린 별칭이 「기계가 방금 붙인 것」 으로
            # 되살아나지 않는다.
            journal.changed(
                db,
                "object_aliases",
                target.id,
                before={"aliases": kept},
                after={"aliases": became},
                label=f"{object_type.slug}:{target.label} 별칭",
            )
            _remember(index_data, free, target.id)
            if aliases_mode == "replace":
                # **뺀 별칭은 미리 읽은 목록에서도 뺀다** — 같은 파일의 뒷줄이 그것을
                # 가져갈 수 있어야 한다(예전에는 두 번 넣어야 옮겨졌다).
                _forget(index_data, [one for one in before_names if one not in free])
        if keep_old_key is not None:
            # 별칭을 맞춘 **뒤에** 더한다 — `replace` 면 앞에서 더한 것이 지워진다.
            free, _taken, _double = _split_free(
                index_data, [aliases.Incoming(value=keep_old_key)], exclude_id=target.id
            )
            if free:
                writes.write_changed()
                was, became = aliases.set_human(db, target, object_type, free, mode="add")
                if became != was:
                    # 옛 식별자를 남긴 별칭도 되돌릴 기록에 — 안 적던 때는 판을 되돌려 식별자가
                    # 옛 값으로 돌아가도 이 별칭이 남았다(2026-12-19 점검). `key` 는 「식별자가
                    # 이 값으로 돌아갔을 때만 뺀다」 는 표시다(`bundles/undo.py` 의 `_alias`).
                    journal.changed(
                        db,
                        "object_aliases",
                        target.id,
                        before={"aliases": was, "key": keep_old_key},
                        after={"aliases": became},
                        label=(
                            f"{object_type.slug}:{target.label} 별칭(옛 식별자 {keep_old_key})"
                        ),
                    )
                _remember(index_data, free, target.id)
        if patch:
            guarded = {_bare(one) for one in guard if one.startswith(humanedits.PROP)}
            sending = {key: value for key, value in patch.items() if key not in guarded}
            checked = index_data.checked.get(row_plan.row)
            if sending and checked is not None and not guarded and target.id not in touched:
                # 계획이 **같은 값 · 같은 패치**를 같은 정의로 검증했다 — 그대로 쓴다.
                target.properties = checked
            elif sending:
                target.properties = patched_properties(defs, target.properties, sending)
        touched.add(target.id)
        after = audit_state(target)
        released: dict[str, str] = {}
        if human_edits == "overwrite":
            # 사람이 「덮어라」 고 정했다 — 덮은 칸은 이제 파일의 값이니 표시를 지운다.
            # 안 지우면 다음 적재가 또 「사람이 고친 칸」 으로 보고 비켜 간다. 지운 표시는
            # 되돌릴 기록에 함께 적는다 — 이 판을 되돌리면 표시도 돌아온다
            # (`journal.HUMAN_EDITS`).
            released = humanedits.release(target, humanedits.changed_fields(before, after))
        moved = audit.diff(before, after)
        flows.add(target.id, before["properties"], after["properties"])
        journal.changed(
            db,
            "objects",
            target.id,
            before={
                **{key: one["before"] for key, one in moved.items()},
                **({journal.HUMAN_EDITS: released} if released else {}),
            },
            after={key: one["after"] for key, one in moved.items()},
            label=f"{object_type.slug}:{target.label}",
        )
        writes.audit.record(
            action="object.update",
            actor=user,
            target_table="objects",
            target_id=target.id,
            target_label=f"{object_type.slug}:{target.label}",
            workspace_id=target.owner_workspace_id,
            changes={**moved, **(mark or {}), **(proof or {})},
            reason="일괄 가져오기",
        )
        writes.changed.append(target)
        writes.maybe()

    # 남은 것을 넣는다 — **묶음 한 줄(`object.import`)보다 먼저**: 감사의 차례(`seq`)는 넣는
    # 차례다.
    writes.write()
    # 객체가 들어간 **뒤에** 별칭 · 흐름의 기록을 넣는다(외래키).
    for made, values in fresh_aliases:
        aliases.add_fresh(db, made, object_type, values)
    flows.flush()

    counts = plan.counts
    audit.record(
        db,
        action="object.import",
        actor=user,
        target_table="objects",
        target_id=None,
        target_label=object_type.slug,
        workspace_id=owner_workspace_id,
        changes={"rows": len(rows), **counts},
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return plan


# --- 내보내기 --------------------------------------------------------------------


def export_columns(defs: list[PropertyDef]) -> list[str]:
    # `renamed_from` · `previous_keys` 는 템플릿 · 내보내기에 안 넣는다 — 늘 비는 열이 늘고,
    # 내보낸 것을 그대로 올리면 뜻 없는 칸이 된다. 키를 바꿀 때만 손으로 더하는 열이다.
    fixed = [one for one in FIXED_COLUMNS if one not in ("renamed_from", "previous_keys")]
    return [*fixed, *(d.key for d in defs if d.data_type not in DETACHED_KINDS)]


def export_rows(
    db: Session,
    defs: list[PropertyDef],
    rows: list[ObjectInstance],
    *,
    viewer: User | None = None,
) -> list[dict[str, Any]]:
    """저장된 모양 → 파일의 모양.

    참조는 상대의 **식별자**(없으면 이름)로 — 다시 넣을 수 있게. `viewer` 가 **못 보는**
    상대는 비운다 — 식별자 · 이름 · id 어느 것도 싣지 않는다(내보내기라고 남의 부서 것이 새면
    화면에서 가린 것을 파일이 연다, 2026-10-08). 빈 칸은 다시 넣을 때 「안 건드림」 이라 그
    파일을 그대로 다시 올려도 그 값은 지워지지 않는다.
    """
    ref_keys = [d.key for d in defs if d.data_type == "object_ref"]
    wanted: set[uuid.UUID] = set()
    for row in rows:
        for key in ref_keys:
            raw = (row.properties or {}).get(key)
            for item in raw if isinstance(raw, list) else [raw]:
                if isinstance(item, str):
                    try:
                        wanted.add(uuid.UUID(item))
                    except ValueError:
                        continue
    names: dict[str, str] = {}
    hidden: set[str] = set()
    # 칸 셋만, 나눠서 — 덩어리 하나가 가리키는 상대가 수만 개일 수 있다.
    seen = (
        visible_owner_clause(viewer, ObjectInstance.owner_workspace_id)
        if viewer is not None
        else None
    )
    for batch in chunks(wanted):
        columns: list[Any] = [ObjectInstance.id, ObjectInstance.key, ObjectInstance.label]
        if seen is not None:
            columns.append(seen.label("seen"))
        for found in db.execute(select(*columns).where(ObjectInstance.id.in_(batch))):
            if seen is not None and not found[3]:
                hidden.add(str(found[0]))
                continue
            names[str(found[0])] = found[1] or found[2]

    names_of = aliases.human_of(db, [row.id for row in rows])
    limits = viewlimits.limits_of(viewer)
    out: list[dict[str, Any]] = []
    for row in rows:
        record: dict[str, Any] = {
            "id": str(row.id),
            "key": row.key or "",
            "label": row.label,
            "description": row.description or "",
            "aliases": MULTI_SEP.join(names_of.get(row.id, [])),
            "status": row.status,
            "valid_from_year": row.valid_from_year if row.valid_from_year is not None else "",
            "valid_to_year": row.valid_to_year if row.valid_to_year is not None else "",
        }
        values = row.properties or {}
        # 보는 사람에게 가려진 칸(열람 제한, ADR 0112)은 싣지 않는다 — 열을 빼도 줄이 값을 들고
        # 있으면 다른 길(JSON)로 샌다.
        masked = limits.masked_keys(row.type_id)
        for d in defs:
            if d.data_type in DETACHED_KINDS or d.key in masked:
                continue
            raw = values.get(d.key)
            if raw is None:
                record[d.key] = ""
                continue
            items = raw if isinstance(raw, list) else [raw]
            if d.data_type == "object_ref":
                items = [
                    names.get(str(item), str(item))
                    for item in items
                    if str(item) not in hidden
                ]
            elif d.data_type == "bool":
                items = ["예" if item else "아니오" for item in items]
            record[d.key] = (
                MULTI_SEP.join(str(item) for item in items)
                if d.multi
                else (items[0] if items else "")
            )
        out.append(record)
    return out


def to_csv(columns: list[str], rows: list[dict[str, Any]]) -> bytes:
    """엑셀이 한글을 안 깨뜨리게 BOM 을 붙인다."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return ("﻿" + buffer.getvalue()).encode("utf-8")


# --- 관계 -----------------------------------------------------------------------

RELATION_BASE = ("src", "relation", "dst", "evidence_note")
RELATION_PERIOD = ("valid_from", "valid_to")
RELATION_COLUMNS = (*RELATION_BASE, *RELATION_PERIOD)
"""관계 파일의 **고정 열.** 그 밖의 열은 **관계 종류의 속성**으로 읽는다 —
`property_defs.owner_kind='relation'` 이 모양을 정한다(근거 건수 · 근거 종류처럼).

`valid_from`(포함) · `valid_to`(제외)는 유효 기간(ADR 0039) — 유효 기간을 받는 관계 종류의
줄만 적는다(다른 종류의 줄에 적으면 그 줄이 거절된다). 같은 두 객체 · 같은 종류의 줄이 기간을
달리해 여럿일 수 있다. 내보내기는 **그런 종류가 든 파일에만** 두 열을 싣는다 — 기간을 안 쓰는
설치의 파일 모양은 예전 그대로다(`relation_columns_of`)."""


def relation_columns_of(records: list[dict[str, Any]]) -> list[str]:
    """내보낼 관계 파일의 열 — 고정 넷, 기간 둘(실린 줄이 있을 때만), 관계 속성(가나다순).
    **열은 나온 줄에서 모은다** — 고정 넷만 적으면 관계에 붙은 값(근거 건수 · 근거 종류 …)이
    파일에서 조용히 빠지고, 그 파일을 다시 넣으면 그 값이 사라진다."""
    keys = {key for one in records for key in one}
    period = [one for one in RELATION_PERIOD if one in keys]
    extra = sorted(keys - set(RELATION_COLUMNS))
    return [*RELATION_BASE, *period, *extra]


#: 근거 메모의 길이 — 표의 칸(`evidence_note` String(500))과 같다. 화면 요청은 스키마가 본다.
EVIDENCE_MAX = 500

RELATION_PIN = ("pinned_revision", "pinned_at", "pinned_stale")
"""계보 선의 고정(ADR 0041) — **묶음이 싣는 칸**(사람의 관계 파일 내보내기에는 없다). 실려 오면
새 선 · 있는 선에 그대로 박는다(트리거가 새로 박지 않는다 — 허브의 「Rev.C 기준」 이 받는
쪽에서도 Rev.C 다). 원천 타입에 개정 칸이 없는 선은 고정 시각이 그 설치의 시계라 판정을 옮긴다
(`pinned_stale`, `lineage.settle_carried`). 계보 종류가 아닌 줄에 적은 값은 버린다."""

RELATION_RESERVED = (*RELATION_COLUMNS, *RELATION_PIN, "properties", "dst_type")
"""속성으로 읽지 않는 이름 — CSV 는 칸을 펼쳐 적고(`n`, `basis`), JSON · 허브 묶음은
`properties` 객체로 적는다. **같은 정의로 같게 검사한다.**

`dst_type` 은 고르는 열이다 — 도착점을 **어느 타입에서** 찾을지(`_dst_allowed`). 끝이
인터페이스인 종류는 구현 타입이 여럿이고 `key` 는 타입 안에서만 하나라, 두 구현 타입에 같은
식별자가 있으면 그 줄은 「여러 타입에 있습니다」 로 막혔다. 코어 창구의 선은 늘 이 값을
싣는다."""


def _dst_hint(row: dict[str, Any]) -> str:
    """줄이 적은 도착 타입 — 없으면 빈 글자."""
    return str(row.get("dst_type") or "").strip()


def _dst_memo(kind: RelationType, hint: str) -> str:
    """도착점 기억의 자리 — **도착 타입을 적은 줄은 따로 기억한다**(같은 글자라도 다른 타입의
    다른 객체다)."""
    return f"dst:{kind.slug}:{hint}" if hint else f"dst:{kind.slug}"


Span = tuple[date | None, date | None]


@dataclass(frozen=True)
class _Carried:
    """줄에 실려 온 고정(묶음)."""

    revision: str | None
    at: datetime
    stale: bool


def _row_pin(kind: RelationType, row: dict[str, Any]) -> _Carried | None:
    """계보 종류의 줄에 실려 온 고정 — 없거나 계보 종류가 아니면 None. 시각을 못 읽으면 그 줄의
    오류다(조용히 버리면 받는 쪽이 새로 박아 허브의 기준이 사라진다)."""
    if kind.lineage_source not in ("src", "dst"):
        return None
    raw = row.get("pinned_at")
    if raw in (None, ""):
        return None
    try:
        at = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
    except ValueError:
        raise InvalidValue(
            code("OBJECTS", 136), f"pinned_at: 고정 시각은 ISO 시각이어야 합니다: {raw!r}"
        ) from None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    revision = row.get("pinned_revision")
    return _Carried(
        revision=None if revision is None else str(revision),
        at=at,
        stale=bool(row.get("pinned_stale")),
    )


def _pin_changed(carried: _Carried, state: lineage.PinState | None) -> list[str]:
    """실려 온 고정이 있는 선과 **뜻이** 다른가 — 개정 칸이 있으면 고정 개정이, 없으면 낡음
    판정이(시각은 설치마다 다른 시계라 견주지 않는다). 다르면 바뀐 칸 이름."""
    if state is None:
        return []
    if state.revision_key:
        return ["pinned_revision"] if carried.revision != state.pinned_revision else []
    return ["pinned_at"] if carried.stale != state.stale else []


def _pin_state_of(
    db: Session, memo: _RelIndex, edge: ObjectRelation
) -> lineage.PinState | None:
    """있는 선의 지금 고정 판정 — 미리 읽어 둔 선은 한 질의로(`memo.pins`)."""
    if memo.pins is None:
        memo.pins = lineage.pin_states(
            db, [one.id for found in memo.edges.values() for one in found]
        )
    if edge.id not in memo.pins:
        memo.pins.update(lineage.pin_states(db, [edge.id]))
    return memo.pins.get(edge.id)


def _row_period(kind: RelationType, row: dict[str, Any]) -> Span:
    """줄의 유효 기간 — 빈 칸은 열린 끝. 날짜 칸과 같은 표기를 받는다(`2026.3.1` ·
    `2026년 3월 1일`). 꺼진 종류에 적었거나 시작일이 끝날보다 늦으면 그 줄의 오류다."""
    found: list[date | None] = []
    for name, said in (("valid_from", "유효 기간 시작일"), ("valid_to", "유효 기간 끝날")):
        raw = row.get(name)
        text = raw.isoformat() if isinstance(raw, date) else str(raw or "").strip()
        if not text:
            found.append(None)
            continue
        try:
            found.append(date.fromisoformat(text))
            continue
        except ValueError:
            pass
        try:
            value, dropped = conversion.parse_date(text)
        except conversion.Unconvertible:
            value, dropped = "", True
        if dropped or not value:
            raise InvalidValue(
                code("OBJECTS", 127), f"{name}: {said}은 날짜(YYYY-MM-DD)여야 합니다: {text!r}"
            )
        found.append(date.fromisoformat(value))
    return edges.checked_period(kind, found[0], found[1])


def _spans_meet(a: Span, b: Span) -> bool:
    """두 반열린 기간 [from, to) 가 겹치나 — 빈 끝은 열린 끝(`edges.overlaps` 와 같은 뜻)."""
    a_from, a_to = a
    b_from, b_to = b
    return (a_to is None or b_from is None or b_from < a_to) and (
        b_to is None or a_from is None or a_from < b_to
    )


def _relation_defs_all(db: Session, kinds: list[RelationType]) -> dict[str, list[PropertyDef]]:
    """관계 종류들의 속성 정의를 **한 질의로** — slug → 정의(적은 차례)."""
    out: dict[str, list[PropertyDef]] = {one.slug: [] for one in kinds}
    if not kinds:
        return out
    by_id = {one.id: one.slug for one in kinds}
    for row in db.scalars(
        select(PropertyDef)
        .where(PropertyDef.owner_kind == "relation", PropertyDef.owner_id.in_(list(by_id)))
        .order_by(PropertyDef.sort_order, PropertyDef.id)
    ):
        out[by_id[row.owner_id]].append(row)
    return out


def relation_defs(db: Session, kind: RelationType) -> list[PropertyDef]:
    """이 관계 종류의 속성 정의 — 적은 차례로."""
    return list(
        db.scalars(
            select(PropertyDef)
            .where(PropertyDef.owner_kind == "relation", PropertyDef.owner_id == kind.id)
            .order_by(PropertyDef.sort_order, PropertyDef.id)
        )
    )


def _relation_properties(
    db: Session,
    kind: RelationType,
    row: dict[str, Any],
    refs: Refs,
    *,
    fresh: bool = True,
    defs: list[PropertyDef] | None = None,
) -> dict[str, Any]:
    """관계 한 줄의 속성 — 고정 열 밖의 칸을 그 종류의 정의로 읽는다.

    **모르는 키는 거절한다**(정의가 없는 칸). 조용히 버리면 넣은 사람은 들어간 줄 알고,
    그 사실은 아무 데도 안 적힌다.

    ⚠️ **빈 칸은 그 종류의 칸이 아니어도 된다.** 한 파일에 여러 관계 종류가 섞이면 열은
       합집합이라, 다른 종류의 열은 그 줄에서 빈 칸으로 온다 — 그것을 「없는 속성」 으로
       거절하면 섞인 파일을 아예 못 넣는다(실측).
    ⚠️ `fresh` 가 거짓이면(고칠 때) **기본값을 넣지 않는다.** 넣으면 사람이 화면에서 고쳐
       둔 값을 기본값이 조용히 덮는다 — 파일에 그 칸이 없는데도.
    """
    defs = relation_defs(db, kind) if defs is None else defs
    nested = row.get("properties")
    if nested is not None and not isinstance(nested, dict):
        raise InvalidValue(
            code("OBJECTS", 47), "properties 는 키와 값을 담은 객체여야 합니다."
        )
    flat = {key: value for key, value in row.items() if key and key not in RELATION_RESERVED}
    # 펼친 칸이 이긴다 — CSV 에서 온 것이라 사람이 눈으로 본 값이다.
    merged: dict[str, Any] = {**(nested or {}), **flat}
    # **빈 칸을 먼저 걷는다** — 그래야 다른 종류의 열이 이 줄을 막지 않는다.
    extra = {key: value for key, value in merged.items() if not _is_blank(value)}
    by_key = {one.key: one for one in defs}
    unknown = sorted(key for key in extra if key not in by_key)
    if unknown:
        raise InvalidValue(
            code("OBJECTS", 47),
            f"{kind.label}에 없는 속성입니다: {', '.join(unknown)}. "
            f"쓸 수 있는 것: {', '.join(by_key) or '(없음)'}",
        )
    values = {key: cell_to_value(by_key[key], value, refs) for key, value in extra.items()}
    if not fresh and not values:
        # 고칠 때 보낸 칸이 없으면 **아무것도 바꾸지 않는다.**
        return {}
    # 새로 이을 때는 빈 값으로도 부른다 — 필수 속성을 그때 본다(예전에는 칸이 하나도
    # 없으면 검사 자체를 건너뛰어, 필수가 빈 선이 들어갔다).
    return validate_properties(defs, values, apply_defaults=fresh)


@dataclass
class _RelIndex:
    """관계 파일 한 장이 물을 것을 **한 번만** 묻는다.

    ⚠️ 왜: 줄마다 끝점을 찾고(식별자 → 별칭 → 이름, 최대 네 질의씩 둘), 관계 종류의 속성
       정의를 다시 읽고, 이미 이어진 선을 또 물었다. 같은 출발점이 수십 줄에 되풀이되는
       파일(한 과제에 모델 여럿)에서는 그 대부분이 **같은 물음**이다.
    """

    defs: dict[str, list[PropertyDef]] = field(default_factory=dict)
    """관계 종류 slug → 그 종류의 속성 정의."""
    ends: dict[tuple[str, str], Any] = field(default_factory=dict)
    """(무엇을 찾았나, 어디서) → 찾은 것. 못 찾은 것도 기억한다(그 줄의 오류로 다시 낸다)."""
    pool: dict[tuple[uuid.UUID, ...], dict[str, list[ObjectInstance]]] = field(
        default_factory=dict
    )
    """허용 타입 묶음 → **파일에 나온 글자들**로 미리 읽어 둔 끝점 후보(`_ends_of`)."""
    edges: dict[tuple[uuid.UUID, str, uuid.UUID], list[ObjectRelation]] = field(
        default_factory=dict
    )
    """이미 이어진 선 — (출발 · 종류 · 도착) → 그 선들. 유효 기간을 받는 종류는 기간을 달리해
    여럿일 수 있다(ADR 0039)."""
    editable: dict[uuid.UUID | None, AppError | None] = field(default_factory=dict)
    loaded_src: set[uuid.UUID] = field(default_factory=set)
    """선을 **미리 읽어 둔** 출발점들. 여기 있는 출발점은 `edges` 에 없으면 정말 없는 것이다
    — 예전에는 그때도 한 번 더 물어서, **새로 잇는 선마다** 질의가 하나씩 붙었다(백필의
    대부분이 새 선이다)."""
    types: dict[str, ObjectType] = field(default_factory=dict)
    """slug → 타입. 끝 타입 검사와 원 표 찾기가 줄마다 이 표를 읽던 자리다."""
    pending: dict[str, set[str]] = field(default_factory=dict)
    """타입 slug → **이 묶음이 만들 것**의 식별자 · 이름(가벼운 미리 보기에서만)."""
    skip_missing: bool = False
    pins: dict[uuid.UUID, lineage.PinState] | None = None
    """있는 계보 선의 고정 판정 — 묶음이 고정을 실어 왔을 때만 한 번
    읽는다(`_pin_state_of`)."""
    """참이면 끝점을 못 찾은 줄을 **오류로 만들지 않고 건너뛴다**(줄에 적는다). 선은 값이
    아니라 있음/없음이라 「빈칸으로 넣기」 가 없다 — 건너뛰는 것이 그에 해당한다."""
    end_types: interfaces.Ends | None = None
    """끝에 적힌 slug(타입 · 인터페이스)를 타입으로 펴는 표와 그 이름. 끝 타입 검사 · 오류
    문구가 줄마다 이 표를 만들던 자리다."""
    system_refs: dict[str, list[SystemRef]] = field(default_factory=dict)
    """원 표(부서 · 계정)를 비추는 타입 slug → 그 표 전부. **글자마다 한 질의**를 돌던
    자리다 — 도착 타입에 원 표가 섞여 있으면 객체 표에서 못 찾은 글자마다 그 표를 다시
    읽었다(백필에서는 아직 없는 객체가 대부분이라 거의 모든 줄이 그쪽으로 떨어진다)."""
    file_by_src: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    """(관계 종류, 출발 표) → 이 파일이 그 출발점에 이은 **도착 표**들.

    ⚠️ 줄마다 앞줄 전체를 훑던 자리다 — 2만 줄이면 마지막 줄이 1만 9999줄을 본다(제곱).
       표는 풀린 끝점이면 `id:<uuid>`, 아직 없는 끝점이면 `txt:<글자>` 다. 아직 없는 것은
       id 가 없어 글자로 세는데, 같은 객체를 한 줄은 식별자로 한 줄은 이름으로 적으면 둘로
       센다 — 적용은 표를 보고 다시 판정하므로 잘못 들어가지는 않는다."""
    file_by_dst: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    """(관계 종류, 도착 표) → 그 도착점을 받은 **출발 표**들. 도착 쪽 개수 제약이 본다."""
    file_spans: dict[tuple[str, str, str], list[Span]] = field(default_factory=dict)
    """(관계 종류, 끝의 자리, 표) → 이 파일이 그 자리에 둔 선들의 **유효 기간**. 자리는
    `pair:<출발>|<도착>`(같은 선 두 번) · `src:<출발>` · `dst:<도착>`(개수 제약) — 기간이
    겹칠 때만 「두 번」 · 「하나만」 이다(ADR 0039). 기간이 없는 종류는 늘 (None, None) 이라
    예전과 같다."""
    lock_ends: bool = False
    """참이면 개수 검사의 제한 쪽 끝을 잠근다 — 적용(`apply_relations`)의 계획만. 파일 전체의
    끝을 계획 앞에서 id 차례로 한 번에 잠그고(`_hold_file_ends`), 줄의 검사 · 쓰기는 그 끝을
    다시 잠그지 않는다(`_lock_needed`). 미리 보기는 아무것도 쓰지 않아 잠그지 않는다."""
    held: set[tuple[str, uuid.UUID]] = field(default_factory=set)
    """`_hold_file_ends` 가 잠근 (관계 종류 slug, 제한 쪽 끝)."""


def _existing_edges(
    db: Session, memo: _RelIndex, src_id: uuid.UUID, slug: str, dst_id: uuid.UUID
) -> list[ObjectRelation]:
    """이미 이어진 같은 선들 — **이 파일의 출발점들 것을 한 번에 읽어**(`_load_edges`) 두고
    본다."""
    key = (src_id, slug, dst_id)
    if key in memo.edges:
        return memo.edges[key]
    if src_id in memo.loaded_src:
        # 그 출발점의 선은 **전부** 읽어 뒀다 — 여기 없으면 정말 없다. 다시 묻지 않는다.
        return []
    # 미리 읽지 못한 출발점(나중에 알게 된 것)만 한 번 묻는다.
    found = list(
        db.scalars(
            select(ObjectRelation).where(
                ObjectRelation.src_object_id == src_id,
                ObjectRelation.dst_object_id == dst_id,
                ObjectRelation.relation == slug,
            )
        )
    )
    if found:
        memo.edges[key] = found
    return found


def _existing_edge(
    db: Session,
    memo: _RelIndex,
    src_id: uuid.UUID,
    slug: str,
    dst_id: uuid.UUID,
    period: Span = (None, None),
) -> ObjectRelation | None:
    """이 줄이 가리키는 **있는 선** — 기간이 같은 것, 없으면 기간이 겹치는 것 하나(그 선의
    기간을 고친다). 겹치는 것이 둘 이상이면 어느 것인지 몰라 거절한다(ADR 0039).

    기간이 없는 종류는 같은 선이 하나뿐이라 예전과 같다 — 늘 겹친다."""
    found = _existing_edges(db, memo, src_id, slug, dst_id)
    same = [one for one in found if (one.valid_from, one.valid_to) == period]
    if same:
        return same[0]
    meeting = [one for one in found if _spans_meet((one.valid_from, one.valid_to), period)]
    if len(meeting) > 1:
        raise Conflict(
            code("OBJECTS", 128),
            f"기간({edges.describe(*period)})이 같은 두 객체 사이의 관계 {len(meeting)}개와 "
            "겹칩니다 — 어느 관계를 고칠지 모릅니다. 기간을 있는 관계 하나와만 겹치게 "
            "적으세요.",
        )
    return meeting[0] if meeting else None


def _load_pool(
    db: Session,
    user: User,
    object_type: ObjectType,
    kinds: dict[str, RelationType],
    rows: list[dict[str, Any]],
    memo: _RelIndex,
) -> None:
    """파일에 나온 끝점 글자를 **허용 타입 묶음마다 한 질의로** 미리 읽는다."""
    wanted: dict[tuple[uuid.UUID, ...], set[str]] = {}
    by_slug = {one.slug: one for one in db.scalars(select(ObjectType))}
    memo.types = by_slug
    # 끝 타입 표와 이름 — **파일마다 한 번**. 줄마다 만들면 타입 마흔 개짜리 설치에서 2만 줄에
    # 80만 번 담는다.
    memo.end_types = ends = interfaces.load_ends(db)
    for row in rows:
        src_text = str(row.get("src") or "").strip()
        if src_text:
            wanted.setdefault((object_type.id,), set()).add(src_text)
        dst_text = str(row.get("dst") or "").strip()
        slug = str(row.get("relation") or "").strip()
        kind = kinds.get(slug)
        if not dst_text or kind is None:
            continue
        allowed = _dst_allowed(ends, kind, _dst_hint(row), by_slug)
        plain = tuple(
            sorted(
                by_slug[one].id
                for one in allowed or ()
                if one in by_slug and not system.is_system(by_slug[one])
            )
        )
        if allowed is not None and not plain:
            # 객체 표에서 찾을 것이 없다(원 표만, 또는 구현 타입이 없는 인터페이스) — 빈 묶음은
            # 「아무 타입이나」 라서 담으면 안 된다.
            continue
        # 도착 타입을 안 정한 관계는 **아무 타입이나** 될 수 있다 — 빈 묶음으로 담는다.
        wanted.setdefault(plain, set()).add(dst_text)
    for key, texts in wanted.items():
        memo.pool[key] = _ends_of(db, user, list(key) or None, texts)


def _pending_end(
    memo: _RelIndex,
    object_type: ObjectType,
    kind: RelationType,
    src_text: str,
    dst_text: str,
    hint: str = "",
) -> tuple[str, str]:
    """**못 찾은 끝점**이 이 묶음이 만들 것인가 — `(까닭, 도착 타입 slug)`, 아니면 `("", "")`.

    찾은 끝점의 글자는 빈 값으로 온다 — 부르는 쪽이 먼저 풀어 보고, **안 풀린 것만** 여기서
    묻는다. 하나라도 이 묶음이 만드는 것이 아니면 `("", "")` 다: 그때는 정말 없는 것이고,
    그 줄은 오류(또는 `skip_missing` 이면 건너뛰기)다.

    도착 타입을 함께 돌려주는 이유: 그 객체가 아직 없어도 **어느 타입이 될지는 안다**(묶음의
    그 배치가 말한다). 그러면 끝 타입 검사를 지금 할 수 있다.
    """
    if not memo.pending:
        return "", ""
    waiting: list[str] = []
    dst_slug = ""
    if src_text:
        if src_text not in memo.pending.get(object_type.slug, set()):
            return "", ""
        waiting.append(src_text)
    if dst_text:
        ends = memo.end_types or interfaces.Ends()
        for slug in memo.pending:
            if hint and hint in memo.types and slug != hint:
                continue  # 도착 타입을 적은 줄 — 그 타입의 것만
            if ends.allows(kind.dst_type_slugs, slug) and dst_text in memo.pending[slug]:
                dst_slug = slug
                break
        if not dst_slug:
            return "", ""
        waiting.append(dst_text)
    if not waiting:
        return "", ""
    return (
        f"끝점 {', '.join(waiting)} 은 이 묶음이 만드는 객체입니다 — 적용할 때 이어집니다",
        dst_slug,
    )


def _endpoint_maker(
    db: Session,
    user: User,
    object_type: ObjectType,
    text: str,
    memo: _RelIndex | None = None,
) -> Callable[[], Any]:
    """출발점을 찾는 일 하나 — 미리 한 바퀴 돌 때와 줄에서 볼 때가 **같은 것**이어야 한다."""

    def find() -> Any:
        pool = memo.pool.get((object_type.id,)) if memo is not None else None
        return _find_endpoint(db, user, text, [object_type.id], pool)

    return find


def _file_meets(memo: _RelIndex, kind: RelationType, place: str, period: Span) -> bool:
    """이 파일의 앞 줄이 그 자리에 둔 선 중 기간이 겹치는 것이 있나."""
    return any(
        _spans_meet(one, period) for one in memo.file_spans.get((kind.slug, place, ""), [])
    )


def _require_file_twice(
    kind: RelationType, memo: _RelIndex, src: str, dst: str, period: Span = (None, None)
) -> None:
    """같은 선이 이 파일에 두 번 있나 — **표로 본다**(앞줄을 훑지 않는다). 유효 기간을 받는
    종류는 기간이 겹칠 때만 두 번이다(ADR 0039)."""
    if _file_meets(memo, kind, f"pair:{src}|{dst}", period):
        raise InvalidValue(
            code("OBJECTS", 44),
            "같은 관계가 이 파일에 두 번 있습니다."
            if period == (None, None)
            else "기간이 겹치는 같은 관계가 이 파일에 두 번 있습니다.",
        )


def _require_file_limits(
    kind: RelationType, memo: _RelIndex, src: str, dst: str, period: Span = (None, None)
) -> None:
    """**이 파일의 앞 줄이 이미 채웠나** — 개수 제약과 순환을 표만 보고 판정하면 못 본다.

    계획은 아무것도 쓰지 않으므로 표에는 앞 줄의 선이 없다. 그 줄들은 `file_by_src` ·
    `file_by_dst` 에 있다 — 적용은 쓰면서 보지만(그래서 거기서 거절된다), **계획이
    통과시키면 사람은 되는 줄 안다.**

    ⚠️ 순환은 **이 파일 안의 길만** 본다. 표에 있는 선을 거쳐 돌아오는 길은 풀린 끝점에서
       `require_no_cycle` 가 보고, 파일과 표를 번갈아 지나는 길은 적용이 쓰면서 본다
       (`_guarded` 가 먼저 flush 한다) — 계획에 안 보일 수는 있어도 들어가지는 않는다.
    """
    if kind.cardinality in ("one_to_one", "many_to_one") and _file_meets(
        memo, kind, f"src:{src}", period
    ):
        raise Conflict(
            code("OBJECTS", 23),
            f"{kind.label}은 하나만 맺을 수 있습니다 — 이 파일의 앞 줄이 이미 맺었습니다.",
        )
    if kind.cardinality in ("one_to_one", "one_to_many") and _file_meets(
        memo, kind, f"dst:{dst}", period
    ):
        raise Conflict(
            code("OBJECTS", 24),
            f"{kind.label}의 도착 쪽은 하나만 받을 수 있습니다 — 이 파일의 앞 줄이 "
            "이미 맺었습니다.",
        )
    if not kind.acyclic:
        return
    if src == dst:
        raise Conflict(code("OBJECTS", 25), "자기 자신과는 맺을 수 없습니다.")
    if _file_reaches(memo, kind.slug, dst, src):
        raise Conflict(
            code("OBJECTS", 26),
            f"이으면 {kind.label}에 순환이 생깁니다 — 이 파일 안에 돌아오는 길이 있습니다.",
        )


def _file_reaches(memo: _RelIndex, slug: str, start: str, goal: str) -> bool:
    """이 파일의 선만 따라 `start` 에서 `goal` 에 닿나."""
    seen = {start}
    stack = [start]
    while stack:
        for nxt in memo.file_by_src.get((slug, stack.pop()), ()):
            if nxt == goal:
                return True
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return False


def _remember_file_edge(
    kind: RelationType, memo: _RelIndex, src: str, dst: str, period: Span = (None, None)
) -> None:
    """뒷줄이 보게 남긴다 — **검사를 지난 뒤에** 넣는다(제 줄을 세지 않게)."""
    memo.file_by_src.setdefault((kind.slug, src), set()).add(dst)
    memo.file_by_dst.setdefault((kind.slug, dst), set()).add(src)
    for place in (f"pair:{src}|{dst}", f"src:{src}", f"dst:{dst}"):
        memo.file_spans.setdefault((kind.slug, place, ""), []).append(period)


def _end_token(text: str, end: Any) -> str:
    """끝점 하나의 **표** — 있는 것은 id 로, 이 묶음이 만들 것은 글자로."""
    return f"txt:{text}" if isinstance(end, AppError) else f"id:{end.id}"


def _guarded(kind: RelationType) -> bool:
    """이 관계 종류에 **표를 봐야 하는 제약**이 있나 — 개수 제약이나 순환 금지.

    있으면 넣기 전에 쌓인 것을 먼저 쓴다(그래야 검사가 앞 줄의 선을 본다). 없으면 쓰지
    않는다 — 대다수(`many_to_many` · 순환 허용)가 그쪽이고, 그 길이 빨라야 백필이 돈다.
    """
    return kind.cardinality != "many_to_many" or bool(kind.acyclic)


def _load_edges(db: Session, memo: _RelIndex) -> None:
    """미리 찾아 둔 출발점들의 선을 **한 질의로** 읽는다."""
    starts = {one.id for one in memo.ends.values() if isinstance(one, ObjectInstance)}
    if not starts:
        return
    for edge in db.scalars(
        select(ObjectRelation).where(ObjectRelation.src_object_id.in_(starts))
    ):
        key = (edge.src_object_id, edge.relation, edge.dst_object_id)
        memo.edges.setdefault(key, []).append(edge)
    memo.loaded_src |= starts


def _hold_file_ends(
    db: Session,
    user: User,
    kinds: dict[str, RelationType],
    rows: list[dict[str, Any]],
    memo: _RelIndex,
) -> None:
    """관계 파일을 **적용할 때** — 줄의 개수 검사가 셀 제한 쪽 끝(`relations.limited_ends`)을
    파일 전체에서 모아 **id 차례로 한 번에** 잠근다(`relations.hold_ends`). 줄의 검사 · 쓰기는
    그 끝을 다시 잠그지 않는다(`_lock_needed`). 출발점을 미리 찾고 이어진 선을 읽은
    (`_load_edges`) 뒤에 부른다.

    ⚠️ 줄마다 잠그던 때는 줄마다 문장이 둘씩 늘어(계획 · 쓰기) 새 선 3,000줄 적용이 30~50%
       느려졌고, 파일 차례로 잡아 같은 끝들을 반대 차례로 적은 두 적용이 교착했다 — 한쪽이
       다듬지 않은 DB 오류로 통째로 실패했다(2026-12-19 실측). 이제 둘째는 첫째를 기다렸다가
       그 선을 보고 줄 오류(OBJECTS-0023 · 0024)가 된다.

    **선을 맺지 않을 줄의 끝은 잠그지 않는다** — 같은 기간의 같은 선이 이미 있는 줄(다시 받는
    동기화의 대다수)까지 잠그면 적용이 도는 동안 그 객체들의 화면 수정이 모두 기다린다. 개수
    제약이 없는 종류 · 끝을 못 찾은 줄도 뺀다. 도착점은 여기서 찾아 두고(`_try_end`) 줄이
    그대로 쓴다. 여기서 뺀 끝을 줄이 끝내 세게 되면(그사이 원 표와의 선이 끊긴 드문 경우) 그
    줄만 따로 잠근다."""
    by_label: dict[str, list[RelationType]] = {}
    for one in kinds.values():
        by_label.setdefault(one.label, []).append(one)
    wanted: list[tuple[RelationType, ObjectInstance, system.End, Span]] = []
    for row in rows:
        slug = str(row.get("relation") or "").strip()
        kind = kinds.get(slug)
        if kind is None:
            named = by_label.get(slug, [])
            kind = named[0] if len(named) == 1 else None
        if kind is None or not kind.is_active or kind.cardinality == "many_to_many":
            continue
        src = memo.ends.get(("src", str(row.get("src") or "").strip()))
        dst_text = str(row.get("dst") or "").strip()
        if not isinstance(src, ObjectInstance) or not dst_text:
            continue  # 출발점을 못 찾은 줄 — 오류이거나 건너뛴다
        hint = _dst_hint(row)
        dst = _try_end(
            memo,
            (_dst_memo(kind, hint), dst_text),
            _dst_maker(db, user, dst_text, kind, memo, hint),
        )
        if isinstance(dst, AppError):
            continue
        try:
            period = _row_period(kind, row)
        except AppError:
            continue  # 그 줄은 오류다
        wanted.append((kind, src, dst, period))
    # 원 표와 이은 선은 출발점마다 한 번에 — 줄마다 묻지 않는다.
    linked: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
    slugs = sorted({kind.slug for kind, _, dst, _ in wanted if dst.is_system})
    starts = sorted({src.id for _, src, dst, _ in wanted if dst.is_system})
    for part in chunks(starts):
        linked.update(
            (one_src, one_dst, relation)
            for one_src, one_dst, relation in db.execute(
                select(ObjectLink.src_id, ObjectLink.dst_id, ObjectLink.relation).where(
                    ObjectLink.src_id.in_(part), ObjectLink.relation.in_(slugs)
                )
            )
        )
    chosen: dict[tuple[str, uuid.UUID], RelationType] = {}
    for kind, src, dst, period in wanted:
        if dst.is_system:
            if (src.id, dst.id, kind.slug) in linked:
                continue  # 이미 이어진 선 — 맺지 않는다
        elif any(
            (one.valid_from, one.valid_to) == period
            for one in _existing_edges(db, memo, src.id, kind.slug, dst.id)
        ):
            continue  # 같은 기간의 같은 선 — 맺지도 기간을 고치지도 않는다
        for end in rel.limited_ends(kind, src.id, dst.id):
            chosen.setdefault((kind.slug, end), kind)
    rel.hold_ends(db, [(kind, end) for (_, end), kind in chosen.items()])
    memo.held = set(chosen)


def _lock_needed(
    memo: _RelIndex, kind: RelationType, src_id: uuid.UUID, dst_id: uuid.UUID
) -> bool:
    """줄의 개수 검사가 끝을 잠가야 하나 — 적용(`lock_ends`)이고 `_hold_file_ends` 가 잠그지
    않은 제한 쪽 끝이 있을 때만."""
    return memo.lock_ends and any(
        (kind.slug, end) not in memo.held for end in rel.limited_ends(kind, src_id, dst_id)
    )


def _try_end(index: _RelIndex, key: tuple[str, str], make: Callable[[], Any]) -> Any:
    """같은 물음은 한 번만 — 못 찾았으면 **그 오류를 돌려준다**(내지 않는다).

    부르는 쪽이 먼저 볼 것이 있다: 이 묶음이 만들 끝점인가(가벼운 미리 보기), 건너뛸
    것인가. 예외로 내 버리면 그 판단이 `except` 안으로 밀려 들어간다.
    """
    if key not in index.ends:
        try:
            index.ends[key] = make()
        except AppError as caught:
            index.ends[key] = caught
    return index.ends[key]


def _memo_end(index: _RelIndex, key: tuple[str, str], make: Callable[[], Any]) -> Any:
    """같은 물음은 한 번만 — 못 찾은 것(예외)도 기억해 그 줄에서 다시 낸다."""
    found = _try_end(index, key, make)
    if isinstance(found, AppError):
        raise found
    return found


def _ends_of(
    db: Session,
    user: User,
    allowed_types: list[uuid.UUID] | None,
    texts: set[str],
) -> dict[str, list[ObjectInstance]]:
    """이 글자들에 맞을 수 있는 객체를 **한 질의로** — `"key:<값>"` · `"alias:<비교키>"` ·
    `"label:<값>"` · `"id:<uuid>"` 로 나눠 담는다.

    ⚠️ 줄마다 최대 네 질의를 돌던 자리다. 관계 파일은 도착점이 줄마다 다르므로 기억해 두는
       것만으로는 줄지 않았다 — **파일에 나온 글자 전부**를 한 번에 묻는다.
    ⚠️ 목록은 **배열 바인드 하나씩**이다(`any_of`). `in_` 으로 펼치면 글자 하나가 자리표
       서넛이라, 출발점 2만 개쯤에서 바인드 한도(65,535)를 넘어 계획이 「number of parameters
       must be between 0 and 65535」 로 죽었다(5만 줄 관계 파일, 2026-10-09).
    """
    out: dict[str, list[ObjectInstance]] = {}
    if not texts:
        return out
    listed = sorted(texts)
    norms = sorted({compare_key(one) for one in texts})
    ids: set[uuid.UUID] = set()
    for one in texts:
        try:
            ids.add(uuid.UUID(one))
        except ValueError:
            continue
    alias_owners = select(ObjectAlias.object_id).where(any_of(ObjectAlias.norm, norms))
    stmt = (
        select(ObjectInstance)
        .where(
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
        # 끝점에서 쓰는 칸만 — 속성(JSONB)까지 읽으면 기록 5만 개의 끝점 읽기가 두 배였다
        # (2.2초 → 1.1초, 2026-10-09). 안 읽은 칸은 쓰는 자리가 생기면 그때 읽힌다(값은 같다).
        .options(
            load_only(
                ObjectInstance.id,
                ObjectInstance.type_id,
                ObjectInstance.key,
                ObjectInstance.label,
                ObjectInstance.owner_workspace_id,
            )
        )
    )
    if allowed_types:
        stmt = stmt.where(ObjectInstance.type_id.in_(allowed_types))
    wanted = [
        any_of(ObjectInstance.key, listed),
        any_of(ObjectInstance.label, listed),
        ObjectInstance.id.in_(alias_owners),
    ]
    if ids:
        wanted.append(any_of(ObjectInstance.id, sorted(ids)))
    rows = list(db.scalars(stmt.where(or_(*wanted))))
    if not rows:
        return out
    by_object: dict[uuid.UUID, set[str]] = {}
    for object_id, norm in db.execute(
        select(ObjectAlias.object_id, ObjectAlias.norm).where(
            any_of(ObjectAlias.object_id, [one.id for one in rows]),
            any_of(ObjectAlias.norm, norms),
        )
    ):
        by_object.setdefault(object_id, set()).add(norm)
    for row in rows:
        if row.key:
            out.setdefault(f"key:{row.key}", []).append(row)
        out.setdefault(f"label:{row.label}", []).append(row)
        out.setdefault(f"id:{row.id}", []).append(row)
        for norm in by_object.get(row.id, set()):
            out.setdefault(f"alias:{norm}", []).append(row)
    return out


def _pick_end(ends: dict[str, list[ObjectInstance]], text: str) -> ObjectInstance:
    """식별자 → 별칭 → 이름 → uuid. **순서와 말은 예전 그대로다** — 판정이 달라지면
    「파일로는 되는데 화면으로는 안 되는」 상태가 생긴다."""
    for prefix, what, hint in (
        (f"key:{text}", "식별자", "관계 종류의 타입을 좁히세요."),
        (f"alias:{compare_key(text)}", "별칭", "식별자로 적으세요."),
        (f"label:{text}", "이름", "식별자로 적으세요."),
        (f"id:{text}", "id", ""),
    ):
        found = ends.get(prefix) or []
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            where = "개 타입에 있습니다" if what == "식별자" else "개에 맞습니다"
            raise InvalidValue(
                code("OBJECTS", 46), f"「{text}」 {what}가 {len(found)}{where}. {hint}".strip()
            )
    raise InvalidValue(code("OBJECTS", 46), f"「{text}」 을 찾을 수 없습니다.")


def _find_endpoint(
    db: Session,
    user: User,
    text: str,
    allowed_types: list[uuid.UUID] | None,
    ends: dict[str, list[ObjectInstance]] | None = None,
) -> ObjectInstance:
    """식별자 → 별칭 → 이름 → uuid. 이름이 여럿에 맞으면 거절.

    `ends` 는 **파일 전체를 미리 읽어 둔 것**(`_ends_of`) — 없으면 이 글자 하나만 읽는다.
    """
    found = ends if ends is not None else _ends_of(db, user, allowed_types, {text})
    return _pick_end(found, text)


def _type_ids(db: Session, slugs: list[str] | None) -> list[uuid.UUID] | None:
    if not slugs:
        return None
    return list(db.scalars(select(ObjectType.id).where(ObjectType.slug.in_(slugs))))


def _dst_maker(
    db: Session, user: User, text: str, kind: RelationType, memo: _RelIndex, hint: str = ""
) -> Callable[[], Any]:
    def find() -> Any:
        return _find_dst(db, user, text, kind, memo, hint)

    return find


def _dst_allowed(
    ends: interfaces.Ends, kind: RelationType, hint: str, types: dict[str, ObjectType]
) -> set[str] | None:
    """도착에 설 수 있는 타입 slug — 줄이 도착 타입(`dst_type`)을 적었으면 **그 하나로**
    좁힌다.

    끝이 인터페이스면 구현 타입이 여럿이고 `key` 는 타입 안에서만 하나다. 두 구현 타입에 같은
    식별자가 있으면 좁히지 않고는 어느 것인지 정해지지 않는다 — 짐작으로 고르면 다른 타입의
    객체에 선이 선다. 적은 타입이 그 종류의 도착이 아니면 **빈 집합**(아무것도 안 된다 —
    `_find_dst` 가 까닭을 말한다). **이 설치에 없는 타입 이름이면 그 말은 버린다** — 형제
    설치의 타입 이름이 이쪽과 다를 수 있다(그때는 예전처럼 끝에 적힌 것 전부에서 찾는다)."""
    allowed = ends.expand(kind.dst_type_slugs)
    if not hint or hint not in types:
        return allowed
    if allowed is not None and hint not in allowed:
        return set()
    return {hint}


def _find_dst(
    db: Session,
    user: User,
    text: str,
    kind: RelationType,
    memo: _RelIndex | None = None,
    hint: str = "",
) -> system.End:
    """도착점 — 객체 표 먼저, 그다음 관계가 허용한 system 타입의 원 표.

    system 끝은 관계 종류가 도착 타입을 **정해 뒀을 때만** 본다. 안 정했으면 원 표를
    전부 뒤지게 되고, 「부서 slug 를 적었더니 계정이 걸렸다」 같은 일이 생긴다.

    `hint` 는 줄이 적은 도착 타입(`dst_type`) — 있으면 그 타입에서만 찾는다(`_dst_allowed`).
    """
    types = memo.types if memo is not None and memo.types else system.types_by_slug(db)
    ends = memo.end_types if memo is not None and memo.end_types else interfaces.load_ends(db)

    def all_of(target: ObjectType) -> list[SystemRef]:
        """원 표 전부 — **타입마다 한 번**(같은 파일 안에서)."""
        if memo is None:
            return system.source_of(target).list_all(db)
        if target.slug not in memo.system_refs:
            memo.system_refs[target.slug] = system.source_of(target).list_all(db)
        return memo.system_refs[target.slug]

    # 끝에 적힌 인터페이스는 구현 타입으로 편다. **`None` 만 「아무 타입이나」 다** — 구현
    # 타입이 없는 인터페이스는 빈 집합이고, 그것을 「제약 없음」 으로 읽으면 아무것이나 잇는다.
    allowed = _dst_allowed(ends, kind, hint, types)
    if hint in types and allowed is not None and not allowed:
        raise InvalidValue(
            code("OBJECTS", 46),
            f"「{text}」 을 이을 수 없습니다 — 도착 타입 {hint} 은(는) {kind.label}의 도착"
            f"({ends.describe(kind.dst_type_slugs or [])})이 아닙니다.",
        )
    if allowed is not None and not allowed:
        raise InvalidValue(
            code("OBJECTS", 46),
            f"「{text}」 을 이을 수 없습니다 — {kind.label}의 도착"
            f"({ends.describe(kind.dst_type_slugs or [])})에 해당하는 타입이 없습니다.",
        )
    candidates = [types[one] for one in sorted(allowed or ()) if one in types]
    plain = [one.id for one in candidates if not system.is_system(one)]
    systemic = [one for one in candidates if system.is_system(one)]
    if allowed is None or plain:
        pool = memo.pool.get(tuple(sorted(plain))) if memo is not None else None
        try:
            found = _find_endpoint(db, user, text, plain or None, pool)
            found_type = next(t for t in types.values() if t.id == found.type_id)
            return system.end_of(found, found_type)
        except InvalidValue:
            if not systemic:
                raise
    for target in systemic:
        refs = all_of(target)
        by_key = [r for r in refs if r.key == text]
        by_label = [r for r in refs if r.label.strip() == text]
        hit = by_key[0] if len(by_key) == 1 else by_label[0] if len(by_label) == 1 else None
        if hit is None and len(by_label) > 1:
            raise InvalidValue(
                code("OBJECTS", 46),
                f"「{text}」 이름이 {len(by_label)}개에 맞습니다. 식별자로 적으세요.",
            )
        if hit is None:
            hit = next((r for r in refs if str(r.id) == text), None)
        if hit is not None:
            return system.End(
                id=hit.id, type_slug=target.slug, label=hit.label, is_system=True
            )
    raise InvalidValue(code("OBJECTS", 46), f"「{text}」 을 찾을 수 없습니다.")


def plan_relations(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    *,
    source: str = "",
    mode: str = "add",
    pending: dict[str, set[str]] | None = None,
    skip_missing: bool = False,
    max_rows: int = MAX_ROWS,
    on_progress: Progress = None,
    lock_ends: bool = False,
) -> Plan:
    """관계 파일 — `src, relation, dst, evidence_note` 와 그 종류의 속성 열.

    이미 이어진 것은 `unchanged`(속성·근거가 다르면 `update`). 그래서 같은 파일을 두 번
    올려도 선이 두 겹이 안 된다.

    `mode="replace"` 면 **파일에 나온 (출발 객체 · 관계 종류) 범위**에서 파일에 없는 선을
    `unlink` 로 계획에 올린다 — 사라진 관계를 정리할 길이 이것 말고 없었다(하나씩 화면에서
    끊는 것뿐).

    `lock_ends` 는 적용(`apply_relations`)만 준다 — 줄이 셀 개수 제약의 끝을 계획 앞에서 id
    차례로 한 번에 잠근다(`_hold_file_ends`). 미리 보기는 아무것도 잠그지 않는다.
    """
    plan = Plan()
    if len(rows) > max_rows:
        plan.errors.append(
            f"한 번에 {max_rows}행까지 넣습니다 (넣은 행 {len(rows)}). 나눠 올리세요."
        )
        return plan
    kinds = {row.slug: row for row in db.scalars(select(RelationType))}
    # **속성 정의는 한 번에 읽는다** — 줄마다 읽으면 오천 줄에 오천 질의다.
    index_data = _RelIndex(defs=_relation_defs_all(db, list(kinds.values())))
    index_data.pending = pending or {}
    index_data.skip_missing = skip_missing
    index_data.lock_ends = lock_ends
    known_props = {one.key for rows in index_data.defs.values() for one in rows}
    headers = {key for row in rows for key in row} - {""}
    unknown = sorted(headers - set(RELATION_RESERVED) - known_props)
    if unknown:
        plan.errors.append(
            f"모르는 열: {', '.join(unknown)}. "
            f"관계 파일의 열은 {', '.join(RELATION_COLUMNS)} 과 관계 종류의 속성입니다."
        )
        return plan

    # **끝점을 파일 단위로 미리 읽는다.** 출발점은 이 타입에서, 도착점은 그 관계 종류가
    # 허락한 타입에서 — 도착점은 줄마다 다르므로 기억해 두는 것만으로는 안 준다.
    _load_pool(db, user, object_type, kinds, rows, index_data)
    # 그러고 나서 출발점을 한 바퀴 찾는다 — 그래야 이미 이어진 선을 한 번에 읽는다.
    # 줄마다 나는 오류는 아래에서 그 줄의 것으로 다시 난다(`_memo_end` 가 기억한다).
    for row in rows:
        text = str(row.get("src") or "").strip()
        if not text:
            continue
        with contextlib.suppress(AppError):
            _memo_end(
                index_data,
                ("src", text),
                _endpoint_maker(db, user, object_type, text, index_data),
            )
    _load_edges(db, index_data)
    if lock_ends:
        # 쓸 계획이다 — 줄이 셀 제한 쪽 끝을 파일 전체에서 모아 id 차례로 한 번에 잠근다.
        _hold_file_ends(db, user, kinds, rows, index_data)

    seen: set[tuple[uuid.UUID, str, uuid.UUID]] = set()
    kept: set[uuid.UUID] = set()
    for index, row in enumerate(rows, start=1):
        _tick(on_progress, "계획", index, len(rows))
        try:
            plan.rows.append(
                _plan_relation(
                    db, user, object_type, kinds, row, index, seen, source, index_data, kept
                )
            )
        except AppError as caught:
            plan.rows.append(RowPlan(row=index, action="error", message=caught.message))
    if mode in ("replace", "replace_type") and plan.ok:
        plan.rows.extend(
            _unlinks(db, user, object_type, seen, kept, wide=mode == "replace_type")
        )
    plan.index = index_data
    return plan


def _unlinks(
    db: Session,
    user: User,
    object_type: ObjectType,
    seen: set[tuple[uuid.UUID, str, uuid.UUID]],
    kept: set[uuid.UUID],
    *,
    wide: bool,
) -> list[RowPlan]:
    """파일에 없어 **끊을 선.**

    좁은 범위(기본)는 파일에 나온 **(출발 객체 · 관계 종류)** 만 본다 — 파일에 아예 안 나온
    객체의 선을 끊으면, 한 타입의 일부만 담은 파일이 나머지 전부를 지운다. 그것은 되돌릴 수
    없는 종류의 사고다.

    `wide` 면 **(출발 타입 · 관계 종류)** 전체를 본다 — 원천에서 어떤 객체의 선이 통째로
    사라진 경우가 그것이다. 파일이 그 타입의 **전부**일 때만 쓴다.

    남길 선은 파일의 줄이 **가리킨 선**(`kept` — 같은 기간이거나 기간을 고칠 선)이다. 유효
    기간을 받는 종류는 같은 두 객체 사이에 기간을 달리한 선이 여럿이라, 파일에 없는 기간의 선은
    끊는다(ADR 0039). 기간이 없는 종류는 선이 하나라 예전과 같다.
    """
    pairs = {(src, kind) for src, kind, _ in seen}
    if not pairs:
        return []
    kinds = {kind for _, kind in pairs}
    stmt = select(ObjectRelation).where(ObjectRelation.relation.in_(kinds))
    if wide:
        stmt = stmt.join(
            ObjectInstance, ObjectInstance.id == ObjectRelation.src_object_id
        ).where(
            ObjectInstance.type_id == object_type.id,
            ObjectInstance.deleted_at.is_(None),
            # **고칠 수 있는 객체의 선만** 끊는다 — 보이는 것으로 고르면 전역 객체 · 내가
            # 멤버일 뿐인 부서의 객체 선까지 끊었다(2026-10-08).
            editable_owner_clause(user, ObjectInstance.owner_workspace_id),
        )
    else:
        stmt = stmt.where(ObjectRelation.src_object_id.in_({src for src, _ in pairs}))
    doomed = [
        edge
        for edge in db.scalars(stmt)
        if (wide or (edge.src_object_id, edge.relation) in pairs) and edge.id not in kept
    ]
    if not doomed:
        return []
    ends = {one.src_object_id for one in doomed} | {one.dst_object_id for one in doomed}
    # 출발점은 고칠 수 있는 것이지만 도착점은 남의 부서 것일 수 있다 — 그 이름은 가린다.
    hidden = system.hidden_objects(db, user, ends)
    names = {
        row.id: system.HIDDEN_LABEL if row.id in hidden else row.label
        for batch in chunks(sorted(ends))
        for row in db.scalars(select(ObjectInstance).where(ObjectInstance.id.in_(batch)))
    }
    return [
        RowPlan(
            row=0,
            action="unlink",
            label=f"{names.get(edge.src_object_id, '?')} -{edge.relation}-> "
            f"{names.get(edge.dst_object_id, '?')}",
            object_id=edge.id,
            message="파일에 없어 끊습니다",
        )
        for edge in doomed
    ]


def _plan_relation(
    db: Session,
    user: User,
    object_type: ObjectType,
    kinds: dict[str, RelationType],
    row: dict[str, Any],
    index: int,
    seen: set[tuple[uuid.UUID, str, uuid.UUID]],
    source: str = "",
    index_data: _RelIndex | None = None,
    kept: set[uuid.UUID] | None = None,
) -> RowPlan:
    src_text = str(row.get("src") or "").strip()
    dst_text = str(row.get("dst") or "").strip()
    slug = str(row.get("relation") or "").strip()
    if not src_text or not dst_text or not slug:
        raise InvalidValue(code("OBJECTS", 47), "src · relation · dst 가 모두 있어야 합니다.")
    note = str(row.get("evidence_note") or "").strip()
    if len(note) > EVIDENCE_MAX:
        # 계획에서 줄 오류로 — 안 보면 계획은 통과하고 적용에서 DB 가 거절해 작업이 통째로
        # 실패했다(2026-10-08).
        raise InvalidValue(
            code("OBJECTS", 9),
            f"evidence_note 는 {EVIDENCE_MAX}자까지입니다({len(note)}자).",
        )
    kind = kinds.get(slug)
    if kind is None:
        # 라벨로 적었을 수도 있다 — 겹치지 않을 때만.
        matches = [one for one in kinds.values() if one.label == slug]
        if len(matches) != 1:
            raise InvalidValue(code("OBJECTS", 47), f"모르는 관계 종류: {slug}")
        kind = matches[0]
    if not kind.is_active:
        raise InvalidValue(code("OBJECTS", 47), f"{kind.label}은 비활성 관계 종류입니다.")
    managed.require_relation_editable(kind, source=source)
    period = _row_period(kind, row)

    memo = index_data if index_data is not None else _RelIndex()
    # **먼저 있는 것으로 풀어 본다.** 예전에는 「이 묶음이 만들 것」 목록을 먼저 봐서 두 가지가
    # 틀렸다: 새 출발점에 **이미 있는 도착점**을 이은 줄이 도착 타입을 출발 타입으로 짐작해
    # 거짓 오류가 났고, 같은 파일을 두 번째로 넣을 때는(객체가 이미 있는데) 전부 「새로
    # 만든다」 로 나왔다 — 그 계획으로 「파일대로 맞춤」 을 미리 보면 있는 선을 전부 끊는
    # 것으로 보였다. **같은 끝점은 한 번만 찾는다** — 한 과제에 모델이 여럿이면 그 과제를
    # 수십 번 찾는다.
    src_end = _try_end(
        memo, ("src", src_text), _endpoint_maker(db, user, object_type, src_text, memo)
    )
    hint = _dst_hint(row)
    dst_end = _try_end(
        memo,
        (_dst_memo(kind, hint), dst_text),
        _dst_maker(db, user, dst_text, kind, memo, hint),
    )
    src_gone = src_end if isinstance(src_end, AppError) else None
    dst_gone = dst_end if isinstance(dst_end, AppError) else None
    if src_gone is not None or dst_gone is not None:
        later, pending_slug = _pending_end(
            memo,
            object_type,
            kind,
            src_text if src_gone is not None else "",
            dst_text if dst_gone is not None else "",
            hint,
        )
        if later:
            # **이 묶음이 만들 끝점**을 가리킨다 — 계획만 볼 때는 「없다」 가 아니다.
            # 그래도 **볼 수 있는 것은 본다**: 끝 타입이 되는지, 붙는 값의 모양이 맞는지,
            # 이 파일 안에 같은 선이 두 번 있거나 개수 제약 · 순환을 깨지 않는지. 예전에는
            # 여기서 바로 통과시켜 관계줄이 사실상 검사되지 않았고, 오류는 적용에서 묶음
            # 전체를 되돌렸다(실측).
            src_name = src_text if src_gone is not None else src_end.label
            dst_name = dst_text if dst_gone is not None else dst_end.label
            label = f"{src_name} -{kind.label}-> {dst_name}"
            rel.require_end_types_allowed(
                db,
                kind,
                object_type.slug,
                pending_slug or dst_end.type_slug,
                memo.end_types,
            )
            _relation_properties(db, kind, row, Refs(db, user), defs=memo.defs.get(kind.slug))
            src_token = _end_token(src_text, src_end)
            dst_token = _end_token(dst_text, dst_end)
            _require_file_twice(kind, memo, src_token, dst_token, period)
            _require_file_limits(kind, memo, src_token, dst_token, period)
            _remember_file_edge(kind, memo, src_token, dst_token, period)
            return RowPlan(row=index, action="create", label=label, message=later)
        gone = src_gone or dst_gone
        assert gone is not None
        if not memo.skip_missing:
            raise gone
        # **한 줄이 묶음 전체를 막지 않게** 건너뛴다 — 무엇이 빠졌는지는 줄에 적는다.
        return RowPlan(
            row=index,
            action="unchanged",
            label=f"{src_text} -{kind.label}-> {dst_text}",
            message=f"끝점을 찾지 못해 건너뜁니다 — {gone.message}",
            skipped=True,
        )
    src, dst = src_end, dst_end
    if src.owner_workspace_id not in memo.editable:
        try:
            require_owner_edit(
                db, user, src.owner_workspace_id, what="객체", code_value=code("OBJECTS", 27)
            )
        except AppError as caught:
            memo.editable[src.owner_workspace_id] = caught
        else:
            memo.editable[src.owner_workspace_id] = None
    refused = memo.editable[src.owner_workspace_id]
    if refused is not None:
        raise refused
    rel.require_end_types_allowed(db, kind, object_type.slug, dst.type_slug, memo.end_types)

    src_token, dst_token = f"id:{src.id}", f"id:{dst.id}"
    _require_file_twice(kind, memo, src_token, dst_token, period)
    # **파일에 있는 선**이다 — 「파일대로 맞춤」 이 끊지 않는다(이미 이어진 것도 여기 든다).
    seen.add((src.id, kind.slug, dst.id))
    label = f"{src.label} -{kind.label}-> {dst.label}"
    if period != (None, None):
        label = f"{label} ({edges.describe(*period)})"
    wanted = _relation_properties(db, kind, row, Refs(db, user), defs=memo.defs.get(kind.slug))
    if dst.is_system:
        # 한쪽 끝이 원 표면 선은 `object_links` 에 있다(속성은 안 받는다). 그 선에는 유효
        # 기간이 없다 — 적은 기간을 조용히 버리지 않는다.
        if period != (None, None):
            raise InvalidValue(
                code("OBJECTS", 129),
                "부서 · 계정처럼 원 표를 비추는 객체와 잇는 관계에는 유효 기간을 둘 수 "
                "없습니다.",
            )
        found = links.existing(db, src.id, dst.id, kind.slug)
        if found is not None:
            _remember_file_edge(kind, memo, src_token, dst_token)
            return RowPlan(row=index, action="unchanged", label=label, object_id=found.id)
        rel.require_cardinality(
            db, kind, src.id, dst.id, lock=_lock_needed(memo, kind, src.id, dst.id)
        )
        _require_file_limits(kind, memo, src_token, dst_token)
        _remember_file_edge(kind, memo, src_token, dst_token)
        return RowPlan(row=index, action="create", label=label)
    found_edge = _existing_edge(db, memo, src.id, kind.slug, dst.id, period)
    if found_edge is not None:
        # **이미 이어진 선이라도 속성 · 근거가 다르면 고친다.** 예전에는 늘 `unchanged` 라,
        # 근거 건수처럼 관계에 붙는 값을 나중에 채울 길이 없었다. 기간이 겹치는 있는 선이면
        # 그 선의 기간을 이 줄대로 고친다(ADR 0039 — 내려받아 끝날을 적어 다시 넣는 길).
        note = str(row.get("evidence_note") or "").strip()
        current = found_edge.properties or {}
        changed = [key for key, value in wanted.items() if current.get(key) != value]
        if note and note != (found_edge.evidence_note or ""):
            changed.append("evidence_note")
        carried = _row_pin(kind, row)
        if carried is not None:
            # 묶음이 실어 온 고정(ADR 0041) — 뜻이 다를 때만 고친다(허브가 다시 고정한 선).
            changed += _pin_changed(carried, _pin_state_of(db, memo, found_edge))
        if (found_edge.valid_from, found_edge.valid_to) != period:
            changed += ["valid_from", "valid_to"]
            rel.require_cardinality(
                db,
                kind,
                src.id,
                dst.id,
                valid_from=period[0],
                valid_to=period[1],
                skip=found_edge.id,
                lock=_lock_needed(memo, kind, src.id, dst.id),
            )
        if kept is not None:
            kept.add(found_edge.id)
        _remember_file_edge(kind, memo, src_token, dst_token, period)
        return RowPlan(
            row=index,
            action="update" if changed else "unchanged",
            label=label,
            object_id=found_edge.id,
            changes=sorted(changed),
        )
    rel.require_cardinality(
        db,
        kind,
        src.id,
        dst.id,
        valid_from=period[0],
        valid_to=period[1],
        lock=_lock_needed(memo, kind, src.id, dst.id),
    )
    rel.require_no_cycle(db, kind, src.id, dst.id)
    _require_file_limits(kind, memo, src_token, dst_token, period)
    _remember_file_edge(kind, memo, src_token, dst_token, period)
    return RowPlan(row=index, action="create", label=label)


def apply_relations(
    db: Session,
    user: User,
    object_type: ObjectType,
    rows: list[dict[str, Any]],
    *,
    source: str = "",
    mode: str = "add",
    skip_missing: bool = False,
    max_rows: int = MAX_ROWS,
    on_progress: Progress = None,
    before_apply: Callable[[Plan], None] | None = None,
    mark: dict[str, Any] | None = None,
    datasource_id: uuid.UUID | None = None,
    evidence: Sequence[dict[str, Any] | None] | None = None,
) -> Plan:
    """계획을 다시 세워 넣는다.

    `evidence` 는 행과 같은 차례의 근거(ADR 0110) — 그 줄이 맺은 · 고친 선의 기록에 싣는다.

    `mark` 는 **새로 이은 선의 기록에 붙이는 표식**(`changes` 에 더한다 — `_` 로 시작하는 키라
    이력 · 알림이 칸으로 안 읽는다) — 이력에서 「어느 소스가 이었나」 를 읽게. `datasource_id`
    는 새로 이은 선의 주인(`ObjectRelation.datasource_id`)이다: 나중에 「이 소스가 이은 선」 만
    골라 정리할 근거다(`datasources/services.py` 의 처음부터 다시 받기)."""
    plan = plan_relations(
        db,
        user,
        object_type,
        rows,
        source=source,
        mode=mode,
        skip_missing=skip_missing,
        max_rows=max_rows,
        on_progress=on_progress,
        # 쓸 계획이다 — 개수 검사의 제한 쪽 끝을 파일 전체에서 id 차례로 한 번에 잠근다(함께
        # 맺는 다른 요청과 겹치지 않게, `_hold_file_ends`).
        lock_ends=True,
    )
    if not plan.ok:
        return plan
    if before_apply is not None:
        before_apply(plan)
    kinds = {row.slug: row for row in db.scalars(select(RelationType))}
    by_label = {row.label: row for row in kinds.values()}
    # **계획이 미리 읽은 것을 그대로 쓴다** — 끝점 · 속성 정의 · 이미 이어진 선. 예전에는
    # 적용이 그것을 처음부터 다시 물었다(줄마다 넷). 방금 세운 계획이라 같은 사실이다.
    # 계획의 것이 없으면 줄마다 잠근다(`_lock_needed` — 미리 잠근 끝이 없다).
    memo = plan.index if isinstance(plan.index, _RelIndex) else _RelIndex(lock_ends=True)
    refs = Refs(db, user)
    # **새 선은 모았다가 COPY 로 넣는다**(`_Writes`) — 감사 · 되돌릴 기록도 함께.
    writes = _Writes(db, ObjectRelation.__table__)
    #: 묶음이 실어 온 고정(선 id → 허브에서 낡았나) — 다 쓴 뒤 이 설치의 시계로 옮긴다.
    carried_pins: dict[uuid.UUID, bool] = {}
    for row_plan in plan.rows:
        _tick(on_progress, "적용", row_plan.row, len(rows))
        if row_plan.action == "unlink" and row_plan.object_id is not None:
            # 끊을 선은 파일 줄 **뒤에** 온다 — 그 감사 기록(ORM)이 모아 둔 새 선의 기록보다
            # 뒤에 들어가게 먼저 쓴다.
            writes.write()
            edge = db.get(ObjectRelation, row_plan.object_id)
            if edge is None:  # pragma: no cover - 방금 계획에서 찾았다
                continue
            audit.record(
                db,
                action="object.relation.remove",
                actor=user,
                target_table="object_relations",
                target_id=edge.id,
                target_label=row_plan.label,
                # **양 끝을 id 로 싣는다** — 없으면 객체 이력이 이 줄을 못 찾고 지켜보기 알림도
                # 안 간다(선은 바로 아래에서 지워져 끝을 되읽을 데가 없다).
                changes={
                    **audit.relation_endpoints(edge, "", ""),
                    "reason": "파일에 없어 끊음",
                },
                reason="일괄 가져오기 — 파일대로 맞춤",
            )
            journal.removed(
                db,
                "object_relations",
                edge.id,
                before=_edge_state(edge),
                label=row_plan.label,
            )
            db.delete(edge)
            continue
        # 파일에서 온 줄이다 — `row` 는 1부터.
        row = rows[row_plan.row - 1]
        if row_plan.action == "update" and row_plan.object_id is not None:
            edge = db.get(ObjectRelation, row_plan.object_id)
            if edge is None:  # pragma: no cover - 방금 계획에서 찾았다
                continue
            kind = kinds.get(edge.relation) or by_label[edge.relation]
            before = dict(edge.properties or {})
            was_note = edge.evidence_note or ""
            was_period = (edge.valid_from, edge.valid_to)
            # **`or` 로 잇지 않는다** — 속성 정의가 없는 종류는 빈 목록이라 거짓이고, 그러면
            # 줄마다 정의를 다시 물었다(2만 줄 근거 고치기 14.7초 중 9초 남짓, 2026-10-10).
            found_defs = memo.defs.get(kind.slug)
            if found_defs is None:
                found_defs = memo.defs[kind.slug] = relation_defs(db, kind)
            defs = found_defs
            wanted = _relation_properties(db, kind, row, refs, fresh=False, defs=defs)
            if wanted:
                edge.properties = validate_properties(defs, {**before, **wanted})
            note = str(row.get("evidence_note") or "").strip()
            if note:
                edge.evidence_note = note
            # 기간이 겹치는 있는 선을 이 줄의 기간으로(ADR 0039) — 계획이 그 선을 골랐다.
            period = _row_period(kind, row)
            if period != was_period:
                edge.valid_from, edge.valid_to = period
            # 묶음이 실어 온 고정(ADR 0041) — 계획이 뜻이 다르다고 본 선만.
            carried = _row_pin(kind, row)
            was_pin = _pin_state(edge.pinned_revision, edge.pinned_at)
            pin_moved = carried is not None and bool(
                {"pinned_revision", "pinned_at"} & set(row_plan.changes)
            )
            if carried is not None and pin_moved:
                edge.pinned_revision, edge.pinned_at = carried.revision, carried.at
                carried_pins[edge.id] = carried.stale
            journal.changed(
                db,
                "object_relations",
                edge.id,
                before={
                    "properties": before,
                    "evidence_note": was_note,
                    **_period_state(*was_period),
                    **(was_pin if pin_moved else {}),
                },
                after={
                    "properties": dict(edge.properties or {}),
                    "evidence_note": edge.evidence_note or "",
                    **_period_state(edge.valid_from, edge.valid_to),
                    **(_pin_state(edge.pinned_revision, edge.pinned_at) if pin_moved else {}),
                },
                label=row_plan.label,
            )
            changes: dict[str, Any] = {
                "properties": {"before": before, "after": edge.properties}
            }
            if period != was_period:
                changes["changed"] = audit.diff(
                    _period_state(*was_period), _period_state(*period)
                )
            writes.audit.record(
                action="object.relation.update",
                actor=user,
                target_table="object_relations",
                target_id=edge.id,
                target_label=row_plan.label,
                changes={**changes, **(_proof(evidence, row_plan.row) or {})},
                reason="일괄 가져오기",
            )
            writes.changed.append(edge)
            writes.maybe()
            continue
        if row_plan.action != "create":
            continue
        slug = str(row.get("relation") or "").strip()
        kind = kinds.get(slug) or by_label[slug]
        src_text = str(row.get("src") or "").strip()
        dst_text = str(row.get("dst") or "").strip()
        src = _memo_end(
            memo, ("src", src_text), _endpoint_maker(db, user, object_type, src_text, memo)
        )
        hint = _dst_hint(row)
        dst = _memo_end(
            memo,
            (_dst_memo(kind, hint), dst_text),
            _dst_maker(db, user, dst_text, kind, memo, hint),
        )
        if dst.is_system:
            # `links.add` 가 개수 제약을 넣기 직전에 다시 본다 — 앞 행이 채웠을 수 있다. 그
            # 감사 기록(ORM)이 **줄 차례대로** 들어가게 모아 둔 것을 먼저 쓰고, 뒤에 곧바로
            # 쓴다.
            writes.write()
            link = links.add(
                db,
                user,
                kind,
                system.end_of(src, object_type),
                dst,
                evidence_note=str(row.get("evidence_note") or "").strip(),
                reason="일괄 가져오기",
                # 계획 앞에서 잠근 끝은 다시 잠그지 않는다(`_hold_file_ends`).
                lock=_lock_needed(memo, kind, src.id, dst.id),
            )
            db.flush()
            row_plan.object_id = link.id
            writes.undo.created("object_links", link.id, label=row_plan.label)
            continue
        # **앞 행이 만든 선이 제약을 어길 수 있다.** 검사는 표를 보므로, 아직 안 쓴 선이
        # 있으면 그것을 못 본다 — 줄마다 쓰던 것을 없앤 뒤 이 구멍이 생겼다(실측).
        # 제약이 걸린 종류에서만 먼저 쓴다(대다수는 제약이 없어 그대로 빠르다).
        if _guarded(kind):
            writes.write()
            db.flush()
        # 기간 겹침(같은 선 · 이 파일 안)은 계획이 이미 봤다 — 같은 순간의 다른 요청은 DB 가.
        # 개수 제약의 끝은 계획 앞에서 잠갔다 — 다시 잠그지 않는다(`_hold_file_ends`).
        period = _row_period(kind, row)
        rel.require_cardinality(
            db,
            kind,
            src.id,
            dst.id,
            valid_from=period[0],
            valid_to=period[1],
            lock=_lock_needed(memo, kind, src.id, dst.id),
        )
        rel.require_no_cycle(db, kind, src.id, dst.id)
        # **id 를 여기서 정한다** — 감사 기록이 선이 들어가기를 기다리지 않는다.
        made = uuid.uuid4()
        # 계보 선의 고정(ADR 0041) — 실려 왔으면 그대로, 아니면 비워 두어 트리거가 박는다.
        # COPY 의 줄은 모두 같은 칸이어야 해서 늘 싣는다.
        carried = _row_pin(kind, row)
        if carried is not None:
            carried_pins[made] = carried.stale
        writes.rows.append(
            {
                "id": made,
                "src_object_id": src.id,
                "dst_object_id": dst.id,
                "relation": kind.slug,
                "properties": _relation_properties(
                    db, kind, row, refs, defs=memo.defs.get(kind.slug)
                ),
                "evidence_note": str(row.get("evidence_note") or "").strip(),
                "created_by_id": user.id,
                "datasource_id": datasource_id,
                "valid_from": period[0],
                "valid_to": period[1],
                "pinned_revision": carried.revision if carried is not None else None,
                "pinned_at": carried.at if carried is not None else None,
            }
        )
        row_plan.object_id = made
        writes.undo.created("object_relations", made, label=row_plan.label)
        # 같은 파일에 같은 선이 두 번이면 계획이 막는다(`_require_file_twice`) — 예전에 여기서
        # `memo.edges` 에 적던 것은 적용에서 다시 읽는 곳이 없었다.
        writes.audit.record(
            action="object.relation.add",
            actor=user,
            target_table="object_relations",
            target_id=made,
            target_label=row_plan.label,
            workspace_id=src.owner_workspace_id,
            changes={
                **audit.relation_ends(
                    kind.slug,
                    src.id,
                    dst.id,
                    src.label,
                    dst.label,
                    valid_from=period[0],
                    valid_to=period[1],
                ),
                **(mark or {}),
                **(_proof(evidence, row_plan.row) or {}),
            },
            reason="일괄 가져오기",
        )
        writes.maybe()
    # 남은 것을 넣는다 — **묶음 한 줄보다 먼저**(감사의 차례는 넣는 차례다).
    writes.write()
    # 실려 온 고정 중 바뀐 때로 판정하는 것은 이 설치의 시계로(ADR 0041).
    db.flush()
    lineage.settle_carried(db, carried_pins)
    audit.record(
        db,
        action="object.relation.import",
        actor=user,
        target_table="object_relations",
        target_id=None,
        target_label=object_type.slug,
        changes={"rows": len(rows), **plan.counts},
    )
    db.commit()
    return plan


def _edge_state(edge: ObjectRelation) -> dict[str, Any]:
    """선 하나를 **되살릴 수 있는 만큼** — 되돌릴 기록에 담는 모양. 유효 기간도(ADR 0039) —
    빠뜨리면 되살린 선이 늘 유효한 선이 되어 지난 구성이 지금 구성에 섞인다."""
    return {
        "src": str(edge.src_object_id),
        "dst": str(edge.dst_object_id),
        "relation": edge.relation,
        "properties": dict(edge.properties or {}),
        "evidence_note": edge.evidence_note or "",
        **_period_state(edge.valid_from, edge.valid_to),
        # 계보 선의 고정(ADR 0041) — 되살린 선이 새로 박히지 않고 그때의 기준을 지킨다.
        **(
            _pin_state(edge.pinned_revision, edge.pinned_at)
            if edge.pinned_at is not None
            else {}
        ),
    }


def _pin_state(revision: str | None, at: datetime | None) -> dict[str, Any]:
    """되돌릴 기록에 싣는 고정 — 시각은 글자(ISO)로."""
    return {"pinned_revision": revision, "pinned_at": at.isoformat() if at else None}


def _period_state(valid_from: date | None, valid_to: date | None) -> dict[str, Any]:
    """되돌릴 기록 · 감사에 싣는 기간 — 글자(ISO)로."""
    return {
        "valid_from": valid_from.isoformat() if valid_from else None,
        "valid_to": valid_to.isoformat() if valid_to else None,
    }


def export_relations(db: Session, user: User, object_type: ObjectType) -> list[dict[str, Any]]:
    """이 타입에서 **출발하는** 관계. 끝점은 식별자(없으면 이름)로."""
    src = ObjectInstance
    rows = db.execute(
        select(ObjectRelation, src)
        .join(src, src.id == ObjectRelation.src_object_id)
        .where(
            src.type_id == object_type.id,
            src.deleted_at.is_(None),
            visible_owner_clause(user, src.owner_workspace_id),
        )
        .order_by(ObjectRelation.created_at)
    ).all()
    dst_ids = {edge.dst_object_id for edge, _ in rows}
    dsts = (
        {
            one.id: one
            for one in db.scalars(
                select(ObjectInstance).where(
                    ObjectInstance.id.in_(dst_ids),
                    ObjectInstance.deleted_at.is_(None),
                    visible_owner_clause(user, ObjectInstance.owner_workspace_id),
                )
            )
        }
        if dst_ids
        else {}
    )
    periodic = edges.kinds_with_periods(db)
    out: list[dict[str, Any]] = []
    for edge, source in rows:
        target = dsts.get(edge.dst_object_id)
        if target is None:
            continue
        # **관계에 붙은 속성도 함께 낸다.** 안 실으면 내려받아 고쳐 다시 넣는 길에서
        # 그 값만 조용히 사라진다(근거 건수 · 근거 종류처럼).
        out.append(
            {
                "src": source.key or source.label,
                "relation": edge.relation,
                "dst": target.key or target.label,
                "evidence_note": edge.evidence_note or "",
                # 기간을 가리지 않고 전부 — 고쳐서 다시 넣는 길이라, 지난 · 앞으로의 선을 빼면
                # 「파일대로 맞춤」 이 그 선을 끊는다(ADR 0039). 기간을 받는 종류의 줄만.
                **(
                    {
                        "valid_from": edge.valid_from.isoformat() if edge.valid_from else "",
                        "valid_to": edge.valid_to.isoformat() if edge.valid_to else "",
                    }
                    if edge.relation in periodic
                    else {}
                ),
                **{
                    key: MULTI_SEP.join(str(one) for one in value)
                    if isinstance(value, list)
                    else value
                    for key, value in (edge.properties or {}).items()
                    if value is not None and value != []
                },
            }
        )
    # 원 표(system)로 가는 선도 같은 파일에 — 도착점은 그 표의 식별자(부서 slug 등)로.
    # 안 실으면 내보낸 파일을 다시 넣었을 때 그 선만 빠지고, 빠진 것은 안 보인다.
    types = system.types_by_slug(db)
    srcs = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.type_id == object_type.id,
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(user, ObjectInstance.owner_workspace_id),
            )
        )
    }
    if srcs:
        link_rows = list(
            db.scalars(
                select(ObjectLink)
                .where(ObjectLink.src_id.in_(srcs))
                .order_by(ObjectLink.created_at)
            )
        )
        for link in link_rows:
            target_type = types.get(link.dst_type)
            if target_type is None or not system.is_system(target_type):
                continue
            ref = system.find(db, target_type, link.dst_id)
            if ref is None:
                continue
            origin = srcs[link.src_id]
            out.append(
                {
                    "src": origin.key or origin.label,
                    "relation": link.relation,
                    "dst": ref.key,
                    "evidence_note": link.evidence_note or "",
                }
            )
    return out
