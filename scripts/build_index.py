#!/usr/bin/env python3
"""build_index.py — compile the repo's definitions into one connected index.

Metrics, entities, modules, spines, funnel specs, funnels, views, guardrails, coverage
entries, glossary terms and claims each live in their own file and name each other by id.
This reads them all and writes one JSON file of **concepts** (the things, with stable
ids) and **relations** (who names whom, and where). `docs/connected-index.md` has the
design; `scripts/check_index.py` is the first reader.

    python3 scripts/build_index.py                  # writes outputs/connected-index.json
    python3 scripts/build_index.py --out index.json

Exit codes: 0 written, 2 a definition could not be read as its type, so nothing was
written. A name that points at nothing is not an error here: the relation is written as
stated, and `check_index.py` is what fails on it.

The output is a build artifact, never committed: the same files give the same bytes. It
carries the ids and states of claims, so nothing under `plugins/` may read it.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple

import validate_claims as vc  # also puts the plugin's packages on sys.path
from _shared import coverage, guardrails

FORMAT = 1
DEFAULT_OUT = "outputs/connected-index.json"
PLUGIN = "plugins/kattfot"
CONFIG = f"{PLUGIN}/config"
QUERY_METRIC = f"{PLUGIN}/skills/query-metric"

#: Concept types, in the words of `docs/glossary.md`.
CONCEPTS = ("business_rule", "claim", "column", "coverage_entry", "entity", "funnel",
            "funnel_spec", "glossary_term", "guardrail", "metric", "module", "spine", "view")

#: Relation types: what each may run from, and to.
RELATIONS = {
    "about": ("claim", "column entity metric view"),
    "anchored_to": ("entity guardrail", "entity"),
    "applies_to": ("guardrail", "column view"),
    "backs": ("entity", "metric"),
    "came_from": ("coverage_entry glossary_term guardrail", "claim"),
    "column_of": ("column", "view"),
    "defines": ("entity module", "business_rule"),
    "end_to_end": ("funnel", "metric"),
    "follows_rule": ("metric", "business_rule"),
    "hands_off_to": ("spine", "spine"),
    "has_stage": ("funnel", "metric"),
    "in_module": ("claim entity metric spine", "module"),
    "measures": ("metric", "entity"),
    "points_to": ("coverage_entry", "metric"),
    "primary_entity": ("funnel_spec spine", "entity"),
    "reads": ("coverage_entry entity funnel_spec metric", "view"),
    "reads_column": ("coverage_entry entity funnel_spec metric", "column"),
    "relates_to": ("entity", "entity"),
    "shipped_as": ("claim", "coverage_entry glossary_term guardrail"),
    "specified_by": ("spine", "funnel_spec"),
    "touches": ("funnel_spec metric", "entity"),
}

#: The claims layer's names for the entry kinds that have a longer one here.
ENTRY_TYPES = {"guardrail": "guardrail", "coverage": "coverage_entry", "glossary": "glossary_term"}


class DefinitionError(Exception):
    """A definition does not have its type's shape, so there is no index to write."""


@dataclass(frozen=True)
class Concept:
    id: str  # "<type>:<name>"
    defined_in: tuple[str, ...]  # repo-relative paths
    status: str | None = None
    detail: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.type not in CONCEPTS:
            raise ValueError(f"{self.id}: unknown concept type")

    @property
    def type(self) -> str:
        return self.id.partition(":")[0]

    def as_json(self) -> dict:
        kind, _, name = self.id.partition(":")
        return {**asdict(self), "type": kind, "name": name}


@dataclass(frozen=True)
class Relation:
    source: str  # a concept id
    type: str
    target: str  # a concept id, whether or not that concept exists
    stated_in: str
    field: str
    detail: dict = field(default_factory=dict)

    def __post_init__(self):
        ends = [end.partition(":")[0] for end in (self.source, self.target)]
        if any(end not in allowed.split() for end, allowed in zip(ends, RELATIONS[self.type])):
            raise ValueError(f"{self.type} does not run from {ends[0]} to {ends[1]}")

    def as_json(self) -> dict:
        data = asdict(self)
        return {"from": data.pop("source"), "to": data.pop("target"), **data}


# --- typed reads --------------------------------------------------------------


