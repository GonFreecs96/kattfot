"""The claims layer: `scripts/validate_claims.py` and the claims committed here.

Most tests copy the parts of the repo the validator reads into a temporary root, break
one thing, and assert the problem is named. The unbroken copy is asserted clean first,
so a rule cannot appear to fire because the copy itself was wrong.

The last section re-runs the committed claims' queries against the committed fixtures.
That is a check on this template's own examples, whose data cannot move. The validator
never runs a query, and neither would a deployment's.
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import kattfot_explore
import validate_claims as vc

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_TODAY = "2026-08-17"
AREA = "knowledge/claims/checkout"
SHIPPED = f"{AREA}/unconfirmed_sessions_have_no_order_id.yaml"
CHECKED = f"{AREA}/approved_plus_declined_is_decisioned.yaml"
RECEIPT = f"{AREA}/marketplace_leads_checkout_start.yaml"
RECORDED = f"{AREA}/fraud_failures_never_reach_a_decision.yaml"
WITHDRAWN = f"{AREA}/stale_carts_never_submitted_a_payment.yaml"
EXPIRED = f"{AREA}/returns_only_follow_delivery.yaml"
GUARDRAILS = "plugins/kattfot/config/guardrails.yaml"
COVERAGE = "plugins/kattfot/config/coverage.yaml"


@pytest.fixture
def repo(tmp_path):
    skip = shutil.ignore_patterns("__pycache__", "vendor", ".DS_Store")
    for folder in ("plugins", "knowledge", ".claude-plugin"):
        shutil.copytree(ROOT / folder, tmp_path / folder, ignore=skip)
    (tmp_path / "examples").mkdir()
    shutil.copy(ROOT / "examples/query-metric-artifact.md", tmp_path / "examples")
    sample = tmp_path / "data/kattfot/sample"
    sample.mkdir(parents=True)
    for csv in (ROOT / "data/kattfot/sample").glob("*.csv"):
        with csv.open() as f:
            (sample / csv.name).write_text(f.readline())
    return tmp_path


def edit(root, rel, change):
    """Apply `change` to the parsed file and write it back."""
    path = root / rel
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, width=1000))


def problems(root):
    return vc.validate(root)[1]


def assert_problem(root, *words):
    found = problems(root)
    assert any(all(w in p for w in words) for p in found), found


def day(text):
    return dt.date.fromisoformat(text)


# --- the committed layer ------------------------------------------------------


def test_the_committed_claims_are_valid():
    claims, found = vc.validate(ROOT)
    assert found == []
    assert {c.data["state"] for c in claims} == set(vc.TRANSITIONS), "a state has no example"
    assert {c.data["about"]["kind"] for c in claims} == set(vc.ABOUT_KINDS)
    assert {c.data["evidence"]["kind"] for c in claims} == set(vc.EVIDENCE_SOURCE)


def test_the_copy_the_other_tests_break_starts_clean(repo):
    assert problems(repo) == []


def test_main_prints_the_state_counts(capsys):
    assert vc.main(["--today", FIXTURE_TODAY]) == 0
    assert "OK: 7 claims" in capsys.readouterr().out


# --- files and schema ---------------------------------------------------------


@pytest.mark.parametrize("field", sorted(vc.REQUIRED))
def test_every_required_field_is_required(repo, field):
    edit(repo, CHECKED, lambda d: d.pop(field))
    assert_problem(repo, CHECKED, f"missing {field}")


@pytest.mark.parametrize(
    "field, value, words",
    [
        ("id", "another_id", "same as the file's name"),
        ("area", "browse", "`area` must be the folder's name"),
        ("statement", "Two things are true. Both of them.", "exactly one sentence"),
        ("statement", "No full stop", "exactly one sentence"),
        ("statement", "Long " * 60 + "statement.", "the limit is 240"),
        ("statement", ["a", "list"], "must be a sentence"),
        ("recorded_by", "Jo Example", "role placeholder"),
        ("recorded_by", "NEEDS-OWNER", "role placeholder"),
        ("review_by", "soon", "must be a date"),
        ("review_by", dt.datetime(2026, 9, 1, 0, 0), "must be a date"),
        ("notes", "an extra field", "unexpected notes"),
        ("shipped", {"kind": "guardrail", "id": "x"}, "unexpected shipped"),
        ("withdrawn_because", "It was wrong.", "unexpected withdrawn_because"),
        ("about", "payment_approval_rate", "mapping of `kind` and `id`"),
        ("about", {"kind": "metric", "id": ["a"]}, "mapping of `kind` and `id`"),
        ("about", {"kind": "dashboard", "id": "x"}, "has kind 'dashboard'"),
        ("evidence", "trust me", "needs a `kind`"),
        ("evidence", {"kind": ["query"]}, "needs a `kind`"),
    ],
)
def test_a_malformed_field_is_named(repo, field, value, words):
    edit(repo, CHECKED, lambda d: d.update({field: value}))
    assert_problem(repo, CHECKED, words)


@pytest.mark.parametrize(
    "statement",
    ["Carts in the U.S. market confirm faster.", "Slow methods, e.g. bank transfer, settle late.",
     "Web vs. marketplace conversion differs.", "Some days, e.g. Mondays, start slowly."],
)
def test_an_abbreviation_does_not_end_a_sentence(repo, statement):
    edit(repo, CHECKED, lambda d: d.update(statement=statement))
    assert problems(repo) == []


@pytest.mark.parametrize(
    "statement, one_sentence",
    [
        ("Carts ship to the U.S. They arrive late.", False),
        ("Web converts better vs. App loses always.", False),
        # the stated limit, both ways
        ("Carts in the U.S. Midwest confirm faster.", False),
        ("Carts ship to the U.S. they arrive late.", True),
    ],
)
def test_a_capital_after_an_abbreviation_starts_a_sentence(repo, statement, one_sentence):
    edit(repo, CHECKED, lambda d: d.update(statement=statement))
    found = problems(repo)
    assert any("exactly one sentence" in p for p in found) is not one_sentence, found


def test_an_unregistered_area_is_refused(repo):
    (repo / "knowledge/claims/returns").mkdir()
    target = repo / "knowledge/claims/returns" / Path(CHECKED).name
    (repo / CHECKED).rename(target)
    edit(repo, target.relative_to(repo), lambda d: d.update(area="returns"))
    assert_problem(repo, "a module (browse, checkout)")


def test_an_id_is_unique_across_areas(repo):
    (repo / "knowledge/claims/browse").mkdir()
    shutil.copy(repo / CHECKED, repo / "knowledge/claims/browse")
    assert_problem(repo, "2 claims share this id")


@pytest.mark.parametrize("name", ["stray.yml", "notes.md", "deeper/claim.yaml"])
def test_a_file_the_loader_would_skip_is_a_problem(repo, name):
    path = repo / AREA / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("id: x\n")
    assert_problem(repo, name, "only <area>/<id>.yaml files")


@pytest.mark.parametrize(
    "text, words",
    [("id: [unclosed\n", "cannot be read as YAML"), ("- a\n", "must be a mapping"),
     ("[id]: x\n", "cannot be read as YAML"), ("on: 2026-13-45\n", "cannot be read as YAML")],
)
def test_an_unreadable_claim_is_a_problem_not_a_crash(repo, text, words):
    (repo / AREA / "broken.yaml").write_text(text)
    assert_problem(repo, "broken.yaml", words)


@pytest.mark.parametrize("nested", [False, True])
def test_a_repeated_key_is_refused_not_overwritten(repo, nested):
    path = repo / CHECKED
    text = path.read_text()
    path.write_text(text.replace("  kind: query\n", "  kind: receipt\n  kind: query\n") if nested
                    else "state: shipped\n" + text)
    assert_problem(repo, CHECKED, "repeats the key", "'kind'" if nested else "'state'")


# --- lifecycle ----------------------------------------------------------------


def set_history(data, *states, date=day(FIXTURE_TODAY)):
    data["history"] = [{"state": s, "date": date} for s in states]
    data["state"] = states[-1]


@pytest.mark.parametrize("before", sorted(vc.TRANSITIONS))
@pytest.mark.parametrize("after", sorted(vc.TRANSITIONS))
def test_only_the_listed_moves_are_legal(before, after):
    data = {}
    set_history(data, before, after)
    refused = f"cannot move from {before} to {after}" in vc._check_history(data)
    assert refused == (after not in vc.TRANSITIONS[before])


def test_shipping_needs_a_check_first():
    """The rule the layer exists for, stated apart from the table that implements it."""
    assert [s for s, to in vc.TRANSITIONS.items() if "shipped" in to] == ["checked"]


def test_a_shipped_claim_without_its_result_is_refused(repo):
    edit(repo, SHIPPED, lambda d: [d["evidence"].pop(k) for k in vc.CHECK_FIELDS])
    assert_problem(repo, SHIPPED, "`evidence` must hold exactly", "result_sha")


def test_a_result_on_an_unchecked_claim_is_refused(repo):
    edit(repo, RECORDED, lambda d: d["evidence"].update(result="It holds."))
    assert_problem(repo, RECORDED, "only when, the claim moves to checked")


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda d: d["history"].pop(0), "must start at recorded"),
        (lambda d: d.update(state="recorded"), "`history` ends at checked"),
        (lambda d: d.update(state=["checked"]), "`history` ends at checked"),
        (lambda d: d["history"][1].update(date=day("2026-08-01")), "goes back in time"),
        (lambda d: d["history"][1].update(state="approved"), "`history` must list"),
        (lambda d: d["history"][1].update(state=["checked"]), "`history` must list"),
        (lambda d: d["history"][1].update(by="someone"), "`history` must list"),
        (lambda d: d.update(history=[]), "`history` must list"),
    ],
)
def test_a_history_that_does_not_add_up_is_named(repo, change, words):
    edit(repo, CHECKED, change)
    assert_problem(repo, CHECKED, words)


def test_a_withdrawn_claim_says_why(repo):
    edit(repo, WITHDRAWN, lambda d: d.pop("withdrawn_because"))
    assert_problem(repo, WITHDRAWN, "missing withdrawn_because")


# --- dates and expiry ---------------------------------------------------------


@pytest.mark.parametrize(
    "review_by, ok",
    [("2026-08-17", False), ("2026-08-18", True), ("2027-02-13", True), ("2027-02-14", False)],
)
def test_review_by_is_within_the_window_after_the_last_check(repo, review_by, ok):
    edit(repo, CHECKED, lambda d: d.update(review_by=day(review_by)))
    assert (problems(repo) == []) is ok


def test_checking_again_moves_the_window_without_a_state_change(repo):
    def recheck(d):
        d["evidence"]["checked_on"] = day("2027-02-01")
        d["review_by"] = day("2027-07-01")

    edit(repo, SHIPPED, recheck)
    assert problems(repo) == []


def test_a_check_dated_before_the_move_to_checked_is_refused(repo):
    edit(repo, CHECKED, lambda d: d["evidence"].update(checked_on=day("2026-08-01")))
    assert_problem(repo, CHECKED, "`evidence.checked_on` is before")


def test_a_claim_cannot_ship_after_its_review_date(repo):
    edit(repo, SHIPPED, lambda d: d["history"][2].update(date=day("2027-02-14")))
    assert_problem(repo, SHIPPED, "check it again first")


def test_a_claim_cannot_expire_early(repo):
    edit(repo, EXPIRED, lambda d: d["history"][1].update(date=d["review_by"]))
    assert_problem(repo, EXPIRED, "before its `review_by` date had passed")


def test_expiry_is_reported_and_never_fails_the_run(capsys):
    """Flag only: a date passing must not turn an unrelated pull request red."""
    assert vc.main(["--today", "2027-02-13"]) == 0
    on_the_day = capsys.readouterr().out
    assert vc.main(["--today", "2027-02-14"]) == 0
    day_after = capsys.readouterr().out
    assert on_the_day.count("EXPIRED:") == 1  # the one already marked expired
    for rel in (SHIPPED, CHECKED, RECORDED):
        assert f"EXPIRED: {rel}" in day_after
    assert WITHDRAWN not in day_after  # nothing left to review


# --- what a claim is about ----------------------------------------------------


@pytest.mark.parametrize(
    "kind, missing",
    [
        ("view", "analytics.orders_daily"),
        ("column", "analytics.cart_checkout_session_spine.coupon_code"),
        ("column", "order_id"),
        ("metric", "refund_rate"),
        ("entity", "warehouse"),
    ],
)
def test_the_thing_a_claim_is_about_must_exist(repo, kind, missing):
    edit(repo, CHECKED, lambda d: d.update(about={"kind": kind, "id": missing}))
    assert_problem(repo, CHECKED, missing, "not in this repo")


def test_known_things_covers_both_views_and_all_kinds():
    things = vc.known_things(ROOT)
    assert things["view"] == {
        "analytics.cart_checkout_funnel_weekly", "analytics.cart_checkout_session_spine"}
    assert all(things[kind] for kind in vc.ABOUT_KINDS)


# --- evidence -----------------------------------------------------------------

SPINE = "analytics.cart_checkout_session_spine"


@pytest.mark.parametrize(
    "sql, words",
    [
        (f"DELETE FROM {SPINE}", "must start with SELECT"),
        ("SELECT COUNT(*) AS n FROM analytics.orders_daily", "not a view in this repo"),
        (f"SELECT * FROM {SPINE}", "aggregate instead"),
        (f"SELECT order_id, market FROM {SPINE}", "returns rows (order_id)"),
        (f"SELECT market, ORDER_ID FROM {SPINE}", "returns rows (order_id)"),
        (f"SELECT COUNT(*) AS n FROM {SPINE} WHERE delivered_flag GROUP BY customer_token",
         "returns rows (customer_token)"),
        (f"SELECT COUNT(*) AS n FROM {SPINE} UNION ALL SELECT order_id FROM {SPINE}",
         "one SELECT"),
        (None, "must be a SELECT statement"),
        # a key's value comes back through a function, brackets or a list
        (f"SELECT ARRAY_AGG(order_id) AS x FROM {SPINE}", "returns rows"),
        (f"SELECT STRING_AGG(customer_token) AS x FROM {SPINE}", "returns rows"),
        (f"SELECT MAX(order_id) AS x FROM {SPINE}", "returns rows (order_id)"),
        (f"SELECT UPPER(order_id) AS x, COUNT(*) AS n FROM {SPINE}", "returns rows (order_id)"),
        (f"SELECT (order_id), COUNT(*) AS n FROM {SPINE}", "returns rows (order_id)"),
        (f"SELECT COUNT(*) AS n FROM {SPINE} GROUP BY (customer_token)", "returns rows"),
        (f"SELECT COUNT(*) AS n, (SELECT order_id FROM {SPINE} LIMIT 1) AS x FROM {SPINE}",
         "returns rows (order_id)"),
        # no key, still one row per session
        (f"SELECT market, cart_created_at FROM {SPINE}", "returns rows"),
        (f"SELECT cart_created_at, COUNT(*) OVER () AS n FROM {SPINE}", "returns rows"),
        (f"SELECT ARRAY_AGG(cart_created_at) AS x FROM {SPINE}", "returns rows"),
        (f"SELECT ANY_VALUE(t) AS x FROM {SPINE} t", "returns rows"),
        (f"(SELECT order_id FROM {SPINE})", "returns rows"),
        # a key renamed on the way out of a subquery
        (f"SELECT MAX(x) AS m FROM (SELECT order_id AS x FROM {SPINE})", "renames"),
        (f"SELECT MAX(x) AS m FROM (SELECT order_id x FROM {SPINE})", "renames"),
        (f"SELECT MAX(x) AS m FROM (SELECT UPPER(order_id) AS x FROM {SPINE})", "renames"),
        (f"WITH t (x) AS (SELECT order_id FROM {SPINE}) SELECT MAX(x) AS m FROM t", "renames"),
        (f"SELECT MAX(x) AS m FROM (SELECT market AS x FROM {SPINE} "
         f"UNION ALL SELECT order_id FROM {SPINE})", "one SELECT"),
    ],
)
def test_a_query_that_is_not_an_aggregate_over_known_views_is_refused(repo, sql, words):
    edit(repo, RECORDED, lambda d: d["evidence"].update(sql=sql))
    assert_problem(repo, RECORDED, words)


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT COUNT(DISTINCT customer_token) AS customers FROM {SPINE}",
        f"SELECT market, COUNT(*) AS n FROM {SPINE} WHERE order_id IS NULL GROUP BY market",
        f"SELECT MAX(n) AS most FROM (SELECT customer_token, COUNT(*) AS n FROM {SPINE} "
        "GROUP BY customer_token)",
        f"SELECT COUNT(DISTINCT order_id) AS order_id FROM {SPINE}",
        f"SELECT ROUND(COUNT(order_id) / COUNT(*), 3) AS share FROM {SPINE}",
        f"SELECT COUNTIF(UPPER(order_id) IS NULL) AS n FROM {SPINE}",
        f"SELECT market FROM {SPINE} GROUP BY market HAVING COUNT(order_id) > 10",
        f"WITH t AS (SELECT DISTINCT s.order_id, market FROM {SPINE} s) "
        "SELECT market, COUNT(order_id) AS n FROM t GROUP BY market ORDER BY COUNT(order_id)",
        *(f"SELECT {f} AS x FROM {SPINE}" for f in (
            "STDDEV(1)", "STDDEV_POP(1)", "VARIANCE(1)", "VAR_SAMP(1)", "CORR(1, 1)",
            "LOGICAL_OR(returned_flag)", "LOGICAL_AND(returned_flag)")),
    ],
)
def test_counting_row_keys_is_fine(repo, sql):
    edit(repo, RECORDED, lambda d: d["evidence"].update(sql=sql))
    assert problems(repo) == []


def test_the_stated_limits_of_the_query_check(repo):
    """Pinned so a change to either is a decision. EXTRACT is refused because the shared
    SQL guard reads its FROM as a table, and `kattfot:explore` would refuse it too."""
    year = f"SELECT EXTRACT(YEAR FROM cart_created_at) AS y, COUNT(*) AS n FROM {SPINE} GROUP BY y"
    edit(repo, RECORDED, lambda d: d["evidence"].update(sql=year))
    assert_problem(repo, RECORDED, "reads cart_created_at, not a view")
    fine = f"SELECT cart_created_at, COUNT(*) AS n FROM {SPINE} GROUP BY cart_created_at"
    edit(repo, RECORDED, lambda d: d["evidence"].update(sql=fine))
    assert problems(repo) == []


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT MAX(n) AS m FROM (SELECT ROW_NUMBER() OVER () AS n FROM {SPINE})",
        f"SELECT MAX(n) AS m FROM (SELECT ARRAY_AGG(market) AS n FROM {SPINE})",
        f"SELECT market, COUNT(*) AS n FROM {SPINE} GROUP BY market "
        "QUALIFY RANK() OVER (ORDER BY COUNT(*)) = 1",
        f"SELECT APPROX_QUANTILES(cart_created_at, 4) AS q FROM {SPINE}",
        f"SELECT APPROX_TOP_COUNT(market, 4) AS q FROM {SPINE}",
        f"SELECT o, COUNT(*) AS n FROM {SPINE}, UNNEST([order_id]) AS o GROUP BY o",
        f"SELECT t, COUNT(*) AS n FROM {SPINE} AS t GROUP BY t",
    ],
)
def test_what_the_query_check_is_documented_to_let_through(sql):
    """Not wanted, but said in `knowledge/README.md`: the check is not a SQL parser. If one
    of these starts to be refused, correct the sentence there."""
    assert vc._check_sql(sql, {SPINE}) == []


def test_a_row_key_in_an_approximate_list_is_still_refused():
    found = vc._check_sql(f"SELECT APPROX_TOP_COUNT(order_id, 4) AS q FROM {SPINE}", {SPINE})
    assert "returns rows (order_id)" in found[0]


@pytest.mark.parametrize(
    "change, words",
    [
        ({"artifact": "examples/missing.md"}, "not a file git tracks"),
        ({"artifact": "../outside.md"}, "not a file git tracks"),
        ({"artifact": 7}, "not a file git tracks"),
        ({"artifact": "outputs/run.md"}, "not a file git tracks"),
        ({"artifact": "untracked.md"}, "not a file git tracks"),
        ({"artifact": "examples/../examples/query-metric-artifact.md"}, "not a file git tracks"),
        ({"artifact": SHIPPED}, "carries no manifest"),
        ({"result_sha": "0123456789abcdef"}, "does not match the manifest"),
        ({"result_sha": 1234567890123456}, "quoted 16-character"),
    ],
)
def test_a_receipt_must_be_committed_and_match(repo, change, words):
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    (repo / "outputs").mkdir()
    for name in ("../outside.md", "outputs/run.md", "untracked.md"):
        shutil.copy(repo / "examples/query-metric-artifact.md", repo / name)
    edit(repo, RECEIPT, lambda d: d["evidence"].update(change))
    assert_problem(repo, RECEIPT, words)


# --- content ------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, words",
    [
        ("ask ops@example.com", "an email address"),
        ("ask @someone", "a handle"),
        ("call 555-555-0100", "a phone number"),
        ("call +1 555 555 0100", "a phone number"),
        ("see cs_0057537", "a row key value"),
        ("see ct_244634", "a row key value"),
        ("see ord_0057537", "a row key value"),
        ("at 2026-04-08 19:12:07", "a row-level timestamp"),
        ("she got this wrong", "commentary on a person"),
        ("payments-eng forgot to backfill", "names a role outside"),
        ("joined on customer_email", "personal column under R6 (contact)"),
        ("joined on date_of_birth", "personal column under R6 (date_of_birth)"),
    ],
)
@pytest.mark.parametrize("as_comment", [True, False])
def test_a_claim_holds_no_rows_contacts_or_people(repo, text, words, as_comment):
    """Anywhere in the file: a YAML comment is as public as a field."""
    if as_comment:
        (repo / CHECKED).write_text(f"# {text}\n" + (repo / CHECKED).read_text())
    else:
        edit(repo, CHECKED, lambda d: d.update(statement=f"The rates agree, {text}."))
    assert_problem(repo, CHECKED, words)


def test_a_date_or_a_total_is_not_a_phone_number(repo):
    edit(repo, CHECKED, lambda d: d.update(
        statement="From 2026-04-06 to 2026-08-10 the 22,465 rows total 40,830 by default."))
    assert problems(repo) == []


# --- the way across -----------------------------------------------------------


def note(data, entry_id="order_id_is_null_before_confirmation"):
    return next(n for n in data["notes"] if n["id"] == entry_id)


def test_the_entry_must_exist(repo):
    edit(repo, SHIPPED, lambda d: d["shipped"].update(id="no_such_note"))
    assert_problem(repo, SHIPPED, "no_such_note", "not an entry the plugin serves")


def test_the_entry_must_record_the_claim(repo):
    edit(repo, GUARDRAILS, lambda d: note(d).pop("claim"))
    assert_problem(repo, SHIPPED, "must record `claim: unconfirmed_sessions_have_no_order_id`")


def test_an_entry_cannot_record_a_claim_that_does_not_exist(repo):
    edit(repo, GUARDRAILS, lambda d: d["feed_cutovers"][0].update(claim="made_up"))
    assert_problem(repo, "guardrail uk_market_launch", "'made_up', which does not exist")


def test_an_entry_cannot_record_a_claim_that_has_not_shipped(repo):
    claim_id = Path(CHECKED).stem
    edit(repo, COVERAGE, lambda d: d["coverage"][0].update(claim=claim_id))
    assert_problem(repo, "coverage checkout_funnel_conversion", "is checked and does not name")


def test_two_entries_cannot_record_one_claim(repo):
    claim_id = Path(SHIPPED).stem
    edit(repo, COVERAGE, lambda d: d["coverage"][0].update(claim=claim_id))
    assert_problem(repo, "coverage checkout_funnel_conversion", "does not name this entry")


@pytest.mark.parametrize("section", ["notes", "feed_cutovers"])
def test_a_repeated_entry_id_cannot_hide_a_bad_link(repo, section):
    """The later entry carries the right claim; the first one's must still be seen."""
    entry_id = "order_id_is_null_before_confirmation"
    edit(repo, GUARDRAILS, lambda d: d[section].insert(0, {"id": entry_id, "claim": "made_up"}))
    assert_problem(repo, f"guardrail {entry_id}", "2 entries share this id")


