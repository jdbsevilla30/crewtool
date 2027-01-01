"""Local integration tests. No live issue, model, push or PR."""

import base64
import hashlib
import json
import io
import os
import re
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import replace
from threading import Barrier, Event
from unittest.mock import patch
from types import SimpleNamespace
import run as w
import scheduler
import project_schema as schema

# Use the same capability classes as the installed planner under direct discovery.
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    import crewtool
    from setup import plan
    from workflow import capabilities as cap


def load_tests(loader, tests, pattern):
    # The published archive selects only test_run.py. Wider discovery already
    # includes these modules independently.
    if pattern == "test_run.py":
        import test_project
        import test_roster
        import test_routing
        for module in (test_project, test_roster, test_routing):
            tests.addTests(loader.loadTestsFromModule(module))
    return tests


class PackagedInteractionContractTests(unittest.TestCase):
    """Check shipped instructions; these do not simulate a live client or connector."""

    root = Path(__file__).resolve().parents[3]
    development = root / "plugins/crewtool"
    release = root / "releases/crewtool"
    packages = (development, release)

    def instructions(self, path):
        # Ignore Markdown code spans, wrapping and capitalization in prose.
        return " ".join(path.read_text(encoding="utf-8").replace("`", "").lower().split())

    def assert_terms(self, body, *terms):
        for term in terms:
            self.assertIn(term, body)

    def assert_sequence(self, body, *steps):
        for step in steps:
            _, match, body = body.partition(step)
            self.assertTrue(match, f"Missing or out-of-order step: {step}")

    def test_all_decision_entrypoints_reference_the_packaged_contract(self):
        for package in self.packages:
            guide = package / "skills/interaction.md"
            for path in ("skills/generate-roster/SKILL.md", "skills/project-plan/SKILL.md",
                         "skills/project-implement/SKILL.md", "skills/project-refine/SKILL.md",
                         "skills/report-issue/SKILL.md", ".agents/skills/project-plan/SKILL.md",
                         ".agents/skills/project-implement/SKILL.md"):
                with self.subTest(package=package, path=path):
                    skill = package / path
                    links = re.findall(r"\]\(([^)]*interaction\.md)(?:#[^)]*)?\)",
                                       skill.read_text(encoding="utf-8"))
                    self.assertEqual(len(links), 1)
                    self.assertFalse(Path(links[0]).is_absolute())
                    self.assertEqual((skill.parent / links[0]).resolve(strict=True), guide.resolve(strict=True))

    def test_shared_guide_and_host_boundaries(self):
        guide = "skills/interaction.md"
        self.assertEqual((self.development / guide).read_text(encoding="utf-8"),
                         (self.release / guide).read_text(encoding="utf-8"))
        body = self.instructions(self.development / guide)
        self.assert_terms(body, "resolve deterministic inputs", "ask only", "invalid", "ambiguous",
                          "incomplete", "low-confidence", "material decision", "valid alternatives",
                          "recommended valid option first", "explain briefly why", "batch independent questions",
                          "validate the answer", "never switch modes", "stop at the existing checkpoint",
                          "do not ask during unattended automation", "blocker and resumption action",
                          "preserve terminal outcomes", "do not restart completed work",
                          "recommendation is not approval", "matching saved approval", "fresh decision")
        self.assert_sequence(body, "prefer", "native interactive question tool", "host and current mode",
                             "unavailable or prohibited", "numbered options", "numbered reply", "custom input")

    def test_roster_and_refinement_clarify_only_material_gaps(self):
        for package in self.packages:
            with self.subTest(package=package):
                roster = self.instructions(package / "skills/generate-roster/SKILL.md")
                self.assert_terms(roster, "configured default", "deterministically before dispatch",
                                  "clarify only the unresolved material input", "evidence-backed valid alternatives",
                                  "do not infer a project from a title", "--ready-state", "unresolved selector",
                                  "clarify before a new invocation", "sanitized error", "without a worker")
                refine = self.instructions(package / "skills/project-refine/SKILL.md")
                self.assert_terms(refine, "clarify only material", "batch independent questions",
                                  "tier recommendation is not approval", "do not edit code")

    def test_planning_and_implementation_decisions(self):
        for package in self.packages:
            for entry in ("skills", ".agents/skills"):
                with self.subTest(package=package, entry=entry):
                    plan = self.instructions(package / entry / "project-plan/SKILL.md")
                    implement = self.instructions(package / entry / "project-implement/SKILL.md")
                    for body in (plan, implement):
                        self.assert_sequence(body, "eligible tiers", "recommend", "short reason",
                                             "explicit selection", "eligible tier", "exact displayed brief",
                                             "authorizes", "existing runner")
                        self.assert_terms(body, "recommendation", "highlight", "stale reply",
                                          "ambiguous answer", "does not authorize")
                        self.assertRegex(body, r"reuse (?:a )?matching saved (?:decision|approval)")
                    self.assert_terms(plan, "clarify only material planning gaps", "batching independent questions",
                                      "full version", "guarded is the only eligible tier", "project-implement",
                                      "changed brief", "fresh", "saved decision")
                    self.assert_terms(implement, "unresolved material decisions", "pending review",
                                      "exact brief and version", "handed off from project-plan", "resume")
                    if package == self.release:
                        self.assert_terms(plan, "never approve from planning", "recorded tier")
                        self.assert_terms(implement, "revised brief", "fresh approval", "saved approval",
                                          "saved tier changes or becomes ineligible")

    def test_roster_boundary_clarifies_unresolved_inputs_before_mutation(self):
        import roster
        from test_roster import Linear, PID

        api = Linear()
        with patch.object(roster.run, "linear", side_effect=api) as transport:
            self.assertEqual(roster.resolve(PID)["id"], PID)
            self.assertEqual(transport.call_args.kwargs["filter"], {"id": {"eq": PID}})
            self.assertEqual(api.writes, [])
            with self.assertRaisesRegex(ValueError, "--ready-state"):
                roster.generate(None, PID, None, ready="Doing")
            self.assertEqual(api.writes, [])
            for projects in ([], api.projects * 2):
                api.projects = projects
                with self.assertRaisesRegex(ValueError, "Missing or ambiguous Linear project.*--project"):
                    roster.generate(None, PID, None)
                self.assertEqual(api.writes, [])
            api.fail.add(roster.PROJECTS)
            with self.assertRaisesRegex(ValueError, "project lookup.*retry") as error:
                roster.generate(None, PID, None)
            self.assertNotIn("private transport detail", str(error.exception))
            self.assertEqual(api.writes, [])

    def test_reporting_instructions_bind_and_resume_without_inventing_receipts(self):
        for package in self.packages:
            with self.subTest(package=package):
                report = self.instructions(package / "skills/report-issue/SKILL.md")
                self.assert_terms(report, "reuse matching investigation evidence", "clarify only material",
                                  "batching independent questions", "explicit human approval",
                                  "complete displayed draft and destination", "resume the existing host pending step",
                                  "changed draft or destination", "fresh approval", "across retries and handoffs",
                                  "never create a parallel filing journal", "fabricate a receipt")
                if package == self.release:
                    self.assert_sequence(report, "confirm enrollment", "explicit human approval",
                                         "intake claim draft_file", "only create-once", "single connector call",
                                         "intake list", "intake status intent", "on reconcile",
                                         "does not authorize a new create", "intake receipt intent key url backlog",
                                         "specs/features/", "intake exported intent", "if export fails",
                                         "resume from the confirmed receipt", "done checkpoint")
                else:
                    self.assert_terms(report, "connector/reconciliation flow")
                    self.assert_sequence(report, "after approval", "linear save_issue", "create mode once",
                                         "uncertain submission", "reconcile by searching linear",
                                         "confirmed creation", "specs/features/", "if export fails",
                                         "resume from the confirmed ticket", "without creating another")


class RepositoryRootTests(unittest.TestCase):
    def test_release_worker_contract(self):
        # Both packages import modules named run and scheduler. Isolate discovery.
        import subprocess

        release = Path(__file__).resolve().parents[3] / "releases/crewtool"
        command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "workflow",
                   "-p", "test_worker_instructions.py"]
        result = subprocess.run(command, cwd=release, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr, r"(?m)^Ran [1-9][0-9]* tests? in ")
        print("Release worker instruction tests passed", flush=True)

    def test_repository_root_discovery(self):
        """Run the required root suite inside the same verified source archive."""
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[3]
        command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=120)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertRegex(output, r"(?m)^Ran [1-9][0-9]* tests? in ")
        print("Root suite passed: python -B -m unittest discover -s tests", flush=True)
        print(output, end="", flush=True)


