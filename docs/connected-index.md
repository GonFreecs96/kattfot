# The connected index

*What `scripts/build_index.py` compiles, why it is compiled, and who reads it today.*

A definition here lives in its own file and names others by id: a metric names its entity,
a spine names its funnel spec, a guardrail names the claim it came from. The connected
index is those names in one place. It is one JSON file of **concepts** (the things
defined, each with a stable id) and **relations** (which definition names which, and in
what field).

```bash
python3 scripts/build_index.py     # writes outputs/connected-index.json
python3 scripts/check_index.py     # builds it in memory and checks every name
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
| `funnel_spec` | `config/*-funnel-spec.yaml` | the file's name |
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
the files say; judging it is the reader's. What does stop the build, with exit code 2 and no
file, is a definition that does not have its type's shape: a missing or mistyped field, a
status outside its list, an id used twice.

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
- **The rest of a funnel spec.** Its view, its entities and the columns of its stages,
  transitions and allow-lists are relations. The transition a KPI names is not checked. The
  lag each stage needs is, by `tests/test_module_registry.py`.
- **Join keys, sources and access.** A relationship's `via` and a handoff's `on` are carried
  as detail and not resolved here. A business rule's `source:` is not read at all, and
  neither is `config/exploration.yaml`.
- **Columns of a view with no fixture.** A declared view has no column list, so names of its
  columns are not checked.
- **Upstream feeds.** A coverage entry's stream outside the views' own dataset has no
  definition in this repo. It is kept as detail.
- **The fields of a coverage entry that is not `live` or `partial`.** They name what is
  missing, which is why the entry is there.
- **Whether a guardrail fires.** It counts as matching when a live view has the column or
  the name it asks for. No query is built to see.
