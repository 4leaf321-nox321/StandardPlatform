"""정답 셋의 정답 호출을 지금 서버에서 돌려 본다 — 읽기만.

    PLATFORM_API_BASE=http://127.0.0.1:8041 SP_TOKEN=<토큰> \\
        python mcp_server/eval/golden_probe.py [g01,g02]

    # 두 플랫폼 문항 — 허브의 주소 · 토큰을 더 준다
    PLATFORM_API_BASE=<받는 쪽> SP_TOKEN=<토큰> \\
    PLATFORM_API_BASE_HUB=<허브> SP_TOKEN_HUB=<허브 토큰> \\
        python mcp_server/eval/golden_probe.py --set twin

MCP 도구 함수를 그대로 부른다(도구가 하는 HTTP 변환까지 같게). `{"$ref": "<타입>:<이름>"}`
은 그 쪽 플랫폼에서 이름 풀이로 id 를 넣고, 하나로 안 풀리면 멈춘다. 문항마다 결과를 한 줄로
찍는다 — 채점이 아니라 「정답 호출이 돌고 무엇을 내나」. 부르는 길은 `golden.py` 와 같다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import server  # noqa: E402
from eval import golden  # noqa: E402


async def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description="정답 호출만 돌려 본다(읽기만)")
    parser.add_argument("only", nargs="?", default="", help="문항 id — 쉼표로(없으면 전부)")
    parser.add_argument("--set", default="main", help="main(15문항) · twin(두 플랫폼) · 파일")
    args = parser.parse_args(argv)
    only = set(args.only.split(",")) if args.only else None
    items = [one for one in golden.load(args.set) if not only or one["id"] in only]
    sides = golden.platforms(server, items)
    for item in items:
        out = await golden.run_item(server, sides, item)
        said = json.dumps(out, ensure_ascii=False, default=str)
        print(f"{item['id']} {item['q']}\n  {said[:400]}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
