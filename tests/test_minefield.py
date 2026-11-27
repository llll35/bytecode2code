"""Frozen two-round minefield regressions: no test compilers needed here."""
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
import minefield
import pyc_to_bytecode as portable
from tests.equivalence import compare
from tests.oracles.minefield_native import observe


class MinefieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        importlib.import_module('py39Decompiler.condition_graph')
        for version in minefield.VERSIONS:
            package = 'py' + version.replace('.', '') + 'Decompiler'
            importlib.import_module(package)
        ast.unparse(ast.parse('pass'))
        cls.groups = {}
        for round_number in (1, 2):
            manifest = json.loads((ROOT / ('tests/samples/minefield_round%d_manifest.json' % round_number)).read_text(encoding='utf-8'))
            data = (ROOT / 'tests/samples' / manifest['file']).read_bytes()
            if hashlib.sha256(data).hexdigest() != manifest['sha256']:
                raise AssertionError('native minefield fixture changed')
            cls.groups[round_number] = json.loads(zlib.decompress(data))
            assert len(cls.groups[round_number]) == manifest['case_count']

    def test_fixture_integrity_and_both_rounds(self):
        for round_number, rows in self.groups.items():
            names = [name for name, case in minefield.CASES.items() if case[0] == round_number]
            requests = {request['name']: request for request in minefield.requests(names)}
            self.assertEqual({(row['version'], row['name']) for row in rows},
                             {(version, name) for version in minefield.VERSIONS for name in names})
            for row in rows:
                self.assertEqual(hashlib.sha256(bytes.fromhex(row['pyc_hex'])).hexdigest(), row['pyc_sha256'])
                self.assertEqual(hashlib.sha256(requests[row['name']]['source'].encode()).hexdigest(), row['source_sha256'])
                self.assertEqual(len(row['observations']), len(requests[row['name']]['scenarios']))

    def check_round(self, round_number):
        for row in self.groups[round_number]:
            with self.subTest(version=row['version'], name=row['name']):
                module = importlib.import_module('py' + row['version'].replace('.', '') + 'Decompiler')
                request = minefield.requests([row['name']])[0]
                with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                        mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                    parsed = portable.parse_pyc(bytes.fromhex(row['pyc_hex']))
                    portable.to_dict(parsed)
                    source = module.decompile(parsed.code)
                self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(request['source'])))
                expected = compile(request['source'], '<minefield:' + row['name'] + '>', 'exec', dont_inherit=True)
                actual = compile(source, expected.co_filename, 'exec', dont_inherit=True)
                self.assertFalse(compare(expected, actual))
                for index, scenario in enumerate(request['scenarios']):
                    self.assertEqual(observe(expected, request['kind'], scenario), observe(actual, request['kind'], scenario), index)

    def test_round1_literal_mappings_and_duplicate_keywords(self):
        self.check_round(1)

    def test_round2_truth_counts_loop_else_and_cleanup(self):
        self.check_round(2)

    def test_unconditional_bad_loop_is_bounded_and_restores_tracing(self):
        previous = sys.gettrace()
        bad = compile('def f(n, left, right, log):\n    while True:\n        pass\n', '<budget-test>', 'exec')
        result = observe(bad, 'loop', {'limit': 3, 'left': True, 'right': True})
        self.assertEqual(result['outcome'][0], 'raise')
        self.assertEqual(result['outcome'][1][0], 'LoopBudgetExceeded')
        self.assertIs(sys.gettrace(), previous)

    def test_worker_failures_are_not_skips_or_empty_successes(self):
        with mock.patch('pathlib.Path.is_file', return_value=False):
            group = minefield.check('3.5', ['literal_dict'])
        self.assertTrue(group['error'])
        self.assertEqual(group['results'], [])
        from types import SimpleNamespace
        request = minefield.requests(['literal_dict'])
        response = [{'name': 'literal_dict', 'observations': []}]
        with mock.patch.object(minefield.subprocess, 'run', return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(response), stderr='')):
            with self.assertRaisesRegex(RuntimeError, 'incomplete original observations'):
                minefield.invoke('unused.exe', request)


if __name__ == '__main__':
    unittest.main(verbosity=2)
