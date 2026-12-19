"""값마다 근거(ADR 0110) — 묶음의 `sources` 가 그 줄이 만든 · 고친 기록에 남는다.

- 객체를 만든 줄 · 고친 줄 · 관계를 맺은 줄의 이력에 그 근거가 선다(`evidence`).
- 칸마다 지금 값의 근거(`/evidence`)는 그 칸을 마지막으로 바꾼 기록의 것 — 사람이 고친 칸은
  근거 없음.
- 모르는 칸은 버리고 긴 인용은 자른다. 근거 수가 행 수와 다르면 그 묶음은 오류.
- 아무것도 안 바꾼 줄은 근거를 남기지 않는다.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.modules.bundles import evidence
from tests.api.conftest import Signed, bundle_import
from tests.api.test_bundles import _bundle

SHA = "a" * 64


def _object(client: TestClient, who: Signed, type_slug: str, key: str) -> dict[str, Any]:
    rows = client.get(f"/api/objects/{type_slug}", headers=who.headers).json()["items"]
    return next(one for one in rows if one["key"] == key)


def _history(client: TestClient, who: Signed, type_slug: str, object_id: str) -> list[Any]:
    got = client.get(f"/api/objects/{type_slug}/{object_id}/history", headers=who.headers)
    assert got.status_code == 200, got.text
    return list(got.json())


def _fields(client: TestClient, who: Signed, type_slug: str, object_id: str) -> dict[str, Any]:
    got = client.get(f"/api/objects/{type_slug}/{object_id}/evidence", headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json()["fields"])


def test_줄의_근거가_만든_고친_맺은_기록에_남고_칸마다_지금_값의_근거를_읽는다(
    client: TestClient, admin: Signed
) -> None:
    bundle, names = _bundle(admin.workspace)
    tool = names["tool"]
    bundle["objects"][1]["sources"] = [
        {"file": "툴목록_2026.xlsx", "sheet": "CFD", "row": 12, "confidence": 0.9},
        None,  # 근거 없는 줄
    ]
    bundle["relations"][0]["sources"] = [
        {"file": "비교표.pdf", "page": 3, "quote": "Fluent 와 STAR-CCM+ 은 CFD 에서 경쟁한다."}
    ]
    done = bundle_import(client, admin, {**bundle, "apply": True})
    assert done["ok"] is True, done

    first = _object(client, admin, tool, "T-1")
    lines = _history(client, admin, tool, first["id"])
    made = next(one for one in lines if one["action"] == "object.create")
    assert made["evidence"] == {
        "file": "툴목록_2026.xlsx",
        "sheet": "CFD",
        "row": 12,
        "confidence": 0.9,
    }
    linked = next(one for one in lines if one["action"] == "object.relation.add")
    assert linked["evidence"]["page"] == 3
    assert linked["evidence"]["quote"].startswith("Fluent 와")
    second = _object(client, admin, tool, "T-2")
    own = [
        one for one in _history(client, admin, tool, second["id"]) if one["kind"] == "object"
    ]
    assert own and all(one["evidence"] is None for one in own), "근거 없는 줄은 근거가 없다"

    fields = _fields(client, admin, tool, first["id"])
    assert fields["label"]["evidence"]["row"] == 12
    assert fields["vendor"]["evidence"]["row"] == 12
    assert fields["key"]["action"] == "object.create"

    # 다시 보낸 묶음이 개발사만 고친다 — 그 칸의 근거만 바뀐다. 이름은 그대로라 예전 근거.
    again: dict[str, Any] = {
        "objects": [
            {
                "type_slug": names["company"],
                "workspace_slug": admin.workspace,
                "rows": [{"key": "C-2", "label": "한국사", "country": "한국"}],
            },
            {
                "type_slug": tool,
                "workspace_slug": admin.workspace,
                "rows": [{"key": "T-1", "label": "툴1", "vendor": "C-2"}],
                "sources": [
                    {
                        "file": "비교표.pdf",
                        "page": "iv",
                        "quote": "개발사: 한국사",
                        "sha256": SHA,
                    }
                ],
            },
        ]
    }
    assert bundle_import(client, admin, {**again, "apply": True})["ok"] is True
    fields = _fields(client, admin, tool, first["id"])
    assert fields["vendor"]["evidence"] == {
        "file": "비교표.pdf",
        "page": "iv",
        "quote": "개발사: 한국사",
        "sha256": SHA,
    }
    assert fields["vendor"]["run_id"]
    assert fields["label"]["evidence"]["file"] == "툴목록_2026.xlsx"

    # 같은 묶음을 또 보내면 「그대로」 — 기록이 없어 근거도 새로 안 선다.
    before = len(_history(client, admin, tool, first["id"]))
    assert bundle_import(client, admin, {**again, "apply": True})["ok"] is True
    assert len(_history(client, admin, tool, first["id"])) == before

    # 사람이 이름을 고친다 — 그 칸은 이제 근거 없이 바뀐 값이다.
    fixed = client.patch(
        f"/api/objects/{tool}/{first['id']}", json={"label": "툴 하나"}, headers=admin.headers
    )
    assert fixed.status_code == 200, fixed.text
    fields = _fields(client, admin, tool, first["id"])
    assert fields["label"]["evidence"] is None
    assert fields["vendor"]["evidence"]["file"] == "비교표.pdf"


def test_근거_수가_행_수와_다르면_그_묶음은_오류다(client: TestClient, admin: Signed) -> None:
    bundle, _ = _bundle(admin.workspace)
    bundle["objects"][1]["sources"] = [{"file": "툴목록.xlsx", "row": 1}]  # 행은 둘
    body = bundle_import(client, admin, bundle)
    assert body["ok"] is False
    errors = [one["error"] for one in body["objects"] if one.get("error")]
    assert any("근거(sources)가 1개인데 행은 2개" in one for one in errors), body


def test_근거는_아는_칸만_남기고_길면_자른다() -> None:
    long = "가" * 900
    got = evidence.clean(
        {
            "file": "  보고서\n2026.pdf ",
            "page": 7,
            "quote": long,
            "rows": list(range(1, 30)),
            "row": True,  # 참 · 거짓은 행 번호가 아니다
            "sha256": "not-a-hash",
            "confidence": 1.5,
            "secret": "버린다",
        }
    )
    assert got == {
        "file": "보고서 2026.pdf",
        "page": 7,
        "quote": "가" * 500,
        "rows": list(range(1, 21)),
        "rows_total": 29,
    }
    assert evidence.clean({"secret": 1}) is None
    assert evidence.clean("파일") is None
    assert evidence.of_batch([None, {}], 2) is None, "남는 것이 없으면 근거 없음"


# --- 근거 하나가 묶음 전체를 막지 않는다 (2026-12-19 점검) ---------------------------------


def test_숫자로_못_읽는_숫자_글자와_제어_문자는_그_칸만_다듬는다() -> None:
    """「①」 · 「²」 는 `isdigit()` 가 참이라 `int()` 로 바꾸다 ValueError 가 났고(근거 하나로
    묶음 전체가 실패했다), 인용 · 파일 이름의 NUL 은 그대로 남아 감사 기록(JSONB)이 거절했다.
    행 · 슬라이드는 숫자로 못 읽으면 버리고, 쪽은 「iv」 처럼 표기로 남긴다."""
    got = evidence.clean(
        {
            "file": "점검\x00표.pdf",
            "sheet": "CFD\x07\x1b",
            "page": "①",
            "row": "²",
            "rows": ["1", "²", "\uff13", "\U00010a40", 7],  # 전각 3 은 3, 카로슈티 1 은 버린다
            "slide": "³",
            "quote": "BT2041\x00 팽창 확인\x7f\x9f \x85끝",
        }
    )
    assert got == {
        "file": "점검표.pdf",
        "sheet": "CFD",
        "page": "①",
        "rows": [1, 3, 7],
        "quote": "BT2041 팽창 확인 끝",
    }
    # 숫자로 못 읽는 것은 그 칸만 빠진다 — 4,300자리를 넘는 숫자 글자는 `int()` 가 거절한다.
    assert evidence.clean({"row": "9" * 5000, "slide": "٣"}) == {"slide": 3}
    assert evidence.clean({"row": 10**16, "page": "\x00", "quote": "\x00\x01"}) is None
    assert evidence.clean({"page": " 3 \x00"}) == {"page": 3}


def test_원문자_쪽이나_NUL_이_든_근거도_묶음을_막지_않는다(
    client: TestClient, admin: Signed
) -> None:
    """정제 키트의 AI 가 한글 보고서에서 쪽을 「①」 로 적거나 원문에서 복사한 NUL 섞인 인용을
    적으면, 미리 보기 · 적용 작업이 통째로 실패했다(「ValueError: invalid literal for int()」,
    NUL 이면 PostgreSQL 의 DataError) — 수천 줄 묶음이 근거 칸 하나 때문에 안 들어갔다."""
    bundle, names = _bundle(admin.workspace)
    tool = names["tool"]
    # NUL 만 — 감사 기록(JSONB)이 `\u0000` 을 못 담아 작업이 DataError 로 끝났다.
    bundle["relations"][0]["sources"] = [
        {"file": "비교표.pdf", "page": "\x00", "quote": "\x00"}
    ]
    assert bundle_import(client, admin, bundle)["ok"] is True

    bundle["objects"][1]["sources"] = [
        {
            "file": "점검표.pdf",
            "page": "①",
            "row": "²",
            "slide": "³",
            "quote": "팽창\x00 확인",
        },
        {"file": "점검\x00표.xlsx", "sheet": "CFD\x07", "rows": ["1", "²"]},
    ]
    assert bundle_import(client, admin, bundle)["ok"] is True
    done = bundle_import(client, admin, {**bundle, "apply": True})
    assert done["ok"] is True and done["applied"] is True, done

    first = _object(client, admin, tool, "T-1")
    lines = _history(client, admin, tool, first["id"])
    made = next(one for one in lines if one["action"] == "object.create")
    assert made["evidence"] == {"file": "점검표.pdf", "page": "①", "quote": "팽창 확인"}
    linked = next(one for one in lines if one["action"] == "object.relation.add")
    assert linked["evidence"] == {"file": "비교표.pdf"}
    second = _object(client, admin, tool, "T-2")
    made = next(
        one
        for one in _history(client, admin, tool, second["id"])
        if one["action"] == "object.create"
    )
    assert made["evidence"] == {"file": "점검표.xlsx", "sheet": "CFD", "rows": [1]}


def test_앞만_보낸_행_번호는_보낸_쪽이_적은_전부의_수를_지킨다() -> None:
    """정제 키트의 표 변환은 선 하나를 낸 행이 수백이어도 앞의 20행만 싣고 전부의 수를
    `rows_total` 로 적는다 — 그 수를 버리면 이력이 「2, 3, 4 외 17행」 처럼 덜 센다."""
    got = evidence.clean({"file": "BOM.xlsx", "rows": list(range(2, 22)), "rows_total": 240})
    assert got == {"file": "BOM.xlsx", "rows": list(range(2, 22)), "rows_total": 240}
    # 보낸 수가 실린 행보다 적거나 숫자가 아니면 실린 행으로 센다.
    assert (evidence.clean({"rows": list(range(1, 30)), "rows_total": 3}) or {})[
        "rows_total"
    ] == 29
    assert "rows_total" not in (evidence.clean({"rows": [3, 4], "rows_total": "많음"}) or {})
    assert "rows_total" not in (evidence.clean({"rows": [3, 4], "rows_total": 2}) or {})
    assert evidence.clean({"rows_total": 5}) is None, "행 번호 없이 수만 오면 근거가 아니다"
