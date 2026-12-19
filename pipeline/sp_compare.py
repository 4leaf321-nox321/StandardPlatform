"""정답 실행과 새 실행을 견준다 — AI 추출이 나아졌나(ADR 0114).

지시문 · 규약 · 모델을 바꾸면 추출이 나아졌는지 「나아 보인다」 말고는 알 길이 없었다.
미리 보기는 플랫폼에 있는 것과 견줘 「그대로 · 고침 · 새로」 만 말하고, **빠진 행**(새 실행이
못 뽑은 것)은 계획에 뜨지 않는다. 그래서 사람이 줄마다 확정한 실행(**정답 판**)을 두고,
같은 원천에서 새로 뽑은 실행을 견준다.

    python sp_pipeline.py compare <정답 실행> <새 실행>
    python sp_pipeline.py compare <정답 실행> <새 실행> --json

줄은 **플랫폼 계획과 같은 규칙**으로 맞춘다 — `id` 가 있으면 id, 아니면 식별자(`key`, 그다음
옛 식별자 `renamed_from` · `previous_keys`). 식별자 · 옛 식별자 · 관계의 끝과 종류는
플랫폼처럼 **글자 그대로**(앞뒤 공백만 뗀다 — id 는 uuid 로 읽는다) 맞추고, 대소문자 ·
공백만 다른 것은 맞춤이 아니라 「대소문자만 다름」 으로 따로 센다(적용하면 새 객체가 되거나
끝을 못 찾는다). 식별자가 없는 행(문서에서 뽑아 번호를 플랫폼이 붙이는 타입)만
이름(`label`)으로 맞추고 그 수를 따로 센다. 값은 모양을 맞춰 견준다 — 날짜는 표기가 달라도
같은 날이면 같고(`2024.03.05` = `2024-03-05`, 플랫폼과 같은 판정), 수는 `1` = `1.0`, 여러 값
칸 · 별칭은 차례를 안 보고, 글자는 공백 · 대소문자를 안 본다. 참조 칸(정의의 `object_ref`)은
상대의 식별자라 관계 끝처럼 글자 그대로 견준다.

**플랫폼에 묻지 않는다** — 두 폴더만 읽는다. 정답 판은 그룹 작업 폴더에 두고 어디서나 돌린다.
표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sp_pipeline as pipeline
import sp_table

#: 행을 가리키는 칸 — 견줄 값이 아니다.
IDENTITY_KEYS = frozenset({"id", "key", "renamed_from", "previous_keys"})
#: 확신도 구간 — 키트 규약(`_confidence`: 원문 0.9+ · 표 · 그림 0.7~0.9 · 0.7 미만은 미해결).
BANDS = (("0.9 이상", 0.9), ("0.7~0.9", 0.7), ("0.7 미만", 0.0))
NO_CONFIDENCE = "적지 않음"
#: 보고에 보이는 행 이름 수 — 나머지는 수로만.
SAMPLE = 10
#: 수로 견줄 글 — 옮기기와 같은 꼴(`sp_table._NUMBER` — 플랫폼처럼 세 자리 묶음 쉼표만 · 지수).
#: 쉼표를 자리와 상관없이 지우던 때는 「1,5」 와 15 를 같은 값으로, 「1.11e-05」 와 그 수를
#: 다른 값으로 셌다(0.4.124 점검).
_NUMBER = re.compile("^" + sp_table._NUMBER + "$")
_SPACES = re.compile(r"\s+")


def _text(value: Any) -> str:
    return _SPACES.sub(" ", str(value)).strip().casefold()


def _ident(value: Any) -> str:
    """식별자 · 관계 끝을 맞출 글 — **앞뒤 공백만 뗀다**(플랫폼 `normalize_key` 와 같다).

    플랫폼은 식별자 · 끝을 글자 그대로 찾는다. 대소문자 · 겹친 공백까지 무시해(`_text`)
    맞추던 때는 정답 「SM-A1」 과 새 실행 「sm-a1」 을 같은 줄로, 「sm-a1 → sm-b2」 를
    「SM-A1 → SM-B2」 와 같은 선으로 세어 — 적용하면 객체가 겹쳐 생기고 끝을 못 찾는 회귀가
    재현율 100% 로 보였다(0.4.124 점검)."""
    return str(value).strip()


def _id(value: Any) -> str:
    """행의 `id` — 플랫폼은 uuid 로 읽는다(대소문자 · 묶음표가 달라도 같은 uuid)."""
    text = str(value).strip()
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return text


def _value(key: str, value: Any, *, exact: bool = False) -> Any:
    """견줄 모양 — 같은 뜻이면 같은 값이 되게. `exact` 면 참조 칸 — 상대의 식별자라 글자
    그대로(앞뒤 공백만 뗀다)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if exact and not isinstance(value, dict):
        if isinstance(value, list | tuple | set):
            parts = {_value(key, one, exact=True) for one in value}
            parts.discard(None)
            return frozenset(parts) or None
        return _ident(value) or None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, list | tuple | set):
        # 여러 값은 차례를 안 본다. 안에 묶음이 있으면 그 글자 그대로.
        if any(isinstance(one, dict | list) for one in value):
            return frozenset(
                json.dumps(one, ensure_ascii=False, sort_keys=True) for one in value
            )
        parts = {_value(key, one) for one in value}
        parts.discard(None)
        return frozenset(parts) or None
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    if not text:
        return None
    if key == "aliases":
        # 별칭은 「A;B」 글자로도 배열로도 온다.
        return _value(key, [one for one in text.split(";") if one.strip()])
    found = sp_table.date_notation(text)
    if found:
        return found[0]
    if _NUMBER.match(text):
        return float(text.replace(",", ""))
    return _text(text)


