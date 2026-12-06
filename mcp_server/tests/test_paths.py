"""MCP 도구가 부르는 REST 경로가 **백엔드에 정말 있나** — `server.py` 의 경로 틀을
`backend/openapi.json` 과 대조한다(ADR 0113).

도구 시험은 가짜 백엔드(`httpx.MockTransport`)로 돈다 — 백엔드가 경로를 바꾸거나 지워도 도구
시험은 통과하고, 운영에서 그 도구를 부른 AI 만 404 를 받는다. 진짜 앱 시험이 일부를 보지만 도구
120여 개의 경로 200여 곳을 다 부르지는 않는다. 그래서 **코드를 읽어** 대조한다 — 경로
틀(f-문자열의 자리는 마디 하나)과 메서드가 명세에 있어야 한다. 명세는 커밋된 것이 늘
최신이다(CI 의 「생성물 최신성」).
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SERVER = HERE / "server.py"
OPENAPI = HERE.parent / "backend" / "openapi.json"

#: 백엔드를 부르는 도우미 → 메서드. `_request` 는 첫 글자 인자가 메서드다.
HELPERS = {
    "_get": "get",
    "_post": "post",
    "_post_form": "post",
    "_put": "put",
    "_patch": "patch",
    "_patch_with_params": "patch",
    "_delete": "delete",
    "_request": "",
}
#: 경로를 코드가 아니라 **백엔드의 답**이 주는 자리 — 대조할 틀이 없다. 늘리려면 까닭을 적는다.
FROM_ANSWER = {
    # 계획 작업의 `job_path` — 백엔드가 「이 계획을 적용하는 길」 로 돌려준 것을 그대로 부른다.
    "str(row['job_path'])",
}


def _template(node: ast.AST, names: dict[str, list[ast.AST]]) -> list[str]:
    """경로 식 → 틀들(자리는 `{}`). 모르는 식이면 빈 목록."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        outs = [""]
        for part in node.values:
            if isinstance(part, ast.Constant):
                pieces = [str(part.value)]
            else:
                # 앞에서 만든 경로를 잇는 자리(`f"{path}/job"`)는 그 틀로, 나머지는 마디 하나.
                inner = getattr(part, "value", None)
                known = _template(inner, names) if isinstance(inner, ast.Name) else []
                pieces = [one for one in known if one.startswith("/api/")] or ["{}"]
            outs = [out + piece for out in outs for piece in pieces]
        return outs
    if isinstance(node, ast.IfExp):
        return _template(node.body, names) + _template(node.orelse, names)
    if isinstance(node, ast.Name):
        return [one for value in names.get(node.id, []) for one in _template(value, names)]
    if isinstance(node, ast.Dict):
        # 종류마다 길을 고르는 표(`_DELETE_PATHS[kind]` · `_EXPORTS.get(kind)`) — 값 전부.
        return [one for value in node.values for one in _template(value, names)]
    if isinstance(node, ast.Subscript):
        return _template(node.value, names)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
    ):
        return _template(node.func.value, names)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    ):
        return _template(node.func.value, names)
    return []


def _calls() -> list[tuple[int, str, list[str], str]]:
    """(줄, 메서드, 틀들, 식) — 함수마다 그 안의 이름 대입과 모듈의 상수로 변수 경로를 푼다.

    흐름은 안 본다 — 한 함수 안에서 `path` 에 여러 번 대입하면(갈래마다 다른 길) 틀이 여럿이고,
    그중 **하나라도** 명세에 맞으면 된다(갈래를 따라가지 않으니 모두를 요구하면 틀린
    경보다)."""
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    module: dict[str, list[ast.AST]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    module.setdefault(target.id, []).append(node.value)
    found: list[tuple[int, str, list[str], str]] = []
    for func in ast.walk(tree):
        if not isinstance(func, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        names = {key: list(value) for key, value in module.items()}
        for node in ast.walk(func):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.setdefault(target.id, []).append(node.value)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.value is not None
            ):
                names.setdefault(node.target.id, []).append(node.value)
        for node in ast.walk(func):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in HELPERS
                and func.name not in HELPERS
            ):
                continue
            method = HELPERS[node.func.id]
            args = node.args[1:]  # 첫 인자는 ctx
            if node.func.id == "_request":
                method = str(getattr(args[0], "value", "")).lower()
                args = args[1:]
            if not args:
                continue
            shown = ast.unparse(args[0])
            # `.format` 의 이름 있는 자리(`{slug}`)도 마디 하나다.
            templates = [re.sub(r"\{[^}]*\}", "{}", one) for one in _template(args[0], names)]
            found.append((node.lineno, method, templates, shown))
    return found


def _segment(part: str) -> re.Pattern[str]:
    return re.compile("^" + "[^/]+".join(re.escape(one) for one in part.split("{}")) + "$")


def _matches(template: str, spec_path: str) -> bool:
    mine = template.split("?", 1)[0].rstrip("/").split("/")
    theirs = spec_path.rstrip("/").split("/")
    if len(mine) != len(theirs):
        return False
    for ours, spec in zip(mine, theirs, strict=True):
        if spec.startswith("{") and spec.endswith("}"):
            continue  # 명세의 자리 — 어느 값이든
        if not _segment(ours).match(spec):
            return False
    return True


def test_도구가_부르는_경로와_메서드가_명세에_있다() -> None:
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    operations = {
        path: {one for one in item if one in ("get", "post", "put", "patch", "delete")}
        for path, item in spec["paths"].items()
    }
    calls = _calls()
    assert len(calls) > 150  # 읽기가 통째로 빗나가 0건으로 통과하지 않게
    unknown: list[str] = []
    missing: list[str] = []
    for line, method, templates, shown in calls:
        if not templates:
            if shown not in FROM_ANSWER:
                unknown.append(f"{line}: {shown}")
            continue
        for one in templates:
            assert one.startswith("/api/"), f"{line}: {one}"
        if not any(
            method in operations[path]
            for one in templates
            for path in operations
            if _matches(one, path)
        ):
            missing.append(f"{line}: {method.upper()} {' | '.join(templates)}")
    hint = "경로를 읽을 수 없는 부름 — 틀로 적거나 FROM_ANSWER 에 까닭과 함께:\n"
    assert not unknown, hint + "\n".join(unknown)
    assert not missing, "백엔드 명세에 없는 경로 · 메서드:\n" + "\n".join(missing)
