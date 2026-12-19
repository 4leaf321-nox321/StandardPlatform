"""뜻으로 찾기의 문서 조각(ADR 0054 · 0056) — 본문을 제목으로 나누고 링크 · 그림 표시를 글로
바꾸는 정규식이 본문 길이만큼만 걸린다.

문서 속 이름의 링크 식(C2)과 같은 결함이 이 길에도 남아 있었다. `[` 나 `![` 만 잔뜩 든 줄,
글 뒤에 긴 빈칸과 글자가 또 있는 제목 줄에서 글자 수의 제곱(제목은 세제곱)만큼 걸렸다. 그래서
뜻으로 찾기의 대상 타입이 정해진 설치에서는 문서 하나로 워커(뜻 계산)가 수십 분 섰다. 검색의
리랭커가 읽는 글(`piece_texts`)도 같은 길로 지어 요청 하나가 그만큼 붙잡혔다. 보통 본문의
결과는 그대로다.
"""

from __future__ import annotations

import time

from app.modules.files import photomarks
from app.modules.objects.models import ObjectInstance
from app.modules.semantic import services

PHOTO = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def test_괄호와_빈칸만_잔뜩_든_줄도_본문_길이만큼만_걸린다() -> None:
    """크게 돌리지 않는다 — 그때 식으로는 이 넷이 합쳐 8초 남짓이었다(`[` 2만 자 1.2초 · `[](`
    2만 번 0.5초 · `![` 2만 번 3.2초 · 제목 뒤 빈칸 1,500개 3초 남짓). 지금 식으로는 몇
    밀리초다."""
    started = time.perf_counter()
    assert services.plain_heading("[" * 20_000) == "[" * 20_000
    assert services.plain_heading("[](" * 20_000) == "[](" * 20_000
    assert photomarks.readable("![" * 20_000) == "![" * 20_000
    found = services.sections("# 제목" + " " * 1_500 + "끝\n본문")
    assert [(one.heading, one.text) for one in found] == [("제목 끝", "본문")]
    assert time.perf_counter() - started < 0.5


def test_문서_하나의_조각도_본문_길이만큼만_걸린다() -> None:
    """워커가 실제로 타는 길(`document_pieces` — 제목으로 나누고, 그림 표시를 글로 바꾸고,
    길면 자른다) 그대로 — 그때는 이 본문 하나로 몇 초가 걸렸다."""
    body = "# " + "[" * 20_000 + "\n\n" + "![" * 20_000 + "\n\n## 결과\n\n찍힘 없음"
    started = time.perf_counter()
    pieces = services.document_pieces(ObjectInstance(label="백서"), "body", body)
    assert time.perf_counter() - started < 0.5
    assert pieces[-1].heading.endswith("결과") and pieces[-1].text.endswith("찍힘 없음")


def test_보통_본문의_제목과_그림은_전과_같고_짝_없는_괄호는_글자다() -> None:
    """링크 · 그림의 글 칸에서 `[` 를 뺀 것이 바꾸는 것은 짝 없는 `[` 가 든 줄뿐이다 — 그것은
    마크다운에서도(화면의 제목 글자도) 안쪽의 링크 · 그림만 링크 · 그림이다. 제목 끝의 닫는
    `#` · 빈칸을 정규식 대신 떼도 결과는 같다."""
    (section,) = services.sections("## 3.1 모서리 [찍힘](/o/x/y) ##  \n찍힘 글")
    assert (section.heading, section.anchor) == ("3.1 모서리 찍힘", "3-1-모서리-찍힘")
    assert services.sections("# #\n글")[0].heading == ""
    assert services.sections("# a#b ## \t\n글")[0].heading == "a#b"
    assert services.plain_heading("[메모 [찍힘](/o/x/y)") == "[메모 찍힘"
    assert services.plain_heading("![단면](https://e/1.png) 보기") == "단면 보기"

    assert photomarks.readable(f"앞 ![하우징 단면](photo:{PHOTO}?w=60) 뒤") == (
        "앞 그림: 하우징 단면 뒤"
    )
    assert photomarks.readable(f"![![하우징](photo:{PHOTO})") == "![그림: 하우징"
    assert photomarks.readable(f"글 ![](photo:{PHOTO}) 글") == "글  글"