class Fields:
    """One definition's mapping. A field of the wrong shape names the file and the field."""

    def __init__(self, data, path: str, where: str = ""):
        self.data, self.path, self.where = data, path, where
        if not isinstance(data, dict):
            what = f"`{where.rstrip('.')}`" if where else "the definition"
            raise DefinitionError(f"{path}: {what} must be a mapping, not {data!r}")

    def fail(self, key: str, want: str) -> DefinitionError:
        return DefinitionError(f"{self.path}: `{self.where}{key}` must be {want}, "
                               f"not {self.data.get(key)!r}")

    def text(self, key: str) -> str:
        value = self.data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise self.fail(key, "text")
        return value

    def maybe_text(self, key: str) -> str | None:
        return None if self.data.get(key) is None else self.text(key)

    def flag(self, key: str, default: bool) -> bool:
        value = self.data.get(key, default)
        if not isinstance(value, bool):
            raise self.fail(key, "true or false")
        return value

    def one_of(self, key: str, allowed, default: str | None = None) -> str:
        value = self.data.get(key, default)
        if not isinstance(value, str) or value not in allowed:
            raise self.fail(key, f"one of {', '.join(sorted(allowed))}")
        return value

    def names(self, key: str) -> tuple[str, ...]:
        value = self.data.get(key) or []
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise self.fail(key, "a list of names")
        return tuple(value)

    def rows(self, key: str) -> list[Fields]:
        value = self.data.get(key) or []
        if not isinstance(value, list):
            raise self.fail(key, "a list")
        return [Fields(row, self.path, f"{self.where}{key}[{i}].") for i, row in enumerate(value)]

    def sub(self, key: str) -> Fields:
        return Fields(self.data.get(key) or {}, self.path, f"{self.where}{key}.")


class Link(NamedTuple):
    """An edge between two entities, as an entity file or a funnel spec states it."""
    source: str
    target: str
    detail: dict
    backs: tuple[str, ...] = ()


# --- the definition types -----------------------------------------------------


@dataclass(frozen=True)
class View:
    name: str
    path: str
    live: bool  # False: only a declared spine's contract names it
    columns: frozenset = frozenset()

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"view:{self.name}", (self.path,), "live" if self.live else "declared")
        for column in self.columns:
            yield Concept(f"column:{self.name}.{column}", (self.path,))

    def relations(self, views: Views) -> Iterator[Relation]:
        for column in self.columns:
            yield Relation(f"column:{self.name}.{column}", "column_of", f"view:{self.name}",
                           self.path, "column")


class Views(dict):
    """Every view by name, and the one way a column name becomes relations."""

    def columns(self, source: str, among, column: str, path: str, where: str) -> Iterator[Relation]:
        """`source` reads `column` from the live views in `among` that have it. When none
        does, the relation names the first, and dangles. When none of them is live there
        is no column list to hold the name against: the view itself is what gets reported."""
        live = [name for name in among if name in self and self[name].live]
        for view in [n for n in live if column in self[n].columns] or live[:1]:
            yield Relation(source, "reads_column", f"column:{view}.{column}", path, where)


@dataclass(frozen=True)
class Metric:
    name: str
    path: str
    status: str
    module: str
    entity: str
    source_view: str
    relationships: tuple[str, ...]
    business_rules: tuple[str, ...]
    columns: tuple[tuple[str, str], ...]  # (field, column)

    @classmethod
    def load(cls, f: Fields) -> Metric:
        columns = [(key, f.text(key)) for key in ("numerator_column", "denominator_column")]
        columns += [(key, c) for key in ("allowed_dimensions", "allowed_filters")
                    for c in f.names(key)]
        return cls(f.text("name"), f.path, f.text("status"), f.text("module"), f.text("entity"),
                   f.text("source_view"), f.names("relationships"), f.names("business_rules"),
                   tuple(columns))

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"metric:{self.name}", (self.path,), self.status)

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"metric:{self.name}"
        yield Relation(me, "in_module", f"module:{self.module}", self.path, "module")
        yield Relation(me, "measures", f"entity:{self.entity}", self.path, "entity")
        yield Relation(me, "reads", f"view:{self.source_view}", self.path, "source_view")
        for entity in self.relationships:
            yield Relation(me, "touches", f"entity:{entity}", self.path, "relationships")
        for rule in self.business_rules:
            yield Relation(me, "follows_rule", f"business_rule:{rule}", self.path, "business_rules")
        for key, column in self.columns:
            yield from views.columns(me, [self.source_view], column, self.path, key)


