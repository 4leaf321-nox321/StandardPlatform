"""표에서 타입을 추론한다 — **CSV·JSON 하나로 타입과 데이터가 함께 생긴다.**

일괄 입력은 타입이 먼저 있어야 한다. 그래서 「이 표를 그냥 넣어 줘」 는 정의를 손으로
먼저 만들어야 했다. 여기서는 열을 보고 정의를 **제안**한다 — 숫자·날짜·참/거짓·고를 값·주소·
글자. 사람이 계획에서 종류를 고치고 나서 적용한다.

**보수적으로 맞힌다.** 애매하면 글자다. 틀린 추론은 조용히 데이터를 망친다 — 「고를 값」 으로
잘못 잡힌 열은 새 값이 올 때마다 거절되고, 「숫자」 로 잘못 잡힌 열은 문자를 잃는다. 글자로
두면 나중에 언제든 좁힐 수 있지만, 그 반대는 코드표 승격 같은 절차가 필요하다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.modules.objects.bulk import MULTI_SEP, NULL_MARK
from app.modules.ontology.conversion import PLAUSIBLE_YEARS, date_notation
from app.modules.ontology.services import KEY_RE

#: 열의 역할 — 고정 칸이거나 속성이거나 무시.
ROLES = ("label", "key", "description", "aliases", "property", "ignore")

#: 이 이름의 열은 고정 칸으로 본다(대소문자 무시).
FIXED_HEADERS = {
    "label": "label",
    "name": "label",
    "이름": "label",
    "명칭": "label",
    "title": "label",
    "key": "key",
    "id": "key",
    "code": "key",
    "식별자": "key",
    "코드": "key",
    "description": "description",
    "설명": "description",
    "비고": "description",
    "aliases": "aliases",
    "alias": "aliases",
    "별칭": "aliases",
}

#: 고를 값으로 보는 조건 — 행이 이만큼은 있고, 서로 다른 값이 이 수 이하이며, 행 수의
#: 이 비율 이하.
ENUM_MIN_ROWS = 20
ENUM_MAX_OPTIONS = 12
ENUM_MAX_RATIO = 0.3
LONG_TEXT = 200
SAMPLES = 5

#: 식별자 열의 이름 단서(ADR 0116) — 영문은 낱말(`PART_NO` 의 `no`)로, 한글은 글자 조각으로
#: 본다.
#: `id` · `code` 처럼 머리글이 **통째로** 그 말이면 이미 `FIXED_HEADERS` 가 식별자로 잡는다.
KEY_WORDS = {"no", "code", "cd", "id", "key", "number", "num", "serial", "sn"}
KEY_PIECES = ("번호", "코드", "품번", "사번", "식별", "일련")
#: 식별자를 견본으로 제안하려면 이만큼은 행이 있어야 한다 — 두 줄이면 모든 열이 「모두
#: 다름」 이다.
KEY_MIN_ROWS = 3

# **짐작하는 어휘는 좁다** — 변환(`conversion.TRUE_WORDS`)은 1 · 0 · o · x 도 참/거짓으로
# 읽지만, 열을 보고 종류를 짐작할 때 그것까지 넣으면 0/1 로 채운 숫자 열이 예/아니오로 잡힌다.
_TRUE = {"true", "yes", "y", "예", "참"}
_FALSE = {"false", "no", "n", "아니오", "거짓"}
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")


@dataclass
class RefCandidate:
    """열의 값이 이 타입(또는 인터페이스)의 객체로 얼마나 풀리나 — `ontology.linking` 이 센다.

    수는 **값 단위**다(여러 값 칸이면 `;` 로 나눈 항목 하나하나). 판정은 일괄 입력의 이름
    풀이 그대로라, 여기서 「하나로」 인 값은 넣을 때도 풀린다(ADR 0009)."""

    target_slug: str
    target_label: str
    target_kind: str
    """`type` · `interface`(구현 타입 전부에서 찾는다)."""
    checked: int
    """본 값의 수 — 많이 나온 값부터 `linking.DISTINCT_CAP` 종까지."""
    one: int
    """하나로 풀린 값."""
    many: int
    """여럿에 맞은 값 — 같은 이름이 여럿이거나, 구현 타입 여럿에 같은 식별자."""
    none: int
    """못 찾은 값."""
    one_values: int
    """하나로 풀린 **서로 다른** 값의 수."""
    many_samples: list[str] = field(default_factory=list)
    none_samples: list[str] = field(default_factory=list)
    short: bool = False
    """맞은 값이 전부 짧은 숫자다 — 우연히 맞았을 수 있다(그래서 제안하지 않는다)."""


@dataclass
class ColumnGuess:
    header: str
    role: str
    key: str
    label: str
    data_type: str
    multi: bool = False
    enum_options: list[str] = field(default_factory=list)
    decimals: int | None = None
    filled: int = 0
    distinct: int = 0
    samples: list[str] = field(default_factory=list)
    note: str = ""
    """왜 이렇게 맞혔나 — 사람이 계획에서 읽고 고칠 근거."""
    ref_type_slug: str | None = None
    """종류가 참조면 가리키는 타입 · 인터페이스."""
    ref_candidates: list[RefCandidate] = field(default_factory=list)
    """이 열이 가리킬 법한 있는 타입들 — 하나로 풀리는 값이 많은 것부터."""
    ref_note: str = ""
    """후보를 왜 제안하지 않았나 · 무엇을 안 보았나."""


@dataclass
class Inferred:
    rows: int
    columns: list[ColumnGuess]
    suggested_key_policy: str = ""
    """식별자 열이 견본에서 빈 칸 없이 모두 다르면 `required` — 화면 · AI 가 기본값으로 쓴다.
    비면 제안하지 않는다(사람이 고른다)."""


def _texts(rows: list[dict[str, Any]], header: str) -> list[str]:
    out: list[str] = []
    for row in rows:
        raw = row.get(header)
        if raw is None:
            continue
        text = str(raw).strip()
        if text == "" or text == NULL_MARK:
            continue
        out.append(text)
    return out


def key_hinted(header: str) -> bool:
    """머리글이 식별자 같은가 — `PART_NO` · `사번` · `모델코드` · `Serial No.`."""
    lowered = header.strip().lower()
    if any(piece in lowered for piece in KEY_PIECES):
        return True
    return any(word in KEY_WORDS for word in re.split(r"[^a-z0-9]+", lowered) if word)


def _suggest_key(
    out: list[ColumnGuess], rows: int, label_taken: bool, forced: dict[str, str]
) -> None:
    """식별자 열이 없으면 **빈 칸 없이 값이 모두 다르고 이름에 단서가 있는 열**을 제안한다.

    머리글이 정확히 key · id · 코드일 때만 식별자로 잡아, 「품번 · 사번」 이 속성으로 들어갔다
    — 식별자 없는 타입은 다시 넣을 때 같은 것이 둘이 된다. 견본의 유일함은 확신이 아니다:
    까닭에 「견본 N행에서」 를 적고, 전체는 넣을 때(일괄 입력이) 다시 본다. 후보가 둘 이상이면
    고르지 않고 까닭에만 적는다. 이름 열이 따로 없으면 제안하지 않는다(그 열이 이름이 된다).
    """
    if rows < KEY_MIN_ROWS or any(one.role == "key" for one in out):
        return
    # 사람이 역할을 정한 열은 건드리지 않는다.
    candidates = [
        one
        for one in out
        if one.role == "property"
        and one.data_type in ("text", "number")
        and not one.decimals
        and not one.multi
        and one.filled == rows
        and one.distinct == rows
        and key_hinted(one.header)
        and one.header not in forced
    ]
    if len(candidates) > 1:
        for one in candidates:
            one.note = (
                f"식별자 후보 — 견본 {rows}행에서 빈 칸 없이 모두 다릅니다. 후보가 "
                f"{len(candidates)}개라 고르지 않았습니다(역할을 「식별자」 로 바꿀 수 "
                "있습니다)"
            )
        return
    if not candidates:
        return
    chosen = candidates[0]
    others = [
        one
        for one in out
        if one is not chosen
        and one.role == "property"
        and one.data_type == "text"
        and one.filled == rows
    ]
    if not label_taken and not others:
        return
    chosen.role = "key"
    chosen.key = ""
    chosen.note = (
        f"견본 {rows}행에서 빈 칸 없이 모두 다르고 이름이 식별자 같아 식별자로 둡니다 — "
        "전체는 넣을 때 다시 봅니다. 식별자가 아니면 역할을 속성으로 바꾸세요"
    )


def _is_number(text: str) -> bool:
    return bool(_NUMBER_RE.match(text.replace(",", "")))


def _notation(text: str) -> str | None:
    """날짜면 표기 이름 — 값 변환과 같은 모양(2024.3.5 · 20240305 · 2024년 3월 5일 · 연월)을
    알아본다. 변환이 받는 값을 추론이 글자로 두면 사람이 다시 종류를 바꿔야 한다."""
    found = date_notation(text)
    return found[1] if found else None


def _is_plausible_compact(text: str) -> bool:
    """8자리가 그럴듯한 날짜인가 — 해가 1900~2099 이고 있는 날."""
    found = date_notation(text)
    return bool(found and found[1] == "YYYYMMDD" and int(found[0][:4]) in PLAUSIBLE_YEARS)


def _is_datetime(text: str) -> bool:
    try:
        datetime.fromisoformat(text)
        return True
    except ValueError:
        return False


def slug_of(header: str, taken: set[str], fallback_index: int) -> str:
    """헤더를 속성 키로 — 소문자 영숫자·밑줄. 한글 헤더는 규칙에 안 맞으니 `col_N`.
    사람이 계획에서 바꾼다(라벨은 원래 헤더 그대로 남으니 뜻은 안 잃는다)."""
    # 한글이 섞인 헤더(「무게(kg)」)에서 영문 조각만 남기면 「kg」 처럼 뜻이 다른 키가 된다 —
    # 그때는 번호로 두고 사람이 정한다.
    ascii_only = not re.search(r"[^\x00-\x7f]", header)
    base = re.sub(r"[^a-z0-9_]+", "_", header.strip().lower()).strip("_") if ascii_only else ""
    if not base or not base[0].isalpha():
        base = f"col_{fallback_index}"
    base = base[:48]
    candidate = base
    n = 2
    while candidate in taken or not KEY_RE.match(candidate):
        candidate = f"{base[:44]}_{n}"
        n += 1
    taken.add(candidate)
    return candidate


def guess_type(values: list[str], total_rows: int) -> tuple[str, dict[str, Any], str]:
    """(종류, 덧붙일 것, 이유). 값이 하나도 없으면 글자."""
    if not values:
        return "text", {}, "값이 없어 글자로 둡니다"
    lowered = [one.lower() for one in values]
    if all(one in _TRUE | _FALSE for one in lowered):
        return "bool", {}, "예/아니오·true/false 만 있습니다"
    # 8자리가 모두 그럴듯한 날짜면 숫자보다 날짜를 먼저 — 「20240305」 를 숫자로 정의하면
    # 지표의 기간 축 · 날짜 조건이 안 된다. 품번 · 코드일 수 있어 까닭에 되돌리는 길을 적는다.
    if all(_is_plausible_compact(one) for one in values):
        return (
            "date",
            {},
            "전부 8자리 날짜(YYYYMMDD)로 읽힙니다 — 날짜로 저장합니다. "
            "숫자 · 코드면 종류를 숫자 · 글자로 바꾸세요",
        )
    if all(_is_number(one) for one in values):
        decimals = max(
            (len(one.replace(",", "").split(".")[1]) if "." in one else 0) for one in values
        )
        return "number", ({"decimals": decimals} if decimals else {}), "전부 숫자입니다"
    notations = [_notation(one) for one in values]
    if all(notations):
        names = " · ".join(sorted({one for one in notations if one}))
        month = " 연월은 그 달 1일로 저장합니다." if "(연월)" in names else ""
        return "date", {}, f"전부 날짜입니다({names}) — ISO 날짜로 저장합니다.{month}"
    if all(_is_datetime(one) for one in values):
        return "datetime", {}, "전부 날짜·시각입니다"
    if all(_URL_RE.match(one) for one in values):
        return "url", {}, "전부 http(s) 주소입니다"
    distinct = sorted(set(values))
    if (
        total_rows >= ENUM_MIN_ROWS
        and len(distinct) <= ENUM_MAX_OPTIONS
        and len(distinct) / max(1, len(values)) <= ENUM_MAX_RATIO
    ):
        return (
            "enum",
            {"enum_options": distinct},
            f"서로 다른 값이 {len(distinct)}개뿐입니다 — 고를 값으로 둡니다. "
            "새 값이 올 수 있으면 글자로 바꾸세요",
        )
    if any(len(one) > LONG_TEXT for one in values):
        return "text_long", {}, f"{LONG_TEXT}자를 넘는 값이 있습니다"
    return "text", {}, ""


def infer(
    rows: list[dict[str, Any]],
    *,
    roles: dict[str, str] | None = None,
) -> Inferred:
    """열마다 역할과 종류를 제안한다. `roles` 로 사람이 정한 역할이 있으면 그것을 따른다."""
    headers: list[str] = []
    for row in rows:
        for name in row:
            if name and name not in headers:
                headers.append(name)
    forced = roles or {}
    taken: set[str] = set()
    out: list[ColumnGuess] = []
    label_taken = any(role == "label" for role in forced.values())
    for index, header in enumerate(headers, start=1):
        values = _texts(rows, header)
        role = forced.get(header) or FIXED_HEADERS.get(header.strip().lower(), "property")
        if role == "label" and label_taken and forced.get(header) != "label":
            role = "property"
        if role == "label":
            label_taken = True
        guess = ColumnGuess(
            header=header,
            role=role,
            key="",
            # 속성 이름 칸은 64자다 — 긴 머리글을 그대로 두면 미리 보기를 지나 적용에서
            # `varchar(64)` 로 500 이 났다(2026-10-08). 원래 머리글은 `header` 에 남는다.
            label=header.strip()[:64],
            data_type="text",
            filled=len(values),
            distinct=len(set(values)),
            samples=list(dict.fromkeys(values))[:SAMPLES],
        )
        if role == "property":
            # 여러 값(`;`)이 흔하면 다중 칸 — 항목 하나하나로 종류를 맞힌다.
            multi = sum(MULTI_SEP in one for one in values) >= max(2, len(values) // 5)
            items = (
                [
                    part.strip()
                    for one in values
                    for part in one.split(MULTI_SEP)
                    if part.strip()
                ]
                if multi
                else values
            )
            kind, extra, note = guess_type(items, len(rows))
            guess.key = slug_of(header, taken, index)
            guess.data_type = kind
            guess.multi = multi
            guess.enum_options = list(extra.get("enum_options", []))
            guess.decimals = extra.get("decimals")
            guess.note = note
        out.append(guess)
    _suggest_key(out, len(rows), label_taken, forced)
    if not label_taken:
        # 이름 열이 없으면 첫 글자 열을 이름으로 — 이름 없는 객체는 만들 수 없다. 식별자
        # 같은 열(품번 · 사번)은 뒤로 미룬다 — 「품번, 품명」 표에서 품번이 이름이 되면 화면 ·
        # 찾기가 코드로 찬다.
        texts = [
            guess
            for guess in out
            if guess.role == "property"
            and guess.data_type == "text"
            and guess.filled == len(rows)
        ]
        texts.sort(key=lambda guess: key_hinted(guess.header))
        if texts:
            texts[0].role = "label"
            texts[0].note = "이름 열이 없어 이 열을 이름으로 둡니다"
    keys = [one for one in out if one.role == "key"]
    clean = len(keys) == 1 and keys[0].filled == len(rows) == keys[0].distinct
    return Inferred(
        rows=len(rows),
        columns=out,
        suggested_key_policy="required" if clean and len(rows) >= KEY_MIN_ROWS else "",
    )


def schema_of(
    inferred: Inferred,
    *,
    slug: str,
    label: str,
    nav_group_slug: str | None,
    key_policy: str,
    usage: str = "log",
) -> dict[str, Any]:
    """추론을 `importer` 가 받는 스키마로. 표에서 만든 타입은 **기본이 기록**이다(ADR 0011) —
    표는 대개 무엇을 가리키는 쪽이다."""
    properties: list[dict[str, Any]] = []
    for column in inferred.columns:
        if column.role != "property":
            continue
        one: dict[str, Any] = {
            "key": column.key,
            "label": column.label,
            "data_type": column.data_type,
            "multi": column.multi,
        }
        if column.data_type == "enum":
            one["enum_options"] = column.enum_options
        if column.decimals:
            one["decimals"] = column.decimals
        if column.data_type == "object_ref":
            one["ref_type_slug"] = column.ref_type_slug
        properties.append(one)
    body: dict[str, Any] = {
        "slug": slug,
        "label": label,
        "key_policy": key_policy,
        "usage": usage,
        "properties": properties,
    }
    if nav_group_slug:
        body["nav_group_slug"] = nav_group_slug
    return {"types": [body]}


def rows_of(inferred: Inferred, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """파일의 행을 **일괄 입력의 행**으로 — 헤더를 역할·키로 바꾼다."""
    out: list[dict[str, Any]] = []
    for row in rows:
        record: dict[str, Any] = {}
        for column in inferred.columns:
            if column.role == "ignore":
                continue
            raw = row.get(column.header)
            if raw is None:
                continue
            text = str(raw).strip() if not isinstance(raw, list | dict) else raw
            if text == "":
                continue
            if column.role == "property":
                value: Any = text
                if column.data_type == "bool" and isinstance(text, str):
                    value = text.lower() in _TRUE
                elif column.data_type == "number" and isinstance(text, str):
                    value = (
                        float(text.replace(",", ""))
                        if "." in text
                        else int(text.replace(",", ""))
                    )
                    if column.multi:
                        value = text
                record[column.key] = value
            else:
                record[column.role] = text
        out.append(record)
    return out
