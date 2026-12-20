"""인증 의존성 — 모든 모듈이 쓰는 current_user.

여기가 app/modules/auth 가 아니라 shared 에 있는 이유: 모든 모듈이 현재 사용자를
필요로 하는데, 그때마다 auth 모듈을 직접 import 하면 모든 모듈이 auth 에 묶인다.
의존성은 횡단 관심사이므로 shared 가 맞다. 방향은 shared -> auth 한 쪽이다.

**두 가지 자격을 같은 지점에서 받는다** — 사람의 access JWT 와 기계의 PAT.
연계 스크립트가 PAT 로 같은 엔드포인트를 부르므로, 권한 판정이 한 곳이어야
"사람은 되는데 스크립트는 안 되는" 어긋남이 안 생긴다.

경로별 범위 표는 여기 없다. `shared/scopes.py` 의 레지스트리에 도메인이 등록하고
여기서는 그것을 물어보기만 한다 — 공통 틀은 도메인 경로를 몰라야 한다.
"""

from __future__ import annotations

import logging

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.modules.accounts.models import User
from app.modules.auth import delegation, security, services
from app.modules.autopipe import policy as autopipe_policy
from app.shared import scopes
from app.shared.access_log import ACTION_SCOPE_KEY, GATEWAY_API, USER_ID_SCOPE_KEY
from app.shared.errors import AppError, Forbidden, code
from app.shared.request_context import set_actor_client, set_actor_token

logger = logging.getLogger(__name__)

_UNAUTHENTICATED = "로그인이 필요합니다."


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header or not header.lower().startswith("bearer "):
        return None
    return header[7:].strip() or None


def scope_path(request: Request) -> str:
    """범위 표와 견줄 경로 — **접두어를 뺀다.**

    ⚠️ 이 한 줄이 없어서, 접두어 아래 설치(`/rootdesign`)에서는 **어떤 범위를 켜도 모든
       쓰기가 막혔다**(`APP-AUTH-0105` 「이 경로를 고칠 수 없습니다」 — 실측 운영 서버).
       `request.url.path` 에는 접두어가 붙어 있다(앞의 nginx 가 떼고 넘겨도 `PrefixMiddleware`
       가 다시 붙인다 — 정적 파일 마운트가 그것을 요구한다). 범위 표는 `/api/…` 로 적혀 있으니
       앞머리가 맞을 수가 없고, 못 찾은 것은 「모르는 경로」 로 막힌다. 범위 문제가 아닌데
       범위를 고치러 다니게 되는 자리다.

    ASGI 의 `root_path` 가 그 접두어다 — 라우팅도 같은 값을 떼고 길을 찾는다.

    ⚠️ **`request.url.path` 가 아니라 `scope["path"]` 다** — 라우팅이 보는 바로 그 값. `url` 은
       디코딩된 경로로 주소를 다시 지어 쪼개므로 `%3F`(?) · `%23`(#) 에서 잘린다: 읽기 토큰이
       `POST /api/metrics/plan%3F/recompute` 를 보내면 범위는 「읽기로 연 `/api/metrics/plan`」
       을 보고 통과시키는데, 라우팅은 `plan?` 을 지표 이름으로 받아 재계산(쓰기)으로 갔다
       (Starlette 1.6, 2026-10-08).
    """
    path = str(request.scope.get("path") or "/")
    root = request.scope.get("root_path") or ""
    if root and path.startswith(root):
        return path[len(root) :] or "/"
    return path


def _enforce_token_scope(request: Request, token_scopes: list[str], path: str) -> None:
    """기계 자격의 쓰기를 범위로 막는다.

    **사람 세션에는 안 건다** — 그 사람의 권한이 이미 한계다. 범위는 기계 자격에만
    있는 개념이고, 둘을 같은 축으로 섞으면 화면에서 되던 일이 이유 없이 막힌다.
    """
    if scopes.is_reading(request.method, path):
        if scopes.may_read(path, token_scopes):
            return
        raise Forbidden(
            code("AUTH", 104),
            f"이 토큰에는 이 경로를 읽을 범위가 없습니다({scopes.READ} 또는 그 자리의 "
            "좁은 범위).",
            details={"path": path, "granted": token_scopes},
        )

    needed = scopes.needed_scope(path)
    if needed is None:
        # **모르는 것은 막는다.** 새 엔드포인트가 생길 때마다 자동으로 열리면
        # 그것을 알아채는 사람이 아무도 없다.
        raise Forbidden(
            code("AUTH", 105),
            "개인 토큰으로는 이 경로를 고칠 수 없습니다. 화면에서 하세요.",
            details={"path": path},
        )
    if needed not in token_scopes:
        raise Forbidden(
            code("AUTH", 106),
            f"이 토큰에는 {needed} 범위가 없습니다.",
            details={"needed": needed, "granted": token_scopes},
        )