@dataclass(frozen=True)
class Entity:
    name: str
    path: str
    status: str
    metric_backed: bool
    module: str
    source_views: tuple[str, ...]
    columns: tuple[tuple[str, str], ...]  # (field, column)
    anchors: tuple[tuple[str, str], ...]  # (dimension, the other entity it is anchored to)
    links: tuple[Link, ...]
    business_rules: tuple[str, ...]

    @classmethod
    def load(cls, f: Fields) -> Entity:
        name, keys, dimensions = f.text("entity"), f.sub("keys"), f.rows("dimensions")
        columns = [("keys.primary", keys.text("primary"))]
        columns += [("keys.foreign", c) for c in keys.names("foreign")]
        columns += [("dimensions", d.text("governed_column")) for d in dimensions]
        return cls(
            name, f.path, f.one_of("status", ("live", "declared", "deprecated"), "live"),
            f.flag("metric_backed", True), f.text("module"), f.names("source_views"),
            tuple(columns),
            tuple((d.text("name"), a) for d in dimensions for a in d.names("anchor") if a != name),
            tuple(Link(name, r.text("to"), {"kind": r.text("kind"), "via": r.text("via")},
                       r.names("backs")) for r in f.rows("relationships")),
            tuple(r.text("id") for r in f.rows("business_rules")))

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"entity:{self.name}", (self.path,), self.status,
                      {"metric_backed": self.metric_backed})
        for rule in self.business_rules:
            yield Concept(f"business_rule:{rule}", (self.path,))

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"entity:{self.name}"
        yield Relation(me, "in_module", f"module:{self.module}", self.path, "module")
        for view in self.source_views:
            yield Relation(me, "reads", f"view:{view}", self.path, "source_views")
        for key, column in self.columns:
            yield from views.columns(me, self.source_views, column, self.path, key)
        for dimension, entity in self.anchors:
            yield Relation(me, "anchored_to", f"entity:{entity}", self.path, "dimensions.anchor",
                           {"dimension": dimension})
        for link in self.links:
            yield Relation(me, "relates_to", f"entity:{link.target}", self.path, "relationships",
                           link.detail)
            for metric in link.backs:
                yield Relation(me, "backs", f"metric:{metric}", self.path, "relationships.backs",
                               {"with": link.target})
        for rule in self.business_rules:
            yield Relation(me, "defines", f"business_rule:{rule}", self.path, "business_rules")


@dataclass(frozen=True)
class Module:
    name: str
    path: str
    label: str
    lineage: str  # the path of its LINEAGE.md, if it has one
    business_rules: tuple[str, ...]  # the rules that file defines, one heading each

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"module:{self.name}", (self.path,), None, {"label": self.label})
        for rule in self.business_rules:
            yield Concept(f"business_rule:{rule}", (self.lineage,))

    def relations(self, views: Views) -> Iterator[Relation]:
        for rule in self.business_rules:
            yield Relation(f"module:{self.name}", "defines", f"business_rule:{rule}",
                           self.lineage, "heading")


@dataclass(frozen=True)
class Spine:
    name: str  # "module/spine"
    path: str
    status: str
    spec: str  # a file name in config/
    primary_entity: str
    handoff: tuple[str, str] | None  # (spine, join key)

    @classmethod
    def load(cls, module: str, name: str, f: Fields) -> Spine:
        handoff = f.sub("handoff")
        return cls(f"{module}/{name}", f.path, f.one_of("status", ("live", "declared")),
                   f.text("spec"), f.text("primary_entity"),
                   (handoff.text("to"), handoff.text("on")) if handoff.data else None)

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"spine:{self.name}", (self.path,), self.status)

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"spine:{self.name}"
        yield Relation(me, "in_module", f"module:{self.name.partition('/')[0]}", self.path, "spines")
        yield Relation(me, "specified_by", f"funnel_spec:{Path(self.spec).stem}", self.path, "spec")
        yield Relation(me, "primary_entity", f"entity:{self.primary_entity}", self.path,
                       "primary_entity")
        if self.handoff:
            to, key = self.handoff
            yield Relation(me, "hands_off_to", f"spine:{to}", self.path, "handoff.to", {"on": key})


