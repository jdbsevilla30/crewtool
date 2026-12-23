"""Compare configured ticket fixtures from the verified and baseline archives."""

from collections import defaultdict
import json
import os
from pathlib import Path
import shutil
from statistics import mean
import subprocess
import sys
from tempfile import TemporaryDirectory


def run_profiler(directory, *options):
    command = [sys.executable, "-B", "workflow/profile_workflow.py", "--repeat", "1"]
    output = subprocess.check_output([*command, *options], cwd=directory, encoding="utf8", timeout=120)
    return list(map(json.loads, output.splitlines()))


def profile(directory, *, baseline):
    options = ("--baseline",) if baseline else ()
    metadata, *observations = run_profiler(directory, *options)
    scenarios = {item["scenario"] for item in observations}
    if len(observations) != 3 or scenarios != {"normal", "localized", "unrelated"}:
        raise ValueError("Expected one observation for each configured ticket scenario")
    return dict(metadata=metadata, observations=observations)


def test_timings(directory):
    _, result = run_profiler(directory, "--tests")
    entries = result["slowest"]
    timings = dict(entries)
    if not timings or len(timings) != len(entries):
        raise ValueError("Expected unique individual test timings")
    return timings


def main():
    source = Path(__file__).resolve().parents[1]
    benchmark_base = Path(os.environ["CREWTOOL_BASELINE"]) / "plugins" / "crewtool"
    revisions = {label: os.environ["CREWTOOL_" + variable + "_REVISION"]
                 for label, variable in (("baseline", "BASELINE"), ("candidate", "SOURCE"))}
    runs = defaultdict(list)
    tests = defaultdict(list)
    with TemporaryDirectory(prefix="workflow-comparison-") as temporary:
        baseline = Path(temporary) / "crewtool"
        shutil.copytree(benchmark_base, baseline)
        # Run the same fixture against both revisions. The baseline production files
        # stay at their archived versions.
        for name in ("profile_workflow.py", "test_run.py"):
            shutil.copyfile(source / "workflow" / name, baseline / "workflow" / name)
        for label, directory in (("baseline", baseline), ("candidate", source),
                                 ("candidate", source), ("baseline", baseline)):
            runs[label].append(profile(directory, baseline=label == "baseline"))
            tests[label].append(test_timings(directory))

    names = tests["baseline"][0].keys()
    if any(run.keys() != names for observations in tests.values() for run in observations):
        raise ValueError("Baseline and candidate must time the same individual tests")

    def totals(label):
        return [sum(item["active"] for item in run["observations"]) for run in runs[label]]

    baseline_seconds = mean(totals("baseline"))
    candidate_seconds = mean(totals("candidate"))
    reduction = 1 - candidate_seconds / baseline_seconds
    candidate_suite_counts = [{item["scenario"]: item["counts"]["suite"] for item in run["observations"]}
                              for run in runs["candidate"]]
    print(json.dumps(dict(revisions=revisions, baseline_seconds=baseline_seconds,
                          candidate_seconds=candidate_seconds, reduction=reduction,
                          target_reduction=0.40, target_met=reduction >= 0.40,
                          candidate_suite_counts=candidate_suite_counts,
                          one_suite_per_scenario=all(count == 1 for run in candidate_suite_counts
                                                     for count in run.values()))))
    timings = [dict(test=name, baseline_seconds=[run[name] for run in tests["baseline"]],
                    candidate_seconds=[run[name] for run in tests["candidate"]]) for name in names]
    timings.sort(key=lambda item: mean(item["candidate_seconds"]), reverse=True)
    print(json.dumps(dict(test_timings=timings)))
    for label, observations in runs.items():
        for run in observations:
            print(json.dumps(dict(archive=label, **run)))


if __name__ == "__main__":
    main()
