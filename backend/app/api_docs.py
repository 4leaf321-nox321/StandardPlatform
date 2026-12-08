"""API 문서 화면(`/api/docs`) — **폐쇄망에서도 뜨게, 화면 파일을 서버가 직접 준다.**

FastAPI 의 기본 문서 화면은 스크립트 · 스타일을 `cdn.jsdelivr.net` 에서, 아이콘을
`fastapi.tiangolo.com` 에서 받는다. 폐쇄망에서는 그것을 못 받아 흰 화면만 남는다 — 그런데
연동 지침서는 다른 시스템 개발자에게 바로 이 화면을 열라고 안내한다. 여러 시스템을 잇는 일의
입구가 막혀 있던 것이다.

그래서 `app/static/swagger-ui/` 에 받아 둔 Swagger UI(판 · 지문 · 바꾸는 법은 그 폴더의
README)를 문서 주소 아래에서 주고, 화면이 그것을 가리키게 한다. 바깥을 부를 수 있는 남은 한
자리 — 명세를 `validator.swagger.io` 로 보내는 검증 배지 — 도 끈다(지금 배치에서는 안 뜨지만,
배치를 바꾸는 날 조용히 바깥을 부르지 않게).

ReDoc(`/redoc`)은 두지 않는다. 그것도 CDN 에서 받고, 주소가 `/api` 밖이라 앞의 nginx 뒤에서는
닿지도 않았다.

## 연산마다 누가 부르나(ADR 0116)

명세(`/api/openapi.json`)에 **인증 방식과 연산마다 필요한 범위**를 싣는다(`describe`). 전에는
명세가 그것을 몰라, 바깥 개발자는 토큰을 만들어 부르고 403 을 받은 뒤에야 범위를 알았다.
범위는 손으로 적지 않고 판정이 쓰는 표(`shared/scopes.py` 의 `accepted` · 관리자 규칙)와
라우트의 인증 의존성에서 센다 — 손으로 적은 표는 경로가 늘 때마다 낡는다.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, routing
from fastapi.dependencies.models import Dependant
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.shared import scopes
from app.shared.auth import current_user, require_system_admin

#: 받아 둔 Swagger UI. 이미지(SIF)에는 `backend` 가 통째로 들어가므로 번들에도 함께 간다.
SWAGGER_DIR = Path(__file__).parent / "static" / "swagger-ui"


def mount(app: FastAPI, docs_path: str) -> None:
    """`docs_path` 에 문서 화면을, `<docs_path>/assets` 에 그 파일을 붙인다.

    **화면의 「모든 주소 받기」(SPA) 보다 먼저 불러야 한다** — 뒤에 붙이면 그쪽이 먼저 받는다.
    """
    assets = f"{docs_path}/assets"
    app.mount(assets, StaticFiles(directory=SWAGGER_DIR), name="api-docs-assets")

    @app.get(docs_path, include_in_schema=False)
    def api_docs(request: Request) -> HTMLResponse:
        # 접두어(`/<slug>`) 아래 설치면 주소마다 그것을 붙인다 — FastAPI 의 기본 문서 화면이
        # 하던 것과 같다(`root_path` 는 설정의 접두어다).
        root = str(request.scope.get("root_path", "")).rstrip("/")
        return get_swagger_ui_html(
            openapi_url=root + (app.openapi_url or ""),
            title=f"{app.title} — 문서",
            swagger_js_url=f"{root}{assets}/swagger-ui-bundle.js",
            swagger_css_url=f"{root}{assets}/swagger-ui.css",
            swagger_favicon_url=f"{root}{assets}/favicon-32x32.png",
            # `x-sp-scope` 같은 명세의 확장 칸을 연산마다 보인다 — 범위가 화면에서 읽혀야 한다.
            swagger_ui_parameters={"validatorUrl": None, "showExtensions": True},
        )


#: 명세의 인증 방식 이름 — 연산의 `security` 가 이것을 가리킨다.
BEARER = "bearer"

#: 명세 첫머리의 설명 — 확장 칸이 무엇인지. 문서 화면 · 정적 문서(`api_reference`)가 싣는다.
INTRO = """\
**인증** — 머리 `Authorization: Bearer <토큰>`. 토큰은 로그인 세션의 접근 토큰이거나 개인
토큰(화면 「내 정보 → 개인 토큰」)이다. 보안 정의가 빈 연산(`security: []`)은 로그인 없이
부른다.

연산마다 붙은 확장 칸:

- `x-sp-scope` — 개인 토큰으로 부를 때 **그중 하나**가 있어야 하는 범위. 빈 목록이면
  토큰으로는 못 하고 화면에서만 한다. 사람의 로그인 세션에는 범위가 없다(그 사람의 권한이
  한계다).
