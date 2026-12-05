"""검증된 호출 예시(ADR 0111) — 사람이 맞다고 한 「질문 → 호출」 을 비슷한 질문에 돌려준다.

- 저장 · 삭제 · 다시 계산은 시스템 관리자만, 찾기는 누구나. 같은 질문(공백 · 대소문자)은
  그 줄을 바꾼다.
- 뜻으로(코사인 0.5 이상) 찾고, 뜻으로 못 찾으면(꺼짐 · 닿지 않음) 글자 겹침으로 찾는다.
- 인자가 가리키는 타입이 지금 없으면 낡음. 크기 · 수의 상한.

뜻의 자리는 **가짜 Ollama** 가 준다 — 이 PC 에 진짜 Ollama 가 있어도 시험이 그것을 부르지 않게
기본은 「닿지 않음」 이다.
"""

from __future__ import annotations

import json
import math
import uuid
import zlib
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.modules.aiexamples import services
from app.modules.aiexamples.models import CallExample
from app.shared import embedding, vectors
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_type

#: 가짜 뜻 — 묶음 안의 낱말이 있으면 그 차원이 선다. 두 묶음이 다 같으면 약 0.96, 하나도 안
#: 맞으면 0(글마다 제 방향 하나가 따로 있다).
CONCEPTS = (
    ("국가", "나라"),
    ("접수", "서비스"),
    ("재질", "칸"),
)


def _vector(text: str) -> list[float]:
    at = [0.0] * vectors.DIM
    for dim, words in enumerate(CONCEPTS):
        if any(word in text for word in words):
            at[dim] = 1.0
    at[len(CONCEPTS) + zlib.crc32(text.encode()) % (vectors.DIM - len(CONCEPTS))] = 0.3
    size = math.sqrt(sum(one * one for one in at))
    return [one / size for one in at]


