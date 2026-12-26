---
name: project-refine
description: Refine a tracker ticket before planning. Separates requirements, scope, acceptance criteria and dependencies, and confirms each criterion can be verified with this project's checks. Read-only.
---

# Refine a ticket

Use the [operator interaction contract](../interaction.md) to clarify only material unresolved inputs and batch independent questions. A tier recommendation is not approval.

Ask for the Linear ID if missing. The active client's authenticated Linear connector can read the ticket and its relations without Git. Separate requirements and dependencies from those inputs. If checkout access is missing, flag repository evidence, tier and planning readiness as unverified.

Before source review or mapping checks, resolve the target checkout and confirm enrollment with `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" info`. Find the launcher at the plugin root, two directories up from the directory containing this skill.

This skill is read-only. Do not edit code, change the ticket, change its status or request approval.

1. Read the exact ticket and its relations using Linear. Read the target repository's rules, specifications cited by the ticket, test scripts and CI. Use the profile from `info` to read the Crewtool verification rules. For legacy, read `workflow/usage.md` in the installed plugin. For guarded-npm, read `profiles/guarded-npm/usage.md`.
2. Separate the ticket into requirements, scope (in and out), acceptance criteria and blocking dependencies. Treat links that do not block delivery as related context, not dependencies. Flag conflicting, missing or untestable requirements and cite their source.
3. For each acceptance criterion, name how it will be proven: an available check allowed by the profile whose output will show it, or an observation a human must make. Give the environment, prerequisites and the evidence line expected. Crewtool requires concrete verification evidence for each acceptance ID. If a criterion needs a human observation, flag it as a planning gap until the selected tier permits that observation and the evidence method is defined.
4. Flag what will block planning or verification: criteria no configured check can prove, checks missing from the tier that fits the change, unavailable environments or services, and prerequisite tickets that are not yet merged.
5. Recommend an eligible tier under the active profile. Guarded is the only tier for guarded-npm.

Return a refinement report: proposed criteria with IDs (AC1, AC2, ...), the check or observation for each, dependencies, gaps with suggested ticket edits, and readiness for the Crewtool `project-plan` skill. The human decides whether to update the ticket.
