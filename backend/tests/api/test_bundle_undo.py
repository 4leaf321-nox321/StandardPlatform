"""묶음 한 판 **되돌리기** — 백필이 틀렸을 때의 길.

지키는 것: 만든 객체 · 이은 선이 사라지나, 고친 값이 넣기 전으로 돌아가나, **그 사이 남이
고친 줄은 건드리지 않나**, 밖에서 가리키는 것이 생긴 객체를 안 지우나, 남의 판을 못
되돌리나, 두 번 되돌리지 않나.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.bundles import journal, undo
from app.modules.bundles.models import BundleRun
from app.modules.objects import keylock
from app.modules.objects.models import ObjectInstance, ObjectLink, ObjectRelation
from app.modules.objects.services import properties_of
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.shared import events
from app.shared.errors import code
from tests.api.conftest import Signed, bundle_export, bundle_import, finish_job, work_until
from tests.api.test_hub import _as_twin, _hub, _names, _receive
from tests.api.test_object_key_race import _blocked_or_done
from tests.api.test_ontology import _link, _make_object, _make_relation, _make_type
from tests.api.test_relation_race import _held_add
from tests.api.test_view_scope import _elsewhere


def _uniq(base: str) -> str:
    # 6자리면 한 번의 전체 시험에서 만드는 수천 개끼리 부딪친다(2026-10-05, 409) — 12자리.
    return f"{base}_{uuid.uuid4().hex[:12]}"


def _world(workspace: str) -> tuple[dict[str, Any], dict[str, str]]:
    """타입 둘(기업 · 툴), 툴 → 기업 참조와 관계 하나."""
    company, tool, made_by = _uniq("company"), _uniq("tool"), _uniq("madeby")
    return (
        {
            "ontology": {
                "types": [
                    {"slug": company, "label": "기업", "key_policy": "required"},
                    {
                        "slug": tool,
                        "label": "툴",
                        "key_policy": "required",
                        "properties": [
                            {
                                "key": "vendor",
                                "label": "개발사",
                                "data_type": "object_ref",
                                "ref_type_slug": company,
                            },
                            {"key": "note", "label": "메모", "data_type": "text"},
                        ],
                    },
                ],
                "relation_types": [
                    {
                        "slug": made_by,
                        "label": "만든 곳",
                        "src_type_slugs": [tool],
                        "dst_type_slugs": [company],
                    }
                ],
            },
            "objects": [
                {
                    "type_slug": company,
                    "workspace_slug": workspace,
                    "rows": [{"key": "C-1", "label": "미국사"}],
                }
            ],
            "apply": True,
        },
        {"company": company, "tool": tool, "made_by": made_by},
    )


def _rows(client: TestClient, who: Signed, type_slug: str) -> list[dict[str, Any]]:
    got = client.get(f"/api/objects/{type_slug}", headers=who.headers)
    return list(got.json()["items"]) if got.status_code == 200 else []


def _undo(
    client: TestClient, who: Signed, run_id: str, *, apply: bool = False
) -> dict[str, Any]:
    started = client.post(
        f"/api/bundles/runs/{run_id}/undo", params={"apply": apply}, headers=who.headers
    )
    assert started.status_code == 202, started.text
    done = finish_job(client, who, started.json())
    assert done["status"] == "done", done
    return dict(done["result"])


def test_한_판을_통째로_되돌린다(client: TestClient, admin: Signed) -> None:
    """**백필 한 번을 되돌릴 길이 없었다.**

    수만 줄을 넣은 뒤 원천의 열을 잘못 맞춘 것을 알아도, 화면에서 객체를 하나씩 고치는 길밖에
    없었다. 감사 기록으로도 안 된다 — 백필은 `audit="summary"` 로 돌아 줄마다의 기록이 아예
    없다(그것이 켜진 이유다).
    """
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True

    # 백필 — 객체 둘과 선 하나. 줄마다의 기록은 남기지 않는다(백필이 그렇게 돈다).
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [
                        {"key": "T-1", "label": "툴1", "vendor": "C-1"},
                        {"key": "T-2", "label": "툴2"},
                    ],
                }
            ],
            "relations": [
                {
                    "type_slug": names["tool"],
                    "rows": [{"src": "T-1", "relation": names["made_by"], "dst": "C-1"}],
                }
            ],
            "apply": True,
            "audit": "summary",
            "events": "summary",
        },
    )
    assert loaded["applied"] is True, loaded
    run_id = loaded["run_id"]
    assert run_id, loaded
    assert {one["key"] for one in _rows(client, admin, names["tool"])} == {"T-1", "T-2"}

    # 목록에 그 판이 있고 되돌릴 수 있다고 말한다.
    runs = client.get("/api/bundles/runs", headers=admin.headers).json()
    mine = next(one for one in runs if one["id"] == run_id)
    assert mine["undoable"] is True and names["tool"] in mine["label"], mine

    # 계획 — 아직 아무것도 안 되돌린다.
    plan = _undo(client, admin, run_id)
    assert plan["ok"] is True and plan["applied"] is False, plan
    assert plan["counts"]["delete"] == 3, plan["counts"]
    assert {one["key"] for one in _rows(client, admin, names["tool"])} == {"T-1", "T-2"}

    # 되돌린다.
    done = _undo(client, admin, run_id, apply=True)
    assert done["applied"] is True and done["ok"] is True, done
    assert _rows(client, admin, names["tool"]) == []
    # 앞 판이 넣은 기업은 그대로다 — 되돌린 것은 그 판뿐이다.
    assert {one["key"] for one in _rows(client, admin, names["company"])} == {"C-1"}

    # 두 번은 안 된다.
    again = client.post(
        f"/api/bundles/runs/{run_id}/undo", params={"apply": True}, headers=admin.headers
    )
    assert again.status_code == 409, again.text
    assert "이미 되돌린" in again.json()["error"]["message"]


def test_고친_값은_넣기_전으로_돌아간다(client: TestClient, admin: Signed) -> None:
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    first = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "note": "처음"}],
                }
            ],
            "apply": True,
        },
    )
    assert first["applied"] is True

    second = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1 고침", "note": "두번째"}],
                }
            ],
            "apply": True,
        },
    )
    assert second["counts"]["objects_update"] == 1, second["counts"]

    done = _undo(client, admin, second["run_id"], apply=True)
    assert done["applied"] is True, done
    made = _rows(client, admin, names["tool"])[0]
    assert made["label"] == "툴1", made
    detail = client.get(
        f"/api/objects/{names['tool']}/{made['id']}", headers=admin.headers
    ).json()
    assert detail["object"]["properties"]["note"] == "처음", detail["object"]["properties"]


def test_그_사이_남이_고친_줄은_안_되돌린다(client: TestClient, admin: Signed) -> None:
    """**남의 변경을 조용히 덮는 것이 되돌리지 않는 것보다 나쁘다.**"""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "note": "처음"}],
                }
            ],
            "apply": True,
        },
    )
    second = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "note": "두번째"}],
                }
            ],
            "apply": True,
        },
    )
    made = _rows(client, admin, names["tool"])[0]
    # 그 뒤에 사람이 화면에서 고쳤다.
    changed = client.patch(
        f"/api/objects/{names['tool']}/{made['id']}",
        json={"properties": {"note": "사람이 고침"}},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text

    plan = _undo(client, admin, second["run_id"])
    row = next(one for one in plan["rows"] if one["action"] == "unchanged")
    assert "그 뒤에" in row["message"] and "안 되돌립니다" in row["message"], row

    done = _undo(client, admin, second["run_id"], apply=True)
    assert done["applied"] is True, done
    detail = client.get(
        f"/api/objects/{names['tool']}/{made['id']}", headers=admin.headers
    ).json()
    assert detail["object"]["properties"]["note"] == "사람이 고침"


def test_밖에서_가리키면_안_지운다(client: TestClient, admin: Signed) -> None:
    """이 판이 만든 객체를 그 뒤에 누가 가리켰으면, 지우면 그 참조가 빈 칸이 된다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["company"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "C-9", "label": "새 기업"}],
                }
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True
    fresh = next(one for one in _rows(client, admin, names["company"]) if one["key"] == "C-9")

    # 그 뒤에 사람이 그 기업을 가리키는 툴을 만들었다.
    made = client.post(
        f"/api/objects/{names['tool']}",
        json={
            "label": "사람이 만든 툴",
            "key": "T-9",
            "properties": {"vendor": fresh["id"]},
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text

    plan = _undo(client, admin, loaded["run_id"])
    row = next(one for one in plan["rows"] if one["label"].endswith("새 기업"))
    assert row["action"] == "unchanged", row
    assert "가리켜 안 지웁니다" in row["message"], row
    done = _undo(client, admin, loaded["run_id"], apply=True)
    assert done["applied"] is True, done
    assert {one["key"] for one in _rows(client, admin, names["company"])} == {"C-1", "C-9"}


def test_남의_판은_못_되돌린다(client: TestClient, admin: Signed, member: Signed) -> None:
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": names["tool"],
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1"}],
                }
            ],
            "apply": True,
        },
    )
    denied = client.post(f"/api/bundles/runs/{loaded['run_id']}/undo", headers=member.headers)
    assert denied.status_code == 403, denied.text
    # 남의 판은 목록에도 안 보인다.
    mine = client.get("/api/bundles/runs", headers=member.headers).json()
    assert loaded["run_id"] not in {one["id"] for one in mine}


# --- 전부 아니면 무 · 다시 잇기 · 만든 것 지우기 (2026-10-08) -------------------------


def _tools(
    client: TestClient, who: Signed, tool: str, rows: list[dict[str, Any]], **more: Any
) -> dict[str, Any]:
    loaded = bundle_import(
        client,
        who,
        {
            "objects": [{"type_slug": tool, "workspace_slug": who.workspace, "rows": rows}],
            "apply": True,
            **more,
        },
    )
    assert loaded["applied"] is True, loaded
    return loaded


def _links(
    client: TestClient, who: Signed, tool: str, rows: list[dict[str, Any]], mode: str = "add"
) -> dict[str, Any]:
    loaded = bundle_import(
        client,
        who,
        {"relations": [{"type_slug": tool, "rows": rows, "mode": mode}], "apply": True},
    )
    assert loaded["applied"] is True, loaded
    return loaded


def _edges(client: TestClient, who: Signed, tool: str, object_id: str) -> set[str]:
    """그 객체에서 나가는 선의 도착점 이름."""
    got = client.get(f"/api/objects/{tool}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return {one["object_label"] for one in got.json()["related"] if one["outgoing"] is True}


def test_오류_줄이_있으면_앞_줄도_안_되돌린다(client: TestClient, admin: Signed) -> None:
    """**`apply=true` 로 곧장 부르면 일부만 커밋되고 「적용 안 됨」 이라 말했다.**

    거꾸로 읽으며 줄마다 flush 하는데, 오류 줄을 만나도 루프가 계속 돌았고 워커는 결과가
    무엇이든 커밋했다. 이 판이 만든 객체는 지워지고, 값을 되돌릴 줄은 오류인 채로 남았다 —
    판은 「되돌리지 않음」 이라 다시 되돌릴 수도 없었다.
    """
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    made = client.post(
        f"/api/ontology/types/{tool}/properties",
        json={
            "key": "grade",
            "label": "등급",
            "data_type": "enum",
            "enum_options": ["A", "B"],
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "grade": "A"}])
    # 이 판은 T-1 의 등급을 B 로 고치고 T-2 를 새로 만든다 — 거꾸로 읽으면 T-2 를 먼저 지운다.
    second = _tools(
        client,
        admin,
        tool,
        [{"key": "T-1", "label": "툴1", "grade": "B"}, {"key": "T-2", "label": "툴2"}],
    )
    # 그 뒤 관리자가 고를 값 A 를 뺐다 — T-1 을 A 로 되돌리는 줄은 지금 정의에 안 맞는다.
    narrowed = client.patch(
        f"/api/ontology/types/{tool}/properties/grade",
        json={"key": "grade", "label": "등급", "data_type": "enum", "enum_options": ["B"]},
        headers=admin.headers,
    )
    assert narrowed.status_code == 200, narrowed.text

    done = _undo(client, admin, second["run_id"], apply=True)
    assert done["applied"] is False and done["ok"] is False, done
    assert any(one["action"] == "error" for one in done["rows"]), done["rows"]
    # 앞 줄(T-2 지우기)도 안 바뀌었다.
    assert {one["key"] for one in _rows(client, admin, tool)} == {"T-1", "T-2"}
    runs = client.get("/api/bundles/runs", headers=admin.headers).json()
    mine = next(one for one in runs if one["id"] == second["run_id"])
    assert mine["undoable"] is True and mine["undone_at"] is None, mine


def _moved(client: TestClient, admin: Signed) -> tuple[dict[str, str], str, str]:
    """툴 T-1 의 소속을 맞춤(`replace`)으로 미국사 → 한국사로 옮긴 판 — (이름들, 판, T-1 id).

    맞춤은 새 선을 이은 뒤 옛 선을 끊는다. 소속은 그때 「여럿」 이었다 — 「하나만」 이면 새
    선을 잇는 자리에서 막혀 옮기지 못한다.
    """
    base, names = _world(admin.workspace)
    owner = _uniq("ownedby")
    base["ontology"]["relation_types"].append(
        {
            "slug": owner,
            "label": "소속",
            "src_type_slugs": [names["tool"]],
            "dst_type_slugs": [names["company"]],
        }
    )
    base["objects"][0]["rows"].extend(
        [{"key": "C-2", "label": "한국사"}, {"key": "C-3", "label": "일본사"}]
    )
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    _links(client, admin, tool, [{"src": "T-1", "relation": owner, "dst": "C-1"}])
    moved = _links(
        client, admin, tool, [{"src": "T-1", "relation": owner, "dst": "C-2"}], mode="replace"
    )
    t1 = str(_rows(client, admin, tool)[0]["id"])
    assert _edges(client, admin, tool, t1) == {"한국사"}
    return {**names, "owner": owner}, str(moved["run_id"]), t1


