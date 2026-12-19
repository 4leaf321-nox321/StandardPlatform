"""표 → 실행 폴더(`pipeline/sp_table.py`) — **규칙으로 옮기고, 짐작하지 않는다.**

값 · 코드는 전부 지어낸 것이다. 모양(한 행에 프로젝트 · 과제 · 모델, 이름에 박힌 조각)만
실제 원천을 따른다 — 사내 데이터는 저장소에 두지 않는다.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.conftest import Signed, bundle_import, patched_pipeline

PIPELINE_DIR = Path(__file__).resolve().parents[3] / "pipeline"
SERVER = "http://platform.test"


def _load() -> Any:
    # sp_table 은 옆 파일 sp_pipeline 을 import 한다 — 스크립트로 돌 때처럼 폴더를 길에 둔다.
    if str(PIPELINE_DIR) not in sys.path:
        sys.path.insert(0, str(PIPELINE_DIR))
    spec = importlib.util.spec_from_file_location(
        "sp_table_under_test", PIPELINE_DIR / "sp_table.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


table = _load()

HEADER = (
    "프로젝트명,과제코드,과제명,과제상태,SRA실적일,개발모델유형,개발모델명,"
    "CS인증대상과제,시험Plan,Test진행상태,DESCRIPTION"
)
ROWS = [
    # 한 과제에 Basic + RC — CS 인증 대상이 행마다 다르다(모델 칸이라 갈려도 된다).
    "P-알파,tk-001,알파,정상완료,2026-01-05,Basic,SM-X100A_KOR_SKT,임원협의,t100,완료,",
    "P-알파,TK-001,알파,정상완료,2026-01-05,RC,SM-X100A_D1_KOR_KTF,비대상,T100,진행,설명",
    "P-알파,TK-002,베타_12,정상완료,Skip,파생,SM-X100A_EUR_12_MEA,비대상,T100,완료,",
    "",
    "P-베타,TK-003,감마_C2,정상진행,-,파생,SM-X200B_NA_C2_ATT,비대상,T100,진행,",
    # Skip 인데 리비전이 없다 — 검증 위반.
    "P-베타,TK-004,델타,정상완료,Skip,파생,SM-X200B_NA_ATT,비대상,T100,완료,",
    # 과제명 끝(_RR)과 리비전 조각(QQ)이 다르다 — 조각이 밀렸다.
    "P-베타,TK-005,엡실론_RR,정상완료,2026.02.03,파생,SM-X200B_CHN_QQ_CMC,비대상,T100,완료,",
    # 사전에 없는 지역 · 날짜가 아닌 날짜.
    "P-베타,TK-006,제타,지연완료,2026-13-01,MU,OL-X300_ZZZ_SP2,비대상,T100,완료,",
]


def _mapping(slugs: dict[str, str], *, ontology: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "format": "sp-table/1",
        "title": "시험 표",
        "workspace_slug": "cae",
        "dictionaries": {"region": ["KOR", "NA", "EUR", "CHN", "MEA", "ALL"]},
        "parsers": {
            "model_name": {
                "column": "개발모델명",
                "separator": "_",
                "rare_below": 2,
                "slots": [
                    {"name": "base", "kinds": {"SM": "^SM-", "OL": "^OL-"}},
                    {"name": "marker", "optional": True, "values": ["D1", "D2"]},
                    {"name": "region", "dictionary": "region"},
                    {
                        "name": "revision",
                        "optional": True,
                        "kinds": {
                            "OS 버전": "^[0-9]{2}$",
                            "차수": "^[A-Z][0-9]$",
                            "기호": "^[A-Z]{2}$",
                        },
                    },
                    {"name": "carrier"},
                ],
                "checks": [
                    {"slot": "revision", "suffix_of": "과제명", "joiner": "_"},
                    {"require": "revision", "when_column": "SRA실적일", "in": ["Skip"]},
                ],
            }
        },
        "types": [
            {
                "type_slug": slugs["project"],
                "key": {"column": "프로젝트명"},
                "label": {"column": "프로젝트명"},
            },
            {
                "type_slug": slugs["site"],
                "key": {"column": "시험Plan", "upper": True},
            },
            {
                "type_slug": slugs["task"],
                "key": {"column": "과제코드", "upper": True},
                "label": {"column": "과제명"},
                "fields": {
                    "project": {"key_of": slugs["project"]},
                    "task_status": {"column": "과제상태"},
                    "sra_on": {"column": "SRA실적일", "date": True, "blank": ["Skip", "-"]},
                    "sra_kind": {
                        "column": "SRA실적일",
                        "map": {"<date>": "실적", "Skip": "면제", "-": "미도래"},
                    },
                    "test_site": {"key_of": slugs["site"]},
                },
            },
            {
                "type_slug": slugs["model"],
                "key": {"column": "개발모델명"},
                "fields": {
                    "task": {"key_of": slugs["task"]},
                    "model_kind": {"column": "개발모델유형"},
                    "cs_target": {"column": "CS인증대상과제"},
                    "test_progress": {"column": "Test진행상태"},
                    "description": {"column": "DESCRIPTION"},
                    "series": {"parser": "model_name", "slot": "base", "part": "kind"},
                    "base_code": {"parser": "model_name", "slot": "base"},
                    "rc_marker": {"parser": "model_name", "slot": "marker"},
                    "region": {"parser": "model_name", "slot": "region"},
                    "model_revision": {"parser": "model_name", "slot": "revision"},
                    "model_revision_kind": {
                        "parser": "model_name",
                        "slot": "revision",
                        "part": "kind",
                    },
                    "carrier": {"parser": "model_name", "slot": "carrier"},
                },
            },
        ],
    }
    if ontology:
        body["ontology"] = ontology
    return body


SLUGS = {"project": "t_project", "site": "t_site", "task": "t_task", "model": "t_model"}


def _files(
    tmp_path: Path,
    mapping: dict[str, Any],
    rows: list[str] | None = None,
    *,
    encoding: str = "utf-8-sig",
) -> tuple[Path, Path]:
    source = tmp_path / "표.csv"
    source.write_bytes("\n".join([HEADER, *(ROWS if rows is None else rows)]).encode(encoding))
    mapping_path = tmp_path / "표.table.json"
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    return mapping_path, source


def _objects(run: Path, slug: str) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for file in sorted((run / "objects").glob(f"{slug}*.json")):
        for row in json.loads(file.read_text(encoding="utf-8"))["rows"]:
            rows[row["key"]] = row
    return rows


def test_한_행을_타입마다_나누고_이름의_조각을_칸에_넣는다(tmp_path: Path) -> None:
    mapping_path, source = _files(tmp_path, _mapping(SLUGS))
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)
    assert ok is True, report

    manifest = json.loads((run / "bundle.json").read_text(encoding="utf-8"))
    # 참조되는 것이 먼저 — 대응 파일에 적은 차례가 넣는 차례다.
    assert manifest["objects_order"] == list(SLUGS.values())
    assert manifest["sources"][0]["rows"] == 7
    assert "task ← t_task 의 식별자" in manifest["notes"]

    assert set(_objects(run, "t_project")) == {"P-알파", "P-베타"}
    # 대문자로 맞춘 식별자 — 원천의 tk-001 · TK-001 · t100 · T100 이 하나씩이 된다.
    assert set(_objects(run, "t_site")) == {"T100"}
    tasks = _objects(run, "t_task")
    assert len(tasks) == 6
    assert tasks["TK-001"]["project"] == "P-알파"
    assert tasks["TK-001"]["_note"] == "2행에서 모음"
    assert tasks["TK-001"]["_source"] == {"file": "표.csv", "row": 2}
    assert tasks["TK-002"]["sra_on"] is None and tasks["TK-002"]["sra_kind"] == "면제"
    assert tasks["TK-003"]["sra_kind"] == "미도래"
    assert tasks["TK-005"]["sra_on"] == "2026-02-03" and tasks["TK-005"]["sra_kind"] == "실적"

    models = _objects(run, "t_model")
    assert len(models) == 7
    basic = models["SM-X100A_KOR_SKT"]
    assert basic["label"] == "SM-X100A_KOR_SKT" and basic["task"] == "TK-001"
    assert (basic["region"], basic["carrier"], basic["rc_marker"]) == ("KOR", "SKT", None)
    assert basic["description"] is None
    rc = models["SM-X100A_D1_KOR_KTF"]
    # 마커가 지역을 한 칸 민다 — 위치로 자르면 D1 이 지역이 된다.
    assert (rc["rc_marker"], rc["region"], rc["carrier"]) == ("D1", "KOR", "KTF")
    assert rc["cs_target"] == "비대상" and basic["cs_target"] == "임원협의"
    os_version = models["SM-X100A_EUR_12_MEA"]
    # 마지막 자리의 MEA 는 지역 사전에 있어도 사업자다.
    assert os_version["region"] == "EUR" and os_version["carrier"] == "MEA"
    assert (os_version["model_revision"], os_version["model_revision_kind"]) == (
        "12",
        "OS 버전",
    )
    assert models["SM-X200B_NA_C2_ATT"]["model_revision_kind"] == "차수"
    assert models["SM-X100A_KOR_SKT"]["series"] == "SM"
    assert models["SM-X100A_KOR_SKT"]["base_code"] == "SM-X100A"

    # 못 읽은 모델도 들어간다 — 조각 칸만 비운다.
    for broken in ("SM-X200B_NA_ATT", "SM-X200B_CHN_QQ_CMC", "OL-X300_ZZZ_SP2"):
        assert models[broken]["region"] is None and models[broken]["carrier"] is None
        assert models[broken]["task"]
    assert json.loads((run / "unresolved.json").read_text(encoding="utf-8")) == []


def test_보고서는_값을_가린_패턴으로만_적는다(tmp_path: Path) -> None:
    mapping_path, source = _files(tmp_path, _mapping(SLUGS))
    run = tmp_path / "run"
    _, report = table.convert(mapping_path, source, run)
    assert (run / "table-report.txt").read_text(encoding="utf-8").strip() == report.strip()

    assert "원천: 7행(빈 행 1)" in report
    assert "[해석 model_name] 개발모델명 7행 · 읽음 4 · 못 읽음 3" in report
    assert "못 나눔(조각 3개) 1: AA-A999_AAA_AA9 1" in report
    assert "검증: revision 이(가) 과제명 의 끝과 다름 1: AA-A999A_AAA_AA_AAA 1" in report
    assert "검증: SRA실적일 이(가) Skip 인데 revision 없음 1: AA-A999A_AA_AAA 1" in report
    assert "OS 버전 1" in report and "차수 1" in report
    assert "칸 sra_on — 날짜가 아닌 값 1: 9999-99-99 1" in report
    assert "칸 sra_kind — 대응 없는 값 1: 9999-99-99 1" in report
    # 원천의 값은 한 글자도 없다.
    for secret in ("SM-X", "OL-X", "TK-00", "알파", "P-베타", "T100", "SKT", "2026"):
        assert secret not in report


def test_같은_식별자인데_값이_갈리면_짐작하지_않고_미해결로(tmp_path: Path) -> None:
    rows = [
        *ROWS,
        "P-베타,TK-001,알파,지연완료,2026-01-05,파생,SM-X100A_KOR_LGT,비대상,T100,완료,",
    ]
    mapping_path, source = _files(tmp_path, _mapping(SLUGS), rows)
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)
    assert ok is False
    assert "값이 갈린 칸 2 (project 1 · task_status 1)" in report

    task = _objects(run, "t_task")["TK-001"]
    # 갈린 칸은 안 보낸다 — 플랫폼 값을 건드리지 않는다.
    assert "task_status" not in task and "project" not in task
    unresolved = json.loads((run / "unresolved.json").read_text(encoding="utf-8"))
    status = next(one for one in unresolved if one["what"].endswith("task_status"))
    assert status["options"] == ["정상완료", "지연완료"]
    assert status["_source"]["rows"] == [[2, 3], [10]]

    ok, text = table.pipeline.cmd_validate(run)
    assert ok is False and "미해결 2건" in text


def test_CP949_로_저장한_표도_읽는다(tmp_path: Path) -> None:
    mapping_path, source = _files(tmp_path, _mapping(SLUGS), encoding="cp949")
    ok, report = table.convert(mapping_path, source, tmp_path / "run")
    assert ok is True
    assert "cp949" in report


def test_한_파일의_행_수를_넘으면_나눠_쓴다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(table.pipeline, "MAX_ROWS", 3)
    mapping_path, source = _files(tmp_path, _mapping(SLUGS))
    run = tmp_path / "run"
    table.convert(mapping_path, source, run)
    names = sorted(one.name for one in (run / "objects").glob("t_model*.json"))
    assert names == ["t_model-001.json", "t_model-002.json", "t_model-003.json"]
    assert len(_objects(run, "t_model")) == 7
    assert (run / "objects" / "t_project.json").exists()


def test_대응_파일이_틀리면_무엇이_틀렸는지_말하고_멈춘다(tmp_path: Path) -> None:
    broken = _mapping(SLUGS)
    broken["types"][2]["fields"]["task_status"] = {"column": "과제 상태"}
    mapping_path, source = _files(tmp_path, broken)
    with pytest.raises(table.Stop, match="열 '과제 상태' 가 원천에 없습니다"):
        table.convert(mapping_path, source, tmp_path / "run")
    assert not (tmp_path / "run").exists()

    broken = _mapping(SLUGS)
    broken["types"][3]["fields"]["region"] = {"parser": "model_name", "slot": "area"}
    mapping_path, source = _files(tmp_path, broken)
    with pytest.raises(table.Stop, match="조각 'area' 가 해석기에 없습니다"):
        table.convert(mapping_path, source, tmp_path / "run")


def test_원래_종류가_많은_조각은_드문_값_목록에서_뺄_수_있다(tmp_path: Path) -> None:
    """기본 모델코드는 거의 다 드물다 — 목록이 수천 줄이 되면 정작 드문 사업자가 묻힌다."""
    mapping = _mapping(SLUGS)
    mapping["parsers"]["model_name"]["rare_below"] = 3
    _, noisy = table.convert(*_files(tmp_path, mapping), tmp_path / "noisy")
    mapping["parsers"]["model_name"]["slots"][0]["rare_below"] = 0
    _, quiet = table.convert(*_files(tmp_path, mapping), tmp_path / "quiet")

    def block(report: str, slot: str) -> str:
        return report.split(f"조각 {slot}:", 1)[1].split("조각 ", 1)[0]

    assert "3행 미만인 값" in block(noisy, "base")
    assert "3행 미만인 값" not in block(quiet, "base")
    assert "3행 미만인 값" in block(quiet, "carrier")


def test_두_갈래로_읽히는_이름은_고르지_않는다() -> None:
    parser = table.Parser(
        "code",
        {
            "column": "코드",
            "slots": [
                {"name": "head"},
                {"name": "a", "optional": True, "pattern": "^X"},
                {"name": "b", "optional": True, "pattern": "^X"},
                {"name": "tail"},
            ],
        },
        {},
        ["코드"],
    )
    assert parser.parse(2, {"코드": "H_X1_T"}).failure == "두 갈래로 읽힘"
    assert parser.parse(3, {"코드": "H_X1_X2_T"}).slots["b"] == ("X2", None)
    assert parser.parse(4, {"코드": "H"}).failure == "못 나눔(조각 1개)"


# --------------------------------------------------------------------------
# 만든 실행 폴더가 플랫폼에 그대로 들어가나
# --------------------------------------------------------------------------


@pytest.fixture
def platform(client: TestClient) -> Iterator[None]:
    """정제 도구가 TestClient 앱에 말한다 — 작업을 물을 때마다 워커가 한 바퀴 돈다."""
    with patched_pipeline(table.pipeline, client):
        yield


def _ontology(slugs: dict[str, str]) -> dict[str, Any]:
    return {
        "groups": [],
        "types": [
            {"slug": slugs["project"], "label": "프로젝트", "key_policy": "required"},
            {"slug": slugs["site"], "label": "시험 주체", "key_policy": "required"},
            {
                "slug": slugs["task"],
                "label": "과제",
                "key_policy": "required",
                "properties": [
                    {
                        "key": "project",
                        "label": "프로젝트",
                        "data_type": "object_ref",
                        "ref_type_slug": slugs["project"],
                    },
                    {
                        "key": "task_status",
                        "label": "과제상태",
                        "data_type": "enum",
                        "enum_options": ["정상진행", "지연진행", "정상완료", "지연완료"],
                    },
                    {"key": "sra_on", "label": "SRA 실적일", "data_type": "date"},
                    {
                        "key": "sra_kind",
                        "label": "SRA 구분",
                        "data_type": "enum",
                        "enum_options": ["실적", "면제", "미도래"],
                    },
                    {
                        "key": "test_site",
                        "label": "시험 주체",
                        "data_type": "object_ref",
                        "ref_type_slug": slugs["site"],
                    },
                ],
            },
            {
                "slug": slugs["model"],
                "label": "개발모델",
                "key_policy": "required",
                "properties": [
                    {
                        "key": "task",
                        "label": "과제",
                        "data_type": "object_ref",
                        "ref_type_slug": slugs["task"],
                    },
                    {
                        "key": "model_kind",
                        "label": "유형",
                        "data_type": "enum",
                        "enum_options": ["Basic", "RC", "MU", "파생"],
                    },
                    {"key": "cs_target", "label": "CS", "data_type": "text"},
                    {"key": "test_progress", "label": "진행", "data_type": "text"},
                    {
                        "key": "series",
                        "label": "계열",
                        "data_type": "enum",
                        "enum_options": ["SM", "OL"],
                    },
                    {"key": "base_code", "label": "기본", "data_type": "text"},
                    {"key": "rc_marker", "label": "마커", "data_type": "text"},
                    {"key": "region", "label": "지역", "data_type": "text"},
                    {"key": "model_revision", "label": "리비전", "data_type": "text"},
                    {
                        "key": "model_revision_kind",
                        "label": "리비전 종류",
                        "data_type": "text",
                    },
                    {"key": "carrier", "label": "사업자", "data_type": "text"},
                ],
            },
        ],
        "relation_types": [],
    }


def test_만든_실행_폴더가_미리_보기와_적용을_통과한다(
    client: TestClient, admin: Signed, platform: None, tmp_path: Path
) -> None:
    tag = uuid.uuid4().hex[:6]
    slugs = {name: f"{slug}_{tag}" for name, slug in SLUGS.items()}
    (tmp_path / "ontology.json").write_text(
        json.dumps(_ontology(slugs), ensure_ascii=False), encoding="utf-8"
    )
    mapping = _mapping(slugs, ontology="ontology.json")
    mapping["workspace_slug"] = admin.workspace
    mapping_path, source = _files(tmp_path, mapping)
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)
    assert ok is True, report

    made = client.post(
        "/api/auth/tokens",
        json={"name": f"table-{tag}", "scopes": ["read", "objects:write", "ontology:write"]},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    token = made.json()["token"]

    ok, text = table.pipeline.cmd_preview(run, server=SERVER, token=token)
    assert ok is True, text
    ok, text = table.pipeline.cmd_apply(run, server=SERVER, token=token)
    assert ok is True, text

    listed = client.get(
        f"/api/objects/{slugs['model']}", params={"limit": 50}, headers=admin.headers
    )
    assert listed.status_code == 200, listed.text
    models = {one["key"]: one for one in listed.json()["items"]}
    assert len(models) == 7
    rc = models["SM-X100A_D1_KOR_KTF"]
    assert rc["description"] == "설명"
    assert rc["properties"]["rc_marker"] == "D1" and rc["properties"]["region"] == "KOR"
    # 참조 칸은 식별자로 적었고 플랫폼이 객체로 풀었다.
    assert rc["properties"]["task"]


def test_코어를_가리키는_칸은_식별자와_맞추고_못_맞춘_것은_비우고_말한다(
    tmp_path: Path,
) -> None:
    """그룹 표는 코어 코드를 줄여 쓰거나 틀리게 적는다 — 그대로 보내면 묶음 전체가 막힌다."""
    (tmp_path / "keys.txt").write_text(
        "SM-A1_KOR_SKT\nSM-B2_NA_ATT\nSM-B2_EUR_VOD\n", encoding="utf-8"
    )
    header = "의뢰번호,모델명"
    rows = [
        "R-1,SM-A1_KOR_SKT",  # 그대로
        "R-2,sm-a1_kor_skt",  # 대소문자만 다름
        "R-3,SM-A1",  # 앞부분이 하나
        "R-4,SM-B2",  # 앞부분이 둘 — 고르지 않는다
        "R-5,OL-Z9",  # 없음
    ]
    source = tmp_path / "의뢰.csv"
    source.write_text("\n".join([header, *rows]), encoding="utf-8-sig")
    mapping: dict[str, Any] = {
        "format": "sp-table/1",
        "workspace_slug": "cae",
        "types": [
            {
                "type_slug": "cae_request",
                "key": {"column": "의뢰번호"},
                "fields": {
                    "model": {
                        "column": "모델명",
                        "match": {"keys": "@keys.txt", "prefix": True},
                    }
                },
            }
        ],
    }
    mapping_path = tmp_path / "의뢰.table.json"
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")

    ok, report = table.convert(mapping_path, source, tmp_path / "run")
    assert ok is True, report
    requests = _objects(tmp_path / "run", "cae_request")
    assert {key: row["model"] for key, row in requests.items()} == {
        "R-1": "SM-A1_KOR_SKT",
        "R-2": "SM-A1_KOR_SKT",
        "R-3": "SM-A1_KOR_SKT",
        "R-4": None,
        "R-5": None,
    }
    assert (
        "[참조 대조] cae_request.model → @keys.txt 5행 — "
        "그대로 1 · 대소문자만 다름 1 · 앞부분이 하나 1 · 여러 개 1 · 없음 1"
    ) in report
    assert "여러 개 1: AA-A9 1" in report and "없음 1: AA-A9 1" in report
    for secret in ("SM-B2", "OL-Z9"):
        assert secret not in report

    # 사람에게 물으려면 unresolved — 미해결이 넣기를 막는다.
    mapping["types"][0]["fields"]["model"]["match"]["on_missing"] = "unresolved"
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    ok, _ = table.convert(mapping_path, source, tmp_path / "run2")
    assert ok is False
    unresolved = json.loads(
        (tmp_path / "run2" / "unresolved.json").read_text(encoding="utf-8")
    )
    assert [one["_source"]["rows"] for one in unresolved] == [[5], [6]]


def test_참조_대조는_플랫폼에서_식별자를_받는다(
    client: TestClient, admin: Signed, platform: None, tmp_path: Path
) -> None:
    tag = uuid.uuid4().hex[:6]
    kind = f"core_{tag}"
    made = bundle_import(
        client,
        admin,
        {
            "ontology": {
                "groups": [],
                "types": [{"slug": kind, "label": "코어", "key_policy": "required"}],
                "relation_types": [],
            },
            "objects": [
                {
                    "type_slug": kind,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "K-1", "label": "하나"}],
                }
            ],
            "apply": True,
        },
    )
    assert made["applied"] is True, made
    token = client.post(
        "/api/auth/tokens",
        json={"name": f"match-{tag}", "scopes": ["read"]},
        headers=admin.headers,
    ).json()["token"]
    source = tmp_path / "표.csv"
    source.write_text("번호,코어\nA,k-1\nB,K-2\n", encoding="utf-8-sig")
    mapping_path = tmp_path / "표.table.json"
    mapping_path.write_text(
        json.dumps(
            {
                "format": "sp-table/1",
                "types": [
                    {
                        "type_slug": "cae_x",
                        "key": {"column": "번호"},
                        "fields": {"core": {"column": "코어", "match": {"keys": kind}}},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(table.Stop, match="SP_SERVER"):
        table.convert(mapping_path, source, tmp_path / "no-server")
    _, report = table.convert(
        mapping_path, source, tmp_path / "run", server=SERVER, token=token
    )
    rows = _objects(tmp_path / "run", "cae_x")
    assert rows["A"]["core"] == "K-1" and rows["B"]["core"] is None
    assert "대소문자만 다름 1 · 없음 1" in report


def test_말로_전할_요약은_수와_열_이름뿐이다(tmp_path: Path) -> None:
    """보고서 파일을 들고 나올 수 없는 자리 — 사람이 읽어 전할 몇 줄. 값은 없어야 한다."""
    mapping_path, source = _files(tmp_path, _mapping(SLUGS))
    _, report = table.convert(mapping_path, source, tmp_path / "run")
    short = table.brief(report)
    assert short.splitlines()[0] == "t_project: 객체 2 · 식별자가 빈 행 0 · 값이 갈린 칸 0"
    assert "해석 model_name: 개발모델명 7행 · 읽음 4 · 못 읽음 3" in short
    assert "  못 나눔(조각 3개) 1: AA-A999_AAA_AA9 1" in short
    assert "조각 marker" not in short
    assert len(short.splitlines()) <= 12
    for secret in ("SM-X", "TK-00", "알파", "SKT"):
        assert secret not in short


def _relations(run: Path, slug: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for file in sorted((run / "relations").glob(f"{slug}*.json")):
        rows.extend(json.loads(file.read_text(encoding="utf-8"))["rows"])
    return rows


def test_표에서_선도_만들고_같은_선은_한_줄로_모은다(tmp_path: Path) -> None:
    """**표 변환 도구가 선을 만들지 못했다** — 객체만 나와서, 관계는 사람이 따로 파일을
    만들어야 했다(같은 원천을 두 번 읽는 자리).

    한 행에 여러 타입이 섞인 표에서는 같은 선이 수십 행에 되풀이된다 — 세 끝이 같으면
    한 줄로 모으고, 붙는 값이 행마다 다르면 **짐작하지 않고** 미해결에 올린다.
    """
    mapping = _mapping(SLUGS)
    mapping["relations"] = [
        {
            "relation": "tested_at",
            "type_slug": SLUGS["task"],
            "src": {"key_of": SLUGS["task"]},
            "dst": {"key_of": SLUGS["site"]},
            "evidence_note": {"value": "PLM 표"},
            "properties": {"progress": {"column": "Test진행상태"}},
        }
    ]
    mapping_path, source = _files(tmp_path, mapping)
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)

    manifest = json.loads((run / "bundle.json").read_text(encoding="utf-8"))
    assert manifest["relations_order"] == ["tested_at"]
    rows = _relations(run, "tested_at")
    # 과제 여섯에 시험장 하나씩 — 같은 과제의 여러 모델 행이 한 선으로 모였다.
    assert len(rows) == 6
    assert {one["src"] for one in rows} == {f"TK-00{n}" for n in range(1, 7)}
    assert all(one["dst"] == "T100" and one["relation"] == "tested_at" for one in rows)
    assert all(one["evidence_note"] == "PLM 표" for one in rows)

    # TK-001 은 두 행에 걸쳐 진행 상태가 다르다(완료 · 진행) — 짐작하지 않는다.
    graves = json.loads((run / "unresolved.json").read_text(encoding="utf-8"))
    assert any("tested_at" in one["what"] and "TK-001" in one["what"] for one in graves)
    assert ok is False
    conflicted = next(one for one in rows if one["src"] == "TK-001")
    assert "properties" not in conflicted
    settled = next(one for one in rows if one["src"] == "TK-002")
    assert settled["properties"] == {"progress": "완료"}

    # 보고서가 선 수와 갈린 선 수를 말한다.
    assert "[관계 tested_at] 선 6" in report and "값이 갈린 선 1" in report


def test_관계_절이_틀리면_무엇이_틀렸는지_말하고_멈춘다(tmp_path: Path) -> None:
    mapping = _mapping(SLUGS)
    mapping["relations"] = [
        {
            "relation": "tested_at",
            "type_slug": "없는타입",
            "src": {"value": "a"},
            "dst": {"value": "b"},
        }
    ]
    mapping_path, source = _files(tmp_path, mapping)
    with pytest.raises(table.Stop, match="types 에 없습니다"):
        table.convert(mapping_path, source, tmp_path / "run")

    mapping["relations"] = [
        {"relation": "tested_at", "type_slug": SLUGS["task"], "src": {"value": "a"}}
    ]
    mapping_path, source = _files(tmp_path, mapping)
    with pytest.raises(table.Stop, match="dst 이\\(가\\) 있어야 합니다"):
        table.convert(mapping_path, source, tmp_path / "run2")

    mapping["relations"] = [
        {
            "relation": "tested_at",
            "type_slug": SLUGS["task"],
            "src": {"value": "a"},
            "dst": {"column": "없는열"},
        }
    ]
    mapping_path, source = _files(tmp_path, mapping)
    with pytest.raises(table.Stop, match="없는열"):
        table.convert(mapping_path, source, tmp_path / "run3")


def test_갈려도_되는_칸은_모으거나_잇는다(tmp_path: Path) -> None:
    """**값이 갈리는 것이 답인 칸이 있다** — 별칭 여럿, 줄마다 다른 메모.

    예전에는 그런 칸도 미해결로 올라가, 사람이 한 줄씩 답을 정하거나 원천을 고쳐야 했다.
    `collect` 는 목록으로(플랫폼의 여러 값 칸 · 별칭), `join` 은 한 글로 잇는다.
    """
    mapping = _mapping(SLUGS)
    task = next(one for one in mapping["types"] if one["type_slug"] == SLUGS["task"])
    task["fields"]["aliases"] = {"collect": {"column": "개발모델명"}}
    task["fields"]["memo"] = {"join": {"column": "개발모델유형"}, "separator": " | "}
    mapping_path, source = _files(tmp_path, mapping)
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)
    assert ok is True, report

    tasks = _objects(run, "t_task")
    # TK-001 은 두 행 — 모델명이 둘이다. 별칭은 **목록으로** 간다(`;` 로 이으면 이름 안에
    # `;` 가 든 것이 받는 쪽에서 갈린다).
    assert tasks["TK-001"]["aliases"] == ["SM-X100A_KOR_SKT", "SM-X100A_D1_KOR_KTF"]
    assert tasks["TK-001"]["memo"] == "Basic | RC"
    # 한 행뿐인 과제도 목록이다 — 칸의 모양이 행 수에 따라 달라지면 받는 쪽이 둘을 다룬다.
    assert tasks["TK-002"]["aliases"] == ["SM-X100A_EUR_12_MEA"]
    assert json.loads((run / "unresolved.json").read_text(encoding="utf-8")) == []


def test_모으는_칸을_잘못_적으면_말하고_멈춘다(tmp_path: Path) -> None:
    mapping = _mapping(SLUGS)
    task = next(one for one in mapping["types"] if one["type_slug"] == SLUGS["task"])
    task["fields"]["aliases"] = {"collect": {"column": "없는열"}}
    mapping_path, source = _files(tmp_path, mapping)
    with pytest.raises(table.Stop, match="없는열"):
        table.convert(mapping_path, source, tmp_path / "run")

    task["fields"]["aliases"] = {"collect": {"column": "과제명"}, "upper": True}
    mapping_path, source = _files(tmp_path, mapping)
    with pytest.raises(table.Stop, match="collect 안에 값 뽑기를 적습니다"):
        table.convert(mapping_path, source, tmp_path / "run2")


def test_표에서_맺은_선의_근거가_관계_기록에_남는다(
    client: TestClient, admin: Signed, platform: None, tmp_path: Path
) -> None:
    """**표 변환으로 맺은 선은 근거 없이 들어갔다**(0.4.124 점검) — 출처를 객체 줄에만 붙여,
    관계 기록에는 「어느 표의 몇 행에서」 가 남지 않았다(ADR 0110 §2). 부품은 이미 있고 BOM
    표가 잇기만 하는 대응(관계만 — `source_links` 의 잇는 표 초안과 같은 모양)으로 넣는다."""
    tag = uuid.uuid4().hex[:6]
    part, child = f"bp_{tag}", f"bc_{tag}"
    made = bundle_import(
        client,
        admin,
        {
            "ontology": {
                "groups": [],
                "types": [{"slug": part, "label": "부품", "key_policy": "required"}],
                "relation_types": [
                    {
                        "slug": child,
                        "label": "상위 부품",
                        "src_type_slugs": [part],
                        "dst_type_slugs": [part],
                    }
                ],
            },
            "objects": [
                {
                    "type_slug": part,
                    "workspace_slug": admin.workspace,
                    "rows": [
                        {"key": key, "label": key} for key in ("A-1", "A-2", "B-1", "B-2")
                    ],
                }
            ],
            "apply": True,
        },
    )
    assert made["applied"] is True, made
    source = tmp_path / "BOM.csv"
    source.write_text("부모,자식\nA-1,B-1\nA-1,B-2\nA-1,B-1\nA-2,B-1\n", encoding="utf-8")
    mapping_path = tmp_path / "BOM.table.json"
    mapping_path.write_text(
        json.dumps(
            {
                "format": "sp-table/1",
                "title": "BOM",
                "relations": [
                    {
                        "relation": child,
                        "type_slug": part,
                        "src": {"column": "자식"},
                        "dst": {"column": "부모"},
                        "evidence_note": {"value": "BOM 표"},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    run = tmp_path / "run"
    ok, report = table.convert(mapping_path, source, run)
    assert ok is True, report
    got = client.post(
        "/api/auth/tokens",
        json={"name": f"bom-{tag}", "scopes": ["read", "objects:write", "ontology:write"]},
        headers=admin.headers,
    )
    assert got.status_code == 201, got.text
    token = got.json()["token"]
    ok, text = table.pipeline.cmd_validate(run)
    assert ok is True and "출처(_source)" not in text, text
    ok, text = table.pipeline.cmd_preview(run, server=SERVER, token=token)
    assert ok is True, text
    ok, text = table.pipeline.cmd_apply(run, server=SERVER, token=token)
    assert ok is True, text

    items = client.get(f"/api/objects/{part}", headers=admin.headers).json()["items"]
    leaf = next(one for one in items if one["key"] == "B-1")
    history = client.get(f"/api/objects/{part}/{leaf['id']}/history", headers=admin.headers)
    assert history.status_code == 200, history.text
    linked = [one for one in history.json() if one["action"] == "object.relation.add"]
    # B-1 → A-1 은 2 · 4행, B-1 → A-2 는 5행에서 — 원천 파일의 지문과 함께.
    assert sorted(one["evidence"]["rows"] for one in linked) == [[2, 4], [5]], linked
    sha = table.pipeline.file_sha(source)
    assert all(
        one["evidence"]["file"] == "BOM.csv" and one["evidence"]["sha256"] == sha
        for one in linked
    ), linked
