"""Checkpointed, provider-neutral setup execution.

The launcher supplies sanitized selections and an adapter.  An adapter must
provide discover(), condition(target), create_guarded(target, fields), and
update(precondition, fields).  create_guarded must atomically reject an
existing target, including creations by writers outside Crewtool.  Adapters
which cannot guarantee that contract must set atomic_create to False.

Recovery is exposed as resume(id, adapter, retry=None); the launcher command
contract is ``setup resume <id> [--retry-operation <index>]``.  Indexes are
zero-based positions in the approved selection.
"""
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import asdict, replace
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time

from . import plan

if __package__ == "setup":
    from workflow import capabilities as cap
    from workflow.stages import MAX_ATTEMPTS
else:
    from ..workflow import capabilities as cap
    from ..workflow.stages import MAX_ATTEMPTS


_LOCK_TIMEOUT = 5
_WRITES = ("create", "change")
_CONTENTION = (errno.EACCES,) if os.name == "nt" else (errno.EAGAIN, errno.EWOULDBLOCK)


def _mapping(value):
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("unsupported setup value")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_mapping, allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _windows_private(path, directory):
    """Check ownership and the protected Python 3.13 mkdir ACL or its file inheritance."""
    import ctypes as ct
    from ctypes import wintypes as wt

    api = ct.WinDLL("advapi32", use_last_error=True)
    kernel = ct.WinDLL("kernel32", use_last_error=True)

    def check(ok):
        if not ok:
            raise ct.WinError(ct.get_last_error())

    # Compare the actual owner with the process token's default owner. OW in
    # the DACL grants rights to the object's owner, whoever created it.
    size = wt.DWORD()
    security = ct.create_string_buffer(65536)
    owner = ct.c_void_p()
    defaulted = wt.BOOL()
    check(api.GetFileSecurityW(str(path), 5, security, len(security), ct.byref(size)))
    check(api.GetSecurityDescriptorOwner(security, ct.byref(owner), ct.byref(defaulted)))
    token_owner = ct.create_string_buffer(1024)
    # GetCurrentProcessToken() pseudo-handle, TokenOwner.
    check(api.GetTokenInformation(ct.c_void_p(-4), 4, token_owner, len(token_owner), ct.byref(size)))
    if not owner or not api.EqualSid(owner, ct.c_void_p.from_buffer(token_owner)):
        return False

    text = wt.LPWSTR()
    check(api.ConvertSecurityDescriptorToStringSecurityDescriptorW(
        security, 1, 4, ct.byref(text), None))
    try:
        acl = text.value
    finally:
        kernel.LocalFree(text)

    # SYSTEM, Administrators and Owner Rights only. Directories must pass
    # protection to both kinds of children. Reject null and extra grants.
    header = r"D:P(?:AI)?" if directory else r"D:P?(?:AI)?"
    flags = "OICI" if directory else "(?:ID)?"
    return bool(re.fullmatch(header + rf"(?:\(A;{flags};FA;;;(?:SY|BA|OW)\))+", acl)
                and ";;;OW)" in acl)


def _verify(path, *, directory=False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) if directory else
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise PermissionError("unsafe setup path")
    if os.name == "nt":
        private = _windows_private(path, directory)
    else:
        private = info.st_uid == os.geteuid() and not info.st_mode & 0o077
    if not private:
        raise PermissionError("setup storage is not private")
    return info


def _sync_directory(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _private(path, *, exclusive=False):
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        if exclusive:
            raise ValueError("setup id already exists") from None
    else:
        _sync_directory(path.parent)
    _verify(path, directory=True)


def _root(root):
    if ((os.name == "nt" and (sys.version_info < (3, 13) or sys.implementation.name != "cpython"))
            or (os.name == "posix" and not all(hasattr(os, flag) for flag in ("O_NOFOLLOW", "O_DIRECTORY")))
            or os.name not in ("nt", "posix")):
        raise RuntimeError("protected setup storage unavailable")
    root = Path(root) if root is not None else Path.home() / ".crewtool" / "setup"
    if ".." in root.parts:
        raise ValueError("unsafe setup root")
    root = root.absolute()
    if root == root.parent or (os.name == "nt" and (
            root.drive.startswith("\\\\") or any(os.path.isreserved(p) for p in root.parts[1:]))):
        raise ValueError("unsafe setup root")
    # Never let mkdir(parents=True) create a default-permission intermediate.
    for parent in reversed(root.parents):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            _private(parent)
            continue
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise PermissionError("unsafe setup parent")
        if os.name == "posix" and (info.st_uid not in (0, os.geteuid())
                                   or info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
            raise PermissionError("unsafe setup parent")
    _private(root)
    _private(root / "locks")
    return root


def _id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,79}", value)
            or re.fullmatch(r"locks|con|prn|aux|nul|(?:com|lpt)[0-9]", value, re.I)):
        raise ValueError("invalid setup id")
    return value


