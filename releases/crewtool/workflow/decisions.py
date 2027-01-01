"""Pure decision rules shared by status and execution. No worker can waive a required gate."""
from hashlib import sha256
import json
import re

if __package__:
    from .stages import StageFailed
else:
    from stages import StageFailed


def identity(parts):
    return sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def findings(state, result):
    """Parse typed lines without changing the provider response contract.

    The required evidence verifier still runs on every successful response.
    A failure can never be turned into success by marking a finding informational.
    """
    report = result["report"]
    context = result.get("context") or {}
    cause = context.get("blocker", "")
    items = []
    for line in report.splitlines():
        if not re.match(r"^Finding [A-E]\s*\|", line):
            continue
        fields = [part.strip() for part in line.split("|", 4)]
        if len(fields) != 5 or not all(fields) or any(len(x) > 400 for x in fields):
            raise StageFailed("Invalid finding record", category="evidence")
        tag, criterion, location, rule, observation = fields
        kind = tag[-1]
        if kind == "A" and (criterion not in state.get("criteria", ())
                            or location not in state.get("plan", {}).get("paths", ())):
            kind = "C"
        if kind == "A" and cause not in ("application", "code-defect"):
            kind = "D"
        items.append((kind, criterion, location, rule, observation))
    if not result["ok"] and not items:
        # Earlier adapters have no typed findings. Keep the existing explicit
        # code-defect gate. Never infer authority to repair from free text.
        kind = {"code-defect": "A", "scope": "C"}.get(cause, "D")
        items.append((kind, "-", "-", report[:200], report[:400]))
    return items


def record_findings(state, result):
    items = findings(state, result)
    state.pop("findingHold", None)
    if not items:
        return None
    records = state.setdefault("findings", {})
    repeated = False
    grouped = set()
    for kind, criterion, location, rule, observation in items:
        rule = " ".join(rule.lower().split())
        key = identity([state["key"], criterion, location, rule])
        if (key, kind) in grouped:
            continue
        grouped.add((key, kind))
        prior = records.get(key)
        if prior and prior["head"] == state["head"] and prior["class"] == kind:
            repeated = repeated or kind == "A"
        records[key] = dict(criterion=criterion, location=location, rule=rule, observation=observation,
                            head=state["head"], base=state["base"], **{"class": kind})
    codes = {item[0] for item in items}
    if re.search(r"^Finding [A-E]\s*\|", result["report"], re.M) and (
            codes.intersection(("C", "D")) or "A" not in codes or repeated):
        state["findingHold"] = [state["head"], state.get("approval")]
    if "D" in codes:
        return "D"
    if "C" in codes:
        return "C"
    if "A" in codes:
        return "duplicate" if repeated else "A"
    return "B" if "B" in codes else "E"


def check_verdict(state, result, verdict):
    if verdict == "duplicate":
        raise StageFailed("Finding already recorded on this revision. Inspect the saved evidence.",
                          category="evidence", persistent=True)
    if verdict in ("A", "C", "D") and result["ok"]:
        raise StageFailed("Blocking finding conflicts with a passing review.", category="evidence",
                          persistent=True)
    if verdict == "C":
        raise StageFailed(result["report"], category="scope", persistent=True,
                          recommendation="Explain the scope delta and obtain a human decision before revising.")
    if verdict in ("B", "E") and not result["ok"]:
        raise StageFailed("Review failed without actionable evidence. Inspect the required checks.",
                          category="evidence", persistent=True)
    if verdict == "D" and (result.get("context") or {}).get("blocker") == "code-defect":
        raise StageFailed(result["report"], category="evidence", persistent=True)


def check_repair(state):
    if state.get("findingHold") == [state.get("head"), state.get("approval")]:
        raise StageFailed("The saved finding does not authorize another correction. Inspect its evidence.",
                          category="evidence", persistent=True)


def writer_delta(reported, actual, prior, approved):
    """Normalize a complete branch inventory only if every draft edit was disclosed."""
    declared = set(reported)
    if (actual and actual < declared and declared <= set(approved)
            and declared - actual <= set(prior)):
        return sorted(actual)
    return reported


ACK = re.compile(r"(?:thanks|thank you)(?: for (?:the )?(?:update|information|heads-up))?[.!\s]*",
                 re.IGNORECASE)


def blockers(ticket):
    return sorted({r["issue"]["identifier"] for r in ticket.get("inverseRelations", {}).get("nodes", ())
                   if r.get("type") == "blocks"})


