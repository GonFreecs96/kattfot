"""The scrub gate: does it actually catch a leak, and does it stay quiet when clean?

`scripts/scrub_check.py` is what keeps this public template free of the private
original's names. A blocklist that silently stopped matching would be worse than
no blocklist at all — it would read as a passing gate — so the gate itself is
tested here, both directions.

**Note the string arithmetic.** Every deny token is assembled at runtime
(`"be" + "stow"`) instead of written literally — in the fixtures *and* in the
expected values. `scrub_check.py` exempts exactly one path from its own scan —
itself — so a test that spelled a token out would be found by the very gate it is
testing, and `pytest` and the scrub would disagree about whether the repo is
clean. Assembling the strings keeps this file honestly clean while still
exercising real patterns. Please keep it that way. The same goes for the shapes:
`"ZZ" + "-42"`, never the joined form.
"""

import subprocess
from pathlib import Path

import pytest

import scrub_check

REPO_ROOT = Path(__file__).resolve().parents[1]

# Assembled, never written literally — see the module docstring. Each of these is
# both a string that must be caught and (for the first two) the exact regex the
# deny list stores, so they double as the expected `Hit.token`.
COMPANY_TOKEN = "be" + "stow"
WAREHOUSE_TOKEN = "cr" + "s_id"
CONTACT_FIXTURE = "mark" + "." + "reid" + "@" + "example.com"
REPO_CODENAME = r"\b" + "BE" + "AR" + r"\b"
TOOLING_TOKEN = "atlas" + "sian"

TICKET = "ZZ" + "-42"
RECORD = "Q" + "-7"
ISSUE = "#" + "4321"
ADDRESS = "someone" + "@" + "corp.test"


@pytest.fixture(autouse=True)
def _no_local_list(monkeypatch):
    """Whoever runs the suite may have a local list set; these tests bring their own."""
    monkeypatch.delenv(scrub_check.EXTRA_ENV, raising=False)


def _rules(text: str, path: str = "<text>") -> list:
    return [h.token for h in scrub_check.scan_text(text, path=path)]


# --- scan_text: the matching primitive --------------------------------------

def test_clean_text_has_no_hits():
    text = "channel,payment_method,market\norganic_search,card,us\n"
    assert scrub_check.scan_text(text) == []


def test_planted_token_is_caught():
    hits = scrub_check.scan_text(f"a clean line\nthis mentions {COMPANY_TOKEN} here\n")
    assert len(hits) == 1
    assert hits[0].line == 2, "must report the line the token is on"
    assert hits[0].token == COMPANY_TOKEN


def test_matching_is_case_insensitive():
    for variant in (COMPANY_TOKEN.upper(), COMPANY_TOKEN.capitalize()):
        assert scrub_check.scan_text(variant), f"{variant!r} should be caught"


def test_hit_str_is_path_line_token():
    hits = scrub_check.scan_text(f"{COMPANY_TOKEN}\n", path="some/file.py")
    assert str(hits[0]) == f"some/file.py:1:{COMPANY_TOKEN}"


def test_multiple_tokens_on_one_line_all_report():
    hits = scrub_check.scan_text(f"{COMPANY_TOKEN} and {WAREHOUSE_TOKEN}\n")
    assert {h.token for h in hits} == {COMPANY_TOKEN, WAREHOUSE_TOKEN}


def test_word_boundary_tokens_do_not_overmatch():
    """Tokens anchored with \\b must not fire on innocent substrings — otherwise
    the gate cries wolf and gets switched off."""
    assert scrub_check.scan_text("the bearing surface was measured\n") == []
    assert scrub_check.scan_text("he grew a beard over the winter\n") == []


# --- scan_repo / main: the gate ---------------------------------------------

def _tree(root: Path, files: dict) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def test_scan_repo_catches_planted_file(tmp_path):
    _tree(tmp_path, {
        "clean.py": "x = 1\n",
        "docs/leak.md": f"# notes\n\nthe {COMPANY_TOKEN} warehouse\n",
    })
    hits = scrub_check.scan_repo(tmp_path)
    assert [str(h) for h in hits] == [f"docs/leak.md:3:{COMPANY_TOKEN}"]


