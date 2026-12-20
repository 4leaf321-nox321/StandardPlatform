"""인증 로직.

오류는 전부 AppError 로 던진다 — 응답을 만드는 경로가 곧 로그를 남기는 경로여야
"원인이 로그에 안 남는" 실패가 재발하지 않는다.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import math
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.auth import security
from app.modules.auth.models import LoginThrottle, PersonalAccessToken, RefreshToken
from app.modules.auth.schemas import PatOut, UserOut, WorkspaceMembershipOut
from app.modules.autopipe import policy as autopipe_policy
from app.modules.server import services as server_services
from app.modules.workspaces import services as workspaces
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared import audit, scopes
from app.shared.errors import AppError, Forbidden, NotFound, code
from app.shared.permissions import sees_everything

_INVALID_LOGIN = "이메일 또는 비밀번호가 올바르지 않습니다."

#: 임시 비밀번호(`must_change_password`)인 사람에게 — 그 로그인 세션이 열어 둔 길(내 정보 ·
#: 비밀번호 변경 · 로그아웃, `shared/auth.py`) 밖을 부를 때와 액세스 토큰을 발급하려 할 때
#: (AUTH-0110, 2026-12-19 점검 B7).
MUST_CHANGE_PASSWORD_MESSAGE = (
    "임시 비밀번호를 먼저 변경하세요 — 변경하기 전에는 내 정보 조회 · 비밀번호 변경 · "
    "로그아웃만 할 수 있고 액세스 토큰도 발급할 수 없습니다(화면에서 로그인하면 변경 화면이 "
    "열립니다)."
)

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def ensure_can_sign_in(user: User) -> None:
    """로그인을 막아야 하면 사유에 맞는 오류를 던진다.

    "왜 안 되는지" 를 구분해 주는 것이 중요하다. 승인 대기 중인 사람에게 "비활성
    계정" 이라고만 하면 관리자에게 무엇을 요청해야 할지 알 수 없다.
    """
    if user.deleted_at is not None:
        raise Forbidden(code("AUTH", 2), "삭제된 계정입니다. 관리자에게 문의하세요.")
    if user.status == "pending":
        raise Forbidden(
            code("AUTH", 8),
            "가입 승인 대기 중입니다. 관리자가 승인하면 로그인할 수 있습니다.",
        )
    if user.status != "active":
        raise Forbidden(code("AUTH", 2), "정지된 계정입니다. 관리자에게 문의하세요.")
    refuse_service_session(user)


def refuse_service_session(user: User) -> None:
    """**자동 파이프라인 서비스 계정은 화면(세션)으로 쓰지 않는다**(ADR 0124, AUTH-0111).

    세션에는 범위가 없어 그 계정의 권한이 모두 열린다 — 서비스 계정의 토큰을 자동 도구의
    범위(`autopipe:read` · `autopipe:submit`)로만 좁힌 것이 화면 로그인 하나로 풀린다. 비밀번호
    로그인 · 포털 로그인 · 세션 갱신 · 세션으로 부르는 요청이 모두 이 길을 지난다."""
    if autopipe_policy.is_service_email(user.email, get_settings()):
        raise Forbidden(
            code("AUTH", 111),
            "이 계정은 자동 파이프라인의 서비스 계정이라 화면으로 로그인하지 않습니다 — "
            "포털의 자동 파이프라인 엔진만 이 계정을 사용합니다.",
            details={"reason": "service_account"},
        )


# --- 로그인 -----------------------------------------------------------------


def login_delay_seconds(failures: int) -> float:
    """이번 실패가 몇 번째인가 -> 그 아이디의 다음 시도를 몇 초 동안 받지 않을까. 문턱 전은 0.

    **잠금은 없다** — 관리자 복구가 서버 콘솔뿐인 시스템에서 잠금은 자해다. 막는 시간은
    길어야 `LOGIN_DELAY_MAX_SECONDS` 라 비밀번호를 아는 사람은 한 번 기다리면 된다. 무차별
    시도는 막힘이 풀리는 순간마다 프로세스 하나에서 아이디당 `LOGIN_SLOTS_PER_ID` 번까지만
    비밀번호를 견준다 — 워커 넷 · 서버 둘이면 막는 시간이 상한(기본 30초)에 이른 뒤 30초에
    16번, 시간당 1,900번 남짓이다.
    """
    settings = get_settings()
    over = failures - settings.login_delay_after + 1
    if over <= 0:
        return 0.0
    return float(
        min(settings.login_delay_step_seconds * over, settings.login_delay_max_seconds)
    )


#: 한 프로세스에서 동시에 도는 로그인 확인의 상한 — 아이디 하나에 · 전부에(2026-12-19 점검
#: B2). 로그인은 동기 라우트라 스레드 자리(anyio 기본 프로세스마다 40)를 쓰고, 화면 · MCP ·
#: 헬스체크도 같은 자리를 쓴다 — 로그인이 그 자리를 다 쥐지 못하게 한다. 막힌 동안에는
#: 비밀번호를 견주지 않으므로 한 번은 수 ms 이고, 견줘도 bcrypt 한 번(1초 안)이다.
#:
#: **원격 주소로는 세지 않는다.** 포털 뒤(`TRUST_PROXY`)면 서버(uvicorn)가 `X-Forwarded-For` 의
#: 맨 앞을 원격 주소로 쓰므로 누구나 바꿔 적을 수 있고, 프록시 뒤인데 끄면 모두가 프록시 주소
#: 하나다 — 주소로 세면 비껴가거나 아래의 「전부」 와 같아진다.
LOGIN_SLOTS_PER_ID = 2
LOGIN_SLOTS = 8
#: 자리가 없을 때의 「다시 해 주세요」 까지(초, `Retry-After`).
RETRY_AFTER_LOGIN_BUSY = 1
#: 실패 하나가 지우는 지난 줄의 상한 — 공격이 끝나고 한참 조용하다 온 실패 하나가 쌓인 줄을
#: 한꺼번에 지우느라 오래 쥐지 않게.
_SWEEP_LIMIT = 500


class _LoginSlots:
    """지금 이 프로세스에서 도는 로그인 확인 — 아이디(열쇠)마다 · 전부. 자리가 없으면 기다리지
    않고 곧바로 429(기다리게 하면 그 기다림이 다시 스레드를 쥔다)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: dict[str, int] = {}
        self._total = 0

    @contextlib.contextmanager
    def hold(self, key: str) -> Iterator[None]:
        with self._lock:
            mine = self._held.get(key, 0)
            free = mine < LOGIN_SLOTS_PER_ID and self._total < LOGIN_SLOTS
            if free:
                self._held[key] = mine + 1
                self._total += 1
        if not free:
            raise AppError(
                code("AUTH", 22),
                f"지금 로그인 요청이 몰려 있습니다 — {RETRY_AFTER_LOGIN_BUSY}초 뒤에 다시 해 "
                "주세요.",
                status=429,
                details={"retry_after": RETRY_AFTER_LOGIN_BUSY},
                headers={"Retry-After": str(RETRY_AFTER_LOGIN_BUSY)},
            )
        try:
            yield
        finally:
            with self._lock:
                left = self._held[key] - 1
                if left:
                    self._held[key] = left
                else:
                    del self._held[key]
                self._total -= 1


