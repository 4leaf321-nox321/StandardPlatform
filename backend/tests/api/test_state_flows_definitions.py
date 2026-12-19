"""상태 흐름(ADR 0121 §8)은 정의 가져오기 · 스냅샷 복원 · 공통 속성 수정에서도 지킨다 —
2026-12-19 점검 G4.

화면의 속성 수정만 흐름을 지켰다 — 흐름이 있는 속성을 여러 값으로 바꾸면
거절하고(ONTOLOGY-124), 선택할 값을 빼면 그 값의 걸음 · 처음 값도 흐름에서
뺀다(`follow_options`). 정의 가져오기(가져오기 화면 · 스냅샷 복원 · 정의 제안 적용 · 묶음 ·
키트 · 이관 꾸러미가 쓰는 길)와 공통 속성(인터페이스) 수정은 둘 다 하지 않아,

- 여러 값이던 때의 스냅샷을 복원하면 「여러 값 설정을 바꿉니다」 경고만 나오고 막기 흐름이
  말없이 꺼졌다 — 그 뒤 흐름 밖 수정이 모두 저장되고 기록도 남지 않았다.
- 원천이 선택할 값 「접수」 를 「신규」 로 바꾼 정의를 보내면 흐름의 처음 값 「접수」 가 남아,
  「신규」 로 만드는 객체가 모두 FLOWS-0001 로 거절됐다.

흐름을 읽을 때도 처음 값 · 걸음을 지금 선택할 값으로 거른다 — 이미 남은 옛 값 때문에 막히지
않게.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.modules.flows.models import StateFlow
from app.modules.ontology.models import OntologySnapshot
from app.shared.errors import code
from tests.api.conftest import Signed
from tests.api.test_interfaces import _add_common, _make_interface
from tests.api.test_ontology import _make_object, _make_property, _make_type

PATH = "/api/state-flows"
STAGES = ["접수", "검토", "완료"]
#: 접수 → 검토 → 완료. 처음 값은 접수.
STEPS = [{"from": "접수", "to": "검토"}, {"from": "검토", "to": "완료"}]
#: 흐름이 있어 바꾸지 않는다는 말(`flow_services.shape_refusal`).
REFUSED = "상태 흐름이 있어 바꾸지 않습니다"


def _parts(client: TestClient, admin: Signed) -> str:
    slug = _make_type(client, admin, label="부품", key_policy="optional")
    _make_property(
        client, admin, slug, key="stage", label="단계", data_type="enum", enum_options=STAGES
    )
    return slug


def _flow(client: TestClient, admin: Signed, slug: str, *, mode: str = "block") -> str:
    made = client.post(
        PATH,
        json={
            "type_slug": slug,
            "property_key": "stage",
            "steps": STEPS,
            "initial": ["접수"],
            "mode": mode,
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _import(client: TestClient, admin: Signed, schema: dict[str, Any], **params: Any) -> Any:
    done = client.post(
        "/api/ontology/import", params=params, json=schema, headers=admin.headers
    )
    assert done.status_code == 200, done.text
    return done.json()


def _stage(slug: str, **prop: Any) -> dict[str, Any]:
    return {"types": [{"slug": slug, "properties": [{"key": "stage", **prop}]}]}


def _row(db: Session, flow_id: str) -> StateFlow:
    db.expire_all()
    found = db.get(StateFlow, uuid.UUID(flow_id))
    assert found is not None
    return found


def _stage_def(client: TestClient, admin: Signed, slug: str) -> dict[str, Any]:
    got = client.get(f"/api/ontology/types/{slug}/properties", headers=admin.headers)
    assert got.status_code == 200, got.text
    return next(one for one in got.json() if one["key"] == "stage")


def _create(client: TestClient, who: Signed, slug: str, stage: str) -> Any:
    return client.post(
        f"/api/objects/{slug}",
        json={
            "label": f"볼트 {uuid.uuid4().hex[:6]}",
            "workspace_slug": who.workspace,
            "properties": {"stage": stage},
        },
        headers=who.headers,
    )


def _listed(client: TestClient, who: Signed, slug: str) -> list[dict[str, Any]]:
    got = client.get(PATH, params={"type_slug": slug}, headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def test_정의_가져오기는_흐름이_있는_속성을_여러_값으로_바꾸지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    slug = _parts(client, admin)
    _flow(client, admin, slug)

    plan = _import(client, admin, _stage(slug, multi=True))
    assert any(REFUSED in one and f"{slug}.stage" in one for one in plan["errors"]), plan
    applied = _import(client, admin, _stage(slug, multi=True), dry_run="false")
    assert applied["applied"] is False and any(REFUSED in one for one in applied["errors"])
    assert _stage_def(client, admin, slug)["multi"] is False
    # 흐름은 그대로 판정한다 — 목록에 있고, 막기가 흐름 밖 만들기를 거절한다.
    assert [one["property_key"] for one in _listed(client, manager, slug)] == ["stage"]
    refused = _create(client, manager, slug, "완료")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == code("FLOWS", 1)

    # 모양을 안 바꾸는 가져오기는 그대로 된다 — 흐름이 있다고 막지 않는다.
    same = _import(client, admin, _stage(slug, multi=False, label="공정 단계"))
    assert same["errors"] == [], same


def test_여러_값이던_때의_스냅샷을_복원해도_흐름을_말없이_끄지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    slug = _parts(client, admin)
    _flow(client, admin, slug)
    then = OntologySnapshot(
        actor_label="시험",
        reason="단계가 여러 값이던 때",
        schema={
            "types": [
                {
                    "slug": slug,
                    "label": "부품",
                    "properties": [
                        {
                            "key": "stage",
                            "label": "단계",
                            "data_type": "enum",
                            "enum_options": STAGES,
                            "multi": True,
                        }
                    ],
                }
            ]
        },
    )
    db.add(then)
    db.commit()

    restored = client.post(f"/api/ontology/snapshots/{then.id}/restore", headers=admin.headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["applied"] is False
    assert any(REFUSED in one for one in restored.json()["errors"]), restored.json()
    assert _stage_def(client, admin, slug)["multi"] is False
    assert [one["property_key"] for one in _listed(client, admin, slug)] == ["stage"]


def test_가져오기가_뺀_선택할_값은_흐름의_걸음과_처음_값에서도_빠진다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """원천이 「접수」 를 「신규」 로 바꾼 정의 — 가져오기는 빼기 + 더하기로 본다."""
    slug = _parts(client, admin)
    flow_id = _flow(client, admin, slug)
    renamed = ["신규", "검토", "완료"]

    plan = _import(client, admin, _stage(slug, enum_options=renamed))
    assert plan["errors"] == [], plan
    warned = [one for one in plan["warnings"] if "고를 값에서 접수" in one]
    assert warned and "상태 흐름의 걸음 · 처음 값에서도" in warned[0], plan["warnings"]
    applied = _import(client, admin, _stage(slug, enum_options=renamed), dry_run="false")
    assert applied["applied"] is True, applied

    # 화면의 속성 수정과 같다 — 뺀 값의 걸음 · 처음 값이 흐름의 행에서도 빠진다.
    row = _row(db, flow_id)
    assert row.initial == []
    assert row.steps == [{"from": "검토", "to": "완료"}]
    # 처음 값이 비어 「신규」 로 만들 수 있다(예전에는 모두 FLOWS-0001).
    made = _create(client, manager, slug, "신규")
    assert made.status_code == 201, made.text


def test_흐름에_남은_옛_값은_판정과_안내에서_빠진다(
    client: TestClient, admin: Signed, manager: Signed, db: Session
) -> None:
    """옛 판의 가져오기가 남긴 찌꺼기 — 선택할 값에 없는 처음 값 · 걸음. 흐름을 다시 저장하기
    전에도 그 값 때문에 막히지 않는다."""
    slug = _parts(client, admin)
    flow_id = _flow(client, admin, slug)
    db.execute(
        update(StateFlow)
        .where(StateFlow.id == uuid.UUID(flow_id))
        .values(initial=["옛단계"], steps=[*STEPS, {"from": "옛단계", "to": "검토"}])
    )
    db.commit()

    made = _create(client, manager, slug, "검토")
    assert made.status_code == 201, made.text
    got = client.get(f"{PATH}/{flow_id}", headers=admin.headers)
    assert got.status_code == 200, got.text
    assert got.json()["initial"] == []
    assert [(one["from"], one["to"]) for one in got.json()["steps"]] == [
        ("접수", "검토"),
        ("검토", "완료"),
    ]
    schema = client.get("/api/ontology/schema", headers=manager.headers).json()
    mine = next(one for one in schema["types"] if one["slug"] == slug)
    assert mine["flows"][0]["initial"] == []


def _bound(client: TestClient, admin: Signed) -> tuple[str, str, str]:
    """공통 속성 「단계」 를 받은 타입과 그 칸의 흐름 — 흐름은 구현 타입의 속성에 선다."""
    iface = _make_interface(client, admin, label="절차")
    made = _add_common(
        client, admin, iface, key="stage", label="단계", data_type="enum", enum_options=STAGES
    )
    assert made.status_code == 201, made.text
    kind = _make_type(
        client, admin, label="부품", key_policy="optional", interface_slugs=[iface]
    )
    return iface, kind, _flow(client, admin, kind)


def _common(**shape: Any) -> dict[str, Any]:
    return {"key": "stage", "label": "단계", "data_type": "enum", **shape}


def test_공통_속성을_여러_값으로_바꾸면_구현_타입의_흐름을_보고_거절한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    iface, kind, flow_id = _bound(client, admin)

    refused = client.patch(
        f"/api/ontology/interfaces/{iface}/properties/stage",
        json=_common(enum_options=STAGES, multi=True),
        headers=admin.headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == code("ONTOLOGY", 124)
    assert REFUSED in refused.json()["error"]["message"]
    assert f"{kind}.stage" in refused.json()["error"]["message"]
    assert _stage_def(client, admin, kind)["multi"] is False

    # 선택할 값을 줄이면 구현 타입의 흐름도 따라간다.
    shrunk = client.patch(
        f"/api/ontology/interfaces/{iface}/properties/stage",
        json=_common(enum_options=["접수", "검토"]),
        headers=admin.headers,
    )
    assert shrunk.status_code == 200, shrunk.text
    row = _row(db, flow_id)
    assert row.steps == [{"from": "접수", "to": "검토"}]
    assert row.initial == ["접수"]


def test_정의_가져오기가_공통_속성을_여러_값으로_바꾸면_구현_타입의_흐름을_보고_막는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    iface, kind, flow_id = _bound(client, admin)

    multi = {"interfaces": [{"slug": iface, "properties": [{"key": "stage", "multi": True}]}]}
    plan = _import(client, admin, multi)
    assert any(REFUSED in one and f"{kind}.stage" in one for one in plan["errors"]), plan

    # 선택할 값을 빼는 공통 속성 — 미리 보기가 흐름도 바뀐다고 말하고, 적용하면 따라간다.
    fewer = {
        "interfaces": [
            {"slug": iface, "properties": [{"key": "stage", "enum_options": ["검토", "완료"]}]}
        ]
    }
    plan = _import(client, admin, fewer)
    assert plan["errors"] == [], plan
    assert any("상태 흐름의 걸음 · 처음 값에서도" in one for one in plan["warnings"]), plan
    applied = _import(client, admin, fewer, dry_run="false")
    assert applied["applied"] is True, applied
    row = _row(db, flow_id)
    assert row.steps == [{"from": "검토", "to": "완료"}]
    assert row.initial == []


def test_값이_많아_미룬_종류_변경도_흐름이_있으면_미리_막는다(
    client: TestClient, admin: Signed, manager: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """요청 안에서 저장값을 훑지 않는 큰 종류 변경 — 작업에서야 막히지 않게 계획이 먼저
    말한다."""
    from app.modules.ontology import retype

    slug = _parts(client, admin)
    _flow(client, admin, slug, mode="warn")
    for stage in ("접수", "검토"):
        _make_object(client, manager, slug, label=f"볼트 {stage}", properties={"stage": stage})
    monkeypatch.setattr(retype, "RETYPE_INLINE", 1)

    plan = _import(client, admin, _stage(slug, data_type="text"))
    assert any("적용 작업에서 검사합니다" in one for one in plan["warnings"]), plan
    assert any(REFUSED in one and f"{slug}.stage" in one for one in plan["errors"]), plan
