# Handoff: Milestone A — Compiler Codegen Optimization & Verification

- **Updated**: 2026-12-20
- **Status**: Done (Reviewed & verified green: `1893/1893` full suite, `660/660` JVM tier; unpushed)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Repository / Branch**: `https://github.com/annguyen2k8/mlog-py` (`main`)

---

## 1. Goal & Summary

Implemented, independently reviewed, and verified **Milestone A** (`A1` + `A2`) from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) on both `mlog/compiler.py` and `src/compiler.py` (byte-for-byte synced), with Mindustry `v160.7` JVM differential verification and benchmark documentation in [`docs/MILESTONE_A_BENCHMARKS.md`](MILESTONE_A_BENCHMARKS.md).

---

## 2. Implemented Changes & Review Fix

- **A1 (`BlockArray.fill()` post-test + inline constant bound)** in `mlog/compiler.py` / `src/compiler.py`:
  - `size <= 4` remains unrolled; `size > 4` emits a 3-instruction post-test loop body with inline `end_addr` literal, removing the pre-entry guard, unconditional backward jump, and `end_var` temporary.
- **A2 (Direct-target codegen)** in `mlog/compiler.py` / `src/compiler.py`:
  - `compile_return()` compiles `node.value` directly to `__retval_<fn>`.
  - Value-context `ast.BoolOp` compiles operands directly into `accum` and targets `target_dest` directly when `not target_dest.startswith("@")` and `values[1:]` cannot read `target_dest` (`_expr_may_read_var`, preserving CRIT-02).
  - User function `compile_call()` skips `set p p` self-copies, targets `param_name` directly when `args[idx+1:]` cannot read `param_name`, and defers aliased parameter writes via temporaries so later arguments never read clobbered parameters.
- **Final Review Fix (`LocalArray` Subscript Aliasing)**:
  - Code review caught that `arr[0] = (arr[0] > 5) and (arr[0] + 1)` on `LocalArray` passes `target_dest="arr_0"`, which `ast.Name`-only scanning missed because `arr[0]` is an `ast.Subscript`. Extended `_expr_may_read_var()` to detect `LocalArray` subscript reads (`arr_0`) and added unit + JVM regression tests (`11.0` / `12.0` verified).
- **Tests & Golden Updates**:
  - Added [`tests/test_milestone_a_codegen.py`](../tests/test_milestone_a_codegen.py) (16 unit tests) and [`tests/test_milestone_a_jvm.py`](../tests/test_milestone_a_jvm.py) (10 JVM differential tests, registered in `run_tests.py`).
  - Updated golden `.mlog` / expected-layout assertions in `examples/compiler/{beta_block_array,arithmetic,functions}.mlog`, `tests/test_p6_remediation.py`, `tests/test_array.py`, `tests/test_cli_functions.py`, `tests/test_p8_remediation.py`, `tests/test_p8_remediation_jvm.py`, and `tests/test_decompiler_temporaries.py` (`arithmetic.mlog` promoted from `RT-VALID` to `RT-OK`).

---

## 3. Final Verification Results (Post-All-Code-Edits)

| Command | Ran | Passed | Skipped | Failures | Errors | Result |
| --- | --- | --- | --- | --- | --- | --- |
| `diff -q mlog/compiler.py src/compiler.py` | 1 | 1 | 0 | 0 | 0 | **SYNC_OK** |
| `python3 tools/build_harness.py --test` | 1 | 1 | 0 | 0 | 0 | **Pass** |
| `python3 tests/test_agent_memory.py` | 6 | 6 | 0 | 0 | 0 | **Pass** (`0.023s`) |
| `python3 run_tests.py --jvm` | 660 | 660 | 0 | 0 | 0 | **Pass** (`109.78s`) |
| `python3 run_tests.py --all` | 1893 | 1893 | 0 | 0 | 0 | **Pass** (`299.20s`) |

---

## 4. Remaining Risks & Recommended Next Milestone

- **Remaining Risks**: None blocking; `tests/test_p6_remediation.py`, `tests/test_array.py`, `tests/test_cli_functions.py`, `tests/test_p8_remediation*.py`, `tests/test_decompiler_temporaries.py`, and 3 golden `.mlog` files were updated deliberately to match the smaller/faster emitted MLOG.
- **Next Milestone (Milestone B)**: Negative numeric literal folding (Proposal 3) + constant branch folding & dead-jump pruning after terminators (Proposal 4).
