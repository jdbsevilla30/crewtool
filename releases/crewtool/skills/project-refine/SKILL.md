---
name: project-refine
description: Refine a tracker ticket before planning. Separates requirements, scope, acceptance criteria and dependencies, and confirms each criterion can be verified with this project's checks. Read-only.
---

# Refine a ticket

Ask for the Linear ID if missing. Read the named ticket and relevant relations through the authenticated Linear connector. Keep refinement read-only. Do not edit code or other project files, change the ticket or request approval.

Use the [operator interaction contract](../interaction.md) to clarify only material unresolved inputs and batch independent questions. A tier recommendation is not approval.

Before source review, check mapping or checkpoint access, confirm the target and profile with `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" info`. The launcher is two directories above this skill directory. Without enrollment, flag repository evidence, tier and readiness as unverified.

1. Read the target rules, cited specifications, tests and CI. Follow relevant symbols and dependencies. Read any saved refinement checkpoint and the matching profile in the [verification reference](../../workflow/verification.md).
2. Separate requirements, scope in and out, blocking prerequisites and related context. Check prerequisite merges. Cite missing, conflicting or untestable requirements.
3. Propose acceptance IDs and map each to an eligible check, environment, prerequisites and expected observation. Flag unavailable checks or services and human observations without an approved evidence method.
4. Recommend an eligible tier and report readiness for `project-plan`, gaps and suggested ticket edits. The human decides whether to update the ticket.

Keep recovery checkpoints private. With the enabled checkout, read `refine KEY` through the launcher when resuming in any client. If blocked, complete available read-only checks and record the classification, sanitized cause, safe work, recommendation and exact recovery action with `refine KEY --checkpoint FILE`. Use the saved action for unchanged blockers and update the checkpoint when evidence changes or the blocker resolves. See the [checkpoint format](../../workflow/usage.md#connector-recovery).
