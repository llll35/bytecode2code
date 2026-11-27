"""Unified entry point for the bytecode2code decompiler (new framework only).

No dependency on the archived `pyvers` / `bytecode2code` framework.
The version folders (`py35Decompiler` ... `py315Decompiler`) select source
reconstruction. Bytecode/header reading has one portable implementation.
"""

import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from decompiler_support.registry import (
    SOURCE_VERSIONS, PORTABLE_SOURCE_VERSIONS as _PORTABLE_SOURCE_VERSIONS,
    interpreter_path, package_name)


def _file_version(path):
    from pyc_to_bytecode import version_from_magic
    with open(path, 'rb') as handle:
        return version_from_magic(handle.read(4))

# ------------------------------------------------------------------
# selftest (new framework)
# ------------------------------------------------------------------

def _cmd_selftest(args):
    from tests import selftest
    # pass args through; selftest reads sys.argv
    sys.argv = [sys.argv[0]] + args
    return selftest.main()


def _cmd_demo(args):
    import tempfile
    sample = '\n'.join([
        'def add(a, b):',
        '    return a + b',
        '',
        'def classify(n):',
        '    if n > 100:',
        '        return "large"',
        '    elif n > 50:',
        '        return "medium"',
        '    return "small"',
    ])
    versions = SOURCE_VERSIONS
    print("=" * 64)
    print("BYTECODE2CODE CROSS VERSION DEMO (new framework)")
    print("=" * 64)
    results = []
    with tempfile.TemporaryDirectory(prefix="b2c_demo_") as folder:
        for version in versions:
            py = interpreter_path(_ROOT, version)
            if not os.path.isfile(py):
                print("  %s interpreter missing, skipped" % version)
                continue
            target = os.path.join(folder, version + ".pyc")
            # compile with embedded interpreter
            src_path = os.path.join(folder, version + ".py")
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(sample)
            subprocess.run(
                [py, "-c",
                 "import py_compile,sys; "
                 "py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)",
                 src_path, target],
                check=True,
            )
            if version in _PORTABLE_SOURCE_VERSIONS:
                import importlib
                from pyc_to_bytecode import load_pyc
                rebuilt = importlib.import_module(package_name(version)).decompile(load_pyc(target).code)
                print("  %s -> %d chars" % (version, len(rebuilt)))
                results.append((version, rebuilt))
                continue
            # Existing modern source back ends still use native code objects.
            script = (
                "import importlib,sys; "
                "root,path=sys.argv[1:]; sys.path.insert(0,root); "
                "v='%d.%d' % sys.version_info[:2]; "
                "p='py%sDecompiler' % v.replace('.',''); "
                "parser=importlib.import_module(p+'.pyc_parser'); "
                "code=parser.PyCParser.parse_file(path).code; "
                "print(importlib.import_module(p).decompile(code))"
            )
            completed = subprocess.run(
                [py, "-I", "-c", script, _ROOT, target],
                capture_output=True, text=True, encoding="utf-8",
                check=True,
            )
            rebuilt = completed.stdout
            print("  %s -> %d chars" % (version, len(rebuilt)))
            results.append((version, rebuilt))
    print()
    if results:
        version, rebuilt = results[-1]
        print("last sample (%s) source:" % version)
        print("-" * 64)
        print(rebuilt)
    return 0


# ------------------------------------------------------------------
# minimal CLI dispatcher
# ------------------------------------------------------------------

def _cmd_decompile(args):
    import importlib
    target = args[0] if args else None
    if not target or not os.path.isfile(target):
        print("usage: decompile <file.pyc>")
        return 2
    version = _file_version(target)
    if version not in SOURCE_VERSIONS:
        print("no source decompiler for Python %s; use bytecode/dis for reading" % version)
        return 1
    parser_folder = package_name(version) + ".pyc_parser"
    parsed = importlib.import_module(parser_folder).PyCParser.parse_file(target)
    folder = package_name(parsed.python_version)
    if not os.path.isdir(os.path.join(_ROOT, folder)):
        print("no decompiler folder for %s" % parsed.python_version)
        return 1
    mod = importlib.import_module(folder)
    result = mod.decompile(parsed.code)
    print(result)
    return 0


def _cmd_dis(args):
    target = args[0] if args else None
    if not target or not os.path.isfile(target):
        print("usage: dis <file.pyc>")
        return 2
    from pyc_to_bytecode import main as bytecode_main
    return bytecode_main(args)


