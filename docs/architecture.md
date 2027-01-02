# mlog-py System Architecture

This document describes the unified architecture of `mlog-py`, encompassing the **Python → MLog compiler**, the **MLog → Python DSL decompiler**, and the **static content analysis & Mindustry ecosystem CLI**.

> [!NOTE]
> Canonical source files live under `mlog/`. The `src/` tree is an automated byte-identical mirror maintained by `tools/sync_src_mirror.py` (verified in CI).

---

## 1. High-Level System Overview

`mlog-py` is a bidirectional translation framework between a strongly-typed subset of Python and vanilla Mindustry Logic (`mlog`, targeting Mindustry v8 `v160.9`):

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
            (Opt-in -O)    │                                │ (Provenance)
                           ▼                                │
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
            validator.py   │                                │ dataflow.py
            (Grammar Check)│                                │ (Use-Def Chains)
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

The forward compiler translates a verified Python subset into canonical MLog instructions:

1. **AST Parsing & Whitelist Validation (`mlog/parser.py`)**:
   Parses Python source using `ast.parse` and rejects unsupported language features (`classes` other than `IntEnum`/`IntFlag`, dynamic collections, comprehensions, `try/except`) with exact line and column locations.

2. **Control Flow, Typed Arrays & Expression Lowering (`mlog/compiler.py`, `mlog/_compiler_*.py`, `mlog/arrays.py`, `mlog/allocator.py`)**:
   Runs compile-time constant folding (`_compiler_constfold.py`), `-D` define overrides, `static_assert`, `IntEnum`/`IntFlag`, `ConstTable`, and hardware-honest typed arrays (`_compiler_arrays.py`, ADR-007). Lowers AST nodes into symbolic IR (`IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`), emits compiler temporaries (`__tmp0`, `__tmp1`), and lowers short-circuit boolean conditions (`and`, `or`, `not`) and chained comparisons.

3. **Opt-In IR Optimization (`mlog/optimizer.py`)**:
   Defaults to `optimize=False` (`PassThroughOptimizer`) to guarantee deterministic 1:1 lowering. Under `optimize=True` (`-O`), `IROptimizerPipeline` runs safe IR passes (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `JumpThreadingPass`, `FallthroughJumpEliminationPass`, `UnreachableCodeEliminationPass`, and bitset-backed `TempRegisterReusePass`).

4. **Two-Pass Address Resolution (`mlog/emitter.py`)**:
   - **Pass 1**: Traverses the IR list to map every `IRLabel` to its instruction address without consuming instruction slots (labels occupy 0 slots).
   - **Pass 2**: Resolves symbolic label targets into 0-indexed numeric jump addresses.

5. **Static Grammar & Resource Validation (`mlog/validator.py`)**:
   Validates opcode bounds, argument counts, 1,000 instruction limit, 500 jump limit, 16-token line limit, and 64-byte UTF-8 hardware link name limits.

6. **Engine Verification Harness (`mlog/mindustry_validator.py`, `tools/harness/MindustryHarness.java`)**:
   Verifies emitted mlog bytecode against Mindustry `v160.9`'s live `LParser`, `LAssembler`, `LExecutor`, and `Schematics` running in the Java Virtual Machine.

> [!NOTE]
> For compiler pipeline passes, syntax subset tables, typed arrays, and CLI usage, see [compiler.md](compiler.md).

---

## 3. Decompiler Subsystem (MLog → Python DSL)

The reverse decompiler reconstructs high-level, human-readable Python DSL from flat MLog instructions across 5 hardened phases:

1. **Phase 1: Line Parsing & CFG Reconstruction (`mlog/decompiler/parser.py`, `mlog/decompiler/cfg.py`)**:
   Parses raw MLog into `MlogInstruction` objects, identifies basic block leaders (entry, jump targets, post-jump instructions), and builds a directed Control Flow Graph (CFG) with Fallthrough, Conditional, and Unconditional edges.

2. **Phase 2: Structured Control Flow (`mlog/decompiler/structurer.py`, `mlog/decompiler/_structurer_*.py`, `mlog/decompiler/structured_ir.py`)**:
   Computes dominance frontiers and immediate dominators. Detects natural loop back-edges to reconstruct `WhileNode`, branching trees (`IfNode`, `elif`, `else`), and scoped loop exits (`BreakNode`, `ContinueNode`).
   *Fallback*: Irreducible CFG loops and computed jumps fall back safely to `UnstructuredNode`.

3. **Phase 3 & 3.5: Expression, Dataflow & Reserved-Identifier Recovery (`mlog/decompiler/dataflow.py`, `mlog/decompiler/expression.py`, `mlog/decompiler/naming.py`)**:
   Performs scoped Use-Def analysis to detect single-use compiler temporary variables (`__tmp0`) and collapses them into compound expression trees (`BinaryOpNode`, `UnaryOpNode`, `CallNode`). Preserves multi-use variables to protect program semantics.
   A single-use temporary feeding a plain `OPERAND` of a raw instruction is also folded into the recovered expression, gated by `semantics.is_safe_inline_expression` so comparisons, booleans, calls, and control-flow opcodes are never rewritten. Temporaries that must be preserved (multi-use, or side-effect ordered) are renamed to valid DSL identifiers (`tmp_val_N`) by `naming.py`, keeping the `MLog → Python → MLog` round-trip recompilable.

