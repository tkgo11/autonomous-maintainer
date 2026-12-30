#!/usr/bin/env python3
"""Check that repository tests and shell scripts are covered by Make and CI.

The parsers intentionally cover the simple Makefile and Actions YAML forms used
here; unknown command forms do not count as evidence that a script runs.
"""

import re
import shlex
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def makefile():
    targets, phony = {}, set()
    current = []
    for line in (ROOT / 'Makefile').read_text().splitlines():
        if line.startswith('\t'):
            for name in current:
                targets[name][1].append(line.strip())
            continue
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        match = re.match(r'^([\w. -]+):\s*(.*)$', line)
        current = []
        if not match:
            continue
        names, deps = match.group(1).split(), match.group(2).split()
        if names == ['.PHONY']:
            phony.update(deps)
        else:
            for name in names:
                targets.setdefault(name, ([], []))[0].extend(deps)
            current = names
    return targets, phony


def reachable_commands(targets, roots):
    seen, commands = set(), []
    def visit(name):
        if name in seen or name not in targets:
            return
        seen.add(name)
        deps, recipes = targets[name]
        commands.extend(recipes)
        for dep in deps:
            visit(dep)
    for root in roots:
        visit(root)
    return commands


def workflow():
    """Read jobs and their run steps from the workflow's indentation."""
    jobs, job, step, run_indent = {}, None, None, None
    in_jobs = False
    for line in (ROOT / '.github/workflows/validate.yml').read_text().splitlines():
        if re.match(r'^jobs:\s*$', line):
            in_jobs = True
            continue
        if in_jobs and re.match(r'^\S', line):
            in_jobs = False
        match = re.match(r'^  ([\w-]+):\s*$', line) if in_jobs else None
        if match:
            job = {'runner': '', 'steps': []}
            jobs[match.group(1)] = job
            step, run_indent = None, None
            continue
        if job is None or not in_jobs:
            continue
        match = re.match(r'^    runs-on:\s*(.*?)\s*$', line)
        if match:
            job['runner'] = match.group(1).strip('"\'')
        if re.match(r'^      - ', line):
            step = {'shell': '', 'run': ''}
            job['steps'].append(step)
            run_indent = None
        if step is None:
            continue
        match = re.match(r'^\s+(?:- )?shell:\s*(\S+)', line)
        if match:
            step['shell'] = match.group(1)
        match = re.match(r'^(\s+)(?:- )?run:\s*(.*)$', line)
        if match:
            value = match.group(2)
            run_indent = len(match.group(1)) if value in ('|', '>', '|-', '>-') else None
            if run_indent is None:
                step['run'] = value
            continue
        if run_indent is not None:
            indent = len(line) - len(line.lstrip())
            if line.strip() and indent <= run_indent:
                run_indent = None
            else:
                step['run'] += '\n' + line.strip()
    return jobs


def words(command):
    try:
        return shlex.split(command, comments=True)
    except ValueError:
        return []


def invokes(command, path):
    """Recognize direct interpreter or executable invocations, not mentions."""
    # Split simple shell command lists so a mention in echo or an argument to
    # another command does not count as execution.
    for part in re.split(r'(?:&&|\|\||;|\n)', command):
        tokens = words(part.strip().lstrip('@'))
        if not tokens:
            continue
        if tokens[0].removeprefix('./') == path:
            return True
        if re.fullmatch(r'(?:python(?:3(?:\.\d+)?)?|bash|sh|pwsh)', tokens[0]):
            for token in tokens[1:]:
                if token.removeprefix('./') == path:
                    return True
                if not token.startswith('-'):
                    break
    return False



class CoverageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.targets, cls.phony = makefile()
        cls.jobs = workflow()
        cls.steps = [step for job in cls.jobs.values() for step in job['steps']]
        cls.ci_commands = [step['run'] for step in cls.steps]
        cls.make_commands = reachable_commands(cls.targets, ['test'])
        # Include targets actually invoked by CI, including their prerequisites.
        for command in cls.ci_commands:
            tokens = words(command)
            if tokens and tokens[0] == 'make':
                cls.ci_commands.extend(reachable_commands(cls.targets, tokens[1:]))

    def test_test_scripts_have_runners(self):
        commands = self.make_commands + self.ci_commands
        paths = sorted((ROOT / 'tests').glob('test_*.py')) + sorted((ROOT / 'tests').glob('test_*.sh'))
        missing = [str(p.relative_to(ROOT)) for p in paths
                   if not any(invokes(c, str(p.relative_to(ROOT))) for c in commands)]
        self.assertEqual([], missing, 'Test scripts without a runner')

    def test_repository_scripts_have_runners(self):
        commands = self.make_commands + self.ci_commands
        missing = [str(p.relative_to(ROOT)) for p in sorted((ROOT / 'scripts').glob('*.py'))
                   if not any(invokes(c, str(p.relative_to(ROOT))) for c in commands)]
        self.assertEqual([], missing, 'Repository scripts without a runner')

    def test_shellcheck_covers_tracked_shell_scripts(self):
        tracked = subprocess.check_output(['git', 'ls-files', '-z', '--', '*.sh'], cwd=ROOT)
        paths = {p.decode() for p in tracked.split(b'\0') if p}
        checked = set()
        for step in self.steps:
            tokens = words(step['run'])
            if tokens and tokens[0] == 'shellcheck':
                checked.update(t.removeprefix('./') for t in tokens[1:] if not t.startswith('-'))
        self.assertEqual([], sorted(paths - checked), 'Shell scripts missing from shellcheck')

    def test_powershell_runs_on_linux_and_windows(self):
        for runner in ('ubuntu-latest', 'windows-latest'):
            with self.subTest(runner=runner):
                self.assertTrue(any(job['runner'] == runner and any(
                    step['shell'] == 'pwsh' and invokes(step['run'], 'tests/test_installers.ps1')
                    for step in job['steps']) for job in self.jobs.values()),
                    f'PowerShell installer test missing on {runner}')

    def test_phony_targets_exist(self):
        self.assertEqual([], sorted(self.phony - self.targets.keys()))

    def test_readme_make_targets_exist(self):
        readme = (ROOT / 'README.md').read_text()
        code = re.findall(r'```[^\n]*\n(.*?)```|`([^`\n]+)`', readme, re.S)
        referenced = set(re.findall(r'\bmake\s+([a-z][\w-]*)', '\n'.join(a or b for a, b in code)))
        self.assertEqual([], sorted(referenced - self.targets.keys()))

    def test_report_unpinned_actions(self):
        unpinned = []
        for path in sorted((ROOT / '.github/workflows').glob('*.y*ml')):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                match = re.match(r'^\s*(?:-\s*)?uses:\s*["\']?([^\s"\'#]+)', line)
                if not match:
                    continue
                action = match.group(1)
                if not re.search(r'@[0-9a-fA-F]{40}$', action):
                    unpinned.append(f'{path.relative_to(ROOT)}:{number}: {action}')
        for action in unpinned:
            print(f'WARNING: workflow action is not pinned to a full commit SHA: {action}', flush=True)


if __name__ == '__main__':
    unittest.main()
