#!/usr/bin/env python3
"""Require immutable references for external workflow actions and workflows."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USES = re.compile(r'^\s*(?:-\s*)?uses\s*:\s*(.*?)\s*$')
PIN = re.compile(r'[^\s@/]+/[^\s@/]+(?:/[^\s@]+)*@[0-9a-fA-F]{40}')


def unpinned_uses(text):
    failures = []
    for number, line in enumerate(text.splitlines(), 1):
        match = USES.match(line)
        if not match:
            continue
        value = match.group(1).split(' #', 1)[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not value.startswith('./') and not PIN.fullmatch(value):
            failures.append((number, value))
    return failures


class WorkflowPinningTest(unittest.TestCase):
    def test_workflows_use_immutable_refs(self):
        workflows = sorted((ROOT / '.github/workflows').glob('*.yml'))
        workflows += sorted((ROOT / '.github/workflows').glob('*.yaml'))
        self.assertTrue(workflows, 'No workflow files found')
        failures = [f'{path.relative_to(ROOT)}:{number}: {value}'
                    for path in workflows
                    for number, value in unpinned_uses(path.read_text())]
        self.assertEqual([], failures, 'External workflow uses must have full commit SHAs')

    def test_reference_forms(self):
        sha = 'a' * 40
        valid = f'''  - uses: actions/checkout@{sha} # v7
    uses: "owner/repo/path@{sha}"
  - uses: ./.github/actions/local
'''
        invalid = '''  - uses: actions/checkout@v7
    uses: owner/repo@abcdef
    uses: docker://example/image:latest
    uses: owner/repo@${{ inputs.ref }}
'''
        self.assertEqual([], unpinned_uses(valid))
        self.assertEqual([1, 2, 3, 4], [n for n, _ in unpinned_uses(invalid)])


if __name__ == '__main__':
    unittest.main()
