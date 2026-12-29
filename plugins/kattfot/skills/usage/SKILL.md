---
name: usage
description: >
  Triggers on: "who is using kattfot", "how much is it used", "which skills get
  used", "what do we refuse most", "how often can't it answer", "usage report".
  Counts runs, users, lanes, refusals and explorations promoted, from audit logs
  and an optional warehouse job-log export. Reads files only. Measures use; it is
  not an access control.
version: 0.1.0
---

# Usage

You are running the `usage` skill. Answer **"is this being used, for what, and what
could it not answer?"** from the logs the other skills leave behind.

**You never execute a query.** The user supplies the files.

## Run the helper

```bash
# one or more audit logs; markdown to read, JSON (the default) to process
python3 plugins/kattfot/skills/usage/scripts/usage_report.py \
  outputs/kattfot/audit-log.jsonl --format markdown

# with a warehouse job-log export
python3 plugins/kattfot/skills/usage/scripts/usage_report.py \
  outputs/kattfot/audit-log.jsonl --job-log job-log.csv --format markdown

# offline, on the committed fixture
python3 plugins/kattfot/skills/usage/scripts/usage_report.py \
  data/kattfot/sample/usage/audit-log.jsonl \
  --job-log data/kattfot/sample/usage/job-log.csv --format markdown
```

Each person's audit log is on their own machine, so a team report needs every log.
The job log is a CSV with one row per warehouse job and the columns `source`,
`invocation_id` and `metric_name`: the labels `_shared/job_labels.py` puts on every
job. Other columns are ignored.

`--include-scripts` counts developer-script runs with the rest. By default they are
left out and counted on their own line. Exit 0 on success; 1 for a missing file or a
job log without the label columns.

## What the numbers mean

| Measure | Definition |
|---|---|
| Run | One skill under one `invocation_id` |
| Request | One audit line in a lane |
| Lane share | Runs in the lane over runs in any lane. `promote` answers no question, so it has no lane |
| Cannot-answer rate | Refused or empty requests over all requests. Errors are counted apart |
| Explorations promoted | Distinct explorations whose `query_sha` a `promote` run also recorded |
| Without an `invocation_id` | Written by a version from before the id existed |

## Process

1. **Get the files.** Ask for the audit logs, and for a job-log export if the user has
   one. Do not query the warehouse for it.
2. **Run the helper** and give the report as it stands, the notes included.
3. **Say what it covers:** how many logs, which period, and any log whose hash chain is
   not `CHAIN_OK`.
4. **Read refusals as demand.** A rule that fires often points at something people want:
   `R1` a missing metric, `R2` or `R3` a missing dimension or filter, `NOWCAST-STAGE` a
   stage nobody authorized. Send those to the metric's or spine's owner. `R6` is working as designed.

## What this skill must NOT do

- **Never call it a control.** Client code writes the labels and the log, so a run can
  be unlogged or mislabelled. Access is enforced by identity and warehouse permissions.
- **Never name a user.** The report gives a count, not a list.
- **Never drop the fixture watermark** when the logs hold fixture reads.
