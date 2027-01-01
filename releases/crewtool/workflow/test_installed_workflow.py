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
        (home / ".crewtool").mkdir()
        (home / ".crewtool/execution.json").write_text('{"corrections":1,"plans":2}')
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

    def package_pin(self):
        records = list((Path(self.env["HOME"]) / ".crewtool/repositories").glob("*.json"))
        self.assertEqual(len(records), 1)
        return records[0]

    def test_reviewed_package_transition_preserves_enrollment_and_checkpoint(self):
        self.cli("workflow", "/project-plan", "EX-1", code=0)
        state = self.state()
        pin = self.package_pin()
        enrollment = json.loads(pin.read_text(encoding="utf8"))
        prior = "bf9f7401533efa038d446cd75e44cfc416faabb74ec80af1c1336df19ffb1245"
        pin.write_text(json.dumps(dict(enrollment, install=prior)), encoding="utf8")
        self.assertIn("Run info", self.cli("workflow", "status", "EX-1", code=1))
        self.assertIn(f"transition-package {prior} {enrollment['install']}", self.cli("info", code=0))
        self.cli("transition-package", prior, "f" * 64, code=1)
        self.cli("transition-package", prior, enrollment["install"], code=0)
        self.assertEqual(json.loads(pin.read_text(encoding="utf8")), enrollment)
        self.assertEqual(self.state(), state)
        self.git("config", "--unset", "user.name")
        self.git("config", "--unset", "user.email")
        self.cli("workflow", "status", "EX-1", code=0)
        pin.write_text(json.dumps(dict(enrollment, install="0" * 64)), encoding="utf8")
        self.assertIn("original pinned package", self.cli("info", code=0))
        self.cli("transition-package", "0" * 64, enrollment["install"], code=1)

    def test_transition_from_interrupted_owner_predecessor_keeps_paused_evidence(self):
        self.env["CREW_FIXTURE_MODE"] = "writer-complete"
        version, _ = self.start(code=90)
        result = self.cli("workflow", "resume", "EX-1", code=1)
        self.assertIn("Fixture stopped at GitHub boundary", result)
        self.assertEqual(self.state()["verified"], self.state()["head"])
        self.cli("workflow", "pause", "EX-1", code=0)
        self.assertEqual(self.state()["approval"], version)
        self.assertTrue(self.state()["local"]["checks"])
        generation = json.loads((self.folder / "control.json").read_text())["generation"]

        def snapshot():
            return {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}

        before = snapshot()
        self.assertIn(self.folder / "execution.json", before)
        self.assertIn(self.folder / f"approved-{version}.json", before)
        pin = self.package_pin()
        enrollment = json.loads(pin.read_text(encoding="utf8"))
        prior = "17b4f6f4eecc5fbc841b856bbfd84f5f842a121e1dbc3c83ff583a6d066432b6"
        pin.write_text(json.dumps(dict(enrollment, install=prior)), encoding="utf8")
        candidate = enrollment["install"]
        self.assertIn(f"transition-package {prior} {candidate}", self.cli("info", code=0))
        self.cli("transition-package", prior, candidate, code=0)
        self.assertEqual(json.loads(pin.read_text(encoding="utf8")), enrollment)
        self.assertIn(f"unpause EX-1 {generation}", self.cli("workflow", "status", "EX-1", code=0))
        self.assertEqual(snapshot(), before)

    def test_built_package_replans_additive_published_contract(self):
        self.env["CREW_FIXTURE_MODE"] = "passing"
        approved, _ = self.start(code=89)
        state = self.state()
        tree = Path(state["worktree"])
        manifest = self.repo / ".crewtool/project.json"
        old = json.loads(manifest.read_text(encoding="utf8"))
        incompatible = dict(old, jobs=["Different hosted job"])
        manifest.write_text(json.dumps(incompatible), encoding="utf8")
        self.git("commit", "-am", "Incompatible fixture contract")
        self.git("push", str(self.root / "remote.git"), "main")
        target = self.git("rev-parse", "HEAD")
        self.assertIn("requires additive checks", self.cli(
            "workflow", "replan-on-target", "EX-1", approved, target, code=1))
        self.assertEqual(self.state()["approval"], approved)

        old["checks"]["third"] = {"command": ["python", "-B", "-c", "print('third passed')"]}
        manifest.write_text(json.dumps(old), encoding="utf8")
        self.git("commit", "-am", "Add a fixture archive check")
        self.git("push", str(self.root / "remote.git"), "main")
        target = self.git("rev-parse", "HEAD")
        self.git("merge", "--no-ff", "-m", "test: integrate target (EX-1)", target, cwd=tree)
        self.cli("workflow", "replan-on-target", "EX-1", approved, target, code=0)
        review = self.state()
        self.assertEqual(review["phase"], "review")
        self.assertIsNone(review["approval"])
        self.assertNotEqual(review["version"], approved)
        self.assertEqual(review["targetReplans"][-1]["approval"], approved)
        self.assertTrue((self.folder / ("approved-" + approved + ".json")).exists())

    def test_completed_native_writer_is_committed_without_replacement(self):
        self.env["CREW_FIXTURE_MODE"] = "writer-complete"
        version, _ = self.start(code=90)
        state = self.state()
        self.assertEqual(state["phase"], "implementation")
        output = self.cli("workflow", "resume", "EX-1", code=1)
        self.assertIn("Fixture stopped at GitHub boundary", output)
        final = self.state()
        self.assertEqual(final["approval"], version)
        self.assertEqual(final["verified"], final["head"])
        self.assertEqual(self.events("worker"), ["planning", "implementation", "verification"])
        self.assertNotEqual(state["head"], final["head"])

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
        self.assertIn("Recovery: extend-budget EX-1", status)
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
