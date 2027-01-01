# Model routing

Crewtool routes each runner-owned model task independently. Status, dependency ordering, approval checks, Git operations, archive tests, scans, the default delivery report, publication and merge confirmation run in scripts. The active client handles interactive defect intake and refinement with its authenticated connector. Crewtool's router controls the native worker sessions it starts.

| Execution tier | Default ChatGPT worker | Use |
| --- | --- | --- |
| Deterministic | Script | Operations with fixed inputs and rules |
| Lightweight | `gpt-6-luna`, low effort | Optional delivery summaries based on sealed verification evidence |
| Standard | `gpt-6.1-terra`, medium effort | Planning, implementation, draft repair, draft review and verification |
| Advanced | `gpt-6.3-astra`, high effort | Complex or high-risk work with a higher reasoning requirement |

Planning through verification use Advanced for approved or proposed scope with at least 12 paths, at least 10 acceptance criteria, at least four incoming ticket relations, or a sensitive path such as authentication, authorization, permissions, migrations, billing, secrets, credentials or workflow controls. Planning also uses Advanced for ticket descriptions of 8,000 characters or more. These are deterministic signals. Use a task minimum to capture project risk the runner cannot infer from those signals. Execution tiers are independent of the human-approved verification tiers.

## Configuration

Put operator-owned JSON in `~/.crewtool/routing.json` or set `CREWTOOL_ROUTING_FILE` to an absolute path outside ticket worktrees. Keep credentials and account data out of the file. Every omitted tier keeps its default. List compatible routes within each tier in preferred order. `chatgpt`, `ollama` and `lmstudio` use the Codex engine. `claude` uses Claude Code. The optional `engine` field must agree with `provider`. Each model must support the configured effort and structured JSON output. Task overrides replace named tier lists. Complex work can route to Advanced, so configure Advanced too when intending to use Claude across planning through verification.

```json
{
  "tiers": {
    "standard": [
      {"engine": "claude", "provider": "claude", "model": "sonnet", "effort": "medium"},
      {"provider": "chatgpt", "model": "gpt-6.1-terra", "effort": "medium"},
      {"provider": "lmstudio", "model": "your-installed-local-model", "effort": "medium"}
    ]
  },
  "tasks": {
    "verification-review": {"minimum": "advanced"},
    "delivery-summary": {
      "tiers": {
        "lightweight": [{"provider": "chatgpt", "model": "gpt-6-luna", "effort": "low"}]
      }
    }
  },
  "budget": {"task_attempts": 3, "escalations": 1, "ticket_units": 48}
}
```

Worker task names are `planning-review`, `implementation-review`, `draft-review`, `draft-repair`, `verification-review` and `delivery-summary`. Add `"delivery-summary": {}` under `tasks` to enable the optional summary using the default Lightweight route. The deterministic delivery report and publication gates still run. Existing `CREWTOOL_CODEX_PROVIDER` and `CREWTOOL_CODEX_MODEL` settings supply the default routes for unconfigured tiers. A local legacy provider requires an explicit local model identifier. Task-specific tier mappings take precedence over global mappings.

Use an enrolled checkout to probe a route before relying on it. The probe uses a temporary checkout, the configured model and effort, and the structured output protocol. It validates an observed shell result for Codex or a file read for Claude. It makes one explicit worker call without opening a ticket checkpoint.

```text
python -B <installed-plugin>/crewtool.py --repo <enabled-checkout> workflow routing-check standard
python -B <installed-plugin>/crewtool.py --repo <enabled-checkout> workflow routing-check standard implementation-review 2
```

Route numbers start at one. Crewtool checks the selected CLI's invocation capabilities and account status before launching a worker. Use fallback routes that are authorized to receive the ticket inputs. The worker environment omits API keys, Linear credentials and custom endpoint overrides.

| Engine | Executable and authentication | Worktree and verification capabilities |
| --- | --- | --- |
| Codex | Native `codex` or `CODEX_BIN`. The `chatgpt` route requires ChatGPT login status and uses the default service tier. Ollama and LM Studio use the native localhost backends and need a compatible model and server. | Read-only or workspace-write sandbox. Structured results and observed shell commands. |
| Claude Code | Native `claude` or `CLAUDE_BIN`. Version 2.1.314 or newer with restricted mode and a native claude.ai account login. | Restricted file reads and worktree edits. Verification uses the committed diff and revision-bound evidence supplied by the runner. UI Only verification and checks requiring fresh shell evidence need a shell-capable route. |

Claude draft reviews also receive a tracked draft diff and read new files in the assigned worktree. If the complete diff exceeds the runner's portable review input limit, use a shell-capable route. See the [Codex CLI reference](https://developers.openai.com/codex/cli/reference), [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference), [Claude permissions](https://code.claude.com/docs/en/permissions) and [Claude structured output reference](https://code.claude.com/docs/en/headless).

## Recovery and budgets

A worker can request one higher tier for a specific complexity or risk blocker by supplying concrete evidence in its structured report. Crewtool advances one tier at a time. For a write-capable worker, escalation requires an initially clean worktree that is still clean at the recorded revision and branch. Interrupted edits go through normal draft recovery. Only the final attempt can supply the result and command evidence for the stage.

Fallback stays within the same tier. It applies to recognized model availability or usage failures before model output or tool activity. A write attempt also needs an unchanged, initially clean worktree before fallback. Authentication, timeouts, Git failures, Linear failures, test failures and permission problems use stage recovery. A route configuration change can reopen the affected failed model stage while completed evidence remains reusable at matching inputs. Use the recorded recovery command in `workflow status KEY`.

On provider changes the next worker starts a fresh session from the saved phase, approval, worktree, structured handoff and applicable evidence. The private ledger seals structured worker results against the attempt's phase and Git coordinates. It stores native session IDs alongside engine metadata for diagnostics. Earlier Codex checkpoints that explicitly depend on a transcript remain readable through the Codex adapter.

Each ticket has its own launch ledger. Lightweight, Standard and Advanced launches reserve 1, 2 and 4 units respectively before the model process starts. Reservations include interrupted attempts, fallbacks and escalations. Earlier sessions created before routing count as one unit each. A task budget counts attempts for the same stage and ticket inputs across resumes and configuration changes. A ticket budget covers all of its stages and revisions. The configurable ranges are 0–6 launches per task, 0–2 escalations per task and 0–500 units per ticket. A zero launch or ticket budget pauses model work. A zero escalation budget blocks higher-tier retries. The CLI also disables worker subagents.

Units estimate relative usage and bound launches. They do not represent currency, a provider token quota or a ceiling on tokens inside one CLI session. `workflow status KEY` reports routes, units and available provider token measurements without opening a model session.

Only distinct blocking ticket IDs contribute to dependency risk. Related links and duplicate edges have no effect on that count. Other risk floors remain in force. The [ticket budget](usage.md#ticket-budgets) applies across every route and attempt. Inspect the saved stop before proposing more work.
