# Changelog

Notable changes to kattfot, in [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
form. The version is the plugin's (`plugins/kattfot/.claude-plugin/plugin.json`), and each
release is tagged `v<version>`.

## [Unreleased]

### Added
- A git pre-push hook (`scripts/hooks/pre-push --install`) that runs the scrub gate over the
  tracked files and the outgoing commits before a push leaves the machine, and a Claude Code
  hook (`.claude/hooks/push_gate.py`) that stops a session from pushing around it.
- `funnel-nowcast --backtest` reports coverage per method (`by_method`): replays, hits,
  distinct cohorts and zero-width bands for the chain ladder and the level prior.

### Fixed
- `funnel-nowcast`: the level prior's band could be narrower than chance. Its spread is now
  at least the binomial noise of a cohort that size. On the fixtures its coverage goes from
  10 to 19 of 26 replays (80% nominal), measured on the same replays, and the pooled figure
  from 56% to 74%. Level-prior P10 and P90 values move outward, and P50 moves slightly.
  `quantiles_unfloored` keeps the old band.
- Two docstrings in `_shared/sqlguard.py` are raw strings now. Python warned about an
  invalid escape sequence in the first, and both showed some backslashes wrongly. The
  guard's behaviour is unchanged.

### Changed
- `INTERVALS UNDERCOVER` is judged per method and names the one that falls short, instead of
  judging the pooled figure. It no longer fires on the fixtures.
- The README and `docs/governance-model.md` state two known limits that were only in
  `HANDOFF.md` and the tests: no test runs on live BigQuery, and the PII scan does not
  read string literals.

### Removed
- `HANDOFF.md`, a session note from 2026-08-31 that was out of date.

## [0.3.0] — 2026-12-30

Usage telemetry, a claims layer, a connected index of the definitions, a golden-question
regression gate, and CI.

### Upgrading from 0.2.0
- Artifacts made before this release verify as `DEFINITION_DRIFT` for every bundled
  metric: the definition files gained `version:`, `last_reviewed:` and `aliases:`, and
  the receipt fingerprints the whole file.
- Your own metric definitions need `version:` and `last_reviewed:` to pass the catalog
  linter. Without a `last_reviewed:` date they still serve, and list as stale.
- A custom warehouse adapter must accept `metric_name=` in `run_query`. The governed
  lane now passes it, on every engine.
- Job-log queries that filter on the `kattfot-spine-skill` label find no new jobs. Use
  `source`, which is `kattfot-<skill>`, or `kattfot-script-<name>` for a script.
- A spine-backed skill refuses a registered spine whose `status:` in `modules.yaml` is not `live`
  (exit 5). If your own spine has a working view but is still marked `declared`, mark it
  `live`. The bundled `--module browse` used to fail with exit 1.
- The audit log has more lines: refused and failed runs, and runs of the spine skills,
  `reconcile` and `promote`. A completed run has `outcome` `answered` or `empty`; a line
  written by 0.2.0 has no `outcome`, and is always a completed run.
- The `load-context catalog` table has two new columns, `version` and `freshness`, before
  the definition. Read it by column name, not position.
- `pytest` and the scrub gate check more, so a fork that runs them can newly fail: on
  e-mail addresses, ticket keys and owners that are not roles, and on names the index
  cannot resolve.
- The Claude Code hook's `onFailure: block` needs Claude Code 2.1.295 or later. On any
  version the hook script itself denies when its matcher raises.

### Added
- The connected index: `scripts/build_index.py` compiles metrics, entities, modules,
  spines, funnel specs, funnels, views, guardrails, coverage entries, glossary terms and
  claims into one deterministic JSON file of concepts and relations. It is a git-ignored
  build artifact that the plugin never reads; CI builds it twice, compares the bytes and
  uploads it. Design in `docs/connected-index.md`.
- `scripts/check_index.py`, its first reader, inside `pytest` too: fails when a name it
  checks resolves to nothing, and on an entity, guardrail or funnel spec nothing uses, unless its
  own file says so. Columns of a view with no committed fixture are listed as not checked,
  and the design page lists the names it does not read.
- A guardrail entry with a field its kind does not have, a cutover `date` that is missing
  or is not a date without a time, a glossary term's `claim:` that is not text, a view
  created twice, and a metric or entity file with frontmatter but no `name:` or `entity:`
  stop the index build, and so fail `pytest`.
- Coverage entries may carry `metrics:`, the registered metrics that answer the ask.
  `checkout_funnel_conversion` lists the three its text already named.
- The claims layer: `knowledge/claims/<area>/<id>.yaml`, one fact per file with its
  evidence, state and review-by date, never shipped with the plugin. A claim reaches
  users only through a pull request that adds or corrects a guardrail, coverage entry or
  glossary term and links the two by id. `scripts/validate_claims.py` checks it, inside
  `pytest` too; a claim past its review-by date is flagged and does not fail the run.
  Its check that a claim's query returns no row keys is not a SQL parser and can be got
  around; `knowledge/README.md` says how. Seven seed claims on the checkout module.
- Guardrail and coverage entries may carry `claim:`, the id of the claim they came from.
  `order_id_is_null_before_confirmation` is the first.
- `kattfot:usage`, the nineteenth functional skill: a usage report over audit logs and
  an optional warehouse job-log export (users, runs by skill and lane, refusals by rule,
  cannot-answer rate, explorations promoted, runs without an `invocation_id`), with a
  seeded fixture under `data/kattfot/sample/usage/`.
- Every BigQuery job, the `setup` probe included, is labelled `source`,
  `invocation_id` and, for a governed metric, `metric_name` (`_shared/job_labels.py`),
  in place of the one static `kattfot-spine-skill` label. `KATTFOT_SCRIPT_NAME` marks
  developer scripts; both demo scripts set it.
- Audit lines carry `skill`, `lane`, `invocation_id`, `outcome` and `refusal_rule`.
  Older lines still verify.
- Scrub gate: shape rules that name nothing (`ticket-key`, `record-id`, `issue-ref`,
  `email`, `owner-placeholder`); an optional local list of regexes, loaded from the
  file `KATTFOT_SCRUB_EXTRA` names, whose hits print an index and never the pattern;
  and `--commits <range>`, which scans commit subjects, bodies, authors and
  committers. CI runs the commit scan on pull requests. A scan that cannot be done as
  asked (unreadable list, invalid regex, bad or empty range) exits 2.
- CI: `.github/workflows/tests.yml` runs `pytest`, `scripts/scrub_check.py` and
  `scripts/demo_skills.py` on Python 3.9 and 3.12 for every push and pull request.
  The "this repo has no CI" notes in the docs and test docstrings now point at it.
- This changelog.
- Definition versioning: every metric carries `version:` and `last_reviewed:`, the
  catalog linter requires both, and `kattfot:catalog` / `load-context catalog` list
  each metric's `freshness` (`fresh` or `stale` against a 180-day window,
  `KATTFOT_REVIEW_WINDOW_DAYS`) — the `STALE:` marker
  `doctrine/ownership-governance.md` described but did not build. Missing or
  unparseable dates list as stale, never fresh. `catalog.py --today` pins the clock.
