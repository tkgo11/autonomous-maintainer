from shutil import copyfile

import pytest

from .validator_cli import ROOT, SCRIPTS, assert_validator

SCRIPT = SCRIPTS / "validate_skill.py"
NAME_LINE = b"name: autonomous-maintainer-standalone\n"


@pytest.fixture
def skill_file(tmp_path):
    source = ROOT / "standalone"
    for relative in ("SKILL.md", "agents/openai.yaml", "assets/icon.svg"):
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source / relative, destination)
    return tmp_path / "SKILL.md"


def assert_valid_skill(path):
    contents = path.read_bytes()
    assert_validator(
        SCRIPT,
        path,
        stdout=f"ok: {path} ({len(contents.splitlines())} lines, {len(contents)} bytes, metadata ok)\n",
    )


def test_valid_skill(skill_file):
    assert_valid_skill(skill_file)


@pytest.mark.parametrize(
    ("name_line", "error"),
    [
        pytest.param(b"", "unknown skill name", id="missing-name"),
        pytest.param(b'name: ""\n', "unknown skill name", id="empty-name"),
        pytest.param(NAME_LINE * 2, "duplicate frontmatter key: name", id="duplicate-name"),
        pytest.param(
            b"name autonomous-maintainer-standalone\n",
            "unsupported or malformed frontmatter at line 2: 'name autonomous-maintainer-standalone'",
            id="malformed-yaml",
        ),
    ],
)
def test_invalid_frontmatter(skill_file, name_line, error):
    contents = skill_file.read_bytes()
    assert NAME_LINE in contents
    skill_file.write_bytes(contents.replace(NAME_LINE, name_line, 1))
    assert_validator(SCRIPT, skill_file, exit_code=1, stderr=f"error: {error}\n")


@pytest.mark.parametrize(
    ("prefix", "line_ending", "error"),
    [
        pytest.param(b"", b"\r\n", "use LF line endings", id="crlf"),
        pytest.param(b"\xef\xbb\xbf", b"\n", "UTF-8 BOM is not allowed before frontmatter", id="bom"),
        pytest.param(
            b"\xff",
            b"\n",
            "file is not valid UTF-8: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
            id="non-utf8",
        ),
    ],
)
def test_invalid_encoding_or_line_endings(skill_file, prefix, line_ending, error):
    contents = skill_file.read_bytes()
    skill_file.write_bytes(prefix + contents.replace(b"\n", line_ending))
    assert_validator(SCRIPT, skill_file, exit_code=1, stderr=f"error: {error}\n")


def test_repository_skills():
    for relative in ("SKILL.md", "standalone/SKILL.md"):
        assert_valid_skill(ROOT / relative)
