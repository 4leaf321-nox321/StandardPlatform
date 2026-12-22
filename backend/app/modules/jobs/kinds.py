"""작업의 종류 — **이름 하나가 처리 함수 하나다.**

새 종류는 여기 `register` 한 줄이다. 라우터 · 워커 · 화면은 종류를 모른다 — `needs_file` 과
`two_step` 만 보고, 나머지는 `run(work)` 가 한다. 결과(`dict`)는 그대로 `jobs.result` 에
들어가 화면이 그린다.

일괄 입력 둘(`objects_import` · `relations_import`)은 `objects/bulk.py` 를 그대로 부른다 —
요청 경로(`import-rows`)와 **같은 규칙**이어야 「화면으로는 되는데 파일로는 안 되는」 상태가
안 생긴다. 다른 점은 행 상한(`job_max_rows`)과 진행률뿐이다.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import uuid
import zipfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.accounts.models import User
from app.modules.bundles import export as bundle_export_service
from app.modules.bundles import services as bundle_services
from app.modules.bundles import undo as bundle_undo_service
from app.modules.bundles.schemas import BundleIn
from app.modules.jobs import files
from app.modules.jobs.models import Job, JobFile
from app.modules.objects import bulk
from app.modules.objects.schemas import ImportPlanOut, ImportRowOut
from app.modules.objects.services import apply_sort, properties_of
from app.modules.ontology.models import ObjectType
from app.shared import sheets, viewlimits
from app.shared.errors import Conflict, Forbidden, NotFound, code
from app.shared.permissions import resolve_owner_workspace

log = logging.getLogger(__name__)


@dataclass
class Work:
    db: Session
    """본 트랜잭션. 처리 함수는 커밋하지 않는다 — 워커가 끝에서 한 번 한다. 스스로 커밋하는
    것(일괄 입력 적용 · 동기화 · 지표)은 그 커밋마다 워커가 걸어 둔 검사(`services.hold`)가
    「아직 이 작업을 쥐었나」 를 같은 트랜잭션에서 보고, 아니면 `Lost` 로 커밋을 막는다."""
    job: Job
    user: User | None
    """시킨 사람. 타이머가 넣은 작업(`allow_system` 인 종류)은 None — 감사 기록의 actor 가
    「타이머」 가 된다."""
    params: dict[str, Any]
    input_file: JobFile | None
    progress: Callable[[str, int, int], None]
    """(단계, 처리한 수, 전체). 취소 요청이 있으면 **여기서 `Cancelled` 가 난다** — 단계
    사이에서만 멈추는 이유다."""
    still_mine: Callable[[Session], None]
    """처리 함수가 **따로 연 트랜잭션**을 커밋하기 바로 앞에, 그 트랜잭션의 세션으로 부른다 —
    「아직 이 작업을 쥐었나」 를 그 안에서 보고 아니면 `Lost`(묶음 가져오기의 바깥 트랜잭션).
    `db` 의 커밋에는 워커가 이미 걸어 두었다."""
    output_file_id: uuid.UUID | None = None
    """결과 파일을 만들었으면 `emit` 이 여기 적는다 — 워커가 끝에 작업 행에 옮긴다."""

    def input_bytes(self) -> bytes:
        """올린 파일의 내용을 **통째로** — 표 파일(일괄 입력 · 묶음)처럼 다 읽어야 푸는 것.
        그 종류의 상한(`job_file_max_bytes`, 100MB)이 메모리의 상한이다. 큰 파일(사진 zip)은
        `open_input` 으로 흘려 읽는다."""
        assert self.input_file is not None  # needs_file — 넣을 때 · 돌릴 때 이미 봤다
        return files.read_bytes(self.input_file)

    def open_input(self) -> AbstractContextManager[BinaryIO]:
        """올린 파일을 **파일로** 연다 — DB 에 든 작은 것이든 저장소(`_jobs/`)의 큰 것이든 같은
        모양이다(`files.open_file`). zip 은 이것을 그대로 연다(통째로 메모리에 안 올린다)."""
        assert self.input_file is not None
        return files.open_file(self.input_file)

    def emit(self, *, name: str, content_type: str, data: bytes) -> JobFile:
        """결과 파일 — 사람은 `GET /api/jobs/{id}/download` 로 받는다."""
        stored = files.store(
            self.db, name=name, content_type=content_type, data=data, output=True
        )
        self.output_file_id = stored.id
        return stored

    def emit_file(self, *, name: str, content_type: str, source: Path, cap: int) -> JobFile:
        """**디스크에 이미 쓴** 결과 파일(`files.part_path` 에 흘려 쓴 것) — 수 GB 라 메모리에
        모을 수 없는 이관 꾸러미(ADR 0104). 상한은 그 종류가 정한다(`cap`)."""
        stored = files.adopt(
            self.db, name=name, content_type=content_type, source=source, cap=cap
        )
        self.output_file_id = stored.id
        return stored


@dataclass(frozen=True)
class Kind:
    name: str
    label: str
    needs_file: bool
    two_step: bool
    """계획 → 사람 확정 → 적용의 두 단계인가. 그러면 `params["apply"]` 와 지문을 쓴다."""
    run: Callable[[Work], dict[str, Any]]
    owns_workspace: bool = False
    """넣을 때 부서를 정하는 종류인가(객체 가져오기). 관계는 양끝의 것이라 부서가 없다."""
    allow_system: bool = False
    """시킨 사람 없이(타이머) 돌아도 되는 종류인가."""
    public: bool = False
    """일반 작업 API(`POST /api/jobs`)로 넣을 수 있나. **기본은 막힘** — 전용 경로가 있는
    종류(동기화 · 지표 · 묶음 · 내보내기 …)는 그 경로가 권한 · 범위를 본다. 일반 API 로 열면
    그 검사를 건너뛴다(2026-10-08 — 일반 멤버가 `bundle_export` 로 모든 부서의 객체를 받을 수
    있었다)."""
    admin_only: bool = False
    """시킨 사람이 있으면 **시스템 관리자여야** 하는 종류 — 워커가 돌리기 전에 한 번 더 본다
    (넣는 길이 몇이든)."""
    retries: bool = True
    """워커가 죽어 멎은 이 작업을 되살려 다시 돌리나(`services.recover_stale`). 워커를 죽인
    것이 그 작업 자체일 수 있는 계산(지식 그래프 지도 — 메모리를 다 써 강제 종료)은 다시 돌면
    또 죽는다. 그런 종류는 한 번에 `failed` 로 끝낸다(ADR 0049)."""
    stop_midway: bool = False
    """취소하면 **도는 질의까지** 끊나. 기본은 단계 사이(진행 보고)에서 본다 — 질의 하나가 몇십
    분인 계산은 단계 사이가 오지 않아 취소가 먹지 않았다(ADR 0049). 끊긴 질의는 롤백된다."""
    max_file_setting: str = "job_file_max_bytes"
    """올리는 파일의 상한을 읽는 **설정 이름** — 종류마다 다르다(2026-10-10). 표 파일(일괄
    입력 · 묶음)은 통째로 메모리에 올려 풀므로 100MB(`job_file_max_bytes`), 사진 zip 은 파일로
    열어 한 장씩 읽으므로 2GB(`job_photos_max_bytes`). 값은 설치가 `.env` 로 정한다."""
    apply_kind: str | None = None
    """계획의 적용을 **다른 종류의 작업으로** 넣는다(`services.make_apply`) — 비면 같은 종류에
    `apply` 를 붙인다(일괄 입력 · 묶음). 이관 꾸러미(ADR 0104)는 계획(`migration_plan`)과 적용
    (`migration_apply`)이 따로다: 적용이 사람이 고른 부서 맞춤표를 받고, 작업 목록에서 둘이
    다른 이름으로 보인다. 이것을 적은 종류는 **일반 적용 경로(`POST /api/jobs/{id}/apply`)로
    적용하지 않는다** — 전용 경로(`apply_route`)가 맞춤표 · 지문을 받아 본다."""
    apply_route: str = ""
    """적용을 받는 전용 경로 — 일반 적용 경로가 거절할 때 사람에게 알려 줄 자리."""
    max_seconds: int = 0
    """이 종류가 **이보다 오래 돌면 이상하다**고 보는 시간(초) — 넘기면 워커가 시스템
    관리자에게 작업마다 한 번 알린다(`services.notify_overruns`). 0 이면 갈래의
    기본(`max_seconds_of`). 죽이지는 않는다 — 큰 설치에서는 정말 오래 걸리는 것일 수 있다.
    설치 전체의 배율은 `job_overrun_factor` 다."""


#: 종류가 따로 적지 않았을 때의 예상 최대 소요(초) — **갈래마다**(`max_seconds_of`). 박동은
#: 살아 있는데 몇 시간째 `running` 인 작업은 「멎은 작업 복구」 가 거두지 않는다(살아 있는
#: 워커의 것은 안 빼앗는다) — 잠금을 기다리며 멈춘 질의 · 끝나지 않는 외부 읽기는 화면에서
#: 영영 「진행 중」 이었다(2026-12-05 점검). 문턱은 넉넉히 둔다: 넘긴 것은 거의 틀림없이
#: 이상한 것이어야 알림이 잡음이 안 된다.
MAX_SECONDS_HEAVY = 12 * 3600
"""다시 안 돌리는 큰 계산(`retries=False` · `stop_midway` — 지도 · 밤 그래프 계산). 밤에 돌아
아침까지 끝나는 일이다 — 열두 시간이면 멈춘 것이다."""
MAX_SECONDS_FILE = 6 * 3600
"""파일을 받거나 계획 → 적용의 두 단계인 것(일괄 입력 · 사진 · 묶음 · 키 변경 · 옮기기)."""
MAX_SECONDS_SYSTEM = 3 * 3600
"""타이머가 넣는 것(`allow_system` — 동기화 · 지표 · 눈여겨볼 것). 다음 차례가 또 들어온다."""
MAX_SECONDS_DEFAULT = 6 * 3600
"""나머지(내보내기 · 병합 · 검토함)."""


def max_seconds_of(spec: Kind) -> int:
    """그 종류의 예상 최대 소요(초) — 적은 값(`Kind.max_seconds`)이 있으면 그것, 없으면 갈래의
    기본. 설치의 배율(`job_overrun_factor`)은 부르는 쪽이 곱한다."""
    if spec.max_seconds > 0:
        return spec.max_seconds
    if not spec.retries or spec.stop_midway:
        return MAX_SECONDS_HEAVY
    if spec.needs_file or spec.two_step:
        return MAX_SECONDS_FILE
    if spec.allow_system:
        return MAX_SECONDS_SYSTEM
    return MAX_SECONDS_DEFAULT


_registry: dict[str, Kind] = {}


def register(kind: Kind) -> None:
    _registry[kind.name] = kind


def get(name: str) -> Kind | None:
    return _registry.get(name)


def names() -> list[str]:
    return sorted(_registry)


def all_kinds() -> list[Kind]:
    return [_registry[name] for name in names()]


# --- 가져오기 둘 ---------------------------------------------------------------


def fingerprint(plan: bulk.Plan) -> str:
    """계획의 지문 — 미리 본 것과 적용하는 것이 **같은 계획**인지.

    `object_id` 는 뺀다: 적용하면서 새로 만든 행에 id 가 붙어 지문이 달라지기 때문이다.
    행 번호 · 무엇이 될지 · 무엇이 바뀔지가 같으면 같은 계획이다.
    """
    body = [
        (one.row, one.action, one.label, one.key, sorted(one.changes), one.message)
        for one in plan.rows
    ]
    raw = json.dumps({"rows": body, "errors": plan.errors}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _plan_result(plan: bulk.Plan, *, applied: bool) -> dict[str, Any]:
    out = ImportPlanOut(
        applied=applied,
        rows=[
            ImportRowOut(
                row=one.row,
                action=one.action,
                label=one.label,
                key=one.key,
                object_id=one.object_id,
                changes=one.changes,
                message=one.message,
            )
            for one in plan.rows
        ],
        errors=plan.errors,
        counts=plan.counts,
    ).model_dump(mode="json")
    out["fingerprint"] = fingerprint(plan)
    return out


def _user(work: Work) -> User:
    if work.user is None:
        raise Conflict(code("JOBS", 14), "이 종류의 작업은 시킨 사람이 있어야 합니다.")
    return work.user


def _type(db: Session, slug: str) -> ObjectType:
    row = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if row is None:
        raise NotFound(code("OBJECTS", 10), f"타입을 찾을 수 없습니다: {slug}")
    return row


def _rows(work: Work) -> list[dict[str, Any]]:
    assert work.input_file is not None
    work.progress("읽기", 0, 0)
    name = work.input_file.name
    if not name.lower().endswith((".csv", ".json", ".tsv", ".txt")):
        raise Conflict(code("OBJECTS", 48), "CSV 나 JSON 파일만 받습니다.")
    return bulk.parse_file(name, work.input_bytes())


def _fingerprint_guard(work: Work) -> Callable[[bulk.Plan], None]:
    """적용 직전 — 미리 본 계획과 지금 계획이 다르면 **넣지 않는다.** 그 사이에 다른 사람이
    바꾼 것이 있다는 뜻이고, 옛 계획대로 넣으면 그 변경이 조용히 덮인다.

    `apply_*` 가 끝에서 커밋하므로 **쓰기 전**(`before_apply`)에 봐야 한다."""
    wanted = work.params.get("fingerprint")

    def check(plan: bulk.Plan) -> None:
        if wanted and fingerprint(plan) != wanted:
            raise Conflict(
                code("JOBS", 20),
                "미리 본 것과 달라졌습니다 — 그 사이에 누군가 변경했습니다. 아무것도 적용하지 "
                "않았으니 다시 미리 보고 적용하세요.",
            )

    return check


def objects_import(work: Work) -> dict[str, Any]:
    object_type = _type(work.db, str(work.params.get("type_slug") or ""))
    rows = _rows(work)
    owner = resolve_owner_workspace(
        work.db,
        _user(work),
        work.params.get("workspace_slug"),
        what="객체",
        code_value=code("OBJECTS", 15),
    )
    max_rows = get_settings().job_max_rows
    aliases_mode = str(work.params.get("aliases_mode") or "add")
    # **사람이 화면에서 고친 칸**을 덮을지. 기본은 비켜 가는 것이다(`keep`).
    human_edits = str(work.params.get("human_edits") or "keep")
    if work.params.get("apply"):
        plan = bulk.apply_objects(
            work.db,
            _user(work),
            object_type,
            rows,
            owner_workspace_id=owner,
            aliases_mode=aliases_mode,
            human_edits=human_edits,
            max_rows=max_rows,
            on_progress=work.progress,
            before_apply=_fingerprint_guard(work),
        )
        if plan.ok and _changed(plan.counts):
            _after_ingest(work.db, object_type.id, f"import:{object_type.slug}")
        return _plan_result(plan, applied=plan.ok)
    plan = bulk.plan_objects(
        work.db,
        _user(work),
        object_type,
        rows,
        owner_workspace_id=owner,
        aliases_mode=aliases_mode,
        human_edits=human_edits,
        max_rows=max_rows,
        on_progress=work.progress,
    )
    return _plan_result(plan, applied=False)


def relations_import(work: Work) -> dict[str, Any]:
    object_type = _type(work.db, str(work.params.get("type_slug") or ""))
    rows = _rows(work)
    max_rows = get_settings().job_max_rows
    mode = str(work.params.get("relations_mode") or "add")
    if work.params.get("apply"):
        plan = bulk.apply_relations(
            work.db,
            _user(work),
            object_type,
            rows,
            mode=mode,
            max_rows=max_rows,
            on_progress=work.progress,
            before_apply=_fingerprint_guard(work),
        )
        return _plan_result(plan, applied=plan.ok)
    plan = bulk.plan_relations(
        work.db,
        _user(work),
        object_type,
        rows,
        mode=mode,
        max_rows=max_rows,
        on_progress=work.progress,
    )
    return _plan_result(plan, applied=False)


# --- 묶음 ------------------------------------------------------------------------


def bundle_import(work: Work) -> dict[str, Any]:
    """정의 · 객체 · 관계 한 묶음 — `bundles/services.run` 이 제 연결로 전부 아니면 무를
    지킨다. `work.db` 는 안 쓴다."""
    assert work.input_file is not None
    try:
        raw = json.loads(work.input_bytes().decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as caught:
        raise Conflict(code("BUNDLES", 3), f"묶음 파일을 읽을 수 없습니다: {caught}") from None
    bundle = BundleIn.model_validate({**raw, "apply": bool(work.params.get("apply"))})
    wanted = work.params.get("fingerprint")

    def guard(outcome: bundle_services.Outcome) -> None:
        if wanted and bundle_services.fingerprint(outcome) != wanted:
            raise Conflict(
                code("JOBS", 20),
                "미리 본 것과 달라졌습니다 — 그 사이에 누군가 변경했습니다. 아무것도 적용하지 "
                "않았으니 다시 미리 보고 적용하세요.",
            )

    outcome = bundle_services.run(
        _user(work),
        bundle,
        max_rows=get_settings().job_max_rows,
        on_progress=work.progress,
        before_commit=guard,
        # 묶음은 제 연결의 바깥 트랜잭션으로 커밋한다 — 워커가 `work.db` 에 건 검사가 거기는
        # 안 닿으므로 그 커밋 앞에서 직접 본다.
        commit_check=work.still_mine,
    )
    out = bundle_services.outcome_out(outcome).model_dump(mode="json")
    if bundle.apply or bundle.preview != "plan":
        out["fingerprint"] = bundle_services.fingerprint(outcome)
    else:
        # **가벼운 미리 보기에는 지문을 붙이지 않는다.** 지문은 「미리 본 것과 같은가」 를
        # 묻는 자리인데, 계획만 본 것은 판정 자체가 적용과 다르다(이 묶음이 만들 객체를
        # 가리키는 칸은 계획에서 비워 두고 적용에서 푼다). 지문을 붙이면 **거의 항상**
        # 「그 사이에 누군가 바꿨습니다」 가 되어 적용을 못 한다(실측).
        out["preview"] = "plan"
        out["note"] = (
            "계획만 본 미리 보기입니다 — 적용은 그 시점에 **다시 판정합니다**"
            "(전부 아니면 무는 그대로입니다). 판정까지 똑같이 보려면 preview 를 비우고"
            " 다시 미리 보세요."
        )
    return out


def bundle_undo(work: Work) -> dict[str, Any]:
    """묶음 한 판을 **통째로 되돌린다** — 계획 → 사람 확정 → 적용, 다른 일괄 작업과 같다.

    수만 줄짜리 판을 요청 안에서 되돌리면 클라이언트가 먼저 끊는다. 그래서 작업이다.
    지문이 안 맞으면 여기서 오류를 내고, 그러면 워커(`services.run`)가 롤백한다. 오류 줄이 있는
    적용은 `run_undo` 가 세이브포인트로 거둔다 — 워커는 결과가 무엇이든 커밋하므로, 거기서
    안 거두면 앞 줄의 지우기만 남는다(`apply=true` 로 곧장 부를 때, 2026-10-08).
    """
    raw = str(work.params.get("run_id") or "")
    try:
        run_id = uuid.UUID(raw)
    except ValueError:
        raise Conflict(code("BUNDLES", 33), f"되돌릴 판의 번호가 아닙니다: {raw!r}") from None
    user = _user(work)
    run = bundle_undo_service.find(work.db, user, run_id)
    outcome = bundle_undo_service.run_undo(
        work.db, user, run, apply=bool(work.params.get("apply")), on_progress=work.progress
    )
    out = _plan_result(outcome.plan, applied=outcome.applied)
    wanted = work.params.get("fingerprint")
    if wanted and out["fingerprint"] != wanted:
        raise Conflict(
            code("JOBS", 20),
            "미리 본 것과 달라졌습니다 — 그 사이에 누군가 바꿨습니다. 아무것도 되돌리지 "
            "않았으니 다시 미리 보고 되돌리세요.",
        )
    out.update(
        {
            "ok": outcome.ok,
            "run_id": str(run.id),
            "ran_at": run.at.isoformat(),
            "label": run.label,
        }
    )
    return out


def bundle_export(work: Work) -> dict[str, Any]:
    wanted = [str(one) for one in (work.params.get("groups") or []) if str(one).strip()]
    if not wanted:
        wanted = [str(work.params.get("group") or "")]
    work.progress("내보내기", 0, 0)
    raw_since = str(work.params.get("since") or "").strip()
    since = None
    if raw_since:
        try:
            since = datetime.fromisoformat(raw_since.replace("Z", "+00:00"))
        except ValueError:
            raise Conflict(
                code("BUNDLES", 23),
                f"since 는 지난 봉투의 exported_at 을 그대로 넣습니다: {raw_since!r}",
            ) from None
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
    body = bundle_export_service.export_group(
        work.db,
        wanted,
        allow_outside_refs=bool(work.params.get("allow_outside_refs")),
        since=since,
        definitions_only=bool(work.params.get("definitions_only")),
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    work.emit(
        # 파일 이름이 묶음 이름 열 개로 길어지지 않게 — 셋까지만 적고 나머지는 수로.
        name=f"bundle-{_short(wanted)}-{stamp}.json",
        content_type="application/json",
        data=json.dumps(body, ensure_ascii=False, indent=1).encode("utf-8"),
    )
    return {
        "group": ",".join(wanted),
        "counts": body.get("counts") or {},
        "exported_at": body.get("exported_at"),
    }


def _short(slugs: list[str]) -> str:
    return "-".join(slugs) if len(slugs) <= 3 else f"{slugs[0]}-외{len(slugs) - 1}"


# --- 데이터 이관 꾸러미(ADR 0104) --------------------------------------------------------


def migration_export(work: Work) -> dict[str, Any]:
    """이 설치의 데이터를 꾸러미 하나로 — **디스크에 흘려 쓴다**(작업 폴더의 `.part`). 상한은
    `job_migration_max_bytes`(쓰는 도중에도 본다). 요약 한 줄(`migration.export`)을 남긴다."""
    from app.modules.migration import exporter

    cap = get_settings().job_migration_max_bytes
    part = files.part_path()
    result = exporter.export_package(
        work.db,
        part,
        groups=[str(one) for one in work.params.get("groups") or [] if str(one).strip()],
        files=bool(work.params.get("files", True)),
        extras=[str(one) for one in work.params.get("extras") or []],
        progress=work.progress,
        limit=cap,
        on_too_big=lambda size, limit: _migration_too_big(size, limit),
    )
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    work.emit_file(
        name=f"{get_settings().app_slug}-이관-{stamp}.zip",
        content_type="application/zip",
        source=part,
        cap=cap,
    )
    exporter.record_export(work.db, work.user, result)
    return result


def _migration_too_big(size: int, limit: int) -> Exception:
    """꾸러미가 상한을 넘었다 — 묶음을 나누거나 파일을 빼거나 서버의 스크립트로."""
    from app.shared.errors import AppError

    return AppError(
        code("JOBS", 1),
        f"이관 꾸러미가 상한({limit // 1024 // 1024:,}MB)을 넘었습니다"
        f"({size // 1024 // 1024:,}MB 이상) — 묶음을 나눠 내보내거나 「첨부 파일 포함」 을 "
        "해제하거나, 서버에서 `scripts/migration.py export` 로 내보내세요(상한 없음).",
        status=413,
        details={"size_bytes": size, "max_bytes": limit},
    )


def migration_plan(work: Work) -> dict[str, Any]:
    """올린 꾸러미의 계획 — 아무것도 바꾸지 않는다. 적용은 전용 경로
    (`POST /api/migration/plans/{id}/apply`)가 부서 맞춤표와 함께 `migration_apply` 로
    넣는다."""
    from app.modules.migration import package, planner

    if work.params.get("apply"):
        return migration_apply(work)
    with work.open_input() as handle:
        reader = package.Reader(handle)
        try:
            return planner.analyze(work.db, reader, work.progress).result
        finally:
            reader.close()


def migration_apply(work: Work) -> dict[str, Any]:
    """계획대로 적용한다 — 미리 본 지문과 지금 계획이 다르면 거절(다시 미리 본다)."""
    from app.modules.migration import applier, package

    raw_map = work.params.get("workspace_map") or {}
    workspace_map = {
        str(source): (str(target) if target else None)
        for source, target in (raw_map.items() if isinstance(raw_map, dict) else [])
    }
    with work.open_input() as handle:
        reader = package.Reader(handle)
        try:
            return applier.apply_package(
                work.db,
                _user(work),
                reader,
                fingerprint=str(work.params.get("fingerprint") or "") or None,
                workspace_map=workspace_map,
                progress=work.progress,
            )
        finally:
            reader.close()


# --- 내보내기 — 목록 그대로 파일로 ---------------------------------------------------


def _list_query(work: Work) -> tuple[ObjectType, Any]:
    """목록과 **같은 거르기** — `objects/routes._filtered` 를 그대로 부른다. 그 함수는 요청의
    쿼리 문자열을 읽으므로, 넣을 때 적어 둔 것을 요청 모양으로 되돌린다.

    여기서 import 하는 이유: `objects/routes` 가 `jobs/routes` 를 부르므로 위에서 import 하면
    돌고 돈다."""
    from starlette.datastructures import QueryParams

    from app.modules.objects import routes as objects_routes

    object_type = _type(work.db, str(work.params.get("type_slug") or ""))
    query = work.params.get("query") or {}
    pairs = [(key, value) for key, values in query.items() for value in values]
    request = SimpleNamespace(query_params=QueryParams(pairs))
    params = QueryParams(pairs)
    under = params.get("under")
    year = params.get("year")
    as_of = params.get("as_of")
    stmt = objects_routes._filtered(
        work.db,
        _user(work),
        object_type,
        request,  # type: ignore[arg-type]
        q=params.get("q") or None,
        status=params.get("status") or None,
        year=int(year) if year else None,
        under=uuid.UUID(under) if under else None,
        deep=(params.get("deep") or "true").lower() != "false",
        cap=False,
        # 맡길 때 박은 기준일(ADR 0039) — 없으면(그 전에 맡긴 작업) 오늘.
        as_of=date.fromisoformat(as_of) if as_of else None,
    )
    return object_type, stmt


def objects_census(work: Work) -> dict[str, Any]:
    """전수 집계(ADR 0079)를 **전부** — 묶음을 덩어리마다 읽어 줄마다 JSON 한 줄로 결과 파일에
    쓴다. 받는 쪽은 `GET /api/objects/{slug}/census/rows?cursor=` 로 나눠 읽는다(파일은 작업의
    결과라 `GET /api/jobs/{id}/download` 로도 받는다). 결과(`jobs.result`)에는 묶음 수 ·
    검증값.

    거르기 · 기준은 그 자리의 전수 집계와 같은 `_census_plan` — 맡길 때 적은 쿼리를 요청
    모양으로 되돌린다(내보내기와 같은 길). 시간 상한은 없다(`cap=False` — 사람이 기다리지
    않는다)."""
    from starlette.datastructures import QueryParams

    from app.modules.objects import routes as objects_routes

    query = work.params.get("query") or {}
    pairs = [(key, value) for key, values in query.items() for value in values]
    params = QueryParams(pairs)
    request = SimpleNamespace(query_params=params)
    scope = objects_routes._scope(
        work.db, str(work.params.get("type_slug") or ""), _user(work)
    )
    under = params.get("under")
    year = params.get("year")
    as_of = params.get("as_of")
    plan = objects_routes._census_plan(
        work.db,
        _user(work),
        scope,
        request,  # type: ignore[arg-type]
        group_by=params.get("group_by") or "",
        metric=params.get("metric") or "count",
        metric_field=params.get("metric_field") or None,
        order=params.get("order") or "desc",
        grain=params.get("grain") or None,
        q=params.get("q") or None,
        status=params.get("status") or None,
        under=uuid.UUID(under) if under else None,
        deep=(params.get("deep") or "true").lower() != "false",
        year=int(year) if year else None,
        as_of=date.fromisoformat(as_of) if as_of else None,
        cap=False,
    )
    total = int(
        work.db.scalar(select(func.count()).select_from(plan.filtered.subquery())) or 0
    )
    work.progress("세기", 0, 0)
    buffer = io.BytesIO()
    written = 0
    for rows in plan.stream():
        buffer.write(
            "".join(json.dumps(one.out(), ensure_ascii=False) + "\n" for one in rows).encode()
        )
        written += len(rows)
        work.progress("쓰기", written, plan.stats[0])
    groups, group_sum = plan.stats
    head = plan.head(total, groups, group_sum)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    work.emit(
        name=f"census-{scope.slug}-{stamp}.jsonl",
        content_type="application/x-ndjson",
        data=buffer.getvalue(),
    )
    return {
        "type_slug": scope.slug,
        "group_field": head.group_field,
        "group_label": head.group_label,
        "metric": head.metric,
        "metric_label": head.metric_label,
        "total": total,
        "groups": groups,
        "rows": written,
        "check": head.check.out(groups),
    }


#: 내보내기가 한 번에 읽는 행 수 — 기록 200만 건을 한 목록으로 싣지 않는다.
EXPORT_CHUNK = 2_000
#: 이보다 많으면 zip 으로 묶어 낸다 — 작업 결과 파일은 DB 에 들고(Postgres 한 값은 1GB 까지),
#: 기록 200만 건의 CSV 는 그것을 넘는다. 압축하면 열에 하나쯤이다.
EXPORT_PLAIN_MAX = 100_000


def _linked_columns(work: Work, object_type: ObjectType) -> list[Any]:
    """목록의 이어진 칸(`columns`, ADR 0043) — 맡길 때 적은 주소를 같은 기준일로 다시 푼다."""
    from app.modules.objects import edges, linked, paths

    query = work.params.get("query") or {}
    addresses = [str(one) for one in query.get("columns") or []]
    if not addresses:
        return []
    raw_day = (query.get("as_of") or [None])[0]
    day = edges.at(date.fromisoformat(raw_day) if raw_day else None)
    resolver = paths.Resolver(work.db, object_type, viewer=_user(work), at=day)
    return linked.parse(resolver, addresses)


def _linked_record(cell: Any, fmt: str) -> Any:
    """이어진 칸 하나를 파일의 칸으로 — CSV 는 ` | ` 로 이은 글(더 있으면 끝에 `…`), JSON 은
    `{"values": [...], "more": …}`."""
    labels = [one.label for one in cell.values] if cell is not None else []
    more = bool(cell is not None and cell.more)
    if fmt == "json":
        return {"values": labels, "more": more}
    return " | ".join([*labels, "…"] if more else labels)


def objects_export(work: Work) -> dict[str, Any]:
    """목록과 같은 거르기 · 정렬로 **덩어리마다 읽어 쓴다**(`yield_per`). 예전에는 타입 전체를
    객체로 싣고 파일을 한 번에 만들어, 기록 200만 건이면 워커의 메모리가 먼저 바닥났다.

    목록의 이어진 칸(`columns`)도 같은 덩어리마다 붙는다 — 열 이름은 주소
    (`out.sku_base.label`)다. 가져오기는 그 열을 건너뛴다(읽기 전용 열 — 내보낸 파일을 그대로
    다시 올릴 수 있게)."""
    from app.modules.objects import linked

    object_type, stmt = _list_query(work)
    # 맡긴 사람에게 가려진 칸(열람 제한, ADR 0112)은 열째 뺀다 — 파일이 화면에서 가린 것을 열지
    # 않게. 정렬도 그 칸이면 이름순.
    hidden = viewlimits.limits_of(work.user).masked_keys(object_type.id)
    defs = [one for one in properties_of(work.db, object_type.id) if one.key not in hidden]
    more_columns = _linked_columns(work, object_type)
    total = int(
        work.db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    )
    work.progress("읽기", 0, total)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    fmt = "json" if str(work.params.get("format") or "csv") == "json" else "csv"
    name = f"{object_type.slug}-{stamp}.{fmt}"
    zipped = total > EXPORT_PLAIN_MAX
    columns = [*bulk.export_columns(defs), *(one.address for one in more_columns)]

    buffer = io.BytesIO()
    archive = zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) if zipped else None
    out = archive.open(name, "w") if archive is not None else buffer
    out.write(("﻿" + _csv_line(columns, None)).encode() if fmt == "csv" else b'{"rows": [\n')
    done = 0
    rows = work.db.scalars(
        apply_sort(stmt, object_type.list_view or {}, hidden).execution_options(
            yield_per=EXPORT_CHUNK
        )
    )
    for part in rows.partitions():
        found = list(part)
        records = bulk.export_rows(work.db, defs, found, viewer=work.user)
        if more_columns:
            # 볼 수 없는 객체를 가리키는 값은 비운다 — 파일이 화면에서 가린 것을 열지 않게.
            cells = linked.cells(
                work.db, work.user, more_columns, [one.id for one in found], hidden_label=None
            )
            for row, record in zip(found, records, strict=True):
                mine = cells.get(row.id, {})
                for column in more_columns:
                    record[column.address] = _linked_record(mine.get(column.address), fmt)
        if fmt == "csv":
            out.write("".join(_csv_line(columns, one) for one in records).encode("utf-8"))
        else:
            out.write(
                ",\n".join(json.dumps(one, ensure_ascii=False) for one in records).encode()
                if not done
                else "".join(
                    ",\n" + json.dumps(one, ensure_ascii=False) for one in records
                ).encode()
            )
        done += len(records)
        work.progress("변환", done, total)
    if fmt == "json":
        out.write(b"\n]}\n")
    if archive is not None:
        out.close()
        archive.close()
    work.emit(
        name=f"{name}.zip" if zipped else name,
        content_type="application/zip"
        if zipped
        else ("application/json" if fmt == "json" else "text/csv; charset=utf-8"),
        data=buffer.getvalue(),
    )
    return {"type_slug": object_type.slug, "rows": done, "format": fmt, "zipped": zipped}


def _csv_line(columns: list[str], record: dict[str, Any] | None) -> str:
    """CSV 한 줄 — `record` 가 없으면 머리줄. 엑셀이 읽는 그대로(`bulk.to_csv` 와 같은 꼴)."""
    line = io.StringIO()
    writer = csv.DictWriter(line, fieldnames=columns, extrasaction="ignore")
    if record is None:
        writer.writeheader()
    else:
        writer.writerow(record)
    return line.getvalue()


def relations_export(work: Work) -> dict[str, Any]:
    object_type = _type(work.db, str(work.params.get("type_slug") or ""))
    work.progress("읽기", 0, 0)
    records = bulk.export_relations(work.db, _user(work), object_type)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    fmt = str(work.params.get("format") or "csv")
    if fmt == "json":
        payload = json.dumps({"rows": records}, ensure_ascii=False, indent=1).encode("utf-8")
        work.emit(
            name=f"{object_type.slug}-relations-{stamp}.json",
            content_type="application/json",
            data=payload,
        )
    else:
        # **열은 나온 줄에서 모은다**(`relation_columns_of`).
        work.emit(
            name=f"{object_type.slug}-relations-{stamp}.csv",
            content_type="text/csv; charset=utf-8",
            data=bulk.to_csv(bulk.relation_columns_of(records), records),
        )
    return {"type_slug": object_type.slug, "rows": len(records), "format": fmt}


# --- 온톨로지 통째로 ------------------------------------------------------------


def ontology_export(work: Work) -> dict[str, Any]:
    """구조와 **그 안에 채워진 객체까지** 한 파일로.

    작업인 이유: 구조만이면 순식간이지만 데이터가 붙으면 타입 수만큼 행을 읽는다. 요청 안에서
    만들면 큰 설치에서 먼저 끊기고, 끊긴 자리에는 아무것도 안 남는다.
    """
    from app.modules.ontology import export as ontology_service

    user = _user(work)
    fmt = str(work.params.get("format") or "xlsx")
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    skipped: list[str] = []
    if fmt == "json":
        body = ontology_service.bundle(work.db, user, progress=work.progress, skipped=skipped)
        work.emit(
            name=f"ontology-full-{stamp}.json",
            content_type="application/json",
            data=json.dumps(body, ensure_ascii=False, indent=1).encode("utf-8"),
        )
        return {
            "format": fmt,
            "types": len(body["ontology"]["types"]),
            "objects": sum(len(one["rows"]) for one in body["objects"]),
            "relations": sum(len(one["rows"]) for one in body["relations"]),
            # 건너뛴 것은 **작업 화면에 적힌다** — 조용히 빠지면
            # 그 파일은 「관계가 없다」 로 읽힌다.
            "skipped": skipped,
        }

    pages = ontology_service.data_pages(work.db, user, progress=work.progress)
    work.progress("파일 만들기", 0, 0)
    work.emit(
        name=f"ontology-full-{stamp}.xlsx",
        content_type=sheets.XLSX_TYPE,
        data=sheets.to_workbook(pages),
    )
    return {
        "format": fmt,
        "sheets": len(pages),
        "objects": sum(len(one.rows) for one in pages if one.name not in STRUCTURE_ONLY),
    }


#: 개요에 「내보낸 객체」 를 따로 세므로, 여기서는 구조 시트를 빼고 센다.
STRUCTURE_ONLY = ("개요", "묶음", "타입", "속성", "관계 종류", "관계 속성", "참조 칸", "관계")


# --- 데이터 소스 ----------------------------------------------------------------


def datasource_sync(work: Work) -> dict[str, Any]:
    """바깥 표를 읽어 그 타입의 객체로 — `datasources/services.sync` 가 스스로 커밋하고 기록을
    남긴다. 타이머가 넣은 작업은 시킨 사람이 없다(actor 「타이머」)."""
    from app.modules.datasources import services as datasource_services
    from app.modules.datasources.models import DataSource

    slug = str(work.params.get("slug") or "")
    source = work.db.scalar(select(DataSource).where(DataSource.slug == slug))
    if source is None:
        raise NotFound(code("DATASOURCES", 1), f"데이터 소스를 찾을 수 없습니다: {slug}")
    work.progress("읽기", 0, 0)
    # **끊긴 자리가 남으면 이 작업이 바로 잇는다**(형제 코어 — 차례마다 5만 줄, ADR 0055).
    result, rounds = datasource_services.sync_through(
        work.db,
        work.user,
        source,
        apply=bool(work.params.get("apply")),
        between=lambda done: work.progress(f"이어 받기 {done + 1}차례", done, 0),
    )
    if result.run.applied and _changed(result.run.counts or {}):
        _after_ingest(work.db, source.type_id, f"datasource:{slug}")
    out = datasource_services.sync_out(result).model_dump(mode="json")
    if rounds > 1:
        out["rounds"] = rounds
    return out


def _catching_up(work: Work, slug: str, at: int, total: int) -> Callable[[int], None]:
    """차례 사이의 진행률 — 「part · 이어 받기 3차례」. 취소면 거기서 멈춘다(`Cancelled`)."""

    def tick(done: int) -> None:
        work.progress(f"{slug} · 이어 받기 {done + 1}차례", at, total)

    return tick


def datasource_sync_round(work: Work) -> dict[str, Any]:
    """타이머의 한 차례 — 차례가 된 코어 구독을 먼저 확인하고(ADR 0085), 차례가 된 소스들을
    **가리키는 쪽부터 한 줄로** 돌린다.

    예전에는 소스마다 작업을 따로 넣었다 — 워커가 둘이면 둘씩, 하나여도 넣은 순서(아무
    순서)대로 돌아, 「고장 모드」 가 「메커니즘」 보다 먼저 돌면 그 선이 끝점을 못 찾았다.
    순서는 `datasources/services.sync_order` 가 정의에서 읽는다. **한 소스가 실패해도 다음
    소스로 간다** — 실패는 그 소스의 실행 기록 · 알림에 남는다(`services.sync` 가 무엇이 나도
    기록을 닫는다).

    **구독을 소스보다 먼저.** 구독이 정의를 맞추고 칸 대응을 고친 뒤에 받아야 새 칸의 값이 이
    차례에 들어온다. 구독의 소스는 구독과 같은 차례에 돈다(새로 만들었거나 다시 활성화한 것도).
    계획만 보는 차례(`apply` 거짓)는 구독을 확인하지 않는다 — 확인은 정의를 적용한다.
    """
    from app.modules.datasources.models import DataSource

    slugs = [str(one) for one in work.params.get("slugs") or []]
    apply = bool(work.params.get("apply"))
    checked: list[dict[str, Any]] = []
    if apply:
        checked, more = _reconcile_all(
            work, [str(one) for one in work.params.get("subscriptions") or []]
        )
        slugs.extend(one for one in more if one not in slugs)
    found = list(work.db.scalars(select(DataSource).where(DataSource.slug.in_(slugs))))
    ordered, done = _sync_in_order(work, found, apply=apply)
    return {
        "order": [one.slug for one in ordered],
        "sources": done,
        "failed": sum(1 for one in done if one["status"] == "failed")
        + sum(1 for one in checked if one["status"] == "failed"),
        "missing": sorted(set(slugs) - {one.slug for one in found}),
        "subscriptions": checked,
    }


def core_subscription_sync(work: Work) -> dict[str, Any]:
    """코어 구독 하나의 확인(ADR 0085) — 허브의 정의 · 공개 타입에 맞추고, 그 구독의 활성
    소스를 가리키는 쪽부터 끝까지 받는다. 화면의 「동기화」 · 생성 직후 · 정의 검토 대기의
    적용이 넣는다 (`approve` — 검토한 지문)."""
    from app.modules.datasources import subscriptions
    from app.modules.datasources.models import DataSource

    row = subscriptions.find(work.db, str(work.params.get("id") or ""))
    work.progress("허브 확인", 0, 0)
    done = _reconcile_one(work, row, approve=str(work.params.get("approve") or ""))
    found = list(
        work.db.scalars(
            select(DataSource).where(
                DataSource.subscription_id == row.id, DataSource.is_active.is_(True)
            )
        )
    )
    ordered, synced = _sync_in_order(work, found, apply=True)
    return {
        **done.summary(),
        "system": row.system,
        "status": row.last_status,
        "order": [one.slug for one in ordered],
        "sources": synced,
        "failed": sum(1 for one in synced if one["status"] == "failed"),
    }


def _reconcile_one(work: Work, row: Any, *, approve: str = "") -> Any:
    """구독 하나의 확인 — 실패는 구독에 적고(`reconcile` · `mark_failed`) 다시 던진다. 빼앗김 ·
    취소는 그대로 올린다."""
    from app.modules.datasources import subscriptions
    from app.modules.jobs.services import Cancelled
    from app.shared.errors import AppError

    try:
        return subscriptions.reconcile(
            work.db, work.user, row, approve=approve, commit_check=work.still_mine
        )
    except (Cancelled, AppError):
        raise
    except Exception as caught:
        subscriptions.mark_failed(work.db, row, str(caught))
        raise


def _reconcile_all(work: Work, ids: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """차례가 된 구독들 — (결과, 이 차례에 돌릴 그 구독들의 활성 소스). 구독의 소스는 구독과
    같은 차례에 돈다(`datasources/services.due` 는 그것을 안 고른다). 한 구독의 실패가 차례를
    멈추지 않는다(까닭은 그 구독에 남는다) — 확인이 실패해도 소스는 받던 대로 돈다. 다른 작업이
    그 구독을 확인하고 있으면 그 소스도 그 작업이 돌린다."""
    from app.modules.datasources import subscriptions
    from app.modules.datasources.models import CoreSubscription
    from app.modules.jobs.services import Cancelled
    from app.shared.errors import AppError

    out: list[dict[str, Any]] = []
    more: list[str] = []
    for raw in ids:
        try:
            row = work.db.get(CoreSubscription, uuid.UUID(raw), populate_existing=True)
        except ValueError:
            row = None
        if row is None or not row.is_active:
            out.append({"id": raw, "status": "skipped"})
            continue
        work.progress(f"코어 구독 {row.system or row.base_url}", 0, 0)
        try:
            got = _reconcile_one(work, row)
        except Cancelled:
            raise
        except AppError as caught:
            # 다른 작업이 이 구독을 지금 확인하고 있다 — 그 작업이 한다(실패가 아니다).
            busy = caught.code == subscriptions.BUSY
            out.append(
                {
                    "id": raw,
                    "status": "skipped" if busy else "failed",
                    "error": caught.message[:500],
                }
            )
            if not busy:
                more.extend(_active_sources(work, row.id))
            continue
        except Exception as caught:  # 구독 하나의 실패가 차례 전체를 멈추지 않는다
            out.append({"id": raw, "status": "failed", "error": str(caught)[:500]})
            more.extend(_active_sources(work, row.id))
            continue
        more.extend(_active_sources(work, row.id))
        out.append(
            {"id": raw, "system": row.system, "status": row.last_status, **got.summary()}
        )
    return out, more


def _active_sources(work: Work, subscription_id: uuid.UUID) -> list[str]:
    from app.modules.datasources.models import DataSource

    return list(
        work.db.scalars(
            select(DataSource.slug).where(
                DataSource.subscription_id == subscription_id,
                DataSource.is_active.is_(True),
            )
        )
    )


def _sync_in_order(
    work: Work, found: list[Any], *, apply: bool
) -> tuple[list[Any], list[dict[str, Any]]]:
    """소스들을 **가리키는 쪽부터 한 줄로** — (차례, 소스마다의 결과).

    **소스마다 커밋 경계를 맞춘다.** 지표 다시 세기 작업(`_after_ingest`)은 그 소스가 끝난
    자리에서 커밋한다 — 예전에는 flush 만 해서, 다음 소스의 예외 · 취소가 부른 롤백이 앞
    소스의 그 작업까지 버렸다(2026-10-08). 소스는 **돌기 직전에 다시 읽는다** — 세션이 커밋에
    값을 버리지 않아(`expire_on_commit=False`), 차례가 도는 사이 관리자가 받은 자리를 비우거나
    소스를 꺼도 처음 읽은 값으로 덮거나 그대로 돌았다.
    """
    from app.modules.datasources import services as datasource_services
    from app.modules.datasources.models import DataSource
    from app.modules.jobs.services import Cancelled, Lost
    from app.shared.errors import AppError

    ordered = datasource_services.sync_order(work.db, found)
    done: list[dict[str, Any]] = []
    try:
        for index, planned in enumerate(ordered):
            work.progress(planned.slug, index, len(ordered))
            source = work.db.get(DataSource, planned.id, populate_existing=True)
            if source is None:  # 차례가 도는 사이 지워졌다
                done.append(
                    {"slug": planned.slug, "status": "skipped", "error": "삭제됐습니다"}
                )
                continue
            if not source.is_active:
                done.append({"slug": source.slug, "status": "skipped"})
                continue
            try:
                # 끊긴 자리가 남으면 다음 소스로 가기 전에 잇는다 — 가리키는 쪽부터 다 들어와야
                # 뒤 소스의 참조 · 선이 끝점을 찾는다(ADR 0055).
                result, _ = datasource_services.sync_through(
                    work.db,
                    work.user,
                    source,
                    apply=apply,
                    between=_catching_up(work, source.slug, index, len(ordered)),
                )
            except Cancelled:
                raise
            except AppError as caught:
                work.db.rollback()
                # 다른 작업이 이 소스를 지금 넣고 있다 — 이 소스에는 아무 일도 안 했다.
                busy = caught.code == datasource_services.BUSY
                done.append(
                    {
                        "slug": source.slug,
                        "status": "skipped" if busy else "failed",
                        "error": caught.message[:500],
                    }
                )
                continue
            except Exception as caught:  # 한 소스의 실패가 차례 전체를 멈추지 않는다
                work.db.rollback()
                done.append(
                    {"slug": source.slug, "status": "failed", "error": str(caught)[:500]}
                )
                continue
            if result.run.applied and _changed(result.run.counts or {}):
                _after_ingest(work.db, source.type_id, f"datasource:{source.slug}")
            work.db.commit()
            done.append(
                {"slug": source.slug, "status": result.run.status, "counts": result.run.counts}
            )
    except Lost:
        # **빼앗긴 차례**(박동이 멎어 되살려져 남이 다시 집었다) — 이 워커의 결과(`done`)는
        # 작업 행에 안 적힌다. 앞에서 이미 커밋한 소스는 그 소스의 실행 기록 · 감사에 남고,
        # 이어받은 워커가 차례를 처음부터 다시 돈다(바뀐 것이 없으면 「그대로」 로 끝난다). 이
        # 차례가 무엇을 이미 넣었는지는 작업 행에 적을 수 없으니 로그에 남긴다.
        ran = [one["slug"] for one in done if one["status"] != "skipped"]
        if ran:
            log.warning(
                "작업 %s 을 빼앗겼습니다 — 이 차례에서 이미 돈 소스(커밋됨): %s",
                work.job.id,
                ", ".join(ran),
            )
        raise
    work.progress("끝", len(ordered), len(ordered))
    return ordered, done


def filestore_gc(work: Work) -> dict[str, Any]:
    """첨부 저장소의 **고아 파일 정리**(`files/gc.py`) — 계획은 세기만, 적용이 지운다.

    시스템 관리자만(또는 시킨 사람 없는 워커). 적용은 계획을 믿지 않고 **다시 훑는다** — 그
    사이 올라오거나 지워진 것이 있다.
    """
    from app.modules.files import gc

    if work.user is not None and not work.user.is_system_admin:
        raise Forbidden(code("JOBS", 23), "첨부 저장소 정리는 시스템 관리자만 합니다.")
    found = gc.scan(work.db, progress=work.progress)
    size = _megabytes(found.orphan_bytes + found.temp_bytes)
    if not work.params.get("apply"):
        foreign = gc.looks_foreign(found)
        return {
            "applied": False,
            "ok": bool(found.orphans or found.temp),
            "orphans": len(found.orphans),
            "orphan_bytes": found.orphan_bytes,
            "temp": len(found.temp),
            "recent": found.recent,
            "scanned": found.scanned,
            "sample": [relative for relative, _ in found.orphans[: gc.SAMPLE]],
            # 저장소 대부분이 고아 — 적용 전에 사람이 읽을 경고(자동 정리는 여기서 멈춘다).
            "warnings": [foreign] if foreign else [],
            "summary": (
                f"삭제할 것 — 고아 파일 {len(found.orphans):,}개 · 임시 파일 "
                f"{len(found.temp):,}개({size}) · 탐색한 파일 {found.scanned:,}개 · 업로드한 "
                f"지 하루가 안 되어 남길 것 {found.recent:,}개"
                + (f" — 주의: {foreign}" if foreign else "")
            ),
        }
    work.progress("삭제", 0, 0)
    done = gc.clean(work.db, found)
    return {
        "applied": True,
        "removed": done.files,
        "removed_bytes": done.bytes,
        "temp": done.temp,
        "kept": done.kept,
        "summary": (
            f"지움 — 고아 파일 {done.files:,}개({_megabytes(done.bytes)}) · 임시 파일 "
            f"{done.temp:,}개"
            + (f" · 다시 보니 쓰여 남김 {done.kept:,}개" if done.kept else "")
        ),
    }


def _megabytes(size: int) -> str:
    return f"{size / 1024 / 1024:,.1f}MB"


def _changed(counts: dict[str, Any]) -> bool:
    """적재가 **무엇이라도 바꿨나** — 만듦 · 고침 · 사용 중지 · 선. 몇 분마다 도는 동기화가
    바뀐 것 없이 끝날 때마다 지표를 다시 세면, 200만 건 지표 하나가 45초(실측, ADR 0013)라
    DB 가 쉬지 못한다. 그대로인 줄 · 오류 줄은 세지 않는다."""
    return any(
        isinstance(value, int)
        and value > 0
        and not key.endswith(("unchanged", "error"))
        and key not in _NOT_CHANGES
        for key, value in counts.items()
    )


#: 바뀐 수가 아니라 **표시**인 수 — RA 보고서 소스가 「전량으로 읽었나」 · 「글자 태그로 남긴
#: 축 태그 수」 · 「멈춘 내려감」 을 적는다(ADR 0018). 이것으로 지표를 다시 세지 않는다.
_NOT_CHANGES = frozenset({"full_read", "tags_as_text", "gone_held_back"})


def _after_ingest(db: Session, type_id: uuid.UUID, reason: str) -> None:
    """적재가 끝난 타입을 원천으로 쓰는 지표를 다시 세는 작업을 넣는다 — **이벤트가 아니라 작업
    본문에서**(ADR 0013). 워커 프로세스에는 이벤트 리스너가 없고(앱과 같은 조립을 하되 리스너는
    비운다 — `worker._assemble`), 적재는 전부 워커에서 커밋된다. 같은 지표의 작업이 줄에 있으면
    안 넣는다. 커밋은 이 작업과 함께."""
    from app.modules.metrics import services as metrics_services

    metrics_services.enqueue_for_type(db, type_id, reason=reason)


# --- 지표 ------------------------------------------------------------------------


def metrics_recompute(work: Work) -> dict[str, Any]:
    """지표들을 다시 센다 — `metrics/services.run_recompute` 가 **지표마다 커밋**한다. 타이머 ·
    적재 뒤 훅이 넣은 작업은 시킨 사람이 없다. 사람이 「다시 세기」 로 넣은 것(`manual`)이나
    `full` 을 준 것은 전부, 나머지는 되면 바뀐 기간만."""
    from app.modules.metrics import services as metrics_services

    slugs = [str(one) for one in (work.params.get("slugs") or [])]
    full = (
        bool(work.params.get("full"))
        or work.params.get("reason") in metrics_services.FULL_REASONS
    )
    return metrics_services.run_recompute(
        work.db, slugs, job_id=work.job.id, progress=work.progress, full=full
    )


def graph_edge_counts(work: Work) -> dict[str, Any]:
    """정의 그래프의 선 굵기를 세어 찍는다(ADR 0038) — 그래프 첫 화면이 낡은 값을 보면 넣는다.
    큰 설치에서 분 단위라 화면이 그 자리에서 세지 않는다."""
    from app.modules.objects import graphcounts

    work.progress("세기", 0, 1)
    taken = graphcounts.take(work.db)
    work.progress("세기", 1, 1)
    return {
        "relations": len(taken.relations),
        "refs": len(taken.refs),
        "links": len(taken.links),
        "seconds": taken.seconds,
    }


def graph_map_full(work: Work) -> dict[str, Any]:
    """지식 그래프 지도의 전체 배치(ADR 0046) — 처음 판 · 관리자의 「전체 다시 배치」. 기준정보
    전부를 힘 배치로 놓고 원반 크기의 수를 얼린다. 기준정보가 상한(20만)을 넘으면 판을 만들지
    않고 그렇다고 말한다(작업 실패 — 화면이 그 까닭을 그대로 보인다)."""
    from app.modules.graph import mapbuild

    return mapbuild.run_full(
        work.db, user_id=work.user.id if work.user else None, progress=work.progress
    )


def graph_map_append(work: Work) -> dict[str, Any]:
    """지도의 매일 덧붙임 — 새 기준정보만 빈자리에(기존 자리 움직임 0). 판이 없으면 전체
    배치."""
    from app.modules.graph import mapbuild

    return mapbuild.run_append(work.db, progress=work.progress)


def graph_map_count(work: Work) -> dict[str, Any]:
    """지도의 시간마다 집계 — (허브, 기록 타입, 부서) → 지금의 수."""
    from app.modules.graph import mapbuild

    return mapbuild.run_count(work.db, progress=work.progress)


def graph_calc(work: Work) -> dict[str, Any]:
    """밤 그래프 계산(ADR 0067) — 기대는 수 · 비슷한 것 · 군집 · 다리 역할을 새 판으로 센다.
    GPU 를 고른 설정(`GRAPH_CALC_ENGINE=gpu`)인데 못 쓰면 그 까닭으로 실패한다."""
    from app.modules.graph import calc

    return calc.run(
        work.db, user_id=work.user.id if work.user else None, progress=work.progress
    )


def metric_insights(work: Work) -> dict[str, Any]:
    """지표 하나를 훑어 「눈여겨볼 것」 을 적는다(ADR 0032) — 지표를 다시 센 뒤 들어온다.
    분석 하나의 실패는 훑기를 멈추지 않고 결과에 적는다."""
    from app.modules.metrics import insights
    from app.modules.metrics.models import MetricDef

    slug = str(work.params.get("slug") or "")
    metric = work.db.scalar(select(MetricDef).where(MetricDef.slug == slug))
    if metric is None:
        return {"slug": slug, "skipped": "없는 지표"}
    work.progress("훑기", 0, 1)
    found = insights.scan(work.db, metric.id)
    work.progress("훑기", 1, 1)
    return {
        "slug": slug,
        "plans": found.plans,
        "found": found.found,
        "new": found.new,
        "notified": found.notified,
        "failed": found.failed[:20],
    }


# --- 웹훅 ------------------------------------------------------------------------


def webhook_dispatch(work: Work) -> dict[str, Any]:
    """밀린 웹훅을 보낸다 — `webhooks/services.deliver_pending` 이 제 연결로 한 건씩 커밋한다.

    남은 수(다시 보낼 것)를 결과에 적는다. 워커가 `RETRY_AFTER_SECONDS` 뒤에 남은 것을 보고
    작업을 다시 넣는다 — 전에는 프로세스 안의 타이머였고, 그래서 재시작하면 사라졌다. 보낸 수를
    진행으로 적는다 — 받는 쪽이 느리면 한 바퀴가 2분까지 가고(`RUN_BUDGET_SECONDS`), 그동안
    「보내기 0/0」 만 보이면 멎은 것과 구별되지 않는다.
    """
    from app.modules.webhooks import services as webhook_services

    work.progress("보내기", 0, 0)
    left = webhook_services.dispatcher.deliver_pending(progress=work.progress)
    return {"left": left}


def ontology_retype(work: Work) -> dict[str, Any]:
    """속성 종류 변경 — 값이 있는 객체가 많은 타입(기록 200만 건, ADR 0009). 계획 → 사람 확정
    → 적용. 화면과 **같은 함수**(`ontology.routes.run_retype_job`)를 부른다."""
    user = _user(work)
    if not user.is_system_admin:
        raise Forbidden(code("JOBS", 21), "종류 변경은 시스템 관리자만 합니다.")
    # 온톨로지 라우터가 이 모듈을 거쳐 작업을 넣는다 — 서로 부르므로 여기서 늦게 읽는다.
    from app.modules.ontology import routes as ontology_routes

    return ontology_routes.run_retype_job(work.db, user, work.params, work.progress)


def ontology_rename(work: Work) -> dict[str, Any]:
    """키 · slug 변경 — 값이 있는 객체가 많은 타입의 속성 키(ADR 0093), 선 · 값이 많은 관계
    종류 · 공통 속성 · 관계 칸(ADR 0108, `params.target`). 계획 → 사람 확정 → 적용. 화면과
    **같은 함수**(`ontology.routes.run_rename_job`)를 부른다."""
    user = _user(work)
    if not user.is_system_admin:
        raise Forbidden(code("JOBS", 21), "키 변경은 시스템 관리자만 합니다.")
    from app.modules.ontology import routes as ontology_routes

    return ontology_routes.run_rename_job(
        work.db, user, work.params, work.progress, job_id=work.job.id
    )


def ontology_move(work: Work) -> dict[str, Any]:
    """객체를 다른 타입으로 옮기기(ADR 0094) — 계획 → 사람 확정 → 적용. 화면과 같은 함수."""
    user = _user(work)
    if not user.is_system_admin:
        raise Forbidden(code("JOBS", 21), "객체 옮기기는 시스템 관리자만 합니다.")
    from app.modules.ontology import routes as ontology_routes

    return ontology_routes.run_move_job(
        work.db, user, work.params, work.progress, job_id=work.job.id
    )


def ontology_codebook(work: Work) -> dict[str, Any]:
    """선택할 값 이름 변경 · 코드표 승격 — 값이 있는 객체가 많은 타입(2026-12-19 점검,
    `params.target`). 계획 → 사람 확정 → 적용. 화면과 **같은 함수**
    (`ontology.routes.run_codebook_job`)를 부른다."""
    user = _user(work)
    if not user.is_system_admin:
        raise Forbidden(
            code("JOBS", 21), "선택할 값 이름 변경 · 코드표 승격은 시스템 관리자만 합니다."
        )
    from app.modules.ontology import routes as ontology_routes

    return ontology_routes.run_codebook_job(work.db, user, work.params, work.progress)


def objects_rewrite(work: Work) -> dict[str, Any]:
    """병합 · 참조 비우고 지우기 — 가리키는 기록이 많은 객체(인기 모델은 10만 건). 요청 경로와
    같은 검사 · 같은 함수(`objects.routes.run_rewrite_job`)."""
    # 객체 라우터가 이 모듈을 거쳐 작업을 넣는다 — 서로 부르므로 여기서 늦게 읽는다.
    from app.modules.objects import routes as objects_routes

    return objects_routes.run_rewrite_job(work.db, _user(work), work.params, work.progress)


def objects_photos(work: Work) -> dict[str, Any]:
    """사진 일괄 업로드 — zip 의 사진을 파일 이름으로 객체를 찾아 파일 속성에 붙인다
    (`objects/photos.py`). 계획 → 사람 확정 → 적용. 권한은 객체마다 본다(못 고치는 객체는
    계획에 「권한 없음」)."""
    from app.modules.objects import photos

    # **파일로 연다** — zip 은 2GB 까지라(`job_photos_max_bytes`) 통째로 메모리에 올리지
    # 않는다. 저장소(`_jobs/`)의 큰 것은 그 파일을, DB 의 작은 것은 그 바이트를 같은 모양으로.
    with work.open_input() as source:
        return photos.run(work.db, _user(work), work.params, source, progress=work.progress)


def documents_push(work: Work) -> dict[str, Any]:
    """문서 올리기 — zip 하나(목록 · 마크다운 · 그림)로 여러 객체의 문서 칸에 본문을 쓴다
    (`objects/docpush.py`, ADR 0099). 계획 → 사람 확정 → 적용. 정제 키트의 `document_push` 가
    zip 을 만들어 넣는다 — 본문이 모델의 도구 인자를 거치지 않는다."""
    from app.modules.objects import docpush

    with work.open_input() as source:
        return docpush.run(work.db, _user(work), work.params, source, progress=work.progress)


# --- 부서 통폐합 -----------------------------------------------------------------


def workspace_reassign(work: Work) -> dict[str, Any]:
    """부서 자료 이동(통폐합의 앞 단계) — 계획은 무엇이 몇 건 옮겨지나 · 무엇이 막히나만 세고,
    적용이 **이 작업의 트랜잭션 하나에서** 옮긴다(`workspaces/services.reassign`).

    **커밋하지 않는다** — 워커가 끝에서 한 번 하고, 그 커밋이 「아직 내 작업인가」 를 같은
    조건으로 본다(`services.run` 의 `_owned`). 나눠 커밋하면 실패 · 취소한 통폐합이 반쯤 옮긴
    부서를 남긴다 — 절반만 옮겨진 부서는 어디까지 됐는지 화면으로 알 수 없다. 대신 객체는
    덩어리마다 진행률을 적고(`work.progress`) 거기서 취소 · 빼앗김이 난다 — 커밋 전이라
    롤백이고 아무것도 안 옮겨진다.

    **시스템 관리자만**(`admin_only` — 워커가 돌리기 전에 다시 본다). 일반 작업 API 로는 못
    넣는다(`public` 아님) — 전용 경로(`POST /api/workspaces/{slug}/reassign`)가 부서 · 종류를
    넣는 순간에 본다.

    ⚠️ 옮길 종류는 `register_workspace_content` 로 등록된 것이다 — **워커도 앱과 같은 조립을
       거친다**(`app/worker.py` 의 `_assemble`). 안 거치면 워커에는 등록이 하나도 없어 「멤버」
       말고는 다 「옮길 수 없는 종류」 가 된다(시험은 앱을 띄운 프로세스에서 워커를 돌려 이것을
       못 본다).
    """
    from app.modules.workspaces import services as workspace_services

    slug = str(work.params.get("slug") or "")
    target = str(work.params.get("target_slug") or "")
    picked = [str(one) for one in work.params.get("kinds") or []]
    if not work.params.get("apply"):
        work.progress("계획", 0, 0)
        return workspace_services.plan_reassign(
            work.db, slug=slug, target_slug=target, kinds=picked
        )
    return workspace_services.reassign(
        work.db,
        slug=slug,
        target_slug=target,
        kinds=picked,
        actor=_user(work),
        progress=work.progress,
        fingerprint=work.params.get("fingerprint"),
    )


# `public` — 일반 작업 API 로 넣는 것은 일괄 입력 둘(MCP · 정제 도구가 파일을 올린다)과 고아
# 파일 정리(서버 화면 · MCP)뿐이다. 나머지는 전용 경로로만. 사진 일괄 업로드도 전용 경로
# (`POST /api/objects/{type}/photos/import`)로만 — 그 경로가 타입 · 칸을 넣는 순간에 본다. 부서
# 자료 이동도 전용 경로(`POST /api/workspaces/{slug}/reassign`, 시스템 관리자)로만.
register(
    Kind("objects_import", "객체 일괄 입력", True, True, objects_import, True, public=True)
)
register(
    Kind(
        "objects_photos",
        "사진 일괄 업로드",
        True,
        True,
        objects_photos,
        max_file_setting="job_photos_max_bytes",
    )
)
register(
    Kind(
        "documents_push",
        "문서 올리기",
        True,
        True,
        documents_push,
        public=True,
        # 그림이 든 zip — 사진 일괄 업로드와 같은 상한.
        max_file_setting="job_photos_max_bytes",
    )
)
register(Kind("objects_rewrite", "병합 · 참조 비우고 지우기", False, False, objects_rewrite))
register(
    Kind("ontology_retype", "속성 종류 변경", False, True, ontology_retype, admin_only=True)
)
register(
    Kind("ontology_rename", "키 · slug 변경", False, True, ontology_rename, admin_only=True)
)
register(Kind("ontology_move", "객체 옮기기", False, True, ontology_move, admin_only=True))
register(
    Kind(
        "ontology_codebook",
        "선택할 값 이름 변경 · 코드표 승격",
        False,
        True,
        ontology_codebook,
        admin_only=True,
    )
)
register(Kind("relations_import", "관계 일괄 입력", True, True, relations_import, public=True))
register(Kind("bundle_import", "묶음 가져오기", True, True, bundle_import))
register(Kind("bundle_undo", "묶음 되돌리기", False, True, bundle_undo))
register(Kind("bundle_export", "묶음 내보내기", False, False, bundle_export, admin_only=True))
register(Kind("objects_export", "객체 내보내기", False, False, objects_export))
register(Kind("objects_census", "전수 집계", False, False, objects_census))
register(Kind("ontology_export", "온톨로지 통째로 내보내기", False, False, ontology_export))
register(Kind("relations_export", "관계 내보내기", False, False, relations_export))
# 데이터 이관(ADR 0104) — 셋 다 시스템 관리자만, 전용 경로(`/api/migration`)로만 넣는다. 계획의
# 적용은 따로 둔 종류(`migration_apply`)이고, 일반 적용 경로로는 받지 않는다(부서 맞춤표 ·
# 지문).
register(
    Kind(
        "migration_export",
        "데이터 이관 내보내기",
        False,
        False,
        migration_export,
        admin_only=True,
        # 꾸러미가 10GB 까지다(`job_migration_max_bytes`) — 디스크에 흘려 쓰는 데 몇 시간.
        max_seconds=24 * 3600,
    )
)
register(
    Kind(
        "migration_plan",
        "데이터 이관 가져오기",
        True,
        True,
        migration_plan,
        admin_only=True,
        max_file_setting="job_migration_max_bytes",
        apply_kind="migration_apply",
        apply_route="POST /api/migration/plans/{job_id}/apply",
        max_seconds=24 * 3600,
    )
)
register(
    Kind(
        "migration_apply",
        "데이터 이관 적용",
        True,
        False,
        migration_apply,
        admin_only=True,
        max_file_setting="job_migration_max_bytes",
        max_seconds=24 * 3600,
    )
)
register(
    Kind(
        "webhook_dispatch",
        "웹훅 보내기",
        False,
        False,
        webhook_dispatch,
        allow_system=True,
        # 한 바퀴가 스스로 2분에서 끊는다(`webhooks.RUN_BUDGET_SECONDS`) — 30분이면 멈춘
        # 것이다.
        max_seconds=30 * 60,
    )
)
register(
    Kind(
        "metrics_recompute",
        "지표 다시 계산",
        False,
        False,
        metrics_recompute,
        allow_system=True,
        admin_only=True,
        # 사람의 「다시 세기」 는 지표 여럿을 한 작업으로 전량 센다.
        max_seconds=6 * 3600,
    )
)
register(
    Kind(
        "graph_edge_counts",
        "그래프 선 굵기 세기",
        False,
        False,
        graph_edge_counts,
        allow_system=True,
        admin_only=True,
    )
)
# 지식 그래프 지도(ADR 0046) — 타이머(워커가 5분마다 `mapbuild.schedule`)가 넣고, 전체 다시
# 배치는 시스템 관리자가 전용 경로(`POST /api/graph/map/relayout`)로. 워커가 멎으면 다시 돌리지
# 않고, 취소하면 도는 질의까지 끊는다(ADR 0049 — 큰 설치에서 강제 종료가 되풀이됐다).
register(
    Kind(
        "graph_map_full",
        "지식 그래프 지도 전체 배치",
        False,
        False,
        graph_map_full,
        allow_system=True,
        admin_only=True,
        retries=False,
        stop_midway=True,
    )
)
register(
    Kind(
        "graph_map_append",
        "지식 그래프 지도 덧붙임",
        False,
        False,
        graph_map_append,
        allow_system=True,
        admin_only=True,
        retries=False,
        stop_midway=True,
    )
)
register(
    Kind(
        "graph_map_count",
        "지식 그래프 지도 집계",
        False,
        False,
        graph_map_count,
        allow_system=True,
        admin_only=True,
        retries=False,
        stop_midway=True,
    )
)
# 밤 그래프 계산(ADR 0067) — 타이머(워커가 5분마다 `calc.schedule`)가 넣고, 「지금 계산」 은
# 시스템 관리자가 전용 경로(`POST /api/graph/calc/run`)로. 메모리를 다 써 워커가 죽었을 수 있어
# 다시 돌리지 않고, 취소하면 도는 질의까지 끊는다(지도와 같다, ADR 0049).
register(
    Kind(
        "graph_calc",
        "그래프 계산(기대는 수 · 군집 · 비슷한 것 · 다리 역할)",
        False,
        False,
        graph_calc,
        allow_system=True,
        admin_only=True,
        retries=False,
        stop_midway=True,
    )
)


def data_rule_check(work: Work) -> dict[str, Any]:
    """데이터 규칙의 확인(ADR 0120) — 켜진 규칙 전부(타이머)이거나 하나(저장 직후 · 「지금
    확인」). 규칙 하나의 실패는 결과에 적고 다음 규칙으로 간다. 규칙마다 커밋한다."""
    from app.modules.rules import check

    return check.run(work.db, work.params, work.progress)


# 데이터 규칙의 확인 — 타이머(워커가 5분마다 `rules.check.schedule`)가 밤에 넣고, 저장 직후 ·
# 「지금 확인」 은 그 규칙을 고칠 수 있는 사람(부서 관리자도)이 전용 경로로. 취소하면 도는
# 질의까지 끊는다.
register(
    Kind(
        "data_rule_check",
        "데이터 규칙 확인",
        False,
        False,
        data_rule_check,
        allow_system=True,
        stop_midway=True,
    )
)
register(
    Kind(
        "metric_insights",
        "눈여겨볼 것 훑기",
        False,
        False,
        metric_insights,
        allow_system=True,
        admin_only=True,
    )
)
register(
    Kind(
        "datasource_sync",
        "데이터 소스 동기화",
        False,
        False,
        datasource_sync,
        allow_system=True,
        admin_only=True,
        # 처음 받기 · 전량 대조는 몇백만 줄을 읽는다.
        max_seconds=6 * 3600,
    )
)
register(
    Kind(
        "filestore_gc",
        "고아 첨부 파일 정리",
        False,
        True,
        filestore_gc,
        allow_system=True,
        admin_only=True,
        public=True,
    )
)
register(
    Kind(
        "workspace_reassign",
        "부서 자료 이동",
        False,
        True,
        workspace_reassign,
        admin_only=True,
    )
)
register(
    Kind(
        "datasource_sync_round",
        "데이터 소스 동기화(차례대로)",
        False,
        False,
        datasource_sync_round,
        allow_system=True,
        admin_only=True,
        max_seconds=6 * 3600,
    )
)
register(
    Kind(
        "core_subscription_sync",
        "코어 구독 동기화",
        False,
        False,
        core_subscription_sync,
        allow_system=True,
        admin_only=True,
    )
)


def semantic_sync(work: Work) -> dict[str, Any]:
    """뜻으로 찾기의 계산(ADR 0052) — 켠 타입의 객체를 뜻의 자리로 바꿔 둔다. 묶음마다 커밋한다
    (그 커밋마다 워커의 검사가 돈다). 끈 타입 · 지운 객체의 자리는 지운다. Ollama 에 닿지
    않으면
    실패로 끝나고 그 말이 작업 화면에 남는다 — 타이머는 한 시간 뒤에 다시 넣는다."""
    from app.modules.semantic import services as semantic
    from app.shared import embedding

    try:
        return semantic.run_sync(
            work.db,
            full=bool(work.params.get("full")),
            progress=work.progress,
            commit=work.db.commit,
        )
    except embedding.Unavailable as caught:
        raise Conflict(code("SEMANTIC", 3), str(caught)) from caught


# 뜻으로 찾기 — 관리 화면(켜기 · 「지금 다시 맞추기」)과 타이머(워커가 5분마다
# `semantic.schedule`)가 넣는다. 일반 작업 API 로는 못 넣는다.
register(
    Kind(
        "semantic_sync",
        "뜻으로 찾기 계산",
        False,
        False,
        semantic_sync,
        allow_system=True,
        admin_only=True,
        # 하루 한 번의 「전부」 는 CPU 의 Ollama 로 몇십만 객체를 뜻의 자리로 바꾼다.
        max_seconds=12 * 3600,
    )
)


def alias_suggest(work: Work) -> dict[str, Any]:
    """별칭 후보의 「이것 아닐까」 미리 셈(ADR 0074) — 셈할 줄을 많이 찾은 것부터 셈해 적는다.
    몇 줄마다 커밋하고(그 커밋마다 워커의 검사가 돈다), 10분이 지나거나 다른 작업이 기다리면
    거기서 멈춘다 — 남은 것은 타이머가 1분 뒤에 다시 넣는다."""
    from app.modules.objects import misses

    scope = work.params.get("scope")
    return misses.refresh(
        work.db,
        progress=work.progress,
        commit=work.db.commit,
        scope=str(scope) if scope is not None else None,
    )


# 별칭 후보의 「이것 아닐까」 — 타이머(워커가 1분마다 `misses.schedule`)만 넣는다. 줄마다 축
# 객체 · 별칭을 다 훑는 질의라 검토함 · 별칭 후보 창이 그 자리에서 셀 수 없었다(ADR 0073).
register(
    Kind(
        "alias_suggest",
        "별칭 후보의 「이것 아닐까」 계산",
        False,
        False,
        alias_suggest,
        allow_system=True,
        admin_only=True,
        # 스스로 10분에서 멈춘다(`misses.refresh`).
        max_seconds=3600,
    )
)


def mention_scan(work: Work) -> dict[str, Any]:
    """문서 속 이름 찾기(ADR 0122) — 찾을 차례인 문서(안 본 것 · 판이 바뀐 것 · 「전부」 의
    표시보다 먼저 본 것)를 오래 안 본 것부터 훑어 적는다. 몇 편마다 커밋하고, 10분이 지나거나
    다른 작업이 기다리면 멈춘다 — 남은 것은 타이머가 1분 뒤에 같은 표시로 이어 간다."""
    from datetime import datetime

    from app.modules.mentions import scan

    raw = work.params.get("mark")
    mark = datetime.fromisoformat(str(raw)) if raw else None
    return scan.run(work.db, mark=mark, progress=work.progress, commit=work.db.commit)


# 문서 속 이름 찾기 — 타이머(워커가 1분마다 `mentions.scan.schedule`)와 온톨로지 › 찾기 설정의
# 「지금 전부 찾기」 · 타입 설정이 넣는다. 본문은 고치지 않고 찾은 것만 적는다.
register(
    Kind(
        "mention_scan",
        "문서 속 이름 찾기",
        False,
        False,
        mention_scan,
        allow_system=True,
        admin_only=True,
        # 스스로 10분에서 멈춘다(`scan.run`).
        max_seconds=3600,
    )
)


def mention_scan_document(work: Work) -> dict[str, Any]:
    """문서 화면의 「지금 찾기」(ADR 0122) — 그 문서 하나를 찾는다. 요청 안에서 찾으면 큰 본문
    하나가 웹 프로세스를 묶었다(C2, 2026-12-19)."""
    from app.modules.mentions import scan

    return scan.run_document(
        work.db, uuid.UUID(str(work.params["object_id"])), str(work.params["key"])
    )


# 「지금 찾기」 — 그 문서를 수정할 수 있는 사람이 넣는다(`mentions.services.scan_now`).
# 한 편이라 몇 초면 끝난다.
register(
    Kind(
        "mention_scan_document",
        "문서 속 이름 찾기(문서 하나)",
        False,
        False,
        mention_scan_document,
        max_seconds=600,
    )
)


def review_apply(work: Work) -> dict[str, Any]:
    """검토함의 큰 묶음(ADR 0027) — 요청 경로와 **같은 함수**(`review.services.apply`)를 같은
    지문으로. 항목마다 원래 기능으로 처리하고 그 커밋마다 워커의 검사가 돈다(`work.db`). 멈추면
    그때까지 한 것은 남고 결정 기록에 있다 — 묶음 복원으로 되돌린다."""
    # 검토함이 이 모듈을 거쳐 작업을 넣는다 — 서로 부르므로 여기서 늦게 읽는다.
    from app.modules.review import services as review_services

    return review_services.run_job(work.db, _user(work), work.params, work.progress)


# 검토함 — 계획(미리 보기)은 요청 안에서 사람이 이미 봤다. 적용만 작업이라 두 단계가 아니다.
register(Kind("review_apply", "검토함 일괄 확인", False, False, review_apply))


def review_bulk(work: Work) -> dict[str, Any]:
    """「전부 작업으로」(ADR 0075) — 화면이 읽는 상한(별칭 후보 200줄) 밖까지 **전부** 읽어
    미리 보고(결과 파일에 결정 전부 — 사람도 받아 본다), 확인하면 그 결정들을 같은 지문으로
    적용한다."""
    from app.modules.review import services as review_services

    user = _user(work)
    if not work.params.get("apply"):
        result, data = review_services.bulk_plan(work.db, user, work.params, work.progress)
        work.emit(
            name="검토함-전부-미리보기.csv", content_type="text/csv; charset=utf-8", data=data
        )
        return result
    parent = work.db.get(Job, work.job.parent_id) if work.job.parent_id else None
    stored = (
        work.db.get(JobFile, parent.output_file_id)
        if parent is not None and parent.output_file_id
        else None
    )
    if stored is None:
        raise Conflict(
            code("REVIEW", 9),
            "미리 보기의 결과 파일이 없습니다(7일이 지나 지워졌을 수 있습니다) — 다시 미리 "
            "보세요.",
        )
    decisions = review_services.bulk_decisions(files.read_bytes(stored))
    return review_services.bulk_apply(work.db, user, work.params, decisions, work.progress)


def review_auto(work: Work) -> dict[str, Any]:
    """검토함의 자동 확인(ADR 0075) — 켠 시스템 관리자의 이름으로, 근거가 충분할 때만, 밤마다
    상한까지. 결정은 묶음 하나로 남아 「복원」 으로 되돌린다."""
    from app.modules.review import services as review_services

    return review_services.run_auto(work.db, _user(work), work.params, work.progress)


# 검토함의 「전부 작업으로」 — 두 단계(미리 보기 → 사람 확인 → 적용). 전용 경로
# (`POST /api/review/bulk`)로 넣고 적용은 `POST /api/jobs/{id}/apply`.
register(Kind("review_bulk", "검토함 전부 확인", False, True, review_bulk))
# 검토함의 자동 확인 — 타이머(워커가 5분마다 `review.services.schedule_auto`)가 켠 사람의
# 이름으로 넣는다.
register(Kind("review_auto", "검토함 자동 확인", False, False, review_auto, admin_only=True))
