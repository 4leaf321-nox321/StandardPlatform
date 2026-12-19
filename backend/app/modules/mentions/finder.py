"""문서 본문에서 이름을 찾는다(ADR 0122) — **DB 를 모르는 순수 함수.**

    loose      느슨한 비교키 — NFKC · 대소문자 무시 · 글자와 숫자만(「BT2041」 = 「BT-2041」)
    Dictionary 켠 타입의 이름 사전 — 비교키 → 그 이름을 가진 객체들
    find       본문 → 가리킨 객체마다 몇 번 · 적힌 모양 · 처음 자리 · 같은 말에 맞은 다른 객체
    snippet    처음 나온 자리의 문장(240자까지)

찾는 길(ADR 0122 §2):

1. 링크 · 그림 · 맨 주소 · 코드 블록을 가린다 — 링크는 쓴 사람이 이미 고른 것이다.
2. 낱말(글자 · 숫자가 이어진 덩어리)로 나눈다.
3. 한 자리에서 낱말을 여덟 개까지 이어 보되, 사이가 띄어쓰기 · 붙임표 · 밑줄 · 점 · 빗금 ·
   괄호뿐일 때만 잇는다(쉼표 · 가운뎃점 · 줄바꿈 · 표의 칸에서 끊는다).
4. **가장 긴 것 하나** — 맞으면 그 낱말들은 다시 보지 않는다. 「F6 폴드 힌지 어셈블리」 가
   맞으면 그 안의 「F6 폴드」 는 따로 잡지 않는다.
5. 끝에 붙은 조사 · 붙는 말(「의」 · 「에서」 · 「용」 …)은 떼고도 맞춘다.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import pairwise

#: 이름 하나가 가질 수 있는 낱말의 수 — 넘는 이름은 사전에 넣지 않는다(문장 같은 이름이다).
MAX_WORDS = 8
#: 낱말 사이에 이만큼까지의 이음 글자만 잇는다 — 「BT - 2041」 은 잇고, 긴 공백은 끊는다.
MAX_GAP = 4
#: 처음 나온 문장의 길이.
SNIPPET_MAX = 240
#: 한 편에서 찾는 글자의 끝 — 문서 한 편의 상한(`objects.documents.MAX_CHARS`)과 같다.
#: 저장하는 길은 그보다 긴 본문을 받지 않지만, 이관 꾸러미처럼 상한을 안 보는 길로 들어와도
#: 앞의 이만큼만 찾는다 — 한 편이 워커를 오래 쥐지 않게(C2, 2026-12-19).
MAX_CHARS = 1_000_000

#: 낱말 — 글자 · 숫자가 이어진 덩어리(어느 글자든). 밑줄은 이음 글자다.
_WORD = re.compile(r"[^\W_]+")
#: 낱말 사이에 이것만 있으면 잇는다 — 띄어쓰기(줄바꿈 아님) · 붙임표 · 밑줄 · 점 · 빗금 · 괄호
#: · 더하기 · 앰퍼샌드. 줄표(—)는 문장을 가르는 데 쓰여 끊는다.
_JOINABLE = re.compile(r"[ \t\u00a0\u3000\-\u2010\u2011\u2013_./\\()\uff08\uff09+&]*")
#: 전각 괄호(U+FF08 · U+FF09) — 한글 문서에 흔하다.
_FULL_OPEN = "\uff08"
_FULL_CLOSE = "\uff09"
#: 링크 · 그림 — 글까지 통째로 가린다(쓴 사람이 이미 고른 것).
#:
#: **글 칸에서 `[` 를, 주소 칸에서 `]` 를 뺀다** — 그래야 한 자리의 훑기가 다음 링크의
#: `[` · `]` 앞에서 끊겨 본문 길이에 비례해 끝난다. 빼지 않았을 때는 `[` 만 잔뜩 든 줄
#: (또는 `](` 뒤에 `)` 가 없는 줄)에서 자리마다 줄 끝까지 다시 훑어 글자 수의 제곱만큼
#: 걸렸다 — 4만 자 3.3초, 100만 자면 35분이고 그동안 정규식이 GIL 을 놓지 않아 워커가
#: 통째로 섰다(C2, 2026-12-19). 주소 칸의 여는 괄호는 그대로 둔다 — 위키백과처럼 주소에
#: 괄호가 든 링크도 첫 `)` 까지 가린다(전과 같다).
_LINK = re.compile(r"!?\[[^\[\]\n]*\]\([^)\]\n]*\)")
#: 맨 주소 · 객체 주소 · 사진 · 지표 그림 표시.
_URL = re.compile(
    r"(?:https?://|ftp://|www\.)\S+"
    r"|/o/[a-z][a-z0-9_]*/[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
    r"|\b(?:photo|metric|file):[^\s)\]]+",
    re.IGNORECASE,
)
#: 코드 블록의 울타리 줄.
_FENCE = re.compile(r"^[ \t]*(```|~~~)")
#: 본문의 객체 링크(ADR 0053 의 `MENTION` 과 같은 모양) — 링크로 가리킨 객체는 묻지 않는다.
_LINKED = re.compile(
    r"/o/[a-z][a-z0-9_]*/([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})"
)

#: 끝에서 떼고도 맞춰 보는 말 — 조사와 붙는 말. 긴 것부터 뗀다(「에서는」 을 「는」 보다 먼저).
_SUFFIXES: tuple[str, ...] = tuple(
    sorted(
        {
            # 조사
            "은",
            "는",
            "이",
            "가",
            "을",
            "를",
            "의",
            "에",
            "에서",
            "에게",
            "에게서",
            "께",
            "한테",
            "으로",
            "로",
            "와",
            "과",
            "도",
            "만",
            "까지",
            "부터",
            "보다",
            "처럼",
            "만큼",
            "이나",
            "나",
            "이랑",
            "랑",
            "이며",
            "며",
            "이고",
            "에는",
            "에도",
            "에서는",
            "에서도",
            "으로는",
            "으로도",
            "로는",
            "로도",
            "와는",
            "과는",
            "와의",
            "과의",
            "에의",
            "이란",
            "란",
            "이라는",
            "라는",
            "이라고",
            "라고",
            "이다",
            "였다",
            "이었다",
            # 붙는 말 — 「A30용」 · 「북미향」 · 「BT2041건」 · 「부품들」
            "용",
            "향",
            "건",
            "들",
        },
        key=lambda one: (-len(one), one),
    )
)

#: 끝 글자 → 그 글자로 끝나는 떼는 말들(긴 것부터) — 낱말마다 떼는 말 전부를 대 보지 않게.
_SUFFIXES_BY_LAST: dict[str, tuple[str, ...]] = {}
for _suffix in _SUFFIXES:
    _SUFFIXES_BY_LAST[_suffix[-1]] = (*_SUFFIXES_BY_LAST.get(_suffix[-1], ()), _suffix)

#: 맞은 이름의 차례 — 앞일수록 확실하다(검토함의 확신도도 이 차례).
MATCH_RANK = {"key": 0, "key_loose": 1, "label": 2, "alias": 3}
_KIND_RANK = {"key": 0, "label": 1, "alias": 2}


def loose(text: str) -> str:
    """느슨한 비교키 — NFKC 로 모으고 대소문자를 무시하고 **글자와 숫자만** 남긴다.

    이름 풀이의 비교키(`shared.text.compare_key`)는 구두점을 지킨다(「포스코(주)」 가 계열사
    구분일 수 있다) — 거기는 「같은 것」 을 정하는 자리다. 여기는 「이것 아닐까」 를 사람에게
    묻는 자리라 표기 차이를 넓게 본다."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


