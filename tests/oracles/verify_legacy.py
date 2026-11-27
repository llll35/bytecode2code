"""Optional development gate: native 3.5--3.8 oracles, one host decompiler.

python -m tests.oracles.verify_legacy --interpreters PATH --output REPORT_DIRECTORY

PATH contains python-3.5/python.exe through python-3.8/python.exe. These are
TEST oracles only; the production reader/back end never starts an interpreter.
No comparator rules in tests/equivalence.py are changed or allow-listed.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pyc_to_bytecode as portable
from tests.legacy_corpus import CASES
from tests.oracles import legacy_native as oracle


def value(item):
    if isinstance(item, portable.Symbol):
        return {"type": "symbol", "name": item.name}
    if isinstance(item, (tuple, list, set, frozenset)):
        items = [value(child) for child in item]
        if isinstance(item, (set, frozenset)):
            items.sort(key=repr)
        return {"type": type(item).__name__, "items": items}
    if isinstance(item, dict):
        items = [[value(k), value(v)] for k, v in item.items()]
        items.sort(key=lambda pair: repr(pair[0]))
        return {"type": "dict", "items": items}
    return oracle.value(item)


def portable_codes(code):
    rows = []
    for path, child in portable.walk_code(code):
        row = {"id": path}
        fields = ("co_argcount", "co_posonlyargcount", "co_kwonlyargcount", "co_nlocals",
                  "co_stacksize", "co_flags", "co_code", "co_consts", "co_names",
                  "co_varnames", "co_cellvars", "co_freevars", "co_name", "co_filename",
                  "co_firstlineno", "co_lnotab")
        for field in fields:
            row[field] = value(getattr(child, field, 0))
        row["instructions"] = [{"offset": ins.offset, "opcode": ins.opcode,
                                "opname": ins.opname, "arg": ins.arg,
                                "argval": value(ins.argval), "line": ins.line,
                                "is_jump_target": ins.is_jump_target}
                               for ins in portable.instructions(child)]
        rows.append(row)
    return rows


def invoke(executable, incoming):
    completed = subprocess.run([str(executable), "-I", str(ROOT / "tests" / "oracles" / "legacy_native.py")],
                               input=json.dumps(incoming, ensure_ascii=True), capture_output=True,
                               encoding="utf-8", errors="replace", timeout=180,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"))
    if completed.returncode:
        raise RuntimeError(completed.stderr)
    return json.loads(completed.stdout)


def requests(version, existing_corpus=False):
    minor = int(version.split(".")[1])
    incoming = [{"name": name, "source": source.lstrip(), "calls": calls}
                for name, (minimum, source, calls) in CASES.items() if minimum <= minor]
    if existing_corpus:
        from tests.cases import PROBES, FLOW_PROBES
        syntax_minimum = {'fstring': 6, 'cls': 6, 'walrus': 8, 'chainedassign': 8,
                          'continue_in_finally': 8}
        for prefix, cases in (('probe_', PROBES), ('flow_', FLOW_PROBES)):
            incoming.extend({'name': prefix + name, 'source': source, 'calls': [], 'strict_ast': False}
                            for name, source in cases.items() if syntax_minimum.get(name, 5) <= minor)
    return incoming


def check(version, interpreters, output, bytecode_only=False, existing_corpus=False):
    executable = interpreters / ("python-" + version) / "python.exe"
    if not executable.is_file():
        raise FileNotFoundError(str(executable))
    incoming = requests(version, existing_corpus)
    rows = invoke(executable, incoming)
    if output:
        output.mkdir(parents=True, exist_ok=True)
        (output / ("native_" + version + ".json")).write_text(json.dumps(rows, indent=2), encoding="utf-8")
    results, rebuilt = [], []
    for request, row in zip(incoming, rows):
        problems = []
        parsed = portable.parse_pyc(bytes.fromhex(row["pyc_hex"]))
        try:
            actual = portable_codes(parsed.code)
            if actual != row["code_objects"]:
                if len(actual) != len(row["code_objects"]):
                    problems.append("reader: code-object count differs")
                for actual_code, wanted_code in zip(actual, row["code_objects"]):
                    for field, expected in wanted_code.items():
                        if actual_code[field] != expected:
                            problems.append("reader: " + wanted_code["id"] + " " + field)
            if not bytecode_only:
                module = importlib.import_module("py" + version.replace(".", "") + "Decompiler")
                source = module.decompile(parsed.code)
                rebuilt.append(dict(request, rebuilt=source))
                if output:
                    (output / (version + "_" + row["name"] + ".py")).write_text(source, encoding="utf-8")
        except Exception as error:
            problems.append(type(error).__name__ + ": " + str(error))
        results.append({"name": row["name"], "problems": problems})
    if rebuilt:
        for row in invoke(executable, rebuilt):
            result = next(item for item in results if item["name"] == row["name"])
            result["problems"].extend(row["differences"])
            request = next(item for item in incoming if item['name'] == row['name'])
            if not row["ast_equal"] and request.get('strict_ast', True):
                result["problems"].append("AST differs")
            if row["behaviour"] != row["rebuilt_behaviour"]:
                result["problems"].append("behaviour differs")
    return {"version": version, "results": results}


def archive_fixtures(directory, reports, existing_corpus):
    """Freeze byte-for-byte native payloads and verified source; never overwrite."""
    versions = ('3.5', '3.6', '3.7', '3.8')
    filenames = ['legacy_py%s.json.zlib' % version.replace('.', '') for version in versions]
    for filename in filenames + ['legacy_manifest.json']:
        if (directory / filename).exists():
            raise FileExistsError('refusing to overwrite ' + str(directory / filename))
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {'format': 'zlib-compressed native oracle JSON',
                'note': 'Native compiled payloads are immutable fixtures, not schema simulations.',
                'comparator_sha256': hashlib.sha256((ROOT / 'tests' / 'equivalence.py').read_bytes()).hexdigest(),
                'files': []}
    for version, filename in zip(versions, filenames):
        rows = json.loads((reports / ('native_' + version + '.json')).read_text(encoding='utf-8'))
        inputs = {request['name']: request for request in requests(version, existing_corpus)}
        for row in rows:
            request = inputs[row['name']]
            row['source_sha256'] = hashlib.sha256(request['source'].encode('utf-8')).hexdigest()
            row['pyc_sha256'] = hashlib.sha256(bytes.fromhex(row['pyc_hex'])).hexdigest()
            row['strict_ast'] = request.get('strict_ast', True)
            row['expected_source'] = (reports / (version + '_' + row['name'] + '.py')).read_text(encoding='utf-8')
        data = zlib.compress(json.dumps(rows, ensure_ascii=True, separators=(',', ':')).encode('utf-8'), 9)
        (directory / filename).write_bytes(data)
        manifest['files'].append({'file': filename, 'version': version, 'patch': rows[0]['patch'],
                                  'sha256': hashlib.sha256(data).hexdigest(), 'pyc_count': len(rows),
                                  'strict_ast_count': sum(row['strict_ast'] for row in rows),
                                  'code_object_count': sum(len(row['code_objects']) for row in rows),
                                  'instruction_count': sum(len(code['instructions']) for row in rows for code in row['code_objects'])})
    (directory / 'legacy_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interpreters", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bytecode-only", action="store_true")
    parser.add_argument("--existing-corpus", action="store_true", help="also run the unchanged existing probes/flow rules")
    parser.add_argument("--archive", type=Path, help="freeze verified native fixtures into a NEW directory/files")
    args = parser.parse_args(argv)
    if args.archive and (args.output is None or args.bytecode_only):
        parser.error('--archive requires --output and full source verification')
    if not args.bytecode_only:
        # The existing engine imports this helper lazily. Initialise common
        # modules once before independent version jobs use them concurrently.
        importlib.import_module("py39Decompiler.condition_graph")
        for version in ("3.5", "3.6", "3.7", "3.8"):
            importlib.import_module("py" + version.replace(".", "") + "Decompiler")
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(check, version, args.interpreters, args.output, args.bytecode_only, args.existing_corpus)
                   for version in ("3.5", "3.6", "3.7", "3.8")]
        groups = [future.result() for future in futures]
    failed = total = 0
    for group in groups:
        for row in group["results"]:
            total += 1
            if row["problems"]:
                failed += 1
                print(group["version"], row["name"], "FAIL", row["problems"][:5])
        print(group["version"], "%d/%d" % (sum(not row["problems"] for row in group["results"]), len(group["results"])))
    if args.output:
        (args.output / "results.json").write_text(json.dumps(groups, indent=2), encoding="utf-8")
    print("%d/%d legacy cases passed (native reader + unchanged comparison rules)" % (total - failed, total))
    if args.archive and not failed:
        archive_fixtures(args.archive, args.output, args.existing_corpus)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
