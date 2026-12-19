"""묶음 한 판을 **통째로 되돌린다.**

## 왜 있나

백필은 한 번에 수만 줄을 넣는다. 그 판이 틀렸을 때(원천의 열을 잘못 맞췄다, 정제 규칙이
틀렸다) 되돌릴 길이 없었다 — 화면에서 객체를 하나씩 고치는 것뿐이고, 수만 줄에는 그 길이
없다. 그래서 넣으면서 적어 둔 기록(`journal`)을 거꾸로 읽어 그 판만 되돌린다.

## 무엇을 지키나

- **거꾸로 읽는다.** 뒤 단계가 앞 단계의 것을 가리킨다(관계가 객체를, 무덤이 합친 것을).
  선을 먼저 끊어야 그 객체를 지울 수 있다.
- **그 사이 남이 고친 것은 안 되돌린다.** 지금 값이 우리가 넣은 값과 다르면 그 줄은 건너뛰고
  이유를 적는다 — 남의 변경을 조용히 덮는 것이 되돌리지 않는 것보다 나쁘다.
- **밖에서 가리키는 것이 생겼으면 안 지운다.** 이 판이 만든 객체를 그 뒤에 누가 참조했으면,
  지우면 그 참조가 빈 칸이 된다. 그 줄은 건너뛰고 무엇이 걸렸는지 적는다. 이 판이 만든 객체가
  가리키는 것도 그 객체가 **남으면** 센다 — 남을지 줄을 돌기 전에 아는 것(그 뒤 수정 · 병합)은
  먼저 가르고, 막는 것으로만 남는 객체가 이미 지운 같은 판 객체를 가리키면 그것을 알고 처음부터
  다시 센다(배치 차례로 결과가 갈리지 않게).
- **계획이 먼저다.** 다른 모든 일괄 작업과 같은 모양(`bulk.Plan`)으로 「무엇이 되돌아가나」
  를 보여 주고, 사람이 누르면 적용한다.
- **계획도 실제로 되돌려 보고 거둔다**(세이브포인트 — 묶음 가져오기의 미리 보기와 같다).
  뒤 줄은 앞 줄이 되돌린 것(참조 칸 · 별칭 · 선)을 보고 판정한다. 계획만 그것을 안 바꾸고
  셈하면 두 판정이 갈려, 계획을 확인하고 적용하는 길(지문)이 아무도 안 바꿨는데 매번 「그
  사이에 누군가 바꿨습니다」(JOBS-20)였다 — 새 기업을 가리키게 고친 툴을 되돌리면 계획은 그
  기업을 「가리켜 안 지웁니다」, 적용은 「지웁니다」(2026-12-19 점검).
- **적용은 전부 아니면 무다.** 오류 줄이 하나라도 있으면 앞 줄에서 바꾼 것까지 세이브포인트로
  되돌린다 — 예전에는 앞 줄의 지우기 · 되돌리기가 커밋되고 결과는 「적용 안 됨」 이라 말했다
  (`apply=true` 로 곧장 부르면 계획을 안 거친다, 2026-10-08).
- **끊었던 선을 다시 이을 때도 잇는 규칙을 지킨다**(관계 종류 · 허용 타입 · 개수 제약 ·
  순환). 그 사이 같은 선이 새로 이어졌으면 「그대로」 다 — 안 그러면 유일 제약에 걸려 그 판은
  영영 못 되돌린다. **선의 기간을 넓혀 되돌릴 때도** 새로 덮는 때의 개수 제약을 본다 — 판이
  닫은 끝날을 다시 열면 그 사이 그날부터로 연결한 다른 선과 「하나만」 이 둘이 된다. 적용은
  그 개수를 **세기 전에 제한 쪽 끝을 잠근다**(화면의 관계 추가와 같은 잠금) — 안 잠그던 때는
  그 틈에 화면이 같은 끝에 맺은 선과 서로 커밋 전 선을 못 보고 둘 다 넣었다(2026-12-19 점검).
- **이 판이 연결한 선도 그 뒤에 수정됐으면 안 해제한다** — 만든 객체와 같은 잣대(수정 시각,
  원 표와 잇는 선은 수정 기록)다. 남기는 선은 막는 것으로 센다(그 끝의 객체를 안 지운다).
- **덮어쓴 판을 되돌리면 「사람이 고친 칸」 표시도 돌린다** — 값만 돌리면 담당자의 값이
  돌아와도 표시가 없어, 다음 적재가 그 값을 알림 없이 다시 덮는다.
- **합치기는 되돌리지 않는다.** 합치기는 참조를 옮긴 것이라 자동으로 풀면 어느 참조가
  원래 어느 쪽 것이었는지 알 수 없다 — 그 줄은 이유를 적고 사람에게 넘긴다. 무덤의 병합은
  넣을 때 표시 줄(`journal.merged`)을 남겨 계획에 「그대로」 로 선다 — 안 남기던 때는 계획
  어디에도 안 나왔다(2026-12-19 점검).
- **다른 객체가 병합된 객체는 이 판이 만든 것이어도 안 지운다.** 병합은 이긴 쪽 행을 안 고칠
  수 있어(별칭 · 첨부 · 지켜보기만 옮긴다) 수정 시각 · 가리키는 것으로는 안 보이고, 지우면
  진 쪽에서 옮겨 온 것이 함께 사라지는데 진 쪽은 「병합된 객체」 라 되살릴 수도 없다.
- **식별자를 되돌리면 식별자 이력(`previous_keys`)도 되돌린다** — 판이 쓴 식별자를 이력에
  붙이고 되돌릴 식별자는 뺀다(이력 되돌리기와 같다). 판이 옛 식별자를 남긴 별칭도 식별자가
  돌아갈 때 함께 뺀다. 안 그러면 새 식별자를 받아 간 쌍둥이 · 코어 구독이 같은 객체를 둘
  갖는다.
- **되돌리면 다른 객체와 겹치거나 사라진 것을 가리키는 줄은 안 되돌린다.** 판이 비운 식별자 ·
  유일 값을 그 뒤 다른 객체가 가져갔으면 되살리면 같은 값이 둘이 되고, 판 전 참조가 그 사이
  삭제 · 병합된 객체를 가리키면 되살리면 빈 칸이 된다 — 그 줄은 「그대로」 로 이유를 적는다
  (이력 되돌리기 · 되살리기와 같은 검사). 적용은 그 값을 쓰는 타입을 먼저 잠근다(`keylock`).
- **줄은 잠그고 읽는다**(판도). 읽은 값으로 「그 사이 바뀌었나」 를 보고 통째로 쓰므로, 안
  잠그면 보고 쓰는 그 틈에 커밋된 화면 저장을 덮는다. 적용은 이 판이 만들거나 고칠 객체의
  줄을 개수 제약의 끝과 함께 **줄을 돌기 전에 한 id 차례로** 잡고 선의 줄은 그 뒤에 잡는다 —
  끝만 먼저 잡고 객체는 줄마다 잡던 때는 객체 줄을 id 차례로 잡는 다른 쓰기(관계 파일 적용 ·
  일괄 수정 · 병합)와 서로 기다려 한쪽이 교착으로 끊겼다(2026-12-19 검토).
- **되돌리는 사람에게 가린 칸(열람 제한, ADR 0112)은 지금 값 그대로 둔다** — 이력 되돌리기와
  같다. 못 보는 값을 판 전 값으로 덮는 것도 그 값을 다루는 일이다. 그 칸만 바뀐 줄은
  「그대로」 다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.audit.models import AuditEntry
from app.modules.bundles import journal
from app.modules.bundles.models import BundleRun, BundleUndoEntry
from app.modules.flows import services as flow_services
from app.modules.objects import aliases, bulk, humanedits, keylock, lifecycle
from app.modules.objects import edges as edge_rule
from app.modules.objects import keys as key_history
from app.modules.objects import links as link_rule
from app.modules.objects import relations as rel
from app.modules.objects.models import ObjectInstance, ObjectLink, ObjectRef, ObjectRelation
from app.modules.objects.services import (
    audit_state,
    properties_of,
    require_key_free,
    require_refs_exist,
    require_unique_properties,
    stored_text,
)
from app.modules.ontology import interfaces, managed
from app.modules.ontology.models import ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import InvalidValue, check_value, object_ref_ids
from app.shared import audit, viewlimits
from app.shared.batches import any_of, chunks
from app.shared.errors import AppError, Forbidden, NotFound, code
from app.shared.permissions import require_owner_edit
from app.shared.text import compare_key

#: 한 질의에 담을 id 수 — 수만 개를 한 `IN` 에 넣으면 계획 수립이 먼저 느려진다.
CHUNK = 500

#: 남는 줄을 그 만든 줄에서야 안 객체 때문에 **처음부터 다시 셈하는** 최대 횟수(`run_undo`).
#: 한 번이면 대개 풀린다 — 그렇게 남긴 같은 판 객체가 또 다른 같은 판 객체를 거꾸로 가리킬
#: 때만 한 번 더 든다. 셀 때마다 판 전체를 다시 되돌려 보므로 끝없이 세지 않고, 넘으면 그 줄을
#: 오류로 둔다(사람이 그 칸을 정리하고 다시 되돌린다).
_RECOUNTS = 3

#: 되돌리기가 줄(객체 · 선)을 읽을 때의 잠금 — `FOR NO KEY UPDATE`, 되돌림이 쓰는 UPDATE 가
#: 어차피 잡는 바로 그 잠금이다. 화면 고치기 · 이력 되돌리기(`FOR UPDATE`)와 다른 쓰기는 이것을
#: 기다리고, 그 객체를 가리키는 줄을 넣는 쪽(관계 · 별칭 · 지켜보기 — 외래키 검사가 `FOR KEY
#: SHARE` 를 잡는다)은 안 막는다. `FOR UPDATE` 면 수만 줄을 되돌리는 몇 분 동안 그 객체들에
#: 선 하나 못 잇는다.
_ROW_LOCK: dict[str, Any] = {"key_share": True}


@dataclass
class Outcome:
    run: BundleRun
    plan: bulk.Plan
    applied: bool = False

    @property
    def ok(self) -> bool:
        return self.plan.ok


@dataclass
class _Context:
    """한 판을 되돌리는 동안 줄마다 다시 읽지 않을 것."""

    run: BundleRun
    now: datetime
    """이 트랜잭션의 `now()` — 이 되돌리기가 고친 행의 `updated_at` 이 이것이다."""
    types: dict[uuid.UUID, ObjectType]
    kinds: dict[str, RelationType]
    """관계 종류 — slug 로. 선을 다시 이을 때 규칙(허용 타입 · 개수 제약 · 순환)을 본다."""
    ends: interfaces.Ends | None = None
    """허용 타입 판정에 쓰는 정의 — 처음 쓸 때 한 번 읽는다(줄마다 읽으면 수만 번이다)."""
    flows: dict[uuid.UUID, flow_services.Recorder] = field(default_factory=dict)
    """타입마다 상태 흐름의 기록(ADR 0121) — 흐름은 타입마다 한 번 읽는다."""
    stamps: dict[uuid.UUID, datetime] = field(default_factory=dict)
    """객체마다 **이 되돌리기가 처음 고치기 전의** `updated_at` — 앞 줄(고침 · 별칭)이 고치면
    그 객체의 `updated_at` 이 `now` 가 되어, 판 뒤에 남이 고쳤다는 흔적이 지워진다. 이 판이
    만든 객체는 줄을 돌기 전에 심는다(`_kept_before`) — 다시 셀 때마다 비우고 다시 심는다."""
    defs: dict[uuid.UUID, list[PropertyDef]] = field(default_factory=dict)
    """타입마다 속성 정의 — 줄마다 읽으면 수만 번이다."""
    edited: set[uuid.UUID] = field(default_factory=set)
    """이 판이 연결한 관계(두 표) 가운데 **그 뒤에 수정된 것** — 해제하지 않는다
    (`_edited_since`). 줄을 돌기 전에, 이 되돌리기가 무엇이든 고치기 전에 한 번 가른다."""
    held: frozenset[tuple[str, uuid.UUID]] | None = None
    """적용이 줄을 돌기 전에 잠근 개수 제약의 끝 — (관계 종류 slug, 끝)(`_hold_counted_ends`).
    계획은 None 이다 — 해 보고 거둘 뿐이라 끝을 잠그지 않는다(`_hold_counted`)."""

    def stamp(self, row: ObjectInstance) -> None:
        """그 객체를 고치기 직전에 부른다 — 처음 한 번만 적는다."""
        self.stamps.setdefault(row.id, row.updated_at)

    def defs_of(self, db: Session, type_id: uuid.UUID) -> list[PropertyDef]:
        found = self.defs.get(type_id)
        if found is None:
            found = self.defs[type_id] = properties_of(db, type_id)
        return found

    def ends_of(self, db: Session) -> interfaces.Ends:
        if self.ends is None:
            self.ends = interfaces.load_ends(db)
        return self.ends

    def flows_of(self, db: Session, user: User, type_id: uuid.UUID) -> flow_services.Recorder:
        found = self.flows.get(type_id)
        if found is None:
            found = flow_services.Recorder(db, type_id, path="revert", user=user)
            self.flows[type_id] = found
        return found


def recent(db: Session, user: User, *, limit: int = 30) -> list[BundleRun]:
    """최근 판들 — 시스템 관리자는 전부, 나머지는 자기가 넣은 것."""
    stmt = select(BundleRun).order_by(BundleRun.at.desc(), BundleRun.id.desc()).limit(limit)
    if not user.is_system_admin:
        stmt = stmt.where(BundleRun.actor_id == user.id)
    return list(db.scalars(stmt))


def undo_counts(db: Session, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """판마다 **되돌릴 줄이 몇 개 남았나** — 목록이 「되돌릴 수 있다」 를 말하는 근거.

    보관 기간이 지나면 줄을 지운다(판은 남는다) — 그때 「되돌리기」 를 내밀면 눌러 본 뒤에야
    안 된다는 것을 안다. 무덤의 병합 표시 줄(`journal.merged`)도 안 센다 — 되돌리지 않는
    줄이라, 병합만 한 판을 되돌리면 「되돌림 0건」 으로 그 판이 되돌린 것이 될 뿐이다.
    """
    if not run_ids:
        return {}
    rows = db.execute(
        select(BundleUndoEntry.run_id, func.count())
        .where(BundleUndoEntry.run_id.in_(run_ids), BundleUndoEntry.action != "merge")
        .group_by(BundleUndoEntry.run_id)
    )
    return {run_id: int(count) for run_id, count in rows}


def find(db: Session, user: User, run_id: uuid.UUID) -> BundleRun:
    run = db.get(BundleRun, run_id)
    if run is None:
        raise NotFound(code("BUNDLES", 30), "그 판을 찾을 수 없습니다.")
    if not user.is_system_admin and run.actor_id != user.id:
        # 남의 판을 되돌리는 것은 남의 일을 지우는 것이다 — 그 판을 넣은 사람이나
        # 시스템 관리자가 한다.
        raise Forbidden(
            code("BUNDLES", 31), "그 판을 넣은 사람이나 시스템 관리자가 되돌립니다."
        )
    return run


def entries_of(db: Session, run: BundleRun) -> list[BundleUndoEntry]:
    """**거꾸로** — 넣은 차례의 반대로 되돌린다."""
    return list(
        db.scalars(
            select(BundleUndoEntry)
            .where(BundleUndoEntry.run_id == run.id)
            .order_by(BundleUndoEntry.seq.desc())
        )
    )


def run_undo(
    db: Session,
    user: User,
    run: BundleRun,
    *,
    apply: bool = False,
    on_progress: bulk.Progress = None,
) -> Outcome:
    """무엇이 되돌아가나 — `apply` 면 그대로 되돌린다. **커밋은 부르는 쪽이 한다.**

    계획도 적용과 **같은 일을 하고** 끝에 거둔다 — 줄의 판정이 앞 줄이 되돌린 것에 달려 있어서,
    안 해 보고 셈하면 계획과 적용이 갈린다(모듈 설명)."""
    out = Outcome(run=run, plan=bulk.Plan())
    # **판을 잠그고 다시 읽는다** — 「이미 되돌렸나」 를 잠금 아래에서 본다. 안 잠그면 워커가
    # 둘인 설치에서 같은 판의 적용 둘이 함께 「아직」 을 보고 둘 다 되돌렸다(2026-12-19 점검).
    # 같은 판의 둘째는 첫째가 끝날 때까지 기다렸다가 「이미 되돌린 판입니다」 를 본다. 판 행은
    # 이 되돌리기 말고는 아무도 안 고치므로 자문 잠금(`keylock`)보다 먼저 잡아도 서로 안
    # 기다린다.
    db.refresh(run, with_for_update=True)
    if run.undone_at is not None:
        out.plan.errors.append(
            f"이미 되돌린 판입니다({run.undone_at:%Y-%m-%d %H:%M}). {run.undo_note}".strip()
        )
        return out
    entries = entries_of(db, run)
    if not entries:
        out.plan.errors.append(
            "되돌릴 기록이 없습니다 — 보관 기간이 지나 지웠거나, 아무것도 안 바뀐 판입니다."
        )
        return out

    # 먼저 선 · 별칭을 되돌리고(거꾸로 읽으므로 자연히 먼저 온다), 객체는 그 뒤다.
    created = {
        one.target_id
        for one in entries
        if one.table_name == "objects" and one.action == "create"
    }
    # **이 되돌리기가 끊을 선은 막는 것으로 세지 않는다.** 앞 줄에서 이미 끊은 선은 계획도
    # 실제로 끊어 보므로 안 보이지만, 다시 이을 때(`_relink_refusal`)는 아직 안 끊은 — 뒤
    # 줄에서 곧 끊을 — 선이 남아 있다. 무덤의 지우기(`tombstones`)도 같은 잣대로 센다
    # (`blockers`).
    lines = {
        one.target_id
        for one in entries
        if one.table_name in ("object_relations", "object_links") and one.action == "create"
    }
    ctx = _Context(
        run=run,
        now=db.execute(select(func.now())).scalar_one(),
        types={one.id: one for one in db.scalars(select(ObjectType))},
        kinds={one.slug: one for one in db.scalars(select(RelationType))},
    )
    if apply:
        # **되살릴 식별자 · 유일 값의 타입을 먼저 잠근다**(혼자 쓰기, 번호 차례 — 줄 잠금보다
        # 먼저, `keylock` 의 차례). 줄마다 「지금 다른 객체가 쓰나」 를 본 뒤 쓰기까지 그
        # 값으로 만들기 · 고치기가 끼지 못하게. 계획은 안 잠근다 — 거둘 쓰기로 그 타입의
        # 만들기를 몇 분씩 세우지 않는다(묶음 가져오기의 미리 보기와 같다). 적용이 다시 본다.
        keylock.hold_types(db, _guarded_types(db, entries, ctx))
        # **개수 제약을 셀 끝을 먼저 잠근다**(다시 이을 선 · 기간을 넓혀 되돌릴 선의 제한 쪽 끝
        # — 화면의 관계 추가와 같은 잠금, `relations.require_cardinality`). 안 잠그고 세던 때는
        # 그 틈에 화면이 같은 끝에 맺은 선과 서로 커밋 전 선을 못 보고 둘 다 넣어 「하나만」 이
        # 둘이 됐다(2026-12-19 점검). 세이브포인트 **밖에서** — 다시 셈할 때 거두는
        # 세이브포인트가 그 잠금까지 풀지 않게. **이 판이 만들거나 고친 객체의 줄도 끝과 함께
        # 한 id 차례로** 잡고(`_kept_before` · `_object` · `_alias` 가 어차피 쥘 줄), 이 판이
        # 연결한 관계의 줄(`_edited_since`)보다 먼저 잡는다 — 관계 파일 적용 · 일괄 수정 ·
        # 병합도 객체 줄을 id 차례로 한 번에, 선의 줄을 뒤에 잡는다. 끝만 먼저 잡고 고친 객체는
        # 줄마다(기록의 역순, 선의 줄 뒤) 잡던 때는, 그 틈에 객체 줄을 id 차례로 잡는 그
        # 쓰기들과 서로 기다려 한쪽이 교착으로 통째로 되돌아갔다(2026-12-19 검토).
        ctx.held = _hold_counted_ends(db, entries, ctx)
    # 이 판이 만든 객체끼리 가리키는 칸은 막는 것으로 안 센다(함께 지울 것, `doomed`). **남을
    # 것은 뺀다** — 줄을 돌기 전에 정해지는 것은 먼저(`_kept_before`), 막는 것이 있어 남는 것은
    # 그 만든 줄에서(`_undo_lines`). 그래도 남는 줄을 그 만든 줄에서야 안 객체가 그보다 먼저 온
    # 같은 판 객체를 가리키면, 그 객체를 남을 것으로 알고 **처음부터 다시 셈한다**(`late`).
    late: set[uuid.UUID] = set()
    recounts = 0
    while True:
        # **그 뒤에 수정된 관계는 해제하지 않는다** — 그 판정을 줄을 돌기 전에 한 번 하고,
        # 남길 관계는 「이 되돌리기가 해제할 선」(`cut`)에서 뺀다. 그 관계의 줄보다 먼저 오는
        # 줄(거꾸로 읽는다)이 그것을 막는 것으로 세야 한다 — 다시 연결의 개수 제약 · 순환,
        # 양끝 객체의 지우기(`blockers`). 안 빼면 관계는 남기고 그 끝의 객체만
        # 지웠다(2026-12-19 점검). 만든 객체도 같다 — 그 뒤에 수정된 것 · 다른 객체가 병합된
        # 것은 먼저 뺀다. 거꾸로 읽으므로 그 객체의 만든 줄이 그것이 가리키는 같은 판 객체의
        # 줄보다 늦게 올 수 있다(앞 배치에서 만든 툴을 그 뒤 사람이 뒤 배치의 기업으로 이었다)
        # — 그 만든 줄에서야 빼면 기업은 이미 「함께 지울 것」 끼리의 참조로 보고 지운
        # 뒤였다(2026-12-19 점검). 둘 다 줄을 잠그고 읽으므로 세이브포인트 **밖에서** 가른다
        # — 다시 셈할 때 거두는 세이브포인트가 그 잠금까지 풀지 않게.
        ctx.stamps = {}
        ctx.edited = _edited_since(db, run, entries)
        cut = lines - ctx.edited
        doomed = created - late - _kept_before(db, ctx, created)
        start = set(doomed)
        # **계획도 적용도 세이브포인트 안에서 실제로 되돌린다** — 줄마다 flush 하므로, 뒤 줄이
        # 오류면 앞 줄이 이미 DB 에 있다. 워커는 결과가 무엇이든 커밋하므로 여기서 거둬야
        # 전부 아니면 무가 된다. 계획은 늘 거둔다 — 감사 기록 · 바깥 알림(`events`)도 함께
        # 버려진다.
        savepoint = db.begin_nested()
        out.plan.rows = _undo_lines(
            db, user, entries, ctx, doomed=doomed, cut=cut, on_progress=on_progress
        )
        # **다 돈 뒤에 본다 — 남는 객체의 칸이 이 되돌리기가 지운 객체를 가리키나.** 막는 것
        # (관계 · 원 표 선 · 밖의 참조)으로만 남는 만든 객체는 그 만든 줄에 닿아서야 남는 줄을
        # 안다. 그 줄보다 먼저 온 같은 판 객체를 이미 지웠으면 그 객체를 남을 것으로 알고
        # 처음부터 다시 셈한다 — 남을 것이 늘면 가리켜 막는 것도 늘 뿐이라 그 객체는 다시 세도
        # 남고, 셀 때마다 `late` 가 는다. 오류로 두지 않는 까닭: 배치 차례가 반대인 판(남는
        # 객체의 만든 줄이 먼저 온다)은 같은 일에서 둘 다 남긴다 — 차례로 결과가 갈리면 안
        # 된다.
        dangling = _dangling(db, entries, out.plan.rows)
        more = {one for holders in dangling.values() for one in holders} & start
        if not more or recounts == _RECOUNTS:
            break
        savepoint.rollback()
        late |= more
        recounts += 1
    # 다시 셈해도 못 푼 것(이 판이 만들지 않은 객체가 가리킨다 — 줄의 판정상 생기지 않는다 ·
    # 다시 셀 만큼 다 셌다)은 그 지운 줄을 오류로 둔다 — 전부 거둔다.
    _refuse_dangling(entries, out.plan.rows, dangling)
    if not apply or not out.plan.ok:
        # 계획이거나 오류 줄이 있으면 **아무것도 안 바꾼다** — 앞 줄에서 지운 객체 · 끊은
        # 선까지 되돌린다. 결과의 줄은 그대로 두어 무엇이 되고 무엇이 막았는지 읽게 한다.
        savepoint.rollback()
        return out
    savepoint.commit()
    run.undone_at = datetime.now(UTC)
    run.undone_by_id = user.id
    counts = out.plan.counts
    moved = counts.get("delete", 0) + counts.get("update", 0) + counts.get("create", 0)
    run.undo_note = f"되돌림 {moved}건 · 건너뜀 {counts.get('unchanged', 0)}건"[:500]
    audit.record(
        db,
        summary=True,
        action="bundle.undo",
        actor=user,
        target_table="bundle_runs",
        target_id=run.id,
        target_label=run.label or "묶음",
        changes={"counts": dict(counts), "ran_at": run.at.isoformat()},
        reason="묶음 한 판 되돌리기",
    )
    out.applied = True
    return out


def _undo_lines(
    db: Session,
    user: User,
    entries: list[BundleUndoEntry],
    ctx: _Context,
    *,
    doomed: set[uuid.UUID],
    cut: set[uuid.UUID],
    on_progress: bulk.Progress,
) -> list[bulk.RowPlan]:
    """줄을 거꾸로 돌며 **실제로 되돌린다** — 줄마다 하나, `entries` 와 같은 차례. 거두는 것은
    부르는 쪽이다(세이브포인트). `doomed` 는 돌면서 줄어든다 — 남기로 한 만든 객체를 뺀다."""
    rows: list[bulk.RowPlan] = []
    total = len(entries)
    for done, entry in enumerate(entries, start=1):
        if on_progress is not None and (done % 200 == 0 or done == total):
            on_progress("되돌리기", done, total)
        if entry.table_name == "object_relations":
            rows.append(_relation(db, user, entry, done, ctx, cut=cut))
        elif entry.table_name == "object_links":
            rows.append(_link(db, user, entry, done, ctx))
        elif entry.table_name == "object_aliases":
            rows.append(_alias(db, user, entry, done, ctx.types, ctx))
        elif entry.table_name == "objects" and entry.action == "merge":
            rows.append(_merge_marker(entry, done))
        elif entry.table_name == "objects":
            planned = _object(db, user, entry, done, ctx.types, ctx, doomed=doomed, cut=cut)
            if entry.action == "create" and planned.action in ("unchanged", "error"):
                # **남는 객체가 가리키는 것은 막는 것으로 센다** — 이 판이 만든 툴이 그 뒤
                # 고쳐져 남는데, 그 툴이 가리키는 같은 판의 기업을 「함께 지울 것」 끼리의
                # 참조로 보고 지웠다. 남은 툴의 칸이 지운 객체를 가리켰다(2026-12-19 점검).
                # **만든 줄에서만** 뺀다 — 고침 줄이 「그대로」 여도 그 객체는 뒤에 오는 만든
                # 줄이 지울 수 있다. 고침 줄에서 빼던 때는 그 객체만 가리키던 같은 판의
                # 객체를 「가리켜 안 지웁니다」 로 남기고 정작 그 객체는 지웠다.
                doomed.discard(entry.target_id)
            rows.append(planned)
        else:  # pragma: no cover - 표가 늘면 여기 온다
            rows.append(
                bulk.RowPlan(
                    row=done,
                    action="error",
                    label=entry.label,
                    message=f"되돌릴 줄을 읽을 수 없습니다: {entry.table_name}",
                )
            )
    return rows


# --- 줄마다 -----------------------------------------------------------------------


def _period_of(state: dict[str, Any]) -> tuple[date | None, date | None]:
    """되돌릴 기록의 유효 기간(ISO 글자) → 날짜. 없으면 (None, None) — 기간 없는 선."""
    found: list[date | None] = []
    for name in ("valid_from", "valid_to"):
        raw = state.get(name)
        found.append(date.fromisoformat(str(raw)) if raw else None)
    return found[0], found[1]


def _pin_of(state: dict[str, Any]) -> dict[str, Any]:
    """되돌릴 기록의 고정(ISO 글자) → 선의 두 칸. 없으면 둘 다 None — 계보 아닌 선 · 이 판 전의
    기록."""
    raw = state.get("pinned_at")
    return {
        "pinned_revision": state.get("pinned_revision") if raw else None,
        "pinned_at": datetime.fromisoformat(str(raw)) if raw else None,
    }


def _stale(current: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """우리가 넣은 값과 **지금 값이 다른 칸** — 있으면 그 사이 남이 고친 것이다."""
    return [key for key, value in after.items() if current.get(key) != value]


def _object(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    types: dict[uuid.UUID, ObjectType],
    ctx: _Context,
    *,
    doomed: set[uuid.UUID],
    cut: set[uuid.UUID],
) -> bulk.RowPlan:
    # **잠그고 다시 읽는다** — 읽은 값으로 「그 사이 바뀌었나」(`_stale` · `updated_at`)를 보고
    # 칸을 통째로 쓰므로, 안 잠그면 보고 쓰는 그 틈에 커밋된 화면 저장을 판 전 값으로 덮었다
    # (화면 고치기 · 이력 되돌리기의 `lock=True` 와 같다, 2026-12-19 점검). 세션에 이미 실린
    # 줄이어도 잠근 뒤의 값으로 다시 채운다(`populate_existing`). 적용은 이 줄을 줄을 돌기 전에
    # 끝과 한 id 차례로 이미 잡았다(`_hold_counted_ends`) — 여기서는 기다리지 않는다.
    row = db.get(
        ObjectInstance, entry.target_id, with_for_update=_ROW_LOCK, populate_existing=True
    )
    if row is None or row.deleted_at is not None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="이미 없습니다"
        )
    object_type = types.get(row.type_id)
    if object_type is None:  # pragma: no cover - 타입이 사라졌다
        return bulk.RowPlan(
            row=index, action="error", label=entry.label, message="타입이 없어졌습니다"
        )
    refused = _refusal(db, user, row, object_type, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    if entry.action == "create":
        # **다른 객체가 병합된 객체는 안 지운다** — 병합은 채울 빈 칸 · 설명이 없으면 이긴 쪽
        # 행을 안 고치고 진 쪽의 별칭 · 첨부 · 지켜보기만 옮겨, 아래 두 잣대(수정 시각 ·
        # 가리키는 것)에 안 걸렸다. 담당자가 손으로 만든 중복을 이 판이 만든 객체에 병합해 둔
        # 뒤 되돌리면 「이 판이 만든 객체입니다 — 지웁니다」 로만 보여 지웠고, 옮겨 온 사진 ·
        # 별칭이 함께 화면에서 사라졌는데 진 쪽은 「병합된 객체」 라 되살릴 수도 없었다
        # (OBJECTS-0164, 2026-12-19 점검). 같은 판의 무덤이 병합한 것도 같다.
        merged = _merged_in(db, row.id)
        if merged:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                object_id=row.id,
                message=(
                    f"다른 객체 {merged}건이 이 객체에 병합돼 있어 삭제하지 않습니다 — "
                    "삭제하면 병합된 객체에서 옮겨 온 별칭 · 첨부도 함께 화면에서 사라집니다. "
                    "병합은 되돌리지 않으니 필요하면 화면에서 직접 정리합니다"
                ),
            )
        # 이 되돌리기가 앞 줄에서 고친 객체는 **고치기 전 시각**으로 본다 — 지금 시각으로 보면
        # 같은 판이 만들고 또 고친 객체를 그 뒤 사람이 고쳤어도, 고침 줄을 되돌리는 순간 그
        # 흔적이 지워져 함께 지웠다(2026-12-19 점검). 줄을 돌기 전에 읽어 둔 시각
        # (`_kept_before`)이 먼저다 — 그때 이미 같은 잣대로 「함께 지울 것」 에서 뺐다.
        if _changed_since(ctx.stamps.get(row.id, row.updated_at), ctx):
            # **만든 객체도 남이 고쳤으면 안 지운다** — 지우면 그 사람의 변경이 함께 사라진다.
            # 만든 줄에는 「넣은 값」 이 안 적혀 있어 칸마다 견줄 수 없고, 그 판보다 뒤에
            # 고쳐졌는지(`updated_at`)로 본다(2026-10-08). 이 되돌리기가 방금 고친 것(`now()`
            # 와 같다)은 남의 변경이 아니다.
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                object_id=row.id,
                message="그 뒤에 고쳐져 안 지웁니다",
            )
        blocked = blockers(db, row, doomed, cut)
        if blocked:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                object_id=row.id,
                message=f"그 뒤에 {blocked} 이 이것을 가리켜 안 지웁니다",
            )
        lifecycle._soft_delete(db, user, row, object_type, reason="묶음 한 판 되돌리기")
        db.flush()
        return bulk.RowPlan(
            row=index,
            action="delete",
            label=entry.label,
            object_id=row.id,
            message="이 판이 만든 객체입니다 — 지웁니다",
        )
    current = audit_state(row)
    stale = _stale(current, entry.after)
    if stale:
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            object_id=row.id,
            message=f"그 뒤에 {', '.join(stale)} 이(가) 바뀌어 안 되돌립니다",
        )
    defs = ctx.defs_of(db, row.type_id)
    # **되돌리는 사람에게 가린 칸(열람 제한의 칸 규칙, ADR 0112)은 지금 값 그대로 둔다** —
    # 판 전 값에서 빼고 쓴다(이력 되돌리기 `history.restore` 와 같다). 통째로 쓰던 때는 판 뒤에
    # 그 칸이 가려진 부서 편집자가 판을 되돌리면, 볼 수도 쓸 수도 없는(OBJECTS-0173) 칸이 판 전
    # 값으로 바뀌었고 계획의 줄에는 「properties」 만 적혀 그것도 몰랐다(2026-12-19 점검).
    hidden = viewlimits.limits_of(user).masked_keys(object_type.id)
    restoring, kept = _unmasked(entry.before, row, hidden)
    if kept and not restoring:
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            object_id=row.id,
            message=(
                f"되돌릴 칸이 볼 수 없는 칸 {kept}개(열람 제한)뿐이라 되돌리지 않습니다 — "
                "그 칸은 지금 값 그대로 둡니다"
            ),
        )
    # 되살릴 값이 **지금 다른 객체 · 정의와 어긋나나** — 겹치는 식별자 · 유일 값, 사라진 것을
    # 가리키는 참조. 그 사이 남이 바꾼 것과 같은 자리라 그 줄은 「그대로」 다.
    taken = _taken_back(db, user, row, object_type, defs, restoring)
    if taken:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, object_id=row.id, message=taken
        )
    pointing_at = _ref_refusal(db, user, row, defs, restoring.get("properties"))
    if pointing_at is not None:
        action, message = pointing_at
        return bulk.RowPlan(
            row=index, action=action, label=entry.label, object_id=row.id, message=message
        )
    wrong = _wrong_kind(defs, restoring.get("properties"))
    if wrong:
        return bulk.RowPlan(
            row=index,
            action="error",
            label=entry.label,
            object_id=row.id,
            message=(
                "그 뒤 속성 정의가 바뀌어(속성 종류 변경 등) 그때 값이 지금 정의에 맞지 "
                f"않습니다 — {wrong}"
            ),
        )
    before = audit_state(row)
    ctx.stamp(row)
    for key, value in restoring.items():
        _restore(row, key, value)
    # **판이 지운 「사람이 고친 칸」 표시도 돌린다**(`overwrite` 로 덮은 판) — 값만 돌리던 때는
    # 담당자의 값이 돌아와도 표시는 지워진 채라, 다음 적재(keep)가 그 값을 알림 없이 다시
    # 덮었다(2026-12-19 점검). 이 줄은 「그 사이 바뀌었나」 를 통과했으므로 표시가 있던 칸은
    # 모두 판 전 값으로 돌아간다 — **가린 칸만 빼고**(값을 안 돌렸으니 표시도 안 돌린다. 판이
    # 쓴 값에 표시만 붙이면 다음 적재가 그 기계 값을 사람의 값으로 지킨다). 표시한 때도 그때
    # 그대로다 — 되돌리기를 사람의 새 수정으로 적으면 판 전에 기계 값이던 칸까지 지키게 된다.
    marked = humanedits.restore(row, _unmasked_marks(entry.before, hidden))
    db.flush()
    after = audit_state(row)
    audit.record(
        db,
        action="object.update",
        actor=user,
        target_table="objects",
        target_id=row.id,
        target_label=f"{object_type.slug}:{row.label}",
        workspace_id=row.owner_workspace_id,
        changes=audit.diff(before, after),
        reason="묶음 한 판 되돌리기",
    )
    # 상태 흐름 — 예전 값으로 돌아가는 일이라 적기만 한다.
    flows = ctx.flows_of(db, user, row.type_id)
    flows.add(row.id, before["properties"], after["properties"])
    flows.flush()
    notes: list[str] = []
    if marked:
        notes.append(
            f"사람이 수정한 칸 표시도 복원합니다({_marked_names(marked, defs, hidden)})"
        )
    if kept:
        notes.append(f"볼 수 없는 칸 {kept}개(열람 제한)는 지금 값 그대로 둡니다")
    message = "넣기 전 값으로 되돌립니다" + (" — " + ". ".join(notes) if notes else "")
    return bulk.RowPlan(
        row=index,
        action="update",
        label=entry.label,
        object_id=row.id,
        changes=sorted(restoring),
        message=message,
    )


def _unmasked(
    before: dict[str, Any], row: ObjectInstance, hidden: frozenset[str]
) -> tuple[dict[str, Any], int]:
    """고친 줄이 되돌릴 칸(`audit_state` 의 칸 → 판 전 값) — **되돌리는 사람에게 가린 칸**
    (`hidden`, 열람 제한)은 판 전 값 대신 지금 값을 넣는다(이력 되돌리기와 같다). 그러고 나서
    속성이 지금과 같으면 속성은 되돌릴 칸에서 뺀다. (되돌릴 칸, 지금 값 그대로 둔 가린 칸 수 —
    판 전 값과 지금 값이 다른 것만 센다)."""
    restoring = {key: value for key, value in before.items() if key != journal.HUMAN_EDITS}
    if not hidden or "properties" not in restoring:
        return restoring, 0
    raw = restoring["properties"]
    then: dict[str, Any] = raw if isinstance(raw, dict) else {}
    now = dict(row.properties or {})
    kept = sum(1 for key in hidden if then.get(key) != now.get(key))
    if not kept:
        return restoring, 0
    values = {key: value for key, value in then.items() if key not in hidden}
    values.update({key: now[key] for key in hidden if key in now})
    if values == now:
        del restoring["properties"]
    else:
        restoring["properties"] = values
    return restoring, kept


def _unmasked_marks(before: dict[str, Any], hidden: frozenset[str]) -> Any:
    """다시 붙일 「사람이 고친 칸」 표시(`journal.HUMAN_EDITS`) — 되돌리는 사람에게 가린 칸의
    표시는 뺀다(그 칸의 값은 안 돌린다, `_unmasked`)."""
    marks = before.get(journal.HUMAN_EDITS)
    if not hidden or not isinstance(marks, dict):
        return marks
    return {
        name: when
        for name, when in marks.items()
        if not (
            str(name).startswith(humanedits.PROP)
            and str(name)[len(humanedits.PROP) :] in hidden
        )
    }


def _marked_names(names: list[str], defs: list[PropertyDef], hidden: frozenset[str]) -> str:
    """다시 붙인 「사람이 고친 칸」 표시 — 계획의 줄에 실을 칸 이름(다섯까지). 보는 사람에게
    가린 칸(열람 제한, ADR 0112)은 이름 없이 센다."""
    shown = [
        humanedits.label_of(one, defs)
        for one in names
        if not one.startswith(humanedits.PROP) or one[len(humanedits.PROP) :] not in hidden
    ][:5]
    more = len(names) - len(shown)
    if not shown:
        return f"{more}칸"
    return " · ".join(shown) + (f" 외 {more}칸" if more else "")


def _merge_marker(entry: BundleUndoEntry, index: int) -> bulk.RowPlan:
    """무덤의 병합(`journal.merged`) — **되돌리지 않고** 까닭만 「그대로」 로 적는다.

    병합은 참조를 옮긴 것이라 자동으로 풀면 어느 참조가 원래 어느 쪽 것이었는지 알 수 없다
    (모듈 설명). 남은 쪽은 이 판이 만든 객체여도 지우지 않는다(`_merged_in`)."""
    into = str(entry.after.get("into_label") or "") or "다른 객체"
    return bulk.RowPlan(
        row=index,
        action="unchanged",
        label=entry.label,
        object_id=entry.target_id,
        message=(
            f"이 판이 {into} 에 병합한 객체입니다 — 병합은 참조를 옮긴 것이라 되돌리지 "
            "않습니다(어느 참조가 원래 어느 쪽 것이었는지 알 수 없습니다). 필요하면 화면에서 "
            "직접 정리합니다"
        ),
    )


def _changed_since(stamp: datetime | None, ctx: _Context) -> bool:
    """판 **뒤에** 다른 트랜잭션이 고친 행인가(`updated_at`) — 만든 객체를 지킬지의 잣대.

    판이 쓴 행의 수정 시각은 그 판의 트랜잭션이 시작한 때(`now()`)라 판의 때(`at` —
    `clock_timestamp()`)보다 늘 이르다. 이 되돌리기가 방금 고친 행(`now()` 와 같다)은 남의
    변경이 아니다."""
    return stamp is not None and stamp > ctx.run.at and stamp != ctx.now


def _kept_before(db: Session, ctx: _Context, created: set[uuid.UUID]) -> set[uuid.UUID]:
    """이 판이 만든 객체 가운데 **줄을 돌기 전에 남기로 정해진 것** — 그 뒤에 수정된 것과 다른
    객체가 병합된 것. 그 만든 줄이 쓰는 것과 같은 잣대다(`_changed_since` · `_merged_in`).

    「함께 지울 것」(`doomed`)에서 줄을 돌기 전에 빼야 한다. 거꾸로 읽으므로 남을 객체의 만든
    줄이 그것이 가리키는 같은 판 객체의 줄보다 늦게 올 수 있고(앞 배치에서 만든 툴을 그 뒤
    사람이 뒤 배치의 기업으로 이었다), 그 만든 줄에서야 빼면 기업은 이미 지운 뒤다.

    **줄을 잠그고 읽는다**(`_ROW_LOCK`, id 차례) — 읽은 수정 시각을 `ctx.stamps` 에 심어 만든
    줄이 같은 값으로 판정하게. 안 잠그면 여기서 가른 뒤 그 줄에 닿기 전에 화면 저장이 껴, 그
    사이의 줄(가리키는 같은 판 객체)이 본 판정과 그 만든 줄이 어긋난다. 병합도 이긴 쪽 줄을
    잠그므로(`_merged_in`) 잠근 뒤에 묻는다."""
    out: set[uuid.UUID] = set()
    for part in chunks(sorted(created)):
        held: list[uuid.UUID] = []
        for object_id, stamp in db.execute(
            select(ObjectInstance.id, ObjectInstance.updated_at)
            .where(any_of(ObjectInstance.id, part))
            .order_by(ObjectInstance.id)
            .with_for_update(**_ROW_LOCK)
        ):
            held.append(object_id)
            ctx.stamps.setdefault(object_id, stamp)
            if _changed_since(stamp, ctx):
                out.add(object_id)
        if held:
            out.update(
                one
                for one in db.scalars(
                    select(ObjectInstance.merged_into_id)
                    .where(any_of(ObjectInstance.merged_into_id, held))
                    .distinct()
                )
                if one is not None
            )
    return out


def _merged_in(db: Session, object_id: uuid.UUID) -> int:
    """이 객체에 **병합된** 객체 수 — 부분 색인(`ix_objects_merged_into`)을 탄다. 줄을 잠근
    뒤에 묻는다 — 병합도 이긴 쪽 줄을 잠그므로(`lifecycle._lock_for_rewrite`), 먼저 끝난 병합은
    여기서 보이고 뒤에 오는 병합은 이 되돌리기를 기다렸다가 지운 객체라 거절된다."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(ObjectInstance)
            .where(ObjectInstance.merged_into_id == object_id)
        )
        or 0
    )


