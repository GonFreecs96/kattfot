"""The connected index (`scripts/build_index.py`) and its cross-reference check
(`scripts/check_index.py`).

The seeded bugs each break one thing in a copy of the repo and assert that the check names
it. The unbroken copy is asserted clean first. Counts are worked out here from the
definition files, by reading them again, and never written down.
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
import yaml

import build_index as bi
import check_index as ci
import kattfot_query

ROOT = Path(__file__).resolve().parents[1]
CONFIG = "plugins/kattfot/config"
QUERY_METRIC = "plugins/kattfot/skills/query-metric"
COVERAGE = f"{CONFIG}/coverage.yaml"
FUNNELS = f"{CONFIG}/funnels.yaml"
GUARDRAILS = f"{CONFIG}/guardrails.yaml"
MODULES = f"{CONFIG}/modules.yaml"
CHECKOUT_SPEC = f"{CONFIG}/checkout-funnel-spec.yaml"
BROWSE_SPEC = f"{CONFIG}/browse-funnel-spec.yaml"
METRIC = f"{QUERY_METRIC}/metrics/checkout/payment-approval-rate.md"
ENTITY = f"{QUERY_METRIC}/entities/payment.md"
CUSTOMER = f"{QUERY_METRIC}/entities/customer.md"
CLAIM = "knowledge/claims/checkout/approved_plus_declined_is_decisioned.yaml"
RECEIPT = "knowledge/claims/checkout/marketplace_leads_checkout_start.yaml"
SHIPPED = "knowledge/claims/checkout/unconfirmed_sessions_have_no_order_id.yaml"

INDEX = bi.compile_index(ROOT)
BY_ID = {c["id"]: c for c in INDEX["concepts"]}


def frontmatter(path):
    match = kattfot_query.FRONTMATTER_RE.match(path.read_text())
    return yaml.safe_load(match.group(1)) if match else {}


def edit(root, rel, change):
    """Apply `change` to a YAML file, or to a markdown file's frontmatter."""
    path = root / rel
    if path.suffix == ".md":
        data = frontmatter(path)
        change(data)
        path.write_text(f"---\n{yaml.safe_dump(data, sort_keys=False)}---\n\nBody.\n")
    else:
        data = yaml.safe_load(path.read_text())
        change(data)
        path.write_text(yaml.safe_dump(data, sort_keys=False))


def know_every_column(root):
    """Give a view that has no fixture yet a header, so that no column name is unknown."""
    for view in bi.vc.view_ddl(root):
        fixture = root / "data/kattfot/sample" / f"{view.rpartition('.')[2]}.csv"
        if not fixture.exists():
            fixture.write_text("cohort_week\n")


def edges(kind, source=None):
    return {r["to"] for r in INDEX["relations"]
            if r["type"] == kind and source in (None, r["from"])}


# --- the committed repo -------------------------------------------------------


def test_every_name_in_the_repo_resolves_and_nothing_is_orphaned():
    assert ci.dangling(INDEX) == []
    assert ci.orphans(INDEX)[0] == []


def test_the_copy_the_seeded_bugs_break_starts_clean(repo):
    """And gives the same bytes from another folder: no absolute path gets in."""
    assert bi.to_bytes(bi.compile_index(repo)) == bi.to_bytes(INDEX)


def test_the_build_is_deterministic(tmp_path):
    """Two processes, because the order of a set of strings only changes between them."""
    built = []
    for seed in ("1", "2"):
        out = tmp_path / f"{seed}.json"
        subprocess.run([sys.executable, str(ROOT / "scripts/build_index.py"), "--out", str(out)],
                       check=True, capture_output=True, env={**os.environ, "PYTHONHASHSEED": seed})
        built.append(out.read_bytes())
    assert built[0] == built[1] == bi.to_bytes(INDEX)


def test_every_definition_file_is_a_concept():
    globs = {
        "knowledge/claims": "*/*.yaml",
        CONFIG: "*-funnel-spec.yaml",
        f"{QUERY_METRIC}/views": "*.sql",
        "plugins/kattfot/glossary": "*.md",
    }
    files = {p for folder, pattern in globs.items() for p in (ROOT / folder).glob(pattern)}
    files |= {ROOT / rel for rel in (MODULES, FUNNELS, GUARDRAILS, COVERAGE)}
    for folder, key in (("metrics", "name"), ("entities", "entity")):
        files |= {p for p in (ROOT / QUERY_METRIC / folder).rglob("*.md") if frontmatter(p).get(key)}
    files |= set((ROOT / QUERY_METRIC / "metrics").rglob("LINEAGE.md"))
    defined_in = {rel for c in INDEX["concepts"] for rel in c["defined_in"]}
    assert {p.relative_to(ROOT).as_posix() for p in files} == defined_in


