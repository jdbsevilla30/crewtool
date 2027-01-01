# Ticket workflow

Publish the approved workflow and skills on origin/main before use. Sessions read skills from the pinned Git baseline. Start from the repository root, even with unrelated local changes. The runner fetches main, creates a sibling checkout at `<repo>-worktrees/KEY-123` on `feature/KEY-123` and runs every phase there. It never switches the primary checkout or removes a worktree. Existing paths and branches without an owning checkpoint require inspection. Locks cover all worktrees sharing a Git common directory. Separate clones need external coordination.

Install Python 3.10+, Git, Codex CLI with a native executable (set CODEX_BIN if needed), GitHub CLI and Gitleaks with the git subcommand. Authenticate Codex and gh. Use a trusted GitHub origin, standard HTTPS or SSH, and supply LINEAR_API_KEY from a secret manager in the wrapper environment. It needs issue read access and permission to update issue status. The wrapper uses Linear GraphQL directly. Keep credentials out of prompts, files and command arguments.

Set Git `user.name` and `user.email` for commits in the target checkout. Use the noreply address from your own GitHub email settings for privacy. If the commit stops for missing identity, configure Git and follow the saved retry command. The staged files stay in place.

## Skill prerequisites

| Capability | Inputs and boundaries |
| --- | --- |
| `generate-roster --project` | Installed launcher, Python 3.10+ and Linear API access. No Git, enrollment, revision or worker. |
| `report-issue` and `project-refine` | The authenticated client connector can read tickets, relations, duplicates and team statuses without Git. Source investigation, mapping checks to repository evidence, repository export and checkpoint recovery require an enabled checkout. Filing still needs exact draft approval and any required intake journal. |
| `project-plan` | Connector access and status diagnostics can run independently. Workflow preflight and planning require the enabled checkout, pinned launcher and published target. |
| `project-implement` | Status and recovery use the enrolled checkout and saved checkpoint. Implementation requires exact-version and tier approval and the assigned isolated worktree. PR delivery retains revision-bound verification, publication checks and the profile's merge controls. |

## Execution rosters

Run `$generate-roster` from any directory. Supply `LINEAR_API_KEY` in the host environment with read access to the project, team workflow states, issues and dependencies. Sync also needs permission to create and update the roster. The skill invokes the installed launcher directly and starts no ticket workflow, worker or subagent. Any model-facing dispatch uses the existing `gpt-6-luna` low route.

```text
python -B "<installed-plugin>/crewtool.py" generate-roster --project IDENTIFIER --dry-run
python -B "<installed-plugin>/crewtool.py" generate-roster --project IDENTIFIER --ready-state "Todo" --next
python -B "<installed-plugin>/crewtool.py" generate-roster --project IDENTIFIER --diff
python -B "<installed-plugin>/crewtool.py" generate-roster --project IDENTIFIER
```

Use a UUID, slug ID or custom identifier. Use the UUID if ambiguous. Display titles are unsupported. An explicit project bypasses checkout and published configuration even when `--repo` is present. Choose a project with one visible team. The launcher reads that team's workflow states and uses its sole unstarted state. If several exist, pass the exact, case-sensitive name with `--ready-state NAME` on each invocation. If none exists, ask the team to add one. A missing, duplicate or wrong-type mapping stops the command before any write.

For a checkout default, run `python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" generate-roster` with any one preview flag or none. This requires Git, enrollment with the configured profile, a matching package pin and access to the published target and its local objects. Fetch the target if necessary. Publish `linearProject` in `.crewtool/project.json` under separate review. The first `linearStates` entry (default `Ready for AI`) must match one unstarted team state. To choose another state for a single run, pass both `--project` and `--ready-state`.

Choose one read-only preview. `--dry-run` shows the proposed report with a prospective UTC timestamp. `--next` lists only Wave 1 issues in the selected unstarted state. `--diff` lists changes since the last successful sync, treating the first snapshot as new. None advances the comparison baseline.

The roster counts all open project issues as actionable. In-progress counts include started work even when blocked. Blocked counts include later waves and unschedulable work. Wave 1 has no outstanding declared prerequisites. A backlog state still needs workflow preparation. Each wave's Unblocks column lists tickets whose last remaining prerequisite finishes in that wave. Completed prerequisites count as satisfied. Canceled, missing and unfinished external prerequisites hold up dependent work. Only declared blocking relationships affect scheduling. Independent tickets can still conflict during implementation.

With no preview flag, one cycle reads visible issues, computes changes and synchronizes **Execution Roster — [Project Name]**. The command never changes other issues, states or relations. It uses the same project-derived UUID across installations and verifies the tracker project and versioned marker. A title collision requires inspection. Preserve the final code block in the description. It stores the comparison snapshot alongside a bounded change summary. No local cache is needed. An unchanged run prints `Roster is up to date` without writing.

Failed operations have at most two retries. After a failed or uncertain write the command reads the same ID to reconcile the result. A lost response can follow a committed change. The launcher cannot guarantee rollback. If reconciliation fails, stop and verify the issue in Linear. Inspect the canonical issue and run a preview before retrying a failed sync. If the marker is damaged, restore the last verified description. Never create a second tracker to recover. Concurrent creates and lost responses are tested with mocks. Linear's live duplicate response is undocumented. Coordinate concurrent edits because paginated reads and issue updates do not form a transaction. Large projects can reach Linear description limits.

## Implementation worktrees

