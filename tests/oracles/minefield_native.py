"""Native, Python-3.5-compatible oracle for trusted minefield programs only."""
import ast
import importlib.util
import json
import marshal
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from tests.oracles.legacy_native import comparator, value


class LoopBudgetExceeded(RuntimeError):
    pass


def exception(error, depth=0):
    cause = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return [type(error).__name__, str(error), exception(cause, depth + 1) if cause is not None and depth < 4 else None]


def observe(code, kind, options):
    scope = {'__name__': 'minefield_fixture'}
    exec(code, scope)
    events, calls = [], [0]

    class Truth:
        def __init__(self, label, argument, decision):
            self.label, self.argument, self.decision, self.tests = label, argument, decision, 0
        def __bool__(self):
            self.tests += 1
            events.append(['truth', self.label, self.argument, self.tests])
            if self.decision == 'raise':
                raise ValueError(self.label + ' truth failed')
            return self.tests == 1 if self.decision == 'flip' else bool(self.decision)

    def gate(label):
        def call(argument):
            calls[0] += 1
            if calls[0] > 16:
                raise LoopBudgetExceeded('broken loop exceeded the callback budget')
            events.append(['call', label, argument])
            return Truth(label, argument, options.get(label, True))
        return call

    previous_trace = sys.gettrace()
    lines = [0]

    def bounded_trace(frame, event, argument):
        if event == 'line' and frame.f_code.co_filename == code.co_filename:
            lines[0] += 1
            if lines[0] > 1000:
                raise LoopBudgetExceeded('broken loop exceeded the source-line budget')
        return bounded_trace

    try:
        if kind == 'loop':
            sys.settrace(bounded_trace)
        try:
            result = scope['f']() if kind == 'literal' else scope['f'](options.get('limit', 3), gate('left'), gate('right'), events)
            outcome = ['return', value(result)]
        except Exception as error:
            outcome = ['raise', exception(error)]
    finally:
        if kind == 'loop':
            sys.settrace(previous_trace)
    return {'outcome': outcome, 'events': events}


def main():
    incoming = json.load(sys.stdin)
    compare = comparator() if any('rebuilt' in row for row in incoming) else None
    output = []
    for request in incoming:
        code = compile(request['source'], '<minefield:' + request['name'] + '>', 'exec', dont_inherit=True)
        header = importlib.util.MAGIC_NUMBER + struct.pack('<II', 0, 0)
        if sys.version_info[:2] >= (3, 7):
            header += struct.pack('<I', 0)
        row = {'name': request['name'], 'version': '%d.%d' % sys.version_info[:2],
               'pyc_hex': (header + marshal.dumps(code)).hex(),
               'observations': [observe(code, request['kind'], case) for case in request['scenarios']]}
        if 'rebuilt' in request:
            try:
                rebuilt = compile(request['rebuilt'], code.co_filename, 'exec', dont_inherit=True)
            except Exception as error:
                row.update(differences=[type(error).__name__ + ': ' + str(error)], ast_equal=False,
                           rebuilt_observations=[{'compile_error': str(error)} for _ in request['scenarios']])
            else:
                row.update(differences=compare(code, rebuilt),
                           ast_equal=ast.dump(ast.parse(request['source'])) == ast.dump(ast.parse(request['rebuilt'])),
                           rebuilt_observations=[observe(rebuilt, request['kind'], case) for case in request['scenarios']])
        output.append(row)
    json.dump(output, sys.stdout, ensure_ascii=True)


if __name__ == '__main__':
    main()