def _tighten(client: TestClient, admin: Signed, slug: str) -> None:
    """그 뒤 관리자가 소속을 「하나만」 으로 조였다."""
    tightened = client.patch(
        f"/api/ontology/relation-types/{slug}",
        json={"cardinality": "many_to_one"},
        headers=admin.headers,
    )
    assert tightened.status_code == 200, tightened.text


def test_되돌리며_끊을_선은_개수_제약에_안_센다(client: TestClient, admin: Signed) -> None:
    """**거꾸로 읽으면 옛 선을 먼저 되살린다** — 그때 새 선은 아직 있지만 곧 이 되돌리기가
    끊는다. 그것을 막는 것으로 세면 「하나만」 으로 조인 관계의 판은 하나도 못 되돌린다."""
    names, run_id, t1 = _moved(client, admin)
    tool = names["tool"]
    _tighten(client, admin, names["owner"])

    plan = _undo(client, admin, run_id)
    assert plan["ok"] is True, plan["rows"]
    done = _undo(client, admin, run_id, apply=True)
    assert done["applied"] is True, done
    assert _edges(client, admin, tool, t1) == {"미국사"}


def test_같은_선이_다시_이어졌으면_그대로_둔다(client: TestClient, admin: Signed) -> None:
    """그 사이 **같은 선이 새 id 로** 이어졌으면, 되살리면 유일 제약에 걸려 작업이 죽었다 —
    그 판은 영영 못 되돌렸다."""
    base, names = _world(admin.workspace)
    base["objects"][0]["rows"].append({"key": "C-2", "label": "한국사"})
    assert bundle_import(client, admin, base)["applied"] is True
    tool, made_by = names["tool"], names["made_by"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    _links(client, admin, tool, [{"src": "T-1", "relation": made_by, "dst": "C-1"}])
    moved = _links(
        client,
        admin,
        tool,
        [{"src": "T-1", "relation": made_by, "dst": "C-2"}],
        mode="replace",
    )
    t1 = _rows(client, admin, tool)[0]["id"]
    c1 = next(
        one["id"] for one in _rows(client, admin, names["company"]) if one["key"] == "C-1"
    )
    # 사람이 끊긴 선을 손으로 다시 이었다(새 id).
    again = client.post(
        f"/api/objects/{tool}/{t1}/relations",
        json={"relation": made_by, "dst_object_id": c1},
        headers=admin.headers,
    )
    assert again.status_code == 201, again.text

    done = _undo(client, admin, moved["run_id"], apply=True)
    assert done["applied"] is True, done
    row = next(one for one in done["rows"] if "미국사" in one["label"])
    assert row["action"] == "unchanged" and "이미" in row["message"], row
    assert _edges(client, admin, tool, t1) == {"미국사"}


def test_되살리면_개수_제약을_깨는_선은_오류다(client: TestClient, admin: Signed) -> None:
    """**「하나만」 관계에 둘째가 조용히 들어갔다** — 되살리기가 id 로만 있나를 보고 개수
    제약 · 순환 · 관계 종류를 안 봤다. 오류 줄이고, 계획에도 같은 말이 뜬다."""
    names, run_id, t1 = _moved(client, admin)
    tool, owner = names["tool"], names["owner"]
    moved = {"run_id": run_id}
    # 그 뒤 사람이 C-2 선을 끊고 C-3 에 이었다 — 이 판 밖의 선이다.
    profile = client.get(f"/api/objects/{tool}/{t1}", headers=admin.headers).json()
    edge = next(one for one in profile["related"] if one["object_label"] == "한국사")
    cut = client.delete(
        f"/api/objects/{tool}/{t1}/relations/{edge['relation_id']}", headers=admin.headers
    )
    assert cut.status_code == 204, cut.text
    c3 = next(
        one["id"] for one in _rows(client, admin, names["company"]) if one["key"] == "C-3"
    )
    linked = client.post(
        f"/api/objects/{tool}/{t1}/relations",
        json={"relation": owner, "dst_object_id": c3},
        headers=admin.headers,
    )
    assert linked.status_code == 201, linked.text
    _tighten(client, admin, owner)

    plan = _undo(client, admin, moved["run_id"])
    assert plan["ok"] is False, plan["rows"]
    row = next(one for one in plan["rows"] if "미국사" in one["label"])
    assert row["action"] == "error" and "하나만" in row["message"], row
    done = _undo(client, admin, moved["run_id"], apply=True)
    assert done["applied"] is False, done
    assert _edges(client, admin, tool, t1) == {"일본사"}


def test_만든_객체도_그_사이_고쳤으면_안_지운다(client: TestClient, admin: Signed) -> None:
    """문서는 「남의 변경을 덮지 않는다」 고 약속하는데 **만든 줄에는 그 검사가 없었다** —
    사람이 그 뒤 고친 객체를 통째로 지웠다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    loaded = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    made = _rows(client, admin, tool)[0]
    changed = client.patch(
        f"/api/objects/{tool}/{made['id']}",
        json={"properties": {"note": "사람이 적음"}},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text

    plan = _undo(client, admin, loaded["run_id"])
    row = next(one for one in plan["rows"] if one["object_id"] == made["id"])
    assert row["action"] == "unchanged" and "고쳐져" in row["message"], row
    done = _undo(client, admin, loaded["run_id"], apply=True)
    assert done["applied"] is True, done
    assert [one["key"] for one in _rows(client, admin, tool)] == ["T-1"]


def test_원_표에서_오는_선이_있으면_안_지운다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """원 표(계정 · 부서)가 출발점인 선은 **이 객체가 도착점**이다 — 출발점만 봐서, 지우면 그
    선이 가리킬 곳 없이 남았다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    loaded = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    made = _rows(client, admin, tool)[0]
    db.add(
        ObjectLink(
            src_type="user",
            src_id=uuid.uuid4(),
            dst_type=tool,
            dst_id=uuid.UUID(made["id"]),
            relation=names["made_by"],
        )
    )
    db.commit()

    plan = _undo(client, admin, loaded["run_id"])
    row = next(one for one in plan["rows"] if one["object_id"] == made["id"])
    assert row["action"] == "unchanged" and "가리켜 안 지웁니다" in row["message"], row


def test_되살리면_순환이_생기는_선은_오류다(client: TestClient, admin: Signed) -> None:
    """순환을 막는 관계에 **돌아오는 길**이 그 사이 생겼으면, 끊었던 선을 되살리는 순간 트리가
    무한히 돈다 — 되살리기가 그것을 안 봤다."""
    base, names = _world(admin.workspace)
    follows = _uniq("follows")
    base["ontology"]["relation_types"].append(
        {
            "slug": follows,
            "label": "뒤따름",
            "transitive": True,
            "acyclic": True,
            "src_type_slugs": [names["tool"]],
            "dst_type_slugs": [names["tool"]],
        }
    )
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(
        client,
        admin,
        tool,
        [{"key": f"T-{n}", "label": f"툴{n}"} for n in (1, 2, 3)],
    )
    _links(client, admin, tool, [{"src": "T-1", "relation": follows, "dst": "T-2"}])
    moved = _links(
        client,
        admin,
        tool,
        [{"src": "T-1", "relation": follows, "dst": "T-3"}],
        mode="replace",
    )
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    # 그 뒤 사람이 T-2 → T-1 을 이었다 — T-1 → T-2 가 되살아나면 고리다.
    back = client.post(
        f"/api/objects/{tool}/{ids['T-2']}/relations",
        json={"relation": follows, "dst_object_id": ids["T-1"]},
        headers=admin.headers,
    )
    assert back.status_code == 201, back.text

    plan = _undo(client, admin, moved["run_id"])
    row = next(one for one in plan["rows"] if one["label"].endswith("툴2"))
    assert row["action"] == "error" and "순환" in row["message"], plan["rows"]
    done = _undo(client, admin, moved["run_id"], apply=True)
    assert done["applied"] is False, done
    assert _edges(client, admin, tool, ids["T-1"]) == {"툴3"}


# --- 계획도 적용과 같은 셈 · 그 사이 다른 객체가 가져간 별칭 (2026-12-19 점검) ------------


def _plan_then_apply(
    client: TestClient, who: Signed, run_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """되돌리기를 **계획 → 그 계획의 적용(지문)** 으로 — 정제 키트의 `run_undo_apply` 와 화면
    「작업」 의 「적용」 이 가는 길. (계획 작업, 적용 작업)."""
    started = client.post(f"/api/bundles/runs/{run_id}/undo", headers=who.headers)
    assert started.status_code == 202, started.text
    plan = finish_job(client, who, started.json())
    assert plan["status"] == "done", plan
    applied = client.post(f"/api/jobs/{plan['id']}/apply", headers=who.headers)
    assert applied.status_code == 202, applied.text
    return plan, finish_job(client, who, applied.json())


def _detail(client: TestClient, who: Signed, slug: str, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{slug}/{object_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["object"])


def test_참조를_새_객체로_고친_판도_확인한_계획대로_되돌린다(
    client: TestClient, admin: Signed
) -> None:
    """**계획을 확인하고 적용하는 길이 늘 「그 사이에 누군가 바꿨습니다」(JOBS-20) 였다.**

    판이 새 기업 C-9 를 만들고(앞 배치) 기존 툴 T-1 의 개발사 칸을 C-9 로 고쳤다(뒤 배치).
    거꾸로 읽으면 T-1 을 먼저 되돌린다 — 적용은 그때 T-1 → C-9 참조가 사라져 C-9 를 지우는데,
    계획은 아무것도 안 바꾸니 그 참조가 그대로 보여 C-9 를 「다른 객체의 칸 1건 이 이것을
    가리켜 안 지웁니다」 로 적었다. 두 결과의 지문이 달라, 아무도 안 바꿨는데 매번 실패했다.
    """
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "vendor": "C-1"}])
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": company,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "C-9", "label": "새 기업"}],
                },
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "vendor": "C-9"}],
                },
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    row = next(one for one in plan["result"]["rows"] if one["label"].endswith("새 기업"))
    # 계획도 적용과 같은 셈이다 — T-1 을 되돌리면 C-9 를 가리키는 칸이 없다.
    assert row["action"] == "delete", plan["result"]["rows"]
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    companies = {one["key"]: one["id"] for one in _rows(client, admin, company)}
    assert set(companies) == {"C-1"}
    t1 = next(one for one in _rows(client, admin, tool) if one["key"] == "T-1")
    assert _detail(client, admin, tool, t1["id"])["properties"]["vendor"] == companies["C-1"]


def test_되돌리기_계획은_해_보고_거둬_아무것도_남기지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """계획도 실제로 되돌려 보고 세이브포인트로 거둔다 — 그 사이 쓴 감사 기록 · 바깥 알림
    (웹훅 · 지켜보기)이 남으면 일어나지 않은 되돌리기를 알리는 것이다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "처음"}])
    loaded = _tools(
        client,
        admin,
        tool,
        [{"key": "T-1", "label": "툴1", "note": "두번째"}, {"key": "T-2", "label": "툴2"}],
    )
    ids = {one["key"]: uuid.UUID(one["id"]) for one in _rows(client, admin, tool)}

    def undone() -> tuple[list[str], int]:
        """(들은 되돌리기 알림, 남은 되돌리기 감사 기록 수)."""
        written = db.scalar(
            select(func.count())
            .select_from(AuditEntry)
            .where(
                AuditEntry.reason == "묶음 한 판 되돌리기",
                AuditEntry.target_id.in_(list(ids.values())),
            )
        )
        return [one.action for one in heard if one.reason == "묶음 한 판 되돌리기"], int(
            written or 0
        )

    heard: list[events.ChangeEvent] = []
    events.register_listener(heard.extend)
    try:
        plan = _undo(client, admin, loaded["run_id"])
        assert (plan["counts"]["update"], plan["counts"]["delete"]) == (1, 1), plan
        assert undone() == ([], 0)
        assert {one["key"] for one in _rows(client, admin, tool)} == {"T-1", "T-2"}
        assert _detail(client, admin, tool, str(ids["T-1"]))["properties"]["note"] == "두번째"
        # 적용이면 남고 알린다 — 위의 「없음」 이 듣는 자리가 없어서가 아니다.
        assert _undo(client, admin, loaded["run_id"], apply=True)["applied"] is True
        actions, written = undone()
        assert {"object.update", "object.delete"} <= set(actions) and written == 2, actions
    finally:
        events._listeners.remove(heard.extend)


def test_한_판이_같은_객체를_두_번_고쳤어도_확인한_계획대로_되돌린다(
    client: TestClient, admin: Signed
) -> None:
    """같은 판이 같은 객체를 두 배치에서 두 번 고쳤으면, 거꾸로 읽어 뒤의 고침을 먼저 되돌려야
    앞의 고침이 「그 사이 바뀌지 않음」 이 된다 — 계획은 그것을 안 되돌려 앞 줄을 「그 뒤에
    바뀌어 안 되돌립니다」 로 적었고, 적용은 되돌려 지문이 갈렸다(E1 과 같은 모양)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "처음"}])
    twice = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "note": "가운데"}],
                },
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1", "note": "마지막"}],
                },
            ],
            "apply": True,
        },
    )
    assert twice["applied"] is True, twice

    plan, done = _plan_then_apply(client, admin, twice["run_id"])
    assert [one["action"] for one in plan["result"]["rows"]] == ["update", "update"], plan
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    t1 = _rows(client, admin, tool)[0]
    assert _detail(client, admin, tool, t1["id"])["properties"]["note"] == "처음"