Give each ticket or independent fix its own worktree. For a Crewtool ticket, invoke the runner from the target checkout and let it create or reopen the assigned ticket worktree. Make implementation edits there and return to it when resuming. If an approved fix comes from a report without a ticket, create a sibling worktree on a dedicated branch from the intended base before editing. Reuse that worktree for the same fix.

Keep the primary checkout available for coordination and preserve any existing edits there. If the intended work already has local edits, inspect and preserve them before starting in the dedicated worktree. Leave other worktrees and their branches in place.

## Configured projects

Installation does not enroll the target checkout. Inspect it first with `python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" info`. An unenrolled checkout reports that it needs personal opt-in. Only run `enable --profile <profile>` after choosing the checkout, profile and target. If the checkout is already enabled, check its profile and target before proceeding.

In Linear, open the ticket team's workflow settings. Choose an existing **unstarted** status or add one in that category. A label named `Todo` or `Ready for AI` cannot satisfy the status check. Use the exact spelling and capitalization of the status as the first `linearStates` entry.

Publish the target's verification contract before enrolling it. A root Python project using `Todo` can use the following `.crewtool/project.json` when its workflow has a job named `Python tests`.

```json
{
  "test": ["python", "-B", "-m", "unittest", "discover", "-s", "tests"],
  "workflow": "checks.yml",
  "jobs": ["Python tests"],
  "linearStates": ["Todo", "In Progress", "Done"]
}
```

Use an existing workflow filename under `.github/workflows/` and distinct displayed job names. Check out the pull request head and name the run `PR <number> at <base>..<head>` with full event SHAs. The runner matches each required check to the latest run for that revision. The manual merge commit must have the reviewed base and head as its ordered parents and reach the selected target.

The three names must each match exactly one team status, in order of type `unstarted`, `started` and `completed`. Omitting `linearStates` uses `["Ready for AI", "In Progress", "Done"]`. Existing projects reuse their published mapping. To switch from `Todo` to `Next`, replace only the first entry, keep the project's started and completed names, and publish the change on the selected target under separate review. A local edit has no effect on intake. There is no need to re-enable the checkout.

The host runs the literal `test` arguments from a clean Git archive. Set `cwd` to a tracked directory for a nested project. A project needing dependencies must include locked setup in its own test entry point. The command must emit evidence and return zero. Optional `changelog` identifies the release notes file. Optional `.crewtool/project.md` supplies project guidance.

Publish an optional `checks` object in the same manifest for independently recorded suites, builds, or benchmark comparisons. Each entry has a unique name and a literal `command` argument array distinct from the other commands and `test`. Optional `cwd` defaults to the archive root.

```json
{
  "checks": {
    "stages": {
      "command": ["python", "-B", "-m", "unittest", "discover", "-s", "workflow", "-p", "test_stages.py"],
      "cwd": "plugins/crewtool"
    },
    "launcher": {
      "command": ["python", "-B", "-m", "unittest", "discover", "-s", "tests"]
    }
  }
}
```

For a comparison, publish a check whose script reads the optional `CREWTOOL_BASELINE` directory and emits the commands, counts, and comparison results that reviewers need. Set its `baseline` to the full commit SHA of a published target ancestor. Crewtool extracts that commit separately, and provides `CREWTOOL_SOURCE_REVISION` and `CREWTOOL_BASELINE_REVISION` so the script can identify both inputs. Each check runs from a fresh archive with a private home and must return zero and emit evidence. Keep acceptance observations in the output, including benchmark targets and any missed thresholds.

Checks are required by default. Set `required` to `false` for a benchmark or other check used only by some tickets. Planning selects the relevant optional checks by name, and the exact approval binds that selection. The approval review displays the required and selected checks. The verification reviewer maps them to acceptance criteria. After sealing the review, the runner records each result independently and validates it at delivery. A matching successful check is reused on resume. After correcting a transient failure, retry the checkpoint with `workflow resume KEY --retry-stage archive-check-NAME`. Changes to the published contract require the project's normal replan and exact-version approval. Publish the contract before starting dependent ticket reviews.

For a new enrollment targeting `trunk`, run the first command once. Omit `--target trunk` to select `main`. Run preflight without a key to see the published ready status. Assign a ticket and move it to that status in Linear, then use its key in place of `EX-1` for ticket preflight.

```text
python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" enable --profile configured --target trunk
python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" workflow preflight
python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" workflow preflight EX-1
```

Ticket preflight checks the same mapping as planning without moving the ticket. If a team status is missing, duplicated or in the wrong category, correct the team's workflow or publish a corrected mapping. If the mapping is valid and the ticket is in another status, move the ticket to the named ready status. Repeat ticket preflight before planning.

The launcher reads the published target and pins its verification contract in the ticket. Changes to the selected target, manifest, guidance or workflow stop an active run. Keep those files and archive attributes under separate review.

Configured projects use host model routes from `~/.crewtool/routing.json` or an absolute `CREWTOOL_ROUTING_FILE` outside the worktree. Reviews start at Standard unless risk signals or a task minimum require Advanced. See [Model routing](model-routing.md) for a working configuration example, provider login checks, launch budgets and recovery. Delivery runs without a model. Configured projects retain Guarded verification and manual merge. The npm checks and optional auto-merge instructions below apply only to profiles that support them.

## Execution controls

Use the enrolled launcher from the target checkout. The commands below follow `workflow`.

