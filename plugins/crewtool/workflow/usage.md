# Ticket workflow

Publish the approved workflow and skills on origin/main before use. Sessions read skills from the pinned Git baseline. Start from the repository root, even with unrelated local changes. The runner fetches main, creates a sibling checkout at `<repo>-worktrees/KEY-123` on `feature/KEY-123` and runs every phase there. It never switches the primary checkout or removes a worktree. Existing paths and branches without an owning checkpoint require inspection. Locks cover all worktrees sharing a Git common directory. Separate clones need external coordination.

Install Python 3.10+, Git, Codex CLI with a native executable (set CODEX_BIN if needed), GitHub CLI and Gitleaks with the git subcommand. Authenticate Codex and gh. Use a trusted GitHub origin, standard HTTPS or SSH, and supply LINEAR_API_KEY from a secret manager in the wrapper environment. It needs issue read access and permission to update issue status. The wrapper uses Linear GraphQL directly. Keep credentials out of prompts, files and command arguments.

## Human controls

The slash command belongs to this wrapper. From Bash, use `./linear-plan.sh /project-plan EX-1 EX-2` or run the Python entry point directly. Native Codex skills are $project-plan and $project-implement. Run from the worktree root. Choose one entry command.

Run `python -B workflow/run.py preflight` from the published launcher checkout to check it without reading or changing ticket checkpoints. Every ticket command except local `status` runs this check before dispatch. It fetches `origin/main` and compares the committed and working copies of the workflow, launcher, repository instructions, workflow jobs and ticket skills. Unrelated files may differ. If the check fails, use a clean launcher checkout at the reported published commit and repeat the same command. Older copies of the wrapper cannot enforce this check, so use the published checkout as the entry point even when another worktree has ticket state.

```text
python workflow/run.py /project-plan EX-1
python workflow/run.py /project-plan EX-1 EX-2 EX-3 --parallel 2
python workflow/run.py /project-plan EX-4 EX-5 --auto-merge
```

Use `/project-plan <TICKET> [<TICKET> ...] [--parallel N] [--auto-merge]`. The limit defaults to two workers per invocation. Repeated IDs run once. Repeating the command refreshes queued tickets with their original merge mode. Repeated planning displays the existing review or approval without starting another session. Each assigned Ready for AI ticket is evaluated separately. Failures return a nonzero batch exit after other workers finish.

Every new or queued planning request reads Linear and fetches origin/main, including requests that remain blocked. If Linear already shows Done while a local run is awaiting merge confirmation, planning a dependent or resuming the parent checks the original approval, ticket inputs, worktree, PR evidence, verified head, branch, main target and merge ancestry. A match updates the local checkpoint without writing to Linear or GitHub. Conflicting evidence stops reconciliation.

Incoming Linear blocks relations queue a ticket without creating its checkout. Each prerequisite needs completed Linear status and a confirmed merge into main. For prerequisites outside this checkout's records, the runner looks for one merged same-repository PR from feature/KEY. Missing evidence, failed prerequisites and cycles leave tickets waiting. Correct the upstream issue and resume. Confirming a merge through the wrapper automatically rechecks queued dependents, fetches main and verifies merge ancestry before creating their worktrees. Resume a waiting ticket after an external merge.

Review the printed brief, cited specifications, additional dependencies and blockers. The human selects a tier for the full printed version. The selection approves operations within that tier and starts execution. Use revision for changed requirements, scope, criteria, or material evidence. Rejection ends the run.

```text
python workflow/run.py revise EX-1 "Clarify the missing input case"
python workflow/run.py approve EX-1 FULL_VERSION guarded
python workflow/run.py reject EX-1
python workflow/run.py resume EX-1
```

Approval launches implementation, verification and delivery in separate sessions. The wrapper keeps Ready for AI through review. After approval it rechecks the brief, assignment, status and blocking issues, then confirms In Progress before starting implementation. It records Done only after confirming a matching GitHub merge. Configure these exact Linear state names. A pending transition is saved before each update so resume can reconcile a lost response. It refuses external status changes except for verified completion described above. Run resume after CI updates or merge. There is no background watcher. Manual review is the default.