#: 토큰으로 위험한 쓰기를 부른 시스템 관리자 아닌 사람에게 — MCP 의 안내(ADR 0030)와 같은 뜻.
ADMIN_ONLY_MESSAGE = (
    "삭제 · 병합 · 복원 · 일괄 수정 · 계획의 적용 · 취소는 액세스 토큰(AI · 스크립트)으로는 "
    "시스템 관리자만 합니다 — 화면에서 하거나 시스템 관리자에게 요청하세요."
)


def _enforce_token_admin_only(request: Request, db: Session, user: User, path: str) -> None:
    """**위험한 쓰기는 토큰이면 시스템 관리자만**(ADR 0030 을 서버로) — `scopes` 에 등록된
    모양.

    MCP 서버가 위험 도구를 막아도 같은 토큰으로 REST 를 바로 부르면 그대로 됐다 — 막는 자리가
    부르는 쪽(MCP)에만 있으면 그 쪽을 안 거치는 길(스크립트 · 다른 AI 클라이언트)이 남는다.
    범위 검사 다음에 본다: 범위가 없는 토큰에는 「범위가 없다」 가 먼저다(고칠 것이 그것이다).
    정제 키트가 사람의 확인 뒤에 넣는 적용(묶음 가져오기 · 되돌리기 · 문서 올리기, ADR 0099 ·
    0100)은 규칙의 `unless` 가 연다."""
    if user.is_system_admin:
        return
    rule = scopes.token_admin_only(request.method, path)
    if rule is None:
        return
    if rule.unless is not None and rule.unless(db, rule.captured(path)):
        return
    raise Forbidden(
        code("AUTH", 109),
        ADMIN_ONLY_MESSAGE,
        details={"path": path, "method": request.method, "admin_only": True},
    )


#: **임시 비밀번호인 사람의 로그인 세션이 부를 수 있는 길** — 내 정보 · 비밀번호 변경 ·
#: 로그아웃(로그아웃은 세션을 묻지 않지만 열어 둔 길로 함께 적는다). 범위 표처럼 접두어를 뗀
#: 경로(`scope_path`)로 견준다 — 접두어가 붙은 채 견주면 이 길까지 막혀 변경할 길이 없다.
PASSWORD_CHANGE_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/change-password"),
        ("POST", "/api/auth/logout"),
    }
)


def _enforce_password_change(request: Request, user: User) -> None:
    """**임시 비밀번호면 로그인 세션은 변경부터** — 위 길 말고는 403(2026-12-19 점검 B7).

    관리자가 만든 계정 · 비밀번호 초기화 · 설치의 첫 관리자는 임시 비밀번호와
    `must_change_password` 로 시작한다. 그것을 막는 곳이 화면의 이동 가드(`ProtectedRoute`)
    뿐이던 때는, 샌 임시 비밀번호로 API 를 바로 부르면 바꾸지 않고 모든 기능을 썼고 액세스
    토큰까지 발급했다 — 원래 사람이 뒤에 비밀번호를 변경해도 끊기는 것은 세션뿐이라 그 토큰은
    그대로 통했다. 화면을 안 쓰는 계정은 임시 비밀번호가 영영 남았다.

    **액세스 토큰(PAT)으로 부르는 것은 막지 않는다** — 초기화가 그 사람의 연동을 말없이 끊지
    않게 토큰을 남기는 것(`accounts.reset_password`)과 같은 까닭이다. 이 상태에서 새로 발급하는
    것만 막는다(발급 길은 위에 없고, `services.create_pat` 도 거절한다).
    """
    if not user.must_change_password:
        return
    if (request.method.upper(), scope_path(request)) in PASSWORD_CHANGE_ROUTES:
        return
    raise Forbidden(
        code("AUTH", 110),
        services.MUST_CHANGE_PASSWORD_MESSAGE,
        details={
            "must_change_password": True,
            "allowed": [f"{method} {path}" for method, path in sorted(PASSWORD_CHANGE_ROUTES)],
        },
    )


