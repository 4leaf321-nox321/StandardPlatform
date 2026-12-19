"""데이터 이관 꾸러미(ADR 0104) — **화면과 같은 코드**를 서버에서 돌린다(올리기 상한을 넘는
꾸러미).

    python scripts/migration.py export --out FILE [--groups a,b] [--no-files] [--extras
    metrics,slides] python scripts/migration.py import --file FILE                      #
    계획만(아무것도 안 바꾼다) python scripts/migration.py import --file FILE --map src=dst
    --apply # 적용

- `--map 원천부서=받는부서` 를 여러 번 — 받는 쪽에 없는 부서를 어디로 넣을지. `--map 원천부서=`
  (빈 값)은 전역. 안 적은 부서는 같은 slug 의 부서, 없으면 전역. 받는 쪽에 있는 부서도 다른
  부서 · 전역으로 보낼 수 있다(새 객체만 — 이미 있는 객체는 옮기지 않는다). 넣을 자리에 같은
  식별자(식별자 범위가 부서인 타입)가 이미 있으면 적용하지 않는다(MIGRATION-0014).
- `--actor 로그인아이디` — 만든 사람 · 감사에 남길 시스템 관리자. 안 주면 가장 먼저 만든 활성
  시스템 관리자.
- **이 설치에 없는 열람 제한**(ADR 0112 — 꾸러미를 낸 인스턴스에서 가려 둔 타입 · 칸인데 이
  설치에 같은 제한이 없는 것, 계획의 `missing_restrictions`)이 있으면 `--apply` 해도 적용하지
  않고 계획을 찍는다 — 적용하면 그 객체 · 칸이 이 설치의 모두에게 보이기 때문이다. 먼저 열람
  제한을 만들고 다시 돌리거나, 그대로 적용하려면 `--accept-missing-restrictions` 를 함께
  준다(화면의 적용 확인 창이 받는 확인과 같다).
- 계획 · 결과는 JSON 으로 찍는다. 적용은 계획을 다시 세워 그 지문으로 적용하고 **한 번에
  커밋**한다 (중간에 끊기면 아무것도 안 남는다 — 다시 돌리면 된다).

운영에서는 컨테이너 안에서 돈다(백엔드와 같은 SIF · 같은 .env). 꾸러미 파일은 bind 된 자리
(`/data/filestore/...`)에 둔다:

    apptainer exec --bind ... app.sif sh -c 'cd /opt/app/backend && \\
      /opt/app/venv/bin/python scripts/migration.py import --file /data/filestore/in.zip
      --apply'

**받는 쪽을 먼저 같은 판 이상으로 올린다** — 원천이 더 새 판이면 거절한다.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# **앱의 기록(로그)은 stderr 로** — 결과 JSON 만 stdout 에 나가야 파이프로 읽힌다. 앱의 기록은
# 조립(`app.main`)이 stdout 에 붙이므로, 그 동안만 stdout 을 stderr 로 돌린다.
with contextlib.redirect_stdout(sys.stderr):
    from sqlalchemy import select

    import app.all_models
    import app.main  # noqa: F401  (확장 · 레지스트리 등록이 여기서 일어난다)
    from app.database import SessionLocal
    from app.modules.accounts.models import User
    from app.modules.migration import applier, exporter, package, planner
    from app.shared.errors import AppError


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=1, default=str))


def _progress(stage: str, done: int, total: int) -> None:
    shown = f"{done:,}/{total:,}" if total else f"{done:,}"
    print(f"  … {stage} {shown}", file=sys.stderr)


def _maps(raw: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for one in raw:
        source, sep, target = one.partition("=")
        if not sep or not source.strip():
            raise SystemExit(f"--map 은 원천부서=받는부서 꼴입니다: {one!r}")
        out[source.strip()] = target.strip() or None
    return out


def _actor(db: Any, email: str) -> User:
    """적용한 사람 — **지금 로그인할 수 있는 시스템 관리자**만(정지 · 삭제된 계정의 이름으로
    남기지 않는다). 안 주면 가장 먼저 만든 그런 계정."""
    if email:
        found = db.scalar(select(User).where(User.email == email))
        if found is None or not found.is_system_admin or not found.can_sign_in:
            raise SystemExit(f"로그인할 수 있는 시스템 관리자 계정이 아닙니다: {email}")
        return found  # type: ignore[no-any-return]
    found = db.scalar(
        select(User)
        .where(
            User.is_system_admin.is_(True),
            User.deleted_at.is_(None),
            User.status == "active",
        )
        .order_by(User.created_at)
        .limit(1)
    )
    if found is None:
        raise SystemExit("로그인할 수 있는 시스템 관리자가 없습니다 — --actor 로 정하세요")
    return found  # type: ignore[no-any-return]


def export(args: argparse.Namespace) -> int:
    out = Path(args.out).resolve()
    groups = [one.strip() for one in (args.groups or "").split(",") if one.strip()]
    extras = [one.strip() for one in (args.extras or "").split(",") if one.strip()]
    with SessionLocal() as db:
        actor = _actor(db, args.actor) if args.actor else None
        result = exporter.export_package(
            db, out, groups=groups, files=not args.no_files, extras=extras, progress=_progress
        )
        exporter.record_export(db, actor, result)
        db.commit()
    _print({"file": str(out), "bytes": out.stat().st_size, **result})
    return 0


def import_(args: argparse.Namespace) -> int:
    path = Path(args.file).resolve()
    with SessionLocal() as db, path.open("rb") as handle:
        reader = package.Reader(handle)
        try:
            analysis = planner.analyze(db, reader, _progress)
            if not args.apply:
                _print(analysis.result)
                db.rollback()
                return 1 if analysis.errors else 0
            if analysis.errors:
                _print(analysis.result)
                print("계획에 오류가 있어 적용하지 않습니다.", file=sys.stderr)
                db.rollback()
                return 1
            gaps = analysis.result.get("missing_restrictions") or []
            if gaps and not args.accept_missing_restrictions:
                _print(analysis.result)
                print(
                    f"이 설치에 없는 열람 제한 {len(gaps):,}개가 있어 적용하지 않습니다 — "
                    "적용하면 그 객체 · 칸이 이 설치의 모두에게 보입니다(계획의 "
                    "missing_restrictions). "
                    "먼저 열람 제한을 추가하고 다시 돌리거나, 그대로 적용하려면 "
                    "--accept-missing-restrictions 를 함께 주세요.",
                    file=sys.stderr,
                )
                db.rollback()
                return 1
            done = applier.apply_package(
                db,
                _actor(db, args.actor),
                reader,
                fingerprint=analysis.fingerprint,
                workspace_map=_maps(args.map or []),
                progress=_progress,
            )
            db.commit()
        finally:
            reader.close()
    _print(done)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    out = sub.add_parser("export", help="꾸러미 내보내기")
    out.add_argument("--out", required=True, help="쓸 zip 파일")
    out.add_argument("--groups", default="", help="사이드바 묶음 slug(쉼표) — 비우면 전부")
    out.add_argument("--no-files", action="store_true", help="첨부 파일 본체를 담지 않는다")
    out.add_argument("--extras", default="", help="metrics,slides 중 고른 것(쉼표)")
    out.add_argument("--actor", default="", help="감사에 남길 계정(비우면 시스템)")
    inp = sub.add_parser("import", help="꾸러미 가져오기(계획 · 적용)")
    inp.add_argument("--file", required=True, help="읽을 zip 파일")
    inp.add_argument(
        "--map", action="append", help="원천부서=받는부서(빈 값은 전역) — 여러 번 줄 수 있다"
    )
    inp.add_argument("--apply", action="store_true", help="실제로 적용(없으면 계획만)")
    inp.add_argument(
        "--accept-missing-restrictions",
        action="store_true",
        help="이 설치에 없는 열람 제한이 있어도 적용한다(그 객체 · 칸이 모두에게 보인다)",
    )
    inp.add_argument(
        "--actor", default="", help="적용한 사람으로 남길 시스템 관리자(로그인 아이디)"
    )
    args = parser.parse_args()
    try:
        return export(args) if args.command == "export" else import_(args)
    except AppError as refused:
        # 화면이 받는 것과 같은 말 — 코드와 함께(아무것도 바꾸지 않았다).
        print(f"[{refused.code}] {refused.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
