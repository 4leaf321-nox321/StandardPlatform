"""배포 자산이 지키는 것들.

여기서 잡는 것은 전부 **돌려 보기 전에는 안 보인다.** 그리고 돌려 보는 자리는
대개 운영 서버다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DEPLOY = REPO / "deploy"
#: 개발자용 스크립트(밀기 전 점검 등). 배포 자산은 아니지만 **같은 함정을 만난다** —
#: Windows 체크아웃의 CRLF, 실행 비트, 엄격 모드.
TOOLS = REPO / "scripts"


def _scripts() -> list[Path]:
    found: list[Path] = []
    for folder in (DEPLOY, TOOLS):
        if folder.exists():
            found += folder.glob("*.sh")
    return sorted(found)


def test_셸_스크립트는_실행_가능하고_shebang_이_있다() -> None:
    """**tar 는 실행 비트를 보존한다.** 번들을 푼 서버에서 `./deploy.sh` 가
    「Permission denied」 로 막히면, 그것은 배포를 시작하기도 전의 벽이다.
    """
    for path in _scripts():
        first = path.read_bytes().split(b"\n", 1)[0]
        assert first.startswith(b"#!"), f"{path.name} 에 shebang 이 없습니다"
        assert b"bash" in first, f"{path.name} 은 bash 로 실행돼야 합니다: {first!r}"
        if os.name != "nt":  # pragma: no cover - Windows 체크아웃에서는 못 본다
            mode = path.stat().st_mode
            assert mode & stat.S_IXUSR, f"{path.name} 에 실행 비트가 없습니다"


def test_셸_스크립트는_엄격_모드로_돈다() -> None:
    """`set -euo pipefail` 이 없으면 **중간 단계가 실패해도 다음 줄이 그냥 돈다.**

    배포에서 그것은 「마이그레이션은 실패했는데 서비스는 새 코드로 재시작된」
    상태를 만들고, 화면은 500 을 내면서 원인을 말하지 않는다.
    """
    for path in _scripts():
        head = path.read_text(encoding="utf-8")[:2000]
        assert "set -euo pipefail" in head, f"{path.name} 에 set -euo pipefail 이 없습니다"


def test_배포_스크립트가_번들에_함께_담긴다() -> None:
    """**서버가 tar 하나만 받는 환경이어도 그다음 배포가 돌아야 한다.**

    빠뜨리면 첫 배포에 저장소를 클론하는 수밖에 없고, 폐쇄망에는 그 길이 없다.
    """
    builder = DEPLOY / "build_bundle.sh"
    if not builder.exists():  # pragma: no cover - 배포 자산을 뺀 설치
        return
    text = builder.read_text(encoding="utf-8")
    # 백업·복구가 여기 있는 이유: README 가 번들 안에서 `./backup.sh` 를 시킨다.
    # 없으면 그 사실은 **백업이 필요해진 날**에야 드러나고, SSH 로만 닿는 서버에서
    # 「저장소에서 마저 가져오기」 는 성립하지 않는다.
    for name in (
        "deploy.sh",
        "backup.sh",
        "restore.sh",
        "app.service.template",
        ".env.production.example",
        # MCP 서버는 SIF 에 못 들어간다(의존성 충돌). 소스와 유닛 템플릿, 그리고
        # get_guide 가 읽는 guide/ 가 번들에 있어야 운영 호스트에서 설 수 있다.
        "mcp.service.template",
        "sync.service.template",
        "sync.timer.template",
        # 지표 타이머(ADR 0013) — 밤마다 세어 두는 것이 번들에 없으면 지표가 조용히 낡는다.
        "metrics.service.template",
        "metrics.timer.template",
        "mcp_server/server.py",
        "mcp_server/requirements.txt",
        # MCP 서버의 의존 잠금 — 번들이 휠을 받고 deploy.sh 가 깐다(ADR 0113).
        "mcp_server/requirements.lock",
        "mcp_server/guide",
        # HWAX 포털 연동 요청서의 틀 — `deploy.sh hwax-request` 가 서버에서 채운다(ADR 0028).
        "HWAX-연동요청서.template.md",
        # PostgreSQL 서버 설정 맞추기 — `deploy.sh pg-tune` 이 부른다(ADR 0031).
        "pg-tune.sh",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
    ):
        assert name in text, f"{name} 이 번들에 안 담깁니다 (build_bundle.sh)"


def test_번들이_약속한_파일이_실제로_담긴다() -> None:
    """**README 가 번들 안에서 시키는 명령은 번들 안에 있어야 한다.**

    `README_OPERATOR.md` 는 번들에 함께 들어가 「`ls` 하면 이것들이 보인다」 고
    적는다. 그 목록과 `build_bundle.sh` 가 실제로 담는 것이 어긋나면, 운영자는
    **없는 스크립트를 치게 된다** — 그리고 그 자리는 대개 서버에 SSH 로 붙어 있는
    자리다.
    """
    builder = DEPLOY / "build_bundle.sh"
    readme = DEPLOY / "README_OPERATOR.md"
    if not builder.exists() or not readme.exists():  # pragma: no cover
        return

    built = builder.read_text(encoding="utf-8")
    promised = readme.read_text(encoding="utf-8").split("---", 1)[0]

    for name in (
        "deploy.sh",
        "backup.sh",
        "restore.sh",
        "app.sif",
        "BUILD_INFO",
        "mcp.service.template",
        "mcp_server",
    ):
        if name in promised:
            assert name in built or name == "app.sif", (
                f"README 는 번들에 {name} 이 있다고 적는데 build_bundle.sh 는 안 담습니다"
            )


def test_임시_비밀번호_안내의_칸_이름은_강제_변경_화면과_같다() -> None:
    """9절 「포털로 들어온 사람이 비밀번호 변경 화면에서 넘어가지 못한다」 줄은 임시 비밀번호를
    「현재 비밀번호」 에 입력하라고 했는데, 강제 변경 화면의 칸 이름은 「임시 비밀번호」 다 —
    운영자가 사용자에게 없는 칸 이름으로 안내했다(2026-12-19 재점검)."""
    page = REPO / "frontend" / "src" / "modules" / "auth" / "ForcePasswordChangePage.tsx"
    readme = DEPLOY / "README_OPERATOR.md"
    if not page.exists() or not readme.exists():  # pragma: no cover
        return
    shown = re.search(r'<Label htmlFor="current">([^<]+)</Label>', page.read_text("utf-8"))
    assert shown is not None, "강제 변경 화면에서 임시 비밀번호 칸을 찾지 못했습니다"
    row = next(
        line
        for line in readme.read_text(encoding="utf-8").splitlines()
        if "비밀번호 변경 화면에서 넘어가지 못한다" in line
    )
    told = re.search(r"임시 비밀번호를 「([^」]+)」", row)
    assert told is not None, row
    assert told.group(1) == shown.group(1).strip(), (told.group(1), shown.group(1))


def test_셸_스크립트에_CRLF_가_없다() -> None:
    """**줄바꿈 하나가 배포를 시작도 못 하게 만든다.**

    Windows 의 Git 은 `core.autocrlf=true` 가 기본이라, 그 기계에서 클론하면 셸
    스크립트가 CRLF 로 체크아웃된다. 그 파일이 리눅스 서버에 닿으면:

        -bash: ./deploy.sh: /usr/bin/env bash^M: bad interpreter: No such file or directory

    파일은 있고, 실행 비트도 있고, 눈으로 보면 멀쩡하다. `.gitattributes` 가
    막지만 **막혔는지 확인하는 자리**가 따로 있어야 한다 — 설정은 언젠가 빠진다.
    """
    for path in _scripts():
        assert b"\r\n" not in path.read_bytes(), (
            f"{path.name} 에 CRLF 가 있습니다. .gitattributes 를 확인하고 "
            "`dos2unix` 또는 재체크아웃 하세요 — 서버에서 bad interpreter 로 죽습니다"
        )


def test_줄바꿈을_저장소가_정한다() -> None:
    """`.gitattributes` 가 없으면 줄바꿈이 **클론한 사람의 설정**에서 정해진다.

    그러면 같은 커밋이 기계마다 다른 파일로 체크아웃되고, 그 차이는 리뷰에
    안 보인다.
    """
    attrs = REPO / ".gitattributes"
    assert attrs.exists(), ".gitattributes 가 없습니다 (Windows 클론에서 CRLF 가 섞입니다)"
    text = attrs.read_text(encoding="utf-8")
    assert "eol=lf" in text, ".gitattributes 가 LF 를 강제하지 않습니다"
    assert "*.sh" in text, ".gitattributes 가 셸 스크립트를 짚지 않습니다"


def test_태그를_밀면_번들이_나온다() -> None:
    """**번들을 만들 자리가 저장소 안에 있어야 한다.**

    `build_bundle.sh` 는 리눅스 · apptainer · npm 을 요구한다. 저장소를 받는
    기계가 Windows 라면 그 기계에서는 만들 수 없다 — Apptainer 는 Windows
    네이티브 빌드가 없다. 그 자리가 비어 있으면 **배포 경로가 통째로 끊긴다.**
    """
    release = REPO / ".github" / "workflows" / "release.yml"
    if not (REPO / ".github").exists():  # pragma: no cover - CI 자산을 뺀 포크
        return
    assert release.exists(), "태그 릴리스 워크플로가 없습니다 (.github/workflows/release.yml)"

    text = release.read_text(encoding="utf-8")
    assert "build_bundle.sh" in text, "릴리스가 번들을 안 만듭니다"
    assert "gh release create" in text, "릴리스가 산출물을 안 올립니다"
    # **검증을 통과해야 나간다.** 안 그러면 아무도 안 돌려 본 코드가 tar 로 나가고,
    # 깨졌다는 사실은 운영 서버에서 드러난다. 검증은 둘 중 하나다 — 같은 커밋에서 이미
    # 통과한 CI 를 쓰거나(`ci-passed`), 그것이 없으면 verify 가 전부 돌린다.
    assert "needs: [ci-passed, verify]" in text, "릴리스가 검증을 안 기다립니다"
    assert "if: needs.ci-passed.outputs.passed != 'true'" in text, (
        "verify 를 건너뛰는 조건이 바뀌었습니다 — 같은 커밋의 CI 가 통과했을 때만 건너뛴다"
    )
    # 건너뛴 verify 를 통과로 치는 것은 **그 커밋의 CI 가 통과로 끝났을 때만**이다.
    assert "needs.ci-passed.result == 'success'" in text
    assert "(needs.verify.result == 'success' || needs.verify.result == 'skipped')" in text
    assert "head_sha=${GITHUB_SHA}" in text and '" completed/success "' in text, (
        "다른 커밋이나 끝나지 않은 CI 를 통과로 읽습니다"
    )
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "workflow_call" in ci, "ci.yml 을 릴리스에서 불러 쓸 수 없습니다"


def test_번들이_자기가_무슨_플랫폼인지_말한다() -> None:
    """`deploy.sh` 가 DB 이름·포트·유닛 이름을 BUILD_INFO 에서 읽는다.

    배포 스크립트에 제품 이름을 박아 두면 포크할 때 바꿀 자리가 하나 더 늘고,
    **안 바꾸면 두 플랫폼이 같은 DB 와 같은 systemd 유닛을 쓴다** — 나중 배포가
    앞의 것을 그대로 지우고, 그 사실은 아무 데도 안 적힌다.
    """
    builder = DEPLOY / "build_bundle.sh"
    installer = DEPLOY / "deploy.sh"
    if not builder.exists() or not installer.exists():  # pragma: no cover
        return

    written = builder.read_text(encoding="utf-8")
    for key in ("app_name=", "app_slug=", "port=", "mcp_port=", "version="):
        assert key in written, f"build_bundle.sh 가 BUILD_INFO 에 {key} 를 안 씁니다"

    read = installer.read_text(encoding="utf-8")
    for key in ("app_name", "app_slug", "port", "mcp_port"):
        assert f"bundle {key}" in read, f"deploy.sh 가 {key} 를 안 읽습니다"


def test_MCP_유닛이_서버를_venv_로_띄운다() -> None:
    """MCP 서버는 **한 파일**이고 `venv/bin/python server.py` 로 그 자리에서 뜬다.

    `-m` 으로 패키지처럼 부르면 저장소 루트가 필요한데, 설치 폴더에는 그것이
    없다 — `ModuleNotFoundError` 가 나고, 그 오류는 무엇이 빠졌는지 말해 주지
    않는다. 유닛 템플릿과 deploy.sh 가 같은 자리를 가리키는지 여기서 본다.
    """
    unit = DEPLOY / "mcp.service.template"
    installer = DEPLOY / "deploy.sh"
    if not unit.exists() or not installer.exists():  # pragma: no cover
        return
    text = unit.read_text(encoding="utf-8")
    assert "mcp_server/venv/bin/python" in text and "mcp_server/server.py" in text
    assert "-m mcp_server" not in text
    for key in ("PLATFORM_API_BASE", "MCP_HOST", "MCP_PORT", "MCP_ALLOWED_HOSTS"):
        assert f"Environment={key}=" in text, f"유닛 템플릿에 {key} 가 없습니다"
    read = installer.read_text(encoding="utf-8")
    assert "mcp.service.template" in read and "setup_mcp" in read


def test_배포_자산에_플랫폼_이름을_박지_않는다() -> None:
    """포크할 때 바꿀 자리를 늘리지 않는다.

    문서(`README_OPERATOR.md`)는 예외다 — 거기서는 `<slug>` 자리표시자를 쓴다.
    검사하는 것은 **동작에 쓰이는 스크립트와 유닛 템플릿**이다.
    """
    from app.branding import DEFAULT_APP_NAME, DEFAULT_APP_SLUG

    targets = [*_scripts(), *DEPLOY.glob("*.template")]
    offenders = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        if DEFAULT_APP_SLUG in text or DEFAULT_APP_NAME in text:
            offenders.append(path.name)
    assert not offenders, (
        "배포 자산에 플랫폼 이름이 박혔습니다(포크하면 두 플랫폼이 겹칩니다): "
        + ", ".join(offenders)
    )


def test_bind_mount_대상이_이미지에_있다() -> None:
    """**마운트 대상은 이미지 안에 미리 있어야 한다.**

    없으면 마운트가 조용히 엉뚱한 데 붙거나 실패하고, 그 사실은 **파일을 쓰는
    순간**에야 드러난다 — 그리고 그 오류는 그 기능을 쓰는 사람에게만 보인다.
    """
    definition = DEPLOY / "apptainer.def"
    unit = DEPLOY / "app.service.template"
    if not definition.exists() or not unit.exists():  # pragma: no cover
        return

    def_text = definition.read_text(encoding="utf-8")
    unit_text = unit.read_text(encoding="utf-8")

    # 유닛이 --bind 로 넣는 컨테이너 쪽 경로를 모은다.
    wanted = set()
    for line in unit_text.splitlines():
        if "--bind" not in line:
            continue
        spec = line.split("--bind", 1)[1].strip().rstrip("\\").strip()
        parts = spec.split(":")
        if len(parts) >= 2:
            wanted.add(parts[1])

    for target in sorted(wanted):
        if target.endswith(".env"):
            # 파일 마운트는 이미지 안의 파일을 덮으므로 mkdir 대상이 아니다.
            continue
        assert "mkdir -p" in def_text and target in def_text, (
            f"{target} 이 apptainer.def 의 %post 에서 안 만들어집니다"
        )


# --- apptainer 를 까는 길 ------------------------------------------------------------
#
# apptainer 는 우분투 기본 저장소에 없다. `prepare` 가 PPA 없이 `apt-get install apptainer`
# 를 부르던 v0.1.0 은 새 서버에서 「Unable to locate package」 로 멈췄다 — 그리고 그것은
# **운영 서버에 SSH 로 붙어 있는 자리**에서만 드러난다. 그래서 그 길을 가짜 명령으로 돌려 본다.


def _piece(text: str, name: str) -> str:
    """deploy.sh 에서 함수 하나를 꺼낸다 — 스크립트 전체는 root·BUILD_INFO 를 요구한다."""
    one_line = re.search(rf"^{name}\(\)\s*\{{[^\n]*\}}$", text, re.M)
    if one_line:
        return one_line.group(0)
    # 여는 괄호 뒤의 주석(`cmd_service() {  # $1 = …`)도 받는다.
    block = re.search(rf"^{name}\(\)\s*\{{[^\n]*\n.*?^\}}$", text, re.M | re.S)
    assert block, f"deploy.sh 에 {name} 이 없습니다"
    return block.group(0)


def _stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _ensure_apptainer(
    tmp_path: Path,
    *,
    installed: bool = False,
    candidate: str = "(none)",
    os_id: str = "ubuntu",
    ppa_reachable: bool = True,
    bundled: bool = False,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    constants = [
        line
        for line in text.splitlines()
        if line.startswith(("APPTAINER_PPA=", "APPTAINER_DOCS=", "APPTAINER_DEBS="))
    ]
    pieces = [
        _piece(text, name) for name in ("err", "info", "warn", "os_id", "ensure_apptainer")
    ]

    bin_dir = tmp_path / "bin"
    tools = tmp_path / "tools"
    bin_dir.mkdir()
    tools.mkdir()
    # **진짜 apptainer 가 PATH 에 섞이면 안 된다**(이 PC·CI 에는 깔려 있다).
    # 쓰는 도구만 옮긴다.
    for tool in ("sed", "grep", "tr", "chmod", "cat"):
        found = shutil.which(tool)
        assert found, f"{tool} 이 없습니다"
        (tools / tool).symlink_to(found)
    log = tmp_path / "calls.log"
    fake_apptainer = "#!/bin/sh\necho apptainer version 1.5.3\n"
    if installed:
        _stub(bin_dir / "apptainer", "echo apptainer version 1.5.3\n")
    _stub(
        bin_dir / "apt-cache",
        f'printf "apptainer:\\n  Installed: (none)\\n  Candidate: {candidate}\\n"\n',
    )
    # apt-get install ... apptainer 가 불리면 「깔린」 것으로 만든다.
    _stub(
        bin_dir / "apt-get",
        f'echo "apt-get $*" >> "{log}"\n'
        f'case "$*" in *" apptainer"*|*apptainer_*.deb*) '
        f"printf '{fake_apptainer}' > \"{bin_dir}/apptainer\"; "
        f'chmod +x "{bin_dir}/apptainer";; esac\n',
    )
    # 번들에 동봉한 .deb — 있으면 ensure_apptainer 가 이것을 1순위로 깐다.
    here = tmp_path / "bundle"
    here.mkdir()
    if bundled:
        (here / "apptainer_debs").mkdir()
        (here / "apptainer_debs" / "apptainer_1.5.3-1~noble_amd64.deb").write_bytes(b"deb")
    _stub(
        bin_dir / "add-apt-repository",
        f'echo "add-apt-repository $*" >> "{log}"\nexit {0 if ppa_reachable else 1}\n',
    )
    os_release = tmp_path / "os-release"
    os_release.write_text(
        f'NAME="Test"\nID={os_id}\nVERSION="99 (os-release)"\n', encoding="utf-8"
    )

    script = "set -euo pipefail\n" + "\n".join([*constants, *pieces]) + "\nensure_apptainer\n"
    done = subprocess.run(
        # PATH 를 가짜 명령 자리로 좁히므로 bash 자신은 절대 경로로 부른다.
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:{tools}", "OS_RELEASE": str(os_release), "HERE": str(here)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


_no_bash = pytest.mark.skipif(
    shutil.which("bash") is None or os.name == "nt", reason="bash 가 있는 리눅스에서만"
)


def test_prepare_는_apptainer_를_기본_저장소에서_바로_찾지_않는다() -> None:
    """패키지 목록에 apptainer 를 넣으면 새 우분투 서버에서 apt 가 통째로 실패한다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    prepare = _piece(text, "cmd_prepare")
    installs = [line for line in prepare.splitlines() if "postgresql-contrib" in line]
    assert installs and all("apptainer" not in line for line in installs)
    assert "ensure_apptainer" in prepare
    assert "ppa:apptainer/ppa" in text


