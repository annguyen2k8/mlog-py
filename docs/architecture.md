# mlog-py System Architecture

This document describes the unified architecture of `mlog-py`, encompassing both the **Python → MLog compiler** and the **MLog → Python DSL decompiler**.

---

## 1. High-Level System Overview

`mlog-py` is a bidirectional translation framework between a strongly-typed subset of Python and vanilla Mindustry Logic (`mlog`):

```text
               ┌────────────────────────────────────────────────────────┐
               │                   Python Source Code                   │
               └───────────┬────────────────────────────────▲───────────┘
                           │                                │
            ast.parse()    │                                │ Python AST /
          + Whitelist      │                                │ Source Generator
                           ▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │    Python AST Nodes   │        │     Python DSL IR     │
               └───────────┬───────────┘        └───────────▲───────────┘
                           │                                │
            compiler.py    │                                │ semantics.py
            (AST Lowering) │                                │ (Semantic Roles)
                           ▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │      Symbolic IR      │        │       SourceMap       │
               └───────────┬───────────┘        └───────────▲───────────┘
                           │                                │
            optimizer.py   │                                │ sourcemap.py
            (PassThrough / │                                │ (Provenance)
             opt-in IR opt)▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │     Optimized IR      │        │   Function Program    │
               └───────────┬───────────┘        └───────────▲───────────┘
                           │                                │
            emitter.py     │                                │ function_analyzer.py
            (2-Pass Res)   │                                │ (Calling Conv)
                           ▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │      mlog Tokens      │        │     Expression IR     │
               └───────────┬───────────┘        └───────────▲───────────┘
                           │                                │
            validator.py   │                                │ dataflow.py + naming.py
            (validate_ir)  │                                │ (Use-Def & Renaming)
                           ▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │  Mindustry Harness    │        │     Structured IR     │
               │   (Java LParser)      │        └───────────▲───────────┘
               └───────────┬───────────┘                    │
                           │                    structurer.py (Dominance)
                           ▼                                │
               ┌───────────────────────┐        ┌───────────────────────┐
               │  Vanilla MLog Output  │───────►│    BasicBlock CFG     │
               └───────────────────────┘        └───────────▲───────────┘
                                                            │
                                                cfg.py + parser.py
```

---

## 2. Compiler Subsystem (Python → MLog)

The forward compiler lives canonically in `mlog/` (synchronized byte-for-byte with the backward-compatibility `src/` mirror; see Section 4) and translates a verified Python subset into canonical MLog instructions:

1. **AST Parsing & Whitelist Validation (`mlog/parser.py`)**:
   Parses Python source using `ast.parse` and rejects unsupported language features (`classes`, `collections`, `comprehensions`, `try/except`) with exact line and column locations.

2. **Control Flow & Expression Lowering (`mlog/compiler.py`)**:
   Runs compile-time constant folding (`ConstantFolder`), pre-allocates static memory arrays (`mlog/allocator.py`), rejects recursive user functions, and lowers AST nodes (including native chained comparisons and post-test rotated loops) into symbolic IR instructions (`IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`).

3. **Optimization Pass (`mlog/optimizer.py`)**:
   - **Default (`optimize=False`)**: Uses `PassThroughOptimizer` to preserve exact unoptimized IR lowering and instruction order.
   - **Opt-In (`optimize=True` / `-O` / `--optimize`)**: Runs the conservative fixed-point `IROptimizerPipeline` (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `JumpThreadingPass`, `FallthroughJumpEliminationPass`, and CFG-liveness `TempRegisterReusePass`), preserving observable side effects and Mindustry `v160.7` equivalence.
   - **P2-3A Analysis & Coloring Engine**: Shares validated `_IRDefUseInfo` tables across passes (with exact structural snapshots for built-in IR nodes on direct callers and trusted invalidation inside `IROptimizerPipeline`), computes CFG liveness with Python `int` bitsets (`_BitsetLiveness`, lazy `LivenessResult` materialization, single-acyclic-block fast path), performs unsymmetrized palette bitmask register coloring with hybrid dense (`< 4096`) / sparse reserved colors, enforces strict ASCII-decimal temporary naming (`__tmp<0-9+>`), and reserves label-colliding temporary names to prevent `Emitter` address miscompilation.