_login_slots = _LoginSlots()


def _refuse_while_blocked(db: Session, key: str) -> None:
    """그 아이디가 막힌 동안이면 **비밀번호를 견주지 않고** 곧바로 429 와 `Retry-After`.

    재우던 때(`time.sleep`, 2~30초)는 늦춘 요청 하나가 그동안 스레드를 쥐어, 아는 아이디 하나에
    틀린 비밀번호를 동시에 수백 번 보내면 프로세스의 스레드 자리가 잠든 요청으로 다 차 화면 ·
    MCP · 헬스체크까지 멈췄다 — 사본 서버에서 다른 사람의 일반 API 가 0.02초에서 28.9초가
    됐다(2026-12-19 점검 B2). 맞는 비밀번호도 막힌 동안은 기다린다 — 견주지 않으므로 알 수
    없다."""
    until = db.scalar(select(LoginThrottle.blocked_until).where(LoginThrottle.key == key))
    now = _now()
    if until is None or until <= now:
        return
    wait = max(1, math.ceil((until - now).total_seconds()))
    raise AppError(
        code("AUTH", 21),
        f"로그인 실패가 잇달아 이 아이디는 잠시 로그인을 받지 않습니다 — {wait}초 뒤에 "
        "다시 해 주세요.",
        status=429,
        details={"retry_after": wait},
        headers={"Retry-After": str(wait)},
    )


