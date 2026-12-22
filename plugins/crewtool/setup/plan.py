"""Pure setup planning for the pre-enrollment launcher.

Supply sanitized, display-safe selections and fresh observations for this
selection only. No raw provider responses, credentials or checkout are needed.
Show the preview and retain its canonical JSON scope with the user's explicit
decision in trusted launcher state. A scope identifies work, it isn't proof of
who approved it. Revalidate against fresh discovery before handing any patches
to the writer, which must still enforce absence or revision at the provider.
"""
from dataclasses import asdict, dataclass, replace
import json
from typing import Mapping

if __package__ == "setup":
    from workflow import capabilities as cap
else:
    from ..workflow import capabilities as cap


SCOPE_VERSION = 1


@dataclass(frozen=True)
class Operation:
    """Requested fields are a patch. Use kind 'file' for content and 'policy'
    for normalized protection fields (required_checks as a JSON string array,
    reviews as a count, strict/enforce_admins as lowercase boolean strings).
    Manual and deferred work is display only.
    """
    target: cap.Identity
    fields: Mapping[str, str]
    mode: str = "manage"


@dataclass(frozen=True)
class Selection:
    profile: str
    accounts: Mapping[str, cap.Identity]  # expected principal per provider
    tools: tuple[str, ...]
    operations: tuple[Operation, ...]  # dependency order chosen by the launcher
    inputs: Mapping[str, str]  # additional sanitized setup choices
    merge_method: str = "merge"


@dataclass(frozen=True)
class Discovery:
    accounts: Mapping[str, cap.Result[cap.Identity]]
    access: Mapping[cap.Identity, cap.Result[bool]]  # sufficient for selected work
    tools: Mapping[str, cap.Result[str]]  # available version
    active_runs: cap.Result[tuple[str, ...]]
    conflicts: cap.Result[tuple[str, ...]]
    compatible_profiles: cap.Result[tuple[str, ...]]
    merge_methods: cap.Result[tuple[str, ...]]  # effective methods on target
    reads: Mapping[cap.Identity, cap.Result[cap.Record]]
    listings: Mapping[tuple[str, str, str], cap.Result[cap.Listing]]


@dataclass(frozen=True)
class Diff:
    field: str
    before: str | None
    after: str


@dataclass(frozen=True)
class Step:
    target: cap.Identity
    action: str
    diffs: tuple[Diff, ...] = ()
    precondition: cap.Precondition | None = None
    requires_absence: bool = False
    current_policy: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Preview:
    steps: tuple[Step, ...]
    blockers: tuple[str, ...]
    scope: str | None


@dataclass(frozen=True)
class Consent:
    scope: str
    approved: bool


def _found(result):
    if result is not None and result.outcome is cap.Outcome.FOUND:
        return result.value
    return None


def _observe(target, discovery):
    """Only a direct ABSENT or a complete, matching listing proves absence."""
    result = discovery.reads.get(target)
    coverage = target.provider, target.scope, target.kind
    if coverage in discovery.listings:
        listing = _found(discovery.listings[coverage])
        if not listing or listing.complete is not True:
            raise ValueError("inconclusive listing")
        if sum(record.identity == target for record in listing.records) > 1:
            raise ValueError("ambiguous identity")
        listed = listing.find(target)
        if result is not None and result != listed:
            raise ValueError("conflicting discovery")
        result = listed
    if result is not None and result.outcome is cap.Outcome.ABSENT:
        return None
    record = _found(result)
    if (not record or record.identity != target
            or not isinstance(record.revision, str) or not record.revision.strip()):
        raise ValueError("inconclusive identity or revision")
    return record


def _checks(value):
    checks = json.loads(value)
    if not isinstance(checks, list) or not all(isinstance(c, str) and c.strip() for c in checks):
        raise ValueError
    return set(checks)


def _policy_patch(current, requested):
    """Only strengthen known controls. Omitted provider fields stay untouched."""
    patch = {}
    for key, value in requested.items():
        old = current.get(key)
        if key == "required_checks":
            existing = _checks(old) if old is not None else set()
            checks = existing | _checks(value)
            if old is None or checks != existing:
                patch[key] = json.dumps(sorted(checks))
        elif key == "reviews":
            if not value.isdecimal() or (old is not None and not old.isdecimal()):
                raise ValueError
            if old is None or int(value) > int(old):
                patch[key] = value
        elif key in ("strict", "enforce_admins"):
            if value not in ("true", "false") or old not in (None, "true", "false"):
                raise ValueError
            if old != "true":
                patch[key] = value
        else:
            raise ValueError
    return patch