class InstructionOwnership(unittest.TestCase):
    def clear_cache(self):
        w.packaged_worker_text.cache_clear()
        w.phase_instructions.cache_clear()

    def setUp(self):
        self.clear_cache()
        self.addCleanup(self.clear_cache)
        self.root = Path(__file__).resolve().parents[3]
        self.worker = Path(w.__file__).with_name("worker.md").read_text(encoding="utf8")
        self.config = SimpleNamespace(command="python check.py", cwd="src", jobs=["Target CI"],
                                      checks=(), changelog="NEWS.md", guidance="Use the target style.",
                                      digest="published")
        self.state = dict(key="EX-1", base="base", head="head", approval="version", inputs="ticket",
                          revision=1, phase="verification", target="main", worktree="assigned")

    def test_documented_boundary_and_operator_entries(self):
        rules = (self.root / "AGENTS.md").read_text(encoding="utf8")
        audit = (self.root / "README.md").read_text(encoding="utf8")
        self.assertIn("published project rules take precedence", rules)
        self.assertIn("cannot grant approval", rules)
        for package in ("plugins/crewtool", "releases/crewtool"):
            self.assertIn(package, rules)
            self.assertIn(package, audit)
            skills = self.root / package / "skills"
            plan, edit, refine = [(skills / ("project-" + name) / "SKILL.md").read_text(encoding="utf8")
                                  for name in ("plan", "implement", "refine")]
            self.assertIn("workflow /project-plan KEY", plan)
            self.assertIn("Never enable, edit, approve or publish", plan)
            self.assertIn("workflow approve KEY FULL_VERSION TIER", edit)
            self.assertIn("recorded eligible", edit)
            self.assertIn("worktree assigned by the runner", edit)
            self.assertIn("read-only", refine)
            self.assertIn("acceptance IDs", refine)
            for entry in (plan, edit, refine):
                self.assertNotIn("pendingArchive", entry)
                self.assertNotIn("archive-receipt", entry)
        for term in ("worker.md", "test_worker_instructions.py", "transition-package", "legacy"):
            self.assertIn(term, audit)

    def test_configured_phases_and_published_target_rules(self):
        real_read = Path.read_text
        with (patch.object(w, "project_config", return_value=self.config),
              patch.object(w, "git", side_effect=AssertionError("unexpected native lookup")),
              patch.object(Path, "read_text", autospec=True, side_effect=real_read) as read):
            plan = w.phase_instructions("base", "configured", "planning")
            revise = w.phase_instructions("base", "configured", "planning", revision=True)
            edit = w.phase_instructions("base", "configured", "implementation")
            draft = w.phase_instructions("base", "configured", "implementation", draft=True)
            proof = w.phase_instructions("base", "configured", "verification")
        self.assertEqual([call.args[0].name for call in read.call_args_list], ["worker.md"])
        for prompt in (plan, revise, edit, draft, proof):
            self.assertIn("Use the target style.", prompt)
            self.assertIn("changelog at NEWS.md", prompt)
            self.assertNotIn("CHANGELOG.md", prompt)
        self.assertIn("python check.py from src", plan)
        self.assertIn("Target CI", plan)
        self.assertIn("Guarded verification and manual merge", plan)
        self.assertNotIn("verbatim", plan)
        self.assertIn("verbatim", revise)
        self.assertIn("Edit approved paths", edit)
        self.assertNotIn("Edit approved paths", draft)
        self.assertIn("full approved diff", draft)
        self.assertIn("Commit:", draft)
        self.assertNotIn("pendingArchive", edit)
        self.assertIn("pendingArchive.command", proof)
        self.assertIn("risk, rollback", proof)
        self.assertNotIn("Commit:", proof)
        self.assertNotIn("## Delivery", self.worker)

    def test_configured_rules_do_not_relax_approval_or_scope(self):
        with patch.object(w, "crewtool_profile", return_value="configured"):
            with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                w.approve_review(None, dict(phase="review", version="approved", plan={"paths": ["a"]}),
                                 "other", "guarded")
            self.assertTrue(w.allowed_paths(["a"], ["a"], "guarded"))
            self.assertFalse(w.allowed_paths(["b"], ["a"], "guarded"))
            self.assertFalse(w.allowed_paths(["a"], ["a"], "guided"))
            self.assertFalse(w.allowed_paths([w.project.MANIFEST], [w.project.MANIFEST], "guarded"))
            w.validate_title("EX-1 Follow target style", "EX-1")
            with self.assertRaises(RuntimeError):
                w.validate_title("Missing key", "EX-1")

    def test_native_fallback_limits_pinned_reference_to_tiers(self):
        guide = "# Reference\n## Verification tiers\nTier rule\n### Hosted authorization\nOperator steps"
        with patch.object(w, "crewtool_profile", return_value=None), patch.object(
                w, "git", side_effect=["Pinned skill", guide]) as git:
            prompt = w.phase_instructions("base", None, "verification")
            self.assertIn("Pinned skill", prompt)
            self.assertEqual(git.call_args_list[0].args, ("show", "base:.agents/skills/project-implement/SKILL.md"))
            self.assertIn("Tier rule", prompt)
            self.assertNotIn("Operator steps", prompt)

    def test_native_planning_recovery_requires_matching_active_sections(self):
        result = dict(ok=True, report="AC1", criteria=["AC1"], paths=["edit.txt"],
                      impact="logic", reason="Fixture", units=True, hosted=False, render="", interaction="")
        for revision in (False, True):
            for historical in (False, True):
                state = dict(self.state, phase="planning")
                if revision:
                    state.update(revisionFrom={"phase": "review"}, feedback="revise", plan={})
                ledger = w.stages.Recovery(None, state, lambda *_: None, str)
                with (self.subTest(revision=revision, historical=historical),
                      patch.object(w, "crewtool_profile", return_value=None),
                      patch.object(w, "agent_environment", return_value="host") as environment,
                      patch.object(w, "packaged_worker_text", return_value=self.worker) as source,
                      patch.object(w, "session", return_value=result) as session):
                    def plan():
                        return w.planning_review(None, state, {}, "", ledger)

                    if historical:
                        # Frozen native layout before the packaged digest was added.
                        old = ["EX-1", "base", "head", "version", None, "ticket", 1, None, None,
                               w.PRIOR_PLANNING_PRODUCERS[0], "host", state.get("feedback")]
                        ledger.run("planning-review", old, lambda: result)
                    else:
                        self.assertEqual(plan(), result)
                        session.assert_called_once()
                        session.reset_mock()
                    inactive = "Implementation" if revision else "Revision"
                    source.return_value = self.worker.replace("## " + inactive, "## " + inactive + "\nUnused")
                    self.assertEqual(plan(), result)
                    session.assert_not_called()
                    record = state["stages"]["planning-review"]
                    record["result"] = {}
                    with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                        plan()
                    record["result"] = result
                    active = "Revision" if revision else "Npm planning"
                    source.return_value = self.worker.replace("## " + active, "## " + active + "\nNew rule")
                    session.return_value = dict(result, report="AC1 updated")
                    self.assertEqual(plan()["report"], "AC1 updated")
                    session.assert_called_once()
                    environment.return_value = "other"
                    plan()
                    self.assertEqual(session.call_count, 2)

    def test_native_completed_reviews_track_only_selected_worker_text(self):
        for name, active, inactive in (
            ("implementation-review", "Implementation", "Npm draft review"),
            ("draft-review", "Npm draft review", "Implementation"),
            ("draft-repair", "Implementation", "Npm draft review"),
            ("verification-review", "Npm verification", "Publication assessment"),
        ):
            phase = "verification" if name == "verification-review" else "implementation"
            state = dict(self.state, phase=phase, repairDraft=name == "draft-repair")
            draft = name == "draft-review"
            extra = ("seal" if name.startswith("draft") else None, [])
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            with (self.subTest(stage=name), patch.object(w, "crewtool_profile", return_value=None),
                  patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
                def inputs():
                    return w.stage_input(state, "host", *extra, draft=draft)

                gate = w.stage_input(state, "host", worker=False)
                ledger.run(name, inputs(), lambda: "saved")
                source.return_value = self.worker.replace("## " + inactive, "## " + inactive + "\nUnused")
                self.assertEqual(ledger.run(name, inputs(), self.fail), "saved")
                source.return_value = self.worker.replace("## " + active, "## " + active + "\nNew rule")
                self.assertIsNone(ledger.completed(name, inputs()))
                self.assertEqual(ledger.run(name, inputs(), lambda: "fresh"), "fresh")
                self.assertEqual(w.stage_input(state, "host", worker=False), gate)

    def test_packaged_npm_skips_operator_skills_and_procedures(self):
        with (patch.object(w, "git", side_effect=AssertionError("unexpected native lookup")),
              patch.object(Path, "read_text", autospec=True, side_effect=Path.read_text) as read):
            plan = w.phase_instructions("base", "guarded-npm", "planning")
            edit = w.phase_instructions("base", "legacy", "implementation")
            draft = w.phase_instructions("base", "legacy", "implementation", draft=True)
            proof = w.phase_instructions("base", "guarded-npm", "verification")
        self.assertEqual([call.args[0].name for call in read.call_args_list], ["worker.md"])
        self.assertIn("Guarded is the only approval tier", plan)
        self.assertIn(w.policy.COMPARISON, edit)
        self.assertIn("Edit approved paths", edit)
        self.assertNotIn("Edit approved paths", draft)
        self.assertIn("reviewDraft", draft)
        self.assertIn("publication assessment", proof)
        self.assertIn("risks, rollback, results and limitations", proof)
        self.assertNotIn("pendingArchive", proof)
        for prompt in (plan, edit, draft, proof):
            self.assertNotIn("attest-guarded", prompt)
            self.assertNotIn("resume KEY", prompt)

    def test_packaged_npm_planning_reuses_previous_receipt_only_for_matching_instructions(self):
        # Legacy skill and usage digest before the routing documentation changed (3452a35).
        legacy = "10ede705f1655e029d8784b83792260ec401a781838e5d93f6918f7251a8ac2d"
        for profile, previous in (("guarded-npm", w.PREVIOUS_NPM_PLAN), ("legacy", legacy)):
            state = dict(self.state, phase="planning")
            producer = ["planning-review", w.PLANNING_REVIEW_CONTRACT]
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            with self.subTest(profile=profile), patch.object(w, "crewtool_profile", return_value=profile):
                inputs = w.stage_input(state, "host", None, producer=producer)
                old = [*inputs[:-1], previous]
                ledger.reconcile("planning-review", old, "saved")
                self.assertEqual(w.stage_input(state, "host", None, producer=producer), old)
                self.clear_cache()
                with patch.object(w, "packaged_worker_text", return_value=self.worker.replace(
                        "Recommend an eligible tier", "Different planning instructions")):
                    self.assertNotEqual(w.stage_input(state, "host", None, producer=producer), old)
                self.clear_cache()

    def test_legacy_reviews_from_integrated_base(self):
        def section(title):
            return self.worker.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0].strip()

        # Frozen stage_input checksums from 5599148b for self.state and the extras below.
        # Archive tests have no Git history and must not derive receipts from the new runner.
        # The integrated recovery and tier policies changed. Exercise the original
        # receipt only with the matching historical producer, never the live one.
        historical = [
            "c77ae1d54fd1eea16c1ad30de91c19174f515f28725e6725a2fe26ceb57aa0bb",
            "5d8a145b0578cf1c1144770468ac858b148b429ac88f124f5ce8b62047756059",
            "5a6d4b037fc077d08b22d14ab252def5d3c42445ba3d9839057827b20d73d2e1",
            "837f16ca64dac8393d10ff1ad94184686b5ffef264f902241ed401feaefa855d",
        ]
        cases = (
            ("planning", (None,), "434351b3c49d0a68c71d20c71129748695f28033f1f5e59444e9ee9444329035"),
            ("planning", ("feedback",), "2042610c5d04289eb9e588996309c4d0459c8662ec49e0d605d7911cd8c7bbaf"),
            ("implementation", (None, []), "da586a1602e9e5e1597eace532e37a912f6be38c111043e874314698da8566da"),
            ("implementation", ("draft", []), "ece737258720943b6bfa1e6f667d1c08855049ccba95a1012df12459fe4aefc2"),
            ("verification", (None, ["units"]), "b2948a6348e1337078f1e156fb7591bcb5e3db4553affe803ab376d040c49078"),
        )
        for phase, extra, fingerprint in cases:
            with self.subTest(phase=phase, extra=extra), patch.object(w, "crewtool_profile", return_value="legacy"):
                draft = extra[0] == "draft"
                name = "draft-review" if draft else phase + "-review"
                producer = ["planning-review", w.PLANNING_REVIEW_CONTRACT] if phase == "planning" else None
                record = dict(input=fingerprint, status="completed", result="saved",
                              resultDigest=w.stages.checksum("saved"))
                state = dict(self.state, phase=phase, stages={name: record})
                if extra[0] == "feedback":
                    state["revisionFrom"] = {"phase": "review"}
                ledger = w.stages.Recovery(None, state, lambda *_: None, str)
                if producer is None:
                    current = w.stage_input(state, "host", *extra, draft=draft)
                    self.assertIsNone(ledger.completed(name, current))
                    producer = historical
                original = self.worker
                if phase == "implementation" and not draft:
                    self.assertIsNone(ledger.completed(name, w.stage_input(state, "host", *extra, producer=producer)))
                    original = original[:original.index("For corrections, report")] + original[
                        original.index("Edit approved paths"):]
                with patch.object(w, "packaged_worker_text", return_value=original):
                    inputs = w.stage_input(state, "host", *extra, producer=producer, draft=draft)
                self.assertEqual(ledger.run(name, inputs, self.fail), "saved")
                with patch.object(w, "packaged_worker_text", return_value=self.worker.replace(
                        "## Common", "## Common\nChanged rule")):
                    changed = w.stage_input(state, "host", *extra, producer=producer, draft=draft)
                    self.assertIsNone(ledger.completed(name, changed))

                # Both variants used the same whole-file receipt. Selecting the other
                # variant's exact text must still invalidate the completed review.
                if phase == "planning" and not state.get("revisionFrom"):
                    planning = section("Npm planning")
                    edited = self.worker.replace(planning, planning + "\n\n" + section("Revision"))
                    alternate = w.phase_instructions("base", "legacy", phase, revision=True)
                elif phase == "implementation" and not draft:
                    edited = self.worker.replace(section("Implementation"), section("Npm draft review"))
                    alternate = w.phase_instructions("base", "legacy", phase, draft=True)
                else:
                    continue
                with patch.object(w, "packaged_worker_text", return_value=edited):
                    self.assertEqual("\n\n".join(w.worker_sections("legacy", phase, False, False)), alternate)
                    changed = w.stage_input(state, "host", *extra, producer=producer)
                    self.assertIsNone(ledger.completed(name, changed))
                    self.assertEqual(ledger.run(name, changed, lambda: "fresh"), "fresh")

    def test_only_active_guidance_invalidates_saved_review(self):
        state = self.state
        ledger = w.stages.Recovery(None, state, lambda *_: None, str)
        with (patch.object(w, "crewtool_profile", return_value="configured"),
              patch.object(w, "project_contract", return_value=self.config),
              patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
            baseline = w.stage_input(state, "host")
            gate = w.stage_input(state, "host", worker=False)
            ledger.reconcile("verification-review", baseline, "saved")
            source.return_value = self.worker.replace("Edit approved paths", "Edit paths")
            result = ledger.run("verification-review", w.stage_input(state, "host"), self.fail)
            self.assertEqual(result, "saved")
            source.return_value = self.worker.replace("risk, rollback", "rollback")
            self.assertIsNone(ledger.completed("verification-review", w.stage_input(state, "host")))
            self.assertEqual(w.stage_input(state, "host", worker=False), gate)
            edit = dict(state, phase="implementation")
            self.assertNotEqual(w.stage_input(edit, "host"), w.stage_input(edit, "host", draft=True))
            plan = dict(state, phase="planning")
            self.assertNotEqual(w.stage_input(plan, "host"),
                                w.stage_input(dict(plan, revisionFrom={"phase": "review"}), "host"))

    def test_reference_edits_reuse_packaged_reviews(self):
        original = Path.read_text

        def updated(path, *args, **kwargs):
            text = original(path, *args, **kwargs)
            return text + "\nNew operator step" if path.name in ("usage.md", "SKILL.md") else text

        for profile in (None, "configured", "legacy", "guarded-npm"):
            state = dict(self.state)
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            with (self.subTest(profile=profile), patch.object(w, "crewtool_profile", return_value=profile),
                  patch.object(w, "project_contract", return_value=self.config)):
                ledger.reconcile("verification-review", w.stage_input(state, "host"), "saved")
                self.clear_cache()
                with patch.object(Path, "read_text", updated):
                    self.assertEqual(ledger.run("verification-review", w.stage_input(state, "host"), self.fail),
                                     "saved")

    def test_previous_configured_receipt_requires_matching_active_text_and_environment(self):
        state = self.state
        ledger = w.stages.Recovery(None, state, lambda *_: None, str)
        with (patch.object(w, "crewtool_profile", return_value="configured"),
              patch.object(w, "project_contract", return_value=self.config),
              patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
            # Recreate the historical prompt before the finding rules were added.
            prior = self.worker[:self.worker.index("Group findings by acceptance")] + self.worker[
                self.worker.index("Use the `code-defect` blocker"):]
            source.return_value = prior
            old = w.stage_input(state, "host")
            old[9][0] = w.PREVIOUS_RUNNER
            old[14] = w.PREVIOUS_WORKER
            ledger.reconcile("verification-review", old, "saved")
            self.assertEqual(w.stage_input(state, "host"), old)
            self.assertNotEqual(w.stage_input(state, "other"), old)
            source.return_value = self.worker
            self.assertNotEqual(w.stage_input(state, "host"), old)
            source.return_value = prior.replace("pendingArchive.command", "different.command")
            self.assertNotEqual(w.stage_input(state, "host"), old)


class LinearReadinessTests(unittest.TestCase):
    def setUp(self):
        self.key = "EX-7"
        self.config = SimpleNamespace(states=("Todo", "Building", "Shipped"), digest="fixture")
        self.states = [dict(id=kind, name=name, type=kind) for name, kind in zip(
            self.config.states, ("unstarted", "started", "completed"))]
        page = dict(hasNextPage=False)
        self.issue = dict(identifier=self.key, title="Example", assignee=dict(id="owner"),
                          state=dict(name="Todo", type="unstarted"),
                          comments=dict(nodes=[], pageInfo=page), inverseRelations=dict(nodes=[], pageInfo=page),
                          team=dict(key="EX", states=dict(nodes=self.states, pageInfo=page)))

    def test_unenrolled_preflight_requires_deliberate_setup(self):
        repo = Path.cwd() / "fixture-checkout"
        args = ["--repo", str(repo)]
        with (
            patch.object(crewtool, "checkout", return_value=(repo, repo, "example/project")),
            patch.object(crewtool, "enrollment") as enrollment,
            patch.object(crewtool, "save") as save,
            patch.object(crewtool.subprocess, "call") as dispatch,
        ):
            enrollment.return_value.is_file.return_value = False
            with self.assertRaises(ValueError) as failure:
                crewtool.main([*args, "workflow", "preflight", self.key])
            for part in ("not enrolled", "info", "enable --profile <profile>", str(repo)):
                self.assertIn(part, str(failure.exception))
            save.assert_not_called()
            dispatch.assert_not_called()
            with patch.object(crewtool, "git"), patch.object(crewtool, "install_digest", return_value="pin"), \
                    redirect_stdout(io.StringIO()) as output:
                crewtool.main([*args, "enable", "--profile", "configured", "--target", "trunk"])
            save.assert_called_once()
            for part in ("origin/trunk", "first linearStates", "unstarted", "label", "workflow preflight KEY"):
                self.assertIn(part, output.getvalue())
            dispatch.assert_not_called()

    def test_published_mapping_is_reused_and_can_change_between_tickets(self):
        setup = dict(version=1, stack="configured")
        defaults = dict(test=["npm", "test"], workflow="checks.yml", jobs=["Tests"])
        existing = dict(defaults, linearStates=list(self.config.states))
        reused = schema.publish_project(setup, existing)
        changed = schema.publish_project(dict(setup, project=dict(linearStates=["Next", "Building", "Shipped"])),
                                         reused)
        self.assertEqual(reused, existing)
        self.assertEqual(changed["linearStates"][1:], existing["linearStates"][1:])
        for manifest, ready in ((defaults, "Ready for AI"), (reused, "Todo"), (changed, "Next")):
            raw = schema.serialize_project(manifest)
            entries = [{w.project.MANIFEST: "100644 blob manifest", w.project.GUIDANCE: None},
                       {".github/workflows/checks.yml": "100644 blob workflow"}]
            with patch.object(w.implementation, "entries", side_effect=entries), \
                    patch.object(w.policy, "git_bytes", side_effect=[str(len(raw)).encode(), raw]):
                config = w.project.load("published")
            self.issue["team"]["states"]["nodes"] = [
                dict(name=name, type=kind) for name, kind in zip(config.states, ("unstarted", "started", "completed"))]
            self.issue["state"]["name"] = ready
            with (
                self.subTest(ready=ready),
                patch.dict(os.environ, CREWTOOL_PROFILE="configured", CREWTOOL_TARGET="trunk"),
                patch.object(w, "launcher_preflight", return_value="published"),
                patch.object(w, "project_config", return_value=config) as load,
                patch.object(w, "linear", return_value=dict(issue=self.issue)) as linear,
                redirect_stdout(io.StringIO()) as output,
            ):
                with patch.object(sys, "argv", ["run.py", "preflight"]):
                    w.main()
                linear.assert_not_called()
                self.assertIn(f"origin/trunk: {ready!r}", output.getvalue())
                with patch.object(sys, "argv", ["run.py", "preflight", self.key]):
                    w.main()
                load.assert_called_with("published")
                self.assertRegex(linear.call_args.args[0], r"team\s*\{\s*key\s+states")
                self.assertIn("passed Linear intake checks", output.getvalue())
                self.assertEqual(w.check_intake(self.issue, self.key, config), ready)
        self.issue["state"]["name"] = "Todo"
        with self.assertRaisesRegex(w.stages.StageFailed, "Move EX-7 to 'Next'"):
            w.check_intake(self.issue, self.key, config)

    def test_invalid_team_mapping_precedes_ticket_correction_and_queue_writes(self):
        self.issue.update(state=dict(name="Backlog", type="backlog"), labels=dict(nodes=[dict(name="Todo")]))
        args = SimpleNamespace(key=self.key, auto_merge=False, parallel=1)
        for kinds, reason, correction in (
            ([], "missing. A label", "Add 'Todo'"),
            (["unstarted", "started"], "duplicate", "Rename duplicates"),
            (["backlog"], "type 'backlog'", "Correct the type"),
            (["unstarted"], "requires the unstarted status", "Move EX-7 to 'Todo'"),
        ):
            self.issue["team"]["states"]["nodes"] = [dict(name="Todo", type=k) for k in kinds] + self.states[1:]
            with (
                self.subTest(kinds=kinds),
                patch.dict(os.environ, CREWTOOL_PROFILE="configured"),
                patch.object(w, "linear", return_value=dict(issue=self.issue)),
                patch.object(w, "origin", return_value="example/project"),
                patch.object(w, "fetch_main", return_value="published"),
                patch.object(w, "project_config", return_value=self.config),
                patch.object(w, "save") as save,
                self.assertRaises(w.stages.StageFailed) as failure,
            ):
                scheduler.queued(Path("unused"), args, {})
            save.assert_not_called()
            error = failure.exception
            self.assertEqual((error.category, error.action), ("tracker", "preflight EX-7"))
            for part in ("Team EX", "unstarted", "'Todo'", "EX-7 is in 'Backlog'", reason):
                self.assertIn(part, str(error))
            self.assertIn(correction, error.recommendation)
            self.assertEqual("published target" in error.recommendation, kinds != ["unstarted"])

    def test_intake_verifies_team_ticket_type_and_assignment(self):
        self.issue["team"]["key"] = "OTHER"
        with self.assertRaisesRegex(w.stages.StageFailed, "team EX.*team OTHER"):
            w.check_intake(self.issue, self.key, self.config)
        self.issue["team"]["key"] = "EX"
        self.issue["state"]["type"] = "started"
        with self.assertRaisesRegex(w.stages.StageFailed, "started.*requires the unstarted"):
            w.check_intake(self.issue, self.key, self.config)
        self.issue["state"]["type"] = "unstarted"
        self.issue["assignee"] = None
        with self.assertRaisesRegex(RuntimeError, "Unassigned"):
            w.check_intake(self.issue, self.key, self.config)

    def test_legacy_queue_checks_only_the_default_ready_mapping_before_fetch(self):
        self.issue["state"]["name"] = "Ready for AI"
        self.issue["team"]["states"]["nodes"] = [dict(name="Ready for AI", type="unstarted")]
        self.assertEqual(w.check_intake(self.issue, self.key, None), "Ready for AI")
        self.issue["team"]["states"]["nodes"].clear()
        with (
            patch.dict(os.environ, CREWTOOL_PROFILE="legacy"),
            patch.object(w, "ticket", return_value=self.issue),
            patch.object(w, "fetch_main") as fetch,
            self.assertRaisesRegex(w.stages.StageFailed, "Ready for AI.*missing") as failure,
        ):
            scheduler.queued(Path("unused"), SimpleNamespace(key=self.key), {})
        self.assertNotIn("linearStates", failure.exception.recommendation)
        self.assertEqual(failure.exception.action, "/project-plan EX-7")
        fetch.assert_not_called()


class ConfiguredRuntimeTests(unittest.TestCase):
    def test_configured_runner_uses_guarded_routes_and_archived_evidence(self):
        self.run_configured_ticket(advanced_review=True)

    def test_delivery_summary_override_does_not_start_another_worker(self):
        self.run_configured_ticket(summary_route=True)

    def test_localized_finding_precedes_the_only_full_suite(self):
        self.run_configured_ticket(scenario="localized")

    def test_unrelated_correction_still_needs_the_final_suite(self):
        self.run_configured_ticket(scenario="unrelated")

    def test_interrupted_correction_hits_the_approval_limit_on_the_next_rejection(self):
        self.run_configured_ticket(scenario="rework-limit")

    def test_replan_recovers_an_interrupted_fast_forward_and_requires_fresh_approval(self):
        self.run_configured_ticket(replan=True)

    def test_required_archive_checks_reach_review_and_delivery_after_retry(self):
        self.run_configured_ticket(additional=True)

    def test_archive_drift_after_lost_push_reply_recovers_before_pr_creation(self):
        self.run_configured_ticket(interrupted_push=True)

    def run_configured_ticket(self, *, replan=False, scenario="normal", baseline=False, additional=False,
                              interrupted_push=False, summary_route=False, advanced_review=False):
        allowance = patch.dict(w.execution.DEFAULTS, plans=2, corrections=1)
        allowance.start()
        self.addCleanup(allowance.stop)
        implementation_blocked = replan
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        root = Path(temporary.name).resolve()
        repo = root / "target"
        repo.mkdir()
        os.chdir(repo)
        w.git("init", "-b", "trunk")
        w.git("config", "user.name", "Fixture")
        w.git("config", "user.email", "fixture@example.test")
        w.git("config", "commit.gpgsign", "false")
        Path(".crewtool").mkdir()
        Path(".github/workflows").mkdir(parents=True)
        Path(".github/workflows/probe.yml").write_text("on: pull_request\n")
        config = dict(test=["python", "-B", "probe.py"], workflow="probe.yml", jobs=["Probe"],
                      linearStates=["Todo", "Building", "Shipped"])
        Path(".crewtool/project.json").write_text(json.dumps(config))
        Path("probe.py").write_text("print('old')\n")
        Path("notes.md").write_text("old\n")
        w.git("add", ".")
        w.git("commit", "-m", "Fixture")
        if additional:
            benchmark_base = w.head()
            Path("checks").mkdir()
            Path("checks/compare.py").write_text(
                "import os\nfrom pathlib import Path\n"
                "assert Path(os.environ['CREWTOOL_BASELINE'], 'probe.py').read_text().strip() == \"print('old')\"\n"
                "assert Path('../probe.py').read_text().strip() == \"print('verified probe')\"\n"
                f"assert os.environ['CREWTOOL_BASELINE_REVISION'] == '{benchmark_base}'\n"
                "assert len(os.environ['CREWTOOL_SOURCE_REVISION']) == 40\n"
                "assert 'LINEAR_API_KEY' not in os.environ\n"
                "print('matched comparison')\n",
                encoding="utf8")
            config["checks"] = {
                "standalone": {"command": ["python", "-B", "-c", "print('standalone passed')"]},
                "comparison": {"command": ["python", "-B", "compare.py"], "cwd": "checks",
                               "baseline": benchmark_base, "required": False},
                "unselected": {"command": ["python", "-B", "unexpected.py"], "required": False},
            }
            Path(".crewtool/project.json").write_text(json.dumps(config))
            w.git("add", ".")
            w.git("commit", "-m", "Publish required evidence checks")
        base = w.head()
        remote = root / "remote.git"
        w.git("clone", "--bare", ".", str(remote))
        w.git("remote", "add", "origin", str(remote))
        route = root / "routes.json"
        tasks = {"delivery-summary": {}} if summary_route else {}
        if advanced_review:
            tasks["verification-review"] = {"minimum": "advanced"}
        route.write_text(json.dumps({"tasks": tasks}))
        key = "EX-7"
        states = [dict(name=name, type=kind, id=kind)
                  for name, kind in zip(config["linearStates"], ("unstarted", "started", "completed"))]
        issue = dict(identifier=key, id="7", url="fixture", title="Probe", description="AC1 probe",
                     comments=dict(nodes=[]), inverseRelations=dict(nodes=[]), assignee=dict(id="user"),
                     state=dict(name="Todo", type="unstarted"), team=dict(states=dict(nodes=states)))
        folder = repo / ".git/ticket-runs" / key
        phases = []
        archive_calls = []
        real_archive = w.archive_units

        def run_archive(revision, *args, **kwargs):
            check = kwargs.get("check")
            name = check.name if check else "units"
            if additional and name == "comparison" and name not in archive_calls:
                archive_calls.append(name)
                raise w.stages.StageFailed("Fixture interrupted before comparison", category="timeout")
            archive_calls.append(name)
            return real_archive(revision, *args, **kwargs)

        def update(_query, **values):
            self.assertEqual(values["state"], "started")
            issue["state"] = dict(name="Building", type="started")
            return dict(issueUpdate=dict(success=True))

        def execute(args, prompt, env, log):
            self.assertNotIn("LINEAR_API_KEY", env)
            job = json.loads(prompt.rsplit("\n\n", 1)[-1])
            phase = job["phase"]
            phases.append(phase)
            self.assertEqual(Path.cwd(), root / "target-worktrees" / key)
            result = dict(ok=True, paths=[], report="Verified probe", escalation="")
            if phase == "planning":
                self.assertEqual(job["availableTiers"], ["guarded"])
                result.update(report="AC1 probe", paths=["probe.py", "notes.md"], criteria=["AC1"],
                              units=True, hosted=True, impact="logic", reason="Probe behavior",
                              render="", interaction="")
                if additional:
                    result["archiveChecks"] = ["comparison"]
            if phase in ("implementation", "verification"):
                self.assertEqual(job["approval"], scheduler.read(folder)["approval"])
                result["context"] = dict(inspected=["probe.py"], dependencies=[], symbols=[],
                                         decisions=[], components=[], expansion="", blocker="", resolution="")
            if phase == "implementation":
                self.assertEqual(issue["state"]["name"], "Building")
                if implementation_blocked:
                    result.update(ok=False, report="Published baseline lacks the prerequisite")
                    result["context"].update(blocker="dependencies", resolution="Publish prerequisite")
                else:
                    paths = ["probe.py"]
                    if job["reviewDraft"]:
                        paths = ["notes.md" if scenario == "unrelated" else "probe.py"]
                    elif scenario == "rework-limit" and phases.count(phase) == 2:
                        Path("probe.py").write_text("print('correction')\n")
                        raise KeyboardInterrupt
                    else:
                        Path("probe.py").write_text("print('verified probe')\n")
                    result.update(report="Commit: Test the probe (EX-7)", paths=paths)
            if phase == "verification":
                if baseline:
                    self.assertIn("verified probe", job["archiveUnits"]["lines"])
                else:
                    self.assertIn("risk, rollback, and evidence limitations", prompt)
                    self.assertNotIn("archiveUnits", job)
                    self.assertEqual(job["pendingArchive"]["command"], "python -B probe.py")
                result.update(report="Changelog: skip - no project changelog",
                              checks=[dict(id="AC1", command="python -B probe.py",
                                           result="verified probe" if baseline else "")])
                if scenario == "rework-limit" or (scenario != "normal" and phases.count(phase) == 1):
                    result.update(ok=False, report="Review finding")
                    result["context"].update(blocker="code-defect", resolution="Correct the reproduced fixture failure")
                if additional:
                    checks = job["pendingArchiveChecks"]
                    self.assertEqual([entry["name"] for entry in checks], ["standalone", "comparison"])
                    self.assertEqual(checks[1]["baseline"], benchmark_base)
                    self.assertEqual(checks[1]["cwd"], "checks")
                    for entry in checks:
                        result["checks"].append(dict(id="AC1", command=entry["command"], result=""))
            events = [dict(type="thread.started", thread_id=f"{phase}-{len(phases)}"),
                      dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(result))),
                      dict(type="turn.completed")]
            log.with_suffix(".jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
            return 0

        def invoke(action, *args):
            with patch.object(w.sys, "argv", ["run.py", action, key, *args]):
                w.main()

        with (
            patch.dict(os.environ, CREWTOOL_PROFILE="configured", CREWTOOL_TARGET="trunk",
                       CREWTOOL_ROUTING_FILE=str(route), CREWTOOL_CODEX_PROVIDER="openai",
                       LINEAR_API_KEY="fixture-secret"),
            patch.object(w, "origin", return_value="fixture/project"),
            patch.object(w, "ticket", return_value=issue),
            patch.object(w, "linear", side_effect=update) as linear,
            patch.object(w, "prepare_worker", return_value=(["fixture"], {})),
            patch.object(w, "execute_session", side_effect=execute),
            patch.object(w, "archive_units", side_effect=run_archive) as archive,
            patch.object(w, "scan", return_value=None) as scan,
            patch.object(w, "publish", wraps=w.publish if interrupted_push else None) as publish,
        ):
            invoke("preflight")
            invoke("/project-plan")
            state = scheduler.read(folder)
            self.assertEqual(state["phase"], "review")
            if additional:
                self.assertEqual(state["plan"]["archiveChecks"], ["comparison"])
                alternative = dict(state, plan=dict(state["plan"], archiveChecks=[]))
                self.assertNotEqual(w.brief_version(alternative, "AC1 probe", ["AC1"]), state["version"])
            with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                invoke("approve", "stale", "guarded")
            with self.assertRaises(RuntimeError):
                invoke("approve", state["version"], "guided")
            linear.assert_not_called()
            self.assertEqual(phases, ["planning"])
            expected_phases = ["planning", "implementation", "verification"]
            if baseline:
                expected_phases.append("delivery")
            if replan:
                original_version = state["version"]
                with self.assertRaisesRegex(RuntimeError, "lacks the prerequisite"):
                    invoke("approve", original_version, "guarded")
                blocked = scheduler.read(folder)
                original_snapshot = folder / ("approved-" + original_version + ".json")
                saved_approval = original_snapshot.read_bytes()
                Path("prerequisite.txt").write_text("fixture prerequisite")
                w.git("add", "prerequisite.txt")
                w.git("commit", "-m", "Add fixture prerequisite")
                target = w.head()
                w.git("push", "origin", "trunk")
                worktree = root / "target-worktrees" / key
                with self.assertRaisesRegex(RuntimeError, "advanced target commit"):
                    invoke("replan-on-target", "stale", target)
                self.assertEqual(scheduler.read(folder), blocked)
                with self.assertRaisesRegex(RuntimeError, "Target advanced"):
                    invoke("replan-on-target", original_version, "f" * 40)
                ticket_ref = "refs/heads/feature/" + key
                w.git("push", "origin", f"{base}:{ticket_ref}")
                try:
                    with self.assertRaisesRegex(RuntimeError, "Published ticket branch"):
                        invoke("replan-on-target", original_version, target)
                    self.assertEqual(scheduler.read(folder), blocked)
                finally:
                    w.git("push", "origin", ":" + ticket_ref)
                draft = worktree / "local.txt"
                draft.write_text("work in progress")
                try:
                    with self.assertRaisesRegex(RuntimeError, "outstanding changes"):
                        invoke("replan-on-target", original_version, target)
                    self.assertEqual(draft.read_text(), "work in progress")
                    self.assertEqual(scheduler.read(folder), blocked)
                finally:
                    draft.unlink()

                save = w.save

                def interrupt(folder, state):
                    if state.get("phase") == "planning" and state.get("reviewBase"):
                        raise RuntimeError("Interrupted before recording the fast-forward")
                    save(folder, state)

                with patch.object(w, "save", side_effect=interrupt):
                    with self.assertRaisesRegex(RuntimeError, "Interrupted before recording"):
                        invoke("replan-on-target", original_version, target)
                self.assertEqual(w.git("-C", str(worktree), "rev-parse", "HEAD"), target)
                self.assertEqual(scheduler.read(folder)["approval"], original_version)
                with self.assertRaisesRegex(RuntimeError, "interrupted replan"):
                    invoke("resume")
                publish.assert_not_called()
                invoke("replan-on-target", original_version, target)
                review = scheduler.read(folder)
                self.assertEqual(review["phase"], "review")
                self.assertIsNone(review["approval"])
                self.assertNotEqual(review["version"], original_version)
                self.assertEqual(review["base"], target)
                self.assertEqual(review["reviewBase"], target)
                self.assertEqual(review["targetReplans"][0]["approval"], original_version)
                self.assertEqual(original_snapshot.read_bytes(), saved_approval)
                with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                    invoke("approve", original_version, "guarded")
                self.assertEqual(phases, ["planning", "implementation", "planning"])
                implementation_blocked = False
                invoke("approve", review["version"])
                expected_phases = ["planning", "implementation", *expected_phases]
            elif scenario != "normal":
                with self.assertRaisesRegex(RuntimeError, "Review finding"):
                    invoke("approve", state["version"], "guarded")
                failed = scheduler.read(folder)
                self.assertEqual(archive.call_count, int(baseline))
                self.assertNotIn("verified", failed)
                tree = Path(failed["worktree"])
                if scenario == "rework-limit":
                    with self.assertRaises(KeyboardInterrupt):
                        invoke("rework", state["version"])
                    with redirect_stdout(io.StringIO()) as interrupted:
                        invoke("status")
                    self.assertIn("Interrupted stage implementation-review", interrupted.getvalue())
                    with self.assertRaisesRegex(RuntimeError, "Correction limit reached"):
                        invoke("resume", "--retry-stage", "implementation-review")
                    corrected = scheduler.read(folder)
                    self.assertNotEqual(corrected["head"], failed["head"])
                    self.assertEqual(corrected["approvedDecision"], failed["approvedDecision"])
                    with redirect_stdout(io.StringIO()) as stopped:
                        invoke("status")
                    self.assertIn("Current head " + corrected["head"], stopped.getvalue())
                    self.assertIn("Recovery: extend-budget " + key, stopped.getvalue())
                    self.assertEqual(stopped.getvalue().count("Recovery:"), 1)
                    with self.assertRaisesRegex(RuntimeError, "Correction limit reached"):
                        invoke("rework", state["version"])
                    self.assertEqual(phases, ["planning", "implementation", "verification",
                                              "implementation", "implementation", "verification"])
                    archive.assert_not_called()
                    publish.assert_not_called()
                    return
                if scenario == "unrelated":
                    (tree / "notes.md").write_text("clarification\n")
                else:
                    (tree / "probe.py").write_text("print('verified probe', flush=True)\n")
                invoke("rework", state["version"])
                expected_phases[3:3] = ["implementation", "verification"]
                target = base
            elif interrupted_push:
                self.check_push_recovery(invoke, folder, state["version"], phases, archive_calls)
                return
            else:
                if additional:
                    with self.assertRaisesRegex(RuntimeError, "Fixture interrupted before comparison"):
                        invoke("approve", state["version"], "guarded")
                    self.assertEqual(phases, ["planning", "implementation", "verification"])
                    self.assertEqual(scheduler.read(folder)["stages"]["archive-check-comparison"]["status"], "failed")
                    publish.assert_not_called()
                    invoke("resume", "--retry-stage", "archive-check-comparison")
                    self.assertEqual(archive_calls, ["units", "standalone", "comparison", "comparison"])
                else:
                    invoke("approve", state["version"], "guarded")
                target = base
            state = scheduler.read(folder)
            self.assertEqual(phases, expected_phases)
            if advanced_review:
                self.assertEqual([entry["routingTier"] for entry in state["sessions"]],
                                 ["standard", "standard", "advanced"])
                self.assertEqual(w.selection(state), "guarded")
                self.assertFalse(state["auto"])
            if summary_route:
                self.assertEqual([entry["phase"] for entry in state["sessions"]], phases)
                self.assertNotIn("deliveryWarning", state)
                self.assertEqual(w.evidence(folder, state, "delivery"), w.delivery_report(folder, state)["report"])
            self.assertEqual(state["phase"], "publish")
            self.assertEqual(state["status"], "Building")
            self.assertEqual(state["verified"], state["local"]["checks"][0]["archiveHead"])
            self.assertEqual(state["local"]["checks"][0]["result"], "verified probe")
            self.assertEqual(archive.call_count, 4 if additional else 2 if baseline and scenario != "normal" else 1)
            self.assertEqual(archive.call_args.args[0], state["head"])
            self.assertEqual("local" in state["stages"]["verification-review"]["result"], baseline)
            self.assertEqual(state["head"], state["verified"])
            self.assertNotEqual(state["verified"], target)
            self.assertEqual(w.head(), target)
            self.assertEqual(w.git("status", "--porcelain"), "")
            linear.assert_called_once()
            scan.assert_called_once()
            publish.assert_called_once()
            if additional:
                local = state["local"]
                self.assertEqual(len(local["checks"]), 3)
                self.assertTrue(w.local_host_evidence(state, local, "guarded", ["probe.py"]))
                self.assertFalse(w.local_host_evidence(
                    state, dict(local, checks=local["checks"][:-1]), "guarded", ["probe.py"]))
                stale = deepcopy(local)
                stale["checks"][-1]["archiveHead"] = benchmark_base
                self.assertFalse(w.local_host_evidence(state, stale, "guarded", ["probe.py"]))
                stale["checks"][-1]["archiveHead"] = state["head"]
                stale["checks"][-1]["inputDigest"] = "wrong"
                self.assertFalse(w.local_host_evidence(state, stale, "guarded", ["probe.py"]))

    def check_push_recovery(self, invoke, folder, version, phases, archive_calls):
        run = w.run
        attempts = []

        def interrupt(*args, **kwargs):
            if args[:3] == ("gh", "pr", "create"):
                attempts.append("create")
                raise TimeoutError("lost PR reply")
            result = run(*args, **kwargs)
            if args[:2] == ("git", "push"):
                attempts.append("push")
                raise TimeoutError("lost push reply")
            return result

        with (patch.object(w, "gh", return_value=[]), patch.object(w, "run", side_effect=interrupt),
              patch.object(w, "archive_environment", return_value="first") as environment):
            with self.assertRaisesRegex(TimeoutError, "lost push reply"):
                invoke("approve", version, "guarded")
            pushed = scheduler.read(folder)
            self.assertEqual(pushed["stages"]["branch-push"]["status"], "failed")
            self.assertIn("prEvidence", pushed)
            self.assertNotIn("pr-create", pushed["stages"])
            self.assertNotIn("number", pushed)

            environment.return_value = "second"
            with self.assertRaisesRegex(TimeoutError, "lost PR reply"):
                invoke("resume")
            creating = scheduler.read(folder)
            self.assertEqual(creating["stages"]["branch-push"]["status"], "completed")
            self.assertEqual(creating["stages"]["pr-create"]["status"], "failed")
            self.assertEqual(creating["stages"]["verification-review"], pushed["stages"]["verification-review"])
            self.assertNotEqual(creating["stages"]["archive-units"]["input"],
                                pushed["stages"]["archive-units"]["input"])
            self.assertEqual(creating["verified"], pushed["head"])

            # A lost creation reply may already have left a live PR.
            environment.return_value = "third"
            with self.assertRaisesRegex(RuntimeError, "Stale verification"):
                invoke("resume")
            self.assertEqual(scheduler.read(folder)["prEvidence"], creating["prEvidence"])
            self.assertEqual(phases, ["planning", "implementation", "verification"])
            self.assertEqual(archive_calls, ["units", "units"])
            self.assertEqual(attempts, ["push", "create"])

    def test_loader_reads_only_the_named_revision(self):
        import project

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temporary.name)
        w.git("init", "-b", "main")
        w.git("config", "user.name", "Fixture")
        w.git("config", "user.email", "fixture@example.test")
        manifest = Path(project.MANIFEST)
        workflow = Path(project.WORKFLOWS) / "checks.yml"
        manifest.parent.mkdir()
        workflow.parent.mkdir(parents=True)
        workflow.write_text("on: pull_request\n", encoding="utf8")
        Path("packages/app").mkdir(parents=True)
        Path("packages/app/package.json").write_text("{}", encoding="utf8")

        def commit(config):
            manifest.write_bytes(schema.serialize_project(config))
            w.git("add", ".")
            w.git("commit", "-m", "Record fixture")
            return w.head()

        initial = dict(test=["python", "-B", "-m", "unittest", "discover", "-s", "tests"],
                       workflow=workflow.name, jobs=["Python tests"])
        base = commit(initial)
        first = project.load(base)
        self.assertEqual(first.states, ("Ready for AI", "In Progress", "Done"))
        self.assertEqual(first.argv, tuple(initial["test"]))
        self.assertEqual(first.cwd, ".")
        self.assertEqual(first.jobs, ("Python tests",))
        nested = dict(initial, test=["npm", "test"], cwd="packages/app", jobs=["Node tests"],
                      linearStates=["Todo", "In Progress", "Done"])
        head = commit(nested)
        manifest.write_text("unpublished", encoding="utf8")
        workflow.write_text("unpublished", encoding="utf8")
        current = project.load(head)
        self.assertEqual(current.argv, ("npm", "test"))
        self.assertEqual(current.cwd, "packages/app")
        self.assertEqual(current.states, tuple(nested["linearStates"]))
        self.assertNotEqual(first.digest, current.digest)
        self.assertEqual(project.load(base), first)
        self.assertFalse(project.allowed_paths([project.MANIFEST], [project.MANIFEST]))
        self.assertFalse(project.allowed_paths([workflow.as_posix()], [workflow.as_posix()]))
        self.assertFalse(project.allowed_paths(["unreviewed.py"], ["app.py"]))

        for field, value in (("cwd", "../outside"), ("cwd", "missing"),
                             ("jobs", ["Tests", "Tests"]), ("workflow", "missing.yml")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                project.load(commit(dict(nested, **{field: value})))
        for value in (
            {"../invalid": {"command": ["python", "-V"]}},
            {"duplicate": {"command": nested["test"]}},
            {"invalid": {"command": ["python", "-V"], "required": "false"}},
            {"mutable": {"command": ["python", "-V"], "baseline": "main"}},
        ):
            with self.subTest(checks=value), self.assertRaises(ValueError):
                schema.serialize_project(dict(nested, checks=value))
        with self.assertRaisesRegex(ValueError, "repository-relative"):
            project.load(commit(dict(nested, checks={"outside": {"command": ["python", "-V"], "cwd": "../outside"}})))

    def test_model_routes_use_host_configuration_and_preserve_budget(self):
        import routing

        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "checkout"
            tree.mkdir()
            config = tree / "routing.json"
            config.write_text("{}", encoding="utf8")
            with patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(config)):
                with self.assertRaisesRegex(ValueError, "outside"):
                    routing.load(tree)
            host = Path(tmp) / "host.json"
            rule = dict(provider="chatgpt", model="fixture", effort="medium")
            host.write_text(json.dumps(dict(tiers=dict(standard=[rule]),
                                            budget=dict(task_attempts=1))), encoding="utf8")
            task = "implementation-review"
            with patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(host),
                            CREWTOOL_CODEX_PROVIDER="openai"):
                settings = routing.load(tree)
                routes, limits = routing.select(task, settings, paths=["app.py"])
                high, _ = routing.select(task, settings, paths=["workflow/stages.py"])
            self.assertEqual(list(high), ["advanced"])
            route = routes["standard"][0]
            self.assertEqual(route.model, "fixture")
            self.assertEqual(route.adapter.name, "codex")
            saved = routing.reserve([], "run", task, "standard", route, "initial", limits)
            with self.assertRaisesRegex(w.stages.StageFailed, "budget"):
                routing.reserve([saved], "run", task, "advanced", high["advanced"][0], "reasoning", limits)

    def test_provider_failure_keeps_category_and_recommendation(self):
        import providers

        denied = SimpleNamespace(returncode=1, stdout="", stderr="")
        route = SimpleNamespace(provider="chatgpt")
        with patch.object(providers, "probe", return_value=denied):
            with self.assertRaises(w.stages.StageFailed) as caught:
                providers.ADAPTERS["codex"].authenticate("fixture", {}, Path.cwd(), route)
        self.assertEqual(caught.exception.category, "provider")
        self.assertIn("login status", caught.exception.recommendation)


