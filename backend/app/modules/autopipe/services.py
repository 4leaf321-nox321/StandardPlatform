"""자동 파이프라인(ADR 0124) — 과제가 바뀐 것을 엔진에 알리고(`changes`), 앞 단계의 판정을
허브 객체 「해석 결과」 로 적는다(`check` · `submit` · `status` · `result`). 서버 화면의
설정 · 준비 상태 · 「표준 모양으로 만들기」 도 여기다.

엔진이 부르는 길의 거절은 `details.reason` 에 계약의 낱말(`bad_request` · `permission` ·
`not_found` · `not_ready` · `conflict` · `infra`)을 싣는다 — MCP 가 그것을
`{"error": 낱말, "detail": 글}` 로 옮긴다. 입력이 모자라면 `details.missing` 도 싣는다.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import version as app_version
from app.config import Settings, get_settings
from app.modules.accounts.models import User
from app.modules.auth import delegation
from app.modules.autopipe import policy
from app.modules.autopipe.models import AutopipeSetting
from app.modules.autopipe.schemas import (
    AutoArtifactOut,
    AutoCatalogOut,
    AutoChangeOut,
    AutoChangesOut,
    AutoCheckIn,
    AutoCheckOut,
    AutoInputOut,
    AutoMetricOut,
    AutoMissingOut,
    AutopipeFieldOut,
    AutopipePreviewRowOut,
    AutopipeResultTypeIn,
    AutopipeServiceOut,
    AutopipeSettingIn,
    AutopipeSettingOut,
    AutopipeSetupOut,
    AutopipeTypeOut,
    AutoProfileEntryOut,
    AutoReadyOut,
    AutoResultOut,
    AutoStatusOut,
    AutoSubjectOut,
    AutoSubmitIn,
    AutoSubmitOut,
)
from app.modules.coreapi import services as core
from app.modules.flows import services as flow_services
from app.modules.objects import keylock, relations, system
from app.modules.objects.models import ObjectInstance, ObjectRelation
from app.modules.objects.services import (
    KEY_MAX,
    LABEL_MAX,
    properties_of,
    require_key_free,
    require_unique_properties,
)
from app.modules.ontology import importer, managed
from app.modules.ontology.models import ObjectType, PropertyDef, RelationType
from app.modules.ontology.services import validate_properties
from app.shared import audit, viewlimits
from app.shared.errors import AppError, code
from app.shared.permissions import visible_owner_clause
from app.shared.public_url import screen_base

#: 설정 한 행의 id.
SETTING_ID = 1
#: 서버 화면의 미리 보기 · 단계 값 목록의 상한.
PREVIEW_ROWS = 10
RAW_REVISION_VALUES = 30
#: 앞 단계 봉투의 `inputs[].kind` — 이 단계가 받은 결과 봉투.
UPSTREAM_KIND = "upstream"
#: `text` 칸에 담을 글자 상한.
SHORT_TEXT = 500


def _refused(number: int, word: str, message: str, *, status: int, **extra: Any) -> AppError:
    """엔진이 부르는 길의 거절 — `details.reason` 이 계약의 낱말이다."""
    return AppError(
        code("AUTOPIPE", number), message, status=status, details={"reason": word, **extra}
    )


def _iso(when: datetime | None) -> str:
    """ISO 8601 UTC(`Z`) — 계약의 시각 모양."""
    if when is None:
        return ""
    return when.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _refs(object_id: uuid.UUID | str) -> dict[str, str]:
    """`subject.refs` — 이 설치의 이름(`APP_SLUG`)으로 과제 객체 id 를 싣는다. 같은 번들로 띄운
    플랫폼마다 이름이 다르다(허브 · 논문 허브 …) — 포털은 앱마다 제 id 를 그 이름으로 둔다."""
    return {get_settings().app_slug: str(object_id)}


def _version() -> str:
    """비지 않는 앱 판(계약 3.3 — 모르면 `unknown`)."""
    return app_version.current() or app_version.UNKNOWN


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --- 설정 ---------------------------------------------------------------------------


@dataclass
class Config:
    """지금 설정 — 타입 · 칸 · 관계를 읽어 둔 것."""

    row: AutopipeSetting | None = None
    project_type: ObjectType | None = None
    project_defs: dict[str, PropertyDef] = field(default_factory=dict)
    revision_key: str = ""
    revision_map: dict[str, str] = field(default_factory=dict)
    input_keys: list[str] = field(default_factory=list)
    result_type: ObjectType | None = None
    result_defs: dict[str, PropertyDef] = field(default_factory=dict)
    relation_slug: str = ""
    relation: RelationType | None = None


def load(db: Session) -> Config:
    row = db.get(AutopipeSetting, SETTING_ID)
    if row is None:
        return Config()
    project_type = db.get(ObjectType, row.project_type_id) if row.project_type_id else None
    result_type = db.get(ObjectType, row.result_type_id) if row.result_type_id else None
    relation = (
        db.scalar(select(RelationType).where(RelationType.slug == row.relation_slug))
        if row.relation_slug
        else None
    )
    return Config(
        row=row,
        project_type=project_type,
        project_defs=_defs(db, project_type),
        revision_key=row.revision_key or "",
        revision_map={str(k): str(v) for k, v in (row.revision_map or {}).items()},
        input_keys=[str(one) for one in row.input_keys or []],
        result_type=result_type,
        result_defs=_defs(db, result_type),
        relation_slug=row.relation_slug or "",
        relation=relation,
    )


def _defs(db: Session, object_type: ObjectType | None) -> dict[str, PropertyDef]:
    if object_type is None:
        return {}
    return {one.key: one for one in properties_of(db, object_type.id)}


def project_problems(cfg: Config) -> list[str]:
    """과제 타입의 설정에서 고칠 것 — 첫 셋은 변경 목록을 막는다(`changes`)."""
    found = cfg.project_type
    if found is None:
        return [
            "과제 타입을 정하지 않았습니다 — 서버 › 포털 연결 › 자동 파이프라인에서 "
            "선택합니다."
        ]
    out: list[str] = []
    if not found.is_active:
        out.append(f"과제 타입 「{found.label}」 이 비활성입니다.")
    if found.key_policy == "none":
        out.append(
            f"과제 타입 「{found.label}」 은 식별자를 사용하지 않습니다 — 과제 key 가 없어 "
            "엔진이 과제를 가리킬 수 없습니다."
        )
    if cfg.revision_key and cfg.revision_key not in cfg.project_defs:
        out.append(
            f"개발 단계 칸 「{cfg.revision_key}」 이 과제 타입에 없습니다 — 단계는 늘 null "
            "입니다."
        )
    gone = [one for one in cfg.input_keys if one not in cfg.project_defs]
    if gone:
        out.append(f"입력 칸 {', '.join(gone)} 이 과제 타입에 없습니다.")
    return out


def _listing_problem(cfg: Config) -> str | None:
    """변경 목록을 낼 수 없는 까닭 — 단계 칸 · 입력 칸이 없는 것은 막지 않는다."""
    found = cfg.project_type
    if found is None:
        return project_problems(cfg)[0]
    if not found.is_active or found.key_policy == "none":
        return project_problems(cfg)[0]
    return None


def result_problems(cfg: Config) -> list[str]:
    """결과 타입 · 관계에서 고칠 것 — 하나라도 있으면 결과를 적지 않는다(`infra`)."""
    found = cfg.result_type
    if found is None:
        return [
            "결과 타입을 정하지 않았습니다 — 서버 › 포털 연결 › 자동 파이프라인의 「표준 "
            "모양으로 생성」 으로 생성하거나 선택합니다."
        ]
    out: list[str] = []
    label = found.label
    if not found.is_active:
        out.append(f"결과 타입 「{label}」 이 비활성입니다.")
    if system.is_system(found):
        out.append(
            f"결과 타입 「{label}」 은 다른 표를 비추는 타입이라 객체를 만들 수 없습니다."
        )
    refusal = managed.objects_refusal(found, what="만들지")
    if refusal:
        out.append(refusal)
    if found.key_policy == "none":
        out.append(
            f"결과 타입 「{label}」 은 식별자를 사용해야 합니다(중복을 식별자로 막습니다)."
        )
    if found.key_scope != "global":
        out.append(f"결과 타입 「{label}」 의 식별자는 전역이어야 합니다.")
    if cfg.project_type is not None and found.id == cfg.project_type.id:
        out.append("결과 타입과 과제 타입이 같습니다.")
    out.extend(_field_problems(cfg))
    out.extend(_relation_problems(cfg))
    return out


def _field_problems(cfg: Config) -> list[str]:
    out: list[str] = []
    for key, label, data_type, options in policy.RESULT_FIELDS:
        found = cfg.result_defs.get(key)
        if found is None:
            out.append(f"결과 타입에 「{label}」({key}) 칸이 없습니다.")
            continue
        if found.data_type != data_type or found.multi:
            out.append(f"결과 타입의 {key} 칸은 {data_type}(값 하나)이어야 합니다.")
            continue
        lacking = [one for one in options if one not in (found.enum_options or [])]
        if lacking:
            out.append(f"결과 타입의 {key} 칸에 고를 값 {', '.join(lacking)} 이 없습니다.")
    ours = {one[0] for one in policy.RESULT_FIELDS}
    required = [
        one.key
        for one in cfg.result_defs.values()
        if one.required and one.key not in ours and one.default_value in (None, "", [])
    ]
    if required:
        out.append(
            f"결과 타입의 필수 칸 {', '.join(sorted(required))} 을 자동 기록은 채우지 "
            "못합니다 — 기본값을 두거나 필수를 풉니다."
        )
    return out


def _relation_problems(cfg: Config) -> list[str]:
    if not cfg.relation_slug:
        return ["결과 → 과제 관계 종류를 정하지 않았습니다."]
    kind = cfg.relation
    if kind is None:
        return [f"관계 종류 {cfg.relation_slug} 가 없습니다."]
    out: list[str] = []
    if not kind.is_active:
        out.append(f"관계 종류 「{kind.label}」 이 비활성입니다.")
    owner = managed.owner_of(kind)
    if owner:
        out.append(f"관계 종류 「{kind.label}」 은 {owner} 가 관리해 여기서 잇지 않습니다.")
    if cfg.result_type is not None and cfg.project_type is not None:
        src = kind.src_type_slugs or []
        dst = kind.dst_type_slugs or []
        if src and cfg.result_type.slug not in src:
            out.append(f"관계 종류 「{kind.label}」 의 출발에 결과 타입이 없습니다.")
        if dst and cfg.project_type.slug not in dst:
            out.append(f"관계 종류 「{kind.label}」 의 도착에 과제 타입이 없습니다.")
    return out


# --- 서비스 계정 --------------------------------------------------------------------


@dataclass
class Service:
    email: str
    user: User | None
    problems: list[str]
    delegation_enabled: bool

    @property
    def ready(self) -> bool:
        return not self.problems

    @property
    def identity(self) -> bool:
        """`auto_profiles.service_identity` — 계정이 쓸 수 있고 게이트웨이 위임이 켜져 있다."""
        return self.ready and self.delegation_enabled

    def is_caller(self, caller: User) -> bool:
        return self.ready and self.user is not None and self.user.id == caller.id


def service_state(db: Session, settings: Settings | None = None) -> Service:
    settings = settings or get_settings()
    email = policy.service_email(settings)
    enabled = delegation.enabled(settings)
    if not email:
        return Service(
            email="",
            user=None,
            problems=[
                "서비스 계정 이메일(AUTOPIPE_SERVICE_EMAIL)을 .env 에 적지 않았습니다 — 포털 "
                "운영에게서 받습니다."
            ],
            delegation_enabled=enabled,
        )
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    problems: list[str] = []
    if user is None:
        problems.append(
            f"{email} 계정이 없습니다 — 운영자가 그 이메일로 계정을 만들어 승인합니다(앱이 "
            "만들지 않습니다)."
        )
    elif user.deleted_at is not None:
        problems.append(f"{email} 계정이 삭제됐습니다.")
    elif user.status == "pending":
        problems.append(f"{email} 계정이 승인 전입니다.")
    elif user.status != "active":
        problems.append(f"{email} 계정이 정지돼 있습니다.")
    elif user.is_system_admin:
        problems.append(
            f"{email} 계정이 시스템 관리자입니다 — 서비스 계정에는 관리자 권한을 주지 않습니다"
            "(규격 3.5)."
        )
    return Service(email=email, user=user, problems=problems, delegation_enabled=enabled)


def _service_refusal(service: Service, caller: User) -> str | None:
    """결과를 적을 수 없는 신원이면 그 까닭."""
    if not service.ready:
        return service.problems[0]
    if not service.is_caller(caller):
        return f"자동 파이프라인의 서비스 계정({service.email})만 결과를 적습니다."
    return None


# --- auto_changes -------------------------------------------------------------------


def _write_since(start: datetime | None, cursor: str | None) -> str:
    body = json.dumps(
        {"s": start.isoformat() if start else None, "c": cursor}, separators=(",", ":")
    )
    return base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii").rstrip("=")


def _read_since(raw: str | None) -> tuple[datetime | None, str | None]:
    """`next_since` → (지난번 시계, 쪽 커서). 비우면 처음부터."""
    text = (raw or "").strip()
    if not text:
        return None, None
    try:
        data = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        if not isinstance(data, dict):
            raise ValueError
        start = datetime.fromisoformat(data["s"]) if data.get("s") else None
        cursor = data.get("c") or None
        if start is not None and start.tzinfo is None:
            raise ValueError
        if cursor is not None and not isinstance(cursor, str):
            raise ValueError
    except (ValueError, KeyError, TypeError, UnicodeDecodeError, binascii.Error):
        raise _refused(
            6,
            "bad_request",
            "since 를 읽을 수 없습니다 — 지난 답의 next_since 를 그대로 주거나, 비우고 "
            "처음부터 받습니다.",
            status=400,
        ) from None
    return start, cursor


def _revision(
    cfg: Config, properties: Mapping[str, Any], masked: frozenset[str]
) -> str | None:
    key = cfg.revision_key
    if not key or key not in cfg.project_defs or key in masked:
        return None
    return policy.revision_code(properties.get(key), cfg.revision_map)


def _inputs_of(
    cfg: Config, properties: Mapping[str, Any], masked: frozenset[str]
) -> dict[str, Any]:
    return {
        key: properties.get(key)
        for key in cfg.input_keys
        if key in cfg.project_defs and key not in masked
    }


def _project_input(
    cfg: Config, row: ObjectInstance, masked: frozenset[str]
) -> tuple[str | None, AutoInputOut | None]:
    """(단계 코드, 과제의 입력) — key 가 없는 과제는 가리킬 수 없어 입력도 없다."""
    assert cfg.project_type is not None
    properties = row.properties or {}
    revision = _revision(cfg, properties, masked)
    if not row.key:
        return revision, None
    digest = policy.input_sha256(row.key, revision, _inputs_of(cfg, properties, masked))
    ref = f"{cfg.project_type.slug}:{row.key}"
    return revision, AutoInputOut(kind=policy.INPUT_KIND, ref=ref, sha256=digest)


def changes(db: Session, caller: User, *, since: str | None, limit: int) -> AutoChangesOut:
    """`auto_changes` — 과제 타입에서 `since` 뒤에 바뀐 과제(ADR 0124 §2).

    코어 변경 목록과 같은 함수(`core.changed_rows`)가 시계 · 커서 · 보이는 범위를 정한다.
    지운 과제 · 더 이상 안 보이는 과제는 싣지 않는다. 다른 과제로 합쳐진 과제는 이긴 쪽을
    한 번 싣는다. 감사 기록은 남기지 않는다 — 엔진이 2분마다 묻는다(접근 로그가 남는다)."""
    cfg = load(db)
    blocked = _listing_problem(cfg)
    if blocked is not None:
        raise _refused(7, "infra", blocked, status=409)
    assert cfg.project_type is not None
    start, cursor = _read_since(since)
    try:
        changed = core.changed_rows(
            db, caller, cfg.project_type, since=start, cursor=cursor, limit=limit
        )
    except AppError as failure:
        if failure.code != code("CORE", 2):
            raise
        raise _refused(6, "bad_request", failure.message, status=400) from None
    masked = viewlimits.limits_of(caller).masked_keys(cfg.project_type.id)
    winners = _winners(db, caller, cfg.project_type, changed.rows, changed.hidden)
    present = {one.id for one in changed.rows if one.deleted_at is None}
    placed: set[uuid.UUID] = set()
    items: list[AutoChangeOut] = []
    for one in changed.rows:
        if one.id in changed.hidden:
            continue
        row = one
        if one.deleted_at is not None:
            winner = winners.get(one.id)
            coming = winner is not None and start is not None and winner.updated_at > start
            if winner is None or winner.id in present or coming:
                continue
            row = winner
        if row.id in placed:
            continue
        placed.add(row.id)
        revision, found = _project_input(cfg, row, masked)
        if found is None or row.key is None:
            continue
        items.append(
            AutoChangeOut(
                subject=AutoSubjectOut(project=row.key, revision=revision, refs=_refs(row.id)),
                inputs=[found],
                ready=AutoReadyOut(current=row.status == "active" and revision is not None),
                updated_at=_iso(row.updated_at),
            )
        )
    if changed.more:
        return AutoChangesOut(
            items=items, next_since=_write_since(start, changed.next), complete=False
        )
    return AutoChangesOut(
        items=items, next_since=_write_since(changed.as_of, None), complete=True
    )


def _winners(
    db: Session,
    caller: User,
    project_type: ObjectType,
    rows: Sequence[ObjectInstance],
    hidden: set[uuid.UUID],
) -> dict[uuid.UUID, ObjectInstance]:
    """합쳐진 과제(무덤) → 이긴 쪽(살아 있고 · 같은 타입이고 · 보이는 것)."""
    graves = {
        one.id: one.merged_into_id
        for one in rows
        if one.deleted_at is not None and one.merged_into_id and one.id not in hidden
    }
    if not graves:
        return {}
    found = {
        one.id: one
        for one in db.scalars(
            select(ObjectInstance).where(
                ObjectInstance.id.in_(set(graves.values())),
                ObjectInstance.type_id == project_type.id,
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(caller, ObjectInstance.owner_workspace_id),
            )
        )
    }
    return {
        grave: found[winner]
        for grave, winner in graves.items()
        if winner is not None and winner in found
    }


# --- auto_profiles ------------------------------------------------------------------


def catalog(db: Session) -> AutoCatalogOut:
    """`auto_profiles` — profile 하나(`record-result`, 끝난 채로 돌아온다)."""
    service = service_state(db)
    return AutoCatalogOut(
        app_version=_version(),
        service_identity=service.identity,
        profiles=[
            AutoProfileEntryOut(
                id=policy.PROFILE_ID,
                title=policy.PROFILE_LABEL,
                description=policy.PROFILE_DESCRIPTION,
                version=1,
                inputs=[{"kind": UPSTREAM_KIND, "required": True}],
                sync=True,
                outputs=[policy.RESULT_ARTIFACT_KIND],
                cost=None,
            )
        ],
    )


# --- auto_check ---------------------------------------------------------------------


@dataclass
class _Envelope:
    step: str
    app: str
    body: dict[str, Any]


@dataclass
class _Examined:
    """확인 한 번 — `check` 가 답으로, `submit` 이 결과 객체로 쓴다."""

    cfg: Config
    missing: list[AutoMissingOut] = field(default_factory=list)
    inputs: list[AutoInputOut] = field(default_factory=list)
    project: ObjectInstance | None = None
    project_key: str | None = None
    revision: str | None = None
    judged: list[_Envelope] = field(default_factory=list)
    envelopes: list[_Envelope] = field(default_factory=list)

    def lack(self, kind: str, name: str, why: str) -> None:
        self.missing.append(
            AutoMissingOut.model_validate({"kind": kind, "name": name, "why": why})
        )


def _find_project(
    db: Session, caller: User, cfg: Config, key: str
) -> tuple[ObjectInstance | None, str]:
    """과제 key → 과제 객체(부른 사람이 볼 수 있는 것). 없으면 까닭."""
    assert cfg.project_type is not None
    rows = list(
        db.scalars(
            select(ObjectInstance)
            .where(
                ObjectInstance.type_id == cfg.project_type.id,
                ObjectInstance.key == key,
                ObjectInstance.deleted_at.is_(None),
                visible_owner_clause(caller, ObjectInstance.owner_workspace_id),
            )
            .limit(2)
        )
    )
    if not rows:
        return None, f"과제 {key} 를 찾을 수 없습니다(없거나 볼 수 없다)."
    if len(rows) > 1:
        return (
            None,
            f"과제 key {key} 인 과제가 여럿입니다(부서마다 식별자) — 하나로 정하지 못합니다.",
        )
    return rows[0], ""


def _canonical(body: Any) -> str:
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _envelope_problem(body: Any, project_key: str | None) -> str | None:
    """앞 단계 결과 봉투의 꼴이 틀렸으면 그 까닭(계약 3.3)."""
    if not isinstance(body, dict):
        return "결과 봉투가 JSON 객체가 아닙니다."
    if len(_canonical(body)) > policy.MAX_ENVELOPE_CHARS:
        return "결과 봉투가 100만 자를 넘습니다."
    run_ref = body.get("run_ref")
    if not isinstance(run_ref, str) or not run_ref.strip() or len(run_ref) > SHORT_TEXT:
        return "결과 봉투에 run_ref 가 없습니다."
    if body.get("verdict") not in policy.VERDICTS:
        return f"결과 봉투의 verdict 가 {' · '.join(policy.VERDICTS)} 중 하나가 아닙니다."
    version = body.get("app_version")
    if not isinstance(version, str) or not version.strip():
        return "결과 봉투에 app_version 이 없습니다."
    for name in ("metrics", "artifacts"):
        if not isinstance(body.get(name, []), list):
            return f"결과 봉투의 {name} 가 목록이 아닙니다."
    notes = body.get("notes", [])
    if not isinstance(notes, list) or not all(isinstance(one, str) for one in notes):
        return "결과 봉투의 notes 가 글자 목록이 아닙니다."
    for one in body.get("artifacts") or []:
        if not (
            isinstance(one, dict)
            and isinstance(one.get("kind"), str)
            and isinstance(one.get("location"), str)
        ):
            return "결과 봉투의 artifacts 가 {kind, location} 꼴이 아닙니다."
    subject = body.get("subject")
    if isinstance(subject, dict) and project_key is not None:
        theirs = subject.get("project")
        if theirs is not None and theirs != project_key:
            return (
                f"앞 단계 봉투의 과제({_clip(str(theirs), 60)})가 이 실행의 과제와 다릅니다."
            )
    return None


def _examine(
    db: Session,
    caller: User,
    subject: Mapping[str, Any],
    profile: str,
    upstream: Mapping[str, Any] | None,
) -> _Examined:
    """`check` · `submit` 이 같은 판단을 쓴다 — **아무것도 쓰지 않는다.**"""
    cfg = load(db)
    seen = _Examined(cfg=cfg)
    refusal = _service_refusal(service_state(db), caller)
    if refusal:
        seen.lack("permission", "service_account", refusal)
    if profile != policy.PROFILE_ID:
        seen.lack(
            "input",
            "profile",
            f"이 플랫폼의 자동 profile 이 아닙니다: {_clip(profile, 64)} — "
            f"{policy.PROFILE_ID} 하나뿐입니다.",
        )
    for problem in [*_blocking_project_problems(cfg), *result_problems(cfg)]:
        seen.lack("infra", "setting", problem)

    raw_key = subject.get("project")
    key = raw_key.strip() if isinstance(raw_key, str) else ""
    if not key or len(key) > KEY_MAX or key != raw_key:
        seen.lack("project_key", "project", "과제 key(subject.project)가 없습니다.")
    else:
        seen.project_key = key
    raw_revision = subject.get("revision")
    if raw_revision is not None and not (
        isinstance(raw_revision, str) and policy.is_revision_code(raw_revision)
    ):
        seen.lack(
            "revision",
            "revision",
            "개발 단계(subject.revision)가 계약 코드가 아닙니다: "
            f"{_clip(str(raw_revision), 40)}",
        )
    elif isinstance(raw_revision, str):
        seen.revision = raw_revision

    if seen.project_key and cfg.project_type is not None and cfg.project_type.is_active:
        project, why = _find_project(db, caller, cfg, seen.project_key)
        if project is None:
            seen.lack("project_key", "project", why)
        else:
            seen.project = project
            masked = viewlimits.limits_of(caller).masked_keys(cfg.project_type.id)
            _revision_now, found = _project_input(cfg, project, masked)
            if found is not None:
                seen.inputs.append(found)

    _read_upstream(seen, upstream)
    return seen


def _blocking_project_problems(cfg: Config) -> list[str]:
    """결과 기록을 막는 과제 쪽 설정 — 단계 칸 · 입력 칸이 없는 것은 막지 않는다."""
    blocked = _listing_problem(cfg)
    return [blocked] if blocked else []


def _read_upstream(seen: _Examined, upstream: Mapping[str, Any] | None) -> None:
    if not isinstance(upstream, Mapping) or not upstream:
        seen.lack(
            "input",
            "upstream",
            "앞 단계의 결과 봉투가 없습니다 — 규칙에서 이 단계가 해석 단계를 needs 로 "
            "가리켜야 합니다.",
        )
        return
    for step in sorted(upstream, key=str):
        body = upstream[step]
        problem = _envelope_problem(body, seen.project_key)
        name = f"upstream.{_clip(str(step), 60)}"
        if problem is not None:
            seen.lack("input", name, problem)
            continue
        envelope = _Envelope(step=str(step), app=policy.app_of(body), body=body)
        seen.envelopes.append(envelope)
        digest = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
        ref = f"{_clip(str(step), 60)}:{_clip(str(body['run_ref']), 200)}"
        seen.inputs.append(AutoInputOut(kind=UPSTREAM_KIND, ref=ref, sha256=digest))
        if envelope.app not in policy.SOURCE_ONLY_APPS:
            seen.judged.append(envelope)
    if seen.envelopes and not seen.judged:
        seen.lack(
            "input",
            "upstream",
            "판정한 앞 단계(해석) 봉투가 없습니다 — CompCore 봉투만으로는 결과를 적지 "
            "않습니다.",
        )


def check(db: Session, caller: User, body: AutoCheckIn) -> AutoCheckOut:
    """`auto_check` — **읽기만 한다**(POST 는 봉투를 싣느라)."""
    seen = _examine(db, caller, body.subject, body.profile, body.upstream)
    return AutoCheckOut(ready=not seen.missing, missing=seen.missing, inputs=seen.inputs)


# --- auto_submit --------------------------------------------------------------------


def _number_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return _clip(str(value), 40)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return f"{value:g}" if isinstance(value, float) else str(value)


def _metrics_text(metrics: Sequence[Any]) -> str:
    """주요 수치 — 줄마다 이름 · 값 · 단위 · 기준 · 기준 출처 · 판정."""
    lines: list[str] = []
    for one in metrics:
        if not isinstance(one, Mapping):
            continue
        name = str(one.get("label") or one.get("name") or "").strip()
        if one.get("label") and one.get("name") and one.get("label") != one.get("name"):
            name = f"{one.get('label')}({one.get('name')})"
        unit = str(one.get("unit") or "").strip()
        line = f"{name} = {_number_text(one.get('value'))}{(' ' + unit) if unit else ''}"
        limit = one.get("limit")
        if limit is not None:
            line += f" · 기준 {_number_text(limit)}{(' ' + unit) if unit else ''}"
        source = one.get("limit_source")
        if source:
            line += f" ({_clip(str(source), 120)})"
        verdict = one.get("verdict")
        if verdict:
            line += f" · {verdict}"
        lines.append(_clip(line, 400))
    return _clip("\n".join(lines), policy.MAX_TEXT_CHARS)


def _sources_text(envelopes: Sequence[_Envelope]) -> str:
    """원본 위치 — 앞 단계마다 앱 · 실행 id · 산출물 위치."""
    lines: list[str] = []
    for one in envelopes:
        body = one.body
        head = (
            f"[{one.step}] {one.app} · 실행 {body.get('run_ref')} · "
            f"판 {body.get('app_version')}"
        )
        lines.append(_clip(head, 400))
        for artifact in body.get("artifacts") or []:
            lines.append(_clip(f"  {artifact.get('kind')}: {artifact.get('location')}", 600))
    return _clip("\n".join(lines), policy.MAX_TEXT_CHARS)


def _finished(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        when = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC).isoformat()


def _result_values(seen: _Examined, envelope: _Envelope) -> dict[str, Any]:
    body = envelope.body
    values: dict[str, Any] = {
        "verdict": body["verdict"],
        policy.REVIEW_KEY: policy.REVIEW_OPEN,
        "project_key": seen.project_key,
        "revision": seen.revision,
        "app": _clip(envelope.app, SHORT_TEXT),
        "profile": _clip(str(body.get("profile") or ""), SHORT_TEXT) or None,
        "app_version": _clip(str(body["app_version"]), SHORT_TEXT),
        "run_ref": _clip(str(body["run_ref"]), SHORT_TEXT),
        "finished_at": _finished(body.get("finished_at")),
        "metrics": _metrics_text(body.get("metrics") or []) or None,
        "sources": _sources_text(seen.envelopes) or None,
        "notes": _clip("\n".join(body.get("notes") or []), policy.MAX_TEXT_CHARS) or None,
    }
    return {key: value for key, value in values.items() if value is not None}


def _result_label(seen: _Examined, envelope: _Envelope) -> str:
    profile = str(envelope.body.get("profile") or "").strip()
    head = " · ".join(
        part
        for part in (seen.project_key, seen.revision, f"{envelope.app} {profile}".strip())
        if part
    )
    return _clip(f"{head} — {envelope.body['verdict']}", LABEL_MAX)


def _existing(db: Session, result_type: ObjectType, key: str) -> ObjectInstance | None:
    """그 식별자의 결과 객체 — **지운 것도** 「있다」 로 본다(ADR 0124 정한 것 7)."""
    return db.scalar(
        select(ObjectInstance)
        .where(ObjectInstance.type_id == result_type.id, ObjectInstance.key == key)
        .order_by(ObjectInstance.created_at)
        .limit(1)
    )


def submit(db: Session, caller: User, body: AutoSubmitIn) -> AutoSubmitOut:
    """`auto_submit` — 결과 객체와 과제로 가는 관계를 **한 트랜잭션**으로 만들고 `done`.

    같은 `idem_key` 면 새로 만들지 않고 처음 만든 것을 `created: false` 로 준다 — 식별자를
    잠그고(`keylock`) 찾으므로 동시에 두 번 와도 객체는 하나다. 이미 있는 결과 객체는 고치지
    않는다(사람이 확정했어도, 지웠어도)."""
    if not policy.IDEM_KEY.fullmatch(body.idem_key):
        raise _refused(
            1, "bad_request", "idem_key 는 64자 소문자 16진수여야 합니다.", status=400
        )
    refusal = _service_refusal(service_state(db), caller)
    if refusal:
        raise _refused(2, "permission", refusal, status=403)
    cfg = load(db)
    problems = [*_blocking_project_problems(cfg), *result_problems(cfg)]
    if problems:
        raise _refused(
            3,
            "not_ready",
            "결과를 적을 설정이 갖춰지지 않았습니다 — " + " ".join(problems[:3]),
            status=409,
            missing=[{"kind": "infra", "name": "setting", "why": one} for one in problems],
        )
    assert cfg.result_type is not None and cfg.relation is not None
    result_type, kind = cfg.result_type, cfg.relation
    first_key = policy.result_key(body.idem_key, 1)
    # **찾기 전에 잠근다** — 함께 온 두 호출이 둘 다 「없다」 를 보고 둘 다 만들지 않게.
    keylock.hold_values(db, result_type, owner_workspace_id=None, key=first_key)
    found = _existing(db, result_type, first_key)
    if found is not None:
        db.commit()  # 잠금을 푼다 — 읽기만 했다.
        return AutoSubmitOut(run_ref=str(found.id), state="done", created=False)

    seen = _examine(db, caller, body.subject, body.profile, body.upstream)
    if seen.missing:
        db.rollback()
        raise _refused(
            3,
            "not_ready",
            "입력이 갖춰지지 않아 적지 않았습니다 — "
            + " ".join(_clip(one.why, 160) for one in seen.missing[:5]),
            status=409,
            missing=[one.model_dump(mode="json") for one in seen.missing],
        )
    assert seen.project is not None
    try:
        made = _write(db, caller, seen, result_type, kind, body.idem_key)
    except AppError as failure:
        db.rollback()
        raise _refused(
            11, "infra", f"결과를 적지 못했습니다 — {failure.message}", status=409
        ) from failure
    db.commit()
    return AutoSubmitOut(run_ref=str(made[0].id), state="done", created=True)


def _write(
    db: Session,
    caller: User,
    seen: _Examined,
    result_type: ObjectType,
    kind: RelationType,
    idem_key: str,
) -> list[ObjectInstance]:
    """결과 객체(판정한 봉투마다 하나)와 과제로 가는 관계 — 커밋하지 않는다."""
    project = seen.project
    assert project is not None
    owner = project.owner_workspace_id
    keys = [policy.result_key(idem_key, order) for order in range(1, len(seen.judged) + 1)]
    for key in keys[1:]:
        keylock.hold_values(db, result_type, owner_workspace_id=None, key=key)
    defs = list(seen.cfg.result_defs.values())
    made: list[ObjectInstance] = []
    for key, envelope in zip(keys, seen.judged, strict=True):
        values = validate_properties(defs, _result_values(seen, envelope), apply_defaults=True)
        keylock.hold_values(
            db, result_type, owner_workspace_id=owner, defs=defs, values=values
        )
        require_key_free(db, result_type, key, owner_workspace_id=owner)
        require_unique_properties(db, result_type, defs, values, owner_workspace_id=owner)
        flowed = flow_services.check(
            db,
            caller,
            result_type,
            owner_workspace_id=owner,
            before=None,
            after=values,
            creating=True,
        )
        row = ObjectInstance(
            type_id=result_type.id,
            key=key,
            label=_result_label(seen, envelope),
            properties=values,
            owner_workspace_id=owner,
            created_by_id=caller.id,
        )
        db.add(row)
        db.flush()
        audit.record(
            db,
            action="object.create",
            actor=caller,
            target_table="objects",
            target_id=row.id,
            target_label=f"{result_type.slug}:{row.label}",
            workspace_id=owner,
        )
        flow_services.record(db, row.id, flowed, path="create", user=caller, creating=True)
        evidence = policy.EVIDENCE.format(
            app=envelope.app,
            profile=envelope.body.get("profile") or "-",
            run_ref=envelope.body["run_ref"],
            version=envelope.body["app_version"],
        )
        relations.add_edge(
            db,
            caller,
            kind,
            row,
            project,
            properties={},
            evidence_note=_clip(evidence, 500),
            valid_from=None,
            valid_to=None,
        )
        made.append(row)
    audit.record(
        db,
        action="autopipe.record",
        actor=caller,
        target_table="objects",
        target_id=made[0].id,
        target_label=f"{result_type.slug}:{made[0].key}",
        workspace_id=owner,
        changes={
            "idem_key": idem_key,
            "project": seen.project_key,
            "revision": seen.revision,
            "results": [str(one.id) for one in made],
            "upstream": [one.step for one in seen.envelopes],
        },
    )
    return made


# --- auto_status · auto_result ------------------------------------------------------


def _run_rows(db: Session, caller: User, run_ref: str) -> list[ObjectInstance]:
    """`run_ref`(첫 결과 객체의 id) → 그 실행의 결과 객체들(지운 것 포함, 식별자 차례)."""
    missing = _refused(
        4, "not_found", f"자동 기록을 찾을 수 없습니다: {_clip(run_ref, 80)}", status=404
    )
    try:
        wanted = uuid.UUID(run_ref)
    except ValueError:
        raise missing from None
    seen = visible_owner_clause(caller, ObjectInstance.owner_workspace_id)
    first = db.scalar(select(ObjectInstance).where(ObjectInstance.id == wanted, seen))
    if first is None or not first.key or policy.run_key(first.key) != first.key:
        raise missing
    rows = [first]
    for one in db.scalars(
        select(ObjectInstance).where(
            ObjectInstance.type_id == first.type_id,
            ObjectInstance.key.startswith(first.key + "-", autoescape=True),
            seen,
        )
    ):
        if one.key and policy.run_key(one.key) == first.key:
            rows.append(one)
    rows[1:] = sorted(rows[1:], key=lambda one: int((one.key or "-0").rsplit("-", 1)[1]))
    return rows


def status(db: Session, caller: User, run_ref: str) -> AutoStatusOut:
    """`auto_status` — 결과 객체가 있으면 `done`(만들 때 끝난다)."""
    rows = _run_rows(db, caller, run_ref)
    alive = [one for one in rows if one.deleted_at is None]
    detail = f"결과 객체 {len(rows)}개를 적었다"
    if len(alive) < len(rows):
        detail += f"(사람이 {len(rows) - len(alive)}개를 삭제했다)"
    return AutoStatusOut(state="done", progress=1.0, detail=detail)


def _screen_url(type_slug: str, object_id: uuid.UUID) -> str:
    settings = get_settings()
    path = f"/o/{type_slug}/{object_id}"
    base = screen_base(settings)
    return f"{base}{path}" if base else f"{settings.base_path}{path}"


def result(db: Session, caller: User, run_ref: str) -> AutoResultOut:
    """`auto_result` — 기록 단계의 결과 봉투. 판정은 `unknown` 이다(앞 단계가 판정했다)."""
    rows = _run_rows(db, caller, run_ref)
    first = rows[0]
    object_type = db.get(ObjectType, first.type_id)
    assert object_type is not None
    limits = viewlimits.limits_of(caller)
    shown = limits.mask(object_type.id, first.properties or {})
    review = (
        "(가려진 값)"
        if policy.REVIEW_KEY in limits.masked_keys(object_type.id)
        else shown.get(policy.REVIEW_KEY) or policy.REVIEW_OPEN
    )
    edge = db.scalar(
        select(ObjectRelation.dst_object_id)
        .where(ObjectRelation.src_object_id == first.id)
        .order_by(ObjectRelation.created_at)
        .limit(1)
    )
    project_key = shown.get("project_key")
    revision = shown.get("revision")
    notes = [policy.NOTE_RECORDED.format(review=review)]
    notes.extend(
        policy.NOTE_DELETED.format(key=one.key) for one in rows if one.deleted_at is not None
    )
    return AutoResultOut(
        run_ref=str(first.id),
        subject=AutoSubjectOut(
            project=project_key if isinstance(project_key, str) else None,
            revision=revision if isinstance(revision, str) and revision else None,
            refs=_refs(edge) if edge else {},
        ),
        profile=policy.PROFILE_ID,
        app_version=_version(),
        verdict="unknown",
        metrics=[
            AutoMetricOut(
                name="objects_written",
                label="기록한 결과",
                unit=policy.COUNT_UNIT,
                value=len(rows),
            )
        ],
        artifacts=[
            AutoArtifactOut(
                kind=policy.RESULT_ARTIFACT_KIND,
                location=_screen_url(object_type.slug, one.id),
            )
            for one in rows
            if one.deleted_at is None
        ],
        inputs=[],
        notes=notes,
        finished_at=_iso(first.created_at),
    )


# --- 서버 화면(시스템 관리자) -------------------------------------------------------


def _type_out(object_type: ObjectType, defs: Sequence[PropertyDef]) -> AutopipeTypeOut:
    return AutopipeTypeOut(
        slug=object_type.slug,
        label=object_type.label,
        key_policy=object_type.key_policy,
        fields=[
            AutopipeFieldOut(
                key=one.key,
                label=one.label,
                data_type=one.data_type,
                enum_options=list(one.enum_options or []) if one.data_type == "enum" else [],
            )
            for one in defs
        ],
    )


def _setting_out(db: Session, cfg: Config) -> AutopipeSettingOut:
    row = cfg.row
    who = db.get(User, row.updated_by_id) if row and row.updated_by_id else None
    return AutopipeSettingOut(
        project_type=(
            _type_out(cfg.project_type, list(cfg.project_defs.values()))
            if cfg.project_type
            else None
        ),
        revision_key=cfg.revision_key,
        revision_map=cfg.revision_map,
        input_keys=cfg.input_keys,
        result_type=(
            _type_out(cfg.result_type, list(cfg.result_defs.values()))
            if cfg.result_type
            else None
        ),
        relation_slug=cfg.relation_slug,
        updated_at=row.updated_at if row else None,
        updated_by_name=who.display_name if who else None,
    )


def _service_out(service: Service) -> AutopipeServiceOut:
    user = service.user
    return AutopipeServiceOut(
        email=service.email,
        account_found=user is not None,
        user_id=user.id if user else None,
        display_name=user.display_name if user else None,
        delegation_enabled=service.delegation_enabled,
        ready=service.ready,
        problems=[
            *service.problems,
            *(
                []
                if service.delegation_enabled
                else [
                    "게이트웨이 위임이 꺼져 있습니다(HEAX_SSO_SECRET) — 엔진이 부르지 "
                    "못합니다."
                ]
            ),
        ],
    )


def _preview(
    db: Session, admin: User, cfg: Config
) -> tuple[list[AutopipePreviewRowOut], list[str]]:
    if cfg.project_type is None:
        return [], []
    masked = viewlimits.limits_of(admin).masked_keys(cfg.project_type.id)
    rows = db.scalars(
        select(ObjectInstance)
        .where(
            ObjectInstance.type_id == cfg.project_type.id,
            ObjectInstance.deleted_at.is_(None),
            visible_owner_clause(admin, ObjectInstance.owner_workspace_id),
        )
        .order_by(ObjectInstance.updated_at.desc(), ObjectInstance.id)
        .limit(PREVIEW_ROWS)
    ).all()
    key = cfg.revision_key
    preview = []
    for one in rows:
        revision = _revision(cfg, one.properties or {}, masked)
        raw = (one.properties or {}).get(key) if key and key not in masked else None
        preview.append(
            AutopipePreviewRowOut(
                id=one.id,
                key=one.key,
                label=one.label,
                status=one.status,
                raw_revision=raw,
                revision=revision,
                current=one.status == "active" and revision is not None,
            )
        )
    values: list[str] = []
    if key and key in cfg.project_defs and key not in masked:
        text = ObjectInstance.properties[key].astext
        values = [
            str(value)
            for value, _count in db.execute(
                select(text, func.count())
                .where(
                    ObjectInstance.type_id == cfg.project_type.id,
                    ObjectInstance.deleted_at.is_(None),
                    text.is_not(None),
                    visible_owner_clause(admin, ObjectInstance.owner_workspace_id),
                )
                .group_by(text)
                .order_by(func.count().desc(), text)
                .limit(RAW_REVISION_VALUES)
            ).all()
        ]
    return preview, values


#: 대응표에 고를 수 있는 코드의 보기.
REVISION_CODES: tuple[str, ...] = (
    "pre",
    *(f"dv{n}" for n in range(1, 4)),
    "dvr",
    *(f"pv{n}" for n in range(1, 4)),
    "pvr",
    "pra",
    "mp",
)


def setup(db: Session, admin: User) -> AutopipeSetupOut:
    """서버 › 포털 연결 › 자동 파이프라인 — 설정 · 서비스 계정 · 고칠 것 · 고를 것 ·
    미리 보기."""
    cfg = load(db)
    service = service_state(db)
    types = [
        one
        for one in db.scalars(select(ObjectType).order_by(ObjectType.label, ObjectType.slug))
        if one.is_active and not system.is_system(one)
    ]
    preview, values = _preview(db, admin, cfg)
    return AutopipeSetupOut(
        service=_service_out(service),
        setting=_setting_out(db, cfg),
        problems=[*project_problems(cfg), *result_problems(cfg)],
        service_identity=service.identity,
        revision_codes=list(REVISION_CODES),
        types=[_type_out(one, properties_of(db, one.id)) for one in types],
        relations=[
            {
                "slug": one.slug,
                "label": one.label,
                "src_type_slugs": list(one.src_type_slugs or []),
                "dst_type_slugs": list(one.dst_type_slugs or []),
            }
            for one in db.scalars(
                select(RelationType).order_by(RelationType.label, RelationType.slug)
            )
            if one.is_active
        ],
        preview=preview,
        raw_revision_values=values,
    )


def _invalid(message: str) -> AppError:
    return AppError(code("AUTOPIPE", 9), message, status=422)


def _type_by_slug(db: Session, slug: str, what: str) -> ObjectType | None:
    if not slug:
        return None
    found = db.scalar(select(ObjectType).where(ObjectType.slug == slug))
    if found is None:
        raise _invalid(f"{what} {slug} 가 없습니다.")
    return found


def save_setting(db: Session, admin: User, body: AutopipeSettingIn) -> AutopipeSetupOut:
    """설정 저장 — 고른 타입 · 칸이 있는지만 본다(나머지는 「고칠 것」 이 말한다)."""
    project_type = _type_by_slug(db, body.project_type_slug.strip(), "과제 타입")
    result_type = _type_by_slug(db, body.result_type_slug.strip(), "결과 타입")
    keys = set(_defs(db, project_type)) if project_type else set()
    revision_key = body.revision_key.strip()
    if revision_key and revision_key not in keys:
        raise _invalid(f"개발 단계 칸 {revision_key} 이 과제 타입에 없습니다.")
    input_keys = list(dict.fromkeys(one.strip() for one in body.input_keys if one.strip()))
    gone = [one for one in input_keys if one not in keys]
    if gone:
        raise _invalid(f"입력 칸 {', '.join(gone)} 이 과제 타입에 없습니다.")
    mapping: dict[str, str] = {}
    for raw, wanted in body.revision_map.items():
        word, target = raw.strip(), wanted.strip()
        if not word:
            continue
        if len(word) > 100:
            raise _invalid(f"대응표의 낱말이 너무 깁니다: {word[:40]}…")
        if not policy.is_revision_code(target):
            raise _invalid(f"대응표의 {word} → {target} 는 계약 코드가 아닙니다.")
        mapping[word] = target
    relation_slug = body.relation_slug.strip()
    if relation_slug and not db.scalar(
        select(RelationType.id).where(RelationType.slug == relation_slug)
    ):
        raise _invalid(f"관계 종류 {relation_slug} 가 없습니다.")
    row = db.get(AutopipeSetting, SETTING_ID)
    before = _audit_view(row)
    if row is None:
        row = AutopipeSetting(id=SETTING_ID)
        db.add(row)
    row.project_type_id = project_type.id if project_type else None
    row.revision_key = revision_key
    row.revision_map = mapping
    row.input_keys = input_keys
    row.result_type_id = result_type.id if result_type else None
    row.relation_slug = relation_slug
    row.updated_by_id = admin.id
    db.flush()
    audit.record(
        db,
        action="autopipe.settings",
        actor=admin,
        target_table="autopipe_settings",
        target_id=None,
        target_label="자동 파이프라인 설정",
        changes={"before": before, "after": _audit_view(row)},
    )
    db.commit()
    return setup(db, admin)


def _audit_view(row: AutopipeSetting | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "project_type_id": str(row.project_type_id) if row.project_type_id else None,
        "revision_key": row.revision_key,
        "revision_map": dict(row.revision_map or {}),
        "input_keys": list(row.input_keys or []),
        "result_type_id": str(row.result_type_id) if row.result_type_id else None,
        "relation_slug": row.relation_slug,
    }


def _result_payload(body: AutopipeResultTypeIn, project_type: ObjectType) -> dict[str, Any]:
    properties: list[dict[str, Any]] = []
    for key, label, data_type, options in policy.RESULT_FIELDS:
        one: dict[str, Any] = {"key": key, "label": label, "data_type": data_type}
        if options:
            one["enum_options"] = list(options)
        if key == policy.REVIEW_KEY:
            one["default_value"] = policy.REVIEW_OPEN
            one["required"] = True
        if key == "verdict":
            one["required"] = True
        properties.append(one)
    result: dict[str, Any] = {
        "slug": body.slug,
        "label": body.label,
        "description": (
            "자동 파이프라인(HWAX 포털)이 앞 단계(해석)의 판정을 적은 결과 — 사람이 "
            "「확인」 을 확정 · 반려로 고친다."
        ),
        "kind_class": "record",
        "usage": "log",
        "key_policy": "required",
        "key_scope": "global",
        "properties": properties,
    }
    if body.nav_group_slug:
        result["nav_group_slug"] = body.nav_group_slug
    return {
        "types": [result],
        "relation_types": [
            {
                "slug": body.relation_slug,
                "label": policy.DEFAULT_RELATION_LABEL,
                "inverse_label": policy.DEFAULT_RELATION_INVERSE,
                "directed": True,
                "cardinality": "many_to_one",
                "src_type_slugs": [body.slug],
                "dst_type_slugs": [project_type.slug],
            }
        ],
    }


def make_result_type(db: Session, admin: User, body: AutopipeResultTypeIn) -> AutopipeSetupOut:
    """「표준 모양으로 만들기」 — 결과 타입 · 과제로 가는 관계 · 확인 칸의 상태 흐름을 한
    트랜잭션으로 만들고 설정에 적는다. 같은 slug 가 이미 있으면 만들지 않는다(409)."""
    cfg = load(db)
    if cfg.project_type is None:
        raise AppError(code("AUTOPIPE", 10), "과제 타입을 먼저 선택해 저장하세요.", status=409)
    if db.scalar(select(ObjectType.id).where(ObjectType.slug == body.slug)):
        raise AppError(
            code("AUTOPIPE", 10),
            f"타입 {body.slug} 가 이미 있습니다 — 그 타입을 결과 타입으로 선택하거나 다른 "
            "slug 로 생성합니다.",
            status=409,
        )
    if db.scalar(select(RelationType.id).where(RelationType.slug == body.relation_slug)):
        raise AppError(
            code("AUTOPIPE", 10),
            f"관계 종류 {body.relation_slug} 가 이미 있습니다 — 다른 slug 로 만듭니다.",
            status=409,
        )
    payload = _result_payload(body, cfg.project_type)
    try:
        plan = importer.apply(
            db, payload, actor=admin, reason="자동 파이프라인 결과 타입", in_request=True
        )
    except ValueError as caught:
        db.rollback()
        raise AppError(code("AUTOPIPE", 10), str(caught), status=409) from None
    if plan.errors:
        db.rollback()
        raise AppError(
            code("AUTOPIPE", 10),
            "결과 타입을 만들지 못했습니다: " + "; ".join(plan.errors[:5]),
            status=409,
        )
    draft = flow_services.draft(
        db,
        type_slug=body.slug,
        property_key=policy.REVIEW_KEY,
        steps=[
            {"from": policy.REVIEW_OPEN, "to": policy.REVIEW_CONFIRMED},
            {"from": policy.REVIEW_OPEN, "to": policy.REVIEW_REJECTED},
        ],
        initial=[policy.REVIEW_OPEN],
        mode="block",
    )
    flow = flow_services.create(db, admin, draft)
    audit.record(
        db,
        action="ontology.flow.create",
        actor=admin,
        target_table="state_flows",
        target_id=flow.id,
        target_label=f"{body.slug}.{policy.REVIEW_KEY}",
        changes={"mode": flow.mode, "steps": flow.steps, "initial": flow.initial},
    )
    made = db.scalar(select(ObjectType).where(ObjectType.slug == body.slug))
    assert made is not None
    row = db.get(AutopipeSetting, SETTING_ID)
    assert row is not None  # 과제 타입을 골랐으면 행이 있다
    row.result_type_id = made.id
    row.relation_slug = body.relation_slug
    row.updated_by_id = admin.id
    audit.record(
        db,
        action="autopipe.result_type",
        actor=admin,
        target_table="object_types",
        target_id=made.id,
        target_label=made.slug,
        changes={"relation": body.relation_slug, "changed": len(plan.changes)},
    )
    db.commit()
    return setup(db, admin)