def test_withdrawing_a_shipped_claim_means_changing_its_entry_too(repo):
    def withdraw(d):
        d["history"].append({"state": "withdrawn", "date": day("2026-09-01")})
        d.update(state="withdrawn", withdrawn_because="It stopped holding.")
        d.pop("shipped")

    edit(repo, SHIPPED, withdraw)
    assert_problem(repo, "guardrail order_id_is_null_before_confirmation", "is withdrawn")
    edit(repo, GUARDRAILS, lambda d: d["notes"].remove(note(d)))
    assert problems(repo) == []


@pytest.mark.parametrize("kind", ["coverage", "glossary"])
def test_the_other_two_entry_kinds_link_both_ways(repo, kind):
    claim_id = Path(CHECKED).stem

    def ship(d):
        set_history(d, "recorded", "checked", "shipped")
        d["shipped"] = {"kind": kind, "id": "decisioned"}

    edit(repo, CHECKED, ship)
    assert_problem(repo, CHECKED, "not an entry the plugin serves")
    if kind == "coverage":
        edit(repo, COVERAGE, lambda d: d["coverage"].append(
            {"id": "decisioned", "asks": ["decisions"], "status": "live", "claim": claim_id}))
    else:
        (repo / "plugins/kattfot/glossary").mkdir()
        (repo / "plugins/kattfot/glossary/decisioned.md").write_text(
            f"---\nterm: decisioned\nclaim: {claim_id}\n---\n\nAn answer arrived.\n")
    assert problems(repo) == []


