#!/usr/bin/env python3
"""Dependency-free structural validation for both maintained skill variants."""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REQUIRED_OPTIONS = {
    "mode",
    "focus",
    "feature_policy",
    "resume",
    "commit",
    "max_epochs",
    "quiescence_scans",
    "parallelism",
    "network",
    "candidate_retry_limit",
    "rewrite_policy",
    "compatibility",
    "delivery",
    "permission_fallback",
    "pr_state",
}

COMMON_REQUIRED = [
    "Never claim",
    "feature_policy=proactive",
    "| `feature_policy` | `off`, `documented`, `strong-evidence`, `proactive` | `proactive` |",
    "quiescence_scans",
    "max_epochs",
    "rewrite_policy=aggressive",
    "compatibility=observable-output",
    "delivery=pull-request",
    "observable-output",
    "pull request",
    "blocked-user-work",
    "resume-required",
    "awaiting-user-pr-approval",
    "explicit user approval",
]

SKILL_SPECS = {
    "autonomous-maintainer": {
        "title": "Autonomous Maintainer",
        "sections": list(range(1, 31)),
        "max_lines": 1000,
        "required_phrases": [
            "Do not invoke `$autopilot` inside this skill.",
            "Do not invoke `$ralph` inside this skill.",
            "Do not invoke `$security-review`",
            "Never merge the PR automatically.",
        ],
        "forbidden_patterns": [],
    },
    "autonomous-maintainer-standalone": {
        "title": "Autonomous Maintainer Standalone",
        "sections": list(range(1, 25)),
        "max_lines": 500,
        "required_phrases": [
            "external orchestration framework",
            ".autonomous-maintainer/",
            "review_kind=self",
            "independent read-only review",
            "Never merge it automatically.",
        ],
        "forbidden_patterns": [
            r"(?i)\bomx\b",
            r"(?i)ultragoal",
            r"\$team\b",
            r"\$code-review\b",
            r"\$ultraqa\b",
            r"\$ralplan\b",
            r"\$autopilot\b",
            r"\$ralph\b",
            r"\.omx/",
        ],
    },
}


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def parse_frontmatter(text: str, path: Path) -> dict[str, str]:
    def error(line: int, message: str) -> None:
        fail(f"{path}:{line}: {message}")

    lines = text.splitlines()
    if not lines or lines[0] != "---":
        error(1, "the first line must be the YAML frontmatter delimiter '---'")
    try:
        end = lines.index("---", 1)
    except ValueError:
        error(max(1, len(lines)), "missing closing YAML frontmatter delimiter")

    result: dict[str, str] = {}
    for line_no, line in enumerate(lines[1:end], start=2):
        if "\t" in line:
            error(line_no, "tabs are not allowed in frontmatter")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_-]+):\s*(.*)", line)
        if not match:
            error(line_no, "unsupported or malformed frontmatter; expected key: value")
        key, value = match.groups()
        value = value.strip()
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0] or value[0] in value[1:-1]:
                error(line_no, "unsupported or malformed quoted scalar")
            value = value[1:-1]
        elif value.startswith(("&", "*", "!", "[", "{", "|", ">")):
            error(line_no, "unsupported YAML scalar syntax")
        if key in result:
            error(line_no, f"duplicate frontmatter key: {key}")
        if key not in {"name", "description"}:
            error(line_no, f"unsupported frontmatter key: {key}")
        if key == "name" and value not in SKILL_SPECS:
            error(line_no, "unknown skill name")
        if key == "description" and (not value.strip() or len(value) > 1024):
            error(line_no, "description must be 1..1024 characters")
        result[key] = value
    for key in ("name", "description"):
        if key not in result:
            error(end + 1, f"missing frontmatter key: {key}")
    return result


def structural_text(text: str, path: Path) -> str:
    """Mask fenced body lines while preserving line boundaries for structural checks."""
    lines = text.splitlines(keepends=True)
    frontmatter_end = next(i for i in range(1, len(lines)) if lines[i].rstrip("\n") == "---")
    fence_char = None
    fence_length = 0
    fence_line = 0
    for i in range(frontmatter_end + 1, len(lines)):
        line = lines[i].rstrip("\n")
        if fence_char is None:
            opening = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if not opening:
                continue
            fence = opening.group(1)
            fence_char, fence_length, fence_line = fence[0], len(fence), i + 1
        elif re.fullmatch(r" {0,3}" + re.escape(fence_char) +
                          "{" + str(fence_length) + r",}[ \t]*", line):
            fence_char = None
        lines[i] = "\n" if lines[i].endswith("\n") else ""
    if fence_char is not None:
        fail(f"{path}:{fence_line}: unclosed fenced code block")
    return "".join(lines)


