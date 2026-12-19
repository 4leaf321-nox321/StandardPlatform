#!/usr/bin/env python3
"""원천 표 조사 — AI 가 표를 「읽어서」 답하던 것을 **계산**한다.

    python sp_profile.py <원천.csv|.xlsx> [--out 01-조사] [--values] [--match 열=타입|@파일]
                         [--sheet 시트]

행 단위 · 몇 대 몇 · 같은 식별자인데 갈리는 열 · 값의 형식 · 이름에 박힌 조각 · 고를 값 ·
날짜 · 코어 대조를 한 번에 낸다. AI 는 **계산하지 않고 이 결과를 해석한다** — 수천 행의 통계를
AI 가 읽어서 내면 틀려도 알 길이 없다.

값은 기본으로 **가린 패턴**(영문 A · 숫자 9 · 한글 가)으로만 적는다. `--values` 를 주면 고를 값
후보(종류가 적은 열)와 조각 값이 그대로 나온다 — 정의에 고를 값을 적을 때 쓴다.

`--match 열=<type_slug>` 는 플랫폼(`SP_SERVER` · `SP_TOKEN`)에서 그 타입의 식별자를 받아,
`--match 열=@keys.txt` 는 파일(한 줄에 하나)에서 읽어 **그 열이 코어에 붙을 수 있는지** 센다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations, groupby
from pathlib import Path
from typing import Any

import sp_pipeline as pipeline
import sp_table
import sp_work

FORMAT = "sp-profile/1"
ENUM_LIMIT = 20
"""값 종류가 이 이하면 「고를 값 후보」 로 본다."""
ID_COLUMNS = 12
"""몇 대 몇 · 갈리는 열을 볼 식별자 후보 열의 수 — 쌍마다 한 번씩 훑으므로 막아 둔다."""
TOP = 5
DATE_SHARE = 0.3
SPLIT_SHARE = 0.5
BOUNDARIES = "_-/. "
"""코어 대조에서 「앞부분만 같다」 를 가르는 자리 — 코드가 끊기는 글자."""
SHAPES = 15

Stop = pipeline.Stop


@dataclass
class Column:
    name: str
    values: list[str]
    counts: Counter[str]
    blank: int
    dates: int

    @property
    def filled(self) -> int:
        return len(self.values) - self.blank

    @property
    def distinct(self) -> int:
        return len(self.counts)


def _column(name: str, values: list[str]) -> Column:
    counts = Counter(value for value in values if value)
    return Column(
        name=name,
        values=values,
        counts=counts,
        blank=sum(1 for value in values if not value),
        dates=sum(count for value, count in counts.items() if date_kind(value)[0] == "date"),
    )


def unit_counts(counts: Counter[str]) -> list[list[Any]]:
    """숫자로 읽히는 값에 붙은 단위마다 수 — 같은 단위의 다른 글자(`㎏` · `kg`)는 하나로,
    이름은 많이 쓴 글자로."""
    spelled: dict[str, Counter[str]] = defaultdict(Counter)
    for value, count in counts.items():
        found = sp_table.number_unit(value)
        if found and found[1]:
            spelled[sp_table.unit_name(found[1])][found[1]] += count
    return sorted(
        ([one.most_common(1)[0][0], sum(one.values())] for one in spelled.values()),
        key=lambda pair: -pair[1],
    )


# 플랫폼이 받지 않지만 날짜로 보이는 모양 — 조사가 따로 알린다(옮기기는 「날짜 아님」).
_DAY_FIRST = re.compile(r"^(\d{1,2})([-./])(\d{1,2})\2(\d{4})$")
_SHORT_YEAR = re.compile(r"^(\d{2})([-./])(\d{1,2})\2(\d{1,2})\.?$")


def date_kind(value: str) -> tuple[str, str]:
    """(갈래, 표기) — 갈래는 `date`(날짜, 해가 1900~2099) · `out`(날짜 모양인데 해가 그 밖 —
    8자리 코드일 수 있다) · `unaccepted`(날짜로 보이나 플랫폼이 받지 않는 모양) · ``(아님)."""
    found = sp_table.date_notation(value)
    if found:
        year = int(found[0][:4])
        return ("date" if year in sp_table.PLAUSIBLE_YEARS else "out"), found[1]
    if shape := _DAY_FIRST.match(value):
        first, sep, second = int(shape.group(1)), shape.group(2), int(shape.group(3))
        if 1 <= first <= 31 and 1 <= second <= 31 and min(first, second) <= 12:
            return "unaccepted", f"DD{sep}MM{sep}YYYY 또는 MM{sep}DD{sep}YYYY"
    if shape := _SHORT_YEAR.match(value):
        sep, month, day = shape.group(2), int(shape.group(3)), int(shape.group(4))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return "unaccepted", f"YY{sep}MM{sep}DD"
    return "", ""


def _date_questions(notations: Counter[str], unaccepted: Counter[str]) -> list[str]:
    """사람에게 물을 것 — 계산으로는 정할 수 없는 날짜 표기."""
    ask: list[str] = []
    if notations.get("YYYYMMDD"):
        ask.append(
            f"8자리 숫자(YYYYMMDD) {notations['YYYYMMDD']}행을 날짜로 읽었다"
            " — 숫자 · 코드일 수도 있으니 날짜인지 사람에게 확인한다"
        )
    if notations.get("YYYYMM(연월)"):
        ask.append(
            f"6자리(YYYYMM) {notations['YYYYMM(연월)']}행을 연월(그 달 1일)로 읽었다"
            " — YYMMDD(연월일)일 수도 있으니 사람에게 확인한다"
        )
    for name, count in unaccepted.most_common():
        if name.startswith("DD"):
            ask.append(
                f"{name} {count}행 — 일/월 차례를 모르고 플랫폼이 받지 않는다. 차례를 사람에게"
                " 묻고 원천에서 YYYY-MM-DD 로 고친다(키트는 옮기지 않고 보고서에 남긴다)"
            )
        else:
            ask.append(
                f"{name}(두 자리 해) {count}행 — 플랫폼이 받지 않는다. 몇 년대인지 사람에게"
                " 묻고 원천에서 네 자리 해로 고친다"
            )
    return ask


def _ratio(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def _fanout(a: Column, b: Column) -> dict[str, Any]:
    """a 의 값 하나에 b 의 값이 몇 가지 붙나."""
    groups: dict[str, set[str]] = defaultdict(set)
    for left, right in zip(a.values, b.values, strict=True):
        if left and right:
            groups[left].add(right)
    sizes = [len(one) for one in groups.values()] or [0]
    return {
        "min": min(sizes),
        "max": max(sizes),
        "avg": round(sum(sizes) / len(sizes), 2),
        "over_one": sum(1 for size in sizes if size > 1),
    }


class KeySet:
    """견줄 식별자들 — 코어 타입의 식별자 · 다른 원천의 키 열. 맞추는 차례는 키트의 참조
    대조(`match`)와 같다: 그대로 → 대소문자만 다름 → 앞부분만(줄여 씀) → 뒤에 더 붙음."""

    def __init__(self, origin: str, keys: set[str]) -> None:
        self.origin = origin
        self.exact = set(keys)
        self.upper = {key.upper() for key in keys}
        self.fronts = {
            key[:index].upper()
            for key in keys
            for index, char in enumerate(key)
            if index and char in BOUNDARIES
        }

    def kind(self, value: str) -> str:
        """`exact` · `case` · `shorter` · `longer` · `none`."""
        upper = value.upper()
        if value in self.exact:
            return "exact"
        if upper in self.upper:
            return "case"
        if upper in self.fronts:
            return "shorter"
        if any(
            upper[:index] in self.upper
            for index, char in enumerate(upper)
            if index and char in BOUNDARIES
        ):
            return "longer"
        return "none"

    def tally(self, counts: Counter[str]) -> tuple[Counter[str], Counter[str]]:
        """(갈래마다 행 수, 못 맞춘 값 → 행 수)."""
        tally: Counter[str] = Counter()
        missing: Counter[str] = Counter()
        for value, count in counts.items():
            kind = self.kind(value)
            tally[kind] += count
            if kind == "none":
                missing[value] += count
        return tally, missing


_DIGITS = re.compile(r"^\d+$")
_NUMERIC = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
#: 짝 찾기에서 함께 셀 열의 수 — 쌍마다 행 전체를 한 번씩 훑는다.
PAIR_COLUMNS = 12
#: 찾아 적는 짝의 수.
PAIRS = 10


def columns_of(table: sp_table.Table) -> list[Column]:
    """표의 열들 — 값은 앞뒤 공백을 뗀다. 원천 사이 키(`sp_links`)도 이것을 쓴다."""
    return [
        _column(name, [row[name].strip() for _, row in table.rows])
        for name in table.header
        if name
    ]


def serial(column: Column) -> bool:
    """줄 번호 같은 열 — 빈 칸 없이 행마다 다르고 값이 모두 숫자다. 유일해도 식별자가 아니라
    줄의 차례일 수 있다(BOM 내보내기의 `No`)."""
    return (
        column.blank == 0
        and column.distinct == len(column.values)
        and all(_DIGITS.match(value) for value in column.counts)
    )


def uniqueness(columns: list[Column], total: int) -> dict[str, Any]:
    """행을 유일하게 하는 것 — 한 열(`columns`) · 두 열(`pairs`)과 잇는 표(`bridge`).

    **짝 찾기는 값 종류가 적은 열도 본다.** 예전에는 식별자 후보(행의 1% 넘는 종류)만 짝을
    지어, 「모델 14종과 부품」 표의 모델 열이 빠졌다 — 짝을 세지도 않고 「두 열로 유일하지
    않다」 고 적었다(오보). 유일한 열이 있어도 찾는다 — 줄 번호가 붙은 잇는 표가 흔하다.

    잇는 표는 두 열이 함께 유일하고 서로 N:M 인 것 — 한 열로 유일한 것이 없거나 줄 번호
    뿐일 때만 말한다(로트 번호처럼 진짜 식별자가 있는 표는 그 열의 타입이다).
    """
    unique_columns = [one.name for one in columns if one.blank == 0 and one.distinct == total]
    serials = [one.name for one in columns if one.name in unique_columns and serial(one)]
    order = {one.name: index for index, one in enumerate(columns)}
    candidates = [
        one
        for one in columns
        if one.name not in unique_columns
        and one.distinct >= 2
        and one.dates < DATE_SHARE * max(one.filled, 1)
        and one.blank < total / 2
    ]
    # 식별자 단서가 있는 열 → 글 → 숫자, 같으면 종류가 많은 것부터. 짝의 차례는 표의 차례로
    # 되돌린다 — 「상위품번 → 하위품번」 이 종류 수 때문에 뒤집히지 않게.
    candidates.sort(
        key=lambda one: (
            not _hinted(one.name, KEY_HINTS),
            all(_NUMERIC.match(value.replace(",", "")) for value in one.counts),
            -one.distinct,
        )
    )
    paired, left_out = candidates[:PAIR_COLUMNS], candidates[PAIR_COLUMNS:]
    pairs: list[list[str]] = []
    for a, b in combinations(paired, 2):
        if len(set(zip(a.values, b.values, strict=True))) == total:
            pairs.append(sorted([a.name, b.name], key=order.__getitem__))
        if len(pairs) >= PAIRS:
            break
    bridge = None
    if total >= 2 and set(unique_columns) <= set(serials):
        by_name = {one.name: one for one in columns}
        for a, b in pairs:
            if (
                _fanout(by_name[a], by_name[b])["max"]
                > 1
                < _fanout(by_name[b], by_name[a])["max"]
            ):
                bridge = {
                    "src": a,
                    "dst": b,
                    "edge_fields": [
                        one.name for one in columns if one.name not in (a, b, *serials)
                    ],
                }
                break
    return {
        "columns": unique_columns,
        "serial": serials,
        "pairs": pairs,
        "not_paired": [one.name for one in left_out],
        "bridge": bridge,
    }


def profile(
    table: sp_table.Table,
    *,
    show_values: bool = False,
    enum_limit: int = ENUM_LIMIT,
    separator: str = "_",
    core: dict[str, tuple[str, set[str]]] | None = None,
) -> dict[str, Any]:
    """조사 결과(JSON 으로 저장할 수 있는 dict). `core` 는 열 → (출처 이름, 식별자들)."""
    total = len(table.rows)

    def show(value: str) -> str:
        return value if show_values else sp_table.mask(value)

    def shown(counter: Counter[str], limit: int) -> list[list[Any]]:
        merged: Counter[str] = Counter()
        for value, count in counter.items():
            merged[show(value)] += count
        return [[value, count] for value, count in merged.most_common(limit)]

    columns = columns_of(table)
    by_name = {one.name: one for one in columns}
    out: dict[str, Any] = {
        "format": FORMAT,
        "source": {
            "name": table.name,
            "rows": total,
            "blank_rows": table.blank_rows,
            "encoding": table.encoding,
            "sha256": table.sha256,
            **({"sheet": table.sheet} if table.sheet else {}),
        },
        "values_shown": show_values,
    }

    # ── 0. 표 모양 ─────────────────────────────────────────────────────────
    out["layout"] = dict(table.layout)

    # ── 1. 열마다 ──────────────────────────────────────────────────────────
    out["columns"] = []
    for one in columns:
        shapes: Counter[str] = Counter()
        for value, count in one.counts.items():
            shapes[sp_table.mask(value)] += count
        units = unit_counts(one.counts)
        out["columns"].append(
            {
                "name": one.name,
                "distinct": one.distinct,
                "blank_ratio": _ratio(one.blank, total),
                "date_ratio": _ratio(one.dates, one.filled),
                "patterns": [
                    [pattern, count, _ratio(count, one.filled)]
                    for pattern, count in shapes.most_common(TOP)
                ],
                # 값에 붙은 단위(숫자로 읽히는 값만) — 둘 이상이면 섞였다.
                **({"units": units} if units else {}),
            }
        )

    # ── 2. 행을 유일하게 만드는 열 ─────────────────────────────────────────
    # 식별자 후보 — 날짜 모양이 섞인 열(날짜 · 주차)과 너무 거친 열(행의 1% 미만 종류)은 뺀다.
    # 넣으면 「몇 대 몇」 이 뜻 없는 쌍으로 차고, 정작 봐야 할 쌍이 묻힌다(리허설에서 겪었다).
    # **짝 찾기는 따로 고른다**(`uniqueness`) — 거친 열도 짝의 한쪽은 된다.
    floor = max(enum_limit, total // 100)
    ids = [
        one
        for one in columns
        if one.distinct > floor
        and one.dates < DATE_SHARE * max(one.filled, 1)
        and one.blank < total / 2
    ][:ID_COLUMNS]
    unique = uniqueness(columns, total)
    out["unique"] = {
        "columns": unique["columns"],
        "serial": unique["serial"],
        "pairs": unique["pairs"],
        "not_paired": unique["not_paired"],
    }
    out["bridge"] = unique["bridge"]

    # ── 3. 몇 대 몇 ────────────────────────────────────────────────────────
    cardinality = []
    for a, b in combinations(ids, 2):
        forward, backward = _fanout(a, b), _fanout(b, a)
        if forward["max"] <= 1 and backward["max"] <= 1:
            kind = "1:1"
        elif forward["max"] <= 1:
            kind = "N:1"
        elif backward["max"] <= 1:
            kind = "1:N"
        else:
            kind = "N:M"
        cardinality.append(
            {"a": a.name, "b": b.name, "kind": kind, "a_to_b": forward, "b_to_a": backward}
        )
    out["cardinality"] = cardinality

    # ── 4. 같은 식별자인데 행마다 갈리는 열 ────────────────────────────────
    varying = []
    for key in ids:
        if key.distinct >= key.filled:
            continue  # 한 번씩만 나오는 열 — 갈릴 수가 없다
        changes = []
        steady = []
        finer = []
        for other in columns:
            if other is key:
                continue
            if other in ids and other.distinct > key.distinct:
                # 더 잘게 나뉘는 식별자(프로젝트 아래 과제코드)는 갈리는 게 당연하다
                # — 따로 적는다.
                finer.append(other.name)
                continue
            groups: dict[str, set[str]] = defaultdict(set)
            rows: Counter[str] = Counter()
            for left, right in zip(key.values, other.values, strict=True):
                if left:
                    groups[left].add(right)
                    rows[left] += 1
            split = [value for value, seen in groups.items() if len(seen) > 1]
            if split:
                changes.append(
                    {
                        "column": other.name,
                        "keys": len(split),
                        "rows": sum(rows[v] for v in split),
                    }
                )
            else:
                steady.append(other.name)
        varying.append(
            {
                "key": key.name,
                "keys": key.distinct,
                "varying": sorted(changes, key=lambda one: -one["keys"]),
                "finer": finer,
                "steady": steady,
            }
        )
    out["varying"] = varying

    # ── 5. 이름에 박힌 조각 ────────────────────────────────────────────────
    splits = []
    for one in columns:
        if not separator or one.distinct <= enum_limit:
            continue
        with_separator = sum(c for v, c in one.counts.items() if separator in v)
        if with_separator < SPLIT_SHARE * max(one.filled, 1):
            continue
        pieces: Counter[int] = Counter()
        positions: dict[str, Counter[str]] = defaultdict(Counter)
        shapes: dict[str, Counter[str]] = defaultdict(Counter)
        for value, count in one.counts.items():
            parts = value.split(separator)
            pieces[len(parts)] += count
            for index, part in enumerate(parts, start=1):
                place = str(index)
                positions[place][part] += count
                shapes[sp_table.mask(part)][place] += count
            positions["마지막"][parts[-1]] += count
            shapes[sp_table.mask(parts[-1])]["마지막"] += count
        splits.append(
            {
                "column": one.name,
                "separator": separator,
                "pieces": {str(size): count for size, count in sorted(pieces.items())},
                "positions": [
                    {
                        "position": place,
                        "distinct": len(tokens),
                        "top": shown(tokens, enum_limit if show_values else TOP),
                    }
                    for place, tokens in sorted(
                        positions.items(),
                        key=lambda item: int(item[0]) if item[0].isdigit() else 10**6,
                    )
                ],
                "shapes": {
                    shape: dict(places)
                    for shape, places in sorted(
                        shapes.items(), key=lambda item: -sum(item[1].values())
                    )[:SHAPES]
                },
            }
        )
    out["splits"] = splits

    # ── 6. 고를 값 후보 ────────────────────────────────────────────────────
    out["enums"] = [
        {"column": one.name, "distinct": one.distinct, "values": shown(one.counts, enum_limit)}
        for one in columns
        if 0 < one.distinct <= enum_limit
    ]

    # ── 7. 날짜 ────────────────────────────────────────────────────────────
    # 표기 이름 · 섞임 · 해 범위(1900~2099 밖은 날짜로 안 센다) · 플랫폼이 안 받는 날짜
    # 모양을 **모든 값**에 대어 센다. 일/월 차례 · 6자리처럼 계산으로 못 정하는 것은 `ask` 로
    # 사람에게.
    dates = []
    for one in columns:
        if one.filled == 0:
            continue
        formats: Counter[str] = Counter()
        notations: Counter[str] = Counter()
        unaccepted: Counter[str] = Counter()
        other: Counter[str] = Counter()
        out_of_range = 0
        for value, count in one.counts.items():
            kind, name = date_kind(value)
            if kind == "date":
                formats[sp_table.mask(value)] += count
                notations[name] += count
                continue
            other[value] += count
            if kind == "out":
                out_of_range += count
            elif kind == "unaccepted":
                unaccepted[name] += count
        if one.dates + sum(unaccepted.values()) < DATE_SHARE * one.filled:
            continue
        dates.append(
            {
                "column": one.name,
                "dates": one.dates,
                "notations": [[name, count] for name, count in notations.most_common()],
                "mixed": len(notations) > 1,
                "formats": [[shape, count] for shape, count in formats.most_common(TOP)],
                "out_of_range": out_of_range,
                "unaccepted": [[name, count] for name, count in unaccepted.most_common()],
                "ask": _date_questions(notations, unaccepted),
                "not_dates": shown(other, TOP),
                "not_date_rows": sum(other.values()),
            }
        )
    out["dates"] = dates

    # ── 8. 코어 대조 ───────────────────────────────────────────────────────
    matches = []
    for name, (origin, keys) in (core or {}).items():
        column = by_name.get(name)
        if column is None:
            raise Stop(
                f"--match 의 열 {name!r} 가 원천에 없습니다"
                f" — 원천의 열: {', '.join(table.header)}"
            )
        tally, missing = KeySet(origin, keys).tally(column.counts)
        matches.append(
            {
                "column": name,
                "core": origin,
                "core_keys": len(keys),
                "rows": column.filled,
                **{
                    kind: tally[kind]
                    for kind in ("exact", "case", "shorter", "longer", "none")
                },
                "none_distinct": len(missing),
                "none_top": shown(missing, TOP),
            }
        )
    out["core"] = matches
    return out


# --------------------------------------------------------------------------
# 정의 초안 — 조사 결과를 정의(ontology.json) 조각으로
# --------------------------------------------------------------------------
#
# AI 가 정의를 매번 새로 쓰면 「중량(kg)」 이 글 칸으로, 「품번」 이 보통 칸으로 들어가고 같은
# 원천을 두 번 돌리면 정의가 달라진다. 셀 수 있는 것(유일한 열 · 숫자 · 단위 · 날짜 · 종류가
# 적은 값)은 여기서 정하고, AI 는 이 초안을 사람과 함께 고친다. 칸마다 `_why` 가 근거다.

DRAFT_FORMAT = "sp-draft/1"
KEY_HINTS = ("품번", "코드", "번호", "식별", "code", "_cd", "id", "no", "key", "number")
LABEL_HINTS = ("이름", "명", "제목", "name", "title", "label")
UNIT_IN_HEADER = re.compile(r"^(.*?)\s*[\(\[]\s*([^\)\]]{1,10})\s*[\)\]]\s*$")
BOOL_VALUES = frozenset({"y", "n", "yes", "no", "true", "false", "예", "아니오", "o", "x"})
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
#: 숫자로 볼 몫 · 날짜로 볼 몫 · 주소로 볼 몫.
NUMBER_SHARE = 0.95
DATE_DRAFT_SHARE = 0.9
#: 평균 글자 수가 이만큼이면 긴 글.
LONG_TEXT = 100
#: 제안(`_suggest` — unique · pattern)을 낼 만큼 행이 있나. 적은 견본의 「모두 다름」 ·
#: 「모양이 같음」 은 우연이다.
SUGGEST_ROWS = 20
#: 가린 모양 하나가 이 몫 이상이어야 pattern 을 제안한다 — 좁은 pattern 은 다음 판을 막는다.
PATTERN_SHARE = 0.99
#: 도움말(`help`) 상한 — 플랫폼과 같다.
HELP_LIMIT = 200
#: 머리글의 단위가 엑셀 % 서식과 같은 뜻인가(`sp_table.unit_name` 으로 견준다 — 전각 % 도).
PERCENT_UNITS = frozenset({"%", "\uff05", "퍼센트", "percent"})


def key_of(header: str, index: int) -> str:
    """머리글 → 키 초안. 머리글이 영문이 아니면 `col_<n>` — AI 가 사람과 정한다(「중량(kg)」 을
    `kg` 로 만들지 않게 글자를 덜어 내지 않는다)."""
    if not re.fullmatch(r"[A-Za-z0-9 _\-./]+", header.strip()):
        return f"col_{index}"
    ascii_key = re.sub(r"[^a-z0-9]+", "_", header.lower()).strip("_")
    return ascii_key if KEY_RE.match(ascii_key) else f"col_{index}"


def _hinted(name: str, hints: tuple[str, ...]) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in hints)


def _number(value: str) -> tuple[str, str] | None:
    return sp_table.number_unit(value)


def _pattern(filled: list[str]) -> tuple[str, str] | None:
    """값이 거의 한 모양이면 (정규식, 근거). 한글 · 빈칸이 든 모양, 한 가지 값뿐인 칸은 내지
    않는다 — 이름 · 설명은 모양이 없다."""
    if len(filled) < SUGGEST_ROWS or len(set(filled)) < 2:
        return None
    shapes = Counter(sp_table.mask(one) for one in filled)
    shape, seen = shapes.most_common(1)[0]
    if (
        seen < PATTERN_SHARE * len(filled)
        or not 2 <= len(shape) <= 40
        or "가" in shape
        or " " in shape
    ):
        return None
    alike = [one for one in filled if sp_table.mask(one) == shape]
    parts: list[str] = []
    index = 0
    for char, run in ((key, len(list(group))) for key, group in groupby(shape)):
        if char == "9":
            piece = "[0-9]"
        elif char == "A":
            letters = {one[i] for one in alike for i in range(index, index + run)}
            piece = (
                "[A-Z]"
                if all(c.isupper() for c in letters)
                else "[a-z]"
                if all(c.islower() for c in letters)
                else "[A-Za-z]"
            )
        else:
            piece = re.escape(char)
        parts.append(piece + (f"{{{run}}}" if run > 1 else ""))
        index += run
    why = (
        f"값 {len(filled)}개 중 {seen}개가 {shape} 모양 — 모양이 늘 같으면 pattern 으로 "
        "잘못 든 값을 막는다. 자릿수가 늘 수 있으면 {3,} 처럼 넓힌다"
    )
    return "^" + "".join(parts) + "$", why


def _number_rule(
    numbers: list[tuple[str, str]], unit: str
) -> tuple[dict[str, Any] | None, str, list[list[Any]]]:
    """값에 붙은 단위 → (대응의 `number` 초안, 근거에 붙일 말, 단위마다 수). 값에 단위가 없으면
    대응이 필요 없다(None) — 플랫폼이 숫자로 읽는다."""
    units = unit_counts(Counter(f"{digits}{one}" for digits, one in numbers if one))
    if not units:
        return None, "", []
    target = unit or units[0][0]
    rule: dict[str, Any] = {"unit": target}
    accept: dict[str, Any] = {}
    stuck: list[str] = []
    for name, _count in units:
        if sp_table.unit_name(name) == sp_table.unit_name(target):
            continue
        factor = sp_table.unit_factor(name, target)
        if factor is None:
            stuck.append(name)
        else:
            accept[name] = sp_table._plain(factor)
    if accept:
        rule["accept"] = accept
    bare = sum(1 for _digits, one in numbers if not one)
    tail = f" · 단위 없는 값 {bare}개는 {target} 로 본다" if bare else ""
    if len(units) == 1 and not stuck:
        return rule, " — 값에서 단위를 떼려면 대응에 number 를 적는다(_number)" + tail, units
    said = (
        " · 단위가 섞임(" + " · ".join(f"{name} {count}" for name, count in units) + ")" + tail
    )
    if accept:
        said += f" — 대응의 number.accept 로 {target} 로 바꿔 넣는다(_number)"
    if stuck:
        said += f" — {' · '.join(stuck)} 는 {target} 로 바꿀 수 없다. 사람에게 묻는다"
    return rule, said, units


def _shown_scale(
    header_unit: str, format_unit: str, percent: bool, divisor: int
) -> tuple[str, dict[str, Any] | None, str]:
    """엑셀 표시 형식이 셀 값을 바꿔 보이는 숫자 칸 → (단위, 대응의 `number` 초안, 근거).

    % 서식은 셀 값의 100배를, 끝 쉼표 서식(`#,##0,"천원"`)은 셀 값을 1000 으로 나눈 것을
    보인다. 사람이 보는 것은 보이는 값이고 머리글 · 표시 형식의 단위도 그 값의 단위다 — 그래서
    대응의 `scale` 로 보이는 값을 넣는다(ADR 0117 §2). 단위를 먼저 쓰던 때는 scale 을 빠뜨려
    1.5% 로 보이는 불량률이 0.015% 로, 1,235천원으로 보이는 매출이 1,234,567천원으로
    들어갔다(0.4.124 점검)."""
    if percent:
        why = ""
        if header_unit and sp_table.unit_name(header_unit) not in PERCENT_UNITS:
            why = (
                f" · 머리글의 ({header_unit}) 는 표시 형식(%)과 달라 단위로 쓰지 않았다 — "
                "사람에게 묻는다"
            )
        elif header_unit:
            why = f" · 머리글의 단위 ({header_unit})"
        return (
            "%",
            {"scale": 100},
            why + " · 엑셀 표시 형식이 % — 셀의 값은 비율(0.035 = 3.5%)이라 대응의 "
            "number.scale 100 으로 % 숫자로 넣는다(_number). 비율 그대로 두려면 단위를 비운다",
        )
    factor = Decimal(1) / divisor
    shown = f"엑셀 표시 형식이 셀 값을 {divisor:,} 으로 나눠 보인다(서식 끝 쉼표)"
    if (
        header_unit
        and format_unit
        and sp_table.unit_name(header_unit) != sp_table.unit_name(format_unit)
    ):
        return (
            header_unit,
            None,
            f" · 머리글의 단위 ({header_unit}) · {shown} — 보이는 단위는 "
            f"{format_unit}. 셀 값이 머리글의 단위면 그대로, {format_unit} 숫자로 넣으려면 "
            f"대응의 number.scale {factor:f} — 사람에게 묻는다",
        )
    unit = header_unit or format_unit
    if not unit:
        return (
            "",
            None,
            f" · {shown} — 셀에는 보이는 값의 {divisor:,}배가 있다. 보이는 대로 넣으려면 "
            f"단위와 number.scale {factor:f} 을 사람과 정한다",
        )
    where = f"머리글의 단위 ({unit})" if header_unit else f"엑셀 표시 형식의 단위 {unit}"
    return (
        unit,
        {"scale": sp_table._plain(factor)},
        f" · {where} · {shown} — 대응의 number.scale {factor:f} 로 {unit} 숫자로 "
        "넣는다(_number). 셀 값 그대로 두려면 단위를 셀 값의 단위로 바꾼다",
    )


def _scaled(digits: str, scale: Any) -> float:
    """숫자 글에 대응의 배수를 곱한다 — 옮기기(`sp_table` 의 `number`)처럼 Decimal 로(0.035 에
    100 을 곱한 것이 3.5000000000000004 가 안 되게)."""
    if scale == 1:
        return float(digits)
    try:
        return float(Decimal(digits) * Decimal(str(scale)))
    except ArithmeticError:  # 지수가 터무니없이 큰 값 — Decimal 이 넘친다
        return float(digits) * float(scale)


def _clocks(values: list[str]) -> int:
    """시각만 적힌 값(「09:30」 · 경과 시간 「30:00:00」 — 엑셀 시각 서식의 셀)의 수."""
    return sum(1 for one in values if one and sp_table.clock_of(one))


def _guess(
    name: str,
    values: list[str],
    *,
    show_values: bool,
    enum_limit: int,
    format_unit: str = "",
    percent: bool = False,
    format_divisor: int = 1,
) -> dict[str, Any]:
    """값으로 정한 칸 하나 — 키는 부르는 쪽이 붙인다. `format_unit` · `percent` ·
    `format_divisor` 는 엑셀 표시 형식(셀에는 숫자만 있다 — 단위 · % · 끝 쉼표는 형식에만)."""
    return _guess_and_clock(
        name,
        values,
        show_values=show_values,
        enum_limit=enum_limit,
        format_unit=format_unit,
        percent=percent,
        format_divisor=format_divisor,
    )[0]


def _guess_and_clock(
    name: str,
    values: list[str],
    *,
    show_values: bool,
    enum_limit: int,
    format_unit: str = "",
    percent: bool = False,
    format_divisor: int = 1,
) -> tuple[dict[str, Any], bool]:
    """`_guess` 의 칸과, 그 열이 **시각만 적힌 글 열**(「09:30」 — 엑셀 시각 서식)인가. 정의
    초안이 이름 칸 후보를 거를 때 값을 다시 훑지 않고 이것을 쓴다."""
    header, unit_in_header = name, ""
    found = UNIT_IN_HEADER.match(name)
    if found and found.group(1):
        header, unit_in_header = found.group(1).strip(), found.group(2).strip()
    filled = [one for one in values if one]
    out: dict[str, Any] = {"label": header, "data_type": "text"}
    if not filled:
        out["_why"] = "값이 하나도 없음 — 글로 두었다"
        return out, False
    count = len(filled)
    clock = False
    kinds = Counter(date_kind(one) for one in filled)
    dates = sum(n for (kind, _), n in kinds.items() if kind == "date")
    # 날짜와 시각(`2026-03-02 09:05:00` — 엑셀 리더가 날짜와 시각 셀을 이렇게 쓴다). 날짜
    # 판정은 시각이 붙은 값을 날짜로 세지 않으므로(ADR 0114) 따로 센다 — 안 세던 때는 측정일시
    # 열이 글 칸, 이름 열이 없으면 이름 칸이 되었다(0.4.124 점검, 플랫폼 표 추론은 datetime).
    moments = sum(1 for one in filled if sp_table.moment_of(one) is not None)
    numbers = [one for one in (_number(v) for v in filled) if one]
    distinct = sorted(set(filled))
    if dates >= DATE_DRAFT_SHARE * count:
        out["data_type"] = "date"
        out["_why"] = f"값 {count}개 중 {dates}개가 날짜"
        if kinds[("date", "YYYYMMDD")] * 2 >= dates:
            out["_why"] += " · 8자리 숫자(YYYYMMDD) — 숫자 · 코드면 바꾼다"
        if kinds[("date", "YYYYMM(연월)")] * 2 >= dates:
            out["_why"] += " · 6자리 연월(YYYYMM) — YYMMDD(연월일)면 바꾼다"
        if moments:
            out["_why"] += (
                f" · 시각이 붙은 값 {moments}개는 날짜 칸이 받지 않는다 — 시각이 뜻이 있으면 "
                "datetime 으로 바꾼다"
            )
    elif moments and dates + moments >= DATE_DRAFT_SHARE * count:
        out["data_type"] = "datetime"
        out["_why"] = f"값 {count}개 중 {moments}개가 날짜와 시각" + (
            f" · 날짜만 적힌 {dates}개는 그날 0시로 본다" if dates else ""
        )
    elif sum(one.startswith(("http://", "https://")) for one in filled) >= 0.9 * count:
        out["data_type"] = "url"
        out["_why"] = "값이 주소(http)"
    elif len(numbers) >= NUMBER_SHARE * count:
        unit = unit_in_header
        why = f"값 {count}개 중 {len(numbers)}개가 숫자"
        rule, said, units = _number_rule(numbers, unit)
        if not units and (percent or format_divisor > 1):
            # 엑셀이 셀 값을 바꿔 보이는 칸 — 머리글 · 표시 형식의 단위보다 먼저 본다.
            unit, rule, shown = _shown_scale(unit, format_unit, percent, format_divisor)
            why += shown
        elif unit:
            why += f" · 머리글의 단위 ({unit})"
        elif units:
            unit = units[0][0]
            why += f" · 값에 붙은 단위 {unit}"
        elif format_unit:
            unit = format_unit
            why += f" · 엑셀 표시 형식의 단위 {unit}(셀에는 숫자만)"
        why += said
        out["data_type"] = "number"
        if unit:
            out["unit"] = unit
        if rule is not None:
            out["_number"] = rule
        if len(units) > 1:
            out["_units"] = units
        out["_why"] = why
        if show_values and len(units) <= 1:
            # 단위가 섞이면 값끼리 못 견준다 — 범위를 내지 않는다. 대응이 곱할 배수(`scale`)가
            # 있으면 넣을 값의 범위로 — 셀 값(0.015)으로 max 를 정하면 넣는 값(1.5)이 모두
            # 넘친다.
            scale = (rule or {}).get("scale", 1)
            seen_numbers = [_scaled(digits, scale) for digits, _ in numbers]
            out["_observed"] = {"min": min(seen_numbers), "max": max(seen_numbers)}
    elif {one.lower() for one in distinct} <= BOOL_VALUES and len(distinct) <= 2:
        out["data_type"] = "bool"
        out["_why"] = f"값이 둘뿐({' · '.join(distinct)})"
    elif len(distinct) <= enum_limit and count >= 2 * len(distinct):
        out["data_type"] = "enum"
        out["enum_options"] = distinct if show_values else None
        out["_why"] = f"값 종류 {len(distinct)}개가 되풀이됨" + (
            "" if show_values else " — 고를 값은 --values(show_values) 로 다시 돌리면 채워진다"
        )
    elif sum(len(one) for one in filled) / count >= LONG_TEXT:
        out["data_type"] = "text_long"
        out["_why"] = "평균 글자 수가 많음"
    else:
        clocks = _clocks(filled)
        clock = clocks >= DATE_DRAFT_SHARE * count
        out["_why"] = (
            f"값 {count}개 중 {clocks}개가 시각(HH:MM) — 플랫폼에 시각만 받는 칸 종류가 없어 "
            "글로 두었다"
            if clock
            else "글"
        )
        found_pattern = _pattern(filled)
        if found_pattern:
            out.setdefault("_suggest", {})["pattern"] = found_pattern[0]
            out["_suggest"].setdefault("why", []).append(found_pattern[1])
    if unit_in_header and out["data_type"] != "number":
        out["_why"] += f" — 머리글의 ({unit_in_header}) 는 단위로 쓰지 않았다(숫자가 아니다)"
    return out, clock


def draft(
    table: sp_table.Table,
    result: dict[str, Any],
    *,
    slug: str,
    show_values: bool = False,
    enum_limit: int = ENUM_LIMIT,
) -> dict[str, Any]:
    """조사 결과 → 정의 초안(`ontology_import` 의 `types[]` 하나 + 근거). 아무것도 안
    보낸다."""
    header = [name for name in table.header if name]
    values = {name: [row[name].strip() for _, row in table.rows] for name in header}
    unique = list(result["unique"]["columns"])
    notes: list[str] = []
    # 줄 번호(`No` — 빈 칸 없는 1, 2, 3 …)는 유일해도 뒤로 — 이름에 「no」 가 있어 식별자로
    # 뽑히던 것(그 표의 진짜 식별자 「PART_CD」 를 두고).
    serials = set(result["unique"].get("serial") or [])
    ordered = [one for one in unique if one not in serials] + [
        one for one in unique if one in serials
    ]
    plain = [one for one in ordered if one not in serials]
    key_column = (
        next((one for one in plain if _hinted(one, KEY_HINTS)), None)
        or (plain[0] if plain else None)
        or next((one for one in ordered if _hinted(one, KEY_HINTS)), None)
        or (ordered[0] if ordered else None)
    )
    by_name = {one["name"]: one for one in result["columns"]}
    layout = result.get("layout") or {}
    guesses: dict[str, tuple[dict[str, Any], bool]] = {}

    def guessed(name: str) -> tuple[dict[str, Any], bool]:
        """열의 칸 초안(`_guess_and_clock`) — 열마다 **한 번만** 값을 훑는다. 이름 칸 후보
        거르기와 칸 초안이 같은 것을 쓴다(따로 훑던 때는 10만 행 표의 초안이 두 배
        걸렸다). 엑셀 표시 형식은 숫자 칸의 단위 · 배율만 바꾸고 종류는 안 바꾼다."""
        if name not in guesses:
            guesses[name] = _guess_and_clock(
                name,
                values[name],
                show_values=show_values,
                enum_limit=enum_limit,
                format_unit=(layout.get("format_units") or {}).get(name, ""),
                percent=name in (layout.get("percent") or []),
                format_divisor=(layout.get("format_divisors") or {}).get(name, 1),
            )
        return guesses[name]

    # 이름은 짧은 글이다 — 숫자 · 날짜 · 날짜와 시각 · 주소 · 긴 글 열은 종류가 많아도 고르지
    # 않는다. 고르던 때는 이름 열이 없는 표에서 「열팽창계수」 · 「중량」 · 「측정일시」 가
    # 이름 칸이 되어 그 칸을 잃었다(객체 이름이 「2026-03-02 09:05:00」, 0.4.124 점검). 긴
    # 글은 객체 이름의 한도(200자)를 넘기 쉽다. 시각만 적힌 열(「09:30」 — 엑셀 시각 서식)도
    # 글 칸이지만 이름이 아니다.
    candidates = [
        one
        for one in header
        if one != key_column
        and by_name[one]["distinct"] > enum_limit
        and guessed(one)[0]["data_type"] == "text"
        and not guessed(one)[1]
    ]
    label_column = next((one for one in candidates if _hinted(one, LABEL_HINTS)), None) or (
        max(candidates, key=lambda one: by_name[one]["distinct"]) if candidates else None
    )
    if key_column:
        notes.append(f"식별자: 「{key_column}」 — 빈 값 없이 행마다 다르다")
    elif result["unique"]["pairs"]:
        pair = result["unique"]["pairs"][0]
        notes.append(
            f"한 열로 유일한 것이 없다 — 「{pair[0]}」 + 「{pair[1]}」 이 함께 유일하다. "
            "식별자를 "
            "이어 붙일지, 아래 「잇는 표」 인지 사람과 정한다"
        )
    else:
        notes.append(
            "행을 유일하게 하는 열이 없다 — 식별자 없이(optional) 두거나 사람에게 묻는다"
        )
    if label_column:
        notes.append(f"이름: 「{label_column}」")

    core_refs = {
        one["column"]: one
        for one in result.get("core") or []
        if one["rows"] and (one["exact"] + one["case"]) >= 0.9 * one["rows"]
    }
    notations = {
        one["column"]: [name for name, _count in one.get("notations") or []]
        for one in result.get("dates") or []
    }
    total = result["source"]["rows"]
    unique_columns = set(result["unique"]["columns"]) - set(
        result["unique"].get("serial") or []
    )
    properties = []
    for index, name in enumerate(header, start=1):
        if name in (key_column, label_column):
            continue
        one = guessed(name)[0]
        if name in core_refs:
            matched = core_refs[name]
            one = {
                "label": one["label"],
                "data_type": "object_ref",
                "ref_type_slug": matched["core"],
                "_why": f"값의 {matched['exact'] + matched['case']}/{matched['rows']}개가 "
                f"{matched['core']} 의 식별자",
            }
        # **원천 머리글을 도움말 첫 초안으로** — 사람이 이름을 「무게」 로 고치면 「WT_KG」 가
        # 어디서 왔는지 남는 곳이 없었다(ADR 0117). 날짜면 원천의 표기도.
        said = f"원천 열 「{name}」"
        if one["data_type"] == "date" and notations.get(name):
            said += " · 원천 표기 " + " · ".join(notations[name][:3])
        one["help"] = said[:HELP_LIMIT]
        if name in unique_columns and total >= SUGGEST_ROWS:
            one.setdefault("_suggest", {})["unique"] = True
            one["_suggest"].setdefault("why", []).append(
                f"행 {total}개 모두 다르고 빈 칸 없음 — 겹치면 안 되는 칸이면 unique 로 막는다"
            )
        properties.append({"key": key_of(name, index), "_column": name, **one})
    if layout.get("two_line_header") or layout.get("totals"):
        notes.append(
            "표 모양을 먼저 본다 — 두 줄 머리글 · 소계 행이 있으면 이 초안의 칸 · 식별자가 "
            "틀릴 수 있다(조사의 「0. 표 모양」)"
        )
    errors = layout.get("formula_errors")
    if errors:
        # 빈칸으로 읽었으니 고를 값 · 모양 · 숫자 몫에 안 든다 — 그 칸이 비는 까닭을 남긴다.
        notes.append(
            f"수식 오류 값({' · '.join(errors['kinds'])})은 빈 값으로 읽어 고를 값 · 모양 · "
            "숫자 몫에서 뺐다 — "
            + " · ".join(f"{name} {one['count']}" for name, one in errors["columns"].items())
            + ". 원천의 수식을 고쳐 다시 받을지 사람에게 묻는다(조사의 「0. 표 모양」)"
        )
    if any(one["key"].startswith("col_") for one in properties):
        notes.append("머리글을 영문 키로 못 바꾼 칸은 col_<n> — 키를 사람과 정한다")

    out: dict[str, Any] = {
        "format": DRAFT_FORMAT,
        "source": result["source"]["name"],
        "types": [
            {
                "slug": slug,
                # 시트가 있으면 시트 이름, 아니면 파일 이름(확장자 뺌) — 사람이 고친다.
                "label": result["source"].get("sheet") or Path(result["source"]["name"]).stem,
                "key_policy": "required" if key_column else "optional",
                "properties": properties,
            }
        ],
        "_key_column": key_column,
        "_label_column": label_column,
        "_notes": notes,
    }
    bridge = _bridge(result, header)
    if bridge:
        out["_bridge"] = bridge
        notes.append(
            f"잇는 표 후보 — 「{bridge['src']}」 + 「{bridge['dst']}」 이 함께 유일하고 서로 "
            "N:M 이다. "
            "타입이 아니라 관계(앞 → 뒤)와 선의 칸(나머지 열)으로 넣는 것을 사람과 정한다"
        )
    return out


def _bridge(result: dict[str, Any], header: list[str]) -> dict[str, Any] | None:
    """BOM 같은 잇는 표 — 한 열로는 유일한 것이 없거나 줄 번호뿐이고, 두 열이 함께 유일하며
    서로 N:M(`uniqueness`). 옛 조사 결과(`bridge` 칸이 없던 것)는 몇 대 몇에서 찾는다."""
    if "bridge" in result:
        return dict(result["bridge"]) if result["bridge"] else None
    if result["unique"]["columns"] or not result["unique"]["pairs"]:
        return None
    many = {(one["a"], one["b"]) for one in result["cardinality"] if one["kind"] == "N:M"}
    for a, b in result["unique"]["pairs"]:
        if (a, b) in many or (b, a) in many:
            return {
                "src": a,
                "dst": b,
                "edge_fields": [one for one in header if one not in (a, b)],
            }
    return None


def render_draft(found: dict[str, Any]) -> str:
    """초안을 말로 — 칸마다 종류와 근거."""
    kind = found["types"][0]
    lines = [f"## 정의 초안 — {kind['slug']}(식별자 {kind['key_policy']})"]
    lines += [f"- {one}" for one in found["_notes"]]
    for one in kind["properties"]:
        unit = f" · {one['unit']}" if one.get("unit") else ""
        lines.append(
            f"- {one['_column']} → {one['key']}: {one['data_type']}{unit} ({one['_why']})"
        )
        if one.get("_number"):
            lines.append(
                "  - 대응: "
                + json.dumps(
                    {"column": one["_column"], "number": one["_number"]}, ensure_ascii=False
                )
            )
        suggest = one.get("_suggest") or {}
        offered = [
            f"pattern {suggest['pattern']}" if suggest.get("pattern") else "",
            "unique" if suggest.get("unique") else "",
        ]
        if any(offered):
            lines.append(
                "  - 제안(사람에게 묻고 옮긴다): "
                + " · ".join(filter(None, offered))
                + " — "
                + " / ".join(suggest.get("why") or [])
            )
        if one.get("_observed"):
            seen = one["_observed"]
            lines.append(
                f"  - 본 범위 {seen['min']:g} ~ {seen['max']:g}"
                "(참고 — min · max 는 사람이 정한다)"
            )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 사람이 읽는 보고서
# --------------------------------------------------------------------------


def _place(place: str) -> str:
    return f"{place}번" if place.isdigit() else place


def brief(result: dict[str, Any]) -> str:
    """조사 결과를 **말로 전할 몇 줄**로 — 행 · 유일 열 · 몇 대 몇 · 갈리는 칸 · 고를 값 ·
    코어 대조. 값은 없고 수와 열 이름뿐이라 그대로 읽어 전해도 된다."""
    source = result["source"]
    lines = [f"행 {source['rows']} · 열 {len(result['columns'])}"]
    layout = result.get("layout") or {}
    shape = [
        "두 줄 머리글" if layout.get("two_line_header") else "",
        f"소계 행 {layout['totals']['count']}" if layout.get("totals") else "",
        f"숨긴 행 {layout['hidden_rows']['count']}" if layout.get("hidden_rows") else "",
        f"합친 칸 {layout['merged_body']['count']}" if layout.get("merged_body") else "",
        "이름 없는 열 " + " · ".join(layout["nameless"]) if layout.get("nameless") else "",
        f"수식 오류 값 {layout['formula_errors']['count']}"
        if layout.get("formula_errors")
        else "",
    ]
    if any(shape):
        lines.append("표 모양(먼저 볼 것): " + " · ".join(filter(None, shape)))
    mixed = [
        f"{one['name']}(" + " · ".join(f"{u} {c}" for u, c in one["units"]) + ")"
        for one in result["columns"]
        if len(one.get("units") or []) > 1
    ]
    if mixed:
        lines.append("단위 섞임: " + ", ".join(mixed))
    unique = result["unique"]
    if unique["columns"]:
        lines.append("유일한 열: " + ", ".join(unique["columns"]))
    elif unique["pairs"]:
        lines.append(
            "유일한 쌍: " + " / ".join("+".join(pair) for pair in unique["pairs"][:3])
        )
    else:
        lines.append("한 열 · 두 열로 유일하지 않음")
    if result.get("bridge"):
        lines.append(f"잇는 표 후보: {result['bridge']['src']}+{result['bridge']['dst']}")
    for one in result["cardinality"][:8]:
        lines.append(f"{one['a']} ↔ {one['b']}: {one['kind']}")
    for one in result["varying"]:
        split = [f"{c['column']}({c['keys']})" for c in one["varying"][:4]]
        if split:
            lines.append(f"{one['key']} 기준 갈림: " + ", ".join(split))
    enums = [f"{one['column']}({one['distinct']})" for one in result["enums"]]
    if enums:
        lines.append("고를 값 후보: " + ", ".join(enums))
    for one in result["dates"]:
        ask = len(one.get("ask") or [])
        lines.append(
            f"날짜 {one['column']}: 날짜 {one['dates']} · 아님 {one['not_date_rows']}"
            + (f" · 사람에게 물을 것 {ask}" if ask else "")
        )
    for one in result["core"]:
        rows = one["rows"] or 1
        lines.append(
            f"코어 대조 {one['column']}→{one['core']}: 그대로 {one['exact'] / rows:.0%} · "
            f"대소문자 {one['case']} · 줄여 씀 {one['shorter']} · 없음 {one['none']}"
        )
    return "\n".join(lines)


def render(result: dict[str, Any]) -> str:
    source = result["source"]
    total = source["rows"]
    lines = [
        f"원천: {source['name']}"
        + (f" 「{source['sheet']}」" if source.get("sheet") else "")
        + f" · {total}행(빈 행 {source['blank_rows']}) · {source['encoding']}",
        "값: "
        + ("그대로" if result["values_shown"] else "가린 패턴(A 영문 · 9 숫자 · 가 한글)"),
    ]
    shape = sp_table.layout_lines(result.get("layout") or {})
    if shape:
        lines += ["", "## 0. 표 모양 — 먼저 볼 것", *shape]
    lines += ["", "## 1. 열"]
    for one in result["columns"]:
        patterns = " · ".join(f"{p} {c}" for p, c, _ in one["patterns"][:3])
        date = f" · 날짜 {one['date_ratio']:.0%}" if one["date_ratio"] else ""
        units = one.get("units") or []
        unit = (
            " · 단위 "
            + " · ".join(f"{name} {count}" for name, count in units)
            + (" (섞임)" if len(units) > 1 else "")
            if units
            else ""
        )
        lines.append(
            f"- {one['name']}: 고유 {one['distinct']} · 빈 칸 {one['blank_ratio']:.1%}"
            f"{date}{unit} — {patterns}"
        )

    lines += ["", "## 2. 행을 유일하게 만드는 것"]
    unique = result["unique"]
    if unique["columns"]:
        lines.append("- 한 열로: " + ", ".join(unique["columns"]))
    if unique["pairs"]:
        lines.append("- 두 열로: " + " / ".join(" + ".join(pair) for pair in unique["pairs"]))
    if not unique["columns"] and not unique["pairs"]:
        lines.append("- 한 열 · 두 열로는 유일하지 않다")
    if unique.get("not_paired"):
        lines.append(
            "- 짝 찾기에서 뺀 열(열이 많아 앞의 것만 셌다): " + ", ".join(unique["not_paired"])
        )
    if result.get("bridge"):
        bridge = result["bridge"]
        lines.append(
            f"- 잇는 표 후보: {bridge['src']} + {bridge['dst']} 이 함께 유일하고 서로 N:M — "
            "선의 칸 후보: " + (", ".join(bridge["edge_fields"]) or "없음")
        )

    lines += ["", "## 3. 몇 대 몇 (식별자 후보 열끼리)"]
    for one in result["cardinality"]:
        ab, ba = one["a_to_b"], one["b_to_a"]
        lines.append(
            f"- {one['a']} ↔ {one['b']}: **{one['kind']}** — {one['a']} 하나에 {one['b']}"
            f" {ab['min']}~{ab['max']}(평균 {ab['avg']}) · {one['b']} 하나에 {one['a']}"
            f" {ba['min']}~{ba['max']}(평균 {ba['avg']})"
        )
    if not result["cardinality"]:
        lines.append("- 식별자 후보 열이 둘 이상 없다")

    lines += ["", "## 4. 같은 식별자인데 행마다 갈리는 열"]
    for one in result["varying"]:
        lines.append(f"- 기준 {one['key']}(고유 {one['keys']})")
        for change in one["varying"]:
            lines.append(
                f"  - {change['column']}: {change['keys']}개 식별자"
                f" · {change['rows']}행에서 갈림"
            )
        if one["finer"]:
            lines.append("  - 더 잘게 나뉘는 식별자(갈려도 당연): " + ", ".join(one["finer"]))
        if one["steady"]:
            lines.append("  - 늘 같음: " + ", ".join(one["steady"]))
    if not result["varying"]:
        lines.append("- 반복되는 식별자 후보가 없다")

    lines += ["", "## 5. 이름에 박힌 조각"]
    for one in result["splits"]:
        pieces = " · ".join(f"{size}조각 {count}" for size, count in one["pieces"].items())
        lines.append(f"- {one['column']} (`{one['separator']}` 로 자름): {pieces}")
        for place in one["positions"]:
            top = " · ".join(f"{v} {c}" for v, c in place["top"])
            lines.append(f"  - {_place(place['position'])}: 고유 {place['distinct']} — {top}")
        lines.append("  - 조각 모양과 자리:")
        for shape, places in one["shapes"].items():
            spread = " · ".join(f"{_place(place)} {count}" for place, count in places.items())
            lines.append(f"    - {shape}: {spread}")
    if not result["splits"]:
        lines.append("- 없음")

    lines += ["", "## 6. 고를 값 후보"]
    for one in result["enums"]:
        values = " · ".join(f"{v} {c}" for v, c in one["values"])
        lines.append(f"- {one['column']}({one['distinct']}종): {values}")
    if not result["values_shown"] and result["enums"]:
        lines.append("- (값 이름을 보려면 --values)")

    lines += ["", "## 7. 날짜"]
    for one in result["dates"]:
        notations = " · ".join(f"{v} {c}" for v, c in one.get("notations") or one["formats"])
        other = " · ".join(f"{v} {c}" for v, c in one["not_dates"])
        lines.append(
            f"- {one['column']}: 날짜 {one['dates']}행({notations}"
            + (", 표기가 섞임 — 키트의 date 가 모두 ISO 로 옮긴다" if one.get("mixed") else "")
            + ")"
            + (
                f" · 날짜 아님 {one['not_date_rows']}행 — {other}"
                if one["not_date_rows"]
                else ""
            )
            + (
                f" · 해가 1900~2099 밖 {one['out_of_range']}행(날짜로 안 셈)"
                if one.get("out_of_range")
                else ""
            )
        )
        lines += [f"  - 사람에게: {note}" for note in one.get("ask") or []]
    if not result["dates"]:
        lines.append("- 없음")

    if result["core"]:
        lines += ["", "## 8. 코어 대조"]
        for one in result["core"]:
            rows = one["rows"]
            lines.append(
                f"- {one['column']} → {one['core']}(식별자 {one['core_keys']}개) · {rows}행: "
                f"그대로 {one['exact']}({_ratio(one['exact'], rows):.1%}) · "
                f"대소문자만 다름 {one['case']} · 앞부분만(줄여 씀) {one['shorter']} · "
                f"코어 뒤에 더 붙음 {one['longer']} · 없음 {one['none']}"
                f"({one['none_distinct']}종)"
            )
            if one["none_top"]:
                lines.append(
                    "  - 없는 것: " + " · ".join(f"{v} {c}" for v, c in one["none_top"])
                )
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 코어 식별자
# --------------------------------------------------------------------------


fetch_keys = pipeline.fetch_keys
"""식별자 받기는 `sp_pipeline` 에 한 벌 — 변환기의 참조 대조도 같은 것을 쓴다."""


def core_sources(
    matches: list[str], *, base: Path, server: str, token: str
) -> dict[str, tuple[str, set[str]]]:
    """`열=타입` · `열=@파일` 목록 → 열 → (출처, 식별자들)."""
    out: dict[str, tuple[str, set[str]]] = {}
    for one in matches:
        column, sep, target = one.partition("=")
        column, target = column.strip(), target.strip()
        if not sep or not column or not target:
            raise Stop(f"--match 는 열=타입 또는 열=@파일 이어야 합니다: {one!r}")
        if target.startswith("@"):
            path = (base / target[1:]).resolve()
            out[column] = (path.name, pipeline.read_keys_file(path))
        else:
            if not server or not token:
                raise Stop(
                    "플랫폼에서 코어 식별자를 받으려면 SP_SERVER · SP_TOKEN 이 필요합니다"
                )
            out[column] = (target, fetch_keys(server, token, target))
    return out


def run(
    source: Path,
    *,
    out_dir: Path | None = None,
    show_values: bool = False,
    enum_limit: int = ENUM_LIMIT,
    separator: str = "_",
    matches: list[str] | None = None,
    encoding: str = "auto",
    delimiter: str = ",",
    sheet: str = "",
    server: str = "",
    token: str = "",
) -> tuple[dict[str, Any], str]:
    """조사 · 정의 초안. 엑셀의 시트를 고르면(`sheet`) 결과 파일 이름에 시트가 붙는다 —
    `<이름>-<시트>.profile.json`."""
    table = sp_table.read_table(source, encoding=encoding, delimiter=delimiter, sheet=sheet)
    if not table.rows:
        raise Stop(f"{table.name}: 값이 있는 행이 없습니다")
    core = core_sources(matches or [], base=Path.cwd(), server=server, token=token)
    result = profile(
        table, show_values=show_values, enum_limit=enum_limit, separator=separator, core=core
    )
    found = draft(
        table,
        result,
        # 파일 이름을 영문 slug 로 못 바꾸면 자리 표시 — AI 가 사람과 정한다.
        slug=key_of(sheet or source.stem, 0).replace("col_0", "type_draft"),
        show_values=show_values,
        enum_limit=enum_limit,
    )
    text = render(result) + "\n\n" + render_draft(found)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        # 이름의 시트는 **읽은 시트**(CSV 는 시트가 없어 `sheet` 를 안 본다 — 예전에는 그
        # 값이 검사 없이 이름이 되어 Windows 에서 `01-조사/` 밖에 썼다). 경로 글자는 지우고,
        # 쓰는 자리는 다시 `inside` 로 본다.
        stem = sp_table.survey_stem(source, table.sheet if sheet else "")
        pipeline._write(sp_work.inside(out_dir, f"{stem}.profile.json"), result)
        pipeline._write(sp_work.inside(out_dir, f"{stem}.draft.json"), found)
        sp_work.inside(out_dir, f"{stem}.profile.txt").write_text(
            text + "\n", encoding="utf-8"
        )
    return result, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sp_profile", description=__doc__.split("\n")[0])
    parser.add_argument("source", type=Path, help="원천 표(CSV · 엑셀 .xlsx)")
    parser.add_argument("--out", type=Path, help="결과를 쓸 폴더(<이름>.profile.txt · .json)")
    parser.add_argument(
        "--values", action="store_true", help="고를 값 · 조각 값을 그대로 보인다"
    )
    parser.add_argument("--enum-limit", type=int, default=ENUM_LIMIT)
    parser.add_argument("--separator", default="_", help="이름을 자를 글자(빈 값이면 안 자름)")
    parser.add_argument("--match", action="append", default=[], help="열=타입 또는 열=@파일")
    parser.add_argument("--encoding", default="auto")
    parser.add_argument("--delimiter", default=",")
    parser.add_argument("--sheet", default="", help="엑셀의 시트(비면 첫 보이는 시트)")
    parser.add_argument("--server", default=os.environ.get("SP_SERVER", ""))
    parser.add_argument("--token", default=os.environ.get("SP_TOKEN", ""))
    args = parser.parse_args(argv)
    try:
        result, text = run(
            args.source,
            out_dir=args.out,
            show_values=args.values,
            enum_limit=args.enum_limit,
            separator=args.separator,
            matches=args.match,
            encoding=args.encoding,
            delimiter=args.delimiter,
            sheet=args.sheet,
            server=args.server,
            token=args.token,
        )
    except Stop as stop:
        print(str(stop), file=sys.stderr)
        return 2
    print(text)
    print("\n== 말로 전할 요약 ==\n" + brief(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
