#!/usr/bin/env python3
"""Compare the shell and PowerShell installers of the standalone package offline."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = 'autonomous-maintainer-standalone'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(path):
    return {p.relative_to(path).as_posix(): sha(p) for p in path.rglob('*') if p.is_file()}


def run(command, env):
    result = subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, timeout=30)
    return result.returncode, result.stdout


def main():
    pwsh = shutil.which('pwsh')
    if not pwsh:
        print('SKIP: standalone cross-installer parity requires pwsh')
        return 1 if '--require-pwsh' in sys.argv else 0

    manifest = {}
    for line in (ROOT / 'CHECKSUMS.txt').read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  \./(.+)', line)
        assert match, f'invalid checksum entry: {line}'
        digest, path = match.groups()
        assert path not in manifest, f'duplicate checksum entry: {path}'
        manifest[path] = digest
    source = files(ROOT / 'standalone')
    assert source, 'standalone package is empty'
    assert {k.removeprefix('standalone/'): v for k, v in manifest.items()
            if k.startswith('standalone/')} == source, 'standalone checksums differ from package'

    with tempfile.TemporaryDirectory(prefix='standalone-parity-') as temp:
        root = Path(temp)
        cases = []
        for label in ('shell', 'powershell'):
            base = root / label
            home, prefix, tmp = base / 'home', base / 'prefix', base / 'tmp'
            runtime_tmp = base / 'runtime-tmp'
            for directory in (home, prefix, tmp, runtime_tmp):
                directory.mkdir(parents=True)
            env = os.environ.copy()
            env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(prefix),
                       TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp))
            if label == 'shell':
                install = ['bash', str(ROOT / 'install.sh'), '--variant', 'standalone', '--scope', 'user']
                uninstall = ['bash', str(ROOT / 'uninstall.sh'), '--variant', 'standalone', '--scope', 'user', '--yes']
            else:
                # Let PowerShell initialize with its own temp directory, then give
                # the installer a separate directory whose contents we can inspect.
                env.update(TMPDIR=str(runtime_tmp), TMP=str(runtime_tmp), TEMP=str(runtime_tmp),
                           PARITY_TMP=str(tmp))
                setup = ('$env:TMPDIR = $env:PARITY_TMP; $env:TMP = $env:PARITY_TMP; '
                         '$env:TEMP = $env:PARITY_TMP; ')
                def ps_command(script, arguments):
                    return [pwsh, '-NoLogo', '-NoProfile', '-NonInteractive', '-Command',
                            setup + "& $env:PARITY_ROOT/" + script + ' ' + arguments]
                env['PARITY_ROOT'] = str(ROOT)
                install = ps_command('install.ps1', '-Variant standalone -Scope user')
                uninstall = ps_command('uninstall.ps1', '-Variant standalone -Scope user -Confirm:$false')
            code, output = run(install, env)
            assert code == 0, f'{label} install failed ({code}):\n{output}'
            package = prefix / 'skills' / NAME
            installed = files(package)
            assert installed == source, f'{label} installed files or hashes differ: {installed} != {source}'
            identity = re.search(r'(?m)^name:\s*(.+?)\s*$', (package / 'SKILL.md').read_text(encoding='utf-8'))
            assert identity and identity.group(1).strip('"\'') == NAME, f'{label} skill identity differs'
            assert {k: manifest['standalone/' + k] for k in installed} == installed
            # A conflicting managed file must fail without --force and remain untouched.
            skill = package / 'SKILL.md'
            original = skill.read_bytes()
            skill.write_bytes(original + b'\nlocal conflict\n')
            failure, output = run(install, env)
            assert failure != 0, f'{label} accepted a conflict: {output}'
            assert skill.read_bytes() == original + b'\nlocal conflict\n'
            skill.write_bytes(original)
            before = files(package)
            removed, output = run(uninstall, env)
            assert removed == 0, f'{label} uninstall failed ({removed}):\n{output}'
            assert not package.exists(), f'{label} left package files or directories behind'
            assert not files(prefix), f'{label} left files in prefix'
            assert not files(tmp), f'{label} left files in installer temp directory'
            cases.append((code, failure, removed, before))
        assert cases[0] == cases[1], f'installer outcomes differ: {cases}'
    print('ok: standalone shell and PowerShell installation parity')
    return 0


if __name__ == '__main__':
    sys.exit(main())