def _note_failure(db: Session, key: str, user: User | None) -> None:
    """실패를 세고, 문턱부터는 그 아이디의 다음 시도를 몇 초 동안 막는다. 창이 지났으면
    처음부터.

    **계정이 있든 없든 입력한 아이디로 센다**(2026-12-19 점검 B8) — 계정 행에 세던 때는 있는
    아이디만 5번째 응답부터 2초 넘게 늦어, 후보 아이디마다 대여섯 번 틀려 보면 있는 아이디가
    갈렸다(없는 아이디는 늘 0.2초). 「응답 시간으로 계정 존재 여부가 새지 않게」 맞춘 것을
    늦추기가 물렀다.

    **실패 횟수를 먼저 커밋하고, 감사는 그 뒤에 따로 남긴다.** 감사가 곧 변경과 같은
    트랜잭션이라는 규칙(`shared/audit.py`)의 예외다 — 이 횟수는 사람이 본 변경이 아니라
    막기의 근거이고, 막기는 감사보다 앞선다. 한 트랜잭션이던 때 감사 저장 하나가
    실패하면(41자 넘는 요청 ID 가 감사의 요청 ID 칸에 안 들어갔다) 횟수 증가도 함께 롤백되어
    횟수가 문턱 앞에 멈췄고, 늦추기는 영영 시작되지 않은 채 틀리면 곧바로 500 이었다
    (2026-12-19 점검 B1). 감사를 못 남기면 app.log 에 남기고 이번 실패는 그대로 막는다.
    감사는 있는 계정에만 남긴다 — 없는 아이디에는 가리킬 계정이 없다."""
    settings = get_settings()
    now = _now()
    window = timedelta(minutes=settings.login_failure_window_minutes)
    # 지난 줄부터 지운다 — **따로 커밋하고, 남이 쥔 줄은 건너뛴다**(SKIP LOCKED). 아래 줄을 쥔
    # 채 지우거나 남의 지우기 · 세기를 기다리면, 동시에 실패한 여럿이 서로를 기다리며 스레드를
    # 쥔다. 한 번에 지우는 줄도 한정한다 — 실패 하나가 줄을 하나만 만드니 그래도 쌓이지 않는다.
    expired = (
        select(LoginThrottle.key)
        .where(LoginThrottle.expires_at < now)
        .limit(_SWEEP_LIMIT)
        .with_for_update(skip_locked=True)
    )
    db.execute(delete(LoginThrottle).where(LoginThrottle.key.in_(expired.scalar_subquery())))
    db.commit()
    # 동시에 틀린 여럿이 하나도 잃지 않게 DB 가 센다(그 줄의 잠금이 차례를 세운다).
    failures = db.execute(
        pg_insert(LoginThrottle)
        .values(key=key, failures=1, expires_at=now + window)
        .on_conflict_do_update(
            index_elements=[LoginThrottle.key],
            set_={
                "failures": case(
                    (LoginThrottle.expires_at < now, 1),
                    else_=LoginThrottle.failures + 1,
                ),
                "expires_at": func.greatest(LoginThrottle.blocked_until, now + window),
            },
        )
        .returning(LoginThrottle.failures)
    ).scalar_one()
    delay = login_delay_seconds(failures)
    if delay > 0:
        until = now + timedelta(seconds=delay)
        db.execute(
            update(LoginThrottle)
            .where(LoginThrottle.key == key)
            .values(
                blocked_until=func.greatest(LoginThrottle.blocked_until, until),
                expires_at=func.greatest(LoginThrottle.expires_at, until),
            )
        )
    db.commit()
    if user is not None and failures == settings.login_delay_after:
        # 문턱을 넘는 순간 한 번만 — 실패마다 남기면 감사 기록이 넘친다.
        try:
            audit.record(
                db,
                action=audit.LOGIN_THROTTLED,
                actor=None,
                target_table="users",
                target_id=user.id,
                target_label=user.email,
                changes={"failed_logins": failures},
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception(
                "로그인 시도 제한 감사를 남기지 못했습니다 — 막기는 그대로 (%s)", user.id
            )


def forget_login_failures(db: Session, login_id: str) -> None:
    """그 아이디의 잇단 실패 · 막힘을 지운다 — 맞는 비밀번호로 들어왔을 때 · 관리자가
    비밀번호를 초기화할 때 · 콘솔 복구 도구(`scripts/set_admin.py`). **커밋하지 않는다.**"""
    key = security.login_key(normalize_login_id(login_id))
    db.execute(delete(LoginThrottle).where(LoginThrottle.key == key))


def normalize_login_id(email: str) -> str:
    """로그인 아이디를 저장 · 조회하는 모양 — 앞뒤 공백을 떼고 소문자로.

    가입 · 관리자 생성 · 로그인이 **이 하나를 함께 쓴다.** 로그인만 소문자로 바꾸고 공백은
    안 뗐을 때, 붙여 넣다 딸려 온 공백 하나로 「비밀번호가 올바르지 않습니다」 가 났다
    (2026-10-08) — 비밀번호를 몇 번 다시 쳐 본 사람은 결국 로그인 시도 제한에 걸린다.
    """
    return email.strip().lower()


@functools.cache
def _dummy_hash() -> str:
    """없는 계정에 견줄 해시. **한 번만 만든다** — 실제 계정과 같은 라운드다."""
    return security.hash_password("no-such-account")


def authenticate(db: Session, email: str, password: str) -> User:
    login_id = normalize_login_id(email)
    key = security.login_key(login_id)
    with _login_slots.hold(key):
        _refuse_while_blocked(db, key)
        user = db.scalar(select(User).where(User.email == login_id))

        # 계정이 없을 때도 해시 비교를 **한 번만** 수행하고 같은 길로 실패를 세어, 응답
        # 시간으로 계정 존재 여부가 새지 않게 한다. ⚠️ 여기서 해시를 새로 만들면(bcrypt 한 번
        # 더) 없는 계정 쪽이 두 배 느려져 거꾸로 새었다(2026-10-08) — 미리 만든 것과 견준다.
        if user is None:
            security.verify_password(password, _dummy_hash())
            _note_failure(db, key, None)
            raise AppError(code("AUTH", 1), _INVALID_LOGIN, status=401)

        if not security.verify_password(password, user.password_hash):
            # **세고 나서 거절한다.** 거절부터 하면 다음 시도가 막기 전에 온다.
            _note_failure(db, key, user)
            raise AppError(code("AUTH", 1), _INVALID_LOGIN, status=401)

    ensure_can_sign_in(user)
    forget_login_failures(db, login_id)
    db.commit()
    return user


def issue_session(db: Session, user: User, user_agent: str | None) -> tuple[str, int, str]:
    """(access JWT, 만료 초, refresh 평문)."""
    # 포털 로그인은 `ensure_can_sign_in` 을 안 지나 여기서도 본다(서비스 계정, ADR 0124).
    refuse_service_session(user)
    settings = get_settings()
    raw = security.new_opaque_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=security.hash_token(raw),
            expires_at=_now() + timedelta(days=settings.refresh_token_days),
            user_agent=(user_agent or "")[:300] or None,
        )
    )
    db.commit()
    access, expires_in = security.create_access_token(user.id, user.session_epoch)
    return access, expires_in, raw


