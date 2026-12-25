# Milestone D2 — Optimizer Performance Profiling & Optimization

- **Date**: 2026-12-20
- **Baseline Commit**: `d3111f1` (`main`, Milestone C)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **Modules Modified**: `mlog/optimizer.py` / `src/optimizer.py` (synchronized byte-for-byte), `tests/test_ir_optimizer.py`

---

## 1. Profiling Methodology

We profiled all 5 individual passes (`SelfCopyEliminationPass`, `SingleUseTempPropagationPass`, `JumpThreadingPass`, `FallthroughJumpEliminationPass`, `TempRegisterReusePass`) and `IROptimizerPipeline` across the 10 Milestone C workloads (`seq_arith_chain`, `cond_branches_empty_else`, `nested_branches_3level`, `loop_for_and_array_fill`, `nested_loops_2d`, `loop_break_continue`, `functions_multi_call`, `function_return_exprs`, `temp_heavy_30_exprs`, `raw_mlog_special_regs`) plus synthetic 60-pair and 120-pair `SingleUseTempPropagationPass` chains:

1. **End-to-End Compile Timing**: Interleaved `compile_py(..., optimize=False)` vs `compile_py(..., optimize=True)` across 50 runs (median ms, after 5 warmup runs) using `time.perf_counter()`, separated from JVM runs to avoid subprocess scheduling noise.
2. **Per-Pass & Pipeline Timing**: 25-run median per pass and full `IROptimizerPipeline.optimize(ir)` on pre-lowered symbolic IR, recording IR counts (`total`, `labels`, `jumps`, `unique __tmp`), fixed-point iterations, transformation counts, and peak Python heap allocations via `tracemalloc`.
3. **Function-Level Hotspots**: `cProfile` (`50x` on `temp_heavy_30_exprs`, `200x` on `function_return_exprs`).
4. **JVM Semantic Equivalence**: Executed `optimize=False` and `optimize=True` outputs on real Mindustry `v160.7` `LExecutor` (`ipt=8`, `max_steps=10000`) verifying identical `vars`, `memory`, `text_buffer`, `halted`, plus exact byte-for-byte MLOG parity against the pre-D2 baseline across all 10 workloads and 23 compilable `examples/compiler/*.py` files.

---

## 2. Identified Bottlenecks (Before D2)

`cProfile` and per-pass measurements pinpointed four concrete bottlenecks in `mlog/optimizer.py`:

1. **Redundant `_has_unsafe_layout_dependencies(ir)` & `_collect_label_names(ir)` scans (`20%–27%` of optimizer time)**:
   - `IROptimizerPipeline.optimize()` checked `_has_unsafe_layout_dependencies(ir)` at entry, and then every individual pass re-ran the full scan on every fixed-point iteration (`12x` per compile on `function_return_exprs`, accounting for `0.501s / 1.857s` = `27.0%`; `7x` on `temp_heavy_30_exprs`, `0.620s / 3.103s` = `20.0%`).
   - `_collect_label_names(ir)` ran `13x` per compile on `temp_heavy_30_exprs` and `22x` on `function_return_exprs`, even though no pass adds, deletes, or renames `IRLabel` nodes.
2. **`SingleUseTempPropagationPass` quadratic `while changed:` rebuilds (`50.5%` on `function_return_exprs`; $O(N^2)$ on rewrite chains)**:
   - Every single rewrite called `ir.pop(...)` and `break`, restarting the outer `while changed:` loop from index `0` and recomputing `label_names`, `_compute_basic_block_ids`, `_get_ir_defs_uses`, `def_sites`, and `use_sites` from scratch (`75.59 ms` for 60 pairs, `307.27 ms` for 120 pairs — `4.06x` growth for `2x` size).
3. **`_is_literal_or_constant_token` `ValueError` exceptions (`19.7%` of `temp_heavy_30_exprs` time) & repeated `_is_compiler_temp` checks (`13.1%`)**:
   - `_is_literal_or_constant_token()` fell through to `try: float(token)` and raised/caught `ValueError` on every identifier (`a`, `b`, `__tmp0`, ...) — `73,000` exceptions in 50 runs of `temp_heavy_30_exprs`.
   - `analyze_liveness()` scanned `_is_compiler_temp()` three separate times per token and allocated `uses + defs` lists per instruction.
4. **Redundant Phase 1 fixed-point iterations & deep equality checks**:
   - `SelfCopy_2` ran even when `SingleUseTempPropagationPass` made zero changes.
   - `function_return_exprs` ran a full second 5-pass iteration (`prev = list(ir); ir == prev`) even though `SingleUseTempPropagationPass` had already reached its own fixed point and no subsequent pass mutated the IR.

---

## 3. Implemented Optimizations (All Proven Bottlenecks)

