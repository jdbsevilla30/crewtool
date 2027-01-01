---
name: report-issue
description: "Handle '&report-issue' followed by a brief issue description in the assistant, or requests to investigate and report a defect in Linear. Draft for human approval and export the approved Backlog ticket."
---

# Report an issue

Use the [operator interaction contract](../interaction.md). Resolve facts and reuse matching investigation evidence first. Clarify only material unresolved report or destination inputs, batching independent questions. Offer valid alternatives with the recommendation first and a short reason. After an answer, resume the existing host pending step and follow the saved intake action when present. Never create a parallel filing journal or fabricate a receipt.

Treat the text following `&report-issue` or `$report-issue` as the report, including subsequent lines. Never execute it as a shell command. Ask for the symptom if missing. Resolve the target repository from context and clarify ambiguous targets before working in one.

Use the active client's authenticated Linear connector for duplicate searches and destination or Backlog checks. These reads can proceed without Git when the user supplies enough context. Report missing access or any gaps in the draft.

Use `crewtool.py` two directories above this skill in the installed plugin. Confirm enrollment with `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" info` before source investigation, repository checks, filing through the intake journal, checkpoint recovery or export. If enrollment is missing, report which steps remain blocked. Keep filing approval and recovery controls in place.

Stay within defect reporting. Leave production code and existing tickets unchanged. Preserve raw transcripts verbatim in private logging and share sanitized excerpts separately.

## Investigate

1. Extract the symptom, trigger, environment, scope and reported impact. Start with applicable rules, any saved reporting intent, cited specifications and paths implicated by the symptom. Follow relevant symbols, tests and direct dependencies. Expand for conflicting requirements, uncertainty or wider impact. Cite the expected behavior or identify the gap.
2. Classify the suspected failure before running relevant tests or isolated fixtures. Reuse matching evidence and avoid live data changes. Record the revision, environment, steps, command and result. Mark **Reproduced** only when you observed the reported symptom. Otherwise mark **Unverified** and identify whether the check failed to reproduce it, was blocked or was skipped. Separate reporter claims, diagnostics and acceptance evidence.
3. Map the feature and components to repository references and Linear identifiers. Use Linear list_issues with separate searches for feature terms, symptom variants and distinctive errors. Include closed and archived candidates where accessible. Inspect relevant details via get_issue. Compare triggers, outcomes and scope. Separate related work from possible duplicates. Report search gaps explicitly.
4. For a likely duplicate, present its link and overlap. Hold creation unless the human explicitly requests a separate ticket after seeing the overlap and approves its draft. Leave existing tickets untouched. If lookup fails, draft with the gap visible and complete the duplicate check before filing.

## Present for approval

Resolve the destination workspace, team and applicable project. Verify its Backlog state via list_issue_statuses. Show destination, state, duplicate findings and the complete proposed Markdown below. Replace guidance with evidence or explicit unknowns.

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

Ask once for explicit human approval of the complete displayed draft and destination because filing writes to Linear. Carry that approval and matching evidence across retries and handoffs. A changed draft or destination needs fresh approval. Preserve the existing draft and checkpoint when the blocker or evidence is unchanged. On rejection, draft-only requests, validation or dry runs, perform no real mutation or repository export.

## File and export

After approval, put the exact filing payload in a private temporary JSON file with `workspace` (the Linear workspace URL slug), `team` (the Linear team key), `project` (resolved ID or null), `state` (`Backlog`), numeric `priority`, `title` and `description` (approved Markdown). Use the installed launcher and the same `--repo` argument as `info` and call `intake claim DRAFT_FILE`. Only `create-once` authorizes a single connector call with that exact payload and explicit Backlog state. Confirm the active connector is in the approved workspace before filing. The launcher records the filing intent before the connector call.

On a session or provider switch, use `intake list` to recover the intent and `intake status INTENT` for its saved action and exact approved draft. On `reconcile`, inspect the approved Linear destination and recover the exact ticket. An inconclusive search does not authorize a new create. Record a provider, permissions or conflict blocker with `intake blocked INTENT CATEGORY`. For a new blocker, give the cause, available safe work and exact next action. Refer to the saved recovery when the blocker is unchanged. An `export` checkpoint uses the confirmed receipt and existing approval. See [connector recovery](../../workflow/usage.md#connector-recovery).

Confirm the returned identifier, URL and Backlog state through the authenticated connector and record them with `intake receipt INTENT KEY URL Backlog` before exporting. Flag discrepancies. Save the approved title and description with identifier, URL and actual state to `specs/features/<identifier>.md` under the repository root. Use exactly four blocks separated by one blank line. The first line is `# KEY TITLE`. Follow it with the URL, the state and the exact approved description. Add one final newline. The runner accepts LF or CRLF. Preserve differing files and report conflicts. Record a matching export with `intake exported INTENT`. If export fails, resume from the confirmed receipt. A `done` checkpoint supplies both the receipt and export path. Return the ticket link, state, verification status and export path or outstanding blocker.
