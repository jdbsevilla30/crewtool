"""Offline contracts shared by both distribution paths."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if __package__:
    from . import decisions, execution, scheduler, supervision
    from .stages import StageFailed
else:
    import decisions
    import execution
    import scheduler
    import supervision
    from stages import StageFailed


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "ticket-runs" / "EX-1"
        self.folder.mkdir(parents=True)
        home = patch.object(Path, "home", return_value=Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)

    def action(self, name, value=None):
        return execution.control(self.folder, name, value, scheduler.lock)

    def test_busy_pause_blocks_following_effect_and_survives_restart(self):
        with scheduler.lock(self.folder), execution.ownership(self.folder):
            self.assertIn("Paused", self.action("pause"))
            with self.assertRaisesRegex(StageFailed, "Explicit release"):
                execution.guard()
            with self.assertRaises(FileExistsError):
                self.action("unpause", "wrong")
        with self.assertRaises(StageFailed), execution.ownership(self.folder):
            self.fail("second owner admitted")
        decision = execution.read(self.folder, "control")["generation"]
        with self.assertRaises(ValueError):
            self.action("unpause", "wrong")
        self.action("unpause", decision)
        with execution.ownership(self.folder):
            execution.guard()
            self.action("cancel")
            with self.assertRaisesRegex(StageFailed, "Cancelled"):
                execution.guard()
        with self.assertRaises(ValueError):
            self.action("unpause", decision)

    def test_abandoned_interval_stops_growing_after_denied_admission(self):
        with patch.object(execution.time, "time", return_value=100) as clock:
            with scheduler.lock(self.folder):
                execution.Owner(self.folder).persist(True)
            clock.return_value += 5500
            with scheduler.lock(self.folder), self.assertRaisesRegex(StageFailed, "active"):
                execution.Owner(self.folder)
            stopped = execution.read(self.folder, "execution")
            self.assertIsNone(stopped["running"])
            self.assertEqual(stopped["interruption"]["charged"], 5500)
            clock.return_value += 9000
            with scheduler.lock(self.folder), self.assertRaisesRegex(StageFailed, "active"):
                execution.Owner(self.folder)
            self.assertEqual(execution.read(self.folder, "execution"), stopped)
            self.action("extend-budget", "active=5600")
            with scheduler.lock(self.folder), execution.ownership(self.folder) as resumed:
                self.assertEqual(resumed.active, stopped["active"])
                self.assertEqual(resumed.first, 100)

    def test_pause_closes_only_abandoned_meter_and_exposes_spend(self):
        with patch.object(execution.time, "time", return_value=100) as clock:
            with scheduler.lock(self.folder):
                execution.Owner(self.folder).persist(True)
                self.action("pause")
                self.assertEqual(execution.read(self.folder, "execution")["running"], 100)
            clock.return_value += 15
            self.action("pause")
            meter = execution.read(self.folder, "execution")
            self.assertEqual(meter["interruption"]["charged"], 15)
            clock.return_value += 3600
            with redirect_stdout(StringIO()) as output:
                self.assertTrue(execution.status(self.folder, dict(key="EX-1")))
            self.assertIn("Ticket ceilings", output.getvalue())
            self.assertIn("Paused", output.getvalue())
            self.action("unpause", execution.read(self.folder, "control")["generation"])
            self.assertEqual(execution.read(self.folder, "execution"), meter)

    def test_ledger_survives_revision_retry_and_extension(self):
        state = dict(key="EX-1", sessions=[dict(phase="planning", routingUnits=4,
                     usage=dict(input_tokens=120, cached_input_tokens=115, output_tokens=50))])
        with execution.ownership(self.folder):
            self.assertEqual(execution.usage(state)["uncached"], 5)
            with self.assertRaisesRegex(StageFailed, "plans") as hold:
                execution.before_launch(state, dict(phase="planning"))
            self.assertEqual(hold.exception.action, "extend-budget EX-1 plans=2")
        state.update(approval="new", revision=9)
        action, key, total = hold.exception.action.split()
        self.assertEqual(key, self.folder.name)
        self.action(action, total)
        with execution.ownership(self.folder):
            execution.before_launch(state, dict(phase="planning"))
            self.assertEqual(execution.usage(state)["units"], 4)
        for field in ("input", "uncached", "output", "launches", "units"):
            with self.subTest(field=field), self.assertRaisesRegex(StageFailed, field):
                execution.admit(state, dict(execution.DEFAULTS, **{field: 0}), dict(phase="implementation"))
        state["sessions"].append(dict(phase="verification", exit="interrupted"))
        self.assertEqual(execution.usage(state)["unknown"], 1)
        self.assertGreater(execution.usage(state)["input"], 120)

    def test_fake_clock_no_progress_and_active_time(self):
        with patch.object(execution.time, "monotonic", return_value=100) as clock:
            with execution.ownership(self.folder):
                clock.return_value += 481
                with self.assertRaisesRegex(StageFailed, "idle"):
                    execution.guard()
            with execution.ownership(self.folder) as second:
                self.assertEqual(second.active, 481)
                clock.return_value += 5000
                with self.assertRaisesRegex(StageFailed, "active"):
                    execution.guard()

    def test_process_timeout_reaps_sleeping_child(self):
        args = [sys.executable, "-B", "-c", "import time; time.sleep(30)"]
        with self.assertRaises(subprocess.TimeoutExpired):
            with supervision.tree(args) as proc:
                supervision.wait(proc, args, 0.1, proc.wait)
        self.assertIsNotNone(proc.poll())

    def test_unknown_control_schema_is_not_treated_as_empty(self):
        (self.folder / "control.json").write_text(json.dumps(dict(schema=9, ticket="EX-1")))
        with self.assertRaises(ValueError):
            execution.Owner(self.folder)

    def test_findings_group_by_criterion_path_and_rule(self):
        state = dict(key="EX-1", head="a", base="b", criteria=["AC1"], plan=dict(paths=["a", "b"]))
        result = dict(ok=False, report="Finding A | AC1 | a | invalid-input | one",
                      context=dict(blocker="code-defect"))
        result["report"] += "\n" + result["report"]
        self.assertEqual(decisions.record_findings(state, result), "A")
        result.update(report="Finding A | AC1 | a | INVALID-INPUT | changed log or wording")
        self.assertEqual(decisions.record_findings(state, result), "duplicate")
        result.update(report="Finding A | AC1 | b | invalid-input | different file")
        self.assertEqual(decisions.record_findings(state, result), "A")
        self.assertEqual(len(state["findings"]), 2)
        result.update(report="Finding A | AC1 | other | new-rule | new path")
        self.assertEqual(decisions.record_findings(state, result), "C")
        with self.assertRaisesRegex(StageFailed, "does not authorize"):
            decisions.check_repair(state)
        for kind in "BCDE":
            result.update(report=f"Finding {kind} | AC1 | a | rule | observation")
            self.assertEqual(decisions.record_findings(state, result), kind)
            with self.assertRaises(StageFailed):
                decisions.check_verdict(state, result, kind)

    def test_delta_preserves_undisclosed_or_out_of_scope_errors(self):
        narrow = decisions.writer_delta
        self.assertEqual(narrow(["a", "b"], {"a"}, {"b"}, ["a", "b"]), ["a"])
        self.assertEqual(narrow(["a", "c"], {"a"}, {"c"}, ["a", "b"]), ["a", "c"])
        self.assertEqual(narrow(["a"], {"a", "b"}, {"b"}, ["a", "b"]), ["a"])

    def test_verified_progress_ignores_duplicate_commands_and_heartbeat(self):
        with patch.object(execution.time, "monotonic", return_value=1) as clock:
            with execution.ownership(self.folder) as owner:
                clock.return_value = 400
                item = json.dumps(dict(type="item.completed", item=dict(
                    type="command_execution", command="local check", exit_code=0)))
                owner.observe(item)
                clock.return_value = 850
                owner.observe(item)
                owner.observe('{"type":"heartbeat"}')
                execution.guard()
                clock.return_value = 881
                with self.assertRaisesRegex(StageFailed, "idle"):
                    execution.guard()

    def test_elapsed_and_crash_interval_are_charged(self):
        with patch.object(execution.time, "time", return_value=100) as clock:
            owner = execution.Owner(self.folder)
            owner.persist(True)
            clock.return_value = 120
            self.assertGreaterEqual(execution.Owner(self.folder).active, 20)
            owner.persist(False)
            clock.return_value = 100 + execution.DEFAULTS["elapsed"]
            with self.assertRaisesRegex(StageFailed, "elapsed"):
                execution.Owner(self.folder)

    def test_denied_dispatch_preserves_retry_and_allows_explicit_extension(self):
        state = dict(key="EX-1", phase="planning", sessions=[dict(phase="planning")])
        stages = scheduler.w.stages
        recovery = stages.Recovery(self.folder, state, scheduler.w.save, str)
        def attempt():
            execution.before_launch(state, dict(phase="planning"))
            return "permitted"
        with self.assertRaisesRegex(StageFailed, "plans"), execution.ownership(self.folder):
            recovery.run("planning-review", ["version"], attempt)
        saved = scheduler.read(self.folder)
        self.assertNotIn("planning-review", saved["stages"])
        self.assertEqual(len(saved["sessions"]), 1)
        self.action("extend-budget", "plans=2")
        with execution.ownership(self.folder):
            recovery = stages.Recovery(self.folder, saved, scheduler.w.save, str)
            self.assertEqual(recovery.run("planning-review", ["version"], attempt), "permitted")
            self.assertEqual(saved["stages"]["planning-review"]["attempts"], 1)

    def test_seven_launch_history_never_refunds_on_reapproval(self):
        state = dict(key="EX-1", sessions=[dict(phase="implementation") for _ in range(7)],
                     reworkHistory=[dict(approval=v) for v in ("v1", "v2")])
        with execution.ownership(self.folder):
            for version in ("v3", "v4", "v5", "v6", "v7"):
                state.update(approval=version)
                self.assertTrue(scheduler.w.rework_limit_reached(state))
                with self.assertRaisesRegex(StageFailed, "launches"):
                    execution.before_launch(state, dict(phase="verification"))
        self.assertEqual(execution.usage(state)["unknown"], 7)

    def test_migrate_checkpoint_only_on_valid_write_and_reject_unknown_schema(self):
        path = self.folder / "state.json"
        legacy = dict(key="EX-1", sessions=[dict(phase="planning")], transitions=[], approval="v")
        path.write_text(json.dumps(legacy), encoding="utf8")
        saved = scheduler.read(self.folder)
        self.assertEqual(saved, legacy)
        scheduler.w.save(self.folder, saved)
        self.assertEqual(scheduler.read(self.folder), dict(legacy, checkpointSchema=2))
        bad = dict(legacy, checkpointSchema=3)
        path.write_text(json.dumps(bad), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "schema"):
            scheduler.read(self.folder)
        self.assertEqual(json.loads(path.read_text(encoding="utf8")), bad)

    def test_retry_identity_rejects_stale_and_completed_siblings(self):
        for name in ("archive-units", "archive-client", "archive-build"):
            with self.subTest(name=name):
                mark = ["verification", "base", "head", "old"]
                new = [*mark[:3], "new"]
                record = dict(status="failed", attempts=2, input="command", checkpoint=mark)
                state = dict(stages={name: record}, currentStage=name)
                saved = decisions.suspend_retry(state)
                decisions.restore_retry(state, saved, new, lambda _: "different")
                self.assertFalse(decisions.retry_matches(state, name, new))
                decisions.restore_retry(state, saved, new, lambda _: "command")
                self.assertTrue(decisions.retry_matches(state, name, new))
                self.assertEqual(record["attempts"], 2)
                record.update(status="completed")
                self.assertFalse(decisions.retry_matches(state, name, new))

    def test_contract_separates_dependency_status_from_material_changes(self):
        issue = dict(id="a", title="Title", description="Scope", assignee=dict(id="user"),
                     inverseRelations=dict(nodes=[dict(type="related")] * 5), comments=dict(nodes=[]))
        initial = decisions.ticket_contract(issue)
        self.assertEqual(decisions.blockers(issue), [])
        for n in range(4):
            issue["inverseRelations"]["nodes"].append(
                dict(type="blocks", issue=dict(identifier=f"EX-{n}", state=dict(type="started"))))
        waiting = decisions.ticket_contract(issue)
        self.assertEqual(len(decisions.blockers(issue)), 4)
        self.assertNotEqual(waiting["scope"], initial["scope"])
        issue["inverseRelations"]["nodes"][-1]["issue"]["state"]["type"] = "completed"
        self.assertEqual(decisions.ticket_contract(issue), waiting)
        issue["comments"]["nodes"].append(dict(id="comment", body="Thanks, also remove the check"))
        self.assertNotEqual(decisions.ticket_contract(issue)["discussion"], waiting["discussion"])
        issue["description"] = "Altered acceptance"
        self.assertNotEqual(decisions.ticket_contract(issue)["scope"], waiting["scope"])

    def test_new_controller_files_keep_the_advanced_risk_floor(self):
        for module in ("execution", "decisions", "supervision"):
            self.assertTrue(scheduler.w.routing.RISK_PATH.search(f"workflow/{module}.py"))

    def test_named_retry_and_paused_run_stop_before_launcher_preflight(self):
        w = scheduler.w
        args = ["run.py", "resume", "EX-1"]
        state = dict(key="EX-1", phase="verification", currentStage="archive-units", stages={})
        w.save(self.folder, state)
        original = (self.folder / "state.json").read_bytes()
        with patch.object(w, "git", side_effect=lambda *a: "" if "--show-prefix" in a else str(self.folder.parent.parent)), \
                patch.object(w, "launcher_preflight", side_effect=AssertionError("unexpected fetch")):
            with patch.object(sys, "argv", args + ["--retry-stage", "archive-units"]):
                with self.assertRaisesRegex(StageFailed, "awaiting a retry"):
                    w.main()
            self.action("pause")
            with patch.object(sys, "argv", args):
                with self.assertRaisesRegex(RuntimeError, "Paused"):
                    w.main()
        self.assertEqual(original, (self.folder / "state.json").read_bytes())
        self.assertFalse((self.folder / "execution.json").exists())

    def test_pause_reaps_descendant_holding_stdout_after_parent_exit(self):
        child = "import time; time.sleep(20)"
        program = ("import subprocess,sys; subprocess.Popen([sys.executable,'-B','-c',"
                   + repr(child) + "]); print('ready',flush=True)")
        args = [sys.executable, "-B", "-c", program]
        with scheduler.lock(self.folder), execution.ownership(self.folder):
            start = time.monotonic()
            with self.assertRaisesRegex(StageFailed, "Paused"):
                with supervision.tree(args, stdout=subprocess.PIPE) as process:
                    self.assertEqual(process.stdout.readline().strip(), b"ready")
                    process.wait(timeout=5)
                    self.action("pause")
                    supervision.wait(process, args, 5, process.communicate)
            self.assertLess(time.monotonic() - start, 10)

    def test_archive_parent_exit_releases_inherited_pipe(self):
        child = "import time; time.sleep(20)"
        program = ("import subprocess,sys; subprocess.Popen([sys.executable,'-B','-c',"
                   + repr(child) + "]); print('finished',flush=True)")
        args = [sys.executable, "-B", "-c", program]
        with execution.ownership(self.folder):
            result = supervision.archive(args, timeout=6, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), b"finished")

    def test_tracker_change_cannot_commit_while_waiting_for_answer(self):
        w = scheduler.w
        with scheduler.lock(self.folder), execution.ownership(self.folder):
            self.action("pause")
            with patch.object(subprocess, "run", side_effect=AssertionError("late effect")):
                with self.assertRaisesRegex(StageFailed, "Paused"):
                    w.ticket_commit("test: hold (EX-1)")
        self.assertEqual(execution.read(self.folder, "control")["hold"], "paused")

    def test_preflight_failure_preserves_state_and_batch_holds_stay_local(self):
        w = scheduler.w
        w.save(self.folder, dict(key="EX-1", phase="review", version="saved"))
        saved = (self.folder / "state.json").read_bytes()
        def local_git(*args):
            return "" if "--show-prefix" in args else str(self.folder.parent.parent)
        with patch.object(w, "git", side_effect=local_git):
            with patch.object(sys, "argv", ["run.py", "resume", "EX-1"]), \
                    patch.object(w, "launcher_preflight", side_effect=RuntimeError("missing configuration")), \
                    self.assertRaisesRegex(RuntimeError, "missing configuration"):
                w.main()
            self.assertEqual((self.folder / "state.json").read_bytes(), saved)
            with redirect_stdout(StringIO()) as output:
                execution.status(self.folder, scheduler.read(self.folder))
            self.assertIn("Launcher preflight failed", output.getvalue())
            self.action("pause")
            with patch.object(sys, "argv", ["run.py", "/project-plan", "EX-1", "EX-2"]), \
                    patch.object(w, "launcher_preflight", return_value="fixture"), \
                    patch.object(scheduler, "schedule") as schedule:
                w.main()
                self.assertEqual(schedule.call_args.args[0].keys, ["EX-1", "EX-2"])
            with self.assertRaises(StageFailed):
                execution.Owner(self.folder)
