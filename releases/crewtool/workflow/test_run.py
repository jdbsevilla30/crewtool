"""Local integration tests. No live issue, model, push or PR."""

import hashlib
import json
import io
from contextlib import redirect_stdout
import os
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from types import SimpleNamespace
import run as w
import scheduler


def command_event(command, output, code=0):
    return dict(type="item.completed", item=dict(type="command_execution",
                command=command, status="completed", exit_code=code, aggregated_output=output))


def unit_result(head, output="1 passed\n"):
    return dict(command_event("npm test", output)["item"], head=head)


def handoff(**overrides):
    return dict(dict(inspected=[], dependencies=[], symbols=[], decisions=[], components=[],
                     expansion="", blocker="", resolution=""), **overrides)


def hosted_fixture(base, head, config=None, *, repo="test/example"):
    workflow = config.workflow if config else "conventions.yml"
    names = config.jobs if config else ("conventions", "Automated tests")
    jobs = [dict(name=name, run_id=42, head_sha=head, status="completed", conclusion="success",
                 html_url=f"https://github.com/{repo}/actions/runs/42/job/{i}")
            for i, name in enumerate(names, 1)]
    checks = [dict(name=j["name"], detailsUrl=j["html_url"], status="COMPLETED",
                   conclusion="SUCCESS") for j in jobs]
    run = dict(id=42, event="pull_request", head_sha=head, status="completed",
               conclusion="success", display_title=f"PR 1 at {base}..{head}")
    if config:
        run.update(path=w.project.WORKFLOWS + workflow, run_attempt=2)
        for job_id, job in enumerate(jobs, 1):
            job.update(id=job_id)
    responses = {
        f"/actions/workflows/{workflow}/runs?event=pull_request&head_sha={head}&per_page=1":
            dict(workflow_runs=[run]),
        ("/actions/runs/42/attempts/2/jobs" if config else "/actions/runs/42/jobs?filter=latest"):
            dict(total_count=len(jobs), jobs=jobs),
        "/commits/merge": dict(sha="merge", parents=[dict(sha=base), dict(sha=head)]),
    }
    return checks, responses


