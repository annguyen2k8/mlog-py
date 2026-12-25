# Milestone C — IR Peephole & CFG Optimizer Benchmarks

- **Date**: 2026-12-20
- **Baseline Commit**: `038eef6` (`main`, Milestone B)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Environment**: Linux `aarch64` (Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`

---

## 1. Benchmark Methodology

Each of the 10 representative workloads was compiled with `allow_functions=True`, `fold_constants=True`, `ipt=8`, and `max_steps=10000` across six configurations:

- **`base`**: Milestone B baseline (`PassThroughOptimizer`, `optimize=False`)
- **`c1`**: C1 only (`FallthroughJumpEliminationPass`)
- **`c2`**: C2 only (`JumpThreadingPass`)
- **`c3`**: C3 only (`SelfCopyEliminationPass` + `SingleUseTempPropagationPass` + `SelfCopyEliminationPass`)
- **`c4`**: C4 only (`TempRegisterReusePass`)
- **`final`**: Full `IROptimizerPipeline` (`optimize=True`)

Compile time is reported as the median of 15 timed runs (`time.perf_counter()`, after 1 warmup run). Every emitted program was executed on real Mindustry `v160.7` `LExecutor` via `run_with_mindustry()`, checking full semantic equivalence (`vars`, `halted`, `memory`, `text_buffer`).

---

## 2. Stage-by-Stage Benchmark Comparison (Mindustry v160.7 JVM)

| Category | Workload | Stage | Compile (ms) | Instrs | Jumps | Unique `__tmp` | JVM Steps | JVM Ticks | Equiv |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 1. Sequential | `seq_arith_chain` | `base` | 1.939 | 17 | 0 | 10 | 17 | 3 | `True` |
| 1. Sequential | `seq_arith_chain` | `c1` | 1.890 | 17 | 0 | 10 | 17 | 3 | `True` |
| 1. Sequential | `seq_arith_chain` | `c2` | 1.705 | 17 | 0 | 10 | 17 | 3 | `True` |
| 1. Sequential | `seq_arith_chain` | `c3` | 2.182 | 17 | 0 | 10 | 17 | 3 | `True` |
| 1. Sequential | `seq_arith_chain` | `c4` | 2.226 | 17 | 0 | **2** | 17 | 3 | `True` |
| 1. Sequential | `seq_arith_chain` | `final` | 2.901 | 17 | 0 | **2** (-80.0%) | 17 | 3 | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `base` | 1.381 | 13 | 5 | 2 | 70 | 9 | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `c1` | 1.454 | **11** | **3** | 2 | **64** | **8** | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `c2` | 1.681 | 13 | 5 | 2 | 70 | 9 | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `c3` | 1.665 | 13 | 5 | 2 | 70 | 9 | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `c4` | 1.837 | 13 | 5 | **1** | 70 | 9 | `True` |
| 2. Cond Branches | `cond_branches_empty_else` | `final` | 3.938 | **11** (-15.4%) | **3** (-40.0%) | **1** (-50.0%) | **64** (-8.6%) | **8** (-11.1%) | `True` |
| 3. Nested Branches | `nested_branches_3level` | `base` | 1.995 | 20 | 8 | 2 | 113 | 15 | `True` |
| 3. Nested Branches | `nested_branches_3level` | `c1` | 2.488 | 20 | 8 | 2 | 113 | 15 | `True` |
| 3. Nested Branches | `nested_branches_3level` | `c2` | 4.913 | 20 | 8 | 2 | **107** | **14** | `True` |
| 3. Nested Branches | `nested_branches_3level` | `c3` | 3.451 | 20 | 8 | 2 | 113 | 15 | `True` |
| 3. Nested Branches | `nested_branches_3level` | `c4` | 4.161 | 20 | 8 | **1** | 113 | 15 | `True` |
| 3. Nested Branches | `nested_branches_3level` | `final` | 5.330 | 20 | 8 | **1** (-50.0%) | **107** (-5.3%) | **14** (-6.7%) | `True` |
| 4. Loops | `loop_for_and_array_fill` | `base` | 2.625 | 15 | 2 | 5 | 148 | 19 | `True` |
| 4. Loops | `loop_for_and_array_fill` | `c1` | 1.775 | 15 | 2 | 5 | 148 | 19 | `True` |
| 4. Loops | `loop_for_and_array_fill` | `c2` | 1.661 | 15 | 2 | 5 | 148 | 19 | `True` |
| 4. Loops | `loop_for_and_array_fill` | `c3` | 1.914 | 15 | 2 | 5 | 148 | 19 | `True` |
| 4. Loops | `loop_for_and_array_fill` | `c4` | 2.125 | 15 | 2 | **2** | 148 | 19 | `True` |
| 4. Loops | `loop_for_and_array_fill` | `final` | 2.300 | 15 | 2 | **2** (-60.0%) | 148 | 19 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `base` | 1.164 | 12 | 2 | 3 | 201 | 26 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `c1` | 1.185 | 12 | 2 | 3 | 201 | 26 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `c2` | 1.366 | 12 | 2 | 3 | 201 | 26 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `c3` | 1.625 | 12 | 2 | 3 | 201 | 26 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `c4` | 2.106 | 12 | 2 | **2** | 201 | 26 | `True` |
| 5. Nested Loops | `nested_loops_2d` | `final` | 2.090 | 12 | 2 | **2** (-33.3%) | 201 | 26 | `True` |
| 6. Break/Continue | `loop_break_continue` | `base` | 2.013 | 16 | 8 | 1 | 76 | 10 | `True` |
| 6. Break/Continue | `loop_break_continue` | `c1` | 1.914 | **15** | **7** | 1 | **75** | 10 | `True` |
| 6. Break/Continue | `loop_break_continue` | `c2` | 2.062 | 16 | 8 | 1 | **75** | 10 | `True` |
| 6. Break/Continue | `loop_break_continue` | `c3` | 2.520 | 16 | 8 | 1 | 76 | 10 | `True` |
| 6. Break/Continue | `loop_break_continue` | `c4` | 2.549 | 16 | 8 | 1 | 76 | 10 | `True` |
| 6. Break/Continue | `loop_break_continue` | `final` | 3.909 | **15** (-6.3%) | **7** (-12.5%) | 1 | **75** (-1.3%) | 10 | `True` |
| 7. Functions | `functions_multi_call` | `base` | 2.043 | 22 | 4 | 5 | 114 | 15 | `True` |
| 7. Functions | `functions_multi_call` | `c1` | 2.325 | 22 | 4 | 5 | 114 | 15 | `True` |
| 7. Functions | `functions_multi_call` | `c2` | 2.125 | 22 | 4 | 5 | 114 | 15 | `True` |
| 7. Functions | `functions_multi_call` | `c3` | 3.020 | **21** | 4 | **4** | **109** | **14** | `True` |
| 7. Functions | `functions_multi_call` | `c4` | 2.837 | 22 | 4 | **3** | 114 | 15 | `True` |
| 7. Functions | `functions_multi_call` | `final` | 4.046 | **21** (-4.5%) | 4 | **3** (-40.0%) | **109** (-4.4%) | **14** (-6.7%) | `True` |
| 8. Fn Returns | `function_return_exprs` | `base` | 2.063 | 23 | 4 | 5 | 25 | 4 | `True` |
| 8. Fn Returns | `function_return_exprs` | `c1` | 2.289 | 23 | 4 | 5 | 25 | 4 | `True` |
| 8. Fn Returns | `function_return_exprs` | `c2` | 2.261 | 23 | 4 | 5 | 25 | 4 | `True` |
| 8. Fn Returns | `function_return_exprs` | `c3` | 3.362 | **21** | 4 | **3** | **23** | **3** | `True` |
| 8. Fn Returns | `function_return_exprs` | `c4` | 4.292 | 23 | 4 | **3** | 25 | 4 | `True` |
| 8. Fn Returns | `function_return_exprs` | `final` | 6.604 | **21** (-8.7%) | 4 | **3** (-40.0%) | **23** (-8.0%) | **3** (-25.0%) | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `base` | 22.891 | 215 | 0 | 178 | 215 | 27 | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `c1` | 32.936 | 215 | 0 | 178 | 215 | 27 | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `c2` | 26.534 | 215 | 0 | 178 | 215 | 27 | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `c3` | 27.704 | 215 | 0 | 178 | 215 | 27 | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `c4` | 27.098 | 215 | 0 | **2** | 215 | 27 | `True` |
| 9. Temp-Heavy | `temp_heavy_30_exprs` | `final` | 32.464 | 215 | 0 | **2** (-98.9%) | 215 | 27 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `base` | 6.139 | 13 | 0 | 5 | 13 | 2 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `c1` | 2.282 | 13 | 0 | 5 | 13 | 2 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `c2` | 2.290 | 13 | 0 | 5 | 13 | 2 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `c3` | 2.382 | 13 | 0 | 5 | 13 | 2 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `c4` | 2.514 | 13 | 0 | **2** | 13 | 2 | `True` |
| 10. Raw MLOG | `raw_mlog_special_regs` | `final` | 2.912 | 13 | 0 | **2** (-60.0%) | 13 | 2 | `True` |

### Observations & Accurate Attribution

- **Runtime vs Register/Size Improvements**:
  - `seq_arith_chain`, `loop_for_and_array_fill`, `nested_loops_2d`, `temp_heavy_30_exprs`, and `raw_mlog_special_regs` reduce unique temporary registers (`178 -> 2`, `10 -> 2`, `5 -> 2`, `3 -> 2`) without reducing dynamic JVM steps (`0%` step delta).
  - `cond_branches_empty_else`, `nested_branches_3level`, `loop_break_continue`, `functions_multi_call`, and `function_return_exprs` reduce both static footprint/registers and dynamic JVM execution steps (`-1.3%` to `-8.6%` steps).
- **Repository Examples (`examples/compiler/*.py`)**: All 23 compilable DSL examples (`roundtrip_demo.py` is a host Python script) executed on Mindustry `v160.7` JVM with `100%` state equivalence (`aug_assign.py` temps `14 -> 2`, `array_memory.py` temps `7 -> 2`, `beta_block_array.py` temps `4 -> 1`, `color_channels.py` temps `3 -> 1`, `arithmetic.py` temps `3 -> 2`).

---

## 3. Verification Summary

- `diff -q mlog/optimizer.py src/optimizer.py` & `diff -q mlog/__init__.py src/mlog.py`: **Pass (`MIRROR_SYNC_OK`)**
- `python3 tools/build_harness.py --test`: **Pass** (`Sanity test passed! Assembled 3 instructions cleanly.`)
- `python3 tests/test_agent_memory.py`: **6 / 6 Pass** (`0.011s`)
- `python3 run_tests.py --jvm`: **675 / 675 Pass** (`0` skipped, `0` failures, `0` errors, `158.76s`)
- `python3 run_tests.py --all`: **1964 / 1964 Pass** (`0` skipped, `0` failures, `0` errors, `332.71s`)
