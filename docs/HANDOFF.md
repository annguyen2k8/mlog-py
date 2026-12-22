# Handoff: Milestones G, H, I, J & K — Frontend, Lexical Scope, Lowering, Intrinsics & Optimizer

- **Updated**: 2026-12-22
- **Status**: Verified and finalized for commit on `main` (Milestones G, H, I, J, & K)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Repository / Branch**: `main` tracking `origin/main` (`https://github.com/annguyen2k8/mlog-py`)
- **Base Commit**: `0a7e914c4f20cbe09e178ee21d84255b1b750bd3` (`feat(decompiler): complete control-flow and frontend optimization milestones`)
- **Artifact Inclusion**: `docs/COMPILER_PERFORMANCE_AUDIT.md` (pre-milestone roadmap referenced by Milestones A–E) inspected and included in repository history alongside Milestones G–K.

---

## 1. Goal & Summary

1. **Milestone G (Preserved in Working Tree)**:
   - **G1 — `ASTValidator` Direct Dispatch** ([`docs/MILESTONE_G_AST_VALIDATION.md`](MILESTONE_G_AST_VALIDATION.md)): Replaced `ast.NodeVisitor.visit()` / `generic_visit()` reflection in `mlog/parser.py` (`src/parser.py`) with direct `type(node)` dispatch (`-84.6%` validator time on `large_branchy`), preserving all diagnostics and `optimize=False` default.
   - **G2 — DSL Symbol Export Correctness** ([`docs/MILESTONE_G_DSL_SYMBOLS.md`](MILESTONE_G_DSL_SYMBOLS.md)): Separated `DSL_SYMBOLS` from `MLOG_EXPORTS` in `mlog/metadata.py` (`src/metadata.py`) and updated `mlog/decompiler/dsl_symbols.py` (`src/decompiler/dsl_symbols.py`) for user function/variable shadowing.
   - **G3 — Multi-Latch Loop Investigation** ([`docs/MILESTONE_G_DSL_SYMBOLS.md`](MILESTONE_G_DSL_SYMBOLS.md)): Confirmed dynamic-step `for i in range(start, stop, step)` with nested `continue` must retain the `UnstructuredNode` fallback and complete `SourceMap`.
2. **Milestone H (Preserved in Working Tree)**:
   - **H1–H4 — `SourceMapEmitter` DSL Import Parity** ([`docs/MILESTONE_H_SOURCEMAP.md`](MILESTONE_H_SOURCEMAP.md)): Fixed missing `rendered_body` propagation in `SourceMapEmitter.emit_program()` under `content_aware=False` and shadowed `content`, audited `SourceMap` line shifting and coverage, and added 10 regression + 2 JVM tests.
3. **Milestone I (Preserved in Working Tree)** ([`docs/MILESTONE_I_LEXICAL_SCOPE.md`](MILESTONE_I_LEXICAL_SCOPE.md)):
   - **I1/I2 — Lexical-Scope-Aware DSL Resolution (`mlog/decompiler/dsl_symbols.py`, `src/decompiler/dsl_symbols.py`)**: Added `_LexicalScope` LEGB stack and per-scope `_collect_scope_defined_vars()` so function parameters/locals no longer leak across scopes.
   - **I4 — `SourceMapEmitter.emit_program()` Single-Pass Emission (`mlog/decompiler/sourcemap.py`, `src/decompiler/sourcemap.py`)**: Eliminated duplicate body rendering and AST parsing passes (`-42.4%` to `-48.2%` runtime).
4. **Milestone J (Preserved in Working Tree)** ([`docs/MILESTONE_J_COMPILER_LOWERING.md`](MILESTONE_J_COMPILER_LOWERING.md)):
   - **Lowering & Allocation Optimizations (`mlog/ir.py`, `src/ir.py`, `mlog/compiler.py`, `src/compiler.py`)**: Added `slots=True` to `IRNode` hierarchy, `_TMP_NAMES`, direct AST traversals, unified `_array_constructor_kind()`, `_NAMESPACE_METHOD_MAP`, deferred `self.loc()`, and leaf operand fast-paths (`-21.0%` to `-56.4%` `Compiler.compile` time).
