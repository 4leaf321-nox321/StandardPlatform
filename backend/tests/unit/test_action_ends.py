"""행동이 추가 · 해제한 관계의 상대 — 보는 사람 기준으로 이름을 붙인다(ADR 0121 2단계).

답 · 실행 기록의 상대는 지금 이름이고, 보는 사람이 못 보는 상대는 「(볼 수 없는 객체)」 · 빈
id 다. 실행 기록에 박힌 옛 이름은 쓰지 않는다 — 그때 실행한 사람의 눈으로 적은 것이다. DB 를
모른다(이름 · 못 보는 것은 `ends_of` 가 찾아 준다).
"""

from __future__ import annotations

import uuid

from app.modules.actions import services
from app.modules.objects.system import HIDDEN_LABEL

SEEN = uuid.uuid4()
HIDDEN = uuid.uuid4()
GONE = uuid.uuid4()
ENDS = services.Ends(labels={SEEN: "내 모델 2"}, hidden={HIDDEN})


def _line(other_id: object, label: str = "박힌 이름") -> dict[str, object]:
    return {"relation": "uses", "direction": "out", "other_id": other_id, "other_label": label}


def test_보이는_상대는_지금_이름이고_못_보는_상대는_이름과_id_를_가린다() -> None:
    assert ENDS.line(_line(str(SEEN))) == {**_line(str(SEEN)), "other_label": "내 모델 2"}
    assert ENDS.line(_line(HIDDEN)) == {**_line(None), "other_label": HIDDEN_LABEL}
    # 이름을 박지 않은 새 기록도 같다.
    fresh = {"relation": "uses", "direction": "in", "other_id": str(SEEN)}
    assert ENDS.line(fresh) == {**fresh, "other_label": "내 모델 2"}


def test_박힌_이름은_쓰지_않는다() -> None:
    """영구 삭제돼 찾을 수 없는 상대는 박힌 이름 대신 「(삭제된 객체)」, id 가 깨진 줄은 못
    보는 것처럼 가린다(누구의 눈으로 적은 이름인지 모른다)."""
    assert ENDS.line(_line(str(GONE)))["other_label"] == services.GONE_LABEL
    assert ENDS.line(_line("not-a-uuid")) == {**_line(None), "other_label": HIDDEN_LABEL}
    assert ENDS.line({"relation": "uses", "direction": "out"})["other_id"] is None


def test_입력의_못_보는_객체_id_는_가린다() -> None:
    assert ENDS.value(str(HIDDEN)) == HIDDEN_LABEL
    assert ENDS.value(str(SEEN)) == str(SEEN)
    assert ENDS.value("후속") == "후속"
    assert ENDS.value(3) == 3