@dataclass(frozen=True)
class FunnelSpec:
    name: str
    path: str
    status: str | None  # its spine's; None when no spine names this file
    source_view: str
    primary_entity: str
    entities: tuple[str, ...]
    links: tuple[Link, ...]
    columns: tuple[tuple[str, str], ...]  # (field, column)

    @classmethod
    def load(cls, f: Fields, status: str | None) -> FunnelSpec:
        columns = [("cohort_column", f.text("cohort_column"))]
        columns += [("stages", s.text("flag")) for s in f.rows("stages")]
        columns += [("transitions", t.text(end)) for t in f.rows("transitions")
                    for end in ("from", "to")]
        columns += [(key, c) for key in ("allowed_dimensions", "allowed_filters")
                    for c in f.names(key)]
        return cls(Path(f.path).stem, f.path, status, f.text("source_view"),
                   f.text("primary_entity"), f.names("entities"),
                   tuple(Link(r.text("from"), r.text("to"),
                              {"kind": r.text("kind"), "via": r.text("via")})
                         for r in f.rows("relationships")),
                   tuple(dict.fromkeys(columns)))

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"funnel_spec:{self.name}", (self.path,), self.status)

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"funnel_spec:{self.name}"
        yield Relation(me, "reads", f"view:{self.source_view}", self.path, "source_view")
        yield Relation(me, "primary_entity", f"entity:{self.primary_entity}", self.path,
                       "primary_entity")
        for entity in self.entities:
            yield Relation(me, "touches", f"entity:{entity}", self.path, "entities")
        for link in self.links:
            yield Relation(f"entity:{link.source}", "relates_to", f"entity:{link.target}",
                           self.path, "relationships", link.detail)
        for key, column in self.columns:
            yield from views.columns(me, [self.source_view], column, self.path, key)


@dataclass(frozen=True)
class Funnel:
    name: str
    path: str
    end_to_end: str
    stages: tuple[str, ...]

    @classmethod
    def load(cls, name: str, f: Fields) -> Funnel:
        return cls(name, f.path, f.text("end_to_end"), f.names("stages"))

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"funnel:{self.name}", (self.path,))

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"funnel:{self.name}"
        yield Relation(me, "end_to_end", f"metric:{self.end_to_end}", self.path, "end_to_end")
        for position, metric in enumerate(self.stages, 1):
            yield Relation(me, "has_stage", f"metric:{metric}", self.path, "stages",
                           {"position": position})


def _came_from(entry: str, claim: str | None, path: str) -> Iterator[Relation]:
    if claim:
        yield Relation(entry, "came_from", f"claim:{claim}", path, "claim")


@dataclass(frozen=True)
class Guardrail:
    id: str
    path: str
    kind: str  # feed_cutover | note
    entity: str
    claim: str | None
    date: str | None  # a cutover's, when the matcher can read it
    views: tuple[str, ...]
    columns: tuple[str, ...]
    reference_only: bool  # a note with neither `applies_to_*` key, which never auto-injects

    @classmethod
    def load(cls, kind: str, f: Fields) -> Guardrail:
        dated = guardrails.cutovers_in_window(
            {"feed_cutovers": [f.data]}, vc.dt.date.min, vc.dt.date.max)
        scoped = {"applies_to_views", "applies_to_columns"} & set(f.data)
        return cls(f.text("id"), f.path, kind, f.text("entity"), f.maybe_text("claim"),
                   str(f.data["date"]) if kind == "feed_cutover" and dated else None,
                   f.names("applies_to_views"), f.names("applies_to_columns"),
                   kind == "note" and not scoped)

    def concepts(self) -> Iterator[Concept]:
        detail = {"date": self.date} if self.kind == "feed_cutover" else {
            "reference_only": self.reference_only}
        yield Concept(f"guardrail:{self.id}", (self.path,), None, {"kind": self.kind, **detail})

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"guardrail:{self.id}"
        yield Relation(me, "anchored_to", f"entity:{self.entity}", self.path, "entity")
        for name in self.views:  # the plugin's matcher decides: a bare table name counts too
            note = {"notes": [{"applies_to_views": [name]}]}
            matched = [v for v in views if guardrails.applicable_notes(note, v, [])]
            for view in matched or [name]:
                yield Relation(me, "applies_to", f"view:{view}", self.path, "applies_to_views")
        for column in self.columns:
            having = [v for v in views if column in views[v].columns]
            for view in having or ["*"]:
                yield Relation(me, "applies_to", f"column:{view}.{column}", self.path,
                               "applies_to_columns")
        yield from _came_from(me, self.claim, self.path)