1. **Single Upfront Safety & Label Scan (`_check_safe_layout`)**: Returns `(is_unsafe, label_names)` once in `IROptimizerPipeline.optimize()`. Built-in passes expose internal `_optimize_impl(...)` methods that trust the pipeline's single safety check and reuse invariant `label_names`, while public `.optimize(ir)` methods preserve standalone safety checks.
2. **O(1) Identifier Fast-Path in `_is_literal_or_constant_token` & `_is_compiler_temp`**: Fast-paths tokens starting with `_`, `@`, or alphabetic characters (`c0.isalpha()`) directly to `False` (no finite Python float literal begins with `_`, `@`, or a letter), eliminating `ValueError` exception overhead on identifiers while preserving `"inf"`/`"nan"` (`False`) and `"+1.5"`/`".5"`/`"-0.0"`/`"1e-3"` (`True`). Checks `len(name) > 5` before `startswith("__tmp")`.
3. **Incremental Single-Sweep `SingleUseTempPropagationPass`**: Computes `bb_ids`, `instr_defs`, `instr_uses`, `instr_barriers`, `def_sites`, and `use_sites` once per pass invocation; marks deleted instructions `None` in-place and updates `def_sites`/`use_sites`/`instr_defs`/`instr_uses` locally instead of `ir.pop` + `break`, eliminating $O(N^2)$ full rebuilds.
4. **Targeted Fast-Paths & Exact Fixed-Point Convergence**:
   - `JumpThreadingPass` collects `uncond_jumps` / `cond_jumps` during the label scan and returns immediately if no jumps exist; `FallthroughJumpEliminationPass` returns immediately if no `IRJump(cond="always")` exists; `TempRegisterReusePass` skips CFG/liveness construction when no `__tmpN` tokens exist.
   - `IROptimizerPipeline` skips `SelfCopy_2` when `SingleUseTempPropagationPass` makes 0 changes, and exits the Phase 1 loop immediately when `not (c2b or c3 or c4)` (since `SingleUseTempPropagationPass` is already at fixed point and no later pass mutated the IR).
   - `analyze_liveness` filters `t_defs` / `t_uses` once per instruction without `uses + defs` allocations.

---

## 4. Before / After Profiling & Benchmark Results

### 4.1 Pure Pipeline (`IROptimizerPipeline.optimize`) & Per-Pass Timing

| Workload | IR (`Total/Lbl/Jmp/Tmp`) | FP Iters (Before -> After) | Pipeline Before (ms) | Pipeline After (ms) | Speedup / Delta | Peak Heap (Before -> After) |
| :--- | :---: | :---: | ---: | ---: | :---: | :---: |
| `seq_arith_chain` | `20 / 0 / 0 / 14` | `1 -> 1` | 1.236 | **0.691** | **-44.1%** | 11.4 -> 10.8 KiB |
| `cond_branches_empty_else` | `12 / 4 / 4 / 0` | `2 -> 2` | 0.676 | **0.234** | **-65.4%** | 12.5 -> 2.5 KiB |
| `nested_branches_3level` | `21 / 6 / 6 / 1` | `2 -> 2` | 1.318 | **0.796** | **-39.6%** | 18.4 -> 17.4 KiB |
| `loop_for_and_array_fill` | `18 / 4 / 2 / 5` | `1 -> 1` | 0.994 | **0.771** | **-22.4%** | 13.8 -> 13.3 KiB |
| `nested_loops_2d` | `17 / 6 / 2 / 3` | `1 -> 1` | 0.722 | **0.469** | **-35.0%** | 14.7 -> 14.0 KiB |
| `loop_break_continue` | `15 / 5 / 5 / 1` | `1 -> 1` | 0.568 | **0.372** | **-34.5%** | 14.9 -> 14.3 KiB |
| `functions_multi_call` | `25 / 5 / 4 / 2` | `1 -> 1` | 0.952 | **0.525** | **-44.9%** | 13.8 -> 13.1 KiB |
| `function_return_exprs` | `28 / 6 / 4 / 4` | `2 -> 1` | 2.036 | **0.658** | **-67.7%** | 16.9 -> 15.9 KiB |
| `temp_heavy_30_exprs` | `245 / 0 / 0 / 210` | `1 -> 1` | 15.644 | **9.873** | **-36.9%** | 135.2 -> 131.1 KiB |
| `raw_mlog_special_regs` | `8 / 0 / 0 / 2` | `1 -> 1` | 0.506 | **0.302** | **-40.3%** | 5.4 -> 5.1 KiB |

- **Synthetic `SingleUseTempPropagationPass` chain scaling**:
  - 60-pair chain (`120 -> 60` IR nodes): `75.591 ms -> 2.057 ms` (**-97.3%**, `36.7x` faster).
  - 120-pair chain (`240 -> 120` IR nodes): `307.273 ms -> 6.057 ms` (**-98.0%**, `50.7x` faster).
