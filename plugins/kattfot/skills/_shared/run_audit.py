"""run_audit.py — one audit line per skill run, whatever the outcome.

`@audited(__file__, lane)` wraps a skill's `main()`. The skill calls `write()`
itself when it has a result; the wrapper adds the line for a run that ended in a
refusal or an error, then lets the exit continue unchanged.

A refusal or error line records the rule and nothing about the request: a refused
request is exactly where a personal column or a stray value turns up, so it is
not copied into the log. It has no `user_email` either, because most refusals
fire before the warehouse adapter has asserted who is asking.
"""

from __future__ import annotations

import datetime as dt
import functools
import os
import re
import sys
from pathlib import Path

from . import job_labels, manifest

ANSWERED, REFUSED, EMPTY, ERROR = "answered", "refused", "empty", "error"

#: `ERROR (R2): …` and `ERROR (EXPLORE-STAR): …`, for the lanes whose message names
#: its rule. The spine lane passes the rule instead (`spine.refuse(…, rule=…)`). An
#: exit with neither is malformed input or a broken setup, and counts as an error.
_RULE_RE = re.compile(r"ERROR \(([A-Z][A-Z\d-]*)\):")

#: `_shared/identity.py` exits with this when the credentials are not a person's.
_IDENTITY_EXIT = 4

_run: dict = {"script": None, "lane": None, "enabled": True}


class Refusal(SystemExit):
    """An exit that keeps its message and rule, so the audit line can name the rule."""

    def __init__(self, code: int, message: str, rule: str | None = None):
        super().__init__(code)
        self.message = message
        self.rule = rule


def refusal_rule(exc: SystemExit) -> str | None:
    if exc.code == _IDENTITY_EXIT:
        return "IDENTITY"
    if getattr(exc, "rule", None):
        return exc.rule
    m = _RULE_RE.match(str(getattr(exc, "message", exc.code)))
    return m.group(1) if m else None


def suppress() -> None:
    """No line for this run. For `explore --dry-run`, which reads nothing."""
    _run["enabled"] = False


def write(result: dict, *, outcome: str, rule: str | None = None, build=None) -> None:
    """Append the line. Best-effort: a failure here never breaks a run."""
    if not _run["enabled"] or os.environ.get("KATTFOT_AUDIT_DISABLE") in ("1", "true", "True"):
        return
    scripts = Path(__file__).resolve().parents[1] / "query-metric" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import kattfot_query as aq

    user_email = None
    if (result.get("source_mode") or result.get("engine")) == "bigquery":
        # Only here is identity already asserted; a fixture read has none to record.
        try:
            from .identity import lookup_email

            user_email, _ = lookup_email()
        except (Exception, SystemExit):
            user_email = None
    skill = job_labels.skill_name(_run["script"])
    aq.append_audit((build or aq.build_audit_record)({
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        # The skill that really ran, even when a developer script drove it.
        "agent": {"skill": Path(_run["script"]).parts[-3],
                  "plugin_version": manifest.plugin_version()},
        **result,
        "skill": skill,
        "lane": _run["lane"],
        "invocation_id": job_labels.invocation_id(),
        "outcome": outcome,
        "refusal_rule": rule,
    }, user_email))
    _run["enabled"] = False  # one line per run, even if the exit after it fails


def audited(script: str, lane: str | None):
    """`lane` is governed, spine or exploratory; None for a skill that answers no
    question (promote), which the usage report leaves out of the lane shares."""

    def decorate(main):
        @functools.wraps(main)
        def run(*args, **kwargs):
            _run.update(script=script, lane=lane, enabled=True)
            inherited = job_labels.inherited_id()
            try:
                return main(*args, **kwargs)
            except SystemExit as exc:
                if exc.code not in (0, None):  # `--help` is not a run
                    rule = refusal_rule(exc)
                    write({}, outcome=REFUSED if rule else ERROR, rule=rule)
                raise
            except Exception:
                write({}, outcome=ERROR)
                raise
            finally:
                if inherited is None:  # a later run in this process gets its own id
                    os.environ.pop(job_labels.INVOCATION_ENV, None)

        return run

    return decorate
