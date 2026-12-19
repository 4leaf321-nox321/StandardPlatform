"""뜻으로 찾기(ADR 0052) — 켠 타입을 뜻의 자리로 바꿔 두고, 검색이 뜻이 가까운 것을 더한다.

진짜 Ollama 에 닿지 않는다(`conftest._no_real_ollama`) — 여기서 가짜를 끼운다. 가짜는 「같은
뜻의 말」 묶음(배터리 = battery = 전지 …)마다 한 방향을 주고, 글마다 제 방향을 조금 더한다 —
그러면 낱말이 달라도 뜻이 같은 것끼리 유사도 약 0.92, 상관없는 것은 0 이라 기준(0.45) 아래다.

pgvector 는 시험 DB 에 진짜로 있다 — 거리 계산 · HNSW 색인은 진짜다.
"""

from __future__ import annotations

import json
import math
import uuid
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.jobs.models import Job
from app.modules.ontology.models import ObjectType, ViewRestriction
from app.modules.semantic import services
from app.modules.semantic.models import ObjectEmbedding, SemanticMark, SemanticTarget
from app.modules.workspaces.models import Workspace
from app.shared import embedding, rerank, vectors
from app.shared.errors import code
from tests.api.conftest import Signed, work_until
from tests.api.test_ontology import _make_object, _make_property, _make_type

#: 같은 뜻의 말 묶음 — 묶음마다 한 방향.
CONCEPTS = (
    ("배터리", "battery", "전지"),
    ("커버", "cover", "덮개"),
    ("침수", "물에 빠짐"),
)


def _vector(text: str) -> list[float]:
    at = [0.0] * vectors.DIM
    for dim, words in enumerate(CONCEPTS):
        if any(word in text for word in words):
            at[dim] = 1.0
    # 글마다 제 방향 하나 — 묶음이 안 맞는 글끼리는 서로 멀고(0), 묶음이 같으면 약 0.92 다.
    at[len(CONCEPTS) + zlib.crc32(text.encode()) % (vectors.DIM - len(CONCEPTS))] = 0.3
    size = math.sqrt(sum(one * one for one in at))
    return [one / size for one in at]