class GuardedVerification(unittest.TestCase):
    def setUp(self):
        self.routes = {tier: (w.routing.Route("chatgpt", tier, "medium"),) for tier in w.routing.TIERS}
        self.tasks = {}
        self.limits = dict(task_attempts=3, ticket_units=48, escalations=1)
        routing = patch.object(w, "routing_config", return_value=(self.routes, self.tasks, self.limits))
        routing.start()
        self.addCleanup(routing.stop)
        self.config = w.project.Project(w.implementation.CREW_SUITE, "plugins/crewtool",
                                        "crewtool-checks.yml", ("Crewtool tests",), None,
                                        w.project.LINEAR_STATES, "", "manifest")
        self.state = dict(head="first", base="base", approval="approved", approvedDecision="guarded",
                          worktree="assigned", criteria=["AC1"], phase="verification")
        self.paths = ["plugins/crewtool/workflow/run.py"]
        self.state.update(key="EX-7", paths=self.paths, inputs="ticket", revision=1, target="main")
        self.recovery = w.stages.Recovery(None, self.state, lambda *_: None, w.redact)

    def test_select_only_known_diagnostics_and_widen_to_full(self):
        select = w.implementation.focused_command
        self.assertIn("Transcript", select(self.config, self.paths))
        self.assertIn("test_stages.py", select(self.config, ["plugins/crewtool/workflow/stages.py"]))
        for path in ("unknown.py", "requirements.txt", ".gitattributes", "new/test.py"):
            self.assertIsNone(select(self.config, self.paths + [path]))
        self.assertIsNone(select(replace(self.config, cwd="."), self.paths))
        self.assertIsNone(select(replace(self.config, jobs=("Other",)), self.paths))

    def test_diagnostic_inputs_include_modes_tests_and_unknown_dependencies(self):
        tree = w.implementation.focused_tree
        def fingerprint(*entries):
            raw = "".join(item + "\0" for item in entries).encode()
            with patch.object(w.policy, "git_bytes", return_value=raw):
                return tree("ref")
        src = "100644 blob a\trun.py"
        original = fingerprint(src)
        self.assertEqual(original, fingerprint(src, "100644 blob b\tREADME.md"))
        for item in ("100755 blob b\tREADME.md", "100644 blob a\ttest_run.py",
                     "100644 blob b\tunknown", "100644 blob c\tsetup.cfg"):
            self.assertNotEqual(original, fingerprint(src, item))
        self.assertNotEqual(original, fingerprint(src.replace("644", "755")))

    def test_join_before_recording_and_keep_original_provenance(self):
        started, release, finished = Event(), Event(), Event()
        def run(head, *, config, focused):
            self.assertTrue(focused)
            started.set()
            self.assertTrue(release.wait(5))
            finished.set()
            return dict(unit_result(head, "Ran 4 tests in 1s\nOK"), command=config.command)

        def review():
            self.assertTrue(started.wait(5))
            self.assertNotIn("archive-focused", self.state.get("stages", {}))
            release.set()
            return dict(ok=False), [], None

        def invoke(callback):
            return w.reviewed_with_focus(None, self.state, self.config, self.paths, callback)[0]

        with (patch.object(w, "stage_recovery", return_value=self.recovery),
              patch.object(w, "check_checkout"), patch.object(w, "archive_environment", return_value="sdk"),
              patch.object(w.implementation, "focused_tree", return_value="inputs") as tree,
              patch.object(w, "archive_units", side_effect=run) as archive):
            self.assertFalse(invoke(review)["ok"])
            self.assertTrue(finished.is_set())
            self.state.update(head="docs")
            result = invoke(lambda: (dict(ok=True), [], None))
            self.assertEqual(result["focused"]["sourceHead"], "first")
            self.assertEqual(result["focused"]["appliedHead"], "docs")
            archive.assert_called_once()
            tree.return_value = "changed"
            invoke(lambda: (dict(ok=True), [], None))
            self.assertEqual(archive.call_count, 2)
            tree.side_effect = ["new", "drift"]
            with self.assertRaisesRegex(RuntimeError, "inputs changed"):
                invoke(lambda: (dict(ok=True), [], None))
            self.assertNotIn("archive-units", self.state["stages"])

    def test_failed_or_stale_final_results_cannot_publish(self):
        s, config = self.state, self.config
        good = dict(unit_result(s["head"], "Ran 5 tests in 1s\nOK\n"), command=config.command)
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "agent_environment", return_value="agent") as agent,
              patch.object(w, "archive_environment", return_value="sdk") as environment):
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), good)
            self.assertIsNone(w.current_archive(s, config))
            with self.assertRaisesRegex(RuntimeError, "verification review"):
                w.run_host_checks(s, self.recovery, self.paths)
            inputs = w.configured_review_inputs(s, agent.return_value)
            review = dict(ok=True, report="checked", observations=[dict(id="AC1", command=config.command)])
            for change in (dict(report=" "), dict(observations=[]), dict(ok=False),
                           dict(observations=[dict(id="AC1", command="focused")])):
                s.pop("stages")
                self.recovery.reconcile("verification-review", inputs, dict(review, **change))
                self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), good)
                self.assertIsNone(w.current_archive(s, config))
            for status in ("failed", "running"):
                s.pop("stages")
                self.recovery.reconcile("verification-review", inputs, review)
                s["stages"]["verification-review"]["status"] = status
                self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), good)
                self.assertIsNone(w.current_archive(s, config))
            s.pop("stages")
            self.recovery.run("verification-review", inputs, lambda: review)
            self.assertTrue(w.successful_archive(s, config, dict(good, aggregated_output=(
                "Ran 5 tests in 0.2s\r\n\r\nOK (skipped=1)\r\nbuffered fixture output\r\n"))))
            for change in (dict(head="other"), dict(command="echo"), dict(status="failed"),
                           dict(exit_code=1), dict(aggregated_output=" "),
                           dict(aggregated_output="Ran 5 tests in 1s\nOK\nRan 0 tests in 1s\nOK")):
                s["stages"].pop("archive-units", None)
                self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config),
                                        dict(good, **change))
                self.assertIsNone(w.current_archive(s, config))
            s["stages"].pop("archive-units")
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), good)
            self.assertTrue(w.current_archive(s, config))
            for name in ("verification-review", "archive-units"):
                with self.subTest(stage=name), patch.dict(s["stages"][name], resultDigest="wrong"):
                    with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                        w.current_archive(s, config)
            with patch.object(w.policy, "VERSION", "other"):
                self.assertIsNone(w.current_archive(s, config))
            agent.return_value = "changed"
            self.assertIsNone(w.current_archive(s, config))
            agent.return_value = "agent"
            with patch.dict(review, report="altered"):
                with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                    w.current_archive(s, config)
            with self.assertRaisesRegex(RuntimeError, "verification review"):
                w.final_verification(s, self.recovery, dict(review, report="different"), self.paths)
            for key in ("head", "base", "approval", "approvedDecision", "worktree"):
                with patch.dict(s, {key: "other"}):
                    self.assertIsNone(w.current_archive(s, config))
            self.assertIsNone(w.current_archive(s, replace(config, digest="other")))
            environment.return_value = "new"
            self.assertIsNone(w.current_archive(s, config))
            environment.return_value = "sdk"
            good["exit_code"] = 1
            with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                w.current_archive(s, config)

    def test_focus_failure_and_unresolved_findings_do_not_launch_final_checks(self):
        with (patch.object(w, "stage_recovery", return_value=self.recovery),
              patch.object(w, "check_checkout"), patch.object(w, "focused_inputs", return_value=["input"]),
              patch.object(w, "project_contract", return_value=self.config),
              patch.object(w, "archive_units", side_effect=w.stages.StageFailed(
                  "failed regression", category="application")) as archive):
            with self.assertRaisesRegex(w.stages.StageFailed, "failed regression"):
                w.reviewed_with_focus(None, self.state, self.config, self.paths, lambda: (dict(ok=True), [], None))
            self.assertNotIn("stages", self.state)
            with self.assertRaisesRegex(RuntimeError, "Resolve review findings"):
                w.final_verification(self.state, self.recovery, dict(ok=False), self.paths)
            archive.assert_called_once()
            self.assertTrue(archive.call_args.kwargs["focused"])

    def test_configured_hosted_evidence_requires_the_reviewed_run_and_job(self):
        s = self.state
        s.update(number=1, verified=s["head"])
        checks, responses = hosted_fixture(s["base"], s["head"], self.config)
        pull = dict(state="OPEN", baseRefOid=s["base"], statusCheckRollup=checks)
        runs, results, _ = responses.values()
        run = runs["workflow_runs"][0]
        job = results["jobs"][0]
        with (patch.object(w, "project_contract", return_value=self.config),
              patch.object(w, "api", side_effect=lambda state, path: responses[path])):
            self.assertTrue(w.hosted_revision(s, pull))
            for update in (dict(path="other.yml"), dict(event="push"), dict(display_title="PR 1 at old..first"),
                           dict(head_sha="other"), dict(conclusion="failure")):
                with self.subTest(run=update), patch.dict(run, update):
                    self.assertFalse(w.hosted_revision(s, pull))
            for update in (dict(head_sha="stale"), dict(conclusion="failure"), dict(run_id=41),
                           dict(name="Other"), dict(html_url="different")):
                with self.subTest(job=update), patch.dict(job, update):
                    self.assertFalse(w.hosted_revision(s, pull))

    def test_resume_invalidates_only_from_the_first_changed_stage(self):
        s = self.state
        # Without a focused command, changing the suite toolchain affects only the archive.
        s.update(paths=["unknown.py"], phase="delivery", verified="first", verification="report", local={})
        with (patch.object(w, "project_contract", return_value=self.config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "archive_environment", return_value="old") as env,
              patch.object(w, "agent_environment", return_value="review") as agent,
              patch.object(w, "save")):
            review = dict(ok=True, report="checked", observations=[dict(id="AC1", command=self.config.command)])
            inputs = w.configured_review_inputs(s, agent.return_value)
            self.recovery.reconcile("verification-review", inputs, review)
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, self.config),
                                    dict(unit_result("first", "Ran 1 test in 1s\nOK"), command=self.config.command))
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "delivery")
            env.return_value = "new"
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "verification")
            self.assertNotIn("verified", s)
            self.assertEqual(w.current_review(s)["result"], review)
            self.assertIsNone(w.current_archive(s, self.config))
            agent.return_value = "changed"
            self.assertIsNone(w.current_review(s))

    def test_resume_checks_only_effective_verification_routes_and_limits(self):
        s, config = self.state, self.config
        s.update(phase="delivery", verified=s["head"], plan=dict(paths=["probe.py"]))
        review = dict(ok=True, report="checked", observations=[dict(id="AC1", command=config.command)])
        units = dict(unit_result(s["head"], "Ran 1 test in 1s\nOK"), command=config.command)
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "agent_environment", return_value="agent"),
              patch.object(w, "archive_environment", return_value="sdk"),
              patch.object(w, "save")):
            inputs = w.configured_review_inputs(s, "agent")
            self.recovery.reconcile("verification-review", inputs, review)
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), units)
            self.tasks["planning-review"] = ("advanced", {})
            self.routes["lightweight"] = (w.routing.Route("claude", "other", "low"),)
            with (patch.dict(os.environ, CLAUDE_BIN=sys.executable, CLAUDE_CONFIG_DIR="unused"),
                  patch.object(w.providers.ADAPTERS["claude"], "executable") as unused):
                w.restore_verification(None, s)
                self.assertEqual(s["phase"], "delivery")
                self.assertTrue(w.current_archive(s, config))
                unused.assert_not_called()

            with patch.dict(self.limits, ticket_units=24):
                self.assertIsNone(w.current_review(s))
            with patch.dict(self.routes, advanced=(w.routing.Route("chatgpt", "fallback", "high"),)):
                self.assertIsNone(w.current_archive(s, config))
            self.tasks["verification-review"] = ("advanced", {})
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "verification")
            self.assertNotIn("verified", s)
            self.assertIsNone(w.current_review(s))
            self.recovery.run("verification-review", w.configured_review_inputs(s, "agent"), lambda: review)
            self.assertTrue(w.current_review(s))
            self.assertIsNone(w.current_archive(s, config))

    def test_delivery_recovers_only_the_stale_supplemental_archive(self):
        s = self.state
        supplement = w.project.ArchiveCheck("comparison", ("comparison-tool",), ".")
        config = replace(self.config, checks=(supplement,))
        s.update(paths=["unknown.py"], phase="delivery", verified=s["head"], local={})
        review = dict(ok=True, report="checked", observations=[
            dict(id="AC1", command=command) for command in (config.command, supplement.command)])
        units = dict(unit_result(s["head"], "Ran 1 test in 1s\nOK"), command=config.command)
        compared = dict(unit_result(s["head"], "Comparison passed"), command=supplement.command)
        tool = {None: "python", supplement: "comparison-v1"}
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "agent_environment", return_value="agent"),
              patch.object(w, "archive_environment", side_effect=lambda _, check=None: tool[check]),
              patch.object(w, "archive_units", return_value=compared) as archive,
              patch.object(w, "save")):
            self.recovery.reconcile("verification-review", w.configured_review_inputs(s, "agent"), review)
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), units)
            self.recovery.reconcile(supplement.stage, w.configured_archive_inputs(s, config, supplement), compared)
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "delivery")

            tool[supplement] = "comparison-v2"
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "verification")
            self.assertNotIn("verified", s)
            self.assertEqual(w.current_review(s)["result"], review)
            self.assertEqual(w.current_archive(s, config)["result"], units)
            self.assertIsNone(w.current_archive_check(s, config, supplement))

            w.run_host_checks(s, self.recovery, self.paths)
            archive.assert_called_once_with(s["head"], config=config, check=supplement)
            self.assertIsNotNone(w.current_archive_check(s, config, supplement))

    def test_supplemental_unittest_rejects_empty_fresh_and_cached_evidence(self):
        for name, argv, cwd in (
            ("stages", (*self.config.argv[:-1], "test_stages.py"), self.config.cwd),
            ("launcher", ("python", "-B", "-m", "unittest", "discover", "-s", "tests"), "."),
        ):
            with self.subTest(check=name):
                check = w.project.ArchiveCheck(name, argv, cwd)
                config = replace(self.config, checks=(check,))
                s = dict(self.state, stages={}, stageFailures={})
                recovery = w.stages.Recovery(None, s, lambda *_: None, w.redact)
                review = dict(ok=True, report="checked", observations=[
                    dict(id="AC1", command=command) for command in (config.command, check.command)])
                good = dict(unit_result(s["head"], "Ran 1 test in 1s\nOK"), command=check.command)
                empty = dict(good, aggregated_output="Ran 1 test in 1s\nOK\nRan 0 tests in 1s\nOK")
                units = dict(good, command=config.command)
                with (patch.object(w, "project_contract", return_value=config),
                      patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
                      patch.object(w, "agent_environment", return_value="agent"),
                      patch.object(w, "archive_environment", return_value="sdk"),
                      patch.object(w, "archive_units", return_value=empty) as archive):
                    recovery.reconcile("verification-review", w.configured_review_inputs(s, "agent"), review)
                    recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), units)
                    inputs = w.configured_archive_inputs(s, config, check)
                    recovery.reconcile(check.stage, inputs, empty)
                    self.assertIsNone(w.current_archive_check(s, config, check))
                    with self.assertRaisesRegex(RuntimeError, "failed final archive"):
                        w.run_host_checks(s, recovery, self.paths)
                    archive.assert_called_once_with(s["head"], config=config, check=check)
                    self.assertEqual(s["stages"][check.stage]["status"], "failed")
                    self.assertIsNone(w.current_archive_check(s, config, check))
                    archive.return_value = good
                    retry = w.stages.Recovery(None, s, lambda *_: None, w.redact, check.stage)
                    w.run_host_checks(s, retry, self.paths)
                    self.assertEqual(w.current_archive_check(s, config, check)["result"], good)

    def test_worker_drift_invalidates_review_and_dependent_archive(self):
        s, config = self.state, self.config
        s.update(phase="delivery", verified=s["head"])
        self.routes["advanced"] = (w.routing.Route("claude", "fallback", "high"),)
        review = dict(ok=True, report="checked", observations=[dict(id="AC1", command=config.command)])
        units = dict(unit_result(s["head"], "Ran 1 test in 1s\nOK"), command=config.command)
        with (patch.dict(os.environ, CODEX_BIN=sys.executable, CLAUDE_BIN=sys.executable,
                         CODEX_HOME="fixture-home", CLAUDE_CONFIG_DIR="fixture-settings"),
              patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "agent_environment", return_value="agent"),
              patch.object(w, "archive_environment", return_value="sdk"),
              patch.object(w.stages, "tool_identity", wraps=w.stages.tool_identity) as identity,
              patch.object(w, "save")):
            inputs = w.configured_review_inputs(s, "agent")
            self.assertNotIn("fixture-settings", str(inputs))
            self.assertNotIn(repr(sys.executable), str(inputs))
            self.recovery.reconcile("verification-review", inputs, review)
            self.recovery.reconcile("archive-units", w.configured_archive_inputs(s, config), units)
            self.assertTrue(w.current_archive(s, config))
            for key, value in (("CODEX_BIN", "absent-codex.exe"), ("CLAUDE_BIN", "absent-claude.exe"),
                               ("CODEX_HOME", "other-home"),
                               ("CLAUDE_CONFIG_DIR", "other-settings")):
                with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                    self.assertIsNone(w.current_review(s))
                    self.assertIsNone(w.current_archive(s, config))
            self.assertTrue(w.current_archive(s, config))
            s.update(phase="publish", prEvidence=w.digest("proposed body"))
            s["stages"]["branch-push"] = dict(status="running")
            identity.return_value = [sys.executable, 123, 456]
            published = dict(s, number=1)
            w.restore_verification(None, published)
            self.assertEqual(published, dict(s, number=1))
            w.restore_verification(None, s)
            self.assertEqual(s["phase"], "verification")
            self.assertNotIn("verified", s)
            self.assertNotIn("prEvidence", s)
            self.assertIsNone(w.current_review(s))
            self.recovery.run("verification-review", w.configured_review_inputs(s, "agent"), lambda: review)
            self.assertTrue(w.current_review(s))
            self.assertIsNone(w.current_archive(s, config))

    def test_unavailable_fallback_is_recorded_without_probing_workers(self):
        self.routes["advanced"] = (w.routing.Route("claude", "fallback", "high"),)
        choice = w.worker_selection("verification-review", self.state, None, w.routing_config())
        missing = w.stages.StageFailed("absent", category="configuration")
        with (patch.dict(os.environ, CODEX_BIN=sys.executable, CLAUDE_BIN=sys.executable),
              patch.object(w.providers, "probe") as probe):
            with patch.object(w.providers.ADAPTERS["claude"], "executable", side_effect=missing):
                receipt = w.review_worker_receipt(choice)
                self.assertEqual(receipt, w.review_worker_receipt(choice))
            self.assertNotEqual(receipt, w.review_worker_receipt(choice))
            probe.assert_not_called()

    def test_review_replays_the_ticket_relation_floor_without_fetching_the_ticket(self):
        s, config = self.state, self.config
        ticket = dict(inverseRelations=dict(nodes=[dict(type="related")] * 5))
        self.assertEqual(w.relation_count(ticket), 0)
        ticket["inverseRelations"]["nodes"].extend(
            dict(type="blocks", issue=dict(identifier=f"EX-{i}")) for i in range(4))
        self.assertEqual(w.relation_count(ticket), 4)
        s.update(plan=dict(paths=["probe.py"]), verificationRelationCount=w.relation_count(ticket))
        choice = w.worker_selection("verification-review", s, ticket, w.routing_config())
        self.assertEqual(list(choice[0]), ["advanced"])
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "agent_environment", return_value="agent"),
              patch.object(w, "archive_environment", return_value="sdk")):
            inputs = w.configured_review_inputs(s, "agent", choice)
            review = dict(ok=True, report="checked", observations=[dict(id="AC1", command=config.command)])
            self.recovery.reconcile("verification-review", inputs, review)
            self.routes["standard"] = (w.routing.Route("chatgpt", "other", "medium"),)
            self.assertTrue(w.current_review(s))
            self.routes["advanced"] = (w.routing.Route("chatgpt", "advanced", "high"),)
            self.assertIsNone(w.current_review(s))

    def test_final_archive_requires_sealed_review_and_reuses_matching_result(self):
        s, config = self.state, self.config
        s.update(plan=dict(render="", interaction=""), version="approved", decision=dict(reason="logic"))
        review = dict(ok=True, report="checked", checks=[dict(id="AC1", command=config.command, result="")])
        units = dict(unit_result(s["head"], "Ran 5 tests in 1s\nOK\n"), command=config.command)
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "crewtool_profile", return_value=w.project.PROFILE),
              patch.object(w, "selection", return_value="guarded"), patch.object(w, "check_checkout"),
              patch.object(w.policy, "changes", return_value=("diff", self.paths)),
              patch.object(w, "archive_environment", return_value="sdk"),
              patch.object(w, "agent_environment", return_value="review"),
              patch.object(w, "archive_units", return_value=units) as archive):
            w.verify_checks(s, review, [], defer_archive=True)
            with self.assertRaisesRegex(RuntimeError, "verification review"):
                w.final_verification(s, self.recovery, review, self.paths)
            archive.assert_not_called()
            inputs = w.configured_review_inputs(s, w.agent_environment())
            self.recovery.run("verification-review", inputs, lambda: review)
            result = w.final_verification(s, self.recovery, review, self.paths)
            self.assertNotIn("local", review)
            self.assertEqual(result, w.final_verification(s, self.recovery, review, self.paths))
            archive.assert_called_once_with(s["head"], config=config)
            self.assertTrue(w.local_host_evidence(s, result["local"], "guarded", self.paths))
            result["local"]["checks"][0]["outputDigest"] = "wrong"
            self.assertFalse(w.local_host_evidence(s, result["local"], "guarded", self.paths))


class CapabilityContractTests(unittest.TestCase):
    def test_capability_matrix_without_vendor_types(self):
        class Fake:
            def __init__(self, kind):
                self.kind = kind
                self.records = {}

            def create(self, scope, name):
                identity = cap.Identity("fake", scope, self.kind, name)
                record = cap.Record(identity, "1", {"name": name})
                self.records[identity] = record
                return cap.Result(cap.Outcome.FOUND, record)

            def create_project(self, scope, name):
                return self.create(scope, name)

            def create_repository(self, scope, name):
                return self.create(scope, name)

            def create_team(self, scope, name):
                return cap.Result(cap.Outcome.UNSUPPORTED)

            def create_workspace(self, name):
                return cap.Result(cap.Outcome.FORBIDDEN)

            def listing(self, scope):
                return cap.Result(cap.Outcome.FOUND, cap.Listing(
                    "fake", scope, self.kind,
                    tuple(r for r in self.records.values() if r.identity.scope == scope), True))

            list_projects = listing
            list_repositories = listing

            def read(self, identity):
                record = self.records.get(identity)
                return cap.Result(cap.Outcome.FOUND, record) if record else cap.Result(cap.Outcome.ABSENT)

            def update(self, precondition, fields):
                old = self.records.get(precondition.identity)
                if old is None:
                    return cap.Result(cap.Outcome.ABSENT)
                if old.revision != precondition.revision:
                    return cap.Result(cap.Outcome.CONFLICT)
                record = cap.Record(old.identity, "2", dict(fields))
                self.records[old.identity] = record
                return cap.Result(cap.Outcome.FOUND, record)

        tracker: cap.Tracker = Fake("project")
        source: cap.SourceControl = Fake("repository")
        self.assertEqual(tracker.create_team("org", "team").outcome, cap.Outcome.UNSUPPORTED)
        self.assertEqual(tracker.create_workspace("org").outcome, cap.Outcome.FORBIDDEN)
        for provider, create, listing in ((tracker, tracker.create_project, tracker.list_projects),
                                          (source, source.create_repository, source.list_repositories)):
            record = create("org", "example").value
            self.assertEqual(listing("org").value.find(record.identity).value, record)
            self.assertEqual(provider.read(record.identity).value, record)
            guard = cap.Precondition(record.identity, record.revision)
            updated = provider.update(guard, {"name": "new"}).value
            self.assertEqual(provider.read(record.identity).value, updated)
            self.assertEqual(provider.update(guard, {}).outcome, cap.Outcome.CONFLICT)
            other_scope = cap.Identity("fake", "other", record.identity.kind, "example")
            self.assertEqual(provider.read(other_scope).outcome, cap.Outcome.ABSENT)
        with self.assertRaises(ValueError):
            cap.Result(cap.Outcome.ABSENT, record)

    def test_incomplete_listing_is_not_absence(self):
        identity = cap.Identity("fake", "org", "project", "missing")
        self.assertEqual(cap.Listing("fake", "org", "project", (), False).find(identity).outcome, cap.Outcome.INCONCLUSIVE)
        listing = cap.Listing("fake", "org", "project", (), True)
        self.assertEqual(listing.find(identity).outcome, cap.Outcome.ABSENT)
        for other in (cap.Identity("other", "org", "project", "missing"),
                      cap.Identity("fake", "other", "project", "missing"),
                      cap.Identity("fake", "org", "team", "missing")):
            with self.subTest(identity=other):
                self.assertEqual(listing.find(other).outcome, cap.Outcome.INCONCLUSIVE)
                with self.assertRaises(ValueError):
                    cap.Listing("fake", "org", "project", (cap.Record(other, "1", {}),), True)
        record = cap.Record(identity, "1", {})
        self.assertEqual(cap.Listing("fake", "org", "project", (record,), False).find(identity).value, record)


class SetupPlanTests(unittest.TestCase):
    @staticmethod
    def found(value):
        return cap.Result(cap.Outcome.FOUND, value)

    def setUp(self):
        def identity(kind, key):
            return cap.Identity("fake", "org", kind, key)

        account = identity("user", "alice")
        self.repo = identity("repository", "demo")
        self.project = identity("project", "demo")
        self.file = identity("file", "demo/.crewtool/project.json")
        self.policy = identity("policy", "demo/main")
        self.selection = plan.Selection("configured", {"fake": account}, ("git",), (
            plan.Operation(self.repo, {"name": "demo"}),
            plan.Operation(self.project, {"name": "demo"}),
            plan.Operation(self.file, {"content": "new"}),
            plan.Operation(self.policy, {"reviews": "1", "required_checks": '["tests"]'}),
            plan.Operation(identity("review", "ci"), {}, "manual"),
            plan.Operation(identity("stack", "publish"), {}, "deferred"),
        ), {"branch": "main"})
        found = self.found
        self.records = {
            self.project: cap.Record(self.project, "1", {"name": "demo"}),
            self.file: cap.Record(self.file, "2", {"content": "old"}),
            self.policy: cap.Record(self.policy, "3", {"reviews": "2", "required_checks": '["lint"]'}),
        }
        self.discovery = plan.Discovery(
            accounts={"fake": found(account)},
            access={key: found(True) for key in (self.repo, *self.records)},
            tools={"git": found("2")}, active_runs=found(()), conflicts=found(()),
            compatible_profiles=found(("configured",)), merge_methods=found(("merge",)),
            reads={key: found(record) for key, record in self.records.items()},
            listings={("fake", "org", "repository"): found(cap.Listing("fake", "org", "repository", (), True))})

    def test_dry_run_has_zero_side_effects(self):
        before = deepcopy((self.selection, self.discovery, self.records))
        # No checkout, personal enrollment or ticket state is available.
        with (patch.object(Path, "home", side_effect=AssertionError("enrollment")),
              patch.object(Path, "cwd", side_effect=AssertionError("checkout")),
              patch("builtins.open", side_effect=AssertionError("file access")),
              patch("io.open", side_effect=AssertionError("file access")),
              patch("subprocess.Popen", side_effect=AssertionError("external command"))):
            result = plan.preview(self.selection, self.discovery)
            self.assertEqual(result, plan.preview(self.selection, self.discovery))
            self.assertFalse(result.blockers)
            self.assertIsNotNone(result.scope)
            self.assertEqual([s.action for s in result.steps],
                             ["create", "reuse", "change", "change", "manual", "deferred"])
            self.assertEqual(result.steps[2].diffs, (plan.Diff("content", "old", "new"),))
            self.assertEqual(result.steps[3].diffs,
                             (plan.Diff("required_checks", '["lint"]', '["lint", "tests"]'),))
            self.assertEqual(result.steps[3].precondition, cap.Precondition(self.policy, "3"))
            for field, value in (
                ("accounts", {"fake": self.found(replace(self.selection.accounts["fake"], key="bob"))}),
                ("access", {**self.discovery.access, self.repo: self.found(False)}),
                ("tools", {}), ("active_runs", self.found(("run",))),
                ("conflicts", self.found(("overlap",))), ("compatible_profiles", self.found(("legacy",))),
                ("merge_methods", self.found(("squash", "rebase"))),
            ):
                with self.subTest(field=field):
                    blocked = plan.preview(self.selection, replace(self.discovery, **{field: value}))
                    self.assertTrue(blocked.blockers)
                    self.assertIsNone(blocked.scope)
        self.assertEqual(before, (self.selection, self.discovery, self.records))

    def test_scope_drift_requires_delta_review(self):
        selection, discovery = self.selection, self.discovery
        consent = plan.Consent(plan.preview(selection, discovery).scope, True)
        validate = plan.validate_consent
        writes = validate(selection, discovery, consent)
        self.assertEqual([s.target for s in writes], [self.repo, self.file, self.policy])
        self.assertEqual(validate(selection, discovery, consent, targets=(self.file,)), writes[1:2])
        ops = selection.operations
        for target in (self.project, ops[4].target, ops[5].target, replace(self.repo, scope="other")):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "delta"):
                validate(selection, discovery, consent, targets=(target,))

        def change_operation(index, **changes):
            updated = replace(ops[index], **changes)
            return replace(selection, operations=(*ops[:index], updated, *ops[index + 1:]))

        for changed in (
            replace(selection, inputs={"branch": "release"}),
            replace(selection, operations=ops[:-1]),
            replace(selection, operations=(*ops, plan.Operation(replace(self.repo, key="extra"), {}, "manual"))),
            change_operation(0, target=replace(self.repo, key="other")),
            change_operation(2, fields={"content": "other"}),
            change_operation(3, fields=dict(ops[3].fields, reviews="2")),
            change_operation(5, mode="manual"),
        ):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "delta"):
                validate(changed, discovery, consent)
        revised = self.found(replace(self.records[self.file], revision="4"))
        for changed in (replace(discovery, reads={**discovery.reads, self.file: revised}),
                        replace(discovery, tools={"git": self.found("3")}),
                        replace(discovery, active_runs=self.found(("run",)))):
            with self.assertRaisesRegex(ValueError, "delta"):
                validate(selection, changed, consent, targets=(self.repo,))
        with patch.object(plan, "SCOPE_VERSION", 2), self.assertRaisesRegex(ValueError, "delta"):
            validate(selection, discovery, consent)

    def test_tier_is_not_provisioning_authority(self):
        scope = plan.preview(self.selection, self.discovery).scope
        for other in (None, "guarded", {"approval": scope}, {"profile": "configured", "install": "pinned"},
                      scope, plan.Consent(scope, False), plan.Consent(scope, 1)):
            with self.subTest(authority=type(other)), self.assertRaisesRegex(ValueError, "explicit setup"):
                plan.validate_consent(self.selection, self.discovery, other)


class ProjectSchemaTests(unittest.TestCase):
    discovery = ["python", "-B", "-m", "unittest", "discover", "-s", "workflow", "-p", "test_run.py"]

    def test_legacy_project_round_trip(self):
        raw = b'\xef\xbb\xbf{"test":["python"],"cwd":"workflow"}\r\n'
        project = schema.load_project(raw)
        self.assertEqual(schema.serialize_project(project, raw), raw)
        self.assertEqual(schema.serialize_project(project), schema.serialize_project(dict(project)))
        schema.validate_project({"test": ["echo", "$HOME", "token"], "cwd": "../legacy"})
        schema.validate_setup({"version": 1, "stack": "pending"})
        for version in (0, 2, True):
            with self.assertRaises(ValueError):
                schema.validate_setup({"version": version, "stack": "pending"})

    def test_manifest_rejects_secrets_and_unsafe_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "project.json"

            def rejected(setup, existing=None):
                with self.subTest(setup=setup, existing=existing):
                    target.write_bytes(b"existing")
                    with self.assertRaises(ValueError):
                        project = schema.publish_project(setup, existing, root=tmp)
                        target.write_bytes(schema.serialize_project(project))
                    self.assertEqual(target.read_bytes(), b"existing")

            def configured(**project):
                return {"version": 1, "stack": "configured", "project": project}

            rejected({"version": 1, "stack": "pending", "extra": "x"})
            rejected({"version": 2, "stack": "pending"})
            header = "Authorization: Bearer example"
            rejected(configured(jobs=[header]))
            rejected(configured(linearStates=[header]))
            rejected(configured(workflow=header))
            rejected(configured(jobs=["Bearer example"]))
            rejected(configured(linearStates=["Todo", "bEaReR sample", "Done"]))
            for path in ("../escape", "/absolute", "C:/escape", "a/../../b", "$(whoami)",
                         header, "token=synthetic", "AKIAIOSFODNN7EXAMPLE123456789012"):
                rejected(configured(cwd=path))
            rejected(configured(test=["invented"]))
            for extra in (header, "--config=../outside", "--config=/outside", "$(whoami)", 1):
                rejected(configured(test=["npm", "test", extra]))
                rejected(configured(test=[*self.discovery, extra]))
            unsafe = self.discovery.copy()
            unsafe[unsafe.index("-s") + 1] = "../outside"
            rejected(configured(test=unsafe))
            rejected(configured(test=self.discovery), existing={"cwd": "../outside"})
            rejected(configured(cwd="src"), existing={"test": unsafe})

            link = Path(tmp) / "src" / "workflow"
            link.parent.mkdir()
            try:
                link.symlink_to(Path(tmp).parent, target_is_directory=True)
            except OSError:
                pass
            else:
                rejected(configured(cwd="src/workflow/escape"))
                rejected(configured(cwd="src", test=self.discovery))
                rejected(configured(test=self.discovery), existing={"cwd": "src"})
                rejected(configured(cwd="src"), existing={"test": self.discovery})

    def test_pending_stack_omits_runtime_contract(self):
        setup = {"version": 1, "stack": "pending", "local": {"workspace": "local"},
                 "project": {"test": ["npm", "test"], "cwd": "src", "jobs": ["checks"]}}
        self.assertEqual(schema.publish_project(setup), {"jobs": ["checks"]})
        existing = {"test": ["python"], "cwd": "workflow"}
        self.assertEqual(schema.publish_project(setup, existing), dict(existing, jobs=["checks"]))
        working = dict(existing, workflow="current.yml", jobs=["Current checks"],
                       linearStates=["Todo", "In Progress", "Done"])
        pending = dict(setup, project=dict(setup["project"], workflow="other.yml",
                                           linearStates=["Ready", "Started", "Completed"]))
        original = schema.serialize_project(working)
        self.assertEqual(schema.serialize_project(schema.publish_project(pending, working)), original)
        self.assertEqual(schema.serialize_project(working), original)
        defaults = {"test": ["npm", "test"], "workflow": "current.yml", "jobs": ["Current checks"]}
        self.assertEqual(schema.publish_project(pending, defaults), defaults)
        moved = {"version": 1, "stack": "configured", "project": {"cwd": "src"}}
        self.assertEqual(schema.publish_project(moved, defaults), dict(defaults, cwd="src"))
        setup["stack"] = "configured"
        self.assertEqual(schema.publish_project(setup), setup["project"])
        setup["project"] = {
            "test": self.discovery,
            "cwd": "plugins/crewtool", "workflow": "crewtool-checks.yml",
            "jobs": ["Crewtool tests"], "linearStates": ["Todo", "In Progress", "Done"],
        }
        self.assertEqual(schema.publish_project(setup), setup["project"])


def command_event(command, output, code=0):
    return dict(type="item.completed", item=dict(type="command_execution",
                command=command, status="completed", exit_code=code, aggregated_output=output))


def unit_result(head, output="1 passed\n"):
    return dict(command_event("npm test", output)["item"], head=head)


def hosted_fixture(base, head, config=None):
    workflow = config.workflow if config else "conventions.yml"
    names = config.jobs if config else ("conventions", "Automated tests")
    jobs = [dict(name=name, run_id=42, head_sha=head, status="completed", conclusion="success",
                 html_url=f"https://github.com/test/example/actions/runs/42/job/{i}")
            for i, name in enumerate(names, 1)]
    checks = [dict(name=j["name"], detailsUrl=j["html_url"], status="COMPLETED",
                   conclusion="SUCCESS") for j in jobs]
    run = dict(id=42, event="pull_request", head_sha=head, status="completed",
               conclusion="success", display_title=f"PR 1 at {base}..{head}")
    if config:
        run["path"] = w.project.WORKFLOWS + workflow
    responses = {
        f"/actions/workflows/{workflow}/runs?event=pull_request&head_sha={head}&per_page=1":
            dict(workflow_runs=[run]),
        "/actions/runs/42/jobs?filter=latest": dict(total_count=len(jobs), jobs=jobs),
        "/commits/merge": dict(sha="merge", parents=[dict(sha=base), dict(sha=head)]),
    }
    return checks, responses


