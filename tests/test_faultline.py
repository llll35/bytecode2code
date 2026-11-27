"""Replay the six native faultline rounds without historical interpreters."""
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
import faultline
from pyc_to_bytecode import parse_pyc
from tests.equivalence import compare
from tests.oracles.faultline_native import bounded_behaviour


class FaultlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {request['name']: request for request in faultline.requests_for()}
        cls.backends = {version: importlib.import_module(faultline.package_name(version))
                        for version in faultline.LEGACY_SOURCE_VERSIONS}
        # Preload the host's lazy imports before disabling native helpers.
        importlib.import_module('py39Decompiler.condition_graph')
        ast.unparse(ast.parse('pass'))
        samples = ROOT / 'tests' / 'samples'
        manifest = json.loads((samples / 'faultline_manifest.json').read_text(encoding='utf-8'))
        data = (samples / manifest['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['sha256']:
            raise AssertionError('native faultline archive changed')
        cls.rows = json.loads(zlib.decompress(data))
        if len(cls.rows) != manifest['cases']:
            raise AssertionError('incorrect native faultline case count')

    def test_native_fixture_coverage_and_integrity(self):
        expected = {(version, name) for version in self.backends for name in self.requests}
        self.assertEqual(len(self.rows), len(expected))
        self.assertEqual({(row['version'], row['name']) for row in self.rows}, expected)
        for row in self.rows:
            request = self.requests[row['name']]
            self.assertEqual(hashlib.sha256(request['source'].encode('utf-8')).hexdigest(), row['source_sha256'])
            self.assertEqual(len(row['behaviour']), len(request['calls']))

    def test_six_round_round_trips(self):
        for row in self.rows:
            name, version = row['name'], row['version']
            with self.subTest(round=faultline.CASES[name][0], case=name, version=version):
                request = self.requests[name]
                with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                        mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                    original = parse_pyc(bytes.fromhex(row['pyc_hex']))
                    self.assertEqual(original.python_version, version)
                    rebuilt = self.backends[version].decompile(original.code)
                source = request['source']
                self.assertEqual(ast.dump(ast.parse(rebuilt)), ast.dump(ast.parse(source)))
                expected = compile(source, '<faultline>', 'exec', dont_inherit=True)
                candidate = compile(rebuilt, '<faultline>', 'exec', dont_inherit=True)
                self.assertEqual(compare(expected, candidate), [])
                self.assertEqual(bounded_behaviour(candidate, request['calls']), row['behaviour'])

    def test_behaviour_budget_is_per_scenario_and_restores_tracing(self):
        source = 'def f(n):\n    total = 0\n    for i in range(n):\n        total += i\n    return total\n'
        code = compile(source, '<budget>', 'exec', dont_inherit=True)
        previous = sys.gettrace()
        results = bounded_behaviour(code, [['f', [2500]], ['f', [4]]])
        self.assertEqual(results[0]['error'], 'RuntimeError')
        self.assertEqual(results[1], {'value': 6})
        self.assertIs(sys.gettrace(), previous)


if __name__ == '__main__':
    unittest.main(verbosity=2)