def _cmd_compile(args):
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(prog="bytecode2code compile")
    parser.add_argument("source")
    parser.add_argument("--version", choices=SOURCE_VERSIONS, default="3.9")
    try:
        options = parser.parse_args(args)
    except SystemExit as error:
        return error.code
    source_path, ver = options.source, options.version
    if not os.path.isfile(source_path):
        print("usage: compile <file.py> [--version X.Y]")
        return 2
    out_path = str(Path(source_path).with_suffix(".pyc"))
    if (os.path.normcase(os.path.abspath(source_path)) == os.path.normcase(os.path.abspath(out_path))
            or os.path.exists(out_path) and os.path.samefile(source_path, out_path)):
        print("compile: output would overwrite the source file", file=sys.stderr)
        return 2
    interpreter = interpreter_path(_ROOT, ver)
    if not os.path.isfile(interpreter):
        print("interpreter for %s not found" % ver)
        print("  download it: python prepare.py  (or set PYTHON_ARCH=win32)")
        return 1
    script = (
        "import py_compile,sys\n"
        "try:\n"
        "    py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)\n"
        "except py_compile.PyCompileError as error:\n"
        "    sys.stderr.write(str(error) + '\\n')\n"
        "    sys.exit(1)\n"
    )
    completed = subprocess.run(
        [interpreter, "-c", script, source_path, out_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if completed.returncode:
        message = completed.stderr.strip() or completed.stdout.strip() or "compiler exited %d" % completed.returncode
        print("compile (Python %s): %s" % (ver, message), file=sys.stderr)
        return 1
    print("compiled %s -> %s (python %s)" % (source_path, out_path, ver))
    return 0


def _cmd_info(args):
    versions = SOURCE_VERSIONS
    for v in versions:
        folder = package_name(v)
        exists = os.path.isdir(os.path.join(_ROOT, folder))
        interp_path = interpreter_path(_ROOT, v)
        interp_exists = os.path.isfile(interp_path)
        print("%-6s folder=%-3s interpreter=%s" % (
            v, "yes" if exists else "no",
            "not needed" if v in _PORTABLE_SOURCE_VERSIONS else "yes" if interp_exists else "no"))
    return 0


def _cmd_header(args):
    target = args[0] if args else None
    if not target or not os.path.isfile(target):
        print("usage: header <file.pyc>")
        return 2
    from pyc_to_bytecode import load_pyc
    parsed = load_pyc(target)
    print("version:", parsed.python_version)
    print("magic:", hex(parsed.magic))
    print("timestamp:", parsed.timestamp)
    return 0


# ------------------------------------------------------------------
# dispatcher mapping
# ------------------------------------------------------------------

def _current_version():
    return "%d.%d" % sys.version_info[:2]


def _rerun_in_interpreter(version, argv):
    """Re-run ``main.py`` with *argv* under the embedded interpreter for *version*."""
    interpreter = interpreter_path(_ROOT, version)
    if not os.path.isfile(interpreter):
        print("no embedded interpreter for Python %s (running %s)"
              % (version, _current_version()))
        print("  download it: python prepare.py")
        return 1
    return subprocess.run([interpreter, os.path.join(_ROOT, "main.py")] + argv).returncode

ALIASES = {
    "d": "decompile",
    "skeleton": "decompile",
    "ir": "decompile",
    "code-info": "decompile",
    "infos": "decompile",
    "disassemble": "dis",
    "bytecode": "dis",
    "i": "info",
    "versions": "info",
}

COMMANDS = {
    "selftest": _cmd_selftest,
    "demo": _cmd_demo,
    "decompile": _cmd_decompile,
    "dis": _cmd_dis,
    "compile": _cmd_compile,
    "header": _cmd_header,
    "info": _cmd_info,
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python main.py <command> [options]")
        print("  decompile <file.pyc>    source (alias: d)")
        print("  dis <file.pyc>          portable disassembly (--json / --raw; aliases: disassemble, bytecode)")
        print("  compile <file.py> [--version X.Y]")
        print("  header <file.pyc>       .pyc header")
        print("  info                    source back ends and interpreters (aliases: i, versions)")
        print("  selftest                regression suite")
        print("  demo                    round-trip demo")
        return 2
    cmd = ALIASES.get(args[0], args[0])
    rest = args[1:]
    if cmd not in COMMANDS:
        print("unknown command:", cmd)
        return 2
    from pyc_to_bytecode import PycError
    try:
        # Only modern source reconstruction needs a matching interpreter.
        if cmd == "decompile" and rest and os.path.isfile(rest[0]):
            file_version = _file_version(rest[0])
            if (file_version in SOURCE_VERSIONS and file_version not in _PORTABLE_SOURCE_VERSIONS
                    and file_version != _current_version()):
                return _rerun_in_interpreter(file_version, args)
        return COMMANDS[cmd](rest)
    except (PycError, OSError) as error:
        print("bytecode2code: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
