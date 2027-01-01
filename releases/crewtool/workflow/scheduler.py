"""Per-ticket scheduling. Workers own their cwd and never switch the caller's branch."""
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

if __package__:
    from . import merge_recovery, run as w
else:
    import merge_recovery
    import run as w


MERGE_WAKE_LIMIT = 8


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


def save_blocker(folder, state, category, cause, recommendation, action, *, stage=None):
    record = dict(phase=state["phase"], category=category, cause=w.redact(cause)[:600],
                  recommendation=w.redact(recommendation)[:600], action=action,
                  safeWork="Inspect the saved checkpoint and continue independent tickets.")
    record["checkpoint"] = w.stages.checkpoint_identity(state)
    if stage:
        record["stage"] = stage
    if state.get("blocker") == record:
        return f"{state['key']}: Same blocker at {stage or state['phase']}. Recovery: {action}."
    state["blocker"] = record
    w.save(folder, state)
    return w.stages.format_blocker(record)


@contextmanager
def checkpoint_failures(folder):
    try:
        yield
    except (RuntimeError, OSError, ValueError, w.subprocess.TimeoutExpired) as error:
        state = read(folder)
        if not state or getattr(error, "category", None) == "request":
            raise
        key = state["key"]
        stage = getattr(error, "stage", None)
        record = state.get("stages", {}).get(stage)
        cause = getattr(error, "cause", str(error))
        if record:
            recommendation, action = w.stages.stage_recovery(key, stage, record)
            category = record.get("category", "interrupted")
            cause = f"{stage}: {record.get('error', 'Execution interrupted')}"
            recommendation = record.get("recommendation") or recommendation
        else:
            category = getattr(error, "category", None) or (
                "permissions" if isinstance(error, PermissionError) else
                "interrupted" if isinstance(error, (TimeoutError, w.subprocess.TimeoutExpired)) else "workflow")
            recommendation = getattr(error, "recommendation", None) or "Resolve the reported condition in the saved phase"
            action = getattr(error, "action", None) or f"resume {key}"
        error.blocker_summary = save_blocker(folder, state, category, cause, recommendation, action, stage=stage)
        raise


def cycle_from(root, state):
    """Look for a cycle reachable through known unfinished checkpoints."""
    start = state["key"]
    examined = set()
    active = {}
    path = []

    def next_dependencies(key):
        try:
            candidate = state if key == start else read(root / key)
        except (OSError, ValueError):
            return iter(())
        if candidate.get("repo") != state["repo"] or candidate.get("phase") == "done":
            return iter(())
        return iter(candidate.get("waiting", candidate.get("dependencies", ())))

    stack = [(start, next_dependencies(start))]
    active[start] = 0
    path.append(start)
    while stack:
        key, children = stack[-1]
        child = next(children, None)
        if child is None:
            examined.add(key)
            del active[key]
            path.pop()
            stack.pop()
            continue
        valid(child)
        if child in active:
            return path[active[child]:] + [child]
        if child not in examined:
            active[child] = len(path)
            path.append(child)
            stack.append((child, next_dependencies(child)))
    return []


