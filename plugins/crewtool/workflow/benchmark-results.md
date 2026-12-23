# CREW-29 verification measurements

In the earlier CREW-29 comparison, all 12 revised fixture tickets ran **one local probe suite each**. Active time fell **23.3%** when the baseline and revised passes ran in both orders, below the 40% target. The measurements below predate the scope correction. Performance on the corrected head remains unverified. The first comparison measured a 46.6% decrease, but Git calls were slower during its baseline. Neither comparison includes real hosted or approval waits. The earlier 28.8% result and the historical 44m 32s ticket used different runs and are excluded.

## Method

- Compared production code at `09859a49d8df27b39a43a9e8d0fb84b251a1ddff` with the corrected CREW-29 working files based on `bd31b06`. Windows 11 build 26300, CPython 3.13.17, Git for Windows 2.56.1.2. Each scenario starts with a fresh temporary repository and ticket. Only the baseline copy received the matching `workflow/profile_workflow.py` and `workflow/test_run.py` overlay. The baseline flag selects the original worker response and suite-count expectations.
- From `plugins/crewtool` the harness ran `python -B workflow/profile_workflow.py --repeat 2` and `python -B workflow/profile_workflow.py --tests --repeat 2` with `--baseline` on the pinned copy. It then ran four more scenario passes with `--repeat 1` in baseline, corrected, corrected, baseline order. The extra comparison helps separate process startup variation from fewer launches.
- The Windows sandbox denied child creation in Python's private temporary directories. A process-local test shim used inherited permissions for disposable directories and disabled user and system Git configuration. The profiler simulates remote refs, storage probing for the probe archive, the tracker, worker, scanner and publication. Production storage checks are unchanged.
- Each ticket approves the exact fixture brief and edits `probe.py`. Localized adds a finding and changes the probe's flush behavior. Unrelated adds a finding and changes only `notes.md` during rework. The baseline worker returned an observed archive line. The corrected worker leaves the command pending for the host to attach the actual result. These unknown projects go directly to the full probe suite after review. Separate tests cover diagnostic overlap and reuse.
- Active wall time includes setup, cleanup and subprocesses. Explicit sleep was **0 seconds in every scenario**. Approval, queue and hosted waits were absent. Nested timings overlap and cannot be summed.

## Active seconds and local suites

| Scenario | Baseline, two passes | Corrected, two passes | Reduction | Suites per ticket before → after |
| --- | --- | --- | --- | --- |
| Normal | 12.0545, 8.6443 | 5.3749, 5.2723 | 48.6% | 1 → 1 |
| Localized | 16.9481, 13.6787 | 8.3952, 7.1604 | 49.2% | 2 → 1 |
| Unrelated | 13.7270, 13.4012 | 7.6783, 7.9919 | 42.2% | 2 → 1 |

The mean three-scenario total fell from 39.227 to 20.937 seconds. The first baseline normal run spent 58 ms per revision query and the second spent 42 ms. Corrected normal runs averaged about 32 ms each. The following order-balanced comparison uses the same commands and fixtures.

| Scenario | Baseline seconds | Corrected seconds | Reduction |
| --- | --- | --- | --- |
| Normal | 7.2355, 6.7889 | 5.8235, 5.7303 | 17.6% |
| Localized | 10.7241, 10.6508 | 8.8705, 8.1705 | 20.3% |
| Unrelated | 10.7278, 10.5076 | 7.2757, 7.5687 | 30.1% |

The mean total fell from **28.317 to 21.720 seconds**. Suite counts were identical to the first comparison. The 40% reduction did not reproduce. Two samples per scenario in each comparison are too few to estimate a stable speedup.

## Cost and investigation

