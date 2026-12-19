"""통계 — **목록과 같은 거르기 위에서 센다.**

따로 세면 「목록에는 12건인데 묶어 보면 15건」 이 되고, 그때 어느 쪽이 맞는지 아무도
모른다. 그래서 이 시험은 언제나 **목록의 total 과 묶음의 합**을 나란히 본다.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.objects import summary as summary_service
from app.shared import audit, readguard
from tests.api.conftest import Signed
from tests.api.test_ontology import _make_object, _make_property, _make_type

GRADES = ["A", "A", "B", "C", None]


def _parts(client: TestClient, admin: Signed) -> str:
    """등급(고를 값)·무게(숫자)를 가진 타입 하나와 객체 다섯."""
    part = _make_type(client, admin, label="부품")
    _make_property(
        client,
        admin,
        part,
        key="grade",
        label="등급",
        data_type="enum",
        enum_options=["A", "B", "C"],
    )
    _make_property(client, admin, part, key="weight", label="무게", data_type="number")
    for index, grade in enumerate(GRADES, start=1):
        properties: dict[str, Any] = {"weight": index * 10}
        if grade:
            properties["grade"] = grade
        _make_object(client, admin, part, label=f"부품{index}", properties=properties)
    return part


def _summary(client: TestClient, who: Signed, part: str, **params: Any) -> dict[str, Any]:
    got = client.get(f"/api/objects/{part}/summary", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_속성으로_묶으면_빈_값도_한_칸이_된다(client: TestClient, admin: Signed) -> None:
    part = _parts(client, admin)
    found = _summary(client, admin, part, group_by="properties.grade")

    assert found["group_label"] == "등급"
    assert found["metric_label"] == "건수"
    assert found["total"] == 5
    buckets = {one["label"]: one["count"] for one in found["buckets"]}
    assert buckets == {"A": 2, "B": 1, "C": 1, "(비어 있음)": 1}
    # **막대의 합이 전체와 맞는다.** 빈 값을 숨기면 그 차이가 화면 어디에도 안 적힌다.
    assert sum(one["count"] for one in found["buckets"]) == found["total"]
    assert found["other_groups"] == 0 and found["other_count"] == 0
    # 많은 순으로 — 눈이 맨 위부터 읽는다.
    assert [one["count"] for one in found["buckets"]] == sorted(
        (one["count"] for one in found["buckets"]), reverse=True
    )


def test_거르기를_목록과_같이_받는다(client: TestClient, admin: Signed) -> None:
    part = _parts(client, admin)
    listed = client.get(
        f"/api/objects/{part}", params={"p.grade": "A"}, headers=admin.headers
    ).json()
    found = _summary(client, admin, part, group_by="status", **{"p.grade": "A"})
    assert found["total"] == listed["total"] == 2
    assert [one["label"] for one in found["buckets"]] == ["사용"]


def test_합과_평균은_숫자_칸에서만(client: TestClient, admin: Signed) -> None:
    part = _parts(client, admin)
    found = _summary(
        client,
        admin,
        part,
        group_by="properties.grade",
        metric="sum",
        metric_field="properties.weight",
    )
    values = {one["label"]: one["value"] for one in found["buckets"]}
    assert values["A"] == 30  # 10 + 20
    assert values["(비어 있음)"] == 50
    assert found["metric_label"] == "합계"

    denied = client.get(
        f"/api/objects/{part}/summary",
        params={
            "group_by": "status",
            "metric": "avg",
            "metric_field": "properties.grade",
        },
        headers=admin.headers,
    )
    assert denied.status_code == 422
    assert "숫자 칸이 아니라" in denied.json()["error"]["message"]

    missing = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "status", "metric": "sum"},
        headers=admin.headers,
    )
    assert missing.status_code == 422


def test_숫자가_아닌_값이_섞여도_안_죽는다(client: TestClient, admin: Signed) -> None:
    """**행 하나가 질의를 통째로 죽인다** — JSONB 는 글자를 담아 옛 값에 문자가 있을
    수 있고, 그때 화면에는 「합계를 낼 수 없음」 이 아니라 500 이 뜬다."""
    part = _parts(client, admin)
    dirty = _make_object(client, admin, part, label="옛것")
    # 검증을 지나 값이 들어간 상태를 흉내 낸다 — 가져오기 이전의 데이터가 이렇다.
    from app.database import SessionLocal
    from app.modules.objects.models import ObjectInstance

    with SessionLocal() as db:
        row = db.get(ObjectInstance, dirty["id"])
        assert row is not None
        row.properties = {**(row.properties or {}), "weight": "약 3kg"}
        db.commit()

    found = _summary(
        client,
        admin,
        part,
        group_by="status",
        metric="sum",
        metric_field="properties.weight",
    )
    # 못 읽는 값은 셈에서 빠지고, 행 수는 그대로 센다.
    assert found["buckets"][0]["value"] == 150
    assert found["buckets"][0]["count"] == 6


def test_기준으로_쓸_수_없는_칸은_이유를_말한다(client: TestClient, admin: Signed) -> None:
    part = _make_type(client, admin, label="문서")
    _make_property(client, admin, part, key="body", label="본문", data_type="text_long")
    _make_property(
        client, admin, part, key="tags", label="꼬리표", data_type="text", multi=True
    )

    long_text = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "properties.body"},
        headers=admin.headers,
    )
    assert long_text.status_code == 422
    assert "그룹이 행 수만큼" in long_text.json()["error"]["message"]

    # **여러 값 칸은 기준이 된다** — 값마다 한 줄로 센다(아래 시험들).
    many = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "properties.tags"},
        headers=admin.headers,
    )
    assert many.status_code == 200, many.text

    # 긴 글은 고르개에도 안 뜬다 — 고를 수 없는 것을 보여 주고 나서 거절하지 않는다.
    options = _summary(client, admin, part, group_by="status")["group_options"]
    fields = {one["field"]: one for one in options}
    assert "properties.body" not in fields
    assert fields["properties.tags"]["multi"] is True
    assert {"status", "workspace", "created_year"} <= set(fields)


def test_투영_타입은_여기서_세지_않는다(client: TestClient, admin: Signed) -> None:
    """행이 없다 — 원 표에 물어야 하는 일이고, 그 표의 축을 이 틀은 모른다."""
    projected = _make_type(
        client, admin, label="부서(투영)", kind_class="system", system_source="workspace"
    )
    denied = client.get(f"/api/objects/{projected}/summary", headers=admin.headers)
    assert denied.status_code == 409
    assert "비추는 타입" in denied.json()["error"]["message"]


def _grid(client: TestClient, admin: Signed) -> str:
    """등급(A/B)과 지역(영남/수도권)을 가진 타입 — 기준과 세부 기준으로 나눌 것."""
    part = _make_type(client, admin, label="공급사")
    _make_property(
        client,
        admin,
        part,
        key="grade",
        label="등급",
        data_type="enum",
        enum_options=["A", "B"],
    )
    _make_property(
        client,
        admin,
        part,
        key="area",
        label="지역",
        data_type="enum",
        enum_options=["영남", "수도권"],
    )
    _make_property(client, admin, part, key="score", label="점수", data_type="number")
    rows = [
        ("A", "영남", 10),
        ("A", "영남", 20),
        ("A", "수도권", 30),
        ("B", "수도권", 40),
    ]
    for index, (grade, area, score) in enumerate(rows, start=1):
        _make_object(
            client,
            admin,
            part,
            label=f"공급사{index}",
            properties={"grade": grade, "area": area, "score": score},
        )
    # 지역이 빈 것 하나 — 세부 기준 조각에도 「(비어 있음)」 이 있어야 한다.
    _make_object(client, admin, part, label="공급사5", properties={"grade": "B"})
    return part


def test_세부_기준으로_나누면_조각의_합이_칸과_맞는다(
    client: TestClient, admin: Signed
) -> None:
    """「부서별 몇 건」 다음 물음은 거의 언제나 「그 안에서 등급은」 이다."""
    part = _grid(client, admin)
    found = _summary(
        client, admin, part, group_by="properties.grade", split_by="properties.area"
    )
    assert found["split_label"] == "지역"
    # 계열의 **차례를 서버가 정한다** — 칸마다 나오는 대로 만들면 색이 밀린다.
    assert found["splits"] == ["수도권", "영남", "(비어 있음)"]

    by_label = {one["label"]: one for one in found["buckets"]}
    assert by_label["A"]["count"] == 3
    parts = {one["label"]: one["count"] for one in by_label["A"]["parts"]}
    assert parts == {"영남": 2, "수도권": 1}
    for bucket in found["buckets"]:
        # 조각의 합은 그 칸과 맞는다 — 안 맞으면 그림이 거짓말을 한다.
        assert sum(one["count"] for one in bucket["parts"]) == bucket["count"]
    assert by_label["B"]["parts"][-1]["label"] == "(비어 있음)"


def test_세부_기준이_있어도_합과_평균을_낸다(client: TestClient, admin: Signed) -> None:
    part = _grid(client, admin)
    found = _summary(
        client,
        admin,
        part,
        group_by="properties.grade",
        split_by="properties.area",
        metric="sum",
        metric_field="properties.score",
    )
    a = next(one for one in found["buckets"] if one["label"] == "A")
    values = {one["label"]: one["value"] for one in a["parts"]}
    assert values == {"영남": 30, "수도권": 30}


def test_세부_기준으로_못_쓰는_칸은_저장이_아니라_여기서도_막는다(
    client: TestClient, admin: Signed
) -> None:
    part = _grid(client, admin)
    denied = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "properties.grade", "split_by": "properties.note"},
        headers=admin.headers,
    )
    assert denied.status_code == 422


def test_이름으로_묶으면_개별_순위가_된다(client: TestClient, admin: Signed) -> None:
    """**개별 순위가 가장 자주 보는 그림이다.** 「그룹이 행 수만큼」 이라고 막아 두면
    「점수 높은 공급사 열 곳」 을 그릴 방법이 아예 없다 — 상한과 차례가 그것을 순위로
    만든다."""
    part = _grid(client, admin)
    found = _summary(
        client,
        admin,
        part,
        group_by="label",
        metric="sum",
        metric_field="properties.score",
    )
    assert found["group_label"] == "이름"
    assert [one["label"] for one in found["buckets"][:2]] == ["공급사4", "공급사3"]
    assert found["buckets"][0]["value"] == 40

    # 작은 값부터 — 「가장 낮은 것」 을 찾는 물음이 따로 있다.
    lowest = _summary(
        client,
        admin,
        part,
        group_by="label",
        metric="sum",
        metric_field="properties.score",
        order="asc",
    )
    assert lowest["order"] == "asc"
    assert lowest["buckets"][0]["label"] == "공급사1"


def test_식별자를_안_쓰는_타입에는_그_기준이_안_뜬다(
    client: TestClient, admin: Signed
) -> None:
    """고를 수 있다고 보여 주고 나서 빈 그림을 주지 않는다."""
    none_key = _make_type(client, admin, label="메모", key_policy="none")
    fields = {
        one["field"]
        for one in _summary(client, admin, none_key, group_by="label")["group_options"]
    }
    assert "label" in fields and "key" not in fields

    with_key = _make_type(client, admin, label="부품", key_policy="required")
    fields = {
        one["field"]
        for one in _summary(client, admin, with_key, group_by="label")["group_options"]
    }
    assert "key" in fields


def test_모르는_차례는_막는다(client: TestClient, admin: Signed) -> None:
    part = _grid(client, admin)
    denied = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "label", "order": "제일 큰 것"},
        headers=admin.headers,
    )
    assert denied.status_code == 422


def _points(client: TestClient, who: Signed, part: str, **params: Any) -> dict[str, Any]:
    got = client.get(f"/api/objects/{part}/points", params=params, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_원값을_그대로_준다_분포는_집계로_안_보인다(client: TestClient, admin: Signed) -> None:
    """평균이 같은 두 공정이 전혀 다른 모양일 수 있고, 그 차이가 대개 문제의 자리다."""
    part = _grid(client, admin)
    found = _points(client, admin, part, x="properties.score", group_by="properties.grade")
    assert found["x_label"] == "점수" and found["group_label"] == "등급"
    assert sorted(one["x"] for one in found["rows"]) == [10, 20, 30, 40]
    groups = {one["group"] for one in found["rows"]}
    assert groups == {"A", "B"}
    assert found["truncated"] is False


def test_값이_없는_행은_점이_안_된다(client: TestClient, admin: Signed) -> None:
    """0 으로 채우면 없는 점이 원점에 모여 그림이 거짓말을 한다."""
    part = _grid(client, admin)
    # 공급사5 는 점수가 없다.
    labels = {
        one["label"] for one in _points(client, admin, part, x="properties.score")["rows"]
    }
    assert "공급사5" not in labels


def test_산점도는_두_칸을_받는다(client: TestClient, admin: Signed) -> None:
    part = _make_type(client, admin, label="시험")
    for key, label in [("load", "하중"), ("stress", "응력")]:
        _make_property(client, admin, part, key=key, label=label, data_type="number")
    _make_object(client, admin, part, label="시험1", properties={"load": 10, "stress": 100})
    found = _points(client, admin, part, x="properties.load", y="properties.stress")
    assert found["y_label"] == "응력"
    assert found["rows"][0]["x"] == 10 and found["rows"][0]["y"] == 100


def test_숫자가_아닌_칸으로는_못_그린다(client: TestClient, admin: Signed) -> None:
    """고를 수 있다고 보여 주고 나서 빈 그림을 주지 않는다."""
    part = _grid(client, admin)
    denied = client.get(
        f"/api/objects/{part}/points",
        params={"x": "properties.grade"},
        headers=admin.headers,
    )
    assert denied.status_code == 422
    assert "숫자 칸이 아니라" in denied.json()["error"]["message"]


# --- 파일로 내보내기 -----------------------------------------------------------------


def test_통계_표를_엑셀로_내보낸다_화면과_같은_숫자로(
    client: TestClient, admin: Signed
) -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    part = _parts(client, admin)
    got = client.get(
        f"/api/objects/{part}/summary/export",
        params={"group_by": "properties.grade", "format": "xlsx"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    assert "spreadsheetml" in got.headers["content-type"]
    sheet = load_workbook(BytesIO(got.content)).active
    table = [[cell.value for cell in row] for row in sheet.iter_rows()]
    assert table[0] == ["등급", "건수"]
    assert {row[0]: row[1] for row in table[1:]} == {
        "A": 2,
        "B": 1,
        "C": 1,
        "(비어 있음)": 1,
        "전체": 5,
    }


def test_세부_기준이_있으면_그_값이_열이_되고_CSV_는_BOM_이_붙는다(
    client: TestClient, admin: Signed
) -> None:
    import csv
    import io

    part = _parts(client, admin)
    got = client.get(
        f"/api/objects/{part}/summary/export",
        params={"group_by": "status", "split_by": "properties.grade", "format": "csv"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    # 엑셀이 한글을 안 깨뜨리게.
    assert got.content.startswith("﻿".encode())
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    assert rows[0][0] == "상태" and rows[0][-1] == "합계"
    assert set(rows[0][1:-1]) == {"A", "B", "C", "(비어 있음)"}
    assert rows[-1][0] == "전체" and rows[-1][-1] == "5"


def test_수식으로_읽히는_이름은_글자로_막는다(client: TestClient, admin: Signed) -> None:
    """이름은 사람이 적는다 — `=HYPERLINK(...)` 가 셀에서 실행되면 안 된다."""
    import csv
    import io

    part = _parts(client, admin)
    _make_object(client, admin, part, label='=HYPERLINK("http://x")', properties={"weight": 1})
    got = client.get(
        f"/api/objects/{part}/summary/export",
        params={"group_by": "label", "format": "csv"},
        headers=admin.headers,
    )
    labels = [row[0] for row in csv.reader(io.StringIO(got.content.decode("utf-8-sig")))]
    assert '\'=HYPERLINK("http://x")' in labels
    assert '=HYPERLINK("http://x")' not in labels


def test_원값도_파일로_나간다(client: TestClient, admin: Signed) -> None:
    import csv
    import io

    part = _parts(client, admin)
    got = client.get(
        f"/api/objects/{part}/points/export",
        params={"x": "properties.weight", "group_by": "properties.grade", "format": "csv"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    assert rows[0] == ["이름", "무게", "등급"]
    assert len(rows) == 1 + 5


# --- 여러 값 칸을 기준으로 ---------------------------------------------------------

#: 해석 분야(여러 값)와 출시 연도를 가진 툴 넷. 하나는 분야가 비어 있다.
TOOLS = [
    ("툴1", ["구조", "유체"], 2000),
    ("툴2", ["구조"], 2010),
    ("툴3", [], 2020),
    ("툴4", ["유체", "열"], 2016),
]


def _tools(client: TestClient, admin: Signed) -> str:
    tool = _make_type(client, admin, label="툴")
    _make_property(
        client,
        admin,
        tool,
        key="field",
        label="해석 분야",
        data_type="enum",
        enum_options=["구조", "유체", "열"],
        multi=True,
    )
    _make_property(client, admin, tool, key="year", label="출시", data_type="number")
    for label, fields, year in TOOLS:
        properties: dict[str, Any] = {"year": year}
        if fields:
            properties["field"] = fields
        _make_object(client, admin, tool, label=label, properties=properties)
    return tool


def test_여러_값_칸은_값마다_세고_합이_전체보다_클_수_있다고_알린다(
    client: TestClient, admin: Signed
) -> None:
    """「해석 분야별 툴 수」 — 막아 두면 사람이 실제로 묻는 그림이 아예 안 나온다."""
    tool = _tools(client, admin)
    found = _summary(client, admin, tool, group_by="properties.field")

    buckets = {one["label"]: one["count"] for one in found["buckets"]}
    assert buckets == {"구조": 2, "유체": 2, "열": 1, "(비어 있음)": 1}
    # **전체는 객체 수다.** 막대의 합(6)이 전체(4)보다 크고, 그 사실을 알린다.
    assert found["total"] == 4
    assert found["overlap"] is True
    assert found["other_count"] == 0 and found["other_groups"] == 0

    # 막대의 수와 그 값으로 거른 목록의 수가 같다 — 막대를 누르면 그대로 걸러진다.
    listed = client.get(
        f"/api/objects/{tool}", params={"f.field.eq": "구조"}, headers=admin.headers
    ).json()
    assert listed["total"] == buckets["구조"]

    # 여러 값이 아닌 기준이면 알리지 않는다.
    assert _summary(client, admin, tool, group_by="status")["overlap"] is False


def test_여러_값_칸으로_평균을_내고_세부_기준으로도_쓴다(
    client: TestClient, admin: Signed
) -> None:
    tool = _tools(client, admin)
    averaged = _summary(
        client,
        admin,
        tool,
        group_by="properties.field",
        metric="avg",
        metric_field="properties.year",
    )
    values = {one["label"]: one["value"] for one in averaged["buckets"]}
    assert values["구조"] == 2005 and values["열"] == 2016

    split = _summary(client, admin, tool, group_by="status", split_by="properties.field")
    assert split["overlap"] is True
    active = split["buckets"][0]
    parts = {one["label"]: one["count"] for one in active["parts"]}
    # **빈 값도 조각이다** — 분야가 없는 툴3 이 「(비어 있음)」 조각으로 선다.
    assert parts == {"구조": 2, "유체": 2, "열": 1, "(비어 있음)": 1}


def test_여러_값_기준으로_나누면_비어_있음_칸에도_조각이_선다(
    client: TestClient, admin: Signed
) -> None:
    """IN 에는 NULL 이 안 걸린다 — 따로 안 적으면 「(비어 있음)」 칸만 조각이 빈다."""
    tool = _tools(client, admin)
    found = _summary(client, admin, tool, group_by="properties.field", split_by="status")
    empty = next(one for one in found["buckets"] if one["key"] is None)
    assert [part["count"] for part in empty["parts"]] == [1]


def test_여러_값_기준의_파일은_전체가_객체_수라고_적는다(
    client: TestClient, admin: Signed
) -> None:
    import csv
    import io

    tool = _tools(client, admin)
    got = client.get(
        f"/api/objects/{tool}/summary/export",
        params={"group_by": "properties.field", "format": "csv"},
        headers=admin.headers,
    )
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    assert rows[-1] == ["전체 (객체 수)", "4"]


def test_여러_값_기준으로_상자를_가르면_값마다_점이_든다(
    client: TestClient, admin: Signed
) -> None:
    tool = _tools(client, admin)
    got = client.get(
        f"/api/objects/{tool}/points",
        params={"x": "properties.year", "group_by": "properties.field"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    groups = sorted(one["group"] for one in got.json()["rows"])
    assert groups == ["(비어 있음)", "구조", "구조", "열", "유체", "유체"]


# --- 날짜는 기간 단위로 -------------------------------------------------------------
#
# 저장된 날짜는 날짜 하나하나다. 「월별 몇 건」 은 그것을 월로 **묶어야** 나오고, 막대를 누르면
# 그 달의 **범위**로 걸러져야 그 수가 나온다(시작일 하나를 `eq` 로 걸면 0건). 정규형이 아닌
# 값(옛 데이터)은 질의를 죽이지 않고 「(비어 있음)」 에 모인다.


def _dated(client: TestClient, admin: Signed, db: Any) -> str:
    from sqlalchemy import select, update

    from app.modules.objects.models import ObjectInstance
    from app.modules.ontology.models import ObjectType

    kind = _make_type(client, admin, label="사건")
    _make_property(client, admin, kind, key="made", label="만든 날", data_type="date")
    samples = [
        "2026-01-05",
        "2026-01-20",
        "2026-02-03",
        "20260310",
        "2026-02-11",
        "2026-02-12",
    ]
    for index, value in enumerate([*samples, None]):
        properties: dict[str, Any] = {"made": value} if value is not None else {}
        _make_object(client, admin, kind, label=f"사건{index}", properties=properties)
    # 옛 데이터의 정규형이 아닌 값 — 쓰기 검증은 막지만 저장소에는 있을 수 있다.
    type_id = db.scalar(select(ObjectType.id).where(ObjectType.slug == kind))
    for label, bad in (("사건4", "2026-02-30"), ("사건5", "abc")):
        db.execute(
            update(ObjectInstance)
            .where(ObjectInstance.type_id == type_id, ObjectInstance.label == label)
            .values(properties={"made": bad})
        )
    db.commit()
    return kind


def test_날짜는_기간_단위로_묶이고_막대는_범위로_걸린다(
    client: TestClient, admin: Signed, db: Any
) -> None:
    kind = _dated(client, admin, db)
    found = _summary(
        client, admin, kind, group_by="properties.made", grain="month", order="key"
    )
    assert found["grain"] == "month" and found["group_label"] == "만든 날 (월)"
    keys = [one["key"] for one in found["buckets"]]
    # 시간순이고, 「(비어 있음)」 은 맨 뒤 — 없는 값 하나와 정규형이 아닌 값 둘이 거기 모인다.
    assert keys == ["2026-01-01", "2026-02-01", "2026-03-01", None]
    assert [one["label"] for one in found["buckets"]] == [
        "2026-01",
        "2026-02",
        "2026-03",
        "(비어 있음)",
    ]
    assert [one["count"] for one in found["buckets"]] == [2, 1, 1, 3]
    assert found["buckets"][0]["range"] == {"gte": "2026-01-01", "lt": "2026-02-01"}
    assert found["buckets"][3]["range"] is None
    assert sum(one["count"] for one in found["buckets"]) == found["total"] == 7

    # 막대의 범위를 조건으로 걸면 **그 수**가 나온다 — 시작일을 `eq` 로 걸면 0건이다.
    listed = client.get(
        f"/api/objects/{kind}",
        params={"f.made.gte": "2026-01-01", "f.made.lt": "2026-02-01"},
        headers=admin.headers,
    ).json()
    assert listed["total"] == 2
    # 정규형이 아닌 유효한 날짜(`20260310`)도 **읽어서** 견준다 — 3월 막대 하나가 목록 하나다.
    march = client.get(
        f"/api/objects/{kind}",
        params={"f.made.gte": "2026-03-01", "f.made.lt": "2026-04-01"},
        headers=admin.headers,
    ).json()
    assert march["total"] == 1
    exact = client.get(
        f"/api/objects/{kind}", params={"f.made.eq": "2026-01-01"}, headers=admin.headers
    ).json()
    assert exact["total"] == 0


def test_기간_단위마다_키와_이름이_다르다(client: TestClient, admin: Signed, db: Any) -> None:
    kind = _dated(client, admin, db)
    by_year = _summary(client, admin, kind, group_by="properties.made", order="key")
    assert by_year["grain"] == "year"
    assert [one["key"] for one in by_year["buckets"]] == ["2026-01-01", None]
    assert by_year["buckets"][0]["label"] == "2026"
    assert by_year["buckets"][0]["range"] == {"gte": "2026-01-01", "lt": "2027-01-01"}

    quarter = _summary(client, admin, kind, group_by="properties.made", grain="quarter")
    assert quarter["buckets"][0] == {
        "key": "2026-01-01",
        "label": "2026-Q1",
        "count": 4,
        "value": None,
        "range": {"gte": "2026-01-01", "lt": "2026-04-01"},
        "parts": [],
        "other_part": None,
        "drill": None,
    }
    week = _summary(client, admin, kind, group_by="properties.made", grain="week", order="key")
    # 2026-01-05 는 월요일 — ISO 주의 시작이고 그해 둘째 주다(1월 1일이 목요일).
    assert week["buckets"][0]["key"] == "2026-01-05"
    assert week["buckets"][0]["label"] == "2026-W02"
    assert week["buckets"][0]["range"] == {"gte": "2026-01-05", "lt": "2026-01-12"}
    # 주 사이의 빈 주도 0 칸으로 선다(ADR 0113) — 꺾은선이 빈 주를 건너뛰어 잇지 않게.
    assert [one["label"] for one in week["buckets"]][:4] == [
        "2026-W02",
        "2026-W03",
        "2026-W04",
        "2026-W05",
    ]
    assert [one["count"] for one in week["buckets"]][:4] == [1, 0, 1, 0]
    day = _summary(client, admin, kind, group_by="properties.made", grain="day", order="key")
    # 날은 65일에 걸쳐 있다 — **최근 30일**(2/9 ~ 3/10)이 남고 앞의 세 날은 「그 밖에」 로.
    assert day["recent"] is True
    assert day["buckets"][0]["label"] == "2026-02-09"
    assert day["buckets"][29]["label"] == "2026-03-10"
    assert day["buckets"][30]["key"] is None
    assert (day["other_groups"], day["other_count"], day["next_offset"]) == (3, 3, 30)


def test_날짜를_월로_묶고_날짜_아닌_칸으로_나눈다(
    client: TestClient, admin: Signed, db: Any
) -> None:
    """화면의 기간 단위 고르개는 하나다(날짜 기준에 붙는다). 세부 기준은 그것이 날짜일 때만
    같은 단위를 받는다 — 날짜를 월로 묶고 상태로 나누면 「상태는 날짜 칸이 아니다」 로
    거절되던 것(v0.4.34 까지)."""
    kind = _dated(client, admin, db)
    found = _summary(
        client,
        admin,
        kind,
        group_by="properties.made",
        grain="month",
        split_by="status",
        order="key",
    )
    assert found["grain"] == "month"
    assert [one["label"] for one in found["buckets"]][:3] == ["2026-01", "2026-02", "2026-03"]
    assert sum(part["count"] for part in found["buckets"][0]["parts"]) == 2
    # 거꾸로 — 상태로 묶고 날짜(월)로 나누면 기간 단위는 세부 기준이 받는다.
    flipped = _summary(
        client, admin, kind, group_by="status", grain="month", split_by="properties.made"
    )
    assert "2026-01" in flipped["splits"] and "(월)" in flipped["split_label"]
    # 분포 그림의 묶음(화면의 세부 기준)도 같다 — 숫자 칸이 없어도 거절 사유가 단위가 아니다.
    points = client.get(
        f"/api/objects/{kind}/points",
        params={"x": "properties.made", "group_by": "status", "grain": "month"},
        headers=admin.headers,
    )
    assert "기간 단위" not in points.text


def test_기간_단위는_날짜_칸에만_모르는_단위는_거절(
    client: TestClient, admin: Signed, db: Any
) -> None:
    kind = _dated(client, admin, db)
    wrong = client.get(
        f"/api/objects/{kind}/summary",
        params={"group_by": "properties.made", "grain": "decade"},
        headers=admin.headers,
    )
    assert wrong.status_code == 422, wrong.text
    assert wrong.json()["error"]["code"].endswith("OBJECTS-0098")
    not_date = client.get(
        f"/api/objects/{kind}/summary",
        params={"group_by": "label", "grain": "month"},
        headers=admin.headers,
    )
    assert not_date.status_code == 422
    # 저장된 뷰도 같은 검사를 거친다 — 열었을 때 그림만 안 뜨는 뷰가 남지 않게.
    view = client.post(
        f"/api/objects/{kind}/views",
        json={
            "name": "월별",
            "query": {"q": "", "conditions": [], "status": None},
            "summary": {"group_by": "properties.made", "grain": "month", "order": "key"},
        },
        headers=admin.headers,
    )
    assert view.status_code == 201, view.text
    assert view.json()["summary"]["grain"] == "month"
    bad_view = client.post(
        f"/api/objects/{kind}/views",
        json={
            "name": "틀림",
            "query": {"q": "", "conditions": [], "status": None},
            "summary": {"group_by": "properties.made", "grain": "decade"},
        },
        headers=admin.headers,
    )
    assert bad_view.status_code == 422


def test_문턱을_넘은_막대만_쪽으로_넘겨_받는다(client: TestClient, admin: Signed) -> None:
    """「불합격 8건 이상인 모델 전부」 — 막대가 그림이 아니라 목록일 때. 30개에서 접으면 원본
    기록을 전부 받아 직접 센다(합성 견주기 2.8만 줄). 문턱에 못 미친 것은 「그 밖에」 가 아니라
    따로 센다 — 섞으면 「다음 쪽에 더 있다」 로 읽힌다."""
    part = _parts(client, admin)
    found = _summary(client, admin, part, group_by="properties.grade", min_value=2)
    assert [(one["label"], one["count"]) for one in found["buckets"]] == [("A", 2)]
    assert found["groups"] == 1 and found["offset"] == 0
    assert (found["below_groups"], found["below_count"]) == (3, 3)
    assert (found["other_groups"], found["other_count"]) == (0, 0)
    assert found["total"] == 5  # 거른 객체 수는 그대로 — 문턱은 막대만 거른다
    # 화면은 문턱을 주소로 못 받는다 — 빠졌다고 적는다.
    assert "min_value" in found["link_missing"]

    # 쪽 — 같은 값이면 키 순, 빈 값은 끝.
    first = _summary(client, admin, part, group_by="properties.grade", limit=2)
    second = _summary(client, admin, part, group_by="properties.grade", limit=2, offset=2)
    assert [one["label"] for one in first["buckets"]] == ["A", "B"]
    assert [one["label"] for one in second["buckets"]] == ["C", "(비어 있음)"]
    assert first["groups"] == second["groups"] == 4
    assert (second["offset"], second["other_groups"], second["other_count"]) == (2, 2, 3)
    assert "link_missing" not in first or "limit" not in first["link_missing"]

    # 쪽 끝을 넘어도 수는 맞다(줄 없이 다시 센다).
    past = _summary(client, admin, part, group_by="properties.grade", offset=9)
    assert (past["buckets"], past["groups"], past["below_groups"]) == ([], 4, 0)
    none = _summary(client, admin, part, group_by="properties.grade", min_value=99)
    assert (none["groups"], none["below_groups"], none["below_count"]) == (0, 4, 5)

    # 합계에도 같은 문턱 — 무게 합이 35 이상인 등급(A 30 · B 30 · C 40 · 빈 값 50).
    heavy = _summary(
        client,
        admin,
        part,
        group_by="properties.grade",
        metric="sum",
        metric_field="properties.weight",
        min_value=35,
        max_value=45,
    )
    assert [(one["label"], one["value"]) for one in heavy["buckets"]] == [("C", 40.0)]

    # 한 쪽은 500 까지.
    too_many = client.get(
        f"/api/objects/{part}/summary",
        params={"group_by": "properties.grade", "limit": 501},
        headers=admin.headers,
    )
    assert too_many.status_code == 422


# --- 날짜 축의 시간순은 최근부터(ADR 0113) ------------------------------------------
#
# 오래된 것부터 30기간을 남기면 36개월 자료의 「월별 추이」 가 2년 반 전에서 끝나고 최근
# 여섯 달이 「그 밖에」 로 접힌다 — 수는 맞는데 그림이 틀리다. 최근 30기간을 남기고 그 안의
# 빈 달은 0 칸.


def _monthly(client: TestClient, admin: Signed) -> str:
    """2024-01 ~ 2026-12 의 36개월 — 달마다 한 건, 2026-06 만 비었다. 마지막 달은 두 건."""
    kind = _make_type(client, admin, label="월별 사건")
    _make_property(client, admin, kind, key="made", label="만든 날", data_type="date")
    _make_property(client, admin, kind, key="cost", label="비용", data_type="number")
    for year in (2024, 2025, 2026):
        for month in range(1, 13):
            if (year, month) == (2026, 6):
                continue
            _make_object(
                client,
                admin,
                kind,
                label=f"사건{year}{month:02d}",
                properties={"made": f"{year}-{month:02d}-15", "cost": 10},
            )
    _make_object(
        client, admin, kind, label="사건202612b", properties={"made": "2026-12-01", "cost": 5}
    )
    return kind


def test_날짜_축_시간순은_최근_30기간을_남기고_빈_달은_0_칸이다(
    client: TestClient, admin: Signed
) -> None:
    kind = _monthly(client, admin)
    # 차례를 안 주면 날짜 축은 시간순이다 — 건수 순으로 선 날짜 막대는 「추이」 에 답하지
    # 않는다.
    found = _summary(client, admin, kind, group_by="properties.made", grain="month")
    assert (found["order"], found["recent"], found["chart_hint"]) == ("key", True, "line")
    keys = [one["key"] for one in found["buckets"]]
    assert len(keys) == 30
    assert keys[0] == "2024-07-01" and keys[-1] == "2026-12-01"
    assert keys == sorted(keys)
    june = next(one for one in found["buckets"] if one["key"] == "2026-06-01")
    assert (june["count"], june["value"], june["label"]) == (0, None, "2026-06")
    assert june["range"] == {"gte": "2026-06-01", "lt": "2026-07-01"}
    assert found["buckets"][-1]["count"] == 2
    # 앞의 여섯 달(2024-01 ~ 06)이 접혔다 — 수는 그대로 맞는다.
    assert (found["other_groups"], found["other_count"]) == (6, 6)
    shown = sum(one["count"] for one in found["buckets"])
    assert shown + found["other_count"] == found["total"]
    assert found["groups"] == 35 and found["next_offset"] == 30

    # 다음 쪽은 기간 수로 — 남은 여섯 달. 앞에 0 칸을 채우지 않는다.
    older = _summary(client, admin, kind, group_by="properties.made", grain="month", offset=30)
    assert [one["key"] for one in older["buckets"]] == [
        f"2024-{month:02d}-01" for month in range(1, 7)
    ]
    assert older["next_offset"] is None

    # 합계는 빈 달을 비운다(0 이 아니다 — 「비용 0」 과 「기록 없음」 은 다르다).
    cost = _summary(
        client,
        admin,
        kind,
        group_by="properties.made",
        grain="month",
        metric="sum",
        metric_field="properties.cost",
    )
    june_cost = next(one for one in cost["buckets"] if one["key"] == "2026-06-01")
    assert (june_cost["count"], june_cost["value"]) == (0, None)
    assert cost["buckets"][-1]["value"] == 15.0

    # 문턱이 있으면 빈 달은 못 채운다 — 문턱을 넘은 달만, 최근부터 막대 수로.
    busy = _summary(
        client, admin, kind, group_by="properties.made", grain="month", min_value=1
    )
    busy_keys = [one["key"] for one in busy["buckets"]]
    assert len(busy_keys) == 30 and "2026-06-01" not in busy_keys
    assert busy_keys == sorted(busy_keys) and busy_keys[-1] == "2026-12-01"
    assert busy["next_offset"] == 30

    # 값 순을 고르면 그대로 — 최근부터 자르는 것은 시간순만.
    by_count = _summary(
        client, admin, kind, group_by="properties.made", grain="month", order="desc"
    )
    assert by_count["recent"] is False and by_count["buckets"][0]["key"] == "2026-12-01"
    assert by_count["chart_hint"] == "line"


def test_날짜_축_시간순의_파일은_접힌_줄을_이전_기간이라고_적는다(
    client: TestClient, admin: Signed
) -> None:
    import csv
    import io

    kind = _monthly(client, admin)
    got = client.get(
        f"/api/objects/{kind}/summary/export",
        params={"group_by": "properties.made", "grain": "month", "format": "csv"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    assert rows[1][0] == "2024-07" and rows[30][0] == "2026-12"
    assert ["2026-06", "0"] in rows
    assert rows[-2] == ["그 밖에(이전 기간) 6개", "6"]
    assert rows[-1] == ["전체", "36"]


def _endless(client: TestClient, admin: Signed) -> str:
    """2026-01 ~ 2026-05 의 다섯 달(달마다 한 건)과 「종료 없음」 9999-12-31 두 건."""
    kind = _make_type(client, admin, label="계약")
    _make_property(client, admin, kind, key="ends", label="유효 종료일", data_type="date")
    for month in range(1, 6):
        _make_object(
            client,
            admin,
            kind,
            label=f"계약{month}",
            properties={"ends": f"2026-{month:02d}-15"},
        )
    for index in range(2):
        _make_object(
            client, admin, kind, label=f"무기한{index}", properties={"ends": "9999-12-31"}
        )
    return kind


def test_종료_없음_9999년_하나로_날짜_축_통계가_멈추지_않고_그_뒤로_따로_센다(
    client: TestClient, admin: Signed
) -> None:
    """2026-12-19 점검 F1 — 9999-12-31 하나로 단위와 상관없이 500 이었다. 넘침만 막으면 창이
    9999년에 붙어 앞 29기간이 0 칸이 되고 실제 자료는 「그 밖에(이전 기간)」 로 접혔다."""
    kind = _endless(client, admin)
    for grain in ("day", "week", "month", "quarter", "year"):
        found = _summary(client, admin, kind, group_by="properties.ends", grain=grain)
        assert found["recent"] is True, grain
        keys = [one["key"] for one in found["buckets"]]
        # 창의 끝은 그럴듯한 해(2099년까지) 안의 가장 최근 값이다.
        assert keys and keys[-1].startswith("2026-"), (grain, keys)
        assert not any(key.startswith("9999") for key in keys), grain
        assert (found["later_groups"], found["later_count"], found["later_from"]) == (
            1,
            2,
            "2100-01-01",
        ), grain
        shown = sum(one["count"] for one in found["buckets"])
        assert shown + found["other_count"] + found["later_count"] == found["total"] == 7

    month = _summary(client, admin, kind, group_by="properties.ends", grain="month")
    assert [one["key"] for one in month["buckets"]] == [
        f"2026-{index:02d}-01" for index in range(1, 6)
    ]
    assert (month["other_groups"], month["other_count"]) == (0, 0)
    assert month["next_offset"] is None

    # 그 뒤만 거르면 그것이 창이다 — 9999년의 마지막 기간은 끝이 열린 범위(`gte` 하나).
    later = _summary(
        client,
        admin,
        kind,
        group_by="properties.ends",
        grain="month",
        **{"f.ends.gte": "2100-01-01"},
    )
    assert [one["key"] for one in later["buckets"]] == ["9999-12-01"]
    assert later["buckets"][0]["range"] == {"gte": "9999-12-01", "lt": None}
    assert (later["later_groups"], later["later_count"], later["total"]) == (0, 0, 2)
    listed = client.get(
        f"/api/objects/{kind}", params={"f.ends.gte": "9999-12-01"}, headers=admin.headers
    ).json()
    assert listed["total"] == 2

    # 값 순 · 문턱은 창이 아니다 — 9999 막대도 그대로 서고 범위의 끝이 열렸다.
    by_count = _summary(
        client, admin, kind, group_by="properties.ends", grain="day", order="desc"
    )
    top = by_count["buckets"][0]
    assert (top["key"], top["count"]) == ("9999-12-31", 2)
    assert top["range"] == {"gte": "9999-12-31", "lt": None}
    assert by_count["later_groups"] == 0
    busy = _summary(client, admin, kind, group_by="properties.ends", grain="year", min_value=1)
    assert [one["key"] for one in busy["buckets"]] == ["2026-01-01", "9999-01-01"]
    assert busy["buckets"][1]["range"] == {"gte": "9999-01-01", "lt": None}


def test_종료_없음_9999년의_파일은_그_뒤를_한_줄로_적는다(
    client: TestClient, admin: Signed
) -> None:
    import csv
    import io

    kind = _endless(client, admin)
    got = client.get(
        f"/api/objects/{kind}/summary/export",
        params={"group_by": "properties.ends", "grain": "month", "format": "csv"},
        headers=admin.headers,
    )
    assert got.status_code == 200, got.text
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8-sig"))))
    assert rows[1][0] == "2026-01" and rows[5][0] == "2026-05"
    assert rows[-2] == ["그 뒤(2100년부터) 1개", "2"]
    assert rows[-1] == ["전체", "7"]


def test_날짜_축_통계의_큰_offset_은_빈_쪽이다(client: TestClient, admin: Signed) -> None:
    """2026-12-19 점검 F1 — `offset=30000` 이면 0년 이하의 날짜를 만들다 일반 사용자도 500
    이었다."""
    kind = _monthly(client, admin)
    for grain, offset in (("month", 30_000), ("year", 3000), ("day", 800_000)):
        found = _summary(
            client, admin, kind, group_by="properties.made", grain=grain, offset=offset
        )
        assert found["buckets"] == [] and found["next_offset"] is None, grain
        assert found["total"] == 36


def test_통계의_터무니없는_offset_은_500_이_아니라_422(
    client: TestClient, admin: Signed
) -> None:
    """2026-12-19 점검 F1 의 반박 검토 — `offset` 에 상한이 없어 `9223372036854775808` 이 DB
    의 쪽 넘기기에서 「bigint out of range」 로 500 이었다(시간순 창 · 값 순 모두, 통계
    파일도). 세부 기준의 쪽(`split_offset`)도 같은 상한이다. 상한 안의 큰 값은 예전처럼 빈
    쪽이다."""
    kind = _monthly(client, admin)
    huge = str(2**63)
    for params in (
        {"grain": "month", "offset": huge},
        {"grain": "month", "offset": huge, "order": "desc"},
        {"grain": "month", "split_by": "status", "split_offset": huge},
    ):
        got = client.get(
            f"/api/objects/{kind}/summary",
            params={"group_by": "properties.made", **params},
            headers=admin.headers,
        )
        assert got.status_code == 422, (params, got.status_code, got.text[:300])
    exported = client.get(
        f"/api/objects/{kind}/summary/export",
        params={"group_by": "properties.made", "grain": "month", "offset": huge},
        headers=admin.headers,
    )
    assert exported.status_code == 422, (exported.status_code, exported.text[:300])

    for order in ("key", "desc"):
        edge = _summary(
            client,
            admin,
            kind,
            group_by="properties.made",
            grain="day",
            order=order,
            offset=summary_service.MAX_OFFSET,
        )
        assert edge["buckets"] == [] and edge["next_offset"] is None, order


def test_그림_모양을_안_고른_뷰는_규칙으로_담는다(client: TestClient, admin: Signed) -> None:
    kind = _monthly(client, admin)

    def save(name: str, summary: dict[str, Any]) -> dict[str, Any]:
        got = client.post(
            f"/api/objects/{kind}/views",
            json={
                "name": name,
                "query": {"q": "", "conditions": [], "status": None},
                "summary": summary,
            },
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        return dict(got.json()["summary"])

    dated = save("월별", {"group_by": "properties.made", "grain": "month"})
    assert (dated["chart"], dated["order"]) == ("line", "key")
    plain = save("상태별", {"group_by": "status"})
    assert (plain["chart"], plain["order"]) == ("bar", "desc")
    # 빈 값도 「규칙대로」 — 화면이 모양을 고르지 않고 저장할 때다.
    blank = save("월별 빈 값", {"group_by": "properties.made", "chart": "", "order": ""})
    assert (blank["chart"], blank["order"]) == ("line", "key")
    # 고른 것은 그대로.
    chosen = save(
        "월별 막대", {"group_by": "properties.made", "chart": "bar", "order": "desc"}
    )
    assert (chosen["chart"], chosen["order"]) == ("bar", "desc")


def test_그림_모양의_규칙(client: TestClient, admin: Signed) -> None:
    part = _parts(client, admin)
    assert _summary(client, admin, part, group_by="properties.grade")["chart_hint"] == "bar"
    one = _summary(client, admin, part, group_by="status")
    assert len(one["buckets"]) == 1 and one["chart_hint"] == "count"


def _symptoms(client: TestClient, admin: Signed, count: int) -> str:
    """모델(고를 값) 둘에 증상(글) `count` 가지 — 시장 서비스 기록처럼."""
    kind = _make_type(client, admin, label="시장 서비스")
    _make_property(
        client,
        admin,
        kind,
        key="model",
        label="모델",
        data_type="enum",
        enum_options=["M1", "M2"],
    )
    _make_property(client, admin, kind, key="symptom", label="증상", data_type="text")
    for index in range(count):
        _make_object(
            client,
            admin,
            kind,
            label=f"접수{index}",
            properties={"model": f"M{index % 2 + 1}", "symptom": f"증상{index}"},
        )
    return kind


def test_세부_기준_값이_여덟을_넘는_뷰는_규칙대로_히트맵으로_담는다(
    client: TestClient, admin: Signed
) -> None:
    """그림 모양을 안 준 뷰는 통계의 `chart_hint` 와 **같은 규칙**으로 담는다 — 날짜 기준만
    보고 막대로 채우던 때는 세부 기준이 증상 12종인 뷰가 쌓은 막대(여덟 색을 돌려 씀)로 담겨
    홈 · 장표에서 같은 색 증상이 생겼다(2026-12-19 점검 M2)."""
    kind = _symptoms(client, admin, 12)
    split = {"group_by": "properties.model", "split_by": "properties.symptom"}
    assert _summary(client, admin, kind, **split)["chart_hint"] == "heatmap"

    def save(name: str, summary: dict[str, Any], **query: Any) -> dict[str, Any]:
        got = client.post(
            f"/api/objects/{kind}/views",
            json={
                "name": name,
                "query": {"q": "", "conditions": [], "status": None, **query},
                "summary": summary,
            },
            headers=admin.headers,
        )
        assert got.status_code == 201, got.text
        return dict(got.json())

    many = save("모델별 증상", split)
    assert (many["summary"]["chart"], many["summary"]["order"]) == ("heatmap", "desc")
    # 고른 것은 그대로.
    assert save("모델별 증상 막대", {**split, "chart": "bar"})["summary"]["chart"] == "bar"
    # 세부 기준이 없으면 막대 — 수 하나(`count`)는 기준이 있는 뷰의 모양이 아니다.
    assert save("모델별", {"group_by": "properties.model"})["summary"]["chart"] == "bar"
    # **뷰의 조건으로 센다** — 모델 하나로 좁히면 막대가 하나뿐이라 히트맵이 아니다.
    only_m1 = save(
        "M1 증상", split, conditions=[{"field": "model", "op": "eq", "value": "M1"}]
    )
    assert only_m1["summary"]["chart"] == "bar"
    assert save("접수1 무리", split, q="접수1")["summary"]["chart"] == "bar"

    # 고칠 때도 같다 — 그 뷰에 담긴 조건으로 센다.
    def patch(view: dict[str, Any]) -> str:
        got = client.patch(
            f"/api/objects/{kind}/views/{view['id']}",
            json={"summary": split},
            headers=admin.headers,
        )
        assert got.status_code == 200, got.text
        return str(got.json()["summary"]["chart"])

    assert patch(save("목록 뷰", {})) == "heatmap"
    assert patch(only_m1) == "bar"


SPLIT = {"group_by": "properties.model", "split_by": "properties.symptom"}


def _save_view(
    client: TestClient, headers: dict[str, str], kind: str, name: str, summary: dict[str, Any]
) -> dict[str, Any]:
    got = client.post(
        f"/api/objects/{kind}/views",
        json={
            "name": name,
            "query": {"q": "", "conditions": [], "status": None},
            "summary": summary,
        },
        headers=headers,
    )
    assert got.status_code == 201, got.text
    return dict(got.json())


def _writer_token(client: TestClient, who: Signed) -> dict[str, str]:
    """객체를 쓰는 API 토큰 머리 — MCP 의 AI 가 `view_save` 로 뷰를 저장하는 길."""
    made = client.post(
        "/api/auth/tokens",
        json={"name": f"ai_{uuid.uuid4().hex[:6]}", "scopes": ["read", "objects:write"]},
        headers=who.headers,
    )
    assert made.status_code in (200, 201), made.text
    return {"Authorization": f"Bearer {made.json()['token']}"}


def test_뷰_저장의_그림_모양_셈은_통계의_자리를_쥐고_다_찼으면_막대로_담는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """모양을 안 준 저장(API · AI)의 셈은 통계 한 번이다 — 자리 없이 돌던 때는 AI 가 기록
    2,000만 건 타입에 몰아 저장하면 무거운 읽기가 개수 상한 없이 쌓였다(ADR 0048 · 0080 이
    막은 모양, 2026-12-19 점검 M2 검토). 통계와 같은 자리(화면 · 토큰이 따로)를 쥐고, 다
    찼으면 막대로 담는다 — 저장은 막지 않는다."""
    from app.database import engine

    kind = _symptoms(client, admin, 12)
    machine = _writer_token(client, admin)
    monkeypatch.setattr(get_settings(), "list_slots", 1)
    monkeypatch.setattr(get_settings(), "list_slots_token", 1)
    monkeypatch.setattr(readguard, "SLOT_WAIT", 0.3)
    listing = _save_view(client, machine, kind, "목록 뷰", {})

    def chart(view: dict[str, Any]) -> str:
        return str(view["summary"]["chart"])

    holder = engine.connect()
    try:
        trans = holder.begin()
        holder.execute(text("SELECT pg_advisory_xact_lock(hashtext('read_token:0'))"))
        assert chart(_save_view(client, machine, kind, "AI 가 몰릴 때", SPLIT)) == "bar"
        patched = client.patch(
            f"/api/objects/{kind}/views/{listing['id']}",
            json={"summary": SPLIT},
            headers=machine,
        )
        assert patched.status_code == 200, patched.text
        assert chart(patched.json()) == "bar"
        # 화면은 자리가 따로다 — AI 가 다 쥐어도 사람의 저장은 규칙대로 센다.
        assert chart(_save_view(client, admin.headers, kind, "화면", SPLIT)) == "heatmap"
        holder.execute(text("SELECT pg_advisory_xact_lock(hashtext('read_screen:0'))"))
        assert chart(_save_view(client, admin.headers, kind, "화면이 몰릴 때", SPLIT)) == "bar"
        trans.rollback()
    finally:
        holder.close()
    assert chart(_save_view(client, machine, kind, "자리가 비면", SPLIT)) == "heatmap"


def test_뷰_저장의_그림_모양_셈은_짧은_상한을_넘으면_막대로_담고_저장에_남기지_않는다(
    client: TestClient, admin: Signed, monkeypatch: pytest.MonkeyPatch
) -> None:
    """셈의 질의마다 짧은 상한(`HINT_QUERY_SECONDS`) — 통계의 상한(60초)까지 기다리던 때는
    큰 타입의 저장 하나가 질의 서넛만큼 몇 분이 될 수 있었다. 넘으면 막대로 담고 저장은
    이어진다. 셈은 읽기뿐이라 되돌려, 쥔 자리와 짧은 상한이 저장의 나머지(뷰 넣기 · 감사
    기록)에 남지 않는다."""
    from app.modules.objects import routes as objects_routes

    kind = _symptoms(client, admin, 12)
    monkeypatch.setattr(objects_routes, "HINT_QUERY_SECONDS", 0.3)
    real = summary_service.summarize

    def slow(db: Session, *args: Any, **kwargs: Any) -> Any:
        db.execute(text("SELECT pg_sleep(3)"))
        return real(db, *args, **kwargs)

    monkeypatch.setattr(summary_service, "summarize", slow)
    started = time.monotonic()
    slow_view = _save_view(client, admin.headers, kind, "느린 셈", SPLIT)
    assert slow_view["summary"]["chart"] == "bar"
    assert time.monotonic() - started < 2.5
    monkeypatch.setattr(summary_service, "summarize", real)

    seen: dict[str, Any] = {}
    record = audit.record

    def checked(db: Session, **kwargs: Any) -> Any:
        seen["slots"] = db.scalar(
            text(
                "SELECT count(*) FROM pg_locks "
                "WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
            )
        )
        db.execute(text("SELECT pg_sleep(0.6)"))  # 짧은 상한이 남았으면 여기서 끊긴다
        return record(db, **kwargs)

    monkeypatch.setattr(audit, "record", checked)
    fast = _save_view(client, admin.headers, kind, "빠른 셈", SPLIT)
    assert fast["summary"]["chart"] == "heatmap"
    assert seen["slots"] == 0
