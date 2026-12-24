# Milestone T — Compiler Performance Engineering

- **Date**: 2026-12-23
- **Baseline**: `HEAD` (`85ef624` + preserved uncommitted Milestones R & S; no commits, staging, or push performed)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Environment**: Linux `aarch64` (Android/Termux, kernel `6.12.30`), `Python 3.14.10`, `OpenJDK 21.0.13.1`
- **Modules Modified** (`src/` ↔ `mlog/` byte-identical):
  - `src/optimizer.py` / `mlog/optimizer.py`
  - `src/emitter.py` / `mlog/emitter.py`
  - `src/validator.py` / `mlog/validator.py`
  - `src/compiler.py` / `mlog/compiler.py`
- **Tools & Tests Added**:
  - `tools/benchmark_compiler.py` (20-workload deterministic benchmark, JSON output, `--compare` regression checker, optional `--jvm` and `--cold-start`)
  - `tests/test_milestone_t_perf.py` (11 pure-Python contract/regression tests; zero flaky hard timing thresholds)

---

## T1 — Baseline Audit & Benchmark Methodology

### Existing Tooling Audit
Prior performance reports (`docs/MILESTONE_D_PERFORMANCE.md`, `MILESTONE_E_FRONTEND_PERFORMANCE.md`, `MILESTONE_F_COMPILER_PERFORMANCE.md`, `MILESTONE_G_AST_VALIDATION.md`, `MILESTONE_K_OPTIMIZER_PROFILE.md`) relied on ad-hoc scripts. No persistent, machine-readable benchmark suite existed in the repo (`tests/test_corpus_hardening.py` and `tests/test_loop_codegen.py` only had local timing helpers). Note also that Milestone S's `35.2×` JVM suite speedup was a **harness fix** (`arc.Events` leak in `MindustryHarness.java`) and is explicitly **excluded** from compiler performance comparisons here.

### Benchmark Suite (`tools/benchmark_compiler.py`)
- **20 deterministic workloads**:
  - 6 categories × 3 sizes (`small`, `medium`, `large`): `straight_line`, `branch_heavy`, `loop_heavy`, `function_heavy`, `array_heavy`, `unstructured` (`raw()` barriers)
  - 2 optimizer stress cases: `stress_temp_heavy` (320 `__tmpN` registers, `fold_constants=False`) and `stress_jump_chains` (nested empty `else: pass` jump chains)
  - Every workload stays within Mindustry processor limits (`<= 1000` instructions, `<= 500` jumps) and halts cleanly (`stop()`).
- **Protocol**:
  - Host: `5` warmups + `25` timed iterations (`time.perf_counter()`, median, min, max, p95, stdev) for both `optimize=False` and `optimize=True`.
  - Stage timings (`comments`, `ast_parse`, `ast_validate`, `constant_fold`, `ir_lower`, `optimizer`, `emitter`, `validator`) measured independently from uninstrumented `compile_py()` total latency.
  - Per-pass optimizer timings, invocation counts, change counts, `ir_delta`, `_check_safe_layout`, `build_ir_cfg`, and `analyze_liveness` measured separately (and `build_ir_cfg` / `analyze_liveness` are only timed when `TempRegisterReusePass` actually runs them).
  - Peak memory (`tracemalloc` peak KiB for total compile, lowering, and optimizer) measured in isolated runs so tracing never distorts latency.
  - Cold-start costs measured separately in fresh Python subprocesses (`--cold-start`) and on the first JVM call (`jvm_cold_start_ms = 7798.39 ms` in baseline).
  - JVM runtime: `1` warmup + `5` timed runs per mode (`optimize=False` / `optimize=True`), verifying identical normalized `vars`, `memory`, `text_buffer`, `halted`, and step counts.
- **Built-in Correctness Checks**: `optimize=False` default, determinism (`mlog1 == mlog2`), optimizer idempotence (`optimize(optimize(ir)) == optimize(ir)`), grammar validation (`validate=True`), and JVM semantic equivalence.
- **Expected Variance & Regression Thresholds**: On Android `aarch64` big.LITTLE hardware, transient OS/governor spikes can cause single-workload `Tot(F)` median jitter (`stdev` up to `2.9–7.5 ms` on 25 runs, as observed on `loop_medium` and `func_large` where `min_ms` floors stayed flat or improved). Meaningful regression thresholds in `--compare`:
  - `> +10.0%` steady-state median latency on workloads `>= 0.50 ms` (confirm with repeated run or stage breakdown before acting on a single spike),
  - **any** emitted instruction-count increase (`lines_after > lines_before`),
  - **any** determinism, idempotence, validation, or JVM equivalence failure.

