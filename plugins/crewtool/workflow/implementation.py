"""Scoped inputs and reusable evidence for approved implementation workers."""

from pathlib import PurePosixPath
import re

if __package__:
    from . import stages, tier_policy as policy
else:
    import stages
    import tier_policy as policy


def repo_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 512
            and not re.search(r"[\\:\x00-\x1f]", path)
            and all(part and part not in (".", "..") and part.lower() != ".git"
                    for part in path.split("/")))


def entries(revision, paths):
    """Read only exact Git entries. A missing path stays in the comparison."""
    found = dict.fromkeys(paths)
    ordered = sorted(found)
    for start in range(0, len(ordered), 32):
        batch = ordered[start:start + 32]
        raw = policy.git_bytes("--literal-pathspecs", "ls-tree", "-z", revision, "--", *batch)
        for entry in raw.decode().split("\0")[:-1]:
            metadata, path = entry.split("\t", 1)
            if path in found:
                found[path] = metadata
    return found


def rule_paths(paths):
    directories = {PurePosixPath(".")}
    for path in paths:
        directories.update(PurePosixPath(path).parents)
    return sorted({(directory / name).as_posix() for directory in directories
                   for name in ("AGENTS.md", "AGENTS.override.md", "CONTRIBUTING.md")}
                  | {".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"})


def working_changes(paths):
    changed = set()
    paths = sorted(paths)
    for start in range(0, len(paths), 32):
        raw = policy.git_bytes("--literal-pathspecs", "status", "--porcelain=v1", "-z",
                               "--no-renames", "--untracked-files=all", "--", *paths[start:start + 32])
        changed.update(item[3:] for item in raw.decode().split("\0")[:-1])
    return changed.intersection(paths)


def changed_paths(base, head):
    return policy.git_bytes("diff", "--name-only", "--no-renames", "-z", base, head, "--").decode().split("\0")[:-1]


# Extra diagnostics are limited to the published Crewtool unittest layout.
# An unknown project or change goes straight to the complete configured gate.
CREW_SUITE = ("python", "-B", "-m", "unittest", "discover", "-s", "workflow", "-p", "test_run.py")
FOCUS = {
    "run.py": ("GuardedVerification", "ManualReview", "MergeEvidence", "Transcript"),
    "test_run.py": ("GuardedVerification", "ManualReview", "MergeEvidence", "Transcript"),
    "implementation.py": ("GuardedVerification", "Transcript"),
    "project.py": ("RosterConfiguration",),
    "project_schema.py": ("ProjectSchemaTests", "RosterConfiguration"),
}


def focused_command(config, paths):
    if (config.argv != CREW_SUITE or config.cwd != "plugins/crewtool"
            or config.workflow != "crewtool-checks.yml" or config.jobs != ("Crewtool tests",)):
        return None
    names = set()
    for path in paths:
        if path in ("README.md", "CHANGELOG.md"):
            continue
        if not path.startswith("plugins/crewtool/workflow/"):
            return None
        name = path.removeprefix("plugins/crewtool/workflow/")
        if name not in FOCUS and name not in ("stages.py", "test_stages.py"):
            return None
        names.add(name)
    if names & {"stages.py", "test_stages.py"}:
        return (*CREW_SUITE[:-1], "test_stages.py")
    classes = sorted({cls for name in names for cls in FOCUS[name]})
    if classes:
        return (*CREW_SUITE, *(arg for cls in classes for arg in ("-k", cls)))
    return None


def focused_tree(revision):
    """Keep all Git modes, tests, new files and unknown dependencies in the key."""
    raw = policy.git_bytes("ls-tree", "-rz", revision)
    entries = []
    for item in raw.decode().split("\0")[:-1]:
        metadata, path = item.split("\t", 1)
        if path in ("README.md", "CHANGELOG.md") and metadata.startswith("100644 blob "):
            continue
        entries.append(item)
    return stages.checksum(entries)


HANDOFF_COUNTS = dict(inspected=40, dependencies=40, symbols=30, decisions=12, components=20)
HANDOFF_ENTRY_CHARS = 240
HANDOFF_NOTE_CHARS = 400


