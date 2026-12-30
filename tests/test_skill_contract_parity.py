#!/usr/bin/env python3
"""Offline contract checks for the two skill packages."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = (ROOT / 'SKILL.md', ROOT / 'standalone/SKILL.md')
OPTIONS = {
    'mode', 'focus', 'feature_policy', 'resume', 'commit', 'max_epochs',
    'quiescence_scans', 'parallelism', 'network', 'candidate_retry_limit',
    'rewrite_policy', 'compatibility', 'delivery', 'permission_fallback', 'pr_state',
}
TERMINAL_MARKERS = {'blocked-user-work', 'resume-required', 'awaiting-user-pr-approval'}
FORBIDDEN = (r'(?i)\bomx\b', r'(?i)ultragoal', r'\$team\b', r'\$code-review\b',
             r'\$ultraqa\b', r'\$ralplan\b', r'\$autopilot\b', r'\$ralph\b', r'\.omx/')


def read(path):
    return path.read_text(encoding='utf-8')


def option_table(text):
    match = re.search(r'^\| Option \| Values \| Default \| Effect \|[ \t]*\n'
                      r'\|[^\n]+\|[ \t]*\n((?:\|[^\n]+\|[ \t]*\n)+)', text, re.M)
    if not match:
        raise ValueError('option table missing or malformed')
    result = {}
    for row in match.group(1).splitlines():
        cells = [cell.strip() for cell in row.strip('|').split('|')]
        if len(cells) != 4 or not re.fullmatch(r'`[a-z_]+`', cells[0]):
            raise ValueError('malformed option row: ' + row)
        name = cells[0].strip('`')
        if name in result:
            raise ValueError('duplicate option: ' + name)
        # Compare the complete values cell, not just backticked tokens: words
        # such as "integer" and "categories" carry contract meaning too.
        result[name] = (cells[1], cells[2])
    return result


class SkillContractParity(unittest.TestCase):
    def test_option_tables(self):
        tables = [option_table(read(path)) for path in VARIANTS]
        for path, table in zip(VARIANTS, tables):
            self.assertEqual(OPTIONS, set(table), str(path))
        self.assertEqual(tables[0], tables[1])

    def test_examples_only_use_declared_options(self):
        for path in (ROOT / 'examples/invocations.md', ROOT / 'examples/AGENTS.md.snippet'):
            names = set(re.findall(r'\b([a-z][a-z_]*)=', read(path)))
            self.assertTrue(names, str(path))
            for variant in VARIANTS:
                self.assertEqual(set(), names - set(option_table(read(variant))), str(path))

    def test_terminal_markers_match(self):
        for path in VARIANTS:
            tokens = set(re.findall(r'`([a-z]+(?:-[a-z]+)+)`', read(path)))
            self.assertEqual(TERMINAL_MARKERS, tokens & TERMINAL_MARKERS, str(path))

    def test_standalone_has_no_omx_dependencies(self):
        text = read(VARIANTS[1])
        for pattern in FORBIDDEN:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, text))

    def test_omx_required_helpers_are_routed(self):
        text = read(VARIANTS[0])
        routing = text.split('Routing rules:', 1)[1].split('Tool absence', 1)[0]
        declared = set(re.findall(r'\buse `\$([a-z][a-z-]*)', routing))
        required = set(re.findall(r'\bInvoke `\$([a-z][a-z-]*)`', text))
        self.assertTrue(required, 'no mandatory helper invocations found')
        self.assertLessEqual(required, declared)

    def test_metadata_and_icons(self):
        for path, name in zip(VARIANTS, ('autonomous-maintainer', 'autonomous-maintainer-standalone')):
            metadata = read(path.parent / 'agents/openai.yaml')
            prompt = re.findall(r'^\s*default_prompt:\s*"([^"\n]+)"\s*$', metadata, re.M)
            self.assertEqual(1, len(prompt), str(path))
            self.assertEqual([name], re.findall(r'\$([a-z][a-z-]*)', prompt[0]))
            for key in ('icon_small', 'icon_large'):
                icons = re.findall(r'^\s*' + key + r':\s*"([^"\n]+)"\s*$', metadata, re.M)
                self.assertEqual(['./assets/icon.svg'], icons, str(path))
                self.assertTrue((path.parent / icons[0]).is_file(), str(path))


if __name__ == '__main__':
    unittest.main()
