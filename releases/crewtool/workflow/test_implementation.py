"""Regression coverage for scoped implementation inputs and evidence."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import implementation as impl
import run as w
from test_run import command_event, handoff, unit_result


class ScopedEvidence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)
        w.git("init", "-b", "main")
        w.git("config", "user.email", "test@example.invalid")
        w.git("config", "user.name", "Test")
        w.git("config", "commit.gpgsign", "false")
        for name in ("AGENTS.md", "src/AGENTS.md", "src/code.py", "data/input.txt",
                     "doc/other.md", "doc/AGENTS.md"):
            path = Path(name)
            path.parent.mkdir(exist_ok=True)
            path.write_text(name, encoding="utf8")
        self.state = dict(head=self.commit("base"), approval="approved", approvedDecision="guarded",
                          worktree=str(Path.cwd()), criteria=["AC1"], phase="implementation",
                          plan=dict(paths=["src/code.py"]))

    def commit(self, message):
        w.git("add", ".")
        w.git("commit", "-m", message)
        return w.head()

    def test_context_queries_only_seeds_and_reopens_changed_inputs(self):
        args = []
        git_bytes = w.policy.git_bytes

        def record(*command):
            args.append(command)
            return git_bytes(*command)

        with patch.object(w.policy, "git_bytes", side_effect=record):
            context = impl.discovery(self.state, [], None)
        self.assertEqual(context["rules"], ["AGENTS.md", "src/AGENTS.md"])
        self.assertTrue(args)
        for command in args:
            self.assertEqual(command[:3], ("--literal-pathspecs", "ls-tree", "-z"))
            self.assertTrue(command[5:])
            self.assertFalse(any(path.startswith("doc/other") or path == "doc/AGENTS.md"
                                 for path in command[5:]))

        impl.save_context(self.state, dict(ok=True, context=handoff(
            inspected=["src/code.py", "data/input.txt"], dependencies=["data/input.txt"],
            symbols=["parse"], expansion="The changed function reads input.txt.")))
        Path("data/input.txt").write_text("updated", encoding="utf8")
        Path("data/AGENTS.md").write_text("new rules", encoding="utf8")
        self.state["head"] = self.commit("dependency change")
        context = impl.discovery(self.state, ["src/code.py"], None)
        self.assertEqual(context["unchangedInspections"], ["src/code.py"])
        self.assertEqual(context["invalidatedPaths"], ["data/AGENTS.md", "data/input.txt"])
        self.assertIn("data/AGENTS.md", context["rules"])
        self.assertEqual(context["prior"]["symbols"], ["parse"])
        new_ticket = impl.discovery(dict(self.state, approval="other"), [], None)
        self.assertEqual(new_ticket["prior"], {})
        self.assertNotIn("data/AGENTS.md", new_ticket["rules"])

    def test_only_unaffected_authenticated_inspections_are_reusable(self):
        commands = ["git show HEAD:src/code.py", "git grep -n -a -F -e 'data' HEAD -- data/input.txt",
                    "git show HEAD:src/code.py && npm test"]
        observations = [dict(id="AC1", command=c, result="observation", outputDigest="digest")
                        for c in commands]
        source = self.state["head"]
        impl.remember_checks(self.state, observations, set(commands), "runner", "verification-1")
        self.assertEqual(len(impl.reusable_checks(self.state, "runner")), 2)
        self.assertEqual(impl.reusable_checks(self.state, "different runner"), [])
        self.assertEqual(impl.reusable_checks(dict(self.state, worktree="other"), "runner"), [])
        self.assertEqual(impl.reusable_checks(dict(self.state, approval="other"), "runner"), [])
        Path("data/input.txt").write_text("updated", encoding="utf8")
        self.state["head"] = self.commit("change the test dependency")
        available = impl.reusable_checks(self.state, "runner")
        self.assertEqual([item["command"] for item in available], commands[:1])
        self.assertEqual(available[0]["sourceHead"], source)
        impl.remember_checks(self.state, [], {commands[0]}, "runner", "verification-2")
        self.assertEqual(impl.reusable_checks(self.state, "runner"), [])

    def test_worktree_edits_and_rule_changes_invalidate_affected_findings(self):
        Path("src/code.py").write_text("draft", encoding="utf8")
        impl.save_context(self.state, dict(ok=True, context=handoff(
            inspected=["src/code.py", "data/input.txt"])))
        self.assertEqual(self.state["implementationContext"]["data"]["draftInputs"], ["src/code.py"])
        # Restoring the committed bytes cannot make a finding about draft content reusable.
        w.git("restore", "--", "src/code.py")
        context = impl.discovery(self.state, [], None)
        self.assertEqual(context["unchangedInspections"], ["data/input.txt"])
        self.assertEqual(context["invalidatedPaths"], ["src/code.py"])

        impl.save_context(self.state, dict(ok=True, context=handoff(
            inspected=["src/code.py", "data/input.txt"])))
        Path("src/AGENTS.override.md").write_text("new scoped rule", encoding="utf8")
        context = impl.discovery(self.state, [], {"src/AGENTS.override.md": "draft"})
        self.assertIn("src/AGENTS.override.md", context["rules"])
        self.assertEqual(context["unchangedInspections"], ["data/input.txt"])
        self.state["head"] = self.commit("new rules")
        context = impl.discovery(self.state, [], None)
        self.assertEqual(context["unchangedInspections"], ["data/input.txt"])
        self.assertEqual(context["invalidatedPaths"], ["src/AGENTS.override.md"])

    def test_latest_failure_cannot_be_hidden_by_cached_success(self):
        command = "git show HEAD:src/code.py"
        changed = "src/code.py"
        plan = dict(paths=[changed], impact="logic", reason="Fixture", render="", interaction="")
        decision = dict(tier="guarded", ticket="EX-1", version="approved", policy=w.policy.VERSION,
                        confirmedAt=1, reason="Fixture")
        state = dict(self.state, key="EX-1", base=self.state["head"], version="approved",
                     plan=plan, decision=decision)
        observations = [dict(id="AC1", command=command, result="code", outputDigest="digest")]
        impl.remember_checks(state, observations, {command}, "runner", "verification-1")
        reusable = impl.reusable_checks(state, "runner")
        result = dict(report="", checks=[dict(id="AC1", command=command, result="code"),
                                         dict(id="AC1", command="npm test", result="1 passed")])
        units = unit_result(state["head"])
        with self.assertRaisesRegex(RuntimeError, "failed or unverified"):
            w.verify_checks(state, result.copy(), [command_event(command, "code", 1)["item"]], units,
                            reusable=reusable)
        with self.assertRaisesRegex(RuntimeError, "Unexpected agent unit command"):
            w.verify_checks(state, result.copy(), [command_event("npm test", "1 passed")["item"]], units,
                            reusable=reusable)
        w.verify_checks(state, result, [], units, reusable=reusable)
        self.assertEqual(result["local"]["checks"][0]["sourceLog"], "verification-1")

    def test_host_tests_follow_actual_client_and_configuration_impact(self):
        required = [("archive-units", "test")]
        client = required + [("archive-build", "build"), ("archive-client", "test:client")]
        self.assertEqual(impl.host_checks("guarded", ["doc/other.md"], None, "guarded-npm"), required)
        self.assertEqual(impl.host_checks("guarded", ["src/Reporting/Client/page.js"], None, "guarded-npm"),
                         required)
        self.assertEqual(impl.host_checks("guided", ["tests/Client/labels.js"], None, None), client)
        self.assertEqual(impl.host_checks("guarded", ["package-lock.json"], None, "legacy"),
                         client)
        self.assertEqual(impl.host_checks("guarded", [], {"launcher": True}, "legacy"), client)
        self.assertEqual(impl.host_checks("ui-only", ["src/Reporting/Client/color.css"], None, None), [])
