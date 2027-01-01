# Crewtool

Crewtool runs Linear defect intake, ticket refinement, planning, approval, implementation, verification and PR delivery from a personal plugin. The plugin and marketplace definitions live in this repository. A target checkout keeps its own tracked rules, test commands and CI.

For a plan-only decision, use `workflow approve-only KEY VERSION TIER` and start it separately with `workflow implement KEY VERSION`. The [execution guide](plugins/crewtool/workflow/usage.md#execution-controls) covers combined approval, pause, cancellation, ticket budgets and recovery.

## Install

Clone this repository outside your project checkouts. From your shell, register the clone as a personal marketplace in each client:

    codex plugin marketplace add /absolute/path/to/crewtool
    codex plugin add crewtool@crewtool-private
    claude plugin marketplace add /absolute/path/to/crewtool

From each checkout where you want the Claude Code skills, install with local scope:

    claude plugin install crewtool@crewtool-private --scope local

Verify that Git ignores `.claude/settings.local.json`. Codex installs into your user configuration. Both clients use the wrapper's local opt-in for checkout operations. Restart open client sessions after installation.

The Codex marketplace installs the compatible release in `releases/crewtool`. The Claude marketplace and development launcher remain under `plugins/crewtool`.

## Choose a repository

Installing Crewtool does not enroll a target checkout. From any directory, inspect the checkout with `info` using the installed plugin's `crewtool.py` path or the script from your local clone.

    python -B /absolute/path/to/crewtool/plugins/crewtool/crewtool.py --repo /path/to/project info

An unenrolled checkout reports that personal opt-in is required. Review the [profiles](#profiles) before running `enable --profile <profile>`. For a configured project, publish the [project settings](plugins/crewtool/workflow/usage.md#configured-projects) first. The following example uses the default target `main`. Append `--target trunk` to the enable command for a project published on `trunk`.

    python -B /absolute/path/to/crewtool/plugins/crewtool/crewtool.py --repo /path/to/project enable --profile configured
    python -B /absolute/path/to/crewtool/plugins/crewtool/crewtool.py --repo /path/to/project workflow preflight
    python -B /absolute/path/to/crewtool/plugins/crewtool/crewtool.py --repo /path/to/project workflow preflight TEAM-123

For the first ticket, choose an existing **unstarted** workflow status on its Linear team or add one. A label with the same name does not count. Publish the exact name as the first `linearStates` entry in `.crewtool/project.json`. Omitting the list uses `Ready for AI`, `In Progress` and `Done`. To change readiness later, replace only the first entry on the published target. An enrolled checkout picks up the change at preflight without another enable.

Bare preflight shows the published ready status. Assign the ticket, move it to that status and replace `TEAM-123` with its key to validate the team mapping and ticket before planning.

Use `disable` to revoke opt-in. The allowlist lives in `~/.crewtool/repositories`, keyed to the local Git common directory. Enabling a worktree opts in its sibling worktrees too. Each entry pins the plugin files and the GitHub origin. For a Crewtool package update, use `info` to inspect the package digests and follow the [local package transition](releases/crewtool/workflow/usage.md#local-package-transition) when offered. The runner reuses ticket state under the target Git common directory.

## Profiles

- `configured` reads the test command, working directory, hosted jobs and Linear states from the published target. It uses Guarded verification and manual merge. See [configured projects](plugins/crewtool/workflow/usage.md#configured-projects) for setup, model routing and recovery.
- `legacy` is restricted to the original project and preserves its tiers and hosted evidence contract. The plugin ships the workflow and phase instructions. The project still supplies its npm scripts, CI, and project rules. One-off recovery of archived incidents requires the original private launcher. Existing checkouts can continue to use the embedded launcher during migration.
- `guarded-npm` can be enabled for another GitHub checkout. Workflow use requires a published `origin/main`, a root `npm test` script, the Linear states Ready for AI, In Progress and Done, and `.github/workflows/conventions.yml`. The pull request workflow must use the run title `PR <number> at <base SHA>..<head SHA>` and report jobs named `conventions` and `Automated tests`. Keep the workflow on a trusted main branch, run commit checks and npm test, and require both checks before manually creating a merge commit. The exact reviewed base and head must be the merge parents. This profile uses Guarded and manual merge. Review changes to hosted CI separately from these ticket runs. Repositories with different test or hosted evidence contracts need a profile for those contracts.

## Generate an execution roster

Use `$generate-roster` in Codex or `/crewtool:generate-roster` in Claude Code. With Python 3.10+ and `LINEAR_API_KEY` in the host environment, preview dependency waves from any directory. An explicit project UUID, slug ID or custom identifier needs no Git checkout, enrollment or published revision.

    python -B /absolute/path/to/crewtool/plugins/crewtool/crewtool.py generate-roster --project IDENTIFIER --dry-run

Choose a single-team project. If the team has several unstarted states, supply the exact name with `--ready-state "Todo"`. Omit `--dry-run` to synchronize the dedicated Linear issue. Use `--next` for ready Wave 1 tickets or `--diff` for changes since the last sync.

To use a published default, run `crewtool.py --repo /path/to/project generate-roster` in the installed package. This requires an enabled configured checkout with `linearProject` and the published target available locally. See [roster setup and limitations](plugins/crewtool/workflow/usage.md#execution-rosters).

## Run a ticket

The authenticated Linear connector can look up tickets, dependencies, duplicates and team statuses without Git. Source investigation, repository export, checkpoint recovery and ticket workflows require an enabled checkout.

- `report-issue` investigates a defect, checks for duplicates and requests approval of an exact Backlog draft before filing and exporting it.
- `project-refine` reviews an existing Linear ticket read-only and maps proposed acceptance criteria to evidence before planning.
- `project-plan` prepares a versioned brief and `project-implement` continues an existing checkpoint.

In Claude Code use the `/crewtool:` prefix for each skill. In Codex select the skills from the Crewtool plugin. Defect intake and ticket refinement use the active client's authenticated Linear connector. Planning and implementation use the same native Codex CLI worker, preserving the wrapper's restricted sandbox and authenticated command evidence. Keep Git, GitHub CLI, Python, Node/npm, Codex CLI and gitleaks available locally. Set `LINEAR_API_KEY` in the host environment. The application profile also needs its project SDKs.

The workflow still requires a human to approve the precise brief version and tier. Publication writes the normal PR and Linear evidence visible to collaborators. Plugin code, credentials and private registration stay out of the target Git history. Any launcher copies already committed to target history remain available there.

## Instruction ownership audit

[AGENTS.md](AGENTS.md) governs work in this repository. An enrolled checkout supplies its own rules and conventions. Its published configured contract selects the command, directory, jobs and changelog. For example, a project can specify `NEWS.md`. Crewtool's own project configuration specifies no changelog. The runner still enforces the approved paths, ticket key, tier and delivery checks.

| Owner | Decision |
| --- | --- |
| Operator skills | Keep read-only refinement, named-ticket planning, exact-version human approval and recovery actions at the entry points. A revised brief can reuse a recorded eligible tier when offered. Removed worker evidence formatting from the implementation skill. |
| Phase instructions | Keep shared constraints and selected sections in each package's `workflow/worker.md`. Development renders delivery directly, so its unused delivery prompt was removed. The Codex release retains the optional summary and separates configured archive receipts from npm and rewritten-history evidence. |
| Runner and policy | Validate version, tier, scope, evidence for every acceptance ID and the reviewed revision. Configured delivery requires Guarded verification, a successful scan, required hosted jobs and confirmed manual merge. Worker reports cannot waive those gates. |
| References and compatibility | Keep procedures in `workflow/usage.md` and linked guides. Packaged npm workers use phase sections. The native legacy reader takes the skill and verification tier excerpt from the pinned base and stops before hosted authorization procedures. |

Without a profile, `plugins/crewtool` combines packaged sections with the pinned legacy instructions. `releases/crewtool` prefers the pinned worker. If it is missing, the release combines packaged sections with the pinned legacy instructions. If only the publication assessment is missing, verification takes just that section from the package, including during rewritten-history review. Fully pinned reviews retain the integrated runner's native profile and prompt digest. Recovery also recognizes matching older receipts that omitted both fields. The optional release delivery summary always uses packaged text.

Both launchers pin skills, worker text and references. Even a guide edit can require a reviewed `transition-package`. For an unchanged ticket, base, producer and environment, recovery can reuse a completed review after edits to unused sections or references. Changing selected packaged text requires fresh work. Historical planning receipts require a recognized producer and matching guidance where the package contributes text. Recovery checks the stored result digest. Non-worker gates keep separate inputs.

Before staging a saved development draft, the runner checks the sealed files, the review result and the original worker inputs. A repair records its input seal separately from the repaired files. If the inputs no longer match, the runner preserves the files for read-only draft review. Changed files or damaged review evidence block reuse.

The archive runs `plugins/crewtool/workflow/test_run.py`, including isolated discovery of `releases/crewtool/workflow/test_worker_instructions.py`. The regressions exercise completed planning, revision, implementation, draft review, repair and verification stages, including interrupted draft resumes, both pinned receipt layouts, changed environments and damaged evidence. The stage and launcher checks cover recovery integrity and package transitions. Consult `Crewtool tests` and `Crewtool Codex package tests` for hosted results on the reviewed revision. Mocks and disposable repositories cannot establish live model behavior or a real enrolled checkout transition.

## Development

    cd plugins/crewtool
    python -B -m unittest discover -s workflow
    cd ../..
    python -B -m unittest discover -s tests
    claude plugin validate .

The workflow tests use disposable Git repositories and mocked external services.
