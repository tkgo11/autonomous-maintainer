#!/usr/bin/env python3
"""Exercise the release builder using isolated, offline package copies."""

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts/build_release.py"


class ReleaseArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.package = self.directory / "package"
        self.package.mkdir()
        self.manifest = (ROOT / "CHECKSUMS.txt").read_text(encoding="utf-8")
        (self.package / "CHECKSUMS.txt").write_text(self.manifest, encoding="utf-8")
        for line in self.manifest.splitlines():
            name = line.split("  ./", 1)[1]
            target = self.package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)

    def build(self, name="release.zip"):
        return subprocess.run(
            ["python3", str(BUILDER), "--root", str(self.package), str(self.directory / name)],
            capture_output=True, text=True,
        )

    def test_reproducible_complete_and_installable(self):
        (self.directory / "first").mkdir()
        (self.directory / "second").mkdir()
        first = self.build("first/release.zip")
        self.assertEqual(first.returncode, 0, first.stderr)
        # Different input timestamps and modes must not affect the result.
        for path in self.package.rglob("*"):
            if path.is_file():
                os.chmod(path, 0o600)
                os.utime(path, (1700000000, 1700000000))
        second = self.build("second/release.zip")
        self.assertEqual(second.returncode, 0, second.stderr)
        archive_path = self.directory / "first/release.zip"
        self.assertEqual(archive_path.read_bytes(), (self.directory / "second/release.zip").read_bytes())
        expected = dict(line.split("  ./", 1)[::-1] for line in self.manifest.splitlines())
        extracted = self.directory / "extracted"
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(archive.namelist(), sorted(expected))
            for info in archive.infolist():
                self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                mode = 0o755 if info.filename in {"install.sh", "uninstall.sh"} else 0o644
                self.assertEqual(stat.S_IMODE(info.external_attr >> 16), mode)
                self.assertEqual(hashlib.sha256(archive.read(info)).hexdigest(), expected[info.filename])
            archive.extractall(extracted)
        # zipfile does not restore executable modes; invoke the shipped entry point via bash.
        home = self.directory / "home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home))
        env.pop("CODEX_HOME", None)
        result = subprocess.run(["bash", str(extracted / "install.sh"), "--variant", "both"],
                                cwd=home, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for variant in ("autonomous-maintainer", "autonomous-maintainer-standalone"):
            self.assertTrue((home / ".codex/skills" / variant / "SKILL.md").is_file())

    def test_invalid_manifests_fail_before_archive_creation(self):
        cases = {
            "missing release file": "0" * 64 + "  ./missing-file\n",
            "duplicate checksum entry": self.manifest.splitlines()[0] + "\n",
            "unsafe checksum path": "0" * 64 + "  ./../escape\n",
        }
        for message, extra in cases.items():
            with self.subTest(message=message):
                (self.package / "CHECKSUMS.txt").write_text(self.manifest + extra, encoding="utf-8")
                result = self.build()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse((self.directory / "release.zip").exists())


if __name__ == "__main__":
    unittest.main()