The version covers the ticket, merge mode, revision number, brief text and acceptance IDs. Verification must supply an actual result and a successful recorded command for each ID. Review the report against the transcript for test relevance and completeness. Read-only verification stops if required tests cannot run under sandbox restrictions.

## Verification tiers

Each plan displays the ticket, full version, recommendation, rationale, planned paths and comparison.

| Selection | Local | Hosted |
| --- | --- | --- |
| `guarded` | Root `npm test` | Root `npm test` |
| `guided` | Root `npm test` and applicable mapped checks | Full suite unless authorized |
| `ui-only` | Explicit rendering and interaction commands with observable results | Full suite unless authorized |

Use Guarded for logic, mixed or uncertain impact. WEE-18, hosted requirements and control changes require Guarded. Guided requires locally provable acceptance. UI Only requires a human assessment of cosmetic intent and a full diff limited to simple literal CSS colors or static display labels and associated changelog evidence. Changes to events, state, validation, accessibility behavior, tests, workflow, configuration or executable code disqualify it. Use Guarded when the conservative classifier cannot establish eligibility. Retain applicable builds, integration, regression, data safeguards, conventions, changelog and secret checks. Never count an omission as a required test.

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

### WEE-35 launcher draft

First publish WEE-36 separately through manual review. Require the corrective commit after `fe7c6fba3d1f00bc0d7c0e2db1962f9781952f1a` and verify the complete range with `python -B workflow/conventions.py --range origin/main HEAD`. Check scoped ticket subjects, matching PR title, Unreleased entry, redacted scan and current **conventions** and **Automated tests** results. Preserve the commits with a merge commit. Only after WEE-36 reaches `origin/main`, run `python -B workflow/run.py preflight` in the published checkout.

The sole implementation-phase exception is the unpublished manual `feature/WEE-35` checkpoint. Inspect the saved brief, ordered criteria, original approval and timestamp, implementation report and draft identity. Obtain explicit human attestation of prior Guarded approval for that exact version. Substitute the full saved digest for `FULL_VERSION` and run these commands in order, stopping on any failure.

```text
python -B workflow/run.py attest-guarded WEE-35 FULL_VERSION
python -B workflow/run.py resume WEE-35
```

Admission requires live Linear inputs and approved paths matching the original implementation at `8ab78636f422700b6d758bf718e83ec7aee76da4`. The wrapper checks the successful implementation report and digest, the recorded verification failure and the final blocked implementation transcript for the executable staging failure. The legacy state has `blocked` and `verificationFailures` and lacks `pendingDraft`. The recorded final log identifies exactly one `implementation-<session id>.zip`. Its only entries must be the original state as `checkpoint.json` and the exact unstaged bytes of `tests/Launcher/start.test.mjs`. Stop on missing or inconsistent evidence, partial tier metadata, publication or unrelated edits. Preserve the archive and logs for investigation. The wrapper seals the authenticated draft, backs up state and reports and records a separate current attestation while retaining the original approval and timestamp.

The wrapper compares the complete historical verification and blocked implementation reports against their pinned SHA-256 digests after normalizing CRLF to LF. The verification report identifies the `100644` modes and the implementation report records the staging restriction and required `100755` correction. Preserve any mismatched reports for review. Never rewrite evidence to pass admission.

Resume obtains a read-only review and stages the reviewed test and two 100755 entries using the original launcher blobs in one index update. This supports Windows Git with `core.filemode=false`. Keep the worktree, index and checkpoint intact after interruption. Inspect the reported mismatch before retrying. Resume reconciles a matching staged tree or completed child commit. Use `python -B workflow/run.py resume WEE-35 --retry-stage STAGE` only for the named retryable failure after correcting its cause. Never recreate the commit or edit saved evidence by hand.

Wait for the wrapper to commit the repair directly on its original parent. When it requests a base update, use the reported SHA in the WEE-35 worktree.

```text
git merge --no-ff <FETCHED_MAIN_SHA> -m "chore(workflow): integrate current main (WEE-35)"
```

