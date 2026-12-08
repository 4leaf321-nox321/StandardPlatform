"""명세(OpenAPI) → **한 파일 API 문서**(HTML) — 서버 없이, 바깥 주소 없이 연다(ADR 0116).

문서 화면(`/api/docs`)은 서버가 떠 있고 거기 닿아야 열린다. 그런데 연동을 시작하는 바깥
개발자는 대개 **아직 닿지 못한다**(방화벽 신청 · 계정 승인 전). 그 사람에게 건넬 수 있는 한
장이 이것이다 — 연산마다 무엇을 받고 무엇을 주는지, **토큰에 어떤 범위가 있어야 하는지**
(`x-sp-scope`), 누가 부를 수 있는지(`x-sp-admin`).

- 번들에는 전체(`deploy/build_bundle.sh` → `API-문서.html`, 저장소의 `backend/openapi.json`
  에서).
- 코어 연동 키트에는 `/api/core` 만(`coreapi.services.kit_zip` — 그 설치의 명세에서).

표준 라이브러리만 쓴다 — 번들을 만드는 기계에는 앱의 의존성이 없고, 이 모듈은 `app` 의 다른
것을 import 하지 않는다. 같은 명세면 같은 글자가 나온다(시각을 싣지 않는다).
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterable
from typing import Any

#: 연산의 차례 — 읽기가 먼저.
METHODS = ("get", "post", "put", "patch", "delete")

#: 확장 칸 `x-sp-admin` 의 말.
ADMIN_WORDS = {
    "system": "시스템 관리자만",
    "token": "토큰이면 시스템 관리자만",
    "token-unless": "토큰이면 대개 시스템 관리자만(종류에 따라 연다)",
}

STYLE = """
:root{--bg:#fbfbf9;--fg:#1d2126;--muted:#5d6670;--line:#dfe2e5;--card:#fff;--code:#f1f3f4;
--accent:#2457a6;--get:#1f7a4d;--post:#2457a6;--put:#8a5a00;--patch:#8a5a00;--delete:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#15181b;--fg:#e6e8ea;--muted:#a3abb3;
--line:#2c3237;--card:#1c2024;--code:#262b30;--accent:#8ab4f8;--get:#6fcf97;--post:#8ab4f8;
--put:#f2c94c;--patch:#f2c94c;--delete:#f28b82}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 system-ui,-apple-system,
"Segoe UI","Malgun Gothic","Apple SD Gothic Neo",sans-serif}
main{max-width:980px;margin:0 auto;padding:24px 16px 80px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:20px;margin:36px 0 8px;border-bottom:1px solid
var(--line);padding-bottom:4px}h3{font-size:15px;margin:0}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:13px;
font-family:ui-monospace,Consolas,monospace}
a{color:var(--accent)}.muted{color:var(--muted)}
.find{position:sticky;top:0;background:var(--bg);padding:10px 0;z-index:2}
.find input{width:100%;padding:8px 10px;font:inherit;border:1px solid var(--line);
border-radius:6px;background:var(--card);color:var(--fg)}
.op,.schema{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:12px 14px;margin:10px 0}
.verb{display:inline-block;min-width:58px;font:600 12px ui-monospace,Consolas,monospace;
text-transform:uppercase}
.verb.get{color:var(--get)}.verb.post{color:var(--post)}.verb.put{color:var(--put)}
.verb.patch{color:var(--patch)}.verb.delete{color:var(--delete)}
.path{font:600 14px ui-monospace,Consolas,monospace;word-break:break-all}
.who{margin:6px 0;font-size:13px}.who b{font-weight:600}
table{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0}
th,td{border-top:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:500}.wide{overflow-x:auto}
details>summary{cursor:pointer;color:var(--muted);font-size:13px}
nav ul{columns:2;padding-left:18px}@media (max-width:640px){nav ul{columns:1}}
"""

SCRIPT = """
const box=document.getElementById('find');
box.addEventListener('input',()=>{const q=box.value.trim().toLowerCase();
document.querySelectorAll('.op').forEach(op=>{op.hidden=q&&!op.dataset.find.includes(q)});
document.querySelectorAll('section.tag').forEach(s=>{
s.hidden=q&&!s.querySelector('.op:not([hidden])')});});
"""


def _md(text: str) -> str:
    """설명의 마크다운 한 줌(문단 · 목록 · `코드` · **굵게**) — 나머지는 글자 그대로."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        lines = block.splitlines()
        if (
            lines
            and all(
                line.lstrip().startswith(("- ", "* ")) or line.startswith("  ")
                for line in lines
            )
            and lines[0].lstrip().startswith(("- ", "* "))
        ):
            items: list[str] = []
            for line in lines:
                if line.lstrip().startswith(("- ", "* ")):
                    items.append(line.lstrip()[2:])
                elif items:
                    items[-1] += " " + line.strip()
            out.append("<ul>" + "".join(f"<li>{_inline(one)}</li>" for one in items) + "</ul>")
        elif block:
            out.append(f"<p>{_inline(' '.join(line.strip() for line in lines))}</p>")
    return "".join(out)


