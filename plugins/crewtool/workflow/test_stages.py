from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from workflow import scheduler, stages
from workflow.run import redact, save


class RepairAdmission(unittest.TestCase):
    def setUp(self):
        from workflow import run as w

        self.runner = w
        pins = patch.multiple(w, REPAIR_TICKET="EX-3", REPAIR_REPO="example/target",
                              REPAIR_BASE="a" * 40, REPAIR_HEAD="b" * 40, REPAIR_TREE="c" * 40)
        pins.start()
        self.addCleanup(pins.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        criteria = ["AC1", "AC2", "AC3"]
        brief = "Fixture blocked review"
        report = "Fixture historical approval"
        implementation = "Fixture implementation report"
        state = dict(key="EX-3", repo="example/target", phase="review",
                     status="In Progress", auto=False, base=w.REPAIR_BASE, head=w.REPAIR_HEAD,
                     approval=None, blocked=brief, criteria=criteria, revision=4,
                     implementation=w.digest(implementation), recommendation="guarded",
                     plan=dict(paths=["workflow/test_run.py"], units=True, hosted=True))
        state["version"] = w.brief_version(state, brief, criteria)
        legacy = w.approved_version(dict(key="EX-3", auto=False, revision=2), report, criteria)
        self.version = state["version"]
        self.snapshot = self.folder / f"approved-{legacy}.json"
        self.snapshot.write_text(json.dumps(dict(ok=True, report=report, criteria=criteria)), encoding="utf8")
        (self.folder / "brief.md").write_text(brief, encoding="utf8")
        (self.folder / "implementation.md").write_text(implementation, encoding="utf8")
        self.state = state
        w.save(self.folder, state)
        source = Path(w.__file__).read_bytes().replace(b"\r\n", b"\n")
        blob = hashlib.sha1(f"blob {len(source)}\0".encode() + source).hexdigest()
        self.commands = {
            ("rev-parse", "main:workflow/run.py"): blob,
            ("show", "-s", "--format=%P", "tip"): "repair main",
            ("show", "-s", "--format=%P", "repair"): w.REPAIR_HEAD,
            ("rev-parse", "repair^{tree}"): w.REPAIR_TREE,
            ("merge-base", "repair", "main"): w.REPAIR_BASE,
            ("merge-tree", "--write-tree", "repair", "main"): "merge-tree",
            ("rev-parse", "tip^{tree}"): "merge-tree",
        }
        for mock in (
            patch.multiple(w, REPAIR_APPROVAL=legacy, REPAIR_REVIEW=self.version),
            patch.object(w, "git", side_effect=lambda *args: self.commands[args]),
            patch.object(w, "head", return_value="tip"),
            patch.object(w, "clean"),
            patch.object(w, "fetch_main", return_value="main"),
            patch.object(w.conventions, "check_range"),
            patch.object(w.policy, "changes", return_value=("diff", ["workflow/test_run.py"])),
            patch.object(w, "check"),
            patch.object(w, "show"),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def admit(self, version=None):
        self.runner.admit_repair(self.folder, self.state, version or self.version)

    def test_missing_private_repair_pin_cannot_admit(self):
        with patch.object(self.runner, "REPAIR_TICKET", None):
            self.assertRaises(RuntimeError, self.admit)
        self.assertEqual(scheduler.read(self.folder), self.state)

    def test_accepts_only_review_and_preserves_evidence(self):
        approved = self.snapshot.read_bytes()
        self.admit()
        saved = scheduler.read(self.folder)
        self.assertEqual((saved["phase"], saved["base"], saved["head"]), ("review", "main", "tip"))
        self.assertIsNone(saved["blocked"])
        self.assertIsNone(saved["approval"])
        self.assertNotIn("decision", saved)
        self.assertNotIn("verified", saved)
        self.assertEqual(saved["implementation"], self.state["implementation"])
        self.assertEqual(saved["repairAdmission"]["repair"], "repair")
        self.assertEqual(self.snapshot.read_bytes(), approved)
        self.runner.check.assert_called_once_with(saved)
        self.runner.conventions.check_range.assert_called_once_with("main", "tip", "EX-3")

    def test_rejects_changed_version_source_tree_and_scope_without_writes(self):
        with self.assertRaisesRegex(RuntimeError, "exact unpublished blocked review"):
            self.admit("wrong")
        for command in self.commands:
            with self.subTest(command=command), patch.dict(self.commands, {command: "wrong"}):
                with self.assertRaises(RuntimeError):
                    self.admit()
        self.runner.policy.changes.return_value = ("diff", ["workflow/unreviewed.py"])
        with self.assertRaisesRegex(RuntimeError, "final scope changed"):
            self.admit()
        self.assertEqual(scheduler.read(self.folder), self.state)
        self.runner.check.assert_not_called()

    def test_changed_ticket_and_interrupted_save_leave_review_retriable(self):
        with patch.object(self.runner, "check", side_effect=RuntimeError("Linear inputs changed")):
            with self.assertRaisesRegex(RuntimeError, "Linear inputs changed"):
                self.admit()
        with patch.object(self.runner, "save", side_effect=OSError("before save")):
            with self.assertRaisesRegex(OSError, "before save"):
                self.admit()
        self.assertEqual(scheduler.read(self.folder), self.state)
        self.admit()
        self.assertEqual(scheduler.read(self.folder)["head"], "tip")


class StageRecovery(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        save(self.folder, {"phase": "verification"})

    def recovery(self, retry=None, *, progress=None):
        state = json.loads((self.folder / "state.json").read_text(encoding="utf8"))
        return stages.Recovery(self.folder, state, save, redact, retry, progress=progress)

    def test_restart_reuses_success_and_retries_only_the_failed_stage(self):
        archive = Mock(return_value={"head": "111", "aggregated_output": "NUnit: 251 passed\r\n"})
        review = Mock(side_effect=[TimeoutError("interrupted review"), {"ok": True}])
        first = self.recovery()
        result = first.run("archive-units", ["111", "sdk"], archive)
        with self.assertRaises(TimeoutError):
            first.run("verification-review", ["111", "agent"], review)
        second = self.recovery()
        self.assertEqual(second.run("archive-units", ["111", "sdk"], archive), result)
        with self.assertRaisesRegex(stages.StageFailed, "--retry-stage verification-review"):
            second.run("verification-review", ["111", "agent"], review)
        third = self.recovery(retry="verification-review")
        self.assertEqual(third.run("verification-review", ["111", "agent"], review), {"ok": True})
        archive.assert_called_once_with()
        self.assertEqual(review.call_count, 2)

    def test_configured_review_survives_interrupted_final_suite(self):
        review = Mock(return_value={"ok": True})
        archive = Mock(side_effect=[KeyboardInterrupt, "passed"])
        first = self.recovery()
        first.run("verification-review", ["head", "policy"], review)
        with self.assertRaises(KeyboardInterrupt):
            first.run("archive-units", ["head", "sdk"], archive)
        retry = self.recovery("archive-units")
        retry.validate_retry("verification")
        retry.run("verification-review", ["head", "policy"], review)
        self.assertEqual(retry.run("archive-units", ["head", "sdk"], archive), "passed")
        retry.require_retry_reached()
        review.assert_called_once()
        self.assertEqual(archive.call_count, 2)
        self.assertIsNone(retry.completed("verification-review", ["head", "changed"]))

    def test_persistent_environment_failure_stops_until_inputs_change(self):
        execute = Mock(side_effect=stages.StageFailed("protected storage", persistent=True))
        with self.assertRaisesRegex(stages.StageFailed, "protected storage"):
            self.recovery().run("archive-units", ["commit", "broken host"], execute)
        with self.assertRaisesRegex(stages.StageFailed, "Fix the underlying condition"):
            self.recovery(retry="archive-units").run("archive-units", ["commit", "broken host"], execute)
        execute.assert_called_once_with()
        execute.side_effect = None
        execute.return_value = "passed"
        self.assertEqual(self.recovery().run("archive-units", ["commit", "fixed host"], execute), "passed")

    def test_interrupted_stage_retry_is_bounded_and_does_not_rerun_earlier_stages(self):
        archive = Mock(return_value="pass")
        execute = Mock(side_effect=[KeyboardInterrupt, RuntimeError("still unavailable")])
        self.recovery().run("archive-units", ["commit"], archive)
        with self.assertRaises(KeyboardInterrupt):
            self.recovery().run("verification-scan", ["commit"], execute)
        with self.assertRaisesRegex(stages.StageFailed, "interrupted"):
            self.recovery().run("verification-scan", ["commit"], execute)
        with self.assertRaisesRegex(RuntimeError, "still unavailable"):
            self.recovery(retry="verification-scan").run("verification-scan", ["commit"], execute)
        with self.assertRaisesRegex(stages.StageFailed, "Fix the underlying condition"):
            self.recovery(retry="verification-scan").run("verification-scan", ["commit"], execute)
        self.assertEqual(self.recovery().run("archive-units", ["commit"], archive), "pass")
        archive.assert_called_once_with()
        self.assertEqual(execute.call_count, 2)

    def test_changed_head_or_environment_invalidates_success_and_tampering_fails_closed(self):
        execute = Mock(side_effect=["first", "new head", "new SDK"])
        for inputs, expected in ((["first", "SDK1"], "first"), (["second", "SDK1"], "new head"),
                                 (["second", "SDK2"], "new SDK")):
            self.assertEqual(self.recovery().run("archive-units", inputs, execute), expected)
        recovery = self.recovery()
        recovery.state["stages"]["archive-units"]["result"] = "edited"
        save(self.folder, recovery.state)
        with self.assertRaisesRegex(stages.StageFailed, "stored evidence changed"):
            self.recovery().run("archive-units", ["second", "SDK2"], execute)
        self.assertEqual(execute.call_count, 3)

    def test_input_changes_do_not_reset_a_checkpoint_failure_budget(self):
        execute = Mock(side_effect=TimeoutError("service unavailable"))
        progress = lambda name: "approved revision"
        with self.assertRaises(TimeoutError):
            self.recovery(progress=progress).run("delivery-review", ["first SDK"], execute)
        for sdk in ("second SDK", "first SDK", "third SDK"):
            with self.assertRaisesRegex(stages.StageFailed, "Fix the underlying condition"):
                self.recovery(progress=progress).run("delivery-review", [sdk], execute)
        self.assertEqual(execute.call_count, 2)
        execute.side_effect = None
        execute.return_value = "new review"
        result = self.recovery(progress=lambda name: "new revision").run("delivery-review", ["third SDK"], execute)
        self.assertEqual(result, "new review")

    def test_targeted_retry_blocks_new_prerequisite_execution(self):
        review = Mock(side_effect=RuntimeError("review unavailable"))
        with self.assertRaises(RuntimeError):
            self.recovery().run("verification-review", ["commit"], review)
        archive = Mock()
        with self.assertRaisesRegex(stages.StageFailed, "archive-units must run before verification-review"):
            self.recovery("verification-review").run("archive-units", ["commit"], archive)
        archive.assert_not_called()
        review.assert_called_once()

    def test_status_uses_only_checkpoint_metadata(self):
        ticket = self.folder / "EX-1"
        ticket.mkdir()
        save(ticket, {"key": "EX-1", "phase": "implementation", "pendingDraft": "seal",
                      "stages": {"archive-units": {"status": "completed", "attempts": 1,
                                                  "result": "private test output"}}})
        output = io.StringIO()
        with redirect_stdout(output):
            scheduler.status(self.folder, "EX-1")
        self.assertIn("Saved unstaged draft", output.getvalue())
        self.assertIn("archive-units completed attempts 1", output.getvalue())
        self.assertNotIn("private test output", output.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows ACL probe")
    def test_host_can_use_protected_private_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, TEMP=directory, TMP=directory)
            self.assertIn("create/write/read/delete passed", stages.check_private_storage(env))
            self.assertEqual(list(Path(directory).iterdir()), [])
