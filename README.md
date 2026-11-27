# bytecode2code

Turn a CPython `.pyc` file back into source code.

```
python main.py decompile module.pyc
```

`bytecode2code` reads the bytecode of a compiled module and reconstructs the
Python that produced it. Source reconstruction supports CPython **3.5 through
3.15**. The 3.5–3.8 adapters share `decompiler_support/legacy.py` and the portable
reader; 3.9–3.15 retain their own source back ends.

## One entry point, version-aware source reconstruction

Native `marshal` cannot read foreign versions, but `pyc_to_bytecode.py` implements
the formats itself. The CLI picks the source back end from the magic number in
the header, so you never name the version:

```
python main.py decompile module.pyc     # routes on the file's version
```

For **3.5--3.8 source**, run ordinary Python **3.9+**: no matching interpreter
is needed. The four small version folders select a shared compatibility layer,
not four copied decompilers. Existing **3.9--3.15 source** back ends still use
native code objects and route mismatched files to `embed_python/`.
All **bytecode/header** commands are portable, as described below.

### One-file, target-independent bytecode reader

`pyc_to_bytecode.py` is a standalone pure-Python `.pyc` parser and disassembler.
Copy that **one file** anywhere and run it with Python 3.8+; it does not import
`marshal`, `dis`, `opcode`, `xdis`, the version-specific back ends, or launch
another interpreter. Version-specific opcode facts are embedded data, while
the header/marshal/instruction decoding implementation is shared.

```
python pyc_to_bytecode.py module.pyc
python pyc_to_bytecode.py module.pyc --json
python pyc_to_bytecode.py module.pyc --show-caches
python pyc_to_bytecode.py module.pyc --raw -o module.bytecode
python pyc_to_bytecode.py --versions
```

It supports the known CPython **2.7 and 3.0–3.15** release formats, including
8/12/16-byte headers, shared marshal references, nested code objects, the
3.11+ localsplus/exception tables, PEP 657 locations, inline caches, extended
operands, 3.14 slices and 3.15 marshal-v6 `frozendict`. JSON includes all nested
code objects; `--raw` extracts only the main module's `co_code` bytes.

Unknown/future/development magic numbers and non-CPython formats are rejected,
not guessed. This reads bytecode and metadata, **not source reconstruction**;
its `CodeInfo` objects are data, not executable native `types.CodeType` objects.
Immutable-only self-cycles are explicitly rejected; cycles through mutable
containers are supported. File, object, reference, integer and nesting limits
protect malformed input.

The reader is independent of the rest of this repository. `main.py dis`,
`disassemble`, `bytecode` and `header` now also use this same single reader:

```
python pyc_to_bytecode.py module315.pyc --json   # from any Python 3.8+
python main.py bytecode module315.pyc --json
python main.py header module38.pyc
```

The Python API returns plain data, including nested `CodeInfo` constants:

```python
from pyc_to_bytecode import load_pyc, instructions

pyc = load_pyc("module.pyc")
for instruction in instructions(pyc.code):
    print(instruction.offset, instruction.opname, instruction.argval)
```

### Getting the interpreters

`embed_python/` is **not** tracked in git. Each of the seven interpreters is a
minimal embeddable distribution: `python.exe`, `python3.dll`, `pythonXY.dll`,
the stdlib `pythonXY.zip`, the `._pth` file, the two `vcruntime` DLLs, and
`select.pyd` / `_socket.pyd` / `_overlapped.pyd` for `asyncio` -- 10 files,
about 7 MB (3.9) to 13 MB (3.15). Everything else in the official archive
(`Lib/`, `Scripts/`, pip, unused `.pyd` extensions, `pythonw.exe`) can be
deleted; the decompiler and the test gate do not use it.
The runner looks for `embed_python/python-X.Y/python.exe`; populate it by
downloading the official embeddable builds from
<https://www.python.org/downloads/windows/> (3.9 - 3.15) and extracting each
into a folder named after its version:

```
embed_python/
  python-3.9/python.exe
  python-3.10/python.exe
  ...
```