class ManualReview(unittest.TestCase):
    def test_workflow_records_event_revision(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/conventions.yml"
        self.assertIn("run-name: PR ${{ github.event.number }} at "
                      "${{ github.event.pull_request.base.sha }}..${{ github.event.pull_request.head.sha }}",
                      workflow.read_text(encoding="utf8").splitlines())

    def test_require_both_current_successes(self):
        state = dict(key="EX-1", auto=False, prEvidence=w.digest("review"),
                     verified="head", head="head", target="main", base="base", number=1)
        pr = dict(title="fix(app): label (EX-1)", body="review", url="pull/1",
                  autoMergeRequest=None, isCrossRepository=False, baseRefName="main",
                  headRefOid="head", mergeCommit=dict(oid="merge"))
        (conventions, tests), responses = hosted_fixture("base", "head")
        with patch.object(w, "pr", return_value=pr), patch.object(w, "save"), patch("sys.stdout"):
            for checks in ([tests], [conventions], [conventions, tests, tests],
                           [conventions, dict(tests, conclusion="SKIPPED")],
                           [conventions, dict(tests, conclusion=None, status="IN_PROGRESS")]):
                pr.update(state="OPEN", statusCheckRollup=checks)
                w.observe(None, state)
                self.assertIn("mergeBlocker", state)
                pr.update(state="MERGED")
                self.assertRaisesRegex(RuntimeError, "Missing successful", w.observe, None, state)
                self.assertNotIn("mergeSHA", state)
            pr.update(statusCheckRollup=[conventions, tests], headRefOid="stale")
            self.assertRaisesRegex(RuntimeError, "PR head", w.observe, None, state)
            pr.update(headRefOid="head")
            with patch.object(w, "api", side_effect=lambda s, path: responses[path]):
                w.observe(None, state)
            self.assertEqual(state["phase"], "closing")
            self.assertNotIn("mergeBlocker", state)

    def test_revision_evidence_and_closing_recovery(self):
        state = dict(key="EX-1", auto=False, prEvidence=w.digest("review"), number=1,
                     verified="head", head="head", base="base", target="main")
        pr = dict(title="fix(app): label (EX-1)", body="review", url="pull/1",
                  autoMergeRequest=None, isCrossRepository=False, baseRefName="main",
                  baseRefOid="base", headRefOid="head", mergeCommit=dict(oid="merge"))
        for case in ("missing", "old base", "other head", "other PR", "pending", "failed",
                     "duplicate", "partial", "wrong job", "old job", "missing URL", "wrong event"):
            checks, responses = hosted_fixture("base", "head")
            runs, results, _ = responses.values()
            run = runs["workflow_runs"][0]
            job = results["jobs"][0]
            if case == "missing":
                runs.clear()
            elif case == "old base":
                run.update(display_title="PR 1 at old..head")
            elif case == "other head":
                run.update(head_sha="other")
            elif case == "other PR":
                run.update(display_title="PR 2 at base..head")
            elif case == "pending":
                run.update(status="in_progress")
            elif case == "failed":
                job.update(conclusion="failure")
            elif case == "duplicate":
                results["jobs"].append(job)
                results.update(total_count=3)
            elif case == "partial":
                results.update(total_count=3)
            elif case == "wrong job":
                checks[0].update(detailsUrl="other")
            elif case == "old job":
                job.update(run_id=41)
            elif case == "missing URL":
                checks[0].pop("detailsUrl")
            else:
                run.update(event="push")
            pr.update(state="OPEN", statusCheckRollup=checks)
            with self.subTest(case=case), patch.object(w, "pr", return_value=pr), \
                    patch.object(w, "api", side_effect=lambda s, path: responses[path]), \
                    patch.object(w, "save"), patch("sys.stdout"), patch.object(w, "transition") as done:
                w.observe(None, state)
                self.assertIn("mergeBlocker", state)
                pr.update(state="MERGED")
                self.assertRaisesRegex(RuntimeError, "revision evidence", w.close, None,
                                       dict(state, phase="closing", mergeSHA="merge"))
                done.assert_not_called()

    def test_base_changed_without_head_change(self):
        checks, responses = hosted_fixture("base", "head")
        state = dict(base="base", verified="head", number=1)
        pr = dict(state="OPEN", baseRefOid="new", statusCheckRollup=checks)
        with patch.object(w, "api", side_effect=lambda s, path: responses[path]):
            self.assertFalse(w.hosted_revision(state, pr))
            pr.update(baseRefOid="base")
            self.assertTrue(w.hosted_revision(state, pr))
            pr.update(state="MERGED", mergeCommit=dict(oid="merge"))
            self.assertTrue(w.hosted_revision(state, pr))
            for parents in ([], ["new", "head"], ["base", "other"], ["head", "base"]):
                responses["/commits/merge"]["parents"] = [dict(sha=p) for p in parents]
                self.assertFalse(w.hosted_revision(state, pr))


class MergeEvidence(unittest.TestCase):
    def test_pinned_workflow(self):
        data = (Path(__file__).resolve().parents[1] / w.MERGE_WORKFLOW).read_bytes()
        data = data.replace(b"\r\n", b"\n")
        blob = b"blob %d\0" % len(data) + data
        self.assertEqual(hashlib.sha1(blob).hexdigest(), w.MERGE_WORKFLOW_BLOB)

    def setUp(self):
        self.base, self.head, self.parent, self.sha, self.source = [c * 40 for c in "abcde"]
        checks, self.responses = hosted_fixture(self.base, self.head)
        self.state = dict(base=self.base, verified=self.head, number=1, auto=False, target="main")
        self.pr = dict(state="MERGED", mergeCommit=dict(oid=self.sha), statusCheckRollup=checks)
        self.responses["/commits/" + self.sha] = dict(
            sha=self.sha, parents=[dict(sha=self.parent), dict(sha=self.head)])
        self.run_info = dict(id=81, event="pull_request", head_sha=self.source,
                             path=w.MERGE_WORKFLOW, display_title="Merge evidence " + self.sha,
                             status="completed", conclusion="success")
        self.runs = [self.run_info]
        self.responses["/actions/workflows/merge-evidence.yml/runs?per_page=100"] = dict(
            workflow_runs=self.runs)
        self.job = dict(name="Verify merge " + self.sha, run_id=81, head_sha=self.source,
                        status="completed", conclusion="success", html_url="job",
                        steps=[dict(name=n, conclusion="success") for n in
                               ("Verify revision and conventions", "Run merged suite")])
        self.jobs = dict(total_count=1, jobs=[self.job])
        self.responses["/actions/runs/81/jobs?filter=latest"] = self.jobs
        self.commands = {
            ("show", "-s", "--format=%P", self.sha): self.parent + " " + self.head,
            ("merge-base", self.parent, self.head): self.base,
            ("merge-tree", "--write-tree", self.parent, self.head): "tree",
            ("rev-parse", self.sha + "^{tree}"): "tree",
            ("merge-base", "--is-ancestor", self.sha, "main"): "",
            ("merge-base", "--is-ancestor", self.source, "main"): "",
            ("merge-base", self.source, self.sha): self.sha,
            ("rev-parse", self.source + ":" + w.MERGE_WORKFLOW): w.MERGE_WORKFLOW_BLOB,
            ("rev-parse", self.sha + ":" + w.MERGE_WORKFLOW): w.MERGE_WORKFLOW_BLOB,
        }

    def valid(self, main="main", tier="guarded"):
        with patch.object(w, "selection", return_value=tier), \
                patch.object(w, "api", side_effect=lambda s, path: self.responses[path]), \
                patch.object(w, "git", side_effect=lambda *cmd: self.commands[cmd]):
            return w.hosted_revision(self.state, self.pr, completed_main=main)

    def test_requires_original_checks_and_external_completion(self):
        with patch.object(w, "recover_external_replay", side_effect=AssertionError):
            self.assertFalse(self.valid(None))
            self.assertFalse(self.valid(tier="ui-only"))
        self.assertFalse(self.valid(tier="guided"))
        with patch.dict(self.state, auto=True):
            self.assertFalse(self.valid())
        with patch.dict(self.pr["statusCheckRollup"][0], conclusion="FAILURE"):
            self.assertFalse(self.valid())
        self.assertTrue(self.valid())
        self.assertEqual(self.state["mergeEvidence"]["parent"], self.parent)
        self.assertEqual(self.state["base"], self.base)

    def test_push_requires_exact_main_revision(self):
        self.run_info.update(event="push", head_branch="main")
        self.assertFalse(self.valid())
        self.run_info.update(head_sha=self.sha)
        self.job.update(head_sha=self.sha)
        with patch.dict(self.run_info, head_branch="feature/EX-2"):
            self.assertFalse(self.valid())
        self.assertTrue(self.valid())

    def test_no_stale_or_ambiguous_evidence(self):
        for target, delta in [(self.job, dict(head_sha=self.head)), (self.job, dict(run_id=82)),
                              (self.jobs, dict(total_count=2)), (self.job, dict(steps=[])),
                              (self.job["steps"][1], dict(conclusion="skipped")),
                              (self.run_info, dict(display_title="wrong")),
                              (self.run_info, dict(event="workflow_dispatch")),
                              (self.run_info, dict(path="other.yml"))]:
            with self.subTest(delta=delta), patch.dict(target, delta):
                self.assertFalse(self.valid())
        for cmd in [("rev-parse", self.sha + "^{tree}"),
                    ("rev-parse", self.source + ":" + w.MERGE_WORKFLOW),
                    ("merge-base", self.parent, self.head)]:
            with patch.dict(self.commands, {cmd: "changed"}):
                self.assertFalse(self.valid())
        with patch.dict(self.jobs, jobs=[self.job, self.job], total_count=2):
            self.assertFalse(self.valid())
        self.runs.insert(0, dict(self.run_info, conclusion="failure"))
        self.assertFalse(self.valid())
        self.assertNotIn("mergeEvidence", self.state)


class Transcript(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        changes = patch.object(w.policy, "changes", return_value=("diff", ["src/Reporting/Client/main.tsx"]))
        changes.start()
        self.addCleanup(changes.stop)

    def confirm(self, key, tier, path="src/Reporting/Client/main.tsx"):
        folder = self.root / key
        folder.mkdir()
        (folder / "brief.md").write_text("AC1")
        plan = dict(impact="cosmetic", paths=[path], reason="Label",
                    units=False, hosted=False, render="render", interaction="click")
        state = dict(key=key, phase="review", criteria=["AC1"], plan=plan, auto=False,
                     revision=1, recommendation="ui-only", head="head", base="base")
        state["version"] = w.brief_version(state, "AC1", state["criteria"])
        w.approve_review(folder, state, state["version"], tier)
        return scheduler.read(folder)

    def test_changed_textarea_default_revokes_ui_approval(self):
        path = "src/Reporting/Client/index.html"
        state = self.confirm("EX-1", "ui-only", path)
        state.update(phase="delivery", approval=state["version"], verified="previous",
                     local={"head": "previous"})
        folder = self.root / "EX-1"
        old = b"<textarea name=notes><span>Old</span></textarea>"
        blobs = [b"100644 blob a", old, b"100644 blob b", old.replace(b"Old", b"New")]
        with patch.object(w.policy, "changes", return_value=("updated", [path])), \
                patch.object(w.policy, "git_bytes", side_effect=blobs):
            self.assertRaisesRegex(RuntimeError, "Scope changed", w.reassess, folder, state)
        saved = scheduler.read(folder)
        self.assertEqual(saved["phase"], "review")
        self.assertIsNone(saved["approval"])
        for field in ("decision", "verified", "local"):
            self.assertNotIn(field, saved)

    def test_latest_output(self):
        for tier in ("guided", "guarded"):
            state = self.confirm(tier, tier)
            old = command_event("inspect", "old result")
            output = "setup\r\n  12 passed\r\nend\r\n"
            current = command_event("inspect", output)
            failed = command_event("inspect", output, 1)

            def verify(line, events):
                result = dict(report="", checks=[dict(id="AC1", command="inspect", result=line),
                                                 dict(id="AC1", command="npm test", result="1 passed")])
                w.verify_checks(state, result, events, unit_result(state["head"]))
                return result["local"]["checks"][0]

            for line in ("forged", "12 passed", "  12 pass", "old result", "setup\r\n  12 passed",
                         "", " ", None):
                self.assertRaises(RuntimeError, verify, line, [old, current])
            missing = command_event("inspect", "")
            del missing["item"]["aggregated_output"]
            for last in (missing, failed, command_event("inspect", None),
                         command_event("inspect", ""), command_event("inspect", "  \n")):
                self.assertRaises(RuntimeError, verify, "  12 passed", [current, last])
            check = verify("  12 passed", [failed, current, command_event("other", "ignored")])
            self.assertEqual(check["outputDigest"], w.digest(output))

    def test_archive_evidence(self):
        for tier in ("guided", "guarded"):
            state = self.confirm(tier, tier)
            units = unit_result(state["head"], "setup\r\n12 passed\r\n")
            result = dict(report="", checks=[dict(id="AC1", command="npm test", result="12 passed")])
            forged = [command_event("npm test", "12 passed")]
            for bad in (None, dict(units, head="old"), dict(units, exit_code=1),
                        dict(units, status="failed"), dict(units, command="echo"),
                        unit_result("head", ""), unit_result("head", "112 passed")):
                self.assertRaises(RuntimeError, w.verify_checks, state, result, [], bad)
            self.assertRaises(RuntimeError, w.verify_checks, state, result, forged)
            self.assertRaises(RuntimeError, w.verify_checks, state, result, forged, units)
            w.verify_checks(state, result, [], units)
            check = result["local"]["checks"][0]
            self.assertEqual(check["archiveHead"], state["head"])
            self.assertEqual(check["outputDigest"], w.digest(units["aggregated_output"]))
            state.update(phase="delivery", local=result["local"])
            for archive in ("head", "old", None):
                check["archiveHead"] = archive
                state["localDigest"] = w.digest(w.policy.canonical(state["local"]))
                if archive == "head":
                    w.reassess(self.root / tier, state)
                else:
                    self.assertRaisesRegex(RuntimeError, "Stale verification", w.reassess,
                                           self.root / tier, state)

    def test_preflight_and_phase_sandbox(self):
        tree = Path.cwd()
        with patch.object(w, "preflight") as probe:
            self.assertRaisesRegex(RuntimeError, "worker phase", w.session,
                                   self.root, dict(phase="delivery"), {}, "")
            probe.assert_not_called()
        with patch.object(w, "codex", return_value="native"):
            for phase in ("implementation", "planning", "verification", "delivery"):
                args = w.child_args(tree, phase)
                expected = "workspace-write" if phase == "implementation" else "read-only"
                self.assertEqual(args[args.index("--sandbox") + 1], expected)
                self.assertIn('approval_policy="never"', args)
                if os.name == "nt":
                    self.assertIn('windows.sandbox="unelevated"', args)
            with patch.object(w.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout=str(tree.parent), stderr="")):
                self.assertRaisesRegex(RuntimeError, "preflight", w.preflight, tree)

    def test_named_observations_survive_long_output(self):
        output = "  Passed T08_Example [2 ms]\nTotal tests: 1\n" + "workflow\n" * 100
        preview = w.archive_preview(unit_result("head", output))
        self.assertIn("  Passed T08_Example [2 ms]", preview["lines"])
        self.assertEqual(preview["outputDigest"], w.digest(output))

    def test_archive_install_and_failure(self):
        raw = b"Windows \x97 diagnostic\r\n12 passed \xe2\x9c\x93\r\n"

        def run(args, **kwargs):
            self.assertNotIn("TEST_PRIVATE", kwargs["env"])
            self.assertEqual(kwargs["env"]["UseSharedCompilation"], "false")
            self.assertEqual(kwargs["env"]["VSTestLogger"], "console%3Bverbosity=normal")
            if args[1] == "archive":
                with w.zipfile.ZipFile(args[-2], "w") as files:
                    files.comment = args[-1].encode()
                    files.writestr("package-lock.json", "{}")
            else:
                self.assertTrue((kwargs["cwd"] / "package-lock.json").exists())
            failed = args[1] == failure
            return SimpleNamespace(returncode=int(failed), stdout=diagnostic if failed else raw)

        cases = [
            ("archive", b"Invalid git revision", "git"),
            ("ci", b"Install failed", "dependencies"),
            ("test", b"Unable to resolve SDK", "verification"),
            ("test", b"Failed: 1, Passed: 3", "application"),
            ("test", b"UnauthorizedAccessException: Access is denied\nFailed: 1, Passed: 3", "permissions"),
            (None, b"", None),
        ]
        for failure, diagnostic, category in cases:
            with patch.dict(os.environ, TEST_PRIVATE="excluded"), patch.object(w, "head", return_value="head"), \
                    patch.object(w.shutil, "which", return_value="npm"), \
                    patch.object(w.stages, "check_private_storage") as storage, \
                    patch.object(w.subprocess, "run", side_effect=run) as calls:
                if failure:
                    with self.assertRaisesRegex(w.stages.StageFailed, failure + " failed") as error:
                        w.archive_units("head")
                    self.assertEqual(error.exception.category, category)
                else:
                    units = w.archive_units("head")
                    output = units["aggregated_output"]
                    self.assertEqual(output.encode("utf8", "surrogateescape"), raw)
                    preview = w.archive_preview(units)
                    self.assertEqual(preview["lines"], ["12 passed \u2713"])
                    expected = hashlib.sha256(raw).hexdigest()
                    self.assertEqual(preview["outputDigest"], expected)
                    for tier in ("guarded", "guided"):
                        state = self.confirm(tier, tier)
                        check = dict(id="AC1", command="npm test", result=preview["lines"][0])
                        result = dict(report="", checks=[check])
                        w.verify_checks(state, result, [], units)
                        self.assertEqual(result["local"]["checks"][0]["outputDigest"], expected)
                stages = ["archive", "ci", "test"]
                self.assertEqual([call.args[0][1] for call in calls.call_args_list],
                                 stages[:stages.index(failure)+1] if failure else stages)
                self.assertFalse(Path(calls.call_args_list[0].args[0][-2]).parent.exists())
                storage.assert_called_once()

    def test_archive_storage_failure_stops_before_running_repository_commands(self):
        with patch.object(w, "head", return_value="head"), patch.object(w.shutil, "which", return_value="npm"), \
                patch.object(w.stages, "check_private_storage", side_effect=w.stages.StageFailed(
                    "host storage denied", persistent=True)), patch.object(w.subprocess, "run") as execute:
            with self.assertRaisesRegex(w.stages.StageFailed, "host storage denied") as failure:
                w.archive_units("head")
            self.assertTrue(failure.exception.persistent)
            execute.assert_not_called()

    def test_archive_client_and_build_outputs_must_be_mapped(self):
        state = self.confirm("guarded", "guarded")
        units = unit_result(state["head"], "passed units\n")
        build = dict(unit_result(state["head"], "compiled\n"), command="npm run build")
        client = dict(unit_result(state["head"], "passed client\n"), command="npm run test:client")
        check = dict(id="AC1", command="npm test", result="passed units")
        result = dict(report="", checks=[check])
        with self.assertRaisesRegex(RuntimeError, "Missing mandatory local tier checks"):
            w.verify_checks(state, result, [], units, (build, client))
        result = dict(report="", checks=[check, dict(id="AC1", command=build["command"], result="compiled"),
                                         dict(id="AC1", command=client["command"], result="passed client")])
        w.verify_checks(state, result, [], units, (build, client))
        self.assertEqual([item["archiveHead"] for item in result["local"]["checks"]], [state["head"]] * 3)

    def test_archive_digest_distinguishes_invalid_bytes(self):
        for byte in (b"\x97", b"\x98", b"\xef\xbf\xbd"):
            raw = b"prefix " + byte + b"\r\nOK\r\n"
            units = unit_result("head", raw.decode("utf8", "surrogateescape"))
            self.assertEqual(w.archive_preview(units)["outputDigest"], hashlib.sha256(raw).hexdigest())

    def test_concurrent_decisions_and_evidence(self):
        barrier = Barrier(3)

        def worker(pair):
            key, tier = pair
            barrier.wait(timeout=10)
            state = self.confirm(key, tier)
            commands = ["render", "click"] if tier == "ui-only" else ["npm test"]
            result = dict(report="", checks=[dict(id="AC1", command=c, result=key) for c in commands])
            events = [command_event(c, key) for c in commands]
            self.assertEqual(state["approval"], state["version"])
            self.assertEqual(w.selection(state), tier)
            if tier == "ui-only":
                self.assertRaises(RuntimeError, w.verify_checks, state, result, events[:1])
            if tier == "ui-only":
                w.verify_checks(state, result, events)
            else:
                w.verify_checks(state, result, [], unit_result(state["head"], key))
            self.assertEqual(result["local"]["ticket"], key)
            return state, result["local"]

        pairs = list(zip(["EX-1", "EX-2", "EX-3"], w.policy.TIERS))
        with ThreadPoolExecutor(max_workers=3) as pool:
            records = list(pool.map(worker, pairs))
        for state, local in records:
            for other, evidence in records:
                if state == other:
                    continue
                self.assertNotEqual(state["version"], other["version"])
                self.assertRaises(RuntimeError, w.selection, dict(state, decision=other["decision"]))
                candidate = dict(state, phase="delivery", local=evidence,
                                 localDigest=w.digest(w.policy.canonical(evidence)))
                with patch.object(w.policy, "safe_scope", return_value=True):
                    self.assertRaisesRegex(RuntimeError, "Stale verification", w.reassess,
                                           self.root / state["key"], candidate)


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Seed only immutable fixture content. Every test gets independent files,
        # refs, index, config, remote and worktree registrations.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.seed = Path(tmp.name).resolve()
        original = Path.cwd()
        try:
            os.chdir(cls.seed)
            cls.populate()
        finally:
            os.chdir(original)

    @staticmethod
    def populate():
        w.git("init", "-b", "main")
        w.git("config", "user.email", "test@example.invalid")
        w.git("config", "user.name", "Test")
        w.git("config", "commit.gpgsign", "false")
        for name in ("project-plan", "project-implement"):
            path = Path(".agents/skills") / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text(name)
        Path("workflow").mkdir()
        Path("workflow/usage.md").write_text("## Verification tiers")
        label = Path("src/Reporting/Client/main.tsx")
        label.parent.mkdir(parents=True)
        label.write_text("<h1>Old</h1>")
        w.git("add", ".")
        w.git("commit", "-m", "base")
        w.git("remote", "add", "origin", "https://github.com/test/example.git")
        w.git("update-ref", "refs/remotes/origin/main", w.head())
        w.git("remote", "set-url", "--push", "origin", "https://github.com/test/example.git")

    def setUp(self):
        allowance = patch.dict(w.execution.DEFAULTS, plans=5)
        allowance.start()
        self.addCleanup(allowance.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.primary = Path(tmp.name).resolve() / "repo"
        shutil.copytree(self.seed, self.primary)
        os.chdir(self.primary)
        self.ui = False
        self.label = Path("src/Reporting/Client/main.tsx")
        self.folder = self.primary / ".git/ticket-runs/EX-1"
        self.remote = self.primary.parent / "remote.git"
        w.git("clone", "--bare", ".", str(self.remote))
        w.git("remote", "set-url", "origin", str(self.remote))
        self.folder.mkdir(parents=True)
        self.issue = dict(
            identifier="EX-1",
            id="id",
            title="Test",
            description="scope",
            url="link",
            comments=dict(nodes=[]),
            inverseRelations=dict(nodes=[]),
            assignee=dict(id="a"),
            state=dict(name="Ready for AI", type="unstarted"),
            team=dict(key="EX", states=dict(nodes=[
                dict(name="Ready for AI", type="unstarted", id="r"),
                dict(name="In Progress", type="started", id="i"), dict(name="Done", type="completed", id="d")])),
        )
        self.merged = False
        self.armed = False
        self.ci = "SUCCESS"
        self.remote_head = None
        self.pushed_head = None
        self.pr_created = False
        self.lose_push_reply = False
        self.lose_create_reply = False
        self.reject_create = False
        self.denied = False
        self.modes = []
        self.failed_phase = ""
        self.events = []
        self.commands = []
        original = w.run

        def command(*args, **kw):
            if args[:4] == ("git", "ls-remote", "--refs", "origin"):
                return f"{self.pushed_head}\t{args[-1]}" if self.pushed_head else ""
            if args[0] == "gh" or args[:2] == ("git", "push"):
                self.commands.append(args)
                if args[:2] == ("git", "push"):
                    self.pushed_head = args[-1].split(":")[0]
                    if self.lose_push_reply:
                        raise TimeoutError("lost push reply")
                if args[:3] == ("gh", "pr", "create"):
                    if self.reject_create:
                        raise TimeoutError("PR creation unavailable")
                    self.title = args[args.index("--title")+1]
                    self.pr_created = True
                if args[:3] in (("gh", "pr", "edit"), ("gh", "pr", "create")):
                    self.body = kw["data"]
                if args[:3] == ("gh", "pr", "create") and self.lose_create_reply:
                    raise TimeoutError("lost PR reply")
                return "https://github.com/test/example/pull/1"
            return original(*args, **kw)

        def github(*args):
            if args[:2] == ("repo", "view"):
                return dict(defaultBranchRef=dict(name="main"))
            if args[:2] == ("pr", "list"):
                if self.pr_created and self.lose_create_reply and "feature/EX-1" in args:
                    return [dict(number=1, headRefOid=self.pushed_head, isCrossRepository=False)]
                return []
            if args[:2] == ("pr", "view"):
                base = self.state()["base"]
                checks, _ = hosted_fixture(base, w.head())
                return dict(
                    id="PR_1", state="MERGED" if self.merged else "OPEN",
                    url="pull/1", title=self.title, body=self.body,
                    mergeCommit=dict(oid=getattr(self, "merge_oid", "merge")) if self.merged else None,
                    headRefOid=self.remote_head or w.head(), headRefName="feature/EX-1",
                    isCrossRepository=False,
                    autoMergeRequest=dict(mergeMethod="MERGE") if self.armed else None,
                    baseRefName="main", baseRefOid=base,
                    statusCheckRollup=[dict(c, conclusion=self.ci) for c in checks],
                )
            if args[:2] == ("api", "graphql"):
                self.commands.append(args)
                if self.denied:
                    raise RuntimeError("denied")
                self.armed = True
                return {}
            if args[0] == "api":
                _, responses = hosted_fixture(self.state()["base"], w.head())
                if hasattr(self, "merge_oid"):
                    responses["/commits/" + self.merge_oid] = dict(
                        responses["/commits/merge"], sha=self.merge_oid)
                path = args[1].removeprefix("repos/test/example")
                if path in responses:
                    return responses[path]
                return dict(
                    enforce_admins=dict(enabled=True),
                    allow_auto_merge=True,
                    allow_merge_commit=True,
                    permissions=dict(push=True, admin=False),
                    required_status_checks=dict(strict=True, contexts=["conventions", "Automated tests"]),
                )
            raise AssertionError(args)

        def update(*args, **kw):
            if kw["state"] == "i":
                self.issue["state"] = dict(name="In Progress", type="started")
            else:
                self.assertTrue(self.merged)
                self.issue["state"] = dict(name="Done", type="completed")
            return dict(issueUpdate=dict(success=True))

        real = w.subprocess.Popen

        def model(args, **kw):
            if args[0] != "fake":
                return real(args, **kw)
            self.assertIn("--ephemeral", args)
            self.assertNotIn("LINEAR_API_KEY", kw["env"])
            prompt = kw["stdin"].read().decode()
            job = json.loads(prompt.splitlines()[-1])
            if job["phase"] != "planning":
                self.assertNotIn("comments", job["ticket"])
                self.assertEqual(job["ticket"]["state"]["name"], "In Progress")
            self.modes.append(job["autoMerge"])
            phase = job["phase"]
            if phase == "verification":
                self.assertIn("publication assessment", prompt)
                self.assertIn("risks, rollback, results and limitations", prompt)
                self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                if self.ui:
                    self.assertNotIn("archiveUnits", job)
                else:
                    self.assertEqual(job["archiveUnits"]["head"], job["head"])
                    self.assertIn("1 passed", job["archiveUnits"]["lines"])
            self.events.append(phase)
            path = self.label if self.ui else getattr(self, "target", Path("edit.txt"))
            observations = ({"render": "New heading visible", "click": "Navigation works"}
                            if self.ui else {"npm test": "1 passed"})
            if job.get("reviewDraft"):
                self.assertEqual(phase, "implementation")
                self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                self.assertEqual(set(job["reviewDraft"]), {"edit.txt"})
            elif phase == "implementation":
                path.write_text("<h1>New</h1>" if self.ui else getattr(self, "edit", "approved"))
            msg = json.dumps(
                dict(
                    ok=phase != self.failed_phase, report="AC1 report " + phase + {
                        "implementation": "\nCommit: test(workflow): add fixture (EX-1)",
                        "verification": "\nChangelog: skip - fixture only",
                        "planning": getattr(self, "plan_update", ""),
                    }.get(phase, ""), paths=[path.as_posix()],
                    impact="cosmetic" if self.ui else "local", reason="Local fixture",
                    hosted=False, units=False, render="render" if self.ui else "",
                    interaction="click" if self.ui else "",
                    criteria=["AC1"], checks=[dict(id="AC1", command=c, result=line)
                                             for c, line in observations.items()]
                )
            )
            output = [
                dict(type="thread.started", thread_id=str(len(self.events))),
                dict(type="item.completed", item=dict(type="agent_message", text=msg)),
                *[command_event(c, line + "\n") for c, line in observations.items() if self.ui],
                dict(type="turn.completed"),
            ]
            class Process:
                stdout = io.BytesIO("\n".join(map(json.dumps, output)).encode())
                stderr = io.BytesIO(b"lin_api_examplecredential")
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def wait(self, timeout):
                    return 0

            return Process()

        for obj, name, value in [
            (w, "run", command),
            (w, "gh", github),
            (w, "ticket", lambda key: self.issue),
            (w, "linear", update),
            (w, "codex", lambda: "fake"),
            (w, "preflight", lambda tree: None),
            (w, "scan", lambda s: None),
            (w.subprocess, "Popen", model),
        ]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_real_archive_command(self):
        Path("package.json").write_text(json.dumps(dict(scripts=dict(test="node probe.js"))))
        probe = Path("probe.js")
        probe.write_text("""
            const fs = require('fs')
            if (process.env.TEST_PRIVATE || fs.existsSync('.git')) process.exit(1)
            fs.writeFileSync('generated', 'ok')
            console.log('archive success')
        """)
        w.git("add", "package.json", "probe.js")
        w.git("commit", "-m", "archive fixture")
        revision = w.head()
        probe.write_text("process.exit(2)")
        with patch.dict(os.environ, TEST_PRIVATE="excluded"):
            units = w.archive_units(revision)
        self.assertEqual(units["head"], revision)
        self.assertIn("archive success", units["aggregated_output"].splitlines())
        self.assertFalse(Path("generated").exists())
        w.git("commit", "-am", "failing fixture")
        self.assertRaisesRegex(RuntimeError, "Stale archive", w.archive_units, revision)
        self.assertRaisesRegex(RuntimeError, "test failed", w.archive_units, w.head())

    def invoke(self, action="/project-plan", value=None, auto=False, tier=None, retry_stage=None, *, rework=False):
        with patch.object(w, "archive_units", side_effect=unit_result) as runner:
            self.dispatch(action, value, auto, tier, retry_stage, rework=rework)
            self.archive_calls = runner.call_count
            if self.ui:
                runner.assert_not_called()

    def dispatch(self, action, value, auto, tier, retry_stage=None, *, rework=False):
        scheduler.worker(
            self.folder.parent,
            SimpleNamespace(action=action, tier=tier, key="EX-1", value=value, auto_merge=auto, parallel=2,
                            keys=["EX-1"], retry_stage=retry_stage, rework=rework),
        )

    def state(self):
        return json.loads((self.folder / "state.json").read_text())

    def approve(self):
        self.invoke("approve", self.state()["version"], tier="guarded")

    def test_pending_archive_retry_after_revision(self):
        self.invoke()
        with patch.object(w, "archive_units", side_effect=OSError("archive offline")):
            with self.assertRaisesRegex((RuntimeError, OSError), "archive offline"):
                self.dispatch("approve", self.state()["version"], False, "guarded")
        first = self.state()
        self.invoke("revise", "Does this change the requirements?")
        unchanged = self.state()
        self.assertEqual(unchanged["approval"], first["approval"])
        self.assertEqual(unchanged["currentStage"], "archive-units")
        self.plan_update = " with a changed acceptance criterion"
        self.invoke("revise", "Change the acceptance criterion")
        review = self.state()
        self.assertIsNone(review["approval"])
        with self.assertRaisesRegex(RuntimeError, "archive"):
            self.invoke("approve", review["version"], tier="guarded")
        self.assertEqual(self.state()["currentStage"], "archive-units")
        self.invoke("resume", retry_stage="archive-units")
        self.assertEqual(self.archive_calls, 1)
        self.assertEqual(self.state()["phase"], "publish")
        with self.assertRaises(RuntimeError):
            self.invoke("resume", retry_stage="archive-units")

    def test_tracker_metadata_and_wrong_state_type(self):
        self.invoke()
        self.issue["state"]["type"] = "completed"
        with self.assertRaisesRegex(RuntimeError, "status"):
            self.approve()
        self.assertNotIn("implementation", self.events)
        self.issue["state"]["type"] = "unstarted"
        self.issue["assignee"]["id"] = "different"
        with self.assertRaisesRegex(RuntimeError, "assignee changed"):
            self.approve()
        self.issue["assignee"]["id"] = "a"
        self.issue["assignee"]["name"] = "Updated display name"
        self.issue["comments"]["nodes"].append(dict(id="thanks", body="Thanks!"))
        self.issue["inverseRelations"]["nodes"].append(
            dict(type="related", issue=dict(identifier="EX-2", state=dict(type="started"))))
        self.approve()
        self.assertEqual(self.events.count("planning"), 1)

    def test_approval_stops_until_exact_start(self):
        self.invoke()
        version = self.state()["version"]
        args = SimpleNamespace(action="approve", plan_only=True, tier="guarded", key="EX-1",
                               value=version, auto_merge=False, parallel=2, keys=["EX-1"],
                               retry_stage=None, rework=False)
        for _ in range(2):
            scheduler.worker(self.folder.parent, args)
        before = self.state()
        self.assertEqual(before["awaitingStart"], version)
        with self.assertRaisesRegex(RuntimeError, "implement"):
            self.invoke("resume")
        with self.assertRaisesRegex(RuntimeError, "exact pending"):
            self.invoke("implement", "wrong")
        self.assertEqual(self.events.count("implementation"), 0)
        self.invoke("implement", version)
        self.assertEqual(self.events.count("implementation"), 1)
        self.assertEqual(self.state()["approvedDecision"], before["approvedDecision"])
        self.assertEqual(self.state()["phase"], "publish")

    def approve_through_dispatch(self):
        self.dispatch("approve", self.state()["version"], False, "guarded")

    def assert_publication(self, *, verification_attempts=1):
        # Count fake executable starts independently of the durable session and stage records.
        expected = ["planning", "implementation"] + ["verification"] * verification_attempts
        state = self.state()
        self.assertEqual(self.events, expected)
        self.assertEqual([record["phase"] for record in state["sessions"]], expected)
        self.assertEqual([record["ids"] for record in state["sessions"]],
                         [[str(n)] for n in range(1, len(expected) + 1)])
        delivery = state["stages"]["delivery-review"]
        self.assertEqual(delivery["status"], "completed")
        self.assertEqual(delivery["attempts"], 1)
        report = w.evidence(self.folder, state, "delivery")
        self.assertEqual(delivery["result"]["report"], report)
        for value in (state["verified"], state["base"], "guarded", "edit.txt", "AC1", "Hosted results are pending"):
            self.assertIn(value, report)
        self.assertIn("## Summary\n\n" + report, self.body)
        self.assertIn("## Verification\n\n" + w.evidence(self.folder, state, "verification"), self.body)
        self.assertEqual(state["prStatus"], "OPEN")

    def test_gate(self):
        with patch.object(w, "ticket", side_effect=OSError):
            self.assertRaises(OSError, self.invoke)
        self.issue["state"]["name"] = "Backlog"
        self.assertRaises(RuntimeError, self.invoke)
        self.issue["state"]["name"] = "Ready for AI"
        self.issue["assignee"] = None
        self.assertRaises(RuntimeError, self.invoke)
        self.issue["assignee"] = dict(id="a")
        self.issue["inverseRelations"]["nodes"] = [
            dict(type="blocks", issue=dict(identifier="EX-2", state=dict(type="started")))
        ]
        self.invoke()
        self.assertEqual(self.state()["waiting"], ["EX-2"])
        self.assertFalse(self.events)

    def test_explicit_decisions(self):
        self.invoke()
        version = self.state()["version"]
        for tier in (None, "continue", "ui-only"):
            self.assertRaises(RuntimeError, self.invoke, "approve", version, tier=tier)
        self.assertEqual(self.events, ["planning"])
        self.assertEqual(self.issue["state"]["name"], "Ready for AI")
        self.invoke("approve", version, tier="guided")
        state = self.state()
        self.assertEqual(state["decision"]["tier"], "guided")
        self.assertEqual(state["approval"], version)
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertRaises(RuntimeError, self.invoke, "approve", version, tier="guarded")
        self.invoke("resume")
        self.assertEqual(self.state()["decision"], state["decision"])

    def test_matching_decision_survives_resume_and_stale_version_is_rejected(self):
        self.invoke()
        version = self.state()["version"]
        self.assertRaises(RuntimeError, self.invoke, "approve", "0" * 64, tier="guarded")
        self.assertIsNone(self.state()["approval"])
        self.invoke("approve", version, tier="guarded")
        decision = self.state()["decision"]
        self.invoke("resume")
        self.assertEqual(self.state()["approval"], version)
        self.assertEqual(self.state()["decision"], decision)

    def test_cli_accepts_one_versioned_tier_decision(self):
        with patch.object(w.sys, "argv", ["run.py", "approve", "EX-1", "version", "guided"]), \
                patch.object(w, "launcher_preflight", return_value="published"), \
                patch.object(scheduler, "schedule") as schedule:
            w.main()
        args, = schedule.call_args.args
        self.assertEqual((args.action, args.keys, args.value, args.tier),
                         ("approve", ["EX-1"], "version", "guided"))

    def test_cli_checks_launcher_before_dispatch(self):
        with patch.object(w.sys, "argv", ["run.py", "/project-plan", "EX-1"]), \
                patch.object(w, "launcher_preflight", side_effect=RuntimeError("stale launcher")), \
                patch.object(scheduler, "schedule") as schedule:
            self.assertRaisesRegex(RuntimeError, "stale launcher", w.main)
            schedule.assert_not_called()
        self.assertFalse((self.folder / "state.json").exists())

    def test_launcher_rejects_changed_workflow_with_unrelated_edits_allowed(self):
        base = w.head()
        Path("notes.local").touch()
        w.require_published_launcher(base)
        with Path("workflow/usage.md").open("a", encoding="utf8") as usage:
            usage.write("\nNew workflow guidance\n")
        self.assertRaisesRegex(RuntimeError, "Launcher files differ", w.require_published_launcher, base)
        w.git("add", "workflow/usage.md")
        w.git("commit", "-m", "Update workflow guidance")
        self.assertRaisesRegex(RuntimeError, "Launcher files differ", w.require_published_launcher, base)

    def test_legacy_revision_finalizes_cached_planning_without_new_session(self):
        self.invoke()
        state = self.state()
        brief_path = w.brief_path(self.folder, state)
        brief = brief_path.read_text(encoding="utf8")
        result = state["stages"]["planning-review"]["result"]
        del state["plan"], state["recommendation"]
        state["version"] = w.approved_version(state, brief, state["criteria"])
        legacy_version = state["version"]
        state.update(phase="planning", feedback="Recover published verification plan",
                     revisionFrom=dict(phase="review", inputs=state["inputs"], brief=brief))
        with patch.object(w, "agent_environment", return_value="legacy-environment"):
            inputs = w.stage_input(state, w.agent_environment(), state["feedback"],
                                   producer=w.PRIOR_PLANNING_PRODUCERS[1])
            stage = state["stages"]["planning-review"]
            stage["input"] = w.stages.checksum(inputs)
            w.save(self.folder, state)
            with patch.object(w, "session", side_effect=AssertionError("planning was already completed")):
                self.invoke("resume")
        resumed = self.state()
        self.assertEqual(resumed["phase"], "review")
        self.assertEqual(resumed["plan"], w.planning_result(result))
        self.assertEqual(resumed["stages"]["planning-review"], stage)
        self.assertEqual(brief_path.read_text(encoding="utf8"), brief)
        self.assertNotEqual(resumed["version"], legacy_version)
        self.assertIsNone(resumed["approval"])

    def test_planning_result_rejects_incompatible_saved_schema(self):
        self.assertRaisesRegex(RuntimeError, "Incompatible planning-review", w.planning_result,
                               dict(ok=True, report="A", criteria=["A"], paths=[]))

    def test_interrupted_revision_reuses_result_without_replacing_approval_early(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        original = self.state()
        self.plan_update = " with new evidence"
        original_save = w.save

        def interrupt(folder, state):
            if state["phase"] == "review":
                raise OSError("interrupted checkpoint update")
            original_save(folder, state)

        with patch.object(w, "save", side_effect=interrupt):
            self.assertRaisesRegex(OSError, "interrupted checkpoint", self.invoke,
                                   "revise", "Review the new evidence")
        self.assertEqual(self.state()["approval"], original["approval"])
        self.invoke("resume")
        self.assertNotEqual(self.state()["version"], original["version"])
        self.assertIsNone(self.state()["approval"])
        self.assertEqual(self.events.count("planning"), 2)

    def test_unchanged_blocker_and_revision_reuse_checkpoint(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        original = self.state()
        self.invoke()
        self.invoke("revise", original["blocked"])
        self.assertRaises(RuntimeError, self.invoke, "resume")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.invoke("revise", "Check whether the reported evidence changes acceptance")
        self.invoke("revise", "Check whether the reported evidence changes acceptance")
        current = self.state()
        for field in ("phase", "version", "approval", "decision", "head", "implementation"):
            self.assertEqual(current[field], original[field])
        self.assertEqual(self.events, ["planning", "implementation", "verification", "planning"])

    def test_material_revision_preserves_tier_and_archive(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        before = self.state()
        self.plan_update = " with a changed acceptance criterion"
        self.invoke("revise", "Change the acceptance criterion")
        review = self.state()
        self.assertNotEqual(before["version"], review["version"])
        self.assertIsNone(review["approval"])
        self.assertEqual(review["head"], before["head"])
        self.failed_phase = ""
        self.invoke("approve", review["version"])
        after = self.state()
        self.assertEqual(after["decision"]["confirmedAt"], before["decision"]["confirmedAt"])
        self.assertEqual(after["stages"]["archive-units"], before["stages"]["archive-units"])
        self.assertEqual(self.archive_calls, 0)
        self.assertEqual(self.events.count("implementation"), 1)

    def test_application_failure_stops_at_verification_until_explicit_correction(self):
        self.target = Path("src/Reporting/fixture.cs")
        self.invoke()
        error = w.stages.StageFailed("Failed: 1, Passed: 3", category="application")
        with patch.object(w, "archive_units", side_effect=error) as archive:
            with self.assertRaisesRegex(RuntimeError, "Failed: 1"):
                self.approve_through_dispatch()
            state = self.state()
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "correct the approved code"):
                    self.dispatch("resume", None, False, None, "archive-units")
            archive.assert_called_once_with(state["head"])
        self.assertEqual(self.events, ["planning", "implementation"])
        self.assertEqual(self.state()["phase"], "verification")
        self.edit = "corrected"
        self.invoke("rework", state["approval"])
        self.assertEqual(self.state()["phase"], "publish")
        self.assertEqual(self.state()["approval"], state["approval"])
        self.assertEqual(self.events, ["planning", "implementation", "implementation", "verification"])

    def test_repeated_application_failure_needs_a_new_correction_after_clean_rework(self):
        self.target = Path("src/Reporting/fixture.cs")
        self.invoke()
        failure = w.stages.StageFailed("Failed: 1, Passed: 3", category="application")
        with patch.object(w, "archive_units", side_effect=failure) as archive:
            with self.assertRaisesRegex(RuntimeError, "Failed: 1"):
                self.approve_through_dispatch()
            token = self.state()["approval"]
            self.edit = "first correction"
            with self.assertRaisesRegex(RuntimeError, "Failed: 1"):
                self.dispatch("rework", token, False, None)
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "clean rework already ran"):
                    self.dispatch("rework", token, False, None)
            self.assertEqual(archive.call_count, 2)
        self.assertEqual(self.events, ["planning", "implementation", "implementation"])
        self.assertEqual(self.state()["phase"], "verification")

    def test_failed_review_is_bounded_across_runner_environment_changes(self):
        self.invoke()
        self.failed_phase = "verification"
        with self.assertRaisesRegex(RuntimeError, "AC1 report verification"):
            self.approve()
        original = self.state()
        for env in ("different runner", "yet another runner", "different runner"):
            with patch.object(w, "agent_environment", return_value=env):
                with self.assertRaisesRegex(RuntimeError, r"(?s)verification-review .*Fix the underlying condition"):
                    self.invoke("resume")
        final = self.state()
        self.assertEqual(final["stages"]["verification-review"]["attempts"], 2)
        self.assertEqual(final["stages"]["archive-units"], original["stages"]["archive-units"])
        self.assertEqual(final["implementation"], original["implementation"])
        self.assertEqual(final["approval"], original["approval"])
        self.assertEqual(self.events, ["planning", "implementation", "verification", "verification"])

    def test_unchanged_revision_feedback_cannot_cycle_through_planning(self):
        self.invoke()
        original = self.state()
        self.invoke("revise", "First concern")
        self.invoke("revise", "Second concern")
        for feedback in ("FIRST CONCERN", "Second concern"):
            self.invoke("revise", feedback)
        with self.assertRaisesRegex(RuntimeError, "Repeated revisions produced the same brief"):
            self.invoke("revise", "Same concern with different wording")
        self.assertEqual(self.state()["version"], original["version"])
        self.assertEqual(self.events, ["planning"] * 3)
        self.issue["description"] = "Scope and evidence updated"
        self.invoke("revise", "Review changed ticket scope")
        self.assertNotEqual(self.state()["version"], original["version"])
        self.assertEqual(self.events, ["planning"] * 4)

    def test_retry_for_an_inactive_stage_never_dispatches_a_worker(self):
        self.invoke()
        self.failed_phase = "verification"
        with self.assertRaises(RuntimeError):
            self.approve()
        state = self.state()
        state["stages"]["planning-review"]["status"] = "failed"
        w.save(self.folder, state)
        with self.assertRaisesRegex(RuntimeError, "not awaiting a retry in the verification phase"):
            self.invoke("resume", retry_stage="planning-review")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(self.state(), state)

    def test_external_failure_preserves_checkpoint_and_never_reworks(self):
        self.target = Path("src/Reporting/fixture.cs")
        self.invoke()
        error = w.stages.StageFailed("npm ci cannot access its cache", persistent=True, category="permissions")
        with patch.object(w, "archive_units", side_effect=error) as archive:
            self.assertRaisesRegex(RuntimeError, "cannot access its cache", self.dispatch,
                                   "approve", self.state()["version"], False, "guarded")
            self.assertRaisesRegex(RuntimeError, r"archive-units \(permissions\).*resume EX-1", self.dispatch,
                                   "resume", None, False, None)
        archive.assert_called_once()
        self.assertEqual(self.events, ["planning", "implementation"])
        self.assertEqual(self.state()["phase"], "verification")
        self.assertNotIn("archiveRepairs", self.state())

    def test_changed_selection_and_policy(self):
        self.invoke()
        version = self.state()["version"]
        with patch.object(w.policy, "VERSION", "changed"):
            self.assertRaises(RuntimeError, self.invoke, "approve", version, tier="guided")
        self.invoke("approve", version, tier="guided")
        state = self.state()
        state["decision"]["ticket"] = "EX-2"
        self.assertRaises(RuntimeError, w.selection, state)

    def test_ui_lifecycle(self):
        self.ui = True
        self.invoke()
        version = self.state()["version"]
        self.invoke("approve", version, tier="ui-only")
        state = self.state()
        self.assertEqual(state["approval"], version)
        self.assertEqual(state["local"]["tier"], "ui-only")
        self.assertEqual(state["local"]["head"], state["head"])
        self.assertEqual([c["command"] for c in state["local"]["checks"]], ["render", "click"])
        self.assertIn("Local npm test skipped", self.body)
        self.assertIn("Hosted npm test pending", self.body)
        with patch.dict(w.policy.SIGNERS, reviewer="public fixture"):
            self.invoke("prepare", "reviewer")
            statement = json.loads((self.folder / "statement.json").read_bytes())
            self.assertEqual(statement["omitted"], ["hosted npm test", "local npm test"])

    def test_authorized_refresh(self):
        self.invoke()
        version = self.state()["version"]
        self.invoke("approve", version, tier="guided")
        self.assertRaises(RuntimeError, self.invoke, "prepare", "reviewer")
        with patch.dict(w.policy.SIGNERS, reviewer="public fixture"):
            self.invoke("prepare", "reviewer")
            statement = json.loads((self.folder / "statement.json").read_bytes())
            self.assertEqual(statement["head"], self.state()["head"])
            self.assertEqual(statement["omitted"], ["hosted npm test"])
            (self.folder / "statement.json.sig").write_text("simulated")
            with patch.object(w.policy, "verify_signature", return_value=False):
                self.assertRaises(ValueError, self.invoke, "authorize", "reviewer")
                self.assertNotIn(w.policy.MARKER, self.body)
            with patch.object(w.policy, "verify_signature", return_value=True):
                self.invoke("authorize", "reviewer")
                self.assertIn(w.policy.MARKER, self.body)
                self.invoke("resume")
                self.assertEqual(self.state()["prEvidence"], w.digest(self.body))
                self.body += "external edit"
                self.assertRaisesRegex(RuntimeError, "PR evidence", self.invoke, "resume")

    def test_guided_drift(self):
        self.invoke()
        version = self.state()["version"]
        self.invoke("approve", version, tier="guided")
        tree = self.state()["worktree"]
        Path(tree, "behavior.py").write_text("print(1)")
        w.git("-C", tree, "add", "behavior.py")
        w.git("-C", tree, "commit", "-m", "feat(app): expand scope (EX-1)")
        self.assertRaisesRegex(RuntimeError, "Scope changed", self.invoke, "resume")
        self.assertNotIn("decision", self.state())
        self.assertTrue(Path(tree, "behavior.py").exists())

    def test_review(self):
        self.invoke()
        old = self.state()["version"]
        self.invoke("resume")
        self.plan_update = " with a changed criterion"
        self.invoke("revise", "clarify the criterion")
        self.assertRaises(RuntimeError, self.invoke, "approve", old, tier="guarded")
        w.brief_path(self.folder, self.state()).write_text("different")
        self.assertRaises(RuntimeError, self.approve)
        self.invoke("reject")
        self.assertRaises(RuntimeError, self.invoke, "resume")
        self.assertEqual(self.events, ["planning", "planning"])

    def test_changed_pr_evidence(self):
        self.invoke()
        self.approve()
        self.body = "missing"
        with self.assertRaisesRegex(RuntimeError, "PR evidence"):
            self.invoke("resume")

    def test_changelog(self):
        base = w.head()
        Path("CHANGELOG.md").write_text("## [Unreleased]\n\n### Added\n- Validation\n")
        w.git("add", "CHANGELOG.md")
        w.git("commit", "-m", "docs: record validation")
        w.changelog(base, w.head(), "Changelog: updated")
        for report in ("", "Changelog: skip - internal"):
            self.assertRaises(RuntimeError, w.changelog, base, w.head(), report)
        self.assertRaises(RuntimeError, w.changelog, base, base, "Changelog: updated")

    def test_manual(self):
        self.invoke()
        self.issue["assignee"] = None
        self.assertRaises(RuntimeError, self.approve)
        self.issue["assignee"] = dict(id="a")
        self.approve()
        self.assert_publication()
        self.assertEqual(len(self.commands), 2)
        self.assertEqual(self.state()["prStatus"], "OPEN")
        self.merged = True
        # Simulate a merge after main advanced without another head push.
        state = self.state()
        _, responses = hosted_fixture(state["base"], state["head"])
        responses["/commits/merge"]["parents"][0]["sha"] = "new"
        with patch.object(w, "api", side_effect=lambda s, path: responses[path]):
            self.assertRaisesRegex(RuntimeError, "revision evidence", self.invoke, "resume")
        self.assertEqual(self.issue["state"]["name"], "In Progress")
        self.assertNotIn("mergeSHA", self.state())
        self.invoke("resume")
        self.assertEqual(self.state()["mergeSHA"], "merge")
        self.assertEqual(self.state()["status"], "Done")

    def test_external_done_resume_requires_verified_merge_on_main(self):
        self.invoke()
        self.approve()
        self.issue["state"] = dict(name="Done", type="completed")
        self.assertRaisesRegex(RuntimeError, "Expected merged", self.invoke, "resume")
        self.merged = True
        self.merge_oid = self.state()["head"]
        self.remote_head = w.head()
        self.assertRaisesRegex(RuntimeError, "PR head", self.invoke, "resume")
        self.remote_head = None
        self.assertRaisesRegex(RuntimeError, "merge-base", self.invoke, "resume")
        self.assertEqual(self.state()["phase"], "publish")
        w.git("--git-dir", str(self.remote), "fetch", str(self.primary),
              "feature/EX-1:main")
        with patch.object(w, "linear", side_effect=AssertionError), \
                patch.object(w, "recover_external_replay", side_effect=AssertionError):
            self.ci = "FAILURE"
            self.assertRaisesRegex(RuntimeError, "CI failed", self.invoke, "resume")
            self.assertEqual(self.state()["phase"], "publish")
            self.ci = "SUCCESS"
            self.invoke("resume")
        self.assertEqual(self.state()["phase"], "done")
        self.assertEqual(self.state()["mergeSHA"], self.merge_oid)

    def test_repeat_plan_refreshes_queued_dependency(self):
        self.invoke()
        self.approve()
        dependency = dict(identifier="EX-1", state=dict(type="started"))
        other = dict(identifier="EX-3", state=dict(type="started"))
        child = dict(self.issue, identifier="EX-2", state=dict(self.issue["state"]),
                     inverseRelations=dict(nodes=[dict(type="blocks", issue=d)
                                                  for d in (dependency, other)]))
        child["state"] = dict(name="Ready for AI", type="unstarted")
        job = SimpleNamespace(action="/project-plan", key="EX-2", auto_merge=False, parallel=2)
        root = self.folder.parent
        with patch.object(w, "ticket", lambda key: child if key == "EX-2" else self.issue), \
                patch.object(w, "linear", side_effect=AssertionError):
            scheduler.worker(root, job)
            self.assertEqual(scheduler.read(root / job.key)["waiting"], ["EX-1", "EX-3"])
            self.issue["state"] = dependency["state"] = dict(name="Done", type="completed")
            self.merged = True
            self.merge_oid = self.state()["head"]
            w.git("--git-dir", str(self.remote), "fetch", str(self.primary),
                  "feature/EX-1:main")
            self.ci = "FAILURE"
            scheduler.worker(root, job)
            self.assertIn("CI failed", scheduler.read(root / job.key)["dependencyRecovery"][0])
            self.assertEqual(self.state()["phase"], "publish")
            self.assertEqual(scheduler.read(root / job.key)["waiting"], ["EX-1", "EX-3"])
            self.ci = "SUCCESS"
            for _ in range(2):
                scheduler.worker(root, job)
                queued = scheduler.read(root / job.key)
                self.assertEqual(queued["waiting"], ["EX-3"])
                self.assertEqual(queued["merges"], [self.merge_oid])
                self.assertFalse(queued["auto"])
                self.assertNotIn("worktree", queued)
            other["state"] = dict(name="Done", type="completed")
            with patch.object(w, "gh", return_value=[
                    dict(isCrossRepository=False, mergeCommit=dict(oid=self.merge_oid))]):
                scheduler.worker(root, job)
        self.assertEqual(self.state()["phase"], "done")
        self.assertEqual(scheduler.read(root / job.key)["base"], self.merge_oid)
        self.assertEqual(scheduler.read(root / job.key)["phase"], "review")

    def test_auto(self):
        self.invoke(auto=True)
        self.approve()
        self.assertEqual(len(self.commands), 2)
        (self.folder.parent / "approved-ci.json").write_text(
            '{"test/example":{"main":["conventions","Automated tests"]}}'
        )
        self.invoke("resume")
        args = self.commands[-1]
        self.assertEqual(args[:2], ("api", "graphql"))
        self.assertIn("enablePullRequestAutoMerge", args[3])
        self.assertIn("expectedHeadOid:$oid", args[3])
        self.assertIn("mergeMethod:MERGE", args[3])
        self.assertEqual(args[-1], "oid=" + self.state()["head"])
        self.assertTrue(self.state()["armed"])
        self.assertEqual(self.modes, [True] * 3)
        self.invoke("resume")
        self.assertEqual(len(self.commands), 3)
        self.ci = "FAILURE"
        self.assertRaises(RuntimeError, self.invoke, "resume")
        self.assertEqual(self.state()["ci"], {"conventions": "FAILURE", "Automated tests": "FAILURE"})
        self.assertEqual(self.state()["status"], "In Progress")

        self.armed = False
        self.ci = "SUCCESS"
        self.invoke("resume")
        self.assertEqual(len(self.commands), 3)
        self.assertIn("disabled", self.state()["mergeBlocker"])

    def test_manual_cannot_upgrade(self):
        self.invoke()
        self.assertRaises(RuntimeError, self.invoke, "resume", auto=True)
        self.approve()
        self.assertEqual(self.modes, [False] * 3)
        self.assertEqual(len(self.commands), 2)

    def test_denied_and_changed_head(self):
        self.invoke(auto=True)
        self.invoke("revise", "clarify")
        (self.folder.parent / "approved-ci.json").write_text(
            '{"test/example":{"main":["conventions","Automated tests"]}}'
        )
        self.denied = True
        self.approve()
        self.assertIn("denied", self.state()["mergeBlocker"])
        self.assertEqual(self.state()["prStatus"], "OPEN")
        self.assertFalse(self.state()["armed"])
        self.remote_head = "different"
        self.assertRaises(RuntimeError, self.invoke, "resume")
        self.assertEqual(len(self.commands), 3)
        self.assertEqual(self.state()["status"], "In Progress")

    def test_clean_rework_after_revised_approval(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        old = self.state()
        self.plan_update = " with a changed criterion"
        self.invoke("revise", "clarify the new criterion")
        self.assertRaises(RuntimeError, self.invoke, "approve", self.state()["version"])
        current = self.state()
        self.assertNotEqual(current["version"], old["version"])
        self.assertRaises(RuntimeError, self.invoke, "rework", old["version"])
        self.failed_phase = ""
        self.edit = "revised"
        self.invoke("rework", current["version"])
        self.assertEqual(self.events[-2:], ["implementation", "verification"])
        self.assertEqual(self.state()["verified"], self.state()["head"])

    def test_approve_rework_starts_with_implementation_and_verifies_the_new_head(self):
        self.invoke()
        first = self.state()["version"]
        with self.assertRaisesRegex(RuntimeError, "approved unpublished version"):
            self.invoke("approve", first, tier="guarded", rework=True)
        self.assertEqual(self.state()["phase"], "review")

        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        old = self.state()
        self.plan_update = " with a changed criterion"
        self.invoke("revise", "clarify the new criterion")
        version = self.state()["version"]
        self.assertNotEqual(version, first)
        with self.assertRaisesRegex(RuntimeError, "Wrong version"):
            self.invoke("approve", first, rework=True)

        extra = Path(old["worktree"]) / "extra.txt"
        extra.write_text("operator draft", encoding="utf8")
        with self.assertRaisesRegex(RuntimeError, "outstanding changes"):
            self.invoke("approve", version, rework=True)
        self.assertEqual(self.state()["phase"], "review")
        self.assertIsNone(self.state()["approval"])
        self.assertEqual(extra.read_text(encoding="utf8"), "operator draft")
        extra.unlink()

        self.failed_phase = ""
        self.edit = "revised"
        offset = len(self.events)
        self.invoke("approve", version, rework=True)
        current = self.state()
        self.assertEqual(self.events[offset:], ["implementation", "verification"])
        self.assertEqual(self.archive_calls, 1)
        self.assertEqual(current["approval"], version)
        self.assertEqual(current["reworkHistory"][-1]["cleanApproval"], version)
        self.assertNotEqual(current["head"], old["head"])
        self.assertEqual(current["verified"], current["head"])

        self.invoke("approve", version, rework=True)
        self.assertEqual(self.events[offset:], ["implementation", "verification"])
        self.assertEqual(self.state()["reworkHistory"], current["reworkHistory"])

    def test_rework_review_and_reverification(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        old = self.state()
        tree = Path(old["worktree"])
        edit = tree / "edit.txt"
        edit.write_text("correction")
        self.assertRaisesRegex(RuntimeError, "outstanding", self.invoke, "resume")
        self.assertRaisesRegex(RuntimeError, "version", self.invoke, "rework", "wrong")
        extra = tree / "extra"
        extra.write_text("unrelated")
        self.assertRaisesRegex(RuntimeError, "untracked", self.invoke, "rework", old["version"])
        extra.unlink()
        self.failed_phase = ""
        self.invoke("rework", old["version"])
        new = self.state()
        self.assertNotEqual(new["head"], old["head"])
        self.assertEqual(new["verified"], new["head"])
        self.assertEqual(new["reworkHistory"][0]["head"], old["head"])
        self.assertEqual(new["approvedDecision"], old["approvedDecision"])
        self.assertEqual(edit.read_text(), "correction")
        self.assertEqual(self.events[-2:], ["implementation", "verification"])
        self.assertRaisesRegex(RuntimeError, "unpublished", self.invoke, "rework", old["version"])

    def test_rework_rejects_changed_draft_and_scope(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        old = self.state()
        tree = Path(old["worktree"])
        edit = tree / "edit.txt"
        edit.write_text("correction")
        with patch.object(w, "session", side_effect=lambda *a, **kw: edit.write_text("changed")):
            self.assertRaisesRegex(RuntimeError, "Draft changed", self.invoke, "rework", old["version"])
        self.assertEqual(self.state()["head"], old["head"])
        self.assertEqual(w.git("-C", str(tree), "diff", "--cached", "--name-only"), "")
        (tree / self.label).write_text("unapproved")
        self.assertRaisesRegex(RuntimeError, "approved tracked", self.invoke, "rework", old["version"])

    def test_legacy_approval_display_and_tier_integrity(self):
        self.invoke()
        s = self.state()
        s.pop("plan")
        s.pop("recommendation")
        brief = w.brief_path(self.folder, s).read_text(encoding="utf8")
        token = w.digest(json.dumps([s["key"], s["auto"], s["revision"], brief, s["criteria"]]))
        s.update(approval=token, version=token, phase="publish")
        w.save(self.folder, s)
        self.invoke()
        self.assertEqual(self.state(), s)
        self.assertEqual(self.events, ["planning"])
        s["decision"] = {}
        w.save(self.folder, s)
        self.assertRaisesRegex(RuntimeError, "Incomplete", self.invoke)

    def test_recover_exact_blocked_draft(self):
        self.invoke()
        self.failed_phase = "implementation"
        self.assertRaises(RuntimeError, self.approve)
        state = self.state()
        path = Path(state["worktree"], "edit.txt")
        path.write_text("external edit")
        with self.assertRaisesRegex(RuntimeError, "Draft changed"):
            self.invoke("resume")
        path.write_text("approved")
        self.failed_phase = ""
        self.invoke("resume")
        self.assertEqual(self.state()["approval"], state["approval"])
        self.assertEqual(self.state()["prStatus"], "OPEN")
        self.assertEqual(self.events.count("implementation"), 2)

    def test_explicit_rework_repairs_a_sealed_draft_under_the_same_approval(self):
        self.invoke()
        self.failed_phase = "implementation"
        self.assertRaises(RuntimeError, self.approve)
        old = self.state()
        self.failed_phase = ""
        self.edit = "corrected approved draft"
        self.invoke("rework", old["approval"])
        state = self.state()
        self.assertEqual(state["approval"], old["approval"])
        self.assertEqual(w.git("-C", state["worktree"], "show", "HEAD:edit.txt"), self.edit)
        self.assertEqual(state["prStatus"], "OPEN")

    def test_revise_rejected_draft_requires_fresh_approval_and_verification(self):
        self.invoke()
        self.failed_phase = "implementation"
        with self.assertRaisesRegex(RuntimeError, "AC1 report implementation"):
            self.approve()
        original = self.state()
        path = Path(original["worktree"], "edit.txt")
        self.assertTrue(original["pendingDraft"])
        self.failed_phase = ""
        self.plan_update = "\nCorrect the rejected draft and test the reported failure."
        self.invoke("revise", "Correct the rejected draft and test the reported failure.")
        review = self.state()
        self.assertEqual(review["phase"], "review")
        self.assertIsNone(review["approval"])
        self.assertNotEqual(review["version"], original["version"])
        self.assertEqual(review["head"], original["head"])
        self.assertEqual(path.read_text(), "approved")
        with self.assertRaisesRegex(RuntimeError, "Wrong version"):
            self.invoke("approve", original["version"], tier="guarded")
        path.write_text("changed after revision")
        with self.assertRaisesRegex(RuntimeError, "Saved draft changed"):
            self.approve()
        path.write_text("approved")
        self.edit = "corrected under the revised approval"
        self.approve()
        final = self.state()
        self.assertEqual(final["approval"], review["version"])
        self.assertEqual(final["verified"], final["head"])
        self.assertEqual(w.git("-C", final["worktree"], "show", "HEAD:edit.txt"), self.edit)
        self.assertEqual(self.events, ["planning", "implementation", "planning", "implementation",
                                       "verification"])

    def test_unchanged_revision_restores_rejected_draft_seal(self):
        self.invoke()
        self.failed_phase = "implementation"
        with self.assertRaisesRegex(RuntimeError, "AC1 report implementation"):
            self.approve()
        original = self.state()
        self.failed_phase = ""
        self.invoke("revise", "Review whether the existing criteria already cover the failure.")
        restored = self.state()
        self.assertEqual(restored["approval"], original["approval"])
        self.assertEqual(restored["pendingDraft"], original["pendingDraft"])
        self.assertEqual(restored["phase"], "implementation")
        self.assertNotIn("revisionDraft", restored)
        self.assertEqual(self.events, ["planning", "implementation", "planning"])

    def test_repeat_plan_and_exact_approval_retry_after_block(self):
        self.invoke()
        self.invoke()
        self.failed_phase = "implementation"
        self.assertRaises(RuntimeError, self.approve)
        s = self.state()
        token = s["approval"]
        brief = w.brief_path(self.folder, s)
        original = brief.read_text()
        brief.write_text("stale copy")
        w.save(self.folder, dict(s, version="outdated", criteria=["wrong"]))
        self.invoke()
        self.assertEqual(self.events, ["planning", "implementation"])
        self.assertEqual(self.state(), s)
        self.assertEqual(brief.read_text(), original)
        self.assertEqual(next(self.folder.glob("displaced-*.md")).read_text(), "stale copy")
        self.assertRaises(RuntimeError, self.invoke, "approve", "0" * 64)
        self.failed_phase = ""
        self.invoke("approve", token)
        self.assertEqual(self.state()["approvedAt"], s["approvedAt"])
        self.assertEqual(self.state()["phase"], "publish")
        self.invoke()
        self.assertEqual(self.events, ["planning", "implementation", "implementation",
                                       "verification"])

    def test_recover_old_plan_only_with_matching_human_approval(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        s = self.state()
        (self.folder / ("approved-" + s["approval"] + ".json")).unlink()
        w.brief_path(self.folder, s).unlink()
        w.save(self.folder, dict(s, approval="f" * 64))
        self.assertRaisesRegex(RuntimeError, "exact approved", self.invoke, "resume")
        self.assertFalse(w.brief_path(self.folder, s).exists())
        w.save(self.folder, s)
        self.failed_phase = ""
        self.invoke("resume", retry_stage="verification-review")
        self.assert_publication(verification_attempts=2)

    def test_resume_after_commit_before_checkpoint(self):
        self.invoke()
        commit = w.ticket_commit

        def interrupt(subject):
            commit(subject)
            raise RuntimeError("interrupted after commit")

        with patch.object(w, "ticket_commit", interrupt):
            self.assertRaisesRegex(RuntimeError, "interrupted after commit", self.approve)
        self.invoke("resume")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(self.state()["phase"], "publish")
        self.assertEqual(self.state()["stages"]["commit"]["status"], "completed")

    def test_retry_metadata_gate_checks_original_draft(self):
        self.invoke()
        with patch.object(w.conventions, "validate", side_effect=RuntimeError("gate")):
            self.assertRaisesRegex(RuntimeError, "gate", self.approve)
        s = self.state()
        self.assertIn("pendingDraft", s)
        path = Path(s["worktree"], "edit.txt")
        path.write_text("someone else's change")
        self.assertRaisesRegex(RuntimeError, "Draft changed", self.invoke, "resume")
        path.write_text("approved")
        self.invoke("resume", retry_stage="commit-metadata")
        self.assertNotIn("pendingDraft", self.state())
        self.assertEqual(self.state()["phase"], "publish")
        self.assertEqual(self.events.count("planning"), 1)
        self.assertEqual(self.events.count("implementation"), 1)

    def interrupt_after_review(self, name, action, *args):
        real_save = w.save

        def stop_after_review(folder, state):
            real_save(folder, state)
            if state.get("reviewedDraft", {}).get("stage") == name:
                raise KeyboardInterrupt

        with patch.object(w, "save", side_effect=stop_after_review):
            with self.assertRaises(KeyboardInterrupt):
                action(*args)
        saved = self.state()
        self.assertEqual(saved["phase"], "implementation")
        self.assertIn("pendingDraft", saved)
        self.assertEqual(saved["stages"][name]["status"], "completed")
        return saved

    def test_interrupted_checkpoint_resumes_saved_implementation_before_commit(self):
        self.invoke()
        self.interrupt_after_review("implementation-review", self.approve)
        worker = w.packaged_worker_text().replace("## Npm draft review", "## Npm draft review\nUnused")
        with patch.object(w, "packaged_worker_text", return_value=worker):
            self.invoke("resume")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(self.state()["phase"], "publish")

    def test_resume_rechecks_implementation_and_read_only_draft_guidance(self):
        self.invoke()
        saved = self.interrupt_after_review("implementation-review", self.approve)
        self.edit = "must not overwrite the sealed draft"
        self.addCleanup(w.phase_instructions.cache_clear)
        worker = w.packaged_worker_text().replace("## Implementation", "## Implementation\nNew rule")
        with patch.object(w, "packaged_worker_text", return_value=worker) as source:
            w.phase_instructions.cache_clear()
            reviewed = self.interrupt_after_review("draft-review", self.invoke, "resume")
            self.assertEqual(reviewed["pendingDraft"], saved["pendingDraft"])
            self.assertIsNone(w.reviewed_draft(reviewed, "other environment"))
            damaged = deepcopy(reviewed)
            damaged["stages"]["draft-review"]["result"]["report"] = "changed"
            with self.assertRaisesRegex(RuntimeError, "Saved draft review changed"):
                w.reviewed_draft(damaged, "other environment")
            source.return_value = worker.replace("## Npm draft review", "## Npm draft review\nNew review")
            w.phase_instructions.cache_clear()
            self.invoke("resume")
        self.assertEqual(self.events.count("implementation"), 3)
        self.assertEqual(self.state()["phase"], "publish")
        self.assertEqual(Path(saved["worktree"], "edit.txt").read_text(), "approved")

    @patch.object(w, "agent_environment", new=lambda: "host")
    def test_resume_rechecks_repair_with_original_input_and_repaired_output(self):
        self.invoke()
        self.failed_phase = "implementation"
        with self.assertRaises(RuntimeError):
            self.approve()
        old = self.state()
        self.failed_phase = ""
        self.edit = "repaired"
        saved = self.interrupt_after_review("draft-repair", self.invoke, "rework", old["approval"])
        self.assertNotEqual(saved["pendingDraft"], old["pendingDraft"])
        self.assertEqual(saved["reviewedDraft"]["sourceDraft"], old["pendingDraft"])
        self.assertEqual(w.reviewed_draft(saved), saved["stages"]["draft-repair"]["result"])
        worker = w.packaged_worker_text().replace("## Implementation", "## Implementation\nNew rule")
        with patch.object(w, "packaged_worker_text", return_value=worker):
            self.assertIsNone(w.reviewed_draft(saved))
        self.invoke("resume")
        self.assertEqual(self.events.count("implementation"), 2)
        self.assertEqual(self.state()["phase"], "publish")

    def test_ticket_commit_requires_configured_git_identity(self):
        with patch.dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull):
            for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
                        "EMAIL", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"):
                os.environ.pop(key, None)
            w.git("config", "--unset", "user.email")
            Path("edit.txt").write_text("approved")
            w.git("add", "edit.txt")
            base, staged = w.head(), w.git("write-tree")
            with self.assertRaisesRegex(w.stages.StageFailed, "user.name and user.email") as failure:
                w.ticket_commit("fixture")
            self.assertEqual(failure.exception.category, "configuration")
            self.assertEqual(w.head(), base)
            self.assertEqual(w.git("write-tree"), staged)

            w.git("config", "user.email", "test@example.invalid")
            w.git("config", "--unset", "user.name")
            self.assertRaises(w.stages.StageFailed, w.ticket_commit, "fixture")
            self.assertEqual(w.head(), base)
            self.assertEqual(w.git("write-tree"), staged)

            w.git("config", "user.name", "Test")
            w.ticket_commit("fixture")
            self.assertEqual(w.git("show", "-s", "--format=%an <%ae> %cn <%ce>"),
                             "Test <test@example.invalid> Test <test@example.invalid>")
            self.assertEqual(w.git("rev-parse", "HEAD^{tree}"), staged)

    def test_retry_failed_commit_only_with_unchanged_index(self):
        self.invoke()
        with patch.object(w, "ticket_commit", side_effect=RuntimeError("missing identity")):
            self.assertRaisesRegex(RuntimeError, "missing identity", self.approve)
        state = self.state()
        tree = state["worktree"]
        self.assertEqual(w.git("-C", tree, "write-tree"), state["pendingTree"])
        path = Path(tree, "edit.txt")
        path.write_text("unreviewed")
        w.git("-C", tree, "add", "edit.txt")
        self.assertRaisesRegex(RuntimeError, "Staged tree changed", self.invoke, "resume")
        path.write_text("approved")
        w.git("-C", tree, "add", "edit.txt")
        self.invoke("resume", retry_stage="commit")
        self.assertEqual(self.events.count("implementation"), 1)
        self.assertEqual(self.state()["prStatus"], "OPEN")
        self.assertNotIn("pendingTree", self.state())

    def test_failure_and_resume(self):
        self.invoke()
        self.failed_phase = "verification"
        self.assertRaises(RuntimeError, self.approve)
        self.failed_phase = ""
        self.assertRaisesRegex(RuntimeError, "--retry-stage verification-review", self.invoke, "resume")
        with patch.object(w, "scan", side_effect=RuntimeError):
            self.assertRaises(RuntimeError, self.invoke, "resume", retry_stage="verification-review")
        self.assertFalse(self.commands)
        reviews = self.events.count("verification")
        with patch.object(w, "publish", side_effect=RuntimeError):
            self.assertRaises(RuntimeError, self.invoke, "resume", retry_stage="verification-scan")
        self.assertEqual(self.events.count("verification"), reviews)
        w.git("-C", self.state()["worktree"], "commit", "--allow-empty", "-m", "changed")
        self.assertRaises((RuntimeError, ValueError), self.invoke, "resume")
        self.assertFalse(self.commands)
        self.assertEqual(self.events.count("implementation"), 1)

        self.assertNotIn("verified", self.state())
        self.assertEqual(self.state()["phase"], "verification")

    def test_delivery_retry_requires_intact_reports_without_restarting_workers(self):
        self.invoke()
        with patch.object(w, "delivery_report", side_effect=TimeoutError("render interrupted")):
            self.assertRaisesRegex(TimeoutError, "render interrupted", self.approve)
        state = self.state()
        self.assertEqual(state["phase"], "delivery")
        self.assertFalse(self.commands)
        for name in ("implementation", "verification"):
            path = self.folder / (name + ".md")
            original = path.read_bytes()
            path.write_text("changed")
            with self.assertRaisesRegex(RuntimeError, "Checkpoint altered"):
                w.delivery_report(self.folder, state)
            path.write_bytes(original)
        self.assertRaisesRegex(RuntimeError, "--retry-stage delivery-review", self.invoke, "resume")
        self.invoke("resume", retry_stage="delivery-review")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(self.state()["stages"]["delivery-review"]["attempts"], 2)
        self.assertEqual(self.state()["prStatus"], "OPEN")

    def test_old_pending_delivery_rechecks_publication_judgment(self):
        self.invoke()
        save = w.save

        def stop_after_verification(folder, state):
            save(folder, state)
            if state["phase"] == "delivery":
                raise KeyboardInterrupt

        with patch.object(w, "save", side_effect=stop_after_verification):
            with self.assertRaises(KeyboardInterrupt):
                self.approve()
        old = self.state()
        del old["local"]["publicationAssessment"]
        old["localDigest"] = w.digest(w.policy.canonical(old["local"]))
        old["stages"]["verification-review"]["input"] = "old runner"
        updating = dict(old, number=1, revalidatingPR=True, prEvidence="existing body digest")
        with patch.object(w, "save"):
            w.restore_verification(self.folder, updating)
        self.assertEqual(updating["phase"], "verification")
        self.assertEqual(updating["prEvidence"], "existing body digest")
        w.save(self.folder, old)
        self.invoke("resume")
        self.assertEqual(self.events, ["planning", "implementation", "verification", "verification"])
        self.assertEqual(self.state()["approval"], old["approval"])
        self.assertEqual(self.state()["prStatus"], "OPEN")

    def test_publication_reconciles_lost_push_and_pr_responses_without_repeating_stages(self):
        self.invoke()
        self.lose_push_reply = True
        self.lose_create_reply = True
        with patch.object(w, "scan", return_value=None) as scan:
            self.assertRaisesRegex(TimeoutError, "lost push reply", self.approve)
            self.assertRaisesRegex(TimeoutError, "lost PR reply", self.invoke, "resume")
            self.invoke("resume")
            self.assertEqual(scan.call_count, 2)  # Verification and publication each ran once.
        self.assertEqual(self.archive_calls, 0)
        self.assert_publication()
        self.assertEqual(sum(args[:2] == ("git", "push") for args in self.commands), 1)
        self.assertEqual(sum(args[:3] == ("gh", "pr", "create") for args in self.commands), 1)
        state = self.state()
        self.assertEqual(state["prStatus"], "OPEN")
        self.assertEqual(state["stages"]["branch-push"]["status"], "completed")
        self.assertEqual(state["stages"]["pr-create"]["status"], "completed")

    def test_retry_pr_creation_skips_the_completed_push_and_verification(self):
        self.invoke()
        self.reject_create = True
        self.assertRaisesRegex(TimeoutError, "PR creation unavailable", self.approve)
        self.reject_create = False
        self.assertRaisesRegex(RuntimeError, "--retry-stage pr-create", self.invoke, "resume")
        self.invoke("resume", retry_stage="pr-create")
        self.assertEqual(self.archive_calls, 0)
        self.assert_publication()
        self.assertEqual(sum(args[:2] == ("git", "push") for args in self.commands), 1)
        self.assertEqual(sum(args[:3] == ("gh", "pr", "create") for args in self.commands), 2)

    def test_repeated_linear_failures_never_start_implementation(self):
        self.invoke()
        with patch.object(w, "linear", side_effect=TimeoutError("Linear unavailable")) as update:
            with self.assertRaises(TimeoutError):
                self.approve()
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "--retry-stage start-transition"):
                    self.invoke("resume")
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "Fix the underlying condition"):
                    self.invoke("resume", retry_stage="start-transition")
            self.assertEqual(update.call_count, 2)
        self.assertEqual(self.events, ["planning"])
        self.assertEqual(self.state()["phase"], "implementation")
        self.assertEqual(self.issue["state"]["name"], "Ready for AI")

    def test_repeated_auto_merge_failure_is_bounded(self):
        self.invoke(auto=True)
        (self.folder.parent / "approved-ci.json").write_text(
            '{"test/example":{"main":["conventions","Automated tests"]}}'
        )
        self.denied = True
        self.approve()
        for _ in range(3):
            self.invoke("resume")
        self.assertEqual(sum(args[:2] == ("api", "graphql") for args in self.commands), 1)
        self.invoke("resume", retry_stage="auto-merge")
        for _ in range(3):
            self.invoke("resume", retry_stage="auto-merge")
        self.assertEqual(sum(args[:2] == ("api", "graphql") for args in self.commands), 2)
        self.assertIn("Fix the underlying condition", self.state()["mergeBlocker"])
        self.assertEqual(self.events, ["planning", "implementation", "verification"])

    def test_transition_recovery(self):
        self.invoke()
        self.assertEqual(self.issue["state"]["name"], "Ready for AI")
        def lost_response(*args, **kwargs):
            self.issue["state"] = dict(name="In Progress", type="started")
            raise TimeoutError
        with patch.object(w, "linear", lost_response):
            self.assertRaises(TimeoutError, self.approve)
        self.assertEqual(self.events, ["planning"])
        with patch.object(w, "linear", side_effect=AssertionError):
            self.invoke("resume")
        self.assertEqual(len(self.state()["transitions"]), 1)
        self.issue["state"]["name"] = "Ready for AI"
        self.assertRaises(RuntimeError, self.invoke, "resume")
        for record in self.state()["sessions"]:
            log = self.folder / "agent-logs" / record["log"]
            self.assertIn("[REDACTED]", log.with_suffix(".log").read_text())
            self.assertIn("thread.started", log.with_suffix(".jsonl").read_text())

    def test_evidence(self):
        self.invoke()
        self.approve()
        schema = json.loads((self.folder / "output.json").read_text(encoding="utf8"))
        check = schema["properties"]["checks"]["items"]["properties"]
        self.assertEqual(check["id"]["enum"], self.state()["criteria"])
        result = dict(report="passed", checks=[dict(id="A", command="npm test", result="ok")])
        event = dict(type="item.completed", item=dict(type="command_execution",
                     command="npm test", status="completed", exit_code=1, aggregated_output="ok"))
        for ids, events in [(["A"], []), (["A"], [event]), (["A","B"], [event])]:
            self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=ids), result, events)
        event["item"].update(command="echo 'npm test'", exit_code=0)
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event])
        event["item"].update(command="echo /bin/bash -c 'npm test'")
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event])
        event["item"].update(command="/bin/bash -lc 'npm test'")
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event])
        event["item"].update(command="/bin/bash -lc 'inspect'")
        result["checks"].append(dict(id="A", command="inspect", result="ok"))
        w.verify_checks(dict(self.state(), criteria=["A"]), result, [event],
                        unit_result(self.state()["head"], "ok"))

        shell = r'"C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command '
        units = unit_result(self.state()["head"], "ok")
        state = dict(self.state(), criteria=["A"])
        event["item"]["command"] = shell + "'inspect'"
        w.verify_checks(state, result, [event], units)
        for cmd in (shell[1:] + "'inspect'", shell + "'inspect; other'", "echo " + shell + "'inspect'"):
            event["item"]["command"] = cmd
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event], units)

        inspection = "git grep -n -E 'AC0[1-9]|AC10' -- specs/acceptance-criteria.md"
        result["checks"][1]["command"] = inspection
        escaped_shell = shell.replace("\\", "\\\\")
        event["item"]["command"] = escaped_shell + f'"{inspection}"'
        w.verify_checks(state, result, [event], units)
        for cmd in (escaped_shell + f'"{inspection}; other"',
                    "echo " + event["item"]["command"]):
            event["item"]["command"] = cmd
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event], units)

        inspection = 'python -I -B -c "print(123)"'
        result["checks"][1]["command"] = inspection
        encoded = r'"python -I -B -c \"print(123)\""'
        event["item"]["command"] = escaped_shell + encoded
        w.verify_checks(state, result, [event], units)
        for bad in (escaped_shell + encoded + " other", escaped_shell + encoded[:-1] + '; other"',
                    escaped_shell + encoded.replace("123", "124"), "bash -c " + encoded):
            event["item"]["command"] = bad
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event], units)
        event["item"]["command"] = escaped_shell + encoded
        event["item"]["exit_code"] = 1
        self.assertRaises(RuntimeError, w.verify_checks, state, result, [event], units)
        event["item"]["exit_code"] = 0
        result["checks"][1]["id"] = "A, B"
        with self.assertRaisesRegex(RuntimeError, "Incomplete acceptance"):
            w.verify_checks(dict(state, criteria=["A", "B"]), result, [event], units)

    def test_duplicate(self):
        (self.folder / "running").mkdir()
        with patch.object(w.sys, "argv", ["run.py", "/project-plan", "EX-1"]), \
                patch.object(w, "launcher_preflight", side_effect=w.head):
            self.assertRaises(FileExistsError, w.main)
        self.assertFalse(self.events)

    def test_parallel_queue(self):
        # Spawn real workers with local adapters installed on every process import.
        script = self.primary.parent / "simulate.py"
        script.write_text("""
import sys, json, time
from pathlib import Path
sys.path.insert(0, WORKFLOW)
import run as w
root = Path(__file__).parent
def ticket(key):
    t = json.loads((root / "issue.json").read_text())
    t.update(identifier=key, id=key)
    if key == "EX-3":
        t["assignee"] = None
    if key in ("EX-4", "EX-5"):
        dep = "EX-1" if key == "EX-4" else "EX-3"
        status = "completed" if (root / "merged").exists() else "started"
        t["inverseRelations"]["nodes"] = [dict(type="blocks", issue=dict(
            identifier=dep, state=dict(type=status)))]
    return t
def session(folder, s, t, brief):
    key = s["key"]
    (root / key).touch(exist_ok=False)
    if key in ("EX-1", "EX-2"):
        for _ in range(200):
            if (root / "EX-1").exists() and (root / "EX-2").exists():
                break
            time.sleep(.05)
        else:
            raise RuntimeError("No parallel worker")
    return dict(ok=True, report="AC1 " + key, criteria=["AC1"], paths=["edit.txt"],
                impact="local", reason=key, hosted=False, units=False, render="", interaction="")
w.ticket, w.session = ticket, session
w.agent_environment = lambda: "simulated"
def unexpected_discovery():
    raise AssertionError("Simulated workers must not resolve Codex")
w.codex = unexpected_discovery
w.gh = lambda *args: []
w.launcher_preflight = w.head
if __name__ == "__main__":
    w.main()
""".replace("WORKFLOW", repr(str(Path(w.__file__).parent))))
        (script.parent / "issue.json").write_text(json.dumps(self.issue))
        Path("local").write_text("preserve")
        before = w.head()
        result = w.subprocess.run([w.sys.executable, "-B", script, "/project-plan",
            "EX-4", "EX-1", "EX-2", "EX-1", "EX-3", "EX-5"],
            capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("EX-3: Unassigned", result.stderr)
        def state(key):
            return scheduler.read(self.folder.parent / key)
        for key in ("EX-1", "EX-2"):
            self.assertEqual(state(key)["phase"], "review", result.stderr)
            self.assertEqual(state(key)["branch"], "feature/" + key)
            folder = self.folder.parent / key
            self.assertEqual(w.brief_path(folder, scheduler.read(folder)).read_text(), "AC1 " + key)
        self.assertEqual(state("EX-4")["waiting"], ["EX-1"])
        self.assertEqual(state("EX-5")["waiting"], ["EX-3"])
        self.assertNotIn("worktree", state("EX-4"))
        self.assertEqual(w.head(), before)
        self.assertEqual(w.git("branch", "--show-current"), "main")
        self.assertEqual(Path("local").read_text(), "preserve")
        saved = state("EX-1")
        self.invoke()
        self.assertEqual(state("EX-1"), saved)
        self.assertFalse(self.events)
        with scheduler.lock(self.folder):
            self.assertRaises(FileExistsError, self.invoke)
            self.assertRaises(FileExistsError, self.invoke, "resume")
        tree = state("EX-1")["worktree"]
        w.git("-C", tree, "commit", "--allow-empty", "-m", "test: merged")
        sha = w.git("-C", tree, "rev-parse", "HEAD")
        w.git("-C", tree, "push", str(self.remote), "HEAD:main")
        w.save(self.folder, dict(state("EX-1"), phase="done", mergeSHA=sha))
        (script.parent / "merged").touch()
        w.subprocess.run([w.sys.executable, "-B", script, "resume", "EX-1"],
                         check=True, timeout=40)
        self.assertEqual(state("EX-4")["base"], sha)
        self.assertEqual(state("EX-4")["phase"], "review")
        self.assertNotIn("decision", state("EX-4"))

    def test_repeated_worktree_failure_never_launches_planning(self):
        real_git = w.git
        attempts = []

        def unavailable(*args):
            if args[:2] == ("worktree", "add"):
                attempts.append(args)
                raise RuntimeError("worktree storage unavailable")
            return real_git(*args)

        with patch.object(w, "git", side_effect=unavailable):
            with self.assertRaisesRegex(RuntimeError, "worktree storage unavailable"):
                self.invoke()
            self.invoke()
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "--retry-stage worktree-create"):
                    self.invoke("resume")
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "Fix the underlying condition"):
                    self.invoke("resume", retry_stage="worktree-create")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual(self.state()["phase"], "creating")
        self.assertEqual(self.events, [])

    def test_interrupted_creation_and_dirty_resume(self):
        with patch.object(w, "check", side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.invoke)
        state = self.state()
        self.assertEqual(state["phase"], "creating")
        tree = Path(state["worktree"])
        (tree / "partial").write_text("keep")
        self.assertRaises(RuntimeError, self.invoke, "resume")
        self.assertEqual((tree / "partial").read_text(), "keep")
        (tree / "partial").rename(self.primary.parent / "saved")
        self.invoke("resume")
        self.assertEqual(self.state()["worktree"], str(tree))
        self.assertEqual(self.events, ["planning"])
        self.assertNotEqual(self.state()["version"], w.brief_version(
            dict(self.state(), key="EX-2"), "AC1 report planning", ["AC1"]))

    def test_shared_conflict_and_updated_main(self):
        self.invoke()
        tree = self.state()["worktree"]
        Path("edit.txt").write_text("other")
        w.git("add", "edit.txt")
        w.git("commit", "-m", "test(workflow): competing change (EX-2)")
        other = self.folder.parent / "EX-2"
        other.mkdir()
        w.save(other, dict(phase="publish", paths=["edit.txt"], head=w.head()))
        with patch.object(w, "delivery_report", side_effect=RuntimeError("render interrupted")):
            self.assertRaisesRegex(RuntimeError, "render interrupted", self.approve)
        self.assertEqual(self.state()["conflicts"], ["EX-2"])
        w.git("-C", ".", "push", str(self.remote), "main")
        w.save(other, dict(phase="done"))
        self.assertRaisesRegex(RuntimeError, "resolve conflicts", self.invoke, "resume")
        self.assertNotIn("verified", self.state())
        self.assertFalse(self.commands)
        self.assertRaises(RuntimeError, w.git, "-C", tree, "merge", "--no-edit", "origin/main")
        Path(tree, "edit.txt").write_text("resolved")
        w.git("-C", tree, "add", "edit.txt")
        w.git("-C", tree, "commit", "-m", "test(workflow): resolve conflicts (EX-1)")
        self.invoke("resume")
        self.assertEqual(self.state()["base"], w.head())
        self.assertEqual(self.events.count("verification"), 2)
        self.assertEqual(self.state()["prStatus"], "OPEN")

    def test_open_pr_revalidation(self):
        self.invoke()
        self.approve()
        tree = self.state()["worktree"]
        w.git("-C", tree, "commit", "--allow-empty", "-m", "test(workflow): update (EX-1)")
        self.armed = True
        self.assertRaisesRegex(RuntimeError, "unarmed", self.invoke, "resume")
        self.assertNotIn("verified", self.state())
        self.armed = False
        command = w.run
        def lost_response(*args, **kwargs):
            result = command(*args, **kwargs)
            if args[:3] == ("gh", "pr", "edit"):
                raise TimeoutError
            return result
        with patch.object(w, "run", lost_response):
            self.assertRaises(TimeoutError, self.invoke, "resume")
        self.invoke("resume")
        self.assertEqual(self.events.count("verification"), 2)
        self.assertEqual(sum(args[:3] == ("gh", "pr", "edit") for args in self.commands), 1)
        self.assertEqual(self.state()["stages"]["pr-edit"]["status"], "completed")
        self.assertEqual(self.state()["verified"], w.git("-C", tree, "rev-parse", "HEAD"))

    def test_revalidate(self):
        self.invoke()
        with patch.object(w, "delivery_report", side_effect=RuntimeError("render interrupted")):
            self.assertRaisesRegex(RuntimeError, "render interrupted", self.approve)
        tree = self.state()["worktree"]
        w.git("-C", tree, "commit", "--allow-empty", "-m", "test(workflow): resolve (EX-1)")
        self.invoke("resume")
        self.assertEqual(self.events.count("verification"), 2)
        self.assertEqual(self.state()["verified"], w.git("-C", tree, "rev-parse", "HEAD"))
        self.assertEqual(tree, self.state()["worktree"])

    def test_protection(self):
        repo = dict(
            allow_auto_merge=True,
            allow_merge_commit=True,
            permissions=dict(push=True, admin=True),
        )
        rules = dict(
            enforce_admins=dict(enabled=False),
            required_status_checks=dict(strict=True, contexts=["conventions", "Automated tests"]),
        )
        required = ["conventions", "Automated tests"]
        checks = dict.fromkeys(required, "SUCCESS")
        self.assertRaises(RuntimeError, w.auto_ready, repo, rules, required, checks)
        rules["enforce_admins"]["enabled"] = True
        for change in (dict(allow_auto_merge=False), dict(allow_merge_commit=False),
                       dict(permissions=dict(push=False))):
            self.assertRaises(RuntimeError, w.auto_ready, repo | change, rules, required, checks)
        self.assertRaises(RuntimeError, w.auto_ready, repo, rules, ["conventions"], checks)
        self.assertRaises(RuntimeError, w.auto_ready, repo, rules, required, {})
        for name in required:
            w.auto_ready(repo, rules, required, checks | {name: "IN_PROGRESS"})
            for status in ("SKIPPED", "FAILURE", "AMBIGUOUS"):
                self.assertRaises(RuntimeError, w.auto_ready, repo, rules, required,
                                  checks | {name: status})
        self.assertRaises(RuntimeError, w.auto_ready, repo, rules, required + ["missing"], checks)


class LauncherRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        w.git("init", "-b", "feature/EX-4")
        for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.filemode", "false")):
            w.git("config", key, value)
        w.git("commit", "--allow-empty", "-m", "base")
        base = w.head()
        self.path = "tests/Launcher/start.test.mjs"
        Path("tests/Launcher").mkdir(parents=True)
        Path(self.path).write_text("original")
        for name in w.LAUNCHERS:
            Path(name).write_text("echo " + name)
        Path("package.json").write_text(json.dumps({"scripts": {}}))
        w.git("add", ".")
        subject = "feat(launcher): add scripts (EX-4)"
        w.git("commit", "-m", subject)
        self.parent = w.head()
        parent = patch.multiple(w, LAUNCHER_PARENT_PIN=w.digest(self.parent), LAUNCHER_TICKET_PIN=w.digest("EX-4"))
        parent.start()
        self.addCleanup(parent.stop)
        self.original = w.launcher_entries(self.parent, "100644")
        paths = w.policy.changes(base, self.parent)[1]
        brief = "AC1 AC2 node --test tests/Launcher/start.test.mjs\n## Proposed file changes\n" + "".join(f"| `{p}` | change |\n" for p in paths)
        report = "Commit: " + subject
        self.folder = Path(".git/checkpoint")
        self.folder.mkdir()
        (self.folder / "brief.md").write_text(brief)
        (self.folder / "implementation.md").write_text(report)
        Path(self.path).write_text("// regression")
        self.blob = w.git("hash-object", "--", self.path)
        self.issue = dict(identifier="EX-4", state=dict(name="In Progress", type="started"),
                          assignee=dict(id="a"), inverseRelations=dict(nodes=[]),
                          title="Launch", description="", id="id", comments={})
        s = dict(key="EX-4", phase="implementation", approval=None, approvedAt=1,
                 auto=False, revision=1, criteria=["AC1", "AC2"], base=base, head=self.parent,
                 paths=paths, implementation=w.digest(report), inputs=w.fingerprint(self.issue),
                 worktree=str(Path.cwd()), branch="feature/EX-4", sessions=[],
                 status="In Progress", transitions=[["Ready for AI", "In Progress", 1]])
        self.token = w.approved_version(s, brief, s["criteria"])
        failed = (
            "## Verification blocked\n\n"
            f"Reviewed the complete eight-file diff at `{self.parent}`. "
            "The changes stay within approved scope. No shared-file conflicts were reported.\n\n"
            "**AC1 fails.** Both Unix launchers are committed as `100644`. "
            "The approved implementation requires `100755`. Line endings are correct.\n\n"
            "**AC2â€“AC3** have implementation and simulated test coverage.\n"
        )
        blocked = (
            "## Implementation checkpoint\n\n"
            "Added regression coverage for committed Unix executable modes, platform entry points in "
            "extracted paths containing spaces, and loopback port release after shutdown. Preserved the "
            "previous commit and existing changelog entry.\n\n"
            "Commit: test(launcher): cover executable modes and startup lifecycle (EX-4)\n\n"
            "**Blocker â€” AC1**\n\n"
            "Both Unix launchers remain committed as `100644`. Windows file-mode tracking is disabled "
            "and this implementation phase prohibits staging. The wrapper must apply "
            "`git add --chmod=+x -- START.command START.sh` when staging the correction "
            "and verify both committed modes are `100755`.\n\n"
            "**Passed**\n\n- Reviewed the complete existing eight-file implementation.\n"
        )
        reports = patch.object(w, "LAUNCHER_REPORT_PIN", w.digest(w.digest(failed) + w.digest(blocked)))
        reports.start()
        self.addCleanup(reports.stop)
        s.update(approval=self.token, version=self.token, blocked=blocked,
                 verificationFailures=[dict(head=self.parent, report=failed)])
        (self.folder / "agent-logs").mkdir()
        self.record(s, "implementation", dict(ok=True, paths=paths, report=report))
        self.record(s, "verification", dict(ok=False, report=failed))
        self.record(s, "implementation", dict(ok=False, paths=[self.path], report=blocked))
        self.s = s
        w.save(self.folder, s)
        self.archive = self.folder / (s["sessions"][-1]["log"] + ".zip")
        with w.zipfile.ZipFile(self.archive, "x") as files:
            files.write(self.folder / "state.json", "checkpoint.json")
            files.write(self.path)
        self.review = dict(ok=True, paths=[self.path],
                           report="Commit: fix(launcher): preserve executable modes (EX-4)")
        for name, value in (("ticket", self.issue), ("published_branch", None), ("fetch_main", base),
                            ("agent_environment", "agent"), ("archive_environment", "host"),
                            ("scan_environment", "scan")):
            mock = patch.object(w, name, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def record(self, state, phase, result):
        thread = w.uuid.uuid4().hex
        log = phase + "-" + thread
        state["sessions"].append(dict(phase=phase, ids=[thread], log=log, exit=0, cwd=str(Path.cwd())))
        events = [dict(type="thread.started", thread_id=thread),
                  dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(result))),
                  dict(type="turn.completed")]
        path = self.folder / "agent-logs" / (log + ".jsonl")
        path.write_text("\n".join(map(json.dumps, events)), encoding="utf8")
        return path

    def invoke(self, action="resume", retry=None):
        w.workflow(self.folder, SimpleNamespace(key="EX-4", action=action,
                                                value=self.token, retry_stage=retry))

    def test_reject_before_backup(self):
        for delta in (dict(key="EX-1"), dict(number=2), dict(auto=True), dict(plan=None),
                      dict(approvedAt=0), dict(approval="bad"), dict(criteria=["AC2", "AC1"]),
                      dict(verificationFailures=[]), dict(blocked=None), dict(decision=None),
                      dict(inputs="changed"), dict(branch="other"), dict(head=self.s["base"]),
                      dict(paths=[self.path]), dict(pendingDraft="bad"), dict(implementation="bad")):
            with self.subTest(delta=delta):
                self.assertRaises(RuntimeError, w.attest_guarded, self.folder, self.s | delta, self.token)
        with patch.object(w, "published_branch", return_value=self.parent):
            self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        with patch.object(w, "LAUNCHER_PARENT_PIN", "0" * 64):
            self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        Path("START.sh").write_text("changed")
        self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        w.git("add", "START.sh")
        self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        self.assertEqual(scheduler.read(self.folder), self.s)
        self.assertFalse(list(self.folder.glob("before-attestation-*")))

    def test_unrelated_launcher_failures_with_matching_archive(self):
        missing = self.s["verificationFailures"][0]["report"]
        correct = "Executable modes correct. Build failed."
        unrelated = "Cannot stage unrelated configuration"
        misleading = unrelated + ". START.command and START.sh are already executable."
        for failure, reason in (
            (missing, unrelated),
            (correct, misleading),
            (correct, self.s["blocked"]),
            (missing, misleading),
            (missing, misleading + "\nPrevious finding\n" + self.s["blocked"]),
            (correct + "\n" + missing, self.s["blocked"]),
            (missing.replace("## Verification blocked", "## Verification blocked\n\n" + correct),
             self.s["blocked"]),
            (missing, self.s["blocked"].replace("## Implementation checkpoint",
                                                "## Implementation checkpoint\n\n" + misleading)),
            (missing + "\n**Correction.** AC1 passed. Build failure was the only blocker.\n", self.s["blocked"]),
            (missing, self.s["blocked"] + "\n**Correction.** The blocker was unrelated configuration.\n"),
            (missing.replace("**AC1 fails.**", "**AC1 passes.**"), self.s["blocked"]),
            (missing, self.s["blocked"].replace("**Blocker â€” AC1**", "**Blocker â€” AC3**")),
            (missing, self.s["blocked"].replace("**Blocker â€” AC1**",
                                                "**Blocker â€” AC1**\n\n" + misleading)),
            (missing, "Cannot stage executable modes for START.command. START.sh is executable."),
            (missing, "Cannot stage executable modes for START.command and START.sh (100755 to 100644)"),
            ("Executable modes missing for START.command only", self.s["blocked"]),
        ):
            with self.subTest(failure=failure, reason=reason):
                state = self.s | dict(sessions=self.s["sessions"][:1], blocked=reason,
                                      verificationFailures=[dict(head=self.parent, report=failure)])
                self.record(state, "verification", dict(ok=False, report=failure))
                self.record(state, "implementation", dict(ok=False, paths=[self.path], report=reason))
                w.save(self.folder, state)
                checkpoint = self.folder / "state.json"
                before = checkpoint.read_bytes()
                archive = self.folder / (state["sessions"][-1]["log"] + ".zip")
                with w.zipfile.ZipFile(archive, "x") as files:
                    files.write(checkpoint, "checkpoint.json")
                    files.write(self.path)
                self.assertRaisesRegex(RuntimeError, "executable staging failure", self.invoke, "attest-guarded")
                self.assertEqual(before, checkpoint.read_bytes())
                self.assertFalse(list(self.folder.glob("before-attestation-*")))

    def test_archive_and_transcript_mismatches(self):
        saved = self.archive.read_bytes()
        self.archive.unlink()
        self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        for checkpoint, name, content in ((self.s | dict(approvedAt=2), self.path, "// regression"),
                                          (self.s, "../escape", "// regression"),
                                          (self.s, self.path, "changed"),
                                          (self.s, self.path, "duplicate")):
            with w.zipfile.ZipFile(self.archive, "w") as files:
                files.writestr("checkpoint.json", (self.folder / "state.json").read_bytes() if checkpoint == self.s
                               else json.dumps(checkpoint))
                files.writestr(name, content)
                if content == "duplicate":
                    with self.assertWarns(UserWarning):
                        files.writestr(name, "// regression")
            self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        self.archive.write_bytes(saved)
        Path(self.path).write_text("different")
        self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
        Path(self.path).write_text("// regression")
        for record in self.s["sessions"]:
            log = self.folder / "agent-logs" / (record["log"] + ".jsonl")
            data = log.read_bytes()
            log.write_bytes(data.replace(record["ids"][0].encode(), b"other"))
            self.assertRaises(RuntimeError, self.invoke, "attest-guarded")
            log.write_bytes(data)
        self.assertEqual(self.s, scheduler.read(self.folder))
        self.assertFalse(list(self.folder.glob("before-attestation-*")))

    def review_session(self, folder, state, ticket, brief, *, draft, units, supplements):
        if draft:
            self.assertEqual(set(draft), {self.path})
            self.record(state, "implementation", self.review)
            return self.review
        result = dict(ok=True, report="Changelog: skip - disposable fixture")
        if units:
            result["checks"] = [dict(id=state["criteria"][i % 2], command=e["command"], result="1 passed")
                                for i, e in enumerate([units, *supplements])]
            for bad in (supplements[:-1],
                        [*supplements[:-1], supplements[-1] | dict(command="npm run test:start")],
                        [*supplements[:-1], supplements[-1] | dict(head=self.parent)],
                        [*supplements[:-1], supplements[-1] | dict(exit_code=1)]):
                self.assertRaises(RuntimeError, w.verify_checks, state, result.copy(), [], units, bad)
            w.verify_checks(state, result, [], units, supplements)
        return result

    def test_index_update_interruption_and_drift(self):
        self.invoke("attest-guarded")
        original = w.run

        def interrupt(*args, **kwargs):
            output = original(*args, **kwargs)
            if args[:2] == ("git", "update-index"):
                raise RuntimeError("lost index response")
            return output

        with patch.object(w, "session", self.review_session), patch.object(
                w, "stage_launcher_repair", side_effect=RuntimeError("before staging")):
            self.assertRaisesRegex(RuntimeError, "before staging", self.invoke)
        self.assertFalse(w.git("diff", "--cached", "--name-only"))
        with patch.object(w, "run", interrupt):
            self.assertRaisesRegex(RuntimeError, "lost index response", self.invoke)
        self.assertNotIn("pendingTree", scheduler.read(self.folder))
        w.git("update-index", "--chmod=-x", "START.command")
        self.assertRaisesRegex(RuntimeError, "launcher mode", self.invoke)
        w.git("update-index", "--chmod=+x", "START.command")
        Path("extra").write_text("other")
        self.assertRaisesRegex(RuntimeError, "other edits", self.invoke)
        Path("extra").unlink()
        with patch.object(w, "ticket_commit", side_effect=RuntimeError("ready to commit")):
            self.assertRaisesRegex(RuntimeError, "ready to commit", self.invoke)
        self.assertEqual(scheduler.read(self.folder)["pendingTree"], w.git("write-tree"))
        self.assertEqual(w.head(), self.parent)

    def test_resume_both_sides_of_commit(self):
        self.invoke("attest-guarded")
        state = scheduler.read(self.folder)
        backup = next(self.folder.glob("before-attestation-*"))
        self.assertEqual(scheduler.read(backup), self.s)
        self.assertEqual(w.evidence(backup, self.s, "implementation"),
                         w.evidence(self.folder, state, "implementation"))
        self.assertEqual((state["approval"], state["approvedAt"]), (self.token, 1))
        self.assertEqual(state["decision"]["source"], "legacyAttestation")
        with patch.object(w, "session", self.review_session), patch.object(
                w, "ticket_commit", side_effect=RuntimeError("before commit")):
            self.assertRaisesRegex(RuntimeError, "before commit", self.invoke)
        index = w.git("ls-files", "--stage", "--", *w.LAUNCHERS, self.path)
        self.assertIn(f"100644 {self.blob} 0\t{self.path}", index)
        for name, oid in self.original.items():
            self.assertIn(f"100755 {oid} 0\t{name}", index)
        commit = w.ticket_commit

        def interrupt(subject):
            commit(subject)
            raise RuntimeError("after commit")

        with patch.object(w, "ticket_commit", interrupt):
            self.assertRaisesRegex(RuntimeError, "after commit", self.invoke, retry="commit")
        revision = w.head()
        self.assertEqual(w.launcher_entries("HEAD", "100755"), self.original)
        self.assertEqual(w.git("rev-parse", "HEAD:" + self.path), self.blob)
        w.git("archive", "--format=zip", "--output=.git/source.zip", "HEAD")
        with w.zipfile.ZipFile(".git/source.zip") as files:
            w.verify_launcher_zip(files, revision, state["launcherRepair"])
            files.getinfo("START.sh").external_attr = 0o100644 << 16
            self.assertRaises(RuntimeError, w.verify_launcher_zip, files, revision, state["launcherRepair"])

        direct = w.archive_units(revision, w.LAUNCHER_COMMAND, repair=state["launcherRepair"])
        self.assertEqual(direct["command"], "node --test tests/Launcher/start.test.mjs")
        self.assertEqual(direct["exit_code"], 0)
        self.assertRaises(RuntimeError, w.archive_units, revision, "test:start", repair=state["launcherRepair"])
        with patch.object(w.stages.Recovery, "reconcile", side_effect=RuntimeError("lost checkpoint")):
            self.assertRaisesRegex(RuntimeError, "lost checkpoint", self.invoke)
        self.assertEqual(w.head(), revision)
        self.verify_revision(revision)
        self.assertEqual(w.digest((backup / "implementation.md").read_text()), self.s["implementation"])
        self.assertEqual(w.git("rev-list", "--count", self.parent + "..HEAD"), "1")

    def verify_revision(self, revision):
        def archive(head, script="test", **kwargs):
            self.assertEqual(head, revision)
            if kwargs.get("repair"):
                self.assertEqual(script, "node --test tests/Launcher/start.test.mjs")
                return unit_result(head) | dict(command=script)
            command = "npm test" if script == "test" else "npm run " + script
            return unit_result(head) | dict(command=command)

        with patch.object(w, "session", self.review_session), patch.object(w, "scan") as scan, \
                patch.object(w, "publish") as publish, patch.object(w, "archive_units", archive):
            scan.return_value = None
            self.invoke()
            scan.assert_called_once()
            publish.assert_called_once()
        final = scheduler.read(self.folder)
        self.assertEqual(final["verified"], revision)
        self.assertEqual(final["local"]["base"], final["base"])
        self.assertEqual({c["command"] for c in final["local"]["checks"]},
                         {"npm test", "npm run build", "npm run test:client", "node --test tests/Launcher/start.test.mjs"})


    def test_advanced_main_after_repair(self):
        self.invoke("attest-guarded")
        base = self.s["base"]
        main = w.git("commit-tree", w.git("rev-parse", base + "^{tree}"), "-p", base,
                     "-m", "fix(workflow): publish recovery (EX-5)")
        with patch.object(w, "fetch_main", return_value=main), patch.object(w, "session", self.review_session):
            for _ in range(2):
                self.assertRaisesRegex(RuntimeError, "Merge " + main, self.invoke)
            repaired = w.head()
            self.assertEqual(w.git("rev-parse", "HEAD^"), self.parent)
            state = scheduler.read(self.folder)
            state.update(verified=repaired, local={}, localDigest="stale")
            w.save(self.folder, state)
            self.assertRaisesRegex(RuntimeError, "Merge " + main, self.invoke)
            for field in ("verified", "local", "localDigest"):
                self.assertNotIn(field, scheduler.read(self.folder))
            with patch.object(w, "head", return_value=main):
                self.assertRaisesRegex(RuntimeError, "merge-base", w.refresh, self.folder, state)
            Path(self.path).write_text("unresolved")
            self.assertRaisesRegex(RuntimeError, "outstanding changes", self.invoke)
            Path(self.path).write_text("// regression")
            w.git("merge", "--no-ff", main, "-m", "chore(workflow): integrate current main (EX-4)")
            merged = w.head()
            self.assertEqual(w.git("show", "-s", "--format=%P"), repaired + " " + main)
            with patch.object(w, "archive_environment", side_effect=RuntimeError("after refresh")):
                self.assertRaisesRegex(RuntimeError, "after refresh", self.invoke)
            self.assertEqual(scheduler.read(self.folder)["base"], main)
            self.verify_revision(merged)
            self.assertEqual(w.launcher_entries("HEAD", "100755"), self.original)
            self.assertEqual(w.git("rev-parse", "HEAD:" + self.path), self.blob)
            w.git("commit", "--allow-empty", "-m", "fix(launcher): duplicate repair (EX-4)")
            self.assertRaisesRegex(RuntimeError, "requested main merge", self.invoke)
            Path(self.path).write_text("changed")
            w.git("commit", "-am", "fix(launcher): change repair (EX-4)")
            self.assertRaisesRegex(RuntimeError, "entries changed", self.invoke)


class LegacyRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.brief = "Work\n## Proposed file changes\n| `src/lib/`, `a.md` | mention `b.md` |\n"
        (self.folder / "brief.md").write_text(self.brief)
        (self.folder / "implementation.md").write_text("changes")
        (self.folder / "verification.md").write_text("old")
        self.token = w.digest(json.dumps(["EX-1", False, 1, self.brief, ["A"]]))
        self.s = dict(key="EX-1", auto=False, revision=1, criteria=["A"], phase="delivery",
                      status="In Progress", approval=self.token, version=self.token, approvedAt=1,
                      paths=["src/lib/a.py"], implementation=w.digest("changes"),
                      base="base", head="head", verified="head", verification=w.digest("old"))
        w.save(self.folder, self.s)
        changes = patch.object(w.policy, "changes", return_value=("diff", ["src/lib/a.py"]))
        changes.start()
        self.addCleanup(changes.stop)

    def test_recovery_preserves_token_and_requires_fresh_guarded_evidence(self):
        self.assertRaises(RuntimeError, w.approved, self.folder, self.s)
        w.attest_guarded(self.folder, self.s, self.token)
        state = scheduler.read(self.folder)
        self.assertEqual(state["phase"], "verification")
        self.assertNotIn("verified", state)
        self.assertNotIn("verification", state)
        self.assertEqual(state["approval"], self.token)
        self.assertEqual(w.restore_approval(self.folder, state), "guarded")
        self.assertEqual(w.approved(self.folder, state), self.brief)
        backup = next(self.folder.glob("before-attestation-*"))
        self.assertEqual(scheduler.read(backup), self.s)
        self.assertEqual((backup / "verification.md").read_text(), "old")
        self.assertRaisesRegex(RuntimeError, "Stale verification", w.reassess, self.folder,
                               dict(state, phase="delivery"))
        for delta in (dict(decision=dict(state["decision"], tier="guided")),
                      dict(plan=dict(state["plan"], paths=["a.md"])),
                      dict(approvedDecision="bad"), dict(legacyAttestation=False)):
            self.assertRaises(RuntimeError, w.approved, self.folder, dict(state, **delta))

    def test_fail_closed_without_writes(self):
        for delta in ([{field: None} for field in w.TIER_FIELDS] + [
                dict(auto=True), dict(number=1), dict(approvedAt=None), dict(phase="review"),
                dict(criteria=["B"]), dict(paths=["b.md"]), dict(paths=["src/lib/../b"]),
                dict(paths=["a.md"]), dict(approval="0" * 64)]):
            self.assertRaises(RuntimeError, w.attest_guarded, self.folder,
                              dict(self.s, **delta), self.token)
        self.assertRaises(RuntimeError, w.attest_guarded, self.folder, self.s, "wrong")
        self.assertEqual(scheduler.read(self.folder), self.s)
        self.assertFalse(list(self.folder.glob("before-attestation-*")))


