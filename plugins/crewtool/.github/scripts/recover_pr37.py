"""Fixed Ubuntu reproduction and replay for WEE-28. No caller-supplied targets."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

REPO = "jdbsevilla30/applicant-reporting"
BASE = "b383b1eafe49ad816a602e6436fa4bb9ec0a5416"
HEAD = "582f9eb0ec5420c49cb379fd29cbbf1ace811e72"
MERGE = "e74753f40b9323887f9510096e41c81217c8d0f3"
TREE = "a0bc93fed0cb6c03f06aef2c0a2086f0930bff0d"
HARNESS = "workflow/test_run.py"
ORIGINAL = "b7235213babdacf4e5a6f33d49cf3cf4c09c861b"
CORRECTED = "0d44919b8bb2bb7ba73ed9e16c8d424e5a63ac56"
ANCHOR = b"w.ticket, w.session = ticket, session\n"
INSERT = b'w.agent_environment = lambda: "simulated"\n'
PATCH = "e5ec62c99fda5a4b6c67d4cac2df162aa2cdec02cda8ef6f871a726f9bf3e4b9"
MARK = "PR37-EVIDENCE "
DISCOVERY = "Set CODEX_BIN to native Codex executable"


def require(valid, reason):
    if not valid:
        raise RuntimeError(reason)


def blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def corrected(data):
    require(blob(data) == ORIGINAL and data.count(ANCHOR) == 1
            and hashlib.sha256(INSERT).hexdigest() == PATCH, "Unexpected simulator")
    result = data.replace(ANCHOR, ANCHOR + INSERT)
    require(blob(result) == CORRECTED, "Unexpected correction")
    return result


def history(git):
    require(git("show", "-s", "--format=%P", MERGE) == BASE + " " + HEAD
            and git("merge-base", BASE, HEAD) == BASE
            and git("merge-tree", "--write-tree", BASE, HEAD) == TREE
            and all(git("rev-parse", rev + "^{tree}") == TREE for rev in (HEAD, MERGE)),
            "Unexpected PR 37 history")


def classify(output, code, baseline):
    # Ubuntu skips exactly the Windows ACL probe. Reject partial or mixed runs.
    summaries = re.findall(
        r"Passed!\s*-\s*Failed:\s*0,\s*Passed:\s*([1-9]\d*),\s*Skipped:\s*0,\s*Total:\s*(\d+)\b",
        output)
    require(len(summaries) == 1 and summaries[0][0] == summaries[0][1]
            and output.count("Passed!") == 1 and "Failed!" not in output,
            "Incomplete NUnit results")
    results = re.findall(r"(?m)^(?:FAILED|OK)\b.*$", output)
    failures = re.findall(r"(?m)^(?:FAIL|ERROR): .*$", output)
    runs = re.findall(r"(?m)^Ran .* tests? in .*$", output)
    require(len(runs) == 1 and re.fullmatch(r"Ran 77 tests in \d+\.\d+s", runs[0]),
            "Unexpected Python discovery")
    if baseline:
        workers = re.findall(r"EX-\d+: [^\r\n]+", output)
        require(code == 1 and results == ["FAILED (failures=1, skipped=1)"]
                and failures == ["FAIL: test_parallel_queue (test_run.Workflow.test_parallel_queue)"]
                and "AssertionError: 'planning' != 'review'" in output
                and sorted(workers) == [f"EX-1: {DISCOVERY}", f"EX-2: {DISCOVERY}", "EX-3: Unassigned"],
                "Unrecognized queue failure")
    else:
        require(code == 0 and not failures and results == ["OK (skipped=1)"],
                "Corrected suite failed")
    return int(summaries[0][0])


def evidence(source, run, attempt, count):
    return dict(source=source, run=run, attempt=attempt, base=BASE, head=HEAD, merge=MERGE,
                tree=TREE, original=ORIGINAL, corrected=CORRECTED, correction=PATCH,
                conventions="success", suites=[
                    dict(revision=rev, nunit=count, python=77, skipped=1, result=result)
                    for rev, result in ((HEAD, "queue-discovery-failure"),
                                        (HEAD, "success"), (MERGE, "success"))])


def checkout(root, revision, patched=False):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    require(git("rev-parse", "HEAD") == revision
            and git("rev-parse", "HEAD^{tree}") == TREE
            and git("status", "--porcelain", "--untracked-files=all") ==
            ("M " + HARNESS if patched else "")
            and not git("diff", "--cached", "--name-only"), "Unexpected checkout delta")
    if patched:
        require(git("diff", "--raw", "--no-abbrev").startswith(":100644 100644 ")
                and blob((root / HARNESS).read_bytes()) == CORRECTED, "Invalid simulator delta")
    return git


def main():
    source = os.environ["GITHUB_SHA"]
    require(subprocess.check_output(["git", "-C", "trusted", "rev-parse", "HEAD"],
                                    text=True).strip() == source, "Wrong replay source")
    history(checkout(Path("merge"), MERGE))
    suites = [(Path("baseline"), HEAD), (Path("head"), HEAD), (Path("merge"), MERGE)]
    for root, revision in suites:
        checkout(root, revision)
        corrected((root / HARNESS).read_bytes())
    counts = []
    for root, revision in suites:
        baseline = root.name == "baseline"
        if not baseline:
            path = root / HARNESS
            path.write_bytes(corrected(path.read_bytes()))
            subprocess.run(["python", "-B", "workflow/conventions.py", "--range", BASE, revision],
                           cwd=root, check=True)
        checkout(root, revision, not baseline)
        result = subprocess.run(["npm", "test"], cwd=root, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=1200)
        counts.append(classify(result.stdout, result.returncode, baseline))
        checkout(root, revision, not baseline)
    require(len(set(counts)) == 1, "Changed NUnit discovery")
    record = evidence(source, int(os.environ["GITHUB_RUN_ID"]),
                      int(os.environ["GITHUB_RUN_ATTEMPT"]), counts[0])
    print(MARK + json.dumps(record, sort_keys=True))


if __name__ == "__main__":
    main()