4. **Two-Pass Address Resolution (`mlog/emitter.py`)**:
   - **Pass 1**: Traverses the IR list to map every `IRLabel` to its instruction address without consuming instruction slots (labels occupy 0 slots).
   - **Pass 2**: Resolves symbolic label targets into 0-indexed numeric jump addresses.

5. **Static Grammar & IR Validation (`mlog/validator.py`)**:
   `compile_py()` validates emitted IR and label tables directly via `MlogValidator.validate_ir(ir, label_table)` (checking opcode bounds, argument counts, 1000 instruction limit, 500 jump limit, and token limits), while `MlogValidator.validate(text)` validates external MLog text.

6. **Engine Verification Harness (`mlog/mindustry_validator.py`, `mlog/mindustry_discovery.py`, `tools/harness/MindustryHarness.java`)**:
   Verifies emitted mlog bytecode against Mindustry `v160.7`'s live `LParser`, `LAssembler`, and `LExecutor` running in the Java Virtual Machine (including step-level `TRACE` execution mode, deterministic `GlobalVars.rand` reset across daemon runs, shared state-dump formatting, and zero `javac` warnings).

> [!NOTE]
> For compiler pipeline passes, syntax subset tables, and CLI usage, see [compiler.md](compiler.md).

---

## 3. Decompiler Subsystem (MLog → Python DSL)

The reverse decompiler reconstructs high-level, human-readable Python DSL from flat MLog instructions across 5 hardened phases:

1. **Phase 1: Line Parsing & CFG Reconstruction (`mlog/decompiler/parser.py`, `mlog/decompiler/cfg.py`)**:
   Parses raw MLog into `MlogInstruction` objects, identifies basic block leaders (entry, jump targets, post-jump instructions), and builds a directed Control Flow Graph (CFG) with Fallthrough, Conditional, and Unconditional edges.

2. **Phase 2: Structured Control Flow (`mlog/decompiler/structurer.py`, `mlog/decompiler/structured_ir.py`)**:
   Computes dominance frontiers and immediate dominators. Detects natural loop back-edges to reconstruct `WhileNode`, branching trees (`IfNode`, `elif`, `else`), and scoped loop exits (`BreakNode`, `ContinueNode`).
   *Fallback*: Irreducible CFG loops and computed jumps fall back safely to `UnstructuredNode`.

3. **Phase 3: Expression & Dataflow Recovery (`mlog/decompiler/dataflow.py`, `mlog/decompiler/expression.py`, `mlog/decompiler/naming.py`)**:
   Performs scoped Use-Def analysis to detect single-use compiler temporary variables (`__tmp0`) and collapses them into compound expression trees (`BinaryOpNode`, `UnaryOpNode`, `CallNode`). Preserves multi-use variables to protect program semantics.
   A single-use temporary feeding a plain `OPERAND` of a raw instruction is also folded into the recovered expression, gated by `semantics.is_safe_inline_expression` so comparisons, booleans, calls, and control-flow opcodes are never rewritten. Temporaries that must be preserved (multi-use, or side-effect ordered) are renamed to valid DSL identifiers (`tmp_val_N`) by `naming.py`, keeping the `MLog → Python → MLog` round-trip recompilable.

4. **Phase 4: Function & Procedure Recovery (`mlog/decompiler/function_analyzer.py`, `mlog/decompiler/function_ir.py`)**:
   Analyzes whole-program CFGs to identify calling conventions (`jump`, `set @counter`, return address handling). Reconstructs `FunctionDef`, `CallNode`, and `ReturnNode` structures while preserving global variables.

