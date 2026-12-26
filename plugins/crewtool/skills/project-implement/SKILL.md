---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Find crewtool.py two directories above this SKILL.md in the installed Crewtool plugin. Use the absolute script path and the target checkout root.

Use the [operator interaction contract](../interaction.md) for unresolved material decisions. For a pending review, present the exact brief and version and eligible tiers; recommend a valid tier first with a short reason. The human's explicit selection of an eligible tier for that exact displayed brief authorizes this entrypoint to record the decision through the existing runner, including a selection handed off from project-plan. A recommendation, highlight, stale reply or ambiguous answer does not authorize it. Reuse a matching saved decision on resume.

Before starting or resuming implementation, verify that the target checkout resolves explicit Git `user.name` and `user.email` settings. If either is missing, configure the user's intended commit identity for that checkout before invoking the implementation workflow. Follow the [Git identity setup guide](../../workflow/usage.md#ticket-workflow).

Use a separate worktree for each implementation. For a Crewtool ticket, make edits in the worktree assigned by the runner and reuse it when resuming. For an authorized fix based on a report without a ticket, create a dedicated worktree before editing. Follow the [implementation worktree guide](../../workflow/usage.md#implementation-worktrees).

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

For configured projects, require Guarded verification and manual merge. Report the archive result and each required hosted job for the reviewed revision. Follow the [configured project guide](../../workflow/usage.md#configured-projects) when the target or its verification contract changes.

When a configured review supplies `pendingArchive`, map each covered criterion to its command with an empty result. The host joins isolated diagnostics before recording findings and runs the full suite after review passes. Keep the source revision of reused diagnostics separate from final evidence. Require the final archive and hosted checks on the reviewed revision and a confirmed manual merge before reporting completion. See [configured verification](../../workflow/usage.md#configured-guarded-verification).

Use the [replanning guide](../../workflow/usage.md#replanning-after-a-prerequisite-merge) when a configured ticket stops before any implementation edits and the missing prerequisite lands on the published target. Present the new exact review before seeking approval.

When a published contract adds archive checks for an unpublished ticket in verification, follow the [archive check replan](../../workflow/usage.md#replanning-after-archive-checks-are-published). Present the new review for exact-version approval before verification.

Use workflow status KEY for a read-only checkpoint report. For a pending review, use workflow approve KEY FULL_VERSION TIER only with the user's explicit approval of that exact version and eligible tier. For a revised brief that requires changes to an unpublished implementation, append `--rework` to the exact-version approval to start the correction before verification. Resume across conversations with the saved decision and preserve the wrapper's gates. Use the reported recovery action and retry only the named stage after correcting its cause. Escalate an exhausted checkpoint with its observed failure and next action. Obtain explicit tier approval and use the wrapper for ticket implementation and publication. Checkout enrollment is a separate operator command. Report the observed state, verification and PR evidence the wrapper returned.

Keep ownership of background workflow commands where the client can monitor them. Collect the exit result and run `workflow status KEY` to report the current head, stage, and recovery action. Configured corrections use one attempt per exact approved brief. Resume interrupted corrections from their checkpoint. At the limit, revise the brief with the latest finding and obtain exact-version approval.