def _refusal(
    db: Session, user: User, row: ObjectInstance, object_type: ObjectType, ctx: _Context
) -> str:
    """이 객체를 **지금** 고칠 수 있나 — 못 하면 그 까닭, 되면 빈 글자.

    판을 넣은 날의 권한이 아니라 지금의 권한이다(그 사이 부서를 옮겼을 수 있다). 허브가
    관리하게 된 타입은 그 허브의 판(`source`)만 되돌린다 — 아니면 다음 받기가 덮어쓴다.
    """
    refused = managed.objects_refusal(object_type, source=ctx.run.source, what="되돌리지")
    if refused:
        return refused
    try:
        require_owner_edit(
            db, user, row.owner_workspace_id, what="객체", code_value=code("OBJECTS", 12)
        )
    except AppError as denied:
        return denied.message
    return ""


def _taken_back(
    db: Session,
    user: User,
    row: ObjectInstance,
    object_type: ObjectType,
    defs: list[PropertyDef],
    before: dict[str, Any],
) -> str:
    """되살릴 식별자 · 유일 값을 **지금 다른 객체가 쓰나** — 쓰면 그 까닭(그 줄은 안 되돌린다),
    아니면 빈 글자.

    판이 비운 값(식별자를 K0 → K1 로 바꾼 판의 K0, 일련번호를 S0 → S1 로 고친 판의 S0)을 그
    뒤 다른 객체가 가져갔는데 되돌리면, 같은 식별자 · 유일 값의 살아 있는 객체가 둘이 됐다 —
    DB 제약이 없어(범위가 타입마다 다르다) 아무도 안 막았고, 그 뒤로는 둘 중 어느 쪽을 고쳐도
    유일 검사(OBJECTS-3 · 5)에 걸렸다(2026-12-19 점검). 이력 되돌리기 · 되살리기
    (OBJECTS-0166)와 같은 검사(같은 범위, 자기 자신 빼고)다. **되살리는 값만** 본다 — 판 전과
    지금이 같은 값은 이 되돌리기가 새로 쓰는 것이 아니다. 임자는 말하지 않는다 — 보는 사람이
    못 보는 객체일 수 있다.
    """
    owner = row.owner_workspace_id
    if "owner_workspace_id" in before:
        raw = before["owner_workspace_id"]
        owner = uuid.UUID(str(raw)) if raw else None
    # 범위가 부서인 타입을 다른 부서로 되돌리면 그대로인 값도 그 부서에서는 새로 쓰는 값이다.
    moved = object_type.key_scope == "workspace" and owner != row.owner_workspace_id
    key = before.get("key", row.key) or None
    if key is not None and (key != row.key or moved):
        try:
            require_key_free(db, object_type, key, owner_workspace_id=owner, exclude_id=row.id)
        except AppError:
            return (
                f"지금 다른 객체가 식별자 {key} 을(를) 사용해 되돌리지 않습니다 — 되돌리면 "
                "같은 식별자가 둘이 됩니다"
            )
    then = before.get("properties")
    if not isinstance(then, dict) and not moved:
        return ""
    values = then if isinstance(then, dict) else dict(row.properties or {})
    now = row.properties or {}
    for definition in defs:
        value = values.get(definition.key)
        if not definition.unique or value in (None, "", []):
            continue
        if value == now.get(definition.key) and not moved:
            continue
        try:
            require_unique_properties(
                db,
                object_type,
                defs,
                {definition.key: value},
                owner_workspace_id=owner,
                exclude_id=row.id,
            )
        except AppError:
            # 되돌리는 사람에게 가린 칸(열람 제한, ADR 0112)이면 값은 안 적는다.
            hidden = definition.key in viewlimits.limits_of(user).masked_keys(object_type.id)
            what = (
                f"같은 {definition.label} 값을"
                if hidden
                else f"{definition.label} {stored_text(value)} 을(를)"
            )
            return (
                f"지금 다른 객체가 {what} 사용해 되돌리지 않습니다 — 되돌리면 같은 값이 "
                "둘이 됩니다"
            )
    return ""