class ConfiguredHostedReview(unittest.TestCase):
    def test_configured_archive_checks_reach_review_and_resume_independently(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        w.git("init", "-b", "main")
        w.git("config", "user.name", "Fixture")
        w.git("config", "user.email", "fixture@example.test")
        w.git("config", "commit.gpgsign", "false")
        Path("probe").write_text("old", encoding="utf8")
        w.git("add", "probe")
        w.git("commit", "-m", "Fixture baseline")
        baseline = w.head()
        Path("probe").write_text("new", encoding="utf8")
        Path("compare.py").write_text(
            "import os\nfrom pathlib import Path\n"
            "assert Path(os.environ['CREWTOOL_BASELINE'], 'probe').read_text() == 'old'\n"
            "assert Path('probe').read_text() == 'new'\n"
            "assert 'LINEAR_API_KEY' not in os.environ\nprint('comparison passed')\n", encoding="utf8")
        Path(".crewtool").mkdir()
        Path(".github/workflows").mkdir(parents=True)
        Path(".github/workflows/checks.yml").write_text("on: pull_request\n", encoding="utf8")
        Path(w.project.MANIFEST).write_text(json.dumps({
            "test": ["python", "-B", "-c", "print('suite passed')"],
            "workflow": "checks.yml",
            "jobs": ["Crewtool tests"],
            "checks": {
                "standalone": {"command": ["python", "-B", "-c", "print('standalone passed')"]},
                "comparison": {"command": ["python", "-B", "compare.py"], "baseline": baseline, "required": False},
                "unselected": {"command": ["python", "-B", "unselected.py"], "required": False},
            },
        }), encoding="utf8")
        w.git("add", ".")
        w.git("commit", "-m", "Fixture check contract")
        head = w.head()
        config = w.project.load(head)
        state = dict(key="EX-1", head=head, base=head, auto=False, worktree=str(Path.cwd()), approval="approved",
                     approvedDecision="decision", phase="verification", decision=dict(tier="guarded", reason="Fixture"),
                     version="approved", criteria=["AC1"], plan=dict(archiveChecks=["comparison"], impact="logic",
                         reason="Fixture", hosted=True, units=True, interaction="", render=""))
        folder = Path(".git")
        calls = []
        run_archive = w.archive_units

        def archive(revision, *args, **kwargs):
            check = kwargs.get("check")
            name = check.name if check else "units"
            if check and name == "comparison" and name not in calls:
                calls.append(name)
                raise w.stages.StageFailed("Fixture timeout", category="timeout")
            calls.append(name)
            return run_archive(revision, *args, **kwargs)

        with (patch.dict(os.environ, CREWTOOL_PROFILE="configured", LINEAR_API_KEY="fixture"),
              patch.object(w, "project_contract", return_value=config),
              patch.object(w, "selection", return_value="guarded"),
              patch.object(w, "archive_units", side_effect=archive),
              patch.object(w.implementation, "discovery", return_value={}),
              patch.object(w.implementation, "reusable_checks", return_value=[])):
            ledger = w.stages.Recovery(folder, state, lambda *_: None, w.redact)
            with self.assertRaisesRegex(RuntimeError, "Fixture timeout"):
                w.run_host_checks(state, ledger, ["probe"])
            ledger = w.stages.Recovery(folder, state, lambda *_: None, w.redact, "archive-check-comparison")
            self.assertTrue(w.retry_stage_allowed("verification", "archive-check-comparison"))
            units, supplements = w.run_host_checks(state, ledger, ["probe"])
            self.assertEqual(calls, ["units", "standalone", "comparison", "comparison"])
            ticket = dict(identifier="EX-1", url="fixture", state=dict(name="In Progress"))
            job, _, _ = w.worker_job(folder, state, ticket, "AC1 fixture", draft=None,
                                    units=units, supplements=supplements)
            self.assertEqual([entry["name"] for entry in job["archiveChecks"]], ["standalone", "comparison"])
            self.assertEqual(job["archiveChecks"][1]["baseline"], baseline)
            result = dict(report="Fixture", checks=[dict(
                id="AC1", command=entry["command"], result=entry["aggregated_output"].strip())
                for entry in (units, *supplements)])
            with self.assertRaisesRegex(RuntimeError, "Missing or stale"):
                w.verify_checks(state, result, [], units, supplements[:-1])
            state["criteria"].append("AC2")
            result["checks"].append(dict(id="AC2", command=units["command"], result="archive-receipt"))
            w.verify_checks(state, result, [], units, supplements)
            first, second = result["local"]["checks"][0], result["local"]["checks"][-1]
            self.assertEqual(first["outputDigest"], second["outputDigest"])
            self.assertEqual(second["receipt"]["cwd"], config.cwd)
            self.assertTrue(w.local_host_evidence(state, result["local"], "guarded", ["probe"]))
            result["local"]["checks"][-1]["inputDigest"] = "stale"
            self.assertFalse(w.local_host_evidence(state, result["local"], "guarded", ["probe"]))

    def test_merge_event_bounds_the_same_target_wake_batch(self):
        with tempfile.TemporaryDirectory() as temporary:
            common = Path(temporary).resolve()
            root = common / "ticket-runs"
            key, repo, target = "EX-7", "fixture/project", "trunk"
            queued = dict(phase="queued", repo=repo, dependencies=[key], waiting=[key])
            eligible = [f"EX-{n + 10}" for n in range(scheduler.MERGE_WAKE_LIMIT + 1)]
            fixtures = dict.fromkeys(eligible, queued)
            fixtures.update({"EX-1": dict(queued, target="main"), "EX-2": dict(queued, waiting=[]),
                             "EX-3": dict(queued, repo="other/project"),
                             key: dict(key=key, phase="done", repo=repo, target=target, parallel=10)})
            for name, state in fixtures.items():
                folder = root / name
                folder.mkdir(parents=True)
                w.save(folder, state)
            corrupt = root / "EX-4"
            corrupt.mkdir()
            (corrupt / "state.json").write_text("{", encoding="utf8")
            request = SimpleNamespace(action="reconcile-merge", keys=[key], parallel=2)
            output = io.StringIO()
            with (patch.object(w, "git", return_value=str(common)),
                  patch.object(scheduler, "dispatch", side_effect=[None, FileExistsError("busy")]) as dispatch,
                  redirect_stdout(output)):
                scheduler.schedule(request)
            self.assertIn("Confirmed complete", output.getvalue())
            self.assertIn("unreadable checkpoint", output.getvalue())
            self.assertIn("Dependent processing deferred", output.getvalue())
            first, second = [call.args for call in dispatch.call_args_list]
            self.assertEqual([job.key for job in first[1]], [key])
            self.assertEqual([(job.key, job.action) for job in second[1]],
                             [(name, "wake") for name in eligible[:-1]])
            self.assertEqual(second[2], 2)

    def test_selected_job_controls_observation(self):
        config = SimpleNamespace(workflow="crewtool-checks.yml", jobs=("Crewtool tests",))
        for case in ("two runs", "stale failure", "selected failure", "failed job", "stale base",
                     "superseded", "wrong workflow", "wrong job", "duplicate check", "duplicate job"):
            with self.subTest(case=case):
                checks, responses = hosted_fixture("base", "head", config)
                result = responses["/actions/runs/42/attempts/2/jobs"]
                job = result["jobs"][0]
                run = next(iter(responses.values()))["workflow_runs"][0]
                checks.insert(0, dict(checks[0], detailsUrl=job["html_url"].replace("/42/", "/41/")))
                if case == "stale failure":
                    checks[0]["conclusion"] = "FAILURE"
                elif case == "selected failure":
                    checks[1]["conclusion"] = "FAILURE"
                elif case == "failed job":
                    job["conclusion"] = "failure"
                elif case == "stale base":
                    run["display_title"] = "PR 1 at old..head"
                elif case == "wrong workflow":
                    run["path"] = ".github/workflows/other.yml"
                elif case == "wrong job":
                    job["id"] += 1
                elif case == "duplicate check":
                    checks.append(dict(checks[1]))
                elif case == "duplicate job":
                    result["jobs"].append(dict(job))
                    result["total_count"] += 1
                state = dict(key="EX-1", auto=False, prEvidence=w.digest("review"), repo="test/example",
                             verified="head", head="head", target="main", base="base", number=1)
                pr = dict(title="fix(app): label (EX-1)", body="review", url="pull/1", state="MERGED",
                          autoMergeRequest=None, isCrossRepository=False, baseRefName="main",
                          headRefOid="head", mergeCommit=dict(oid="merge"), statusCheckRollup=checks)
                def response(_, path):
                    result = responses[path]
                    if case == "superseded" and path.endswith("/jobs"):
                        responses[next(iter(responses))] = dict(workflow_runs=[dict(run, run_attempt=3)])
                    return result

                with (patch.object(w, "project_contract", return_value=config),
                      patch.object(w, "api", side_effect=response),
                      patch.object(w, "save"), patch("sys.stdout")):
                    if case in ("two runs", "stale failure"):
                        w.observe(None, state, snapshot=pr)
                        self.assertEqual(state["phase"], "closing")
                        self.assertEqual(state["ci"], {"Crewtool tests": "SUCCESS"})
                    else:
                        with self.assertRaisesRegex(RuntimeError, "revision evidence"):
                            w.observe(None, state, snapshot=pr)
                        self.assertNotIn("mergeSHA", state)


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
                w.verify_checks(state, result, [event["item"] for event in events], unit_result(state["head"]))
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
            forged = [command_event("npm test", "12 passed")["item"]]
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
        route = w.routing.Route("chatgpt", "fixture", "low")
        adapter = route.adapter
        for phase in ("implementation", "planning", "verification", "delivery"):
            args = adapter.args("native", tree, phase == "implementation", route, tree / "schema.json")
            expected = "workspace-write" if phase == "implementation" else "read-only"
            self.assertEqual(args[args.index("--sandbox") + 1], expected)
            self.assertIn('approval_policy="never"', args)
            if os.name == "nt":
                self.assertIn('windows.sandbox="unelevated"', args)
        help_text = ("--json --ephemeral --ignore-user-config --sandbox --no-subagents --output-schema "
                     "--config --disable --model --cd")
        responses = [
            SimpleNamespace(returncode=0, stdout=help_text),
            SimpleNamespace(returncode=0, stdout=str(tree.parent)),
        ]
        with patch.object(w.providers, "probe", side_effect=responses):
            self.assertRaisesRegex(RuntimeError, "preflight", adapter.preflight, "native", {}, tree, route)

    def test_named_observations_survive_long_output(self):
        output = "  Passed T08_Example [2 ms]\nTotal tests: 1\n" + "workflow\n" * 100
        preview = w.archive_preview(unit_result("head", output))
        self.assertIn("  Passed T08_Example [2 ms]", preview["lines"])
        self.assertEqual(preview["outputDigest"], w.digest(output))

    def test_archive_preview_keeps_exact_distinct_observations(self):
        lines = ["  Passed case A [2 ms]", "  Passed case B [3 ms]", "2 passed"]
        output = (lines[0] + "\n\n") * 300 + "\n".join(lines) + "\n"
        preview = w.archive_preview(unit_result("head", output))
        self.assertEqual(preview["lines"], lines)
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
            ("archive", b"Invalid git revision", "infrastructure"),
            ("ci", b"Install failed", "environment"),
            ("ci", b"npm ERR! ECONNRESET", "infrastructure"),
            ("test", b"Unable to resolve SDK", "unclassified"),
            ("test", b"Failed: 1, Passed: 3", "test-failure"),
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

    def test_archive_batch_reuses_setup_and_isolates_command_outputs(self):
        def execute(args, **kwargs):
            source = kwargs["cwd"]
            if args[1] == "archive":
                with w.zipfile.ZipFile(args[-2], "w") as files:
                    files.comment = b"head"
                    files.writestr("package-lock.json", "{}")
            elif args[1] == "ci":
                (source / "installed").touch()
            else:
                self.assertTrue((source / "installed").is_file())
                self.assertFalse((source / "generated").exists())
                (source / "generated").touch()
            return SimpleNamespace(returncode=0, stdout=b"passed\n")

        with patch.object(w, "head", return_value="head"), patch.object(w.shutil, "which", return_value="npm"), \
                patch.object(w.stages, "check_private_storage") as storage, \
                patch.object(w.subprocess, "run", side_effect=execute) as commands, w.archive_batch():
            for script in ("test", "build", "test:client"):
                w.archive_units("head", script)
        self.assertEqual([call.args[0][1] for call in commands.call_args_list],
                         ["archive", "ci", "test", "run", "run"])
        storage.assert_called_once()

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
            observations = [command_event(c, key)["item"] for c in commands]
            self.assertEqual(state["approval"], state["version"])
            self.assertEqual(w.selection(state), tier)
            if tier == "ui-only":
                self.assertRaises(RuntimeError, w.verify_checks, state, result, observations[:1])
            if tier == "ui-only":
                w.verify_checks(state, result, observations)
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
    def setUp(self):
        allowance = patch.dict(w.execution.DEFAULTS, plans=5)
        allowance.start()
        self.addCleanup(allowance.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.primary = Path(tmp.name).resolve() / "repo"
        self.primary.mkdir()
        os.chdir(self.primary)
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
        self.ui = False
        self.label = Path("src/Reporting/Client/main.tsx")
        self.label.parent.mkdir(parents=True)
        self.label.write_text("<h1>Old</h1>")
        w.git("add", ".")
        w.git("commit", "-m", "base")
        w.git("remote", "add", "origin", "https://github.com/test/example.git")
        w.git("update-ref", "refs/remotes/origin/main", w.head())
        self.folder = self.primary / ".git/ticket-runs/EX-1"
        self.remote = self.primary.parent / "remote.git"
        w.git("clone", "--bare", ".", str(self.remote))
        w.git("remote", "set-url", "--push", "origin", "https://github.com/test/example.git")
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
            team=dict(key="EX", states=dict(nodes=[dict(name="Ready for AI", type="unstarted", id="r"),
                                                   dict(name="In Progress", type="started", id="i"),
                                                   dict(name="Done", type="completed", id="d")])),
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
            if args[0] not in ("fake", "fake-claude"):
                return real(args, **kw)
            claude = args[0] == "fake-claude"
            self.assertIn("--no-session-persistence" if claude else "--ephemeral", args)
            self.assertNotIn("LINEAR_API_KEY", kw["env"])
            job = json.loads(kw["stdin"].read().decode().splitlines()[-1])
            if hasattr(self, "jobs"):
                self.jobs.append((job, args))
            if job["phase"] != "planning":
                self.assertNotIn("comments", job["ticket"])
                self.assertEqual(job["ticket"]["state"]["name"], "In Progress")
            self.modes.append(job["autoMerge"])
            phase = job["phase"]
            if phase == "verification":
                if claude:
                    self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
                else:
                    self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                if self.ui or job.get("localSuite") == "focused":
                    self.assertNotIn("archiveUnits", job)
                else:
                    self.assertEqual(job["archiveUnits"]["head"], job["head"])
                    self.assertIn("1 passed", job["archiveUnits"]["lines"])
            self.events.append(phase)
            path = self.label if self.ui else getattr(self, "target", Path("edit.txt"))
            observations = ({"render": "New heading visible", "click": "Navigation works"}
                            if self.ui else {"npm test": "1 passed"})
            if job.get("localSuite") == "focused":
                observations = {item["command"]: "1 passed" for item in job["archiveChecks"]}
            extra_events = []
            notes = None
            if getattr(self, "checkpoint_probe", False) and phase != "planning":
                notes = handoff(inspected=["AGENTS.md"], dependencies=["dep.txt"],
                                symbols=["validate"], decisions=["Preserve input"], components=["import"])
                if phase == "verification":
                    first = "git show HEAD:dep.txt"
                    second = "git show HEAD:edit.txt"
                    observations.update({first: "dependency", second: "approved"})
                    if phase == self.failed_phase:
                        extra_events = [command_event(first, "dependency\n"), command_event(second, "", 1)]
                        notes.update(blocker="environment", resolution="Restore the test runner.")
                    else:
                        extra_events = [command_event(second, "approved\n")]
            if job.get("reviewDraft"):
                self.assertEqual(phase, "implementation")
                self.assertEqual(args[args.index("--permission-mode" if claude else "--sandbox") + 1],
                                 "dontAsk" if claude else "read-only")
                self.assertEqual(job["context"]["draftPaths"], ["edit.txt"])
            elif phase == "implementation":
                path.write_text("<h1>New</h1>" if self.ui else getattr(self, "edit", "approved"))
            msg = json.dumps(
                dict(
                    ok=phase != self.failed_phase, report="AC1 report " + phase + {
                        "implementation": "\nCommit: test(workflow): add fixture (EX-1)",
                        "verification": "\nChangelog: skip - fixture only",
                        "planning": getattr(self, "plan_update", ""),
                    }.get(phase, ""), paths=[] if phase == "delivery" else [path.as_posix()],
                    impact="cosmetic" if self.ui else "local", reason="Local fixture",
                    hosted=False, units=False, render="render" if self.ui else "",
                    interaction="click" if self.ui else "",
                    criteria=["AC1"], checks=[dict(id="AC1", command=c, result=line)
                                             for c, line in observations.items()],
                    **({"context": notes} if notes else {})
                )
            )
            contract = json.loads(args[args.index("--json-schema") + 1] if claude
                                  else Path(args[args.index("--output-schema") + 1]).read_text())
            context = notes or (handoff(blocker="workflow", resolution="Resolve the fixture blocker.")
                                if phase == self.failed_phase else handoff())
            values = dict(json.loads(msg), escalation="", focusedScripts=[], context=context)
            msg = json.dumps({key: values[key] for key in contract["required"]})
            native_id = str(len(self.events))
            output = [
                dict(type="thread.started", thread_id=native_id),
                dict(type="item.completed", item=dict(type="agent_message", text=msg)),
                *[command_event(c, line + "\n") for c, line in observations.items() if self.ui],
                *extra_events,
                dict(type="turn.completed"),
            ]
            if claude:
                output = [
                    dict(type="system", subtype="init", session_id=native_id),
                    dict(type="result", subtype="success", is_error=False, session_id=native_id,
                         structured_output=json.loads(msg)),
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
            (w.providers.ADAPTERS["codex"], "executable", lambda: "fake"),
            (w.providers.ADAPTERS["codex"], "authenticate", lambda *args: None),
            (w.providers.ADAPTERS["codex"], "preflight", lambda *args: None),
            (w.providers.ADAPTERS["claude"], "executable", lambda: "fake-claude"),
            (w.providers.ADAPTERS["claude"], "authenticate", lambda *args: None),
            (w.providers.ADAPTERS["claude"], "preflight", lambda *args: None),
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
        events = list(w.telemetry.events(self.folder))
        self.assertEqual([event["phase"] for event in events if event["event"] == "agent_started"],
                         ["planning", "implementation", "verification"])
        kinds = {event["event"] for event in events}
        self.assertTrue({"context_discovery", "hosted_checks_observed", "test_finished"} <= kinds)
        summary = w.telemetry.summary(self.folder)
        self.assertEqual(summary["counts"]["agentInvocations"], 3)
        self.assertEqual(summary["latest"]["phase"], self.state()["phase"])
        self.assertEqual(summary["latest"]["durationMs"]["source"], "measured")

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

    def test_interruption_before_brief_pointer_preserves_the_previous_review(self):
        self.invoke()
        previous = self.state()
        self.plan_update = " with a changed criterion"
        persist = w.persist_brief

        def interrupted(folder, state, report):
            with patch.object(w, "save", side_effect=KeyboardInterrupt):
                persist(folder, state, report)

        with patch.object(w, "persist_brief", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.invoke("revise", "clarify AC1")
        mid = self.state()
        self.assertEqual(mid["briefFile"], previous["briefFile"])
        self.assertEqual(mid["version"], previous["version"])
        self.assertEqual(len(list(self.folder.glob("brief-*.md"))), 2)
        self.invoke("resume")
        self.assertNotEqual(self.state()["version"], previous["version"])
        self.assertEqual(self.events, ["planning", "planning"])

    def test_invalid_planning_result_is_retryable_without_promoting_it(self):
        valid = dict(ok=True, report="AC1 fixture", criteria=["AC1"], paths=["edit.txt"],
                     impact="local", reason="Fixture", hosted=False, units=False, render="", interaction="")
        with patch.object(w, "session", return_value=dict(valid, paths=[])):
            with self.assertRaisesRegex(RuntimeError, "Incompatible planning-review"):
                self.invoke()
        self.assertEqual(self.state()["stages"]["planning-review"]["status"], "failed")
        with patch.object(w, "session", return_value=valid):
            self.invoke("resume", retry_stage="planning-review")
        self.assertEqual(self.state()["phase"], "review")
        self.assertEqual(self.state()["plan"]["paths"], ["edit.txt"])

    def test_nonmaterial_comment_keeps_existing_approval(self):
        self.invoke()
        self.failed_phase = "verification"
        with self.assertRaises(RuntimeError):
            self.approve()
        before = self.state()
        self.issue["comments"]["nodes"].append(dict(id="ack", body="Thanks for the update!"))
        self.failed_phase = ""
        self.invoke("resume", retry_stage="verification-review")
        self.assertEqual(self.state()["approval"], before["approval"])
        self.assertEqual(self.state()["decision"], before["decision"])
        self.assertEqual(self.events.count("planning"), 1)

    def test_reviewed_discussion_with_same_brief_preserves_approval(self):
        self.invoke()
        self.failed_phase = "verification"
        with self.assertRaises(RuntimeError):
            self.approve()
        before = self.state()
        self.issue["comments"]["nodes"].append(dict(id="question", body="Can you confirm the current scope?"))
        with self.assertRaisesRegex(RuntimeError, "Linear inputs changed"):
            self.invoke("resume")
        self.invoke("revise", "Check whether the new discussion changes the brief")
        state = self.state()
        self.assertEqual(state["inputs"], before["inputs"])
        self.assertEqual(state["approval"], before["approval"])
        self.failed_phase = ""
        self.invoke("resume", retry_stage="verification-review")
        self.assertEqual(self.state()["phase"], "publish")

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
        with redirect_stdout(io.StringIO()) as output:
            self.invoke("revise", "Change the acceptance criterion")
        review = self.state()
        self.assertNotEqual(before["version"], review["version"])
        self.assertIsNone(review["approval"])
        self.assertEqual(review["head"], before["head"])
        self.assertIn("recorded guarded tier", output.getvalue())
        self.assertNotIn("choose an eligible tier", output.getvalue())
        self.failed_phase = ""
        self.invoke("approve", review["version"])
        after = self.state()
        self.assertEqual(after["decision"]["confirmedAt"], before["decision"]["confirmedAt"])
        self.assertEqual(after["stages"]["archive-units"], before["stages"]["archive-units"])
        self.assertEqual(self.archive_calls, 0)
        self.assertEqual(self.events.count("implementation"), 1)

    def test_full_suite_failure_without_attribution_does_not_rework(self):
        self.target = Path("src/Reporting/fixture.cs")
        self.invoke()
        error = w.stages.StageFailed("Failed: 1, Passed: 3", category="test-failure")
        with patch.object(w, "archive_units", side_effect=error) as archive:
            self.assertRaisesRegex(RuntimeError, "Failed: 1", self.dispatch,
                                   "approve", self.state()["version"], False, "guarded")
        archive.assert_called_once()
        state = self.state()
        self.assertNotIn("archiveRepairs", state)
        self.assertEqual(state["phase"], "verification")
        self.assertEqual(self.events, ["planning", "implementation"])

    def configure_focused_checks(self, checks):
        Path(w.verification.MANIFEST).parent.mkdir()
        Path(w.verification.MANIFEST).write_text(json.dumps(
            dict(fullSuite=False, broadPaths=["shared/*"], checks=checks)), encoding="utf8")
        scripts = {"test": "node -e \"process.exit(73)\"",
                   **{name: "node -e \"console.log('1 passed')\"" for name in checks}}
        if "test:other" in scripts:
            scripts["test:other"] = "node -e \"process.exit(42)\""
        Path("package.json").write_text(json.dumps(dict(scripts=scripts)), encoding="utf8")
        ci = Path(".github/workflows/conventions.yml")
        ci.parent.mkdir(parents=True)
        ci.write_text("fixture", encoding="utf8")
        Path("edit.txt").write_text("base", encoding="utf8")
        w.git("add", ".")
        w.git("commit", "-m", "Publish focused check policy")
        w.subprocess.check_output(["git", "push", str(self.remote), "main"])
        profile = patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm")
        profile.start()
        self.addCleanup(profile.stop)

    def test_isolated_change_ignores_unrelated_failing_suite(self):
        self.configure_focused_checks({"test:edit": ["edit.txt"], "test:other": ["other/*"]})
        self.invoke()

        with patch.object(w, "archive_units", wraps=w.archive_units) as runner:
            self.dispatch("approve", self.state()["version"], False, "guarded")
        state = self.state()
        runner.assert_called_once_with(state["head"], "test:edit")
        self.assertEqual(state["phase"], "publish")
        self.assertEqual([check["command"] for check in state["local"]["checks"]], ["npm run test:edit"])
        self.assertIn("Local npm test not run locally", (self.folder / "verification.md").read_text())

    def test_archive_environment_change_revalidates_identical_output_after_resume(self):
        self.configure_focused_checks({"test:edit": ["edit.txt"]})
        self.invoke()

        def archive(revision, script):
            return dict(unit_result(revision), command="npm run " + script)

        with patch.object(w, "archive_units", side_effect=archive) as runner:
            with patch.object(w, "archive_environment", return_value="original"), \
                    patch.object(w, "scan", side_effect=w.stages.StageFailed("scan interrupted")):
                self.assertRaisesRegex(RuntimeError, "scan interrupted", self.dispatch,
                                       "approve", self.state()["version"], False, "guarded")
            with patch.object(w, "archive_environment", return_value="new runner"):
                self.dispatch("resume", None, False, None, retry_stage="verification-scan")
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(self.events.count("verification"), 2)
        self.assertEqual(self.state()["phase"], "publish")

    def test_classified_focused_defect_reworks_without_full_suite(self):
        self.configure_focused_checks({"test:edit": ["edit.txt", "dep.txt"]})
        self.invoke()
        self.edit = "initial"
        observed = []

        def archive(revision, script, *, baseline=False):
            self.assertEqual(script, "test:edit")
            observed.append((revision, baseline))
            if not baseline and revision == observed[0][0]:
                if len(observed) == 3:
                    self.edit = "corrected"
                error = w.stages.StageFailed("assertion failed", category="test-failure")
                error.test_signature = "deterministic assertion"
                raise error
            return dict(unit_result(revision), command="npm run " + script)

        with patch.object(w, "archive_units", side_effect=archive):
            self.dispatch("approve", self.state()["version"], False, "guarded")
        state = self.state()
        self.assertEqual(state["archiveRepairs"], [state["approval"]])
        self.assertEqual(state["phase"], "publish")
        self.assertEqual(observed, [(observed[0][0], False), (state["base"], True),
                                    (observed[0][0], False), (state["head"], False)])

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
        self.invoke("resume")
        self.assertEqual(self.state()["decision"], state["decision"])
        self.assertEqual(self.events.count("verification"), 1)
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
        self.assertIsNone(self.state()["approval"])
        self.assertEqual(self.state()["blocker"]["category"], "scope")
        self.assertTrue(self.state()["blocker"]["action"].startswith("revise EX-1 "))
        self.assertTrue(Path(tree, "behavior.py").exists())

    def test_saved_review_and_worker_recovery_across_provider_switch(self):
        Path("AGENTS.md").write_text("root rules")
        Path("dep.txt").write_text("dependency")
        w.git("add", ".")
        w.git("commit", "-m", "discovery fixture")
        w.git("update-ref", "refs/remotes/origin/main", w.head())
        w.policy.git_bytes("push", str(self.remote), "main")
        initial = io.StringIO()
        repeated = io.StringIO()
        with patch.dict(os.environ, CREWTOOL_OPERATOR_PROVIDER="first"), redirect_stdout(initial):
            self.invoke()
        with patch.dict(os.environ, CREWTOOL_OPERATOR_PROVIDER="second"), redirect_stdout(repeated):
            self.invoke()
        self.assertIn("choose an eligible tier", initial.getvalue())
        self.assertIn("Saved review", repeated.getvalue())
        self.assertNotIn("choose an eligible tier", repeated.getvalue())
        self.checkpoint_probe = True
        self.failed_phase = "verification"
        with self.assertRaises(RuntimeError) as first:
            self.invoke("approve", self.state()["version"], tier="guided")
        saved = self.state()
        self.assertIn("Restore the test runner", w.operator_error(first.exception))
        self.assertEqual(saved["blocker"]["category"], "environment")
        action = "resume EX-1 --retry-stage verification-review"
        self.assertEqual(saved["blocker"]["action"], action)

        with patch.dict(os.environ, CREWTOOL_OPERATOR_PROVIDER="second"):
            with self.assertRaises(RuntimeError) as repeated_failure:
                self.invoke("resume")
            message = w.operator_error(repeated_failure.exception)
            self.assertIn("Same blocker", message)
            self.assertIn(action, message)
            self.assertNotIn("AC1 report verification", message)
            self.assertEqual(self.state()["blocker"], saved["blocker"])
            self.failed_phase = ""
            self.invoke("resume", retry_stage="verification-review")
        resumed = self.state()
        self.assertEqual(resumed["approval"], saved["approval"])
        self.assertEqual(resumed["approvedDecision"], saved["approvedDecision"])
        self.assertEqual(resumed["approvedAt"], saved["approvedAt"])
        self.assertEqual(self.events.count("implementation"), 1)
        self.assertEqual(self.events.count("planning"), 1)
        self.assertEqual(self.archive_calls, 0)
        self.assertNotIn("blocker", resumed)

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
        self.assertEqual(
            self.events, ["planning", "implementation", "verification"]
        )
        self.assertEqual(
            [x["ids"] for x in self.state()["sessions"]],
            [[str(n)] for n in range(1, 4)],
        )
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

    def test_ticket_preflight_uses_configured_team_status(self):
        self.issue["team"]["states"]["nodes"][0]["name"] = "Todo"
        config = SimpleNamespace(states=("Todo", "In Progress", "Done"))
        args = ["run.py", "preflight", "EX-1"]
        with patch.object(w.sys, "argv", args), patch.object(w, "launcher_preflight", return_value="base"), \
                patch.object(w, "crewtool_profile", return_value=w.project.PROFILE), \
                patch.object(w, "project_config", return_value=config), \
                patch.object(w, "ticket", return_value=self.issue):
            with self.assertRaisesRegex(w.stages.StageFailed, "EX-1 is in 'Backlog'.*EX requires 'Todo'"):
                self.issue["state"]["name"] = "Backlog"
                w.main()
            self.issue["state"] = dict(name="Todo", type="unstarted")
            with redirect_stdout(io.StringIO()) as output:
                w.main()
            self.assertIn("EX-1 passed Linear intake checks", output.getvalue())

    def test_intake_distinguishes_missing_status_from_same_named_label(self):
        self.issue["team"]["states"]["nodes"].pop(0)
        self.issue["state"] = dict(name="Backlog", type="backlog")
        self.issue["labels"] = [{"name": "Ready for AI"}]
        with self.assertRaisesRegex(w.stages.StageFailed, "EX must have exactly one unstarted workflow status"):
            w.check_intake(self.issue, "EX-1", None)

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
            with redirect_stdout(io.StringIO()) as waiting:
                scheduler.worker(root, job)
            queued = scheduler.read(root / job.key)
            self.assertEqual(queued["blocker"]["category"], "dependency")
            self.assertEqual(queued["blocker"]["action"], "resume EX-2")
            self.assertNotIn("worktree", queued)
            self.assertIn("Same blocker", waiting.getvalue())
            self.assertNotIn("Waiting for confirmed merges", waiting.getvalue())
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
        self.assertEqual(final["prStatus"], "OPEN")
        self.assertEqual(self.events, ["planning", "implementation", "planning", "implementation", "verification"])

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
        self.assertEqual(self.events, ["planning", "implementation", "verification",
                                       "verification"])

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

    def test_interrupted_writer_resumes_read_only_without_reapproval(self):
        self.invoke()
        self.jobs = []

        def interrupt(*args, **kwargs):
            Path("edit.txt").write_text("approved")
            raise RuntimeError("interrupted writer")

        with patch.object(w, "execute_session", side_effect=interrupt):
            self.assertRaisesRegex(RuntimeError, "interrupted writer", self.approve)
        blocked = self.state()
        self.invoke("resume")
        state = self.state()
        self.assertEqual(state["decision"], blocked["decision"])
        self.assertEqual(state["approvedAt"], blocked["approvedAt"])
        self.assertEqual(state["worktree"], blocked["worktree"])
        self.assertEqual([job["phase"] for job, _ in self.jobs],
                         ["implementation", "verification"])
        self.assertEqual(self.jobs[0][0]["context"]["draftPaths"], ["edit.txt"])
        self.assertEqual(self.jobs[0][1][self.jobs[0][1].index("--sandbox") + 1], "read-only")
        self.assertEqual(state["stages"]["implementation-review"]["attempts"], 1)
        self.assertEqual(state["stages"]["draft-review"]["attempts"], 1)

    def test_resume_consumes_the_completed_review_if_its_draft_matches(self):
        self.invoke()
        real_save = w.save

        def interrupt_after_review(folder, state):
            real_save(folder, state)
            record = state.get("stages", {}).get("implementation-review", {})
            if record.get("status") == "completed" and not state.get("pendingDraft"):
                raise RuntimeError("interrupted after saving review")

        with patch.object(w, "save", side_effect=interrupt_after_review):
            self.assertRaisesRegex(RuntimeError, "interrupted after saving review", self.approve)
        old = self.state()
        with patch.dict(os.environ, CREWTOOL_CODEX_PROVIDER="ollama", CREWTOOL_CODEX_MODEL="fixture"):
            self.invoke("resume")
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(self.state()["approval"], old["approval"])
        self.assertNotIn("draft-review", self.state()["stages"])
        self.assertEqual(self.state()["sessions"][-1]["provider"], "ollama")

    def test_ticket_sessions_and_checkpoints_are_isolated(self):
        self.jobs = []
        self.invoke()
        other = dict(self.issue, identifier="EX-2", id="other", description="independent scope")
        with patch.object(w, "ticket", return_value=other):
            scheduler.worker(self.folder.parent, SimpleNamespace(
                action="/project-plan", key="EX-2", auto_merge=False, parallel=2))
        first = self.state()
        second = scheduler.read(self.folder.parent / "EX-2")
        self.assertNotEqual(first["worktree"], second["worktree"])
        self.assertNotEqual(first["sessions"][0]["ids"], second["sessions"][0]["ids"])
        self.assertEqual([job["ticket"]["identifier"] for job, _ in self.jobs], ["EX-1", "EX-2"])
        self.assertTrue(all(not job.get("brief") for job, _ in self.jobs))
        with patch.object(w.providers.ADAPTERS["codex"], "executable",
                          side_effect=AssertionError("Status resolves a model")):
            scheduler.status(self.folder.parent, "EX-2")
        self.assertEqual(len(self.jobs), 2)

    def test_provider_switch_retries_only_unfinished_verification(self):
        self.invoke()
        self.jobs = []
        execute = w.execute_session

        def interrupt(args, prompt, env, log):
            if log.name.startswith("verification-"):
                raise w.stages.StageFailed("Provider unavailable", category="provider")
            return execute(args, prompt, env, log)

        with patch.object(w, "execute_session", side_effect=interrupt):
            self.assertRaisesRegex(RuntimeError, "Provider unavailable", self.approve)
        before = self.state()
        config = self.primary.parent / "routing.json"
        config.write_text(json.dumps({"tasks": {"verification-review": {"tiers": {"standard": [
            {"engine": "claude", "provider": "claude", "model": "sonnet", "effort": "medium"},
            {"provider": "chatgpt", "model": w.providers.ADAPTERS["codex"].default_models[1],
             "effort": "medium"},
        ]}}}}), encoding="utf8")
        with patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(config)):
            self.invoke("resume")
        self.assertEqual(self.archive_calls, 0)
        after = self.state()
        self.assertEqual(after["phase"], "publish")
        self.assertEqual(after["verified"], before["head"])
        self.assertEqual(after["approval"], before["approval"])
        self.assertEqual(after["stages"]["implementation-review"], before["stages"]["implementation-review"])
        job, args = self.jobs[-1]
        self.assertEqual(job["phase"], "verification")
        self.assertEqual(job["checkpoint"]["category"], "provider")
        self.assertEqual(job["checkpoint"]["action"], "resume EX-1 --retry-stage verification-review")
        self.assertEqual(job["worktree"], before["worktree"])
        self.assertEqual(after["workerCheckpoint"]["changedFiles"], ["edit.txt"])
        self.assertEqual(args[0], "fake-claude")
        self.assertNotIn("--resume", args)
        checkpoint = after["sessions"][-1]
        self.assertEqual(checkpoint["engine"], "claude")
        self.assertTrue(w.session_result(self.folder / "without-logs", checkpoint)["ok"])

    def test_automatic_fallback_and_escalation_only_rerun_verification_worker(self):
        self.invoke()
        approval = self.state()["version"]
        config = self.primary.parent / "routing.json"
        config.write_text(json.dumps({"tasks": {
            "delivery-summary": {},
            "verification-review": {"tiers": {"standard": [
                {"provider": "chatgpt", "model": "standard-fixture", "effort": "medium"},
                {"provider": "lmstudio", "model": "local-fixture", "effort": "medium"},
            ]}},
        }}), encoding="utf8")
        execute = w.execute_session

        def worker(args, prompt, env, log):
            if log.name.startswith("verification-"):
                model = args[args.index("--model") + 1]
                if model == "standard-fixture":
                    log.with_suffix(".jsonl").write_text('{"type":"error","message":"model_not_found"}')
                    return 1
                if model == "local-fixture":
                    result = dict(ok=False, report="Two conflicting code invariants", escalation="complexity",
                                  paths=[], checks=[], context=handoff())
                    events = [
                        dict(type="thread.started", thread_id="local-fixture"),
                        dict(type="item.completed", item=dict(type="agent_message", text=json.dumps(result))),
                        dict(type="turn.completed"),
                    ]
                    log.with_suffix(".jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
                    return 0
            return execute(args, prompt, env, log)

        with patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(config)), patch.object(w, "execute_session", worker):
            self.approve()
        state = self.state()
        self.assertEqual(state["approval"], approval)
        self.assertEqual(state["phase"], "publish")
        self.assertEqual(state["verified"], state["head"])
        self.assertEqual(self.events, ["planning", "implementation", "verification", "delivery"])
        self.assertEqual(state["sessions"][-1]["routingTier"], "lightweight")
        self.assertEqual(state["stages"]["delivery-report"]["status"], "completed")
        self.assertEqual(state["stages"]["delivery-summary"]["status"], "completed")
        review = [attempt for attempt in state["sessions"] if attempt["phase"] == "verification"]
        self.assertEqual([(r["routingTier"], r["routingTrigger"]) for r in review],
                         [("standard", "initial"), ("standard", "provider-fallback"), ("advanced", "reasoning")])
        self.assertEqual(state["stages"]["verification-review"]["attempts"], 1)

    def test_optional_summary_timeout_preserves_delivery_eligibility(self):
        self.invoke()
        routes = self.primary.parent / "routing-summary.json"
        routes.write_text(json.dumps({"tasks": {"delivery-summary": {}}}), encoding="utf8")
        timeout = w.stages.StageFailed("fixture summary timeout", category="timeout")
        with (patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(routes)),
              patch.object(w, "summarize_delivery", side_effect=timeout)):
            self.approve()
        state = self.state()
        self.assertEqual(state["phase"], "publish")
        self.assertEqual(state["verified"], state["head"])
        self.assertEqual(state["deliveryWarning"]["category"], "timeout")
        self.assertEqual(w.evidence(self.folder, state, "delivery"),
                         state["stages"]["delivery-report"]["result"]["report"])

    def test_revision_change_invalidates_active_evidence_before_retry(self):
        self.invoke()
        with patch.object(w, "session", wraps=w.session) as session:
            with patch.object(w, "publish", side_effect=RuntimeError("before publication")):
                self.assertRaisesRegex(RuntimeError, "before publication", self.approve)
        self.assertEqual(session.call_count, 2)
        before = self.state()
        tree = before["worktree"]
        Path(tree, "edit.txt").write_text("updated after verification", encoding="utf8")
        w.git("-C", tree, "commit", "-am", "fix(workflow): update fixture (EX-1)")
        with patch.object(w, "archive_units", side_effect=RuntimeError("new revision requires tests")):
            self.assertRaisesRegex(RuntimeError, "new revision requires tests",
                                   self.dispatch, "resume", None, False, None)
        after = self.state()
        self.assertEqual(after["phase"], "verification")
        self.assertNotEqual(after["head"], before["head"])
        self.assertEqual(after["approval"], before["approval"])
        for key in ("verified", "verification", "delivery", "local", "localDigest"):
            self.assertNotIn(key, after)
        self.assertFalse(self.pr_created)

    def test_staging_intent_recovers_on_both_sides_of_git_add(self):
        self.invoke()
        original = w.apply_stage_intent

        def stop_before_add(*args, **kwargs):
            raise RuntimeError("before git add")

        with patch.object(w, "apply_stage_intent", side_effect=stop_before_add):
            with self.assertRaisesRegex(RuntimeError, "before git add"):
                self.approve()
        before = self.state()
        self.assertEqual(before["pendingStage"], ["edit.txt"])
        real_git = w.git

        def stop_after_add(*args):
            result = real_git(*args)
            if args[:2] == ("--literal-pathspecs", "add"):
                raise RuntimeError("after git add")
            return result

        with patch.object(w, "git", side_effect=stop_after_add):
            with self.assertRaisesRegex(RuntimeError, "after git add"):
                self.invoke("resume")
        self.assertEqual(self.state()["pendingTree"], before["pendingTree"])
        self.assertIs(w.apply_stage_intent, original)
        with patch.object(w, "session_result", side_effect=AssertionError("Replay the stage receipt")):
            self.invoke("resume")
        self.assertEqual(self.state()["approval"], before["approval"])
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertNotIn("pendingStage", self.state())

    def test_named_draft_repair_retry_runs_the_writer(self):
        self.invoke()
        self.failed_phase = "implementation"
        with self.assertRaises(RuntimeError):
            self.approve()
        before = self.state()
        with patch.object(w, "execute_session", side_effect=RuntimeError("writer unavailable")):
            with self.assertRaisesRegex(RuntimeError, "writer unavailable"):
                self.invoke("rework", before["version"])
        self.assertEqual(self.state()["stages"]["draft-repair"]["status"], "failed")
        self.failed_phase = ""
        self.edit = "corrected by writer"
        self.invoke("resume", retry_stage="draft-repair")
        state = self.state()
        self.assertEqual(w.git("-C", state["worktree"], "show", "HEAD:edit.txt"), self.edit)
        self.assertEqual(state["approval"], before["approval"])
        self.assertNotIn("draft-review", state["stages"])

    def test_interrupted_codex_draft_repair_recovers_in_claude_read_only(self):
        self.invoke()
        self.failed_phase = "implementation"
        self.assertRaises(RuntimeError, self.approve)
        before = self.state()

        def interrupt(*args, **kwargs):
            Path("edit.txt").write_text("partially repaired", encoding="utf8")
            raise KeyboardInterrupt

        with patch.object(w, "execute_session", side_effect=interrupt):
            self.assertRaises(KeyboardInterrupt, self.invoke, "rework", before["version"])
        self.assertEqual(self.state()["stages"]["draft-repair"]["status"], "running")
        self.failed_phase = ""
        self.jobs = []
        config = self.primary.parent / "routing.json"
        config.write_text(json.dumps({"tasks": {"draft-review": {"tiers": {"standard": [
            {"provider": "claude", "model": "sonnet", "effort": "medium"},
        ]}}}}), encoding="utf8")
        with patch.dict(os.environ, CREWTOOL_ROUTING_FILE=str(config)):
            self.invoke("resume", retry_stage="draft-repair")
        state = self.state()
        job, args = self.jobs[0]
        self.assertEqual(job["context"]["draftPaths"], ["edit.txt"])
        self.assertEqual(args[0], "fake-claude")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep")
        self.assertEqual(w.git("-C", state["worktree"], "show", "HEAD:edit.txt"), "partially repaired")
        self.assertEqual(state["approval"], before["approval"])

    def test_scoped_handoff_and_retry_reuse_successful_verification(self):
        Path("AGENTS.md").write_text("root rules")
        Path("dep.txt").write_text("dependency")
        Path("unrelated").mkdir()
        Path("unrelated/AGENTS.md").write_text("unrelated rules")
        w.git("add", ".")
        w.git("commit", "-m", "discovery fixture")
        w.git("update-ref", "refs/remotes/origin/main", w.head())
        w.policy.git_bytes("push", str(self.remote), "main")
        self.jobs = []
        self.checkpoint_probe = True
        self.invoke()
        self.failed_phase = "verification"
        with self.assertRaises(RuntimeError) as blocked:
            self.approve()
        self.assertIn("Recommendation: Restore the test runner.", w.operator_error(blocked.exception))
        self.assertIn("Recovery: resume EX-1 --retry-stage verification-review",
                      w.operator_error(blocked.exception))
        failed = self.state()
        self.assertEqual(failed["stages"]["verification-review"]["category"], "environment")
        self.assertEqual(len(failed["inspectionEvidence"]), 1)
        first_verification = self.jobs[-1][0]
        self.assertEqual(first_verification["context"]["changedPaths"], ["edit.txt"])
        self.assertEqual(first_verification["context"]["rules"], ["AGENTS.md"])
        self.assertEqual(first_verification["context"]["unchangedInspections"], ["AGENTS.md"])
        self.assertEqual(first_verification["context"]["prior"]["dependencies"], ["dep.txt"])
        self.assertNotIn("implementation", first_verification)
        self.failed_phase = ""
        self.invoke("resume", retry_stage="verification-review")
        self.assertEqual(self.archive_calls, 0)
        retry = self.jobs[-1][0]
        self.assertEqual([item["command"] for item in retry["reusableChecks"]], ["git show HEAD:dep.txt"])
        self.assertIn("Passed gitleaks", self.body)
        state = self.state()
        self.assertEqual(state["approval"], failed["approval"])
        self.assertEqual(state["worktree"], failed["worktree"])
        ids = [r["ids"][0] for r in state["sessions"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all("--ephemeral" in args and "resume" not in args for _, args in self.jobs))
        self.assertEqual(self.events, ["planning", "implementation", "verification", "verification"])
        self.invoke("resume")
        self.assertEqual(len(self.jobs), 4)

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

    def test_publication_reconciles_lost_push_and_pr_responses_without_repeating_stages(self):
        self.invoke()
        self.lose_push_reply = True
        self.lose_create_reply = True
        with patch.object(w, "scan", return_value={"checkedAt": w.time.time()}) as scan:
            self.assertRaisesRegex(TimeoutError, "lost push reply", self.approve)
            self.assertRaisesRegex(TimeoutError, "lost PR reply", self.invoke, "resume")
            self.invoke("resume")
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(self.archive_calls, 0)
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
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
        self.assertEqual(self.events, ["planning", "implementation", "verification"])
        self.assertEqual(sum(args[:2] == ("git", "push") for args in self.commands), 1)
        self.assertEqual(sum(args[:3] == ("gh", "pr", "create") for args in self.commands), 2)

    def test_delivery_report_rejects_altered_evidence_and_retries_without_a_model(self):
        self.invoke()
        path = self.folder / "verification.md"
        report = None
        write_report = w.delivery_report

        def alter_evidence(folder, state, paths):
            nonlocal report
            report = path.read_bytes()
            path.write_text("altered verification", encoding="utf8")
            return write_report(folder, state, paths)

        with patch.object(w, "delivery_report", side_effect=alter_evidence):
            with self.assertRaisesRegex(RuntimeError, "Checkpoint altered"):
                self.approve()
        state = self.state()
        self.assertEqual(state["workCounters"]["modelLaunches"], 3)
        self.assertEqual(state["stages"]["delivery-report"]["status"], "failed")
        self.assertFalse(self.commands)
        path.write_bytes(report)
        with patch.object(w, "agent_environment", side_effect=AssertionError("delivery loaded model config")):
            self.invoke("resume", retry_stage="delivery-report")
        updated = self.state()
        self.assertEqual(updated["stages"]["delivery-report"]["attempts"], 2)
        self.assertEqual(updated["workCounters"]["modelLaunches"], 3)
        self.assertEqual(updated["verified"], state["verified"])
        self.assertEqual(updated["localDigest"], state["localDigest"])
        self.assertIn(updated["verified"], self.body)
        self.assertIn("AC1", self.body)

    def test_legacy_delivery_retry_reverifies_under_saved_approval(self):
        self.invoke()
        with patch.object(w, "delivery_report", side_effect=OSError("report unavailable")):
            self.assertRaisesRegex(OSError, "report unavailable", self.approve)
        state = self.state()
        state["local"].pop("publicationAssessment")
        state["localDigest"] = w.digest(w.policy.canonical(state["local"]))
        legacy = state["stages"].pop("delivery-report")
        legacy["error"] = "Legacy model assessment failed"
        state["stages"]["delivery-review"] = legacy
        state["stages"]["verification-review"]["input"] = "legacy-verification-contract"
        w.save(self.folder, state)
        self.invoke("resume", retry_stage="delivery-review")
        updated = self.state()
        self.assertEqual(self.events, ["planning", "implementation", "verification", "verification"])
        self.assertEqual(self.archive_calls, 0)
        self.assertEqual(updated["approval"], state["approval"])
        self.assertEqual(updated["stages"]["delivery-review"], legacy)
        self.assertEqual(updated["stages"]["delivery-report"]["status"], "completed")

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
        for ids, commands in [(["A"], []), (["A"], [event["item"]]), (["A","B"], [event["item"]])]:
            self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=ids), result, commands)
        event["item"].update(command="echo 'npm test'", exit_code=0)
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event["item"]])
        event["item"].update(command="echo /bin/bash -c 'npm test'")
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event["item"]])
        event["item"].update(command="/bin/bash -lc 'npm test'")
        self.assertRaises(RuntimeError, w.verify_checks, dict(self.state(), criteria=["A"]), result, [event["item"]])
        event["item"].update(command="/bin/bash -lc 'inspect'")
        result["checks"].append(dict(id="A", command="inspect", result="ok"))
        w.verify_checks(dict(self.state(), criteria=["A"]), result, [event["item"]],
                        unit_result(self.state()["head"], "ok"))

        shell = r'"C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command '
        units = unit_result(self.state()["head"], "ok")
        state = dict(self.state(), criteria=["A"])
        event["item"]["command"] = shell + "'inspect'"
        w.verify_checks(state, result, [event["item"]], units)
        for cmd in (shell[1:] + "'inspect'", shell + "'inspect; other'", "echo " + shell + "'inspect'"):
            event["item"]["command"] = cmd
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event["item"]], units)

        inspection = "git grep -n -E 'AC0[1-9]|AC10' -- specs/acceptance-criteria.md"
        result["checks"][1]["command"] = inspection
        escaped_shell = shell.replace("\\", "\\\\")
        event["item"]["command"] = escaped_shell + f'"{inspection}"'
        w.verify_checks(state, result, [event["item"]], units)
        for cmd in (escaped_shell + f'"{inspection}; other"',
                    "echo " + event["item"]["command"]):
            event["item"]["command"] = cmd
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event["item"]], units)

        inspection = 'python -I -B -c "print(123)"'
        result["checks"][1]["command"] = inspection
        encoded = r'"python -I -B -c \"print(123)\""'
        event["item"]["command"] = escaped_shell + encoded
        w.verify_checks(state, result, [event["item"]], units)
        for bad in (escaped_shell + encoded + " other", escaped_shell + encoded[:-1] + '; other"',
                    escaped_shell + encoded.replace("123", "124"), "bash -c " + encoded):
            event["item"]["command"] = bad
            self.assertRaises(RuntimeError, w.verify_checks, state, result, [event["item"]], units)
        event["item"]["command"] = escaped_shell + encoded
        event["item"]["exit_code"] = 1
        self.assertRaises(RuntimeError, w.verify_checks, state, result, [event["item"]], units)
        event["item"]["exit_code"] = 0
        result["checks"][1]["id"] = "A, B"
        with self.assertRaisesRegex(RuntimeError, "Incomplete acceptance"):
            w.verify_checks(dict(state, criteria=["A", "B"]), result, [event["item"]], units)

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
def session(folder, s, t, brief, *, selection=None):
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
w.providers.ADAPTERS["codex"].executable = unexpected_discovery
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
        self.assertIn("EX-3: Blocked at queued (tracker). Unassigned", result.stderr)
        self.assertIn("Recovery: resume EX-3", result.stderr)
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
        with patch.object(w, "delivery_report", side_effect=OSError("report unavailable")):
            self.assertRaisesRegex(OSError, "report unavailable", self.approve)
        self.assertEqual(self.state()["conflicts"], ["EX-2"])
        w.git("-C", ".", "push", str(self.remote), "main")
        w.save(other, dict(phase="done"))
        self.failed_phase = ""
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
        self.assertEqual(self.commands[-1][:3], ("gh", "pr", "edit"))
        self.assertEqual(self.state()["verified"], w.git("-C", tree, "rev-parse", "HEAD"))

    def test_revalidate(self):
        self.invoke()
        with patch.object(w, "delivery_report", side_effect=OSError("report unavailable")):
            self.assertRaisesRegex(OSError, "report unavailable", self.approve)
        tree = self.state()["worktree"]
        w.git("-C", tree, "commit", "--allow-empty", "-m", "test(workflow): resolve (EX-1)")
        self.failed_phase = ""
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
        reference = Path(w.WORKER_REFERENCE)
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(w.packaged_worker_text(), encoding="utf8")
        w.git("add", w.WORKER_REFERENCE)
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
            "**AC2–AC3** have implementation and simulated test coverage.\n"
        )
        blocked = (
            "## Implementation checkpoint\n\n"
            "Added regression coverage for committed Unix executable modes, platform entry points in "
            "extracted paths containing spaces, and loopback port release after shutdown. Preserved the "
            "previous commit and existing changelog entry.\n\n"
            "Commit: test(launcher): cover executable modes and startup lifecycle (EX-4)\n\n"
            "**Blocker — AC1**\n\n"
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
            (missing, self.s["blocked"].replace("**Blocker — AC1**", "**Blocker — AC3**")),
            (missing, self.s["blocked"].replace("**Blocker — AC1**",
                                                "**Blocker — AC1**\n\n" + misleading)),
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

    def review_session(self, folder, state, ticket, brief, *, draft, units, supplements, task=None, selection=None,
                       defer_archives=False):
        self.assertFalse(defer_archives)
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


replay_fixture = w.replay_helper.module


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
    def test_historical_helper_rejects_unreviewed_source_before_evaluation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "helper.py")
            path.write_text("raise AssertionError('must not execute')\n")
            with patch.object(w, "_replay_path", path):
                with self.assertRaisesRegex(RuntimeError, "differs from the reviewed source"):
                    _ = w.HistoricalReplay().module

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
            return s["branch"] if args == ("branch", "--show-current") else self.git(*args)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
