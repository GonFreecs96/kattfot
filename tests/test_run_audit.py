"""The audit line every run leaves: answered, empty, refused or failed.

No warehouse access.
"""

import json
import sys

import pytest

import funnel_dropoff
import funnel_nowcast
import funnel_pulse
import kattfot_explore
import kattfot_query as aq
import promote_metric
import segment_compare
import stage_timing
from _shared import audit_chain, identity, job_labels, run_audit
from conftest import ROOT

METRIC = "cart_to_checkout_start_conversion"
WINDOW = ["--time-range", "last_8_weeks", "--today", "2026-08-17"]


@pytest.fixture
def log(tmp_path, monkeypatch):
    path = tmp_path / "audit-log.jsonl"
    monkeypatch.delenv("KATTFOT_AUDIT_DISABLE", raising=False)
    monkeypatch.setenv("KATTFOT_AUDIT_LOG", str(path))
    for var in (job_labels.INVOCATION_ENV, job_labels.SCRIPT_ENV):
        monkeypatch.setenv(var, "")
    return path


def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()]


def run(main, args, monkeypatch, code=0):
    monkeypatch.setattr(sys, "argv", ["helper"] + args)
    if code == 0:
        main()
        return
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == code or (code == 1 and isinstance(exc.value.code, str))


def test_each_lane_records_its_outcome(log, monkeypatch, capsys):
    run(aq.main, ["--metric", METRIC] + WINDOW, monkeypatch)
    run(aq.main, ["--metric", METRIC, "--filter", "market=nowhere"] + WINDOW, monkeypatch)
    run(funnel_dropoff.main, WINDOW, monkeypatch)
    run(kattfot_explore.main, ["--question", "q", "--sql",
        "SELECT COUNT(*) AS n FROM analytics.cart_checkout_session_spine"], monkeypatch)
    got = lines(log)
    assert [(r["skill"], r["lane"], r["outcome"]) for r in got] == [
        ("query-metric", "governed", "answered"),
        ("query-metric", "governed", "empty"),
        ("funnel-dropoff", "spine", "answered"),
        ("explore", "exploratory", "answered"),
    ]
    assert len({r["invocation_id"] for r in got}) == 4  # one id per run
    assert audit_chain.verify_chain(log)["status"] == audit_chain.CHAIN_OK


@pytest.mark.parametrize("main,args,code,rule", [
    (aq.main, ["--metric", METRIC, "--dimensions", "customer_email"], 1, "R6"),
    (aq.main, ["--metric", METRIC, "--dimensions", "shoe_size"], 1, "R2"),
    (funnel_dropoff.main, ["--filter", "shoe_size=9"], 5, "R3"),
    (funnel_dropoff.main, ["--group-by", "customer_email"], 5, "R6"),
    (funnel_dropoff.main, ["--module", "nowhere"], 5, "SPINE-UNREGISTERED"),
    (stage_timing.main, ["--transitions", "cart_to_moon"], 5, "SPINE-UNREGISTERED"),
    (funnel_nowcast.main, ["--module", "browse"], 5, "SPINE-NOT-LIVE"),
    (funnel_nowcast.main, ["--stage", "cart"], 5, "NOWCAST-STAGE"),
    (kattfot_explore.main, ["--question", "q", "--sql", "SELECT a FROM b.c"], 5,
     "EXPLORE-SURFACE"),
])
def test_a_refusal_records_the_rule_and_not_the_request(
    main, args, code, rule, log, monkeypatch, capsys
):
    run(main, args, monkeypatch, code)
    (rec,) = lines(log)
    assert (rec["outcome"], rec["refusal_rule"]) == ("refused", rule)
    assert rec["user_email"] is None
    assert "customer_email" not in log.read_text() and "shoe_size" not in log.read_text()


def test_a_spec_without_the_needed_block_is_refused(log, monkeypatch, capsys):
    spec = ROOT / "plugins" / "kattfot" / "config" / "browse-funnel-spec.yaml"
    monkeypatch.setenv("KATTFOT_FUNNEL_SPEC", str(spec))
    run(funnel_nowcast.main, [], monkeypatch, 5)
    assert lines(log)[0]["refusal_rule"] == "SPINE-UNSUPPORTED"


@pytest.mark.parametrize("main,args,code", [
    (aq.main, ["--metric", METRIC, "--time-range", "whenever"], 1),
    (funnel_pulse.main, ["--filter", "market"], 5),
    (funnel_dropoff.main, ["--time-range", "2026-13-01:2026-14-01"], 5),
    (stage_timing.main, ["--percentiles", "50,101"], 5),
    (stage_timing.main, ["--group-by", "market,market"], 5),
    (segment_compare.main, [], 5),
])
def test_malformed_input_is_an_error_with_no_rule(main, args, code, log, monkeypatch, capsys):
    run(main, args, monkeypatch, code)
    (rec,) = lines(log)
    assert (rec["outcome"], rec["refusal_rule"]) == ("error", None)


def test_help_is_not_a_run(log, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["helper", "--help"])
    with pytest.raises(SystemExit):
        aq.main()
    assert not log.exists()


def test_a_refused_credential_is_a_refusal():
    assert run_audit.refusal_rule(SystemExit(4)) == "IDENTITY"
    assert run_audit.refusal_rule(SystemExit(2)) is None


def test_a_refused_dry_run_leaves_no_line(log, monkeypatch, capsys):
    run(kattfot_explore.main,
        ["--dry-run", "--question", "q", "--sql", "SELECT a FROM b.c"], monkeypatch, 5)
    assert not log.exists()


def test_a_failed_user_lookup_does_not_end_the_run(log, monkeypatch):
    def fail():
        raise SystemExit(1)

    monkeypatch.setattr(identity, "lookup_email", fail)
    run_audit.audited(aq.__file__, "governed")(
        lambda: run_audit.write({"engine": "bigquery"}, outcome="answered")
    )()
    assert lines(log)[0]["user_email"] is None


def test_a_developer_script_is_named_beside_the_skill_it_ran(log, monkeypatch, capsys):
    monkeypatch.setenv(job_labels.SCRIPT_ENV, "demo")
    run(aq.main, ["--metric", "no_such_metric"], monkeypatch, 1)
    (rec,) = lines(log)
    assert (rec["skill"], rec["agent"]["skill"]) == ("script-demo", "query-metric")


def test_promote_records_the_explorations_query_sha(log, tmp_path, monkeypatch, capsys):
    artifact = ROOT / "examples" / "explore-artifact.md"
    run(promote_metric.main, ["--artifact", str(artifact), "--name", "a_draft",
                              "--out-dir", str(tmp_path)], monkeypatch)
    (rec,) = lines(log)
    assert (rec["skill"], rec["lane"]) == ("promote", None)
    assert rec["manifest"]["query_sha"] in artifact.read_text()


def test_a_log_mixing_old_and_new_lines_still_replays(log, monkeypatch, capsys):
    """The chain covers line bytes, not a schema, so new fields cannot break it."""
    old = {"generated_at": "2026-08-10T09:00:00", "metric": METRIC, "row_count": 8}
    assert aq.append_audit(old, log)
    run(aq.main, ["--metric", METRIC] + WINDOW, monkeypatch)
    first, second = lines(log)
    assert "outcome" not in first and second["outcome"] == "answered"
    assert audit_chain.verify_chain(log)["status"] == audit_chain.CHAIN_OK