def usable(key: str) -> bool:
    """이름으로 쓸 비교키인가 — 두 글자 이상이고 숫자뿐이 아닌 것(「2041」 · 「7」 은 문서
    어디에나 있다)."""
    return len(key) >= 2 and not key.isdigit()


def words(text: str) -> int:
    return len(_WORD.findall(text))


def linked_ids(body: str) -> set[uuid.UUID]:
    """본문이 링크로 가리킨 객체 id — 이미 언급이라 다시 묻지 않는다."""
    return {uuid.UUID(raw) for raw in _LINKED.findall(body)}


@dataclass(frozen=True)
class Name:
    """사전의 이름 하나 — 어느 객체의 무엇(식별자 · 이름 · 별칭)인가."""

    target: uuid.UUID
    kind: str
    value: str


class Dictionary:
    """켠 타입의 이름 — 비교키 → 그 이름을 가진 객체들. 한 객체가 같은 비교키를 여러 이름으로
    가지면(식별자와 이름이 같다) 더 확실한 종류 하나만 남긴다.

    「이 말로 시작하는 이름이 있나」(`starts`)를 정렬한 비교키의 이분 탐색으로 본다 — 본문의 한
    자리에서 낱말을 잇다가 그런 이름이 없으면 더 잇지 않는다(이름의 낱말 수로 끊지 않는다 —
    「SMF600」 이 본문에는 「SM-F600」 으로 낱말 둘이다). 그래서 백만 자 문서도 낱말 수에
    비례해서 끝난다(이름 수에는 거의 상관없다)."""

    def __init__(self) -> None:
        self._by_key: dict[str, list[Name]] = {}
        self._targets: set[uuid.UUID] = set()
        self._sorted: list[str] | None = None

    def add(self, target: uuid.UUID, kind: str, value: str) -> bool:
        """넣었으면 참 — 쓰지 않는 이름(`usable`)이나 낱말이 너무 많은 이름은 거짓."""
        count = words(value)
        if not value or count > MAX_WORDS:
            return False
        key = loose(value)
        if not usable(key):
            return False
        self._sorted = None
        bucket = self._by_key.setdefault(key, [])
        for index, one in enumerate(bucket):
            if one.target == target:
                if _KIND_RANK[kind] < _KIND_RANK[one.kind]:
                    bucket[index] = Name(target, kind, value)
                return True
        bucket.append(Name(target, kind, value))
        self._targets.add(target)
        return True

    def get(self, key: str) -> list[Name] | None:
        return self._by_key.get(key)

    def starts(self, key: str) -> bool:
        """이 비교키로 시작하는(같은 것 포함) 이름이 있나."""
        if self._sorted is None:
            self._sorted = sorted(self._by_key)
        found = bisect_left(self._sorted, key)
        return found < len(self._sorted) and self._sorted[found].startswith(key)

    def __len__(self) -> int:
        return sum(len(bucket) for bucket in self._by_key.values())

    @property
    def targets(self) -> set[uuid.UUID]:
        """이름이 하나라도 든 객체 — 켠 타입의 지우지 않은 객체."""
        return self._targets


