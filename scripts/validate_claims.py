#!/usr/bin/env python3
"""validate_claims.py — the check on `knowledge/claims/`, one YAML file per fact.

A claim is one sentence about the warehouse or the domain, with the evidence for it.
It is a working note, not a definition: nothing the plugin serves reads it. It reaches
users only when one pull request adds a guardrail, coverage entry or glossary term and
marks the claim `shipped` with that entry's id. `knowledge/README.md` has the schema.

    python3 scripts/validate_claims.py                      # check every claim
    python3 scripts/validate_claims.py --today 2026-08-17   # pin the expiry clock

Exit codes: 0 valid, 1 at least one problem, 2 the check could not be done (no claims
found, an unreadable register). A claim past its `review_by` date is printed as EXPIRED
and does not change the exit code: a date passing must not break an unrelated change.

Offline, and it never runs a query. Its limits:

  - The content checks are lexical. They know the shapes of contact details and row
    keys, the R6 column names and some words about people. A person's bare name passes.
  - The query check catches common mistakes in files that are also reviewed. It is not a
    SQL parser and can be got around: `UNNEST([order_id]) AS o`, or a whole row through
    the table alias, passes. It looks for window and list-building functions only in the
    outer SELECT list, and does not judge how fine a grouping is.
  - A sentence is told by its punctuation. After "U.S." or "vs." a capital letter starts
    a new one, so "the U.S. Midwest" is refused and "the U.S. they" is not.
  - The plugin boundary is lexical too. It finds `knowledge` written as a path; a path built from
    pieces, or a bare `ls knowledge`, passes.
  - `history` is what the file says. A rewritten history is caught in review, not here.
  - Whether the evidence supports the statement is the reviewer's call.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from collections import Counter
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

import yaml

import scrub_check

REPO_ROOT = Path(__file__).resolve().parents[1]
_SKILLS = REPO_ROOT / "plugins" / "kattfot" / "skills"
sys.path.insert(0, str(_SKILLS / "query-metric" / "scripts"))
sys.path.insert(0, str(_SKILLS))
import kattfot_query  # noqa: E402
from _shared import pii, sqlguard  # noqa: E402

CLAIMS_DIR = "knowledge/claims"

#: Every state, and the states it may move to. `withdrawn` is final: a fact that turns
#: out to hold after all is a new claim. Re-checking a shipped claim is not a move; it
#: updates the evidence and `review_by`.
TRANSITIONS = {
    "recorded": {"checked", "withdrawn", "expired"},
    "checked": {"shipped", "withdrawn", "expired"},
    "shipped": {"withdrawn"},
    "expired": {"checked", "withdrawn"},
    "withdrawn": set(),
}
OPEN_STATES = ("recorded", "checked", "shipped")
ABOUT_KINDS = ("view", "column", "metric", "entity")
ENTRY_KINDS = ("guardrail", "coverage", "glossary")

#: Illustrative defaults. 180 days is the metric catalog's review window; 240
#: characters keeps a statement to one readable sentence.
MAX_REVIEW_DAYS = 180
MAX_SENTENCE = 240

REQUIRED = {"id", "area", "statement", "about", "recorded_by", "state", "history",
            "evidence", "review_by"}
#: Present exactly when the claim is in that state.
STATE_FIELDS = {"shipped": "shipped", "withdrawn": "withdrawn_because"}
#: What each kind of evidence points at, and what checking it adds.
EVIDENCE_SOURCE = {"query": "sql", "receipt": "artifact"}
CHECK_FIELDS = {"checked_on", "result", "result_sha"}

_ID = re.compile(r"[a-z][a-z0-9_]*")
_ROLE = re.compile(r"\b[a-z]+(?:-[a-z]+)*-(?:owner|pm|eng)\b")
_SHA = re.compile(r"[0-9a-f]{16}")

#: Columns that identify one row. A query may count them, not return them.
ROW_KEYS = {"checkout_session_id", "browse_session_id", "customer_token", "order_id",
            "payment_token", "shipment_id"}

#: Read over the whole file, comments included. `_ROLE` is checked separately because
#: `recorded_by` is the one place a role belongs.
CONTENT_RULES = (
    ("an email address", re.compile(r"[\w.%+-]+@[\w-]+\.[\w.-]+")),
    ("a handle, or a query parameter with no value", re.compile(r"(?<![\w.%+-])@\w+")),
    ("a phone number", re.compile(
        r"(?<![\w-])(?:\+\d[\d ().-]{7,}\d|\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4})(?![\w-])")),
    ("a row key value", re.compile(r"\b[a-z]{2,5}_\d{4,}\b")),
    ("a row-level timestamp", re.compile(r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")),
    ("commentary on a person", re.compile(
        r"\b(?:he|she|him|his|her|hers|said|says|told|thinks|believes|blames?|fault)\b",
        re.IGNORECASE)),
)

#: How a shipped file would reach into this layer: the folder as part of a path, or alone
#: in quotes. The bare word is ordinary prose, and `knowledge-base` is another name. The
#: connected index carries claims, so it and the scripts that make it count as this layer.
_REACHES_IN = re.compile(
    r"[/\\]knowledge(?![\w-]|\.\w)|(?<![\w-])knowledge[/\\]|([\"'`])knowledge\1"
    r"|\b(?:validate_claims|build_index|check_index|connected[-_]index)\b", re.IGNORECASE)

#: The parts of a query `_check_sql` tells apart.
_COUNT = re.compile(r"\b(?:count|countif|approx_count_distinct)\s*\(", re.IGNORECASE)
_AGGREGATE = re.compile(
    r"\b(?:count|countif|sum|avg|min|max|stddev\w*|variance|var_\w+|corr|logical_\w+|approx_\w+)"
    r"\s*\(", re.IGNORECASE)
_LISTS_ROWS = re.compile(
    r"\b(?:array\w*|string_agg|group_concat|any_value|struct|to_json\w*|json\w*|over)\b",
    re.IGNORECASE)
_SELECT = re.compile(r"\bselect\b(?:\s+(?:distinct|all)\b)?", re.IGNORECASE)
_SUBQUERY = re.compile(r"\(\s*(?=select\b)", re.IGNORECASE)
_FROM = re.compile(r"\bfrom\b", re.IGNORECASE)
_GROUP_BY = re.compile(r"\bgroup\s+by\b", re.IGNORECASE)
_AFTER_GROUP_BY = re.compile(r"\b(?:having|qualify|window|order|limit)\b", re.IGNORECASE)
_SET_OPERATOR = re.compile(r"\b(?:union|intersect|except)\b", re.IGNORECASE)
#: A CTE column list and a pivot both give a column a new name outside any SELECT list.
_RENAMES = re.compile(r"\b(?:un)?pivot\b|\w\s*\([\w\s,`]*\)\s*as\s*\(", re.IGNORECASE)


#: "e.g.", "U.S." and "vs." end a word, not a sentence, unless a capital follows. Nothing
#: ends in "e.g." or "i.e.", so a capital after those means nothing.
_ABBREVIATION = re.compile(
    r"\b(?:(?:e\.g|i\.e)\.(?=\s)|(?:(?:[A-Za-z]\.){2,}|vs\.)(?=\s+[^\sA-Z]))")


class ClaimsError(Exception):
    """The check could not be done as asked. Exits 2, never 0."""


class Claim(NamedTuple):
    path: str  # repo-relative, POSIX-style
    text: str
    data: dict

    @property
    def id(self) -> str:
        return Path(self.path).stem


# --- reading: the claims, and what they may point at --------------------------


class _StrictLoader(yaml.SafeLoader):
    """PyYAML keeps the last of two equal keys and says nothing; this refuses them."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            if key.value in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"repeats the key {key.value!r}", key.start_mark)
            seen.add(key.value)
        return super().construct_mapping(node, deep)


