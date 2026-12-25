"""Enrolled CLI regression with disposable Git and simulated worker output."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(shutil.which("gitleaks"), "Requires Gitleaks on PATH")
class InstalledVerification(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.package = self.root / "installed"
        home = self.root / "home"
        home.mkdir()
        default = Path(__file__).resolve().parents[1]
        source = Path(os.environ.get("CREW_FIXTURE_PACKAGE", default))
        shutil.copytree(source, self.package, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(Path(__file__).with_name("fixtures") / "installed_runner.py",
                        self.root / "sitecustomize.py")
        routing = self.root / "routing.json"
        routing.write_text("{}", encoding="utf8")
        self.env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                        PYTHONPATH=str(self.root), CREW_FIXTURE=str(self.root),
                        CREW_FIXTURE_MODE="blocked", CREWTOOL_ROUTING_FILE=str(routing),
                        CREWTOOL_CODEX_PROVIDER="openai", CREWTOOL_CODEX_MODEL="fixture",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.git("config", "commit.gpgsign", "false")
        (self.repo / ".crewtool").mkdir()
        workflows = self.repo / ".github/workflows"
        workflows.mkdir(parents=True)
        (workflows / "test.yml").write_text("on: pull_request\n", encoding="utf8")
        (self.repo / "dep.txt").write_text("dependency\n", encoding="utf8")
        (self.repo / ".crewtool/project.json").write_text(json.dumps({
            "test": ["python", "-B", "-c", "print('main passed')"],
            "workflow": "test.yml", "jobs": ["Hosted fixture tests"],
            "checks": {
                "first": {"command": ["python", "-B", "-c", "print('first passed')"]},
                "second": {"command": ["python", "-B", "-c", "print('second passed')"]},
            },
        }), encoding="utf8")
        self.git("add", ".")
        self.git("commit", "-m", "Fixture base")
        self.git("clone", "--bare", ".", str(self.root / "remote.git"))
        self.git("remote", "add", "origin", "https://github.com/crew-fixture/repo.git")
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", "HEAD"))
        self.folder = self.repo / ".git/ticket-runs/EX-1"
        self.elapsed = 0
        self.cli("enable", "--profile", "configured", code=0)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def cli(self, *args, code):
        cmd = [sys.executable, "-B", str(self.package / "crewtool.py"), "--repo", str(self.repo), *args]
        start = time.monotonic()
        proc = subprocess.run(cmd, env=self.env, capture_output=True, encoding="utf8", timeout=60)
        self.elapsed += time.monotonic() - start
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, code, output)
        return output

    def state(self):
        return json.loads((self.folder / "state.json").read_text(encoding="utf8"))

    def events(self, name):
        events = (self.root / "events.jsonl").read_text().splitlines()
        return [item[name] for item in map(json.loads, events) if name in item]

    def start(self, *, code):
        self.cli("workflow", "/project-plan", "EX-1", code=0)
        version = self.state()["version"]
        self.assertIn("Wrong version", self.cli("workflow", "approve", "EX-1", "wrong", "guarded", code=1))
        return version, self.cli("workflow", "approve", "EX-1", version, "guarded", code=code)

    def test_repeated_rejection_and_interrupted_correction(self):
        version, first = self.start(code=1)
        self.assertIn("AC1 initial failed", first)
        initial = self.state()
        self.cli("workflow", "rework", "EX-1", version, code=88)
        status = self.cli("workflow", "status", "EX-1", code=0)
        self.assertIn("Interrupted stage implementation-review", status)
        self.assertEqual(status.count("Recovery:"), 1)
        second = self.cli("workflow", "resume", "EX-1", "--retry-stage", "implementation-review", code=1)
        self.assertIn("Correction limit reached", second)
        elapsed = self.elapsed
        corrected = self.state()
        self.assertNotEqual(initial["head"], corrected["head"])
        self.assertEqual(initial["approvedDecision"], corrected["approvedDecision"])
        self.assertEqual(len(corrected["reworkHistory"]), 1)
        status = self.cli("workflow", "status", "EX-1", code=0)
        self.assertIn("Current head " + corrected["head"], status)
        self.assertNotIn(initial["head"], status)
        self.assertIn("Recovery: revise EX-1", status)
        self.assertEqual(status.count("Recovery:"), 1)
        self.cli("workflow", "rework", "EX-1", version, code=1)
        tree = Path(corrected["worktree"])
        (tree / "edit.txt").write_text("another commit", encoding="utf8")
        self.git("commit", "-am", "test: another correction (EX-1)", cwd=tree)
        self.cli("workflow", "resume", "EX-1", code=1)
        self.assertEqual(self.events("worker"),
                         ["planning", "implementation", "verification", "implementation", "draft-review", "verification"])
        self.assertEqual(len(self.events("inspection")), 1)
        self.assertEqual(self.events("archive"), [])
        self.assertEqual(self.events("hosted"), [])
        self.assertNotIn("verified", self.state())
        print(f"Rejected revisions: {elapsed:.2f}s, 6 workers, 1 inspection, 0 archives")

    def test_changed_test_dependency_invalidates_the_earlier_inspection_receipt(self):
        self.env["CREW_FIXTURE_MODE"] = "changed-dependency"
        version, _ = self.start(code=1)
        self.cli("workflow", "rework", "EX-1", version, code=88)
        result = self.cli("workflow", "resume", "EX-1", "--retry-stage", "implementation-review", code=1)
        self.assertIn("Correction limit reached", result)
        self.assertEqual(self.events("inspection"), ["git show HEAD:dep.txt"] * 2)
        self.assertEqual(self.events("archive"), [])

    def test_successful_review_reuses_receipts_after_supplemental_archive_interruption(self):
        self.env["CREW_FIXTURE_MODE"] = "passing"
        version, _ = self.start(code=89)
        running = self.state()
        status = self.cli("workflow", "status", "EX-1", code=0)
        self.assertIn("Interrupted stage archive-check-first", status)
        self.assertEqual(status.count("Recovery:"), 1)
        self.assertNotIn("verified", running)
        outcome = self.cli("workflow", "resume", "EX-1", "--retry-stage", "archive-check-first", code=1)
        self.assertIn("Fixture stopped at GitHub boundary", outcome)
        final = self.state()
        self.assertEqual(final["head"], final["verified"])
        self.assertEqual(final["version"], version)
        self.assertEqual(self.events("worker"), ["planning", "implementation", "verification"])
        self.assertEqual(self.events("archive"),
                         ["archive-units", "archive-check-first", "archive-check-first", "archive-check-second"])
        archives = [item for item in final["local"]["checks"] if "archiveHead" in item]
        self.assertEqual(len(archives), 3)
        self.assertTrue(all(item["archiveHead"] == final["head"] for item in archives))
        self.assertNotEqual(final["phase"], "done")
