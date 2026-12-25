---
name: mlog-compiler-skill
description: >-
  Comprehensive guide, architecture specification, and reference manual
  for mlog-py, the verified Python-to-Mindustry Logic compiler and
  decompiler framework. Covers the AST-to-IR compiler pipeline,
  MLog-to-Python decompiler pipeline (Phases 1-5), CFG recovery,
  structured control flow, expression recovery, function calling
  conventions, source mapping, semantic argument recovery, Single
  Source of Truth metadata, and real-engine validation harness.
---

# mlog-py: Mindustry Logic Compiler & Decompiler Skill

Welcome to the **mlog-py Skill**. This document is the primary operational
manual for AI agents working on `mlog-py`, governing both the
**Python → MLog compiler** and the **MLog → Python DSL decompiler**.

> **Shared agent workflow:** Read [`AGENTS.md`](AGENTS.md) and
> [`.agents/memory/handoff.md`](.agents/memory/handoff.md) before working.
> `AGENTS.md` defines the shared memory protocol and verification commands;
> this manual covers compiler and decompiler internals.

---

## 1. Agent Golden Rules

Every agent working on this codebase must adhere strictly to these 7
non-negotiable rules:

1. **Read Existing Architecture First**: Always inspect the relevant passes
   in `docs/` and `mlog/` before proposing or implementing changes.
2. **Leverage SSOT Metadata**: All property validation, opcode signatures,
   and typing stem from `mlog/metadata.py` and `mlog/mlog_registry.py`
   (mirrored byte-for-byte in `src/`). Never invent or hardcode custom token
   maps.
3. **Uphold the Zero Guessing Principle**: Never synthesize high-level
   constructs (loops, expressions, OOP) without mathematical proof
   (dominance frontiers, single-use Use-Def chains).
4. **Fallback Over Guessing**: When the decompiler cannot prove semantic
   equivalence, fall back immediately to `UnstructuredNode` with comments
   and preserved raw instructions.
5. **Never Break Compiler Semantics**: Do not modify compiler behavior or
   DSL semantics to accommodate decompiler edge-cases. The compiler defines
   the canonical Python DSL spec.
6. **Add Regression Tests for Every Bug**: Every fix must include an
   isolated unit test reproducing the issue before and verifying the solution
   after.
7. **Run Full Test Suite Before Concluding**: Execute
   `python run_tests.py --all` and verify all tests pass before completing any
   task. Use `python run_tests.py --fast` while iterating.

---

## 2. System Architecture & Directory Structure

```text
mlog-py/
├── AGENTS.md                # Always-on shared agent rules & memory protocol
├── SKILL.md                 # Deep compiler/decompiler operational manual
├── README.md                # User-facing overview, quick-start, workflows
├── compiler.py              # Standalone CLI entry point
├── mlog.pyi                 # Root IDE typing stub (1 of 7 generated stubs)
├── mlog/                    # Canonical packaged source (PEP 561, zero deps)
│   ├── __init__.py          # Public API exports (150 symbols) & CLI
│   ├── metadata.py          # Single Source of Truth (SSOT) & stub generator
│   ├── mlog_registry.py     # Verified Mindustry v160.7 opcode/property registry
│   ├── parser.py            # AST whitelist validation
│   ├── compiler.py          # AST -> IR lowering & constant folding
│   ├── optimizer.py         # PassThrough (default) & opt-in IROptimizerPipeline
│   ├── emitter.py           # Two-pass address resolution
│   ├── validator.py         # Direct IR & static grammar validation
│   ├── beta/                # Hybrid LocalArray / BlockArray API (ADR-005)
│   ├── content/             # Static Mindustry v160.7 Content API
│   └── decompiler/          # Decompiler subsystem (Phases 1–5)
├── src/                     # Backward-compat forwarding shim & synchronized mirror
├── docs/                    # Authoritative technical specs, ADRs, and history/
│   ├── architecture.md      # Unified system architecture
│   ├── compiler.md          # Python-to-MLog compiler & optimizer pipeline
│   ├── decompiler.md        # MLog-to-Python decompiler pipeline
│   ├── source-mapping.md    # Provenance tracking and SourceMap JSON
│   ├── semantic-arguments.md# Semantic role recovery & device quoting
│   ├── DEVELOPMENT_STRATEGY.md # Technical debt, branch plan & roadmap
│   ├── adr/                 # Durable Architecture Decision Records (0001–0006)
│   └── history/             # Chronological historical milestone archive
├── examples/                # Real, compilable and decompilable examples
│   ├── compiler/            # Python DSL -> MLog examples
│   └── decompiler/          # MLog -> Python DSL examples
└── tests/                   # Comprehensive test suite (2,230+ tests)
    └── corpus/              # 32-case real-world corpus
```

