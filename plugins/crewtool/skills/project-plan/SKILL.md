---
name: project-plan
description: Prepare a Crewtool plan for an explicitly named Linear ticket in an enabled checkout.
---

Find crewtool.py two directories above this SKILL.md in the installed Crewtool plugin. Use the absolute script path and the target checkout root.

An authenticated Linear connector can check ticket access, status and declared relations without Git. Keep those observations separate from workflow evidence. Planning, preflight and checkpoint recovery require the enabled target checkout and its pinned launcher. Planning and preflight also need the published target.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow /project-plan KEY

For a configured checkout, use `workflow preflight KEY` to diagnose published configuration or Linear status problems. Report the selected target, test command and required jobs with the plan. The configured profile uses Guarded verification and manual merge.

Report the resulting brief and exact version or the saved checkpoint and blocker. Wait for the human's exact version and tier decision. Expand KEY only from the user's request. Never enable a checkout on the user's behalf through this skill, edit files directly, approve, or publish from this planning entry.