@pytest.fixture
def ollama() -> Iterator[list[list[str]]]:
    """가짜 Ollama — 받은 글 묶음을 차례로 모은다."""
    asked: list[list[str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/show"):  # 관리 화면의 준비 확인
            return httpx.Response(
                200, json={"model_info": {"bert.embedding_length": vectors.DIM}}
            )
        body = json.loads(request.content or b"{}")
        texts = list(body.get("input") or [])
        asked.append(texts)
        return httpx.Response(200, json={"embeddings": [_vector(one) for one in texts]})

    embedding.transport = httpx.MockTransport(handle)
    yield asked
    embedding.transport = None


@pytest.fixture(autouse=True)
def _clean(db: Session) -> Iterator[None]:
    """켠 타입 · 자리 · 계산 작업은 설치에 하나뿐이다 — 앞뒤 시험과 섞이지 않게 비운다."""

    def wipe() -> None:
        db.execute(delete(ObjectEmbedding))
        # 맞춰 본 때도 — 남기면 대상이 없는 타입의 줄(「지울 자리」)이 되어 뒤 시험의 타이머가
        # 할 일이 있다고 본다(같은 작업자에서 다른 시험 뒤에 돌 때 떨어졌다, 2026-11-17).
        db.execute(delete(SemanticMark))
        db.execute(delete(SemanticTarget))
        db.execute(delete(Job).where(Job.kind == services.SYNC_KIND))
        db.commit()

    wipe()
    yield
    wipe()


def _put(
    client: TestClient, who: Signed, targets: list[str] | dict[str, list[str] | None]
) -> Any:
    """대상 통째로 — 목록이면 칸은 자동, 사전이면 타입마다 고른 칸."""
    chosen = targets if isinstance(targets, dict) else dict.fromkeys(targets)
    body = {
        "targets": [{"type_slug": slug, "fields": fields} for slug, fields in chosen.items()]
    }
    return client.put("/api/semantic/targets", json=body, headers=who.headers)


def _sync_now(db: Session) -> None:
    job = db.scalar(
        select(Job)
        .where(Job.kind == services.SYNC_KIND, Job.status == "queued")
        .order_by(Job.created_at.desc())
    )
    assert job is not None, "계산이 들어가지 않았습니다"
    work_until(db, job.id)
    db.expire_all()
    finished = db.get(Job, job.id)
    assert finished is not None and finished.status == "done", finished and finished.error


def _find(client: TestClient, who: Signed, q: str, **params: Any) -> dict[str, Any]:
    got = client.get("/api/search", params={"q": q, **params}, headers=who.headers)
    assert got.status_code == 200, got.text
    return dict(got.json())


def test_시스템_관리자만_본다(client: TestClient, member: Signed) -> None:
    assert client.get("/api/semantic", headers=member.headers).status_code == 403
    assert _put(client, member, []).status_code == 403


def test_기록은_칸을_골라야_대상이_된다(client: TestClient, admin: Signed) -> None:
    """기록은 수십만 건이라 전부(자동)는 서버가 감당하지 못한다 — 칸을 고른다(ADR 0054).

    고를 수 있는 것은 글 · 여러 줄 글 · 선택 · 참조 · 문서와 이름."""
    log_type = _make_type(client, admin, label="시장 서비스", usage="log")
    _make_property(
        client, admin, log_type, key="symptom", label="고객 증상", data_type="text_long"
    )
    _make_property(client, admin, log_type, key="cost", label="비용", data_type="number")

    refused = _put(client, admin, [log_type])
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == code("SEMANTIC", 4)
    assert "칸을 선택합니다" in refused.json()["error"]["message"]
    wrong = _put(client, admin, {log_type: ["cost", "nothing"]})
    assert wrong.json()["error"]["code"] == code("SEMANTIC", 5)
    assert wrong.json()["error"]["details"]["fields"] == ["cost", "nothing"]
    missing = _put(client, admin, ["없는_타입"])
    assert missing.json()["error"]["code"] == code("SEMANTIC", 1)

    shown = client.get("/api/semantic", headers=admin.headers).json()
    row = next(one for one in shown["types"] if one["type_slug"] == log_type)
    assert row["enabled"] is False and row["why_not"] is None
    assert [one["key"] for one in row["options"]] == ["symptom"]  # 숫자는 고를 수 없다

    ok = _put(client, admin, {log_type: ["symptom", "label"]})
    assert ok.status_code == 200, ok.text
    row = next(one for one in ok.json()["types"] if one["type_slug"] == log_type)
    assert (row["enabled"], row["fields"]) == (True, ["symptom", "label"])


def test_켜면_계산이_들어가고_기본_글을_뜻으로_바꿔_담는다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    model = _make_type(client, admin, label="모델")
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="family", label="부품군", data_type="enum",
                   enum_options=["전원", "외관"])  # fmt: skip
    _make_property(client, admin, part, key="price", label="단가", data_type="number")
    _make_property(client, admin, part, key="model", label="모델", data_type="object_ref",
                   ref_type_slug=model)  # fmt: skip
    n9 = _make_object(client, admin, model, label="N9")
    made = _make_object(
        client,
        admin,
        part,
        label="N9 전지 팩",
        description="교체용",
        properties={"family": "전원", "price": 12000, "model": n9["id"]},
    )
    client.put(
        f"/api/objects/{part}/{made['id']}/aliases",
        json={"aliases": ["배터리 팩"]},
        headers=admin.headers,
    )

    put = _put(client, admin, [part, model])
    assert put.status_code == 200, put.text
    assert {one["type_slug"] for one in put.json()["types"] if one["enabled"]} == {part, model}
    _sync_now(db)

    sent = [text for batch in ollama for text in batch]
    body = next(one for one in sent if "N9 전지 팩" in one)
    # 타입 이름 · 이름 · 다른 이름 · 설명 · 선택 칸 · 참조 칸이 가리키는 것의 이름 — 숫자는
    # 뺀다.
    assert body.startswith("부품: N9 전지 팩")
    for piece in ("다른 이름: 배터리 팩", "교체용", "부품군: 전원", "모델: N9"):
        assert piece in body, body
    assert "12000" not in body and "단가" not in body

    stored = db.scalar(select(ObjectEmbedding).where(ObjectEmbedding.object_id == made["id"]))
    assert stored is not None and stored.model == get_settings().embedding_model
    assert len(stored.embedding) == vectors.DIM

    shown = client.get("/api/semantic", headers=admin.headers).json()
    row = next(one for one in shown["types"] if one["type_slug"] == part)
    assert (row["objects"], row["synced"], row["pieces"], row["pending"]) == (1, 1, 1, 0)
    assert row["estimate_bytes"] == services.KB_PER_OBJECT * 1024
    assert shown["job"]["status"] == "done"


def test_바뀐_것만_다시_바꾸고_끄면_자리를_지운다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    part = _make_type(client, admin, label="부품")
    one = _make_object(client, admin, part, label="볼트")
    _make_object(client, admin, part, label="너트")
    _put(client, admin, [part])
    _sync_now(db)
    assert sum(len(batch) for batch in ollama) == 2

    # 아무것도 안 바뀌었으면 Ollama 를 부르지 않는다 — 전부를 해시로 맞춰 봐도.
    ollama.clear()
    client.post("/api/semantic/sync", headers=admin.headers)
    _sync_now(db)
    assert ollama == []
    assert services.needs_work(db) is False

    # 이름을 고치면 그것 하나만.
    client.patch(f"/api/objects/{part}/{one['id']}", json={"label": "육각 볼트"},
                 headers=admin.headers)  # fmt: skip
    assert services.needs_work(db) is True
    services.enqueue(db, full=False, reason="test", user=None)
    db.commit()
    _sync_now(db)
    assert [text for batch in ollama for text in batch] == ["부품: 육각 볼트"]

    # 끄면 그 타입의 자리가 지워진다.
    _put(client, admin, [])
    _sync_now(db)
    assert db.scalar(select(func.count()).select_from(ObjectEmbedding)) == 0


def test_통합_검색이_글자가_달라도_뜻이_가까운_것을_더한다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    battery = _make_object(client, admin, part, label=f"{tag} 배터리")
    cover = _make_object(client, admin, part, label=f"{tag} 후면 커버")
    _make_object(client, admin, part, label=f"{tag} 볼트")
    _put(client, admin, [part])
    _sync_now(db)

    found = _find(client, admin, "battery", meaning="true")
    assert found["meaning_state"] == "ready"
    assert found["meaning_narrowed"] is False  # 작은 설치는 색인이 모자랄 일이 없다
    assert [one["id"] for one in found["meaning"]] == [battery["id"]]
    assert found["meaning"][0]["similarity"] > 0.9
    assert found["meaning"][0]["type_label"] == "부품"

    # 글자로 이미 찾은 것은 뜻 쪽에 또 세우지 않는다.
    both = _find(client, admin, f"{tag} 후면 커버", meaning="true")
    assert [one["id"] for one in both["items"]] == [cover["id"]]
    assert cover["id"] not in [one["id"] for one in both["meaning"]]

    # 상관없는 말 — 기준(0.45) 아래는 안 낸다.
    assert _find(client, admin, "날씨", meaning="true")["meaning"] == []
    # 묻지 않으면 뜻으로 바꾸지 않는다(별칭 후보 창 같은 다른 부르는 곳).
    asked = len(ollama)
    plain = _find(client, admin, "battery")
    assert (plain["meaning"], plain["meaning_state"]) == ([], "")
    assert len(ollama) == asked


def test_작은_범위는_정확히_재고_못_채운_채_끝나면_덜_나왔다고_알린다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pgvector 0.6 의 HNSW 는 가까운 조각 `EF_SEARCH` 개를 먼저 받고 그 뒤에 타입 · 부서로
    거른다. 그래서 고른 범위가 작으면 정확히 재고(`EXACT_MAX`), 큰 범위에서 못 채운 채 끝나면
    빈 줄을 「뜻으로도 없다」 로 읽지 않게 알린다(ADR 0052 「추가」)."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    pack = _make_type(client, admin, label="포장")
    bundle = _make_type(client, admin, label="묶음")
    for n in range(4):
        _make_object(client, admin, part, label=f"{tag} 배터리 {n}")
    # 두 뜻이 섞여 「battery」 와 덜 가깝다(약 0.66) — 그래도 기준(0.45) 안이다.
    box = _make_object(client, admin, pack, label=f"{tag} 배터리 커버 상자")
    for _ in range(3):  # 글이 똑같다 — 같은 자리를 옮겨 쓴다
        _make_object(client, admin, bundle, label=f"{tag} 배터리 묶음")
    _put(client, admin, [part, pack, bundle])
    _sync_now(db)

    user = db.scalar(select(User).where(User.email == admin.email))
    ids = dict(db.execute(select(ObjectType.slug, ObjectType.id)).tuples().all())
    assert user is not None
    monkeypatch.setattr(services, "EF_SEARCH", 2)  # 받는 수를 작게 — 운영의 400 을 흉내 낸다

    # 1) 작은 범위는 정확히 잰다 — 받는 수가 2 라도 좁힌 타입의 것이 온다.
    state, near, narrowed, _ = services.nearest(db, user, "battery", among={ids[pack]})
    assert (state, [str(one.row.id) for one in near], narrowed) == (
        "ready",
        [box["id"]],
        False,
    )

    # 2) 큰 범위는 색인으로 받는다(여기서는 `EXACT_MAX` 를 0 으로) — 가까운 두 조각이 다른
    # 타입이라 걸러지면 빈 줄인데, 「뜻으로도 없다」 가 아니다. 작은 표에서는 Postgres 가 색인
    # 대신 전부 읽고 정렬하므로 색인 순서로 훑게 한다.
    monkeypatch.setattr(services, "EXACT_MAX", 0)
    monkeypatch.setattr(services, "EF_SEARCH_WIDE", 2)  # 넓혀도 모자라게
    db.execute(text("SET LOCAL enable_seqscan = off"))
    db.execute(text("SET LOCAL enable_sort = off"))
    assert services.nearest(db, user, "battery", among={ids[pack]})[:3] == ("ready", [], True)

    # 2-1) 덜 나왔으면 넓혀 한 번 더 묻는다(ADR 0119) — 넓힌 수 안에 들면 걸러진 뒤에도 온다.
    monkeypatch.setattr(services, "EF_SEARCH_WIDE", 50)
    state, near, narrowed, _ = services.nearest(db, user, "battery", among={ids[pack]})
    assert (state, [str(one.row.id) for one in near]) == ("ready", [box["id"]])

    # 2-2) 넓혀 묻기는 첫 질의와 합쳐 시간 상한 안이다 — 남은 시간이 모자라면 묻지 않고 첫
    # 줄(빈 줄 · 덜 나왔다)을 그대로 낸다.
    monkeypatch.setattr(services, "WIDEN_MIN_SECONDS", services.NEAR_SECONDS + 1)
    assert services.nearest(db, user, "battery", among={ids[pack]})[:3] == ("ready", [], True)
    monkeypatch.setattr(services, "WIDEN_MIN_SECONDS", 0.2)
    monkeypatch.setattr(services, "EXACT_MAX", 10_000)

    # 3) 받은 줄이 끝까지 기준 안인데 낼 수를 못 채웠다 — 더 있을 수 있다. 다 찼으면 아니다
    # (안 본 것은 받은 어느 것보다 멀다).
    state, near, narrowed, _ = services.nearest(db, user, "battery", among={ids[part]})
    assert len(near) == 2 and narrowed is True
    assert services.nearest(db, user, "battery", among={ids[part]}, limit=1)[2] is False

    # 4) 같은 글이 받는 수를 채웠다 — 한 줄만 섰지만 다른 가까운 글이 뒤에 있을 수 있다.
    state, near, narrowed, _ = services.nearest(db, user, "battery", among={ids[bundle]})
    assert len(near) == 1 and near[0].same == 2 and narrowed is True


def test_볼_수_없는_부서의_것은_뜻으로도_안_나온다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    ollama: list[list[str]],
    department_scope: None,
) -> None:
    other = Workspace(slug=f"other-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(other)
    db.commit()
    part = _make_type(client, admin, label="부품")
    hidden = _make_object(client, admin, part, label="남의 배터리", workspace_slug=other.slug)
    mine = _make_object(
        client, admin, part, label="우리 전지", workspace_slug=member.workspace
    )
    _put(client, admin, [part])
    _sync_now(db)

    found = _find(client, member, "battery", meaning="true")
    ids = [one["id"] for one in found["meaning"]]
    assert mine["id"] in ids and hidden["id"] not in ids


def test_Ollama_가_꺼져_있으면_검색은_글자로만_답한다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    made = _make_object(client, admin, part, label=f"{tag} 배터리 팩")
    _put(client, admin, [part])
    _sync_now(db)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("꺼짐", request=request)

    embedding.transport = httpx.MockTransport(down)
    found = _find(client, admin, f"{tag} 배터리", meaning="true")
    assert found["meaning_state"] == "unavailable"
    assert [one["id"] for one in found["items"]] == [made["id"]]


def test_켠_타입이_없거나_끔이면_뜻으로_바꾸지_않는다(
    client: TestClient,
    admin: Signed,
    ollama: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _find(client, admin, "battery", meaning="true")["meaning_state"] == "off"
    part = _make_type(client, admin, label="부품")
    _put(client, admin, [part])
    monkeypatch.setattr(get_settings(), "embedding_backend", "off")
    assert _find(client, admin, "battery", meaning="true")["meaning_state"] == "off"
    assert ollama == []


def test_계산이_실패하면_그_말이_작업에_남는다(
    client: TestClient, admin: Signed, db: Session
) -> None:
    """Ollama 에 닿지 않으면 실패로 끝난다 — 타이머는 한 시간 뒤에 다시 넣는다."""
    part = _make_type(client, admin, label="부품")
    _make_object(client, admin, part, label="볼트")
    _put(client, admin, [part])
    job = db.scalar(select(Job).where(Job.kind == services.SYNC_KIND))
    assert job is not None
    work_until(db, job.id)
    db.refresh(job)
    assert job.status == "failed"
    assert "Ollama 에 닿지 않습니다" in (job.error or "")

    assert services.schedule(db) is None
    later = datetime.now(UTC) + services.RETRY_AFTER + timedelta(minutes=1)
    assert services.schedule(db, now=later) == "full"


def test_타이머는_차례가_되면_넣고_돌거나_기다리면_안_넣는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert services.schedule(db) is None  # 켠 타입도, 지울 자리도 없다
    part = _make_type(client, admin, label="부품")
    _make_object(client, admin, part, label="볼트")
    db.add(SemanticTarget(type_id=db.scalar(_type_id(part))))
    db.commit()
    assert services.schedule(db) == "full"  # 처음 — 전부
    assert services.schedule(db) is None  # 이미 기다린다
    _sync_now(db)
    assert services.schedule(db) is None  # 방금 맞췄고 바뀐 것이 없다

    _make_object(client, admin, part, label="너트")
    assert services.schedule(db) == "changed"
    _sync_now(db)
    tomorrow = datetime.now(UTC) + services.FULL_EVERY + timedelta(minutes=1)
    assert services.schedule(db, now=tomorrow) == "full"  # 하루 한 번은 전부를 해시로
    _sync_now(db)

    monkeypatch.setattr(get_settings(), "embedding_backend", "off")
    assert services.schedule(db, now=tomorrow + services.FULL_EVERY) is None


def test_바뀐_것만의_성공은_하루_한_번의_전부를_미루지_않는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
) -> None:
    """「전부」 의 차례를 **아무 계산이나** 마지막으로 성공한 때로 셌다 — 하루에 한 번만
    고쳐도 「바뀐 것만」 이 시계를 다시 돌려, 바쁜 설치에서는 하루 한 번의 「전부」(놓친 줄 ·
    모델 바뀜을 해시로 다시 보기)가 영영 차례가 안 됐다."""
    part = _make_type(client, admin, label="부품")
    _make_object(client, admin, part, label="볼트")
    db.add(SemanticTarget(type_id=db.scalar(_type_id(part))))
    db.commit()
    assert services.schedule(db) == "full"
    _sync_now(db)
    _make_object(client, admin, part, label="너트")
    assert services.schedule(db) == "changed"
    _sync_now(db)

    # 「전부」 는 25시간 전, 「바뀐 것만」 은 한 시간 전에 끝났다.
    now = datetime.now(UTC)
    for full, ago in ((True, timedelta(hours=25)), (False, timedelta(hours=1))):
        db.execute(
            update(Job)
            .where(Job.kind == services.SYNC_KIND, Job.params.contains({"full": full}))
            .values(created_at=now - ago, finished_at=now - ago)
        )
    db.commit()
    assert services.schedule(db, now=now) == "full"


def _type_id(slug: str) -> Any:
    from app.modules.ontology.models import ObjectType

    return select(ObjectType.id).where(ObjectType.slug == slug)


# --- 조각 — 기록의 고른 칸 · 문서의 절(ADR 0054) ---------------------------------------------


def test_절은_제목으로_나뉘고_id_는_화면과_같다() -> None:
    """제목 id 는 화면(`MarkdownView` 의 `slugOf`)과 같은 규칙 — 찾은 줄이 그 절로 바로 간다.
    코드 울타리 안의 「#」 은 제목이 아니고, 같은 제목이 또 나오면 「-2」."""
    body = (
        "머리말\n\n# 힌지 **내구** 백서\n\n## 1. 개요\n\n개요 글\n\n```\n# 코드\n```\n\n"
        "## 3.1 모서리 [찍힘](/o/x/y)\n\n찍힘 글\n\n#### 작은 제목\n\n그대로\n\n"
        "## 1. 개요\n\n또"
    )
    found = services.sections(body)
    assert [(one.heading, one.anchor) for one in found] == [
        ("", ""),
        ("힌지 내구 백서 › 1. 개요", "1-개요"),
        ("힌지 내구 백서 › 3.1 모서리 찍힘", "3-1-모서리-찍힘"),
        ("힌지 내구 백서 › 1. 개요", "1-개요-2"),
    ]
    assert "# 코드" in found[1].text  # 울타리 안은 글이다
    assert "#### 작은 제목" in found[2].text  # h4 는 절을 나누지 않는다
    assert services.slug_of("snake_case Ⅱ") == "snake-case-ⅱ"

    long = "## 긴 절\n\n" + "\n\n".join("가" * 600 for _ in range(4))
    chunks = services.sections(long)[0].text
    assert len(services._chunks(chunks)) == 2  # 1,500자 안으로 문단을 모은다


def test_기록은_고른_칸만_문서는_절마다_조각이_된다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    log_type = _make_type(client, admin, label="서비스 건", usage="log")
    for key, label, kind in (
        ("symptom", "고객 증상", "text_long"),
        ("memo", "메모", "text"),
        ("report", "보고서", "document"),
    ):
        _make_property(client, admin, log_type, key=key, label=label, data_type=kind)
    one = _make_object(
        client,
        admin,
        log_type,
        label="SR-1",
        properties={"symptom": "전지가 부풀었어요", "memo": "x"},
    )
    blank = _make_object(client, admin, log_type, label="SR-2", properties={"memo": "y"})
    client.put(
        f"/api/objects/{log_type}/{one['id']}/documents/report",
        json={"body": "# 분석\n\n## 원인\n\n셀 팽창", "base_revision": 0},
        headers=admin.headers,
    )
    _put(client, admin, {log_type: ["symptom", "report"]})
    _sync_now(db)

    sent = [text for batch in ollama for text in batch]
    # 고른 칸만 — 이름(SR-1) · 메모는 안 든다.
    assert "서비스 건 · 고객 증상: 전지가 부풀었어요" in sent
    assert not any("SR-2" in text or "메모" in text for text in sent)
    pieces = {
        (row.part, row.heading, row.anchor)
        for row in db.scalars(
            select(ObjectEmbedding).where(ObjectEmbedding.object_id == one["id"])
        )
    }
    assert pieces == {("", "", ""), ("doc:report:0", "분석 › 원인", "원인")}
    # 고른 칸이 빈 기록은 조각이 없어도 맞춰 본 것이다 — 5분마다 다시 보지 않는다.
    assert db.scalar(select(func.count()).where(ObjectEmbedding.object_id == blank["id"])) == 0
    assert services.needs_work(db) is False

    # 칸을 바꾸면 그 타입을 전부 다시 맞춘다.
    _put(client, admin, {log_type: ["memo"]})
    assert services.needs_work(db) is True


def test_같은_글은_다시_바꾸지_않고_검색에는_하나만_선다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    tag = uuid.uuid4().hex[:6]
    log_type = _make_type(client, admin, label="서비스 건", usage="log")
    _make_property(client, admin, log_type, key="symptom", label="고객 증상", data_type="text")
    for number in range(3):
        _make_object(
            client,
            admin,
            log_type,
            label=f"{tag}-{number}",
            properties={"symptom": "배터리 부풂"},
        )
    _put(client, admin, {log_type: ["symptom"]})
    _sync_now(db)
    assert sum(len(batch) for batch in ollama) == 1  # 같은 글 셋 — 한 번만 바꾼다

    found = _find(client, admin, "battery", meaning="true", type=log_type)
    assert len(found["meaning"]) == 1 and found["meaning"][0]["same"] == 2


def test_검색은_문서의_절을_가리킨다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    paper = _make_type(client, admin, label="백서")
    _make_property(client, admin, paper, key="body", label="본문", data_type="document")
    made = _make_object(client, admin, paper, label="내구 백서")
    client.put(
        f"/api/objects/{paper}/{made['id']}/documents/body",
        json={
            "body": "## 시험\n\n볼트 조임\n\n## 3.2 덮개 내구\n\n덮개가 갈라짐",
            "base_revision": 0,
        },
        headers=admin.headers,
    )
    _put(client, admin, [paper])
    _sync_now(db)
    found = _find(client, admin, "cover", meaning="true", type=paper)
    assert [(one["id"], one["section"], one["anchor"]) for one in found["meaning"]] == [
        (made["id"], "3.2 덮개 내구", "3-2-덮개-내구")
    ]


# --- 리랭크(ADR 0072) — 질문과 찾은 글을 함께 읽고 관련도로 다시 고른다
# ---------------------------------------------------------------------------------------


@pytest.fixture
def reranker() -> Iterator[dict[str, Any]]:
    """가짜 리랭커(llama.cpp `/v1/rerank`) — 받은 질문 · 글을 모으고, `rules`(글에 든 말 → 날
    점수)로 답한다. 맞는 말이 없으면 -9(시그모이드 0.0001). llama.cpp 처럼 날 점수(로짓)를
    준다."""
    seen: dict[str, Any] = {"asked": [], "rules": {}}

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen["asked"].append(body)
        results = []
        for index, doc in enumerate(body["documents"]):
            raw = max(
                (value for word, value in seen["rules"].items() if word in doc), default=-9.0
            )
            results.append({"index": index, "relevance_score": raw})
        return httpx.Response(200, json={"results": results})

    rerank.transport = httpx.MockTransport(handle)
    rerank.resume()
    yield seen
    rerank.transport = None
    rerank.resume()


def test_리랭커가_관계없는_것은_빼고_관련도_차례로_낸다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    reranker: dict[str, Any],
) -> None:
    """거리로는 가까워도(같은 「배터리」 묶음 · 섞인 글 0.66) 리랭커가 답이 아니라고 하면 안
    낸다 — 운영에서 「회의실 예약」 이 CAE 백서의 「라이선스 예약」 에 걸린 꼴. 차례는 거리가
    아니라 관련도다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    pack = _make_object(client, admin, part, label=f"{tag} 배터리 팩")
    terminal = _make_object(client, admin, part, label=f"{tag} 배터리 단자")
    _make_object(client, admin, part, label=f"{tag} 배터리 커버 상자")  # 두 뜻이 섞였다
    _put(client, admin, [part])
    _sync_now(db)
    # 「단자」 가 더 답이다 — 거리로는 셋이 비슷하다.
    reranker["rules"] = {"단자": 4.0, "팩": 1.0, "상자": -6.0}

    found = _find(client, admin, "battery", meaning="true")
    assert found["meaning_rerank"] == "ready"
    assert [one["id"] for one in found["meaning"]] == [terminal["id"], pack["id"]]
    assert found["meaning"][0]["relevance"] == pytest.approx(0.982, abs=0.001)
    assert found["meaning"][1]["relevance"] == pytest.approx(0.731, abs=0.001)
    # 리랭커는 질문과 조각의 글 그대로를 읽는다(뜻의 자리를 맞출 때와 같은 글).
    asked = reranker["asked"][-1]
    assert asked["query"] == "battery" and asked["model"] == "bge-reranker-v2-m3"
    assert f"부품: {tag} 배터리 단자" in asked["documents"]

    # 아무것도 답이 아니면 빈 줄 — 「뜻으로 관련 있는 것이 없다」.
    reranker["rules"] = {}
    empty = _find(client, admin, "battery", meaning="true")
    assert (empty["meaning"], empty["meaning_rerank"]) == ([], "ready")


def test_리랭커는_기준_근처의_것도_후보로_읽는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    reranker: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """후보의 바닥(`CANDIDATE_FLOOR`)이 거리 기준보다 낮다 — 기준을 조금 밑도는 맞는 짝을
    리랭커가 건진다. 거리로만 고르면 안 나온다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    mixed = _make_object(client, admin, part, label=f"{tag} 배터리 커버 상자")  # 약 0.66
    _put(client, admin, [part])
    _sync_now(db)
    monkeypatch.setattr(services, "MIN_SIMILARITY", 0.8)  # 거리 기준을 넘지 못하게
    monkeypatch.setattr(services, "CANDIDATE_FLOOR", 0.5)
    reranker["rules"] = {"상자": 3.0}
    found = _find(client, admin, "battery", meaning="true")
    assert [one["id"] for one in found["meaning"]] == [mixed["id"]]

    monkeypatch.setattr(get_settings(), "rerank_backend", "off")
    plain = _find(client, admin, "battery", meaning="true")
    assert (plain["meaning"], plain["meaning_rerank"]) == ([], "off")