def queued(folder, a, s):
    if not s:
        s = dict(key=a.key, phase="queued", auto=a.auto_merge, repo=w.origin(),
                 parallel=a.parallel, dependencies=[])
        w.save(folder, s)
    w.require(s["repo"] == w.origin(), "Origin changed")
    target = w.target_branch()
    config = None
    if w.crewtool_profile() == w.project.PROFILE:
        w.require(not s["auto"], "The configured profile requires manual merge")
        base = getattr(a, "launcher_base", None) or w.fetch_main(folder)
        config = w.project_config(base)
    t = w.ticket(a.key)
    ready = w.check_intake(t, a.key, config)
    deps = dependencies(t)
    for key in deps:
        valid(key)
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
                if "rewriteEvidence" in prior or "rewriteDigest" in prior:
                    w.require(prior["key"] == key and prior["target"] == target, "Unexpected recovered dependency")
                    s["merges"].append(merge_recovery.confirmed_merge(folder.parent / key, prior))
                else:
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
    s["dependencyCycle"] = cycle_from(folder.parent, s)
    w.save(folder, s)
    if s["dependencyCycle"]:
        print(save_blocker(folder, s, "dependency", "Dependency cycle " + " → ".join(s["dependencyCycle"]),
                           "Correct the cyclic blocking relations", f"resume {a.key}"))
        return
    if s["waiting"]:
        for detail in recovery:
            print("Prerequisite recovery", detail)
        print(save_blocker(folder, s, "dependency", "Waiting for confirmed merges " + ", ".join(s["waiting"]),
                           "Confirm the listed prerequisite merges, then resume this ticket", f"resume {a.key}"))
        return
    w.eligible(t, ready, a.key)
    base = w.fetch_main(folder)
    if getattr(a, "launcher_base", None) and base != a.launcher_base:
        w.require_published_launcher(base)
    if config:
        w.require(w.project_config(base).digest == config.digest,
                  "Published project configuration changed while queuing. Retry planning.")
    elif "project" in s:
        raise RuntimeError("Resume this checkpoint using the configured profile")
    root = folder.parent.parent.parent
    tree = root.parent / (root.name + "-worktrees") / a.key
    branch = "feature/" + a.key
    w.require(branch != target and not tree.exists(), f"Unsafe branch or existing path {tree}")
    w.require(not w.git("ls-remote", "--heads", "origin", "refs/heads/" + branch),
              "Remote ticket branch exists")
    for sha in s["merges"]:
        w.git("merge-base", "--is-ancestor", sha, base)
    s.update(phase="creating", worktree=str(tree), base=base, head=base,
             target=target, branch=branch, status=ready, inputs=w.fingerprint(t),
             ticketContract=w.decisions.ticket_contract(t),
             materialInputs=w.material_fingerprint(t), requirementsInputs=w.requirements_fingerprint(t),
             approval=None, revision=0, sessions=[], transitions=[])
    if config:
        s["project"] = config.digest
    s.pop("blocker", None)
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
    with lock(folder):
        if (folder / "running").exists():
            raise FileExistsError(f"Legacy running lock exists. Confirm no worker is active before "
                                  f"clearing the lock, then run resume {a.key}.")
        state = read(folder)
        with w.execution.ownership(folder), w.providers.probe_scope(), w.telemetry.execution(folder, a.key, a.action, state):
            return locked_worker(root, folder, a, original, state)


def locked_worker(root, folder, a, original, s):
    with checkpoint_failures(folder):
        if s.get("worktree"):
            w.project_contract(s)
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
                          w.brief_path(folder, s))
                    if s.get("awaitingStart"):
                        print("Approved. Start with implement", a.key, s["awaitingStart"])
                    elif tier is None and s["phase"] != "done" and "number" not in s:
                        print("Untiered approval. Review workflow/usage.md before attest-guarded or revise.")
                    elif s.get("blocker"):
                        print("Saved blocker. Recovery:", s["blocker"]["action"])
                    elif s["phase"] != "done":
                        print("Continue with python -B workflow/run.py resume", a.key)
                    return
                if s["phase"] in ("planning", "creating"):
                    action = s.get("blocker", {}).get("action", f"resume {a.key}")
                    print(a.key, "Saved", s["phase"], "checkpoint. Continue with", action)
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
            if not (s["phase"] in w.ACTIVE | {"done"} and a.value == s.get("approval")
                    and getattr(a, "tier", None) in (None, s.get("decision", {}).get("tier"))):
                raise w.stages.StageFailed("Wrong version or blocked. See status " + a.key + ".",
                                           category="request")
            if getattr(a, "rework", False) and not any(
                    entry.get("cleanApproval") == a.value for entry in s.get("reworkHistory", ())):
                raise w.stages.StageFailed(
                    "Approval is already saved. Use rework to correct the current unpublished implementation.",
                    category="request")
            a = SimpleNamespace(**dict(vars(a), action="resume", value=None))
        if not s or s["phase"] == "queued":
            w.require(a.action in ("/project-plan", "wake", "resume"), "Still queued")
            queued(folder, a, s)
            s = read(folder)
            if s["phase"] == "queued":
                return
        if a.action in ("resume", "reconcile", "recover-merge", "reconcile-merge") and s["phase"] == "done":
            print(a.key, "Already done", s.get("mergeSHA", ""))
            return
        tree = Path(s["worktree"])
        w.require(s["branch"] == "feature/" + a.key, "Unexpected ticket branch")
        if a.action == "recover-merge":
            w.require(s["phase"] == "publish" and s["key"] == a.key,
                      "Recovery requires a published ticket awaiting confirmation")
        if a.action in ("reconcile", "reconcile-merge"):
            w.require(s["phase"] in ("publish", "closing"), "Dependency phase changed")
        if s["phase"] == "creating" and not tree.exists():
            if a.action == "resume":
                base = w.fetch_main(folder)
                if getattr(a, "launcher_base", None) and base != a.launcher_base:
                    w.require_published_launcher(base)
                w.project_contract(s, base=base)
                s.update(base=base, head=base)
                w.save(folder, s)
            w.git("worktree", "add", "--no-track", "-b", s["branch"], str(tree), s["base"])
        try:
            os.chdir(tree)
            w.require(Path(w.git("rev-parse", "--git-common-dir")).resolve() == root.parent
                      and not w.git("rev-parse", "--show-prefix")
                      and w.git("branch", "--show-current") == s["branch"]
                      and w.origin() == s["repo"], "Wrong ticket checkout")
            if a.action == "reconcile":
                w.reconcile_done(folder, s)
                return
            if a.action == "reconcile-merge":
                w.reconcile_merge(folder, s)
                if s.pop("blocker", None):
                    w.save(folder, s)
                return
            if a.action == "recover-merge":
                merge_recovery.recover(folder, s, int(a.value), a.retry_stage)
                return
            if s["phase"] == "creating":
                w.check(s)
                s["phase"] = "planning"
                w.save(folder, s)
            with w.measure_work():
                w.workflow(folder, a)
        finally:
            os.chdir(original)
        current = read(folder)
        if (current.get("blocker") and not (current["phase"] == "review" and current.get("blocked"))
                and (current["phase"] != s["phase"] or a.action == "resume"
                     or current.get("lastRevision") != s.get("lastRevision"))):
            current.pop("blocker")
            w.save(folder, current)
        return current["phase"]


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
                    errors.append(f"{futures[future]}: {w.operator_error(exc)}")
    w.require(not errors, "\n".join(errors))


