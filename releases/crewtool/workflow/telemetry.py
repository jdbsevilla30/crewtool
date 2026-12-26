"""Content-free workflow events in the existing private ticket directory."""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import monotonic
from uuid import uuid4


ACTIVE = ContextVar("execution_telemetry", default=None)
FILENAME = "execution-events.jsonl"
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
CATEGORIES = frozenset({
    "application", "approval", "budget", "capability", "code-defect", "configuration",
    "dependencies", "dependency", "environment", "evidence", "hosted", "implementation",
    "existing-test-failure", "flaky-test", "infrastructure", "interrupted", "merge", "permissions", "planning", "provider",
    "request", "requirements", "rework-limit", "scope", "summary", "test-failure", "timeout", "tracker",
    "unclassified", "verification", "worker", "workflow",
})
LARGE_PROMPT_BYTES = 32 * 1024


def category(value):
    return value if isinstance(value, str) and value in CATEGORIES else "workflow"


def stage_label(name):
    return "archive-focused" if name.startswith("archive-focused-") else name


def duration(start):
    return dict(value=round((monotonic() - start) * 1000), source="measured")


def token_usage(usage):
    usage = usage or {}
    return {key: dict(value=value, source="provider_reported")
            if type(value := usage.get(key)) is int and value >= 0
            else dict(value=None, source="unavailable") for key in TOKEN_FIELDS}


def event(name, **fields):
    execution = ACTIVE.get()
    if execution is None or execution["unavailable"]:
        return
    data = dict(schemaVersion=1, timestamp=datetime.now(timezone.utc).isoformat(),
                executionId=execution["id"], ticket=execution["ticket"], event=name,
                phase=execution["phase"], **fields)
    try:
        # A separator before each execution isolates a torn final line from a prior crash.
        with execution["path"].open("a", encoding="utf8", newline="\n") as stream:
            stream.write(("\n" if name == "execution_started" else "") + json.dumps(data) + "\n")
    except OSError:
        execution["unavailable"] = True
        print("Crewtool execution telemetry unavailable for this run.", file=sys.stderr)


def outcome(state):
    if state.get("phase") in ("done", "rejected"):
        return state["phase"]
    if blocker(state):
        return "blocked"
    return {
        "review": "awaiting_approval", "publish": "awaiting_merge", "queued": "queued",
    }.get(state.get("phase"), "checkpointed")


def blocker(state):
    if state.get("blocker"):
        return category(state["blocker"].get("category"))
    if state.get("mergeBlocker"):
        return "merge"
    if state.get("blocked"):
        return "worker"
    if state.get("waiting"):
        return "dependency"
    return None


def checkpoint_saved(folder, state):
    execution = ACTIVE.get()
    if execution is None or folder != execution["path"].parent:
        return
    execution["outcome"] = outcome(state)
    phase = state.get("phase")
    previous = execution["phase"]
    if phase != previous:
        execution["phase"] = phase
        event("phase_transition", fromPhase=previous, toPhase=phase)
    current = blocker(state)
    disposition = state.get("blocker")
    if current != execution["blocker"] or disposition != execution.get("blockerDisposition"):
        execution["blocker"] = current
        execution["blockerDisposition"] = disposition
        if current:
            event("blocker", category=current)
        else:
            event("blocker_cleared")


@contextmanager
def reconciliation_step(step, failure_category):
    start = monotonic()
    try:
        yield
    except Exception as error:
        if not getattr(error, "category", None):
            error.category = failure_category
        context = ACTIVE.get()
        if context and context["action"] == "reconcile-merge" and not getattr(error, "action", None):
            error.action = f"reconcile-merge {context['ticket']}"
        event("reconciliation_step", step=step, outcome="blocked", category=category(error.category),
              durationMs=duration(start))
        raise
    else:
        event("reconciliation_step", step=step, outcome="passed", durationMs=duration(start))


@contextmanager
def execution(folder, ticket, action, state):
    context = dict(id=uuid4().hex, ticket=ticket, action=action, path=folder / FILENAME,
                   phase=state.get("phase"), blocker=blocker(state), outcome=outcome(state),
                   blockerDisposition=state.get("blocker"), unavailable=False)
    token = ACTIVE.set(context)
    start = monotonic()
    try:
        event("execution_started", action=action)
        if state:
            event("checkpoint_recovery", kind="loaded", blocked=bool(context["blocker"]))
        try:
            yield
        except BaseException as error:
            kind = category(getattr(error, "category", "interrupted"
                                    if not isinstance(error, Exception) else context["blocker"]))
            final = "blocked" if context["blocker"] and kind != "request" else "failed"
            event("execution_finished", outcome=final, category=kind, durationMs=duration(start))
            raise
        else:
            event("execution_finished", outcome=context["outcome"], category=context["blocker"],
                  durationMs=duration(start))
    finally:
        ACTIVE.reset(token)


