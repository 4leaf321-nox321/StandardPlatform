"""자동 파이프라인의 **바뀔 수 있는 결정**을 한 곳에(ADR 0124 — 규격의 「답이 오기 전에는
권장안으로 만들되, 바꿀 수 있게 한 곳에 둔다」).

설치마다 다른 값 가운데 서비스 계정 이메일은 `.env`(`AUTOPIPE_SERVICE_EMAIL`)이고, 과제 타입 ·
단계 칸 · 대응표 · 결과 타입은 서버 화면의 설정(`models.AutopipeSetting`)이다. 코드의
결정(범위 · 낱말 · 칸 이름 · 해시 규칙)은 여기다. 다른 곳은 이 이름들을 부를 뿐 값을 다시
적지 않는다 — 두 벌로 적으면 한쪽만 고쳐진다.

이 파일은 설정과 표준 라이브러리만 부른다 — 인증(`auth/delegation.py`)이 범위를 좁히려고
이것을 부르므로, 여기서 서비스 · 모델을 부르면 서로를 부르는 고리가 생긴다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Literal

from app.config import Settings

# --- 서비스 계정과 범위(규격 3.5 — 필요한 범위만, 관리자 권한은 주지 않는다) ----------

#: 자동 파이프라인의 읽기 — `GET /api/autopipe/…` 와 읽기인 POST(`/api/autopipe/check`).
READ_SCOPE = "autopipe:read"
#: 결과 기록 — `POST /api/autopipe/runs`.
SUBMIT_SCOPE = "autopipe:submit"
#: 서비스 계정의 토큰이 받는 범위 **전부** — `read`(이 설치의 모든 읽기)도, 다른 쓰기도
#: 없다.
SERVICE_SCOPES: tuple[str, ...] = (READ_SCOPE, SUBMIT_SCOPE)


def service_email(settings: Settings) -> str:
    """설정의 서비스 계정 이메일 — 로그인 아이디와 같은 모양(앞뒤 공백 뗌 · 소문자)."""
    return settings.autopipe_service_email.strip().lower()


def is_service_email(email: str | None, settings: Settings) -> bool:
    wanted = service_email(settings)
    return bool(wanted) and (email or "").strip().lower() == wanted


# --- profile ------------------------------------------------------------------------

#: 이 플랫폼의 profile 하나 — 해석 결과를 허브 객체로 적는다(규격 SP-AP4).
PROFILE_ID = "record-result"
PROFILE_LABEL = "허브에 해석 결과 기록"
PROFILE_DESCRIPTION = (
    "앞 단계(SimEngBay)의 결과 봉투를 받아 허브 객체 「해석 결과」 를 「확인 전」 으로 "
    "만들고 과제에 잇는다. 판정하지 않는다 — 확정 · 반려는 사람이 한다."
)

# --- 계약의 낱말(정본 계약 v1.3 §2) -------------------------------------------------

State = Literal["queued", "running", "done", "failed", "cancelled"]
Verdict = Literal["pass", "fail", "marginal", "unknown"]
VERDICTS: tuple[str, ...] = ("pass", "fail", "marginal", "unknown")
#: `missing[].kind`.
MissingKind = Literal["project_key", "revision", "input", "human_input", "infra", "permission"]

#: `idem_key` — 엔진이 만드는 64자 소문자 16진수. `fullmatch` 로 본다.
IDEM_KEY = re.compile(r"[0-9a-f]{64}")

#: 개발 단계 코드 — `pre` · `dv1` … `dvr` · `pv1` … `pvr` · `pra` · `mp`(`dv` · `pv`
#: 뒤는 1~99 또는 `r`).
REVISION_CODE = re.compile(r"pre|dv(?:[1-9][0-9]?|r)|pv(?:[1-9][0-9]?|r)|pra|mp")


def is_revision_code(value: str) -> bool:
    return bool(REVISION_CODE.fullmatch(value))


def revision_code(raw: Any, mapping: Mapping[str, str]) -> str | None:
    """과제의 단계 값 → 계약 코드. **모르면 None** — 비슷한 코드로 넘겨짚지 않는다(규격
    3.1).

    1. 대응표(관리자가 적은 원래 값 → 코드)에 있으면 그 코드.
    2. 값이 이미 계약 코드면 그대로 — datarelay 가 레시피에서 바꿔 넣은 경우다. 짐작이
       아니라 같은 글자다.
    3. 그 밖은 None.

    앞뒤 공백만 뗀다. 대소문자는 대응표를 볼 때만 무시한다(「DV1」 을 대응표에 적지
    않았으면 None)."""
    if raw is None:
        return None
    if isinstance(raw, list):
        # 여러 값 칸은 단계가 아니다 — 하나만 있을 때만 그것으로 본다.
        if len(raw) != 1:
            return None
        raw = raw[0]
    if not isinstance(raw, str | int | float) or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text:
        return None
    folded = {one.strip().casefold(): code for one, code in mapping.items()}
    mapped = folded.get(text.casefold())
    if mapped is not None:
        return mapped if is_revision_code(mapped) else None
    return text if is_revision_code(text) else None


# --- auto_changes -------------------------------------------------------------------

#: `inputs[].kind` — 허브의 과제(`ref` 는 `<과제 타입 slug>:<key>`).
INPUT_KIND = "hub_task"
DEFAULT_CHANGES_LIMIT = 200
MAX_CHANGES_LIMIT = 500


def input_sha256(key: str, revision: str | None, inputs: Mapping[str, Any]) -> str:
    """과제의 입력 해시 — **설정에 적은 칸만으로**(규격 SP-AP2 「되돌이 금지」).

    관계 · 결과 · 수정 시각 · 이름은 넣지 않는다. 결과를 적으면 과제에 관계가 생기는데,
    그것이 해시를 바꾸면 엔진이 다시 돌고 또 결과를 적어 끝없이 돈다. 단계 코드는 넣는다
    — 단계가 바뀌면 다시 돌아야 한다. 칸의 값은 저장된 그대로(참조 칸이면 상대의 id)다 —
    이름이 바뀌어도 해시는 그대로다."""
    body = {"key": key, "revision": revision, "inputs": dict(inputs)}
    text = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 앞 단계 봉투 --------------------------------------------------------------------

#: `artifacts[].kind` 가 `<앱>_study` 면 그 앱의 봉투다.
STUDY_SUFFIX = "_study"
#: 판정이 늘 `unknown` 인 앱 — 결과 객체를 만들지 않고 「원본 위치」 에만 남긴다(규격
#: SP-AP4).
SOURCE_ONLY_APPS: tuple[str, ...] = ("compcore",)
#: 봉투에서 앱을 못 가리면.
UNKNOWN_APP = "unknown"


def app_of(envelope: Mapping[str, Any]) -> str:
    """봉투를 낸 앱 — `artifacts[].kind` 의 `<앱>_study`. 못 가리면 `unknown`."""
    for one in envelope.get("artifacts") or []:
        kind = one.get("kind") if isinstance(one, Mapping) else None
        if (
            isinstance(kind, str)
            and kind.endswith(STUDY_SUFFIX)
            and len(kind) > len(STUDY_SUFFIX)
        ):
            return kind[: -len(STUDY_SUFFIX)]
    return UNKNOWN_APP


# --- 「해석 결과」 타입 --------------------------------------------------------------

DEFAULT_RESULT_SLUG = "auto_result"
DEFAULT_RESULT_LABEL = "해석 결과"
DEFAULT_RELATION_SLUG = "auto_result_of"
DEFAULT_RELATION_LABEL = "과제"
DEFAULT_RELATION_INVERSE = "해석 결과"

#: 확인 칸 — 상태 흐름(ADR 0121)이 지킨다. 처음 값이 「확인 전」 이다(규격 D4).
REVIEW_KEY = "review"
REVIEW_OPEN = "확인 전"
REVIEW_CONFIRMED = "확정"
REVIEW_REJECTED = "반려"
REVIEW_VALUES: tuple[str, ...] = (REVIEW_OPEN, REVIEW_CONFIRMED, REVIEW_REJECTED)

#: 결과 타입의 칸 — (키, 이름, 종류, 고를 값). 관리자가 고른 타입도 이 키 · 종류를 모두
#: 가져야 한다.
RESULT_FIELDS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("verdict", "판정", "enum", VERDICTS),
    (REVIEW_KEY, "확인", "enum", REVIEW_VALUES),
    ("project_key", "과제 key", "text", ()),
    ("revision", "개발 단계", "text", ()),
    ("app", "앱", "text", ()),
    ("profile", "profile", "text", ()),
    ("app_version", "앱 판", "text", ()),
    ("run_ref", "앱의 실행 id", "text", ()),
    ("finished_at", "끝난 시각", "datetime", ()),
    ("metrics", "주요 수치", "text_long", ()),
    ("sources", "원본 위치", "text_long", ()),
    ("notes", "메모", "text_long", ()),
)

#: 결과 객체의 식별자 머리 — `auto-` + `idem_key` 앞 24자(규격 SP-AP3).
KEY_PREFIX = "auto-"
KEY_IDEM_CHARS = 24
_KEY_TAIL = re.compile(r"-[0-9]+")


def result_key(idem_key: str, order: int) -> str:
    """판정한 봉투 차례(1부터)의 결과 객체 식별자 — 첫째는 `auto-<24자>`, 그다음은
    `-2` …"""
    base = KEY_PREFIX + idem_key[:KEY_IDEM_CHARS]
    return base if order == 1 else f"{base}-{order}"


def run_key(key: str) -> str | None:
    """결과 객체 식별자 → 그 실행의 첫째 식별자(`auto-<24자>`). 자동 결과가 아니면
    None."""
    size = len(KEY_PREFIX) + KEY_IDEM_CHARS
    if not key.startswith(KEY_PREFIX) or len(key) < size:
        return None
    base, rest = key[:size], key[size:]
    if rest and not _KEY_TAIL.fullmatch(rest):
        return None
    return base


# --- 결과 봉투의 모양 ----------------------------------------------------------------

#: 단위 없는 개수(계약 — 「단위 없는 개수는 "개"」).
COUNT_UNIT = "개"
#: 결과 봉투의 `artifacts[].kind` — 결과 객체의 화면 주소.
RESULT_ARTIFACT_KIND = "hub_object"
#: 기록 단계의 메모 — 상태는 그때의 확인 값이다.
NOTE_RECORDED = "기록 단계라 판정하지 않는다. 상태는 {review}이다"
NOTE_DELETED = "결과 객체 {key} 를 사람이 삭제했다 — 다시 생성하지 않는다"
#: 관계의 근거(`evidence_note`, 500자).
EVIDENCE = (
    "자동 파이프라인 — 앱 {app} · profile {profile} · 실행 id {run_ref} · 앱 판 {version}"
)
#: 봉투 하나를 몇 글자까지 받나 — 계약은 100만 자를 넘는 봉투를 버린다.
MAX_ENVELOPE_CHARS = 1_000_000
#: 긴 글 칸 하나에 담을 글자 상한 — 수치 표 · 원본 위치 · 메모가 객체를 끝없이 키우지
#: 않게.
MAX_TEXT_CHARS = 20_000
