"""`deploy/backup.sh` — **첨부 미러는 바로 지우지 않는다**(2026-11-28 점검).

미러가 한 벌뿐인데 `rsync --delete` 로 맞췄다 — 첨부 정리 · 실수로 지움 · 빈 폴더로 다시
마운트가 그날 밤 그대로 미러에서도 지워져, 원본과 같은 날 백업까지 잃었다. 작업
파일(`_jobs/`) · 받다 만 업로드(`_incoming/`)도 담았다. 가짜 `pg_dump` 를 PATH 앞에 두고
진짜 `rsync` 로 스크립트를 그대로 돌린다.
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
BACKUP = REPO / "deploy" / "backup.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("rsync") is None or os.name == "nt",
    reason="bash · rsync 가 있는 리눅스에서만",
)

FAKE_PG_DUMP = """#!/bin/sh
for one in "$@"; do
  case "$one" in --file=*) printf 'PGDMP fake' > "${one#--file=}" ;; esac
done
"""


class Box:
    """설치 하나 — .env · 첨부 폴더 · 백업 폴더 · 가짜 pg_dump."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.store = root / "filestore"
        self.out = root / "backup"
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "pg_dump").write_text(FAKE_PG_DUMP, encoding="utf-8")
        (self.bin / "pg_dump").chmod(0o755)
        self.env = root / ".env"
        self.env.write_text(
            "DATABASE_URL=postgresql+psycopg://app:secret@localhost:5432/demo\n",
            encoding="utf-8",
        )
        self.store.mkdir()

    def put(self, rel: str, body: str = "x") -> None:
        path = self.store / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def argv(self) -> list[str]:
        return [
            shutil.which("bash") or "bash",
            str(BACKUP),
            "-e",
            str(self.env),
            "-f",
            str(self.store),
            "-o",
            str(self.out),
        ]

    def environ(self, **env: str) -> dict[str, str]:
        return {"PATH": f"{self.bin}:{os.environ['PATH']}", **env}

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self.argv(),
            env=self.environ(**env),
            capture_output=True,
            text=True,
            timeout=60,
        )

    def start(self, **env: str) -> subprocess.Popen[str]:
        """돌려 두고 바로 돌아온다 — 출력(stdout · stderr 를 합친 것)은 `Lines` 로 읽는다."""
        return subprocess.Popen(
            self.argv(),
            env=self.environ(**env),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def stamp(self, ago: str = "0 hours") -> str:
        """스크립트와 같은 환경의 `date` 로 잰 이름의 시각 — 시험 프로세스의 TZ 와 어긋나지
        않게."""
        return subprocess.run(
            ["date", "-d", f"-{ago}", "+%Y%m%d-%H%M%S"],
            env=self.environ(),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def mirrored(self) -> set[str]:
        base = self.out / "filestore"
        return {str(one.relative_to(base)) for one in base.rglob("*") if one.is_file()}

    def deleted_today(self) -> Path:
        return self.out / "filestore-deleted" / datetime.now().strftime("%Y%m%d")

    def last(self) -> str:
        return (self.out / "LAST_BACKUP.txt").read_text(encoding="utf-8")


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_원본에서_사라진_첨부는_미러에서_지우지_않고_그날의_칸으로_옮긴다(box: Box) -> None:
    box.put("ab/cd/keep")
    box.put("ab/cd/gone", "소중한 파일")
    first = box.run()
    assert first.returncode == 0, first.stderr
    assert box.mirrored() == {"ab/cd/keep", "ab/cd/gone"}

    (box.store / "ab" / "cd" / "gone").unlink()  # 첨부 정리 · 실수로 지움
    second = box.run()
    assert second.returncode == 0, second.stderr
    assert box.mirrored() == {"ab/cd/keep"}
    kept = box.deleted_today() / "ab" / "cd" / "gone"
    assert kept.read_text(encoding="utf-8") == "소중한 파일"  # 같은 경로로 — rsync 로 되살린다
    assert "1개를" in box.last() and "filestore-deleted" in box.last()


def test_한꺼번에_절반_넘게_지우게_되면_이번에는_안_지우고_경고한다(box: Box) -> None:
    """원본이 빈 폴더로 마운트되면 미러 전부가 「지울 것」 이 된다 — 그날 밤 백업까지 비우지
    않는다. 새 파일은 그래도 복사한다."""
    for n in range(150):
        box.put(f"aa/{n:03d}")
    assert box.run().returncode == 0
    shutil.rmtree(box.store / "aa")
    box.put("bb/new")

    done = box.run()

    assert done.returncode == 0, done.stderr
    assert len(box.mirrored()) == 151 and "bb/new" in box.mirrored()
    assert not box.deleted_today().exists()
    assert "첨부 미러의 삭제를 건너뜀" in done.stderr
    warned = [line for line in box.last().splitlines() if line.startswith("경고")]
    assert warned and "150개" in warned[0] and "ALLOW_MASS_DELETE=1" in warned[0]

    # 정말 지운 것이면 한 번만 허락한다 — 지운 것은 그날의 칸으로(14일).
    allowed = box.run(ALLOW_MASS_DELETE="1")
    assert allowed.returncode == 0, allowed.stderr
    assert box.mirrored() == {"bb/new"}
    assert len(list((box.deleted_today() / "aa").iterdir())) == 150
    assert not any(line.startswith("경고") for line in box.last().splitlines())


def test_작업_파일과_받다_만_업로드는_미러에_안_담는다(box: Box) -> None:
    box.put("ab/cd/real")
    box.put("_jobs/big.zip", "zip")
    box.put("_incoming/half.part", "part")
    # 앞 판의 미러가 담아 둔 것 — 빠진 파일 칸으로 옮긴다(바로 지우지 않는다).
    old = box.out / "filestore" / "_jobs"
    old.mkdir(parents=True)
    (old / "old.zip").write_text("old", encoding="utf-8")

    done = box.run()

    assert done.returncode == 0, done.stderr
    assert box.mirrored() == {"ab/cd/real"}
    assert (box.deleted_today() / "_jobs" / "old.zip").exists()


def test_빠진_첨부의_칸은_14일이_지나면_지운다(box: Box) -> None:
    deleted = box.out / "filestore-deleted"
    stale = (datetime.now() - timedelta(days=15)).strftime("%Y%m%d")
    fresh = (datetime.now() - timedelta(days=13)).strftime("%Y%m%d")
    for day in (stale, fresh):
        (deleted / day).mkdir(parents=True)
        (deleted / day / "f").write_text("x", encoding="utf-8")
    (deleted / "notes").mkdir()  # 날짜가 아닌 것은 건드리지 않는다

    done = box.run()

    assert done.returncode == 0, done.stderr
    assert not (deleted / stale).exists()
    assert (deleted / fresh / "f").exists() and (deleted / "notes").exists()


# --- 같은 백업 폴더를 쓰는 두 서버(이중화) — 한 번에 한 곳만(2026-12-19 점검) ----------------
#
# 주 서버(03:00)의 덤프가 30분을 넘기면 대기 서버(03:30)는 주 서버가 쓰는 중인 덤프(.part)를
# 못 보고 함께 덤프했고(운영 DB 를 두 벌이 겹쳐 읽었다), 먼저 끝난 쪽의 정리가 남의 .part 까지
# 지워 늦은 쪽이 이름을 바꾸다 날마다 실패했다.


class Lines:
    """돌고 있는 스크립트의 출력을 줄마다 — 막힌 채 기다리는 것을 보려고 따로 읽는다."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self.seen: list[str] = []
        self._queue: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._queue.put(line)
        self._queue.put(None)

    def until(self, text: str, timeout: float = 30.0) -> bool:
        """`text` 가 든 줄이 나오면 True, 그 전에 끝나면 False."""
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = self._queue.get(timeout=left)
            except queue.Empty:
                break
            if line is None:
                return False
            self.seen.append(line)
            if text in line:
                return True
        return False

    def rest(self) -> str:
        """끝날 때까지 기다려 남은 줄까지 — 읽은 것 전부."""
        self.proc.wait(timeout=60)
        while (line := self._queue.get(timeout=10)) is not None:
            self.seen.append(line)
        return "".join(self.seen)


@pytest.mark.parametrize("primary_done", [True, False])
def test_다른_곳이_받는_중이면_끝나기를_기다렸다가_최근_덤프를_다시_본다(
    box: Box, primary_done: bool
) -> None:
    """앞의 것이 받았으면 건너뛰고(하루 한 벌), 실패했으면 기다린 쪽이 이어서 받는다."""
    import fcntl

    (box.out / "db").mkdir(parents=True)
    with (box.out / ".backup.lock").open("a") as primary:
        fcntl.flock(primary, fcntl.LOCK_EX)  # 주 서버가 받는 중
        standby = Lines(box.start(SKIP_IF_FRESH_HOURS="20"))
        waited = standby.until("끝나기를 기다립니다")
        if primary_done:
            (box.out / "db" / f"db-{box.stamp()}.dump").write_text(
                "PGDMP 주", encoding="utf-8"
            )
        fcntl.flock(primary, fcntl.LOCK_UN)
    said = standby.rest()

    assert standby.proc.returncode == 0, said
    assert waited, said
    dumps = sorted(one.name for one in (box.out / "db").iterdir())
    assert len(dumps) == 1, dumps
    if primary_done:
        assert "건너뜁니다" in said
        assert (box.out / "db" / dumps[0]).read_text(encoding="utf-8") == "PGDMP 주"
    else:
        assert "백업 완료" in said
        assert (box.out / "db" / dumps[0]).read_text(encoding="utf-8") == "PGDMP fake"


def test_기다려도_안_끝나면_실패_없이_건너뛴다(box: Box) -> None:
    import fcntl

    (box.out / "db").mkdir(parents=True)
    with (box.out / ".backup.lock").open("a") as primary:
        fcntl.flock(primary, fcntl.LOCK_EX)
        done = box.run(SKIP_IF_FRESH_HOURS="20", LOCK_WAIT_SECONDS="1")

    assert done.returncode == 0, done.stderr
    assert "이번에는 건너뜁니다" in done.stdout
    assert list((box.out / "db").iterdir()) == []


@pytest.mark.parametrize(("at_once", "waiting"), [(71, 71), (65, 65), (1, 71)])
def test_저장소가_잠금을_받지_않으면_경고하고_잠그지_않고_받는다(
    box: Box, at_once: int, waiting: int
) -> None:
    """flock 은 남이 쥐고 있을 때(-w 의 시간 초과도) 1, 잠금 자체가 안 될 때 다른 코드를 낸다
    (util-linux — ENOLCK · ENOMEM 71, 그 밖 65: lockd 가 막힌 NFSv3 · 잠금 없는 FUSE · CIFS).
    실패를 모두 「받는 중」 으로 읽어, 그런 저장소에서는 기다리지도 않고 「건너뜁니다」 로 끝나
    두 서버 모두 날마다 덤프 없이 성공(exit 0)했다 — 경보도 없이. 마지막 경우는 처음 시도가
    「받는 중」(1)이었다가 기다리는 쪽이 잠금을 못 한 것이다."""
    fake = box.bin / "flock"
    fake.write_text(
        f"""#!/bin/sh
echo "flock: $*: No locks available" >&2
case "$1" in -n) exit {at_once} ;; *) exit {waiting} ;; esac
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)

    done = box.run(SKIP_IF_FRESH_HOURS="20")

    assert done.returncode == 0, done.stderr
    assert "잠그지 않고 받습니다" in done.stderr
    assert "건너뜁니다" not in done.stdout and "백업 완료" in done.stdout
    dumps = sorted(one.name for one in (box.out / "db").iterdir())
    assert len(dumps) == 1 and dumps[0].endswith(".dump"), dumps
    assert (box.out / "db" / dumps[0]).read_text(encoding="utf-8") == "PGDMP fake"


