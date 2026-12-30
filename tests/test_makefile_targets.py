#!/usr/bin/env python3
"""Exercise Make's install and uninstall interface in isolated directories."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ("SKILL.md", "agents/openai.yaml", "assets/icon.svg")
VARIANTS = {
    "": (("autonomous-maintainer", ROOT),),
    "-standalone": (("autonomous-maintainer-standalone", ROOT / "standalone"),),
    "-both": (("autonomous-maintainer", ROOT),
              ("autonomous-maintainer-standalone", ROOT / "standalone")),
}


class MakeTargetsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="make targets ")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.home = base / "home with spaces"
        self.project = base / "project with spaces ' and quotes"
        self.home.mkdir()
        self.project.mkdir()
        self.env = os.environ.copy()
        for name in ("CODEX_HOME", "PROJECT_DIR", "MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
            self.env.pop(name, None)
        self.env["HOME"] = str(self.home)

    def make(self, target, project=None):
        args = ["make", "--no-print-directory", target]
        if project is not None:
            args.append(f"PROJECT_DIR={project}")
        return subprocess.run(args, cwd=ROOT, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def test_install_uninstall_matrix(self):
        for scope in ("user", "project"):
            for suffix, variants in VARIANTS.items():
                with self.subTest(scope=scope, variant=suffix or "omx"):
                    project = self.project if scope == "project" else None
                    root = (self.project if project else self.home) / ".codex" / "skills"
                    result = self.make(f"install-{scope}{suffix}", project)
                    self.assertEqual(result.returncode, 0, result.stdout)
                    expected = {f"{name}/{rel}" for name, _ in variants for rel in FILES}
                    actual = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
                    self.assertEqual(actual, expected)
                    for name, source in variants:
                        for rel in FILES:
                            self.assertEqual((root / name / rel).read_bytes(),
                                             (source / rel).read_bytes())
                    result = self.make(f"uninstall-{scope}{suffix}", project)
                    self.assertEqual(result.returncode, 0, result.stdout)
                    self.assertEqual(list(root.iterdir()), [])
                    other = self.home if project else self.project
                    self.assertFalse(any(p.is_file() for p in (other / ".codex").rglob("*")))

    def test_project_dir_required(self):
        for action in ("install", "uninstall"):
            for suffix in VARIANTS:
                with self.subTest(action=action, variant=suffix):
                    result = self.make(f"{action}-project{suffix}")
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("PROJECT_DIR is required", result.stdout)
                    self.assertFalse((self.project / ".codex").exists())


if __name__ == "__main__":
    unittest.main()