---

## T2 — Profiling Findings (Before Changes)

`cProfile` (`40×` optimizer on `array_large`, `branch_large`, `stress_temp_heavy`; `40×` lowering+fold on `array_large`, `branch_large`; `60×` emit+validate on `array_large`) identified five concrete, high-confidence bottlenecks:

1. **Redundant `_classify_ir_raw()` allocations (`40× array_large`: `20,640` calls, `0.127s` cumtime / `0.093s` tottime)**:
   - Called `3×` per `IRRaw` node across `_get_ir_defs_uses`, `analyze_liveness`, and `_rewrite_ir_temps`.
   - Every call allocated a fresh `list` and 3 temporary `set`s (`set(def_indices) | kw | block`) even when callers discarded `non_sub`.
   - `_get_ir_defs_uses` and `analyze_liveness` also converted `def_indices` to `set(def_indices)` on every `IRRaw`.
2. **`_is_compiler_temp()` call overhead (`40× array_large`: `170,600` calls, `0.111s` cumtime; `40× branch_large`: `126,120` calls, `0.088s`)**:
   - Paid Python function-call overhead in the hottest loops of `SingleUseTempPropagationPass`, `analyze_liveness`, and `TempRegisterReusePass`.
3. **`SingleUseTempPropagationPass._optimize_impl()` closure & container overhead (`40× array_large`: `0.604s` cumtime / `0.253s` tottime)**:
   - `61,360` calls to nested closure `_is_const(tok)` (`0.101s` cumtime).
   - `[() for _ in range(n)]` list comprehensions instead of `[_EMPTY_TUPLE] * n`.
4. **Optimizer CFG/liveness & `_rewrite_ir_temps()` overhead**:
   - `IRBasicBlock`, `IRCFG`, and `LivenessResult` lacked `slots=True` (extra `__dict__` per block — `branch_large` optimizer peak `593.2 KiB`).
   - `_rewrite_ir_temps()` unconditionally allocated `list(instr.args)` for every `IRRaw` even when no argument changed, and performed repeated global lookups.
   - `analyze_liveness()` ran the backward fixed-point loop even for single-block successor-free programs and entered `for v in live:` when `live` was empty.
5. **Frontend/backend dispatch & validation overhead**:
   - `60× array_large` emit+validate spent `0.078s` in `205,200` `isinstance()` calls (`Emitter.pass1_build_labels`, `Emitter.pass2_emit`, `MlogValidator.validate_ir`) and `0.103s` in `163,620` regex `_UNSAFE_TOKEN_SEARCH` calls inside `MlogValidator.validate_ir`.
   - `MlogValidator.validate_ir` also ran a generator `sum(1 for node in ir if not isinstance(node, IRLabel))` (`0.056s` cumtime) even when `len(ir) <= MAX_INSTRUCTIONS`.
   - `Compiler.loc()` wrapped `get_loc()` across module boundaries (`27,360` calls, `0.178s` cumtime in `40× array_large`).

