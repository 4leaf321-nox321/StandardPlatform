"""관계 행의 칸 — 플랫폼 묶음 입력이 받는 칸을 키트 검사도 받는다.

허브 묶음 내보내기는 유효 기간(ADR 0039)을 `valid_from` · `valid_to` 로, 계보 선의 고정(ADR
0041)을 `pinned_revision` · `pinned_at` · `pinned_stale` 로 싣는다. 키트 검사가 관계 행의 칸을
다섯 개로만 받던 때는 그런 선이 하나라도 든 묶음이 받기 → 검사에서 「관계 행에 없는 칸」 으로
멈췄고, 미리 보기 · 적용도 같은 검사에서 막혔다(0.4.124 점검). 칸을 지워 넘기면 기간 · 고정이
빠진 선이 들어가 두 설치가 갈린다. 꼴은 플랫폼이 읽는 대로 본다 — 못 읽을 값은 보내기 전에
막는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sp_pipeline as pipeline


def _pulled(tmp_path: Path, rows: list[dict[str, Any]], *, source: str = "hub") -> Path:
    """허브에서 받은 실행 — `cmd_pull` 이 쓰는 모양(묶음을 그대로 파일로)."""
    run = tmp_path / "pulled"
    pipeline.cmd_init(run)
    manifest = json.loads((run / pipeline.MANIFEST).read_text(encoding="utf-8"))
    if source:
        manifest["source"] = source
    pipeline._write(run / pipeline.MANIFEST, manifest)
    pipeline._write(
        run / pipeline.RELATIONS_DIR / "001-part.json",
        {"type_slug": "part", "mode": "replace", "rows": rows},
    )
    return run


#: 허브 내보내기(`bundles/export.py`)가 쓰는 꼴 그대로 — 기간 선 · 개정 칸이 있는 계보 선 ·
#: 개정 칸이 없는 계보 선(시각과 판정만).
HUB_ROWS: list[dict[str, Any]] = [
    {
        "src": "P-1",
        "relation": "replaced_by",
        "dst": "P-2",
        "evidence_note": "",
        "valid_from": "2026-03-01",
    },
    {
        "src": "P-1",
        "relation": "replaced_by",
        "dst": "P-3",
        "evidence_note": "",
        "valid_from": "2025-01-01",
        "valid_to": "2026-03-01",
    },
    {
        "src": "P-1",
        "relation": "made",
        "dst": "M-1",
        "evidence_note": "",
        "pinned_revision": "B",
        "pinned_at": "2026-12-01T09:00:00.123456+00:00",
        "pinned_stale": True,
    },
    {
        "src": "P-1",
        "relation": "used_by",
        "dst": "M-2",
        "evidence_note": "",
        "pinned_revision": None,
        "pinned_at": "2026-12-01T09:00:00+00:00",
    },
]


def test_허브가_싣는_기간_고정_칸은_검사를_통과하고_그대로_보낸다(tmp_path: Path) -> None:
    run = _pulled(tmp_path, HUB_ROWS)
    report = pipeline.validate(pipeline.load(run))
    assert report.errors == [], report.errors

    sent = pipeline.payload(pipeline.load(run))["relations"][0]
    assert sent["mode"] == "replace"
    assert sent["rows"] == HUB_ROWS, "허브가 적어 보낸 칸을 떨어뜨리지 않는다"


def test_키트의_관계_칸은_플랫폼이_받는_칸과_같다() -> None:
    """한쪽만 늘면 그 칸이 든 묶음은 키트 검사에서 막히거나(이번 결함) 플랫폼에서 막힌다 —
    플랫폼 쪽 목록과의 대조는 백엔드 시험(`test_플랫폼_칸_목록은_한_벌이다`)이 한다."""
    assert set(pipeline.RELATION_FIELDS) >= {
        "valid_from",
        "valid_to",
        "pinned_revision",
        "pinned_at",
        "pinned_stale",
        "dst_type",
    }


def test_사람이_쓴_관계_행도_기간과_도착_타입을_적을_수_있다(tmp_path: Path) -> None:
    run = _pulled(
        tmp_path,
        [
            {
                "src": "P-1",
                "relation": "replaced_by",
                "dst": "P-2",
                "evidence_note": "설계 변경 통지 12호",
                "valid_from": "2026-03-01",
                "dst_type": "part",
                "_source": {"file": "변경통지.pdf", "page": 2, "quote": "3월 1일부터 대체"},
            }
        ],
        source="",
    )
    report = pipeline.validate(pipeline.load(run))
    assert report.errors == [], report.errors


@pytest.mark.parametrize(
    ("extra", "said"),
    [
        ({"valid_from": "2026-13-01"}, "valid_from: 유효 기간 시작일은 날짜(YYYY-MM-DD)"),
        ({"valid_to": "다음 달"}, "valid_to: 유효 기간 끝날은 날짜(YYYY-MM-DD)"),
        # 시각을 버리거나 시간대가 붙은 값 — 플랫폼도 날짜로 받지 않는다.
        ({"valid_from": "2026-03-01T09:00:00"}, "valid_from: 유효 기간 시작일은 날짜"),
        ({"valid_from": "2026-03-01T09"}, "valid_from: 유효 기간 시작일은 날짜"),
        ({"valid_to": "2026-03-01T00:00:00+09:00"}, "valid_to: 유효 기간 끝날은 날짜"),
        (
            {"valid_from": "2026-03-01", "valid_to": "2026-03-01"},
            "시작일(2026-03-01)이 끝날(2026-03-01)보다 앞이어야",
        ),
        (
            {"valid_from": "2026.3.1", "valid_to": "2026년 3월 1일"},
            "시작일(2026-03-01)이 끝날(2026-03-01)보다 앞이어야",
        ),
        ({"pinned_at": "어제"}, "pinned_at: 고정 시각은 ISO 시각"),
        (
            {"pinned_at": "2026-12-01", "pinned_revision": ["B"]},
            "pinned_revision: 고정 개정은",
        ),
        ({"pinned_at": "2026-12-01", "pinned_stale": "false"}, "pinned_stale 은 true · false"),
        ({"valid_since": "2026-03-01"}, "관계 행에 없는 칸 valid_since"),
    ],
)
def test_플랫폼이_못_읽을_기간_고정_값은_보내기_전에_막는다(
    tmp_path: Path, extra: dict[str, Any], said: str
) -> None:
    row = {"src": "P-1", "relation": "replaced_by", "dst": "P-2", **extra}
    report = pipeline.validate(pipeline.load(_pulled(tmp_path, [row])))
    assert any(said in one and "001-part.json 1행" in one for one in report.errors), (
        report.errors
    )


@pytest.mark.parametrize(
    "written",
    [
        "2026.3.1",
        "2026년 3월 1일",
        "2026. 3. 1.",
        "20260301",
        "2026-03",
        "2026-03-01T00:00:00",
        # 쌍점 없는 0시 — 플랫폼 `conversion.parse_date` 가 0시로 받는다(2026-12-19 재점검).
        "2026-03-01T00",
        "20260301T000000",
    ],
)
def test_플랫폼이_받는_날짜_표기의_기간은_막지_않는다(tmp_path: Path, written: str) -> None:
    """플랫폼은 기간을 날짜 칸과 같은 표기로 받는다(`bulk._row_period` — 「2026.3.1」 · 연월 ·
    0시인 날짜와 시각). ISO 날짜만 받던 키트 검사는 그 줄이 든 묶음을 미리 보기 · 적용 전에
    막았다(0.4.124 점검 고침의 검토)."""
    row = {"src": "P-1", "relation": "replaced_by", "dst": "P-2", "valid_from": written}
    report = pipeline.validate(pipeline.load(_pulled(tmp_path, [row])))
    assert report.errors == [], report.errors


def test_slug_꼴이_아닌_도착_타입은_막지_않고_플랫폼이_버린다고_알린다(tmp_path: Path) -> None:
    """플랫폼은 그 설치에 없는 타입 이름을 버리고 끝 전체에서 찾는다(`bulk._dst_allowed`) — 그
    줄은 들어간다. 막던 때는 플랫폼이 받는 묶음이 미리 보기 · 적용 전에 멈췄다."""
    rows = [
        {"src": "P-1", "relation": "replaced_by", "dst": "P-2", "dst_type": "부품"},
        {"src": "P-1", "relation": "replaced_by", "dst": "P-3", "dst_type": " part "},
        {"src": "P-1", "relation": "replaced_by", "dst": "P-4", "dst_type": "Part"},
    ]
    report = pipeline.validate(pipeline.load(_pulled(tmp_path, rows)))
    assert report.errors == [], report.errors
    assert any(
        "001-part.json: dst_type 이 타입 slug 꼴이 아닌 줄 2개(1, 3행)" in one
        for one in report.warnings
    ), report.warnings


def test_끝점_검사는_줄이_적은_도착_타입에서_찾는다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """끝이 인터페이스인 종류는 두 구현 타입에 같은 식별자가 있을 수 있다 — 줄이 `dst_type` 을
    적었으면 플랫폼은 그 타입에서만 찾는다(`bulk._dst_allowed`). 키트도 그 타입에 묻는다."""
    asked: list[tuple[str, list[str]]] = []

    def get_json(_server: str, _token: str, path: str, **_kw: Any) -> Any:
        if path == "/api/ontology/relation-types":
            return [{"slug": "supplied_by", "dst_type_slugs": ["supplier"]}]
        return []

    def resolve(_server: str, _token: str, type_slug: str, names: list[str]) -> dict[str, Any]:
        asked.append((type_slug, sorted(names)))
        return {name: {"match": "exact", "object": {"matched_by": "key"}} for name in names}

    monkeypatch.setattr(pipeline, "_get_json", get_json)
    monkeypatch.setattr(pipeline, "resolve_names", resolve)
    run = _pulled(
        tmp_path,
        [
            {"src": "P-1", "relation": "supplied_by", "dst": "V-1", "dst_type": "vendor"},
            {"src": "P-2", "relation": "supplied_by", "dst": "V-2"},
        ],
    )
    report = pipeline.check_endpoints(pipeline.load(run), "http://platform.test", "t")
    assert report.errors == [], report.errors
    assert ("vendor", ["V-1"]) in asked and ("supplier", ["V-2"]) in asked, asked


def test_끝점_검사는_플랫폼에_없는_도착_타입을_버리고_끝_전체에서_찾는다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """플랫폼은 그 설치에 없는 타입 이름(형제 설치의 이름 · slug 꼴이 아닌 글)을 버리고 관계
    종류의 끝 전체에서 찾는다(`bulk._dst_allowed`). 그 이름을 그대로 물으면 플랫폼이 받는 줄을
    「이 타입이 플랫폼에 아직 없어」 로 막는다(0.4.124 점검 고침의 검토)."""
    asked: list[tuple[str, list[str]]] = []

    def get_json(_server: str, _token: str, path: str, **_kw: Any) -> Any:
        if path == "/api/ontology/relation-types":
            return [{"slug": "supplied_by", "dst_type_slugs": ["supplier"]}]
        if path == "/api/ontology/schema":
            return {"types": [{"slug": "part"}, {"slug": "supplier"}, {"slug": "vendor"}]}
        return []

    def resolve(
        _server: str, _token: str, type_slug: str, names: list[str]
    ) -> dict[str, Any] | None:
        asked.append((type_slug, sorted(names)))
        if type_slug not in ("part", "supplier", "vendor"):
            return None  # 404 — 그런 타입이 없다
        return {name: {"match": "exact", "object": {"matched_by": "key"}} for name in names}

    monkeypatch.setattr(pipeline, "_get_json", get_json)
    monkeypatch.setattr(pipeline, "resolve_names", resolve)
    run = _pulled(
        tmp_path,
        [
            {"src": "P-1", "relation": "supplied_by", "dst": "V-1", "dst_type": "vendor"},
            {"src": "P-2", "relation": "supplied_by", "dst": "V-2", "dst_type": "maker"},
            {"src": "P-3", "relation": "supplied_by", "dst": "V-3", "dst_type": "Vendor"},
        ],
    )
    report = pipeline.check_endpoints(pipeline.load(run), "http://platform.test", "t")
    assert report.errors == [], report.errors
    # 있는 타입은 그 타입에서만, 없는 이름은 버리고 관계 종류의 끝에서.
    assert ("vendor", ["V-1"]) in asked and ("supplier", ["V-2", "V-3"]) in asked, asked
    assert not any(slug in ("maker", "Vendor") for slug, _names in asked), asked
