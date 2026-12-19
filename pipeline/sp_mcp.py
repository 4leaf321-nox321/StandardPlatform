#!/usr/bin/env python3
"""로컬 정제 MCP 서버 — Claude Desktop · Claude Code · Gemini CLI 가 **사용자 PC 에서**
파이프라인을 돌린다.

Claude Desktop 은 PC 의 명령을 직접 못 돌리고, Gemini CLI 는 돌리지만 사람마다 부르는 법이
달라진다. 둘 다 말하는 MCP 로 도구를 한 벌 두면 **같은 절차 · 같은 멈춤 자리**로 일한다. 원천
파일은 PC 에서 읽히고, 사내망의 플랫폼에도 닿는다.

    <venv>/python sp_mcp.py          # stdio — 클라이언트가 띄운다

환경 변수(클라이언트 설정의 env):

    SP_WORK_ROOT   작업 폴더들을 두는 곳. 도구는 **이 안만** 읽고 쓴다
    SP_SERVER      플랫폼 주소(미리 보기 · 코어 대조)
    SP_TOKEN       개인 토큰(read · objects:write, 정의까지 넣으려면 ontology:write)

**적용은 사람이 대화에서 확인한 뒤에만**(ADR 0100). 적용하는 도구(`run_apply` ·
`run_undo_apply` · `document_apply`)는 **미리 본 그 계획 작업**만 넣는다 — 계획 없이는 부를
길이 없고, 사람이 본 뒤 그 사이 누가 바꿨으면 플랫폼이 거절한다(지문 — 백필의 가벼운 미리
보기는 지문이 없어 적용 때 다시 판정한다). AI 는 요약을 보이고 묻고, 사람이 「좋다 ·
적용해」 라고 한 뒤에 부른다. 화면 「작업」 의 「적용」 · 명령 창도 그대로다.

절차의 정본은 같은 폴더의 `AGENTS.md` 이고 `pipeline_guide` 가 그것을 그대로 내려준다. 여기에
절차를 옮겨 적지 않는다.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from pathlib import Path
from typing import Any

import sp_compare
import sp_docpush
import sp_docx
import sp_links
import sp_pipeline as pipeline
import sp_profile
import sp_table
import sp_work
from mcp.server.fastmcp import FastMCP

HERE = Path(__file__).resolve().parent
AGENTS = HERE / "AGENTS.md"
MODELING = (HERE / "guide" / "GUIDE.md", HERE.parent / "mcp_server" / "guide" / "GUIDE.md")
"""모델링 규약 — 배포 묶음에서는 옆의 `guide/`, 저장소에서는 플랫폼 MCP 의 가이드."""
READ_LIMIT = 300_000
HEAD_LIMIT = 50
WRITABLE = (
    re.compile(r"^01-조사/[^/]+\.md$"),
    re.compile(r"^02-정의/[^/]+\.(json|md)$"),
    re.compile(r"^03-대응/[^/]+\.json$"),
    re.compile(r"^runs/[^/]+/(bundle|ontology|unresolved)\.json$"),
    re.compile(r"^runs/[^/]+/(objects|relations)/[^/]+\.json$"),
)
"""AI 가 쓸 수 있는 자리. 원천 · 결정기록 · work.json · 미리 보기 결과는 도구만 쓴다."""

Stop = pipeline.Stop

# **멈춤(Stop)은 그대로 올린다.** FastMCP 가 도구 오류(isError)로 바꿔 그 말을 AI 에게 준다.
# 오류를 dict 로 돌려주면 `-> str` 도구의 반환 검증에 걸려 말이 pydantic 오류에 묻힌다(실측).
mcp = FastMCP(
    "sp-pipeline",
    instructions=(
        "사용자 PC 의 작업 폴더에서 원천 데이터(표 · 문서)를 "
        "StandardPlatform 에 넣을 묶음으로 "
        "만든다. **처음에 `pipeline_guide()` 를, 작업마다 `work_status` 를 먼저 부르고 그 "
        "「다음」 을 따른다.** 정의 확정 · 미해결의 답은 사람이 한다 — 그 자리에서 멈추고 "
        "묻는다. **적용 · 되돌리기는 계획(미리 보기)을 사람에게 보이고, 사람이 「좋다 · "
        "적용해」 라고 한 뒤에만** `run_apply` · `run_undo_apply` · `document_apply` 를 "
        "부른다 — 짐작으로 · 묻지 않고 부르지 않는다. "
        "통계를 스스로 세지 말고 `source_profile` 결과를 쓴다 — 원천이 둘 이상이면 열이 어느 "
        "원천 · 타입을 가리키는지도 이름으로 짐작하지 말고 `source_links` 로 센다. "
        "**이 PC 는 플랫폼 여럿에 넣을 수 있다** — 작업 폴더가 넣을 곳을 기억하고"
        "(`work_list` 에 보인다), 여럿인데 정해지지 않았으면 짐작하지 말고 사람에게 묻는다. "
        "Word 를 객체의 문서 속성(마크다운 본문)에 넣을 때는 글만 뽑지 말고 `docx_extract` 로 "
        "그림 자리째 꺼낸다(`pipeline_guide('docx')`). "
        "답에 `kit_notice` 가 있으면 사람에게 그대로 전한다 — 키트가 플랫폼이 나눠 주는 것과 "
        "다르다는 말이다(일은 그대로 이어 간다)."
    ),
)


def _root() -> Path:
    raw = pipeline.setting("SP_WORK_ROOT")
    if not raw:
        raise Stop(
            "작업 폴더들을 둘 곳(SP_WORK_ROOT)이 정해지지 않았습니다 — 플랫폼 화면 "
            "「내 정보」 의 정제 도구 키트에 있는 설치 명령(`sp_setup.py --work-root …`)을 "
            "실행하세요"
        )
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise Stop(f"SP_WORK_ROOT 폴더가 없습니다: {root}")
    return root


def _work(work: str, *, exists: bool = True) -> Path:
    root = _root()
    folder = sp_work.inside(root, work)
    if folder == root:
        raise Stop("작업 폴더 이름을 주세요(SP_WORK_ROOT 아래의 폴더)")
    if exists:
        sp_work.load(folder)
    return folder


def _run(folder: Path, run: str) -> Path:
    """`runs/<이름>` · `<이름>` · 날짜를 뺀 이름 모두 받는다(`sp_work.find_run`)."""
    return sp_work.find_run(folder, run)


def _source(folder: Path, source: str) -> Path:
    name = source.removeprefix(f"{sp_work.SOURCES}/")
    path = sp_work.inside(folder / sp_work.SOURCES, name)
    if not path.is_file():
        raise Stop(f"{sp_work.SOURCES}/ 에 그 원천이 없습니다: {source}")
    return path


def _sections(text: str) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.split("\n"):
        found = re.match(r"<!--@\s*(\w+)\s*-->", line.strip())
        if found:
            current = found.group(1)
            out[current] = []
        elif current:
            out[current].append(line)
    return {key: "\n".join(lines).strip() for key, lines in out.items()}


def _target(folder: Path | None = None, platform: str = "") -> pipeline.Target:
    """넣을 곳 — 이름을 주면 그것, 아니면 **작업 폴더가 기억하는 것**, 그것도 없으면 하나뿐인
    등록 플랫폼. 여럿인데 정해지지 않았으면 `pipeline.target` 이 묻는다."""
    return pipeline.target(platform or (sp_work.platform_of(folder) if folder else ""))


def _maybe(folder: Path) -> tuple[str, str]:
    """**물어보기만 하는** 자리(조사 · 변환 · 검증)의 주소 — 정해지지 않았으면 빈 값
    (모양만 본다)."""
    try:
        chosen = _target(folder)
    except Stop:
        return "", ""
    return chosen.server, chosen.token


# --------------------------------------------------------------------------
# 안내
# --------------------------------------------------------------------------

#: 키트가 플랫폼의 키트와 어긋났다는 말 — 프로세스마다 한 번만 묻는다(ADR 0113).
_drift: list[str] | None = None


def _kit_notices() -> list[str]:
    """등록한 플랫폼마다 이 키트가 그곳이 나눠 주는 키트와 내용이 다르면 그 말. 첫 호출에서 한
    번 묻고 기억한다 — 도구마다 묻으면 일이 느려진다. 개발판 · 못 닿음은 조용하다."""
    global _drift
    if _drift is None:
        found = (
            pipeline.kit_drift(one["server"], one["token"])
            for one in pipeline.platforms().values()
        )
        _drift = [one for one in found if one]
    return _drift


@mcp.tool()
def pipeline_guide(topic: str = "") -> dict[str, Any]:
    """**작업을 시작하기 전에 먼저 부른다.** 절차 · 멈춤 자리 · 출력 형식의 정본(AGENTS.md).

    `topic` 없이 부르면 overview — 단계 · 도구 · 사람에게 멈추는 자리. 세부는 주제로:
      - `run` 실행 폴더의 모양(객체 행 · 관계 행 · 미해결)
      - `table` 대응 파일(sp-table/1)과 해석기 — 표를 옮기기 전에
      - `sources` 원천별(표 / 문서)로 다른 것
      - `docx` Word 문서를 객체의 문서 속성(마크다운 본문)으로 — 그림 자리를 지켜서
      - `modeling` 무엇을 타입 · 칸 · 관계로 만드나 — 정의 초안 전에"""
    try:
        sections = _sections(AGENTS.read_text(encoding="utf-8"))
    except OSError:
        raise Stop(f"안내를 읽을 수 없습니다: {AGENTS} — 설치가 온전한지 확인하세요") from None
    for path in MODELING:
        if path.is_file():
            modeling = _sections(path.read_text(encoding="utf-8")).get("modeling")
            if modeling:
                sections["modeling"] = modeling
                break
    key = topic.strip().lower() or "overview"
    if key not in sections:
        return {"error": f"그런 주제가 없습니다: {topic}", "topics": sorted(sections)}
    return {
        "topic": key,
        "content": sections[key],
        "topics": sorted(one for one in sections if one != key),
        # 키트가 플랫폼의 것과 어긋났으면 사람에게 그대로 전한다(ADR 0113).
        **({"kit_notice": _kit_notices()} if _kit_notices() else {}),
    }


# --------------------------------------------------------------------------
# 작업 폴더
# --------------------------------------------------------------------------


@mcp.tool()
def work_list() -> dict[str, Any]:
    """작업 폴더들과 **각자 넣을 플랫폼**, 그리고 이 PC 에 등록한 플랫폼들(토큰은 안
    보인다)."""
    root = _root()
    works = []
    for marker in sorted(root.glob(f"*/{sp_work.WORK}")) + sorted(
        root.glob(f"*/*/{sp_work.WORK}")
    ):
        folder = marker.parent
        try:
            body = sp_work.load(folder)
        except Stop:
            continue
        works.append(
            {
                "work": folder.relative_to(root).as_posix(),
                "title": body.get("title"),
                "platform": body.get("platform") or "",
            }
        )
    platforms = {name: one["server"] for name, one in pipeline.platforms().items()}
    found: dict[str, Any] = {"root": str(root), "platforms": platforms, "works": works}
    if _kit_notices():
        found["kit_notice"] = _kit_notices()
    return found


@mcp.tool()
def work_init(work: str, title: str, group: str = "", platform: str = "") -> str:
    """새 작업 폴더(원천 하나 또는 한 묶음의 원천). `work` 는 SP_WORK_ROOT 아래 이름,
    `group` 은 그룹 코드(그룹 전용 slug 의 앞부분).

    `platform` 은 **이 작업을 넣을 플랫폼**(`work_list` 의 `platforms` 중 하나). 하나뿐이면
    생략해도 그것이 되고, 여럿인데 생략하면 멈춘다 — 사람에게 어디에 넣을지 묻고 다시 부른다.
    """
    return sp_work.init(_work(work, exists=False), title=title, group=group, platform=platform)


@mcp.tool()
def work_platform(work: str, platform: str) -> str:
    """이 작업을 넣을 플랫폼을 정한다(바꾼다). **사람이 정한 것만** — 결정기록에 남는다.
    이미 미리 본 실행은 옛 곳을 기억하므로 미리 보기를 다시 해야 적용된다."""
    return sp_work.set_platform(_work(work), platform)


@mcp.tool()
def platform_schema(work: str, types: list[str] | None = None) -> dict[str, Any]:
    """그 작업이 넣을 플랫폼의 **지금 정의** — 정의 초안을 잡기 전에 읽는다(무엇이 이미
    있나 · 어떤 이름 · 어떤 속성). 서버 MCP 를 따로 붙이지 않아도 된다 — 키트가 등록된 토큰으로
    읽는다.

    `types` 를 주면 그 타입들과 그 타입에 닿는 관계 종류만(타입이 많으면 전부는 길다). 처음에는
    없이 불러 `types` 의 slug · label 을 훑고, 필요한 것만 다시 부른다.
    """
    chosen = _target(_work(work))
    return {
        "platform": chosen.shown,
        **pipeline.platform_schema(chosen.server, chosen.token, types),
    }


@mcp.tool()
def work_status(work: str) -> str:
    """**작업마다 먼저 부른다.** 원천 · 정의 확정 여부 · 실행들의 상태와 **다음 할 일**."""
    shown = sp_work.render(sp_work.status(_work(work)))
    notices = _kit_notices()
    return "\n".join([*(f"⚠ 키트: {one}" for one in notices), shown]) if notices else shown


@mcp.tool()
def work_read(work: str, path: str) -> str:
    """작업 폴더 안의 글 파일을 읽는다(조사 결과 · 정의 · 대응 · 실행 폴더 · 결정기록).
    원천(00-원천)은 여기서 읽지 않는다 — 표는 `source_profile` · `source_head` 로."""
    folder = _work(work)
    target = sp_work.inside(folder, path)
    relative = target.relative_to(folder).as_posix()
    if relative.split("/")[0] == sp_work.SOURCES:
        raise Stop("원천은 통째로 읽지 않습니다 — source_profile · source_head 를 쓰세요")
    if not target.is_file():
        raise Stop(f"파일이 없습니다: {relative}")
    if target.stat().st_size > READ_LIMIT:
        raise Stop(f"{relative}: {target.stat().st_size}바이트 — 너무 큽니다")
    return target.read_text(encoding="utf-8")


@mcp.tool()
def work_write(work: str, path: str, content: str) -> str:
    """정의 · 판단표 · 대응 파일 · 실행 폴더의 행 파일을 쓴다. 쓸 수 있는 자리:
    `01-조사/*.md` · `02-정의/*.json|md` · `03-대응/*.json` ·
    `runs/<실행>/bundle.json|ontology.json|unresolved.json` ·
    `runs/<실행>/objects|relations/*.json`.
    JSON 은 읽히는지 확인한다. 실행 폴더는 먼저 `run_init` · `table_convert` 로 만든다."""
    folder = _work(work)
    target = sp_work.inside(folder, path)
    relative = target.relative_to(folder).as_posix()
    if not any(pattern.match(relative) for pattern in WRITABLE):
        raise Stop(f"여기는 쓸 수 없습니다: {relative} — 쓸 수 있는 자리는 도구 설명에")
    if relative.startswith(f"{sp_work.RUNS}/"):
        run = folder / sp_work.RUNS / relative.split("/")[1]
        if not (run / pipeline.MANIFEST).exists():
            raise Stop(f"실행 폴더가 없습니다: {run.name} — 먼저 run_init")
    if target.suffix == ".json":
        try:
            json.loads(content)
        except ValueError as failure:
            raise Stop(f"{relative}: JSON 이 아닙니다 ({failure})") from None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
    if re.match(r"^runs/[^/]+/(objects|relations)/", relative):
        # 행이 가리키는 원천의 **지금 지문**을 실행에 적어 둔다(ADR 0110) — 그 뒤 원천이 새
        # 판으로 바뀌면 검사 · 작업 상태가 안다.
        body = json.loads(content)
        rows = body.get("rows") if isinstance(body, dict) else None
        if isinstance(rows, list):
            pipeline.remember_sources(target.parent.parent, rows)
    return f"썼습니다: {relative}"


@mcp.tool()
def decision_record(
    work: str,
    topic: str,
    decision: str,
    reason: str = "",
    decided_by: str = "",
    confirms_ontology: bool = False,
    columns: list[str] | None = None,
    source: str = "",
) -> str:
    """**사람이 정한 것**을 결정기록에 적는다 — 미해결의 답, 버린 열, 정의 확정.
    `confirms_ontology=true` 는 사람이 **지금의 02-정의/ontology.json** 을 확정했다고
    말했을 때만. 대응에 안 쓴 열을 정했으면(버림 · 나중에) `columns` 에 그 열 이름을 **원천
    머리글 그대로**, `source` 에 그 원천 파일 이름(`00-원천/` 안) — 작업 상태 · 변환 보고서는
    이 이름과 정확히 견준다(결정 글에 이름을 적는 것만으로는 「결정기록에 있음」 이 되지
    않는다)."""
    return sp_work.record(
        _work(work),
        topic=topic,
        decision=decision,
        reason=reason,
        decided_by=decided_by,
        confirms_ontology=confirms_ontology,
        columns=columns or (),
        source=source,
    )


# --------------------------------------------------------------------------
# 원천
# --------------------------------------------------------------------------


@mcp.tool()
def source_profile(
    work: str,
    source: str,
    show_values: bool = False,
    match: list[str] | None = None,
    sheet: str = "",
) -> str:
    """원천 표(CSV · 엑셀 .xlsx) 조사를 **계산**한다 — 표 모양(두 줄 머리글 · 합친 칸 · 숨긴
    행 · 소계 행 · 수식 오류 값(빈칸으로 읽음) · 엑셀 표시 형식의 단위 · % · 끝 쉼표 — 있으면
    「0. 표 모양」 을 먼저 사람에게) · 행 단위 ·
    몇 대 몇 · 갈리는 열 · 형식(섞인 단위) · 이름의 조각 · 고를 값 · 날짜 · 코어 대조. 결과는
    `01-조사/<이름>.profile.txt · .json` 에도 남는다. **정의 초안**(`<이름>.draft.json` —
    식별자 · 이름 열, 칸마다 종류(날짜와 시각 포함) · 단위 · 고를 값 · 근거 `_why` · 원천 열의
    `help`, 단위 떼기 · 바꾸기 · 표시 형식의 배수(% · 끝 쉼표) 대응 `_number`, 사람에게 물을
    제안 `_suggest`(pattern · unique), 잇는 표 후보 `_bridge`)도 함께 쓴다 — 정의
    (`ontology.json`)는 여기서 시작한다.

    - `show_values=true` 면 고를 값 · 조각 값을 그대로 — 정의에 고를 값을 적을 때
    - `match=["열=<type_slug>"]` 플랫폼의 그 타입 식별자와 대조,
      `"열=@01-조사/keys.txt"` 는 파일과
    - `sheet` 엑셀의 시트(비면 첫 보이는 시트) — 결과 파일 이름에 시트가 붙는다"""
    folder = _work(work)
    path = _source(folder, source)
    for one in match or []:
        target = one.partition("=")[2].strip()
        if target.startswith("@"):
            sp_work.inside(folder, target[1:])
    server, token = _maybe(folder)
    previous = Path.cwd()
    try:
        # `@파일` 은 작업 폴더를 기준으로 푼다.
        os.chdir(folder)
        result, text = sp_profile.run(
            path,
            out_dir=folder / sp_work.SURVEY,
            show_values=show_values,
            matches=match or [],
            sheet=sheet,
            server=server,
            token=token,
        )
    finally:
        os.chdir(previous)
    return text + "\n\n== 말로 전할 요약 ==\n" + sp_profile.brief(result)


@mcp.tool()
def source_links(
    work: str,
    sources: list[str] | None = None,
    show_values: bool = False,
    types: list[str] | None = None,
    platform: bool = True,
) -> str:
    """**원천이 둘 이상이면** 열이 어느 원천의 키 · 플랫폼 타입을 가리키는지 **계산**한다 —
    「생산실적의 ITEM_CD 가 품목표의 PART_NO 인가」 를 열 이름으로 짐작하지 않는다. 열마다
    그대로 · 대소문자만 · 앞부분만 · 뒤에 더 붙음 · 없음의 몫과 판정(`참조` · `앞부분` ·
    `여럿` · `일부` · `못 찾음` …), 참조 후보면 대응 초안(`match`)을 낸다. 두 열이 함께
    유일하고 N:M 인 표(BOM)의 두 끝이 모두 참조 후보면 **관계 종류 · 관계 대응 초안**도
    낸다. 결과는
    `01-조사/원천-사이-키.json · .txt`, 초안이 가리키는 식별자 파일은
    `01-조사/<원천>.<열>.keys.txt`. **확정은 사람이 한다** — 결과를 판단표에 옮겨 묻는다.

    - `sources` 비면 `00-원천/` 의 표(CSV · 엑셀의 보이는 시트 모두). 엑셀 시트 하나는
      `파일.xlsx#시트`
    - 플랫폼이 정해져 있으면 축 타입의 식별자와도 견준다(기록 타입 · 큰 타입은 건너뛰고
      적는다). `types` 로 짚으면 그 타입만 한도 없이, `platform=false` 면 원천끼리만"""
    folder = _work(work)
    root = folder / sp_work.SOURCES
    if sources:
        specs = []
        for one in sources:
            name, sep, sheet = one.removeprefix(f"{sp_work.SOURCES}/").partition("#")
            specs.append(_source(folder, name).relative_to(root).as_posix() + sep + sheet)
    else:
        specs = sorted(
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file() and path.suffix.lower() in sp_links.TABLE_SUFFIXES
        )
        if not specs:
            raise Stop(f"{sp_work.SOURCES}/ 에 표(CSV · 엑셀)가 없습니다")
    server, token = _maybe(folder) if platform else ("", "")
    result, text = sp_links.run(
        specs,
        out_dir=folder / sp_work.SURVEY,
        show_values=show_values,
        server=server,
        token=token,
        types=types or [],
        base=root,
    )
    return text + "\n\n== 말로 전할 요약 ==\n" + sp_links.brief(result)


@mcp.tool()
def source_head(work: str, source: str, rows: int = 20, sheet: str = "") -> str:
    """원천 표의 머리글과 앞 몇 행(최대 50) — 규칙을 세울 때 실제 모양을 보려고. 엑셀은
    `sheet`(비면 첫 보이는 시트)."""
    path = _source(_work(work), source)
    table = sp_table.read_table(path, sheet=sheet)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["행", *table.header])
    for number, row in table.rows[: max(1, min(rows, HEAD_LIMIT))]:
        writer.writerow([number, *(row[name] for name in table.header)])
    where = f"{table.name} 「{table.sheet}」" if table.sheet else table.name
    return f"{where} · {len(table.rows)}행 · {table.encoding}\n{buffer.getvalue()}"


@mcp.tool()
def docx_extract(work: str, source: str, name: str = "") -> dict[str, Any]:
    """Word(.docx) 원천을 **그림 자리가 든 마크다운 초안 + 그림 파일**로 꺼낸다 — 플랫폼 객체의
    문서 속성(마크다운 본문)에 넣기 전에. 글만 뽑아 읽으면 그림이 어디 있었는지가 사라진다.
    **플랫폼에는 아무것도 올리지 않는다.**

    `docs/<name>/` 에 `draft.md`(그림은 제 줄 하나로 `![캡션](media/image3.png?w=<폭 %>)`) ·
    `media/`(EMF · WMF 는 PNG 로 바꿔서) · `manifest.json`(그림마다 캡션 · 폭 · 바로 앞 문단 ·
    못 옮긴 것과 이유). `name` 을 비우면 원천 이름 — 같은 이름으로 다시 부르면 새로 꺼낸다.

    돌려주는 것: `files`(올릴 파일 — 같은 그림은 한 번, 셸에서 보이는 `local_path`) ·
    `figures`(그림 자리마다 초안의 줄과 그 파일) · `not_moved`(못 옮긴 것과 이유) ·
    `terms`(문서가 「시장 불량률(FFR)」 · 「FFR(풀이)」 · 「(이하 「본 과제」)」 로 **스스로
    밝힌** 약어 · 약칭 후보 — 말 · 풀이 · 초안의 줄 · 인용. 별칭으로 넣을지는 AI 가 문서를 보고
    정하고, 넣으면 인용을 별칭의 `note` 에). 그 뒤(`pipeline_guide("docx")`): 초안을
    다듬고(`work_read` · `work_write`) **`document_push`** — 키트가 초안 · 그림을 파일
    그대로 올려 계획을 보이고, 사람이 「좋다」 하면 `document_apply`. 본문을 플랫폼 MCP
    `document_write` 의 인자로 옮겨 적지 않는다(여러 건이면 토큰이 들고 옮기다 틀린다)."""
    folder = _work(work)
    path = _source(folder, source)
    out = sp_work.inside(folder / sp_work.DOCS, sp_docx.folder_name(name or path.stem))
    result = sp_docx.extract(path, out)
    shown = out.relative_to(folder).as_posix()
    moved = [one for one in result.figures if one["moved"]]
    files: dict[str, dict[str, Any]] = {}
    for one in moved:
        entry = files.setdefault(
            one["file"],
            # 셸에서 보이는 그 파일 — `attachment_upload_prepare(local_path=[…])` 에 그대로.
            {"file": one["file"], "local_path": str(out / one["file"]), "figures": []},
        )
        entry["figures"].append(one["order"])
    return {
        "folder": shown,
        "draft": f"{shown}/{sp_docx.DRAFT}",
        "draft_chars": result.draft_chars,
        "files": list(files.values()),
        "figures": [
            {
                "order": one["order"],
                "line": one["line"],
                "file": one["file"],
                "caption": one["caption"],
                "width": one["width"],
                "converted": one["converted"],
            }
            for one in moved
        ],
        "not_moved": result.not_moved,
        "notes": result.notes,
        "terms": result.terms,
        "next": [
            f'초안을 읽고 원본과 맞춰 다듬는다 — work_read(work, "{shown}/{sp_docx.DRAFT}") · '
            "고칠 곳만 work_write(그림 줄 `![캡션](media/imageN.png?w=60)` 은 그대로 둔다)",
            f'document_push(work, type_slug, object_id, key=<문서 키>, path="{shown}/'
            f'{sp_docx.DRAFT}") — 여러 건이면 manifest 하나로. 초안 · 그림을 파일 그대로 '
            "올려 계획만 세운다",
            "계획(counts · 문제 줄)을 사람에게 보이고 묻는다 — 「좋다」 하면 "
            "document_apply(work): 그림이 붙고 그림 줄이 photo:<첨부 id> 로 바뀌며, 곧바로 "
            "서버 본문과 sha256 으로 견준다(화면이 편하면 jobs[].link 에서 「적용」 뒤 "
            "document_check)",
            "not_moved(못 옮긴 그림)는 사람에게 알린다",
        ]
        + (
            [
                "terms(문서가 밝힌 약어 · 약칭 후보)는 그룹 정리의 「3-1 우리끼리 쓰는 말 "
                "· 약어」 에 옮겨 가리키는 것(객체 · 정의 · 없음/여럿)을 판단표에 적는다 — "
                "별칭으로 넣으면 인용을 note 에, 문서가 밝히지 않은 짐작은 넣지 않는다"
            ]
            if result.terms
            else []
        ),
    }


@mcp.tool()
def document_push(
    work: str,
    manifest: str = "",
    type_slug: str = "",
    object_id: str = "",
    key: str = "",
    path: str = "",
    base_revision: int | None = None,
    note: str = "",
    allow_empty: bool = False,
) -> dict[str, Any]:
    """**로컬 마크다운을 파일 그대로** 플랫폼 객체의 문서 칸에 넣는 미리 보기 — 본문이 도구
    인자를 거치지 않는다(Word 수백 건을 옮겨 적지 않는다).
    그림(`![캡션](media/image3.png?w=60)`)도 함께 싣는다. **플랫폼에 아무것도 쓰지 않는다** —
    플랫폼이 계획(새로 · 고침 · 그대로 · 오류, 판 · 글자 수)을 세운다. **그 계획을 사람에게
    보이고 묻는다** — 「좋다」 하면 `document_apply(work)`(화면이 편하면 `jobs[].link` 에서
    「적용」). 적용하면 그림을 붙이고(같은 그림이 그 문서 칸에 이미 있으면 그것) 그림 자리를
    `photo:<첨부 id>` 로 바꿔 쓴다.

    - 한 건이면 `type_slug` · `object_id` · `key`(문서 칸) · `path`(작업 폴더에서 본 마크다운 —
      `docx_extract` 의 `draft` 등) · `base_revision`(읽고 고친 판, 비우면 지금 판).
    - 여러 건이면 **`manifest`** — 작업 폴더의 JSON 파일(`work_write` 로 쓴다) `[{"type_slug",
      "object_id", "key", "path", "base_revision"?, "note"?, "allow_empty"?}, …]`. 수백 건도 한
      번에 (크면 키트가 나눠 작업 여럿으로 올린다 — 링크도 여럿, 적용은 함께 본 뒤 차례로).
    - **빈 본문(공백뿐)은 막는다** — 올리면 그 문서가 빈 판으로 덮인다. `allow_empty`(목록이면
      그 줄의 `"allow_empty": true`)는 **사람이 그 문서의 본문을 비우라고 말했을 때만** 켠다 —
      짐작으로 켜지 않는다.
    - 올리기 전에 키트가 막는 것: 없는 파일 · 폴더 밖 · 100만 자 넘음 · 빈 본문 · NUL 문자 ·
      개인 정보 꼴 · 없는 그림 · 그림으로 못 읽는 그림 자리(제목 · 경로의 빈칸 · `/` 로
      시작하는 경로 · `data:` — 그대로면 로컬 경로가 본문에 남는다) · 같은 칸 둘. 플랫폼이 막는
      것: 없는 객체 · 문서 칸 아님 · 권한 · 원천 잠금 · 판이 다름 · 이미지 아님. **한 줄이라도
      오류면 적용되지 않는다** — 그 줄을 목록에서 빼거나 고쳐 다시 올린다.
    - 돌려주는 것: `counts` · `jobs`(작업 · 화면 링크) · `rows`(문제 줄 먼저 30줄) ·
      `record`(올린 기록 — `document_check` 가 쓴다). 적용 뒤의 새 판 · sha256 은
      `document_apply` 가 대조까지 해서 돌려준다(화면에서 적용했으면 `document_check`)."""
    folder = _work(work)
    if manifest:
        listed = _inside_file(folder, manifest)
        items = sp_docpush.items_of(pipeline._read_json(listed, []))
    else:
        if not (type_slug and object_id and key and path):
            raise Stop(
                "한 건이면 type_slug · object_id · key · path 를, 여러 건이면 manifest 를 "
                "줍니다"
            )
        items = [
            sp_docpush.Item(type_slug, object_id, key, path, base_revision, note, allow_empty)
        ]
    chosen = _target(folder)
    out = sp_docpush.push(
        folder, items, server=chosen.server, token=chosen.token, platform=chosen.name
    )
    return {
        "platform": chosen.shown,
        **out,
        "note": "계획(counts · 문제 줄)을 사람에게 보이고 묻는다 — 사람이 「좋다」 고 하면 "
        "document_apply(work) 로 적용하고 곧바로 대조한다. 화면에서 보고 싶다면 jobs[].link "
        "(그 플랫폼 「작업」 — 이 토큰의 주인으로 로그인)에서 「적용」 을 눌러도 된다.",
    }


@mcp.tool()
def document_apply(work: str, record: str = "") -> dict[str, Any]:
    """`document_push` 의 계획을 **적용한다** — **사람이 대화에서 계획(`counts` · 문제 줄 ·
    화면의 `jobs[].link`)을 보고 「좋다 · 적용해」 라고 한 뒤에만** 부른다. 사람의 말 없이,
    짐작으로, 또는 오류가 있는 계획에 부르지 않는다(묶음의 `run_apply` 와 같은 규칙, ADR 0100).
    문서는 판이 남아 사람이 옛 판으로 되돌릴 수 있다.

    `record` 를 비우면 마지막으로 올린 기록(`docs/.push/<때>/push.json` 만 받는다). 작업이
    여럿이면(크면 나눠 올렸다) **먼저 전부를 함께 본다** — 문서 올리기의 계획인가 · 오류 줄이
    없나. 하나라도 틀리면 아무것도 넣지 않고, 다 깨끗하면 **차례로** 넣는다. 그 사이 플랫폼이
    뒤의 작업을 거절하면(누가 그 문서를 고침 — `failed`) 거기서 멈추고 어느 작업은 들어갔고
    어느 것은 안 들어갔는지 `message` 로 말한다 — 그대로 사람에게 전한다. 적용이 대기열에
    있으면(`waiting` — 받아들여졌고 거절이 아니다) 다시 부르면 그 적용에 묻고 이어서 넣는다.
    끝나면 **곧바로 대조한다**(`check` — `document_check` 와 같다, 본문을 다시 받지 않는다).
    사람이 화면에서 먼저 적용한 작업은 건너뛴다(`already`). 돌려주는 것: `applied`(작업마다
    `applied` · `already` · `unchanged` · `waiting` · `refused` · `failed` · `not_applied`) ·
    `all_applied` · `waiting` · `message` · `check`(`counts` · `all_same` · 다른 줄)."""
    folder = _work(work)
    path = sp_docpush.record_path(folder, record)
    chosen = _target(folder)
    pushed = pipeline._read_json(path, [])
    went = str((pushed or {}).get("platform") or "") if isinstance(pushed, dict) else ""
    if went and chosen.name and went != chosen.name:
        raise Stop(
            f"올린 플랫폼({went})과 이 작업의 지금 플랫폼({chosen.name})이 다릅니다 — "
            f"{chosen.name} 에 넣으려면 document_push 로 다시 올려 계획을 사람에게 다시 보인다"
        )
    return {
        "platform": chosen.shown,
        **sp_docpush.apply(folder, path, server=chosen.server, token=chosen.token),
    }


@mcp.tool()
def document_check(work: str, record: str = "") -> dict[str, Any]:
    """`document_push` 로 올린 것과 **서버의 지금 본문이 같은가** — 본문을 다시 받지 않는다(판
    · sha256 · 붙은 그림만). 로컬 파일을 플랫폼이 쓰는 꼴(그림 자리 → 붙은 첨부의
    `photo:<id>`)로 바꿔 sha256 을 견준다.

    `record` 를 비우면 마지막 기록. 줄마다 `same`(같음) · `different`(다름 — 적용 전 · 그 뒤
    누가 고침 · 그림이 안 붙음) · `not_written`(판 0) · `local_changed`(올린 뒤 로컬 파일이
    바뀜) · `error`. `all_same` 이 참이면 전부 같다."""
    folder = _work(work)
    path = sp_docpush.record_path(folder, record)
    chosen = _target(folder)
    return {
        "platform": chosen.shown,
        **sp_docpush.check(folder, path, server=chosen.server, token=chosen.token),
    }


def _inside_file(folder: Path, relative: str) -> Path:
    path = (folder / relative).resolve()
    if folder.resolve() not in path.parents or not path.is_file():
        raise Stop(f"작업 폴더 안의 파일이 아닙니다: {relative}")
    return path


# --------------------------------------------------------------------------
# 실행
# --------------------------------------------------------------------------


@mcp.tool()
def table_convert(work: str, mapping: str, source: str, name: str = "") -> dict[str, Any]:
    """대응 파일(03-대응/*.table.json)대로 원천 표를 **새 실행 폴더**로 옮긴다. 보고서(가린
    패턴)와 미해결 여부를 돌려준다. 고쳐 다시 돌리면 또 새 실행 폴더가 생긴다."""
    folder = _work(work)
    mapping_path = sp_work.inside(folder, mapping)
    source_path = _source(folder, source)
    run = sp_work.new_run(folder, name or source_path.stem)
    server, token = _maybe(folder)
    ok, report = sp_table.convert(
        mapping_path, source_path, run, server=server, token=token, root=folder
    )
    return {
        "run": run.relative_to(folder).as_posix(),
        "unresolved_empty": ok,
        "report": report,
        "brief": sp_table.brief(report),
    }


@mcp.tool()
def run_init(work: str, name: str, title: str = "", backfill: bool = False) -> str:
    """빈 실행 폴더 — 문서에서 뽑은 행을 `work_write` 로 채울 때.

    `backfill` 은 **수만 줄을 한 번에 넣을 때** 켠다 — 미리 보기는 계획만 보고(적용을 두 번
    돌지 않는다), 웹훅 · 감사는 묶음 한 건으로, 못 찾은 참조는 그 칸만 비운다. 평소 적재에는
    켜지 않는다(기본값이 더 엄하다: 전부 아니면 무 · 줄마다 기록).
    """
    folder = _work(work)
    run = sp_work.new_run(folder, name)
    pipeline.cmd_init(run, title=title or name, backfill=backfill)
    return f"만들었습니다: {run.relative_to(folder).as_posix()}"


@mcp.tool()
def hub_pull(work: str, group: str | list[str], name: str = "") -> str:
    """허브가 내보낸 사이드바 묶음(PLM 기준정보면 `plm`)을 **새 실행 폴더로** 받는다 — 이 PC 가
    쌍둥이 플랫폼에 넣을 때. 그 뒤는 `run_validate` → `run_preview` → 사람이 「좋다」 하면
    `run_apply`. 받은 타입은
    받는 플랫폼에서 허브 관리가 되어 거기서는 못 고친다. env 에 SP_HUB_SERVER · SP_HUB_TOKEN 이
    있어야 한다.

    **묶음을 여럿 적어도 된다**(`["plm", "core"]`) — 코어를 축별로 나눠 둔 허브에서 하나씩
    받으면 축끼리 가리키는 참조 때문에 어느 쪽도 못 받는다."""
    folder = _work(work)
    hub = pipeline.setting("SP_HUB_SERVER")
    token = pipeline.setting("SP_HUB_TOKEN")
    if not hub or not token:
        raise Stop(
            "허브에서 받으려면 MCP 설정의 env 에 SP_HUB_SERVER · SP_HUB_TOKEN 이 있어야 합니다"
        )
    wanted = [group] if isinstance(group, str) else list(group)
    run = sp_work.new_run(folder, name or f"허브-{'-'.join(wanted)}")
    text = pipeline.cmd_pull(run, hub=hub, hub_token=token, group=wanted)
    return f"{text}\n실행: {run.relative_to(folder).as_posix()}"


@mcp.tool()
def run_validate(work: str, run: str, ask_platform: bool = True) -> dict[str, Any]:
    """보내기 전 검사 — 식별자 겹침 · 관계 행의 칸 · 확신도 · 출처 · 미해결.

    `run` 은 `runs/<이름>` · 그 이름 · 날짜를 뺀 이름(하나뿐이면) 모두 된다. 플랫폼 칸과 겹친
    속성 키(`status` 등) · 수명이 아닌 `status` 값 · 이름이 빈 새 객체 행도 오류로 잡는다.

    `ask_platform` 이면(기본) **끝점이 풀리는지도 플랫폼에 묻는다** — 가리키는 것이 없거나
    이름이 여럿과 맞는 것을 여기서 잡는다. 이름이 빈 행이 이미 있는 객체를 고치는 것인지도.
    실행의 정의 파일이 플랫폼의 지금 정의와 다른 칸(이름 · 설명 · 도움말 · 단위 · 고를 값)이
    있으면 「정의 파일이 오래됐을 수 있음」 경고 — 바꾸려던 것이 아니면 `platform_schema` 로
    받아 `02-정의` 를 갱신한다(이대로 넣으면 사람이 화면에서 고친 값을 되돌린다).
    예전에는 미리 보기에서야 알았고, 미리 보기는 계획을 세우느라 몇 분이 걸린다. `SP_SERVER` ·
    `SP_TOKEN` 이 없으면 모양만 본다.
    """
    folder = _work(work)
    server, token = _maybe(folder) if ask_platform else ("", "")
    ok, report = pipeline.cmd_validate(_run(folder, run), server=server, token=token)
    return {"ok": ok, "report": report}


@mcp.tool()
def run_preview(work: str, run: str) -> dict[str, Any]:
    """플랫폼에 **아무것도 저장하지 않고** 미리 본다. **요약을 사람에게 보이고 묻는다** —
    어느 플랫폼에(`platform` 먼저), 정의 변경 · 경고(「비슷한 정의」 · 「같은 칸 다른 모양」
    이면 따로 묻는다), 타입마다 새로 · 고침 · 그대로 · 오류, 끊을 선 · 사라질 것.

    사람이 **「좋다 · 적용해」** 라고 하면 `run_apply(work, run)` — 이 계획 그대로 넣는다.
    사람이 화면에서 보겠다면 `apply_on_screen`(그 플랫폼 화면 「작업」 에 이 계획이 펼쳐진 채로
    열린다 — 「적용」 을 누른다), 명령 창이 편하면 `apply_command`.
    """
    folder = _work(work)
    path = _run(folder, run)
    chosen = _target(folder)
    ok, summary = pipeline.cmd_preview(
        path, server=chosen.server, token=chosen.token, platform=chosen.name
    )
    seen = pipeline._read_json(path / pipeline.PREVIEW, [])
    job = (
        str(((seen or {}).get("result") or {}).get("job_id") or "")
        if isinstance(seen, dict)
        else ""
    )
    return {
        "ok": ok,
        # **어디에 미리 봤는지를 먼저** — 사람은 숫자보다 그것을 먼저 확인해야 한다.
        "platform": chosen.shown,
        "summary": summary,
        "apply_on_screen": pipeline.jobs_link(chosen.server, job) if ok and job else None,
        "apply_command": (pipeline.command_line("apply", f'"{path}"') if ok else None),
        "note": "요약을 사람에게 보이고 묻는다 — 「좋다 · 적용해」 면 run_apply(work, run). "
        "화면에서 하겠다면 apply_on_screen 에서 「적용」(계획을 본 사람 — 이 토큰의 주인 — "
        "으로 로그인해 있어야 한다), 명령 창이면 apply_command.",
    }


@mcp.tool()
def run_apply(work: str, run: str) -> dict[str, Any]:
    """`run_preview` 로 미리 본 계획을 **적용한다** — **사람이 대화에서 그 요약을 보고 「좋다 ·
    적용해」 라고 한 뒤에만** 부른다. 사람의 말 없이, 짐작으로, 앞선 다른 실행의 「좋다」 로,
    또는 오류가 있는 미리 보기에 부르지 않는다(ADR 0100).

    **미리 본 그 계획 작업**을 넣는다 — 화면의 「적용」 과 같은 길(같은 파일 · 같은 지문).
    넣는 곳은 미리 본 플랫폼이다. 보내지 않는 것: 미리 본 뒤 파일이 바뀜 · 미리 보기 오류 ·
    정의 확정 전(확정 뒤 바뀜) · **실행이 싣는 정의가 지금 확정한 정의가 아님**(확정 뒤 다시
    변환) · **미리 본 뒤 이 작업의 넣을 곳을 바꿈**(`work_platform` — 그곳에서 다시 미리
    본다) · 이미 적용한 실행 · 같은 묶음을 다른 실행에서 이미 적용함 · 닫은 실행. 그 사이 누가
    바꿔 계획과 달라졌으면 플랫폼이 거절한다(`failed` — 다시 미리 보고 다시 묻는다). 단
    **백필(가벼운 미리 보기)은 지문이 없어** 적용할 때 다시 판정한다 — 그 사이 바뀐 것을
    거절하지 않는다. 화면에서 먼저 적용했으면 또 넣지 않는다(`already`).

    돌려주는 것: `state`(`applied` · `already` · `waiting` · `refused` · `failed`) ·
    `applied` · `summary` · `run_id`(넣은 판 — 되돌릴 때 `run_undo` 에). **`waiting` 은
    거절이 아니다** — 플랫폼이 받았고 대기열에 있다(워커가 바쁨). 다시 적용하지 말고 그 말을
    그대로 전한다 — `work_status` 가 끝나면 「적용함」(실패면 「적용 거절됨」)으로 바꾼다."""
    folder = _work(work)
    path = _run(folder, run)
    sp_work.before_apply(folder, path)
    seen = pipeline.preview_platform(path)
    chosen = pipeline.target(seen) if seen else _target(folder)
    out = pipeline.cmd_apply_plan(path, server=chosen.server, token=chosen.token)
    out.pop("result", None)
    return {"platform": chosen.shown, **out}


@mcp.tool()
def run_compare(work: str, gold: str, run: str, record: bool = False) -> dict[str, Any]:
    """**사람이 확정한 정답 실행**과 새 실행을 견준다 — 지시문 · 규약 · 모델을 바꾼 뒤 추출이
    나아졌나(ADR 0114). 플랫폼에 묻지 않는다(두 폴더만 읽는다).

    `gold` 는 이 작업의 `runs/<이름>`, 또는 다른 작업(그룹 작업 폴더)의 `<작업>/runs/<이름>` —
    정답 판은 대개 그룹 작업 폴더에 둔다. `run` 은 새로 뽑은 이 작업의 실행.

    줄은 플랫폼 계획과 같은 규칙(id → 식별자 → 옛 식별자, 식별자 없는 행만 이름)으로 맞추고,
    타입마다 맞춘 · **빠진** · 더 생긴 행, 칸 일치율(틀린 칸 · 빠진 칸), 틀린 참조, 관계의 틀린
    연결, 미해결, **확신도 구간별 정답률**, 정의(타입 · 속성 · 관계 종류)를 낸다. 날짜는 표기가
    달라도 같은 날이면 같다. 식별자 · 관계 끝 · 참조는 플랫폼처럼 글자 그대로(앞뒤 빈칸만 뗀다)
    맞추고, 대소문자만 다른 것은 맞춤이 아니라 「대소문자만 다름」 으로 따로 센다(플랫폼에서는
    다른 객체가 된다).

    `summary` 를 사람에게 그대로 보인다. `record=true` 면 결정기록에 `record_line` 한 줄을
    남긴다 — 지시문 · 모델을 바꿔 표본을 다시 뽑았을 때(같은 모양으로 쌓여 추세가 보인다).
    정답 실행은 고치지 않는다."""
    folder = _work(work)
    head, _slash, rest = gold.strip().strip("/").partition("/")
    if rest and head != sp_work.RUNS:
        gold_path = sp_work.find_run(_work(head), rest)
    else:
        gold_path = _run(folder, gold)
    path = _run(folder, run)
    if gold_path.resolve() == path.resolve():
        raise Stop("정답 실행과 새 실행이 같은 폴더입니다")
    result = sp_compare.compare(gold_path, path)
    recorded = ""
    if record:
        recorded = sp_work.record(
            folder,
            topic=f"추출 견주기 — {path.name}",
            decision=result["record_line"],
            reason=f"정답 판: {gold_path.relative_to(_root()).as_posix()}",
            decided_by="(측정 — run_compare)",
        )
    return {"summary": sp_compare.summary(result), "recorded": recorded or None, **result}


@mcp.tool()
def run_close(work: str, run: str, reason: str) -> str:
    """**쓰지 않을 실행을 닫는다** — 작업 상태의 할 일에서 빠지고 다시 미리 보지 않는다. 지우지
    않는다(무엇을 했는지 남는다). 고쳐서 새 실행을 만든 뒤의 옛 실행 · 같은 묶음을 이미 적용한
    실행에 쓴다. `reason` 에 왜 닫는지. 적용한 실행은 닫지 않는다(되돌리려면 `run_undo`)."""
    folder = _work(work)
    return sp_work.close(folder, _run(folder, run), reason=reason)


@mcp.tool()
def runs_list(limit: int = 20, platform: str = "") -> dict[str, Any]:
    """**넣은 판들** — 되돌릴 번호를 여기서 찾는다(적용한 것만, 최근 것부터).

    `platform` 은 등록한 플랫폼 이름 — 하나뿐이면 생략한다."""
    chosen = _target(platform=platform)
    ok, text = pipeline.cmd_runs(server=chosen.server, token=chosen.token, limit=limit)
    return {"ok": ok, "platform": chosen.shown, "runs": text}


@mcp.tool()
def run_undo(run_id: str, platform: str = "") -> dict[str, Any]:
    """넣은 판 하나를 되돌리면 **무엇이 되돌아가나** — 계획만. 아무것도 안 바뀐다.

    **요약을 사람에게 보이고 묻는다**(건너뛰는 줄의 이유도 함께). 사람이 「되돌려」 라고 하면
    `run_undo_apply(run_id, plan_job)` — 이 계획 그대로 되돌린다(적용과 같은 규칙이다).
    명령 창이 편하면 `undo_command`, 화면이면 `on_screen`.
    """
    chosen = _target(platform=platform)
    # 판 번호는 uuid 꼴만 — 번호 자리에 주소를 이어 붙여 계획 대신 적용을 부르지 못하게.
    run_id = pipeline.job_uuid(run_id, "되돌릴 판의 번호")
    ok, summary, job = pipeline.undo_job(run_id, server=chosen.server, token=chosen.token)
    where = f" --platform {chosen.name}" if chosen.name else ""
    return {
        "ok": ok,
        "platform": chosen.shown,
        "summary": summary,
        "plan_job": job if ok else None,
        "on_screen": pipeline.jobs_link(chosen.server, job) if ok and job else None,
        "undo_command": (
            pipeline.command_line("undo", f"{run_id}{where}", "--apply") if ok else None
        ),
        "note": "요약을 사람에게 보이고 묻는다 — 「되돌려」 면 run_undo_apply(run_id, "
        "plan_job). 명령 창이면 undo_command, 화면이면 on_screen.",
    }


@mcp.tool()
def run_undo_apply(run_id: str, plan_job: str, platform: str = "") -> dict[str, Any]:
    """`run_undo` 가 보인 되돌리기 계획을 **적용한다** — **사람이 대화에서 그 요약을 보고
    「되돌려」 라고 한 뒤에만** 부른다. 사람의 말 없이 · 짐작으로 부르지 않는다(ADR 0100).

    `plan_job` 은 `run_undo` 가 준 그 계획 — 그 판의 되돌리기 계획이 아니면 보내지 않는다.
    그 사이 누가 고쳐 계획과 달라졌으면 플랫폼이 거절한다(`failed` — `run_undo` 로 다시 보고
    다시 묻는다). 이미 되돌렸으면 `already`. 대기열에 있으면 `waiting`(거절이 아니다 — 다시
    부르지 말고 그 플랫폼 화면 「작업」 에서 끝났는지 본다). 그 사이 남이 고친 줄은 되돌리지
    않고 이유가 줄에 온다. 돌려주는 것: `state` · `undone` · `summary`."""
    chosen = _target(platform=platform)
    out = pipeline.cmd_undo_apply(run_id, plan_job, server=chosen.server, token=chosen.token)
    out.pop("result", None)
    return {"platform": chosen.shown, **out}


if __name__ == "__main__":
    mcp.run()
