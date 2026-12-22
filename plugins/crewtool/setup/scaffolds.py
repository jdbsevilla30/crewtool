"""Generate a testable configured project in a disposable target."""
import base64
import json
import ntpath
from pathlib import Path, PureWindowsPath
import re
from fnmatch import fnmatchcase
import stat

from workflow import conventions, implementation, project, project_schema as schema, standards


TEMPLATES = Path(__file__).parent / "templates"
OWNERS = ".crewtool/scaffolds.json"
VALIDATOR = "workflow/conventions.py"
NODE_SETUP = """      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020
        with:
          node-version: '22.x'
"""


def _template(name):
    return (TEMPLATES / (name + ".tmpl")).read_text(encoding="utf8")


def _starters(cwd, command):
    if command == ["npm", "test"]:
        return {(Path(cwd) / name).as_posix(): _template("node/" + name).encode("utf8")
                for name in ("package.json", "package-lock.json", "index.js", "index.test.js")}
    if cwd == "." and tuple(command) == schema.PYTHON_TESTS:
        return {"app.py": _template("python/app.py").encode("utf8"),
                "tests/test_app.py": _template("python/test_app.py").encode("utf8")}
    raise ValueError("Use custom setup for an existing Python project")


def _workflow(config, node):
    job = "Node tests" if node else "Python tests"
    body = (_template("common/checks.yml")
            .replace("@@JOB@@", job)
            .replace("@@NODE@@", NODE_SETUP if node else "")
            .replace("@@CWD@@", json.dumps(config["cwd"], ensure_ascii=False))
            .replace("@@TEST@@", " ".join(config["test"])))
    displayed = re.findall(r"^    name: (.+)$", body, re.M)
    if displayed != [job] or config["jobs"] != displayed:
        raise ValueError("Required jobs must match unique workflow job names")
    return body.encode("utf8")


def _ordinary(path, *, directory=False):
    """Allow missing destinations, but never descend through a link or file."""
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            return False
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise FileExistsError(item)
        if item == path and not directory:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise FileExistsError(item)
        elif not stat.S_ISDIR(info.st_mode):
            raise FileExistsError(item)
    return True


def _require_exact_case(root, path):
    """Reject existing aliases that a case-sensitive checkout cannot resolve."""
    current = root
    for part in path.relative_to(root).parts:
        if not _ordinary(current, directory=True):
            return
        names = {entry.name for entry in current.iterdir()}
        if part not in names:
            if any(name.casefold() == part.casefold() for name in names):
                raise ValueError("Incorrect case in project path")
            return
        current /= part


def _locked_version_matches(requested, locked):
    """Support stable x.y.z pins, caret and tilde ranges without invoking npm."""
    def version(value):
        fields = value.split(".")
        if len(fields) != 3 or not all(re.fullmatch(r"0|[1-9][0-9]{0,15}", field) for field in fields):
            raise ValueError("Unsupported npm dependency version")
        parts = tuple(map(int, fields))
        # npm represents each component as a JavaScript safe integer.
        if max(parts) > 2**53 - 1:
            raise ValueError("Invalid npm dependency version")
        return parts

    if not isinstance(requested, str) or not isinstance(locked, str):
        return False
    operator = requested[:1] if requested.startswith(("^", "~")) else ""
    minimum = version(requested.removeprefix(operator))
    actual = version(locked)
    if operator == "~":
        return actual >= minimum and actual[:2] == minimum[:2]
    if operator == "^":
        # A caret fixes all components through the first nonzero component.
        fixed = next((i + 1 for i, part in enumerate(minimum) if part), 3)
        return actual >= minimum and actual[:fixed] == minimum[:fixed]
    return actual == minimum


def _valid_integrity(value):
    """Accept one canonical SRI digest. npm ci checks the actual tarball."""
    if not isinstance(value, str):
        return False
    algorithm, _, encoded = value.partition("-")
    size = {"sha256": 32, "sha384": 48, "sha512": 64}.get(algorithm)
    if not size or len(encoded) > 88:
        return False
    try:
        digest = base64.b64decode(encoded, validate=True)
    except ValueError:
        return False
    return len(digest) == size and base64.b64encode(digest).decode("ascii") == encoded