Resolve conflicts only within approved scope and finish the merge with the same subject. Preserve both ticket commits, the authenticated test and both executable launcher blobs. Stop if that is impossible. Once the merge is clean, return to the published wrapper checkout and run `python -B workflow/run.py resume WEE-35`. After interruption inspect the parents and resume an existing merge commit without repeating it. The wrapper refreshes base and head and invalidates stale verification.

Require fresh archive results at the same revision for `npm test`, `npm run build`, `npm run test:client` and AC2's `node --test tests/Launcher/start.test.mjs`, even without client changes or a launcher npm script. The launcher archive stage checks both Git entries and source ZIP contents and executable modes. Record unavailable native Windows, macOS and Linux launches explicitly. Simulated mode checks establish packaging only. Require criterion evidence, commit and changelog checks, redacted scan and delivery review before opening the separate launcher PR. Require current hosted Guarded success, manual review and a merge commit.

## When main advanced before a manual merge

A passing PR run still describes its original base and head. If another merge landed first, the actual first parent differs. Never change the saved base or approval to force a match. Open PRs and wrapper-driven transitions to Done still require exact original revision evidence.

For a manually merged Guarded ticket already marked Done externally, use `python -B workflow/run.py resume KEY` from a checkout of the published wrapper. The wrapper checks the original approval, live ticket, PR body and latest matching PR jobs as usual. It also verifies the actual merge on main, both ordered parents, the original merge base and a clean recomputed tree. Conflicts, manual resolution edits and missing evidence stop reconciliation.

The Merge evidence workflow runs on pushes to main. It checks out the exact event SHA, checks conventions against its first parent and runs root `npm test` without exceptions. A PR introducing or updating this workflow also tests the exact main base SHA so the initial deployment can cover the preceding merge. That run is usable only after its source commit reaches main. Keep the reviewed Git blob ID in `MERGE_WORKFLOW_BLOB` synchronized with workflow changes. The wrapper checks the newest matching run among the last 100, its source, pinned workflow, single job and both successful steps. Missing or ambiguous evidence requires inspection. Never substitute a local run or a different revision.

Successful recovery records the separate run URL, merge SHA, actual first parent and workflow source in `mergeEvidence` while preserving the original approval and verification. It reconciles the local checkpoint without writing to Linear or GitHub. Resume can wake waiting dependents under the normal scheduling rules.

### Historical replay for WEE-28 and PR #37

The repository maintainer independently reviewed the WEE-34 integrity diff from `2363aa290ededd0d9a65459c894de3567e4bbd6a` through `8842bea311f2cfa8d5245c5584630167e6c03669` (diff SHA-256 `582985d169be4f303fb547bfa8a5249a55944a9e64ce626164a6f4fce0180df2`). In the WEE-34 review conversation the maintainer stated, ?I independently reviewed these exact WEE-34 artifacts and approve publication.? The review covered these executable inputs:

- Replay workflow blob `c366ecdaab6ce55844d605b746e04d2cfe63b873`.
- Replay helper blob `a21497542ba4d79cd785a14e45502f6a7b2c0ad2`.
- Wrapper validator blob `0d3474f8a652203957f5460477ec399aaf99bfce` and simulator test blob `68f2d16630a33e9d004928b1c995c8a421c06a38`.
- Exact historical simulator insertion SHA-256 `e5ec62c99fda5a4b6c67d4cac2df162aa2cdec02cda8ef6f871a726f9bf3e4b9`.

The documentation commit that records this attestation changes none of those inputs.

This one recovery applies only to manual Guarded delivery in `jdbsevilla30/applicant-reporting`. WEE-28 must already be Done in Linear with the original approval, verified head, PR evidence and a local publish or recoverable closing checkpoint. Keep the failed PR run `50382080258` and main run `50382444260` available, including their first-attempt job logs. Do not rerun them. The wrapper needs GitHub Actions read access and stores conclusions, URLs, attempts and evidence digests separately in `recovery37`. The PR check remains failed in `ci`.

