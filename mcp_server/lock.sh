#!/usr/bin/env bash
# MCP 서버의 **의존 잠금**(`requirements.lock`)을 다시 만든다(ADR 0113).
#
#   ./mcp_server/lock.sh              requirements.txt 의 범위를 고쳤을 때 — 있는 고정은 되도록 둔다
#   ./mcp_server/lock.sh --upgrade    범위 안의 최신으로 — 의존의 보안 고침을 받을 때
#
# `requirements.txt` 는 범위(`mcp>=1.27,<2`)만 적어, 같은 커밋도 받은 날에 따라 다른 판이 깔렸다 — CI 가
# 시험한 것과 운영 서버에 깔린 것이 달랐다. 잠금은 판과 **해시**까지 고정하고 CI · 번들(휠 받기) ·
# deploy.sh(휠 깔기)가 모두 이것으로 깐다(`--require-hashes`). 운영 서버의 파이썬(번들의 `mcp_python`,
# 지금 3.12)으로 푼다 — 판마다 따라오는 의존이 다르다.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY="${LOCK_PYTHON:-python3.12}"
command -v "$PY" >/dev/null || { echo "오류: $PY 가 없습니다 — 운영 서버와 같은 파이썬으로 풉니다(LOCK_PYTHON 으로 바꿀 수 있다)"; exit 1; }
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
"$PY" -m venv "$TMP/venv"
"$TMP/venv/bin/pip" install -q pip-tools
CUSTOM_COMPILE_COMMAND="./mcp_server/lock.sh" "$TMP/venv/bin/pip-compile" --quiet \
    --generate-hashes --strip-extras --no-emit-index-url \
    --output-file requirements.lock "$@" requirements.txt
echo "[OK] mcp_server/requirements.lock — $(grep -c '==' requirements.lock)개 고정"
