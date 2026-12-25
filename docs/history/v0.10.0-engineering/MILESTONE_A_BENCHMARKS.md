# Milestone A — Compiler Codegen Optimization & Verification Report

- **Date**: 2026-12-20
- **Baseline HEAD**: `f976559` (`main`, tracking `origin/main`)
- **Target Runtime**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Test Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **Status**: Reviewed and all verification gates passing (`1893/1893` full suite, `660/660` JVM tier).

---

## 1. Architecture & Implementation Decisions

Milestone A implements the two lowest-risk, highest-impact codegen optimizations identified in [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md):

### A1 — `BlockArray.fill()` Post-Test Loop & Inline Constant Bound
- **Location**: `mlog/compiler.py:1712–1726` (synced byte-for-byte to `src/compiler.py`).
- **Change**:
  - `arr.size <= 4` continues to unroll directly into `write` instructions (0 jumps, 0 loops).
  - `arr.size > 4` (`size >= 5` is statically guaranteed non-empty and `base_offset + size <= 512`) now emits a pure post-test loop with an inline literal bound (`end_addr = str(arr.base_offset + arr.size)`), eliminating the pre-entry guard, the unconditional backward jump, and the extra `end_var` temporary register:
    ```mlog
    set __tmp0 <start_addr>
    fill_loop:
    write <val> <block> __tmp0
    op add __tmp0 __tmp0 1
    jump fill_loop lessThan __tmp0 <end_addr>
    ```
  - `fill_arg` is still evaluated once before the loop (`val = self.compile_expr(fill_arg)`).

### A2 — Direct-Target Code Generation
- **Location**: `mlog/compiler.py` (`_expr_may_read_var`, `ast.BoolOp`, user function `compile_call`, `compile_return`), synced byte-for-byte to `src/compiler.py`.
- **Changes**:
  1. **`compile_return()`**: Passes `target_dest=f"__retval_{fn_name}"` to `self.compile_expr(node.value, target_dest=retval_var)`, eliminating `op ... __tmp0 ...; set __retval_fn __tmp0` and `set __tmp0 __retval_inner; set __retval_outer __tmp0`.
  2. **Value-context `BoolOp` (`and` / `or`)**:
     - Compiles each operand directly into `accum` (`self.compile_expr(val, target_dest=accum)`), eliminating the per-operand `set accum __tmpK` copy.
     - Uses `accum = target_dest` directly **only when** `target_dest is not None`, `not target_dest.startswith("@")` (protects `@counter` and special registers), and `not any(self._expr_may_read_var(v, target_dest) for v in expr.values[1:])`.
  3. **User-defined function call arguments**:
     - Evaluates arguments left-to-right.
     - If any remaining argument `args[idx + 1:]` may read `param_name` (`_expr_may_read_var`), evaluates `arg_expr` into a fresh temporary `tmp_arg` and defers `IRSet(to=param_name, from_=tmp_arg)` until all arguments have been evaluated (preventing premature parameter clobbering on aliased calls such as `diff(b + 1, a + 2)` or `diff(b, a)`).
     - If `arg_expr` is `ast.Name(id=param_name)` and not aliased by later arguments, validates the name via `format_name()` and skips the redundant self-copy `set p p`.
     - Otherwise compiles `arg_expr` directly into `target_dest=param_name`.

---

## 2. Semantic Guarantees & CRIT-02 Aliasing Handling

- **CRIT-02 (`BoolOp` & `LocalArray` target corruption)**: `_expr_may_read_var(expr, var_name)` walks `expr` via `ast.walk()` and returns `True` if `var_name` appears as an `ast.Name`, if a `LocalArray` `ast.Subscript` maps to `var_name` (e.g. `arr[0]` when `target_dest == "arr_0"`), or if `expr` contains a call to any user-defined function or `raw()` (which could read global `var_name`). Whenever `values[1:]` may read `target_dest`, `BoolOp` falls back to a fresh temporary `accum` and copies `accum` to `target_dest` at `boolop_end`.
- **Special register protection**: `Vars.counter = a and b` (`target_dest == "@counter"`) never uses `@counter` as `accum`, preventing premature jumps on intermediate operand results.
- **Call-argument evaluation order & aliasing**: Deferring aliased parameter writes until after all arguments are evaluated fixes pre-existing left-to-right clobbering on swapped/aliased arguments (verified on Mindustry `v160.7` JVM: `diff(b + 1, a + 2)` returns `31.0`, not `34.0`).
- **Short-circuit & recursion**: Short-circuit jump structure in `BoolOp` is unchanged; recursive user function calls remain strictly rejected at compile time per ADR-003.

---

## 3. Before / After Benchmark Comparisons (Mindustry v160.7 JVM)

All benchmarks were executed with identical workloads and harness settings (`ipt = 8` instructions/tick) before and after Milestone A on real Mindustry `v160.7` `LExecutor`.

### A1 — `BlockArray.fill()` Workloads

| Workload | Metric | Baseline (`f976559`) | Milestone A | Delta | Equiv |
| :--- | :--- | ---: | ---: | :---: | :---: |
| `array_block_fill_64` | Static Instrs | 18 | 16 | **-11.1%** | `True` |
| (`BlockArray("cell1", 64)` + loop) | Jumps | 4 | 3 | **-25.0%** | `True` |
| | Unique `__tmp` | 4 | 3 | **-25.0%** | `True` |
| | JVM Steps | 391 | 325 | **-16.9%** | `True` |
| | JVM Ticks | 49 | 41 | **-16.3%** | `True` |
| `array_bank_fill_256` | Static Instrs | 8 | 6 | **-25.0%** | `True` |
| (`BlockArray("bank1", 256)`) | Jumps | 2 | 1 | **-50.0%** | `True` |
| | Unique `__tmp` | 2 | 1 | **-50.0%** | `True` |
| | JVM Steps | 1029 | 771 | **-25.1%** | `True` |
| | JVM Ticks | 129 | 97 | **-24.8%** | `True` |
| `examples/compiler/beta_block_array.py` | Static Instrs | 17 | 15 | **-11.8%** | `True` |
| | Jumps | 3 | 2 | **-33.3%** | `True` |
| | Unique `__tmp` | 5 | 4 | **-20.0%** | `True` |

