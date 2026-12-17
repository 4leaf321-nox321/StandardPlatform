"""상태 흐름의 판정(ADR 0121) — 값 둘을 보고 흐름 안인지 밖인지만 말한다(DB 를 모른다)."""

from __future__ import annotations

import uuid

from app.modules.flows.judge import Flow, Step, changes, judge, message, nexts_text


def _flow(*, initial: tuple[str, ...] = ("개발",), mode: str = "warn") -> Flow:
    return Flow(
        id=uuid.uuid4(),
        type_id=uuid.uuid4(),
        property_id=uuid.uuid4(),
        key="stage",
        label="단계",
        mode=mode,
        options=("개발", "시험", "양산", "단종"),
        steps=(
            Step("개발", "시험"),
            Step("시험", "양산"),
            Step("양산", "단종", action="discontinue"),
            Step("시험", "개발"),
        ),
        initial=initial,
    )


def test_같은_값은_판정하지_않는다() -> None:
    flow = _flow()
    assert judge(flow, "시험", "시험") is None
    assert judge(flow, None, "") is None
    assert judge(flow, None, None, creating=True) is None


def test_걸음에_있으면_흐름_안() -> None:
    found = judge(_flow(), "개발", "시험")
    assert found is not None and found.on_flow
    assert found.step == Step("개발", "시험")


def test_걸음에_없으면_흐름_밖() -> None:
    found = judge(_flow(), "개발", "양산")
    assert found is not None and found.kind == "not_in_flow"
    said = message(found)
    assert "「개발 → 양산」 변경은 상태 흐름에 없습니다" in said
    assert "갈 수 있는 값: 시험" in said


def test_처음_값() -> None:
    flow = _flow()
    assert judge(flow, None, "개발", creating=True).on_flow  # type: ignore[union-attr]
    late = judge(flow, None, "양산", creating=True)
    assert late is not None and late.kind == "not_initial"
    # 빈 값에서 처음 정할 때도 같다.
    assert judge(flow, None, "양산").kind == "not_initial"  # type: ignore[union-attr]
    # 처음 값을 안 정하면 아무 값이나 처음 값이다.
    assert judge(_flow(initial=()), None, "양산", creating=True).on_flow  # type: ignore[union-attr]


def test_옛_값은_빈_값처럼_본다() -> None:
    """선택할 값에 없는 옛 값에서 못 나가게 하면 그 객체는 영영 옛 값에 남는다."""
    flow = _flow()
    assert judge(flow, "옛단계", "개발").on_flow  # type: ignore[union-attr]
    assert judge(flow, "옛단계", "양산").kind == "not_initial"  # type: ignore[union-attr]
    # 옛 값을 비우는 것은 정리다.
    assert judge(flow, "옛단계", None).on_flow  # type: ignore[union-attr]
    assert [one.target for one in flow.nexts("옛단계")] == ["개발"]


def test_비우기는_흐름_밖() -> None:
    found = judge(_flow(), "시험", None)
    assert found is not None and found.kind == "cleared"
    assert "비울 수 없습니다" in message(found)


def test_행동으로만_가는_걸음() -> None:
    flow = _flow()
    plain = judge(flow, "양산", "단종")
    assert plain is not None and plain.kind == "action_only"
    assert "행동 「단종 처리」 로만" in message(plain, actions={"discontinue": "단종 처리"})
    by_action = judge(flow, "양산", "단종", action="discontinue")
    assert by_action is not None and by_action.on_flow
    assert nexts_text(flow, "양산", actions={"discontinue": "단종 처리"}) == (
        "단종(행동 「단종 처리」)"
    )
    assert nexts_text(flow, "단종") == "없음(마지막 값)"


def test_객체_하나의_판정은_바뀐_속성만() -> None:
    flow = _flow()
    found = changes([flow], {"stage": "개발", "memo": "a"}, {"stage": "개발", "memo": "b"})
    assert found == []
    moved = changes([flow], {"stage": "개발"}, {"stage": "양산"})
    assert [one.kind for one in moved] == ["not_in_flow"]