def _band(row: dict[str, Any]) -> str:
    raw = row.get("_confidence")
    if not isinstance(raw, int | float) or isinstance(raw, bool):
        return NO_CONFIDENCE
    for name, floor in BANDS:
        if raw >= floor:
            return name
    return BANDS[-1][0]


def _name(row: dict[str, Any]) -> str:
    return str(row.get("key") or row.get("label") or row.get("id") or "?").strip()


def _identities(row: dict[str, Any], *, loose: bool = False) -> list[tuple[str, str]]:
    """행을 가리키는 것 — `id` · 식별자 · 옛 식별자. 기본은 플랫폼처럼 글자 그대로, `loose` 면
    대소문자 · 공백을 무시한 것(「대소문자만 다름」 을 가릴 때)."""
    norm: Callable[[Any], str] = _text if loose else _ident
    out: list[tuple[str, str]] = []
    if row.get("id"):
        out.append(("id", _text(row["id"]) if loose else _id(row["id"])))
    if row.get("key"):
        out.append(("key", norm(row["key"])))
    olds = [row.get("renamed_from"), *(row.get("previous_keys") or [])]
    out.extend(("key", norm(one)) for one in olds if isinstance(one, str) and one.strip())
    return out


@dataclass
class FieldTally:
    same: int = 0
    different: int = 0
    missing: int = 0
    """정답에 값이 있는데 새 실행에 없다."""
    extra: int = 0
    """정답은 비었는데 새 실행이 값을 적었다."""

    @property
    def seen(self) -> int:
        return self.same + self.different + self.missing + self.extra


@dataclass
class TypeResult:
    type_slug: str
    gold: int = 0
    new: int = 0
    matched: int = 0
    by_label: int = 0
    duplicates: int = 0
    exact_rows: int = 0
    wrong_refs: int = 0
    case_only: int = 0
    """새 행의 식별자가 정답 행과 대소문자 · 공백만 다르다 — 맞춤이 아니다(플랫폼은 새 객체로
    만든다). 더 생긴 행으로도 센다."""
    case_only_refs: int = 0
    """맞춘 행의 참조 칸 값이 정답과 대소문자 · 공백만 다르다 — 틀린 참조로도 센다."""
    fields: dict[str, FieldTally] = field(default_factory=dict)
    missing_rows: list[str] = field(default_factory=list)
    extra_rows: list[str] = field(default_factory=list)
    case_only_rows: list[str] = field(default_factory=list)
    """「새 ↔ 정답」 — 대소문자 · 공백만 다른 식별자와 참조 값."""


