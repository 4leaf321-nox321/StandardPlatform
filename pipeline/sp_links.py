#!/usr/bin/env python3
"""원천 사이 키 후보 — 원천끼리 · 플랫폼의 타입과 **키를 계산으로 견준다**(ADR 0116).

    python sp_links.py <원천…> [--out 01-조사] [--values] [--no-platform] [--types 타입,…]

원천은 파일(CSV · 엑셀)이다. 엑셀은 보이는 시트를 모두 보고, 하나만 보려면 `파일.xlsx#시트`.

「생산실적의 ITEM_CD 가 품목표의 PART_NO 를 가리키나」 를 AI 가 열 이름으로 짐작하면,
이름이 다를 때마다 사람이 엑셀을 열어 눈으로 맞춰 보고, 틀리면 대응을 다 짜고 변환을 돌린
뒤에야 「참조 못 찾음」 으로 드러난다. 여기서는 원천마다 키 열(빈 칸 거의 없이 행마다 다른
열)을 구하고, 열마다 그 키에 든 몫을 센다 — 맞추는 차례는 키트의 참조 대조(`match`)와 같다
(그대로 → 대소문자만 다름 → 앞부분만 → 뒤에 더 붙음). 플랫폼에 닿으면 축 타입의 식별자와도
견준다(기록 타입은 받지 않는다).

**고르지 않는다.** 한 곳에 90% 넘게 맞고, 맞은 값이 3종 넘고, 짧은 숫자가 아닐 때만 「참조
후보」 로 대응 초안을 쓴다. 맞는 곳이 둘 이상이면 「여럿」 으로 둔다 — 플랫폼의 표 추론과
같은 규칙이다(`backend/app/modules/ontology/linking.py`). 확정은 사람이 한다.

두 열이 함께 유일하고 서로 N:M 인 표(BOM)의 두 열이 모두 참조 후보면 「잇는 표 → 관계」 로 보고
관계 종류 · 관계 대응 초안을 낸다 — 그런 표를 타입으로 넣으면 행마다 객체가 생긴다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sp_pipeline as pipeline
import sp_profile
import sp_table
import sp_work

FORMAT = "sp-links/1"
STEM = "원천-사이-키"
"""결과 파일 이름 — `01-조사/원천-사이-키.json · .txt`."""
TABLE_SUFFIXES = (".csv", ".xlsx", ".xlsm")
MAX_SOURCES = 20
"""한 번에 보는 원천(시트) 수 — 넘으면 앞의 것만 보고 그렇다고 적는다."""

#: 판정 — 플랫폼 표 추론(`linking.py`)과 같다.
PROPOSE_SHARE = 0.9
PROPOSE_MIN_VALUES = 3
LIST_SHARE = 0.3
MAX_TARGETS = 3
KEY_BLANK_SHARE = 0.1
"""키 열이 비어도 되는 몫 — 마스터에도 빈 품번 몇 줄은 흔하다."""

#: 플랫폼 타입의 식별자를 받는 한도 — 타입마다 · 모두 합쳐. 넘는 타입은 건너뛰고 적는다
#: (`types` 로 짚으면 한도 없이 받는다).
PLATFORM_TYPE_KEYS = 20_000
PLATFORM_TOTAL_KEYS = 200_000

QUANTITY_HINTS = ("수량", "소요", "개수", "qty", "quantity", "usage", "count")
SAMPLES = 5

_SHORT = re.compile(r"^\d{1,4}$")

Stop = pipeline.Stop


# --------------------------------------------------------------------------
# 원천 · 견줄 키
# --------------------------------------------------------------------------


@dataclass
class Source:
    path: Path
    sheet: str
    """고른 시트 — 결과 이름에 붙는다(엑셀의 첫 보이는 시트는 비워 조사 이름과 맞춘다)."""
    table: sp_table.Table
    columns: list[sp_profile.Column]
    unique: dict[str, Any]

    @property
    def name(self) -> str:
        return (
            f"{self.table.name} 「{self.table.sheet}」"
            if self.table.sheet
            else self.table.name
        )

    @property
    def stem(self) -> str:
        return sp_table.survey_stem(self.path, self.sheet)

    @property
    def rows(self) -> int:
        return len(self.table.rows)


@dataclass
class Target:
    """견줄 식별자 묶음 — 원천의 키 열 하나, 또는 플랫폼 타입 하나."""

    id: int
    kind: str
    """`source` · `platform`."""
    keys: set[str]
    source: Source | None = None
    column: str = ""
    type_slug: str = ""
    type_label: str = ""

    @property
    def label(self) -> str:
        if self.source is not None:
            return f"{self.source.name} · {self.column}"
        return f"플랫폼 {self.type_slug}({self.type_label})"


def read_sources(
    specs: list[str], *, base: Path | None = None
) -> tuple[list[Source], list[str]]:
    """`파일` · `파일.xlsx#시트` 들 → 원천들(엑셀은 시트마다), 건너뛴 것의 말."""
    notes: list[str] = []
    picked: list[tuple[Path, str, bool]] = []
    for spec in specs:
        raw, sep, sheet = spec.partition("#")
        path = Path(raw) if base is None else sp_work.inside(base, raw)
        if not path.is_file():
            raise Stop(f"원천 파일이 없습니다: {raw}")
        sheets = sp_table.visible_sheets(path)
        if sep:
            if path.suffix.lower() not in sp_table.XLSX_SUFFIXES:
                raise Stop(f"시트(#)는 엑셀에만 씁니다: {spec}")
            picked.append((path, sheet, bool(sheets) and sheet == sheets[0]))
        elif sheets:
            picked += [(path, one, index == 0) for index, one in enumerate(sheets)]
        else:
            picked.append((path, "", True))
    if len(picked) > MAX_SOURCES:
        dropped = [f"{path.name}{'#' + sheet if sheet else ''}" for path, sheet, _ in picked]
        notes.append(
            f"원천(시트)이 {len(picked)}개라 앞의 {MAX_SOURCES}개만 봤다 — 뺀 것: "
            + ", ".join(dropped[MAX_SOURCES:])
        )
        picked = picked[:MAX_SOURCES]
    out: list[Source] = []
    for path, sheet, first in picked:
        try:
            table = sp_table.read_table(path, sheet=sheet)
        except Stop as stop:
            notes.append(f"읽지 못해 건너뜀: {path.name} {sheet} — {stop}")
            continue
        if not table.rows:
            notes.append(f"값이 있는 행이 없어 건너뜀: {path.name} {sheet}".rstrip())
            continue
        columns = sp_profile.columns_of(table)
        out.append(
            Source(
                path=path,
                sheet="" if first else sheet,
                table=table,
                columns=columns,
                unique=sp_profile.uniqueness(columns, len(table.rows)),
            )
        )
    return out, notes


def _short_share(values: set[str] | Counter[str]) -> float:
    return sum(1 for one in values if _SHORT.match(one)) / max(len(values), 1)


def key_columns(source: Source) -> list[sp_profile.Column]:
    """원천의 키 열 — 채운 값이 모두 다르고, 빈 칸이 10% 이하이며, 3종 넘고, 날짜 · 짧은 숫자
    (줄 번호 · 수량)가 아닌 열. 다른 열이 이것을 가리킬 수 있다."""
    total = source.rows
    return [
        one
        for one in source.columns
        if one.distinct == one.filled
        and one.distinct >= PROPOSE_MIN_VALUES
        and one.blank <= KEY_BLANK_SHARE * total
        and one.dates < sp_profile.DATE_SHARE * max(one.filled, 1)
        and _short_share(one.counts) < 0.5
    ]


def platform_targets(
    server: str, token: str, wanted: list[str]
) -> tuple[list[Target], dict[str, Any]]:
    """플랫폼의 축 타입마다 식별자. 기록 타입 · 식별자 안 쓰는 타입 · 빈 타입은 받지 않고,
    한도를 넘는 타입은 건너뛰고 적는다 — `wanted` 로 짚은 타입은 한도 없이 받는다."""
    schema = pipeline.platform_schema(server, token)
    types = schema.get("types") or []
    known = {str(one.get("slug")): one for one in types}
    info: dict[str, Any] = {"compared": [], "skipped": [], "missing": []}
    info["missing"] = [one for one in wanted if one not in known]
    out: list[Target] = []
    budget = PLATFORM_TOTAL_KEYS
    logs = 0
    for one in types:
        slug = str(one.get("slug"))
        count = int(one.get("object_count") or 0)
        if wanted and slug not in wanted:
            continue
        if not wanted and one.get("usage") == "log":
            logs += 1
            continue
        if one.get("key_policy") == "none" or count == 0:
            continue
        if not wanted and (count > PLATFORM_TYPE_KEYS or count > budget):
            info["skipped"].append(
                f"{slug}(객체 {count:,}개 — 많아 건너뜀, types 로 짚으면 센다)"
            )
            continue
        keys = pipeline.fetch_keys(server, token, slug)
        budget -= len(keys)
        if not keys:
            continue
        out.append(
            Target(
                # 번호는 `links` 가 다시 매긴다.
                id=len(out),
                kind="platform",
                keys=keys,
                type_slug=slug,
                type_label=str(one.get("label") or slug),
            )
        )
        info["compared"].append(slug)
    if logs:
        info["skipped"].append(f"기록 타입 {logs}개(가리키는 쪽이라 견주지 않는다)")
    return out, info


# --------------------------------------------------------------------------
# 세기 — 값 하나를 모든 키 묶음에 한 번에 댄다
# --------------------------------------------------------------------------


class Index:
    """식별자 → 그 식별자를 가진 묶음들. 열마다 묶음마다 다시 훑으면 원천 셋 · 타입 백 개에서
    수천만 번을 센다 — 값마다 한 번 찾는다."""

    def __init__(self, targets: list[Target]) -> None:
        self.exact: dict[str, set[int]] = defaultdict(set)
        self.upper: dict[str, set[int]] = defaultdict(set)
        self.fronts: dict[str, set[int]] = defaultdict(set)
        for target in targets:
            for key in target.keys:
                self.exact[key].add(target.id)
                self.upper[key.upper()].add(target.id)
                for index, char in enumerate(key):
                    if index and char in sp_profile.BOUNDARIES:
                        self.fronts[key[:index].upper()].add(target.id)

    def classify(self, value: str) -> dict[int, str]:
        """묶음 → `exact` · `case` · `shorter` · `longer`(맞은 묶음만). 차례는
        `sp_profile.KeySet.kind` 와 같다."""
        out: dict[int, str] = dict.fromkeys(self.exact.get(value, ()), "exact")
        upper = value.upper()
        for one in self.upper.get(upper, ()):
            out.setdefault(one, "case")
        for one in self.fronts.get(upper, ()):
            out.setdefault(one, "shorter")
        for index, char in enumerate(upper):
            if index and char in sp_profile.BOUNDARIES:
                for one in self.upper.get(upper[:index], ()):
                    out.setdefault(one, "longer")
        return out


@dataclass
class Hit:
    target: Target
    rows: int
    tally: Counter[str] = field(default_factory=Counter)
    matched: set[str] = field(default_factory=set)
    """그대로 · 대소문자만 다르게 맞은 서로 다른 값."""
    fronted: set[str] = field(default_factory=set)
    """앞부분만 맞은 값."""
    tailed: set[str] = field(default_factory=set)
    """뒤에 더 붙은 값."""

    @property
    def share(self) -> float:
        return (self.tally["exact"] + self.tally["case"]) / max(self.rows, 1)

    @property
    def share_any(self) -> float:
        return sum(self.tally.values()) / max(self.rows, 1)

    @property
    def short(self) -> bool:
        """맞은 값이 모두 짧은 숫자 — 우연히 맞았을 수 있다."""
        return bool(self.matched) and _short_share(self.matched) == 1.0

    def strong(self) -> bool:
        return (
            self.share >= PROPOSE_SHARE
            and len(self.matched) >= PROPOSE_MIN_VALUES
            and not self.short
        )

    def front(self) -> bool:
        both = self.tally["exact"] + self.tally["case"] + self.tally["shorter"]
        return (
            self.tally["shorter"] > 0
            and both >= PROPOSE_SHARE * self.rows
            and len(self.matched | self.fronted) >= PROPOSE_MIN_VALUES
            and not self.short
        )

    def tail(self) -> bool:
        both = self.tally["exact"] + self.tally["case"] + self.tally["longer"]
        return (
            self.tally["longer"] > 0
            and both >= PROPOSE_SHARE * self.rows
            and len(self.matched | self.tailed) >= PROPOSE_MIN_VALUES
        )


def _eligible(column: sp_profile.Column) -> bool:
    """가리킬 법한 열 — 글 · 코드 · 정수. 날짜 · 소수 · 긴 글 · 종류가 둘 이하인 열은
    아니다."""
    if column.filled == 0 or column.distinct < PROPOSE_MIN_VALUES:
        return False
    if column.dates >= sp_profile.DATE_SHARE * column.filled:
        return False
    values = list(column.counts)
    if all(sp_profile._NUMERIC.match(one.replace(",", "")) for one in values) and any(
        "." in one for one in values
    ):
        return False
    return (
        sum(len(one) * count for one, count in column.counts.items()) / max(column.filled, 1)
        < sp_profile.LONG_TEXT
    )


def measure(
    column: sp_profile.Column, index: Index, targets: dict[int, Target], skip: int | None
) -> list[Hit]:
    """열 하나를 모든 묶음에 — 많이 맞은 차례로."""
    hits: dict[int, Hit] = {}
    for value, count in column.counts.items():
        for target_id, kind in index.classify(value).items():
            if target_id == skip:
                continue
            hit = hits.get(target_id)
            if hit is None:
                hit = hits[target_id] = Hit(targets[target_id], column.filled)
            hit.tally[kind] += count
            if kind in ("exact", "case"):
                hit.matched.add(value)
            elif kind == "shorter":
                hit.fronted.add(value)
            else:
                hit.tailed.add(value)
    return sorted(hits.values(), key=lambda one: (-one.share, -one.share_any, one.target.id))


# --------------------------------------------------------------------------
# 판정 · 초안
# --------------------------------------------------------------------------


@dataclass
class Found:
    source: Source
    column: sp_profile.Column
    own_key: bool
    hits: list[Hit]
    state: str = ""
    """`참조` · `앞부분` · `뒤에 더 붙음` · `여럿` · `일부` · `짧은 숫자` · `못 찾음`."""
    chosen: Hit | None = None
    same_as: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _classes(found: list[Found], targets: list[Target]) -> dict[int, int]:
    """같은 키 묶음끼리 — 원천의 키 열이 플랫폼 타입에 90% 넘게 들면(이미 넣은 것) 그
    타입으로, 두 원천의 키 열이 서로 90% 넘게 들면 하나로 본다. 그런 둘에 함께 맞는 열은
    「여럿」 이 아니다. 대표는 플랫폼 타입, 없으면 먼저 나온 원천."""
    rep = {one.id: one.id for one in targets}

    def root(node: int) -> int:
        while rep[node] != node:
            node = rep[node]
        return node

    def rank(node: int) -> tuple[bool, int]:
        # 플랫폼 타입이 대표 — 그다음은 먼저 나온 것.
        return targets[node].kind != "platform", node

    by_column = {(id(one.source), one.column.name): one for one in found}
    strong: dict[int, set[int]] = {}
    for target in targets:
        mine = by_column.get((id(target.source), target.column)) if target.source else None
        if mine is not None:
            strong[target.id] = {hit.target.id for hit in mine.hits if hit.strong()}
    for target_id, others in strong.items():
        for other_id in others:
            mutual = targets[other_id].kind == "platform" or target_id in strong.get(
                other_id, ()
            )
            a, b = root(target_id), root(other_id)
            if mutual and a != b:
                keep, drop = sorted((a, b), key=rank)
                rep[drop] = keep
    return {node: root(node) for node in rep}


def judge(one: Found, classes: dict[int, int]) -> None:
    strong = [hit for hit in one.hits if hit.strong()]
    groups: dict[int, list[Hit]] = defaultdict(list)
    for hit in strong:
        groups[classes[hit.target.id]].append(hit)
    if len(groups) == 1:
        (members,) = groups.values()
        lead_id = next(iter(groups))
        lead = next((hit for hit in members if hit.target.id == lead_id), members[0])
        one.state, one.chosen = "참조", lead
        one.same_as = [hit.target.label for hit in members if hit is not lead]
        if one.same_as:
            one.notes.append(
                "같은 키를 가진 곳: "
                + ", ".join(one.same_as)
                + f" — {lead.target.label} 를 가리키게 적었다"
            )
        return
    if len(groups) > 1:
        one.state = "여럿"
        one.notes.append(
            "90% 넘게 맞는 곳이 둘 이상이다 — 고르지 않았다. 어느 것을 가리키는지 묻는다"
        )
        return
    fronts = [hit for hit in one.hits if hit.front()]
    if len({classes[hit.target.id] for hit in fronts}) == 1:
        one.state, one.chosen = "앞부분", fronts[0]
        one.notes.append(
            "원천 값이 키의 앞부분만 적은 것이 있다(줄여 씀) — 대응에 prefix 를 켜면 앞부분이 "
            "하나뿐인 키로 맞춘다(둘 이상이면 고르지 않는다)"
        )
        return
    tails = [hit for hit in one.hits if hit.tail()]
    if len({classes[hit.target.id] for hit in tails}) == 1:
        one.state, one.chosen = "뒤에 더 붙음", tails[0]
        one.notes.append(
            "원천 값 뒤에 조각이 더 붙은 것이 있다(차수 · 지역 등) — 해석기(parsers)로 "
            "앞 조각을 떼어 키로 쓸지 묻는다"
        )
        return
    if any(hit.share >= PROPOSE_SHARE and hit.short for hit in one.hits):
        one.state = "짧은 숫자"
        one.notes.append("맞은 값이 모두 짧은 숫자다 — 우연히 맞았을 수 있어 제안하지 않는다")
        return
    if one.hits and one.hits[0].share_any >= LIST_SHARE:
        one.state = "일부"
        one.notes.append(
            "일부만 맞는다 — 코드 체계가 다르거나 원천이 서로 다른 때의 것일 수 있다"
        )
        return
    # 자기 원천의 키 · 줄 번호는 아무것도 안 가리키는 것이 보통이다 — 말하지 않는다.
    if (
        not one.own_key
        and sp_profile._hinted(one.column.name, sp_profile.KEY_HINTS)
        and _short_share(one.column.counts) < 0.5
    ):
        one.state = "못 찾음"
        one.notes.append(
            "식별자 같은 이름인데 어느 키에도 30% 넘게 맞지 않는다 — 가리키는 원천이 이 "
            "폴더에 없거나 다른 코드 체계일 수 있다"
        )


def _keys_file(target: Target) -> str:
    assert target.source is not None
    return f"{target.source.stem}.{sp_work.name_part(target.column, '열')}.keys.txt"


def field_draft(column: str, hit: Hit, *, prefix: bool) -> dict[str, Any]:
    """대응 파일의 칸 하나 — 참조 대조(`match`)로. 원천의 키를 가리키면 식별자 파일
    (`01-조사/<원천>.<열>.keys.txt`)을, 플랫폼 타입이면 그 slug 를 `keys` 에."""
    target = hit.target
    keys = (
        target.type_slug if target.kind == "platform" else f"@../01-조사/{_keys_file(target)}"
    )
    match: dict[str, Any] = {"keys": keys}
    if prefix:
        match["prefix"] = True
    return {"column": column, "match": match}


def _draft(one: Found, index: int) -> dict[str, Any] | None:
    hit = one.chosen
    if hit is None or one.state not in ("참조", "앞부분"):
        return None
    target = hit.target
    name = one.column.name
    if one.own_key:
        # 자기 원천의 키가 다른 곳의 키다 — 가리키는 것이 아니라 **같은 것**이다.
        return {
            "same_entity": target.label,
            "type_key": (
                {"type_slug": target.type_slug, "key": {"column": name}}
                if target.kind == "platform"
                else None
            ),
        }
    prop: dict[str, Any] = {
        "key": sp_profile.key_of(name, index),
        "label": name,
        "data_type": "object_ref",
        "ref_type_slug": target.type_slug or None,
    }
    if target.kind == "source":
        prop["_ref_source"] = target.label
    return {"property": prop, "field": field_draft(name, hit, prefix=one.state == "앞부분")}


def _bridge(
    source: Source, found: dict[str, Found], *, show_values: bool, number: int
) -> dict[str, Any]:
    """잇는 표 → 관계 종류 · 관계 대응 초안. 두 끝이 모두 참조 후보일 때만 초안을 쓴다."""
    bridge = source.unique["bridge"]
    a, b = bridge["src"], bridge["dst"]
    ends = {name: found.get(name) for name in (a, b)}
    out: dict[str, Any] = {
        "source": source.name,
        "src": a,
        "dst": b,
        "edge_fields": bridge["edge_fields"],
        "notes": [],
    }
    loose = [
        name
        for name, one in ends.items()
        if one is None or one.state not in ("참조", "앞부분")
    ]
    if loose:
        out["state"] = "확인 필요"
        out["notes"].append(
            "두 열이 함께 유일하고 서로 N:M 이지만 "
            + ", ".join(f"「{name}」" for name in loose)
            + " 이(가) 어느 키에도 맞지 않는다 — 가리키는 원천을 더하거나 사람에게 묻는다"
        )
        return out
    src, dst = ends[a], ends[b]
    assert src is not None and dst is not None and src.chosen and dst.chosen
    slug = "rel_draft" if number == 1 else f"rel_draft_{number}"
    values = {
        name: [row[name].strip() for _, row in source.table.rows]
        for name in bridge["edge_fields"]
    }
    properties: list[dict[str, Any]] = []
    fields: dict[str, Any] = {}
    texts: list[str] = []
    order = {one.name: index for index, one in enumerate(source.columns, start=1)}
    # 엑셀 표시 형식(셀에는 숫자만) — 정의 초안과 같이 넘긴다. 안 넘기던 때는 「사용량(%)」
    # % 서식 칸(셀 0.25)을 배율 없이 단위 % 로 초안해 0.25% 로 들어갔다(0.4.124 점검).
    layout = source.table.layout
    for name in bridge["edge_fields"]:
        guess = sp_profile._guess(
            name,
            values[name],
            show_values=show_values,
            enum_limit=sp_profile.ENUM_LIMIT,
            format_unit=(layout.get("format_units") or {}).get(name, ""),
            percent=name in (layout.get("percent") or []),
            format_divisor=(layout.get("format_divisors") or {}).get(name, 1),
        )
        key = sp_profile.key_of(name, order[name])
        properties.append({"key": key, **guess})
        fields[key] = {"column": name}
        if guess["data_type"] in ("text", "text_long"):
            texts.append(name)
    relation_type: dict[str, Any] = {
        "slug": slug,
        "label": "",
        "inverse_label": "",
        "src_type_slugs": [src.chosen.target.type_slug or None],
        "dst_type_slugs": [dst.chosen.target.type_slug or None],
        "properties": properties,
    }
    quantity = next(
        (
            one["key"]
            for one in properties
            if one["data_type"] == "number"
            and sp_profile._hinted(one["label"], QUANTITY_HINTS)
        ),
        None,
    )
    if quantity:
        relation_type["quantity_key"] = quantity
    src_slug = src.chosen.target.type_slug or "type_draft"
    mapping: dict[str, Any] = {
        "format": "sp-table/1",
        "title": f"{source.name} — 잇는 표",
        "relations": [
            {
                "relation": slug,
                "type_slug": src_slug,
                "src": field_draft(a, src.chosen, prefix=src.state == "앞부분"),
                "dst": field_draft(b, dst.chosen, prefix=dst.state == "앞부분"),
                **({"properties": fields} if fields else {}),
            }
        ],
    }
    if source.table.sheet:
        mapping["source"] = {"sheet": source.table.sheet}
    todo = [f"관계 종류의 slug({slug}) · 이름 · 거꾸로 부르는 이름을 사람과 정한다"]
    pointed = list(
        dict.fromkeys(
            one.chosen.target.label
            for one in (src, dst)
            if one.chosen is not None and one.chosen.target.kind == "source"
        )
    )
    for label in pointed:
        todo.append(
            f"{label} 를 넣을 타입의 slug 를 관계 종류의 src_type_slugs · dst_type_slugs 와 "
            "대응의 type_slug(앞 끝의 타입)에 적고, 그 원천을 먼저 넣는다"
        )
    out.update(
        state="관계 후보",
        relation_type=relation_type,
        mapping=mapping,
        todo=todo,
    )
    out["notes"].append(
        f"한 행이 「{a} 하나에 {b} 하나가 붙는다」 는 기록이다 — 타입으로 넣으면 행마다 "
        "객체가 생긴다. 관계(앞 → 뒤)와 선의 칸으로 넣을지 사람과 정한다"
    )
    if texts:
        out["notes"].append(
            "선의 칸으로 두기 어려운 글 칸: "
            + ", ".join(texts)
            + " — 행마다 다른 설명이면 이 표가 타입일 수도 있다"
        )
    return out


# --------------------------------------------------------------------------
# 한 번에
# --------------------------------------------------------------------------


def links(
    sources: list[Source],
    *,
    platform: list[Target] | None = None,
    platform_info: dict[str, Any] | None = None,
    show_values: bool = False,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    """원천들(과 플랫폼 타입들)의 키를 견준 결과(JSON 으로 저장할 수 있는 dict)."""
    show = (lambda value: value) if show_values else sp_table.mask
    targets: list[Target] = []
    keys_of: dict[int, list[str]] = {}
    for source in sources:
        names = []
        for column in key_columns(source):
            targets.append(
                Target(
                    id=len(targets),
                    kind="source",
                    keys=set(column.counts),
                    source=source,
                    column=column.name,
                )
            )
            names.append(column.name)
        keys_of[id(source)] = names
    for one in platform or []:
        targets.append(
            Target(
                id=len(targets),
                kind="platform",
                keys=one.keys,
                type_slug=one.type_slug,
                type_label=one.type_label,
            )
        )
    by_id = {one.id: one for one in targets}
    own = {(id(one.source), one.column): one.id for one in targets if one.source is not None}
    index = Index(targets)
    found: list[Found] = []
    for source in sources:
        for column in source.columns:
            if not _eligible(column):
                continue
            mine = own.get((id(source), column.name))
            hits = measure(column, index, by_id, mine)
            found.append(Found(source, column, mine is not None, hits))
    classes = _classes(found, targets)
    for one in found:
        judge(one, classes)

    columns_out: list[dict[str, Any]] = []
    for one in found:
        if not one.state:
            continue
        shown_hits = [hit for hit in one.hits if hit.share_any >= LIST_SHARE][:MAX_TARGETS]
        if not shown_hits and one.hits:
            shown_hits = one.hits[:1]
        hits_out = []
        for hit in shown_hits:
            missing: Counter[str] = Counter()
            for value, count in one.column.counts.items():
                if hit.target.id not in index.classify(value):
                    missing[show(value)] += count
            hits_out.append(
                {
                    "target": hit.target.label,
                    "kind": hit.target.kind,
                    **({"type_slug": hit.target.type_slug} if hit.target.type_slug else {}),
                    "rows": hit.rows,
                    **{
                        name: hit.tally[name]
                        for name in ("exact", "case", "shorter", "longer")
                    },
                    "none": hit.rows - sum(hit.tally.values()),
                    "matched_values": len(hit.matched),
                    "share": round(hit.share, 4),
                    "short": hit.short,
                    "none_top": [
                        [value, count] for value, count in missing.most_common(SAMPLES)
                    ],
                }
            )
        order = next(
            index
            for index, column in enumerate(one.source.columns, start=1)
            if column is one.column
        )
        draft = _draft(one, order)
        if one.own_key and one.state in ("참조", "앞부분") and one.chosen is not None:
            one.notes.append(
                f"이 열은 {one.source.name} 의 키다 — 이 원천이 {one.chosen.target.label} 와 "
                "같은 것(그 타입에 칸을 더하거나 같은 것을 두 원천이 나눠 가진 것)일 수 있다. "
                "새 타입을 만들지 말지 사람과 정한다"
            )
        columns_out.append(
            {
                "source": one.source.name,
                "column": one.column.name,
                "rows": one.column.filled,
                "distinct": one.column.distinct,
                "own_key": one.own_key,
                "state": one.state,
                "chosen": one.chosen.target.label if one.chosen else None,
                "same_as": one.same_as,
                "targets": hits_out,
                "notes": one.notes,
                **({"draft": draft} if draft else {}),
            }
        )

    by_source: dict[int, dict[str, Found]] = defaultdict(dict)
    for one in found:
        by_source[id(one.source)][one.column.name] = one
    bridges = [
        _bridge(source, by_source[id(source)], show_values=show_values, number=number)
        for number, source in enumerate(
            (one for one in sources if one.unique["bridge"]), start=1
        )
    ]
    used: set[int] = set()
    for one in found:
        if (
            one.chosen
            and one.chosen.target.kind == "source"
            and one.state in ("참조", "앞부분")
        ):
            used.add(one.chosen.target.id)
    return {
        "format": FORMAT,
        "values_shown": show_values,
        "sources": [
            {
                "name": source.name,
                "rows": source.rows,
                "sha256": source.table.sha256,
                "key_columns": keys_of[id(source)],
                **({"bridge": source.unique["bridge"]} if source.unique["bridge"] else {}),
            }
            for source in sources
        ],
        "platform": platform_info or {"compared": [], "skipped": [], "missing": []},
        "columns": columns_out,
        "bridges": bridges,
        "keys_files": {
            _keys_file(by_id[one]): sorted(by_id[one].keys) for one in sorted(used)
        },
        "notes": notes or [],
    }


# --------------------------------------------------------------------------
# 사람이 읽는 것
# --------------------------------------------------------------------------


def _pct(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "0%"


def render(result: dict[str, Any]) -> str:
    platform = result["platform"]
    lines = [
        f"원천 {len(result['sources'])}개"
        + (
            f" · 플랫폼 타입 {len(platform['compared'])}개와 견줌"
            if platform.get("compared")
            else ""
        ),
        "값: "
        + ("그대로" if result["values_shown"] else "가린 패턴(A 영문 · 9 숫자 · 가 한글)"),
    ]
    lines += [f"- {one}" for one in result["notes"]]
    if platform.get("note"):
        lines.append(f"- {platform['note']}")
    if platform.get("skipped"):
        lines.append("- 견주지 않은 플랫폼 타입: " + ", ".join(platform["skipped"]))
    if platform.get("missing"):
        lines.append("- 플랫폼에 없는 타입: " + ", ".join(platform["missing"]))

    lines += ["", "## 1. 원천과 키 열"]
    for one in result["sources"]:
        keys = ", ".join(one["key_columns"]) or "없음"
        lines.append(f"- {one['name']} · {one['rows']:,}행 — 키 열: {keys}")

    lines += ["", "## 2. 열이 가리키는 곳"]
    for one in result["columns"]:
        head = f"- {one['source']} · {one['column']}: **{one['state']}**"
        if one["chosen"]:
            head += f" → {one['chosen']}"
        lines.append(head)
        for hit in one["targets"]:
            rows = hit["rows"]
            parts = [
                f"그대로 {_pct(hit['exact'], rows)}",
                f"대소문자만 {_pct(hit['case'], rows)}",
            ]
            if hit["shorter"]:
                parts.append(f"앞부분만 {_pct(hit['shorter'], rows)}")
            if hit["longer"]:
                parts.append(f"뒤에 더 붙음 {_pct(hit['longer'], rows)}")
            parts.append(f"없음 {_pct(hit['none'], rows)}")
            line = f"  - {hit['target']}: " + " · ".join(parts)
            line += f" · 맞은 값 {hit['matched_values']:,}종"
            if hit["none_top"]:
                line += " — 없는 것: " + " · ".join(f"{v} {c}" for v, c in hit["none_top"][:3])
            lines.append(line)
        lines += [f"  - {note}" for note in one["notes"]]
        draft = one.get("draft") or {}
        if draft.get("field"):
            lines.append("  - 대응 초안: " + json.dumps(draft["field"], ensure_ascii=False))
    if not result["columns"]:
        lines.append("- 서로 가리키는 열을 찾지 못했다")

    lines += ["", "## 3. 잇는 표"]
    for one in result["bridges"]:
        lines.append(f"- {one['source']}: {one['src']} → {one['dst']} — **{one['state']}**")
        if one.get("edge_fields"):
            lines.append("  - 선의 칸 후보: " + ", ".join(one["edge_fields"]))
        lines += [f"  - {note}" for note in one["notes"]]
        lines += [f"  - 할 일: {todo}" for todo in one.get("todo") or []]
    if not result["bridges"]:
        lines.append("- 없음")
    return "\n".join(lines)


def brief(result: dict[str, Any]) -> str:
    """말로 전할 몇 줄 — 수와 열 이름뿐이다."""
    states = Counter(one["state"] for one in result["columns"])
    lines = [
        f"원천 {len(result['sources'])}개 · 플랫폼 타입 "
        f"{len(result['platform'].get('compared') or [])}개와 견줌"
    ]
    for one in result["columns"]:
        if one["state"] in ("참조", "앞부분", "여럿"):
            share = one["targets"][0]["share"] if one["targets"] else 0
            lines.append(
                f"{one['source']} · {one['column']} → {one['chosen'] or '여럿'}"
                f" ({one['state']}, {share:.0%})"
            )
    rest = {state: n for state, n in states.items() if state not in ("참조", "앞부분", "여럿")}
    if rest:
        lines.append("그 밖: " + " · ".join(f"{state} {n}" for state, n in rest.items()))
    for one in result["bridges"]:
        lines.append(f"잇는 표 {one['source']}: {one['src']}→{one['dst']} ({one['state']})")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 실행
# --------------------------------------------------------------------------


def run(
    specs: list[str],
    *,
    out_dir: Path | None = None,
    show_values: bool = False,
    server: str = "",
    token: str = "",
    types: list[str] | None = None,
    base: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """원천들을 읽어 견주고, `out_dir` 이 있으면 `원천-사이-키.json · .txt` 와 초안이 가리키는
    식별자 파일(`<원천>.<열>.keys.txt`)을 쓴다."""
    sources, notes = read_sources(specs, base=base)
    if not sources:
        raise Stop("견줄 원천이 없습니다 — 값이 있는 표(CSV · 엑셀)를 주세요")
    platform: list[Target] = []
    info: dict[str, Any] = {"compared": [], "skipped": [], "missing": []}
    if server and token:
        try:
            platform, info = platform_targets(server, token, list(types or []))
        except Stop as stop:
            info["note"] = f"플랫폼에 닿지 않아 원천끼리만 견줬다 — {stop}"
    else:
        info["note"] = "플랫폼이 정해지지 않아 원천끼리만 견줬다"
    if len(sources) < 2 and not platform:
        notes.append("원천이 하나뿐이고 플랫폼과도 견주지 못했다 — 자기 안의 참조만 본다")
    result = links(
        sources, platform=platform, platform_info=info, show_values=show_values, notes=notes
    )
    text = render(result)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        files = result.pop("keys_files")
        for name, keys in files.items():
            sp_work.inside(out_dir, name).write_text("\n".join(keys) + "\n", encoding="utf-8")
        result["keys_files"] = sorted(files)
        pipeline._write(sp_work.inside(out_dir, f"{STEM}.json"), result)
        sp_work.inside(out_dir, f"{STEM}.txt").write_text(text + "\n", encoding="utf-8")
    else:
        result["keys_files"] = sorted(result["keys_files"])
    return result, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sp_links", description=__doc__.split("\n")[0])
    parser.add_argument(
        "sources", nargs="+", help="원천 표(CSV · 엑셀, 시트는 파일.xlsx#시트)"
    )
    parser.add_argument("--out", type=Path, help="결과를 쓸 폴더(원천-사이-키.json · .txt)")
    parser.add_argument("--values", action="store_true", help="못 맞춘 값을 그대로 보인다")
    parser.add_argument("--no-platform", action="store_true", help="플랫폼과 견주지 않는다")
    parser.add_argument(
        "--types", default="", help="견줄 플랫폼 타입(쉼표) — 한도 없이 받는다"
    )
    parser.add_argument("--server", default=os.environ.get("SP_SERVER", ""))
    parser.add_argument("--token", default=os.environ.get("SP_TOKEN", ""))
    args = parser.parse_args(argv)
    try:
        result, text = run(
            args.sources,
            out_dir=args.out,
            show_values=args.values,
            server="" if args.no_platform else args.server,
            token="" if args.no_platform else args.token,
            types=[one.strip() for one in args.types.split(",") if one.strip()],
        )
    except Stop as stop:
        print(str(stop), file=sys.stderr)
        return 2
    print(text)
    print("\n== 말로 전할 요약 ==\n" + brief(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