| Intent | Command | Result |
| --- | --- | --- |
| Record the exact review | `approve-only KEY VERSION TIER` | Saves approval and waits. Omit the tier only when a prior eligible choice is offered. |
| Start that approval | `implement KEY VERSION` | Rechecks the decision, worktree, tracker and inputs. |
| Approve and start together | `approve KEY VERSION TIER` | Requires explicit authorization for both actions. |
| Hold a decision open | `pause KEY` | Requests that the current owner stop. Check status and reconcile interrupted effects. |
| Release the current pause | `unpause KEY GENERATION` | Requires the value from status and a drained owner. Execution stays stopped. |
| Stop permanently | `cancel KEY` | Preserves local work and evidence. Manual reconciliation may be needed for an effect already sent. |
| Raise a specific ceiling | `extend-budget KEY plans=2` | Example for a second planning launch. Requires explicit authorization of the new total and starts no work. |

A clarification never releases a hold. Use `status KEY` after a stop. Reconcile staged changes, commits, branch, PR and tracker state before continuing. Keep a legacy running sentinel in place until its owner is independently confirmed inactive. The kernel lock determines current ownership. A recorded PID or file alone cannot establish a live owner.

### Ticket budgets

For new tickets, optional positive integer overrides in `~/.crewtool/execution.json` use the names below. Zero disables that allowance. A ticket retains the recorded limits through retries, revisions, changes of session and reapproval. A budget extension records both totals. The routing profile and mandatory gates still apply.

| Counter | Default |
| --- | --- |
| launches, plans, corrections, reviews | 7, 1, 2, 3 |
| units | 24 |
| input, uncached, output tokens | 16,000,000, 1,000,000, 90,000 |
| active, elapsed, idle seconds | 5,400, 86,400, 480 |

The runner records each session before spawning it. Missing usage reserves 1,000,000 input, 100,000 uncached and 10,000 output tokens. If only cache data is missing, all reported input counts as uncached. These are admission estimates. Providers that report usage after completion can exceed an estimate within one call. The wrapper checks actual usage before continuing. Elapsed time starts when the meter is created and continues through pauses.

After an owner dies, active time includes the uncertain interval until a control command or the next execution acquires the ticket lock and records the interruption. Use `workflow pause KEY` to hold the ticket and `workflow status KEY` to inspect the charge and ticket limits. A busy owner records its own time on exit. Once recorded, the interruption charge stays fixed even if the next admission fails. A budget extension still requires approval of the new total. Legacy sessions retain their charges and measured execution durations where available.

### Corrections and recovery

Keep the exact approval for an in-scope defect. Group findings by acceptance ID, path and rule. Use `rework KEY VERSION` only for an authorized correction. Recheck the final revision independently. Record unrelated failures separately and keep a failing mandatory gate closed. Request a scope decision for changed paths, permissions or required behavior. Preserve the checkout on an evidence or safety hold. Informational observations require no action.

A new revision consumes planning capacity. Never request a revision to replenish an allowance. Once a ceiling is reached, stop or agree a specific higher total with the human. After a release or extension, consult status for the current checkpoint. A pending archive command retains its attempts only when its inputs remain applicable. A retry names the current failed or interrupted stage. A matching completed command supplies evidence once. Preserve unknown checkpoint versions for inspection.

## Human controls

The slash command belongs to this wrapper. From Bash, use `./linear-plan.sh /project-plan EX-1 EX-2` or run the Python entry point directly. Native Codex skills are $project-plan and $project-implement. Run from the worktree root. Choose one entry command.

Run `python -B workflow/run.py preflight` from the published launcher checkout to check it without reading or changing ticket checkpoints. Every ticket command except local `status` runs this check before dispatch. It fetches `origin/main` and compares the committed and working copies of the workflow, launcher, repository instructions, workflow jobs and ticket skills. Unrelated files may differ. If the check fails, use a clean launcher checkout at the reported published commit and repeat the same command. Older copies of the wrapper cannot enforce this check, so use the published checkout as the entry point even when another worktree has ticket state.

```text
python workflow/run.py /project-plan EX-1
python workflow/run.py /project-plan EX-1 EX-2 EX-3 --parallel 2
python workflow/run.py /project-plan EX-4 EX-5 --auto-merge
```

Use `/project-plan <TICKET> [<TICKET> ...] [--parallel N] [--auto-merge]`. The limit defaults to two workers per invocation. Repeated IDs run once. Repeating the command refreshes queued tickets with their original merge mode. Repeated planning displays the existing review or approval without starting another session. Each assigned ticket in the ready status is evaluated separately. Failures return a nonzero batch exit after other workers finish.

Every new or queued planning request reads Linear and fetches origin/main, including requests that remain blocked. If Linear already shows Done while a local run is awaiting merge confirmation, planning a dependent or resuming the parent checks the original approval, ticket inputs, worktree, PR evidence, verified head, branch, main target and merge ancestry. A match updates the local checkpoint without writing to Linear or GitHub. Conflicting evidence stops reconciliation.

Incoming Linear blocks relations queue a ticket without creating its checkout. Each prerequisite needs completed Linear status and a confirmed merge into main. For prerequisites outside this checkout's records, the runner looks for one merged same-repository PR from feature/KEY. Missing evidence, failed prerequisites and cycles leave tickets waiting. Correct the upstream issue and resume. Confirming a merge through the wrapper automatically rechecks queued dependents, fetches main and verifies merge ancestry before creating their worktrees. Resume a waiting ticket after an external merge.

Review the printed brief, cited specifications, additional dependencies and blockers. The human selects a tier for the full printed version. The selected tier bounds the approved operations. Use revision for changed requirements, scope, criteria, or material evidence. Rejection ends the run.

