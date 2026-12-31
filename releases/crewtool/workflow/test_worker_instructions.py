"""Instruction ownership, loading, and checkpoint compatibility."""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import run as w
import scheduler


class WorkerInstructions(unittest.TestCase):
    def clear_instruction_cache(self):
        w.phase_instructions.cache_clear()
        w.packaged_worker_text.cache_clear()

    def setUp(self):
        self.clear_instruction_cache()
        self.addCleanup(self.clear_instruction_cache)
        self.worker = Path(w.__file__).with_name("worker.md").read_text(encoding="utf8")

    def test_packaged_workers_load_only_the_active_guidance(self):
        real_read = Path.read_text
        with patch.object(Path, "read_text", autospec=True, side_effect=real_read) as read, \
                patch.object(w, "git", side_effect=AssertionError("packaged worker read the legacy checkout")):
            plan = w.phase_instructions("base", "guarded-npm", "planning")
            revision = w.phase_instructions("base", "guarded-npm", "planning", revision=True)
            edit = w.phase_instructions("base", "legacy", "implementation")
            draft = w.phase_instructions("base", "legacy", "implementation", draft=True)
            verification = w.phase_instructions("base", "guarded-npm", "verification")
        self.assertEqual([call.args[0].name for call in read.call_args_list], ["worker.md"])
        self.assertIn("availableTiers", plan)
        self.assertNotIn("verbatim", plan)
        self.assertIn("verbatim", revision)
        self.assertIn("Edit approved paths", edit)
        self.assertNotIn("Edit approved paths", draft)
        self.assertIn("full approved diff", draft)
        self.assertIn("Commit:", draft)
        self.assertIn("latest matching output", verification)
        self.assertIn("risk, rollback", verification)
        self.assertNotIn("risk, rollback", edit)
        self.assertTrue(all("attest-guarded" not in prompt for prompt in (plan, edit, verification)))

    def test_configured_project_precedence_and_delivery_boundaries(self):
        config = SimpleNamespace(command="python target.py", cwd="src", jobs=["Target job"], checks=(),
                                 guidance="Use target conventions.", changelog="NEWS.md")
        with patch.object(w, "project_config", return_value=config):
            plan = w.phase_instructions("base", "configured", "planning")
            edit = w.phase_instructions("base", "configured", "implementation")
            proof = w.phase_instructions("base", "configured", "verification")
            rewrite = w.phase_instructions("base", "configured", "verification", rewrite=True)
            delivery = w.phase_instructions("base", "configured", "delivery")
        for prompt in (plan, edit, proof, rewrite):
            self.assertIn("Use target conventions.", prompt)
            self.assertIn("changelog at NEWS.md", prompt)
            self.assertNotIn("CHANGELOG.md", prompt)
        self.assertIn("python target.py from src", plan)
        self.assertIn("Target job", plan)
        self.assertIn("availableTiers", plan)
        self.assertIn("archive-receipt", proof)
        self.assertNotIn("For UI Only", proof)
        self.assertNotIn("rewrite.originalPR", proof)
        self.assertIn("rewrite.originalPR", rewrite)
        self.assertNotIn("archive-receipt", rewrite)
        self.assertIn("pending", w.deferred_review_guidance())
        self.assertIn("700 characters", delivery)
        self.assertNotIn("Use target conventions.", delivery)
        self.assertNotIn("Edit approved paths", delivery)
        self.assertNotIn("archive-receipt", delivery)

    def test_configured_gates_survive_target_conventions(self):
        with patch.object(w, "crewtool_profile", return_value="configured"):
            with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                w.approve_review(None, dict(phase="review", version="current", plan={"paths": ["a"]}),
                                 "old", "guarded")
            self.assertTrue(w.allowed_paths(["a"], ["a"], "guarded"))
            self.assertFalse(w.allowed_paths(["b"], ["a"], "guarded"))
            self.assertFalse(w.allowed_paths(["a"], ["a"], "guided"))
            self.assertFalse(w.allowed_paths([w.project.MANIFEST], [w.project.MANIFEST], "guarded"))
            w.validate_title("EX-1 Follow target style", "EX-1")
            with self.assertRaises(RuntimeError):
                w.validate_title("Missing key", "EX-1")

    def test_published_native_instructions_and_legacy_fallback(self):
        base = "pinned"
        with patch.object(w, "git", side_effect=["100644 blob oid\tworkflow/worker.md", self.worker]) as git:
            self.assertIn("availableTiers", w.phase_instructions(base, None, "planning"))
            self.assertEqual(git.call_args.args, ("show", "pinned:workflow/worker.md"))
        legacy_worker = self.worker.partition("## Publication assessment")[0]
        legacy_worker = legacy_worker.replace("## Archive observations\n\n", "").replace("## Command evidence\n\n", "")
        with patch.object(w, "git", side_effect=["100644 blob oid\tworkflow/worker.md", legacy_worker]):
            proof = w.phase_instructions(base, None, "verification")
            self.assertIn("risk, rollback", proof)
            self.assertEqual(proof.count("latest matching output"), 1)
        w.phase_instructions.cache_clear()
        guide = "# Workflow\n## Verification tiers\nRequired legacy evidence\n### Hosted authorization\nLong procedure"
        with patch.object(w, "git", side_effect=["", "Legacy planning scope", guide]) as git:
            prompt = w.phase_instructions(base, None, "planning")
            self.assertIn("Legacy planning scope", prompt)
            self.assertIn("Required legacy evidence", prompt)
            self.assertNotIn("Long procedure", prompt)
            self.assertEqual(git.call_args_list[1].args, ("show", "pinned:.agents/skills/project-plan/SKILL.md"))

    def test_stage_input_changes_only_with_active_packaged_guidance(self):
        state = dict(key="EX-1", phase="verification", base="base", head="head", inputs="inputs", revision=1)
        producer = ["verification-review", w.WORKER_REVIEW_CONTRACT]
        with patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm"):
            baseline = w.stage_input(state, "runner", producer=producer)
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            ledger.reconcile("verification-review", baseline, "saved")
            self.clear_instruction_cache()
            original = Path.read_text

            def updated(path, *args, **kwargs):
                text = original(path, *args, **kwargs)
                return text + "\nNew operator step" if path.name in ("usage.md", "verification.md", "SKILL.md") else text

            with patch.object(Path, "read_text", updated):
                inputs = w.stage_input(state, "runner", producer=producer)
                self.assertEqual(ledger.run("verification-review", inputs, self.fail), "saved")
            self.clear_instruction_cache()
            with patch.object(Path, "read_text", return_value=self.worker.replace("Edit approved paths", "Edit paths")):
                self.assertEqual(w.stage_input(state, "runner", producer=producer), baseline)
            self.clear_instruction_cache()
            with patch.object(Path, "read_text", return_value=self.worker.replace("risk, rollback", "rollback")):
                self.assertNotEqual(w.stage_input(state, "runner", producer=producer), baseline)

    def test_previous_packaged_planning_receipt_is_reused(self):
        state = dict(key="EX-1", phase="planning", base="base", head="base", inputs="inputs", revision=1)
        result = dict(ok=True, report="AC1", criteria=["AC1"], paths=["edit.txt"],
                      impact="logic", reason="Fixture", units=True, hosted=False, render="", interaction="")
        ledger = w.stages.Recovery(None, state, lambda *_: None, lambda value: value)
        with patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm"), \
                patch.object(w, "agent_environment", return_value="runner"), \
                patch.object(w, "session", side_effect=AssertionError("ran a redundant planning session")):
            previous = w.stage_input(state, "runner", None, producer=["planning-review", 1],
                                     previous_guidance=w.PREVIOUS_PACKAGED_PLANNING["guarded-npm"][0])
            ledger.reconcile("planning-review", previous, result)
            self.assertEqual(w.planning_review(None, state, {}, "", ledger), result)

    def test_configured_receipt_instructions_are_part_of_the_review_input(self):
        state = dict(key="EX-1", phase="verification", base="base", head="head", inputs="inputs", revision=1)
        config = SimpleNamespace(changelog=None, guidance="")
        ledger = w.stages.Recovery(None, state, lambda *_: None, str)

        def inputs():
            return w.stage_input(state, "runner", producer=["verification-review", w.WORKER_REVIEW_CONTRACT])

        with (patch.object(w, "crewtool_profile", return_value="configured"),
              patch.object(w, "project_config", return_value=config),
              patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
            ledger.reconcile("verification-review", inputs(), "saved")
            w.phase_instructions.cache_clear()
            source.return_value = self.worker.replace("For UI Only", "UI tests")
            self.assertEqual(ledger.run("verification-review", inputs(), self.fail), "saved")
            w.phase_instructions.cache_clear()
            source.return_value = self.worker.replace("archive-receipt", "different-receipt")
            self.assertIsNone(ledger.completed("verification-review", inputs()))

    def test_worker_job_projects_ticket_and_preserves_approved_inputs(self):
        brief = "Preserve this exact approved brief with every acceptance criterion.\nAC1"
        state = dict(phase="planning", base="base", head="head", approval="version",
                     worktree="worktree", criteria=["AC1"], auto=False,
                     plan=dict(paths=["edit.txt"], impact="cosmetic", reason="Label",
                               hosted=False, units=False, render="preview", interaction="click"),
                     decision=dict(tier="ui-only", version="version", confirmedAt=1))
        ticket = dict(identifier="EX-1", url="link", title="Change label", description="Requirements",
                      state=dict(name="In Progress"), assignee=dict(id="owner"),
                      team=dict(states="tracker routing"), comments=dict(nodes=[dict(body="Discussion")]),
                      inverseRelations=dict(nodes=[dict(type="blocks")]))
        with patch.object(w.implementation, "changed_paths", return_value=["edit.txt"]), \
                patch.object(w.implementation, "discovery",
                             return_value=dict(draftPaths=["edit.txt"])), \
                patch.object(w.implementation, "reusable_checks", return_value=[]), \
                patch.object(w, "agent_environment", return_value="runner"):
            planning, _, _ = w.worker_job(None, state, ticket, brief, draft=None, units=None, supplements=())
            edit, _, _ = w.worker_job(None, dict(state, phase="implementation"), ticket, brief,
                                      draft={"edit.txt": "private draft seal"}, units=None, supplements=())
            proof, _, _ = w.worker_job(None, dict(state, phase="verification"), ticket, brief,
                                       draft=None, units=None, supplements=())
        self.assertEqual(planning["ticket"]["comments"], ticket["comments"]["nodes"])
        self.assertEqual(planning["plan"], state["plan"])
        self.assertNotIn("team", planning["ticket"])
        self.assertEqual(edit["brief"], brief)
        self.assertEqual(edit["approval"], "version")
        self.assertEqual(edit["context"]["draftPaths"], ["edit.txt"])
        self.assertNotIn("private draft seal", str(edit))
        self.assertNotIn("comments", edit["ticket"])
        self.assertNotIn("verificationPlan", edit)
        self.assertEqual(proof["verificationPlan"]["render"], "preview")
        self.assertEqual(proof["verificationPlan"]["interaction"], "click")

    def test_usage_keeps_provider_samples_separate_from_wrapper_prompt_bytes(self):
        sessions = [
            dict(phase="implementation", exit=0, promptBytes=300,
                 usage=dict(input_tokens=1000, cached_input_tokens=400, output_tokens=75)),
            dict(phase="implementation", exit="interrupted", promptBytes=250,
                 usage=dict(input_tokens=99)),
            dict(phase="implementation", exit=0, promptBytes=280, usage=dict(output_tokens=0)),
            dict(phase="implementation", kind="draft-review", exit=0, promptBytes=200),
            dict(phase="planning", exit=0),
        ]
        self.assertEqual(scheduler.model_usage(sessions), {
            "implementation": dict(sessions=3, promptBytes=830, promptSamples=3,
                                   tokens=dict(input_tokens=1000, cached_input_tokens=400, output_tokens=75),
                                   tokenSamples=dict(input_tokens=1, cached_input_tokens=1, output_tokens=2)),
            "draft-review": dict(sessions=1, promptBytes=200, promptSamples=1),
            "planning": dict(sessions=1, promptBytes=0, promptSamples=0),
        })