def _clamped(user: User, granted: list[str]) -> list[str]:
    """**자동 파이프라인 서비스 계정의 토큰은 자동 도구의 범위로만 통한다**(ADR 0124).

    위임 발급은 처음부터 그 범위만 준다(`delegation.granted_scopes`). 여기서는 그 밖의 토큰 —
    이메일을 설정하기 전에 그 계정이 만들어 둔 것 — 도 같은 범위로 자른다. 토큰에 적힌 범위는
    그대로 두므로, 설정에서 이메일을 비우면 원래대로 통한다."""
    if not autopipe_policy.is_service_email(user.email, get_settings()):
        return granted
    return [one for one in granted if one in autopipe_policy.SERVICE_SCOPES]


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = _bearer(request)
    if token is None:
        raise AppError(code("AUTH", 100), _UNAUTHENTICATED, status=401)

    if token.startswith(security.accepted_pat_prefixes()):
        found = services.resolve_pat(db, token)
        if found is None:
            shown = token[: len(security.pat_prefix()) + 6]
            logger.warning("PAT 인증 실패 (prefix=%s)", shown)
            raise AppError(code("AUTH", 101), "토큰이 유효하지 않습니다.", status=401)
        user, pat = found
        # 접근 로그 미들웨어가 "누가" 를 알 수 있게 scope 에 남긴다. 미들웨어는
        # 인증보다 바깥에 있어서 스스로는 사용자를 알 수 없다. **범위 검사보다 먼저** — 범위에
        # 막힌 쓰기야말로 「누가 무엇을 하려 했나」 를 물을 줄이다.
        request.scope[USER_ID_SCOPE_KEY] = user.id
        if pat.delegated_client:
            # **HWAX 게이트웨이가 위임 발급으로 받아 간 토큰**(ADR 0028) — 그 사람 명의로
            # Claude 가 게이트웨이를 거쳐 한 일이다. 범위에 막힌 요청도 그 통로로 남게 먼저
            # 적는다. 통로는 서버가 정한다(머리의 X-Client 는 믿지 않는다).
            set_actor_client(delegation.CLIENT)
            request.scope[ACTION_SCOPE_KEY] = GATEWAY_API
        granted = _clamped(user, list(pat.scopes or []))
        _enforce_token_scope(request, granted, scope_path(request))
        _enforce_token_admin_only(request, db, user, scope_path(request))
        # 한 요청이 **범위 둘**을 요구할 때(정의가 든 묶음) 라우트가 더 물을 수 있게 남긴다.
        # 사람 세션에는 없다 — 범위는 기계 자격에만 있는 개념이다.
        request.state.token_scopes = granted
        # **감사에 토큰 이름을 남긴다.** 소유자만 남기면 사람이 넣은 것과 기계가
        # 넣은 것이 구별되지 않는다.
        set_actor_token(pat.name)
        return user

    payload = security.decode_access_token(token)
    if payload is None:
        # 사유(만료·서명 불일치)는 응답에 싣지 않는다 — 공격자에게 힌트가 된다.
        raise AppError(code("AUTH", 102), "세션이 만료되었습니다.", status=401)

    signed_in = db.get(User, payload["sub"])
    if signed_in is None:
        raise Forbidden(code("AUTH", 2), "삭제된 계정입니다. 관리자에게 문의하세요.")
    services.ensure_can_sign_in(signed_in)
    if payload.get("sep", 0) != signed_in.session_epoch:
        # **끊은 뒤에 쓰인 옛 로그인**(비밀번호 변경 · 초기화 · 정지 전에 받은 토큰)이다 —
        # 만료와 같은 말로 답한다(다시 로그인하면 된다).
        raise AppError(code("AUTH", 102), "세션이 만료되었습니다.", status=401)
    # 접근 로그의 「누가」 는 아래의 막기보다 먼저 — 막힌 요청도 누가 했는지 남는다.
    request.scope[USER_ID_SCOPE_KEY] = signed_in.id
    _enforce_password_change(request, signed_in)
    return signed_in


def require_system_admin(user: User = Depends(current_user)) -> User:
    if not user.is_system_admin:
        raise Forbidden(code("AUTH", 103), "권한이 없습니다.")
    return user
