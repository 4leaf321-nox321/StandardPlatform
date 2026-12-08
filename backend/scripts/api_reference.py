"""한 파일 API 문서(HTML)를 만든다 — 저장소의 `openapi.json` 에서, 서버 없이(ADR 0116).

    python3 backend/scripts/api_reference.py --out API-문서.html --version 0.4.118

번들 빌더(`deploy/build_bundle.sh`)가 부른다 — 그 기계에는 앱의 의존성이 없으므로 앱을
띄우지 않고 커밋된 명세를 읽는다(CI 가 그 명세가 코드와 같은지 본다). 만드는 법은
`app/api_reference.py`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app import api_reference  # noqa: E402 — 표준 라이브러리만 쓰는 모듈


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="openapi.json → 한 파일 API 문서")
    parser.add_argument("--spec", type=Path, default=BACKEND / "openapi.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", default="", help="문서에 적을 판(명세는 판을 지운 채다)")
    parser.add_argument("--prefix", default="", help="이 앞머리의 경로만(예: /api/core)")
    args = parser.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    title = str((spec.get("info") or {}).get("title") or "API")
    keep = (lambda path: path.startswith(args.prefix)) if args.prefix else None
    page = api_reference.render(spec, title=title, version=args.version, keep=keep)
    args.out.write_text(page, encoding="utf-8")
    print(f"{args.out} 에 썼습니다 ({len(page):,}자).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
