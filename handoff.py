#!/usr/bin/env python3
"""Round-trip stress test for context-manager bindings on CPython 3.9–3.15.

`python handoff.py` tests all embedded versions. Use `--version 3.12` or
`--case nested_star` to narrow the run. Only the finite, built-in programs
below are compiled and executed; no user programs or files are modified.
"""
import argparse
import ast
import importlib
import importlib.util
import itertools
import json
import marshal
from pathlib import Path
import struct
import subprocess
import sys
from textwrap import dedent

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from decompiler_support.registry import NATIVE_SOURCE_VERSIONS, interpreter_path, package_name
from tests.equivalence import compare


CASES = {
    'pair': (False, 'pair', '''
        def f(make, work):
            with make() as (left, right):
                work(left, right)
            return work('after')
    '''),
    'nested_star': (False, 'nested', '''
        def f(make, work):
            with make() as (tag, (first, *middle, last)):
                return work(tag, first, middle, last)
            return 'suppressed'
    '''),
    'async_pair': (True, 'pair', '''
        async def f(make, work):
            async with make() as (left, right):
                await work(left, right)
            return await work('after')
    '''),
    'async_singleton': (True, 'singleton', '''
        async def f(make, work):
            async with make() as (only,):
                return await work(only)
            return 'suppressed'
    '''),
    'equal_returns': (False, 'pair', '''
        def f(make, work):
            with make() as (left, right):
                return 'same'
            return 'same'
    '''),
}


class Payload:
    """Record exactly which items the binding consumes."""

    def __init__(self, label, items, events, fail=False):
        self.label, self.items, self.events, self.fail = label, items, events, fail

    def __iter__(self):
        self.events.append(('iter', self.label))
        for index, item in enumerate(self.items):
            self.events.append(('next', self.label, index))
            if self.fail and index == 1:
                raise ValueError('iteration failed')
            yield item
        self.events.append(('exhausted', self.label))


class Pause:
    def __await__(self):
        yield None


def drive(coroutine, events):
    """Exercise actual suspension without an event loop or I/O."""
    try:
        for _ in range(16):
            try:
                coroutine.send(None)
            except StopIteration as done:
                return done.value
            events.append('suspend')
        raise RuntimeError('suspension budget exceeded')
    finally:
        coroutine.close()


def describe(error, depth=0):
    cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return (type(error).__name__, str(error),
            describe(cause, depth + 1) if cause is not None and depth < 3 else None)


def scenarios():
    modes = ('propagate', 'suppress', 'raise_exit')
    yield from itertools.product(('valid', 'short', 'long', 'iter_error'), modes, (False, True))
    for mode in modes:
        yield ('enter_error', mode, False)


def observe(code, asynchronous, shape, scenario):
    payload_mode, exit_mode, fail_body = scenario
    namespace, events = {}, []
    exec(code, namespace)
    if shape == 'nested':
        children = (4,) if payload_mode == 'short' else (4, 5, 6, 7)
        inner = Payload('inner', children, events, fail=payload_mode == 'iter_error')
        items = ('tag', inner, 'extra') if payload_mode == 'long' else ('tag', inner)
        payload = Payload('outer', items, events)
    else:
        size = 2 if shape == 'pair' else 1
        size += {'short': -1, 'long': 1, 'iter_error': 1}.get(payload_mode, 0)
        payload = Payload('outer', tuple(range(size)), events, fail=payload_mode == 'iter_error')

    class Manager:
        def __enter__(self):
            events.append('enter')
            if payload_mode == 'enter_error':
                raise LookupError('entry failed')
            return payload

        def __exit__(self, kind, error, traceback):
            events.append(('exit', None if error is None else describe(error)))
            if exit_mode == 'raise_exit':
                raise RuntimeError('exit failed')
            return exit_mode == 'suppress'

        async def __aenter__(self):
            await Pause()
            return self.__enter__()

        async def __aexit__(self, kind, error, traceback):
            await Pause()
            return self.__exit__(kind, error, traceback)

    def make():
        events.append('make')
        return Manager()

    def work(*args):
        events.append(('work', args))
        if fail_body and args != ('after',):
            raise ArithmeticError('body failed')
        return args

    async def async_work(*args):
        await Pause()
        return work(*args)

    try:
        value = namespace['f'](make, async_work if asynchronous else work)
        result = ('return', drive(value, events) if asynchronous else value)
    except Exception as error:
        result = ('raise', describe(error))
    return result, events