@dataclass
class Found:
    """본문이 가리킨 객체 하나."""

    target: uuid.UUID
    matched: str
    """가장 확실하게 맞은 이름 — `MATCH_RANK` 의 하나."""
    count: int = 0
    surfaces: list[str] = field(default_factory=list)
    """적힌 모양 — 다른 것 셋까지, 처음 나온 차례."""
    first: int = 0
    first_end: int = 0
    rivals: set[uuid.UUID] = field(default_factory=set)
    """같은 말에 맞은 다른 객체."""


@dataclass(frozen=True)
class _Word:
    start: int
    end: int
    key: str


def _masked(body: str) -> str:
    """찾지 않을 곳을 줄바꿈으로 가린 본문 — **길이가 같다**(자리를 본문 그대로 쓴다). 줄바꿈은
    낱말을 잇지 않으므로 가린 곳 양쪽이 이어지지도 않는다."""
    chars = list(body)

    def hide(start: int, end: int) -> None:
        for index in range(start, end):
            if chars[index] != "\n":
                chars[index] = "\n"

    offset = 0
    fenced = False
    for line in body.splitlines(keepends=True):
        fence = bool(_FENCE.match(line))
        if fenced or fence:
            hide(offset, offset + len(line))
        if fence:
            fenced = not fenced
        offset += len(line)
    for pattern in (_LINK, _URL):
        for found in pattern.finditer(body):
            hide(found.start(), found.end())
    return "".join(chars)


