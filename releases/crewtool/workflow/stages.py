"""Input-bound recovery records stored under the ticket lock, outside tracked files."""

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
from uuid import uuid4

if __package__:
    from . import telemetry
else:
    import telemetry


MAX_ATTEMPTS = 2
PHASE_STAGES = {
    "planning": {"planning-review"},
    "implementation": {"implementation-review", "draft-review", "draft-repair", "commit-metadata", "commit"},
    "verification": {"archive-units", "archive-build", "archive-client", "archive-launcher",
                     "verification-review", "commit-checks", "verification-scan"},
    "delivery": {"delivery-report", "delivery-summary", "delivery-review"},  # Accept saved legacy retry commands.
    "publish": {"publication-scan", "branch-push", "pr-create"},
}


class StageFailed(RuntimeError):
    def __init__(self, message, *, persistent=False, category="workflow",
                 recommendation=None, action=None):
        super().__init__(f"{message}\nRecommended action: {recommendation}" if recommendation else message)
        self.cause = message
        self.persistent = persistent
        self.category = category
        self.recommendation = recommendation
        self.action = action


def checkpoint_identity(state):
    return [state.get(key) for key in ("phase", "base", "head", "approval")]


def current_stage(state):
    name = state.get("currentStage")
    records = state.get("stages", {})
    record = records.get(name)
    if record and record.get("checkpoint") == checkpoint_identity(state):
        return name, record
    return None, {}


def stage_retryable(name, record):
    can_reprobe = record.get("category") == "permissions" and name.startswith("archive-")
    return record["attempts"] < MAX_ATTEMPTS and (not record.get("persistent") or can_reprobe)


def stage_recovery(key, name, record):
    if record.get("action"):
        return record.get("recommendation", "Correct the reported condition"), record["action"]
    if stage_retryable(name, record):
        return "Correct the cause", f"resume {key} --retry-stage {name}"
    return "Correct the stage inputs", f"resume {key}"


def format_blocker(record):
    return (f"Blocked at {record['phase']} ({record['category']}). {record['cause']}\n"
            f"Safe work: {record['safeWork']}\n"
            f"Recommendation: {record['recommendation']}\n"
            f"Recovery: {record['action']}")


