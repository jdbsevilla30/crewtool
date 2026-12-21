---
name: project-implement
description: Resume or explicitly approve an existing Crewtool ticket checkpoint in an enabled checkout.
---

Find crewtool.py two directories above this SKILL.md in the installed Crewtool plugin. Use the absolute script path and the target checkout root.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow resume KEY

Use workflow status KEY for a read-only checkpoint report. For a pending review, use workflow approve KEY FULL_VERSION TIER only with the user's explicit approval of that exact version and eligible tier. Resume across conversations with the saved decision and preserve the wrapper's gates. Apply wrapper diagnostics and named retries within the authorized scope. Never infer a tier, enable a checkout through this skill, implement directly, or publish outside the wrapper. Report the observed state, verification and PR evidence the wrapper returned.
