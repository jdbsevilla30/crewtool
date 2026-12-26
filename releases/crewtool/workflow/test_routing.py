"""Routing regressions using the real launcher arguments and fixture transcripts."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import run
import providers
import routing
import stages


class Routing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.config = self.folder / "routing.json"
        self.config.write_text("{}", encoding="utf8")
        env = {key: value for key, value in os.environ.items() if not key.startswith("CREWTOOL_")}
        env["CREWTOOL_ROUTING_FILE"] = str(self.config)
        env["OPENAI_API_KEY"] = "fixture-api-key"
        env["CODEX_OSS_BASE_URL"] = "https://example.invalid"
        config_env = patch.dict(os.environ, env, clear=True)
        config_env.start()
        self.addCleanup(config_env.stop)
        self.state = dict(phase="verification", base="base", head="head", approval="approved",
                          sessions=[], branch="fixture")
        self.schema = self.folder / "output.json"
        self.schema.write_text(json.dumps(dict(type="object", required=["ok", "report", "paths"],
            properties=dict(ok={"type": "boolean"}, report={"type": "string"}, escalation={"type": "string"},
                            paths={"type": "array", "items": {"type": "string"}},
                            checks={"type": "array", "items": {"type": "object", "required": ["id", "result"],
                                    "properties": {"id": {"type": "string"}, "result": {"type": "string"}}}}))),
            encoding="utf8")
        self.sequence = []
        self.events = []
        adapter = providers.ADAPTERS["codex"]
        for target, name, replacement in (
            (adapter, "executable", lambda: "fixture-codex"),
            (adapter, "authenticate", lambda *args: None),
            (adapter, "preflight", lambda *args: None),
            (run, "head", lambda: self.state["head"]),
            (run, "git", lambda *args: self.state["branch"]),
            (run, "save", lambda folder, state: None),
            (run, "execute_session", self.execute),
        ):
            fixture = patch.object(target, name, replacement)
            fixture.start()
            self.addCleanup(fixture.stop)
        claude = providers.ADAPTERS["claude"]
        fixture = patch.object(claude, "executable", return_value="fixture-claude")
        fixture.start()
        self.addCleanup(fixture.stop)
        self.claude_probes = []
        fixture = patch.object(providers, "probe", side_effect=self.claude_probe)
        fixture.start()
        self.addCleanup(fixture.stop)

    def claude_probe(self, args, env, tree):
        self.claude_probes.append(args)
        if args[-1] == "--version":
            stdout = "2.1.353 (Claude Code)"
        elif args[-1] == "--help":
            stdout = " ".join(providers.ADAPTERS["claude"].flags)
        else:
            stdout = json.dumps(dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty"))
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def execute(self, args, prompt, env, log):
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("CODEX_OSS_BASE_URL", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        if args[0] == "fixture-codex":
            self.assertIn('approval_policy="never"', args)
            self.assertIn("--no-subagents", args)
        self.events.append(args)
        code, events, error = self.sequence.pop(0)
        log.with_suffix(".jsonl").write_text("\n".join(json.dumps(event) for event in events), encoding="utf8")
        log.with_suffix(".log").write_text(error, encoding="utf8")
        return code

    def finish(self, name, **result):
        result = dict(dict(ok=True, report="Reviewed approved evidence", paths=[]), **result)
        self.sequence.append((0, [
            {"type": "thread.started", "thread_id": name},
            {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(result)}},
            {"type": "turn.completed", "usage": {"output_tokens": 5}},
        ], ""))

    def route(self, task="verification-review", draft=None):
        choice = routing.select(task, routing.load())
        return run.routed_worker(self.folder, self.state, task, choice, "fixture", self.schema, draft)

    def configure(self, data):
        self.config.write_text(json.dumps(data), encoding="utf8")

    def claude_config(self, *, fallback=False):
        routes = [dict(engine="claude", provider="claude", model="sonnet", effort="medium")]
        if fallback:
            routes.append(dict(provider="chatgpt", model="fixture", effort="medium"))
        self.configure({"tiers": {"standard": routes}})

    def claude_finish(self):
        self.sequence.append((0, [
            dict(type="system", subtype="init", session_id="native"),
            dict(type="result", subtype="success", is_error=False, session_id="native",
                 structured_output=dict(ok=True, report="Reviewed", paths=[]),
                 usage=dict(input_tokens=4, cache_read_input_tokens=2)),
        ], ""))

    def test_claude_selection_uses_native_invocation_and_portable_result(self):
        self.claude_config()
        self.claude_finish()
        with (patch.dict(os.environ, ANTHROPIC_API_KEY="fixture-secret"),
              patch.object(providers.ADAPTERS["codex"], "executable", side_effect=AssertionError)):
            result, commands, log = self.route()
        args = self.events[0]
        self.assertEqual(args[0], "fixture-claude")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
        self.assertIn("--restricted", args)
        self.assertNotIn("--resume", args)
        self.assertEqual(self.claude_probes[-1][1:], ["auth", "status", "--json"])
        record = self.state["sessions"][0]
        self.assertEqual(record["usage"], dict(input_tokens=4, cached_input_tokens=2))
        self.assertEqual(run.session_result(self.folder / "absent", record), result)
        self.assertEqual(commands, [])
        for change in (dict(head="altered"), dict(checkpoint=None)):
            with self.assertRaisesRegex(RuntimeError, "checkpoint missing or changed"):
                run.session_result(self.folder, dict(record, **change))

    def test_unsupported_capabilities_and_auth_fail_before_launch(self):
        self.claude_config()
        self.state["decision"] = {"tier": "ui-only"}
        with self.assertRaisesRegex(stages.StageFailed, "requires fresh shell evidence"):
            self.route()
        self.assertEqual(self.claude_probes, [])
        self.state.pop("decision")
        version = SimpleNamespace(returncode=0, stdout="2.1.353 (Claude Code)", stderr="")
        old = SimpleNamespace(returncode=0, stdout="2.1.250 (Claude Code)", stderr="")
        help_result = SimpleNamespace(returncode=0, stdout=" ".join(providers.ADAPTERS["claude"].flags), stderr="")
        invalid_login = SimpleNamespace(returncode=0, stdout='{"loggedIn":true,"authMethod":"api_key"}', stderr="")
        for responses, reason in [
            ([old], "worktree file restrictions"),
            ([version, version], "required invocation capabilities"),
            ([version, help_result, invalid_login], "native Claude account login"),
        ]:
            with (self.subTest(reason=reason), patch.object(providers, "probe", side_effect=responses),
                  self.assertRaisesRegex(stages.StageFailed, reason)):
                self.route()
        self.assertEqual(self.events, [])
        self.assertEqual(self.state["sessions"], [])

    def test_ui_only_routes_to_shell_capable_fallback_before_launch(self):
        self.claude_config(fallback=True)
        self.state["decision"] = {"tier": "ui-only"}
        self.finish("shell")
        self.route()
        self.assertEqual(self.claude_probes, [])
        self.assertEqual([record["engine"] for record in self.state["sessions"]], ["codex"])

    def test_claude_implementation_limits_writes_to_file_tools(self):
        self.claude_config()
        self.state["phase"] = "implementation"
        self.claude_finish()
        self.route("implementation-review")
        args = self.events[0]
        self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep,Edit,Write")
        permissions = json.loads(args[args.index("--settings") + 1])["permissions"]
        self.assertTrue(permissions["blockWritesOutsideWorkingDirectories"])
        self.assertTrue(permissions["denyInsteadOfPrompting"])

    def test_claude_usage_exhaustion_falls_back_only_before_tool_activity(self):
        self.claude_config(fallback=True)
        init = dict(type="system", subtype="init", session_id="native")
        exhausted = dict(type="rate_limit_event", rate_limit_info=dict(status="rejected",
                                                                      errorCode="credits_required"))
        failure = dict(type="result", subtype="success", session_id="native", is_error=True)
        self.sequence.append((0, [init, exhausted, failure], ""))
        self.finish("fallback")
        self.route()
        self.assertEqual([(r["engine"], r["routingTrigger"]) for r in self.state["sessions"]],
                         [("claude", "initial"), ("codex", "provider-fallback")])
        self.state["sessions"].clear()
        tool = dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Edit")]))
        self.sequence.append((1, [init, tool, exhausted, failure], ""))
        with self.assertRaises(stages.StageFailed) as error:
            self.route()
        self.assertNotIsInstance(error.exception, providers.ProviderUnavailable)
        self.assertEqual(error.exception.category, "provider")
        self.assertEqual(len(self.state["sessions"]), 1)

    def fallback_config(self, budget=None):
        self.configure({"tiers": {"standard": [
            {"provider": "chatgpt", "model": "fixture-standard", "effort": "medium"},
            {"provider": "lmstudio", "model": "fixture-local", "effort": "low"},
        ]}, "budget": budget or {}})

    def test_least_capable_tier_and_higher_floor_for_complex_or_risky_work(self):
        config = routing.load()
        for task, kwargs, tier in (
            ("delivery-summary", {}, "lightweight"),
            ("implementation-review", {}, "standard"),
            ("verification-review", {"paths": ["app/auth/session.py"]}, "advanced"),
            ("planning-review", {"requirements": "x" * 8000}, "advanced"),
        ):
            with self.subTest(task=task, kwargs=list(kwargs)):
                self.assertEqual(next(iter(routing.select(task, config, **kwargs)[0])), tier)
        self.assertTrue({"commit", "pr-create", "archive-units"}.isdisjoint(routing.TASKS))

    def test_task_override_controls_provider_model_and_effort_with_risk_floor(self):
        self.configure({"tasks": {"verification-review": {"minimum": "lightweight", "tiers": {
            "standard": [{"provider": "ollama", "model": "gpt-oss:20b", "effort": "high"}]
        }}}})
        config = routing.load()
        self.assertEqual(next(iter(routing.select("verification-review", config)[0].values()))[0],
                         routing.Route("ollama", "gpt-oss:20b", "high"))
        self.assertEqual(next(iter(routing.select("verification-review", config, criteria=range(10))[0])),
                         "advanced")
        self.assertEqual(next(iter(routing.select("implementation-review", config)[0].values()))[0].provider,
                         "chatgpt")

    def test_escalation_is_task_local_and_evidence_comes_from_final_worker(self):
        self.finish("standard", ok=False, escalation="risk", report="Conflicting invariants in shared code")
        self.finish("advanced", checks=[{"id": "AC1", "result": "confirmed"}])
        result, commands, log = self.route()
        self.assertEqual(result["checks"][0]["id"], "AC1")
        self.assertEqual(commands, [])
        self.assertEqual(self.state["sessions"][-1]["ids"], ["advanced"])
        self.assertEqual(log.name, self.state["sessions"][1]["log"])
        self.state["phase"] = "delivery"
        self.finish("summary")
        self.route("delivery-summary")
        self.assertEqual([(r["routingTier"], r["routingTrigger"]) for r in self.state["sessions"]],
                         [("standard", "initial"), ("advanced", "reasoning"), ("lightweight", "initial")])

    def test_provider_fallback_stays_in_tier_and_keeps_worker_sandbox(self):
        self.fallback_config()
        self.sequence.append((1, [{"type": "error", "message": "model_not_found"}], ""))
        self.finish("local")
        self.route()
        records = self.state["sessions"]
        self.assertEqual([(r["provider"], r["routingUnits"], r["routingTrigger"]) for r in records],
                         [("chatgpt", 2, "initial"), ("lmstudio", 2, "provider-fallback")])
        self.assertIn('forced_login_method="chatgpt"', self.events[0])
        self.assertIn("fixture-standard", self.events[0])
        self.assertIn("lmstudio", self.events[1])
        self.assertIn('model_reasoning_effort="low"', self.events[1])
        self.assertTrue(all("read-only" in args for args in self.events))

    def test_reused_model_and_effort_do_not_count_as_an_upgrade(self):
        route = {"provider": "chatgpt", "model": "same-model", "effort": "medium"}
        self.configure({"tiers": {"standard": [route], "advanced": [route]}})
        self.finish("standard", ok=False, escalation="complexity", report="Unresolved invariants")
        result, _, _ = self.route()
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.events), 1)

    def test_infrastructure_errors_and_failure_after_item_do_not_trigger_fallback(self):
        self.fallback_config()
        cases = [
            ("timeout", [], "unexpected status 503"),
            (1, [], "authentication required"),
            (1, [], "worktree permission denied"),
            (1, [{"type": "item.started", "item": {"type": "command_execution"}}], "unexpected status 503"),
        ]
        for code, events, error in cases:
            with self.subTest(error=error, events=events):
                self.state["sessions"].clear()
                self.events.clear()
                self.sequence.append((code, events, error))
                with self.assertRaises(stages.StageFailed):
                    self.route()
                self.assertEqual(len(self.events), 1)

    def test_native_local_startup_errors_allow_same_tier_fallback(self):
        for message in ("No running Ollama server detected", "LM Studio is not responding"):
            with self.subTest(message=message):
                self.assertTrue(providers.AVAILABILITY_ERROR.search("Error: OSS setup failed: " + message))

    def test_escalation_does_not_rerun_an_implementation_that_left_changes(self):
        self.state["phase"] = "implementation"
        self.finish("writer", ok=False, escalation="complexity", report="Needs another design pass")
        with patch.object(run, "git", side_effect=["", " M edit.py"]):
            result, _, _ = self.route("implementation-review")
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.events), 1)

    def test_resume_reconciles_completed_native_result_without_launching(self):
        self.finish("completed-native")
        task = "verification-review"
        choice = routing.select(task, routing.load())
        fingerprint = stages.checksum("fixture inputs")
        stage = dict(status="running", input=fingerprint, attempts=1, worker=run.routing_receipt(choice))
        self.state["stages"] = {task: stage}
        run.routed_worker(self.folder, self.state, task, choice, "fixture", self.schema, None)
        record = self.state["sessions"][-1]
        record.update(exit="interrupted", ids=[])
        record.pop("checkpoint")
        record.pop("checkpointDigest")
        log = self.folder / "agent-logs" / record["log"]
        log.with_suffix(".exit").write_text(json.dumps(dict(
            exit=0, stdout=hashlib.sha256(log.with_suffix(".jsonl").read_bytes()).hexdigest())), encoding="ascii")
        recovery = stages.Recovery(self.folder, self.state, run.save, run.redact)
        result = recovery.run(
            task, "fixture inputs",
            lambda: run.routed_worker(self.folder, self.state, task, choice, "fixture", self.schema, None)[0],
            worker=stage["worker"], recover=lambda: run.native_candidate(self.folder, self.state, task))
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.state["stages"][task]["attempts"], 1)

    def test_interrupted_fallback_skips_unavailable_routes(self):
        self.configure({"tiers": {"standard": [
            {"provider": "chatgpt", "model": "first", "effort": "medium"},
            {"provider": "chatgpt", "model": "second", "effort": "medium"},
            {"provider": "chatgpt", "model": "third", "effort": "medium"},
        ]}})
        self.sequence.extend([(1, [{"type": "error", "message": "model_not_found"}], "")] * 2)
        attempt = run.worker_attempt

        def interrupt_third(folder, state, writable, route, *args, **kwargs):
            if route.model == "third":
                raise KeyboardInterrupt
            return attempt(folder, state, writable, route, *args, **kwargs)

        with patch.object(run, "worker_attempt", side_effect=interrupt_third), self.assertRaises(KeyboardInterrupt):
            self.route()
        self.finish("third")
        result, _, _ = self.route()
        self.assertTrue(result["ok"])
        self.assertEqual([entry["model"] for entry in self.state["sessions"]], ["first", "second", "third"])

    def test_stable_probe_cache_is_scoped_by_tool_environment_and_command(self):
        executable = self.folder / "probe"
        executable.touch()
        args = [str(executable), "--help"]
        with patch.object(providers, "probe", return_value=SimpleNamespace(returncode=0)) as probe:
            with providers.probe_scope():
                providers.executable_probe(args, {}, self.folder)
                providers.executable_probe(args, {}, self.folder)
                providers.executable_probe(args, {"PATH": "different"}, self.folder)
                executable.write_bytes(b"new")
                providers.executable_probe(args, {}, self.folder)
            providers.executable_probe(args, {}, self.folder)
        self.assertEqual(probe.call_count, 4)

    def test_interrupted_reservation_and_changed_configuration_share_task_budget(self):
        self.configure({"budget": {"task_attempts": 1}})
        with patch.object(run, "execute_session", side_effect=OSError("interrupted process")), \
             self.assertRaisesRegex(OSError, "interrupted"):
            self.route()
        self.fallback_config({"task_attempts": 1})
        with self.assertRaisesRegex(stages.StageFailed, "launch budget exhausted"):
            self.route()
        self.assertEqual(len(self.events), 0)
        self.assertEqual(self.state["sessions"][0]["exit"], "interrupted")

    def test_ticket_budget_blocks_fallback_and_escalation_budget_blocks_upgrade(self):
        self.fallback_config({"ticket_units": 3})
        self.sequence.append((1, [], "unexpected status 429"))
        with self.assertRaisesRegex(stages.StageFailed, "launch budget exhausted"):
            self.route()
        self.configure({"budget": {"escalations": 0}})
        self.finish("standard", ok=False, escalation="risk", report="Conflicting invariants")
        with self.assertRaisesRegex(stages.StageFailed, "escalation budget exhausted"):
            self.route()
        self.assertEqual(len(self.events), 2)

    def test_api_login_and_unsupported_configuration_fail_closed(self):
        self.fallback_config()
        with patch.object(providers.ADAPTERS["codex"], "authenticate", REAL_LOGIN), patch.object(
            providers, "probe", return_value=SimpleNamespace(
                returncode=0, stdout="Logged in using an API key", stderr="")
        ), self.assertRaisesRegex(stages.StageFailed, "ChatGPT subscription"):
            self.route()
        self.assertEqual(self.state["sessions"], [])
        self.assertEqual(self.events, [])
        self.configure({"tiers": {"standard": [{"provider": "api", "model": "model", "effort": "high"}]}})
        with self.assertRaisesRegex(ValueError, "provider"):
            routing.load()
        self.configure({"budget": {"escalations": 99}})
        with self.assertRaisesRegex(ValueError, "escalations"):
            routing.load()


REAL_LOGIN = providers.ADAPTERS["codex"].authenticate


if __name__ == "__main__":
    unittest.main()
