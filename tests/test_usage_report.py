"""kattfot:usage: the report's arithmetic, on the committed fixture.

Expected values are counted from the fixture's own lines, or from the hand-written
`USAGE_RUNS` table that generates it, never copied from the report.
"""

import json
import sys
from collections import Counter

import pytest

import generate_fixtures as gen
import kattfot_query as aq
import usage_report as ur
from conftest import ROOT

USAGE = ROOT / "data" / "kattfot" / "sample" / "usage"
LOG, JOBS = USAGE / "audit-log.jsonl", USAGE / "job-log.csv"
RUNS = [r for r in gen.USAGE_RUNS if not r[0].startswith("script-")]
ASKED = [r for r in RUNS if r[1]]  # promote has no lane


def report(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["usage_report", str(LOG), *args])
    ur.main()
    return capsys.readouterr().out


@pytest.fixture
def full(monkeypatch, capsys):
    return json.loads(report(monkeypatch, capsys, "--job-log", str(JOBS)))


def test_the_fixture_has_the_shape_of_a_real_audit_line():
    real = set(aq.build_audit_record({}, None))
    for line in LOG.read_text().splitlines():
        assert set(json.loads(line)) <= real


def test_lane_shares_sum_to_one(full):
    lanes = full["lanes"]
    assert sum(v["share"] for v in lanes.values()) == pytest.approx(1)
    assert sum(v["runs"] for v in lanes.values()) == len(ASKED)


def test_refusals_by_rule_equal_the_fixtures(full):
    recs = [json.loads(x) for x in LOG.read_text().splitlines()]
    expected = Counter(r["refusal_rule"] for r in recs if r.get("refusal_rule"))
    assert full["refusals_by_rule"] == expected
    assert sum(expected.values()) == full["outcomes"]["refused"]


def test_the_other_counts_match_the_run_table(full):
    outcomes = Counter(r[2] for r in ASKED)
    assert full["outcomes"] == outcomes
    assert full["cannot_answer_rate"] == pytest.approx(
        (outcomes["refused"] + outcomes["empty"]) / len(ASKED)
    )
    assert full["runs"] == len(RUNS)
    assert full["runs_by_skill"] == Counter(r[0] for r in RUNS)
    assert full["runs_missing_invocation_id"] == sum(r[1] == gen.OLD for r in RUNS)
    assert full["distinct_users"] == len(gen.USAGE_USERS)
    assert full["explore_to_promote"] == {
        "explorations": sum(r[0] == "explore" and r[2] != "refused" for r in RUNS),
        "promoted": 1,
    }


def test_the_job_log_counts_match_the_run_table(full):
    jobs = full["jobs"]
    assert jobs["jobs"] == sum(r[5] for r in RUNS)
    assert jobs["missing_invocation_id"] == sum(r[5] for r in RUNS if r[1] == gen.OLD)


def test_developer_scripts_are_left_out_unless_asked_for(full, monkeypatch, capsys):
    scripts = len(gen.USAGE_RUNS) - len(RUNS)
    assert full["developer_script_runs"] == scripts > 0
    every = json.loads(report(monkeypatch, capsys, "--include-scripts"))
    assert every["runs"] == full["runs"] + scripts
    assert every["jobs"] is None  # no job log given


def test_the_markdown_carries_the_watermark_and_the_not_a_control_note(monkeypatch, capsys):
    text = report(monkeypatch, capsys, "--job-log", str(JOBS), "--format", "markdown")
    assert "FIXTURE DATA" in text and "are not a control" in text
    assert "example.com" not in text  # a count of users, never a list


def rec(**kw):
    return {"skill": "query-metric", "lane": "governed", "outcome": "answered", **kw}


def test_calls_sharing_an_id_are_one_run_and_two_requests():
    out = ur.build_report([rec(invocation_id="a" * 32)] * 2)
    assert (out["runs"], out["requests"]) == (1, 2)
    assert out["watermark"] is None  # nothing fixture-backed, nothing to watermark


def test_no_requests_gives_no_rate_rather_than_zero():
    out = ur.build_report([])
    assert out["cannot_answer_rate"] is None and out["lanes"]["spine"]["share"] is None


def test_bad_input_is_a_clean_error(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "jobs.csv"
    bad.write_text("source,metric_name\n")
    with pytest.raises(SystemExit, match="invocation_id"):
        report(monkeypatch, capsys, "--job-log", str(bad))
    log = tmp_path / "log.jsonl"
    log.write_text("not json\n")
    assert ur.read_audit_log(log) == ([], 1)