def validate_package_path(skill_dir: Path, relative_path: Path) -> Path:
    """Reject symlinks and paths resolving outside the skill package."""
    path = skill_dir
    try:
        for component in relative_path.parts:
            path = path / component
            if path.is_symlink():
                fail(f"{path}: symlink is not allowed in metadata or asset paths")
        resolved_root = skill_dir.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(resolved_root):
            fail(f"{path}: resolved path is outside skill directory {skill_dir}")
    except (OSError, RuntimeError, ValueError) as exc:
        fail(f"{path}: cannot validate package path: {exc}")
    return path


def validate_openai_metadata(skill_path: Path, skill_name: str) -> None:
    skill_dir = skill_path.parent
    metadata_path = validate_package_path(skill_dir, Path("agents/openai.yaml"))
    try:
        raw = metadata_path.read_bytes()
    except OSError as exc:
        fail(f"missing or unreadable Codex metadata {metadata_path}: {exc}")

    if raw.startswith(b"\xef\xbb\xbf"):
        fail(f"{metadata_path}: UTF-8 BOM is not allowed")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(f"{metadata_path}: not valid UTF-8: {exc}")
    if "\r\n" in text:
        fail(f"{metadata_path}: use LF line endings")
    if "\t" in text:
        fail(f"{metadata_path}: tabs are not allowed")

    # Only the two mappings and scalar forms used by the maintained metadata
    # are supported. Consume every line so stray or malformed YAML cannot hide
    # alongside the fields we inspect below.
    sections: dict[str, dict[str, str]] = {}
    section = None
    allowed = {
        "interface": {"display_name", "short_description", "icon_small", "icon_large", "default_prompt"},
        "policy": {"allow_implicit_invocation"},
    }
    for line_no, line in enumerate(text.split("\n"), 1):
        if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in line):
            fail(f"{metadata_path}:{line_no}: control characters are not allowed")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        top = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*):", line)
        if top:
            section = top.group(1)
            if section not in allowed:
                fail(f"{metadata_path}:{line_no}: unsupported mapping: {section}")
            if section in sections:
                fail(f"{metadata_path}:{line_no}: duplicate top-level key: {section}")
            sections[section] = {}
            continue
        entry = re.fullmatch(r"  ([A-Za-z_][A-Za-z0-9_-]*): (.+)", line)
        if not entry or section is None:
            fail(f"{metadata_path}:{line_no}: malformed or unsupported metadata mapping")
        key, token = entry.groups()
        if key not in allowed[section]:
            fail(f"{metadata_path}:{line_no}: unsupported key under {section}: {key}")
        if key in sections[section]:
            fail(f"{metadata_path}:{line_no}: duplicate key under {section}: {key}")
        if section == "interface":
            # Escapes and embedded quotes are outside the supported subset.
            if not re.fullmatch(r'"[^"\\\x00-\x1f\x7f]*"', token):
                fail(f"{metadata_path}:{line_no}: {key} must be a quoted string without escapes")
            value = token[1:-1]
        else:
            if token not in {"true", "false"}:
                fail(f"{metadata_path}:{line_no}: policy.{key} must be true or false")
            value = token
        sections[section][key] = value

    for name, keys in allowed.items():
        if name not in sections:
            fail(f"{metadata_path}: missing {name} mapping")
        for key in sorted(keys - sections[name].keys()):
            fail(f"{metadata_path}: missing {name}.{key}")

    interface = sections["interface"]
    display_name = interface["display_name"]
    short_description = interface["short_description"]
    icon_small = interface["icon_small"]
    icon_large = interface["icon_large"]
    default_prompt = interface["default_prompt"]

    if not display_name.strip():
        fail(f"{metadata_path}: display_name must not be empty")
    if not 25 <= len(short_description) <= 64:
        fail(
            f"{metadata_path}: short_description must be 25..64 characters "
            f"(got {len(short_description)})"
        )
    required_invocation = "$" + skill_name
    if required_invocation not in default_prompt:
        fail(
            f"{metadata_path}: default_prompt must explicitly reference "
            f"{required_invocation}"
        )

    for key, value in (("icon_small", icon_small), ("icon_large", icon_large)):
        if not value.startswith("./assets/") or ".." in Path(value).parts:
            fail(f"{metadata_path}: {key} must be a safe ./assets/... path")
        asset_path = validate_package_path(skill_dir, Path(value[2:]))
        if not asset_path.is_file():
            fail(f"{metadata_path}: referenced asset does not exist: {value}")
        if asset_path.suffix.lower() == ".svg":
            try:
                asset_text = asset_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                fail(f"{asset_path}: unreadable SVG: {exc}")
            try:
                root = ET.fromstring(asset_text)
            except ET.ParseError as exc:
                fail(f"{asset_path}: malformed SVG XML: {exc}")
            if root.tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                fail(f"{asset_path}: SVG root element must be svg in the SVG namespace or unqualified")


