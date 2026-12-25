# Milestone K3 & K4 — `IROptimizerPipeline` Profiling & Targeted Optimization

- **Date**: 2026-12-22
- **Repository / Branch**: `mlog-py` / `main` (building on preserved uncommitted Milestones G, H, I, and J)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Modules Modified**:
  - `mlog/optimizer.py` / `src/optimizer.py` (synchronized byte-for-byte)
- **Test Suites Added**:
  - `tests/test_milestone_k_optimizer.py` (6 pure-Python regression & mirror checks)
  - `tests/test_milestone_k_jvm.py` (Mindustry `v160.7` JVM parity tests)
  - `run_tests.py` (registered `test_milestone_k_jvm` in `JVM_TEST_MODULES`)

---

## 1. Profiling Methodology (K3)

We profiled `IROptimizerPipeline` (`optimize=True`) on the five prioritized Milestone J/K workloads (`5` warmups, `30` timed iterations via `time.perf_counter()`, `cProfile` over `30x` `IROptimizerPipeline.optimize(ir)`, and `tracemalloc` peak traced heap):

| Workload | AST Nodes | IR Nodes | Emitted Lines (`F`/`T`) | Description |
| :--- | :---: | :---: | :---: | :--- |
| `large_branchy` | 4,065 | 948 | 813 / 813 | 45 nested `if/else` blocks with arithmetic, bitwise, modulo, and `write()` |
| `temp_heavy_30` | 1,821 | 425 | 425 / 425 | 30 deep temporary-generating arithmetic/bitwise expressions (`360` `__tmpN`) |
| `func_heavy_10fn` | 572 | 163 | 132 / 132 | 10 user functions + `IntEnum` + sequential calls (`42` CFG blocks) |
| `raw_heavy_120` | 1,089 | 121 | 121 / 121 | 120 `raw()` / `set()` / `op()` calls (`0` `__tmpN`) |
| `enum_heavy_50` | 635 | 26 | 26 / 26 | 50 `IntEnum` members + 25 expressions (`0` `__tmpN`) |

---

## 2. Baseline Profiling Evidence (K3)

Before K4, `IROptimizerPipeline` consumed `32.121 ms` (`45.5%` of `70.640 ms` `Tot(T)`) on `large_branchy` and `11.822 ms` (`48.1%` of `24.588 ms`) on `temp_heavy_30`. Pass-level instrumentation and `30x` `cProfile` identified five concrete bottlenecks:

1. **Redundant Fixed-Point Re-Runs of `SingleUseTempPropagationPass` (`large_branchy`: `2` calls / `17.077 ms` = `~49%` of optimizer time)**:
   - On `large_branchy`, iteration 1 had `SingleUseTempPropagationPass` return `False`, `JumpThreadingPass` return `True`, and `FallthroughJumpEliminationPass` return `False`.
   - Because `JumpThreadingPass` returned `True`, `IROptimizerPipeline` re-ran `SelfCopyEliminationPass` and `SingleUseTempPropagationPass` from scratch on iteration 2 (`8.5 ms` wasted), even though `JumpThreadingPass` neither creates `IRSet` self-copies nor merges non-empty basic blocks.
2. **Eager Basic-Block & List-Copy Work in `SingleUseTempPropagationPass`**:
   - `_optimize_impl()` unconditionally called `_compute_basic_block_ids()` (two extra scans of the IR including `_collect_referenced_labels` and `_classify_ir_raw`) and `list(ir_in)` before checking whether any `__tmpN` had `len(def_sites) == 1` with an eligible `IRSet` producer/consumer or dead pure producer.
   - Across `large_branchy` (`405` temps) and `temp_heavy_30` (`360` temps), `SingleUseTempPropagationPass` returned `False` after doing full CFG block-ID setup and generator-based barrier scans (`any(... for k in range(...))`).
3. **Redundant `_get_ir_defs_uses()` & `_is_literal_or_constant_token()` inside `analyze_liveness()` (`11.547 ms` on `large_branchy`, `4.249 ms` on `temp_heavy_30`)**:
   - `analyze_liveness()` called `_get_ir_defs_uses(instr, label_names)` for every instruction (invoking `_is_literal_or_constant_token()` on every non-temp token and allocating two lists), only to discard every non-`__tmpN` token immediately via `[d for d in defs if _is_compiler_temp(d)]` and `[u for u in uses if _is_compiler_temp(u)]`.
   - Inside the backward sweep, `_add_interference()` invoked `interference.setdefault(..., set())` (`21,600+` calls in `30x temp_heavy_30`), allocating and discarding empty `set()` objects despite `interference` already being pre-populated.