def check_case(name):
    asynchronous, shape, source = CASES[name]
    source = dedent(source).lstrip()
    row = {'name': name, 'diffs': [], 'observations': 0, 'output': ''}
    try:
        package = package_name('%d.%d' % sys.version_info[:2])
        parser = importlib.import_module(package + '.pyc_parser').PyCParser
        original = compile(source, '<handoff:' + name + '>', 'exec', dont_inherit=True)
        data = importlib.util.MAGIC_NUMBER + struct.pack('<III', 0, 0, 0) + marshal.dumps(original)
        output = row['output'] = importlib.import_module(package).decompile(parser.parse(data).code)
        rebuilt = compile(output, original.co_filename, 'exec', dont_inherit=True)
        if ast.dump(ast.parse(output)) != ast.dump(ast.parse(source)):
            row['diffs'].append('source AST differs')
        row['diffs'].extend(compare(original, rebuilt))
        for scenario in scenarios():
            expected = observe(original, asynchronous, shape, scenario)
            actual = observe(rebuilt, asynchronous, shape, scenario)
            if expected != actual and not row.get('first_behavior_diff'):
                row['first_behavior_diff'] = '%r: %r != %r' % (scenario, expected, actual)
                row['diffs'].append('behavior differs')
            row['observations'] += 1
    except Exception as error:
        row['diffs'].append('%s: %s' % (type(error).__name__, error))
    return row


def run_child(version, names):
    executable = interpreter_path(str(ROOT), version)
    command = [executable, str(Path(__file__).resolve()), '--one', '--json']
    for name in names:
        command.extend(('--case', name))
    try:
        reply = subprocess.run(command, capture_output=True, encoding='utf-8', timeout=30, cwd=ROOT)
        if reply.returncode not in (0, 1) or not reply.stdout:
            raise ValueError(reply.stderr.strip() or 'child did not report results')
        result = json.loads(reply.stdout)[0]
        if result['version'] != version or [row['name'] for row in result['results']] != names:
            raise ValueError('child returned mismatched cases')
        if bool(reply.returncode) != any(row['diffs'] for row in result['results']):
            raise ValueError('child status disagrees with results')
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return {'version': version, 'results': [], 'error': str(error)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--one', action='store_true', help='run on the current interpreter')
    mode.add_argument('--version', choices=NATIVE_SOURCE_VERSIONS)
    parser.add_argument('--case', action='append', choices=tuple(CASES))
    parser.add_argument('--json', action='store_true', help='emit the report as JSON')
    parser.add_argument('-v', '--verbose', action='store_true', help='show rebuilt source and behavior differences')
    args = parser.parse_args(argv)
    names = args.case or list(CASES)
    if args.one:
        version = '%d.%d' % sys.version_info[:2]
        if version not in NATIVE_SOURCE_VERSIONS:
            parser.error('--one requires CPython 3.9 through 3.15')
        groups = [{'version': version, 'results': [check_case(name) for name in names]}]
    else:
        versions = (args.version,) if args.version else NATIVE_SOURCE_VERSIONS
        groups = [run_child(version, names) for version in versions]
    passed = sum(not row['diffs'] for group in groups for row in group['results'])
    total = len(groups) * len(names)
    if args.json:
        print(json.dumps(groups, ensure_ascii=True))
    else:
        for group in groups:
            if 'error' in group:
                print(group['version'], group['error'])
            for row in group['results']:
                print('%s %-20s %s' % (group['version'], row['name'], 'OK' if not row['diffs'] else '; '.join(row['diffs'])))
                if args.verbose and row['diffs']:
                    print(row['output'])
                    if 'first_behavior_diff' in row:
                        print(row['first_behavior_diff'])
        count = sum(row['observations'] for group in groups for row in group['results'])
        print('handoff: %d/%d cases; %d behavior comparisons' % (passed, total, count))
    return int(passed != total)


if __name__ == '__main__':
    sys.exit(main())
