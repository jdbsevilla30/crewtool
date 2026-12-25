"""Regression tests for the archived verification selection and stage ledger."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run as w
import verification


class ChangeAwareVerification(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        w.git("init", "-b", "main")
        w.git("config", "user.email", "test@example.invalid")
        w.git("config", "user.name", "Test")
        w.git("config", "commit.gpgsign", "false")
        Path(verification.MANIFEST).parent.mkdir()
        self.manifest = dict(fullSuite=False, broadPaths=["shared/*"], checks={
            "test:orders": ["orders/*", "money/*"],
            "test:billing": ["billing/*", "money/*"],
        })
        Path(verification.MANIFEST).write_text(json.dumps(self.manifest), encoding="utf8")
        Path("package.json").write_text(json.dumps(dict(scripts={
            "test": "node all.js", "test:orders": "node orders.js", "test:billing": "node billing.js",
        })), encoding="utf8")
        for folder in ("orders", "billing", "money"):
            Path(folder).mkdir()
            Path(folder, "input.txt").write_text("base", encoding="utf8")
        base = self.commit()
        self.state = dict(base=base, head=base, worktree=str(Path.cwd()), key="EX-1", version="approved",
                          plan=dict(paths=[], reason="fixture", impact="logic"), criteria=["AC1"],
                          decision=dict(ticket="EX-1", version="approved", tier="guarded",
                                        policy=w.policy.VERSION, confirmedAt="now", reason="fixture"))
        self.recovery = w.stages.Recovery(None, self.state, lambda *_: None, lambda value: value)
        self.environment = "initial runner"
        for mocked in (patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm"),
                       patch.object(w, "archive_environment", side_effect=lambda: self.environment)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def commit(self):
        w.git("add", ".")
        w.git("commit", "-m", "fixture")
        return w.head()

    def edit(self, path, contents):
        Path(path).parent.mkdir(exist_ok=True)
        Path(path).write_text(contents, encoding="utf8")
        self.state["head"] = self.commit()
        return self.state["head"]

    def execute(self):
        paths = w.implementation.changed_paths(self.state["base"], self.state["head"])
        return w.run_host_checks(self.state, self.recovery, paths)

    @staticmethod
    def passed(revision, script="test"):
        return dict(head=revision, command="npm test" if script == "test" else "npm run " + script,
                    status="completed", exit_code=0, aggregated_output="check passed\n")

    @staticmethod
    def assertion():
        error = w.stages.StageFailed("failing assertion", category="test-failure")
        error.test_signature = "same assertion"
        return error

    def test_shared_dependency_selects_both_and_preserves_other_result_after_rework(self):
        original = self.edit("money/input.txt", "shared change")
        with patch.object(w, "archive_units", side_effect=self.passed) as archive:
            units, checks = self.execute()
            self.assertIsNone(units)
            self.assertEqual([call.args[1] for call in archive.call_args_list], ["test:orders", "test:billing"])
            self.assertEqual([item["sourceHead"] for item in checks], [original, original])
            archive.reset_mock()
            updated = self.edit("orders/input.txt", "order remediation")
            _, checks = self.execute()
            archive.assert_called_once_with(updated, "test:orders")
            self.assertEqual([(item["head"], item["sourceHead"]) for item in checks],
                             [(updated, updated), (updated, original)])
            archive.reset_mock()
            self.environment = "updated runner"
            self.execute()
            self.assertEqual([call.args[1] for call in archive.call_args_list], ["test:orders", "test:billing"])

    def test_existing_failure_blocks_only_its_check_and_reuses_independent_evidence(self):
        head = self.edit("money/input.txt", "shared change")

        def archive(revision, script, *, baseline=False):
            if script == "test:orders":
                raise self.assertion()
            return self.passed(revision, script)

        with patch.object(w, "archive_units", side_effect=archive) as runner:
            with self.assertRaises(w.stages.StageFailed) as failure:
                self.execute()
            self.assertEqual(failure.exception.category, "existing-test-failure")
            self.assertEqual([(call.args, call.kwargs) for call in runner.call_args_list], [
                ((head, "test:orders"), {}),
                ((self.state["base"], "test:orders"), {"baseline": True}),
                ((head, "test:billing"), {}),
            ])
            self.assertEqual(self.state["stages"]["archive-focused-billing"]["status"], "completed")
            self.assertEqual(self.state["stages"]["archive-focused-orders"]["status"], "failed")
            runner.reset_mock()
            with self.assertRaises(w.stages.StageFailed):
                self.execute()
            runner.assert_not_called()

    def test_uncovered_broad_configuration_and_approval_changes_run_full_suite(self):
        self.edit("orders/input.txt", "isolated change")
        self.state["plan"]["units"] = True
        with patch.object(w, "archive_units", side_effect=self.passed) as archive:
            units, checks = self.execute()
            archive.assert_called_once_with(self.state["head"])
            self.assertEqual(units["command"], "npm test")
            self.assertEqual(checks, [])
        self.state["plan"]["units"] = False
        paths = ["orders/input.txt"]
        for path in ("unmapped/file", "shared/startup", "sub/package.json", verification.MANIFEST):
            self.assertEqual(w.focused_checks(self.state, "guarded", paths + [path]), {})
        self.manifest["fullSuite"] = True
        self.state["base"] = self.edit(verification.MANIFEST, json.dumps(self.manifest))
        self.edit("orders/input.txt", "release candidate")
        with patch.object(w, "archive_units", side_effect=self.passed) as archive:
            self.execute()
            archive.assert_called_once_with(self.state["head"])

    def test_verification_cannot_mark_unexecuted_focused_check_as_passed(self):
        self.edit("orders/input.txt", "isolated change")
        result = dict(report="", checks=[dict(id="AC1", command="npm run test:orders", result="fake pass")])
        with self.assertRaisesRegex(RuntimeError, "Missing focused host evidence"):
            w.verify_checks(self.state, result, [])

    def test_approved_acceptance_check_runs_even_with_unchanged_inputs(self):
        self.edit("orders/input.txt", "isolated change")
        self.state["plan"].update(focusedScripts=["test:billing"], hosted=True)
        with patch.object(w, "archive_units", side_effect=self.passed) as archive:
            self.execute()
        self.assertEqual([call.args[1] for call in archive.call_args_list], ["test:orders", "test:billing"])

    def test_passing_diagnostic_after_failure_is_flaky_and_stays_failed(self):
        self.edit("orders/input.txt", "isolated change")
        with patch.object(w, "archive_units", side_effect=[
            self.assertion(), self.passed(self.state["base"], "test:orders"),
            self.passed(self.state["head"], "test:orders"),
        ]):
            with self.assertRaises(w.stages.StageFailed) as failure:
                self.execute()
        self.assertEqual(failure.exception.category, "flaky-test")
        self.assertEqual(self.state["stages"]["archive-focused-orders"]["status"], "failed")