@pytest.mark.parametrize(
    "line",
    ['open("knowledge/claims/checkout/x.yaml")', 'root / "knowledge" / "claims"',
     "import validate_claims", 'here.joinpath("../x/../knowledge").rglob("*.yaml")',
     "open(f'{root}/knowledge')", "cd ../../knowledge && ls", 'cp -r "$ROOT"/knowledge .',
     "dir ..\\..\\knowledge", "ls ../../Knowledge"],
)
def test_nothing_shipped_reads_the_layer(repo, line):
    (repo / "plugins/kattfot/skills/_shared/peek.py").write_text(line + "\n")
    assert_problem(repo, "peek.py", "never shipped")


@pytest.mark.parametrize("manifest", ["plugins/kattfot/.claude-plugin/plugin.json",
                                      ".claude-plugin/marketplace.json"])
def test_a_manifest_cannot_package_the_layer(repo, manifest):
    path = repo / manifest
    data = json.loads(path.read_text())
    (data["plugins"][0] if "plugins" in data else data)["skills"] = ["./skills", "../../knowledge"]
    path.write_text(json.dumps(data))
    assert_problem(repo, Path(manifest).name, "never shipped")


@pytest.mark.parametrize(
    "line",
    ["Dialect knowledge stays here.", "An analyst's knowledge, or the team's knowledge.",
     "Knowledge that is not written down is lost.", "That is the knowledge's owner.",
     "See https://example.com/knowledge-base for more."],
)
def test_the_word_knowledge_in_prose_is_not_a_read(repo, line):
    (repo / "plugins/kattfot/NOTE.md").write_text(line + "\n")
    assert problems(repo) == []


