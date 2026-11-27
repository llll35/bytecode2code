#!/usr/bin/env python3
"""Six independent decompiler stress rounds on CPython 3.5--3.8.

Run `python faultline.py` or select `--round 1` through `--round 6`.
Only the finite, in-tree programs below are compiled and executed. Historical
interpreters are test compilers; reconstruction uses the current host.
"""
import argparse
import importlib
import json
from pathlib import Path
import subprocess
import sys
from textwrap import dedent

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from decompiler_support.registry import LEGACY_SOURCE_VERSIONS, package_name
from pyc_to_bytecode import parse_pyc

CASES = {
    'inner_star': (1, '''
        def f(rows):
            head, (left, *middle, right), tail = rows
            return head, left, middle, right, tail
    ''', ([['h', [1, 2], 't']], [['h', [1, 2, 3, 4], 't']])),
    'outer_star_singletons': (1, '''
        def f(rows):
            (first,), *middle, (last,) = rows
            return first, middle, last
    ''', ([[[1], [2]]], [[[1], 'x', 'y', [2]]])),
    'send_into_arithmetic': (2, '''
        def generator(seed):
            result = (yield seed) + 10
            yield result

        def f(seed):
            iterator = generator(seed)
            first = next(iterator)
            second = iterator.send(seed * 2)
            return first, second
    ''', ([0], [5], [-4])),
    'send_into_arguments': (2, '''
        def combine(left, right):
            return left * 10 + right

        def generator(seed):
            yield combine((yield seed), (yield seed + 1))

        def f(seed):
            iterator = generator(seed)
            return next(iterator), iterator.send(4), iterator.send(7)
    ''', ([0], [9], [-3])),
    'same_module_two_aliases': (3, '''
        def f(text):
            import sys as first
            import sys as second
            return first is second, second.intern(text)
    ''', (['alpha'], ['beta'])),
    'aliased_dotted_import': (3, '''
        def f(path):
            import os.path as paths
            import os.path
            return paths is os.path, paths.basename(path)
    ''', (['folder/name.py'], ['leaf']),),
    'class_decorator_order': (4, '''
        def f(value):
            events = []
            def tag(label):
                events.append(('make', label))
                def decorate(cls):
                    events.append(('apply', label))
                    cls.payload = cls.payload * 10 + label
                    return cls
                return decorate

            @tag(1)
            @tag(2)
            class Item:
                payload = value

            return Item.payload, events
    ''', ([0], [12], [-3])),
    'class_decorator_replacement': (4, '''
        def f(value):
            def wrap(cls):
                return 'wrapped', cls.payload

            @wrap
            class Item(object, metaclass=type):
                payload = value

            return Item
    ''', ([0], [12], [-3])),
    'ternary_iterable': (5, '''
        def f(flag, size):
            events = []
            def make(label):
                events.append(label)
                return range(size)
            for item in make('left') if flag else make('right'):
                events.append(item)
            return events
    ''', ([False, 0], [True, 0], [False, 3], [True, 3])),
    'short_circuit_iterable': (5, '''
        def f(flag, size):
            events = []
            def make(label, count):
                events.append(label)
                return range(count)
            for item in (make('left', size) if flag else ()) or make('right', 2):
                events.append(item)
            return events
    ''', ([False, 0], [True, 0], [False, 3], [True, 3])),
    'delete_global': (6, '''
        state = 0

        def f(value):
            global state
            state = value
            del state
            return 'state' in globals()
    ''', ([0], [5], [-3])),
    'delete_nonlocal_and_cell': (6, '''
        def f(value):
            saved = value
            extra = value + 1
            def clear():
                nonlocal saved
                del saved
            def peek():
                return extra
            seen = peek()
            clear()
            del extra
            return seen, 'saved' in locals(), 'extra' in locals()
    ''', ([0], [5], [-3])),
}
ROUNDS = tuple(range(1, 7))


def requests_for(stage=None):
    return [{'name': name, 'source': dedent(source).lstrip(), 'calls': [['f', args] for args in inputs]}
            for name, (round_number, source, inputs) in CASES.items()
            if stage is None or stage == round_number]


def oracle_rows(executable, version, requests):
    worker = ROOT / 'tests' / 'oracles' / 'faultline_native.py'
    reply = subprocess.run([str(executable), '-I', str(worker)], input=json.dumps(requests),
                           capture_output=True, encoding='utf-8', timeout=30)
    if reply.returncode:
        raise RuntimeError(reply.stderr.strip() or 'native oracle failed')
    rows = json.loads(reply.stdout)
    if [(row['version'], row['name']) for row in rows] != [(version, request['name']) for request in requests]:
        raise ValueError('native oracle returned incomplete or mismatched cases')
    for request, row in zip(requests, rows):
        count = len(request['calls'])
        if (len(row['behaviour']) != count or
                row.get('rebuilt_behaviour') is not None and len(row['rebuilt_behaviour']) != count):
            raise ValueError('native oracle returned incomplete observations for ' + row['name'])
    return rows


def run_version(version, requests, directory):
    executable = directory / ('python-' + version) / 'python.exe'
    if not executable.is_file():
        raise FileNotFoundError('missing test compiler: ' + str(executable))
    originals = oracle_rows(executable, version, requests)
    backend = importlib.import_module(package_name(version))
    results, rebuilt = {}, []
    for request, row in zip(requests, originals):
        result = results[row['name']] = {'name': row['name'], 'problems': [], 'observations': 0}
        try:
            source = backend.decompile(parse_pyc(bytes.fromhex(row['pyc_hex'])).code)
        except Exception as error:
            result['problems'].append('%s: %s' % (type(error).__name__, error))
        else:
            result['source'] = source
            rebuilt.append(dict(request, rebuilt=source))
    for row in oracle_rows(executable, version, rebuilt) if rebuilt else ():
        result = results[row['name']]
        result['problems'].extend(row['differences'])
        if not row['ast_equal']:
            result['problems'].append('AST differs')
        if row['rebuilt_behaviour'] is not None:
            result['observations'] = len(row['behaviour'])
        if row['behaviour'] != row['rebuilt_behaviour']:
            result['problems'].append('behaviour differs')
    return {'version': version, 'results': list(results.values())}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--round', type=int, choices=ROUNDS)
    parser.add_argument('--version', choices=LEGACY_SOURCE_VERSIONS)
    parser.add_argument('--interpreters', type=Path, default=ROOT / 'embed_python' / 'legacy_test_oracles')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args(argv)
    requests = requests_for(args.round)
    groups = []
    for version in (args.version,) if args.version else LEGACY_SOURCE_VERSIONS:
        try:
            group = run_version(version, requests, args.interpreters)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            group = {'version': version, 'results': [], 'error': str(error)}
        groups.append(group)
        if not args.json:
            if 'error' in group:
                print('%s: %s' % (version, group['error']))
            for row in group['results']:
                print('%s %-27s %s' % (version, row['name'], '; '.join(row['problems']) or 'OK'))
    rows = [row for group in groups for row in group['results']]
    total = len(groups) * len(requests)
    passed = sum(not row['problems'] for row in rows)
    if args.json:
        print(json.dumps(groups, ensure_ascii=True))
    else:
        print('faultline: %d/%d cases; %d behaviour comparisons' % (
            passed, total, sum(row['observations'] for row in rows)))
    return int(passed != total)


if __name__ == '__main__':
    sys.exit(main())
