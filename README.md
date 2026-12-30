# mlog-py: Python-to-Mindustry Logic (mlog) Compiler & Decompiler

[![PyPI - Version](https://img.shields.io/pypi/v/mlog-py)](https://pypi.org/project/mlog-py/)
[![CI](https://github.com/annguyen2k8/mlog-py/actions/workflows/ci.yml/badge.svg)](https://github.com/annguyen2k8/mlog-py/actions/workflows/ci.yml)
[![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/annguyen2k8/mlog-py/publish.yml)](https://github.com/annguyen2k8/mlog-py/actions/workflows/publish.yml)
[![PyPI - License](https://img.shields.io/pypi/l/mlog-py)](https://github.com/annguyen2k8/mlog-py/blob/main/LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/annguyen2k8/mlog-py)](https://github.com/annguyen2k8/mlog-py/stargazers)

[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/mlog-py)](https://pypi.org/project/mlog-py/)
[![PyPI - Status](https://img.shields.io/pypi/status/mlog-py)](https://pypi.org/project/mlog-py/)
[![GitHub Last Commit](https://img.shields.io/github/last-commit/annguyen2k8/mlog-py/main)](https://github.com/annguyen2k8/mlog-py/commits/main)

A robust, verified compiler and decompiler suite connecting a strongly-typed subset of Python with vanilla Mindustry Logic (mlog).

---

## What is mlog-py?

In the strategy game **Mindustry**, logic processors execute low-level assembly-like instructions (`.mlog`) to automate factories, defense units, and reactors. Writing logic by hand in the in-game editor is tedious and prone to errors.

`mlog-py` bridges Python and Mindustry Logic in both directions:

- **Compile (Python DSL → MLog)**: Write loops, conditionals, expressions, and hardware controls in Python; compile directly to vanilla `.mlog` instructions ready to paste into any processor.
- **Decompile (MLog → Python DSL)**: Reverse-engineer existing in-game logic into clean, readable Python code with structured `if`/`while` blocks, math expressions, and functions.
- **Round-Trip Verification**: Decompiled Python code recompiles cleanly into valid, functionally identical MLog bytecode.
- **Strong Typing & IDE Stubs**: Full autocomplete, signature help, and inline documentation in VS Code and Pylance via `mlog.pyi`.

---

## Quick Start

### Installation

**Requirements**: Python >=3.11 (supported and runtime-tested across Python 3.11–3.14 via [`.github/workflows/ci.yml`](.github/workflows/ci.yml); Python 3.9 and 3.10 support was dropped after Milestone B9; Python 3.15 is deferred/unsupported pending full toolchain and build-backend verification; local Termux runtime verification uses Python 3.14.10).

From PyPI:

```bash
pip install mlog-py
```

From GitHub:

```bash
pip install git+https://github.com/annguyen2k8/mlog-py.git
```

From source:

```bash
git clone https://github.com/annguyen2k8/mlog-py.git
cd mlog-py
pip install .
```

### 1. Compile Python to MLog

Use the `mlog compile` CLI (or `mlog-py compile` / `python -m mlog compile`):

```bash
# Compile to stdout (auto-copies to clipboard by default)
mlog compile input.py

# Compile and save to file
mlog compile input.py -o output.mlog

# Shorthand (defaults to compile command)
mlog input.py -o output.mlog
```

**Common Compiler Flags**:
- `-o, --output <file>`: Save compiled bytecode to a file instead of stdout.
- `-O, --optimize`: Enable opt-in IR peephole, unreachable-code elimination, and CFG optimization passes (disabled by default; `optimize=False` preserves unoptimized IR lowering).
- `--stats`: Print Mindustry resource usage statistics (`instructions / 1000`, `jumps / 500`, variables/temps, and `-O` savings) to `stderr`.
- `--show-source`: Render source context lines with a caret (`^`) pointer on `CompileError` (default error format stays compact).
- `--watch` / `--watch-interval <sec>`: Watch an input `.py` file and automatically recompile on changes (stdlib-only, zero external dependencies).
- `--no-fold-constants`: Disable compile-time constant folding.
- `--no-validate`: Skip mlog syntax validation.
- `--mindustry`: Validate generated mlog using Mindustry's actual engine (requires Java).
- `--no-clipboard`: Disable automatic copying of compiled MLog to clipboard (auto-copy is enabled by default; overridable via `MLOG_NO_CLIPBOARD=1`).
- `--comments-to-print`: Convert Python `# comments` into runtime Mindustry `print` instructions.
- `-D, --define KEY=VAL`: Inject compile-time constants for constant folding, `static_assert()`, and dead-branch pruning (repeatable).
- `--msch <path>`: Also export compiled bytecode as a Mindustry `.msch` schematic file (or `-` to print clipboard-ready Base64 to stdout), with `--processor {micro,logic,hyper,world}` and `--schematic-name`.
- `--no-functions`: Reject `def` function definitions and `return` statements (functions are allowed by default).
- `--debug`: Print IR instructions, source locations, and resolved label addresses.

Or via Python API (`optimize=False` is the default; pass `optimize=True` to opt in to conservative IR optimization passes):

```python
from mlog import compile_py

result = compile_py("set(x, 10)\nwait(1.0)\n")
print(result.mlog)

# Opt-in IR optimizer (peephole, jump threading, fallthrough elimination, temp reuse)
opt_result = compile_py("x = 1 + 2\nif x > 1:\n    print(x)\n", optimize=True)
print(opt_result.mlog)
```

### 2. Decompile MLog to Python DSL

Use the `mlog decompile` CLI (or `mlog-py decompile` / `python -m mlog decompile`):

```bash
# Decompile from file (prints to stdout, or use -o to save)
mlog decompile input.mlog -o output.py

# Stream / piped input from stdin
cat input.mlog | mlog decompile
mlog decompile - < input.mlog

# Interactive paste in terminal (finish with Ctrl+D or type 'EOF' on an empty line)
mlog decompile
```

**Common Decompiler Flags**:
- `-o, --output <file>`: Output Python file path (`.py`). Prints to stdout if omitted (or prompts interactively in paste mode).
- `--debug`: Include instruction provenance comments (`# mlog[<addr>]`).
- `--content-aware`: Resolve recognized content tokens to `mlog.content` references (opt-in; off by default).
- **Dataflow Simplification** *(built-in)*: Expression inlining, constant folding, and alias elimination are performed automatically by default.

Or via Python API:

```python
from mlog import decompile, decompile_with_source_map

mlog_code = """
sensor heat reactor1 @heat
jump 4 lessThanEq heat 0.5
control enabled reactor1 0 0 0 0
jump 5 always 0 0
control enabled reactor1 1 0 0 0
wait 0.5
"""

# Decompile to structured Python DSL
py_code = decompile(mlog_code)
print(py_code)

# Decompile with debug comments showing bytecode provenance addresses
debug_code = decompile(mlog_code, debug=True)
print(debug_code)
```

---

## Example: Reactor Safety Controller

A complete round-trip example protecting a Thorium reactor from overheating:

### 1. Python Source (`examples/compiler/reactor_safety.py`)

```python
from mlog import sensor, control, wait, SensorProperty

heat = sensor("reactor1", SensorProperty.HEAT)

if heat > 0.5:
    control.enabled("reactor1", 0)
else:
    control.enabled("reactor1", 1)

wait(0.5)
```

### 2. Compile to MLog

```bash
mlog-py compile examples/compiler/reactor_safety.py
```

Resulting MLog bytecode (`examples/compiler/reactor_safety.mlog`):

```text
sensor heat reactor1 @heat
jump 4 lessThanEq heat 0.5
control enabled reactor1 0 0 0 0
jump 5 always 0 0
control enabled reactor1 1 0 0 0
wait 0.5
```

### 3. Decompile Back to Python DSL

```bash
mlog-py decompile examples/compiler/reactor_safety.mlog
```

Resulting decompiled Python DSL (`examples/decompiler/reactor_safety.py`):

```python
from mlog import control, sensor, wait

heat = sensor("reactor1", '@heat')
if heat > 0.5:
    control.enabled("reactor1", 0)
else:
    control.enabled("reactor1", 1)
wait(0.5)
```

> [!NOTE]
> Decompilation recovers a **semantically equivalent** structured program rather than an exact character-for-character reconstruction of the original source. For instance, the decompiler automatically discovers minimal imports and recovers idiomatic method aliases such as `control.enabled(...)`.

### 4. Load into Mindustry

1. Copy the compiled `.mlog` content to your clipboard.
2. In Mindustry, build a logic processor (Micro, Logic, or Hyper Processor) and link it to the reactor (`reactor1`).
3. Click the processor, choose **Edit**, then select **Import from clipboard**.

---

## Example Catalog

Explore complete paired examples in [`examples/`](examples/README.md):

- **Arithmetic & Bitwise**: [`arithmetic.py`](examples/compiler/arithmetic.py), [`bitwise.py`](examples/compiler/bitwise.py), [`min_max.py`](examples/compiler/min_max.py)
- **Control Flow**: [`for_loop.py`](examples/compiler/for_loop.py), [`while_loop.py`](examples/compiler/while_loop.py), [`conditionals.py`](examples/compiler/conditionals.py), [`nested_loops.py`](examples/compiler/nested_loops.py)
- **Hardware Interaction & Arrays**: [`reactor_safety.py`](examples/compiler/reactor_safety.py), [`display_graphics.py`](examples/compiler/display_graphics.py), [`print_message.py`](examples/compiler/print_message.py), [`memory_cell.py`](examples/compiler/memory_cell.py), [`array_memory.py`](examples/compiler/array_memory.py) (legacy cell/bank array), [`beta_local_array.py`](examples/compiler/beta_local_array.py) (register array), [`beta_block_array.py`](examples/compiler/beta_block_array.py) (hardware block array)
- **Unit Operations (Canonical Unit APIs)**: [`unit_operations.py`](examples/compiler/unit_operations.py)
- **Interactive Demos**: [`roundtrip_demo.py`](examples/compiler/roundtrip_demo.py), [`roundtrip_verify.py`](examples/decompiler/roundtrip_verify.py)

---

## Key Features

- **Structured Control Flow**: Full support for `for` loops with `range(...)`, `while`, `break`, `continue`, `if`, `elif`, and `else` with automatic label and instruction address resolution.
- **Arithmetic, Bitwise & Math**: Full expression support (`+`, `-`, `*`, `/`, `//`, `%`, bitwise `&`, `|`, `^`, `~`, `<<`, `>>`, built-in `min` and `max`) lowered with deterministic temporary variable management and strict 64-bit integer hardening.
- **Compile-Time Constant Folding**: Recursively folds pure constant expressions (`+`, `-`, `*`, `/`, `//`, `%`, `**`, `&`, `|`, `^`, `<<`, `>>`, comparisons, boolean logic, and string concatenation) at compile time while preserving Mindustry IEEE-754 runtime semantics, eliminating runtime temporaries, and statically resolving `Array` allocation sizes and subscript bounds checks.
- **Conditional Selection & Python Ternary**: Pure ternary expressions (`a if cond else b`) lower directly to the Mindustry `select dest op comp0 comp1 a b` opcode (zero jumps). Expressions with side effects, division, or memory access safely fall back to short-circuiting jump ladders. Full intrinsic `select()` supports 3, 4, 5, and 6-argument conventions.
- **Color Operations (`packcolor`, `unpackcolor`)**: Pack 4 RGBA channels in `[0, 1]` into a 64-bit double color (`packcolor(r, g, b, a)` with full expression nesting), and unpack double colors into 4 destination variables (`unpackcolor(r, g, b, a, color)` or the equivalent tuple form `r, g, b, a = unpackcolor(color)`).
- **Character Output, Print Formatting & f-Strings**: Low-level character/emoji output via `printchar(val)`, print buffer placeholder substitution via `format(val)`, and native Python f-strings (`f"..."`) automatically compiled into optimized template print and format sequences with strict evaluation order preservation.
- **Processor Execution Rate (`setrate`)**: Direct configuration of processor instructions per tick (IPT) via `setrate(ipt)`.
- **Hardware-Honest Typed Arrays (`LocalArray`, `BlockArray`, `Array`)**: Zero-overhead register arrays (`LocalArray[T](size)`) and hardware memory-block arrays (`BlockArray[T](block, size)` / unified `Array`), supporting scalar types (`int`, `float`, `bool`, `str`, `Any`) and 10 first-class Mindustry element types (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) with automatic 0-based `logic_id` encode/decode on `BlockArray` and full `mlog.beta` alias compatibility.
- **Zero-Overhead DSL Ergonomics**: `enum.IntEnum` & `enum.IntFlag` (with powers-of-two `auto()`), read-only compile-time constant tuples with unrolled `for x in T:` loops, native `abs()` and `math.*` (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log`, `log10`), `-D KEY=VAL` compile-time defines with dead-branch pruning, and zero-cost `static_assert(cond[, msg])`.
- **Ecosystem CLI (`check`, `run`, `schematic`)**: Unified `mlog check` (compilation + content validation + processor resource budgets with `--strict`, `--cache`, and `text`/`json`/`sarif` 2.1.0), real Mindustry JVM `mlog run` (`--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer`/`draw` inspection), and pure-Python `mlog schematic` / `mlog compile --msch` (`.msch` binary & Base64 exporter with automatic multi-tile link layout).
- **Augmented Assignment**: In-place assignment operators (`+=`, `-=`, `*=`, `/=`, `//=`, `%=`, `**=`, `&=`, `|=`, `^=`, `<<=`, `>>=`) for both scalar variables and memory arrays (`arr[i] += val`), featuring atomic single-offset address evaluation without redundant reads.
- **Short-Circuit Boolean Logic**: Full support for `and`, `or`, and `not` with standard Python short-circuit evaluation.
- **Mindustry Compiler Intrinsics**: Direct access to Mindustry instructions (`sensor`, `control`, `ucontrol`, `draw`, `read`, `write`, `print`, `ubind`, `lookup`, `packcolor`, `unpackcolor`, `printchar`, `format`, `setrate`, `select`, etc.).
- **Display & Graphics API**: Complete support for `draw` instructions, including `draw.clear(r=0, g=0, b=0)` (DSL accepts 0 to 3 RGB arguments matching upstream Mindustry `draw clear r g b 0 0 0`), shape drawing, affine transforms, and `drawflush`.
- **Advanced Decompiler Control Flow**: Deterministic reconstruction of top-tested while loops with inlined temporaries, bottom-tested loops (`do-while`), nested loops, loop-scoped `break`/`continue`, loop invariant protection, and canonical method aliases (`ucontrol.<method>`, `draw.<method>`).
- **Comments to Print Buffer**: Compile-time `--comments-to-print` flag converting Python `# comments` directly into Mindustry `print` instructions.
- **Verified Registry & Enums**: Enums (`SensorProperty`, `ControlProperty`, `UnitControl`, `DrawType`, `LogicOp`, `Condition`, `Units`, etc.) verified against vanilla Mindustry source.
- **Source Mapping**: Bi-directional provenance tracking between Python statements and mlog instruction addresses.
- **Semantic Argument Recovery**: Disambiguates named hardware links (quoted strings like `"reactor1"`) from program variables during decompilation.
- **Safe Zero Guessing Fallback**: Unstructured jumps, computed jump counters, and irreducible loops fall back safely to `UnstructuredNode` comments rather than speculative loops.
- **VS Code / Pylance Stubs**: Official `from mlog import ...` entry point backed by comprehensive typing stubs (`mlog.pyi`).

---

## Architecture

```text
Compilation:    Python DSL   ──►   AST Lowering   ──►   IR   ──►   Address Resolution   ──►   MLog Bytecode
Decompilation:  MLog Bytecode  ──►   CFG Rebuild   ──►   Structurer & Dataflow   ──►   Python DSL
```

Detailed architectural specifications:

- [Unified System Architecture](docs/architecture.md)
- [Compiler Pipeline & Lowering](docs/compiler.md)
- [Decompiler Pipeline & Structuring](docs/decompiler.md)

---

## Project Structure

```text
mlog-py/
├── AGENTS.md            # Shared agent instructions and memory protocol
├── .agents/memory/      # Project context and task handoff
├── compiler.py          # Standalone CLI entry point
├── mlog/                # Canonical package (PEP 561, DSL, compiler, decompiler)
│   ├── __init__.py      # Public API exports (compile_py, decompile, intrinsics)
│   ├── __main__.py      # CLI runner (python -m mlog)
│   ├── py.typed         # PEP 561 typing marker
│   ├── compiler.py      # AST -> IR lowering
│   ├── emitter.py       # Two-pass address resolution
│   ├── metadata.py      # Single Source of Truth (SSOT)
│   ├── content/         # Mindustry v160.9 static Content API
│   └── decompiler/      # Decompiler pipeline (CFG, structurer, dataflow)
├── src/                 # Backward-compatibility import shim
├── pyproject.toml       # Package metadata and build configuration
├── docs/                # Technical documentation and specifications
├── examples/            # Paired compiler and decompiler examples
└── tests/               # Automated test suite and corpus
```

---

## Mindustry Content API (`mlog.content`)

`mlog.content` provides a typed, static Content API extracted from Mindustry v160.9's source and assets (`logicids.dat`, `bundle.properties`, and `mindustry.content.*`), separate from mlog instructions and runtime game objects:

```python
from mlog import content

# Namespace lookup & metadata inspection
duo = content.blocks.turret.duo
print(duo.localized_name, duo.mlog_token, duo.logic_id, duo.requirements)

# Category exploration (Blocks & Units)
print(content.blocks.distribution.names())
print(content.blocks.utility.names())   # alias for Mindustry Category.effect
print(content.blocks.logic.names())
print(content.units.ground.names(), content.units.air.names(), content.units.naval.names())

# Relationship discovery
print(content.requirements_for("duo"))
print(content.status_for_liquid("cryofluid"))
print(content.tech_children("duo"))
print(content.sectors_on_planet("serpulo"))
```

See [`examples/content_discovery.py`](examples/content_discovery.py) for a complete runnable walkthrough.

`mlog.content` definitions also integrate directly with the mlog DSL (`sensor`, `ubind`, `ucontrol`, `ulocate`, `setblock`, `spawn`, `status`, `fetch`, `query`, `weathersense`, `weatherset`, `control.config`, `lookup` via `.logic_id`) with static category validation in both the compiler and `.pyi` type stubs:

```python
from mlog import control, lookup, sensor, ubind, ucontrol, ulocate
from mlog.content import blocks, items, units

ubind(units.flare)
copper = sensor("core1", items.copper)
item0 = lookup.item(items.copper.logic_id)
ore_x, ore_y, found = ulocate.ore(items.copper)
if found:
    ucontrol.build(ore_x, ore_y, blocks.conveyor, 0, 0)
control.config("sorter1", items.silicon)
```

See [`examples/compiler/content_aware_dsl.py`](examples/compiler/content_aware_dsl.py) for a compilable example.

For reverse translation, pass `content_aware=True` to `decompile(...)` / `decompile_with_source_map(...)` (or `--content-aware` in CLI) to resolve unambiguous Mindustry content tokens to `mlog.content` paths (`content.items.copper`, `content.units.ground.dagger`, `content.blocks.turret.duo`, etc.) instead of raw strings. Default mode (`content_aware=False`) remains unchanged; unknown, ambiguous, quoted string literals, or `content`-shadowed programs are left untouched for safety. See [`examples/decompiler/content_aware_decompile.py`](examples/decompiler/content_aware_decompile.py).

To inspect which Mindustry content a Python DSL script or `.mlog` file depends on, use `analyze_content(...)` -> `ContentDependencyReport` (supporting `.items`, `.blocks`, `.units`, `.liquids`, `.status_effects`, `.teams`, `.weathers`, `.unknown_references`, `.to_json()`, and `.to_markdown()`). See [`examples/content_dependency_analysis.py`](examples/content_dependency_analysis.py).

For multi-file projects, use `analyze_project(...)` -> `ProjectContentReport` (or `mlog analyze <path> [--format json|markdown] [--no-recursive] [--fail-on-unknown]`) for aggregated dependencies, shared content, per-file reports, and dependency graph queries (`report.files_using(...)`, `report.graph`). See [`examples/project_content_analysis.py`](examples/project_content_analysis.py).

For static content validation and relationship-aware diagnostics (category mismatches, invalid categories, modded/unknown tokens, opposite status effects, non-buildable `ucontrol.build` targets, and planet-scope checks), use `validate_content(...)` -> `ContentValidationReport` or `validate_project(...)` -> `ProjectValidationReport` (or `mlog validate <path> [--format json|markdown] [--severity info|warning|error] [--code CODE] [--fail-on none|error|warning|info]`). See [`examples/content_validation.py`](examples/content_validation.py).

For flow-sensitive content inference (direct variable assignments, alias chains, reassignments respecting lexical order and scope, static literal collections, and deterministic integer/string lookups), pass `dataflow=True` or `options=AnalysisOptions(dataflow=True)` to `analyze_content()`, `analyze_project()`, `validate_content()`, or `validate_project()` (or `--dataflow` on `mlog analyze` / `mlog validate`). Default behavior (`dataflow=False`) remains unchanged. See [`examples/dataflow_content_analysis.py`](examples/dataflow_content_analysis.py).

For intra-module and cross-module interprocedural analysis (tracing content parameters, return values, multi-hop helper call chains, static module/package/`__init__.py`/namespace/relative imports, static `__all__` wildcard exports, flow-sensitive conditional `if` imports, reusable function summaries, Tarjan SCC fixpoint handling for direct/mutual/circular recursion, and provenance across module & function boundaries), pass `interprocedural=True` or `options=AnalysisOptions(interprocedural=True)` (or `--interprocedural` on `mlog analyze` / `mlog validate`), or inspect static call graphs directly with `build_call_graph(...)` / `build_project_call_graph(...)`. Default behavior (`interprocedural=False`) remains 100% unchanged; cross-module resolution activates strictly inside `analyze_project()` / `validate_project()`, while standalone `analyze_content()` remains intra-module and external/missing/dynamic imports, wildcard imports without static `__all__`, `if TYPE_CHECKING:` blocks, closures, `*args`/`**kwargs`, and shadowed/rebound symbols stay conservative without executing user source code. See [`examples/interprocedural_content_analysis.py`](examples/interprocedural_content_analysis.py) and [`examples/cross_module_interprocedural_analysis.py`](examples/cross_module_interprocedural_analysis.py).

For provenance chains and human-readable explanations of why a reference was resolved, unresolved, or ambiguous (or why a diagnostic was emitted), use `explain_inference(...)`, `explain_diagnostic(...)`, `build_analysis_trace(...)` (or `.trace()` / `include_explanations=True` / `--explain` in CLI). See [`examples/explainable_analysis.py`](examples/explainable_analysis.py).

For incremental project analysis and validation across runs, pass `cache=AnalysisCache(...)` or `CacheOptions(persist=True)` to `analyze_project()` / `validate_project()` (or `--cache` / `--no-cache` / `--clear-cache` / `--cache-backend {json,sqlite}` / `--cache-stats` in CLI). Unchanged files are reused securely by content SHA-256, mode, `AnalysisOptions`, and Mindustry registry fingerprint without relying on mtime/size alone. See [`examples/incremental_analysis.py`](examples/incremental_analysis.py).

### Static Analysis Defaults, Diagnostic Codes, Limits & CLI Exit Codes

- **Defaults & Opt-in Flags**: `analyze_content()`, `analyze_project()`, `validate_content()`, and `validate_project()` default to `dataflow=False`, `interprocedural=False`, and `options=None` (`explain=False`). Enabling `explain=True` or `interprocedural=True` automatically enables `dataflow=True`. `cache=None` disables caching by default (`cache=True` uses an in-memory LRU cache with `persist=False`).
- **Diagnostic Codes (`validate_content` / `validate_project`)**:
  - `error`: `MLOG-C001` (category mismatch), `MLOG-C002` (unknown content collection or invalid `lookup` category), `MLOG-C003` (unknown collection/enum member), `MLOG-C004` (ambiguous `@token` matching multiple categories), `MLOG-C005` (unreadable or unparseable project file; `info` for unsupported file extension).
  - `warning`: `MLOG-C010` (unknown/modded `@token`), `MLOG-C011` (`ucontrol.build` on non-buildable/environment/privileged block), `MLOG-C012` (opposite status effects applied in same file), `MLOG-C013` (single-file mixed-planet references), `MLOG-C015` (project-wide mixed-planet references), `MLOG-C016` (ambiguous branch value with incompatible candidate).
  - `info`: `MLOG-C020` (reactive status affinities), `MLOG-C021` (liquid/weather and status co-reference), `MLOG-C022` (block construction requirement items co-referenced), `MLOG-C023` (tech-tree parent/child co-reference), `MLOG-C024` (privileged World Processor block reference), `MLOG-C025` (ambiguous branch values where all candidates are compatible).
- **Widening, Recursion & Unresolved Limits**:
  - Recursive SCC fixpoint iteration is bounded at `_MAX_SCC_ITERATIONS = 8`; non-convergent SCCs soundly widen return values and parameter sinks to `UNKNOWN_VAL` (`recursion_iteration_limit`).
  - Abstract-value branch joins widen `_SummaryBranchVal` to `UNKNOWN_VAL` once distinct candidates exceed `16`.
  - Dynamic constructs (`sys.path` edits, `importlib.import_module()`, `__import__()`, wildcard imports without static `__all__`, `if TYPE_CHECKING:` blocks, closures, `*args`/`**kwargs`, unevaluated arithmetic in `eval_python_expr`, and standalone `analyze_content()` cross-file imports) remain conservatively unresolved (`InferenceStatus.UNRESOLVED`, distinct from `AMBIGUOUS` and `None`).
- **CLI Subcommands & Exit Codes**:
  - Subcommands: `mlog compile`, `mlog decompile`, `mlog analyze`, `mlog validate`, `mlog check`, `mlog run`, `mlog schematic` (plus `mlog-py` / `python -m mlog`).
  - `analyze` / `validate` flags: `--format {markdown,json}` (default `markdown`), `-o/--output`, `--no-recursive`, `--dataflow`, `--explain`, `--interprocedural`, `--cache`, `--no-cache`, `--clear-cache`, `--cache-dir`, `--cache-backend {json,sqlite}` (default `json`), `--cache-stats`; `analyze` adds `--fail-on-unknown`, `validate` adds `--severity {info,warning,error}`, `--code`, `--fail-on {none,error,warning,info}` (default `error`).
  - `check` flags: `--strict`, `--format {text,json,sarif}`, `-O`, `-D KEY=VAL`, `--max-instructions`, `--max-jumps`, `--max-link-bytes`, plus `--dataflow`, `--interprocedural`, and `--cache*`.
  - `run` flags: `--ticks`, `--max-steps`, `--ipt`, `--processor {micro,logic,hyper,world}`, `--watch-vars`, `--dump-vars`, `--all-vars`, `--trace`, `--format {text,json}`, `-O`, `-D KEY=VAL`.
  - `schematic` flags: `--processor {micro,logic,hyper,world}`, `--name`, `--description`, `--label`, `--no-links`, `--link-block LINK=BLOCK`, `--base64`, `-o/--output`, `-O`, `-D KEY=VAL`.
  - Exit codes: `0` success, `1` I/O / parse / compile / runtime / CLI error, `2` failure threshold met (`check`, `--fail-on-unknown`, or `--fail-on`), `130` `KeyboardInterrupt`.

### Incremental Cache Lifecycle, Process Safety & Backends

- **Cache key & integrity**: Each entry key hashes `CACHE_SCHEMA_VERSION`, `ANALYZER_CACHE_VERSION`, `MINDUSTRY_VERSION`, `compute_registry_fingerprint()`, `kind` (`analysis` / `validation`), normalized `file_key`, extension, mode, `dataflow`, `explain`, `interprocedural` + dependency-aware transitive project fingerprint (when cross-module interprocedural analysis is enabled, invalidating downstream callers/importers and cross-module sink owners when a dependency changes/renames/deletes without invalidating unrelated modules), and UTF-8 content SHA-256. Stored payloads include a SHA-256 envelope checksum (`payload_sha256`) and strict schema validation (no `pickle`), so truncated, corrupt, or version-mismatched entries are rejected and safely recomputed without failing analysis.
- **Sharing `cache_dir` across processes**: Persistent backends (`json` and `sqlite`) use a per-directory thread lock plus cross-process file locking on `<cache_dir>/.mlog_cache.lock` (`fcntl.flock` on POSIX with shared `LOCK_SH` reads and exclusive `LOCK_EX` writes/`clear()`/`invalidate()`; `msvcrt.locking` on Windows) with bounded `lock_timeout` (default `10.0s`). OS kernel locks release automatically if a process dies abnormally; orphaned `.tmp.*.part` files and stale `index.json` metadata are reconciled under exclusive lock, and `.clear()` only removes library-managed cache artifacts.
- **Filesystem & graceful degradation limits**:
  - Read-only `cache_dir`: warm cache reads continue working (JSON reads via `LOCK_SH`/`rb`; SQLite WAL falls back to `mode=ro&immutable=1`), while writes/evictions degrade gracefully to in-memory analysis without crashing.
  - Disk full (`ENOSPC`), permission denied (`EACCES`/`EROFS`), or lock timeout: increments `CacheStats.disk_errors` and falls back cleanly to full uncached analysis.
  - Network filesystems (e.g., NFS/SMB without reliable `flock` or SQLite `-shm` support): if OS locking returns `ENOSYS`/`ENOLCK`/`EOPNOTSUPP`, `AnalysisCache` falls back to atomic `os.replace` + SHA-256 verification (`locking_supported = False`); prefer `backend="json"` on network mounts.
- **Choosing a backend (based on Termux/Linux benchmarks with `dataflow=True, explain=True`)**:
  - **In-memory LRU (`persist=False`, default when `cache=True`)**: Best for long-lived IDE/language-server/daemon processes and repeated in-process sweeps (`~12–67ms` warm reads vs `105–2957ms` uncached — up to ~44x faster).
  - **Hardened JSON (`persist=True, backend="json"`, default persistent backend)**: Best for single-process CLI runs, read-heavy shared caches, and maximum filesystem portability without `-wal`/`-shm` sidecar files. Uses split compact provenance encoding (`split-v1`) and lazy DAG reconstruction (`~38ms` warm on 20 small files, `~198ms` on 100 small files, `~594ms` vs `~1763ms` uncached on 100 large ~10k-line files with `0` `ExplanationStep` objects allocated until explanations are requested).
  - **SQLite WAL (`persist=True, backend="sqlite"`, opt-in via `--cache-backend sqlite`)**: Best when multiple processes write concurrently to a shared `cache_dir` (~2.5x faster than JSON on 4-process concurrent writes, `710ms` vs `1757ms`), when clearing large caches (`~16.7ms` vs `43.8ms`), or to avoid thousands of small entry files on disk (`~503ms` warm on 100 large files).

---

## Testing & Verification

The project maintains a comprehensive automated test suite verifying both compiler and decompiler across a 3-tier verification architecture:

- **Tier 1 (AST & Semantics)**: Python AST parsing, type constraints, and semantic argument validation.
- **Tier 2 (Bytecode & Round-Trip)**: Assembler/disassembler equivalence and invariance under the `MLog → Python → MLog` round-trip.
- **Tier 3 (Runtime JVM Mindustry v160.9)**: Direct execution on official Mindustry bytecode engine (`LExecutor` + `LAssembler`), verifying variable registers, print buffer states, hardware interactions, and edge cases.

```bash
# Run entire test suite (using persistent Mindustry JVM daemon ~50-80s)
python3 run_tests.py --all

# Run fast tier (Pure Python: AST, Compiler, Decompiler, IR ~13s)
python3 run_tests.py --fast

# Run JVM tier (Real Mindustry runtime ~70s)
python3 run_tests.py --jvm

# Standard unittest command is also fully supported
python3 -m unittest discover -s tests -p "test_*.py"
```

The JVM harness is auto-discovered from `Mindustry`/`Mindustry-source` and `Arc` checkouts (including local `build/libs` and the Gradle cache). Build it once with `python3 tools/build_harness.py --test`; explicit paths can be supplied through `MINDUSTRY_CORE_PATH`, `ARC_JARS_PATH`, `MINDUSTRY_HARNESS_BUILD`, and `MINDUSTRY_ASSETS_PATH`, or through a `.mindustry.json` config file. When a dependency is missing, JVM tests skip with the specific reason.

Agents working in this repository should read [`AGENTS.md`](AGENTS.md) and [`.agents/memory/handoff.md`](.agents/memory/handoff.md) before starting. See [Shared Agent Memory and Handoff](docs/agent-memory.md) for the workflow.

- **2,430+ Automated Tests**: 100% passing baseline across compiler, decompiler, optimizer, registry, CFG, structuring, dataflow, function recovery, native chained comparisons (`a < b < c` with volatile operand snapshotting), bitwise operators, min/max, for loops, hardware-honest typed arrays (`LocalArray`, `BlockArray`, `Array`), Memory Bank Header Protocol (inter-processor communication layout), Callable Namespace Objects (`draw.<method>`, `ucontrol.<method>`, `ulocate.<method>`, `op.<method>`), augmented assignment, constant folding, system clipboard, built-in variables (`Vars` API incl. `Vars.queries`), Mindustry v8 modulo semantics, color packing/unpacking, printchar, format & f-strings, setrate, select & ternary expressions, comprehensive `is`/`is not` semantics, all 25 World Processor privileged statements with compile-time static/variable validation, `IntEnum` & `IntFlag`, constant tuples, `abs()`/`math.*`, `-D`/`static_assert`, `mlog check` (SARIF 2.1.0), `mlog run`, pure-Python `.msch`/Base64 schematic export verified via real Mindustry `Schematics.read()`, source mapping, and real JVM runtime verification.
- **Real-World Test Corpus**: 32 representative programs across handwritten scripts, compiler-generated programs, control flow patterns, and pathological edge cases.
- **Round-Trip Verification**: Guarantees that `MLog → Decompiler → Compiler` produces valid, functionally equivalent instructions.

### Mindustry v160.9 Tier 3 Runtime Scorecard (28/28 Opcodes — 100%)

| Group | Opcode List | Tier 3 Status | Runtime Semantics Verified in Real Engine |
| :--- | :--- | :---: | :--- |
| **A: Core & Control** (9) | `select`, `packcolor`, `unpackcolor`, `noop`, `set`, `op`, `jump`, `stop`, `end` | **VERIFIED** | Conditional branching, RGBA color pack/unpack, cycle halt (`stop`), cycle reset (`end`), division by zero propagation (`null`), all arithmetic and comparison operators |
| **B: Text & Buffer** (4) | `print`, `printchar`, `format`, `printflush` | **VERIFIED** | String concatenation, 400-char buffer limit, unicode/surrogate characters, template format placeholder substitution, message block flush and buffer reset |
| **C: Timing & Rate** (2) | `wait`, `setrate` | **VERIFIED** | Virtual Clock tick scheduler, IPT execution rate clamping ([1, 120] micro/logic, [1, 1500] hyper, [1, 8000] world), zero/negative duration yield |
| **D: Hardware & Data** (6) | `read`, `write`, `getlink`, `sensor`, `radar`, `lookup` | **VERIFIED** | Memory Cell (64) & Bank (512) read/write, string character code extraction, game content table lookup, turret radar unit scanning, building property sensing, null/dead target safety |
| **E: Graphics & Units** (7) | `draw`, `drawflush`, `control`, `ubind`, `ucontrol`, `uradar`, `ulocate` | **VERIFIED** | Display draw command buffer, building enable/disable toggle via control, round-robin unit cycling, coordinate distance check (`within`), unit radar target acquisition, core/ore locating |

---

## Limitations

### Mindustry Platform Constraints

- **Flat Memory Model**: Mindustry processors operate on flat registers and hardware memory blocks (Cell/Bank), with no heap, dynamic memory allocation, or garbage collector. Arbitrary Python objects, dynamic classes, and heap collections (`list`, `dict`, `set`) cannot be instantiated at runtime; use fixed-size `LocalArray` (in-register) or `BlockArray` / `Array` (hardware memory block) instances instead.
- **Identity Semantics (`is` vs `strictEqual`)**: Python `is` compares heap identity (`id(a) == id(b)`), whereas Mindustry Logic has no heap object model. The compiler maps `is` to Mindustry `strictEqual` (`===`), which checks runtime type category (double vs object) and exact value without float epsilon tolerance. Because Mindustry represents booleans as numeric `1.0`/`0.0`, `True is 1` evaluates to true in compiled logic, whereas Python treats `True` and `1` as distinct types. For `is not`, the compiler uses inverted `strictEqual` checks to avoid Mindustry's engine quirk where `0 != null` evaluates to false.
- **World Processor Privilege Requirements**: All 25 World Processor privileged statements (`query`, `getblock`, `setblock`, `spawn`, `bullet`, `status`, `explosion`, `setrule`, `getflag`, `setflag`, `setprop`, `fetch`, `sync`, `weathersense`, `weatherset`, `spawnwave`, `effect`, `message`, `cutscene`, `playsound`, `playmusic`, `makemarker`, `setmarker`, `localeprint`, `clientdata`) are supported for custom map scripting. However, standard survival processors (Micro, Logic, Hyper) reject them as `InvalidStatement` at runtime; they require a World Processor (`#processor: world`).

### Compiler & Decompiler Constraints

- **Irreducible Control Flow**: Non-natural loops, computed jumps, and indirect counter manipulation (`set @counter ...`) cannot be restructured into natural Python `while` loops. The decompiler preserves these via explicit `jump(...)` fallback nodes to guarantee execution equivalence.
- **Multi-Use Temporaries**: Compiler temporaries that are read multiple times or cross side-effecting operations (such as memory `read` feeding `write`) are not inlined into compound expressions. They are retained as explicit assignments (`tmp_val_N = ...`) to prevent reordering or duplicate side effects.
- **Typing Stub Edge Cases**: In `mlog/beta/__init__.pyi`, `Array` is modeled as a factory (`_ArrayFactory`) rather than a generic type annotation; annotate variables with `LocalArray[T]` or `BlockArray[T]` instead.

---

## Technical Documentation

Detailed architecture specifications are available in [`docs/`](docs/):

- [Architecture Overview](docs/architecture.md): End-to-end compiler and decompiler architecture.
- [Compiler Specification](docs/compiler.md): AST lowering, IR instructions, and label resolution.
- [Decompiler Specification](docs/decompiler.md): CFG reconstruction, structuring, and function recovery.
- [Semantic Argument Recovery](docs/semantic-arguments.md): Hardware link detection and quoting rules.
- [Source Mapping](docs/source-mapping.md): Provenance tracking, debug comments, and JSON export.
- [Mindustry Logic Command Coverage](docs/mlog-command-coverage.md): Comprehensive mapping of 53 in-game UI commands and 28 standard opcodes in Mindustry v160.9.
- [ADR-001: Modulo Operator Semantics](docs/adr/0001-modulo-semantics.md): Architectural decision on lowering `%` to `emod`.
- [ADR-002: Shared Agent Memory](docs/adr/0002-shared-agent-memory.md): Filesystem Markdown memory and handoff for Antigravity and OpenCode.
- [ADR-006: Mindustry Compatibility Baseline & CI Policy](docs/adr/0006-mindustry-baseline-policy.md): Baseline policy, `v160.9` promotion, and upstream release tracking.
- [ADR-007: Hardware-Honest In-Game Typed Arrays](docs/adr/0007-hardware-honest-in-game-typed-arrays.md): Promotion of `LocalArray`/`BlockArray`/`Array` and `logic_id` encode/decode semantics.
- [Shared Agent Memory and Handoff](docs/agent-memory.md): Setup, workflow, and verified limits for the shared memory files.
- [Upstream Mindustry Sync Guide](docs/mindustry-updates.md): Guide for updating and syncing mlog-py when new Mindustry versions release.
- [0.13.0 Release Notes](docs/RELEASE_NOTES_0.13.0.md): Release notes covering all changes since `v0.12.0` (mirror sync & `mypy` CI gate, modularized dataflow/structurer, ADR-007 hardware-honest typed arrays, `IntFlag`/constant tuples/`math.*`/`-D`/`static_assert`, `mlog check` SARIF 2.1.0, `mlog run` JVM CLI, and pure-Python `.msch`/Base64 schematic exporter).
- [0.12.0 Release Notes](docs/RELEASE_NOTES_0.12.0.md): Release notes covering all changes since `v0.11.0` (Mindustry `v160.9` baseline promotion, `Vars.queries`, World Processor compile-time validation, bitset optimizer + unreachable-code elimination, decompiler round-trip fixes, modularized compiler core, CLI `--stats`/`--show-source`/`--watch` & 64-byte link warnings).
- [0.11.0 Release Notes](docs/RELEASE_NOTES_0.11.0.md): Release notes covering all changes since `v0.10.0` (Python `>=3.11` policy, native chained comparisons with volatile operand snapshotting, AO5–B9 Ruff/`isort`/typing cleanup, isolated stub tests, and Mindustry `v160.7` / `v160.9` CI workflows).
- [0.10.0 Release Notes](docs/RELEASE_NOTES_0.10.0.md): Release notes covering all changes since `v0.9.0` (`mlog.content`, analysis/validation/caching, interprocedural analysis, optimizer equivalence, performance engineering, and intentional behavior changes).

---

## License

This project is licensed under the [MIT License](LICENSE).