def _load_yaml(text: str):
    return yaml.load(text, Loader=_StrictLoader)  # a SafeLoader, so no object tags


def _paths_under(base: Path) -> list[Path]:
    """Everything under `base`. Unlike `rglob`, raises on a folder it cannot list."""
    def refuse(exc):
        raise exc

    return sorted(Path(folder, name) for folder, folders, files in os.walk(base, onerror=refuse)
                  for name in folders + files)


def load_claims(root: Path = REPO_ROOT) -> tuple[list[Claim], list[str]]:
    """Every claim that parses to a mapping, and a problem for every file that does not."""
    claims, problems = [], []
    base = root / CLAIMS_DIR
    try:
        paths = [p for p in _paths_under(base) if p.is_file() and p.name != ".DS_Store"]
    except OSError as exc:
        raise ClaimsError(f"{CLAIMS_DIR}/ cannot be listed ({exc})") from None
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if path.suffix != ".yaml" or path.parent.parent != base:
            problems.append(f"{rel}: only <area>/<id>.yaml files belong in {CLAIMS_DIR}/")
            continue
        try:
            text = path.read_text(encoding="utf-8")
            data = _load_yaml(text)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            why = getattr(exc, "problem", None) or type(exc).__name__
            problems.append(f"{rel}: cannot be read as YAML ({why})")
            continue
        if not isinstance(data, dict):
            problems.append(f"{rel}: must be a mapping")
            continue
        claims.append(Claim(rel, text, data))
    return claims, problems


