"""Run the private Crewtool package against an explicitly enabled Git checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parent
APPLICANT_REPORTING = "jdbsevilla30/applicant-reporting"
PROFILES = ("applicant-reporting", "guarded-npm")
GITHUB = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                    r"([\w.-]+/[\w.-]+?)(?:\.git)?", re.IGNORECASE)


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                            encoding="utf8", timeout=20)
    if result.returncode:
        raise ValueError(f"Git failed to {args[0]} in {repo}")
    return result.stdout.strip()


def checkout(path):
    repo = Path(git(path, "rev-parse", "--show-toplevel")).resolve(strict=True)
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    remotes = []
    for options in ((), ("--push",)):
        urls = git(repo, "remote", "get-url", *options, "--all", "origin").splitlines()
        match = GITHUB.fullmatch(urls[0]) if len(urls) == 1 else None
        if not match:
            raise ValueError("Use one GitHub origin without embedded credentials")
        remotes.append(match[1].lower())
    if remotes[0] != remotes[1]:
        raise ValueError("Fetch and push origin must identify the same GitHub repository")
    return repo, common, remotes[0]


def install_digest():
    paths = [PACKAGE / "crewtool.py", PACKAGE / ".github/scripts/recover_pr37.py"]
    paths.extend(PACKAGE / "workflow" / name for name in
                 ("run.py", "scheduler.py", "conventions.py", "tier_policy.py", "stages.py", "usage.md", "project_schema.py"))
    paths.extend((PACKAGE / ".github/workflows").glob("*.yml"))
    for directory in (".agents/skills", "profiles", "skills"):
        paths.extend((PACKAGE / directory).rglob("*.md"))
    files = {path.relative_to(PACKAGE).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in sorted(paths)}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def enrollment(common):
    identity = hashlib.sha256(os.path.normcase(str(common)).encode("utf8")).hexdigest()
    return Path.home() / ".crewtool" / "repositories" / (identity + ".json")


def save(path, record):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(record, stream, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", type=Path, required=True, help="Path within the target checkout")
    commands = parser.add_subparsers(dest="command", required=True)
    enable = commands.add_parser("enable", help="Opt in this checkout and pin this installed wrapper")
    enable.add_argument("--profile", choices=PROFILES, required=True)
    commands.add_parser("disable", help="Remove this checkout from the personal allowlist")
    commands.add_parser("info", help="Show this checkout's local enrollment")
    workflow = commands.add_parser("workflow", help="Run a wrapped workflow command")
    workflow.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    repo, common, remote = checkout(args.repo)
    for directory in (PACKAGE, Path.home() / ".crewtool"):
        if directory.resolve().is_relative_to(repo):
            raise ValueError("Install Crewtool and keep its user configuration outside the target checkout")
    path = enrollment(common)
    if args.command == "disable":
        path.unlink(missing_ok=True)
        return 0
    if args.command == "enable":
        if (args.profile == "applicant-reporting") != (remote == APPLICANT_REPORTING):
            raise ValueError("The applicant-reporting checkout requires its own profile")
        save(path, dict(origin=remote, profile=args.profile, install=install_digest()))
        print(f"Enabled {remote} locally with {args.profile}")
        return 0
    if not path.is_file():
        raise ValueError("This checkout needs personal opt-in. Run Crewtool enable with the intended profile.")
    record = json.loads(path.read_text(encoding="utf8"))
    profile = record["profile"]
    if (record["origin"] != remote or profile not in PROFILES
            or (profile == "applicant-reporting") != (remote == APPLICANT_REPORTING)):
        raise ValueError("Enrollment no longer matches this checkout")
    if record["install"] != install_digest():
        raise ValueError("Crewtool files changed. Review the update and run enable to pin it.")
    if args.command == "info":
        print(f"{remote} is enabled locally with {profile}")
        return 0
    if not args.args:
        workflow.error("expected a workflow action")
    if profile == "applicant-reporting" and args.args[0] == "admit-wee34":
        raise ValueError("Historical WEE-34 admission requires the archived applicant-reporting launcher")
    if profile == "guarded-npm" and (
        args.args[0] in {"admit-wee34", "attest-guarded", "prepare", "authorize"}
        or "--auto-merge" in args.args
        or any(re.fullmatch(r"WEE-\d+", arg) for arg in args.args)
    ):
        raise ValueError("The guarded-npm profile supports manual merge and Guarded verification only. "
                         "WEE tickets belong to applicant-reporting.")
    env = dict(os.environ, CREWTOOL_PROFILE=profile)
    return subprocess.call([sys.executable, "-B", str(PACKAGE / "workflow/run.py"), *args.args],
                           cwd=repo, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