- `R1-AMBIGUOUS` is documented in `query-metric/SKILL.md` (trigger, exit code, what
  the user sees) and in the refusal table of `doctrine/accuracy-tiers.md`. The code
  has refused near-tie metric names since the research pass; the prose did not say so.
- Golden-question regression gate (Tier 1 item A): `tests/golden/questions.yaml` —
  31 cases, 93 phrasings, every bundled metric at least once, every refusal rule
  (R1, R1-AMBIGUOUS, R2–R6) at least twice, with explicit should-not-answer cases
  (T1, T3, out-of-domain, individual-level, PII). `tests/test_golden_questions.py`
  runs one test per (case, phrasing) — no pass rate — plus structural tests that
  fail by name when a metric lacks a case. Expectations are pinned by hand and
  never passed to the resolver. `query-metric/scripts/resolve_question.py` is the
  thin deterministic layer it drives (alias / keyword matching over `name`,
  `display_name` and the new per-metric `aliases:` frontmatter, then the helper's
  own `load_metric` / `validate_tier` / `validate_request`); not an LLM, and it
  queries nothing. `pytest -m regression` runs only the refusal guards.

### Changed
- The spine skills, `reconcile` and `promote` now write an audit line, and so does a
  refused or failed run of any audited skill (`_shared/run_audit.py`). Before, only a
  completed `query-metric` or `explore` read did. A refused or failed run records the
  rule and nothing about the request.