def test_the_counts_by_type_are_the_files_counts():
    def config(rel):
        return yaml.safe_load((ROOT / rel).read_text())

    entities = [fm for p in (ROOT / QUERY_METRIC / "entities").glob("*.md")
                if (fm := frontmatter(p)).get("entity")]
    lineage = "".join(p.read_text() for p in (ROOT / QUERY_METRIC).rglob("LINEAGE.md"))
    rules = set(re.findall(r"^### `(.+)`$", lineage, re.MULTILINE))
    rules |= {rule["id"] for fm in entities for rule in fm.get("business_rules", [])}
    headers = [p.read_text().split("\n", 1)[0].split(",")
               for p in (ROOT / "data/kattfot/sample").glob("*.csv")]
    modules = config(MODULES)["modules"]
    spines = [s for m in modules.values() for s in m["spines"].values()]
    guardrails = config(GUARDRAILS)
    expected = {
        "business_rule": len(rules),
        "claim": len(list((ROOT / "knowledge/claims").glob("*/*.yaml"))),
        "column": sum(map(len, headers)),
        "coverage_entry": len(config(COVERAGE)["coverage"]),
        "entity": len(entities),
        "funnel": len(config(FUNNELS)),
        "funnel_spec": len({s["spec"] for s in spines}),
        "guardrail": len(guardrails["feed_cutovers"]) + len(guardrails["notes"]),
        "metric": len(kattfot_query.available_metric_names(ROOT / QUERY_METRIC / "metrics")),
        "module": len(modules),
        "spine": len(spines),
        # a view per DDL file, and one per spine that is only declared
        "view": len(list((ROOT / QUERY_METRIC / "views").glob("*.sql")))
        + sum(s["status"] == "declared" for s in spines),
    }
    assert Counter(c["type"] for c in INDEX["concepts"]) == expected
    assert set(expected) | {"glossary_term"} == set(bi.CONCEPTS)  # no term is authored yet


def test_every_relation_type_has_an_example_in_the_repo():
    assert {r["type"] for r in INDEX["relations"]} == set(bi.RELATIONS)


@pytest.mark.parametrize(
    "kind, source, target",
    [
        ("measures", "metric:payment_approval_rate", "entity:payment"),
        ("reads", "metric:payment_approval_rate", "view:analytics.cart_checkout_funnel_weekly"),
        ("primary_entity", "spine:browse/session", "entity:browse_session"),
        ("hands_off_to", "spine:browse/session", "spine:checkout/session"),
        ("applies_to", "guardrail:weekly_aggregate_is_a_narrower_interface",
         "view:analytics.cart_checkout_funnel_weekly"),
        ("points_to", "coverage_entry:checkout_funnel_conversion", "metric:payment_approval_rate"),
        ("shipped_as", f"claim:{Path(SHIPPED).stem}",
         "guardrail:order_id_is_null_before_confirmation"),
        ("came_from", "guardrail:order_id_is_null_before_confirmation",
         f"claim:{Path(SHIPPED).stem}"),
    ],
)
def test_a_relation_says_what_its_file_says(kind, source, target):
    assert target in edges(kind, source)


def test_a_view_only_a_declared_spine_names_is_marked_declared():
    status = {c["name"]: c["status"] for c in INDEX["concepts"] if c["type"] == "view"}
    assert status["analytics.browse_session_spine"] == "declared"
    assert status["analytics.cart_checkout_session_spine"] == "live"


def test_what_is_unused_and_says_so_is_still_listed():
    entities = [frontmatter(p) for p in (ROOT / QUERY_METRIC / "entities").glob("*.md")]
    notes = yaml.safe_load((ROOT / GUARDRAILS).read_text())["notes"]
    expected = {f"entity:{e['entity']} (metric_backed: false)" for e in entities
                if e.get("metric_backed") is False}
    expected |= {f"guardrail:{n['id']} (reference-only)" for n in notes
                 if not {"applies_to_views", "applies_to_columns"} & set(n)}
    assert expected and set(ci.orphans(INDEX)[1]) == expected


# --- claims stay in the repo --------------------------------------------------


