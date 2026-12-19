"""기록에 적힌 키를 지금 키로 읽는 법(`objects/history.KeyReader`) — DB 를 모른다.

키를 바꾸기 전(ADR 0093) · 다른 타입에서 옮겨 오기 전(ADR 0094)의 기록은 그때의 키로 남는다.
객체 이력과 변경 이력의 가리기가 이것 하나로 지금 키를 읽는다 — 못 읽으면 그 값이 지금 키로
정하는 칸 규칙(`viewlimits.masked_keys`)에 안 걸린다(2026-12-19 점검).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.modules.objects.history import Hop, KeyReader

START = datetime(2026, 1, 1, tzinfo=UTC)


def _day(n: int) -> datetime:
    return START + timedelta(days=n)


def test_이_타입의_기록은_그_뒤에_바꾼_키를_이어서_읽는다() -> None:
    reader = KeyReader(renames=((_day(5), "b", "c"), (_day(3), "a", "b")), hops=())
    assert reader.alias(_day(1), "part:볼트") == {"a": "c", "b": "c"}
    assert reader.alias(_day(4), "part:볼트") == {"b": "c"}
    assert reader.alias(_day(6), "part:볼트") == {}


def test_옮기기_전_기록은_원_타입의_키_변경_칸_대응_닿은_뒤의_키_변경_차례로() -> None:
    """원 타입: slug old → src(4일), 키 memo0 → memo(6일), 10일에 옮김(memo → note). 지금
    타입: q → r(8일, 닿기 전), note → remark(12일, 닿은 뒤)."""
    hop = Hop(
        at=_day(10),
        slugs=(("old", None, _day(4)), ("src", _day(4), None)),
        renames=((_day(6), "memo0", "memo"),),
        keys={"memo": "note"},
        landed=_day(10),
    )
    reader = KeyReader(
        renames=((_day(12), "note", "remark"), (_day(8), "q", "r")), hops=(hop,)
    )
    # slug · 키를 바꾸기 전의 기록 — 옛 slug 의 이름표 · 옛 키.
    assert reader.alias(_day(1), "old:볼트") == {
        "memo0": "remark",
        "memo": "remark",
        "note": "remark",
    }
    assert reader.alias(_day(7), "src:볼트") == {"memo": "remark", "note": "remark"}
    # 지금 타입이 닿기 전에 바꾼 키(q → r)는 원 타입의 기록에 적용하지 않는다 — 원 타입의 q 는
    # 옮길 때 대상의 q 로 갔다. 지금 타입의 기록에는 적용한다.
    assert "q" not in reader.alias(_day(7), "src:볼트")
    assert reader.alias(_day(7), "t:볼트") == {"q": "r", "note": "remark"}


def test_이름표의_slug_는_그때_원_타입이_쓰던_것이어야_한다() -> None:
    hop = Hop(
        at=_day(10),
        slugs=(("old", None, _day(4)), ("src", _day(4), None)),
        renames=(),
        keys={"memo": "note"},
        landed=_day(10),
    )
    reader = KeyReader(renames=(), hops=(hop,))
    assert reader.alias(_day(3), "old:볼트") == {"memo": "note"}
    # 내놓은 뒤의 옛 slug · 갖기 전의 slug 는 다른 타입의 이름표다.
    assert reader.alias(_day(5), "old:볼트") == {}
    assert reader.alias(_day(3), "src:볼트") == {}
    # 옮긴 뒤의 기록은 원 타입의 이름표여도 이 단계로 읽지 않는다.
    assert reader.alias(_day(11), "src:볼트") == {}


def test_같은_원_타입에서_두_번_옮겼으면_그_기록_뒤에_처음_떠난_단계로_읽는다() -> None:
    """옮기기는 그 타입의 객체를 전부 옮긴다 — 그 객체는 기록 뒤의 첫 옮기기에 함께 떠났다."""
    first = Hop(
        at=_day(5), slugs=(("src", None, None),), renames=(), keys={"a": "b"}, landed=_day(5)
    )
    second = Hop(
        at=_day(9), slugs=(("src", None, None),), renames=(), keys={"a": "c"}, landed=_day(9)
    )
    reader = KeyReader(renames=(), hops=(second, first))
    assert reader.alias(_day(1), "src:볼트") == {"a": "b"}
    assert reader.alias(_day(7), "src:볼트") == {"a": "c"}