def _ref_refusal(
    db: Session, user: User, row: ObjectInstance, defs: list[PropertyDef], then: Any
) -> tuple[str, str] | None:
    """되살릴 참조 칸이 **지금 가리킬 수 없는 것**을 가리키나 — (줄의 action, 까닭), 되면 None.

    판 전 값이 그 사이 삭제 · 병합된 객체를 가리키면, 되살리면 그 칸이 사라진 객체를 가리켰다
    (2026-12-19 점검). 이력 되돌리기와 같은 검사(`require_refs_exist` — 되돌리는 사람이 이제 볼
    수 없는 객체도 없는 것과 같다)를 **새로 적히는 id** 에만 건다 — 판 전과 지금 모두 가리키는
    것은 이 되돌리기가 새로 쓰는 것이 아니다. 찾을 수 없으면 그 줄은 「그대로」(되살릴 선의
    끝이 없을 때와 같다), 칸의 대상 타입이 그 뒤 바뀌었으면 정의가 바뀐 것이라 오류다
    (`_wrong_kind` 와 같다).
    """
    if not isinstance(then, dict):
        return None
    now = row.properties or {}
    gone: list[str] = []
    for definition in defs:
        if definition.data_type != "object_ref" or definition.key not in then:
            continue
        fresh = set(object_ref_ids([definition], {definition.key: then[definition.key]}))
        fresh -= set(object_ref_ids([definition], {definition.key: now.get(definition.key)}))
        if not fresh:
            continue
        try:
            require_refs_exist(
                db,
                [definition],
                {definition.key: sorted(str(one) for one in fresh)},
                user=user,
            )
        except AppError as caught:
            if caught.code == code("OBJECTS", 94):
                return (
                    "error",
                    "그 뒤 속성 정의가 바뀌어(참조 대상 변경 등) 그때 값이 지금 정의에 맞지 "
                    f"않습니다 — {caught.message}",
                )
            gone.append(definition.label)
    if gone:
        return (
            "unchanged",
            "그 사이 가리키던 객체를 찾을 수 없게 되어(삭제 · 병합 등) 되돌리지 않습니다 — "
            + ", ".join(gone),
        )
    return None


