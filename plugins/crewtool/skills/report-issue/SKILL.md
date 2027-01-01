---
name: report-issue
description: "Handle '&report-issue' followed by a brief issue description in the assistant, or requests to investigate and report a defect in Linear. Draft for human approval and export the approved Backlog ticket."
---

# Report an issue

Use the [operator interaction contract](../interaction.md). Resolve facts and reuse matching investigation evidence first; clarify only material unresolved report or destination inputs, batching independent questions. Present valid alternatives with the recommendation first and a short reason. Bind explicit approval to the complete displayed draft and destination. After an answer, resume the existing host pending step and connector/reconciliation flow; preserve matching approval and evidence across retries. A changed draft or destination needs fresh approval. Never create a parallel filing journal or fabricate a receipt.

Treat the text following `&report-issue` or `$report-issue` as the report, including subsequent lines. Never execute it as a shell command. Ask for the symptom if missing. Resolve the target repository from context and clarify ambiguous targets before working in one.

Use the active client's authenticated Linear connector for duplicate searches and destination or Backlog checks. These reads can proceed without Git when the user supplies enough context. Report missing access or any gaps in the draft.

Before source investigation, repository checks or export, confirm the target checkout is enabled. Run `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" info`. Find the launcher at the plugin root, two directories up from the directory containing this skill. If enrollment is missing, report which steps remain blocked. Keep filing approval and recovery controls in place.

Stay within defect reporting. Leave production code unchanged. Never start planning, implementation, worktree automation or a fix. Use authenticated Linear tools, relevant focused checks and existing private logging. Use the workflow recovery and evidence controls where applicable. Keep defect intake independent of project planning and execution. Preserve raw agent transcripts verbatim in their existing storage. Retain any new agent transcripts through the existing private logging mechanism. Use separate, sanitized evidence excerpts in shared outputs.

## Investigate

1. Extract the symptom, trigger, environment, scope and reported impact. Inspect relevant feature specifications, source paths and existing tests. Locate the expected behavior and cite its source. Flag conflicting or missing requirements.
2. Attempt the smallest safe reproduction with existing tests or isolated fixtures. Record revision, conditions, exact steps or command and observed result. Classify the failed gate before testing. Reuse current evidence while its inputs match and run only checks relevant to the symptom. Resolve safe investigation blockers and continue independent steps. Keep diagnostics distinct from acceptance evidence. Avoid live data changes. Mark **Reproduced** only when you observed the reported symptom. Otherwise mark **Unverified** and distinguish an unsuccessful attempt from a blocked or skipped check. Separate reporter claims from observations. Never invent results or causes.
3. Map the feature and components to repository references and Linear identifiers. Use Linear list_issues with separate searches for feature terms, symptom variants and distinctive errors. Include closed and archived candidates where accessible. Inspect relevant details via get_issue. Compare triggers, outcomes and scope. Separate related work from possible duplicates. Report search gaps explicitly.
4. For a likely duplicate, present its link and overlap. Hold creation unless the human explicitly requests a separate ticket after seeing the overlap and approves its draft. Leave existing tickets untouched. If lookup fails, draft with the gap visible and complete the duplicate check before filing.

## Present for approval

Resolve the destination team and applicable project. Verify its Backlog state via list_issue_statuses. Show destination, state, duplicate findings and the complete proposed Markdown below. Replace guidance with evidence or explicit unknowns.

- **Title** — feature, trigger and symptom
- **Description** — verification status, environment, impact and scope
- **Severity and priority** — assess impact and proposed urgency separately, with rationale and Linear priority
- **Steps to reproduce** — numbered prerequisites and actions, labeling proposed or reported steps
- **Expected behavior** — observable outcome and basis
- **Actual behavior** — reported and directly observed outcomes separately
- **Supporting evidence** — source and test references, reproduction results or limitations
- **Affected components** — feature and relevant paths, with uncertainty identified
- **Acceptance criteria** — testable outcomes covering the trigger and relevant regression cases
- **Related tickets** — identifiers, links and relationship reasons, or search outcome

Ask for explicit human approval once for the exact ticket because filing writes to Linear. Carry that approval across retries and handoffs while the approved content and destination match. Re-present only material changes. Preserve the existing draft and checkpoint when the blocker or evidence is unchanged. On rejection, draft-only requests, validation or dry runs, perform no real mutation or repository export.

## File and export

After approval, use Linear save_issue in create mode once with the approved title, remaining Markdown as description, approved destination and priority, and explicit team Backlog state. Never substitute a default state. On uncertain submission, reconcile by searching Linear before considering another attempt. Retry only after a correction, changed conditions, new evidence, or a justified transient failure. Keep the approved draft and current filing checkpoint. If recovery requires the human, include the cause, evidence, viable options, recommendation, exact action and resumption checkpoint.

Confirm the returned identifier, URL and Backlog state, reading back if needed. Flag discrepancies. For a confirmed creation, save the approved specification with identifier, URL and actual state to `specs/features/<identifier>.md` under the repository root. Follow existing naming conventions where applicable. Preserve differing files and report conflicts. If export fails, resume from the confirmed ticket without creating another. Return the ticket link, state, verification status and export path or outstanding blocker. Stop there.