def test_the_index_holds_no_claim_text():
    text = bi.to_bytes(INDEX).decode()
    for path in (ROOT / "knowledge/claims").glob("*/*.yaml"):
        claim = yaml.safe_load(path.read_text())
        assert claim["statement"][:40] not in text
        assert claim["evidence"].get("result", "no result yet") not in text


def test_the_default_output_is_git_ignored():
    subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", bi.DEFAULT_OUT], check=True)


# --- seeded bugs: dangling relations ------------------------------------------

#: relation type -> (file, change, the end that nothing defines). A key with a second word
#: is another place the same relation type is stated.
DANGLING = {
    "about": (CLAIM, lambda d: d["about"].update(id="refund_rate"), "metric:refund_rate"),
    "about column": (CLAIM, lambda d: d.update(about={"kind": "column", "id": "analytics.x.y"}),
                     "column:analytics.x.y"),
    "anchored_to": (GUARDRAILS, lambda d: d["notes"][0].update(entity="warehouse"),
                    "entity:warehouse"),
    "anchored_to dimension": (ENTITY, lambda d: d["dimensions"][0].update(anchor=["warehouse"]),
                              "entity:warehouse"),
    "applies_to": (GUARDRAILS, lambda d: d["notes"][0].update(applies_to_columns=["coupon_code"]),
                   "column:*.coupon_code"),
    "applies_to view": (GUARDRAILS, lambda d: d["notes"][0].update(applies_to_views=["orders"]),
                        "view:orders"),
    "backs": (ENTITY, lambda d: d["relationships"][0].update(backs=["refund_rate"]),
              "metric:refund_rate"),
    "came_from": (GUARDRAILS, lambda d: d["notes"][0].update(claim="made_up"), "claim:made_up"),
    "came_from coverage": (COVERAGE, lambda d: d["coverage"][0].update(claim="made_up"),
                           "claim:made_up"),
    "end_to_end": (FUNNELS, lambda d: d["checkout"].update(end_to_end="refund_rate"),
                   "metric:refund_rate"),
    "follows_rule": (METRIC, lambda d: d["business_rules"].append("made_up"),
                     "business_rule:made_up"),
    "hands_off_to": (MODULES, lambda d: d["modules"]["browse"]["spines"]["session"]["handoff"]
                     .update(to="checkout/order"), "spine:checkout/order"),
    "has_stage": (FUNNELS, lambda d: d["checkout"]["stages"].append("refund_rate"),
                  "metric:refund_rate"),
    "in_module": (METRIC, lambda d: d.update(module="returns"), "module:returns"),
    "in_module entity": (ENTITY, lambda d: d.update(module="returns"), "module:returns"),
    "in_module claim": (CLAIM, lambda d: d.update(area="returns"), "module:returns"),
    "measures": (METRIC, lambda d: d.update(entity="warehouse"), "entity:warehouse"),
    "points_to": (COVERAGE, lambda d: d["coverage"][0]["metrics"].append("refund_rate"),
                  "metric:refund_rate"),
    "primary_entity": (MODULES, lambda d: d["modules"]["checkout"]["spines"]["session"]
                       .update(primary_entity="cart"), "entity:cart"),
    "primary_entity spec": (CHECKOUT_SPEC, lambda d: d.update(primary_entity="cart"),
                            "entity:cart"),
    "reads": (METRIC, lambda d: d.update(source_view="analytics.orders"), "view:analytics.orders"),
    "reads entity": (ENTITY, lambda d: d.update(source_views=["analytics.orders"]),
                     "view:analytics.orders"),
    "reads spec": (CHECKOUT_SPEC, lambda d: d.update(source_view="analytics.orders"),
                   "view:analytics.orders"),
    "reads coverage": (COVERAGE, lambda d: d["coverage"][0].update(streams=["analytics.orders"]),
                       "view:analytics.orders"),
    "reads_column": (METRIC, lambda d: d.update(numerator_column="payments_ok"),
                     "column:analytics.cart_checkout_funnel_weekly.payments_ok"),
    "reads_column entity": (ENTITY, lambda d: d["keys"].update(primary="payment_key"),
                            "column:analytics.cart_checkout_session_spine.payment_key"),
    "reads_column spec": (CHECKOUT_SPEC, lambda d: d["stages"][0].update(flag="opened_flag"),
                          "column:analytics.cart_checkout_session_spine.opened_flag"),
    "reads_column coverage": (COVERAGE, lambda d: d["coverage"][1]["fields"].append("packed_at"),
                              "column:analytics.cart_checkout_session_spine.packed_at"),
    "reads_column maturity": (CHECKOUT_SPEC, lambda d: d.update(maturity_flag="nope"),
                              "column:analytics.cart_checkout_session_spine.nope"),
    # a known view with no dataset, or in the wrong one, is not an upstream feed
    **{f"reads {stream}": (COVERAGE, lambda d, stream=stream: d["coverage"].append(
        {"id": "new", "asks": ["new"], "status": "live", "fields": ["nope"], "streams": [stream]}),
        f"view:{stream}")
       for stream in ("cart_checkout_session_spine", "analytcs.cart_checkout_session_spine",
                      "warehouse.analytics.Cart_Checkout_Session_Spine")},
    "relates_to": (ENTITY, lambda d: d["relationships"][0].update(to="warehouse"),
                   "entity:warehouse"),
    "relates_to spec": (CHECKOUT_SPEC, lambda d: d["relationships"][0].update({"from": "cart"}),
                        "entity:cart"),
    "shipped_as": (SHIPPED, lambda d: d["shipped"].update(id="made_up"), "guardrail:made_up"),
    "specified_by": (MODULES, lambda d: d["modules"]["checkout"]["spines"]["session"]
                     .update(spec="cart-funnel-spec.yaml"), "funnel_spec:cart-funnel-spec.yaml"),
    # the right file under a name that is not quite its own
    **{f"specified_by {spec}": (MODULES, lambda d, spec=spec: d["modules"]["checkout"]["spines"][
        "session"].update(spec=spec), f"funnel_spec:{spec}")
       for spec in ("checkout-funnel-spec.yml", "checkout-funnel-spec",
                    "specs/checkout-funnel-spec.yaml", "./checkout-funnel-spec.yaml")},
    "touches": (METRIC, lambda d: d["relationships"].append("warehouse"), "entity:warehouse"),
    "touches spec": (CHECKOUT_SPEC, lambda d: d["entities"].append("warehouse"),
                     "entity:warehouse"),
}


