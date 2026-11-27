"""Portable reader tests. Native marshal/dis below are test oracles only."""
import dis
import importlib.util
import json
import marshal
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable

MAGICS = {(2, 7): 62211, (3, 0): 3131, (3, 1): 3151, (3, 2): 3180,
          (3, 3): 3230, (3, 4): 3310, (3, 5): 3350, (3, 6): 3379,
          (3, 7): 3394, (3, 8): 3413, (3, 9): 3425, (3, 10): 3439,
          (3, 11): 3495, (3, 12): 3531, (3, 13): 3571, (3, 14): 3627, (3, 15): 3666}


def number(value):
    return struct.pack('<i', value)


def byte_string(value):
    return b's' + number(len(value)) + value


def string(value):
    data = value.encode('utf-8')
    return b'u' + number(len(data)) + data


def sequence(items):
    return b'(' + number(len(items)) + b''.join(items)


def schema_fixture(version, constants=(b'N',), bytecode=None):
    """Explicit format fixtures, not falsely labelled native-compiled files."""
    if bytecode is None:
        opcodes = {name: code for code, name in portable._profile(version)['names'].items()}
        bytecode = bytes((opcodes['LOAD_CONST'], 0, opcodes['RETURN_VALUE'], 0)) if version >= (3, 6) else (
            bytes((100, 0, 0, 83)))
    fields = [number(0)]
    if version >= (3, 8):
        fields.append(number(0))
    if version >= (3, 0):
        fields.append(number(0))
    if version < (3, 11):
        fields.append(number(0))
    fields.extend((number(1), number(0), byte_string(bytecode), sequence(constants), sequence(())))
    if version >= (3, 11):
        fields.extend((sequence(()), byte_string(b'')))
    else:
        fields.extend((sequence(()), sequence(()), sequence(())))
    encode = byte_string if version < (3, 0) else lambda value: string(value.decode('utf-8'))
    fields.extend((encode(b'legacy.py'), encode(b'<module>')))
    if version >= (3, 11):
        fields.append(string('<module>'))
    fields.extend((number(7), byte_string(b'')))
    if version >= (3, 11):
        fields.append(byte_string(b''))
    header = struct.pack('<H', MAGICS[version]) + b'\r\n'
    header += struct.pack('<III', 0, 12345, 99) if version >= (3, 7) else struct.pack('<I', 12345)
    if (3, 3) <= version < (3, 7):
        header += struct.pack('<I', 99)
    return header + b'c' + b''.join(fields)


