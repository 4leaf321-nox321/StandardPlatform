"""값마다 근거 · 원천이 바뀌면 다시 확인(ADR 0110) — 키트 쪽.

- 행의 `_source` · `_confidence` 는 행에서 떼어 묶음의 `sources`(행과 같은 차례)로 간다.
  근거의 지문(`sha256`)은 뽑을 때 적어 둔 것(`bundle.json` 의 `sources`), 없으면 `00-원천/` 의
  그 파일.
- AI 가 행 파일을 쓰면(`work_write`) 그때의 원천 지문을 실행에 적어 둔다 — 뽑은 뒤 원천이
  바뀌면 검사가 말한다.
- 미리 볼 때 보낸 원천 지문을 `sources.lock.json` 에 적고, 적용한 실행의 그것을 작업 상태가
  지금 `00-원천/` 과 견준다: 같음 · 바뀜 · 다시 뽑는 중.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import sp_mcp
import sp_pipeline as pipeline
import sp_table
import sp_work
from test_kit_fixes import SERVER, TOKEN, FakePlatform
from test_kit_paths import _xlsx

DOC = "비교표.pdf"
BOM = "BOM.csv"
#: 부모 · 자식 · 수량 — 같은 선(B-1 → A-1)이 2 · 4행에 되풀이된다.
BOM_TEXT = "부모,자식,수량\nA-1,B-1,2\nA-1,B-2,1\nA-1,B-1,2\nA-2,B-1,4\n"
BOM_MAPPING: dict[str, Any] = {
    "format": "sp-table/1",
    "title": "BOM",
    "relations": [
        {
            "relation": "child_of",
            "type_slug": "part",
            "src": {"column": "자식"},
            "dst": {"column": "부모"},
            "evidence_note": {"value": "BOM 표"},
        }
    ],
}


def _work(tmp_path: Path) -> Path:
    folder = tmp_path / "작업"
    sp_work.init(folder, title="시험", platform="main")
    (folder / sp_work.SOURCES / DOC).write_bytes(b"%PDF-1.4 first edition")
    return folder


def _rows(edition: str = "1판") -> dict[str, Any]:
    return {
        "type_slug": "tool",
        "rows": [
            {
                "key": "T-1",
                "label": "툴1",
                "_source": {
                    "file": f"{sp_work.SOURCES}/{DOC}",
                    "page": 3,
                    "quote": f"툴1 은 CFD 도구다({edition}).",
                    "memo": "버린다",
                },
                "_confidence": 0.9,
            },
            {"key": "T-2", "label": "툴2"},
        ],
    }


def _edges() -> dict[str, Any]:
    return {
        "type_slug": "competes",
        "rows": [
            {
                "src": "T-1",
                "relation": "competes",
                "dst": "T-2",
                "_source": {"file": DOC, "page": 4, "quote": "둘은 경쟁한다."},
            }
        ],
    }


def _extract(folder: Path, name: str, edition: str = "1판") -> Path:
    """문서에서 뽑은 실행 — AI 가 `work_write` 로 행 파일을 쓴 것과 같게."""
    run = sp_work.new_run(folder, name)
    pipeline.cmd_init(run)
    relative = run.relative_to(folder).as_posix()
    sp_mcp.work_write(folder.name, f"{relative}/objects/tool.json", json.dumps(_rows(edition)))
    sp_mcp.work_write(folder.name, f"{relative}/relations/competes.json", json.dumps(_edges()))
    return run


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakePlatform:
    """가짜 플랫폼(작업 API) 하나를 `main` 으로 등록한다 — `test_kit_fixes` 와 같게."""
    platform = FakePlatform()
    monkeypatch.setattr(pipeline, "SEND", platform)
    monkeypatch.setattr(pipeline, "WAIT", lambda _seconds: None)
    monkeypatch.setenv("SP_SETTINGS", str(tmp_path / "sp-settings.json"))
    monkeypatch.setenv("SP_WORK_ROOT", str(tmp_path))
    pipeline.save_settings(
        {"work_root": str(tmp_path), "platforms": {"main": {"server": SERVER, "token": TOKEN}}}
    )
    return platform


@pytest.fixture
def posted(fake: FakePlatform, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """미리 보기의 묶음을 받아 두고 계획 작업을 가짜 플랫폼에 세운다."""
    seen: list[Any] = []

    def post(_server: str, _token: str, body: dict[str, Any]) -> dict[str, Any]:
        seen.append(body)
        return {"ok": True, "job_id": fake.plan()}

    monkeypatch.setattr(pipeline, "_post_bundle", post)
    return seen


def test_행의_출처는_묶음의_sources_로_가고_원천의_지문이_붙는다(
    posted: list[Any], tmp_path: Path
) -> None:
    folder = _work(tmp_path)
    run = _extract(folder, "툴")
    sha = pipeline.file_sha(folder / sp_work.SOURCES / DOC)
    manifest = json.loads((run / pipeline.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["sources"] == [{"name": DOC, "sha256": sha}], "쓸 때의 지문을 적어 둔다"

    body = pipeline.payload(pipeline.load(run))
    tools = body["objects"][0]
    assert tools["rows"] == [{"key": "T-1", "label": "툴1"}, {"key": "T-2", "label": "툴2"}]
    assert tools["sources"] == [
        {
            "file": DOC,  # 앞의 00-원천/ 은 뗀다
            "page": 3,
            "quote": "툴1 은 CFD 도구다(1판).",
            "confidence": 0.9,
            "sha256": sha,
        },
        None,
    ]
    assert body["relations"][0]["sources"][0]["page"] == 4

    # 뽑은 뒤 원천이 새 판으로 — 근거의 지문은 **뽑은 그 판**의 것이고, 검사가 말한다.
    (folder / sp_work.SOURCES / DOC).write_bytes(b"%PDF-1.4 second edition, longer")
    again = pipeline.payload(pipeline.load(run))
    assert again["objects"][0]["sources"][0]["sha256"] == sha
    report = pipeline.validate(pipeline.load(run))
    assert any("뽑은 뒤 원천 파일이 바뀌었습니다" in one for one in report.warnings), report


def test_출처가_없는_묶음은_sources_를_싣지_않고_밖의_파일은_지문을_안_센다(
    fake: FakePlatform, tmp_path: Path
) -> None:
    folder = _work(tmp_path)
    (tmp_path / "밖.pdf").write_bytes(b"outside")
    run = sp_work.new_run(folder, "손")
    pipeline.cmd_init(run)
    pipeline._write(
        run / pipeline.OBJECTS_DIR / "tool.json",
        {"type_slug": "tool", "rows": [{"key": "T-1", "label": "툴1"}]},
    )
    body = pipeline.payload(pipeline.load(run))
    assert "sources" not in body["objects"][0], "허브에서 받은 묶음의 지문이 그대로다"

    pipeline._write(
        run / pipeline.OBJECTS_DIR / "tool.json",
        {
            "type_slug": "tool",
            "rows": [
                {"key": "T-1", "label": "툴1", "_source": {"file": "../../밖.pdf", "page": 1}},
                {"key": "T-2", "label": "툴2", "_source": {"file": "없는.pdf", "page": 1}},
            ],
        },
    )
    assert pipeline.remember_sources(run, pipeline.load(run).objects[0].rows) == []

    # 이름만 적어 둔 원천에는 지문을 더한다 — 받은 날 · 주인은 그대로.
    (folder / sp_work.SOURCES / "목록.xlsx").write_bytes(b"xlsx")
    manifest = json.loads((run / pipeline.MANIFEST).read_text(encoding="utf-8"))
    manifest["sources"] = [{"name": "목록.xlsx", "received": "2026-12-01"}]
    pipeline._write(run / pipeline.MANIFEST, manifest)
    rows = [{"key": "T-9", "label": "툴9", "_source": {"file": "목록.xlsx", "row": 2}}]
    assert pipeline.remember_sources(run, rows) == ["목록.xlsx"]
    manifest = json.loads((run / pipeline.MANIFEST).read_text(encoding="utf-8"))
    assert manifest["sources"] == [
        {
            "name": "목록.xlsx",
            "received": "2026-12-01",
            "sha256": pipeline.file_sha(folder / sp_work.SOURCES / "목록.xlsx"),
        }
    ]
    proofs = pipeline.payload(pipeline.load(run))["objects"][0]["sources"]
    assert all("sha256" not in one for one in proofs), proofs
    report = pipeline.validate(pipeline.load(run))
    assert any(
        "출처(_source.file)의 파일이 00-원천/ 에 없습니다" in one and "없는.pdf" in one
        for one in report.warnings
    ), report


def test_적용한_원천이_그대로면_다시_뽑지_않고_바뀌면_다시_확인하라고_한다(
    posted: list[Any], fake: FakePlatform, tmp_path: Path
) -> None:
    folder = _work(tmp_path)
    run = _extract(folder, "툴")
    ok, _summary = pipeline.cmd_preview(run, server=SERVER, token=TOKEN, platform="main")
    assert ok
    lock = json.loads((run / pipeline.SOURCES_LOCK).read_text(encoding="utf-8"))
    sha = pipeline.file_sha(folder / sp_work.SOURCES / DOC)
    assert lock["files"] == {DOC: {"sha256": sha, "objects": 1, "relations": 1}}
    assert lock["digest"] == pipeline.digest(
        {key: value for key, value in posted[0].items() if key != "apply"}
    )

    # 미리 보기만 한 실행은 「지난번」 이 아니다.
    shown = sp_work.render(sp_work.status(folder))
    assert "지난번과 같음" not in shown and "원천이 바뀜" not in shown, shown

    applied = pipeline.cmd_apply_plan(run, server=SERVER, token=TOKEN)
    assert applied["state"] == "applied", applied
    state = sp_work.status(folder)
    shown = sp_work.render(state)
    name = run.relative_to(folder).as_posix()
    assert f"지난번과 같음 — 다시 뽑지 않아도 됩니다({name} 객체 1개 · 관계 1개)" in shown, (
        shown
    )
    assert not any(f"{DOC}: 추출" in step for step in state["next"]), "문서도 뽑은 것으로 센다"

    # 원천이 새 판으로 — 그 원천에서 넣은 것을 다시 확인할 일.
    (folder / sp_work.SOURCES / DOC).write_bytes(b"%PDF-1.4 second edition, longer")
    state = sp_work.status(folder)
    shown = sp_work.render(state)
    assert f"원천이 바뀜 — 다시 확인할 것: {name} 객체 1개 · 관계 1개" in shown, shown
    assert any(
        step.startswith(f"{DOC}: 원천이 바뀜 — {name} 에 넣은 객체 1개 · 관계 1개를 다시 확인")
        and "run_init" in step
        for step in state["next"]
    ), state["next"]

    # 새 판에서 다시 뽑았다 — 그 실행을 끝낼 일만 남는다.
    redo = _extract(folder, "툴-새판", edition="2판")
    state = sp_work.status(folder)
    shown = sp_work.render(state)
    assert f"다시 뽑는 중: {redo.relative_to(folder).as_posix()}" in shown, shown
    assert not any("원천이 바뀜" in step for step in state["next"]), state["next"]

    # 그 실행을 넣으면 그것이 「지난번」 이다.
    assert pipeline.cmd_preview(redo, server=SERVER, token=TOKEN, platform="main")[0]
    assert pipeline.cmd_apply_plan(redo, server=SERVER, token=TOKEN)["state"] == "applied"
    shown = sp_work.render(sp_work.status(folder))
    assert (
        f"지난번과 같음 — 다시 뽑지 않아도 됩니다({redo.relative_to(folder).as_posix()}"
        in (shown)
    ), shown


def test_적용한_묶음과_다른_지문의_원천_기록은_세지_않는다(
    posted: list[Any], tmp_path: Path
) -> None:
    folder = _work(tmp_path)
    run = _extract(folder, "툴")
    assert pipeline.cmd_preview(run, server=SERVER, token=TOKEN, platform="main")[0]
    assert pipeline.cmd_apply_plan(run, server=SERVER, token=TOKEN)["state"] == "applied"
    lock = json.loads((run / pipeline.SOURCES_LOCK).read_text(encoding="utf-8"))
    pipeline._write(run / pipeline.SOURCES_LOCK, lock | {"digest": "다른 묶음"})
    shown = sp_work.render(sp_work.status(folder))
    assert "지난번과 같음" not in shown and "원천이 바뀜" not in shown, shown


# --- 표 변환한 관계 — 근거와 원천 잠금 -------------------------------------------------


def _bom(folder: Path, name: str = "BOM") -> Path:
    """BOM 표로 이미 있는 부품을 **잇기만** 하는 실행 — `source_links` 의 「잇는 표」 초안처럼
    관계만 담은 대응(ADR 0116)으로 변환한다."""
    mapping = folder / sp_work.MAPPING / "BOM.table.json"
    mapping.write_text(json.dumps(BOM_MAPPING, ensure_ascii=False), encoding="utf-8")
    run = sp_work.new_run(folder, name)
    ok, report = sp_table.convert(mapping, folder / sp_work.SOURCES / BOM, run)
    assert ok, report
    return run


def _old_kit(run: Path) -> None:
    """0.4.124 까지의 키트가 변환한 모양 — 관계 줄에 출처가 없다."""
    path = run / pipeline.RELATIONS_DIR / "child_of.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    for row in body["rows"]:
        row.pop("_source", None)
    pipeline._write(path, body)


def test_표_변환한_관계에도_출처가_붙어_근거로_가고_원천이_바뀌면_다시_확인하라고_한다(
    posted: list[Any], fake: FakePlatform, tmp_path: Path
) -> None:
    """**표 변환이 관계 줄에 출처를 붙이지 않았다**(0.4.124 점검) — 관계 기록에 근거가 안 남고,
    관계만 담은 실행은 원천 잠금이 비어 BOM 새 판이 들어와도 「원천이 바뀜」 이 뜨지 않았다."""
    folder = _work(tmp_path)
    (folder / sp_work.SOURCES / BOM).write_text(BOM_TEXT, encoding="utf-8")
    run = _bom(folder)
    rows = json.loads((run / pipeline.RELATIONS_DIR / "child_of.json").read_text("utf-8"))[
        "rows"
    ]
    # 줄마다 그 선을 낸 행들 — 같은 선이 되풀이된 2 · 4행은 한 줄로 모였다.
    assert [(one["src"], one["dst"], one["_source"]) for one in rows] == [
        ("B-1", "A-1", {"file": BOM, "rows": [2, 4]}),
        ("B-2", "A-1", {"file": BOM, "rows": [3]}),
        ("B-1", "A-2", {"file": BOM, "rows": [5]}),
    ]
    report = pipeline.validate(pipeline.load(run))
    assert not any("출처(_source)" in one for one in report.warnings), report.warnings

    sha = pipeline.file_sha(folder / sp_work.SOURCES / BOM)
    sent = pipeline.payload(pipeline.load(run))["relations"][0]
    assert sent["sources"][0] == {"file": BOM, "rows": [2, 4], "sha256": sha}
    assert all("_source" not in one for one in sent["rows"]), "출처는 행이 아니라 근거로"

    assert pipeline.cmd_preview(run, server=SERVER, token=TOKEN, platform="main")[0]
    lock = json.loads((run / pipeline.SOURCES_LOCK).read_text(encoding="utf-8"))
    assert lock["files"] == {BOM: {"sha256": sha, "objects": 0, "relations": 3}}
    assert pipeline.cmd_apply_plan(run, server=SERVER, token=TOKEN)["state"] == "applied"
    name = run.relative_to(folder).as_posix()
    shown = sp_work.render(sp_work.status(folder))
    assert f"지난번과 같음 — 다시 뽑지 않아도 됩니다({name} 관계 3개)" in shown, shown

    # 다음 달 BOM 새 판을 덮어썼다 — 그 원천에서 맺은 선을 다시 확인할 일.
    (folder / sp_work.SOURCES / BOM).write_text(BOM_TEXT + "A-2,B-3,1\n", encoding="utf-8")
    state = sp_work.status(folder)
    shown = sp_work.render(state)
    assert f"원천이 바뀜 — 다시 확인할 것: {name} 관계 3개" in shown, shown
    assert any(
        step.startswith(f"{BOM}: 원천이 바뀜 — {name} 에 넣은 관계 3개를 다시 확인")
        and "table_convert" in step
        for step in state["next"]
    ), state["next"]


def test_여러_행에서_모은_선의_출처는_앞의_20행과_전부의_수를_적고_시트를_적는다(
    tmp_path: Path,
) -> None:
    source = tmp_path / BOM
    source.write_text("부모,자식\n" + "A-1,B-1\n" * 25 + "A-2,B-1\n", encoding="utf-8")
    mapping = tmp_path / "BOM.table.json"
    mapping.write_text(json.dumps(BOM_MAPPING, ensure_ascii=False), encoding="utf-8")
    ok, report = sp_table.convert(mapping, source, tmp_path / "run")
    assert ok, report
    rows = json.loads((tmp_path / "run/relations/child_of.json").read_text("utf-8"))["rows"]
    assert [one["_source"] for one in rows] == [
        {"file": BOM, "rows": list(range(2, 22)), "rows_total": 25},
        {"file": BOM, "rows": [27]},
    ]

    # 엑셀이면 읽은 시트도 — 근거가 「목록.xlsx · 시트 BOM 시트 · 2행」 으로 선다.
    book = _xlsx(tmp_path / "목록.xlsx", "BOM 시트")
    mapping.write_text(
        json.dumps(
            {
                "format": "sp-table/1",
                "relations": [
                    {
                        "relation": "child_of",
                        "type_slug": "part",
                        "src": {"column": "코드"},
                        "dst": {"value": "A-0"},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ok, report = sp_table.convert(mapping, book, tmp_path / "run2")
    assert ok, report
    rows = json.loads((tmp_path / "run2/relations/child_of.json").read_text("utf-8"))["rows"]
    assert [one["_source"] for one in rows] == [
        {"file": "목록.xlsx", "sheet": "BOM 시트", "rows": [2]},
        {"file": "목록.xlsx", "sheet": "BOM 시트", "rows": [3]},
    ]


def test_근거_없는_관계만_담은_실행도_적어_둔_원천으로_잠근다(
    posted: list[Any], fake: FakePlatform, tmp_path: Path
) -> None:
    """옛 키트가 변환해 둔 실행(관계 줄에 출처가 없다)도 미리 볼 때 **실행이 적어 둔 원천**(표
    변환이 `bundle.json` 에 이름 · 지문을 적는다)으로 잠근다 — 근거에서만 세던 때는 잠금이
    `{}` 라 `sources.lock.json` 이 안 남았다."""
    folder = _work(tmp_path)
    (folder / sp_work.SOURCES / BOM).write_text(BOM_TEXT, encoding="utf-8")
    run = _bom(folder)
    _old_kit(run)
    loaded = pipeline.load(run)
    body = pipeline.payload(loaded)
    assert "sources" not in body["relations"][0]
    sha = pipeline.file_sha(folder / sp_work.SOURCES / BOM)
    expected = {BOM: {"sha256": sha, "objects": 0, "relations": 3}}
    assert pipeline.source_lock(body, loaded.manifest) == expected
    assert pipeline.source_lock(body) == {}, "실행의 원천을 안 주면 예전과 같다"

    assert pipeline.cmd_preview(run, server=SERVER, token=TOKEN, platform="main")[0]
    lock = json.loads((run / pipeline.SOURCES_LOCK).read_text(encoding="utf-8"))
    assert lock["files"] == expected

    # 근거가 있는 행이 있으면 그 행만 센다 — 적어 둔 원천은 지문만 채운다(문서에서 뽑은 실행).
    mixed = {
        "objects": [
            {
                "type_slug": "tool",
                "rows": [{"key": "T-1"}, {"key": "T-2"}],
                "sources": [{"file": DOC, "page": 1}, None],
            }
        ],
        "relations": [],
    }
    manifest = {"sources": [{"name": DOC, "sha256": "f" * 64}, {"name": BOM, "sha256": sha}]}
    assert pipeline.source_lock(mixed, manifest) == {
        DOC: {"sha256": "f" * 64, "objects": 1, "relations": 0},
        BOM: {"sha256": sha, "objects": 0, "relations": 0},
    }


def test_잠금_없이_적용한_실행도_폴더가_그_묶음이면_원천이_바뀐_것을_안다(
    posted: list[Any], fake: FakePlatform, tmp_path: Path
) -> None:
    """옛 키트로 미리 보고 적용한 관계만 담은 실행은 `sources.lock.json` 이 없다 — 키트를 새로
    받은 뒤 BOM 새 판이 들어와도 그 실행이 「지난번에 넣은 원천」 이 아니면 알림이 영영 없다.
    폴더가 적용한 그 묶음(지문) 그대로면 실행이 적어 둔 원천을 센다."""
    folder = _work(tmp_path)
    (folder / sp_work.SOURCES / BOM).write_text(BOM_TEXT, encoding="utf-8")
    run = _bom(folder)
    _old_kit(run)
    assert pipeline.cmd_preview(run, server=SERVER, token=TOKEN, platform="main")[0]
    assert pipeline.cmd_apply_plan(run, server=SERVER, token=TOKEN)["state"] == "applied"
    (run / pipeline.SOURCES_LOCK).unlink()  # 옛 키트는 잠금을 안 남겼다
    name = run.relative_to(folder).as_posix()
    shown = sp_work.render(sp_work.status(folder))
    assert f"지난번과 같음 — 다시 뽑지 않아도 됩니다({name} 관계 3개)" in shown, shown

    (folder / sp_work.SOURCES / BOM).write_text(BOM_TEXT + "A-2,B-3,1\n", encoding="utf-8")
    shown = sp_work.render(sp_work.status(folder))
    assert f"원천이 바뀜 — 다시 확인할 것: {name} 관계 3개" in shown, shown

    # 적용한 뒤 폴더를 고쳤으면(적용한 묶음과 지문이 다르면) 그 폴더로 세지 않는다.
    path = run / pipeline.RELATIONS_DIR / "child_of.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    body["rows"][0]["evidence_note"] = "고친 근거"
    pipeline._write(path, body)
    shown = sp_work.render(sp_work.status(folder))
    assert "원천이 바뀜" not in shown and "지난번과 같음" not in shown, shown


# --- 여러 시트 통합 문서 — 근거에 시트 --------------------------------------------------


def test_둘째_시트를_변환한_행의_근거에_시트가_붙어_플랫폼에_간다(tmp_path: Path) -> None:
    """**표 변환의 근거가 파일과 행뿐이었다**(0.4.124 점검) — 「툴목록.xlsx」 의 둘째 시트
    「CFD」 를 넣으면 P-012 의 이력이 「툴목록.xlsx · 13행」 이라, 사람은 첫 시트 「요약」 의
    13행(S-012)을 근거로 열었다. 시트는 플랫폼에 안 가는 bundle.json 에만 적혔다."""
    from test_kit_links import _book as _workbook

    summary = [
        ["코드", "이름", "판"],
        *([f"S-{n:03d}", f"요약{n}", "1"] for n in range(1, 15)),
    ]
    cfd = [["코드", "이름", "판"], *([f"P-{n:03d}", f"툴{n}", "1"] for n in range(1, 15))]
    cfd.append(["P-014", "툴14", "2"])  # 같은 식별자인데 판이 다르다 — 미해결
    book = _workbook(tmp_path / "툴목록.xlsx", [("요약", "", summary), ("CFD", "", cfd)])
    (tmp_path / "keys.txt").write_text("툴1\n", encoding="utf-8")
    mapping = tmp_path / "툴.table.json"
    mapping.write_text(
        json.dumps(
            {
                "format": "sp-table/1",
                "source": {"sheet": "CFD"},
                "types": [
                    {
                        "type_slug": "tool",
                        "key": {"column": "코드"},
                        "label": {"column": "이름"},
                        "fields": {
                            "edition": {"column": "판"},
                            "maker": {
                                "column": "이름",
                                "match": {"keys": "@keys.txt", "on_missing": "unresolved"},
                            },
                        },
                    }
                ],
                "relations": [
                    {
                        "relation": "part_of",
                        "type_slug": "tool",
                        "src": {"key_of": "tool"},
                        "dst": {"value": "P-001"},
                        "properties": {"edition": {"column": "판"}},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ok, _report = sp_table.convert(mapping, book, tmp_path / "run")
    assert not ok, "미해결이 있다"
    rows = json.loads((tmp_path / "run/objects/tool.json").read_text("utf-8"))["rows"]
    (tool,) = [one for one in rows if one["key"] == "P-012"]
    assert tool["_source"] == {"file": "툴목록.xlsx", "sheet": "CFD", "row": 13}

    # 플랫폼에 가는 근거(묶음의 sources)에도 시트 — 이력이 「시트 CFD · 13행」 으로 선다.
    sent = pipeline.payload(pipeline.load(tmp_path / "run"))["objects"][0]
    (proof,) = [
        one
        for row, one in zip(sent["rows"], sent["sources"], strict=True)
        if row["key"] == "P-012"
    ]
    assert proof["sheet"] == "CFD" and proof["row"] == 13 and len(proof["sha256"]) == 64

    # 사람에게 묻는 미해결의 출처도 — 칸이 갈린 행 · 선의 값이 갈린 행 · 코어에 없는 값.
    unresolved = json.loads((tmp_path / "run" / pipeline.UNRESOLVED).read_text("utf-8"))
    assert unresolved and all(one["_source"]["sheet"] == "CFD" for one in unresolved)
    whats = " ".join(one["what"] for one in unresolved)
    assert "'P-014' 의 칸 edition" in whats and "관계 P-014 -part_of-> P-001" in whats
    assert "칸 maker 값 '툴2'" in whats