replay_fixture = w.replay_helper


RECOVERY_NUNIT = "Passed! - Failed: 0, Passed: 12, Skipped: 0, Total: 12, Duration: 5 s\n"
RECOVERY_FAILURE = RECOVERY_NUNIT + """FAIL: test_parallel_queue (test_run.Workflow.test_parallel_queue)
AssertionError: 'planning' != 'review'
EX-1: Set CODEX_BIN to native Codex executable
EX-3: Unassigned
EX-2: Set CODEX_BIN to native Codex executable
Ran 77 tests in 38.0s
FAILED (failures=1, skipped=1)
"""
RECOVERY_SUCCESS = RECOVERY_NUNIT + "Ran 77 tests in 40.0s\nOK (skipped=1)\n"


class ReplayRecovery(unittest.TestCase):
    def test_exact_harness_delta(self):
        before = b"start\n" + replay_fixture.ANCHOR + b"assert unchanged\n"
        after = before.replace(replay_fixture.ANCHOR, replay_fixture.ANCHOR + b'w.agent_environment = lambda: "fixture"\n')
        with patch.multiple(replay_fixture, ORIGINAL=replay_fixture.blob(before), CORRECTED=replay_fixture.blob(after)):
            self.assertEqual(replay_fixture.corrected(before), after)
            for altered in (before + b"\n", before + replay_fixture.ANCHOR, before.replace(b"assert", b"#")):
                self.assertRaises(RuntimeError, replay_fixture.corrected, altered)
            with patch.object(replay_fixture, "INSERT", b"pass\n"):
                self.assertRaises(RuntimeError, replay_fixture.corrected, before)
            with patch.object(replay_fixture, "CORRECTED", replay_fixture.blob(before)):
                self.assertRaises(RuntimeError, replay_fixture.corrected, before)
        with patch.object(replay_fixture.subprocess, "check_output",
                          side_effect=[replay_fixture.HEAD, replay_fixture.TREE, " M workflow/test_run.py\n M package.json"]):
            self.assertRaises(RuntimeError, replay_fixture.checkout, Path("."), replay_fixture.HEAD, True)

    def test_rejects_other_failures(self):
        self.assertEqual(replay_fixture.classify(RECOVERY_SUCCESS, 0, False), 12)
        self.assertEqual(replay_fixture.classify(RECOVERY_FAILURE, 1, True), 12)
        for output in [RECOVERY_SUCCESS, RECOVERY_FAILURE.replace("77", "76"), RECOVERY_FAILURE.replace("skipped=1", "skipped=2"),
                       RECOVERY_FAILURE.replace(replay_fixture.DISCOVERY, "network"), RECOVERY_FAILURE.replace("Passed!", "Failed!"),
                       RECOVERY_FAILURE.replace("parallel_queue", "other"), RECOVERY_FAILURE + "ERROR: another\n",
                       RECOVERY_FAILURE + "EX-4: unrelated failure\n", RECOVERY_FAILURE + RECOVERY_FAILURE, RECOVERY_FAILURE.split("FAILED")[0]]:
            self.assertRaises(RuntimeError, replay_fixture.classify, output, 1, True)
        self.assertRaises(RuntimeError, replay_fixture.classify, RECOVERY_FAILURE, 0, False)
        self.assertRaises(RuntimeError, replay_fixture.classify, RECOVERY_SUCCESS, 1, False)

    def setUp(self):
        related = dict(type="related", issue=dict(identifier="EX-3", state=dict(type="completed")))
        for pins in (
            patch.multiple(w, REPLAY_TICKET="EX-2", REPLAY_NUMBER=7, PR_RUN=81, MAIN_RUN=82,
                           REPLAY_RELATED_LINK=related),
            patch.multiple(replay_fixture, REPO="example/target", BASE="a" * 40, HEAD="b" * 40,
                           MERGE="c" * 40, TREE="e" * 40, ORIGINAL="f" * 40, CORRECTED="1" * 40),
            patch.dict(w.REPLAY_PINS, {w.REPLAY_WORKFLOW: "f8e85846271912c80783dd8caf32f4eb572fe090"}),
        ):
            pins.start()
            self.addCleanup(pins.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "brief.md").write_text("fixture", encoding="utf8")
        s = self.state = dict(repo=replay_fixture.REPO, key="EX-2", number=7, branch="feature/EX-2",
                              target="main", base=replay_fixture.BASE, verified=replay_fixture.HEAD, head=replay_fixture.HEAD, auto=False,
                              status="In Progress", phase="publish", transitions=[], revision=1,
                              criteria=["AC1"], plan=dict(reason="fixture"), recommendation="guarded",
                              prEvidence=w.digest("body"), verification="preserved")
        s["approval"] = s["version"] = w.brief_version(s, "fixture", s["criteria"])
        s["decision"] = dict(ticket=s["key"], version=s["approval"], policy=w.policy.VERSION,
                             tier="guarded", confirmedAt=1, reason="fixture")
        s["approvedDecision"] = w.digest(w.policy.canonical(s["decision"]))
        self.pr = dict(url=f"https://github.com/{replay_fixture.REPO}/pull/7", state="MERGED",
                       title="fix(import): fixture (EX-2)", body="body", headRefOid=replay_fixture.HEAD,
                       headRefName=s["branch"], baseRefName="main", isCrossRepository=False,
                       mergeCommit=dict(oid=replay_fixture.MERGE), autoMergeRequest=None, statusCheckRollup=[])
        self.source = "d" * 40
        self.commands = {
            ("show", "-s", "--format=%P", replay_fixture.MERGE): replay_fixture.BASE + " " + replay_fixture.HEAD,
            ("merge-base", replay_fixture.BASE, replay_fixture.HEAD): replay_fixture.BASE,
            ("merge-tree", "--write-tree", replay_fixture.BASE, replay_fixture.HEAD): replay_fixture.TREE,
            **{("rev-parse", rev + "^{tree}"): replay_fixture.TREE for rev in (replay_fixture.HEAD, replay_fixture.MERGE)},
            **{("rev-parse", self.source + ":" + path): pin for path, pin in w.REPLAY_PINS.items()},
            **{("merge-base", "--is-ancestor", a, b): "" for a, b in
               [(replay_fixture.MERGE, "main"), (replay_fixture.MERGE, self.source), (self.source, "main")]},
        }
        self.responses = {"/commits/" + rev: dict(sha=rev, commit=dict(tree=dict(sha=replay_fixture.TREE)),
                          parents=[dict(sha=replay_fixture.BASE), dict(sha=replay_fixture.HEAD)]) for rev in (replay_fixture.MERGE, replay_fixture.HEAD)}
        self.logs = {}
        self.live = dict(id="fixture", identifier="EX-2", title="Fixture", description="Approved scope",
                         assignee=dict(id="assignee"), state=dict(name="Done", type="completed"),
                         comments=dict(nodes=[]), inverseRelations=dict(nodes=[
                             dict(type="blocks", issue=dict(identifier="EX-1", state=dict(type="completed")))
                         ]))
        s["inputs"] = w.fingerprint(self.live)
        self.check = w.check
        self.pull = self.add_run(w.PR_RUN, "conventions.yml", "pull_request", s["branch"], replay_fixture.HEAD,
                                 f"PR 7 at {replay_fixture.BASE}..{replay_fixture.HEAD}", [
                                     ("conventions", ["Validate PR title and every introduced commit"]),
                                     ("Automated tests", ["Validate exception against trusted base",
                                                          "Run NUnit then Python"])])
        self.push = self.add_run(w.MAIN_RUN, "merge-evidence.yml", "push", "main", replay_fixture.MERGE,
                                 "Merge evidence " + replay_fixture.MERGE, [("Verify merge " + replay_fixture.MERGE,
                                 ["Verify revision and conventions", "Run merged suite"])])
        self.replay = self.add_run(91, "replay.yml", "workflow_dispatch", "main", self.source,
                                   "Replay EX-2 PR 7", [("Replay PR 7", w.REPLAY_STEPS)])
        for name, value in dict(pr=lambda s: self.pr, check=lambda *a, **kw: self.live,
                fetch_main=lambda folder: "main",
                api=lambda s, path: self.responses[path], git=self.git,
                run=self.read_log).items():
            mock = patch.object(w, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def read_log(self, *args):
        job_id = args[-1]
        w.require(job_id in self.logs, "Missing GitHub job log")
        return self.logs[job_id]

    def git(self, *args):
        w.require(args in self.commands, "Unpublished")
        return self.commands[args]

    def add_run(self, rid, file, event, branch, revision, title, specs):
        replay = event == "workflow_dispatch"
        url = f"https://github.com/{replay_fixture.REPO}/actions/runs/{rid}"
        repo = dict(full_name=replay_fixture.REPO)
        info = dict(id=rid, run_attempt=1, repository=repo, head_repository=repo,
                    event=event, path=".github/workflows/" + file, head_branch=branch,
                    head_sha=revision, html_url=url, display_title=title, status="completed",
                    conclusion="success" if replay else "failure")
        filters = "branch=main" if replay else "head_sha=" + revision
        self.responses[f"/actions/workflows/{file}/runs?event={event}&{filters}&per_page=1"] = dict(
            total_count=1, workflow_runs=[info])
        jobs = []
        for index, (name, names) in enumerate(specs):
            jid = rid * 10 + index
            outcome = "success" if name == "conventions" else info["conclusion"]
            steps = [dict(name=n, status="completed", conclusion="success") for n in names]
            steps[-1]["conclusion"] = outcome
            if name == "Automated tests":
                steps.append(dict(name="Report execution and hold disputed exceptions",
                                  status="completed", conclusion="success"))
            if outcome == "failure":
                steps.extend(dict(name=f"Post Run actions/setup-{tool}@v{version}",
                                  status="completed", conclusion="skipped")
                             for tool, version in (("node", 4), ("dotnet", 4), ("python", 5)))
            job = dict(id=jid, run_id=rid, run_attempt=1, name=name, head_sha=revision,
                       status="completed", conclusion=outcome, html_url=f"{url}/job/{jid}", steps=steps)
            jobs.append(job)
            if event == "pull_request":
                self.pr["statusCheckRollup"].append(dict(name=name, status="COMPLETED",
                    conclusion=outcome.upper(), detailsUrl=job["html_url"]))
            content = (replay_fixture.MARK + json.dumps(replay_fixture.evidence(revision, rid, 1, 12), sort_keys=True)
                       if replay else RECOVERY_FAILURE)
            self.logs[str(jid)] = "\n".join(
                f"{name}\tSuite\t2026-12-19T00:00:00Z {line}" for line in content.splitlines())
        self.responses[f"/actions/runs/{rid}/jobs?filter=latest"] = dict(total_count=len(jobs), jobs=jobs)
        return info, jobs

    def reject(self):
        with self.assertRaises(RuntimeError):
            w.reconcile_done(self.folder, self.state)
        self.assertEqual(self.state["phase"], "publish")
        self.assertNotIn("historicalReplay", self.state)

    def test_requires_published_pinned_replay(self):
        for path, pin in w.REPLAY_PINS.items():
            fixture = "tests/fixtures/replay.yml" if path == w.REPLAY_WORKFLOW else path
            data = (Path(__file__).resolve().parents[1] / fixture).read_bytes()
            self.assertEqual(replay_fixture.blob(data.replace(b"\r\n", b"\n")), pin)
            with patch.dict(self.commands, {("rev-parse", self.source + ":" + path): "changed"}):
                self.reject()
        with patch.dict(self.commands):
            del self.commands["merge-base", "--is-ancestor", self.source, "main"]
            self.reject()
        run, jobs = self.replay
        for target, change in [
                (run, dict(conclusion="cancelled")), (run, dict(run_attempt=2)),
                (run, dict(event="push")), (run, dict(head_branch="other")),
                (jobs[0], dict(steps=jobs[0]["steps"][:-1])), (jobs[0], dict(head_sha=replay_fixture.HEAD)),
                (self.pull[0], dict(id=14)), (self.push[0], dict(run_attempt=2)),
                (self.pr["statusCheckRollup"][0], dict(detailsUrl="other")),
                (self.state, dict(approvedDecision="invalid")), (self.state, dict(base=replay_fixture.MERGE)),
                (self.state, dict(repo="example/other")), (self.pr, dict(body="changed"))]:
            with self.subTest(change=change), patch.dict(target, change):
                self.reject()
        jobs.append(jobs[0])
        self.reject()
        jobs.pop()
        historical_suite = self.pull[1][1]["steps"]
        with patch.dict(historical_suite[0], conclusion="skipped"):
            self.reject()
        with patch.dict(historical_suite[-1], conclusion="failure"):
            self.reject()
        path = "910"
        log = self.logs[path]
        for log in (log.replace(replay_fixture.PATCH, "wrong"), log + "\n" + log,
                    log.replace("Replay PR 7", "Different job", 1)):
            with patch.dict(self.logs, {path: log}):
                self.reject()
        with patch.object(w, "latest_replay_run", side_effect=[
                self.pull[0], self.push[0], run, dict(run, run_attempt=2)]):
            self.reject()

    def test_requires_historical_and_replay_logs(self):
        for info, jobs in (self.pull, self.push, self.replay):
            for job in jobs:
                if job["name"] == "conventions":
                    continue
                job_id = str(job["id"])
                with self.subTest(run=info["id"], evidence="missing"), patch.dict(self.logs):
                    del self.logs[job_id]
                    self.reject()
                for evidence, log in (("empty", ""), ("malformed", "unexpected log format")):
                    with self.subTest(run=info["id"], evidence=evidence), patch.dict(self.logs, {job_id: log}):
                        self.reject()

    def test_requires_conventions_job_and_validation_metadata(self):
        run, jobs = self.pull
        conventions, suite = jobs
        path = f"/actions/runs/{run['id']}/jobs?filter=latest"
        with patch.dict(self.responses, {path: dict(total_count=1, jobs=[suite])}):
            self.reject()
        with patch.dict(conventions, steps=[]):
            self.reject()

    def test_recover_closing_only_while_done(self):
        self.state.update(phase="closing", mergeSHA=replay_fixture.MERGE)
        with patch.object(w, "check", side_effect=[self.live, dict(state=dict(name="In Progress"))]):
            self.assertRaisesRegex(RuntimeError, "Linear snapshot changed",
                                   w.reconcile_done, self.folder, self.state)
        self.assertNotIn("historicalReplay", self.state)
        self.assertTrue(w.reconcile_done(self.folder, self.state))
        self.assertEqual(self.state["phase"], "done")

    def test_replay_reconciliation_accepts_only_reviewed_related_link(self):
        s = self.state
        nodes = self.live["inverseRelations"]["nodes"]
        blocker = nodes[0]
        related = dict(type="related", issue=dict(identifier="EX-3", state=dict(type="completed")))
        nodes.append(related)
        approved_inputs = s["inputs"]
        s["worktree"] = str(Path.cwd())

        def git(*args):
            if args[:2] == ("status", "--porcelain=v2"):
                return f"# branch.oid {s['head']}\n# branch.head {s['branch']}"
            return self.git(*args)

        with patch.multiple(w, check=self.check, ticket=lambda key: self.live,
                            git=git, head=lambda: s["head"], clean=lambda: None,
                            validate_history=lambda state: None):
            with self.assertRaisesRegex(RuntimeError, "Linear inputs changed"):
                w.check(s, external_done=True)
            for alternate in (
                    [blocker, related, related],
                    [blocker, related, dict(related, type="blocks")],
                    [related],
                    [blocker, dict(related, issue=dict(identifier="EX-4", state=dict(type="completed")))],
            ):
                with self.subTest(relations=alternate):
                    nodes[:] = alternate
                    self.reject()
            nodes[:] = [blocker, related]
            with patch.dict(self.live, description="Changed scope"):
                self.reject()
            with patch.dict(s, repo="example/other"):
                self.reject()
            self.assertTrue(w.reconcile_done(self.folder, s))
        self.assertEqual(s["phase"], "done")
        self.assertEqual(s["inputs"], approved_inputs)
        self.assertEqual(s["historicalReplay"]["linearRelatedIssue"], "EX-3")
        self.assertIn(related, nodes)
        self.assertEqual(s["ci"]["Automated tests"], "FAILURE")

    def test_failed_checks_cannot_use_an_unpinned_replay(self):
        with patch.object(w, "REPLAY_TICKET", None), patch.object(w, "recover_external_replay",
                                                                  side_effect=AssertionError):
            self.reject()

    def test_preserves_failed_evidence(self):
        token = self.state["approval"]
        conventions = next(job for job in self.pull[1] if job["name"] == "conventions")
        del self.logs[str(conventions["id"])]
        with patch.dict(conventions, conclusion="failure"):
            self.reject()
        with patch.object(w, "linear", side_effect=AssertionError):
            self.assertTrue(w.reconcile_done(self.folder, self.state))
        saved = json.loads((self.folder / "state.json").read_text())
        self.assertEqual(saved["phase"], "done")
        self.assertEqual(saved["approval"], token)
        self.assertEqual(saved["verification"], "preserved")
        self.assertEqual(saved["ci"]["Automated tests"], "FAILURE")
        record = saved["historicalReplay"]
        for key in ("originalPR", "originalMain"):
            self.assertEqual(record[key]["conclusion"], "failure")
            self.assertTrue(any("logDigest" in job for job in record[key]["jobs"].values()))
        self.assertEqual(record["replay"]["evidence"], replay_fixture.evidence(self.source, 91, 1, 12))


class SetupScaffoldTests(unittest.TestCase):
    python = dict(version=1, stack="configured", project=dict(
        test=["python", "-B", "-m", "unittest", "discover", "-s", "tests"]))
    node = dict(version=1, stack="configured", project=dict(test=["npm", "test"], cwd="apps/ui"))

    def setUp(self):
        with patch.object(w.sys, "path", [str(Path(__file__).resolve().parents[1]), *w.sys.path]):
            from setup import scaffolds
        self.generate = scaffolds.generate
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def snapshot(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def configured_archive(self, setup, name):
        self.assertEqual(self.generate(self.root, setup), [])
        files = self.snapshot()
        self.assertEqual(self.generate(self.root, setup), [])
        self.assertEqual(files, self.snapshot())
        self.assertEqual(files["workflow/conventions.py"], Path(w.conventions.__file__).read_bytes())
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        w.git("init", "-b", "main")
        w.git("add", ".")
        w.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
              "-c", "commit.gpgsign=false", "commit", "-m", "Initial setup")
        revision = w.head()
        config = w.project.load(revision)
        self.assertEqual(config.argv, tuple(setup["project"]["test"]))
        self.assertEqual(config.cwd, setup["project"].get("cwd", "."))
        self.assertEqual(config.jobs, (name,))
        workflow = files[w.project.WORKFLOWS + config.workflow].decode()
        self.assertIn("working-directory: " + json.dumps(config.cwd) + "\n", workflow)
        self.assertIn("run: " + config.command + "\n", workflow)
        self.assertEqual(w.re.findall(r"^    name: (.+)$", workflow, w.re.M), list(config.jobs))
        self.assertIn("on:\n  pull_request:\n", workflow)
        self.assertNotIn("pull_request_target", workflow)
        self.assertIn("permissions:\n  contents: read\n\njobs:", workflow)
        self.assertNotIn("write", workflow)
        self.assertIn("run-name: PR ${{ github.event.pull_request.number }} at "
                      "${{ github.event.pull_request.base.sha }}..${{ github.event.pull_request.head.sha }}\n",
                      workflow)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("fetch-depth: 0", workflow)
        for key, field in (("PR_TITLE", "title"), ("HEAD_SHA", "head.sha"), ("BASE_SHA", "base.sha")):
            self.assertIn(key + ": ${{ github.event.pull_request." + field + " }}", workflow)
        self.assertIn("workflow/conventions.py --pr", workflow)
        self.assertIn('gitleaks" git --redact --no-banner --log-opts "$BASE_SHA..$HEAD_SHA"', workflow)
        actions = w.re.findall(r"uses: (.+)", workflow)
        for action in actions:
            self.assertRegex(action, r"^actions/[\w-]+@[a-f0-9]{40}$")
        expected = ["actions/checkout", "actions/setup-python"]
        if config.argv[0] == "npm":
            expected.append("actions/setup-node")
        self.assertEqual([action.split("@")[0] for action in actions], expected)
        self.check_hosted_jobs(config, revision)
        result = w.archive_units(revision, config=config)
        self.assertEqual(result["command"], config.command)
        self.assertEqual(result["exit_code"], 0)
        print(f"Passed generated PR workflow and archive parity for {name}", flush=True)
        return result["aggregated_output"]

    def check_hosted_jobs(self, config, revision):
        state = dict(base="a" * 40, verified=revision, number=1)
        checks, responses = hosted_fixture(state["base"], revision, config)
        pr = dict(state="OPEN", baseRefOid=state["base"], statusCheckRollup=checks)
        with (patch.object(w, "project_contract", return_value=config),
              patch.object(w, "api", side_effect=lambda _, path: responses[path])):
            self.assertTrue(w.hosted_revision(state, pr))
            result = responses["/actions/runs/42/jobs?filter=latest"]
            result["jobs"].append(dict(result["jobs"][0]))
            result["total_count"] += 1
            self.assertFalse(w.hosted_revision(state, pr))

    def test_python_root_clean_checkout(self):
        output = self.configured_archive(self.python, "Python tests")
        self.assertIn("Ran 1 test", output)
        self.assertIn("OK", output)

    def test_nested_node_lock_and_ci_parity(self):
        output = self.configured_archive(self.node, "Node tests")
        self.assertIn("npm ci --ignore-scripts --no-audit --no-fund && node --test", output)
        self.assertIn("greeting", output)
        lock = json.loads(w.git("show", "HEAD:apps/ui/package-lock.json"))
        self.assertEqual(lock["lockfileVersion"], 3)
        self.assertFalse((self.root / "package.json").exists())

    def test_pending_stack_resumes_without_placeholder_ci(self):
        pending = dict(version=1, stack="pending", project=dict(
            self.node["project"], jobs=["Deferred"], workflow="later.yml"))
        self.assertEqual(schema.publish_project(pending)["jobs"], ["Deferred"])
        with patch.object(w.subprocess, "run", side_effect=AssertionError("Unexpected installation")):
            self.assertEqual(self.generate(self.root, pending), [])
            self.assertEqual(self.snapshot(), {})
            self.assertEqual(self.generate(self.root, self.node), [])
            configured = self.snapshot()
            self.assertEqual(self.generate(self.root, pending), [])
            self.assertEqual(self.generate(self.root, self.node), [])
            self.assertEqual(self.snapshot(), configured)
            self.assertNotIn(".github/workflows/later.yml", configured)
            self.assertEqual(json.loads(configured[w.project.MANIFEST])["jobs"], ["Node tests"])

    def test_rejects_invalid_contract_before_writes(self):
        for change in (dict(cwd="../outside"), dict(cwd=".git/hooks"), dict(cwd="a//b"),
                       dict(cwd="workflow/conventions.py"), dict(cwd="con/src"),
                       dict(cwd="a/./b"), dict(workflow="nested/checks.yml"),
                       dict(jobs=["Node tests", "Node tests"]), dict(jobs=["Missing"]),
                       dict(linearStates=["Todo", "Todo", "Done"]),
                       dict(test=["npm", "test", "--silent"]),
                       dict(test=[*self.python["project"]["test"], "-v"])):
            setup = dict(self.node, project=dict(self.node["project"], **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.generate(self.root, setup)
            self.assertEqual(self.snapshot(), {})

    def test_custom_projects_require_tests_and_locked_install(self):
        directory = self.root / "apps/ui"
        directory.mkdir(parents=True)
        (directory / "sample.test.js").write_text("require('node:test')('sample', () => {})\n")
        package = directory / "package.json"
        lock = directory / "package-lock.json"
        package.write_text(json.dumps(dict(scripts=dict(test="node --test"))))
        with self.assertRaisesRegex(ValueError, "package-lock"):
            self.generate(self.root, self.node, custom=True)
        lock.write_text(json.dumps(dict(lockfileVersion=3, packages={"": {}})))
        with self.assertRaisesRegex(ValueError, "npm ci"):
            self.generate(self.root, self.node, custom=True)
        script = "npm ci --ignore-scripts --no-audit --no-fund && node --test"
        deps = {"example": "1.0.0"}
        package.write_text(json.dumps(dict(scripts=dict(test=script), dependencies=deps)))
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.generate(self.root, self.node, custom=True)
        lock.write_text(json.dumps(dict(lockfileVersion=3, packages={"": {"dependencies": deps}})))
        with self.assertRaisesRegex(ValueError, "Missing locked"):
            self.generate(self.root, self.node, custom=True)
        lock.write_text(json.dumps(dict(lockfileVersion=3, packages={"": {}})))
        package.write_text(json.dumps(dict(scripts=dict(test=script))))
        shrinkwrap = directory / "npm-shrinkwrap.json"
        shrinkwrap.write_bytes(lock.read_bytes())
        with self.assertRaisesRegex(ValueError, "shrinkwrap"):
            self.generate(self.root, self.node, custom=True)
        shrinkwrap.unlink()
        before = self.snapshot()
        self.assertEqual(self.generate(self.root, self.node, custom=True), [])
        for path, data in before.items():
            self.assertEqual((self.root / path).read_bytes(), data)
        self.assertFalse((directory / "index.js").exists())

        other = self.root / "other"
        setup = dict(self.python, project=dict(self.python["project"], cwd="src"))
        with self.assertRaises(ValueError):
            self.generate(other, setup, custom=True)
        tests = other / "src/tests"
        tests.mkdir(parents=True)
        (tests / "test_existing.py").write_text("import unittest\n")
        self.assertEqual(self.generate(other, setup, custom=True), [])
        self.assertFalse((other / "src/app.py").exists())

    def write_custom_node(self, root, entries):
        directory = self.root / "apps/ui"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "sample.test.js").write_text("require('node:test')('sample', () => {})\n")
        script = "npm ci --ignore-scripts --no-audit --no-fund && node --test"
        package = dict(root, scripts=dict(test=script))
        lock = dict(lockfileVersion=3, packages={"": root, **entries})
        (directory / "package.json").write_text(json.dumps(package))
        (directory / "package-lock.json").write_text(json.dumps(lock))

    def test_custom_python_requires_discoverable_test_filename(self):
        tests = self.root / "tests"
        tests.mkdir()
        for name in ("test-cache.py", "test_placeholder.py.txt", "Test_upper.py", "test_upper_extension.PY"):
            (tests / name).write_text("pass", encoding="utf8")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Missing Python tests"):
            self.generate(self.root, self.python, custom=True)
        self.assertEqual(self.snapshot(), before)

        (tests / "test_cache.py").write_text("import unittest", encoding="utf8")
        self.assertEqual(self.generate(self.root, self.python, custom=True), [])
        self.assertTrue((self.root / ".github/workflows/checks.yml").is_file())

    def test_custom_python_rejects_wrong_case_in_directories(self):
        for path in ("Apps/tests", "Other/Tests"):
            tests = self.root / path
            tests.mkdir(parents=True)
            (tests / "test_app.py").write_text("import unittest", encoding="utf8")
        before = self.snapshot()
        for cwd in ("apps", "Other"):
            with self.subTest(cwd=cwd):
                setup = deepcopy(self.python)
                setup["project"]["cwd"] = cwd
                with self.assertRaisesRegex(ValueError, "Incorrect case in project path"):
                    self.generate(self.root, setup, custom=True)
                self.assertEqual(self.snapshot(), before)
        setup = deepcopy(self.python)
        setup["project"]["cwd"] = "Apps"
        self.assertEqual(self.generate(self.root, setup, custom=True), [])

    def test_empty_target_rejects_case_aliases_between_planned_paths(self):
        setup = deepcopy(self.node)
        setup["project"]["cwd"] = "Workflow/ui"
        with self.assertRaisesRegex(ValueError, "Conflicting case in planned scaffold paths"):
            self.generate(self.root, setup)
        self.assertEqual(self.snapshot(), {})
        setup["project"]["cwd"] = "workflow/ui"
        self.assertEqual(self.generate(self.root, setup), [])
        files = self.snapshot()
        self.assertIn("workflow/conventions.py", files)
        self.assertIn("workflow/ui/package.json", files)
        self.assertEqual(self.generate(self.root, setup), [])
        self.assertEqual(self.snapshot(), files)

    def test_generated_destinations_reject_wrong_case_before_writing(self):
        workflow = self.root / ".GitHub" / "workflows"
        workflow.mkdir(parents=True)
        (workflow / "checks.yml").write_text("existing", encoding="utf8")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Incorrect case in project path"):
            self.generate(self.root, self.python)
        self.assertEqual(self.snapshot(), before)

    def test_custom_node_requires_exact_input_case_before_writing(self):
        entry = self.locked_tarball("example")
        self.write_custom_node({"dependencies": {"example": "1.0.0"}},
                               {"node_modules/example": entry})
        directory = self.root / "apps" / "ui"
        for name, alternate in (("package.json", "Package.json"),
                                ("package-lock.json", "Package-lock.json"),
                                ("example.tgz", "Example.tgz")):
            with self.subTest(name=name):
                fixture = directory / name
                intermediate = directory / "rename-temporary"
                renamed = directory / alternate
                fixture.rename(intermediate)
                intermediate.rename(renamed)
                before = self.snapshot()
                try:
                    with self.assertRaisesRegex(ValueError, "Incorrect case in project path"):
                        self.generate(self.root, self.node, custom=True)
                    self.assertEqual(self.snapshot(), before)
                finally:
                    renamed.rename(intermediate)
                    intermediate.rename(fixture)
        self.assertEqual(self.generate(self.root, self.node, custom=True), [])

    def test_custom_node_checks_locked_versions_before_publication(self):
        def dependency(key, requested, locked):
            root = {key: {"example": requested}}
            digest = hashlib.sha512(b"example").digest()
            entry = dict(version=locked, integrity="sha512-" + base64.b64encode(digest).decode())
            self.write_custom_node(root, {"node_modules/example": entry})

        for key, requested, locked in (
                ("dependencies", "1.0.0", "2.0.0"),
                ("dependencies", "^1.2.3", "2.0.0"),
                ("devDependencies", "^1.2.3", "1.2.2"),
                ("optionalDependencies", "^0.2.3", "0.3.0"),
                ("dependencies", "^0.0.3", "0.0.4"),
                ("dependencies", "~1.2.3", "1.3.0"),
                ("dependencies", "^1.2.3", "1.3.0-beta.1"),
                ("dependencies", "^1.2.3", "1.03.0"),
                ("dependencies", "^1.2.3", "1.9007199254740992.0"),
                ("dependencies", "latest", "1.0.0"),
                ("dependencies", 1, 1)):
            with self.subTest(key=key, requested=requested, locked=locked):
                dependency(key, requested, locked)
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, "version"):
                    self.generate(self.root, self.node, custom=True)
                self.assertEqual(self.snapshot(), before)

        for requested, locked in (("1.0.0", "1.0.0"), ("^1.2.3", "1.10.0"),
                                  ("^0.2.3", "0.2.4"), ("~1.2.3", "1.2.4")):
            with self.subTest(requested=requested, locked=locked):
                dependency("dependencies", requested, locked)
                self.assertEqual(self.generate(self.root, self.node, custom=True), [])

    def test_custom_node_rejects_invalid_integrity_before_publication(self):
        root = dict(dependencies={"example": "1.0.0"})
        for integrity in (True, 1, ["sha512"], "sha512-example", "sha512-YQ==",
                          "unknown-" + "A" * 64, "sha512-" + "!" * 86 + "==",
                          "sha512-" + "A" * 85 + "B=="):
            with self.subTest(integrity=integrity):
                entry = dict(version="1.0.0", integrity=integrity)
                self.write_custom_node(root, {"node_modules/example": entry})
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, "integrity"):
                    self.generate(self.root, self.node, custom=True)
                self.assertEqual(self.snapshot(), before)

    def locked_tarball(self, name, **fields):
        directory = self.root / "apps/ui"
        directory.mkdir(parents=True, exist_ok=True)
        archive = directory / (name + ".tgz")
        data = json.dumps(dict(name=name, version="1.0.0", **fields)).encode()
        with tarfile.open(archive, "w:gz") as tar:
            info = tarfile.TarInfo("package/package.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        digest = hashlib.sha512(archive.read_bytes()).digest()
        return dict(version="1.0.0", resolved="file:" + archive.name,
                    integrity="sha512-" + base64.b64encode(digest).decode(), **fields)

    def test_custom_node_checks_resolved_sources_before_publication(self):
        root = dict(dependencies={"example": "1.0.0"})
        entry = self.locked_tarball("example")
        directory = self.root / "apps/ui"
        vendor = directory / "vendor"
        vendor.mkdir()
        archive = (directory / "example.tgz").rename(vendor / "example.tgz")
        (directory.parent / "outside.tgz").write_bytes(archive.read_bytes())
        for source in ("file:../outside.tgz", "file:../../../outside.tgz", "file:missing.tgz",
                       "file:/outside.tgz", "file:C:/outside.tgz", "file://server/share/example.tgz",
                       r"file:..\outside.tgz", "file:%2e%2e/outside.tgz", "file:~/example.tgz",
                       "../outside.tgz", "FILE:../outside.tgz", None, 1):
            with self.subTest(source=source):
                self.write_custom_node(root, {"node_modules/example": dict(entry, resolved=source)})
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, "source"):
                    self.generate(self.root, self.node, custom=True)
                self.assertEqual(self.snapshot(), before)

        for source in ("file:vendor/example.tgz", "file:./vendor/example.tgz",
                       "https://registry.npmjs.org/example/-/example-1.0.0.tgz"):
            with self.subTest(source=source):
                self.write_custom_node(root, {"node_modules/example": dict(entry, resolved=source)})
                self.assertEqual(self.generate(self.root, self.node, custom=True), [])

    def test_custom_node_blocks_linked_tarballs_before_publication(self):
        root = dict(dependencies={"example": "1.0.0"})
        entry = self.locked_tarball("example")
        self.write_custom_node(root, {"node_modules/example": entry})
        archive = self.root / "apps/ui/example.tgz"
        other = self.root / "other.tgz"
        other.hardlink_to(archive)
        before = self.snapshot()
        self.assertEqual(self.generate(self.root, self.node, custom=True), ["apps/ui/example.tgz"])
        self.assertEqual(self.snapshot(), before)
        archive.unlink()
        with self.subTest(link="symbolic"):
            try:
                archive.symlink_to(other)
            except OSError:
                self.skipTest("Symbolic links unavailable")
            self.assertEqual(self.generate(self.root, self.node, custom=True), ["apps/ui/example.tgz"])
            self.assertEqual(self.snapshot(), before)

    def test_custom_node_requires_complete_locked_dependencies(self):
        root = dict(dependencies={"parent": "1.0.0"})
        parent = self.locked_tarball("parent", dependencies={"child": "^1.0.0"})
        # The peer points back to an already visited package.
        child = self.locked_tarball("child", dependencies={"leaf": "1.0.0"},
                                    peerDependencies={"parent": "^1.0.0"})
        leaf = self.locked_tarball("leaf")
        entries = {"node_modules/parent": parent, "node_modules/child": child}
        nested = "node_modules/child/node_modules/leaf"
        for change in ({}, {nested: dict(leaf, version="2.0.0")},
                       {nested: dict(leaf, version="2.0.0"), "node_modules/leaf": leaf},
                       {nested: dict(leaf, integrity="sha512-bad")},
                       {nested: dict(leaf, resolved="file:../../../outside.tgz")},
                       {nested: dict(leaf, link=True)},
                       {"node_modules/parent/node_modules/leaf": leaf},
                       {"node_modules/child": dict(child, dependencies=["leaf"])},
                       {nested: leaf, "node_modules/child": dict(child, peerDependencies={"peer": "1.0.0"})},
                       {nested: leaf, "node_modules/child": dict(child, peerDependencies={"parent": "2.0.0"})}):
            with self.subTest(change=change):
                self.write_custom_node(root, {**entries, **change})
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    self.generate(self.root, self.node, custom=True)
                self.assertEqual(self.snapshot(), before)

        self.write_custom_node(root, {**entries, nested: leaf})
        self.assertEqual(self.generate(self.root, self.node, custom=True), [])

    def test_workflow_rename_preserves_existing_checks_and_ownership(self):
        setup = dict(self.python, project=dict(self.python["project"], workflow="review.yaml"))
        self.assertEqual(self.generate(self.root, setup), [])
        before = self.snapshot()
        self.assertEqual(self.generate(self.root, self.python), [".github/workflows/review.yaml"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.generate(self.root, setup), [])
        self.assertEqual(self.snapshot(), before)

    def test_collisions_preserve_the_entire_target(self):
        self.assertEqual(self.generate(self.root, self.node), [])
        package = self.root / "apps/ui/package.json"
        lock = package.with_name("package-lock.json")
        lock.write_bytes(package.read_bytes())
        package.write_bytes(package.read_bytes() + b" ")
        before = self.snapshot()
        self.assertEqual(set(self.generate(self.root, self.node)),
                         {"apps/ui/package.json", "apps/ui/package-lock.json"})
        self.assertEqual(self.snapshot(), before)
        (self.root / ".crewtool/scaffolds.json").write_bytes(b"{}")
        self.assertEqual(self.generate(self.root, self.node), [".crewtool/scaffolds.json"])

    def test_links_and_non_files_block_publication(self):
        (self.root / "tests").write_text("keep")
        (self.root / "app.py").mkdir()
        self.assertEqual(set(self.generate(self.root, self.python)), {"app.py", "tests/test_app.py"})
        self.assertEqual(self.snapshot(), {"tests": b"keep"})
        other = self.root / "other"
        self.assertEqual(self.generate(other, self.python), [])
        (other / "copy").hardlink_to(other / "app.py")
        self.assertEqual(self.generate(other, self.python), ["app.py"])
        target = self.root / "target"
        target.mkdir()
        try:
            (target / "apps").symlink_to(other, target_is_directory=True)
        except OSError:
            return
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "path escapes workspace"):
            self.generate(target, self.node)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((other / "ui").exists())


