"""그래프 사본에 묻기(4단계) — **Cypher 읽기만**.

사본은 설치마다 Neo4j 무료판 하나(127.0.0.1)이고 밤마다 SP 에서 통째로 다시 싣는다
(`copyexport` · `deploy/graphcopy.sh`). 「불합격 8건 이상 모델의 BOM 중 최근 설계 변경
부품의 공급사 순위」 처럼 관계 여럿을 엮는 물음을 한 문장으로 묻는 자리다 — SP 의 조건으로는
여러 번 불러야 했다(견주기 Q4 142번 · 27초 → Neo4j 0.6초).

무료판에는 역할이 없다(모든 사용자가 관리자). 그래서 **SP 가 지킨다**:

- 읽기만 — EXPLAIN 으로 질의의 종류를 먼저 보고(`r` 만), 실제로는 **읽기 거래** 안에서
  돌린다(쓰기 절은 Neo4j 가 거절한다). 프로시저는 사본 설정의 허용 목록만 뜬다 — 파일 ·
  바깥 주소를 읽는 것(`apoc.load` …)은 아예 없다. `LOAD CSV` 의 파일 주소는 사본 설정이
  끄고, 바깥 주소(사내망 · 루프백 · 메타데이터)는 사본 설정이 모두 막는다(`deploy.sh` 의
  `internal.dbms.cypher_ip_blocklist`). 여기서도 한 번 더 막는다 — **주석 · 줄바꿈 ·
  백틱 · `\\uXXXX` 로 나눠 써도 같은 말로 본다**(`_views` · `_unescaped`). 원문만 보던 때는
  `LOAD/**/CSV` 가 검사를 지나 사본이 사내 주소를 읽어 돌려줄 수 있었다(2026-12-19 점검).
  그 검사는 Cypher 5 의 어휘로 글을 읽으므로 **사본도 늘 Cypher 5 로 읽게 한다**
  (`_LANGUAGE`) — Cypher 25 의 보간 문자열(`s'…{식}…'`)은 식 안의 따옴표로 글의 끝을 달리
  읽게 해 검사를 지났다.
- 상한 — 거래 시간(`GRAPHDB_QUERY_SECONDS`), 거래 메모리(사본 설정), 줄(`GRAPHDB_ROWS`).
- 보는 범위 — 사본에는 부서 구분이 없다. 조회를 부서로 좁힌 설치에서는 **모든 부서를 보는
  사람만** 묻는다(수 · 이름이 남의 부서 객체를 드러낸다 — 밤 그래프 계산과 같은 규칙).
- 늘 「언제 실은 사본인가」(`copied_at`)를 함께 돌려준다 — SP 의 지금과 다를 수 있다.
"""

from __future__ import annotations

import math
import re
import threading
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import neo4j
from neo4j import READ_ACCESS, GraphDatabase, Query
from neo4j import exceptions as neo4j_errors
from neo4j.graph import Node, Path, Relationship

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.graph.copyexport import META_LABEL, NODE_LABEL
from app.shared.errors import AppError, Forbidden, code
from app.shared.permissions import sees_everything, unseen_reason

