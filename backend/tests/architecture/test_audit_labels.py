"""변경 이력의 「한 일」 은 **모두 이름을 갖는다**(ADR 0125).

화면은 이름을 그대로 보여 주고 그 이름으로 거른다. 새 일을 남기면서 이름을 안 적으면 그 줄만
`something.new` 라는 코드로 보이고, 거르는 자리에서도 「그 밖」 으로 밀려난다 — 아무도 오류로
알아채지 못한다. 그래서 코드에 적힌 일의 이름을 모아 이름표와 맞춰 본다.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import app.main  # noqa: F401 — 확장이 제 이름을 등록한 뒤에 본다
from app.modules.audit import labels

APP = Path(__file__).resolve().parents[2] / "app"
#: 일의 이름 꼴 — `object.create` · `ontology.type.core`.
CODE = re.compile(r"^[a-z][a-z_]*(\.[a-z_]+)+$")

#: 꼴은 같지만 변경 이력에 남기는 일이 아닌 것 — 까닭을 함께 적는다.
NOT_ACTIONS = {
    "bundle.json": "묶음 zip 안의 파일 이름",
    "ontology.interfaces.held": "정의 가져오기 계획의 문구 열쇠",
    "slides.id": "외래키의 표 · 칸",
    "webhook.test": "웹훅의 「시험 전송」 — 받는 쪽에만 간다",
    "caegroup.dt.capacity": "외래키의 표 · 칸",
}
#: 알림의 종류(`notifications.kind`)는 변경 이력이 아니다 — 이름이 같은 꼴일 뿐이다.
NOTIFICATIONS = APP / "modules" / "notifications"


def _strings(node: ast.AST) -> Iterator[str]:
    """그 식 안의 글자들 — `"a.b" if x else "a.c"` · `{"x": "a.b"}[key]` 도."""
    for one in ast.walk(node):
        if isinstance(one, ast.Constant) and isinstance(one.value, str):
            yield one.value


def _sources() -> Iterator[tuple[Path, ast.Module]]:
    for path in sorted(APP.rglob("*.py")):
        if NOTIFICATIONS not in path.parents:
            yield path, ast.parse(path.read_text(encoding="utf-8"))


def _named(tree: ast.Module) -> Iterator[ast.expr]:
    """`action=` 으로 넘긴 식들 — 바깥에만 알리는 것(`ChangeEvent` — 작업의 `job.<종류>`)은
    변경 이력에 남지 않으므로 뺀다."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if name != "ChangeEvent":
            yield from (one.value for one in node.keywords if one.arg == "action")


def _known() -> dict[str, str]:
    return {action: label for one in labels.groups() for action, label in one.actions.items()}


def _recorded() -> dict[str, str]:
    """코드에 적힌 일 → 적힌 자리.

    둘을 모은다 — `action=` 으로 넘긴 글자(앞머리가 무엇이든), 그리고 이미 아는 앞머리로
    시작하는 글자 모두(이름을 자리로 넘기는 도우미 · 상수로 적은 것까지)."""
    heads = {name.split(".")[0] for name in _known()}
    found: dict[str, str] = {}
    for path, tree in _sources():
        if path == APP / "modules" / "audit" / "labels.py":
            continue
        for value in _named(tree):
            for text in _strings(value):
                if CODE.match(text):
                    found.setdefault(text, f"{path.relative_to(APP)}:{value.lineno}")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and CODE.match(node.value)
                and node.value.split(".")[0] in heads
            ):
                found.setdefault(node.value, f"{path.relative_to(APP)}:{node.lineno}")
    return found


def test_남기는_일은_모두_이름이_있다() -> None:
    known = _known()
    unnamed = {
        action: where
        for action, where in _recorded().items()
        if action not in known and action not in NOT_ACTIONS
    }
    assert not unnamed, (
        "변경 이력에 이름이 없는 일입니다 — 코어면 app/modules/audit/labels.py 에, "
        f"확장이면 그 확장의 register_audit_actions 에 적으세요: {unnamed}"
    )


def test_일의_이름을_이어_붙이지_않는다() -> None:
    """`f"object.{verb}"` 로 지으면 위의 시험이 못 본다 — 이름이 빠져도 아무도 모른다."""
    glued = [
        f"{path.relative_to(APP)}:{value.lineno}"
        for path, tree in _sources()
        for value in _named(tree)
        if any(isinstance(one, ast.JoinedStr) for one in ast.walk(value))
    ]
    assert not glued, f"일의 이름을 글자로 적으세요: {glued}"


def test_한_일은_한_묶음에만_있고_이름이_겹치지_않는다() -> None:
    """두 묶음에 적으면 어느 쪽으로 걸러도 절반만 맞고, 같은 이름이 둘이면 고르는 자리에서
    무엇을 고르는지 모른다."""
    every = [
        (one.key, action, label)
        for one in labels.groups()
        for action, label in one.actions.items()
    ]
    actions = [action for _, action, _ in every]
    names = [label for _, _, label in every]
    keys = [one.key for one in labels.groups()]
    assert len(set(actions)) == len(actions), sorted(
        {one for one in actions if actions.count(one) > 1}
    )
    assert len(set(names)) == len(names), sorted(
        {one for one in names if names.count(one) > 1}
    )
    assert len(set(keys)) == len(keys) and labels.OTHER_KEY not in keys
    assert all(label.strip() for label in names)


def test_모르는_일은_코드_그대로_그_밖에_선다() -> None:
    """옛 판이 남긴 일 · 지금 번들에 없는 확장의 일 — 빈칸이면 기록이 없는 것처럼 읽힌다."""
    assert labels.label_of("gone.row.update") == "gone.row.update"
    assert labels.group_of("gone.row.update") == labels.OTHER_KEY
    [ontology, other] = labels.arranged(["gone.row.update", "ontology.type.core"])
    assert ontology.actions == {"ontology.type.core": "코어 공개 변경"}
    assert other.label == "그 밖" and other.actions == {"gone.row.update": "gone.row.update"}
