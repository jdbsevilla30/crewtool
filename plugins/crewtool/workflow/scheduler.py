"""Per-ticket scheduling. Workers own their cwd and never switch the caller's branch."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

if __package__:
    from . import run as w
else:
    import run as w


def read(folder):
    path = folder / "state.json"
    return w.decisions.checkpoint(json.loads(path.read_text(encoding="utf8"))) if path.exists() else {}


@contextmanager
def lock(folder, name="running"):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Kernel locks are released even on process death. Never unlink the inode.
    with (folder / (name + ".lock")).open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise FileExistsError(f"{folder.name} already running") from exc
        yield


def dependencies(t):
    return {r["issue"]["identifier"]: r["issue"]["state"]["type"]
            for r in t["inverseRelations"]["nodes"] if r["type"] == "blocks"}


def valid(key):
    w.require(re.fullmatch("[A-Z][A-Z0-9]*-[1-9][0-9]*", key), "Invalid Linear ID")


def queued(folder, a, s):
    t = w.ticket(a.key)
    target = w.target_branch()
    configured = w.crewtool_profile() == w.project.PROFILE
    if configured:
        w.require(not getattr(a, "auto_merge", False) and not s.get("auto"),
                  "The configured profile requires manual merge")
    else:
        w.eligible(t, "Ready for AI", a.key, intake=True)
    deps = dependencies(t)
    for key in deps:
        valid(key)
    if not s:
        s = dict(key=a.key, phase="queued", auto=a.auto_merge, repo=w.origin(),
                 parallel=a.parallel)
    w.require(s["repo"] == w.origin(), "Origin changed")
    base = w.fetch_main(folder)
    if getattr(a, "launcher_base", None) and base != a.launcher_base:
        w.require_published_launcher(base)
    config = w.project_config(base) if configured else None
    ready = w.check_intake(t, a.key, config) if config else "Ready for AI"
    if s.get("target"):
        w.require(s["target"] == target, "Queued target changed")
    s.update(target=target)
    s.update(dependencies=list(deps), waiting=[], merges=[])
    recovery = []
    for key, status in deps.items():
        if status != "completed":
            s["waiting"].append(key)
            continue
        try:
            prior = read(folder.parent / key)
            if (status == "completed" and prior.get("phase") in ("publish", "closing")
                    and "number" in prior and not prior.get("revalidatingPR")):
                worker(folder.parent, SimpleNamespace(action="reconcile", key=key))
                prior = read(folder.parent / key)
            if prior and prior["phase"] != "done":
                s["waiting"].append(key)
            elif prior:
                w.require(prior["repo"] == s["repo"], "Different dependency repository")
                w.require(prior.get("target", "main") == target, "Different dependency target")
                s["merges"].append(prior["mergeSHA"])
            else:
                prs = w.gh("pr", "list", "-R", s["repo"], "--base", target,
                           "--head", "feature/" + key, "--state", "merged",
                           "--json", "mergeCommit,isCrossRepository")
                if len(prs) == 1 and not prs[0]["isCrossRepository"]:
                    s["merges"].append(prs[0]["mergeCommit"]["oid"])
                else:
                    s["waiting"].append(key)
        except (OSError, RuntimeError, ValueError, KeyError, w.subprocess.TimeoutExpired) as error:
            s["waiting"].append(key)
            recovery.append(f"{key}: {w.operator_error(error) if hasattr(w, 'operator_error') else w.redact(str(error))}")
    s["dependencyRecovery"] = recovery
    w.save(folder, s)
    if s["waiting"]:
        for detail in recovery:
            print("Prerequisite recovery", detail)
        print(a.key, "waiting for confirmed merges", *s["waiting"], f"then resume {a.key}")
        return
    w.eligible(t, ready, a.key)
    root = folder.parent.parent.parent
    tree = root.parent / (root.name + "-worktrees") / a.key
    branch = "feature/" + a.key
    w.require(branch != target, "Ticket branch conflicts with target")
    w.require(not tree.exists(), f"Existing path {tree}")
    w.require(not w.git("ls-remote", "--heads", "origin", "refs/heads/" + branch),
              "Remote ticket branch exists")
    for sha in s["merges"]:
        w.git("merge-base", "--is-ancestor", sha, base)
    s.update(phase="creating", worktree=str(tree), base=base, head=base,
             target=target, branch=branch, status=ready, inputs=w.fingerprint(t),
             ticketContract=w.decisions.ticket_contract(t),
             approval=None, revision=0, sessions=[], transitions=[])
    if config:
        s["project"] = config.digest
    w.save(folder, s)


def worker(root, a):
    # Windows spawn creates a fresh stdout for each parallel worker.
    if os.name == "nt" and hasattr(w.sys.stdout, "reconfigure"):
        w.sys.stdout.reconfigure(encoding="utf-8")
    valid(a.key)
    w.require(a.action == "/project-plan" or not getattr(a, "auto_merge", False),
              "Select merge mode only at entry")
    folder = root / a.key
    original = Path.cwd()
    with lock(folder), w.execution.ownership(folder), w.providers.probe_scope():
        if (folder / "running").exists():
            raise FileExistsError("Legacy running lock exists")
        s = read(folder)
        if s.get("worktree"):
            baseline = None if a.action == "replan-on-target" else getattr(a, "launcher_base", None)
            w.project_contract(s, base=baseline)
        if getattr(a, "retry_stage", None):
            w.stages.Recovery(folder, s, w.save, w.redact, a.retry_stage).validate_retry(s.get("phase"))
        if a.action == "wake" and s.get("phase") != "queued":
            return
        if a.action == "/project-plan":
            if s and s["phase"] != "queued":
                w.require(s["key"] == a.key and (not a.auto_merge or s["auto"]),
                          "Wrong ticket or changed merge mode")
                if s["phase"] == "review":
                    w.show(folder, s)
                    return
                if s["phase"] in w.ACTIVE | {"done"}:
                    w.validate_history(s)
                    tier = w.restore_approval(folder, s)
                    print(a.key, "Already approved", s["approval"], s["phase"], tier or "",
                          w.brief_path(folder, s), s.get("blocked") or "")
                    if s.get("awaitingStart"):
                        print("Approved. Start with implement", a.key, s["awaitingStart"])
                    elif tier is None and s["phase"] != "done" and "number" not in s:
                        print("Untiered approval. Review workflow/usage.md before attest-guarded or revise.")
                    elif s["phase"] != "done":
                        print("Continue with python -B workflow/run.py resume", a.key)
                    return
                if s["phase"] in ("planning", "creating"):
                    print(a.key, "Saved", s["phase"], "checkpoint. Continue with resume", a.key)
                    return
            w.require(not s or (s["phase"] == "queued" and s["key"] == a.key),
                      "Existing run. Use resume.")
            w.require(not s or not a.auto_merge or s["auto"], "Cannot change merge mode")
        else:
            w.require(s and s["key"] == a.key, "Missing checkpoint")
        if getattr(a, "plan_only", False) and s.get("approval") and s["phase"] != "review":
            w.require(a.value == s["approval"] and getattr(a, "tier", None) in
                      (None, s.get("decision", {}).get("tier")), "Wrong version or tier")
            print("Approval already recorded. No execution started.")
            return
        if a.action == "approve" and s["phase"] != "review":
            w.require(s["phase"] in w.ACTIVE | {"done"} and a.value == s.get("approval")
                      and getattr(a, "tier", None) in (None, s.get("decision", {}).get("tier")),
                      "Wrong version or blocked")
            if getattr(a, "rework", False):
                w.require(any(entry.get("cleanApproval") == a.value for entry in s.get("reworkHistory", ())),
                          "Approval is already saved. Use rework to correct the current unpublished implementation.")
            a = SimpleNamespace(**dict(vars(a), action="resume", value=None))
        if not s or s["phase"] == "queued":
            w.require(a.action in ("/project-plan", "wake", "resume"), "Still queued")
            queued(folder, a, s)
            s = read(folder)
            if s["phase"] == "queued":
                return
        if a.action in ("resume", "reconcile") and s["phase"] == "done":
            print(a.key, "Already done", s.get("mergeSHA", ""))
            return
        tree = Path(s["worktree"])
        w.require(s["branch"] == "feature/" + a.key, "Unexpected ticket branch")
        if a.action == "reconcile":
            w.require(s["phase"] in ("publish", "closing"), "Dependency phase changed")
        if s["phase"] == "creating":
            creation = w.stages.Recovery(folder, s, w.save, w.redact, getattr(a, "retry_stage", None))
            creation.validate_retry(s["phase"])
            creation_input = [s["repo"], str(tree), s["branch"], s["base"]]
            if not tree.exists():
                def create():
                    w.git("worktree", "add", "--no-track", "-b", s["branch"], str(tree), s["base"])

                w.require(not creation.completed("worktree-create", creation_input),
                          "The assigned worktree disappeared. Inspect its Git registration.")
                creation.run("worktree-create", creation_input, create)
        try:
            os.chdir(tree)
            w.require(Path(w.git("rev-parse", "--git-common-dir")).resolve() == root.parent
                      and not w.git("rev-parse", "--show-prefix")
                      and w.git("branch", "--show-current") == s["branch"]
                      and w.origin() == s["repo"], "Wrong ticket checkout")
            if a.action == "reconcile":
                w.reconcile_done(folder, s)
                return
            if s["phase"] == "creating":
                w.check(s)
                creation.reconcile("worktree-create", creation_input, None)
                creation.require_retry_reached()
                s["phase"] = "planning"
                w.save(folder, s)
                a = SimpleNamespace(**dict(vars(a), retry_stage=None))
            w.workflow(folder, a)
        finally:
            os.chdir(original)
        return read(folder)["phase"]


def dispatch(root, jobs, limit):
    errors = []
    if len(jobs) == 1:
        worker(root, jobs[0])
    elif jobs:
        with ProcessPoolExecutor(max_workers=min(limit, len(jobs))) as pool:
            futures = {pool.submit(worker, root, job): job.key for job in jobs}
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as exc:
                    errors.append(f"{futures[future]}: {w.redact(str(exc))}")
    w.require(not errors, "\n".join(errors))


def status(root, key):
    """Read the atomic checkpoint without credentials, a worker, or a model session."""
    valid(key)
    folder = root / key
    s = read(folder)
    if not s and w.execution.read(folder, "preflight"):
        print(key, "Blocked before ticket creation. Correct preflight and retry the original command.")
        return
    w.require(s.get("key") == key, "Missing or unexpected checkpoint")
    try:
        with lock(folder):
            s = read(folder)
        owned = False
    except FileExistsError:
        owned = True
        s = read(folder)
    print(key, s["phase"], s.get("version", ""))
    print("Current head", s.get("head") or "pending")
    if w.execution.status(folder, s):
        return
    if not owned and w.decisions.correctable_after_extension(s, w.execution.ceilings(folder, w.execution.read(folder, "control"))):
        print("Correction budget extended. Recovery: rework", key, s["approval"])
        return
    if s.get("awaitingStart"):
        print("Approved. No implementation started. Recovery: implement", key, s["awaitingStart"])
        return
    deferred = [item for item in s.get("findings", {}).values() if item["class"] == "B"]
    if deferred:
        print("Separate follow-up candidates:", len(deferred))
        for item in deferred:
            print(w.redact(item["observation"]))
    records = s.get("stages", {})
    identity = w.stages.checkpoint_identity(s)
    name = s.get("currentStage")
    record = records.get(name, {})
    if record.get("checkpoint") != identity:
        name, record = None, {}
        legacy = [(stage, entry) for stage, entry in records.items()
                  if "checkpoint" not in entry and entry.get("status") in ("running", "failed")
                  and w.stages.stage_allowed(s["phase"], stage)]
        if legacy:
            name, record = next((item for item in reversed(legacy) if item[1]["status"] == "running"),
                                legacy[-1])
    for stage, entry in records.items():
        if entry["status"] == "completed":
            print(stage, "completed attempts", entry["attempts"])
    if owned:
        print("Active stage", name if record.get("status") == "running" else s["phase"])
    elif s.get("pendingReplan"):
        pending = s["pendingReplan"]
        print("Recovery: replan-on-target", key, pending["approval"], pending["target"])
    elif name and record.get("status") in ("failed", "running"):
        if record["status"] == "running":
            print("Interrupted stage", name)
        if record.get("action"):
            print(w.redact(record.get("error", name)))
            print("Recovery:", record["action"])
        elif name == "commit" and s.get("pendingTree"):
            print("Recovery: resume", key)
        else:
            recovery = w.stages.Recovery(folder, s, w.save, w.redact)
            print(w.redact(str(recovery.blocked(
                name, record, exhausted=record["attempts"] >= w.stages.MAX_ATTEMPTS,
                persistent=record.get("persistent") or record.get("category") == "application"))))
    elif s.get("pendingDraft") or s.get("pendingTree"):
        print("Saved unstaged draft. Read-only review pending." if s.get("pendingDraft")
              else "Saved staged tree. Commit recovery pending.")
        print("Recovery: resume", key)
    elif s["phase"] == "review" and s.get("blocked"):
        print(w.redact(s["blocked"]))
    elif s["phase"] in w.ACTIVE | {"planning", "creating", "queued"}:
        print("Recovery: resume", key)


def schedule(a):
    root = Path(w.git("rev-parse", "--git-common-dir")).resolve() / "ticket-runs"
    keys = list(dict.fromkeys(a.keys))
    w.require(a.action == "/project-plan" or len(a.keys) == 1,
              "Decisions apply to exactly one ticket")
    if a.action in w.execution.CONTROL:
        key = keys[0]
        valid(key)
        folder = root / key
        w.require(read(folder).get("key") == key, "Missing or unexpected checkpoint")
        print(w.execution.control(folder, a.action, a.value, lock))
        return
    if a.action == "status":
        status(root, keys[0])
        return
    jobs = [SimpleNamespace(**vars(a), key=k) for k in keys]
    dispatch(root, jobs, a.parallel)
    if a.action == "/project-plan":
        return
    s = read(root / keys[0])
    if s["phase"] == "done":
        waiting = []
        skipped = 0
        for folder in root.iterdir():
            if folder.is_dir() and (folder / "state.json").exists():
                try:
                    state = read(folder)
                except (OSError, ValueError):
                    skipped += 1
                    continue
                if state.get("phase") == "queued" and keys[0] in state.get("dependencies", ()):
                    waiting.append(SimpleNamespace(key=folder.name, action="wake", value=None,
                                                   launcher_base=getattr(a, "launcher_base", None)))
        if skipped:
            print(f"Skipped {skipped} unreadable checkpoint(s). Inspect local checkpoint diagnostics before retrying.")
        try:
            dispatch(root, waiting, s.get("parallel", 2))
        except Exception as error:
            print(f"Dependent processing deferred. Repeat resume {keys[0]}.")
            print(w.redact(str(error)))
