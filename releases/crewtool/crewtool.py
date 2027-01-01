"""Run Crewtool for a Linear project or an explicitly enabled Git checkout."""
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
# Keep the project and its reserved ticket prefix private while enforcing the profile boundary.
LEGACY_ORIGIN = "616dbcd768c878b2dd88369db9671d246386e70aba2b7cb4460686b19b72f041"
LEGACY_PROFILE = "a4b8feb250b19f71287376ac304e2ff9712d7894dd0bbcd6ea118fec50e5436c"
LEGACY_TEAM = "e43306c5ca7bcaf8a37315ac8a4507f89d3cd559857aa38a18af208f9ff1bc39"
COMPATIBLE_INSTALLS = {
    "17b4f6f4eecc5fbc841b856bbfd84f5f842a121e1dbc3c83ff583a6d066432b6",
    "bf9f7401533efa038d446cd75e44cfc416faabb74ec80af1c1336df19ffb1245",
    "453850b899305d5e0123c0c3fc5d420e307c936cc3cede4489f19c76553513fc",
}
PROFILES = ("legacy", "guarded-npm", "configured")
GITHUB = re.compile(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                    r"([\w.-]+/[\w.-]+?)(?:\.git)?", re.IGNORECASE)


def profile_name(value):
    # Accept the original profile spelling in existing local enrollments and commands.
    if isinstance(value, str) and hashlib.sha256(value.encode()).hexdigest() == LEGACY_PROFILE:
        return "legacy"
    return value


