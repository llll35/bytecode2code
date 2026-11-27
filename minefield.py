#!/usr/bin/env python3
"""Two-round, non-destructive stress driver for portable legacy reconstruction.

python minefield.py --round 1
python minefield.py --round 2
python minefield.py --json _scratch/minefield.json

Uses the native 3.5--3.8 builds in embed_python/legacy_test_oracles ONLY as
test compilers/oracles. Reconstruction always runs in the current Python.
Inputs are trusted small programs; no user files are rewritten or executed.
Stateful truth callbacks have a hard budget so broken loops cannot hang.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable

VERSIONS = ('3.5', '3.6', '3.7', '3.8')
CASES = {
    'literal_dict': (1, 'literal', 'def f():\n    return {**{"x": 1}}\n'),
    'empty_dict': (1, 'literal', 'def f():\n    return {**{}}\n'),
    'dict_prefix': (1, 'literal', 'def f():\n    return {"x": 1, **{"y": 2}}\n'),
    'dict_nested': (1, 'literal', 'def f():\n    return {**{**{"x": 1}}}\n'),
    'literal_kwargs': (1, 'literal', 'def target(**kw):\n    return sorted(kw.items())\ndef f():\n    return target(**{"x": 1})\n'),
    'empty_kwargs': (1, 'literal', 'def target(**kw):\n    return sorted(kw.items())\ndef f():\n    return target(**{})\n'),
    'duplicate_kwargs': (1, 'literal', 'def target(**kw):\n    return sorted(kw.items())\ndef f():\n    return target(x=1, **{"x": 2})\n'),
    'while_and': (2, 'loop', '''
def f(n, left, right, log):
    i = 0
    while i < n and left(i):
        log.append(("body", i))
        i += 1
        if i == 4:
            break
    else:
        log.append("else")
    return i
'''.lstrip()),
    'while_or': (2, 'loop', '''
def f(n, left, right, log):
    i = 0
    while i < n and (left(i) or right(i)):
        log.append(("body", i))
        i += 1
        if i == 4:
            break
    else:
        log.append("else")
    return i
'''.lstrip()),
    'while_cleanup': (2, 'loop', '''
def f(n, left, right, log):
    i = 0
    while i < n and (left(i) or right(i)):
        try:
            log.append(("body", i))
            i += 1
            if i == 2:
                continue
            if i == 4:
                break
        finally:
            log.append(("cleanup", i))
    else:
        log.append("else")
    return i
'''.lstrip()),
}


def requests(names):
    return [{'name': name, 'kind': CASES[name][1], 'source': CASES[name][2],
             'scenarios': [{}] if CASES[name][1] == 'literal' else loop_scenarios()}
            for name in names]


def loop_scenarios():
    return [{'limit': limit, 'left': left, 'right': right}
            for limit in (0, 3, 5)
            for left, right in itertools.product((False, True, 'raise', 'flip'), repeat=2)]


def invoke(executable, incoming):
    completed = subprocess.run([str(executable), '-I', str(ROOT / 'tests/oracles/minefield_native.py')],
                               input=json.dumps(incoming, ensure_ascii=True), capture_output=True,
                               encoding='utf-8', errors='replace', timeout=120,
                               env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1'))
    if completed.returncode:
        raise RuntimeError(completed.stderr)
    result = json.loads(completed.stdout)
    if len(result) != len(incoming) or [row['name'] for row in result] != [row['name'] for row in incoming]:
        raise RuntimeError('incomplete or reordered native oracle results')
    for request, row in zip(incoming, result):
        expected = len(request['scenarios'])
        if len(row.get('observations', [])) != expected:
            raise RuntimeError('incomplete original observations for ' + request['name'])
        if 'rebuilt' in request and len(row.get('rebuilt_observations', [])) != expected:
            raise RuntimeError('incomplete rebuilt observations for ' + request['name'])
    return result


def check(version, names, interpreters=None):
    directory = Path(interpreters) if interpreters is not None else ROOT / 'embed_python/legacy_test_oracles'
    executable = directory / ('python-' + version) / 'python.exe'
    group = {'version': version, 'results': []}
    if not executable.is_file():
        group['error'] = 'native TEST compiler missing: ' + str(executable)
        return group
    try:
        incoming = requests(names)
        originals = invoke(executable, incoming)
        module = importlib.import_module('py' + version.replace('.', '') + 'Decompiler')
        rebuilt, results = [], []
        for request, original in zip(incoming, originals):
            row = {'name': original['name'], 'round': CASES[original['name']][0], 'status': 'CRASH',
                   'diffs': [], 'scenarios': 0, 'output': ''}
            try:
                parsed = portable.parse_pyc(bytes.fromhex(original['pyc_hex']))
                portable.to_dict(parsed)
                row['output'] = module.decompile(parsed.code)
                rebuilt.append(dict(request, rebuilt=row['output']))
            except Exception as error:
                row['diffs'].append(type(error).__name__ + ': ' + str(error))
            results.append(row)
        for actual in invoke(executable, rebuilt) if rebuilt else []:
            row = next(item for item in results if item['name'] == actual['name'])
            row['diffs'].extend(actual['differences'])
            if not actual['ast_equal']:
                row['diffs'].append('source AST differs')
            for index, (expected, got) in enumerate(zip(actual['observations'], actual['rebuilt_observations'])):
                row['scenarios'] += 1
                if expected != got:
                    row['diffs'].append('behavior #%d: %r != %r' % (index, expected, got))
            row['status'] = 'DIFF' if row['diffs'] else 'OK'
        group['results'] = results
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        group['error'] = type(error).__name__ + ': ' + str(error)
    return group


def check_in_child(version, names, interpreters=None):
    # Keep reconstruction itself inside a bounded child too. A decoder/AST
    # scanner getting stuck must fail this version, not hang the whole driver.
    command = [sys.executable, str(Path(__file__).resolve()), '--worker', '--version', version, '--json', '-']
    for name in names:
        command.extend(('--case', name))
    if interpreters is not None:
        command.extend(('--interpreters', str(interpreters)))
    try:
        completed = subprocess.run(command, cwd=str(ROOT), capture_output=True, encoding='utf-8',
                                   errors='replace', timeout=180)
        group = json.loads(completed.stdout)
        if [row['name'] for row in group.get('results', [])] != names and not group.get('error'):
            raise ValueError('incomplete reconstruction child results')
        if completed.returncode and not (group.get('error') or any(row['status'] != 'OK' for row in group['results'])):
            group['error'] = 'stress child exited %d: %s' % (completed.returncode, completed.stderr[-1000:])
        return group
    except (subprocess.TimeoutExpired, OSError, ValueError) as error:
        return {'version': version, 'results': [], 'error': type(error).__name__ + ': ' + str(error)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--round', type=int, choices=(1, 2))
    parser.add_argument('--version', choices=VERSIONS)
    parser.add_argument('--case', action='append', choices=tuple(CASES))
    parser.add_argument('--interpreters', type=Path)
    parser.add_argument('--json', metavar='PATH')
    parser.add_argument('--verbose', '-v', action='store_true')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    names = args.case or [name for name, (round_number, _, _) in CASES.items()
                         if args.round is None or args.round == round_number]
    if not names:
        parser.error('no cases for the selected round')
    if args.worker and args.version is None:
        parser.error('--worker needs a version')
    # Initialise shared lazily imported modules before independent version jobs.
    importlib.import_module('py39Decompiler.condition_graph')
    for version in VERSIONS:
        importlib.import_module('py' + version.replace('.', '') + 'Decompiler')
    versions = (args.version,) if args.version else VERSIONS
    if args.worker:
        groups = [check(args.version, names, args.interpreters)]
    else:
        with ThreadPoolExecutor(max_workers=len(versions)) as pool:
            groups = list(pool.map(lambda version: check_in_child(version, names, args.interpreters), versions))
    status = int(any(group.get('error') or any(row['status'] != 'OK' for row in group['results']) for group in groups))
    if args.json == '-':
        print(json.dumps(groups[0] if args.worker else groups, ensure_ascii=True))
        return status
    if args.json:
        Path(args.json).write_text(json.dumps(groups, ensure_ascii=True, indent=2), encoding='utf-8')
    total = passed = observations = 0
    for group in groups:
        print('Python ' + group['version'])
        if group.get('error'):
            print('  [ERROR] ' + group['error'])
        for row in group['results']:
            total += 1
            passed += row['status'] == 'OK'
            observations += row['scenarios']
            print('  [%-5s] round %d %-20s %s' % (row['status'], row['round'], row['name'], '; '.join(row['diffs'][:2])))
            if args.verbose and row['status'] != 'OK':
                print(row['output'])
    print('minefield: %d/%d cases passed; %d bounded observations' % (passed, total, observations))
    return status


if __name__ == '__main__':
    sys.exit(main())
