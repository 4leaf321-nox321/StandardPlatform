"""지표의 열람 제한(ADR 0112 §4) — 정의가 **지나는 타입**마다 규칙을 본다.

원천 타입만 보던 때(2026-12-19 점검)는 참조 칸 「과제」 를 기준으로 쓴 지표가 객체
화면에서는 404 인 대외비 과제의 이름과 과제별 수를 그대로 냈고, 참조 너머의 가린 칸
(`ref.part.ref.supplier.cost_grade`)이 객체 통계에서는 403 인 값을 기준 값으로 냈다. 분모
지표의 원천도 보지 않았다.

- 기준 · 거르기의 주소가 걸음으로 닿는 타입이나 참조 칸이 가리키는 타입(인터페이스면 구현
  타입)에 그 사람에게 걸리는 타입 · 값 규칙이 있거나, 그 타입들의 가린 칸을 정의가 쓰면 그
  지표는 그 사람에게 없다 — 넉넉히 가린다(그 타입을 지나기만 해도).
- 분모 지표가 그 사람에게 가려졌으면 비율 지표도 없다 — 값뿐 아니라 눈여겨볼 것 · 그 알림도
  (규칙 전에 알림 받기를 켜 둔 사람에게도).
- 가려진 지표의 알림 받기는 없는 지표와 같은 404 다(이름이 든 403 이 아니라) — 「알림 받는
  지표」 에도 안 나오고, 켜 둔 사람만 slug 로 해제한다.
- 기준 값의 이름표는 보는 사람이 못 보는 객체의 이름을 「(볼 수 없는 객체)」 로 가린다 — 셀은
  전부를 보고 셌으므로 값에 그 사람이 못 보는 객체가 들 수 있다(부서로 좁힌 설치).
- 경보를 만든 뒤 지표가 그 사람에게 가려지면 경보는 돌지도 알리지도 않고(「가려짐」 만 적는다)
  발생 목록에서도 빠진다 — 다시 보이면 다음 계산부터 그대로 돈다.
- 남긴 결과는 남긴 사람이 보던 것을 다 보는 사람만 연다 — 남긴 사람의 눈으로 이름 · 조합을
  풀어 둔 답이다.

규칙은 설치 전체에 걸리므로 시험마다 규칙 표를 비운다(같은 DB 의 다른 시험에 새지 않게).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.modules.metrics import access, alerts
from app.modules.metrics.models import (
    MetricAlert,
    MetricAlertEvent,
    MetricAnalysisResult,
    MetricDef,
)
from app.modules.objects.system import HIDDEN_LABEL
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.shared import viewlimits
from app.shared.errors import code
from tests.api.conftest import Signed, _login, _make_user, notifications_of
from tests.api.test_insights import _mine, _scan, _setup, _watch, _watching
from tests.api.test_interfaces import _make_interface
from tests.api.test_linked_fields import _relate
from tests.api.test_metric_alerts import _after, _create, _sprt_world
from tests.api.test_metric_analysis import _analysis
from tests.api.test_metric_saved_analyses import _path, _save
from tests.api.test_metric_saved_follow import _planted, _results
from tests.api.test_metrics import _define, _prop, _read
from tests.api.test_ontology import _make_object, _make_relation, _make_type
from tests.api.test_view_restrictions import _made
from tests.api.test_view_scope import _elsewhere


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


MONTH = {"address": "properties.received", "grain": "month"}


def _records(client: TestClient, admin: Signed) -> dict[str, str]:
    """불량 기록 ─project→ 과제 · ─part→ 부품 ─supplier→ 공급사 · ─plant→ 공장, ─subject→ 평가
    대상(인터페이스 — 설비 · 금형이 구현). 판매는 분모의 원천."""
    project = _make_type(client, admin, label="과제")
    _prop(
        client,
        admin,
        project,
        "level",
        "보안등급",
        data_type="enum",
        enum_options=["공개", "대외비"],
    )
    plant = _make_type(client, admin, label="공장")
    supplier = _make_type(client, admin, label="공급사")
    _prop(client, admin, supplier, "cost_grade", "원가 등급", data_type="text")
    part = _make_type(client, admin, label="부품")
    _prop(
        client,
        admin,
        part,
        "supplier",
        "공급사",
        data_type="object_ref",
        ref_type_slug=supplier,
    )
    _prop(client, admin, part, "plant", "공장", data_type="object_ref", ref_type_slug=plant)
    subject = _make_interface(client, admin, label="평가 대상")
    equipment = _make_type(client, admin, label="설비", interface_slugs=[subject])
    mold = _make_type(client, admin, label="금형", interface_slugs=[subject])
    record = _make_type(client, admin, label="불량 기록", usage="log")
    _prop(
        client, admin, record, "project", "과제", data_type="object_ref", ref_type_slug=project
    )
    _prop(
        client, admin, record, "part", "교체 부품", data_type="object_ref", ref_type_slug=part
    )
    _prop(
        client,
        admin,
        record,
        "subject",
        "평가 대상",
        data_type="object_ref",
        ref_type_slug=subject,
    )
    _prop(client, admin, record, "symptom", "증상", data_type="text")
    _prop(client, admin, record, "received", "접수일", data_type="date")
    # 대상을 안 정한 참조 칸(「아무 타입이나」) — 어느 타입의 객체든 가리킬 수 있다.
    _prop(client, admin, record, "anyref", "아무 참조", data_type="object_ref")
    loose = _make_relation(client, admin, "loose", label="이어진 것")
    sale = _make_type(client, admin, label="판매", usage="log")
    _prop(client, admin, sale, "month", "판매월", data_type="date")
    _prop(client, admin, sale, "units", "대수", data_type="number")
    return {
        "project": project,
        "plant": plant,
        "supplier": supplier,
        "part": part,
        "equipment": equipment,
        "mold": mold,
        "record": record,
        "loose": loose,
        "sale": sale,
    }


def test_정의가_지나는_타입에_걸린_규칙이면_그_지표는_그_사람에게_없다(
    client: TestClient, admin: Signed, member: Signed
) -> None:
    far = _elsewhere(client, admin)
    w = _records(client, admin)
    sales = _define(
        client,
        admin,
        source=w["sale"],
        spec={
            "measure": "sum",
            "measure_field": "properties.units",
            "time": {"address": "properties.month", "grain": "month"},
        },
        label="판매 대수",
        recompute=False,
    )["slug"]

    def define(label: str, **spec: Any) -> str:
        body = {"measure": "count", "time": MONTH, **spec}
        found = _define(
            client, admin, source=w["record"], spec=body, label=label, recompute=False
        )
        return str(found["slug"])

    symptom = [{"name": "symptom", "address": "properties.symptom"}]
    hidden = {
        "참조 칸 기준 — 값 규칙이 걸린 과제": define(
            "과제별", dimensions=[{"name": "project", "address": "properties.project"}]
        ),
        "참조 너머의 가린 칸 기준": define(
            "등급별",
            dimensions=[{"name": "grade", "address": "ref.part.ref.supplier.cost_grade"}],
        ),
        "끝 칸이 타입 규칙 타입을 가리키는 참조": define(
            "공장별", dimensions=[{"name": "plant", "address": "ref.part.plant"}]
        ),
        "거르기만 가린 칸을 지난다": define(
            "등급 A 만",
            dimensions=symptom,
            filters=[{"field": "ref.part.ref.supplier.cost_grade", "op": "eq", "value": "A"}],
        ),
        "인터페이스를 가리키는 참조 — 구현 타입 하나에 타입 규칙": define(
            "평가 대상별", dimensions=[{"name": "subject", "address": "properties.subject"}]
        ),
        "상대 타입을 안 정한 관계": define(
            "이어진 것별", dimensions=[{"name": "linked", "address": f"out.{w['loose']}"}]
        ),
        "대상을 안 정한 참조 칸": define(
            "아무 참조별", dimensions=[{"name": "anyref", "address": "properties.anyref"}]
        ),
        "분모 지표의 원천에 타입 규칙": define(
            "판매 대비",
            dimensions=symptom,
            denominator={"metric": sales, "on": [], "time": "period", "per": 100},
        ),
    }
    shown = {
        "자기 칸만": define("증상별", dimensions=symptom),
        "칸 규칙이 있는 타입을 지나지만 가린 칸은 안 씀": define(
            "공급사별",
            dimensions=[{"name": "supplier", "address": "ref.part.ref.supplier.label"}],
        ),
    }
    _made(
        client,
        admin,
        type_slug=w["project"],
        kind="row",
        key="level",
        values=["대외비"],
        workspaces=[far],
    )
    _made(
        client,
        admin,
        type_slug=w["supplier"],
        kind="field",
        key="cost_grade",
        workspaces=[far],
    )
    _made(client, admin, type_slug=w["plant"], kind="type", workspaces=[far])
    _made(client, admin, type_slug=w["mold"], kind="type", workspaces=[far])
    _made(client, admin, type_slug=w["sale"], kind="type", workspaces=[far])

    got = client.get("/api/metrics", headers=member.headers)
    assert got.status_code == 200, got.text
    listed = {one["slug"] for one in got.json()}
    for why, slug in hidden.items():
        found = client.get(f"/api/metrics/{slug}", headers=member.headers)
        assert found.status_code == 404, (why, found.text)
        assert slug not in listed, why
        # 값 · 기준 값 고르개도 같은 문이다(MCP metric_query 도 이 경로를 부른다).
        values = client.get(f"/api/metrics/{slug}/values", headers=member.headers)
        assert values.status_code == 404, (why, values.text)
    picker = client.get(
        f"/api/metrics/{hidden['참조 칸 기준 — 값 규칙이 걸린 과제']}/dims",
        params={"name": "project"},
        headers=member.headers,
    )
    assert picker.status_code == 404, picker.text
    for why, slug in shown.items():
        found = client.get(f"/api/metrics/{slug}", headers=member.headers)
        assert found.status_code == 200, (why, found.text)
        assert slug in listed, why
    # 시스템 관리자에게는 규칙이 안 걸린다.
    for slug in [*hidden.values(), *shown.values()]:
        assert client.get(f"/api/metrics/{slug}", headers=admin.headers).status_code == 200


def test_분모_정의가_가린_칸을_쓰거나_분모_원천에_값_규칙이_걸려도_비율_지표를_가린다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """분모의 원천에 타입 규칙이 걸릴 때만이 아니다 — 분모 정의가 그 사람에게 가린 칸(대수)을
    쓰거나 분모의 원천에 값 규칙이 걸려도 그 사람에게 분모 지표가 없고, 그러면 비율 지표도
    없다(분모도 같은 판정을 거친다). 분모가 안 쓰는 칸의 규칙은 비율 지표를 가리지 않는다."""
    w = _records(client, admin)
    record_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["record"]))
    sale_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["sale"]))
    assert record_type is not None and sale_type is not None
    den = MetricDef(
        slug=f"m_{uuid.uuid4().hex[:12]}",
        label="판매 대수",
        source_type_id=sale_type.id,
        spec={
            "measure": "sum",
            "measure_field": "properties.units",
            "time": {"address": "properties.month", "grain": "month"},
        },
    )
    ratio = MetricDef(
        slug=f"m_{uuid.uuid4().hex[:12]}",
        label="판매 대비",
        source_type_id=record_type.id,
        spec={
            "measure": "count",
            "time": MONTH,
            "denominator": {"metric": den.slug, "on": [], "time": "period", "per": 100},
        },
    )
    db.add_all([den, ratio])
    db.commit()
    units = viewlimits.ViewLimits(masked={sale_type.id: frozenset({"units"})})
    assert access.blocked(units, den) and access.blocked(units, ratio)
    rows = viewlimits.ViewLimits(rows=(viewlimits.RowLimit(sale_type.id, "units", ("0",)),))
    assert access.blocked(rows, ratio), "분모 원천의 값 규칙"
    other = viewlimits.ViewLimits(masked={sale_type.id: frozenset({"memo"})})
    assert not access.blocked(other, ratio), "분모가 안 쓰는 칸의 규칙은 그대로"


def test_닿는_타입에는_정의에_적힌_객체의_타입도_든다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """「위 전부」(`id.above`)처럼 객체 id 를 값으로 적은 조건은 그 객체의 타입(값의 타입의
    트리)을 지난다 — 정의에 적힌 객체의 타입도 닿는 타입이다. 칸이 없는 조건이라 주소로는 안
    보인다."""
    w = _records(client, admin)
    hinge = _make_object(client, admin, w["part"], label="힌지")
    record_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["record"]))
    part_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["part"]))
    assert record_type is not None and part_type is not None
    metric = MetricDef(
        slug=f"m_{uuid.uuid4().hex[:12]}",
        label="힌지를 담은 것",
        source_type_id=record_type.id,
        spec={"filters": [{"field": "id", "op": "above", "value": hinge["id"]}]},
    )
    db.add(metric)
    db.commit()
    found = access.Reacher(db).of(metric)
    assert part_type.id in found.types and record_type.id in found.types
    assert not found.anything and found.denominator is None


@pytest.mark.usefixtures("department_scope")
def test_기준_값의_이름은_보는_사람이_못_보는_객체를_가린다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """부서로 좁힌 설치 — 내 부서 기록이 남의 부서 부품을 가리킨다. 셀은 전부를 보고
    셌으므로 그 부품도 기준 값으로 서는데, 그 이름은 객체 화면에서처럼 가린다(수는 그대로 —
    내 부서 기록의 수다)."""
    other = _elsewhere(client, admin)
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    record = _make_type(client, admin, label="기록", usage="log")
    _prop(
        client, admin, record, "part", "교체 부품", data_type="object_ref", ref_type_slug=part
    )
    _prop(client, admin, record, "received", "접수일", data_type="date")
    uses = _make_relation(
        client,
        admin,
        "uses",
        label="쓴 부품",
        src_type_slugs=[record],
        dst_type_slugs=[part],
        cardinality="many_to_one",  # 기록마다 하나 — 여러 값 기준이면 파레토가 거절한다
    )
    mine = _make_object(client, admin, part, label=f"우리부품{tag}")
    theirs = _make_object(client, admin, part, label=f"남의부품{tag}", workspace_slug=other)
    for target in (mine, theirs):
        made = _make_object(
            client,
            admin,
            record,
            label=f"기록{target['label']}",
            properties={"part": target["id"], "received": "2026-01-15"},
        )
        _relate(client, admin, record, made["id"], uses, target["id"])
    metric = _define(
        client,
        admin,
        source=record,
        spec={
            "measure": "count",
            "time": MONTH,
            "dimensions": [
                {"name": "part", "address": "properties.part"},
                {"name": "used", "address": f"out.{uses}"},
            ],
        },
        label="부품별",
    )
    slug = metric["slug"]
    named = sorted([mine["label"], theirs["label"]])
    masked = sorted([mine["label"], HIDDEN_LABEL])

    def cells(who: Signed, name: str) -> list[str]:
        found = _read(client, who, slug, dims=name)["cells"]
        return sorted(one["labels"][name] for one in found)

    assert cells(admin, "part") == named and cells(admin, "used") == named
    assert cells(manager, "part") == masked, "참조 칸 기준 — 남의 부서 부품의 이름을 가린다"
    assert cells(manager, "used") == masked, "관계 기준도 같다"
    picker = _read(client, manager, slug, "dims", name="part")["values"]
    assert sorted(one["label"] for one in picker) == masked
    found = _read(client, manager, slug, "dims", name="part", q=theirs["label"])["values"]
    assert found == [], "가린 이름으로는 찾히지 않는다"
    lines = _read(client, manager, slug, "series", split="part")["lines"]
    assert sorted(one["label"] for one in lines) == masked
    pareto = _analysis(client, manager, slug, "pareto", dim="part")
    assert sorted(one["label"] for one in pareto["items"]) == masked, "분석도 보는 사람의 눈"
    assert (
        sorted(
            one["label"]
            for one in _analysis(client, admin, slug, "pareto", dim="part")["items"]
        )
        == named
    )


def test_요청에_적은_규칙에_가린_전역_객체는_이름을_풀지_않는다(
    client: TestClient, admin: Signed, manager: Signed
) -> None:
    """요청에 적은 값(요약할 값 · 두 값 견주기)은 아무 id 나 될 수 있어 보는 사람이 못 보는
    객체는 이름을 풀지 않는다(`recipes.common.hidden_objects` — `~visible_owner_clause`).
    타입 · 값 규칙에 가린 **전역** 객체(소유 부서 없음)는 소유 부서 예외가
    `NULL IN (내 부서)` 로 NULL 이라 뒤집은 조건도 NULL 이 되어 「못 보는 것」 으로 안
    잡혔다 — 열람 제한의 coalesce 로 고쳤고(2026-12-19 점검) 이 자리의 전용 시험이
    없었다(재점검). 부서에 속한 사람 · 기본 설치(`VIEW_SCOPE=all`)."""
    far = _elsewhere(client, admin)
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    record = _make_type(client, admin, label="기록", usage="log")
    _prop(
        client, admin, record, "part", "교체 부품", data_type="object_ref", ref_type_slug=part
    )
    _prop(client, admin, record, "received", "접수일", data_type="date")
    seen = _make_object(client, admin, part, label=f"보이는부품{tag}")
    _make_object(
        client,
        admin,
        record,
        label=f"기록{tag}",
        properties={"part": seen["id"], "received": "2026-01-15"},
    )
    slug = _define(
        client,
        admin,
        source=record,
        spec={
            "measure": "count",
            "time": MONTH,
            "dimensions": [{"name": "part", "address": "properties.part"}],
        },
        label="부품별",
    )["slug"]
    # 지표가 지나지 않는 타입의 전역 객체 — 규칙은 지표를 가리지 않고 그 객체만 가린다.
    review = _make_type(client, admin, label="인사 평가")
    secret = _make_object(client, admin, review, label=f"비밀평가{tag}", workspace_slug=None)
    _made(client, admin, type_slug=review, kind="type", workspaces=[far])

    mine = _analysis(client, manager, slug, "profile", dim="part", value=secret["id"])
    assert mine["value_label"] == secret["id"], mine
    assert f"비밀평가{tag}" not in json.dumps(mine, ensure_ascii=False)
    everything = _analysis(client, admin, slug, "profile", dim="part", value=secret["id"])
    assert everything["value_label"] == f"비밀평가{tag}"
    plain = _analysis(client, manager, slug, "profile", dim="part", value=seen["id"])
    assert plain["value_label"] == f"보이는부품{tag}"


def test_분모_원천이_가려진_비율_지표는_눈여겨볼_것과_알림에서도_빠진다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """판매(분모 지표의 원천)에만 타입 규칙 — 인입률(원천은 기록)의 결론에는 건수와 비율이
    함께 실려 판매 대수가 되짚힌다. 그 사람에게 판매 대수 지표가 없으면 인입률의 눈여겨볼 것 ·
    알림도 없다. 규칙 전에 알림 받기를 켜 둔 사람도 규칙 뒤의 훑기에서는 알림을 받지 않는다
    (보낼 때 다시 보는 판정이 같은 함수다 — 원천만 보던 때는 계속 받았다, 2026-12-19 점검)."""
    w, slug = _setup(client, admin)  # 증상별 월 인입률 — 분모는 판매 대수(원천 판매)
    assert _watch(client, member, slug).status_code == 200  # 규칙 전에 켜 둔다
    _scan(client, admin, slug)
    assert _mine(client, member, slug), "규칙 전에는 보인다"
    assert len(notifications_of(client, member, "metric.insight")) == 1

    far = _elsewhere(client, admin)
    _made(client, admin, type_slug=w["sales"], kind="type", workspaces=[far])
    assert _mine(client, member, slug) == [], "분모가 가려진 비율 지표의 결론은 없다"
    assert _mine(client, admin, slug), "시스템 관리자는 늘 본다"

    # 결론이 모두 새로 선다 — 켜 둔 member 에게는 가지 않고, 같은 때 켠 admin 에게는 간다.
    assert _watch(client, admin, slug).status_code == 200
    db.execute(
        text(
            "DELETE FROM metric_insights WHERE metric_id = (SELECT id FROM metric_defs "
            "WHERE slug = :s)"
        ),
        {"s": slug},
    )
    db.commit()
    _scan(client, admin, slug)
    assert len(notifications_of(client, member, "metric.insight")) == 1, "규칙 뒤로는 안 온다"
    assert len(notifications_of(client, admin, "metric.insight")) == 1
    assert client.get(f"/api/metrics/{slug}", headers=member.headers).status_code == 404


def test_가려진_지표의_알림_받기는_없는_지표와_같은_404_이고_켜_둔_것은_해제만_된다(
    client: TestClient, admin: Signed, member: Signed, manager: Signed
) -> None:
    """인사 평가(타입 규칙: 인사팀만)를 원천으로 하는 지표는 다른 부서 사람에게 없는 지표다 —
    알림 받기를 요청해도 없는 지표와 같은 404(METRICS-94)이고 이름이 나가지 않는다. 지표를 slug
    로 직접 찾아 부서 범위용 403(METRICS-93)에 이름을 실어 내던 때는 slug 를 바꿔 가며 물어
    가려진 지표의 이름을 모을 수 있었다(2026-12-19 점검). 규칙 전에 켜 둔 것은 「알림 받는
    지표」 에 안 나오고, 켜 둔 사람만 slug 로 해제한다 — 안 켠 사람의 해제도 없는 지표와
    같다."""
    far = _elsewhere(client, admin)
    hr = _make_type(client, admin, label="인사 평가", usage="log")
    _prop(client, admin, hr, "evaluated", "평가일", data_type="date")
    label = f"인사 평가 점수 분포 {uuid.uuid4().hex[:6]}"
    slug = _define(
        client,
        admin,
        source=hr,
        spec={
            "measure": "count",
            "time": {"address": "properties.evaluated", "grain": "month"},
        },
        label=label,
        recompute=False,
    )["slug"]
    assert _watch(client, member, slug).status_code == 200  # 규칙 전에 켜 둔다
    _made(client, admin, type_slug=hr, kind="type", workspaces=[far])

    missing = _watch(client, manager, "no-such-metric")
    assert missing.status_code == 404, missing.text
    nowhere = missing.json()["error"]["message"].replace("no-such-metric", "<slug>")
    for who, on in ((manager, True), (manager, False), (member, True)):
        refused = _watch(client, who, slug, on=on)
        assert refused.status_code == 404, (who.email, on, refused.text)
        assert refused.json()["error"]["code"] == code("METRICS", 94)
        assert refused.json()["error"]["message"].replace(slug, "<slug>") == nowhere
        assert label not in refused.text
    listed = client.get("/api/insights/watching", headers=member.headers)
    assert listed.status_code == 200, listed.text
    assert slug not in listed.text and label not in listed.text

    off = _watch(client, member, slug, on=False)
    assert off.status_code == 200, off.text
    assert off.json() == {"slug": slug, "watching": False}
    again = _watch(client, member, slug, on=False)
    assert again.status_code == 404, "해제한 뒤로는 없는 지표와 같다"
    assert _watch(client, admin, slug).status_code == 200, (
        "시스템 관리자에게는 규칙이 안 걸린다"
    )
    assert [one["slug"] for one in _watching(client, admin)] == [slug]


def test_가려진_지표의_경보는_돌지도_알리지도_않고_발생_목록에서도_빠진다(
    client: TestClient, admin: Signed, member: Signed, db: Session
) -> None:
    """직원이 「인입」 지표에 경보를 만든 뒤, 관리자가 그 원천 타입(기록)에 직원의 부서를 뺀
    타입 규칙을 만들었다. 직원에게 지표 화면은 404 인데, 계산마다 경보가 직원의 눈으로 분석을
    돌려 결론 제목(값 · 기준 값)을 알림으로 보냈고 발생 목록(MCP `metric_alerts`)에도 그 지표의
    발생이 그대로 나왔다 — 경보를 끄거나 지우는 길은 지표를 먼저 열어 404 였다(2026-12-19
    점검). 가려진 동안은 돌리지도 알리지도 않고 「가려짐」 만 적으며, 다시 보이면 다음 계산부터
    그대로 돈다(가려진 동안 선 결론은 그때 처음 본 것이다)."""
    w, cases, plant = _sprt_world(client, admin)
    slug = cases["slug"]
    plant(2)
    made = _create(
        client,
        member,
        slug,
        "sprt",
        {"target": w["s_base"], "reference": w["a_base"]},
        name="S 초기 고장",
    )
    alert_id = uuid.UUID(made["id"])
    plant(4)  # 「나쁨」 이 선다
    assert _after(slug) == {"alerts": 1, "new": 1}
    assert len(notifications_of(client, member, "metric.alert")) == 1
    events = client.get("/api/metrics/alerts/events", headers=member.headers).json()
    assert [one["alert_id"] for one in events] == [made["id"]], "규칙 전에는 보인다"

    far = _elsewhere(client, admin)
    _made(client, admin, type_slug=w["case"], kind="type", workspaces=[far])
    assert client.get(f"/api/metrics/{slug}", headers=member.headers).status_code == 404
    for params in ({}, {"baseline": "true"}):
        got = client.get("/api/metrics/alerts/events", params=params, headers=member.headers)
        assert got.status_code == 200, got.text
        assert got.json() == [], ("가려진 지표의 발생은 없다", params)
    by_slug = client.get(
        "/api/metrics/alerts/events", params={"metric": slug}, headers=member.headers
    )
    assert by_slug.status_code == 404, by_slug.text

    # 결론을 다시 「처음 보는 것」 으로 — 가려진 동안에는 돌리지도 적지도 알리지도 않는다.
    db.execute(delete(MetricAlertEvent).where(MetricAlertEvent.alert_id == alert_id))
    db.commit()
    assert _after(slug) == {"alerts": 1, "new": 0}
    assert len(notifications_of(client, member, "metric.alert")) == 1, "가려진 동안은 안 온다"
    assert notifications_of(client, member, "metric.alert.failed") == []
    db.expire_all()
    alert = db.get(MetricAlert, alert_id)
    assert alert is not None
    assert alert.last_status == alerts.HIDDEN_STATUS and alert.last_error is None
    count = select(func.count()).select_from(MetricAlertEvent)
    assert db.scalar(count.where(MetricAlertEvent.alert_id == alert_id)) == 0

    # 규칙이 없어지면 다음 계산부터 그대로 돈다.
    db.execute(delete(ViewRestriction))
    db.commit()
    assert _after(slug) == {"alerts": 1, "new": 1}
    (latest, _) = notifications_of(client, member, "metric.alert")
    assert latest["title"] == "S 초기 고장: 새 결과 1건"
    (listed,) = client.get(f"/api/metrics/{slug}/alerts", headers=member.headers).json()
    assert listed["last_status"] == "ok" and listed["events"] == 1


def test_남긴_결과는_남긴_사람이_보던_것을_다_보는_사람만_연다(
    client: TestClient, admin: Signed, manager: Signed, member: Signed, db: Session
) -> None:
    """해석법 타입을 타입 규칙으로 먼 부서만 보게 한 기본 설치(`VIEW_SCOPE=all`). 남긴 결과는
    남긴 사람의 눈으로 이름 · 조합을 풀어 둔 답이라(커버리지의 빈 칸 · 기준 값의 이름), 제한이
    없는 시스템 관리자가 남긴 커버리지를 제한이 걸린 사람이 열면 지금 실행해서는 안 나올 해석법
    객체의 이름을 본다 — 부서 범위만 보던 문은 기본 설치에서 누구에게나 열렸다(2026-12-19
    점검). 지표 · 저장한 분석은 해석법을 지나지 않으므로 그대로 보인다.

    남긴 사람에게 가려졌던 것만 나에게 가려지면 연다 — 같은 부서 · 같은 규칙인 동료끼리, 그리고
    규칙이 덜 걸리고 남긴 사람의 부서를 다 가진 사람(두 부서에 속한 사람)은 한 부서 동료가 남긴
    것을 연다. 거꾸로는 못 연다 — 두 부서 사람은 다른 부서가 가진 해석법(소유 부서 예외)과 칸을
    봤다."""
    far = _elsewhere(client, admin)
    second = _elsewhere(client, admin)
    team = db.scalar(select(Workspace).where(Workspace.slug == manager.workspace))
    elsewhere = db.scalar(select(Workspace).where(Workspace.slug == second))
    assert team is not None and elsewhere is not None
    both_user = _make_user(db, team, label="both", is_system_admin=False, role="member")
    db.add(WorkspaceMember(workspace_id=elsewhere.id, user_id=both_user.id, role="member"))
    db.commit()
    both = Signed(
        email=both_user.email, token=_login(client, both_user.email), workspace=team.slug
    )
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    shared = _save(
        client,
        manager,
        slug,
        "control",
        {"window": "6"},
        name="팀 관리도",
        workspace_slug=manager.workspace,
    )
    assert shared.status_code == 201, shared.text
    saved_id = shared.json()["id"]
    base = f"{_path(slug)}/{saved_id}/results"

    def keep(who: Signed, note: str) -> str:
        got = client.post(base, json={"note": note}, headers=who.headers)
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    def listed(who: Signed) -> tuple[set[str], int]:
        found = _results(client, who, slug, saved_id)
        return {one["id"] for one in found["items"]}, int(found["hidden"])

    by_admin = keep(admin, "관리자가 남김")
    before = keep(member, "규칙 전")
    # 규칙이 없으면(기본 설치) 누구나 연다 — 그대로다.
    assert client.get(f"{base}/{by_admin}", headers=member.headers).status_code == 200

    method = _make_type(client, admin, label="해석법")
    _prop(client, admin, method, "cost", "해석 비용", data_type="number")
    _made(client, admin, type_slug=method, kind="type", workspaces=[far])
    _made(client, admin, type_slug=method, kind="field", key="cost", workspaces=[second])
    assert client.get(f"/api/metrics/{slug}", headers=member.headers).status_code == 200
    after = keep(member, "규칙 뒤")
    wide = keep(both, "두 부서 사람이 남김")

    everything = {by_admin, before, after, wide}
    assert listed(member) == ({after}, 3)
    for kept_id in (by_admin, before, wide):
        refused = client.get(f"{base}/{kept_id}", headers=member.headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["code"] == code("METRICS", 107)
        assert "열람 제한" in refused.json()["error"]["message"]
    assert client.get(f"{base}/{after}", headers=member.headers).status_code == 200
    assert listed(manager) == ({after}, 3), "같은 부서 · 같은 규칙이면 같은 눈이다"
    assert listed(both) == ({after, wide}, 2), "규칙이 덜 걸리고 부서를 다 가지면 연다"
    assert listed(admin) == (everything, 0), "모두 보는 사람은 모두 연다"

    # 이 칸이 생기기 전에 남긴 것(NULL)은 누구의 눈인지 모른다 — 제한이 걸린 사람은 못 열고,
    # 제한이 하나도 없는 사람은 연다.
    db.execute(
        update(MetricAnalysisResult)
        .where(MetricAnalysisResult.id == uuid.UUID(after))
        .values(view_limits=None)
    )
    db.commit()
    assert client.get(f"{base}/{after}", headers=member.headers).status_code == 403
    assert listed(both) == ({wide}, 3)
    db.execute(delete(ViewRestriction))
    db.commit()
    assert listed(member) == (everything, 0)


def test_남긴_사람만큼_보나는_나에게_가려진_것이_남긴_사람에게도_가려졌었나다() -> None:
    """값 규칙은 남긴 사람에게 그 타입의 타입 규칙이 걸렸어도 덮인다(그 타입 전부를 못 봤다).
    값이 다른 값 규칙 · 남긴 사람이 보던 칸 · 남긴 사람의 다른 소속 부서(소유 부서 예외)는
    덮이지 않는다. 누구의 눈인지 모르는 것(NULL)은 규칙이 하나도 없는 사람만 연다."""
    from app.modules.metrics import kept

    part, plant, team, other = (uuid.uuid4() for _ in range(4))
    row = viewlimits.RowLimit(part, "level", ("대외비",))
    mine = frozenset({team})
    keeper = kept._limits_of(
        viewlimits.ViewLimits(
            hidden_types=frozenset({plant}),
            rows=(row,),
            masked={part: frozenset({"cost", "memo"})},
            mine=mine,
        )
    )
    assert kept._sees_as_much(viewlimits.NONE, keeper) and kept._sees_as_much(
        viewlimits.NONE, None
    )
    same = viewlimits.ViewLimits(
        hidden_types=frozenset({plant}),
        rows=(row,),
        masked={part: frozenset({"cost"})},
        mine=frozenset({team, other}),
    )
    assert kept._sees_as_much(same, keeper), "칸이 덜 가려지고 부서가 더 있으면 더 본다"
    assert not kept._sees_as_much(same, None), "누구의 눈인지 모른다"
    covered = viewlimits.ViewLimits(rows=(viewlimits.RowLimit(plant, "x", ("1",)),), mine=mine)
    assert kept._sees_as_much(covered, keeper), "타입 규칙이 그 타입의 값 규칙을 덮는다"
    for narrower in (
        viewlimits.ViewLimits(
            rows=(viewlimits.RowLimit(part, "level", ("공개",)),), mine=mine
        ),
        viewlimits.ViewLimits(hidden_types=frozenset({part}), mine=mine),
        viewlimits.ViewLimits(masked={plant: frozenset({"cost"})}),
        viewlimits.ViewLimits(hidden_types=frozenset({plant}), mine=frozenset({other})),
    ):
        assert not kept._sees_as_much(narrower, keeper), narrower


def test_트리를_타는_정의는_트리_관계가_잇는_타입도_지난다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """부품의 구성(트리)은 모델까지 올라간다 — 계층 축(`properties.part@0`, 「교체 부품의
    뿌리」)이나 조건의 「하위 전체」 는 그 트리의 위 · 아래 단계 객체를 지난다. 모델에 타입
    규칙이 걸린 사람에게 그 지표는 없다(트리를 안 타는 지표는 그대로). 트리 관계의 끝을 안
    정했으면 어느 타입이든 닿는다. 트리 관계를 안 보던 때는 뿌리(모델)별 수가 모델을 못 보는
    사람에게 나갔다(이름만 「(볼 수 없는 객체)」, 2026-12-19 검토)."""
    model = _make_type(client, admin, label="모델")
    part = _make_type(client, admin, label="부품")
    record = _make_type(client, admin, label="기록", usage="log")
    _prop(
        client, admin, record, "part", "교체 부품", data_type="object_ref", ref_type_slug=part
    )
    bom = _make_relation(
        client,
        admin,
        "bom",
        label="구성",
        transitive=True,
        acyclic=True,
        src_type_slugs=[part],
        dst_type_slugs=[model, part],
    )

    def tree(relation: str) -> None:
        got = client.patch(
            f"/api/ontology/types/{part}",
            json={"list_view": {"tree": {"relation": relation, "parent": "dst"}}},
            headers=admin.headers,
        )
        assert got.status_code == 200, got.text

    tree(bom)
    hinge = _make_object(client, admin, part, label="힌지")
    ids: dict[str, uuid.UUID] = {}
    for slug in (model, part, record):
        found = db.scalar(select(ObjectType.id).where(ObjectType.slug == slug))
        assert found is not None
        ids[slug] = found

    def metric(label: str, **spec: Any) -> MetricDef:
        return MetricDef(
            slug=f"m_{uuid.uuid4().hex[:12]}",
            label=label,
            source_type_id=ids[record],
            spec={"measure": "count", "time": MONTH, **spec},
        )

    climbs = {
        "계층 축": metric(
            "뿌리별", dimensions=[{"name": "root", "address": "properties.part@0"}]
        ),
        "하위 전체": metric(
            "힌지 아래", filters=[{"field": "part", "op": "under", "value": hinge["id"]}]
        ),
    }
    plain = metric("부품별", dimensions=[{"name": "part", "address": "properties.part"}])
    db.add_all([*climbs.values(), plain])
    db.commit()
    no_model = viewlimits.ViewLimits(hidden_types=frozenset({ids[model]}))
    reacher = access.Reacher(db)
    for why, one in climbs.items():
        reach = reacher.of(one)
        assert ids[model] in reach.types and not reach.anything, why
        assert access.blocked(no_model, one), why
    assert ids[model] not in reacher.of(plain).types, "트리를 안 타면 트리 관계는 안 본다"
    assert not access.blocked(no_model, plain)

    loose = _make_relation(client, admin, "loose_tree", label="느슨한 구성", acyclic=True)
    tree(loose)
    db.commit()  # 새 트랜잭션 — 바뀐 정의를 읽는다
    assert access.Reacher(db).of(climbs["계층 축"]).anything, "끝을 안 정한 트리 관계"


def test_칸_규칙만_걸리고_정의가_그_칸을_안_쓰면_걸음을_짚지_않고_풀이는_세션에서_함께_쓴다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """규칙이 하나라도 걸린 사람은 지표마다 걸음 풀이를 새로 지었다 — 칸 규칙 하나만 걸린
    사람도 지표 11개에 질의 160번을 더 했다(2026-12-19 검토 실측). 칸 규칙만 걸리고 정의가
    그 칸 이름을 안 쓰면 어느 타입을 지나든 가린 칸을 못 쓰므로 짚지 않는다. 짚을 때는 세션의
    풀이 하나를 트랜잭션이 끝날 때까지 함께 쓴다(장표의 지표 영역마다 · 알림 받는 사람마다 ·
    목록 뒤의 값)."""
    from sqlalchemy import event

    w = _records(client, admin)
    record_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["record"]))
    supplier_type = db.scalar(select(ObjectType).where(ObjectType.slug == w["supplier"]))
    assert record_type is not None and supplier_type is not None
    metric = MetricDef(
        slug=f"m_{uuid.uuid4().hex[:12]}",
        label="공급사 등급별",
        source_type_id=record_type.id,
        spec={
            "measure": "count",
            "time": MONTH,
            "dimensions": [{"name": "grade", "address": "ref.part.ref.supplier.cost_grade"}],
        },
    )
    db.add(metric)
    db.commit()
    assert metric.slug  # 커밋으로 비운 칸을 지금 읽는다 — 아래 질의 수에 안 섞이게
    statements: list[str] = []

    def heard(_c: Any, _cur: Any, statement: str, _p: Any, _ctx: Any, _many: bool) -> None:
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", heard)
    try:
        other = viewlimits.ViewLimits(masked={supplier_type.id: frozenset({"memo"})})
        assert not access.blocked(other, metric)
        assert statements == [], "정의가 안 쓰는 칸의 규칙뿐이면 걸음을 짚지 않는다"

        # 정의가 쓰는 칸 이름이지만 정의가 안 지나는 타입의 규칙 — 짚어 보고 그대로 둔다.
        elsewhere = viewlimits.ViewLimits(masked={uuid.uuid4(): frozenset({"cost_grade"})})
        first = access.reacher_of(db)
        assert access.reacher_of(db) is first, "트랜잭션 안에서는 한 벌"
        assert not access.blocked(elsewhere, metric)
        walked = len(statements)
        assert walked > 0
        assert access.blocked(
            viewlimits.ViewLimits(masked={supplier_type.id: frozenset({"cost_grade"})}), metric
        )
        assert len(statements) == walked, "같은 세션의 풀이를 다시 쓴다(다시 짚지 않는다)"
    finally:
        event.remove(engine, "before_cursor_execute", heard)
    db.rollback()
    assert access.reacher_of(db) is not first, (
        "트랜잭션이 끝나면 버린다(온톨로지가 바뀌었을 수 있다)"
    )


def test_열_수_없는_남긴_결과도_남긴_사람과_분석을_수정할_수_있는_사람은_삭제한다(
    client: TestClient,
    admin: Signed,
    manager: Signed,
    member: Signed,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """열람 제한이 걸린 사람은 덜 제한된 사람(시스템 관리자)이 남긴 결과와 규칙 전에 남긴
    결과를 열지 못한다. 열어야만 지울 수 있던 때는 그런 결과로 상한이 차면 「안 쓰는 것을
    삭제한 뒤 남기세요」 라면서 지울 길이 없었고, 새 규칙이 걸린 뒤에는 남긴 사람도 제 결과를
    못 지웠다(2026-12-19 검토). 삭제는 본문을 보이지 않으므로 남긴 사람과 그 저장한 분석을
    수정할 수 있는 사람(부서 관리자 — 저장한 분석을 통째로 삭제할 수 있다)은 열 수 없는 것도
    삭제한다. 목록은 그런 것을 본문 · 인자 없이 따로 싣고, 메모는 내가 남긴 것만 싣는다."""
    from app.modules.metrics import kept as kept_module

    far = _elsewhere(client, admin)
    _, monthly = _planted(client, admin)
    slug = monthly["slug"]
    shared = _save(
        client,
        manager,
        slug,
        "control",
        {"window": "6"},
        name="팀 관리도",
        workspace_slug=manager.workspace,
    )
    assert shared.status_code == 201, shared.text
    saved_id = shared.json()["id"]
    base = f"{_path(slug)}/{saved_id}/results"

    def keep(who: Signed, note: str) -> str:
        got = client.post(base, json={"note": note}, headers=who.headers)
        assert got.status_code == 201, got.text
        return str(got.json()["id"])

    by_admin = keep(admin, "관리자가 남김")
    before = keep(member, "규칙 전")
    method = _make_type(client, admin, label="해석법")
    _made(client, admin, type_slug=method, kind="type", workspaces=[far])

    as_member = _results(client, member, slug, saved_id)
    assert as_member["items"] == [] and as_member["hidden"] == 2
    (mine,) = as_member["hidden_deletable"]
    assert (mine["id"], mine["note"], mine["mine"]) == (before, "규칙 전", True)
    assert set(mine) == {"id", "created_by_label", "mine", "note", "created_at"}, (
        "본문 · 인자 없이"
    )
    as_manager = _results(client, manager, slug, saved_id)
    assert as_manager["items"] == [] and as_manager["hidden"] == 2
    assert {one["id"]: one["note"] for one in as_manager["hidden_deletable"]} == {
        before: "",
        by_admin: "",
    }, "남의 메모는 싣지 않는다"
    assert _results(client, admin, slug, saved_id)["hidden_deletable"] == []

    monkeypatch.setattr(kept_module, "KEPT_RESULTS_PER_ANALYSIS", 2)
    full = client.post(base, json={}, headers=member.headers)
    assert full.status_code == 409, full.text
    assert full.json()["error"]["code"] == code("METRICS", 105)
    assert "그중 2개는" in full.text and "삭제할 수 있습니다" in full.text
    monkeypatch.setattr(kept_module, "KEPT_RESULTS_PER_ANALYSIS", 100)

    refused = client.delete(f"{base}/{by_admin}", headers=member.headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == code("METRICS", 108)
    assert "관리자가 남김" not in refused.text
    opened = client.get(f"{base}/{before}", headers=member.headers)
    assert opened.status_code == 403, "삭제할 수 있어도 열지는 못한다"
    assert client.delete(f"{base}/{before}", headers=member.headers).status_code == 204
    assert client.delete(f"{base}/{by_admin}", headers=manager.headers).status_code == 204
    assert _results(client, member, slug, saved_id) == {
        "items": [],
        "hidden": 0,
        "hidden_deletable": [],
        "limit": 100,
    }