def _words(text: str) -> tuple[list[_Word], list[bool]]:
    """낱말들과, 낱말마다 **다음 낱말과 이어지나**."""
    found = [_Word(one.start(), one.end(), loose(one.group())) for one in _WORD.finditer(text)]
    joins: list[bool] = []
    for left, right in pairwise(found):
        # 전각 붙임표 · 괄호 · 빈칸은 NFKC 로 반각이 된다 — 이음 글자를 한 벌로 본다.
        gap = unicodedata.normalize("NFKC", text[left.end : right.start])
        joins.append(len(gap) <= MAX_GAP and _JOINABLE.fullmatch(gap) is not None)
    joins.append(False)
    return found, joins


def _match(dictionary: Dictionary, key: str, last_word: str) -> tuple[list[Name], int] | None:
    """비교키가 사전에 있나 — 그대로, 없으면 끝의 조사 · 붙는 말을 떼고(이름들, 뗀 글자 수)."""
    hit = dictionary.get(key)
    if hit:
        return hit, 0
    for suffix in _SUFFIXES_BY_LAST.get(key[-1:], ()):
        # 떼는 말은 마지막 낱말 안에 있어야 한다 — 앞 낱말까지 먹으면 다른 이름이 된다.
        if len(last_word) <= len(suffix) or not key.endswith(suffix):
            continue
        rest = key[: -len(suffix)]
        if not usable(rest):
            continue
        hit = dictionary.get(rest)
        if hit:
            return hit, len(suffix)
    return None


def _matched(name: Name, surface: str) -> str:
    if name.kind != "key":
        return name.kind
    same = unicodedata.normalize("NFKC", surface).casefold() == (
        unicodedata.normalize("NFKC", name.value).casefold()
    )
    return "key" if same else "key_loose"


def find(
    body: str, dictionary: Dictionary, *, skip: Iterable[uuid.UUID] = ()
) -> dict[uuid.UUID, Found]:
    """본문이 가리킨 객체마다 — `skip`(문서를 가진 객체 자신 · 이미 링크로 가리킨 것)은 뺀다.
    빼는 객체는 다른 객체의 「같은 말에 맞은 다른 객체」 에도 들지 않는다. 본문은 앞의
    `MAX_CHARS` 자까지만 본다."""
    if not body or not len(dictionary):
        return {}
    body = body[:MAX_CHARS]
    skipped = set(skip)
    text = _masked(body)
    found_words, joins = _words(text)
    out: dict[uuid.UUID, Found] = {}
    index = 0
    total = len(found_words)
    while index < total:
        # 이 자리에서 이어 볼 비교키들 — 그것으로 시작하는 이름이 없으면 더 잇지 않는다(끝에
        # 조사가 붙은 낱말은 이름의 앞이 아니어도 한 번은 맞춰 본다).
        keys: list[tuple[int, str]] = []
        key = ""
        for end in range(index, min(index + MAX_WORDS, total)):
            if end > index and not joins[end - 1]:
                break
            key += found_words[end].key
            keys.append((end, key))
            if not dictionary.starts(key):
                break
        hit: tuple[list[Name], int] | None = None
        end = index
        for end, key in reversed(keys):
            hit = _match(dictionary, key, found_words[end].key)
            if hit:
                break
        if not hit:
            index += 1
            continue
        names, cut = hit
        start = found_words[index].start
        stop = found_words[end].end
        if (
            cut
            and body[stop - cut : stop]
            and loose(body[stop - cut : stop]) == (found_words[end].key[-cut:])
        ):
            stop -= cut
        # 「포스코(주)에서」 — 닫는 괄호는 낱말이 아니라 적힌 모양에서 빠진다. 연 괄호가
        # 남았으면 바로 뒤의 닫는 괄호까지 적힌 모양으로 본다.
        if body.count("(", start, stop) + body.count(_FULL_OPEN, start, stop) > (
            body.count(")", start, stop) + body.count(_FULL_CLOSE, start, stop)
        ) and body[stop : stop + 1] in (")", _FULL_CLOSE):
            stop += 1
        surface = body[start:stop]
        kept = [one for one in names if one.target not in skipped]
        targets = {one.target for one in kept}
        for name in kept:
            matched = _matched(name, surface)
            got = out.get(name.target)
            if got is None:
                got = out[name.target] = Found(
                    target=name.target, matched=matched, first=start, first_end=stop
                )
            elif MATCH_RANK[matched] < MATCH_RANK[got.matched]:
                got.matched = matched
            got.count += 1
            if surface not in got.surfaces and len(got.surfaces) < 3:
                got.surfaces.append(surface)
            got.rivals.update(targets - {name.target})
        index = end + 1
    return out


