"""Launcher coverage for the installed setup renderer and its inputs."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/crewtool"
with patch.object(sys, "path", [str(PLUGIN), *sys.path]):
    import crewtool
    from setup import scaffolds


class SetupInstallationTests(unittest.TestCase):
    def test_renderer_and_every_template_invalidate_enrollment(self):
        original = crewtool.install_digest()
        read = Path.read_bytes
        paths = [PLUGIN / name for name in ("setup/__init__.py", "setup/scaffolds.py",
                                            "workflow/standards.py", "workflow/conventions.py")]
        templates = list(scaffolds.TEMPLATES.rglob("*.tmpl"))
        self.assertGreaterEqual(len(templates), 7)

        def changed(path):
            return read(path) + (b"changed" if path == target else b"")

        for target in paths + templates:
            with self.subTest(path=target), patch.object(Path, "read_bytes", changed):
                self.assertNotEqual(crewtool.install_digest(), original)
        self.assertEqual(crewtool.install_digest(), original)