4. **`isinstance()` & Helper Dispatch Overhead (`1,153,440` `isinstance()` calls in `30x large_branchy`, `0.487s`)**:
   - Every IR node inspection across `_check_safe_layout`, `_get_ir_defs_uses`, `_compute_basic_block_ids`, `build_ir_cfg`, `_rewrite_ir_temps`, and all 5 passes used `isinstance(instr, ...)` on concrete `@dataclass(slots=True)` leaf types.
   - `_is_compiler_temp()` (`177,510` calls / `0.375s` cumtime on `30x large_branchy`) sliced and ran `.isdigit()` on every token, and `build_ir_cfg()` scanned `instructions` three separate times for labels, `__ret_*` sites, and block leaders.
5. **Unnecessary IR List Copying in `FallthroughJumpEliminationPass` & `SelfCopyEliminationPass`**:
   - Both passes always allocated and populated `kept = []` across the full IR even on iterations where zero nodes were removed.

---

## 3. Implemented Optimizations & Trade-offs (K4)

All optimizations were implemented in `mlog/optimizer.py` (mirrored to `src/optimizer.py`) without removing or weakening any pass:

1. **Exact Fixed-Point Phase 1 Scheduling (`IROptimizerPipeline.optimize`)**:
   - Tracks `need_temp_pass`: runs `SelfCopy1` + `SingleUseTempPropagation` on iteration 0, and re-runs them on subsequent iterations **only** if `SelfCopy2` or `FallthroughJumpElimination` mutated the IR (`c2b or c4`). `JumpThreadingPass` alone only retargets jumps to unconditional-jump blocks and cannot expose new self-copies or intra-block single-use temp folds.
2. **Lazy Basic-Block / IR-Copy & Token Caching in `SingleUseTempPropagationPass`**:
   - Computes `_compute_basic_block_ids()` and `list(ir_in)` lazily only when a candidate temp passes the structural `IRSet`/dead-producer check; caches `_is_literal_or_constant_token()` per distinct token within a pass invocation; replaces `any(...)` generator expressions with direct loops.
3. **Temp-Specialized `analyze_liveness()` & Single-Pass `build_ir_cfg()`**:
   - `analyze_liveness()` extracts `__tmpN` defs/uses directly using `type(instr) is ...` and `_is_compiler_temp()` (reusing shared `_EMPTY_TUPLE` for empty operands), bypassing `_get_ir_defs_uses()` and `_is_literal_or_constant_token()`.
   - Pre-initializes `blk.live_in = set(blk.use_set)` so `n_succs == 0` blocks skip fixed-point iteration and `n_succs == 1` fast-paths `succ_in == blk.live_out`.
   - Mutates pre-populated `interference[d]` sets directly instead of calling `_add_interference()` with `.setdefault(..., set())`.
   - Merges `build_ir_cfg()`'s 3 separate instruction loops (`label_to_idx`, `ret_sites`, `leaders`) into a single pass.
   - `TempRegisterReusePass` reuses module-level `_TMP_NAMES` (`__tmp0`–`__tmp511`) and skips `set(reserved_colors)` allocation for isolated temps when `reserved_colors` is empty.
4. **Direct `type(instr) is ...` Dispatch, `_KNOWN_TMP_NAMES` `frozenset`, & Zero-Copy No-Op Scans**:
   - Added `_KNOWN_TMP_NAMES` (`frozenset` of `__tmp0`–`__tmp511`) for $O(1)$ lookup in `_is_compiler_temp()`, fast ASCII range guards in `_is_literal_or_constant_token()`, `type(instr) is ...` across all passes, and lazy `kept = ir[:i]` slicing in `FallthroughJumpEliminationPass` and `SelfCopyEliminationPass`.

**Trade-off Note**: `TempRegisterReusePass` (`analyze_liveness` + `build_ir_cfg`) and `SingleUseTempPropagationPass` remain the two largest costs inside `IROptimizerPipeline` because exact CFG-wide backward liveness and def-use safety checks are required to preserve semantics across branches, loops, `@counter` call/return edges, and opaque `IRRaw` barriers. Neither pass was weakened or removed.

---

## 4. Before / After Benchmarks

Protocol: `5` warmups, `30` timed iterations (`time.perf_counter()` median ms), `tracemalloc` peak KiB, `30x` `cProfile`.

### 4.1 Pipeline, Total Compile Time & Peak Heap