def normalized(value):
    if isinstance(value, portable.CodeInfo) or hasattr(value, 'co_code'):
        return 'code', value.co_name
    if isinstance(value, portable.Symbol) or isinstance(value, type) or callable(value):
        return 'symbol', value.name if isinstance(value, portable.Symbol) else value.__name__
    if isinstance(value, (tuple, list)):
        return tuple(normalized(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return 'set', tuple(sorted((normalized(item) for item in value), key=repr))
    return value


class PortableBytecodeTests(unittest.TestCase):
    def test_all_known_headers_and_code_layouts(self):
        self.assertEqual(set(MAGICS), set(tuple(map(int, version.split('.'))) for version in portable.supported_versions()))
        for version, magic in MAGICS.items():
            with self.subTest(version=version):
                parsed = portable.parse_pyc(schema_fixture(version))
                self.assertEqual(parsed.version, version)
                self.assertEqual(parsed.magic, magic)
                self.assertEqual(parsed.header_size, 16 if version >= (3, 7) else 12 if version >= (3, 3) else 8)
                self.assertEqual(parsed.timestamp, 12345)
                self.assertEqual(parsed.source_size, 99 if version >= (3, 3) else None)
                self.assertEqual(parsed.code.co_firstlineno, 7)
                self.assertEqual([item.opname for item in portable.instructions(parsed.code)], ['LOAD_CONST', 'RETURN_VALUE'])

    def test_second_python35_magic(self):
        data = schema_fixture((3, 5))
        parsed = portable.parse_pyc(struct.pack('<H', 3351) + data[2:])
        self.assertEqual(parsed.version, (3, 5))

    def test_magic_identification_is_not_a_host_version_guess(self):
        for version, magic in MAGICS.items():
            expected = '%d.%d' % version
            for value in (magic, magic | 0x0a0d0000, struct.pack('<H', magic) + b'\r\n'):
                self.assertEqual(portable.version_from_magic(value), expected)
        self.assertEqual(portable.version_from_magic(3351), '3.5')
        for value in (-1, True, None, 65535, 1 << 32, b'abc', b'abXX'):
            with self.subTest(value=value), self.assertRaises(portable.PycError):
                portable.version_from_magic(value)

    def test_hash_and_timestamp_headers(self):
        data = schema_fixture((3, 12))
        for flags in (1, 3):
            parsed = portable.parse_pyc(data[:4] + struct.pack('<I', flags) + b'12345678' + data[16:])
            self.assertEqual(parsed.source_hash, b'12345678')
            self.assertIsNone(parsed.timestamp)
            self.assertIsNone(parsed.source_size)
        with self.assertRaises(portable.PycError):
            portable.parse_pyc(data[:4] + struct.pack('<I', 2) + data[8:])

    def test_native_code_metadata_instructions_positions_and_exceptions(self):
        if sys.version_info[:2] not in MAGICS:
            self.skipTest('native oracle is not a supported version')
        source = '''
def outer(a, /, b=2, *args, c=3, **kwargs):
    captured = (a + b, '中文', b'bytes', 2**180, 1+2j, {1, 2, 3})
    def inner(x):
        return captured, a, x
    values = [x * 2 for x in args if x]
    try:
        with factory() as handle:
            text = f'{a!r:>12} {b!s}'
            return inner, values, handle.read(key=text)
    except ValueError as error:
        return str(error)
    finally:
        cleanup()

async def task(factory, work):
    async with factory() as token:
        return await work(token)

def generator(data):
    yield from data
'''.lstrip()
        native = compile(source, 'portable-中文.py', 'exec')
        data = importlib.util.MAGIC_NUMBER + struct.pack('<III', 0, 12345, 99) + marshal.dumps(native)
        parsed = portable.parse_pyc(data)
        portable_codes = dict(portable.walk_code(parsed.code))

        def check(code, path='0'):
            result = portable_codes[path]
            for attribute in ('co_argcount', 'co_posonlyargcount', 'co_kwonlyargcount', 'co_nlocals',
                              'co_stacksize', 'co_flags', 'co_code', 'co_names', 'co_varnames',
                              'co_cellvars', 'co_freevars', 'co_filename', 'co_name', 'co_firstlineno'):
                self.assertEqual(getattr(result, attribute), getattr(code, attribute), (path, attribute))
            self.assertEqual(normalized(result.co_consts), normalized(code.co_consts), path)
            decoded = portable.instructions(result)
            expected = [item for item in dis.get_instructions(code) if item.opname != 'CACHE']
            self.assertEqual(len(decoded), len(expected), path)
            for actual, wanted in zip(decoded, expected):
                value = code.co_consts[wanted.arg] if wanted.opname == 'KW_NAMES' else wanted.argval
                self.assertEqual((actual.offset, actual.opcode, actual.opname, actual.arg, normalized(actual.argval)),
                                 (wanted.offset, wanted.opcode, wanted.opname, wanted.arg, normalized(value)), (path, wanted.offset))
            if hasattr(code, 'co_positions'):
                spans = {offset: span for start, end, span in portable.location_ranges(result) for offset in range(start, end, 2)}
                self.assertEqual([spans.get(index * 2) for index in range(len(code.co_code) // 2)], list(code.co_positions()), path)
            if hasattr(dis, '_parse_exception_table'):
                self.assertEqual([tuple(item.values()) for item in portable.exception_entries(result)],
                                 [tuple(item) for item in dis._parse_exception_table(code)], path)
            for index, item in enumerate(code.co_consts):
                if hasattr(item, 'co_code'):
                    check(item, path + '.' + str(index))
        check(native)

    def test_extended_arguments_and_inline_caches(self):
        if sys.version_info[:2] not in MAGICS:
            self.skipTest('native oracle is not a supported version')
        source = 'def f(flag):\n    out = []\n    if flag:\n' + ''.join(
            "        out.append('constant-%03d')\n" % i for i in range(400)) + '    return out\n'
        native = compile(source, '<extended>', 'exec')
        parsed = portable.parse_pyc(importlib.util.MAGIC_NUMBER + struct.pack('<III', 0, 0, 0) + marshal.dumps(native))
        code = parsed.code.co_consts[0]
        expected = [item for item in dis.get_instructions(native.co_consts[0]) if item.opname != 'CACHE']
        actual = portable.instructions(code)
        self.assertTrue(any(item.opname == 'EXTENDED_ARG' for item in actual))
        self.assertEqual([(i.offset, i.opname, i.arg, normalized(i.argval)) for i in actual],
                         [(i.offset, i.opname, i.arg, normalized(i.argval)) for i in expected])
        with_caches = portable.instructions(code, True)
        self.assertEqual(len(with_caches) - len(actual), sum(item.cache_entries for item in actual))

    def test_original_foreign_artifacts_need_no_native_helpers(self):
        paths = list((ROOT / 'tests' / 'samples').glob('comparison_*.pyc'))
        self.assertGreaterEqual(len(paths), 5)
        with mock.patch('marshal.loads', side_effect=AssertionError('native marshal used')), \
                mock.patch('dis.get_instructions', side_effect=AssertionError('native dis used')), \
                mock.patch('subprocess.run', side_effect=AssertionError('target interpreter started')):
            for path in paths:
                with self.subTest(path=path.name):
                    parsed = portable.load_pyc(path)
                    self.assertTrue(portable.to_dict(parsed)['code_objects'])
                    self.assertIn('CPython', portable.disassemble(parsed))

    def test_one_file_runs_from_empty_directory(self):
        path = ROOT / 'tests' / 'samples' / 'comparison_py315_t315c.pyc'
        temporary = Path(tempfile.gettempdir()) / 'opencode'
        with tempfile.TemporaryDirectory(dir=str(temporary) if temporary.is_dir() else None) as folder:
            tool, target, output = (Path(folder) / name for name in ('reader.py', 'foreign.pyc', 'bytecode.bin'))
            shutil.copyfile(ROOT / 'pyc_to_bytecode.py', tool)
            shutil.copyfile(path, target)
            completed = subprocess.run([sys.executable, '-S', str(tool), str(target), '--json'],
                                       cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout)['python_version'], '3.15')
            completed = subprocess.run([sys.executable, '-S', str(tool), str(target), '--raw', '-o', str(output)],
                                       cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(output.read_bytes(), portable.load_pyc(path).code.co_code)

    def test_marshal_scalar_and_container_tags(self):
        values = [None, False, True, Ellipsis, 2**180, -(2**200), 1.25, 1+2j,
                  b'bytes', '中文', (1, 2), [3, 4], {'key': 5}, {6, 7}, frozenset((8, 9))]
        for value in values:
            with self.subTest(value=repr(value)):
                raw = marshal.dumps(value)
                reader = portable._MarshalReader(raw, (3, 15), 0, portable.Limits())
                self.assertEqual(reader.read(), value)
                self.assertEqual(reader.offset, len(raw))
        reader = portable._MarshalReader(b'f\x041.25', (2, 7), 0, portable.Limits())
        self.assertEqual(reader.read(), 1.25)
        raw = b't' + number(6) + b'repeat' + b'R' + number(0)
        reader = portable._MarshalReader(raw, (2, 7), 0, portable.Limits())
        self.assertIs(reader.read(), reader.read())

    def test_mutable_references_and_invalid_immutable_cycles(self):
        raw = bytes((ord('[') | 128,)) + number(1) + b'r' + number(0)
        reader = portable._MarshalReader(raw, (3, 15), 0, portable.Limits())
        result = reader.read()
        self.assertIs(result, result[0])
        raw = bytes((ord('(') | 128,)) + number(1) + b'r' + number(0)
        with self.assertRaises(portable.PycError):
            portable._MarshalReader(raw, (3, 15), 0, portable.Limits()).read()

    def test_slice_and_frozendict_on_older_hosts(self):
        raw_slice = b':' + b'i' + number(1) + b'i' + number(2) + b'i' + number(3)
        reader = portable._MarshalReader(raw_slice, (3, 14), 0, portable.Limits())
        value = reader.read()
        self.assertEqual((value.start, value.stop, value.step), (1, 2, 3))
        self.assertIsInstance(hash(value), int)
        raw = b'}' + string('key') + raw_slice + b'0'
        reader = portable._MarshalReader(raw, (3, 15), 0, portable.Limits())
        value = reader.read()
        self.assertIsInstance(value, portable.FrozenDict)
        self.assertEqual(value['key'].start, 1)
        self.assertIsInstance(hash(value), int)
        data = schema_fixture((3, 15), (raw,))
        exported = portable.to_dict(portable.parse_pyc(data))
        self.assertEqual(exported['code_objects'][0]['constants'][0]['type'], 'frozendict')

    def test_unknown_truncated_and_resource_limited_input(self):
        data = schema_fixture((3, 12))
        invalid = [b'', data[:7], data[:15], struct.pack('<H', 65535) + data[2:],
                   data[:2] + b'XX' + data[4:], data[:-1], data + b'extra', data[:16] + b'?']
        for value in invalid:
            with self.subTest(value=value[:20]), self.assertRaises(portable.PycError):
                portable.parse_pyc(value)
        for limits in (portable.Limits(max_bytes=8), portable.Limits(max_items=1),
                       portable.Limits(max_depth=0), portable.Limits(max_integer_digits=1)):
            value = schema_fixture((3, 12), (b'l' + number(2) + b'\x01\x00\x01\x00',))
            with self.subTest(limits=vars(limits)), self.assertRaises(portable.PycError):
                portable.parse_pyc(value, limits)

    def test_malformed_bytecode_and_metadata(self):
        for bytecode in (b'\x64', bytes((portable._profile((3, 9))['ext'], 1))):
            if len(bytecode) % 2:
                with self.assertRaises(portable.PycError):
                    portable.parse_pyc(schema_fixture((3, 9), bytecode=bytecode))
            else:
                parsed = portable.parse_pyc(schema_fixture((3, 9), bytecode=bytecode))
                with self.assertRaises(portable.PycError):
                    portable.instructions(parsed.code)
        code = portable.CodeInfo((3, 11))
        code.co_exceptiontable = b'\x80'
        with self.assertRaises(portable.PycError):
            portable.exception_entries(code)
        code.co_linetable = b'\x80'
        with self.assertRaises(portable.PycError):
            portable.location_ranges(code)

    def test_new_tool_has_no_target_dependent_imports(self):
        source = (ROOT / 'pyc_to_bytecode.py').read_text(encoding='utf-8')
        import ast
        tree = ast.parse(source)
        imports = {alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imports |= {node.module.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(imports & {'marshal', 'dis', 'opcode', 'xdis', 'subprocess', 'importlib'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