```text
python workflow/run.py revise EX-1 "Clarify the missing input case"
python workflow/run.py approve EX-1 FULL_VERSION guarded
python workflow/run.py reject EX-1
python workflow/run.py resume EX-1
```

The combined approval command launches implementation and verification in separate sessions. The runner renders delivery from the verified evidence. The wrapper keeps the ticket in the ready status through review. At execution it rechecks the brief, assignment, status and blocking issues, then confirms the started status before implementation. It records the completed status only after confirming a matching GitHub merge. Configured projects use their published names. Legacy and guarded-npm use `Ready for AI`, `In Progress` and `Done`. A pending transition is saved before each update so resume can reconcile a lost response. It refuses external status changes except for verified completion described above. Run resume after CI updates or merge. There is no background watcher. Manual review is the default.

The version covers the ticket, merge mode, revision number, brief text and acceptance IDs. Verification must supply an actual result and a successful recorded command for each ID. Review the report against the transcript for test relevance and completeness. Read-only verification stops if required tests cannot run under sandbox restrictions.

## Verification tiers

Each plan displays the ticket, full version, recommendation, rationale, planned paths and comparison.

| Selection | Local | Hosted |
| --- | --- | --- |
| `guarded` | Root `npm test` | Root `npm test` |
| `guided` | Root `npm test` and applicable mapped checks | Full suite unless authorized |
| `ui-only` | Explicit rendering and interaction commands with observable results | Full suite unless authorized |

Use Guarded for logic, mixed or uncertain impact. Reserved tickets, hosted requirements and control changes require Guarded. Guided requires locally provable acceptance. UI Only requires a human assessment of cosmetic intent and a full diff limited to simple literal CSS colors or static display labels and associated changelog evidence. Changes to events, state, validation, accessibility behavior, tests, workflow, configuration or executable code disqualify it. Use Guarded when the conservative classifier cannot establish eligibility. Retain applicable builds, integration, regression, data safeguards, conventions, changelog and secret checks. Never count an omission as a required test.

Use `approve KEY FULL_VERSION guarded|guided|ui-only` for the initial decision. The wrapper validates the version, eligible tier, policy and live ticket, then saves one approval under the ticket lock. Resume consumes the recorded approval. An unchanged revision keeps its version and checkpoint. When a material change revises the brief, approve the new version with `approve KEY FULL_VERSION` to retain the previous eligible tier. Select a tier explicitly when it changes or the policy invalidates it. A legacy pending selection for the exact version also supports the two-argument form. Reconcile pending transitions before revision. Reassess the full diff after input changes. Run the published wrapper with its pinned skills.

Record the exact successful root command as its own transcript entry mapped to an applicable criterion. For UI Only map both approved commands. Record actual observations, inspect the transcript for relevance and keep isolated failure probes separate from the restored successful run. Local and hosted evidence refer to the same base and head. A hosted result is pending when published. Inspect the latest run after publication and after any edit. Guarded requires actual hosted success. A skip never substitutes for local evidence.

For every mapped result copy one complete nonblank line verbatim from the latest matching command's `aggregated_output`, preserving spaces and excluding the line ending. The latest attempt must succeed. Use checks that print relevant, non-sensitive observations. The wrapper binds the SHA-256 of the entire UTF-8 output including line endings into local and signed evidence. Review the line in context before authorization.

### Hosted authorization

Initially `SIGNERS` in `workflow/tier_policy.py` is empty. Provision identity to OpenSSH public key mappings only in a separately reviewed Guarded change. Bump VERSION on policy changes. Keep private material outside the checkout, wrapper, agent and CI. Exceptions require manual review. The first PR run executes both suites in sequence until a PR number and valid statement exist. An edited event can trigger another run. Retain the history of earlier execution.

1. After publication use `python -B workflow/run.py prepare KEY IDENTITY` with an approved maintainer identity. Review the exact PR body, scope, approved decision, local checks and transcript against the checkpoint. Inspect the repository, PR, ticket, base, head, diff and evidence digests and omissions in the printed statement file.
2. The maintainer independently signs the exact canonical JSON bytes using OpenSSH detached signing with namespace `ticket-verification`. Supply only the public armored signature as `statement.json.sig` beside the statement in the private ticket folder.
3. Run `python -B workflow/run.py authorize KEY IDENTITY`. The wrapper validates and appends a bounded signed section to the intact generated body. After an interrupted edit repeat authorize to reconcile. Never hand-edit the evidence. PR-controlled workflow changes need manual integrity review.

The visible job evaluates the trusted base before running PR code. External, missing or invalid authorization falls back to full execution. Reconcile disputed claims before merge even if execution succeeds. After a changed base, head, policy, evidence or revocation reverify and obtain fresh authorization. Inspect the current summary and require a valid exception for any hosted omission. Preserve individual commits with a manual merge commit.

## Recovering an untiered approval

Use a checkout of the published workflow for every command, including planning. Check the entry checkout with `git diff origin/main -- workflow .agents/skills` after fetching main. A stale launcher can write an untiered checkpoint even when the assigned ticket worktree contains tier-aware skills. Leave unrelated local edits in place and use a separate current checkout if needed.

For an unapproved legacy review, use `revise` to create a version that includes the verification plan. If the revision's planning review already completed, use `resume` to finish writing the review. The launcher checks the original version and the saved planning result's producer, input identity, digest and required fields. A pre-existing tier selection stays subject to its recorded version. Approve the new version before implementation. Preserve an incompatible checkpoint for inspection.

