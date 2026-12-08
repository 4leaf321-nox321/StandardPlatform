#!/usr/bin/env bash
# 릴리스 번들 하나를 만든다 — 폐쇄망 서버에 이 파일 하나만 옮기면 된다.
#
#   ./deploy/build_bundle.sh            버전은 git describe 에서
#   ./deploy/build_bundle.sh v0.1.0     직접 지정
#   VARIANT=gpu ./deploy/build_bundle.sh   GPU 판(ADR 0067) — 밤 그래프 계산의 GPU 엔진과 CUDA 런타임을
#                                          더 담는다(약 5GB 더). 이름 끝에 `-gpu`.
#
# 산출물: release/<slug>-<버전>[-gpu].tar.gz
#   app.sif · deploy.sh · ha.sh · pg-ha.sh · pg-tune.sh · backup.sh · restore.sh · graphcopy.sh · *.template · .env.example
#   · BUILD_INFO · README.md · CHANGES.md(판 기록) · mcp_server/ (서버 + 오프라인 설치용 휠) · apptainer_debs/ · pgvector_debs/ (폐쇄망용)
#
# **배포 스크립트를 번들에 함께 담는다.** 서버가 릴리스만 받는 환경이어도 tar 하나로
# 그다음 배포가 돌아야 한다 — 빠뜨리면 첫 배포에 저장소를 클론하는 수밖에 없고,
# 폐쇄망에는 그 길이 없다.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

command -v apptainer >/dev/null || { echo "오류: apptainer 가 없습니다"; exit 1; }
command -v npm       >/dev/null || { echo "오류: npm 이 없습니다 (프론트 빌드에 필요)"; exit 1; }

# ── 기본 정보 — **branding.py 와 config.py 에서 읽는다** ──────────────────────
#
# **번들 하나로 여러 플랫폼을 설치한다.** 여기서 읽는 이름은 설치가 APP_SLUG 를 안 줬을 때의
# 기본값(틀의 이름)이고 번들 파일 이름이 된다. 실제 플랫폼 이름은 deploy.sh 에 주는 env 다.
# 여기서 다시 적으면 그때부터 두 벌이다.
read -r APP_NAME APP_SLUG APP_PORT <<EOF
$(python3 - <<'PY'
import ast, pathlib, sys

def literals(path, names):
    tree = ast.parse(pathlib.Path(path).read_text(encoding='utf-8'))
    out = {}
    for node in ast.walk(tree):
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        if isinstance(target, ast.Name) and target.id in names:
            try:
                out[target.id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out

branding = literals('backend/app/branding.py', {'DEFAULT_APP_NAME', 'DEFAULT_APP_SLUG'})
config = literals('backend/app/config.py', {'port'})
for key in ('DEFAULT_APP_NAME', 'DEFAULT_APP_SLUG'):
    if key not in branding:
        sys.exit(f'branding.py 에서 {key} 를 읽지 못했습니다.')
if 'port' not in config:
    sys.exit('config.py 에서 port 를 읽지 못했습니다.')
print(branding['DEFAULT_APP_NAME'], branding['DEFAULT_APP_SLUG'], config['port'])
PY
)
EOF
[[ -n "$APP_SLUG" ]] || { echo "오류: 플랫폼 정보를 읽지 못했습니다"; exit 1; }

VERSION="${1:-$(git describe --tags --always --dirty 2>/dev/null || date +%Y%m%d-%H%M%S)}"
# **판(cpu · gpu)** — 같은 앱이고 GPU 판은 그래프 계산의 GPU 엔진을 더 담는다. 이름에 붙여 두 번들이
# 한 폴더에 나란히 있어도 헷갈리지 않게(CPU 판은 예전 이름 그대로).
VARIANT="${VARIANT:-cpu}"
case "$VARIANT" in cpu|gpu) ;; *) echo "오류: VARIANT 는 cpu 또는 gpu 입니다: $VARIANT"; exit 1 ;; esac
RELEASE_NAME="${APP_SLUG}-${VERSION}"
[[ "$VARIANT" == "gpu" ]] && RELEASE_NAME="${RELEASE_NAME}-gpu"
OUT_DIR="release"
STAGE="${OUT_DIR}/${RELEASE_NAME}"