@pytest.mark.parametrize("case", sorted(DANGLING))
def test_a_dangling_relation_is_named_with_its_file(repo, capsys, case):
    rel, change, missing = DANGLING[case]
    know_every_column(repo)
    edit(repo, rel, change)
    index = bi.compile_index(repo)
    lines = [p for p in ci.dangling(index) if f"names {missing}, which nothing defines" in p]
    assert lines and all(line.startswith(f"{rel}: ") for line in lines), ci.dangling(index)
    kinds = {r["type"] for r in index["relations"] if missing in (r["from"], r["to"])}
    assert case.split()[0] in kinds
    assert ci.main(["--root", str(repo)]) == 1
    assert "DANGLING: " in capsys.readouterr().out


def test_every_relation_type_that_can_dangle_has_a_seeded_bug():
    """The other two are made from the file that also makes the concept they point to."""
    assert {case.split()[0] for case in DANGLING} == set(bi.RELATIONS) - {"column_of", "defines"}


@pytest.mark.parametrize("rel, name", [
    (METRIC, "metric:payment_approval_rate"),
    (ENTITY, "entity:payment"),
    (f"{QUERY_METRIC}/views/cart_checkout_funnel_weekly.sql",
     "view:analytics.cart_checkout_funnel_weekly"),
    (SHIPPED, f"claim:{Path(SHIPPED).stem}"),
])
def test_deleting_a_definition_others_name_is_caught(repo, rel, name):
    (repo / rel).unlink()
    assert any(f"names {name}, which nothing defines" in p
               for p in ci.dangling(bi.compile_index(repo)))


def test_a_live_definition_cannot_read_a_view_that_is_only_declared(repo):
    declared = "analytics.browse_session_spine"
    edit(repo, METRIC, lambda d: d.update(source_view=declared))
    found = ci.dangling(bi.compile_index(repo))
    assert any(METRIC in p and f"view:{declared}, which is declared" in p for p in found), found


@pytest.mark.parametrize("order", [("live", "declared"), ("declared", "live")])
def test_a_spec_two_spines_share_is_live_when_either_is(repo, order):
    def share(d):
        spines = d["modules"]["browse"]["spines"]
        session = spines.pop("session")
        for status in order:
            spines[status] = {**session, "status": status, "default": status == "live"}

    edit(repo, MODULES, share)
    found = ci.dangling(bi.compile_index(repo))
    assert any(p.startswith(BROWSE_SPEC) and "view:analytics.browse_session_spine" in p
               for p in found), found


