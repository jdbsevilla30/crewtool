"""Trusted local test selection and evidence inputs for the guarded npm profile."""

from fnmatch import fnmatchcase
import json
import re

if __package__:
    from . import implementation, stages, tier_policy as policy
else:
    import implementation
    import stages
    import tier_policy as policy


MANIFEST = ".crewtool/verification.json"
SCRIPT = r"test:[a-z0-9][a-z0-9-]{0,47}"


def affected_change(state):
    """Project the correction range while retaining the approved full-range review."""
    version = state["approval"]
    prior = next((entry for entry in reversed(state.get("reworkHistory", ()))
                  if entry.get("approval", entry.get("cleanApproval")) == version
                  and entry.get("blocked")), None)
    if prior is None:
        return None
    return dict(previousHead=prior["head"],
                correctedPaths=sorted(implementation.changed_paths(prior["head"], state["head"])),
                finding=prior["blocked"][:600])


def focused_stage(name):
    return bool(re.fullmatch(r"archive-focused-[a-z0-9][a-z0-9-]{0,47}", name))


def configuration(path):
    name = path.rsplit("/", 1)[-1].lower()
    return (policy.controlled(path) or path == MANIFEST or name in {
        "package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc",
        ".gitattributes", ".gitmodules", ".node-version", ".nvmrc", "agents.md",
        "agents.override.md", "contributing.md", "yarn.lock", "pnpm-lock.yaml",
    } or ".config." in name or name.endswith((".config", ".lock"))
            or name.startswith((".env", "tsconfig", "jsconfig")))


def matches(path, patterns):
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def patterns(value):
    return (isinstance(value, list) and len(value) <= 100
            and all(implementation.repo_path(item) for item in value))


def script_list(value):
    return (isinstance(value, list) and len(value) <= 24
            and all(isinstance(script, str) and re.fullmatch(SCRIPT, script) for script in value)
            and len(set(value)) == len(value))


def selection(state, paths, profile, tier):
    """A missing, invalid or incomplete base-side policy keeps the full local suite."""
    plan = state.get("plan", {})
    if (profile != "guarded-npm" or tier != "guarded" or state.get("launcherRepair")
            or policy.requires_guarded(state.get("key")) or plan.get("units")
            or plan.get("impact") == "uncertain" or not paths or any(map(configuration, paths))):
        return {}
    base = state["base"]
    metadata = implementation.entries(base, [MANIFEST, "package.json"])
    if any(not value or not value.startswith("100644 blob ") for value in metadata.values()):
        return {}
    try:
        manifest = json.loads(policy.git_bytes("cat-file", "blob", base + ":" + MANIFEST))
        package = json.loads(policy.git_bytes("cat-file", "blob", base + ":package.json"))
    except ValueError:
        return {}
    if (not isinstance(manifest, dict) or manifest.keys() != {"fullSuite", "broadPaths", "checks"}
            or manifest["fullSuite"] is not False or not patterns(manifest["broadPaths"])
            or any(matches(path, manifest["broadPaths"]) for path in paths)):
        return {}
    checks = manifest["checks"]
    if not isinstance(checks, dict) or not 1 <= len(checks) <= 24 or not all(
            re.fullmatch(SCRIPT, script) and patterns(inputs) and inputs for script, inputs in checks.items()):
        return {}
    scripts = package.get("scripts") if isinstance(package, dict) else None
    if not isinstance(scripts, dict) or any(not isinstance(scripts.get(script), str)
                                            or not scripts[script].strip() for script in checks):
        return {}
    affected = [path for path in paths if path != "CHANGELOG.md"]
    if not affected or any(not any(matches(path, inputs) for inputs in checks.values()) for path in affected):
        return {}
    required = set(plan.get("focusedScripts", []))
    if not required <= checks.keys():
        return {}
    return {script: inputs for script, inputs in checks.items()
            if script in required or any(matches(path, inputs) for path in affected)}


def inputs(state, checks, environment, runner):
    """Bind successful check output to all declared inputs and archive configuration."""
    raw = policy.git_bytes("ls-tree", "-r", "-z", state["head"])
    tree = [entry.split(b"\t", 1) for entry in raw.split(b"\0")[:-1]]
    entries = {path.decode(): value.decode() for value, path in tree}
    common = {path: value for path, value in entries.items() if configuration(path)}
    return {script: ["focused-v1", state["worktree"], script, environment, runner, common,
                     {path: value for path, value in entries.items() if matches(path, patterns)}]
            for script, patterns in checks.items()}


def classify(run_check, diagnose):
    """Compare a focused failure with the base and confirm reproducibility before rework."""
    try:
        return run_check()
    except stages.StageFailed as failure:
        if not getattr(failure, "test_signature", None):
            raise
        try:
            diagnose()
        except stages.StageFailed as baseline:
            if getattr(baseline, "test_signature", None) == failure.test_signature:
                failure.category = "existing-test-failure"
                failure.persistent = True
                failure.recommendation = "Resolve the matching base failure or use other approved evidence."
            else:
                failure.recommendation = "Inspect the base probe before attributing the failure to this change."
        else:
            try:
                run_check()
            except stages.StageFailed as repeated:
                if getattr(repeated, "test_signature", None) == failure.test_signature:
                    failure.category = "code-defect"
                    failure.persistent = True
                else:
                    failure.recommendation = "Inspect the differing focused failures before rework."
            else:
                failure.category = "flaky-test"
                failure.recommendation = "Investigate the inconsistent result and retry this focused check."
        raise
