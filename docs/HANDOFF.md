# Handoff: Milestone C — IR Peephole & CFG Optimizer

- **Updated**: 2026-12-20
- **Status**: Done (C1, C2, C3, C4 implemented & verified green: `1964/1964` full suite, `675/675` JVM tier)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Repository / Branch**: `https://github.com/annguyen2k8/mlog-py` (`main`, Milestone B `038eef6`)

---

## 1. Goal & Summary

Implemented and verified **Milestone C** (`C1`–`C4`) from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) in `mlog/optimizer.py` and `src/optimizer.py`, wired to `compile_py(..., optimize=True)` and CLI `-O`/`--optimize` in `mlog/__init__.py` and `src/mlog.py` (all mirrored byte-for-byte), preserving the default `optimize=False` API contract. Architecture and benchmarks are documented in [`docs/MILESTONE_C_OPTIMIZER.md`](MILESTONE_C_OPTIMIZER.md) and [`docs/MILESTONE_C_BENCHMARKS.md`](MILESTONE_C_BENCHMARKS.md).

---

## 2. Implemented Changes

- **C1 — Fallthrough Jump Elimination (`FallthroughJumpEliminationPass`)**:
  - Eliminates unconditional `IRJump(cond="always")` instructions whose target label resolves to the immediately following non-label instruction (or EOF), scanning across consecutive `IRLabel` nodes and preserving all conditional jumps, labels, loop back-edges, function return labels, numeric jumps, and non-protocol `@counter` layouts.
- **C2 — Safe Jump Threading (`JumpThreadingPass`)**:
  - Threads jumps (`A -> B -> C` to `A -> C`) through pure unconditional jump chains with zero intervening non-label instructions, updating unconditional jumps first and conditional jumps second, with cycle detection (no oscillation), function-entry (`__fn_*`) boundary preservation, and no crossing of `IRRaw` or conditional jumps.
- **C3 — Self-Copy Elimination & Single-Use Temporary Propagation (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`)**:
  - Removes `IRSet(to=x, from_=x)` for plain identifiers (preserving `@` registers, `IRRaw`, literals, and labels).
  - Performs intra-block dead pure `__tmpN` elimination (preserving `op rand` and `IRRaw`), forward copy propagation (`set __tmpK val` -> single consumer, never propagating `@` registers or labels or across intervening writes/barriers), and direct-destination folding (`producer(__tmpK)` -> `producer(x)` for `IROp` and known single-dest `IRRaw`).
- **C4 — CFG, Liveness Analysis & Temporary Register Reuse (`build_ir_cfg`, `analyze_liveness`, `TempRegisterReusePass`)**:
  - Models `IRBasicBlock`s, sequential/branch/loop back-edges, call/return edges (`IRSet(__ret_<fn>, lbl)` -> `IRSet(@counter, __ret_<fn>)`), `stop`, and `end`.
  - Runs backward liveness (`live_in` / `live_out`) and builds an interference graph with conservative pinning across opaque `IRRaw` barriers, entry live-ins, and multi-output `IRRaw` instructions; reuses non-interfering `__tmpN` registers via deterministic first-appearance greedy coloring.
- **Pipeline & Integration (`IROptimizerPipeline`, `mlog/__init__.py`, `src/mlog.py`)**:
  - Bounded fixed-point Phase 1 (`SelfCopy` -> `SingleUseTemp` -> `SelfCopy` -> `JumpThreading` -> `FallthroughJump`, `max_iterations=8`) followed by single-pass Phase 2 (`TempRegisterReuse`).
  - Added `-O` / `--optimize` CLI flag on `compile` (default `False`).
- **Tests & Documentation**:
  - Added [`tests/test_ir_optimizer.py`](../tests/test_ir_optimizer.py) (36 unit tests across C1–C4, liveness/interference, pipeline idempotence, CLI `-O`, recursion rejection, and decompiler roundtrip) and [`tests/test_milestone_c_jvm.py`](../tests/test_milestone_c_jvm.py) (6 JVM differential tests including all 23 compilable `examples/compiler/*.py` files, registered in [`run_tests.py`](../run_tests.py)).
  - Created [`docs/MILESTONE_C_OPTIMIZER.md`](MILESTONE_C_OPTIMIZER.md) and [`docs/MILESTONE_C_BENCHMARKS.md`](MILESTONE_C_BENCHMARKS.md).

---

## 3. Verification Results

- `diff -q mlog/optimizer.py src/optimizer.py` & `diff -q mlog/__init__.py src/mlog.py` -> **Pass (`MIRROR_SYNC_OK`)**
- `python3 tools/build_harness.py --test` -> **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 tests/test_agent_memory.py` -> **6 / 6 Pass** (`0.011s`)
- `python3 run_tests.py --jvm` -> **675 / 675 Pass** (`0` skipped, `0` failures, `0` errors, `158.76s`)
- `python3 run_tests.py --all` -> **1964 / 1964 Pass** (`0` skipped, `0` failures, `0` errors, `332.71s`)

---

## 4. Remaining Risks & Recommended Next Milestone

- **Remaining Risks**: Context-insensitive return edges conservatively merge live sets across multiple call sites of the same callee; numeric `jump(addr, ...)` and non-protocol `@counter` layouts are conservatively left unmodified; `for i in range(0, n + 1):` exhibits a pre-existing `dataflow.py` decompiler `tmp_val_*` unbound reference on both `optimize=False` and `optimize=True`. Pre-existing untracked `docs/COMPILER_PERFORMANCE_AUDIT.md` remains untouched.
- **Next Milestone (Milestone D)**: Implement **Proposal 6** from [`docs/COMPILER_PERFORMANCE_AUDIT.md`](COMPILER_PERFORMANCE_AUDIT.md) — host compiler pipeline speedups (`ASTValidator` `frozenset` node dispatch, deduplicated module scans, and direct IR validation).
