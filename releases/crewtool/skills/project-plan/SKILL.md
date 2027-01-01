---
name: project-plan
description: Prepare a Crewtool plan for an explicitly named Linear ticket in an enabled checkout.
---

Use `crewtool.py` two directories above this skill in the installed plugin.

An authenticated Linear connector can check ticket access, status and declared relations without Git. Keep those observations separate from workflow evidence. Planning, preflight and checkpoint recovery require the enabled target checkout and its pinned launcher. Planning and preflight also need the published target.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow /project-plan KEY

To diagnose setup for a named ticket, use `workflow preflight KEY` with the same launcher and checkout. If the ready status is missing, prompt the operator to add an unstarted workflow status in Linear or select an existing one through the configured profile's `linearStates` setting. If enrollment is missing, explain that it is a local opt-in for the target checkout and show the launcher’s `info` and `enable --profile` commands.

Use the ticket IDs the user named. Report the brief and exact version or saved checkpoint for each. Use the implementation entry for the exact-version approval. Reuse an existing tier selection within its documented boundaries. For a blocked ticket, report the classification, safe independent work, recommended correction and exact recovery action. Continue other ready tickets and refer to the saved checkpoint for an unchanged blocker or pending review. See [operator controls](../../workflow/usage.md#human-controls) for batch planning, merge modes and revisions. Checkout enrollment is a separate operator command.

Use the wrapper output for the named ticket. Present a new brief once per material review and use the saved version and checkpoint on follow-ups. Open a linked reference when its controls apply.

Present one decision for each exact review. If the human asks a question, preserve the pending decision. Before waiting on an answer that affects active work, use `workflow pause KEY` and confirm the hold in status. Use the implementation entry for approval and start. A spending limit calls for a stop or an explicit budget decision. Keep the existing review and tier. See [execution controls](../../workflow/usage.md#execution-controls).
