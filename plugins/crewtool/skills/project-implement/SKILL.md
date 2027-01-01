---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Use the installed launcher two directories above this skill directory. Specify the absolute launcher path and enabled target checkout. Enrollment is a separate operator action.

Use the [operator interaction contract](../interaction.md) for unresolved material decisions. For a pending review, present the exact brief and version and eligible tiers; recommend a valid tier first with a short reason. The human's explicit selection of an eligible tier for that exact displayed brief authorizes this entrypoint to record the decision through the existing runner, including a selection handed off from project-plan. A recommendation, highlight, stale reply or ambiguous answer does not authorize it. Reuse a matching saved decision on resume.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use `workflow status KEY` for read-only inspection. Resume the saved checkpoint in the worktree assigned by the runner. Keep a separate worktree for each implementation and preserve existing edits. See [implementation worktrees](../../workflow/usage.md#implementation-worktrees) for independent fixes.

Obtain human approval of the exact brief version. Use the explicitly selected eligible tier. On revision, omit the tier only when the wrapper offers the recorded eligible selection. Obtain a new tier decision for changed permissions, risk or scope outside that selection. Preserve separate authorization requirements. Append `--rework` for an approved revision requiring changes to an unpublished implementation.

Leave implementation, verification and publication to the wrapper. Monitor background commands, collect the exit result and run `workflow status KEY` after exit or loss of ownership. Report the head, stage, new evidence and recovery action. Classify ambiguous failures before rework. For a new blocker give sanitized evidence, safe independent work and the recommended correction. Retry only the named stage after correcting the cause. For an unchanged blocker use the saved action.

Configured projects require Guarded verification and manual merge. Report [final archive evidence](../../workflow/usage.md#configured-guarded-verification) and each required hosted job for the reviewed revision. Distinguish reused diagnostics by source revision. Confirm the merge before reporting completion.

Follow the applicable replan guide when a [missing prerequisite lands before edits](../../workflow/usage.md#replanning-after-a-prerequisite-merge) or [new archive checks are published](../../workflow/usage.md#replanning-after-archive-checks-are-published). Present the revised review for exact-version approval.

Use `workflow approve-only KEY FULL_VERSION TIER` when the human approves the plan alone. Wait for explicit start authorization and use `workflow implement KEY FULL_VERSION` for that saved decision. Use `workflow approve KEY FULL_VERSION TIER` when the human explicitly authorizes approval and execution together. Carry forward an eligible tier when offered. A question, a new conversation or a provider change grants no additional authority.

Before waiting for an answer that affects active work, issue `workflow pause KEY` and verify the stop with status. Keep the hold across sessions. Release only on explicit instruction with `workflow unpause KEY GENERATION` from status. Reconcile any in-flight effects before resuming. Use `workflow cancel KEY` for a permanent stop. See [execution controls](../../workflow/usage.md#execution-controls).

Group confirmed in-scope defects into a single correction under the saved approval. Keep mandatory checks in force. Offer unrelated follow-up work once after safe delivery and wait for authorization before filing. Request a new scope decision for changes to requirements, risk or permissions. Preserve the work on a safety hold. Resume interrupted corrections from their checkpoint. At a budget limit, report spend and stop. Only an explicitly approved new total permits `workflow extend-budget KEY DIMENSION=TOTAL`. Revisions never replenish an allowance.