1. Before publication, require independent human review of the dedicated workflow, helper, validator and simulator insertion. Compare both Git blob IDs in `REPLAY_PINS` with the reviewed files. From the historical head, independently verify the original and corrected simulator blobs and SHA-256 of the single inserted line against `ORIGINAL`, `CORRECTED` and `PATCH`. Check that both revisions have the pinned tree, ordered parents and unchanged test commands and assertions. Stop on any discrepancy. WEE-34 needs its own successful Guarded archive, Ubuntu checks and manual merge.
2. After publication, dispatch **Historical PR 37** on main without inputs. The read-only Ubuntu job checks out separate workspaces, reproduces the missing Codex failure and runs conventions and full root `npm test` at both corrected revisions. Expect unchanged NUnit totals, 77 Python tests and only the existing Windows ACL skip. Retain the replay log with its structured record. Only the latest main dispatch and current attempt qualify. Missing logs, unexpected output, stale pins, duplicate jobs or any additional failure stop recovery. Never substitute a local result or an older success.
3. From the published wrapper run `python -B workflow/run.py resume WEE-28`. Confirm local done at `e74753f40b9323887f9510096e41c81217c8d0f3` with both original failures and separate successful replay evidence. Reconciliation reads Linear without changing it. For this replay only, a single incoming `related` link to completed WEE-34 is permitted if the rest of the live inputs match the stored fingerprint exactly. The link is recorded in `recovery37.linearRelatedIssue`. The wrapper rechecks the same live snapshot before saving recovery. Any other input change or unavailable evidence requires a separately reviewed decision. Never edit checkpoints.
4. Resume can wake queued dependents. Refresh with `python -B workflow/run.py /project-plan WEE-30` and inspect status. Preserve the original merge mode and all Linear relations. Confirm WEE-28 clears only after verified completion, WEE-29 remains waiting while incomplete, and planning starts only with both merges on fetched main. Record these live outcomes separately from WEE-34 regression results.

## Checkpoints and recovery

### One-time WEE-34 correction