@_no_bash
def test_이미_깔려_있으면_아무것도_안_한다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path, installed=True)
    assert done.returncode == 0, done.stderr
    assert calls == []


@_no_bash
def test_번들에_deb_가_있으면_그것을_먼저_깐다(tmp_path: Path) -> None:
    """폐쇄망 — PPA 도 저장소도 안 닿는다. 사람이 .deb 를 구해 오지 않게 번들이 들고 간다."""
    done, calls = _ensure_apptainer(tmp_path, bundled=True, ppa_reachable=False)
    assert done.returncode == 0, done.stderr
    assert any("install" in one and "apptainer_debs/" in one for one in calls)
    assert not any(one.startswith("add-apt-repository") for one in calls)
    assert "apptainer version" in done.stdout


def test_번들이_apptainer_deb_를_동봉한다() -> None:
    """build_bundle.sh 가 빌드 머신에서 받아 넣고(PPA 가 잠깐 멎어도 세 번까지 — v0.4.96 의
    번들이 그 한 번에 .deb 없이 섰다), deploy.sh 가 그 폴더를 본다."""
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    installer = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert 'fetch_debs "$STAGE/apptainer_debs" apptainer' in builder
    assert "for attempt in 1 2 3" in _piece(builder, "fetch_debs")
    assert 'apt-get download "$@"' in _piece(builder, "fetch_debs")
    assert "apptainer_debs" in _piece(installer, "ensure_apptainer")


@_no_bash
def test_우분투면_공식_PPA_를_더해_깐다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path)
    assert done.returncode == 0, done.stderr
    ppa = next(i for i, one in enumerate(calls) if one.startswith("add-apt-repository"))
    assert "ppa:apptainer/ppa" in calls[ppa]
    # PPA 를 더한 **뒤에** 깐다.
    assert any("install" in one and " apptainer" in one for one in calls[ppa + 1 :])
    assert "apptainer version" in done.stdout


@_no_bash
def test_닿는_저장소에_있으면_PPA_를_더하지_않는다(tmp_path: Path) -> None:
    """사내 미러에 이미 있는 것을 굳이 바깥 PPA 로 받으러 가지 않는다."""
    done, calls = _ensure_apptainer(tmp_path, candidate="1.5.3-1~noble")
    assert done.returncode == 0, done.stderr
    assert not any(one.startswith("add-apt-repository") for one in calls)
    assert any("install" in one and " apptainer" in one for one in calls)


@_no_bash
def test_PPA_에_닿지_않으면_할_일을_말하고_멈춘다(tmp_path: Path) -> None:
    """폐쇄망 — **조용히 넘어가지 않고**, 무엇을 먼저 깔아야 하는지 말한다."""
    done, calls = _ensure_apptainer(tmp_path, ppa_reachable=False)
    assert done.returncode != 0
    assert ".deb" in done.stderr and "prepare" in done.stderr
    assert not any("install" in one and " apptainer" in one for one in calls)


@_no_bash
def test_우분투가_아니면_PPA_를_쓰지_않고_설치_안내를_준다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path, os_id="debian")
    assert done.returncode != 0
    assert "apptainer.org" in done.stderr
    assert not any(one.startswith("add-apt-repository") for one in calls)


# --- 임시 파일 상한 권한(ADR 0048) ----------------------------------------------------
#
# 앱이 읽기 요청마다 `temp_file_limit` 를 걸려면 앱 계정에 권한이 있어야 한다(superuser 만
# 바꾸는 설정, PostgreSQL 15 부터 GRANT). 못 주는 서버(대기 · 15 아래 · DB 가 다른 곳)에서
# update 가 멈추면 안 된다 — 앱은 권한이 없으면 상한 없이 돈다.


