---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Use `crewtool.py` two directories above this skill in the installed plugin.

Use the [operator interaction contract](../interaction.md) for unresolved material decisions. For a pending review, show the exact brief and version with eligible tiers. Recommend a valid tier first with a short reason. The human's explicit selection of an eligible tier for that exact displayed brief authorizes this entrypoint to record the decision through the existing runner, including a selection handed off from `project-plan`. A recommendation, highlight, stale reply or ambiguous answer does not authorize it.

Use a separate worktree for each implementation. For a Crewtool ticket, make edits in the worktree assigned by the runner and reuse it when resuming. For an authorized fix based on a report without a ticket, create a dedicated worktree before editing. Follow the [implementation worktree guide](../../workflow/usage.md#implementation-worktrees).

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use `workflow status KEY` to inspect a checkpoint. Reuse matching saved approval on resume. For an unapproved review, obtain human approval of the exact brief version. A tier the human already selected covers the checks and actions within its documented boundaries. Pass the human's explicit tier selection on initial approval or when the saved tier changes or becomes ineligible. Omit the tier argument when the wrapper offers a recorded eligible tier for a revised brief. The revised version still needs fresh approval. Retain any separately required authorization.

For a revised brief that requires changes to an unpublished implementation, append `--rework` to the exact-version approval to start the correction before verification. Resume with the saved approval after a session or provider switch. Let the wrapper handle implementation, verification and publication in the assigned worktree. For a new blocker, report its classification, evidence, work that can proceed independently, recommended correction and exact recovery command. Apply authorized corrections and use the named retry. For an unchanged blocker, refer to the saved recovery action and wait for the required change. See [operator and recovery controls](../../workflow/usage.md) for rework, historical approvals and delivery. Checkout enrollment is a separate operator command.

Use the wrapper's selected checks and matching evidence when resuming. Classify any ambiguous failure before starting rework. Use a focused retry after correcting its cause and report the observed status of checks that failed or never ran. Follow the [verification reference](../../workflow/verification.md) for full-suite requirements.

Use `workflow routing-check` to verify a configured model route when diagnosing a model blocker. Follow the stage recovery in `workflow status KEY` and the [routing reference](../../workflow/model-routing.md).

After a GitHub merge notification for a configured ticket, run `workflow reconcile-merge KEY` through the enrolled launcher. Report the resulting checkpoint, merge SHA, blocker and any deferred dependents. See [reconciling a merge](../../workflow/usage.md#reconciling-a-merge).

When a configured ticket is already complete externally and a confirmed history rewrite blocks resume, consult [rewritten merge recovery](../../workflow/usage.md#rewritten-merge-recovery). Use the explicit recovery command only for the requested ticket and a PR whose GitHub timeline documents the rewrite. Report the original PR merge, the verified replacement head and the confirmed target merge separately.

Keep ownership of background workflow commands where the client can monitor them. Collect the process exit result and run `workflow status KEY` after exit or loss of ownership. Report the current head, stage, and the single recovery action shown by status.

Use the named ticket and saved checkpoint for handoffs. Return its phase, next action and new evidence. Load the relevant reference section for the current blocker or authorization.

Use `workflow approve-only KEY FULL_VERSION TIER` when the human approves the plan alone. Wait for explicit start authorization and use `workflow implement KEY FULL_VERSION` for that saved decision. Use `workflow approve KEY FULL_VERSION TIER` when the human explicitly authorizes approval and execution together. Carry forward an eligible tier when offered. A question, a new conversation or a provider change grants no additional authority.

Before waiting for an answer that affects active work, issue `workflow pause KEY` and verify the stop with status. Keep the hold across sessions. Release only on explicit instruction with `workflow unpause KEY GENERATION` from status. Reconcile any in-flight effects before resuming. Use `workflow cancel KEY` for a permanent stop. See [execution controls](../../workflow/usage.md#execution-controls).

Group confirmed in-scope defects into a single correction under the saved approval. Keep mandatory checks in force. Offer unrelated follow-up work once after safe delivery and wait for authorization before filing. Request a new scope decision for changes to requirements, risk or permissions. Preserve the work on a safety hold. Resume interrupted corrections from their checkpoint. At a budget limit, report spend and stop. Only an explicitly approved new total permits `workflow extend-budget KEY DIMENSION=TOTAL`. Revisions never replenish an allowance.
