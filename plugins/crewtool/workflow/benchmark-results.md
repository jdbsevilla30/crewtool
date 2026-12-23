# CREW-29 verification measurements

Two matched passes through three disposable configured Guarded scenarios reduced total active time by **28.8%** (26.969 to 19.207 seconds per pass). All six revised runs used **one local fixture suite**. The 40% active-time target was missed. The historical 44m 32s run and 20m 05s of suites have different inputs and are excluded.

## Method

- Baseline production code was `09859a49d8df27b39a43a9e8d0fb84b251a1ddff`, measured before changing behavior. The comparison used the CREW-29 implementation. Windows 11 build 26300, CPython 3.13.17, Git for Windows 2.56.1.2, same machine, sequential scenarios, fresh temporary repository and ticket each time.
- From `plugins/crewtool` run `python -B workflow/profile_workflow.py --repeat 2`. Run `python -B workflow/profile_workflow.py --tests --repeat 2` separately for the selected integration timings. The fixture creates a trunk and assigned checkout, approves the exact review, runs real Git and the configured `python -B probe.py` from a disposable archive, and stops at simulated publication. The model, tracker, remote transport, secret scanner and publication are simulated. No real ticket, approval, remote or hosted run contributes time.
- To repeat the baseline in a disposable source copy of the pinned revision, overlay only `workflow/profile_workflow.py` and `workflow/test_run.py` from CREW-29 in the plugin. Append `--baseline` to the scenario command. This selects the original worker response and suite-count assertions. It does not change runner behavior.
- The restricted Windows token denied child creation under Python's private temporary directories and Git shell signal-pipe creation. These measurements used a process-local test shim for disposable directories (ordinary inherited access instead of requesting mode 0700), simulated remote refs and a mocked storage probe. The production ACL and archive checks are unchanged. Native host measurements may differ.
- Normal edits `probe.py`. Localized adds one review finding and an approved change to the probe's flush behavior. Unrelated adds one finding and a correction to `notes.md` only. Both retain the same approval through rework. The baseline worker received archive lines and returned the exact probe line. The revised worker returns a pending mapping, and the host records that same line. The fixture is an unknown project for focused selection, so it exercises conservative widening. Separate regression tests exercise parallelism and reuse.
- Each sample includes setup and cleanup. Active wall time includes local subprocesses. Wait time is measured explicit sleep. Approval, queue and hosted waits were absent. Durations of nested calls overlap and must not be summed.

| Scenario | Baseline active seconds | Revised active seconds | Wait seconds each | Suites per run before → after | Reduction |
| --- | --- | --- | --- | --- | --- |
| Normal | 5.2261, 6.5434 | 4.6834, 4.9010 | 0 | 1 → 1 | 18.6% |
| Localized | 10.0214, 10.9093 | 7.3497, 7.4270 | 0 | 2 → 1 | 29.4% |
| Unrelated | 10.4538, 10.7839 | 7.1056, 6.9468 | 0 | 2 → 1 | 33.8% |

## Cost and investigation

| Mean per run, before → after | Normal | Localized | Unrelated |
| --- | --- | --- | --- |
| Process launches | 179 → 128 | 287 → 191 | 287 → 191 |
| Repeated Git arguments in the same directory | 126 → 74 | 222 → 129 | 221 → 128 |
| Process setup seconds | 0.493 → 0.386 | 0.840 → 0.576 | 0.871 → 0.543 |
| Archive creation and extraction seconds | 0.037 → 0.039 | 0.085 → 0.047 | 0.084 → 0.052 |
| Archive stage body seconds | 0.132 → 0.140 | 0.298 → 0.164 | 0.291 → 0.160 |
| Checkpoint writes | 50 → 50 | 72 → 70 | 72 → 70 |
| Checkpoint write seconds | 0.064 → 0.070 | 0.105 → 0.098 | 0.105 → 0.096 |

Git startup and repeated state reads dominate these short probes. In localized rework, revision queries fell from 2.792 to 1.809 seconds and diffs from 2.262 to 0.927. Status rose from 1.067 to 1.789 seconds as one fresh status snapshot replaced multiple separate checks. Duplicate arguments include legitimate rechecks after mutation. Each run retained one tracker transition, 8 or 11 simulated fetches, 4 or 6 model launches and zero named retries. The tiny probe saved only about 0.13 seconds per correction. These remaining costs and run-to-run variation limit the measured gain.

Among the four separately timed revised Workflow tests, rework and reverification took 5.943 and 5.988 seconds, failure and resume 5.450 and 5.612, manual merge 4.902 and 5.128, and UI Only 4.178 and 4.564. Rework and resume exercise extra checkout and checkpoint validation. Three isolated setup/cleanup trials with transport mocked took 0.524, 0.489 and 0.521 seconds before fixture optimization. Preparing one seed took 0.443 seconds, then independent copies took 0.098, 0.095 and 0.113 seconds. Tests still own separate writable copies, bare remotes and registrations.

## Gate audit and limitations

The project archive selects `test_run.py`, including project, roster and nested launcher coverage. The hosted **Crewtool tests** job checks out the PR head on Ubuntu with Python 3.13, runs that command and adds explicit stage and launcher discovery. Its event title binds PR number, base and head. The wrapper validates the latest workflow path, event, revision, success, required job identity and rollup URL. Missing, ambiguous, pending, stale or failed evidence cannot confirm completion. Closure requires the matching merge parents and target ancestry. Different environments, archive construction and coverage preclude substitution.

These are local fixture results. The one-suite observation excludes focused diagnostics and hosted execution. Full project archive, separate stage and launcher checks, hosted duration, real model latency and end-to-end improvement remain unmeasured here. Retain both archive and hosted gates for AC1 through AC5.
