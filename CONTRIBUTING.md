# Contributing to kattfot

`kattfot` is a public template for **governed, defensible analytics** over a data
warehouse. It carries the architecture of a real internal system with zero
proprietary content, so contributions here fall into two very different
categories:

1. **Improving the template itself** — the governance engine, the hooks, the
   nineteen functional skills, the docs, the test suite.
2. **Forking it for your own domain** — swapping the `checkout` module for
   your own business, which is a local exercise on your fork and does not
   come back here. See [`docs/adding-a-module.md`](docs/adding-a-module.md)
   for that path.

This file is about (1). If you are doing (2), you still want
[Local setup](#local-setup) and [Running the checks](#running-the-checks)
below, but you are not bound by [What stays out of a PR](#what-stays-out-of-a-pr).

> **Before anything else: run the scrub gate.** `kattfot` was scrubbed out of a
> private internal repository before it was made public. `python3
> scripts/scrub_check.py` — a closed deny-list of names (the private repo's
> own name, carrier/partner names, internal warehouse identifiers,
> issue-tracker project keys, contact addresses) plus rules for what an
> internal identifier looks like — is the **only** automatic thing
> standing between a contribution and one of those re-entering this
> public repo. CI runs it (`.github/workflows/tests.yml`: `pytest`, the scrub
> gate and the offline demo, on Python 3.9 and 3.12, and a build of the connected
> index, on every push and pull request), and the gate is also wired into `pytest` (see
> [Running the checks](#running-the-checks)) so it cannot be skipped by
> skipping a CI job. But a token CI catches is already on a pushed branch of a
> public repo. Keeping this repo clean is still a **local discipline**: run the
> gate yourself before you push, every time, especially if you're porting
> language in from somewhere else.

## Repository layout

```
plugins/kattfot/                         # the shipped plugin
  hooks/
    hooks.json                         # Claude Code PreToolUse — see "The access-path hook"
    scripts/bq_path_matcher.py         # shared matcher (both runtimes)
    scripts/enforce_bq_path.py         # Claude Code adapter
  skills/query-metric/                 # governed metric runner + the bundled metric catalog
    metrics/checkout/*.md              # one file per metric (YAML frontmatter = the contract)
    doctrine/accuracy-tiers.md         # tiers (T1/T2/T3) + refusal rules R1–R6
    doctrine/ownership-governance.md   # owner / review-cadence doctrine
    entities/                          # the named entity model (one file per entity)
    templates/                         # example-metric.md, MODULE-ONBOARDING.md
    AUTHORING.md                       # how to author a metric — read this first
  skills/_shared/                      # identity / PII / manifest / spine / dialect / adapters
  skills/<other-skill>/                # one SKILL.md + scripts/ per skill
  config/                              # modules.yaml, funnel specs, funnels.yaml, coverage, guardrails
  contracts/consumer-api.md            # the cross-plugin response contract
.cursor/hooks/                         # the Cursor mirror of the Claude Code hook
scripts/                               # repo tooling — NOT part of the shipped plugin
  generate_fixtures.py                 #   the deterministic fixture generator
  demo.py                              #   the compose chain, end to end, offline
  demo_skills.py                       #   all nineteen functional skills, offline, as a gate
  scrub_check.py                       #   the deny-token gate
  hooks/pre-push                       #   git hook: the gate, before a push leaves the machine
  validate_claims.py                   #   the check on knowledge/claims/
  build_index.py                       #   compiles the definitions into one connected index
  check_index.py                       #   the cross-reference check on that index
knowledge/                             # claims: facts not yet served — NEVER shipped
data/kattfot/sample/                     # the two committed fixture CSVs, usage/ logs + FIXTURES.md
tests/                                 # governance tests + catalog linter (run by pytest)
docs/                                  # this documentation suite
outputs/                               # generated artifacts — git-ignored (reproducible)
examples/                              # committed, real generated output — what a fresh
                                        #   clone actually produces, see examples/README.md
```

## Local setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r tests/requirements.txt                                     # to run tests
.venv/bin/pip install -r plugins/kattfot/skills/query-metric/scripts/requirements.txt  # to run metrics live
.venv/bin/pip install -r plugins/kattfot/skills/visualize-metric/scripts/requirements.txt  # charts
.venv/bin/pip install -r plugins/kattfot/skills/export-report/scripts/requirements.txt     # PDFs
```

The default `KATTFOT_ENGINE=sqlite` needs only `pyyaml` and runs entirely
offline against the committed fixtures. Live queries (`KATTFOT_ENGINE=bigquery`)
authenticate as **you** via ADC (`gcloud auth application-default login`).
Service-account credentials are refused by design — never wire one in.

## Running the checks

```bash
.venv/bin/python -m pytest        # the governance suite + catalog linter
python3 scripts/scrub_check.py    # the deny-token gate
.venv/bin/python scripts/demo_skills.py   # every functional skill, offline
```

All three should be green before you open a PR. Once you have committed, and
before you push, scan the commits too:

```bash
python3 scripts/scrub_check.py --commits origin/main..HEAD
```

To have git run both scans on every push, install the pre-push hook once per clone:

```bash
python3 scripts/hooks/pre-push --install
```

It copies itself into the clone's `.git/hooks`, so it covers every worktree and
branch. It scans the tracked files and the commits the remote does not have yet,
and it stops the push on a hit or on a range it cannot read. If
`KATTFOT_SCRUB_EXTRA` is unset and `~/.config/kattfot/scrub-local.txt` exists, it
uses that file as the local list. `git push --no-verify` skips it. A Claude Code
session in this repo cannot use that flag, or push before the hook is installed
(`.claude/hooks/push_gate.py`). Run `--install` again after the hook changes;
`--check` says whether the installed copy is current.

`pytest` enforces, among other things:

- **Identity** — service-account / impersonated credentials are refused
  (`tests/test_identity.py`), and the sqlite path's deliberate exception to
  that (no identity to assert with no warehouse involved) is pinned
  (`tests/test_adapters.py`).
- **Refusal rules R1–R3 + SQL safety** — unregistered metric, off-allow-list
  dimension/filter, and filter values are bound parameters, never inlined
  (`tests/test_query_metric_governance.py`).
- **R6 / PII** — the code-level denylist refuses personal columns even when a
  metric's own frontmatter would have allowed them (`tests/test_pii_refusal.py`,
  `tests/test_view_ddl_pii.py` — the latter scans view DDL directly).
- **Catalog lint** — every metric has the required frontmatter (including
  `version` and `last_reviewed`, which feed the catalog's freshness signal),
  valid enums, a unique name, and is tier **T2** (the only served tier)
  (`tests/test_metric_catalog.py`).
- **Module registry rules** — every spine lists each spine-backed skill under
  exactly one of `skills:` / `excluded:` (never both, never neither, and an
  `excluded:` entry needs a real reason), exactly one default spine per
  module, and a `declared` spine cannot list a skill
  (`tests/test_module_registry.py`).
- **Maturity honesty** — `illustrative: true` and `calibrated_at: null` stay
  set on every hand-authored `stage_maturity` block, so this repo cannot
  quietly start implying its lags were measured (`tests/test_maturity.py`).
- **Claims** — every file under `knowledge/claims/` fits the schema, moved through legal
  states, is about something that exists, and links both ways with the entry it became;
  nothing under `plugins/` reads the folder (`tests/test_validate_claims.py`).
- **Cross-references** — the names definitions use for each other resolve, and an
  entity or guardrail nothing uses says so in its own file
  (`tests/test_connected_index.py`; run `python3 scripts/check_index.py` to see the names).
  [`docs/connected-index.md`](docs/connected-index.md) lists what it does not check.
- **The scrub gate itself** — `tests/test_scrub_check.py::test_this_repo_is_clean`
  runs `scripts/scrub_check.py` as a test, so a leak fails `pytest`, not just
  a separate CI step you might skip.

### The scrub gate's rules

`scripts/scrub_check.py` reads every git-tracked text file, and every file's
name, and exits non-zero on any hit. **Every contribution — prose, code, comments, examples, commit messages —
must keep this clean.** If you are porting language from somewhere else, run the
gate before you commit, not after.

- **Deny tokens.** The names this template was scrubbed of. The list is closed:
  the script is public, so a new private name added to it would be published by
  the edit. New names go in the local list below.
- **Shapes.** These name nothing, so they can be public:

  | Rule | Fires on | Passes |
  |---|---|---|
  | `ticket-key` | two to ten capitals or digits starting with a letter, a hyphen, digits | the standards, hash and fictional tracker prefixes in `TICKET_ALLOW` |
  | `record-id` | one capital, a hyphen, one to three digits | `R1`–`R6`, `T1`–`T3` (no hyphen) |
  | `issue-ref` | `#` and three or more digits | a link to one of this repo's own pull requests, or `GonFreecs96/kattfot#N`; an HTML numeric entity; a quoted six-digit colour |
  | `email` | any other address | `example.com`, noreply domains, a `noreply@` mailbox |
  | `owner-placeholder` | an `owner:` / `smes:` value in markdown frontmatter or YAML that is not a role | `<area>-owner`, `<area>-pm`, `<area>-eng`, `NEEDS-OWNER` |

  When a shape fires on something innocent, reword it. Extending `TICKET_ALLOW`
  is the last resort, and the PR description gives the reason.
- **The local list, optional.** If you hold private names this repo must never
  contain, put one regex per line in a file **outside any repo** and point
  `KATTFOT_SCRUB_EXTRA` at it. Patterns are compiled as written, so carry your
  own flags (`(?i:...)`). A hit prints `path:line:<local #N>`, where N is the
  line in your file, and never the pattern; a file whose path would give the match away shows as
  `<tracked file #N>`, its place in `git ls-files`. If the variable is set and the file
  is missing, empty or holds an invalid regex, the gate exits 2: it does not
  quietly pass without it. CI has no local list, so say in the PR description
  whether you ran one.

`--commits <range>` applies the same rules to each commit's subject, body,
author and committer. CI runs it on pull requests, so **commit with a noreply
address** (GitHub gives every account one): an address already pushed is public,
and rewording the commit afterwards does not take it back.

## The access-path hook

`plugins/kattfot/hooks/hooks.json` registers a Claude Code `PreToolUse` hook on
the `Bash` tool. `.cursor/hooks.json` registers the same policy for Cursor via
`beforeShellExecution`. Both call into the shared matcher at
`plugins/kattfot/hooks/scripts/bq_path_matcher.py` and deny commands that reach
BigQuery/GCP outside the vetted skill scripts under
`plugins/kattfot/skills/*/scripts/` (bare `bq` CLI, `gcloud` referencing
BigQuery, inline python using `google-cloud-bigquery` directly, curl/wget to
`googleapis.com`). This is a technical backstop for the sanctioned-path rule
documented in every `SKILL.md` — it runs outside the model's control.

Scope and limits, worth knowing before you touch it:

- **Dual runtime.** Claude Code uses `PreToolUse`/Bash with
  `${CLAUDE_PLUGIN_ROOT}`; Cursor uses `beforeShellExecution` and
  `.cursor/hooks/enforce_bq_path.py` as a thin adapter over the same matcher.
  Neither replaces reading the relevant `SKILL.md` — both are command-string
  blocklists.
- **Fail-closed.** `hooks.json` declares `"onFailure": "block"` (Claude Code
  >= 2.1.295), so a hook that times out or crashes blocks the call instead of
  being treated as "no decision"; and both adapters deny — with the error in the
  reason — if the matcher itself raises. Cursor's hook schema has no documented
  `onFailure`, so there the in-script guard is the whole backstop.
- **It's a blocklist, not a sandbox.** It cannot see into a script file's
  contents — `python3 some_file.py` bypasses it if "bigquery" never appears
  in the Bash command text itself.
- **Edit regexes with care and re-run the tests.**
  `tests/test_bq_bypass_hook.py` pins both directions (real vetted script
  invocations must stay allowed; bypass vectors must stay denied).
- **This does not replace warehouse-side policy tags.** See
  `plugins/kattfot/skills/query-metric/doctrine/accuracy-tiers.md` (R6) and
  `plugins/kattfot/skills/_shared/pii.py`.

## Adding or changing a metric

1. Read **`plugins/kattfot/skills/query-metric/AUTHORING.md`** — it documents
   the full YAML contract, the required and optional frontmatter fields, and
   how to write a caveat that earns its place.
2. Add/edit the metric file under
   `plugins/kattfot/skills/query-metric/metrics/<module>/`. The directory name
   must equal the metric's own `module:` field — the linter enforces it.
3. Run `pytest` — the catalog linter validates your frontmatter, and the
   maturity contract checks your `maturity_stage` (if any) resolves against
   the module's funnel spec.
4. If the metric belongs to a funnel, add it to `config/funnels.yaml`'s
   ordered `stages:` list and name an `end_to_end` reference metric.
5. Open a PR.

For a whole new business domain rather than one metric, see
[`docs/adding-a-module.md`](docs/adding-a-module.md), which points at the
full checklist in
`plugins/kattfot/skills/query-metric/templates/MODULE-ONBOARDING.md`.

## Adding a golden question

`tests/golden/questions.yaml` is the regression gate for the resolution path:
each case is one question in two to four phrasings with one pinned
expectation — the governed request it must become (`metric`, `dimensions`,
`filters`, optionally `time_range`) or the refusal rule that must fire (`R1`,
`R1-AMBIGUOUS`, `R2`–`R6`). `tests/test_golden_questions.py` makes every
(case, phrasing) pair its own test, so a regression fails by name. There is
no pass rate to hide behind.

1. Add a case with a unique `id`, a `kind` (`capability` — it answers the
   governed question; `regression` — it keeps refusing what it must), a
   one-line `rationale`, and the phrasings a real user would type.
2. Pin `expect` by hand. Decide what the system *should* do first, then run
   `python3 plugins/kattfot/skills/query-metric/scripts/resolve_question.py "<phrasing>"`
   to see what it does. If they disagree, that is a finding: fix the alias or
   the vocabulary, not the expectation.
3. If a phrasing names the metric a new way, add it to that metric's
   `aliases:` frontmatter (see `AUTHORING.md`), not to the resolver. Never
   add a single generic word another metric could claim — that is what
   `R1-AMBIGUOUS` is for.
4. Run `pytest tests/test_golden_questions.py`. Structural tests there require
   every bundled metric to have a capability case and every refusal rule at
   least two cases, so a new metric without a golden question fails by name.

The resolver is deterministic alias and keyword matching, not an LLM. The
expectation is never an input to it: the test passes the phrasing alone and
compares what comes back. `pytest -m regression` runs only the refusal guards.

## Recording a claim

When you learn something about the warehouse that is not written down, record it as a
claim. It is not served to anyone until it ships.
[`knowledge/README.md`](knowledge/README.md) has the schema and the states.

1. Copy a file in `knowledge/claims/checkout/`. The file's name is the `id`; pick one
   you will not want to rename, because entries point at it. Write one sentence, name
   the one thing it is about, use a role for `recorded_by`, and give the query or the
   committed artifact that would settle it. The state is `recorded`.
2. To check it, run the query:

   ```bash
   python3 plugins/kattfot/skills/explore/scripts/kattfot_explore.py \
     --question "<the statement>" --sql "<the claim's sql>"
   ```

   Add `checked_on`, a one-sentence `result` and the manifest's `result_sha`, append
   `checked` to `history`, and set `review_by` at most 180 days out. If the result
   contradicts the statement, move on to `withdrawn` and say why; do not delete the file.
3. To ship it, open **one** pull request that adds the guardrail, coverage entry or
   glossary term with `claim: <id>` on it, and moves the claim to `shipped` with that
   entry's `kind` and `id`.
4. Run `python3 scripts/validate_claims.py`. An `EXPIRED` line is not a failure. It asks
   for the claim to be checked again, withdrawn or marked `expired`.

Aggregates only: no rows, row keys, contact details or remarks about people, YAML
comments included. The validator catches the common shapes; the rest is on review.

## Documentation ownership

`README.md`, `CONTRIBUTING.md`, and everything under `docs/` are written to be
read on their own — they should not need the underlying code open beside
them to make sense. If you change behavior that a doc describes (a flag, a
default, an exit code, a file path), update the doc in the same PR. A stale
doc in a template is worse than no doc, because a fork carries it forward
without noticing.

## Branch & PR flow

- Branch off `main`; never commit directly to `main`.
- One logical change per PR. Keep the diff reviewable.
- Run all three checks in [Running the checks](#running-the-checks) before
  opening the PR, and say in the description which of them you ran.

## What stays out of a PR

- **Anything the scrub gate would flag.** Real warehouse project IDs, real
  company/partner/carrier names, real internal ticket prefixes, real contact
  addresses, in files or in commit messages. If you need an example of one of these, invent a fictional one
  in the style already used by the `checkout` module.
- **Credentials of any kind**, query outputs (`outputs/`), and rendered chart
  HTML — all already git-ignored; do not force-add them.
- **A local registry with real values.** Config that defines the module
  registry, funnel specs, coverage, and guardrails is tracked because it *is*
  the substance of the plugin — but a personal or workspace-specific copy
  carrying a real warehouse project ID or a live wiki page ID uses the
  `.local.yaml` / `*-registry.yaml` convention in `.gitignore`, not a tracked
  file.
