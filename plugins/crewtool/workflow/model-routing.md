# Model routing for configured projects

Crewtool chooses a route for each review. The operator sets the provider order, models, reasoning effort and launch limits. The runner chooses the lowest eligible tier and tries routes in order. It does not compare live prices.

Model selection leaves the exact approval, assigned worktree, Guarded verification, archive and hosted checks, and manual merge requirements in place. Git operations, scans, delivery and publication run in code. The runner still accepts a `delivery-summary` setting for compatibility but never launches a delivery worker.

## Tier selection

| Tier | Default model via Codex with ChatGPT login | Effort | Units per launch |
| --- | --- | --- | --- |
| `lightweight` | `gpt-6-luna` | `low` | 1 |
| `standard` | `gpt-6.1-terra` | `medium` | 2 |
| `advanced` | `gpt-6.3-astra` | `high` | 4 |

All five active tasks start at Standard. A task's `minimum` can raise that floor. Setting it to Lightweight cannot lower the floor. Any sensitive path in the available plan raises the floor to Advanced, including authentication, permissions, migrations, billing, secrets and workflow controls. Other signals depend on the task.

| Task | Additional reasons to start at Advanced |
| --- | --- |
| `planning-review` | At least 8,000 description characters, 10 existing acceptance criteria or 4 incoming ticket relations |
| `implementation-review`, `draft-review`, `draft-repair` | At least 12 planned paths |
| `verification-review` | At least 12 planned paths, 10 acceptance criteria or 4 incoming ticket relations |

## Configure routes

Save JSON in `~/.crewtool/routing.json` or set `CREWTOOL_ROUTING_FILE` to an existing absolute path outside the worker checkout. Keep credentials out of the file. If the default file is absent, Crewtool uses its defaults. A missing explicitly selected file or invalid configuration stops the stage.

This example tries a local Ollama model first for Standard work. A qualifying availability failure can send the same ticket inputs to ChatGPT. Verification always starts at Advanced with Claude. Other Advanced work uses the default route. Only include providers authorized to receive the inputs, and replace model names with ones available to you.

```json
{
  "tiers": {
    "standard": [
      {"provider": "ollama", "model": "gpt-oss:20b", "effort": "medium"},
      {"provider": "chatgpt", "model": "gpt-6.1-terra", "effort": "medium"}
    ]
  },
  "tasks": {
    "verification-review": {
      "minimum": "advanced",
      "tiers": {
        "advanced": [{"engine": "claude", "provider": "claude", "model": "sonnet", "effort": "high"}]
      }
    }
  },
  "budget": {"task_attempts": 3, "escalations": 1, "ticket_units": 24}
}
```

Each tier list takes one to three distinct provider and model pairs. Supply an effort supported by the engine and model. Each model must support structured output. The optional `engine` must match the provider. A task's tier list replaces the global list for that tier. Omitted tiers inherit defaults, including legacy `CREWTOOL_CODEX_PROVIDER` and `CREWTOOL_CODEX_MODEL` overrides. The legacy provider `openai` maps to `chatgpt`. Local legacy providers require an explicit model. To keep all work local, cover Advanced as well as Standard.

## Check provider access

- **Codex** uses native `codex` or `CODEX_BIN`. For `chatgpt`, `codex login status` must succeed and explicitly report `Logged in using ChatGPT`. An API key cannot satisfy this check. For `ollama` or `lmstudio`, start the local server and install the chosen model. These routes use Codex's local provider flags and skip the subscription check.
- **Claude Code** uses native `claude` or `CLAUDE_BIN`. The adapter requires version 2.1.314 or newer and the required restricted-mode flags. Check `claude auth status --json` for `loggedIn` set to true, `authMethod` set to `claude.ai` and `apiProvider` set to `firstParty`. Claude has restricted file tools. Choose Codex when fresh shell evidence is needed.

The runner checks CLI capabilities and login before recording a launch. It filters API keys and custom endpoint overrides from worker environments. A successful login alone cannot confirm access to a particular model.

## Budgets and recovery

| Setting | Default | Allowed integers | What it limits |
| --- | --- | --- | --- |
| `task_attempts` | 3 | 0 to 6 | Launches for the same task and inputs across resumes and route changes |
| `escalations` | 1 | 0 to 2 | Reasoning upgrades for that task |
| `ticket_units` | 48 | 0 to 500 | Total units across the ticket's stages and revisions |

The runner reserves units before starting each worker. Interruptions, fallbacks and escalations consume the reservation. Older sessions without recorded units count as one each. Two Standard attempts followed by an Advanced attempt use 8 units and three launches. Units measure relative launch cost. They do not cap money, tokens or provider requests within a session. Zero attempts or ticket units pauses launches. Zero escalations disables reasoning upgrades.

- **Fallback** stays in the same tier. A recognized availability or usage failure can trigger it only before worker output or tool activity.
- **Escalation** moves up one tier when a failed review reports concrete complexity or risk evidence without another blocker. Only the final worker supplies the stage result and command evidence.

Both paths require the recorded branch and revision. A writer must start and remain clean. Preserve partial edits for draft recovery. Authentication, permissions, timeouts and test failures require diagnosis. Check `workflow status KEY` through the installed launcher, correct the reported cause, then follow the indicated recovery command. Use `workflow resume KEY --retry-stage STAGE` only for the named retry. Stage attempt limits still apply. The runner reuses completed evidence when its inputs and integrity checks match.

Only distinct blocking ticket IDs contribute to dependency risk. Related links and duplicate edges have no effect on that count. Other risk floors remain in force. The [ticket budget](usage.md#ticket-budgets) applies across every route and attempt. Inspect the saved stop before proposing more work.