DATABASE = "neo4j"
#: 질의 글의 상한 — 사람이 · AI 가 쓰는 한 문장이다.
MAX_QUERY = 20_000
#: 한 번에 돌려줄 줄의 상한 — 설정(`GRAPHDB_ROWS`)이 이보다 크면 이것.
MAX_ROWS = 5_000
#: 노드 · 선의 글 속성은 앞부분만 돌려준다 — 보고서 본문이 줄마다 실리지 않게.
CLIP = 300
#: 읽기 거래 밖에서도 막는 것 — 파일 · 바깥 주소 · 다른 DB · 다른 질의를 부르는 것.
#: `USE` 는 그래프 이름 앞에서도, 괄호 앞에서도(`USE (system)` · `USE(system)`) 절이다.
_FORBIDDEN = re.compile(
    r"\bLOAD\s+CSV\b|\bUSE(?:\s+[`\w]|\s*\()|\bdbms\s*\.|"
    r"\bapoc\s*\.\s*(load|import|export|cypher|"
    r"periodic|trigger|systemdb|refactor|create|merge|lock|do|when|case|log|util|schema|"
    r"cluster|config|metrics|warmup)\b",
    re.IGNORECASE,
)
#: 주석 · 글 · 이름이 시작하는 글자 — `_uncommented` 가 그 사이의 보통 글을 한 번에 옮긴다.
_LEXEME = re.compile(r"/[/*]|['\"`]")
#: Cypher 의 줄 주석이 끝나는 자리(Neo4j 어휘 규칙 `'//' ~[\r\n]*`).
_LINE_END = re.compile(r"[\r\n]")
#: 주석의 시작 모양 — 글 · 이름과 상관없이 걷어 보는 보기(`_comments_anywhere`)에.
_COMMENT = re.compile(r"/[/*]")
#: 줄을 끝낸다고 읽힐 수 있는 글자 모두 — 넓게 걷는 보기는 줄 주석을 여기서 끊어 본다(덜 걷는
#: 쪽이 더 많이 보인다).
_ANY_LINE_END = re.compile(r"[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
#: ASCII 의 제어 글자 → 공백(`_blank` 의 빠른 길).
_ASCII_CONTROLS = str.maketrans({chr(one): " " for one in (*range(0x20), 0x7F)})
#: `\u` 뒤의 글자 번호 — 여기서는 ASCII 16진수 네 자리만 받는다(`_unescaped`).
_HEX4 = re.compile(r"[0-9A-Fa-f]{4}")
#: 앞의 `EXPLAIN` · `PROFILE` — 떼고 돌린다(여기서 늘 EXPLAIN 으로 먼저 보므로 둘이 부딪힌다).
_LEADING = re.compile(r"^\s*(EXPLAIN|PROFILE)\s+", re.IGNORECASE)
#: 사본이 질의를 읽는 판 — `run` 이 질의(EXPLAIN 과 실제 실행 모두) 앞에 붙인다. 여기의
#: 검사는 Cypher 5 의 어휘(글 · 주석 · 이름의 경계)로 읽는다. 판을 붙이지 않으면 질의 앞의
#: `CYPHER 25` 나 DB 의 기본 언어(관리자가 바꿀 수 있다)가 판을 고르고, Cypher 25 에만 있는
#: 어휘(보간 문자열 `s'…{식}…'` — 판마다 늘 수 있다)로 읽힌 글은 여기서 본 글과 갈린다.
#: 질의가 다른 판을 함께 적으면 Neo4j 가 거절한다(같은 옵션에 값이 둘이면 거절 — `_refused`).
#: Neo4j 5.26 부터 받는다.
_LANGUAGE = "CYPHER 5"
#: 판 표시를 몇 초 들고 있나 — 질의마다 묻지 않게(밤에 한 번 바뀐다).
_META_SECONDS = 60


class Unavailable(AppError):
    """사본이 없거나(이 설치에 안 깔렸다) 닿지 않는다(다시 싣는 중 · 꺼짐)."""


@dataclass
class Copy:
    copied_at: str | None = None
    sp_version: str | None = None
    nodes: int | None = None
    relationships: int | None = None


@dataclass
class Answer:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    seconds: float
    copy: Copy
    notes: list[str] = field(default_factory=list)


_lock = threading.Lock()
_driver: neo4j.Driver | None = None
_driver_key: tuple[str, str, str] | None = None
_meta: tuple[float, Copy] | None = None


def enabled() -> bool:
    return bool(get_settings().graphdb_url)


def driver() -> neo4j.Driver:
    """설정의 사본에 붙는 드라이버 하나(프로세스마다) — 설정이 바뀌면 새로."""
    global _driver, _driver_key
    settings = get_settings()
    if not settings.graphdb_url:
        raise Unavailable(
            code("GRAPH", 50),
            "이 설치에는 그래프 사본(Neo4j)이 없습니다 — 관계를 엮는 물음은 SP 의 조건 · "
            "통계로(개수 · 위 전부 · 부분 목록) 묻습니다.",
            status=503,
        )
    key = (settings.graphdb_url, settings.graphdb_user, settings.graphdb_password)
    with _lock:
        if _driver is None or _driver_key != key:
            if _driver is not None:
                _driver.close()
            _driver = GraphDatabase.driver(
                settings.graphdb_url,
                auth=(settings.graphdb_user, settings.graphdb_password),
                connection_timeout=5,
                max_connection_pool_size=20,
            )
            _driver_key = key
        return _driver


def close() -> None:
    global _driver, _driver_key, _meta
    with _lock:
        if _driver is not None:
            _driver.close()
        _driver, _driver_key, _meta = None, None, None


def require_visible(user: User) -> None:
    if not sees_everything(user):
        raise Forbidden(
            code("GRAPH", 51),
            "그래프 사본은 모든 부서의 모든 객체 · 칸을 보는 사람만 묻습니다 — 사본에는 부서 "
            "구분도 열람 제한도 없어 수 · 이름 · 값이 볼 수 없는 것을 드러냅니다"
            f"({unseen_reason(user)}).",
        )


def _bad(number: int, message: str) -> AppError:
    return AppError(code("GRAPH", number), message, status=422)


def _interpolation(text: str, quote: int) -> bool:
    """`quote` 자리의 따옴표가 Cypher 25 의 보간 문자열(`s'…{식}…'` · `S"…"`)을 여는
    모양인가 — 바로 앞이 낱말을 시작하는 `s` · `S` 다(맨 앞이거나, 그 앞 글자가 낱말 글자가
    아니다). `CONTAINS's'` 의 S 나 `1s'…'`(Neo4j 는 `1s` 를 숫자 한 토큰으로 읽는다)는 앞
    낱말에 이어져 보통 글이다. Cypher 5 에서는 늘 문법 오류(이름 바로 뒤의 글)이고,
    Cypher 25 에서는 `{ }` 안의 식이 따옴표 · 주석 모양을 품을 수 있어 여기서 읽는 글의 끝과
    사본이 읽는 끝이 갈린다."""
    if quote < 1 or text[quote - 1] not in "sS":
        return False
    if quote < 2:
        return True
    before = text[quote - 2]
    return not (before.isalnum() or before == "_")


def _interpolation_refused(text: str, quote: int) -> AppError:
    """보간 문자열을 여는 모양(`_interpolation`)의 거절. 글이 막 닫힌 바로 뒤의 `s'`
    (`'Lowe's'` · `['Macy's', 'Kohl's']`)는 거의 늘 글 안에 쓴 아포스트로피다 — 그때는 글 안의
    따옴표를 쓰는 길을 알리고 `+` 로 이으라고 하지 않는다(그 말대로 쓴 `'Lowe' + 's'` 는
    「Lowes」 를 찾아 0줄을 조용히 돌려받는다)."""
    why = (
        "따옴표 바로 앞에 s 를 붙인 모양은 Cypher 25 의 보간 문자열(`s'…{식}…'` · `S\"…\"`)"
        "이라 사용할 수 없습니다 — 사본은 Cypher 5 로 읽습니다."
    )
    # s 는 글 밖이다 — 그 바로 앞의 따옴표는 글을 닫은 것일 수밖에 없다(여는 것이면 s 와 이
    # 따옴표가 글 안에 들었다).
    if quote >= 2 and text[quote - 2] in "'\"":
        return _bad(
            52,
            "글이 닫힌 바로 뒤에 s 와 따옴표가 옵니다 — 글 안의 따옴표는 앞에 역슬래시를 붙여 "
            "씁니다(`'Lowe\\'s'`). 작은따옴표가 든 글은 큰따옴표로 감싸거나(`\"Lowe's\"`) "
            f"`$이름` 매개변수로 주어도 됩니다. {why}",
        )
    return _bad(52, f"{why} 글을 이으려면 `+` 를 사용합니다(`'a' + n.label`).")


def _uncommented(text: str) -> str:
    """주석을 걷은 질의 — Cypher 의 어휘 규칙대로 읽는다(Neo4j 는 주석을 공백으로 읽는다).

    글(작은 · 큰따옴표 — 역슬래시는 다음 한 글자를 잇는다)과 이름(백틱 — 백틱 둘은
    백틱 하나) 안의 `//` · `/*` 는 주석이 아니다. 주석은 공백 하나로, 이름은 백틱을 벗겨
    앞뒤 공백과 함께 둔다 — 백틱으로 감싼 `dbms` 를 앞 낱말에 붙여 써도 `CALL dbms .x` 로
    보이게. 글은 그대로 둔다(글 속 말이 금지어 모양이면 예전처럼 막힌다).

    **닫히지 않은 주석 · 글 · 이름은 거절한다** — 그 뒤를 어떻게 읽을지는 해석기마다 다를
    수 있어, 짐작해 보내면 여기서 본 것과 사본이 읽는 것이 갈린다. 같은 까닭으로 Cypher 25
    의 보간 문자열을 여는 모양(`_interpolation`)도 거절한다 — 사본은 Cypher 5 로
    읽지만(`_LANGUAGE`), 판을 고정하지 않은 사본에서도 첫 보간 문자열 앞까지는 두 판의 읽기가
    같다."""
    out: list[str] = []
    at, end = 0, len(text)
    while (found := _LEXEME.search(text, at)) is not None:
        start = found.start()
        out.append(text[at:start])
        mark = found.group(0)
        if mark == "//":
            stop = _LINE_END.search(text, start)
            at = stop.start() if stop is not None else end
            out.append(" ")
        elif mark == "/*":
            close = text.find("*/", start + 2)
            if close < 0:
                raise _bad(52, "주석(`/*`)이 닫히지 않았습니다 — `*/` 로 닫습니다.")
            at = close + 2
            out.append(" ")
        elif mark == "`":
            parts: list[str] = []
            step = start + 1
            close = text.find("`", step)
            while close >= 0 and text.startswith("`", close + 1):
                parts.append(text[step : close + 1])  # `` → ` 하나
                step = close + 2
                close = text.find("`", step)
            if close < 0:
                raise _bad(52, "이름의 따옴표(`)가 닫히지 않았습니다.")
            parts.append(text[step:close])
            at = close + 1
            out.append(f" {''.join(parts)} ")
        else:
            if _interpolation(text, start):
                raise _interpolation_refused(text, start)
            step = start + 1
            while step < end and text[step] != mark:
                step += 2 if text[step] == "\\" else 1
            if step >= end:
                raise _bad(52, f"글의 따옴표({mark})가 닫히지 않았습니다.")
            at = step + 1
            out.append(text[start:at])
    out.append(text[at:])
    return "".join(out)


def _comments_anywhere(text: str) -> str:
    """글 · 이름과 **상관없이** 주석 모양을 모두 걷은 것 — 글을 가르는 해석이 Neo4j 와 한
    글자라도 어긋나 주석을 못 걷은 채로 보는 일이 없게 하는 둘째 그물이다(걷는 것이 늘어
    막힘만 는다). 줄 주석은 줄을 끝낸다고 읽힐 수 있는 어느 글자에서나 끊는다
    (`_ANY_LINE_END`). 닫히지 않은 `/*` 는 그대로 둔다. 한 번 훑는다 — 주석 모양이 수천
    개인 글에서도 길이에 비례한다."""
    out: list[str] = []
    at, end = 0, len(text)
    closed = True  # 뒤에 `*/` 가 아직 있을 수 있나 — 없으면 다시 찾지 않는다.
    while (found := _COMMENT.search(text, at)) is not None:
        start = found.start()
        out.append(text[at:start])
        if found.group(0) == "//":
            stop = _ANY_LINE_END.search(text, start)
            at = stop.start() if stop is not None else end
            out.append(" ")
            continue
        close = text.find("*/", start + 2) if closed else -1
        if close < 0:
            closed = False
            out.append("/*")
            at = start + 2
            continue
        at = close + 2
        out.append(" ")
    out.append(text[at:])
    return "".join(out)


def _blank(text: str) -> str:
    """띄어쓰기로 읽힐 수 있는 글자(제어 · 서식 — 폭 없는 공백 · 모든 공백 · 줄 · 문단 구분)를
    보통 공백으로 — `\\s` 가 모르는 글자(U+180E · U+200B …)로 낱말 사이를 띄워도 이어 읽게."""
    if text.isascii():
        return text.translate(_ASCII_CONTROLS)
    return "".join(" " if unicodedata.category(one)[0] in "CZ" else one for one in text)


def _unescaped(text: str) -> str:
    """사본이 읽는 글 — Neo4j 는 어휘 분석 **전에** 질의 전체(글 · 주석 · 이름 안도)의
    `\\uXXXX` 를 그 글자로 바꾼다(2026.10.1 의 `UnicodeEscapeReplacementReader` — Cypher 5 ·
    25 모두). 그래서 `\\u004cOAD CSV` 는 `LOAD CSV` 이고, `\\u0027` 은 글을 닫는다. 그 규칙을
    그대로 따른다 — 앞 글자가 이스케이프된 역슬래시면(`\\\\u…`) 그대로 두고, 바꿔 넣은 글자는
    역슬래시여도 다음 글자를 잇지 않으며, 바꿔 넣은 UTF-16 두 짝은 한 글자다.

    Neo4j(자바 `Integer.parseInt`)는 부호(`\\u+04c` 가 `L`) · 전각 숫자 · 끝의 모자란 자리도
    받지만, 여기서는 ASCII 16진수 네 자리만 받고 나머지는 거절한다 — 읽는 법이 갈릴 수 있는
    글을 짐작해 보내지 않는다(Neo4j 도 16진수가 아닌 `\\u…` 는 거절한다)."""
    at = text.find("\\u")
    if at < 0:
        return text
    out: list[str] = []
    done = 0
    while at >= 0:
        run = at
        while run > done and text[run - 1] == "\\":
            run -= 1
        if (at - run) % 2:  # 이 역슬래시는 앞의 역슬래시가 이스케이프한 글자다(`\\u…`).
            at = text.find("\\u", at + 1)
            continue
        digits = text[at + 2 : at + 6]
        if not _HEX4.fullmatch(digits):
            raise _bad(
                52,
                "`\\u` 뒤에는 16진수 네 자리가 와야 합니다(`\\u0041` 처럼) — 사본은 질의 "
                "어디서나(글 · 주석 안에서도) `\\u` 를 글자 번호로 읽습니다. 역슬래시 글자는 "
                "`\\\\` 로 씁니다.",
            )
        out.append(text[done:at])
        out.append(chr(int(digits, 16)))
        done = at + 6
        at = text.find("\\u", done)
    out.append(text[done:])
    read = "".join(out)  # 바꿔 넣은 UTF-16 두 짝(이모지 등)은 Neo4j 처럼 한 글자로 읽는다.
    return read.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def _views(text: str) -> Iterator[str]:
    """금지어를 찾아볼 세 가지 모습 — 원문(주석 안의 금지어도 막는다 — 주석의 끝을 달리 읽어도
    새지 않게), 주석을 걷은 것(`_uncommented`), 글 · 이름과 상관없이 주석 모양을 모두 걷은 것
    (`_comments_anywhere`, 백틱도 공백으로). 하나라도 걸리면 막는다. `check` 는 원문과
    사본이 읽는 글(`_unescaped`) 모두에 건다."""
    yield _blank(text)
    yield _blank(_uncommented(text))
    yield _blank(_comments_anywhere(text).replace("`", " "))


def check(query: str) -> str:
    """질의 글 — 비었거나 · 너무 길거나 · 막는 것을 부르면 거절. 끝의 `;` 와 앞의
    `EXPLAIN` · `PROFILE` 은 뗀다. 보내는 글은 받은 그대로다 — 주석을 걷고 `\\uXXXX` 를
    푸는 것은 검사할 때뿐이다(`_views` · `_unescaped`)."""
    text = _LEADING.sub("", query.strip().rstrip(";").strip()).strip()
    if not text:
        raise _bad(52, "질의가 비었습니다.")
    if len(text) > MAX_QUERY:
        raise _bad(52, f"질의가 {MAX_QUERY:,}자를 넘습니다 — 나눠 묻습니다.")
    # 사본이 읽는 글 — 원문의 `;` 는 그대로 남고, 글자 번호(u003b)로 쓴 것도 `;` 다.
    read = _unescaped(text)
    if ";" in read:
        raise _bad(52, "한 번에 한 문장만 묻습니다(`;` 로 잇지 않는다).")
    for one in (text,) if read == text else (text, read):
        for view in _views(one):
            found = _FORBIDDEN.search(view)
            if not found:
                continue
            word = " ".join(found.group(0).split())
            # 속성 이름 use(`n.use AS u`)도 USE 절 모양이다 — 막되 길을 적는다.
            hint = (
                " 속성 이름이 use 면 `n['use']` 로 씁니다(`n.use` 뒤에 낱말이 오면 USE 절로 "
                "읽힙니다)."
                if word[:3].casefold() == "use" and not word.endswith("(")
                else ""
            )
            raise _bad(
                53,
                f"그래프 사본에서는 「{word}」 를 못 씁니다 — 읽기 질의(MATCH · RETURN · "
                "경로 · 집계)와 허용된 읽기 프로시저(apoc.path · apoc.coll …)만. 주석 · "
                f"줄바꿈 · 백틱(`) · `\\uXXXX` 로 나눠 써도 같은 말로 봅니다.{hint}",
            )
    return text


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > CLIP:
        return value[:CLIP] + "…"
    return value


def _node(one: Node) -> dict[str, Any]:
    labels = sorted(label for label in one.labels if label != NODE_LABEL)
    props = {
        key: _value(item)
        for key, item in one.items()
        if key not in ("id", "key", "label", "status", "ws")
    }
    return {
        "_node": True,
        "id": one.get("id"),
        "type": labels[0] if labels else None,
        "key": one.get("key"),
        "label": one.get("label"),
        **({"props": props} if props else {}),
    }


def _value(value: Any) -> Any:
    """Neo4j 값 → JSON — 노드는 SP 의 id · 타입 · 식별자 · 이름, 선은 종류 · 두 끝 · 칸."""
    if isinstance(value, Node):
        return _node(value)
    if isinstance(value, Relationship):
        start, end = value.start_node, value.end_node
        props = {key: _value(item) for key, item in value.items()}
        return {
            "_rel": value.type,
            "start": start.get("id") if start is not None else None,
            "end": end.get("id") if end is not None else None,
            **({"props": props} if props else {}),
        }
    if isinstance(value, Path):
        return {
            "_path": True,
            "nodes": [_node(one) for one in value.nodes],
            "rels": [_value(one) for one in value.relationships],
        }
    if isinstance(value, list | tuple):
        return [_value(one) for one in value]
    if isinstance(value, dict):
        return {str(key): _value(item) for key, item in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, bool | int | float | str) or value is None:
        return _clip(value)
    iso = getattr(value, "iso_format", None)
    return iso() if callable(iso) else str(value)


def limits() -> tuple[int, int]:
    """(시간 상한 초, 줄 상한)."""
    settings = get_settings()
    return max(1, settings.graphdb_query_seconds), max(1, min(settings.graphdb_rows, MAX_ROWS))


def copy_info(*, fresh: bool = False) -> Copy:
    """사본의 판 표시(`_SPCopy`) — 언제 실었나. 닿지 않으면 `Unavailable`."""
    global _meta
    now = time.monotonic()
    if not fresh and _meta is not None and now - _meta[0] < _META_SECONDS:
        return _meta[1]
    query = Query(f"MATCH (m:{META_LABEL}) RETURN m LIMIT 1", timeout=5)
    try:
        with driver().session(database=DATABASE, default_access_mode=READ_ACCESS) as session:
            record = session.run(query).single()
    except (neo4j_errors.Neo4jError, neo4j_errors.DriverError, OSError) as caught:
        raise _unavailable(caught) from caught
    meta = record["m"] if record is not None else None
    found = Copy(
        copied_at=meta.get("copied_at") if meta is not None else None,
        sp_version=meta.get("sp_version") if meta is not None else None,
        nodes=meta.get("nodes") if meta is not None else None,
        relationships=meta.get("relationships") if meta is not None else None,
    )
    _meta = (now, found)
    return found


def _unavailable(caught: Exception) -> Unavailable:
    return Unavailable(
        code("GRAPH", 54),
        "그래프 사본에 닿지 않습니다 — 밤에 다시 싣는 중(새벽 몇 분)이거나 서비스가 꺼져 "
        "있습니다. 잠시 뒤 다시 묻거나 SP 의 조건 · 통계로 묻습니다. "
        f"({type(caught).__name__})",
        status=503,
    )


def _refused(caught: neo4j_errors.Neo4jError) -> AppError:
    """Neo4j 의 오류 → 사람이 고칠 수 있는 말."""
    found = caught.code or ""
    message = (caught.message or "").strip().splitlines()
    first = message[0][:500] if message else ""
    if "TransactionTimedOut" in found or "Terminated" in found:
        seconds, _rows = limits()
        return AppError(
            code("GRAPH", 55),
            f"질의가 {seconds}초 안에 끝나지 않았습니다 — 출발점을 좁히거나(`MATCH (m:타입 "
            "{key: …})`) 걸음 수 상한(`*1..6`)을 둡니다.",
            status=504,
        )
    if "MemoryPoolOutOfMemory" in found or "OutOfMemory" in found:
        return _bad(
            56,
            "질의가 거래 메모리 상한을 넘었습니다 — 중간 결과를 줄입니다(먼저 좁히고 · "
            "`DISTINCT` · 집계로).",
        )
    if "AccessMode" in found or "Forbidden" in found:
        return _bad(53, "그래프 사본은 읽기만 됩니다(쓰기 · 고치기는 SP 에서).")
    if "ArgumentError" in found and "cypher version" in first.casefold():
        # `run` 이 붙인 `CYPHER 5` 와 질의가 적은 다른 판이 부딪혔다 — 질의는 판을 하나만
        # 적었다.
        return _bad(
            52,
            "사본은 늘 Cypher 5 로 읽습니다 — 질의 앞의 판 선택(`CYPHER 25` 등)을 제외하고 "
            "묻습니다.",
        )
    return _bad(57, f"Cypher 오류: {first} [{found}]")


def run(
    query: str, params: dict[str, Any] | None = None, *, limit: int | None = None
) -> Answer:
    """읽기 질의 하나. 줄은 `limit`(설정 상한 안)까지 — 넘으면 `truncated`. 사본에는 검사를
    지난 글 앞에 판(`_LANGUAGE`)을 붙여 보낸다 — 검사가 읽은 어휘로 사본도 읽게."""
    text = check(query)
    seconds, cap = limits()
    wanted = max(1, min(limit or cap, cap))
    started = time.monotonic()
    copy = copy_info()
    notes: list[str] = []
    rows: list[list[Any]] = []
    columns: list[str] = []
    truncated = False
    try:
        with driver().session(
            database=DATABASE,
            default_access_mode=READ_ACCESS,
            fetch_size=min(wanted + 1, 1000),
        ) as session:
            explained = Query(f"{_LANGUAGE} EXPLAIN {text}", timeout=seconds)
            plan = session.run(explained, params or {}).consume()
            if plan.query_type != "r":
                raise _bad(
                    53,
                    "그래프 사본은 읽기만 됩니다 — 이 질의는 "
                    f"「{plan.query_type}」(쓰기 · 정의)입니다. 고치기는 SP 에서.",
                )
            for one in plan.summary_notifications or []:
                if str(one.severity_level) == "NotificationSeverity.WARNING":
                    notes.append(f"{one.title}: {one.description}"[:300])
            with session.begin_transaction(timeout=seconds) as tx:
                result = tx.run(f"{_LANGUAGE} {text}", params or {})
                columns = list(result.keys())
                for record in result:
                    if len(rows) >= wanted:
                        truncated = True
                        break
                    rows.append([_value(item) for item in record.values()])
                tx.rollback()
    except AppError:
        raise
    except neo4j_errors.ServiceUnavailable as caught:
        raise _unavailable(caught) from caught
    except neo4j_errors.Neo4jError as caught:
        raise _refused(caught) from caught
    except (neo4j_errors.DriverError, OSError) as caught:
        raise _unavailable(caught) from caught
    return Answer(
        columns=columns,
        rows=rows,
        truncated=truncated,
        seconds=round(time.monotonic() - started, 3),
        copy=copy,
        notes=notes,
    )


def build_indexes(labels: list[str], *, wait_seconds: int = 900) -> int:
    """밤에 새로 실은 사본에 색인을 세운다 — 타입 라벨마다 `id` · `key`, 그리고 `Obj(id)`.
    `neo4j-admin import` 는 색인을 안 만든다. **배포의 싣기(`graphcopy.sh`)만 부른다** — 쓰기
    거래다(질의 경로는 읽기만)."""
    made = 0
    with driver().session(database=DATABASE) as session:
        targets = [NODE_LABEL, *labels]
        for label in targets:
            for prop in ("id", "key") if label != NODE_LABEL else ("id",):
                name = f"sp_{label}_{prop}"
                session.run(
                    f"CREATE INDEX `{name}` IF NOT EXISTS FOR (n:`{label}`) ON (n.`{prop}`)"
                ).consume()
                made += 1
        session.run("CALL db.awaitIndexes($s)", {"s": wait_seconds}).consume()
    return made