def test_리랭커가_문서의_절을_그_글_그대로_읽는다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    reranker: dict[str, Any],
) -> None:
    paper = _make_type(client, admin, label="백서")
    _make_property(client, admin, paper, key="body", label="본문", data_type="document")
    made = _make_object(client, admin, paper, label="내구 백서")
    client.put(
        f"/api/objects/{paper}/{made['id']}/documents/body",
        json={
            "body": "## 시험\n\n볼트 조임\n\n## 3.2 덮개 내구\n\n덮개가 갈라짐",
            "base_revision": 0,
        },
        headers=admin.headers,
    )
    _put(client, admin, [paper])
    _sync_now(db)
    reranker["rules"] = {"갈라짐": 2.0}
    found = _find(client, admin, "cover", meaning="true", type=paper)
    assert [(one["id"], one["section"]) for one in found["meaning"]] == [
        (made["id"], "3.2 덮개 내구")
    ]
    assert "내구 백서 › 3.2 덮개 내구\n덮개가 갈라짐" in reranker["asked"][-1]["documents"]


def test_리랭커가_없으면_거리로만_고르고_잠깐은_다시_부르지_않는다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    """리랭커가 꺼졌거나 닿지 않으면(시험의 기본 — `conftest`) 그 검색은 지금처럼 거리로만
    고르고 `unavailable` 이라고 말한다. 검색은 멈추지 않는다. 한 번 실패하면 `PAUSE` 동안은
    부르지 않는다 — 꺼진 리랭커를 기다리느라 검색마다 늦어지지 않게."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    battery = _make_object(client, admin, part, label=f"{tag} 배터리")
    _put(client, admin, [part])
    _sync_now(db)
    calls: list[str] = []

    def down(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ConnectError("꺼짐", request=request)

    rerank.transport = httpx.MockTransport(down)
    found = _find(client, admin, "battery", meaning="true")
    assert found["meaning_rerank"] == "unavailable"
    assert [one["id"] for one in found["meaning"]] == [battery["id"]]
    assert found["meaning"][0]["relevance"] is None
    again = _find(client, admin, "battery", meaning="true")
    assert again["meaning_rerank"] == "unavailable" and len(calls) == 1


def test_리랭커의_점수는_시그모이드로_펴고_넣은_차례대로() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        # llama.cpp 는 관련도 차례로 준다 — 넣은 차례로 되돌린다.
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 2.0},
                    {"index": 0, "relevance_score": -12.5},
                ]
            },
        )

    rerank.transport = httpx.MockTransport(answer)
    low, high = rerank.score("q", ["a", "b"])
    assert low == pytest.approx(3.7e-6, rel=0.01) and high == pytest.approx(0.8808, abs=1e-4)
    assert rerank.score("q", []) == []


def test_서버_화면이_리랭커를_보인다(client: TestClient, admin: Signed) -> None:
    down = client.get("/api/server/status", headers=admin.headers).json()["rerank"]
    assert down["state"] == "problem" and "deploy.sh rerank" in down["problem"]

    rerank.transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"results": [{"index": 0, "relevance_score": 3.0}]}
        )
    )
    up = client.get("/api/server/status", headers=admin.headers).json()["rerank"]
    assert up["state"] == "ready" and up["model"] == "bge-reranker-v2-m3"
    assert isinstance(up["probe_ms"], int)


# --- 보는 범위(ADR 0113) ----------------------------------------------------------


def _sent_for(ollama: list[list[str]], label: str) -> str:
    """그 객체의 기본 글 — 이름으로 시작하는 줄을 집는다(타입 이름 뒤)."""
    sent = [text for batch in ollama for text in batch]
    found = [one for one in sent if f": {label}" in one.split("\n", 1)[0]]
    assert found, f"{label} 의 글이 안 갔다: {sent}"
    return found[-1]


def test_뜻의_글에는_가리키는_객체를_보는_사람이_다_보는_참조_이름만_든다(
    client: TestClient,
    admin: Signed,
    member: Signed,
    db: Session,
    ollama: list[list[str]],
    department_scope: None,
) -> None:
    """부서로 좁힌 설치 — 남의 부서 모델을 가리키는 부품의 글에 그 모델 이름이 들면, 그
    이름으로 뜻을 찾아 부품을 고를 수 있다(이름이 샌다). 같은 부서 부품의 글에는 든다(보는
    사람이 같다)."""
    other = Workspace(slug=f"other-{uuid.uuid4().hex[:8]}", name="다른 부서")
    db.add(other)
    db.commit()
    tag = uuid.uuid4().hex[:6]
    model = _make_type(client, admin, label="모델")
    part = _make_type(client, admin, label="부품")
    _make_property(client, admin, part, key="model", label="모델", data_type="object_ref",
                   ref_type_slug=model)  # fmt: skip
    secret = _make_object(
        client, admin, model, label=f"비밀모델{tag}", workspace_slug=other.slug
    )
    ours = _make_object(
        client, admin, model, label=f"우리모델{tag}", workspace_slug=member.workspace
    )
    shared = _make_object(client, admin, model, label=f"전역모델{tag}", workspace_slug=None)
    cases = {
        f"전역부품{tag}": (None, secret, False),  # 누구나 보는 부품 — 남의 모델 이름은 안 든다
        f"우리부품{tag}": (member.workspace, secret, False),
        f"남의부품{tag}": (other.slug, secret, True),  # 같은 부서끼리 — 보는 사람이 같다
        f"우리것{tag}": (member.workspace, ours, True),
        f"전역것{tag}": (None, shared, True),
    }
    for label, (workspace, target, _) in cases.items():
        _make_object(client, admin, part, label=label, workspace_slug=workspace,
                     properties={"model": target["id"]})  # fmt: skip
    _put(client, admin, [part])
    _sync_now(db)

    for label, (_, target, carried) in cases.items():
        body = _sent_for(ollama, label)
        assert (f"모델: {target['label']}" in body) is carried, body


def test_뜻의_글에_값_규칙에_걸린_참조의_이름은_누구에게나_안_든다(
    client: TestClient, admin: Signed, member: Signed, db: Session, ollama: list[list[str]]
) -> None:
    """열람 제한의 값 규칙 — 가린 모델을 가리키는 부품은 누구나 볼 수 있으니 그 글에서 뺀다. 그
    부서의 부품이어도 뺀다(부품을 보는 사람이 그 부서뿐이 아니다). 규칙이 바뀌면 「전부」 를
    넣는다."""
    from tests.api.test_view_scope import _elsewhere

    db.execute(delete(ViewRestriction))
    db.commit()
    try:
        far = _elsewhere(client, admin)
        tag = uuid.uuid4().hex[:6]
        model = _make_type(client, admin, label="모델")
        _make_property(client, admin, model, key="level", label="보안등급", data_type="enum",
                       enum_options=["공개", "대외비"])  # fmt: skip
        part = _make_type(client, admin, label="부품")
        _make_property(client, admin, part, key="model", label="모델", data_type="object_ref",
                       ref_type_slug=model)  # fmt: skip
        secret = _make_object(client, admin, model, label=f"가린모델{tag}", workspace_slug=far,
                              properties={"level": "대외비"})  # fmt: skip
        open_ = _make_object(client, admin, model, label=f"열린모델{tag}", workspace_slug=far,
                             properties={"level": "공개"})  # fmt: skip
        for label, target, workspace in (
            (f"가린것을{tag}", secret, None),
            (f"그부서가{tag}", secret, far),
            (f"열린것을{tag}", open_, None),
        ):
            _make_object(client, admin, part, label=label, workspace_slug=workspace,
                         properties={"model": target["id"]})  # fmt: skip
        made = client.post(
            "/api/ontology/view-restrictions",
            json={
                "type_slug": model,
                "kind": "row",
                "key": "level",
                "values": ["대외비"],
                "workspaces": [far],
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        _put(client, admin, [part])
        _sync_now(db)
        assert f"모델: 가린모델{tag}" not in _sent_for(ollama, f"가린것을{tag}")
        assert f"모델: 가린모델{tag}" not in _sent_for(ollama, f"그부서가{tag}")
        assert f"모델: 열린모델{tag}" in _sent_for(ollama, f"열린것을{tag}")

        # 대상이 있으면 타입 · 값 규칙을 만들거나 지울 때 「전부」 한 차례가 들어간다.
        rule = made.json()["id"]
        dropped = client.delete(
            f"/api/ontology/view-restrictions/{rule}", headers=admin.headers
        )
        assert dropped.status_code == 204, dropped.text
        queued = db.scalar(
            select(Job)
            .where(Job.kind == services.SYNC_KIND, Job.status == "queued")
            .order_by(Job.created_at.desc())
        )
        assert queued is not None and queued.params == {
            "full": True,
            "reason": "열람 제한(참조 이름)",
        }
    finally:
        db.execute(delete(ViewRestriction))
        db.commit()


def test_돌던_계산_중에_열람_제한이_바뀌면_버리지_않고_끝난_뒤_전부를_넣는다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    """규칙이 바뀐 때 계산이 이미 돌면 「전부」 요청을 버렸다 — 도는 차례가 이미 지난
    묶음에는 가린 칸이 하루 한 번의 「전부」 까지 남았다(2026-12-19 최종 확인). 이제 도는
    차례에 「끝나면 전부 한 번 더」 를 적고 타이머가 끝난 뒤 넣는다. 기다리는 차례는 「전부」
    로 올린다."""
    from tests.api.test_view_scope import _elsewhere

    db.execute(delete(ViewRestriction))
    db.commit()
    try:
        far = _elsewhere(client, admin)
        part = _make_type(client, admin, label="부품")
        _make_property(client, admin, part, key="memo", label="메모", data_type="text")
        _make_object(client, admin, part, label="볼트", properties={"memo": "기밀"})
        _put(client, admin, [part])
        running = db.scalar(
            select(Job).where(Job.kind == services.SYNC_KIND, Job.status == "queued")
        )
        assert running is not None
        db.execute(update(Job).where(Job.id == running.id).values(status="running"))
        db.commit()

        made = client.post(
            "/api/ontology/view-restrictions",
            json={"type_slug": part, "kind": "field", "key": "memo", "workspaces": [far]},
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        db.expire_all()
        marked = db.get(Job, running.id)
        assert marked is not None and marked.params.get("again") == "열람 제한(칸)", marked
        assert services.schedule(db) is None  # 아직 돈다

        db.execute(
            update(Job)
            .where(Job.id == running.id)
            .values(status="done", finished_at=datetime.now(UTC))
        )
        db.commit()
        assert services.schedule(db) == "full"  # 하루를 기다리지 않는다
        queued = db.scalar(
            select(Job).where(Job.kind == services.SYNC_KIND, Job.status == "queued")
        )
        assert queued is not None and queued.params == {
            "full": True,
            "reason": "열람 제한(칸)(돌던 차례 뒤에 이어서)",
        }

        # 기다리는 차례가 「바뀐 것만」 이면 「전부」 로 올린다 — 새 차례는 넣지 않는다.
        db.execute(
            update(Job)
            .where(Job.id == queued.id)
            .values(params={"full": False, "reason": "timer"})
        )
        db.commit()
        dropped = client.delete(
            f"/api/ontology/view-restrictions/{made.json()['id']}", headers=admin.headers
        )
        assert dropped.status_code == 204, dropped.text
        db.expire_all()
        waiting = db.scalars(
            select(Job).where(Job.kind == services.SYNC_KIND, Job.status == "queued")
        ).all()
        assert [one.params for one in waiting] == [
            {"full": True, "reason": "열람 제한(칸)"}
        ], waiting
    finally:
        db.execute(delete(ViewRestriction))
        db.commit()


def test_뜻으로_찾기도_값_규칙에_가려진_객체를_안_낸다(
    client: TestClient, admin: Signed, member: Signed, db: Session, ollama: list[list[str]]
) -> None:
    """찾기 길 목록(`tests/api/finders.py`)의 뜻 찾기 몫 — 부서 범위는
    `test_볼_수_없는_부서의_것은_뜻으로도_안_나온다` 가 본다."""
    from tests.api.test_view_scope import _elsewhere

    db.execute(delete(ViewRestriction))
    db.commit()
    try:
        far = _elsewhere(client, admin)
        part = _make_type(client, admin, label="부품")
        _make_property(client, admin, part, key="level", label="보안등급", data_type="enum",
                       enum_options=["공개", "대외비"])  # fmt: skip
        hidden = _make_object(client, admin, part, label="숨은 배터리", workspace_slug=far,
                              properties={"level": "대외비"})  # fmt: skip
        mine = _make_object(client, admin, part, label="우리 전지", workspace_slug=None,
                            properties={"level": "공개"})  # fmt: skip
        made = client.post(
            "/api/ontology/view-restrictions",
            json={
                "type_slug": part,
                "kind": "row",
                "key": "level",
                "values": ["대외비"],
                "workspaces": [far],
            },
            headers=admin.headers,
        )
        assert made.status_code == 201, made.text
        _put(client, admin, [part])
        _sync_now(db)

        ids = [
            one["id"] for one in _find(client, member, "battery", meaning="true")["meaning"]
        ]
        assert mine["id"] in ids and hidden["id"] not in ids
        ids = [one["id"] for one in _find(client, admin, "battery", meaning="true")["meaning"]]
        assert hidden["id"] in ids
    finally:
        db.execute(delete(ViewRestriction))
        db.commit()


# --------------------------------------------------------------------------
# 지금 모델만 · 시간 상한 · 계획(ADR 0117)
# --------------------------------------------------------------------------


def test_다른_모델의_조각은_견주지_않는다(
    client: TestClient, admin: Signed, db: Session, ollama: list[list[str]]
) -> None:
    """모델을 바꾸고 다시 계산하는 동안 옛 모델의 자리가 남는다 — 다른 모델의 자리와의 거리는
    뜻이 없어(엉뚱한 1위) 견주지 않는다. 같은 글 세기에도 안 든다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    battery = _make_object(client, admin, part, label=f"{tag} 배터리")
    old = _make_object(client, admin, part, label=f"{tag} 전지 묶음")
    _put(client, admin, [part])
    _sync_now(db)
    ids = {
        str(one["id"]) for one in _find(client, admin, "battery", meaning="true")["meaning"]
    }
    assert ids == {battery["id"], old["id"]}

    db.execute(
        update(ObjectEmbedding)
        .where(ObjectEmbedding.object_id == uuid.UUID(old["id"]))
        .values(model="옛-모델")
    )
    db.commit()
    found = _find(client, admin, "battery", meaning="true")
    assert [one["id"] for one in found["meaning"]] == [battery["id"]]


