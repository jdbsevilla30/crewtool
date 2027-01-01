"""Run the same offline transition contract against each packaged runner."""
from pathlib import Path
import os
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = [ROOT / directory / "crewtool" for directory in ("plugins", "releases")]


class DistributionContract(unittest.TestCase):
    def test_shared_policy_and_recovery_have_identical_sources_and_are_pinned(self):
        for name in ("execution.py", "decisions.py", "supervision.py", "test_execution.py"):
            with self.subTest(name=name):
                copies = [(package / "workflow" / name).read_bytes() for package in PACKAGES]
                self.assertEqual(*copies)
                if not name.startswith("test_"):
                    for package in PACKAGES:
                        launcher = (package / "crewtool.py").read_text(encoding="utf8")
                        self.assertIn(f'"{name}"', launcher.split("def install_digest():")[1].split("def enrollment")[0])

    def test_offline_commands_in_both_distributions(self):
        for package in PACKAGES:
            with self.subTest(package=package):
                env = dict(os.environ, PYTHONPATH=str(package), PYTHONDONTWRITEBYTECODE="1",
                           LINEAR_API_KEY="", GIT_TERMINAL_PROMPT="0")
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-s", "workflow", "-p", "test_execution.py"],
                    cwd=package, env=env, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
