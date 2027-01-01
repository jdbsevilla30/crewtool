"""Shared verification policy. CI runs only the copy checked out from the PR base."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

VERSION = "4"
TIERS = ("guarded", "guided", "ui-only")
COMPARISON = ("Guarded runs local and hosted units. Guided runs local units. UI Only "
              "requires cosmetic scope and rendering and interaction checks instead of local units. "
              "Both exceptions require signed authorization to omit hosted units.")
# Provision through a separately reviewed Guarded change. Identity -> OpenSSH public key.
SIGNERS = {}
MARKER = "<!-- verification-v1\n"
LIMIT = 16384
GUARDED_FILES = frozenset({
    "workflow/run.py", "workflow/scheduler.py", "workflow/tier_policy.py",
    "workflow/test_run.py", "workflow/test_tier_policy.py", "workflow/test_conventions.py",
    "workflow/usage.md", ".agents/skills/project-plan/SKILL.md",
    ".agents/skills/project-implement/SKILL.md",
})


def allowed_paths(paths, approved, tier):
    """Use the same exact repository names for implementation and committed updates."""
    if (not isinstance(paths, list) or not paths or not isinstance(approved, list)
            or tier not in TIERS):
        return False
    for path in paths:
        if (not isinstance(path, str) or path not in approved or not path or path.startswith("-")
                or re.search(r"[\\:\x00-\x1f]", path)):
            return False
        parts = path.split("/")
        if any(not part or part.endswith((" ", ".")) or part.lower() == ".git"
               for part in parts):
            return False
        if parts[0].lower() in ("workflow", ".agents"):
            if tier != "guarded" or path not in GUARDED_FILES:
                return False
    return True


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def controlled(path):
    name = path.lower()
    return (name.startswith(("workflow/", ".github/", ".agents/", ".githooks/"))
            or name in {"agents.md", "contributing.md", "package.json", "package-lock.json",
                        "linear-plan.sh", "global.json", ".gitattributes"}
            or name.endswith((".csproj", ".targets", ".props", ".sln", ".slnx")))


# Preserve the mandatory tier without publishing a private ticket identifier.
GUARDED_TICKET = "4879051c5196013ecd82ef053711be0eddc837b3dadb6975c52b69acd97b7cb7"


def requires_guarded(key):
    return isinstance(key, str) and sha(key.encode()) == GUARDED_TICKET


def eligible(key, plan, tier):
    if tier == "guarded":
        return True
    if (requires_guarded(key) or plan["hosted"] or any(map(controlled, plan["paths"]))
            or plan["impact"] == "uncertain"):
        return False
    return tier == "guided" or (
        tier == "ui-only" and plan["impact"] == "cosmetic"
        and not plan["units"] and plan["render"].strip() and plan["interaction"].strip()
        and plan["render"] != plan["interaction"]
        and any(p != "CHANGELOG.md" for p in plan["paths"])
        and all(p == "CHANGELOG.md" or ui_path(p) for p in plan["paths"])
    )


def recommend(key, plan):
    if eligible(key, plan, "ui-only"):
        return "ui-only"
    if plan["impact"] == "local" and eligible(key, plan, "guided"):
        return "guided"
    return "guarded"


def ui_path(path):
    return re.fullmatch(r"src/Reporting/Client/(?:[\w-]+/)*[\w-]+\.(?:css|tsx|html)", path)


def cosmetic(path, old, new):
    """Conservative subset. Preserve selectors, markup, expressions and attributes."""
    if not ui_path(path) or old == new or max(len(old), len(new)) > 100000:
        return False
    if path.endswith(".css"):
        # Only literal color declarations in simple rules, no imports or escapes.
        rule = r"[.#\w>-]+\s*\{(?:\s*(?:color|background-color|border-color)\s*:\s*#[0-9a-fA-F]{6}\s*;)+\s*\}"
        return (all(re.fullmatch(r"(?:\s*" + rule + r")+\s*", v) for v in (old, new))
                and re.sub(r":\s*#[\da-fA-F]{6}", ":", old)
                == re.sub(r":\s*#[\da-fA-F]{6}", ":", new))
    # In a textarea, tag-shaped text is the submitted default value. Accept
    # only static display elements, excluding raw text, attributes and code.
    markup = r"(?:</?(?:main|section|article|div|header|footer|h[1-6]|p|span)>|[\w\s.,!?-])+"
    if not all(re.fullmatch(markup, value) for value in (old, new)):
        return False
    label = r"(<(h[1-6]|p|span)>)[\w .,!?-]+(?=</\2>)"
    return re.sub(label, r"\1", old) == re.sub(label, r"\1", new)


def child_environment():
    return {key: value for key, value in os.environ.items() if key != "LINEAR_API_KEY"}


def git_bytes(*args):
    return subprocess.check_output(["git", *args], env=child_environment(), timeout=90)


def changes(base, head):
    diff = git_bytes("diff", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
                     "--no-textconv", "--no-color", base, head, "--")
    names = git_bytes("diff", "--name-only", "--no-renames", "-z", base, head, "--")
    return sha(diff), names.decode().split("\0")[:-1]


def safe_scope(base, head, paths, tier):
    if tier == "guarded":
        return True
    if not paths or any(map(controlled, paths)):
        return False
    if tier == "guided":
        return True
    if tier != "ui-only" or not any(ui_path(p) for p in paths):
        return False
    for path in paths:
        if path == "CHANGELOG.md":
            continue
        if not ui_path(path):
            return False
        blobs = []
        for ref in (base, head):
            entry = git_bytes("ls-tree", ref, "--", path)
            if not entry.startswith(b"100644 blob "):
                return False
            blobs.append(git_bytes("cat-file", "blob", ref + ":" + path).decode())
        if not cosmetic(path, *blobs):
            return False
    return True


def statement(repo, number, ticket, base, head, body, identity, evidence):
    tier = evidence["tier"]
    decision = evidence["decision"]
    diff, paths = changes(base, head)
    if (tier not in TIERS[1:] or requires_guarded(ticket) or not safe_scope(base, head, paths, tier)
            or evidence["location"] != "local" or not decision["confirmedAt"]
            or any(decision[k] != evidence[k] for k in ("ticket", "policy", "tier", "version", "reason"))
            or evidence["diff"] != diff or evidence["head"] != head or evidence["base"] != base
            or evidence["policy"] != VERSION or evidence["ticket"] != ticket
            or not re.fullmatch("[a-f0-9]{64}", evidence["version"])
            or not evidence["reason"].strip() or not evidence["checks"]):
        raise ValueError("Ineligible exception")
    passed = set()
    for check in evidence["checks"]:
        if (not check["id"].strip() or not check["command"].strip()
                or not check["result"].strip() or check["result"].splitlines() != [check["result"]]
                or not re.fullmatch("[a-f0-9]{64}", check.get("outputDigest", ""))
                or check["outcome"] != "passed"):
            raise ValueError("Incomplete local evidence")
        passed.add(check["command"])
    omitted = ["hosted npm test"]
    if tier == "guided":
        if "npm test" not in passed:
            raise ValueError("Missing local units")
    else:
        targets = {evidence["render"], evidence["interaction"]}
        if len(targets) != 2 or "" in targets or not targets <= passed or "npm test" in passed:
            raise ValueError("Missing UI evidence or inconsistent omission")
        omitted.append("local npm test")
    return dict(repository=repo, number=number, ticket=ticket, base=base, head=head,
                diff=diff, body=sha(body.encode()), policy=VERSION, tier=tier,
                version=evidence["version"], identity=identity, omitted=omitted,
                reason=evidence["reason"], evidence=sha(canonical(evidence).encode()))


def verify_signature(data, signature):
    identity = data["identity"]
    if identity not in SIGNERS or not re.fullmatch(r"[\w.-]+", identity):
        return False
    with tempfile.TemporaryDirectory() as folder:
        allowed = Path(folder, "allowed")
        allowed.write_text(identity + " " + SIGNERS[identity] + "\n", encoding="ascii")
        sig = Path(folder, "statement.sig")
        sig.write_bytes(signature.encode("ascii"))
        return subprocess.run(
            ["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", identity,
             "-n", "ticket-verification", "-s", str(sig)],
            input=canonical(data).encode(), capture_output=True, timeout=10, env=child_environment()
        ).returncode == 0


def validate(body, repo, number, ticket, base, head):
    prefix, section = body.replace("\r\n", "\n").strip().split("\n\n" + MARKER)
    if len(section) > LIMIT or not section.endswith("\n-->") or MARKER in prefix:
        raise ValueError("Invalid authorization section")
    packet = json.loads(section[:-4])
    if set(packet) != {"statement", "evidence", "signature"} or canonical(packet) != section[:-4]:
        raise ValueError("Noncanonical authorization")
    expected = statement(repo, number, ticket, base, head, prefix,
                         packet["statement"]["identity"], packet["evidence"])
    if canonical(expected) != canonical(packet["statement"]) or not verify_signature(
            expected, packet["signature"]):
        raise ValueError("Invalid authorization")
    return expected["tier"]


def hosted():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    pr = event["pull_request"]
    repo = os.environ["GITHUB_REPOSITORY"]
    body = pr.get("body") or ""
    if "<!-- verification-v1" not in body:
        print("No signed exception. Running full suite.")
        return
    try:
        if pr["head"]["repo"]["full_name"] != repo:
            raise ValueError("External PR")
        ticket = re.search(r"\(([A-Z][A-Z0-9]*-\d+)\)$", pr["title"])[1]
        tier = validate(body, repo, event["number"], ticket, pr["base"]["sha"], pr["head"]["sha"])
    except Exception:
        print("::warning::Unverified exception. Running full suite. Reconcile before merge.")
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("disputed=true", file=out)
        return
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("tier=" + tier, file=out)


if __name__ == "__main__":
    hosted()
