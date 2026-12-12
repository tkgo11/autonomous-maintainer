import os
import re
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
OPTION_NAME = re.compile(r"(?<![\w-])--?[a-zA-Z0-9][a-zA-Z0-9-]*(?![\w-])")
MANAGED_FILES = ("SKILL.md", "agents/openai.yaml", "assets/icon.svg")
OMX = ("autonomous-maintainer", ROOT)
STANDALONE = ("autonomous-maintainer-standalone", ROOT / "standalone")


@pytest.fixture
def command_env(tmp_path):
    sandbox = tmp_path.resolve()
    home = sandbox / "home"
    home.mkdir()
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "CODEX_HOME": str(sandbox / "codex home"),
        "TMPDIR": str(sandbox),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def run(command_env, *args):
    result = subprocess.run(
        args,
        cwd=ROOT,
        env=command_env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"{args!r} exited with {result.returncode}\n{result.stdout}{result.stderr}"
    )
    return result.stdout


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_readme_bash_options_match_help(command_env, script):
    help_text = run(command_env, "bash", f"./{script}", "--help")
    # Option rows may have aliases and a value before the description column.
    accepted = {
        name
        for line in help_text.splitlines()
        if line.lstrip().startswith("-")
        for name in OPTION_NAME.findall(re.split(r"\s{2,}", line.strip(), maxsplit=1)[0])
    }
    assert accepted, f"No options found in {script} --help"

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    script_name = re.escape(script)
    reference = re.search(rf"(?m)^\|\s*`{script_name}`\s*\|([^\n|]+)\|", readme)
    documented = set(OPTION_NAME.findall(reference[1])) if reference else set()
    assert documented == accepted, (
        f"{script}: documented but absent from help: {sorted(documented - accepted)}; "
        f"in help but missing from the README option list: {sorted(accepted - documented)}"
    )

    examples = re.findall(
        rf"(?m)(?:^[ \t]*|`)(?:bash[ \t]+)?(?:\./)?{script_name}[ \t]+([^`\n]+)",
        readme.replace("\\\n", " "),
    )
    unknown = set(OPTION_NAME.findall("\n".join(examples))) - accepted
    assert not unknown, f"{script}: unsupported options in README examples: {sorted(unknown)}"

    # Parse each advertised name before --help, which exits before any action.
    values = {
        "--variant": ("omx",),
        "--scope": ("user",),
        "--project-dir": (command_env["HOME"],),
    }
    for option in sorted(accepted):
        args = ("bash", f"./{script}", option, *values.get(option, ()), "--help")
        assert run(command_env, *args) == help_text


def file_contents(root):
    files = {}
    for path in root.rglob("*"):
        assert not path.is_symlink(), f"Unexpected symlink: {path}"
        if path.is_file():
            files[path.relative_to(root)] = path.read_bytes()
    return files


@pytest.mark.parametrize(
    ("variant_args", "packages"),
    [
        pytest.param((), (OMX,), id="default-omx"),
        pytest.param(("--variant", "standalone"), (STANDALONE,), id="standalone"),
        pytest.param(("--variant", "both"), (OMX, STANDALONE), id="both"),
    ],
)
def test_user_install_uninstall(tmp_path, command_env, variant_args, packages):
    sandbox = tmp_path.resolve()
    skills = Path(command_env["CODEX_HOME"]) / "skills"
    unrelated = skills / "other-skill" / "SKILL.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"---\nname: other-skill\n---\n")
    expected = {}
    for name, source in packages:
        target = skills / name
        target.mkdir(parents=True)
        (target / "local-notes.txt").write_bytes(b"keep me\n")
        for file in MANAGED_FILES:
            expected[(target / file).relative_to(sandbox)] = (source / file).read_bytes()
    before = file_contents(sandbox)

    run(command_env, "bash", "./install.sh", "--scope", "user", *variant_args)
    assert file_contents(sandbox) == before | expected

    run(command_env, "bash", "./uninstall.sh", "--scope", "user", *variant_args, "--yes")
    assert file_contents(sandbox) == before


def test_dry_run_leaves_tree_unchanged(tmp_path, command_env):
    def state():
        # Directory timestamps also reveal transient files that were created and removed.
        entries = {}
        for path in (tmp_path, *tmp_path.rglob("*")):
            metadata = path.lstat()
            entries[path] = (metadata.st_mode, metadata.st_mtime_ns, metadata.st_ctime_ns)
        return entries, file_contents(tmp_path)

    args = ("--variant", "both", "--scope", "user")
    before = state()
    run(command_env, "bash", "./install.sh", *args, "--dry-run")
    assert state() == before

    run(command_env, "bash", "./install.sh", *args)
    before = state()
    run(command_env, "bash", "./uninstall.sh", *args, "--dry-run")
    assert state() == before


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(("make", "checksums-check"), id="checksums"),
        pytest.param((sys.executable, "scripts/validate_release.py"), id="release"),
    ],
)
def test_checkout_validators(command_env, command):
    run(command_env, *command)