# MCP 서버 포트 — **앱 포트 +2.** 플랫폼마다 10씩 벌리는 규칙 안에서 운영(+0)·개발(+1)
# 다음 자리다. 따로 적으면 옆 플랫폼과 겹치는지 볼 자리가 하나 더 생긴다.
MCP_PORT=$((APP_PORT + 2))

echo "==> $APP_NAME ($APP_SLUG) · 포트 $APP_PORT (MCP $MCP_PORT) · 버전 $VERSION · 판 $VARIANT"

# ── 1. 프론트엔드 ─────────────────────────────────────────────────────────────
# **이게 없으면 배포된 앱이 모든 페이지에 API 의 JSON 404 를 돌려준다** —
# 라우팅 버그처럼 보이지만 아니다. 그래서 SIF 를 만들기 **전에** 여기서 만든다.
echo
echo "==> [1/4] 프론트엔드 빌드"
(cd frontend && npm ci && npm run build)
[[ -f frontend/dist/index.html ]] || { echo "오류: frontend/dist/index.html 이 없습니다"; exit 1; }

# 프론트는 API 절대주소를 굽지 않는다(항상 상대경로 /api). 굽는 방식이면 값이
# 빠졌을 때 **사용자 브라우저가 자기 PC 를 부른다** — 흔적이 남았는지 본다.
if grep -rlqs -e '127.0.0.1:80' -e 'localhost:80' frontend/dist/assets 2>/dev/null; then
    echo "오류: 번들에 개발 서버 주소가 남아 있습니다. API 주소를 굽지 않도록 고치세요."
    exit 1
fi
echo "    API 주소 검사 통과"

# ── 1b. 정제 도구 키트 — 같은 판을 이미지 안에 넣는다 ─────────────────────────
# 사용자 PC 에 푸는 zip(`sp-pipeline`)이다. 서버가 들고 있다가 화면(내 정보)에서 내려준다.
# **따로 받게 두면** 사내망에서는 GitHub 에 못 닿아 받을 길이 없고, 운영의 사람도 AI 도 그런
# 것이 있는 줄 몰랐다(실측). 서버와 **같은 판**이어야 한다 — 어긋나면 키트가 보내는 칸(백필
# 칸 같은 것)을 서버가 모른다.
#
# 릴리스는 키트를 먼저 만들어 두므로(`release.yml`) 그것을 그대로 쓴다 — 릴리스에 올라가는
# zip 과 서버가 내려주는 zip 이 **같은 파일**이다. 없으면 여기서 만든다.
echo
echo "==> [1b/4] 정제 도구 키트 (이미지에 넣는다)"
KIT="${OUT_DIR}/sp-pipeline-${VERSION}.zip"
if [[ ! -f "$KIT" ]]; then
    ./deploy/build_pipeline_kit.sh "$VERSION"
fi
[[ -f "$KIT" ]] || { echo "오류: 정제 도구 키트를 만들지 못했습니다: $KIT"; exit 1; }
# .def 의 %files 가 집는 자리 — 이름에 판을 안 넣는다(.def 는 고정 경로만 받는다).
cp "$KIT" deploy/pipeline-kit.zip
echo "    $(basename "$KIT") ($(du -h "$KIT" | cut -f1))"

# ── 2. SIF ────────────────────────────────────────────────────────────────────
echo
echo "==> [2/4] Apptainer SIF 빌드 (처음에는 5~10분)"
rm -rf "$STAGE"
mkdir -p "$STAGE"