def test_an_upstream_feed_is_kept_as_detail_and_not_checked(repo):
    edit(repo, COVERAGE, lambda d: d["coverage"][0].update(streams=["raw_shop.returns"]))
    index = bi.compile_index(repo)
    assert ci.dangling(index) == []
    entry = next(c for c in index["concepts"]
                 if c["id"] == "coverage_entry:checkout_funnel_conversion")
    assert entry["detail"]["streams"] == ["raw_shop.returns"]


@pytest.mark.parametrize("dataset, feed", [
    ("raw_carrier_feed", True), ("staging", True), ("raw_analytics", True),
    ("analytcs", False), ("anayltics", False), ("Analytics", False), ("analytic", False),
])
def test_an_upstream_feed_may_share_a_views_table_name(repo, dataset, feed):
    """Only a near miss of the views' own dataset is taken for a typing mistake."""
    (repo / QUERY_METRIC / "views/scan_events.sql").write_text(
        "CREATE OR REPLACE VIEW `project.analytics.scan_events` AS SELECT 1\n")
    stream = f"{dataset}.scan_events"
    edit(repo, COVERAGE, lambda d: d["coverage"][0].update(streams=[stream]))
    found = ci.dangling(bi.compile_index(repo))
    assert (found == []) is feed, found
    assert feed or f"view:{stream}, which nothing defines" in found[0]


NEW_VIEW = "analytics.returns_weekly"


@pytest.fixture
def view_without_fixture(repo):
    """Where `docs/adding-a-module.md` leaves a contributor between its steps 4 and 6."""
    (repo / QUERY_METRIC / "views/returns_weekly.sql").write_text(
        f"CREATE OR REPLACE VIEW `project.{NEW_VIEW}` AS SELECT 1\n")
    return repo


@pytest.mark.parametrize(
    "rel, change",
    [
        (METRIC, lambda d: d.update(source_view=NEW_VIEW)),
        (ENTITY, lambda d: d.update(source_views=[NEW_VIEW])),
        (GUARDRAILS, lambda d: d["notes"][0].update(applies_to_columns=["returns_opened"])),
        (COVERAGE, lambda d: d["coverage"][0].update(streams=[NEW_VIEW], fields=["returns_opened"])),
        (CLAIM, lambda d: d.update(about={"kind": "column", "id": f"{NEW_VIEW}.returns_opened"})),
    ],
)
def test_columns_of_a_view_with_no_fixture_are_unknown_not_missing(
    view_without_fixture, capsys, rel, change
):
    edit(view_without_fixture, rel, change)
    assert ci.main(["--root", str(view_without_fixture)]) == 0
    assert f"not checked: names of columns of view:{NEW_VIEW}" in capsys.readouterr().out


def test_the_seeded_bugs_do_not_need_every_view_to_have_a_fixture(view_without_fixture, capsys):
    test_a_dangling_relation_is_named_with_its_file(view_without_fixture, capsys, "applies_to")


def test_a_known_column_is_still_checked_beside_a_view_with_no_fixture(view_without_fixture):
    edit(view_without_fixture, METRIC, lambda d: d.update(numerator_column="payments_ok"))
    assert len(ci.dangling(bi.compile_index(view_without_fixture))) == 1


def test_the_fields_of_an_entry_that_is_not_queryable_are_not_held_against_a_view(repo):
    """`flag_gated`, `blocked` and the like name what is not there yet; that is their point."""
    edit(repo, COVERAGE, lambda d: next(
        e for e in d["coverage"] if e["id"] == "wallet_provider_breakdown").update(status="partial"))
    assert any("wallet_provider" in p for p in ci.dangling(bi.compile_index(repo)))
    assert not any("wallet_provider" in t for t in edges("reads_column"))


# --- seeded bugs: orphans -----------------------------------------------------


def unscoped(d):
    d["notes"][0]["applies_to_columns"] = []


def on_a_declared_view(d):
    d["notes"][0].pop("applies_to_columns")
    d["notes"][0]["applies_to_views"] = ["browse_session_spine"]


@pytest.mark.parametrize(
    "rel, change, words",
    [
        (CUSTOMER, lambda d: d.update(metric_backed=True), "entity:customer is used by no metric"),
        (CUSTOMER, lambda d: d.pop("metric_backed"), "entity:customer is used by no metric"),
        (GUARDRAILS, unscoped, "can match nothing"),
        (GUARDRAILS, on_a_declared_view, "can match nothing"),
        (MODULES, lambda d: d["modules"].pop("browse"),
         "funnel_spec:browse-funnel-spec.yaml is named by no spine"),
    ],
)
def test_an_orphan_is_reported_and_fails(repo, capsys, rel, change, words):
    edit(repo, rel, change)
    assert ci.main(["--root", str(repo)]) == 1
    assert any(line.startswith("ORPHAN: ") and words in line
               for line in capsys.readouterr().out.splitlines())


