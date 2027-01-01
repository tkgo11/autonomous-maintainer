#!/usr/bin/env python3
"""Exercise release metadata validation in temporary repositories."""

import importlib.util
from contextlib import redirect_stderr
from io import StringIO
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/validate_release.py"
spec = importlib.util.spec_from_file_location("validate_release", SCRIPT)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


class ReleaseValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        for name, content in {
            "VERSION": "1.2.3\n",
            "CHANGELOG.md": "## 1.2.3\n",
            "README.md": "Current version: **1.2.3**\n",
        }.items():
            (self.root / name).write_text(content, encoding="utf-8")

    def run_validator(self):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root)],
            capture_output=True, text=True,
        )

    def test_regular_files_validate(self):
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok: release version 1.2.3", result.stdout)

    def test_symlinked_release_files_are_rejected(self):
        for name in ("VERSION", "CHANGELOG.md", "README.md"):
            with self.subTest(name=name):
                path = self.root / name
                content = path.read_text(encoding="utf-8")
                outside = self.base / name
                outside.write_text(content, encoding="utf-8")
                path.unlink()
                path.symlink_to(outside)
                result = self.run_validator()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("symbolic link", result.stderr)
                self.assertIn(name, result.stderr)
                path.unlink()
                path.write_text(content, encoding="utf-8")

    def test_symlinked_parent_is_rejected(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "manifest").write_text("content", encoding="utf-8")
        (self.root / "nested").symlink_to(outside, target_is_directory=True)
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit):
            validator.validate_release_path(self.root, self.root / "nested" / "manifest")
        self.assertIn("symbolic link", stderr.getvalue())
        self.assertIn("nested", stderr.getvalue())

    def test_outside_path_is_rejected(self):
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit):
            validator.validate_release_path(self.root, self.root / ".." / "outside")
        self.assertIn("outside repository root", stderr.getvalue())

    def test_missing_file_reports_existing_error(self):
        (self.root / "VERSION").unlink()
        result = self.run_validator()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"missing required release file: {self.root / 'VERSION'}", result.stderr)


if __name__ == "__main__":
    unittest.main()
