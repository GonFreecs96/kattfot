#!/usr/bin/env python3
"""scrub_check.py — the deny-token gate for this public template.

`kattfot` is the sanitized, public-ready form of a private analytics repo. The
governance engine, hook matchers, and skill prose were ported across; the
warehouse identifiers, carrier names, internal project keys, and contact
addresses were not. This script is the mechanical check that they stay out. It
reads every tracked file and its name, prints each hit as `path:line:rule`, and exits
non-zero if there is even one.

Run it before every commit; `.github/workflows/tests.yml` runs it on every push too:

    python3 scripts/scrub_check.py                          # scan the tracked files
    python3 scripts/scrub_check.py --commits origin/main..HEAD  # scan commit messages and authors
    python3 scripts/scrub_check.py --quiet                  # exit code only

Exit codes: 0 clean, 1 at least one hit, 2 the scan could not be done as asked
(an unreadable local list, a bad or empty commit range). 2 is never a pass.

Three sets of rules:

  - **Deny tokens** (`DENY_TOKENS`): names, spelled out in this file, matched
    case-insensitively. This file is public, so the list is closed: a new
    private name goes in the local list, never here.
  - **Shapes** (`SHAPES` and the owner check): what an internal identifier
    *looks* like — a ticket key, a record id, an issue number, a contact
    address, a definition owned by something other than a role. They name nothing.
  - **The local list** (optional): when `KATTFOT_SCRUB_EXTRA` names a file, each
    of its lines is one more regex, compiled exactly as written. A hit prints
    `path:line:<local #N>`, N being the line number in that file, and never the
    pattern or the text, so the output is safe to paste into a pull request. CI
    has no such file by design.

Standard library only, so it runs anywhere Python 3.9+ does with no install.

Deliberate limitations, documented rather than papered over:

  - **This file is exempt from its own scan.** It necessarily spells every
    token out. Nothing else is exempt from the deny tokens or the local list.
  - **The vendored chart bundle is exempt from the shapes only** (`VENDORED`).
    Minified code is full of fragments shaped like record ids and it cannot be
    reworded. Rendered examples embed that bundle verbatim; the embedded copy is
    skipped because the original is scanned, and the rest of the page is not.
  - **Shapes are guesses.** A lower-case ticket key, an issue number under three
    digits, or a person's name written like a role (`jo-pm`) passes.
  - **Binary files are checked by name only**, and a token wrapped onto the next
    line of a code comment is split by the comment marker, so it is not caught.

The rules are a blocklist, not a sandbox: they catch the known-bad names and
shapes, not every conceivable way to describe a private system. Human review of
new prose is still the durable control.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[1]

# This file is the one place the tokens are written out in full, so it cannot
# scan itself. Paths are repo-relative, POSIX-style.
SELF_EXEMPT = {"scripts/scrub_check.py"}

# Third-party minified code: scanned for names, not for shapes (see the docstring).
VENDORED = ("plugins/kattfot/skills/render-chart/vendor/echarts.min.js",)

# The environment variable naming the optional local list.
EXTRA_ENV = "KATTFOT_SCRUB_EXTRA"

# Directories never worth walking in the filesystem-fallback mode (the
# git-tracked path already excludes them via .gitignore).
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", "node_modules", "outputs"}

# Every pattern is matched case-insensitively. Grouped by what it protects
# against. Closed to new names: this file is public, so adding one here would
# publish it. New names go in the local list.
DENY_TOKENS: tuple[str, ...] = (
    # Company, repo, and org names.
    r"bestow",
    r"bstw",
    r"\bBEAR\b",
    r"bear_[a-z]",
    r"bestowinc",
    # Carrier / partner names.
    r"tlic",
    r"transamerica",
    r"\busaa\b",
    r"\bnwla\b",
    r"nationwide",
    r"nwlepro",
    r"\blepro\b",
    r"sammons",
    r"equitable",
    r"\beflic\b",
    # Warehouse datasets and identifiers.
    r"mds_reporting",
    r"mds_staging",
    r"\bmds\.",
    r"analytics_staging",
    r"crs_id",
    r"ssn_token",
    # Internal vendors / systems / project codenames.
    r"pin2sign",
    r"socure",
    r"milliman",
    r"ryerson",
    r"protoss",
    r"six\s*eyes",
    # Domain vocabulary specific to the private original.
    r"freelook",
    # Internal issue-tracker project keys.
    r"MODAPPCHK",
    r"MODPRESALE",
    r"DPS-\d",
    r"BPS-\d",
    r"ACO-\d",
    r"APC-\d",
    # Internal tooling / sibling plugins / contacts.
    r"atlassian",
    r"\bBOSS\b",
    r"intelligence\s+hub",
    r"mark\.reid@",
    r"engineering@bestow",
    r"28f5a9ff-e1ce-47a9-b683-f6a6e9212ae9",
)

# --- shapes: what an internal identifier looks like, naming nothing ----------

# Prefixes that have the ticket-key shape and are not tickets. The first six are
# standards, advisories, hashes and encodings; the last three are kattfot's own
# fictional tracker keys, used by the coverage register.
TICKET_ALLOW = ("RFC", "ISO", "CVE", "SHA", "UTF", "PROV", "CHK", "FUL", "PLAT")

# A link to one of this repo's own pull requests, the one legitimate `#123`.
_OWN_PULL = re.compile(
    r"\[#(\d+)\]\(https://github\.com/GonFreecs96/kattfot/pull/\1\)"
    r"|\bGonFreecs96/kattfot#\d+\b"
)

SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # Starts with a letter, so an ISO date (2026-08) is not a ticket key.
    (
        "ticket-key",
        re.compile(
            r"(?<![A-Za-z0-9])(?!(?:" + "|".join(TICKET_ALLOW) + r")-)"
            r"[A-Z][A-Z0-9]{1,9}-\d+"
        ),
    ),
    ("record-id", re.compile(r"(?<![A-Za-z0-9])[A-Z]-\d{1,3}(?![A-Za-z0-9])")),
    # `&#8217;` is an HTML entity; a quoted six-digit value is a colour.
    ("issue-ref", re.compile(r"""(?<!&)(?!(?<=["'])#\d{6}["'])#\d{3,}(?![A-Za-z0-9])""")),
    # example.com, a noreply domain, or a noreply@ mailbox.
    (
        "email",
        re.compile(
            r"(?<![\w.%+-])(?!noreply@)[\w.%+-]+@"
            r"(?!(?:[\w-]+\.)*(?:example\.com|noreply\.[\w.-]+)(?![\w-]|\.\w))"
            r"[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}"
        ),
    ),
)

# `owner:` / `smes:` in markdown frontmatter or a YAML config must be a role
# (`<area>-owner`, `<area>-pm`, `<area>-eng`), not a person. NEEDS-OWNER is what
# kattfot:promote writes into a draft nobody owns yet.
OWNER_RULE = "owner-placeholder"
_PLACEHOLDER = re.compile(r"[a-z]+(?:-[a-z]+)*-(?:owner|pm|eng)|NEEDS-OWNER")
_OWNER = r"""["']?(?:owner|smes)["']?[ \t]*:"""
_OWNER_KEY = re.compile(r"^([ \t]*(?:-[ \t]+)?)" + _OWNER + r"(?=[ \t]|$)(.*)$")
_OWNER_IN_MAP = re.compile(r"[{,][ \t]*" + _OWNER + r"[ \t]*(\[[^\]]*\]|[^,}]*)")
_COMMENT = re.compile(r"(?:^|(?<=\s))#.*$")
_FRONTMATTER = re.compile(r"\A---\n.*?^---[ \t]*$", re.DOTALL | re.MULTILINE)
_LIST_ITEM = re.compile(r"^[ \t]*-[ \t]+(.*)$")


class ScrubError(Exception):
    """The scan could not be done as asked. Exits 2, never 0."""


class Rule(NamedTuple):
    """One regex and the label a hit prints. `private` rules never keep the text."""

    label: str
    regex: re.Pattern[str]
    private: bool = False


TOKEN_RULES: tuple[Rule, ...] = tuple(
    Rule(token, re.compile(token, re.IGNORECASE)) for token in DENY_TOKENS
)
SHAPE_RULES: tuple[Rule, ...] = tuple(Rule(f"<shape {name}>", rx) for name, rx in SHAPES)


def load_extra(path: str | None = None) -> tuple[Rule, ...]:
    """The local list, or nothing when `KATTFOT_SCRUB_EXTRA` is unset.

    Set but unusable is an error, not an empty list: a gate that quietly dropped
    its extra patterns would read as a passing one. No message quotes a pattern.
    """
    path = path if path is not None else os.environ.get(EXTRA_ENV)
    if not path:
        return ()
    try:
        lines = Path(path).expanduser().read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        raise ScrubError(f"{EXTRA_ENV} is set but the file it names cannot be read") from None
    rules = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            # A compile warning quotes the pattern on stderr, so it is an error too.
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                regex = re.compile(line)
            rules.append(Rule(f"<local #{number}>", regex, private=True))
        except (re.error, Warning, OverflowError, RecursionError):
            raise ScrubError(f"local list line {number} is not a valid regex") from None
    if not rules:
        raise ScrubError(f"{EXTRA_ENV} is set but the file it names has no patterns")
    return tuple(rules)


class Hit:
    """One match: where it is, and which rule fired.

    `in_path` marks a private match that the path itself would give away.
    """

    __slots__ = ("path", "line", "token", "text", "in_path")

    def __init__(self, path: str, line: int, token: str, text: str, in_path: bool = False):
        self.path, self.line, self.token, self.text = path, line, token, text
        self.in_path = in_path

    def __str__(self) -> str:
        return f"{self.path}:{self.line}:{self.token}"

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Hit({self!s})"


def _match(text: str, path: str, rules: tuple[Rule, ...]) -> list[Hit]:
    """At most one hit per rule per line, in rule order.

    Each pattern searches the whole text and a line number is worked out only for
    a match: a clean file, which is nearly every file, costs one search a rule.
    """
    hits = []
    for rule in rules:
        seen = 0
        for m in rule.regex.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            if line == seen:
                continue
            seen = line
            if rule.private:
                hits.append(Hit(path, line, rule.label, "", _gives_away(path, m.group())))
            else:
                shown = text.split("\n", line)[line - 1].strip()
                hits.append(Hit(path, line, rule.label, shown))
    return hits


def _gives_away(path: str, matched: str) -> bool:
    """True when a word of a private match also appears in the path. Looser than
    the pattern on purpose: hiding a path too often costs a lookup, no more."""
    path = path.lower()
    return any(word in path for word in re.findall(r"[^\W_]{3,}", matched.lower()))


def _blank(m: re.Match[str]) -> str:
    return " " * len(m.group())


def _match_shapes(text: str, path: str) -> list[Hit]:
    return _match(_OWN_PULL.sub(_blank, text), path, SHAPE_RULES)


def _owner_values(raw: str) -> list[str]:
    values = (v.strip().strip("\"'") for v in raw.strip().strip("[]").split(","))
    return [v for v in values if v not in ("", "null", "~")]


def _owner_value_after(first: str, indent: int, following: list[str]) -> str:
    """The raw value of a key whose own line holds `first`: a scalar, a flow list
    that may run over several lines, a block list, or a scalar on the next line."""
    if first.startswith("["):
        parts = [first]
        for line in following:
            if "]" in parts[-1]:
                break
            parts.append(_COMMENT.sub("", line).strip())
        return " ".join(parts).split("]")[0]
    if first:
        return first
    items = []
    for line in following:
        line = _COMMENT.sub("", line)
        if not line.strip():
            continue
        item = _LIST_ITEM.match(line)
        if item:
            items.append(item.group(1))
            continue
        if not items and len(line) - len(line.lstrip()) > indent:
            return line
        break
    return ",".join(items)


def _match_owners(text: str, path: str) -> list[Hit]:
    """`owner:` / `smes:` values that are not roles, reported at the key's line."""
    suffix = Path(path).suffix
    if suffix == ".md":
        block = _FRONTMATTER.match(text)
        text = block.group() if block else ""
    elif suffix not in {".yaml", ".yml"}:
        return []
    hits = []
    lines = text.split("\n")
    for number, line in enumerate(lines, start=1):
        bare = _COMMENT.sub("", line)
        raw = [m.group(1) for m in _OWNER_IN_MAP.finditer(bare, max(bare.find("{"), 0))] if "{" in bare else []
        key = _OWNER_KEY.match(bare)
        if key:
            raw.append(_owner_value_after(key.group(2).strip(), len(key.group(1)), lines[number:]))
        if any(not _PLACEHOLDER.fullmatch(v) for r in raw for v in _owner_values(r)):
            hits.append(Hit(path, number, f"<shape {OWNER_RULE}>", line.strip()))
    return hits


def _ordered(hits: list[Hit]) -> list[Hit]:
    """File order. The sort is stable, so rule order holds within a line."""
    return sorted(hits, key=lambda h: h.line)


def scan_text(text: str, path: str = "<text>", extra: tuple[Rule, ...] = ()) -> list[Hit]:
    """Every hit in `text`, in line order then rule order."""
    hits = _match(text, path, TOKEN_RULES)
    if path not in VENDORED:
        hits += _match_shapes(text, path) + _match_owners(text, path)
    return _ordered(hits + _match(text, path, extra))


def _read(path: Path) -> str | None:
    """The file's text, or None when it is unreadable or binary (holds a NUL).

    A stray byte that is not UTF-8 is replaced, not a reason to skip the file.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data:
        return None
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def scan_file(path: Path, *, rel: str | None = None) -> list[Hit]:
    """Scan one file. Unreadable or binary files yield no hits."""
    text = _read(path)
    return [] if text is None else scan_text(text, rel or path.name)


def tracked_files(root: Path) -> list[Path]:
    """Git-tracked files, or a filesystem walk when git can't answer.

    Pre-commit (a fresh `git init` with nothing added yet) `git ls-files` is
    empty, which would make the gate pass vacuously. Falling back to a walk is
    what makes this usable as the very first check on a new repo.
    """
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if out.returncode == 0:
            names = [n for n in out.stdout.split("\0") if n]
            if names:
                return [root / n for n in names]
    except (OSError, subprocess.SubprocessError):
        pass

    found = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        found.append(p)
    return found


def _repo_texts(root: Path) -> list[tuple[str, str]]:
    """(repo-relative path, text) for every file to scan, "" for a binary one.

    A verbatim copy of a vendored bundle inside another file is blanked, keeping
    its newlines so later line numbers still hold: the bundle is scanned once.
    """
    bundles = [b for b in (_read(root / v) for v in VENDORED) if b and b.strip()]
    texts = []
    for path in tracked_files(root):
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = str(path)
        if rel in SELF_EXEMPT:
            continue
        if path.is_symlink():
            text = os.readlink(path)  # what git stores for a link, broken or not
        elif path.is_file():
            text = _read(path) or ""
        else:
            continue
        if rel not in VENDORED:
            for bundle in bundles:
                text = text.replace(bundle, "\n" * bundle.count("\n"))
        texts.append((rel, text))
    return texts


def _match_all(texts: list[tuple[str, str]], rules: tuple[Rule, ...]) -> list[Hit]:
    return [hit for rel, text in texts for hit in _match(text, rel, rules)]


def scan_repo(root: Path | None = None, extra: tuple[Rule, ...] = ()) -> list[Hit]:
    """Scan every tracked file under `root`, and its name, skipping this script.

    A hit in a name has line 0. When a path holds what a local pattern matched,
    in the name or in the text, that file shows as `<tracked file #N>`, N being
    its place in `git ls-files`.

    A local list can hold hundreds of patterns, so it is split across processes;
    without one the scan stays in this process.
    """
    root = root or REPO_ROOT
    texts = _repo_texts(root)
    hits = [hit for rel, text in texts for hit in scan_text(text, rel)]
    for rel, _ in texts:
        # Second line: `_`, `.` and `/` as spaces, so a `\b` in a pattern sees the words.
        name = rel + "\n" + re.sub(r"[_./]", " ", rel)
        in_name = {h.token: h for h in scan_text(name, rel, extra)}
        hits += [Hit(rel, 0, token, "", token.startswith("<local ")) for token in in_name]
    if extra:
        workers = min(os.cpu_count() or 1, len(extra))
        if workers == 1:
            hits += _match_all(texts, extra)
        else:
            chunks = [extra[i::workers] for i in range(workers)]
            with ProcessPoolExecutor(workers) as pool:
                for found in pool.map(_match_all, [texts] * workers, chunks):
                    hits += found
    order = {rel: i for i, (rel, _) in enumerate(texts)}
    hits.sort(key=lambda h: (order[h.path], h.line))
    hidden = {h.path for h in hits if h.in_path}
    if hidden:
        listed = {p.relative_to(root).as_posix(): i for i, p in enumerate(tracked_files(root), 1)}
        for hit in hits:
            if hit.path in hidden:
                hit.path = f"<tracked file #{listed[hit.path]}>"
    return hits


# --- commits: messages and author fields are as public as the files -----------

_COMMIT_FIELDS = ("author", "author", "committer", "committer", "subject", "body")


def scan_commits(
    rev_range: str, root: Path | None = None, extra: tuple[Rule, ...] = ()
) -> tuple[int, list[Hit]]:
    """(commits read, hits) over the subject, body, author and committer of a range.

    A hit's path is `commit <short hash> <field>`. A range git rejects, or one
    with no commits, raises: nothing was checked, so nothing passed.
    """
    if rev_range.startswith("-"):
        raise ScrubError("--commits needs a revision range such as origin/main..HEAD")
    try:
        out = subprocess.run(
            ["git", "-C", str(root or REPO_ROOT), "log", "-z", "--no-show-signature",
             "--format=%h%x00%an%x00%ae%x00%cn%x00%ce%x00%s%x00%b", rev_range, "--"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        raise ScrubError("git log could not be run") from None
    if out.returncode != 0:
        raise ScrubError(f"git cannot read the range {rev_range!r}")
    parts = out.stdout.split("\0")
    width = len(_COMMIT_FIELDS) + 1
    records = [parts[i:i + width] for i in range(0, len(parts) - width + 1, width)]
    if not records:
        raise ScrubError(f"no commits in the range {rev_range!r}, so nothing was checked")
    hits = []
    for short, *values in records:
        for field, value in zip(_COMMIT_FIELDS, values):
            hits += scan_text(value, f"commit {short} {field}", extra)
    return len(records), hits


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None, help="repo root to scan (default: this repo)")
    ap.add_argument(
        "--commits",
        metavar="RANGE",
        default=None,
        help="scan the commit messages and author fields in RANGE instead of the files",
    )
    ap.add_argument("--quiet", action="store_true", help="suppress output; exit code only")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve() if args.root else REPO_ROOT
    try:
        extra = load_extra()
        if args.commits is not None:
            count, hits = scan_commits(args.commits, root, extra)
            scope, remedy = f"{count} commit(s)", "Reword them before pushing."
        else:
            hits = scan_repo(root, extra)
            scope, remedy = "tracked files", "Scrub them before committing."
    except ScrubError as exc:
        if not args.quiet:
            print(f"ERROR: {exc}.", file=sys.stderr)
        return 2

    if not args.quiet:
        for hit in hits:
            print(hit)
        sys.stdout.flush()  # keep the hit list above the summary when stderr is merged
        if hits:
            places = len({h.path for h in hits})
            print(
                f"\nFAIL: {len(hits)} hit(s) in {places} place(s) across {scope}. {remedy}",
                file=sys.stderr,
            )
        else:
            checked = f"{len(DENY_TOKENS)} tokens, {len(SHAPES) + 1} shapes"
            if extra:
                checked += f", {len(extra)} local patterns"
            print(f"CLEAN: {scope}, no hits ({checked} checked).")

    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
