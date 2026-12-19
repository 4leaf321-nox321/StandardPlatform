"""받은 행의 **바깥 식별자**를 넣기 전에 가른다(2026-12-19 점검 D5 · D6).

- **D5** — 받은 행끼리 바깥 식별자가 겹치면 뒤의 행을 오류 행으로 돌린다. 예전에는 받은 행끼리
  견주지 않아, 식별자(key)를 대응하지 않은 소스에서 원천이 쪽을 넘기는 동안 같은 항목을 두 번
  주면 첫 동기화가 같은 것을 둘 만들고(외부 식별자는 하나에만 붙는다) 그 뒤로는 「같은 id」 로
  매번 막혔다. 외부 식별자가 없는 둘째 객체는 어느 소스에도 묶이지 않은 채 남았다.
- **D6** — 바깥 식별자의 비교키가 200자를 넘으면 그 행을 오류 행으로 돌린다. 예전에는 길이를 안
  봐서 계획은 통과하고, 적용이 그 조각을 커밋하기 직전에 DB 가 거절해 「동기화가 도중에
  멈췄습니다 — StringDataRightTruncation」 만 남았다(어느 행인지 없이, 매번 같은 자리에서).
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.objects.models import ObjectAlias
from tests.api.conftest import Signed
from tests.api.test_datasources import (  # noqa: F401 — plm 은 픽스처
    FakeOData,
    _source,
    _sync,
    _vendor_type,
    plm,
)


def _no_key_source(
    client: TestClient, admin: Signed, vendor: str, **kw: Any
) -> dict[str, Any]:
    """식별자(key)를 대응하지 않은 소스 — 바깥 식별자는 별칭으로만 남는다."""
    return _source(
        client,
        admin,
        vendor,
        mapping={
            "external_key": "VendorNo",
            "columns": [
                {"source": "Name", "target": "label"},
                {"source": "Rating", "target": "properties.rating"},
            ],
        },
        **kw,
    )


def _row(no: str, name: str, rating: int = 1) -> dict[str, Any]:
    return {"VendorNo": no, "Name": name, "Short": "", "CountryCd": "KR", "Rating": rating}


def _objects(client: TestClient, admin: Signed, vendor: str) -> list[dict[str, Any]]:
    got = client.get(f"/api/objects/{vendor}?limit=200", headers=admin.headers).json()
    return list(got["items"])


def _labels(client: TestClient, admin: Signed, vendor: str) -> list[str]:
    return sorted(one["label"] for one in _objects(client, admin, vendor))


# --- D5: 받은 행끼리 같은 바깥 식별자 ---------------------------------------------------


def test_한_번에_같은_바깥_식별자가_두_번_오면_뒤의_행이_오류이고_아무것도_안_만든다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """쪽(2행)을 넘기는 동안 정렬이 흔들려 V-7 이 두 쪽에 한 번씩 왔다. 예전에는 「Alpha」 가
    둘 생기고 실행은 「ok」 였다."""
    vendor = _vendor_type(client, admin)
    plm.rows = [_row("V-1", "Beta"), _row("V-7", "Alpha"), _row("V-7", "Alpha")]
    source = _no_key_source(client, admin, vendor)

    planned = _sync(client, admin, source["slug"]).json()
    assert planned["run"]["status"] == "failed", planned["run"]
    lines = [one for one in planned["errors"] if "같은 바깥 식별자가" in str(one)]
    assert lines and lines[0].startswith("3행 V-7: 같은 바깥 식별자가 2행에도"), planned[
        "errors"
    ]

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is False and done["run"]["status"] == "failed", done["run"]
    assert _labels(client, admin, vendor) == []

    # 원천이 고치면 하나씩만 들어간다 — 어디에도 묶이지 않은 둘째 객체가 남지 않는다.
    plm.rows = [_row("V-1", "Beta"), _row("V-7", "Alpha")]
    fixed = _sync(client, admin, source["slug"], apply=True).json()
    assert fixed["applied"] is True, fixed
    after = _objects(client, admin, vendor)
    assert sorted(one["label"] for one in after) == ["Alpha", "Beta"]
    assert all(
        one["external_ids"] == {source["slug"]: one_no}
        for one, one_no in zip(
            sorted(after, key=lambda one: one["label"]), ["V-7", "V-1"], strict=True
        )
    ), after


def test_이미_받은_것이_두_번_와도_같은_말로_막는다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
) -> None:
    """이미 있는 객체든 새것이든 같은 규칙 — 예전에는 일괄 입력의 「같은 id」 로만 막혀, 무엇이
    겹쳤는지(바깥 표의 문제) 말하지 않았다."""
    vendor = _vendor_type(client, admin)
    plm.rows = [_row("V-1", "Beta"), _row("V-7", "Alpha")]
    source = _no_key_source(client, admin, vendor)
    first = _sync(client, admin, source["slug"], apply=True).json()
    assert first["applied"] is True, first

    plm.rows = [_row("V-7", "Alpha", 3), _row("V-1", "Beta"), _row("v-7", "Alpha", 9)]
    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is False, done
    said = " ".join(str(one) for one in done["errors"])
    assert "3행 v-7: 같은 바깥 식별자가 1행에도" in said, done["errors"]
    assert "같은 id" not in said
    # 아무것도 안 바뀌었다 — 둘 중 어느 값으로도 덮지 않았다.
    assert {
        one["label"]: one["properties"].get("rating")
        for one in _objects(client, admin, vendor)
    } == {"Alpha": 1, "Beta": 1}


# --- D6: 200자를 넘는 바깥 식별자 -------------------------------------------------------


def _path_source(client: TestClient, admin: Signed, vendor: str) -> dict[str, Any]:
    """바깥 식별자를 경로 열로 — 식별자(key)로는 대응하지 않았다(그러면 120자 상한이 먼저
    막는다)."""
    return _source(
        client,
        admin,
        vendor,
        mapping={
            "external_key": "Path",
            "columns": [
                {"source": "Name", "target": "label"},
                {"source": "Rating", "target": "properties.rating"},
            ],
        },
    )


def test_200자를_넘는_바깥_식별자는_계획에서_그_행을_오류로_말한다(
    client: TestClient,
    admin: Signed,
    plm: FakeOData,  # noqa: F811 — 픽스처
    db: Session,
) -> None:
    vendor = _vendor_type(client, admin)
    share = "//fileserver/eng/" + "부품도면/" * 40  # 217자
    exact = "https://plm.local/" + "p" * 182  # 꼭 200자
    plm.rows = [
        {"Path": exact, "Name": "가장 긴 것", "Rating": 1},
        {"Path": share + "BRK-01.pdf", "Name": "브래킷", "Rating": 2},
    ]
    assert len(exact) == 200 and len(share + "BRK-01.pdf") > 200
    source = _path_source(client, admin, vendor)

    planned = _sync(client, admin, source["slug"]).json()
    assert planned["run"]["status"] == "failed", planned["run"]
    lines = [str(one) for one in planned["errors"] if "200자를 넘습니다" in str(one)]
    assert len(lines) == 1, planned["errors"]
    assert lines[0].startswith(f"2행 {share[:40]}…: 바깥 식별자(Path)가 200자를 넘습니다")

    done = _sync(client, admin, source["slug"], apply=True).json()
    assert done["applied"] is False, done
    said = " ".join(str(one) for one in done["errors"])
    assert "도중에 멈췄습니다" not in said, done["errors"]
    assert "200자를 넘습니다" in said

    # 그 행을 고치면(원천이 짧은 식별자를) 200자 꼭 맞는 것도 함께 들어간다.
    plm.rows[1]["Path"] = "BRK-01"
    fixed = _sync(client, admin, source["slug"], apply=True).json()
    assert fixed["applied"] is True, fixed
    stored = db.scalar(
        select(func.max(func.length(ObjectAlias.norm))).where(
            ObjectAlias.kind == f"source:{source['slug']}"
        )
    )
    assert stored == 200