def test_판이_만들고_또_고친_객체도_그_뒤_남이_고쳤으면_안_지운다(
    client: TestClient, admin: Signed
) -> None:
    """같은 판이 툴을 만들고(앞 배치) 또 고쳤는데(뒤 배치), 그 뒤 사람이 툴의 이름을 고쳤다.
    되돌리기가 고침 줄을 먼저 되돌리면 툴의 수정 시각이 지금이 되어, 만든 줄이 사람의 고침을
    못 보고 툴을 지웠다 — 사람이 지은 이름이 함께 사라졌다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    ws = admin.workspace
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": ws,
                    "rows": [{"key": "T-9", "label": "새 툴", "note": "처음"}],
                },
                {
                    "type_slug": tool,
                    "workspace_slug": ws,
                    "rows": [{"key": "T-9", "label": "새 툴", "note": "나중"}],
                },
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    t9 = _rows(client, admin, tool)[0]
    renamed = client.patch(
        f"/api/objects/{tool}/{t9['id']}",
        json={"label": "사람이 지은 이름"},
        headers=admin.headers,
    )
    assert renamed.status_code == 200, renamed.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    rows = plan["result"]["rows"]
    assert [one["action"] for one in rows] == ["update", "unchanged"], rows
    assert "고쳐져" in rows[1]["message"], rows
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    kept = _detail(client, admin, tool, t9["id"])
    assert (kept["label"], kept["properties"]["note"]) == ("사람이 지은 이름", "처음"), kept


def _kept_with_vendor(
    client: TestClient, admin: Signed, names: dict[str, str], batches: list[dict[str, Any]]
) -> None:
    """판이 기업 C-9 · 그것을 가리키는 툴 T-9 를 만들고(`batches`), 그 뒤 사람이 T-9 를 고친
    뒤 되돌린다 — T-9 는 남으므로 C-9 도 남아 T-9 의 칸이 산 객체를 가리켜야 한다."""
    tool, company = names["tool"], names["company"]
    loaded = bundle_import(client, admin, {"objects": batches, "apply": True})
    assert loaded["applied"] is True, loaded
    t9 = next(one for one in _rows(client, admin, tool) if one["key"] == "T-9")
    changed = client.patch(
        f"/api/objects/{tool}/{t9['id']}",
        json={"properties": {"note": "사람이 적음"}},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    rows = plan["result"]["rows"]
    kept = [one for one in rows if one["label"].endswith("새 기업")]
    assert [one["action"] for one in kept] == ["unchanged"], rows
    assert "가리켜 안 지웁니다" in kept[0]["message"], rows
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    companies = {one["key"]: one["id"] for one in _rows(client, admin, company)}
    assert "C-9" in companies, companies
    assert _detail(client, admin, tool, t9["id"])["properties"]["vendor"] == companies["C-9"]


def test_남기는_객체가_가리키는_같은_판의_객체는_안_지운다(
    client: TestClient, admin: Signed
) -> None:
    """이 판이 만든 툴이 그 뒤 고쳐져 「그 뒤에 고쳐져 안 지웁니다」 로 남는데, 그 툴이
    가리키는 같은 판의 기업은 「함께 지울 것」 끼리의 참조라며 지웠다 — 남은 툴의 개발사 칸이
    지운 객체를 가리켰다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    ws = admin.workspace
    _kept_with_vendor(
        client,
        admin,
        names,
        [
            {
                "type_slug": company,
                "workspace_slug": ws,
                "rows": [{"key": "C-9", "label": "새 기업"}],
            },
            {
                "type_slug": tool,
                "workspace_slug": ws,
                "rows": [{"key": "T-9", "label": "새 툴", "vendor": "C-9"}],
            },
        ],
    )


def test_판이_뒤_배치에서_이은_참조도_남는_객체면_센다(
    client: TestClient, admin: Signed
) -> None:
    """툴을 먼저 만들고(앞 배치) 기업을 만든 뒤(가운데) 툴의 칸을 그 기업으로 고친 판(뒤
    배치) — 그 뒤 사람이 툴을 고쳐 툴의 고침 줄은 「그 뒤에 바뀌어 안 되돌립니다」 다. 기업을
    볼 때 툴의 만든 줄은 아직 안 봤어도, 툴은 남으므로 그 칸을 센다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    ws = admin.workspace
    _kept_with_vendor(
        client,
        admin,
        names,
        [
            {
                "type_slug": tool,
                "workspace_slug": ws,
                "rows": [{"key": "T-9", "label": "새 툴"}],
            },
            {
                "type_slug": company,
                "workspace_slug": ws,
                "rows": [{"key": "C-9", "label": "새 기업"}],
            },
            {
                "type_slug": tool,
                "workspace_slug": ws,
                "rows": [{"key": "T-9", "label": "새 툴", "vendor": "C-9"}],
            },
        ],
    )


def test_판_뒤에_사람이_앞_배치의_객체를_뒤_배치의_객체로_이었으면_둘_다_남긴다(
    client: TestClient, admin: Signed
) -> None:
    """판이 툴 T-9 를 만들고(앞 배치) 기업 C-9 를 만든 뒤(뒤 배치), 사람이 T-9 의 개발사를
    C-9 로 수정했다 — 거꾸로 읽으면 C-9 의 줄이 T-9 의 만든 줄보다 먼저 온다. T-9 가 「그 뒤에
    고쳐져」 남는 것을 그 만든 줄에서야 알던 때는 C-9 를 「함께 지울 것」 끼리의 참조로 보고
    지웠고, 남은 T-9 의 개발사 칸이 지운 객체를 가리켰다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    ws = admin.workspace
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": ws,
                    "rows": [{"key": "T-9", "label": "새 툴"}],
                },
                {
                    "type_slug": company,
                    "workspace_slug": ws,
                    "rows": [{"key": "C-9", "label": "새 기업"}],
                },
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    t9 = next(one for one in _rows(client, admin, tool) if one["key"] == "T-9")
    c9 = next(one for one in _rows(client, admin, company) if one["key"] == "C-9")
    changed = client.patch(
        f"/api/objects/{tool}/{t9['id']}",
        json={"properties": {"vendor": c9["id"]}},
        headers=admin.headers,
    )
    assert changed.status_code == 200, changed.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    company_row, tool_row = plan["result"]["rows"]
    assert company_row["label"].endswith("새 기업"), plan["result"]["rows"]
    assert company_row["action"] == "unchanged", company_row
    assert "가리켜 안 지웁니다" in company_row["message"], company_row
    assert tool_row["action"] == "unchanged" and "고쳐져" in tool_row["message"], tool_row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert {one["key"] for one in _rows(client, admin, company)} == {"C-1", "C-9"}
    assert _detail(client, admin, tool, t9["id"])["properties"]["vendor"] == c9["id"]


def _pointed_later(workspace: str, names: dict[str, str]) -> list[dict[str, Any]]:
    """툴 T-9(개발사 C-1)를 만들고(앞) 기업 C-9 를 만든 뒤(가운데) T-9 의 개발사를 C-9 로
    고치는(뒤) 배치들 — 만든 줄 차례로는 T-9 가 C-9 보다 앞인데 T-9 가 C-9 를 가리킨다."""
    tool, company = names["tool"], names["company"]
    return [
        {
            "type_slug": tool,
            "workspace_slug": workspace,
            "rows": [{"key": "T-9", "label": "새 툴", "vendor": "C-1"}],
        },
        {
            "type_slug": company,
            "workspace_slug": workspace,
            "rows": [{"key": "C-9", "label": "새 기업"}],
        },
        {
            "type_slug": tool,
            "workspace_slug": workspace,
            "rows": [{"key": "T-9", "label": "새 툴", "vendor": "C-9"}],
        },
    ]


def test_고침_줄이_그대로여도_지울_객체가_가리키던_같은_판의_객체는_함께_지운다(
    client: TestClient, admin: Signed
) -> None:
    """판이 툴 T-9 를 만들고 기업 C-9 를 만든 뒤 T-9 의 개발사를 C-1 에서 C-9 로 고쳤는데,
    그 뒤 C-1 이 삭제돼 T-9 의 고침 줄은 「그대로」 다(가리키던 객체를 찾을 수 없다). 그
    고침 줄에서 T-9 를 「함께 지울 것」 에서 빼던 때는 C-9 를 「가리켜 안 지웁니다」 로
    남기고, 아무도 안 고친 T-9 는 만든 줄이 지웠다 — 아무도 안 가리키는 C-9 만 틀린 까닭을
    단 채 남았고, 이미 되돌린 판이라 다시 되돌릴 수도 없었다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    loaded = bundle_import(
        client, admin, {"objects": _pointed_later(admin.workspace, names), "apply": True}
    )
    assert loaded["applied"] is True, loaded
    c1 = next(one for one in _rows(client, admin, company) if one["key"] == "C-1")
    gone = client.delete(f"/api/objects/{company}/{c1['id']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    rows = plan["result"]["rows"]
    assert [one["action"] for one in rows] == ["unchanged", "delete", "delete"], rows
    assert "찾을 수 없게 되어" in rows[0]["message"], rows
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _rows(client, admin, tool) == []
    assert _rows(client, admin, company) == []


def test_막는_것으로만_남는_객체가_가리키는_같은_판의_객체도_다시_셈해_남긴다(
    client: TestClient, admin: Signed
) -> None:
    """위와 같은 판인데 그 뒤 사람이 T-9 에서 다른 기업 C-2 로 관계도 연결했다 — T-9 는 그
    관계에 막혀 남지만 그것은 T-9 의 만든 줄에 닿아서야 안다. 그보다 먼저 온 C-9 의 줄은 T-9 를
    「함께 지울 것」 으로 보고 지운 뒤라, 그대로 두면 남은 T-9 의 개발사 칸이 지운 객체를
    가리킨다. T-9 를 남을 것으로 알고 처음부터 다시 셈해 C-9 도 남긴다 — 배치 차례가 반대인
    판(남는 툴의 만든 줄이 먼저 온다)과 같은 결과다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    other = client.post(
        f"/api/objects/{company}",
        json={"label": "다른 기업", "key": "C-2"},
        headers=admin.headers,
    )
    assert other.status_code == 201, other.text
    loaded = bundle_import(
        client, admin, {"objects": _pointed_later(admin.workspace, names), "apply": True}
    )
    assert loaded["applied"] is True, loaded
    found = {one["key"]: one["id"] for one in _rows(client, admin, company)}
    t9 = next(one for one in _rows(client, admin, tool) if one["key"] == "T-9")
    gone = client.delete(f"/api/objects/{company}/{found['C-1']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    linked = _link(client, admin, tool, t9["id"], names["made_by"], found["C-2"])
    assert linked.status_code == 201, linked.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    rows = plan["result"]["rows"]
    assert [one["action"] for one in rows] == ["unchanged", "unchanged", "unchanged"], rows
    assert rows[1]["label"].endswith("새 기업"), rows
    assert "가리켜 안 지웁니다" in rows[1]["message"], rows
    assert "관계 1건" in rows[2]["message"], rows
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert {one["key"] for one in _rows(client, admin, company)} == {"C-2", "C-9"}
    assert _detail(client, admin, tool, t9["id"])["properties"]["vendor"] == found["C-9"]


def test_다시_셀_만큼_다_셌는데도_남는_객체가_가리키면_그_줄을_오류로_둔다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """다시 세는 횟수에는 끝이 있다 — 셀 때마다 판 전체를 다시 되돌려 보기 때문이다. 다
    셌는데도 남는 객체가 지운 객체를 가리키면 그 줄을 오류로 두고 아무것도 안 되돌린다. 남는
    객체가 이 판이 만든 것이면 이름으로 말한다(위와 같은 판 — 다시 세지 않게 해 둔다)."""
    monkeypatch.setattr(undo, "_RECOUNTS", 0)
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    other = client.post(
        f"/api/objects/{company}",
        json={"label": "다른 기업", "key": "C-2"},
        headers=admin.headers,
    )
    assert other.status_code == 201, other.text
    loaded = bundle_import(
        client, admin, {"objects": _pointed_later(admin.workspace, names), "apply": True}
    )
    assert loaded["applied"] is True, loaded
    found = {one["key"]: one["id"] for one in _rows(client, admin, company)}
    t9 = next(one for one in _rows(client, admin, tool) if one["key"] == "T-9")
    gone = client.delete(f"/api/objects/{company}/{found['C-1']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text
    linked = _link(client, admin, tool, t9["id"], names["made_by"], found["C-2"])
    assert linked.status_code == 201, linked.text

    done = _undo(client, admin, loaded["run_id"], apply=True)
    rows = done["rows"]
    assert [one["action"] for one in rows] == ["unchanged", "error", "unchanged"], rows
    assert rows[1]["label"].endswith("새 기업"), rows
    assert f"남는 객체({tool}:새 툴)의 칸이 이것을 가리켜" in rows[1]["message"], rows
    assert done["applied"] is False, done
    assert {one["key"] for one in _rows(client, admin, company)} == {"C-2", "C-9"}
    assert _detail(client, admin, tool, t9["id"])["properties"]["vendor"] == found["C-9"]


def test_다시_셈해도_못_푸는_지운_객체는_그_줄을_오류로_둔다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """지운 객체를 남는 객체가 아직 가리키는데 다시 셈해 풀 수 없으면(가리키는 쪽이 이 판이
    만든 객체가 아니다 — 줄의 판정상 생기지 않는 일이다) 끝없이 다시 세지 않고 그 줄을 오류로
    두어 아무것도 안 되돌린다. 못 보는 객체일 수 있어 이름 없이 센다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    company = names["company"]
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": company,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "C-9", "label": "새 기업"}],
                }
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    stranger = uuid.uuid4()
    real = undo._dangling

    def dangling(
        db: Session, entries: list[Any], rows: list[Any]
    ) -> dict[int, set[uuid.UUID]]:
        found = real(db, entries, rows)
        for index, row in enumerate(rows):
            if row.action == "delete":
                found.setdefault(index, set()).add(stranger)
        return found

    monkeypatch.setattr(undo, "_dangling", dangling)
    done = _undo(client, admin, loaded["run_id"], apply=True)
    [row] = done["rows"]
    assert row["action"] == "error", row
    assert "남는 객체(1건)의 칸이 이것을 가리켜 삭제하지 못합니다" in row["message"], row
    assert done["applied"] is False, done
    assert "C-9" in {one["key"] for one in _rows(client, admin, company)}


def _aliases_of(client: TestClient, who: Signed, slug: str, object_id: str) -> list[str]:
    return list(_detail(client, who, slug, object_id)["aliases"])


def _realias(
    client: TestClient, who: Signed, tool: str, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """별칭을 **맞추는**(`replace`) 판 — 파일에 없는 별칭은 뺀다(허브 내보내기의 모양)."""
    loaded = bundle_import(
        client,
        who,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": who.workspace,
                    "rows": rows,
                    "aliases_mode": "replace",
                }
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    return loaded


def _give(
    client: TestClient, who: Signed, slug: str, object_id: str, values: list[str]
) -> None:
    """화면에서 별칭을 맞춘다(사람의 길)."""
    put = client.put(
        f"/api/objects/{slug}/{object_id}/aliases",
        json={"aliases": values},
        headers=who.headers,
    )
    assert put.status_code == 200, put.text


def test_그_사이_다른_객체가_가져간_별칭은_제외하고_되돌린다(
    client: TestClient, admin: Signed
) -> None:
    """**별칭 하나 때문에 되돌리기 작업이 통째로 실패했다**(OBJECTS-80).

    판이 T-1 의 별칭을 맞추며(`replace`) 「BT2041」 을 뺐고, 그 뒤 사람이 그것을 T-2 에
    붙였다. 계획은 지금 별칭이 판이 남긴 것과 같은지만 봐 「넣기 전 별칭으로 되돌립니다」 라
    했고, 적용은 그 별칭을 되살리다 거절당해 아무것도 안 되돌렸다 — 다시 미리 봐도 같았다.
    """
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(
        client,
        admin,
        tool,
        [
            {"key": "T-1", "label": "툴1", "aliases": ["BT2041", "옛이름"]},
            {"key": "T-2", "label": "툴2"},
        ],
    )
    moved = _realias(
        client, admin, tool, [{"key": "T-1", "label": "툴1", "aliases": ["새이름"]}]
    )
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    assert _aliases_of(client, admin, tool, ids["T-1"]) == ["새이름"]
    _give(client, admin, tool, ids["T-2"], ["BT2041"])

    plan, done = _plan_then_apply(client, admin, moved["run_id"])
    row = next(one for one in plan["result"]["rows"] if one["label"].endswith("별칭"))
    assert row["action"] == "update", row
    assert "「BT2041」" in row["message"] and "다른 객체가 사용" in row["message"], row
    assert "툴2" not in row["message"], row
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    # 판이 붙인 「새이름」 은 빠지고 「옛이름」 은 돌아온다 — 「BT2041」 은 그 뒤 붙인 T-2 의
    # 것이다.
    assert _aliases_of(client, admin, tool, ids["T-1"]) == ["옛이름"]
    assert _aliases_of(client, admin, tool, ids["T-2"]) == ["BT2041"]


def test_되돌릴_별칭을_모두_다른_객체가_쓰면_그_줄은_그대로_둔다(
    client: TestClient, admin: Signed
) -> None:
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(
        client,
        admin,
        tool,
        [
            {"key": "T-1", "label": "툴1", "aliases": ["BT2041", "유지"]},
            {"key": "T-2", "label": "툴2"},
        ],
    )
    # 이 판은 「BT2041」 만 뺐다.
    moved = _realias(
        client, admin, tool, [{"key": "T-1", "label": "툴1", "aliases": ["유지"]}]
    )
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    _give(client, admin, tool, ids["T-2"], ["BT2041"])

    plan, done = _plan_then_apply(client, admin, moved["run_id"])
    row = next(one for one in plan["result"]["rows"] if one["label"].endswith("별칭"))
    assert row["action"] == "unchanged", row
    assert "다른 객체가 사용하는 별칭 1개" in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _aliases_of(client, admin, tool, ids["T-1"]) == ["유지"]
    assert _aliases_of(client, admin, tool, ids["T-2"]) == ["BT2041"]


def test_한_판_안에서_옮긴_별칭도_확인한_계획대로_되돌린다(
    client: TestClient, admin: Signed
) -> None:
    """한 판이 별칭 「Q」 를 T-1 에서 빼고(앞 배치) T-2 에 붙였다(뒤 배치). 거꾸로 읽으면
    T-2 에서 먼저 떼므로 T-1 에 되살릴 때 「Q」 는 비어 있다 — 계획이 그 앞 줄의 일을 안 보면
    「Q」 를 「다른 객체가 사용」 으로 빼고, 적용은 되살려 지문이 갈린다. 계획도 앞 줄을 실제로
    되돌려 본다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(
        client,
        admin,
        tool,
        [
            {"key": "T-1", "label": "툴1", "aliases": ["Q", "하나"]},
            {"key": "T-2", "label": "툴2", "aliases": ["둘"]},
        ],
    )
    moved = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": rows,
                    "aliases_mode": "replace",
                }
                for rows in (
                    [{"key": "T-1", "label": "툴1", "aliases": ["하나"]}],
                    [{"key": "T-2", "label": "툴2", "aliases": ["둘", "Q"]}],
                )
            ],
            "apply": True,
        },
    )
    assert moved["applied"] is True, moved
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    assert _aliases_of(client, admin, tool, ids["T-2"]) == ["둘", "Q"]

    plan, done = _plan_then_apply(client, admin, moved["run_id"])
    assert {one["message"] for one in plan["result"]["rows"]} == {
        "넣기 전 별칭으로 되돌립니다"
    }
    assert done["status"] == "done", done
    assert done["result"]["applied"] is True, done["result"]
    assert sorted(_aliases_of(client, admin, tool, ids["T-1"])) == ["Q", "하나"]
    assert _aliases_of(client, admin, tool, ids["T-2"]) == ["둘"]


