"""Native 3.14/3.15 data-only fixtures for code objects stored inside slices.

Development generator only. It does not import the portable reader. The tiny
root programs only return their constants; hidden functions are never executed.
"""
import dis
import importlib.util
import json
import marshal
import struct
import sys


def leaf(name, number):
    return compile('def %s(x):\n    return x + %d\n' % (name, number), name + '.py', 'exec').co_consts[0]


def returning(value, name):
    code = compile('payload', name + '.py', 'eval')
    load = next(ins for ins in dis.get_instructions(code) if ins.opname == 'LOAD_NAME')
    raw = bytearray(code.co_code)
    raw[load.offset] = dis.opmap['LOAD_CONST']
    return code.replace(co_code=bytes(raw), co_consts=(value,))


def main():
    if sys.version_info[:2] not in ((3, 14), (3, 15)):
        raise RuntimeError('fixture generator needs native 3.14 or 3.15')
    start, stop, step = leaf('hidden_start', 1), leaf('hidden_stop', 2), leaf('hidden_step', 3)
    cases = [
        ('slice_fields', slice(start, stop, step),
         [('0.0.start', start), ('0.0.stop', stop), ('0.0.step', step)]),
        ('nested_slice', slice((start,), {'code': stop}, slice(step, None, None)),
         [('0.0.start.0', start), ('0.0.stop.value0', stop), ('0.0.step.start', step)]),
        ('shared_slice_code', slice(start, start, start), [('0.0.start', start)]),
    ]
    if sys.version_info >= (3, 15):
        cases.append(('frozendict_slice_key', frozendict({slice(start, None, None): stop}),
                      [('0.0.key0.start', start), ('0.0.value0', stop)]))
    rows = []
    for name, payload, expected in cases:
        code = returning(payload, 'reader_graph_' + name)
        raw = marshal.dumps(code)
        # Exercise the native reader as well as the writer; no arbitrary user
        # program is executed here. The result is just slice/mapping data.
        result = eval(marshal.loads(raw), {})
        assert type(result) is type(payload)
        data = importlib.util.MAGIC_NUMBER + struct.pack('<III', 0, 0, 0) + raw
        rows.append({'name': name, 'version': '%d.%d' % sys.version_info[:2],
                     'pyc_hex': data.hex(),
                     'expected_code_ids': ['0'] + [path for path, _ in expected],
                     'hidden_codes': [{'id': path, 'name': child.co_name, 'bytecode_hex': child.co_code.hex(),
                                       'varnames': list(child.co_varnames),
                                       'opnames': [ins.opname for ins in dis.get_instructions(child) if ins.opname != 'CACHE']}
                                      for path, child in expected]})
    json.dump(rows, sys.stdout)


if __name__ == '__main__':
    main()