- A spine-backed skill refuses a spine that is not `live` (`SPINE-NOT-LIVE`, exit 5)
  before building any SQL. `--module browse` used to run and fail on the missing view
  (exit 1), and was logged as an `error`. `skills:` / `excluded:` in `modules.yaml`
  still gate nothing.
- Spine refusals that had no rule id now have one in the audit log:
  `SPINE-UNREGISTERED`, `SPINE-UNSUPPORTED`, `NOWCAST-STAGE`. Messages and exit codes
  are unchanged.
- A failed user lookup no longer ends a completed BigQuery read: the audit line is
  written without a user.
- The scrub gate matches whole files, not lines, so a deny token whose pattern allows
  whitespace is caught across a line break. File names are scanned, and a file with a
  stray non-UTF-8 byte is read instead of skipped. A verbatim copy of the vendored chart
  bundle inside a rendered example is no longer scanned a second time.
- Coverage-register owners are role placeholders throughout (`web-eng`, `data-eng`,
  `support-eng`), and prose the new shape rules caught is reworded.
- `R1-AMBIGUOUS` scores a miss on the distinctive part of each name, ignoring tokens
  common to most of the catalog (`rate`, `to`; `catalog_common_tokens`, at least half
  the names and at least three). Found by the golden suite: `aproval_rate` refused as a
  near-tie between `payment_approval_rate` and an unrelated `cart_to_stale_rate` on the
  strength of `_rate` alone. It now gets the plain did-you-mean; generic terms
  (`payment_rate`) still refuse and now name every reading, not the two that tied on
  characters.
- The author in `plugin.json`, `marketplace.json` and `LICENSE`, and the `$id` of the
  release-scorecard pre-registration schema, use the repo's own handle, `GonFreecs96`.
- The PreToolUse access-path hook declares `onFailure: block`, and both hook adapters
  (Claude Code, Cursor) deny when the matcher itself raises, instead of that counting as
  no decision. A timeout blocks the call too, but only in Claude Code, through `onFailure`.

### Fixed
- The coverage entry `return_reason_codes` said its field is on the session spine. The
  view has no such column. The entry no longer names the spine, and says so. Found by the
  cross-reference check.
- `docs/reference/research-review.md` §5 no longer attributes CI-validated metric SQL
  to Zhong et al. (a text-to-SQL evaluation methodology) — the same correction §6
  already carried. Closes HANDOFF item 5.

## [0.2.0] — 2026-10-17

The state of `main` when this changelog was started; `plugin.json` has read 0.2.0
since the exploratory lane landed on 2026-08-30. Condensed from the full history
since the first commit (2026-08-18).

- Foundation: the plugin skeleton, the governance engine — allow-listed metrics,
  dimensions and filters, accuracy tiers, refusal rules R1–R6, the PII denylist,
  per-user identity with service accounts refused in code — and the scrub gate that
  keeps a public template clean.
- The checkout module end to end on the sqlite adapter over committed fixtures; the
  spine analyses (funnel-dropoff, stage-timing, segment-compare, funnel-pulse), the
  `browse` module, and the instrumentation / coverage registers.
- Research pass: tamper-evident audit chain with PROV agent attribution, maturity
  calibration from measured settle curves, `funnel-nowcast` (Mack chain ladder with a
  self-scoring backtest), the `R1-AMBIGUOUS` refusal, an indirect-injection
  adversarial suite, and `docs/reference/research-review.md` grounding the design in
  the literature.
- Rename `assay` → `kattfot` (Sweden's assay hallmark since 1754).
- The exploratory lane: `kattfot:explore` (free-form SELECT over a fail-closed surface
  register, stamped T3) and `kattfot:promote` back to a reviewed T2 draft, plus the T3
  chart lane with the stamp riding along — 16 → 18 functional skills.
- `sqlguard` hardened: the comma-sibling register-bypass family closed by a general
  resync rather than more special cases, found by a 123-test adversarial suite for
  the free-form SQL lane.
- `kattfot:verify` learns explore artifacts (fence-recomputed `query_sha`, register
  drift); `--dry-run` cost preview on the BigQuery adapter with identity still
  asserted.
- Documentation suite, outlined skills, committed example outputs (including a
  browsable explore→promote pair), and the session handoff.

[Unreleased]: https://github.com/GonFreecs96/kattfot/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/GonFreecs96/kattfot/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/GonFreecs96/kattfot/tree/v0.2.0
