"""Native worker CLI boundaries. The runner owns all workflow transitions."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

if __package__:
    from .stages import StageFailed, tool_identity
    from .telemetry import TOKEN_FIELDS
else:
    from stages import StageFailed, tool_identity
    from telemetry import TOKEN_FIELDS


class ProviderUnavailable(StageFailed):
    """An availability failure before any worker output or tool activity."""


AVAILABILITY_ERROR = re.compile(
    r"\b(?:model_not_found|model_unavailable|unsupported_model|rate_limit_exceeded|insufficient_quota|"
    r"usage_limit_reached|server_overloaded|overloaded_error|rate_limit_error)\b|"
    r"(?:unexpected status |HTTP |API Error: )(?:429|503|529)\b|"
    r"you(?: have|.ve) hit your (?:usage )?limit|usage limit reached|rate limit reached|"
    r"model (?:is not available|is not supported when using Codex|does not exist)|"
    r"no running (?:ollama|lm studio|lmstudio) server detected|lm studio is not responding",
    re.I,
)
PROVIDER_ERROR = re.compile(r"rate.limit|usage.limit|quota|overloaded|authentication|unauthorized", re.I)


@dataclass
class Output:
    ids: list
    done: bool
    activity: bool
    result: object = None
    commands: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    errors: str = ""
    unavailable: bool = False


def events_from(text, object_pairs_hook=None):
    events = []
    complete = True
    for line in text.splitlines():
        try:
            event = json.loads(line, object_pairs_hook=object_pairs_hook)
            if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                raise ValueError("Invalid event")
            events.append(event)
        except ValueError:
            complete = False
    return events, complete


def usage_counts(usage):
    return {key: usage[key] for key in TOKEN_FIELDS
            if isinstance(usage, dict) and type(usage.get(key)) is int and usage[key] >= 0}


def probe(args, env, tree):
    try:
        return subprocess.run(args, env=env, cwd=tree, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf8", errors="replace", timeout=25)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise StageFailed("Worker CLI preflight could not run.", category="configuration") from error


STABLE_PROBES = ContextVar("stable_provider_probes", default=None)


@contextmanager
def probe_scope():
    token = STABLE_PROBES.set({})
    try:
        yield
    finally:
        STABLE_PROBES.reset(token)


def executable_probe(args, env, tree):
    cache = STABLE_PROBES.get()
    if cache is None:
        return probe(args, env, tree)
    try:
        identity = tool_identity(shutil.which(args[0], path=env.get("PATH")) or args[0])
    except OSError:
        return probe(args, env, tree)
    key = (tuple(identity), tuple(args[1:]), tuple(sorted(env.items())), tree)
    if key not in cache:
        result = probe(args, env, tree)
        if result.returncode:
            return result
        cache[key] = result
    return cache[key]


class Codex:
    name = "codex"
    environment_keys = {"CODEX_HOME"}
    shell_evidence = True
    default_models = ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.3-astra")
    efforts = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"})
    backends = frozenset({"chatgpt", "ollama", "lmstudio"})
    subscription_args = (
        "-c", 'forced_login_method="chatgpt"',
        "-c", 'model_provider="openai"',
        "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
    )

    def default_route(self, model, effort):
        override = os.getenv("CREWTOOL_CODEX_MODEL")
        backend = os.getenv("CREWTOOL_CODEX_PROVIDER", "openai")
        backend = "chatgpt" if backend == "openai" else backend
        if backend not in self.backends:
            raise ValueError("Invalid legacy Codex provider")
        if backend != "chatgpt" and not override:
            raise ValueError("Set CREWTOOL_CODEX_MODEL for the selected local provider")
        return dict(provider=backend, model=override or model, effort=effort)

    def executable(self):
        exe = os.getenv("CODEX_BIN") or shutil.which("codex")
        if os.name == "nt" and exe and not exe.lower().endswith(".exe"):
            exe = next(Path(exe).parent.glob(
                "node_modules/@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"), None)
        if not exe:
            raise StageFailed("Set CODEX_BIN to the native Codex executable.", category="configuration")
        return str(exe)

    def route_options(self, route):
        backend = self.subscription_args if route.provider == "chatgpt" else (
            "--oss", "--local-provider", route.provider,
        )
        return [*backend, "--model", route.model, "-c", f'model_reasoning_effort="{route.effort}"',
                "-c", 'service_tier="default"']

    def options(self, tree):
        args = ["-C", str(tree), "-c", 'approval_policy="never"', "-c", "mcp_servers={}"]
        if os.name == "nt":
            # Exec ignores the user config that normally selects this backend.
            args += ["-c", 'windows.sandbox="unelevated"']
        return args

    def args(self, executable, tree, writable, route, schema):
        mode = "workspace-write" if writable else "read-only"
        return [executable, "exec", "--json", "--ephemeral", "--ignore-user-config",
                "--sandbox", mode, "--no-subagents", "--disable", "multi_agent_v2",
                "-c", "sandbox_workspace_write.network_access=false", *self.options(tree),
                *self.route_options(route), "--output-schema", str(schema), "-"]

    def authenticate(self, executable, env, tree, route):
        if route.provider == "chatgpt":
            result = probe([executable, "login", "status", *self.subscription_args], env, tree)
            if result.returncode or "Logged in using ChatGPT" not in (
                    result.stdout.splitlines() + result.stderr.splitlines()):
                raise StageFailed("Codex requires a ChatGPT subscription login for this route.",
                                  category="provider", recommendation="Check codex login status")

    def preflight(self, executable, env, tree, route, probe_worktree=True):
        help_result = executable_probe([executable, "exec", "--help"], env, tree)
        flags = ("--json", "--ephemeral", "--ignore-user-config", "--sandbox", "--no-subagents",
                 "--output-schema", "--config", "--disable", "--model", "--cd")
        if route.provider != "chatgpt":
            flags += ("--oss", "--local-provider")
        require_flags(help_result, flags, self.name)
        if not probe_worktree:
            return
        result = probe([executable, "sandbox", "-P", ":read-only", *self.options(tree), "--",
                        "git", "rev-parse", "--show-toplevel"], env, tree)
        if result.returncode or not result.stdout.strip() or Path(result.stdout.strip()).resolve() != tree:
            raise StageFailed("Codex repository access preflight failed in the assigned checkout.",
                              category="permissions",
                              recommendation="Check the native Codex sandbox's read access to the assigned checkout")

    def decode(self, events, object_pairs_hook=None):
        terminal = events[-1] if events else {}
        ids = [e.get("thread_id") for e in events if e["type"] == "thread.started"]
        items = [e["item"] for e in events if e["type"] == "item.completed"
                 and isinstance(e.get("item"), dict)]
        messages = [i.get("text") for i in items if i.get("type") == "agent_message"]
        result = None
        if messages and isinstance(messages[-1], str):
            try:
                result = json.loads(messages[-1], object_pairs_hook=object_pairs_hook)
            except ValueError:
                pass
        passive = {"thread.started", "turn.started", "error", "turn.failed"}
        return Output(ids, terminal.get("type") == "turn.completed",
                      any(e["type"] not in passive for e in events),
                      result=result, commands=[i for i in items if i.get("type") == "command_execution"],
                      usage=usage_counts(terminal.get("usage")),
                      errors=" ".join(json.dumps(e) for e in events if e["type"] in ("error", "turn.failed")))


def require_flags(result, flags, name):
    missing = [flag for flag in flags if not re.search(re.escape(flag) + r"(?![\w-])", result.stdout)]
    if result.returncode or missing:
        detail = ", ".join(missing)
        raise StageFailed(f"{name} CLI lacks required invocation capabilities ({detail or 'help failed'}).",
                          category="capability")


class Claude:
    name = "claude"
    # Use the native account store. Forward no API keys or alternate endpoints.
    environment_keys = {"CLAUDE_CONFIG_DIR"}
    shell_evidence = False
    efforts = frozenset({"low", "medium", "high", "xhigh", "max"})
    backends = frozenset({"claude"})
    minimum_version = (2, 1, 314)
    flags = ("--print", "--verbose", "--json-schema", "--output-format", "--restricted", "--safe-mode",
             "--strict-mcp-config", "--mcp-config", "--disable-slash-commands", "--no-session-persistence",
             "--permission-mode", "--tools", "--model", "--effort", "--settings", "--no-chrome")

    def executable(self):
        exe = os.getenv("CLAUDE_BIN") or shutil.which("claude")
        if not exe or (os.name == "nt" and not exe.lower().endswith(".exe")):
            raise StageFailed("Set CLAUDE_BIN to the native Claude Code executable.", category="configuration")
        return exe

    def args(self, executable, tree, writable, route, schema):
        settings = {"permissions": {
            "denyInsteadOfPrompting": True,
            "blockReadsOutsideWorkingDirectories": True,
            "blockWritesOutsideWorkingDirectories": True,
            "deny": [f"{tool}({path})" for tool in ("Read", "Edit", "Write")
                     for path in ("/.git", "/.git/**")],
        }}
        return [executable, "--print", "--output-format", "stream-json", "--verbose",
                "--restricted", "--safe-mode", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--disable-slash-commands", "--no-session-persistence", "--no-chrome",
                "--settings", json.dumps(settings),
                "--permission-mode", "acceptEdits" if writable else "dontAsk",
                "--tools", "Read,Glob,Grep,Edit,Write" if writable else "Read,Glob,Grep",
                "--model", route.model, "--effort", route.effort,
                "--json-schema", schema.read_text(encoding="utf8")]

    def preflight(self, executable, env, tree, route, probe_worktree=True):
        version = executable_probe([executable, "--version"], env, tree)
        match = re.match(r"^(\d+)\.(\d+)\.(\d+)\b", version.stdout)
        if version.returncode or not match or tuple(map(int, match.groups())) < self.minimum_version:
            raise StageFailed("Claude Code 2.1.314 or newer is required for worktree file restrictions.",
                              category="capability")
        require_flags(executable_probe([executable, "--help"], env, tree), self.flags, self.name)

    def authenticate(self, executable, env, tree, route):
        result = probe([executable, "auth", "status", "--json"], env, tree)
        try:
            status = json.loads(result.stdout)
        except ValueError:
            status = None
        if (result.returncode or not isinstance(status, dict)
                or status.get("loggedIn") is not True or status.get("authMethod") != "claude.ai"
                or status.get("apiProvider") != "firstParty"):
            raise StageFailed("Claude Code requires a native Claude account login for this route.",
                              category="provider", recommendation="Check claude auth status")

    def decode(self, events, object_pairs_hook=None):
        init = [e for e in events if e["type"] == "system" and e.get("subtype") == "init"]
        results = [e for e in events if e["type"] == "result"]
        terminal = results[0] if len(results) == 1 else {}
        ids = [e.get("session_id") for e in init]
        done = (terminal.get("subtype") == "success" and terminal.get("is_error") is False
                and len(init) == 1 and ids == [terminal.get("session_id")]
                and events.index(init[0]) < events.index(terminal))
        # Unknown events might represent tool activity. Fail closed for automatic retries.
        # Even a failed result can carry work that a fallback must not replace.
        activity = terminal.get("structured_output") is not None
        unavailable = False
        for event in events:
            if event in init or event is terminal:
                continue
            if event["type"] == "rate_limit_event" and isinstance(event.get("rate_limit_info"), dict):
                unavailable |= event["rate_limit_info"].get("status") == "rejected"
                continue
            message = event.get("message")
            if (event["type"] == "assistant" and event.get("error") in ("rate_limit", "model_not_found", "overloaded")
                    and event.get("parent_tool_use_id") is None and isinstance(message, dict)
                    and isinstance(message.get("content"), list)
                    and all(isinstance(block, dict) and block.get("type") == "text" for block in message["content"])):
                unavailable = True
                continue
            activity = True
        usage = terminal.get("usage")
        if isinstance(usage, dict):
            usage = dict(usage, cached_input_tokens=usage.get("cache_read_input_tokens"))
        return Output(ids, done, activity or done, result=terminal.get("structured_output"),
                      usage=usage_counts(usage),
                      errors=json.dumps(terminal) if terminal.get("is_error") is True else "",
                      unavailable=unavailable and terminal.get("is_error") is True)


ADAPTERS = {adapter.name: adapter for adapter in (Codex(), Claude())}
BACKENDS = {backend: adapter for adapter in ADAPTERS.values() for backend in adapter.backends}


def validate_result(value, schema):
    """Validate the JSON Schema subset generated by the shared runner."""
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str, "boolean": bool}[kind]
    if type(value) is not expected or ("enum" in schema and value not in schema["enum"]):
        return False
    if kind == "object":
        properties = schema["properties"]
        return (set(schema["required"]) <= value.keys() <= properties.keys()
                and all(validate_result(item, properties[key]) for key, item in value.items()))
    if kind == "array":
        return all(validate_result(item, schema["items"]) for item in value)
    return True
