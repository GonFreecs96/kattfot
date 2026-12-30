# The connected index

*What `scripts/build_index.py` compiles, why it is compiled, and who reads it today.*

Definitions here name each other. A metric names its entity by id, a guardrail the claim it
came from, and a spine the file that holds its funnel spec. The connected
index is those names in one place. It is one JSON file of **concepts** (the things
defined, each with a stable id) and **relations** (which definition names which, and in
what field).

```bash
python3 scripts/build_index.py     # writes outputs/connected-index.json
python3 scripts/check_index.py     # builds it in memory and checks the names in it
```

## Why it is compiled and not kept by hand

The definition files are already the source of truth. A second list of who names whom
would be one more thing to update in every pull request, and it would be wrong the first
time someone forgot. So nothing is written down twice: the index is a build artifact, it is
git-ignored, and a mistake in it is fixed in the definition it came from.

The same files give the same bytes. Everything is sorted, and there is no timestamp, no
version of the tool and no absolute path in it. CI builds it twice under different
`PYTHONHASHSEED` values, compares the bytes and uploads the result.

## What is in it

A concept's id is `<type>:<name>`, such as `metric:payment_approval_rate`.

| Concept | Defined in | Its name |
|---|---|---|
| `module`, `spine` | `config/modules.yaml` | the key; `<module>/<spine>` |
| `funnel_spec` | `config/*-funnel-spec.yaml`, or a file directly in `config/` that a spine names | the file's name, with its extension |
| `funnel` | `config/funnels.yaml` | the key |
| `metric`, `entity` | one file each under `skills/query-metric/` | `name:`, `entity:` |
| `business_rule` | a module's `LINEAGE.md`, or the entity it constrains | the rule's id |
| `view`, `column` | the view's DDL; columns from its committed fixture's header | `<dataset>.<view>`, and `.<column>` |
| `guardrail`, `coverage_entry` | `config/guardrails.yaml`, `config/coverage.yaml` | `id:` |
| `glossary_term` | `plugins/kattfot/glossary/` (none in this template yet) | the file's name |
| `claim` | `knowledge/claims/` | the claim's id |

A view that only a `declared` spine's spec names is a concept too, with the status
`declared`. The relation types, and what each may run from and to, are the `RELATIONS`
table in `scripts/build_index.py`. One relation looks like this:

```json
{
 "detail": {"on": "checkout_session_id"},
 "field": "handoff.to",
 "from": "spine:browse/session",
 "stated_in": "plugins/kattfot/config/modules.yaml",
 "to": "spine:checkout/session",
 "type": "hands_off_to"
}
```

A name that points at nothing is still written, as stated. The builder's job is to say what
the files say; judging it is the reader's. The exceptions, among the fields it reads:

- The column names of a definition whose own view is undefined or only declared are left
  out: the view is what gets reported, or has no columns yet.
- A coverage entry's `fields` are left out when the entry is not `live` or `partial`, or
  names no curated view.
