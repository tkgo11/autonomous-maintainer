#!/usr/bin/env python3
"""Validate that CHECKSUMS.txt exactly covers the tracked package."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "CHECKSUMS.txt"
SELF = "CHECKSUMS.txt"
REQUIRED_EXECUTABLE = {"install.sh", "uninstall.sh"}
# These files configure GitHub automation rather than the shipped skill package.
# Excluding them keeps bot-generated workflow upgrades independent of package
# integrity metadata while all distributable artifacts remain checksummed.
NON_PACKAGE_FILES = {"renovate.json"}
NON_PACKAGE_PREFIXES = (".github/",)
# Files explicitly named in the documented release layout, independent of Git's index.
DOCUMENTED_FILES = {
    "SKILL.md", "agents/openai.yaml", "assets/icon.svg",
    "standalone/SKILL.md", "standalone/agents/openai.yaml", "standalone/assets/icon.svg",
    "install.sh", "install.ps1", "uninstall.sh", "uninstall.ps1",
    "scripts/validate_skill.py", "scripts/validate_checksums.py",
    "scripts/validate_release.py", "Makefile", "CHANGELOG.md", "LICENSE.md", "VERSION",
    "README.md",
}
LINE_RE = re.compile(r"^([0-9a-f]{64})  \./(.+)$")


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def tracked_paths() -> list[str]:
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        fail(f"cannot enumerate tracked files: {exc}")

    paths = []
    for item in result.stdout.split(b"\0"):
        if not item:
            continue
        try:
            rel = item.decode("utf-8")
        except UnicodeDecodeError:
            fail(f"tracked path is not valid UTF-8: {item!r}")
        if (
            rel != SELF
            and rel not in NON_PACKAGE_FILES
            and not rel.startswith(NON_PACKAGE_PREFIXES)
        ):
            paths.append(rel)
    paths.sort()

    try:
        stage_result = subprocess.run(
            ["git", "ls-files", "--stage", "-z"],
            cwd=ROOT,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        fail(f"cannot inspect tracked file modes: {exc}")

    modes: dict[str, str] = {}
    for record in stage_result.stdout.split(b"\0"):
        if not record:
            continue
        metadata, path_bytes = record.split(b"\t", 1)
        mode = metadata.split(b" ", 1)[0].decode("ascii")
        rel = path_bytes.decode("utf-8")
        modes[rel] = mode

    for rel in sorted(REQUIRED_EXECUTABLE):
        if modes.get(rel) != "100755":
            fail(f"{rel} must be tracked as executable (100755)")

    for rel in paths:
        path = ROOT / rel
        if path.is_symlink():
            fail(f"tracked symbolic links are not supported by the package manifest: {rel}")
        if not path.is_file():
            fail(f"tracked path is not a regular file: {rel}")
    return paths


def installer_files() -> set[str]:
    """Read the installers' literal lists without executing either installer."""
    patterns = {
        "install.sh": r'^MANAGED_FILES=\(([^\n]*)\)$',
        "install.ps1": r'^\$ManagedFiles = @\(([^\n]*)\)$',
    }
    lists = {}
    for name, pattern in patterns.items():
        try:
            content = (ROOT / name).read_text(encoding="utf-8")
        except OSError as exc:
            fail(f"cannot read installer {name}: {exc}")
        matches = re.findall(pattern, content, re.MULTILINE)
        if len(matches) != 1:
            fail(f"cannot parse managed file list in {name}")
        body = matches[0]
        token = r'"([^"\n]+)"' if name.endswith('.sh') else r"'([^'\n]+)'"
        items = re.findall(token, body)
        remainder = re.sub(token, '', body).replace(',', '').strip()
        if not items or remainder or len(items) != len(set(items)):
            fail(f"invalid managed file list in {name}")
        if any(not valid_path(item) for item in items):
            fail(f"invalid managed path in {name}")
        lists[name] = set(items)
    if lists["install.sh"] != lists["install.ps1"]:
        fail("installer managed file lists disagree")
    return lists["install.sh"]


def valid_path(rel: str) -> bool:
    return bool(rel) and "\\" not in rel and all(
        part not in ("", ".", "..") for part in rel.split("/")
    ) and not re.match(r"^[A-Za-z]:", rel)


def required_paths(paths: list[str]) -> set[str]:
    managed = installer_files()
    required = DOCUMENTED_FILES | managed | {f"standalone/{p}" for p in managed}
    missing = sorted(required - set(paths))
    if missing:
        fail("required release files are not tracked: " + ", ".join(missing))
    return required


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def render(paths: list[str]) -> str:
    return "".join(f"{digest(ROOT / rel)}  ./{rel}\n" for rel in paths)


def check(paths: list[str]) -> None:
    try:
        lines = MANIFEST.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        fail(f"cannot read {MANIFEST}: {exc}")

    entries: dict[str, str] = {}
    order: list[str] = []
    for number, line in enumerate(lines, start=1):
        match = LINE_RE.fullmatch(line)
        if not match:
            fail(f"malformed checksum line {number}: {line!r}")
        expected, rel = match.groups()
        if not valid_path(rel):
            fail(f"malformed checksum path on line {number}: {rel!r}")
        if rel in entries:
            fail(f"duplicate checksum entry: {rel}")
        if rel == SELF:
            fail("CHECKSUMS.txt must not checksum itself")
        entries[rel] = expected
        order.append(rel)

    if order != sorted(order):
        fail("CHECKSUMS.txt entries must be sorted by path")

    tracked = set(paths)
    listed = set(entries)
    managed = installer_files()
    expected_managed = managed | {f"standalone/{p}" for p in managed}
    manifest_managed = {
        p for p in listed
        if p in {"SKILL.md", "standalone/SKILL.md"}
        or p.startswith(("agents/", "assets/", "standalone/agents/", "standalone/assets/"))
    }
    if manifest_managed != expected_managed:
        fail("manifest and installer managed file sets disagree: " +
             ", ".join(sorted(manifest_managed ^ expected_managed)))
    missing = sorted(tracked - listed)
    extra = sorted(listed - tracked)
    if missing:
        fail("tracked files missing from CHECKSUMS.txt: " + ", ".join(missing))
    if extra:
        fail("stale checksum entries: " + ", ".join(extra))

    mismatches = [
        rel for rel in paths if digest(ROOT / rel) != entries[rel]
    ]
    if mismatches:
        fail("checksum mismatch: " + ", ".join(mismatches))

    print(f"ok: CHECKSUMS.txt covers {len(paths)} tracked files")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--write",
        action="store_true",
        help="regenerate CHECKSUMS.txt from the tracked working tree",
    )
    args = parser.parse_args()

    paths = tracked_paths()
    required_paths(paths)
    if args.write:
        MANIFEST.write_text(render(paths), encoding="utf-8", newline="\n")
        print(f"wrote: {MANIFEST} ({len(paths)} files)")
    else:
        check(paths)


if __name__ == "__main__":
    main()
