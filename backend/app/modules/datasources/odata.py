"""OData 읽기 — **v4 를 기준으로, v2 봉투도 받는다.**

ENOVIA·Teamcenter 같은 PLM 은 v4 로 낸다(`value` + `@odata.nextLink`). SAP Gateway 계열은 v2
(`d.results` + `__next`). 둘의 차이는 봉투뿐이라 한 함수가 둘 다 벗긴다.

읽기만 한다. 페이지를 끝까지 따라가되 **상한이 있다** — 상한 없이 따라가면 잘못 적은
`$filter` 하나가 표 전체를 끌어온다.

**등록한 주소의 origin(scheme · 호스트 · 포트) 밖으로는 요청하지 않는다**(`stay_within` ·
`next_page`) — 다른 종류(REST · 파일 URL · 형제 코어 · RA)의 받기도 같은 규칙을 쓴다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.modules.datasources import retry
from app.shared.errors import AppError, code

TIMEOUT_SECONDS = 60.0
#: 한 번의 동기화가 읽는 행의 상한. 넘으면 `$filter` 로 나누라고 말한다.
MAX_ROWS = 50_000
#: 따라가는 페이지 수 상한 — nextLink 가 자기 자신을 가리키는 서버가 실제로 있다.
MAX_PAGES = 1_000


# --- 등록한 곳 밖으로 나가지 않는다 ------------------------------------------------
#
# 원천이 준 다음 쪽 주소(OData `@odata.nextLink` · `__next`, REST 커서의 주소)와 넘김
# (redirect)을 그대로 따라가던 때는, 소스의 인증 비밀(Bearer · `X-API-Key` 같은 이름 붙은
# 머리글 · Basic — 클라이언트에 실려 요청마다 간다)이 원천이 가리킨 아무 주소로 나갔다.
# 프록시 뒤의 ERP 가 다음 쪽 주소를 `http://erp-internal:8080/…` 로 주면 둘째 쪽부터 사내망에
# 평문으로, 털린 원천이 `http://169.254.169.254/…` 를 주면 그 주소로(SSRF) — 그리고 그 응답이
# 행으로 들어왔다. httpx 의 넘김은 다른 곳으로 갈 때 `Authorization` 만 벗기고 이름 붙은
# 머리글은 그대로 실었다(2026-12-19 점검 C4). 정제 키트의 `_SameOriginRedirects`(ADR 0103 §8)와
# 같은 규칙이다.

#: scheme 마다의 기본 포트 — `https://x` 와 `https://x:443` 은 같은 곳이다.
_DEFAULT_PORTS = {"http": 80, "https": 443}

Origin = tuple[str, str, int | None]


def origin(url: str | httpx.URL) -> Origin:
    """주소의 origin — (scheme, 호스트, 포트). 포트를 안 적었으면 그 scheme 의 기본 포트."""
    parsed = httpx.URL(url)
    scheme = parsed.scheme.lower()
    return scheme, parsed.host.lower(), parsed.port or _DEFAULT_PORTS.get(scheme)


def _allowed(first_url: str) -> frozenset[Origin]:
    """따라가도 되는 곳 — 등록한 주소의 origin, 그리고 그것이 http(기본 포트)면 **같은
    호스트의 https(기본 포트)**. 올리는 것은 비밀이 같은 곳으로 암호화되어 갈 뿐이다(httpx 도
    이때만 `Authorization` 을 지킨다). https 에서 http 로 내리는 것 · 호스트나 포트가 다른 것은
    안 된다."""
    here = origin(first_url)
    scheme, host, port = here
    if scheme == "http" and port == _DEFAULT_PORTS["http"]:
        return frozenset({here, ("https", host, _DEFAULT_PORTS["https"])})
    return frozenset({here})


def _shown(url: str | httpx.URL) -> str:
    """오류 문구에 싣는 자리 — scheme 과 호스트(포트)만. 경로 · 질의(토큰이 실릴 수 있다)와
    사용자 정보는 싣지 않는다."""
    parsed = httpx.URL(url)
    return f"{parsed.scheme}://{parsed.netloc.decode('ascii')}"


def _elsewhere(first_url: str, there: str | httpx.URL, *, page: bool) -> AppError:
    """원천이 등록한 곳 밖을 가리켰다 — 다시 해도 같으므로 주소 · 응답 오류(사람 몫)다."""
    if page:
        what = f"원천이 준 다음 쪽 주소가 등록한 주소 밖({_shown(there)})이라 멈췄습니다"
        hint = (
            "원천이 프록시 뒤에 있으면 다음 쪽 주소를 안쪽 주소로 줄 수 있습니다 — 원천이 "
            "바깥에 알리는 주소 설정을 확인하세요."
        )
    else:
        what = f"원천이 등록한 주소 밖({_shown(there)})으로 넘겨 멈췄습니다"
        hint = (
            "포털 · SSO 의 로그인 화면으로 넘겼을 수 있습니다. 그 주소가 원천의 실제 주소라면 "
            "등록한 주소를 그것으로 수정하세요(http · https · 포트까지)."
        )
    # 데이터 소스 · 코어 구독(허브 주소) · RA 가 함께 쓰는 문구라 「등록한 주소」 로 말한다.
    return AppError(
        code("DATASOURCES", 67),
        f"{what} — 인증 비밀은 그 주소로 보내지 않았습니다. 등록한 주소"
        f"({_shown(first_url)})와 scheme · 호스트 · 포트가 같은 곳만 따라갑니다. {hint}",
        status=502,
    )


def stay_within(first_url: str) -> Callable[[httpx.Request], None]:
    """**등록한 주소의 origin 밖으로는 요청하지 않는다** — 받기 클라이언트의 요청 훅
    (`event_hooks={"request": [...]}`).

    httpx 는 넘김(redirect)으로 만든 요청에도 **보내기 전에** 이 훅을 부른다 — 넘김이 다른 곳을
    가리키면 아무것도 보내지 않고 멈춘다. 다음 쪽 주소는 부르는 쪽이 `next_page` 로 먼저 본다
    (무엇이 가리켰는지 말하려고). 이 훅은 그 밖의 모든 요청을 지킨다."""
    allowed = _allowed(first_url)

    def guard(request: httpx.Request) -> None:
        if origin(request.url) not in allowed:
            raise _elsewhere(first_url, request.url, page=False)

    return guard


def next_page(first_url: str, base: str, link: object) -> str:
    """원천이 준 다음 쪽 주소 — 상대 경로(`//호스트/…` 포함)면 `base` 기준으로 풀고, **등록한
    곳 안인지** 본다. 절대 주소는 받은 글자 그대로 돌려준다(예전과 같은 요청)."""
    text = str(link)
    try:
        parsed = httpx.URL(text)
        target = parsed if parsed.is_absolute_url else httpx.URL(base).join(parsed)
    except httpx.InvalidURL:
        raise AppError(
            code("DATASOURCES", 10),
            "원천이 준 다음 쪽 주소를 읽을 수 없습니다(주소 꼴이 아닙니다).",
            status=502,
        ) from None
    if origin(target) not in _allowed(first_url):
        raise _elsewhere(first_url, target, page=True)
    return text if parsed.is_absolute_url else str(target)


@dataclass
class Auth:
    kind: str = "none"
    user: str = ""
    secret: str = ""

    def headers(self) -> dict[str, str]:
        if self.kind == "bearer" and self.secret:
            return {"Authorization": f"Bearer {self.secret}"}
        if self.kind == "header" and self.user:
            # 이름이 정해진 헤더 하나 — `X-API-Key: …` 처럼. REST 에서 흔하다.
            return {self.user: self.secret}
        return {}

    def basic(self) -> tuple[str, str] | None:
        if self.kind == "basic" and self.user:
            return (self.user, self.secret)
        return None


@dataclass
class Fetched:
    rows: list[dict[str, Any]] = field(default_factory=list)
    pages: int = 0
    truncated: bool = False
    """MAX_ROWS 에서 끊었다 — 계획은 서지만 적용은 막는다(`next` 가 있는 `sp_core` 는 예외)."""
    next: str | None = None
    """끊은 자리 — 상대가 준 **다음 쪽 커서**(`sp_core`). 받은 쪽을 넣고 이 커서를 적어 두면
    다음 차례가 거기서 잇는다. 없으면 이어 받을 길이 없다(같은 자리에서 다시 받는다)."""
    as_of: str | None = None
    """증분 소스(`sp_core`)가 **끝까지 받았을 때만** 채운다 — 다음 호출의 `since`."""
    reset: bool = False
    """**처음부터 다시 받아야 한다.** 상대가 「그 시점부터는 끊긴 것을 알려 줄 수 없다」 고
    말했다(무덤의 보관 기간이 지났다). 빈 쪽을 「바뀐 것 없음」 으로 읽으면 이미 끊긴 선을
    영영 들고 있는다 — 부르는 쪽이 시계를 비우고 전량을 다시 받는다."""
    reset_reason: str = ""
    full: bool = False
    """**전량을 받았다**(`ra_reports` 의 처음 · 하루 한 번 대조) — 이때만 안 온 것을 「원본에서
    내려감」 으로 적는다. 증분에서 안 온 것은 그냥 안 바뀐 것이다."""


def _unwrap(body: Any) -> tuple[list[dict[str, Any]], str | None]:
    """봉투를 벗긴다 — v4 `value`/`@odata.nextLink`, v2 `d.results`/`__next`, 또는
    그냥 배열."""
    if isinstance(body, list):
        return [one for one in body if isinstance(one, dict)], None
    if not isinstance(body, dict):
        raise AppError(
            code("DATASOURCES", 10), "OData 응답이 JSON 객체가 아닙니다.", status=502
        )
    if "value" in body and isinstance(body["value"], list):
        return body["value"], body.get("@odata.nextLink") or body.get("odata.nextLink")
    inner = body.get("d")
    if isinstance(inner, dict) and isinstance(inner.get("results"), list):
        return inner["results"], inner.get("__next")
    if isinstance(inner, list):
        return inner, None
    raise AppError(
        code("DATASOURCES", 10),
        "OData 응답에서 행을 찾을 수 없습니다 (`value` 나 `d.results` 가 없습니다).",
        status=502,
    )


def _pick(row: dict[str, Any], path: str) -> Any:
    """`Address/Country` 나 `Address.Country` 처럼 안으로 들어간 열도 읽는다."""
    current: Any = row
    for part in path.replace("/", ".").split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    # v2 의 확장 항목은 {"results": [...]} 로 온다 — 배열로 편다.
    if isinstance(current, dict) and isinstance(current.get("results"), list):
        return current["results"]
    return current


def fetch(
    *,
    base_url: str,
    entity_set: str,
    select: str = "",
    filter_: str = "",
    auth: Auth | None = None,
    page_size: int = 500,
    max_rows: int = MAX_ROWS,
    transport: httpx.BaseTransport | None = None,
) -> Fetched:
    """엔티티 셋을 끝까지(상한 안에서) 읽는다. 연결·인증 실패는 **무엇이 실패했는지**
    말한다."""
    url = f"{base_url.rstrip('/')}/{entity_set.strip('/')}"
    page = max(1, min(page_size, 5000))
    params: dict[str, str] = {"$top": str(page)}
    if select.strip():
        params["$select"] = select.strip()
    if filter_.strip():
        params["$filter"] = filter_.strip()
    headers = {"Accept": "application/json", **(auth.headers() if auth else {})}
    out = Fetched()
    skip = 0
    #: 서버가 nextLink 로 넘겨 왔나 — 그러면 nextLink 가 없는 쪽이 끝이다.
    server_paged = False
    next_url: str | None = url
    next_params: dict[str, str] | None = params
    try:
        with httpx.Client(
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            headers=headers,
            auth=auth.basic() if auth else None,
            follow_redirects=True,
            event_hooks={"request": [stay_within(url)]},
        ) as client:
            while next_url and out.pages < MAX_PAGES:
                # 잠깐의 연결 오류 · 503 은 그 쪽만 다시 묻는다(`retry`).
                response = retry.get(client, next_url, params=next_params)
                if response.status_code in (401, 403):
                    raise AppError(
                        code("DATASOURCES", 11),
                        f"OData 인증이 거절됐습니다 (HTTP {response.status_code}). "
                        "인증 방식과 비밀을 확인하세요.",
                        status=502,
                    )
                if response.status_code >= 400:
                    raise AppError(
                        code("DATASOURCES", 12),
                        f"OData 가 HTTP {response.status_code} 를 돌려줬습니다: "
                        f"{response.text[:300]}",
                        status=502,
                        details={"upstream_status": response.status_code},
                    )
                try:
                    body = response.json()
                except ValueError:
                    raise AppError(
                        code("DATASOURCES", 10), "OData 응답이 JSON 이 아닙니다.", status=502
                    ) from None
                rows, next_link = _unwrap(body)
                out.pages += 1
                for row in rows:
                    if len(out.rows) >= max_rows:
                        out.truncated = True
                        return out
                    out.rows.append(row)
                if next_link:
                    # 서버가 쪽을 넘긴다(server-driven paging). nextLink 는 이미 쿼리를 담고
                    # 있다 — 다시 붙이면 `$top` 이 두 번 간다.
                    server_paged = True
                    # 상대 경로면 서비스 루트(`base_url`) 기준으로 푼다 — OData 의 상대 주소는
                    # 서비스 루트에 걸린다. 등록한 곳 밖이면 비밀을 싣기 전에 멈춘다.
                    next_url = next_page(url, f"{base_url.rstrip('/')}/", next_link)
                    next_params = None
                elif len(rows) >= page and not server_paged:
                    # ⚠️ 서버가 nextLink 로 넘기던 중이면 여기 오지 않는다 — 마지막 쪽이 꽉
                    # 찼다고 `$skip` 으로 다시 물으면, 우리 skip 은 서버가 넘긴 자리를 몰라
                    # 이미 받은 쪽을 또 받았다(행 수가 쪽 크기의 배수일 때 — 같은 id 두 번으로
                    # 동기화 전체가 실패했다).
                    # 서버가 안 넘기면 `$top` 은 상한일 뿐이다 — `$skip` 으로 우리가 넘긴다.
                    # 한 쪽이 꽉 찼을 때만 다음을 묻는다(덜 차면 끝이다).
                    skip += page
                    next_url = url
                    next_params = {**params, "$skip": str(skip)}
                else:
                    next_url = None
            if next_url:
                # **쪽 수 상한에서 멈췄다** — 더 있는데 안 받았다. 끊김으로 말하지 않으면 잘린
                # 것을 전량으로 믿고, 「바깥에서 사라진 것」 을 사용 중지까지 한다(2026-10-08).
                out.truncated = True
    except httpx.HTTPError as caught:
        raise AppError(
            code("DATASOURCES", 13),
            f"OData 에 연결하지 못했습니다: {str(caught)[:300]}",
            status=502,
        ) from None
    return out


def pick(row: dict[str, Any], path: str) -> Any:
    return _pick(row, path)
