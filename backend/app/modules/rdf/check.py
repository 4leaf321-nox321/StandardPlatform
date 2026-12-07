"""질의가 부르는 이름을 정의와 견준다(ADR 0115) — 조용한 0건 대신 거절과 안내.

AI 가 짠 SPARQL 이 틀린 이름(`sp:modle`) · 범위 밖 타입 · 추론 없이는 없는 술어
(`sp:rel.x.inverse`)를 부르면 그래프에 그 트리플이 없어 **오류 없이 0건**이었다 — AI 는 그것을
「없다」 로 읽고 사람에게 그렇게 답한다.

질의 나무에서 **자리**를 본다: 술어 자리(속성 경로 `^` · `/` · `+` 안까지), `a` 의 타입 자리,
개체 IRI 의 주어 자리. FILTER · VALUES 안의 IRI 는 견주지 않는다 — `FILTER(?t != sp:case)` 는
그것을 부르는 것이 아니고, `sp:case rdfs:label ?l` 은 정의를 묻는 것이다(정의는 늘 실린다).

정의 이름은 질의마다 DB 에서 읽는다 — 타입 · 인터페이스 · 칸 · 관계 종류의 slug 와 키뿐이라
가볍고, 묻는 사이에 정의가 바뀌어도 낡은 사본을 들고 거절하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rdflib import RDF, RDFS, Literal, URIRef
from rdflib.namespace import DCTERMS, PROV, SKOS
from rdflib.paths import AlternativePath, InvPath, MulPath, NegatedPath, Path, SequencePath
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.objects.resolve import near_options
from app.modules.ontology import interfaces
from app.modules.ontology.models import ObjectInterface, ObjectType, PropertyDef, RelationType
from app.modules.rdf import export

#: 정의 칸이 아니라 그래프가 스스로 쓰는 이름(선의 기간 · 계보 고정).
_TERMS = frozenset({"validFrom", "validTo", "pinnedRevision", "pinnedAt"})
#: 이름 · 설명 · 다른 이름 — 값이 늘 `"…"@ko` 다.
_TEXT_PREDICATES = frozenset({str(RDFS.label), str(RDFS.comment), str(SKOS.altLabel)})
_TEXT_KINDS = frozenset({"text", "text_long"})
#: 꼬리표 없는 글자로 든 칸 — 고를 값 · 파일 · 식별자(`plain`).
_PLAIN_KINDS = frozenset({"enum", "file", "plain"})
#: 견주지 않는 술어 몇 개만 짐작에 싣는다.
SHOWN = 5


@dataclass
class Vocabulary:
    """이 설치의 정의 이름 — 질의의 이름을 견줄 것."""

    types: dict[str, str] = field(default_factory=dict)
    """타입 slug → 쓰임(`usage`, 기록이면 `log`)."""
    interfaces: dict[str, set[str]] = field(default_factory=dict)
    """인터페이스 slug → 구현 타입들."""
    fields: dict[str, dict[str, str]] = field(default_factory=dict)
    """타입 · 인터페이스 slug → 칸 키 → 종류."""
    relations: dict[str, list[str]] = field(default_factory=dict)
    """관계 종류 slug → 출발 타입(비면 아무 타입)."""
    relation_fields: dict[str, set[str]] = field(default_factory=dict)


def vocabulary(db: Session) -> Vocabulary:
    out = Vocabulary()
    owner_of: dict[Any, tuple[str, str]] = {}
    for slug, usage, type_id in db.execute(
        select(ObjectType.slug, ObjectType.usage, ObjectType.id)
    ):
        out.types[slug] = usage or ""
        owner_of[type_id] = ("type", slug)
    catalog = interfaces.load(db)
    for slug, iface_id in db.execute(select(ObjectInterface.slug, ObjectInterface.id)):
        out.interfaces[slug] = set(interfaces.implementers(catalog, slug))
        owner_of[iface_id] = ("interface", slug)
    for slug, sources, relation_id in db.execute(
        select(RelationType.slug, RelationType.src_type_slugs, RelationType.id)
    ):
        out.relations[slug] = list(sources or [])
        owner_of[relation_id] = ("relation", slug)
    for owner_kind, owner_id, key, data_type in db.execute(
        select(
            PropertyDef.owner_kind,
            PropertyDef.owner_id,
            PropertyDef.key,
            PropertyDef.data_type,
        )
    ):
        owner = owner_of.get(owner_id)
        if owner is None:
            continue
        if owner_kind == "relation":
            out.relation_fields.setdefault(owner[1], set()).add(key)
        else:
            out.fields.setdefault(owner[1], {})[key] = data_type
    return out


@dataclass
class Uses:
    """질의 나무에서 자리별로 모은 IRI."""

    classes: set[str] = field(default_factory=set)
    predicates: set[str] = field(default_factory=set)
    subjects: set[str] = field(default_factory=set)
    compared: list[tuple[str, Literal]] = field(default_factory=list)
    """(술어, 목적어 글자) — 삼중 패턴이 값을 글자 그대로 견주는 자리."""


def uses(algebra: Any) -> Uses:
    found = Uses()
    _walk(algebra, found)
    return found


def _walk(node: Any, found: Uses) -> None:
    if isinstance(node, dict):  # CompValue 도 dict 다
        if getattr(node, "name", "") == "BGP":
            for triple in node.get("triples") or []:
                if len(triple) == 3:
                    _triple(triple, found)
        for value in node.values():
            _walk(value, found)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _walk(value, found)


def _triple(triple: tuple[Any, Any, Any], found: Uses) -> None:
    subject, predicate, obj = triple
    if isinstance(subject, URIRef):
        found.subjects.add(str(subject))
    steps = _path_iris(predicate)
    found.predicates.update(steps)
    # `a sp:x` · `a/rdfs:subClassOf* sp:x` · `?c rdfs:subClassOf sp:x` — 목적어가 타입이다.
    if isinstance(obj, URIRef) and ({str(RDF.type), str(RDFS.subClassOf)} & set(steps)):
        found.classes.add(str(obj))
    if isinstance(predicate, URIRef) and isinstance(obj, Literal):
        found.compared.append((str(predicate), obj))


def _path_iris(predicate: Any) -> list[str]:
    """술어 자리의 IRI — 속성 경로면 그 안의 마디 전부."""
    if isinstance(predicate, URIRef):
        return [str(predicate)]
    if isinstance(predicate, InvPath):
        return _path_iris(predicate.arg)
    if isinstance(predicate, MulPath):
        return _path_iris(predicate.path)
    if isinstance(predicate, (SequencePath, AlternativePath)):
        return [one for arg in predicate.args for one in _path_iris(arg)]
    if isinstance(predicate, NegatedPath):
        # `!(sp:a)` 는 그 술어를 **빼는** 것이라 없는 이름이어도 0건이 아니다.
        return []
    if isinstance(predicate, Path):
        return [one for value in vars(predicate).values() for one in _path_iris(value)]
    return []


@dataclass
class Problem:
    name: str
    """사람이 읽는 꼴 — `sp:<이름>`."""
    near: list[str] = field(default_factory=list)
    instead: str = ""


@dataclass
class Findings:
    unknown: list[Problem] = field(default_factory=list)
    """정의에 없는 이름."""
    infer_only: list[Problem] = field(default_factory=list)
    """추론에서만 생기는 술어를 추론 없이 부름."""
    notes: list[str] = field(default_factory=list)
    """막지는 않지만 0건 · 빠짐이 될 자리 — 꼬리표가 맞지 않는 글자."""


def inspect(found: Uses, vocab: Vocabulary, names: export.Names, *, infer: bool) -> Findings:
    """질의의 이름을 정의와 견준다 — 모르는 이름 · 추론에서만 있는 술어 · 꼬리표."""
    out = Findings()
    ns = str(names.ns)
    every_class = sorted(f"sp:{one}" for one in [*vocab.types, *vocab.interfaces])
    for iri in sorted(found.classes):
        if not iri.startswith(ns):
            continue
        local = iri[len(ns) :]
        if local not in vocab.types and local not in vocab.interfaces:
            out.unknown.append(
                Problem(f"sp:{local}", near_options(f"sp:{local}", every_class))
            )

    for iri in sorted(found.predicates):
        if iri == str(PROV.wasDerivedFrom) and not infer:
            out.infer_only.append(
                Problem(
                    "prov:wasDerivedFrom",
                    instead="계보 관계 종류의 술어 sp:rel.<계보 관계> 를 직접 쓴다",
                )
            )
            continue
        if not iri.startswith(ns):
            continue
        problem = _predicate(iri[len(ns) :], vocab, infer=infer)
        if problem is None:
            continue
        (out.infer_only if problem.instead else out.unknown).append(problem)

    for iri in sorted(found.subjects):
        slug = _individual_type(iri, names)
        if slug is not None and slug not in vocab.types:
            out.unknown.append(
                Problem(
                    f"<{names.base}o/{slug}/…>",
                    near=[f"<…/o/{one}/…>" for one in near_options(slug, sorted(vocab.types))],
                )
            )

    out.notes = _tag_notes(found, vocab, ns)
    return out


def _predicate(local: str, vocab: Vocabulary, *, infer: bool) -> Problem | None:
    if local in _TERMS:
        return None
    parts = local.split(".")
    if (
        parts[0] == "rel"
        and len(parts) >= 2
        and not _is_field(vocab, "rel", ".".join(parts[1:]))
    ):
        tail = ".".join(parts[1:])
        if len(parts) == 3 and parts[2] == "inverse" and parts[1] in vocab.relations:
            return None if infer else _inverse(local, f"^sp:rel.{parts[1]}")
        slug, _, key = tail.partition("-")
        if slug not in vocab.relations:
            options = sorted(f"sp:rel.{one}" for one in vocab.relations)
            return Problem(f"sp:{local}", near_options(f"sp:rel.{slug}", options))
        if key and key not in vocab.relation_fields.get(slug, set()):
            options = sorted(
                f"sp:rel.{slug}-{one}" for one in vocab.relation_fields.get(slug, ())
            )
            return Problem(f"sp:{local}", near_options(f"sp:{local}", options))
        return None
    if len(parts) == 3 and parts[2] == "inverse" and _is_field(vocab, parts[0], parts[1]):
        return None if infer else _inverse(local, f"^sp:{parts[0]}.{parts[1]}")
    if len(parts) != 2:
        # `sp:model`(타입 이름)을 술어로 · 점이 많은 이름 — 칸 · 관계 이름에서 가까운 것을.
        options = [f"sp:{t}.{k}" for t, keys in vocab.fields.items() for k in keys]
        options += [f"sp:rel.{one}" for one in vocab.relations]
        return Problem(f"sp:{local}", near_options(f"sp:{local}", sorted(options)))
    owner, key = parts
    if owner in vocab.interfaces and key in vocab.fields.get(owner, {}) and not infer:
        # 공통 속성의 값은 구현 타입의 칸(`sp:<타입>.<키>`)으로 들어 있다 — 인터페이스의 이름은
        # 추론(하위 속성)에서만 값이 생긴다.
        shown = " · ".join(f"sp:{one}.{key}" for one in sorted(vocab.interfaces[owner])[:3])
        return Problem(
            f"sp:{local}",
            instead=f"구현 타입의 칸({shown or 'sp:<타입>.' + key})으로 묻거나 infer=true",
        )
    if _is_field(vocab, owner, key):
        return None
    if owner in vocab.types or owner in vocab.interfaces:
        options = sorted(f"sp:{owner}.{one}" for one in vocab.fields.get(owner, {}))
    else:
        options = sorted(f"sp:{t}.{k}" for t, keys in vocab.fields.items() for k in keys)
    return Problem(f"sp:{local}", near_options(f"sp:{local}", options))


def _is_field(vocab: Vocabulary, owner: str, key: str) -> bool:
    return key in vocab.fields.get(owner, {})


def _inverse(local: str, flipped: str) -> Problem:
    return Problem(
        f"sp:{local}",
        instead=f"방향을 뒤집어 {flipped} 로 쓴다(역방향 이름은 infer=true 에서만 생긴다)",
    )


def _individual_type(iri: str, names: export.Names) -> str | None:
    prefix = f"{names.base}o/"
    if not iri.startswith(prefix):
        return None
    slug, _, rest = iri[len(prefix) :].partition("/")
    return slug if rest else None


def _tag_notes(found: Uses, vocab: Vocabulary, ns: str) -> list[str]:
    """글 칸에 꼬리표 없는 글자 · 고를 값에 `@ko` — 그 삼중 패턴은 맞는 것이 없다."""
    untagged: list[str] = []
    tagged: list[str] = []
    for predicate, value in found.compared:
        kind = ""
        if predicate in _TEXT_PREDICATES:
            kind = "text"
        elif predicate == str(DCTERMS.identifier):
            kind = "plain"
        elif predicate.startswith(ns):
            owner, _, key = predicate[len(ns) :].partition(".")
            kind = vocab.fields.get(owner, {}).get(key, "")
        shown = f'{_short(predicate, ns)} "{value}"'
        if kind in _TEXT_KINDS and value.language is None and value.datatype is None:
            untagged.append(shown)
        elif kind in _PLAIN_KINDS and value.language is not None:
            tagged.append(f"{shown}@{value.language}")
    notes = []
    if untagged:
        notes.append(
            f"글 칸을 꼬리표 없는 글자로 견줬습니다({', '.join(untagged[:SHOWN])}) — 이름 · "
            '설명 · 글 칸 값은 "…"@ko 라 그 패턴은 맞는 것이 없습니다. "…"@ko 로 적거나 '
            'FILTER(STR(?v) = "…") 로 견주세요.'
        )
    if tagged:
        notes.append(
            f"고를 값 · 식별자를 @ko 글자로 견줬습니다({', '.join(tagged[:SHOWN])}) — 그 값은 "
            '꼬리표 없는 글자("A")라 맞는 것이 없습니다. 꼬리표를 떼세요.'
        )
    return notes


def _short(iri: str, ns: str) -> str:
    if iri.startswith(ns):
        return f"sp:{iri[len(ns) :]}"
    for prefix, space in (
        ("rdfs:", str(RDFS)),
        ("skos:", str(SKOS)),
        ("dcterms:", str(DCTERMS)),
    ):
        if iri.startswith(space):
            return prefix + iri[len(space) :]
    return f"<{iri}>"


def scope_misses(
    found: Uses, vocab: Vocabulary, names: export.Names, chosen: set[str]
) -> list[str]:
    """범위(`types`, 인터페이스는 구현 타입까지 펼친 것) 밖이라 0건이 될 타입 — 더할 slug.

    `a sp:<타입>` · 그 타입의 칸 · 그 개체를 주어로 · 출발 타입이 범위에 하나도 없는 관계."""
    ns = str(names.ns)
    wanted: list[str] = []

    def outside(slug: str) -> bool:
        if slug in vocab.interfaces:
            return not (vocab.interfaces[slug] & chosen) and slug not in chosen
        return slug in vocab.types and slug not in chosen

    for iri in found.classes:
        if iri.startswith(ns) and outside(iri[len(ns) :]):
            wanted.append(iri[len(ns) :])
    for iri in found.predicates:
        if not iri.startswith(ns):
            continue
        parts = iri[len(ns) :].split(".")
        if parts[0] == "rel" and len(parts) >= 2:
            slug = parts[1].partition("-")[0]
            sources = vocab.relations.get(slug) or []
            if sources and all(outside(one) for one in sources):
                wanted.extend(sources)
        elif len(parts) >= 2 and _is_field(vocab, parts[0], parts[1]) and outside(parts[0]):
            wanted.append(parts[0])
    for iri in found.subjects:
        owner = _individual_type(iri, names)
        if owner is not None and outside(owner):
            wanted.append(owner)
    return sorted(set(wanted))


def asks_records(found: Uses, names: export.Names, logs: list[str]) -> list[str]:
    """빠진 기록 타입 가운데 질의가 **부르는** 것 — 타입 자리 · 그 칸의 술어 자리 · 그 개체의
    주어 자리. FILTER · VALUES 안이나 정의를 묻는 주어 자리(`sp:case rdfs:label ?l`)는
    아니다."""
    ns = str(names.ns)
    hit: list[str] = []
    for slug in logs:
        field_prefix = f"{ns}{slug}."
        if (
            f"{ns}{slug}" in found.classes
            or any(one.startswith(field_prefix) for one in found.predicates)
            or any(_individual_type(one, names) == slug for one in found.subjects)
        ):
            hit.append(slug)
    return hit