def test_뜻_찾기가_시간_상한을_넘으면_뜻_쪽만_끊고_글자_결과는_낸다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    made = _make_object(client, admin, part, label=f"{tag} 배터리 팩")
    _put(client, admin, [part])
    _sync_now(db)

    # 상한 거는 자리 자체 — 끊기면 None, 상한은 앞 값으로 돌아오고 세션은 그대로 쓴다.
    before = db.scalar(text("select current_setting('statement_timeout')"))
    monkeypatch.setattr(services, "NEAR_SECONDS", 0.05)
    assert (
        services._bounded(db, lambda: db.execute(text("select pg_sleep(0.5)")).all()) is None
    )
    assert db.scalar(text("select current_setting('statement_timeout')")) == before
    assert services._bounded(db, lambda: db.scalar(text("select 7"))) == 7
    assert db.scalar(text("select current_setting('statement_timeout')")) == before

    # 검색 — 가까운 것 질의가 끊기면 「slow」 이고 덜 나왔을 수 있다. 글자 줄은 그대로다.
    monkeypatch.setattr(services, "_bounded", lambda _db, _run: None)
    found = _find(client, admin, f"{tag} 배터리", meaning="true")
    assert (found["meaning_state"], found["meaning"], found["meaning_narrowed"]) == (
        "slow",
        [],
        True,
    )
    assert [one["id"] for one in found["items"]] == [made["id"]]


