"""Regression tests for checksum validation in temporary Git repositories."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


VALIDATOR = Path(__file__).resolve().parents[1] / "scripts" / "validate_checksums.py"


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def run_validator(repo, *args, external=None):
    # The audit hook detects reads as well as writes to the external sentinel.
    wrapper = '''
import os, runpy, sys
external = sys.argv.pop(1)
script = sys.argv.pop(1)
sys.argv[0] = script
def audit(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        if os.path.realpath(args[0]) == external:
            raise RuntimeError("external sentinel was opened")
sys.addaudithook(audit)
runpy.run_path(script, run_name="__main__")
'''
    return subprocess.run(
        [sys.executable, "-c", wrapper, str(external or ""),
         str(repo / "scripts" / "validate_checksums.py"), *args],
        cwd=repo, text=True, capture_output=True, timeout=10,
    )


class ChecksumPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "scripts").mkdir()
        shutil.copyfile(VALIDATOR, self.repo / "scripts" / "validate_checksums.py")
        for name in ("install.sh", "uninstall.sh"):
            path = self.repo / name
            path.write_text("#!/bin/sh\n")
            path.chmod(0o755)
        nested = self.repo / "package" / "nested"
        nested.mkdir(parents=True)
        (nested / "file.txt").write_text("tracked content\n")
        git(self.repo, "add", ".")

    def test_rejects_symlinked_parent_without_opening_external_file(self):
        self.assertEqual(run_validator(self.repo, "--write").returncode, 0)
        manifest = (self.repo / "CHECKSUMS.txt").read_bytes()
        outside = self.root / "outside"
        (outside / "nested").mkdir(parents=True)
        sentinel = outside / "nested" / "file.txt"
        sentinel.write_text("external sentinel\n")
        shutil.rmtree(self.repo / "package")
        (self.repo / "package").symlink_to(outside, target_is_directory=True)

        for args in ((), ("--write",)):
            with self.subTest(args=args):
                result = run_validator(self.repo, *args, external=sentinel)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("external sentinel was opened", result.stderr)
                self.assertIn("package", result.stderr)
                self.assertIn("symlink", result.stderr.lower())
                self.assertEqual(sentinel.read_text(), "external sentinel\n")
                self.assertEqual((self.repo / "CHECKSUMS.txt").read_bytes(), manifest)

    def test_nested_regular_paths_work_in_both_modes(self):
        written = run_validator(self.repo, "--write")
        self.assertEqual(written.returncode, 0, written.stderr)
        self.assertIn("./package/nested/file.txt", (self.repo / "CHECKSUMS.txt").read_text())
        checked = run_validator(self.repo)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_rejects_parent_symlink_even_when_target_is_inside_repo(self):
        target = self.repo / "other"
        (self.repo / "package" / "nested").rename(target)
        (self.repo / "package" / "nested").symlink_to(target, target_is_directory=True)
        result = run_validator(self.repo, "--write")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("package/nested", result.stderr)
        self.assertIn("symlink", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