@pytest.fixture
def no_view_rules(db: Session) -> Iterator[None]:
    """열람 제한 규칙은 설치 전체에 걸린다 — 시험 앞뒤로 비운다(같은 DB 의 다른 시험에 새지
    않게, `test_view_restrictions.py` 와 같다)."""
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def test_별칭이_겹쳐도_못_보는_임자의_이름은_되돌리기에_적지_않는다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    monkeypatch: pytest.MonkeyPatch,
    no_view_rules: None,
) -> None:
    """판을 넣은 부서 관리자가 **못 보는 객체**(열람 제한의 값 규칙, ADR 0112)가 그 사이 별칭을
    가져갔다 — 적용의 겹침 오류(OBJECTS-80)가 보는 사람을 안 따지고 임자의 이름을 적어, 가린
    객체의 이름이 되돌린 사람의 작업 오류에 실렸다(조회를 안 좁힌 설치 · 전역 객체)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    level = client.post(
        f"/api/ontology/types/{tool}/properties",
        json={
            "key": "level",
            "label": "보안등급",
            "data_type": "enum",
            "enum_options": ["공개", "대외비"],
        },
        headers=admin.headers,
    )
    assert level.status_code == 201, level.text
    _tools(
        client,
        manager,
        tool,
        [
            {"key": "T-1", "label": "툴1", "aliases": ["BT2041", "옛이름"]},
            {"key": "T-3", "label": "툴3", "aliases": ["경합"]},
        ],
    )
    first = _realias(
        client, manager, tool, [{"key": "T-1", "label": "툴1", "aliases": ["새이름"]}]
    )
    second = _realias(
        client, manager, tool, [{"key": "T-3", "label": "툴3", "aliases": ["다른"]}]
    )
    secret = f"비밀툴{uuid.uuid4().hex[:6]}"
    hidden = client.post(
        f"/api/objects/{tool}",
        json={
            "label": secret,
            "key": "S-1",
            "workspace_slug": None,
            "properties": {"level": "대외비"},
        },
        headers=admin.headers,
    )
    assert hidden.status_code == 201, hidden.text
    _give(client, admin, tool, hidden.json()["id"], ["BT2041", "경합"])
    far = f"far-{uuid.uuid4().hex[:6]}"
    made = client.post(
        "/api/workspaces", json={"slug": far, "name": "먼 부서"}, headers=admin.headers
    )
    assert made.status_code == 201, made.text
    rule = client.post(
        "/api/ontology/view-restrictions",
        json={
            "type_slug": tool,
            "kind": "row",
            "key": "level",
            "values": ["대외비"],
            "workspaces": [far],
        },
        headers=admin.headers,
    )
    assert rule.status_code == 201, rule.text
    assert secret not in {one["label"] for one in _rows(client, manager, tool)}

    # 계획 → 적용: 그 별칭은 빼고 되돌린다. 어느 줄에도 못 보는 객체의 이름은 없다.
    plan, done = _plan_then_apply(client, manager, first["run_id"])
    assert secret not in json.dumps([plan, done], ensure_ascii=False), done.get("error")
    assert done["status"] == "done" and done["result"]["applied"] is True, done

    # 미리 본 뒤의 틈에 가져간 것처럼(겹침을 미리 못 봤다) — 적용의 겹침이 작업을 통째로
    # 실패시키지 않고 그 줄의 오류가 되며, 임자의 이름 대신 「볼 수 없는 객체」 다.
    monkeypatch.setattr(undo, "_held_elsewhere", lambda *_a, **_k: [])
    raced = _undo(client, manager, second["run_id"], apply=True)
    assert raced["applied"] is False, raced
    row = next(one for one in raced["rows"] if one["label"].endswith("별칭"))
    assert row["action"] == "error", row
    assert "볼 수 없는 객체의 별칭" in row["message"], row
    assert secret not in json.dumps(raced, ensure_ascii=False)


# --- 되살릴 값이 겹치거나 사라진 것을 가리키면 · 잠그고 되돌린다 (2026-12-19 점검) ----------


def _serial(client: TestClient, admin: Signed, tool: str) -> None:
    """툴에 **유일** 속성 「일련번호」 를 더한다."""
    made = client.post(
        f"/api/ontology/types/{tool}/properties",
        json={"key": "serial", "label": "일련번호", "data_type": "text", "unique": True},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text


def test_그_사이_다른_객체가_가져간_유일_값은_되살리지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """**되돌리면 같은 유일 값의 객체가 둘이 됐다.**

    판이 T-1 의 일련번호를 S0 → S1 로 고쳤고, 그 뒤 사람이 비어 있던 S0 로 T-2 를 만들었다.
    되돌리기는 T-1 자신이 그 뒤 바뀌었는지만 보고 S0 를 그대로 써, 살아 있는 툴 둘이 같은
    일련번호를 가졌다 — 그 뒤로는 둘 중 어느 쪽을 고쳐도 유일 검사에 걸렸다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _serial(client, admin, tool)
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "serial": "S0"}])
    moved = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "serial": "S1"}])
    taken = client.post(
        f"/api/objects/{tool}",
        json={"label": "툴2", "key": "T-2", "properties": {"serial": "S0"}},
        headers=admin.headers,
    )
    assert taken.status_code == 201, taken.text

    plan, done = _plan_then_apply(client, admin, moved["run_id"])
    [row] = plan["result"]["rows"]
    assert row["action"] == "unchanged", row
    assert "다른 객체가 일련번호 S0 을(를)" in row["message"], row
    # 임자는 말하지 않는다 — 되돌리는 사람이 못 보는 객체일 수 있다.
    assert "툴2" not in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    assert _detail(client, admin, tool, ids["T-1"])["properties"]["serial"] == "S1"
    assert _detail(client, admin, tool, ids["T-2"])["properties"]["serial"] == "S0"


def test_그_사이_다른_객체가_가져간_식별자는_되살리지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """판이 식별자를 T-1 → T-1N 으로 바꾼(`renamed_from`) 뒤 사람이 비어 있던 T-1 로 새 툴을
    만들었다 — 되돌리면 식별자 T-1 인 툴이 둘이 됐다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    renamed = _tools(
        client, admin, tool, [{"renamed_from": "T-1", "key": "T-1N", "label": "툴1"}]
    )
    taken = client.post(
        f"/api/objects/{tool}", json={"label": "새 툴", "key": "T-1"}, headers=admin.headers
    )
    assert taken.status_code == 201, taken.text

    plan, done = _plan_then_apply(client, admin, renamed["run_id"])
    # 식별자 줄 다음에 옛 식별자를 남긴 별칭 줄 — 식별자가 안 돌아가니 그 별칭도 그대로다.
    row, kept = plan["result"]["rows"]
    assert row["action"] == "unchanged", row
    assert "다른 객체가 식별자 T-1 을(를)" in row["message"], row
    assert kept["action"] == "unchanged", kept
    assert "옛 식별자를 남긴 별칭은 그대로 둡니다" in kept["message"], kept
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert sorted(one["key"] for one in _rows(client, admin, tool)) == ["T-1", "T-1N"]
    t1n = next(one for one in _rows(client, admin, tool) if one["key"] == "T-1N")
    assert _aliases_of(client, admin, tool, t1n["id"]) == ["T-1"]


def test_한_판_안에서_비우고_다시_쓴_식별자는_확인한_계획대로_되돌린다(
    client: TestClient, admin: Signed
) -> None:
    """한 판이 T-1 을 T-1N 으로 바꾸고(앞 배치) 비운 T-1 로 새 툴을 만들었다(뒤 배치). 거꾸로
    읽으면 새 툴을 먼저 지우므로 되살릴 때 T-1 은 비어 있다 — 겹침 검사도 앞 줄이 한 일을 보고
    판정한다(계획도 실제로 되돌려 본다)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    ws = admin.workspace
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": ws,
                    "rows": [{"renamed_from": "T-1", "key": "T-1N", "label": "툴1"}],
                },
                {
                    "type_slug": tool,
                    "workspace_slug": ws,
                    "rows": [{"key": "T-1", "label": "새 툴"}],
                },
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    # 새 툴 지우기 · 식별자 되돌리기 · 옛 식별자를 남긴 별칭 빼기.
    assert [one["action"] for one in plan["result"]["rows"]] == [
        "delete",
        "update",
        "update",
    ], plan
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    [t1] = _rows(client, admin, tool)
    assert (t1["key"], t1["label"]) == ("T-1", "툴1"), t1
    assert _aliases_of(client, admin, tool, t1["id"]) == []


