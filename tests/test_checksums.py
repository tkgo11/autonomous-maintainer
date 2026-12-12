"""Exercise release integrity through the public command line."""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def run(root, *args):
    return subprocess.run(args, cwd=root, text=True, capture_output=True)


@pytest.fixture
def release(tmp_path):
    shutil.copytree(ROOT, tmp_path, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.git', '__pycache__', '.pytest_cache'))
    assert run(tmp_path, 'git', 'init', '-q').returncode == 0
    assert run(tmp_path, 'git', 'add', '-f', '.').returncode == 0
    assert run(tmp_path, 'git', 'update-index', '--chmod=+x', 'install.sh', 'uninstall.sh').returncode == 0
    assert run(tmp_path, sys.executable, 'scripts/validate_checksums.py', '--write').returncode == 0
    return tmp_path


def validate(root):
    return run(root, sys.executable, 'scripts/validate_checksums.py')


def rewrite(root, old, new):
    path = root / 'CHECKSUMS.txt'
    data = path.read_text(encoding='utf-8')
    assert old in data
    path.write_text(data.replace(old, new, 1), encoding='utf-8', newline='\n')


def test_valid_manifest(release):
    assert validate(release).returncode == 0


@pytest.mark.parametrize('name', ['SKILL.md', 'standalone/assets/icon.svg', 'LICENSE.md'])
def test_shipped_file_untracked_and_unlisted(release, name):
    assert run(release, 'git', 'rm', '--cached', '-q', name).returncode == 0
    manifest = release / 'CHECKSUMS.txt'
    lines = manifest.read_text(encoding='utf-8').splitlines(keepends=True)
    manifest.write_text(''.join(line for line in lines if not line.rstrip().endswith('./' + name)), encoding='utf-8', newline='\n')
    assert validate(release).returncode != 0


def test_missing_path(release):
    (release / 'LICENSE.md').unlink()
    assert validate(release).returncode != 0


def test_duplicate_entry(release):
    path = release / 'CHECKSUMS.txt'
    lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
    path.write_text(lines[0] + ''.join(lines), encoding='utf-8', newline='\n')
    assert validate(release).returncode != 0


@pytest.mark.parametrize('old,new', [
    ('f355b181', 'sha256:f355b181'),
    ('f355b181', 'f355b18'),
    ('./.editorconfig', '././.editorconfig'),
    ('./agents/openai.yaml', './agents\\openai.yaml'),
])
def test_malformed_entry(release, old, new):
    rewrite(release, old, new)
    assert validate(release).returncode != 0


def test_installer_file_lists_disagree(release):
    path = release / 'install.ps1'
    path.write_text(path.read_text(encoding='utf-8').replace(
        "'assets/icon.svg'", "'assets/other.svg'", 1), encoding='utf-8', newline='\n')
    # Regenerate the digest so that this exercises consistency, not hashing.
    manifest = release / 'CHECKSUMS.txt'
    lines = manifest.read_text(encoding='utf-8').splitlines()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest.write_text(''.join((digest + '  ./install.ps1' if line.endswith('  ./install.ps1') else line) + '\n' for line in lines), encoding='utf-8', newline='\n')
    assert validate(release).returncode != 0


def test_manifest_managed_set_matches_installers(release):
    for prefix in ('', 'standalone/'):
        extra = release / (prefix + 'assets/extra.svg')
        extra.write_text('<svg/>', encoding='utf-8')
        assert run(release, 'git', 'add', str(extra.relative_to(release))).returncode == 0
    assert run(release, sys.executable, 'scripts/validate_checksums.py', '--write').returncode == 0
    assert validate(release).returncode != 0
