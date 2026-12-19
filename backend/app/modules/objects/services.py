"""객체의 정합 — **DB 제약으로 못 거는 것들.**

`key` 의 유니크 범위가 타입마다 다르고(`key_scope`), 참조가 가리키는 객체는
JSONB 안에 있다. 둘 다 DB 가 안 잡아 주므로 여기서 잡는다.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Numeric,
    Select,
    Text,
    and_,
    any_,
    bindparam,
    case,
    cast,
    exists,
    false,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    union,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, array
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Session, aliased

from app.modules.accounts.models import User
from app.modules.objects import system, uniqueindex
from app.modules.objects.models import (
    ObjectAlias,
    ObjectInstance,
    ObjectLink,
    ObjectYear,
    SavedView,
)
from app.modules.ontology.models import ObjectType, PropertyDef
from app.modules.ontology.services import (
    InvalidValue,
    merge_properties,
    object_ref_ids,
    validate_properties,
)
from app.modules.workspaces.models import Workspace
from app.shared import audit, extensions
from app.shared.errors import Conflict, code
from app.shared.text import compare_key, like_escape, search_words

if TYPE_CHECKING:  # 실행 때는 안 읽는다 — scope 가 이 모듈을 읽는다(방향은 한쪽).
    from app.modules.objects.scope import Scope


def properties_of(db: Session, type_id: uuid.UUID) -> list[PropertyDef]:
    return list(
        db.scalars(
            select(PropertyDef)
            .where(PropertyDef.owner_kind == "type", PropertyDef.owner_id == type_id)
            .order_by(PropertyDef.sort_order, PropertyDef.label)
        )
    )


def leftover_properties(
    defs: Iterable[PropertyDef], values: Mapping[str, Any] | None
) -> dict[str, Any]:
    """저장값 가운데 **지금 정의에 없는 키**의 것 — 지운 속성의 값(정의를 지워도 값은 남긴다,
    ADR 0103 §5)이나 타입 옮기기가 실어 온 옛 값. 화면에는 안 보이고, 같은 키로 정의를
    되살리면 돌아온다."""
    known = {one.key for one in defs}
    return {key: value for key, value in (values or {}).items() if key not in known}


def patched_properties(
    defs: list[PropertyDef], current: Mapping[str, Any] | None, patch: Mapping[str, Any]
) -> dict[str, Any]:
    """부분 수정의 값 묶음 — 지금 값에 보낸 칸을 병합해(`merge_properties`) 지금 정의로
    검사하고 저장할 모양으로 돌려준다. 객체 수정 · 일괄 수정 · 파일 입력 · 행동 실행 · 데이터
    소스가 함께 쓴다.

    **지금 정의에 없는 저장값(`leftover_properties`)은 검사에서 빼고 그대로 남긴다.** 저장값
    전체를 지금 정의로 검사하던 때는, 값이 남은 속성을 지운 뒤로 그 객체의 어느 칸을 고쳐도
    「정의되지 않은 속성입니다」 로 거절됐다 — 지운 칸은 폼에 없어 화면에서는 풀 길도 없었다
    (2026-12-19 점검).

    **모르는 키는 보낸 칸에서만 거절한다**(ONTOLOGY-0020). 저장된 값을 그대로 되보낸 것은
    바꾸지 않은 것이라 받고(화면의 수정 폼은 받은 값을 통째로 되보낸다), `null` 은 그 남은 값을
    지운다.
    """
    current = current or {}
    known = {one.key for one in defs}
    refused = sorted(
        key
        for key, value in patch.items()
        if key not in known
        and value is not None
        and (key not in current or current[key] != value)
    )
    if refused:
        # 정의의 검사(`validate_properties`)와 같은 코드 · 같은 말이다.
        raise InvalidValue(
            code("ONTOLOGY", 20),
            f"정의되지 않은 속성입니다: {', '.join(refused)}. "
            "속성을 먼저 정의하거나 키를 확인하세요.",
        )
    merged = merge_properties(dict(current), dict(patch))
    cleaned = validate_properties(
        defs, {key: value for key, value in merged.items() if key in known}
    )
    return {**cleaned, **leftover_properties(defs, merged)}


def require_year_order(valid_from_year: int | None, valid_to_year: int | None) -> None:
    """유효 시작 연도가 끝 연도보다 늦으면 거절한다 — 그런 객체는 어느 해의 목록에도 안
    든다(연도 기준 목록은 「시작 ≤ 그 해 ≤ 끝」 으로 거른다, `apply_year`). 비운 쪽은 열린
    끝이다."""
    if (
        valid_from_year is not None
        and valid_to_year is not None
        and valid_from_year > valid_to_year
    ):
        raise InvalidValue(
            code("OBJECTS", 175),
            f"시작 연도({valid_from_year})가 끝 연도({valid_to_year})보다 늦습니다 — 유효 "
            "연도는 시작 연도가 끝 연도와 같거나 그 앞이어야 합니다.",
        )


#: 식별자 · 이름의 길이 — 표의 칸(`objects.key` String(120) · `label` String(200))과 같다.
#: 여기서 안 보면 넘친 값이 DB 에서 터져 500 이 되고, 파일 가져오기는 계획을 통과한 뒤
#: 적용에서 작업이 통째로 실패한다(2026-10-08).
KEY_MAX = 120
LABEL_MAX = 200


#: DB 가 못 담는 글자 — Postgres 의 text 는 NUL(`\x00`)을 못 담고, JSONB 는 `\u0000` 을
#: 거절한다. 그대로 보내면 드라이버 · DB 가 거절한 것이 500 「서버 오류」 로 나갔다(2026-12-05
#: 점검 — 이름 · 설명 · 속성 · 문서 본문 · 행으로 넣기). 받는 자리에서 칸 이름과 함께 422 로
#: 말한다. 여기서 못 본 자리는 오류 처리기가 같은 말로 422 를 낸다(`errors.py`).
NUL = "\x00"


def require_no_nul(what: str, *values: str | None) -> None:
    """글자 칸에 NUL(`\\x00`)이 들었으면 그 칸 이름과 함께 거절한다(422)."""
    if any(value and NUL in value for value in values):
        raise InvalidValue(
            code("OBJECTS", 163),
            f"{what}에 보이지 않는 NUL 문자(\\x00)가 들어 있습니다 — DB 에 저장할 수 없는 "
            "글자입니다. 그 문자를 삭제하고 다시 보내 주세요(파일 · 복사한 글에 섞여 오곤 "
            "합니다).",
        )


def normalize_key(object_type: ObjectType, key: str | None) -> str | None:
    """타입의 `key_policy` 에 비추어 식별자를 받아들이거나 거절한다."""
    require_no_nul("식별자", key)
    key = (key or "").strip() or None

    if object_type.key_policy == "none":
        if key is not None:
            raise InvalidValue(
                code("OBJECTS", 1),
                f"{object_type.label}은 식별자를 쓰지 않는 타입입니다. 이름만 입력하세요.",
            )
        return None

    if object_type.key_policy == "required" and key is None:
        raise InvalidValue(
            code("OBJECTS", 2), f"{object_type.label}은 식별자가 반드시 있어야 합니다."
        )
    if key is not None and len(key) > KEY_MAX:
        raise InvalidValue(
            code("OBJECTS", 6),
            f"식별자는 {KEY_MAX}자까지입니다({len(key)}자): {key[:40]}…",
        )
    return key


def require_label_fits(label: str) -> None:
    """이름이 칸에 들어가나 — 화면 요청은 스키마가 보고, 파일 가져오기가 이것을 부른다."""
    require_no_nul("이름", label)
    if len(label) > LABEL_MAX:
        raise InvalidValue(
            code("OBJECTS", 7),
            f"이름은 {LABEL_MAX}자까지입니다({len(label)}자): {label[:40]}…",
        )


def stored_text(value: Any) -> str:
    """값 하나가 **JSONB 에서 글자로 꺼냈을 때**(`properties ->> 키`)의 모양.

    유일 속성의 겹침을 이 글자로 견준다. `str()` 로 견주면 예/아니오(`True` ↔ `true`)와 여러
    값(`['a']` ↔ `["a"]`)이 저장된 글자와 영영 안 맞아, 그 칸들은 유일 검사가 아예 안
    걸렸다(2026-10-08). 글자 · 숫자는 예전과 같다.
    """
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def require_key_free(
    db: Session,
    object_type: ObjectType,
    key: str | None,
    *,
    owner_workspace_id: uuid.UUID | None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """같은 식별자가 이미 있는가.

    **범위가 타입마다 달라 DB 유니크로 못 건다.** `global` 은 전사에서 하나,
    `workspace` 는 부서 안에서 하나다. 외부 시스템과 맞물리는 축은 `global`
    이어야 한다 — 부서마다 같은 부품번호가 다른 것을 가리키면, 그 데이터로는
    아무 질문에도 답할 수 없다.
    """
    if key is None:
        return

    stmt = select(ObjectInstance.id).where(
        ObjectInstance.type_id == object_type.id,
        ObjectInstance.key == key,
        ObjectInstance.deleted_at.is_(None),
    )
    if object_type.key_scope == "workspace":
        if owner_workspace_id is None:
            stmt = stmt.where(ObjectInstance.owner_workspace_id.is_(None))
        else:
            stmt = stmt.where(ObjectInstance.owner_workspace_id == owner_workspace_id)
    if exclude_id is not None:
        stmt = stmt.where(ObjectInstance.id != exclude_id)

    if db.scalar(stmt) is not None:
        where = "이 부서에" if object_type.key_scope == "workspace" else "이미"
        raise Conflict(
            code("OBJECTS", 3),
            f"같은 식별자가 {where} 있습니다: {key}. "
            "찾아서 수정하는 편이 낫습니다 — 같은 것이 둘이 되면 둘 다 못 믿게 됩니다.",
        )


def require_refs_exist(
    db: Session,
    defs: list[PropertyDef],
    values: dict[str, Any],
    before: dict[str, Any] | None = None,
    *,
    user: User | None = None,
) -> None:
    """참조가 가리키는 객체가 실제로 있고, **그 칸의 대상 타입인가.**

    **없는 것을 가리키는 참조를 저장하면 화면에 빈 칸으로 나오고**, 그것이
    「값이 없음」 인지 「가리키던 것이 사라짐」 인지 구별할 수 없다. 대상 밖의 것을
    가리키면 「공급사」 칸에 부품이 들어가고, 그 칸으로 거르거나 세는 모든 답이 틀린다.
    대상 검사는 **새로 적힌 값만** 본다(`before` — 고치기 전 값).

    `user` 를 주면 새로 적힌 값이 **그 사람이 볼 수 있는 객체**여야 한다 — 없는 것과 같은 말로
    거절한다. 안 보면 id 만 알면 남의 부서 객체를 칸에 넣을 수 있었고, 상세의 이름표가 그
    이름을 보였다(2026-10-08). 파일 가져오기 · 관계 잇기는 이미 보이는 것만 찾는다.
    """
    if not object_ref_ids(defs, values):
        return
    # 상대가 system 타입이면 원 표에서, 아니면 객체 표에서 — `system.py` 가 가른다.
    missing = system.missing_refs(db, defs, values)
    if user is not None:
        hidden = system.hidden_objects(db, user, _fresh_refs(defs, values, before))
        missing += [str(one) for one in sorted(hidden) if str(one) not in missing]
    if missing:
        raise InvalidValue(
            code("OBJECTS", 4),
            f"가리키는 객체를 찾을 수 없습니다: {', '.join(missing)}",
        )
    wrong = system.wrong_type_refs(db, defs, values, before)
    if wrong:
        raise InvalidValue(
            code("OBJECTS", 94), f"참조 칸의 대상이 아닌 것을 가리킵니다: {'; '.join(wrong)}"
        )


def _fresh_refs(
    defs: list[PropertyDef], values: dict[str, Any], before: dict[str, Any] | None
) -> set[uuid.UUID]:
    """참조 칸에 **새로 적힌** id — 이미 있던 값은 그 사이 상대가 다른 부서로 옮겨 갔을 수
    있다. 그 칸을 안 건드리는 저장까지 막으면 사람은 무엇을 고쳐야 할지 모른다."""

    def ids(raw: Any) -> set[uuid.UUID]:
        out: set[uuid.UUID] = set()
        for item in raw if isinstance(raw, list) else [raw]:
            if isinstance(item, str) and item:
                try:
                    out.add(uuid.UUID(item))
                except ValueError:
                    continue
        return out

    fresh: set[uuid.UUID] = set()
    for definition in defs:
        if definition.data_type != "object_ref" or definition.key not in values:
            continue
        fresh |= ids(values[definition.key]) - ids((before or {}).get(definition.key))
    return fresh


def require_unique_properties(
    db: Session,
    object_type: ObjectType,
    defs: list[PropertyDef],
    values: dict[str, Any],
    *,
    owner_workspace_id: uuid.UUID | None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """`unique` 인 속성이 이미 쓰이고 있는가.

    **DB 유니크로 못 건다** — 값이 JSONB 안에 있고, 범위가 타입마다 다르다.
    범위는 `key_scope` 를 따른다: 두 벌의 규칙을 만들면 「식별자는 전사인데
    시리얼은 부서」 같은 상태가 생기고, 그것을 기억할 사람이 없다.

    **같은 것이 둘이 되면 둘 다 못 믿게 된다** — 어느 쪽이 맞는지 알 방법이 없다.
    """
    unique_keys = [d.key for d in defs if d.unique and d.key in values]
    if not unique_keys:
        return

    for key in unique_keys:
        value = values.get(key)
        if value is None or value == "" or value == []:
            continue
        # 타입 · 칸 키는 글자로 박은 식이다 — 큰 타입의 유일 칸 색인(`uniqueindex`)과 글자
        # 그대로 같아야 플래너가 그것을 탄다(없으면 200만 건 타입에서 한 번에 0.9 ~ 2.9초).
        stmt = select(ObjectInstance.id).where(
            uniqueindex.in_type(object_type.id), uniqueindex.equals(key, stored_text(value))
        )
        if object_type.key_scope == "workspace":
            if owner_workspace_id is None:
                stmt = stmt.where(ObjectInstance.owner_workspace_id.is_(None))
            else:
                stmt = stmt.where(ObjectInstance.owner_workspace_id == owner_workspace_id)
        if exclude_id is not None:
            stmt = stmt.where(ObjectInstance.id != exclude_id)

        if db.scalar(stmt) is not None:
            label = next(d.label for d in defs if d.key == key)
            where = "이 부서에" if object_type.key_scope == "workspace" else "이미"
            raise Conflict(
                code("OBJECTS", 5),
                f"{label}에 같은 값이 {where} 있습니다: {value}. "
                "같은 것이 둘이 되면 둘 다 못 믿게 됩니다 — 찾아서 수정하는 편이 낫습니다.",
            )


#: 두 글자 조각이 이 비율보다 많은 행에 들어 있으면 조각 인덱스를 안 건다 — 어차피 표를 다
#: 읽는데, 거기에 칸마다 조각을 만드는 값이 더해져 두 배로 느려졌다(실측: 「C0」 이 기록 200만
#: 건 전부에 들어 있어 3.1 → 12.8초).
BIGRAM_BROAD = 0.02

_BIGRAM_INDEX = {
    "label": "ix_objects_label_bigram",
    "key": "ix_objects_key_bigram",
    "alias": "ix_object_aliases_value_bigram",
}
_BIGRAM_FREQ = text(
    """
    SELECT s.tablename, x.e, x.f
    FROM pg_stats s,
         unnest(s.most_common_elems::text::text[], s.most_common_elem_freqs) AS x(e, f)
    WHERE s.schemaname = current_schema() AND s.tablename = ANY(:names) AND x.e = ANY(:pairs)
    """
)


def word_patterns(term: str | None) -> list[str]:
    """`search_words` 의 낱말마다 `ILIKE` 틀 — `escape="\\\\"` 와 함께 쓴다(`like_escape`)."""
    return [f"%{like_escape(one)}%" for one in search_words(term)]


def bigram_plan(db: Session, term: str | None) -> dict[str, list[str]]:
    """두 글자 낱말로 찾을 때 조각 인덱스를 걸 자리 — {`label` · `key` · `alias`: [조각 …]}.

    trigram 은 세 글자부터라 두 글자는 조각 인덱스(`sp_bigrams`, 0054)로 거른다. 낱말로 나눠
    찾으므로(`search_words`) 두 글자 낱말이 여럿일 수 있고, 그 조각을 **한 배열**로 건다(`@>` —
    모두 든 것). 다만 **흔한 조각**은 뺀다 — 그 비율은 Postgres 가 그 인덱스에 모아 둔
    통계(`pg_stats` 의 자주 나오는 원소)로 안다. 통계에 없으면 드문 것이다."""
    # 소문자로 바꾼 뒤에 잰다 — 「İS」 는 바꾸면 세 글자(i̇s)라 조각이 아니다(예전 규칙과
    # 같다).
    pairs = sorted({low for one in search_words(term) if len(low := one.lower()) == 2})
    if not pairs:
        return {}
    broad = {
        (name, pair)
        for name, pair, freq in db.execute(
            _BIGRAM_FREQ, {"names": list(_BIGRAM_INDEX.values()), "pairs": pairs}
        )
        if freq is not None and freq > BIGRAM_BROAD
    }
    plan: dict[str, list[str]] = {}
    for where, index in _BIGRAM_INDEX.items():
        kept = [pair for pair in pairs if (index, pair) not in broad]
        if kept:
            plan[where] = kept
    return plan


def _bigram(column: Any, pairs: list[str] | None) -> tuple[Any, ...]:
    """두 글자 낱말로 찾을 때 — 두 글자 조각 인덱스로 먼저 거른다(`sp_bigrams`, 0054). 같은
    말을 `ILIKE` 가 다시 본다."""
    if not pairs:
        return ()
    return (func.sp_bigrams(column).op("@>")(cast(array(pairs), ARRAY(Text))),)


def relevance_order(term: str) -> list[Any]:
    """찾은 줄의 차례 — **꼭 맞는 것이 맨 위**다.

    가나다 순이면 「BT-2041」 을 찾은 사람의 그 줄이 「BT-20411」 · 「BT-20412」 … 사이에
    묻히고, MCP 의 기본 20줄에서는 빠지기까지 한다 — 그러면 AI 는 「없다」 고 답한다. 그래서
    네 자리로 세운다:

        0  꼭 맞음 — 이름 · 식별자(대소문자 무시) · 별칭(비교키)이 그 말과 같다
        1  이름 · 식별자가 그 말로 시작한다
        2  이름에 낱말이 모두 들었다
        3  나머지 — 식별자 · 별칭에만 들었다

    같은 자리 안에서는 **짧은 이름부터**(「볼트」 를 찾으면 「볼트 M8」 이 「육각 볼트 M8
    x 20」 보다 앞), 그다음 이름 · id 다(쪽을 넘겨도 차례가 같게).

    **걸러진 줄에만 계산한다** — `containing_ids` 로 좁힌 뒤의 줄마다 식 몇 개다. 별칭은 그
    객체의 것만 객체 id 색인(`ix_object_aliases_object`)으로 짚는다(별칭 표를 통째로 비교키로
    훑지 않는다). 식별자는 비교키 식(`NORMALIZED_KEY_SQL` — NFKC · 공백 정리) 대신 대소문자만
    무시한다 — 차례를 매기는 데는 그것으로 족하고, 비교키 식은 줄마다 비싸다(판매 모델
    6,000건이 모두 걸리는 찾기에서 순위 식의 몫이 약 25ms → 약 7ms, 2,000만 건 실측 DB)."""
    text = term.strip()
    lowered = text.lower()
    label = func.lower(ObjectInstance.label)
    key = func.lower(ObjectInstance.key)
    alias_exact = exists().where(
        ObjectAlias.object_id == ObjectInstance.id, ObjectAlias.norm == compare_key(text)
    )
    patterns = word_patterns(text)
    in_label = (
        and_(*(ObjectInstance.label.ilike(one, escape="\\") for one in patterns))
        if patterns
        else false()
    )
    rank = case(
        (or_(label == lowered, key == lowered, alias_exact), 0),
        (
            or_(
                label.startswith(lowered, autoescape=True),
                key.startswith(lowered, autoescape=True),
            ),
            1,
        ),
        (in_label, 2),
        else_=3,
    )
    return [rank, func.length(ObjectInstance.label), ObjectInstance.label, ObjectInstance.id]


def is_exact(term: str, label: str, key: str | None, alias_norms: list[str]) -> bool:
    """`relevance_order` 의 「꼭 맞음」(0 자리)과 같은 판정 — 화면 · AI 가 그 줄을 「꼭 맞음」
    으로 표시할 근거. 둘이 따로 정하면 맨 위의 줄에 표시가 없거나, 표시가 중간에 선다."""
    lowered = term.strip().lower()
    return (
        label.lower() == lowered
        or (key is not None and key.lower() == lowered)
        or compare_key(term.strip()) in alias_norms
    )


def containing_ids(
    patterns: str | list[str],
    *,
    type_clause: Any = None,
    alias_type_clause: Any = None,
    fields: tuple[str, ...] = ("label", "key"),
    escape: str | None = None,
    bigrams: dict[str, list[str]] | None = None,
    with_type: bool = False,
    extra: tuple[Any, ...] = (),
) -> Any:
    """「이 글자가 들어간 것」 의 id — 이름 · 식별자 · 속성 칸 · 별칭을 **따로 묻고
    합친다**(UNION).

    한 `WHERE` 에 `label ILIKE … OR key ILIKE … OR id IN (별칭)` 으로 묶으면 Postgres 가
    trigram 인덱스를 못 쓰고 표 전체를 읽는다 — 별칭 부분 질의가 비트맵 OR 을 막아서다
    (실측: 기록 200만 건에서 627ms, 따로 묻고 합치면 9ms, ADR 0010).

    틀(`patterns`)이 여럿이면(낱말로 나눠 찾기, `word_patterns`) **한 칸에 모두 든 것**이다 —
    이름에 「S24」 · 「후면」 · 「커버」 가 다 들어야 한다. 낱말이 이름과 별칭에 나뉘어 든 것은
    안 걸린다: 칸을 넘어 맞추려면 낱말마다 따로 모아 교집합을 내야 하고, 그때는 흔한 낱말
    하나가 수백만 줄을 모은다(ADR 0057). 한 칸 안의 `ILIKE` 여럿은 같은 trigram 인덱스를 함께
    탄다.

    `bigrams`(`bigram_plan`)가 있으면 두 글자 조각 인덱스를 함께 건다 — trigram 은 세
    글자부터라 「소음」 은 표 전체를 읽었다.

    `with_type` 이면 (id, 타입 id) 쌍이다 — 타입마다 몇 건인지를 **모으는 길에서** 센다
    (통합 검색의 `counts`). 걸린 것을 id 로 다시 짚어 타입을 읽으면 걸린 줄마다 객체를 한 번
    더 읽는다 — 「SM-X」 에 판매 · 생산 기록 20만 건이 걸리자 그것만 2초였다(2,000만 건 실측
    DB). `extra` 는 객체에 거는 조건(지움 · 볼 수 있는 범위)을 모으는 쪽에 함께 건다 — 별칭
    쪽은 객체를 이어 건다. 둘 다 안 주면 예전과 같다."""
    plan = bigrams or {}
    likes = [patterns] if isinstance(patterns, str) else list(patterns)
    where = (*(() if type_clause is None else (type_clause,)), *extra)
    columns: tuple[Any, ...] = (
        (ObjectInstance.id, ObjectInstance.type_id) if with_type else (ObjectInstance.id,)
    )
    parts: list[Any] = []
    for field in fields:
        if field == "label":
            column: Any = ObjectInstance.label
            indexed = _bigram(column, plan.get("label"))
        elif field == "key":
            column = ObjectInstance.key
            indexed = _bigram(column, plan.get("key"))
        elif field.startswith("properties."):
            column = ObjectInstance.properties[field.split(".", 1)[1]].astext
            indexed = ()
        else:
            continue
        parts.append(
            select(*columns).where(
                *where, *indexed, *(column.ilike(one, escape=escape) for one in likes)
            )
        )
    # 별칭에도 걸린다 — 「앤시스」 로 찾아도 「Ansys」 가 나와야 새로 만들지 않는다.
    alias_where = () if alias_type_clause is None else (alias_type_clause,)
    alias_part = select(ObjectAlias.object_id)
    if with_type or extra:
        # 타입 · 객체 조건은 객체에 있다 — 별칭에 걸린 것만 이어 읽는다(대개 몇 줄이다).
        alias_part = (
            select(ObjectAlias.object_id, *([ObjectInstance.type_id] if with_type else []))
            .select_from(ObjectAlias)
            .join(ObjectInstance, ObjectInstance.id == ObjectAlias.object_id)
        )
        alias_where = (*alias_where, *extra)
    parts.append(
        alias_part.where(
            *alias_where,
            *_bigram(ObjectAlias.value, plan.get("alias")),
            *(ObjectAlias.value.ilike(one, escape=escape) for one in likes),
        )
    )
    return union(*parts)


def apply_search(db: Session, stmt: Select[Any], scope: Scope, term: str) -> Select[Any]:
    """`list_view.search` 가 가리키는 자리들을 훑는다.

    안 정해 뒀으면 이름과 식별자를 본다 — **빈 결과보다 그럴듯한 기본이 낫다.** 인터페이스
    목록이면 그 인터페이스의 `list_view` 와 구현 타입 전부의 별칭을 본다.

    정해 둔 자리가 **모두 글자로 못 훑는 것**(상태 · 만든 때처럼 뷰 검증은 받는 자리)이면
    이름과 식별자로 떨어진다 — 예전에는 검색어를 말없이 버려 목록 전체가 「검색 결과」 로
    나왔다(2026-10-08). 검색어의 `%` · `_` 는 글자 그대로 찾는다(통합 검색과 같다). 띄어 쓴
    낱말은 한 칸에 모두 든 것을 찾는다(`search_words`, ADR 0057).
    """
    view = scope.list_view
    # 보는 사람에게 가려진 칸(열람 제한, ADR 0112 — `scope.hidden`)은 검색 칸에서 조용히 뺀다:
    # 그 칸으로 찾으면 값이 샌다. 설정은 관리자의 것이라 거절할 사람이 없다.
    fields = tuple(
        one
        for one in (view.get("search") or ["label", "key"])
        if (one in ("label", "key") or one.startswith("properties."))
        and one.removeprefix("properties.") not in scope.hidden
    ) or ("label", "key")
    matched = containing_ids(
        word_patterns(term),
        type_clause=scope.clause(),
        alias_type_clause=scope.clause(ObjectAlias.type_id),
        fields=fields,
        escape="\\",
        bigrams=bigram_plan(db, term),
    )
    return stmt.where(ObjectInstance.id.in_(matched))


def apply_property_filters(stmt: Select[Any], filters: dict[str, str]) -> Select[Any]:
    """`?p.<key>=<값>` 으로 온 거르기. **문자열 비교만 한다** — 범위 질의는
    아직 없다. 없는 것을 있는 척하지 않는다."""
    for key, value in filters.items():
        stmt = stmt.where(ObjectInstance.properties[key].astext == value)
    return stmt


def apply_sort(
    stmt: Select[Any], view: dict[str, Any], hidden: frozenset[str] = frozenset()
) -> Select[Any]:
    """`list_view.sort` 대로. 안 정해 뒀으면 이름순. 정렬 칸이 보는 사람에게 가려진
    칸(`hidden`, ADR 0112)이면 이름순 — 차례만으로도 값의 크기가 샌다.

    **마지막에 id 로 한 번 더 세운다.** 이름이 같은 줄의 차례가 정해지지 않으면 쪽마다 달라질
    수 있다 — 쪽을 넘기면 어떤 것은 두 번 나오고 어떤 것은 안 나와, 목록에 있는데 못 찾는다
    (맞는 줄을 먼저 모아 정렬하는 길 `page_rows` 에서 실제로 그랬다)."""
    sort = view.get("sort") or {}
    field = sort.get("field") or "label"
    descending = (sort.get("dir") or "asc") == "desc"
    if field.startswith("properties.") and field.split(".", 1)[1] in hidden:
        field, descending = "label", False

    # 뷰 검증이 정렬 칸으로 받는 것(`ontology/views.BUILT_IN_FIELDS`)은 **모두 정렬된다** —
    # 상태 · 만든 때 · 소유 부서가 말없이 이름순으로 떨어지던 것(2026-10-08).
    first: list[Any] = []
    if field == "label":
        column: Any = ObjectInstance.label
    elif field == "key":
        column = ObjectInstance.key
    elif field == "updated_at":
        column = ObjectInstance.updated_at
    elif field == "created_at":
        column = ObjectInstance.created_at
    elif field == "status":
        column = ObjectInstance.status
    elif field == "owner_workspace":
        # 부서는 **이름으로** — id 순은 아무 뜻이 없다. 전역(없음)은 끝에.
        name = (
            select(Workspace.name)
            .where(Workspace.id == ObjectInstance.owner_workspace_id)
            .scalar_subquery()
        )
        first = [name.desc().nulls_last() if descending else name.asc().nulls_last()]
        column = ObjectInstance.label
    elif field.startswith("properties."):
        raw = ObjectInstance.properties[field.split(".", 1)[1]]
        # **숫자는 숫자로** — 글자로 세우면 10 · 100 · 9 가 된다. 숫자로 저장된 값만 숫자로
        # 읽고(못 읽는 값 · 빈 값은 끝으로), 같은 수 · 글자 칸은 글자로 한 번 더 세운다.
        number = case(
            (func.jsonb_typeof(raw) == "number", cast(raw.astext, Numeric)), else_=None
        )
        first = [number.desc().nulls_last() if descending else number.asc().nulls_last()]
        column = raw.astext
    else:
        column = ObjectInstance.label

    return stmt.order_by(
        *first,
        column.desc() if descending else column.asc(),
        ObjectInstance.id.desc() if descending else ObjectInstance.id.asc(),
    )


def audit_state(row: ObjectInstance) -> dict[str, Any]:
    """감사 기록이 비교하는 **객체의 값 전체** — 고치는 길이 모두 이것 하나를 쓴다.

    길마다 칸 목록을 따로 적었더니 설명·연도·소유 부서가 빠졌고, 그 칸을 바꾼 기록은
    diff 가 비어 「고침」 만 남았다. 누가 설명을 바꿨는지 답할 수 없고, 지켜보는 사람의
    알림에도 칸 이름이 없고, 그 시점으로 되돌릴 수도 없었다. 한 벌이면 새 칸이 생겨도
    한 곳만 고친다.
    """
    return {
        "key": row.key,
        "label": row.label,
        "description": row.description or "",
        "status": row.status,
        "valid_from_year": row.valid_from_year,
        "valid_to_year": row.valid_to_year,
        "owner_workspace_id": str(row.owner_workspace_id) if row.owner_workspace_id else None,
        "properties": dict(row.properties or {}),
    }


#: 맞는 줄이 이 수 이하면 **먼저 다 모으고 정렬한다**(`page_rows`). 모으는 값은 맞는 줄 수에
#: 비례하고, 정렬 색인을 따라 걷는 값은 「타입의 줄 수 x 쪽 크기 / 맞는 줄 수」 에 비례한다 —
#: 200만 건 타입에서 둘이 만나는 자리가 만 언저리다.
GATHER_BELOW = 10_000


def page_rows(
    db: Session,
    stmt: Select[Any],
    view: dict[str, Any],
    *,
    total: int,
    limit: int,
    offset: int,
    hidden: frozenset[str] = frozenset(),
) -> list[ObjectInstance]:
    """목록 한 쪽 — **방금 센 수를 보고 길을 고른다.** `hidden` 은 보는 사람에게 가려진
    칸(정렬에서 뺀다, ADR 0112).

    「이름순 50개」 를 뽑을 때 플래너는 이름 색인을 따라 걸으며 조건을 한 줄씩 대 보는 길을
    즐겨 고른다 — 맞는 줄이 많으면 50줄을 금방 채워 빠르다. 그런데 맞는 줄이 적거나 없으면
    타입을 끝까지 걷는다: 기록 200만 건에서 「모델의 과제 비어 있음」(0건) 53초, 「서비스일 <
    2019-01-08」(0건) 10.6초 — 같은 조건을 세는 데는 2초 · 4초였다(실측). 플래너는 맞는 줄 수를
    어림으로만 알지만 우리는 방금 셌다.

    - 쪽이 끝 너머면(0건 포함) 묻지 않는다.
    - `GATHER_BELOW` 이하면 맞는 줄의 id 를 먼저 다 모으고(`MATERIALIZED` — 세기와 같은 계획을
      탄다) 그것만 정렬한다.
    - 그 위면 정렬 색인을 따라 걷는다(맞는 줄이 촘촘해 금방 찬다).
    """
    if total <= offset:
        return []
    if total <= GATHER_BELOW:
        hit = stmt.with_only_columns(ObjectInstance.id).cte("hit").prefix_with("MATERIALIZED")
        stmt = select(ObjectInstance).join(hit, hit.c.id == ObjectInstance.id)
    return list(db.scalars(apply_sort(stmt, view, hidden).limit(limit).offset(offset)))


def cursor_rows(
    db: Session,
    stmt: Select[Any],
    *,
    total: int,
    after: uuid.UUID | None,
    limit: int,
) -> list[ObjectInstance]:
    """커서 쪽(ADR 0079) — `after` 다음 id 부터 id 차례로 `limit + 1` 줄(하나 더 읽어 다음 쪽이
    있는지 안다).

    길은 `page_rows` 와 같은 생각이다: 맞는 줄이 적으면(`GATHER_BELOW` 이하) 그 id 를 먼저 다
    모으고 그 안에서 고른다 — 기본 키 색인을 따라 걸으며 조건을 대 보면 드문 조건에서 표 끝까지
    걷는다. 많으면 기본 키 색인을 `after` 자리부터 걷는다(쪽마다 비용이 같다)."""
    if total <= 0:
        return []
    if total <= GATHER_BELOW:
        hit = stmt.with_only_columns(ObjectInstance.id).cte("hit").prefix_with("MATERIALIZED")
        stmt = select(ObjectInstance).join(hit, hit.c.id == ObjectInstance.id)
    if after is not None:
        stmt = stmt.where(ObjectInstance.id > after)
    return list(db.scalars(stmt.order_by(ObjectInstance.id.asc()).limit(limit + 1)))


def count_of(db: Session, stmt: Select[Any]) -> int:
    """**total 을 함께 준다.** 없으면 화면이 「다음 쪽이 있는지」 를 알려고 한 건
    더 요청하는 편법을 쓰고, 그 편법은 화면마다 달라진다."""
    return int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)


def workspace_reference(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceReference]:
    """부서 삭제 확인에 뜨는 줄.

    **안 걸면 부서를 지울 때 이 표가 목록에 안 나타나고**, 사람은 아무것도 안
    걸린 줄 안다. FK 가 RESTRICT 라 그때 서버가 500 을 낸다 — 화면은 지울 수
    있다고 말해 놓고서.

    지운 객체(`deleted_at`)도 센다. **행이 남아 있으면 FK 는 그대로 붙든다** —
    사람 눈에 안 보이는 것과 DB 가 놓아 주는 것은 다른 일이다.
    """
    count = (
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.owner_workspace_id == workspace_id)
        )
        or 0
    )
    # 온톨로지가 이 부서를 **가리키는** 것 — 관계 선(`object_links`)과 참조 칸. FK 가
    # 없어 DB 는 안 막지만, 지우면 「담당 부서」 가 빈 칸이 되고 그 이유는 안 뜬다.
    linked = (
        db.scalar(
            select(func.count())
            .select_from(ObjectLink)
            .where((ObjectLink.src_id == workspace_id) | (ObjectLink.dst_id == workspace_id))
        )
        or 0
    )
    referring = (
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(
                ObjectInstance.deleted_at.is_(None),
                ObjectInstance.properties.cast(Text).contains(str(workspace_id)),
            )
        )
        or 0
    )
    # 부서와 함께 쓰는 저장된 뷰 — 외래키가 CASCADE 라 DB 는 막지 않고 부서와 함께 지운다.
    # 안 세면 확인 창이 「지워도 잃는 자료가 없습니다」 라고 말하고 그 뷰가 말없이 사라진다
    # (2026-12-19 점검). 막는다 — 자료 이동으로 넘기거나 정리한 뒤에 지운다.
    views = (
        db.scalar(
            select(func.count())
            .select_from(SavedView)
            .where(SavedView.workspace_id == workspace_id)
        )
        or 0
    )
    return [
        extensions.WorkspaceReference(
            table="objects", label="객체", count=count, blocks_delete=True
        ),
        # 관계 선과 참조 칸은 자료 이동이 옮기지 않는다(`workspace_content` — 값이라 고쳐야
        # 한다) — 삭제 창이 「자료 이동으로 넘기면 빠진다」 고 하지 않게 길을 적는다.
        extensions.WorkspaceReference(
            table="object_links",
            label="이 부서와 이은 객체(관계)",
            count=int(linked),
            blocks_delete=True,
            how="객체 화면에서 이 부서와의 관계를 해제하거나 다른 부서로 연결합니다.",
        ),
        extensions.WorkspaceReference(
            table="objects.properties",
            label="이 부서를 가리키는 객체(속성)",
            count=int(referring),
            blocks_delete=True,
            how="객체 화면에서 이 부서를 가리키는 값을 다른 부서로 수정합니다.",
        ),
        extensions.WorkspaceReference(
            table="saved_views", label="저장된 뷰", count=int(views), blocks_delete=True
        ),
    ]


#: 통폐합을 거절할 때 이름을 몇 개까지 적나 — 나머지는 수로.
CLASH_SHOWN = 5


def _scope_clashes(db: Session, source: uuid.UUID, target: uuid.UUID) -> list[str]:
    """두 부서를 합치면 **부서 안에서 하나여야 할 것**이 겹치는 자리 — 유일 범위가 부서인
    타입(`key_scope="workspace"`)의 식별자와 유일 속성. 살아 있는 것끼리만 본다(지운 것은
    `require_key_free` 도 안 센다)."""
    scoped = {
        row.id: row.label
        for row in db.scalars(select(ObjectType).where(ObjectType.key_scope == "workspace"))
    }
    if not scoped:
        return []
    mine = aliased(ObjectInstance, name="moving")
    theirs = aliased(ObjectInstance, name="staying")
    paired = (
        theirs.type_id == mine.type_id,
        theirs.owner_workspace_id == target,
        theirs.deleted_at.is_(None),
    )
    alive = (
        mine.type_id.in_(list(scoped)),
        mine.owner_workspace_id == source,
        mine.deleted_at.is_(None),
    )
    found: list[str] = []
    for type_id, key in db.execute(
        select(mine.type_id, mine.key)
        .join(theirs, and_(theirs.key == mine.key, *paired))
        .where(*alive, mine.key.is_not(None))
        .limit(CLASH_SHOWN + 1)
    ):
        found.append(f"{scoped[type_id]} 식별자 「{key}」")
    for definition in db.scalars(
        select(PropertyDef).where(
            PropertyDef.owner_kind == "type",
            PropertyDef.owner_id.in_(list(scoped)),
            PropertyDef.unique.is_(True),
        )
    ):
        held = mine.properties[definition.key].astext
        for (value,) in db.execute(
            select(held)
            .join(theirs, and_(theirs.properties[definition.key].astext == held, *paired))
            .where(*alive, mine.type_id == definition.owner_id, held.not_in(("", "[]")))
            .limit(CLASH_SHOWN + 1)
        ):
            found.append(f"{scoped[definition.owner_id]} {definition.label} 「{value}」")
    return found


#: 통폐합이 객체를 옮기는 덩어리 — 덩어리마다 기록 · 옮기기 · 진행률. 한 덩어리가 몇 초 안에
#: 끝나야 취소가 그만큼 빨리 닿는다(20만 개면 40덩어리, 2026-10-10).
MOVE_CHUNK = 5_000
_UUIDS = ARRAY(PgUUID(as_uuid=True))


def _reassign_blockers(db: Session, source: uuid.UUID, target: uuid.UUID) -> list[str]:
    """통폐합의 계획이 미리 보이는 「막히는 것」 — 옮기는 순간(`_move_objects`)과 같은
    검사다."""
    clashes = _scope_clashes(db, source, target)
    if not clashes:
        return []
    shown = ", ".join(clashes[:CLASH_SHOWN])
    more = " 외 더 있음" if len(clashes) > CLASH_SHOWN else ""
    return [
        f"옮겨 갈 부서에 같은 것이 이미 있어 객체를 옮기지 않습니다: {shown}{more}. "
        "부서 안에서 하나여야 하는 값이라 — 먼저 병합하거나 값을 변경하세요."
    ]


def _move_objects(
    db: Session,
    source: uuid.UUID,
    target: uuid.UUID,
    actor: User | None = None,
    progress: extensions.MoveProgress | None = None,
) -> int:
    """소유 부서를 바꾼다. **지운 객체도 함께 옮긴다** — 행이 남아 있으면 FK 는
    그대로 붙들고, 그러면 원본 부서를 끝내 지울 수 없다.

    **부서 안에서 하나여야 할 것이 겹치면 통째로 거절한다**(`_scope_clashes`) — 원 SQL 로 한
    번에 옮기므로 줄마다 볼 자리가 없다. 안 보면 두 부서에서 각자 하나이던 「A-1」 이 한
    부서에 둘이 되고, 그때부터 그 식별자로는 어느 것인지 정해지지 않는다(2026-10-08).
    통폐합은 한 트랜잭션이라 여기서 멈추면 아무것도 안 옮겨진다. 계획도 같은 검사를 미리
    보인다(`_reassign_blockers`).

    **옮긴 객체마다 기록 한 줄을 남긴다**(소유 부서 전 → 후). 예전에는 통폐합 기록 한 줄
    (`workspace.reassigned`)뿐이라 객체의 이력에 부서가 바뀐 일이 안 보였고, 코어 API 가 옮겨
    간 객체를 받는 쪽에 「더 이상 안 보임」 으로 알리지 못했다 — 그 판정은 객체마다의 소유 부서
    기록을 본다(`coreapi/services._moved_away`). 원본 부서만 보던 토큰의 수신 측은 옮겨 간
    객체를 영영 살아 있는 것으로 들었다(2026-10-08).

    ⚠️ **규모** — 통폐합 한 번이 객체 수십만 개를 옮길 수 있다. 줄마다 `audit.record` 를
       부르면 객체를 하나씩 파이썬으로 읽고 바깥 알림(웹훅 · 지켜보기) 이벤트가 커밋까지 쌓인다
       (종류 변경에서 200만 건이 4.6GB 였다). 그래서 **DB 안의 한 문장**(`INSERT … SELECT`,
       `audit.record_select`)으로 남기고, 바깥에는 통폐합 한 줄만 알린다(`reassign`). 실측
       (200만 건 규모 DB 에서 한 부서의 객체 20만을, 롤백하는 트랜잭션으로 — 2026-10-08):
       기록 남기기 10초, 그 객체를 옮기는 갱신 자체가 77초 — 통폐합이 13% 늘 뿐이다(파이썬으로
       줄을 모았으면 그 목록만 수백 MB 다). 이 기록은 **옮기기 전에** 남긴다.

    **덩어리로 나눠 옮긴다**(`MOVE_CHUNK`, 2026-10-10) — 통폐합이 작업이 되면서 진행률과
    취소가 덩어리 사이에 선다(`progress` 가 취소 · 빼앗김을 던진다). 나눠도 **한 트랜잭션**이다
    — 덩어리마다 커밋하면 실패 · 취소한 통폐합이 반쯤 옮겨진 부서를 남긴다. 옮길 id 는 처음에
    한 번 읽고(20만 개면 수 MB), 끝에 그 사이 원본 부서로 들어온 것을 한 번 더 쓸어 담는다.
    """
    blockers = _reassign_blockers(db, source, target)
    if blockers:
        raise Conflict(code("OBJECTS", 8), blockers[0])
    # `dict(결과)` 로 담지 않는다 — 결과에 `keys()` 가 있어 dict 가 그것을 사전으로 읽는다.
    names = {
        one: name
        for one, name in db.execute(
            select(Workspace.id, Workspace.name).where(Workspace.id.in_((source, target)))
        )
    }
    reason = f"부서 통폐합 — {names.get(source, '?')} → {names.get(target, '?')}"
    # **놓인 차례(`ctid`)로** 읽는다 — 덩어리가 이웃한 페이지끼리 모여 기본 키로 찾아가는
    # 읽기가 앞으로만 간다. id 차례(무작위 uuid)로 나눴을 때는 덩어리마다 표 전체를 뛰어다녀 한
    # 문장(73초)보다 45% 느렸고, 놓인 차례면 오히려 빠르다(68초 — 200만 건 규모 DB 의 한 부서
    # 20만 건, 롤백, 2026-10-10).
    ids = list(
        db.scalars(
            select(ObjectInstance.id)
            .where(ObjectInstance.owner_workspace_id == source)
            .order_by(literal_column("ctid"))
        )
    )
    total = len(ids)
    moved = 0
    if progress is not None:
        progress(0, total)
    for start in range(0, total, MOVE_CHUNK):
        chunk = ids[start : start + MOVE_CHUNK]
        # id 목록은 **배열 하나**로 넘긴다(`= ANY(:ids)`) — `IN (…)` 은 id 마다 자리표를 하나씩
        # 만들어 문장마다 5,000개를 풀고 엮는다(같은 조건에서 98초 → 108초).
        among = ObjectInstance.id == any_(bindparam("ids", chunk, type_=_UUIDS))
        moved += _move_object_rows(db, source, target, actor, reason, among)
        if progress is not None:
            progress(moved, total)
    # 덩어리를 세는 사이 원본 부서로 새로 들어온 것 — 보통은 0줄(색인으로 한 번 본다).
    moved += _move_object_rows(db, source, target, actor, reason, None)
    return moved


def _move_object_rows(
    db: Session,
    source: uuid.UUID,
    target: uuid.UUID,
    actor: User | None,
    reason: str,
    among: Any,
) -> int:
    """원본 부서의 객체(`among` 이 있으면 그중)를 옮긴다 — 기록 먼저(옮긴 뒤에는 어느 객체가
    원본 부서에 있었는지 고를 길이 없다), 그다음 갱신."""
    where = [ObjectInstance.owner_workspace_id == source]
    if among is not None:
        where.append(among)
    audit.record_select(
        db,
        action="object.update",
        actor=actor,
        target_table="objects",
        rows=select(
            ObjectInstance.id,
            func.concat(ObjectType.slug, ":", ObjectInstance.label),
            literal(target, PgUUID(as_uuid=True)),
            literal(
                {"owner_workspace_id": {"before": str(source), "after": str(target)}}, JSONB
            ),
        )
        .join(ObjectType, ObjectType.id == ObjectInstance.type_id)
        .where(*where),
        reason=reason,
    )
    # 세션의 객체를 맞추지 않는다 — 통폐합의 세션은 객체를 들고 있지 않고, 맞추려면(`fetch`)
    # 옮긴 id 를 전부 돌려받는다.
    done = db.execute(
        update(ObjectInstance)
        .where(*where)
        .values(owner_workspace_id=target)
        .execution_options(synchronize_session=False)
    )
    return extensions.rows_changed(done)


def _move_saved_views(db: Session, source: uuid.UUID, target: uuid.UUID) -> int:
    done = db.execute(
        update(SavedView).where(SavedView.workspace_id == source).values(workspace_id=target)
    )
    return extensions.rows_changed(done)


def workspace_content(
    db: Session, workspace_id: uuid.UUID
) -> list[extensions.WorkspaceContent]:
    """부서 통폐합 때 **옮길 수 있는 것.** 참조(`workspace_reference`)와 다르다 —
    저기는 「가리키는 것」 이고 여기는 「가진 것」 이다.

    관계 선과 속성 참조는 여기 없다. 그것들은 이 부서를 **값으로** 가리키는 것이라,
    옮기는 것이 아니라 고쳐야 한다 — 자동으로 바꾸면 「담당 부서」 가 사람 모르게
    바뀐다.
    """
    objects = (
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.owner_workspace_id == workspace_id)
        )
        or 0
    )
    views = (
        db.scalar(
            select(func.count())
            .select_from(SavedView)
            .where(SavedView.workspace_id == workspace_id)
        )
        or 0
    )
    return [
        extensions.WorkspaceContent(
            kind="objects",
            label="객체",
            count=int(objects),
            move=_move_objects,
            move_by=_move_objects,
            move_steps=_move_objects,
            check=_reassign_blockers,
        ),
        extensions.WorkspaceContent(
            kind="saved_views", label="저장된 뷰", count=int(views), move=_move_saved_views
        ),
    ]


def apply_year(db: Session, stmt: Select[Any], scope: Scope, year: int) -> Select[Any]:
    """축의 **시간 정책**대로 연도를 거른다.

        evergreen  필터를 무시한다 (기본값)
        lifecycle  valid_from_year ~ valid_to_year 에 그 해가 들면. NULL 끝 = 열림
        yearly     object_years 에 그 해가 배정돼 있으면 (불연속 가능)
        derived    도메인이 답한다 — 등록이 없으면 무시한다

    **`derived` 에서 등록이 없을 때 빈 목록을 주지 않는 이유**: 빈 목록은
    「데이터가 없다」 로 읽히고, 그러면 사람은 없는 것을 새로 만든다. 필터가
    작동하지 않는 것과 데이터가 없는 것은 다른 일이다.

    **인터페이스 목록은 구현 타입마다 정책이 다를 수 있다** — 정책별로 그 타입들의 조건을 세워
    OR 로 묶는다(상시 타입은 거르지 않고 그대로 든다). 하나로 몰면 상시 타입이 통째로 빠지거나,
    기간 타입이 거르지 않은 채 섞인다.
    """
    by_kind: dict[str, list[uuid.UUID]] = {}
    for one in scope.types:
        by_kind.setdefault(one.temporal_kind, []).append(one.id)
    if len(by_kind) <= 1:
        kind = next(iter(by_kind), "evergreen")
        clause = _year_clause(db, stmt, kind, year)
        return stmt if clause is None else stmt.where(clause)
    parts = []
    for kind, ids in by_kind.items():
        mine = ObjectInstance.type_id.in_(ids)
        clause = _year_clause(db, stmt.where(mine), kind, year)
        parts.append(mine if clause is None else and_(mine, clause))
    return stmt.where(or_(*parts))


def _year_clause(db: Session, stmt: Select[Any], kind: str, year: int) -> Any:
    """그 정책의 연도 조건 — 거르지 않으면 None."""
    if kind == "lifecycle":
        return and_(
            or_(
                ObjectInstance.valid_from_year.is_(None),
                ObjectInstance.valid_from_year <= year,
            ),
            or_(
                ObjectInstance.valid_to_year.is_(None),
                ObjectInstance.valid_to_year >= year,
            ),
        )

    if kind == "yearly":
        assigned = select(ObjectYear.object_id).where(ObjectYear.year == year)
        return ObjectInstance.id.in_(assigned)

    if kind == "derived":
        # 도메인이 등록한 것이 없으면 **거르지 않는다.**
        if not extensions.has_temporal_source():
            return None
        candidates = list(db.scalars(stmt.with_only_columns(ObjectInstance.id)))
        years = extensions.temporal_years(db, candidates)
        wanted = [one for one in candidates if year in years.get(one, set())]
        return ObjectInstance.id.in_(wanted)

    # evergreen — 연도 무관.
    return None
