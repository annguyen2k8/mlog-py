# Handoff: Milestone F — Control-Flow Completion & Compiler Frontend Profiling (with Milestones D & E Preserved)

- **Updated**: 2026-12-21
- **Status**: Done (Milestones D and E preserved; Milestone F1 + F2 implemented & verified green: `2030/2030` full suite, `689/689` JVM tier)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Repository / Branch**: `main` (HEAD `d3111f1` Milestone C; Milestones D, E, and F remain uncommitted on working tree; pre-existing untracked `docs/COMPILER_PERFORMANCE_AUDIT.md` preserved)

---

## 1. Goal & Summary

Completed **Milestone F** across two workstreams on top of the preserved uncommitted **Milestone D** and **Milestone E** changes, keeping public APIs unchanged, keeping `optimize=False` as default, and preserving `mlog/` ↔ `src/` mirror parity:

- **F1 — Safe Nested `continue` Reconstruction & Return-Expression Simplification** ([`docs/MILESTONE_F_CONTROL_FLOW.md`](MILESTONE_F_CONTROL_FLOW.md)):
  - Evaluated `ForNode` vs `WhileNode` + verified latch-epilogue emission and chose `WhileNode` with `_LoopLatchPlan` because MLOG `compile_for` allows loop-variable reassignment, mutable `stop` bounds, and post-loop reads of `i` that diverge from Python `range()` semantics.
  - Extended `CFGStructurer` (`mlog/decompiler/structurer.py` / `src/decompiler/structurer.py`) to reconstruct nested inner-`if` `continue` jumps targeting a single-latch loop epilogue (`op add i i step`), emit bottom exit checks (`if not C: break`) before `continue` on bottom-tested `while True:` loops, avoid false `else` creation on deferred-else nested `continue` patterns, and enforce an **address-preservation guard** (`_allow_epilogue_continue = False` re-structure when any `UnstructuredNode` remains in the region).
  - Updated `FunctionAnalyzer` (`mlog/decompiler/function_analyzer.py` / `src/decompiler/function_analyzer.py`) to detect `retval_var` via `get_instruction_dest_var()` and safely fold adjacent `__retval_<fn> = expr; return` (`AssignNode` / `CallNode`) into `return expr` without removing non-adjacent or cross-function assignments.
- **F2 — `SourceLocation` & `ConstantFolder` Profiling and Optimization** ([`docs/MILESTONE_F_COMPILER_PERFORMANCE.md`](MILESTONE_F_COMPILER_PERFORMANCE.md)):
  - Independently profiled `SourceLocation`/`get_loc` (`1,440` calls / `0.401s` in `30x large_branchy`) and `ConstantFolder` (`14.382 ms` single-run / `32.1%` cumtime via `ast.NodeTransformer.generic_visit` and `66.7%–72.3%` leaf/operator visits).
  - Added `slots=True` to `SourceLocation`, fast attribute extraction with `AttributeError` fallback to `get_loc()`, lazy/scoped `self.loc()` calls in `Compiler.compile_expr()`, `format_constant()`, `compile_condition()`, and removed dead `self.loc(arg)` in `format_intrinsic_arg()`.
  - Replaced `ast.NodeTransformer.generic_visit` in `ConstantFolder` with direct `type(node)` dispatch (`_fold_stmts`, `_fold_stmt`, `_fold_expr`), fast `_make_const_node()`, and fast `_extract_const_val()`, while preserving full `ast.NodeTransformer` visitor compatibility and Mindustry v160.7 arithmetic/truthiness semantics.

---

## 2. Implemented Changes

- **F1 (`mlog/decompiler/structurer.py`, `mlog/decompiler/function_analyzer.py` & `src/decompiler/` mirrors)**:
  - Added `_LoopLatchPlan`, `_build_loop_latch_plan()`, `_emit_continue_with_plan()`, `_allow_epilogue_continue` address-preservation guard, multi-level outer-epilogue `UnstructuredNode` detection, and `Pattern C` loop-target deferred-else fallback in `CFGStructurer`.
  - Updated `FunctionAnalyzer._analyze_candidate_parameters_and_returns()` and added `_fold_retval_returns()`.
- **F2 (`mlog/errors.py`, `mlog/parser.py`, `mlog/compiler.py` & `src/` mirrors)**:
  - `@dataclass(frozen=True, slots=True)` on `SourceLocation`.
  - Fast coordinate extraction in `get_loc()` with `getattr` fallback.
  - Direct type-dispatched `ConstantFolder`, `_make_const_node()`, `_extract_const_val()`, and scoped/lazy `self.loc()` in `Compiler`.
- **Tests & Documentation**:
  - Added [`tests/test_milestone_f_decompiler.py`](../tests/test_milestone_f_decompiler.py) (11 unit tests), [`tests/test_milestone_f_frontend_perf.py`](../tests/test_milestone_f_frontend_perf.py) (7 unit tests), and [`tests/test_milestone_f_jvm.py`](../tests/test_milestone_f_jvm.py) (4 Mindustry `v160.7` JVM differential tests, registered in [`run_tests.py`](../run_tests.py)).
  - Created [`docs/MILESTONE_F_CONTROL_FLOW.md`](MILESTONE_F_CONTROL_FLOW.md) and [`docs/MILESTONE_F_COMPILER_PERFORMANCE.md`](MILESTONE_F_COMPILER_PERFORMANCE.md).

---

## 3. Key Benchmark & Verification Results

- **F2 Compile Speedups (`5` warmups, `25` runs median)**:
  - `large_branchy`: `optimize=False` `50.891 -> 34.028 ms (-33.1%)`; `optimize=True` `69.920 -> 45.318 ms (-35.2%)`; `ConstantFolder` `-79.3%`; `get_loc` calls `1,440 -> 540 (-62.5%)`.
  - `temp_heavy_30`: `optimize=False` `15.225 -> 9.229 ms (-39.4%)`; `ConstantFolder` `-85.7%`; `get_loc` calls `486 -> 242 (-50.2%)`.
  - `func_heavy_10fn`: `optimize=False` `11.443 -> 8.121 ms (-29.0%)`; `ConstantFolder` `-80.2%`; `get_loc` calls `284 -> 154 (-45.8%)`.
  - `enum_heavy_50`: `optimize=False` `5.689 -> 2.946 ms (-48.2%)`; `ConstantFolder` `-98.4%`.
- **Verification Suites**:
  - Mirror sync (`mlog/` ↔ `src/` diff check) -> **Pass**
  - `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
  - `python3 tests/test_agent_memory.py` -> **Pass** (`6/6`)
  - `python3 run_tests.py --jvm` -> **689 / 689 Pass** (`0` skipped, `0` failures, `0` errors, `236.21s`)
  - `python3 run_tests.py --all` -> **2030 / 2030 Pass** (`0` skipped, `0` failures, `0` errors, `430.96s`)

---

## 4. Remaining Limitations & Recommended Next Milestone

- **Remaining Limitations**:
  - Dynamic-step `for i in range(a, b, step)` with nested `continue` remains `UnstructuredNode` because `compile_for` emits a multi-latch loop.
  - Programs mixing structured loops with `UnstructuredNode` fallbacks intentionally suppress epilogue duplication so raw numeric `jump(addr, ...)` targets stay exact.
- **Recommended Next Milestone (Milestone G)**:
  - Evaluate direct type-dispatched child traversal in `ASTValidator` (`mlog/parser.py`) to cut the remaining `ast.iter_fields` reflection overhead, investigate multi-latch dynamic-step `range()` structuring if needed, and fix `dsl_symbols.py` user-function `main` import collision.
