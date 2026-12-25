"""Configuration loaded from the published target branch, never from a draft."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

if __package__:
    from . import implementation, project_schema, stages, tier_policy
else:
    import implementation
    import project_schema
    import stages
    import tier_policy


PROFILE = "configured"
MANIFEST = ".crewtool/project.json"
GUIDANCE = ".crewtool/project.md"
WORKFLOWS = ".github/workflows/"
LINEAR_STATES = ("Ready for AI", "In Progress", "Done")


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class ArchiveCheck:
    name: str
    argv: tuple
    cwd: str
    baseline: str | None = None
    required: bool = True

    @property
    def command(self):
        return shlex.join(self.argv)

    @property
    def stage(self):
        return "archive-check-" + self.name


@dataclass(frozen=True)
class Project:
    argv: tuple
    cwd: str
    workflow: str
    jobs: tuple
    changelog: str | None
    states: tuple
    guidance: str
    digest: str
    checks: tuple[ArchiveCheck, ...] = ()
    linear_project: str | None = None

    @property
    def command(self):
        return shlex.join(self.argv)


def text(value):
    return (isinstance(value, str) and len(value) <= 512
            and not re.search(r"[\x00-\x1f\x7f]", value))


def unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), f"Duplicate settings in {MANIFEST}")
    return values


def archive_check_stage(name):
    return isinstance(name, str) and re.fullmatch("archive-check-" + project_schema.ARCHIVE_CHECK_NAME, name) is not None


def archive_checks(value, argv, base):
    project_schema.validate_archive_checks(value, argv)
    checks = []
    for name, spec in value.items():
        cwd = spec.get("cwd", ".")
        require(cwd == "." or implementation.repo_path(cwd), "Archive check cwd must be repository-relative")
        baseline = spec.get("baseline")
        if baseline:
            try:
                require(tier_policy.git_bytes("cat-file", "-t", baseline).strip() == b"commit",
                        "Archive check baseline must identify a commit")
                tier_policy.git_bytes("merge-base", "--is-ancestor", baseline, base)
            except subprocess.CalledProcessError as error:
                raise ValueError("Archive check baseline must be available in published target history") from error
        checks.append(ArchiveCheck(name, tuple(spec["command"]), cwd, baseline, spec.get("required", True)))
    return tuple(checks)


def load(base):
    files = implementation.entries(base, [MANIFEST, GUIDANCE])

    def read(path, limit):
        require((files[path] or "").startswith(("100644 blob ", "100755 blob ")),
                f"Expected an ordinary tracked file at {path} on the published target")
        blob = files[path].split()[-1]
        size = int(tier_policy.git_bytes("cat-file", "-s", blob))
        require(size <= limit, f"{path} exceeds {limit} bytes")
        return tier_policy.git_bytes("cat-file", "blob", blob).decode("utf-8-sig")

    config = json.loads(read(MANIFEST, 8192), object_pairs_hook=unique)
    required = {"test", "workflow", "jobs"}
    require(isinstance(config, dict) and required <= config.keys()
            and config.keys() <= required | {"cwd", "changelog", "linearStates", "linearProject", "checks"},
            f"Expected test, workflow and jobs with optional cwd, changelog, linearStates, linearProject and checks in {MANIFEST}")
    selector = project_schema.linear_project(config["linearProject"]) if "linearProject" in config else None
    argv, workflow, jobs = (config[key] for key in ("test", "workflow", "jobs"))
    cwd = config.get("cwd", ".")
    changelog = config.get("changelog")
    states = config.get("linearStates", LINEAR_STATES)
    argv = project_schema.archive_args(argv)
    checks = archive_checks(config.get("checks", {}), argv, base)
    require(cwd == "." or implementation.repo_path(cwd), "cwd must be repository-relative")
    require(changelog is None or (implementation.repo_path(changelog) and not changelog.startswith("-")),
            "changelog must be repository-relative")
    require(isinstance(states, (list, tuple)) and len(states) == 3
            and all(text(name) and name.strip() for name in states) and len(set(states)) == 3,
            "linearStates must contain distinct ready, started and completed state names")
    require(isinstance(workflow, str) and re.fullmatch(r"[a-zA-Z0-9_-]+\.ya?ml", workflow),
            "workflow must be a GitHub Actions workflow filename")
    require(isinstance(jobs, list) and 1 <= len(jobs) <= 24
            and all(text(name) and name.strip() for name in jobs) and len(set(jobs)) == len(jobs),
            "jobs must contain distinct GitHub Actions job names")
    directories = list(dict.fromkeys(directory for directory in (cwd, *(check.cwd for check in checks))
                                     if directory != "."))
    paths = [WORKFLOWS + workflow, *directories]
    entries = implementation.entries(base, paths)
    require((entries[paths[0]] or "").startswith("100644 blob "),
            f"Publish an ordinary workflow file at {paths[0]}")
    require(all((entries[directory] or "").startswith("040000 tree ") for directory in directories),
            "Configured cwd is missing from the published target")
    guidance = read(GUIDANCE, 16000) if files[GUIDANCE] else ""
    receipt = stages.checksum([files, entries[paths[0]]])
    return Project(argv, cwd, workflow, tuple(jobs), changelog, tuple(states), guidance, receipt, checks, selector)


def protected(path):
    path = path.lower()
    # Keep verification policy and archive construction out of ticket diffs.
    return (path in {".crewtool", ".github"}
            or path.startswith((".crewtool/", ".github/"))
            or path.rsplit("/", 1)[-1] == ".gitattributes")


def allowed_paths(paths, approved):
    return (isinstance(paths, list) and bool(paths) and isinstance(approved, list)
            and all(implementation.repo_path(path) and path in approved and not path.startswith("-")
                    and not any(part.endswith((" ", ".")) for part in path.split("/"))
                    and not protected(path) for path in paths))


def executable(name, path):
    for directory in map(Path, path.split(os.pathsep)):
        if directory.is_absolute():
            found = shutil.which(str(directory / name))
            if found:
                return found
    return None
