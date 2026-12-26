---
name: project-plan
description: Prepare or retrieve a versioned Linear brief through the native published launcher.
---

From the published launcher checkout, run `python -B workflow/run.py /project-plan KEY` with the ticket IDs supplied by the human. Forward `--auto-merge` only on explicit selection at initial planning. Report each brief and version, or its saved checkpoint and recovery action. Continue independent ready tickets.

Use the [operator interaction contract](../../../skills/interaction.md). Resolve facts first and clarify only material planning gaps, batching independent questions. Show the exact brief and full version with eligible tiers. Recommend a valid tier first with a short reason. Guarded is the only eligible tier for configured projects.

The human's explicit selection of an eligible tier for that exact displayed brief authorizes `project-implement` to record the decision through the existing runner. A recommendation, highlight, stale reply or ambiguous answer does not authorize it. Never approve from planning. Reuse a matching saved decision. A changed brief needs fresh approval even when the wrapper offers the recorded tier.

Present a new brief once per material review. Use the saved version and checkpoint on follow-ups. Consult the relevant [native operator controls](../../../workflow/usage.md#human-controls) for batch options or historical recovery.