def validate(path: Path) -> None:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        fail(f"cannot read {path}: {exc}")

    if raw.startswith(b"\xef\xbb\xbf"):
        fail(f"{path}:1: UTF-8 BOM is not allowed before frontmatter")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        fail(f"{path}:{raw[:exc.start].count(bytes([10])) + 1}: file is not valid UTF-8: {exc}")
    if "\r\n" in text:
        fail(f"{path}:{text[:text.index(chr(13) + chr(10))].count(chr(10)) + 1}: use LF line endings")

    frontmatter = parse_frontmatter(text, path)
    unexpected_keys = sorted(set(frontmatter) - {"name", "description"})
    if unexpected_keys:
        fail("unsupported frontmatter keys: " + ", ".join(unexpected_keys))
    name = frontmatter.get("name", "")
    if name not in SKILL_SPECS:
        fail("unknown skill name")
    if not frontmatter.get("description", "").strip():
        fail("frontmatter description must not be empty")

    structure = structural_text(text, path)
    spec = SKILL_SPECS[name]
    title = spec["title"]
    if len(re.findall(rf"(?m)^# {re.escape(title)}\s*$", structure)) != 1:
        fail(f"{path}:1: expected exactly one '# {title}' title")

    section_numbers = [
        int(number) for number in re.findall(r"(?m)^##\s+(\d+)\.\s+", structure)
    ]
    if section_numbers != spec["sections"]:
        fail(f"numbered sections do not match contract: {section_numbers}")

    line_count = len(text.splitlines())
    if line_count > spec["max_lines"]:
        fail(f"{name} exceeds {spec['max_lines']} lines: {line_count}")

    invocation_match = re.search(
        r"(?ms)^## 3\. Invocation Contract\s*(.*?)(?=^## 4\.)", structure
    )
    if not invocation_match:
        fail("missing Invocation Contract section")
    invocation = invocation_match.group(1)
    missing_options = sorted(
        option for option in REQUIRED_OPTIONS if f"`{option}`" not in invocation
    )
    if missing_options:
        fail("Invocation Contract is missing options: " + ", ".join(missing_options))

    documented_rows = re.findall(r"(?m)^\| `([a-z_]+)` \|", invocation)
    if len(documented_rows) != len(set(documented_rows)):
        fail("Invocation Contract option table has duplicate option rows")
    documented_options = set(documented_rows)
    if documented_options != REQUIRED_OPTIONS:
        extra = sorted(documented_options - REQUIRED_OPTIONS)
        missing = sorted(REQUIRED_OPTIONS - documented_options)
        detail = []
        if missing:
            detail.append("missing from table: " + ", ".join(missing))
        if extra:
            detail.append("unknown to validator: " + ", ".join(extra))
        fail("Invocation Contract option table drift: " + "; ".join(detail))

    required = [*COMMON_REQUIRED, *spec["required_phrases"]]
    missing_phrases = [phrase for phrase in required if phrase not in text]
    if missing_phrases:
        fail("missing required safeguards: " + "; ".join(missing_phrases))

    forbidden = [
        pattern for pattern in spec["forbidden_patterns"] if re.search(pattern, text)
    ]
    if forbidden:
        fail("forbidden standalone dependencies found: " + "; ".join(forbidden))

    if any(
        re.search(pattern, text)
        for pattern in [r"\[Describe ", r"\[Specific action", r"(?m)^\s*(?:TODO|TBD)(?:[:\s]|$)"]
    ):
        fail("unresolved template placeholder found")

    validate_openai_metadata(path, name)

    print(f"ok: {path} ({line_count} lines, {len(raw)} bytes, metadata ok)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default="SKILL.md")
    args = parser.parse_args()
    validate(Path(args.path))


if __name__ == "__main__":
    main()