def _grant_temp_limit(
    tmp_path: Path, *, recovery: bool = False, version: str | None = "160004"
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    ha = (DEPLOY / "ha.sh").read_text(encoding="utf-8")
    pieces = [_piece(text, name) for name in ("err", "info", "warn", "grant_temp_limit")]
    pieces.append(_piece(ha, "pg_in_recovery"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    answer_version = f"echo {version}" if version else "exit 2"
    _stub(
        bin_dir / "sudo",
        f'echo "$*" >> "{log}"\n'
        'case "$*" in\n'
        f"  *pg_is_in_recovery*) echo {'t' if recovery else 'f'} ;;\n"
        f"  *server_version_num*) {answer_version} ;;\n"
        "esac\n",
    )
    script = "set -euo pipefail\nDB_USER=plmhub\n" + "\n".join(pieces) + "\ngrant_temp_limit\n"
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


@_no_bash
def test_주_DB_면_앱_계정에_임시_파일_상한_권한을_준다(tmp_path: Path) -> None:
    done, calls = _grant_temp_limit(tmp_path)
    assert done.returncode == 0, done.stderr
    assert any('GRANT SET ON PARAMETER temp_file_limit TO "plmhub"' in one for one in calls)


@_no_bash
@pytest.mark.parametrize(
    ("recovery", "version", "said"),
    [(True, "160004", ""), (False, "140011", "15 아래"), (False, None, "붙지 못해")],
)
def test_권한을_못_주는_서버에서도_멈추지_않는다(
    tmp_path: Path, recovery: bool, version: str | None, said: str
) -> None:
    """대기 서버(주에서 준 것이 복제로 온다) · 15 아래 · DB 가 다른 서버."""
    done, calls = _grant_temp_limit(tmp_path, recovery=recovery, version=version)
    assert done.returncode == 0, done.stderr
    assert not any("GRANT" in one for one in calls)
    assert said in done.stderr


def test_update_와_prepare_가_권한을_주고_remove_는_거둔_뒤_역할을_지운다() -> None:
    """권한이 남은 역할은 DROP ROLE 이 거절한다 — remove 가 거기서 멈춘다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    update = _piece(text, "cmd_update")
    assert update.index("run_migrations") < update.index("grant_temp_limit")
    assert update.index("grant_temp_limit") < update.index('systemctl start "$SERVICE_NAME"')
    assert "grant_temp_limit" in _piece(text, "cmd_prepare")
    remove = text[text.index('REVOKE SET ON PARAMETER temp_file_limit FROM "$DB_USER"') :]
    assert "DROP ROLE IF EXISTS" in remove[:400]


# --- 꺼 둔 워커(ADR 0049) ---------------------------------------------------------------
#
# 운영에서 지도 계산이 워커를 되풀이해 죽여 워커를 껐더니, update 가 다시 켰다(2026-11-02).


def _setup_worker(
    tmp_path: Path, *, had_unit: bool, state: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [_piece(text, name) for name in ("err", "info", "warn", "setup_worker")]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    here = tmp_path / "bundle"
    here.mkdir()
    (here / "worker.service.template").write_text("[Unit]\n", encoding="utf-8")
    unit = tmp_path / "plm-worker.service"
    if had_unit:
        unit.write_text("[Unit]\n", encoding="utf-8")
    log = tmp_path / "calls.log"
    _stub(
        bin_dir / "systemctl",
        f'echo "systemctl $*" >> "{log}"\n'
        f'case "$1" in is-enabled) echo {state}; [ {state} = enabled ] ;; esac\n',
    )
    script = (
        "set -euo pipefail\n"
        f'HERE="{here}"\nWORKER_SERVICE_UNIT="{unit}"\nWORKER_SERVICE_NAME=plm-worker\n'
        'render_unit_paths() { cat "$1"; }\n' + "\n".join(pieces) + "\nsetup_worker\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


@_no_bash
def test_update_는_꺼_둔_워커를_켜지_않는다(tmp_path: Path) -> None:
    done, calls = _setup_worker(tmp_path, had_unit=True, state="disabled")
    assert done.returncode == 0, done.stderr
    assert not any(one.startswith(("systemctl enable", "systemctl restart")) for one in calls)
    assert "꺼 둔 상태라 켜지 않습니다" in done.stderr


@_no_bash
@pytest.mark.parametrize(("had_unit", "state"), [(True, "enabled"), (False, "disabled")])
def test_켜_둔_워커와_처음_설치는_켜고_다시_띄운다(
    tmp_path: Path, had_unit: bool, state: str
) -> None:
    """처음 설치는 유닛이 없어 `is-enabled` 가 disabled 라고 답한다 — 그것은 끈 것이 아니다."""
    done, calls = _setup_worker(tmp_path, had_unit=had_unit, state=state)
    assert done.returncode == 0, done.stderr
    assert "systemctl enable plm-worker" in calls
    assert "systemctl restart plm-worker" in calls


@_no_bash
@pytest.mark.parametrize(
    ("action", "state", "worker"),
    [
        ("restart", "disabled", False),
        ("start", "disabled", False),
        ("restart", "enabled", True),
        ("stop", "disabled", True),
    ],
)
def test_restart_도_꺼_둔_워커는_띄우지_않는다(
    tmp_path: Path, action: str, state: str, worker: bool
) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in ("err", "info", "warn", "units_of", "cmd_service", "health_check")
    ]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "worker.service").write_text("", encoding="utf-8")
    log = tmp_path / "calls.log"
    _stub(
        bin_dir / "systemctl",
        f'echo "systemctl $*" >> "{log}"\n'
        f'case "$1" in is-enabled) echo {state}; [ {state} = enabled ] ;; esac\n',
    )
    _stub(bin_dir / "curl", "exit 0\n")
    script = (
        "set -euo pipefail\n"
        f'ETC="{etc}"\nSERVICE_NAME=plm\nWORKER_SERVICE_NAME=plm-worker\n'
        "WORKER_SERVICE_UNIT=/worker.service\nMCP_SERVICE_UNIT=/mcp.service\nAPP_PORT=1\n"
        "sleep() { :; }\n" + "\n".join(pieces) + f"\ncmd_service {action}\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    acted = [one for one in calls if one.startswith(f"systemctl {action}")]
    assert acted and ("plm-worker" in acted[0]) is worker, acted


def test_pg_tune_은_보여_주기만이_기본이고_바꾸면_재시작할_것을_말한다() -> None:
    """서버 전체 설정을 바꾸는 스크립트다 — **물어보지 않고 바꾸지 않는다**(`--apply` 일 때만
    ALTER SYSTEM), PostgreSQL 을 스스로 재시작하지 않는다(사람이 한가한 때). 개발 PC 는
    `--url` 로 같은 것을 쓴다."""
    script = (DEPLOY / "pg-tune.sh").read_text(encoding="utf-8")
    assert "APPLY=0" in script and "if (( ! APPLY )); then" in script
    assert "ALTER SYSTEM SET" in script and "pg_reload_conf()" in script
    assert "pending_restart" in script
    # 재시작은 말로만 — 스크립트가 직접 부르지 않는다.
    lines = [line.strip() for line in script.splitlines()]
    assert not any(line.startswith(("systemctl", "service ", "pg_ctl")) for line in lines)
    assert "--url" in script
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert 'pg-tune)        shift; exec "$HERE/pg-tune.sh" "$@" ;;' in deploy


# --- 뜻으로 찾기의 바탕(ADR 0050) — pgvector · Ollama ---------------------------------------
#
# pgvector 는 superuser 만 만든다 — 배포가 마이그레이션 앞에서 postgres 계정으로 만든다. 대기
# 서버는 만들 수 없고(이중화의 갱신은 B 먼저), 폐쇄망은 번들의 .deb 로 깐다. Ollama · 모델은
# 서버에 하나다. **pgvector 는 뜻으로 찾기의 표(ADR 0052)가 쓴다** — 못 갖추면 마이그레이션
# 앞에서 멈춘다(갱신은 서비스를 내리기 전 — 옛 판이 그대로 돈다). Ollama · 모델은 못 갖춰도
# 갱신이 끝난다(앱은 모델 없이도 돌고 서버 화면이 말한다 — 운영의 갱신은 스크립트가 돌린다).


def _vector_sql(text: str) -> str:
    found = re.search(r'^VECTOR_SQL=".*?"$', text, re.M | re.S)
    assert found, "deploy.sh 에 VECTOR_SQL 이 없습니다"
    return found.group(0)


def _ensure_vector(
    tmp_path: Path,
    *,
    package: bool = True,
    bundled: bool = False,
    apt_ok: bool = True,
    recovery: bool = False,
    primary_has: bool = True,
    version: str | None = "160004",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    ha = (DEPLOY / "ha.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in (
            "err",
            "info",
            "warn",
            "apt_quiet",
            "ensure_vector_package",
            "ensure_vector",
        )
    ]
    pieces.append(_piece(ha, "pg_in_recovery"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    share = tmp_path / "share"
    control = share / "16" / "extension" / "vector.control"
    control.parent.mkdir(parents=True)
    if package:
        control.write_text("", encoding="utf-8")
    here = tmp_path / "bundle"
    (here / "pgvector_debs").mkdir(parents=True)
    if bundled:
        (here / "pgvector_debs" / "postgresql-16-pgvector_0.6.0-1_amd64.deb").write_bytes(
            b"deb"
        )
    log = tmp_path / "calls.log"
    answer_version = f"echo {version}" if version else "exit 2"
    has = "echo 0.6.0" if primary_has or not recovery else ":"
    _stub(
        bin_dir / "sudo",
        # SQL 이 여러 줄이라 한 줄로 적는다.
        f'echo "sudo $*" | tr "\\n" " " >> "{log}"; echo >> "{log}"\n'
        'case "$*" in\n'
        f"  *pg_is_in_recovery*) echo {'t' if recovery else 'f'} ;;\n"
        f"  *server_version_num*) {answer_version} ;;\n"
        f"  *extversion*) {has} ;;\n"
        "esac\n",
    )
    # 저장소 — 닿으면 깔린다. 번들의 .deb 는 apt 가 못 닿아도 dpkg 가 깐다.
    _stub(
        bin_dir / "apt-get",
        # 묻지 않게 불렸는지도 적는다.
        f'echo "apt-get $DEBIAN_FRONTEND:$NEEDRESTART_SUSPEND $*" >> "{log}"\n'
        + (f'touch "{control}"\n' if apt_ok else "exit 100\n"),
    )
    _stub(bin_dir / "dpkg", f'echo "dpkg $*" >> "{log}"\ntouch "{control}"\n')
    script = (
        "set -euo pipefail\nDB_NAME=plmhub\n"
        f'HERE="{here}"\nPG_SHARE="{share}"\n{_vector_sql(text)}\n'
        + "\n".join(pieces)
        + "\nensure_vector\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


@_no_bash
def test_주_DB_에_pgvector_를_extensions_스키마로_만든다(tmp_path: Path) -> None:
    done, calls = _ensure_vector(tmp_path)
    assert done.returncode == 0, done.stderr
    made = [one for one in calls if "CREATE EXTENSION vector SCHEMA extensions" in one]
    assert made and "-d plmhub" in made[0]
    assert "GRANT USAGE ON SCHEMA extensions TO PUBLIC" in made[0]
    assert not any(one.startswith("apt-get") for one in calls)
    assert "pgvector: 0.6.0" in done.stdout


@_no_bash
def test_폐쇄망이면_번들의_deb_로_깐다(tmp_path: Path) -> None:
    done, calls = _ensure_vector(tmp_path, package=False, bundled=True, apt_ok=False)
    assert done.returncode == 0, done.stderr
    assert any(
        one.startswith("dpkg -i") and "pgvector_debs/postgresql-16-pgvector_" in one
        for one in calls
    )


@_no_bash
def test_apt_는_묻지_않고_다른_서비스를_다시_띄우지_않는다(tmp_path: Path) -> None:
    """우분투 24.04 의 needrestart 는 패키지를 깔면 「어느 서비스를 다시 띄울까」 를 묻는다 —
    스크립트로 도는 갱신이 거기서 선다. 고르는 쪽(자동)은 그 서버의 PostgreSQL 을 다시 띄울 수
    있다."""
    done, calls = _ensure_vector(tmp_path, package=False)
    assert done.returncode == 0, done.stderr
    installs = [one for one in calls if one.startswith("apt-get")]
    assert installs and all(one.startswith("apt-get noninteractive:1 ") for one in installs)
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for name in ("ensure_vector_package", "ensure_ollama"):
        body = _piece(text, name)
        assert "apt_quiet install" in body and "apt-get install" not in body, name


@_no_bash
def test_번들도_저장소도_없으면_할_일을_말하고_실패를_알린다(tmp_path: Path) -> None:
    """할 일을 말하고 1 — 갱신 · 설치는 `require_vector` 가 거기서 멈춘다."""
    done, calls = _ensure_vector(tmp_path, package=False, apt_ok=False)
    assert done.returncode != 0
    assert "apt-get download postgresql-16-pgvector" in done.stderr
    assert "sudo ./deploy.sh pgvector" in done.stderr
    assert not any("CREATE EXTENSION" in one for one in calls)


@_no_bash
def test_대기_서버는_패키지만_깔고_확장은_주의_갱신에_맡긴다(
    tmp_path: Path,
) -> None:
    """이중화의 갱신은 B(대기) 먼저다 — 대기는 확장을 못 만든다. 주에 아직 없어도 B 의 갱신은
    지나가고, A 의 갱신이 만들어 복제로 온다. 스크립트가 돌리는 갱신에 사람 손이 끼지
    않는다."""
    for primary_has, said in ((True, "복제로 왔다"), (False, "주 서버의 갱신이 만들어")):
        (tmp_path / str(primary_has)).mkdir()
        done, calls = _ensure_vector(
            tmp_path / str(primary_has), package=False, recovery=True, primary_has=primary_has
        )
        assert done.returncode == 0, done.stderr
        assert any(one.startswith("apt-get") and "pgvector" in one for one in calls)
        assert not any("CREATE EXTENSION vector" in one for one in calls)
        assert said in done.stdout


@_no_bash
def test_PostgreSQL_에_못_붙으면_거기서_할_일을_말한다(tmp_path: Path) -> None:
    """DB 가 다른 서버 — 그 서버에서 칠 한 줄을 주고 2(「이 서버에서는 모른다」 — 있는지는
    마이그레이션이 본다)."""
    done, calls = _ensure_vector(tmp_path, version=None)
    assert done.returncode == 2
    assert "CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions" in done.stderr
    assert not any(one.startswith(("apt-get", "dpkg")) for one in calls)


def test_갱신은_pgvector_를_못_갖추면_내리기_전에_멈춘다() -> None:
    """뜻으로 찾기의 표(ADR 0052)가 확장을 쓴다 — 내린 뒤 마이그레이션에서 멈추면 서비스가 꺼진
    채 남는다. 그래서 update 는 서비스를 **내리기 전에**, install · reset 은 마이그레이션
    앞에서
    `require_vector`(못 갖추면 멈춤). prepare 는 경고하고 이어 간다(뒤의 apptainer)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    update = _piece(text, "cmd_update")
    assert update.index("require_vector") < update.index('systemctl stop "$SERVICE_NAME"')
    for command in ("cmd_install", "cmd_reset"):
        body = _piece(text, command)
        assert body.index("require_vector") < body.index("run_migrations"), command
    for command in ("cmd_install", "cmd_update", "cmd_reset"):
        assert "ensure_vector ||" not in _piece(text, command), command
    prepare = _piece(text, "cmd_prepare")
    assert prepare.count('ensure_vector || warn "') == 1
    standby = prepare[: prepare.index("        ensure_apptainer\n")]
    assert 'ensure_vector_package "$PG_VERSION" || true' in standby
    # 따로 부를 때는 실패가 실패다.
    assert '    pgvector)       ensure_vector || err "' in text


@_no_bash
@pytest.mark.parametrize(
    ("rc", "stops", "said"),
    [(0, False, ""), (1, True, "멈춥니다"), (2, False, "확인하지 못했습니다")],
)
def test_require_vector_는_못_갖추면_멈추고_모르면_마이그레이션에_맡긴다(
    rc: int, stops: bool, said: str
) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [_piece(text, name) for name in ("err", "info", "warn", "require_vector")]
    script = (
        "set -euo pipefail\n"
        + "\n".join(pieces)
        + f"\nensure_vector() {{ return {rc}; }}\nrequire_vector\necho 이어감\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (done.returncode != 0) is stops, done.stderr
    assert ("이어감" in done.stdout) is not stops
    assert said in done.stderr


def test_번들이_pgvector_deb_를_우분투_판으로_동봉한다() -> None:
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert "pgvector_debs" in builder
    # PGDG 만 뺀다 — 러너는 우분투 저장소를 미러 목록으로 가리켜 주소로는 못 고른다.
    assert "apt-cache madison" in builder and "$3 !~ /pgdg/" in builder
    assert "pgvector_debs" in _piece(
        (DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "ensure_vector_package"
    )


def test_번들은_서버와_같은_우분투에서_만들고_deb_가_빠지면_멈춘다() -> None:
    """`ubuntu-latest` 가 26.04 로 바뀌자 서버(24.04)용 .deb 를 못 받아, 빌드는 경고만 하고
    .deb 없는 번들이 나갔다(v0.4.69 · v0.4.70) — 폐쇄망 서버는 그것으로 apptainer · pgvector 를
    깐다."""
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    # 일 하나씩(들여쓰기 두 칸의 `<이름>:` 줄에서 자른다).
    jobs = re.split(r"\n  (?=[\w-]+:\s*\n)", release)
    build = next(job for job in jobs if "./deploy/build_bundle.sh" in job)
    assert "runs-on: ubuntu-24.04" in build
    assert "apptainer_debs/apptainer_" in build
    assert "pgvector_debs/postgresql-16-pgvector_" in build


def test_복구는_덤프의_pgvector_를_먼저_만든다() -> None:
    """앱 계정의 pg_restore 는 확장을 못 만든다 — 그것을 쓰는 표가 안 돌아온 채 끝난다."""
    restore = (DEPLOY / "restore.sh").read_text(encoding="utf-8")
    made = restore.index("CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions")
    assert made < restore.index("pg_restore --host")
    assert "EXTENSION - vector" in restore


def _setup_embedding(
    tmp_path: Path,
    *,
    env: str = "",
    installed: bool = False,
    has_model: bool = False,
    bundle: bool = False,
    online: bool = True,
    dims: int = 1024,
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in (
            "err",
            "info",
            "warn",
            "env_file_get",
            "setup_embedding",
            "ollama_up",
            "ensure_ollama",
            "ollama_models_dir",
            "ensure_ollama_model",
            "check_embedding",
        )
    ]
    version = re.search(r"^OLLAMA_VERSION=.*$", text, re.M)
    assert version
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    unit = tmp_path / "ollama.service"
    home = tmp_path / "ollama-home"
    state = tmp_path / "state"
    state.mkdir()
    log = tmp_path / "calls.log"
    env_file = tmp_path / ".env"
    env_file.write_text(env, encoding="utf-8")
    if installed:
        (prefix / "bin").mkdir()
        _stub(prefix / "bin" / "ollama", "exit 0\n")
        unit.write_text("[Service]\n", encoding="utf-8")
    if has_model:
        (state / "model").write_text("", encoding="utf-8")
    # 받는 Ollama — bin/ollama 하나든 묶음.
    payload = tmp_path / "payload"
    (payload / "bin").mkdir(parents=True)
    _stub(payload / "bin" / "ollama", "exit 0\n")
    fake_tar = tmp_path / "ollama.tar"
    subprocess.run(["tar", "-C", str(payload), "-cf", str(fake_tar), "bin"], check=True)
    ai = tmp_path / "ai"
    if bundle:
        (ai / "models" / "manifests" / "registry.ollama.ai" / "library" / "bge-m3").mkdir(
            parents=True
        )
        (
            ai
            / "models"
            / "manifests"
            / "registry.ollama.ai"
            / "library"
            / "bge-m3"
            / "latest"
        ).write_text("{}", encoding="utf-8")
        (ai / "models" / "blobs").mkdir()
        (ai / "models" / "blobs" / "sha256-abc").write_text("w", encoding="utf-8")
        subprocess.run(
            ["tar", "-C", str(payload), "-czf", str(ai / "ollama-linux-amd64.tgz"), "bin"],
            check=True,
        )
    _stub(
        bin_dir / "curl",
        'url=""; out=""; prev=""\n'
        'for a in "$@"; do\n'
        '  [ "$prev" = "-o" ] && out="$a"\n'
        '  case "$a" in http*) url="$a";; esac\n'
        '  prev="$a"\n'
        "done\n"
        f'echo "curl $url" >> "{log}"\n'
        'case "$url" in\n'
        "  */api/version) exit 0 ;;\n"
        f'  */api/show) [ -f "{state}/model" ] ;;\n'
        f'  */api/pull) touch "{state}/model" ;;\n'
        f"  */api/embed) echo '{{\"embeddings\": [[{', '.join(['0.1'] * dims)}]]}}' ;;\n"
        f'  https://github.com/*) {"" if online else "exit 22;"} cp "{fake_tar}" "$out" ;;\n'
        "esac\n",
    )
    _stub(bin_dir / "zstd", 'cat "$2"\n')
    _stub(
        bin_dir / "systemctl",
        f'echo "systemctl $*" >> "{log}"\n'
        f'case "$1" in cat) [ -f "{unit}" ] ;; show) echo "Environment=" ;; esac\n',
    )
    _stub(
        bin_dir / "getent",
        f'case "$1" in passwd) echo "ollama:x:1:1::{home}:/bin/false" ;; esac\n',
    )
    _stub(bin_dir / "install", 'for last; do :; done; mkdir -p "$last"\n')
    for tool in ("chown", "useradd", "usermod", "apt-get"):
        _stub(bin_dir / tool, f'echo "{tool} $*" >> "{log}"\n')
    script = (
        "set -euo pipefail\n"
        f'ENV_FILE="{env_file}"\nOLLAMA_PREFIX="{prefix}"\nOLLAMA_UNIT="{unit}"\n'
        f'AI_BUNDLE="{ai}"\nEMBEDDING_DIM=1024\n{version.group(0)}\n'
        "sleep() { :; }\nid() { return 0; }\n" + "\n".join(pieces) + "\nsetup_embedding\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls, home / ".ollama" / "models"


@_no_bash
def test_임베딩을_끈_설치는_Ollama_를_깔지_않는다(tmp_path: Path) -> None:
    done, calls, _ = _setup_embedding(tmp_path, env="EMBEDDING_BACKEND=off\n")
    assert done.returncode == 0, done.stderr
    assert calls == [] and "끔" in done.stdout


@_no_bash
def test_다른_서버의_Ollama_를_쓰면_여기_깔지_않는다(tmp_path: Path) -> None:
    done, calls, _ = _setup_embedding(tmp_path, env="OLLAMA_BASE_URL=http://10.0.0.5:11434\n")
    assert done.returncode == 0, done.stderr
    assert calls == [] and "다른 서버" in done.stdout


@_no_bash
def test_없으면_박은_판을_받아_띄우고_모델을_받아_한_번_바꿔_본다(tmp_path: Path) -> None:
    done, calls, _ = _setup_embedding(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (
        "curl https://github.com/ollama/ollama/releases/download/v0.30.10/"
        "ollama-linux-amd64.tar.zst" in calls
    )
    unit = (tmp_path / "ollama.service").read_text(encoding="utf-8")
    assert f"ExecStart={tmp_path}/prefix/bin/ollama serve" in unit
    # 이 서버 안에서만 듣는다.
    assert "Environment=OLLAMA_HOST=127.0.0.1:11434" in unit
    assert "systemctl enable --now ollama" in calls
    assert "curl http://127.0.0.1:11434/api/pull" in calls
    assert calls.index("curl http://127.0.0.1:11434/api/pull") < calls.index(
        "curl http://127.0.0.1:11434/api/embed"
    )
    assert "1024차원" in done.stdout


@_no_bash
def test_이미_있는_Ollama_는_판도_유닛도_건드리지_않는다(tmp_path: Path) -> None:
    """서버에 하나 — 다른 제품(보고서 보관함 같은)이 깐 것을 함께 쓴다."""
    done, calls, _ = _setup_embedding(tmp_path, installed=True, has_model=True)
    assert done.returncode == 0, done.stderr
    assert not any("github.com" in one or "/api/pull" in one for one in calls)
    assert (tmp_path / "ollama.service").read_text(encoding="utf-8") == "[Service]\n"


@_no_bash
def test_폐쇄망이면_임베딩_꾸러미에서_Ollama_와_모델을_깐다(tmp_path: Path) -> None:
    done, calls, store = _setup_embedding(tmp_path, bundle=True, online=False)
    assert not any("github.com" in one or "/api/pull" in one for one in calls)
    assert (tmp_path / "prefix" / "bin" / "ollama").exists()
    assert (store / "blobs" / "sha256-abc").exists()
    assert (
        store / "manifests" / "registry.ollama.ai" / "library" / "bge-m3" / "latest"
    ).exists()
    # 가짜 Ollama 는 복사한 모델을 못 본다 — 그래서 끝의 확인에서 멈춘다. 받으러 가지는 않는다.
    assert "Ollama 에 안 보입니다" in done.stderr


@_no_bash
def test_못_받거나_차원이_다르면_실패로_말한다(tmp_path: Path) -> None:
    """배포는 계속한다(`setup_embedding || warn`) — 서버 화면이 다시 말한다."""
    (tmp_path / "offline").mkdir()
    done, _, _ = _setup_embedding(tmp_path / "offline", online=False)
    assert done.returncode != 0 and "build_ai_bundle.sh" in done.stderr
    (tmp_path / "other").mkdir()
    done, _, _ = _setup_embedding(tmp_path / "other", installed=True, has_model=True, dims=768)
    assert done.returncode != 0 and "768" in done.stderr


def test_임베딩은_앱이_뜬_뒤에_돌고_실패해도_배포를_멈추지_않는다() -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for command in ("cmd_install", "cmd_update"):
        body = _piece(text, command)
        assert body.index("setup_embedding") > body.index("health_check"), command
        assert 'setup_embedding || warn "' in body, command
    assert "    ollama)" in text


def test_임베딩_꾸러미는_deploy_sh_의_Ollama_판을_쓴다() -> None:
    """두 곳에 적으면 인터넷으로 까는 서버와 꾸러미로 까는 서버의 판이 갈린다."""
    builder = (DEPLOY / "build_ai_bundle.sh").read_text(encoding="utf-8")
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pattern = re.search(r"sed -n '(s/\^OLLAMA_VERSION=.*?)' deploy/deploy\.sh", builder)
    assert pattern, "build_ai_bundle.sh 가 deploy.sh 에서 판을 읽지 않습니다"
    picked = subprocess.run(
        ["sed", "-n", pattern.group(1)],
        input=deploy,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert picked and f'OLLAMA_VERSION="${{OLLAMA_VERSION:-{picked}}}"' in deploy


# --- 리랭커(ADR 0072) — llama.cpp 서버를 꾸러미에서 깔고 GPU 면 GPU 로 -----------------------


def _setup_rerank(
    tmp_path: Path,
    *,
    env: str = "",
    bundle: bool = True,
    gpu: bool = True,
    installed: str = "",
    bad_sum: bool = False,
    scores: str = "[3.2, -9.5]",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """`setup_rerank` 을 가짜 명령과 함께 — tar · sha256sum · python3 은 진짜다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in (
            "err",
            "info",
            "warn",
            "env_file_get",
            "setup_rerank",
            "rerank_up",
            "rerank_gpu",
            "ensure_rerank",
            "check_rerank",
        )
    ]
    settings = "\n".join(
        re.search(rf"^{name}=.*$", text, re.M).group(0)  # type: ignore[union-attr]
        for name in (
            "RERANK_LLAMA_BUILD",
            "RERANK_PREFIX",
            "RERANK_UNIT",
            "RERANK_MODEL_FILE",
            "RERANK_ALIAS",
            "RERANK_CHECK_BODY",
            "RERANK_CHECK_MARGIN",
        )
    )
    build = "b12024"
    bin_dir, prefix, log = tmp_path / "bin", tmp_path / "prefix", tmp_path / "calls.log"
    bin_dir.mkdir()
    prefix.mkdir()
    ai = tmp_path / "ai"
    if bundle:
        rerank_dir = ai / "rerank"
        rerank_dir.mkdir(parents=True)
        for name, top, files in (
            (
                f"llama-{build}-bin-ubuntu-cuda-12.8-x64.tar.gz",
                f"llama-{build}",
                ["llama-server"],
            ),
            (
                f"cudart-llama-{build}-bin-ubuntu-cuda-12.8-x64.tar.gz",
                f"cudart-llama-{build}-bin-ubuntu-cuda-12.8-x64",
                ["libcudart.so.12"],
            ),
            (f"llama-{build}-bin-ubuntu-x64.tar.gz", f"llama-{build}", ["llama-server"]),
        ):
            stage = tmp_path / "stage" / name / top
            stage.mkdir(parents=True)
            for one in files:
                _stub(stage / one, f"echo {name}\n")
            subprocess.run(
                ["tar", "-C", str(stage.parent), "-czf", str(rerank_dir / name), top],
                check=True,
            )
        (rerank_dir / "bge-reranker-v2-m3-f16.gguf").write_text("gguf", encoding="utf-8")
        subprocess.run("sha256sum -- * > SHA256SUMS", shell=True, cwd=rerank_dir, check=True)
        if bad_sum:
            (rerank_dir / "bge-reranker-v2-m3-f16.gguf").write_text(
                "다른 것", encoding="utf-8"
            )
    if installed:
        kind = installed.split()[1]
        (prefix / f"{build}-{kind}").mkdir()
        _stub(prefix / f"{build}-{kind}" / "llama-server", "exit 0\n")
        (prefix / "models").mkdir()
        (prefix / "models" / "bge-reranker-v2-m3-f16.gguf").write_text(
            "gguf", encoding="utf-8"
        )
        (prefix / "INSTALLED").write_text(installed + "\n", encoding="utf-8")
    _stub(
        bin_dir / "curl",
        'url=""\nfor a in "$@"; do case "$a" in http*) url="$a";; esac; done\n'
        f'echo "curl $url" >> "{log}"\n'
        'case "$url" in\n'
        "  */health) exit 0 ;;\n"
        f"  */v1/rerank) python3 -c 'import json; s = {scores}; "
        'print(json.dumps({"results": [{"index": i, "relevance_score": v} '
        "for i, v in enumerate(s)]}))' ;;\n"
        "esac\n",
    )
    if gpu:
        _stub(bin_dir / "nvidia-smi", 'echo "GPU 0: NVIDIA L40S (UUID: GPU-x)"\n')
    _stub(bin_dir / "systemctl", f'echo "systemctl $*" >> "{log}"\n')
    _stub(
        bin_dir / "install",
        'for a in "$@"; do case "$a" in -*) ;; *) mkdir -p "$a";; esac; done\n',
    )
    for tool in ("useradd", "usermod", "getent"):
        _stub(bin_dir / tool, f'echo "{tool} $*" >> "{log}"\n')
    script = (
        "set -euo pipefail\n"
        f'ENV_FILE="{tmp_path / ".env"}"\nAI_BUNDLE="{ai}"\n{settings}\n'
        f'RERANK_PREFIX="{prefix}"\nRERANK_UNIT="{tmp_path / "sp-rerank.service"}"\n'
        "sleep() { :; }\nid() { return 1; }\n" + "\n".join(pieces) + "\nsetup_rerank\n"
    )
    (tmp_path / ".env").write_text(env, encoding="utf-8")
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


@_no_bash
def test_리랭커는_GPU_가_보이면_CUDA_판을_꾸러미에서_깔고_띄워_한_번_매겨_본다(
    tmp_path: Path,
) -> None:
    done, calls = _setup_rerank(tmp_path)
    assert done.returncode == 0, done.stderr
    prefix = tmp_path / "prefix"
    assert (prefix / "b12024-gpu" / "llama-server").exists()
    assert (prefix / "b12024-gpu" / "libcudart.so.12").exists()  # CUDA 런타임도 같은 자리
    assert (prefix / "INSTALLED").read_text(encoding="utf-8").startswith("b12024 gpu ")
    unit = (tmp_path / "sp-rerank.service").read_text(encoding="utf-8")
    assert f"ExecStart={prefix}/b12024-gpu/llama-server -m {prefix}/models/" in unit
    assert "--reranking" in unit and "--host 127.0.0.1 --port 11436" in unit
    assert "-ngl 99" in unit and f"Environment=LD_LIBRARY_PATH={prefix}/b12024-gpu" in unit
    assert "systemctl restart sp-rerank" in calls
    assert "curl http://127.0.0.1:11436/v1/rerank" in calls
    assert "GPU — GPU 0: NVIDIA L40S" in done.stdout


@_no_bash
def test_리랭커는_GPU_가_없으면_CPU_판으로(tmp_path: Path) -> None:
    done, _ = _setup_rerank(tmp_path, gpu=False)
    assert done.returncode == 0, done.stderr
    unit = (tmp_path / "sp-rerank.service").read_text(encoding="utf-8")
    assert "/b12024-cpu/llama-server" in unit and "-ngl" not in unit
    assert " · CPU · " in done.stdout


@_no_bash
def test_리랭커를_끄거나_다른_서버면_깔지_않는다(tmp_path: Path) -> None:
    (tmp_path / "off").mkdir()
    done, calls = _setup_rerank(tmp_path / "off", env="RERANK_BACKEND=off\n")
    assert done.returncode == 0 and calls == [] and "끔" in done.stdout
    (tmp_path / "remote").mkdir()
    done, calls = _setup_rerank(tmp_path / "remote", env="RERANK_URL=http://10.0.0.5:11436\n")
    assert done.returncode == 0 and calls == [] and "다른 서버" in done.stdout


@_no_bash
def test_리랭커_꾸러미가_없거나_해시가_다르면_실패로_말한다(tmp_path: Path) -> None:
    """배포는 계속한다(`setup_rerank || warn`) — 검색은 거리로만 고르고 서버 화면이 말한다."""
    (tmp_path / "none").mkdir()
    done, _ = _setup_rerank(tmp_path / "none", bundle=False)
    assert done.returncode != 0 and "build_ai_bundle.sh" in done.stderr
    (tmp_path / "bad").mkdir()
    done, _ = _setup_rerank(tmp_path / "bad", bad_sum=True)
    assert done.returncode != 0 and "해시가 다릅니다" in done.stderr


@_no_bash
def test_꾸러미가_없어도_이미_깔린_리랭커는_그대로_쓴다(tmp_path: Path) -> None:
    done, _ = _setup_rerank(tmp_path, bundle=False, installed="b12024 gpu abc")
    assert done.returncode == 0, done.stderr
    assert "깔린 것(b12024 gpu abc)을 그대로" in done.stdout
    assert "/b12024-gpu/llama-server" in (tmp_path / "sp-rerank.service").read_text(
        encoding="utf-8"
    )
    # GPU 가 보여도 깔린 것이 CPU 판이면 CPU 라고 말한다.
    (tmp_path / "cpu").mkdir()
    done, _ = _setup_rerank(tmp_path / "cpu", bundle=False, installed="b12024 cpu abc")
    assert done.returncode == 0, done.stderr
    assert " · CPU · " in done.stdout and "GPU —" not in done.stdout


@_no_bash
def test_리랭커의_점수가_이상하면_실패로_말한다(tmp_path: Path) -> None:
    """맞는 짝이 엉뚱한 짝보다 **넉넉히** 높지 않으면 — 모델 변환에서 분류 머리가 빠지면
    점수가 다 0 근처라 앞이 조금 큰 것으로는 못 잡는다(바른 모델은 13 쯤 높다)."""
    for name, scores in (("flat", "[0.1, 0.1]"), ("barely", "[0.31, 0.3]")):
        (tmp_path / name).mkdir()
        done, _ = _setup_rerank(tmp_path / name, scores=scores)
        assert done.returncode != 0 and "점수가 이상합니다" in done.stderr, name
        assert "날 점수로 5 이상" in done.stderr, name
    (tmp_path / "real").mkdir()
    done, _ = _setup_rerank(tmp_path / "real", scores="[2.09, -10.99]")  # 2026-11-14 실측
    assert done.returncode == 0, done.stderr


def test_리랭커는_앱이_뜬_뒤에_돌고_실패해도_배포를_멈추지_않는다() -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for command in ("cmd_install", "cmd_update"):
        body = _piece(text, command)
        assert body.index("setup_rerank") > body.index("setup_embedding"), command
        assert 'setup_rerank || warn "' in body, command
    assert "    rerank)" in text


def test_임베딩_꾸러미는_deploy_sh_의_리랭커_판을_쓴다() -> None:
    builder = (DEPLOY / "build_ai_bundle.sh").read_text(encoding="utf-8")
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for name in ("RERANK_LLAMA_BUILD", "RERANK_MODEL_FILE"):
        pattern = re.search(rf"sed -n '(s/\^{name}=.*?)' deploy/deploy\.sh", builder)
        assert pattern, f"build_ai_bundle.sh 가 deploy.sh 에서 {name} 을 읽지 않습니다"
        picked = subprocess.run(
            ["sed", "-n", pattern.group(1)], input=deploy, capture_output=True, text=True
        ).stdout.strip()
        assert picked and picked in deploy, name


@_no_bash
def test_임베딩_꾸러미는_deploy_sh_의_확인_짝으로_바꾼_리랭커를_매겨_본다() -> None:
    """꾸러미를 만들 때의 확인과 서버 배포의 확인(`check_rerank`)이 같은 짝 · 같은 기준이다 —
    한쪽만 고치면 꾸러미는 통과하고 서버에서 떨어진다(또는 거꾸로)."""
    builder = (DEPLOY / "build_ai_bundle.sh").read_text(encoding="utf-8")
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    lines = [
        one
        for one in builder.splitlines()
        if one.startswith(("RERANK_CHECK_BODY=", "RERANK_CHECK_MARGIN="))
    ]
    assert len(lines) == 2, lines
    show = 'printf "%s\\n%s\\n" "$RERANK_CHECK_BODY" "$RERANK_CHECK_MARGIN"'
    shown = subprocess.run(
        [shutil.which("bash") or "bash", "-c", "\n".join([*lines, show])],
        cwd=DEPLOY.parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    body = re.search(r"^RERANK_CHECK_BODY='(.*)'$", deploy, re.M)
    margin = re.search(r"^RERANK_CHECK_MARGIN=([0-9.]+)$", deploy, re.M)
    assert body and margin
    assert shown == [body.group(1), margin.group(1)]
    sent = json.loads(body.group(1))  # 그대로 보내는 JSON 이다
    assert sent["query"] and len(sent["documents"]) == 2
    assert '-d "$RERANK_CHECK_BODY"' in builder and '"$RERANK_CHECK_MARGIN"' in builder
    assert "sentencepiece==0.2.2" in builder  # 그 판의 목록대로면 변환이 떨어진다(ADR 0072)


def _publish_ai_bundle(
    tmp_path: Path, *, tag_exists: bool = False, ai_repo: str | None = "owner/repo-ai-bundle"
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """`publish_ai_bundle.sh` 를 가짜 GitHub(`curl` 흉내)으로 — 올린 것은 `uploaded/` 에."""
    stage = tmp_path / "stage" / "ai"
    stage.mkdir(parents=True)
    (stage / "MANIFEST.txt").write_text(
        "임베딩 꾸러미\nbuilt  : 2026-11-13T23:49:29Z\n", encoding="utf-8"
    )
    (stage / "blob").write_bytes(bytes(range(256)) * 14)
    bundle = tmp_path / "release" / "ai-bundle-v0-test.tar"
    bundle.parent.mkdir()
    subprocess.run(["tar", "-C", str(stage.parent), "-cf", str(bundle), "ai"], check=True)
    bin_dir, uploaded, log = tmp_path / "bin", tmp_path / "uploaded", tmp_path / "calls.log"
    bin_dir.mkdir()
    uploaded.mkdir()
    _stub(
        bin_dir / "curl",
        'method=GET; file=""; url=""; data=""; prev=""\n'
        'for a in "$@"; do\n'
        '  case "$prev" in -X) method="$a";; -T) file="$a";; --data) data="$a";; esac\n'
        '  case "$a" in http*) url="$a";; esac; prev="$a"\n'
        "done\n"
        f'echo "$method $url" >> "{log}"\n'
        'case "$method $url" in\n'
        f'  "GET "*/releases/tags/*) echo "{"200" if tag_exists else "404"}" ;;\n'
        f'  "POST "*/releases) printf \'%s\' "$data" > "{tmp_path}/created.json";'
        " printf '{\"id\": 7}\\n201' ;;\n"
        f'  "POST "*/assets*) cp "$file" "{uploaded}/${{url##*name=}}";'
        ' printf \'{"size": %s}\\n201\' "$(wc -c < "$file")" ;;\n'
        '  "PATCH "*) printf \'{"html_url": "https://example.test/r"}\\n200\' ;;\n'
        "esac\n",
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", str(DEPLOY / "publish_ai_bundle.sh"), str(bundle)],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "GITHUB_TOKEN": "t",
            "PART_SIZE": "1K",
            **({"AI_REPO": ai_repo} if ai_repo else {}),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done, bundle, uploaded


@_no_bash
def test_AI_꾸러미는_조각과_지문으로_초안에_올린_뒤_게시한다(tmp_path: Path) -> None:
    """GitHub 첨부 상한(2GB)보다 큰 꾸러미 — 조각을 합치면 원본이고, 지문 목록이 조각마다 ·
    전체를 담고, 다 올린 뒤에야 게시한다(끊겨도 「최신」 이 반쪽을 가리키지 않게)."""
    import hashlib

    done, bundle, uploaded = _publish_ai_bundle(tmp_path)
    assert done.returncode == 0, done.stderr
    # 태그는 꾸러미를 만든 날(한국 시각) — 23:49Z 는 다음 날이다.
    assert "ai-2026-11-14" in done.stdout
    created = json.loads((tmp_path / "created.json").read_text(encoding="utf-8"))
    assert created["tag_name"] == "ai-2026-11-14" and created["draft"] is True
    parts = sorted(uploaded.glob("*.part-*"))
    size = bundle.stat().st_size  # tar 는 10KB 단위로 채운다
    assert len(parts) == -(-size // 1024) > 1
    assert all(one.stat().st_size <= 1024 for one in parts)
    assert b"".join(one.read_bytes() for one in parts) == bundle.read_bytes()
    sums: dict[str, str] = {}
    for line in (uploaded / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, file_name = line.split("  ", 1)
        sums[file_name] = digest
    for one in [*parts, bundle]:
        assert sums[one.name] == hashlib.sha256(one.read_bytes()).hexdigest(), one.name
    assert "built" in (uploaded / "MANIFEST.txt").read_text(encoding="utf-8")
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8").splitlines()
    assert calls[-1].startswith("PATCH ")  # 게시는 맨 끝
    assert not list(bundle.parent.glob("ai-publish.*"))  # 조각은 치운다


@_no_bash
def test_AI_꾸러미는_같은_태그가_있으면_올리지_않는다(tmp_path: Path) -> None:
    """저장소를 주지 않으면 이 저장소(origin) 이름에 `-ai-bundle` — 포크하면 그 포크의 것."""
    done, _, uploaded = _publish_ai_bundle(tmp_path, tag_exists=True, ai_repo=None)
    assert done.returncode != 0 and "이미 있습니다" in done.stderr
    assert not list(uploaded.iterdir())
    calls = (tmp_path / "calls.log").read_text(encoding="utf-8")
    assert "-ai-bundle/releases/tags/ai-2026-11-14" in calls


# --- update 의 안전장치 — 내리기 전에 보고, 내린 뒤 실패하면 되돌린다 --------------------


def _update_world(
    tmp_path: Path,
    *,
    installed: str,
    bundle: str,
    db_known: bool = True,
    allow_downgrade: bool = False,
    prev: str | None = None,
    tail: str = "update_preflight\necho PREFLIGHT_OK\n",
    pending: str = "pending=0 drops=0",
    extra_env: dict[str, str] | None = None,
    systemctl: str | None = None,
    curl: str | None = None,
    sleep: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """deploy.sh 의 update 조각을 가짜 apptainer · systemctl 로 돌린다(`systemctl` · `curl` ·
    `sleep` 을 주면 그 몸통으로). SIF 는 `version=` 한 줄을 든 글 파일이다 — 가짜 apptainer 가
    그 줄을 BUILD_INFO 로 읽고, `unknown_db` 가 든 이미지는 `alembic current` 에서 「Can't
    locate revision」 으로 실패한다. 새 이미지 안의 `release_notes.py pending` 은 `pending` 을
    그대로 답한다(이번 갱신의 마이그레이션)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    constants = [line for line in text.splitlines() if re.match(r"^UPDATE_[A-Z_]+=", line)]
    names = (
        "err",
        "info",
        "warn",
        "in_container",
        "installed_version",
        "is_downgrade",
        "update_preflight",
        "latest_backup",
        "update_migration_notice",
        "swap_sif",
        "update_rollback",
        "health_check",
        "update_timer_names",
        "update_pause_timers",
        "update_resume_timers",
        "update_wait_jobs",
        "update_on_exit",
        "update_arm_exit",
    )
    pieces = [_piece(text, name) for name in names]
    bin_dir, tools, install_dir, here = (
        tmp_path / n for n in ("bin", "tools", "inst", "here")
    )
    for one in (bin_dir, tools, install_dir, here):
        one.mkdir()
    for tool in (
        "sed",
        "grep",
        "tr",
        "chmod",
        "cat",
        "sort",
        "tail",
        "install",
        "mv",
        "rm",
        "seq",
        "find",
    ):
        found = shutil.which(tool)
        assert found, f"{tool} 이 없습니다"
        (tools / tool).symlink_to(found)
    log = tmp_path / "calls.log"
    (tmp_path / "pending.txt").write_text(pending + "\n", encoding="utf-8")
    _stub(
        bin_dir / "apptainer",
        f"""shift
while [ "$1" = "--bind" ]; do shift 2; done
sif="$1"; shift
echo "apptainer $(basename "$sif") $*" >> "{log}"
case "$*" in
  *BUILD_INFO*) sed -n 's|^version=||p' "$sif" ;;
  *alembic*) if grep -q unknown_db "$sif"; then
      echo "FAILED: Can't locate revision identified by '0099_future'" >&2; exit 255; fi
    echo "0098_datasource_run_error_kind (head)" ;;
  *release_notes*) cat "{tmp_path / "pending.txt"}" ;;
esac
""",
    )
    _stub(bin_dir / "systemctl", systemctl or f'echo "systemctl $*" >> "{log}"\n')
    _stub(bin_dir / "curl", curl or 'echo \'{"status":"ok"}\'\n')
    _stub(bin_dir / "sleep", sleep or "exit 0\n")
    (install_dir / "app.sif").write_text(f"version={installed}\n", encoding="utf-8")
    if prev is not None:
        (install_dir / "app.sif.prev").write_text(f"version={prev}\n", encoding="utf-8")
    (here / "app.sif").write_text(
        f"version={bundle}\n" + ("" if db_known else "unknown_db\n"), encoding="utf-8"
    )
    env = {
        "PATH": f"{bin_dir}:{tools}",
        "INSTALL_DIR": str(install_dir),
        "HERE": str(here),
        "VERSION": bundle,
        "OPERATOR": os.environ.get("USER") or "nobody",
        "APP_SLUG": "plmhub",
        "APP_PORT": "8040",
        "ENV_FILE": str(tmp_path / ".env"),
        "FILESTORE_HOST_DIR": str(tmp_path),
        "LOG_HOST_DIR": str(tmp_path),
        "BACKUP_HOST_DIR": "",
        "SERVICE_NAME": "plmhub",
        "WORKER_SERVICE_NAME": "plmhub-worker",
        **({"ALLOW_DOWNGRADE": "1"} if allow_downgrade else {}),
        **(extra_env or {}),
    }
    script = (
        'set -euo pipefail\nas_op() { "$@"; }\n'
        + "\n".join([*constants, *pieces])
        + "\n"
        + tail
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls, install_dir


def _version_of(path: Path) -> str:
    return path.read_text(encoding="utf-8").splitlines()[0].removeprefix("version=")


@_no_bash
@pytest.mark.parametrize(
    ("now", "bundle", "down"),
    [
        ("v0.4.75", "v0.4.74", True),
        ("v0.4.75", "v0.4.75", False),  # 다시 깐다
        ("v0.4.74", "v0.4.75", False),
        ("v0.4.9", "v0.4.10", False),  # 글자 차례가 아니라 판 차례
        ("", "v0.4.75", False),  # 모르면 막지 않는다
    ],
)
def test_판이_내려가나는_판_차례로_본다(now: str, bundle: str, down: bool) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    script = f'{_piece(text, "is_downgrade")}\nis_downgrade "{now}" "{bundle}"\n'
    done = subprocess.run([shutil.which("bash") or "bash", "-c", script], timeout=10)
    assert (done.returncode == 0) is down


@_no_bash
def test_옛_번들로_치면_서비스를_내리기_전에_멈춘다(tmp_path: Path) -> None:
    done, calls, inst = _update_world(tmp_path, installed="v0.4.75", bundle="v0.4.74")
    assert (
        done.returncode != 0
        and "판이 내려갑니다: 지금 v0.4.75 → 이 번들 v0.4.74" in done.stderr
    )
    assert not any(one.startswith("systemctl") for one in calls)  # 서비스는 그대로
    assert not (inst / "app.sif.new").exists()


@_no_bash
def test_ALLOW_DOWNGRADE_면_내리되_DB_를_모르면_멈춘다(tmp_path: Path) -> None:
    (tmp_path / "ok").mkdir()
    done, _, inst = _update_world(
        tmp_path / "ok", installed="v0.4.75", bundle="v0.4.74", allow_downgrade=True
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert _version_of(inst / "app.sif.new") == "v0.4.74"

    (tmp_path / "ahead").mkdir()
    done, calls, inst = _update_world(
        tmp_path / "ahead",
        installed="v0.4.75",
        bundle="v0.4.74",
        allow_downgrade=True,
        db_known=False,
    )
    assert done.returncode != 0 and "지금 DB 를 열 수 없습니다" in done.stderr
    assert "Can't locate revision" in done.stderr and "서비스는 그대로" in done.stderr
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.4.75"
    assert not any(one.startswith("systemctl") for one in calls)


@_no_bash
def test_내린_뒤에_실패하면_직전_판으로_되돌리고_다시_켠다(tmp_path: Path) -> None:
    tail = (
        "update_preflight\n"
        "UPDATE_DOWN=1\ntrap update_rollback EXIT\n"
        "swap_sif\n"
        "false  # 마이그레이션이 실패했다\n"
    )
    done, calls, inst = _update_world(
        tmp_path, installed="v0.4.74", bundle="v0.4.75", tail=tail
    )
    assert done.returncode != 0
    assert "직전 판(v0.4.74)으로 되돌리고 다시 켭니다" in done.stderr
    assert _version_of(inst / "app.sif") == "v0.4.74"
    assert not (inst / "app.sif.new").exists()
    assert "systemctl start plmhub" in calls and "systemctl start plmhub-worker" in calls


@_no_bash
def test_같은_판을_다시_깔면_직전_판_보관을_덮지_않는다(tmp_path: Path) -> None:
    tail = "update_preflight\nswap_sif\n"
    done, _, inst = _update_world(
        tmp_path, installed="v0.4.75", bundle="v0.4.75", prev="v0.4.74", tail=tail
    )
    assert done.returncode == 0, done.stderr
    assert _version_of(inst / "app.sif.prev") == "v0.4.74"  # 그 앞 판이 남는다
    assert _version_of(inst / "app.sif") == "v0.4.75" and not (inst / "app.sif.new").exists()


DROPPING = (
    "pending=2 drops=1\n"
    "  0099_drop_note — 메모 칸을 지운다\n"
    "    ⚠ 칸 지우기 parts.note\n"
    "  0100_add_rank — 순위 칸"
)


@_no_bash
def test_데이터를_지우는_마이그레이션이_있으면_내리기_전에_백업을_보이고_멈춘다(
    tmp_path: Path,
) -> None:
    """되돌려도 지운 값은 안 돌아온다 — 터미널이 아니면(여기) 묻지 못하므로 멈추고, 서비스는
    그대로 돈다. **지금 DB 부터** 센 것이다(새 이미지에 지금 리비전을 넘긴다)."""
    backups = tmp_path / "backup"
    (backups / "db").mkdir(parents=True)
    (backups / "db" / "db-20261108-030000.dump").write_text("", encoding="utf-8")
    (backups / "db" / "db-20261109-030000.dump").write_text("", encoding="utf-8")
    done, calls, inst = _update_world(
        tmp_path,
        installed="v0.4.76",
        bundle="v0.4.77",
        pending=DROPPING,
        extra_env={"BACKUP_HOST_DIR": str(backups)},
    )
    assert done.returncode != 0
    assert "DB 마이그레이션 2개(지금 0098_datasource_run_error_kind 부터)" in done.stdout
    assert "⚠ 칸 지우기 parts.note" in done.stdout
    assert "데이터를 지우는 마이그레이션이 1개" in done.stderr
    assert f"최근 백업: {backups}/db/db-20261109-030000.dump" in done.stderr
    assert "갱신을 멈췄습니다 — 서비스는 그대로" in done.stderr
    assert "CONFIRM_DROPS=1" in done.stderr
    assert not any(one.startswith("systemctl") for one in calls)
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.4.76"
    asked = "release_notes.py pending --from 0098_datasource_run_error_kind"
    assert any(asked in one for one in calls), calls


@_no_bash
def test_CONFIRM_DROPS_면_묻지_않고_가고_지우는_것이_없으면_세기만_한다(
    tmp_path: Path,
) -> None:
    (tmp_path / "confirm").mkdir()
    done, _, inst = _update_world(
        tmp_path / "confirm",
        installed="v0.4.76",
        bundle="v0.4.77",
        pending=DROPPING,
        extra_env={"CONFIRM_DROPS": "1"},
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert "최근 백업: 백업 폴더를 모릅니다" in done.stderr
    assert "묻지 않고 갑니다" in done.stderr
    assert (inst / "app.sif.new").exists()

    (tmp_path / "adds").mkdir()
    done, _, _ = _update_world(
        tmp_path / "adds",
        installed="v0.4.76",
        bundle="v0.4.77",
        pending="pending=1 drops=0\n  0099_add_rank — 순위 칸",
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert "DB 마이그레이션 1개" in done.stdout and "0099_add_rank — 순위 칸" in done.stdout
    assert "데이터를 지우는" not in done.stderr

    (tmp_path / "none").mkdir()
    done, _, _ = _update_world(tmp_path / "none", installed="v0.4.76", bundle="v0.4.77")
    assert done.returncode == 0 and "DB 마이그레이션: 없음" in done.stdout, done.stderr


def test_릴리스_본문은_번들의_판_기록이고_게시된_마지막_릴리스부터_센다() -> None:
    """판 기록(`CHANGES.md`)이 번들과 릴리스 본문에 같은 글로 간다. 출발점은 **게시된** 마지막
    릴리스다 — CI 가 떨어져 게시하지 못한 태그(v0.4.75)를 앞 판으로 세면 그 판의 변경이 빠진다.
    이력이 없으면(얕은 체크아웃) 「앞 릴리스를 몰라」 로 비므로 이력 전부를 받는다."""
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    jobs = re.split(r"\n  (?=[\w-]+:\s*\n)", release)
    build = next(job for job in jobs if "./deploy/build_bundle.sh" in job)
    assert "fetch-depth: 0" in build
    assert "gh release list" in build and "select(.isDraft | not)" in build
    assert "RELEASE_SINCE: ${{ steps.since.outputs.since }}" in build
    assert 'cat "$changes"' in build and " CHANGES.md " in build
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert 'release_notes.py notes --since "$since"' in builder
    assert '"$STAGE/CHANGES.md"' in builder


#: `cmd_update` 를 통째로 돌릴 때 비워 두는 단계 — 각자 따로 시험한다(root · SIF · 네트워크가
#: 든다).
_UPDATE_NOOPS = (
    "ensure_dirs",
    "sync_env_identity",
    "sync_env_portal",
    "sync_env_graphdb",
    "sync_env_rdfstore",
    "ensure_rdfstore_dir",
    "require_vector",
    "update_check_secrets",
    "grant_temp_limit",
    "render_service_unit",
    "setup_worker",
    "setup_mcp",
    "setup_sync_timer",
    "setup_metrics_timer",
    "setup_backup_timer",
    "setup_graphdb",
    "setup_rdfstore",
    "setup_embedding",
    "setup_rerank",
    "setup_lb",
)


def _full_update(
    tmp_path: Path,
    *,
    ready: str = "200",
    pending: str = "pending=1 drops=0\n  0108_add_note — 메모 칸",
    timers: tuple[str, ...] = (),
    busy: dict[str, int] | None = None,
    extra_env: dict[str, str] | None = None,
    kill_on: tuple[str, ...] = (),
    failing: tuple[str, ...] = (),
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """`cmd_update` 를 **통째로** 가짜 systemctl · curl · apptainer 로 돌린다.

    - `kill_on` — 그 명령이 처음 불릴 때 update 에 SIGTERM 을 보낸다(`sleep` · `stop-<유닛>`).
      Ctrl-C · ssh 끊김 · `systemctl stop` 이 update 를 끊는 자리를 흉내 낸다.
    - `failing` — 실패하는 단계(`_UPDATE_NOOPS` 가운데 — 예: `setup_worker`).

    - `ready` — 준비됨(/api/health/ready)이 답할 상태 코드(503 · 기동하다 죽는 판을 흉내).
    - `timers` — 켜져 있는 타이머의 이름 꼬리(`backup` → `plmhub-backup.timer`). 가짜
      systemctl 이 멈추고 켜는 것을 파일로 든다.
    - `busy` — 지금 도는 oneshot 서비스(꼬리 → 「activating」 으로 답할 횟수, -1 이면 끝없이).
    """
    state = tmp_path / "state"
    state.mkdir()
    for one in timers:
        (state / f"timer-plmhub-{one}").write_text("", encoding="utf-8")
        (state / f"enabled-plmhub-{one}").write_text("", encoding="utf-8")
    for one, times in (busy or {}).items():
        (state / f"busy-plmhub-{one}").write_text(str(times), encoding="utf-8")
    (state / "ready").write_text(ready, encoding="utf-8")
    for one in kill_on:
        (state / f"kill-on-{one}").write_text("", encoding="utf-8")
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    noops = "\n".join(
        f"{name}() {{ {'return 1' if name in failing else ':'}; }}" for name in _UPDATE_NOOPS
    )
    tail = (
        f"{_piece(text, 'derive_unit_names')}\nderive_unit_names\n"
        f"{noops}\n"
        'run_migrations() { echo "MIGRATE" >> "$CALLS"; }\n'
        f"{_piece(text, 'cmd_update')}\ncmd_update\n"
    )
    (tmp_path / ".env").write_text("APP_SLUG=plmhub\n", encoding="utf-8")
    done, calls, inst = _update_world(
        tmp_path,
        installed="v0.4.108",
        bundle="v0.4.109",
        tail=tail,
        pending=pending,
        extra_env={
            "APP_NAME": "PLM 허브",
            "CALLS": str(tmp_path / "calls.log"),
            "STATE": str(state),
            **(extra_env or {}),
        },
        systemctl=_STATEFUL_SYSTEMCTL,
        curl=_READY_CURL,
        sleep=_KILLING_SLEEP,
    )
    return done, calls, inst


_STATEFUL_SYSTEMCTL = r"""echo "systemctl $*" >> "$CALLS"
unit="${2:-}"; base="${unit%.*}"
timer="$STATE/timer-$base"; busy="$STATE/busy-$base"
case "$1" in
  is-active)
    case "$unit" in
      *.timer)
        if [ -f "$timer" ]; then echo active; else echo inactive; exit 3; fi ;;
      *.service)
        if [ -f "$busy" ]; then
          n=$(cat "$busy")
          if [ "$n" = "0" ]; then rm -f "$busy"; echo inactive; exit 3; fi
          [ "$n" -gt 0 ] && echo $((n - 1)) > "$busy"
          echo activating; exit 0
        fi
        echo inactive; exit 3 ;;
    esac ;;
  is-enabled)
    if [ -f "$STATE/enabled-$base" ]; then echo enabled; else echo disabled; exit 1; fi ;;
  stop) case "$unit" in *.timer) rm -f "$timer" ;; esac ;;
  start) case "$unit" in *.timer) : > "$timer" ;; esac ;;
esac
if [ -f "$STATE/kill-on-$1-$unit" ]; then
  rm -f "$STATE/kill-on-$1-$unit"; kill -TERM "$PPID"
fi
exit 0
"""

#: 가짜 sleep — `kill-on-sleep` 이 있으면 처음 한 번 update 에 SIGTERM 을 보낸다(기다리는 중에
#: 끊김).
_KILLING_SLEEP = r"""if [ -f "$STATE/kill-on-sleep" ]; then
  rm -f "$STATE/kill-on-sleep"; kill -TERM "$PPID"
fi
exit 0
"""

_READY_CURL = r"""code="$(cat "$STATE/ready")"
printf '{"status":"x"}\n%s' "$code"
"""


@_no_bash
def test_update_는_준비되지_않은_새_판을_되돌리고_실패로_끝난다(tmp_path: Path) -> None:
    """예전에는 켜자마자 덫을 풀고 `health_check || true` 라 — 503 · 기동하다 죽는 판도 「[OK]
    갱신 완료」 를 찍고 그대로 남았다."""
    done, calls, inst = _full_update(tmp_path, ready="503")
    assert done.returncode != 0
    assert "[OK] 갱신 완료" not in done.stdout
    assert "새 판(v0.4.109)이 준비되지 않았습니다" in done.stderr
    assert "직전 판(v0.4.108)으로 되돌리고 다시 켭니다" in done.stderr
    assert "마이그레이션은 적용된 채입니다" in done.stderr  # 이미 적용한 뒤에 되돌렸다
    assert _version_of(inst / "app.sif") == "v0.4.108"
    # 새 판을 내리고 옛 판을 다시 켠다(켜 있는 유닛의 start 는 아무것도 안 한다).
    restarted = calls[calls.index("MIGRATE") :]
    down = restarted.index("systemctl stop plmhub")
    assert "systemctl start plmhub" in restarted[down:]


@_no_bash
def test_update_는_준비됨을_본_뒤에야_끝났다고_말한다(tmp_path: Path) -> None:
    done, calls, inst = _full_update(tmp_path, ready="200")
    assert done.returncode == 0, done.stderr
    assert "[OK] 갱신 완료" in done.stdout
    assert _version_of(inst / "app.sif") == "v0.4.109"
    assert "준비됨(/api/health/ready)을 기다립니다" in done.stdout
    assert "되돌리고" not in done.stderr and "MIGRATE" in calls


@_no_bash
def test_update_는_타이머를_멈추고_도는_백업이_끝나기를_기다린_뒤_내린다(
    tmp_path: Path,
) -> None:
    """03:00 백업의 pg_dump 가 표마다 AccessShareLock 을 쥔 채 돌면 마이그레이션의 ALTER TABLE
    이 그 뒤에서 서비스를 내린 채 기다렸다. 타이머를 멈추고(새로 안 돌게), 도는 것은 끝나기를
    기다린 뒤 내리고, 다 켠 뒤 멈췄던 타이머를 되살린다."""
    done, calls, _ = _full_update(tmp_path, timers=("backup", "sync"), busy={"backup": 2})
    assert done.returncode == 0, done.stderr
    stop_backup = calls.index("systemctl stop plmhub-backup.timer")
    stop_sync = calls.index("systemctl stop plmhub-sync.timer")
    down = calls.index("systemctl stop plmhub")
    assert stop_backup < down and stop_sync < down
    # 백업이 끝날 때까지 물었다 — 「activating」 두 번 뒤 「inactive」.
    asked = [
        i for i, one in enumerate(calls) if one == "systemctl is-active plmhub-backup.service"
    ]
    assert len(asked) >= 3 and asked[-1] < down
    assert calls.index("MIGRATE") > down
    assert calls.index("systemctl start plmhub-backup.timer") > calls.index("MIGRATE")
    assert calls.index("systemctl start plmhub-sync.timer") > calls.index("MIGRATE")
    # 켜 있지 않던 타이머는 건드리지 않는다.
    assert "systemctl start plmhub-metrics.timer" not in calls


@_no_bash
def test_update_는_도는_일이_안_끝나면_내리기_전에_멈추고_타이머를_되살린다(
    tmp_path: Path,
) -> None:
    done, calls, inst = _full_update(
        tmp_path,
        timers=("graphcopy",),
        busy={"graphcopy": -1},
        extra_env={"UPDATE_WAIT_SECONDS": "10"},
    )
    assert done.returncode != 0
    assert "지금 plmhub-graphcopy 이(가) 돌고 있습니다" in done.stderr
    assert "서비스는 그대로 돌고 있습니다" in done.stderr
    assert "systemctl stop plmhub" not in calls and "MIGRATE" not in calls
    assert "systemctl start plmhub-graphcopy.timer" in calls  # 멈췄던 타이머를 되살렸다
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.4.108"


@_no_bash
def test_update_는_마이그레이션이_없으면_도는_일을_기다리지_않는다(tmp_path: Path) -> None:
    """잠그는 문장이 없으면 백업이 돌아도 겹치지 않는다 — 몇십 분짜리 사본 싣기를 기다리지
    않는다."""
    done, calls, _ = _full_update(
        tmp_path, pending="pending=0 drops=0", timers=("graphcopy",), busy={"graphcopy": -1}
    )
    assert done.returncode == 0, done.stderr
    assert "systemctl is-active plmhub-graphcopy.service" not in calls
    assert "systemctl stop plmhub-graphcopy.timer" in calls
    assert "systemctl start plmhub-graphcopy.timer" in calls


def test_update_는_내리기_전에_보고_내린_뒤에만_되돌리기를_건다() -> None:
    """덫(`update_on_exit`)은 타이머를 멈추기 **전에** 걸고 끝까지 둔다 — 되돌리기는
    `UPDATE_DOWN` 이 정한다(내리기 직전에 세우고 준비됨을 보면 내린다)."""
    body = _piece((DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "cmd_update")
    arm = body.index("update_arm_exit")
    down = body.index("UPDATE_DOWN=1")
    stop = body.index('systemctl stop "$SERVICE_NAME"')
    assert (
        body.index("update_preflight") < arm < body.index("update_pause_timers") < down < stop
    )
    assert stop < body.index("swap_sif")
    gate = body.index('health_check "${UPDATE_READY_SECONDS:-120}"')
    assert body.index('systemctl start "$SERVICE_NAME"') < gate < body.index("UPDATE_DOWN=0")
    assert "trap - EXIT" not in body  # 뒤의 setup_* 가 실패해도 타이머는 되살린다
    assert "place_sif" not in body  # 새 SIF 는 내리기 전에 옆에 놓는다


@_no_bash
def test_update_가_기다리는_중에_끊겨도_타이머를_되살린다(tmp_path: Path) -> None:
    """도는 백업을 기다리는 동안(최대 300초) Ctrl-C · SIGTERM · ssh 끊김 — 예전에는 덫을 걸기
    전이라 타이머가 멈춘 채(켜 둠은 그대로) 남아, 밤 백업이 다음 update · 재부팅까지 안
    돌았다(2026-11-28 검토). 서비스는 내리지 않았으므로 되돌리지 않는다."""
    done, calls, inst = _full_update(
        tmp_path, timers=("backup", "sync"), busy={"backup": -1}, kill_on=("sleep",)
    )
    assert done.returncode == 143, done.stderr
    assert "systemctl stop plmhub" not in calls and "MIGRATE" not in calls
    assert "systemctl start plmhub-backup.timer" in calls
    assert "systemctl start plmhub-sync.timer" in calls
    assert _version_of(inst / "app.sif") == "v0.4.108"


@_no_bash
def test_update_가_워커를_멈추는_중에_끊기면_되돌리고_타이머를_되살린다(
    tmp_path: Path,
) -> None:
    """앱을 내리고 워커가 하던 작업을 끝내기를 기다리는 동안(최대 2분) 끊긴 자리 — 예전에는
    되돌리기를 그 뒤에 세워 앱이 내려간 채 남았다."""
    done, calls, inst = _full_update(
        tmp_path, timers=("metrics",), kill_on=("stop-plmhub-worker",)
    )
    assert done.returncode == 143, done.stderr
    assert "MIGRATE" not in calls
    after = calls[calls.index("systemctl stop plmhub-worker") :]
    assert "systemctl start plmhub" in after and "systemctl start plmhub-worker" in after
    assert "systemctl start plmhub-metrics.timer" in after
    assert _version_of(inst / "app.sif") == "v0.4.108"  # 바꾸기 전이었다 — 그대로


@_no_bash
def test_update_가_다시_켠_뒤의_단계에서_실패해도_타이머를_되살린다(tmp_path: Path) -> None:
    """준비됨을 본 뒤(되돌리기는 끝)의 실패 — 예전에는 덫을 풀어 `update_resume_timers` 를
    건너뛰었다. 새 판은 그대로 두고 0 이 아닌 값으로 끝난다."""
    done, calls, inst = _full_update(
        tmp_path, timers=("graphcopy",), failing=("setup_worker",)
    )
    assert done.returncode != 0
    assert "[OK] 갱신 완료" not in done.stdout and "되돌리고" not in done.stderr
    assert calls.index("systemctl start plmhub-graphcopy.timer") > calls.index("MIGRATE")
    assert _version_of(inst / "app.sif") == "v0.4.109"


# --- GPU 판 번들(ADR 0067) -----------------------------------------------------------------
#
# 같은 앱의 두 판 — GPU 판은 밤 그래프 계산의 GPU 엔진을 더 담고, 워커가 `--nv` 로 떠야 그
# GPU 를 쓴다. 드라이버가 없는 서버에서는 `--nv` 를 빼고 말한다(계산은 CPU 로).


def _render_worker(
    tmp_path: Path, *, variant: str, driver: bool
) -> subprocess.CompletedProcess[str]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in ("warn", "installed_variant", "worker_nv", "render_unit_paths")
    ]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if driver:
        _stub(bin_dir / "nvidia-smi", "exit 0\n")
    install = tmp_path / "install"
    install.mkdir()
    (install / "app.sif").write_text("", encoding="utf-8")
    script = (
        "set -euo pipefail\n"
        f'INSTALL_DIR="{install}"\nOPERATOR=op\nAPP_NAME=x\nAPP_SLUG=x\nENV_FILE=/e\n'
        "FILESTORE_HOST_DIR=/f\nLOG_HOST_DIR=/l\nBACKUP_HOST_DIR=\n"
        f"as_op() {{ echo {variant}; }}\n" + "\n".join(pieces) + "\n"
        f'render_unit_paths "{DEPLOY / "worker.service.template"}"\n'
    )
    return subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )


@_no_bash
def test_GPU_판이고_드라이버가_있으면_워커가_nv_로_뜬다(tmp_path: Path) -> None:
    done = _render_worker(tmp_path, variant="gpu", driver=True)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    start = next(at for at, one in enumerate(lines) if one.startswith("ExecStart="))
    assert lines[start + 1] == "    --nv \\"
    assert "@@" not in done.stdout


@_no_bash
@pytest.mark.parametrize(("variant", "driver"), [("cpu", True), ("gpu", False)])
def test_CPU_판이거나_드라이버가_없으면_nv_줄을_뺀다(
    tmp_path: Path, variant: str, driver: bool
) -> None:
    done = _render_worker(tmp_path, variant=variant, driver=driver)
    assert done.returncode == 0, done.stderr
    body = [one for one in done.stdout.splitlines() if not one.startswith("#")]
    assert not any("--nv" in one for one in body) and "@@" not in done.stdout
    # 명령이 끊기지 않았다 — ExecStart 다음 줄이 곧 --bind 다.
    lines = done.stdout.splitlines()
    start = next(at for at, one in enumerate(lines) if one.startswith("ExecStart="))
    assert lines[start + 1].strip().startswith("--bind")
    if variant == "gpu":
        assert "NVIDIA 드라이버" in done.stderr


def test_GPU_판은_이미지가_GPU_의존을_더_깔고_번들_이름에_gpu_가_붙는다() -> None:
    definition = (DEPLOY / "apptainer.def").read_text(encoding="utf-8")
    assert "grep -qx 'variant=gpu' /opt/app/BUILD_INFO.txt" in definition
    assert "requirements-gpu.txt" in definition
    bundle = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert 'RELEASE_NAME="${RELEASE_NAME}-gpu"' in bundle
    assert bundle.count("variant=$VARIANT") == 2  # 이미지 안 · 번들 옆 BUILD_INFO
    gpu = (REPO / "backend" / "requirements-gpu.txt").read_text(encoding="utf-8")
    assert "pylibcugraph-cu12==" in gpu and "cupy-cuda12x==" in gpu
    # cuGraph 전체(cudf · dask)는 안 담는다 — 7GB 를 넘는다.
    pins = [one.split("==")[0].lower() for one in gpu.splitlines() if "==" in one]
    assert not any(one.startswith(("cudf", "dask", "cugraph-")) for one in pins), pins


# --- 그래프 사본(4단계 — 설치마다 Neo4j) ----------------------------------------------------
#
# 설치마다 Neo4j 무료판 하나(127.0.0.1 · 앱 포트 +3). 설정은 이미지의 기본(JVM 옵션) 위에 덮고,
# 밤마다 쉬고 있는 쪽 폴더에 통째로 실어 바꿔 끼운다(`graphcopy.sh`).

_STOCK_NEO4J_CONF = """\
# 기본 설정(이미지의 /opt/neo4j/conf/neo4j.conf 모양)
server.directories.import=import
server.bolt.enabled=true
server.http.enabled=true
server.https.enabled=false
server.jvm.additional=-XX:+UseG1GC
server.jvm.additional=--add-opens=java.base/java.nio=ALL-UNNAMED
"""


@_no_bash
def test_그래프_사본_설정은_이미지의_기본_위에_덮고_같은_키는_한_번만(tmp_path: Path) -> None:
    """같은 키를 두 번 적으면 Neo4j 가 거절한다 — 기본에서 빼고 덮는다. JVM 옵션은 기본에만
    있다(빠뜨리면 `neo4j-admin import` 가 `--add-opens` 없이 죽는다 — 실측)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    stock = tmp_path / "stock.conf"
    stock.write_text(_STOCK_NEO4J_CONF, encoding="utf-8")
    home = tmp_path / "graphdb"
    allowlist = re.search(r'^GRAPHDB_ALLOWLIST="([^"]+)"$', text, re.M)
    assert allowlist
    script = (
        "set -euo pipefail\n"
        f'GRAPHDB_HOST_DIR="{home}"\nINSTALL_DIR=/i\nOPERATOR="$(id -un)"\n'
        "GRAPHDB_PORT=7713\nGRAPHDB_HEAP=3g\nGRAPHDB_PAGECACHE=5g\n"
        f'GRAPHDB_ALLOWLIST="{allowlist.group(1)}"\n'
        'as_op() { if [[ "$1" == /usr/bin/apptainer ]]; then cat "$STOCK"; else "$@"; fi; }\n'
        f'STOCK="{stock}"\n' + _piece(text, "graphdb_conf") + "\ngraphdb_conf\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    conf = (home / "conf" / "neo4j.conf").read_text(encoding="utf-8")
    keys = [
        one.split("=", 1)[0]
        for one in conf.splitlines()
        if "=" in one and not one.startswith("#")
    ]
    repeated = {key for key in keys if keys.count(key) > 1 and key != "server.jvm.additional"}
    assert not repeated, repeated
    assert keys.count("server.jvm.additional") == 2
    for line in (
        "server.http.enabled=false",
        "server.bolt.listen_address=127.0.0.1:7713",
        "server.directories.data=/data/graphdb/active",
        "server.memory.heap.max_size=3g",
        "server.memory.pagecache.size=5g",
        "dbms.security.auth_enabled=true",
        "dbms.security.allow_csv_import_from_file_urls=false",
        # 바깥 주소(사내망 · 루프백 · 메타데이터)도 사본 쪽에서 끊는다 — 앱의 금지어
        # 검사가 주석 하나로 우회됐다(2026-12-19 점검). 공개 설정 이름
        # (`dbms.cypher.ip_blocklist`)은 없다 — 모르는 키면 Neo4j 가 아예 안 뜬다
        # (`server.config.strict_validation.enabled`).
        "internal.dbms.cypher_ip_blocklist=0.0.0.0/0,::/0",
        "dbms.usage_report.enabled=false",
    ):
        assert line in conf.splitlines(), line
    allowed = next(
        one
        for one in conf.splitlines()
        if one.startswith("dbms.security.procedures.allowlist=")
    )
    # 파일 · 바깥 주소를 읽는 것 · 다른 질의를 부르는 것은 아예 안 뜬다.
    for banned in ("apoc.load", "apoc.cypher", "apoc.export", "apoc.periodic", "apoc.*"):
        assert banned not in allowed


def test_그래프_사본의_internal_설정은_판을_올릴_때_다시_본다() -> None:
    """바깥 주소 차단(`internal.dbms.cypher_ip_blocklist`)은 공개 이름이 없는 internal
    설정이다 — 판이 바뀌어 키가 사라지면 Neo4j 가 아예 안 뜬다
    (`server.config.strict_validation.enabled`). 판을 올리면 새 판의
    `GraphDatabaseInternalSettings` 에 이 키가 아직 있는지 확인하고 아래 판을 고친다
    (2026-12-19 점검). 그래프 질의도 판에 기댄다 — 사본에 보내는 질의마다 `CYPHER 5` 를
    붙이고(`app.modules.graph.cypher._LANGUAGE`, Neo4j 5.26 부터 받는다) 앱 검사는 Cypher 5
    의 어휘(글 · 주석 · 이름의 경계)로 읽는다. 새 판에 Cypher 5 가 없으면 그래프 질의가 모두
    실패한다."""
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert "internal.dbms.cypher_ip_blocklist=0.0.0.0/0,::/0" in deploy
    definition = (DEPLOY / "apptainer.def").read_text(encoding="utf-8")
    assert re.search(r"^\s+NEO4J_VERSION=2026\.10\.1$", definition, re.M), (
        "Neo4j 판이 바뀌었다 — internal.dbms.cypher_ip_blocklist 가 새 판에 있는지, 그래프 "
        "질의가 붙이는 `CYPHER 5`(app.modules.graph.cypher._LANGUAGE)를 새 판이 받는지 "
        "확인하고 이 시험의 판을 고친다"
    )


@_no_bash
def test_그래프_사본_유닛은_그_설치의_폴더와_포트로(tmp_path: Path) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    script = (
        "set -euo pipefail\n"
        "INSTALL_DIR=/home/op/apps/plm\nOPERATOR=op\nAPP_NAME=x\nAPP_SLUG=plm\nENV_FILE=/e/.env\n"
        "FILESTORE_HOST_DIR=/f\nLOG_HOST_DIR=/l\nBACKUP_HOST_DIR=\n"
        "GRAPHDB_HOST_DIR=/home/op/apps/plm/graphdb\nGRAPHDB_PORT=7713\n"
        "worker_nv() { :; }\n"
        + _piece(text, "render_unit_paths")
        + f'\nrender_unit_paths "{DEPLOY / "graphdb.service.template"}"\necho ====\n'
        f'render_unit_paths "{DEPLOY / "graphcopy.service.template"}"\n'
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    graphdb, graphcopy = done.stdout.split("====\n")
    assert "@@" not in done.stdout
    assert "--bind /home/op/apps/plm/graphdb:/data/graphdb" in graphdb
    assert "--env NEO4J_CONF=/data/graphdb/conf" in graphdb and "User=op" in graphdb
    assert "/opt/neo4j/bin/neo4j console" in graphdb
    # 다시 싣기는 root(그래프 사본 서비스를 껐다 켠다) — 내보내기 · 싣기는 스크립트가 운영
    # 계정으로.
    assert "\nUser=" not in graphcopy and "Type=oneshot" in graphcopy
    assert "Environment=GC_PORT=7713" in graphcopy
    assert "Environment=GC_SERVICE=plm-graphdb" in graphcopy
    assert "/home/op/apps/plm/nightly-slot.sh" in graphcopy
    assert "/bin/bash /home/op/apps/plm/graphcopy.sh" in graphcopy


def _graphcopy(
    tmp_path: Path, *, listen: bool
) -> tuple[subprocess.CompletedProcess[str], Path, str]:
    """`graphcopy.sh` 를 가짜 apptainer · runuser · systemctl 로 — 폴더를 바꿔 끼우는 차례만
    본다. 같은 `tmp_path` 로 다시 부르면 같은 사본 폴더 위에서 돈다. `listen` 이면 새 판이 뜬
    것처럼 그 포트를 연다. (결과, 사본 폴더, 이번에 부른 것들)."""
    home = tmp_path / "graphdb"
    (home / "conf").mkdir(parents=True, exist_ok=True)
    (home / "conf" / "neo4j.conf").write_text(
        "server.directories.data=/data/graphdb/active\n", encoding="utf-8"
    )
    env_file = tmp_path / ".env"
    env_file.write_text("GRAPHDB_PASSWORD=pw-1\n", encoding="utf-8")
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    _stub(bin_dir / "runuser", 'shift 3\nexec "$@"\n')
    _stub(bin_dir / "systemctl", f'echo "systemctl $*" >> "{log}"\n')
    args = "--nodes=Obj:p=/data/graphdb/import/n.h.csv,/data/graphdb/import/n.csv"
    _stub(
        bin_dir / "fake-apptainer",
        f'NEXT_CONF="{home}/conf-next/neo4j.conf"\n'
        f'echo "apptainer $*" >> "{log}"\n'
        'case "$*" in\n'
        f'  *"copycli export"*) echo "{args}" > "{home}/import/import.args" ;;\n'
        '  *"database import full"*)\n'
        '    slot=$(sed -n "s|^server.directories.data=/data/graphdb/||p" "$NEXT_CONF")\n'
        f'    touch "{home}/$slot/imported" ;;\n'
        "esac\n",
    )
    port = 47000 + os.getpid() % 2000
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "APPTAINER": str(bin_dir / "fake-apptainer"),
        "GC_USER": subprocess.run(
            ["id", "-un"], capture_output=True, text=True
        ).stdout.strip(),
        "GC_SIF": "/i/app.sif",
        "GC_ENV_FILE": str(env_file),
        "GC_DIR": str(home),
        "GC_SERVICE": "plm-graphdb",
        "GC_PORT": str(port),
        "GC_WAIT_ROUNDS": "2",
    }
    server = None
    if listen:
        import socket

        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen(8)
    try:
        done = subprocess.run(
            [shutil.which("bash") or "bash", str(DEPLOY / "graphcopy.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    finally:
        if server is not None:
            server.close()
    return done, home, log.read_text(encoding="utf-8")


@_no_bash
def test_밤의_다시_싣기는_쉬는_쪽에_싣고_바꿔_끼운다(tmp_path: Path) -> None:
    """처음엔 slot-a, 다음엔 slot-b — 싣는 동안 앞 판이 답한다. 끝나면 내보낸 CSV 를 지운다."""
    first, home, calls = _graphcopy(tmp_path, listen=True)
    assert first.returncode == 0, first.stdout + first.stderr
    assert os.readlink(home / "active") == "slot-a"
    assert (home / "slot-a" / "imported").exists() and not (home / "import").exists()
    assert "systemctl restart plm-graphdb" in calls
    assert "set-initial-password pw-1" in calls and "copycli indexes" in calls
    second, home, _calls = _graphcopy(tmp_path, listen=True)
    assert second.returncode == 0, second.stdout + second.stderr
    assert os.readlink(home / "active") == "slot-b"
    assert (home / "slot-b" / "imported").exists()


@_no_bash
def test_새_판이_안_뜨면_앞_판으로_되돌린다(tmp_path: Path) -> None:
    first, home, _calls = _graphcopy(tmp_path, listen=True)
    assert first.returncode == 0
    failed, home, calls = _graphcopy(tmp_path, listen=False)
    assert failed.returncode != 0
    assert "앞 판(slot-a)으로 되돌립니다" in failed.stdout
    assert os.readlink(home / "active") == "slot-a"
    assert calls.count("systemctl restart plm-graphdb") == 2


@_no_bash
def test_비밀번호가_없으면_싣기_전에_멈춘다(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("", encoding="utf-8")
    # 사본 폴더 · 가짜 명령을 먼저 갖춘다(`_graphcopy` 는 .env 를 다시 쓴다) — 비운 판으로
    # 한 번 더.
    _graphcopy(tmp_path, listen=True)
    (tmp_path / ".env").write_text("GRAPHDB_URL=bolt://x\n", encoding="utf-8")
    env_file = tmp_path / ".env"
    done = subprocess.run(
        [shutil.which("bash") or "bash", str(DEPLOY / "graphcopy.sh")],
        env={
            "PATH": "/usr/bin:/bin",
            "GC_USER": "op",
            "GC_SIF": "/i/app.sif",
            "GC_ENV_FILE": str(env_file),
            "GC_DIR": str(tmp_path / "graphdb"),
            "GC_SERVICE": "plm-graphdb",
            "GC_PORT": "1",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode != 0 and "GRAPHDB_PASSWORD" in done.stdout


def test_그래프_사본이_번들과_이미지에_든다() -> None:
    """번들은 유닛 둘 · 타이머 · 스크립트를, 이미지는 판과 지문을 박은 Neo4j 무료판 + 같은
    압축본의 APOC Core 를 담는다. 포트는 앱 +3 이고 다른 설치와 겹치면 멈춘다."""
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    for name in (
        "graphdb.service.template",
        "graphcopy.service.template",
        "graphcopy.timer.template",
        "graphcopy.sh",
    ):
        assert f"cp deploy/{name}" in builder, name
    definition = (DEPLOY / "apptainer.def").read_text(encoding="utf-8")
    assert re.search(r"^\s+NEO4J_VERSION=\d{4}\.\d+\.\d+$", definition, re.M)
    assert re.search(r"^\s+NEO4J_SHA256=[0-9a-f]{64}$", definition, re.M)
    assert (
        "sha256sum -c -" in definition
        and "neo4j-community-${NEO4J_VERSION}-unix.tar.gz" in definition
    )
    assert "cp /opt/neo4j/labs/apoc-*-core.jar /opt/neo4j/plugins/" in definition
    assert "openjdk-21-jre-headless" in definition and "/data/graphdb" in definition
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert 'GRAPHDB_PORT="${GRAPHDB_PORT:-$((APP_PORT + 3))}"' in deploy
    assert '"$GRAPHDB_PORT:그래프 사본"' in _piece(deploy, "check_port_clash")
    names = _piece(deploy, "derive_unit_names")
    assert '"${APP_SLUG}-graphdb"' in names and '"${APP_SLUG}-graphcopy"' in names
    remove = _piece(deploy, "cmd_remove")
    assert (
        "$GRAPHDB_SERVICE_NAME.service" in remove and "$GRAPHCOPY_SERVICE_NAME.timer" in remove
    )
    # 앱이 뜨기 전에 .env 에 길을 적는다 — 앱은 기동 때 설정을 읽는다.
    for command in ("cmd_install", "cmd_update"):
        body = _piece(deploy, command)
        assert body.index("sync_env_graphdb") < body.index(
            'systemctl start "$SERVICE_NAME"'
            if command == "cmd_update"
            else 'systemctl restart "$SERVICE_NAME"'
        )
        assert "setup_graphdb ||" in body


# --- SPARQL 사본(ADR 0070 — Oxigraph) -------------------------------------------------------


def _render_with_rdf(template: str, *, enabled: str) -> subprocess.CompletedProcess[str]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    script = (
        "set -euo pipefail\n"
        "INSTALL_DIR=/home/op/apps/plm\nOPERATOR=op\nAPP_NAME=x\nAPP_SLUG=plm\nENV_FILE=/e/.env\n"
        "FILESTORE_HOST_DIR=/f\nLOG_HOST_DIR=/l\nBACKUP_HOST_DIR=\n"
        f"RDFSTORE_ENABLED={enabled}\nRDFSTORE_HOST_DIR=/home/op/apps/plm/rdfstore\n"
        "worker_nv() { :; }\n"
        + _piece(text, "render_unit_paths")
        + f'\nrender_unit_paths "{DEPLOY / template}"\n'
    )
    return subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )


@_no_bash
@pytest.mark.parametrize("enabled", ["1", "0"])
def test_웹은_SPARQL_사본을_읽기_전용으로_걸고_끄면_뺀다(enabled: str) -> None:
    """웹은 질의마다 `active` 를 다시 읽는다 — 사본 폴더를 읽기 전용으로 건다(밤의 싣기만
    쓴다)."""
    done = _render_with_rdf("app.service.template", enabled=enabled)
    assert done.returncode == 0, done.stderr
    assert "@@" not in done.stdout
    bound = "--bind /home/op/apps/plm/rdfstore:/data/rdfstore:ro \\" in done.stdout
    assert bound is (enabled == "1")
    # 명령이 끊기지 않았다 — 마지막 bind 다음 줄이 곧 SIF 다.
    lines = [one.strip() for one in done.stdout.splitlines()]
    assert lines[lines.index("/home/op/apps/plm/app.sif") - 1].endswith("\\")


@_no_bash
def test_SPARQL_사본_싣기는_운영_계정으로_돈다() -> None:
    """서비스를 다시 띄울 것이 없다 — root 가 아니라 운영 계정으로, 사본 폴더를 쓰기로 건다."""
    done = _render_with_rdf("rdfcopy.service.template", enabled="1")
    assert done.returncode == 0, done.stderr
    assert "User=op" in done.stdout and "Type=oneshot" in done.stdout
    assert "--bind /home/op/apps/plm/rdfstore:/data/rdfstore \\" in done.stdout
    assert "app.modules.rdf.copycli load /data/rdfstore" in done.stdout
    assert "@@" not in done.stdout


def test_SPARQL_사본이_번들과_배포에_든다() -> None:
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    for name in ("rdfcopy.service.template", "rdfcopy.timer.template"):
        assert f"cp deploy/{name}" in builder, name
    assert "/data/rdfstore" in (DEPLOY / "apptainer.def").read_text(encoding="utf-8")
    deploy = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert '"${APP_SLUG}-rdfcopy"' in _piece(deploy, "derive_unit_names")
    remove = _piece(deploy, "cmd_remove")
    assert (
        "$RDFCOPY_SERVICE_NAME.timer" in remove and "$RDFCOPY_SERVICE_NAME.service" in remove
    )
    for command in ("cmd_install", "cmd_update"):
        body = _piece(deploy, command)
        # 웹 유닛을 렌더하기 전에 폴더 · .env — bind 가 서고 앱이 사본을 안다.
        assert body.index("ensure_rdfstore_dir") < body.index("render_service_unit")
        assert body.index("sync_env_rdfstore") < body.index("render_service_unit")
        assert "setup_rdfstore ||" in body


# --- 밤 작업 자리표(한 서버의 설치 모두) ------------------------------------------


def _slot_run(
    tmp_path: Path, name: str, seconds: float, *, wait: int = 60
) -> subprocess.Popen[str]:
    log = tmp_path / "order.log"
    started = f'echo "{name} 시작 $(date +%s.%N)" >> {log}'
    command = f'{started}; sleep {seconds}; echo "{name} 끝" >> {log}'
    return subprocess.Popen(
        [
            shutil.which("bash") or "bash",
            str(DEPLOY / "nightly-slot.sh"),
            name,
            "bash",
            "-c",
            command,
        ],
        env={
            "PATH": "/usr/bin:/bin",
            "NIGHTLY_DIR": str(tmp_path / "slots"),
            "NIGHTLY_POLL": "0.2",
            "NIGHTLY_WAIT": str(wait),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


@_no_bash
def test_밤_작업은_빈_자리를_잡은_것만_돌고_나머지는_기다린다(tmp_path: Path) -> None:
    """설치 셋이 같은 밤에 몰려도 자리 둘이면 둘만 돈다 — 시각이 아니라 끝났는지를 본다."""
    slots = tmp_path / "slots"
    slots.mkdir()
    for number in (1, 2):
        (slots / f"slot-{number}.lock").write_text("", encoding="utf-8")
    first, second = _slot_run(tmp_path, "A", 1.5), _slot_run(tmp_path, "B", 1.5)
    import time

    time.sleep(0.5)
    third = _slot_run(tmp_path, "C", 0.1)
    outputs = [one.communicate(timeout=30)[0] for one in (first, second, third)]
    assert [one.returncode for one in (first, second, third)] == [0, 0, 0]
    order = (tmp_path / "order.log").read_text(encoding="utf-8").splitlines()
    # C 는 A · B 중 하나가 끝난 뒤에야 시작했다.
    assert order.index(next(one for one in order if one.startswith("C 시작"))) > min(
        order.index("A 끝"), order.index("B 끝")
    )
    assert "다 찼습니다" in outputs[2] and "잡았습니다" in outputs[2]


@_no_bash
def test_빈_자리를_못_잡으면_상한에서_건너뛰고_자리표가_없으면_그냥_돈다(
    tmp_path: Path,
) -> None:
    slots = tmp_path / "slots"
    slots.mkdir()
    (slots / "slot-1.lock").write_text("", encoding="utf-8")
    holder = _slot_run(tmp_path, "A", 3)
    import time

    time.sleep(0.5)
    late = _slot_run(tmp_path, "B", 0.1, wait=1)
    out = late.communicate(timeout=30)[0]
    assert late.returncode == 75 and "건너뜁니다" in out
    holder.communicate(timeout=30)
    shutil.rmtree(slots)
    alone = _slot_run(tmp_path, "C", 0.1)
    assert alone.communicate(timeout=30)[0].count("자리가 없어 바로") == 1
    assert alone.returncode == 0


@_no_bash
def test_자리_수를_줄이면_남는_자리를_지우고_서버_설정에_남긴다(tmp_path: Path) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    here = tmp_path / "bundle"
    here.mkdir()
    shutil.copy(DEPLOY / "nightly-slot.sh", here / "nightly-slot.sh")
    install = tmp_path / "install"
    install.mkdir()

    def run(slots: str) -> subprocess.CompletedProcess[str]:
        script = (
            "set -euo pipefail\n"
            f'ETC="{tmp_path}"\nHERE="{here}"\nINSTALL_DIR="{install}"\nOPERATOR="$(id -un)"\n'
            f'NIGHTLY_CONF="$ETC/etc/platform-nightly.conf"\nNIGHTLY_DIR="$ETC/var/lib/platform-nightly"\n'
            f"NIGHTLY_SLOTS={slots}\n"
            'err() { echo "오류: $*" >&2; exit 1; }\n'
            + _piece(text, "ensure_nightly_slots")
            + "\nensure_nightly_slots\n"
        )
        return subprocess.run(
            [shutil.which("bash") or "bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=30,
        )

    assert run("3").returncode == 0
    slots = tmp_path / "var" / "lib" / "platform-nightly"
    assert sorted(one.name for one in slots.iterdir()) == [
        "slot-1.lock",
        "slot-2.lock",
        "slot-3.lock",
    ]
    assert run("1").returncode == 0
    assert [one.name for one in slots.iterdir()] == ["slot-1.lock"]
    conf = (tmp_path / "etc" / "platform-nightly.conf").read_text(encoding="utf-8")
    assert "SLOTS=1" in conf.splitlines()
    assert (install / "nightly-slot.sh").exists()
    assert "1 ~ 99" in run("0").stderr


def test_사본_싣기는_밤_자리표를_거친다() -> None:
    for template in ("graphcopy.service.template", "rdfcopy.service.template"):
        body = (DEPLOY / template).read_text(encoding="utf-8")
        assert "ExecStart=/bin/bash @@INSTALL_DIR@@/nightly-slot.sh" in body, template
        assert "TimeoutStartSec=14h" in body, template
    assert "cp deploy/nightly-slot.sh" in (DEPLOY / "build_bundle.sh").read_text(
        encoding="utf-8"
    )