def context_schema():
    fields = {name: dict(type="array", items=dict(type="string"), description=(
        f"At most {count} entries of {HANDOFF_ENTRY_CHARS} characters each. "
        + ("Use repository-relative paths." if name in {"inspected", "dependencies"} else "")))
        for name, count in HANDOFF_COUNTS.items()}
    limit = f"At most {HANDOFF_NOTE_CHARS} characters."
    fields.update(expansion=dict(type="string", description=limit), blocker=dict(type="string",
                  enum=["", "application", "code-defect", "environment", "dependencies", "scope", "evidence",
                        "provider", "timeout", "workflow"]),
                  resolution=dict(type="string", description=limit))
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def save_context(state, result, *, draft=None):
    incoming = result.get("context")
    if incoming is None:  # Existing transcripts predate the structured handoff.
        return
    def require(ok):
        _validate(ok, "Invalid implementation handoff")

    require(isinstance(incoming, dict) and incoming.keys() == context_schema()["properties"].keys())
    for field, count in HANDOFF_COUNTS.items():
        values = incoming[field]
        require(isinstance(values, list) and len(values) <= count and all(
            isinstance(value, str) and 0 < len(value) <= HANDOFF_ENTRY_CHARS and not set(value) & {"\r", "\n"}
            for value in values))
    for field in ("expansion", "blocker", "resolution"):
        require(isinstance(incoming[field], str) and len(incoming[field]) <= HANDOFF_NOTE_CHARS)
    require(incoming["blocker"] in context_schema()["properties"]["blocker"]["enum"])
    require(bool(result["ok"]) == (not incoming["blocker"]))
    require(result["ok"] or incoming["resolution"].strip())
    paths = incoming["inspected"] + incoming["dependencies"]
    require(all(map(repo_path, paths)))
    snapshot = entries(state["head"], sorted(set(paths) | set(rule_paths(paths))))
    data = dict(approval=state["approval"], phase=state["phase"], notes=incoming, entries=snapshot)
    if state["phase"] == "implementation":
        dirty = working_changes(snapshot) if draft is None else snapshot.keys() & draft.keys()
        data["draftInputs"] = sorted(dirty)
    state["implementationContext"] = dict(data=data, digest=stages.checksum(data))


def _validate(condition, message):
    if not condition:
        raise ValueError(message)


def discovery(state, changed, draft):
    approved = state["plan"]["paths"]
    record = state.get("implementationContext", {})
    prior = record.get("data")
    if prior and prior["approval"] == state["approval"]:
        _validate(stages.checksum(prior) == record["digest"], "Implementation handoff changed")
    else:
        prior = None
    notes = prior["notes"] if prior else {}
    seeds = sorted({*approved, *changed, *(draft or ()), *notes.get("dependencies", [])})
    rules = rule_paths(seeds + notes.get("inspected", []))
    previous = prior["entries"] if prior else {}
    current = entries(state["head"], set(rules) | previous.keys())
    draft_paths = set(draft or ())
    invalid = {path for path in previous if current[path] != previous[path]}
    if prior and prior["phase"] == "implementation":
        # Older writer handoffs only recorded the committed tree and lacked draft provenance.
        invalid.update(prior.get("draftInputs", notes.get("inspected", ())))
    invalid.update(draft_paths & current.keys())
    return dict(
        approvedPaths=approved, changedPaths=sorted(changed), draftPaths=sorted(draft_paths),
        rules=[path for path in rules if current[path] or path in draft_paths],
        prior={key: value for key, value in notes.items() if value},
        unchangedInspections=[path for path in notes.get("inspected", [])
                              if current[path] and current[path] == previous[path]
                              and path not in invalid and invalid.isdisjoint(rule_paths([path]))],
        invalidatedPaths=sorted(invalid),
    )


def host_checks(tier, paths, launcher, profile):
    if tier == "ui-only":
        return []
    checks = [("archive-units", "test")]
    client_paths = ("src/Reporting/Client/", "tests/Client/")
    client_config = {"package.json", "package-lock.json", ".npmrc"}
    reporting = profile in (None, "legacy")
    if launcher or (reporting and (
            any(path.startswith(client_paths) for path in paths) or client_config.intersection(paths))):
        checks.extend([("archive-build", "build"), ("archive-client", "test:client")])
    return checks


# These exact commands read committed data from one ordinary file. Other
# commands may depend on arbitrary repository, system, or runtime inputs.
INSPECTION = re.compile(
    r"(?:git show HEAD:|git grep -n -a -F -e '[^'\r\n]+' HEAD -- )([\w./-]+)", re.ASCII
)


def inspection_path(command):
    match = INSPECTION.fullmatch(command)
    if match and repo_path(match[1]) and not match[1].startswith("-"):
        return match[1]
    return None


def inspection_inputs(state, commands, environment):
    paths = {command: inspection_path(command) for command in commands}
    blobs = entries(state["head"], {path for path in paths.values() if path})
    return {command: stages.checksum([state["approval"], state["approvedDecision"],
                                      state["worktree"], environment, command, blobs[path]])
            for command, path in paths.items()
            if path and (blobs[path] or "").startswith(("100644 blob ", "100755 blob "))}


def reusable_checks(state, environment):
    records = state.get("inspectionEvidence", [])
    inputs = inspection_inputs(state, {record["data"]["command"] for record in records}, environment)
    checks = []
    for record in records:
        data = record["data"]
        _validate(stages.checksum(data) == record["digest"], "Recorded inspection evidence changed")
        if data["id"] in state["criteria"] and data["input"] == inputs.get(data["command"]):
            checks.append(data)
    return checks


def remember_checks(state, checks, attempted_commands, environment, log):
    inputs = inspection_inputs(state, {check["command"] for check in checks}, environment)
    previous = reusable_checks(state, environment)
    valid = {(item["id"], item["command"]): item for item in previous
             if item["command"] not in attempted_commands}
    for check in checks:
        command = check["command"]
        if command in attempted_commands and command in inputs and len(check["result"]) <= 400:
            data = dict(check, input=inputs[command], log=log, sourceHead=state["head"])
            valid[data["id"], command] = data
    state["inspectionEvidence"] = [dict(data=data, digest=stages.checksum(data))
                                   for data in list(valid.values())[-60:]]