def _guarded_types(
    db: Session, entries: list[BundleUndoEntry], ctx: _Context
) -> list[ObjectType]:
    """적용이 혼자 쓰기로 잡을 타입(`keylock`) — 되돌리면 **식별자 · 유일 값이 바뀌는** 객체의
    타입만. 값을 안 바꾸는 타입까지 잡으면 되돌리는 몇 분 동안 그 타입의 만들기가 괜히 줄을
    선다."""
    restoring = [
        one
        for one in entries
        if one.table_name == "objects"
        and one.action == "update"
        and {"key", "properties", "owner_workspace_id"} & set(one.before)
    ]
    type_of: dict[uuid.UUID, uuid.UUID] = {}
    for part in chunks(sorted({one.target_id for one in restoring})):
        type_of.update(
            (found.id, found.type_id)
            for found in db.execute(
                select(ObjectInstance.id, ObjectInstance.type_id).where(
                    any_of(ObjectInstance.id, part)
                )
            )
        )
    wanted: dict[uuid.UUID, ObjectType] = {}
    for entry in restoring:
        type_id = type_of.get(entry.target_id)
        object_type = ctx.types.get(type_id) if type_id is not None else None
        if object_type is None or object_type.id in wanted:
            continue
        unique = {one.key for one in ctx.defs_of(db, object_type.id) if one.unique}
        then, was = entry.before.get("properties"), entry.after.get("properties")
        if (
            "key" in entry.before
            or ("owner_workspace_id" in entry.before and object_type.key_scope == "workspace")
            or (
                isinstance(then, dict)
                and any(
                    then.get(one) != (was if isinstance(was, dict) else {}).get(one)
                    for one in unique
                )
            )
        ):
            wanted[object_type.id] = object_type
    return list(wanted.values())


