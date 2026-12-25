import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import routing
import run
import scheduler
import stages
import telemetry


class ExecutionTelemetry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = "EX-1"
        self.folder = self.root / self.key
        self.schema = self.root / "output.json"
        self.schema.write_text('{"type":"object"}', encoding="utf8")
        self.state = dict(key=self.key, phase="verification", base="base", head="head",
                          branch="branch", sessions=[])

    @property
    def events(self):
        return list(telemetry.events(self.folder))

    def worker(self, action, work):
        with patch.object(scheduler, "locked_worker", side_effect=lambda *_: work()):
            scheduler.worker(self.root, SimpleNamespace(key=self.key, action=action))

    def test_blocker_named_retry_reuse_and_status(self):
        def fail(*_):
            raise stages.StageFailed("private command output", category="test-failure")

        def first():
            run.save(self.folder, self.state)
            with scheduler.checkpoint_failures(self.folder):
                recovery = stages.Recovery(self.folder, self.state, run.save, run.redact)
                with patch.object(run, "archive_units", side_effect=fail):
                    recovery.run("archive-units", ["revision"], lambda: run.observed_archive_check(
                        "archive-units", "revision"))

        with self.assertRaises(stages.StageFailed):
            self.worker("resume", first)

        def second():
            state = scheduler.read(self.folder)
            recovery = stages.Recovery(self.folder, state, run.save, run.redact, "archive-units")
            with patch.object(run, "archive_units", return_value={"safe": True}) as archive:
                recovery.run("archive-units", ["revision"], lambda: run.observed_archive_check(
                    "archive-units", "revision"))
                recovery.run("archive-units", ["revision"], self.fail)
                archive.assert_called_once()
            state.pop("blocker")
            state["phase"] = "done"
            run.save(self.folder, state)

        self.worker("resume", second)
        self.assertEqual({event["ticket"] for event in self.events}, {self.key})
        starts = [event for event in self.events if event["event"] == "execution_started"]
        self.assertEqual(len({event["executionId"] for event in starts}), 2)
        self.assertEqual([event["outcome"] for event in self.events if event["event"] == "execution_finished"],
                         ["blocked", "done"])
        self.assertEqual([event["toPhase"] for event in self.events if event["event"] == "phase_transition"],
                         ["verification", "done"])
        self.assertEqual([event["retryCount"] for event in self.events if event["event"] == "stage_started"],
                         [0, 1])
        self.assertIn("reused", [event["kind"] for event in self.events
                                if event["event"] == "checkpoint_recovery"])
        self.assertNotIn("private command output", (self.folder / telemetry.FILENAME).read_text())
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            scheduler.status(self.root, self.key)
        line = next(line for line in stdout.getvalue().splitlines() if line.startswith("Execution summary "))
        summary = json.loads(line.removeprefix("Execution summary "))
        self.assertEqual(summary["latest"]["outcome"], "done")
        self.assertEqual(summary["counts"]["testAttempts"], 2)
        self.assertEqual(summary["counts"]["stageRetries"], 1)
        self.assertEqual(summary["executionDurationMs"]["samples"], 2)

    def test_escalation_records_route_usage_and_privacy(self):
        standard = routing.Route("chatgpt", "fixture-secret", "medium")
        advanced = routing.Route("chatgpt", "fixture-secret", "high")
        config = (dict(standard=(standard,), advanced=(advanced,)), {}, dict(
            task_attempts=3, ticket_units=12, escalations=1))
        prompt = "private prompt " * 2500

        def attempt(folder, state, writable, route, reservation, payload, schema, draft, *, observe_commands):
            first = route == standard
            state["sessions"].append(dict(reservation, exit=0, promptBytes=len(payload.encode()),
                                          usage={"input_tokens": 0, "output_tokens": 12} if first else {}))
            commands = [dict(command="pytest private/path", exit_code=1, status="failed",
                             aggregated_output="private output"),
                        dict(command="npm test", exit_code=0, status="completed"),
                        dict(command="npm test", exit_code=0, status="completed")]
            observe_commands(commands)
            return dict(ok=False, report="private report", escalation="risk" if first else ""), commands, folder / "unused"

        def invoke():
            run.save(self.folder, self.state)
            selection = routing.select("verification-review", config)
            run.routed_worker(self.folder, self.state, "verification-review", selection, prompt, self.schema, None)

        with (
            patch.dict(os.environ, CREWTOOL_TEST_SECRET="fixture-secret"),
            patch.object(run, "worker_attempt", side_effect=attempt),
            patch.object(run, "head", return_value="head"),
            patch.object(run, "git", return_value="branch"),
        ):
            self.worker("resume", invoke)
        started = [event for event in self.events if event["event"] == "agent_started"]
        finished = [event for event in self.events if event["event"] == "agent_finished"]
        self.assertEqual([event["reason"] for event in started], ["task_routing", "risk"])
        self.assertEqual([event["retryCount"] for event in started], [0, 1])
        self.assertEqual([event["invocationId"] for event in started],
                         [event["invocationId"] for event in finished])
        self.assertEqual(started[0]["model"], "[REDACTED]")
        self.assertEqual(started[0]["routingUnits"]["source"], "policy_estimate")
        self.assertEqual(finished[0]["tokens"]["input_tokens"], dict(value=0, source="provider_reported"))
        self.assertEqual(finished[1]["tokens"]["input_tokens"], dict(value=None, source="unavailable"))
        raw = (self.folder / telemetry.FILENAME).read_text()
        for text in ("fixture-secret", "private prompt", "private report", "private/path", "private output"):
            self.assertNotIn(text, raw)
        summary = telemetry.summary(self.folder)
        self.assertEqual(summary["indicators"]["counts"]["escalationReusedProviderAndModel"], 1)
        self.assertEqual(summary["indicators"]["counts"]["largePrompts"], 2)
        self.assertEqual(summary["indicators"]["counts"]["repeatedAgentChecksWithinInvocation"], 2)
        self.assertGreater(summary["indicators"]["counts"]["repeatedFailures"], 0)

    def test_provider_fallback_distinguishes_failed_invocation_and_selected_alternative(self):
        first = routing.Route("chatgpt", "fixture-primary", "medium")
        second = routing.Route("ollama", "fixture-local", "medium")
        selection = (dict(standard=(first, second)), dict(task_attempts=3, ticket_units=12, escalations=1))

        def attempt(folder, state, writable, route, reservation, prompt, schema, draft, *, observe_commands):
            state["sessions"].append(dict(reservation, exit=1 if route == first else 0, promptBytes=len(prompt)))
            if route == first:
                raise run.providers.ProviderUnavailable("private provider error", category="provider")
            return dict(ok=True, report="private report"), [], folder / "unused"

        def work():
            run.save(self.folder, self.state)
            run.routed_worker(self.folder, self.state, "verification-review", selection, "prompt", self.schema, None)

        with (
            patch.object(run, "worker_attempt", side_effect=attempt),
            patch.object(run, "head", return_value="head"),
            patch.object(run, "git", return_value="branch"),
        ):
            self.worker("resume", work)
        starts = [event for event in self.events if event["event"] == "agent_started"]
        finishes = [event for event in self.events if event["event"] == "agent_finished"]
        self.assertEqual([event["provider"] for event in starts], ["chatgpt", "ollama"])
        self.assertEqual([event["reason"] for event in starts], ["task_routing", "provider_unavailable"])
        self.assertEqual([event["outcome"] for event in finishes], ["failed", "passed"])
        self.assertEqual(finishes[0]["category"], "provider")
        self.assertNotIn("private provider error", (self.folder / telemetry.FILENAME).read_text())

    def test_context_discovery_records_counts_instead_of_paths_or_notes(self):
        self.state.update(phase="implementation", worktree="private worktree", auto=False,
                          approval="private approval", decision={"tier": "guarded"})
        ticket = dict(identifier=self.key, url="private URL", state="In Progress")

        def work():
            run.save(self.folder, self.state)
            run.worker_job(self.folder, self.state, ticket, "private brief",
                           draft=None, units=None, supplements=[])

        with (
            patch.object(run.implementation, "changed_paths", return_value=["private path"]),
            patch.object(run.implementation, "discovery", return_value=dict(
                changedPaths=["private path"], prior={"notes": "private note"}, invalidatedPaths=["other path"])),
        ):
            self.worker("resume", work)
        event = next(event for event in self.events if event["event"] == "context_discovery")
        self.assertEqual(event["counts"]["changedPaths"], 1)
        self.assertEqual(event["counts"]["invalidatedPaths"], 1)
        self.assertTrue(event["hasPrior"])
        self.assertNotIn("private", (self.folder / telemetry.FILENAME).read_text())

    def test_legacy_checkpoint_torn_line_and_unavailable_storage(self):
        self.folder.mkdir()
        run.save(self.folder, self.state)
        self.assertEqual(telemetry.summary(self.folder), {"source": "unavailable"})
        log = self.folder / telemetry.FILENAME
        log.write_text('{"event":"torn', encoding="utf8")
        self.worker("resume", lambda: None)
        self.assertEqual([event["event"] for event in self.events],
                         ["execution_started", "checkpoint_recovery", "execution_finished"])
        log.write_text("\n".join(log.read_text().splitlines()[:-1]), encoding="utf8")
        summary = telemetry.summary(self.folder)
        self.assertEqual(summary["unfinishedExecutions"], 1)
        self.assertEqual(summary["latest"]["durationMs"], dict(value=None, source="unavailable"))
        self.worker("resume", lambda: None)
        self.assertEqual(telemetry.summary(self.folder)["unfinishedExecutions"], 1)
        log.unlink()
        log.mkdir()
        with patch("sys.stderr", new_callable=io.StringIO) as errors:
            self.worker("resume", lambda: run.save(self.folder, dict(self.state, phase="review")))
        self.assertEqual(scheduler.read(self.folder)["phase"], "review")
        self.assertEqual(errors.getvalue().count("telemetry unavailable"), 1)
