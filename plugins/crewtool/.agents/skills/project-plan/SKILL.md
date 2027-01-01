---
name: project-plan
description: Prepare and retrieve versioned briefs for assigned Linear tickets through the project wrapper.
---

Use the shared [operator interaction contract](../../../skills/interaction.md). Resolve facts first and clarify only material planning gaps, batching independent questions. Present the exact brief and full version with eligible tiers, recommending the first valid tier with a short reason (Guarded is the only eligible tier for configured projects). The human's explicit selection of an eligible tier for that exact displayed brief authorizes project-implement to record the decision through the existing runner. A recommendation, highlight, stale reply or ambiguous answer does not authorize it. Reuse matching saved decisions; a changed brief needs a fresh decision. Never invoke runner approval from this planning entrypoint.

Use the published wrapper checkout even when the primary checkout is stale. For untiered approvals follow the legacy recovery section in workflow/usage.md. Only an explicit human attestation of prior Guarded approval for the exact version permits attest-guarded. Never infer it from a recommendation or test results. Resume requires fresh Guarded verification.

For native use run `python -B workflow/run.py /project-plan <TICKET> [<TICKET> ...] [--parallel N] [--auto-merge]` from the repository root with the requested identifiers. Submit the batch once. The wrapper schedules two independent tickets by default and queues Linear blockers until their merges are confirmed. Report each ticket's brief, waiting dependencies or failure independently. Use `resume KEY` for interrupted work. Forward --auto-merge only on explicit initial selection. Follow [wrapper controls](../../../workflow/usage.md). The human selects the tier for the exact brief under the wrapper controls.

For new and queued tickets, let the wrapper fetch origin/main, read current Linear dependencies and reconcile externally completed prerequisites on every planning invocation. Repeating the command refreshes queued tickets and preserves their initial merge mode. For existing reviews or approvals, report the saved version, phase and blockers and stop. Never restart planning or implementation for an approved ticket on a planning request. Report failed refreshes or conflicting evidence and never bypass a checkpoint.

Stay in the assigned feature/<ticket-id> worktree throughout the wrapper session. Never switch branches, remove worktrees or touch another checkout. In a wrapper planning session use the fresh Linear snapshot. Stop on missing data, status other than Ready for AI (or recorded In Progress for a pre-edit revision), absent assignee or incomplete required dependencies. Never modify Linear to qualify. Resolve in-scope planning gaps from available evidence. Report only required dependencies with their evidence and resumption checkpoint. A repeated blocker does not require another brief or ticket.

Compare the ticket and discussion with relevant approved specifications and repository files. Cite paths, identify decisions and uncertainties, and map stable acceptance IDs to applicable checks. Revise only for changed requirements, scope, criteria or material evidence. Preserve the prior result verbatim when it still applies.

Use the pinned [wrapper controls](../../../workflow/usage.md) for tiers, evidence and recovery. Return the brief through the wrapper. Its versioned approval command is the human handoff.