def test_그_사이_사라진_객체를_가리키던_참조는_되살리지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """판이 T-1 의 개발사를 한국사 → 미국사로 고친 뒤 아무도 안 가리키게 된 한국사를 삭제했다 —
    되돌리면 개발사 칸이 지운 객체를 가리켰다(화면에는 빈 칸)."""
    base, names = _world(admin.workspace)
    base["objects"][0]["rows"].append({"key": "C-2", "label": "한국사"})
    assert bundle_import(client, admin, base)["applied"] is True
    tool, company = names["tool"], names["company"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "vendor": "C-2"}])
    moved = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "vendor": "C-1"}])
    companies = {one["key"]: one["id"] for one in _rows(client, admin, company)}
    gone = client.delete(f"/api/objects/{company}/{companies['C-2']}", headers=admin.headers)
    assert gone.status_code == 204, gone.text

    plan, done = _plan_then_apply(client, admin, moved["run_id"])
    [row] = plan["result"]["rows"]
    assert row["action"] == "unchanged", row
    assert "찾을 수 없게 되어" in row["message"] and "개발사" in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    t1 = _rows(client, admin, tool)[0]
    assert _detail(client, admin, tool, t1["id"])["properties"]["vendor"] == companies["C-1"]


def test_식별자가_없던_객체는_되돌리면_다시_식별자가_없다(
    client: TestClient, admin: Signed
) -> None:
    """판이 식별자 없던 메모에 식별자를 붙였으면(`id` 로 찾은 줄), 되돌리면 빈 글자가 아니라
    없음이다 — 빈 글자로 되돌린 객체끼리 식별자 「」 가 같았다."""
    note = _uniq("memo")
    made = bundle_import(
        client,
        admin,
        {
            "ontology": {"types": [{"slug": note, "label": "메모", "key_policy": "optional"}]},
            "objects": [
                {
                    "type_slug": note,
                    "workspace_slug": admin.workspace,
                    "rows": [{"label": "메모1"}],
                }
            ],
            "apply": True,
        },
    )
    assert made["applied"] is True, made
    [memo] = _rows(client, admin, note)
    assert memo["key"] is None, memo
    keyed = _tools(client, admin, note, [{"id": memo["id"], "key": "N-1", "label": "메모1"}])
    assert [one["key"] for one in _rows(client, admin, note)] == ["N-1"]

    done = _undo(client, admin, keyed["run_id"], apply=True)
    assert done["applied"] is True, done
    assert [one["key"] for one in _rows(client, admin, note)] == [None]


def _start_undo(client: TestClient, who: Signed, run_id: str, *, apply: bool) -> uuid.UUID:
    started = client.post(
        f"/api/bundles/runs/{run_id}/undo", params={"apply": apply}, headers=who.headers
    )
    assert started.status_code == 202, started.text
    return uuid.UUID(started.json()["id"])


def _job(client: TestClient, who: Signed, job_id: uuid.UUID) -> dict[str, Any]:
    got = client.get(f"/api/jobs/{job_id}", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def _run_while_held(db: Session, job_id: uuid.UUID, release: Callable[[], None]) -> bool:
    """다른 세션이 무언가를 쥔 채(커밋 전) 그 작업을 **워커 스레드**로 돌린다 — 워커가 잠금을
    기다리거나 끝나면 `release`(그 세션의 커밋)를 부르고, 작업이 끝날 때까지. 워커가 잠금을
    기다렸으면 참이다. 시각에 기대지 않는다 — 기다리는 것을 DB 에서 본다
    (`test_object_concurrency.py` 와 같다)."""

    def work() -> None:
        with SessionLocal() as session:
            work_until(session, job_id)

    worker = threading.Thread(target=work)
    worker.start()
    waited = False
    try:
        deadline = time.monotonic() + 15
        while worker.is_alive():
            # `pg_stat_activity` 는 트랜잭션 안에서 한 번 찍은 값을 계속 주므로 물을 때마다
            # 끝낸다.
            waiting = db.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                    "AND pid <> pg_backend_pid()"
                )
            )
            db.rollback()
            if waiting:
                waited = True
                break
            assert time.monotonic() < deadline, "작업이 잠금에도 안 닿고 끝나지도 않았다"
            time.sleep(0.05)
    finally:
        release()
        worker.join(timeout=60)
    assert not worker.is_alive(), "작업이 끝나지 않았다"
    return waited


def test_되돌리기_적용은_되살릴_값의_타입을_잠가_그_틈에_같은_값이_끼지_못한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """겹침을 본 뒤 쓰기까지 그 값으로 만들기가 끼면 같은 값이 둘이 된다 — 적용은 되살릴 유일
    값의 타입을 먼저 잠근다(`keylock` — 화면 만들기 · 고치기는 값을 잠그고 넣는다).

    다른 세션이 비어 있던 S0 로 새 툴을 넣는 중(값을 잠그고 넣었고 커밋 전)에 되돌리기를
    적용한다. 잠그면 적용은 그것을 기다렸다가 커밋된 새 툴을 보고 T-1 을 안 되돌린다. 안
    잠그면 커밋 전의 새 툴을 못 보고 S0 를 되살려 같은 일련번호가 둘이 됐다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _serial(client, admin, tool)
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "serial": "S0"}])
    moved = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "serial": "S1"}])
    job_id = _start_undo(client, admin, moved["run_id"], apply=True)

    other = SessionLocal()
    try:
        object_type = other.scalar(select(ObjectType).where(ObjectType.slug == tool))
        assert object_type is not None
        keylock.hold_values(
            other,
            object_type,
            owner_workspace_id=None,
            key="T-2",
            defs=properties_of(other, object_type.id),
            values={"serial": "S0"},
        )
        other.add(
            ObjectInstance(
                type_id=object_type.id, key="T-2", label="툴2", properties={"serial": "S0"}
            )
        )
        other.flush()
        waited = _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    assert waited, "적용이 그 타입의 잠금을 기다리지 않았다"
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    [row] = done["result"]["rows"]
    assert row["action"] == "unchanged" and "일련번호 S0" in row["message"], row
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    assert _detail(client, admin, tool, ids["T-1"])["properties"]["serial"] == "S1"
    assert _detail(client, admin, tool, ids["T-2"])["properties"]["serial"] == "S0"


def test_되돌리는_틈에_커밋된_화면_저장을_덮지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """**되돌리기가 객체를 잠그지 않고 읽어**, 「그 사이 바뀌었나」 를 본 뒤 칸을 통째로
    쓰기까지의 틈에 커밋된 담당자의 저장을 판 전 값으로 덮었다(화면 고치기 · 이력 되돌리기는
    잠근다).

    다른 세션이 T-1 의 메모를 고쳐 둔 채(줄을 잠그고 썼고 커밋 전) 적용을 돌린다. 잠그고
    읽으면 적용은 그 커밋을 기다렸다가 새 값을 보고 「그 뒤에 바뀌어 안 되돌립니다」 다. 안
    잠그면 커밋 전의 값으로 판정해 담당자의 메모를 「처음」 으로 덮었다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "처음"}])
    moved = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "두번째"}])
    t1 = str(_rows(client, admin, tool)[0]["id"])
    job_id = _start_undo(client, admin, moved["run_id"], apply=True)

    other = SessionLocal()
    try:
        other.execute(
            text(
                "UPDATE objects SET properties = properties || CAST(:patch AS jsonb), "
                "updated_at = now() WHERE id = :id"
            ),
            {"patch": json.dumps({"note": "담당자가 고침"}), "id": t1},
        )
        _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    [row] = done["result"]["rows"]
    assert row["action"] == "unchanged" and "그 뒤에" in row["message"], row
    assert _detail(client, admin, tool, t1)["properties"]["note"] == "담당자가 고침"


def test_되돌리는_틈에_커밋된_관계_저장도_덮지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """관계 줄도 객체 줄과 같다 — 판이 고친 선의 근거를 담당자가 그 틈에 고쳐 저장했으면,
    잠그고 읽어 그 저장을 보고 안 되돌린다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, made_by = names["tool"], names["made_by"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    link = {"src": "T-1", "relation": made_by, "dst": "C-1"}
    _links(client, admin, tool, [{**link, "evidence_note": "근거1"}])
    moved = _links(client, admin, tool, [{**link, "evidence_note": "근거2"}])
    edge_id = db.scalar(select(ObjectRelation.id).where(ObjectRelation.relation == made_by))
    db.rollback()
    assert edge_id is not None
    job_id = _start_undo(client, admin, moved["run_id"], apply=True)

    other = SessionLocal()
    try:
        other.execute(
            text("UPDATE object_relations SET evidence_note = :note WHERE id = :id"),
            {"note": "담당자가 고친 근거", "id": str(edge_id)},
        )
        _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    [row] = done["result"]["rows"]
    assert row["action"] == "unchanged" and "그 뒤에" in row["message"], row
    note = db.scalar(select(ObjectRelation.evidence_note).where(ObjectRelation.id == edge_id))
    assert note == "담당자가 고친 근거"


def test_같은_판의_적용_둘이_함께_돌면_둘째는_이미_되돌린_판을_본다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """워커가 둘인 설치에서 **같은 판의 적용 둘이 함께 돌았다** — 「이미 되돌렸나」 를 잠금
    없이 읽어 둘 다 「아직」 을 봤다. 판을 잠그고 읽으면 둘째는 첫째의 커밋을 기다렸다가
    「이미 되돌린 판입니다」 를 본다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "처음"}])
    moved = _tools(client, admin, tool, [{"key": "T-1", "label": "툴1", "note": "두번째"}])
    run_id = uuid.UUID(moved["run_id"])
    job_id = _start_undo(client, admin, moved["run_id"], apply=True)

    # 다른 워커가 같은 판을 먼저 되돌리는 중이다(아직 커밋 전).
    other = SessionLocal()
    try:
        user = other.scalar(select(User).where(User.email == admin.email))
        run = other.get(BundleRun, run_id)
        assert user is not None and run is not None
        assert undo.run_undo(other, user, run, apply=True).applied is True
        _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    assert done["result"]["applied"] is False, done["result"]
    assert any("이미 되돌린 판" in one for one in done["result"]["errors"]), done["result"]
    undone = db.scalar(
        select(func.count())
        .select_from(AuditEntry)
        .where(AuditEntry.action == "bundle.undo", AuditEntry.target_id == run_id)
    )
    assert undone == 1


# --- 병합된 객체 · 식별자 이력 (2026-12-19 점검) -----------------------------------------