# **이미지가 자기 버전을 들고 들어가게 한다.** 안 넣으면 `/api/health` 가
# `version: unknown` 을 돌려주고, 「지금 서버에 뭐가 깔렸나」 를 물을 자리가
# 없어진다 — 실측으로 그렇게 나왔다. .def 의 %files 가 이 파일을 집는다.
cat > deploy/BUILD_INFO.txt <<INFO
version=$VERSION
variant=$VARIANT
app_name=$APP_NAME
app_slug=$APP_SLUG
python=3.12
INFO
# CI 러너에는 subuid/subgid 매핑이 없어 비특권 빌드가 실패한다. 로컬 개발은
# sudo 없이 그대로 되게 두고, 필요한 곳에서만 켠다.
APPTAINER_BUILD=(apptainer build --force)
if [[ "${USE_SUDO_APPTAINER:-0}" == "1" ]]; then
    APPTAINER_BUILD=(sudo apptainer build --force)
fi
"${APPTAINER_BUILD[@]}" "$STAGE/app.sif" deploy/apptainer.def
# **이미지 안의 OS 패키지 목록** — GPL · LGPL 부품(bash · coreutils · glibc …)의 판과 소스 위치를 대려고
# 번들에 함께 넣는다(THIRD_PARTY_NOTICES.md). 릴리스는 공개로 나간다.
apptainer exec "$STAGE/app.sif" dpkg-query -W -f '${Package}\t${Version}\n' > "$STAGE/os-packages.txt" \
    || echo "경고: 이미지의 OS 패키지 목록을 뽑지 못했습니다" >&2