5. **Milestone K — Intrinsic Dispatch Correctness & Optimizer Profiling**:
   - **K1/K2 — Safe Intrinsic vs User-Function Resolution (`mlog/parser.py`, `src/parser.py`, `mlog/compiler.py`, `src/compiler.py`)** ([`docs/MILESTONE_K_INTRINSICS.md`](MILESTONE_K_INTRINSICS.md)): Resolved `def raw(...)` and `def len(...)` interception in `compile_expr()`, `compile_assignment()`, `compile_stmt()`, `format_intrinsic_arg()`, `_pure_expr_cost()`, and `ASTValidator.visit_Call()`; explicitly rejected nested/conditional `def`, parameter-call shadowing, keyword arguments on user functions, and shadowed `unpackcolor`/`ulocate`/namespace calls while preserving built-in `raw(...)` and `raw = raw("@time")` semantics.
   - **K3/K4 — `IROptimizerPipeline` Profiling & Targeted Optimization (`mlog/optimizer.py`, `src/optimizer.py`)** ([`docs/MILESTONE_K_OPTIMIZER_PROFILE.md`](MILESTONE_K_OPTIMIZER_PROFILE.md)): Eliminated redundant Phase 1 `SingleUseTempPropagationPass` re-runs after `JumpThreadingPass`-only changes (`need_temp_pass`), deferred `_compute_basic_block_ids()` and IR list copying, specialized `analyze_liveness()` for `__tmpN` without `_get_ir_defs_uses()` / `_is_literal_or_constant_token()`, merged `build_ir_cfg()` into a single pass, added `_KNOWN_TMP_NAMES` and `type(instr) is ...` dispatch, cutting `IROptimizerPipeline` time by **-38.3% to -57.1%** (`large_branchy` `32.12 -> 13.79 ms`, `temp_heavy_30` `11.82 -> 5.62 ms`, `func_heavy_10fn` `2.55 -> 1.41 ms`) and `cProfile` calls by **-53.3% to -72.0%**.

---

## 2. Changed & Created Files

- **Milestone K Implementation (`mlog/` & `src/` byte-for-byte synchronized)**:
  - `mlog/parser.py`, `src/parser.py` (intrinsic/function/parameter/nested-def validation)
  - `mlog/compiler.py`, `src/compiler.py` (safe intrinsic vs user-function dispatch)
  - `mlog/optimizer.py`, `src/optimizer.py` (`IROptimizerPipeline` & liveness/CFG optimizations)
- **Milestone G, H, I & J Implementation (preserved, `mlog/` & `src/` synchronized)**:
  - `mlog/ir.py`, `src/ir.py`
  - `mlog/metadata.py`, `src/metadata.py`
  - `mlog/decompiler/dsl_symbols.py`, `src/decompiler/dsl_symbols.py`
  - `mlog/decompiler/sourcemap.py`, `src/decompiler/sourcemap.py`