def _step(operation, discovery):
    target = operation.target
    if operation.mode in ("manual", "deferred"):
        return Step(target, operation.mode)
    if operation.mode != "manage":
        raise ValueError("unknown operation")
    if _found(discovery.access.get(target)) is not True:
        raise ValueError("access not confirmed")
    record = _observe(target, discovery)
    current = record.fields if record else {}
    patch = operation.fields
    policy = ()
    if target.kind == "policy":
        if current.get("linear_history", "false") != "false":
            raise ValueError("policy prevents merge commits")
        policy = tuple(sorted(current.items()))
        try:
            patch = _policy_patch(current, patch)
        except ValueError:
            raise ValueError("unsupported or incompatible policy") from None
    diffs = tuple(Diff(key, current.get(key), value) for key, value in sorted(patch.items())
                  if current.get(key) != value)
    if record is None:
        return Step(target, "create", diffs, requires_absence=True)
    return Step(target, "change" if diffs else "reuse", diffs,
                cap.Precondition(target, record.revision), current_policy=policy)


def _valid_identity(identity):
    return all(isinstance(part, str) and part.strip() for part in
               (identity.provider, identity.scope, identity.kind, identity.key))


def preview(selection: Selection, discovery: Discovery) -> Preview:
    """Return all steps in selection order. Any blocker withholds the scope."""
    # Snapshot arbitrary Mapping implementations for both planning and JSON consent.
    selection = replace(
        selection,
        accounts=dict(selection.accounts),
        inputs=dict(selection.inputs),
        operations=tuple(replace(op, fields=dict(op.fields)) for op in selection.operations),
    )
    blockers = []
    for provider, account in sorted(selection.accounts.items()):
        if (not _valid_identity(account) or account.provider != provider
                or _found(discovery.accounts.get(provider)) != account):
            blockers.append(f"identity not confirmed for {provider}")
    versions = {}
    for tool in sorted(selection.tools):
        version = _found(discovery.tools.get(tool))
        if not isinstance(version, str) or not version.strip():
            blockers.append(f"tool unavailable: {tool}")
        else:
            versions[tool] = version
    if _found(discovery.active_runs) != ():
        blockers.append("active runs or incomplete run discovery")
    if _found(discovery.conflicts) != ():
        blockers.append("conflicts or incomplete conflict discovery")
    profiles = _found(discovery.compatible_profiles) or ()
    if not isinstance(profiles, tuple) or not selection.profile or selection.profile not in profiles:
        blockers.append("profile compatibility not confirmed")
    methods = _found(discovery.merge_methods) or ()
    if not isinstance(methods, tuple) or selection.merge_method != "merge" or "merge" not in methods:
        blockers.append("workflow requires merge commits")

    steps = []
    seen = set()
    for operation in selection.operations:
        target = operation.target
        try:
            if not _valid_identity(target):
                raise ValueError("incomplete target identity")
            if target in seen:
                raise ValueError("duplicate target")
            seen.add(target)
            if operation.mode == "manage" and target.provider not in selection.accounts:
                raise ValueError("missing provider identity")
            steps.append(_step(operation, discovery))
        except ValueError as error:
            blockers.append(f"{target.provider}/{target.scope}/{target.kind}/{target.key}: {error}")
            steps.append(Step(target, "blocked"))

    scope = None
    if not blockers:
        scope = json.dumps(dict(version=SCOPE_VERSION, selection=asdict(selection),
                                tools=versions, merge_methods=sorted(methods),
                                steps=[asdict(step) for step in steps]),
                           sort_keys=True, separators=(",", ":"))
    return Preview(tuple(steps), tuple(blockers), scope)


def validate_consent(selection: Selection, discovery: Discovery, consent: Consent,
                     *, targets: tuple[cap.Identity, ...] | None = None) -> tuple[Step, ...]:
    """Return only approved writes, optionally a subset, in original order.

    Always replan the full selection. A subset cannot add operations, change a
    patch, bypass a blocker or turn a manual, deferred or reuse step into a write.
    """
    if not isinstance(consent, Consent) or consent.approved is not True:
        raise ValueError("explicit setup consent required")
    fresh = preview(selection, discovery)
    if fresh.scope is None or fresh.scope != consent.scope:
        raise ValueError("setup scope changed or blocked; review the delta")
    writes = tuple(step for step in fresh.steps if step.action in ("create", "change"))
    if targets is None:
        return writes
    selected = tuple(step for step in writes if step.target in targets)
    if len(selected) != len(targets):
        raise ValueError("writes outside setup consent; review the delta")
    return selected