@dataclass(frozen=True)
class CoverageEntry:
    id: str
    path: str
    status: str
    claim: str | None
    metrics: tuple[str, ...]
    streams: tuple[str, ...]
    fields: tuple[str, ...]

    @classmethod
    def load(cls, f: Fields) -> CoverageEntry:
        return cls(f.text("id"), f.path, f.one_of("status", coverage.STATUSES),
                   f.maybe_text("claim"), f.names("metrics"), f.names("streams"), f.names("fields"))

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"coverage_entry:{self.id}", (self.path,), self.status,
                      {"streams": sorted(self.streams)})

    def relations(self, views: Views) -> Iterator[Relation]:
        """A stream outside the views' own datasets is an upstream feed with no definition
        here, so it stays a detail. The fields of an entry that is not queryable yet are
        what is missing, so only a queryable entry's are held against the views."""
        me, datasets = f"coverage_entry:{self.id}", {v.partition(".")[0] for v in views}
        curated = [s for s in self.streams if s.partition(".")[0] in datasets]
        for stream in curated:
            yield Relation(me, "reads", f"view:{stream}", self.path, "streams")
        for column in self.fields if self.status in coverage.QUERYABLE else ():
            yield from views.columns(me, curated, column, self.path, "fields")
        for metric in self.metrics:
            yield Relation(me, "points_to", f"metric:{metric}", self.path, "metrics")
        yield from _came_from(me, self.claim, self.path)


@dataclass(frozen=True)
class GlossaryTerm:
    id: str
    path: str
    claim: str | None

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"glossary_term:{self.id}", (self.path,))

    def relations(self, views: Views) -> Iterator[Relation]:
        yield from _came_from(f"glossary_term:{self.id}", self.claim, self.path)


@dataclass(frozen=True)
class Claim:
    """Its id, state and links only. What it says stays in `knowledge/`."""
    id: str
    path: str
    state: str
    area: str
    about: tuple[str, str]  # (kind, id)
    shipped: tuple[str, str] | None

    @classmethod
    def load(cls, claim: vc.Claim) -> Claim:
        f = Fields(claim.data, claim.path)
        about, shipped = f.sub("about"), f.sub("shipped")
        return cls(claim.id, claim.path, f.one_of("state", vc.TRANSITIONS), f.text("area"),
                   (about.one_of("kind", vc.ABOUT_KINDS), about.text("id")),
                   (shipped.one_of("kind", vc.ENTRY_KINDS), shipped.text("id"))
                   if shipped.data else None)

    def concepts(self) -> Iterator[Concept]:
        yield Concept(f"claim:{self.id}", (self.path,), self.state)

    def relations(self, views: Views) -> Iterator[Relation]:
        me = f"claim:{self.id}"
        yield Relation(me, "in_module", f"module:{self.area}", self.path, "area")
        yield Relation(me, "about", ":".join(self.about), self.path, "about")
        if self.shipped:
            kind, entry = self.shipped
            yield Relation(me, "shipped_as", f"{ENTRY_TYPES[kind]}:{entry}", self.path, "shipped")


# --- reading the repo ---------------------------------------------------------


def _config(root: Path, name: str) -> Fields:
    return Fields(vc._register(root / CONFIG / name), f"{CONFIG}/{name}")


def _documents(root: Path, folder: str, key: str) -> Iterator[Fields]:
    """The markdown files under `folder` whose frontmatter has `key`: the plugin's own test
    for a definition. One without it, such as a README, is documentation."""
    for path in vc._paths_under(root / folder):
        data = vc._frontmatter(path) if path.suffix == ".md" else {}
        if data.get(key):
            yield Fields(data, path.relative_to(root).as_posix())


def _modules_and_spines(root: Path) -> tuple[list[Module], list[Spine]]:
    modules, spines = [], []
    registry = _config(root, "modules.yaml").sub("modules")
    for name in registry.data:
        module = registry.sub(name)
        lineage = root / QUERY_METRIC / "metrics" / name / "LINEAGE.md"
        rules = (re.findall(r"^### `(\w+)`", lineage.read_text(encoding="utf-8"), re.MULTILINE)
                 if lineage.exists() else [])
        modules.append(Module(name, registry.path, module.text("label"),
                              lineage.relative_to(root).as_posix(), tuple(rules)))
        spines += [Spine.load(name, key, module.sub("spines").sub(key))
                   for key in module.sub("spines").data]
    return modules, spines


def _funnel_specs(root: Path, spines: list[Spine]) -> list[FunnelSpec]:
    """Every spec a spine names, and any other file with a spec's name."""
    status = {spine.spec: spine.status for spine in spines}
    names = {p.name for p in (root / CONFIG).glob("*-funnel-spec.yaml")}
    names |= {name for name in status if (root / CONFIG / name).is_file()}
    return [FunnelSpec.load(_config(root, name), status.get(name)) for name in sorted(names)]