@pytest.mark.parametrize("target", ["knowledge", SHIPPED, "."])
def test_a_link_into_the_layer_would_ship_it(repo, target):
    (repo / "plugins/kattfot/extra").symlink_to(repo / target)
    assert_problem(repo, "plugins/kattfot/extra", "never shipped")


def test_a_plugin_packaged_from_the_repo_root_would_ship_it(repo):
    path = repo / ".claude-plugin/marketplace.json"
    market = json.loads(path.read_text())
    market["plugins"][0]["source"] = "./"
    path.write_text(json.dumps(market))
    assert_problem(repo, "packaged from outside plugins/")


# --- exit codes ---------------------------------------------------------------


def test_a_problem_exits_1(repo, capsys):
    edit(repo, CHECKED, lambda d: d.pop("statement"))
    assert vc.main(["--root", str(repo)]) == 1
    assert "FAIL: 1 problem(s)" in capsys.readouterr().err


MARKET = ".claude-plugin/marketplace.json"
METRIC = "plugins/kattfot/skills/query-metric/metrics/checkout/payment-approval-rate.md"
VIEW_DDL = "plugins/kattfot/skills/query-metric/views/cart_checkout_session_spine.sql"


@pytest.mark.parametrize(
    "rel, content",
    [
        ("knowledge", None),
        (GUARDRAILS, None),
        (GUARDRAILS, b"notes: [unclosed\n"),
        (GUARDRAILS, b"notes: some text\n"),
        (GUARDRAILS, b"notes:\n  - some text\n"),
        (GUARDRAILS, b"notes:\n  - {entity: order}\n"),
        (COVERAGE, b"coverage: {id: x}\n"),
        ("plugins/kattfot/config/modules.yaml", b"modules: checkout\n"),
        ("plugins/kattfot/glossary/cart.md", b"---\nterm: \xff\n---\n"),
        (VIEW_DDL, b"\xff"),
        ("plugins/kattfot/skills/query-metric/entities/order.md", b"---\nentity: [a]\n---\n"),
        ("plugins/kattfot/skills/query-metric/entities/order.md", b"---\n- a\n---\n"),
        (METRIC, b"---\n- a\n---\n"),
        (METRIC, b"---\nname: [unclosed\n---\n"),
        (MARKET, None),
        (MARKET, b"{not json"),
        (MARKET, b"[]"),
        (MARKET, b'{"plugins": ["kattfot"]}'),
        (MARKET, b'{"plugins": [{"name": "kattfot"}]}'),
    ],
)
def test_a_check_that_could_not_be_done_exits_2(repo, capsys, rel, content):
    """Never a traceback: Python exits 1 on one, which reads as "a claim is wrong"."""
    path = repo / rel
    if content is None:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    else:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
    assert vc.main(["--root", str(repo)]) == 2
    assert "ERROR" in capsys.readouterr().err


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="permissions do not stop this user")
@pytest.mark.parametrize("rel", [MARKET, "plugins/kattfot/hooks/hooks.json",
                                 "plugins/kattfot/hooks", "knowledge/claims/browse"])