4. **Phase 4: Function & Procedure Recovery (`mlog/decompiler/function_analyzer.py`, `mlog/decompiler/function_ir.py`)**:
   Analyzes whole-program CFGs to identify calling conventions (`jump`, `set @counter`, return address handling). Reconstructs `FunctionDef`, `CallNode`, and `ReturnNode` structures while preserving global variables.

5. **Phase 4.5 & 5: Source Mapping & Semantic Argument Recovery (`mlog/decompiler/sourcemap.py`, `mlog/decompiler/semantics.py`, `mlog/decompiler/content_resolver.py`)**:
   Tracks instruction provenance throughout all transformations. Classifies tokens into 6 distinct semantic roles using the Single Source of Truth, ensuring physical hardware links (`"cell1"`, `"display1"`) are emitted as string literals rather than bare undefined Python variables, and optionally resolving unambiguous `@tokens` to `mlog.content.*` under `content_aware=True`.

> [!NOTE]
> For detailed decompiler passes, see [decompiler.md](decompiler.md). For dedicated specifications, see [source-mapping.md](source-mapping.md) and [semantic-arguments.md](semantic-arguments.md).

---

## 4. Content Analysis & Mindustry Ecosystem Subsystems

Beyond core compilation and decompilation, `mlog-py` ships pure-stdlib tooling built on the same SSOT metadata:

- **Content Registry & Static Dataflow (`mlog/content/`, `mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/content_dataflow.py`, `mlog/_content_dataflow_*.py`, `mlog/content_cache.py`)**:
  Extracts official Mindustry `v160.9` content IDs (`items`, `liquids`, `blocks`, `units`, `statuses`, `teams`, `weathers`) and runs intra-/inter-procedural static dependency analysis and validation with persistent JSON/SQLite caching.
- **Unified Project Checker (`mlog/checker.py`, `mlog check`)**:
  Combines compilation checks, `.mlog` syntax validation, content validation, and processor resource budgets (`1,000` instructions, `500` jumps, `64-byte` link names) with text, JSON, and SARIF 2.1.0 outputs.
- **Real JVM Execution & Debug Runner (`mlog/runner.py`, `mlog run`)**:
  Executes `.py` and `.mlog` programs on the live Mindustry `v160.9` JVM harness with `--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer`/`draw` inspection, and JSON trace output.
- **Pure-Python Schematic Exporter (`mlog/schematic.py`, `mlog schematic`, `mlog compile --msch`)**:
  Encodes and decodes Mindustry `.msch` binary files and clipboard-ready Base64 schematic strings using only Python stdlib (`zlib`, `struct`, `base64`, `json`), with automatic link inference and non-overlapping 2D tile layout via `SchematicBuilder`.
- **Automated Mirror Sync (`tools/sync_src_mirror.py`)**:
  Synchronizes canonical `mlog/` sources and `.pyi` stubs to the `src/` compatibility mirror (`--write`) and verifies byte-for-byte parity in CI (`--check`).

---

## 5. Single Source of Truth (SSOT) Architecture

All instruction signatures, opcode rules, enum definitions, and type stubs originate from centralized authorities:

- **`mlog/metadata.py`**: Defines `INTRINSICS`, parameter limits, argument signatures, and generates the 7 auto-generated `.pyi` stubs (`python -m mlog.metadata`).
- **`mlog/mlog_registry.py` & `mlog/mlog_registry_data.py`**: Contains property enums extracted directly from Mindustry Java sources (`LAccess`, `LUnitControl`, `LogicOp`, `Items`, `Liquids`, `Units`, etc.).
- **`mlog/content/`**: Extracted `v160.9` content objects and native `logic_id` mappings used by typed arrays, content validation, and `content_aware` decompilation.
- **Hand-maintained `.pyi` stubs**: `mlog/arrays.pyi`, `mlog/beta/__init__.pyi`, and `mlog/decompiler/__init__.pyi` (type-checked in CI alongside `mypy mlog`).

Both compiler and decompiler query this SSOT to validate properties and determine argument roles.

---

## 6. Core Operational Principles

1. **Zero Guessing**: If a control flow structure or expression tree cannot be proven mathematically via dominance or Use-Def chains, fall back to safe unstructured representations (`UnstructuredNode`, explicit assignments) rather than inventing speculative code.
2. **Deterministic Round-Trip**: Code compiled to MLog and decompiled back must retain semantic equivalence and recompile cleanly.
3. **Semantic Isolation**: Never modify compiler semantics to accommodate decompiler quirks. The compiler defines the canonical DSL specification.
