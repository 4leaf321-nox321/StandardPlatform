"""릴리스 전 의존 취약점 점검(`scripts/audit_deps.py`, ADR 0113).

알리는 것이 기본이고 막는 것은 「심각」 뿐이다 — 허용 목록에 까닭과 함께 적힌 것만 지나간다.
점검 도구가 못 돈 것은 적되 막지 않는다. 그물(OSV · npm · PyPI)은 안 부른다 — 도구의 답을 흉내
낸다.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

BACKEND = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "audit_deps", BACKEND / "scripts" / "audit_deps.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["audit_deps"] = module  # dataclass 가 자기 모듈을 찾는다
    spec.loader.exec_module(module)
    return module


audit_deps = _load()


@pytest.mark.parametrize(
    ("vector", "score", "level"),
    [
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8, "critical"),
        ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H", 8.1, "high"),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1, "moderate"),
        ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:L/A:N", 3.7, "low"),
        ("CVSS:3.0/AV:N/AC:L/PR:L/UI:N/S:C/C:H/I:H/A:H", 9.9, "critical"),
    ],
)
def test_CVSS_3_기본_점수는_명세의_식이다(vector: str, score: float, level: str) -> None:
    assert audit_deps.cvss3_score(vector) == score
    assert audit_deps.level_of_score(score) == level


def test_등급은_GHSA_가_먼저고_없으면_벡터로_센다() -> None:
    assert (
        audit_deps.level_of_record({"database_specific": {"severity": "MODERATE"}})
        == "moderate"
    )
    assert (
        audit_deps.level_of_record({"database_specific": {"severity": "MEDIUM"}}) == "moderate"
    )
    vector = {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
    assert audit_deps.level_of_record({"severity": [vector]}) == "critical"
    # 4.0 벡터만 있고 등급이 없으면 모른다 — 지어내지 않는다.
    assert audit_deps.level_of_record({"severity": [{"score": "CVSS:4.0/AV:N"}]}) == "unknown"


def test_파이썬_공지는_GHSA_별칭의_등급을_쓴다() -> None:
    finding = audit_deps.Finding(
        target="백엔드", package="x", version="1", id="PYSEC-2026-1", aliases=("GHSA-aaaa",)
    )
    asked: list[str] = []

    def fetch(vuln_id: str) -> dict[str, Any] | None:
        asked.append(vuln_id)
        return {"database_specific": {"severity": "HIGH"}} if vuln_id == "GHSA-aaaa" else {}

    assert audit_deps.python_level(finding, fetch) == "high"
    assert asked == ["GHSA-aaaa"]  # GHSA 를 먼저 묻는다
    assert audit_deps.python_level(finding, lambda _: None) == "unknown"  # 그물이 끊겨도 선다


def test_허용_목록은_까닭이_있어야_한다() -> None:
    allowed = audit_deps.parse_allow(
        "# 주석\n\nGHSA-1111  2026-12-06  윈도 배치 파일에서만 — 서버는 리눅스\n"
    )
    assert allowed == {"GHSA-1111": "윈도 배치 파일에서만 — 서버는 리눅스 (2026-12-06)"}
    for wrong in ("GHSA-1111", "GHSA-1111 2026-12-06", "GHSA-1111 어제 까닭이 있다"):
        with pytest.raises(ValueError, match="1번째 줄"):
            audit_deps.parse_allow(wrong)
    # 저장소의 목록이 늘 읽힌다 — 틀린 줄을 넣으면 릴리스 점검이 멈춘다.
    audit_deps.parse_allow(audit_deps.ALLOW.read_text(encoding="utf-8"))


#: `npm audit --omit=dev --json` 의 모양(2026-12-06, 고치기 전의 실제 답에서 줄임).
NPM = {
    "vulnerabilities": {
        "cross-spawn": {
            "name": "cross-spawn",
            "severity": "critical",
            "via": [
                {
                    "source": 1,
                    "name": "cross-spawn",
                    "title": "cross-spawn: Command injection on Windows",
                    "url": "https://github.com/advisories/GHSA-ghv9-86vm-4v8m",
                    "severity": "critical",
                    "range": ">=7.0.0 <7.1.0",
                },
                {
                    "source": 2,
                    "name": "cross-spawn",
                    "title": "cross-spawn: Argument injection",
                    "url": "https://github.com/advisories/GHSA-m6qr-m48x-3xhh",
                    "severity": "high",
                    "range": ">=7.0.4 <7.1.0",
                },
            ],
            "range": "7.0.0 - 7.1.0",
            "fixAvailable": True,
        },
        # 기대서 걸린 꾸러미 — 공지는 react-router 쪽에 있다(따로 세지 않는다).
        "react-router-dom": {
            "name": "react-router-dom",
            "severity": "moderate",
            "via": ["react-router"],
            "range": "7.11.0-pre.0 - 7.18.3",
            "fixAvailable": True,
        },
    },
    "metadata": {"dependencies": {"prod": 500}},
}

PIP = {
    "dependencies": [
        {
            "name": "jinja2",
            "version": "3.1.0",
            "vulns": [
                {
                    "id": "PYSEC-2026-9",
                    "aliases": ["GHSA-jjjj"],
                    "fix_versions": ["3.1.6"],
                    "description": "템플릿 탈출\n자세한 내용",
                },
            ],
        },
        {"name": "httpx", "version": "0.28.1", "vulns": []},
        {"name": "pywin32", "skip_reason": "플랫폼이 다르다"},
    ],
    "fixes": [],
}


def test_도구의_답을_읽는다() -> None:
    counted, found = audit_deps.read_npm_audit("프론트", NPM)
    assert counted == 500
    assert [(one.id, one.level) for one in found] == [
        ("GHSA-ghv9-86vm-4v8m", "critical"),
        ("GHSA-m6qr-m48x-3xhh", "high"),
    ]
    assert found[0].fixed == "npm audit fix"

    counted, found = audit_deps.read_pip_audit("백엔드", PIP)
    assert counted == 2  # 건너뛴 것은 안 센다
    assert len(found) == 1
    assert found[0].package == "jinja2" and found[0].fixed == "3.1.6"
    assert found[0].title == "템플릿 탈출"  # 첫 줄만


def _fake_tools(monkeypatch: pytest.MonkeyPatch, npm: Any, pip: Any) -> None:
    def run_pip(
        command: list[str], root: Path, target: str, path: str, extra: Any
    ) -> tuple[Any, str]:
        if pip is None:
            return None, f"{target}({path}) — pip-audit 가 못 돌았다: 그물"
        return (pip if target == "백엔드" else {"dependencies": []}), ""

    monkeypatch.setattr(audit_deps, "run_pip_audit", run_pip)
    monkeypatch.setattr(
        audit_deps,
        "run_npm_audit",
        lambda root: (npm, "") if npm else (None, "프론트 — 못 돌았다"),
    )


def test_심각만_막고_허용하면_지나가되_보고서에_남는다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_tools(monkeypatch, NPM, PIP)

    def fetch(vuln_id: str) -> dict[str, Any] | None:
        return {"database_specific": {"severity": "HIGH"}}

    result = audit_deps.audit(tmp_path, ["pip-audit"], {}, fetch)
    blocking = result.blocking(["critical"])
    assert [one.id for one in blocking] == ["GHSA-ghv9-86vm-4v8m"]
    assert [one.level for one in result.findings] == [
        "critical",
        "high",
        "high",
    ]  # 무거운 차례
    text = audit_deps.render(result, ["critical"], {})
    assert "**막힘" in text and "심각 1 · 높음 2" in text
    assert "프론트(운영 의존) 500개" in text

    allowed = {
        "GHSA-ghv9-86vm-4v8m": "윈도에서만 (2026-12-06)",
        "GHSA-old": "옛것 (2026-01-01)",
    }
    result = audit_deps.audit(tmp_path, ["pip-audit"], allowed, fetch)
    assert result.blocking(["critical"]) == []
    text = audit_deps.render(result, ["critical"], allowed)
    assert "심각 (허용)" in text and "윈도에서만" in text and "그중 허용 1" in text
    assert "**막힘" not in text
    assert "지워도 된다): GHSA-old" in text


def test_못_돈_도구는_적되_막지_않는다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_tools(monkeypatch, None, None)
    report = tmp_path / "audit.md"
    allow = tmp_path / "allow.txt"
    allow.write_text("", encoding="utf-8")
    code = audit_deps.main(
        ["--root", str(tmp_path), "--allow", str(allow), "--report", str(report)]
    )
    assert code == 0
    text = report.read_text(encoding="utf-8")
    assert "못 본 것(막지 않음)" in text and "pip-audit 가 못 돌았다" in text
    assert "프론트 — 못 돌았다" in text


def test_틀린_허용_목록이면_멈춘다(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _fake_tools(monkeypatch, {"vulnerabilities": {}, "metadata": {}}, {"dependencies": []})
    allow = tmp_path / "allow.txt"
    allow.write_text("GHSA-1111\n", encoding="utf-8")
    assert audit_deps.main(["--root", str(tmp_path), "--allow", str(allow)]) == 2
    allow.write_text("", encoding="utf-8")
    assert audit_deps.main(["--root", str(tmp_path), "--allow", str(allow)]) == 0
    _fake_tools(monkeypatch, NPM, {"dependencies": []})
    assert audit_deps.main(["--root", str(tmp_path), "--allow", str(allow)]) == 1


def test_npm_답의_모양이_저장소_밖에서_바뀌면_못_본_것이다(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """npm 이 오류 JSON 을 주면(레지스트리에 못 닿음) 「0건」 이 아니라 「못 봄」 이다."""

    class Done:
        stdout = json.dumps({"error": {"code": "ENOTFOUND", "summary": "registry"}})
        stderr = ""

    monkeypatch.setattr(audit_deps.subprocess, "run", lambda *a, **k: Done())
    data, failed = audit_deps.run_npm_audit(tmp_path)
    assert data is None and "npm audit 오류" in failed


def test_릴리스와_주마다_도는_점검이_같은_스크립트_같은_판이다() -> None:
    workflows = BACKEND.parent / ".github" / "workflows"
    release = (workflows / "release.yml").read_text(encoding="utf-8")
    weekly = (workflows / "audit.yml").read_text(encoding="utf-8")
    for text in (release, weekly):
        assert "python3 backend/scripts/audit_deps.py --report" in text
    # 번들을 굽기 전에 멈추고, 결과는 릴리스 본문에 붙는다.
    assert release.index("- name: 의존 취약점 점검") < release.index("- name: 번들 빌드\n")
    assert 'cat "$RUNNER_TEMP/audit.md"; } >> "$RUNNER_TEMP/notes.md"' in release
    assert "schedule:" in weekly and "GITHUB_STEP_SUMMARY" in weekly
    pinned = {
        line.split("pip-audit==", 1)[1].split()[0]
        for line in (release + weekly).splitlines()
        if "pip-audit==" in line
    }
    assert len(pinned) == 1, f"pip-audit 판이 두 곳에서 다르다: {pinned}"
