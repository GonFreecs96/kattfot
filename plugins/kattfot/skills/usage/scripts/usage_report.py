#!/usr/bin/env python3
"""usage_report.py — who uses this plugin, for what, and what it could not answer.

Reads audit logs (and, optionally, a warehouse job-log export) off disk. Runs no
query and needs no credentials. The definitions behind the counts:

  request   one audit line
  run       one skill under one invocation_id; a line without an id is its own run
  lane      governed, spine or exploratory; `promote` has none, because it answers
            no question, so it is left out of the lane shares and the rates

Lines written before the usage fields existed still count: skill, lane and
outcome are read from the fields they do have, and they are reported as lacking
an invocation_id.

Exit codes: 0 success; 1 a missing file, or a job log without the label columns.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _shared import audit_chain  # noqa: E402
from _shared.job_labels import SCRIPT_PREFIX  # noqa: E402

LANES = ("governed", "spine", "exploratory")
LABELS = ("source", "invocation_id", "metric_name")
SOURCE_PREFIX = "kattfot-"

NOTES = [
    "Audit lines and job labels are written by client code. They measure use and "
    "are not a control: a run can be unlogged, unlabelled or mislabelled.",
    "Refusals the agent makes before calling a helper leave no line, so refusals "
    "and the cannot-answer rate are lower bounds.",
    "Refusal and error lines carry no user, so distinct users counts people with "
    "at least one completed read.",
]
WATERMARK = (
    "FIXTURE DATA: {n} of {total} audit lines are reads of committed synthetic "
    "fixtures. Treat these counts as a demonstration, not as real use."
)


def upgrade(rec: dict) -> dict:
    """Fill in the usage fields on a line written before they existed. Until then
    only query-metric and explore wrote lines, and only for completed reads."""
    if "outcome" in rec:
        return rec
    return {
        **rec,
        "skill": (rec.get("agent") or {}).get("skill") or "unknown",
        "lane": "governed" if rec.get("metric") else "exploratory",
        "outcome": "answered" if rec.get("row_count") else "empty",
    }


def read_audit_log(path: Path) -> tuple[list, int]:
    records, unreadable = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            rec = None
        if isinstance(rec, dict):
            records.append(upgrade(rec))
        else:
            unreadable += 1
    return records, unreadable


def read_job_log(path: Path) -> list:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [c for c in LABELS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"ERROR: {path} has no column(s) {', '.join(missing)}.")
        return list(reader)


def ranked(items) -> dict:
    return dict(sorted(Counter(items).items(), key=lambda kv: (-kv[1], kv[0])))


def rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def is_script(skill) -> bool:
    return str(skill).startswith(SCRIPT_PREFIX)


def runs_of(records: list) -> dict:
    """{run key: lane}. A line with no id cannot be grouped, so it stands alone."""
    return {
        (r["skill"], r.get("invocation_id") or f"line-{i}"): r["lane"]
        for i, r in enumerate(records)
    }


def job_summary(jobs: list, include_scripts: bool) -> dict:
    def skill(job):
        source = job["source"]
        return source[len(SOURCE_PREFIX):] if source.startswith(SOURCE_PREFIX) else source

    kept = [j for j in jobs if include_scripts or not is_script(skill(j))]
    return {
        "jobs": len(kept),
        "developer_script_jobs": sum(is_script(skill(j)) for j in jobs),
        "by_source": ranked(j["source"] or "(no label)" for j in kept),
        "by_metric": ranked(j["metric_name"] for j in kept if j["metric_name"]),
        "missing_invocation_id": sum(not j["invocation_id"] for j in kept),
    }


def build_report(records: list, jobs: list | None = None, *, include_scripts=False) -> dict:
    kept = [r for r in records if include_scripts or not is_script(r["skill"])]
    questions = [r for r in kept if r["lane"]]
    runs = runs_of(kept)
    lanes = Counter(lane for lane in runs.values() if lane)
    outcomes = Counter(r["outcome"] for r in questions)
    explored, promoted = (
        {(r.get("manifest") or {}).get("query_sha") for r in kept if keep(r)} - {None}
        for keep in (
            lambda r: r["lane"] == "exploratory",
            lambda r: r["skill"] == "promote" and r["outcome"] == "answered",
        )
    )
    dates = sorted(str(r["generated_at"])[:10] for r in kept if r.get("generated_at"))
    fixture = sum(bool(r.get("fixture_backed")) for r in kept)
    return {
        "skill": "usage",
        "fixture_backed": fixture > 0,
        "watermark": WATERMARK.format(n=fixture, total=len(kept)) if fixture else None,
        "period": {"start": dates[0], "end": dates[-1]} if dates else None,
        "developer_scripts_included": include_scripts,
        "developer_script_runs": len(runs_of([r for r in records if is_script(r["skill"])])),
        "distinct_users": len({r.get("user_email") for r in kept} - {None}),
        "runs": len(runs),
        "runs_by_skill": ranked(skill for skill, _ in runs),
        "lanes": {
            lane: {"runs": lanes[lane], "share": rate(lanes[lane], sum(lanes.values()))}
            for lane in LANES
        },
        "requests": len(questions),
        "outcomes": {o: outcomes[o] for o in ("answered", "refused", "empty", "error")},
        "refusals_by_rule": ranked(
            r.get("refusal_rule") or "unknown" for r in questions if r["outcome"] == "refused"
        ),
        "cannot_answer_rate": rate(outcomes["refused"] + outcomes["empty"], len(questions)),
        "explore_to_promote": {
            "explorations": len(explored), "promoted": len(explored & promoted)
        },
        "runs_missing_invocation_id": sum(not r.get("invocation_id") for r in kept),
        "jobs": None if jobs is None else job_summary(jobs, include_scripts),
        "notes": NOTES,
    }


def _pct(value) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _table(title: str, header: tuple, rows) -> list:
    out = ["", f"## {title}", "", "| " + " | ".join(header) + " |",
           "|" + " --- |" * len(header)]
    return out + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]


def render_markdown(r: dict) -> str:
    out = ["# kattfot usage", ""]
    if r["watermark"]:
        out += [f"> ⚠️ **{r['watermark']}**", ""]
    if r["period"]:
        out += [f"**Period:** {r['period']['start']} to {r['period']['end']}"]
    scripts = "included" if r["developer_scripts_included"] else "excluded"
    promo = r["explore_to_promote"]
    out += _table("Summary", ("Measure", "Value"), [
        ("Distinct users", r["distinct_users"]),
        ("Runs", r["runs"]),
        (f"Developer-script runs ({scripts})", r["developer_script_runs"]),
        ("Requests", r["requests"]),
        ("Cannot-answer rate (refused or empty)", _pct(r["cannot_answer_rate"])),
        ("Errors", r["outcomes"]["error"]),
        ("Explorations promoted to a draft",
         f"{promo['promoted']} of {promo['explorations']}"),
        ("Runs without an invocation_id (old version)", r["runs_missing_invocation_id"]),
    ])
    out += _table("Runs by skill", ("Skill", "Runs"), r["runs_by_skill"].items())
    out += _table("Runs by lane", ("Lane", "Runs", "Share"), [
        (lane, v["runs"], _pct(v["share"])) for lane, v in r["lanes"].items()
    ])
    out += _table("Refusals by rule", ("Rule", "Requests"), r["refusals_by_rule"].items())
    if r["jobs"]:
        j = r["jobs"]
        out += _table("Warehouse jobs", ("Measure", "Value"), [
            ("Jobs", j["jobs"]),
            (f"Developer-script jobs ({scripts})", j["developer_script_jobs"]),
            ("Jobs without an invocation_id", j["missing_invocation_id"]),
        ])
        out += _table("Jobs by source", ("Source", "Jobs"), j["by_source"].items())
        out += _table("Jobs by metric", ("Metric", "Jobs"), j["by_metric"].items())
    out += _table("Inputs", ("Audit log", "Lines", "Unreadable", "Hash chain"), [
        (i["path"], i["lines"], i["unreadable"], i["chain"]) for i in r["inputs"]
    ])
    return "\n".join(out + ["", "## How to read this", ""] + [f"- {n}" for n in r["notes"]]) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("audit_logs", nargs="+", metavar="AUDIT_LOG", help="audit-log.jsonl file(s)")
    ap.add_argument("--job-log", default=None, metavar="CSV",
                    help=f"warehouse job-log export with columns {', '.join(LABELS)}")
    ap.add_argument("--include-scripts", action="store_true",
                    help="count developer-script runs with the rest (default: separately)")
    ap.add_argument("--format", default="json", choices=["json", "markdown"])
    args = ap.parse_args()

    records, inputs = [], []
    for path in map(Path, args.audit_logs):
        if not path.is_file():
            raise SystemExit(f"ERROR: no audit log at {path}.")
        found, unreadable = read_audit_log(path)
        records += found
        inputs.append({"path": str(path), "lines": len(found), "unreadable": unreadable,
                       "chain": audit_chain.verify_chain(path)["status"]})
    if args.job_log and not Path(args.job_log).is_file():
        raise SystemExit(f"ERROR: no job log at {args.job_log}.")
    jobs = read_job_log(Path(args.job_log)) if args.job_log else None

    report = {**build_report(records, jobs, include_scripts=args.include_scripts),
              "inputs": inputs}
    print(render_markdown(report) if args.format == "markdown" else json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