#: 회전한 옛 토큰을 **동시 갱신**으로 봐 주는 시간. 이보다 지나서 오면 재사용(탈취)이다.
#: 같은 페이지 로드의 두 요청은 밀리초 차이고, 탭 둘이 번갈아 갱신해도 초 단위다.
REFRESH_GRACE = timedelta(seconds=30)


def rotate_refresh(
    db: Session, raw: str, user_agent: str | None
) -> tuple[User, str, int, str]:
    """refresh 를 한 번 쓰면 폐기하고 새로 발급한다(회전).

    회전을 하지 않으면 탈취된 토큰이 만료까지 유효하다. 회전하면 원래 주인이 다음
    갱신을 시도하는 순간 폐기된 토큰이 쓰인 것이 드러난다.
    """
    token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == security.hash_token(raw))
    )
    if token is None:
        raise AppError(
            code("AUTH", 3), "세션이 만료되었습니다. 다시 로그인해 주세요.", status=401
        )

    if token.revoked_at is not None:
        # 회전 직후의 옛 값인가 — 같은 브라우저의 **동시 갱신**이다.
        #
        # React StrictMode 는 effect 를 두 번 돌린다. 한 페이지 로드에서 refresh 가
        # 둘 나가면 서버는 둘째가 **방금 회전된 값**을 들고 오는 것을 보고, 그것을
        # 탈취로 판정해 그 사용자의 세션을 전부 끊는다 — 다시 로그인해도 다음
        # 로드에서 또 끊긴다. 탭이 둘이어도 같은 일이 난다.
        #
        # 탈취와 동시 갱신은 겉이 같다. 가르는 것은 **시간과 사슬**이다: 회전한 지
        # 몇 초 안이고 그 후속 토큰이 살아 있으면 같은 사람의 두 요청이다. 그때는
        # 후속 토큰을 회전시켜 사슬을 하나로 유지한다 — 옛 값을 되살리지 않는다.
        replacement = (
            db.get(RefreshToken, token.replaced_by_id) if token.replaced_by_id else None
        )
        just_rotated = _now() - token.revoked_at <= REFRESH_GRACE
        if replacement is not None and just_rotated and replacement.revoked_at is None:
            token = replacement
        elif replacement is None:
            # **회전이 아니라 끊어서 폐기된 것**(로그아웃 · 비밀번호 변경 · 초기화 · 정지)
            # 이다 — 그 기기가 늦게 갱신을 물어 온 것뿐이다. 탈취로 보고 전부 끊으면,
            # 비밀번호를 바꾼 뒤 새로 로그인한 세션까지 옛 기기의 갱신 한 번에
            # 끊겼다(2026-10-08).
            raise AppError(
                code("AUTH", 3), "세션이 만료되었습니다. 다시 로그인해 주세요.", status=401
            )
        else:
            # 회전으로 이미 넘겨진 값이 유예를 지나 다시 왔다 — 사슬이 둘로 갈렸다(탈취).
            # 그 사람의 로그인을 전부 끊는다(이미 받은 access 까지).
            revoke_all_for_user(db, token.user_id)
            raise AppError(
                code("AUTH", 5),
                "세션이 무효화되었습니다. 다시 로그인해 주세요.",
                status=401,
                details={"reason": "reuse_of_revoked_token"},
            )

    if token.expires_at <= _now():
        raise AppError(
            code("AUTH", 3), "세션이 만료되었습니다. 다시 로그인해 주세요.", status=401
        )

    user = db.get(User, token.user_id)
    if user is None:
        raise Forbidden(code("AUTH", 2), "삭제된 계정입니다. 관리자에게 문의하세요.")
    ensure_can_sign_in(user)

    settings = get_settings()
    new_raw = security.new_opaque_token()
    new_token = RefreshToken(
        user_id=user.id,
        token_hash=security.hash_token(new_raw),
        expires_at=_now() + timedelta(days=settings.refresh_token_days),
        user_agent=(user_agent or "")[:300] or None,
    )
    db.add(new_token)
    db.flush()

    token.revoked_at = _now()
    token.replaced_by_id = new_token.id
    db.commit()

    access, expires_in = security.create_access_token(user.id, user.session_epoch)
    return user, access, expires_in, new_raw