When changing the planning output schema, stage semantics or prompts, update `PLANNING_REVIEW_CONTRACT` in `workflow/run.py` and review whether the older producer can still be accepted. The planning stage also binds the pinned base, ticket inputs, revision, feedback and execution environment. A launcher-only change can reuse matching planning evidence without a new model session.

Repeat planning to display the recorded version and restore digest-matched copies. Inspect the exact brief, criteria and file scope. The legacy digest covers ticket, merge mode, revision, brief and ordered criteria. Modern approvals additionally bind policy, plan and recommendation and independently seal the confirmed decision. Never infer confirmation from a recommendation, passing tests or an agent report.

Only when a human explicitly attests that Guarded was approved for this exact ticket and version, run the following from the current wrapper checkout.

```sh
python -B workflow/run.py attest-guarded EX-1 FULL_VERSION
python -B workflow/run.py resume EX-1
```

The first command records a current operator attestation, never a backdated decision. It preserves the original approval token and timestamp, backs up prior state and reports beside the private checkpoint and returns to verification. The recovered plan freezes exact implementation paths covered by backticked entries in the path column of the approved Proposed file changes table. A trailing slash covers descendants. The decision binds this plan separately. Resume requires fresh archive tests, criterion evidence, scan, delivery review and hosted Guarded checks. No hosted exception or auto-merge is available.

Only unpublished manual runs after implementation qualify. Partial tier metadata, changed scope, an unverifiable brief or unclear human evidence require investigation or explicit revision and approval of the exact brief with an eligible tier. Never edit checkpoint tokens. Repeating planning and resume cannot provide an attestation.

## When main advanced before a manual merge

A passing PR run still describes its original base and head. If another merge landed first, the actual first parent differs. Never change the saved base or approval to force a match. Open PRs and wrapper-driven transitions to Done still require exact original revision evidence.

For a manually merged Guarded ticket already marked Done externally, use `python -B workflow/run.py resume KEY` from a checkout of the published wrapper. The wrapper checks the original approval, live ticket, PR body and latest matching PR jobs as usual. It also verifies the actual merge on main, both ordered parents, the original merge base and a clean recomputed tree. Conflicts, manual resolution edits and missing evidence stop reconciliation.

The Merge evidence workflow runs on pushes to main. It checks out the exact event SHA, checks conventions against its first parent and runs root `npm test` without exceptions. A PR introducing or updating this workflow also tests the exact main base SHA so the initial deployment can cover the preceding merge. That run is usable only after its source commit reaches main. Keep the reviewed Git blob ID in `MERGE_WORKFLOW_BLOB` synchronized with workflow changes. The wrapper checks the newest matching run among the last 100, its source, pinned workflow, single job and both successful steps. Missing or ambiguous evidence requires inspection. Never substitute a local run or a different revision.

Successful recovery records the separate run URL, merge SHA, actual first parent and workflow source in `mergeEvidence` while preserving the original approval and verification. It reconciles the local checkpoint without writing to Linear or GitHub. Resume can wake waiting dependents under the normal scheduling rules.

## Checkpoints and recovery

After resolving a gate failure, use resume in any session sharing the Git common directory. Repeating approve with the exact recorded version also resumes the saved phase. A different version stops. Recovery uses the recorded approval.

`python -B workflow/run.py status EX-1` displays the saved phase, draft state and stage attempts locally. `state.json` records the archive suite, applicable client checks, model reviews, commit checks and scans as separate stages. Each completed stage is reused when its relevant inputs match. The host archive is bound to the committed head, command, toolchain and runner. Configured projects also bind the final archive to the approval and review result. Failed scans or publication gates can reuse applicable successful archive output. Stored results are digest checked. Resume continues at the first unfinished stage. A saved unstaged implementation is verified against its recorded bytes and reviewed in a read-only session before committing. The workflow does not rerun implementation to recover that draft.

| Where the run stopped | What resume does |
| --- | --- |
| Configured review passed, final archive interrupted | Keep the matching review and retry the archive after checking the cause. |
| Legacy archive passed, verification review interrupted | Reuse the saved test output and resume verification review. |
| After verification review, before commit checks or a scan completed | Reuse the review and resume the unfinished gate. |
| After creating the commit, before recording the new phase | Verify the commit parent, tree and subject and continue to verification. |
| After pushing the branch or changing the PR, before receiving a response | Reconcile the exact branch head, PR or evidence body before retrying the mutation. |
| After a Linear status mutation, before receiving a response | Confirm the intended status on the live ticket before attempting another mutation. Closing still requires verified merge evidence. |

Resume may reread the approval, Git state, Linear status and remote evidence to confirm that the saved results still apply. These checks do not rerun completed stages. When a stage failed before saving a result and its effect cannot be verified, it remains unfinished.

A failed or interrupted stage reports the observed cause, a recovery action and the resumption checkpoint. Each stage gets at most two consecutive attempts at the same checkpoint. Tool and environment changes can invalidate evidence while retaining the attempt limit. An empty commit on the ticket branch does not reset the budget. For a retryable failure with unchanged inputs, correct the cause and use `python -B workflow/run.py resume EX-1 --retry-stage STAGE`. The named stage must belong to the active phase. If a prerequisite must run again, the wrapper asks you to resume that prerequisite first. Persistent setup failures require corrected stage inputs. An exhausted checkpoint requires meaningful progress to resume. Escalate an external blocker to the runner maintainer if the checkpoint cannot advance.

An application test failure stays in verification. Inspect the saved failure and use an explicit authorized correction for unpublished work, then verify the corrected commit. Permission, dependency, Git and worker failures likewise stay at their failing gate. The runner reuses matching evidence from completed phases. Its local checkpoints contain private verification output and should remain restricted to the operator.

