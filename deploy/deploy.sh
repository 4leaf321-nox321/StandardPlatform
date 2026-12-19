#!/usr/bin/env bash
# 배포 — 준비 · 설치 · 갱신 · 초기화 · 상태.
#
#   sudo ./deploy.sh prepare   최초 1회: apt 패키지, apptainer(공식 PPA), postgres, DB 역할·DB 생성
#   sudo ./deploy.sh install   SIF 배치 + .env 생성 + systemd + 마이그레이션 + 시드 + 기동
#   sudo ./deploy.sh update    SIF 교체 + 마이그레이션 + 재시작 (자료 그대로)
#   sudo ./deploy.sh reset     DB 통째로 초기화 (파괴적)
#   sudo ./deploy.sh status    서비스 상태 + /api/health/ready(준비됨)
#   sudo ./deploy.sh           자동: 설치된 흔적이 없으면 install, 있으면 update
#   sudo ./deploy.sh remove    이 인스턴스를 서버에서 지운다 — 유닛 · DB · 설치 폴더 (공용 폴더는 남긴다)
#   sudo ./deploy.sh setup     **물어보고 알아서** — 이름 · 역할 · 상대 서버를 답하면 prepare → (DB 주/대기)
#                              → install 을 순서대로. 서버 두 대 첫 설치는 이것 하나면 된다.
#
# 서버 두 대 이중화(ha.sh · pg-ha.sh — 자세한 것은 README 「이중화」):
#   sudo ./deploy.sh db-primary | db-standby --from <IP> | db-promote | db-demote | db-status
#   sudo ./deploy.sh lb        메인 서버용 nginx 조각 · keepalived(DB VIP)를 env 에서 다시 만들고 반영
#
# **번들 하나로 여러 플랫폼(인스턴스)을 설치한다.** 어느 플랫폼인지는 `APP_SLUG` 가 정한다 —
# 처음 한 번 env 로 주면(`APP_SLUG=plmhub APP_NAME="PLM 기준정보" APP_PORT=8040`)
# /etc/platform-instances/<slug>.conf 에 남아 다음부터는 `sudo APP_SLUG=plmhub ./deploy.sh update` 로
# 충분하고, 이 서버에 인스턴스가 하나뿐이면 그것마저 생략된다. 안 주면 번들의 기본값
# (BUILD_INFO — 틀의 이름)으로 뜬다. slug 하나에서 DB · 유닛 · 경로 · 주소가 전부 나온다.
#
# 어디서 실행해도 된다. 짝이 되는 파일(app.sif · .env.example · 유닛 템플릿)을
# 자기 디렉터리에서 찾는다.

set -euo pipefail

