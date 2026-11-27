"""Round 3: literal expansion must survive old opcode reconstruction."""
import ast
import hashlib
import importlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable
from tests.legacy_spread_cases import CASES
from tests.equivalence import compare
from tests.oracles.legacy_native import behaviour


class LegacySpreadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        importlib.import_module('py39Decompiler.condition_graph')
        for version in ('3.5', '3.6', '3.7', '3.8'):
            importlib.import_module('py' + version.replace('.', '') + 'Decompiler')
        ast.unparse(ast.parse('pass'))
        manifest = json.loads((ROOT / 'tests/samples/legacy_spread_manifest.json').read_text(encoding='utf-8'))
        data = (ROOT / 'tests/samples' / manifest['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['sha256']:
            raise AssertionError('native spread fixture changed')
        cls.rows = json.loads(zlib.decompress(data))
        assert len(cls.rows) == manifest['case_count']

    def test_fixture_matrix_contains_every_case_and_version(self):
        self.assertEqual({(row['version'], row['name']) for row in self.rows},
                         {(version, name) for version in ('3.5', '3.6', '3.7', '3.8') for name in CASES})

    def test_ast_code_objects_and_behaviour_preserve_spreads(self):
        for row in self.rows:
            with self.subTest(version=row['version'], name=row['name']):
                module = importlib.import_module('py' + row['version'].replace('.', '') + 'Decompiler')
                with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                        mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                    source = module.decompile(portable.parse_pyc(bytes.fromhex(row['pyc_hex'])).code)
                expected_source = CASES[row['name']]
                self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(expected_source)))
                expected = compile(expected_source, 'spread.py', 'exec', dont_inherit=True)
                rebuilt = compile(source, 'spread.py', 'exec', dont_inherit=True)
                self.assertFalse(compare(expected, rebuilt))
                self.assertEqual(behaviour(rebuilt, [('f', [])]), row['behaviour'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
