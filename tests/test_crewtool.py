"""Local checkout isolation and the new external launcher path."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/crewtool"
ENTRY = PLUGIN / "crewtool.py"
spec = importlib.util.spec_from_file_location("crewtool", ENTRY)
crewtool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(crewtool)
sys.path.insert(0, str(PLUGIN))
from workflow import run


class RosterDispatchTests(unittest.TestCase):
    def test_only_explicit_roster_can_skip_checkout(self):
        project = "760329b7-c2dc-4871-aea6-8bc665fb03f9"
        args = ["generate-roster", "--project", project]
        with patch.object(crewtool, "checkout") as checkout, patch("workflow.roster.generate") as generate, \
                patch("sys.stderr"), patch("builtins.print"):
            for command in (["info"], ["enable", "--profile", "configured"], ["disable"],
                            ["transition-package", "old", "new"], ["workflow", "status", "EX-1"],
                            ["generate-roster"], ["generate-roster", "--ready-state", "Todo"],
                            [*args, "--project", "OTHER"], [*args, "--next", "--diff"],
                            [*args, "--ready-state", "Todo", "--ready-state", "Later"]):
                with self.subTest(command=command), self.assertRaises(SystemExit) as error:
                    crewtool.main(command)
                self.assertEqual(error.exception.code, 2)
            generate.assert_not_called()
            for mode in (None, "dry-run", "next", "diff"):
                flags = ["--" + mode] if mode else []
                self.assertEqual(crewtool.main([*args, "--ready-state", "Todo", *flags]), 0)
                generate.assert_called_with(None, project, mode, ready="Todo")
            checkout.assert_not_called()


class GuidancePins(unittest.TestCase):
    def test_both_packages_pin_operator_worker_and_reference_text(self):
        real_read = Path.read_bytes
        for channel, previous in (
            ("plugins", "15909233da0ae82d32b82cbeff8ed3624d4c11aef16a42234844ca0d2429b98c"),
            ("releases", "453850b899305d5e0123c0c3fc5d420e307c936cc3cede4489f19c76553513fc"),
        ):
            package = PLUGIN.parents[1] / channel / "crewtool"
            spec = importlib.util.spec_from_file_location(channel, package / "crewtool.py")
            launcher = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(launcher)
            self.assertIn(previous, launcher.COMPATIBLE_INSTALLS)
            candidate = launcher.install_digest()
            self.assertNotEqual(previous, candidate)
            for path in ("workflow/worker.md", "workflow/usage.md", "skills/project-implement/SKILL.md"):
                def changed(file):
                    return real_read(file) + (b"change" if file == package / path else b"")

                with self.subTest(channel=channel, path=path), patch.object(Path, "read_bytes", changed):
                    self.assertNotEqual(launcher.install_digest(), candidate)


class CrewtoolTests(unittest.TestCase):
    def test_schema_is_pinned_and_enrollment_is_isolated(self):
        self.enable()
        pinned = crewtool.install_digest()
        real_read = Path.read_bytes

        def changed(path):
            data = real_read(path)
            return data + b"changed" if path == target else data

        for name in ("project_schema.py", "project.py", "roster.py", "implementation.py", "routing.py",
                     "providers.py", "telemetry.py", "worker.md"):
            target = PLUGIN / "workflow" / name
            with self.subTest(name=name), patch.object(Path, "read_bytes", changed):
                self.assertNotEqual(crewtool.install_digest(), pinned)
                with self.assertRaisesRegex(ValueError, "differs from the local pin"):
                    self.command("workflow", "status", "EX-1")
        self.assertEqual(crewtool.install_digest(), pinned)
        self.command("info")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/example/target.git")
        home = patch.object(Path, "home", return_value=self.root / "home")
        home.start()
        self.addCleanup(home.stop)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def command(self, *args):
        return crewtool.main(["--repo", str(self.repo), *args])

    def enable(self):
        self.command("enable", "--profile", "guarded-npm")

    def test_roster_direct_dispatch(self):
        with self.assertRaisesRegex(ValueError, "opt-in"):
            self.command("generate-roster")
        self.command("enable", "--profile", "configured", "--target", "trunk")
        original = Path.cwd()
        with patch("workflow.roster.generate", return_value="Roster is up to date") as generate, patch.object(
                crewtool.subprocess, "call") as worker:
            self.assertEqual(self.command("generate-roster"), 0)
            generate.assert_called_once_with("trunk", None, None)
            for mode in ("dry-run", "next", "diff"):
                self.command("generate-roster", "--project", "ABC", "--" + mode)
                generate.assert_called_with(None, "ABC", mode, ready=None)
            for flags in (("--next", "--diff"), ("--project", "A", "--project", "B"), ("--dry",)):
                with self.assertRaises(SystemExit), patch("sys.stderr"):
                    self.command("generate-roster", *flags)
            self.assertEqual(generate.call_count, 4)
            worker.assert_not_called()
        self.assertEqual(Path.cwd(), original)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_requires_opt_in_and_preserves_a_clean_worktree(self):
        with patch.object(crewtool.subprocess, "call") as invoke:
            for action in (("info",), ("workflow", "status", "EX-1")):
                with self.assertRaisesRegex(ValueError, "personal opt-in") as failure:
                    self.command(*action)
                message = str(failure.exception)
                self.assertIn("Installing Crewtool does not enable a checkout", message)
                if action != ("info",):
                    self.assertIn(f'--repo "{self.repo.resolve()}" info', message)
                self.assertIn(f'--repo "{self.repo.resolve()}" enable --profile <profile>', message)
            invoke.assert_not_called()
        self.assertFalse((Path.home() / ".crewtool/repositories").exists())
        self.enable()
        with patch.object(crewtool.subprocess, "call", return_value=9) as invoke:
            self.assertEqual(self.command("workflow", "resume", "EX-1"), 9)
            args, kwargs = invoke.call_args
            self.assertEqual(args[0][-2:], ["resume", "EX-1"])
            self.assertEqual(kwargs["cwd"], self.repo)
            self.assertEqual(kwargs["env"]["CREWTOOL_PROFILE"], "guarded-npm")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.command("disable")
        with self.assertRaisesRegex(ValueError, "personal opt-in"):
            self.command("info")

    def test_enrollment_does_not_follow_a_changed_origin_or_plugin(self):
        self.enable()
        with patch.object(crewtool, "install_digest", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "differs from the local pin"):
                self.command("workflow", "status", "EX-1")
        self.git("remote", "set-url", "origin", "https://github.com/example/other.git")
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            self.command("info")
        self.git("remote", "set-url", "--push", "origin", "https://github.com/example/target.git")
        with self.assertRaisesRegex(ValueError, "same GitHub repository"):
            self.command("info")

    def test_compatible_package_transition_preserves_the_configured_target(self):
        self.command("enable", "--profile", "configured", "--target", "trunk")
        pin = next((Path.home() / ".crewtool/repositories").glob("*.json"))
        enrolled = json.loads(pin.read_text(encoding="utf8"))
        # Development install_digest at 5599148b, independent of the candidate's allowlist.
        previous = "d971dde13a45a0005837ce5b5736cee0f8abde6c68a0b260e63c0f271ddae9c6"
        crewtool.save(pin, dict(enrolled, install=previous))
        self.command("info")
        with self.assertRaisesRegex(ValueError, "Existing package pin differs"):
            self.command("enable", "--profile", "configured")
        with self.assertRaisesRegex(ValueError, "transition refused"):
            self.command("transition-package", previous, "wrong")
        self.command("transition-package", previous, enrolled["install"])
        self.assertEqual(json.loads(pin.read_text(encoding="utf8")), enrolled)

    def test_configured_enrollment_is_guarded_and_target_bound(self):
        with self.assertRaisesRegex(ValueError, "requires the configured profile"):
            self.command("enable", "--profile", "guarded-npm", "--target", "trunk")
        with self.assertRaisesRegex(ValueError, "check-ref-format"):
            self.command("enable", "--profile", "configured", "--target", "../trunk")
        with patch("builtins.print") as output:
            self.command("enable", "--profile", "configured", "--target", "release/trunk")
        guidance = output.call_args.args[0]
        for phrase in ("origin/release/trunk", "first linearStates entry", "Ready for AI",
                       "existing unstarted status", "add one", "label", "workflow preflight KEY"):
            self.assertIn(phrase, guidance)
        with patch.object(crewtool.subprocess, "call", return_value=0) as invoke:
            self.assertEqual(self.command("workflow", "preflight"), 0)
            env = invoke.call_args.kwargs["env"]
            self.assertEqual(env["CREWTOOL_PROFILE"], "configured")
            self.assertEqual(env["CREWTOOL_TARGET"], "release/trunk")
            for action in (("/project-plan", "EX-1", "--auto-merge"), ("authorize", "EX-1", "name"),
                           ("attest-guarded", "EX-1", "version"), ("prepare", "EX-1", "name")):
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, "manual merge"):
                    self.command("workflow", *action)
            invoke.assert_called_once()
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_legacy_profile_stays_bound_to_its_origin_and_ticket_prefix(self):
        def fingerprint(value):
            return crewtool.hashlib.sha256(value.encode()).hexdigest()

        with patch.multiple(crewtool, LEGACY_ORIGIN=fingerprint("example/original"),
                            LEGACY_PROFILE=fingerprint("original"), LEGACY_TEAM=fingerprint("OLD")):
            with self.assertRaisesRegex(ValueError, "reserved"):
                self.command("enable", "--profile", "legacy")
            self.enable()
            with self.assertRaisesRegex(ValueError, "Reserved tickets"):
                self.command("workflow", "resume", "OLD-1")
            self.git("remote", "set-url", "origin", "https://github.com/example/original.git")
            with self.assertRaisesRegex(ValueError, "reserved"):
                self.enable()
            self.command("enable", "--profile", "original")
            with patch.object(crewtool.subprocess, "call", return_value=0) as invoke:
                self.command("workflow", "status", "OLD-1")
                self.assertEqual(invoke.call_args.kwargs["env"]["CREWTOOL_PROFILE"], "legacy")
            with self.assertRaisesRegex(ValueError, "original private launcher"):
                self.command("workflow", "admit-repair", "OLD-1")

    def test_generic_contract_does_not_require_the_old_launcher(self):
        self.enable()
        (self.repo / "package.json").write_text(json.dumps({"scripts": {"test": "node --test"}}))
        ci = self.repo / ".github/workflows"
        ci.mkdir(parents=True)
        (ci / "conventions.yml").touch()
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "fixture")
        base = self.git("rev-parse", "HEAD")
        original = Path.cwd()
        try:
            os.chdir(self.repo)
            with patch.dict(os.environ, CREWTOOL_PROFILE="guarded-npm"):
                run.require_published_launcher(base)
                guidance = run.phase_instructions(base, "guarded-npm", "verification")
                self.assertIn("complete base-to-head diff", guidance)
                self.assertIn("Guarded is the only approval tier", guidance)
        finally:
            os.chdir(original)
        with self.assertRaisesRegex(ValueError, "manual merge"):
            self.command("workflow", "/project-plan", "EX-1", "--auto-merge")


if __name__ == "__main__":
    unittest.main()