def test_what_may_not_be_read_exits_2(repo, capsys, rel):
    """A folder counts too: skipping it would pass a scan that did not happen."""
    (repo / "knowledge/claims/browse").mkdir()
    path = repo / rel
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        assert vc.main(["--root", str(repo)]) == 2
    finally:
        path.chmod(mode)
    assert "ERROR" in capsys.readouterr().err


def test_a_symlink_loop_under_plugins_exits_2(repo, capsys):
    (repo / "plugins/one").symlink_to(repo / "plugins/two")
    (repo / "plugins/two").symlink_to(repo / "plugins/one")
    assert vc.main(["--root", str(repo)]) == 2
    assert "cannot be scanned in full" in capsys.readouterr().err


def test_a_dangling_link_elsewhere_is_not_a_problem(repo):
    (repo / "plugins/gone").symlink_to(repo / "nowhere")
    assert problems(repo) == []


# --- the committed examples say what the fixtures say -------------------------


def run_query(sql, capsys, monkeypatch):
    monkeypatch.setenv("KATTFOT_ENGINE", "sqlite")
    monkeypatch.setattr("sys.argv", ["explore", "--question", "a claim's evidence", "--sql", sql])
    code = kattfot_explore.main()
    assert not code
    return json.loads(capsys.readouterr().out)


