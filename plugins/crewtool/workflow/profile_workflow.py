"""Matched disposable configured tickets. Does not connect to services or read ticket state."""

import argparse
from collections import Counter
from contextlib import ExitStack, redirect_stdout
from functools import wraps
import io
import json
import os
import platform
import subprocess
import sys
from time import perf_counter
import time
import unittest
from unittest.mock import patch

SCENARIOS = ("normal", "localized", "unrelated")


def measure(scenario, *, baseline=False):
    import test_run
    w = test_run.w
    case = test_run.ConfiguredRuntimeTests()
    counts, elapsed = Counter(), Counter()
    seen = set()

    def instrument(obj, name, label):
        original = getattr(obj, name)

        @wraps(original)
        def timed(*args, **kwargs):
            key = label(*args, **kwargs) if callable(label) else label
            counts[key] += 1
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed[key] += perf_counter() - start

        stack.enter_context(patch.object(obj, name, timed))

    def process(args, **kwargs):
        if args[0] == "git":
            if args[1] == "update-ref" and "fixtureSetup" not in elapsed:
                elapsed["fixtureSetup"] = perf_counter() - setup
            signature = (os.getcwd(), tuple(args))
            if signature in seen:
                counts["repeat." + args[1]] += 1
            seen.add(signature)
            return "git." + args[1]
        return "testProcess"

    def stage(recovery, name, inputs, execute, **kwargs):
        if recovery.retry == name:
            counts["retry"] += 1
        return "stage." + name

    start = perf_counter()
    with ExitStack() as stack, redirect_stdout(io.StringIO()):
        git = w.git

        def local(*args):
            if args[0] in ("clone", "ls-remote"):
                return ""
            if args[0] == "fetch":
                return git("update-ref", "refs/remotes/origin/trunk", "refs/heads/trunk")
            return git(*args)

        stack.enter_context(patch.object(w, "git", local))
        # Only the isolated timing fixture bypasses the Windows private ACL probe.
        stack.enter_context(patch.object(w.stages, "check_private_storage", return_value=None))
        instrument(w.stages.Recovery, "run", stage)
        instrument(w, "save", "evidenceWrite")
        instrument(w, "worker_attempt", "model")
        instrument(w, "transition", "tracker")
        instrument(w, "fetch_main", "fetch")
        instrument(w, "archive_units", "suite")
        instrument(subprocess, "run", process)
        instrument(subprocess.Popen, "__init__", "processSetup")
        instrument(w.zipfile.ZipFile, "extractall", "extraction")
        instrument(time, "sleep", "sleep")
        setup = perf_counter()
        stack.callback(case.doCleanups)
        case.run_configured_ticket(scenario=scenario, baseline=baseline)
        elapsed["fixtureAndTicket"] = perf_counter() - setup
    total = perf_counter() - start
    # Child processes are active local work. Only explicit sleeps are idle here.
    return dict(scenario=scenario, active=round(total - elapsed["sleep"], 4),
                waiting=round(elapsed["sleep"], 4), counts=dict(counts),
                seconds={k: round(v, 4) for k, v in elapsed.items()})


def profile_tests():
    """Profile selected integration paths with no remote transport or provider."""
    import test_run
    durations = {}

    class Timings(unittest.TestResult):
        def startTest(self, test):
            super().startTest(test)
            self.start = perf_counter()

        def stopTest(self, test):
            durations[test.id()] = round(perf_counter() - self.start, 4)
            super().stopTest(test)

    names = ("manual", "rework_review_and_reverification", "failure_and_resume", "ui_lifecycle")
    suite = unittest.defaultTestLoader.loadTestsFromNames(["test_run.Workflow.test_" + n for n in names])
    git = test_run.w.git

    def local(*args):
        if args[0] in ("clone", "fetch") or args[:2] == ("ls-remote", "--heads"):
            return ""
        return git(*args)

    result = Timings()
    with patch.object(test_run.w, "git", local), redirect_stdout(io.StringIO()):
        suite.run(result)
    if not result.wasSuccessful():
        raise RuntimeError("Fixture failures: " + ", ".join(str(t) for t, _ in result.errors + result.failures))
    return dict(slowest=sorted(durations.items(), key=lambda item: -item[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--baseline", action="store_true", help="Expect the original archive-first worker contract")
    parser.add_argument("--tests", action="store_true", help="Time individual workflow tests instead")
    args = parser.parse_args()
    print(json.dumps(dict(platform=platform.platform(), python=platform.python_version(),
                          command=["python", "-B", *sys.argv], suite="python -B probe.py")))
    for _ in range(args.repeat):
        if args.tests:
            print(json.dumps(profile_tests()), flush=True)
            continue
        for scenario in SCENARIOS:
            print(json.dumps(measure(scenario, baseline=args.baseline)), flush=True)


if __name__ == "__main__":
    main()