### A2 — Direct-Target Workloads

| Workload | Metric | Baseline (`f976559`) | Milestone A | Delta | Equiv |
| :--- | :--- | ---: | ---: | :---: | :---: |
| `cf_boolop_value_and_cond` | Static Instrs | 28 | 19 | **-32.1%** | `True` |
| | Unique `__tmp` | 11 | 2 | **-81.8%** | `True` |
| | JVM Steps | 668 | 419 | **-37.3%** | `True` |
| | JVM Ticks | 84 | 53 | **-36.9%** | `True` |
| `cf_functions_loop` | Static Instrs | 35 | 31 | **-11.4%** | `True` |
| | Unique `__tmp` | 7 | 3 | **-57.1%** | `True` |
| | JVM Steps | 640 | 554 | **-13.4%** | `True` |
| | JVM Ticks | 80 | 70 | **-12.5%** | `True` |
| `examples/compiler/arithmetic.py` | Static Instrs | 12 | 9 | **-25.0%** | `True` |
| | Unique `__tmp` | 6 | 3 | **-50.0%** | `True` |
| `examples/compiler/functions.py` | Static Instrs | 11 | 10 | **-9.1%** | `True` |
| | Unique `__tmp` | 1 | 0 | **-100.0%** | `True` |
| `large_compiler_program.mlog` | Recompiled Instrs | 41 | 38 | **-7.3%** | `True` |
| (decompile → recompile → JVM) | JVM Steps | 324 *(356 orig)* | 308 | **-4.9%** *(-13.5%)* | `True` |
| | JVM Ticks | 41 *(45 orig)* | 39 | **-4.9%** *(-13.3%)* | `True` |

*Note*: Unrelated workloads (`small_arith`, `nested_loops_2d`, `range_*`, `realworld_base_controller`) showed 0% static/step regression and identical outputs.

---

## 4. Regression Coverage & Verification Results

### New Test Suites Added
- [`tests/test_milestone_a_codegen.py`](../../../tests/test_milestone_a_codegen.py) (16 unit tests):
  - A1: empty-array rejection, single-element (`1`), unrolled (`4`), post-test boundary (`5`), non-zero `base_offset`, dynamic `fill()` expression evaluated once, decompiler round-trip.
  - A2: direct-target `return` (literals, vars, expressions), non-aliasing `BoolOp`, CRIT-02 aliasing `BoolOp`, `LocalArray` element aliasing `BoolOp`, user-call-in-tail `BoolOp`, `Vars.counter` protection, call-arg self-set elimination, aliased call-arg temp protection, recursion rejection.
- [`tests/test_milestone_a_jvm.py`](../../../tests/test_milestone_a_jvm.py) (10 Mindustry `v160.7` JVM differential tests, registered in `run_tests.py`):
  - A1: sizes `1, 4, 5, 16, 64`, non-zero `base_offset` neighbor isolation, zero-iteration dynamic guard around `fill()`, nested loops + dynamic `fill()`, full 512-slot `bank1` fill.
  - A2: nested multi-function returns, swapped/aliased call arguments (`diff(b + 1, a + 2)`), nested `BoolOp` short-circuit side effects + CRIT-02 global-read protection + `LocalArray` element aliasing (`arr[0] = (arr[0] > 5) and (arr[0] + 1)`).

### Full Verification Summary (Post-All-Edits)

| Command | Result | Details |
| :--- | :--- | :--- |
| `diff -q mlog/compiler.py src/compiler.py` | **Pass** | Byte-for-byte identical (`SYNC_OK`) |
| `python3 tools/build_harness.py --test` | **Pass** | `Sanity test passed! Assembled 3 instructions cleanly.` |
| `python3 tests/test_agent_memory.py` | **6 / 6 Pass** | `0.023s` |
| `python3 run_tests.py --jvm` | **660 / 660 Pass** | `0` skipped, `0` failures, `0` errors (`109.78s`) |
| `python3 run_tests.py --all` | **1893 / 1893 Pass** | `0` skipped, `0` failures, `0` errors (`299.20s`) |

---

## 5. Git State, Remaining Risks & Next Milestone

- **Git State**: Milestone A reviewed and committed cleanly on `main` (no pushes, tags, or history rewrites; pre-existing `docs/COMPILER_PERFORMANCE_AUDIT.md` left untracked as separate prior work).
- **Remaining Risks**: None blocking; `tests/test_p6_remediation.py`, `tests/test_array.py`, `tests/test_cli_functions.py`, `tests/test_p8_remediation*.py`, `tests/test_decompiler_temporaries.py`, and 3 golden `.mlog` files (`beta_block_array.mlog`, `arithmetic.mlog`, `functions.mlog`) were updated to reflect the strictly smaller/faster emitted MLOG.
- **Recommended Next Milestone (Milestone B)**:
  - Implement **Proposal 3** (negative numeric literal folding `-N` with `-2**63` guard) and **Proposal 4** (constant `if`/`while` branch folding excluding string literals + dead `jump always` pruning after terminators).