def checksum(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def tool_identity(executable):
    if not executable:
        return None
    path = Path(executable).resolve()
    stat = path.stat()
    return [str(path), stat.st_size, stat.st_mtime_ns]


def environment(env, tools):
    """Fingerprint execution inputs without persisting account names, paths or environment values."""
    path = env.get("PATH")
    binaries = {name: tool_identity(shutil.which(name, path=path)) for name in tools}
    return checksum([platform.platform(), sys.version, tool_identity(sys.executable), env, binaries])


class Recovery:
    def __init__(self, folder, state, save, redact, retry=None):
        self.folder = folder
        self.state = state
        self.save = save
        self.redact = redact
        self.retry = retry
        self.retried = False

    def completed(self, name, inputs):
        record = self.state.get("stages", {}).get(name)
        if record and record["input"] == checksum(inputs) and record["status"] == "completed":
            if checksum(record["result"]) != record["resultDigest"]:
                raise StageFailed(f"{name}: stored evidence changed", persistent=True)
            return record
        return None

    def reconcile(self, name, inputs, result):
        """Record an externally observed effect after the caller validates its exact identity."""
        completed = self.completed(name, inputs)
        if completed:
            if completed["result"] != result:
                raise StageFailed(f"{name}: observed result differs from stored evidence", persistent=True)
            return
        if name == self.retry:
            self.retried = True
        records = self.state.setdefault("stages", {})
        fingerprint = checksum(inputs)
        previous = records.get(name, {})
        attempts = previous["attempts"] if previous.get("input") == fingerprint else 0
        records[name] = dict(input=fingerprint, status="completed", attempts=attempts,
                             result=result, resultDigest=checksum(result))
        self.save(self.folder, self.state)
        telemetry.event("checkpoint_recovery", kind="reconciled", stage=telemetry.stage_label(name))

    def run(self, name, inputs, execute, *, worker=None, diagnosis=None, recover=None):
        label = telemetry.stage_label(name)
        records = self.state.setdefault("stages", {})
        fingerprint = checksum(inputs)
        record = records.get(name)
        record_before = record
        if record and record["input"] == fingerprint:
            completed = self.completed(name, inputs)
            if completed:
                telemetry.event("checkpoint_recovery", kind="reused", stage=label)
                return completed["result"]
        native = bool(record and record["input"] == fingerprint and record["status"] == "running"
                      and worker == record.get("worker") and recover and recover())
        diagnostic_input = checksum(diagnosis) if diagnosis is not None else None
        if native:
            attempt = record["attempts"]
            telemetry.event("checkpoint_recovery", kind="native_result", stage=label)
        elif (record and record["input"] == fingerprint and record.get("diagnosticInput") == diagnostic_input
                and (worker is None or worker == record.get("worker", worker))):
            category = record.get("category", "workflow")
            recommendation, action = stage_recovery(self.state.get("key", "KEY"), name, record)
            detail = f"{name} ({category}): {record.get('error', 'interrupted')}"
            retryable = stage_retryable(name, record)
            if not retryable or self.retry != name:
                if retryable:
                    message = f"{detail}. After correcting it, use {action}."
                else:
                    message = f"{detail}. Fix the underlying condition, then use {action} with changed stage inputs."
                error = StageFailed(message, category=category, recommendation=recommendation, action=action)
                error.stage = name
                telemetry.event("checkpoint_recovery", kind="held", stage=label,
                                category=telemetry.category(category), retryCount=max(0, record["attempts"] - 1))
                raise error
            attempt = record["attempts"] + 1
        else:
            attempt = 1

        if name == self.retry:
            self.retried = True
        record = dict(input=fingerprint, status="running", attempts=attempt,
                      checkpoint=checkpoint_identity(self.state))
        previous_stage = self.state.get("currentStage")
        prior = self.state.get("stages", {}).get(name)
        self.state["currentStage"] = name
        blocker = self.state.get("blocker")
        if blocker and (blocker.get("stage") != name
                        or blocker.get("checkpoint", record["checkpoint"]) != record["checkpoint"]):
            self.state.pop("blocker")
        if native:
            record["recoverNative"] = True
        if diagnostic_input:
            record["diagnosticInput"] = diagnostic_input
        if worker is not None:
            record["worker"] = worker
        records[name] = record
        self.save(self.folder, self.state)
        start = monotonic()
        fields = dict(stage=label, stageAttemptId=uuid4().hex, retryCount=attempt - 1)
        telemetry.event("stage_started", **fields,
                        changedInputs=bool(attempt == 1 and record_before and not native), reconciled=native)
        try:
            if __package__:
                from . import execution
            else:
                import execution
            execution.guard()
            result = execute()
            execution.progress()
            encoded = json.dumps(result, ensure_ascii=False)
            if self.redact(encoded) != encoded:
                raise StageFailed("stage output contains a credential-like value", persistent=True)
        except Exception as error:
            if getattr(error, "admission", False):
                execution.restore_admission(self.state, name, prior, previous_stage)
                if blocker:
                    self.state["blocker"] = blocker
                self.save(self.folder, self.state)
                raise
            record.update(status="failed", error=self.redact(getattr(error, "cause", str(error)))[:600],
                          persistent=isinstance(error, StageFailed) and error.persistent,
                          category=error.category if isinstance(error, StageFailed) else "workflow")
            if getattr(error, "action", None):
                record["action"] = error.action
            if getattr(error, "recommendation", None):
                record["recommendation"] = self.redact(error.recommendation)[:600]
            self.save(self.folder, self.state)
            error.stage = name
            telemetry.event("stage_finished", **fields, outcome="failed",
                            category=telemetry.category(record["category"]), durationMs=telemetry.duration(start))
            raise
        record.pop("recoverNative", None)
        record.update(status="completed", result=result, resultDigest=checksum(result))
        self.save(self.folder, self.state)
        telemetry.event("stage_finished", **fields, outcome="passed",
                        durationMs=telemetry.duration(start))
        return result


# Same protected, current-user-only ACL as PrivatePreviewWriter.PrepareStorage.
# The probe inspects only a randomly named directory under the supplied test root.
STORAGE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$probe = Join-Path $env:TEMP ('reporting-storage-probe-' + [Guid]::NewGuid().ToString('N'))
$step = 'create probe directory'
try {
    [IO.Directory]::CreateDirectory($probe) | Out-Null
    $private = [IO.DirectoryInfo]::new((Join-Path $probe 'private'))
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $rule = [Security.AccessControl.FileSystemAccessRule]::new($user, 'FullControl',
        'ContainerInherit, ObjectInherit', 'None', 'Allow')
    $acl.AddAccessRule($rule)
    $step = 'create protected directory'
    $private.Create($acl)
    $step = 'verify directory ACL'
    $actual = $private.GetAccessControl()
    $rules = $actual.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
    if (!$actual.AreAccessRulesProtected -or !$rules.Count -or
        @($rules | Where-Object { $_.IdentityReference -ne $user }).Count) {
        throw 'Private directory ACL failed validation.'
    }
    $file = Join-Path $private.FullName 'probe.txt'
    $step = 'write protected child file'
    [IO.File]::WriteAllText($file, 'private storage probe')
    $step = 'read and delete protected child file'
    if ([IO.File]::ReadAllText($file) -ne 'private storage probe') { throw 'Readback failed.' }
    [IO.File]::Delete($file)
    [IO.Directory]::Delete($private.FullName)
    [IO.Directory]::Delete($probe)
    Write-Output 'Protected current-user storage create/write/read/delete passed.'
} catch {
    Write-Output ('Protected current-user storage failed at ' + $step + ': ' + $_.Exception.GetBaseException().GetType().Name)
    exit 1
}
"""


def storage_command():
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", STORAGE_SCRIPT]


def temp_parent(path=None):
    try:
        root = Path(path or tempfile.gettempdir()).resolve(strict=True)
    except OSError as error:
        raise StageFailed("Set TEMP and TMP to an existing private runner directory.", persistent=True, category="configuration") from error
    if not root.is_dir():
        raise StageFailed("TEMP and TMP must point to a private directory.", persistent=True, category="configuration")
    if any(directory.name.lower() in (".git", "wwwroot") or (directory / ".git").exists()
           for directory in (root, *root.parents)):
        raise StageFailed("Set TEMP and TMP to a private directory outside Git checkouts and web roots.",
                          persistent=True, category="configuration")
    return root


def check_private_storage(env=None, *, cwd=None):
    if os.name != "nt":
        return None
    if env is None:
        allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP"}
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    else:
        env = dict(env)
    env["TEMP"] = str(temp_parent(env.get("TEMP")))
    process = subprocess.run(storage_command(), env=env, cwd=cwd, capture_output=True,
                             text=True, errors="replace", timeout=25)
    if process.returncode:
        detail = next((line for line in process.stdout.splitlines()
                       if line.startswith("Protected current-user storage failed at ")), "Windows ACL probe failed.")
        raise StageFailed(f"{detail} "
                          "Set TEMP and TMP to a private local NTFS directory writable by the runner "
                          "account, outside all Git checkouts and web roots, then run linear-plan.sh --check-storage.",
                          persistent=True, category="permissions")
    return process.stdout.strip()