*(Note: Python's C `ast.parse()` accounts for `25–30%` of `Tot(T)` and cannot be optimized in pure Python.)*

---

## T3 — Implemented Targeted Improvements

All changes keep pass ordering, optimizer invariants, validation strictness, and `optimize=False` default intact, with zero global mutable state or cross-compilation caching:

1. **`src/optimizer.py` & `mlog/optimizer.py`**:
   - Precomputed immutable `_RAW_STATIC_INFO` (`opcode -> (expected_arity, def_tuple, def_fset, non_sub_fset)`), `_RAW_KW_FSETS`, and `_RAW_BLOCK_FSETS` at module import time from `OPCODE_ARG_COUNTS` and existing tables. Added zero-allocation `_classify_ir_raw_fast()`; kept public `_classify_ir_raw()` delegating identically.
   - Inlined `_KNOWN_TMP_NAMES` + fallback length/prefix/isdigit check inside `SingleUseTempPropagationPass._optimize_impl` and `analyze_liveness`. (Micro-benchmarked `len(t) > 5 and t.startswith("__tmp")` [`0.070s`] vs `t[:5] == "__tmp"` [`0.109s`] and kept the faster idiom.)
   - Replaced nested closure `_is_const()` with inline scoped `const_cache` dict checks and `[() for _ in range(n)]` with `[_EMPTY_TUPLE] * n`.
   - Added `slots=True` to `IRBasicBlock`, `IRCFG`, and `LivenessResult`.
   - Skipped `analyze_liveness()` backward fixed-point loop when `len(blocks) == 1 and not blocks[0].succs`, guarded empty `live` / `t_defs` / `t_uses` loops, and bound hot methods locally.
   - Avoided copying `instr.args` in `_rewrite_ir_temps()` and `SingleUseTempPropagationPass` Rule 2 unless an argument actually changes; used `is not` identity checks in `_rewrite_ir_temps()`.
2. **`src/emitter.py` & `mlog/emitter.py`**:
   - Switched `pass1_build_labels()` and `pass2_emit()` from `isinstance()` to `type(instr) is ...`, formatted `jump` lines directly with local bindings.
3. **`src/validator.py` & `mlog/validator.py`**:
   - Guarded `line_count` counting in `validate_ir()` behind `if len(ir) > MAX_INSTRUCTIONS:` using a plain loop (no generator).
   - Added a scoped per-call `safe_tokens: set[str]` cache (freed immediately on return) to avoid repeating `_UNSAFE_TOKEN_SEARCH` regex calls on identical tokens.
   - Replaced `all(... for a in args)` generator in `IRRaw` validation with a direct loop and switched `_emit_ir_text()` to `type(node) is ...`.
4. **`src/compiler.py` & `mlog/compiler.py`**:
   - Inlined `SourceLocation` coordinate extraction in `Compiler.loc()` with `AttributeError` fallback to `get_loc()`.

---

## T4 — Before / After Benchmark Results

Protocol: `5` warmups, `25` repeats (median ms), `tracemalloc` peak KiB, `1` JVM warmup + `5` JVM repeats. Reports stored during session from identical `tools/benchmark_compiler.py` runs against `baseline_before.json` and `after_final.json`.

### 4.1 End-to-End Compile Latency, Optimizer Pipeline & Memory (All 20 Workloads)

| Workload | `Tot(F)` Before -> After (ms) | `Tot(T)` Before -> After (ms) | `Opt` Before -> After (ms) | `Opt` Delta | Lines (`F` -> `T`) | `Mem(T)` KiB | `OptKiB` Before -> After |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `straight_small` | 1.33 -> 1.15 (-14%) | 1.81 -> 1.68 (-7%) | 0.51 -> 0.45 | **-10%** | 32 -> 32 | 77.8 -> 77.8 | 24.0 -> 24.0 |
| `straight_medium` | 4.16 -> 4.15 (0%) | 5.86 -> 5.36 (-9%) | 1.69 -> 1.54 | **-9%** | 128 -> 128 | 276.1 -> 276.1 | — |
| `straight_large` | 15.29 -> 15.39 (+1%) | 19.16 -> **17.08 (-11%)** | 5.18 -> **4.66** | **-10%** | 389 -> 389 | 814.8 -> 814.8 | 227.4 -> 227.0 |
| `branch_small` | 2.40 -> 2.39 (-1%) | 3.09 -> 3.04 (-2%) | 0.85 -> 0.83 | -3% | 56 -> 56 | 125.7 -> 125.0 | 54.6 -> 54.6 |
| `branch_medium` | 9.21 -> 9.28 (+1%) | 13.35 -> 12.13 (-9%) | 3.47 -> 3.35 | -3% | 243 -> 243 | 519.6 -> 519.6 | — |
| `branch_large` | 26.90 -> 26.05 (-3%) | 35.03 -> **32.49 (-7%)** | 10.56 -> **9.94** | **-6%** | 617 -> 617 | 1327.9 -> 1327.9 | 593.2 -> **583.0** |
| `loop_small` | 1.76 -> 1.91 (+8%) | 2.33 -> 2.51 (+8%) | 0.61 -> 0.59 | -4% | 34 -> 34 | 89.5 -> 89.5 | 36.2 -> 36.2 |
| `loop_medium` | 5.27 -> 5.86 (+11%)* | 7.04 -> 7.07 (0%) | 1.75 -> 1.67 | -5% | 124 -> 124 | 297.4 -> 297.4 | — |
| `loop_large` | 16.80 -> 12.73 (-24%) | 17.83 -> 16.99 (-5%) | 4.94 -> **4.67** | **-5%** | 304 -> 304 | 715.2 -> 715.2 | 313.8 -> **306.9** |
| `func_small` | 2.21 -> 1.94 (-12%) | 4.55 -> 2.58 (-43%) | 0.72 -> 0.65 | **-10%** | 47 -> 47 | 91.5 -> 91.5 | 37.0 -> 37.0 |
| `func_medium` | 6.77 -> 7.17 (+6%) | 8.10 -> 7.08 (-13%) | 1.94 -> **1.69** | **-13%** | 161 -> 161 | 279.2 -> 279.2 | — |
| `func_large` | 12.60 -> 17.98 (+43%)* | 16.68 -> **15.44 (-7%)** | 6.03 -> **5.31** | **-12%** | 377 -> 377 | 611.4 -> 611.4 | 249.8 -> **245.5** |
| `array_small` | 2.45 -> 2.41 (-2%) | 4.11 -> 3.13 (-24%) | 0.91 -> **0.72** | **-20%** | 52 -> 52 | 141.6 -> 141.6 | 35.3 -> 35.3 |
| `array_medium` | 13.68 -> 10.16 (-26%) | 15.49 -> **13.87 (-10%)** | 3.57 -> **2.81** | **-21%** | 228 -> 228 | 575.0 -> 575.0 | — |
| `array_large` | 32.66 -> 30.81 (-6%) | 47.01 -> **41.21 (-12%)** | 14.80 -> **10.68** | **-28%** | 684 -> 684 | 1722.2 -> 1722.2 | 403.1 -> 402.7 |
| `unstruct_small` | 1.29 -> 1.19 (-8%) | 1.63 -> 1.57 (-3%) | 0.31 -> 0.27 | **-12%** | 14 -> 11 | 74.5 -> 74.5 | 10.2 -> 10.2 |
| `unstruct_medium` | 5.00 -> 4.79 (-4%) | 5.53 -> 5.24 (-5%) | 0.79 -> 0.71 | **-10%** | 56 -> 39 | 326.0 -> 326.0 | — |
| `unstruct_large` | 17.61 -> 18.29 (+4%) | 19.95 -> 19.67 (-1%) | 2.57 -> **2.21** | **-14%** | 200 -> 135 | 1169.9 -> 1169.9 | 82.4 -> 82.0 |
| `stress_temp_heavy` | 13.62 -> 12.72 (-7%) | 19.49 -> **18.14 (-7%)** | 5.69 -> **5.21** | **-8%** | 423 -> 423 | 804.0 -> 804.0 | 282.6 -> 282.2 |
| `stress_jump_chains` | 14.54 -> 13.39 (-8%) | 14.26 -> **13.15 (-8%)** | 2.24 -> **2.10** | **-6%** | 244 -> 148 | 707.8 -> 707.8 | 45.6 -> 45.6 |

*\*Jitter note: `loop_medium` `Tot(F)` had `min=4.78ms -> 4.66ms` (`stdev=1.29 -> 2.91ms`, `max=15.92ms`), and `func_large` `Tot(F)` had `min=11.87ms -> 12.03ms` (`stdev=0.87 -> 7.51ms`, `max=37.91ms`). Both were transient OS scheduling spikes; `Tot(T)` and `Opt` improved on both.*

### 4.2 Per-Stage Breakdown (Large & Stress Workloads, median ms)

| Workload | `ir_lower` | `optimizer` | `emitter` | `validator` |
| :--- | :---: | :---: | :---: | :---: |
| `straight_large` | 4.03 -> 4.03 | 5.18 -> **4.66 (-10%)** | 0.69 -> **0.52 (-25%)** | 0.85 -> **0.33 (-61%)** |
| `branch_large` | 6.61 -> 6.61 | 10.56 -> **9.94 (-6%)** | 1.41 -> **1.17 (-17%)** | 1.44 -> **0.56 (-61%)** |
| `loop_large` | 3.95 -> 3.97 | 4.94 -> **4.67 (-5%)** | 0.73 -> **0.59 (-19%)** | 0.72 -> **0.34 (-53%)** |
| `func_large` | 4.28 -> 4.22 | 6.03 -> **5.31 (-12%)** | 0.80 -> **0.61 (-24%)** | 0.74 -> **0.31 (-58%)** |
| `array_large` | 8.84 -> 8.64 | 14.80 -> **10.68 (-28%)** | 1.64 -> **1.19 (-27%)** | 1.89 -> **0.67 (-65%)** |
| `unstruct_large` | 3.69 -> 3.49 | 2.57 -> **2.21 (-14%)** | 0.28 -> **0.20 (-29%)** | 0.31 -> **0.15 (-52%)** |
| `stress_temp_heavy` | 4.20 -> 4.23 | 5.69 -> **5.21 (-8%)** | 0.77 -> **0.57 (-26%)** | 0.91 -> **0.35 (-62%)** |
| `stress_jump_chains` | 3.32 -> 3.29 | 2.24 -> **2.10 (-6%)** | 0.50 -> **0.39 (-22%)** | 0.39 -> **0.21 (-46%)** |

### 4.3 Per-Pass Optimizer Breakdown (Large & Stress Workloads, median ms)

| Workload | `SingleUseTempPropagation` | `TempRegisterReuse` | `analyze_liveness` | `JumpThreading` | `FallthroughJumpElimination` | `SelfCopy1` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `straight_large` | 1.913 -> **1.565 (-18.2%)** | 2.723 -> **2.539 (-6.7%)** | 1.54 -> **1.40** | 0.067 -> 0.066 | 0.022 -> 0.022 | 0.043 -> 0.042 |
| `branch_large` | 2.529 -> **2.023 (-20.0%)** | 6.484 -> 6.494 (+0.2%) | 5.43 -> 5.30 | 0.399 -> 0.382 | 0.122 -> 0.123 | 0.092 -> 0.094 |
| `loop_large` | 0.910 -> **0.731 (-19.7%)** | 2.689 -> **2.595 (-3.5%)** | 2.12 -> 2.06 | 0.226 -> 0.231 | 0.063 -> 0.062 | 0.044 -> 0.044 |
| `func_large` | 1.067 -> **0.814 (-23.8%)** | 2.422 -> **2.178 (-10.1%)** | 1.86 -> **1.71** | 0.171 -> 0.171 | 0.069 -> 0.069 | 0.061 -> 0.060 |
| `array_large` | 4.509 -> **3.363 (-25.4%)** | 6.261 -> **5.128 (-18.1%)** | 3.81 -> **2.95** | 0.180 -> 0.176 | 0.037 -> 0.037 | 0.085 -> 0.085 |
| `unstruct_large` | 1.316 -> **1.152 (-12.5%)** | 0.801 -> **0.649 (-19.0%)** | 0.46 -> **0.38** | 0.021 -> 0.021 | 0.009 -> 0.009 | 0.023 -> 0.022 |
| `stress_temp_heavy` | 2.094 -> **1.777 (-15.1%)** | 3.034 -> 2.954 (-2.7%) | 1.74 -> 1.61 | 0.075 -> 0.075 | 0.024 -> 0.024 | 0.050 -> 0.050 |
| `stress_jump_chains` (2 iters) | 0.702 -> **0.512 (-27.0%)** | 0.175 -> **0.117 (-33.0%)** | skipped (0 tmps) | 0.670 -> 0.674 | 0.288 -> 0.292 | 0.078 -> 0.078 |

### 4.4 `cProfile` Call-Count Reductions (`40×` Optimizer)
- `array_large`: **`1,076,161 -> 847,401` calls (-21.3%)**, `1.472s -> 1.196s` (**-18.8%**); `_classify_ir_raw*` `0.127s -> 0.042s` (**-66.9%**).
- `branch_large`: **`854,281 -> 684,641` calls (-19.9%)**, `1.226s -> 1.038s` (**-15.3%**).

### 4.5 Subprocess Cold-Start & JVM Execution Summary
- **Cold-start** (`F` / `T`): unchanged within normal process-launch variance (`straight_small`: `1.7/2.5 -> 1.7/2.1 ms`, `branch_large`: `23.9/43.4 -> 20.9/42.4 ms`, `array_large`: `29.7/58.2 -> 37.1/62.1 ms`).
- **Mindustry JVM runtime & steps**: **20 / 20** workloads identical steps, ticks, final vars, memory, text_buffer, halted flag (`eq=True`). Representative large cases: `array_large` (`684->684` steps, `86->86` ticks), `branch_large` (`322->322` steps, `41->41` ticks), `loop_large` (`808->808` steps, `101->101` ticks), `func_large` (`677->677` steps, `85->85` ticks), `unstruct_large` (`200->135` steps, `25->17` ticks), `stress_jump_chains` (`70->61` steps, `9->8` ticks).

### 4.6 Workloads Improved, Regressed, or Unchanged
- **Improved across optimizer/emit/validate**: **20 / 20** workloads (`Opt`: `-3%` to `-28%`, `emit`: `-17%` to `-29%`, `validator`: `-46%` to `-65%`). Biggest end-to-end `Tot(T)` gains on large workloads: `array_large` (`-12%`), `straight_large` (`-11%`), `stress_jump_chains` (`-8%`), `branch_large` (`-7%`), `func_large` (`-7%`), `stress_temp_heavy` (`-7%`).
- **Memory**: Optimizer peak heap (`OptKiB`) improved on CFG-heavy workloads (`branch_large` `-10.2 KiB`, `loop_large` `-6.9 KiB`, `func_large` `-4.3 KiB`); total compile peak unchanged.
- **Unchanged**: `ir_lower`, `ast_parse`, `ast_validate`, `constant_fold`, emitted MLOG lines, and JVM step/tick counts.
- **Regressed**: None attributable to code changes (only two transient `Tot(F)` spikes on `loop_medium` and `func_large` noted above).

---

## T5 — Semantic Reverification

| Check | Result | Duration | Notes |
| :--- | :---: | :---: | :--- |
| Targeted unit suite (`test_milestone_t_perf`, `k`, `r`, `s`, `f_frontend_perf`) | **41 / 41 Pass** | `0.51s` | Zero failures |
| `python3 run_tests.py --fast` | **1468 / 1468 Pass** | `122.62s` | `0` skipped, `0` failures, `0` errors (was `140.54s` in S) |
| `python3 run_tests.py --jvm` | **726 / 726 Pass** | `36.05s` | `0` skipped, `0` failures, `0` errors |
| `python3 run_tests.py --all` | **2194 / 2194 Pass** | `215.31s` | `0` skipped, `0` failures, `0` errors |
| `tools/benchmark_compiler.py --jvm` (20 workloads) | **20 / 20 `eq=True`** | `~67s` | Determinism, idempotence, MLOG validation, JVM parity |
| `git diff --check` | **Pass** | — | Exit `0` |
| `src/` ↔ `mlog/` mirror check | **Pass** | — | `optimizer.py`, `emitter.py`, `validator.py`, `compiler.py`, `mlog.py` byte-identical |
| `optimize=False` default & `AGENTS.md` | **Preserved** | — | Verified |
| Git staging / commit / push | **None** | — | Left uncommitted per instructions |

---

## Remaining Bottlenecks & Next Recommendations

1. **Dominant remaining host costs** (large programs):
   - Python's C `ast.parse()` (`25–30%` of `Tot(T)` — out of pure-Python control).
   - `Compiler.compile_expr()` & `ConstantFolder._fold_expr()` (`ir_lower` + `constant_fold` ≈ `25–30%` of `Tot(T)`).
   - `TempRegisterReusePass` / `analyze_liveness()` on branch-heavy CFGs (`branch_large`: `6.49 ms` total, `5.30 ms` liveness, `1.76 ms` `build_ir_cfg`) — integer-indexed temp IDs / bitmask liveness (`int` bitsets instead of `Set[str]`) would be the next high-leverage optimizer project if sub-5ms optimization on 600-line branchy programs is ever needed.
2. **Next Milestone Recommendations**:
   - Review and commit accumulated uncommitted Milestones R + S + T diffs locally if desired.
   - Optional follow-up: bitset-based liveness/interference in `TempRegisterReusePass` (keeping `LivenessResult`'s public `Set[str]` API via lazy conversion), or feature/coverage work from Milestone S (multi-key `radar` fixtures, `sun.misc.Unsafe` warning cleanup in `MindustryHarness.java`).
