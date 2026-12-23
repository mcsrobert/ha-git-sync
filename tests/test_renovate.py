import json
from pathlib import Path
import re
import unittest

from helpers import VALID_HACS

PRESET = json.loads((Path(__file__).parent.parent / 'default.json').read_text())


def matches(text):
    """What the preset's hacs.yaml managers extract from text, translated from JavaScript to Python regex."""
    found = []
    for manager in PRESET['customManagers']:
        if not any('hacs' in pattern for pattern in manager['managerFilePatterns']):
            continue
        for pattern in manager['matchStrings']:
            for match in re.finditer(pattern.replace('(?<', '(?P<'), text):
                found.append((manager['datasourceTemplate'], match.groupdict()))
    return found


class HacsManagersTest(unittest.TestCase):
    def test_every_entry_matches_exactly_one_manager(self):
        self.assertEqual(sorted(groups['depName'] for _, groups in matches(VALID_HACS)),
                         sorted(re.findall(r'repository: (\S+)', VALID_HACS)))

    def test_captures_quoted_and_unquoted_values(self):
        for quote in ('', '"', "'"):
            with self.subTest(quote=quote):
                text = (f'integrations:\n  - repository: hacs/integration\n    version: {quote}2.0.5{quote}\n'
                        f'    sha256: {quote}{"a" * 64}{quote}\n    asset: hacs.zip\n'
                        f'  - repository: o/r\n    version: {quote}v1{quote}\n'
                        f'    commit: {quote}{"b" * 40}{quote}\n')
                self.assertEqual(matches(text), [
                    ('github-release-attachments',
                     {'depName': 'hacs/integration', 'currentValue': '2.0.5', 'currentDigest': 'a' * 64}),
                    ('github-tags', {'depName': 'o/r', 'currentValue': 'v1', 'currentDigest': 'b' * 40}),
                ])


class ResourceManagerTest(unittest.TestCase):
    MANAGER = next(manager for manager in PRESET['customManagers'] if 'dashboard resources' in manager['description'])

    def extract(self, text):
        pattern = self.MANAGER['matchStrings'][0].replace('(?<', '(?P<')
        return [match.groupdict() for match in re.finditer(pattern, text)]

    def test_captures_the_repository_and_version_of_each_resource(self):
        text = ('lovelace:\n  resource_mode: yaml\n  resources:\n'
                '    - url: /local/community/RomRider/apexcharts-card/apexcharts-card.js?v=v2.2.3\n      type: module\n'
                '    - type: module\n      url: "/local/community/o/card/dist/card.js?v=V2.4.11"\n'
                '    - {url: /local/community/o/flow/flow.js?v=1.0.0+build, type: module}\n')
        expected = [
            {'depName': 'RomRider/apexcharts-card', 'currentValue': 'v2.2.3'},
            {'depName': 'o/card', 'currentValue': 'V2.4.11'},
            {'depName': 'o/flow', 'currentValue': '1.0.0+build'},
        ]
        self.assertEqual(self.extract(text), expected)
        self.assertEqual(self.extract(text.replace('\n', '\r\n')), expected)

    def test_captures_a_resource_on_the_first_line_of_an_included_file(self):
        self.assertEqual(self.extract('- url: /local/community/o/card/card.js?v=v1\n  type: module\n'),
                         [{'depName': 'o/card', 'currentValue': 'v1'}])

    def test_skips_other_resources(self):
        self.assertEqual(self.extract('    - url: /local/my-card.js?v=1\n'
                                      '    - url: https://cdn.example.com/local/community/o/card/card.js?v=1\n'
                                      '    # - url: /local/community/o/card/card.js?v=1\n'
                                      '    - url: /local/community/card/card.js?v=v1.0.0\n'), [])

    def test_uses_the_versioning_and_datasource_of_the_sha256_manager(self):
        sha256 = next(manager for manager in PRESET['customManagers'] if 'sha256' in manager['description'])
        for key in ('versioningTemplate', 'datasourceTemplate'):
            self.assertEqual(self.MANAGER[key], sha256[key])
