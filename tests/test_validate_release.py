import pytest

from .validator_cli import ROOT, SCRIPTS, assert_validator

SCRIPT = SCRIPTS / "validate_release.py"
SUCCESS = "ok: release version {} consistent across VERSION, CHANGELOG.md, README.md\n"


@pytest.fixture
def release_tree(tmp_path):
    files = {
        "VERSION": "1.2.3\n",
        "CHANGELOG.md": "# Changelog\n\n## 1.2.3\n\n## 1.2.2\n",
        "README.md": "# Project\n\nCurrent version: **1.2.3**\n",
    }
    for name, contents in files.items():
        (tmp_path / name).write_text(contents, encoding="utf-8")
    return tmp_path


def test_consistent_release(release_tree):
    assert_validator(SCRIPT, "--root", release_tree, stdout=SUCCESS.format("1.2.3"))


@pytest.mark.parametrize(
    ("filename", "contents", "error"),
    [
        pytest.param(
            "CHANGELOG.md",
            "# Changelog\n\n## 1.2.4\n\n## 1.2.3\n",
            "VERSION 1.2.3 does not match latest CHANGELOG.md heading 1.2.4",
            id="latest-changelog-mismatch",
        ),
        pytest.param(
            "README.md",
            "Current version: **1.2.4**\n",
            "VERSION 1.2.3 does not match README.md version 1.2.4",
            id="readme-mismatch",
        ),
        pytest.param(
            "README.md",
            "# Project\n",
            "README.md is missing 'Current version: **X.Y.Z**'",
            id="missing-readme-entry",
        ),
        pytest.param(
            "VERSION",
            "1.2.x\n",
            "VERSION must be a bare X.Y.Z version, got '1.2.x'",
            id="unparseable-version",
        ),
    ],
)
def test_invalid_release(release_tree, filename, contents, error):
    (release_tree / filename).write_text(contents, encoding="utf-8")
    assert_validator(SCRIPT, "--root", release_tree, exit_code=1, stderr=f"error: {error}\n")


def test_repository_release():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert_validator(SCRIPT, stdout=SUCCESS.format(version))