def _wrong_kind(defs: list[PropertyDef], properties: Any) -> str:
    """되돌릴 값이 **지금 속성 종류에 맞나** — 안 맞으면 그 까닭.

    그 뒤 속성 종류가 변경됐으면(ADR 0007) 옛 종류의 값이다. 되돌리기는 정의를 안 되돌리므로,
    검사 없이 넣으면 숫자 칸에 글이 들어간다. 값의 모양만 본다 — 그 사이 지워진 속성 · 필수가
    된 속성은 예전처럼 되돌리기를 막지 않는다.
    """
    if not isinstance(properties, dict):
        return ""
    for definition in defs:
        if definition.key not in properties:
            continue
        raw = properties[definition.key]
        items = raw if definition.multi and isinstance(raw, list) else [raw]
        try:
            for item in items:
                if item is not None and item != "":
                    check_value(definition, item)
        except InvalidValue as caught:
            return caught.message
    return ""


def _restore(row: ObjectInstance, key: str, value: Any) -> None:
    """`audit_state` 의 칸 하나를 되돌린다 — 그 표의 칸 이름과 같다."""
    if key == "owner_workspace_id":
        row.owner_workspace_id = uuid.UUID(str(value)) if value else None
        return
    if key == "properties":
        row.properties = dict(value or {})
        return
    if key in ("valid_from_year", "valid_to_year"):
        setattr(row, key, int(value) if value not in (None, "") else None)
        return
    if key == "key":
        # 식별자가 없던 객체는 빈 글자가 아니라 **없음(NULL)** 으로 — 빈 글자는 식별자 「」 가
        # 있는 것으로 읽혀, 그렇게 되돌린 객체끼리 같은 식별자가 됐다.
        restored = str(value) if value else None
        if row.key and restored and row.key != restored:
            # **식별자 이력도 되돌린다** — 판이 쓴 식별자(K1)를 이력에 붙이고 되돌릴
            # 식별자(K0)는 뺀다(이력 되돌리기 `history.restore` 와 같다). 식별자만 쓰던 때는
            # 이력에 지금 식별자 K0 만 남고 K1 은 없어, 내보내기 · 코어 API 가 「K1 이 K0 로
            # 바뀌었다」 를 못 알렸다 — K1 을 받아 간 쌍둥이 · 코어 구독은 K0 를 처음 보는
            # 것으로 여겨 같은 객체를 하나 더 만들었다(2026-12-19 점검). 식별자를 없애는
            # 되돌림은 붙이지 않는다 — 옛 식별자를 적은 줄에는 받는 쪽이 새 식별자를
            # 요구해(OBJECTS-90) 그 줄이 오류다.
            key_history.remember(row, row.key, restored)
        row.key = restored
        return
    if key in ("label", "description", "status"):
        setattr(row, key, value if value is not None else "")


def blockers(
    db: Session, row: ObjectInstance, doomed: set[uuid.UUID], cut: set[uuid.UUID]
) -> str:
    """이 객체를 **이 판 밖에서** 가리키는 것 — 있으면 사람이 읽는 한 줄. 원천이 무덤으로
    지울 때(`tombstones`, ADR 0090)도 같은 잣대다: 함께 지울 것(`doomed`) · 함께 끊을
    선(`cut`)은 빼고 센다.

    ⚠️ 줄마다 참조를 다 훑으면(`lifecycle.references_of`) 수만 줄에서 질의가 수만 번이다.
       여기서는 그 객체에 **아직 남아 있는 선**과 그 객체를 담은 칸만 본다 — 이 판이 만든
       선은 앞에서 이미 끊었으므로(거꾸로 읽는다), 남아 있으면 밖에서 온 것이다.
    """
    edges = [
        one
        for one in db.scalars(
            select(ObjectRelation.id).where(
                or_(
                    ObjectRelation.src_object_id == row.id,
                    ObjectRelation.dst_object_id == row.id,
                )
            )
        )
        if one not in cut
    ]
    if edges:
        return f"관계 {len(edges)}건"
    # 원 표와 잇는 선은 **양쪽을 다 본다** — 계정 → 과제처럼 원 표가 출발점이면 이 객체는
    # 도착점에 있다. 출발점만 보면 그 선이 이름 없이 남은 채로 지웠다(2026-10-08).
    links = [
        one
        for one in db.scalars(
            select(ObjectLink.id).where(
                or_(ObjectLink.src_id == row.id, ObjectLink.dst_id == row.id)
            )
        )
        if one not in cut
    ]
    if links:
        return f"관계 {len(links)}건"
    pointing = _pointing(db, row, doomed)
    if pointing:
        return f"다른 객체의 칸 {pointing}건"
    return ""


def _pointing(db: Session, row: ObjectInstance, doomed: set[uuid.UUID]) -> int:
    """이 객체를 **속성으로** 가리키는 객체 수 — 함께 지울 것은 뺀다."""
    return len(_pointers(db, row) - doomed)


def _pointers(db: Session, row: ObjectInstance) -> set[uuid.UUID]:
    """이 객체를 **속성으로** 가리키는 객체들 — 참조 색인은 살아 있는 객체의 칸만 든다."""
    object_type = db.get(ObjectType, row.type_id)
    if object_type is None:  # pragma: no cover
        return set()
    defs = list(
        db.scalars(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "type",
                PropertyDef.data_type == "object_ref",
                # 이 타입이 구현한 인터페이스를 대상으로 둔 칸도 이것을 가리킬 수 있다.
                PropertyDef.ref_type_slug.in_(
                    interfaces.load_ends(db).reach_of(object_type.slug)
                ),
            )
        )
    )
    if not defs:
        return set()
    # 참조 색인으로(ADR 0010) — 예전에는 칸마다 가리키는 타입을 통째로 읽었다.
    found = db.scalars(
        select(ObjectRef.src_id).where(
            ObjectRef.dst_id == row.id,
            or_(
                *(
                    and_(ObjectRef.key == d.key, ObjectRef.src_type_id == d.owner_id)
                    for d in defs
                )
            ),
        )
    )
    return set(found)


