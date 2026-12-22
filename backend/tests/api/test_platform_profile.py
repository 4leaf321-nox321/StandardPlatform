"""플랫폼의 자기소개 — **같은 도구를 가진 플랫폼 여럿 가운데 어디에 물을지** 고르는 단서.

같은 틀로 띄운 플랫폼 여럿이 한 에이전트에 도구로 붙으면 도구 이름 · 설명이 전부 같다. MCP
서버가 이 소개를 읽어 안내문 첫머리에 싣는데, 안내문은 토큰을 싣기 전에 서야 하므로 **로그인
없이** 읽혀야 한다. 고치는 것은 시스템 관리자뿐이고, 토큰이면 `ontology:write` 가 든다.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.audit.models import AuditEntry
from app.modules.datasources.models import DataSource
from app.modules.ontology.models import ObjectType
from app.modules.server.models import PlatformProfile
from tests.api.conftest import Signed, maintenance_counts
from tests.api.test_ontology import _make_object, _make_property, _make_type
from tests.api.test_view_scope import _elsewhere

PATH = "/api/server/profile"


@pytest.fixture
def fresh(db: Session) -> Iterator[None]:
    """한 행짜리 표다 — 시험 사이에 남기지 않는다."""
    db.query(PlatformProfile).delete()
    db.commit()
    yield
    db.query(PlatformProfile).delete()
    db.commit()


def _token(client: TestClient, admin: Signed, scopes: list[str]) -> dict[str, str]:
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"t-{'-'.join(scopes)}", "scopes": scopes},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


def test_로그인_없이_읽히고_아직_안_적었으면_빈_소개다(
    client: TestClient, fresh: None
) -> None:
    got = client.get(PATH)
    assert got.status_code == 200, got.text
    body = got.json()
    settings = get_settings()
    assert body["slug"] == settings.app_slug and body["name"] == settings.app_name
    assert body["summary"] == "" and body["notes"] == "" and body["updated_at"] is None


def test_시스템_관리자만_고치고_감사에_전후가_남는다(
    client: TestClient, admin: Signed, member: Signed, db: Session, fresh: None
) -> None:
    payload = {
        "summary": "CAE 그룹의 보고서 · 해석 기록 · 개발모델",
        "notes": "코어 기준정보(개발모델 · 과제)의 정본은 허브다.",
    }
    refused = client.put(PATH, json=payload, headers=member.headers)
    assert refused.status_code == 403

    padded = {**payload, "summary": f"  {payload['summary']}  "}
    saved = client.put(PATH, json=padded, headers=admin.headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["summary"] == payload["summary"]  # 앞뒤 공백은 떼고
    assert client.get(PATH).json()["notes"] == payload["notes"]

    entry = db.scalars(
        select(AuditEntry)
        .where(AuditEntry.action == "server.profile")
        .order_by(AuditEntry.seq.desc())
    ).first()
    assert entry is not None
    assert entry.changes["after"]["summary"] == payload["summary"]
    assert entry.changes["before"] == {"summary": "", "notes": ""}

    too_long = client.put(PATH, json={"summary": "가" * 301}, headers=admin.headers)
    assert too_long.status_code == 422


def test_토큰은_정의를_바꾸는_범위가_있어야_고친다(
    client: TestClient, admin: Signed, fresh: None
) -> None:
    """에이전트가 이 글로 플랫폼을 고른다 — 정의를 바꾸는 일과 같은 무게. 같은 서버 화면의
    다른 쓰기(확장 켜기)는 토큰에 열리지 않는다."""
    reader = _token(client, admin, ["read"])
    assert client.put(PATH, json={"summary": "x"}, headers=reader).status_code == 403
    writer = _token(client, admin, ["read", "ontology:write"])
    done = client.put(PATH, json={"summary": "보고서 쌍둥이"}, headers=writer)
    assert done.status_code == 200, done.text
    toggled = client.patch(
        "/api/server/extensions/sample", json={"enabled": True}, headers=writer
    )
    assert toggled.status_code == 403


def test_지금_담긴_것은_로그인한_사람에게만_읽을_때_센다(
    client: TestClient, admin: Signed, member: Signed, fresh: None
) -> None:
    """사람이 쓴 소개는 쓴 날에 멈춘다 — 담긴 것은 읽을 때마다 세어 늘 지금이다. 로그인 없는
    소개에는 싣지 않는다(타입 이름 · 건수는 로그인한 사람의 것)."""
    _make_type(client, admin, label="보고서", key_policy="optional")
    assert "facts" not in client.get(PATH).json()
    assert client.get(f"{PATH}/live").status_code == 401
    live = client.get(f"{PATH}/live", headers=member.headers)
    assert live.status_code == 200, live.text
    body = live.json()
    types = next(one for one in body["facts"] if one["key"] == "types")
    assert types["label"] == "담긴 것" and types["lines"][0].startswith(("기록 — ", "축 — "))
    assert body["stale"] == ["자기소개를 아직 안 적었다"]


def _incoming(client: TestClient, who: Signed) -> tuple[str, int]:
    """그 사람의 「지금 담긴 것」 전부(글)와 「들어오는 곳」 이 말하는 소스 수(늘어놓은 것과
    「그 밖에 N곳」)."""
    live = client.get(f"{PATH}/live", headers=who.headers)
    assert live.status_code == 200, live.text
    facts = live.json()["facts"]
    line = next((one["lines"][0] for one in facts if one["key"] == "datasources"), "")
    head, _, rest = line.partition(" · 그 밖에 ")
    count = head.count(" → ") + (int(rest.removesuffix("곳")) if rest else 0)
    return " / ".join(" ".join(one["lines"]) for one in facts), count


@contextmanager
def _hr_source(
    client: TestClient, admin: Signed, db: Session
) -> Iterator[tuple[str, DataSource, Callable[[], None]]]:
    """「인사 평가」 타입과 그 타입을 채우는 활성 REST 소스, 그리고 그 타입을 회원이 속하지
    않은 부서만 보게 하는 타입 규칙(열람 제한)을 다는 함수. 끝나면 규칙과 (남았으면) 소스를
    지운다."""
    from tests.api.test_view_scope import _elsewhere

    slug = _make_type(client, admin, label="인사 평가", key_policy="optional")
    tag = slug[-6:]
    source = DataSource(
        slug=f"hr_{tag}",
        name=f"인사평가 연동 {tag}",
        kind="rest",
        entity_set="E",
        type_id=db.scalar(select(ObjectType.id).where(ObjectType.slug == slug)),
        mapping={},
    )
    db.add(source)
    db.commit()
    source_id = source.id
    rules: list[str] = []

    def hide() -> None:
        made = client.post(
            "/api/ontology/view-restrictions",
            json={
                "type_slug": slug,
                "kind": "type",
                "workspaces": [_elsewhere(client, admin)],
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        rules.append(made.json()["id"])

    try:
        yield slug, source, hide
    finally:
        for rule_id in rules:
            gone = client.delete(
                f"/api/ontology/view-restrictions/{rule_id}", headers=admin.headers
            )
            assert gone.status_code == 204, gone.text
        left = db.get(DataSource, source_id)
        if left is not None:
            db.delete(left)
            db.commit()


def _stale(client: TestClient, who: Signed) -> list[str]:
    live = client.get(f"{PATH}/live", headers=who.headers)
    assert live.status_code == 200, live.text
    return list(live.json()["stale"])


def test_들어오는_곳은_그_사람에게_가려진_타입을_채우는_소스를_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """열람 제한(ADR 0112)의 타입 규칙에 걸린 사람에게는 「담긴 것」 처럼 「들어오는 곳」 도 그
    타입을 채우는 소스를 뺀다. 안 빼면 MCP 안내문에 「인사평가 연동(REST) → 인사 평가」 가
    실려, 「담긴 것」 에서 뺀 타입의 이름과 원천이 드러났다. 시스템 관리자는 그대로 다 본다."""
    with _hr_source(client, admin, db) as (_, source, hide):
        _, before = _incoming(client, member)
        _, everyone = _incoming(client, admin)
        hide()

        shown, after = _incoming(client, member)
        assert after == before - 1, shown
        assert source.name not in shown, shown
        _, still = _incoming(client, admin)
        assert still == everyone


def test_소개를_쓴_뒤_생긴_가려진_타입과_소스는_낡음에_이름_없이_수만_싣는다(
    client: TestClient, admin: Signed, member: Signed, db: Session, fresh: None
) -> None:
    """낡음(사람이 쓴 뒤 달라진 것)은 설치 전체로 세지만, 타입 규칙에 걸린 사람에게는 가려진
    타입과 그 소스의 이름을 싣지 않고 수만 싣는다. 안 그러면 「담긴 것」 · 「들어오는 곳」 에서
    뺀 이름이 MCP 안내문의 「⚠ 사람이 쓴 소개는 그 뒤 달라진 것을 반영하지 않았다 — 생김:
    데이터 소스 「인사평가 연동」 · 생김: 타입 「인사 평가」」 로 실렸다."""
    saved = client.put(PATH, json={"summary": "해석 기록"}, headers=admin.headers)
    assert saved.status_code == 200, saved.text
    with _hr_source(client, admin, db) as (_, source, hide):
        named = [f"생김: 데이터 소스 「{source.name}」", "생김: 타입 「인사 평가」"]
        assert _stale(client, member) == named  # 규칙이 없으면 누구나 그대로 본다
        hide()
        assert _stale(client, member) == ["생김: 볼 수 없는 것 2개"]  # 낡았다는 것은 남는다
        assert _stale(client, admin) == named


def test_소개를_쓴_뒤_없어진_가려진_타입과_소스도_낡음에_이름을_싣지_않는다(
    client: TestClient, admin: Signed, member: Signed, db: Session, fresh: None
) -> None:
    """「없어짐」 도 같다 — 쓴 때의 표시는 지금의 「담긴 것」 과 견줄 수 없으므로 slug 로 찾아,
    가려진 타입 · 그 소스의 것(정본이 바뀜 · 비활성으로 돌림)과 이제 없어 무엇이었는지 알 수
    없는 것(삭제한 소스)은 이름 없이 센다. 볼 수 있는 타입을 비활성으로 돌린 것은 그대로
    이름을 싣는다."""
    seen_slug = _make_type(client, admin, label="보이는 기록", key_policy="optional")

    def write() -> None:
        saved = client.put(PATH, json={"summary": "해석 기록"}, headers=admin.headers)
        assert saved.status_code == 200, saved.text
        assert _stale(client, member) == [] == _stale(client, admin)

    with _hr_source(client, admin, db) as (slug, source, hide):
        hide()
        kinds = {
            one.slug: one
            for one in db.scalars(
                select(ObjectType).where(ObjectType.slug.in_([slug, seen_slug]))
            )
        }
        hr = kinds[slug]
        name = source.name
        try:
            hr.managed_by = "HR시스템"
            db.commit()
            write()
            hr.managed_by = "새 HR시스템"
            db.commit()
            assert _stale(client, member) == [
                "생김: 볼 수 없는 것 1개",
                "없어짐: 볼 수 없는 것 1개",
            ]
            assert _stale(client, admin) == [
                "생김: 「인사 평가」 의 정본이 새 HR시스템",
                "없어짐: 「인사 평가」 의 정본이 HR시스템",
            ]
            hr.managed_by = ""
            db.commit()
            write()

            source.is_active = False
            db.commit()
            assert _stale(client, member) == ["없어짐: 볼 수 없는 것 1개"]
            assert _stale(client, admin) == [f"없어짐: 데이터 소스 「{name}」"]

            db.delete(source)
            db.commit()
            assert _stale(client, member) == ["없어짐: 볼 수 없는 것 1개"]
            assert _stale(client, admin) == [f"없어짐: 데이터 소스 「{name}」"]

            for one in kinds.values():
                one.is_active = False
            db.commit()
            assert _stale(client, member) == [
                "없어짐: 타입 「보이는 기록」",
                "없어짐: 볼 수 없는 것 2개",
            ]
            assert sorted(_stale(client, admin)) == sorted(
                [
                    f"없어짐: 데이터 소스 「{name}」",
                    "없어짐: 타입 「인사 평가」",
                    "없어짐: 타입 「보이는 기록」",
                ]
            )
        finally:
            for one in kinds.values():
                one.is_active, one.managed_by = True, ""
            db.commit()


def test_사람이_쓴_뒤_타입이_생기면_낡았다고_알리고_다시_쓰면_비운다(
    client: TestClient, admin: Signed, member: Signed, fresh: None
) -> None:
    assert maintenance_counts(client, admin).get("platform_profile") == 1  # 비어 있음
    assert "platform_profile" not in maintenance_counts(client, member)  # 관리자에게만
    client.put(PATH, json={"summary": "해석 기록"}, headers=admin.headers)
    assert client.get(f"{PATH}/live", headers=admin.headers).json()["stale"] == []
    assert "platform_profile" not in maintenance_counts(client, admin)

    _make_type(client, admin, label="새 기록", key_policy="optional")
    stale = client.get(f"{PATH}/live", headers=admin.headers).json()["stale"]
    assert stale == ["생김: 타입 「새 기록」"]
    item = next(
        one
        for one in client.get("/api/server/maintenance", headers=admin.headers).json()
        if one["key"] == "platform_profile"
    )
    # 서버 화면이 탭으로 나뉜 뒤에도 자기소개 칸까지 곧바로 데려간다(ADR 0125).
    assert "새 기록" in item["label"]
    assert item["link"] == "/admin/server?tab=ai#platform-profile"

    # 글을 안 바꾸고 저장만 해도 「지금 것을 보고 썼다」 — 낡음이 비워진다.
    client.put(PATH, json={"summary": "해석 기록"}, headers=admin.headers)
    assert client.get(f"{PATH}/live", headers=admin.headers).json()["stale"] == []


def test_확장은_하는_일과_함께_싣고_켜고_끄면_낡았다고_알린다(
    client: TestClient, admin: Signed, db: Session, fresh: None
) -> None:
    """확장을 켜면 이 플랫폼에서 할 수 있는 일이 달라진다 — 사람이 쓴 소개도 다시 봐야 한다."""
    from app.modules.server.models import ExtensionState

    def toggle(on: bool) -> None:
        got = client.patch(
            "/api/server/extensions/sample", json={"enabled": on}, headers=admin.headers
        )
        assert got.status_code == 200, got.text

    db.query(ExtensionState).delete()
    db.commit()
    try:
        toggle(False)
        client.put(PATH, json={"summary": "해석 기록"}, headers=admin.headers)
        toggle(True)
        live = client.get(f"{PATH}/live", headers=admin.headers).json()
        assert live["stale"] == ["생김: 확장 「sample」"]
        shown = next(one for one in live["facts"] if one["key"] == "extensions")["lines"][0]
        assert "sample(본보기 확장" in shown
        toggle(False)  # 쓸 때와 같아지면 낡음도 사라진다
        assert client.get(f"{PATH}/live", headers=admin.headers).json()["stale"] == []
    finally:
        db.query(ExtensionState).delete()
        db.commit()


def test_들어오는_곳은_앞_몇_곳만_늘어놓고_낡음은_전부로_가린다(
    client: TestClient, admin: Signed, db: Session, fresh: None
) -> None:
    """이 줄은 접속마다 모든 에이전트의 안내문에 선다(ADR 0118) — 소스가 수십이면 질문마다
    그만큼 자란다. 늘어놓기는 앞 12곳, 「생김 · 없어짐」 은 늘어놓지 않은 소스까지 본다."""
    from app.modules.datasources.models import DataSource
    from app.modules.ontology.models import ObjectType
    from app.shared.extensions import PROFILE_SHOWN

    slug = _make_type(client, admin, label="입고", key_policy="optional")
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
    tag = slug[-6:]
    made = [
        DataSource(
            slug=f"many_{tag}_{i:02d}",
            name=f"입고-{tag}-{i:02d}",
            entity_set="E",
            type_id=type_id,
            mapping={},
        )
        for i in range(PROFILE_SHOWN + 3)
    ]
    db.add_all(made)
    db.commit()
    try:
        active = db.scalar(
            select(func.count()).select_from(DataSource).where(DataSource.is_active.is_(True))
        )
        line = next(
            one
            for one in client.get(f"{PATH}/live", headers=admin.headers).json()["facts"]
            if one["key"] == "datasources"
        )["lines"][0]
        assert line.count(" → ") == PROFILE_SHOWN, line
        assert line.endswith(f" · 그 밖에 {int(active or 0) - PROFILE_SHOWN}곳"), line

        client.put(PATH, json={"summary": "입고 기록"}, headers=admin.headers)
        last = made[-1]
        last.is_active = False
        db.commit()
        stale = client.get(f"{PATH}/live", headers=admin.headers).json()["stale"]
        assert stale == [f"없어짐: 데이터 소스 「{last.name}」"], stale
    finally:
        for one in made:
            db.delete(one)
        db.commit()


@pytest.fixture
def restricted(client: TestClient, admin: Signed) -> Iterator[Callable[[str, list[str]], str]]:
    """열람 제한 값 규칙(보안등급 = 대외비 → 먼 부서만 본다)이 걸린 타입을 만든다 — 객체는 전역
    (소유 부서 예외 없음)이고 보안등급은 `levels` 차례로. 규칙은 설치 전체에 걸리므로 끝나면
    지운다."""
    far = _elsewhere(client, admin)
    rules: list[str] = []

    def make(label: str, levels: list[str]) -> str:
        slug = _make_type(client, admin, label=label)
        _make_property(
            client,
            admin,
            slug,
            key="level",
            label="보안등급",
            data_type="enum",
            enum_options=["공개", "대외비"],
        )
        for i, level in enumerate(levels):
            _make_object(
                client,
                admin,
                slug,
                label=f"{label}-{i}",
                workspace_slug=None,
                properties={"level": level},
            )
        rule = client.post(
            "/api/ontology/view-restrictions",
            json={
                "type_slug": slug,
                "kind": "row",
                "key": "level",
                "values": ["대외비"],
                "workspaces": [far],
            },
            headers=admin.headers,
        )
        assert rule.status_code == 201, rule.text
        rules.append(rule.json()["id"])
        return slug

    yield make
    for one in rules:
        client.delete(f"/api/ontology/view-restrictions/{one}", headers=admin.headers)


def _types_lines(client: TestClient, who: Signed) -> tuple[list[str], float]:
    """「담긴 것」 의 줄과 걸린 시간(초)."""
    started = time.monotonic()
    got = client.get(f"{PATH}/live", headers=who.headers)
    took = time.monotonic() - started
    assert got.status_code == 200, got.text
    lines = next(one for one in got.json()["facts"] if one["key"] == "types")["lines"]
    return list(lines), took


def _slowed(real: Any, sleep_sql: str) -> Any:
    """수백만 건을 세는 대신 — 보이는 수를 세는 질의가 `sleep_sql` 만큼 걸리게 한다."""

    def clause(user: Any, column: Any) -> Any:
        return and_(real(user, column), text(sleep_sql))

    return clause


def test_값_규칙에_걸린_사람은_보이는_것만_세고_시간_안에_못_세면_셀_수_없음이다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    restricted: Callable[[str, list[str]], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """열람 제한 값 규칙에 걸린 사람의 「담긴 것」 은 그 자리에서 센 보이는 수다(ADR 0112 §4 —
    계수표는 가려진 것까지 센다). 그 셈에 상한이 없어, 수백만 건 타입이면 MCP 가 접속 때
    기다리는 2초를 넘겨 안내문에서 자기소개가 통째로 빠지고 끊긴 셈은 백엔드에서 끝까지 돌았다
    (2026-12-19 점검 L2). 이제 상한을 넘은 타입만 「셀 수 없음」 이고 나머지는 그대로다."""
    from app.database import SessionLocal
    from app.modules.accounts.models import User
    from app.modules.ontology import profile
    from app.shared.permissions import visible_owner_clause as real

    tag = uuid.uuid4().hex[:6]
    report = f"불량보고{tag}"
    restricted(report, ["공개", "공개", "대외비"])
    plain = _make_type(client, admin, label=f"시험기록{tag}")
    _make_object(client, admin, plain, label=f"시험{tag}", workspace_slug=None)
    # 시험 DB 에 쌓인 남의 타입에 밀려 「그 밖에 N종」 으로 들어가지 않게.
    monkeypatch.setattr(profile, "SHOWN", 100_000)

    lines, _ = _types_lines(client, member)
    joined = "\n".join(lines)
    assert f"{report} 2" in joined, "계수표의 3건이 아니라 그 사람에게 보이는 2건"
    assert f"시험기록{tag} 1" in joined and "셀 수 없음" not in joined

    monkeypatch.setattr(
        profile, "visible_owner_clause", _slowed(real, "(SELECT true FROM pg_sleep(3))")
    )
    monkeypatch.setattr(profile, "COUNT_SECONDS", 0.3, raising=False)
    lines, took = _types_lines(client, member)
    joined = "\n".join(lines)
    assert took < 2.0, (
        f"MCP 가 기다리는 2초 안에 답한다(전에는 셈이 끝날 때까지): {took:.2f}초"
    )
    assert f"{report}(셀 수 없음)" in joined, joined
    assert f"시험기록{tag} 1" in joined, "못 센 타입만 빠지고 나머지는 그대로"
    assert any(
        line.startswith("셀 수 없음 — ") and report in line and "0건이 아니다" in line
        for line in lines
    ), lines
    # 규칙이 안 걸리는 사람은 계수표를 그대로 — 세지 않는다.
    assert f"{report} 3" in "\n".join(_types_lines(client, admin)[0])

    # 상한은 그 셈에만 — 끊겨도 다 세어도 요청의 원래 상한으로 돌아온다.
    with SessionLocal() as own:
        user = own.scalar(select(User).where(User.email == member.email))
        assert user is not None
        own.execute(text("SELECT set_config('statement_timeout', '45s', true)"))
        cut = "\n".join(profile.facts(own, user)[0].lines)
        assert f"{report}(셀 수 없음)" in cut
        assert own.scalar(text("SHOW statement_timeout")) == "45s"
        monkeypatch.setattr(profile, "visible_owner_clause", real)
        counted = "\n".join(profile.facts(own, user)[0].lines)
        assert f"{report} 2" in counted
        assert own.scalar(text("SHOW statement_timeout")) == "45s"


def test_값_규칙_셈은_작은_타입부터_모두_합쳐_상한_안에서(
    client: TestClient,
    member: Signed,
    db: Session,
    restricted: Callable[[str, list[str]], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """상한은 한 번 읽는 데 모두 합쳐서다 — 타입마다 따로면 값 규칙 타입이 여럿일 때 그만큼
    늘어 다시 MCP 의 기다림을 넘는다. 계수표의 수가 작은 타입부터 세어, 큰 타입 하나가 시간을
    다 써도 작은 타입은 수가 선다."""
    from app.modules.ontology import profile
    from app.modules.ontology.models import ObjectType
    from app.shared.permissions import visible_owner_clause

    tag = uuid.uuid4().hex[:6]
    big = restricted(f"큰보고{tag}", ["공개", "공개", "대외비"])
    restricted(f"작은보고{tag}", ["공개"])
    big_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == big))
    assert big_id is not None
    monkeypatch.setattr(profile, "SHOWN", 100_000)
    # 큰 타입의 셈만 3초 — 그 타입의 줄을 지날 때만 잠든다.
    monkeypatch.setattr(
        profile,
        "visible_owner_clause",
        _slowed(
            visible_owner_clause,
            f"CASE WHEN objects.type_id = '{big_id}'::uuid "
            "THEN (SELECT true FROM pg_sleep(3)) ELSE true END",
        ),
    )
    monkeypatch.setattr(profile, "COUNT_SECONDS", 0.5, raising=False)

    lines, took = _types_lines(client, member)
    joined = "\n".join(lines)
    assert took < 2.0, took
    assert f"작은보고{tag} 1" in joined, joined
    assert f"큰보고{tag}(셀 수 없음)" in joined, joined