#: 문장에서 지우는 마크다운 — 링크는 글만 남기고, 그림 · 강조 · 머리 표시는 뺀다. 칸의 모양은
#: `_LINK` 와 같은 까닭으로 같다 — 「이 객체를 언급한 문서」 의 링크 문장은 링크의 자리
#: (`services._link_span`)가 길면 자르지 않은 긴 글을 통째로 받는다(C2).
_SNIPPET_LINK = re.compile(r"!\[[^\[\]\n]*\]\([^)\]\n]*\)|\[([^\[\]\n]*)\]\([^)\]\n]*\)")
_SNIPPET_MARKS = re.compile(r"(\*\*|__|`|~~)")
_SNIPPET_HEAD = re.compile(r"^\s*(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)+")
_SPACES = re.compile(r"\s+")


def snippet(body: str, start: int, end: int, limit: int = SNIPPET_MAX) -> str:
    """`start:end` 가 든 **줄**에서 그 자리를 가운데 둔 문장 — 마크다운 표시는 걷는다. 줄이
    길면 앞 · 뒤를 자르고 「…」 를 붙인다.

    줄의 끝은 그 자리 앞뒤 `limit + 1` 자 안에서만 찾고 그 안만 베낀다 — 문장이 쓰는 것은 그
    자리 앞뒤 `limit` 자까지라, 한 자 넓게 봐서 줄바꿈이 없으면 줄이 그 밖으로 이어진 것이고
    그때도 자르는 자리 · 「…」 가 줄 전체로 정한 것과 같다. 전에는 찾은 이름마다 줄 전체를
    훑고 베껴, 100만 자 한 줄에 이름 9만 개면 한 편이 18초였다(C2 보완, 2026-12-19)."""
    reach = limit + 1
    low = max(0, start - reach)
    high = min(len(body), end + reach)
    newline = body.rfind("\n", low, start)
    line_start = newline + 1 if newline >= 0 else low
    line_end = body.find("\n", end, high)
    if line_end < 0:
        line_end = high
    line = body[line_start:line_end]
    left, right = start - line_start, end - line_start
    head = tail = ""
    if len(line) > limit:
        room = max(limit - (right - left), 0)
        before = min(left, room * 2 // 5)
        after = min(len(line) - right, room - before)
        cut_from = left - before
        cut_to = right + after
        head = "…" if cut_from > 0 else ""
        tail = "…" if cut_to < len(line) else ""
        line = line[cut_from:cut_to]
    line = _SNIPPET_LINK.sub(lambda found: found.group(1) or "", line)
    line = _SNIPPET_MARKS.sub("", line)
    line = _SNIPPET_HEAD.sub("", line)
    line = line.replace("|", " ")
    line = _SPACES.sub(" ", line).strip()
    return f"{head}{line}{tail}"[: limit + 2]
