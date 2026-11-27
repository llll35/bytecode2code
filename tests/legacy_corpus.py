"""Source/behaviour fixtures for the shared Python 3.5--3.8 back end.

The minimum version is a syntax requirement, not a decompiler skip list.
Native interpreters are used to build oracles, never by the production reader.
"""

# name: (minimum minor version, source, [(callable name, positional args), ...])
CASES = {
    "arguments_closure": (5, '''
"""legacy module docstring"""
def outer(a: int, b=2, *args, scale: int=3, **kwargs) -> tuple:
    """closure docstring"""
    value = a + b
    def inner(x=1):
        nonlocal value
        value += x
        return value * scale, args, kwargs
    return inner(), inner(2)
''', [("outer", [4]), ("outer", [0, 7, 8, 9])]),
    "calls_unpack": (5, '''
def collect(*args, **kwargs):
    return args, sorted(kwargs.items())
def f(a, items, options):
    values = [a, *items, 9]
    mapping = {"first": a, **options, "last": 9}
    return collect(a, *items, tail=9, **options), values, mapping
''', [("f", [1, [2, 3], {"extra": 4}]), ("f", [0, [], {}])]),
    "old_call_keywords": (5, '''
def collect(*args, **kwargs):
    return args, sorted(kwargs.items())
def f(items, options):
    return (collect(1, x=2), collect(*items), collect(**options),
            collect(1, *items, x=2), collect(1, *items, **options),
            collect(1, x=2, **options))
''', [("f", [[3, 4], {"y": 5}]), ("f", [[], {}])]),
    "class_decorators": (5, '''
class Base:
    def value(self):
        return 2
class Child(Base, metaclass=type):
    """class docstring"""
    def __init__(self, value=3):
        self.x = value
    @property
    def twice(self):
        return self.x * 2
    def value(self):
        return super().value() + self.twice
def f(value):
    return Child(value).value()
''', [("f", [4]), ("f", [0])]),
    "comprehensions": (5, '''
def f(n):
    rows = [[x + y for y in range(x) if y % 2] for x in range(n)]
    mapping = {x: x * 2 for x in range(n) if x}
    values = {x + 1 for x in range(n)}
    total = sum(x * 3 for x in range(n))
    return rows, mapping, sorted(values), total
''', [("f", [0]), ("f", [5])]),
    "loop_else": (5, '''
def f(n):
    out = []
    for x in range(n):
        if x == 1:
            continue
        if x > 3:
            break
        out.append(x)
    else:
        out.append(-1)
    i = 0
    while i < n:
        i += 1
        if i == 2:
            continue
        if i > 4:
            break
        out.append(i * 10)
    else:
        out.append(-2)
    return out
''', [("f", [0]), ("f", [3]), ("f", [8])]),
    "nested_loops": (5, '''
def f(n):
    out = []
    for x in range(n):
        for y in range(n):
            if x == y:
                break
            out.append((x, y))
        else:
            out.append((x, -1))
        while x:
            x -= 1
    return out
''', [("f", [0]), ("f", [3])]),
    "except_chain": (5, '''
def f(value):
    try:
        result = int(value)
    except (ValueError, TypeError) as error:
        return type(error).__name__
    except:
        raise
    else:
        return result + 1
''', [("f", ["4"]), ("f", ["x"]), ("f", [None])]),
    "finally_return": (5, '''
def f(n):
    events = []
    def inner():
        try:
            events.append("body")
            return n + len(events)
        finally:
            events.append("finally")
    value = inner()
    return value, events
''', [("f", [0]), ("f", [7])]),
    "finally_override": (5, '''
def f(n):
    try:
        return n + 1
    finally:
        if n < 0:
            return 99
def g(n):
    try:
        try:
            return n * 2
        finally:
            n += 1
    finally:
        n += 2
''', [("f", [-1]), ("f", [2]), ("g", [3])]),
    "try_else_finally": (5, '''
def f(value):
    out = []
    try:
        x = int(value)
    except ValueError as error:
        out.append(type(error).__name__)
    else:
        out.append(x)
    finally:
        out.append("end")
    return out
''', [("f", ["7"]), ("f", ["x"])]),
    "loop_cleanup": (5, '''
def f(n):
    out = []
    for x in range(n):
        try:
            if x == 1:
                continue
            if x == 3:
                break
            out.append(x)
        finally:
            out.append(-x)
    else:
        out.append("else")
    return out
''', [("f", [0]), ("f", [3]), ("f", [7])]),
    "with_cleanup": (5, '''
class Manager:
    def __init__(self, events, suppress=False):
        self.events = events
        self.suppress = suppress
    def __enter__(self):
        self.events.append("enter")
        return 7
    def __exit__(self, kind, error, traceback):
        self.events.append("exit")
        return self.suppress
def f(fail):
    events = []
    with Manager(events, True) as value:
        events.append(value)
        if fail:
            raise ValueError("test")
    return events
def g(n):
    events = []
    def inner():
        with Manager(events) as value:
            return value + n
    value = inner()
    return value, events
''', [("f", [False]), ("f", [True]), ("g", [2])]),
    "with_loop": (5, '''
class Manager:
    def __enter__(self):
        return 2
    def __exit__(self, kind, error, traceback):
        return False
def f(n):
    out = []
    for x in range(n):
        with Manager() as y:
            if x == 1:
                continue
            if x > 3:
                break
            out.append(x + y)
    else:
        out.append(-1)
    return out
''', [("f", [0]), ("f", [3]), ("f", [7])]),
    "assert_slices": (5, '''
def f(values, a):
    assert a >= 0, "negative"
    return values[1:a:2], values[::-1], a in values, a is None
''', [("f", [[1, 2, 3, 4], 3]), ("f", [[1], -1])]),
    "yield_from": (5, '''
def generate(n):
    for x in range(n):
        yield x * 2
    yield from (x + 1 for x in range(n))
def f(n):
    return list(generate(n))
''', [("f", [0]), ("f", [3])]),
    "async_protocols": (5, '''
class AsyncItems:
    def __init__(self, n):
        self.n = n
        self.i = 0
    def __aiter__(self):
        return self
    async def __anext__(self):
        if self.i >= self.n:
            raise StopAsyncIteration
        self.i += 1
        return self.i
class AsyncManager:
    async def __aenter__(self):
        return 2
    async def __aexit__(self, kind, error, traceback):
        return False
async def double(x):
    return x * 2
async def f(n):
    out = []
    async with AsyncManager() as scale:
        async for value in AsyncItems(n):
            out.append(await double(value * scale))
    return out
''', [("f", [0]), ("f", [3])]),
    "annotations_fstring": (6, '''
value: int = 3
class Item:
    label: str
    number: int = 4
def f(a: int, b: str="x") -> str:
    return f"{a!r:>5} {b!s} {a:#x}"
''', [("f", [7]), ("f", [3, "word"])]),
    "future_annotations": (7, '''
from __future__ import annotations
value: list[int] = []
def f(x: list[int], y: int=2) -> list[int]:
    return [v + y for v in x]
''', [("f", [[1, 2]])]),
    "posonly_walrus": (8, '''
def f(values, /, scale=2, *, limit=3):
    return [y for x in values if (y := x * scale) > limit]
''', [("f", [[1, 2, 3]]), ("f", [[]])]),
    "except_constant_returns": (5, '''
def f(x):
    try:
        return int(x) + 1
    except ValueError:
        return 0
    except TypeError:
        return None
''', [("f", ["4"]), ("f", ["x"]), ("f", [None])]),
    "loop_except_edges": (5, '''
def f(values):
    out = []
    for x in values:
        try:
            if x < 0:
                continue
            if x == 0:
                raise ValueError("zero")
            out.append(x)
        except ValueError:
            pass
    return out
def g(values):
    out = []
    for x in values:
        try:
            if x == 0:
                raise ValueError("zero")
            out.append(x)
        except ValueError as error:
            out.append(str(error))
            continue
        out.append("tail")
    return out
def h(n):
    while True:
        try:
            if n:
                raise ValueError("again")
            break
        except ValueError as error:
            n -= 1
    return n
''', [("f", [[-1, 0, 2]]), ("g", [[0, 2, 0]]), ("h", [0]), ("h", [3])]),
    "with_try_returns": (5, '''
class Manager:
    def __enter__(self):
        return 7
    def __exit__(self, kind, error, traceback):
        return False
def f(x):
    try:
        with Manager() as value:
            result = value + int(x)
        return result
    except ValueError:
        return None
def g(n):
    with Manager() as value:
        try:
            return value + n
        finally:
            n += 1
''', [("f", ["2"]), ("f", ["x"]), ("g", [3])]),
    "async_comprehensions": (6, '''
class AsyncItems:
    def __init__(self, n):
        self.n = n
        self.i = 0
    def __aiter__(self):
        return self
    async def __anext__(self):
        if self.i >= self.n:
            raise StopAsyncIteration
        self.i += 1
        return self.i
async def double(x):
    return x * 2
async def f(n):
    a = [await double(x) async for x in AsyncItems(n) if x % 2]
    b = {x: await double(x) async for x in AsyncItems(n)}
    c = {x + 1 async for x in AsyncItems(n)}
    return a, b, sorted(c)
''', [("f", [0]), ("f", [4])]),
    "async_generators": (6, '''
async def stream(n):
    for x in range(n):
        yield x * 2
async def f(n):
    out = []
    async for x in stream(n):
        out.append(x)
    return out
''', [("f", [0]), ("f", [4])]),
}
