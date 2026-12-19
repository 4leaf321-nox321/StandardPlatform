"""문서 속 이름 찾기(ADR 0122)의 찾는 길 — DB 없이 `finder` 만.

- 표기 차이(붙임표 · 띄어쓰기 · 대소문자 · 전각)는 같은 이름으로 본다.
- 끝의 조사 · 붙는 말(「의」 「에서」 「용」 …)을 떼고도 맞춘다 — 앞 낱말까지 먹지는 않는다.
- 가장 긴 이름 하나 — 「F6 폴드 힌지 어셈블리」 안의 「F6 폴드」 는 따로 잡지 않는다.
- 쉼표 · 가운뎃점 · 줄바꿈 · 표의 칸에서 끊는다.
- 링크 · 그림 · 맨 주소 · 코드 블록은 보지 않는다. 링크로 가리킨 객체 · 문서 자신은 묻지
  않는다.
- 두 글자보다 짧거나 숫자뿐인 이름은 사전에 넣지 않는다.
- 같은 말에 맞은 객체가 여럿이면 서로를 「같은 말에 맞은 다른 객체」 로 든다.
- 괄호만 잔뜩 든 줄도 본문 길이만큼만 걸리고, 한 편은 앞의 `MAX_CHARS` 자까지만 본다.
- 문장(`snippet`)은 그 자리 둘레만 훑고 베낀다 — 긴 한 줄에 이름이 많아도 이름 수에만 비례하고,
  문장은 줄 전체로 뽑던 때와 같다.
"""

from __future__ import annotations

import operator
import random
import time
import uuid
from typing import Any, SupportsIndex

import pytest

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


def test_괄호만_잔뜩_든_줄도_본문_길이만큼만_걸린다() -> None:
    """C2 — 링크를 가리는 식이 `[` 만 잔뜩 든 줄 · `](` 뒤에 `)` 가 없는 줄에서 자리마다
    줄 끝까지 다시 훑어 글자 수의 제곱만큼 걸렸다(4만 자 3초 · 100만 자 35분, 그동안 워커가
    통째로 섰다). 크게 돌리지 않고 1만 자로 짧게 본다 — 그때 식으로는 이 넷이 2초 남짓,
    지금 식으로는 몇 밀리초다. 「이 객체를 언급한 문서」 의 링크 문장(`snippet`)은 자르지
    않은 줄을 통째로 받을 수 있어 함께 본다."""
    dictionary, ids = _dictionary(("battery", "key", "BT-2041"))
    started = time.perf_counter()
    for noise in ("[" * 10_000, "[](" * 3_400, "![" * 5_000, "[x](" + "[" * 10_000):
        # 그런 줄 다음 줄에 적힌 이름은 그대로 찾는다.
        assert set(finder.find(f"{noise}\nBT-2041 교체", dictionary)) == {ids["battery"]}
        finder.snippet(noise, 0, len(noise))
    assert time.perf_counter() - started < 0.5


def test_주소에_괄호가_든_링크도_가리고_짝_없는_괄호는_본문이다() -> None:
    """C2 의 고침이 링크를 가리는 범위를 바꾸지 않는다 — 주소에 괄호가 든 링크(위키백과)의 글은
    전처럼 가린다. 다만 짝 없는 `[` 는 마크다운에서도 그냥 글자라, 그 뒤의 이름은 묻는다."""
    names = (("battery", "key", "BT-2041"),)
    assert _found("[BT-2041](https://ko.wikipedia.org/wiki/BT_(2041)) 참고", *names) == {}
    assert _found("[BT-2041 [자료](/o/x/1) 참고", *names)["battery"].count == 1
    line = "[BT-2041](https://ko.wikipedia.org/wiki/BT_(2041)) 참고"
    assert finder.snippet(line, 0, len(line)).startswith("BT-2041")


def test_본문은_앞의_MAX_CHARS_자까지만_본다(monkeypatch: pytest.MonkeyPatch) -> None:
    """C2 — 저장하는 길은 문서 한 편을 100만 자까지만 받지만, 상한을 안 보는 길(이관
    꾸러미)로 더 긴 본문이 들어와도 한 편에 드는 시간은 앞의 이만큼으로 끝난다."""
    assert finder.MAX_CHARS == 1_000_000
    monkeypatch.setattr(finder, "MAX_CHARS", 40)
    body = "BT-2041 교체 · " + "가" * 40 + " CX-10 교체"
    got = _found(body, ("battery", "key", "BT-2041"), ("case", "key", "CX-10"))
    assert set(got) == {"battery"}


def _span(size: int, start: SupportsIndex | None, end: SupportsIndex | None) -> int:
    low = 0 if start is None else operator.index(start)
    high = size if end is None else operator.index(end)
    return max(0, high - low)