def revoke_refresh(db: Session, raw: str) -> None:
    token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == security.hash_token(raw))
    )
    if token is not None and token.revoked_at is None:
        token.revoked_at = _now()
        db.commit()


def revoke_sessions(db: Session, user_id: uuid.UUID) -> int:
    """그 사람의 로그인을 모두 끊는다 — 살아 있는 refresh 를 폐기하고 몇 개였는지 돌려준다.
    **이미 받은 access 토큰도** 함께 무효가 된다(`User.session_epoch` 를 올린다).

    **커밋하지 않는다** — 정지 · 삭제 · 초기화는 폐기와 그 감사 기록이 한 트랜잭션이다.
    """
    now = _now()
    user = db.get(User, user_id)
    if user is not None:
        user.session_epoch = User.session_epoch + 1  # 동시에 둘이 끊어도 하나를 잃지 않게
    tokens = db.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
        )
    ).all()
    for token in tokens:
        token.revoked_at = now
    return len(tokens)


def revoke_pats(db: Session, user_id: uuid.UUID) -> int:
    """그 사람의 살아 있는 개인 토큰을 모두 폐기한다. 커밋하지 않는다(위와 같다)."""
    now = _now()
    pats = db.scalars(
        select(PersonalAccessToken).where(
            PersonalAccessToken.user_id == user_id, PersonalAccessToken.revoked_at.is_(None)
        )
    ).all()
    for pat in pats:
        pat.revoked_at = now
    return len(pats)