err()  { echo "오류: $*" >&2; exit 1; }
info() { echo "==> $*"; }
warn() { echo "경고: $*" >&2; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ───────────────────────── 번들이 알려 주는 것 ─────────────────────────
[[ -f "$HERE/BUILD_INFO" ]] || err "BUILD_INFO 가 없습니다 ($HERE). 릴리스 번들 안에서 실행하세요."
bundle() { sed -n "s|^$1=||p" "$HERE/BUILD_INFO" | tail -n1; }

APP_NAME_DEFAULT="$(bundle app_name)"
APP_SLUG_DEFAULT="$(bundle app_slug)"
APP_PORT_DEFAULT="$(bundle port)"
VERSION="$(bundle version)"
[[ -n "$APP_SLUG_DEFAULT" && -n "$APP_NAME_DEFAULT" ]] || err "BUILD_INFO 에 app_name/app_slug 가 없습니다."

# ───────────────────────── 사전 확인 ─────────────────────────
# 'render' 는 아무것도 바꾸지 않는다 — root 없이 유닛 · nginx · keepalived 설정을 보여 준다.
RENDER_ONLY=0; [[ "${1:-}" =~ ^(render|units|-h|--help|help)$ ]] && RENDER_ONLY=1
[[ "${1:-}" == "setup" && "${2:-}" == "--plan" ]] && RENDER_ONLY=1
# 'hwax-request' 는 그 설치의 .env 와 설치 폴더만 만진다 — 둘 다 운영 계정의 것이라 그 계정으로는
# sudo 없이도 된다(시험도 그 길로 돈다).
OWN_FILES_ONLY=0; [[ "${1:-}" == "hwax-request" ]] && OWN_FILES_ONLY=1
[[ $EUID -eq 0 || $RENDER_ONLY -eq 1 || $OWN_FILES_ONLY -eq 1 ]] || err "root 로 실행하세요 (sudo)"

OPERATOR="${OPERATOR:-${SUDO_USER:-}}"
[[ -z "$OPERATOR" && $OWN_FILES_ONLY -eq 1 && $EUID -ne 0 ]] && OPERATOR="$(id -un)"
[[ -n "$OPERATOR" && "$OPERATOR" != "root" ]] \
    || err "운영 계정을 알 수 없습니다. 일반 사용자로 sudo 하거나 OPERATOR=<이름> 을 주세요."
[[ $RENDER_ONLY -eq 1 ]] || id "$OPERATOR" >/dev/null 2>&1 || err "그런 계정이 없습니다: $OPERATOR"

# ───────────────────────── 이 설치는 무슨 플랫폼인가 ─────────────────────────
# 우선순위: env > /etc/platform-instances/<slug>.conf(지난 설치가 남긴 것) > 번들 기본값.
ETC="${ETC:-}"
INSTANCES_DIR="$ETC/etc/platform-instances"
instance_conf_get() { [[ -f "$INSTANCES_DIR/$1.conf" ]] && sed -n "s|^$2=||p" "$INSTANCES_DIR/$1.conf" | tail -n1 || true; }

if [[ -z "${APP_SLUG:-}" ]]; then
    # slug 를 안 줬다 — 이 서버에 설치된 인스턴스가 하나면 그것, 여럿이면 물어본다.
    mapfile -t _known < <(ls "$INSTANCES_DIR"/*.conf 2>/dev/null | xargs -rn1 basename | sed 's/\.conf$//')
    if [[ ${#_known[@]} -eq 1 ]]; then
        APP_SLUG="${_known[0]}"
    elif [[ ${#_known[@]} -gt 1 ]]; then
        err "이 서버에 인스턴스가 여럿입니다: ${_known[*]} — APP_SLUG=<slug> 로 어느 것인지 주세요."
    else
        APP_SLUG="$APP_SLUG_DEFAULT"
    fi
fi
[[ "$APP_SLUG" =~ ^[a-z][a-z0-9]{0,31}$ ]] || err "APP_SLUG 는 소문자·숫자 한 덩어리 32자 이내여야 합니다: $APP_SLUG"
APP_NAME="${APP_NAME:-$(instance_conf_get "$APP_SLUG" APP_NAME)}"; APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
APP_TAGLINE="${APP_TAGLINE:-$(instance_conf_get "$APP_SLUG" APP_TAGLINE)}"
EXTENSIONS="${EXTENSIONS-$(instance_conf_get "$APP_SLUG" EXTENSIONS)}"
APP_PORT="${APP_PORT:-$(instance_conf_get "$APP_SLUG" APP_PORT)}"; APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"

# **설치 경로·DB·유닛 이름이 전부 slug 에서 나온다.** 한 서버에 여러 플랫폼을
# 얹을 때 이것이 겹치면 서로를 덮어쓴다.
INSTALL_DIR="${INSTALL_DIR:-$(instance_conf_get "$APP_SLUG" INSTALL_DIR)}"
INSTALL_DIR="${INSTALL_DIR:-/home/$OPERATOR/apps/$APP_SLUG}"
PG_VERSION="${PG_VERSION:-16}"                          # 두 서버가 같아야 복제가 된다
DB_NAME="${DB_NAME:-$APP_SLUG}"
DB_USER="${DB_USER:-$APP_SLUG}"
# slug 에서 나오는 **유닛 이름들을 한 곳에서** 만든다.
#
# ⚠️ 두 벌로 적어 두었더니 설치 마법사(`cmd_setup`)가 답을 받아 다시 계산하는 목록에서
#    **워커만 빠졌다.** 그래서 한 서버에 두 번째 플랫폼을 깔 때 첫 플랫폼의 워커 유닛을
#    덮어썼다(실측) — 두 플랫폼이 한 워커를 공유하게 되고, 그 워커는 한쪽 DB 만 본다.
#    유닛이 하나 늘 때 고칠 자리가 둘이면 한쪽은 언젠가 빠진다.
derive_unit_names() {
    SERVICE_NAME="$APP_SLUG"
    SERVICE_UNIT="/etc/systemd/system/${SERVICE_NAME}.service"
    WORKER_SERVICE_NAME="${APP_SLUG}-worker"
    WORKER_SERVICE_UNIT="/etc/systemd/system/${WORKER_SERVICE_NAME}.service"
    SYNC_SERVICE_NAME="${APP_SLUG}-sync"
    SYNC_SERVICE_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.service"
    SYNC_TIMER_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.timer"
    METRICS_SERVICE_NAME="${APP_SLUG}-metrics"
    METRICS_SERVICE_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.service"
    METRICS_TIMER_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.timer"
    MCP_SERVICE_NAME="${APP_SLUG}-mcp"
    MCP_SERVICE_UNIT="/etc/systemd/system/${MCP_SERVICE_NAME}.service"
    BACKUP_SERVICE_NAME="${APP_SLUG}-backup"
    BACKUP_SERVICE_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.service"
    BACKUP_TIMER_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.timer"
    GRAPHDB_SERVICE_NAME="${APP_SLUG}-graphdb"
    GRAPHDB_SERVICE_UNIT="/etc/systemd/system/${GRAPHDB_SERVICE_NAME}.service"
    GRAPHCOPY_SERVICE_NAME="${APP_SLUG}-graphcopy"
    GRAPHCOPY_SERVICE_UNIT="/etc/systemd/system/${GRAPHCOPY_SERVICE_NAME}.service"
    GRAPHCOPY_TIMER_UNIT="/etc/systemd/system/${GRAPHCOPY_SERVICE_NAME}.timer"
    RDFCOPY_SERVICE_NAME="${APP_SLUG}-rdfcopy"
    RDFCOPY_SERVICE_UNIT="/etc/systemd/system/${RDFCOPY_SERVICE_NAME}.service"
    RDFCOPY_TIMER_UNIT="/etc/systemd/system/${RDFCOPY_SERVICE_NAME}.timer"
}
derive_unit_names

# sed 치환값에 들어가면 뜻을 갖는 글자(& | \)를 막는다 — 이름에 '&' 가 있으면 매치 전체가 들어간다.
sed_escape() { printf '%s' "$1" | sed -e 's/[&|\\]/\\&/g'; }

# 이 인스턴스의 설정을 남긴다 — 다음 배포가 기억한다.
instance_save() {
    mkdir -p "$INSTANCES_DIR"
    cat > "$INSTANCES_DIR/$APP_SLUG.conf" <<EOF
# $APP_NAME ($APP_SLUG) — deploy.sh 가 기억한다(env 로 덮으면 갱신). 설치 뒤 slug 는 바꾸지 않는다.
APP_NAME=$APP_NAME
APP_TAGLINE=$APP_TAGLINE
APP_PORT=$APP_PORT
MCP_PORT=${MCP_PORT:-}
EXTENSIONS=$EXTENSIONS
INSTALL_DIR=$INSTALL_DIR
DATA_DIR=${DATA_DIR:-}
BACKUP_HOST_DIR=${BACKUP_HOST_DIR:-}
GRAPHDB_ENABLED=${GRAPHDB_ENABLED:-1}
GRAPHDB_PORT=${GRAPHDB_PORT:-}
GRAPHDB_HEAP=${GRAPHDB_HEAP:-}
GRAPHDB_PAGECACHE=${GRAPHDB_PAGECACHE:-}
RDFSTORE_ENABLED=${RDFSTORE_ENABLED:-1}
EOF
    chmod 644 "$INSTANCES_DIR/$APP_SLUG.conf"
}

as_op() { sudo -u "$OPERATOR" "$@"; }

# ───────────────────────── 이중화 · 공용 스토리지 ─────────────────────────
# ha.sh 가 /etc/platform-ha.conf(호스트) 와 $INSTALL_DIR/deploy.conf(플랫폼) 를 읽어
# HA_ROLE · LB_MODE · PEER_IP · DB_VIP · PUBLIC_HOST · DATA_DIR (local 이면 WEB_VIP) 를 채운다(env 가 우선).
[[ -f "$HERE/ha.sh" ]] || err "ha.sh 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
# shellcheck disable=SC1091
source "$HERE/ha.sh"
SELF_IP_GIVEN="${SELF_IP:-}"   # env 로 직접 준 것만 — setup 이 다시 잴 때 이것은 지킨다
ha_load

# **무엇이 공용이고 무엇이 로컬인가.** DATA_DIR(/data/<공통폴더>/<slug>)를 주면 첨부 · 백업 ·
# 인증서 · .env 는 거기(두 서버가 같이 본다), 코드(SIF) · 로그는 이 서버($INSTALL_DIR)다.
# 안 주면 지금까지처럼 전부 $INSTALL_DIR — 단독 서버.
if [[ -n "$DATA_DIR" ]]; then
    ENV_FILE="$DATA_DIR/.env"
    FILESTORE_HOST_DIR="$DATA_DIR/filestore"
    BACKUP_HOST_DIR="$DATA_DIR/backup"
else
    ENV_FILE="$INSTALL_DIR/.env"
    FILESTORE_HOST_DIR="$INSTALL_DIR/filestore"
    BACKUP_HOST_DIR="${BACKUP_HOST_DIR:-}"
fi
LOG_HOST_DIR="$INSTALL_DIR/logs"
# 앱이 DB 를 찾는 주소 — DB VIP 가 있으면 그것, 이중화인데 아직 없으면 주(master) 서버, 아니면 로컬.
if [[ -n "$DB_VIP" ]]; then DB_HOST="$DB_VIP"
elif [[ "$HA_ROLE" == "backup" ]]; then DB_HOST="$PEER_IP"
elif [[ "$HA_ROLE" == "master" ]]; then DB_HOST="$SELF_IP"
else DB_HOST="localhost"; fi
DB_HOST="${DB_HOST_OVERRIDE:-$DB_HOST}"

# 데이터 소스 동기화 타이머 — 화면에서 간격을 정한 소스를 몇 분마다 돌린다. 앱과 같은 SIF.
# 이름은 `derive_unit_names` 가 만든다(위).
SYNC_ENABLED="${SYNC_ENABLED:-1}"                      # 0 으로 두면 타이머 안 설치
# 지표 다시 계산 타이머 — 매시간 차례가 된 지표를 작업으로 넣는다(ADR 0013 · 「N일마다 밤」 은 밤에만). 앱과 같은 SIF.
METRICS_ENABLED="${METRICS_ENABLED:-1}"                # 0 으로 두면 타이머 안 설치

# 작업 워커 — 파일 가져오기처럼 오래 걸리는 일을 요청 밖에서 돌린다. 앱과 같은 SIF.
# **없으면 파일 가져오기가 영영 「대기」 다.** 두 서버에 하나씩 뜬다(docs/작업-워커-설계.md).

# ───────────────────────── MCP 서버 (Claude 연동, 선택) ─────────────────────────
# 별도 venv + 별도 systemd 유닛. 백엔드 SIF 와 의존성이 충돌해 컨테이너에 못 넣는다.
# 유닛 이름은 `derive_unit_names` 가 만든다(위).
# 설치된 systemd 유닛에서 Environment=KEY=VALUE 값을 읽는다(없으면 빈 문자열).
# → 한 번 배포한 MCP 설정을 다음 배포가 자동으로 기억하게 하는 장치.
unit_env() {  # $1=key
    [[ -f "$MCP_SERVICE_UNIT" ]] || return 0
    sed -n "s|^Environment=$1=||p" "$MCP_SERVICE_UNIT" | tail -n1
}

MCP_ENABLED="${MCP_ENABLED:-1}"                        # 0 으로 두면 MCP 전체 건너뜀
# 우선순위: 명시한 env > 설치된 유닛에 저장된 값 > 기본값(번들의 BUILD_INFO).
# → 최초 한 번 'MCP_HOST=0.0.0.0 ./deploy.sh' 하면, 이후 './deploy.sh update' 가
#   매번 다시 지정하지 않아도 같은 값을 유지한다(되돌리려면 그때만 env 로 덮어쓰기).
# **앱 포트 +2** — 인스턴스마다 앱 포트가 다르므로 번들의 mcp_port 는 기본 포트일 때만 맞는다.
MCP_PORT_DEFAULT="$(bundle mcp_port)"
[[ "$APP_PORT" == "$APP_PORT_DEFAULT" && -n "$MCP_PORT_DEFAULT" ]] || MCP_PORT_DEFAULT=$((APP_PORT + 2))
MCP_HOST="${MCP_HOST:-$(unit_env MCP_HOST)}"
# 이중화면 상대 서버의 nginx 도 이 MCP 에 붙어야 한다 — 로컬에만 열면 절반의 요청이 502 다.
[[ -n "$HA_ROLE" ]] && MCP_HOST="${MCP_HOST:-0.0.0.0}"; MCP_HOST="${MCP_HOST:-127.0.0.1}"
MCP_PORT="${MCP_PORT:-$(unit_env MCP_PORT)}";  MCP_PORT="${MCP_PORT:-$MCP_PORT_DEFAULT}"
MCP_API_BASE="${MCP_API_BASE:-$(unit_env PLATFORM_API_BASE)}"
MCP_API_BASE="${MCP_API_BASE:-http://127.0.0.1:$APP_PORT}"
# 받을 Host(쉼표구분) — 적은 호스트는 그 Origin(http(s)://<호스트>)도 받는다(server.py
# `transport_security`). 비우면 비-localhost 바인딩 시 검사를 끈다(사내망). 포털 nginx 의
# `<slug>-mcp` 라우트로 받으면 포털 호스트 · 게이트웨이가 부르는 `<서버>:<MCP 포트>` 를 적는다.
# Origin 만 다른 곳은 MCP_ALLOWED_ORIGINS. 둘 다 위처럼 기억된다.
MCP_ALLOWED_HOSTS="${MCP_ALLOWED_HOSTS:-$(unit_env MCP_ALLOWED_HOSTS)}"
MCP_ALLOWED_ORIGINS="${MCP_ALLOWED_ORIGINS:-$(unit_env MCP_ALLOWED_ORIGINS)}"
# 우리 nginx(LB_MODE=local)는 Host 를 그대로 넘기므로 공개 호스트명이 허용 목록에 있어야 한다.
# 메인 서버의 nginx 가 무엇을 넘기는지는 모르므로 그때는 비워 둔다(0.0.0.0 이면 보호를 끈다 — 사내망).
[[ "$HA_ROLE" != "" && "$LB_MODE" == "local" && -z "$MCP_ALLOWED_HOSTS" ]] && MCP_ALLOWED_HOSTS="$PUBLIC_HOST,$WEB_VIP,$SELF_IP,$PEER_IP"

# ───────────────────────── 포트가 겹치지 않나 ─────────────────────────
# 한 서버에 쌍둥이를 여럿 얹는다. 앱 포트는 사람이 정하고 **MCP 는 앱 포트 +2 로 딸려 온다** —
# 그래서 두 번째 플랫폼이 앞 플랫폼의 MCP 포트를 앱 포트로 고르면(8040 · 8042) 조용히 겹친다.
# 늦게 뜨는 쪽이 「주소가 이미 사용 중」 으로 죽고, 그 사실은 systemd 로그에만 남는다.
#
# **물어보지 않고 막는다** — 이미 설치된 인스턴스의 기록(그리고 그 MCP 유닛)을 보고 겹치면
# 멈춘다. 10 씩 벌리라는 안내만으로는 몇 달 뒤 다른 사람이 그 규칙을 모른다.
other_mcp_port() {  # $1=slug — 그 인스턴스의 MCP 포트(유닛 > 기록 > 앱 포트 +2)
    local slug="$1" unit="/etc/systemd/system/${slug}-mcp.service" got=""
    [[ -f "$unit" ]] && got="$(sed -n 's|^Environment=MCP_PORT=||p' "$unit" | tail -n1)"
    [[ -z "$got" ]] && got="$(instance_conf_get "$slug" MCP_PORT)"
    local app; app="$(instance_conf_get "$slug" APP_PORT)"
    [[ -z "$got" && -n "$app" ]] && got=$((app + 2))
    printf '%s' "$got"
}

# 이 서버에 이미 있는 인스턴스들 **다음 10 자리** — 설치 마법사가 기본값으로 보여 준다.
free_port() {
    local file slug taken=0 got="$APP_PORT_DEFAULT"
    for file in "$INSTANCES_DIR"/*.conf; do
        [[ -f "$file" ]] || continue
        slug="$(basename "$file" .conf)"
        [[ "$slug" == "$APP_SLUG" ]] && continue
        taken="$(instance_conf_get "$slug" APP_PORT)"
        [[ -n "$taken" && "$taken" -ge "$got" ]] && got=$((taken + 10))
    done
    printf '%s' "$got"
}

# 화면에 찍을 호스트 — 바인딩이 `0.0.0.0` 이면 그것은 주소가 아니다.
mcp_shown_host() {
    case "$MCP_HOST" in
        0.0.0.0|"::"|"") printf '%s' "${SELF_IP:-${PUBLIC_HOST:-이-서버}}" ;;
        *) printf '%s' "$MCP_HOST" ;;
    esac
}

# ───────────────────────── 그래프 사본 (4단계 — 설치마다 Neo4j 무료판) ─────────────────────────
# SP 를 밤마다 통째로 실은 읽기용 Neo4j — **이 설치의 앱만** 127.0.0.1 의 bolt 포트로 붙는다(HTTP 는 끈다).
# 무료판의 「사용자 DB 하나」 는 프로세스마다라 설치마다 하나씩 띄운다. 데이터는 이 서버(로컬)의
# $INSTALL_DIR/graphdb — 이중화면 두 서버가 각자 싣는다. 백업하지 않는다(다시 싣는다).
# 포트는 **앱 포트 +3**(MCP 가 +2). 메모리는 작게 시작한다 — 큰 DB 면 GRAPHDB_HEAP · GRAPHDB_PAGECACHE 를
# 올려 update(기록에 남는다). 끄기: GRAPHDB_ENABLED=0.
GRAPHDB_ENABLED="${GRAPHDB_ENABLED:-$(instance_conf_get "$APP_SLUG" GRAPHDB_ENABLED)}"; GRAPHDB_ENABLED="${GRAPHDB_ENABLED:-1}"
GRAPHDB_PORT="${GRAPHDB_PORT:-$(instance_conf_get "$APP_SLUG" GRAPHDB_PORT)}"; GRAPHDB_PORT="${GRAPHDB_PORT:-$((APP_PORT + 3))}"
GRAPHDB_HEAP="${GRAPHDB_HEAP:-$(instance_conf_get "$APP_SLUG" GRAPHDB_HEAP)}"; GRAPHDB_HEAP="${GRAPHDB_HEAP:-2g}"
GRAPHDB_PAGECACHE="${GRAPHDB_PAGECACHE:-$(instance_conf_get "$APP_SLUG" GRAPHDB_PAGECACHE)}"; GRAPHDB_PAGECACHE="${GRAPHDB_PAGECACHE:-2g}"
GRAPHDB_HOST_DIR="$INSTALL_DIR/graphdb"
# ── SPARQL 사본(ADR 0070 — Oxigraph, 디스크에 세운 RDF 저장소) — 서비스가 따로 없다: 밤 타이머가
# 쉬는 쪽 폴더에 싣고 `active` 를 바꿔 끼우면, 웹이 다음 질의부터 그것을 읽는다(웹 유닛에 읽기 전용으로
# 건다). 데이터는 이 서버의 $INSTALL_DIR/rdfstore(이중화면 두 서버가 각자). 끄기: RDFSTORE_ENABLED=0.
RDFSTORE_ENABLED="${RDFSTORE_ENABLED:-$(instance_conf_get "$APP_SLUG" RDFSTORE_ENABLED)}"; RDFSTORE_ENABLED="${RDFSTORE_ENABLED:-1}"
RDFSTORE_HOST_DIR="$INSTALL_DIR/rdfstore"
# ── 밤 작업 자리표 — **서버 하나에 하나**(설치 모두가 함께 쓴다). 무거운 밤 일(그래프 사본 · SPARQL 사본
# 다시 싣기)은 빈 자리를 잡은 것만 돌고 나머지는 기다린다(nightly-slot.sh) — 시각을 나눠 두면 데이터가
# 커지는 날 겹친다. 자리 수 = 동시에 도는 수. 서버 설정(/etc/platform-nightly.conf)에 남는다.
NIGHTLY_CONF="$ETC/etc/platform-nightly.conf"
NIGHTLY_DIR="${NIGHTLY_DIR:-$ETC/var/lib/platform-nightly}"
NIGHTLY_SLOTS="${NIGHTLY_SLOTS:-$( [[ -f "$NIGHTLY_CONF" ]] && sed -n 's|^SLOTS=||p' "$NIGHTLY_CONF" | tail -n1 || true)}"
NIGHTLY_SLOTS="${NIGHTLY_SLOTS:-2}"
# 그 인스턴스의 그래프 사본 포트(기록 > 앱 포트 +3)
other_graphdb_port() {  # $1=slug
    local got app
    got="$(instance_conf_get "$1" GRAPHDB_PORT)"
    app="$(instance_conf_get "$1" APP_PORT)"
    [[ -z "$got" && -n "$app" ]] && got=$((app + 3))
    printf '%s' "$got"
}

check_port_clash() {
    local file slug oapp omcp ograph mine
    for file in "$INSTANCES_DIR"/*.conf; do
        [[ -f "$file" ]] || continue
        slug="$(basename "$file" .conf)"
        [[ "$slug" == "$APP_SLUG" ]] && continue
        oapp="$(instance_conf_get "$slug" APP_PORT)"
        omcp="$(other_mcp_port "$slug")"
        ograph="$(other_graphdb_port "$slug")"
        for mine in "$APP_PORT:앱" "$MCP_PORT:MCP" "$GRAPHDB_PORT:그래프 사본"; do
            local port="${mine%%:*}" what="${mine##*:}"
            if [[ -n "$oapp" && "$port" == "$oapp" ]] || [[ -n "$omcp" && "$port" == "$omcp" ]] \
                || [[ -n "$ograph" && "$port" == "$ograph" ]]; then
                err "$APP_SLUG 의 $what 포트 $port 가 이미 설치된 $slug 와 겹칩니다" \
                    "($slug: 앱 ${oapp:-?} · MCP ${omcp:-?} · 그래프 사본 ${ograph:-?})." \
                    "MCP 는 앱 포트 +2, 그래프 사본은 +3 으로 딸려 옵니다 — 앱 포트를 10 이상 벌려 주세요:" \
                    "sudo APP_SLUG=$APP_SLUG APP_PORT=<다른 포트> ./deploy.sh update"
            fi
        done
    done
    [[ "$APP_PORT" == "$MCP_PORT" ]] && err "앱 포트와 MCP 포트가 같습니다($APP_PORT) — MCP_PORT 를 다시 주세요."
    return 0
}
check_port_clash

# ───────────────────────── 조각들 ─────────────────────────
# apptainer 는 **우분투 기본 저장소에 없다** — 공식 PPA 에만 있다. `apt-get install apptainer`
# 를 바로 부르면 새 서버에서 「Unable to locate package」 로 멈추고, set -e 라 그 뒤의 준비가
# 통째로 안 된다. CI(`.github/actions/apptainer`)가 까는 길과 같은 길로 간다.
APPTAINER_PPA="ppa:apptainer/ppa"
APPTAINER_DOCS="https://apptainer.org/docs/admin/main/installation.html"
APPTAINER_DEBS="https://github.com/apptainer/apptainer/releases"
OS_RELEASE="${OS_RELEASE:-/etc/os-release}"

# **source 하지 않는다** — os-release 의 VERSION 이 번들 버전(VERSION)을 덮는다.
os_id() { sed -n 's/^ID=//p' "$OS_RELEASE" 2>/dev/null | tr -d '"'; }

ensure_apptainer() {
    if command -v apptainer >/dev/null 2>&1; then
        info "apptainer 가 이미 있습니다: $(apptainer --version 2>/dev/null || echo '?')"
        return 0
    fi
    # **번들에 동봉한 .deb 가 1순위.** 폐쇄망 서버는 PPA 에 못 닿아 사람이 .deb 를 구해 와야 했다
    # (첫 서버 설치 때 실제로 겪었다). build_bundle.sh 가 빌드 머신(PPA 있음 · 운영과 같은
    # 우분투 24.04/amd64)에서 apptainer 와 최소 서버에 없을 수 있는 의존성을 받아 둔다.
    local debs="${HERE:-.}/apptainer_debs"
    if compgen -G "$debs/*.deb" >/dev/null; then
        info "apptainer 설치 (번들 동봉 .deb)"
        # apt 가 닿으면 나머지 의존성까지 함께 풀고, 완전 차단이면 dpkg 로 바로.
        if apt-get install -y "$debs"/*.deb 2>/dev/null \
            || { dpkg -i "$debs"/*.deb 2>/dev/null && { apt-get install -y -f 2>/dev/null || true; }; }; then
            if command -v apptainer >/dev/null 2>&1; then
                info "apptainer 설치: $(apptainer --version 2>/dev/null || echo '?')"
                return 0
            fi
        fi
        warn "동봉 .deb 로는 설치되지 않았습니다 — 저장소 · PPA 를 차례로 시도합니다."
    fi
    # 이미 닿는 저장소(사내 미러 등)에 있으면 그것을 쓴다 — PPA 를 굳이 더하지 않는다.
    if apt-cache policy apptainer 2>/dev/null | grep -q 'Candidate: [0-9]'; then
        info "apptainer 설치 (이미 닿는 저장소에서)"
        apt-get install -y --no-install-recommends apptainer
        return 0
    fi
    if [[ "$(os_id)" != "ubuntu" ]]; then
        err "apt 에서 apptainer 를 찾을 수 없고 우분투가 아니라 PPA 를 쓸 수 없습니다. $APPTAINER_DOCS 대로 먼저 설치하고 'sudo ./deploy.sh prepare' 를 다시 돌리세요 — 이미 만든 DB·폴더는 그대로 둡니다."
    fi
    info "apptainer 공식 PPA 추가: $APPTAINER_PPA"
    if ! { apt-get install -y --no-install-recommends software-properties-common \
            && add-apt-repository -y "$APPTAINER_PPA" \
            && apt-get update; }; then
        err "PPA 를 추가하지 못했습니다 — 서버가 ppa.launchpadcontent.net 에 닿지 않는 것 같습니다(폐쇄망·프록시). 이 번들에는 apptainer_debs/ 가 없습니다 — 새 릴리스 번들(.deb 동봉)을 쓰거나, 닿는 PC 에서 apptainer .deb 를 받아($APPTAINER_DEBS) 옮기고 'sudo apt install ./apptainer_*.deb' 로 설치한 뒤 'sudo ./deploy.sh prepare' 를 다시 돌리세요 — 이미 만든 DB·폴더는 그대로 둡니다."
    fi
    apt-get install -y --no-install-recommends apptainer \
        || err "PPA 를 더했는데 apptainer 를 설치하지 못했습니다 — 위의 apt 출력을 확인하세요."
    info "apptainer 설치: $(apptainer --version 2>/dev/null || echo '?')"
}

ensure_dirs() {
    info "설치 폴더 준비: $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo " · 공용 $DATA_DIR" )"
    # **운영 데이터는 SIF 밖이다.** 이미지가 통째로 교체돼도 살아남아야 한다.
    as_op mkdir -p "$INSTALL_DIR" "$LOG_HOST_DIR"
    if [[ -n "$DATA_DIR" ]]; then
        [[ -d "$(dirname "$DATA_DIR")" ]] || err "공용 폴더가 없습니다: $(dirname "$DATA_DIR") — /data 가 마운트됐는지 확인하세요"
        mkdir -p "$DATA_DIR" "$FILESTORE_HOST_DIR" "$BACKUP_HOST_DIR" "$DATA_DIR/tls" "$DATA_DIR/db"
        chown "$OPERATOR:$OPERATOR" "$DATA_DIR" "$FILESTORE_HOST_DIR" "$BACKUP_HOST_DIR"
    else
        as_op mkdir -p "$FILESTORE_HOST_DIR"
    fi
    instance_save
    ha_save
}

generate_env_if_missing() {
    # **있으면 손대지 않는다.** 여기에 JWT 비밀키가 있어서, 덮으면 전원이 다시
    # 로그인한다. 그리고 그것은 배포가 할 일이 아니다.
    [[ -f "$ENV_FILE" ]] && { info ".env 가 이미 있습니다($ENV_FILE) — 그대로 둡니다."; return 0; }
    [[ -f "$HERE/.env.example" ]] || err ".env.example 이 스크립트 옆에 없습니다 ($HERE)"
    # 비밀번호는 **주 DB** 에서 돌린다. 대기 서버(읽기 전용)에서는 할 수 없다 — 이중화의 두 번째
    # 서버는 공용 폴더의 .env 를 그대로 쓰므로 여기 올 일이 없다. 왔다면 순서가 틀린 것이다.
    if pg_in_recovery; then
        if [[ -n "$DATA_DIR" ]]; then
            err "이 서버의 DB 는 대기입니다. .env 는 주 서버에서 install 할 때 $ENV_FILE 에 만들어집니다 — 주 서버에서 먼저 install"
        else
            err "이 서버의 DB 는 대기입니다. 공용 폴더(DATA_DIR)가 없으니 주 서버의 .env 를 그대로 복사해 두세요:
  scp <주 서버>:$INSTALL_DIR/.env $ENV_FILE   (JWT 비밀 · DB 주소가 두 서버에서 같아야 합니다)"
        fi
    fi

    local pw secret
    pw="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
    secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"

    info ".env 생성 (난수 비밀키 + DB 비밀번호)"
    # **DB 비밀번호를 여기서 돌린다.** 그래야 .env 와 Postgres 역할이 반드시
    # 같은 값을 갖는다 — 따로 두면 언제 어긋났는지 알 방법이 없다.
    sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
ALTER USER "$DB_USER" WITH PASSWORD '$pw';
SQL

    sed -e "s|REPLACE_WITH_RANDOM_48_CHAR_SECRET|$secret|" \
        -e "s|REPLACE_DB_USER|$DB_USER|" \
        -e "s|REPLACE_DB_PASSWORD|$pw|" \
        -e "s|REPLACE_DB_NAME|$DB_NAME|" \
        -e "s|@localhost:5432/|@$DB_HOST:5432/|" \
        -e "s|^PORT=.*|PORT=$APP_PORT|" \
        -e "s|^APP_SLUG=.*|APP_SLUG=$APP_SLUG|" \
        -e "s|^APP_NAME=.*|APP_NAME=$(sed_escape "$APP_NAME")|" \
        -e "s|^APP_TAGLINE=.*|APP_TAGLINE=$(sed_escape "$APP_TAGLINE")|" \
        -e "s|^EXTENSIONS=.*|EXTENSIONS=$EXTENSIONS|" \
        "$HERE/.env.example" > "$ENV_FILE"
    if [[ -n "$BACKUP_HOST_DIR" ]]; then
        # 컨테이너 안에서 보이는 경로다 — 유닛이 $BACKUP_HOST_DIR 를 /data/backup 에 건다.
        sed -i -e "s|^# BACKUP_DIR=.*|BACKUP_DIR=/data/backup|" "$ENV_FILE"
    fi
    if [[ -n "$HA_ROLE" ]]; then
        # 프록시 뒤 · 경로 접두어. nginx 가 /<slug>/ 를 떼고 넘기고, 앱은 화면 · 쿠키 · API 주소를
        # 이 접두어 아래로 맞춘다. 쿠키의 Secure 는 요청이 https 인지 보고 앱이 스스로 붙인다 —
        # 여기서 강제로 켜면 메인 서버 없이 IP 로 확인하는 동안 새로고침마다 로그인 화면이다.
        cat >> "$ENV_FILE" <<EOF

# --- 이중화 · 프록시 뒤 (deploy.sh 가 넣었다) ---
# https://$PUBLIC_HOST/$APP_SLUG/ — nginx 가 접두어를 떼고 넘긴다. 화면 · 쿠키 · API 가 이 아래로 맞춰진다.
PUBLIC_PATH=/$APP_SLUG
# X-Forwarded-* 를 믿는다 — 프록시(nginx) 뒤에서만 켠다.
TRUST_PROXY=true
EOF
    fi
    chown "$OPERATOR:$OPERATOR" "$ENV_FILE"
    # 비밀키가 들어 있다. 남이 읽을 이유가 없다.
    chmod 600 "$ENV_FILE"
    warn "$ENV_FILE 를 만들었습니다 — 공개 전에 CORS·백업 경로를 확인하세요."
}

# 이름 · 설명은 배포로 바꿀 수 있다 — `sudo APP_NAME=… ./deploy.sh update`.
# **확장은 화면에서 켠다**(시스템 관리자 › 서버 › 「확장 모듈」). 여기 EXTENSIONS 는
# 아직 아무도 켜고 끈 적 없는 확장의 기본값일 뿐이다.
# **slug 만은 못 바꾼다** — DB · 쿠키 · 토큰 · 유닛 이름이 전부 거기서 나왔다.
sync_env_identity() {
    [[ -f "$ENV_FILE" ]] || return 0
    local current; current="$(sed -n 's|^APP_SLUG=||p' "$ENV_FILE" | tail -n1)"
    if [[ -n "$current" && "$current" != "$APP_SLUG" ]]; then
        err ".env 의 APP_SLUG 는 $current 인데 지금은 $APP_SLUG 입니다 — slug 는 설치 뒤 바꿀 수 없습니다 (다른 인스턴스면 APP_SLUG=$current 로)"
    fi
    local key value
    for key in APP_SLUG APP_NAME APP_TAGLINE EXTENSIONS; do
        value="${!key}"
        if grep -q "^$key=" "$ENV_FILE"; then
            sed -i "s|^$key=.*|$key=$(sed_escape "$value")|" "$ENV_FILE"
        else
            printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
        fi
    done
}

# ───────────────────────── HWAX 포털에 붙이기 (ADR 0028) ─────────────────────────
# `sudo PORTAL_JWKS_URL=… PORTAL_LAUNCH_URL=… ./deploy.sh update` — **env 로 준 것만 `.env` 에 적는다.**
# 안 주면 `.env` 그대로다(손으로 고친 값을 다음 update 가 지우지 않는다). 빈 값을 주면(`PORTAL_JWKS_URL=`)
# 비운다 — 끄는 길이다. 설치 기록(/etc/platform-instances)에 두지 않는 까닭: `.env` 는 update 가 덮지 않고
# 이중화의 두 서버가 함께 쓰는 한 벌(DATA_DIR)인데 기록은 서버마다라, 기록에서 옮겨 적으면 한쪽 서버의
# update 가 그 서버의 기록으로 다른 쪽이 적은 값을 덮는다.
# 게이트웨이 위임의 허용 주소(`HEAX_SSO_ALLOWED_IPS`)도 같은 길이다. **비밀(`HEAX_SSO_SECRET`)은 env 로 받지
# 않는다** — 아래 info 가 값을 찍고 셸 기록에 남는다. 비밀은 `hwax-request` 가 만들어 `.env` 에만 적는다.
PORTAL_ENV_KEYS=(PORTAL_JWKS_URL PORTAL_LAUNCH_URL PORTAL_AUDIENCE PORTAL_ISSUER HEAX_SSO_ALLOWED_IPS)

# $1=키 $2=값 — 활성 줄이 있으면 바꾸고, 주석 선언(`# KEY=`, 예시 파일의 것)이 있으면 그 줄을 살리고, 없으면
# 덧붙인다(끝에 개행이 없는 파일이면 먼저 개행 — 안 그러면 앞 줄과 한 줄이 된다).
env_file_set() {
    local key="$1" value
    value="$(sed_escape "$2")"
    if grep -q "^$key=" "$ENV_FILE"; then
        sed -i "s|^$key=.*|$key=$value|" "$ENV_FILE"
    elif grep -qE "^#[[:space:]]*$key=" "$ENV_FILE"; then
        sed -i -E "0,/^#[[:space:]]*$key=.*/s||$key=$value|" "$ENV_FILE"
    else
        if [[ -s "$ENV_FILE" && -n "$(tail -c1 "$ENV_FILE")" ]]; then printf '\n' >> "$ENV_FILE"; fi
        printf '%s=%s\n' "$key" "$2" >> "$ENV_FILE"
    fi
}

sync_env_portal() {
    [[ -f "$ENV_FILE" ]] || return 0
    local key given=0
    for key in "${PORTAL_ENV_KEYS[@]}"; do
        [[ -v "$key" ]] || continue
        env_file_set "$key" "${!key}"
        given=1
        info ".env: $key=${!key:-(비움)}"
    done
    [[ $given -eq 1 ]] || return 0
    [[ -n "$(sed -n 's|^PORTAL_JWKS_URL=||p' "$ENV_FILE" | tail -n1)" ]] || return 0
    # 포털 nginx 는 /<id>/ 를 벗겨 넘긴다 — 접두어가 없으면 로그인 뒤 돌아갈 곳이 포털의 첫 화면이 되고
    # 쿠키 path 도 어긋난다. 이미 적힌 값은 건드리지 않는다(포털 id 를 slug 와 다르게 지은 설치).
    if ! grep -q '^PUBLIC_PATH=' "$ENV_FILE"; then
        env_file_set PUBLIC_PATH "/$APP_SLUG"
        info ".env: PUBLIC_PATH=/$APP_SLUG — 포털의 id 가 slug 와 다르면 .env 에서 /<id> 로 고친다"
    fi
    if ! grep -q '^TRUST_PROXY=' "$ENV_FILE"; then
        env_file_set TRUST_PROXY true
        info ".env: TRUST_PROXY=true — 포털 nginx 뒤라 https 판정(쿠키 Secure) · 접속 주소를 그쪽에서 받는다"
    fi
}

# ───────────────────────── HWAX 포털 연동 요청서 (ADR 0028) ─────────────────────────
# `sudo APP_SLUG=<slug> ./deploy.sh hwax-request` — 요청서 틀(저장소 `docs/[참고] HWAX포탈_연동_요청서.md`, 번들에서는
# 이 옆의 `HWAX-연동요청서.template.md`)을 **이 설치의 값**(slug · 이름 · 포트 · 접두)으로 채워
# `$INSTALL_DIR/HWAX-연동요청서.md` 에 쓴다. 같은 코드의 인스턴스가 여럿이라(같은 서버쌍에 함께 뜬다) 손으로
# 고쳐 쓰면 한 장에 다른 인스턴스의 포트가 남는다 — 그 한 줄이 포털의 라우트가 된다.
#
# 게이트웨이 위임 비밀(`HEAX_SSO_SECRET`)이 `.env` 에 없으면 여기서 만든다(있으면 그대로 — 이미 포털에 전한 값을
# 바꾸면 그 순간 위임이 전부 401 이다). **비밀과 내부 주소는 요청서에 쓰지 않는다** — 그 파일은 메일 · 메신저로
# 돈다. 둘 다 담당에게 따로 전한다(화면에 읽는 길만 찍는다).
HWAX_REQUEST_TEMPLATE="HWAX-연동요청서.template.md"

hwax_request_template() {
    local bundled="$HERE/$HWAX_REQUEST_TEMPLATE" repo="$HERE/../docs/[참고] HWAX포탈_연동_요청서.md"
    if [[ -f "$bundled" ]]; then printf '%s' "$bundled"
    elif [[ -f "$repo" ]]; then printf '%s' "$repo"
    else err "요청서 틀이 없습니다 — $bundled (릴리스 번들에서 실행하세요)"; fi
}

env_file_get() { sed -n "s|^$1=||p" "$ENV_FILE" | tail -n1; }

cmd_hwax_request() {
    [[ -f "$ENV_FILE" ]] || err ".env 가 없습니다($ENV_FILE) — 이 인스턴스를 먼저 install 하세요"
    [[ -d "$INSTALL_DIR" ]] || err "설치 폴더가 없습니다($INSTALL_DIR) — 이 인스턴스를 먼저 install 하세요"
    local template out tmp prefix tagline made=0
    template="$(hwax_request_template)"
    out="$INSTALL_DIR/HWAX-연동요청서.md"
    # 게이트웨이의 env 접두 — 환경변수 이름이라 대문자 · 밑줄(slug 에는 하이픈이 없지만 규칙대로).
    prefix="$(printf '%s' "$APP_SLUG" | tr 'a-z-' 'A-Z_')"
    tagline="${APP_TAGLINE:-(한 줄 소개 — 포털 담당과 정한다)}"

    if [[ -z "$(env_file_get HEAX_SSO_SECRET)" ]]; then
        local secret
        secret="$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets; print(secrets.token_hex(32))')"
        [[ "$secret" =~ ^[0-9a-f]{64}$ ]] || err "위임 비밀을 만들지 못했습니다(openssl · python3)"
        env_file_set HEAX_SSO_SECRET "$secret"
        unset secret
        made=1
    fi

    tmp="$out.tmp"
    # 틀 설명 상자는 뺀다 · 연달아 빈 줄은 하나로(`cat -s`).
    sed -e '/<!-- 틀: 시작 -->/,/<!-- 틀: 끝 -->/d' \
        -e "s|{{ID}}|$APP_SLUG|g" \
        -e "s|{{NAME}}|$(sed_escape "$APP_NAME")|g" \
        -e "s|{{TAGLINE}}|$(sed_escape "$tagline")|g" \
        -e "s|{{APP_PORT}}|$APP_PORT|g" \
        -e "s|{{MCP_PORT}}|$MCP_PORT|g" \
        -e "s|{{PREFIX}}|$prefix|g" \
        -e "s|{{DATE}}|$(date +%F)|g" \
        -e "s|{{VERSION}}|$(sed_escape "$VERSION")|g" \
        "$template" | cat -s > "$tmp"
    if grep -n '{{[A-Z_]*}}' "$tmp" >&2; then
        rm -f "$tmp"
        err "요청서 틀에 채우지 못한 자리가 있습니다(위) — 틀과 deploy.sh 의 자리 목록이 어긋났습니다"
    fi
    mv "$tmp" "$out"
    chmod 644 "$out"
    [[ $EUID -eq 0 ]] && { chown "$OPERATOR:$OPERATOR" "$out" 2>/dev/null || true; }

    info "요청서: $out"
    echo "    $APP_NAME ($APP_SLUG) · 앱 :$APP_PORT · MCP :$MCP_PORT · 게이트웨이 접두 $prefix — 포털 담당에게 이 파일을 보냅니다."
    echo
    echo "  따로 전할 것(파일에 없다):"
    case "$HA_ROLE" in
        master) echo "    · 서버 주소 — A(주, 이 서버) ${SELF_IP:-?} · B(대기) ${PEER_IP:-?}" ;;
        backup) echo "    · 서버 주소 — A(주) ${PEER_IP:-?} · B(대기, 이 서버) ${SELF_IP:-?}" ;;
        *)      echo "    · 서버 주소 — 이 서버 ${SELF_IP:-?} (단독)" ;;
    esac
    echo "    · 위임 비밀 — sudo grep '^HEAX_SSO_SECRET=' $ENV_FILE   (안전한 길로 — 메신저 평문 말고)"
    if [[ $made -eq 1 ]]; then
        echo
        warn "위임 비밀을 새로 만들어 $ENV_FILE 에 적었습니다 — 앱이 읽게 다시 띄우세요:"
        echo "    sudo APP_SLUG=$APP_SLUG ./deploy.sh restart${HA_ROLE:+   (이중화면 다른 서버에서도)}"
    fi
    # 게이트웨이 · 포털 nginx(`<slug>-mcp` 라우트)가 우리 MCP 를 부르려면 — 바인딩 · 받을 Host.
    # 포털 nginx 는 Host 에 포털 호스트를 싣는다 — 받을 Host 에 없으면 421(Origin 은 403)이고,
    # 그때 포털은 중계를 따로 두어야 한다. 받을 Host 에 포털 호스트 · 게이트웨이가 부르는 서버
    # 주소를 적으면 그 Origin 까지 받는다(server.py `transport_security`).
    local portal_host want
    portal_host="$(env_file_get PORTAL_LAUNCH_URL)"; portal_host="${portal_host#*://}"; portal_host="${portal_host%%/*}"
    want="${portal_host:-<포털 호스트>},${SELF_IP:-<A 주소>}:$MCP_PORT${PEER_IP:+,$PEER_IP:$MCP_PORT}"
    if [[ "$MCP_ENABLED" != "1" ]]; then
        warn "MCP 가 꺼져 있습니다(MCP_ENABLED=$MCP_ENABLED) — 게이트웨이가 붙을 MCP 가 없습니다."
    elif [[ "$MCP_HOST" == "127.0.0.1" || "$MCP_HOST" == "localhost" || "$MCP_HOST" == "::1" ]]; then
        warn "MCP 가 이 서버 안에만 열려 있습니다(MCP_HOST=$MCP_HOST) — 게이트웨이 · 포털 nginx 가 못 닿습니다:"
        echo "    sudo APP_SLUG=$APP_SLUG MCP_HOST=0.0.0.0 MCP_ALLOWED_HOSTS=$want ./deploy.sh update"
    elif [[ -z "$MCP_ALLOWED_HOSTS" ]]; then
        info "MCP 의 Host · Origin 검사가 꺼져 있습니다(바깥에 열고 받을 Host 를 안 적음) — 포털 nginx 로도 붙습니다. 켜 두려면:"
        echo "    sudo APP_SLUG=$APP_SLUG MCP_ALLOWED_HOSTS=$want ./deploy.sh update"
    elif [[ -n "$portal_host" && ",${MCP_ALLOWED_HOSTS// /}," != *",$portal_host,"* ]]; then
        warn "받을 Host(MCP_ALLOWED_HOSTS)에 포털 호스트($portal_host)가 없습니다 — 포털 nginx 의 $APP_SLUG-mcp 라우트가 421 · 403 입니다:"
        echo "    지금: $MCP_ALLOWED_HOSTS"
        echo "    sudo APP_SLUG=$APP_SLUG MCP_ALLOWED_HOSTS=$MCP_ALLOWED_HOSTS,$portal_host ./deploy.sh update"
    else
        info "MCP 가 받을 Host: $MCP_ALLOWED_HOSTS — 게이트웨이가 부르는 서버 주소(포트까지, 예: <A 주소>:$MCP_PORT, B 도)가 있는지 봅니다(없으면 421)."
    fi
    if [[ -z "$(env_file_get PORTAL_JWKS_URL)" ]]; then
        echo
        info "포털 담당에게 JWKS 주소(요청서 4-2)를 받으면:"
        echo "    sudo APP_SLUG=$APP_SLUG PORTAL_JWKS_URL=<받은 주소> PORTAL_LAUNCH_URL=https://<포털 호스트>/launch/$APP_SLUG ./deploy.sh update"
    fi
    local path; path="$(env_file_get PUBLIC_PATH)"
    if [[ -n "$path" && "$path" != "/$APP_SLUG" ]]; then
        warn "PUBLIC_PATH=$path 가 slug 와 다릅니다 — 요청서는 포털 id 를 slug($APP_SLUG)로 적습니다(이름은 하나로 — 요청서 2절)."
    fi
}

