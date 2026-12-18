"""문서 속 이름 찾기(ADR 0122)의 찾는 길 — DB 없이 `finder` 만.

- 표기 차이(붙임표 · 띄어쓰기 · 대소문자 · 전각)는 같은 이름으로 본다.
- 끝의 조사 · 붙는 말(「의」 「에서」 「용」 …)을 떼고도 맞춘다 — 앞 낱말까지 먹지는 않는다.
- 가장 긴 이름 하나 — 「F6 폴드 힌지 어셈블리」 안의 「F6 폴드」 는 따로 잡지 않는다.
- 쉼표 · 가운뎃점 · 줄바꿈 · 표의 칸에서 끊는다.
- 링크 · 그림 · 맨 주소 · 코드 블록은 보지 않는다. 링크로 가리킨 객체 · 문서 자신은 묻지
  않는다.
- 두 글자보다 짧거나 숫자뿐인 이름은 사전에 넣지 않는다.
- 같은 말에 맞은 객체가 여럿이면 서로를 「같은 말에 맞은 다른 객체」 로 든다.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.modules.mentions import finder


def _wide(text: str) -> str:
    """전각으로 바꾼다 — 소스에는 전각 글자를 두지 않는다(린트가 헷갈리는 글자로 본다)."""
    return "".join(chr(ord(one) + 0xFEE0) if "!" <= one <= "~" else one for one in text)


WIDE = _wide("BT-2041")


def _dictionary(
    *names: tuple[str, str, str],
) -> tuple[finder.Dictionary, dict[str, uuid.UUID]]:
    """(객체 별명, 종류, 이름)들 — 같은 별명은 같은 객체."""
    ids: dict[str, uuid.UUID] = {}
    out = finder.Dictionary()
    for name, kind, value in names:
        out.add(ids.setdefault(name, uuid.uuid4()), kind, value)
    return out, ids


def _found(
    body: str, *names: tuple[str, str, str], skip: tuple[str, ...] = ()
) -> dict[str, Any]:
    dictionary, ids = _dictionary(*names)
    back = {value: key for key, value in ids.items()}
    got = finder.find(body, dictionary, skip=[ids[one] for one in skip])
    return {back[target]: one for target, one in got.items()}


def test_표기_차이는_같은_이름이다() -> None:
    got = _found(
        f"BT2041 이 원인. bt - 2041 표기도 있다. {WIDE} 도.",
        ("battery", "key", "BT-2041"),
    )
    found = got["battery"]
    assert found.count == 3
    assert found.surfaces == ["BT2041", "bt - 2041", WIDE]
    # 전각 · 대소문자만 다른 것(셋째)은 「그대로」 다 — 가장 확실한 것으로 선다.
    assert found.matched == "key"
    assert _found("BT2041 이 원인", ("battery", "key", "BT-2041"))["battery"].matched == (
        "key_loose"
    )


def test_식별자가_그대로면_key_다() -> None:
    got = _found(
        "BT-2041 교체", ("battery", "key", "BT-2041"), ("battery", "label", "배터리 셀")
    )
    assert got["battery"].matched == "key"


def test_조사와_붙는_말을_떼고_맞춘다() -> None:
    got = _found(
        "F6 폴드의 캠 · A30용 배터리 · 후면커버에서 들뜸 · 포스코(주)에서 납품",
        ("fold", "label", "F6 폴드"),
        ("a30", "label", "A30"),
        ("cover", "label", "후면 커버"),
        ("posco", "label", "포스코(주)"),
    )
    assert got["fold"].surfaces == ["F6 폴드"]
    assert got["a30"].surfaces == ["A30"]
    assert got["cover"].surfaces == ["후면커버"]
    # 닫는 괄호는 낱말이 아니어도 적힌 모양에 든다.
    assert got["posco"].surfaces == ["포스코(주)"]


def test_떼는_말은_마지막_낱말_안에서만() -> None:
    """「A30건」 의 「건」 은 떼지만 띄어 쓴 「A30 건」 의 「건」 은 낱말 하나라 안 먹는다."""
    got = _found("A30 건 · A30건", ("a30", "label", "A30"))
    assert got["a30"].count == 2
    assert got["a30"].surfaces == ["A30"]
    # 「A30건」 이 그 자체로 이름이면 그것이 이긴다 — 띄어 쓴 것도(띄어쓰기는 표기 차이).
    got = _found("A30 건 · A30건", ("a30", "label", "A30"), ("gun", "label", "A30건"))
    assert got["gun"].count == 2
    assert "a30" not in got


def test_이름보다_낱말이_많게_적혀도() -> None:
    """이름은 낱말 하나(「SMF600」)인데 본문에는 둘(「SM-F600」)."""
    assert _found("SM-F600 출시", ("fold", "key", "SMF600"))["fold"].matched == "key_loose"


def test_가장_긴_이름_하나() -> None:
    got = _found(
        "F6 폴드 힌지 어셈블리를 바꾼다. F6 폴드는 그대로.",
        ("fold", "label", "F6 폴드"),
        ("hinge", "label", "F6 폴드 힌지 어셈블리"),
    )
    assert got["hinge"].count == 1
    assert got["fold"].count == 1  # 둘째 문장의 것만


def test_쉼표_가운뎃점_줄바꿈_표에서_끊는다() -> None:
    names = (("fold", "label", "F6 폴드"),)
    assert _found("F6, 폴드", *names) == {}
    assert _found("F6 · 폴드", *names) == {}
    assert _found("F6\n폴드", *names) == {}
    assert _found("| F6 | 폴드 |", *names) == {}
    assert _found("F6_폴드 · F6-폴드 · F6/폴드", *names)["fold"].count == 3


def test_링크_그림_주소_코드는_보지_않는다() -> None:
    body = "\n".join(
        [
            "[BT-2041](/o/part/11111111-1111-1111-1111-111111111111) 링크",
            "![BT-2041](photo:abc) 그림",
            "https://example.local/BT-2041 주소",
            "```",
            "BT-2041 코드",
            "```",
            "~~~",
            "BT-2041 코드",
            "~~~",
        ]
    )
    assert _found(body, ("battery", "key", "BT-2041")) == {}
    # 같은 본문에 링크 없이 한 번 더 적으면 그것만.
    got = _found(body + "\nBT-2041 본문", ("battery", "key", "BT-2041"))
    assert got["battery"].count == 1


def test_링크로_가리킨_객체와_문서_자신은_뺀다() -> None:
    target = uuid.uuid4()
    body = f"[배터리](/o/part/{target}) 와 BT-2041"
    assert finder.linked_ids(body) == {target}
    dictionary = finder.Dictionary()
    dictionary.add(target, "key", "BT-2041")
    assert finder.find(body, dictionary, skip=finder.linked_ids(body)) == {}
    assert _found("BT-2041 의 백서", ("battery", "key", "BT-2041"), skip=("battery",)) == {}


def test_짧거나_숫자뿐인_이름은_사전에_없다() -> None:
    dictionary = finder.Dictionary()
    owner = uuid.uuid4()
    assert not dictionary.add(owner, "key", "7")
    assert not dictionary.add(owner, "key", "2041")
    assert not dictionary.add(owner, "label", "가")
    assert not dictionary.add(owner, "label", "하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉")
    assert dictionary.add(owner, "label", "A3")
    assert len(dictionary) == 1


def test_같은_말에_맞은_객체는_서로를_든다() -> None:
    dictionary, ids = _dictionary(("model", "label", "N10"), ("sku", "label", "N10"))
    got = finder.find("N10 판매가", dictionary)
    assert got[ids["model"]].rivals == {ids["sku"]}
    assert got[ids["sku"]].rivals == {ids["model"]}


def test_한_객체의_같은_이름은_더_확실한_종류로() -> None:
    """식별자와 이름이 같은 객체 — 한 번만 세고 「식별자」 로."""
    got = _found("A30 출시", ("a30", "label", "A30"), ("a30", "key", "A30"))
    assert got["a30"].count == 1
    assert got["a30"].matched == "key"


def test_문장은_마크다운을_걷고_줄_안에서() -> None:
    body = "# 제목\n\n- **후면커버** 들뜸은 [배터리](/o/x/1) 팽창이 원인.\n다음 줄"
    start = body.index("후면커버")
    assert finder.snippet(body, start, start + 4) == "후면커버 들뜸은 배터리 팽창이 원인."
    long = "가" * 300 + " BT-2041 " + "나" * 300
    at = long.index("BT-2041")
    cut = finder.snippet(long, at, at + 7)
    assert cut.startswith("…") and cut.endswith("…") and "BT-2041" in cut
    assert len(cut) <= finder.SNIPPET_MAX + 2


def test_느슨한_비교키() -> None:
    assert finder.loose("BT-2041") == finder.loose("bt 2041") == finder.loose(_wide("BT2041"))
    assert finder.loose("후면 커버") == "후면커버"
    assert not finder.usable("2041") and not finder.usable("x") and finder.usable("x1")


def test_긴_본문도_낱말_수만큼() -> None:
    """이름 1만 개 · 본문 20만 자 — 「이 말로 시작하는 이름이 있나」 로 더 잇지 않는다."""
    dictionary = finder.Dictionary()
    for number in range(10_000):
        dictionary.add(uuid.uuid4(), "key", f"PT-{number:05d}-DSP")
    body = ("불량 원인은 검토 결과 PT-00042-DSP 의 접착 문제로 추정된다. " * 5_000)[:200_000]
    got = finder.find(body, dictionary)
    assert len(got) == 1
    assert next(iter(got.values())).count > 1_000