def _duplicate(client: TestClient, admin: Signed, tool: str) -> str:
    """담당자가 손으로 만든 중복 툴(별칭 「BT2041」) — 그 id."""
    made = client.post(
        f"/api/objects/{tool}",
        json={"label": "손으로 만든 툴", "key": "T-9L"},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    duplicate = str(made.json()["id"])
    _give(client, admin, tool, duplicate, ["BT2041"])
    return duplicate


def test_판이_만든_객체에_사람이_병합해_둔_중복이_있으면_안_지운다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판이 툴 T-9 를 만든 뒤 담당자가 손으로 만든 중복(별칭 「BT2041」)을 T-9 에 병합했다 —
    병합은 별칭만 옮기고 T-9 의 행은 안 고쳐(채울 빈 칸이 없다) 수정 시각 · 가리키는 것으로는
    안 보였고, 되돌리기는 T-9 를 「이 판이 만든 객체입니다 — 지웁니다」 로 지웠다. 옮겨 온
    별칭이 함께 사라졌고 중복은 「병합된 객체」 라 되살릴 수도 없었다(OBJECTS-0164)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    loaded = _tools(client, admin, tool, [{"key": "T-9", "label": "툴9"}])
    [made] = _rows(client, admin, tool)
    duplicate = _duplicate(client, admin, tool)
    merged = client.post(
        f"/api/objects/{tool}/{duplicate}/merge",
        json={"into": made["id"]},
        headers=admin.headers,
    )
    assert merged.status_code == 200, merged.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    [row] = plan["result"]["rows"]
    assert row["action"] == "unchanged", row
    assert "다른 객체 1건이 이 객체에 병합돼 있어 삭제하지 않습니다" in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert [one["id"] for one in _rows(client, admin, tool)] == [made["id"]]
    assert "BT2041" in _aliases_of(client, admin, tool, made["id"])
    loser = db.get(ObjectInstance, uuid.UUID(duplicate))
    assert loser is not None and loser.merged_into_id == uuid.UUID(made["id"])


def test_무덤의_병합은_되돌리기_계획에_까닭과_함께_선다(
    client: TestClient, admin: Signed
) -> None:
    """허브 묶음이 같은 판에서 툴 T-9 를 만들고 무덤으로 담당자의 중복을 T-9 에 병합했다 —
    무덤의 병합은 되돌릴 기록에 안 적혀 계획 어디에도 안 나왔고(안내는 「합치기는 그대로로
    까닭과 함께」 를 약속했다), T-9 는 「이 판이 만든 객체입니다 — 지웁니다」 로 지웠다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    duplicate = _duplicate(client, admin, tool)
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-9", "label": "툴9"}],
                }
            ],
            "tombstones": {
                "objects": [{"type_slug": tool, "key": "T-9L", "merged_into": "T-9"}],
                "relations": [],
            },
            "source": "hub",
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    [made] = _rows(client, admin, tool)

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    marker, kept = plan["result"]["rows"]
    assert marker["action"] == "unchanged" and marker["object_id"] == duplicate, marker
    assert f"{tool}:툴9 에 병합한 객체입니다" in marker["message"], marker
    assert "되돌리지 않습니다" in marker["message"], marker
    assert kept["action"] == "unchanged" and kept["object_id"] == made["id"], kept
    assert "병합돼 있어 삭제하지 않습니다" in kept["message"], kept
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert [one["id"] for one in _rows(client, admin, tool)] == [made["id"]]
    assert "BT2041" in _aliases_of(client, admin, tool, made["id"])


def test_병합만_한_판은_되돌릴_수_있는_판으로_내밀지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """무덤의 병합을 되돌릴 기록에 표시 줄로 남기자 병합만 한 판도 목록에 남는다 — 그 줄을
    「되돌릴 줄」 로 세면 목록이 「되돌리기」 를 내밀고, 눌러도 건너뜀뿐인 채 그 판이 되돌린
    것이 됐다. 병합 표시 줄은 되돌리지 않는 줄이다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-9", "label": "툴9"}])
    _duplicate(client, admin, tool)
    merged = bundle_import(
        client,
        admin,
        {
            "tombstones": {
                "objects": [{"type_slug": tool, "key": "T-9L", "merged_into": "T-9"}],
                "relations": [],
            },
            "source": "hub",
            "apply": True,
        },
    )
    assert merged["applied"] is True and merged["run_id"], merged

    listed = client.get("/api/bundles/runs", params={"limit": 100}, headers=admin.headers)
    assert listed.status_code == 200, listed.text
    [run] = [one for one in listed.json() if one["id"] == merged["run_id"]]
    assert run["undoable"] is False, run


def test_식별자를_되돌리면_식별자_이력과_옛_식별자_별칭도_되돌린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판이 식별자를 T-1 → T-1N 으로 바꾸면 이력(`previous_keys`)에 T-1 이 남고 옛 식별자가
    별칭이 된다. 되돌리기는 식별자만 T-1 로 써 이력에 지금 식별자 T-1 만 남고 T-1N 은 없었다
    — 밖(내보내기 · 코어 API)이 「T-1N 이 T-1 로 바뀌었다」 를 말할 수 없었다. 옛 식별자 별칭
    T-1 도 남았다(되돌릴 기록에 안 적혔다)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    renamed = _tools(
        client, admin, tool, [{"renamed_from": "T-1", "key": "T-1N", "label": "툴1"}]
    )
    [t1] = _rows(client, admin, tool)
    assert _aliases_of(client, admin, tool, t1["id"]) == ["T-1"]

    plan, done = _plan_then_apply(client, admin, renamed["run_id"])
    assert [one["action"] for one in plan["result"]["rows"]] == ["update", "update"], plan
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    stored = db.get(ObjectInstance, uuid.UUID(t1["id"]))
    assert stored is not None
    assert (stored.key, stored.previous_keys) == ("T-1", ["T-1N"])
    assert _aliases_of(client, admin, tool, t1["id"]) == []
    # 코어 API(코어 구독이 받는 창구)가 「T-1N 이 T-1 로 바뀌었다」 를 말한다 — 예전에는
    # `renamed_from` 이 제 식별자 T-1 이었다.
    opened = client.patch(
        f"/api/ontology/types/{tool}", json={"core": True}, headers=admin.headers
    )
    assert opened.status_code == 200, opened.text
    core = client.get(f"/api/core/{tool}", headers=admin.headers)
    assert core.status_code == 200, core.text
    [item] = core.json()["items"]
    assert (item["key"], item["renamed_from"], item["previous_keys"]) == (
        "T-1",
        "T-1N",
        ["T-1N"],
    )


def test_식별자를_바꾼_판을_되돌려도_쌍둥이에_같은_객체가_둘이_되지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """허브의 판이 모델 M-1 의 식별자를 M-1N 으로 바꿨고 쌍둥이가 받아 따라갔다. 그 판을
    되돌리면 허브는 M-1 로 돌아가는데, 이력에 M-1N 이 없어 내보내기가 `renamed_from` 을 안
    실었다 — 쌍둥이는 M-1 을 처음 보는 식별자로 여겨 새로 만들려 했다. 같은 모델이 둘(M-1N ·
    M-1)이 되거나, 이 시험처럼 「하나만」 관계가 걸려 받기가 통째로 실패했다."""
    tag = uuid.uuid4().hex[:6]
    hub = _hub(client, admin, tag)
    twin = _names(tag, "twin")

    def follow() -> set[str]:
        """쌍둥이가 허브의 지금 묶음을 받는다 — 쌍둥이 모델의 식별자들."""
        got = _receive(
            client, admin, _as_twin(bundle_export(client, admin, hub["group"]), tag)
        )
        assert got["applied"] is True, got
        return {one["key"] for one in _rows(client, admin, twin["model"])}

    assert follow() == {"M-1", "M-2"}
    renamed = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": hub["model"],
                    "rows": [{"renamed_from": "M-1", "key": "M-1N", "label": "모델 1"}],
                }
            ],
            "apply": True,
        },
    )
    assert renamed["applied"] is True, renamed
    assert follow() == {"M-1N", "M-2"}

    done = _undo(client, admin, renamed["run_id"], apply=True)
    assert done["applied"] is True, done
    assert {one["key"] for one in _rows(client, admin, hub["model"])} == {"M-1", "M-2"}
    assert follow() == {"M-1", "M-2"}


# --- 사람이 고친 칸 표시 · 그 뒤 수정된 관계 · 기간의 개수 제약 (2026-12-19 점검) ---------


def _human_marks(db: Session, object_id: str) -> dict[str, str]:
    """그 객체의 「사람이 고친 칸」 표시 — 화면 API 는 안 싣는다."""
    marks = db.scalar(
        select(ObjectInstance.human_edits).where(ObjectInstance.id == uuid.UUID(object_id))
    )
    db.rollback()
    return dict(marks or {})


def test_덮어쓴_판을_되돌리면_사람이_고친_칸_표시도_돌아온다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """담당자가 화면에서 바로잡은 메모(「사람이 고친 칸」)를 키트가 「덮어라」(overwrite)
    판으로 원천 값으로 덮고 표시를 지웠다. 그 판을 되돌리면 메모는 담당자의 값으로 돌아왔지만
    표시는 돌아오지 않아(되돌릴 기록에 표시가 없었다), 다음 날 기본(keep)으로 같은 원천을 다시
    넣으면 담당자의 값이 알림 없이 다시 원천 값으로 덮였다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    source = [{"key": "T-1", "label": "툴1", "note": "원천 값"}]
    _tools(client, admin, tool, source)
    [t1] = _rows(client, admin, tool)
    fixed = client.patch(
        f"/api/objects/{tool}/{t1['id']}",
        json={"properties": {"note": "담당자 값"}},
        headers=admin.headers,
    )
    assert fixed.status_code == 200, fixed.text
    marked_at = _human_marks(db, t1["id"])["properties.note"]

    overwritten = _tools(client, admin, tool, source, human_edits="overwrite")
    assert _detail(client, admin, tool, t1["id"])["properties"]["note"] == "원천 값"
    assert "properties.note" not in _human_marks(db, t1["id"])

    plan, done = _plan_then_apply(client, admin, overwritten["run_id"])
    [row] = plan["result"]["rows"]
    assert row["action"] == "update" and row["changes"] == ["properties"], row
    assert "사람이 수정한 칸 표시도 복원합니다(메모)" in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _detail(client, admin, tool, t1["id"])["properties"]["note"] == "담당자 값"
    # 표시한 때도 그때 그대로 — 되돌리기를 사람의 새 수정으로 적지 않는다.
    assert _human_marks(db, t1["id"])["properties.note"] == marked_at

    # 다음 날 같은 원천을 기본(keep)으로 다시 넣는다 — 담당자의 값을 비켜 간다.
    again = _tools(client, admin, tool, source)
    [kept] = again["objects"][0]["plan"]["rows"]
    assert kept["action"] == "unchanged", kept
    assert "사람이 고친 칸은 그대로 둡니다" in kept["message"], kept
    assert _detail(client, admin, tool, t1["id"])["properties"]["note"] == "담당자 값"


def _relation_id(client: TestClient, who: Signed, slug: str, object_id: str) -> str:
    [one] = [
        row
        for row in client.get(f"/api/objects/{slug}/{object_id}", headers=who.headers).json()[
            "related"
        ]
        if row["outgoing"] is True
    ]
    return str(one["relation_id"])


def test_판이_연결한_관계를_그_뒤_수정했으면_해제하지_않고_그_끝의_객체도_지우지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판이 툴 T-1 과 「T-1 → 미국사」 관계를 만들었고 담당자가 그 관계의 근거를 적었다. 만든
    객체는 그 뒤 수정됐으면 안 지우는데 관계는 그 잣대가 없어, 되돌리기가 그 관계를 「이 판이
    이은 선입니다 — 끊습니다」 로 삭제했고 남은 것이 없는 T-1 도 함께 지웠다. 남기는 관계는
    막는 것으로 세야(되돌리기가 해제할 선에서 뺀다) 그 끝의 객체가 남는다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, made_by = names["tool"], names["made_by"]
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": "T-1", "label": "툴1"}],
                }
            ],
            "relations": [
                {
                    "type_slug": tool,
                    "rows": [{"src": "T-1", "relation": made_by, "dst": "C-1"}],
                }
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    [t1] = _rows(client, admin, tool)
    edge_id = _relation_id(client, admin, tool, t1["id"])
    noted = client.patch(
        f"/api/objects/{tool}/{t1['id']}/relations/{edge_id}",
        json={"evidence_note": "담당자가 카탈로그로 확인"},
        headers=admin.headers,
    )
    assert noted.status_code == 200, noted.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    edge_row, object_row = plan["result"]["rows"]
    assert edge_row["action"] == "unchanged", edge_row
    assert "그 뒤에 수정되어 해제하지 않습니다" in edge_row["message"], edge_row
    assert object_row["action"] == "unchanged" and object_row["object_id"] == t1["id"], (
        object_row
    )
    assert "관계 1건" in object_row["message"], object_row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert [one["id"] for one in _rows(client, admin, tool)] == [t1["id"]]
    note = db.scalar(
        select(ObjectRelation.evidence_note).where(ObjectRelation.id == uuid.UUID(edge_id))
    )
    assert note == "담당자가 카탈로그로 확인"


def test_뒤_판이_수정한_관계도_앞_판의_되돌리기가_해제하지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판 R 이 이은 관계의 근거를 뒤 판 R2 가 수정했다 — R 의 되돌리기가 그 관계를 삭제했고,
    R2 의 되돌리기는 「선이 이미 없습니다」 가 됐다."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, made_by = names["tool"], names["made_by"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    link = {"src": "T-1", "relation": made_by, "dst": "C-1"}
    first = _links(client, admin, tool, [{**link, "evidence_note": "근거1"}])
    second = _links(client, admin, tool, [{**link, "evidence_note": "근거2"}])

    done = _undo(client, admin, first["run_id"], apply=True)
    assert done["applied"] is True, done
    [row] = done["rows"]
    assert row["action"] == "unchanged", row
    assert "그 뒤에 수정되어 해제하지 않습니다" in row["message"], row
    # 뒤 판의 되돌리기는 그 관계를 앞 판의 근거로 돌린다.
    again = _undo(client, admin, second["run_id"], apply=True)
    assert again["applied"] is True, again
    assert [one["action"] for one in again["rows"]] == ["update"], again["rows"]
    note = db.scalar(
        select(ObjectRelation.evidence_note).where(ObjectRelation.relation == made_by)
    )
    assert note == "근거1"


def test_되돌리기가_해제한_관계는_무엇을_해제했는지_기록에_남긴다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """해제할 때의 감사 줄에 까닭만 적어, 해제한 관계의 양 끝 · 근거 · 기간이 어디에도 안
    남았다(객체 이력에도 안 섰다)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    tool, made_by = names["tool"], names["made_by"]
    _tools(client, admin, tool, [{"key": "T-1", "label": "툴1"}])
    loaded = _links(
        client,
        admin,
        tool,
        [{"src": "T-1", "relation": made_by, "dst": "C-1", "evidence_note": "카탈로그 3쪽"}],
    )
    [t1] = _rows(client, admin, tool)
    edge_id = _relation_id(client, admin, tool, t1["id"])

    done = _undo(client, admin, loaded["run_id"], apply=True)
    assert done["applied"] is True, done
    changes = db.scalar(
        select(AuditEntry.changes).where(
            AuditEntry.action == "object.relation.remove",
            AuditEntry.target_id == uuid.UUID(edge_id),
        )
    )
    db.rollback()
    assert changes is not None
    assert (changes["src"], changes["relation"]) == (t1["id"], made_by), changes
    assert changes["removed"]["evidence_note"] == "카탈로그 3쪽", changes
    history = client.get(f"/api/objects/{tool}/{t1['id']}/history", headers=admin.headers)
    assert history.status_code == 200, history.text
    assert any(one["action"] == "object.relation.remove" for one in history.json())


def test_판이_연결한_원_표_관계도_그_뒤_수정했으면_해제하지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """원 표(부서)와 잇는 관계는 수정 시각이 없다 — 판 뒤의 수정 기록으로 본다. 수정하지 않은
    관계는 해제하고, 무엇을 해제했는지 남긴다(예전에는 기록 없이 지웠다)."""
    dept = _make_type(
        client, admin, "dept", label="부서", kind_class="system", system_source="workspace"
    )
    part = _make_type(client, admin, label="부품", key_policy="required")
    kind = _make_relation(
        client, admin, "owned_by", label="담당", src_type_slugs=[part], dst_type_slugs=[dept]
    )
    bolts = {
        key: _make_object(client, admin, part, label=f"볼트{key}", key=key)
        for key in ("P-1", "P-2")
    }
    loaded = _links(
        client,
        admin,
        part,
        [{"src": key, "relation": kind, "dst": admin.workspace} for key in bolts],
    )
    held = {
        key: db.scalar(select(ObjectLink.id).where(ObjectLink.src_id == uuid.UUID(one["id"])))
        for key, one in bolts.items()
    }
    db.rollback()
    noted = client.patch(
        f"/api/objects/{part}/{bolts['P-1']['id']}/relations/{held['P-1']}",
        json={"evidence_note": "조직도로 확인"},
        headers=admin.headers,
    )
    assert noted.status_code == 200, noted.text

    plan, done = _plan_then_apply(client, admin, loaded["run_id"])
    rows = plan["result"]["rows"]
    assert sorted(one["action"] for one in rows) == ["delete", "unchanged"], rows
    [kept] = [one for one in rows if one["action"] == "unchanged"]
    assert "그 뒤에 수정되어 해제하지 않습니다" in kept["message"], kept
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    # 남은 것은 담당자가 근거를 적은 P-1 의 관계다.
    left = list(db.scalars(select(ObjectLink.id).where(ObjectLink.relation == kind)))
    assert left == [held["P-1"]]
    removed = db.scalar(
        select(AuditEntry.changes).where(
            AuditEntry.action == "object.relation.remove", AuditEntry.target_id == held["P-2"]
        )
    )
    db.rollback()
    assert removed is not None and removed["src"] == bolts["P-2"]["id"], removed


