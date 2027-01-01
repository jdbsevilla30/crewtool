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

    def test_additive_checks_replan_preserves_implementation_and_requires_new_approval(self):
        key = "EX-7"
        branch = "feature/" + key
        manifest = dict(test=["python", "-B", "probe.py"], workflow="verify.yml", jobs=["Checks"])
        planned = dict(ok=True, report="AC1 probe", criteria=["AC1"], paths=["probe.py"],
                       impact="local", reason="Probe change", hosted=False, units=True,
                       render="", interaction="")
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), redirect_stdout(StringIO()), patch.dict(
            os.environ, CREWTOOL_PROFILE="configured", CREWTOOL_TARGET="main",
        ):
            w.git("init", "-b", "main")
            w.git("config", "user.email", "fixture@example.test")
            w.git("config", "user.name", "Fixture")
            w.git("config", "commit.gpgsign", "false")
            w.git("remote", "add", "origin", "https://github.com/fixture/project.git")
            self.write(w.project.MANIFEST, json.dumps(manifest))
            self.write(w.project.WORKFLOWS + "verify.yml", "on: pull_request\n")
            self.write("probe.py", "print('before')\n")
            w.git("add", ".")
            w.git("commit", "-m", "Initial fixture")
            base = w.head()
            w.git("checkout", "-b", branch)
            self.write("probe.py", "print('after')\n")
            w.git("commit", "-am", "Change probe (EX-7)")
            old_head = w.head()
            w.git("checkout", "main")
            manifest["checks"] = {"comparison": {"command": ["python", "-V"], "required": False}}
            self.write(w.project.MANIFEST, json.dumps(manifest))
            w.git("commit", "-am", "Publish additive archive check")
            target = w.head()
            w.git("checkout", branch)

            common = Path(".git").resolve()
            folder = common / "ticket-runs" / key
            folder.mkdir(parents=True)
            config = w.project_config(base)
            issue = dict(identifier=key, id="id", title="Probe", description="scope", comments=dict(nodes=[]),
                         state=dict(name=config.states[1], type="started"), assignee=dict(id="fixture"),
                         inverseRelations=dict(nodes=[]))
            state = dict(key=key, worktree=str(Path.cwd()), repo=w.origin(), target="main", branch=branch,
                         base=base, head=old_head, auto=False, project=config.digest, phase="review",
                         revision=1, criteria=planned["criteria"], plan=w.planning_result(planned, config),
                         recommendation="guarded", inputs="fixture-inputs", status=config.states[1],
                         sessions=[], transitions=[[config.states[0], config.states[1], "fixture"]])
            brief = folder / "brief.md"
            brief.write_text(planned["report"], encoding="utf8")
            version = state["version"] = w.brief_version(state, planned["report"], state["criteria"])
            w.approve_review(folder, state, version, "guarded")
            state.update(phase="verification", implementation="Saved implementation", verified=old_head,
                         verification="Old verification", local={"head": old_head},
                         materialInputs="old material", requirementsInputs="old requirements")
            w.save(folder, state)
            snapshot = (folder / f"approved-{version}.json").read_bytes()
            args = SimpleNamespace(action="replan-on-target", key=key, value=version,
                                   replan_target=target, launcher_base=target)
            plan = dict(planned, archiveChecks=["comparison"])
            with patch.object(w, "fetch_main", return_value=target), patch.object(w, "ticket", return_value=issue), \
                    patch.object(w, "fingerprint", return_value="updated-fixture-inputs"), \
                    patch.object(w, "planning_review", return_value=plan) as review, \
                    patch.object(w, "published_branch", return_value=None) as published:
                with self.assertRaises(RuntimeError):
                    scheduler.worker(folder.parent, args)
                self.assertEqual(scheduler.read(folder), state)
                w.git("merge", "--no-ff", "-m", "Merge published checks (EX-7)", target)
                self.write("probe.py", "Uncommitted change\n")
                with self.assertRaisesRegex(RuntimeError, "outstanding changes"):
                    scheduler.worker(folder.parent, args)
                self.assertEqual(scheduler.read(folder), state)
                w.git("restore", "probe.py")
                new_config = w.project_config(target)
                with patch.object(w, "project_config", side_effect=lambda rev:
                                  config if rev == base else w.replace(new_config, jobs=("Changed",))):
                    with self.assertRaisesRegex(RuntimeError, "same project settings"):
                        scheduler.worker(folder.parent, args)
                self.assertEqual(scheduler.read(folder), state)
                published.return_value = old_head
                with self.assertRaisesRegex(RuntimeError, "Published ticket branch"):
                    scheduler.worker(folder.parent, args)
                self.assertEqual(scheduler.read(folder), state)
                review.assert_not_called()
                published.return_value = None
                scheduler.worker(folder.parent, args)

            updated = scheduler.read(folder)
            self.assertEqual(updated["phase"], "review")
            self.assertIsNone(updated["approval"])
            self.assertEqual(updated["base"], target)
            self.assertEqual(updated["head"], w.head())
            self.assertEqual(updated["project"], w.project_config(target).digest)
            self.assertEqual(updated["inputs"], "updated-fixture-inputs")
            self.assertEqual(updated["implementation"], state["implementation"])
            self.assertEqual(updated["plan"]["archiveChecks"], ["comparison"])
            self.assertEqual(updated["targetReplans"][0]["approval"], version)
            self.assertEqual((folder / f"approved-{version}.json").read_bytes(), snapshot)
            for field in ("verified", "verification", "local", "materialInputs", "requirementsInputs"):
                self.assertNotIn(field, updated)
            with self.assertRaisesRegex(RuntimeError, "Wrong version"):
                w.approve_review(folder, updated, version, None)
            w.approve_review(folder, updated, updated["version"], None)
            self.assertEqual(updated["phase"], "verification")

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
            CREWTOOL_ROUTING_FILE=str(Path(tmp).resolve() / "routes.json"), CREWTOOL_CODEX_PROVIDER="openai",
            LINEAR_API_KEY="fixture-unused-by-tests",
        ):
            root = Path(tmp)
            self.write(root / "routes.json", "{}")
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
                ticket = dict(id="ticket", identifier="EX-7", title="Format labels",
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
                    recovery = w.stages.Recovery(folder, state, w.save, w.redact)
                    config = w.project_contract(state)
                    review = dict(ok=True, report="Checked label formatting",
                                  checks=[dict(id="AC1", command=config.command, result="")])
                    w.verify_checks(state, review, [], defer_archive=True)
                    inputs = w.configured_review_inputs(state, w.agent_environment())
                    recovery.run("verification-review", inputs, lambda: review)
                    final = w.final_verification(state, recovery, review, paths)
                    self.assertNotIn("local", review)
                    self.assertTrue(w.local_host_evidence(state, final["local"], "guarded", paths))
                    units, extras = w.run_host_checks(state, recovery, paths)
                    line = next(line for line in units["aggregated_output"].splitlines() if line.startswith(output))
                    decision = "updated" if manifest.get("changelog") else "skip - no project changelog"
                    result = dict(report=f"Changelog: {decision}",
                                  checks=[dict(id="AC1", command=units["command"], result=line)])
                    self.assertEqual(w.changelog(base, state["head"], result["report"]), decision)
                    with self.assertRaisesRegex(RuntimeError, "Stale archive|stale wrapper"):
                        w.verify_checks(state, result, [], dict(units, head=base), extras)
                    w.verify_checks(state, result, [], units, extras)
                    self.assertTrue(w.local_host_evidence(state, result["local"], "guarded", paths))
                    stale = dict(result["local"], checks=[dict(result["local"]["checks"][0], inputDigest="stale")])
                    self.assertFalse(w.local_host_evidence(state, stale, "guarded", paths))
                    self.assertFalse(w.allowed_paths([workflow], [workflow], "guarded"))

                with chdir(repo):
                    w.git("merge", "--no-ff", "--no-edit", state["branch"])
                    merge = w.head()
                with chdir(tree):
                    self.check_merge(folder, state, ticket, done, workflow, manifest["jobs"], subject, merge)
                with chdir(repo):
                    self.write(w.project.MANIFEST, json.dumps(dict(manifest, jobs=["Changed policy"])))
                    w.git("add", w.project.MANIFEST)
                    w.git("commit", "-m", "Update project policy")
                    with self.assertRaisesRegex(RuntimeError, "Project configuration or target changed"):
                        w.project_contract(state, base=w.head())

    def check_merge(self, folder, state, ticket, done, workflow, names, subject, merge):
        head, base = state["head"], state["base"]
        state.update(verified=head, number=1, phase="publish", prEvidence=w.digest("sealed PR"))
        jobs = [dict(name=name, run_id=5, head_sha=head, status="completed", conclusion="success",
                     html_url=f"https://example.test/jobs/{i}") for i, name in enumerate(names)]
        run = dict(id=5, path=workflow, event="pull_request", head_sha=head,
                   display_title=f"PR 1 at {base}..{head}", status="completed", conclusion="success")
        pull = dict(state="MERGED", title=subject, body="sealed PR", url="https://example.test/pull/1",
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
            w.close(folder, state)
            linear.assert_called_once()
        self.assertEqual(state["status"], done)
        self.assertEqual(state["phase"], "done")
