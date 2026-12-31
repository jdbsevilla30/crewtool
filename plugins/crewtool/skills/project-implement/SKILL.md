---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Use the installed launcher two directories above this skill directory. Specify the absolute launcher path and enabled target checkout. Enrollment is a separate operator action.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use `workflow status KEY` for read-only inspection. Resume the saved checkpoint in the worktree assigned by the runner. Keep a separate worktree for each implementation and preserve existing edits. See [implementation worktrees](../../workflow/usage.md#implementation-worktrees) for independent fixes.

Obtain human approval of the exact brief version. Use `workflow approve KEY FULL_VERSION TIER` with the explicitly selected eligible tier. On revision, omit the tier only when the wrapper offers the recorded eligible selection. Obtain a new tier decision for changed permissions, risk or scope outside that selection. Preserve separate authorization requirements. Append `--rework` for an approved revision requiring changes to an unpublished implementation.

Leave implementation, verification and publication to the wrapper. Monitor background commands, collect the exit result and check status after exit or loss of ownership. Report the head, stage, new evidence and recovery action. Classify ambiguous failures before rework. For a new blocker give sanitized evidence, safe independent work and the recommended correction. Retry only the named stage after correcting the cause. For an unchanged blocker use the saved action. Resume interrupted corrections. At the configured one-attempt limit, revise with the finding and obtain approval of the new exact version.

Configured projects require Guarded verification and manual merge. Report [final archive evidence](../../workflow/usage.md#configured-guarded-verification) and each required hosted job for the reviewed revision. Distinguish reused diagnostics by source revision. Confirm the merge before reporting completion.

Follow the applicable replan guide when a [missing prerequisite lands before edits](../../workflow/usage.md#replanning-after-a-prerequisite-merge) or [new archive checks are published](../../workflow/usage.md#replanning-after-archive-checks-are-published). Present the revised review for exact-version approval.
