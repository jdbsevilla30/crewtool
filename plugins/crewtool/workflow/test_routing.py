"""Routing regressions using the real launcher arguments and fixture transcripts."""

import json
import os
from pathlib import Path
import re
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
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertEqual(args[args.index("--effort") + 1], "medium")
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

    def test_claude_usage_exhaustion_falls_back_only_before_worker_activity(self):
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
        tool = dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Edit")]))
        reported = dict(failure, structured_output=dict(ok=False, report="Partial review", paths=[]))
        for activity, events in (("tool", [init, tool, exhausted, failure]),
                                 ("output", [init, exhausted, reported])):
            with self.subTest(activity=activity):
                self.state["sessions"].clear()
                self.sequence.append((1, events, ""))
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

    def test_lowest_tier_and_task_specific_risk_floors(self):
        config = routing.load()

        def tiers(task, **signals):
            return list(routing.select(task, config, **signals)[0])

        planning, verification = "planning-review", "verification-review"
        reviews = (planning, "implementation-review", "draft-review", "draft-repair", verification)
        paths = [f"src/file{i}.py" for i in range(12)]
        normal = ["standard", "advanced"]
        for task in reviews:
            with self.subTest(task=task):
                self.assertEqual(tiers(task, paths=paths[:11], criteria=range(9), dependencies=3,
                                       requirements="x" * 7999), normal)
                self.assertEqual(tiers(task, paths=["app/auth/session.py"]), ["advanced"])
                self.assertEqual(tiers(task, paths=paths), normal if task == planning else ["advanced"])
                self.assertEqual(tiers(task, requirements="x" * 8000), ["advanced"] if task == planning else normal)
                expected = ["advanced"] if task in (planning, verification) else normal
                self.assertEqual(tiers(task, criteria=range(10)), expected)
                self.assertEqual(tiers(task, dependencies=4), expected)
        self.assertEqual(tiers("delivery-summary")[0], "lightweight")
        self.assertTrue({"commit", "pr-create", "archive-units"}.isdisjoint(routing.TASKS))

    def test_legacy_model_only_supplies_omitted_tiers(self):
        self.fallback_config()
        with patch.dict(os.environ, CREWTOOL_CODEX_PROVIDER="ollama"):
            with self.assertRaisesRegex(ValueError, "CREWTOOL_CODEX_MODEL"):
                routing.load()
            with patch.dict(os.environ, CREWTOOL_CODEX_MODEL="installed"):
                routes, _ = routing.select("implementation-review", routing.load())
        self.assertEqual(routes["standard"][0], routing.Route("chatgpt", "fixture-standard", "medium"))
        self.assertEqual(routes["advanced"], (routing.Route("ollama", "installed", "high"),))

    def test_guide_example_selects_local_first_and_overrides_advanced_verification(self):
        guide = Path(__file__).with_name("model-routing.md").read_text(encoding="utf8")
        example, = re.findall(r"```json\n(.*?)\n```", guide, re.S)
        self.config.write_text(example, encoding="utf8")
        routes, limits = routing.select("planning-review", routing.load())
        self.assertEqual(routes["standard"], (routing.Route("ollama", "gpt-oss:20b", "medium"),
                                              routing.Route("chatgpt", "gpt-6.1-terra", "medium")))
        self.assertEqual(limits, dict(task_attempts=3, escalations=1, ticket_units=24))
        self.claude_finish()
        self.route()
        self.assertEqual(self.state["sessions"][0]["routingTier"], "advanced")
        args = self.events[0]
        self.assertEqual(args[0], "fixture-claude")
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertEqual(args[args.index("--effort") + 1], "high")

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
        self.state["phase"] = "implementation"
        self.finish("draft")
        self.route("draft-review", draft=["edit.py"])
        self.assertEqual([(r["routingTier"], r["routingTrigger"]) for r in self.state["sessions"]],
                         [("standard", "initial"), ("advanced", "reasoning"), ("standard", "initial")])
        self.assertIn("read-only", self.events[-1])

    def test_provider_fallback_stays_in_tier_and_keeps_worker_sandbox(self):
        self.fallback_config()
        self.sequence.append((1, [{"type": "error", "message": "model_not_found"}], ""))
        self.finish("local")
        status = SimpleNamespace(returncode=0, stdout="", stderr="Logged in using ChatGPT\n")
        with (patch.object(providers.ADAPTERS["codex"], "authenticate", REAL_LOGIN),
              patch.object(providers, "probe", return_value=status) as probe):
            self.route()
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[0][:3], ["fixture-codex", "login", "status"])
        self.assertIn('forced_login_method="chatgpt"', probe.call_args.args[0])
        records = self.state["sessions"]
        self.assertEqual([(r["provider"], r["routingUnits"], r["routingTrigger"]) for r in records],
                         [("chatgpt", 2, "initial"), ("lmstudio", 2, "provider-fallback")])
        self.assertIn('forced_login_method="chatgpt"', self.events[0])
        primary, local = self.events
        self.assertEqual(primary[primary.index("--model") + 1], "fixture-standard")
        self.assertIn('model_reasoning_effort="medium"', primary)
        self.assertNotIn("--oss", primary)
        self.assertIn("--oss", local)
        self.assertEqual(local[local.index("--local-provider") + 1], "lmstudio")
        self.assertEqual(local[local.index("--model") + 1], "fixture-local")
        self.assertIn('model_reasoning_effort="low"', local)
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

    def test_writer_fallback_requires_a_clean_unchanged_checkout(self):
        self.fallback_config()
        self.state["phase"] = "implementation"
        for observations, message in (([" M prior.py"], "Model route unavailable"),
                                      (["", " M edit.py"], "Model route unavailable"),
                                      (["", "", "other-branch"], "Git state changed")):
            with self.subTest(observations=observations), patch.object(run, "git", side_effect=observations):
                self.state["sessions"].clear()
                self.sequence.append((1, [], "unexpected status 503"))
                with self.assertRaisesRegex(RuntimeError, message):
                    self.route("implementation-review")
                self.assertEqual(len(self.state["sessions"]), 1)

    def test_recovery_reuses_completed_output_at_the_launch_limit(self):
        self.configure({"budget": {"task_attempts": 1, "ticket_units": 2}})
        stage = {"input": "unchanged"}
        self.state["stages"] = {"verification-review": stage}
        self.finish("completed", checks=[{"id": "AC1", "result": "confirmed"}])
        completed = self.route()
        stage["recoverNative"] = True
        self.assertEqual(self.route(), completed)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(len(self.state["sessions"]), 1)
        self.state["head"] = "new-revision"
        with self.assertRaisesRegex(RuntimeError, "inputs changed"):
            self.route()
        del stage["recoverNative"]
        with self.assertRaisesRegex(stages.StageFailed, "launch budget exhausted"):
            self.route()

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

    def test_subscription_requires_explicit_success_even_with_a_local_fallback(self):
        self.fallback_config()
        for code, message in ((0, "Logged in using an API key"), (0, ""),
                              (0, "Not Logged in using ChatGPT"), (1, "Logged in using ChatGPT")):
            status = SimpleNamespace(returncode=code, stdout=message, stderr="")
            with (self.subTest(code=code, message=message),
                  patch.object(providers.ADAPTERS["codex"], "authenticate", REAL_LOGIN),
                  patch.object(providers, "probe", return_value=status),
                  self.assertRaisesRegex(stages.StageFailed, "ChatGPT subscription")):
                self.route()
        self.assertEqual(self.state["sessions"], [])
        self.assertEqual(self.events, [])

    def test_unsupported_configuration_fails_closed(self):
        self.configure({"tiers": {"standard": [{"provider": "api", "model": "model", "effort": "high"}]}})
        with self.assertRaisesRegex(ValueError, "provider"):
            routing.load()
        self.configure({"budget": {"escalations": 99}})
        with self.assertRaisesRegex(ValueError, "escalations"):
            routing.load()


REAL_LOGIN = providers.ADAPTERS["codex"].authenticate


if __name__ == "__main__":
    unittest.main()
