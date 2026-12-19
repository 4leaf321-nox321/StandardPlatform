"""데이터 이관 꾸러미가 담지 않은 것을 말한다(ADR 0104 보강, 2026-12-19 코드 점검 A11 · J5).

- **열람 제한(ADR 0112)은 담지 않는다(설치의 것) — 그 사실을 말하고, 받는 쪽이 같은
  제한을 가졌는지 본다.** 꾸러미는 시스템 관리자가 만들어 가린 객체 · 칸 값도 모두 담고 받는
  쪽은 기본으로 모두가 모두를 보므로, 받는 쪽에 같은 제한이 없으면 적용하는 순간 그것이
  모두에게 열린다. 예전에는 내보내기 · 계획 어디에도 그 말이 없었다. 이제 내보내기가 종류별
  수를 경고하고 목록에 제한이 있는 타입 · 칸을 싣고, 받는 쪽 계획이 자기 설치의 제한과 견줘
  「이 설치에 없는 열람 제한」 을 맨 앞에 경고하며 `missing_restrictions` 로 준다 — 화면의
  확인 창과 서버 명령이 적용 전에 확인을 받는다.
- **내보내기의 경고는 목록에도 실린다** — 받는 쪽 계획이 「내보낸 인스턴스: …」 로 다시
  보인다. 예전에는 받는 쪽에서 「안 담은 것」 이 하나도 안 보였다.
- **저장한 분석과 문서의 뷰 · 저장한 분석 · 지표 그림(ADR 0118 · 0119)** — 담지 않는(지표는
  담지 않은) 것을 그리는 문서 수와 저장한 분석 수를 말한다. 예전에는 저장된 뷰 수만 말해,
  받는 쪽에서 문서의 그림 자리가 「읽을 수 없습니다」 로 떠도 미리 알 길이 없었다. 장표 틀의
  지표 그림 영역도 같다.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.metrics.models import MetricDef, MetricSavedAnalysis
from app.modules.migration import exporter, package, planner
from app.modules.ontology.models import ViewRestriction
from app.modules.workspaces.models import Workspace
from tests.api.conftest import Signed, finish_job
from tests.api.test_migration import _repack, _uniq, _upload, _world
from tests.api.test_migration import target_db as target_db  # 받는 쪽 설치(빈 DB)

BACKEND = Path(__file__).resolve().parents[2]


def _export(
    client: TestClient, admin: Signed, group: str, **extra: Any
) -> tuple[dict[str, Any], bytes]:
    """내보내기 작업 — (결과, 꾸러미)."""
    started = client.post(
        "/api/migration/export", json={"groups": [group], **extra}, headers=admin.headers
    )
    assert started.status_code == 202, started.text
    done = finish_job(client, admin, started.json())
    assert done["status"] == "done", done
    got = client.get(f"/api/jobs/{done['id']}/download", headers=admin.headers)
    assert got.status_code == 200, got.text
    return dict(done["result"]), bytes(got.content)


@pytest.fixture(autouse=True)
def clean_rules(db: Session) -> Iterator[None]:
    """열람 제한 규칙은 설치 전체에 걸린다 — 이 파일의 규칙이 같은 작업자의 뒤 시험에 번지지
    않게 앞뒤로 비운다(남은 규칙 하나로 남긴 결과 시험이 시험 차례에 따라 떨어졌다,
    2026-12-20)."""
    db.execute(delete(ViewRestriction))
    db.commit()
    yield
    db.execute(delete(ViewRestriction))
    db.commit()


def _manifest(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        return dict(json.loads(packed.read(package.MANIFEST)))


def _restrict(
    client: TestClient, admin: Signed, type_slug: str, kind: str, **body: Any
) -> str:
    made = client.post(
        "/api/ontology/view-restrictions",
        json={"type_slug": type_slug, "kind": kind, **body},
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _limited_world(client: TestClient, admin: Signed, db: Session) -> dict[str, Any]:
    """`_world` 에 열람 제한 셋 — 저자는 인사팀만(타입 전부), 논문의 제목은 우리 팀만(칸),
    제목이 대외비 · 극비인 논문은 우리 팀만(값이 맞는 객체)."""
    w = _world(client, admin, db)
    hr = Workspace(slug=_uniq("mhr"), name="인사팀")
    db.add(hr)
    db.commit()
    w["hr"] = hr.slug
    w["rule_type"] = _restrict(
        client, admin, w["author"], "type", workspaces=[hr.slug], note="개인정보"
    )
    w["rule_field"] = _restrict(
        client, admin, w["paper"], "field", key="title", workspaces=[w["ws_a"]]
    )
    w["rule_row"] = _restrict(
        client,
        admin,
        w["paper"],
        "row",
        key="title",
        values=["대외비", "극비"],
        workspaces=[w["ws_a"]],
    )
    return w


# --- 열람 제한(A11) ------------------------------------------------------------------------


def test_내보내기는_열람_제한을_종류별로_세어_말하고_목록에_싣는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _limited_world(client, admin, db)
    result, data = _export(client, admin, w["group"])

    said = [one for one in result["warnings"] if one.startswith("열람 제한")]
    assert said and said[0].startswith(
        "열람 제한 3개(타입 전부 1 · 값이 맞는 객체 1 · 칸 1)는 담지 않았습니다"
    ), result["warnings"]
    assert "모두에게 보입니다" in said[0]

    manifest = _manifest(data)
    # 내보내기의 경고가 그대로 목록에 — 받는 쪽 계획이 같은 말을 보인다.
    assert manifest["warnings"] == result["warnings"]
    limits = {
        (one["type"], one["kind"], one["key"]): one for one in manifest["view_restrictions"]
    }
    assert set(limits) == {
        (w["author"], "type", ""),
        (w["paper"], "field", "title"),
        (w["paper"], "row", "title"),
    }, manifest["view_restrictions"]
    assert limits[(w["author"], "type", "")]["workspaces"] == [w["hr"]]
    assert limits[(w["author"], "type", "")]["note"] == "개인정보"
    assert limits[(w["paper"], "field", "title")]["key_label"] == "제목"
    assert limits[(w["paper"], "row", "title")]["values"] == ["대외비", "극비"]
    # 부서는 slug 로만 — 이 설치의 부서 id 는 싣지 않는다.
    assert w["ws_a"] in limits[(w["paper"], "field", "title")]["workspaces"]
    assert "workspace_ids" not in limits[(w["paper"], "field", "title")]


def test_계획은_이_설치에_없는_열람_제한을_맨_앞에_말하고_목록으로_준다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _limited_world(client, admin, db)
    _, data = _export(client, admin, w["group"])

    # 같은 설치에 다시 — 제한이 모두 있다.
    same = _upload(client, admin, data)
    assert same["status"] == "done", same
    assert same["result"]["missing_restrictions"] == [], same["result"]
    warnings = same["result"]["warnings"]
    assert not [one for one in warnings if "이 설치에 없는 열람 제한" in one], warnings
    # 내보내기의 경고(안 담은 것)가 받는 쪽 계획에도 — 누구의 말인지 밝혀서.
    assert any(one.startswith("내보낸 인스턴스: 열람 제한 3개") for one in warnings), warnings
    assert any(
        one.startswith("내보낸 인스턴스: 변경 이력(감사) · 문서의 지난 판") for one in warnings
    ), warnings

    # 칸 규칙을 지우고 값 규칙을 대외비만으로 좁힌다 — 둘이 모두에게 열린다.
    gone = client.delete(
        f"/api/ontology/view-restrictions/{w['rule_field']}", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text
    narrowed = client.patch(
        f"/api/ontology/view-restrictions/{w['rule_row']}",
        json={"values": ["대외비"]},
        headers=admin.headers,
    )
    assert narrowed.status_code == 200, narrowed.text
    again = _upload(client, admin, data)
    gaps = again["result"]["missing_restrictions"]
    assert {(one["type"], one["kind"], one["key"]) for one in gaps} == {
        (w["paper"], "field", "title"),
        (w["paper"], "row", "title"),
    }, gaps
    assert all(one["new_type"] is False and one["type_label"] == "논문" for one in gaps), gaps
    assert {one["kind_label"] for one in gaps} == {"칸", "값이 맞는 객체"}
    first = again["result"]["warnings"][0]
    assert first.startswith("이 설치에 없는 열람 제한 2개"), again["result"]["warnings"]
    assert "논문의 제목(칸)" in first, first
    assert "논문의 제목 = 대외비 · 극비(값이 맞는 객체)" in first, first
    assert "정의 › 「열람 제한」" in first and "definitions.json" not in first, first
    # 미리 본 뒤 제한이 바뀌면 지문이 달라진다 — 그 계획으로는 적용하지 않는다.
    assert again["result"]["fingerprint"] != same["result"]["fingerprint"]

    # 타입 전부를 가리면 그 타입의 칸 · 값도 모두에게 열리지 않는다.
    _restrict(client, admin, w["paper"], "type", workspaces=[w["ws_a"]])
    covered = _upload(client, admin, data)
    assert covered["result"]["missing_restrictions"] == [], covered["result"]


def test_새_설치로_옮기면_제한이_있던_타입은_정의부터_가져오라고_말한다(
    client: TestClient, admin: Signed, db: Session, target_db: Session
) -> None:
    """보고서의 그 경우 — 새 서버로 전부를 옮긴다. 타입이 적용 트랜잭션 안에서 생기므로 미리
    제한을 만들 수 없다: 정의만 먼저 가져와 제한을 만든 뒤 적용하라고 말한다."""
    w = _limited_world(client, admin, db)
    _, data = _export(client, admin, w["group"])

    plan = planner.analyze(target_db, package.Reader(io.BytesIO(data)))
    target_db.rollback()
    result = plan.result
    assert result["errors"] == [], result
    gaps = result["missing_restrictions"]
    assert len(gaps) == 3 and all(one["new_type"] for one in gaps), gaps
    author = next(one for one in gaps if one["kind"] == "type")
    assert author["type_label"] == "저자" and author["workspaces"] == [w["hr"]], author
    first = result["warnings"][0]
    assert first.startswith("이 설치에 없는 열람 제한 3개"), result["warnings"]
    assert "저자(타입 전부)" in first, first
    assert "이 설치에 아직 없는 타입 2개는 꾸러미의 definitions.json 을" in first, first


def test_옛_꾸러미와_모양이_틀린_목록은_계획을_막지_않는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """목록의 새 칸은 경고에만 쓴다 — 옛 꾸러미(칸 없음)는 그대로, 올라온 꾸러미의 틀린 줄은
    뺀다."""
    w = _limited_world(client, admin, db)
    _, data = _export(client, admin, w["group"])
    gone = client.delete(
        f"/api/ontology/view-restrictions/{w['rule_field']}", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text

    def old(listed: dict[str, Any]) -> None:
        listed.pop("warnings")
        listed.pop("view_restrictions")

    plan = _upload(client, admin, _repack(data, manifest=old))
    assert plan["status"] == "done", plan
    assert plan["result"]["missing_restrictions"] == [], plan["result"]
    assert not [one for one in plan["result"]["warnings"] if "내보낸 인스턴스" in one]

    def broken(listed: dict[str, Any]) -> None:
        listed["warnings"] = ["좋은 말", 3, None, "x" * 5000]
        listed["view_restrictions"] = [
            "글자",
            {"type": w["paper"], "kind": "secret", "key": "title"},
            {"type": "", "kind": "type"},
            {"type": w["paper"], "kind": "field", "key": "title", "values": "대외비"},
        ]

    odd = _upload(client, admin, _repack(data, manifest=broken))
    assert odd["status"] == "done", odd
    gaps = odd["result"]["missing_restrictions"]
    assert [(one["type"], one["kind"], one["key"], one["values"]) for one in gaps] == [
        (w["paper"], "field", "title", [])
    ], gaps
    echoed = [one for one in odd["result"]["warnings"] if one.startswith("내보낸 인스턴스: ")]
    assert echoed[0] == "내보낸 인스턴스: 좋은 말", echoed
    assert len(echoed) == 2 and len(echoed[1]) <= len("내보낸 인스턴스: ") + 2_000, echoed


def _cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "migration_cli", BACKEND / "scripts" / "migration.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_서버_명령은_이_설치에_없는_열람_제한이_있으면_확인_없이_적용하지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """큰 꾸러미(새 서버로 전부)는 대개 서버의 `scripts/migration.py` 로 옮긴다 — 화면의 확인
    창과 같은 확인을 `--accept-missing-restrictions` 로 받는다."""
    w = _limited_world(client, admin, db)
    _, data = _export(client, admin, w["group"])
    gone = client.delete(
        f"/api/ontology/view-restrictions/{w['rule_field']}", headers=admin.headers
    )
    assert gone.status_code == 204, gone.text
    path = tmp_path / "pkg.zip"
    path.write_bytes(data)
    cli = _cli()
    args = argparse.Namespace(
        file=str(path),
        apply=True,
        map=None,
        actor=admin.email,
        accept_missing_restrictions=False,
    )

    assert cli.import_(args) == 1
    said = capsys.readouterr()
    assert "이 설치에 없는 열람 제한 1개가 있어 적용하지 않습니다" in said.err, said.err
    assert "--accept-missing-restrictions" in said.err
    # 계획을 찍는다(무엇이 열리는지) — 적용 결과(`applied`)는 없다.
    printed = json.loads(said.out)
    assert "applied" not in printed, printed
    assert [one["kind"] for one in printed["missing_restrictions"]] == ["field"], printed

    args.accept_missing_restrictions = True
    assert cli.import_(args) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["applied"] is True, done
    assert any("이 설치에 없는 열람 제한 1개" in one for one in done["warnings"]), done


# --- 담지 않는 것을 그리는 문서 · 장표 · 저장한 분석(J5) ----------------------------------


def _metric(client: TestClient, admin: Signed, source: str) -> str:
    made = client.post(
        "/api/metrics",
        params={"recompute": False},
        json={
            "slug": _uniq("mlo"),
            "label": "논문 수",
            "source_type_slug": source,
            "spec": {"measure": "count"},
        },
        headers=admin.headers,
    )
    assert made.status_code == 201, made.text
    return str(made.json()["metric"]["slug"])


def test_담지_않는_것을_그리는_문서와_저장한_분석을_말한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    carried = _metric(client, admin, w["paper"])
    elsewhere = _uniq("nope")
    body = (
        w["body"] + "\n![대책 효과](analysis:claims/a1)\n\n![이번 주 미결](view:claim/v1)\n\n"
        f"![추이](metric:{carried}?split=title)\n\n![남의 지표](metric:{elsewhere})\n"
    )
    written = client.put(
        f"/api/objects/{w['paper']}/{w['paper_id']}/documents/body",
        json={"body": body, "base_revision": 1},
        headers=admin.headers,
    )
    assert written.status_code == 200, written.text
    owner = db.scalar(select(User.id).where(User.email == admin.email))
    metric = db.scalar(select(MetricDef).where(MetricDef.slug == carried))
    assert owner is not None and metric is not None
    db.add(
        MetricSavedAnalysis(
            metric_id=metric.id, owner_id=owner, name="대책 효과", recipe="pareto", params={}
        )
    )
    db.commit()

    result, data = _export(client, admin, w["group"])
    warnings = result["warnings"]
    assert any(
        one.startswith("문서 1개에 뷰 · 저장한 분석 그림이 있습니다") for one in warnings
    ), warnings
    # 지표 정의를 담지 않았다 — 두 지표 모두 받는 쪽에 없을 수 있다.
    metric_note = next(one for one in warnings if "지표 그림이 꾸러미에 없는 지표" in one)
    assert metric_note.startswith("문서 1개의"), metric_note
    assert carried in metric_note and elsewhere in metric_note, metric_note
    assert any(one.startswith("저장한 분석 1개와 그 남긴 결과는") for one in warnings), (
        warnings
    )
    # 받는 쪽 계획에도 같은 말이 「내보낸 인스턴스」 의 말로 선다.
    plan = _upload(client, admin, data)
    assert any(
        one.startswith("내보낸 인스턴스: 문서 1개에 뷰 · 저장한 분석 그림")
        for one in plan["result"]["warnings"]
    ), plan["result"]["warnings"]

    # 지표 정의를 담으면 꾸러미 타입의 지표는 그린다 — 남은 것은 꾸러미 밖의 지표뿐.
    with_metrics, _ = _export(client, admin, w["group"], extras=["metrics"])
    metric_note = next(
        one for one in with_metrics["warnings"] if "지표 그림이 꾸러미에 없는 지표" in one
    )
    assert f"없는 지표({elsewhere})" in metric_note, metric_note


def test_장표_틀의_지표_그림_영역이_담지_않은_지표를_그리면_말한다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    w = _world(client, admin, db)
    slug = _metric(client, admin, w["paper"])
    template = client.post(
        "/api/slides/templates",
        json={
            "name": _uniq("지표 틀"),
            "subject_type_slug": w["paper"],
            "rows": 1,
            "cols": 1,
            "areas": [
                {
                    "key": "trend",
                    "title": "추이",
                    "row": 0,
                    "col": 0,
                    "kind": "metric",
                    "metric_slug": slug,
                }
            ],
        },
        headers=admin.headers,
    )
    assert template.status_code == 201, template.text

    slides_only, _ = _export(client, admin, w["group"], extras=["slides"])
    assert any(
        one.startswith(f"장표 틀의 지표 그림 영역이 꾸러미에 없는 지표({slug})")
        for one in slides_only["warnings"]
    ), slides_only["warnings"]
    both, _ = _export(client, admin, w["group"], extras=["slides", "metrics"])
    assert not [one for one in both["warnings"] if "장표 틀의 지표 그림 영역" in one], both


def test_그림_찾기는_대괄호가_이어진_긴_본문에서도_길이에_비례한다() -> None:
    """캡션이 대괄호에서 멈춘다 — `![` 가 이어진 본문에서 제곱으로 느려지지 않는다(C2 ·
    docpush 의 ⚠️ 와 같은 자리)."""
    figures = exporter.Figures()
    started = time.perf_counter()
    figures.scan("![" * 200_000 + "a](photo:x)")
    figures.scan("![" + "a" * 400_000)
    figures.scan("![a](" + " " * 400_000)
    figures.scan("![a](" * 100_000)
    assert time.perf_counter() - started < 2.0
    assert figures.embed_documents == 0 and figures.metric_documents == 0
    # 그림 줄은 그대로 찾는다 — 한 문서에 여럿이어도 문서 하나로 센다.
    figures.scan("![" * 50_000 + "](view:claim/v1) ![주간](analysis:claims/a1)")
    figures.scan("![추이]( <metric:%EC%A7%80%ED%91%9C?split=a>)")
    assert figures.embed_documents == 1 and figures.metric_documents == 1
    assert dict(figures.missing_metrics) == {"지표": 1}
