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
import sp_work
from test_kit_fixes import SERVER, TOKEN, FakePlatform

DOC = "비교표.pdf"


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