`compile`, `demo`, modern version-routed source reconstruction and the native
cross-version gate use them. The portable reader and 3.5--3.8 source back end
need none of them. The checked-in legacy regression fixtures also run without
historical interpreters. Optional development oracles are kept under
`embed_python/legacy_test_oracles/` on **D:**, not the system temporary drive.
`python main.py info` reports whether each decompiler back end and interpreter
is present.

## Commands

Reading a `.pyc` (the version is detected from the file header):

| Command | Output |
|---------|--------|
| `decompile <file.pyc>` (alias `d`) | source code |
| `dis <file.pyc>` (aliases `disassemble`, `bytecode`) | portable disassembly; `--json` / `--raw` |
| `header <file.pyc>` | target-independent `.pyc` header |

`skeleton`, `ir`, `code-info` and `infos` are compatibility aliases of
`decompile`: they return source, not JSON. Use `bytecode --json` for instructions.

Producing a `.pyc`:

| Command | Output |
|---------|--------|
| `compile <file.py> [--version X.Y]` | a `.pyc` built by a chosen interpreter |

The compiler changes only the file's suffix, never its parent directory.
Extensionless source gets a separate `.pyc`; an output alias of the source is
rejected. Missing/unknown versions are usage errors, and compiler failures
return exit status 1 without a parent-process traceback.

Project itself:

| Command | Purpose |
|---------|---------|
| `versions`, `info` | back ends and interpreters available per version |
| `selftest` | the cross-version regression suite |
| `demo` | compile a sample with every interpreter and read each one back |

## Layout

```
main.py                 the CLI: routes a .pyc to the back end for its version
pyc_to_bytecode.py       one-file portable marshal/bytecode reader (2.7, 3.0–3.15)
decompiler_support/
  registry.py           source-version, package-name and interpreter-path registry
  legacy.py             one shared 3.5–3.8 source compatibility layer
legacy_decompiler.py    compatibility imports only (not a second implementation)
py35Decompiler/         thin version adapters; no duplicate marshal readers
py36Decompiler/
py37Decompiler/
py38Decompiler/
reader_traps.py         standalone reader stress driver
nightmare.py            source reconstruction stress driver; includes known differences
tripwire.py, ambush.py  modern pattern and control-flow stress drivers
handoff.py              sync/async context-manager binding and suppression stress driver
minefield.py, switchback.py, faultline.py  legacy source reconstruction stress drivers

py39Decompiler/         the 3.9 back end, and the shape every other one targets
  pyc_parser.py         .pyc header decoding, magic -> version, marshal read
  disassembler.py       instruction decoding, EXTENDED_ARG merging
  decompiler.py         bytecode -> AST -> source (the block-stack reader)
  cfg_flow.py           CFG, dominator tree, exception regions
  errors.py             the exception hierarchy

py310Decompiler/        3.9 reader + decomp_compat.py, which restores the
                        control-flow shapes 3.10's peephole pass moves
py311Decompiler/        3.9 reader + decomp311.py, which back-translates the
py312Decompiler/        zero-cost exception table into a synthetic 3.9
py313Decompiler/        block-stack stream (SETUP_FINALLY / POP_BLOCK /
py314Decompiler/        POP_EXCEPT / RERAISE) before the reader ever runs
py315Decompiler/

tests/
  run.py                native round trips, control-flow probes and portable suite
  selftest.py           lightweight suite driven by main.py
  cases.py              common round-trip samples and probes
  equivalence.py        shared bytecode comparison rules
  test_*.py             focused reader, CLI and source reconstruction regressions
  samples/              tracked native fixtures and checksum manifests
  oracles/              optional generators and reference checks on native interpreters
  repro/                one-off reproduction inputs

embed_python/           the seven CPython interpreters (not tracked)
old/                    superseded frameworks, kept for reference
```

Each existing **3.9--3.15** `pyNNDecompiler/` is self-contained on purpose: it imports nothing from
its siblings, so a version can be fixed without disturbing the others. The
cost is that `decompiler.py` exists seven times, and a reader fix has to be
ported **by anchor** to each copy -- never by copying a whole file over another,
because the per-version copies differ in line endings and in which methods they
override.

