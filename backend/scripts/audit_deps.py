"""릴리스 전 의존 취약점 점검(ADR 0113) — 나가는 것들의 의존에 알려진 취약점이 있나.

    python3 backend/scripts/audit_deps.py --report audit.md          # 보고서 + 심각만 막음
    python3 backend/scripts/audit_deps.py --pip-audit "pip-audit"    # pip-audit 를 다른 길로

보는 것은 **운영으로 나가는 것**이다 — 백엔드(`backend/requirements.txt`, 이미지에 깔린다 · GPU
판의 것도) · MCP 서버(`mcp_server/requirements.lock`) · 정제 키트(`pipeline/requirements.txt`,
사람 PC 로 간다) · 프론트의 운영 의존(`npm audit --omit=dev` — 시험 · 빌드 도구는 안 본다).

**알리는 것이 기본이고 막는 것은 「심각」 뿐이다.** 결과는 릴리스 본문 · 주마다 도는 점검의
요약에 붙는다. 「심각」 인데 허용 목록(`audit_allow.txt`)에 까닭과 함께 적힌 것만 지나간다 —
까닭 없는 줄은 목록 자체가 틀린 것으로 본다. 점검 도구가 못 돈 것(그물이 끊김 등)은 보고서에
적되 막지 않는다 — 도구의 사정으로 릴리스가 서지 않게.

심각도: npm 은 공지의 것을 쓰고, 파이썬은 OSV 의 GHSA 등급을, 없으면 CVSS 3.x 벡터로 센다.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ALLOW = Path(__file__).resolve().with_name("audit_allow.txt")
OSV = "https://api.osv.dev/v1/vulns/"

#: 심각도 차례 — 앞일수록 무겁다.
LEVELS = ("critical", "high", "moderate", "low", "unknown")
SHOWN = {
    "critical": "심각",
    "high": "높음",
    "moderate": "보통",
    "low": "낮음",
    "unknown": "모름",
}

#: (보이는 이름, 파일, pip-audit 에 더 줄 인자) — 고정한 것은 풀지 않고 그대로 본다.
PYTHON_TARGETS = (
    ("백엔드", "backend/requirements.txt", ("--disable-pip", "--no-deps")),
    # GPU 판(ADR 0067)이 더 까는 것 — 그 판을 안 내는 저장소에서도 같이 본다(고정이라 빠르다).
    ("백엔드 GPU", "backend/requirements-gpu.txt", ("--disable-pip", "--no-deps")),
    ("MCP 서버", "mcp_server/requirements.lock", ("--disable-pip", "--require-hashes")),
    # 범위만 적혀 있다 — 키트를 만드는 날처럼 범위 안의 최신으로 풀어 본다.
    ("정제 키트", "pipeline/requirements.txt", ()),
)


@dataclass
class Finding:
    target: str
    package: str
    version: str
    id: str
    aliases: tuple[str, ...] = ()
    title: str = ""
    fixed: str = ""
    level: str = "unknown"
    allowed: str = ""  # 허용 목록의 까닭

    def ids(self) -> set[str]:
        return {self.id, *self.aliases}


@dataclass
class Audit:
    checked: list[str] = field(default_factory=list)  # 「백엔드 65개」
    failed: list[str] = field(default_factory=list)  # 못 돈 것과 까닭
    findings: list[Finding] = field(default_factory=list)

    def blocking(self, block: Iterable[str]) -> list[Finding]:
        wanted = set(block)
        return [one for one in self.findings if one.level in wanted and not one.allowed]


# ── 허용 목록 ────────────────────────────────────────────────────────────────


def parse_allow(text: str) -> dict[str, str]:
    """`<공지 ID> <적은 날 YYYY-MM-DD> <까닭>` 한 줄에 하나 → {ID: 「까닭(날)」}.

    틀린 줄이면 ValueError."""
    allowed: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        found = re.match(r"^(\S+)\s+(\d{4}-\d{2}-\d{2})\s+(.+)$", line)
        if not found or len(found.group(3).strip()) < 4:
            raise ValueError(
                f"허용 목록 {number}번째 줄 — `<ID> <YYYY-MM-DD> <까닭>` 이어야 한다: {raw}"
            )
        allowed[found.group(1)] = f"{found.group(3).strip()} ({found.group(2)})"
    return allowed


# ── 심각도 ──────────────────────────────────────────────────────────────────


def _roundup(value: float) -> float:
    whole = round(value * 100000)
    return whole / 100000.0 if whole % 10000 == 0 else (math.floor(whole / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> float | None:
    """CVSS 3.x 기본 점수(명세의 식 그대로). 3.x 벡터가 아니면 None."""
    if not re.match(r"^CVSS:3\.[01]/", vector):
        return None
    parts = dict(one.split(":", 1) for one in vector.split("/")[1:] if ":" in one)
    try:
        changed = parts["S"] == "C"
        av = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[parts["AV"]]
        ac = {"L": 0.77, "H": 0.44}[parts["AC"]]
        pr = {"N": 0.85, "L": 0.68 if changed else 0.62, "H": 0.5 if changed else 0.27}[
            parts["PR"]
        ]
        ui = {"N": 0.85, "R": 0.62}[parts["UI"]]
        cia = [{"H": 0.56, "L": 0.22, "N": 0.0}[parts[key]] for key in ("C", "I", "A")]
    except KeyError:
        return None
    iss = 1 - (1 - cia[0]) * (1 - cia[1]) * (1 - cia[2])
    impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
    if impact <= 0:
        return 0.0
    exploit = 8.22 * av * ac * pr * ui
    return _roundup(min((1.08 if changed else 1.0) * (impact + exploit), 10.0))


def level_of_score(score: float) -> str:
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "moderate"
    return "low" if score > 0 else "unknown"


def level_of_record(record: dict[str, Any]) -> str:
    """OSV 기록 하나 → 심각도. GHSA 등급이 먼저, 없으면 CVSS 3.x 벡터."""
    named = str((record.get("database_specific") or {}).get("severity") or "").lower()
    if named in ("critical", "high", "moderate", "low"):
        return named
    if named == "medium":
        return "moderate"
    for one in record.get("severity") or []:
        score = cvss3_score(str(one.get("score") or ""))
        if score is not None:
            return level_of_score(score)
    return "unknown"


def osv_fetch(vuln_id: str) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(OSV + vuln_id, timeout=20) as answer:
            got: dict[str, Any] = json.load(answer)
            return got
    except (OSError, ValueError):
        return None


def python_level(finding: Finding, fetch: Callable[[str], dict[str, Any] | None]) -> str:
    """제 ID 와 별칭(GHSA 를 앞에)을 차례로 물어 처음 나온 등급."""
    order = sorted(finding.ids(), key=lambda one: (not one.startswith("GHSA-"), one))
    for vuln_id in order:
        record = fetch(vuln_id)
        if record:
            found = level_of_record(record)
            if found != "unknown":
                return found
    return "unknown"


# ── 도구 돌리기 ─────────────────────────────────────────────────────────────


def read_pip_audit(target: str, data: dict[str, Any]) -> tuple[int, list[Finding]]:
    """pip-audit 의 JSON → (본 꾸러미 수, 찾은 것)."""
    deps = [one for one in data.get("dependencies", []) if not one.get("skip_reason")]
    found: list[Finding] = []
    for dep in deps:
        for vuln in dep.get("vulns") or []:
            found.append(
                Finding(
                    target=target,
                    package=str(dep["name"]),
                    version=str(dep.get("version", "")),
                    id=str(vuln["id"]),
                    aliases=tuple(str(one) for one in vuln.get("aliases") or []),
                    title=str(vuln.get("description") or "").split("\n", 1)[0][:120],
                    fixed=", ".join(str(one) for one in vuln.get("fix_versions") or []),
                )
            )
    return len(deps), found


def read_npm_audit(target: str, data: dict[str, Any]) -> tuple[int, list[Finding]]:
    """`npm audit --json` → (본 꾸러미 수, 찾은 것). 공지(`via` 의 사전)만 센다 — 문자열 `via`
    는 「그것에 기대서 걸린」 꾸러미라 공지가 그 꾸러미 쪽에 이미 있다."""
    counted = int((data.get("metadata") or {}).get("dependencies", {}).get("prod", 0))
    seen: set[tuple[str, str]] = set()
    found: list[Finding] = []
    for name, entry in (data.get("vulnerabilities") or {}).items():
        for via in entry.get("via") or []:
            if not isinstance(via, dict):
                continue
            url = str(via.get("url") or "")
            vuln_id = (
                url.rsplit("/", 1)[-1] if "/advisories/" in url else f"npm-{via.get('source')}"
            )
            if (vuln_id, name) in seen:
                continue
            seen.add((vuln_id, name))
            level = str(via.get("severity") or entry.get("severity") or "unknown").lower()
            fix = entry.get("fixAvailable")
            # True 면 판 범위 안에서 고쳐진다 · 사전이면 범위 밖의 판(`--force`)이 있어야 한다.
            fixed = "npm audit fix" if fix is True else ""
            if isinstance(fix, dict):
                fixed = f"{fix.get('name', '')}@{fix.get('version', '')}"
            found.append(
                Finding(
                    target=target,
                    package=str(via.get("name") or name),
                    version=str(via.get("range") or entry.get("range") or ""),
                    id=vuln_id,
                    title=str(via.get("title") or "")[:120],
                    fixed=fixed,
                    level=level if level in LEVELS else "unknown",
                )
            )
    return counted, found


def run_pip_audit(
    command: list[str], root: Path, target: str, path: str, extra: Iterable[str]
) -> tuple[dict[str, Any] | None, str]:
    with tempfile.TemporaryDirectory() as scratch:
        out = Path(scratch) / "audit.json"
        done = subprocess.run(
            [
                *command,
                "-r",
                str(root / path),
                "--format",
                "json",
                "--progress-spinner",
                "off",
                "-o",
                str(out),
                *extra,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if not out.exists():
            tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["답 없음"]
            return None, f"{target}({path}) — pip-audit 가 못 돌았다: {tail[0][:200]}"
        loaded: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
        return loaded, ""


def run_npm_audit(root: Path) -> tuple[dict[str, Any] | None, str]:
    done = subprocess.run(
        ["npm", "audit", "--omit=dev", "--json"],
        cwd=root / "frontend",
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        data: dict[str, Any] = json.loads(done.stdout)
    except ValueError:
        tail = done.stderr.strip().splitlines()[-1:] or ["답 없음"]
        return None, f"프론트 — npm audit 가 못 돌았다: {tail[0][:200]}"
    if "error" in data and "vulnerabilities" not in data:
        return None, f"프론트 — npm audit 오류: {str(data['error'])[:200]}"
    return data, ""


def audit(
    root: Path,
    pip_audit: list[str],
    allowed: dict[str, str],
    fetch: Callable[[str], dict[str, Any] | None] = osv_fetch,
) -> Audit:
    result = Audit()
    for target, path, extra in PYTHON_TARGETS:
        data, failed = run_pip_audit(pip_audit, root, target, path, extra)
        if data is None:
            result.failed.append(failed)
            continue
        counted, found = read_pip_audit(target, data)
        for one in found:
            one.level = python_level(one, fetch)
        result.checked.append(f"{target} {counted}개")
        result.findings.extend(found)
    data, failed = run_npm_audit(root)
    if data is None:
        result.failed.append(failed)
    else:
        counted, found = read_npm_audit("프론트", data)
        result.checked.append(f"프론트(운영 의존) {counted}개")
        result.findings.extend(found)
    for one in result.findings:
        hit = next((allowed[key] for key in sorted(one.ids()) if key in allowed), "")
        one.allowed = hit
    result.findings.sort(key=lambda one: (LEVELS.index(one.level), one.target, one.package))
    return result


# ── 보고서 ──────────────────────────────────────────────────────────────────


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render(result: Audit, block: Iterable[str], allowed: dict[str, str]) -> str:
    blocking = result.blocking(block)
    counts = {level: 0 for level in LEVELS}
    for one in result.findings:
        counts[one.level] += 1
    lines = ["## 의존 취약점 점검", ""]
    lines.append("본 것: " + (" · ".join(result.checked) or "없음") + ".")
    if result.findings:
        summary = " · ".join(
            f"{SHOWN[level]} {counts[level]}" for level in LEVELS if counts[level]
        )
        held = sum(1 for one in result.findings if one.allowed)
        lines.append(f"찾은 것: {summary}" + (f"(그중 허용 {held})" if held else "") + ".")
    else:
        lines.append("찾은 것: 알려진 취약점 없음.")
    if blocking:
        lines.append("")
        lines.append(
            f"**막힘 — 허용 목록에 없는 {'·'.join(SHOWN[one] for one in block)} "
            f"{len(blocking)}건.** 고친 판으로 올리거나, 쓰지 않는 길이면 "
            "`backend/scripts/audit_allow.txt` 에 까닭과 함께 적는다."
        )
    if result.findings:
        lines += [
            "",
            "| 심각도 | 어디 | 꾸러미 | 판 | 공지 | 고친 판 | 내용 |",
            "|---|---|---|---|---|---|---|",
        ]
        for one in result.findings:
            level = SHOWN[one.level] + (" (허용)" if one.allowed else "")
            lines.append(
                f"| {level} | {one.target} | {_cell(one.package)} | {_cell(one.version)} "
                f"| {one.id} "
                f"| {_cell(one.fixed) or '—'} | {_cell(one.allowed or one.title) or '—'} |"
            )
    if result.failed:
        lines += ["", "못 본 것(막지 않음):"] + [f"- {one}" for one in result.failed]
    found_ids = {key for one in result.findings for key in one.ids()}
    stale = sorted(key for key in allowed if key not in found_ids)
    if stale and not result.failed:
        lines += ["", "허용 목록에 있지만 이제 안 나오는 것(지워도 된다): " + ", ".join(stale)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--report", type=Path, help="보고서(markdown)를 쓸 곳")
    parser.add_argument("--allow", type=Path, default=ALLOW)
    parser.add_argument(
        "--block", default="critical", help="막을 심각도(쉼표로) — 기본 critical"
    )
    parser.add_argument("--pip-audit", default=f"{shlex.quote(sys.executable)} -m pip_audit")
    args = parser.parse_args(argv)

    block = [one.strip() for one in args.block.split(",") if one.strip()]
    unknown = [one for one in block if one not in LEVELS]
    if unknown:
        parser.error(f"모르는 심각도: {unknown}")
    try:
        allowed = (
            parse_allow(args.allow.read_text(encoding="utf-8")) if args.allow.exists() else {}
        )
    except ValueError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2
    result = audit(args.root, shlex.split(args.pip_audit), allowed)
    text = render(result, block, allowed)
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    return 1 if result.blocking(block) else 0


if __name__ == "__main__":
    sys.exit(main())