Repeat planning to display the saved review. A repeated request with the same feedback reuses the checkpoint. After two revisions of the same checkpoint return an unchanged brief, record the material change to requirements, acceptance criteria or evidence in the ticket before revising again.

The wrapper saves the approved brief and acceptance IDs beside the checkpoint. Missing or stale copies can be recovered from that snapshot or an older completed planning transcript only when the digest matches the original approval. Displaced copies remain in displaced-*.md. Legacy approvals without a tier can be displayed and reconciled after an external merge. Active work requires the confirmed tier.

The wrapper verifies draft bytes and staged trees before retrying. After an interruption following a commit it verifies the parent, tree, message and implementation transcript before continuing to verification. Changed evidence requires inspection.

### Replanning after a prerequisite merge

For a configured ticket blocked in its first implementation review, the wrapper can fast-forward the assigned worktree to the published target and plan again. Use this when a shared prerequisite lands after the original approval. The worktree must be clean at its original baseline, with no saved draft, ticket commit, or published branch. The tracked project contract and Linear ticket inputs must still match.

```sh
python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow replan-on-target EX-1 APPROVED_VERSION TARGET_COMMIT
```

Use the current approval version and the full commit of the published target. The wrapper records the previous approval and shows a new review bound to the target commit. The recorded tier is available if it still qualifies. Approve the new version before implementation. If interrupted during the fast-forward, repeat the command with the same version and target. If planning has already started, use the planning recovery action shown by `workflow status EX-1`.

### Replanning after archive checks are published

For a configured unpublished ticket in verification, `replan-on-target` also handles a published contract that adds archive checks. The project's existing checks, settings, guidance and hosted workflow must still match. In the assigned worktree, merge the confirmed published target and resolve any conflicts within the approved ticket scope. Leave the worktree clean. Run the same command above with the original approved version and full target commit.

The wrapper preserves the commit history and previous approval snapshot, clears superseded verification evidence, and prepares a new review that lists the required and selected checks. Approve the new exact version to start fresh verification. If planning is interrupted after the checkpoint advances, follow the planning recovery shown by `workflow status EX-1`.

### Correcting an approved implementation

Use the published runner from the repository root. If an unpublished ticket already has an implementation and its current approved brief requires a correction, use the full version shown for that ticket.

```text
python -B workflow/run.py rework EX-1 FULL_VERSION
```

When a revised brief requires correcting an existing unpublished implementation, append `--rework` to the exact-version approval. This starts rework in the clean assigned worktree before verifying the corrected commit.

```text
python -B workflow/run.py approve EX-1 FULL_VERSION guarded --rework
```

Resume an interrupted rework with its saved approval. Use the named stage retry for a corrected transient failure, or ordinary resume after a clean descendant commit. Changed requirements require approval of the revised brief.

- A clean checkout allows one explicit rework session for the current approval. If a correction fails again, inspect the cause and prepare changed files in the assigned checkout. With existing edits, first inspect the ticket diff. The wrapper only accepts unstaged modifications to approved tracked files and starts a read-only review of that draft. It rejects staged, untracked, deleted or out-of-scope files and checks the reviewed contents again before committing.
- If a saved unstaged implementation still needs code changes after read-only review, `rework` can repair that exact sealed draft under the existing approval. The wrapper checks its recorded bytes before starting the edit session and seals the result again. Use this path for code defects, not for sandbox or host failures.
- Rework validates the existing approval, decision, branch, head, live ticket and previous implementation. It preserves the prior commit and records the previous report digest and blocker in reworkHistory. The wrapper invalidates old verification, checks the full updated range and requires fresh verification and delivery. A scope change still stops publication.
- If main advanced, the existing base-update checkpoint applies after committing the correction. Merge the requested main commit in the ticket worktree and resume. Never change the checkpoint manually.

### Configured Guarded verification

The configured reviewer inspects the complete approved range and maps criteria to the pending published command. Record real additional observations separately. A finding stops verification before the full archive runs. After an approved correction, review the new range and retain the original approval only while its scope and version still match. The host checks the commit range and changelog, runs the complete configured suite, attaches an observed output line and digest to each pending mapping, then scans and enters delivery. A review by itself cannot authorize publication.

For the Crewtool unittest layout, known workflow changes may start a focused regression group alongside the read-only review. Only the host launches it in an independent archive with its own home and temporary files. The host joins the check and refreshes checkout and input identity before recording findings. A focused failure stops the review. Unknown changes and other projects go to the complete suite after review. A mixed change involving stage recovery selects the stage tests first. The final suite and hosted jobs remain required.

Focused results retain their source commit. The command, project, approval, worktree, base, runner, environment, policy and tracked tree including modes must match. The focused archive excludes ordinary root README.md and CHANGELOG.md files. Only these text edits can leave the diagnostic inputs unchanged across commits. The full suite requires a successful, sealed review for the current inputs. Before publication, a changed review input returns to review. An invalidated archive can reuse a matching review, and a failed scan can reuse both. A changed evidence digest stops recovery for inspection. Use the named retry for a transient failure and authorized rework for an application defect.

Run `python -B workflow/profile_workflow.py --repeat 2` from the plugin directory for disposable timing fixtures and add `--tests` for individual workflow timings. See [benchmark results](benchmark-results.md) for the environment, scope and limits. These runs provide no acceptance evidence. The legacy Guarded and Guided profiles still give the reviewer host results up front. UI Only still requires fresh rendering and interaction evidence.

### Windows verification

