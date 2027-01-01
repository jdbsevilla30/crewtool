---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Use the installed launcher two directories above this skill directory. Specify the absolute launcher path and enabled target checkout. Enrollment is a separate operator action.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use `workflow status KEY` for read-only inspection. Resume the saved checkpoint in the worktree assigned by the runner. Keep a separate worktree for each implementation and preserve existing edits. See [implementation worktrees](../../workflow/usage.md#implementation-worktrees) for independent fixes.

Use the [operator interaction contract](../interaction.md) for unresolved material decisions. For a pending review, show the exact brief and version with eligible tiers. Recommend a valid tier first with a short reason. The human's explicit selection of an eligible tier for that exact displayed brief authorizes this entrypoint to record the decision through the existing runner, including a selection handed off from `project-plan`. A recommendation, highlight, stale reply or ambiguous answer does not authorize it.

Reuse matching saved approval on resume. A revised brief needs fresh approval of its exact version. Pass the human's explicit tier selection on initial approval or when the saved tier changes or becomes ineligible. On revision, omit the tier only when the wrapper offers the recorded eligible selection. Obtain a new tier decision for changed permissions, risk or scope outside that selection. Preserve separate authorization requirements. Append `--rework` for an approved revision requiring changes to an unpublished implementation.

Leave implementation, verification and publication to the wrapper. Monitor background commands, collect the exit result and run `workflow status KEY` after exit or loss of ownership. Report the head, stage, new evidence and recovery action. Classify ambiguous failures before rework. For a new blocker give sanitized evidence, safe independent work and the recommended correction. Retry only the named stage after correcting the cause. For an unchanged blocker use the saved action.

Report failed and unexecuted checks accurately. See [verification](../../workflow/verification.md) for suite requirements and revision-bound delivery gates and [human controls](../../workflow/usage.md#human-controls) for approval recovery.

Use `workflow routing-check` to verify a configured model route when diagnosing a model blocker. Follow the stage recovery in `workflow status KEY` and the [routing reference](../../workflow/model-routing.md).

After a GitHub merge notification for a configured ticket, run `workflow reconcile-merge KEY` through the enrolled launcher. Report the resulting checkpoint, merge SHA, blocker and any deferred dependents. See [reconciling a merge](../../workflow/usage.md#reconciling-a-merge).

When a configured ticket is already complete externally and a confirmed history rewrite blocks resume, consult [rewritten merge recovery](../../workflow/usage.md#rewritten-merge-recovery). Use the explicit recovery command only for the requested ticket and a PR whose GitHub timeline documents the rewrite. Report the original PR merge, the verified replacement head and the confirmed target merge separately.


Use `workflow approve-only KEY FULL_VERSION TIER` when the human approves the plan alone. Wait for explicit start authorization and use `workflow implement KEY FULL_VERSION` for that saved decision. Use `workflow approve KEY FULL_VERSION TIER` when the human explicitly authorizes approval and execution together. Carry forward an eligible tier when offered. A question, a new conversation or a provider change grants no additional authority.

Before waiting for an answer that affects active work, issue `workflow pause KEY` and verify the stop with status. Keep the hold across sessions. Release only on explicit instruction with `workflow unpause KEY GENERATION` from status. Reconcile any in-flight effects before resuming. Use `workflow cancel KEY` for a permanent stop. See [execution controls](../../workflow/usage.md#execution-controls).

Group confirmed in-scope defects into a single correction under the saved approval. Keep mandatory checks in force. Offer unrelated follow-up work once after safe delivery and wait for authorization before filing. Request a new scope decision for changes to requirements, risk or permissions. Preserve the work on a safety hold. Resume interrupted corrections from their checkpoint. At a budget limit, report spend and stop. Only an explicitly approved new total permits `workflow extend-budget KEY DIMENSION=TOTAL`. Revisions never replenish an allowance.