def _ratio(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def _ref_fields(*runs: pipeline.Run) -> dict[str, set[str]]:
    """타입마다 참조 칸(`object_ref`) — 실행이 싣는 정의에서. 틀린 참조를 따로 센다."""
    out: dict[str, set[str]] = {}
    for run in runs:
        for one in (run.ontology or {}).get("types") or []:
            if not isinstance(one, dict):
                continue
            for prop in one.get("properties") or []:
                if isinstance(prop, dict) and prop.get("data_type") == "object_ref":
                    out.setdefault(str(one.get("slug")), set()).add(str(prop.get("key")))
    return out


def _rows_by_type(run: pipeline.Run) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for batch in run.objects:
        out.setdefault(batch.type_slug, []).extend(
            row for row in batch.rows if isinstance(row, dict)
        )
    return out


def _compare_type(
    slug: str,
    gold_rows: list[dict[str, Any]],
    new_rows: list[dict[str, Any]],
    refs: set[str],
    verdicts: list[tuple[str, bool]],
) -> TypeResult:
    result = TypeResult(slug, gold=len(gold_rows), new=len(new_rows))
    index: dict[tuple[str, str], int] = {}
    # 대소문자 · 공백을 무시한 식별자 → 정답 행 — 맞추지 않고 「대소문자만 다름」 만 가린다.
    loose: dict[tuple[str, str], int] = {}
    by_label: dict[str, int] = {}
    for at, row in enumerate(gold_rows):
        found = _identities(row)
        for one in found:
            index.setdefault(one, at)
        for one in _identities(row, loose=True):
            loose.setdefault(one, at)
        if not found and row.get("label"):
            by_label.setdefault(_text(row["label"]), at)
    taken: set[int] = set()
    for row in new_rows:
        at: int | None = None
        found = _identities(row)
        for one in found:
            if one in index:
                at = index[one]
                break
        named = False
        if at is None and not found and row.get("label"):
            at = by_label.get(_text(row["label"]))
            named = at is not None
        if at is None:
            near = next(
                (loose[one] for one in _identities(row, loose=True) if one in loose), None
            )
            if near is not None:
                # **맞춤이 아니다** — 플랫폼은 식별자를 글자 그대로 찾아 새 객체로 만든다
                # (정답의 그 객체와 겹친다). 빠진 행 · 더 생긴 행으로 세고 까닭을 남긴다.
                result.case_only += 1
                result.case_only_rows.append(f"{_name(row)} ↔ {_name(gold_rows[near])}")
            result.extra_rows.append(_name(row))
            verdicts.append((_band(row), False))
            continue
        if at in taken:
            # 정답 한 줄에 새 행 둘 — 뒤의 것은 겹친 행이다(플랫폼이면 같은 식별자로 거절).
            result.duplicates += 1
            result.extra_rows.append(_name(row))
            verdicts.append((_band(row), False))
            continue
        taken.add(at)
        result.matched += 1
        result.by_label += int(named)
        exact = True
        gold = gold_rows[at]
        for key in sorted({*gold, *row}):
            if key in IDENTITY_KEYS or key.startswith("_"):
                continue
            # 참조 칸은 상대의 식별자 — 플랫폼은 관계 끝처럼 글자 그대로 찾는다.
            is_ref = key in refs
            want = _value(key, gold.get(key), exact=is_ref)
            got = _value(key, row.get(key), exact=is_ref)
            if want is None and got is None:
                continue
            tally = result.fields.setdefault(key, FieldTally())
            if want == got:
                tally.same += 1
                continue
            exact = False
            if got is None:
                tally.missing += 1
            elif want is None:
                tally.extra += 1
            else:
                tally.different += 1
                result.wrong_refs += int(is_ref)
                if is_ref and _value(key, gold.get(key)) == _value(key, row.get(key)):
                    result.case_only_refs += 1
                    result.case_only_rows.append(
                        f"{_name(row)}.{key} {row.get(key)} ↔ {gold.get(key)}"
                    )
        result.exact_rows += int(exact)
        verdicts.append((_band(row), exact))
    result.missing_rows = [_name(row) for at, row in enumerate(gold_rows) if at not in taken]
    return result


Edge = tuple[str, str, str, str]
"""(출발 타입, 출발, 관계 종류, 도착)."""


def _edges(run: pipeline.Run) -> list[tuple[Edge, Edge, dict[str, Any]]]:
    """선마다 (글자 그대로의 세 끝, 대소문자 · 공백을 무시한 세 끝, 줄). 맞추는 것은 앞의
    것이다 — 플랫폼은 끝을 식별자로 글자 그대로 찾는다(`_ident`)."""
    out = []
    for batch in run.relations:
        for row in batch.rows:
            if isinstance(row, dict) and row.get("src") and row.get("dst"):
                src, kind, dst = row["src"], row.get("relation") or "", row["dst"]
                exact = (batch.type_slug, _ident(src), _ident(kind), _ident(dst))
                loose = (batch.type_slug, _text(src), _text(kind), _text(dst))
                out.append((exact, loose, row))
    return out


def _compare_relations(
    gold: pipeline.Run,
    new: pipeline.Run,
    verdicts: list[tuple[str, bool]],
    case_only: list[str],
) -> list[dict[str, Any]]:
    """관계 종류마다 맞춤 · 빠짐 · 더 생김 · 틀린 연결 · 대소문자만 다름. 대소문자 · 공백만
    다른 선은 `case_only` 에 「새 ↔ 정답」 으로 더한다."""
    gold_list = _edges(gold)
    gold_edges = {exact for exact, _loose, _row in gold_list}
    near: dict[Edge, Edge] = {}
    for exact, loose, _row in gold_list:
        near.setdefault(loose, exact)
    starts = {(slug, src, kind) for slug, src, kind, _dst in gold_edges}
    kinds: dict[str, dict[str, Any]] = {}

    def tally(kind: str) -> dict[str, Any]:
        return kinds.setdefault(
            kind,
            {
                "relation": kind,
                "gold": 0,
                "new": 0,
                "matched": 0,
                "extra": 0,
                "wrong_links": 0,
                "case_only": 0,
            },
        )

    for _slug, _src, kind, _dst in gold_edges:
        tally(kind)["gold"] += 1
    seen: set[Edge] = set()
    for one, loose, row in _edges(new):
        slug, src, kind, dst = one
        mine = tally(kind)
        mine["new"] += 1
        hit = one in gold_edges and one not in seen
        seen.add(one)
        verdicts.append((_band(row), hit))
        if hit:
            mine["matched"] += 1
            continue
        mine["extra"] += 1
        if one not in gold_edges and loose in near:
            # 끝 · 종류가 정답과 대소문자 · 공백만 다르다 — 플랫폼은 그 끝을 못 찾는다.
            mine["case_only"] += 1
            _gslug, gsrc, gkind, gdst = near[loose]
            case_only.append(f"{src} -{kind}-> {dst} ↔ {gsrc} -{gkind}-> {gdst}")
            continue
        # 같은 출발 · 같은 관계인데 도착이 다르다 — 이름 풀이가 엉뚱한 상대를 골랐다.
        if (slug, src, kind) in starts:
            mine["wrong_links"] += 1
    out = []
    for kind in sorted(kinds):
        mine = kinds[kind]
        mine["missing"] = mine["gold"] - mine["matched"]
        mine["recall"] = _ratio(mine["matched"], mine["gold"])
        mine["precision"] = _ratio(mine["matched"], mine["new"])
        out.append(mine)
    return out


def _definitions(gold: pipeline.Run, new: pipeline.Run) -> dict[str, Any] | None:
    """정의(타입 · 속성 · 관계 종류)를 뽑은 실행이면 그것도 — 이름(slug · 키)으로 맞춘다."""
    if not gold.ontology and not new.ontology:
        return None

    def parts(run: pipeline.Run) -> dict[str, dict[str, Any]]:
        body = run.ontology or {}
        types = {str(one.get("slug")): one for one in body.get("types") or []}
        props = {
            f"{slug}.{prop.get('key')}": prop
            for slug, one in types.items()
            for prop in one.get("properties") or []
            if isinstance(prop, dict)
        }
        kinds = {str(one.get("slug")): one for one in body.get("relation_types") or []}
        return {"types": types, "properties": props, "relation_types": kinds}

    want, got = parts(gold), parts(new)
    out: dict[str, Any] = {}
    for what in ("types", "properties", "relation_types"):
        a, b = set(want[what]), set(got[what])
        mine: dict[str, Any] = {
            "gold": len(a),
            "new": len(b),
            "matched": len(a & b),
            "missing": len(a - b),
            "extra": len(b - a),
            "missing_names": sorted(a - b)[:SAMPLE],
            "extra_names": sorted(b - a)[:SAMPLE],
        }
        if what == "properties":
            mine["data_type_differs"] = sorted(
                key
                for key in a & b
                if want[what][key].get("data_type") != got[what][key].get("data_type")
            )[:SAMPLE]
        out[what] = mine
    return out


def _unresolved(gold: pipeline.Run, new: pipeline.Run) -> dict[str, Any]:
    def whats(run: pipeline.Run) -> dict[str, str]:
        return {
            _text(one.get("what")): str(one.get("what"))
            for one in run.unresolved
            if isinstance(one, dict) and one.get("what")
        }

    a, b = whats(gold), whats(new)
    return {
        "gold": len(a),
        "new": len(b),
        "same": len(set(a) & set(b)),
        "only_gold": [a[one] for one in sorted(set(a) - set(b))][:SAMPLE],
        "only_new": [b[one] for one in sorted(set(b) - set(a))][:SAMPLE],
    }


def compare(gold_path: Path, new_path: Path) -> dict[str, Any]:
    """두 실행 폴더를 견준 결과(JSON 으로 옮길 수 있는 dict)."""
    gold, new = pipeline.load(gold_path), pipeline.load(new_path)
    for path, run in ((gold_path, gold), (new_path, new)):
        if not (path / pipeline.MANIFEST).exists():
            raise pipeline.Stop(f"실행 폴더가 아닙니다({pipeline.MANIFEST} 없음): {path}")
        if run.problems:
            raise pipeline.Stop(f"{path.name}: " + " · ".join(run.problems[:3]))
    refs = _ref_fields(gold, new)
    gold_rows, new_rows = _rows_by_type(gold), _rows_by_type(new)
    verdicts: list[tuple[str, bool]] = []
    types = [
        _compare_type(
            slug,
            gold_rows.get(slug, []),
            new_rows.get(slug, []),
            refs.get(slug, set()),
            verdicts,
        )
        for slug in sorted({*gold_rows, *new_rows})
    ]
    case_links: list[str] = []
    relations = _compare_relations(gold, new, verdicts, case_links)

    tallies = [tally for one in types for tally in one.fields.values()]
    same = sum(one.same for one in tallies)
    seen = sum(one.seen for one in tallies)
    totals = {
        "gold": sum(one.gold for one in types),
        "new": sum(one.new for one in types),
        "matched": sum(one.matched for one in types),
        "by_label": sum(one.by_label for one in types),
        "exact_rows": sum(one.exact_rows for one in types),
        "wrong_refs": sum(one.wrong_refs for one in types),
        # 대소문자 · 공백만 다른 식별자(맞춤이 아니다 — 빠짐 · 더 생김으로도 센다)와 참조 값.
        "case_only": sum(one.case_only for one in types),
        "case_only_refs": sum(one.case_only_refs for one in types),
    }
    totals["missing"] = totals["gold"] - totals["matched"]
    totals["extra"] = totals["new"] - totals["matched"]
    totals["recall"] = _ratio(totals["matched"], totals["gold"])
    totals["precision"] = _ratio(totals["matched"], totals["new"])
    totals["field_agreement"] = _ratio(same, seen)
    links = {
        "gold": sum(one["gold"] for one in relations),
        "new": sum(one["new"] for one in relations),
        "matched": sum(one["matched"] for one in relations),
        "wrong_links": sum(one["wrong_links"] for one in relations),
        "case_only": sum(one["case_only"] for one in relations),
        "case_only_links": case_links[:SAMPLE],
    }
    links["recall"] = _ratio(links["matched"], links["gold"])
    links["precision"] = _ratio(links["matched"], links["new"])

    bands = []
    for name in [*(one for one, _floor in BANDS), NO_CONFIDENCE]:
        mine = [hit for band, hit in verdicts if band == name]
        if mine:
            bands.append(
                {
                    "band": name,
                    "rows": len(mine),
                    "correct": sum(mine),
                    "ratio": _ratio(sum(mine), len(mine)),
                }
            )

    out: dict[str, Any] = {
        "gold": str(gold_path),
        "new": str(new_path),
        "objects": totals,
        "types": [_type_out(one) for one in types],
        "relations": links,
        "relation_kinds": relations,
        "unresolved": _unresolved(gold, new),
        "confidence": bands,
        "definitions": _definitions(gold, new),
    }
    out["record_line"] = record_line(out, gold_path.name, new_path.name)
    return out


def _type_out(one: TypeResult) -> dict[str, Any]:
    same = sum(tally.same for tally in one.fields.values())
    seen = sum(tally.seen for tally in one.fields.values())
    fields = sorted(
        (
            {
                "key": key,
                "same": tally.same,
                "different": tally.different,
                "missing": tally.missing,
                "extra": tally.extra,
                "agreement": _ratio(tally.same, tally.seen),
            }
            for key, tally in one.fields.items()
        ),
        key=lambda row: (
            row["agreement"] if row["agreement"] is not None else 1.0,
            row["key"],
        ),
    )
    return {
        "type_slug": one.type_slug,
        "gold": one.gold,
        "new": one.new,
        "matched": one.matched,
        "by_label": one.by_label,
        "missing": one.gold - one.matched,
        "extra": one.new - one.matched,
        "duplicates": one.duplicates,
        "exact_rows": one.exact_rows,
        "wrong_refs": one.wrong_refs,
        "case_only": one.case_only,
        "case_only_refs": one.case_only_refs,
        "recall": _ratio(one.matched, one.gold),
        "precision": _ratio(one.matched, one.new),
        "field_agreement": _ratio(same, seen),
        "fields": fields,
        "missing_rows": one.missing_rows[:SAMPLE],
        "extra_rows": one.extra_rows[:SAMPLE],
        "case_only_rows": one.case_only_rows[:SAMPLE],
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _case_only(result: dict[str, Any]) -> str:
    """「대소문자만 다름 N(행 a · 참조 b · 연결 c)」 — 없으면 빈 글자. 플랫폼이 글자 그대로
    찾아 새 객체가 되거나 못 찾을 식별자 · 참조 · 끝이다(맞춤으로 세지 않았다)."""
    objects, links = result["objects"], result["relations"]
    parts = {
        "행": objects.get("case_only", 0),
        "참조": objects.get("case_only_refs", 0),
        "연결": links.get("case_only", 0),
    }
    total = sum(parts.values())
    if not total:
        return ""
    shown = " · ".join(f"{name} {count}" for name, count in parts.items() if count)
    return f"대소문자만 다름 {total}({shown})"


def record_line(result: dict[str, Any], gold_name: str, new_name: str) -> str:
    """결정기록에 남길 한 줄 — 지시문 · 모델을 바꿀 때마다 같은 모양으로 쌓여 추세가 보인다."""
    objects, links = result["objects"], result["relations"]
    parts = [
        f"정답 {gold_name} ↔ 새 {new_name}",
        f"행 재현율 {_pct(objects['recall'])} · 정밀도 {_pct(objects['precision'])}",
        f"칸 일치율 {_pct(objects['field_agreement'])}",
    ]
    if links["gold"] or links["new"]:
        parts.append(f"연결 재현율 {_pct(links['recall'])} · 틀린 연결 {links['wrong_links']}")
    top = next((one for one in result["confidence"] if one["band"] == BANDS[0][0]), None)
    if top:
        parts.append(f"확신도 {top['band']} 정답률 {_pct(top['ratio'])}")
    odd = _case_only(result)
    if odd:
        # 식별자의 대소문자가 바뀐 회귀 — 적용하면 객체가 겹쳐 생긴다. 추세에 드러나게.
        parts.append(odd)
    return " — ".join(parts[:1]) + ": " + " · ".join(parts[1:])


def summary(result: dict[str, Any]) -> str:
    """사람에게 보일 글 — 수를 먼저, 틀린 곳을 그 아래에."""
    objects, links = result["objects"], result["relations"]
    lines = [f"견주기 — 정답 {result['gold']} ↔ 새 {result['new']}"]
    label = f"(이름으로 {objects['by_label']})" if objects["by_label"] else ""
    lines.append(
        f"객체: 정답 {objects['gold']} · 새 {objects['new']}"
        f" — 맞춤 {objects['matched']}{label}"
        f" · 빠짐 {objects['missing']} · 더 생김 {objects['extra']} — 재현율"
        f" {_pct(objects['recall'])} · 정밀도 {_pct(objects['precision'])} · 칸 일치율"
        f" {_pct(objects['field_agreement'])}"
        + (f" · 틀린 참조 {objects['wrong_refs']}" if objects["wrong_refs"] else "")
    )
    odd = _case_only(result)
    if odd:
        lines.append(
            f"  {odd} — 플랫폼은 식별자 · 참조 · 관계 끝을 글자 그대로 찾는다. 이 실행을"
            " 넣으면 새 객체가 겹쳐 생기거나 끝을 못 찾으므로 맞춤으로 세지 않았다(빠짐 ·"
            " 더 생김 · 틀린 참조에 들었다)"
        )
    for one in result["types"]:
        lines.append(
            f"  {one['type_slug']}: 정답 {one['gold']} · 새 {one['new']}"
            f" · 맞춤 {one['matched']}"
            f" · 빠짐 {one['missing']} · 더 생김 {one['extra']}"
            + (f"(겹침 {one['duplicates']})" if one["duplicates"] else "")
            + f" · 칸 {_pct(one['field_agreement'])}"
        )
        weak = [
            row
            for row in one["fields"]
            if row["agreement"] is not None and row["agreement"] < 1
        ]
        if weak:
            shown = ", ".join(
                f"{row['key']} {_pct(row['agreement'])}(다름 {row['different']} · 빠짐"
                f" {row['missing']} · 더 적음 {row['extra']})"
                for row in weak[:5]
            )
            lines.append(f"    - 틀린 칸: {shown}")
        if one["missing_rows"]:
            lines.append(f"    - 빠진 행: {', '.join(one['missing_rows'])}")
        if one["extra_rows"]:
            lines.append(f"    - 더 생긴 행: {', '.join(one['extra_rows'])}")
        if one["case_only_rows"]:
            lines.append(
                f"    - 대소문자만 다름(새 ↔ 정답): {', '.join(one['case_only_rows'])}"
            )
    if links["gold"] or links["new"]:
        lines.append(
            f"관계: 정답 {links['gold']} · 새 {links['new']}"
            f" — 맞춤 {links['matched']} · 재현율"
            f" {_pct(links['recall'])} · 정밀도 {_pct(links['precision'])} · 틀린 연결"
            f" {links['wrong_links']}"
            + (f" · 대소문자만 다름 {links['case_only']}" if links["case_only"] else "")
        )
        if links["case_only_links"]:
            lines.append(
                f"    - 대소문자만 다름(새 ↔ 정답): {', '.join(links['case_only_links'])}"
            )
    unresolved = result["unresolved"]
    if unresolved["gold"] or unresolved["new"]:
        lines.append(
            f"미해결: 정답 {unresolved['gold']} · 새 {unresolved['new']} · 같은 것"
            f" {unresolved['same']}"
        )
    if result["confidence"]:
        lines.append(
            "확신도별 정답률: "
            + " · ".join(
                f"{one['band']} {_pct(one['ratio'])}({one['rows']}행)"
                for one in result["confidence"]
            )
        )
    defined = result.get("definitions")
    if defined:
        lines.append(
            "정의: "
            + " · ".join(
                f"{name} 맞춤 {defined[key]['matched']}/{defined[key]['gold']}"
                f"(빠짐 {defined[key]['missing']} · 더 생김 {defined[key]['extra']})"
                for key, name in (
                    ("types", "타입"),
                    ("properties", "속성"),
                    ("relation_types", "관계 종류"),
                )
            )
        )
    lines.append(f"결정기록에 남길 한 줄: {result['record_line']}")
    return "\n".join(lines)