def _dependency_path(packages, path, name, *, peer):
    """Find the nearest installed copy, including scoped and hoisted packages."""
    if not re.fullmatch(r"(?:@[\w-][\w.-]*/)?[\w-][\w.-]*", name, re.ASCII):
        raise ValueError("Unsupported npm dependency name")
    prefix = path + "/" if path else ""
    if peer:
        # A peer must be visible alongside the dependent, not inside it.
        prefix = prefix.rpartition("node_modules/")[0]
    while True:
        candidate = prefix + "node_modules/" + name
        if candidate in packages:
            return candidate
        if not prefix:
            raise ValueError("Missing locked npm dependency")
        prefix = prefix.rpartition("node_modules/")[0]


def _check_source(directory, source):
    """Resolve local tarballs from the lockfile directory, even for nested entries."""
    if not isinstance(source, str):
        raise ValueError("Invalid locked npm source")
    if re.fullmatch(r"https?://[^/\\\s]+/[^\\\s]+", source):
        return
    if not source.startswith("file:"):
        raise ValueError("Unsupported locked npm source")

    # Accept literal relative paths only. URL escapes and home expansion can
    # otherwise make npm open a different file from the one checked here.
    name = source.removeprefix("file:").removeprefix("./")
    if (not implementation.repo_path(name)
            or not re.fullmatch(r"[\w@./-]+\.(?:tgz|tar|tar\.gz)", name)
            or any(part.lower() == "node_modules" or part.endswith(".") or _reserved(part)
                   for part in name.split("/"))):
        raise ValueError("Unsafe local npm source")
    path = directory / name
    _require_exact_case(directory, path)
    if not _ordinary(path):
        raise ValueError("Missing local npm source")


def _check_lock(directory, package, lock):
    packages = lock.get("packages")
    if (lock.get("lockfileVersion") not in (2, 3) or not isinstance(packages, dict)
            or not isinstance(packages.get(""), dict)):
        raise ValueError("Invalid npm lockfile")
    root = packages[""]
    groups = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
    for key in ("name", "version", *groups):
        if (key in package) != (key in root) or package.get(key) != root.get(key):
            raise ValueError("Stale npm lockfile")
    if package.get("workspaces") or package.get("overrides"):
        raise ValueError("Unsupported npm dependency layout")

    # Check every incoming version constraint, but expand each package only once.
    pending = [""]
    seen = {""}
    while pending:
        path = pending.pop()
        entry = packages[path]
        if entry.get("link") or entry.get("inBundle"):
            raise ValueError("Unsupported locked npm dependency")
        if path and not _valid_integrity(entry.get("integrity")):
            raise ValueError("Invalid locked npm dependency integrity")
        if "resolved" in entry:
            _check_source(directory, entry["resolved"])
        for key in groups:
            dependencies = entry.get(key, {})
            if not isinstance(dependencies, dict):
                raise ValueError("Invalid npm dependencies")
            for name, requested in dependencies.items():
                target = _dependency_path(packages, path, name, peer=key == "peerDependencies")
                locked = packages[target]
                if not isinstance(locked, dict) or not locked.get("version"):
                    raise ValueError("Missing locked npm dependency")
                if not _locked_version_matches(requested, locked["version"]):
                    raise ValueError("Incompatible locked npm dependency version")
                if target not in seen:
                    seen.add(target)
                    pending.append(target)
    if seen != packages.keys():
        raise ValueError("Unexpected npm lockfile entries")


def _custom(root, cwd, command):
    """Check reviewed inputs without running any target code or installing packages."""
    directory = root / cwd
    if command != ["npm", "test"]:
        discovery = directory / command[command.index("-s") + 1]
        pattern = command[-1] if "-p" in command else "test*.py"
        _require_exact_case(root, discovery)
        if not _ordinary(discovery, directory=True):
            raise ValueError("Missing Python discovery directory")
        if not any(
            fnmatchcase(path.name, pattern)
            and _ordinary(path)
            and re.fullmatch(r"[_a-z]\w*\.py", path.name, re.IGNORECASE)
            for path in discovery.iterdir()
        ):
            raise ValueError("Missing Python tests")
        return

    def read(name):
        path = directory / name
        _require_exact_case(directory, path)
        if not _ordinary(path):
            raise ValueError(f"Missing {name}")
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=project.unique)
        if not isinstance(data, dict):
            raise ValueError(f"Invalid {name}")
        return data

    package, lock = read("package.json"), read("package-lock.json")
    scripts = package.get("scripts")
    if (not isinstance(scripts, dict) or "pretest" in scripts or "posttest" in scripts
            or scripts.get("test") != json.loads(_template("node/package.json"))["scripts"]["test"]):
        raise ValueError("Expected locked npm ci and node --test")
    _check_lock(directory, package, lock)
    if not any(fnmatchcase(path.name, "*.test.js") and _ordinary(path)
               for path in directory.iterdir()):
        raise ValueError("Missing Node tests")