def _register(path: Path) -> dict:
    """A config register, read strictly: the plugin's own loaders turn a broken file
    into an empty one, which here would read as "that entry does not exist"."""
    try:
        data = _load_yaml(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        data = None
    if not isinstance(data, dict):
        raise ClaimsError(f"{path.name} cannot be read as a register")
    return data


def _entries(path: Path, *sections: str) -> list[dict]:
    """The entries of a register's sections, each a mapping with an `id`."""
    register, rows = _register(path), []
    for section in sections:
        found = register.get(section) or []
        if not isinstance(found, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str) for row in found
        ):
            raise ClaimsError(f"`{section}` in {path.name} is not a list of entries with an `id`")
        rows += found
    return rows


def _frontmatter(path: Path) -> dict:
    """The file's frontmatter, or {} when it has none."""
    try:
        match = kattfot_query.FRONTMATTER_RE.match(path.read_text(encoding="utf-8"))
        data = _load_yaml(match.group(1)) if match else None
    except (OSError, ValueError, yaml.YAMLError):
        raise ClaimsError(f"{path.name} has unreadable frontmatter") from None
    if not isinstance(data or {}, dict):
        raise ClaimsError(f"{path.name} has frontmatter that is not a mapping")
    return data or {}


def view_ddl(root: Path = REPO_ROOT) -> dict[str, Path]:
    """Each view this repo ships DDL for -> the file that creates it."""
    folder, found = root / "plugins/kattfot/skills/query-metric/views", {}
    for ddl in sorted(folder.glob("*.sql")):
        for view in re.findall(r"CREATE OR REPLACE VIEW `[^`]*?(\w+\.\w+)`", ddl.read_text()):
            if view in found:
                raise ClaimsError(f"{view} is created twice, in {found[view].name} and {ddl.name}")
            found[view] = ddl
    return found


def known_things(root: Path = REPO_ROOT) -> dict[str, set]:
    """What a claim may be about, by kind. A view is one with shipped DDL; its columns
    are the header of the committed fixture of the same name."""
    query_metric = root / "plugins/kattfot/skills/query-metric"
    views, columns = set(view_ddl(root)), set()
    for view in views:
        fixture = root / "data/kattfot/sample" / f"{view.split('.')[-1]}.csv"
        if fixture.exists():
            with fixture.open(newline="") as f:
                columns |= {f"{view}.{c}" for c in next(csv.reader(f), [])}
    entities = {_frontmatter(p).get("entity") for p in (query_metric / "entities").glob("*.md")}
    for path in (query_metric / "metrics").rglob("*.md"):
        _frontmatter(path)  # the plugin's own scan skips a broken file, or crashes on it
    return {
        "view": views,
        "column": columns,
        "metric": set(kattfot_query.available_metric_names(query_metric / "metrics")),
        "entity": entities - {None},
    }