- **`cProfile` call counts**:
  - `temp_heavy_30_exprs` (50x): `2,273,501 -> 1,205,451` calls (**-47.0%**), `3.090s -> 1.897s` (**-38.6%**).
  - `function_return_exprs` (200x): `1,314,401 -> 343,201` calls (**-73.9%**), `1.855s -> 0.556s` (**-70.0%**).

### 4.2 End-to-End Compile & Mindustry v160.7 JVM Verification (`optimize=False` vs `optimize=True`)

Measured as median of 50 interleaved runs (5 warmups) for compile time, and executed on Mindustry `v160.7` `LExecutor` (`stop()` appended, `ipt=8`, `max_steps=10000`):

| Workload | Compile Base (ms) | Compile Opt (ms) | Opt Overhead (ms) | Instrs | Jumps | Temps | JVM Steps | JVM Ticks | Equiv |
| :--- | ---: | ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `seq_arith_chain` | 2.811 | 3.692 | +0.881 (+31.3%) | 20 -> 20 | 0 -> 0 | 14 -> 3 | 21 -> 21 | 3 -> 3 | `True` |
| `cond_branches_empty_else` | 1.954 | 2.188 | +0.234 (+12.0%) | 8 -> 6 | 4 -> 2 | 0 -> 0 | 7 -> 6 | 1 -> 1 | `True` |
| `nested_branches_3level` | 3.049 | 4.013 | +0.964 (+31.6%) | 15 -> 15 | 6 -> 6 | 1 -> 1 | 7 -> 7 | 1 -> 1 | `True` |
| `loop_for_and_array_fill` | 2.326 | 3.241 | +0.915 (+39.3%) | 14 -> 14 | 2 -> 2 | 5 -> 2 | 116 -> 116 | 15 -> 15 | `True` |
| `nested_loops_2d` | 1.461 | 2.064 | +0.604 (+41.3%) | 11 -> 11 | 2 -> 2 | 3 -> 2 | 138 -> 138 | 18 -> 18 | `True` |
| `loop_break_continue` | 1.603 | 2.075 | +0.472 (+29.4%) | 10 -> 10 | 5 -> 5 | 1 -> 1 | 56 -> 56 | 7 -> 7 | `True` |
| `functions_multi_call` | 2.323 | 3.043 | +0.720 (+31.0%) | 20 -> 20 | 4 -> 4 | 2 -> 2 | 29 -> 29 | 4 -> 4 | `True` |
| `function_return_exprs` | 3.068 | 3.954 | +0.886 (+28.9%) | 22 -> 20 | 4 -> 4 | 4 -> 2 | 26 -> 24 | 4 -> 3 | `True` |
| `temp_heavy_30_exprs` | 26.849 | 37.060 | +10.211 (+38.0%) | 245 -> 245 | 0 -> 0 | 210 -> 3 | 246 -> 246 | 31 -> 31 | `True` |
| `raw_mlog_special_regs` | 2.012 | 2.445 | +0.433 (+21.5%) | 8 -> 8 | 0 -> 0 | 2 -> 1 | 9 -> 9 | 2 -> 2 | `True` |

All 10 workloads and all 23 compilable `examples/compiler/*.py` files produce **100% byte-identical MLOG** before and after D2, satisfy `optimize(optimize(ir)) == optimize(ir)`, and default `optimize=False` remains unchanged.

---

## 5. Remaining Limitations & Justification for Future Optimization

- **Dominant remaining optimizer cost**: On large straight-line programs (`temp_heavy_30_exprs`, 245 instructions), `TempRegisterReusePass` (`6.61 ms`, building CFG + backward liveness + interference graph) and `SingleUseTempPropagationPass` (`4.12 ms`, computing per-instruction `_get_ir_defs_uses`) together account for ~90% of remaining optimizer time, and both compute `_get_ir_defs_uses` independently.
- **Host compiler baseline (`optimize=False`)**: Compiling `temp_heavy_30_exprs` already takes `26.85 ms` before the optimizer runs (due to `ASTValidator`, `ConstantFolder`, and `MlogValidator` tokenization, already audited in `docs/COMPILER_PERFORMANCE_AUDIT.md` Proposal 6).
- **Is further optimizer work justified?** For the IR optimizer itself, **further micro-optimization has diminishing returns** (~`0.2–0.9 ms` overhead on typical 8–30 instruction programs, `<10 ms` on 245-instruction programs). If host compile latency on 400+ instruction scripts becomes a priority in **Milestone E**, implementing **Proposal 6** from `docs/COMPILER_PERFORMANCE_AUDIT.md` (`ASTValidator` `frozenset` node dispatch, deduplicated module scans, and direct IR validation) targets the remaining `26–42 ms` baseline cost.
