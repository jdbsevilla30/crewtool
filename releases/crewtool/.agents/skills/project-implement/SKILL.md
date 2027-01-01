---
name: project-implement
description: Resume an approved ticket through the native published launcher.
---

From the published launcher checkout, run `python -B workflow/run.py status KEY` to inspect the checkpoint. Reuse matching saved approval with `python -B workflow/run.py resume KEY`.

Use the [operator interaction contract](../../../skills/interaction.md) for unresolved material decisions. For a pending review, show the exact brief and version with eligible tiers. Recommend a valid tier first with a short reason. The human's explicit selection of an eligible tier for that exact displayed brief authorizes this entrypoint to record the decision through the existing runner, including a selection handed off from `project-plan`. A recommendation, highlight, stale reply or ambiguous answer does not authorize it.

Obtain human approval of the exact brief version. Reuse the selected tier within its documented boundaries when the wrapper offers the recorded tier for a revised brief. The revised version still needs fresh approval. Use the human's explicit tier selection on initial approval or when the saved tier changes or becomes ineligible. Follow the wrapper's named retries. Report a new blocker's cause, safe work, recommended correction and exact recovery command. Refer to the saved action for an unchanged blocker.

Use the named ticket and checkpoint for handoffs. Report the phase, next action and new evidence. Consult the relevant [operator controls](../../../workflow/usage.md) for authorized rework, retained tiers or historical attestation.