- A coverage stream that no view here answers to is kept as detail, not as a relation,
  unless it looks like a mistyped view (see [the limits](#what-it-does-not-catch)).
- A guardrail's column that no view has is written as `column:*.<name>`, because the
  guardrail names no view.

What does stop the build, with exit code 2 and no file:

- a field the index reads that is missing where it is required, or has the wrong type. A
  feed cutover's `date` must be a date with no time, quoted or not;
- the status of a spine, entity, coverage entry or claim outside its list. A metric's status
  is carried as written, and the catalog linter (`tests/test_metric_catalog.py`) checks it;
- an id used twice within a type, and a view created twice, even if one of the two
  `CREATE OR REPLACE VIEW` lines is in a comment. A business rule is the
  exception: it may be stated in a lineage note and on any number of entities, and is one
  concept with every file listed;
- a field a guardrail entry does not have, because a misspelt `applies_to_columns` would
  quietly turn the note into a reference-only one. Other definitions are not held to a list
  of fields, so a misspelt optional field there, or a misspelt section of a register, is not
  noticed;
- a file under `metrics/` or `entities/` that opens with frontmatter and has no `name:` or
  `entity:` the plugin can read. `README.md`, `LINEAGE.md` and a file with no frontmatter
  are documentation, and are skipped.

The files are read strictly, with the readers of `scripts/validate_claims.py`. The plugin's
own loaders turn a broken advisory register into an empty one, which is right at query time
and would here read as "nothing names that".

## Who reads it today

**The cross-reference check**, `scripts/check_index.py`, is the only reader. It runs inside
`pytest` and fails on:

- a **dangling relation**: a definition names something nothing defines, or a live one reads
  a view that is only declared;
- an **orphan**: an entity no metric measures or touches, a guardrail that can match
  nothing, a funnel spec no spine names.

It lists each view whose columns nobody can check yet, which is one with no committed
fixture. [`adding-a-module.md`](adding-a-module.md) writes the DDL before the fixture, so
that is a normal state on the way and does not fail.

Two kinds of orphan say so in their own file, so they are listed and do not fail: an entity
with `metric_backed: false`, and a guardrail note with neither `applies_to_*` key, which
`guardrails.yaml` calls reference-only.

## Who does not, yet

No skill reads it. The index carries the ids and states of claims (not what they say), and
claims never reach the plugin, so nothing under `plugins/` may read it;
`scripts/validate_claims.py` fails on a plugin file that names the index or its scripts.
That check is lexical, so a path built from pieces passes. A `kattfot:load-context` scope
that answers "what is this related to?" would need an index without claims that ships with
the plugin. That is a separate change.

## What it does not catch

- **A name that exists and is the wrong one.** The check knows that a target is defined,
  not that it is the right target.
- **Names in prose.** A metric named in a `serve:` or `message:` text is not a relation.
  Only the fields are read, so a coverage entry has relations to metrics only where it lists
  them in `metrics:`.
- **Fields it does not read.** Other tests may read them; the index does not.
  - Of a funnel spec: `legacy_exclude_column`, a stage's `settle_column`, `string_cast`,
    `pulse.by`, `nowcast.stages` and `nowcast.default_stage`, the `by` of
    `lag_days_overrides`, the stage names used as keys there and in `lag_days`, the
    `maturity_stage` of a stage or transition, and `kpis`.
  - Of a metric: `time_column` and `maturity_stage`.
  - Of a module: `scoping_doc`. Of a spine: `skills` and `excluded`.
  - Of a claim: `evidence.sql` and `evidence.artifact`, which `scripts/validate_claims.py`
    checks.
  - Of a business rule on an entity: `source`.
  - All of `config/exploration.yaml`.
- **Join keys.** A relationship's `via` and a handoff's `on` are carried as detail and not
  resolved here.
- **Columns of a view with no fixture.** Nobody can say what they are, so names of them are
  not checked. While a live view is in that state, neither is a guardrail's column that no
  other view has, nor a mistyped column on an entity or coverage entry that reads both that
  view and one with a fixture.
- **Upstream feeds.** A coverage entry's stream outside the views' own dataset has no
  definition in this repo. It is kept as detail and not checked. One with a known view's
  table name dangles when it has no dataset, or one that is nearly the view's own (`NEAR_MISS`
  in `scripts/build_index.py`, an illustrative threshold). A dataset mistyped beyond that is
  taken for an upstream feed.
- **The fields of a coverage entry that is not `live` or `partial`.** They name what is
  missing, which is why the entry is there.
- **Whether a guardrail fires.** A note counts as matching when a live view has the column or
  the name it asks for. A feed cutover counts on its date alone, whatever the date. No query
  is built to see.

Two states build and check clean, and still fail some of the index's own tests: a new
module's `LINEAGE.md` with no rule headings, and DDL for the `browse` spine while it is
`declared`.