---

## 3. Python DSL Conventions & SSOT Metadata

The Python DSL is strongly typed and checked against Mindustry's engine classes:

- **Canonical DSL Imports**:

  ```python
  from mlog import (
      Condition,
      ControlProperty,
      DrawType,
      LogicOp,
      SensorProperty,
      UnitControl,
      Units,
      control,
      draw,
      end,
      getlink,
      jump,
      null,
      op,
      raw,
      read,
      sensor,
      set,
      stop,
      ucontrol,
      wait,
      write,
  )
  ```

- **Physical Hardware Links vs Variables**:
  - Direct hardware links are quoted strings: `val = read("cell1", 0)`,
    `drawflush("display1")`, `printflush("message1")`.
  - Dynamic links bound via `b = getlink(0)` are unquoted Python identifiers.
- **Tuple Unpacking (`ulocate`, `unpackcolor`)**: Multi-output intrinsics support a
  Pythonic unpacking form that lowers to the same single Mindustry instruction as the
  positional form. `unpackcolor` requires **exactly 4** distinct targets
  (`r, g, b, a = unpackcolor(color)` -> `unpackcolor r g b a color`); `ulocate` accepts 3
  or 4 depending on the locator. Duplicate target names, non-name targets, keyword
  arguments, and wrong target counts are rejected at parse time.
- **Special Registers**: In generic value positions (`set`, `op` source operands,
  jump conditions) a bare `@` token is a live register and is emitted through
  `raw()`: `set(raw("@counter"), 10)`, `x = raw("@time") + 1`,
  `u = raw("@unit")`. Quoted input tokens such as `"@unit"` remain string
  literals. Inside intrinsic argument positions, `sensor("reactor1", "@heat")`
  is still valid because the compiler restores the bare token on recompilation.
- **Print Buffer Semantics (`print` & `printflush`)**:
  - In Mindustry Logic (`LExecutor.PrintI`), `print` appends text directly to
    the processor's internal `textBuffer`. It does **not** append a newline
    (`\n`) or space.
  - Consecutive `print()` statements concatenate content on the same line
    (e.g. `print("Status: ")` then `print("ONLINE")` outputs
    `"Status: ONLINE"`).
  - To insert a newline, the string literal must explicitly include `\n`
    (e.g. `print("Line 1\n")`).
  - **Buffer Limit**: The processor buffer is capped at 400 characters
    (`maxTextBuffer = 400`). If `length() >= 400`, `print()` calls are
    ignored. Text exceeding remaining capacity is truncated
    (`append(strValue, 0, Math.min(len, 400 - current_len))`).
  - **Value Formatting**: Booleans in Mindustry Logic are numbers `1` and `0`
    (`GlobalVars.java`). Numbers within `0.00001` of an integer format as
    integers (`Math.round(val)`). Invalid numbers (`NaN`, `Infinity`) become
    `null` and format as `"null"`.
  - **Flush Semantics**: `printflush(target)` copies text to the target block
    (if printable) and **unconditionally** clears the processor buffer to
    length 0 (`textBuffer.setLength(0)`), even if target is null, invalid, or
    non-printable.
  - Neither compiler nor decompiler may artificially synthesize `\n` or alter
    `print` calls, preserving exact 1-to-1 instruction semantics.

---

## 4. Compiler Pipeline (Python → MLog)

$$
\text{Python AST} \xrightarrow{\text{parser.py}} \text{Symbolic IR}
\xrightarrow{\text{compiler.py}} \text{PassThrough / IROptimizerPipeline}
\xrightarrow{\text{emitter.py}} \text{Two-Pass Resolution}
\xrightarrow{\text{validator.py}} \text{Vanilla MLog}
$$