def test_scan_repo_clean_tree_has_no_hits(tmp_path):
    _tree(tmp_path, {
        "a.py": "channel = 'organic_search'\n",
        "b/c.md": "# Checkout funnel\n\nCart Created -> Order Confirmed.\n",
    })
    assert scrub_check.scan_repo(tmp_path) == []


def test_main_exits_nonzero_on_hit(tmp_path, capsys):
    _tree(tmp_path, {"leak.txt": f"{CONTACT_FIXTURE}\n"})
    code = scrub_check.main(["--root", str(tmp_path)])
    assert code == 1
    out = capsys.readouterr()
    assert "leak.txt:1:" in out.out
    assert "FAIL" in out.err


def test_main_exits_zero_on_clean_tree(tmp_path, capsys):
    _tree(tmp_path, {"ok.txt": "nothing to see\n"})
    code = scrub_check.main(["--root", str(tmp_path)])
    assert code == 0
    assert "CLEAN" in capsys.readouterr().out


def test_quiet_mode_is_exit_code_only(tmp_path, capsys):
    _tree(tmp_path, {"leak.txt": f"{COMPANY_TOKEN}\n"})
    assert scrub_check.main(["--root", str(tmp_path), "--quiet"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_binary_file_is_skipped_not_fatal(tmp_path):
    """A non-UTF-8 file must not crash the walk (vendored assets get scanned too)."""
    (tmp_path / "blob.bin").write_bytes(b"\x00\xff\xfe not text")
    assert scrub_check.scan_repo(tmp_path) == []


# --- shapes: what an identifier looks like, naming nothing --------------------

@pytest.mark.parametrize("text, rule", [
    (f"see {TICKET} for why", "ticket-key"),
    (f"branch_{TICKET}", "ticket-key"),
    ("A1B2" + "-9", "ticket-key"),
    (f"{TICKET}b", "ticket-key"),
    ("jos\u00e9" + "@" + "corp.test", "email"),
    (f"decided in {RECORD}.", "record-id"),
    (f"fixed by {ISSUE}", "issue-ref"),
    (f"({ISSUE})", "issue-ref"),
    (f"ref: '{ISSUE}'", "issue-ref"),
    (f"ask {ADDRESS}", "email"),
    ("x@example.com" + ".evil.test", "email"),
    ("x@not" + "example.com", "email"),
])
def test_each_shape_fires(text, rule):
    assert _rules(text) == [f"<shape {rule}>"]


@pytest.mark.parametrize("prefix", scrub_check.TICKET_ALLOW)
def test_each_allowed_ticket_prefix_passes(prefix):
    assert _rules(f"see {prefix}" + "-256 for why") == []
    # The allowance is the exact prefix, not anything that ends in it.
    assert _rules(f"see X{prefix}" + "-256 for why") == ["<shape ticket-key>"]


@pytest.mark.parametrize("text", [
    "cohort 2026-08-03, window 2026-08",
    "tiers T1 and T2, rules R1 to R6",
    "item #12",
    'color="#888888"',
    "it&#8217;s",
    "[#123](https://github.com/GonFreecs96/kattfot/pull/123)",
    "GonFreecs96/kattfot#123",
    "analyst@example.com, x@mail.example.com.",
    "Co-Authored-By: A Model <noreply@vendor.test>",
    "123+someone@users.noreply.github.com",
])
def test_lookalikes_and_allowed_forms_pass(text):
    assert _rules(text) == []


def test_a_pull_link_must_be_this_repos_and_name_the_same_number():
    other = "https://github.com/someone/else/pull/123"
    assert _rules(f"[#{123}]({other})") == ["<shape issue-ref>"]
    mismatch = "https://github.com/GonFreecs96/kattfot/pull/999"
    assert _rules(f"[#{123}]({mismatch})") == ["<shape issue-ref>"]


@pytest.mark.parametrize("value", [
    "analytics-owner", "payments-pm", "web-eng", "NEEDS-OWNER", '"growth-pm"',
    "analytics-owner         # OPTIONAL definition owner", "",
])
def test_role_placeholder_owners_pass(value):
    assert _rules(f"---\nowner: {value}\n---\n", path="m.md") == []


@pytest.mark.parametrize("line", [
    "owner: Jo Example",
    "owner: jexample",
    "smes: [analytics-owner, jexample]",
    "smes:\n  - analytics-owner\n  - jexample",
    "  - owner: jexample",
    "smes: [analytics-owner,\n  jexample]",
    "smes:\n  - analytics-owner\n  # a note\n  - jexample",
    "owner:\n  jexample",
    '"owner": jexample',
    "owner : jexample",
    "entry: {id: x, owner: jexample}",
    "entry: {smes: [analytics-owner, jexample]}",
    "entry: {smes: [jexample], owner: web-eng}",
    "entry: {owner: jexample, smes: [web-eng]}",
    "entry: {a: {b: c}, owner: jexample}",
])
def test_an_owner_that_is_not_a_role_fires(line):
    rule = ["<shape owner-placeholder>"]
    assert _rules(f"---\n{line}\n---\n", path="m.md") == rule
    assert _rules(f"{line}\n", path="config/a.yaml") == rule


def test_owner_rule_reads_frontmatter_and_yaml_only():
    assert _rules("---\nname: x\n---\nowner: {owner} is a template\n", path="m.md") == []
    assert _rules("owner: jexample\n", path="a.py") == []


@pytest.mark.parametrize("text", [
    "smes:\n  - analytics-owner\nstages:\n  - Cart Created\n",
    "smes: [analytics-owner,  # a note\n  web-eng]\nstages: [Cart Created]\n",
    "owner:\nname: x\n",
    "owner: null\n",
    "entry: {owner: web-eng, note: x}\n",
])
def test_an_owner_value_ends_where_yaml_ends_it(text):
    assert _rules(text, path="spec.yaml") == []


# --- vendored code ------------------------------------------------------------

def test_vendored_bundle_skips_shapes_but_not_names(tmp_path):
    vendored = scrub_check.VENDORED[0]
    bundle = f"var a='{TICKET}';\nvar b=1;\n"
    _tree(tmp_path, {vendored: bundle, "page.html": f"<p>\n{bundle}{TICKET}\n"})
    # The page's embedded copy is skipped; its own text is not, and keeps its line.
    assert [str(h) for h in scrub_check.scan_repo(tmp_path)] == ["page.html:4:<shape ticket-key>"]

    _tree(tmp_path, {vendored: bundle + COMPANY_TOKEN, "page.html": "ok\n"})
    assert [str(h) for h in scrub_check.scan_repo(tmp_path)] == [f"{vendored}:3:{COMPANY_TOKEN}"]


# --- the local list -------------------------------------------------------------

SECRET = "zebra" + "corn"


def _local_list(tmp_path, monkeypatch, text):
    path = tmp_path / "local.txt"
    path.write_text(text)
    monkeypatch.setenv(scrub_check.EXTRA_ENV, str(path))


def test_local_list_fires_by_index_and_never_leaks(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    _tree(root, {"docs/a.md": f"fine\nthe {SECRET.upper()} table\n", "b.md": "fine\n"})
    _local_list(tmp_path, monkeypatch, f"(?i:unused)\n\n(?i:{SECRET})\n")
    assert scrub_check.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "docs/a.md:2:<local #3>\n", "the index is the line in the list"
    assert SECRET not in (captured.out + captured.err).lower()

    hits = scrub_check.scan_repo(root, scrub_check.load_extra())
    assert [h.text for h in hits] == [""], "a private hit must not carry the line"


def test_local_patterns_keep_their_own_flags(tmp_path, monkeypatch):
    _local_list(tmp_path, monkeypatch, f"{SECRET}\n")
    extra = scrub_check.load_extra()
    assert scrub_check.scan_text(SECRET, extra=extra)
    assert not scrub_check.scan_text(SECRET.upper(), extra=extra)


def test_clean_run_reports_the_local_pattern_count(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    _tree(root, {"ok.md": "nothing to see\n"})
    _local_list(tmp_path, monkeypatch, f"{SECRET}\nother\n")
    assert scrub_check.main(["--root", str(root)]) == 0
    assert "2 local patterns" in capsys.readouterr().out


def test_a_byte_order_mark_does_not_disable_the_first_pattern(tmp_path, monkeypatch):
    _local_list(tmp_path, monkeypatch, f"\ufeff{SECRET}\n")
    assert scrub_check.scan_text(SECRET, extra=scrub_check.load_extra())


@pytest.mark.parametrize("content", [
    None, "", "\n\n", f"ok\n({SECRET}\n",
    f"{SECRET}(?i)\n",  # a warning that quotes the pattern before Python 3.11
    f"{SECRET}" + "{99999999999999}\n",  # OverflowError, not re.error
])
def test_an_unusable_local_list_is_an_error_not_a_pass(tmp_path, monkeypatch, capsys, content):
    """Missing, empty, or holding a bad regex: exit 2, and still no pattern printed."""
    root = tmp_path / "repo"
    _tree(root, {"ok.md": "nothing to see\n"})
    if content is None:
        monkeypatch.setenv(scrub_check.EXTRA_ENV, str(tmp_path / "missing.txt"))
    else:
        _local_list(tmp_path, monkeypatch, content)
    assert scrub_check.main(["--root", str(root)]) == 2
    captured = capsys.readouterr()
    assert "ERROR" in captured.err
    assert SECRET not in captured.out + captured.err


# --- --commits ------------------------------------------------------------------

NOREPLY = "1+dev@users.noreply.github.com"


@pytest.fixture
def repo(tmp_path):
    """A temporary git repo and a commit(message, name, email) helper."""
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    def commit(message, name="dev", email=NOREPLY):
        git("-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
            "-c", f"core.hooksPath={tmp_path / 'no-hooks'}",
            "commit", "--allow-empty", "-m", message)

    git("init", "-q")
    commit("base")
    return root, commit


def _commit_places(root, rev_range, extra=()):
    count, hits = scrub_check.scan_commits(rev_range, root, extra)
    return count, [(h.path.split()[-1], h.line, h.token) for h in hits]


def test_commits_scans_subject_body_and_identity(repo):
    root, commit = repo
    commit(f"port the {COMPANY_TOKEN} view")
    commit(f"a clean subject\n\nfirst line\ncloses {TICKET}")
    commit("clean", email=ADDRESS)
    commit("clean", name=COMPANY_TOKEN)
    count, places = _commit_places(root, "HEAD~4..HEAD")
    assert count == 4
    assert sorted(places) == sorted([
        ("subject", 1, COMPANY_TOKEN),
        ("body", 2, "<shape ticket-key>"),
        ("author", 1, "<shape email>"), ("committer", 1, "<shape email>"),
        ("author", 1, COMPANY_TOKEN), ("committer", 1, COMPANY_TOKEN),
    ])


def test_commits_reads_only_the_range(repo, capsys):
    root, commit = repo
    commit(f"old {TICKET}")
    commit("a clean subject\n\nCo-Authored-By: A Model <noreply@vendor.test>")
    assert scrub_check.main(["--root", str(root), "--commits", "HEAD~1..HEAD"]) == 0
    assert "1 commit(s)" in capsys.readouterr().out
    assert scrub_check.main(["--root", str(root), "--commits", "HEAD~2..HEAD"]) == 1


def test_commits_uses_the_local_list_without_leaking(repo, tmp_path, monkeypatch, capsys):
    root, commit = repo
    commit(f"rename {SECRET}")
    _local_list(tmp_path, monkeypatch, f"{SECRET}\n")
    assert scrub_check.main(["--root", str(root), "--commits", "HEAD~1..HEAD"]) == 1
    captured = capsys.readouterr()
    assert "subject:1:<local #1>" in captured.out
    assert SECRET not in captured.out + captured.err


@pytest.mark.parametrize("rev_range", ["HEAD..HEAD", "nope..HEAD", "--all", ""])
def test_a_range_that_checks_nothing_is_an_error(repo, rev_range):
    root, _ = repo
    assert scrub_check.main(["--root", str(root), f"--commits={rev_range}"]) == 2


# --- file names and encodings ---------------------------------------------------

def test_file_names_are_scanned_even_for_a_binary(tmp_path):
    _tree(tmp_path, {f"docs/{COMPANY_TOKEN}.md": "ok\n"})
    (tmp_path / f"{TICKET}.png").write_bytes(b"\x89PNG\x00")
    assert sorted(str(h) for h in scrub_check.scan_repo(tmp_path)) == sorted([
        f"docs/{COMPANY_TOKEN}.md:0:{COMPANY_TOKEN}", f"{TICKET}.png:0:<shape ticket-key>",
    ])


def test_a_private_name_in_a_path_is_not_printed(tmp_path, monkeypatch, capsys):
    root = tmp_path / "repo"
    _tree(root, {"a.md": "ok\n", f"b/{SECRET}.md": f"{SECRET}\n{TICKET}\n"})
    _local_list(tmp_path, monkeypatch, f"{SECRET}\n")
    assert scrub_check.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "<tracked file #2>:0:<local #1>",
        "<tracked file #2>:1:<local #1>",
        "<tracked file #2>:2:<shape ticket-key>",
    ]
    assert SECRET not in captured.out + captured.err


@pytest.mark.parametrize("pattern", [rf"\b{SECRET}\b", f"the {SECRET}", f"{SECRET} table"])
def test_a_path_is_hidden_when_only_the_text_matches(tmp_path, monkeypatch, capsys, pattern):
    root = tmp_path / "repo"
    _tree(root, {f"{SECRET}_notes.md": f"the {SECRET} table\n"})
    _local_list(tmp_path, monkeypatch, pattern + "\n")
    assert scrub_check.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert "<tracked file #1>:1:<local #1>" in captured.out
    assert SECRET not in captured.out + captured.err


def test_a_broken_link_is_checked_by_name_and_target(tmp_path):
    (tmp_path / "link").symlink_to(f"/srv/{COMPANY_TOKEN}/x")
    # No tracked files here, so list it as git would.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "link"], check=True)
    assert [str(h) for h in scrub_check.scan_repo(tmp_path)] == [f"link:1:{COMPANY_TOKEN}"]


@pytest.mark.parametrize("data", [
    b"caf\xe9 " + COMPANY_TOKEN.encode(), f"the {COMPANY_TOKEN} view".encode("utf-16"),
])
def test_a_file_that_is_not_utf8_is_still_read(tmp_path, data):
    (tmp_path / "note.txt").write_bytes(data)
    assert [h.token for h in scrub_check.scan_repo(tmp_path)] == [COMPANY_TOKEN]


# --- the gate applied to this repo -----------------------------------------

def test_scrub_check_exempts_only_itself():
    assert scrub_check.SELF_EXEMPT == {"scripts/scrub_check.py"}


def test_this_repo_is_clean():
    """The gate, as a test. `pytest` green and the scrub clean become the same
    statement, so a leak cannot be introduced without a red test."""
    hits = scrub_check.scan_repo(REPO_ROOT)
    assert not hits, "deny tokens found:\n" + "\n".join(str(h) for h in hits)


@pytest.mark.parametrize(
    "token", [COMPANY_TOKEN, WAREHOUSE_TOKEN, REPO_CODENAME, TOOLING_TOKEN]
)
def test_deny_list_still_contains_key_tokens(token):
    """Guard against a well-meaning edit quietly shrinking the list."""
    assert token in scrub_check.DENY_TOKENS
