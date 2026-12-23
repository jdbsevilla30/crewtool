"""Validation and serialization for local setup and published projects."""
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

PROJECT_KEYS = frozenset(("test", "cwd", "workflow", "jobs", "linearStates", "linearProject", "checks"))
ARCHIVE_CHECK_NAME = r"[a-z][a-z0-9-]{0,47}"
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


def archive_args(command):
    if (not isinstance(command, list) or not 0 < len(command) <= 32
            or not all(isinstance(arg, str) and len(arg) <= 512
                       and not re.search(r"[\x00-\x1f\x7f]", arg) for arg in command)
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", command[0])):
        raise ValueError("Expected an argument array starting with a program name on PATH")
    return tuple(command)


def validate_archive_checks(value, test):
    if not isinstance(value, dict) or len(value) > 8:
        raise ValueError("Expected up to eight named archive checks")
    commands = {tuple(test)}
    for name, spec in value.items():
        if (not isinstance(name, str) or not re.fullmatch(ARCHIVE_CHECK_NAME, name)
                or not isinstance(spec, dict) or "command" not in spec
                or spec.keys() - {"command", "cwd", "baseline", "required"}):
            raise ValueError("Invalid archive check name or fields")
        argv = archive_args(spec["command"])
        if argv in commands:
            raise ValueError("Archive check commands must be distinct")
        commands.add(argv)
        if "cwd" in spec and (not isinstance(spec["cwd"], str) or not spec["cwd"]):
            raise ValueError("Archive check cwd must be repository-relative")
        if "required" in spec and not isinstance(spec["required"], bool):
            raise ValueError("Archive check required must be a boolean")
        baseline = spec.get("baseline")
        if "baseline" in spec and (not isinstance(baseline, str) or not re.fullmatch(r"[0-9a-f]{40}", baseline)):
            raise ValueError("Archive check baseline must be a full commit SHA")


def validate_project(project, *, strict=False, root=None):
    if not isinstance(project, dict) or set(project) - PROJECT_KEYS:
        raise ValueError("unknown project fields")
    for key, value in project.items():
        if key == "linearProject":
            linear_project(value)
        elif key == "checks":
            if strict:
                raise ValueError("Publish additional archive checks in .crewtool/project.json")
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
    if "checks" in project:
        validate_archive_checks(project["checks"], project.get("test", ()))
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
