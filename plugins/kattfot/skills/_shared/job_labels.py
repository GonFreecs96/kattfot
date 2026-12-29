"""job_labels.py — the three labels every warehouse job carries.

  source         `kattfot-<skill>`, read off the running script's path. A script
                 outside `skills/<skill>/scripts/`, or any run with
                 `KATTFOT_SCRIPT_NAME` set, is `kattfot-script-<name>` instead,
                 so developer runs can be told apart from use.
  invocation_id  one random id per skill run. It is exported as
                 `KATTFOT_INVOCATION_ID`, so a sub-process inherits it and all the
                 jobs of one run share it.
  metric_name    on jobs that run a governed metric, and on no others.

What a label may hold is decided here: no caller can pass a user, a filter, or a
free-form key. An inherited id that is not 32 hex characters is replaced rather
than forwarded, so the variable cannot carry a name into the job log either.

Labels are set by client code. Anyone who can run a query can set them to
anything, so they measure use; they are not an access control.

Pure stdlib, no dependency on the rest of the engine.
"""

from __future__ import annotations

import os
import re
import sys
import uuid
from pathlib import Path

INVOCATION_ENV = "KATTFOT_INVOCATION_ID"
SCRIPT_ENV = "KATTFOT_SCRIPT_NAME"
SCRIPT_PREFIX = "script-"

#: BigQuery's limit on a label value, which may hold only lowercase letters,
#: digits, underscores and hyphens (international letters are allowed too; this
#: is stricter). https://cloud.google.com/bigquery/docs/labels-intro#requirements
MAX_LABEL_CHARS = 63

_ID_RE = re.compile(r"[0-9a-f]{32}")


def sanitise(value) -> str:
    return re.sub(r"[^a-z0-9_-]", "_", str(value).lower())[:MAX_LABEL_CHARS]


def skill_name(script: str | None = None) -> str:
    """The skill (or `script-<name>`) behind `script`, default the running one."""
    override = os.environ.get(SCRIPT_ENV)
    if override:
        return SCRIPT_PREFIX + override
    path = script or sys.argv[0]
    if not path or path.startswith("-"):  # `python -c`, or an interactive session
        return SCRIPT_PREFIX + "inline"
    parts = Path(path).resolve().parts
    if len(parts) >= 4 and parts[-4] == "skills" and parts[-2] == "scripts":
        return parts[-3]
    return SCRIPT_PREFIX + Path(path).stem


def inherited_id() -> str | None:
    value = os.environ.get(INVOCATION_ENV, "")
    return value if _ID_RE.fullmatch(value) else None


def invocation_id() -> str:
    """This run's id: inherited if the caller set one, else created and exported."""
    current = inherited_id()
    if current is None:
        current = os.environ[INVOCATION_ENV] = uuid.uuid4().hex
    return current


def job_labels(metric_name: str | None = None) -> dict:
    labels = {
        "source": sanitise(f"kattfot-{skill_name()}"),
        "invocation_id": invocation_id(),
    }
    if metric_name:
        labels["metric_name"] = sanitise(metric_name)
    return labels
