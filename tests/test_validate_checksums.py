"""Regression tests for safe checksum manifest regeneration."""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "validate_checksums.py"


class ManifestWriteTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        (self.root / "scripts").mkdir(parents=True)
        shutil.copy2(SCRIPT, self.root / "scripts" / SCRIPT.name)
        for name in ("install.sh", "uninstall.sh"):
            path = self.root / name
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            path.chmod(0o755)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        self.manifest = self.root / "CHECKSUMS.txt"

    def run_write(self):
        return subprocess.run(
            [sys.executable, str(self.root / "scripts" / SCRIPT.name), "--write"],
            cwd=self.root, capture_output=True, text=True, check=False,
        )

    def test_write_refuses_manifest_symlink(self):
        for target_exists in (True, False):
            with self.subTest(target_exists=target_exists):
                target = Path(self.temp.name) / "outside.txt"
                if target_exists:
                    target.write_text("keep me\n", encoding="utf-8")
                self.manifest.symlink_to(target)
                result = self.run_write()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("symbolic link", result.stderr)
                self.assertTrue(self.manifest.is_symlink())
                if target_exists:
                    self.assertEqual(target.read_text(encoding="utf-8"), "keep me\n")
                    target.unlink()
                else:
                    self.assertFalse(target.exists())
                self.manifest.unlink()

    def test_failed_replace_preserves_manifest_and_cleans_temp(self):
        self.manifest.write_text("previous manifest\n", encoding="utf-8")
        spec = importlib.util.spec_from_file_location("checksum_validator", self.root / "scripts" / SCRIPT.name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with mock.patch.object(os, "replace", side_effect=OSError("simulated replacement failure")), \
             mock.patch.object(sys, "argv", [str(SCRIPT), "--write"]), \
             self.assertRaises(SystemExit):
            module.main()
        self.assertEqual(self.manifest.read_text(encoding="utf-8"), "previous manifest\n")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         [".git", "CHECKSUMS.txt", "install.sh", "scripts", "uninstall.sh"])

    def test_write_is_deterministic(self):
        first = self.run_write()
        self.assertEqual(first.returncode, 0, first.stderr)
        content = self.manifest.read_bytes()
        second = self.run_write()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.manifest.read_bytes(), content)

    def test_new_manifest_respects_umask(self):
        result = subprocess.run(
            [sys.executable, str(self.root / "scripts" / SCRIPT.name), "--write"],
            cwd=self.root, capture_output=True, text=True, check=False,
            preexec_fn=lambda: os.umask(0o027),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.manifest.stat().st_mode & 0o777, 0o640)


if __name__ == "__main__":
    unittest.main()
