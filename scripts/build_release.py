#!/usr/bin/env python3
"""Build a reproducible ZIP from the files listed in CHECKSUMS.txt."""

from __future__ import annotations

import argparse
import hashlib
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
LINE = re.compile(r"^([0-9a-f]{64})  \./(.+)$")
EXECUTABLES = {"install.sh", "uninstall.sh"}


def build(root: Path, output: Path) -> None:
    entries: dict[str, bytes] = {}
    for number, line in enumerate((root / "CHECKSUMS.txt").read_text(encoding="utf-8").splitlines(), 1):
        match = LINE.fullmatch(line)
        if not match:
            raise ValueError(f"malformed checksum line {number}")
        expected, name = match.groups()
        path = PurePosixPath(name)
        if (path.is_absolute() or str(path) != name or ".." in path.parts
                or "\\" in name or name == "CHECKSUMS.txt"):
            raise ValueError(f"unsafe checksum path: {name}")
        if name in entries:
            raise ValueError(f"duplicate checksum entry: {name}")
        source = root.joinpath(*path.parts)
        if any(p.is_symlink() for p in (source, *source.parents) if p != root.parent):
            raise ValueError(f"symbolic links are not supported: {name}")
        if not source.is_file():
            raise ValueError(f"missing release file: {name}")
        data = source.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"checksum mismatch: {name}")
        entries[name] = data

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            mode = 0o755 if name in EXECUTABLES else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(info, data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="output ZIP path")
    parser.add_argument("--root", type=Path, default=ROOT, help="package root")
    args = parser.parse_args()
    try:
        build(args.root.resolve(), args.output)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
