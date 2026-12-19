"""데이터 소스의 파일 받기는 **받는 바이트와 만드는 행에 상한이 있다**(2026-12-19 점검 D7).

예전에는 파일 전체를 받아(`response.content` · `read_bytes()`) 모든 행을 만든 뒤에야 5만 행
상한으로 잘랐다 — 원천의 내보내기가 200만 행(약 200MB)으로 커지면 동기화는 GB 단위 메모리를 쓴
끝에 「끊었습니다」 로 아무것도 넣지 않았고, 앞 5행만 보여 주는 「미리 보기」 도 웹
프로세스에서 파일 전체를 받아 풀었다(15MB · 10만 행 CSV 에 157MB). 받는 크기의 상한도 없었다.
"""

from __future__ import annotations

import csv
import io
import json
import tracemalloc
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from openpyxl import Workbook

from app.config import get_settings
from app.modules.datasources import fetchers, odata, retry
from app.shared.errors import AppError, code

TOO_BIG = code("DATASOURCES", 68)
NO_AUTH = odata.Auth()
HEADER = "key,label,재질\n"


def _line(number: int) -> str:
    return f"P-{number:06d},볼트 {number},스틸\n"


class Served:
    """한 줄씩 흘려 주는 CSV — 몇 줄을 내줬는지 센다."""

    def __init__(self, rows: int) -> None:
        self.rows = rows
        self.given = 0

    def body(self) -> Iterator[bytes]:
        yield HEADER.encode()
        for number in range(self.rows):
            self.given += 1
            yield _line(number).encode()


def _from_url(
    answer: Callable[[httpx.Request], httpx.Response], *, max_rows: int, name: str = "a.csv"
) -> odata.Fetched:
    return fetchers.fetch_file(
        location=f"https://erp.local/export/{name}",
        options={},
        auth=NO_AUTH,
        max_rows=max_rows,
        transport=httpx.MockTransport(answer),
    )


def test_URL_의_CSV_는_상한보다_한_행_더_받은_곳에서_멈춘다() -> None:
    """미리 보기(앞 5행)가 20만 행 파일 전부를 받지 않는다 — 흘려 받다가 멈춘다."""
    served = Served(200_000)
    got = _from_url(lambda request: httpx.Response(200, content=served.body()), max_rows=5)
    assert got.rows == [
        {"key": f"P-{n:06d}", "label": f"볼트 {n}", "재질": "스틸"} for n in range(5)
    ]
    assert got.truncated is True
    # 한 조각(64KB)을 미리 당길 뿐이다 — 예전에는 20만 줄을 다 받았다.
    assert served.given < 10_000, served.given


def test_로컬_CSV_도_앞_몇_행만_읽어_메모리가_파일_크기에_닿지_않는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "datasource_dir", tmp_path)
    path = tmp_path / "big.csv"
    with path.open("w", encoding="utf-8") as handle:
        handle.write(HEADER)
        handle.writelines(_line(number) for number in range(200_000))
    size = path.stat().st_size

    tracemalloc.start()
    try:
        got = fetchers.fetch_file(
            location="big.csv", options={}, auth=NO_AUTH, max_rows=5, transport=None
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [row["key"] for row in got.rows] == [f"P-{n:06d}" for n in range(5)]
    assert got.truncated is True
    # 예전에는 파일 전체(바이트 · 글 · 20만 행)를 메모리에 올렸다 — 파일 크기의 몇 배.
    assert peak < size // 4, (peak, size)


def test_밝힌_크기가_상한보다_크면_몸통을_받지_않는다(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "datasource_file_max_bytes", 10_000)
    served = Served(3_000)

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "60000"}, content=served.body())

    with pytest.raises(AppError) as caught:
        _from_url(answer, max_rows=5)
    assert caught.value.code == TOO_BIG
    assert served.given == 0  # 몸통은 한 줄도 받지 않았다
    said = caught.value.message
    assert said.startswith("파일(58.6KB)이 받는 상한(9.8KB)보다 커서 읽지 않았습니다")
    assert "DATASOURCE_FILE_MAX_BYTES" in said
    assert caught.value.details == {"limit_bytes": 10_000, "size_bytes": 60_000}
    # 다시 해도 같으므로 사람 몫(주소 · 응답 오류)이다 — 짧은 간격으로 다시 넣지 않는다.
    assert retry.failure_kind(caught.value) == retry.SOURCE