The new 3.5--3.8 folders are deliberately different: they share the old-protocol
adapter and the 3.9 AST engine. All new marshal/opcode decoding remains in the
one standalone file.

The 3.10–3.15 back ends also have their own `pattern_match.py`. It reads pattern
dispatch before the ordinary expression reader consumes the subject copies,
unpacking and failure cleanup.

## How the reconstruction works

The decompiler simulates the stack effect of every instruction and folds the
resulting expressions and statements into an AST, which it then prints. Three
things make that hard, and each has its own module:

* **Operand decoding** -- the portable reader uses embedded opcode/cache/operand
  facts for the target version. Existing modern native `disassembler.py` trusts `dis` for the running
  interpreter, because the encoding is not stable across releases (3.11 packs a
  flag into `LOAD_GLOBAL`'s oparg, 3.12 adds the same for `LOAD_ATTR`, and 3.11+
  resolves locals through `co_localsplusnames`).
* **Version differences** -- 3.9 marks blocks with a runtime block stack, which
  makes a `try`/`except`/`finally` readable as a range plus a handler address.
  3.11 replaced that with `co_exceptiontable`, so `decomp311.py` rewrites the
  table back into the 3.9 stream, keeping the original byte offsets so jump
  targets stay valid. `decomp_compat.py` does the same job for the shapes 3.10
  moved.
* **State isolation** -- each code object is decompiled with fresh
  reconstruction state, so a nested function does not inherit the enclosing
  scope's bookkeeping.

`cfg_flow.py` is the parallel attempt at the same problem: it answers block
boundaries from a real CFG and dominator tree instead of a forward scan, and
`tests/test_cfg.py` checks it. The recurring control-flow defects this project
has collected are all boundary questions -- a `POP_BLOCK` belonging to an
enclosing `with`, a back edge that is also a `continue`, a `finally` handler
that is really a bare `except`. `bugs.md` records each one with its root cause.

## Running the tests

```powershell
python -m tests.run --portable-only     # ordinary CPython 3.9+; no embedded runtimes
python -m tests.run                     # also run the installed 3.9–3.15 back ends
python main.py selftest                 # lightweight smoke checks
```

The modern part of `tests/run.py` reads `.pyc` samples, and native `marshal` has no cross-version
compatibility, so it groups the samples by the version in their header and runs
each group under the matching interpreter in `embed_python/`. The source-only
probes are round-tripped at every version, since they are the only corpus that
reaches each back end.

The embedded distributions do not put the working directory on `sys.path`, so
use `embed_python/python-3.9/python.exe tests/run.py` rather than `-m` with an
embedded build. Add `-v` to either entry point for detailed test names and diffs.

The report includes **ROUND-TRIP** checks, **CONTROL FLOW** block-boundary
probes, and combined control-flow checks for Python 3.11–3.13. The combined
suite compares structure and observable behavior across 81 scenarios and is
run under each target interpreter. A separate crash regression checks
`tests/repro/crash_stack.py` and related boundary cases on all seven versions,
including AST fidelity, round-trips, exceptions, and evaluation order. Run it
alone with `embed_python/python-X.Y/python.exe tests/test_crash_regression.py`.
Results and known limitations are tracked
in `bugs.md`.

`python nightmare.py` runs the stricter stress sample, including source AST
fidelity. It currently passes 82/94 checks; the remaining 12 are source-shape
ambiguities or unreachable suites removed by the compiler, not code-object
comparison failures. Its comparison rules are unchanged. Focused regressions
run separately with `embed_python/python-X.Y/python.exe tests/test_nightmare_regression.py`.

`python tripwire.py` runs a separate adversarial sample against all seven
embedded interpreters. It checks nested sequence/class/mapping patterns, mixed
and multiline guards, subject evaluation, and loop exits through `finally`.
Every case must preserve its AST, code objects, return/exception outcome and
side-effect order. It passes **98/98** applicable checks and **2309** behavioral
scenarios; Python 3.9 explicitly skips `match` and runs the two syntax-independent
controls. For a focused run or a complete JSON report:

```
python tripwire.py --version 3.14 --case mapping_nested --verbose
python tripwire.py --json tripwire-results.json
embed_python/python-3.14/python.exe tests/test_tripwire_regression.py
```

`python ambush.py` exercises ordinary mixed Boolean `if`/`while` conditions,
including changing truth values, exceptions, `break`/`else` and `finally`.
It passes **70/70** strict round trips and **2604** behavioral scenarios on
3.9–3.15. Each back end has a self-contained `condition_graph.py` for these
mixed tests; flat chains and value expressions retain their existing readers.

```
python ambush.py --version 3.12 --verbose
python ambush.py --json ambush-results.json
embed_python/python-3.14/python.exe tests/test_ambush_regression.py
```

`python handoff.py` exercises tuple and starred targets in `with` and `async with`
on CPython 3.9–3.15, including unpacking errors that the manager suppresses.
It checks the AST, recompiled instructions and ordered behavior (35 cases,
945 observations). The native gate in `tests/run.py` reports these cases in a
separate **WITH BINDINGS** section. To focus on one case or run the whole group
on a single interpreter:

```powershell
python handoff.py --version 3.12 --case nested_star -v
embed_python/python-3.12/python.exe tests/test_with_binding_regression.py
```

The original failing files from `D:\build\test-pyc` are archived byte-for-byte
under `tests/samples/comparison_*.pyc`, with checksums in
`tests/samples/comparison_manifest.json`. Run their structure and observable
behavior regressions with the matching interpreter:

```
embed_python/python-3.9/python.exe tests/test_comparison_regression.py
embed_python/python-3.12/python.exe tests/test_comparison_regression.py
embed_python/python-3.14/python.exe tests/test_comparison_regression.py
embed_python/python-3.15/python.exe tests/test_comparison_regression.py
```

All 12 small files in that comparison batch now pass strict AST/code-object
checks. `argparse.pyc` is a separate benchmark: its output still has known
code-object differences and is not counted as a successful reconstruction.

### Portable reader and legacy regression fixtures

The portable suite covers all 17 supported format layouts, standalone
operation, invalid or oversized input, and CLI file safety. For CPython 2.7
and 3.0–3.4 it checks format layouts rather than executing those compilers.
It also replays 273 native 3.5–3.8 `.pyc` artifacts and additional stress fixtures
from checksum-locked archives in `tests/samples/`. Replay uses the host only;
the historical compilers are needed only for regenerating or checking the
native reference results.

To compare against native 3.5–3.8 compilers (development only), put them under
`embed_python/legacy_test_oracles/python-X.Y/` or pass another interpreter root:

```powershell
python -m tests.oracles.verify_legacy --interpreters embed_python/legacy_test_oracles --existing-corpus
```

| Driver | What it checks | Replay without the old compilers |
|---|---|---|
| `python minefield.py --round 1` | Mapping expansion and short-circuit `while` conditions (rounds 1–2) | `python -m unittest tests.test_minefield` |
| `python switchback.py --round 2` | Async iteration and augmented stores (rounds 1–2) | `python -m unittest tests.test_switchback` |
| `python faultline.py --round 5` | Unpacking, `yield`, imports, class decorators, conditional iterables and `del` (rounds 1–6) | `python -m unittest tests.test_faultline` |

Omit `--round` to run all rounds in a driver. The original `legacy_decompiler`
imports and `python -m tests.verify_legacy_native` remain compatibility entry
points. See `bugs.md` for detailed before/after results and known differences.

## Limitations

Recovering source from bytecode is a best-effort reconstruction. The following
are known to be imperfect; each is covered by a test or an allow-list in
`tests/selftest.py`:

* **Round-trip coverage.** The current corpus passes 263/263 round-trip checks;
  source fidelity can still differ for some samples, as listed in `bugs.md`.
* **Stringified annotations.** `from __future__ import annotations` stores
  annotations as source text, which is recovered by re-parsing.
* **Unreachable code.** Statements the compiler proved dead are not in the
  `.pyc`, so they cannot be recovered.

## License

MIT.