- `x-sp-admin` — `system`: 시스템 관리자만(세션 · 토큰 모두). `token`: 토큰으로 부르면
  시스템 관리자만(화면에서는 그 사람의 권한대로). `token-unless`: 대개 `token` 이지만 종류에
  따라 연다(정제 키트가 넣는 계획 등).
- `x-sp-auth` — 로그인 머리 대신(또는 함께) 다른 것을 내는 자리 — 한 번 쓰는 표 ·
  게이트웨이 비밀.
- `x-sp-scope-note` — 본문 · 계획에 따라 범위가 더 필요한 자리.

오류는 `{"error": {"code": "APP-…", "message", "request_id", "details"}}` 이다 — `code` 로
연동 지침서의 표를 찾고, 문의할 때는 `request_id` 를 함께 준다.
"""


def _calls(dependant: Dependant) -> set[Callable[..., Any]]:
    """라우트가 (의존성의 의존성까지) 부르는 함수 전부 — 인증을 거치는지 본다."""
    out: set[Callable[..., Any]] = set()
    for one in dependant.dependencies:
        if one.call is not None:
            out.add(one.call)
        out |= _calls(one)
    return out


def _admin(method: str, path: str, calls: set[Callable[..., Any]]) -> str | None:
    if require_system_admin in calls:
        return "system"
    rule = scopes.token_admin_only(method, path)
    if rule is None:
        return None
    if rule.unless is None:
        return "token"
    # 갈리는 규칙(`unless`)은 대개 DB 의 값(작업의 종류)으로 판정한다 — 경로 틀로는 못 돌리니
    # 「갈린다」 고 적는다. 다만 `*` 자리에 글자가 박힌 고정 경로(`/api/objects/relation-
    # proposals/{id}` — 같은 모양의 다른 라우트)는 그 글자로 규칙이 이미 답한다: 넣어 본다.
    captured = rule.captured(path)
    if any(not one.startswith("{") for one in captured):
        try:
            if rule.unless(None, captured):
                return None
        except (AttributeError, TypeError, ValueError):
            pass  # DB 를 묻는 규칙 — 여기서는 못 판정한다
    return "token-unless"


def describe(app: FastAPI, schema: dict[str, Any]) -> dict[str, Any]:
    """명세에 인증 방식 · 연산마다 범위를 싣는다 — 같은 명세에 두 번 불러도 같다.

    로그인을 거치는 연산(`current_user` 를 부른다 — 관리자 확인도 그것을 거친다)은 `security`
    에 bearer 와 `x-sp-scope`(+ `x-sp-admin`), 안 거치는 연산은 `security: []`. 라우트가 스스로
    적은 `security`(`openapi_extra` — 표로도 받는 자리)는 그대로 두고 범위만 더한다."""
    info = schema.setdefault("info", {})
    info["description"] = INTRO
    schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
    schemes[BEARER] = {
        "type": "http",
        "scheme": "bearer",
        "description": "로그인 세션의 접근 토큰 또는 개인 토큰 — 토큰이면 연산의 `x-sp-scope`",
    }
    paths = schema.get("paths") or {}
    for context in routing.iter_route_contexts(app.routes):
        if not isinstance(context.original_route, routing.APIRoute):
            continue
        if not context.include_in_schema:
            continue
        path = context.path_format
        if path is None:
            continue
        calls = _calls(context.dependant)
        for method in sorted(context.methods or ()):
            operation = (paths.get(path) or {}).get(method.lower())
            if operation is None:
                continue
            signed = current_user in calls or any(
                BEARER in one for one in operation.get("security") or []
            )
            if not signed:
                operation.setdefault("security", [])
                continue
            operation.setdefault("security", [{BEARER: []}])
            operation["x-sp-scope"] = list(scopes.accepted(method, path))
            admin = _admin(method, path, calls)
            if admin:
                operation["x-sp-admin"] = admin
    return schema


def install(app: FastAPI) -> None:
    """`app.openapi()` 가 범위까지 실은 명세를 내게 — 문서 화면 · `export_openapi.py` 가 같은
    것을 본다. 라우트를 다 붙인 **뒤에** 불러야 한다(명세는 처음 물을 때 만든다)."""
    plain = app.openapi

    def openapi() -> dict[str, Any]:
        schema = plain()
        # FastAPI 가 붙들어 둔 같은 명세면 다시 훑지 않는다 — 라우트가 바뀌면 새 명세가 온다.
        if BEARER not in (schema.get("components") or {}).get("securitySchemes", {}):
            describe(app, schema)
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
