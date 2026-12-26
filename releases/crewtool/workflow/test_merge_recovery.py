"""Real disposable Git histories. GitHub, Linear, the worker and scanner stay offline."""

from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import merge_recovery as recovery
import run as w
import scheduler


class RecoveryFixture(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.stack.callback(os.chdir, Path.cwd())
        os.chdir(self.repo)
        self.stack.enter_context(redirect_stdout(StringIO()))
        self.stack.enter_context(patch.dict(os.environ, CREWTOOL_PROFILE="configured", CREWTOOL_TARGET="main",
                                           GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull))
        w.git("init", "-b", "main")
        w.git("config", "user.name", "Fixture")
        w.git("config", "user.email", "fixture@example.test")
        w.git("init", "--bare", str(self.root / "remote.git"))
        w.git("remote", "add", "origin", str(self.root / "remote.git"))
        self.folder = self.repo / ".git/ticket-runs/EX-1"
        self.folder.mkdir(parents=True)
        self.key = "EX-1"
        self.branch = "feature/" + self.key
        self.remote = "example/target"
        self.subject = "Add formatting (EX-1)"
        self.ticket = dict(identifier=self.key, title="Formatting", description="AC1 behavior", id="1",
                           url="https://example.test/issue/EX-1", assignee=dict(id="person"),
                           state=dict(name="Done", type="completed"), inverseRelations=dict(nodes=[]),
                           comments=dict(nodes=[]))
        self.stack.enter_context(patch.object(w, "origin", return_value=self.remote))
        self.stack.enter_context(patch.object(w, "ticket", return_value=self.ticket))
        self.stack.enter_context(patch.object(w, "linear", side_effect=AssertionError("tracker write")))
        with patch.object(Path, "home", return_value=self.root), patch.dict(os.environ):
            os.environ.pop("CREWTOOL_ROUTING_FILE", None)
            self.stack.enter_context(patch.object(w, "routing_config", return_value=w.routing.load()))
        self.scan = self.stack.enter_context(patch.object(w, "scan", return_value=dict(checkedAt=123)))
        self.worker = self.stack.enter_context(patch.object(w, "routed_worker", side_effect=self.review))
        self.archive = self.stack.enter_context(patch.object(w, "archive_units", wraps=w.archive_units))
        self.responses = {}
        self.stack.enter_context(patch.object(w, "api", side_effect=lambda s, path: self.responses[path]))
        self.stack.enter_context(patch.object(w, "gh", side_effect=self.timeline))
        self.stack.enter_context(patch.object(w, "pr", side_effect=lambda s: self.pull))
        Path(".crewtool").mkdir()
        Path(".github/workflows").mkdir(parents=True)
        Path(".crewtool/project.json").write_text(json.dumps(dict(
            test=["python", "-B", "probe.py"], workflow="test.yml", jobs=["Suite"])))
        Path(".github/workflows/test.yml").write_text("on: pull_request\n")
        Path("probe.py").write_text(
            "from pathlib import Path\n"
            "assert not Path('.git').exists()\n"
            "assert Path('shared').read_text().endswith('ticket\\n')\n"
            "print('integration passed' if Path('other').exists() else 'head passed')\n")
        Path("shared").write_text("old\n" + "content\n" * 10)
        self.old = self.commit("original baseline")
        self.verified = self.change(self.old)
        self.base = self.commit("rewritten baseline", shared="new\n" + "content\n" * 10)
        self.current = self.change(self.base)

    def commit(self, title, parent=None, **files):
        for name, contents in files.items():
            Path(name).write_text(contents)
        w.git("add", ".")
        args = ["-p", parent] if parent else []
        return w.git("commit-tree", w.git("write-tree"), *args, "-m", title)

    def change(self, base, footer="ticket\n"):
        return self.commit(self.subject, base, shared=w.git("show", base + ":shared") + "\n" + footer)

    def merge(self, base, head):
        tree = w.git("merge-tree", "--write-tree", base, head)
        sha = w.git("commit-tree", tree, "-p", base, "-p", head, "-m", "Merge")
        self.responses["/commits/" + sha] = dict(sha=sha, parents=[dict(sha=base), dict(sha=head)],
                                                commit=dict(tree=dict(sha=tree)))
        return sha

    def history(self, *, changed_pr=False):
        self.witness = 2 if changed_pr else 3
        if changed_pr:
            # A sibling PR landed first. Both the open branch and its base were then rewritten.
            w.git("read-tree", self.old)
            self.before = self.commit("Other", self.old, other="sibling", shared=w.git("show", self.old + ":shared") + "\n")
            self.after = self.commit("Other", self.base, shared=w.git("show", self.base + ":shared") + "\n")
            self.merge_sha = self.merge(self.after, self.current)
            base, head, pr_merge = self.after, self.current, self.merge_sha
        else:
            self.before = self.merge(self.old, self.verified)
            self.after = self.merge(self.base, self.current)
            self.merge_sha = self.after
            base, head, pr_merge = self.old, self.verified, self.before
        w.git("branch", self.branch, self.current)
        w.git("push", "origin", self.merge_sha + ":refs/heads/main", self.branch)
        tree = self.root / "repo-worktrees" / self.key
        w.git("worktree", "add", str(tree), self.branch)
        os.chdir(tree)
        self.state = self.publication(tree)
        self.events = [self.event("Base", self.before, self.after)]
        rollup = self.runs(self.old, self.verified, [4])
        if changed_pr:
            self.events.append(self.event("Head", self.verified, self.current))
            rollup = self.runs(self.after, self.current, [7, 8])
        self.pull = dict(state="MERGED", headRefName=self.branch, baseRefName="main",
                         baseRefOid=base, headRefOid=head, isCrossRepository=False, autoMergeRequest=None,
                         url=self.state["url"], title=self.subject, body=self.body,
                         mergeCommit=dict(oid=pr_merge), statusCheckRollup=rollup)

    def publication(self, tree, *, review_base=None):
        plan = dict(paths=["shared"], units=True, hosted=True, reason="Behavior", impact="logic",
                    render="", interaction="")
        s = dict(key=self.key, branch=self.branch, target="main", worktree=str(tree), auto=False,
                 project=w.project_config(self.old).digest, repo=self.remote, parallel=2,
                 base=self.old, head=self.verified, paths=["shared"], revision=1, sessions=[],
                 inputs=w.fingerprint(self.ticket), recommendation="guarded", phase="review",
                 plan=plan, criteria=["AC1"], status="Ready for AI", transitions=[])
        brief = "AC1 behavior"
        (self.folder / "brief.md").write_text(brief)
        if review_base is None:
            s["version"] = w.brief_version(s, brief, s["criteria"])
        else:
            s["reviewBase"] = review_base
            # This is the token format from the published replan-on-target runner.
            inputs = [self.key, False, s["revision"], brief, s["criteria"], w.policy.VERSION,
                      plan, s["recommendation"], s["project"], s["target"], review_base]
            s["version"] = w.digest(json.dumps(inputs, sort_keys=True))
            self.assertNotEqual(s["version"], w.brief_version(dict(s, reviewBase="f" * 40), brief, s["criteria"]))
        w.approve_review(self.folder, s, s["version"], "guarded")
        w.record_transition(self.folder, s, "In Progress")
        s["phase"] = "verification"
        archive = dict(command="python -B probe.py", head=self.verified, exit_code=0,
                       status="completed", aggregated_output="old passed\n")
        review = self.result("old passed")
        inputs = w.full_archive_inputs(s, w.archive_environment(w.project_contract(s)))
        w.verify_checks(s, review, [], dict(archive, inputDigest=w.stages.checksum(inputs)))
        ledger = w.stages.Recovery(self.folder, s, w.save, w.redact)
        ledger.reconcile("archive-units", inputs, archive)
        ledger.reconcile("verification-review", [], review)
        ledger.reconcile("verification-scan", [], {"checkedAt": 1})
        ledger.reconcile("commit-checks", [], "skip - fixture")
        for name, report in (("implementation", "Changed shared"), ("verification", review["report"]),
                             ("delivery", "Summary")):
            (self.folder / (name + ".md")).write_text(report)
            s[name] = w.digest(report)
        _, self.body = w.publication_material(self.folder, s, self.ticket, brief)
        s.update(phase="publish", verified=self.verified, local=review["local"],
                 localDigest=w.digest(w.policy.canonical(review["local"])),
                 number=2, url=f"https://github.com/{self.remote}/pull/2", prEvidence=w.digest(self.body),
                 armed=False, prStatus="OPEN", ci={"Suite": "SUCCESS"})
        w.save(self.folder, s)
        return s

    def result(self, line):
        return dict(ok=True, paths=[], report="AC1 behavior\nChangelog: skip - fixture",
                    checks=[dict(id="AC1", command="python -B probe.py", result=line)])

    def review(self, folder, state, task, selection, prompt, schema, draft):
        self.assertEqual(state["phase"], "verification")
        self.assertEqual(state["head"], self.current)
        self.assertEqual(task, "verification-review")
        self.assertIn("head passed", prompt)
        self.assertIn("rewrite.parent", prompt)
        self.assertIn('"mergeArchive":', prompt)
        job = json.loads(prompt.rsplit("\n\n", 1)[-1])
        self.assertEqual(job["rewrite"].pop("originalPR"),
                         dict(title=self.subject, url=self.state["url"], body=self.body))
        scans = job["rewrite"]["passedScans"]
        self.assertEqual([(r["base"], r["head"]) for r in scans],
                         [(self.base, self.current), (job["rewrite"]["parent"], self.merge_sha)])
        self.assertTrue(all(r["inputs"] for r in scans))
        ci = job["rewrite"]["passedCI"]
        self.assertEqual((ci["originalCI"]["base"], ci["originalCI"]["head"]), (self.old, self.verified))
        self.assertEqual(set(ci["originalCI"]["runs"]), {"4"})
        if self.pull["headRefOid"] == self.current:
            self.assertEqual((ci["mergedCI"]["base"], ci["mergedCI"]["head"]), (self.after, self.current))
            self.assertEqual(set(ci["mergedCI"]["runs"]), {"7", "8"})
        else:
            self.assertNotIn("mergedCI", ci)
        self.assertNotIn("old passed", json.dumps(job))
        check = json.loads(schema.read_text())["properties"]["checks"]["items"]
        self.assertEqual(check["properties"]["id"]["enum"], state["criteria"])
        invalid = dict(id="AC1, AC2", command="python -B probe.py", result="head passed")
        self.assertFalse(w.providers.validate_result(invalid, check))
        return self.result("head passed"), [], folder / "fake"

    @staticmethod
    def event(kind, before, after):
        return dict(__typename=kind + "RefForcePushedEvent", id=kind,
                    beforeCommit=dict(oid=before), afterCommit=dict(oid=after))

    def timeline(self, *args):
        self.assertEqual(args[:2], ("api", "graphql"))
        self.assertIn(f"number={self.witness}", args)
        pr = dict(state="MERGED", isCrossRepository=False, baseRefName="main", baseRefOid=self.after,
                  headRefOid=self.current, timelineItems=dict(nodes=self.events, pageInfo=dict(hasNextPage=False)))
        return dict(data=dict(repository=dict(pullRequest=pr)))

    def runs(self, base, head, ids):
        checks, runs, rollup = [], [], []
        for rid in ids:
            job = rid * 10
            url = f"https://github.com/{self.remote}/actions/runs/{rid}/job/{job}"
            success = dict(status="completed", conclusion="success", head_sha=head)
            runs.append(dict(**success, id=rid, run_attempt=1, head_branch=self.branch,
                             head_repository=dict(full_name=self.remote), check_suite_id=rid,
                             path=".github/workflows/test.yml", display_title=f"PR 2 at {base}..{head}",
                             event="pull_request"))
            self.responses[f"/actions/runs/{rid}/jobs?filter=latest&per_page=100"] = dict(
                total_count=1, jobs=[dict(**success, id=job, name="Suite", html_url=url, run_id=rid, run_attempt=1)])
            checks.append(dict(**success, id=job, name="Suite", app=dict(slug="github-actions"),
                               details_url=url, check_suite=dict(id=rid)))
            rollup.append(dict(name="Suite", detailsUrl=url, status="COMPLETED", conclusion="SUCCESS"))
        self.responses[f"/actions/workflows/test.yml/runs?event=pull_request&head_sha={head}&per_page=100"] = dict(
            total_count=len(ids), workflow_runs=runs)
        self.responses[f"/commits/{head}/check-runs?per_page=100"] = dict(total_count=len(ids), check_runs=checks)
        return rollup

    def invoke(self, retry=None):
        args = ["run.py", "recover-merge", self.key, str(self.witness)]
        if retry:
            args.extend(["--retry-stage", retry])
        with patch.object(sys, "argv", args):
            w.main()
        return scheduler.read(self.folder)

    def normal_merge(self, *, publish_merge=True, review_base=None):
        self.merge_sha = self.merge(self.old, self.verified)
        w.git("branch", self.branch, self.verified)
        target = self.merge_sha if publish_merge else self.old
        w.git("push", "origin", target + ":refs/heads/main", self.branch)
        tree = self.root / "repo-worktrees" / self.key
        w.git("worktree", "add", str(tree), self.branch)
        os.chdir(tree)
        self.state = self.publication(tree, review_base=review_base)
        rollup = self.runs(self.old, self.verified, [5, 4])
        runs = f"/actions/workflows/test.yml/runs?event=pull_request&head_sha={self.verified}"
        self.responses[runs + "&per_page=1"] = dict(
            workflow_runs=self.responses[runs + "&per_page=100"]["workflow_runs"][:1])
        self.responses["/actions/runs/5/attempts/1/jobs"] = self.responses[
            "/actions/runs/5/jobs?filter=latest&per_page=100"]
        self.pull = dict(state="MERGED", headRefName=self.branch, baseRefName="main",
                         baseRefOid=self.old, headRefOid=self.verified, isCrossRepository=False,
                         autoMergeRequest=None, url=self.state["url"], title=self.subject, body=self.body,
                         mergeCommit=dict(oid=self.merge_sha), statusCheckRollup=rollup)

    def reconcile_merge(self):
        with patch.object(sys, "argv", ["run.py", "reconcile-merge", self.key]):
            w.main()
        return scheduler.read(self.folder)

    def test_merge_notification_confirms_existing_linear_completion(self):
        self.normal_merge(review_base=self.old)
        with patch.dict(self.pull, state="OPEN"), self.assertRaisesRegex(RuntimeError, "has not reported"):
            self.reconcile_merge()
        self.assertEqual(scheduler.read(self.folder)["phase"], "publish")
        self.assertEqual(scheduler.read(self.folder)["blocker"]["category"], "merge")
        final = self.reconcile_merge()
        self.assertEqual(final["phase"], "done")
        self.assertEqual(final["mergeSHA"], self.merge_sha)
        self.assertEqual(final["approval"], self.state["approval"])
        self.assertNotIn("blocker", final)
        self.assertEqual(final, self.reconcile_merge())
        self.worker.assert_not_called()
        self.archive.assert_not_called()
        steps = [e for e in w.telemetry.events(self.folder) if e["event"] == "reconciliation_step"]
        self.assertTrue(any(e["outcome"] == "blocked" and e["category"] == "merge" for e in steps))
        self.assertTrue(all(e["durationMs"]["value"] >= 0 for e in steps))

    def test_merge_notification_recovers_an_interrupted_tracker_update(self):
        self.normal_merge()
        self.ticket["state"] = dict(name="In Progress", type="started")
        self.ticket["team"] = dict(states=dict(nodes=[dict(name="Done", type="completed", id="done")]))

        def update(_query, **values):
            self.assertEqual(values["state"], "done")
            self.ticket["state"] = dict(name="Done", type="completed")
            raise RuntimeError("Lost tracker response")

        with patch.object(w, "linear", side_effect=update) as linear:
            with self.assertRaisesRegex(RuntimeError, "Lost tracker response"):
                self.reconcile_merge()
            self.assertEqual(scheduler.read(self.folder)["pendingStatus"], "Done")
            final = self.reconcile_merge()
            self.assertEqual(final["phase"], "done")
            self.assertEqual(final["mergeSHA"], self.merge_sha)
            linear.assert_called_once()
        self.worker.assert_not_called()
        self.archive.assert_not_called()

    def test_configured_verification_scans_before_starting_the_archive(self):
        self.normal_merge(publish_merge=False)
        self.ticket["state"] = dict(name="In Progress", type="started")
        for name in ("number", "verified", "local", "localDigest"):
            self.state.pop(name)
        self.state["phase"] = "verification"
        w.save(self.folder, self.state)
        self.scan.side_effect = w.stages.StageFailed("Scan fixture failed")
        with patch.object(sys, "argv", ["run.py", "resume", self.key]), self.assertRaisesRegex(
                RuntimeError, "Scan fixture failed"):
            w.main()
        self.assertEqual(scheduler.read(self.folder)["phase"], "verification")
        self.archive.assert_not_called()
        self.worker.assert_not_called()

    def test_configured_archive_reuses_completed_execution_after_approval_changes(self):
        self.normal_merge()
        s = self.state
        ledger = w.stages.Recovery(self.folder, s, w.save, w.redact)
        first, _ = w.run_host_checks(s, ledger, s["paths"])
        s.update(approval="new approval", approvedDecision="new seal")
        second, _ = w.run_host_checks(s, ledger, s["paths"])
        self.assertEqual(second, first)
        self.archive.assert_not_called()
        with patch.object(w, "archive_environment", return_value="changed runner"), w.archive_batch():
            third, _ = w.run_host_checks(s, ledger, s["paths"])
        self.assertNotEqual(third["inputDigest"], second["inputDigest"])
        self.archive.assert_called_once()

    def test_target_rewritten_after_merge(self):
        self.history()
        with patch.dict(self.events[0], beforeCommit=dict(oid=self.old)), self.assertRaisesRegex(
                RuntimeError, "Unrelated target"):
            recovery.lineage(self.state, self.pull, self.witness, self.merge_sha)
        with self.assertRaisesRegex(RuntimeError, "Commit changed"):
            scheduler.worker(self.folder.parent, SimpleNamespace(action="reconcile", key=self.key))
        blocked = scheduler.read(self.folder)
        self.assertEqual(blocked["phase"], "publish")
        self.assertEqual(blocked["blocker"]["category"], "evidence")
        self.assertIn("recover-merge EX-1", blocked["blocker"]["action"])
        final = self.invoke()
        self.assertEqual((final["phase"], final["status"]), ("done", "Done"))
        self.assertNotIn("blocker", final)
        self.assertEqual(final["mergeSHA"], self.after)
        proof = final["rewriteEvidence"]
        self.assertEqual(proof["prMerge"], self.before)
        self.assertEqual(proof["originalCI"]["head"], self.verified)
        self.assertNotIn("mergedCI", proof)
        self.assertEqual(proof["head"], self.current)
        self.assertEqual(recovery.confirmed_merge(self.folder, final), self.after)
        for key in ("approval", "approvedDecision", "decision", "head", "verified", "base", "local",
                    "stages", "sessions", "verification", "delivery", "prEvidence"):
            self.assertEqual(self.state[key], final[key])
        self.assertEqual(self.invoke(), final)
        self.worker.assert_called_once()
        self.assertEqual([call.args[0]["head"] for call in self.scan.call_args_list], [self.current, self.after])

    def test_head_rewritten_before_merge_checks_every_run_and_both_archives(self):
        self.history(changed_pr=True)
        final = self.invoke()
        proof = final["rewriteEvidence"]
        self.assertEqual(proof["mergedCI"]["base"], self.after)
        self.assertEqual(set(proof["mergedCI"]["runs"]), {"7", "8"})
        self.assertEqual(set(proof["originalCI"]["runs"]), {"4"})
        self.assertEqual(final["mergeSHA"], self.merge_sha)
        ledger = scheduler.read(self.folder / "merge-recovery")
        self.assertEqual(recovery.completed(ledger, "archive-merge")["aggregated_output"].strip(),
                         "integration passed")
        self.assertEqual(recovery.completed(ledger, "archive-units")["aggregated_output"].strip(), "head passed")
        self.assertEqual(recovery.completed(ledger, "verification-review")["local"]["head"], self.current)
        with self.assertRaisesRegex(RuntimeError, "Unexpected merge archive"):
            w.archive_units(self.merge_sha, config=w.project_contract(final), merge_parent=self.old)

    def test_rejects_ambiguous_or_incomplete_hosted_history(self):
        self.history(changed_pr=True)
        rollup = self.pull["statusCheckRollup"]
        check_page = self.responses[f"/commits/{self.current}/check-runs?per_page=100"]
        jobs = self.responses["/actions/runs/7/jobs?filter=latest&per_page=100"]
        runs = self.responses[
            f"/actions/workflows/test.yml/runs?event=pull_request&head_sha={self.current}&per_page=100"]
        for obj, delta in [
            (runs, dict(total_count=3)), (runs["workflow_runs"][0], dict(conclusion="failure")),
            (runs["workflow_runs"][1], dict(path=".github/workflows/other.yml")),
            (runs["workflow_runs"][0], dict(display_title=f"PR 2 at {self.old}..{self.current}")),
            (jobs, dict(jobs=jobs["jobs"] * 2, total_count=2)), (jobs["jobs"][0], dict(run_attempt=2)),
            (check_page["check_runs"][1], dict(status="queued")),
            (check_page["check_runs"][0], dict(head_sha=self.verified)),
            (check_page["check_runs"][0], dict(app=dict(slug="other"))),
            (rollup[0], dict(conclusion="SKIPPED")), (rollup[1], dict(detailsUrl=rollup[0]["detailsUrl"])),
        ]:
            with self.subTest(delta=delta), patch.dict(obj, delta), self.assertRaises(RuntimeError):
                recovery.hosted(self.state, self.after, self.current, rollup)
        with self.assertRaisesRegex(RuntimeError, "rollup"):
            recovery.hosted(self.state, self.after, self.current, rollup[:1])
        # Successful replacement checks cannot repair absent original checks.
        old = self.responses[f"/commits/{self.verified}/check-runs?per_page=100"]
        old.update(total_count=0, check_runs=[])
        with self.assertRaisesRegex(RuntimeError, "hosted evidence"):
            self.invoke()
        self.assert_unconfirmed()
        self.worker.assert_not_called()

    def assert_unconfirmed(self):
        saved = scheduler.read(self.folder)
        self.assertEqual(saved["phase"], "publish")
        self.assertEqual(saved["transitions"], self.state["transitions"])
        self.assertNotIn("mergeSHA", saved)
        self.assertNotIn("rewriteEvidence", saved)
        self.assertEqual(saved["stages"], self.state["stages"])
        self.assertEqual(saved["approval"], self.state["approval"])

    def test_unrelated_rewrite_or_wrong_parents_cannot_release_a_dependency(self):
        self.history(changed_pr=True)
        self.events.append(self.events[0])
        with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
            recovery.timeline(self.state, self.witness)
        self.events.pop()
        with patch.dict(self.events[1], beforeCommit=dict(oid=self.old)), self.assertRaisesRegex(
                RuntimeError, "branch rewrite"):
            recovery.timeline(self.state, self.witness)
        with patch.dict(self.pull, baseRefOid=self.old), self.assertRaisesRegex(RuntimeError, "coordinates"):
            recovery.lineage(self.state, self.pull, self.witness, self.merge_sha)
        commit = self.responses["/commits/" + self.merge_sha]
        with patch.dict(commit, parents=commit["parents"][::-1]), self.assertRaisesRegex(RuntimeError, "ordered"):
            recovery.lineage(self.state, self.pull, self.witness, self.merge_sha)
        with self.assertRaisesRegex(RuntimeError, "merge-base"):
            recovery.lineage(self.state, self.pull, self.witness, self.base)
        self.assert_unconfirmed()

    def test_same_paths_with_extra_code_are_not_equivalent(self):
        self.current = self.change(self.base, "unapproved\nticket\n")
        self.history()
        with self.assertRaisesRegex(RuntimeError, "replay exactly"):
            self.invoke()
        self.assert_unconfirmed()
        self.archive.assert_not_called()

    def test_original_controls_still_apply(self):
        self.history()
        for obj, delta, error in [
            (self.state, dict(approval="0" * 64), "stale approval"),
            (self.state, dict(approvedDecision="different"), "Tier changed"),
            (self.state, dict(armed=True), "manual Guarded"),
            (self.state, dict(worktree=str(self.root)), "checkout"),
            (self.ticket, dict(title="new requirement"), "ticket inputs"),
            (self.ticket, dict(state=dict(name="In Progress", type="started")), "status"),
            (self.pull, dict(body="edited"), "PR evidence changed"),
            (self.pull, dict(state="OPEN"), "Unexpected merged PR"),
            (self.pull, dict(isCrossRepository=True), "Unexpected merged PR"),
            (self.state["stages"]["verification-scan"], dict(status="failed"), "scan evidence"),
            (self.state["stages"]["archive-units"], dict(resultDigest="wrong"), "archive-units"),
            (self.state, dict(localDigest="wrong"), "verification evidence"),
        ]:
            with self.subTest(delta=delta), patch.dict(obj, delta), self.assertRaisesRegex(RuntimeError, error):
                recovery.snapshot(self.folder, self.state, self.witness)
        Path("unrelated").write_text("user edit")
        with self.assertRaisesRegex(RuntimeError, "outstanding changes"):
            self.invoke()
        self.assertEqual(Path("unrelated").read_text(), "user edit")
        self.assert_unconfirmed()
        self.archive.assert_not_called()

    def test_failed_verification_requires_named_retry_and_new_scans(self):
        self.history()
        self.worker.side_effect = lambda *args: (self.result("old passed"), [], Path("fake"))
        with self.assertRaisesRegex(RuntimeError, "unverified evidence"):
            self.invoke()
        self.assert_unconfirmed()
        saved = scheduler.read(self.folder)
        self.assertEqual(saved["blocker"]["action"], "recover-merge EX-1 3 --retry-stage verification-review")
        self.assertEqual(self.scan.call_count, 2)
        count = self.archive.call_count
        self.worker.side_effect = self.review
        with self.assertRaisesRegex(RuntimeError, "verification-review"):
            self.invoke()
        self.worker.assert_called_once()
        final = self.invoke("verification-review")
        self.assertEqual(self.archive.call_count, count)
        self.assertEqual(self.worker.call_count, 2)
        self.assertEqual(final["phase"], "done")

    def test_failed_integrated_scan_stops_before_review_and_rechecks_both_ranges(self):
        self.history(changed_pr=True)
        self.scan.side_effect = [dict(checkedAt=1), RuntimeError("failed scan")]
        with self.assertRaisesRegex(RuntimeError, "failed scan"):
            self.invoke()
        self.assert_unconfirmed()
        self.worker.assert_not_called()
        count = self.archive.call_count
        self.scan.side_effect = None
        final = self.invoke()
        self.assertEqual(self.archive.call_count, count)
        self.worker.assert_called_once()
        self.assertEqual(self.scan.call_count, 4)
        self.assertEqual([r["checkedAt"] for r in final["rewriteEvidence"]["verification"]["scans"]], [123, 123])
        self.assertEqual(final["phase"], "done")

    def test_check_drift_during_review_keeps_original_approval(self):
        self.history()

        def change_rollup(*args):
            self.pull["statusCheckRollup"][0]["conclusion"] = "FAILURE"
            return self.review(*args)

        self.worker.side_effect = change_rollup
        with self.assertRaisesRegex(RuntimeError, "rollup"):
            self.invoke()
        self.worker.assert_called_once()
        self.assert_unconfirmed()

    def test_merge_archive_failure_and_interrupted_transition_are_recoverable(self):
        self.history(changed_pr=True)
        self.archive.side_effect = w.stages.StageFailed("merge archive failed", category="test-failure")
        with self.assertRaisesRegex(RuntimeError, "merge archive failed"):
            self.invoke()
        self.worker.assert_not_called()
        self.assert_unconfirmed()
        self.assertEqual(scheduler.read(self.folder)["blocker"]["action"], "recover-merge EX-1 2 --retry-stage archive-merge")
        self.archive.side_effect = None
        with patch.object(w, "record_transition", side_effect=OSError("interrupted")), self.assertRaisesRegex(
                RuntimeError, "interrupted"):
            self.invoke("archive-merge")
        self.assert_unconfirmed()
        self.assertEqual(scheduler.read(self.folder)["blocker"]["action"], "recover-merge EX-1 2")
        self.assertEqual(self.invoke()["phase"], "done")
        self.worker.assert_called_once()

    def test_dependent_rechecks_the_sealed_ledger_and_uses_current_main(self):
        self.history()
        self.invoke()
        os.chdir(self.repo)
        request = SimpleNamespace(key="EX-2", auto_merge=False, parallel=2, launcher_base=self.merge_sha)
        dependent = self.folder.parent / request.key
        dependent.mkdir()
        self.ticket.update(identifier=request.key, state=dict(name="Ready for AI", type="unstarted"),
                           team=dict(key="EX", states=dict(nodes=[
                               dict(name=name, type=kind) for name, kind in
                               zip(w.project.LINEAR_STATES, ("unstarted", "started", "completed"))])),
                           inverseRelations=dict(nodes=[dict(type="blocks", issue=dict(
                               identifier=self.key, state=dict(type="completed")))]))
        scheduler.queued(dependent, request, {})
        self.assertEqual(scheduler.read(dependent)["merges"], [self.merge_sha])
        ledger = self.folder / "merge-recovery"
        w.save(ledger, dict(scheduler.read(ledger), head=self.old))
        scheduler.queued(dependent, request, {})
        blocked = scheduler.read(dependent)
        self.assertEqual(blocked["phase"], "queued")
        self.assertEqual(blocked["waiting"], [self.key])
        self.assertIn("Recovered verification changed", blocked["dependencyRecovery"][0])
