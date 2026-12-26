"""Shared commit-msg, PR and delivery policy. Python 3.10+."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

KEY = r"[A-Z][A-Z0-9]*-[1-9][0-9]*"
HEADER = re.compile(
    r"(?:feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
    r"(\([a-z0-9][a-z0-9._/-]*\))?!?: (\S.*)"
)
MERGE = re.compile(
    r"Merge (?:pull request #\d+ from \S+|(?:remote-tracking )?branch '[^']+'"
    r"(?: of \S+)?(?: into \S+)?)"
)


def validate(message, ticket=None, *, root=False, merge=False, title=False):
    lines = message.splitlines()
    subject = lines[0] if lines else ""
    if not title and ((root and subject in ("Initial commit", "Initial setup"))
                      or (merge and MERGE.fullmatch(subject))):
        return
    match = HEADER.fullmatch(subject)
    if not match or (title and len(lines) != 1) or (len(lines) > 1 and lines[1].strip()):
        raise ValueError("Expected feat(scope): description (EX-123) and blank line before body")
    if ticket or re.search(rf"\b{KEY}\b", message):
        if not match[1] or not re.search(rf"\b{ticket or KEY}\b", subject):
            raise ValueError("Include a scope and " + (ticket or "Linear ID") + " in the subject")
        if not re.sub(rf"\b{KEY}\b", "", match[2]).strip(" ()[]:-"):
            raise ValueError("Describe the change")


def git(*args):
    return subprocess.check_output(["git", *args], encoding="utf8").rstrip("\n")


def branch_ticket(branch):
    keys = set(re.findall(rf"(?<![A-Za-z0-9]){KEY}(?![A-Za-z0-9])", branch.upper()))
    if len(keys) > 1:
        raise ValueError("Use one primary ticket in the branch name")
    return next(iter(keys), None)


def check_range(base, head, ticket=None):
    commits = git("rev-list", f"{base}..{head}").splitlines()
    if not commits:
        raise ValueError("Empty commit range")
    for sha in commits:
        parents, message = git("show", "-s", "--format=%P%n%B", sha).split("\n", 1)
        try:
            validate(message, ticket, root=not parents, merge=len(parents.split()) > 1)
        except ValueError as error:
            raise ValueError(f"{sha}: {error}") from error


def install():
    path = Path(git("rev-parse", "--git-path", "hooks/commit-msg"))
    path.parent.mkdir(parents=True, exist_ok=True)
    launcher = (
        '#!/bin/sh\n# workflow/conventions.py\n'
        'python_bin=${CREWTOOL_PYTHON:-}\n'
        'if [ -z "$python_bin" ]; then\n'
        '    python_bin=$(command -v python || command -v python3)\n'
        'fi\n'
        'if [ -z "$python_bin" ]; then\n'
        '    echo "Crewtool commit hook needs Python on PATH or CREWTOOL_PYTHON." >&2\n'
        '    exit 1\n'
        'fi\n'
        'exec "$python_bin" -B workflow/conventions.py --message "$1"\n'
    )
    old = path.read_text(encoding="utf8", errors="replace") if path.exists() else launcher
    legacy = re.fullmatch(r'#!/bin/sh\n# workflow/conventions\.py\nexec [^\n]+'
                          r' -B workflow/conventions\.py --message "\$1"\n', old)
    if old != launcher and not legacy:
        raise ValueError(f"Existing hook at {path}. Integrate manually.")
    path.write_bytes(launcher.encode())
    path.chmod(0o755)
    print("Installed", path)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--message", type=Path)
    mode.add_argument("--range", nargs=2)
    mode.add_argument("--pr", action="store_true")
    args = parser.parse_args()
    if args.install:
        install()
        return
    branch = os.environ.get("GITHUB_HEAD_REF") or git("branch", "--show-current")
    ticket = branch_ticket(branch)
    if args.message:
        root = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                              stdout=subprocess.DEVNULL).returncode == 1
        validate(args.message.read_text(encoding="utf8"), ticket, root=root,
                 merge=Path(git("rev-parse", "--git-path", "MERGE_HEAD")).exists())
    elif args.pr:
        title = os.environ["PR_TITLE"]
        found = re.search(rf"\b{KEY}\b", title)
        ticket = ticket or (found.group() if found else None)
        validate(title, ticket, title=True)
        check_range(os.environ["BASE_SHA"], os.environ["HEAD_SHA"], ticket)
    else:
        check_range(*args.range, ticket)


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        sys.exit(str(error))
