#!/usr/bin/env python3
"""Claude Code PreToolUse hook: a session's push cannot go around the scrub gate.

The gate is the git pre-push hook (`scripts/hooks/pre-push`). This closes the two
ways past it from a Claude Code session in this repo:

  - `git push --no-verify`, or a `core.hooksPath` override on the command line
  - a clone where the pre-push hook was never installed, or no longer matches
    the tracked copy

Either one is denied with the reason; Claude is told what to run instead. Every
other command passes with no decision.

Contract: JSON on stdin, a JSON decision on stdout, exit 0. Registered in
`.claude/settings.json`.
"""
import json
import os
import shlex
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}


def is_op(tok):
    return bool(tok) and set(tok) <= set("();&|<>")


def pushes(command):
    """(git options, push arguments) for each `git ... push` in the command."""
    lex = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    toks = list(lex)
    found = []
    for i, tok in enumerate(toks):
        if os.path.basename(tok) != "git":
            continue
        rest = []
        for t in toks[i + 1:]:
            if is_op(t):
                break
            rest.append(t)
        j = 0
        while j < len(rest) and rest[j].startswith("-"):
            j += 2 if rest[j] in VALUE_OPTS else 1
        if j < len(rest) and rest[j] == "push":
            found.append((rest[:j], rest[j + 1:]))
    return found


def deny_reason(command):
    try:
        found = pushes(command)
    except ValueError:
        if "push" in command and "git" in command:
            return "The scrub gate could not parse this command and it may push. Simplify the quoting and retry."
        return None
    for options, args in found:
        if "--no-verify" in args:
            return ("`git push --no-verify` skips the scrub gate, and a push to this public repo cannot be "
                    "taken back. Push without the flag and fix what the gate reports.")
        if any("core.hookspath" in o.lower() for o in options):
            return "A core.hooksPath override would skip the scrub gate. Push without it."
    if found:
        check = subprocess.run([sys.executable, os.path.join(REPO, "scripts", "hooks", "pre-push"), "--check"],
                               cwd=REPO, capture_output=True, text=True, timeout=20)
        if check.returncode != 0:
            return ("The pre-push scrub hook is missing or out of date in this clone. Run "
                    "`python3 scripts/hooks/pre-push --install`, then push again.")
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    try:
        reason = deny_reason(command)
    except Exception as exc:  # a broken gate stops a push; it never waves one through
        reason = None
        if "push" in command:
            reason = "The push gate failed on this command (%s: %s). Fix the hook, then retry." % (
                type(exc).__name__, exc)
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
