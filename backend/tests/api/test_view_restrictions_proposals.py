"""정의 제안(ADR 0096)의 계획은 볼 수 없는 저장값을 싣지 않는다 — 2026-12-19 점검 A16.

정의 제안은 로그인한 누구나 낸다. 그런데 그 계획은 시스템 관리자 전용이던 정의 가져오기의
계획이라 그 타입의 저장값을 가시성 없이 읽고 오류 · 경고에 실제 값을 실었다 — 칸 규칙(ADR
0112)으로 다른 부서만 보게 한 「단가 비고」 의 값이, 그 칸을 수로 바꾸는 제안 한 번에 409 의
말로 나왔다(종류를 바꿔 다시 보내면 다른 값도).

- 모든 객체 · 칸을 보지 못하는 제안자(`sees_everything` 이 아닌 사람)의 계획은 값 · 객체 이름
  대신 「값은 싣지 않습니다」 와 건수만 싣는다 — 변환할 수 없는 값, 겹치는 유일 값과 그 객체
  이름, 지운 키에 남은 값의 견본. 409 의 말과 남기는 계획 둘 다.
- 전부를 보는 사람(시스템 관리자, 열람 제한이 없는 기본 설치의 구성원)의 계획은 그대로다.
- 가리는지는 **제안자로** 정한다 — 관리자가 검토함에서 다시 세어도 지문이 같아 적용된다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.modules.ontology.models import ViewRestriction
from app.modules.ontology.retype import HIDDEN_VALUES
from tests.api.conftest import Signed, finish_job
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_ontology_proposals import _plan, _propose, _row, _token, _value
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _rule(client: TestClient, admin: Signed, **body: Any) -> None:
    made = client.post("/api/ontology/view-restrictions", json=body, headers=admin.headers)
    assert made.status_code == 201, made.text


def _schema(slug: str, key: str, label: str, data_type: str, **more: Any) -> dict[str, Any]:
    return {
        "types": [
            {
                "slug": slug,
                "properties": [{"key": key, "label": label, "data_type": data_type, **more}],
            }
        ]
    }


def _lines(refused: Any) -> list[str]:
    error = refused.json()["error"]
    return [str(error["message"]), *(str(one) for one in error["details"]["errors"])]


def _level(client: TestClient, admin: Signed, part: str) -> None:
    _make_property(
        client,
        admin,
        part,
        key="level",
        label="보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )


def test_칸_규칙으로_가린_값은_종류를_바꾸는_제안의_오류에_나오지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, part, key="price_note", label="단가 비고", data_type="text")
    for label, note in (
        ("볼트", "A사 특가 별도"),
        ("너트", "A사 특가 별도"),
        ("와셔", "협의"),
        ("핀", "100"),
    ):
        _make_object(
            client,
            admin,
            part,
            label=f"{label}{tag}",
            workspace_slug=None,
            properties={"price_note": note},
        )
    body = {"schema": _schema(part, "price_note", "단가 비고", "number")}

    # 규칙이 없으면(기본 설치) 구성원도 그 값을 본다 — 말도 그대로다.
    opened = _propose(client, member, body)
    assert opened.status_code == 409, opened.text
    assert "「A사 특가 별도」(2)" in opened.text, opened.text

    _rule(client, admin, type_slug=part, kind="field", key="price_note", workspaces=[far])
    for who in (member, _token(client, member, ["read", "objects:write"])):
        refused = _propose(client, who, body)
        assert refused.status_code == 409 and "ONTOLOGY-0107" in refused.text, refused.text
        lines = _lines(refused)
        assert any("2종 3건" in one and HIDDEN_VALUES in one for one in lines), lines
        assert "A사 특가 별도" not in refused.text and "협의" not in refused.text, lines

    # 전부를 보는 시스템 관리자의 제안은 값을 든다(고칠 값을 알아야 한다).
    shown = _propose(client, admin, body)
    assert shown.status_code == 409, shown.text
    assert "「A사 특가 별도」(2)" in shown.text and "「협의」(1)" in shown.text, shown.text


def test_겹치는_유일_값과_가린_객체의_이름을_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, part, key="code", label="품번", data_type="text")
    _level(client, admin, part)
    _make_object(
        client,
        admin,
        part,
        label=f"열린{tag}",
        workspace_slug=None,
        properties={"code": "1000", "level": "공개"},
    )
    _make_object(
        client,
        admin,
        part,
        label=f"숨은{tag}",
        workspace_slug=None,
        properties={"code": "1,000", "level": "대외비"},
    )
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    body = {"schema": _schema(part, "code", "품번", "number", unique=True)}

    refused = _propose(client, member, body)
    assert refused.status_code == 409, refused.text
    lines = _lines(refused)
    assert any("유일해야 하는 값 1개가 겹칩니다(객체 2개)" in one for one in lines), lines
    assert f"숨은{tag}" not in refused.text and "값 1000 이(가)" not in refused.text, lines

    shown = _propose(client, admin, body)
    assert shown.status_code == 409, shown.text
    assert "값 1000 이(가) 겹칩니다" in shown.text and f"숨은{tag}" in shown.text, shown.text


def test_지운_키에_남은_값의_견본을_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(client, admin, part, key="memo", label="메모", data_type="text")
    _level(client, admin, part)
    _make_object(
        client,
        admin,
        part,
        label=f"숨은{tag}",
        workspace_slug=None,
        properties={"memo": "기밀 메모 A", "level": "대외비"},
    )
    gone = client.delete(f"/api/ontology/types/{part}/properties/memo", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    _rule(
        client,
        admin,
        type_slug=part,
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    body = {"schema": _schema(part, "memo", "메모", "number")}

    refused = _propose(client, member, body)
    assert refused.status_code == 409, refused.text
    lines = _lines(refused)
    assert any(
        "새 정의의 종류(숫자)에 맞지 않습니다" in one and HIDDEN_VALUES in one for one in lines
    ), lines
    assert "기밀 메모 A" not in refused.text, lines

    shown = _propose(client, admin, body)
    assert shown.status_code == 409 and "「기밀 메모 A」" in shown.text, shown.text


def test_남기는_계획도_값을_가리고_관리자가_다시_세어도_지문이_같아_적용된다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """허브(원천)가 관리하는 타입의 종류 변경은 변환할 수 없는 값을 비우고 경고로 말한다 —
    오류가 아니라 제안이 서고, 그 경고가 계획에 남아 제안자가 다시 읽는다."""
    tag = uuid.uuid4().hex[:6]
    far = _elsewhere(client, admin)
    part = _make_type(client, admin, label="허브 부품", key_policy="optional")
    _make_property(client, admin, part, key="price_note", label="단가 비고", data_type="text")
    secret = _make_object(
        client,
        admin,
        part,
        label=f"볼트{tag}",
        workspace_slug=None,
        properties={"price_note": "A사 특가 별도"},
    )
    plain = _make_object(
        client,
        admin,
        part,
        label=f"너트{tag}",
        workspace_slug=None,
        properties={"price_note": "100"},
    )
    locked = client.post(
        "/api/ontology/import?dry_run=false&source=hubx",
        json=_schema(part, "price_note", "단가 비고", "text"),
        headers=admin.headers,
    )
    assert locked.status_code == 200 and locked.json()["applied"] is True, locked.text
    _rule(client, admin, type_slug=part, kind="field", key="price_note", workspaces=[far])

    made = _propose(
        client,
        member,
        {"schema": _schema(part, "price_note", "단가 비고", "number"), "source": "hubx"},
    )
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    warnings = made.json()["plan"]["warnings"]
    assert any(
        "변환할 수 없는 값 1건을 비웁니다" in one and HIDDEN_VALUES in one for one in warnings
    ), warnings
    assert "A사 특가 별도" not in made.text
    again = client.get(f"/api/ontology/proposals/{pid}", headers=member.headers)
    assert again.status_code == 200 and "A사 특가 별도" not in again.text, again.text

    # 관리자가 고르면 지금 정의로 다시 센다 — 제안자로 가리므로 지문이 같다(「다시 셈」 아님).
    outcome = _plan(client, admin, pid, _value(client, admin, pid, "accept"))
    assert outcome["outcomes"][0]["status"] == "apply", outcome
    applied = client.post(
        "/api/review/apply",
        json={"decisions": outcome["decisions"], "fingerprint": outcome["fingerprint"]},
        headers=admin.headers,
    )
    assert applied.status_code == 202, applied.text  # 저장값을 바꾸는 적용은 작업으로 간다
    done = finish_job(client, admin, {"id": applied.json()["job_id"]})
    assert done["status"] == "done", done
    assert _row(db, pid).status == "accepted"
    values = {
        one["id"]: one["properties"].get("price_note")
        for one in client.get(f"/api/objects/{part}", headers=admin.headers).json()["items"]
    }
    assert values == {secret["id"]: None, plain["id"]: 100}, values
