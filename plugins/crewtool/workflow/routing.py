"""Host-owned model routes and a private, pre-launch budget ledger."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re

if __package__:
    from . import telemetry
    from .providers import ADAPTERS, BACKENDS
    from .stages import StageFailed
else:
    import telemetry
    from providers import ADAPTERS, BACKENDS
    from stages import StageFailed


TIERS = ("lightweight", "standard", "advanced")
UNITS = dict(zip(TIERS, (1, 2, 4)))
TASKS = {
    "planning-review": "standard",
    "implementation-review": "standard",
    "draft-repair": "standard",
    "draft-review": "standard",
    "verification-review": "standard",
    "delivery-summary": "lightweight",
}
DEFAULT_EFFORTS = dict(zip(TIERS, ("low", "medium", "high")))
LIMITS = {"task_attempts": (3, 6), "ticket_units": (48, 500), "escalations": (1, 2)}
RISK_PATH = re.compile(
    r"(?:^|/)(?:\.github/workflows|migrations?|auth(?:entication|orization)?|permissions?|security|"
    r"billing|secrets?|credentials?)(?:[/._-]|$)|"
    r"(?:^|/)workflow/(?:run|stages|scheduler|tier_policy|routing|providers|execution|decisions|supervision)\.py$", re.I
)


@dataclass(frozen=True)
class Route:
    provider: str
    model: str
    effort: str

    @property
    def adapter(self):
        return BACKENDS[self.provider]


def fields(value, allowed, label):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError(f"Invalid routing {label}")
    return value


def unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Duplicate routing configuration key")
    return values


def read_routes(value):
    result = {}
    for tier, entries in fields(value, TIERS, "tiers").items():
        if not isinstance(entries, list) or not 1 <= len(entries) <= 3:
            raise ValueError(f"Configure one to three routes for {tier}")
        routes = []
        for entry in entries:
            fields(entry, ("engine", "provider", "model", "effort"), "route")
            provider, model, effort = (entry.get(name) for name in ("provider", "model", "effort"))
            adapter = BACKENDS.get(provider) if isinstance(provider, str) else None
            if (not all(isinstance(item, str) for item in (provider, model, effort))
                    or adapter is None or entry.get("engine", adapter.name) != adapter.name
                    or effort not in adapter.efforts
                    or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,119}", model)):
                raise ValueError("Invalid routing provider, model identifier or reasoning effort")
            if provider == "ollama" and re.search(r"(?:^|[./:_-])cloud(?:$|[./:_-])", model, re.I):
                raise ValueError("Crewtool's Ollama route requires a local model")
            routes.append(Route(provider, model, effort))
        if len({(route.provider, route.model) for route in routes}) != len(routes):
            raise ValueError(f"Duplicate model routes for {tier}")
        result[tier] = tuple(routes)
    return result


def load(worktree=None):
    configured = os.getenv("CREWTOOL_ROUTING_FILE")
    path = Path(configured) if configured is not None else Path.home() / ".crewtool" / "routing.json"
    if configured is not None and not path.is_absolute():
        raise ValueError("CREWTOOL_ROUTING_FILE must be an absolute host path")
    if worktree is not None and path.resolve().is_relative_to(worktree.resolve()):
        raise ValueError("Keep routing configuration outside the worker checkout")
    data = (json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
            if configured is not None or path.exists() else {})
    fields(data, ("tiers", "tasks", "budget"), "configuration")
    default = ADAPTERS["codex"]
    routes = read_routes(data.get("tiers", {}))
    routes.update(read_routes({
        tier: [default.default_route(model, DEFAULT_EFFORTS[tier])]
        for tier, model in zip(TIERS, default.default_models) if tier not in routes
    }))
    routes = {tier: routes[tier] for tier in TIERS}
    tasks = {}
    for task, entry in fields(data.get("tasks", {}), TASKS, "tasks").items():
        fields(entry, ("minimum", "tiers"), "task override")
        minimum = entry.get("minimum", TASKS[task])
        if minimum not in TIERS:
            raise ValueError(f"Invalid minimum model tier for {task}")
        tasks[task] = (minimum, read_routes(entry.get("tiers", {})))
    budget = fields(data.get("budget", {}), LIMITS, "budget")
    limits = {}
    for key, (default, maximum) in LIMITS.items():
        value = budget.get(key, default)
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"Routing budget {key} must be an integer from 0 to {maximum}")
        limits[key] = value
    return routes, tasks, limits


def select(task, config, *, paths=(), criteria=(), requirements="", dependencies=0):
    routes, tasks, limits = config
    minimum, overrides = tasks.get(task, (TASKS[task], {}))
    floor = max(TIERS.index(TASKS[task]), TIERS.index(minimum))
    reasons = ["configured_minimum" if floor > TIERS.index(TASKS[task]) else "task_default"]
    if task != "delivery-summary":
        signals = {
            "risk_path": any(RISK_PATH.search(path) for path in paths),
            "path_count": task != "planning-review" and len(paths) >= 12,
            "criteria_count": task in ("planning-review", "verification-review") and len(criteria) >= 10,
            "requirements_length": task == "planning-review" and len(requirements) >= 8000,
            "dependency_count": task in ("planning-review", "verification-review") and dependencies >= 4,
        }
        reasons.extend(label for label, qualifies in signals.items() if qualifies)
    if len(reasons) > 1:
        floor = TIERS.index("advanced")
    telemetry.event("routing_evaluated", task=task, minimumTier=TIERS[floor], reasons=reasons)
    return {tier: overrides.get(tier, routes[tier]) for tier in TIERS[floor:]}, limits


def reserve(sessions, task_id, task, tier, route, trigger, limits):
    attempts = [item for item in sessions if item.get("routingTask") == task_id]
    used = sum(item.get("routingUnits", 1) for item in sessions)
    if len(attempts) >= limits["task_attempts"] or used + UNITS[tier] > limits["ticket_units"]:
        raise StageFailed(f"Model launch budget exhausted for {task}", category="budget")
    escalations = sum(item.get("routingTrigger") == "reasoning" for item in attempts)
    if trigger == "reasoning" and escalations >= limits["escalations"]:
        raise StageFailed(f"Model escalation budget exhausted for {task}", category="budget")
    return dict(routingTask=task_id, task=task, routingTier=tier, routingUnits=UNITS[tier],
                routingTrigger=trigger, **asdict(route))