@contextmanager
def _open_private(path, *, lock=False):
    try:
        _verify(path)
    except FileNotFoundError:
        if not lock:
            raise
    flags = (os.O_RDWR | os.O_CREAT) if lock else os.O_RDONLY
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "r+b" if lock else "rb") as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), _verify(path)):
            raise PermissionError("setup file replaced")
        yield stream


def _try_lock(stream):
    if os.name == "nt":
        import msvcrt
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def _lock(path):
    # A byte range beyond EOF is lockable. Never read it, truncate the file
    # or unlink the inode. Closing the handle also releases it after a crash.
    with _open_private(path, lock=True) as stream:
        deadline = time.monotonic() + _LOCK_TIMEOUT
        while True:
            try:
                _try_lock(stream)
                break
            except OSError as error:
                if error.errno not in _CONTENTION or getattr(error, "winerror", None) not in (None, 33):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("setup busy, resume later") from None
                time.sleep(.05)
        yield


def _save(path, state):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            _verify(Path(name))
            stream.write(_json(state))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _selection(data):
    return plan.Selection(
        data["profile"], {k: cap.Identity(**v) for k, v in data["accounts"].items()},
        tuple(data["tools"]),
        tuple(plan.Operation(cap.Identity(**o["target"]), o["fields"], o["mode"])
              for o in data["operations"]), data["inputs"], data["merge_method"])


def start(id, selection, discovery, consent, adapter, *, root=None):
    """Save explicit approval and execute it. All supplied answers must be sanitized."""
    id = _id(id)
    plan.validate_consent(selection, discovery, consent)
    # Use the exact Mapping snapshots taken by preview, including inputs and
    # unchanged fields. Do not deepcopy a MappingProxyType with asdict().
    approved = json.loads(consent.scope)
    state = {"selection": approved["selection"], "scope": consent.scope,
             "approval": True, "scope_digest": _digest(consent.scope),
             "operations": [
                 dict(target=step["target"], action=step["action"], attempts=0, completed=False,
                      status="pending" if step["action"] in _WRITES else step["action"])
                 for step in approved["steps"]]}
    root = _root(root)
    folder = root / id
    with _lock(root / "locks" / ("session-" + id)):
        _private(folder, exclusive=True)
        _save(folder / "state.json", state)
    return resume(id, adapter, root=root)


def _restore(state):
    original = json.loads(state["scope"])
    selection = _selection(state["selection"])
    if (state.get("approval") is not True or state.get("scope_digest") != _digest(state["scope"])
            or state["scope"] != _json(original) or original["version"] != plan.SCOPE_VERSION
            or original["selection"] != json.loads(_json(asdict(selection)))
            or original["selection"] != state["selection"]):
        raise ValueError("saved approval does not match selection")
    for op, approved, saved in zip(selection.operations, original["steps"], state["operations"], strict=True):
        attempts = saved["attempts"]
        if (saved["target"] != approved["target"] or saved["target"] != asdict(op.target)
                or saved["action"] != approved["action"] or type(saved["completed"]) is not bool
                or type(attempts) is not int or not 0 <= attempts <= MAX_ATTEMPTS
                or bool(attempts) != ("condition" in saved)
                or (attempts and not re.fullmatch("[0-9a-f]{64}", saved["condition"]))
                or (saved["status"] in ("failed", "intent") and not attempts)
                or (saved["status"] == "success" and not saved["completed"])
                or (saved["completed"] and saved["status"] not in ("success", "held"))):
            raise ValueError("invalid setup checkpoint")
    return selection, original


def _expected(operation, approved):
    # Include fields that were already correct at approval, not just the patch.
    if operation.target.kind == "policy":
        fields = dict(approved["current_policy"])
        fields.update({d["field"]: d["after"] for d in approved["diffs"]})
        return fields
    return dict(operation.fields)


def _global_hold(selection, original, discovery):
    preview = plan.preview(replace(selection, operations=()), discovery)
    if preview.blockers:
        return "check account, tools, profile, active runs and conflicts"
    current = json.loads(preview.scope)
    if any(current[key] != original[key] for key in ("version", "tools", "merge_methods")):
        return "approval scope changed, review setup"
    for operation in selection.operations:
        if operation.mode == "manage" and plan._found(discovery.access.get(operation.target)) is not True:
            return "restore approved target permissions"
    return None