class Ollama:
    def __init__(self) -> None:
        self.up = False
        self.asked: list[list[str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.up:
            raise httpx.ConnectError("닿지 않음")
        texts = list(json.loads(request.content or b"{}").get("input") or [])
        self.asked.append(texts)
        return httpx.Response(200, json={"embeddings": [_vector(one) for one in texts]})


@pytest.fixture(autouse=True)
def ollama(db: Session) -> Iterator[Ollama]:
    fake = Ollama()
    embedding.transport = httpx.MockTransport(fake)
    db.execute(delete(CallExample))
    db.commit()
    yield fake
    embedding.transport = None
    db.execute(delete(CallExample))
    db.commit()


COUNT = "작년 시장 서비스 접수가 국가별로 몇 건씩이야?"
COUNT_CALL = {
    "tool": "objects_summary",
    "args": {"type_slug": "svc_case", "group_by": "properties.country"},
}


def _save(client: TestClient, who: Signed, question: str = COUNT, **body: Any) -> Any:
    return client.post(
        "/api/call-examples",
        json={"question": question, "calls": body.pop("calls", [COUNT_CALL]), **body},
        headers=who.headers,
    )


def _find(
    client: TestClient, who: Signed, question: str = "", **params: Any
) -> dict[str, Any]:
    got = client.get(
        "/api/call-examples", params={"q": question, **params}, headers=who.headers
    )
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_시스템_관리자만_저장하고_같은_질문은_그_줄을_바꾸며_누구나_찾는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    made = _save(client, admin, note="기간은 received_date 로 거른다")
    assert made.status_code == 200, made.text
    first = made.json()
    assert first["saved_by_label"] and first["note"] == "기간은 received_date 로 거른다"
    assert first["meaning"] is False, "Ollama 가 닿지 않으면 뜻의 자리 없이 저장한다"

    refused = _save(client, member)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == code("AUTH", 103)

    # 공백 · 대소문자만 다른 같은 질문 — 새 줄이 아니라 그 줄의 호출을 바꾼다.
    again = _save(
        client,
        admin,
        question="  작년  시장 서비스 접수가 국가별로   몇 건씩이야? ",
        calls=[COUNT_CALL, {"tool": "object_fields", "args": {"type_slug": "svc_case"}}],
    )
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first["id"]
    assert [one["tool"] for one in again.json()["calls"]] == [
        "objects_summary",
        "object_fields",
    ]
    assert again.json()["note"] == "", "메모도 새로 보낸 것으로"

    # 뜻으로 못 찾으니 글자로 — 같은 말을 쓴 질문은 잡는다.
    found = _find(client, member, "작년 국가별 서비스 접수 건수")
    assert found["how"] == "글자" and found["problem"], found
    assert found["total"] == 1 and found["items"][0]["by"] == "글자"
    assert found["items"][0]["score"] >= services.LETTERS_MIN
    assert _find(client, member, "부품에 재질 칸 추가해 줘")["total"] == 0

    listed = _find(client, member)
    assert (
        listed["how"] == "전부" and listed["saved"] == 1 and listed["limit"] == services.LIMIT
    )

    assert (
        client.delete(f"/api/call-examples/{first['id']}", headers=member.headers).status_code
        == 403
    )
    assert (
        client.delete(f"/api/call-examples/{first['id']}", headers=admin.headers).status_code
        == 204
    )
    gone = client.delete(f"/api/call-examples/{first['id']}", headers=admin.headers)
    assert gone.status_code == 404
    assert gone.json()["error"]["code"] == code("AIEXAMPLES", 3)


def test_바꿔_말한_질문을_뜻으로_찾고_꼴이_다른_질문은_주지_않는다(
    client: TestClient, admin: Signed, member: Signed, ollama: Ollama
) -> None:
    ollama.up = True
    assert _save(client, admin).json()["meaning"] is True
    material = _save(
        client,
        admin,
        question="부품에 재질 칸 추가해 줘",
        calls=[
            {"tool": "ontology_add_property", "args": {"type_slug": "part", "key": "material"}}
        ],
    )
    assert material.status_code == 200, material.text

    found = _find(client, member, "2025년에 나라마다 서비스 접수 몇 건 들어왔어?")
    assert found["how"] == "뜻" and found["problem"] is None
    assert [one["question"] for one in found["items"]] == [COUNT], found
    assert found["items"][0]["by"] == "뜻" and found["items"][0]["score"] > 0.9

    # 뜻이 먼 질문은 문턱(0.5) 아래 — 꼴이 다른 것을 예시로 주지 않는다.
    assert _find(client, member, "부서별 사용자 수")["total"] == 0

    # 뜻으로 맞춘 것이 글자로 맞춘 것보다 앞이다 — 모델이 바뀌어 옛 자리가 된 예시는 글자로.
    stale_model = _save(client, admin, question="국가별 서비스 접수 수 알려줘")
    assert stale_model.status_code == 200
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(services, "model_name", lambda: "다른-모델")
        listed = _find(client, member)
        assert all(one["meaning"] is False for one in listed["items"])
        mixed = _find(client, member, "국가별 서비스 접수 수")
        assert {one["by"] for one in mixed["items"]} == {"글자"}, mixed


def test_인자가_가리키는_타입이_지금_없으면_낡음이다(
    client: TestClient, admin: Signed
) -> None:
    kept = _make_type(client, admin, "case")
    gone = f"gone_{uuid.uuid4().hex[:6]}"
    made = _save(
        client,
        admin,
        question="모델마다 접수 몇 건",
        calls=[
            {"tool": "objects_summary", "args": {"type_slug": kept}},
            {
                "tool": "objects_list",
                "args": {"type_slug": kept, "columns": [{"type_slug": gone}]},
            },
        ],
    )
    assert made.status_code == 200, made.text
    assert made.json()["stale"] == [f"타입 {gone} 이(가) 없습니다"]


def test_크기와_수의_상한_모르는_칸은_거절한다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = _save(client, admin, calls=[{"tool": "objects_list", "args": {"q": "가" * 4000}}])
    assert big.status_code == 422
    assert big.json()["error"]["code"] == code("AIEXAMPLES", 1)

    bad_tool = _save(client, admin, calls=[{"tool": "Objects List", "args": {}}])
    assert bad_tool.status_code == 422
    unknown = _save(client, admin, answer="모르는 칸")
    assert unknown.status_code == 422

    monkeypatch.setattr(services, "LIMIT", 1)
    assert _save(client, admin).status_code == 200
    full = _save(client, admin, question="부서별 부품 수")
    assert full.status_code == 409
    assert full.json()["error"]["code"] == code("AIEXAMPLES", 2)
    assert _save(client, admin, note="다시 저장은 된다").status_code == 200


def test_다시_계산은_뜻의_자리가_없는_예시를_채운다(
    client: TestClient, admin: Signed, member: Signed, ollama: Ollama
) -> None:
    assert _save(client, admin).json()["meaning"] is False
    down = client.post("/api/call-examples/refresh", headers=admin.headers)
    assert down.status_code == 200 and down.json()["done"] == 0 and down.json()["problem"]

    ollama.up = True
    assert client.post("/api/call-examples/refresh", headers=member.headers).status_code == 403
    done = client.post("/api/call-examples/refresh", headers=admin.headers)
    assert done.json() == {"done": 1, "problem": None}
    assert _find(client, member)["items"][0]["meaning"] is True
    again = client.post("/api/call-examples/refresh", headers=admin.headers)
    assert again.json()["done"] == 0, "이미 지금 모델의 자리가 있으면 다시 안 바꾼다"


def test_토큰은_읽기로_찾고_저장은_ontology_write_와_시스템_관리자(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    def token(who: Signed, scopes: list[str]) -> dict[str, str]:
        made = client.post(
            "/api/auth/tokens",
            json={"name": f"t{len(scopes)}", "scopes": scopes},
            headers=who.headers,
        )
        assert made.status_code == 201, made.text
        return {"Authorization": f"Bearer {made.json()['token']}"}

    body = {"question": COUNT, "calls": [COUNT_CALL]}
    reader = token(admin, ["read"])
    assert client.get("/api/call-examples", headers=reader).status_code == 200
    refused = client.post("/api/call-examples", json=body, headers=reader)
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == code("AUTH", 106)

    writer = token(admin, ["read", "ontology:write"])
    assert client.post("/api/call-examples", json=body, headers=writer).status_code == 200
    member_writer = token(member, ["read", "ontology:write"])
    assert (
        client.post("/api/call-examples", json=body, headers=member_writer).status_code == 403
    )
