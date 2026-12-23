"""Validation and serialization for local setup and published projects."""
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

PROJECT_KEYS = frozenset(("test", "cwd", "workflow", "jobs", "linearStates", "linearProject"))
SETUP_KEYS = frozenset(("version", "stack", "project", "local"))
_DISCOVERY = ("python", "-B", "-m", "unittest", "discover", "-s", "workflow", "-p", "test_run.py")
PYTHON_TESTS = ("python", "-B", "-m", "unittest", "discover", "-s", "tests")
_SENSITIVE = re.compile(
    r"(?i:secret|password|token|(?:api|private)[_ -]?key|\bbearer\s+\S)|[A-Za-z0-9_+/=-]{32,}"
)


def _text(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value) or _SENSITIVE.search(value):
        raise ValueError("invalid or unsafe text")


def _path(value, root=None):
    _text(value, r"[\w./-]+")
    posix, windows = PurePosixPath(value), PureWindowsPath(value)
    if (posix.is_absolute() or windows.is_absolute() or windows.drive
            or "\\" in value or any(part == ".." for part in posix.parts)):
        raise ValueError("unsafe path")
    base = Path(root or Path.cwd()).resolve()
    if not (base / value).resolve().is_relative_to(base):
        raise ValueError("path escapes workspace")
    return value


def _test_command(command, cwd, root):
    # Version 1 accepts complete argument vectors only, with no extra options.
    if command == ["npm", "test"]:
        return
    if tuple(command) not in (_DISCOVERY, PYTHON_TESTS):
        raise ValueError("unsupported setup test command")
    # Even the fixed discovery directory can be a link outside the checkout.
    _path(command[command.index("-s") + 1], Path(root or Path.cwd()) / cwd)


def linear_project(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value):
        try:
            _text(value, r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,30}")
        except ValueError:
            raise ValueError("linearProject must be a Linear project UUID, slug ID or custom identifier") from None
    return value


def validate_project(project, *, strict=False, root=None):
    if not isinstance(project, dict) or set(project) - PROJECT_KEYS:
        raise ValueError("unknown project fields")
    for key, value in project.items():
        if key == "linearProject":
            linear_project(value)
        elif key in ("cwd", "workflow"):
            if strict:
                _path(value, root)
            elif not isinstance(value, str) or not value:
                raise ValueError("invalid path")
        else:
            if not isinstance(value, list) or not value:
                raise ValueError("expected a nonempty list")
            for item in value:
                if not isinstance(item, str) or not item:
                    raise ValueError("invalid text")
                if strict and key != "test":
                    _text(item, r"\w[\w .-]*")
    if strict and "test" in project:
        _test_command(project["test"], project.get("cwd", "."), root)
    return project


def validate_setup(setup, root=None):
    if not isinstance(setup, dict) or set(setup) - SETUP_KEYS:
        raise ValueError("unknown setup fields")
    if type(setup.get("version")) is not int or setup["version"] != 1:
        raise ValueError("unsupported setup version")
    if setup.get("stack") not in ("pending", "configured"):
        raise ValueError("invalid stack")
    validate_project(setup.get("project", {}), strict=True, root=root)
    local = setup.get("local", {})
    if not isinstance(local, dict) or set(local) - {"workspace"}:
        raise ValueError("unknown local fields")
    if "workspace" in local:
        _path(local["workspace"], root)
    return setup


def load_project(data):
    try:
        project = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as error:
        raise ValueError("invalid project JSON") from error
    return validate_project(project)


def serialize_project(project, original=None):
    validate_project(project)
    if original is not None and load_project(original) == project:
        return original
    return (json.dumps(project, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def publish_project(setup, existing=None, root=None):
    validate_setup(setup, root=root)
    result = {} if existing is None else dict(validate_project(existing))
    incoming = setup.get("project", {})
    if setup["stack"] == "pending":
        # Leave a working project intact, including its implicit defaults.
        if not {"test", "workflow", "jobs"} <= result.keys():
            for key in ("workflow", "jobs", "linearStates", "linearProject"):
                if key in incoming:
                    result.setdefault(key, incoming[key])
        return result

    result.update(incoming)
    # A partial update can inherit either half of the runtime contract.
    if "test" in incoming or "cwd" in incoming:
        runtime = {key: result[key] for key in ("test", "cwd") if key in result}
        validate_project(runtime, strict=True, root=root)
    return result
