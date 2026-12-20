# Task handoff

- **Updated**: 2026-12-20
- **Agent**: Antigravity / Gemini 4 Hydrogen
- **Status**: done
- **Goal**: Implement and verify Milestone B compiler optimizations (B1: negative numeric literal folding; B2: constant `if`/`while` branch folding; B3: CFG-based dead jump elimination after terminators) on `mlog/compiler.py` and `src/compiler.py`.

## Done

- **B1 (Negative literal folding)** (`mlog/compiler.py`, `src/compiler.py`):
  - Folded finite `ast.USub` numeric literals directly (`-1`, `-5`, `-3.14`, `-0.0`, negative `range()` steps, nested unary), preserving `-2**63 -> op shl dest 1 63`, 64-bit out-of-range `CompileError`, `-inf`/`nan`, `-True`, and dynamic `-x`.
- **B2 (Constant branch folding)** (`mlog/compiler.py`, `src/compiler.py`):
  - Added `_constant_truthiness()` and updated `compile_if()` / `compile_while()` to eliminate unreachable branches for constant `int`/`float`/`bool`/`None`/`not`/short-circuiting `BoolOp` while leaving strings (including `""`) and non-finite floats deferred to runtime.
- **B3 (Dead jump elimination)** (`mlog/compiler.py`, `src/compiler.py`):
  - Added CFG reachability helper `_ir_range_always_terminates()` and pruned unreachable `jump always` instructions in `compile_if()` and `_compile_loop(rotate=False)` after `break`, `continue`, `return`, `stop()`, and `end()`, preserving function-call return sites and numeric `jump()` layouts.
- **Regression, Benchmarks & Docs**:
  - Added `tests/test_milestone_b_codegen.py` (19 unit tests) and `tests/test_milestone_b_jvm.py` (9 JVM differential tests, registered in `run_tests.py`).
  - Updated intentional pre-Milestone-B expectations in `tests/test_constant_folding.py`, `tests/test_array.py`, `tests/test_bitwise_support.py`, `tests/test_p8_remediation.py`, `tests/test_decompiler_phase2.py`, and `tests/test_loop_jvm_differential.py`.
  - Created `docs/MILESTONE_B_BENCHMARKS.md` and updated `docs/HANDOFF.md`.

## Next

1. Review Milestone B changes and authorize commit (keeping pre-existing `docs/COMPILER_PERFORMANCE_AUDIT.md` separate).
2. Proceed to **Milestone C**: Proposal 5 IR Peephole & CFG Optimizer (`mlog/optimizer.py`) + temporary register recycling.

## Blocked

- none

## Verification

- `diff -q mlog/compiler.py src/compiler.py` -> **Pass (`SYNC_OK`)**.
- `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`).
- `python3 tests/test_agent_memory.py` -> **6 / 6 passed** (`0.027s`).
- `python3 run_tests.py --jvm` -> **`Ran: 669 | Passed: 669 | Skipped: 0 | Failures: 0 | Errors: 0`** (`159.62s`).
- `python3 run_tests.py --all` -> **`Ran: 1922 | Passed: 1922 | Skipped: 0 | Failures: 0 | Errors: 0`** (`322.95s`).
