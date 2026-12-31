---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Use the installed launcher two directories above this skill directory. Specify the absolute launcher path and enabled target checkout. Enrollment is a separate operator action.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use `workflow status KEY` for read-only inspection. Resume the saved checkpoint in the worktree assigned by the runner. Keep a separate worktree for each implementation and preserve existing edits. See [implementation worktrees](../../workflow/usage.md#implementation-worktrees) for independent fixes.

Obtain human approval of the exact brief version. Use `workflow approve KEY FULL_VERSION TIER` with the explicitly selected eligible tier. On revision, omit the tier only when the wrapper offers the recorded eligible selection. Obtain a new tier decision for changed permissions, risk or scope outside that selection. Preserve separate authorization requirements. Append `--rework` for an approved revision requiring changes to an unpublished implementation.

Leave implementation, verification and publication to the wrapper. Monitor background commands, collect the exit result and check status after exit or loss of ownership. Report the head, stage, new evidence and recovery action. Classify ambiguous failures before rework. For a new blocker give sanitized evidence, safe independent work and the recommended correction. Retry only the named stage after correcting the cause. For an unchanged blocker use the saved action. Resume interrupted corrections. At the configured one-attempt limit, revise with the finding and obtain approval of the new exact version.

Report failed and unexecuted checks accurately. See [verification](../../workflow/verification.md) for suite requirements and revision-bound delivery gates and [human controls](../../workflow/usage.md#human-controls) for approval recovery.

Use `workflow routing-check` to verify a configured model route when diagnosing a model blocker. Follow the stage recovery in `workflow status KEY` and the [routing reference](../../workflow/model-routing.md).

After a GitHub merge notification for a configured ticket, run `workflow reconcile-merge KEY` through the enrolled launcher. Report the resulting checkpoint, merge SHA, blocker and any deferred dependents. See [reconciling a merge](../../workflow/usage.md#reconciling-a-merge).

When a configured ticket is already complete externally and a confirmed history rewrite blocks resume, consult [rewritten merge recovery](../../workflow/usage.md#rewritten-merge-recovery). Use the explicit recovery command only for the requested ticket and a PR whose GitHub timeline documents the rewrite. Report the original PR merge, the verified replacement head and the confirmed target merge separately.