def _digest(name, data):
    return standards.digest(name, data).decode("ascii")


def _record(files):
    # Keep ownership outside the payloads, including strict JSON and the copied validator.
    data = json.dumps(files, sort_keys=True).encode("utf8")
    record = {"files": files, "digest": _digest(OWNERS, data)}
    return (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf8")


def _write(root, files):
    # Check the entire plan before writes, including aliases on an empty target.
    spellings = {}
    for name in (*files, OWNERS):
        prefix = []
        for part in name.split("/"):
            prefix.append(part)
            path = "/".join(prefix)
            if spellings.setdefault(path.casefold(), path) != path:
                raise ValueError("Conflicting case in planned scaffold paths")
    index = root / OWNERS
    previous = {}
    try:
        _require_exact_case(root, index)
        if _ordinary(index):
            raw = index.read_bytes()
            previous = json.loads(raw)["files"]
            if not isinstance(previous, dict) or not previous or raw != _record(previous):
                return [OWNERS]
    except (FileExistsError, ValueError, TypeError, KeyError):
        return [OWNERS]

    # Preflight the complete contract before publishing even one of its files.
    # A rename would leave the old workflow running without an ownership record.
    collisions = [name for name in previous if name.startswith(project.WORKFLOWS) and name not in files]
    existing = set()
    for name in files:
        path = root / name
        try:
            _require_exact_case(root, path)
            if _ordinary(path):
                existing.add(name)
                if previous.get(name) != _digest(name, path.read_bytes()):
                    collisions.append(name)
        except FileExistsError:
            collisions.append(name)
    if collisions:
        return collisions

    files[OWNERS] = _record({name: _digest(name, data) for name, data in files.items()})
    if previous:
        existing.add(OWNERS)
    for name, data in files.items():
        path = root / name
        if name in existing:
            if path.read_bytes() != data:
                path.write_bytes(data)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    return []


def _reserved(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def generate(root, setup, *, custom=False):
    """Render a version 1 setup and return colliding paths. Custom targets supply tests.

    Select the stack with project.test and its repository-relative project.cwd.
    Pending setups stay local, including any job names retained by publish_project.
    """
    root = Path(root).absolute()
    config = schema.publish_project(setup, root=root)
    if setup["stack"] == "pending":
        return []
    cwd = config.setdefault("cwd", ".")
    if cwd != "." and (not implementation.repo_path(cwd)
                       or (cwd.lower() + "/").startswith(VALIDATOR + "/")
                       or any(part.lower() in (".crewtool", ".github") or part.endswith(".")
                              or _reserved(part) for part in cwd.split("/"))):
        raise ValueError("Unsafe project directory")
    workflow = config.setdefault("workflow", "checks.yml")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+\.ya?ml", workflow) or _reserved(workflow):
        raise ValueError("Invalid workflow filename")
    states = config.get("linearStates", project.LINEAR_STATES)
    if len(set(states)) != 3 or len(states) != 3 or not all(map(project.text, states)):
        raise ValueError("Expected three distinct Linear states")
    command = config.get("test")
    if not command:
        raise ValueError("Missing reviewed test command")
    node = command == ["npm", "test"]
    config.setdefault("jobs", ["Node tests" if node else "Python tests"])
    manifest = schema.serialize_project(config)
    if len(manifest) > 8192:
        raise ValueError("Project manifest too large")

    try:
        _require_exact_case(root, root / cwd)
        # npm gives shrinkwrap precedence over the reviewed package-lock.json.
        if node:
            shrinkwrap = root / cwd / "npm-shrinkwrap.json"
            _require_exact_case(root, shrinkwrap)
            if _ordinary(shrinkwrap):
                raise ValueError("Unexpected npm shrinkwrap")
        if custom:
            _custom(root, cwd, command)
    except FileExistsError as error:
        item = error.args[0]
        return [item.relative_to(root).as_posix() if item.is_relative_to(root) else "."]
    files = {} if custom else _starters(cwd, command)
    files[VALIDATOR] = Path(conventions.__file__).read_bytes()
    files[project.WORKFLOWS + workflow] = _workflow(config, node)
    files[project.MANIFEST] = manifest
    return _write(root, files)