class _Watched(str):
    """본문 — `snippet` 이 줄의 끝을 찾느라 훑은 글자 수(`scanned`)와 베낀 글자 수(`copied`)를
    적는다."""

    scanned: list[int]
    copied: list[int]

    def find(
        self, sub: str, start: SupportsIndex | None = None, end: SupportsIndex | None = None, /
    ) -> int:
        self.scanned.append(_span(len(self), start, end))
        return super().find(sub, start, end)

    def rfind(
        self, sub: str, start: SupportsIndex | None = None, end: SupportsIndex | None = None, /
    ) -> int:
        self.scanned.append(_span(len(self), start, end))
        return super().rfind(sub, start, end)

    def __getitem__(self, key: SupportsIndex | slice, /) -> str:
        got = super().__getitem__(key)
        if isinstance(key, slice):
            self.copied.append(len(got))
        return got


def _snippet_before(body: str, start: int, end: int, limit: int = finder.SNIPPET_MAX) -> str:
    """C2 보완 전의 `snippet` — 줄 전체를 찾고 베낀 뒤 잘랐다. 지금 것이 같은 문장을 내는지
    견준다."""
    line_start = body.rfind("\n", 0, start) + 1
    line_end = body.find("\n", end)
    if line_end < 0:
        line_end = len(body)
    line = body[line_start:line_end]
    left, right = start - line_start, end - line_start
    head = tail = ""
    if len(line) > limit:
        room = max(limit - (right - left), 0)
        before = min(left, room * 2 // 5)
        after = min(len(line) - right, room - before)
        head = "…" if left - before > 0 else ""
        tail = "…" if right + after < len(line) else ""
        line = line[left - before : right + after]
    line = finder._SNIPPET_LINK.sub(lambda found: found.group(1) or "", line)
    line = finder._SNIPPET_MARKS.sub("", line)
    line = finder._SNIPPET_HEAD.sub("", line)
    line = finder._SPACES.sub(" ", line.replace("|", " ")).strip()
    return f"{head}{line}{tail}"[: limit + 2]


def test_긴_한_줄에_이름이_많아도_문장은_그_둘레만_훑는다() -> None:
    """C2 보완 — 문장을 뽑을 때 찾은 이름마다 줄의 끝을 찾느라 줄 전체를 훑고 줄 전체를
    베꼈다. 그래서 한 편이 찾은 이름 수와 줄 길이의 곱이었다 — 100만 자 한 줄에 서로 다른
    식별자 9만 개면 찾기 1.2초에 문장 17.7초였다. 작게(2만 자 한 줄 · 이름 2천 개) 해서 문장이
    훑고 베끼는 글자 수를 본다 — 이름마다 그 자리 앞뒤 `SNIPPET_MAX` 자 남짓이다."""
    dictionary = finder.Dictionary()
    for number in range(2_000):
        dictionary.add(uuid.uuid4(), "key", f"PT-{number:05d}")
    line = " ".join(f"PT-{number:05d}" for number in range(2_000))
    body = _Watched("x\n" + line + " " + "가" * (20_000 - len(line)))
    body.scanned, body.copied = [], []
    found = finder.find(str(body), dictionary)
    assert len(found) == 2_000
    reach = finder.SNIPPET_MAX + 1
    for got in found.values():
        body.scanned.clear()
        body.copied.clear()
        sentence = finder.snippet(body, got.first, got.first_end)
        assert max(body.scanned) <= reach, max(body.scanned)
        assert max(body.copied) <= 2 * reach + (got.first_end - got.first), max(body.copied)
        assert sentence == _snippet_before(str(body), got.first, got.first_end)


def test_문장은_줄_전체로_뽑던_때와_같다() -> None:
    """C2 보완 — 둘레만 보고도 자르는 자리 · 「…」 가 줄 전체로 정하던 것과 같다(줄이 둘레
    밖으로 이어지면 둘레 안의 그 줄이 이미 문장보다 길다). 줄바꿈 · 마크다운 · 괄호가 섞인
    무작위 본문의 여러 자리와 짧은 상한까지 견준다."""
    pieces = [
        "가",
        "a",
        " ",
        "\n",
        "\r",
        "[",
        "]",
        "(",
        ")",
        "!",
        "*",
        "`",
        "#",
        "|",
        "-",
        "BT",
    ]
    rng = random.Random(20261219)
    for _ in range(400):
        size = rng.choice([1, 50, 240, 241, 242, 482, 700, 2_000])
        body = "".join(rng.choice(pieces) for _ in range(size))
        for _ in range(8):
            start = rng.randrange(0, len(body) + 1)
            end = min(len(body), start + rng.choice([0, 1, 7, 30, 250, 600]))
            for limit in (finder.SNIPPET_MAX, 10, 1, 0):
                assert finder.snippet(body, start, end, limit) == _snippet_before(
                    body, start, end, limit
                ), (body, start, end, limit)


def test_긴_본문도_낱말_수만큼() -> None:
    """이름 1만 개 · 본문 20만 자 — 「이 말로 시작하는 이름이 있나」 로 더 잇지 않는다."""
    dictionary = finder.Dictionary()
    for number in range(10_000):
        dictionary.add(uuid.uuid4(), "key", f"PT-{number:05d}-DSP")
    body = ("불량 원인은 검토 결과 PT-00042-DSP 의 접착 문제로 추정된다. " * 5_000)[:200_000]
    got = finder.find(body, dictionary)
    assert len(got) == 1
    assert next(iter(got.values())).count > 1_000
