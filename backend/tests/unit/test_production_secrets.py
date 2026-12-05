"""운영 기동의 비밀 검사 — 기본값 · 예시의 자리표 · 짧은 값이면 **뜨지 않는다.**

기본값만 보던 때는 `deploy/.env.production.example` 의 자리표
(`REPLACE_WITH_RANDOM_48_CHAR_SECRET` — 저장소가 공개라 누구나 안다)나 `secret` 같은 짧은
값으로도 운영이 떴다. 그 값으로는 누구나 access 토큰을 위조한다. 게이트웨이 위임
비밀(`HEAX_SSO_SECRET`)은 아무 사람 명의의 토큰을 받는 열쇠라 같은 규칙이다 — 비우면 위임이
꺼질 뿐이라 비운 것은 막지 않는다(2026-12-05 점검).
"""

from __future__ import annotations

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
        ("secret", "6자로 짧습니다"),
        ("y" * 31, "31자로 짧습니다"),
    ],
)
def test_운영은_못_쓰는_JWT_비밀로_뜨지_않는다(value: str, said: str) -> None:
    with pytest.raises(RuntimeError, match=said) as refused:
        _guard_production_secrets(_settings(jwt_secret=value))
    assert "JWT_SECRET" in str(refused.value)


@pytest.mark.parametrize("value", ["REPLACE_ME_SSO", "short-gateway-secret"])
def test_운영은_적었는데_못_쓰는_위임_비밀로_뜨지_않는다(value: str) -> None:
    with pytest.raises(RuntimeError, match="HEAX_SSO_SECRET"):
        _guard_production_secrets(_settings(heax_sso_secret=value))


def test_좋은_비밀과_비운_위임은_뜨고_개발은_무엇이든_뜬다() -> None:
    _guard_production_secrets(_settings())
    _guard_production_secrets(_settings(heax_sso_secret="z" * 64))
    weak = _settings(jwt_secret="secret", heax_sso_secret="short")
    _guard_production_secrets(weak.model_copy(update={"app_env": "development"}))
