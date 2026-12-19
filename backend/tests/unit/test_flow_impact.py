"""상태 흐름 미리 보기의 옛 이름 — 감사 기록의 값을 **그 기록보다 뒤의** 값 이름 변경을
따라 지금 이름으로 대어 본다(2026-12-19 점검 H7). 옛 이름을 그대로 대면 빈 값처럼
판정되어 흐름 안이던 수정이 흐름 밖으로 세어졌다. 마지막 종류 변경 · 코드표 승격 앞의
기록은 종류가 바뀌기 전의 값이라 세지 않고, 뺀 수를 말한다."""

from __future__ import annotations

import pytest

from app.modules.flows import services as flow_services
from app.modules.flows.services import _definition_notes, _Renames


def test_기록보다_뒤의_이름_변경만_탄다() -> None:
    names = _Renames([(10, "개발중", "개발")])
    # 기록은 최근 것부터 온다(seq 내림차순). 이름 변경 뒤에 옛 이름이 든 값은 옛 값 그대로다.
    assert names.now(20, "개발중") == "개발중"
    assert names.now(5, "개발중") == "개발"
    assert names.now(5, "시험") == "시험"
    assert names.now(5, None) is None


def test_이어진_이름_변경과_다시_쓰인_이름() -> None:
    # A → B → C 로 이어지고, 비게 된 A 라는 이름을 D 가 받았다.
    names = _Renames([(10, "A", "B"), (20, "B", "C"), (30, "D", "A")])
    assert names.now(35, "A") == "A"
    assert names.now(25, "D") == "A"
    assert names.now(15, "B") == "C"
    assert names.now(5, "A") == "C", "그때의 A 는 지금 C 다 — 지금의 A(옛 D)가 아니다"
    assert names.now(5, "D") == "A"


def test_세지_않은_정의_변경을_말한다() -> None:
    assert _definition_notes([], [], 0) == []
    renamed = _definition_notes([(10, "개발중", "개발")], [], 0)
    assert len(renamed) == 1 and "「개발중 → 개발」" in renamed[0]
    many = _definition_notes(
        [(n, f"옛{n}", f"새{n}") for n in range(5)], ["ontology.property.retype"], 0
    )
    assert "외 2번" in many[0]
    assert many[1] == "종류 변경으로 바뀐 값은 상태 변경이 아니라 세지 않았습니다."


def test_종류_변경_앞에서_뺀_기록의_수를_말한다(monkeypatch: pytest.MonkeyPatch) -> None:
    """마지막 종류 변경 · 코드표 승격 앞의 기록은 종류가 바뀌기 전의 값이라 세지 않는다 — 다
    걸러낸 것처럼 읽히지 않게 뺀 수를 말한다(H7 검토)."""
    monkeypatch.setattr(flow_services, "IMPACT_ROWS", 3)
    one = _definition_notes([], ["ontology.property.retype"], 2)
    assert one == [
        "종류 변경으로 바뀐 값은 상태 변경이 아니라 세지 않았고, 그 앞의 기록은 종류가 바뀌기 "
        "전의 값이라 세지 않았습니다(2건)."
    ]
    # 승격했다가 종류 변경으로 선택에 되돌렸다 — 뺀 것은 마지막 것의 앞이다.
    both = _definition_notes([], ["ontology.property.promote", "ontology.property.retype"], 1)
    assert both[0].startswith("종류 변경 · 코드표 승격으로")
    assert "마지막 종류 변경 앞의 기록" in both[0] and both[0].endswith("(1건).")
    # 세는 것도 상한(+1)까지 — 넘으면 넘었다고만 말한다.
    capped = _definition_notes([], ["ontology.property.retype"], 4)
    assert capped[0].endswith("(3건 넘게).")
