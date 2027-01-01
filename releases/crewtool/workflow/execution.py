"""Ticket-wide control and spending. Only the ticket owner writes the meter.

Control requests use a separate short lock so a busy writer can be stopped.
Existing session and correction records remain the source of truth for spend.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import time
import uuid

if __package__:
    from .stages import StageFailed
else:
    from stages import StageFailed


DEFAULTS = dict(launches=7, plans=1, corrections=2, reviews=3, units=24,
                input=16_000_000, uncached=1_000_000, output=90_000,
                active=5400, elapsed=86400, idle=480)
# Unknown samples reserve space. They must never be reported as measured usage.
RESERVE = dict(input=1_000_000, uncached=100_000, output=10_000)
CONTROL = {"pause", "cancel", "unpause", "extend-budget"}
CURRENT = ContextVar("execution_owner", default=None)


def read(folder, name):
    path = folder / (name + ".json")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("ticket") != folder.name:
        raise ValueError(f"Unknown {name} format or ticket. Preserve the checkpoint for inspection.")
    return data


def write(folder, name, **values):
    target = folder / (name + ".json")
    tmp = target.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps({**values, "schema": 1, "ticket": folder.name}, sort_keys=True),
                   encoding="utf8")
    replace(tmp, target)


def replace(tmp, target):
    for wait in (0.01, 0.02, 0.04, 0.08, 0.16, None):
        try:
            tmp.replace(target)
            return
        except PermissionError as error:
            if wait is None or getattr(error, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(wait)


def restore_admission(state, name, prior, previous_stage):
    """A denied spawn cannot consume a retry or hide its original evidence."""
    records = state["stages"]
    if prior is None:
        records.pop(name, None)
    else:
        records[name] = prior
    if previous_stage:
        state["currentStage"] = previous_stage
    else:
        state.pop("currentStage", None)


def save_checkpoint(folder, state):
    tmp = folder / "state.tmp"
    target = folder / "state.json"
    encoded = json.dumps(state, separators=(",", ":"), ensure_ascii=False).encode("utf8")
    tmp.write_bytes(encoded)
    replace(tmp, target)


def settle_interruption(folder):
    """Caller holds the ticket lock. Charge an abandoned interval exactly once."""
    meter = read(folder, "execution")
    if meter.get("running") is not None:
        stopped = time.time()
        charge = max(0, stopped - meter["running"])
        meter.update(active=meter["active"] + charge, running=None,
                     interruption=dict(owner=meter["owner"], observed=stopped, charged=charge))
        # Persist before admission can fail. Keep the original limits and clock.
        write(folder, "execution", **meter)
    return meter


def control(folder, action, value, lock):
    """Pause/cancel may race an effect. Release and extension require a drained owner."""
    with lock(folder, "control"):
        saved = read(folder, "control")
        if saved.get("hold") == "cancelled":
            raise ValueError("Cancelled. Preserve the ticket and reconcile its effects.")
        if action in ("pause", "cancel"):
            if action == "cancel" or not saved.get("hold"):
                saved.update(hold="paused" if action == "pause" else "cancelled",
                             generation=uuid.uuid4().hex, requested=time.time())
                write(folder, "control", **saved)
            try:
                with lock(folder):
                    if not (folder / "running").exists():
                        settle_interruption(folder)
            except FileExistsError:
                pass  # The active owner observes the hold and records its own time.
            return describe(dict(saved, ticket=folder.name))
        with lock(folder):
            if (folder / "running").exists():
                raise FileExistsError("Confirm the legacy owner is inactive before releasing this hold.")
            if action == "unpause":
                if saved.get("hold") != "paused" or value != saved.get("generation"):
                    raise ValueError("Stale pause decision. Inspect status.")
                saved.update(hold=None, generation=uuid.uuid4().hex)
            elif action == "extend-budget":
                field, _, limit = value.partition("=")
                if field not in DEFAULTS or not limit.isascii() or not limit.isdecimal():
                    raise ValueError("Supply an approved absolute ceiling as dimension=integer.")
                limits = ceilings(folder, saved)
                if int(limit) <= limits[field]:
                    raise ValueError("An extension must increase the current ceiling.")
                saved.setdefault("extensions", {})[field] = int(limit)
                saved.setdefault("decisions", []).append([field, limits[field], int(limit), time.time()])
            else:
                raise ValueError("Unknown control action")
            settle_interruption(folder)
            write(folder, "control", **saved)
            return "Decision recorded. No execution started. Inspect status before continuing."


def describe(control):
    if control.get("hold") == "paused":
        return f"Paused. Explicit release required: unpause {control['ticket']} {control['generation']}"
    if control.get("hold") == "cancelled":
        return "Cancelled. Preserve the checkout and reconcile any pending effects."
    return ""


def ceilings(folder, control):
    meter = read(folder, "execution")
    if meter:
        limits = meter["limits"]
    else:
        path = Path.home() / ".crewtool" / "execution.json"
        overrides = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
        if not isinstance(overrides, dict):
            raise ValueError("Expected host execution limits")
        limits = {**DEFAULTS, **overrides}
    limits = {**limits, **control.get("extensions", {})}
    if set(limits) != set(DEFAULTS) or any(type(v) != int or v < 0 for v in limits.values()):
        raise ValueError("Invalid ticket ceilings. Check the execution policy.")
    return limits


def usage(state):
    rows = state.get("sessions", ())
    counts = dict(launches=len(rows), plans=0, reviews=0, units=0,
                  corrections=len(state.get("reworkHistory", ())),
                  input=0, uncached=0, output=0, unknown=0)
    for row in rows:
        units = row.get("routingUnits", 1)
        if type(units) is not int or units < 1:
            raise ValueError("Invalid saved routing charge")
        counts["units"] += units
        counts["plans"] += row.get("phase") == "planning"
        counts["reviews"] += row.get("phase") == "verification"
        sample = row.get("usage") or {}
        total, cached, output = (sample.get(k) for k in
                                 ("input_tokens", "cached_input_tokens", "output_tokens"))
        valid = type(total) is int and total >= 0
        known = type(output) is int and output >= 0
        counts["unknown"] += not (valid and known)
        reserve = row.get("reservation", RESERVE)
        counts["input"] += total if valid else reserve["input"]
        counts["output"] += output if known else reserve["output"]
        counts["uncached"] += (total - cached if type(cached) is int and 0 <= cached <= total
                               else total) if valid else reserve["uncached"]
    return counts


def stop(key, field, used, limit):
    extra = {"active": 60, "elapsed": 3600, "idle": 60}.get(field, 0)
    proposed = max(limit + 1, used + extra)
    raise StageFailed(f"Ticket budget exhausted for {field} ({used} / {limit}). Preserve completed work.",
                      category="budget", recommendation="Stop or obtain a specific budget extension",
                      action=f"extend-budget {key} {field}={proposed}")


def admit(state, limits, candidate=None):
    counts = usage(state)
    if candidate:
        counts["launches"] += 1
        counts["plans"] += candidate["phase"] == "planning"
        counts["reviews"] += candidate["phase"] == "verification"
        counts["units"] += candidate.get("routingUnits", 1)
    for field, used in counts.items():
        if field == "unknown":
            continue
        if candidate and field in RESERVE:
            used += RESERVE[field]
        if used > limits[field]:
            stop(state["key"], field, used, limits[field])


def before_launch(state, record):
    owner = CURRENT.get()
    if owner:
        try:
            reserve(owner, state, record)
        except StageFailed as error:
            error.admission = True
            raise


def reserve(owner, state, record):
    owner.check()
    admit(state, owner.limits, record)
    if record["phase"] == "implementation" and record.get("kind") != "draft-review":
        # A writer must leave room for an independent verification launch.
        charges = usage(state)
        for field, needed in (("launches", 2), ("reviews", 1),
                              ("units", record.get("routingUnits", 1) + (2 if "routingUnits" in record else 1)),
                              *((field, 2 * reserve) for field, reserve in RESERVE.items())):
            if charges[field] + needed > owner.limits[field]:
                stop(state["key"], field, charges[field] + needed, owner.limits[field])
    record.update(operation=uuid.uuid4().hex, reservedAt=time.time(), reservation=dict(RESERVE))


def after_launch(state):
    owner = CURRENT.get()
    if owner:
        owner.check()
        admit(state, owner.limits)


def limit(field):
    owner = CURRENT.get()
    return (owner.limits if owner else DEFAULTS)[field]


def guard():
    owner = CURRENT.get()
    if owner:
        owner.check()


def progress():
    owner = CURRENT.get()
    if owner:
        owner.check()
        owner.progress = time.monotonic()


def historical_time(folder):
    """Import measurable prior active time once, without counting nested stage events."""
    path = folder / "execution-events.jsonl"
    total = 0
    if path.is_file():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("event") == "execution_finished":
                    total += event.get("durationMs", {}).get("value", 0) or 0
    return total / 1000


class Owner:
    def __init__(self, folder):
        self.folder = folder
        self.start = self.progress = time.monotonic()
        self.now = time.time()
        control = read(folder, "control")
        self.generation = control.get("generation")
        self.limits = ceilings(folder, control)
        prior = settle_interruption(folder)
        self.milestones = set()
        self.id = uuid.uuid4().hex
        self.first = prior.get("first", self.now)
        self.active = prior["active"] if prior else historical_time(folder)
        self.interruption = prior.get("interruption")
        self.check()

    def observe(self, line):
        """Only distinct completed commands count. Output chatter cannot renew the deadline."""
        if len(line) > 1_000_000 or len(self.milestones) >= 512:
            return
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            return
        if not isinstance(event, dict) or event.get("type") != "item.completed":
            return
        item = event.get("item")
        if (not isinstance(item, dict) or item.get("type") != "command_execution"
                or item.get("exit_code") != 0 or not isinstance(item.get("command"), str)):
            return
        command = item["command"].strip()
        if command and command not in self.milestones:
            self.milestones.add(command)
            self.progress = time.monotonic()

    def check(self):
        current = read(self.folder, "control")
        if current.get("hold") or self.generation != current.get("generation"):
            raise StageFailed(describe(current) or "Owner superseded", category="interrupted")
        now = time.monotonic()
        used = dict(active=self.active + now - self.start, elapsed=time.time() - self.first,
                    idle=now - self.progress)
        for field, value in used.items():
            if value >= self.limits[field]:
                stop(self.folder.name, field, int(value), self.limits[field])

    def persist(self, running, failure=None):
        write(self.folder, "execution", limits=self.limits, first=self.first, lastStarted=self.now,
              active=self.active + time.monotonic() - self.start,
              running=time.time() if running else None, owner=self.id, pid=os.getpid(), failure=failure,
              interruption=self.interruption)


@contextmanager
def ownership(folder):
    owner = Owner(folder)
    owner.persist(True)
    token = CURRENT.set(owner)
    failure = None
    try:
        yield owner
    except BaseException as exc:
        failure = dict(category=getattr(exc, "category", "interrupted"))
        if failure["category"] == "budget":
            failure["action"] = getattr(exc, "action", None)
        raise
    finally:
        CURRENT.reset(token)
        owner.persist(False, failure)


def status(folder, state):
    control = read(folder, "control")
    hold = describe(control)
    meter = read(folder, "execution")
    preflight = read(folder, "preflight")
    if preflight.get("failedAt", 0) > meter.get("lastStarted", 0):
        print("Launcher preflight failed.", preflight["category"], "Correct it before retrying the saved action.")
    limits = ceilings(folder, control)
    counts = usage(state)
    print("Cumulative spend including reservations:", json.dumps(counts, sort_keys=True))
    print("Ticket ceilings:", json.dumps(limits, sort_keys=True))
    if meter:
        print("Active seconds recorded:", int(meter["active"]))
        print("Elapsed seconds:", max(0, int(time.time() - meter["first"])))
        if meter.get("interruption"):
            print("Last interrupted interval charged (seconds):", int(meter["interruption"]["charged"]))
        failure = meter.get("failure") or {}
        if meter.get("running"):
            print("Last registered owner", meter.get("owner", "unknown"), "PID", meter.get("pid", "unknown"))
        if not hold and failure.get("action") and failure["category"] == "budget":
            field = failure["action"].split()[-1].split("=")[0]
            if limits.get(field) == meter["limits"].get(field):
                print("Budget hold. Only with explicit approval:", failure["action"])
                return True
    if hold:
        print(hold)
        return True
    return False