5. **Phase 4.5 & 5: Source Mapping & Semantic Argument Recovery (`mlog/decompiler/sourcemap.py`, `mlog/decompiler/semantics.py`, `mlog/decompiler/content_resolver.py`, `mlog/decompiler/dsl_symbols.py`)**:
   Tracks instruction provenance throughout all transformations. Classifies tokens into 6 distinct semantic roles using the Single Source of Truth, ensuring physical hardware links (`"cell1"`, `"display1"`) are emitted as string literals rather than bare undefined Python variables, and optionally resolves unambiguous `@` tokens to `mlog.content` paths when `content_aware=True`.

> [!NOTE]
> For detailed decompiler passes, see [decompiler.md](decompiler.md). For dedicated specifications, see [source-mapping.md](source-mapping.md) and [semantic-arguments.md](semantic-arguments.md).

---

## 4. Package Layout, Content Stack & SSOT Architecture

- **Canonical Package (`mlog/`) & Mirror (`src/`)**: `mlog/` is the canonical packaged implementation shipped in wheels and sdists (`MANIFEST.in` prunes `src/` so neither wheels nor sdists ship `src/` paths; PEP 561 `py.typed`, zero runtime dependencies). `src/` provides a backward-compatibility forwarding shim (`src/__init__.py` maps `src.<mod>` → `mlog.<mod>` in `sys.modules`) alongside byte-for-byte synchronized source mirrors (`48/50` common files identical, `src/mlog.py == mlog/__init__.py`), enforced automatically in CI via `tests/test_mirror_parity.py` (`TestMirrorParity`) and `tools/verify_ci_fast_hygiene.py`. Changes to `mlog/` modules must keep `src/` mirrors synchronized.
- **Single Source of Truth (SSOT)**:
  - **`mlog/metadata.py`** (mirrored in `src/metadata.py`): Defines `INTRINSICS`, `DSL_SYMBOLS`, `MLOG_EXPORTS` (`150` symbols), parameter limits, argument signatures, and generates all `7` protected `.pyi` stubs via `python -m mlog.metadata`.
  - **`mlog/mlog_registry.py`** & **`mlog/mlog_registry_data.py`**: Property enums and opcode metadata extracted from Mindustry `v160.7` Java sources (`LAccess`, `LUnitControl`, `LogicOp`, `Items`, `Liquids`, `Units`, etc.).
- **Static Content & Analysis Subsystems**:
  - **`mlog/content/`**: Static Mindustry `v160.7` content database (`items`, `liquids`, `blocks`, `units`, `status_effects`, `sectors`, `planets`, `weathers`, `teams`, `unit_commands`, `unit_stances`) and relationship queries.
  - **`mlog/content_analyzer.py`**, **`mlog/content_validator.py`**, **`mlog/content_dataflow.py`**, **`mlog/content_explain.py`**, **`mlog/content_cache.py`**: Static content dependency discovery, relationship validation, opt-in flow-sensitive and cross-module interprocedural analysis, provenance DAG explanations, and hardened persistent caching (`json` `split-v1` / `sqlite` WAL) with narrowed exception handling (distinguishing expected parse/I/O/corrupt-cache failures from internal programming errors).
- **Hybrid Array Subsystem (`mlog/beta/`)**: Dual-backend `LocalArray` (in-register) and `BlockArray` (hardware memory block) unified under `mlog.beta.Array` ([ADR-005](adr/0005-p9-p12-hybrid-array-architecture.md)).

---

## 5. Core Operational Principles

1. **Zero Guessing**: If a control flow structure or expression tree cannot be proven mathematically via dominance or Use-Def chains, fall back to safe unstructured representations (`UnstructuredNode`, explicit assignments) rather than inventing speculative code.
2. **Deterministic Round-Trip**: Code compiled to MLog and decompiled back must retain semantic equivalence and recompile cleanly.
3. **Semantic Isolation**: Never modify compiler semantics to accommodate decompiler quirks. The compiler defines the canonical DSL specification.
