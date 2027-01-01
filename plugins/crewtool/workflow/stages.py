"""Input-bound recovery records stored under the ticket lock, outside tracked files."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from .project_schema import ARCHIVE_CHECK_NAME
else:
    from project_schema import ARCHIVE_CHECK_NAME


MAX_ATTEMPTS = 2
PHASE_STAGES = {
    "creating": ("worktree-create",),
    "planning": ("planning-review",),
    "implementation": ("start-transition", "implementation-review", "draft-review", "draft-repair",
                       "commit-metadata", "commit"),
    "verification": ("archive-units", "archive-build", "archive-client", "archive-launcher",
                     "verification-review", "commit-checks", "verification-scan"),
    "delivery": ("delivery-review",),
    "publish": ("publication-scan", "branch-push", "pr-create", "pr-edit", "auto-merge"),
    "closing": ("close-transition",),
}

RESOLUTION = {
    "application": "Inspect the failing tests, correct the approved code and verify the corrected commit.",
    "configuration": "Correct the missing tool or runner configuration identified above.",
    "dependencies": "Inspect dependency installation and correct registry access or the approved lockfile.",
    "git": "Inspect the assigned checkout and correct the Git failure.",
    "interrupted": "Inspect the worker or command log and reconcile any effects before retrying.",
    "permissions": "Correct access for the runner account and validate the failing operation.",
    "preflight": "Correct the reported worker setup problem.",
    "worker-output": "Inspect the worker log and correct the output or evidence contract.",
    "timeout": "Inspect the timed-out operation and confirm the service is healthy and its effects reconciled.",
}



class StageFailed(RuntimeError):
    def __init__(self, message, *, persistent=False, category="workflow", recommendation=None, action=None):
        super().__init__(f"{message}\nRecommended action: {recommendation}" if recommendation else message)
        self.recommendation = recommendation
        self.action = action
        self.persistent = persistent
        self.category = category


def stage_allowed(phase, name):
    return name in PHASE_STAGES.get(phase, ()) or (
        phase == "verification" and re.fullmatch("archive-check-" + ARCHIVE_CHECK_NAME, name) is not None)


def checksum(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def checkpoint_identity(state):
    return [state.get(k) for k in ("phase", "base", "head", "approval")]


def completed_stage(state, name, inputs):
    record = state.get("stages", {}).get(name)
    if record and record.get("input") == checksum(inputs) and record.get("status") == "completed":
        if "result" not in record or checksum(record["result"]) != record.get("resultDigest"):
            raise StageFailed(f"{name}: stored evidence changed", persistent=True)
        return record
    return None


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
    def __init__(self, folder, state, save, redact, retry=None, *, progress=None):
        self.folder = folder
        self.state = state
        self.save = save
        self.redact = redact
        self.retry = retry
        self.progress = progress
        self.retried = False

    def progress_key(self, name, inputs):
        return checksum(self.progress(name) if self.progress else inputs)

    def pending(self, name, fingerprint, progress):
        record = self.state.get("stageFailures", {}).get(name, {}).get(progress)
        if record is None:
            legacy = self.state.get("stages", {}).get(name, {})
            if legacy.get("status") in ("failed", "running") and legacy.get("input") == fingerprint:
                return legacy
        return record

    def clear_failure(self, name, progress):
        failures = self.state.get("stageFailures", {})
        if name in failures:
            failures[name].pop(progress, None)
            if not failures[name]:
                del failures[name]
        if not failures:
            self.state.pop("stageFailures", None)

    def blocked(self, name, record, *, exhausted=False, persistent=False):
        category = record.get("category", "interrupted")
        detail = record.get("error") or "The previous execution was interrupted"
        resolution = RESOLUTION.get(category, "Inspect the failing gate and correct the reported cause.")
        checkpoint = f"resume {self.state.get('key', 'KEY')}"
        if record.get("action"):
            return StageFailed(f"{name} ({category}): {detail}", persistent=True, category=category,
                               recommendation=record.get("recommendation"), action=record["action"])
        if exhausted or persistent:
            resolution = (f"Fix the underlying condition. {resolution} "
                          f"Then use {checkpoint} with changed "
                          f"{'checkpoint inputs' if exhausted or category == 'application' else 'stage inputs'}.")
            if exhausted and category != "application":
                resolution += " If the cause is external and the checkpoint cannot advance, escalate to the runner maintainer."
        else:
            resolution = f"{resolution} Then use {checkpoint} --retry-stage {name}."
        return StageFailed(f"{name} ({category}): {detail}. {resolution}",
                           persistent=exhausted or persistent, category=category)

    def validate_retry(self, phase):
        if not self.retry:
            return
        status = self.state.get("stages", {}).get(self.retry, {}).get("status")
        pending = self.state.get("stageFailures", {}).get(self.retry)
        if not stage_allowed(phase, self.retry) or not (pending or status in ("failed", "running")):
            raise StageFailed(f"{self.retry} is not awaiting a retry in the {phase} phase.")

    def require_retry_reached(self):
        if self.retry and not self.retried:
            raise StageFailed(f"{self.retry} was not reached. Inspect the current checkpoint with status.")

    def completed(self, name, inputs):
        return completed_stage(self.state, name, inputs)

    def reconcile(self, name, inputs, result):
        """Record an externally observed effect after the caller validates its exact identity."""
        completed = self.completed(name, inputs)
        if completed:
            if completed["result"] != result:
                raise StageFailed(f"{name}: observed result differs from stored evidence", persistent=True)
            return
        fingerprint = checksum(inputs)
        progress = self.progress_key(name, inputs)
        previous = self.pending(name, fingerprint, progress) or {}
        self.state.setdefault("stages", {})[name] = dict(
            input=fingerprint, status="completed", attempts=previous.get("attempts", 0),
            result=result, resultDigest=checksum(result))
        self.clear_failure(name, progress)
        if name == self.retry:
            self.retried = True
        self.save(self.folder, self.state)

    def run(self, name, inputs, execute, *, accept_cached=None, recover=None):
        completed = self.completed(name, inputs)
        if completed and (accept_cached is None or accept_cached(completed["result"])):
            return completed["result"]
        if self.retry and not self.retried and name != self.retry:
            raise StageFailed(f"{name} must run before {self.retry}. Resume the current checkpoint.")
        if name == self.retry:
            self.retried = True

        fingerprint = checksum(inputs)
        progress = self.progress_key(name, inputs)
        previous = self.pending(name, fingerprint, progress)
        attempt = 1
        native = bool(previous and previous["status"] == "running" and previous["input"] == fingerprint
                      and recover and recover())
        if native:
            attempt = previous["attempts"]
        elif previous:
            same_input = previous["input"] == fingerprint
            category = previous.get("category")
            if previous["attempts"] >= MAX_ATTEMPTS:
                raise self.blocked(name, previous, exhausted=True)
            if category == "application" or (previous.get("persistent") and same_input):
                raise self.blocked(name, previous, persistent=True)
            if self.retry != name and same_input:
                raise self.blocked(name, previous)
            attempt = previous["attempts"] + 1

        record = dict(input=fingerprint, status="running", attempts=attempt,
                      checkpoint=checkpoint_identity(self.state))
        if native:
            record["recoverNative"] = True
        previous_stage = self.state.get("currentStage")
        prior = self.state.get("stages", {}).get(name)
        self.state["currentStage"] = name
        self.state.setdefault("stages", {})[name] = record
        self.state.setdefault("stageFailures", {}).setdefault(name, {})[progress] = record
        self.save(self.folder, self.state)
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
                raise StageFailed("stage output contains a credential-like value", persistent=True,
                                  category="worker-output")
        except Exception as error:
            if getattr(error, "admission", False):
                execution.restore_admission(self.state, name, prior, previous_stage)
                if previous:
                    self.state["stageFailures"][name][progress] = previous
                else:
                    self.clear_failure(name, progress)
                self.save(self.folder, self.state)
                raise
            if isinstance(error, StageFailed):
                category = error.category
            elif isinstance(error, (ConnectionError, TimeoutError, subprocess.TimeoutExpired)):
                category = "timeout"
            elif isinstance(error, PermissionError):
                category = "permissions"
            elif isinstance(error, FileNotFoundError):
                category = "configuration"
            else:
                category = "workflow"
            record.update(status="failed", error=self.redact(str(error))[:600],
                          persistent=isinstance(error, StageFailed) and error.persistent,
                          category=category)
            if isinstance(error, StageFailed) and error.action:
                record.update(action=error.action, recommendation=error.recommendation)
            self.save(self.folder, self.state)
            if attempt >= MAX_ATTEMPTS:
                raise self.blocked(name, record, exhausted=True) from error
            raise
        self.state["stages"][name] = dict(input=fingerprint, status="completed", attempts=attempt,
                                         checkpoint=record["checkpoint"], result=result,
                                         resultDigest=checksum(result))
        self.clear_failure(name, progress)
        self.save(self.folder, self.state)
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
