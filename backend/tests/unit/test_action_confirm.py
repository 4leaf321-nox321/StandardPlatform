"""행동의 실행 표시(ADR 0121 2단계) — 토큰(AI · 스크립트)은 미리 본 그 내용으로만 실행한다.

표시는 그 사람 · 그 행동 · 그 객체 · 입력 · 객체의 바뀐 때를 서명하고 24시간 산다. DB 를
모른다.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.actions import services
from app.shared.errors import AppError, code

NOW = 1_800_000_000.0


def _parts() -> tuple[Any, Any, Any]:
    user = SimpleNamespace(id=uuid.uuid4())
    action = SimpleNamespace(id=uuid.uuid4())
    row = SimpleNamespace(id=uuid.uuid4(), updated_at=datetime(2026, 12, 18, 9, 0, tzinfo=UTC))
    return user, action, row


def _refused(number: int, *args: Any, **kw: Any) -> None:
    with pytest.raises(AppError) as caught:
        services.check_confirm(*args, **kw)
    assert caught.value.code == code("ACTIONS", number)


def test_미리_본_그대로면_지나간다() -> None:
    user, action, row = _parts()
    inputs = {"successor": str(uuid.uuid4()), "why": "후속"}
    token = services.confirm_for(user, action, row, inputs, now=NOW)
    services.check_confirm(user, action, row, dict(inputs), token, now=NOW + 60)


def test_24시간이_지나면_다시_미리_본다() -> None:
    user, action, row = _parts()
    token = services.confirm_for(user, action, row, {}, now=NOW)
    services.check_confirm(
        user, action, row, {}, token, now=NOW + services.CONFIRM_SECONDS - 1
    )
    _refused(9, user, action, row, {}, token, now=NOW + services.CONFIRM_SECONDS + 1)


def test_사람_행동_객체_입력_바뀐_때_중_하나라도_다르면_거절한다() -> None:
    user, action, row = _parts()
    inputs = {"why": "후속"}
    token = services.confirm_for(user, action, row, inputs, now=NOW)
    other_user, other_action, other_row = _parts()
    _refused(10, other_user, action, row, inputs, token, now=NOW)
    _refused(10, user, other_action, row, inputs, token, now=NOW)
    _refused(10, user, action, other_row, inputs, token, now=NOW)
    _refused(10, user, action, row, {"why": "다른 사유"}, token, now=NOW)
    later = SimpleNamespace(id=row.id, updated_at=datetime(2026, 12, 18, 9, 1, tzinfo=UTC))
    _refused(10, user, action, later, inputs, token, now=NOW)
    # 표시의 끝을 늘려 붙여도 서명이 맞지 않는다.
    expires, _, signature = token.partition(".")
    _refused(10, user, action, row, inputs, f"{int(expires) + 999}.{signature}", now=NOW)


def test_모양이_아니면_모양을_말한다() -> None:
    user, action, row = _parts()
    for token in ("", "abc", "123", "x.y"):
        _refused(8, user, action, row, {}, token, now=NOW)
