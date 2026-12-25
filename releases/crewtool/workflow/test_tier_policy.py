"""Policy regressions with public data and simulated external signature verification."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import mock_open, patch

import tier_policy as policy


class TierPolicy(unittest.TestCase):
    def test_guarded_paths_require_exact_approval(self):
        files = ["workflow/run.py", "workflow/scheduler.py", "workflow/tier_policy.py",
                 "workflow/test_run.py", "workflow/test_tier_policy.py",
                 "workflow/test_conventions.py", "workflow/usage.md",
                 ".agents/skills/project-plan/SKILL.md",
                 ".agents/skills/project-implement/SKILL.md"]
        self.assertTrue(policy.allowed_paths(files, files, "guarded"))
        self.assertFalse(policy.allowed_paths(["workflow/run.py"], "workflow/run.py.bak", "guarded"))
        self.assertFalse(policy.allowed_paths(files, files[:-1], "guarded"))
        self.assertFalse(policy.allowed_paths([1], [1], "guarded"))
        for path in files:
            self.assertFalse(policy.allowed_paths([path], ["CHANGELOG.md"], "guarded"))
            for tier in ("guided", "ui-only", ""):
                self.assertFalse(policy.allowed_paths([path], files, tier))
        for path in ["workflow", "workflow/other.py", ".agents/skills/other/SKILL.md",
                     ".git/config", ".GIT/index", "Workflow/run.py", "./workflow/run.py",
                     "src/../workflow/run.py", "workflow//run.py", r"workflow\run.py",
                     "/absolute", "C:/absolute", "-option", ":(glob)*", ""]:
            with self.subTest(path=path):
                self.assertFalse(policy.allowed_paths([path], [path], "guarded"))
        self.assertTrue(policy.allowed_paths(["src/app.py"], ["src/app.py"], "guided"))

    def setUp(self):
        self.path = "src/Reporting/Client/main.tsx"
        self.plan = dict(paths=[self.path], impact="cosmetic", hosted=False, units=False,
                         render="render", interaction="click", reason="Heading text only")
        self.context = ["org/repo", 1, "EX-1", "a" * 40, "b" * 40]

    @patch.object(policy, "GUARDED_TICKET", policy.sha(b"EX-9"))
    def test_recommendations(self):
        for impact, expected in [("logic", "guarded"), ("mixed", "guarded"),
                                 ("uncertain", "guarded"), ("local", "guided"),
                                 ("cosmetic", "ui-only")]:
            self.assertEqual(policy.recommend("EX-1", dict(self.plan, impact=impact)), expected)
        for key, plan in [("EX-9", self.plan), ("EX-1", dict(self.plan, hosted=True)),
                          ("EX-1", dict(self.plan, paths=["workflow/run.py"]))]:
            self.assertEqual(policy.recommend(key, plan), "guarded")
            self.assertFalse(policy.eligible(key, plan, "guided"))
        for change in [dict(units=True), dict(interaction=""), dict(paths=["tests/test.css"]),
                       dict(paths=[".github/workflows/conventions.yml"]), dict(impact="mixed")]:
            self.assertFalse(policy.eligible("EX-1", self.plan | change, "ui-only"))

    def test_behavior_disqualifies(self):
        old = "<main><h1>Old</h1></main>"
        self.assertTrue(policy.cosmetic(self.path, old, old.replace("Old", "New")))
        for change in ["<h1 hidden>", "<h1 onClick={save}>", "<h1 aria-live='polite'>"]:
            self.assertFalse(policy.cosmetic(self.path, old, old.replace("<h1>", change)))
        for wrapper in ["<button>{}</button>", "const query = `\n{}\n`"]:
            value = wrapper.format(old)
            self.assertFalse(policy.cosmetic(self.path, value, value.replace("Old", "New")))
        css = "src/Reporting/Client/style.css"
        style = ".title { color: #123456; }"
        self.assertTrue(policy.cosmetic(css, style, style.replace("123456", "abcdef")))
        for new in ["a { display: none; }", "run()", style + "@import 'x';"]:
            self.assertFalse(policy.cosmetic(css, style, new))
        for path in ["workflow/tier_policy.py", "AGENTS.md", ".agents/skills/x/SKILL.md",
                     ".github/workflows/tests.yml", "package.json"]:
            self.assertFalse(policy.safe_scope("a", "b", [path], "guided"))

    def test_form_values_are_not_display_labels(self):
        path = "src/Reporting/Client/index.html"
        for wrapper in ["<textarea>{}</textarea>", "<TEXTAREA\nname=notes>{}</TEXTAREA>",
                        "<select><option>{}</option></select>", "<style>{}</style>"]:
            old = wrapper.format("<p>Old</p>")
            with self.subTest(wrapper=wrapper):
                self.assertFalse(policy.cosmetic(path, old, old.replace("Old", "New")))
        self.assertTrue(policy.cosmetic(path, "<main><p>Old</p></main>",
                                        "<main><p>New</p></main>"))

    def packet(self, tier):
        commands = ["npm test"] if tier == "guided" else ["render", "click"]
        evidence = dict(self.plan, diff="diff", ticket="EX-1", policy=policy.VERSION, tier=tier,
                        base=self.context[3], head=self.context[4], version="c" * 64,
                        location="local",
                        checks=[dict(id="AC1", command=c, outcome="passed", result="ok",
                                     outputDigest=policy.sha(b"ok\n")) for c in commands])
        evidence["decision"] = dict(ticket="EX-1", policy=policy.VERSION, tier=tier,
                                    version="c" * 64, reason=evidence["reason"], confirmedAt=1)
        data = policy.statement(*self.context, "review", "maintainer", evidence)
        return dict(statement=data, evidence=evidence, signature="simulated")

    @staticmethod
    def body(packet):
        return "review\n\n" + policy.MARKER + policy.canonical(packet) + "\n-->"

    @patch.object(policy, "changes", return_value=("diff", ["src/Reporting/Client/main.tsx"]))
    @patch.object(policy, "safe_scope", return_value=True)
    def test_bound_statement(self, scope, changes):
        for tier in ("guided", "ui-only"):
            packet = self.packet(tier)
            body = self.body(packet)
            self.assertRaises(ValueError, policy.validate, body, *self.context)
            with patch.object(policy, "verify_signature", return_value=True):
                self.assertEqual(policy.validate(body, *self.context), tier)
                for i, wrong in enumerate(["other/repo", 2, "EX-2", "d" * 40, "f" * 40]):
                    context = self.context.copy()
                    context[i] = wrong
                    self.assertRaises(ValueError, policy.validate, body, *context)
                for invalid in ["", body + body, body.replace("review", "changed"),
                                body.replace("passed", "failed"), body.replace("ok", "forged")]:
                    self.assertRaises(ValueError, policy.validate, invalid, *self.context)
                check = packet["evidence"]["checks"][0]
                original = check.pop("outputDigest")
                self.assertRaises(ValueError, policy.validate, self.body(packet), *self.context)
                check["outputDigest"] = policy.sha(b"changed\nok\n")
                self.assertRaises(ValueError, policy.validate, self.body(packet), *self.context)
                check["outputDigest"] = original
                packet["evidence"]["checks"].pop()
                self.assertRaises(ValueError, policy.validate, self.body(packet), *self.context)
            with patch.object(policy, "verify_signature", return_value=False):
                self.assertRaises(ValueError, policy.validate, body, *self.context)

    @patch.object(policy, "changes", return_value=("diff", ["src/Reporting/Client/main.tsx"]))
    @patch.object(policy, "safe_scope", return_value=True)
    @patch.object(policy, "verify_signature", return_value=True)
    def test_hosted_decisions(self, signature, scope, changes):
        repo, number, ticket, base, head = self.context
        with patch("sys.stdout"):

            def decision(body, revision=head, source=repo):
                event = json.dumps(dict(number=number, pull_request=dict(
                    title=f"fix(app): label ({ticket})", body=body, base=dict(sha=base),
                    head=dict(sha=revision, repo=dict(full_name=source)))))
                output = mock_open()
                with patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_OUTPUT="output",
                                GITHUB_REPOSITORY=repo), patch.object(Path, "read_text", return_value=event), \
                        patch("builtins.open", output):
                    policy.hosted()
                return "".join(call.args[0] for call in output.return_value.write.call_args_list).splitlines()

            self.assertEqual(decision("ordinary PR"), [])
            for tier in ("guided", "ui-only"):
                body = self.body(self.packet(tier))
                self.assertEqual(decision(body), ["tier=" + tier])
                self.assertEqual(decision(body, revision="d" * 40), ["disputed=true"])
                self.assertEqual(decision(body, source="fork/repo"), ["disputed=true"])
                with patch.object(policy, "VERSION", "next"):
                    self.assertEqual(decision(body), ["disputed=true"])
                signature.return_value = False
                self.assertEqual(decision(body), ["disputed=true"])
                signature.return_value = True

    def test_hosted_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            event, output = Path(tmp, "event"), Path(tmp, "output")
            with patch.dict(os.environ, GITHUB_EVENT_PATH=str(event), GITHUB_OUTPUT=str(output),
                            GITHUB_REPOSITORY="org/repo"):
                for repo in ["fork/repo", "org/repo"]:
                    event.write_text(json.dumps(dict(number=1, pull_request=dict(
                        title="fix(app): label (EX-1)", body="<!-- verification-v1",
                        base=dict(sha="base"), head=dict(sha="head", repo=dict(full_name=repo))))))
                    with patch("sys.stdout"):
                        policy.hosted()
                self.assertEqual(output.read_text().splitlines(), ["disputed=true"] * 2)

    def test_suite_failure_propagation(self):
        # Exercise the repository's shell chain with stand-ins, without editing either suite.
        root = Path(__file__).resolve().parents[1]
        script = json.loads((root / "package.json").read_text())["scripts"]["test"]
        first, second = "dotnet test", "python -B -m unittest discover -s workflow"
        self.assertEqual(script, first + " && " + second)
        for nunit, python, expected in [(3, 0, ["NUnit"]), (0, 4, ["NUnit", "Python"]),
                                        (0, 0, ["NUnit", "Python"])]:
            def probe(name, code):
                return f'"{sys.executable}" -I -B -c "print(\'{name}\'); raise SystemExit({code})"'

            chain = script.replace(first, probe("NUnit", nunit)).replace(second, probe("Python", python))
            result = subprocess.run(chain, shell=True, capture_output=True, text=True, timeout=15,
                                    env=policy.child_environment())
            self.assertEqual(result.stdout.splitlines(), expected)
            self.assertEqual(result.returncode, nunit or python)

    @unittest.skipUnless(shutil.which("dotnet"), "Requires the .NET SDK")
    def test_real_suite_failures_and_recovery(self):
        # Reuse the packages cached by the preceding root NUnit run. The
        # disposable project has no application reference or network sources.
        root = Path(__file__).resolve().parents[1]
        script = json.loads((root / "package.json").read_text())["scripts"]["test"]
        self.assertEqual(script, "dotnet test && python -B -m unittest discover -s workflow")
        project = ET.parse(root / "tests/Reporting.Tests/Reporting.Tests.csproj")
        for group in project.findall("ItemGroup"):
            for ref in group.findall("ProjectReference"):
                group.remove(ref)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            project.write(folder / "Probe.csproj")
            (folder / "NuGet.Config").write_text(
                "<configuration><packageSources><clear/></packageSources></configuration>")
            (folder / "workflow").mkdir()
            cs = folder / "Probe.cs"
            py = folder / "workflow/test_probe.py"
            for stage in ("nunit", "python", "restored"):
                cs.write_text(
                    "public class Probe { [Test] public void NUnitProbe() { "
                    + ('Assert.Fail("NUnit sentinel");' if stage == "nunit" else "Assert.Pass();")
                    + " } }")
                py.write_text("import unittest\nclass Probe(unittest.TestCase):\n"
                              "    def test_python_probe(self):\n"
                              + ("        self.fail('Python sentinel')\n" if stage == "python"
                                 else "        print('Python restored')\n"))
                run = subprocess.run(script, cwd=folder, shell=True, timeout=120,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, errors="replace", env=policy.child_environment())
                if stage == "nunit" and run.returncode and "error NU1100: Unable to resolve" in run.stdout:
                    self.skipTest("Offline NUnit fixture requires dependencies cached by the root NUnit suite")
                self.assertEqual(run.returncode == 0, stage == "restored", run.stdout)
                if stage == "nunit":
                    self.assertIn("NUnit sentinel", run.stdout)
                    self.assertNotIn("Python restored", run.stdout)
                elif stage == "python":
                    self.assertIn("test_python_probe", run.stdout)
                    self.assertIn("Python sentinel", run.stdout)
                else:
                    self.assertIn("Python restored", run.stdout)

    def test_ci_contract(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/conventions.yml").read_text()
        conventions, tests = workflow.split("  automated-tests:")
        self.assertIn("workflow/conventions.py --pr", conventions)
        self.assertNotIn("unittest discover", conventions)
        self.assertIn("contents: read", conventions)
        self.assertEqual(workflow.count("uses: actions/checkout"), workflow.count("persist-credentials: false"))
        for token in ["name: Automated tests", "ubuntu-latest", "10.x", "22.x", "3.13",
                      "github.event.pull_request.base.sha", "run: npm test", "Authorized skip"]:
            self.assertIn(token, tests)
        self.assertLess(tests.index("tier_policy.py"), tests.index("run: npm test"))
        self.assertEqual(json.loads((root / "package.json").read_text())["scripts"]["test"],
                         "dotnet test && python -B -m unittest discover -s workflow")