place_sif() {
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
    info "app.sif 배치 → $INSTALL_DIR/app.sif"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/app.sif" "$INSTALL_DIR/app.sif"
}

# 컨테이너 안에서 한 번 실행. **웹 서비스와 같은 SIF·같은 .env 를 쓴다** —
# 다른 파이썬으로 마이그레이션을 돌리면 그 둘이 다른 스키마를 볼 수 있다. `SIF=<경로>` 를 주면
# 그 이미지로(update 가 갈아 끼우기 전에 새 이미지로 DB 를 미리 본다).
in_container() {
    local backup_bind=()
    [[ -n "$BACKUP_HOST_DIR" ]] && backup_bind=(--bind "$BACKUP_HOST_DIR:/data/backup")
    as_op apptainer exec \
        --bind "$ENV_FILE:/opt/app/backend/.env:ro" \
        --bind "$FILESTORE_HOST_DIR:/data/filestore" \
        --bind "$LOG_HOST_DIR:/data/logs" \
        ${backup_bind[@]+"${backup_bind[@]}"} \
        "${SIF:-$INSTALL_DIR/app.sif}" "$@"
}

run_migrations() {
    info "마이그레이션 적용"
    in_container sh -c 'cd /opt/app/backend && /opt/app/venv/bin/python -m alembic upgrade head'
}

# ───────────────────────── update 의 안전장치 ─────────────────────────
# update 는 서비스를 내린 뒤 SIF 를 갈고 마이그레이션한다. 예전에는 그 사이에서 실패하면(옛 번들 폴더에서
# 쳐 DB 가 더 앞섬 · 디스크가 참) **서비스가 내려간 채** 멈췄고, 옛 번들에서 치면 DB 구조가 같을 때
# 「갱신 완료」 라며 조용히 판이 내려갔다(2026-11-08 점검). 그래서
#   1) 내리기 **전에** — 지금 깔린 판을 읽어 판이 내려가면 멈추고(ALLOW_DOWNGRADE=1 이면 통과), 새 SIF 를
#      옆(app.sif.new)에 놓고, 그 이미지가 지금 DB 의 리비전을 아는지 본다. 여기서 실패하면 서비스는
#      그대로 돈다.
#   2) 내린 **뒤에** 실패하면 — 직전 SIF 로 되돌리고 다시 켠다(`update_rollback`). 마이그레이션은 한
#      트랜잭션이라 실패했으면 DB 는 그대로다.
#   3) 내리기 **전에** — 이번 갱신의 마이그레이션을 **지금 DB 부터** 세어 보이고(서버는 판을 건너뛰어 온다),
#      데이터를 지우는 것이 있으면 최근 백업을 보이고 묻는다(`update_migration_notice`).
#   4) 내리기 **전에** — 이 설치의 타이머(동기화 · 지표 · 백업 · 그래프 사본 · SPARQL 사본)를 멈추고, 도는 것이
#      있으면 끝나기를 기다린다(`update_pause_timers` · `update_wait_jobs`). 03:00 백업의 pg_dump 가 표마다
#      AccessShareLock 을 쥔 채 돌면 마이그레이션의 ALTER TABLE 이 그 뒤에서 서비스를 내린 채 기다렸다(2026-11-28
#      점검). 마이그레이션도 잠금을 60초까지만 기다린다(`migrations/env.py` 의 lock_timeout) — 넘으면 실패해 2) 로.
#      멈춘 타이머는 **끝나는 모든 길에서** 되살린다(`update_on_exit` — 성공 · 실패 · Ctrl-C · SIGTERM · ssh 끊김).
#   5) 다시 켠 뒤 **준비됨(/api/health/ready)이 설 때까지** 되돌리기를 쥔다. 예전에는 켜자마자 덫을 풀고
#      `health_check || true` 라, 기동하다 죽는 판 · 503 인 판도 「[OK] 갱신 완료」 를 찍고 내려간 채 남았다.
UPDATE_DOWN=0          # 서비스를 내렸고 아직 준비됨을 못 봤다
UPDATE_FROM=""         # 지금 깔린 판(update_preflight 가 읽는다)
UPDATE_PREV_MOVED=0    # 직전 SIF 를 app.sif.prev 로 옮겼다
UPDATE_MIGRATIONS=""   # 이번 갱신의 마이그레이션 수(update_migration_notice) — 모르면 빈 값
UPDATE_MIGRATED=0      # 마이그레이션을 적용했다(되돌려도 DB 는 새 구조)
UPDATE_PAUSED_TIMERS=()  # update 가 멈춘 타이머(다시 켤 것)

# 지금 깔린 판 — 깔린 SIF 가 들고 있는 BUILD_INFO(`/api/health` 의 version 과 같다). 앱이 꺼져 있어도 읽는다.
installed_version() {
    [[ -f "$INSTALL_DIR/app.sif" ]] || return 0
    as_op apptainer exec "$INSTALL_DIR/app.sif" sed -n 's|^version=||p' /opt/app/BUILD_INFO.txt \
        2>/dev/null | tail -n1 || true
}

# 판이 내려가나 — $1 지금 판, $2 번들 판(`sort -V`). 같으면 다시 까는 것이고, 모르면 막지 않는다.
is_downgrade() {
    [[ -n "$1" && -n "$2" && "$1" != "$2" ]] || return 1
    [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n1)" == "$1" ]]
}