# ── 3. 스크립트·문서·BUILD_INFO ───────────────────────────────────────────────
echo
echo "==> [3/4] 배포 스크립트와 문서 동봉"
cp deploy/deploy.sh                  "$STAGE/"
# **백업·복구도 함께 담는다.** README 가 번들 안에서 `./backup.sh` 를 시키는데
# 없으면, 그 사실은 **백업이 필요해진 날**에야 드러난다. 그리고 SSH 로만 닿는
# 서버에서는 「저장소에서 마저 가져오기」 가 성립하지 않는다.
cp deploy/backup.sh                  "$STAGE/"
cp deploy/restore.sh                 "$STAGE/"
cp deploy/app.service.template       "$STAGE/"
cp deploy/mcp.service.template       "$STAGE/"
cp deploy/worker.service.template    "$STAGE/"
cp deploy/sync.service.template      "$STAGE/"
cp deploy/sync.timer.template        "$STAGE/"
cp deploy/metrics.service.template   "$STAGE/"
cp deploy/metrics.timer.template     "$STAGE/"
cp deploy/backup.service.template    "$STAGE/"
cp deploy/backup.timer.template      "$STAGE/"
# 그래프 사본(4단계 — 설치마다 Neo4j) — 유닛 둘 · 타이머 · 밤에 다시 싣는 스크립트.
cp deploy/graphdb.service.template   "$STAGE/"
cp deploy/graphcopy.service.template "$STAGE/"
cp deploy/graphcopy.timer.template   "$STAGE/"
cp deploy/graphcopy.sh               "$STAGE/"
# SPARQL 사본(ADR 0070) — 밤에 다시 싣는 유닛 · 타이머(서비스는 따로 없다).
cp deploy/rdfcopy.service.template   "$STAGE/"
cp deploy/rdfcopy.timer.template     "$STAGE/"
# 밤 작업 자리표 — 한 서버의 설치 모두가 함께 쓴다(무거운 밤 일이 한꺼번에 몰리지 않게).
cp deploy/nightly-slot.sh            "$STAGE/"
# 이중화 — deploy.sh 가 source 하는 ha.sh 와, 서버에 /usr/local/sbin/pg-ha 로 깔리는 pg-ha.sh.
# **ha.sh 가 없으면 deploy.sh 가 단독 서버에서도 안 돈다**(첫 줄에서 찾는다).
cp deploy/ha.sh                      "$STAGE/"
cp deploy/pg-ha.sh                   "$STAGE/"
# PostgreSQL 서버 설정 맞추기 — `deploy.sh pg-tune` 이 부른다(ADR 0031). 개발 PC 는 저장소의 것을 그대로.
cp deploy/pg-tune.sh                 "$STAGE/"
cp deploy/.env.production.example    "$STAGE/.env.example"
cp deploy/README_OPERATOR.md         "$STAGE/README.md"
cp deploy/쉬운-설치.md               "$STAGE/쉬운-설치.md"
# 운영 .env 정리본과 그 점검 — 서버에서 `sudo ./env-check.sh` 로 그 서버의 설치 전부를 한 번에 본다(BOM · CRLF ·
# 빈 필수 키 · 포트 겹침 · 주소 접두어). 문서가 저장소에만 있으면 정작 .env 를 고치는 자리(서버)에서 못 본다.
cp deploy/운영-env-설정.md           "$STAGE/운영-env-설정.md"
cp deploy/env-check.sh               "$STAGE/"
# 라이선스(무단 사용 금지) — 번들만 받은 서버에서도 쓸 수 있는 범위가 보이게.
cp LICENSE                           "$STAGE/LICENSE"
cp THIRD_PARTY_NOTICES.md            "$STAGE/THIRD_PARTY_NOTICES.md"
# **한 파일 API 문서**(ADR 0116) — 연산마다 받는 것 · 주는 것 · 토큰에 있어야 하는 범위. 연동을 시작하는 바깥
# 개발자는 대개 아직 서버에 못 닿는다(방화벽 · 계정 승인 전) — 문서 화면(`/api/docs`) 대신 이 파일을 건넨다.
# 커밋된 명세에서 만든다(CI 가 그 명세가 코드와 같은지 본다) — 이 기계에는 앱의 의존성이 없다.
python3 backend/scripts/api_reference.py --out "$STAGE/API-문서.html" --version "$VERSION"
# **판 기록** — 앞 릴리스 이후 바뀐 것 · DB 마이그레이션(데이터를 지우는 것 표시) · 새 .env 값 · 되돌리기.
# 운영자가 갱신 **전에** 「이번 판은 DB 가 바뀌나 · 되돌릴 수 있나」 를 볼 자리다. 릴리스 본문도 이 글이다.
# 앞 릴리스는 RELEASE_SINCE(릴리스 워크플로가 게시된 마지막 릴리스를 넘긴다), 없으면 이 커밋 앞의 마지막
# 태그 — 얕은 체크아웃이라 그것도 없으면 「모른다」 고 적는다(update 가 갱신할 때 지금 DB 기준으로 센다).
since="${RELEASE_SINCE:-$(git describe --tags --abbrev=0 HEAD^ 2>/dev/null || true)}"
if ! python3 backend/scripts/release_notes.py notes --since "$since" --version "$VERSION" \
        > "$STAGE/CHANGES.md"; then
    echo "경고: 판 기록을 만들지 못했습니다(앞 릴리스 ${since:-모름}) — 빈 기록을 넣습니다" >&2
    python3 backend/scripts/release_notes.py notes --since "" --version "$VERSION" > "$STAGE/CHANGES.md"
