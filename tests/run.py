"""Run native 3.9--3.15 and portable/legacy checks, or just --portable-only.

The modern back ends use native code objects, so their corpus fans out to
matching interpreters and returns one combined report. The portable reader,
CLI and archived legacy regressions run on the host without target interpreters.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import cases
from tests.equivalence import version_of
from decompiler_support.registry import NATIVE_SOURCE_VERSIONS as SUPPORTED_VERSIONS, interpreter_path

PORTABLE_TEST_MODULES = (
    "tests.test_portable_bytecode",
    "tests.test_reader_traps_regression",
    "tests.test_legacy_decompiler",
    "tests.test_project_cli",
    "tests.test_reader_graph",
    "tests.test_legacy_spreads",
    "tests.test_minefield",
    "tests.test_switchback",
    "tests.test_faultline",
)

#: Set in a child process: the bytecode version whose samples it owns.
GROUP_ENV = "BYTECODE2CODE_TESTS_GROUP"
#: Set in a child process: the file it writes its JSON payload to.
OUT_ENV = "BYTECODE2CODE_TESTS_OUT"


def _running_version() -> str:
    return "%d.%d" % sys.version_info[:2]


def _sample_versions() -> dict:
    """Sample name -> the bytecode version needed to read its ``.pyc``."""
    versions = {}
    for name, pyc_name in cases.FILE_SAMPLES.items():
        path = os.path.join(cases.SAMPLES, pyc_name)
        if not os.path.exists(path):
            continue
        found = version_of(path)
        if found:
            versions[name] = found
    return versions


def _interpreter_for(version: str):
    """Path to the embedded interpreter for *version*, or ``None``."""
    path = interpreter_path(cases.ROOT, version)
    return path if os.path.isfile(path) else None


def _roundtrip_results(version: str):
    """Run *version*'s native checks on its matching interpreter."""
    from tests import test_roundtrip
    from tests.test_modern_control_flow import run as run_modern_flow
    from tests.test_crash_regression import run as run_crash_checks
    from tests.test_with_binding_regression import run as run_with_bindings

    names = [name for name, needed in _sample_versions().items()
             if needed == version]
    return (test_roundtrip.run_file_samples(names)
            + test_roundtrip.run_probes()
            + test_roundtrip.run_flow_probes()
            + run_modern_flow()
            + run_crash_checks()
            + run_with_bindings())


def _run_group(version: str) -> int:
    """Child entry point for a modern interpreter."""
    results = _roundtrip_results(version)
    with open(os.environ[OUT_ENV], "w", encoding="utf-8") as handle:
        json.dump([result._asdict() for result in results], handle)
    return 0


#: Results for a probe whose name starts with this prefix are reported in their
#: own section, so adding control-flow cases never moves the headline figure.
FLOW_PREFIX = "flow_"
NATIVE_CHECK_SECTIONS = (
    ("modern_", "COMBINED CONTROL FLOW  (3.11--3.13 structure, regions, behaviour)"),
    ("crash_", "CRASH REGRESSION  (3.9--3.15 stack, cleanup, short-circuit evaluation)"),
    ("with_binding_", "WITH BINDINGS  (3.9--3.15 unpacking and exception suppression)"),
)
DETAILED_PREFIXES = (FLOW_PREFIX,) + tuple(prefix for prefix, _ in NATIVE_CHECK_SECTIONS)


def _collect(version: str, workdir: str, index: int):
    """Round-trip results for *version*, in this process when possible."""
    from tests import test_roundtrip

    if version == _running_version():
        return _roundtrip_results(version)

    interpreter = _interpreter_for(version)
    if interpreter is None:
        sys.stderr.write(
            "no embedded Python %s: skipping its samples\n" % version
        )
        return []

    out_path = os.path.join(workdir, "group_%d.json" % index)
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py")
    env = dict(os.environ, **{GROUP_ENV: version, OUT_ENV: out_path})
    completed = subprocess.run([interpreter, script], env=env,
                               capture_output=True, text=True)
    if completed.returncode != 0:
        sys.stderr.write(
            "Python %s round-trip failed (exit %d)\n%s%s"
            % (version, completed.returncode,
               completed.stdout, completed.stderr)
        )
        return [test_roundtrip.Result('interpreter_worker', False,
                                      ['exit %d: %s%s' % (completed.returncode, completed.stdout, completed.stderr)])]
    with open(out_path, encoding="utf-8") as handle:
        return [test_roundtrip.Result(**item) for item in json.load(handle)]