def test_크기를_밝히지_않은_JSON_은_받다가_상한에서_멈춘다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JSON 은 통째로 풀어야 해서 받는 크기의 상한이 곧 그 메모리의 상한이다."""
    monkeypatch.setattr(get_settings(), "datasource_file_max_bytes", 50_000)
    given = 0
    piece = b'{"key": "P-1", "label": "' + b"x" * 1_000 + b'"},'

    def body() -> Iterator[bytes]:
        nonlocal given
        yield b'{"rows": ['
        for _ in range(1_000):  # 약 1MB
            given += 1
            yield piece
        yield b'{"key": "P-2"}]}'

    with pytest.raises(AppError) as caught:
        _from_url(
            lambda request: httpx.Response(200, content=body()), max_rows=5, name="a.json"
        )
    assert caught.value.code == TOO_BIG
    assert "48.8KB)을 넘어 읽다가 멈췄습니다" in caught.value.message
    assert caught.value.details == {"limit_bytes": 50_000, "size_bytes": None}
    assert given < 200, given  # 상한(50KB)과 한 조각(64KB) 언저리에서 멈췄다


def test_로컬_파일이_상한보다_크면_읽지_않는다(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "datasource_dir", tmp_path)
    monkeypatch.setattr(get_settings(), "datasource_file_max_bytes", 1_000)
    rows = [{"key": f"P-{n}", "label": f"볼트 {n}"} for n in range(200)]
    (tmp_path / "rows.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")

    def fetch() -> odata.Fetched:
        return fetchers.fetch_file(
            location="rows.json", options={}, auth=NO_AUTH, max_rows=5, transport=None
        )

    with pytest.raises(AppError) as caught:
        fetch()
    assert caught.value.code == TOO_BIG
    # 0 이면 안 본다.
    monkeypatch.setattr(get_settings(), "datasource_file_max_bytes", 0)
    assert len(fetch().rows) == 5


def _rows_as(fmt: str, count: int) -> bytes:
    rows = [{"key": f"P-{n}", "label": f"볼트 {n}"} for n in range(count)]
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False).encode()
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=["key", "label"])
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue().encode()
    book = Workbook()
    sheet = book.active
    sheet.append(["key", "label"])
    for one in rows:
        sheet.append([one["key"], one["label"]])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "json"])
def test_상한보다_한_행_더_읽은_곳에서_멈춘다(fmt: str) -> None:
    """끊겼는지 알 만큼만 — 나머지 행은 만들지 않는다."""
    got = fetchers.parse_file(_rows_as(fmt, 300), fmt=fmt, max_rows=5)
    assert [row["key"] for row in got] == [f"P-{n}" for n in range(6)]
    # 상한을 안 주면 전부(일괄 입력과 같은 규칙).
    assert len(fetchers.parse_file(_rows_as(fmt, 300), fmt=fmt)) == 300


def test_UTF8_로_못_풀면_처음부터_CP949_로_다시_받는다() -> None:
    """한국어 엑셀의 「CSV (쉼표로 분리)」 — 흘려 풀다가 UTF-8 이 아닌 곳을 만나면(뒤쪽이어도)
    처음부터 CP949 로 다시 받는다. 파일 전체를 한 번에 풀던 때와 같은 결과다."""
    text = "key,label\n" + "".join(f"P-{n},bolt\n" for n in range(5_000)) + "P-X,볼트\n"
    raw = text.encode("cp949")
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=raw)

    got = _from_url(answer, max_rows=odata.MAX_ROWS)
    assert len(got.rows) == 5_001 and got.truncated is False
    assert got.rows[-1] == {"key": "P-X", "label": "볼트"}
    assert len(asked) == 2  # UTF-8 로 풀다 막힌 뒤 처음부터 한 번 더


def test_몸통을_받다_끊기면_처음부터_다시_받는다(_retry_without_waiting: list[float]) -> None:
    """흘려 받기로 바꾸며 잃지 않는다 — 몸통을 받다 끊긴 것도 짧게 물러나 처음부터 다시."""
    attempts: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        first = len(attempts) == 1

        def body() -> Iterator[bytes]:
            yield b"key,label\nP-1,a\n"
            if first:
                raise httpx.ReadError("끊김", request=request)
            yield b"P-2,b\n"

        return httpx.Response(200, content=body())

    got = _from_url(answer, max_rows=10)
    assert [row["key"] for row in got.rows] == ["P-1", "P-2"]
    assert len(attempts) == 2 and _retry_without_waiting == [2.0]


def test_오류_응답은_앞부분만_읽어_문구에_싣는다() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="없는 파일 " * 100_000)

    with pytest.raises(AppError) as caught:
        _from_url(answer, max_rows=5)
    assert caught.value.code == code("DATASOURCES", 12)
    assert caught.value.message.startswith("HTTP 404: 없는 파일")
    assert caught.value.details == {"upstream_status": 404}