def revoke_all_for_user(db: Session, user_id: uuid.UUID) -> None:
    revoke_sessions(db, user_id)
    db.commit()


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if not security.verify_password(current, user.password_hash):
        raise AppError(code("AUTH", 4), "현재 비밀번호가 올바르지 않습니다.", status=400)
    if current == new:
        raise AppError(code("AUTH", 6), "이전과 다른 비밀번호를 사용하세요.", status=400)

    user.password_hash = security.hash_password(new)
    user.must_change_password = False
    db.commit()

    # 비밀번호를 바꾼 이유가 유출일 수 있으므로 기존 세션을 전부 끊는다.
    revoke_all_for_user(db, user.id)


# --- 조회 --------------------------------------------------------------------


def user_out(db: Session, user: User) -> UserOut:
    rows = db.execute(
        select(WorkspaceMember, Workspace)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == user.id)
    ).all()

    # 순서와 경로는 **조직도가 정한다.** 이름순으로 두면 부서 선택기의 순서가 부서
    # 관리 화면과 달라진다 — 같은 목록이 화면마다 다르게 보인다.
    tree = {node.id: (depth, path) for node, depth, path in workspaces.ordered_tree(db)}
    order = {node_id: index for index, node_id in enumerate(tree)}
    rows = sorted(rows, key=lambda pair: order.get(pair[1].id, 10**6))

    home_slug: str | None = None
    if user.home_workspace_id is not None:
        home = db.get(Workspace, user.home_workspace_id)
        home_slug = home.slug if home else None

    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        status=user.status,
        is_system_admin=user.is_system_admin,
        must_change_password=user.must_change_password,
        home_workspace_slug=home_slug,
        memberships=[
            WorkspaceMembershipOut(
                workspace_id=workspace.id,
                slug=workspace.slug,
                name=workspace.name,
                path=tree.get(workspace.id, (0, workspace.name))[1],
                depth=tree.get(workspace.id, (0, workspace.name))[0],
                role=member.role,
            )
            for member, workspace in rows
        ],
        sees_everything=sees_everything(user),
    )


# --- PAT ---------------------------------------------------------------------


#: 정제 도구 키트의 「이 PC 에 등록 정보 복사」 로 내는 토큰(`PatCreateRequest.purpose`).
PIPELINE_KIT = "pipeline_kit"
#: 키트 토큰의 수명 — 만료를 비워 보내도 이만큼(2026-12-05 결정). 키트는 사람의 PC 에 남아
#: 오래 쓰이고, 만료가 없으면 PC 를 바꾸거나 사람이 떠난 뒤에도 그 토큰이 산다.
KIT_TOKEN_DAYS = 180


