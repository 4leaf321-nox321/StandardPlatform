"""운영 기동의 비밀 검사 — **누구나 아는** 비밀(기본값 · 예시의 자리표)이면 뜨지 않고, 짧은
값은 뜨되 경고한다.

기본값만 보던 때는 `deploy/.env.production.example` 의 자리표
(`REPLACE_WITH_RANDOM_48_CHAR_SECRET` — 저장소가 공개라 누구나 안다)로도 운영이 떴다. 그
값으로는 누구나 access 토큰을 위조한다. 게이트웨이 위임 비밀(`HEAX_SSO_SECRET`)은 아무 사람
명의의 토큰을 받는 열쇠라 같은 규칙이다 — 비우면 위임이 꺼질 뿐이라 비운 것은 막지 않는다
(2026-12-05 점검).

짧은 값은 v0.4.112 에서 막았다가 경고로 되돌렸다(2026-12-06) — 위임 비밀은 포털과 함께 쓰는
값이라 이 설치 혼자 못 바꾸고, 막으면 그 설치는 갱신이 멈춘다.
"""

from __future__ import annotations

import logging

import pytest

from app.config import Settings, get_settings
from app.main import _guard_production_secrets

GOOD = "x" * 64


def _settings(**changes: str) -> Settings:
    return get_settings().model_copy(
        update={"app_env": "production", "jwt_secret": GOOD, "heax_sso_secret": "", **changes}
    )


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (Settings.model_fields["jwt_secret"].default, "기본값"),
        ("REPLACE_WITH_RANDOM_48_CHAR_SECRET", "자리표"),
    ],
)
def test_운영은_누구나_아는_JWT_비밀로_뜨지_않는다(value: str, said: str) -> None:
    with pytest.raises(RuntimeError, match=said) as refused:
        _guard_production_secrets(_settings(jwt_secret=value))
    assert "JWT_SECRET" in str(refused.value)


def test_운영은_적었는데_자리표인_위임_비밀로_뜨지_않는다() -> None:
    with pytest.raises(RuntimeError, match="HEAX_SSO_SECRET"):
        _guard_production_secrets(_settings(heax_sso_secret="REPLACE_ME_SSO"))


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"jwt_secret": "secret"}, "JWT_SECRET 이 6자로 짧습니다"),
        ({"jwt_secret": "y" * 31}, "JWT_SECRET 이 31자로 짧습니다"),
        ({"heax_sso_secret": "short-gateway-secret"}, "HEAX_SSO_SECRET 이 20자로 짧습니다"),
    ],
)
def test_짧은_비밀은_뜨되_경고한다(
    changes: dict[str, str], said: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.main"):
        _guard_production_secrets(_settings(**changes))
    assert any(said in record.getMessage() for record in caplog.records)


def test_좋은_비밀과_비운_위임은_조용히_뜨고_개발은_무엇이든_뜬다(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.main"):
        _guard_production_secrets(_settings())
        _guard_production_secrets(_settings(heax_sso_secret="z" * 64))
    assert not caplog.records
    default = Settings.model_fields["jwt_secret"].default
    weak = _settings(jwt_secret=default, heax_sso_secret="short")
    _guard_production_secrets(weak.model_copy(update={"app_env": "development"}))
