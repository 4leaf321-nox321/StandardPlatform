"""NUL(`\\x00`)이 든 입력은 **422 로 칸을 말한다** — 500 「서버 오류」 가 아니다(2026-12-05
점검).

Postgres 의 text 는 NUL 을 못 담고 JSONB 는 `\\u0000` 을 거절한다. 그대로 보내면 드라이버 ·
DB 가 거절한 것(`DataError`)을 전역 처리기가 COMMON-500 으로 내, 사람은 고장으로 읽고 AI 는
같은 것을 다시 보냈다. 칸을 아는 자리는 받는 자리에서 칸 이름과 함께 거절하고(OBJECTS-163 ·
ONTOLOGY-117), 그 밖의 자리(검색어 같은)는 오류 처리기가 그 오류를 가려 같은 말로 422 를 낸다.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type

NUL = "\x00"
FIELD_NUL = code("OBJECTS", 163)
VALUE_NUL = code("ONTOLOGY", 117)
COMMON_NUL = code("COMMON", 422)


def _part(client: TestClient, admin: Signed) -> str:
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, part, key="color", label="색", data_type="text")
    _make_property(client, admin, part, key="tags", label="태그", data_type="text", multi=True)
    _make_property(client, admin, part, key="body", label="본문", data_type="document")
    return part


def _error(response: Any) -> tuple[int, str, str]:
    body = response.json()
    return response.status_code, body["error"]["code"], body["error"]["message"]


@pytest.mark.parametrize(
    ("body", "wanted", "said"),
    [
        ({"label": f"볼트{NUL}"}, FIELD_NUL, "이름"),
        ({"label": "볼트", "description": f"설명{NUL}"}, FIELD_NUL, "설명"),
        ({"label": "볼트", "key": f"B{NUL}1"}, FIELD_NUL, "식별자"),
        ({"label": "볼트", "properties": {"color": f"회{NUL}색"}}, VALUE_NUL, "색"),
        ({"label": "볼트", "properties": {"tags": ["a", f"b{NUL}"]}}, VALUE_NUL, "태그"),
    ],
)
def test_만들기의_NUL_은_칸을_말하고_422(
    client: TestClient, admin: Signed, body: dict[str, Any], wanted: str, said: str
) -> None:
    part = _part(client, admin)
    got = client.post(
        f"/api/objects/{part}",
        json={"workspace_slug": admin.workspace, **body},
        headers=admin.headers,
    )
    status, error, message = _error(got)
    assert (status, error) == (422, wanted), got.text
    assert said in message and "NUL" in message


@pytest.mark.parametrize(
    ("body", "wanted"),
    [
        ({"label": f"볼트{NUL}"}, FIELD_NUL),
        ({"description": f"{NUL}"}, FIELD_NUL),
        ({"properties": {"color": f"{NUL}"}}, VALUE_NUL),
    ],
)
def test_고치기의_NUL_도_422_이고_아무것도_안_바뀐다(
    client: TestClient, admin: Signed, body: dict[str, Any], wanted: str
) -> None:
    part = _part(client, admin)
    bolt = _make_object(client, admin, part, label="볼트", properties={"color": "회색"})
    got = client.patch(f"/api/objects/{part}/{bolt['id']}", json=body, headers=admin.headers)
    assert _error(got)[:2] == (422, wanted), got.text
    now = client.get(f"/api/objects/{part}/{bolt['id']}", headers=admin.headers).json()
    assert now["object"]["label"] == "볼트"
    assert now["object"]["properties"] == {"color": "회색"}


def test_문서_본문의_NUL_은_422(client: TestClient, admin: Signed) -> None:
    part = _part(client, admin)
    paper = _make_object(client, admin, part, label="백서")
    got = client.put(
        f"/api/objects/{part}/{paper['id']}/documents/body",
        json={"body": f"# 힌지{NUL}\n\n내구", "base_revision": 0},
        headers=admin.headers,
    )
    status, error, message = _error(got)
    assert (status, error) == (422, FIELD_NUL), got.text
    assert "문서 본문" in message


def test_검색어의_NUL_은_오류_처리기가_422_로(client: TestClient, admin: Signed) -> None:
    """검색어는 칸마다 받는 자리가 많다(목록 · 고르기 · 찾기) — 하나하나 막는 대신 드라이버가
    거절한 그 오류를 처리기가 가려 422 로 낸다."""
    part = _part(client, admin)
    _make_object(client, admin, part, label="볼트")
    got = client.get(f"/api/objects/{part}", params={"q": f"볼{NUL}"}, headers=admin.headers)
    status, error, message = _error(got)
    assert (status, error) == (422, COMMON_NUL), got.text
    assert "NUL" in message
    assert got.json()["error"]["details"] == {"reason": "nul"}


def test_행으로_넣기의_NUL_은_그_줄의_오류다(client: TestClient, admin: Signed) -> None:
    """계획이 줄마다 말한다 — 적용에서 터져 통째로 500 이 되지 않는다."""
    part = _part(client, admin)
    rows = [
        {"key": "OK-1", "label": "볼트"},
        {"key": "N-1", "label": f"너트{NUL}"},
        {"key": "N-2", "label": "와셔", "description": f"{NUL}"},
        {"key": "N-3", "label": "핀", "color": f"{NUL}"},
        {"key": "N-4", "label": "링", "aliases": [f"고리{NUL}"]},
        {"key": f"N{NUL}5", "label": "캡"},
    ]
    for apply in (False, True):
        got = client.post(
            f"/api/objects/{part}/import-rows",
            json={"rows": rows, "workspace_slug": admin.workspace, "apply": apply},
            headers=admin.headers,
        )
        assert got.status_code == 200, got.text
        plan = got.json()
        assert plan["applied"] is False
        actions = [one["action"] for one in plan["rows"]]
        assert actions == ["create", "error", "error", "error", "error", "error"], plan
        messages = [one["message"] for one in plan["rows"][1:]]
        assert all("NUL" in one for one in messages), messages
    listed = client.get(f"/api/objects/{part}", headers=admin.headers).json()
    assert listed["total"] == 0, "오류 줄이 있으면 아무것도 안 넣는다"
