#!/usr/bin/env python3
"""Valid, executable .pyc traps for the portable bytecode reader.

python reader_traps.py
python reader_traps.py --all --json results.json
python reader_traps.py --emit generated-pyc

Native marshal/dis are used ONLY to generate and verify these safe constant-
returning fixtures. The target reader remains interpreter-independent. No
arbitrary input program is executed, and CLI checks have bounded timeouts.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import dis
import importlib.util
import json
import marshal
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable

CASES = {
    'tuple_list_cycle': (3, 8),
    'tuple_dict_cycle': (3, 8),
    'shared_cyclic_tuple': (3, 8),
    'redundant_extended_arg': (3, 8),
    'nested_big_integer': (3, 8),
    'unicode_ascii_cli': (3, 8),
    'surrogate_ascii_cli': (3, 8),
    'frozendict_big_integer': (3, 15),
}


def constant_code(value, name, filename):
    # Preserve the host's RESUME/cache prefix, but replace one cache-free
    # LOAD_NAME with LOAD_CONST. This known program only returns its constant.
    code = compile('payload', filename, 'eval')
    instruction = next(i for i in dis.get_instructions(code) if i.opname == 'LOAD_NAME')
    bytecode = bytearray(code.co_code)
    bytecode[instruction.offset] = dis.opmap['LOAD_CONST']
    fields = {'co_code': bytes(bytecode), 'co_consts': (value,), 'co_name': name}
    if hasattr(code, 'co_qualname'):
        fields['co_qualname'] = name
    return code.replace(**fields)


def fixture(name):
    filename = '<reader-trap:' + name + '>'
    if name in ('tuple_list_cycle', 'shared_cyclic_tuple'):
        bridge = []
        cycle = (bridge,)
        bridge.append(cycle)
        value = (cycle, cycle, {'same': cycle}) if name == 'shared_cyclic_tuple' else cycle
    elif name == 'tuple_dict_cycle':
        bridge = {}
        value = (bridge,)
        bridge['back'] = value
    elif name == 'nested_big_integer':
        value = ({'nested': (1 << 20000,)},)
    elif name == 'frozendict_big_integer':
        value = frozendict(nested=(1 << 20000,))
    elif name == 'unicode_ascii_cli':
        value, filename = '中文😀', 'reader-中文-😀.py'
    elif name == 'surrogate_ascii_cli':
        value, filename = 'surrogate', 'reader-\udcff.py'
    else:
        value = None
    code = constant_code(value, name, filename)
    if name == 'redundant_extended_arg':
        instruction = next(i for i in dis.get_instructions(code) if i.opname == 'LOAD_CONST')
        fields = {'co_code': code.co_code[:instruction.offset] + bytes((dis.opmap['EXTENDED_ARG'], 0)) * 4 + code.co_code[instruction.offset:]}
        fields['co_linetable' if hasattr(code, 'co_linetable') else 'co_lnotab'] = b''
        code = code.replace(**fields)
    payload = marshal.dumps(code)
    loaded = marshal.loads(payload)
    validate(name, eval(loaded, {}))
    header = importlib.util.MAGIC_NUMBER + struct.pack('<III', 0, 0, 0)
    return header + payload


def validate(name, value):
    if name == 'tuple_list_cycle':
        assert value[0][0] is value
    elif name == 'tuple_dict_cycle':
        assert value[0]['back'] is value
    elif name == 'shared_cyclic_tuple':
        assert value[0] is value[1] is value[2]['same']
        assert value[0][0][0] is value[0]
    elif name == 'nested_big_integer':
        assert value[0]['nested'][0].bit_length() == 20001
    elif name == 'frozendict_big_integer':
        assert value['nested'][0].bit_length() == 20001
    elif name == 'redundant_extended_arg':
        assert value is None


def check(name, emit=None):
    row = {'name': name, 'status': 'SKIP', 'error': ''}
    if sys.version_info[:2] < CASES[name]:
        return row
    try:
        data = fixture(name)
        if emit is not None:
            path = Path(emit) / (name + '.pyc')
            if path.exists():
                raise FileExistsError(str(path))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        parsed = portable.parse_pyc(data)
        validate(name, parsed.code.co_consts[0])
        portable.instructions(parsed.code)
        portable.to_dict(parsed)
        portable.disassemble(parsed)
        if name.endswith('_cli'):
            temporary = Path(tempfile.gettempdir()) / 'opencode'
            with tempfile.TemporaryDirectory(dir=str(temporary) if temporary.is_dir() else None) as folder:
                path = Path(folder) / 'trap.pyc'
                path.write_bytes(data)
                environment = dict(os.environ, PYTHONIOENCODING='ascii')
                result = subprocess.run([sys.executable, str(ROOT / 'pyc_to_bytecode.py'), str(path)],
                                        capture_output=True, env=environment, timeout=15)
                if result.returncode:
                    raise RuntimeError(result.stderr.decode('ascii', 'replace')[-1500:])
        row['status'] = 'OK'
    except Exception as error:
        row['status'], row['error'] = 'FAIL', type(error).__name__ + ': ' + str(error)
    return row


def run_here(emit=None):
    return {'version': '%d.%d' % sys.version_info[:2], 'results': [check(name, emit) for name in CASES]}


def child(version):
    executable = ROOT / 'embed_python' / ('python-' + version) / 'python.exe'
    result = subprocess.run([str(executable), str(Path(__file__).resolve()), '--json', '-'],
                            cwd=str(ROOT), capture_output=True, encoding='utf-8', errors='replace', timeout=120)
    return json.loads(result.stdout)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all', action='store_true', help='generate/verify under all seven embedded interpreters')
    parser.add_argument('--json', metavar='PATH')
    parser.add_argument('--emit', metavar='DIRECTORY', help='save valid .pyc fixtures without overwriting files')
    args = parser.parse_args(argv)
    if args.all:
        if args.emit:
            parser.error('--emit is for a single running interpreter')
        with ThreadPoolExecutor(max_workers=7) as pool:
            groups = list(pool.map(child, ('3.9', '3.10', '3.11', '3.12', '3.13', '3.14', '3.15')))
    else:
        groups = [run_here(args.emit)]
    status = int(any(row['status'] == 'FAIL' for group in groups for row in group['results']))
    payload = groups if args.all else groups[0]
    if args.json == '-':
        print(json.dumps(payload, ensure_ascii=True))
        return status
    if args.json:
        Path(args.json).write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding='utf-8')
    total = passed = 0
    for group in groups:
        print('Python ' + group['version'])
        for row in group['results']:
            print('  [%-4s] %-26s %s' % (row['status'], row['name'], row['error']))
            if row['status'] != 'SKIP':
                total += 1
                passed += row['status'] == 'OK'
    print('reader_traps: %d/%d valid native .pyc cases passed' % (passed, total))
    return status


if __name__ == '__main__':
    sys.exit(main())