def _dangling(
    db: Session, entries: list[BundleUndoEntry], rows: list[bulk.RowPlan]
) -> dict[int, set[uuid.UUID]]:
    """이 되돌리기가 지운 객체를 **남는 객체의 칸이 아직 가리키나** — 지운 줄의 차례(`rows`
    의 자리) → 가리키는 객체들. `rows` 는 `entries` 와 같은 차례로 줄마다 하나다.

    지울지는 줄마다 `blockers`(→ `_pointing`)가 정하고, 「함께 지울 것」(`doomed`)이 가리키는
    것은 안 센다. 그런데 막는 것(관계 · 원 표 선 · 밖의 참조)으로만 남는 만든 객체는 그 만든
    줄에 닿아서야 남는 줄을 안다 — 거꾸로 읽으므로, 그것이 가리키는 같은 판의 객체(나중
    배치에서 만들어 이었다)의 줄이 먼저 와 이미 지운 뒤다. 그래서 다 돈 뒤에 **같은 잣대**
    (`_pointing` — 정의가 가리킬 수 있는 칸만)로 다시 본다."""
    db.flush()
    gone = {
        entry.target_id: index
        for index, (entry, row) in enumerate(zip(entries, rows, strict=True))
        if entry.table_name == "objects"
        and entry.action == "create"
        and row.action == "delete"
    }
    found: dict[int, set[uuid.UUID]] = {}
    # 참조 색인은 살아 있는 객체의 칸만 든다 — 지운 객체를 가리키는 줄이 남았으면 남는 쪽이다.
    suspects: set[uuid.UUID] = set()
    for part in chunks(sorted(gone)):
        suspects.update(
            db.scalars(
                select(ObjectRef.dst_id).where(any_of(ObjectRef.dst_id, part)).distinct()
            )
        )
    for dst_id in sorted(suspects):
        dst = db.get(ObjectInstance, dst_id)
        holders = _pointers(db, dst) if dst is not None else set()
        if holders:
            found[gone[dst_id]] = holders
    return found


def _refuse_dangling(
    entries: list[BundleUndoEntry],
    rows: list[bulk.RowPlan],
    dangling: dict[int, set[uuid.UUID]],
) -> None:
    """다시 셈해도 남는 객체가 가리키는 채 지운 줄(`_dangling`)을 **오류로** 바꾼다 — 오류 줄이
    있으면 계획은 적용할 수 없고, 적용은 전부 거둔다. 이 판이 만든 객체만 이름으로 말한다 — 그
    밖의 것은 보는 사람이 못 보는 객체일 수 있다."""
    labels = {
        entry.target_id: entry.label
        for entry in entries
        if entry.table_name == "objects" and entry.action == "create"
    }
    for index, holders in dangling.items():
        named = sorted(labels[one] for one in holders if one in labels)[:3]
        more = len(holders) - len(named)
        who = " · ".join(named) + (f" 외 {more}건" if named and more else "")
        rows[index] = bulk.RowPlan(
            row=rows[index].row,
            action="error",
            label=rows[index].label,
            object_id=rows[index].object_id,
            message=(
                f"남는 객체({who or f'{more}건'})의 칸이 이것을 가리켜 삭제하지 못합니다 — 그 "
                "칸을 비우거나 그 객체가 남는 까닭을 정리한 뒤 다시 되돌립니다"
            ),
        )


def _relation(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    ctx: _Context,
    *,
    cut: set[uuid.UUID],
) -> bulk.RowPlan:
    # 객체 줄과 같다 — 잠그고 다시 읽어 「그 사이 바뀌었나」 를 본 뒤 쓴다(`_object`).
    edge = db.get(
        ObjectRelation, entry.target_id, with_for_update=_ROW_LOCK, populate_existing=True
    )
    if entry.action == "create":
        if edge is None:
            return bulk.RowPlan(
                row=index, action="unchanged", label=entry.label, message="이미 끊겼습니다"
            )
        refused = _edge_refusal(db, user, edge.src_object_id, edge.relation, ctx)
        if refused:
            return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
        if edge.id in ctx.edited:
            # **이 판이 연결한 관계도 그 뒤에 수정됐으면 해제하지 않는다** — 객체의 만든 줄과
            # 같은 잣대다(`updated_at`). 안 보던 때는 담당자가 근거 · 기간을 바로잡은 관계를
            # 수천 줄의 「이 판이 이은 선입니다 — 끊습니다」 사이에 똑같이 보여 주고 삭제했고,
            # 뒤 판이 수정한 관계도 삭제해 그 판의 되돌리기는 「선이 이미 없습니다」 가
            # 됐다(2026-12-19 점검).
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message=_EDITED_SINCE,
            )
        audit.record(
            db,
            action="object.relation.remove",
            actor=user,
            target_table="object_relations",
            target_id=edge.id,
            target_label=entry.label,
            # **무엇을 해제했는지 남긴다** — 양 끝(객체 이력이 이것으로 찾는다)과 속성 · 근거 ·
            # 기간. 까닭만 적던 때는 해제한 관계의 근거 · 기간이 어디에도 안 남았다.
            changes={
                **audit.relation_endpoints(edge, "", ""),
                "removed": audit.relation_state(edge),
                "reason": "묶음 한 판 되돌리기",
            },
            reason="묶음 한 판 되돌리기",
        )
        db.delete(edge)
        db.flush()
        return bulk.RowPlan(
            row=index,
            action="delete",
            label=entry.label,
            message="이 판이 이은 선입니다 — 끊습니다",
        )
    if entry.action == "delete":
        if edge is not None:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message="이미 이어져 있습니다",
            )
        gone = _missing_end(db, entry.before)
        if gone:
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message=f"{gone} 이 지금 없어 다시 이을 수 없습니다",
            )
        src_id = uuid.UUID(str(entry.before["src"]))
        dst_id = uuid.UUID(str(entry.before["dst"]))
        slug = str(entry.before.get("relation") or "")
        # 끊은 선의 유효 기간(ADR 0039) — 이 판 전의 기록에는 없다(그때는 기간이 없었다).
        valid_from, valid_to = _period_of(entry.before)
        twin = edge_rule.find_overlap(
            db,
            src_id=src_id,
            dst_id=dst_id,
            relation=slug,
            valid_from=valid_from,
            valid_to=valid_to,
            skip=None,
        )
        if twin is not None:
            # 그 사이 **같은 선이 새 id 로** 이어졌다 — 다시 넣으면 유일 제약에 걸려 그 판
            # 전체가 영영 안 되돌려진다(2026-10-08). 바라는 상태가 이미 그렇다.
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message="같은 선이 이미 이어져 있습니다",
            )
        refused = _edge_refusal(db, user, src_id, slug, ctx) or _relink_refusal(
            db, ctx, slug, src_id, dst_id, cut, period=(valid_from, valid_to)
        )
        if refused:
            return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
        made = ObjectRelation(
            id=uuid.uuid4(),
            src_object_id=src_id,
            dst_object_id=dst_id,
            relation=slug,
            properties=dict(entry.before.get("properties") or {}),
            evidence_note=str(entry.before.get("evidence_note") or ""),
            created_by_id=user.id,
            valid_from=valid_from,
            valid_to=valid_to,
            # 계보 선의 고정(ADR 0041) — 끊을 때의 기준을 그대로 되살린다(새로 박지
            # 않는다). 이 판 전의 기록 · 계보 아닌 선은 비어 트리거가 지금 값으로 박는다.
            **_pin_of(entry.before),
        )
        db.add(made)
        db.flush()
        audit.record(
            db,
            action="object.relation.add",
            actor=user,
            target_table="object_relations",
            target_id=made.id,
            target_label=entry.label,
            changes={"reason": "묶음 한 판 되돌리기"},
            reason="묶음 한 판 되돌리기",
        )
        return bulk.RowPlan(
            row=index,
            action="create",
            label=entry.label,
            message="이 판이 끊은 선입니다 — 다시 잇습니다",
        )
    if edge is None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="선이 이미 없습니다"
        )
    refused = _edge_refusal(db, user, edge.src_object_id, edge.relation, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    current = {
        "properties": dict(edge.properties or {}),
        "evidence_note": edge.evidence_note or "",
        **bulk._period_state(edge.valid_from, edge.valid_to),
        **bulk._pin_state(edge.pinned_revision, edge.pinned_at),
    }
    stale = _stale(current, entry.after)
    if stale:
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message=f"그 뒤에 {', '.join(stale)} 이(가) 바뀌어 안 되돌립니다",
        )
    # 기간도 되돌린다(ADR 0039) — 이 판이 기간을 고쳤으면 그 앞 기간으로. 그 사이 같은 선이
    # 그 기간에 이어졌으면 겹치므로 안 되돌린다.
    restore = (
        _period_of(entry.before)
        if "valid_from" in entry.before or "valid_to" in entry.before
        else (edge.valid_from, edge.valid_to)
    )
    if restore != (edge.valid_from, edge.valid_to):
        if edge_rule.find_overlap(
            db,
            src_id=edge.src_object_id,
            dst_id=edge.dst_object_id,
            relation=edge.relation,
            valid_from=restore[0],
            valid_to=restore[1],
            skip=edge.id,
        ):
            return bulk.RowPlan(
                row=index,
                action="error",
                label=entry.label,
                message="그 사이 같은 관계가 되돌릴 기간에 이어져 기간을 되돌리지 못합니다",
            )
        crowded = _period_refusal(db, ctx, edge, restore, cut)
        if crowded:
            return bulk.RowPlan(row=index, action="error", label=entry.label, message=crowded)
    edge.properties = dict(entry.before.get("properties") or {})
    edge.evidence_note = str(entry.before.get("evidence_note") or "")
    edge.valid_from, edge.valid_to = restore
    if "pinned_at" in entry.before:
        # 이 판이 고정을 옮겼으면(허브가 다시 고정한 선) 그 앞 고정으로.
        pin = _pin_of(entry.before)
        edge.pinned_revision, edge.pinned_at = pin["pinned_revision"], pin["pinned_at"]
    db.flush()
    audit.record(
        db,
        action="object.relation.update",
        actor=user,
        target_table="object_relations",
        target_id=edge.id,
        target_label=entry.label,
        changes={"properties": {"before": current["properties"], "after": edge.properties}},
        reason="묶음 한 판 되돌리기",
    )
    return bulk.RowPlan(
        row=index, action="update", label=entry.label, message="넣기 전 값으로 되돌립니다"
    )


#: 이 판이 연결했지만 그 뒤에 수정된 관계의 줄(두 표 모두).
_EDITED_SINCE = "이 판이 연결한 관계지만 그 뒤에 수정되어 해제하지 않습니다"


def _edited_since(
    db: Session, run: BundleRun, entries: list[BundleUndoEntry]
) -> set[uuid.UUID]:
    """이 판이 연결한 관계 가운데 **그 뒤에 수정된 것**(사람 · 뒤 판) — 되돌리기는 그 관계를
    해제하지 않는다. 객체의 만든 줄과 같은 잣대다: 관계는 수정 시각(`updated_at` — 화면의
    속성 · 근거 · 기간 수정과 뒤 판의 수정이 민다), 수정 시각이 없는 원 표 관계
    (`object_links`)는 판 뒤의 수정 기록(`object.relation.update`)으로 본다.

    판이 넣은 행의 수정 시각은 그 판의 트랜잭션이 시작한 때(`now()`)라 판의 때(`at` —
    `clock_timestamp()`)보다 늘 이르다. 그보다 늦으면 그 뒤의 다른 트랜잭션이 수정한 것이다.

    **줄을 잠그고 읽는다**(`_ROW_LOCK`) — 가른 뒤 그 관계의 줄에 닿기 전에 화면 수정이 끼면,
    그 사이의 줄(다시 연결 · 양끝 객체)이 본 판정과 그 관계의 줄이 어긋난다."""
    made: dict[str, set[uuid.UUID]] = {"object_relations": set(), "object_links": set()}
    for one in entries:
        if one.action == "create" and one.table_name in made:
            made[one.table_name].add(one.target_id)
    out: set[uuid.UUID] = set()
    for part in chunks(sorted(made["object_relations"])):
        for edge_id, stamp in db.execute(
            select(ObjectRelation.id, ObjectRelation.updated_at)
            .where(any_of(ObjectRelation.id, part))
            .with_for_update(**_ROW_LOCK)
        ):
            if stamp is not None and stamp > run.at:
                out.add(edge_id)
    for part in chunks(sorted(made["object_links"])):
        held = list(
            db.scalars(
                select(ObjectLink.id)
                .where(any_of(ObjectLink.id, part))
                .with_for_update(**_ROW_LOCK)
            )
        )
        if not held:
            continue
        out.update(
            one
            for one in db.scalars(
                select(AuditEntry.target_id)
                .where(
                    AuditEntry.target_table == link_rule.TABLE,
                    AuditEntry.action == "object.relation.update",
                    any_of(AuditEntry.target_id, held),
                    AuditEntry.created_at > run.at,
                )
                .distinct()
            )
            if one is not None
        )
    return out


