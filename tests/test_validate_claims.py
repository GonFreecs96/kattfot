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
import re
import shutil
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
    "text, words", [("id: [unclosed\n", "cannot be read as YAML"), ("- a\n", "must be a mapping")]
)
def test_an_unreadable_claim_is_a_problem_not_a_crash(repo, text, words):
    (repo / AREA / "broken.yaml").write_text(text)
    assert_problem(repo, "broken.yaml", words)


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
         "returns rows (order_id)"),
        (None, "must be a SELECT statement"),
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
    ],
)
def test_counting_row_keys_is_fine(repo, sql):
    edit(repo, RECORDED, lambda d: d["evidence"].update(sql=sql))
    assert problems(repo) == []


@pytest.mark.parametrize(
    "change, words",
    [
        ({"artifact": "examples/missing.md"}, "not a file in this repo"),
        ({"artifact": "../outside.md"}, "not a file in this repo"),
        ({"artifact": 7}, "not a file in this repo"),
        ({"artifact": "outputs/run.md"}, "never committed"),
        ({"artifact": SHIPPED}, "carries no manifest"),
        ({"result_sha": "0123456789abcdef"}, "does not match the manifest"),
        ({"result_sha": 1234567890123456}, "quoted 16-character"),
    ],
)
def test_a_receipt_must_be_committed_and_match(repo, change, words):
    (repo.parent / "outside.md").write_text("x")
    (repo / "outputs").mkdir()
    shutil.copy(repo / "examples/query-metric-artifact.md", repo / "outputs/run.md")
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
     "import validate_claims"],
)
def test_nothing_shipped_reads_the_layer(repo, line):
    (repo / "plugins/kattfot/skills/_shared/peek.py").write_text(line + "\n")
    assert_problem(repo, "peek.py", "never shipped")


def test_the_word_knowledge_in_prose_is_not_a_read(repo):
    (repo / "plugins/kattfot/NOTE.md").write_text("Dialect knowledge stays here.\n")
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


@pytest.mark.parametrize("break_it", ["no claims", "bad register"])
def test_a_check_that_could_not_be_done_exits_2(repo, capsys, break_it):
    if break_it == "no claims":
        shutil.rmtree(repo / "knowledge")
    else:
        (repo / GUARDRAILS).write_text("notes: [unclosed\n")
    assert vc.main(["--root", str(repo)]) == 2
    assert "ERROR" in capsys.readouterr().err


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
