"""Job labels: what each warehouse job says about the run that started it.

No warehouse access: BigQuery jobs are checked on the fake client from
`test_adapters.py`.
"""

import ast
import os
import subprocess
import sys

import pytest

import doctor
import kattfot_query as aq
from _shared import identity, job_labels
from conftest import ROOT, SKILLS
from test_adapters import _FakeJob, _install_fake_bigquery

METRIC = "cart_to_checkout_start_conversion"
QUERY = str(SKILLS / "query-metric" / "scripts" / "kattfot_query.py")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    # setenv first, so the original value is restored whatever a test exports.
    for var in (job_labels.INVOCATION_ENV, job_labels.SCRIPT_ENV):
        monkeypatch.setenv(var, "")


@pytest.mark.parametrize("script,expected", [
    (QUERY, "query-metric"),
    (str(ROOT / "scripts" / "demo.py"), "script-demo"),
    ("-c", "script-inline"),
])
def test_the_skill_comes_from_the_script_path(script, expected):
    assert job_labels.skill_name(script) == expected


def test_a_developer_script_can_name_itself(monkeypatch):
    monkeypatch.setenv(job_labels.SCRIPT_ENV, "Nightly Check")
    monkeypatch.setattr(sys, "argv", [QUERY])
    assert job_labels.job_labels()["source"] == "kattfot-script-nightly_check"


def test_values_are_sanitised_to_the_label_rules():
    assert job_labels.sanitise("Cart/Rate é.v2") == "cart_rate___v2"
    assert len(job_labels.sanitise("x" * 200)) == job_labels.MAX_LABEL_CHARS


def test_no_two_bundled_metrics_share_a_label():
    names = aq.available_metric_names(aq.bundled_metrics_dir())
    assert len({job_labels.sanitise(n) for n in names}) == len(names) > 0


def test_a_run_has_one_id_and_a_sub_process_inherits_it():
    ours = job_labels.invocation_id()
    assert job_labels.invocation_id() == ours
    child = subprocess.run(
        [sys.executable, "-c",
         "from _shared import job_labels; print(job_labels.invocation_id())"],
        cwd=SKILLS, capture_output=True, text=True, check=True, env=dict(os.environ),
    )
    assert child.stdout.strip() == ours


def test_an_inherited_value_that_is_not_an_id_is_replaced(monkeypatch):
    monkeypatch.setenv(job_labels.INVOCATION_ENV, "analyst@example.com")
    assert job_labels._ID_RE.fullmatch(job_labels.invocation_id())


def test_every_job_of_a_run_shares_its_labels_and_none_holds_a_filter(monkeypatch):
    import _shared.adapters.bigquery_adapter as bqa

    fake_bq = _install_fake_bigquery(monkeypatch)
    monkeypatch.setattr(bqa, "assert_user_identity", lambda: None)
    monkeypatch.setattr(sys, "argv", [QUERY])
    monkeypatch.setattr(_FakeJob, "result", lambda self: [], raising=False)
    adapter = bqa.BigQueryAdapter()
    adapter.dry_run("proj", "SELECT @market", {"market": "us"})
    priced = fake_bq.Client.instances[-1].last_job_config.labels
    adapter.run_query("proj", "SELECT @market", {"market": "us"}, metric_name=METRIC)
    ran = fake_bq.Client.instances[-1].last_job_config.labels
    assert priced == {
        "source": "kattfot-query-metric", "invocation_id": job_labels.invocation_id()
    }
    assert ran == {**priced, "metric_name": METRIC}


def test_the_governed_path_passes_the_metric_name_to_the_adapter(monkeypatch):
    seen = {}

    class Spy:
        def run_query(self, project, sql, params, **kwargs):
            seen.update(kwargs)
            return []

    monkeypatch.setattr(aq.adapters_lib, "get_adapter", lambda engine=None: Spy())
    day = aq.dt.date(2026, 8, 10)
    aq.run_query_adapter(aq.load_metric(METRIC), "proj", "SELECT 1", {}, day, day)
    assert seen == {"metric_name": METRIC}


def test_the_setup_probe_is_labelled(monkeypatch):
    fake_bq = _install_fake_bigquery(monkeypatch)
    monkeypatch.setattr(identity, "assert_user_identity", lambda: None)
    monkeypatch.setattr(_FakeJob, "result", lambda self: [{"ok": 1}], raising=False)
    monkeypatch.setattr(sys, "argv", [doctor.__file__])
    assert doctor.probe_bigquery("proj")["status"] == doctor.OK
    assert fake_bq.Client.instances[-1].last_job_config.labels == {
        "source": "kattfot-setup", "invocation_id": job_labels.invocation_id()
    }


# --- no query without labels, now or later ----------------------------------


def unlabelled_jobs(source):
    """Lines that start a query without a job config, or build a config whose labels
    do not come from `job_labels()`."""
    bad = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", None))
        given = {k.arg: k.value for k in node.keywords}
        if name in ("query", "query_and_wait"):
            config = given.get("job_config")
            ok = config is not None and not isinstance(config, ast.Constant)
        elif name == "QueryJobConfig":
            maker = getattr(given.get("labels"), "func", None)
            ok = getattr(maker, "attr", getattr(maker, "id", None)) == "job_labels"
        else:
            continue
        if not ok:
            bad.append(node.lineno)
    return bad


@pytest.mark.parametrize("source,bad", [
    ("client.query(sql)", [1]),
    ("client.query(sql, job_config=None)", [1]),
    ("c = bigquery.QueryJobConfig(dry_run=True)\nclient.query(sql, job_config=c)", [1]),
    ("c = bigquery.QueryJobConfig(labels={})\nclient.query(sql, job_config=c)", [1]),
    ("c = bigquery.QueryJobConfig(labels=job_labels())\nclient.query(sql, job_config=c)", []),
])
def test_the_check_below_can_fail(source, bad):
    assert unlabelled_jobs(source) == bad


@pytest.mark.filterwarnings("ignore:invalid escape sequence")  # from parsing, not from us
def test_no_code_in_the_repo_starts_an_unlabelled_job():
    files = [*(ROOT / "plugins").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]
    found = {str(f.relative_to(ROOT)): unlabelled_jobs(f.read_text()) for f in files}
    assert {f: lines for f, lines in found.items() if lines} == {}