#: What `docs/connected-index.md` says is not read: each may name anything at all.
NOT_READ = {
    "`legacy_exclude_column`": (CHECKOUT_SPEC, lambda d: d.update(legacy_exclude_column="nope")),
    "`settle_column`": (CHECKOUT_SPEC, lambda d: d["stages"][4].update(settle_column="nope")),
    "`string_cast`": (CHECKOUT_SPEC, lambda d: d.update(string_cast=["nope"])),
    "`pulse.by`": (CHECKOUT_SPEC, lambda d: d["pulse"].update(by="nope")),
    "`nowcast.stages`": (CHECKOUT_SPEC, lambda d: d["nowcast"].update(stages=["nope"])),
    "`nowcast.default_stage`": (CHECKOUT_SPEC, lambda d: d["nowcast"].update(default_stage="nope")),
    "`lag_days_overrides`": (CHECKOUT_SPEC, lambda d: d["stage_maturity"]["lag_days_overrides"][
        "payment_decisioned"].update(by="nope")),
    "`maturity_stage`": (CHECKOUT_SPEC, lambda d: d["stages"][0].update(maturity_stage="nope")),
    "`maturity_stage` of a transition": (
        CHECKOUT_SPEC, lambda d: d["transitions"][0].update(maturity_stage="nope")),
    "`maturity_stage` of a metric": (METRIC, lambda d: d.update(maturity_stage="nope")),
    "`kpis`": (CHECKOUT_SPEC, lambda d: d["kpis"][0].update(transition="nope")),
    "`lag_days`": (CHECKOUT_SPEC, lambda d: d["stage_maturity"]["lag_days"].update(nope=1)),
    "`lag_days_overrides` stage": (
        CHECKOUT_SPEC, lambda d: d["stage_maturity"]["lag_days_overrides"].update(nope={})),
    "`scoping_doc`": (MODULES, lambda d: d["modules"]["checkout"].update(scoping_doc="nope")),
    "`evidence.sql`": (CLAIM, lambda d: d["evidence"].update(sql="SELECT 1 FROM nope")),
    "`evidence.artifact`": (RECEIPT, lambda d: d["evidence"].update(artifact="nope")),
    "`time_column`": (METRIC, lambda d: d.update(time_column="nope")),
    "`skills`": (MODULES, lambda d: d["modules"]["checkout"]["spines"]["session"].update(
        skills=["nope"])),
    "`excluded`": (MODULES, lambda d: d["modules"]["checkout"]["spines"]["session"].update(
        excluded={"nope": "no reason"})),
    "`source`": (ENTITY, lambda d: d["business_rules"][0].update(source="nope")),
}


@pytest.mark.parametrize("field", sorted(NOT_READ))
def test_a_field_documented_as_not_read_is_not_read(repo, field):
    """Pinned so that reading one is a decision, and the page is corrected with it."""
    rel, change = NOT_READ[field]
    edit(repo, rel, change)
    assert bi.to_bytes(bi.compile_index(repo)) == bi.to_bytes(INDEX)
    assert re.match("`[^`]+`", field).group() in (ROOT / "docs/connected-index.md").read_text()


def test_an_entity_only_a_backs_edge_names_is_still_an_orphan(repo):
    """The entity says it carries the metric; no metric says so. That is not use."""
    def claim_a_metric(d):
        d.update(metric_backed=True)
        d["relationships"][0]["backs"] = ["payment_approval_rate"]

    edit(repo, CUSTOMER, claim_a_metric)
    assert any("entity:customer" in p for p in ci.orphans(bi.compile_index(repo))[0])


# --- validation ---------------------------------------------------------------


def duplicate(d):
    d["coverage"].append(dict(d["coverage"][0]))


