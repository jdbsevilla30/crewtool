---
name: project-plan
description: Prepare a Crewtool plan for an explicitly named Linear ticket in an enabled checkout.
---

Use the installed launcher two directories above this skill directory. Specify the absolute launcher path and enabled target checkout. Enrollment is a separate operator action.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow /project-plan KEY

Plan only tickets named by the user. The authenticated Linear connector can check access, status and relations without Git. Keep these observations separate from workflow evidence. Planning and `workflow preflight KEY` require the pinned launcher and published target. For missing enrollment show `info` and `enable --profile`. For a missing ready status, suggest adding an unstarted Linear status or selecting one through `linearStates`. See [human controls](../../workflow/usage.md#human-controls) for batches, merge modes and revisions.

Present each new brief with its exact version and tier recommendation. For repeats, report the saved checkpoint. For blockers, report the classification, evidence, safe independent work and recovery action. Continue other ready tickets. Leave exact-version approval and tier selection to the human through `project-implement`. Never enable, edit, approve or publish from planning.

Use the [operator interaction contract](../interaction.md). Resolve facts first and clarify only material planning gaps, batching independent questions. Show the exact brief and full version with eligible tiers. Recommend a valid tier first with a short reason. Guarded is the only eligible tier for configured projects.

Present one decision for each exact review. If the human asks a question, preserve the pending decision. Before waiting on an answer that affects active work, use `workflow pause KEY` and confirm the hold in status. Use the implementation entry for approval and start. A spending limit calls for a stop or an explicit budget decision. Keep the existing review and tier. See [execution controls](../../workflow/usage.md#execution-controls).