def events(folder):
    try:
        with (Path(folder) / FILENAME).open(encoding="utf8") as stream:
            for line in stream:
                try:
                    data = json.loads(line)
                except ValueError:
                    continue  # Status may read during an append or after an interrupted write.
                if isinstance(data, dict) and data.get("schemaVersion") == 1:
                    yield data
    except OSError:
        return


def summary(folder):
    counts = Counter()
    failures = Counter()
    observed_agent_checks = set()
    observed_host_checks = set()
    pending = set()
    signals = Counter()
    latest = None
    elapsed = 0
    largest_prompt = None
    token_totals = Counter()
    token_samples = Counter()
    for item in events(folder):
        name = item["event"]
        if name == "execution_started":
            counts["executions"] += 1
            pending.add(item["executionId"])
            latest = dict(id=item["executionId"], action=item["action"], outcome="unfinished",
                          phase=item["phase"], durationMs=dict(value=None, source="unavailable"))
        elif name == "execution_finished":
            pending.discard(item["executionId"])
            if latest is not None and latest["id"] == item["executionId"]:
                latest.update(outcome=item["outcome"], phase=item["phase"], durationMs=item["durationMs"])
                if item.get("category"):
                    latest["category"] = item["category"]
            counts["timedExecutions"] += 1
            elapsed += item["durationMs"]["value"]
        elif name == "agent_started":
            counts["agentInvocations"] += 1
            counts["agentRetries"] += item["trigger"] == "retry"
            counts["providerFallbacks"] += item["trigger"] == "provider-fallback"
            counts["modelEscalations"] += item["trigger"] == "reasoning"
            signals["retryAfterCompletedAgentProcess"] += bool(item.get("priorProcessCompleted"))
            signals["escalationReusedProviderAndModel"] += bool(item.get("sameModelEscalation"))
        elif name == "agent_finished":
            counts["agentLaunchRecords"] += item["launchRecorded"]
            prompt_bytes = item["promptBytes"]["value"]
            if prompt_bytes is not None:
                counts["promptSamples"] += 1
                largest_prompt = max(largest_prompt or 0, prompt_bytes)
                signals["largePrompts"] += prompt_bytes >= LARGE_PROMPT_BYTES
            for key, metric in item["tokens"].items():
                if metric["source"] == "provider_reported":
                    token_totals[key] += metric["value"]
                    token_samples[key] += 1
            if item["outcome"] != "passed":
                failures[("agent", item["task"], item.get("category", "worker"))] += 1
            if item["trigger"] == "reasoning" and item["outcome"] != "passed":
                signals["escalationsWithoutSuccessfulResult"] += 1
        elif name == "stage_started":
            counts["stageRetries"] += item["retryCount"] > 0 and not item.get("reconciled")
            signals["stageRerunsAfterChangedInputs"] += bool(item.get("changedInputs"))
        elif name == "stage_finished" and item["outcome"] == "failed":
            failures[("stage", item["stage"], item["category"])] += 1
        elif name == "test_finished":
            counts["testAttempts"] += 1
            if item["outcome"] == "failed":
                failures[("test", item["kind"], item.get("category", "workflow"))] += 1
            if item["source"] == "host" and item.get("testIdentity"):
                identity = item["testIdentity"]
                counts["repeatedHostCheckInputs"] += identity in observed_host_checks
                observed_host_checks.add(identity)
            if item["source"] == "agent" and item["classification"] != "heuristic":
                check = (item["invocationId"], item["kind"])
                signals["repeatedAgentChecksWithinInvocation"] += check in observed_agent_checks
                observed_agent_checks.add(check)
        elif name == "checkpoint_recovery":
            counts["checkpointRecoveries"] += item["kind"] != "loaded"
            counts["checkpointLoads"] += item["kind"] == "loaded"
        elif name == "approval_presentation":
            counts["approvalRequests"] += item["disposition"] == "requested"
            counts["approvalReviewsReused"] += item["disposition"] == "reused"
        elif name == "blocker":
            counts["blockers"] += 1
        elif name == "context_discovery":
            counts["contextDiscoveries"] += 1
        elif name == "phase_transition":
            counts["phaseTransitions"] += 1
    if latest is None:
        return {"source": "unavailable"}
    signals["repeatedFailures"] = sum(value - 1 for value in failures.values() if value > 1)
    recurring = [dict(area=area, operation=operation, category=reason, occurrences=count)
                 for (area, operation, reason), count in failures.most_common(3) if count > 1]
    return dict(latest=latest, counts=counts, countSource="measured", unfinishedExecutions=len(pending),
                executionDurationMs=dict(value=elapsed if counts["timedExecutions"] else None,
                                         source="measured" if counts["timedExecutions"] else "unavailable",
                                         samples=counts["timedExecutions"]),
                largestPromptBytes=dict(value=largest_prompt,
                                        source="measured" if largest_prompt is not None else "unavailable"),
                tokens={key: dict(value=token_totals[key] if token_samples[key] else None,
                                  source="provider_reported" if token_samples[key] else "unavailable",
                                  samples=token_samples[key]) for key in TOKEN_FIELDS},
                indicators=dict(source="heuristic", counts=+signals, recurringFailures=recurring))
