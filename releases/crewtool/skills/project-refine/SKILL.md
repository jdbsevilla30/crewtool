---
name: project-refine
description: Refine a tracker ticket before planning. Separates requirements, scope, acceptance criteria and dependencies, and confirms each criterion can be verified with this project's checks. Read-only.
---

# Refine a ticket

Use the [operator interaction contract](../interaction.md) to clarify only material unresolved inputs and batch independent questions. A tier recommendation is not approval.

Ask for the Linear ID if missing. The active client's authenticated Linear connector can read the ticket and its relations without Git. Separate requirements and dependencies from those inputs. If checkout access is missing, flag repository evidence, tier and planning readiness as unverified.

Use `crewtool.py` two directories above this skill in the installed plugin. Resolve the target checkout and confirm its enrollment and profile with `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" info` before source review, check mapping or recovery checkpoint access.

This skill reads tracker and checkout data. Keep recovery checkpoints private. Do not edit code, change the ticket, change its status or request approval.

1. Read the named ticket, applicable rules and any saved refinement checkpoint. Use the ticket's citations to locate relevant files, symbols and direct dependencies. Follow relations and discussion that affect scope or readiness. Open the matching [verification reference](../../workflow/verification.md) section when mapping checks. Expand for gaps or wider impact.
2. Identify requirements, scope in and out, acceptance criteria, genuine blockers and related context. Cite missing, contradictory or untestable requirements. Check whether prerequisites have merged.
3. Propose acceptance IDs and map each to an eligible check, environment, prerequisites and expected observable output. Flag unsupported checks, unavailable environments and human-only observations without an approved evidence method.
4. Recommend an eligible tier and report readiness for `project-plan`, including the gaps and suggested ticket edits. The human decides whether to update the ticket.

With the enabled checkout, read `refine KEY` through the launcher when resuming in any client. If blocked, complete available read-only checks and record the classification, sanitized cause, safe work, recommendation and exact recovery action with `refine KEY --checkpoint FILE`. Use the saved action for unchanged blockers and update the checkpoint when evidence changes or the blocker resolves. See the [checkpoint format](../../workflow/usage.md#connector-recovery).
