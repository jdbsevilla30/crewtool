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

    def native_git(self, command, *args):
        if command == "ls-tree":
            return "100644 blob oid\tworkflow/worker.md" if self.pinned else ""
        self.assertEqual(command, "show")
        if args[0] == "base:workflow/worker.md":
            return self.pinned
        if args[0] == "base:workflow/usage.md":
            return "## Verification tiers\nTier rule\n### Hosted authorization\n" + self.procedure
        self.assertIn(".agents/skills/project-", args[0])
        return "Pinned skill"

    def test_native_planning_recovers_current_and_historical_results(self):
        result = dict(ok=True, report="AC1", criteria=["AC1"], paths=["edit.txt"],
                      impact="logic", reason="Fixture", units=True, hosted=False, render="", interaction="")
        for revision in (False, True):
            for historical in (False, True):
                self.clear_instruction_cache()
                self.pinned, self.procedure = "", "Operator step"
                state = dict(key="EX-1", phase="planning", base="base", head="base", inputs="ticket", revision=1)
                if revision:
                    state.update(revisionFrom={"phase": "review"}, feedback="revise", plan={})
                ledger = w.stages.Recovery(None, state, lambda *_: None, str)
                with (self.subTest(revision=revision, historical=historical),
                      patch.object(w, "crewtool_profile", return_value=None),
                      patch.object(w, "git", side_effect=self.native_git),
                      patch.object(w, "agent_environment", return_value="host") as environment,
                      patch.object(w, "routing_config"), patch.object(w, "worker_selection", return_value=({}, {})),
                      patch.object(w, "packaged_worker_text", return_value=self.worker) as source,
                      patch.object(w, "session", return_value=result) as session):
                    def plan():
                        w.phase_instructions.cache_clear()
                        return w.planning_review(None, state, {}, "", ledger)

                    if historical:
                        old = ["EX-1", "base", "base", None, None, "ticket", 1, None, None,
                               ["planning-review", 1], "host", state.get("feedback")]
                        ledger.run("planning-review", old, lambda: result)
                    else:
                        self.assertEqual(plan(), result)
                        session.assert_called_once()
                        session.reset_mock()
                    self.procedure = "Updated operator step"
                    self.assertEqual(plan(), result)
                    inactive = "Implementation" if revision else "Revision"
                    source.return_value = self.worker.replace("## " + inactive, "## " + inactive + "\nUnused")
                    self.assertEqual(plan(), result)
                    session.assert_not_called()
                    record = state["stages"]["planning-review"]
                    record["result"] = {}
                    with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                        plan()
                    record["result"] = result
                    active = "Revision" if revision else "Planning"
                    source.return_value = self.worker.replace("## " + active, "## " + active + "\nNew rule")
                    session.return_value = dict(result, report="AC1 updated")
                    self.assertEqual(plan()["report"], "AC1 updated")
                    session.assert_called_once()
                    environment.return_value = "other"
                    plan()
                    self.assertEqual(session.call_count, 2)

    def test_native_pinned_planning_keeps_historical_inputs(self):
        self.pinned = self.worker
        state = dict(key="EX-1", phase="planning", base="base", head="base", inputs="ticket", revision=1)
        result = dict(ok=True, report="AC1", criteria=["AC1"], paths=["edit.txt"],
                      impact="logic", reason="Fixture", units=True, hosted=False, render="", interaction="")
        ledger = w.stages.Recovery(None, state, lambda *_: None, str)
        old = ["EX-1", "base", "base", None, None, "ticket", 1, None, None,
               w.PRIOR_PLANNING_PRODUCERS[0], "host", None]
        ledger.run("planning-review", old, lambda: result)
        with (patch.object(w, "crewtool_profile", return_value=None),
              patch.object(w, "git", side_effect=self.native_git),
              patch.object(w, "packaged_worker_text", side_effect=AssertionError("fully pinned")),
              patch.object(w, "agent_environment", return_value="host") as environment,
              patch.object(w, "routing_config"), patch.object(w, "worker_selection", return_value=({}, {})),
              patch.object(w, "session", return_value=dict(result, report="AC1 updated")) as session):
            self.assertEqual(w.planning_review(None, state, {}, "", ledger), result)
            session.assert_not_called()
            environment.return_value = "other"
            self.assertEqual(w.planning_review(None, state, {}, "", ledger)["report"], "AC1 updated")
            session.assert_called_once()

    def test_native_pinned_reviews_reuse_integrated_base_receipts(self):
        # A self-contained pinned worker in the old layout. Spell out the
        # integrated prompt order independently of the current section loader.
        sections = ("Common", "Handoff", "Planning", "Revision", "Implementation", "Draft review",
                    "Commit report", "Verification", "Rewritten history", "Publication assessment")
        self.pinned = "".join(f"## {title}\n{title}\n" for title in sections)
        for name, variant, expected in (
            ("planning-review", "", "Common|Planning"),
            ("planning-review", "revision", "Common|Planning|Revision"),
            ("implementation-review", "", "Common|Handoff|Implementation|Commit report"),
            ("draft-review", "", "Common|Handoff|Draft review|Commit report"),
            ("draft-repair", "", "Common|Handoff|Implementation|Commit report"),
            ("verification-review", "", "Common|Handoff|Verification|Publication assessment"),
            ("verification-review", "rewrite", "Common|Handoff|Verification|Rewritten history|Publication assessment"),
        ):
            phase = "implementation" if name.startswith("draft") else name.split("-")[0]
            state = dict(key="EX-1", phase=phase, base="base", head="head", inputs="ticket", revision=1,
                         revisionFrom=variant == "revision", rewrite=variant == "rewrite")
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            producer = [name, 2 if phase == "planning" else 3]
            if phase == "verification":
                producer = ["rewrite-review" if state["rewrite"] else name, 3, w.PUBLICATION_ASSESSMENT]
            extra = ["feedback" if state["revisionFrom"] else None] if phase == "planning" else [
                "seal" if name.startswith("draft") else None, [], "contract"]
            old = ["EX-1", "base", "head", None, None, "ticket", 1, None, None, producer,
                   "host", *extra, None, w.digest(expected.replace("|", "\n\n"))]
            with (self.subTest(stage=name, variant=variant), patch.object(w, "crewtool_profile", return_value=None),
                  patch.object(w, "git", side_effect=self.native_git),
                  patch.object(w, "packaged_worker_text", side_effect=AssertionError("fully pinned"))):
                def inputs(environment="host"):
                    return w.stage_input(state, environment, *extra, producer=producer, draft=name == "draft-review")

                ledger.run(name, old, lambda: "saved")
                self.assertEqual(ledger.run(name, inputs(), self.fail), "saved")
                self.assertIsNone(ledger.completed(name, inputs("other")))
                state["stages"][name]["result"] = "damaged"
                with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                    ledger.run(name, inputs(), self.fail)

    def test_native_reviews_track_packaged_fallback_sections(self):
        self.pinned, self.procedure = "", "Operator step"
        for name, rewrite, active, inactive in (
            ("implementation-review", False, "Implementation", "Draft review"),
            ("draft-review", False, "Draft review", "Implementation"),
            ("draft-repair", False, "Implementation", "Draft review"),
            ("verification-review", False, "Command evidence", "Rewritten history"),
            ("verification-review", True, "Rewritten history", "Configured archive receipts"),
            ("delivery-summary", False, "Delivery", "Verification"),
        ):
            phase = "implementation" if name.startswith("draft") else name.split("-")[0]
            state = dict(key="EX-1", phase=phase, base="base", head="head", inputs="ticket",
                         revision=1, rewrite=rewrite)
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            producer = [name, 1 if phase == "delivery" else w.WORKER_REVIEW_CONTRACT]
            if phase == "verification":
                producer.append(w.PUBLICATION_ASSESSMENT)
            with (self.subTest(stage=name, rewrite=rewrite), patch.object(w, "crewtool_profile", return_value=None),
                  patch.object(w, "git", side_effect=self.native_git),
                  patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
                def inputs():
                    w.phase_instructions.cache_clear()
                    return w.stage_input(state, "host", "seal" if name.startswith("draft") else None,
                                         producer=producer, draft=name == "draft-review")

                gate = w.gate_input(dict(state, worktree="assigned"), "delivery-report", None)
                ledger.run(name, inputs(), lambda: "saved")
                source.return_value = self.worker.replace("## " + inactive, "## " + inactive + "\nUnused")
                self.assertEqual(ledger.run(name, inputs(), self.fail), "saved")
                source.return_value = self.worker.replace("## " + active, "## " + active + "\nNew rule")
                self.assertIsNone(ledger.completed(name, inputs()))
                self.assertEqual(ledger.run(name, inputs(), lambda: "fresh"), "fresh")
                self.assertEqual(w.gate_input(dict(state, worktree="assigned"), "delivery-report", None), gate)

    def test_native_pinned_worker_only_depends_on_missing_assessment(self):
        name = "verification-review"
        producer = [name, w.WORKER_REVIEW_CONTRACT, w.PUBLICATION_ASSESSMENT]
        for rewrite in (False, True):
            for complete in (False, True):
                self.pinned = self.worker if complete else self.worker.partition("## Publication assessment")[0]
                state = dict(key="EX-1", phase="verification", base="base", head="head", inputs="ticket",
                             revision=1, rewrite=rewrite)
                ledger = w.stages.Recovery(None, state, lambda *_: None, str)
                with (self.subTest(complete=complete, rewrite=rewrite),
                      patch.object(w, "crewtool_profile", return_value=None),
                      patch.object(w, "git", side_effect=self.native_git),
                      patch.object(w, "packaged_worker_text", return_value=self.worker) as source):
                    def inputs():
                        w.phase_instructions.cache_clear()
                        return w.stage_input(state, "host", producer=producer)

                    old = ["EX-1", "base", "head", None, None, "ticket", 1, None, None, producer, "host"]
                    ledger.run(name, old if complete else inputs(), lambda: "saved")
                    source.return_value = self.worker.replace("## Common", "## Common\nUnused")
                    self.assertEqual(ledger.run(name, inputs(), self.fail), "saved")
                    source.return_value = self.worker.replace("risk, rollback", "new assessment")
                    if complete:
                        self.assertEqual(ledger.run(name, inputs(), self.fail), "saved")
                        source.assert_not_called()
                    else:
                        self.assertIsNone(ledger.completed(name, inputs()))
                        self.assertEqual(ledger.run(name, inputs(), lambda: "fresh"), "fresh")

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

    def test_previous_packaged_planning_receipts_require_unchanged_guidance(self):
        result = dict(ok=True, report="AC1", criteria=["AC1"], paths=["edit.txt"],
                      impact="logic", reason="Fixture", units=True, hosted=False, render="", interaction="")
        for profile, contract, previous in (
            ("guarded-npm", 1, w.PREVIOUS_PACKAGED_PLANNING["guarded-npm"][0]),
            ("legacy", w.PLANNING_REVIEW_CONTRACT, w.PREVIOUS_PLANNING_GUIDANCE[0]),
        ):
            state = dict(key="EX-1", phase="planning", base="base", head="base", inputs="inputs", revision=1)
            ledger = w.stages.Recovery(None, state, lambda *_: None, str)
            with (self.subTest(profile=profile), patch.object(w, "crewtool_profile", return_value=profile),
                  patch.object(w, "agent_environment", return_value="runner"),
                  patch.object(w, "routing_config"), patch.object(w, "worker_selection", return_value=({}, {})),
                  patch.object(w, "session", return_value=dict(result, report="AC1 updated")) as session):
                inputs = w.stage_input(state, "runner", None, producer=["planning-review", contract],
                                       previous_guidance=previous)
                ledger.run("planning-review", inputs, lambda: result)
                self.assertEqual(w.planning_review(None, state, {}, "", ledger), result)
                session.assert_not_called()
                self.clear_instruction_cache()
                changed = self.worker.replace("## Planning", "## Planning\nNew rule")
                with patch.object(w, "packaged_worker_text", return_value=changed):
                    self.assertEqual(w.planning_review(None, state, {}, "", ledger)["report"], "AC1 updated")
                    session.assert_called_once()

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

    def test_historical_plan_is_not_a_revision_or_a_substitute_guidance_variant(self):
        for revision in (True, False):
            state = dict(key="EX-1", phase="planning", base="base", head="base", inputs="inputs", revision=1,
                         plan={}, revisionFrom={"brief": "old"} if revision else None)
            ledger = w.stages.Recovery(None, state, lambda *_: None, lambda value: value)
            with patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm"), \
                    patch.object(w, "agent_environment", return_value="runner"), \
                    patch.object(w, "session", side_effect=RuntimeError("fresh review required")):
                old = w.stage_input(state, "runner", None, producer=["planning-review", 1],
                                    previous_guidance="66c8d06497bb2b180d8da0a69b01cd2003d445325131cc0ec3c9e778b9d46a6b")
                ledger.reconcile("planning-review", old, {"ok": True})
                other = w.phase_instructions("base", "guarded-npm", "planning", revision=not revision)
                with patch.object(w, "phase_instructions", return_value=other), \
                        self.assertRaisesRegex(RuntimeError, "fresh review required"):
                    w.planning_review(None, state, {}, "", ledger)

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
