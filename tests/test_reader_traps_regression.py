"""Regressions for valid native .pyc inputs that broke the portable reader."""
import contextlib
import io
import json
import marshal
from pathlib import Path
import struct
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable
import reader_traps


class ReaderTrapsRegressionTests(unittest.TestCase):
    def test_valid_native_corpus(self):
        for name, minimum in reader_traps.CASES.items():
            with self.subTest(name=name):
                row = reader_traps.check(name)
                self.assertEqual(row['status'], 'OK' if sys.version_info[:2] >= minimum else 'SKIP', row['error'])

    def test_native_tuple_cycles_preserve_identity_without_native_helpers(self):
        for name in ('tuple_list_cycle', 'tuple_dict_cycle', 'shared_cyclic_tuple'):
            data = reader_traps.fixture(name)
            with mock.patch('marshal.loads', side_effect=AssertionError('native unmarshal used')):
                parsed = portable.parse_pyc(data)
                reader_traps.validate(name, parsed.code.co_consts[0])
                portable.instructions(parsed.code)
                json.dumps(portable.to_dict(parsed))
                portable.disassemble(parsed)

    def test_nested_integer_keeps_all_bits_and_does_not_change_host_limit(self):
        limit = sys.get_int_max_str_digits() if hasattr(sys, 'get_int_max_str_digits') else None
        parsed = portable.parse_pyc(reader_traps.fixture('nested_big_integer'))
        self.assertEqual(parsed.code.co_consts[0][0]['nested'][0], 1 << 20000)
        text = portable.disassemble(parsed)
        self.assertIn('0x', text)
        encoded = portable.to_dict(parsed)['code_objects'][0]['constants'][0]
        integer = encoded['items'][0]['items'][0][1]['items'][0]
        self.assertEqual(int(integer['hex'], 16), 1 << 20000)
        if limit is not None:
            self.assertEqual(sys.get_int_max_str_digits(), limit)

    def test_recursive_immutable_reference_is_still_rejected(self):
        # A direct self-tuple has no mutable bridge that pure Python can patch.
        raw = bytes((ord('(') | 128,)) + struct.pack('<i', 1) + b'r' + struct.pack('<i', 0)
        with self.assertRaises(portable.PycError):
            portable._MarshalReader(raw, (3, 15), 0, portable.Limits()).read()

    def test_corrupt_cli_input_still_fails_cleanly(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(portable.main([str(ROOT / 'tests' / 'samples' / 'comparison_manifest.json')]), 1)
        self.assertIn('pyc_to_bytecode:', stderr.getvalue())
        self.assertNotIn('Traceback', stderr.getvalue())


if __name__ == '__main__':
    unittest.main(verbosity=2)