JUL = "2026-07-01"


def _suppliers(client: TestClient, admin: Signed, cardinality: str) -> dict[str, Any]:
    """부품 A · 공급사 P1 · P2 와 「공급」(유효 기간) — 판 전 A → P1 은 끝없이."""
    part = _make_type(client, admin, label="부품", key_policy="required")
    vendor = _make_type(client, admin, label="공급사", key_policy="required")
    kind = _make_relation(
        client,
        admin,
        "supplied_by",
        label="공급",
        cardinality=cardinality,
        effectivity=True,
        src_type_slugs=[part],
        dst_type_slugs=[vendor],
    )
    made = {"A": _make_object(client, admin, part, label="부품A", key="A")}
    for key in ("P1", "P2"):
        made[key] = _make_object(client, admin, vendor, label=f"공급사{key}", key=key)
    _links(client, admin, part, [{"src": "A", "relation": kind, "dst": "P1"}])
    return {"part": part, "kind": kind, "made": made}


def _periods(db: Session, kind: str) -> set[tuple[str, date | None, date | None]]:
    """그 관계의 선마다 (도착 id, 시작일, 끝날)."""
    rows = db.execute(
        select(
            ObjectRelation.dst_object_id, ObjectRelation.valid_from, ObjectRelation.valid_to
        ).where(ObjectRelation.relation == kind)
    ).all()
    db.rollback()
    return {(str(dst), start, end) for dst, start, end in rows}


def test_관계_기간을_되돌리면_하나만인_관계가_같은_때에_둘이_되는_줄은_오류다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """「공급」 은 부품마다 같은 때에 하나다. 판이 A → P1 의 비어 있던 끝날을 7월 1일로 닫은 뒤
    담당자가 A → P2 를 7월 1일부터로 연결했다(끝날은 그날을 빼므로 통과한다). 판을 되돌리면 P1
    의 끝날이 다시 비어 7월 1일 뒤 A 의 공급사가 둘이 됐는데, 계획은 「넣기 전 값으로
    되돌립니다」 라고만 했다 — 같은 두 객체 사이의 겹침만 보고 개수 제약은 안 봤다."""
    w = _suppliers(client, admin, "many_to_one")
    part, kind, made = w["part"], w["kind"], w["made"]
    closed = _links(
        client, admin, part, [{"src": "A", "relation": kind, "dst": "P1", "valid_to": JUL}]
    )
    linked = _link(
        client, admin, part, made["A"]["id"], kind, made["P2"]["id"], valid_from=JUL
    )
    assert linked.status_code == 201, linked.text

    plan = _undo(client, admin, closed["run_id"])
    assert plan["ok"] is False, plan["rows"]
    [row] = plan["rows"]
    assert row["action"] == "error" and "하나만" in row["message"], row
    assert "되돌리면 2026-07-01 부터 끝없이 둘이 됩니다" in row["message"], row
    done = _undo(client, admin, closed["run_id"], apply=True)
    assert done["applied"] is False, done
    assert _periods(db, kind) == {
        (made["P1"]["id"], None, date(2026, 7, 1)),
        (made["P2"]["id"], date(2026, 7, 1), None),
    }