def test_정리는_남이_쓰는_중인_덤프를_지우지_않고_오래된_것만_지운다(box: Box) -> None:
    """잠금이 서버를 건너 듣지 않는 저장소면 두 서버가 함께 받는다 — 그래도 서로의 .part 를 안
    지운다. 받다 죽은 것(이름의 시각이 STALE_PART_HOURS 넘게 지난 것)만 치운다."""
    db = box.out / "db"
    db.mkdir(parents=True)
    writing = db / f"db-{box.stamp('1 hours')}.dump.part"  # 다른 서버가 쓰는 중
    stale = db / f"db-{box.stamp('13 hours')}.dump.part"  # 어제 받다 죽은 것
    for one in (writing, stale):
        one.write_text("PGDMP half", encoding="utf-8")

    done = box.run()

    assert done.returncode == 0, done.stderr
    assert writing.exists()
    assert not stale.exists() and "받다 만 오래된 덤프 삭제" in done.stdout


def test_덤프가_실패하면_자기_반쪽_덤프만_치운다(box: Box) -> None:
    db = box.out / "db"
    db.mkdir(parents=True)
    other = db / f"db-{box.stamp('1 hours')}.dump.part"
    other.write_text("PGDMP half", encoding="utf-8")
    (box.bin / "pg_dump").write_text(
        """#!/bin/sh
for one in "$@"; do
  case "$one" in --file=*) printf 'PGDMP half' > "${one#--file=}" ;; esac
done
exit 1
""",
        encoding="utf-8",
    )

    done = box.run()

    assert done.returncode != 0
    assert sorted(one.name for one in db.iterdir()) == [other.name]