def _report_results(collected, *, verbose: bool, prefix: str = "", exclude=(), width=38):
    """Print one native result family and return its (passed, total) count."""
    passed = total = 0
    for version, results in collected:
        rows = [row for row in results
                if row.name.startswith(prefix) and not row.name.startswith(exclude)]
        if not rows:
            continue
        print("\n-- Python %s --" % version)
        for row in rows:
            total += 1
            passed += bool(row.ok)
            print("  %-*s %s" % (width, row.name, "OK" if row.ok else "DIFF"))
            if not row.ok:
                shown = row.diffs if verbose else row.diffs[:2]
                for diff in shown:
                    print("      " + diff)
                if len(row.diffs) > len(shown):
                    print("      ... %d more" % (len(row.diffs) - len(shown)))
    return passed, total


def _run_portable_suite(verbose: bool) -> int:
    import unittest

    print("=" * 60)
    print("PORTABLE READER / LEGACY 3.5--3.8 (no target interpreters)")
    print("=" * 60)
    suite = unittest.defaultTestLoader.loadTestsFromNames(PORTABLE_TEST_MODULES)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2 if verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


def main(argv=None) -> int:
    group = os.environ.get(GROUP_ENV)
    if group:
        return _run_group(group)

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verbose", "-v", action="store_true", help="show every diff and test name")
    parser.add_argument("--portable-only", action="store_true", help="skip native interpreter fan-out")
    args = parser.parse_args(argv)
    if args.portable_only:
        return _run_portable_suite(args.verbose)

    from tests import test_ast

    versions = _sample_versions()
    ordered = [v for v in SUPPORTED_VERSIONS if _interpreter_for(v)]
    for version in versions.values():
        if version not in ordered:
            sys.stderr.write(
                "no embedded Python %s: skipping %s samples\n"
                % (version, version))

    print("=" * 60)
    print("ROUND-TRIP  (decompile -> recompile -> compare code objects)")
    print("=" * 60)

    collected = []
    with tempfile.TemporaryDirectory() as workdir:
        for index, version in enumerate(ordered):
            collected.append((version, _collect(version, workdir, index)))

    ok, total = _report_results(collected, exclude=DETAILED_PREFIXES, verbose=args.verbose, width=24)
    print("\n%d/%d identical" % (ok, total))

    print()
    print("=" * 60)
    print("CONTROL FLOW  (block-boundary corpus, the reconstruction gate)")
    print("=" * 60)
    flow_ok, flow_total = _report_results(collected, prefix=FLOW_PREFIX, verbose=args.verbose, width=24)
    print("\n%d/%d identical" % (flow_ok, flow_total))
    failed = (total - ok) + (flow_total - flow_ok)

    for prefix, title in NATIVE_CHECK_SECTIONS:
        print()
        print("=" * 60)
        print(title)
        print("=" * 60)
        if prefix == "modern_":
            from tests.control_flow_cases import INPUTS, SOURCES
            print("%d scenarios, %d inputs each, compiled independently per target version"
                  % (len(SOURCES), len(INPUTS)))
        ok, total = _report_results(collected, prefix=prefix, verbose=args.verbose)
        print("\n%d/%d checks passed" % (ok, total))
        failed += total - ok

    print()
    print("=" * 60)
    print("SOURCE FIDELITY  (AST diff against the original .py, comments ignored)")
    print("=" * 60)
    for item in test_ast.run():
        if item.note:
            print("  %-24s skipped: %s" % (item.name, item.note))
        elif not item.diff:
            print("  %-24s structurally identical" % item.name)
        else:
            print("  %-24s %d differing lines" % (item.name, len(item.diff)))
            if args.verbose:
                for line in item.diff:
                    print("      " + line)

    print()
    failed += _run_portable_suite(args.verbose)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
