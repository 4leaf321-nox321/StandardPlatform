"""지표가 그 사람에게 가려졌나(열람 제한, ADR 0112).

지표 칸은 시스템이 전부를 모아 센 것이라(`compute` — 「가시성은 안 건다」) 가려진 줄만 빼고
보여 줄 수 없다. 그래서 원천 타입이 그 사람에게 타입 · 값 규칙으로 가려졌거나, 정의가 그
사람에게 가려진 칸을 쓰면 그 지표 전체를 그 사람에게 없는 것으로 한다(목록 · 값 · 눈여겨볼 것 ·
알림 · 안내).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.modules.accounts.models import User
from app.modules.metrics.models import MetricDef
from app.shared import viewlimits


def spec_keys(spec: Any) -> set[str]:
    """지표 정의가 쓰는 칸 이름들 — 정의를 훑어 글자를 모은다(`properties.k` 는 `k` 도). 모양을
    하나하나 알지 않고 넉넉히 잡는다 — 가려진 칸을 못 보고 지나치는 것보다 지표 하나를 더
    가리는 편이 낫다."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, str):
            found.add(value)
            for piece in value.replace(":", ".").split("."):
                if piece:
                    found.add(piece)
        elif isinstance(value, dict):
            for one in value.values():
                walk(one)
        elif isinstance(value, list):
            for one in value:
                walk(one)

    walk(spec)
    return found


def blocked(limits: viewlimits.ViewLimits, metric: MetricDef) -> bool:
    """이 사람에게 가려진 지표인가(ADR 0112) — 원천 타입이 타입 · 값 규칙에 걸리거나, 정의가 그
    사람에게 가려진 칸을 쓰면. 지표 칸은 전부를 모아 셌으므로 가려진 줄만 빼고 보여 줄 수
    없다."""
    if limits.none:
        return False
    source = metric.source_type_id
    if limits.hides_type(source) or any(one.type_id == source for one in limits.rows):
        return True
    masked = limits.masked_keys(source)
    return bool(masked and masked & spec_keys(metric.spec or {}))


def open_to(user: User, metrics: Iterable[MetricDef]) -> list[MetricDef]:
    """그 사람에게 가려지지 않은 지표만."""
    limits = viewlimits.limits_of(user)
    return [one for one in metrics if not blocked(limits, one)]
