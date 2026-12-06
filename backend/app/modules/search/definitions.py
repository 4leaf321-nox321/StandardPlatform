"""정의 · 지표 · 저장한 뷰를 말로 찾기 — 통합 검색의 「정의」 줄(ADR 0114).

통합 검색은 객체만 찾았다. 그런데 현업 말(「CS 건」 · 「필드 클레임」)과 정의 이름
(「시장 서비스 건」)이 다르면 사람은 메뉴를 뒤지고, AI 는 스키마 전체를 읽고 짐작한다.
정의(타입 · 칸 · 관계 종류) · 지표 · 저장한 뷰를 이름 · slug · 키 · 설명으로 찾아, 첫 쪽에
게시판 글처럼 따로 세운다.

## 다른 이름은 설명의 첫 줄

정의에 별칭 칸을 따로 두지 않는다 — 고칠 길이 하나 더 생기고, 정의 가져오기 · 스냅샷 ·
허브 묶음이 모두 그 칸을 날라야 한다. 대신 **설명(칸은 도움말)의 첫 줄을 「다른 이름: A ·
B」** 로 적는 규칙을 GUIDE `modeling` · 정제 키트 판단표에 두고, 여기서 그 줄을 다른 이름으로
읽는다. 못 찾은 말 목록에 정의를 부르는 말이 쌓이거나 정의가 수백 개가 되면 칸을 세운다
(ADR 0114 「다음」).

## 메모리에서 거른다

정의 · 지표 · 뷰는 많아야 수백이다 — 색인 없이 다 읽어 거른다. 열람 제한(ADR 0112)으로 그
사람에게 가려진 타입과 칸, 가려진 지표, 그 사람이 못 여는 뷰는 빠진다(메뉴 · 지표 목록 · 뷰
목록과 같다).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import false, or_, select, true
from sqlalchemy.orm import Session

from app.modules.accounts.models import User
from app.modules.metrics import access as metric_access
from app.modules.metrics.models import MetricDef
from app.modules.objects.models import SavedView
from app.modules.ontology.models import ObjectType, PropertyDef, RelationType
from app.shared import viewlimits
from app.shared.permissions import my_workspace_ids

#: 첫 쪽에 싣는 줄 수 — 넘으면 `definitions_total` 로 말한다.
LIMIT = 10

#: 설명 첫 줄의 다른 이름 — 「다른 이름: CS 건 · 필드 클레임」(쉼표 · 가운뎃점 · 빗금으로
#: 가른다). 한글 입력기의 전각 쌍점 · 쉼표도 받는다.
ALIAS_LINE = re.compile(r"^\s*다른\s*이름\s*[:\uff1a]\s*(.+?)\s*$")
_ALIAS_SPLIT = re.compile(r"\s*[·,\uff0c\u3001/]\s*")

#: 같은 자리 안의 차례 — 타입이 먼저, 뷰가 끝.
KINDS = ("type", "metric", "property", "relation", "view")


def aliases_of(description: str | None) -> list[str]:
    """설명 첫 줄의 「다른 이름: …」 — 없으면 빈 목록."""
    lines = (description or "").strip().splitlines()
    found = ALIAS_LINE.match(lines[0]) if lines else None
    if found is None:
        return []
    return [one for one in _ALIAS_SPLIT.split(found.group(1)) if one]


def _norm(text: str) -> str:
    """띄어쓰기 · 대소문자를 무시한다 — 「필드클레임」 으로 「필드 클레임」 이 걸린다."""
    return re.sub(r"\s+", "", text).casefold()


@dataclass
class DefinitionHit:
    kind: str
    """type · property · relation · metric · view."""
    slug: str
    """타입 · 관계 종류 · 지표의 slug, 칸의 키, 뷰의 id."""
    label: str
    type_slug: str
    """칸 · 뷰가 속한 타입(타입이면 자기, 관계 종류 · 지표의 원천 타입은 지표만)."""
    type_label: str
    matched: str
    """어디서 걸렸나 — label · slug · alias · description."""
    alias: str
    """다른 이름으로 걸렸으면 그 이름."""
    description: str
    """설명의 첫 줄(다른 이름 줄이면 그다음 줄) — 무엇인지 한 줄로."""
    rank: int
    view_query: dict[str, Any] | None = None
    """뷰면 그 조건 — 화면이 그 조건으로 목록을 연다."""


@dataclass
class _Candidate:
    kind: str
    slug: str
    label: str
    type_slug: str
    type_label: str
    description: str
    type_id: uuid.UUID | None = None
    view_query: dict[str, Any] | None = None


def _summary(description: str) -> str:
    lines = [one.strip() for one in (description or "").strip().splitlines() if one.strip()]
    if lines and ALIAS_LINE.match(lines[0]):
        lines = lines[1:]
    return lines[0][:200] if lines else ""


def _rank(one: _Candidate, q: str, words: list[str]) -> tuple[int, str, str] | None:
    """(자리, 어디서, 다른 이름) — 꼭 맞음 0 · 그 말로 시작 1 · 이름에 듦 2 · 설명에만 듦 3."""
    aliases = aliases_of(one.description)
    names = [("label", one.label), ("slug", one.slug), *(("alias", a) for a in aliases)]
    for where, name in names:
        if _norm(name) == q:
            return 0, where, name if where == "alias" else ""
    for where, name in names:
        if _norm(name).startswith(q):
            return 1, where, name if where == "alias" else ""
    joined = " ".join(_norm(name) for _, name in names)
    if all(word in joined for word in words):
        alias = next((a for a in aliases if any(w in _norm(a) for w in words)), "")
        return 2, ("alias" if alias else "label"), alias
    if all(word in _norm(one.description or "") for word in words):
        return 3, "description", ""
    return None


def _candidates(db: Session, user: User) -> list[_Candidate]:
    limits = viewlimits.limits_of(user)
    types = [
        one
        for one in db.scalars(select(ObjectType).where(ObjectType.is_active.is_(True)))
        if not limits.hides_type(one.id)
    ]
    by_id = {one.id: one for one in types}
    out = [
        _Candidate("type", one.slug, one.label, one.slug, one.label, one.description, one.id)
        for one in types
    ]
    owners = list(by_id)
    if owners:
        for prop in db.scalars(
            select(PropertyDef).where(
                PropertyDef.owner_kind == "type", PropertyDef.owner_id.in_(owners)
            )
        ):
            owner = by_id[prop.owner_id]
            if prop.key in limits.masked_keys(owner.id):
                continue
            out.append(
                _Candidate(
                    "property",
                    prop.key,
                    prop.label,
                    owner.slug,
                    owner.label,
                    prop.help,
                    owner.id,
                )
            )
    out += [
        _Candidate("relation", one.slug, one.label, "", "", one.description)
        for one in db.scalars(select(RelationType).where(RelationType.is_active.is_(True)))
    ]
    metrics = metric_access.open_to(user, db.scalars(select(MetricDef)))
    out += [
        _Candidate(
            "metric",
            one.slug,
            one.label,
            by_id[one.source_type_id].slug if one.source_type_id in by_id else "",
            by_id[one.source_type_id].label if one.source_type_id in by_id else "",
            one.description,
            one.source_type_id,
        )
        for one in metrics
    ]
    mine = my_workspace_ids(db, user)
    views = db.scalars(
        select(SavedView).where(
            or_(
                SavedView.owner_user_id == user.id,
                SavedView.workspace_id.in_(mine) if mine else false(),
                true() if user.is_system_admin else false(),
            )
        )
    )
    out += [
        _Candidate(
            "view",
            str(one.id),
            one.name,
            by_id[one.type_id].slug,
            by_id[one.type_id].label,
            "",
            one.type_id,
            dict(one.query or {}),
        )
        for one in views
        if one.type_id in by_id
    ]
    return out


def search(
    db: Session,
    user: User,
    q: str,
    *,
    limit: int = LIMIT,
    exclude: set[uuid.UUID] | None = None,
) -> tuple[list[DefinitionHit], int]:
    """(맞는 정의 · 지표 · 뷰 — 꼭 맞는 것부터 `limit` 개, 전부의 수). `exclude` 는 뺀 타입 —
    그 타입 · 그 칸 · 그 타입의 뷰 · 그 타입이 원천인 지표가 함께 빠진다."""
    words = [_norm(one) for one in q.split() if one.strip()]
    whole = _norm(q)
    if not whole:
        return [], 0
    hits: list[DefinitionHit] = []
    for one in _candidates(db, user):
        if exclude and one.type_id in exclude:
            continue
        ranked = _rank(one, whole, words)
        if ranked is None:
            continue
        rank, where, alias = ranked
        hits.append(
            DefinitionHit(
                kind=one.kind,
                slug=one.slug,
                label=one.label,
                type_slug=one.type_slug,
                type_label=one.type_label,
                matched=where,
                alias=alias,
                description=_summary(one.description),
                rank=rank,
                view_query=one.view_query,
            )
        )
    hits.sort(key=lambda h: (h.rank, KINDS.index(h.kind), len(h.label), h.label, h.slug))
    return hits[:limit], len(hits)