| Mean per run, order-balanced passes, before → after | Normal | Localized | Unrelated |
| --- | --- | --- | --- |
| Process launches | 179 → 128 | 287 → 191 | 287 → 191 |
| Repeated Git arguments in the same directory | 126 → 74 | 222 → 129 | 221 → 128 |
| Fixture setup before first ref update, seconds | 0.414 → 0.411 | 0.425 → 0.423 | 0.386 → 0.379 |
| Process setup seconds | 0.606 → 0.468 | 0.886 → 0.631 | 0.870 → 0.580 |
| Archive creation and extraction seconds | 0.046 → 0.047 | 0.086 → 0.048 | 0.094 → 0.041 |
| Archive stage seconds | 0.189 → 0.206 | 0.356 → 0.214 | 0.384 → 0.189 |
| Verification review seconds | 0.333 → 0.199 | 0.521 → 0.403 | 0.568 → 0.394 |
| Checkpoint writes | 50 → 50 | 72 → 70 | 72 → 70 |
| Checkpoint write seconds | 0.076 → 0.073 | 0.106 → 0.111 | 0.109 → 0.103 |
| Simulated model seconds | 0.056 → 0.056 | 0.084 → 0.078 | 0.078 → 0.077 |

Git processes dominate these short probes. In localized rework, revision queries fell from 89 to 55 (2.872 to 1.990 seconds) and diffs from 64 to 27 (2.239 to 1.005 seconds). Status calls increased from 29 to 49 (1.112 to 2.025 seconds) as a fresh snapshot replaced separate branch and revision checks. Some repeated calls must follow mutations. Skipping an early probe saved only about 0.14 seconds in the localized archive stage. No run used a named retry. Both versions issued one simulated tracker transition, 8 simulated fetches and 4 model calls on normal tickets, or one transition, 11 fetches and 6 model calls with rework.

## Slow integration tests

| Workflow test | Baseline seconds | Corrected seconds |
| --- | --- | --- |
| Rework and reverification | 12.918, 13.144 | 7.412, 8.237 |
| Failure and resume | 10.931, 11.536 | 6.235, 7.392 |
| Manual merge | 9.476, 10.437 | 6.252, 6.222 |
| UI Only | 9.359, 8.618 | 5.023, 5.580 |

The test profiler times each test including setup and cleanup, excluding class seed creation. Both copies use the same seed optimization and independent writable repositories. Rework and resume repeat checkout and checkpoint validation. These separate timings also reflect host speed variation. They are wall times, with no real service waits.

## Gate audit and limitations

On a normal ticket, the wrapper checks the exact approval and assigned worktree, records the reviewed implementation and commits it. The verification worker reads the full range while the host runs any applicable focused diagnostics. The host joins them before recording findings. After a successful sealed review the host checks commits and changelog, runs the full configured archive and attaches its evidence to the acceptance mapping. The scan and delivery review follow. Publication requires fresh local evidence and a separate publication scan.

A finding stops the run before the full archive. Approved rework preserves the previous commit and reviews the correction, then verifies the updated range. Before publication, resume can reuse matching diagnostic, review and archive checkpoints. An archive-only input change preserves the review. A changed review invalidates the final archive. A failed scan can reuse both stages.

The configured archive runs `python -B -m unittest discover -s workflow -p test_run.py` from the plugin and includes project, roster and nested launcher coverage. Hosted **Crewtool tests** checks out the PR head on Ubuntu with Python 3.13 and adds explicit stage and root launcher discovery. The event title binds PR number, base and head. The wrapper checks the latest workflow path, event, revision, success, required job identity and rollup URL. Missing, ambiguous, pending, stale or failed hosted evidence cannot confirm completion. Closure requires a confirmed manual merge with matching parents and target ancestry.

The one-suite count is for `python -B probe.py` and excludes focused diagnostics and hosted execution. Retain both archive and hosted gates for AC1 through AC5 because environment, archive construction and coverage differ. Actual hosted duration, model latency and end-to-end savings remain unmeasured. Corrected-head archive, stage, launcher, redacted scan and hosted results belong to the wrapper.
