"""Replay native switchback fixtures without installing historical runtimes."""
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
import switchback
from tests.equivalence import compare
from tests.oracles.legacy_native import behaviour


class SwitchbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {request['name']: request for request in switchback.requests_for()}
        cls.backends = {version: importlib.import_module(switchback.package_name(version))
                        for version in switchback.LEGACY_SOURCE_VERSIONS}
        # Preload the host's own lazy imports before blocking native helpers.
        importlib.import_module('py39Decompiler.condition_graph')
        ast.unparse(ast.parse('pass'))
        samples = ROOT / 'tests' / 'samples'
        manifest = json.loads((samples / 'switchback_manifest.json').read_text(encoding='utf-8'))
        data = (samples / manifest['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['sha256']:
            raise AssertionError('native switchback archive changed')
        cls.rows = json.loads(zlib.decompress(data))
        if len(cls.rows) != manifest['cases']:
            raise AssertionError('incorrect native switchback case count')

    def test_fixture_coverage_and_source_integrity(self):
        expected = {(version, name) for version in self.backends for name in self.requests}
        self.assertEqual(len(self.rows), len(expected))
        self.assertEqual({(row['version'], row['name']) for row in self.rows}, expected)
        for row in self.rows:
            request = self.requests[row['name']]
            self.assertEqual(hashlib.sha256(request['source'].encode('utf-8')).hexdigest(), row['source_sha256'])
            self.assertEqual(len(row['behaviour']), len(request['calls']))

    def _check_round(self, stage):
        for row in self.rows:
            version, name = row['version'], row['name']
            if switchback.CASES[name][0] != stage:
                continue
            with self.subTest(version=version, case=name):
                request = self.requests[name]
                with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                        mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                    parsed = portable.parse_pyc(bytes.fromhex(row['pyc_hex']))
                    self.assertEqual(parsed.python_version, version)
                    rebuilt_source = self.backends[version].decompile(parsed.code)
                self.assertEqual(ast.dump(ast.parse(rebuilt_source)), ast.dump(ast.parse(request['source'])))
                expected = compile(request['source'], '<switchback>', 'exec', dont_inherit=True)
                rebuilt = compile(rebuilt_source, '<switchback>', 'exec', dont_inherit=True)
                self.assertEqual(compare(expected, rebuilt), [])
                self.assertEqual(behaviour(rebuilt, request['calls']), row['behaviour'])

    def test_async_for_exhaustion_unpacking_and_break(self):
        self._check_round(1)

    def test_augmented_store_preserves_evaluation_and_following_swap(self):
        self._check_round(2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
