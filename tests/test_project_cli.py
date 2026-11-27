"""Compilation safety and compatibility of the project's command entry points."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import main


class CompileCLITests(unittest.TestCase):
    def compile_here(self, source, arguments=()):
        # Use the current host only as a test compiler; no installed embeds are
        # needed to verify filename handling or failed compilation behaviour.
        with mock.patch.object(main, 'interpreter_path', return_value=sys.executable), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            status = main.main(['compile', str(source)] + list(arguments))
        return status, errors.getvalue()

    def test_dotted_parent_directory_is_not_rewritten(self):
        with tempfile.TemporaryDirectory(prefix='compile_paths_') as folder:
            parent = Path(folder) / 'package.py'
            parent.mkdir()
            source = parent / 'module.py'
            data = b'answer = 42\n'
            source.write_bytes(data)
            status, errors = self.compile_here(source)
            self.assertEqual(status, 0, errors)
            self.assertEqual(source.read_bytes(), data)
            self.assertTrue(source.with_suffix('.pyc').is_file())
            self.assertFalse((Path(folder) / 'package.pyc').exists())

    def test_extensionless_source_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='compile_no_suffix_') as folder:
            source = Path(folder) / 'program'
            data = b'answer = 42\n'
            source.write_bytes(data)
            status, errors = self.compile_here(source)
            self.assertEqual(status, 0, errors)
            self.assertEqual(source.read_bytes(), data)
            target = source.with_suffix('.pyc')
            self.assertEqual(target.read_bytes()[:4], importlib.util.MAGIC_NUMBER)

    def test_source_and_output_cannot_be_the_same_path(self):
        with tempfile.TemporaryDirectory(prefix='compile_same_path_') as folder:
            source = Path(folder) / 'program.pyc'
            data = b'answer = 42\n'
            source.write_bytes(data)
            with mock.patch.object(main.subprocess, 'run', side_effect=AssertionError('unsafe compiler call')):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main.main(['compile', str(source)]), 2)
            self.assertEqual(source.read_bytes(), data)

    def test_missing_version_value_is_usage_error(self):
        with tempfile.TemporaryDirectory(prefix='compile_version_') as folder:
            source = Path(folder) / 'program.py'
            source.write_text('answer = 42\n', encoding='utf-8')
            with mock.patch.object(main.subprocess, 'run', side_effect=AssertionError('invalid arguments reached compiler')):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main.main(['compile', str(source), '--version']), 2)

    def test_unknown_version_is_usage_error(self):
        with tempfile.TemporaryDirectory(prefix='compile_version_') as folder:
            source = Path(folder) / 'program.py'
            source.write_text('answer = 42\n', encoding='utf-8')
            with mock.patch.object(main.subprocess, 'run', side_effect=AssertionError('unknown version reached compiler')):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main.main(['compile', str(source), '--version', '3.99']), 2)

    def test_syntax_error_returns_failure_and_keeps_source(self):
        with tempfile.TemporaryDirectory(prefix='compile_error_') as folder:
            source = Path(folder) / 'program.py'
            data = b'def broken(:\n'
            source.write_bytes(data)
            status, errors = self.compile_here(source)
            self.assertEqual(status, 1)
            self.assertIn('SyntaxError', errors)
            self.assertNotIn('Traceback', errors)
            self.assertEqual(source.read_bytes(), data)
            self.assertFalse(source.with_suffix('.pyc').exists())


class ProjectEntrypointTests(unittest.TestCase):
    def test_source_aliases_keep_modern_interpreter_routing(self):
        path = str(ROOT / 'tests' / 'samples' / 'comparison_py315_t315c.pyc')
        with mock.patch.object(main, '_current_version', return_value='3.9'), \
                mock.patch.object(main, '_rerun_in_interpreter', return_value=0) as rerun:
            for alias in ('decompile', 'd', 'skeleton', 'ir', 'code-info', 'infos'):
                with self.subTest(alias=alias):
                    args = [alias, path]
                    self.assertEqual(main.main(args), 0)
                    rerun.assert_called_with('3.15', args)

    def test_disassembly_aliases_share_portable_output(self):
        path = str(ROOT / 'tests' / 'samples' / 'comparison_py315_t315c.pyc')
        results = []
        with mock.patch.object(main, '_rerun_in_interpreter', side_effect=AssertionError('rerouted')):
            for alias in ('dis', 'disassemble', 'bytecode'):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main.main([alias, path, '--raw']), 0)
                results.append(out.getvalue())
        self.assertTrue(bytes.fromhex(results[0].strip()))
        self.assertEqual(results, [results[0]] * len(results))

    def test_portable_only_returns_suite_status_without_native_collection(self):
        from tests import run

        with mock.patch.dict(run.os.environ, {run.GROUP_ENV: ''}), \
                mock.patch.object(run, '_interpreter_for', side_effect=AssertionError('native collection')), \
                mock.patch.object(run, '_run_portable_suite', return_value=1) as suite:
            self.assertEqual(run.main(['--portable-only', '-v']), 1)
        suite.assert_called_once_with(True)

    def test_native_binding_results_are_counted_separately(self):
        from tests import run, test_ast
        from tests.test_roundtrip import Result

        rows = [Result('round_trip', True, []), Result('flow_loop', True, []),
                Result('modern_loop', True, []), Result('crash_return', True, []),
                Result('with_binding_pair', False, ['binding changed'])]
        with mock.patch.dict(run.os.environ, {run.GROUP_ENV: ''}), \
                mock.patch.object(run, 'SUPPORTED_VERSIONS', ('3.9',)), \
                mock.patch.object(run, '_sample_versions', return_value={}), \
                mock.patch.object(run, '_interpreter_for', return_value='python.exe'), \
                mock.patch.object(run, '_collect', return_value=rows), \
                mock.patch.object(test_ast, 'run', return_value=[]), \
                mock.patch.object(run, '_run_portable_suite', return_value=0), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(run.main([]), 1)

        before, bindings = out.getvalue().split('WITH BINDINGS', 1)
        self.assertNotIn('with_binding_pair', before)
        self.assertEqual(before.count('1/1 identical'), 2)
        self.assertEqual(before.count('1/1 checks passed'), 2)
        self.assertIn('with_binding_pair', bindings)
        self.assertIn('binding changed', bindings)
        self.assertIn('0/1 checks passed', bindings)


if __name__ == '__main__':
    unittest.main(verbosity=2)