def create_pat(
    db: Session,
    user: User,
    name: str,
    expires_in_days: int | None,
    granted_scopes: list[str] | None = None,
    *,
    purpose: str | None = None,
) -> tuple[str, PatOut, int]:
    """개인 토큰을 발급한다 — (평문, 토큰, 이번에 폐기한 앞선 키트 토큰 수).

    **범위를 안 주면 읽기뿐이다.** 기본값이 전권이면 「일단 만들고 나중에 좁히자」 가
    되고, 나중은 오지 않는다.

    **키트의 토큰**(`purpose="pipeline_kit"`)은 만료를 비워도 180일이고, 그 사람의 앞선 키트
    토큰(같은 이름, 아직 폐기 안 함)을 같은 트랜잭션에서 폐기한다 — 다시 등록할 때마다 만료
    없는 토큰이 하나씩 쌓였다. 게이트웨이 위임 토큰은 이름이 같아도 건드리지 않는다.

    **임시 비밀번호인 동안은 발급하지 않는다**(AUTH-0110, 2026-12-19 점검 B7) — 그때 만든
    토큰은 뒤에 비밀번호를 변경해도(끊기는 것은 세션뿐이다) 살아남는다. 그 사람의 로그인
    세션은 이 길에 닿기 전에 막히지만(`shared/auth.py`) 발급 자체도 거절해 둔다 — 이 함수를
    부르는 새 길이 생겨도 따라오게. 게이트웨이 위임(`delegation.issue`)은 이 함수를 안 거치고
    막지도 않는다 — 그 길의 신원은 포털이 보증하고 임시 비밀번호가 끼지 않는다.
    """
    if user.must_change_password:
        raise Forbidden(
            code("AUTH", 110),
            MUST_CHANGE_PASSWORD_MESSAGE,
            details={"must_change_password": True},
        )
    granted = list(dict.fromkeys(granted_scopes or [scopes.READ]))
    known = scopes.known_scopes(server_services.enabled_names(db))
    unknown = [one for one in granted if one not in known]
    off = [one for one in unknown if scopes.extension_of(one)]
    if off:
        # 꺼진 확장의 범위 — 「모르는 범위」 라고 하면 오타를 찾게 된다. 고칠 자리를 말한다.
        names = sorted({name for one in off for name in scopes.extension_of(one)})
        raise AppError(
            code("AUTH", 108),
            f"비활성 확장 모듈의 범위입니다: {', '.join(off)} — 시스템 관리자 › 서버 › "
            f"「확장 모듈」 에서 {', '.join(names)} 을(를) 활성화하면 선택할 수 있습니다.",
            status=400,
            details={"known": list(known), "extensions": names},
        )
    if unknown:
        raise AppError(
            code("AUTH", 107),
            f"모르는 범위입니다: {', '.join(unknown)}",
            status=400,
            details={"known": list(known)},
        )

    replaced: list[PersonalAccessToken] = []
    if purpose == PIPELINE_KIT:
        expires_in_days = expires_in_days or KIT_TOKEN_DAYS
        replaced = list(
            db.scalars(
                select(PersonalAccessToken).where(
                    PersonalAccessToken.user_id == user.id,
                    PersonalAccessToken.name == name,
                    PersonalAccessToken.revoked_at.is_(None),
                    PersonalAccessToken.delegated_client.is_(None),
                )
            ).all()
        )
        for old in replaced:
            old.revoked_at = _now()

    raw, prefix, token_hash = security.new_pat()
    pat = PersonalAccessToken(
        user_id=user.id,
        name=name,
        prefix=prefix,
        token_hash=token_hash,
        scopes=granted,
        expires_at=_now() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    db.add(pat)
    db.commit()
    db.refresh(pat)
    return raw, PatOut.model_validate(pat), len(replaced)


def list_pats(db: Session, user: User) -> list[PatOut]:
    rows = db.scalars(
        select(PersonalAccessToken)
        .where(PersonalAccessToken.user_id == user.id)
        .order_by(PersonalAccessToken.created_at.desc())
    ).all()
    return [PatOut.model_validate(row) for row in rows]


def revoke_pat(db: Session, user: User, pat_id: uuid.UUID) -> None:
    pat = db.get(PersonalAccessToken, pat_id)
    if pat is None or pat.user_id != user.id:
        raise NotFound(code("AUTH", 7), "토큰을 찾을 수 없습니다.")
    if pat.revoked_at is None:
        pat.revoked_at = _now()
        db.commit()


def resolve_pat(db: Session, raw: str) -> tuple[User, PersonalAccessToken] | None:
    """PAT 평문으로 (사용자, 토큰) 을 찾는다. 유효하지 않으면 None.

    **토큰까지 돌려주는 이유**: 부르는 쪽이 범위(scopes)를 봐야 하고, 감사에 토큰
    이름을 남겨야 한다. 사용자만 돌려주면 그 둘을 다시 조회해야 하고, 다시 조회하는
    코드는 어느 날 한 곳에서 빠진다.
    """
    pat = db.scalar(
        select(PersonalAccessToken).where(
            PersonalAccessToken.token_hash == security.hash_token(raw)
        )
    )
    if pat is None or pat.revoked_at is not None:
        return None
    if pat.expires_at is not None and pat.expires_at <= _now():
        return None

    user = db.get(User, pat.user_id)
    if user is None or not user.can_sign_in:
        return None

    pat.last_used_at = _now()
    db.commit()
    return user, pat
