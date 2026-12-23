"""Exercise the configured workflow with different stacks and actual archive commands."""

from contextlib import contextmanager, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import run as w
import scheduler
import project_schema as schema


class RosterConfiguration(unittest.TestCase):
    def load(self, config):
        manifest = w.project.MANIFEST
        entries = {manifest: "100644 blob abc", w.project.GUIDANCE: None}
        workflow = {w.project.WORKFLOWS + "checks.yml": "100644 blob def"}
        with patch.object(w.project.implementation, "entries", side_effect=[entries, workflow]), patch.object(
                w.project.tier_policy, "git_bytes", side_effect=[b"100", json.dumps(config).encode()]):
            return w.project.load("published")

    def test_optional_selector_round_trip(self):
        original = dict(test=["npm", "test"], jobs=["checks"], workflow="checks.yml")
        self.assertIsNone(self.load(original).linear_project)
        for selector in ("b8e07441-ae8c-4f82-8e63-cb3431fd68ad", "PROJ-7", "ab9ee1"):
            setup = dict(version=1, stack="configured", project=dict(linearProject=selector))
            config = schema.publish_project(setup, original)
            self.assertEqual(schema.load_project(schema.serialize_project(config)), config)
            self.assertEqual(self.load(config).linear_project, selector)
        for invalid in (None, [], "", " ", "not a slug", "--team", "secret_key", "a" * 40):
            config = dict(original, linearProject=invalid)
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "linearProject"):
                self.load(config)
            with self.assertRaises(ValueError):
                schema.validate_project(config)


@contextmanager
def chdir(path):
    original = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(original)


