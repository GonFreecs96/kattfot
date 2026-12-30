#!/usr/bin/env python3
"""check_index.py — the cross-reference check: the names definitions use resolve.

It reads the connected index (`scripts/build_index.py`) and nothing else, so what it can
say about the repo is what the index holds. `docs/connected-index.md` lists what that
leaves out.

    python3 scripts/check_index.py                               # build in memory, check
    python3 scripts/check_index.py outputs/connected-index.json  # check a built file

It fails on:

  - a **dangling relation**: a definition names something nothing in the repo defines, or
    a live one reads a view that is only declared;
  - an **orphan**: an entity no metric measures or touches, a guardrail that can match
    nothing, a funnel spec no spine names.

Two kinds of orphan say so in their own file, and are listed without failing: an entity
with `metric_backed: false`, and a guardrail note with neither `applies_to_*` key, which
`guardrails.yaml` calls reference-only.

A column of a view with no committed fixture is neither: nobody can say whether it exists,
so each such view is listed as not checked.

Exit codes: 0 clean, 1 at least one dangling relation or orphan, 2 there was no index to
check.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import build_index

#: Statuses of a concept that is in use now, so what it reads must be there now.
IN_USE = ("live", "partial")

#: What this file reads from each row, by type.
ROWS = {
    "concepts": {"id": str, "type": str, "status": (str, type(None)), "defined_in": list,
                 "detail": dict},
    "relations": {"from": str, "type": str, "to": str, "stated_in": str, "field": str},
}


def _unknown(concepts: dict, name: str) -> bool:
    """Is `name` a column of a view whose columns nobody can list?"""
    kind, _, column = name.partition(":")
    view = concepts.get(f"view:{column.rpartition('.')[0]}")
    return kind == "column" and view is not None and not view["detail"].get("columns_known")


def dangling(index: dict) -> list[str]:
    concepts, problems = {c["id"]: c for c in index["concepts"]}, []
    for r in index["relations"]:
        said = f"{r['stated_in']}: `{r['field']}` of {r['from']}"
        missing = [end for end in (r["from"], r["to"])
                   if end not in concepts and not _unknown(concepts, end)]
        if missing:
            problems.append(f"{said} names {missing[0]}, which nothing defines")
        elif (r["type"] == "reads" and concepts[r["to"]]["status"] == "declared"
              and concepts[r["from"]]["status"] in IN_USE):
            problems.append(f"{said} names {r['to']}, which is declared and not provisioned")
    return problems


def orphans(index: dict) -> tuple[list[str], list[str]]:
    """(orphans, orphans whose own file says they are one)."""
    concepts = {c["id"]: c for c in index["concepts"]}
    used = {r["to"] for r in index["relations"]
            if r["type"] in ("measures", "touches") and r["from"].startswith("metric:")}
    specified = {r["to"] for r in index["relations"] if r["type"] == "specified_by"}
    matching = {r["from"] for r in index["relations"]
                if r["type"] == "applies_to" and (_unknown(concepts, r["to"]) or (
                    r["to"] in concepts and concepts[r["to"]]["status"] != "declared"))}
    found, stated = [], []
    for c in index["concepts"]:
        where, detail = f"{c['defined_in'][0]}: {c['id']}", c["detail"]
        if c["type"] == "entity" and c["id"] not in used:
            if detail.get("metric_backed", True):
                found.append(f"{where} is used by no metric; use it, or say `metric_backed: false`")
            else:
                stated.append(f"{c['id']} (metric_backed: false)")
        elif c["type"] == "guardrail" and c["id"] not in matching and not detail.get("date"):
            if detail.get("reference_only"):
                stated.append(f"{c['id']} (reference-only)")
            else:
                found.append(f"{where} can match nothing")
        elif c["type"] == "funnel_spec" and c["id"] not in specified:
            found.append(f"{where} is named by no spine")
    return found, stated


def read_index(path: Path) -> dict:
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise build_index.DefinitionError(f"{path} cannot be read as an index ({exc})") from None
    if not isinstance(index, dict) or index.get("format") != build_index.FORMAT or not all(
        isinstance(index.get(key), list) for key in ("concepts", "relations")
    ):
        raise build_index.DefinitionError(f"{path} is not a format {build_index.FORMAT} index")
    for key, shape in ROWS.items():
        for i, row in enumerate(index[key]):
            if not isinstance(row, dict) or row.get("defined_in") == [] or not all(
                name in row and isinstance(row[name], want) for name, want in shape.items()
            ):
                raise build_index.DefinitionError(f"{path}: `{key}[{i}]` is not a row of an index")
    return index


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("index", type=Path, nargs="?", help="a built index (default: build one)")
    ap.add_argument("--root", type=Path, default=build_index.vc.REPO_ROOT,
                    help="repo root to build from (default: this repo)")
    args = ap.parse_args(argv)
    try:
        index = read_index(args.index) if args.index else build_index.compile_index(args.root)
    except build_index.DefinitionError as exc:
        print(f"ERROR: {exc}.", file=sys.stderr)
        return 2
    found, stated = orphans(index)
    problems = [f"DANGLING: {p}" for p in dangling(index)] + [f"ORPHAN: {p}" for p in found]
    for line in problems:
        print(line)
    for line in stated:
        print(f"unused, and says so: {line}")
    for c in index["concepts"]:
        if c["type"] == "view" and not c["detail"].get("columns_known"):
            print(f"not checked: names of columns of {c['id']}, which has no committed fixture")
    if problems:
        print(f"\nFAIL: {len(problems)} dangling relation(s) or orphan(s).", file=sys.stderr)
        return 1
    counts = Counter(c["type"] for c in index["concepts"])
    print(f"OK: {len(index['relations'])} relations between {len(index['concepts'])} concepts "
          f"({', '.join(f'{n} {t}' for t, n in sorted(counts.items()))}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
