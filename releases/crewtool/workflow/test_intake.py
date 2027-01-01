"""Connector-free replay of a create, lost reply, receipt and conflicting export."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from workflow import intake


class IntakeRecovery(unittest.TestCase):
    def test_lost_reply_and_exact_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            draft = root / "draft.json"
            approved = dict(team="EX", project=None, workspace="fixture", title="Title",
                            description="Approved text", priority=1, state="Backlog")
            draft.write_text(json.dumps(approved), encoding="utf8")

            def save(path, value):
                path.write_text(json.dumps(value), encoding="utf8")

            def invoke(action, **fields):
                with redirect_stdout(StringIO()) as output:
                    intake.run(SimpleNamespace(intake_action=action, **fields), "example/repo", root, root, save)
                return json.loads(output.getvalue())

            first = invoke("claim", draft=draft)
            self.assertEqual(first["disposition"], "create-once")
            intent = first["intent"]
            self.assertEqual(invoke("claim", draft=draft)["disposition"], "reconcile")
            url = "https://linear.app/fixture/issue/EX-1"
            invoke("receipt", intent=intent, key="EX-1", url=url, state="Backlog")
            export = root / "specs/features/EX-1.md"
            export.parent.mkdir(parents=True)
            exact = f"# EX-1 Title\n\n{url}\n\nBacklog\n\nApproved text\n"
            for extra in ("\nConflicting instructions", "", "\nConflicting after completion"):
                export.write_text(exact + extra, encoding="utf8")
                if extra:
                    with self.assertRaisesRegex(ValueError, "differs"):
                        invoke("exported", intent=intent)
                else:
                    self.assertEqual(invoke("exported", intent=intent)["disposition"], "done")