| Workload | `Opt` Before -> After (ms) | `Opt` Delta | `Tot(T)` Before -> After (ms) | `Tot(T)` Delta | `OptKiB` Before -> After | `cProfile` 30x Calls (Before -> After) | `cProfile` 30x Time (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 32.121 -> **13.787** | **-57.1%** | 70.640 -> **49.446** | **-30.0%** | 708.7 -> **613.7 (-13.4%)** | 3,372,901 -> **944,161 (-72.0%)** | 3.899 -> **1.307 (-66.5%)** |
| `temp_heavy_30` | 11.822 -> **5.619** | **-52.5%** | 24.588 -> **19.017** | **-22.7%** | 269.0 -> **226.8 (-15.7%)** | 1,275,871 -> **545,551 (-57.2%)** | 1.294 -> **0.653 (-49.5%)** |
| `func_heavy_10fn` | 2.552 -> **1.411** | **-44.7%** | 8.150 -> **7.276** | **-10.7%** | 91.3 -> **71.8 (-21.4%)** | 308,971 -> **124,891 (-59.6%)** | 0.314 -> **0.153 (-51.3%)** |
| `raw_heavy_120` | 0.788 -> **0.432** | **-45.2%** | 10.924 -> **10.390** | **-4.9%** | 18.5 -> **11.6 (-37.3%)** | 147,931 -> **64,351 (-56.5%)** | 0.128 -> **0.069 (-46.1%)** |
| `enum_heavy_50` | 0.180 -> **0.111** | **-38.3%** | 3.852 -> 3.932 | noise (<0.1ms) | 3.4 -> 3.4 | 35,281 -> **16,471 (-53.3%)** | 0.030 -> **0.017 (-43.3%)** |

### 4.2 Per-Pass & Liveness Breakdown (Before -> After, avg ms / invocations per run)

| Workload | `single_use` | `reg_reuse` | `analyze_liveness` | `build_ir_cfg` | `jump_thread` + `fallthrough` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `large_branchy` | 17.077 (2x) -> **3.672 (1x)** | 14.707 -> **7.998** | 11.547 -> **5.937** | 3.273 -> **2.315** | 2.090 -> **1.208** |
| `temp_heavy_30` | 4.389 (1x) -> **2.132 (1x)** | 6.122 -> **3.155** | 4.249 -> **1.718** | 0.481 -> **0.136** | 0.263 -> **0.102** |
| `func_heavy_10fn` | 0.804 (1x) -> **0.353 (1x)** | 1.459 -> **0.807** | 1.202 -> **0.599** | 0.407 -> **0.283** | 0.147 -> **0.081** |
| `raw_heavy_120` | 0.496 (1x) -> **0.281 (1x)** | 0.063 -> 0.065 | 0.637 -> **0.221** | 0.137 -> **0.047** | 0.075 -> **0.025** |
| `enum_heavy_50` | 0.119 (1x) -> **0.071 (1x)** | 0.019 -> 0.018 | 0.155 -> **0.060** | 0.039 -> **0.016** | 0.025 -> **0.007** |

---

## 5. Semantic Verification (K5)

- **Exact MLOG, Label, `SourceLocation`, & Idempotence Parity**: Verified across all 5 stress workloads (`large_branchy`, `temp_heavy_30`, `func_heavy_10fn`, `raw_heavy_120`, `enum_heavy_50`) and all 23 compilable `examples/compiler/*.py` files (`optimize(optimize(ir)) == optimize(ir)`, non-null `SourceLocation` on every emitted IR node, `@counter` layout preservation, and `optimize=False` default).
- **Mindustry `v160.7` JVM Differential Parity (`tests/test_milestone_k_jvm.py`)**: Verified identical `vars`, `memory`, `text_buffer`, `message` (step count), `ticks`, and `halted` state between `optimize=False` and `optimize=True`:
  - `large_branchy`: `RUN_OK:438`, `55` ticks, `halted=True`
  - `temp_heavy_30`: `RUN_OK:425`, `54` ticks, `halted=True` (with reduced unique `__tmpN` registers)
  - `func_heavy_10fn`: `RUN_OK:112`, `14` ticks, `halted=True`
  - `raw_heavy_120`: `RUN_OK:121`, `16` ticks, `halted=True`
  - `enum_heavy_50`: `RUN_OK:26`, `4` ticks, `halted=True`

---

## 6. Remaining Bottlenecks & Recommended Next Milestone

1. **Remaining Host Bottlenecks**:
   - With `optimize=True`, `IROptimizerPipeline` is now down to `~19%–30%` of total compile time (`13.79 ms` on `large_branchy`, `5.62 ms` on `temp_heavy_30`, `1.41 ms` on `func_heavy_10fn`); remaining optimizer time is split between CFG/liveness (`analyze_liveness`: `5.94 ms` on `large_branchy`) and `SingleUseTempPropagationPass` initial operand scan (`3.67 ms` on `large_branchy`, `2.13 ms` on `temp_heavy_30`).
   - Python's C `ast.parse()` remains `~35%–45%` of `compile_py(..., optimize=False)` time on large files.
2. **Remaining Tracked Out-of-Scope Items & Recommended Next Milestone**:
   - **Review and commit** accumulated uncommitted Milestones G, H, I, J, and K cleanly on `main` (keeping `docs/COMPILER_PERFORMANCE_AUDIT.md` separate unless intended).
   - **Next engineering focus**: Lexical `is_content_shadowed()` scope in the decompiler and direct `type(node)` dispatch in `_DSLSymbolASTVisitor` (`mlog/decompiler/dsl_symbols.py`), plus optional def-use sharing between `SingleUseTempPropagationPass` and `TempRegisterReusePass` if further `optimize=True` speedup is ever desired.