1. **AST Whitelist (`parser.py`)**: Whitelists supported AST nodes (including
   `for ... in range(...)` and native chained comparisons `a < b < c`). Rejects
   unsupported features (`class`, `list`, `dict`, non-range iterators) with
   source locations.
2. **IR Lowering (`compiler.py`)**: Runs `ConstantFolder`, rotates eligible
   loops, and generates symbolic nodes (`IRLabel`, `IRSet`, `IROp`, `IRJump`,
   `IRRaw`) with compiler temporaries (`__tmp0`). Implements short-circuit
   evaluation for `and`, `or`, `not`, and chained comparisons with volatile
   `@*` operand snapshotting.
3. **Optimization (`optimizer.py`)**: Defaults to `PassThroughOptimizer`
   (`optimize=False`). Opt-in `optimize=True` (`-O` / `--optimize`) runs
   `IROptimizerPipeline` (self-copy, single-use temp propagation, jump
   threading, fallthrough jump elimination, and CFG-liveness temp reuse).
4. **Two-Pass Resolution (`emitter.py`)**:
   - Pass 1: Maps labels to instruction addresses (labels occupy 0 slots).
   - Pass 2: Replaces symbolic labels with 0-indexed numeric line targets.
5. **Limits Validation (`validator.py`)**: Enforces $\le 1000$ instructions,
   $\le 500$ jumps, $\le 16$ tokens via `validate_ir()`.
6. **Java Engine Harness**: Verifies against Mindustry `v160.7`'s live
   `LParser`, `LAssembler`, and `LExecutor`.
7. **Function Support Flag**: `def` / `return` are gated by `allow_functions`.
   `compile_py()` defaults to `False` (strict subset for API callers); the
   `mlog-py compile` CLI enables it by default so every documented example compiles,
   and exposes `--no-functions` to opt back out.

---

## 5. Decompiler Pipeline (MLog → Python DSL)

```text
MLog Assembly (.mlog)
       │
       ▼
 [parser.py]           Phase 1: Parsing & MlogInstruction IR
       │
       ▼
   [cfg.py]            Phase 1: Leader splitting & CFG reconstruction
       │
       ▼
[structurer.py]        Phase 2: Dominance analysis & control flow
       │
       ▼
 [dataflow.py]         Phase 3: Scoped Use-Def & expression trees
       │
       ▼
[function_analyzer.py] Phase 4: Calling convention recovery
       │
       ▼
[sourcemap.py]         Phase 4.5: Provenance & line/addr lookup
       │
       ▼
[semantics.py]         Phase 5: Semantic Argument Recovery
       │
       ▼
Python DSL Source (.py) / SourceMap (.json)
```

### 1. Control Flow & Dominance Recovery

- Identifies basic block leaders and computes immediate dominators (`idom`).
- Natural loop back-edges reconstruct `WhileNode`; branch merge points
  reconstruct `IfNode` / `elif` / `else`.
- Unconditional jumps that leave the current scope are preserved: a jump past
  the final instruction becomes `end()`, and a jump targeting an unconditional
  loop latch becomes `continue`. Other cross-boundary jumps stay raw instead
  of being dropped.
- A nested conditional whose false edge targets the enclosing else entry is
  never emitted as a one-sided nested `if`. Exact chains are flattened into a
  combined `and` condition; interleaved statements keep the original conditional
  jump as an `UnstructuredNode`.
- A loop exit that skips instructions (`exit_address > max_body_address + 1`)
  emits the whole loop region as a raw `UnstructuredNode` and resumes at the
  recorded exit address, so the skipped gap never executes.
- **Zero Guessing Fallback**: Irreducible CFG loops, loop-exit gaps, and
  indirect jumps modifying `@counter` emit `UnstructuredNode` comments and raw
  jumps.

### 2. Expression & Dataflow Recovery

- Analyzes Use-Def chains within basic block scopes.
- Single-use compiler temporaries (`__tmp0`) collapse into compound expression
  trees (`a + b * c`).
- Multi-use variables remain explicit assignments to guarantee side-effect
  correctness.

### 3. Function & Calling Convention Recovery

- Recognizes procedures from multi-site call jumps and return address stores
  (`set @counter __ret_addr`).
- Reconstructs `def name(args):` statements and call sites, preserving global
  variables.
