"""The pre-push hook: does a push with a leak in it stop, and does a clean one go?

`scripts/hooks/pre-push` is what runs the scrub gate before a push leaves the
machine; CI only sees a push after it is public. These tests feed the hook the
lines git would (`<local ref> <local oid> <remote ref> <remote oid>`) inside a
throwaway repo that carries the real `scripts/scrub_check.py`. Nothing is pushed.

The flagged address is assembled at runtime, for the reason given at the top of
`tests/test_scrub_check.py`: spelled out, the gate would find it in this file.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "scripts" / "hooks" / "pre-push"
PUSH_GATE = ROOT / ".claude" / "hooks" / "push_gate.py"
NOREPLY = "1+dev@users.noreply.github.com"
ADDRESS = "dev@" + "corp" + ".test"
ZERO = "0" * 40

if shutil.which("git") is None:
    pytest.skip("needs git", allow_module_level=True)


@pytest.fixture
def clone(tmp_path):
    """A throwaway repo holding the real gate and one clean commit."""
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "scrub_check.py", root / "scripts" / "scrub_check.py")
    env = {**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env.pop("KATTFOT_SCRUB_EXTRA", None)
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):  # set when pytest itself runs inside a hook
        env.pop(name, None)

    def git(*args):
        out = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env)
        return out.stdout.strip()

    def commit(message, email=NOREPLY):
        git("-c", "user.name=dev", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
            "commit", "--allow-empty", "-m", message)
        return git("rev-parse", "HEAD")

    def hook(*args, lines=""):
        return subprocess.run([sys.executable, str(HOOK), *args], input=lines, cwd=root, env=env,
                              capture_output=True, text=True)

    git("init", "-q")
    git("add", "-A")
    return commit, hook, commit("base")


def test_a_clean_push_goes(clone):
    commit, hook, base = clone
    tip = commit("a clean change")
    assert hook("origin", "url", lines=f"refs/heads/x {tip} refs/heads/x {base}\n").returncode == 0


def test_a_flagged_author_stops_the_push(clone):
    commit, hook, base = clone
    tip = commit("a clean subject", email=ADDRESS)
    result = hook("origin", "url", lines=f"refs/heads/x {tip} refs/heads/x {base}\n")
    assert result.returncode == 1
    assert "nothing was pushed" in result.stderr
    assert ADDRESS not in result.stderr  # the gate names the shape, never the value


def test_a_new_branch_is_scanned_from_its_first_unpushed_commit(clone):
    commit, hook, _ = clone
    commit("a clean subject", email=ADDRESS)
    tip = commit("a later clean change")
    assert hook("origin", "url", lines=f"refs/heads/new {tip} refs/heads/new {ZERO}\n").returncode == 1


def test_only_the_outgoing_commits_are_read(clone):
    commit, hook, _ = clone
    already_pushed = commit("a clean subject", email=ADDRESS)
    tip = commit("a clean change")
    assert hook("origin", "url", lines=f"refs/heads/x {tip} refs/heads/x {already_pushed}\n").returncode == 0


def test_a_remote_commit_this_clone_lacks_stops_the_push(clone):
    commit, hook, _ = clone
    tip = commit("a clean change")
    result = hook("origin", "url", lines=f"refs/heads/x {tip} refs/heads/x {'1' * 40}\n")
    assert result.returncode == 1
    assert "fetch" in result.stderr


def test_deleting_a_ref_is_not_scanned(clone):
    _, hook, base = clone
    assert hook("origin", "url", lines=f"(delete) {ZERO} refs/heads/x {base}\n").returncode == 0


def test_install_then_check(clone, tmp_path):
    _, hook, _ = clone
    assert hook("--check").returncode == 1
    assert hook("--install").returncode == 0
    installed = tmp_path / "repo" / ".git" / "hooks" / "pre-push"
    assert installed.read_bytes() == HOOK.read_bytes()
    assert os.access(installed, os.X_OK)
    assert hook("--check").returncode == 0


def test_install_leaves_a_foreign_hook_alone(clone, tmp_path):
    _, hook, _ = clone
    foreign = tmp_path / "repo" / ".git" / "hooks" / "pre-push"
    foreign.parent.mkdir(parents=True, exist_ok=True)
    foreign.write_text("#!/bin/sh\nexit 0\n")
    assert hook("--install").returncode == 1
    assert foreign.read_text() == "#!/bin/sh\nexit 0\n"


@pytest.mark.parametrize("command, denied", [
    ("git push --no-verify origin HEAD", True),
    ("git -c core.hooksPath=/dev/null push", True),
    ("git commit -m 'explain git push --no-verify'", False),
    ("git status", False),
])
def test_a_session_cannot_push_around_the_gate(command, denied):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    out = subprocess.run([sys.executable, str(PUSH_GATE)], input=json.dumps(payload),
                         capture_output=True, text=True)
    assert out.returncode == 0
    decision = json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] if out.stdout.strip() else None
    assert decision == ("deny" if denied else None)
