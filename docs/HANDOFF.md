# Handoff: Milestone B — Constant Folding & Dead Jump Elimination

- **Updated**: 2026-12-20
- **Status**: Done (B1, B2, B3 implemented & verified green: `1922/1922` full suite, `669/669` JVM tier; uncommitted/unpushed)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Repository / Branch**: `https://github.com/annguyen2k8/mlog-py` (`main`, HEAD `3fa950c`)

---

## 1. Goal & Summary

Implemented and verified **Milestone B** (`B1`, `B2`, `B3`) from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) on both `mlog/compiler.py` and `src/compiler.py` (byte-for-byte synced), with Mindustry `v160.7` JVM differential verification and benchmark documentation in [`docs/MILESTONE_B_BENCHMARKS.md`](MILESTONE_B_BENCHMARKS.md).

---

## 2. Implemented Changes

- **B1 — Negative Numeric Literal Folding** (`mlog/compiler.py`, `src/compiler.py`):
  - Folded `ast.UnaryOp(ast.USub, ast.Constant(v))` for finite numeric `int`/`float` literals (excluding `bool`), preserving `-2**63` (`-9223372036854775808` -> `op shl dest 1 63`), out-of-range 64-bit bounds rejection, `-inf`/`nan` deferral, dynamic `-x` (`op sub dest 0 x`), and `-True`.
  - Updated `compile_expr` `ast.USub` handling so literal negative ints/floats emit directly even when `fold_constants=False`, while `-2**63` and non-finite floats keep exact engine-compatible lowering.
- **B2 — Constant Branch Folding (`if` / `while`)** (`mlog/compiler.py`, `src/compiler.py`):
  - Added `_constant_truthiness()` implementing Mindustry truthiness (`bool`, finite `int`/`float`, `None`, `not`, and short-circuiting `and`/`or`) while explicitly returning `None` for all strings (including `""`, which is truthy in Mindustry) and non-finite floats (`NaN`/`Inf`).
  - Updated `compile_if()` and `compile_while()` to eliminate unreachable branches when `fold_constants=True` and `_constant_truthiness(node.test)` is `True`/`False`, preserving `else` clauses, `break`/`continue`, evaluation order, and `fold_constants=False` fallback.
  - Hardened `ConstantFolder` `ast.Not`, `ast.BoolOp`, and `ast.IfExp` against non-finite floats.
- **B3 — CFG-Based Dead Jump Elimination** (`mlog/compiler.py`, `src/compiler.py`):
  - Added `_ir_range_always_terminates(start_idx, end_idx)` performing CFG reachability over IR slices (tracking local labels, `IRJump`, `stop`/`end`, `IRSet(to="@counter")`, user-call return labels, and conservative numeric `jump()` handling).
  - Updated `compile_if()` to omit unreachable `jump end_label always 0 0` when the compiled `if`/`elif` body always terminates.
  - Updated `_compile_loop(rotate=False)` to omit unreachable trailing `jump start_label always 0 0` when `emit_latch_update is None` and the loop body always terminates.
- **Tests & Documentation**:
  - Added [`tests/test_milestone_b_codegen.py`](../tests/test_milestone_b_codegen.py) (19 unit tests) and [`tests/test_milestone_b_jvm.py`](../tests/test_milestone_b_jvm.py) (9 JVM differential tests, registered in [`run_tests.py`](../run_tests.py)).
  - Updated intentional pre-Milestone-B expectations in `tests/test_constant_folding.py`, `tests/test_array.py`, `tests/test_bitwise_support.py`, `tests/test_p8_remediation.py`, `tests/test_decompiler_phase2.py`, and `tests/test_loop_jvm_differential.py`.
  - Documented implementation, semantics, and benchmarks in [`docs/MILESTONE_B_BENCHMARKS.md`](MILESTONE_B_BENCHMARKS.md).

---

## 3. Verification Results

- `diff -q mlog/compiler.py src/compiler.py` -> **Pass (`SYNC_OK`)**
- `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 tests/test_agent_memory.py` -> **6 / 6 Pass** (`0.027s`)
- `python3 run_tests.py --jvm` -> **669 / 669 Pass** (`0` skipped, `0` failures, `0` errors, `159.62s`)
- `python3 run_tests.py --all` -> **1922 / 1922 Pass** (`0` skipped, `0` failures, `0` errors, `322.95s`)

---

## 4. Remaining Risks & Recommended Next Milestone

- **Remaining Risks**: None blocking; an earlier `--all` run hit a single transient failure in `test_daemon_cleans_dead_process_before_restart` (`tests/test_harness_classpath.py:348`), which passed `22/22` in `1.38s` on isolated re-run and passed in the final `1922/1922` `--all` run. Pre-existing untracked `docs/COMPILER_PERFORMANCE_AUDIT.md` remains untouched for separate Git ownership.
- **Next Milestone (Milestone C)**: Implement **Proposal 5** (sound IR Peephole & CFG Optimizer in `mlog/optimizer.py` + liveness-scoped temporary register recycling).