def _inline(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)


def _anchor(*parts: str) -> str:
    return "-".join(re.sub(r"[^0-9A-Za-z_]+", "_", one).strip("_") for one in parts)


def _ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1]


def _type(schema: dict[str, Any] | None) -> str:
    """칸의 모양 한 줄(HTML) — 참조는 그 모양으로 가는 고리."""
    if not schema:
        return "아무것"
    if "$ref" in schema:
        name = _ref_name(schema["$ref"])
        return f'<a href="#{_anchor("schema", name)}">{html.escape(name)}</a>'
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            parts = [_type(one) for one in schema[key] if one.get("type") != "null"]
            nullable = any(one.get("type") == "null" for one in schema[key])
            return " | ".join(parts) + (" | null" if nullable else "")
    if "enum" in schema:
        return " · ".join(
            f"<code>{html.escape(json.dumps(one, ensure_ascii=False))}</code>"
            for one in schema["enum"]
        )
    kind = schema.get("type", "")
    if kind == "array":
        return f"list[{_type(schema.get('items'))}]"
    if kind == "object" and isinstance(schema.get("additionalProperties"), dict):
        return f"dict[str, {_type(schema['additionalProperties'])}]"
    shown = html.escape(str(kind or "아무것"))
    return (
        f"{shown} <span class=muted>({html.escape(schema['format'])})</span>"
        if (schema.get("format"))
        else shown
    )