def model_usage(sessions):
    phases = {}
    for record in sessions:
        phase = record.get("kind", record["phase"])
        summary = phases.setdefault(phase, dict(sessions=0, promptBytes=0, promptSamples=0))
        summary["sessions"] += 1
        if "routingTier" in record:
            summary["routingUnits"] = summary.get("routingUnits", 0) + record["routingUnits"]
            routes = summary.setdefault("routes", {})
            route = "/".join(w.redact(record[key]) for key in ("routingTier", "provider", "model", "effort"))
            routes[route] = routes.get(route, 0) + 1
        size = record.get("promptBytes")
        if type(size) is int and size >= 0:
            summary["promptBytes"] += size
            summary["promptSamples"] += 1
        exit_code = record.get("exit")
        if type(exit_code) is not int or exit_code != 0:
            continue
        for key in w.USAGE_TOKENS:
            value = record.get("usage", {}).get(key)
            if type(value) is int and value >= 0:
                totals = summary.setdefault("tokens", {})
                samples = summary.setdefault("tokenSamples", {})
                totals[key] = totals.get(key, 0) + value
                samples[key] = samples.get(key, 0) + 1
    return phases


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
    name, record = w.stages.current_stage(s)
    if not name:
        # Old checkpoints did not persist stage identity. Only infer a running
        # stage if it is unambiguous within the current phase.
        running = [(stage, entry) for stage, entry in s.get("stages", {}).items()
                   if "checkpoint" not in entry and entry.get("status") == "running"
                   and w.retry_stage_allowed(s["phase"], stage)]
        if len(running) == 1:
            name, record = running[0]
    interrupted = record.get("status") == "running" and not owned
    if owned:
        print("Active stage", name if record.get("status") == "running" else s["phase"])
    elif interrupted:
        _, action = w.stages.stage_recovery(key, name, record)
        print("Interrupted stage", name)
        print("Recovery:", f"resume {key}" if name == "commit" and s.get("pendingTree") else action)
    if s.get("approval"):
        print("Recorded approval", s["approval"], s.get("decision", {}).get("tier", "legacy"))
    if s.get("pendingDraft"):
        print("Saved unstaged draft. Read-only review pending.")
    if s.get("pendingTree"):
        print("Saved staged tree. Commit recovery pending.")
    blocker = s.get("blocker")
    if blocker and ((name and blocker.get("stage") == name and record.get("status") == "completed")
            or blocker["phase"] != s["phase"] or (
            "checkpoint" in blocker and blocker["checkpoint"] != w.stages.checkpoint_identity(s))):
        blocker = None
    if owned or interrupted:
        pass
    elif blocker:
        print(w.redact(w.stages.format_blocker(blocker)))
    elif name and record.get("status") == "failed":
        recommendation, action = w.stages.stage_recovery(key, name, record)
        print(w.redact(f"Blocked at {name} ({record.get('category', 'workflow')}). {record.get('error', '')}"))
        print("Recommendation:", recommendation)
        print("Recovery:", action)
        blocker = True
    elif s["phase"] == "review" and s.get("blocked"):
        print(w.redact(s["blocked"]))
    elif s.get("waiting"):
        print("Waiting for confirmed merges", *s["waiting"])
        cycle = cycle_from(root, s) if s.get("repo") else []
        if cycle:
            print("Dependency cycle", " → ".join(cycle), f"Correct the blocking relations, then resume {key}.")
    for detail in s.get("dependencyRecovery", ()):
        print("Prerequisite recovery", detail)
    if s.get("pendingReplan"):
        pending = s["pendingReplan"]
        print("Recovery: replan-on-target", key, pending["approval"], pending["target"])
    if s.get("number"):
        print("PR", s["number"], s.get("url", ""), s.get("prStatus", "unobserved"),
              "auto-merge", bool(s.get("armed")))
        print("CI", json.dumps(s.get("ci", {}), sort_keys=True))
    if s.get("rewriteEvidence"):
        proof = s["rewriteEvidence"]
        print("Verified after rewrite", proof["head"], "confirmed target merge", proof["merge"])
    if s.get("mergeBlocker") and not (owned or interrupted or blocker):
        print(w.merge_blocker_report(s))
    if s.get("workCounters"):
        totals = dict(s["workCounters"])
        totals["promptBytes"] = sum(record.get("promptBytes", 0) for record in s.get("sessions", []))
        print("Work counters", json.dumps(totals, sort_keys=True))
    if s.get("sessions"):
        print("Model usage", json.dumps(model_usage(s["sessions"]), sort_keys=True, separators=(",", ":")))
    print("Execution summary", json.dumps(w.telemetry.summary(root / key), sort_keys=True, separators=(",", ":")))
    for stage, entry in s.get("stages", {}).items():
        if entry["status"] == "completed":
            print(stage, "completed attempts", entry["attempts"])
    if owned or interrupted:
        return
    if s["phase"] == "review" and not s.get("blocked") and not blocker:
        print(w.approval_command(s) if s.get("plan") else f"Legacy brief. Revise {key} before approval.")
    elif not blocker and not s.get("mergeBlocker") and (s["phase"] in w.ACTIVE
            or s["phase"] in {"queued", "creating", "planning"}):
        print("Continue with", f"resume {key}")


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
    if a.action in ("/project-plan", "recover-merge"):
        return
    merge_event = a.action == "reconcile-merge"
    s = read(root / keys[0])
    if s["phase"] == "done":
        waiting = []
        skipped = 0
        if merge_event:
            print(keys[0], "Confirmed complete", s.get("mergeSHA", ""))
        for folder in sorted(root.iterdir()):
            if folder.is_dir() and (folder / "state.json").exists():
                try:
                    state = read(folder)
                except (OSError, ValueError):
                    skipped += 1
                    continue
                if state.get("phase") == "queued" and keys[0] in state.get("dependencies", ()):
                    if merge_event and (state["repo"] != s["repo"]
                                        or state.get("target", s["target"]) != s["target"]
                                        or keys[0] not in state.get("waiting", state["dependencies"])):
                        continue
                    waiting.append(SimpleNamespace(key=folder.name, action="wake", value=None,
                                                   launcher_base=getattr(a, "launcher_base", None)))
        if skipped:
            print(f"Skipped {skipped} unreadable checkpoint(s). Inspect local checkpoint diagnostics before retrying.")
        if merge_event:
            available = len(waiting)
            if available > MERGE_WAKE_LIMIT:
                print(f"{available - MERGE_WAKE_LIMIT} dependent tickets deferred. Repeat reconcile-merge {keys[0]}.")
                waiting = waiting[:MERGE_WAKE_LIMIT]
            if waiting:
                with w.telemetry.execution(root / keys[0], keys[0], "wake-after-merge", s):
                    w.telemetry.event("reconciliation_dependents", eligible=available, dispatched=len(waiting))
                    with w.telemetry.reconciliation_step("dependents", "dependency"):
                        try:
                            dispatch(root, waiting, min(s.get("parallel", 2), 2))
                        except Exception as error:
                            print(f"Dependent processing deferred. Repeat reconcile-merge {keys[0]}.")
                            print(w.operator_error(error))
        else:
            try:
                dispatch(root, waiting, s.get("parallel", 2))
            except Exception as error:
                print(f"Dependent processing deferred. Repeat {a.action} {keys[0]}.")
                print(w.operator_error(error))
