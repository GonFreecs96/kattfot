# Changelog

Notable changes to kattfot, in [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
form. The version is the plugin's (`plugins/kattfot/.claude-plugin/plugin.json`); there
are no git tags yet.

## [Unreleased]

Branch `tier-0-research-pass`, then `scrub-gate-shapes`.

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
  Seven seed claims on the checkout module.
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
- The PreToolUse access-path hook declares `onFailure: block`, and both hook adapters
  (Claude Code, Cursor) deny when the matcher itself raises — a timeout or internal
  error now blocks the Bash call instead of counting as no decision.

### Fixed
- The coverage entry `return_reason_codes` said its field is on the session spine. The
  view has no such column. The entry no longer names the spine, and says so. Found by the
  cross-reference check.
- `scripts/validate_claims.py` let through a plugin path ending in `knowledge` with no
  slash after it, a query returning row keys through a function or brackets in the common
  forms, one with no aggregate at all, a receipt git does not track, a repeated YAML key,
  and a repeated guardrail or coverage id that hid the first entry's `claim:`. The query
  check is not a SQL parser and can be got around; `knowledge/README.md` says how, and
  that window functions are refused only in the outer `SELECT` list.
- It exits 2, not 1 with a traceback, when a register, the marketplace file, a glossary
  file or a file under `plugins/` cannot be read, on a symlink loop there, and when a
  metric's frontmatter is a list. A folder it may not list, under `plugins/` or
  `knowledge/claims/`, was skipped in silence and now exits 2 too.
- It no longer reads "U.S.", "e.g." or "vs." as the end of a sentence unless, after "U.S."
  or "vs.", a capital letter follows. `COUNT(DISTINCT order_id) AS order_id` no longer
  reads as returning rows, nor do `STDDEV`, `VARIANCE`, `CORR` and `LOGICAL_OR`.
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