def _edge_refusal(db: Session, user: User, src_id: uuid.UUID, slug: str, ctx: _Context) -> str:
    """이 선을 **지금** 잇거나 끊을 수 있나 — 출발점을 고칠 수 있어야 하고(일괄 입력과 같은
    문턱), 허브가 관리하는 관계 종류는 그 허브의 판만 되돌린다."""
    kind = ctx.kinds.get(slug)
    if kind is not None:
        try:
            managed.require_relation_editable(kind, source=ctx.run.source)
        except AppError as refused:
            return refused.message
    src = db.get(ObjectInstance, src_id)
    if src is None:
        return ""
    try:
        require_owner_edit(
            db, user, src.owner_workspace_id, what="객체", code_value=code("OBJECTS", 27)
        )
    except AppError as denied:
        return denied.message
    return ""


def _hold_counted_ends(
    db: Session, entries: list[BundleUndoEntry], ctx: _Context
) -> frozenset[tuple[str, uuid.UUID]]:
    """적용이 줄을 돌기 전에 — 개수 제약을 셀 끝을 판 전체에서 모아 **id 차례로 한 번에**
    잠근다(`relations.hold_ends` — 관계 파일 적용의 `bulk._hold_file_ends` 와 같은 꼴). 잠근
    (관계 종류 slug, 끝)을 돌려준다.

    세는 줄은 둘이다: 끊었던 선을 다시 잇는 줄(`_relink_refusal` — 끝은 되돌릴 기록에 있다)과
    선의 기간을 넓혀 되돌리는 줄(`_period_refusal` — 끝 · 지금 기간은 선에서 읽는다, 새로 덮는
    때가 있을 때만). 개수 제약이 없는 종류는 뺀다.

    **이 판이 만들거나 고친 객체의 줄도 끝과 함께 한 id 차례로** 잡는다 — 만든 것은
    `_kept_before`, 고친 것 · 별칭을 맞춘 것은 `_object` · `_alias` 가 어차피 같은 잠금으로
    쥘 줄이다(병합 표시 줄은 아무것도 안 잡는다). 그 줄들을 나중에 줄마다(기록의 역순, 선의
    줄 뒤) 잡으면, 끝을 쥔 채 그 줄을 기다리는 동안 객체 줄을 id 차례로 한 번에 잡는 다른
    쓰기(관계 파일 적용 · 일괄 수정 · 병합)가 그 줄을 쥔 채 끝을 기다려 서로 기다린다
    (2026-12-19 검토 — PostgreSQL 이 한쪽을 끊었다). 함께 잡으면 객체 줄의 잠금이 모두 한 id
    차례라 그 쓰기들과 객체 줄끼리 서로 기다리지 않는다. 여기서 못 본 끝(그 사이 병합이 선의
    끝을 옮겼다 · 한 판이 같은 선의 기간을 여러 번 고쳐, 지금 기간에서 판 전 기간으로는 안
    넓히는데 어느 한 걸음만 넓힌다)은 세는 자리가 줄 차례로 따로 잠근다(`_hold_counted`) —
    드물고, 그때 위 쓰기와 서로 기다리면 PostgreSQL 이 한쪽을 끊는다(선이 둘이 되지는
    않는다)."""
    chosen: dict[tuple[str, uuid.UUID], RelationType] = {}

    def choose(kind: RelationType | None, src: uuid.UUID, dst: uuid.UUID) -> None:
        if kind is None:
            return
        for end in rel.limited_ends(kind, src, dst):
            chosen.setdefault((kind.slug, end), kind)

    widening: dict[uuid.UUID, BundleUndoEntry] = {}
    for entry in entries:
        if entry.table_name != "object_relations":
            continue
        if entry.action == "delete":
            try:
                src = uuid.UUID(str(entry.before.get("src")))
                dst = uuid.UUID(str(entry.before.get("dst")))
            except (TypeError, ValueError):
                continue  # 끝을 못 읽는 줄 — 다시 잇지 못한다(`_missing_end`)
            choose(ctx.kinds.get(str(entry.before.get("relation") or "")), src, dst)
        elif entry.action == "update" and (
            "valid_from" in entry.before or "valid_to" in entry.before
        ):
            widening[entry.target_id] = entry
    for part in chunks(sorted(widening)):
        for edge in db.execute(
            select(
                ObjectRelation.id,
                ObjectRelation.src_object_id,
                ObjectRelation.dst_object_id,
                ObjectRelation.relation,
                ObjectRelation.valid_from,
                ObjectRelation.valid_to,
            ).where(any_of(ObjectRelation.id, part))
        ):
            restore = _period_of(widening[edge.id].before)
            if _widened((edge.valid_from, edge.valid_to), restore):
                choose(ctx.kinds.get(edge.relation), edge.src_object_id, edge.dst_object_id)
    rows = {
        entry.target_id
        for entry in entries
        if entry.table_name in ("objects", "object_aliases") and entry.action != "merge"
    }
    rel.hold_ends(db, [(kind, end) for (_slug, end), kind in chosen.items()], also=rows)
    return frozenset(chosen)


def _hold_counted(
    db: Session, ctx: _Context, kind: RelationType, src_id: uuid.UUID, dst_id: uuid.UUID
) -> None:
    """개수 제약을 세기 직전 — **적용이면** 이 선의 제한 쪽 끝을 잠근다. 줄을 돌기 전에 잠근
    끝(`ctx.held`)은 다시 안 잠근다 — 그 사이 병합이 선의 끝을 옮겼거나 한 판이 같은 선의
    기간을 여러 번 고쳐 어느 한 걸음만 넓히는 드문 경우만 여기서 잡는다(줄 차례 —
    `_hold_counted_ends`). 계획(`ctx.held` 가 None)은 잠그지 않는다 — 관계 파일 · 제안 확정의
    미리 보기와 같다."""
    if ctx.held is None:
        return
    held = ctx.held
    rest = [
        end for end in rel.limited_ends(kind, src_id, dst_id) if (kind.slug, end) not in held
    ]
    if rest:
        rel.hold_ends(db, [(kind, end) for end in rest])


def _relink_refusal(
    db: Session,
    ctx: _Context,
    slug: str,
    src_id: uuid.UUID,
    dst_id: uuid.UUID,
    cut: set[uuid.UUID],
    *,
    period: tuple[date | None, date | None] = (None, None),
) -> str:
    """끊었던 선을 **다시 이으면 잇는 규칙을 깨나** — 깨면 사람이 읽는 까닭.

    화면 · 일괄 입력이 지키는 셋(`objects/relations.py`)을 그대로 본다: 관계 종류가 있고 쓰는
    중인가, 양끝이 허용 타입인가, 개수 제약 · 순환을 안 깨나. 안 보면 「한 부품의 상위는
    하나」 인 관계에 둘째 상위가 조용히 들어간다(2026-10-08).

    **이 되돌리기가 끊을 선(`cut`)은 없는 것으로 친다** — 「파일대로 맞춤」 으로 상위를 옮긴
    판은 새 선을 이은 뒤 옛 선을 끊었고, 거꾸로 읽으면 옛 선을 먼저 되살린다. 그때 새 선은
    아직 있지만 곧 끊긴다.
    """
    kind = ctx.kinds.get(slug)
    if kind is None:
        return f"관계 종류 {slug} 이(가) 지금 없어 다시 이을 수 없습니다"
    if not kind.is_active:
        return f"{kind.label}은 비활성 관계 종류라 다시 잇지 않습니다"
    src = db.get(ObjectInstance, src_id)
    dst = db.get(ObjectInstance, dst_id)
    if src is None or dst is None:  # pragma: no cover - `_missing_end` 가 먼저 본다
        return "끝점이 없어 다시 이을 수 없습니다"
    slugs = {one.id: one.slug for one in ctx.types.values()}
    try:
        rel.require_end_types_allowed(
            db, kind, slugs.get(src.type_id, ""), slugs.get(dst.type_id, ""), ctx.ends_of(db)
        )
    except AppError as refused:
        return refused.message
    # 세기 전에 제한 쪽 끝을 잠근다(적용만) — 그 틈에 같은 끝에 맺는 화면의 선과 겹치지 않게.
    _hold_counted(db, ctx, kind, src_id, dst_id)
    if kind.cardinality in ("one_to_one", "many_to_one") and _edges_from(
        db, kind.slug, src_id, cut, side="src", period=period
    ):
        return f"{kind.label}은 하나만 맺을 수 있는데 그 사이 다른 선이 이어졌습니다"
    if kind.cardinality in ("one_to_one", "one_to_many") and _edges_from(
        db, kind.slug, dst_id, cut, side="dst", period=period
    ):
        return f"{kind.label}의 도착 쪽은 하나만 받을 수 있는데 그 사이 다른 선이 이어졌습니다"
    if kind.acyclic and _closes_cycle(db, kind.slug, src_id, dst_id, cut):
        return f"다시 이으면 {kind.label}에 순환이 생깁니다 — 그 사이 돌아오는 길이 생겼습니다"
    return ""


def _period_refusal(
    db: Session,
    ctx: _Context,
    edge: ObjectRelation,
    restore: tuple[date | None, date | None],
    cut: set[uuid.UUID],
) -> str:
    """선의 기간을 `restore` 로 되돌리면 **개수 제약(같은 때에 하나)을 깨나** — 깨면 사람이
    읽는 까닭, 아니면 빈 글자.

    화면의 관계 수정 · 일괄 입력은 기간이 바뀌면 개수 제약을 보고(`require_cardinality`), 끊은
    선을 다시 연결할 때도 본다(`_relink_refusal`). 기간을 되돌리는 이 길만 같은 두 객체 사이의
    겹침(`find_overlap` — DB 배제 제약과 같은 세 칸)만 봐서, 판이 끝날을 닫은 「공급사(기간별
    하나)」 선을 되돌리면 그 사이 그날부터로 연결한 다른 공급사와 같은 때에 둘이 됐다 —
    도착점이 달라 DB 도 못 막는다(2026-12-19 점검). **새로 덮는 때만** 본다(`_widened`) —
    좁히기는 아무것도 새로 겹치게 하지 않으니, 전부터 겹쳐 있던 선 때문에 판 전체가 막히지
    않게. 이 되돌리기가 해제할 선(`cut`)과 그 선 자신은 빼고 센다."""
    kind = ctx.kinds.get(edge.relation)
    if kind is None:
        return ""
    parts = _widened((edge.valid_from, edge.valid_to), restore)
    if parts:
        # 세기 전에 제한 쪽 끝을 잠근다(적용만, `_relink_refusal` 과 같다).
        _hold_counted(db, ctx, kind, edge.src_object_id, edge.dst_object_id)
    for part in parts:
        when = edge_rule.describe(*part)
        if kind.cardinality in ("one_to_one", "many_to_one") and _edges_from(
            db, kind.slug, edge.src_object_id, cut, side="src", period=part, skip=edge.id
        ):
            return (
                f"{kind.label}은 같은 때에 하나만 연결할 수 있는데 그 사이 다른 관계가 "
                f"연결되어 기간을 되돌리지 못합니다 — 되돌리면 {when} 둘이 됩니다"
            )
        if kind.cardinality in ("one_to_one", "one_to_many") and _edges_from(
            db, kind.slug, edge.dst_object_id, cut, side="dst", period=part, skip=edge.id
        ):
            return (
                f"{kind.label}의 도착 쪽은 같은 때에 하나만 받을 수 있는데 그 사이 다른 "
                f"관계가 연결되어 기간을 되돌리지 못합니다 — 되돌리면 {when} 둘이 됩니다"
            )
    return ""


