#!/usr/bin/env python3
"""Offline command-line regression tests for the supported frontmatter subset."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts/validate_skill.py"
SOURCE = (ROOT / "SKILL.md").read_text(encoding="utf-8")


class FrontmatterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        shutil.copytree(ROOT / "agents", self.directory / "agents")
        shutil.copytree(ROOT / "assets", self.directory / "assets")
        self.path = self.directory / "SKILL.md"

    def run_validator(self, content):
        self.path.write_bytes(content.encode("utf-8"))
        return subprocess.run([sys.executable, str(VALIDATOR), str(self.path)],
                              capture_output=True, text=True, timeout=5)

    def test_invalid_frontmatter(self):
        name = "name: autonomous-maintainer"
        description = 'description: "Use OMX'
        cases = {
            "missing opening": (SOURCE.removeprefix("---\n"), 1, "first line"),
            "missing closing": (SOURCE.replace("\n---\n", "\n", 1), len(SOURCE.splitlines()) - 1, "closing"),
            "duplicate": (SOURCE.replace(name, name + "\n" + name, 1), 3, "duplicate"),
            "missing colon": (SOURCE.replace(name, "name autonomous-maintainer", 1), 2, "malformed"),
            "tab": (SOURCE.replace(name, "name:\tautonomous-maintainer", 1), 2, "tabs"),
            "BOM": ("\ufeff" + SOURCE, 1, "BOM"),
            "CRLF": (SOURCE.replace("\n", "\r\n"), 1, "LF"),
            "large value": (SOURCE.replace(description, 'description: "' + 'x' * 1_000_000 + 'Use OMX', 1), 3, "1024"),
            "anchor": (SOURCE.replace(name, "name: &skill autonomous-maintainer", 1), 2, "YAML"),
            "alias": (SOURCE.replace(name, "name: *skill", 1), 2, "YAML"),
            "unicode name": (SOURCE.replace(name, "name: 維持管理", 1), 2, "name"),
            "empty": ("", 1, "first line"),
            "frontmatter only": (SOURCE.split("\n---\n", 1)[0] + "\n---\n", 1, "title"),
            "spaces in name": (SOURCE.replace(name, "name: autonomous maintainer", 1), 2, "name"),
            "slash in name": (SOURCE.replace(name, "name: ../autonomous-maintainer", 1), 2, "name"),
            "backslash in name": (SOURCE.replace(name, "name: a\\b", 1), 2, "name"),
            "invalid version": (SOURCE.replace(name, name + "\nversion: not-semver", 1), 3, "unsupported"),
        }
        for label, (content, line, message) in cases.items():
            with self.subTest(label=label):
                result = self.run_validator(content)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(f"{self.path}:{line}:", result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_invalid_metadata_structure(self):
        metadata_path = self.directory / "agents/openai.yaml"
        original = metadata_path.read_text(encoding="utf-8")
        cases = {
            "invalid mapping": original + "  broken entry\n",
            "wrong indentation": original + "   stray: value\n",
            "duplicate nested key": original + "  allow_implicit_invocation: false\n",
            "incomplete collection": original.replace("  allow_implicit_invocation: true", "  allow_implicit_invocation: ["),
            "interface scalar": original.replace("interface:\n", "interface: scalar\n", 1),
            "policy scalar": original.replace("policy:\n", "policy: scalar\n", 1),
        }
        for label, metadata in cases.items():
            with self.subTest(label=label):
                metadata_path.write_text(metadata, encoding="utf-8")
                result = self.run_validator(SOURCE)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(str(metadata_path), result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_valid_unicode_description_and_quoted_name(self):
        content = SOURCE.replace("name: autonomous-maintainer", 'name: "autonomous-maintainer"', 1)
        content = content.replace("Use OMX", "Use OMX — 日本語", 1)
        result = self.run_validator(content)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