QUERY_CLAIMS = [c for c in vc.load_claims(ROOT)[0] if c.data["evidence"]["kind"] == "query"]


@pytest.mark.parametrize("claim", QUERY_CLAIMS, ids=lambda c: c.id)
def test_a_committed_query_runs_and_reproduces_its_result(claim, capsys, monkeypatch):
    evidence = claim.data["evidence"]
    out = run_query(evidence["sql"], capsys, monkeypatch)
    if "result" not in evidence:
        return  # not checked yet; that it runs is all there is to say
    assert out["manifest"]["result_sha"] == evidence["result_sha"]
    returned = {v for row in out["rows"] for v in row.values()}
    stated = {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", evidence["result"])}
    assert stated <= returned, f"{claim.id} states a number its query does not return"


def test_the_committed_receipt_shows_what_its_claim_says():
    rows = re.findall(
        r"^\| (\d{4}-\d\d-\d\d) \| (\w+) \| [\d.]+% \| (\d+) \| (\d+) \|$",
        (ROOT / "examples/query-metric-artifact.md").read_text(), re.MULTILINE)
    rates = {}
    for week, channel, numerator, denominator in rows:
        rates.setdefault(week, {})[channel] = int(numerator) / int(denominator)
    assert (len(rates), min(rates), max(rates)) == (16, "2026-04-27", "2026-08-10")
    assert {max(r, key=r.get) for r in rates.values()} == {"marketplace"}
    assert {len(r) for r in rates.values()} == {4}
