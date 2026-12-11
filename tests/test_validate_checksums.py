import hashlib
import subprocess

import pytest

from .validator_cli import ROOT, SCRIPTS, assert_validator

SCRIPT = SCRIPTS / "validate_checksums.py"
MANIFEST = "CHECKSUMS.txt"


def checksum_entry(path, contents):
    return f"{hashlib.sha256(contents).hexdigest()}  ./{path}\n"


@pytest.fixture
def package(tmp_path):
    files = {
        "data/payload.txt": b"abc\n",
        # Only the index modes matter. These placeholders are never executed.
        "install.sh": b"",
        "scripts/validate_checksums.py": SCRIPT.read_bytes(),
        "uninstall.sh": b"",
    }
    for relative, contents in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    (tmp_path / MANIFEST).write_text(
        "".join(checksum_entry(path, contents) for path, contents in sorted(files.items())),
        encoding="utf-8",
    )
    for args in (
        ("init", "--quiet", "--template="),
        ("add", "--", "."),
        ("update-index", "--chmod=+x", "--", "install.sh", "uninstall.sh"),
    ):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, timeout=5)
    return tmp_path


def snapshot(package):
    return {
        path.relative_to(package): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in package.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(package).parts
    }


def assert_read_only_check(package, **expected):
    before = snapshot(package)
    assert_validator(package / "scripts/validate_checksums.py", **expected)
    assert snapshot(package) == before


def test_valid_manifest(package):
    assert_read_only_check(package, stdout="ok: CHECKSUMS.txt covers 4 tracked files\n")


def test_changed_byte(package):
    (package / "data/payload.txt").write_bytes(b"abd\n")
    assert_read_only_check(package, exit_code=1, stderr="error: checksum mismatch: data/payload.txt\n")


def test_missing_tracked_file(package):
    (package / "data/payload.txt").unlink()
    assert_read_only_check(
        package, exit_code=1, stderr="error: tracked path is not a regular file: data/payload.txt\n"
    )


def test_missing_checksum_entry(package):
    manifest = package / MANIFEST
    _, remaining_entries = manifest.read_text(encoding="utf-8").split("\n", 1)
    manifest.write_text(remaining_entries, encoding="utf-8")
    assert_read_only_check(
        package,
        exit_code=1,
        stderr="error: tracked files missing from CHECKSUMS.txt: data/payload.txt\n",
    )


def test_extra_file_with_stale_entry(package):
    (package / "extra.txt").write_bytes(b"extra\n")
    manifest = package / MANIFEST
    first_entry, remaining_entries = manifest.read_text(encoding="utf-8").split("\n", 1)
    manifest.write_text(
        first_entry + "\n" + checksum_entry("extra.txt", b"extra\n") + remaining_entries,
        encoding="utf-8",
    )
    assert_read_only_check(
        package, exit_code=1, stderr="error: stale checksum entries: extra.txt\n"
    )


def test_malformed_checksum_line(package):
    manifest = package / MANIFEST
    _, remaining_entries = manifest.read_text(encoding="utf-8").split("\n", 1)
    manifest.write_text("bad-digest  ./data/payload.txt\n" + remaining_entries, encoding="utf-8")
    assert_read_only_check(
        package,
        exit_code=1,
        stderr="error: malformed checksum line 1: 'bad-digest  ./data/payload.txt'\n",
    )


def test_repository_checksums():
    entries = (ROOT / MANIFEST).read_text(encoding="utf-8").splitlines()
    assert_validator(SCRIPT, stdout=f"ok: CHECKSUMS.txt covers {len(entries)} tracked files\n")
