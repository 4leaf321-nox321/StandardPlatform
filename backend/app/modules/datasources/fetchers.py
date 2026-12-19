"""행을 읽어 오는 조각 — **소스 종류마다 하나.** 나머지 파이프라인은 종류를 모른다.

    sp_core 형제 Standard Platform 의 코어 창구(`/api/core/<타입>`) — **지난번 이후만.**
    odata   `odata.py` — v4/v2, 쪽 넘김
    rest    JSON 을 주는 REST. 행이 있는 자리(`rows_path`)와 쪽 넘김 방식(`paging`)을
            정의가 적는다
    file    CSV · Excel · JSON — URL 이거나 `datasource_dir` 아래 파일

셋 다 `Fetched(rows=list[dict])` 를 돌려주고, 그 뒤(칸 대응·다시 찾기·계획·적용)는 같다.
새 종류를 더하려면 여기 함수 하나와 화면의 종류별 칸 몇 개면 된다.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings
from app.modules.datasources import odata, retry
from app.modules.datasources.models import DataSource
from app.modules.datasources.odata import Auth, Fetched
from app.modules.ontology import conversion
from app.shared import tabular
from app.shared.errors import AppError, code

MAX_PAGES = 1_000


def fetch(
    source: DataSource,
    *,
    auth: Auth,
    max_rows: int = odata.MAX_ROWS,
    page_size: int | None = None,
    select: str = "",
    transport: httpx.BaseTransport | None = None,
    since: str | None = None,
    cursor: str = "",
) -> Fetched:
    """`since` · `cursor` 는 `sp_core` 만 쓴다 — 안 주면 소스의 시계에서 처음 쪽부터."""
    if source.kind == "odata":
        return odata.fetch(
            base_url=source.base_url,
            entity_set=source.entity_set,
            select=select,
            filter_=source.filter,
            auth=auth,
            page_size=page_size or source.page_size,
            max_rows=max_rows,
            transport=transport,
        )
    if source.kind == "rest":
        return fetch_rest(
            base_url=source.base_url,
            path=source.entity_set,
            options=source.options or {},
            auth=auth,
            page_size=page_size or source.page_size,
            max_rows=max_rows,
            transport=transport,
        )
    if source.kind == "sp_core":
        return fetch_sp_core(
            base_url=source.base_url,
            type_slug=source.entity_set,
            since=source.since_mark if since is None else since,
            cursor=cursor,
            auth=auth,
            page_size=page_size or source.page_size,
            max_rows=max_rows,
            transport=transport,
            shape=core_shape(source),
        )
    if source.kind == "file":
        return fetch_file(
            location=source.entity_set,
            options=source.options or {},
            auth=auth,
            max_rows=max_rows,
            transport=transport,
        )
    raise AppError(
        code("DATASOURCES", 30), f"모르는 소스 종류입니다: {source.kind}", status=422
    )


# --- 형제 Standard Platform 의 코어 ------------------------------------------------
#
# 다른 곳과 다른 점이 셋이다.
#
#   증분      `since` 에 지난번 `as_of` 를 넣으면 그 뒤에 바뀐 것만 온다. 새벽마다 전량을
#             끌어오지 않아도 된다.
#   무덤      지워진 것도 온다(`deleted: true`) — 그래야 받는 쪽이 사라진 것을 안다.
#   봉투      값은 `properties` 안에 한 겹 들어 있다. 대응은 평평한 열 이름으로 적으므로
#             여기서 펴 준다.
#
# **끝까지 받았을 때만 `as_of` 를 들고 나온다.** 쪽이 남았는데 시계를 옮기면 남은 쪽을 영영
# 안 받는다 — 상대도 그래서 `next` 가 있으면 `as_of` 를 안 준다.

#: 봉투의 자리. 펼친 행에서 **이 이름이 이긴다** — 같은 이름의 속성이 있으면 봉투가 남는다.
CORE_ENVELOPE = (
    "key",
    "label",
    "status",
    "updated_at",
    "deleted",
    "merged_into",
    # 식별자가 바뀐 행 — 받는 쪽은 옛 식별자로 제 것을 찾아 옮긴다(`bulk.renamed_history`).
    # 예전에는 안 실어, 허브에서 품번을 바꾸면 쌍둥이에 같은 것이 새로 하나 더 생겼다.
    "renamed_from",
    "previous_keys",
)
#: `shape=sp` 의 행 칸(`extra` — 설명 · 유효 연도 · 별칭의 출처)을 담아 두는 자리. 대응을 타지
#: 않고 `services` 가 행에 바로 얹는다(`_`로 시작해 속성 키와 안 겹친다).
CORE_EXTRA = "_extra"
#: `shape=sp` 의 선 한 쌍의 기간 전부 — `services._sync_relations` 가 줄로 편다.
CORE_PERIODS = "_periods"
SHAPES = ("core", "sp")


def core_shape(source: DataSource) -> str:
    """이 형제 코어 소스가 청하는 모양 — 묶음 구독이 만든 소스는 `sp`(ADR 0055)."""
    shape = str((source.options or {}).get("shape") or "core")
    return shape if shape in SHAPES else "core"


#: 무덤 표시 — `services.py` 가 이 열을 보고 「사라진 것」 으로 다룬다.
CORE_DELETED = "deleted"


def deleted_mark(value: Any) -> bool | None:
    """무덤 표시 칸의 값 → 참(지워짐) · 거짓(산 행) · None(읽지 못함 — 부르는 쪽이 산 행으로
    보고 그 까닭을 남긴다).

    **분명한 참값만 지워짐이다.** CSV 는 값이 모두 글자라, 파이썬 참거짓으로 보면 `"false"` ·
    `"0"` · `"N"` 도 참이 된다 — 원천이 연동 지침서(§3.2)대로 `deleted` 열을 더하고 산 행에
    `false` 를 적은 날, 그 소스의 객체가 값 하나 안 바뀐 채 전부 사용 중지됐다(2026-12-19
    점검). 글자는 **일괄 입력의 참/거짓 어휘**(`conversion.TRUE_WORDS` · `FALSE_WORDS`)로
    읽는다 — 같은 칸을 예/아니오 속성으로도 받으면 그 어휘로 읽히므로, 따로 두면 「속성은
    거짓인데 사용 중지」 가 생긴다. 숫자는 1 · 0 만, 빈 값 · null · 칸 없음은 산 행이다.
    """
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        if value == 1:
            return True
        return False if value == 0 else None
    text = str(value).strip().lower()
    if not text:
        return False
    if text in conversion.TRUE_WORDS:
        return True
    if text in conversion.FALSE_WORDS:
        return False
    return None


def is_deleted(row: dict[str, Any]) -> bool:
    """이 행이 무덤인가 — 무덤 표시가 **분명한 참**일 때만(`deleted_mark`)."""
    return deleted_mark(row.get(CORE_DELETED)) is True


def core_row(item: dict[str, Any]) -> dict[str, Any]:
    """한 행을 평평하게 — `properties` 를 펴고 봉투를 위에 얹는다."""
    values = item.get("properties")
    out: dict[str, Any] = dict(values) if isinstance(values, dict) else {}
    for name in CORE_ENVELOPE:
        if name in item:
            out[name] = item[name]
    if isinstance(item.get("extra"), dict):
        out[CORE_EXTRA] = item["extra"]
    return out


#: 형제 SP 의 코어에 **연결하는 데** 기다리는 초 — 응답을 읽는 대기(`odata.TIMEOUT_SECONDS`,
#: 60초)와 따로다. 주소를 잘못 적으면(응답하지 않는 호스트 · 포트) 연결이 60초를 다
#: 기다렸고, 그 사이 앞단(사내 게이트웨이 · nginx)의 시간 제한이 먼저 끝나 화면에는 「504
#: Gateway Time-out」 만 떴다 — 주소가 틀렸다는 까닭이 화면에 닿지 않았다(2026-11-18 운영,
#: 코어 구독의 미리 보기). 같은 사내망의 SP 는 연결이 1초 안에 선다 — 10초면 느린 망도
#: 넉넉하다.
CONNECT_SECONDS = 10.0


def unreachable(caught: httpx.HTTPError) -> str:
    """코어 창구에 닿지 못한 까닭 — 연결이 안 선 것과 응답이 늦은 것을 사람의 말로 가른다."""
    if isinstance(caught, httpx.ConnectTimeout):
        return (
            f"코어 창구에 {CONNECT_SECONDS:.0f}초 안에 연결하지 못했습니다 — 주소(호스트 · "
            "포트)가 맞는지, 이 서버에서 그 주소로 나가는 길(방화벽)이 열려 있는지 확인하세요."
        )
    if isinstance(caught, httpx.ConnectError):
        return (
            "코어 창구에 연결하지 못했습니다 — 주소(호스트 이름 · 포트)를 확인하세요. "
            f"까닭: {caught}"
        )
    if isinstance(caught, httpx.ReadTimeout):
        return (
            f"코어 창구가 {odata.TIMEOUT_SECONDS:.0f}초 안에 답하지 않았습니다 — 상대 설치가 "
            "바쁘거나 멈췄을 수 있습니다. 잠시 뒤에 다시 하세요."
        )
    return f"코어 창구에 닿지 못했습니다: {caught}"


def _core_client(auth: Auth, transport: httpx.BaseTransport | None, url: str) -> httpx.Client:
    """`url` 의 origin 밖으로는 넘겨도 따라가지 않는다(`odata.stay_within`) — 포털 뒤의
    허브는 세션이 끝나면 다른 호스트의 로그인으로 넘기고, 이름 붙은 머리글의 비밀은 그리로
    따라갔다."""
    return httpx.Client(
        timeout=httpx.Timeout(odata.TIMEOUT_SECONDS, connect=CONNECT_SECONDS),
        transport=transport,
        headers={"Accept": "application/json", **auth.headers()},
        auth=auth.basic(),
        follow_redirects=True,
        event_hooks={"request": [odata.stay_within(url)]},
    )


def _core_body(response: httpx.Response, what: str) -> Any:
    """상대의 몸을 읽는다 — **JSON 이 아니면 무엇이 왔는지 말한다.**

    SSO 앞단은 로그인 화면(HTML)을 200 으로 준다. 그것을 그대로 `json()` 하면
    `JSONDecodeError` 가 실행 기록도 남기지 못하고 작업을 통째로 죽였다(2026-10-08)."""
    try:
        return response.json()
    except ValueError:
        head = " ".join(response.text[:200].split())
        raise AppError(
            code("DATASOURCES", 44),
            f"{what} 응답이 JSON 이 아닙니다 — 로그인 화면(SSO)이나 다른 서버가 대신 답했을 "
            f"수 있습니다. 주소와 인증을 확인하세요. 받은 것: {head}",
            status=502,
        ) from None


def _core_pages(
    *,
    url: str,
    what: str,
    since: str,
    cursor: str,
    auth: Auth,
    page_size: int,
    max_rows: int,
    transport: httpx.BaseTransport | None,
    shape: Any,
    extra_params: dict[str, str] | None = None,
) -> Fetched:
    """코어 창구의 쪽을 따라간다 — 객체와 선이 **같은 규칙**(`since` · `next` · `as_of`)이다.

    `cursor` 를 주면 그 자리부터 잇는다(지난 차례가 끊은 자리 — `Fetched.next`).

    **쪽 경계에서 끊는다.** 상한에 닿으면 받은 쪽은 통째로 들고 나가고, 상대가 준 다음
    커서를 `next` 에 담는다 — 쪽 가운데서 자르면 커서가 가리키는 자리와 받은 것이 어긋나
    잘린 줄을 영영 못 받는다. 예전에는 끊으면 커서를 버렸고, 다음 차례가 같은 `since` 로 같은
    5만 행을 다시 받아 **영영 앞으로 못 갔다**(2026-10-08).
    """
    out = Fetched()
    current = cursor or None
    try:
        with _core_client(auth, transport, url) as client:
            while out.pages < MAX_PAGES:
                params = {"limit": str(page_size), **(extra_params or {})}
                if since:
                    params["since"] = since
                if current:
                    params["cursor"] = current
                response = retry.get(client, url, params=params)
                _raise_for_core(response)
                body = _core_body(response, what)
                if isinstance(body, dict) and body.get("reset"):
                    out.reset = True
                    out.reset_reason = str(body.get("reset_reason") or "")
                    out.rows = []
                    return out
                items = body.get("items") if isinstance(body, dict) else None
                if not isinstance(items, list):
                    raise AppError(
                        code("DATASOURCES", 37),
                        f"코어 응답에 items 가 없습니다 — 주소가 그 설치의 `{what}` 인지 "
                        "확인하세요.",
                        status=502,
                    )
                out.rows.extend(shape(one) for one in items if isinstance(one, dict))
                out.pages += 1
                current = body.get("next")
                if not current:
                    # 끝까지 받았다 — 이때만 시계가 온다.
                    out.as_of = body.get("as_of")
                    return out
                if len(out.rows) >= max_rows:
                    out.truncated = True
                    out.next = str(current)
                    return out
    except httpx.HTTPError as caught:
        raise AppError(code("DATASOURCES", 38), unreachable(caught), status=502) from caught
    out.truncated = True
    out.next = str(current) if current else None
    return out


def fetch_sp_core(
    *,
    base_url: str,
    type_slug: str,
    since: str,
    auth: Auth,
    page_size: int,
    max_rows: int,
    transport: httpx.BaseTransport | None,
    cursor: str = "",
    shape: str = "core",
) -> Fetched:
    """형제 설치의 코어 창구에서 **지난번 이후**를 받는다. `shape="sp"` 면 행마다 `extra` 가
    온다(ADR 0055) — 0.4.77 까지의 상대는 그 칸 없이 준다(`services` 가 알아챈다)."""
    if not type_slug.strip():
        raise AppError(
            code("DATASOURCES", 36),
            "가져올 코어 타입을 적으세요 — 상대의 `GET /api/core` 가 목록을 줍니다.",
            status=422,
        )
    got = _core_pages(
        url=f"{base_url.rstrip('/')}/core/{type_slug.strip()}",
        what="/api/core/<타입>",
        since=since,
        cursor=cursor,
        auth=auth,
        page_size=page_size,
        max_rows=max_rows,
        transport=transport,
        shape=core_row,
        extra_params={"shape": shape} if shape != "core" else None,
    )
    got.rows = last_alive_per_key(got.rows)
    return got


def last_alive_per_key(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """한 차례에 **같은 `key` 의 산 행이 둘 이상** 오면 마지막 것만 — 무덤은 그대로 둔다.

    쪽을 넘기는 사이 바뀐 객체는 앞 쪽(옛 값)과 뒤 쪽(새 값)에 두 번 오고, 허브가 타입을 옮기며
    같은 식별자의 객체로 병합한 것(ADR 0094)도 같은 `key` 로 여러 번 올 수 있다. 그대로 넘기면
    일괄 입력이 「같은 식별자가 N행에도 있습니다」 로 그 조각을 통째로 거절하고, 시계가 안
    움직여 다음 차례에도 같은 것을 받는다 — 영영 멈춘다(2026-11-28 검토). 흐름은 바뀐 때 차례라
    뒤의 것이 지금 값이다. 무덤과 산 행이 겹치면 산 것이 이긴다(`services._sync_body`)."""
    last: dict[str, int] = {}
    for index, one in enumerate(rows):
        key = one.get("key")
        if key not in (None, "") and not is_deleted(one):
            last[str(key)] = index
    return [
        one
        for index, one in enumerate(rows)
        if is_deleted(one)
        or one.get("key") in (None, "")
        or last.get(str(one.get("key"))) == index
    ]


#: 「여기까지 봤다」 만 묻는 `since` — 이보다 뒤에 바뀐 것은 없으니 빈 쪽과 시계만 온다.
FAR_SINCE = "9999-12-31T00:00:00Z"


def core_watermark(
    *, base_url: str, type_slug: str, auth: Auth, transport: httpx.BaseTransport | None
) -> str | None:
    """상대의 **지금 시계**(`as_of`) — 빈 쪽 하나를 청해 받는다. 못 받으면 None.

    끊은 자리에서 다음 차례가 잇는 동안(`services._resume`) 상대에서 바뀌고 지워진 것을
    놓치지 않으려고, **처음 끊었을 때의 시계**를 적어 두었다가 다 받은 뒤 거기서 다시 받는다.
    커서는 지나간 자리를 다시 안 보므로, 그 사이 늦게 커밋된 적재 · 받은 뒤에 지워진 것은
    커서만으로는 영영 안 온다. 상대의 `as_of` 는 도는 적재보다 앞서지 않는다
    (`coreapi.services.watermark`) — 그 시계 뒤의 것은 다음 증분이 다시 준다."""
    try:
        got = fetch_sp_core(
            base_url=base_url,
            type_slug=type_slug,
            since=FAR_SINCE,
            auth=auth,
            page_size=1,
            max_rows=1,
            transport=transport,
        )
    except AppError:
        return None
    return got.as_of or None


#: 코어 선 한 줄의 봉투 — 그대로 관계 적재의 칸 이름이 된다(`src` · `relation` · `dst`).
#: 유효 기간(ADR 0039)도 같은 이름이다 — 비어 있으면 그 키가 안 실린다.
CORE_EDGE = (
    "src",
    "relation",
    "dst",
    "dst_type",
    "evidence_note",
    "valid_from",
    "valid_to",
    "deleted",
)


def core_edge(item: dict[str, Any]) -> dict[str, Any]:
    """선 한 줄을 평평하게 — 관계에 붙은 속성을 펴고 봉투를 위에 얹는다.

    봉투의 이름이 **관계 적재의 칸 이름과 같다**(`src` · `relation` · `dst` ·
    `evidence_note`) — 그래서 대응 표가 필요 없다. 코어 창구가 그 약속을 지킨다.
    """
    values = item.get("properties")
    out: dict[str, Any] = dict(values) if isinstance(values, dict) else {}
    for name in CORE_EDGE:
        if name in item and not (name in ("valid_from", "valid_to") and item[name] is None):
            out[name] = item[name]
    return out


def core_edge_set(item: dict[str, Any]) -> dict[str, Any]:
    """`shape=sp` 의 선 한 쌍 — 봉투(`src` · `relation` · `dst` · `dst_type` · `deleted`)와 그
    쌍의 기간 전부(`CORE_PERIODS`). 상대가 `periods` 를 안 주면(0.4.77 까지) 그 키가 없다."""
    out: dict[str, Any] = {
        name: item[name]
        for name in ("src", "relation", "dst", "dst_type", "deleted")
        if name in item
    }
    if isinstance(item.get("periods"), list):
        out[CORE_PERIODS] = [one for one in item["periods"] if isinstance(one, dict)]
    return out


def fetch_sp_core_relations(
    *,
    base_url: str,
    type_slug: str,
    since: str,
    auth: Auth,
    page_size: int,
    max_rows: int,
    transport: httpx.BaseTransport | None,
    cursor: str = "",
    shape: str = "core",
) -> Fetched:
    """형제 설치의 **선**을 받는다 — `/api/core/<타입>/relations`.

    객체 쪽과 같은 규칙(`since` · `next` · `as_of`)이고, 끊긴 선은 `deleted: true` 로 온다.
    상대가 **`reset: true`** 를 주면(그 시각부터는 끊긴 선을 알려 줄 수 없다 — 무덤의 보관
    기간이 지났다) 받은 것을 버리고 `reset` 만 표시해 돌려준다: 부르는 쪽이 시계를 비우고
    처음부터 다시 받는다. 빈 쪽을 「바뀐 것 없음」 으로 읽으면 이미 끊긴 선을 영영 들고 있다.
    """
    return _core_pages(
        url=f"{base_url.rstrip('/')}/core/{type_slug.strip()}/relations",
        what="/api/core/<타입>/relations",
        since=since,
        cursor=cursor,
        auth=auth,
        page_size=page_size,
        max_rows=max_rows,
        transport=transport,
        shape=core_edge_set if shape == "sp" else core_edge,
        extra_params={"shape": shape} if shape != "core" else None,
    )


def _raise_for_core(response: httpx.Response) -> None:
    """**상대의 말을 그대로 옮긴다.** 우리가 다시 쓴 문구는 상대 쪽 원인을 지운다."""
    if response.status_code < 400:
        return
    said = ""
    try:
        body = response.json()
        said = str((body.get("error") or {}).get("message") or "")
    except (ValueError, AttributeError):
        said = response.text[:300]
    if response.status_code in (401, 403):
        raise AppError(
            code("DATASOURCES", 11),
            f"인증이 거절됐습니다 (HTTP {response.status_code}). 상대가 발급한 토큰인지, "
            f"범위가 `core:read` 인지 확인하세요. 상대의 말: {said}",
            status=502,
        )
    if response.status_code == 404:
        raise AppError(
            code("DATASOURCES", 39),
            f"그 설치에 열려 있는 코어 타입이 아닙니다. 상대의 말: {said}",
            status=502,
        )
    raise AppError(
        code("DATASOURCES", 12),
        f"HTTP {response.status_code}: {said}",
        status=502,
        details={"upstream_status": response.status_code},
    )


def core_catalog(
    *, base_url: str, auth: Auth, transport: httpx.BaseTransport | None
) -> dict[str, Any]:
    """상대가 **무엇을 열어 뒀나.** 대응을 손으로 옮겨 적지 않게 하는 자리."""
    url = f"{base_url.rstrip('/')}/core"
    try:
        with _core_client(auth, transport, url) as client:
            response = client.get(url)
            _raise_for_core(response)
            body = _core_body(response, "/api/core")
    except httpx.HTTPError as caught:
        raise AppError(code("DATASOURCES", 38), unreachable(caught), status=502) from caught
    if not isinstance(body, dict) or not isinstance(body.get("types"), list):
        raise AppError(
            code("DATASOURCES", 37),
            "코어 카탈로그를 읽지 못했습니다 — 주소가 그 설치의 `/api/core` 인지 확인하세요.",
            status=502,
        )
    return body


def _said_code(response: httpx.Response) -> str:
    """상대 오류 봉투의 코드(`APP-CORE-0004`) — 못 읽으면 빈 값. 접두사는 설치마다 다르다."""
    try:
        return str((response.json().get("error") or {}).get("code") or "")
    except (ValueError, AttributeError):
        return ""


def core_definitions(
    *,
    base_url: str,
    auth: Auth,
    transport: httpx.BaseTransport | None,
    groups: list[str],
    known: str,
) -> dict[str, Any] | None:
    """상대의 **공개 타입 정의**(`/api/core/sp-definitions`, ADR 0085). 그 창구가 없는 설치
    (0.4.90 까지)는 None — 404 를 「코어 타입이 아님」 으로 답한다(그 주소를 타입으로 읽는다).
    상대에 없는 사이드바 묶음을 적은 404 는 그대로 오류다(상대의 말을 옮긴다)."""
    params: dict[str, str] = {"known": known}
    if groups:
        params["groups"] = ",".join(groups)
    url = f"{base_url.rstrip('/')}/core/sp-definitions"
    try:
        with _core_client(auth, transport, url) as client:
            response = client.get(url, params=params)
            if response.status_code == 404 and not _said_code(response).endswith("-CORE-0004"):
                return None
            _raise_for_core(response)
            body = _core_body(response, "/api/core/sp-definitions")
    except httpx.HTTPError as caught:
        raise AppError(code("DATASOURCES", 38), unreachable(caught), status=502) from caught
    if not isinstance(body, dict) or "mark" not in body:
        raise AppError(
            code("DATASOURCES", 37),
            "상대의 정의 응답을 읽지 못했습니다 — 주소가 그 설치의 `/api` 인지 확인하세요.",
            status=502,
        )
    return body


# --- REST -----------------------------------------------------------------------

#: 쪽 넘김 방식.
#:   none    한 번에 전부
#:   page    `?page=1&page_size=N` — 쪽이 덜 차면 끝
#:   offset  `?offset=0&limit=N`
#:   cursor  응답의 `cursor_path` 에 다음 커서(또는 다음 URL)가 온다 — 비면 끝
REST_PAGING = ("none", "page", "offset", "cursor")


def _dig(body: Any, path: str) -> Any:
    current = body
    for part in [one for one in path.replace("/", ".").split(".") if one]:
        if isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def fetch_rest(
    *,
    base_url: str,
    path: str,
    options: dict[str, Any],
    auth: Auth,
    page_size: int,
    max_rows: int,
    transport: httpx.BaseTransport | None,
) -> Fetched:
    """JSON REST. 행이 있는 자리와 쪽 넘김을 정의가 말한다 — API 마다 다르고 맞힐 수 없다."""
    rows_path = str(options.get("rows_path") or "")
    paging = str(options.get("paging") or "none")
    if paging not in REST_PAGING:
        raise AppError(
            code("DATASOURCES", 31),
            f"REST 쪽 넘김은 {', '.join(REST_PAGING)} 중 하나여야 합니다: {paging}",
            status=422,
        )
    page_param = str(options.get("page_param") or "page")
    size_param = str(options.get("size_param") or "page_size")
    offset_param = str(options.get("offset_param") or "offset")
    cursor_param = str(options.get("cursor_param") or "cursor")
    cursor_path = str(options.get("cursor_path") or "next")
    start_page = int(options.get("start_page") or 1)
    fixed = {str(k): str(v) for k, v in (options.get("params") or {}).items()}

    url = (
        path
        if path.startswith(("http://", "https://"))
        else f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    )
    out = Fetched()
    page_no = start_page
    offset = 0
    cursor: str | None = None
    next_url: str | None = url
    try:
        with httpx.Client(
            timeout=odata.TIMEOUT_SECONDS,
            transport=transport,
            headers={"Accept": "application/json", **auth.headers()},
            auth=auth.basic(),
            follow_redirects=True,
            event_hooks={"request": [odata.stay_within(url)]},
        ) as client:
            while next_url and out.pages < MAX_PAGES:
                params = dict(fixed)
                if paging == "page":
                    params[page_param] = str(page_no)
                    params[size_param] = str(page_size)
                elif paging == "offset":
                    params[offset_param] = str(offset)
                    params[size_param] = str(page_size)
                elif paging == "cursor":
                    params[size_param] = str(page_size)
                    if cursor and not cursor.startswith(("http://", "https://")):
                        params[cursor_param] = cursor
                response = retry.get(client, next_url, params=params or None)
                if response.status_code in (401, 403):
                    raise AppError(
                        code("DATASOURCES", 11),
                        f"인증이 거절됐습니다 (HTTP {response.status_code}). "
                        "인증 방식과 비밀을 확인하세요.",
                        status=502,
                    )
                if response.status_code >= 400:
                    raise AppError(
                        code("DATASOURCES", 12),
                        f"HTTP {response.status_code}: {response.text[:300]}",
                        status=502,
                        details={"upstream_status": response.status_code},
                    )
                try:
                    body = response.json()
                except ValueError:
                    raise AppError(
                        code("DATASOURCES", 10), "응답이 JSON 이 아닙니다.", status=502
                    ) from None
                rows = _dig(body, rows_path) if rows_path else body
                if not isinstance(rows, list):
                    raise AppError(
                        code("DATASOURCES", 10),
                        f"응답에서 행의 배열을 찾을 수 없습니다 (rows_path={rows_path!r}). "
                        "행이 있는 자리를 적으세요 — 예: items, data.results.",
                        status=502,
                    )
                out.pages += 1
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    if len(out.rows) >= max_rows:
                        out.truncated = True
                        return out
                    out.rows.append(row)
                if paging == "none":
                    next_url = None
                elif paging == "cursor":
                    found = _dig(body, cursor_path)
                    cursor = str(found) if found else None
                    if not cursor:
                        next_url = None
                    elif cursor.startswith(("http://", "https://")):
                        # 다음 URL 은 등록한 곳(`url` 의 origin) 안일 때만 — 밖이면 비밀을
                        # 싣기 전에 멈춘다(`odata.next_page`).
                        next_url = odata.next_page(url, url, cursor)
                        fixed = {}
                    # 커서가 URL 이 아니면 같은 주소에 파라미터로 붙인다.
                elif len(rows) < page_size:
                    next_url = None
                else:
                    page_no += 1
                    offset += page_size
            if next_url:
                # 쪽 수 상한에서 멈췄다 — 끊김으로 말한다(OData 와 같다).
                out.truncated = True
    except httpx.HTTPError as caught:
        raise AppError(
            code("DATASOURCES", 13), f"연결하지 못했습니다: {str(caught)[:300]}", status=502
        ) from None
    return out


# --- 파일 -----------------------------------------------------------------------
#
# **받는 바이트와 만드는 행에 상한이 있다**(2026-12-19 점검 D7). 예전에는 파일 전체를 받아
# (`response.content` · `read_bytes()`) 모든 행을 만든 뒤에야 5만 행 상한으로 잘랐다 — 원천의
# 내보내기가 200만 행(약 200MB)으로 커지면 동기화는 GB 단위 메모리를 쓴 끝에 「끊었습니다」 로
# 아무것도 넣지 않았고, 앞 5행만 보여 주는 「미리 보기」 도 웹 프로세스에서 같은 일을 했다
# (15MB · 10만 행 CSV 에 157MB).
#
#   크기    밝힌 크기(Content-Length · 파일 크기)가 `DATASOURCE_FILE_MAX_BYTES` 를 넘으면
#           몸통을 받기 전에, 밝히지 않았으면 받다가 넘는 자리에서 멈춘다(`_read`).
#   CSV     흘려 받으며 풀어 상한보다 한 행 더 읽은 곳에서 멈춘다 — 바이트도 그만큼만 받는다.
#           미리 보기(앞 몇 행)는 파일 크기와 상관없이 앞 몇 KB 만 받는다.
#   Excel   zip 이라 다 받아야 열린다. 행은 CSV 와 같은 자리에서 멈춘다.
#   JSON    통째로 푼다 — 크기 상한이 그 메모리의 상한이다.

FILE_FORMATS = ("csv", "xlsx", "json")
#: 흘려 받고 읽는 조각의 크기(바이트).
CHUNK = 64 * 1024
#: 오류 응답에서 읽는 앞부분(바이트) — 문구에는 그중 300자를 싣는다.
ERROR_HEAD = 4 * 1024
#: CSV 의 글자를 읽는 차례 — `tabular.decode_text` 와 같다(UTF-8(BOM 벗김) → CP949).
CSV_ENCODINGS = ("utf-8-sig", "cp949")

Rows = list[dict[str, Any]]
#: 연 파일의 바이트 조각을 행으로 — 잠깐의 실패로 다시 열면 처음부터 다시 불린다(읽기만 한다).
Consume = Callable[[Iterator[bytes]], Rows]
#: 파일을 열어 바이트 조각을 `Consume` 에 넘기는 쪽 — URL · 로컬 파일(`_read`) · 받은 바이트.
Opener = Callable[[Consume], Rows]


def _format_of(location: str, options: dict[str, Any]) -> str:
    declared = str(options.get("format") or "").lower()
    if declared:
        if declared not in FILE_FORMATS:
            raise AppError(
                code("DATASOURCES", 32),
                f"파일 형식은 {', '.join(FILE_FORMATS)} 중 하나여야 합니다: {declared}",
                status=422,
            )
        return declared
    lowered = location.lower().split("?", 1)[0]
    for candidate in FILE_FORMATS:
        if lowered.endswith(f".{candidate}"):
            return candidate
    if lowered.endswith(".xlsm"):
        return "xlsx"
    raise AppError(
        code("DATASOURCES", 32),
        "파일 형식을 알 수 없습니다 — 확장자가 .csv/.xlsx/.json 이 아니면 형식을 적으세요.",
        status=422,
    )


def _mb(size: int) -> str:
    """사람이 읽는 크기 — 1MB 아래는 KB 로."""
    if size < 1024 * 1024:
        return f"{size / 1024:,.1f}KB"
    return f"{size / (1024 * 1024):,.1f}MB"


def _too_big(limit: int, size: int | None) -> AppError:
    """받는 상한을 넘었다 — 다시 해도 같으므로 주소 · 응답 오류(사람 몫)다. `size` 는 밝힌
    크기 — 모르면(받다가 넘음) None."""
    what = (
        f"파일({_mb(size)})이 받는 상한({_mb(limit)})보다 커서 읽지 않았습니다"
        if size is not None
        else f"파일이 받는 상한({_mb(limit)})을 넘어 읽다가 멈췄습니다"
    )
    return AppError(
        code("DATASOURCES", 68),
        f"{what} — 한 번에 받는 행은 {odata.MAX_ROWS:,}개까지입니다. 원천에서 나눠 "
        "내보내거나, 운영자가 .env 의 DATASOURCE_FILE_MAX_BYTES 를 늘려야 합니다.",
        status=502,
        details={"limit_bytes": limit, "size_bytes": size},
    )


def _capped(chunks: Iterable[bytes], limit: int) -> Iterator[bytes]:
    """받은 만큼을 세다가 상한을 넘으면 멈춘다 — 크기를 밝히지 않은 응답 · 그사이 커진 파일."""
    total = 0
    for chunk in chunks:
        total += len(chunk)
        if 0 < limit < total:
            raise _too_big(limit, None)
        yield chunk


def _declared(response: httpx.Response) -> int | None:
    """응답이 밝힌 몸통 크기(Content-Length) — 압축해 보냈으면 압축된 크기다(푼 것은 더
    크다)."""
    raw = response.headers.get("Content-Length", "").strip()
    return int(raw) if raw.isdigit() else None


def _error_head(response: httpx.Response) -> str:
    """오류 응답 몸통의 앞부분 — 몸통 전부를 받지 않는다."""
    head = bytearray()
    for chunk in response.iter_bytes(ERROR_HEAD):
        head += chunk
        if len(head) >= ERROR_HEAD:
            break
    text = bytes(head[:ERROR_HEAD]).decode(response.encoding or "utf-8", errors="replace")
    return text[:300]


def _local_file(location: str) -> Path:
    """로컬 파일 — 허용 폴더 아래만. 아무 경로나 읽게 두면 이 화면이 서버의 모든 파일을 읽는
    문이 된다."""
    base = get_settings().datasource_dir
    if base is None:
        raise AppError(
            code("DATASOURCES", 33),
            "서버에 파일 폴더(DATASOURCE_DIR)가 정해져 있지 않아 로컬 파일은 읽지 않습니다. "
            "URL 로 주거나 운영자가 .env 에 DATASOURCE_DIR 을 적어야 합니다.",
            status=422,
        )
    root = base.resolve()
    target = (root / location).resolve()
    if root not in target.parents and target != root:
        raise AppError(
            code("DATASOURCES", 33),
            f"파일은 {root} 아래에서만 읽습니다: {location}",
            status=422,
        )
    if not target.is_file():
        raise AppError(code("DATASOURCES", 34), f"파일이 없습니다: {location}", status=502)
    return target


def _read(
    location: str, auth: Auth, transport: httpx.BaseTransport | None, consume: Consume
) -> Rows:
    """파일을 열어 바이트를 **조각으로** `consume` 에 넘긴다 — URL 은 흘려 받고
    (`retry.stream` — 잠깐의 실패면 처음부터 다시), 로컬 파일은 조각으로 읽는다. `consume` 이
    멈추면 남은 몸통은 받지 않는다. 받는 상한(`DATASOURCE_FILE_MAX_BYTES`)은 밝힌 크기로 먼저,
    받는 중에는 받은 만큼으로 본다."""
    limit = get_settings().datasource_file_max_bytes
    if location.startswith(("http://", "https://")):

        def answered(response: httpx.Response) -> Rows:
            if response.status_code >= 400:
                raise AppError(
                    code("DATASOURCES", 12),
                    f"HTTP {response.status_code}: {_error_head(response)}",
                    status=502,
                    details={"upstream_status": response.status_code},
                )
            declared = _declared(response)
            if declared is not None and 0 < limit < declared:
                raise _too_big(limit, declared)
            return consume(_capped(response.iter_bytes(CHUNK), limit))

        try:
            with httpx.Client(
                timeout=odata.TIMEOUT_SECONDS,
                transport=transport,
                headers=auth.headers(),
                auth=auth.basic(),
                follow_redirects=True,
                # 넘겨도 그 주소의 origin 밖으로는 따라가지 않는다(`odata.stay_within`).
                event_hooks={"request": [odata.stay_within(location)]},
            ) as client:
                return retry.stream(client, location, answered)
        except httpx.HTTPError as caught:
            raise AppError(
                code("DATASOURCES", 13),
                f"연결하지 못했습니다: {str(caught)[:300]}",
                status=502,
            ) from None

    target = _local_file(location)
    size = target.stat().st_size
    if 0 < limit < size:
        raise _too_big(limit, size)
    with target.open("rb") as handle:
        return consume(_capped(iter(partial(handle.read, CHUNK), b""), limit))


class _Chunks(io.RawIOBase):
    """바이트 조각의 흐름을 읽기 전용 파일로 — `TextIOWrapper` 가 필요한 만큼만 당겨 푼다."""

    def __init__(self, chunks: Iterator[bytes]) -> None:
        super().__init__()
        self._chunks = chunks
        self._left = b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self._left:
            chunk = next(self._chunks, None)
            if chunk is None:
                return 0
            self._left = chunk
        size = min(len(buffer), len(self._left))
        buffer[:size] = self._left[:size]
        self._left = self._left[size:]
        return size


def _csv_rows(chunks: Iterator[bytes], *, encoding: str, limit: int | None) -> Rows:
    """CSV — 흘려 풀며 **상한보다 한 행 더 읽은 곳에서 멈춘다**(끊겼는지 알려고). 바이트도
    그만큼만 당긴다. 이 글자 판으로 못 풀면 `UnicodeDecodeError` 를 그대로 낸다 — 부르는 쪽이
    다음 판으로 처음부터 다시 연다."""
    out: Rows = []
    with io.TextIOWrapper(
        io.BufferedReader(_Chunks(chunks), CHUNK), encoding=encoding, newline=""
    ) as text:
        try:
            for row in csv.DictReader(text):
                # 열 이름의 앞뒤 공백은 사람 눈에 안 보이는 오타다(`tabular.parse_rows`).
                out.append({(k or "").strip(): v for k, v in row.items() if k is not None})
                if limit is not None and len(out) > limit:
                    break
        except csv.Error as caught:
            raise AppError(
                code("DATASOURCES", 10), f"CSV 를 읽을 수 없습니다: {caught}", status=502
            ) from None
    return out


def _rows_from_xlsx(raw: bytes, sheet: str, limit: int | None = None) -> Rows:
    try:
        from openpyxl import load_workbook
    except ImportError:  # pragma: no cover - requirements 에 있다
        raise AppError(
            code("DATASOURCES", 35), "openpyxl 이 없어 Excel 을 읽지 못합니다.", status=500
        ) from None
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        worksheet = book[sheet] if sheet else book.worksheets[0]
    except KeyError:
        raise AppError(
            code("DATASOURCES", 34),
            f"시트가 없습니다: {sheet}. 있는 것: {', '.join(book.sheetnames)}",
            status=422,
        ) from None
    rows_iter = worksheet.iter_rows(values_only=True)
    header = [str(cell).strip() if cell is not None else "" for cell in next(rows_iter, ())]
    out: Rows = []
    for values in rows_iter:
        if values is None or all(cell is None for cell in values):
            continue
        out.append({name: cell for name, cell in zip(header, values, strict=False) if name})
        # 상한보다 한 행 더 읽은 곳에서 멈춘다 — 나머지 시트는 풀지 않는다.
        if limit is not None and len(out) > limit:
            break
    return out


def _rows_from_json(raw: bytes, limit: int | None = None) -> Rows:
    try:
        text = tabular.decode_text(raw)
    except tabular.TabularError as caught:
        raise AppError(code("DATASOURCES", 10), str(caught), status=502) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as caught:
        raise AppError(
            code("DATASOURCES", 10), f"JSON 을 읽을 수 없습니다: {caught}", status=502
        ) from None
    rows = (
        data.get("rows", data.get("items", data.get("value")))
        if isinstance(data, dict)
        else data
    )
    if not isinstance(rows, list):
        raise AppError(
            code("DATASOURCES", 10),
            'JSON 은 객체의 배열이거나 {"rows": [...]} 여야 합니다.',
            status=502,
        )
    out = [one for one in rows if isinstance(one, dict)]
    return out if limit is None else out[: limit + 1]


def _parse(open_file: Opener, *, fmt: str, sheet: str, max_rows: int | None) -> Rows:
    """연 파일 → 행. `max_rows` 를 주면 그보다 한 행 더 읽은 곳에서 멈춘다(끊겼는지 알려고)."""
    if fmt == "csv":
        for encoding in CSV_ENCODINGS:
            try:
                return open_file(partial(_csv_rows, encoding=encoding, limit=max_rows))
            except UnicodeDecodeError:
                continue  # 이 글자 판이 아니다 — 다음 판으로 처음부터 다시 연다
        raise AppError(
            code("DATASOURCES", 10),
            "글자를 읽을 수 없습니다 — UTF-8 도 CP949 도 아닙니다. 엑셀에서 만든 파일이면 "
            "「CSV UTF-8 (쉼표로 분리)」 로 저장하게 하세요.",
            status=502,
        )
    if fmt == "xlsx":
        return open_file(lambda chunks: _rows_from_xlsx(b"".join(chunks), sheet, max_rows))
    return open_file(lambda chunks: _rows_from_json(b"".join(chunks), max_rows))


def parse_file(
    raw: bytes, *, fmt: str, sheet: str = "", max_rows: int | None = None
) -> list[dict[str, Any]]:
    """바이트 → 행. CSV·JSON 은 일괄 입력와 같은 규칙(BOM 벗김, CP949 도 읽음,
    `{"rows": [...]}` 허용). `max_rows` 를 주면 그보다 한 행 더 읽은 곳에서 멈춘다."""
    return _parse(
        lambda consume: consume(iter([raw])), fmt=fmt, sheet=sheet, max_rows=max_rows
    )


def fetch_file(
    *,
    location: str,
    options: dict[str, Any],
    auth: Auth,
    max_rows: int,
    transport: httpx.BaseTransport | None,
) -> Fetched:
    fmt = _format_of(location, options)
    rows = _parse(
        partial(_read, location, auth, transport),
        fmt=fmt,
        sheet=str(options.get("sheet") or ""),
        max_rows=max_rows,
    )
    out = Fetched(pages=1)
    if len(rows) > max_rows:
        out.truncated = True
        rows = rows[:max_rows]
    out.rows = rows
    return out