def _plan(db: Session, run: Any) -> tuple[Any, list[list[str]]]:
    """`run` 이 보낸 가까운 것 질의를 **그 문장 · 그 값 그대로** EXPLAIN 한다 — 손으로 다시 쓴
    질의를 재면 코드가 바뀌어도 시험이 모른다. 덜 나와 넓혀 다시 물었으면 질의가 둘이다."""
    from sqlalchemy import event

    sent: list[tuple[str, Any]] = []

    def grab(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_rest: Any) -> None:
        if "<=>" in statement and "ORDER BY" in statement and "LIMIT" in statement:
            sent.append((statement, parameters))

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", grab)
    try:
        out = run()
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert sent
    plans = [
        db.connection().exec_driver_sql("EXPLAIN " + statement, parameters).scalars().all()
        for statement, parameters in sent
    ]
    return out, [[str(line) for line in plan] for plan in plans]


def test_큰_범위는_HNSW_색인을_타고_작은_범위는_정확히_잰다(
    client: TestClient,
    admin: Signed,
    db: Session,
    ollama: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """계획을 시험으로 묶는다 — 큰 범위는 HNSW(ef_search 를 키워서), 작은 범위는 색인 차례를
    안 쓰는 정확 계산. 작은 표에서는 Postgres 가 어차피 전부 읽고 정렬하므로 seqscan · sort 를
    꺼 「이 문장이 색인을 쓸 수 있나」 를 본다 — 정확 계산(`+ 0`)은 그래도 못 쓴다."""
    tag = uuid.uuid4().hex[:6]
    part = _make_type(client, admin, label="부품")
    for n in range(3):
        _make_object(client, admin, part, label=f"{tag} 배터리 {n}")
    _put(client, admin, [part])
    _sync_now(db)
    user = db.scalar(select(User).where(User.email == admin.email))
    assert user is not None
    db.execute(text("SET LOCAL enable_seqscan = off"))
    db.execute(text("SET LOCAL enable_sort = off"))

    _, [small] = _plan(db, lambda: services.nearest(db, user, "battery"))
    assert not any("ix_object_embeddings_hnsw" in line for line in small), small

    # 큰 범위 — 셋뿐이라 낼 수(8)를 못 채워 넓혀 한 번 더 묻는다(ADR 0119). 둘 다 색인을 탄다.
    # 넓힌 ef 는 그 질의에서만이다.
    monkeypatch.setattr(services, "EXACT_MAX", 0)
    _, big = _plan(db, lambda: services.nearest(db, user, "battery"))
    assert len(big) == 2, big
    for plan in big:
        assert any("ix_object_embeddings_hnsw" in line for line in plan), plan
    assert db.scalar(text("SHOW hnsw.ef_search")) == str(services.EF_SEARCH)

    # 다 찼으면 넓히지 않는다 — 리랭커가 켜져 있으면 후보 수를 채우려 넓히므로 끄고 본다.
    monkeypatch.setattr(rerank, "enabled", lambda: False)
    _, once = _plan(db, lambda: services.nearest(db, user, "battery", limit=1))
    assert len(once) == 1, once
