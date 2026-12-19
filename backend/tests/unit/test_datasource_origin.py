"""데이터 소스 받기는 **등록한 주소의 origin(scheme · 호스트 · 포트) 밖으로 요청하지
않는다**(2026-12-19 점검 C4).

원천이 준 다음 쪽 주소(OData `@odata.nextLink` · `__next`, REST 커서의 주소)와 넘김
(redirect)을 그대로 따라가던 때는, 둘째 쪽부터 소스의 인증 비밀(Bearer · `X-API-Key` 같은
이름 붙은 머리글 · Basic)이 원천이 가리킨 아무 주소로 — 평문 http 의 사내 주소 ·
`169.254.169.254` 까지 — 나갔고 그 응답이 행으로 들어왔다. httpx 의 넘김은 다른 곳으로 갈 때
`Authorization` 만 벗기고 이름 붙은 머리글은 그대로 실었다. 정제 키트의
`_SameOriginRedirects`(ADR 0103 §8)와 같은 규칙이다 — 다만 http 를 같은 호스트의 https(기본
포트)로 올리는 것은 따른다(비밀이 같은 곳으로 암호화되어 갈 뿐).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.modules.datasources import fetchers, odata, ra_reports, retry
from app.modules.datasources.models import DataSource
from app.shared.errors import AppError, code

ELSEWHERE = code("DATASOURCES", 67)

#: 인증 방식마다 (Auth, 그 비밀이 머리글에 실리는 꼴).
SECRETS: dict[str, tuple[odata.Auth, str]] = {
    "bearer": (odata.Auth(kind="bearer", secret="TOPSECRET"), "TOPSECRET"),
    "header": (odata.Auth(kind="header", user="X-API-Key", secret="APIKEY"), "APIKEY"),
    "basic": (odata.Auth(kind="basic", user="svc", secret="pw"), "c3ZjOnB3"),  # svc:pw
}


def _carried(request: httpx.Request, secret: str) -> bool:
    return any(secret in value for value in request.headers.values())


@pytest.mark.parametrize("kind", sorted(SECRETS))
@pytest.mark.parametrize(
    "next_link",
    [
        "http://169.254.169.254/latest/meta-data/?x=1",  # 다른 호스트(평문)
        "http://erp-internal:8080/odata/Parts?$skiptoken=1",  # 프록시 뒤의 안쪽 주소
        "https://erp.local:8443/odata/Parts?$skiptoken=1",  # 같은 호스트의 다른 포트
        "http://erp.local/odata/Parts?$skiptoken=1",  # https → http 내림
    ],
)
def test_OData_다음_쪽이_등록한_곳_밖이면_비밀을_보내지_않고_멈춘다(
    kind: str, next_link: str
) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url).startswith("https://erp.local/"):
            return httpx.Response(
                200, json={"value": [{"id": "A"}], "@odata.nextLink": next_link}
            )
        return httpx.Response(200, json={"value": [{"id": "B", "leak": "internal"}]})

    auth, secret = SECRETS[kind]
    with pytest.raises(AppError) as caught:
        odata.fetch(
            base_url="https://erp.local/odata",
            entity_set="Parts",
            auth=auth,
            transport=httpx.MockTransport(answer),
        )
    assert caught.value.code == ELSEWHERE
    # 첫 쪽만 물었다 — 비밀은 등록한 곳에만 갔다.
    assert [str(one.url.copy_with(query=None)) for one in seen] == [
        "https://erp.local/odata/Parts"
    ]
    assert _carried(seen[0], secret)
    said = caught.value.message
    assert "다음 쪽" in said and "https://erp.local" in said
    assert "보내지 않았습니다" in said
    # 오류 문구에는 그 주소의 scheme · 호스트(포트)만 — 경로 · 질의(토큰이 실릴 수
    # 있다)는 싣지 않는다.
    assert "skiptoken" not in said and "meta-data" not in said
    # 다시 해도 같으므로 사람 몫(주소 · 응답 오류)이다.
    assert retry.failure_kind(caught.value) == retry.SOURCE


def test_OData_v2_의_다음_쪽도_같은_규칙이다() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"d": {"results": [{"id": "A"}], "__next": "http://10.0.0.5/sap/Parts?x=1"}},
        )

    with pytest.raises(AppError) as caught:
        odata.fetch(
            base_url="https://sap.local/sap/opu/odata/sap/API",
            entity_set="Parts",
            auth=SECRETS["bearer"][0],
            transport=httpx.MockTransport(answer),
        )
    assert caught.value.code == ELSEWHERE and "http://10.0.0.5" in caught.value.message
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("body", "second"),
    [
        (
            {"value": [{"id": "A"}], "@odata.nextLink": "Parts?$skiptoken=2"},
            "https://erp.local/odata/Parts?$skiptoken=2",
        ),
        (
            {"d": {"results": [{"id": "A"}], "__next": "/odata/Parts?$skiptoken=2"}},
            "https://erp.local/odata/Parts?$skiptoken=2",
        ),
    ],
)
def test_OData_상대_경로_다음_쪽은_등록한_주소_기준으로_풀어_따라간다(
    body: dict[str, Any], second: str
) -> None:
    """상대 경로 nextLink 는 예전에는 주소 꼴 오류(「연결하지 못했습니다」)로 동기화를
    멈췄다."""
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "skiptoken" in str(request.url):
            return httpx.Response(200, json={"value": [{"id": "B"}]})
        return httpx.Response(200, json=body)

    got = odata.fetch(
        base_url="https://erp.local/odata",
        entity_set="Parts",
        auth=SECRETS["bearer"][0],
        transport=httpx.MockTransport(answer),
    )
    assert [row["id"] for row in got.rows] == ["A", "B"]
    assert str(seen[1].url) == second
    assert seen[1].headers["Authorization"] == "Bearer TOPSECRET"


@pytest.mark.parametrize(
    ("base_url", "next_link"),
    [
        # 포트를 적었든 안 적었든, 호스트의 대소문자가 달라도 같은 곳이다.
        ("https://erp.local/odata", "https://ERP.local:443/odata/Parts?$skiptoken=2"),
        ("http://erp.local:8080/odata", "http://erp.local:8080/odata/Parts?$skiptoken=2"),
        # 같은 호스트를 https 로 올리는 것은 따른다.
        ("http://erp.local/odata", "https://erp.local/odata/Parts?$skiptoken=2"),
    ],
)
def test_OData_같은_곳의_다음_쪽은_따라간다(base_url: str, next_link: str) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if "skiptoken" in str(request.url):
            return httpx.Response(200, json={"value": [{"id": "B"}]})
        return httpx.Response(200, json={"value": [{"id": "A"}], "@odata.nextLink": next_link})

    got = odata.fetch(
        base_url=base_url,
        entity_set="Parts",
        auth=SECRETS["header"][0],
        transport=httpx.MockTransport(answer),
    )
    assert [row["id"] for row in got.rows] == ["A", "B"]


def _rest(transport: httpx.BaseTransport, auth: odata.Auth) -> odata.Fetched:
    return fetchers.fetch_rest(
        base_url="http://api.local/v1",
        path="parts",
        options={"rows_path": "items", "paging": "cursor"},
        auth=auth,
        page_size=1,
        max_rows=100,
        transport=transport,
    )


def test_REST_커서_주소가_등록한_곳_밖이면_멈춘다() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.local":
            return httpx.Response(
                200, json={"items": [{"id": "A"}], "next": "http://10.0.0.5:8080/admin/export"}
            )
        return httpx.Response(200, json={"items": [{"id": "B"}]})

    with pytest.raises(AppError) as caught:
        _rest(httpx.MockTransport(answer), odata.Auth(kind="bearer", secret="TOK"))
    assert caught.value.code == ELSEWHERE
    assert (
        "http://10.0.0.5:8080" in caught.value.message and "admin" not in caught.value.message
    )
    assert {one.url.host for one in seen} == {"api.local"}


def test_REST_같은_곳의_커서_주소는_따라간다() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/after/1"):
            return httpx.Response(200, json={"items": [{"id": "B"}]})
        return httpx.Response(
            200, json={"items": [{"id": "A"}], "next": "http://api.local/v1/parts/after/1"}
        )

    got = _rest(httpx.MockTransport(answer), odata.Auth(kind="bearer", secret="TOK"))
    assert [row["id"] for row in got.rows] == ["A", "B"]


HEADER = SECRETS["header"][0]


def _ra_source(base_url: str) -> DataSource:
    return DataSource(kind=ra_reports.KIND, base_url=base_url, options={"board": "lab"})


#: 받기마다 「등록한 주소가 https://src.local 인 소스로 한 번 받는다」.
CALLS: dict[str, Callable[[httpx.BaseTransport], Any]] = {
    "odata": lambda t: odata.fetch(
        base_url="https://src.local/odata", entity_set="Parts", auth=HEADER, transport=t
    ),
    "rest": lambda t: fetchers.fetch_rest(
        base_url="https://src.local/v1",
        path="parts",
        options={},
        auth=HEADER,
        page_size=10,
        max_rows=10,
        transport=t,
    ),
    "file": lambda t: fetchers.fetch_file(
        location="https://src.local/export.csv",
        options={},
        auth=HEADER,
        max_rows=10,
        transport=t,
    ),
    "sp_core": lambda t: fetchers.fetch_sp_core(
        base_url="https://src.local/api",
        type_slug="vendor",
        since="",
        auth=HEADER,
        page_size=10,
        max_rows=10,
        transport=t,
    ),
    "core_catalog": lambda t: fetchers.core_catalog(
        base_url="https://src.local/api", auth=HEADER, transport=t
    ),
    "core_definitions": lambda t: fetchers.core_definitions(
        base_url="https://src.local/api", auth=HEADER, transport=t, groups=[], known=""
    ),
    "ra_feed": lambda t: ra_reports.fetch(
        _ra_source("https://src.local"),
        auth=HEADER,
        mode="initial",
        page_size=10,
        max_rows=10,
        transport=t,
    ),
    "ra_boards": lambda t: ra_reports.boards(
        _ra_source("https://src.local"), auth=HEADER, transport=t
    ),
}


@pytest.mark.parametrize("name", sorted(CALLS))
@pytest.mark.parametrize(
    "location",
    [
        "https://sso.example/login?next=/x",  # 포털 · SSO 의 로그인 화면
        "http://169.254.169.254/latest/meta-data/",
        "http://src.local/odata/Parts",  # 같은 호스트지만 https → http 내림
    ],
)
def test_다른_곳으로_넘기면_따라가지_않고_비밀을_보내지_않는다(
    name: str, location: str
) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url).startswith("https://src.local/"):
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200, json={"value": [], "items": [], "types": []})

    with pytest.raises(AppError) as caught:
        CALLS[name](httpx.MockTransport(answer))
    assert caught.value.code == ELSEWHERE, caught.value.message
    assert all(str(one.url).startswith("https://src.local/") for one in seen)
    assert len(seen) == 1
    said = caught.value.message
    assert "넘겨" in said and "https://src.local" in said and "보내지 않았습니다" in said
    assert "login" not in said and "meta-data" not in said


def test_같은_곳_안의_넘김과_https_로_올리는_넘김은_따라간다() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.scheme == "http":
            return httpx.Response(301, headers={"Location": "https://src.local/odata/Parts"})
        if not request.url.path.endswith("/"):
            return httpx.Response(307, headers={"Location": "/odata/Parts/"})
        return httpx.Response(200, json={"value": [{"id": "A"}]})

    got = odata.fetch(
        base_url="http://src.local/odata",
        entity_set="Parts",
        auth=SECRETS["bearer"][0],
        transport=httpx.MockTransport(answer),
    )
    assert [row["id"] for row in got.rows] == ["A"]
    assert [str(one.url.copy_with(query=None)) for one in seen] == [
        "http://src.local/odata/Parts",
        "https://src.local/odata/Parts",
        "https://src.local/odata/Parts/",
    ]
    assert all(one.headers["Authorization"] == "Bearer TOPSECRET" for one in seen)
