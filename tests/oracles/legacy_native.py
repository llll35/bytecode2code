"""Development-only CPython oracle, deliberately compatible with Python 3.5.

Consumes a JSON list of {name, source, calls, rebuilt?} on stdin. Returns native
marshal/metadata/dis/AST/behaviour results on stdout. It never imports the
portable reader or decompiler. Only trusted test corpus programs are executed.
"""
import ast
import dis
import importlib.util
import inspect
import json
import marshal
import math
import os
import re
import struct
import sys


def value(item):
    if hasattr(item, "co_code"):
        return {"type": "code", "name": item.co_name}
    if item is Ellipsis:
        return {"type": "ellipsis"}
    if isinstance(item, bytes):
        return {"type": "bytes", "hex": item.hex()}
    if isinstance(item, complex):
        return {"type": "complex", "real": value(item.real), "imag": value(item.imag)}
    if isinstance(item, float) and not math.isfinite(item):
        return {"type": "float", "value": repr(item)}
    if isinstance(item, (tuple, list, set, frozenset)):
        items = [value(child) for child in item]
        if isinstance(item, (set, frozenset)):
            items.sort(key=repr)
        return {"type": type(item).__name__, "items": items}
    if isinstance(item, dict):
        items = [[value(k), value(v)] for k, v in item.items()]
        items.sort(key=lambda pair: repr(pair[0]))
        return {"type": "dict", "items": items}
    if item is None or isinstance(item, (bool, int, float, str)):
        return item
    if callable(item):
        return {"type": "symbol", "name": item.__name__}
    raise TypeError(type(item).__name__)


def codes(code, path="0"):
    row = {"id": path}
    fields = ("co_argcount", "co_posonlyargcount", "co_kwonlyargcount", "co_nlocals",
              "co_stacksize", "co_flags", "co_code", "co_consts", "co_names",
              "co_varnames", "co_cellvars", "co_freevars", "co_name", "co_filename",
              "co_firstlineno", "co_lnotab")
    for field in fields:
        row[field] = value(getattr(code, field, 0))
    line = None
    row["instructions"] = []
    for ins in dis.get_instructions(code):
        if ins.starts_line is not None:
            line = ins.starts_line
        row["instructions"].append({"offset": ins.offset, "opcode": ins.opcode,
                                    "opname": ins.opname, "arg": ins.arg,
                                    "argval": value(ins.argval), "line": line,
                                    "is_jump_target": ins.is_jump_target})
    result = [row]
    for index, const in enumerate(code.co_consts):
        if hasattr(const, "co_code"):
            result.extend(codes(const, path + "." + str(index)))
    return result


def behaviour(code, calls):
    if not calls:
        return []
    scope = {"__name__": "legacy_fixture"}
    exec(code, scope)
    results = []
    for name, args in calls:
        try:
            result = scope[name](*args)
            if inspect.iscoroutine(result):
                try:
                    while True:
                        result.send(None)
                except StopIteration as done:
                    result = done.value
            results.append({"value": value(result)})
        except Exception as error:
            results.append({"error": type(error).__name__, "args": value(error.args)})
    return results


def comparator():
    # Erasing LOCAL variable annotations changes no comparison rule and makes
    # this same repository comparator parse on 3.5. Its file is never edited.
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "equivalence.py")
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    if sys.version_info[:2] == (3, 5):
        source = re.sub(r"(?m)^(\s+)([A-Za-z_]\w*): [^=\n]+ = ", r"\1\2 = ", source)
    namespace = {}
    exec(compile(source, path, "exec"), namespace)
    return namespace["compare"]


def main():
    incoming = json.load(sys.stdin)
    result = []
    compare = comparator() if any("rebuilt" in row for row in incoming) else None
    for row in incoming:
        filename = "legacy_" + row["name"] + ".py"
        code = compile(row["source"], filename, "exec", dont_inherit=True)
        header = importlib.util.MAGIC_NUMBER + struct.pack("<II", 0, 0)
        if sys.version_info[:2] >= (3, 7):
            header += struct.pack("<I", 0)
        output = {"name": row["name"], "version": "%d.%d" % sys.version_info[:2],
                  "patch": sys.version.split()[0], "pyc_hex": (header + marshal.dumps(code)).hex(),
                  "code_objects": codes(code), "behaviour": behaviour(code, row.get("calls", []))}
        if "rebuilt" in row:
            try:
                rebuilt = compile(row["rebuilt"], filename, "exec", dont_inherit=True)
            except (SyntaxError, ValueError) as error:
                output["differences"] = [type(error).__name__ + ": " + str(error)]
                output["ast_equal"] = False
                output["rebuilt_behaviour"] = None
            else:
                output["differences"] = compare(code, rebuilt)
                output["ast_equal"] = (ast.dump(ast.parse(row["source"])) == ast.dump(ast.parse(row["rebuilt"])))
                output["rebuilt_behaviour"] = behaviour(rebuilt, row.get("calls", []))
        result.append(output)
    json.dump(result, sys.stdout, ensure_ascii=True)


if __name__ == "__main__":
    main()
