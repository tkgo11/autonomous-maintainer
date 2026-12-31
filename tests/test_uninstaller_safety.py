#!/usr/bin/env python3
"""Offline safety checks for the shell installers, using disposable homes only."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NAMES = {"omx": "autonomous-maintainer", "standalone": "autonomous-maintainer-standalone"}
MANAGED = ("SKILL.md", "agents/openai.yaml", "assets/icon.svg")


def snapshot(root):
    """Capture paths, file contents and modes, including empty directories."""
    result = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        result[rel] = (path.stat().st_mode, path.read_bytes() if path.is_file() else None)
    return result


class InstallerSafety(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()
        self.env = os.environ.copy()
        self.env.update(HOME=str(self.home), CODEX_HOME=str(self.home / "custom-codex"))

    def run_script(self, script, variant="omx", scope="user", *extra):
        args = ["bash", str(ROOT / script), "--variant", variant, "--scope", scope]
        if scope == "project":
            args += ["--project-dir", str(self.project)]
        if script == "uninstall.sh":
            args.append("--yes")
        return subprocess.run(args + list(extra), cwd=self.project, env=self.env,
                              text=True, capture_output=True)

    def skill(self, variant, scope):
        base = self.home / "custom-codex" if scope == "user" else self.project / ".codex"
        return base / "skills" / NAMES[variant]

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_modified_managed_files_survive_uninstall(self):
        for scope in ("user", "project"):
            for variant in NAMES:
                for rel in MANAGED:
                    with self.subTest(scope=scope, variant=variant, file=rel):
                        self.ok(self.run_script("install.sh", variant, scope, "--force"))
                        skill = self.skill(variant, scope)
                        edited = skill / rel
                        edited.write_bytes(edited.read_bytes() + b"\nuser edit\n")
                        expected = edited.read_bytes()
                        result = self.run_script("uninstall.sh", variant, scope)
                        self.assertTrue(edited.exists() and edited.read_bytes() == expected,
                                        f"edited {rel} lost (exit {result.returncode}): {result.stdout}{result.stderr}")

    def test_foreign_files_and_empty_directory(self):
        for scope in ("user", "project"):
            for variant in NAMES:
                with self.subTest(scope=scope, variant=variant):
                    self.ok(self.run_script("install.sh", variant, scope))
                    skill = self.skill(variant, scope)
                    sibling = skill.parent / "unrelated.txt"
                    sibling.write_bytes(b"sibling")
                    foreign = skill / "agents" / "personal.txt"
                    foreign.write_bytes(b"personal")
                    self.ok(self.run_script("uninstall.sh", variant, scope))
                    self.assertEqual(foreign.read_bytes(), b"personal")
                    self.assertEqual(sibling.read_bytes(), b"sibling")
                    self.assertTrue(skill.is_dir())
                    foreign.unlink()
                    (skill / "agents").rmdir()
                    skill.rmdir()
                    self.ok(self.run_script("install.sh", variant, scope))
                    self.ok(self.run_script("uninstall.sh", variant, scope))
                    self.assertFalse(skill.exists())
                    self.assertEqual(sibling.read_bytes(), b"sibling")

    def test_uninstall_absent_and_twice_are_noops(self):
        for scope in ("user", "project"):
            with self.subTest(scope=scope):
                before = snapshot(self.root)
                result = self.run_script("uninstall.sh", "both", scope)
                self.ok(result)
                self.assertIn("not installed", result.stdout.lower())
                self.assertEqual(snapshot(self.root), before)
                self.ok(self.run_script("install.sh", "both", scope))
                self.ok(self.run_script("uninstall.sh", "both", scope))
                before = snapshot(self.root)
                result = self.run_script("uninstall.sh", "both", scope)
                self.ok(result)
                self.assertIn("not installed", result.stdout.lower())
                self.assertEqual(snapshot(self.root), before)

    def test_conflicts_backups_and_variants(self):
        for scope in ("user", "project"):
            for first, second in (("omx", "standalone"), ("standalone", "omx")):
                with self.subTest(scope=scope, first=first):
                    self.ok(self.run_script("install.sh", first, scope))
                    first_dir = self.skill(first, scope)
                    original = snapshot(first_dir)
                    self.ok(self.run_script("install.sh", first, scope))
                    self.ok(self.run_script("install.sh", first, scope, "--force"))
                    self.assertEqual(snapshot(first_dir), original)
                    self.ok(self.run_script("install.sh", second, scope))
                    self.assertEqual(snapshot(first_dir), original)
                    edited = first_dir / "SKILL.md"
                    edited.write_bytes(edited.read_bytes() + b"\nuser edit\n")
                    content = edited.read_bytes()
                    before = snapshot(self.root)
                    result = self.run_script("install.sh", first, scope)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(snapshot(self.root), before)
                    second_before = snapshot(self.skill(second, scope))
                    self.ok(self.run_script("install.sh", "both", scope, "--force"))
                    backups = list(first_dir.glob("SKILL.md.backup-*"))
                    self.assertTrue(any(p.read_bytes() == content for p in backups))
                    self.assertEqual(snapshot(self.skill(second, scope)), second_before)
                    self.ok(self.run_script("install.sh", "both", scope))
                    self.ok(self.run_script("install.sh", "both", scope, "--force"))
                    self.assertTrue(any(p.exists() and p.read_bytes() == content for p in backups))
                    self.ok(self.run_script("uninstall.sh", "both", scope))
                    self.assertTrue(any(p.exists() and p.read_bytes() == content for p in backups))

    def test_dry_run_never_changes_tree(self):
        for scope in ("user", "project"):
            with self.subTest(scope=scope):
                before = snapshot(self.root)
                self.ok(self.run_script("install.sh", "both", scope, "--dry-run"))
                self.ok(self.run_script("uninstall.sh", "both", scope, "--dry-run"))
                self.assertEqual(snapshot(self.root), before)
                self.ok(self.run_script("install.sh", "both", scope))
                edited = self.skill("omx", scope) / "SKILL.md"
                edited.write_bytes(edited.read_bytes() + b"\nedit\n")
                before = snapshot(self.root)
                self.ok(self.run_script("install.sh", "both", scope, "--force", "--dry-run"))
                self.ok(self.run_script("uninstall.sh", "both", scope, "--dry-run"))
                self.assertEqual(snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