def _views(root: Path, specs: list[FunnelSpec]) -> Views:
    """The views with shipped DDL, and those only a declared spine's spec names. A view's
    columns are the header of its committed fixture."""
    try:
        known = vc.known_things(root)
    except TypeError:  # from putting the names in a set
        raise DefinitionError("a metric's `name` or an entity's `entity` is not text") from None
    columns: dict = {}
    for name in known["column"]:
        view, _, column = name.rpartition(".")
        columns.setdefault(view, set()).add(column)
    views = Views({
        spec.source_view: View(spec.source_view, spec.path, live=False)
        for spec in specs if spec.status == "declared"})
    for name, ddl in vc.view_ddl(root).items():
        views[name] = View(name, ddl.relative_to(root).as_posix(), True,
                           frozenset(columns.get(name, ())))
    return views


def load_definitions(root: Path = vc.REPO_ROOT) -> tuple[list, Views]:
    """Every definition in the repo as its own type, and the views on their own as well."""
    claims, problems = vc.load_claims(root)
    entries, repeated = vc.shipped_entries(root)
    if problems + repeated:
        raise DefinitionError("; ".join(problems + repeated))
    modules, spines = _modules_and_spines(root)
    specs = _funnel_specs(root, spines)
    views = _views(root, specs)
    funnels, registers = _config(root, "funnels.yaml"), _config(root, "guardrails.yaml")
    return [
        *modules, *spines, *specs, *views.values(),
        *(Metric.load(f) for f in _documents(root, f"{QUERY_METRIC}/metrics", "name")),
        *(Entity.load(f) for f in _documents(root, f"{QUERY_METRIC}/entities", "entity")),
        *(Funnel.load(name, funnels.sub(name)) for name in funnels.data),
        *(Guardrail.load("feed_cutover", f) for f in registers.rows("feed_cutovers")),
        *(Guardrail.load("note", f) for f in registers.rows("notes")),
        *(CoverageEntry.load(f) for f in _config(root, "coverage.yaml").rows("coverage")),
        *(GlossaryTerm(term, f"{PLUGIN}/glossary/{term}.md", claim)
          for (kind, term), claim in entries.items() if kind == "glossary"),
        *(Claim.load(c) for c in claims),
    ], views


# --- compiling ----------------------------------------------------------------


def compile_index(root: Path = vc.REPO_ROOT) -> dict:
    """The index as JSON-ready data, sorted, with nothing in it but what the files say."""
    try:
        definitions, views = load_definitions(root)
    except vc.ClaimsError as exc:
        raise DefinitionError(str(exc)) from None
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DefinitionError(f"a definition cannot be read ({exc})") from None
    concepts: dict = {}
    for concept in (c for d in definitions for c in d.concepts()):
        known = concepts.get(concept.id)
        if known and concept.type != "business_rule":
            raise DefinitionError(f"{concept.id} is defined twice: {known.defined_in[0]} and "
                                  f"{concept.defined_in[0]}")
        # A rule may be stated in the lineage note and again on the entity it constrains.
        files = {*concept.defined_in, *(known.defined_in if known else ())}
        concepts[concept.id] = Concept(concept.id, tuple(sorted(files)), concept.status,
                                       concept.detail)
    relations = [r.as_json() for d in definitions for r in d.relations(views)]
    return {
        "format": FORMAT,
        "concepts": [concepts[key].as_json() for key in sorted(concepts)],
        "relations": sorted(relations, key=lambda r: json.dumps(
            [r["from"], r["type"], r["to"], r["stated_in"], r["field"], r["detail"]],
            sort_keys=True)),
    }


def to_bytes(index: dict) -> bytes:
    text = json.dumps(index, indent=1, sort_keys=True, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=vc.REPO_ROOT, help="repo root (default: this repo)")
    ap.add_argument("--out", type=Path, default=None, help=f"default: {DEFAULT_OUT} under the root")
    args = ap.parse_args(argv)
    try:
        index = compile_index(args.root)
    except DefinitionError as exc:
        print(f"ERROR: {exc}. No index was written.", file=sys.stderr)
        return 2
    out = args.out or args.root / DEFAULT_OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(to_bytes(index))
    print(f"Wrote {out}: {len(index['concepts'])} concepts, {len(index['relations'])} relations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