def legacy_ticket(value):
    match = re.fullmatch(r"([A-Z]+)-\d+", value)
    return bool(match and hashlib.sha256(match[1].encode()).hexdigest() == LEGACY_TEAM)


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
    paths = [PACKAGE / name for name in (
        "crewtool.py", "workflow/replay.py",
        ".codex-plugin/plugin.json", ".claude-plugin/plugin.json",
    )]
    paths.extend(PACKAGE / "workflow" / name for name in
                 ("run.py", "scheduler.py", "conventions.py", "tier_policy.py", "stages.py", "telemetry.py",
                  "implementation.py", "intake.py", "merge_recovery.py", "project.py", "providers.py",
                  "decisions.py", "execution.py", "supervision.py", "routing.py", "verification.py", "roster.py", "project_schema.py", "worker.md",
                  "verification.md", "usage.md", "model-routing.md"))
    paths.extend((PACKAGE / ".github/workflows").glob("*.yml"))
    for directory in (".agents/skills", "skills"):
        paths.extend((PACKAGE / directory).rglob("*.md"))
    paths.extend((PACKAGE / "skills").glob("*/agents/*.yaml"))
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
    parser.add_argument("--repo", type=Path, help="Target checkout (unused for generate-roster --project)")
    commands = parser.add_subparsers(dest="command", required=True)
    enable = commands.add_parser("enable", help="Opt in this checkout and pin this installed wrapper")
    enable.add_argument("--profile", type=profile_name, choices=PROFILES, required=True)
    enable.add_argument("--target", help="Published target branch for the configured profile (default: main)")
    commands.add_parser("disable", help="Remove this checkout from the personal allowlist")
    commands.add_parser("info", help="Show this checkout's local enrollment")
    transition = commands.add_parser("transition-package", help="Pin a reviewed compatible package")
    transition.add_argument("previous")
    transition.add_argument("candidate")
    roster = commands.add_parser("generate-roster", allow_abbrev=False,
                                 help="Sync a Linear project's execution roster")
    roster.add_argument("--project", metavar="IDENTIFIER", action="append",
                        help="Linear project UUID, slug ID or custom identifier. Skips checkout lookup.")
    roster.add_argument("--ready-state", metavar="NAME", action="append",
                        help="Exact unstarted team state for an explicit project")
    previews = roster.add_mutually_exclusive_group()
    for mode in ("dry-run", "next", "diff"):
        previews.add_argument("--" + mode, dest="preview", action="store_const", const=mode)
    workflow = commands.add_parser("workflow", help="Run a wrapped workflow command")
    workflow.add_argument("args", nargs=argparse.REMAINDER)
    intake = commands.add_parser("intake", help="Journal an approved Linear filing and its receipt")
    actions = intake.add_subparsers(dest="intake_action", required=True)
    claim = actions.add_parser("claim")
    claim.add_argument("draft", type=Path)
    receipt = actions.add_parser("receipt")
    receipt.add_argument("intent")
    receipt.add_argument("key")
    receipt.add_argument("url")
    receipt.add_argument("state")
    status = actions.add_parser("status")
    status.add_argument("intent")
    actions.add_parser("list")
    blocked = actions.add_parser("blocked")
    blocked.add_argument("intent")
    blocked.add_argument("category", choices=("provider", "permissions", "conflict"))
    exported = actions.add_parser("exported")
    exported.add_argument("intent")
    refine = commands.add_parser("refine", help="Read or record a private refinement recovery checkpoint")
    refine.add_argument("key")
    refine.add_argument("--checkpoint", type=Path)
    args = parser.parse_args(argv)
    if args.command == "generate-roster":
        if args.project:
            if len(args.project) != 1:
                roster.error("Specify only one --project")
            if args.ready_state and len(args.ready_state) != 1:
                roster.error("Specify only one --ready-state")
            from workflow.roster import generate
            ready = args.ready_state[0] if args.ready_state else None
            print(generate(None, args.project[0], args.preview, ready=ready))
            return 0
        if args.ready_state:
            roster.error("--ready-state requires --project")
        if args.repo is None:
            roster.error("Pass --project IDENTIFIER or use --repo CHECKOUT with a configured linearProject")
    if args.repo is None:
        parser.error("--repo is required for this command")
    repo, common, remote = checkout(args.repo)
    for directory in (PACKAGE, Path.home() / ".crewtool"):
        if directory.resolve().is_relative_to(repo):
            raise ValueError("Install Crewtool and keep its user configuration outside the target checkout")
    path = enrollment(common)
    if args.command == "disable":
        path.unlink(missing_ok=True)
        return 0
    if args.command == "enable":
        if (args.profile == "legacy") != (hashlib.sha256(remote.encode()).hexdigest() == LEGACY_ORIGIN):
            raise ValueError("The legacy profile is reserved for its original checkout")
        record = dict(origin=remote, profile=args.profile, install=install_digest())
        if args.profile == "configured":
            target = args.target if args.target is not None else "main"
            git(repo, "check-ref-format", "refs/heads/" + target)
            record["target"] = target
        elif args.target is not None:
            raise ValueError("--target requires the configured profile")
        if path.is_file():
            existing = json.loads(path.read_text(encoding="utf8"))
            if existing["install"] != record["install"]:
                raise ValueError("Existing package pin differs. Run info for compatible transition status.")
        save(path, record)
        print(f"Enabled {remote} locally with {args.profile}")
        if args.profile == "configured":
            print("For the first ticket, add an unstarted workflow status in Linear or choose an existing one. "
                  "Publish its name in .crewtool/project.json under linearStates, "
                  "then run workflow preflight KEY.")
        return 0
    if not path.is_file():
        command = f'python -B "{PACKAGE / "crewtool.py"}" --repo "{repo}"'
        raise ValueError("This checkout needs personal opt-in. Installing Crewtool does not enroll a checkout. "
                         f"Check local enrollment with {command} info. "
                         f"To enroll this checkout, run {command} enable --profile <profile>.")
    record = json.loads(path.read_text(encoding="utf8"))
    profile = profile_name(record["profile"])
    if (record["origin"] != remote or profile not in PROFILES
            or (profile == "legacy") != (hashlib.sha256(remote.encode()).hexdigest() == LEGACY_ORIGIN)):
        raise ValueError("Enrollment no longer matches this checkout")
    if profile == "configured":
        git(repo, "check-ref-format", "refs/heads/" + record["target"])
    current = install_digest()
    previous = record["install"]
    if args.command == "info":
        target = f" targeting {record['target']}" if profile == "configured" else ""
        print(f"{remote} is enabled locally with {profile}{target}")
        print(f"Pinned package {previous}\nCandidate package {current}")
        if previous != current:
            if previous in COMPATIBLE_INSTALLS:
                print(f"After reviewing the candidate, run transition-package {previous} {current}")
            else:
                print("Incompatible package pin. Use the original pinned package for this checkout.")
        return 0
    if args.command == "transition-package":
        if args.previous != previous or args.candidate != current or previous not in COMPATIBLE_INSTALLS:
            raise ValueError("Package transition refused. Run info to inspect the exact pinned and candidate packages.")
        save(path, dict(record, install=current))
        print(f"Updated the local package pin to {current}")
        return 0
    if previous != current:
        raise ValueError("Crewtool package differs from the local pin. Run info for the recovery action.")
    if args.command == "generate-roster":
        from workflow.roster import generate
        original = Path.cwd()
        try:
            os.chdir(repo)
            target = record["target"] if profile == "configured" else None
            print(generate(target, None, args.preview))
        except RuntimeError as error:
            raise ValueError(str(error)) from None
        finally:
            os.chdir(original)
        return 0
    if args.command in ("intake", "refine"):
        from workflow import intake as journal
        if args.command == "refine":
            return journal.refine(args, remote, common, save)
        return journal.run(args, remote, repo, Path.home(), save)
    if not args.args:
        workflow.error("expected a workflow action")
    if profile == "legacy" and args.args[0] == "admit-repair":
        raise ValueError("A historical repair requires the original private launcher")
    if profile in ("configured", "guarded-npm") and (
        args.args[0] in {"admit-repair", "attest-guarded", "prepare", "authorize"}
        or "--auto-merge" in args.args
    ):
        raise ValueError(f"The {profile} profile supports manual merge and Guarded verification only.")
    if profile == "guarded-npm" and any(legacy_ticket(arg) for arg in args.args):
        raise ValueError("Reserved tickets require the legacy profile.")
    env = dict(os.environ, CREWTOOL_PROFILE=profile)
    if profile == "configured":
        env["CREWTOOL_TARGET"] = record["target"]
    return subprocess.call([sys.executable, "-B", str(PACKAGE / "workflow/run.py"), *args.args],
                           cwd=repo, env=env)


if __name__ == "__main__":
    try:
        if "generate-roster" in sys.argv and not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
