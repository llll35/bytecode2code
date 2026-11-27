"""Native test oracle with a line budget for the faultline corpus (Python 3.5+)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from tests.oracles import legacy_native

_observe = legacy_native.behaviour


def bounded_behaviour(code, calls):
    visited = [0]

    def trace(frame, event, arg):
        if frame.f_code.co_filename != code.co_filename:
            return None
        if event == 'line':
            visited[0] += 1
            if visited[0] > 2000:
                raise RuntimeError('faultline fixture exceeded its line budget')
        return trace

    # Run one scenario at a time after a budget error, since the interpreter
    # disables tracing if a trace function raises.
    previous = sys.gettrace()
    try:
        results = []
        for call in calls:
            visited[0] = 0
            sys.settrace(trace)
            results.extend(_observe(code, [call]))
        return results
    finally:
        sys.settrace(previous)


if __name__ == '__main__':
    legacy_native.behaviour = bounded_behaviour
    legacy_native.main()