For configured projects, Codex checks the assigned repository root with a read-only Git probe and uses the unelevated Windows sandbox. Claude Code checks its version and required flags and uses restricted file tools. The legacy Codex preflight also checks a tracked skill. Only implementation sessions creating or repairing edits receive write access. If a probe fails, check the selected native executable, its capabilities and the reported checkout path. Resume after restoring access.

Windows workspace-write uses a restricted token. The app deliberately creates protected directories with an ACL granting access only to the current user. The restricted process can create and inspect the directory but cannot write a child file through that ACL. Keep the ACL intact and run private-storage tests in the wrapper's credential-filtered host archive. The archive uses the normal runner account, an isolated temporary directory and fixed commands on the exact reviewed commit. No model session gets host access.

Run `./linear-plan.sh --check-storage` from Git Bash or `python -B -c "from workflow.stages import check_private_storage; print(check_private_storage())"` from PowerShell for an isolated probe. The probe creates, writes, reads and deletes a file under the same current-user-only ACL. The wrapper runs the probe in the archive's environment before npm. A failure stops before the suite. Set `TEMP` and `TMP` to a writable, private NTFS directory outside Git checkouts and web roots, then rerun the probe.

Archive verification disables compiler sharing and MSBuild node reuse so temporary analyzer files can be released. It requests named NUnit output, retains up to 250 earlier test observations alongside the final 25 lines and hashes the complete output. Application and private-storage cases use evidence from root `npm test`. Client changes also require host `npm run build` and `npm run test:client`. Map the fixed command and its named results to the applicable criteria. Prior ad hoc test output is diagnostic evidence and cannot replace a wrapper-bound result.

Look under the Git common directory in ticket-runs/EX-1 for state.json, brief.md, phase reports and agent-logs. Session JSONL and stderr are streamed to disk with credential redaction. Limit local access and use a credential-free model environment. Redaction cannot detect every arbitrary secret. Treat the checkout, local operator and Codex configuration as trusted. This CLI records approval by possession of the exact version and does not authenticate a separate reviewer.

Sessions time out after 30 minutes. Other commands allow 90 seconds, scans five minutes and Linear requests 25 seconds. Inspect logs and correct the cause before resume. OS locks release on exit. After a crash confirm that no orphan session is still editing the checkout. Resume reuses the recorded worktree. Preserve any unsealed partial edits separately and restore a clean checkpoint before retrying an interrupted implementation. Never edit state to force acceptance. If requirements change before implementation, revise.

Verification and publication compare active tickets' changed paths and check overlapping commits with Git merge-tree. Review the recorded overlaps and conflicts. Unresolved conflicts stop opted-in delivery. Before PR creation, if main advances, merge the fetched commit into the ticket branch in its own worktree. Resolve conflicts, use a scoped Conventional Commit subject with the ticket key, and resume. The wrapper accepts only clean descendant commits, checks the updated range and reruns verification and delivery. Never rewrite the branch. After publication, remote-only drift stops delivery. For an intentional branch update, disable any armed merge request and ensure the clean local ticket branch and open PR point at the same descendant commit. Resume reruns checks and refreshes the wrapper-generated PR body only if the existing evidence is intact. It never force-pushes or automatically re-arms a canceled request.

The wrapper stops on incomplete Linear pagination or unverifiable inputs.

## Optional auto-merge

Only the full `--auto-merge` flag on the initial planning command opts in. Check the displayed choice before approval. Revisions and resumed sessions inherit it. Never pass it to approve or resume. The wrapper alone publishes the verified ticket branch after delivery and a fresh scan.

For an opted-in run, the wrapper checks repository settings, push access, protection and CI. It requests GitHub native auto-merge with the MERGE method and the verified head OID. Pending checks and required reviews remain under GitHub control. There is no direct merge fallback, administrator override or change to repository settings. If GitHub declines the request, keep the PR open for manual review. Resume rechecks eligibility but never re-arms a previously observed canceled request.

Inspect `state.json` for `auto`, `url`, `prStatus`, `ci`, `armed`, any `mergeBlocker` and the confirmed `mergeSHA`. OPEN leaves Linear In Progress. After a manual or automatic merge, run `python workflow/run.py resume EX-1` to confirm the head, target and merge SHA before Done. A failed check or head mismatch stops the wrapper. It cannot monitor or cancel a server-side request between runs. Inspect any armed request immediately on failure or drift.

## Delivery evidence

The implementation report supplies one Commit line. Verification reviews the full range and records one Changelog line. Include the change summary, risks, rollback, results and limitations in that review. The runner rechecks both reports, the approved scope, current revision and local evidence. It renders the base, verified commit, tier, changed paths and acceptance IDs in the PR summary. The body also includes the ticket link, approved brief, verification report, scan and changelog decision. Keep the generated body intact. Put discussion in comments. A changed body or invalid title blocks resume. The wrapper cannot revoke an armed request automatically.

### Who runs each step

