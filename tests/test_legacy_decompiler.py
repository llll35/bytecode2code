"""Locked native 3.5--3.8 fixtures; tests run on one ordinary Python 3.9+.

No old interpreters are required. The optional native gate additionally
recompiles the output with each historical compiler using the same comparator.
"""
import ast
import contextlib
import hashlib
import importlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import main
import pyc_to_bytecode as portable
from tests.equivalence import compare
from tests.oracles import legacy_native as oracle
from tests.oracles.verify_legacy import portable_codes, requests


class LegacyDecompilerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing the host's OWN cached .py modules uses importlib/marshal.
        # Load helpers before poisoning calls so the guard specifically checks
        # target .pyc parsing, not CPython's normal module-import machinery.
        importlib.import_module('py39Decompiler.condition_graph')
        for version in ('3.5', '3.6', '3.7', '3.8'):
            package = 'py' + version.replace('.', '') + 'Decompiler'
            importlib.import_module(package)
            importlib.import_module(package + '.pyc_parser')
        # 3.14+ loads its standard-library AST printer lazily on the first call.
        # That host-module import is not target bytecode parsing either.
        ast.unparse(ast.parse('pass'))
        cls.manifest = json.loads((ROOT / 'tests' / 'samples' / 'legacy_manifest.json').read_text(encoding='utf-8'))
        cls.groups = {}
        for entry in cls.manifest['files']:
            data = (ROOT / 'tests' / 'samples' / entry['file']).read_bytes()
            if hashlib.sha256(data).hexdigest() != entry['sha256']:
                raise AssertionError('changed native fixture: ' + entry['file'])
            cls.groups[entry['version']] = json.loads(zlib.decompress(data))

    def test_native_fixture_integrity_and_coverage(self):
        self.assertEqual(set(self.groups), {'3.5', '3.6', '3.7', '3.8'})
        for entry in self.manifest['files']:
            rows = self.groups[entry['version']]
            expected = {row['name']: row for row in requests(entry['version'], True)}
            self.assertEqual({row['name'] for row in rows}, set(expected))
            self.assertEqual(len(rows), entry['pyc_count'])
            self.assertEqual(sum(row['strict_ast'] for row in rows), entry['strict_ast_count'])
            for row in rows:
                with self.subTest(version=entry['version'], name=row['name']):
                    self.assertEqual(hashlib.sha256(bytes.fromhex(row['pyc_hex'])).hexdigest(), row['pyc_sha256'])
                    self.assertEqual(hashlib.sha256(expected[row['name']]['source'].encode('utf-8')).hexdigest(), row['source_sha256'])

    def test_native_reader_oracles_with_target_helpers_disabled(self):
        with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
            for version, rows in self.groups.items():
                for row in rows:
                    with self.subTest(version=version, name=row['name']):
                        parsed = portable.parse_pyc(bytes.fromhex(row['pyc_hex']))
                        self.assertEqual(parsed.python_version, version)
                        self.assertEqual(portable_codes(parsed.code), row['code_objects'])

    def test_source_reconstruction_ast_code_objects_and_behaviour(self):
        for version, rows in self.groups.items():
            module = importlib.import_module('py' + version.replace('.', '') + 'Decompiler')
            inputs = {row['name']: row for row in requests(version, True)}
            for row in rows:
                with self.subTest(version=version, name=row['name']):
                    with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                            mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                            mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                        source = module.decompile(portable.parse_pyc(bytes.fromhex(row['pyc_hex'])).code)
                    # This canonical source was independently recompiled and
                    # verified by the TARGET compiler before it was archived.
                    self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(row['expected_source'])))
                    if row['strict_ast']:
                        request = inputs[row['name']]
                        self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(request['source'])))
                        expected = compile(request['source'], 'legacy.py', 'exec', dont_inherit=True)
                        rebuilt = compile(source, 'legacy.py', 'exec', dont_inherit=True)
                        self.assertFalse(compare(expected, rebuilt))
                        self.assertEqual(oracle.behaviour(rebuilt, request['calls']), row['behaviour'])

    def test_main_decompile_bytecode_and_header_never_reroute_legacy(self):
        with tempfile.TemporaryDirectory(prefix='legacy_cli_') as folder:
            for version, rows in self.groups.items():
                path = Path(folder) / ('module' + version + '.pyc')
                path.write_bytes(bytes.fromhex(rows[0]['pyc_hex']))
                with mock.patch.object(main, '_rerun_in_interpreter', side_effect=AssertionError('rerouted')), \
                        mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                        mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                        mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(main.main(['decompile', str(path)]), 0)
                    ast.parse(output.getvalue())
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(main.main(['bytecode', str(path), '--json']), 0)
                    self.assertEqual(json.loads(output.getvalue())['python_version'], version)
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(main.main(['header', str(path)]), 0)
                    self.assertIn('version: ' + version, output.getvalue())

    def test_foreign_modern_bytecode_commands_are_also_portable(self):
        path = ROOT / 'tests' / 'samples' / 'comparison_py315_t315c.pyc'
        with mock.patch.object(main, '_rerun_in_interpreter', side_effect=AssertionError('rerouted')), \
                mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main.main(['dis', str(path), '--json']), 0)
            self.assertEqual(json.loads(output.getvalue())['python_version'], '3.15')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(['header', str(path)]), 0)

    def test_unknown_future_magic_is_rejected_without_guessing(self):
        data = bytes.fromhex(self.groups['3.8'][0]['pyc_hex'])
        with tempfile.TemporaryDirectory(prefix='legacy_magic_') as folder:
            path = Path(folder) / 'future.pyc'
            path.write_bytes(struct.pack('<H', 65535) + data[2:])
            for command in ('decompile', 'dis', 'bytecode', 'header'):
                with self.subTest(command=command), mock.patch.object(main, '_rerun_in_interpreter', side_effect=AssertionError('guessed')):
                    with contextlib.redirect_stderr(io.StringIO()) as output:
                        self.assertEqual(main.main([command, str(path)]), 1)
                    self.assertIn('unsupported CPython magic', output.getvalue())
                    self.assertNotIn('Traceback', output.getvalue())

    def test_four_adapters_share_one_parser_and_backend(self):
        from legacy_decompiler import LegacyDecompiler, PyCParser
        for version in self.groups:
            package = 'py' + version.replace('.', '') + 'Decompiler'
            module = importlib.import_module(package)
            self.assertTrue(issubclass(module.Decompiler, LegacyDecompiler))
            self.assertIs(importlib.import_module(package + '.pyc_parser').PyCParser, PyCParser)

    def test_native_worker_failure_is_not_reported_as_a_skip(self):
        from tests import run
        from types import SimpleNamespace
        version = next(version for version in run.SUPPORTED_VERSIONS if version != run._running_version())
        with mock.patch.object(run, '_interpreter_for', return_value='unused.exe'), \
                mock.patch.object(run.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stdout='', stderr='missing _socket')), \
                contextlib.redirect_stderr(io.StringIO()), tempfile.TemporaryDirectory() as folder:
            results = run._collect(version, folder, 0)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].ok)
        self.assertIn('missing _socket', results[0].diffs[0])


if __name__ == '__main__':
    unittest.main(verbosity=2)
