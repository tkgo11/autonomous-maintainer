#!/usr/bin/env python3
"""Validate that CHECKSUMS.txt exactly covers the tracked package."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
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
        parent = ROOT
        for component in Path(rel).parts[:-1]:
            parent = parent / component
            if parent.is_symlink():
                fail(f"tracked path {rel} has a symlinked parent directory: {parent.relative_to(ROOT)}; replace it with a real directory")
            try:
                parent.resolve().relative_to(ROOT)
            except ValueError:
                fail(f"tracked path {rel} has a parent directory outside the repository: {parent}; restore it inside {ROOT}")
        if path.is_symlink():
            fail(f"tracked symbolic links are not supported by the package manifest: {rel}")
        if not path.is_file():
            fail(f"tracked path is not a regular file: {rel}")
    return paths


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def render(paths: list[str]) -> str:
    return "".join(f"{digest(ROOT / rel)}  ./{rel}\n" for rel in paths)


def write_manifest(content: str) -> None:
    temporary = None
    try:
        if MANIFEST.is_symlink():
            fail("CHECKSUMS.txt must not be a symbolic link")
        if MANIFEST.exists():
            mode = stat.S_IMODE(MANIFEST.stat().st_mode)
        else:
            mask = os.umask(0)
            os.umask(mask)
            mode = 0o666 & ~mask
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=MANIFEST.parent,
            prefix=".CHECKSUMS.txt.", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        temporary.chmod(mode)
        if MANIFEST.is_symlink():
            fail("CHECKSUMS.txt must not be a symbolic link")
        os.replace(temporary, MANIFEST)
    except OSError as exc:
        fail(f"cannot write CHECKSUMS.txt: {exc}")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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
    if args.write:
        write_manifest(render(paths))
        print(f"wrote: {MANIFEST} ({len(paths)} files)")
    else:
        check(paths)


if __name__ == "__main__":
    main()
