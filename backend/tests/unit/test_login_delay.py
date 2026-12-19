"""로그인 시도 제한의 막는 시간 — **잠그지 않고 몇 초씩만 받지 않는다.**

관리자 복구가 서버 콘솔뿐인 시스템에서 잠금은 자해다. 몇 초씩만 막아도 무차별
시도는 막힘이 풀리는 순간의 몇 번으로 줄고(실제 수는 `login_delay_seconds` 에), 비밀번호를
아는 사람은 한 번 기다리면 된다. (예전에는
그 초만큼 요청을 재워 늦췄다 — 그 스레드가 서비스 전체를 세워 막는 것으로 바꿨다,
2026-12-19 점검 B2. 끝까지 가 보는 시험은 `tests/api/test_auth.py`.)
"""

from __future__ import annotations

from app.config import get_settings
from app.modules.auth.services import login_delay_seconds


def test_문턱_전에는_안_늦춘다() -> None:
    """오타 한두 번에 기다리게 하면 정상 사용자가 먼저 다친다."""
    after = get_settings().login_delay_after
    for failures in range(1, after):
        assert login_delay_seconds(failures) == 0.0


def test_문턱부터_늘어난다() -> None:
    settings = get_settings()
    first = login_delay_seconds(settings.login_delay_after)
    second = login_delay_seconds(settings.login_delay_after + 1)
    assert 0 < first < second


def test_상한을_넘지_않는다() -> None:
    """무한히 늘면 정상 사용자가 복구할 방법이 사라진다 — 그것은 잠금과 같다."""
    settings = get_settings()
    assert login_delay_seconds(10_000) == settings.login_delay_max_seconds
