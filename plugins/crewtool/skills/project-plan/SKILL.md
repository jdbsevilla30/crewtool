---
name: project-plan
description: Prepare a Crewtool plan for an explicitly named Linear ticket in an enabled checkout.
---

Find crewtool.py two directories above this SKILL.md in the installed Crewtool plugin. Use the absolute script path and the target checkout root.

An authenticated Linear connector can check ticket access, status and declared relations without Git. Keep those observations separate from workflow evidence. Planning, preflight and checkpoint recovery require the enabled target checkout and its pinned launcher. Planning and preflight also need the published target.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow /project-plan KEY

Use the [operator interaction contract](../interaction.md). Resolve available facts first and clarify only material planning gaps, batching independent questions. Present the exact resulting brief and full version with eligible tiers; recommend the first eligible tier with a short reason (Guarded is the only eligible tier for configured projects). The human's explicit selection of an eligible tier for that exact displayed brief authorizes project-implement to record the decision through the existing runner. A recommendation, highlight, stale reply or ambiguous answer does not authorize it. Reuse a matching saved decision; a changed brief requires a fresh decision.

For a configured checkout, use `workflow preflight KEY` to diagnose published configuration or Linear status problems. Report the selected target, test command and required jobs with the plan. The configured profile uses Guarded verification and manual merge.

Report the resulting brief and exact version or the saved checkpoint and blocker. Wait for the human's exact version and tier decision. Expand KEY only from the user's request. Never enable a checkout on the user's behalf through this skill, edit files directly, approve, or publish from this planning entry.

Present one decision for each exact review. If the human asks a question, preserve the pending decision. Before waiting on an answer that affects active work, use `workflow pause KEY` and confirm the hold in status. Use the implementation entry for approval and start. A spending limit calls for a stop or an explicit budget decision. Keep the existing review and tier. See [execution controls](../../workflow/usage.md#execution-controls).