@pytest.mark.parametrize(
    "rel, change, words",
    [
        (METRIC, lambda d: d.pop("entity"), "`entity` must be text"),
        (METRIC, lambda d: d.update(name=["a"]), "is not text"),
        (ENTITY, lambda d: d.update(entity=["a"]), "is not text"),
        (METRIC, lambda d: d.update(relationships="order"), "`relationships` must be a list"),
        (METRIC, lambda d: d.update(name="cart_to_stale_rate"), "is defined twice"),
        (ENTITY, lambda d: d.update(status="maybe"), "`status` must be one of"),
        (ENTITY, lambda d: d.update(metric_backed="yes"), "`metric_backed` must be true or false"),
        (ENTITY, lambda d: d["relationships"][1].pop("kind"), "`relationships[1].kind` must be"),
        (ENTITY, lambda d: d.update(keys=["a"]), "`keys` must be a mapping"),
        (MODULES, lambda d: d["modules"]["checkout"]["spines"]["session"].pop("spec"),
         "session.spec` must be text"),
        # a bare `on:` is the boolean True in YAML 1.1
        (MODULES, lambda d: d["modules"]["browse"]["spines"]["session"]["handoff"].update(
            {True: d["modules"]["browse"]["spines"]["session"]["handoff"].pop("on")}),
         "handoff.on` must be text"),
        (CHECKOUT_SPEC, lambda d: d["transitions"][0].pop("to"), "`transitions[0].to` must be"),
        (FUNNELS, lambda d: d["checkout"].pop("end_to_end"), "end_to_end` must be text"),
        (GUARDRAILS, lambda d: d["notes"][0].pop("entity"), "entity` must be text"),
        (GUARDRAILS, lambda d: d["notes"][0].update(claim=["a"]), "claim` must be text"),
        (COVERAGE, lambda d: d["coverage"][0].update(status="soon"), "status` must be one of"),
        (COVERAGE, duplicate, "entries share this id"),
        (METRIC, lambda d: d.pop("name"), "has frontmatter and no `name`"),
        (ENTITY, lambda d: d.update(entity=None), "has frontmatter and no `entity`"),
        *((GUARDRAILS, lambda d, v=v: d["feed_cutovers"][0].update(date=v),
           "`feed_cutovers[0].date` must be a date with no time")
          for v in (dt.datetime(2025, 8, 4, 10), "2025-08-04 10:00", "2025-08-04T10:00", "soon",
                    20250804, None)),
        (GUARDRAILS, lambda d: d["feed_cutovers"][0].pop("date"),
         "`feed_cutovers[0].date` must be a date with no time"),
        (GUARDRAILS, lambda d: d["notes"][0].update(
            applies_to_column=d["notes"][0].pop("applies_to_columns")),
         "`notes[0]` has no field applies_to_column"),
        (GUARDRAILS, lambda d: d["feed_cutovers"][0].update(applies_to_views=["x"]),
         "`feed_cutovers[0]` has no field applies_to_views"),
        (MODULES, lambda d: d["modules"].update({7: {"label": "x"}}), "`modules` has the key 7"),
        *((METRIC, lambda d, v=v: d.update(relationships=v), "`relationships` must be a list")
          for v in (False, 0, {}, "")),
        (ENTITY, lambda d: d.update(relationships={}), "`relationships` must be a list"),
        (ENTITY, lambda d: d.update(keys=[]), "`keys` must be a mapping"),
        (COVERAGE, lambda d: d["coverage"][0].update(metrics=""), "metrics` must be a list"),
        (CLAIM, lambda d: d.update(state="done"), "`state` must be one of"),
        (CLAIM, lambda d: d.update(about="a metric"), "`about` must be a mapping"),
    ],
)
def test_a_definition_of_the_wrong_shape_stops_the_build(repo, capsys, rel, change, words):
    edit(repo, rel, change)
    assert bi.main(["--root", str(repo)]) == 2
    err = capsys.readouterr().err
    assert words in err and "No index was written" in err
    assert not (repo / bi.DEFAULT_OUT).exists()
    assert ci.main(["--root", str(repo)]) == 2


@pytest.mark.parametrize("rel", [METRIC, COVERAGE, CLAIM,
                                 f"{QUERY_METRIC}/metrics/checkout/LINEAGE.md",
                                 f"{QUERY_METRIC}/views/cart_checkout_funnel_weekly.sql"])
def test_an_unreadable_definition_stops_the_build(repo, capsys, rel):
    (repo / rel).write_bytes(b"---\nname: \xff\n---\n")
    assert bi.main(["--root", str(repo)]) == 2
    assert "ERROR" in capsys.readouterr().err


@pytest.mark.parametrize("claim, code", [
    ("[a]", 2), ("5", 2), ("''", 2), ("false", 2), ("", 0), (Path(CLAIM).stem, 0)])
