#!/usr/bin/env python3
"""Offline command-line regression tests for the supported frontmatter subset."""

import re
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

    def test_fenced_headings_do_not_change_structure(self):
        content = SOURCE + "\n```markdown\n# Autonomous Maintainer\n## 4. Fake\n---\n```\n"
        result = self.run_validator(content)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_required_section_inside_fence_is_rejected(self):
        content = SOURCE.replace("## 4. ", "```\n## 4. ", 1)
        content = content.replace("## 5. ", "```\n## 5. ", 1)
        result = self.run_validator(content)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("numbered sections", result.stderr)

    def test_unclosed_fence_is_rejected(self):
        content = SOURCE + "\n   ````python\n```\n~~~\n"
        result = self.run_validator(content)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("unclosed fenced code block", result.stderr)
        self.assertIn(f"{self.path}:{len(SOURCE.splitlines()) + 2}:", result.stderr)

    def test_tilde_fence_and_longer_closer(self):
        content = SOURCE + "\n  ~~~~markdown\n## 99. Fake\n---\n~~~\n  ~~~~~  \n"
        result = self.run_validator(content)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_fence_closer_cannot_have_trailing_text(self):
        content = SOURCE + "\n```\n``` still inside\n"
        result = self.run_validator(content)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("unclosed fenced code block", result.stderr)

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

    def test_invalid_svg_assets(self):
        asset = self.directory / "assets/icon.svg"
        cases = {
            "malformed XML": ('<svg><path bad="&"/></svg>', "XML"),
            "mismatched tags": ("<svg><path></svg>", "XML"),
            "wrong root": ("<html><svg></svg></html>", "root"),
            "wrong namespace": ('<svg xmlns="urn:other"></svg>', "root"),
            "incomplete document": ("<svg><path/>", "XML"),
        }
        for label, (content, message) in cases.items():
            with self.subTest(label=label):
                asset.write_text(content, encoding="utf-8")
                result = self.run_validator(SOURCE)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(str(asset), result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                if message == "XML":
                    self.assertRegex(result.stderr, r"line \d+, column \d+")

    def test_valid_svg_assets(self):
        asset = self.directory / "assets/icon.svg"
        for content in ('<svg xmlns="http://www.w3.org/2000/svg"><path/></svg>',
                        '<svg xmlns="http://www.w3.org/2000/svg"/>',
                        '<svg><path/></svg>',
                        '<s:svg xmlns:s="http://www.w3.org/2000/svg"/>'):
            with self.subTest(content=content):
                asset.write_text(content, encoding="utf-8")
                result = self.run_validator(SOURCE)
                self.assertEqual(result.returncode, 0, result.stderr)
    def test_metadata_and_asset_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            outside = Path(outside)
            for component in ("agents", "agents/openai.yaml", "assets", "assets/nested"):
                with self.subTest(component=component):
                    for name in ("agents", "assets"):
                        path = self.directory / name
                        if path.is_symlink():
                            path.unlink()
                        else:
                            shutil.rmtree(path)
                    shutil.copytree(ROOT / "agents", self.directory / "agents")
                    shutil.copytree(ROOT / "assets", self.directory / "assets")
                    target = self.directory / component
                    sentinel = outside / component.replace("/", "_")
                    if component == "agents":
                        shutil.copytree(target, sentinel)
                        shutil.rmtree(target)
                        target.symlink_to(sentinel, target_is_directory=True)
                    elif component == "agents/openai.yaml":
                        shutil.copy2(target, sentinel)
                        target.unlink()
                        target.symlink_to(sentinel)
                    elif component == "assets":
                        shutil.copytree(target, sentinel)
                        shutil.rmtree(target)
                        target.symlink_to(sentinel, target_is_directory=True)
                    else:
                        sentinel.mkdir()
                        shutil.copy2(next((ROOT / "assets").glob("*.svg")), sentinel / "icon.svg")
                        target.symlink_to(sentinel, target_is_directory=True)
                        metadata = self.directory / "agents/openai.yaml"
                        text = metadata.read_text(encoding="utf-8")
                        text = re.sub(r'(?m)^(  icon_small: ").*?("\s*)$',
                                      r'\1./assets/nested/icon.svg\2', text)
                        metadata.write_text(text, encoding="utf-8")
                    result = self.run_validator(SOURCE)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("symlink", result.stderr.lower())
                    self.assertIn(component, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