class ConfiguredProjects(unittest.TestCase):
    def write(self, name, contents):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf8")

    def test_python_library_at_repository_root(self):
        self.exercise("main", {
            "test": ["python", "-B", "-m", "unittest", "discover", "-s", "tests"],
            "workflow": "verify.yml", "jobs": ["Python tests"],
        }, "formatting.py", "def label(value):\n    return str(value)\n", {
            "tests/test_formatting.py": (
                "import os\nimport unittest\nfrom formatting import label\n\n"
                "class FormattingTest(unittest.TestCase):\n"
                "    def test_label(self):\n"
                "        self.assertEqual(label(5), '5')\n"
                "        self.assertNotIn('LINEAR_API_KEY', os.environ)\n"
            ),
        }, "Ran 1 test", "Format numeric labels (EX-7)")

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the nested package fixture")
    def test_nested_node_package_on_trunk(self):
        self.exercise("trunk", {
            "test": ["node", "--test", "--test-reporter=tap", "test/format.test.mjs"],
            "cwd": "packages/format",
            "workflow": "package-checks.yml", "jobs": ["Node tests", "Package policy"],
            "linearStates": ["Ready", "Building", "Shipped"], "changelog": "release/changes.md",
        }, "packages/format/format.mjs", "export const label = value => String(value);\n", {
            "packages/format/test/format.test.mjs": (
                "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                "import { label } from '../format.mjs';\n"
                "test('formats a label', () => assert.equal(label(5), '5'));\n"
            ),
            "release/changes.md": "# Package history\n",
        }, "# pass 1", "EX-7 Format package labels")

    def exercise(self, target, manifest, source, changed, fixtures, output, subject):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()), patch.dict(
            os.environ, CREWTOOL_PROFILE="configured", CREWTOOL_TARGET=target,
            LINEAR_API_KEY="fixture-unused-by-tests",
        ):
            root = Path(tmp)
            repo = root / "checkout"
            repo.mkdir()
            with chdir(repo):
                w.git("init", "-b", target)
                w.git("config", "user.email", "fixture@example.test")
                w.git("config", "user.name", "Fixture")
                w.git("init", "--bare", str(root / "remote.git"))
                w.git("remote", "add", "origin", str(root / "remote.git"))
                self.write(source, "\n")
                self.write(w.project.MANIFEST, json.dumps(manifest))
                self.write(w.project.GUIDANCE, "Use the project's release checklist.")
                workflow = w.project.WORKFLOWS + manifest["workflow"]
                self.write(workflow, "on: pull_request\n")
                for path, contents in fixtures.items():
                    self.write(path, contents)
                w.git("add", ".")
                w.git("commit", "-m", "Initial fixture")
                w.git("push", "origin", target)
                base = w.launcher_preflight()
                ready, started, done = w.project_config(base).states
                ticket = dict(id="ticket", identifier="EX-7", title="Format labels", url="fixture",
                              description="AC1 formats labels.", comments={"nodes": []},
                              inverseRelations={"nodes": []}, assignee={"id": "fixture"},
                              state=dict(name=ready, type="unstarted"),
                              team={"states": {"nodes": [
                                  dict(name=name, type=kind, id=kind) for name, kind in
                                  zip((ready, started, done), ("unstarted", "started", "completed"))
                              ]}})
                args = SimpleNamespace(action="/project-plan", key="EX-7", auto_merge=False, parallel=1,
                                       launcher_base=base)
                state_root = repo / ".git/ticket-runs"
                folder = state_root / args.key
                with (
                    patch.object(w, "origin", return_value="fixture/project"),
                    patch.object(w, "ticket", return_value=ticket),
                    patch.object(w, "workflow") as plan,
                ):
                    scheduler.worker(state_root, args)
                plan.assert_called_once()
                state = scheduler.read(folder)
                self.assertEqual(state["target"], target)
                self.assertEqual(state["base"], base)
                self.assertEqual(w.git("branch", "--show-current"), target)
                tree = Path(state["worktree"])
                self.assertNotEqual(tree, repo)
                with chdir(tree):
                    self.write(w.project.GUIDANCE, "Unpublished instructions")
                    instructions = w.phase_instructions(base, "configured", "planning")
                    self.assertIn("project's release checklist", instructions)
                    self.assertNotIn("Unpublished instructions", instructions)
                    w.git("restore", w.project.GUIDANCE)
                    paths = [source]
                    if manifest.get("changelog"):
                        paths.append(manifest["changelog"])
                    plan = dict(paths=paths, impact="logic", reason="Project suite", units=True,
                                hosted=True, render="", interaction="")
                    brief = "AC1 checks label formatting."
                    (folder / "brief.md").write_text(brief, encoding="utf8")
                    state.update(phase="review", plan=plan, criteria=["AC1"], recommendation="guarded")
                    state["version"] = w.brief_version(state, brief, state["criteria"])
                    with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                        w.approve_review(folder, state, "old-version", "guarded")
                    for path in (workflow, ".crewtool/project.json", ".gitAttributes",
                                 "dir/.gitattributes", ".agents/extra.md", "workflow/extra.py"):
                        with self.subTest(protected=path):
                            self.assertFalse(w.allowed_paths([path], [path], "guarded"))
                    with patch.dict(os.environ, CREWTOOL_TARGET="other"):
                        with self.assertRaisesRegex(RuntimeError, "original profile and target"):
                            w.approve_review(folder, state, state["version"], "guarded")
                    self.assertFalse(state.get("approval"))
                    w.approve_review(folder, state, state["version"], "guarded")
                    w.record_transition(folder, state, started)
                    ticket["state"] = dict(name=started, type="started")
                    self.write(source, changed)
                    if manifest.get("changelog"):
                        self.write(manifest["changelog"], "# Package history\n\nLabel formatting.\n")
                    w.git("add", ".")
                    w.git("commit", "-m", subject)
                    state.update(head=w.head(), phase="verification", paths=paths)
                    w.check_commits(base, state["head"], state["key"])
                    recovery = w.stage_recovery(folder, state)
                    config = w.project_contract(state)
                    decision = "updated" if manifest.get("changelog") else "skip - no project changelog"
                    self.write(folder / "implementation.md", subject)
                    state["implementation"] = w.digest(subject)

                    def review():
                        result = dict(ok=True, report=f"Changelog: {decision}",
                                      checks=[dict(id="AC1", command=config.command, result="")])
                        w.verify_checks(state, result, [], defer_archive=True)
                        return result

                    drift = "agent_environment" if manifest.get("changelog") else "archive_environment"
                    with patch.object(w, drift, return_value="previous toolchain"):
                        inputs = w.configured_review_inputs(state, w.agent_environment())
                        sealed = recovery.run("verification-review", inputs, review)
                        result = w.final_verification(state, recovery, sealed, paths)
                        units, extras = w.run_host_checks(state, recovery, paths)
                        self.assertTrue(any(line.startswith(output) for line in units["aggregated_output"].splitlines()))
                        self.assertTrue(w.local_host_evidence(state, result["local"], "guarded", paths))
                        stale = dict(result["local"], checks=[dict(result["local"]["checks"][0], inputDigest="stale")])
                        self.assertFalse(w.local_host_evidence(state, stale, "guarded", paths))
                    self.assertNotIn("local", sealed)
                    self.assertEqual(w.changelog(base, state["head"], result["report"]), decision)
                    with self.assertRaisesRegex(RuntimeError, "Stale archive|stale wrapper"):
                        w.verify_checks(state, result, [], dict(units, head=base), extras)
                    self.assertFalse(w.allowed_paths([workflow], [workflow], "guarded"))
                    state, published_body = self.recover_published(folder, state, ticket, subject, result, drift, repo)

                with chdir(repo):
                    w.git("merge", "--no-ff", "--no-edit", state["branch"])
                    merge = w.head()
                with chdir(tree):
                    self.check_merge(folder, state, ticket, done, workflow, manifest["jobs"], subject, merge,
                                     published_body)
                with chdir(repo):
                    self.write(w.project.MANIFEST, json.dumps(dict(manifest, jobs=["Changed policy"])))
                    w.git("add", w.project.MANIFEST)
                    w.git("commit", "-m", "Update project policy")
                    with self.assertRaisesRegex(RuntimeError, "Project configuration or target changed"):
                        w.project_contract(state, base=w.head())

    def recover_published(self, folder, state, ticket, subject, result, drift, repo):
        url = "https://github.com/fixture/project/pull/1"
        state.update(phase="publish", verified=state["head"], number=1, url=url,
                     prEvidence=w.digest("sealed PR"), local=result["local"],
                     localDigest=w.digest(w.policy.canonical(result["local"])))
        for phase, text in (("verification", result["report"]), ("delivery", subject)):
            self.write(folder / (phase + ".md"), text)
            state[phase] = w.digest(text)
        w.save(folder, state)
        pull = dict(state="OPEN", number=1, title=subject, body="sealed PR", url=url,
                    headRefOid=state["head"], headRefName=state["branch"], baseRefName=state["target"],
                    baseRefOid=state["base"], autoMergeRequest=None, isCrossRepository=False,
                    statusCheckRollup=[])
        args = SimpleNamespace(action="resume", key=state["key"])
        run = w.run
        review = state["stages"]["verification-review"]
        phases = []

        def session(folder, current, *args, **kwargs):
            phases.append(current["phase"])
            if current["phase"] == "verification":
                return dict(review["result"])
            return dict(ok=True, report=subject)

        def edit(*command, **kwargs):
            if command[0] == "git":
                return run(*command, **kwargs)
            self.assertEqual(command, ("gh", "pr", "edit", "1", "-R", state["repo"], "--body-file", "-"))
            pull["body"] = kwargs["data"]

        with (
            patch.object(w, "pr", return_value=pull),
            patch.object(w, "origin", return_value=state["repo"]),
            patch.object(w, "ticket", return_value=ticket),
            patch.object(w, "run", side_effect=edit),
            patch.object(w, "session", side_effect=session),
            patch.object(w, "archive_units", wraps=w.archive_units) as archive,
            patch.object(w, "scan", return_value=None),
        ):
            with patch.object(w, "head", return_value="different"):
                with self.assertRaisesRegex(RuntimeError, "unchanged published"):
                    w.workflow(folder, args)
            with patch.object(w, "origin", return_value="other/project"):
                with self.assertRaisesRegex(RuntimeError, "Published repository"):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            with patch.dict(state, approval="other"):
                with self.assertRaisesRegex(RuntimeError, "stale approval"):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            with patch.object(w.policy, "changes", return_value=("other", ["outside.py"])):
                with self.assertRaisesRegex(RuntimeError, "Published scope changed"):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            with patch.dict(review["result"], report="changed"):
                with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            with patch.dict(state["stages"]["archive-units"]["result"], aggregated_output="changed"):
                with self.assertRaisesRegex(w.stages.StageFailed, "stored evidence changed"):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            for change in (dict(headRefOid="other"), dict(headRefName="other"), dict(baseRefName="other"),
                           dict(baseRefOid="other"), dict(isCrossRepository=True), dict(body="edited"),
                           dict(number=2), dict(url=url + "2"), dict(url=url.replace("fixture", "other")),
                           dict(autoMergeRequest={"mergeMethod": "MERGE"}), dict(state="MERGED")):
                with self.subTest(change=change), patch.dict(pull, change), self.assertRaises(RuntimeError):
                    w.restore_verification(folder, state, w.stage_recovery(folder, state))
            archive.assert_not_called()
            self.assertEqual(state, scheduler.read(folder))
            w.workflow(folder, args)
            archive.assert_called_once()
            fresh = scheduler.read(folder)
            self.check_recovery(state, fresh, pull, drift, phases, review)
            if drift == "archive_environment":
                phases.clear()
                archive.reset_mock()
                self.advance_target(repo, folder, args, fresh, pull, subject)
                self.assertEqual(phases, ["verification", "delivery"])
                archive.assert_called_once()
                fresh = scheduler.read(folder)
        return fresh, pull["body"]

    def check_recovery(self, state, fresh, pull, drift, phases, review):
        self.assertEqual(fresh["phase"], "publish")
        self.assertEqual(fresh["verified"], state["head"])
        self.assertEqual(fresh["number"], 1)
        self.assertEqual(fresh["prEvidence"], w.digest(pull["body"]))
        self.assertNotIn("revalidatingPR", fresh)
        if drift == "archive_environment":
            self.assertEqual(phases, ["delivery"])
            self.assertEqual(fresh["stages"]["verification-review"], review)
        else:
            self.assertEqual(phases, ["verification", "delivery"])
            self.assertNotEqual(fresh["stages"]["verification-review"]["input"], review["input"])
        self.assertNotEqual(fresh["stages"]["archive-units"]["input"], state["stages"]["archive-units"]["input"])
        self.assertTrue(w.current_archive(fresh, w.project_contract(fresh)))

    def advance_target(self, repo, folder, args, state, pull, subject):
        with chdir(repo):
            self.write("notes.md", "Independent target update\n")
            w.git("add", "notes.md")
            w.git("commit", "-m", "Update notes")
            w.git("push", "origin", state["target"])
            latest = w.head()
        # A stale PR response must not let tool drift erase the published checkpoint.
        with patch.object(w, "archive_environment", return_value="changed again"):
            with self.assertRaisesRegex(RuntimeError, "Published target changed"):
                w.workflow(folder, args)
        self.assertEqual(state, scheduler.read(folder))
        pull["baseRefOid"] = latest
        with self.assertRaisesRegex(RuntimeError, "Published target changed"):
            w.workflow(folder, args)
        self.assertEqual(state, scheduler.read(folder))

        w.git("merge", "--no-ff", "-m", subject, pull["baseRefOid"])
        with self.assertRaisesRegex(RuntimeError, "matching open"):
            w.workflow(folder, args)
        pull["headRefOid"] = w.head()
        with patch.dict(pull, body="external edit"), self.assertRaisesRegex(RuntimeError, "PR evidence"):
            w.workflow(folder, args)
        with patch.dict(pull, baseRefOid=state["base"]), self.assertRaisesRegex(RuntimeError, "reviewed base"):
            w.workflow(folder, args)
        with patch.object(w, "git", side_effect=lambda *argv: "different" if argv[0] == "merge-tree"
                          else w.run("git", *argv)), self.assertRaisesRegex(RuntimeError, "clean merge"):
            w.workflow(folder, args)
        self.assertEqual(state, scheduler.read(folder))

        w.workflow(folder, args)
        fresh = scheduler.read(folder)
        self.assertEqual(fresh["phase"], "publish")
        self.assertEqual(fresh["number"], state["number"])
        self.assertEqual(fresh["approval"], state["approval"])
        self.assertEqual(fresh["base"], pull["baseRefOid"])
        self.assertEqual(fresh["verified"], pull["headRefOid"])
        self.assertEqual(fresh["prEvidence"], w.digest(pull["body"]))
        self.assertNotIn("revalidatingPR", fresh)
        for name in ("verification-review", "archive-units"):
            self.assertNotEqual(fresh["stages"][name]["input"], state["stages"][name]["input"])
        self.assertTrue(w.current_archive(fresh, w.project_contract(fresh)))

    def check_merge(self, folder, state, ticket, done, workflow, names, subject, merge, published_body):
        head, base = state["head"], state["base"]
        jobs = [dict(name=name, run_id=5, head_sha=head, status="completed", conclusion="success",
                     html_url=f"https://example.test/jobs/{i}") for i, name in enumerate(names)]
        run = dict(id=5, path=workflow, event="pull_request", head_sha=head,
                   display_title=f"PR 1 at {base}..{head}", status="completed", conclusion="success")
        pull = dict(state="MERGED", number=1, title=subject, body=published_body, url=state["url"],
                    headRefOid=head, headRefName=state["branch"], baseRefName=state["target"],
                    autoMergeRequest=None, isCrossRepository=False, mergeCommit={"oid": merge},
                    statusCheckRollup=[dict(name=job["name"], detailsUrl=job["html_url"],
                                            status="COMPLETED", conclusion="SUCCESS") for job in jobs])
        responses = {
            f"/actions/workflows/{Path(workflow).name}/runs?event=pull_request&head_sha={head}&per_page=1":
                {"workflow_runs": [run]},
            "/actions/runs/5/jobs?filter=latest": {"total_count": len(jobs), "jobs": jobs},
            f"/commits/{merge}": {"sha": merge, "parents": [{"sha": base}, {"sha": head}]},
        }

        def finish(*args, **kwargs):
            self.assertEqual(kwargs["state"], "completed")
            ticket["state"] = dict(name=done, type="completed")
            return {"issueUpdate": {"success": True}}

        with (
            patch.object(w, "api", side_effect=lambda _, path: responses[path]),
            patch.object(w, "pr", return_value=pull),
            patch.object(w, "origin", return_value=state["repo"]),
            patch.object(w, "ticket", return_value=ticket),
            patch.object(w, "linear", side_effect=finish) as linear,
        ):
            with patch.dict(run, path=".github/workflows/other.yml"):
                with self.assertRaisesRegex(RuntimeError, "stale hosted revision"):
                    w.close(folder, state)
            with patch.dict(responses[f"/commits/{merge}"], parents=[{"sha": "other"}, {"sha": head}]):
                with self.assertRaisesRegex(RuntimeError, "stale hosted revision"):
                    w.close(folder, state)
            with patch.dict(jobs[-1], head_sha="other"):
                with self.assertRaisesRegex(RuntimeError, "stale hosted revision"):
                    w.close(folder, state)
            if len(jobs) > 1:
                with (patch.dict(jobs[-1], html_url=jobs[0]["html_url"]),
                      patch.dict(pull["statusCheckRollup"][-1], detailsUrl=jobs[0]["html_url"])):
                    with self.assertRaisesRegex(RuntimeError, "stale hosted revision"):
                        w.close(folder, state)
            with self.assertRaisesRegex(RuntimeError, "merge-base"):
                w.close(folder, state)
            linear.assert_not_called()
            w.git("push", "origin", state["target"])
            with patch.object(w, "agent_environment", return_value="changed again"):
                with self.assertRaisesRegex(RuntimeError, "final archive before closure"):
                    w.close(folder, state)
                with patch.dict(ticket, state=dict(name=done, type="completed")):
                    with self.assertRaisesRegex(RuntimeError, "final archive before reconciliation"):
                        w.reconcile_done(folder, state)
            linear.assert_not_called()
            self.assertEqual(state["phase"], "closing")
            w.close(folder, state)
            linear.assert_called_once()
        self.assertEqual(state["status"], done)
        self.assertEqual(state["phase"], "done")
