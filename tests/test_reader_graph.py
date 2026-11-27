"""Round 2: nested code in all supported constant containers is discoverable."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
import zlib

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable
from tests.test_portable_bytecode import schema_fixture


class ReaderGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = json.loads((ROOT / 'tests/samples/reader_graph_manifest.json').read_text(encoding='utf-8'))
        raw = (ROOT / 'tests/samples' / manifest['file']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest['sha256']:
            raise AssertionError('native reader-graph fixture changed')
        cls.rows = json.loads(zlib.decompress(raw))
        assert len(cls.rows) == manifest['case_count']

    def test_native_slice_and_frozendict_graphs_are_complete(self):
        with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
            for row in self.rows:
                with self.subTest(version=row['version'], name=row['name']):
                    parsed = portable.parse_pyc(bytes.fromhex(row['pyc_hex']))
                    exported = portable.to_dict(parsed)
                    codes = {code['id']: code for code in exported['code_objects']}
                    self.assertEqual(list(codes), row['expected_code_ids'])
                    for expected in row['hidden_codes']:
                        actual = codes[expected['id']]
                        self.assertEqual(actual['name'], expected['name'])
                        self.assertEqual(actual['bytecode_hex'], expected['bytecode_hex'])
                        self.assertEqual(actual['varnames'], expected['varnames'])
                        self.assertEqual([ins['opname'] for ins in actual['instructions']], expected['opnames'])
                    self.assert_code_references(exported, set(codes))

    def assert_code_references(self, value, known):
        if isinstance(value, dict):
            if value.get('type') == 'code':
                self.assertIn(value['id'], known)
            for child in value.values():
                self.assert_code_references(child, known)
        elif isinstance(value, (list, tuple)):
            for child in value:
                self.assert_code_references(child, known)

    def test_slice_cycles_and_aliases_do_not_repeat_code(self):
        parsed = portable.parse_pyc(schema_fixture((3, 14)))
        child = portable.parse_pyc(schema_fixture((3, 14))).code
        child.co_name = child.co_qualname = 'hidden'
        wrapper = portable.SliceInfo(parsed.code, child, None)
        parsed.code.co_consts = (wrapper, wrapper)
        exported = portable.to_dict(parsed)
        self.assertEqual([code['id'] for code in exported['code_objects']], ['0', '0.0.stop'])
        self.assertIs(parsed.code.co_consts[0], parsed.code.co_consts[1])
        self.assert_code_references(exported, {'0', '0.0.stop'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
