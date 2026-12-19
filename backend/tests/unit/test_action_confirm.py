"""행동의 실행 표시(ADR 0121 2단계) — 토큰(AI · 스크립트)은 미리 본 그 내용으로만 실행한다.

표시는 그 사람 · 그 행동 · 행동의 정의(실행할 사람 · 실행할 수 있을 때 · 입력 · 효과 · 실행 뒤
확인) · 그 객체 · 입력 · 객체의 바뀐 때 · 해제할 선을 서명하고 24시간 산다. DB 를 모른다.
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
    action = SimpleNamespace(
        id=uuid.uuid4(),
        label="단종 처리",
        description="",
        sort=0,
        is_active=True,
        run_by="editors",
        conditions=[{"field": "stage", "op": "eq", "value": "양산"}],
        inputs=[{"key": "why", "label": "사유", "data_type": "text", "required": False}],
        effects=[{"kind": "unlink", "relation": "supplies", "direction": "out"}],
        check_rule_ids=[],
    )
    row = SimpleNamespace(id=uuid.uuid4(), updated_at=datetime(2026, 12, 18, 9, 0, tzinfo=UTC))
    return user, action, row


def _refused(number: int, *args: Any, **kw: Any) -> None:
    with pytest.raises(AppError) as caught:
        services.check_confirm(*args, **kw)
    assert caught.value.code == code("ACTIONS", number)


def test_미리_본_그대로면_지나간다() -> None:
    user, action, row = _parts()
    inputs = {"successor": str(uuid.uuid4()), "why": "후속"}
    token = services.confirm_for(user, action, row, inputs, unlinks=(), now=NOW)
    services.check_confirm(user, action, row, dict(inputs), token, unlinks=(), now=NOW + 60)


def test_24시간이_지나면_다시_미리_본다() -> None:
    user, action, row = _parts()
    token = services.confirm_for(user, action, row, {}, unlinks=(), now=NOW)
    services.check_confirm(
        user, action, row, {}, token, unlinks=(), now=NOW + services.CONFIRM_SECONDS - 1
    )
    _refused(
        9, user, action, row, {}, token, unlinks=(), now=NOW + services.CONFIRM_SECONDS + 1
    )


def test_사람_행동_객체_입력_바뀐_때_중_하나라도_다르면_거절한다() -> None:
    user, action, row = _parts()
    inputs = {"why": "후속"}
    token = services.confirm_for(user, action, row, inputs, unlinks=(), now=NOW)
    other_user, other_action, other_row = _parts()
    _refused(10, other_user, action, row, inputs, token, unlinks=(), now=NOW)
    _refused(10, user, other_action, row, inputs, token, unlinks=(), now=NOW)
    _refused(10, user, action, other_row, inputs, token, unlinks=(), now=NOW)
    _refused(10, user, action, row, {"why": "다른 사유"}, token, unlinks=(), now=NOW)
    later = SimpleNamespace(id=row.id, updated_at=datetime(2026, 12, 18, 9, 1, tzinfo=UTC))
    _refused(10, user, action, later, inputs, token, unlinks=(), now=NOW)
    # 표시의 끝을 늘려 붙여도 서명이 맞지 않는다.
    expires, _, signature = token.partition(".")
    _refused(
        10, user, action, row, inputs, f"{int(expires) + 999}.{signature}", unlinks=(), now=NOW
    )


def test_미리_본_뒤_행동의_정의가_바뀌면_거절하고_이름만_바뀌면_지나간다() -> None:
    """정의(실행할 사람 · 실행할 수 있을 때 · 입력 · 효과 · 실행 뒤 확인)가 바뀌면 옛 표시로는
    실행하지 않는다 — 표시가 행동의 id 만 서명해, 미리 본 뒤 시스템 관리자가 「상태 = 폐기」 를
    더하면 옛 표시가 그것까지 실행했다(2026-12-19 점검). 이름 · 설명 · 차례 · 활성화는 실행이
    하는 일이 아니라 그대로 지나간다."""
    user, action, row = _parts()
    token = services.confirm_for(user, action, row, {}, unlinks=(), now=NOW)
    changed = {
        "effects": [
            *action.effects,
            {"kind": "set", "field": "status", "source": "const", "value": "deprecated"},
        ],
        "conditions": [],
        "inputs": [],
        "check_rule_ids": [str(uuid.uuid4())],
        "run_by": "members",
    }
    for name, value in changed.items():
        other = SimpleNamespace(**{**vars(action), name: value})
        _refused(10, user, other, row, {}, token, unlinks=(), now=NOW)
    renamed: Any = SimpleNamespace(
        **{
            **vars(action),
            "label": "폐기 처리",
            "description": "새 설명",
            "sort": 3,
            "is_active": False,
        }
    )
    services.check_confirm(user, renamed, row, {}, token, unlinks=(), now=NOW)


def test_해제할_선이_미리_본_것과_다르면_거절한다() -> None:
    """입력 없는 관계 해제는 실행하는 그때 그 종류의 선을 모두 모은다 — 관계 추가는 객체의 바뀐
    때를 올리지 않아, 미리 본 뒤 남이 선을 더 이으면 옛 표시가 미리 보기에 없던 선까지
    해제했다(2026-12-19 점검). 표시는 미리 본 해제 대상 선을 차례와 상관없이 서명한다."""
    user, action, row = _parts()
    first, second, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token = services.confirm_for(user, action, row, {}, unlinks=[first, second], now=NOW)
    services.check_confirm(user, action, row, {}, token, unlinks=[second, first], now=NOW)
    _refused(10, user, action, row, {}, token, unlinks=[first, second, third], now=NOW)
    _refused(10, user, action, row, {}, token, unlinks=[first], now=NOW)
    _refused(10, user, action, row, {}, token, unlinks=(), now=NOW)


def test_모양이_아니면_모양을_말한다() -> None:
    user, action, row = _parts()
    for token in ("", "abc", "123", "x.y"):
        _refused(8, user, action, row, {}, token, unlinks=(), now=NOW)
