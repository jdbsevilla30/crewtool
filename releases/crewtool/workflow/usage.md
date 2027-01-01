# Ticket workflow

Use `python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow` followed by the action and arguments. The target owns checkout rules, source and CI. Packaged workers read the active sections of the installed `workflow/worker.md`. A native launcher can use the pinned worker or fall back to the published skill and tier section. See [implementation worktrees](#implementation-worktrees) for checkout isolation.

Install Python 3.10+, Git, GitHub CLI, Gitleaks with the git subcommand and the native CLI for your configured worker. Authenticate the worker and GitHub CLI. Use a trusted GitHub origin, standard HTTPS or SSH, and supply LINEAR_API_KEY from a secret manager in the wrapper environment. It needs issue read access and permission to update issue status. The wrapper uses Linear GraphQL directly. Keep credentials out of prompts, files and command arguments.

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

Give each ticket or independent fix its own worktree. The runner uses `<repo>-worktrees/KEY-123` on `feature/KEY-123`. Inspect existing paths and branches without an owning checkpoint. Locks cover sibling worktrees sharing a Git common directory. Coordinate separate clones externally. For a Crewtool ticket, invoke the runner from the target checkout and let it create or reopen the assigned ticket worktree. Make implementation edits there and return to it when resuming. If an approved fix comes from a report without a ticket, create a sibling worktree on a dedicated branch from the intended base before editing. Reuse that worktree for the same fix.

Keep the primary checkout available for coordination and preserve any existing edits there. If the intended work already has local edits, inspect and preserve them before starting in the dedicated worktree. Leave other worktrees and their branches in place.

## Configured archive checks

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

Checks are required by default. Set `required` to `false` for a benchmark or other check used only by some tickets. Planning selects the relevant optional checks by name, and the exact approval binds that selection. The approval review displays the required and selected checks. The runner records each check independently. It can defer archives until review passes when the review needs no project-specific guidance or baseline interpretation. Pending mappings require successful results at the reviewed head before delivery. A matching successful check is reused on resume. After correcting a transient failure, retry the checkpoint with `workflow resume KEY --retry-stage archive-check-NAME`. Changes to the published contract require the project's normal replan and exact-version approval. Publish the contract before starting dependent ticket reviews.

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

Use `/project-plan` as the planning action. The examples below show the native Python launcher. With an installed plugin, pass the same action and arguments through `crewtool.py --repo CHECKOUT workflow`.

Use `preflight` to check the entry point without reading or changing ticket checkpoints. Every ticket command except local `status` checks the published baseline before dispatch. For a legacy native launcher, use a clean published checkout of its workflow, launcher, rules, workflow jobs and ticket skills. The embedded launcher also supports `./linear-plan.sh` where that script is present.

```text
python workflow/run.py /project-plan EX-1
python workflow/run.py /project-plan EX-1 EX-2 EX-3 --parallel 2
python workflow/run.py /project-plan EX-4 EX-5 --auto-merge
```

Use `/project-plan <TICKET> [<TICKET> ...] [--parallel N] [--auto-merge]` with a merge mode supported by the selected profile. The limit defaults to two workers per invocation. Repeated IDs run once. Repeating the command refreshes queued tickets with their original merge mode. Repeated planning displays the existing review or approval without starting another session. Each assigned ticket in the profile's ready state is evaluated separately. Failures return a nonzero batch exit after other workers finish.

New and queued planning requests read current Linear dependencies. A blocked request leaves the ticket queued without creating its worktree. If Linear already shows completion while a local run awaits merge confirmation, planning a dependent or resuming the parent checks the original approval, ticket inputs, worktree, PR evidence, verified head, target branch and merge ancestry. A match updates only the local checkpoint. Conflicting evidence stops reconciliation.

Incoming Linear blocks relations queue a ticket without creating its checkout. Each prerequisite needs completed Linear status and a confirmed merge into the published target. For prerequisites outside this checkout's records, the runner looks for one merged same-repository PR from feature/KEY. Missing evidence, failed prerequisites and cycles leave tickets waiting. Correct the upstream issue and resume. Confirming a merge through the wrapper automatically rechecks queued dependents, fetches the target branch and verifies merge ancestry before creating their worktrees. Resume a waiting ticket after an external merge.

Review the printed brief, cited specifications, additional dependencies and blockers. The human selects an eligible tier for the full printed version. The selected tier bounds the approved operations. Use revision for changed requirements, scope, criteria or material evidence. Rejection ends the run.

```text
python workflow/run.py revise EX-1 "Clarify the missing input case"
python workflow/run.py approve EX-1 FULL_VERSION guarded
python workflow/run.py reject EX-1
python workflow/run.py resume EX-1
```

The combined approval command launches separate implementation and verification sessions. Verification assesses change risk, rollback and evidence limits for the PR. The wrapper renders the delivery report from the verified Git range and sealed evidence. The wrapper keeps Ready for AI through review. At execution it rechecks the brief, assignment, status and blocking issues, then confirms In Progress before starting implementation. It records Done only after confirming a matching GitHub merge. Configure these exact Linear state names. A pending transition is saved before each update so resume can reconcile a lost response. It refuses external status changes except for verified completion described above. Run resume after CI updates or merge. There is no background watcher. Manual review is the default.

Resume uses the saved approval under the ticket lock. An unchanged revision keeps its version and checkpoint. After a material revision, `approve KEY FULL_VERSION` approves the new brief with the prior eligible tier when offered. Select an eligible tier explicitly for an initial decision or when the saved tier changes or becomes ineligible. The two-argument form also supports a legacy pending selection for the same version. Reconcile a pending status transition before revising.

The current version binds the ticket, merge mode, revision number, brief text, acceptance IDs, tier policy version, proposed plan and recommendation. Verification requires an observable result from a successful recorded command for each ID. Review the report against the transcript for relevance and completeness. The wrapper runs required host checks outside the restricted verification worker.

## Verification tiers

Each plan displays the ticket, full version, recommendation, rationale, planned paths and comparison. See the [verification reference](verification.md) for the profile-specific tiers and acceptance evidence.

### Hosted authorization

The shipped `SIGNERS` registry is empty. Hosted omission is unavailable until an approved signer is provisioned in a separately reviewed Guarded change. Bump VERSION on policy changes. Keep private material outside the checkout, wrapper, agent and CI. Exceptions require manual review. The first PR run executes both suites in sequence until a PR number and valid statement exist. An edited event can trigger another run because it may change the title or hosted authorization. Retain the history of earlier execution.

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

The first command records a current operator attestation, never a backdated decision. It preserves the original approval token and timestamp, backs up prior state and reports beside the private checkpoint and returns to verification. The recovered plan freezes exact implementation paths covered by backticked entries in the path column of the approved Proposed file changes table. A trailing slash covers descendants. The decision binds this plan separately. Resume requires fresh archive tests, criterion evidence, a publication assessment, a scan and hosted Guarded checks. No hosted exception or auto-merge is available.

Only unpublished manual runs after implementation qualify. Partial tier metadata, changed scope, an unverifiable brief or unclear human evidence require investigation or explicit revision and approval of the exact brief with an eligible tier. Never edit checkpoint tokens. Repeating planning and resume cannot provide an attestation.

## When main advanced before a manual merge

A passing PR run still describes its original base and head. If another merge landed first, the actual first parent differs. Never change the saved base or approval to force a match. Open PRs and wrapper-driven transitions to Done still require exact original revision evidence.

For a manually merged Guarded ticket already marked Done externally, use `python -B workflow/run.py resume KEY` from a checkout of the published wrapper. The wrapper checks the original approval, live ticket, PR body and latest matching PR jobs as usual. It also verifies the actual merge on main, both ordered parents, the original merge base and a clean recomputed tree. Conflicts, manual resolution edits and missing evidence stop reconciliation.

The Merge evidence workflow runs on pushes to main. It checks out the exact event SHA, checks conventions against its first parent and runs root `npm test` without exceptions. A PR introducing or updating this workflow also tests the exact main base SHA so the initial deployment can cover the preceding merge. That run is usable only after its source commit reaches main. Keep the reviewed Git blob ID in `MERGE_WORKFLOW_BLOB` synchronized with workflow changes. The wrapper checks the newest matching run among the last 100, its source, pinned workflow, single job and both successful steps. Missing or ambiguous evidence requires inspection. Never substitute a local run or a different revision.

Successful recovery records the separate run URL, merge SHA, actual first parent and workflow source in `mergeEvidence` while preserving the original approval and verification. It reconciles the local checkpoint without writing to Linear or GitHub. Resume can wake waiting dependents under the normal scheduling rules.

## Reconciling a merge

After a GitHub merge notification, invoke the configured runner once for the ticket.

```text
python -B "<installed-plugin>/crewtool.py" --repo "<checkout>" workflow reconcile-merge EX-1
```

The runner uses the assigned worktree, original approval and verified revision. It checks the saved PR evidence and the successful required jobs in the latest run attempt of the configured workflow. A matching job URL identifies the relevant rollup entry when earlier runs left checks with the same name. The merge SHA must reach the published target and match the verified PR. The command can also recover a lost Linear update or record a completion already present in Linear.

An open PR or conflicting evidence stops the attempt. Repeat after correcting the blocker. Each successful invocation can recheck up to eight directly waiting dependents with two workers at most. Repeat the command for deferred dependents or resume a specific dependent. The private execution summary records blocker categories and timing. Use `workflow status EX-1` to read it.

## Rewritten merge recovery

Ordinary resume and dependency checks stop on an unexpected ticket head. Use this separate command only for an externally completed, manually merged Guarded ticket under the configured profile. Inspect the published ticket branch and the GitHub force-push timeline first. Preserve the assigned worktree, prior commit objects and checkpoint. Installation and enrollment remain separate operator actions.

    python -B "<installed-plugin>/crewtool.py" --repo "<target-checkout>" workflow recover-merge EX-1 42

The second argument identifies a merged PR in the same repository whose timeline shows the target branch moving from its previous commit to the rewritten one.

- When the ticket merged before the rewrite, supply a PR that was open during the rewrite. The old target must be exactly the ticket's original merge. The new target must be its replacement merge.
- When the ticket branch changed before merge, use the ticket's own PR number. Its timeline must also identify the change from the verified head to the new head.

Recovery requires a single ticket commit on each history, the same approved scope and project contract, and exact Git tree replay in both directions. The runner checks the sealed approval and publication reports, unchanged Linear inputs, clean assigned checkout, published branch, ordered merge parents, independently computed merge tree and ancestry on the fetched target. Keep GitHub API access to the original checks and commits available. Incomplete history, changed behavior or a conflicted replay stops recovery.

Every configured job must succeed on the original PR revision and any replacement PR revision. Each job must match a distinct GitHub Actions check and the current PR rollup must match the merged revision's jobs. Two separate successful runs can report the same name only when each run has exactly one matching job. A failed or ambiguous result blocks recovery.

The runner checks separate archives of the rewritten head and integrated merge and scans both ranges. The read-only acceptance review receives those results and the hosted jobs for each PR revision. The runner checks the external evidence again after review. It saves recovery work under the private ticket folder in `merge-recovery/`. If a stage stops, correct the cause and use the recovery action from status. Matching recovery stages can resume. The original approval, head, verification and published reports remain intact. On success `rewriteEvidence` records the original PR evidence and new proof, and `mergeSHA` identifies the confirmed merge on the current target. Recovery only records external completion locally. It never publishes, changes Linear or starts dependent work. Plan the requested dependents together after checking both prerequisites.

## Checkpoints and recovery

After resolving a gate failure, use resume in any session sharing the Git common directory. Repeating approve with the exact recorded version also resumes the saved phase. A different version stops. Recovery uses the recorded approval.

Use the [model routing guide](model-routing.md) to configure subscription or local routes and check a model before dispatch. The wrapper starts a fresh, non-persistent session from the saved structured state for the unfinished model stage. A completed stage retains its evidence while its repository, approval, contract and execution inputs still match. For a failed stage, follow the recovery command from status.

`python -B workflow/run.py status EX-1` displays the saved phase, draft state and stage attempts locally. `state.json` records the archive suite, applicable client checks, model reviews, commit checks and scans as separate stages. Each completed stage is reused when its relevant inputs match. The host archive is bound to the committed head, command, toolchain and runner. Revised acceptance mapping and failed scans or publication gates can reuse successful archive output. Stored results are digest checked. Resume continues at the first unfinished stage. A saved unstaged implementation is verified against its recorded bytes and reviewed in a read-only session before committing. The workflow does not rerun implementation to recover that draft.

| Where the run stopped | What resume does |
| --- | --- |
| After the archive tests, before verification review completed | Reuse the saved test output and resume verification review. |
| After verification review, before commit checks or a scan completed | Reuse the review and resume the unfinished gate. |
| After creating the commit, before recording the new phase | Verify the commit parent, tree and subject and continue to verification. |
| After pushing the branch or creating the PR, before receiving a response | Reconcile the exact remote branch head or PR, verify the recorded evidence and continue without repeating the operation. |

Resume may reread the approval, Git state, Linear status and remote evidence to confirm that the saved results still apply. These checks do not rerun completed stages. When a stage failed before saving a result and its effect cannot be verified, it remains unfinished.

An unchanged failed or interrupted stage reports the cause and resumption checkpoint. A focused failure that passes on the base and reproduces on the unpublished head can trigger one in-scope correction under the existing approval. Classify ambiguous full-suite failures with a targeted diagnostic before using rework. Existing failures, environmental issues, infrastructure failures and flaky tests stay at their failing gate while independent selected checks can complete. For a transient condition that does not change the stage fingerprint, use `python -B workflow/run.py resume EX-1 --retry-stage STAGE` for the single retry named in the error. Changed inputs invalidate affected evidence. Checkpoint files are local and contain verification output. Keep access restricted to the operator. See the [verification reference](verification.md) for focused check inputs and full-suite requirements.

Configured verification checks commit subjects and scans the approved range before starting the archive suite. Changelog and acceptance decisions still use the verification review. An unchanged commit can reuse the archive when its published verification contract, runner and execution environment match. A new brief approval still requires its own verification review. Earlier archive receipts included the base, worktree path, approval and launcher environment values that the archive replaced. Existing receipts remain usable when their original inputs match.

The wrapper saves the approved brief and acceptance IDs beside the checkpoint. Missing or stale copies can be recovered from that snapshot or an older completed planning transcript only when the digest matches the original approval. Displaced copies remain in displaced-*.md. Legacy approvals without a tier can be displayed and reconciled after an external merge. Active work requires the confirmed tier.

The wrapper verifies draft bytes and staged trees before retrying. After an interruption following a commit it verifies the parent, tree, message and implementation transcript before continuing to verification. Changed evidence requires inspection.

### Correcting an approved implementation

Use the published runner from the repository root. If an unpublished ticket already has an implementation and its current approved brief requires a correction, use the full version shown for that ticket.

```text
python -B workflow/run.py rework EX-1 FULL_VERSION
```

When a revised brief requires correcting an existing unpublished implementation, append `--rework` to the exact-version approval. This starts rework in the clean assigned worktree before verifying the corrected commit.

```text
python -B crewtool.py --repo CHECKOUT workflow approve EX-1 FULL_VERSION guarded --rework
```

Resume an interrupted rework with its saved approval. Use the named stage retry for a corrected transient failure, or ordinary resume after a clean descendant commit. Changed requirements require approval of the revised brief.

- With a clean checkout, rework starts another implementation session. With existing edits, first inspect the ticket diff. The wrapper only accepts unstaged modifications to approved tracked files and starts a read-only review of that draft. It rejects staged, untracked, deleted or out-of-scope files and checks the reviewed contents again before committing.
- If a saved unstaged implementation still needs code changes after read-only review, `rework` can repair that exact sealed draft under the existing approval. The wrapper checks its recorded bytes before starting the edit session and seals the result again. Use this path for code defects, not for sandbox or host failures.
- Rework validates the existing approval, decision, branch, head, live ticket and previous implementation. It preserves the prior commit and records the previous report digest and blocker in reworkHistory. The wrapper checks the full updated range, reuses matching check evidence and requires verification and delivery for the new revision. A scope change still stops publication.
- If main advanced, the existing base-update checkpoint applies after committing the correction. Merge the requested main commit in the ticket worktree and resume. Never change the checkpoint manually.

### Windows verification

Before each worker session the adapter checks the CLI and its authentication. Codex also probes Git access in its read-only sandbox and selects the unelevated sandbox on Windows. Claude uses restricted file tools in the assigned worktree. Only implementation and draft repair can edit files. Follow the saved action from status when a capability or authentication check fails.

Windows workspace-write uses a restricted token. The app deliberately creates protected directories with an ACL granting access only to the current user. The restricted process can create and inspect the directory but cannot write a child file through that ACL. Keep the ACL intact and run private-storage tests in the wrapper's credential-filtered host archive. The archive uses the normal runner account, an isolated temporary directory and fixed commands on the exact reviewed commit. No model session gets host access.

From the plugin directory, run `python -B -c "from workflow.stages import check_private_storage; print(check_private_storage())"` for an isolated probe. This is the packaged equivalent of the legacy `linear-plan.sh --check-storage` diagnostic. The probe creates, writes, reads and deletes a file under the same current-user-only ACL. Legacy runs it in the archive's environment before npm. A failure stops before the suite. Set `TEMP` and `TMP` to a writable, private NTFS directory outside Git checkouts and web roots, then rerun the probe.

Archive verification disables compiler sharing and MSBuild node reuse so temporary analyzer files can be released. It requests named NUnit output, retains up to 250 earlier test observations alongside the final 25 lines and hashes the complete output. Application and private-storage cases use evidence from root `npm test`. Client changes also require host `npm run build` and `npm run test:client`. Map the fixed command and its named results to the applicable criteria. Prior ad hoc test output is diagnostic evidence and cannot replace a wrapper-bound result.

Look under the Git common directory in ticket-runs/EX-1 for state.json, brief.md, phase reports and agent-logs. Session JSONL and stderr are streamed to disk with credential redaction. Limit local access and use a credential-free model environment. Redaction cannot detect every arbitrary secret. Treat the checkout, local operator and selected worker configuration as trusted. This CLI records approval by possession of the exact version and does not authenticate a separate reviewer.

Sessions time out after 30 minutes. Other commands allow 90 seconds, scans five minutes and Linear requests 25 seconds. Inspect logs and correct the cause before resume. OS locks release on exit. After a crash confirm that no orphan session is still editing the checkout. Resume reuses the recorded worktree. For an interrupted writer with matching approval, base, head and worktree, the wrapper can seal an eligible unstaged draft and open a read-only review. A completed review can be reused if its recorded draft still matches. If the wrapper rejects the draft, preserve the edits and inspect the mismatch before proceeding. Never edit state to force acceptance. If requirements change before implementation, revise.

Verification and publication compare active tickets' changed paths and check overlapping commits with Git merge-tree. Review the recorded overlaps and conflicts. Unresolved conflicts stop opted-in delivery. Before PR creation, if main advances, merge the fetched commit into the ticket branch in its own worktree. Resolve conflicts, use a scoped Conventional Commit subject with the ticket key, and resume. The wrapper accepts only clean descendant commits, checks the updated range and reruns verification and delivery. Never rewrite the branch. After publication, remote-only drift stops delivery. For an intentional branch update, disable any armed merge request and ensure the clean local ticket branch and open PR point at the same descendant commit. Resume reruns checks and refreshes the wrapper-generated PR body only if the existing evidence is intact. It never force-pushes or automatically re-arms a canceled request.

The wrapper stops on incomplete Linear pagination or unverifiable inputs.

## Implementation context and verification recovery

Use `workflow status KEY` for the current phase, dependency cycle, PR/CI status, failed stage, and next action. Use `workflow resume KEY` from an enabled checkout to continue with the assigned worktree and saved approval. The wrapper opens a fresh worker for each unfinished model stage, using the configured route. The ticket lock serializes updates and the stage ledger preserves completed work when its inputs match.

Acknowledgments and assignee display-name updates keep the existing approval. Review unfamiliar discussion through `revise` when it changes the tracked discussion snapshot. If the planner confirms the brief, criteria and plan still match and structured requirements are unchanged, the existing approval is retained. Changes to ticket requirements, assignee identity or blocking prerequisites still require review.

Workers start with the approved brief, acceptance IDs, exact approved and changed paths, and applicable tracked rule paths. The private checkpoint records inspected files, direct dependencies, symbols, decisions, affected components, blockers and resolution. It compares Git entries for those files and rules when handing off to another worker. Inspect changed inputs and any additional callers or dependencies needed to establish scope and regression risk. A worker still independently reviews the complete ticket diff in verification. Full reports and logs remain available in the ticket run directory and continue to supply publication evidence.

The wrapper selects host commands by profile, tier and committed diff. Legacy client and root npm configuration changes also trigger its build and client suite. After inputs change, reassess the full diff and use additional local checks for affected dependencies, acceptance criteria and material regression risks. See the [verification reference](verification.md) for required local and hosted evidence.

Completed host checks resume from their stage records at the same head and runner inputs. Verification may also reuse a successful transcript observation from a single committed file through `git show HEAD:path` or `git grep -n -a -F -e 'literal' HEAD -- path`. Reuse requires the same worktree, approval, runner, command and Git blob. The worker must confirm that the observation still applies to the criterion. A newer failed execution supersedes a cached success. Arbitrary runtime commands can depend on the whole tree or external state, so they have no cross-revision reuse. Host checks may rerun after an unrelated commit because their provenance is bound to the exact head.

Within one archive batch, commands share archive and dependency setup. Each command receives its own source copy and private home. Publication can reuse a successful range scan for 15 minutes while the revision, worktree, tool and configuration still match. Hosted evidence keeps its separate requirements.

Resolve the classified cause and use the named `--retry-stage` command. A named archive-permissions retry can re-probe the same runner once after a correction. Invalid plans stay retryable without replacing the prior brief. The wrapper reconciles eligible unstaged edits and a recorded staging intent in the assigned worktree. A completed review is reusable when its draft seal matches. Keep the original approval for in-scope recovery.

Workers use native CLI adapters with explicit capabilities and restricted tool settings. The runner requires its own `LINEAR_API_KEY`. Connector authentication serves intake and refinement. Checkpoint metadata records worker engine, route, tier, reserved usage units, prompt bytes, available token usage, and counts for tracker reads, fetches, archive commands, and scans. Compare the normal run, same-head retry, and updated-head resume using `status` and the private stage ledger.

## Connector recovery

After switching clients, run `crewtool.py --repo CHECKOUT intake list` to find previously approved filing intents for the repository. Use `intake status INTENT` to read the action and exact approved payload. Check Linear before any uncertain create is retried. A matching Backlog issue can be recorded with `intake receipt INTENT KEY URL Backlog`. A confirmed receipt is sufficient to resume local export. Run `intake exported INTENT` to verify the local specification against the approved text and receipt and record completion. Use `intake blocked INTENT provider|permissions|conflict` to record which condition prevents recovery.

Refinement uses `crewtool.py --repo CHECKOUT refine KEY` to retrieve a private checkpoint. Save sanitized recovery details from a private temporary JSON file using `refine KEY --checkpoint FILE`. The fields are `category` (provider, permissions, dependency, requirements or resolved), `cause`, `safeWork`, `recommendation` and `action`. The action should name the precise change or read-only check to perform before continuing refinement. The launcher reports whether the checkpoint changed. Tracker edits still require a separate request.

## Optional auto-merge

Only the full `--auto-merge` flag on the initial planning command opts in. Check the displayed choice before approval. Revisions and resumed sessions inherit it. Never pass it to approve or resume. The wrapper alone publishes the verified ticket branch after delivery and a fresh scan.

For an opted-in run, the wrapper checks repository settings, push access, protection and CI. It requests GitHub native auto-merge with the MERGE method and the verified head OID. Pending checks and required reviews remain under GitHub control. There is no direct merge fallback, administrator override or change to repository settings. If GitHub declines the request, keep the PR open for manual review. Resume rechecks eligibility but never re-arms a previously observed canceled request.

Inspect `state.json` for `auto`, `url`, `prStatus`, `ci`, `armed`, any `mergeBlocker` and the confirmed `mergeSHA`. OPEN leaves Linear In Progress. After a manual or automatic merge, run `python workflow/run.py resume EX-1` to confirm the head, target and merge SHA before Done. A failed check or head mismatch stops the wrapper. It cannot monitor or cancel a server-side request between runs. Inspect any armed request immediately on failure or drift.

## Delivery evidence

Follow the target checkout’s contribution rules. Install or refresh the managed commit hook with `python -B workflow/conventions.py --install` in checkouts that ship that script. The hook resolves Python from `PATH` or `CREWTOOL_PYTHON` and preserves custom hooks. The wrapper validates the commit range and changelog decision. The verification report includes the publication assessment. The delivery stage renders the PR summary from the verified range and sealed reports, and publication revalidates the final range and evidence. Keep the generated body intact. Put discussion in comments. A changed body or invalid title blocks resume. The wrapper cannot revoke an armed request automatically.

## CI configuration

Keep automatic merging disabled until maintainers approve the check set and verify enforcement on the target branch. For design work require document validation, link checks and secret scanning. For application work require a reproducible build, automated unit and integration tests, regression checks and secret scanning. Run checks on PRs against the current base. Use read-only CI permissions and require reviews per repository policy.

After separate approval, maintainers can enable merge commits and GitHub auto-merge, enforce branch protection including administrators, require up-to-date checks and store the exact approved check names under the Git common directory in ticket-runs/approved-ci.json. Example only

```json
{"owner/repo":{"main":["conventions","Automated tests","build","unit","integration","regression","secrets"]}}
```

Without this file or inspectable strict branch protection the PR stays open for review. Ruleset-only configurations may require manual review. GitHub can merge immediately once requirements pass. Never bypass protection. Keep the PR branch fixed once armed. If the head changes externally, inspect and disable any pending auto-merge on GitHub before proceeding.

## Local validation

Run root `npm test` for full verification in the legacy checkout. In the Crewtool plugin directory run `python -B -m unittest discover -s workflow`. The NUnit failure-propagation fixture needs the .NET 10 SDK on `PATH` and its packages in the local NuGet cache. Tests use disposable Git repositories and simulate model output, Linear, the secret scanner, pushes and GitHub operations.

## Published target recovery

Run `workflow status KEY` through the enrolled launcher and inspect the current published target commit. Use `workflow replan-on-target KEY APPROVED_VERSION TARGET_COMMIT` for either supported case.

- A clean unpublished ticket stopped during its first implementation review. The runner can fast-forward the assigned worktree to the published commit when the project contract matches.
- An unpublished verification checkpoint whose published contract only adds archive checks. First integrate the published target into the assigned ticket branch. The runner validates the original approval, ancestry, changed paths and the additive contract before reopening review.

Use the same version and target if the fast-forward is interrupted. Review and approve the resulting exact version before implementation or verification. Scope, workflow or other contract changes require the project maintainer to resolve the published contract before this automatic migration is available.

## Local package transition

Run `crewtool.py --repo CHECKOUT info` with the candidate package. It shows the current pin, candidate digest and the supported transition for that pair. Review the candidate before running the displayed `transition-package PREVIOUS CANDIDATE` command. The transition updates the package pin on the existing enrollment. For an incompatible pin, use the original pinned package and retain the checkpoint for inspection.

A native result requires a runner completion marker or an already validated structured receipt. For an interrupted older session without either, use the saved stage action from `workflow status KEY`. When a draft remains, the runner checks the saved worktree and uses read-only draft review when needed.