def shipped_entries(root: Path = REPO_ROOT) -> tuple[dict[tuple[str, str], object], list[str]]:
    """(kind, id) of every entry the plugin serves -> the claim id it records, or None;
    and a problem for each id used twice, whose first entry the mapping cannot show."""
    plugin = root / "plugins/kattfot"
    guardrails = _entries(plugin / "config/guardrails.yaml", "feed_cutovers", "notes")
    coverage = _entries(plugin / "config/coverage.yaml", "coverage")
    rows = [(("guardrail", row["id"]), row.get("claim")) for row in guardrails]
    rows += [(("coverage", row["id"]), row.get("claim")) for row in coverage]
    # What `load-context glossary` reads.
    rows += [(("glossary", path.stem), _frontmatter(path).get("claim"))
             for path in sorted((plugin / "glossary").glob("*.md"))]
    repeated = Counter(key for key, _ in rows)
    return dict(rows), [f"{kind} {entry_id}: {count} entries share this id"
                        for (kind, entry_id), count in repeated.items() if count > 1]


# --- checking -----------------------------------------------------------------


def _is_date(value) -> bool:
    return type(value) is dt.date  # a datetime is a date too, and is not one here


def _sentence_problem(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return "must be a sentence"
    text = value.strip()
    prose = _ABBREVIATION.sub("", text)
    if "\n" in text or not text.endswith(".") or re.search(r"[.!?]\s", prose):
        return "must be exactly one sentence, ending in a full stop"
    if len(text) > MAX_SENTENCE:
        return f"is {len(text)} characters; the limit is {MAX_SENTENCE}"
    return None


def _pointer_problem(value, kinds: tuple, known, what: str) -> str | None:
    """A `{kind, id}` pair that must name something in `known(kind)`."""
    if not isinstance(value, dict) or set(value) != {"kind", "id"} or not all(
        isinstance(v, str) for v in value.values()
    ):
        return "must be a mapping of `kind` and `id`"
    if value["kind"] not in kinds:
        return f"has kind {value['kind']!r}; use one of {', '.join(kinds)}"
    if value["id"] not in known(value["kind"]):
        return f"names {value['kind']} {value['id']!r}, which is not {what}"
    return None


def _check_history(data: dict) -> list[str]:
    rows = data["history"]
    if not isinstance(rows, list) or not rows or not all(
        isinstance(r, dict) and set(r) == {"state", "date"} and _is_date(r["date"])
        and isinstance(r["state"], str) and r["state"] in TRANSITIONS for r in rows
    ):
        return [f"`history` must list `state` ({', '.join(TRANSITIONS)}) and `date`"]
    problems = []
    states = [r["state"] for r in rows]
    if states[0] != "recorded":
        problems.append("`history` must start at recorded")
    for before, after in zip(rows, rows[1:]):
        if after["state"] not in TRANSITIONS[before["state"]]:
            problems.append(f"cannot move from {before['state']} to {after['state']}")
        if after["date"] < before["date"]:
            problems.append(f"`history` goes back in time at {after['state']}")
    if data["state"] != states[-1]:
        problems.append(f"`state` is {data['state']!r} but `history` ends at {states[-1]}")
    return problems


def _until(text: str, start: int, stop: re.Pattern | None = None) -> str:
    """`text` from `start` to the first `stop` in the same bracket, or that bracket's end."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth < 0:
                return text[start:i]
        elif depth == 0 and stop and stop.match(text, i):
            return text[start:i]
    return text[start:]


def _without(text: str, opening: re.Pattern) -> str:
    """`text` with each bracket that `opening` opens, and what it holds, taken out."""
    match = opening.search(text)
    while match:
        text = text[:match.start()] + " " + text[match.end() + len(_until(text, match.end())) + 1:]
        match = opening.search(text)
    return text


def _keys_in(text: str) -> set:
    """Row keys named in `text`, other than inside a count or as an output name."""
    text = re.sub(r"\bas\s+\w+", " ", _without(text, _COUNT), flags=re.IGNORECASE)
    return set(re.findall(r"\w+", text.lower())) & ROW_KEYS


def _returned_rows(sql: str) -> str | None:
    """Why the query's output is, or may be, rows rather than aggregates. Strict where it
    cannot tell: a key may only be counted, or carried out of a subquery under its own
    name, so that the outer SELECT still shows it."""
    text = sqlguard.strip_noise(sql)
    if _SET_OPERATOR.search(text):
        return "must be one SELECT, without UNION, INTERSECT or EXCEPT"
    if _RENAMES.search(text):
        return "renames columns outside a SELECT list (a CTE column list or a pivot)"
    outer = None
    for match in _SELECT.finditer(text):
        columns = _until(text, match.end(), _FROM)
        if text.count("(", 0, match.start()) == text.count(")", 0, match.start()):
            outer = match.end(), columns
            continue
        start = 0
        while start <= len(columns):
            item = _until(columns, start, re.compile(","))
            start += len(item) + 1
            if _keys_in(item) and not re.fullmatch(r"(?:\w+\.)?\w+", item.strip().replace("`", "")):
                return f"renames or changes {', '.join(sorted(_keys_in(item)))} in a subquery"
    if outer is None:
        return "returns rows (no outer SELECT); aggregate instead"
    start, columns = outer
    before = _until(text, start, _GROUP_BY)
    grouping = _until(text, start + len(before), _AFTER_GROUP_BY)
    keys = sorted(_keys_in(columns) | _keys_in(grouping))
    if keys:
        return f"returns rows ({', '.join(keys)}); aggregate instead"
    if sqlguard.uses_select_star(sql) or _LISTS_ROWS.search(columns) or not (
        grouping or _AGGREGATE.search(_without(columns, _SUBQUERY))
    ):
        return "returns rows, or a list made from them; aggregate instead"
    return None


def _check_sql(sql, views: set) -> list[str]:
    if not isinstance(sql, str):
        return ["`evidence.sql` must be a SELECT statement"]
    try:
        sqlguard.assert_single_select(sql)
    except sqlguard.SqlGuardError as exc:
        return [f"`evidence.sql`: {exc}"]
    problems = []
    unknown = sorted(sqlguard.referenced_tables(sql) - views)
    if unknown:
        problems.append(f"`evidence.sql` reads {', '.join(unknown)}, not a view in this repo")
    issue = _returned_rows(sql)
    return problems + ([f"`evidence.sql` {issue}"] if issue else [])


def _check_receipt(root: Path, evidence: dict) -> list[str]:
    name = evidence["artifact"]
    # Outside a git checkout this falls back to the files on disk, outputs/ left out.
    tracked = {p.relative_to(root).as_posix() for p in scrub_check.tracked_files(root)}
    if not isinstance(name, str) or name not in tracked or not (root / name).is_file():
        return [f"`evidence.artifact` {name!r} is not a file git tracks in this repo"]
    manifest = _frontmatter(root / name).get("manifest") if name.endswith(".md") else None
    if not isinstance(manifest, dict) or not manifest.get("result_sha"):
        return [f"`evidence.artifact` {name} carries no manifest with a result_sha"]
    if "result_sha" in evidence and evidence["result_sha"] != str(manifest["result_sha"]):
        return [f"`evidence.result_sha` does not match the manifest in {name}"]
    return []


def _check_evidence(root: Path, data: dict, views: set, was_checked: bool) -> list[str]:
    evidence = data["evidence"]
    kind = evidence.get("kind") if isinstance(evidence, dict) else None
    source = EVIDENCE_SOURCE.get(kind) if isinstance(kind, str) else None
    if not source:
        return ["`evidence` needs a `kind`: query (with `sql`) or receipt (with `artifact`)"]
    want = {"kind", source} | (CHECK_FIELDS if was_checked else set())
    problems = []
    if set(evidence) != want:
        problems.append(
            f"`evidence` must hold exactly {', '.join(sorted(want))}: the result is added "
            f"when, and only when, the claim moves to checked")
    if source in evidence:
        problems += (_check_sql(evidence["sql"], views) if kind == "query"
                     else _check_receipt(root, evidence))
    if "result" in evidence:
        issue = _sentence_problem(evidence["result"])
        problems += [f"`evidence.result` {issue}"] if issue else []
    if "checked_on" in evidence and not _is_date(evidence["checked_on"]):
        problems.append("`evidence.checked_on` must be a date")
    if "result_sha" in evidence and not (
        isinstance(evidence["result_sha"], str) and _SHA.fullmatch(evidence["result_sha"])
    ):
        problems.append("`evidence.result_sha` must be a quoted 16-character manifest hash")
    return problems


def _check_dates(data: dict) -> list[str]:
    """Dates against each other. Runs only once each one is known to be a date."""
    review_by, on = data["review_by"], {r["state"]: r["date"] for r in data["history"]}
    problems = []
    basis = data["evidence"].get("checked_on", on.get("recorded"))
    if basis < on.get("checked", basis):
        problems.append("`evidence.checked_on` is before the claim moved to checked")
    if not basis < review_by <= basis + dt.timedelta(days=MAX_REVIEW_DAYS):
        problems.append(f"`review_by` must be 1 to {MAX_REVIEW_DAYS} days after {basis}, the "
                        "day the claim was last checked, or recorded if it never was")
    if data["state"] == "shipped" and on["shipped"] > review_by:
        problems.append("shipped after its `review_by` date; check it again first")
    if data["state"] == "expired" and on["expired"] <= review_by:
        problems.append("moved to expired before its `review_by` date had passed")
    return problems


def _check_content(claim: Claim) -> list[str]:
    """No row-level data, contact details or commentary on people, comments included."""
    problems = []
    for what, rule in CONTENT_RULES:
        match = rule.search(claim.text)
        if match:
            line = claim.text.count("\n", 0, match.start()) + 1
            problems.append(f"line {line} looks like {what}")
    prose = re.sub(r"^recorded_by:.*$", "", claim.text, flags=re.MULTILINE)
    if _ROLE.search(prose):
        problems.append("names a role outside `recorded_by`; a claim is about data, not people")
    for word in sorted(set(re.findall(r"[A-Za-z_]\w*", claim.text))):
        if pii.is_pii_column(word):
            problems.append(f"uses {word!r}, a personal column under R6 ({pii.pii_reason(word)})")
    return problems


def check_claim(claim: Claim, root: Path, areas: set, things: dict, entries: dict) -> list[str]:
    """Problems within one claim, its pointers out included."""
    data, problems = claim.data, _check_content(claim)
    want = REQUIRED | {f for state, f in STATE_FIELDS.items() if data.get("state") == state}
    missing, extra = sorted(want - set(data)), sorted(map(str, set(data) - want))
    if missing:
        problems.append(f"missing {', '.join(missing)}")
    if extra:
        problems.append(f"unexpected {', '.join(extra)}")
    if missing:
        return problems

    if data["id"] != claim.id or not _ID.fullmatch(claim.id):
        problems.append("`id` must be snake_case and the same as the file's name")
    area = Path(claim.path).parent.name
    if data["area"] != area or area not in areas:
        problems.append(f"`area` must be the folder's name and a module ({', '.join(sorted(areas))})")
    if not isinstance(data["recorded_by"], str) or not _ROLE.fullmatch(data["recorded_by"]):
        problems.append("`recorded_by` must be a role placeholder such as analytics-owner")
    for field in ("statement", "withdrawn_because"):
        issue = _sentence_problem(data[field]) if field in data else None
        if issue:
            problems.append(f"`{field}` {issue}")
    issue = _pointer_problem(data["about"], ABOUT_KINDS, things.__getitem__, "in this repo")
    if issue:
        problems.append(f"`about` {issue}")
    if "shipped" in data:
        issue = _pointer_problem(
            data["shipped"], ENTRY_KINDS,
            lambda kind: {i for k, i in entries if k == kind}, "an entry the plugin serves")
        if issue:
            problems.append(f"`shipped` {issue}")
        else:
            back = entries[data["shipped"]["kind"], data["shipped"]["id"]]
            if back != claim.id:
                problems.append(f"{data['shipped']['kind']} {data['shipped']['id']} must record "
                                f"`claim: {claim.id}`; it has {back!r}")

    history = _check_history(data)
    was_checked = not history and any(r["state"] == "checked" for r in data["history"])
    evidence = [] if history else _check_evidence(root, data, things["view"], was_checked)
    problems += history + evidence
    if not _is_date(data["review_by"]):
        problems.append("`review_by` must be a date")
    elif not history and not evidence:
        problems += _check_dates(data)
    return problems


def check_entries(claims: list[Claim], entries: dict) -> list[str]:
    """The way back: an entry that records a claim id must be what that claim became."""
    by_id = {c.id: c for c in claims}
    problems = []
    for (kind, entry_id), claim_id in entries.items():
        if claim_id is None:
            continue  # written before this layer, or not from a claim
        claim = by_id.get(claim_id) if isinstance(claim_id, str) else None
        if claim is None:
            problems.append(f"{kind} {entry_id}: records claim {claim_id!r}, which does not exist")
        elif claim.data.get("shipped") != {"kind": kind, "id": entry_id}:
            problems.append(f"{kind} {entry_id}: records claim {claim_id}, which is "
                            f"{claim.data.get('state')} and does not name this entry as shipped")
    return problems


def check_plugin_boundary(root: Path = REPO_ROOT) -> list[str]:
    """Nothing under `plugins/`, nor the marketplace file, names or links to `knowledge/`."""
    problems = []
    plugins, knowledge = (root / "plugins").resolve(), (root / "knowledge").resolve()
    market_path = root / ".claude-plugin/marketplace.json"
    try:
        for path in [market_path, *_paths_under(root / "plugins")]:
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in path.parts:
                continue
            if path.is_symlink():
                with suppress(FileNotFoundError):  # a dangling link still names its target
                    path.stat()  # raises on a loop, which `resolve` does not from 3.13 on
                target = path.resolve()
                if target == knowledge or knowledge in target.parents or target in knowledge.parents:
                    problems.append(f"{rel}: links to knowledge/, which is never shipped")
            elif path.is_file() and _REACHES_IN.search(
                path.read_text(encoding="utf-8", errors="replace")
            ):
                problems.append(f"{rel}: refers to knowledge/ or the connected index, "
                                "which are never shipped")
    except OSError as exc:
        raise ClaimsError(f"plugins/ cannot be scanned in full ({exc})") from None
    try:
        market = json.loads(market_path.read_text(encoding="utf-8"))
        sources = [(plugin["name"], str(plugin["source"])) for plugin in market["plugins"]]
    except (OSError, ValueError, KeyError, TypeError):
        raise ClaimsError("marketplace.json cannot be read as a list of plugins") from None
    for name, source in sources:
        if plugins not in (root / source).resolve().parents:
            problems.append(f"marketplace.json: plugin {name} is packaged from outside plugins/")
    return problems


def expired_claims(claims: list[Claim], today: dt.date) -> list[Claim]:
    """Claims already marked expired, and open ones whose `review_by` has passed."""
    return [
        c for c in claims
        if _is_date(c.data.get("review_by")) and (
            c.data.get("state") == "expired"
            or (c.data.get("state") in OPEN_STATES and c.data["review_by"] < today))
    ]


def validate(root: Path = REPO_ROOT) -> tuple[list[Claim], list[str]]:
    """(claims, problems) for the whole layer. Raises when nothing could be checked."""
    claims, problems = load_claims(root)
    if not claims and not problems:
        raise ClaimsError(f"no claims found under {CLAIMS_DIR}/, so nothing was checked")
    areas = _register(root / "plugins/kattfot/config/modules.yaml").get("modules")
    if not isinstance(areas, dict):
        raise ClaimsError("`modules` in modules.yaml is not a mapping")
    try:
        things = known_things(root)
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        raise ClaimsError(f"the views, metrics and entities cannot be read ({exc})") from None
    entries, repeated = shipped_entries(root)
    problems += repeated
    for claim in claims:
        problems += [f"{claim.path}: {p}" for p in check_claim(claim, root, set(areas), things, entries)]
    for claim_id, count in Counter(c.id for c in claims).items():
        if count > 1:
            problems.append(f"{claim_id}: {count} claims share this id")
    return claims, problems + check_entries(claims, entries) + check_plugin_boundary(root)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help="repo root (default: this repo)")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=None,
                    help="YYYY-MM-DD to judge expiry at (default: the real date)")
    args = ap.parse_args(argv)
    try:
        claims, problems = validate(args.root)
    except ClaimsError as exc:
        print(f"ERROR: {exc}.", file=sys.stderr)
        return 2
    for claim in expired_claims(claims, args.today or dt.date.today()):
        print(f"EXPIRED: {claim.path}: review_by was {claim.data['review_by']} "
              f"(state: {claim.data['state']})")
    for problem in problems:
        print(problem)
    if problems:
        print(f"\nFAIL: {len(problems)} problem(s) in {CLAIMS_DIR}/ or its links.", file=sys.stderr)
        return 1
    states = Counter(c.data["state"] for c in claims)
    print(f"OK: {len(claims)} claims ({', '.join(f'{states[s]} {s}' for s in TRANSITIONS)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