def _inspect(operation, approved, saved, discovery):
    """Return a verified result, the identical approved step, or a reason to hold."""
    try:
        record = plan._observe(operation.target, discovery)
    except ValueError:
        return "unknown", "verify target identity, revision and complete discovery"
    try:
        step = plan._step(operation, discovery)
    except ValueError:
        return "drift", "review incompatible target policy"

    # An external writer can win the guarded create even before our first
    # attempt. A change, in contrast, needs our own recorded intent.
    if (record is not None and (saved["attempts"] or approved["action"] == "create")
            and all(record.fields.get(k) == v for k, v in _expected(operation, approved).items())):
        return "success", "verified"
    if saved["completed"]:
        return "drift", "confirmed target missing or changed, review setup"
    if json.loads(_json(asdict(step))) != approved:
        return "drift", "target or approved patch changed, review setup"
    return "pending", step


def _review(index, selection, original, operations, adapter, *, readback=False):
    """Only unresolved observations may be isolated from a sibling write."""
    try:
        discovery = adapter.discover()
        reason = _global_hold(selection, original, discovery)
        if reason:
            return "held", reason
        steps = original["steps"]
        status, detail = _inspect(selection.operations[index], steps[index], operations[index], discovery)
        if status in ("unknown", "drift"):
            return "held", detail
        if status == "success" or readback:
            return status, detail
        for n, operation in enumerate(selection.operations):
            if n == index or operation.mode != "manage":
                continue
            sibling, reason = _inspect(operation, steps[n], operations[n], discovery)
            if sibling == "drift":
                return "held", reason
        return status, detail
    except Exception:
        # Adapter errors and malformed provider observations may contain
        # private data. Interruption (BaseException) leaves the intent intact.
        return "held", "check provider readback" if readback else "check provider discovery"


def _execute(index, selection, original, state, path, adapter, retry):
    operations = state["operations"]
    saved = operations[index]
    target = selection.operations[index].target
    status, detail = _review(index, selection, original, operations, adapter)
    if status != "pending":
        return status, detail
    step = detail
    if saved["attempts"] >= MAX_ATTEMPTS:
        return "held", "retry budget exhausted, review setup"
    if saved["attempts"] and retry != index:
        return "held", "correct condition and request named retry"
    try:
        if step.action == "create" and getattr(adapter, "atomic_create", False) is not True:
            return "held", "atomic create unavailable"
        condition = adapter.condition(target)
        if condition is None:
            return "held", "check provider condition"
        condition = _digest(condition)
    except Exception:
        return "held", "check provider condition"
    if condition == saved.get("condition"):
        return "held", "correct condition and request named retry"

    # The exact patch, absence/revision guard and identity are bound to this
    # index by the immutable scope. Count even interrupted provider calls.
    patch = {diff.field: diff.after for diff in step.diffs}
    saved.update(status="intent", attempts=saved["attempts"] + 1,
                 condition=condition, reason="write pending")
    _save(path, state)
    try:
        if step.action == "create":
            adapter.create_guarded(target, patch)
        else:
            adapter.update(step.precondition, patch)
    except Exception:
        pass  # Neither a provider error nor a positive response proves the effect.
    status, detail = _review(index, selection, original, operations, adapter, readback=True)
    if status == "pending":
        if saved["attempts"] >= MAX_ATTEMPTS:
            return "held", "retry budget exhausted, review setup"
        return "failed", "write not confirmed, correct condition and request named retry"
    return status, detail


def resume(id, adapter, *, retry=None, root=None):
    """Reconcile and continue an approved setup. Retry names one operation index."""
    id = _id(id)
    root = _root(root)
    path = root / id / "state.json"
    command = f"setup resume {id}"
    with _lock(root / "locks" / ("session-" + id)):
        _verify(path.parent, directory=True)
        with _open_private(path) as stream:
            state = json.load(stream)
        selection, original = _restore(state)
        operations = state["operations"]
        if retry is not None and (type(retry) is not int or not 0 <= retry < len(operations)
                                  or not operations[retry]["attempts"]
                                  or operations[retry]["completed"]
                                  or operations[retry]["attempts"] >= MAX_ATTEMPTS
                                  or operations[retry]["status"] not in ("failed", "intent", "held")):
            raise ValueError("named operation is not awaiting retry")
        for index, saved in enumerate(operations):
            if saved["action"] not in _WRITES:
                continue
            with _lock(root / "locks" / ("target-" + _digest(saved["target"]))):
                status, reason = _execute(index, selection, original, state, path, adapter, retry)
                if status == "success":
                    saved["completed"] = True
                saved.update(status=status, reason=reason)
                _save(path, state)
        progress = []
        for index, saved in enumerate(operations):
            item = {key: saved[key] for key in ("target", "action", "status", "attempts", "completed")}
            item["index"] = index
            if "reason" in saved:
                item["reason"] = saved["reason"]
            if not saved["completed"] and 0 < saved["attempts"] < MAX_ATTEMPTS:
                item["retry_command"] = f"{command} --retry-operation {index}"
            progress.append(item)
        return {"command": command, "retry_command": command + " --retry-operation <index>",
                "operations": progress}