def ticket_contract(ticket):
    """Versioned semantic inputs. Tracker transitions and merge proof are checked separately."""
    scope = identity([ticket["id"], ticket["title"], (ticket["description"] or "").replace("\r\n", "\n"),
                      blockers(ticket)])
    comments = sorted((c["id"], c["body"].replace("\r\n", "\n")) for c in ticket["comments"]["nodes"]
                      if not ACK.fullmatch(c["body"].strip()))
    return dict(schema=1, scope=scope, discussion=identity(comments),
                owner=(ticket["assignee"] or {}).get("id"))


def validate_status(ticket, expected, states):
    kinds = dict(zip(states, ("unstarted", "started", "completed")))
    kind = kinds.get(expected)
    matches = [s["type"] for s in ticket.get("team", {}).get("states", {}).get("nodes", ())
               if s["name"] == expected]
    if not kind or ticket["state"].get("type") != kind or (matches and matches != [kind]):
        raise StageFailed("Wrong ticket or status type. Check the team's workflow mapping.",
                          category="tracker")


def checkpoint(state):
    """Accept unversioned v1. Upgrade on the next successful owner write only."""
    if (not isinstance(state, dict) or type(state.get("checkpointSchema", 1)) is not int
            or state.get("checkpointSchema", 1) not in (1, 2)):
        raise ValueError("Unsupported checkpoint schema. Preserve the saved state.")
    if "ticketContract" in state and (not isinstance(state["ticketContract"], dict)
                                      or state["ticketContract"].get("schema") != 1):
        raise ValueError("Unsupported ticket contract")
    return state


def retry_matches(state, name, checkpoint):
    record = state.get("stages", {}).get(name, {})
    if record.get("status") not in ("failed", "running"):
        return False
    if "checkpoint" in record and record["checkpoint"] != checkpoint:
        return False
    current = state.get("currentStage")
    if (name == "delivery-review" and current == "delivery-report"
            and "delivery-report" not in state["stages"] and state["phase"] == "delivery"
            and not (state.get("local") or {}).get("publicationAssessment")):
        # The pre-report delivery gate was renamed. Its checkpoint must still match.
        return record.get("checkpoint") == checkpoint
    return not current or name == current


def suspend_retry(state):
    name = state.get("currentStage")
    record = state.get("stages", {}).get(name, {})
    if record.get("status") in ("failed", "running") and "checkpoint" in record:
        return dict(name=name, checkpoint=record["checkpoint"], input=record["input"])


def restore_retry(state, saved, checkpoint, compatible=None):
    if not saved:
        return
    name = saved["name"]
    record = state.get("stages", {}).get(name, {})
    original = saved["checkpoint"]
    if (original != record.get("checkpoint") or saved["input"] != record.get("input")
            or record.get("status") not in ("failed", "running") or original[:3] != checkpoint[:3]):
        return
    if original != checkpoint:
        # Only a pending, approval-independent command may carry its retry forward.
        if not name.startswith("archive-") or compatible is None or compatible(name) != saved["input"]:
            return
        record["checkpoint"] = checkpoint
        for pending in state.get("stageFailures", {}).get(name, {}).values():
            if pending.get("input") == saved["input"] and pending.get("checkpoint") == original:
                pending["checkpoint"] = checkpoint
    state["currentStage"] = name


def planning_ticket(ticket):
    """Only planning consumes the discussion. The host owns tracker routing and identity."""
    view = {k: ticket[k] for k in ("identifier", "url", "state", "title", "description")}
    comments = [c for c in ticket["comments"]["nodes"] if not ACK.fullmatch(c["body"].strip())]
    relations = [r for r in ticket["inverseRelations"]["nodes"] if r.get("type") == "blocks"]
    if comments:
        view["comments"] = comments
    if relations:
        view["inverseRelations"] = relations
    return view


def validate_retry(state, name, allowed, current):
    if name is None:
        return
    if not allowed(state.get("phase"), name):
        raise StageFailed("Retry stage does not belong to the saved phase", category="request")
    if not retry_matches(state, name, current):
        raise StageFailed(f"{name} is not awaiting a retry at this checkpoint", category="request")

def start_approved(state, version, verify_approval, verify_worktree, guard):
    if not version or state.get("awaitingStart") != version or version != state.get("approval"):
        raise StageFailed("Implementation requires the exact pending approved version", category="request")
    verify_approval()
    verify_worktree()
    guard()
    del state["awaitingStart"]


def correctable_after_extension(state, limits):
    name = state.get("currentStage")
    record = state.get("stages", {}).get(name, {})
    return (state.get("phase") == "verification" and state.get("approval") and "number" not in state
            and record.get("category") == "rework-limit"
            and record.get("checkpoint") == [state.get(k) for k in ("phase", "base", "head", "approval")]
            and len(state.get("reworkHistory", ())) < limits["corrections"])
