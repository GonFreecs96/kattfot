# knowledge/ — claims about the warehouse

One small YAML file per fact about the warehouse or the domain, with the evidence for
it. This is where a fact waits while someone checks it. **It is never shipped**: nothing
under `plugins/` reads or packages this folder, so no skill answers from a claim.

```
knowledge/claims/<area>/<id>.yaml
```

`<area>` is a module in `config/modules.yaml`. The claims here are examples on the
checkout module, one or more in each state.

## The one way across

A claim reaches users by exactly one route, a single pull request that:

1. adds a **guardrail**, a **coverage entry** or a **glossary term** to the plugin (or
   corrects an existing one), with `claim: <claim id>` on that entry; and
2. moves the claim to `shipped`, with that entry's `kind` and `id`.

`scripts/validate_claims.py` checks both ends, so half of the change fails `pytest`. The
entry is what users read, and it is reviewed as one. The claim stays behind as the
record of why the entry says what it says.

| `kind` | The entry | Served by |
|---|---|---|
| `guardrail` | a `feed_cutovers` or `notes` item in `config/guardrails.yaml` | every matching query, as a caveat |
| `coverage` | an item in `config/coverage.yaml` | `kattfot:coverage` |
| `glossary` | `plugins/kattfot/glossary/<id>.md`, `claim:` in its frontmatter | `kattfot:load-context glossary` (this template has no such file yet) |

## Lifecycle

| State | Meaning | May move to |
|---|---|---|
| `recorded` | Someone wrote it down, with the query or receipt that would settle it. | `checked`, `withdrawn`, `expired` |
| `checked` | The evidence was looked at, and its result is in the file. | `shipped`, `withdrawn`, `expired` |
| `shipped` | A guardrail, coverage entry or glossary term now says it. | `withdrawn` |
| `expired` | `review_by` passed first. | `checked`, `withdrawn` |
| `withdrawn` | It was wrong, or no longer matters. Kept, with the reason. | nothing |

`shipped` is reachable only from `checked`. Withdrawing a shipped claim means changing or
removing its entry in the same pull request. Checking a shipped claim again is not a
move: update `evidence` and `review_by`.

## Schema

```yaml
id: unconfirmed_sessions_have_no_order_id    # snake_case, the file's name, never renamed
area: checkout                               # the folder's name
statement: >-                                # one sentence
  A checkout session that never confirmed carries no order_id, so an order-grain
  denominator cannot see it.
about: {kind: column, id: analytics.cart_checkout_session_spine.order_id}
recorded_by: analytics-owner                 # a role placeholder
state: shipped                               # the last state in `history`
history:                                     # append only
  - {state: recorded, date: 2026-08-17}
  - {state: checked, date: 2026-08-17}
  - {state: shipped, date: 2026-08-17}
evidence:
  kind: query                                # or `receipt`, with `artifact:` for `sql:`
  sql: >-
    SELECT COUNTIF(NOT order_confirmed_flag) AS unconfirmed_sessions, ...
  checked_on: 2026-08-17                     # these three arrive with `checked`
  result: 0 of the 11,635 unconfirmed sessions in the committed spine carry an order_id.
  result_sha: "5c1be41b5f475da0"             # quoted, from the run's manifest
review_by: 2027-02-13                        # at most 180 days after the last check
shipped: {kind: guardrail, id: order_id_is_null_before_confirmation}
```

- `about` names one `view`, `column` (`<view>.<column>`), `metric` or `entity` that
  exists in this repo.
- `evidence` is a **query** (one aggregate `SELECT` over the curated views, in the form
  `kattfot:explore` takes) or a **receipt** (an artifact git tracks in this repo, whose
  manifest must carry the same `result_sha`).
- A query counts row keys (`COUNT`, `COUNTIF`) and must not return one, not even through
  `MAX`. It is a single `SELECT` with an aggregate or a `GROUP BY`, and no `UNION`.
  `EXTRACT(YEAR FROM ...)` is refused, because the SQL guard shared with `kattfot:explore`
  reads its `FROM` as a table; group by `cohort_week` instead.
- The check on that catches common mistakes in files a person also reviews. It is not a
  SQL parser and can be got around: `UNNEST([order_id]) AS o`, or a whole row through the
  table alias, passes. A window function, or a list-building one such as `ARRAY_AGG`, is
  refused only in the outer `SELECT` list; in a subquery or a `QUALIFY` clause it passes.
  `APPROX_QUANTILES` and `APPROX_TOP_COUNT` return lists and pass too, unless a
  row key is named inside.
- One sentence is told by punctuation. A capital letter after "U.S." or "vs." reads as a
  new sentence, so reword "the U.S. Midwest"; a new sentence that starts in lower case
  there is missed.
- `withdrawn_because` is one sentence, required when withdrawn. `shipped` is present
  only when shipped. No other field is accepted, and no key may appear twice.
- No rows, no row keys, no contact details, no commentary on people, in a field or in a
  comment.

The 180-day limit is illustrative. It is the metric catalog's default review window, not
a measured rate of decay. Dates in the seed claims are on the fixtures' clock, whose
observation instant is 2026-08-17 (`data/kattfot/sample/FIXTURES.md`), and their numbers
come from the committed fixtures, so they describe a seeded random process.

## Checking

```bash
python3 scripts/validate_claims.py                      # needs pyyaml
python3 scripts/validate_claims.py --today 2026-08-17   # pin the expiry clock
```

It runs inside `pytest` too. It exits 1 when something is wrong and 2 when a file it
needs cannot be read, so the check was not done. A claim past `review_by` prints as `EXPIRED` and does not
fail the run: someone has to check it again, withdraw it or mark it expired.

What this layer does **not** do is in
[`docs/governance-model.md`](../docs/governance-model.md#13-the-claims-layer).