def test_기간을_되돌릴_때_이_되돌리기가_해제할_관계는_개수_제약에_안_센다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판이 A → P2(7월부터)를 연결하고 A → P1 의 끝날을 7월로 닫았다(그때는 「여럿」
    이었다). 그 뒤 「하나만」 으로 조였어도, 되돌리기는 P2 를 해제하므로 P1 의 기간을 되돌릴 수
    있다 — 거꾸로 읽으면 P1 의 줄이 먼저 와 P2 가 아직 있다."""
    w = _suppliers(client, admin, "many_to_many")
    part, kind, made = w["part"], w["kind"], w["made"]
    switched = bundle_import(
        client,
        admin,
        {
            "relations": [
                {
                    "type_slug": part,
                    "rows": [{"src": "A", "relation": kind, "dst": "P2", "valid_from": JUL}],
                },
                {
                    "type_slug": part,
                    "rows": [{"src": "A", "relation": kind, "dst": "P1", "valid_to": JUL}],
                },
            ],
            "apply": True,
        },
    )
    assert switched["applied"] is True, switched
    _tighten(client, admin, kind)

    plan, done = _plan_then_apply(client, admin, switched["run_id"])
    assert plan["result"]["ok"] is True, plan["result"]["rows"]
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _periods(db, kind) == {(made["P1"]["id"], None, None)}


@pytest.mark.parametrize(
    ("current", "restore", "widened"),
    [
        # 닫은 끝날을 다시 연다 — 그날부터 끝없이.
        ((None, "2026-07-01"), (None, None), [("2026-07-01", None)]),
        # 좁히기는 아무것도 새로 덮지 않는다.
        ((None, None), (None, "2026-07-01"), []),
        (("2026-03-01", "2026-09-01"), ("2026-04-01", "2026-05-01"), []),
        # 양쪽으로 넓힌다.
        (
            ("2026-03-01", "2026-07-01"),
            ("2026-01-01", None),
            [("2026-01-01", "2026-03-01"), ("2026-07-01", None)],
        ),
        # 통째로 옮긴다 — 되돌릴 기간 전부.
        (
            ("2026-03-01", "2026-04-01"),
            ("2026-01-01", "2026-02-01"),
            [("2026-01-01", "2026-02-01")],
        ),
        (
            ("2026-01-01", "2026-02-01"),
            ("2026-03-01", "2026-04-01"),
            [("2026-03-01", "2026-04-01")],
        ),
    ],
)
def test_기간을_되돌리면_새로_덮는_때만_센다(
    current: tuple[str | None, str | None],
    restore: tuple[str | None, str | None],
    widened: list[tuple[str | None, str | None]],
) -> None:
    def day(raw: str | None) -> date | None:
        return date.fromisoformat(raw) if raw else None

    def span(pair: tuple[str | None, str | None]) -> tuple[date | None, date | None]:
        return day(pair[0]), day(pair[1])

    assert undo._widened(span(current), span(restore)) == [span(one) for one in widened]


def test_다시_붙인_표시의_칸_이름은_가린_칸을_이름_없이_센다() -> None:
    """되돌리는 사람에게 가린 칸(열람 제한)은 계획의 줄에 이름을 싣지 않는다."""
    names = ["label", "properties.cost", "properties.note"]
    assert undo._marked_names(names, [], frozenset()) == "이름 · cost · note"
    assert undo._marked_names(names, [], frozenset({"cost"})) == "이름 · note 외 1칸"
    assert undo._marked_names(["properties.cost"], [], frozenset({"cost"})) == "1칸"
    many = [f"properties.k{n}" for n in range(7)]
    assert undo._marked_names(many, [], frozenset()) == "k0 · k1 · k2 · k3 · k4 외 2칸"


# --- 되돌리는 사람에게 가린 칸 (열람 제한의 칸 규칙 · ADR 0112, 2026-12-19 점검) -----------


def _priced(client: TestClient, admin: Signed) -> tuple[dict[str, str], str]:
    """툴에 단가(`cost`, 숫자)를 더한 세계와, 단가를 볼 부서(판을 넣는 사람이 속하지 않은)."""
    base, names = _world(admin.workspace)
    assert bundle_import(client, admin, base)["applied"] is True
    cost = client.post(
        f"/api/ontology/types/{names['tool']}/properties",
        json={"key": "cost", "label": "단가", "data_type": "number"},
        headers=admin.headers,
    )
    assert cost.status_code == 201, cost.text
    return names, _elsewhere(client, admin)


def _hide_cost(client: TestClient, admin: Signed, tool: str, far: str) -> None:
    """단가를 그 부서만 보게 한다(칸 규칙) — 판을 넣은 부서 관리자에게서 가린다."""
    rule = client.post(
        "/api/ontology/view-restrictions",
        json={"type_slug": tool, "kind": "field", "key": "cost", "workspaces": [far]},
        headers=admin.headers,
    )
    assert rule.status_code == 201, rule.text


def test_되돌리는_사람에게_가린_칸은_판_전_값으로_덮지_않는다(
    client: TestClient, admin: Signed, manager: Signed, no_view_rules: None
) -> None:
    """부서 관리자가 키트로 단가 · 메모를 채운 판을 넣은 뒤, 관리자가 단가를 칸 규칙으로 그
    사람에게서 가렸다. 그 사람이 판을 되돌리면 볼 수도 쓸 수도 없는(OBJECTS-0173) 단가가 판 전
    값으로 바뀌었고, 계획의 줄에는 「properties」 만 적혀 그것도 몰랐다. 이력 되돌리기처럼 가린
    칸은 지금 값 그대로 두고, 그 칸만 바뀐 줄은 「그대로」 다."""
    names, far = _priced(client, admin)
    tool = names["tool"]
    _tools(
        client,
        manager,
        tool,
        [
            {"key": "T-1", "label": "툴1", "note": "처음", "cost": 100},
            {"key": "T-2", "label": "툴2", "cost": 10},
        ],
    )
    loaded = _tools(
        client,
        manager,
        tool,
        [
            {"key": "T-1", "label": "툴1", "note": "두번째", "cost": 200},
            {"key": "T-2", "label": "툴2", "cost": 20},
        ],
    )
    ids = {one["key"]: one["id"] for one in _rows(client, admin, tool)}
    _hide_cost(client, admin, tool, far)
    assert "cost" not in _detail(client, manager, tool, ids["T-1"])["properties"]

    plan, done = _plan_then_apply(client, manager, loaded["run_id"])
    rows = {one["label"]: one for one in plan["result"]["rows"]}
    first, second = rows[f"{tool}:툴1"], rows[f"{tool}:툴2"]
    assert first["action"] == "update" and first["changes"] == ["properties"], first
    assert "볼 수 없는 칸 1개(열람 제한)는 지금 값 그대로 둡니다" in first["message"], first
    assert second["action"] == "unchanged", second
    assert "되돌릴 칸이 볼 수 없는 칸 1개(열람 제한)뿐이라" in second["message"], second
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _detail(client, admin, tool, ids["T-1"])["properties"] == {
        "note": "처음",
        "cost": 200,
    }
    assert _detail(client, admin, tool, ids["T-2"])["properties"] == {"cost": 20}

    # 가리지 않은 사람(시스템 관리자)의 되돌리기는 그 칸도 판 전 값으로 돌린다.
    again = _tools(client, admin, tool, [{"key": "T-2", "label": "툴2", "cost": 30}])
    undone = _undo(client, admin, again["run_id"], apply=True)
    assert undone["applied"] is True, undone
    assert _detail(client, admin, tool, ids["T-2"])["properties"] == {"cost": 20}


def test_가린_칸은_사람이_고친_칸_표시도_되돌리지_않는다(
    client: TestClient, admin: Signed, manager: Signed, db: Session, no_view_rules: None
) -> None:
    """덮어쓴 판을 되돌리면 「사람이 고친 칸」 표시도 돌린다 — 그런데 가린 칸은 값을 안 돌리니
    표시도 안 돌린다. 판이 쓴 값 위에 표시만 다시 붙이면 다음 적재(keep)가 그 기계 값을 사람의
    값으로 알고 지킨다."""
    names, far = _priced(client, admin)
    tool = names["tool"]
    source = [{"key": "T-1", "label": "툴1", "note": "원천 값", "cost": 300}]
    _tools(client, manager, tool, source)
    [t1] = _rows(client, manager, tool)
    fixed = client.patch(
        f"/api/objects/{tool}/{t1['id']}",
        json={"properties": {"note": "담당자 값", "cost": 150}},
        headers=manager.headers,
    )
    assert fixed.status_code == 200, fixed.text
    assert {"properties.note", "properties.cost"} <= set(_human_marks(db, t1["id"]))
    overwritten = _tools(client, manager, tool, source, human_edits="overwrite")
    assert not {"properties.note", "properties.cost"} & set(_human_marks(db, t1["id"]))
    _hide_cost(client, admin, tool, far)

    plan, done = _plan_then_apply(client, manager, overwritten["run_id"])
    [row] = plan["result"]["rows"]
    assert row["action"] == "update" and row["changes"] == ["properties"], row
    assert "사람이 수정한 칸 표시도 복원합니다(메모)" in row["message"], row
    assert "볼 수 없는 칸 1개(열람 제한)는 지금 값 그대로 둡니다" in row["message"], row
    assert done["status"] == "done" and done["result"]["applied"] is True, done
    assert _detail(client, admin, tool, t1["id"])["properties"] == {
        "note": "담당자 값",
        "cost": 300,
    }
    marks = _human_marks(db, t1["id"])
    assert "properties.note" in marks and "properties.cost" not in marks, marks


def test_가린_칸은_판_전_값_대신_지금_값을_두고_다른_것만_센다() -> None:
    """고친 줄이 되돌릴 칸 — 가린 칸은 지금 값으로 바꿔 넣고, 그러고 나서 속성이 지금과 같으면
    속성을 뺀다. 「사람이 고친 칸」 표시는 되돌릴 칸이 아니다."""
    row = ObjectInstance(properties={"note": "두번째", "cost": 200, "grade": "A"})
    marks = {"properties.note": "2026-12-01T00:00:00+00:00", "properties.cost": "2026-12-02"}
    before = {
        "label": "옛 이름",
        "properties": {"note": "처음", "cost": 100, "grade": "A"},
        journal.HUMAN_EDITS: marks,
    }
    plain = {"label": "옛 이름", "properties": before["properties"]}
    assert undo._unmasked(before, row, frozenset()) == (plain, 0)
    assert undo._unmasked(before, row, frozenset({"cost", "grade"})) == (
        {"label": "옛 이름", "properties": {"note": "처음", "cost": 200, "grade": "A"}},
        1,
    )
    only = {"properties": {"note": "두번째", "cost": 100, "grade": "A"}}
    assert undo._unmasked(only, row, frozenset({"cost"})) == ({}, 1)
    assert undo._unmasked_marks(before, frozenset({"cost"})) == {
        "properties.note": "2026-12-01T00:00:00+00:00"
    }
    assert undo._unmasked_marks(before, frozenset()) is marks


# --- 다시 잇기 · 기간 되돌리기와 함께 맺는 선(2026-12-19 점검) ------------------------------
#
# 개수 제약을 「이미 선이 있나」 로 읽어 본 뒤 넣는 길은 세기 전에 제한 쪽 끝을 잠근다(화면의
# 관계 추가 · 관계 파일 — `relations.require_cardinality`). 되돌리기의 다시 잇기와 기간
# 되돌리기만 잠그지 않고 세어, 같은 끝에 화면이 같은 순간에 맺은 선과 서로 커밋 전 선을 못 보고
# 둘 다 넣었다 — 하나만 둘 수 있는 소속 · 공급사가 둘.


def _emptied(client: TestClient, admin: Signed) -> tuple[dict[str, str], str, str, str]:
    """`_moved` 판(툴 T-1 의 소속 미국사 → 한국사) 뒤 사람이 한국사 선을 끊어 소속이 비었고,
    관리자가 소속을 「하나만」 으로 조였다 — (이름들, 판, T-1 id, 일본사 id). 되돌리면 미국사
    선을 다시 잇는데, 그 틈에 화면에서 일본사를 맺을 수 있다."""
    names, run_id, t1 = _moved(client, admin)
    tool, owner = names["tool"], names["owner"]
    profile = client.get(f"/api/objects/{tool}/{t1}", headers=admin.headers).json()
    edge = next(one for one in profile["related"] if one["object_label"] == "한국사")
    cut = client.delete(
        f"/api/objects/{tool}/{t1}/relations/{edge['relation_id']}", headers=admin.headers
    )
    assert cut.status_code == 204, cut.text
    _tighten(client, admin, owner)
    c3 = next(
        one["id"] for one in _rows(client, admin, names["company"]) if one["key"] == "C-3"
    )
    return names, run_id, t1, str(c3)


def test_다시_잇는_틈에_화면이_같은_끝에_맺은_선을_기다렸다가_보고_다시_잇지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """화면이 T-1 에 일본사를 맺는 중(끝을 잠그고 넣었고 커밋 전)에 되돌리기를 적용한다. 적용은
    다시 이을 선의 끝(T-1)을 잠그려 그 커밋을 기다렸다가, 일본사 선을 보고 미국사 줄을 오류로
    둔다(전부 거둔다). 안 잠그던 때는 커밋 전 선을 못 보고 미국사를 다시 이어 T-1 의 소속이
    둘이 됐다."""
    names, run_id, t1, c3 = _emptied(client, admin)
    tool, owner = names["tool"], names["owner"]
    job_id = _start_undo(client, admin, run_id, apply=True)

    other = SessionLocal()
    try:
        _held_add(other, admin, owner, t1, c3)
        waited = _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    assert waited, "적용이 다시 이을 선의 끝을 잠그려 기다려야 한다"
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    assert done["result"]["applied"] is False, done["result"]
    row = next(one for one in done["result"]["rows"] if "미국사" in one["label"])
    assert row["action"] == "error" and "그 사이 다른 선이 이어졌습니다" in row["message"], row
    assert _edges(client, admin, tool, t1) == {"일본사"}


def test_되돌리기가_다시_이은_끝에_화면이_맺으면_되돌리기의_커밋을_기다렸다가_409(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """반대 차례 — 되돌리기가 미국사 선을 다시 이은 뒤 커밋하기 전에 화면이 T-1 에 일본사를
    맺는다. 화면은 끝을 잠그려 되돌리기의 커밋을 기다렸다가 미국사 선을 보고 409 다. 안 잠그던
    때는 되돌리기가 그 끝을 쥐지 않아 화면이 커밋 전 선을 못 보고 넣었다."""
    names, run_id, t1, c3 = _emptied(client, admin)
    tool, owner = names["tool"], names["owner"]

    other = SessionLocal()
    got: dict[str, Any] = {}
    try:
        user = other.scalar(select(User).where(User.email == admin.email))
        run = other.get(BundleRun, uuid.UUID(run_id))
        assert user is not None and run is not None
        assert undo.run_undo(other, user, run, apply=True).applied is True
        adding = threading.Thread(
            target=lambda: got.__setitem__("added", _link(client, admin, tool, t1, owner, c3))
        )
        adding.start()
        try:
            waited = _blocked_or_done(db, adding)
        finally:
            other.commit()
            adding.join(timeout=30)
    finally:
        other.rollback()
        other.close()
    assert not adding.is_alive(), "화면의 관계 추가가 끝나지 않았다"
    assert waited, "화면이 되돌리기가 쥔 끝을 기다려야 한다"
    assert got["added"].status_code == 409, got["added"].text
    assert got["added"].json()["error"]["code"] == code("OBJECTS", 23)
    assert _edges(client, admin, tool, t1) == {"미국사"}


def test_기간을_넓혀_되돌리는_틈에_화면이_같은_때로_맺은_선을_기다렸다가_보고_되돌리지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """판이 A → P1 의 끝날을 7월 1일로 닫았다. 되돌리면 그날부터 다시 열린다 — 그 틈에 화면이
    A → P2 를 7월 1일부터로 맺는 중(커밋 전)이면, 적용은 A 를 잠그려 기다렸다가 P2 를 보고 그
    줄을 오류로 둔다. 안 잠그던 때는 커밋 전 선을 못 보고 기간을 되돌려 7월 뒤 A 의 공급사가
    둘이 됐다."""
    w = _suppliers(client, admin, "many_to_one")
    part, kind, made = w["part"], w["kind"], w["made"]
    closed = _links(
        client, admin, part, [{"src": "A", "relation": kind, "dst": "P1", "valid_to": JUL}]
    )
    job_id = _start_undo(client, admin, closed["run_id"], apply=True)

    other = SessionLocal()
    try:
        _held_add(
            other,
            admin,
            kind,
            made["A"]["id"],
            made["P2"]["id"],
            valid_from=date.fromisoformat(JUL),
        )
        waited = _run_while_held(db, job_id, other.commit)
    finally:
        other.rollback()
        other.close()
    assert waited, "적용이 기간을 넓힐 선의 끝을 잠그려 기다려야 한다"
    done = _job(client, admin, job_id)
    assert done["status"] == "done", done
    assert done["result"]["applied"] is False, done["result"]
    [row] = done["result"]["rows"]
    assert row["action"] == "error" and "하나만" in row["message"], row
    assert _periods(db, kind) == {
        (made["P1"]["id"], None, date(2026, 7, 1)),
        (made["P2"]["id"], date(2026, 7, 1), None),
    }


def test_되돌리기_계획은_다시_이을_선의_끝을_잠그지_않고_적용은_잠근다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """계획은 해 보고 거둘 뿐이라 끝을 잠그지 않는다 — 적용이 다시 세며 잠근다(관계 파일의
    미리 보기와 같다). 다른 연결이 T-1 줄을 공유 잠금(`FOR SHARE` — 선을 넣는 외래 키의 `KEY
    SHARE` 와는 안 부딪고 끝 잠금과만 부딪는다)으로 쥔 채, 잠금을 1초만 기다리게 해서 본다."""
    _names, run_id, t1, _c3 = _emptied(client, admin)

    holder = SessionLocal()
    work = SessionLocal()
    try:
        holder.execute(
            select(ObjectInstance.id)
            .where(ObjectInstance.id == uuid.UUID(t1))
            .with_for_update(read=True)
        ).all()
        user = work.scalar(select(User).where(User.email == admin.email))
        run = work.get(BundleRun, uuid.UUID(run_id))
        assert user is not None and run is not None
        work.execute(text("SET LOCAL lock_timeout = '1s'"))
        planned = undo.run_undo(work, user, run, apply=False)
        assert planned.ok, planned.plan.rows
        with pytest.raises(OperationalError, match="lock timeout"):
            undo.run_undo(work, user, run, apply=True)
    finally:
        work.rollback()
        work.close()
        holder.rollback()
        holder.close()


def test_되돌리기_적용은_고칠_객체도_끝과_한_id_차례로_먼저_잠가_다른_쓰기와_교착하지_않는다(
    client: TestClient, admin: Signed, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """한 판이 툴 Y 의 이름을 고치고(객체 줄) 툴 X 의 소속을 미국사 → 한국사로 맞췄다(id 는
    Y < X). 소속을 「하나만」 으로 조인 뒤 되돌리면 적용은 다시 이을 선의 끝 X 를 줄을 돌기
    전에 잠근다. 이 판이 고친 Y 는 줄마다(`_object` — 기록의 역순, 선의 줄 뒤) 잡던 때는, 여러
    줄을 **id 차례로 한 문장에** 잡는 다른 쓰기(관계 파일 적용 · 일괄 수정 · 병합)가 그 틈에
    Y 를 쥔 채 X 를 기다리고 되돌리기는 Y 줄에서 Y 를 기다려 교착했다 — PostgreSQL 이 한쪽을
    끊어 그쪽이 통째로 되돌아갔다(2026-12-19 검토). 이제 적용은 Y 도 X 와 한 id 차례로 먼저
    잡아, 그 쓰기는 되돌리기의 커밋을 기다렸다가 둘 다 잡는다.

    되돌리기를 줄을 돌기 전 자리(`_edited_since` — 끝을 잠근 뒤)에 세워 두고 다른 쓰기를
    보낸다 — 그 쓰기가 잠금을 기다리는 것을 DB 에서 본 뒤에 되돌리기를 푼다."""
    base, names = _world(admin.workspace)
    owner = _uniq("ownedby")
    base["ontology"]["relation_types"].append(
        {
            "slug": owner,
            "label": "소속",
            "src_type_slugs": [names["tool"]],
            "dst_type_slugs": [names["company"]],
        }
    )
    base["objects"][0]["rows"].append({"key": "C-2", "label": "한국사"})
    assert bundle_import(client, admin, base)["applied"] is True
    tool = names["tool"]
    _tools(
        client, admin, tool, [{"key": "T-1", "label": "툴1"}, {"key": "T-2", "label": "툴2"}]
    )
    keyed = {one["key"]: uuid.UUID(one["id"]) for one in _rows(client, admin, tool)}
    (y_key, y_id), (x_key, x_id) = sorted(keyed.items(), key=lambda one: one[1])
    _links(client, admin, tool, [{"src": x_key, "relation": owner, "dst": "C-1"}])
    loaded = bundle_import(
        client,
        admin,
        {
            "objects": [
                {
                    "type_slug": tool,
                    "workspace_slug": admin.workspace,
                    "rows": [{"key": y_key, "label": "바뀐 이름"}],
                }
            ],
            "relations": [
                {
                    "type_slug": tool,
                    "rows": [{"src": x_key, "relation": owner, "dst": "C-2"}],
                    "mode": "replace",
                }
            ],
            "apply": True,
        },
    )
    assert loaded["applied"] is True, loaded
    run_id = uuid.UUID(loaded["run_id"])
    _tighten(client, admin, owner)

    original = undo._edited_since
    entered, gate = threading.Event(), threading.Event()

    def pausing(*args: Any, **kwargs: Any) -> set[uuid.UUID]:
        if not entered.is_set():
            entered.set()
            assert gate.wait(30), "되돌리기를 풀지 않았다"
        return original(*args, **kwargs)

    monkeypatch.setattr(undo, "_edited_since", pausing)
    results: dict[str, Any] = {}

    def undoing() -> None:
        with SessionLocal() as work:
            user = work.scalar(select(User).where(User.email == admin.email))
            run = work.get(BundleRun, run_id)
            assert user is not None and run is not None
            try:
                results["undo"] = undo.run_undo(work, user, run, apply=True).applied
                work.commit()
            except Exception as caught:  # 무엇이 났나를 아래에서 말한다(교착 등)
                work.rollback()
                results["undo"] = caught

    def locking() -> None:
        # 관계 파일 적용(`relations.hold_ends`) · 일괄 수정 · 병합(`_lock_for_rewrite`)처럼 —
        # 여러 객체 줄을 id 차례로 한 문장에.
        with SessionLocal() as work:
            try:
                work.execute(text("SET LOCAL lock_timeout = '20s'"))
                results["other"] = list(
                    work.scalars(
                        select(ObjectInstance.id)
                        .where(ObjectInstance.id.in_([y_id, x_id]))
                        .order_by(ObjectInstance.id)
                        .with_for_update(key_share=True)
                    )
                )
                work.commit()
            except Exception as caught:  # 교착이면 이쪽이 끊길 수 있다
                work.rollback()
                results["other"] = caught

    first = threading.Thread(target=undoing)
    second = threading.Thread(target=locking)
    first.start()
    try:
        assert entered.wait(30), "되돌리기가 줄을 돌기 전 자리에 안 닿았다"
        second.start()
        waited = _blocked_or_done(db, second)
    finally:
        gate.set()
        first.join(timeout=60)
        if second.ident is not None:
            second.join(timeout=60)
    assert not first.is_alive() and not second.is_alive(), "끝나지 않았다"

    # 교착이면 한쪽이 예외(`DeadlockDetected`)로 끝났다.
    assert results["undo"] is True, repr(results["undo"])
    assert results["other"] == [y_id, x_id], repr(results["other"])
    assert waited, "다른 쓰기가 되돌리기가 쥔 줄을 기다려야 한다"
    assert _edges(client, admin, tool, str(x_id)) == {"미국사"}
    labels = {one["key"]: one["label"] for one in _rows(client, admin, tool)}
    assert labels[y_key] == ("툴1" if y_key == "T-1" else "툴2"), labels
