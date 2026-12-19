"""이관 꾸러미(`sp-migration/1`, ADR 0104)의 **모양** — zip 하나를 흘려 쓰고 흘려 읽는다.

    manifest.json             형식 · 원천 · 고른 묶음 · 절마다 건수 · 항목마다 sha256 · 크기
                              · 내보내기의 경고 · 꾸러미 타입의 열람 제한(타입 · 종류 · 칸)
    definitions.json          정의 — 정의 가져오기(`ontology/import`)와 같은 모양
    workspaces.json           객체가 쓰는 소유 부서의 slug · 이름
    objects/<타입>-NNNN.jsonl  객체 한 줄 하나(참조 칸은 상대의 id)
    relations/NNNN.jsonl      관계 한 줄 하나
    documents/NNNN.jsonl      문서 칸의 지금 본문(지난 판 없음)
    attachments.jsonl         첨부 — id · 주인 · 원래 이름 · 종류 · 크기 · sha256
    files/<sha256>            첨부 파일 본체(같은 내용은 한 번)
    extras/metrics.json       (고르면) 지표 정의
    extras/slides.json        (고르면) 장표 틀 · 장표

**통째로 메모리에 올리지 않는다.** 줄 파일은 `LINES_PER_FILE` 줄마다 나누고, 읽을 때도 한 줄씩
푼다 — 묶음 내보내기는 봉투를 통째로 메모리에서 만들어 200만 줄에서 워커가 10GB 를 넘겨
죽었다(2026-11-06). 목록(`manifest.json`)은 **맨 끝에** 쓴다 — 항목마다의 sha256 · 건수를
다 쓴 뒤에야 안다(zip 은 항목의 차례를 묻지 않는다).

**올라온 꾸러미를 믿지 않는다** — 목록 · 정의는 상한까지만 읽고, 줄 하나에도 상한을 두고,
항목의 sha256 을 읽으면서 맞춘다(다르면 깨진 꾸러미). 파일 항목의 이름은 sha256 꼴만 받는다.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, BinaryIO, cast

from app.modules.ontology.models import VIEW_RESTRICTION_KINDS
from app.shared.errors import Conflict, code

FORMAT = "sp-migration/1"
MANIFEST = "manifest.json"
DEFINITIONS = "definitions.json"
WORKSPACES = "workspaces.json"
ATTACHMENTS = "attachments.jsonl"
METRICS = "extras/metrics.json"
SLIDES = "extras/slides.json"
OBJECTS_DIR = "objects/"
RELATIONS_DIR = "relations/"
DOCUMENTS_DIR = "documents/"
FILES_DIR = "files/"
#: 고를 수 있는 덧붙임 — 지표 정의 · 장표(틀과 장표).
EXTRAS = ("metrics", "slides")

#: 줄 파일 하나의 줄 수 — 넘으면 다음 파일(`-0002`)로. 파일 하나가 깨져도 그 조각만 다시 본다.
LINES_PER_FILE = 20_000
#: 목록 · 부서 · 덧붙임(JSON 한 덩어리)의 상한 — 항목마다 sha256 이 붙어 첨부 10만 개면 목록이
#: 10MB 남짓이다.
JSON_MAX_BYTES = 64 * 1024 * 1024
#: 정의의 상한 — 타입 수백 · 속성 수천이어도 수 MB 다.
DEFINITIONS_MAX_BYTES = 64 * 1024 * 1024
#: 줄 하나의 상한 — 문서 본문 상한(100만 자, UTF-8 최대 4MB)에 속성 · 별칭을 더해도 넉넉하다.
LINE_MAX_BYTES = 16 * 1024 * 1024
#: 목록의 내보내기 경고 · 열람 제한을 읽는 상한(올라온 꾸러미를 믿지 않는다) — 경고는 줄 수 ·
#: 줄 길이, 열람 제한은 규칙 수와 칸마다의 길이(`ontology.schemas.ViewRestrictionIn` 과 같다).
WARNINGS_MAX = 200
WARNING_MAX_CHARS = 2_000
RESTRICTIONS_MAX = 2_000
#: 파일 항목의 이름 — `files/<sha256>` 꼴만.
SHA256 = re.compile(r"^[0-9a-f]{64}$")
#: 줄 파일의 이름 조각(타입 slug)에 쓸 수 있는 글자.
_SAFE = re.compile(r"[^a-z0-9_]+")


def damaged(message: str) -> Conflict:
    """깨진 · 모르는 꾸러미 — 계획 작업이 이 말로 실패한다(아무것도 안 바꾼다)."""
    return Conflict(code("MIGRATION", 1), f"이관 꾸러미를 읽을 수 없습니다: {message}")


def too_large_part(name: str, size: int, limit: int) -> Conflict:
    """꾸러미의 한 덩어리(목록 · 정의 · 덧붙임)가 읽는 쪽 상한을 넘는다 — 내보내기를
    거절한다."""
    return Conflict(
        code("MIGRATION", 15),
        f"꾸러미의 {name} 이(가) 너무 큽니다({size // 1024 // 1024:,}MB — 한 덩어리는 "
        f"{limit // 1024 // 1024:,}MB 까지) — 묶음을 나눠 내보내세요(첨부가 많으면 목록이 "
        "커집니다).",
        details={"part": name, "size_bytes": size, "max_bytes": limit},
    )


class _Limited(io.RawIOBase):
    """zip 항목을 **밝힌 크기까지만** 푼다 — 머리가 거짓이거나 폭탄이면 넘는 순간 멈춘다."""

    def __init__(self, source: IO[bytes], limit: int, name: str) -> None:
        self.source = source
        self.limit = limit
        self.name = name
        self.seen = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        want = (
            self.limit - self.seen + 1 if size < 0 else min(size, self.limit - self.seen + 1)
        )
        chunk = self.source.read(max(want, 0))
        self.seen += len(chunk)
        if self.seen > self.limit:
            raise damaged(f"{self.name} 이(가) 밝힌 크기({self.limit:,}바이트)보다 큽니다")
        return chunk

    def close(self) -> None:
        self.source.close()
        super().close()


# --- 쓰기 ---------------------------------------------------------------------------


class _Hashing(io.RawIOBase):
    """zip 항목에 쓰면서 sha256 · 크기를 센다."""

    def __init__(self, target: IO[bytes]) -> None:
        self.target = target
        self.digest = hashlib.sha256()
        self.size = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        chunk = bytes(data)
        self.digest.update(chunk)
        self.size += len(chunk)
        self.target.write(chunk)
        return len(chunk)


class Writer:
    """꾸러미 하나를 디스크에 흘려 쓴다 — 항목은 **하나씩 차례로**(zip 은 쓰는 손잡이를 둘 열지
    못한다). `limit` 를 주면 쓴 크기가 그것을 넘는 순간 `on_too_big` 을 부른다(디스크를
    지킨다)."""

    def __init__(
        self,
        path: Path,
        *,
        limit: int | None = None,
        on_too_big: Callable[[int, int], Exception] | None = None,
    ) -> None:
        self.path = path
        self.zip = zipfile.ZipFile(
            path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
        )
        self.entries: dict[str, dict[str, Any]] = {}
        self.limit = limit
        self.on_too_big = on_too_big

    def _check(self) -> None:
        if self.limit is None or self.zip.fp is None:
            return
        size = self.zip.fp.tell()
        if size > self.limit and self.on_too_big is not None:
            raise self.on_too_big(size, self.limit)

    def _open(self, name: str, *, stored: bool = False) -> tuple[IO[bytes], _Hashing]:
        info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
        handle = self.zip.open(info, "w", force_zip64=True)
        return handle, _Hashing(handle)

    def _done(self, name: str, hashing: _Hashing, extra: dict[str, Any] | None = None) -> None:
        self.entries[name] = {
            "sha256": hashing.digest.hexdigest(),
            "bytes": hashing.size,
            **(extra or {}),
        }
        self._check()

    def write_json(self, name: str, value: Any, *, limit: int = JSON_MAX_BYTES) -> None:
        """JSON 한 덩어리 — **읽는 쪽의 상한(`limit`)을 넘으면 쓰지 않고 거절한다.** 넘는 것을
        써 두면 받는 쪽이 「너무 큽니다」 로 통째로 못 읽는다(내보낸 뒤에야 안다)."""
        data = json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        if len(data) > limit:
            raise too_large_part(name, len(data), limit)
        handle, hashing = self._open(name)
        with handle:
            hashing.write(data)
        self._done(name, hashing)

    def write_stream(self, name: str, source: BinaryIO) -> int:
        """파일 본체 — 이미 압축된 것이 많아(PDF · 그림) 압축하지 않고 담는다."""
        handle, hashing = self._open(name, stored=True)
        with handle:
            while chunk := source.read(1024 * 1024):
                hashing.write(chunk)
        self._done(name, hashing)
        return hashing.size

    def lines(self, prefix: str, *, single: str | None = None) -> Lines:
        return Lines(self, prefix, single=single)

    def close(self, manifest: dict[str, Any]) -> None:
        """목록을 **맨 끝에** 쓰고 닫는다 — 항목마다의 sha256 이 이제 다 있다."""
        body = {**manifest, "entries": self.entries}
        data = json.dumps(body, ensure_ascii=False, indent=1, default=str).encode("utf-8")
        if len(data) > JSON_MAX_BYTES:
            raise too_large_part(MANIFEST, len(data), JSON_MAX_BYTES)
        info = zipfile.ZipInfo(MANIFEST, date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        self.zip.writestr(info, data)
        self.zip.close()
        self._check_final()

    def _check_final(self) -> None:
        if self.limit is None:
            return
        size = self.path.stat().st_size
        if size > self.limit and self.on_too_big is not None:
            raise self.on_too_big(size, self.limit)

    def abort(self) -> None:
        # 반쯤 쓴 꾸러미 — 부르는 쪽이 파일을 지운다.
        with contextlib.suppress(Exception):
            self.zip.close()


class Lines:
    """줄 파일(`<prefix>NNNN.jsonl`) — `LINES_PER_FILE` 줄마다 다음 파일로 넘긴다. `single` 을
    주면 그 이름 하나에 다 쓴다(`attachments.jsonl`)."""

    def __init__(self, writer: Writer, prefix: str, *, single: str | None = None) -> None:
        self.writer = writer
        self.prefix = prefix
        self.single = single
        self.part = 0
        self.count = 0
        self.total = 0
        self.handle: IO[bytes] | None = None
        self.hashing: _Hashing | None = None
        self.name = ""

    def write(self, row: dict[str, Any]) -> None:
        if self.handle is None:
            self.part += 1
            self.name = self.single or f"{self.prefix}{self.part:04d}.jsonl"
            self.handle, self.hashing = self.writer._open(self.name)
            self.count = 0
        assert self.hashing is not None
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str)
        self.hashing.write(line.encode("utf-8") + b"\n")
        self.count += 1
        self.total += 1
        if self.single is None and self.count >= LINES_PER_FILE:
            self.close()

    def close(self) -> None:
        if self.handle is None:
            return
        assert self.hashing is not None
        self.handle.close()
        self.writer._done(self.name, self.hashing, {"lines": self.count})
        self.handle = None
        self.hashing = None


def file_part(slug: str) -> str:
    """타입 slug 를 줄 파일 이름 조각으로 — slug 는 이미 소문자 · 숫자 · `_` 지만 믿지
    않는다."""
    return _SAFE.sub("_", slug.lower())[:60] or "type"


# --- 읽기 ---------------------------------------------------------------------------


@dataclass
class Manifest:
    format: str
    source: dict[str, Any]
    groups: list[str]
    files: bool
    extras: list[str]
    counts: dict[str, Any]
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 내보내기의 경고(안 담은 것) — 받는 쪽 계획이 「내보낸 인스턴스」 의 말로 다시 보인다.
    #: 옛 꾸러미에는 없다(빈 목록).
    warnings: list[str] = field(default_factory=list)
    #: 꾸러미 타입의 열람 제한(ADR 0112) — `{type, kind, key, key_label, values, workspaces,
    #: note}`. 규칙은 옮기지 않는다 — 받는 쪽 계획이 자기 설치의 제한과 견준다.
    view_restrictions: list[dict[str, Any]] = field(default_factory=list)


def _text(value: Any, limit: int) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _texts(value: Any, count: int, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [one[:limit] for one in value if isinstance(one, str)][:count]


def read_warnings(raw: Any) -> list[str]:
    """목록의 `warnings` — 글자만, 상한까지."""
    return _texts(raw, WARNINGS_MAX, WARNING_MAX_CHARS)


def read_restrictions(raw: Any) -> list[dict[str, Any]]:
    """목록의 `view_restrictions` — 모양이 맞는 규칙만, 칸마다 상한까지. 모르는 종류 · 타입이
    빈 줄은 뺀다(경고 말고는 아무것도 바꾸지 않는 칸이다)."""
    out: list[dict[str, Any]] = []
    for one in raw if isinstance(raw, list) else []:
        if len(out) >= RESTRICTIONS_MAX:
            break
        if not isinstance(one, dict) or one.get("kind") not in VIEW_RESTRICTION_KINDS:
            continue
        slug = _text(one.get("type"), 64)
        if not slug:
            continue
        key = _text(one.get("key"), 48)
        out.append(
            {
                "type": slug,
                "kind": str(one["kind"]),
                "key": key,
                "key_label": _text(one.get("key_label"), 200) or key,
                "values": _texts(one.get("values"), 50, 200),
                "workspaces": _texts(one.get("workspaces"), 20, 64),
                "note": _text(one.get("note"), 300),
            }
        )
    return out


class Reader:
    """올라온 꾸러미 — 목록을 먼저 읽고 형식을 본다. 항목은 목록에 적힌 것만 읽는다."""

    def __init__(self, source: BinaryIO | Path) -> None:
        try:
            self.zip = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError, ValueError) as caught:
            raise damaged(f"zip 이 아닙니다({caught})") from None
        self.names = set(self.zip.namelist())
        raw = self._json(MANIFEST, JSON_MAX_BYTES, check=False)
        if not isinstance(raw, dict):
            raise damaged("manifest.json 이 객체가 아닙니다")
        if raw.get("format") != FORMAT:
            raise Conflict(
                code("MIGRATION", 2),
                f"모르는 꾸러미 형식입니다: {raw.get('format')!r} — 이 설치는 {FORMAT} 만 "
                "읽습니다. 꾸러미를 내보낸 인스턴스와 이 설치의 판을 맞추세요.",
                details={"format": raw.get("format"), "expected": FORMAT},
            )
        entries = raw.get("entries")
        self.manifest = Manifest(
            format=str(raw["format"]),
            source=dict(raw.get("source") or {}),
            groups=[str(one) for one in raw.get("groups") or []],
            files=bool(raw.get("files", True)),
            extras=[str(one) for one in raw.get("extras") or []],
            counts=dict(raw.get("counts") or {}),
            entries=dict(entries) if isinstance(entries, dict) else {},
            warnings=read_warnings(raw.get("warnings")),
            view_restrictions=read_restrictions(raw.get("view_restrictions")),
        )

    def close(self) -> None:
        self.zip.close()

    def has(self, name: str) -> bool:
        return name in self.names

    def listed(self, prefix: str) -> list[str]:
        """목록에 적힌 그 자리의 줄 파일 — 적힌 차례대로(내보낸 차례가 곧 넣을 차례다)."""
        return [
            name
            for name in self.manifest.entries
            if name.startswith(prefix) and name.endswith(".jsonl")
        ]

    def _expected(self, name: str) -> str | None:
        entry = self.manifest.entries.get(name)
        return str(entry.get("sha256")) if isinstance(entry, dict) else None

    def _json(self, name: str, limit: int, *, check: bool = True) -> Any:
        if name not in self.names:
            raise damaged(f"{name} 이(가) 없습니다")
        info = self.zip.getinfo(name)
        if info.file_size > limit:
            raise damaged(f"{name} 이(가) 너무 큽니다({info.file_size:,}바이트)")
        with self.zip.open(info) as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise damaged(f"{name} 이(가) 너무 큽니다")
        if check:
            self._verify(name, hashlib.sha256(data).hexdigest())
        try:
            return json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as caught:
            raise damaged(f"{name} 을(를) 풀 수 없습니다({caught})") from None

    def _verify(self, name: str, actual: str) -> None:
        expected = self._expected(name)
        if expected is not None and expected != actual:
            raise damaged(f"{name} 의 sha256 이 목록과 다릅니다 — 받는 도중 깨졌습니다")

    def json(self, name: str, *, limit: int = JSON_MAX_BYTES) -> Any:
        """JSON 한 덩어리 — 없으면 None(그 절이 없는 꾸러미)."""
        if name not in self.names:
            return None
        return self._json(name, limit)

    def lines(self, name: str) -> Iterator[dict[str, Any]]:
        """줄 파일을 한 줄씩 — 다 읽으면 sha256 을 맞춘다."""
        if name not in self.names:
            raise damaged(f"{name} 이(가) 없습니다")
        digest = hashlib.sha256()
        number = 0
        with self.zip.open(name) as handle:
            while True:
                line = handle.readline(LINE_MAX_BYTES + 1)
                if not line:
                    break
                digest.update(line)
                number += 1
                if len(line) > LINE_MAX_BYTES:
                    raise damaged(f"{name} 의 {number}째 줄이 너무 깁니다")
                text = line.strip()
                if not text:
                    continue
                try:
                    row = json.loads(text.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise damaged(f"{name} 의 {number}째 줄을 풀 수 없습니다") from None
                if not isinstance(row, dict):
                    raise damaged(f"{name} 의 {number}째 줄이 객체가 아닙니다")
                yield row
        self._verify(name, digest.hexdigest())

    def batches(self, prefix: str, size: int) -> Iterator[list[dict[str, Any]]]:
        """그 자리의 줄 파일 전부를 `size` 줄씩."""
        batch: list[dict[str, Any]] = []
        for name in self.listed(prefix):
            for row in self.lines(name):
                batch.append(row)
                if len(batch) >= size:
                    yield batch
                    batch = []
        if batch:
            yield batch

    def file(self, sha256: str) -> str | None:
        """파일 본체의 항목 이름 — 없으면 None."""
        name = f"{FILES_DIR}{sha256}"
        return name if SHA256.match(sha256) and name in self.names else None

    def open(self, name: str) -> IO[bytes]:
        return self.zip.open(name)

    def open_limited(self, name: str, limit: int) -> BinaryIO:
        """파일 본체를 **밝힌 크기까지만** — 머리의 크기부터 보고, 풀면서도 센다(zip 폭탄)."""
        info = self.zip.getinfo(name)
        if info.file_size > limit:
            raise damaged(f"{name} 이(가) 밝힌 크기({limit:,}바이트)보다 큽니다")
        return cast(BinaryIO, _Limited(self.zip.open(info), limit, name))
