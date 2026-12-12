#!/usr/bin/env python3
"""Validate that VERSION, CHANGELOG.md, and README.md agree on the current version."""

from __future__ import annotations

import argparse
from datetime import date
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
RELEASE_RE = re.compile(r"([0-9]+\.[0-9]+\.[0-9]+)(?:\s+[—–-]\s+(\d{4}-\d{2}-\d{2}))?")


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        default=str(ROOT),
        help="repository root containing VERSION, CHANGELOG.md, and README.md",
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()

    version_file = root / "VERSION"
    changelog = root / "CHANGELOG.md"
    readme = root / "README.md"
    for path in (version_file, changelog, readme):
        if not path.is_file():
            fail(f"missing required release file: {path}")

    version = version_file.read_text(encoding="utf-8").removesuffix("\n")
    if not VERSION_RE.fullmatch(version):
        fail(f"VERSION:1 must be a normalized bare X.Y.Z version, got {version!r}")

    lines = changelog.read_text(encoding="utf-8").splitlines()
    sections = [(i, match.group(1)) for i, line in enumerate(lines)
                if (match := HEADING_RE.fullmatch(line))]
    releases = [(i, title) for i, title in sections if title.lower() != "unreleased"]
    if not releases:
        fail("CHANGELOG.md has no '## X.Y.Z' release heading")

    previous = None
    seen = {}
    for index, title in releases:
        match = RELEASE_RE.fullmatch(title)
        if not match or not VERSION_RE.fullmatch(match.group(1)):
            fail(f"CHANGELOG.md:{index + 1} invalid release heading {title!r}; expected normalized version and date")
        found, release_date = match.groups()
        if previous is None:
            if found != version:
                fail(f"VERSION:1 {version!r} does not match CHANGELOG.md:{index + 1} {found!r}")
            if not release_date:
                fail(f"CHANGELOG.md:{index + 1} release {found} has no date")
            try:
                date.fromisoformat(release_date)
            except ValueError:
                fail(f"CHANGELOG.md:{index + 1} invalid date {release_date!r}")
            end = next((i for i, _ in sections if i > index), len(lines))
            if not any(line.strip() for line in lines[index + 1:end]):
                fail(f"CHANGELOG.md:{index + 1} release {found} has an empty body")
        if found in seen:
            fail(f"CHANGELOG.md:{index + 1} duplicate version {found}; first at CHANGELOG.md:{seen[found]}")
        key = tuple(map(int, found.split(".")))
        if previous is not None and key >= previous[0]:
            fail(f"CHANGELOG.md:{index + 1} version {found} is not below CHANGELOG.md:{previous[2]} version {previous[1]}")
        seen[found] = index + 1
        previous = (key, found, index + 1)

    skill = root / "SKILL.md"
    if skill.is_file():
        skill_lines = skill.read_text(encoding="utf-8").splitlines()
        if skill_lines and skill_lines[0] == "---":
            for index, line in enumerate(skill_lines[1:], 1):
                if line == "---":
                    break
                match = re.fullmatch(r"version:\s*(.*?)\s*", line)
                if match:
                    value = match.group(1)
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    if value != version:
                        fail(f"SKILL.md:{index + 1} version {value!r} does not match VERSION:1 {version!r}")

    readme_text = readme.read_text(encoding="utf-8")
    readme_match = re.search(
        r"Current version: \*\*(\d+\.\d+\.\d+)\*\*",
        readme_text,
    )
    if not readme_match:
        fail("README.md is missing 'Current version: **X.Y.Z**'")
    if readme_match.group(1) != version:
        fail(
            f"VERSION:1 {version!r} does not match README.md:"
            f"{readme_text.count(chr(10), 0, readme_match.start()) + 1} "
            f"version {readme_match.group(1)!r}"
        )

    print(f"ok: release version {version} consistent across VERSION, CHANGELOG.md, README.md")


if __name__ == "__main__":
    main()