| Step | Model judgment | Runner responsibilities |
| --- | --- | --- |
| Intake and planning | `planning-review` interprets requirements and revisions, proposes scope, criteria, checks and tier. | Check Linear eligibility and dependencies, lock the ticket, fetch the target, create or validate the isolated worktree, version the brief and enforce the human's exact approval and tier. |
| Implementation and correction | `implementation-review` makes approved changes. `draft-repair` corrects a rejected draft. `draft-review` evaluates saved edits read-only. | Confirm the Linear transition, restrict write access, seal draft bytes, enforce path and subject rules, stage and commit the reviewed tree. |
| Verification | `verification-review` independently assesses the diff, maps evidence to criteria, diagnoses failures and writes the publication assessment. | Run applicable host tests, validate recorded commands and outcomes, check commits and changelog, scan for secrets and bind evidence to the approval, base and head. Configured projects run the final archive after review. |
| Delivery and publication | No model start. Existing `tasks.delivery-summary` settings remain parseable and no longer request a paragraph. | Record the deterministic `delivery-review` checkpoint, validate the reports again, scan before publication, push, create or update the PR and reconcile lost replies. |
| Observation and closure | No model start. | Check PR identity, body, hosted evidence and merge ancestry, then reconcile the Linear completion and record the merge. Configured projects require manual merge. |

The stage name `delivery-review` remains valid for recovery. An older npm checkpoint still awaiting a delivery worker returns to verification on resume so the reviewer can cover publication. Completed PR bodies retain their recorded evidence. Reuse requires matching inputs and intact digests. A changed revision requires fresh verification.

### Model starts through publication

The following disposable `Workflow` cases use the npm path, Guarded approval, manual merge and an unchanged target. Each entry counts starts of the fake model executable from planning through an open PR. The fixture records the requested phase at the process boundary and compares it with saved session IDs. A replayed stage, a sandbox probe and a host check each add zero starts. No live model or service was used.

| Scenario and test method | Before CREW-9 | After | What repeats |
| --- | ---: | ---: | --- |
| Normal publication, `test_manual` | 4 | 3 | Nothing. The assignment gate runs before implementation. |
| Verification retry, `test_recover_old_plan_only_with_matching_human_approval` | 5 | 4 | One failed verification, then a second verification after restoring the exact approval. |
| Lost push and PR replies, `test_publication_reconciles_lost_push_and_pr_responses_without_repeating_stages` | 4 | 3 | Remote observations reconcile one push and one creation. |
| PR creation retry, `test_retry_pr_creation_skips_the_completed_push_and_verification` | 4 | 3 | Two creation attempts share one push and one verification. |

The three ordinary starts are planning, implementation and verification. The baseline also started delivery. Corrections, revisions and provider fallback can add starts. For the configured profile, the normal fixture reaches the publication boundary with **3 → 3** starts by default and **4 → 3** with an explicit summary route. It counts calls to the mocked `execute_session` launch boundary and stubs publication. These counts measure dispatches, without measuring provider requests, tokens or latency.

To reproduce, use separate source snapshots of `60ee0742962ce49dd8452df0b79f4ba79fb8d66e` and the candidate. From `plugins/crewtool/workflow` in each, run the following with Python and Git available. The phase lists in the four tests expose the counts through their assertions.

```text
python -B -m unittest test_run.Workflow.test_manual test_run.Workflow.test_recover_old_plan_only_with_matching_human_approval test_run.Workflow.test_publication_reconciles_lost_push_and_pr_responses_without_repeating_stages test_run.Workflow.test_retry_pr_creation_skips_the_completed_push_and_verification
python -B -m unittest test_run.ConfiguredRuntimeTests.test_configured_runner_uses_guarded_routes_and_archived_evidence
```

On the candidate also run `python -B -m unittest test_run.ConfiguredRuntimeTests.test_delivery_summary_override_does_not_start_another_worker`. To reproduce that variant on the baseline, in a disposable test copy set the fixture's `routes.json` to `{"tasks":{"delivery-summary":{}}}`, append `delivery` to the normal expected phases and rerun the configured test. Leave the benchmark's `baseline` flag off. It selects an older archive contract. The local Windows observations used a fixed fixture remote and mocked archive results because the restricted process could not launch Git's transport shell or write protected archive storage. The published tests retain their ordinary disposable Git and archive behavior.

### Safeguard coverage

From `plugins/crewtool`, the published `test_run.py` suite exercises stale approval rejection, isolated worktrees, worker permissions, revision-bound evidence, session logs, delivery digests, publication recovery and verified merge closure. See `ConfiguredRuntimeTests`, `Transcript`, `GuardedVerification`, `Workflow` and `MergeEvidence`. The mandatory `stages` suite checks interrupted attempts, retry limits, stale inputs and altered cached results. The mandatory `launcher` suite runs from the archive root and checks enrollment, target binding and checkout isolation. The hosted **Crewtool tests** job runs all three suites on the PR head. Local fixtures cannot attest hosted results or a live merge.

## CI configuration

Keep automatic merging disabled until maintainers approve the check set and verify enforcement on the target branch. For design work require document validation, link checks and secret scanning. For application work require a reproducible build, automated unit and integration tests, regression checks and secret scanning. Run checks on PRs against the current base. Use read-only CI permissions and require reviews per repository policy.

After separate approval, maintainers can enable merge commits and GitHub auto-merge, enforce branch protection including administrators, require up-to-date checks and store the exact approved check names under the Git common directory in ticket-runs/approved-ci.json. Example only

```json
{"owner/repo":{"main":["conventions","Automated tests","build","unit","integration","regression","secrets"]}}
```

Without this file or inspectable strict branch protection the PR stays open for review. Ruleset-only configurations may require manual review. GitHub can merge immediately once requirements pass. Never bypass protection. Keep the PR branch fixed once armed. If the head changes externally, inspect and disable any pending auto-merge on GitHub before proceeding.

## Local validation

Run root `npm test` for full verification. For the Python portion alone use `python -B -m unittest discover -s workflow`. Tests use disposable Git repositories and simulate model output, Linear, the secret scanner, pushes and GitHub operations. They do not exercise live credentials or merge any remote changes.
