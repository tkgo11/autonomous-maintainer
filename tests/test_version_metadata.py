"""Regression cases for the release metadata command (also runnable by pytest)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "validate_release.py"


class VersionMetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write("VERSION", "2.3.0\n")
        self.write("README.md", "Current version: **2.3.0**\n")
        self.write("CHANGELOG.md", "# Changelog\n\n## Unreleased\n\n## 2.3.0 — 2026-09-12\n\n- Entry\n\n## 2.2.0 — 2026-07-30\n\n- Older\n")
        self.write("SKILL.md", "---\nname: example\nversion: 2.3.0\n---\n")

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def run_validator(self):
        return subprocess.run([sys.executable, str(VALIDATOR), "--root", str(self.root)], capture_output=True, text=True)

    def assert_invalid(self, *parts):
        result = self.run_validator()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        for part in parts:
            self.assertIn(part, result.stderr)

    def test_main_tree_is_valid(self):
        result = subprocess.run([sys.executable, str(VALIDATOR)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valid_fixture(self):
        self.assertEqual(self.run_validator().returncode, 0)

    def test_version_must_be_normalized(self):
        self.write("VERSION", "02.3.0\n")
        self.write("CHANGELOG.md", "## 02.3.0 — 2026-09-12\n\n- Entry\n")
        self.write("README.md", "Current version: **02.3.0**\n")
        self.assert_invalid("VERSION", "02.3.0")

    def test_version_rejects_whitespace(self):
        self.write("VERSION", " 2.3.0\n")
        self.assert_invalid("VERSION:1", "2.3.0")

    def test_optional_skill_version(self):
        self.write("SKILL.md", "---\nname: example\n---\nversion: 1.0.0\n")
        self.assertEqual(self.run_validator().returncode, 0)

    def test_prerelease_heading_is_not_an_exact_match(self):
        self.write("CHANGELOG.md", "## 2.3.0-beta — 2026-09-12\n\n- Entry\n")
        self.assert_invalid("CHANGELOG.md:1")

    def test_heading_mismatch_identifies_lines_and_values(self):
        self.write("VERSION", "2.4.0\n")
        self.assert_invalid("VERSION:1", "2.4.0", "CHANGELOG.md:5", "2.3.0")

    def test_newest_release_needs_date(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## 2.3.0\n\n- Entry\n")
        self.assert_invalid("CHANGELOG.md:3", "date")

    def test_newest_release_needs_body(self):
        self.write("CHANGELOG.md", "# Changelog\n\n## 2.3.0 — 2026-09-12\n\n## 2.2.0 — 2026-07-30\n\n- Older\n")
        self.assert_invalid("CHANGELOG.md:3", "body")

    def test_duplicate_versions(self):
        self.write("CHANGELOG.md", "## 2.3.0 — 2026-09-12\n\n- One\n\n## 2.3.0 — 2026-08-01\n\n- Two\n")
        self.assert_invalid("CHANGELOG.md:5", "2.3.0", "duplicate")

    def test_descending_order(self):
        self.write("CHANGELOG.md", "## 2.3.0 — 2026-09-12\n\n- One\n\n## 2.4.0 — 2026-08-01\n\n- Two\n")
        self.assert_invalid("CHANGELOG.md:5", "2.4.0", "2.3.0")

    def test_skill_mismatch_identifies_lines_and_values(self):
        self.write("SKILL.md", "---\nname: example\nversion: '2.2.0'\n---\n")
        self.assert_invalid("SKILL.md:3", "2.2.0", "VERSION:1", "2.3.0")


if __name__ == "__main__":
    unittest.main()
