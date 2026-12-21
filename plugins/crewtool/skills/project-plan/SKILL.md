---
name: project-plan
description: Prepare a Crewtool plan for an explicitly named Linear ticket in an enabled checkout.
---

Find crewtool.py two directories above this SKILL.md in the installed Crewtool plugin. Use the absolute script path and the target checkout root.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow /project-plan KEY

Report the resulting brief and exact version or the saved checkpoint and blocker. Wait for the human's exact version and tier decision. Expand KEY only from the user's request. Never enable a checkout on the user's behalf through this skill, edit files directly, approve, or publish from this planning entry.
