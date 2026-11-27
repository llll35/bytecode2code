#!/usr/bin/env python3
"""Strict legacy decompiler stress cases. Run `python switchback.py --round 1` or `--round 2`.

Only the small in-tree programs below are compiled and executed. The old
interpreters serve as test compilers; the portable reader and decompiler run
on the current host. No downloads or execution of user programs.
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
from tests.oracles.verify_legacy import invoke

FEED = dedent('''
    class Feed:
        def __init__(self, size, log):
            self.size = size
            self.log = log
            self.index = 0

        def __aiter__(self):
            self.log.append('iter')
            return self

        async def __anext__(self):
            i = self.index
            self.log.append(('next', i))
            if i >= self.size:
                raise StopAsyncIteration
            self.index += 1
            return i, -i
''').lstrip()

ASYNC_CALLS = [['f', [size, stop]] for size in (0, 1, 4) for stop in (-1, 0, 2)]
UPDATE_CALLS = [['f', [a, b, delta]] for a, b in ((2, 7), (7, 2), (-2, 9)) for delta in (0, 3)]
CASES = {
    'async_break_else': (1, FEED + dedent('''
        async def f(size, stop):
            log = []
            async for row in Feed(size, log):
                log.append(row)
                if row[0] == stop:
                    break
            else:
                log.append('exhausted')
            log.append('after')
            return log
    '''), ASYNC_CALLS),
    'async_pair_target': (1, FEED + dedent('''
        async def f(size, stop):
            log = []
            async for i, value in Feed(size, log):
                if i == stop:
                    continue
                log.append(value)
            return log
    '''), ASYNC_CALLS),
    'async_continue_break_else': (1, FEED + dedent('''
        async def f(size, stop):
            log = []
            async for i, value in Feed(size, log):
                if i == stop:
                    break
                if i % 2:
                    continue
                log.append(value)
            else:
                log.append('exhausted')
            log.append('after')
            return log
    '''), ASYNC_CALLS),
    'attribute_swap': (2, dedent('''
        class Box:
            pass

        def f(a, b, delta):
            box = Box()
            box.value = 10
            events = []
            def receiver():
                events.append('receiver')
                return box
            def amount():
                events.append('amount')
                return delta
            receiver().value += amount()
            a, b = b, a
            return a, b, box.value, events
    ''').lstrip(), UPDATE_CALLS),
    'subscript_swap': (2, dedent('''
        def f(a, b, delta):
            values = [10]
            events = []
            def receiver():
                events.append('receiver')
                return values
            def key():
                events.append('key')
                return 0
            def amount():
                events.append('amount')
                return delta
            receiver()[key()] += amount()
            a, b = b, a
            return a, b, values, events
    ''').lstrip(), UPDATE_CALLS),
    'inplace_repeated': (2, dedent('''
        class Box:
            pass

        def f(a, b, delta):
            box = Box()
            box.value = [10]
            values = [box.value]
            events = []
            def receiver():
                events.append('receiver')
                return box
            def key():
                events.append('key')
                return 0
            receiver().value += [delta]
            values[key()] += [a]
            a, b = b, a
            return a, b, values, box.value is values[0], events
    ''').lstrip(), UPDATE_CALLS),
}


def requests_for(round_number=None):
    return [{'name': name, 'source': source, 'calls': calls}
            for name, (stage, source, calls) in CASES.items()
            if round_number is None or stage == round_number]


def oracle_rows(executable, requests, version):
    rows = invoke(executable, requests)
    expected = [(version, request['name']) for request in requests]
    if [(row['version'], row['name']) for row in rows] != expected:
        raise ValueError('native compiler returned incomplete or mismatched cases')
    for row, request in zip(rows, requests):
        count = len(request['calls'])
        if (len(row['behaviour']) != count
                or row.get('rebuilt_behaviour') is not None and len(row['rebuilt_behaviour']) != count):
            raise ValueError('native compiler returned incomplete observations for ' + row['name'])
    return rows


def run_version(version, requests, interpreters):
    executable = interpreters / ('python-' + version) / 'python.exe'
    if not executable.is_file():
        raise FileNotFoundError('missing test compiler: ' + str(executable))
    originals = oracle_rows(executable, requests, version)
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
    for row in oracle_rows(executable, rebuilt, version) if rebuilt else ():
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
    parser.add_argument('--round', type=int, choices=(1, 2))
    parser.add_argument('--version', choices=LEGACY_SOURCE_VERSIONS)
    parser.add_argument('--interpreters', type=Path, default=ROOT / 'embed_python/legacy_test_oracles')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args(argv)
    selected = requests_for(args.round)
    if not selected:
        parser.error('no cases in this round')
    groups = []
    for version in (args.version,) if args.version else LEGACY_SOURCE_VERSIONS:
        try:
            group = run_version(version, selected, args.interpreters)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
            group = {'version': version, 'results': [], 'error': str(error)}
        groups.append(group)
        if not args.json:
            if 'error' in group:
                print('Python %s: %s' % (version, group['error']))
            for row in group['results']:
                print('%s %-26s %s' % (version, row['name'], '; '.join(row['problems']) or 'OK'))
    rows = [row for group in groups for row in group['results']]
    total = len(groups) * len(selected)
    passed = sum(not row['problems'] for row in rows)
    if args.json:
        print(json.dumps(groups, ensure_ascii=True))
    else:
        print('switchback: %d/%d cases; %d behaviour comparisons' % (
            passed, total, sum(row['observations'] for row in rows)))
    return int(passed != total)


if __name__ == '__main__':
    sys.exit(main())