def test_a_glossary_terms_claim_is_text_or_absent(repo, capsys, claim, code):
    (repo / "plugins/kattfot/glossary").mkdir(exist_ok=True)
    (repo / "plugins/kattfot/glossary/decisioned.md").write_text(
        f"---\nterm: decisioned\nclaim: {claim}\n---\n\nAn answer arrived.\n")
    assert bi.main(["--root", str(repo)]) == code
    assert ("decisioned.md: `claim` must be text" in capsys.readouterr().err) is (code == 2)


def test_a_quoted_cutover_date_is_a_date(repo):
    edit(repo, GUARDRAILS, lambda d: d["feed_cutovers"][0].update(date="2025-08-04"))
    assert bi.to_bytes(bi.compile_index(repo)) == bi.to_bytes(INDEX)


@pytest.mark.parametrize("text", ["---\nname: x\n", "\ufeff---\nname: x\n---\n\nBody.\n",
                                  "\n---\nname: x\n---\n\nBody.\n"])
def test_frontmatter_the_plugin_cannot_see_stops_the_build(repo, text):
    """Never closed, or not at the very top: the plugin would skip the file without a word."""
    (repo / QUERY_METRIC / "metrics/checkout/new-rate.md").write_text(text, encoding="utf-8")
    assert bi.main(["--root", str(repo)]) == 2


@pytest.mark.parametrize("name, text", [
    ("README.md", "---\ntitle: About these metrics\n---\n\nProse.\n"),
    ("LINEAGE.md", "---\nowner: analytics-owner\n---\n\nProse.\n"),
    ("notes.md", "# Notes\n\nProse, and a rule below it.\n\n---\n"),
])
def test_documentation_beside_the_definitions_is_not_one(repo, name, text):
    (repo / QUERY_METRIC / "metrics/not-a-module").mkdir()  # so no real file is replaced
    for folder in ("metrics/not-a-module", "entities"):
        (repo / QUERY_METRIC / folder / name).write_text(text)
    assert bi.to_bytes(bi.compile_index(repo)) == bi.to_bytes(INDEX)


def test_a_view_created_in_two_files_stops_the_build(repo, capsys):
    views = repo / QUERY_METRIC / "views"
    shutil.copy(views / "cart_checkout_funnel_weekly.sql", views / "another.sql")
    assert bi.main(["--root", str(repo)]) == 2
    err = capsys.readouterr().err
    assert "another.sql" in err and "cart_checkout_funnel_weekly.sql" in err


def test_a_missing_folder_of_definitions_stops_the_build(repo):
    """Not an index with no entities in it."""
    shutil.rmtree(repo / QUERY_METRIC / "entities")
    assert bi.main(["--root", str(repo)]) == 2


# --- the command line ---------------------------------------------------------


def test_a_built_index_can_be_checked_from_its_file(repo, capsys):
    assert bi.main(["--root", str(repo)]) == 0
    built = repo / bi.DEFAULT_OUT
    assert built.read_bytes() == bi.to_bytes(INDEX)
    assert ci.main([str(built)]) == 0
    assert f"OK: {len(INDEX['relations'])} relations" in capsys.readouterr().out


def test_an_output_path_that_cannot_be_written_exits_2(tmp_path, capsys):
    (tmp_path / "file").write_text("")
    for out in (tmp_path, tmp_path / "file/index.json"):
        assert bi.main(["--out", str(out)]) == 2
        assert "cannot be written" in capsys.readouterr().err


@pytest.mark.parametrize("key, row", [
    ("concepts", 1), ("concepts", {}), ("relations", {}), ("relations", None),
    ("concepts", {**INDEX["concepts"][0], "defined_in": []}),
    ("concepts", {**INDEX["concepts"][0], "detail": None}),
    ("relations", {**INDEX["relations"][0], "to": None}),
])
def test_an_index_with_a_malformed_row_exits_2(tmp_path, capsys, key, row):
    path = tmp_path / "index.json"
    path.write_text(json.dumps({**INDEX, key: [row]}))
    assert ci.main([str(path)]) == 2
    assert f"`{key}[0]`" in capsys.readouterr().err


@pytest.mark.parametrize("content", [None, "{not json", "[]", '{"format": 0}', '{"format": 1}'])
def test_a_file_that_is_not_an_index_exits_2(tmp_path, capsys, content):
    path = tmp_path / "index.json"
    if content is not None:
        path.write_text(content)
    assert ci.main([str(path)]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_the_file_is_plain_sorted_json():
    text = bi.to_bytes(INDEX).decode()
    assert json.loads(text) == json.loads(json.dumps(INDEX))
    ids = [c["id"] for c in INDEX["concepts"]]
    assert ids == sorted(ids) and len(ids) == len(BY_ID)