- The compiler captures `__retval_<fn>` into the assignment target or a fresh
  temporary whenever a call result is consumed by an expression or `return`.
  Recursive user functions are rejected at compile time with a cycle-path
  diagnostic because mlog has no software call stack.

### 4. Semantic Argument Recovery

Classifies tokens into 6 distinct semantic roles using `mlog/metadata.py` (mirrored in `src/metadata.py`):

1. *Program Variables*: `x`, `val`, `total` $\to$ unquoted identifiers.
2. *Named Hardware Links*: `"cell1"`, `"display1"`, `"message1"`,
   `"reactor1"` $\to$ quoted string literals.
3. *Special Constants*: `"@unit"`, `"@counter"`, `"@health"` $\to$ quoted
   string literals in opcode argument positions. In generic value positions a
   bare `@` token is a register and uses `raw("@...")`; quoted input tokens stay
   strings.
4. *DSL Enums & Keywords*: `DrawType.CLEAR`, `SensorProperty.HEALTH`.
5. *Literals*: `10`, `3.14`, `"hello"`.
6. *Dynamic Variables Holding Blocks*: `b = getlink(0)` followed by
   `hp = sensor(b, "@health")` $\to$ `b` is unquoted identifier.

---

## 6. Round-Trip Workflows

The framework provides guaranteed round-trip verification across three flows:

1. **Python → MLog**: `compile_py(source)` produces canonical MLog bytecode.
2. **MLog → Python DSL**: `decompile(mlog)` produces valid Python DSL code
   that passes `ast.parse`.
3. **MLog → Python → MLog**: Decompiled Python recompiles back into byte/token
   equivalent MLog instructions:

   ```python
   from mlog import compile_py, decompile

   py_code = decompile(mlog_text)
   recompiled = compile_py(py_code, allow_functions=True)
   assert recompiled.mlog.strip() == mlog_text.strip()
   ```

---

## 7. Testing Requirements & Corpus Structure

- **Test Suite**: 2,230+ automated tests across 140 modules in `tests/test_*.py`.
- **Hardening Corpus (`tests/corpus/`)**: 32 real-world programs across 6
  categories:
  - `handwritten/`: Real game controller scripts (turrets, mining drones,
    reactor controllers).
  - `compiler_generated/`: Direct output from `mlog-py` compiler verifying
    decompiler symmetry.
  - `control_flow/`: Complex while loops, short-circuit ladders, chained elifs.
  - `functions/`: Multi-function math, loops inside functions, recursion.
  - `mindustry_api/`: Memory cell operations, display graphics, radar,
    unit control.
  - `pathological/`: 100 to 1000 instruction stress tests, irreducible CFGs,
    computed jumps, dead code.
- **Verification Command**:

  ```bash
  python3 -m unittest discover -s tests -p "test_*.py"
  ```

---

## 8. Realistic Known Limitations

1. **Irreducible Control Flow**: Non-natural loops fall back to
   `UnstructuredNode` rather than synthetic while structures.
2. **Temporary Scope**: Temporaries read multiple times, or ordered around
   side-effecting operations (e.g. `read` feeding `write`), are not inlined.
   They are preserved as explicit assignments under a renamed valid DSL
   identifier (`tmp_val_N`) by `mlog/decompiler/naming.py`, so the output stays
   recompilable; the recompiled MLog then carries an extra explicit `set`.
3. **Flat Memory Model**: Mindustry has no heap or object system;
   object-oriented constructs, classes, and Python collections (`list`,
   `dict`) are not reconstructed.
4. **No Speculative Abstractions**: High-level game abstractions are never
   invented without structural proof.

---

## 9. Documentation Index

For detailed pass specifications, refer directly to `docs/`:

- [Documentation Structure & Governance](docs/DOCUMENTATION_STRUCTURE.md)
- [Development Strategy & Branch Plan](docs/DEVELOPMENT_STRATEGY.md)
- [Architecture Overview](docs/architecture.md)
- [Compiler Pipeline](docs/compiler.md)
- [Decompiler Pipeline](docs/decompiler.md)
- [Source Mapping & Debug Mode](docs/source-mapping.md)
- [Semantic Argument Recovery](docs/semantic-arguments.md)
- [Architecture Decision Records](docs/adr/README.md)