[PR #38](https://github.com/jdbsevilla30/applicant-reporting/pull/38) supplied the admission command and queue simulator fix. The repository maintainer independently reviewed and approved exact head `18aa9b8eb65dbbd9403cd9f73a56c805a479e5c0`, as attested in the WEE-34 review conversation. GitHub records the manual merge at `2363aa290ededd0d9a65459c894de3567e4bbd6a`. Both commits have the same tree.

- Local root `npm test` passed 254 NUnit and 80 Python tests on the PR head.
- Ubuntu [conventions job 155485410443](https://github.com/jdbsevilla30/applicant-reporting/actions/runs/50395823316/job/155485410443) and [Automated tests job 155485410242](https://github.com/jdbsevilla30/applicant-reporting/actions/runs/50395823316/job/155485410242) succeeded on the same head. The test log shows 254 NUnit passes and 80 Python tests run with one platform skip.
- [Merge evidence job 155486564313](https://github.com/jdbsevilla30/applicant-reporting/actions/runs/50396157784/job/155486564313) succeeded on the exact published merge. Its conventions step passed. The test log shows 254 NUnit passes and 80 Python tests run with one platform skip.

The authenticated host captured the following GitHub records for the credential-free review. The command `gh pr view 38 --repo jdbsevilla30/applicant-reporting --json state,headRefOid,baseRefName,mergeCommit,mergedAt` returned `MERGED` into `main` at 2026-12-18 21:53:24 UTC, with the head and merge above. For each job, `gh run view RUN_ID --repo jdbsevilla30/applicant-reporting --json databaseId,headSha,conclusion,status,jobs` returned `completed` and `success` for both the run and job. Job logs were read with `gh run view --repo jdbsevilla30/applicant-reporting --job JOB_ID --log`.

- Run `50395823316`, job `155485410242`, revision `18aa9b8eb65dbbd9403cd9f73a56c805a479e5c0`. Successful observed steps `Run NUnit then Python`. Retrieved log SHA-256 `c9fd20d02c278db5c4cdc4dd33949ebeb45eeba46229af3f3ce612a2b0908e03`.
  `Passed!  - Failed:     0, Passed:   254, Skipped:     0, Total:   254, Duration: 56 s - Reporting.Tests.dll (net10.0)` ? `Ran 80 tests in 22.713s` ? `OK (skipped=1)`
- Run `50395823316`, job `155485410443`, revision `18aa9b8eb65dbbd9403cd9f73a56c805a479e5c0`. Successful observed steps `Validate PR title and every introduced commit`. Retrieved log SHA-256 `98fe0500448a2570267e5ae54fdc27b89ff46c1bb1785d752a0dd9380442da51`.
- Run `50396157784`, job `155486564313`, revision `2363aa290ededd0d9a65459c894de3567e4bbd6a`. Successful observed steps `Verify revision and conventions`, `Run merged suite`. Retrieved log SHA-256 `20316d89100d8c9dbe90fe18c80330e84eaa9e5376b0bc95d81cdbf79f0b5b94`.
  `Passed!  - Failed:     0, Passed:   254, Skipped:     0, Total:   254, Duration: 1 m 17 s - Reporting.Tests.dll (net10.0)` ? `Ran 80 tests in 29.977s` ? `OK (skipped=1)`

The maintainer's separate review attestation for the pinned PR head was ?I independently reviewed and approve PR #38 at that commit.? The hosted job records above corroborate execution and the separate attestation records the human review.

The deployment supplies the WEE-34 admission prerequisite and the queue-fix evidence for AC1. The final WEE-34 revision still requires its own full Guarded checks.

Use this procedure only after this change reaches main through a reviewed merge. Independently review the WEE-34 correction against preserved commit `48cd17e6d8c83fbaa51d263cdd661d592ba4a46f`. The exact reviewed correction tree is `a26c31daaa116e3656a1086bf6ac290cd832152a`. On the assigned clean branch, apply the reviewed patch and create one Conventional Commit scoped to WEE-34, with the preserved commit as its sole parent. Merge freshly fetched `origin/main` with a merge commit. If the merge conflicts, stop. The admission command only accepts the clean tree Git computes with those parents.

From the published wrapper, run `python -B workflow/run.py admit-wee34 WEE-34 570f87fddcedc2762b197b3891db180192adc9ded6b0dfe78bd63954cf1f81ea`. This checks the historical approval and saved review, the exact tree and ancestry, current ticket inputs, commit conventions and the ordinary Guarded path policy. It records the admitted head and clears that review's repair blocker. It does not approve, verify, push, or update Linear. Approve the same reviewed version with Guarded to run normal verification on the admitted head. Require hosted success and manual merge review. A mismatched version, ticket, tree, branch, published launcher or final scope stops admission.


After resolving a gate failure, use resume in any session sharing the Git common directory. Repeating approve with the exact recorded version also resumes the saved phase. A different version stops. Recovery uses the recorded approval.

`python -B workflow/run.py status EX-1` displays the saved phase, draft state and stage attempts locally. `state.json` records the archive suite, applicable client checks, model reviews, commit checks and scans as separate stages. Each completed stage is reused when its relevant inputs match. The host archive is bound to the committed head, command, toolchain and runner. Revised acceptance mapping and failed scans or publication gates can reuse successful archive output. Stored results are digest checked. Resume continues at the first unfinished stage. A saved unstaged implementation is verified against its recorded bytes and reviewed in a read-only session before committing. The workflow does not rerun implementation to recover that draft.

| Where the run stopped | What resume does |
| --- | --- |
| After the archive tests, before verification review completed | Reuse the saved test output and resume verification review. |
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

### Correcting an approved implementation

Use the published runner from the repository root. If an unpublished ticket already has an implementation and its current approved brief requires a correction, use the full version shown for that ticket.

```text
python -B workflow/run.py rework EX-1 FULL_VERSION
```

This also applies when a revised approval goes straight to verification because a prior implementation exists. Use the named stage retry for a corrected transient failure, or ordinary resume after a clean descendant commit. Changed requirements require approval of the revised brief.

- A clean checkout allows one explicit rework session for the current approval. If a correction fails again, inspect the cause and prepare changed files in the assigned checkout. With existing edits, first inspect the ticket diff. The wrapper only accepts unstaged modifications to approved tracked files and starts a read-only review of that draft. It rejects staged, untracked, deleted or out-of-scope files and checks the reviewed contents again before committing.
- If a saved unstaged implementation still needs code changes after read-only review, `rework` can repair that exact sealed draft under the existing approval. The wrapper checks its recorded bytes before starting the edit session and seals the result again. Use this path for code defects, not for sandbox or host failures.
- Rework validates the existing approval, decision, branch, head, live ticket and previous implementation. It preserves the prior commit and records the previous report digest and blocker in reworkHistory. The wrapper invalidates old verification, checks the full updated range and requires fresh verification and delivery. A scope change still stops publication.
- If main advanced, the existing base-update checkpoint applies after committing the correction. Merge the requested main commit in the ticket worktree and resume. Never change the checkpoint manually. When Git lacks an identity, the wrapper uses Codex attribution only for that commit.

### Windows verification

Before each model session the wrapper runs a read-only sandbox probe for a tracked skill, Git access and the assigned repository root. The Windows child uses the unelevated sandbox explicitly. Only an implementation session creating edits receives workspace write access. If the probe fails, check the native Codex executable, Git and the reported checkout path. Resume after restoring access.

Windows workspace-write uses a restricted token. The app deliberately creates protected directories with an ACL granting access only to the current user. The restricted process can create and inspect the directory but cannot write a child file through that ACL. Keep the ACL intact and run private-storage tests in the wrapper's credential-filtered host archive. The archive uses the normal runner account, an isolated temporary directory and fixed commands on the exact reviewed commit. No model session gets host access.

Run `./linear-plan.sh --check-storage` from Git Bash or `python -B -c "from workflow.stages import check_private_storage; print(check_private_storage())"` from PowerShell for an isolated probe. The probe creates, writes, reads and deletes a file under the same current-user-only ACL. The wrapper runs the probe in the archive's environment before npm. A failure stops before the suite. Set `TEMP` and `TMP` to a writable, private NTFS directory outside Git checkouts and web roots, then rerun the probe.

Archive verification disables compiler sharing and MSBuild node reuse so temporary analyzer files can be released. It requests named NUnit output, retains up to 250 earlier test observations alongside the final 25 lines and hashes the complete output. Application and private-storage cases use evidence from root `npm test`. Client changes also require host `npm run build` and `npm run test:client`. Map the fixed command and its named results to the applicable criteria. Prior ad hoc test output is diagnostic evidence and cannot replace a wrapper-bound result.

#### WEE-28 incident and recovery

WEE-28's implementation child used `--sandbox workspace-write` with `windows.sandbox="unelevated"`. The targeted Windows probe confirmed that the child token was restricted. It created the protected directory and read back its ACL. The first write beneath that ACL failed with `UnauthorizedAccessException`. The same create, write, read and delete probe passed under the normal Windows runner account. The workflow now sends application tests that use protected storage to the committed host archive and keeps the implementation and review sessions sandboxed.

All 251 .NET tests previously passed on the host against the uncommitted WEE-28 draft. That run is diagnostic because it was outside the wrapper and had no committed head. The draft and its approval were preserved, and the original draft seal was verified byte for byte. The 251-test run was not repeated while developing the recovery fix. The fix at `93950f3` passed the host ACL probe, 29 isolated workflow tests, the commit convention check and the secret scan. The live WEE-28 workflow stayed paused.

Once the workflow fix is merged to `main`, use the published checkout to inspect `status WEE-28` and run `python -B workflow/run.py resume WEE-28`. Recovery starts with read-only review of the saved draft. Guarded verification requires a wrapper-bound archive on the reviewed commit. If a later step stops, the archive record is reused while its inputs match.


Look under the Git common directory in ticket-runs/EX-1 for state.json, brief.md, phase reports and agent-logs. Session JSONL and stderr are streamed to disk with credential redaction. Limit local access and use a credential-free model environment. Redaction cannot detect every arbitrary secret. Treat the checkout, local operator and Codex configuration as trusted. This CLI records approval by possession of the exact version and does not authenticate a separate reviewer.

Sessions time out after 30 minutes. Other commands allow 90 seconds, scans five minutes and Linear requests 25 seconds. Inspect logs and correct the cause before resume. OS locks release on exit. After a crash confirm that no orphan session is still editing the checkout. Resume reuses the recorded worktree. Preserve any unsealed partial edits separately and restore a clean checkpoint before retrying an interrupted implementation. Never edit state to force acceptance. If requirements change before implementation, revise.

Verification and publication compare active tickets' changed paths and check overlapping commits with Git merge-tree. Review the recorded overlaps and conflicts. Unresolved conflicts stop opted-in delivery. Before PR creation, if main advances, merge the fetched commit into the ticket branch in its own worktree. Resolve conflicts, use a scoped Conventional Commit subject with the ticket key, and resume. The wrapper accepts only clean descendant commits, checks the updated range and reruns verification and delivery. Never rewrite the branch. After publication, remote-only drift stops delivery. For an intentional branch update, disable any armed merge request and ensure the clean local ticket branch and open PR point at the same descendant commit. Resume reruns checks and refreshes the wrapper-generated PR body only if the existing evidence is intact. It never force-pushes or automatically re-arms a canceled request.

The wrapper stops on incomplete Linear pagination or unverifiable inputs.

## Optional auto-merge

Only the full `--auto-merge` flag on the initial planning command opts in. Check the displayed choice before approval. Revisions and resumed sessions inherit it. Never pass it to approve or resume. The wrapper alone publishes the verified ticket branch after delivery and a fresh scan.

For an opted-in run, the wrapper checks repository settings, push access, protection and CI. It requests GitHub native auto-merge with the MERGE method and the verified head OID. Pending checks and required reviews remain under GitHub control. There is no direct merge fallback, administrator override or change to repository settings. If GitHub declines the request, keep the PR open for manual review. Resume rechecks eligibility but never re-arms a previously observed canceled request.

Inspect `state.json` for `auto`, `url`, `prStatus`, `ci`, `armed`, any `mergeBlocker` and the confirmed `mergeSHA`. OPEN leaves Linear In Progress. After a manual or automatic merge, run `python workflow/run.py resume EX-1` to confirm the head, target and merge SHA before Done. A failed check or head mismatch stops the wrapper. It cannot monitor or cancel a server-side request between runs. Inspect any armed request immediately on failure or drift.

## Delivery evidence

Follow [the contribution rules](../CONTRIBUTING.md). The implementation report supplies one Commit line. Verification records one Changelog line and validates the entire range. Delivery rechecks both and publishes the reviewed summary, ticket, approved brief, command results, scan and changelog decision. Keep the generated body intact. Put discussion in comments. A changed body or invalid title blocks resume. The wrapper cannot revoke an armed request automatically.

## CI configuration

Keep automatic merging disabled until maintainers approve the check set and verify enforcement on the target branch. For design work require document validation, link checks and secret scanning. For application work require a reproducible build, automated unit and integration tests, regression checks and secret scanning. Run checks on PRs against the current base. Use read-only CI permissions and require reviews per repository policy.

After separate approval, maintainers can enable merge commits and GitHub auto-merge, enforce branch protection including administrators, require up-to-date checks and store the exact approved check names under the Git common directory in ticket-runs/approved-ci.json. Example only

```json
{"owner/repo":{"main":["conventions","Automated tests","build","unit","integration","regression","secrets"]}}
```

Without this file or inspectable strict branch protection the PR stays open for review. Ruleset-only configurations may require manual review. GitHub can merge immediately once requirements pass. Never bypass protection. Keep the PR branch fixed once armed. If the head changes externally, inspect and disable any pending auto-merge on GitHub before proceeding.

## Local validation

Run root `npm test` for full verification. For the Python portion alone use `python -B -m unittest discover -s workflow`. Tests use disposable Git repositories and simulate model output, Linear, the secret scanner, pushes and GitHub operations. They do not exercise live credentials or merge any remote changes.