def _refs(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for key, one in value.items():
            if key == "$ref" and isinstance(one, str):
                yield _ref_name(one)
            else:
                yield from _refs(one)
    elif isinstance(value, list):
        for one in value:
            yield from _refs(one)


def _reachable(schemas: dict[str, Any], start: Iterable[str]) -> list[str]:
    """연산에서 닿는 모양 전부(참조의 참조까지) — 추린 문서에 쓰지 않는 모양을 싣지 않는다."""
    seen: set[str] = set()
    todo = list(start)
    while todo:
        name = todo.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        todo.extend(_refs(schemas[name]))
    return sorted(seen)


def _who(operation: dict[str, Any]) -> str:
    """누가 부르나 한 줄 — 공개 · 토큰 범위 · 관리자 · 다른 자격."""
    parts: list[str] = []
    if operation.get("security") == []:
        parts.append("<b>로그인 없이</b>")
    if "x-sp-scope" in operation:
        accepted = operation["x-sp-scope"]
        parts.append(
            "토큰 범위 "
            + " 또는 ".join(f"<code>{html.escape(one)}</code>" for one in accepted)
            if accepted
            else "<b>토큰으로는 못 한다</b>(화면에서만)"
        )
    admin = operation.get("x-sp-admin")
    if admin:
        parts.append(f"<b>{html.escape(ADMIN_WORDS.get(admin, admin))}</b>")
    for key, label in (("x-sp-auth", "자격"), ("x-sp-scope-note", "범위 더")):
        if operation.get(key):
            parts.append(f"{label}: {_inline(str(operation[key]))}")
    return " · ".join(parts)


def _params(operation: dict[str, Any]) -> str:
    rows = []
    for one in operation.get("parameters") or []:
        said = one.get("description") or (one.get("schema") or {}).get("description") or ""
        where = html.escape(one.get("in", "")) + (" · 꼭" if one.get("required") else "")
        rows.append(
            f"<tr><td><code>{html.escape(one['name'])}</code></td><td>{where}</td>"
            f"<td>{_type(one.get('schema'))}</td><td>{_inline(said)}</td></tr>"
        )
    if not rows:
        return ""
    head = "<tr><th>인자</th><th>자리</th><th>모양</th><th>뜻</th></tr>"
    return f"<div class=wide><table>{head}{''.join(rows)}</table></div>"


def _body(operation: dict[str, Any]) -> str:
    body = operation.get("requestBody") or {}
    shown = [
        f"<code>{html.escape(kind)}</code> {_type(one.get('schema'))}"
        for kind, one in (body.get("content") or {}).items()
    ]
    return f"<div class=who>본문: {' · '.join(shown)}</div>" if shown else ""


def _responses(operation: dict[str, Any]) -> str:
    rows = []
    for status, one in (operation.get("responses") or {}).items():
        shapes = [_type(each.get("schema")) for each in (one.get("content") or {}).values()]
        rows.append(
            f"<tr><td><code>{html.escape(status)}</code></td>"
            f"<td>{_inline(one.get('description') or '')}</td>"
            f"<td>{' · '.join(shapes)}</td></tr>"
        )
    head = "<tr><th>응답</th><th>뜻</th><th>모양</th></tr>"
    return f"<div class=wide><table>{head}{''.join(rows)}</table></div>" if rows else ""


def _operation(path: str, method: str, operation: dict[str, Any]) -> str:
    find = " ".join(
        [method, path, operation.get("summary", ""), operation.get("description", "")]
    )
    detail = "".join([_params(operation), _body(operation), _responses(operation)])
    return (
        f'<div class=op id="{_anchor("op", method, path)}" '
        f'data-find="{html.escape(find.lower())}">'
        f'<h3><span class="verb {method}">{method}</span> <span class=path>'
        f"{html.escape(path)}</span></h3>"
        f"<div class=who>{_who(operation)}</div>{_md(operation.get('description', ''))}"
        + (
            f"<details><summary>인자 · 본문 · 응답</summary>{detail}</details>"
            if detail
            else ""
        )
        + "</div>"
    )


def _schema(name: str, schema: dict[str, Any]) -> str:
    required = set(schema.get("required") or [])
    rows = [
        f"<tr><td><code>{html.escape(key)}</code>{' · 꼭' if key in required else ''}</td>"
        f"<td>{_type(one)}</td><td>{_inline(one.get('description') or '')}</td></tr>"
        for key, one in (schema.get("properties") or {}).items()
    ]
    table = (
        f"<div class=wide><table><tr><th>칸</th><th>모양</th><th>뜻</th></tr>{''.join(rows)}"
        "</table></div>"
        if rows
        else f"<div class=who>{_type(schema)}</div>"
    )
    return (
        f'<div class=schema id="{_anchor("schema", name)}"><h3>{html.escape(name)}</h3>'
        f"{_md(schema.get('description', ''))}{table}</div>"
    )


def render(
    spec: dict[str, Any],
    *,
    title: str,
    version: str = "",
    keep: Callable[[str], bool] | None = None,
    lead: str = "",
) -> str:
    """명세 → 한 파일 HTML. `keep` 은 실을 경로(없으면 전부), `lead` 는 첫머리에 더할 말."""
    paths = {
        path: ops
        for path, ops in (spec.get("paths") or {}).items()
        if keep is None or keep(path)
    }
    by_tag: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path, ops in sorted(paths.items()):
        for method in METHODS:
            if method in ops:
                tag = (ops[method].get("tags") or ["기타"])[0]
                by_tag.setdefault(tag, []).append((path, method, ops[method]))
    schemas = (spec.get("components") or {}).get("schemas") or {}
    used = _reachable(schemas, _refs(paths))
    count = sum(len(one) for one in by_tag.values())
    nav = "".join(
        f'<li><a href="#{_anchor("tag", tag)}">{html.escape(tag)}</a> '
        f"<span class=muted>{len(ops)}</span></li>"
        for tag, ops in sorted(by_tag.items())
    )
    sections = "".join(
        f'<section class=tag id="{_anchor("tag", tag)}"><h2>{html.escape(tag)}</h2>'
        + "".join(_operation(path, method, op) for path, method, op in ops)
        + "</section>"
        for tag, ops in sorted(by_tag.items())
    )
    shapes = "".join(_schema(name, schemas[name]) for name in used)
    info = spec.get("info") or {}
    heading = html.escape(title)
    stamp = html.escape(version or str(info.get("version") or ""))
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{heading}</title><style>{STYLE}</style></head><body><main>"
        f"<h1>{heading}</h1><div class=muted>판 {stamp} · 연산 {count}개 · 모양 {len(used)}개"
        "</div>"
        + (_md(lead) if lead else "")
        + _md(str(info.get("description") or ""))
        + f"<nav><h2>묶음</h2><ul>{nav}</ul></nav>"
        + '<div class=find><input id=find type=search placeholder="찾기 — 경로 · 낱말"></div>'
        + sections
        + (f"<h2 id=schemas>모양(본문 · 응답의 칸)</h2>{shapes}" if shapes else "")
        + f"</main><script>{SCRIPT}</script></body></html>\n"
    )