class StandardsGeneratorTests(unittest.TestCase):
    def test_standards_cover_evidence_and_dependencies(self):
        import conventions
        import standards
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(standards.generate(tmp), [])
            expected = {"README.md", "AGENTS.md", "CONTRIBUTING.md",
                        "specs/product-requirements.md", "specs/acceptance-criteria.md",
                        "specs/decision-log.md", ".github/pull_request_template.md",
                        "CHANGELOG.md"}
            self.assertEqual(set(standards.DOCUMENTS), expected)
            docs = {name: (Path(tmp) / name).read_text(encoding="utf8")
                    for name in expected}
            for name, terms in {
                "README.md": ("lockfile", "clean install"),
                "AGENTS.md": ("prerequisite tickets", "worktree assigned by the runner",
                              "report without a ticket", "Gitleaks", "actual outcomes"),
                "CONTRIBUTING.md": ("lockfile", "conventions.py", "Gitleaks", "named tests", "report without a ticket",
                                    "rationale", "merge evidence"),
                "specs/product-requirements.md": ("requirements", "dependencies"),
                "specs/acceptance-criteria.md": ("criteria", "named tests", "revision"),
                "specs/decision-log.md": ("rationale", "revisions", "merge evidence"),
                ".github/pull_request_template.md": ("actual outcomes", "Gitleaks", "merge evidence"),
                "CHANGELOG.md": ("Unreleased",),
            }.items():
                for term in terms:
                    self.assertIn(term.lower(), docs[name].lower(), name)

            guide = docs["CONTRIBUTING.md"]
            self.assertIn("The PR title must use the same scope and ticket key as the commits.", guide)
            self.assertIn("Use a scoped PR title with the same ticket key and scope as the commits.",
                          docs[".github/pull_request_template.md"])
            prefix = "For ticketed work, use a scoped Conventional Commit with the ticket key, for example `"
            self.assertIn(prefix, guide)
            example, end, _ = guide.partition(prefix)[2].partition("`.")
            self.assertTrue(end)
            conventions.validate(example, "EX-1")
            conventions.validate(example, "EX-1", title=True)

    def test_shared_and_copied_documents_are_collisions(self):
        import standards
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(standards.generate(root), [])
            readme = root / "README.md"
            agents = root / "AGENTS.md"
            original = readme.read_bytes()
            agents.unlink()
            agents.hardlink_to(readme)
            with patch.dict(standards.DOCUMENTS, {"README.md": "# Revised\n"}):
                self.assertEqual(standards.generate(root), ["README.md", "AGENTS.md"])
            self.assertEqual(readme.read_bytes(), original)
            self.assertEqual(agents.read_bytes(), original)

            agents.unlink()
            agents.write_bytes(original)
            self.assertEqual(standards.generate(root), ["AGENTS.md"])
            self.assertEqual(agents.read_bytes(), original)

    def test_existing_docs_preserved_on_rerun(self):
        import standards
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("existing", encoding="utf8")
            self.assertEqual(standards.generate(root), ["README.md"])
            original = {name: (root / name).read_bytes() for name in standards.DOCUMENTS}
            # Evidence and convention guidance must survive a repeat render too.
            evidence = {
                "AGENTS.md": (b"tested revision", b"actual outcomes"),
                "CONTRIBUTING.md": (b"workflow/conventions.py", b"validate commit and PR conventions",
                                    b"tested revision", b"review and merge evidence"),
                "specs/decision-log.md": (b"subsequent revisions", b"merge evidence"),
                ".github/pull_request_template.md": (b"Tested revision:", b"Review and merge evidence:"),
            }
            for name, phrases in evidence.items():
                for phrase in phrases:
                    self.assertIn(phrase, original[name], name)
            self.assertEqual(standards.generate(root), ["README.md"])
            self.assertEqual(original, {name: (root / name).read_bytes() for name in standards.DOCUMENTS})
            edited = root / "AGENTS.md"
            edited.write_bytes(edited.read_bytes() + b"user edit\n")
            with patch.dict(standards.DOCUMENTS, {"CONTRIBUTING.md": "# Revised\n"}):
                self.assertEqual(standards.generate(root), ["README.md", "AGENTS.md"])
            self.assertTrue(edited.read_bytes().endswith(b"user edit\n"))
            self.assertEqual((root / "README.md").read_text(encoding="utf8"), "existing")
            self.assertIn(b"# Revised", (root / "CONTRIBUTING.md").read_bytes())

    def test_blocked_parent_paths_are_collisions(self):
        import standards
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "specs").write_text("keep", encoding="utf8")
            self.assertEqual(set(standards.generate(root)), {
                "specs/product-requirements.md", "specs/acceptance-criteria.md",
                "specs/decision-log.md"})
            self.assertEqual((root / "specs").read_text(encoding="utf8"), "keep")
            self.assertTrue((root / "README.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