- **Tests & Runner**:
  - [`tests/test_milestone_g_frontend.py`](../tests/test_milestone_g_frontend.py), [`tests/test_milestone_g_dsl_symbols.py`](../tests/test_milestone_g_dsl_symbols.py), [`tests/test_milestone_g_jvm.py`](../tests/test_milestone_g_jvm.py)
  - [`tests/test_milestone_h_sourcemap.py`](../tests/test_milestone_h_sourcemap.py), [`tests/test_milestone_h_jvm.py`](../tests/test_milestone_h_jvm.py)
  - [`tests/test_milestone_i_lexical_scope.py`](../tests/test_milestone_i_lexical_scope.py), [`tests/test_milestone_i_jvm.py`](../tests/test_milestone_i_jvm.py)
  - [`tests/test_milestone_j_lowering.py`](../tests/test_milestone_j_lowering.py), [`tests/test_milestone_j_jvm.py`](../tests/test_milestone_j_jvm.py)
  - [`tests/test_milestone_k_intrinsics.py`](../tests/test_milestone_k_intrinsics.py) (9 tests)
  - [`tests/test_milestone_k_optimizer.py`](../tests/test_milestone_k_optimizer.py) (6 tests)
  - [`tests/test_milestone_k_jvm.py`](../tests/test_milestone_k_jvm.py) (4 JVM tests)
  - [`run_tests.py`](../run_tests.py) (registered `test_milestone_g_jvm` through `test_milestone_k_jvm` in `JVM_TEST_MODULES`)
- **Documentation**:
  - [`docs/MILESTONE_G_AST_VALIDATION.md`](MILESTONE_G_AST_VALIDATION.md), [`docs/MILESTONE_G_DSL_SYMBOLS.md`](MILESTONE_G_DSL_SYMBOLS.md)
  - [`docs/MILESTONE_H_SOURCEMAP.md`](MILESTONE_H_SOURCEMAP.md), [`docs/MILESTONE_I_LEXICAL_SCOPE.md`](MILESTONE_I_LEXICAL_SCOPE.md)
  - [`docs/MILESTONE_J_COMPILER_LOWERING.md`](MILESTONE_J_COMPILER_LOWERING.md)
  - [`docs/MILESTONE_K_INTRINSICS.md`](MILESTONE_K_INTRINSICS.md), [`docs/MILESTONE_K_OPTIMIZER_PROFILE.md`](MILESTONE_K_OPTIMIZER_PROFILE.md)
  - [`docs/HANDOFF.md`](HANDOFF.md), [`.agents/memory/handoff.md`](../.agents/memory/handoff.md)
  - [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) (pre-milestone compiler performance audit referenced by Milestones A–E)

---

## 3. Test & Verification Results

*(Verified during final Milestones G–K review)*

- `python3 tools/build_harness.py --test` → **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 -m unittest tests/test_agent_memory.py tests/test_milestone_{g,h,i,j,k}*.py -v` → **73 / 73 Pass** (`9.760s`; 6 agent-memory + 67 Milestone G–K unit & JVM tests)
- `mlog/` ↔ `src/` module mirror byte-for-byte check (`diff -rq -x '__pycache__' mlog src`) → **Pass** (`0` code diffs; `mlog.pyi` ↔ `src/mlog.pyi` identical)
- `python3 run_tests.py --all` → **2097 / 2097 Pass** (`0` skipped, `0` failures, `0` errors, `610.86s`)
- `python3 run_tests.py --fast` → re-verified after final handoff doc updates (`1394 / 1394 Pass`)

---

## 4. Remaining Limitations & Recommended Next Milestone

- **Remaining Limitations**:
  - `def raw(...):` shadows the unqualified built-in `raw(...)` escape hatch module-wide (no `mlog.raw(...)` or `import ... as ...` aliasing exists for `raw`).
  - `is_content_shadowed()` remains program-wide in the decompiler, and `_DSLSymbolASTVisitor` retains `ast.NodeVisitor.generic_visit()`.
  - `IROptimizerPipeline` still scans operands once in `SingleUseTempPropagationPass` and once for `__tmpN` in `analyze_liveness()` (required for standalone pass calls; `~19%–30%` of `optimize=True` total compile time), while C `ast.parse()` remains the largest single stage under `optimize=False`.
- **Recommended Next Milestone (Milestone L)**:
  - Address **lexical `is_content_shadowed()` scoping** (`mlog/decompiler/content_resolver.py`) and **`_DSLSymbolASTVisitor` direct `type(node)` dispatch** (`mlog/decompiler/dsl_symbols.py`), mirrored to `src/decompiler/`.