def _widened(
    current: tuple[date | None, date | None], restore: tuple[date | None, date | None]
) -> list[tuple[date | None, date | None]]:
    """`restore` 가 `current` 밖으로 **새로 덮는 때** — 앞 · 뒤로 많아야 둘. 빈 끝은 열린
    끝이고 끝날은 그날을 뺀다([from, to) — `edges.overlaps` 와 같은 뜻). 좁히기만 하면 빈
    목록이다."""
    (now_from, now_to), (then_from, then_to) = current, restore
    out: list[tuple[date | None, date | None]] = []
    if now_from is not None and (then_from is None or then_from < now_from):
        # 앞쪽 — 되돌릴 기간이 지금보다 먼저 시작한다.
        out.append((then_from, now_from if then_to is None or now_from < then_to else then_to))
    if now_to is not None and (then_to is None or now_to < then_to):
        # 뒤쪽 — 되돌릴 기간이 지금보다 늦게 끝난다.
        out.append((now_to if then_from is None or then_from < now_to else then_from, then_to))
    return out


def _edges_from(
    db: Session,
    slug: str,
    end: uuid.UUID,
    cut: set[uuid.UUID],
    *,
    side: str,
    period: tuple[date | None, date | None] = (None, None),
    skip: uuid.UUID | None = None,
) -> bool:
    """그 끝에 이 관계의 선이 **이 되돌리기가 끊을 것 말고** 있나 — 두 표(`object_relations`
    · 원 표와 잇는 `object_links`)를 다 본다(`relations.require_cardinality` 와 같다). 유효
    기간이 있으면 그 기간과 겹치는 선만(ADR 0039). `skip` 은 기간을 되돌리는 그 선 자신."""
    edge_end = ObjectRelation.src_object_id if side == "src" else ObjectRelation.dst_object_id
    link_end = ObjectLink.src_id if side == "src" else ObjectLink.dst_id
    found = [
        *db.scalars(
            select(ObjectRelation.id).where(
                ObjectRelation.relation == slug,
                edge_end == end,
                edge_rule.overlaps(ObjectRelation, *period),
            )
        ),
        *db.scalars(select(ObjectLink.id).where(ObjectLink.relation == slug, link_end == end)),
    ]
    return any(one not in cut and one != skip for one in found)


def _closes_cycle(
    db: Session, slug: str, src_id: uuid.UUID, dst_id: uuid.UUID, cut: set[uuid.UUID]
) -> bool:
    """`src → dst` 를 이으면 순환인가 — `relations.require_no_cycle` 과 같은 훑기에서 이
    되돌리기가 끊을 선만 뺀다."""
    if src_id == dst_id:
        return True
    reachable = db.execute(
        text("""
            WITH RECURSIVE walk(id) AS (
                SELECT dst_object_id FROM object_relations
                 WHERE src_object_id = :dst AND relation = :rel
                   AND NOT (id = ANY(CAST(:cut AS uuid[])))
                UNION
                SELECT r.dst_object_id FROM object_relations r
                  JOIN walk w ON r.src_object_id = w.id
                 WHERE r.relation = :rel AND NOT (r.id = ANY(CAST(:cut AS uuid[])))
            )
            SELECT 1 FROM walk WHERE id = :src LIMIT 1
        """),
        {
            "dst": str(dst_id),
            "src": str(src_id),
            "rel": slug,
            "cut": [str(one) for one in cut],
        },
    ).scalar()
    return bool(reachable)


def _missing_end(db: Session, before: dict[str, Any]) -> str:
    """양끝이 지금도 있나 — 없으면 사람이 읽는 이름."""
    for name in ("src", "dst"):
        try:
            wanted = uuid.UUID(str(before.get(name)))
        except (TypeError, ValueError):
            return "끝점"
        found = db.get(ObjectInstance, wanted)
        if found is None or found.deleted_at is not None:
            return "출발점" if name == "src" else "도착점"
    return ""


def _link(
    db: Session, user: User, entry: BundleUndoEntry, index: int, ctx: _Context
) -> bulk.RowPlan:
    link = db.get(ObjectLink, entry.target_id)
    if link is None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="이미 끊겼습니다"
        )
    # 원 표 쪽 끝은 행이 없다 — `objects` 에 있는 끝의 부서로 본다(일괄 입력은 출발점이다).
    end = link.src_id if db.get(ObjectInstance, link.src_id) is not None else link.dst_id
    refused = _edge_refusal(db, user, end, link.relation, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    if link.id in ctx.edited:
        # 관계 줄과 같다(`_relation`) — 그 뒤에 근거 · 속성을 수정한 원 표 관계는 해제하지
        # 않는다.
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message=_EDITED_SINCE
        )
    # 무엇을 해제했는지 남긴다(`_relation` 과 같은 모양) — 예전에는 기록 없이 지웠다.
    audit.record(
        db,
        action="object.relation.remove",
        actor=user,
        target_table=link_rule.TABLE,
        target_id=link.id,
        target_label=entry.label,
        changes={
            **link_rule.endpoints(link, "", ""),
            "removed": {
                "properties": dict(link.properties or {}),
                "evidence_note": link.evidence_note or "",
            },
            "reason": "묶음 한 판 되돌리기",
        },
        reason="묶음 한 판 되돌리기",
    )
    db.delete(link)
    db.flush()
    return bulk.RowPlan(
        row=index,
        action="delete",
        label=entry.label,
        message="이 판이 이은 선입니다 — 끊습니다",
    )


def _alias(
    db: Session,
    user: User,
    entry: BundleUndoEntry,
    index: int,
    types: dict[uuid.UUID, ObjectType],
    ctx: _Context,
) -> bulk.RowPlan:
    # 객체 줄과 같다 — 잠그고 다시 읽는다(`_object`). 별칭을 맞추면 객체도 고친다(`_touch`).
    row = db.get(
        ObjectInstance, entry.target_id, with_for_update=_ROW_LOCK, populate_existing=True
    )
    if row is None or row.deleted_at is not None:
        return bulk.RowPlan(
            row=index, action="unchanged", label=entry.label, message="객체가 이미 없습니다"
        )
    object_type = types.get(row.type_id)
    if object_type is None:  # pragma: no cover
        return bulk.RowPlan(
            row=index, action="error", label=entry.label, message="타입이 없어졌습니다"
        )
    refused = _refusal(db, user, row, object_type, ctx)
    if refused:
        return bulk.RowPlan(row=index, action="error", label=entry.label, message=refused)
    kept_key = entry.before.get("key")
    if kept_key and row.key != kept_key:
        # 옛 식별자를 남긴 별칭(일괄 입력의 `keep_old_key`)은 **식별자가 그 값으로 돌아갔을
        # 때만** 뺀다 — 식별자 줄이 안 되돌아갔으면(그 사이 바뀜 · 겹침) 객체는 아직 새
        # 식별자이고, 이 별칭이 옛 번호로 적힌 문서 · 사람의 기억을 잇는다. 같은 객체의 식별자
        # 줄은 이 줄보다 뒤에 적혀 먼저 되돌려진다(거꾸로 읽는다).
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message=(
                f"식별자가 {kept_key} 로 되돌아가지 않아 옛 식별자를 남긴 별칭은 그대로 둡니다"
            ),
        )
    now = aliases.human_of(db, [row.id]).get(row.id, [])
    # **묶음으로 견준다** — 표의 차례(붙인 시각)와 파일의 차례가 다를 수 있다. 순서로 보면
    # 바뀐 것이 없는데도 「그 뒤에 바뀌었다」 가 되어 되돌리기가 늘 건너뛴다.
    if _names(now) != _names(entry.after.get("aliases") or []):
        return bulk.RowPlan(
            row=index,
            action="unchanged",
            label=entry.label,
            message="그 뒤에 별칭이 바뀌어 안 되돌립니다",
        )
    wanted = aliases.load(list(entry.before.get("aliases") or []))
    # **그 사이 다른 객체가 쓰게 된 별칭은 제외하고 되돌린다** — 판이 뺀 별칭을 그 뒤 검토함 ·
    # 다른 묶음이 다른 객체에 붙였으면, 되살리면 같은 별칭이 둘이 된다(타입 안에서 하나뿐).
    # 예전에는 계획이 그것을 안 보고 적용이 OBJECTS-80 으로 작업 전체를 실패시켜, 그 별칭을
    # 손으로 떼기 전에는 판을 영영 못 되돌렸다(2026-12-19 점검). 지운 객체 되살리기와 같은
    # 잣대다(`aliases.restore_dropped`). 임자는 말하지 않는다 — 보는 사람이 못 보는 객체일 수
    # 있다.
    taken = _held_elsewhere(db, row, object_type, [one.value for one in wanted])
    held = ""
    if taken:
        skip = {compare_key(one) for one in taken}
        wanted = [one for one in wanted if compare_key(one.value) not in skip]
        held = f"그 사이 다른 객체가 사용하는 별칭 {len(taken)}개({_quoted(taken)})"
        if _names([one.value for one in wanted]) == _names(now):
            return bulk.RowPlan(
                row=index,
                action="unchanged",
                label=entry.label,
                message=f"되돌릴 것이 {held}뿐이라 그대로 둡니다",
            )
    ctx.stamp(row)  # 별칭을 맞추면 객체의 `updated_at` 도 바뀐다(`aliases._touch`)
    try:
        # 겹침 오류는 보는 사람이 그 임자를 볼 수 있을 때만 이름으로 말한다(`viewer`) — 안 주면
        # 열람 제한으로 가린 객체의 이름이 되돌린 사람의 작업 오류에 실렸다.
        aliases.set_human(db, row, object_type, wanted, mode="replace", viewer=user)
    except AppError as caught:
        # 미리 본 뒤의 틈에 다른 객체가 가져갔다 — 작업 전체가 아니라 이 줄의 오류다(적용이면
        # 세이브포인트가 앞 줄까지 거둔다). 별칭을 쓰기 전에 거절하므로 반쯤 쓴 것은 없다.
        return bulk.RowPlan(
            row=index, action="error", label=entry.label, message=caught.message
        )
    db.flush()
    return bulk.RowPlan(
        row=index,
        action="update",
        label=entry.label,
        message=f"넣기 전 별칭으로 되돌립니다 — {held}는 제외합니다"
        if held
        else "넣기 전 별칭으로 되돌립니다",
    )


def _held_elsewhere(
    db: Session, row: ObjectInstance, object_type: ObjectType, values: list[str]
) -> list[str]:
    """되살릴 별칭 가운데 **지금 다른 객체가 쓰는 것** — 적은 차례대로. 겹침은 타입 전체에서
    본다(`aliases.require_free` 와 같은 `taken_by`)."""
    holders = aliases.taken_by(db, object_type, aliases.HUMAN, values)
    return [one for one in values if holders.get(compare_key(one)) not in (None, row.id)]


def _quoted(values: list[str], *, limit: int = 3) -> str:
    """「A」 · 「B」 · 「C」 외 n개 — 줄 하나에 실을 만큼만."""
    shown = " · ".join(f"「{one}」" for one in values[:limit])
    return f"{shown} 외 {len(values) - limit}개" if len(values) > limit else shown


def _names(values: list[Any]) -> set[str]:
    """별칭 값의 비교키 묶음 — 글자만 온 것도, `dump` 모양도 받는다."""
    out: set[str] = set()
    for one in values:
        text = one if isinstance(one, str) else str((one or {}).get("value") or "")
        if text.strip():
            out.add(compare_key(text))
    return out