# 새 판이 **뜨지 않을** 비밀이면 내리기 전에 멈춘다 — 서비스는 그대로 돈다. 앱의 기동 검사
# (`main.py _guard_production_secrets`)와 같은 규칙: 기본값 · 예시의 자리표(`REPLACE_…`)는 공개 저장소에
# 있어 누구나 아는 값이라 막고, 짧은 값(32자 미만)은 경고만 한다. 예전에는 내리고 마이그레이션한 **뒤에**
# 앱이 뜨지 않아서야 알았다(되돌리기는 되지만 그동안 서비스가 내려가 있다). 이미지가 APP_ENV 를
# production 으로 덮으므로 .env 의 APP_ENV 는 안 본다.
update_check_secrets() {
    local jwt sso
    jwt="$(env_file_get JWT_SECRET | tr -d '\r')"
    sso="$(env_file_get HEAX_SSO_SECRET | tr -d '\r')"
    if [[ "$jwt" == dev-only-insecure-secret-change-me || "${jwt^^}" == REPLACE_* ]]; then
        err "JWT_SECRET 이 기본값 · 예시의 자리표입니다 — 이 값으로는 앱이 뜨지 않습니다. 서비스는 그대로 돌고 있습니다. $ENV_FILE 에 난수(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')를 넣고 다시 update 하세요(바꾸면 전원이 다시 로그인합니다)."
    fi
    if [[ "${sso^^}" == REPLACE_* ]]; then
        err "HEAX_SSO_SECRET 이 예시의 자리표입니다 — 이 값으로는 앱이 뜨지 않습니다. 서비스는 그대로 돌고 있습니다. openssl rand -hex 32 로 만들어 포털 담당에게 전하거나, 게이트웨이 위임을 안 쓰면 그 줄을 비우고 다시 update 하세요."
    fi
    (( ${#jwt} >= 32 )) || warn "JWT_SECRET 이 ${#jwt}자 — 앱은 뜨지만 32자 이상을 권합니다(바꾸면 전원이 다시 로그인합니다)."
    [[ -z "$sso" || ${#sso} -ge 32 ]] || warn "HEAX_SSO_SECRET 이 ${#sso}자 — 앱은 뜨지만 32자 이상을 권합니다(openssl rand -hex 32, 포털 담당과 함께 바꿉니다)."
}

update_preflight() {
    UPDATE_FROM="$(installed_version)"
    if is_downgrade "$UPDATE_FROM" "$VERSION"; then
        [[ "${ALLOW_DOWNGRADE:-0}" == "1" ]] || err "판이 내려갑니다: 지금 $UPDATE_FROM → 이 번들 $VERSION — 옛 번들 폴더에서 친 것 아닌가요? 서비스는 그대로 돌고 있습니다. 정말 내리려면: sudo ALLOW_DOWNGRADE=1 APP_SLUG=$APP_SLUG ./deploy.sh update (DB 는 내려가지 않는다 — 그사이 DB 구조가 바뀌었으면 아래 확인에서 멈춘다)"
        warn "판을 내립니다: $UPDATE_FROM → $VERSION (ALLOW_DOWNGRADE=1)"
    fi
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
    info "새 SIF 를 옆에 놓기 → $INSTALL_DIR/app.sif.new (서비스는 돌고 있다)"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/app.sif" "$INSTALL_DIR/app.sif.new"
    info "새 판($VERSION)이 지금 DB 를 아는지 확인"
    local said
    if ! said="$(SIF="$INSTALL_DIR/app.sif.new" in_container sh -c \
        'cd /opt/app/backend && /opt/app/venv/bin/python -m alembic current' 2>&1)"; then
        rm -f "$INSTALL_DIR/app.sif.new"
        err "이 번들($VERSION)로는 지금 DB 를 열 수 없습니다 — 서비스는 그대로 돌고 있습니다. DB 가 이 번들보다 앞선 판으로 올라가 있으면 그 판의 번들 폴더에서 치세요. 마지막 줄: $(printf '%s\n' "$said" | tail -n1)"
    fi
    update_migration_notice "$(printf '%s\n' "$said" | grep -oE '^[0-9]{4}_[A-Za-z0-9_]+' | tail -n1 || true)"
}

# 최근 DB 백업 — `backup.sh` 의 덤프(`<BACKUP_DIR>/db/db-<시각>.dump`). 모르면 그렇다고 말한다.
latest_backup() {
    local dir="${BACKUP_HOST_DIR:-}" last=""
    if [[ -z "$dir" || ! -d "$dir/db" ]]; then
        echo "백업 폴더를 모릅니다(.env 의 BACKUP_DIR) — 먼저 sudo ./backup.sh"
        return 0
    fi
    last="$(find "$dir/db" -maxdepth 1 -name 'db-*.dump' -printf '%f\n' 2>/dev/null | sort | tail -n1 || true)"
    if [[ -n "$last" ]]; then echo "$dir/db/$last"; else echo "없습니다 — 먼저 sudo ./backup.sh"; fi
}

# **이번 갱신이 DB 를 어떻게 바꾸나** — 새 이미지 안의 `release_notes.py pending` 이 지금 DB 리비전($1)부터
# 끝까지를 센다. 번들의 CHANGES.md 는 앞 릴리스와 견준 것이라 판을 건너뛴 서버에는 모자란다. 데이터를 지우는
# 마이그레이션(표 · 칸 지우기)이 있으면 되돌려도 그 값은 안 돌아오므로, 최근 백업을 보이고 **서비스를 내리기
# 전에** 묻는다 — 터미널이 아니면 CONFIRM_DROPS=1 일 때만 지나간다. 셀 수 없으면 막지 않는다.
update_migration_notice() {
    local current="$1" said="" first="" count drops
    if [[ -z "$current" ]]; then
        warn "지금 DB 의 리비전을 읽지 못해 이번 갱신의 마이그레이션을 세지 않습니다"
        return 0
    fi
    if ! said="$(SIF="$INSTALL_DIR/app.sif.new" in_container /opt/app/venv/bin/python \
        /opt/app/backend/scripts/release_notes.py pending --from "$current" 2>&1)"; then
        warn "이번 갱신의 마이그레이션을 세지 못했습니다 — 그대로 갑니다: $(printf '%s\n' "$said" | tail -n1)"
        return 0
    fi
    # 셈 줄을 **찾는다** — apptainer 의 경고가 앞에 섞일 수 있다(stderr 도 함께 받으므로).
    first="$(printf '%s\n' "$said" | grep -m1 -E '^pending=[0-9]+ drops=[0-9]+$' || true)"
    if [[ ! "$first" =~ ^pending=([0-9]+)\ drops=([0-9]+)$ ]]; then
        warn "이번 갱신의 마이그레이션을 읽지 못했습니다 — 그대로 갑니다: $(printf '%s\n' "$said" | tail -n1)"
        return 0
    fi
    count="${BASH_REMATCH[1]}"
    drops="${BASH_REMATCH[2]}"
    UPDATE_MIGRATIONS="$count"
    if (( count == 0 )); then
        info "DB 마이그레이션: 없음 — 이번 갱신은 DB 구조를 안 바꿉니다(지금 $current)"
        return 0
    fi
    info "DB 마이그레이션 ${count}개(지금 $current 부터) — 다시 켜기 전에 적용합니다. 그 뒤 앞 판 이미지로 되돌려도 DB 는 새 구조 그대로입니다:"
    printf '%s\n' "$said" | sed -n '/^pending=/,$p' | sed -n '2,$p'
    (( drops == 0 )) && return 0
    warn "데이터를 지우는 마이그레이션이 ${drops}개 있습니다(위의 ⚠) — 되돌려도 지운 값은 돌아오지 않습니다. 이중화면 두 대를 잇달아 올리세요(README 8.2)."
    warn "최근 백업: $(latest_backup)"
    if [[ "${CONFIRM_DROPS:-0}" == "1" ]]; then
        warn "CONFIRM_DROPS=1 — 묻지 않고 갑니다"
        return 0
    fi
    if [[ -t 0 ]]; then
        local answer=""
        read -r -p "백업을 확인했고 계속합니다 — 서비스를 내리고 적용할까요? [y/N] " answer || true
        [[ "$answer" == "y" || "$answer" == "Y" ]] && return 0
    fi
    rm -f "$INSTALL_DIR/app.sif.new"
    err "갱신을 멈췄습니다 — 서비스는 그대로 돌고 있습니다. 백업을 확인한 뒤 다시 치세요. 묻지 않고 가려면: sudo CONFIRM_DROPS=1 APP_SLUG=$APP_SLUG ./deploy.sh update"
}

# 이 설치의 주기 일 — 타이머로 도는 oneshot 서비스(이름 = <이름>.service · <이름>.timer).
update_timer_names() {
    printf '%s\n' "$SYNC_SERVICE_NAME" "$METRICS_SERVICE_NAME" "$BACKUP_SERVICE_NAME" \
        "$GRAPHCOPY_SERVICE_NAME" "$RDFCOPY_SERVICE_NAME"
}

# 켜져 있는 타이머를 멈추고 기억한다 — 다시 켠 뒤(되돌린 뒤에도) `update_resume_timers` 가 되살린다.
update_pause_timers() {
    local one
    UPDATE_PAUSED_TIMERS=()
    while read -r one; do
        [[ -n "$one" ]] || continue
        [[ "$(systemctl is-active "$one.timer" 2>/dev/null || true)" == "active" ]] || continue
        systemctl stop "$one.timer" && UPDATE_PAUSED_TIMERS+=("$one")
    done < <(update_timer_names)
    if (( ${#UPDATE_PAUSED_TIMERS[@]} )); then
        info "타이머를 잠시 멈춤(다시 켠 뒤 되살린다): ${UPDATE_PAUSED_TIMERS[*]}"
    fi
    return 0
}

# 멈춘 타이머를 되살린다 — **그사이 끈(disable) 것은 켜지 않는다**(setup_* 가 설정을 따라 끈 것이다).
update_resume_timers() {
    local one
    for one in ${UPDATE_PAUSED_TIMERS[@]+"${UPDATE_PAUSED_TIMERS[@]}"}; do
        [[ "$(systemctl is-enabled "$one.timer" 2>/dev/null || true)" == "enabled" ]] || continue
        systemctl start "$one.timer" 2>/dev/null \
            || warn "$one.timer 를 다시 켜지 못했습니다 — sudo systemctl start $one.timer"
    done
    UPDATE_PAUSED_TIMERS=()
    return 0
}

# 주기 일이 **지금 돌고 있으면** 끝나기를 기다린다(UPDATE_WAIT_SECONDS, 기본 300초) — 마이그레이션이 없으면
# 안 기다린다(잠그는 문장이 없다). 끝나지 않으면 타이머를 되살리고 **내리기 전에** 멈춘다(서비스는 그대로).
update_wait_jobs() {
    [[ "$UPDATE_MIGRATIONS" == "0" ]] && return 0
    local limit="${UPDATE_WAIT_SECONDS:-300}" waited=0 one state busy=()
    while :; do
        busy=()
        while read -r one; do
            [[ -n "$one" ]] || continue
            state="$(systemctl is-active "$one.service" 2>/dev/null || true)"
            [[ "$state" == "active" || "$state" == "activating" || "$state" == "reloading" ]] && busy+=("$one")
        done < <(update_timer_names)
        (( ${#busy[@]} )) || return 0
        if (( waited >= limit )); then
            update_resume_timers
            rm -f "$INSTALL_DIR/app.sif.new"
            err "지금 ${busy[*]} 이(가) 돌고 있습니다(${limit}초 기다림) — DB 를 쥔 채로는 마이그레이션이 잠금을 기다리다 멈춥니다. 서비스는 그대로 돌고 있습니다. 끝난 뒤 다시 치거나, 멈춘 뒤 치세요: sudo systemctl stop ${busy[*]/%/.service}  (더 기다리려면 sudo UPDATE_WAIT_SECONDS=<초> ./deploy.sh update)"
        fi
        (( waited == 0 )) && info "도는 일이 끝나기를 기다립니다(최대 ${limit}초): ${busy[*]}"
        sleep 5
        waited=$((waited + 5))
    done
}

# 직전 SIF 를 남기고 새 SIF 로 간다. **같은 판을 다시 까는 것이면 app.sif.prev 를 덮지 않는다** —
# 연달아 두 번 쳐도 그 앞 판으로 되돌릴 자리가 남는다.
swap_sif() {
    if [[ -f "$INSTALL_DIR/app.sif" && ( -z "$UPDATE_FROM" || "$UPDATE_FROM" != "$VERSION" ) ]]; then
        info "직전 SIF 보관 → app.sif.prev"
        mv -f "$INSTALL_DIR/app.sif" "$INSTALL_DIR/app.sif.prev"
        UPDATE_PREV_MOVED=1
    fi
    mv -f "$INSTALL_DIR/app.sif.new" "$INSTALL_DIR/app.sif"
}

# 서비스를 내린 뒤 실패하면(EXIT 덫) — 직전 SIF 로 되돌리고 다시 켠다. 성공한 뒤에는 아무것도 안 한다.
update_rollback() {
    local code="${1:-$?}"  # update_on_exit 가 넘긴다 — 덫으로 바로 불리면 $?
    [[ $UPDATE_DOWN -eq 1 && $code -ne 0 ]] || return 0
    UPDATE_DOWN=0
    warn "갱신이 서비스를 내린 뒤 실패했습니다 — 직전 판${UPDATE_FROM:+($UPDATE_FROM)}으로 되돌리고 다시 켭니다"
    if [[ $UPDATE_PREV_MOVED -eq 1 && -f "$INSTALL_DIR/app.sif.prev" ]]; then
        mv -f "$INSTALL_DIR/app.sif.prev" "$INSTALL_DIR/app.sif"
    fi
    rm -f "$INSTALL_DIR/app.sif.new"
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true  # 새 판이 떠 있었으면(준비됨을 못 봤다) 내린다
    systemctl start "$SERVICE_NAME" || warn "$SERVICE_NAME 을 다시 켜지 못했습니다 — journalctl -u $SERVICE_NAME -n 50"
    systemctl start "$WORKER_SERVICE_NAME" 2>/dev/null || true
    update_resume_timers
    health_check >/dev/null || warn "되돌린 판도 아직 준비되지 않았습니다 — sudo ./deploy.sh status · journalctl -u $SERVICE_NAME -n 50"
    if (( UPDATE_MIGRATED )); then
        warn "되돌렸습니다. **마이그레이션은 적용된 채입니다** — 옛 판이 새 DB 구조 위에서 돕니다(칸 · 표를 더한 것은 대개 괜찮다). 위의 오류를 고친 뒤 다시 update 하세요. 데이터를 지우는 마이그레이션이 있었으면 README 3절(되돌리기)을 보세요."
    else
        warn "되돌렸습니다. 마이그레이션은 한 트랜잭션이라 실패했으면 DB 는 그대로입니다 — 위의 오류를 고친 뒤 다시 update 하세요. 「lock timeout」 으로 멈췄으면 다른 접속(백업의 pg_dump · 긴 작업 · 이중화의 상대 서버)이 표를 쥐고 있던 것입니다 — 그것이 끝난 뒤 다시 치세요."
    fi
    exit "$code"
}

# update 가 끝나는 **모든 길**(성공 · 실패 · Ctrl-C · SIGTERM · ssh 끊김)에서 — 서비스를 내린 뒤 실패했으면
# 되돌리고(update_rollback), 어느 길이든 멈춘 타이머를 되살린다. 예전에는 타이머를 멈춘 뒤 되돌리기 덫을 걸기
# 전에(도는 백업을 기다리는 300초 · 워커가 하던 작업을 끝내는 2분) 끊기거나, 덫을 푼 뒤 setup_* 에서 실패하면
# 타이머가 멈춘 채(켜 둠은 그대로) 남아 밤 백업이 다음 update · 재부팅까지 안 돌았다(2026-11-28 검토).
# 덫 안에서는 멈추지 않는다(set +e) — ssh 가 끊겨 글을 못 찍어도 되살리기는 끝까지 간다.
update_on_exit() {
    local code=$?
    set +e
    trap - INT TERM HUP
    update_rollback "$code"
    update_resume_timers
    exit "$code"
}

# 덫을 건다 — 타이머를 멈추기 **전에.** 신호는 exit 로 바꿔 EXIT 덫이 돌게 한다(130 · 143 · 129).
update_arm_exit() {
    trap update_on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
}

# **임시 파일 상한을 앱이 요청마다 걸 수 있게 한다**(ADR 0048). 정렬 · 해시가 디스크로 넘어간 임시 파일에
# 상한이 없으면 무거운 질의 하나가 디스크를 다 채워 DB 가 멈춘다. 그 설정(temp_file_limit)은 superuser 만
# 바꾸므로 앱 계정에 권한을 준다(PostgreSQL 15 부터). 권한이 없으면 앱은 상한 없이 돈다(서버 설정을 따른다) —
# 그래서 실패해도 멈추지 않는다. 대기 서버는 건너뛴다(주에서 준 것이 복제로 넘어온다). 멱등하다.
grant_temp_limit() {
    pg_in_recovery && return 0
    local version
    version="$(sudo -u postgres psql -X -tAqc 'SHOW server_version_num' 2>/dev/null)" || version=""
    if [[ -z "$version" ]]; then
        warn "이 서버의 PostgreSQL 에 붙지 못해 임시 파일 상한 권한을 건너뜁니다(DB 가 다른 서버면 그 서버에서: GRANT SET ON PARAMETER temp_file_limit TO \"$DB_USER\")"
        return 0
    fi
    if (( version < 150000 )); then
        warn "PostgreSQL 15 아래라 앱이 임시 파일 상한을 걸 수 없습니다 — 서버 전체 값은 sudo ./deploy.sh pg-tune 이 권합니다"
        return 0
    fi
    if sudo -u postgres psql -X -qc "GRANT SET ON PARAMETER temp_file_limit TO \"$DB_USER\"" >/dev/null; then
        info "임시 파일 상한 권한: $DB_USER (읽기 요청마다 READ_TEMP_LIMIT, 기본 5GB)"
    else
        warn "임시 파일 상한 권한을 주지 못했습니다 — 앱은 상한 없이 돕니다"
    fi
}

# ───────────────────────── 뜻으로 찾기의 바탕(ADR 0050) ─────────────────────────
# **pgvector** — 임베딩(글의 뜻을 숫자 1,024개로 적은 것)을 DB 에 담고 가까운 것을 찾는 확장. pg_trgm 과 달리
# 「신뢰된 확장」 이 아니라 superuser 만 만든다 — 그래서 마이그레이션이 아니라 여기서 postgres 계정으로 만든다.
#
# **이 판은 갖추기만 한다 — 못 갖춰도 갱신은 끝난다.** 그것을 쓰는 표가 아직 없어서다. 서버 화면의 「뜻으로
# 찾기」 가 무엇이 빠졌는지 말하고, 고친 뒤 `sudo ./deploy.sh pgvector` 로 이것만 다시. 그래서 스크립트로 도는
# 갱신도, 이중화의 갱신 순서(B 먼저 — 대기는 못 만든다)도 사람 손 없이 지나간다: A 의 갱신이 만들고 복제로 온다.
# 쓰는 표가 드는 판부터는 없으면 서비스를 내리기 전에 멈춘다(ADR 0050 「다음」).
#
# `extensions` 스키마에 둔다 — 앱의 표(public)와 섞이지 않고, 시험이 public 을 통째로 지웠다 세워도 남는다.
# 앱은 `extensions.vector` 로 적는다(search_path 에 기대지 않는다 — 복구한 DB 에는 그 설정이 따라오지 않는다).
VECTOR_SQL="SET client_min_messages = warning;
CREATE SCHEMA IF NOT EXISTS extensions;
GRANT USAGE ON SCHEMA extensions TO PUBLIC;
DO \$\$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        CREATE EXTENSION vector SCHEMA extensions;
    ELSIF (SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'vector') <> 'extensions' THEN
        ALTER EXTENSION vector SET SCHEMA extensions;
    END IF;
END \$\$;
ALTER EXTENSION vector UPDATE;"
PG_SHARE="${PG_SHARE:-/usr/share/postgresql}"

# apt 는 **묻지 않게** — 스크립트로 도는 갱신에서 needrestart 의 「어느 서비스를 다시 띄울까」 창이 기다리면
# 갱신이 거기서 멈춘다. 다른 서비스를 다시 띄우지도 않는다(그것이 이 서버의 PostgreSQL 일 수 있다).
apt_quiet() { DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 apt-get "$@"; }

# 패키지 — **대기 서버에도 깐다.** 확장은 복제로 오지만 그것을 읽는 라이브러리는 서버마다 있어야 하고,
# 승격하는 날 없으면 그 표를 못 읽는다. 번들의 .deb(빌드 머신 = 운영과 같은 우분투 24.04)가 1순위 —
# 폐쇄망에서도 되고 두 서버의 판이 같다. 없으면 apt.
ensure_vector_package() {  # $1=PostgreSQL 주 판(16)
    local major="$1" debs
    [[ -f "$PG_SHARE/$major/extension/vector.control" ]] && return 0
    info "pgvector 설치 (postgresql-$major-pgvector)"
    debs="$(compgen -G "${HERE:-.}/pgvector_debs/postgresql-$major-pgvector_*.deb" || true)"
    if [[ -n "$debs" ]]; then
        # apt 가 닿으면 의존성까지 함께 풀고, 완전 차단이면 dpkg 로 바로(의존성은 PostgreSQL 자신뿐이다).
        # shellcheck disable=SC2086
        apt_quiet install -y $debs 2>/dev/null || dpkg -i $debs 2>/dev/null || true
    fi
    [[ -f "$PG_SHARE/$major/extension/vector.control" ]] && return 0
    apt_quiet install -y --no-install-recommends "postgresql-$major-pgvector" && return 0
    warn "pgvector 를 깔지 못했습니다 — 저장소에 닿지 않고 번들에도 postgresql-$major-pgvector .deb 가 없습니다. 닿는 PC 에서 'apt-get download postgresql-$major-pgvector' 로 받아 옮겨 'sudo dpkg -i' 로 깐 뒤 sudo ./deploy.sh pgvector"
    return 1
}

ensure_vector() {
    local version major found
    version="$(sudo -u postgres psql -X -tAqc 'SHOW server_version_num' 2>/dev/null)" || version=""
    if [[ -z "$version" ]]; then
        warn "이 서버의 PostgreSQL 에 붙지 못해 pgvector 를 건너뜁니다 — DB 가 다른 서버면 그 서버에서 postgresql-<판>-pgvector 를 깔고: sudo -u postgres psql -d $DB_NAME -c 'CREATE SCHEMA IF NOT EXISTS extensions; GRANT USAGE ON SCHEMA extensions TO PUBLIC; CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions'"
        return 2   # 이 서버에서는 모른다 — 있는지는 마이그레이션이 본다(require_vector)
    fi
    major=$(( version / 10000 ))
    ensure_vector_package "$major" || return 1
    if pg_in_recovery; then
        # 대기는 만들 수 없다 — 주에서 만든 것이 복제로 온다. 아직 없으면 주 서버의 갱신이 만든다(B 먼저인
        # 이중화 갱신에서 B 가 여기 온다). 패키지는 깔았으니 그것으로 이 서버의 몫은 끝났다.
        found="$(sudo -u postgres psql -X -tAqd "$DB_NAME" -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'" 2>/dev/null)" || found=""
        if [[ -n "$found" ]]; then
            info "pgvector: $found (주 DB 에서 복제로 왔다)"
        else
            info "pgvector: 패키지만 — 확장은 주 서버의 갱신이 만들어 복제로 온다"
        fi
        return 0
    fi
    if ! sudo -u postgres psql -X -v ON_ERROR_STOP=1 -q -d "$DB_NAME" -c "$VECTOR_SQL" >/dev/null; then
        warn "pgvector 확장을 만들지 못했습니다($DB_NAME) — 위의 psql 출력을 보세요"
        return 1
    fi
    found="$(sudo -u postgres psql -X -tAqd "$DB_NAME" -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'")"
    info "pgvector: $found (extensions 스키마 · $DB_NAME)"
}

# **이 판부터 pgvector 를 쓰는 표가 있다**(뜻으로 찾기, ADR 0052) — 마이그레이션 앞에서 못 갖추면 여기서 멈춘다.
# update 는 서비스를 **내리기 전에** 부른다 — 내린 뒤 마이그레이션에서 멈추면 서비스가 꺼진 채 남는다(여기서
# 멈추면 옛 판이 그대로 돈다). DB 가 다른 서버라 이 서버에서 모르면(2) 지나간다 — 없으면 마이그레이션이 할
# 일을 말하며 멈춘다. 대기 서버는 패키지만 깔면 된다(확장은 주에서 복제로 온다 — ensure_vector 가 0).
require_vector() {
    local rc=0
    ensure_vector || rc=$?
    case "$rc" in
        0) ;;
        2) warn "pgvector 를 이 서버에서 확인하지 못했습니다 — DB 서버에 확장이 있어야 합니다(없으면 마이그레이션이 할 일을 말하며 멈춥니다)" ;;
        *) err "pgvector 를 갖추지 못해 멈춥니다 — 이 판부터 뜻으로 찾기의 표가 확장을 씁니다(ADR 0052). 위의 경고대로 고친 뒤 같은 명령을 다시 실행하세요(갱신이면 옛 판이 그대로 돕니다)" ;;
    esac
}

# **임베딩 모델 — Ollama 의 bge-m3**(ADR 0050). 글을 뜻의 자리로 바꾸는 모델을 이 서버 안에서 돌린다 — 글이
# 서버 밖으로 나가지 않는다. Ollama 는 **서버에 하나**(127.0.0.1:11434)고 이 서버의 플랫폼들 · 다른 제품이
# 함께 쓴다 — 이미 있으면(다른 제품이 깐 것이라도) 판도 유닛도 건드리지 않는다. 앱 · 워커는 컨테이너 안에서
# 그 주소로 부른다(apptainer 는 호스트의 네트워크를 쓴다).
#
# **실패해도 배포를 멈추지 않는다** — 앱은 모델 없이도 돌고, 서버 화면의 「뜻으로 찾기」 가 무엇이 빠졌는지
# 말한다. 고친 뒤 `sudo ./deploy.sh ollama` 로 이것만 다시. 폐쇄망이면 인터넷 대신 임베딩 꾸러미
# (`build_ai_bundle.sh`)를 번들 안 `ai/` 에 풀거나 `AI_BUNDLE=<폴더>` 로 준다.
OLLAMA_VERSION="${OLLAMA_VERSION:-v0.30.10}"   # bge-m3 을 재 본 판(개발 PC) — 새로 깔 때만 쓴다
OLLAMA_PREFIX="${OLLAMA_PREFIX:-/usr/local}"   # 공식 설치와 같은 자리(bin/ollama · lib/ollama)
OLLAMA_UNIT="${OLLAMA_UNIT:-/etc/systemd/system/ollama.service}"
AI_BUNDLE="${AI_BUNDLE:-$HERE/ai}"
EMBEDDING_DIM=1024                              # 담는 칸의 차원 — app/shared/vectors.py 의 DIM

setup_embedding() {
    local backend url model port
    backend="$(env_file_get EMBEDDING_BACKEND)"; backend="${backend:-ollama}"
    if [[ "$backend" != "ollama" ]]; then
        info "임베딩: 끔(EMBEDDING_BACKEND=$backend) — Ollama 를 건너뜁니다"
        return 0
    fi
    url="$(env_file_get OLLAMA_BASE_URL)"; url="${url:-http://127.0.0.1:11434}"; url="${url%/}"
    model="$(env_file_get EMBEDDING_MODEL)"; model="${model:-bge-m3}"
    if [[ ! "$url" =~ ^http://(127\.0\.0\.1|localhost)(:([0-9]+))?$ ]]; then
        info "임베딩: 다른 서버의 Ollama($url) — 여기 깔지 않습니다"
        return 0
    fi
    port="${BASH_REMATCH[3]:-11434}"
    ensure_ollama "$url" "$port" || return 1
    ensure_ollama_model "$url" "$model" || return 1
    check_embedding "$url" "$model"
}

ollama_up() { curl -sf --max-time 5 "$1/api/version" >/dev/null 2>&1; }

ensure_ollama() {  # $1=주소 $2=포트
    local url="$1" port="$2" tmp group i
    if ! command -v ollama >/dev/null 2>&1 && [[ ! -x "$OLLAMA_PREFIX/bin/ollama" ]]; then
        if [[ -f "$AI_BUNDLE/ollama-linux-amd64.tgz" ]]; then
            info "Ollama 설치 (임베딩 꾸러미: $AI_BUNDLE)"
            tar -C "$OLLAMA_PREFIX" -xzf "$AI_BUNDLE/ollama-linux-amd64.tgz" || { warn "Ollama 를 풀지 못했습니다"; return 1; }
        else
            [[ "$(uname -m)" == "x86_64" ]] || { warn "Ollama 를 받을 수 없는 아키텍처입니다($(uname -m))"; return 1; }
            command -v zstd >/dev/null 2>&1 || apt_quiet install -y --no-install-recommends zstd >/dev/null 2>&1 \
                || { warn "Ollama 를 풀 zstd 가 없습니다 — 폐쇄망이면 임베딩 꾸러미를 ai/ 에 푸세요(build_ai_bundle.sh)"; return 1; }
            tmp="$(mktemp -d /var/tmp/ollama.XXXXXX)"
            info "Ollama $OLLAMA_VERSION 받는 중 (약 1.4GB · 풀면 약 2GB)"
            # 진행 막대는 사람이 볼 때만 — 스크립트의 기록에는 몇 MB 의 줄바꿈 없는 줄로 남는다.
            local quiet=(-sS)
            [[ -t 2 ]] && quiet=()
            if ! curl -fL --retry 3 ${quiet[@]+"${quiet[@]}"} -o "$tmp/ollama.tar.zst" \
                    "https://github.com/ollama/ollama/releases/download/$OLLAMA_VERSION/ollama-linux-amd64.tar.zst" \
                    || ! zstd -dc "$tmp/ollama.tar.zst" | tar -C "$OLLAMA_PREFIX" -x; then
                rm -rf "$tmp"
                warn "Ollama 를 받지 못했습니다(github.com) — 폐쇄망이면 임베딩 꾸러미를 ai/ 에 푸세요(build_ai_bundle.sh)"
                return 1
            fi
            rm -rf "$tmp"
        fi
    fi
    if ! systemctl cat ollama.service >/dev/null 2>&1; then
        id ollama >/dev/null 2>&1 || useradd -r -s /bin/false -U -m -d /usr/share/ollama ollama
        # GPU 장치(/dev/dri · /dev/nvidia*)를 읽는 그룹 — 없으면 CPU 로 돈다(느릴 뿐).
        for group in render video; do
            getent group "$group" >/dev/null && usermod -aG "$group" ollama
        done
        cat > "$OLLAMA_UNIT" <<UNIT
[Unit]
Description=Ollama — 임베딩 모델 서버 (deploy.sh 가 깔았다 · 이 서버의 플랫폼들이 함께 쓴다)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$OLLAMA_PREFIX/bin/ollama serve
User=ollama
Group=ollama
# 이 서버 안에서만 — 앱 · 워커는 컨테이너 안에서 127.0.0.1 로 부른다.
Environment=OLLAMA_HOST=127.0.0.1:$port
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
        systemctl daemon-reload
        info "Ollama 유닛: $OLLAMA_UNIT"
    fi
    systemctl enable --now ollama >/dev/null 2>&1 || true
    for i in $(seq 1 30); do
        ollama_up "$url" && return 0
        sleep 1
    done
    warn "Ollama 가 $url 에서 답하지 않습니다 — sudo journalctl -u ollama"
    return 1
}

# 모델은 Ollama 의 저장소(유닛의 OLLAMA_MODELS, 없으면 ollama 계정 집의 .ollama/models)에 산다.
ollama_models_dir() {
    local dir home
    dir="$(systemctl show -p Environment ollama 2>/dev/null | tr ' ' '\n' | sed -n 's/^OLLAMA_MODELS=//p' | tail -n1)"
    if [[ -z "$dir" ]]; then
        home="$(getent passwd ollama | cut -d: -f6)"
        dir="${home:-/usr/share/ollama}/.ollama/models"
    fi
    printf '%s\n' "$dir"
}

ensure_ollama_model() {  # $1=주소 $2=모델
    local url="$1" model="$2" store
    curl -sf --max-time 10 "$url/api/show" -d "{\"model\":\"$model\"}" >/dev/null 2>&1 && return 0
    if [[ -d "$AI_BUNDLE/models/manifests" ]]; then
        store="$(ollama_models_dir)"
        info "임베딩 모델 $model — 꾸러미에서 ($store)"
        install -d -o ollama -g ollama "$store"
        cp -r "$AI_BUNDLE/models/." "$store/"
        chown -R ollama:ollama "$store"
    else
        info "임베딩 모델 $model 받는 중 (약 1.2GB)"
        curl -sf --max-time 3600 "$url/api/pull" -d "{\"model\":\"$model\",\"stream\":false}" >/dev/null \
            || { warn "모델 $model 을 받지 못했습니다(registry.ollama.ai) — 폐쇄망이면 임베딩 꾸러미를 ai/ 에 푸세요"; return 1; }
    fi
    curl -sf --max-time 10 "$url/api/show" -d "{\"model\":\"$model\"}" >/dev/null 2>&1 \
        || { warn "모델 $model 이 Ollama 에 안 보입니다"; return 1; }
}

# 한 번 바꿔 본다 — 차원이 담는 칸과 같은지까지. 처음 부르면 모델을 메모리에 올리느라 몇 초 걸린다.
check_embedding() {  # $1=주소 $2=모델
    local dims where="CPU"
    dims="$(curl -sf --max-time 300 "$1/api/embed" -d "{\"model\":\"$2\",\"input\":\"확인\"}" \
        | python3 -c 'import json, sys; print(len(json.load(sys.stdin)["embeddings"][0]))' 2>/dev/null)" || dims=""
    if [[ "$dims" != "$EMBEDDING_DIM" ]]; then
        warn "임베딩 모델이 답하지 않거나 차원이 다릅니다($2 → ${dims:-답 없음}, 담는 칸 $EMBEDDING_DIM)"
        return 1
    fi
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
        where="GPU — $(nvidia-smi -L | head -n1 | sed 's/ (UUID.*//')"
    fi
    info "임베딩: $2 · ${dims}차원 · $where"
}

# ── 리랭커 (ADR 0072) ──
# 뜻으로 찾은 후보를 **질문과 함께 읽고** 관련도를 매기는 모델(bge-reranker-v2-m3)을 llama.cpp 의 서버
# (`llama-server --reranking`)로 띄운다. Ollama 에는 리랭크 창구가 없다(v0.30.10 에서 404 확인). 서버에
# 하나(127.0.0.1:11436)고 이 서버의 플랫폼들이 함께 쓴다. GPU 가 보이면(nvidia-smi) CUDA 판, 아니면 CPU 판.
#
# **실패해도 배포를 멈추지 않는다** — 리랭커가 없으면 검색이 거리로만 고르고 서버 화면의 「리랭커」 가
# 말한다. 고친 뒤 `sudo ./deploy.sh rerank`. 실행 파일 · 모델은 **임베딩 꾸러미**(`build_ai_bundle.sh` 의
# `ai/rerank/`)에서만 온다 — 모델은 꾸러미를 만들 때 원본(BAAI 가중치)을 GGUF 로 바꿔 담는다.
RERANK_LLAMA_BUILD="${RERANK_LLAMA_BUILD:-b12024}"   # llama.cpp 판 — 리랭크를 재 본 판(2026-10-31)
RERANK_PREFIX="${RERANK_PREFIX:-/opt/sp-rerank}"
RERANK_UNIT="${RERANK_UNIT:-/etc/systemd/system/sp-rerank.service}"
RERANK_MODEL_FILE="bge-reranker-v2-m3-f16.gguf"
RERANK_ALIAS="bge-reranker-v2-m3"                   # 앱의 RERANK_MODEL 기본값과 같다
# 바르게 매기나 — 이 짝을 보내 **맞는 짝이 엉뚱한 짝보다 날 점수로 이만큼 높아야** 한다. 바른 모델은 13 쯤
# (2.09 · -10.99, 2026-11-14 실측 — GPU · CPU 같다). 변환에서 분류 머리가 빠진 모델은 점수가 다 0 근처라
# 「앞이 조금 크다」 로는 못 잡는다. build_ai_bundle.sh 도 이 둘을 읽어 꾸러미를 만들 때 한 번 매겨 본다.
RERANK_CHECK_BODY='{"query":"마이크 감도 시험","documents":["신뢰성 시험 규격 › 마이크 음질 시험\n상단과 하단 마이크의 감도를 잰다","회의실 예약 방법"]}'
RERANK_CHECK_MARGIN=5

setup_rerank() {
    local backend url port
    backend="$(env_file_get RERANK_BACKEND)"; backend="${backend:-llamacpp}"
    if [[ "$backend" != "llamacpp" ]]; then
        info "리랭커: 끔(RERANK_BACKEND=$backend) — 건너뜁니다"
        return 0
    fi
    url="$(env_file_get RERANK_URL)"; url="${url:-http://127.0.0.1:11436}"; url="${url%/}"
    if [[ ! "$url" =~ ^http://(127\.0\.0\.1|localhost)(:([0-9]+))?$ ]]; then
        info "리랭커: 다른 서버의 리랭커($url) — 여기 깔지 않습니다"
        return 0
    fi
    port="${BASH_REMATCH[3]:-11436}"
    ensure_rerank "$port" || return 1
    check_rerank "$url"
}

rerank_up() { curl -sf --max-time 5 "$1/health" >/dev/null 2>&1; }
rerank_gpu() { command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; }

ensure_rerank() {  # $1=포트
    local port="$1" src="$AI_BUNDLE/rerank" kind="cpu" dir want have sum group i
    rerank_gpu && kind="gpu"
    dir="$RERANK_PREFIX/$RERANK_LLAMA_BUILD-$kind"
    sum="$(sed -n "s/^\([0-9a-f]*\)  $RERANK_MODEL_FILE\$/\1/p" "$src/SHA256SUMS" 2>/dev/null || true)"
    want="$RERANK_LLAMA_BUILD $kind ${sum:-?}"
    have="$(cat "$RERANK_PREFIX/INSTALLED" 2>/dev/null || true)"
    # **꾸러미가 같으면 다시 풀지 않는다** — 판 · GPU/CPU · 모델 해시가 같으면 이미 깔린 것이다.
    if [[ -z "$sum" || "$have" != "$want" || ! -x "$dir/llama-server" \
            || ! -f "$RERANK_PREFIX/models/$RERANK_MODEL_FILE" ]]; then
        if [[ -z "$sum" || ! -f "$src/$RERANK_MODEL_FILE" ]]; then
            # 꾸러미가 없어도 이미 깔린 것이 있으면 그대로 쓴다(꾸러미는 서버를 세울 때만 옮긴다).
            local old_build old_kind
            read -r old_build old_kind _ <<<"$have"
            if [[ -z "$have" || ! -x "$RERANK_PREFIX/$old_build-$old_kind/llama-server" \
                    || ! -f "$RERANK_PREFIX/models/$RERANK_MODEL_FILE" ]]; then
                warn "리랭커 꾸러미가 없습니다($src) — 임베딩 꾸러미(build_ai_bundle.sh)를 번들 안 ai/ 에 푸세요"
                return 1
            fi
            kind="$old_kind"
            dir="$RERANK_PREFIX/$old_build-$old_kind"
            info "리랭커: 꾸러미가 없어 깔린 것($have)을 그대로 씁니다"
        else
            (cd "$src" && sha256sum -c --quiet SHA256SUMS) \
                || { warn "리랭커 꾸러미의 해시가 다릅니다($src/SHA256SUMS) — 꾸러미를 다시 옮기세요"; return 1; }
            info "리랭커 설치 — llama.cpp $RERANK_LLAMA_BUILD ($kind) · $RERANK_MODEL_FILE"
            rm -rf "$dir"
            install -d "$dir" "$RERANK_PREFIX/models"
            if [[ "$kind" == "gpu" ]]; then
                tar -C "$dir" --strip-components=1 -xzf "$src/llama-$RERANK_LLAMA_BUILD-bin-ubuntu-cuda-12.8-x64.tar.gz" \
                    && tar -C "$dir" --strip-components=1 -xzf "$src/cudart-llama-$RERANK_LLAMA_BUILD-bin-ubuntu-cuda-12.8-x64.tar.gz"
            else
                tar -C "$dir" --strip-components=1 -xzf "$src/llama-$RERANK_LLAMA_BUILD-bin-ubuntu-x64.tar.gz"
            fi || { warn "llama.cpp 를 풀지 못했습니다($src)"; return 1; }
            cp "$src/$RERANK_MODEL_FILE" "$RERANK_PREFIX/models/"
            printf '%s\n' "$want" > "$RERANK_PREFIX/INSTALLED"
        fi
    fi
    id sp-rerank >/dev/null 2>&1 || useradd -r -s /bin/false -U -M -d "$RERANK_PREFIX" sp-rerank
    # GPU 장치(/dev/nvidia*)를 읽는 그룹 — Ollama 와 같다.
    for group in render video; do
        getent group "$group" >/dev/null && usermod -aG "$group" sp-rerank
    done
    local gpu_flags=""
    [[ "$kind" == "gpu" ]] && gpu_flags=" -ngl 99"
    # 자리(슬롯) 넷 · 자리마다 4,096 토큰(-c 16384 / 4) — 앱이 글을 2,000자로 자른다(rerank.TEXT_MAX).
    # 리랭크는 한 글을 한 번에(-ub) 읽어야 해서 묶음 크기를 자리의 길이에 맞춘다.
    cat > "$RERANK_UNIT" <<UNIT
[Unit]
Description=리랭커 — $RERANK_ALIAS (llama.cpp $RERANK_LLAMA_BUILD $kind · deploy.sh 가 깔았다 · 이 서버의 플랫폼들이 함께 쓴다)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$dir/llama-server -m $RERANK_PREFIX/models/$RERANK_MODEL_FILE --reranking --alias $RERANK_ALIAS --host 127.0.0.1 --port $port -c 16384 --parallel 4 -b 4096 -ub 4096$gpu_flags
Environment=LD_LIBRARY_PATH=$dir
User=sp-rerank
Group=sp-rerank
Restart=always
RestartSec=3
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload
    systemctl enable sp-rerank >/dev/null 2>&1 || true
    systemctl restart sp-rerank
    info "리랭커 유닛: $RERANK_UNIT"
    for i in $(seq 1 60); do
        rerank_up "http://127.0.0.1:$port" && return 0
        sleep 1
    done
    warn "리랭커가 127.0.0.1:$port 에서 답하지 않습니다 — sudo journalctl -u sp-rerank"
    return 1
}

# 한 번 매겨 본다 — 맞는 짝이 높고 엉뚱한 짝이 낮은지, GPU 인지, 얼마나 걸리는지.
check_rerank() {  # $1=주소
    local answer where="CPU" kind
    answer="$(curl -sf --max-time 60 "$1/v1/rerank" -H 'Content-Type: application/json' \
        -d "$RERANK_CHECK_BODY" \
        | python3 -c 'import json, sys
scores = {one["index"]: one["relevance_score"] for one in json.load(sys.stdin)["results"]}
ok = scores[0] - scores[1] >= float(sys.argv[1])
print("ok" if ok else "flat", round(scores[0], 2), round(scores[1], 2))' "$RERANK_CHECK_MARGIN" 2>/dev/null)" \
        || answer=""
    if [[ "$answer" != ok* ]]; then
        warn "리랭커가 답하지 않거나 점수가 이상합니다(${answer:-답 없음}) — 맞는 짝이 엉뚱한 짝보다" \
            "날 점수로 $RERANK_CHECK_MARGIN 이상 높아야 합니다(바른 모델은 13 쯤)"
        return 1
    fi
    # 깔린 판으로 말한다 — GPU 가 있어도 꾸러미 없이 예전 CPU 판을 그대로 쓰는 서버가 있다.
    kind="$(awk '{print $2}' "$RERANK_PREFIX/INSTALLED" 2>/dev/null || true)"
    [[ "$kind" == "gpu" ]] && rerank_gpu && where="GPU — $(nvidia-smi -L | head -n1 | sed 's/ (UUID.*//')"
    info "리랭커: $RERANK_ALIAS · $where · 맞는 짝 ${answer#ok }(날 점수 · 앞이 맞는 짝)"
}

run_seed() {
    # 뿌리 부서와 관리자 계정. **이것 없이는 아무도 로그인할 수 없다** —
    # 가입은 승인이 필요한데 승인할 사람이 없기 때문이다. 멱등하다.
    info "설치 시드 (이미 있으면 건드리지 않음)"
    in_container sh -c 'cd /opt/app/backend && /opt/app/venv/bin/python scripts/seed_install.py'
}

# 깔린 SIF 의 판 — `cpu` · `gpu`(ADR 0067). 판을 적기 전의 SIF · SIF 가 없으면 cpu.
installed_variant() {
    local v=""
    if [[ -f "$INSTALL_DIR/app.sif" ]]; then
        v="$(as_op apptainer exec "$INSTALL_DIR/app.sif" sed -n 's|^variant=||p' /opt/app/BUILD_INFO.txt \
            2>/dev/null | tail -n1 || true)"
    fi
    echo "${v:-cpu}"
}

# 워커에 `--nv` 를 줄까 — GPU 판이고 서버에 NVIDIA 드라이버(nvidia-smi)가 보일 때만. GPU 판인데 드라이버가
# 없으면 말하고 뺀다 — 밤 그래프 계산은 CPU 로 돈다(GRAPH_CALC_ENGINE=auto). `gpu` 로 박아 두었으면 실패한다.
worker_nv() {
    [[ "$(installed_variant)" == "gpu" ]] || return 0
    if command -v nvidia-smi >/dev/null 2>&1; then
        echo "--nv"
    else
        warn "GPU 판 번들인데 이 서버에 NVIDIA 드라이버(nvidia-smi)가 안 보입니다 — 그래프 계산은 CPU 로 돕니다(GRAPH_CALC_ENGINE=auto)"
    fi
}

# 유닛 템플릿의 자리표시 — 세 유닛(앱 · 동기화 · 백업)이 같은 경로를 본다.
# 백업 폴더가 없으면 그 --bind 줄을 통째로 뺀다(apptainer 는 없는 원본을 거부한다).
render_unit_paths() {  # $1=template
    # 줄 끝의 '\' 가 다음 줄로 잇는다 — 빈 줄로 두면 거기서 명령이 끊기므로 줄을 아예 지운다.
    local backup_sed nv_sed='/^@@NV@@/d' rdf_sed='/^@@RDFSTORE_BIND@@/d'
    # SPARQL 사본 — 웹이 읽기 전용으로 건다(켠 설치만).
    if [[ "${RDFSTORE_ENABLED:-0}" == "1" && -n "${RDFSTORE_HOST_DIR:-}" ]]; then
        rdf_sed="s|^@@RDFSTORE_BIND@@.*|    --bind ${RDFSTORE_HOST_DIR}:/data/rdfstore:ro \\\\|"
    fi
    if [[ -n "$BACKUP_HOST_DIR" ]]; then
        backup_sed="s|^@@BACKUP_BIND@@.*|    --bind $BACKUP_HOST_DIR:/data/backup \\\\|"
    else
        backup_sed='/^@@BACKUP_BIND@@/d'
    fi
    # GPU 판의 워커만 — 틀에 `@@NV@@` 줄이 있을 때만 SIF 를 열어 본다(유닛마다 열면 느리다).
    if grep -q '^@@NV@@' "$1" && [[ -n "$(worker_nv)" ]]; then
        nv_sed="s|^@@NV@@.*|    --nv \\\\|"
    fi
    sed -e "s|@@USER@@|$OPERATOR|g" \
        -e "s|@@INSTALL_DIR@@|$INSTALL_DIR|g" \
        -e "s|@@APP_NAME@@|$APP_NAME|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        -e "s|@@ENV_FILE@@|$ENV_FILE|g" \
        -e "s|@@FILESTORE_DIR@@|$FILESTORE_HOST_DIR|g" \
        -e "s|@@LOG_DIR@@|$LOG_HOST_DIR|g" \
        -e "s|@@BACKUP_DIR@@|${BACKUP_HOST_DIR:-}|g" \
        -e "s|@@GRAPHDB_DIR@@|${GRAPHDB_HOST_DIR:-}|g" \
        -e "s|@@GRAPHDB_PORT@@|${GRAPHDB_PORT:-}|g" \
        -e "s|@@RDFSTORE_DIR@@|${RDFSTORE_HOST_DIR:-}|g" \
        -e "$backup_sed" \
        -e "$rdf_sed" \
        -e "$nv_sed" \
        "$1"
}

render_service_unit() {
    [[ -f "$HERE/app.service.template" ]] || err "app.service.template 이 $HERE 에 없습니다"
    info "systemd 유닛 렌더 → $SERVICE_UNIT"
    render_unit_paths "$HERE/app.service.template" > "$SERVICE_UNIT"
    chmod 644 "$SERVICE_UNIT"
    systemctl daemon-reload
}

# ── MCP 서버 (선택) — 별도 venv + systemd. 실패는 전부 비치명적(백엔드 배포 무관). ──
render_mcp_service_unit() {
    [[ -f "$HERE/mcp.service.template" ]] \
        || { warn "mcp.service.template 없음 — MCP 유닛 건너뜀"; return 1; }
    info "MCP systemd 유닛 렌더 → $MCP_SERVICE_UNIT"
    sed -e "s|@@USER@@|$OPERATOR|g" \
        -e "s|@@INSTALL_DIR@@|$INSTALL_DIR|g" \
        -e "s|@@APP_NAME@@|$APP_NAME|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        -e "s|@@API_BASE@@|$MCP_API_BASE|g" \
        -e "s|@@MCP_HOST@@|$MCP_HOST|g" \
        -e "s|@@MCP_PORT@@|$MCP_PORT|g" \
        -e "s|@@MCP_ALLOWED_HOSTS@@|$MCP_ALLOWED_HOSTS|g" \
        -e "s|@@MCP_ALLOWED_ORIGINS@@|$MCP_ALLOWED_ORIGINS|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        "$HERE/mcp.service.template" > "$MCP_SERVICE_UNIT"
    chmod 644 "$MCP_SERVICE_UNIT"
    systemctl daemon-reload
}

# MCP 서버를 돌릴 파이썬 — 번들의 휠이 맞는 판(`mcp_python`)이어야 한다(ADR 0113). 맞는 것이 없으면 빈 값.
# 옛 번들(그 값이 없음)은 예전처럼 python3.
mcp_python_bin() {
    local want; want="$(bundle mcp_python)"
    [[ -n "$want" ]] || { command -v python3 || true; return 0; }
    local one got
    for one in "python$want" python3; do
        command -v "$one" >/dev/null 2>&1 || continue
        got="$("$one" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
        [[ "$got" == "$want" ]] && { command -v "$one"; return 0; }
    done
    return 0
}

# 맞는 파이썬이 없을 때의 말 — prepare(미리) · setup_mcp(설치 때)가 같은 말을 한다.
mcp_python_hint() {
    local want; want="$(bundle mcp_python)"
    local have; have="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 없음)"
    echo "MCP 서버의 휠은 파이썬 $want 용인데 이 서버의 python3 는 $have 입니다 — MCP 만 빠집니다(앱 영향 없음)." \
         "python$want · python$want-venv 를 깔고 update 를 다시 돌린다(번들은 우분투 24.04 를 기준으로 만든다)."
}

setup_mcp() {
    [[ "$MCP_ENABLED" == "1" ]] || { info "MCP 비활성(MCP_ENABLED=0) — 건너뜀"; return 0; }
    [[ -d "$HERE/mcp_server" ]] || { warn "번들에 mcp_server/ 없음 — MCP 건너뜀"; return 0; }

    info "MCP 서버 설치 (별도 venv + systemd)"
    local md="$INSTALL_DIR/mcp_server"

    # 1) 소스 배치
    as_op mkdir -p "$md"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/server.py" "$md/server.py"
    # 사용 가이드 — get_guide 가 읽는 본문. server.py 옆 guide/ 에 있어야 한다.
    # 이게 빠지면 get_guide 가 "가이드를 읽을 수 없습니다" 를 돌려주고, AI 는
    # 도구 설명만으로 일하게 된다(치명적이진 않지만 품질이 떨어진다).
    if [[ -d "$HERE/mcp_server/guide" ]]; then
        as_op mkdir -p "$md/guide"
        as_op cp -r "$HERE/mcp_server/guide/." "$md/guide/"
    fi
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/requirements.txt" "$md/requirements.txt"
    local f
    for f in README.md requirements.lock VERSION; do
        [[ -f "$HERE/mcp_server/$f" ]] && install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/$f" "$md/$f" || true
    done
    # **잠금으로 깐다**(ADR 0113) — 판 · 해시까지 CI 가 시험한 그대로. 옛 번들(잠금 없음)은 범위로.
    local reqs=(-r "$md/requirements.txt")
    [[ -f "$HERE/mcp_server/requirements.lock" ]] && reqs=(--require-hashes -r "$md/requirements.lock")

    # 2) venv — 휠이 맞는 판의 파이썬으로. 있던 venv 의 판이 다르면(OS 를 올렸다 · 번들의 판이 바뀌었다)
    #    다시 만든다 — 그대로 두면 판이 안 맞는 휠을 깔다 실패한다.
    local py; py="$(mcp_python_bin)"
    if [[ -z "$py" ]]; then
        warn "$(mcp_python_hint)"; return 0
    fi
    local want; want="$("$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if [[ -x "$md/venv/bin/python" ]] \
        && [[ "$("$md/venv/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" != "$want" ]]; then
        info "MCP venv 의 파이썬 판이 $want 가 아니라 다시 만든다"
        as_op rm -rf "$md/venv"
    fi
    if [[ ! -x "$md/venv/bin/python" ]]; then
        info "MCP venv 생성: $md/venv (파이썬 $want)"
        if ! as_op "$py" -m venv "$md/venv"; then
            warn "$py -m venv 실패('python$want-venv' 설치 필요?) — MCP 미설치(백엔드 영향 없음)"; return 0
        fi
    fi

    # 3) 의존성 설치 — 동봉 휠 우선(오프라인), 없으면 온라인 시도
    local pip="$md/venv/bin/pip"
    if [[ -d "$HERE/mcp_server/wheels" ]]; then
        as_op rm -rf "$md/wheels"
        as_op cp -r "$HERE/mcp_server/wheels" "$md/wheels"   # 재실행 안전(중첩 방지)
        info "MCP 의존성 설치 (오프라인 휠)"
        if ! as_op "$pip" install -q --no-index --find-links "$md/wheels" "${reqs[@]}"; then
            warn "오프라인 휠 설치 실패 — MCP 미설치. 수동: cd $md && ./venv/bin/pip install --no-index --find-links wheels ${reqs[*]}"; return 0
        fi
    else
        info "MCP 의존성 설치 (온라인 pip — 휠 미동봉)"
        if ! as_op "$pip" install -q "${reqs[@]}"; then
            warn "pip 설치 실패(폐쇄망?). 백엔드 배포는 정상. 수동 설치 후 'systemctl restart $MCP_SERVICE_NAME'"; return 0
        fi
    fi

    # 4) 유닛 렌더 + 기동
    render_mcp_service_unit || return 0
    systemctl enable "$MCP_SERVICE_NAME" >/dev/null 2>&1 || true
    systemctl restart "$MCP_SERVICE_NAME" \
        || warn "MCP 서비스 기동 실패 — 'journalctl -u $MCP_SERVICE_NAME' 확인"
    # **사람이 칠 주소로 찍는다.** `0.0.0.0` 은 주소가 아니다 — 그대로 찍으면 그것을 복사해
    # 등록하고 안 붙는다. 그리고 앱 주소와 **다른 포트**라는 것을 여기서 한 번 말해 준다.
    info "MCP 서버: http://$(mcp_shown_host):$MCP_PORT/mcp  → 백엔드 $MCP_API_BASE"
    info "  (앱은 $APP_PORT, MCP 는 +2 다. 접두어(/$APP_SLUG)는 메인 서버 nginx 뒤에서만 붙는다)"
}

# ── 작업 워커 — 같은 SIF 재사용. **치명적이다**: 없으면 파일 가져오기가 안 돈다. ──
setup_worker() {
    [[ -f "$HERE/worker.service.template" ]] || err "worker.service.template 없음 — 번들이 깨졌습니다"
    local had_unit=0
    [[ -f "$WORKER_SERVICE_UNIT" ]] && had_unit=1
    info "작업 워커 렌더 → $WORKER_SERVICE_UNIT"
    render_unit_paths "$HERE/worker.service.template" > "$WORKER_SERVICE_UNIT"
    chmod 644 "$WORKER_SERVICE_UNIT"
    systemctl daemon-reload
    # **운영자가 꺼 둔(disable) 워커는 켜지 않는다**(ADR 0049). update 가 다시 켜면 끈 까닭(지도 계산이
    # 서버를 버겁게 했다 등)이 그대로 되살아난다(운영, 2026-11-02). 처음 설치(유닛이 없던 때)만 켠다.
    if (( had_unit )) && [[ "$(systemctl is-enabled "$WORKER_SERVICE_NAME" 2>/dev/null || true)" == "disabled" ]]; then
        warn "작업 워커($WORKER_SERVICE_NAME)는 꺼 둔 상태라 켜지 않습니다 — 다시 켜기: sudo systemctl enable --now $WORKER_SERVICE_NAME"
        return 0
    fi
    systemctl enable "$WORKER_SERVICE_NAME" >/dev/null 2>&1 || true
    systemctl restart "$WORKER_SERVICE_NAME" \
        || warn "작업 워커 기동 실패 — 'journalctl -u $WORKER_SERVICE_NAME' 확인. 파일 가져오기가 「대기」 에 머뭅니다"
}

# ── 동기화 타이머 — 같은 SIF 재사용, 별도 venv 없음. 비치명적. ──
setup_sync_timer() {
    [[ "$SYNC_ENABLED" == "1" ]] || { info "동기화 타이머 비활성(SYNC_ENABLED=0) — 건너뜀"; return 0; }
    [[ -f "$HERE/sync.service.template" && -f "$HERE/sync.timer.template" ]] \
        || { warn "sync.*.template 없음 — 동기화 타이머 건너뜀"; return 0; }
    info "동기화 타이머 렌더 → $SYNC_TIMER_UNIT"
    render_unit_paths "$HERE/sync.service.template" > "$SYNC_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" "$HERE/sync.timer.template" > "$SYNC_TIMER_UNIT"
    chmod 644 "$SYNC_SERVICE_UNIT" "$SYNC_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${SYNC_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "동기화 타이머 기동 실패 — 'systemctl status ${SYNC_SERVICE_NAME}.timer' 확인"
    info "동기화 타이머: 5분마다 차례가 된 데이터 소스를 돌립니다 (journalctl -u $SYNC_SERVICE_NAME)"
}

# ── 지표 타이머 — 매시간(:30) 차례가 된 지표를 작업으로 넣는다. 같은 SIF. 비치명적. ──
setup_metrics_timer() {
    [[ "$METRICS_ENABLED" == "1" ]] || { info "지표 타이머 비활성(METRICS_ENABLED=0) — 건너뜀"; return 0; }
    [[ -f "$HERE/metrics.service.template" && -f "$HERE/metrics.timer.template" ]] \
        || { warn "metrics.*.template 없음 — 지표 타이머 건너뜀"; return 0; }
    info "지표 타이머 렌더 → $METRICS_TIMER_UNIT"
    render_unit_paths "$HERE/metrics.service.template" > "$METRICS_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" "$HERE/metrics.timer.template" > "$METRICS_TIMER_UNIT"
    chmod 644 "$METRICS_SERVICE_UNIT" "$METRICS_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${METRICS_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "지표 타이머 기동 실패 — 'systemctl status ${METRICS_SERVICE_NAME}.timer' 확인"
    info "지표 타이머: 매시간 차례가 된 지표를 다시 셉니다 — 「매일 밤」 은 2시대 (journalctl -u $METRICS_SERVICE_NAME)"
}

# ── 백업 타이머 — 백업 폴더를 알 때만. 이중화면 두 서버 모두 걸리고, backup.sh 가 「오늘
# 것이 이미 있으면」 건너뛴다(한 대가 죽어도 다른 대가 받는다). ──
setup_backup_timer() {
    [[ -n "$BACKUP_HOST_DIR" ]] || return 0
    [[ -f "$HERE/backup.service.template" && -f "$HERE/backup.timer.template" ]] \
        || { warn "backup.*.template 없음 — 백업 타이머 건너뜀"; return 0; }
    install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/backup.sh" "$INSTALL_DIR/backup.sh"
    install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/restore.sh" "$INSTALL_DIR/restore.sh"
    # 두 서버가 같은 시각에 같은 덤프를 받지 않게 — 대기(backup) 서버는 30분 뒤.
    local at="03:00"; [[ "$HA_ROLE" == "backup" ]] && at="03:30"
    info "백업 타이머 렌더 → $BACKUP_TIMER_UNIT (매일 $at → $BACKUP_HOST_DIR)"
    render_unit_paths "$HERE/backup.service.template" > "$BACKUP_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" -e "s|@@AT@@|$at|g" "$HERE/backup.timer.template" > "$BACKUP_TIMER_UNIT"
    chmod 644 "$BACKUP_SERVICE_UNIT" "$BACKUP_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${BACKUP_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "백업 타이머 기동 실패 — 'systemctl status ${BACKUP_SERVICE_NAME}.timer' 확인"
}

# ── 그래프 사본 (4단계) ──
# 사본에 붙는 길을 .env 에 — 앱이 뜨기 전에(앱은 기동 때 설정을 읽는다). 비밀번호는 한 번 만들고 그대로
# 둔다(이중화면 공용 .env 한 벌을 두 서버가 쓴다 — 두 사본이 같은 비밀번호). 끄면 주소를 비운다.
GRAPHDB_ALLOWLIST="apoc.coll.*,apoc.map.*,apoc.text.*,apoc.path.*,apoc.agg.*,apoc.convert.*,apoc.number.*,apoc.date.*,apoc.temporal.*,apoc.meta.*,apoc.label.*,apoc.node.*,apoc.nodes.*,apoc.rel.*,db.*"

sync_env_graphdb() {
    [[ -f "$ENV_FILE" ]] || return 0
    if [[ "$GRAPHDB_ENABLED" != "1" ]]; then
        env_file_set GRAPHDB_URL ""
        return 0
    fi
    env_file_set GRAPHDB_URL "bolt://127.0.0.1:$GRAPHDB_PORT"
    if [[ -z "$(env_file_get GRAPHDB_PASSWORD)" ]]; then
        env_file_set GRAPHDB_PASSWORD "$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
        info ".env: GRAPHDB_PASSWORD 를 만들었습니다(그래프 사본의 자물쇠)"
    fi
}

# 이미지의 기본 설정(/opt/neo4j/conf/neo4j.conf — JVM 옵션이 거기 있다) 위에 이 설치의 값을 덮는다.
# 같은 키는 기본에서 뺀다(두 번 적으면 Neo4j 가 거절한다).
# 바깥 주소는 사본 쪽에서도 모두 끊는다(internal.dbms.cypher_ip_blocklist — LOAD CSV · apoc.load.json 이
# 부르는 주소를 IP 로 풀어 거른다). 앱의 금지어 검사가 주석 하나(LOAD/**/CSV)로 우회돼 사본이 사내망 ·
# 루프백 · 메타데이터 주소를 읽어 돌려줄 수 있었다(2026-12-19 점검). 사본은 밤에 파일로 싣고
# (neo4j-admin import) 바깥 주소를 부를 일이 없다. 공개 이름(dbms.cypher.ip_blocklist)은 없다 — 모르는
# 키를 적으면 Neo4j 가 아예 안 뜬다(server.config.strict_validation.enabled, 2026.10.1 의 설정 클래스로 확인).
# 그래서 Neo4j 판(apptainer.def 의 NEO4J_VERSION)을 올릴 때는 새 판의 GraphDatabaseInternalSettings 에 이 키가
# 아직 있는지 먼저 본다 — 판이 바뀌면 시험(test_deploy)이 멈춰 알린다.
graphdb_conf() {
    local conf="$GRAPHDB_HOST_DIR/conf/neo4j.conf" ours keys
    ours="server.directories.data=/data/graphdb/active
server.directories.logs=/data/graphdb/logs
server.directories.run=/data/graphdb/run
server.directories.import=/data/graphdb/import
server.directories.plugins=/opt/neo4j/plugins
server.default_listen_address=127.0.0.1
server.bolt.enabled=true
server.bolt.listen_address=127.0.0.1:$GRAPHDB_PORT
server.bolt.advertised_address=127.0.0.1:$GRAPHDB_PORT
server.http.enabled=false
server.https.enabled=false
server.memory.heap.initial_size=$GRAPHDB_HEAP
server.memory.heap.max_size=$GRAPHDB_HEAP
server.memory.pagecache.size=$GRAPHDB_PAGECACHE
db.memory.transaction.max=1g
dbms.memory.transaction.total.max=2g
db.transaction.timeout=120s
dbms.security.auth_enabled=true
dbms.security.allow_csv_import_from_file_urls=false
internal.dbms.cypher_ip_blocklist=0.0.0.0/0,::/0
dbms.security.procedures.allowlist=$GRAPHDB_ALLOWLIST
dbms.usage_report.enabled=false"
    keys="$(printf '%s\n' "$ours" | sed -n 's/^\([a-z][a-z0-9_.]*\)=.*/\1/p' | sed 's/\./\\./g' | paste -sd'|')"
    as_op mkdir -p "$GRAPHDB_HOST_DIR/conf"
    {
        as_op /usr/bin/apptainer exec "$INSTALL_DIR/app.sif" cat /opt/neo4j/conf/neo4j.conf \
            | grep -Ev "^($keys)="
        printf '\n# --- deploy.sh 가 덮는다(그래프 사본, 4단계) — 고치려면 GRAPHDB_* 로 update ---\n%s\n' "$ours"
    } > "$conf.new"
    chown "$OPERATOR:$OPERATOR" "$conf.new"
    chmod 640 "$conf.new"
    mv -f "$conf.new" "$conf"
}

setup_graphdb() {
    local templates=("$HERE/graphdb.service.template" "$HERE/graphcopy.service.template" "$HERE/graphcopy.timer.template")
    if [[ "$GRAPHDB_ENABLED" != "1" ]]; then
        if [[ -f "$GRAPHDB_SERVICE_UNIT" ]]; then
            info "그래프 사본 끔(GRAPHDB_ENABLED=0) — 유닛을 멈춘다(데이터 $GRAPHDB_HOST_DIR 는 둔다)"
            systemctl disable --now "${GRAPHCOPY_SERVICE_NAME}.timer" "$GRAPHDB_SERVICE_NAME" >/dev/null 2>&1 || true
        fi
        return 0
    fi
    local one
    for one in "${templates[@]}" "$HERE/graphcopy.sh" "$HERE/nightly-slot.sh"; do
        [[ -f "$one" ]] || { warn "$(basename "$one") 없음 — 그래프 사본 건너뜀"; return 0; }
    done
    if ! as_op /usr/bin/apptainer exec "$INSTALL_DIR/app.sif" test -x /opt/neo4j/bin/neo4j; then
        warn "이 이미지에 Neo4j 가 없습니다 — 그래프 사본 건너뜀(0.4.80 앞 판의 이미지?)"
        return 0
    fi
    info "그래프 사본(Neo4j 무료판) → 127.0.0.1:$GRAPHDB_PORT · 힙 $GRAPHDB_HEAP · 페이지 캐시 $GRAPHDB_PAGECACHE · $GRAPHDB_HOST_DIR"
    install -d -o "$OPERATOR" -g "$OPERATOR" -m 750 "$GRAPHDB_HOST_DIR" \
        "$GRAPHDB_HOST_DIR/logs" "$GRAPHDB_HOST_DIR/run" "$GRAPHDB_HOST_DIR/import"
    graphdb_conf
    ensure_nightly_slots
    install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/graphcopy.sh" "$INSTALL_DIR/graphcopy.sh"
    # 두 서버가 같은 시각에 DB 를 다 읽지 않게 — 대기(backup) 서버는 30분 뒤.
    local at="05:30"; [[ "$HA_ROLE" == "backup" ]] && at="06:00"
    render_unit_paths "$HERE/graphdb.service.template" > "$GRAPHDB_SERVICE_UNIT"
    render_unit_paths "$HERE/graphcopy.service.template" > "$GRAPHCOPY_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" -e "s|@@AT@@|$at|g" "$HERE/graphcopy.timer.template" > "$GRAPHCOPY_TIMER_UNIT"
    chmod 644 "$GRAPHDB_SERVICE_UNIT" "$GRAPHCOPY_SERVICE_UNIT" "$GRAPHCOPY_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable "$GRAPHDB_SERVICE_NAME" >/dev/null 2>&1 || true
    systemctl enable --now "${GRAPHCOPY_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "그래프 사본 타이머 기동 실패 — 'systemctl status ${GRAPHCOPY_SERVICE_NAME}.timer' 확인"
    # **지금 한 번 싣는다** — 새 이미지(새 Neo4j · 새 내보내기)로. 다 실을 때까지 앞 판이 답하고, 기다리지
    # 않는다(큰 DB 는 수십 분). 첫 설치면 다 실은 뒤에야 사본이 뜬다.
    systemctl start --no-block "$GRAPHCOPY_SERVICE_NAME" \
        || warn "그래프 사본 싣기를 못 시작했습니다 — sudo systemctl start $GRAPHCOPY_SERVICE_NAME"
    info "그래프 사본 싣는 중(뒤에서) — 보기: journalctl -u $GRAPHCOPY_SERVICE_NAME -f"
}

cmd_graph_copy() {
    [[ "$GRAPHDB_ENABLED" == "1" ]] || err "그래프 사본이 꺼져 있습니다(GRAPHDB_ENABLED=0)"
    [[ -f "$GRAPHCOPY_SERVICE_UNIT" ]] || err "그래프 사본이 깔려 있지 않습니다 — sudo ./deploy.sh update"
    info "그래프 사본 다시 싣기 — 끝날 때까지 기다린다(앞 판이 그동안 답한다)"
    systemctl start "$GRAPHCOPY_SERVICE_NAME"
    journalctl -u "$GRAPHCOPY_SERVICE_NAME" -n 8 --no-pager || true
}

# 밤 작업 자리표 — 잠금 파일 slot-1 … slot-N(운영 계정도 읽기로 열어 잠근다). 줄이면 남는 자리 파일을
# 지운다(그 자리에서 돌던 일은 끝까지 돈다 — 이름만 사라진다). 서버 설정에 자리 수를 남긴다.
ensure_nightly_slots() {
    [[ "$NIGHTLY_SLOTS" =~ ^[1-9][0-9]?$ ]] || err "NIGHTLY_SLOTS 는 1 ~ 99 입니다: $NIGHTLY_SLOTS"
    mkdir -p "$NIGHTLY_DIR" "$(dirname "$NIGHTLY_CONF")"
    chmod 755 "$NIGHTLY_DIR"
    local i one
    for i in $(seq 1 "$NIGHTLY_SLOTS"); do
        [[ -f "$NIGHTLY_DIR/slot-$i.lock" ]] || : > "$NIGHTLY_DIR/slot-$i.lock"
        chmod 644 "$NIGHTLY_DIR/slot-$i.lock"
    done
    for one in "$NIGHTLY_DIR"/slot-*.lock; do
        [[ -e "$one" ]] || continue
        i="${one##*/slot-}"; i="${i%.lock}"
        [[ "$i" =~ ^[0-9]+$ ]] && (( i > NIGHTLY_SLOTS )) && rm -f "$one"
    done
    cat > "$NIGHTLY_CONF" <<EOF
# 한 서버의 밤 작업 자리 수(설치 모두가 함께 쓴다 — 동시에 도는 무거운 밤 일의 수). deploy.sh 가 쓴다.
# 바꾸려면: sudo NIGHTLY_SLOTS=<수> ./deploy.sh update  (어느 설치에서든 — 서버에 하나다)
SLOTS=$NIGHTLY_SLOTS
EOF
    chmod 644 "$NIGHTLY_CONF"
    if [[ -f "$HERE/nightly-slot.sh" ]]; then
        install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/nightly-slot.sh" "$INSTALL_DIR/nightly-slot.sh"
    fi
}

# ── SPARQL 사본 (ADR 0070) ──
# 앱이 사본을 찾는 자리(컨테이너 안) — 끄면 비운다(앱은 질의마다 메모리에 세운다).
sync_env_rdfstore() {
    [[ -f "$ENV_FILE" ]] || return 0
    if [[ "$RDFSTORE_ENABLED" == "1" ]]; then
        env_file_set RDF_STORE_DIR "/data/rdfstore"
    else
        env_file_set RDF_STORE_DIR ""
    fi
}

# 웹 유닛이 읽기 전용으로 거는 폴더 — 유닛을 렌더하기 **전에** 있어야 bind 가 선다.
ensure_rdfstore_dir() {
    [[ "$RDFSTORE_ENABLED" == "1" ]] || return 0
    install -d -o "$OPERATOR" -g "$OPERATOR" -m 750 "$RDFSTORE_HOST_DIR"
}

setup_rdfstore() {
    if [[ "$RDFSTORE_ENABLED" != "1" ]]; then
        if [[ -f "$RDFCOPY_TIMER_UNIT" ]]; then
            info "SPARQL 사본 끔(RDFSTORE_ENABLED=0) — 타이머를 멈춘다(데이터 $RDFSTORE_HOST_DIR 는 둔다)"
            systemctl disable --now "${RDFCOPY_SERVICE_NAME}.timer" >/dev/null 2>&1 || true
        fi
        return 0
    fi
    local one
    for one in "$HERE/rdfcopy.service.template" "$HERE/rdfcopy.timer.template" "$HERE/nightly-slot.sh"; do
        [[ -f "$one" ]] || { warn "$(basename "$one") 없음 — SPARQL 사본 건너뜀"; return 0; }
    done
    info "SPARQL 사본(Oxigraph) → $RDFSTORE_HOST_DIR (웹은 읽기 전용으로 건다)"
    ensure_rdfstore_dir
    ensure_nightly_slots
    # 두 서버가 같은 시각에 DB 를 다 읽지 않게 — 대기(backup) 서버는 30분 뒤.
    local at="05:45"; [[ "$HA_ROLE" == "backup" ]] && at="06:15"
    render_unit_paths "$HERE/rdfcopy.service.template" > "$RDFCOPY_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" -e "s|@@AT@@|$at|g" "$HERE/rdfcopy.timer.template" > "$RDFCOPY_TIMER_UNIT"
    chmod 644 "$RDFCOPY_SERVICE_UNIT" "$RDFCOPY_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${RDFCOPY_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "SPARQL 사본 타이머 기동 실패 — 'systemctl status ${RDFCOPY_SERVICE_NAME}.timer' 확인"
    # **지금 한 번 싣는다**(뒤에서) — 다 실을 때까지 앞 판(없으면 메모리)이 답한다.
    systemctl start --no-block "$RDFCOPY_SERVICE_NAME" \
        || warn "SPARQL 사본 싣기를 못 시작했습니다 — sudo systemctl start $RDFCOPY_SERVICE_NAME"
    info "SPARQL 사본 싣는 중(뒤에서) — 보기: journalctl -u $RDFCOPY_SERVICE_NAME -f"
}

cmd_rdf_copy() {
    [[ "$RDFSTORE_ENABLED" == "1" ]] || err "SPARQL 사본이 꺼져 있습니다(RDFSTORE_ENABLED=0)"
    [[ -f "$RDFCOPY_SERVICE_UNIT" ]] || err "SPARQL 사본이 깔려 있지 않습니다 — sudo ./deploy.sh update"
    case "${1:-}" in
        "") ;;
        --full)
            # 다음 싣기를 통째로(ADR 0071) — 싣기가 이 표식을 보고 통째로 싣고, 다 실으면 지운다.
            install -o "$OPERATOR" -g "$OPERATOR" -m 644 /dev/null "$RDFSTORE_HOST_DIR/full-next"
            info "이번 싣기는 통째로(바뀐 것만 고치지 않는다)" ;;
        *) err "rdf-copy 는 --full 만 받습니다: $1" ;;
    esac
    info "SPARQL 사본 다시 싣기 — 끝날 때까지 기다린다(앞 판이 그동안 답한다)"
    systemctl start "$RDFCOPY_SERVICE_NAME"
    journalctl -u "$RDFCOPY_SERVICE_NAME" -n 6 --no-pager || true
}

health_check() {
    # 기동 직후에는 아직 안 뜬다. 몇 초 기다려 준다.
    # **준비됨(/api/health/ready)을 본다**(ADR 0077) — 살아 있음(/api/health)은 DB 가 끊겼거나
    # 마이그레이션이 덜 올라가도 200 이라, 여기가 「응답함」 이라 말하고 사람은 화면의 500 으로 먼저
    # 알았다. 503 이면 본문(무엇이 아닌지)을 보인다. 준비됨이 없는 옛 판(되돌린 SIF — 404)이면
    # 살아 있음으로 본다.
    # $1 = 몇 번 물을까(대략 초, 기본 10) — update 는 되돌리기를 걸고 더 오래 기다린다.
    local base="http://127.0.0.1:$APP_PORT/api/health" got code body last="" tries="${1:-10}"
    for _ in $(seq 1 "$tries"); do
        got="$(curl -sS --max-time 4 -w $'\n%{http_code}' "$base/ready" 2>/dev/null)" || got=""
        code="${got##*$'\n'}"
        body="${got%$'\n'*}"
        case "$code" in
            200) echo "$body"; return 0 ;;
            404) if curl -fsS --max-time 2 "$base" 2>/dev/null; then echo; return 0; fi ;;
            503) last="$body" ;;
        esac
        sleep 1
    done
    if [[ -n "$last" ]]; then
        warn "앱은 응답하지만 준비되지 않았습니다(503): $last"
    else
        warn "$base/ready 가 응답하지 않습니다 — journalctl -u $SERVICE_NAME -n 50"
    fi
    return 1
}

# ───────────────────────── 명령 ─────────────────────────
cmd_prepare() {
    info "OS 패키지 설치 (postgresql-$PG_VERSION, python3-venv$( [[ -n "$HA_ROLE" ]] && echo ', keepalived' )$( [[ "$LB_MODE" == "local" ]] && echo ', nginx' ))"
    # python3-venv: MCP 서버가 별도 venv 로 돈다. 없으면 install 때 MCP 만 조용히
    # 건너뛰어지고, 그 사실은 Claude 를 붙이는 날에야 드러난다.
    # apptainer 는 여기 없다 — 기본 저장소에 없어서, 맨 끝 `ensure_apptainer` 가 따로 깐다.
    # **PostgreSQL 은 버전을 박아 깐다.** 두 서버의 버전이 다르면 복제가 안 된다 — 「postgresql」
    # 메타패키지는 OS 가 주는 것을 깔아 서버마다 달라질 수 있다.
    # keepalived 는 DB VIP 를 나중에 받아도 바로 켤 수 있게 이중화면 늘 깐다. nginx 는 우리가 LB 일 때만.
    local ha_pkgs=(); [[ -n "$HA_ROLE" ]] && ha_pkgs=(keepalived)
    [[ "$LB_MODE" == "local" ]] && ha_pkgs+=(nginx openssl)
    apt-get update
    apt-get install -y --no-install-recommends \
        "postgresql-$PG_VERSION" "postgresql-client-$PG_VERSION" postgresql-contrib \
        ca-certificates curl python3 python3-venv rsync ${ha_pkgs[@]+"${ha_pkgs[@]}"}

    # MCP 서버의 휠이 맞는 파이썬이 있나 — 없으면 install 때 MCP 만 빠진다. 여기서 미리 말한다(ADR 0113).
    if [[ "$MCP_ENABLED" == "1" && -d "$HERE/mcp_server" && -z "$(mcp_python_bin)" ]]; then
        warn "$(mcp_python_hint)"
    fi

    info "postgresql 기동"
    systemctl enable postgresql
    systemctl start postgresql || warn "postgresql 이 뜨지 않았습니다 — 대기 서버라면 db-standby 뒤에 뜹니다"

    ensure_dirs

    if pg_in_recovery; then
        info "이 서버의 DB 는 대기(복제본) — 역할 · 데이터베이스는 주에서 만든 것이 넘어온다. 건너뜁니다."
        # pgvector 는 패키지만 — 확장은 주에서 만든 것이 복제로 온다(승격하는 날 라이브러리가 있어야 한다).
        ensure_vector_package "$PG_VERSION" || true
        ensure_apptainer
        cat <<MSG

[OK] 대기 서버 준비 완료.  ($APP_NAME · 주 $PEER_IP)
  다음: sudo ./deploy.sh install
MSG
        return 0
    fi

    info "DB 역할 확인: $DB_USER"
    if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$DB_USER'" | grep -q 1; then
        # 비밀번호는 .env 를 만들 때 돌린다 — 여기 값은 어디에도 안 쓰인다.
        sudo -u postgres psql -c "CREATE USER \"$DB_USER\" WITH PASSWORD 'placeholder-rotated-on-env-creation';"
        info "DB 역할 생성: $DB_USER"
    else
        info "DB 역할이 이미 있습니다: $DB_USER"
    fi

    info "데이터베이스 확인: $DB_NAME"
    if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1; then
        sudo -u postgres psql -c "CREATE DATABASE \"$DB_NAME\" OWNER \"$DB_USER\" ENCODING 'UTF8';"
        info "데이터베이스 생성: $DB_NAME"
    else
        info "데이터베이스가 이미 있습니다: $DB_NAME"
    fi
    grant_temp_limit
    ensure_vector || warn "pgvector 를 갖추지 못했습니다 — install · update 가 마이그레이션 앞에서 다시 갖추고, 그때도 못 갖추면 멈춥니다. 고친 뒤: sudo ./deploy.sh pgvector"

    # **맨 끝에 둔다.** PPA 에 닿지 않는 서버에서 여기서 멈춰도 DB·폴더는 이미 서 있고,
    # apptainer 만 따로 깐 뒤 prepare 를 다시 돌리면 된다(앞 단계는 멱등하다).
    ensure_apptainer

    cat <<MSG

[OK] 서버 준비 완료.  ($APP_NAME · DB $DB_NAME · 포트 $APP_PORT$( [[ -n "$HA_ROLE" ]] && echo " · 이중화 $HA_ROLE" ))
  다음: sudo ./deploy.sh install$( [[ "$HA_ROLE" == "master" ]] && printf '\n  이중화: sudo ./deploy.sh db-primary   (그 뒤 상대 서버에서 prepare → db-standby → install)' )
MSG
}

cmd_install() {
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 없습니다 — 릴리스 번들을 풀고 그 안에서 실행하세요"
    info "$APP_NAME ($APP_SLUG) $VERSION — 계정 $OPERATOR · 설치 경로 $INSTALL_DIR · 포트 $APP_PORT · 확장 기본값 ${EXTENSIONS:-없음}"

    ensure_dirs
    generate_env_if_missing
    sync_env_identity
    sync_env_portal
    sync_env_graphdb
    sync_env_rdfstore
    ensure_rdfstore_dir
    place_sif
    # 마이그레이션 앞에서 — 뜻으로 찾기의 표(ADR 0052)가 확장을 쓴다.
    require_vector
    run_migrations
    run_seed
    render_service_unit

    systemctl enable "$SERVICE_NAME"
    systemctl restart "$SERVICE_NAME"
    health_check || true

    setup_worker
    setup_mcp || warn "MCP 설정 건너뜀(비치명적)"
    setup_sync_timer || warn "동기화 타이머 건너뜀(비치명적)"
    setup_metrics_timer || warn "지표 타이머 건너뜀(비치명적)"
    setup_backup_timer || warn "백업 타이머 건너뜀(비치명적)"
    setup_graphdb || warn "그래프 사본 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh update"
    setup_rdfstore || warn "SPARQL 사본 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh update"
    # 앱이 뜬 **뒤에** — 처음이면 1~3GB 를 받는다. 실패해도 앱은 돈다(서버 화면이 말한다).
    setup_embedding || warn "임베딩 모델 설정 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh ollama"
    setup_rerank || warn "리랭커 설정 건너뜀(비치명적 — 검색은 거리로만 고른다) — 고친 뒤: sudo ./deploy.sh rerank"
    setup_lb

    cat <<MSG

[OK] 설치 완료.
  로그   : sudo journalctl -u $SERVICE_NAME -f
  워커   : sudo systemctl status $WORKER_SERVICE_NAME   (파일 가져오기가 여기서 돈다)
  접속   : $( [[ -n "$HA_ROLE" ]] && echo "https://$PUBLIC_HOST/$APP_SLUG/  (직접: http://$SELF_IP:$APP_PORT/)" || echo "http://<서버주소>:$APP_PORT/" )
  자료   : 첨부 $FILESTORE_HOST_DIR · 설정 $ENV_FILE · 로그 $LOG_HOST_DIR$( [[ -n "$BACKUP_HOST_DIR" ]] && echo " · 백업 $BACKUP_HOST_DIR" )
  MCP    : sudo systemctl status $MCP_SERVICE_NAME   (Claude 연동, 선택)

  위에 찍힌 관리자 임시 비밀번호는 **다시 표시되지 않습니다.**
  첫 로그인에서 변경이 강제됩니다.
MSG
}

cmd_update() {
    [[ -f "$HERE/app.sif" ]]     || err "app.sif 가 $HERE 에 없습니다"
    [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — 먼저 install 하세요"
    info "$APP_NAME ($APP_SLUG) $VERSION — 포트 $APP_PORT · 확장 기본값 ${EXTENSIONS:-없음}"
    ensure_dirs
    sync_env_identity
    sync_env_portal
    sync_env_graphdb
    sync_env_rdfstore
    ensure_rdfstore_dir
    # **내리기 전에** — 패키지를 받는 동안(처음 한 번) 서비스가 서 있다. 못 갖추면 여기서 멈춘다(옛 판이
    # 그대로 돈다) — 뜻으로 찾기의 표(ADR 0052)가 확장을 쓴다.
    require_vector
    # **내리기 전에** — 새 판이 뜨지 않을 비밀(기본값 · 자리표)이면 여기서 멈춘다(서비스는 그대로).
    update_check_secrets
    # **내리기 전에** — 판이 내려가지 않나 · 새 SIF 를 옆에 놓고 · 그 이미지가 지금 DB 를 아나. 여기서
    # 멈추면 서비스는 그대로 돈다(위의 「update 의 안전장치」).
    update_preflight
    # 여기부터 끝나는 모든 길에서 멈춘 타이머를 되살리고, 서비스를 내린 뒤면 되돌린다(update_on_exit).
    update_arm_exit
    # **내리기 전에** — 타이머를 멈추고 도는 주기 일(백업의 pg_dump 등)이 끝나기를 기다린다(위의 4).
    update_pause_timers
    update_wait_jobs

    # 여기부터 준비됨을 볼 때까지 실패하면(끊겨도) 직전 SIF 로 되돌리고 다시 켠다 — **내리기 전에** 세운다.
    # 앱을 내리고 워커가 하던 작업을 끝내기를 기다리는 동안(최대 2분) 끊기면 앱이 내려간 채 남았다.
    UPDATE_DOWN=1
    info "$SERVICE_NAME 중지"
    systemctl stop "$SERVICE_NAME" || true
    # 워커도 함께 — 옛 코드가 새 마이그레이션 위에서 작업을 집으면 안 된다. 하던 작업은
    # 끝까지 기다린다(TimeoutStopSec). 못 끝낸 것은 다른 워커가 되살린다.
    systemctl stop "$WORKER_SERVICE_NAME" 2>/dev/null || true

    # **직전 이미지를 남긴다.** 롤백은 이 파일을 되돌리는 것뿐이다. 새 SIF 는 이미 옆에 있어 옮기기만
    # 한다 — 서비스가 내려가 있는 동안 1~3GB 를 복사하지 않는다.
    swap_sif
    run_migrations
    UPDATE_MIGRATED=1
    # 앱이 뜨기 전에 — 앱은 기동 뒤 처음 읽을 때 한 번 걸어 보고 그 답을 기억한다.
    grant_temp_limit
    # 템플릿(경로·하드닝)이 바뀌었을 수 있으므로 다시 렌더한다.
    render_service_unit

    systemctl start "$SERVICE_NAME"
    # **준비됨이 설 때까지 되돌리기를 쥔다**(위의 5) — 기동하다 죽거나 503 이면 직전 판으로 되돌리고 0 이 아닌
    # 값으로 끝난다. 기다리는 시간은 UPDATE_READY_SECONDS(기본 120 — 큰 설치는 처음 기동이 느리다).
    info "준비됨(/api/health/ready)을 기다립니다 — 최대 약 ${UPDATE_READY_SECONDS:-120}초"
    health_check "${UPDATE_READY_SECONDS:-120}" \
        || err "새 판($VERSION)이 준비되지 않았습니다 — 직전 판으로 되돌립니다. 원인: journalctl -u $SERVICE_NAME -n 80"
    # 되돌리기는 여기까지 — 덫은 끝까지 둔다(뒤의 setup_* 가 실패해도 · 끊겨도 타이머는 되살린다).
    UPDATE_DOWN=0

    setup_worker
    # MCP 도 함께 갱신(소스 교체 + 유닛 재렌더 + 재기동). 비치명적.
    setup_mcp || warn "MCP 설정 건너뜀(비치명적)"
    setup_sync_timer || warn "동기화 타이머 건너뜀(비치명적)"
    setup_metrics_timer || warn "지표 타이머 건너뜀(비치명적)"
    setup_backup_timer || warn "백업 타이머 건너뜀(비치명적)"
    setup_graphdb || warn "그래프 사본 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh update"
    setup_rdfstore || warn "SPARQL 사본 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh update"
    # 위의 setup_* 가 다시 건 것 말고도 — update 가 멈춘 타이머를 되살린다(끈 것은 그대로).
    update_resume_timers
    # 앱이 뜬 **뒤에** — 처음이면 1~3GB 를 받는다. 이미 있으면 확인만.
    setup_embedding || warn "임베딩 모델 설정 건너뜀(비치명적) — 고친 뒤: sudo ./deploy.sh ollama"
    setup_rerank || warn "리랭커 설정 건너뜀(비치명적 — 검색은 거리로만 고른다) — 고친 뒤: sudo ./deploy.sh rerank"
    setup_lb

    cat <<MSG

[OK] 갱신 완료. ($VERSION)

  **파일만 되돌아간다 — 마이그레이션은 취소되지 않는다.**
  롤백:
    sudo systemctl stop $SERVICE_NAME $WORKER_SERVICE_NAME
    sudo mv $INSTALL_DIR/app.sif.prev $INSTALL_DIR/app.sif
    sudo systemctl start $SERVICE_NAME $WORKER_SERVICE_NAME
MSG
}

cmd_reset() {
    cat <<MSG

  ⚠ 초기화 — 다음이 **전부 사라집니다**:
      DB       : $DB_NAME 을 지우고 빈 상태로 다시 만듭니다
      첨부     : $FILESTORE_HOST_DIR/* 를 지웁니다
  .env · DB 역할 · systemd 유닛은 그대로 둡니다.

MSG
    read -r -p "정말 진행하려면 '$DB_NAME' 을 그대로 입력하세요: " confirm
    [[ "$confirm" == "$DB_NAME" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."

    pg_in_recovery && err "이 서버의 DB 는 대기입니다 — 초기화는 주 서버에서."
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true
    info "데이터베이스 재생성: $DB_NAME"
    sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DROP DATABASE IF EXISTS "$DB_NAME";
CREATE DATABASE "$DB_NAME" OWNER "$DB_USER" ENCODING 'UTF8';
SQL
    require_vector
    info "첨부 삭제"
    as_op find "$FILESTORE_HOST_DIR" -mindepth 1 -delete 2>/dev/null || true

    run_migrations
    run_seed
    systemctl start "$SERVICE_NAME"
    health_check || true
    echo
    echo "[OK] 초기화 완료. 위에 찍힌 관리자 임시 비밀번호로 로그인하세요."
}

# ── 껐다 켜기 — **`.env` 를 고친 뒤 쓰는 자리.** ─────────────────────────────────
#
# `.env` 는 프로세스가 **뜰 때 한 번만** 읽는다. 파일만 고치면 도는 것은 옛 값을 그대로
# 쓰고, 그 사실은 아무 데도 안 뜬다 — 사람은 고쳤는데 왜 그대로냐를 한참 찾는다.
#
# 유닛 이름(`<slug>` · `<slug>-worker` · `<slug>-mcp`)을 사람이 외울 이유가 없다. 스크립트는
# 이미 slug 를 안다.
units_of() {
    # `$ETC` 는 시험이 쓰는 접두어다(render 와 같은 방식) — 운영에서는 비어 있어 실제 경로다.
    local list=("$SERVICE_NAME")
    [[ -f "$ETC$WORKER_SERVICE_UNIT" ]] && list+=("$WORKER_SERVICE_NAME")
    [[ -f "$ETC$MCP_SERVICE_UNIT" ]] && list+=("$MCP_SERVICE_NAME")
    [[ -n "${GRAPHDB_SERVICE_UNIT:-}" && -f "$ETC$GRAPHDB_SERVICE_UNIT" ]] && list+=("$GRAPHDB_SERVICE_NAME")
    printf '%s\n' "${list[@]}"
}

cmd_units() {
    # **무엇을 껐다 켜는지 먼저 보여 준다.** root 없이도 볼 수 있어야 한다 — 「이 서버에 뭐가
    # 깔려 있지」 는 고치기 전에 묻는 물음이다.
    units_of
}

cmd_service() {  # $1 = start|stop|restart
    local action="$1" unit one
    mapfile -t unit < <(units_of)
    if [[ "$action" != "stop" ]] && [[ "$(systemctl is-enabled "$WORKER_SERVICE_NAME" 2>/dev/null || true)" == "disabled" ]]; then
        # 꺼 둔(disable) 워커는 띄우지 않는다(ADR 0049 — update 와 같은 규칙).
        local kept=()
        for one in "${unit[@]}"; do [[ "$one" == "$WORKER_SERVICE_NAME" ]] || kept+=("$one"); done
        unit=("${kept[@]}")
        warn "작업 워커($WORKER_SERVICE_NAME)는 꺼 둔 상태라 띄우지 않습니다 — 다시 켜기: sudo systemctl enable --now $WORKER_SERVICE_NAME"
    fi
    info "$action: ${unit[*]}"
    systemctl "$action" "${unit[@]}"
    [[ "$action" == "stop" ]] && return 0
    health_check || warn "앱이 아직 응답하지 않습니다 — journalctl -u $SERVICE_NAME -n 50"
    return 0
}

cmd_status() {
    echo "== $APP_NAME ($APP_SLUG) · 확장 기본값 ${EXTENSIONS:-없음} =="
    echo "  설치 경로 : $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo "  · 공용 $DATA_DIR" )"
    echo "  DB        : $DB_NAME @ $DB_HOST"
    echo "  포트      : $APP_PORT"
    [[ -f "$INSTALL_DIR/app.sif" ]] && echo "  SIF       : $(stat -c '%y' "$INSTALL_DIR/app.sif")"
    echo
    systemctl --no-pager --lines=10 status "$SERVICE_NAME" || true
    echo
    echo "== /api/health/ready (준비됨 — DB · 마이그레이션까지) =="
    health_check || true
    echo
    echo "== 작업 워커 ($WORKER_SERVICE_NAME) =="
    if [[ -f "$WORKER_SERVICE_UNIT" ]]; then
        systemctl --no-pager --lines=3 status "$WORKER_SERVICE_NAME" || true
    else
        echo "  없음 — 파일 가져오기가 「대기」 에 머뭅니다. sudo ./deploy.sh update"
    fi
    if [[ -f "$MCP_SERVICE_UNIT" ]]; then
        echo
        echo "== MCP ($MCP_SERVICE_NAME · http://$(mcp_shown_host):$MCP_PORT/mcp) =="
        systemctl --no-pager --lines=5 status "$MCP_SERVICE_NAME" || true
    fi
    if [[ -f "$SYNC_TIMER_UNIT" ]]; then
        echo
        echo "== 동기화 타이머 ($SYNC_SERVICE_NAME.timer) =="
        systemctl --no-pager list-timers "${SYNC_SERVICE_NAME}.timer" || true
    fi
    if systemctl cat ollama.service >/dev/null 2>&1; then
        echo
        echo "== 임베딩 모델 (ollama · 서버에 하나) =="
        systemctl --no-pager --lines=3 status ollama || true
    fi
    if [[ -f "$BACKUP_TIMER_UNIT" ]]; then
        echo
        echo "== 백업 타이머 ($BACKUP_SERVICE_NAME.timer → $BACKUP_HOST_DIR) =="
        systemctl --no-pager list-timers "${BACKUP_SERVICE_NAME}.timer" || true
        if [[ -f "$BACKUP_HOST_DIR/LAST_BACKUP.txt" ]]; then
            head -n1 "$BACKUP_HOST_DIR/LAST_BACKUP.txt"
            # 첨부 미러의 경고(삭제를 건너뜀 등 — backup.sh)도 함께.
            grep -E '^경고' "$BACKUP_HOST_DIR/LAST_BACKUP.txt" || true
        fi
    fi
    echo
    ha_status
}

# ───────────────────────── setup — 물어보고 알아서 ─────────────────────────
# 운영자가 env 이름과 순서를 외우지 않게. 답한 값은 instance · ha 설정 파일에 남아 다음 배포가
# 기억한다. 주(A)는 끝에 B 로 넘길 파일(.env · 복제 비밀번호)을 handoff/ 에 모아 두고, 대기(B)는
# 그것을 A 에서 scp 로 받아 제자리에 둔다 — 사람이 파일을 손으로 옮기지 않는다.
ask() {  # $1=변수 $2=질문 $3=기본값
    local answer
    if [[ -n "$3" ]]; then read -r -p "$2 [$3]: " answer; else read -r -p "$2: " answer; fi
    printf -v "$1" '%s' "${answer:-$3}"
}
cmd_setup() {
    local plan_only=0; [[ "${1:-}" == "--plan" ]] && plan_only=1
    [[ -t 0 || $plan_only -eq 1 ]] || err "setup 은 물어보며 진행합니다 — 터미널에서 직접(원격이면 ssh -t) 실행하세요."
    echo
    echo "== $APP_NAME_DEFAULT 설치 안내 ($VERSION) — 물음에 답하면 나머지는 이 스크립트가 합니다. 비우면 [ ] 안의 값 =="
    echo
    local role
    ask role "이 서버는 주(A) 입니까, 대기(B) 입니까? (A/B, 서버 한 대뿐이면 1)" "A"
    case "${role^^}" in A) HA_ROLE=master ;; B) HA_ROLE=backup ;; 1) HA_ROLE="" ;; *) err "A, B, 1 중 하나로 답하세요." ;; esac
    ask APP_SLUG "플랫폼 이름 — 기계용, 소문자·숫자만 (예: plmhub). 설치 뒤엔 못 바꿉니다" "${APP_SLUG:-}"
    [[ "$APP_SLUG" =~ ^[a-z][a-z0-9]{0,31}$ ]] || err "소문자·숫자 한 덩어리 32자 이내여야 합니다: $APP_SLUG"
    if [[ "$HA_ROLE" == backup ]]; then
        # 이름 · 포트 · 확장은 A 의 .env 에 이미 있다 — 다시 묻지 않고 받아온 것을 쓴다.
        APP_NAME="$(instance_conf_get "$APP_SLUG" APP_NAME)"; APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
        APP_PORT="$(instance_conf_get "$APP_SLUG" APP_PORT)"; APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"
        EXTENSIONS="$(instance_conf_get "$APP_SLUG" EXTENSIONS)"
    else
        ask APP_NAME "화면에 보일 이름 (예: PLM 기준정보)" "$(instance_conf_get "$APP_SLUG" APP_NAME)"
        APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
        # **빈 자리를 미리 골라 준다** — MCP 가 앱 포트 +2 를 쓰므로 겹치면 뒤에서 멈춘다.
        local port_default; port_default="$(instance_conf_get "$APP_SLUG" APP_PORT)"
        [[ -n "$port_default" ]] || port_default="$(free_port)"
        ask APP_PORT "앱 포트 — 10 씩 벌립니다(MCP 가 +2 를 씁니다)" "$port_default"
        APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"
        ask EXTENSIONS "확장 모듈 기본값, 쉼표로 (화면에서 켤 수 있으니 그냥 Enter)" "$(instance_conf_get "$APP_SLUG" EXTENSIONS)"
    fi
    local peer_account=""
    if [[ -n "$HA_ROLE" ]]; then
        ask PEER_IP "상대 서버의 IP ($( [[ "$HA_ROLE" == master ]] && echo 'B' || echo 'A' ))" "$PEER_IP"
        [[ -n "$PEER_IP" ]] || err "상대 서버 IP 가 필요합니다."
        # 사내 주소는 저장소에 두지 않는다(공개) — 처음 한 번 묻고 이중화 기록($HA_CONF)이 기억한다.
        ask PUBLIC_HOST "사용자가 브라우저에 치는 호스트명(포털 호스트)" "${PUBLIC_HOST:-}"
        [[ -n "$PUBLIC_HOST" ]] || err "호스트명이 필요합니다 — 사용자가 브라우저에 치는 포털 호스트를 적으세요."
        ask DATA_DIR "공용 스토리지 폴더 (예: /data/$APP_SLUG — 아직 없으면 그냥 Enter)" "$DATA_DIR"
        if [[ -z "$DATA_DIR" && "$HA_ROLE" == backup ]]; then
            ask peer_account "A 서버의 계정 이름 — .env 와 복제 비밀번호를 거기서 받아옵니다" "$OPERATOR"
            ask SSH_PORT "A 서버의 ssh 포트" "${SSH_PORT:-22}"
        fi
    fi
    # 답한 값으로 파생값을 다시 계산한다. **유닛 이름은 그 함수가 만든다** — 여기 손으로
    # 적었더니 워커가 빠져 두 번째 플랫폼이 첫 플랫폼의 워커를 덮어썼다(실측).
    INSTALL_DIR="/home/$OPERATOR/apps/$APP_SLUG"; DB_NAME="$APP_SLUG"; DB_USER="$APP_SLUG"
    derive_unit_names
    MCP_PORT=$((APP_PORT + 2)); MCP_API_BASE="http://127.0.0.1:$APP_PORT"
    GRAPHDB_PORT=$((APP_PORT + 3)); GRAPHDB_HOST_DIR="$INSTALL_DIR/graphdb"
    RDFSTORE_HOST_DIR="$INSTALL_DIR/rdfstore"
    [[ -n "$HA_ROLE" ]] && MCP_HOST="0.0.0.0"
    SELF_IP="${SELF_IP_GIVEN:-}"   # 상대 IP 를 이제 아니, 그쪽으로 나가는 내 주소를 다시 잰다
    ha_load
    if [[ -n "$DATA_DIR" ]]; then ENV_FILE="$DATA_DIR/.env"; FILESTORE_HOST_DIR="$DATA_DIR/filestore"; BACKUP_HOST_DIR="$DATA_DIR/backup"
    else ENV_FILE="$INSTALL_DIR/.env"; FILESTORE_HOST_DIR="$INSTALL_DIR/filestore"; BACKUP_HOST_DIR=""; fi
    LOG_HOST_DIR="$INSTALL_DIR/logs"
    if [[ -n "$DB_VIP" ]]; then DB_HOST="$DB_VIP"; elif [[ "$HA_ROLE" == backup ]]; then DB_HOST="$PEER_IP"; elif [[ "$HA_ROLE" == master ]]; then DB_HOST="$SELF_IP"; else DB_HOST="localhost"; fi

    cat <<PLAN

── 할 일 ──────────────────────────────────────────────
  플랫폼   : $( [[ "$HA_ROLE" == backup ]] && echo "($APP_SLUG) — 이름 · 포트 · 확장은 A 의 설정을 그대로 받습니다" || echo "$APP_NAME ($APP_SLUG) · 포트 $APP_PORT · 확장 기본값 ${EXTENSIONS:-없음}" )
  이 서버  : $( case "$HA_ROLE" in master) echo "주(A) $SELF_IP — 상대 B $PEER_IP";; backup) echo "대기(B) $SELF_IP — 주 A $PEER_IP";; *) echo "단독";; esac )
  DB       : 이름 $DB_NAME · 앱이 붙는 곳 $DB_HOST
  파일     : 설치 $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo " · 공용 $DATA_DIR" )
  순서     : 1) 패키지 · DB 역할 (prepare)$( case "$HA_ROLE" in master) echo "  2) PostgreSQL 주 (db-primary)  3) 앱 (install)  4) B 에 넘길 파일 모으기";; backup) echo "  2) A 에서 .env · 복제 비밀번호 받기  3) PostgreSQL 대기 (db-standby)  4) 앱 (install)";; *) echo "  2) 앱 (install)";; esac )
  기록     : $INSTALL_DIR/setup.log (임시 관리자 비밀번호도 여기 남습니다)
  유닛     : $SERVICE_NAME · $WORKER_SERVICE_NAME · $MCP_SERVICE_NAME · $SYNC_SERVICE_NAME.timer · $BACKUP_SERVICE_NAME.timer
             (한 서버에 두 번째 플랫폼이면 **이 이름들이 앞 플랫폼과 달라야** 합니다 — slug 에서 나옵니다)
───────────────────────────────────────────────────────
PLAN
    [[ $plan_only -eq 1 ]] && return 0
    local go; read -r -p "진행할까요? (y/N): " go; [[ "${go,,}" == "y" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."

    as_op mkdir -p "$INSTALL_DIR"
    # **A 에서 받아오는 것은 로그 기록(tee) 전에.** 비밀번호를 묻는 scp 가 tee 뒤에서 터미널을
    # 읽으면 셸이 작업을 정지시킨다(실측 — 「[2]+ Stopped」). 이미 제자리에 있으면 안 받는다.
    if [[ "$HA_ROLE" == backup && -z "$DATA_DIR" ]]; then
        if [[ -f "$ENV_FILE" && -f /etc/pg-ha.replpass ]]; then
            info ".env 와 복제 비밀번호가 이미 있습니다 — A 에서 다시 받지 않습니다"
        else
            local handoff="$INSTALL_DIR/handoff"
            info "A($PEER_IP) 에서 .env · 복제 비밀번호 받기 — $peer_account 계정의 비밀번호를 물으면 입력하세요"
            as_op mkdir -p "$handoff"
            as_op scp -q -P "${SSH_PORT:-22}" "$peer_account@$PEER_IP:apps/$APP_SLUG/handoff/pg-ha.replpass" \
                "$peer_account@$PEER_IP:apps/$APP_SLUG/handoff/.env" "$handoff/" \
                || err "A 에서 받지 못했습니다. A 에서 setup 이 끝났는지, 계정 · IP · ssh 포트가 맞는지 확인하세요."
            install -o root -g postgres -m 640 "$handoff/pg-ha.replpass" /etc/pg-ha.replpass
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 "$handoff/.env" "$ENV_FILE"
            rm -rf "$handoff"
        fi
    fi
    local log="$INSTALL_DIR/setup.log"
    # 화면에 찍히는 것을 전부 파일에도 — 임시 비밀번호가 「한 번만」 찍히는 문제를 여기서 푼다.
    # **파일은 tee 보다 먼저 만든다.** tee 는 뒤늦게 뜨므로 그 뒤에 chown 하면 「없는 파일」 이다(실측).
    touch "$log"; chown "$OPERATOR:$OPERATOR" "$log"; chmod 600 "$log"
    exec > >(tee -a "$log") 2>&1
    echo "[$(date -Is)] setup 시작 — $APP_NAME ($APP_SLUG) $HA_ROLE"

    cmd_prepare
    case "$HA_ROLE" in
        master)
            cmd_db primary
            cmd_install
            # B 로 넘길 것 — 운영 계정이 읽을 수 있게 모아 둔다(B 의 setup 이 scp 로 집어 간다).
            local handoff="$INSTALL_DIR/handoff"
            mkdir -p "$handoff"
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 /etc/pg-ha.replpass "$handoff/pg-ha.replpass"
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 "$ENV_FILE" "$handoff/.env"
            chown "$OPERATOR:$OPERATOR" "$handoff"; chmod 700 "$handoff"
            cat <<MSG

[OK] 주(A) 설치 끝. 다음은 **B 서버에서**  sudo ./deploy.sh setup  — 물음에 B 라고 답하면
     A($SELF_IP) 의 $handoff/ 에서 .env 와 복제 비밀번호를 받아 갑니다(A 계정의 비밀번호를 한 번 묻습니다).
     임시 관리자 비밀번호는 위에 찍혔고 $log 에도 있습니다.
MSG
            ;;
        backup)
            [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — A 에서 setup 이 끝났나요?"
            # A 의 .env 가 정한 이름 · 포트 · 확장을 그대로 — 두 서버는 같은 인스턴스다.
            local v
            v="$(sed -n 's|^APP_NAME=||p' "$ENV_FILE" | tail -n1)";    [[ -n "$v" ]] && APP_NAME="$v"
            v="$(sed -n 's|^APP_TAGLINE=||p' "$ENV_FILE" | tail -n1)"; APP_TAGLINE="$v"
            v="$(sed -n 's|^EXTENSIONS=||p' "$ENV_FILE" | tail -n1)";  EXTENSIONS="$v"
            v="$(sed -n 's|^PORT=||p' "$ENV_FILE" | tail -n1)";        [[ -n "$v" ]] && APP_PORT="$v"
            MCP_PORT=$((APP_PORT + 2)); MCP_API_BASE="http://127.0.0.1:$APP_PORT"
            GRAPHDB_PORT=$((APP_PORT + 3))
            info "A 의 설정을 받았습니다 — $APP_NAME · 포트 $APP_PORT · 확장 기본값 ${EXTENSIONS:-없음}"
            cmd_db standby
            cmd_install
            cat <<MSG

[OK] 대기(B) 설치 끝. 양쪽에서  sudo ./deploy.sh status  로 확인하세요 —
     이 서버는 「역할: 대기 · streaming ← $PEER_IP」 여야 합니다.
MSG
            ;;
        *)
            cmd_install
            ;;
    esac
    echo "[$(date -Is)] setup 끝"
}

# ───────────────────────── remove — 인스턴스 지우기 ─────────────────────────
# 리허설로 올린 것을 치우거나 플랫폼을 내릴 때. **공용 폴더(DATA_DIR)는 안 지운다** — 첨부와 백업은
# 사람이 보고 지우는 것이다. 이름을 그대로 쳐야 진행된다(reset 과 같은 무늬).
cmd_remove() {
    cat <<MSG

  ⚠ 인스턴스 삭제 — $APP_NAME ($APP_SLUG). 다음이 **전부 사라집니다**:
      유닛     : $SERVICE_NAME · $WORKER_SERVICE_NAME · $MCP_SERVICE_NAME · $SYNC_SERVICE_NAME.timer · $BACKUP_SERVICE_NAME.timer
      DB       : $DB_NAME 과 역할 $DB_USER (이 서버의 PostgreSQL 이 주일 때)
      설치 폴더: $INSTALL_DIR (SIF · .env · 로그$( [[ -z "$DATA_DIR" ]] && echo ' · 첨부' ))
      기록     : $INSTANCES_DIR/$APP_SLUG.conf
  남기는 것: $( [[ -n "$DATA_DIR" ]] && echo "공용 폴더 $DATA_DIR (첨부 · 백업 · .env)" || echo "없음" ). 호스트 설정(/etc/platform-ha.conf · pg-ha)도 그대로.

MSG
    read -r -p "정말 진행하려면 '$APP_SLUG' 을 그대로 입력하세요: " confirm
    [[ "$confirm" == "$APP_SLUG" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."

    local unit
    for unit in "$SERVICE_NAME.service" "$WORKER_SERVICE_NAME.service" "$MCP_SERVICE_NAME.service" "$SYNC_SERVICE_NAME.timer" \
                "$SYNC_SERVICE_NAME.service" "$BACKUP_SERVICE_NAME.timer" "$BACKUP_SERVICE_NAME.service" \
                "$GRAPHCOPY_SERVICE_NAME.timer" "$GRAPHCOPY_SERVICE_NAME.service" "$GRAPHDB_SERVICE_NAME.service" \
                "$RDFCOPY_SERVICE_NAME.timer" "$RDFCOPY_SERVICE_NAME.service"; do
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "/etc/systemd/system/$unit"
    done
    systemctl daemon-reload
    info "유닛 삭제"
    if pg_in_recovery; then
        warn "이 서버의 DB 는 대기라 DB 는 여기서 못 지웁니다 — 주 서버에서 remove 하면 복제로 함께 사라집니다."
    else
        sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DROP DATABASE IF EXISTS "$DB_NAME";
-- 임시 파일 상한 권한(grant_temp_limit)이 남아 있으면 역할을 못 지운다(PostgreSQL 15+).
DO \$\$ BEGIN
    IF current_setting('server_version_num')::int >= 150000
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER') THEN
        EXECUTE 'REVOKE SET ON PARAMETER temp_file_limit FROM "$DB_USER"';
    END IF;
END \$\$;
DROP ROLE IF EXISTS "$DB_USER";
SQL
        info "DB · 역할 삭제: $DB_NAME"
    fi
    rm -rf "$INSTALL_DIR"
    rm -f "$INSTANCES_DIR/$APP_SLUG.conf"
    [[ -n "$LB_MODE" && "$LB_MODE" == "local" ]] && rm -f "/etc/nginx/platforms.d/$APP_SLUG.conf" "/etc/nginx/conf.d/${APP_SLUG}-upstream.conf" && { nginx -t >/dev/null 2>&1 && systemctl reload nginx || true; }
    echo
    echo "[OK] $APP_SLUG 를 지웠습니다.$( [[ -n "$DATA_DIR" ]] && echo " 공용 폴더 $DATA_DIR 는 남아 있습니다." )"
}

# 아무것도 바꾸지 않고 결과만 — ETC=<폴더> 를 주면 거기 쓰고, 없으면 임시 폴더에 쓴 뒤 화면에 보여 준다.
cmd_render() {
    local show=0
    if [[ -z "${ETC:-}" ]]; then ETC="$(mktemp -d)"; show=1; fi
    local tpl unit
    mkdir -p "$ETC/etc/systemd/system"
    # 설정 파일도 그 아래에 — 실제 배포가 남길 것과 같은 모양을 본다.
    instance_save; ha_save
    for tpl in app.service worker.service sync.service metrics.service backup.service \
               graphdb.service graphcopy.service rdfcopy.service; do
        [[ -f "$HERE/$tpl.template" ]] || continue
        case "$tpl" in
            app.service)       unit="$SERVICE_NAME.service" ;;
            worker.service)    unit="$WORKER_SERVICE_NAME.service" ;;
            sync.service)      unit="$SYNC_SERVICE_NAME.service" ;;
            metrics.service)   unit="$METRICS_SERVICE_NAME.service" ;;
            graphdb.service)   unit="$GRAPHDB_SERVICE_NAME.service" ;;
            graphcopy.service) unit="$GRAPHCOPY_SERVICE_NAME.service" ;;
            rdfcopy.service)   unit="$RDFCOPY_SERVICE_NAME.service" ;;
            *)                 unit="$BACKUP_SERVICE_NAME.service" ;;
        esac
        render_unit_paths "$HERE/$tpl.template" > "$ETC/etc/systemd/system/$unit"
    done
    render_lb
    if [[ $show -eq 1 ]]; then
        find "$ETC" -type f | sort | while read -r f; do echo "### ${f#"$ETC"}"; cat "$f"; echo; done
    else
        echo "렌더 결과: $ETC"
    fi
}

cmd_auto() {
    if [[ -f "$INSTALL_DIR/app.sif" && -f "$ENV_FILE" && -f "$SERVICE_UNIT" ]]; then
        info "기존 설치를 찾았습니다 → update"
        cmd_update
    else
        info "새 설치 → install"
        cmd_install
    fi
}

usage() {
    cat <<MSG
$APP_NAME 배포 스크립트 ($VERSION)

  sudo ./deploy.sh [setup|prepare|install|update|restart|reset|status]

  setup     **처음이면 이것.** 물음에 답하면 prepare → (DB 주/대기) → install 을 알아서
  prepare   최초 1회: apt 패키지, apptainer(공식 PPA), postgres, DB 역할·DB
  install   SIF + .env + systemd, 마이그레이션, 시드, 기동
  update    SIF 교체 + 마이그레이션 + 재시작 (자료 그대로)
  reset     DB·첨부 초기화 (파괴적)
  remove    이 인스턴스를 지운다 — 유닛 · DB · 설치 폴더 (공용 폴더는 남김, 파괴적)
  status    서비스 상태 + health (+ 이중화 · DB 주/대기)
  restart   앱 · 작업 워커 · MCP 를 함께 재시작 — **`.env` 를 고쳤으면 이것**
  start|stop  같은 묶음을 켜고 끈다
  units     그 묶음에 무엇이 들어 있는지만 본다 (root 없이)
  (없으면)  자동: 처음이면 install, 아니면 update

  이중화(서버 두 대) — README 「이중화」:
  db-primary              이 서버의 PostgreSQL 을 주로 (복제 계정 · 감시 · 원복 잠금)
  db-standby [--from IP]  이 서버의 PostgreSQL 을 대기로 (데이터는 주에서 새로 받는다)
  db-promote              대기를 주로 (장애)      db-demote  주를 곱게 내림 (계획 전환)
  db-status               역할 · 복제 지연 · VIP
  lb                      메인 서버용 nginx 조각 · keepalived(DB VIP)를 지금 설정으로 다시 만들고 반영

  pgvector                뜻으로 찾기의 확장(pgvector)만 — 패키지 + 확장(ADR 0050). install · update 가 돈다(실패해도
                          안 멈춤 — 서버 화면이 말한다). 고친 뒤 이것만 다시
  ollama                  임베딩 모델(Ollama · bge-m3)만 다시 — install · update 가 끝에 돈다(실패해도 안 멈춤).
                          폐쇄망이면 임베딩 꾸러미(build_ai_bundle.sh)를 번들 안 ai/ 에 풀거나 AI_BUNDLE=<폴더>
  rerank                  리랭커(llama.cpp · bge-reranker-v2-m3, ADR 0072)만 다시 — install · update 가 끝에
                          돈다(실패해도 안 멈춤 — 검색은 거리로만). 임베딩 꾸러미의 ai/rerank/ 에서 깐다

  pg-tune [--apply]       PostgreSQL 서버 설정을 이 서버의 메모리 · CPU 로 맞춘다(기본은 보여 주기만 —
                          ADR 0031). 공유 버퍼 등은 재시작해야 바뀐다. 이중화면 두 서버 다. --help 로 옵션

지금 설정 (env 로 덮을 수 있음):
  APP_SLUG    = $APP_SLUG   (APP_NAME="$APP_NAME" EXTENSIONS=${EXTENSIONS:-없음}) — 다른 인스턴스는 APP_SLUG=<slug>
  OPERATOR    = $OPERATOR
  INSTALL_DIR = $INSTALL_DIR
  DATA_DIR    = ${DATA_DIR:-(없음 — 단독 서버, 전부 INSTALL_DIR)}
  DB_NAME     = $DB_NAME @ $DB_HOST
  DB_USER     = $DB_USER
  APP_PORT    = $APP_PORT
  MCP_ENABLED = $MCP_ENABLED   (MCP_HOST=$MCP_HOST MCP_PORT=$MCP_PORT MCP_API_BASE=$MCP_API_BASE)
  GRAPHDB     = $GRAPHDB_ENABLED   (127.0.0.1:$GRAPHDB_PORT · 힙 $GRAPHDB_HEAP · 페이지 캐시 $GRAPHDB_PAGECACHE · $GRAPHDB_HOST_DIR)
  graph-copy  그래프 사본을 지금 다시 싣는다(끝날 때까지 기다린다 — 앞 판이 그동안 답한다)
  RDFSTORE    = $RDFSTORE_ENABLED   (SPARQL 사본 · $RDFSTORE_HOST_DIR — 웹은 읽기 전용)
  NIGHTLY_SLOTS = $NIGHTLY_SLOTS   (서버 하나의 밤 작업 자리 — 설치 모두가 함께, 빈 자리를 잡은 것만 돈다)
  rdf-copy    SPARQL 사본을 지금 다시 싣는다(끝날 때까지 기다린다 — 되면 바뀐 것만, --full 이면 통째로)
  HA_ROLE     = ${HA_ROLE:-(없음)}   PEER_IP=$PEER_IP DB_VIP=${DB_VIP:-(없음)} PUBLIC_HOST=$PUBLIC_HOST LB_MODE=$LB_MODE${WEB_VIP:+ WEB_VIP=$WEB_VIP}

  HWAX 포털에 붙이기 — sudo PORTAL_JWKS_URL=<포털 JWKS> PORTAL_LAUNCH_URL=<포털>/launch/<id> ./deploy.sh update
    (준 것만 .env 에 적는다 · 빈 값이면 비운다 · PUBLIC_PATH/TRUST_PROXY 가 없으면 /<slug> · true 를 더한다)
  hwax-request  포털 담당에게 보낼 연동 요청서를 이 설치의 값으로 채워 $INSTALL_DIR/HWAX-연동요청서.md 에
                (게이트웨이 위임 비밀이 .env 에 없으면 만든다 — 비밀 · 내부 주소는 파일에 안 쓴다)
MSG
}

case "${1:-}" in
    setup)          shift; cmd_setup "$@" ;;
    remove)         cmd_remove ;;
    prepare)        cmd_prepare ;;
    install)        cmd_install ;;
    update)         cmd_update  ;;
    reset)          cmd_reset   ;;
    status)         cmd_status  ;;
    units)          cmd_units ;;
    restart)        cmd_service restart ;;
    start)          cmd_service start   ;;
    stop)           cmd_service stop    ;;
    db-primary)     shift; ensure_dirs; cmd_db primary "$@" ;;
    db-standby)     shift; [[ "${1:-}" == "--from" ]] && shift; ensure_dirs; cmd_db standby "${1:-}" ;;
    db-promote)     cmd_db promote ;;
    db-demote)      cmd_db demote ;;
    db-status)      cmd_db status ;;
    lb)             ensure_dirs; setup_lb ;;
    pg-tune)        shift; exec "$HERE/pg-tune.sh" "$@" ;;
    pgvector)       ensure_vector || err "pgvector 를 갖추지 못했습니다 — 위의 경고를 보세요" ;;
    ollama)         [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — 먼저 install 하세요"
                    setup_embedding || err "임베딩 모델을 갖추지 못했습니다 — 위의 경고를 보세요" ;;
    rerank)         [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — 먼저 install 하세요"
                    setup_rerank || err "리랭커를 갖추지 못했습니다 — 위의 경고를 보세요" ;;
    render)         cmd_render ;;
    hwax-request)   cmd_hwax_request ;;
    graph-copy)     cmd_graph_copy ;;
    rdf-copy)       shift; cmd_rdf_copy "$@" ;;
    ""|auto)        cmd_auto    ;;
    -h|--help|help) usage       ;;
    *)              usage; exit 1 ;;
esac
