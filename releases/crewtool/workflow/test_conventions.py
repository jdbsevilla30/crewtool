import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import conventions as policy


class Conventions(unittest.TestCase):
    def test_subjects(self):
        policy.validate("docs: explain setup")
        policy.validate("feat(api)!: replace endpoint (ABC-2)\n\nBREAKING CHANGE: removed v1", "ABC-2")
        for subject in ("update", "fix: change ABC-2", "fix(api): change",
                        "fix(api): change ABC-20", "fix(api): ABC-2", "Initial commit",
                        "Merge pull request #1 from org/name"):
            with self.subTest(subject=subject), self.assertRaises(ValueError):
                policy.validate(subject, "ABC-2")
        policy.validate("Initial commit", root=True)
        policy.validate("Merge pull request #1 from org/name", merge=True)
        self.assertEqual(policy.branch_ticket("ai/abc-2-work"), "ABC-2")

    def test_hook_and_ci(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory, "workflow/conventions.py")
            script.parent.mkdir()
            shutil.copy(policy.__file__, script)
            env = dict(os.environ, GITHUB_HEAD_REF="ai/EX-1")

            def run(*args, ok=True):
                result = subprocess.run(args, cwd=directory, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                return result.stdout.strip()

            run("git", "init", "-b", "ai/EX-1")
            run("git", "config", "user.name", "Test")
            run("git", "config", "user.email", "test@example.invalid")
            run("git", "config", "commit.gpgsign", "false")
            run(sys.executable, str(script), "--install")
            commit = ("git", "commit", "--allow-empty", "-m")
            run(*commit, "Initial setup")
            run(*commit, "Initial setup", ok=False)
            run(*commit, "fix(api): missing ticket", ok=False)
            title = "fix(api): handle input (EX-1)"
            run(*commit, title)
            ci = (sys.executable, str(script), "--pr")
            env.update(BASE_SHA="HEAD~1", HEAD_SHA="HEAD", PR_TITLE=title)
            run(*ci)
            env["PR_TITLE"] = "fix: no scope EX-1"
            run(*ci, ok=False)
            env.update(PR_TITLE=title, BASE_SHA="HEAD~3")
            run(*commit, "bad", "--no-verify")
            run(*commit, title)
            run(*ci, ok=False)
