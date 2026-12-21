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


MAX_ATTEMPTS = 2


class StageFailed(RuntimeError):
    def __init__(self, message, *, persistent=False, category="workflow"):
        super().__init__(message)
        self.persistent = persistent
        self.category = category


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
        records = self.state.setdefault("stages", {})
        fingerprint = checksum(inputs)
        previous = records.get(name, {})
        attempts = previous["attempts"] if previous.get("input") == fingerprint else 0
        records[name] = dict(input=fingerprint, status="completed", attempts=attempts,
                             result=result, resultDigest=checksum(result))
        self.save(self.folder, self.state)

    def run(self, name, inputs, execute):
        records = self.state.setdefault("stages", {})
        fingerprint = checksum(inputs)
        record = records.get(name)
        if record and record["input"] == fingerprint:
            completed = self.completed(name, inputs)
            if completed:
                return completed["result"]
            category = record.get("category", "workflow")
            checkpoint = f"resume {self.state.get('key', 'KEY')}"
            detail = f"{name} ({category}): {record.get('error', 'interrupted')}"
            if record.get("persistent") or record["attempts"] >= MAX_ATTEMPTS:
                raise StageFailed(f"{detail}. Fix the underlying condition, then use {checkpoint} "
                                  "with changed stage inputs.", category=category)
            if self.retry != name:
                raise StageFailed(f"{detail}. After correcting it, use {checkpoint} "
                                  f"--retry-stage {name}.", category=category)
            attempt = record["attempts"] + 1
        else:
            attempt = 1

        record = dict(input=fingerprint, status="running", attempts=attempt)
        records[name] = record
        self.save(self.folder, self.state)
        try:
            result = execute()
            encoded = json.dumps(result, ensure_ascii=False)
            if self.redact(encoded) != encoded:
                raise StageFailed("stage output contains a credential-like value", persistent=True)
        except Exception as error:
            record.update(status="failed", error=self.redact(str(error))[:600],
                          persistent=isinstance(error, StageFailed) and error.persistent,
                          category=error.category if isinstance(error, StageFailed) else "workflow")
            self.save(self.folder, self.state)
            raise
        record.update(status="completed", result=result, resultDigest=checksum(result))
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