fi
# HWAX 포털 연동 요청서의 틀 — `deploy.sh hwax-request` 가 이 설치의 값으로 채운다(ADR 0028). 정본은 docs/ 에
# 있고(포털 담당이 저장소에서도 읽는다) 번들에는 이름만 바꿔 담는다 — 없으면 서버에서 요청서를 못 만든다.
cp "docs/[참고] HWAX포탈_연동_요청서.md" "$STAGE/HWAX-연동요청서.template.md"
chmod +x "$STAGE"/*.sh

# ── 3a. apptainer .deb 동봉 (폐쇄망 대비) ────────────────────────────────────
# apptainer 는 우분투 기본 저장소에 없다(공식 PPA 전용). 운영 서버가 폐쇄망이면 prepare 가
# 설치하지 못해 사람이 .deb 를 구해 와야 했다 — 첫 서버 설치 때 실제로 겪었다. 빌드 머신
# (PPA 있음 · 운영과 같은 우분투 24.04/amd64)에서 미리 받아 두면 deploy.sh 의
# ensure_apptainer 가 이것을 1순위로 깐다. uidmap · libfuse3-3 은 최소 설치 서버에 없을 수
# 있는 의존성이다.
echo "==> [3a/4] apptainer .deb 동봉 (오프라인 설치용)"
mkdir -p "$STAGE/apptainer_debs"
# **세 번까지 받는다** — PPA(launchpadcontent)가 잠깐 멎으면 한 번에 실패한다. 설치 단계는
# 재시도로 넘겼는데 여기서 한 번 실패해 v0.4.96 의 번들이 .deb 없이 서고 게시가 막혔다.
fetch_debs() {
    local dir="$1"; shift
    local attempt
    for attempt in 1 2 3; do
        if (cd "$dir" && apt-get download "$@" >/dev/null 2>&1); then
            return 0
        fi
        echo "    … 받지 못했습니다($attempt/3) — 잠시 뒤 다시"
        rm -f "$dir"/*.deb
        sleep $((attempt * 10))
    done
    return 1
}
if fetch_debs "$STAGE/apptainer_debs" apptainer uidmap libfuse3-3; then
    echo "    동봉: $(ls "$STAGE/apptainer_debs" | tr '\n' ' ')"
else
    rm -rf "$STAGE/apptainer_debs"
    echo "    ⚠ apt-get download 실패(빌드 머신에 apptainer PPA 가 없나?) — .deb 미동봉."
    echo "      폐쇄망 서버에서는 ensure_apptainer 가 안내하는 수동 반입이 필요합니다."
fi

# pgvector(ADR 0050) — 뜻으로 찾기의 확장. 폐쇄망 서버도 갱신만으로 깔리게(update 가 이 폴더를 먼저 본다). **우분투 저장소의 판을 고른다** — 빌드 머신에 PostgreSQL 공식 저장소(PGDG)가 붙어 있으면 그쪽의 더
# 새 판이 먼저 잡혀, 인터넷으로 까는 서버(우분투 판)와 판이 갈린다. 운영과 같은 PostgreSQL 주 판(16).
PG_VERSION="${PG_VERSION:-16}"
echo "==> [3a/4] pgvector .deb 동봉 (postgresql-$PG_VERSION-pgvector)"
mkdir -p "$STAGE/pgvector_debs"
# 주소로 고르지 않는다 — GitHub 러너는 우분투 저장소를 미러 목록(`mirror+file:/etc/apt/apt-mirrors.txt`)으로
# 가리켜 주소에 ubuntu.com 이 없다(v0.4.71 의 첫 빌드가 그래서 못 받았다). PGDG 만(`<판>-pgdg`) 뺀다.
pgvector_ver="$(apt-cache madison "postgresql-$PG_VERSION-pgvector" 2>/dev/null \
    | awk -F'|' '$3 !~ /pgdg/ { gsub(/ /, "", $2); print $2; exit }')"
if [[ -n "$pgvector_ver" ]] \
    && fetch_debs "$STAGE/pgvector_debs" "postgresql-$PG_VERSION-pgvector=$pgvector_ver"; then
    echo "    동봉: $(ls "$STAGE/pgvector_debs" | tr '\n' ' ')"
else
    rm -rf "$STAGE/pgvector_debs"
    echo "    ⚠ 우분투 저장소에서 postgresql-$PG_VERSION-pgvector 를 받지 못했습니다 — .deb 미동봉."
    echo "      폐쇄망 서버에서는 deploy.sh 가 안내하는 수동 반입이 필요합니다."
fi

# ── 3b. MCP 서버 (별도 venv 로 운영 서버에서 돌아감) ──────────────────────────
# 백엔드 SIF 와 의존성이 충돌해 컨테이너에 못 넣는다. 소스 + 오프라인 설치용 휠을
# 동봉 → deploy.sh 가 운영 호스트에서 venv 만들고 `pip install --no-index` 로 설치.
#
# **하나의 배포물로 묶는다(ADR 0113).** 예전에는 범위(`requirements.txt`)로 빌드 머신의 파이썬에 맞는
# 휠을 받고, 못 받아도 경고만 하고 지나갔다 — 그날 받은 판이 CI 가 시험한 판과 달랐고, 빌드 머신과
# 운영 서버의 파이썬이 다르면 휠이 안 맞아 MCP 만 조용히 빠졌다. 이제 잠금(`requirements.lock`, 판 ·
# 해시 고정)을 **운영 서버의 모양**(`MCP_PYTHON` · linux x86_64)으로 받고, 못 받으면 빌드를 멈춘다.
# 받은 휠만으로 깨끗한 venv 에 깔아 서버를 읽고 도구 목록이 소스와 같은지까지 본다.
MCP_PYTHON="${MCP_PYTHON:-3.12}"
echo "==> [3b/4] MCP 서버 + 오프라인 휠 동봉 (파이썬 $MCP_PYTHON · linux x86_64)"
mkdir -p "$STAGE/mcp_server"
cp mcp_server/server.py         "$STAGE/mcp_server/"
cp mcp_server/requirements.txt  "$STAGE/mcp_server/"
cp mcp_server/requirements.lock "$STAGE/mcp_server/"
# 서버가 MCP 접속에 알리는 판(serverInfo.version) — 「이 MCP 는 어느 판인가」 를 AI 쪽에서도 본다.
echo "$VERSION" > "$STAGE/mcp_server/VERSION"
[[ -f mcp_server/README.md ]] && cp mcp_server/README.md "$STAGE/mcp_server/" || true
# 스킬 스텁(사용자가 ~/.claude/skills 로 설치) — 번들에 동봉
[[ -d mcp_server/skill ]] && cp -r mcp_server/skill "$STAGE/mcp_server/skill" || true
# 사용 가이드(get_guide 가 읽는 본문) — **서버가 쥔다.** 빠지면 get_guide 가
# 빈 응답을 주고 AI 는 도구 설명만으로 헤맨다.
[[ -d mcp_server/guide ]] && cp -r mcp_server/guide "$STAGE/mcp_server/guide" || true
# 빌드 머신(인터넷 O)에서 휠을 받아 둔다. 운영 호스트가 폐쇄망이어도 설치되게. 우분투 24.04(glibc 2.39)에
# 깔리는 휠은 manylinux 2.17~2.39 모두다 — pip 은 `--platform` 하나를 낮은 판으로 펼치지 않아(pip 24 실측:
# 2_39 만 주면 2014 휠뿐인 cffi 를 못 찾는다) 판을 다 적는다.
mcp_wheels="$STAGE/mcp_server/wheels"
mcp_platforms=(--platform manylinux2014_x86_64)
for glibc in $(seq 17 39); do mcp_platforms+=(--platform "manylinux_2_${glibc}_x86_64"); done
if python3 -m pip download --quiet --require-hashes --only-binary=:all: \
        --python-version "$MCP_PYTHON" --implementation cp "${mcp_platforms[@]}" \
        -r mcp_server/requirements.lock -d "$mcp_wheels"; then
    echo "    휠 $(ls "$mcp_wheels" | wc -l)개 동봉"
elif [[ "${ALLOW_NO_MCP_WHEELS:-}" == "1" ]]; then
    rm -rf "$mcp_wheels"
    echo "    ⚠ 휠을 받지 못했습니다(ALLOW_NO_MCP_WHEELS=1 이라 계속) — 운영 호스트에 인터넷/사내 PyPI 가 있어야 MCP 가 깔립니다."
else
    echo "오류: MCP 서버의 휠을 받지 못했습니다 — 이대로면 폐쇄망 서버에서 MCP 만 빠집니다."
    echo "      잠금을 고쳤다면 ./mcp_server/lock.sh 로 다시 만들고, 휠 없이 묶으려면 ALLOW_NO_MCP_WHEELS=1."
    exit 1
fi
# **받은 휠만으로 서는가.** 깨끗한 venv 에 인터넷 없이(--no-index) 깔고, 서버를 읽어 등록된 도구가 소스의
# `@tool(…)`(쓰기 갈래 `writes=` 가 붙은 것도 — ADR 0114)과 같은지 본다 — 빠진 휠 · 안 맞는 판이 운영 서버가
# 아니라 여기서 드러난다. 운영과 같은 판의 파이썬이 빌드 머신에 없으면 이 확인만 건너뛴다(릴리스 러너는
# 3.12 다). 이 대조는 `mcp_server/tests/test_lock.py` 가 지금 소스에 그대로 돌려 본다.
mcp_py="$(command -v "python$MCP_PYTHON" || true)"
if [[ -d "$mcp_wheels" && -n "$mcp_py" ]]; then
    mcp_check="$(mktemp -d)"
    "$mcp_py" -m venv "$mcp_check/venv"
    "$mcp_check/venv/bin/pip" install --quiet --no-index --find-links "$mcp_wheels" \
        --require-hashes -r mcp_server/requirements.lock
    "$mcp_check/venv/bin/python" - "$STAGE/mcp_server/server.py" <<'CHECK'
import ast, asyncio, importlib.util, sys
path = sys.argv[1]
tree = ast.parse(open(path, encoding="utf-8").read())
want = sorted(
    node.name
    for node in ast.walk(tree)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    and any(
        isinstance(one, ast.Call) and getattr(one.func, "id", "") == "tool"
        for one in node.decorator_list
    )
)
spec = importlib.util.spec_from_file_location("bundled_mcp_server", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
have = sorted(one.name for one in asyncio.run(module.mcp.list_tools()))
if not want or have != want:
    sys.exit(f"MCP 도구 목록이 소스와 다릅니다 — 빠짐 {sorted(set(want) - set(have))} · 더함 {sorted(set(have) - set(want))}")
print(f"    받은 휠만으로 깔고 서버를 읽음 — 도구 {len(have)}개 · 판 {module.mcp._mcp_server.version}")
CHECK
    rm -rf "$mcp_check"
elif [[ -d "$mcp_wheels" ]]; then
    echo "    ⚠ python$MCP_PYTHON 이 빌드 머신에 없어 휠로 깔아 보는 확인을 건너뜁니다."
fi

# **번들의 기본값.** deploy.sh 는 APP_SLUG 를 안 줬을 때만 여기 이름을 쓴다 — 배포
# 스크립트에는 제품 이름이 박혀 있지 않고, 실제 이름은 설치마다 env 로 온다.
cat > "$STAGE/BUILD_INFO" <<INFO
app_name=$APP_NAME
app_slug=$APP_SLUG
port=$APP_PORT
mcp_port=$MCP_PORT
version=$VERSION
variant=$VARIANT
python=3.12
mcp_python=$MCP_PYTHON
built_at=$(date -Is)
INFO

# ── 4. tar ────────────────────────────────────────────────────────────────────
echo
echo "==> [4/4] 묶기"
tar czf "${OUT_DIR}/${RELEASE_NAME}.tar.gz" -C "$OUT_DIR" "$RELEASE_NAME"

# **체크섬을 함께 낸다.** 이 파일은 기계를 두 번 건넌다(빌드 -> 내려받는 PC ->
# scp -> 서버). 중간에 잘리거나 절반만 받아진 tar 는 **푸는 순간**에야 드러나고,
# 그때는 배포하려고 서버에 붙어 있는 자리다.
( cd "$OUT_DIR" && sha256sum "${RELEASE_NAME}.tar.gz" > "${RELEASE_NAME}.tar.gz.sha256" )

SIZE=$(du -h "${OUT_DIR}/${RELEASE_NAME}.tar.gz" | cut -f1)
echo
echo "[OK] ${OUT_DIR}/${RELEASE_NAME}.tar.gz  (${SIZE})"
echo "     ${OUT_DIR}/${RELEASE_NAME}.tar.gz.sha256"
echo "     이 파일 하나를 운영 서버로 옮기면 됩니다."
