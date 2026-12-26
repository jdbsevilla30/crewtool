"""Validate archive commands in the published project contract."""

import re


ARCHIVE_CHECK_NAME = r"[a-z][a-z0-9-]{0,47}"


def archive_args(command):
    if (not isinstance(command, list) or not 0 < len(command) <= 32
            or not all(isinstance(arg, str) and len(arg) <= 512
                       and not re.search(r"[\x00-\x1f\x7f]", arg) for arg in command)
            or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]*", command[0])):
        raise ValueError("Expected an argument array starting with a program name on PATH")
    return tuple(command)


def linear_project(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}|[a-zA-Z0-9][a-zA-Z0-9_-]{0,30}",
            value):
        raise ValueError("linearProject must be a Linear project UUID, slug ID or custom identifier")
    return value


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
