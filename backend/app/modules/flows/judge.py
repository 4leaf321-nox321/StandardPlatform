"""상태 흐름의 판정 — **값 둘을 보고 흐름 안인지 밖인지만 말한다**(DB 를 모른다).

사람 · AI 의 수정 길(막을 수 있다)과 원천에서 오는 적재(적기만 한다)가 같은 판정을
쓴다. 두 벌이면 「화면에서는 막혔는데 기록에는 흐름 안」 같은 어긋남이 생기고, 그때
어느 쪽이 맞는지 아무도 모른다.

## 넷

- 걸음에 없음(`not_in_flow`) — 개발 → 단종.
- 처음 값이 아님(`not_initial`) — 만들 때 · 빈 값에서 처음 정할 때 처음 값이 아닌 값.
- 비움(`cleared`) — 값이 있다가 빈 값으로.
- 행동으로만(`action_only`) — 걸음은 있는데 그 걸음은 정한 행동으로만 간다(2단계).

**지금 값이 선택할 값에 없는 옛 값이면 빈 값처럼 본다** — 처음 값으로만 갈 수 있다.
옛 값에서 못 나가게 하면 옛 자료를 정리하는 수정이 막히고, 그 객체는 영영 옛 값에
남는다.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Step:
    source: str
    target: str
    action: str | None = None
    """있으면 이 걸음은 그 행동(키)의 효과로만 간다."""


@dataclass(frozen=True)
class Flow:
    """흐름 하나 — 판정에 필요한 것만(속성의 키 · 이름 · 선택할 값을 함께 읽어 둔다)."""

    id: uuid.UUID
    type_id: uuid.UUID
    property_id: uuid.UUID
    key: str
    label: str
    mode: str
    options: tuple[str, ...]
    steps: tuple[Step, ...]
    initial: tuple[str, ...]

    def step(self, source: str, target: str) -> Step | None:
        for one in self.steps:
            if one.source == source and one.target == target:
                return one
        return None

    def known(self, value: Any) -> str | None:
        """선택할 값이면 그 값, 아니면(빈 값 · 옛 값) None."""
        return value if isinstance(value, str) and value in self.options else None

    def nexts(self, current: Any) -> list[Step]:
        """지금 값에서 갈 수 있는 걸음 — 지금 값이 빈 값 · 옛 값이면 처음 값으로 가는 걸음."""
        here = self.known(current)
        if here is None:
            targets = self.initial or self.options
            return [Step(source="", target=one) for one in targets]
        return [one for one in self.steps if one.source == here and one.target in self.options]


@dataclass(frozen=True)
class Verdict:
    flow: Flow
    before: str | None
    after: str | None
    kind: str | None
    """흐름 밖이면 그 종류, 흐름 안이면 None."""
    step: Step | None = None

    @property
    def on_flow(self) -> bool:
        return self.kind is None


def _text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, str) else str(value)


def judge(
    flow: Flow,
    before: Any,
    after: Any,
    *,
    creating: bool = False,
    action: str | None = None,
) -> Verdict | None:
    """값이 그대로면 None. `action` 은 행동의 효과로 바꿀 때 그 행동의 키."""
    old, new = _text(before), _text(after)
    if not creating and old == new:
        return None
    if creating and new is None:
        return None
    here = None if creating else flow.known(old)
    if new is None:
        # 값이 있다가 비워졌다. 옛 값(선택할 값에 없는 값)을 비우는 것은 정리라 흐름 안이다.
        return Verdict(flow, old, None, "cleared" if here is not None else None)
    if here is None:
        ok = not flow.initial or new in flow.initial
        return Verdict(flow, old, new, None if ok else "not_initial")
    found = flow.step(here, new)
    if found is None:
        return Verdict(flow, old, new, "not_in_flow")
    if found.action and found.action != action:
        return Verdict(flow, old, new, "action_only", found)
    return Verdict(flow, old, new, None, found)


def changes(
    flows: list[Flow],
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    *,
    creating: bool = False,
    action: str | None = None,
) -> list[Verdict]:
    """객체 하나의 속성 앞뒤에서 흐름이 있는 속성의 판정들 — 바뀐 것만."""
    out: list[Verdict] = []
    for flow in flows:
        found = judge(
            flow,
            None if before is None else before.get(flow.key),
            after.get(flow.key),
            creating=creating,
            action=action,
        )
        if found is not None:
            out.append(found)
    return out


def message(verdict: Verdict, *, actions: Mapping[str, str] | None = None) -> str:
    """사람의 말 — 무엇이 왜 안 되는지와 갈 수 있는 값. `actions` 는 행동 키 → 이름.

    조사는 값 뒤에 붙이지 않는다(「…」 은(는)) — 값마다 받침이 달라 「변경은」 처럼
    정해진 말 뒤에 붙인다."""
    flow = verdict.flow
    names = actions or {}
    label = f"「{flow.label}」"
    if verdict.kind == "cleared":
        return f"{label} — 상태 흐름이 있는 속성이라 비울 수 없습니다."
    if verdict.kind == "not_initial":
        firsts = " · ".join(flow.initial)
        return (
            f"{label} — 처음 값은 {firsts} 중 하나입니다(「{verdict.after}」 에서 시작하는 "
            "변경은 상태 흐름에 없습니다)."
        )
    if verdict.kind == "action_only" and verdict.step is not None:
        key = verdict.step.action or ""
        return (
            f"{label} — 「{verdict.before} → {verdict.after}」 변경은 행동 "
            f"「{names.get(key, key)}」 로만 합니다."
        )
    if verdict.kind == "not_in_flow":
        return (
            f"{label} — 「{verdict.before} → {verdict.after}」 변경은 상태 흐름에 없습니다. "
            f"갈 수 있는 값: {nexts_text(flow, verdict.before, actions=names)}."
        )
    return ""


def nexts_text(flow: Flow, current: Any, *, actions: Mapping[str, str] | None = None) -> str:
    """지금 값에서 갈 수 있는 값의 말 — 「시험 · 단종(행동 「단종 처리」)」."""
    names = actions or {}
    found = [
        one.target
        if not one.action
        else f"{one.target}(행동 「{names.get(one.action, one.action)}」)"
        for one in flow.nexts(current)
    ]
    return " · ".join(found) if found else "없음(마지막 값)"
