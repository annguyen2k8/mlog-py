# Milestone 6 — `P2-3A` Performance & Correctness Remediation

- **Workstream**: `P2-3A` — Optimizer Liveness Bitsets & Shared Def-Use Analysis (Remediation)
- **Branch**: `optimizer/liveness-and-defuse`
- **Base Commit (`main`)**: `cbbe6ca65e9938c17721fbff85ace142e099a7bc`
- **Target Baseline (`P2-3A` initial)**: `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861`
- **Source Independent Review**: `docs/P2_3A_INDEPENDENT_REVIEW.md` (Gemini 4 Helium — High, Verdict: `PASS WITH CONDITIONS`)
- **Implementer**: Gemini 4 Neon (High)
- **Date**: 2026-12-25
- **Toolchain**: `Python 3.14.10`, `ruff 0.17.6`, `isort 9.0.2`, Mindustry `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`)
- **Next Gate**: Fresh-context independent adversarial review by Gemini 4 Helium (High)

---

## 1. Executive Summary

All five actionable findings (`F1`–`F5`) from the independent adversarial review of `d33bd6a` have been resolved on `optimizer/liveness-and-defuse` while preserving strict semantic equivalence, public API signatures, and the `compile_py(..., optimize=False)` default:

| Finding | Severity | Status | Key Outcome |
| :--- | :---: | :---: | :--- |
| **F1** — Sparse reserved-color allocation | MEDIUM | **Resolved** | Hybrid bitmask (`< min(num_temps, 4096)`) + sparse `set[int]` (`>= dense_limit`). On `__tmp10000000`: **`50.061ms -> 0.262ms`** (**191× faster**) and **`31,254.1 KiB -> 6.8 KiB`** (**4,596× lower peak memory**); faster and `-67%` lower memory than `cbbe6ca`. |
| **F2** — Dense live-temp iteration regression | MEDIUM | **Resolved** | Eliminated symmetrization for `TempRegisterReusePass` via unsymmetrized palette color-class bitmask coloring, added single-acyclic-block fast path, byte-lookup bit scanning for wide dense masks (`_BYTE_BIT_OFFSETS`), and zero-temp `du` table release. `clique_100` **`-69.1%`** vs base (`+75.8%` on `d33bd6a`), `clique_300` **`-74.9%`** vs base (`+100.7%` on `d33bd6a`), `straight_large` **`-3.3%`**, `stress_temp_heavy` **`-2.1%`**, `stress_jump_chains` peak mem **`45.6 KiB`** (down from `62.2 KiB` on `d33bd6a`), aggregate 20 workloads **`-13.4%`** wall-clock / **`-38.2%`** peak memory. |
| **F3** — Stale same-length def-use cache | LOW | **Resolved** | Added exact immutable structural snapshot + `label_names` + `valid` flag validation (`_is_def_use_valid`) for all direct callers (`_trusted_def_use=False` default), while retaining the zero-overhead trusted path inside `IROptimizerPipeline.optimize()`. |
| **F4** — Adversarial test coverage (+ label-collision fix) | LOW | **Resolved** | Upgraded `_assert_matches_reference` to check `_build_compact_cfg` and bitmask parity directly; instrumented `c1`/`c2`/`c3`/`c4` pipeline invalidation; added adversarial tests for irreducible/unreachable/empty/singleton/dup-dest CFGs, high pinned temps, dense cliques, stale caches, and label collisions. Also fixed a real label-collision miscompilation bug discovered while testing `IRLabel("__tmp0")`. |
| **F5** — Duplicated token scanning | LOW | **Resolved** | Extracted single-source-of-truth `_extract_ir_raw_tokens(instr)` shared across `_get_ir_defs_uses`, `_build_ir_def_use`, and `_analyze_liveness_bitsets`, plus local `_register_temp` closure and SSOT `_is_compiler_temp` slow-path delegation. |

---

## 2. Finding-by-Finding Root Cause, Changes & Verification

### F1 — Sparse Reserved-Color Allocation [MEDIUM]

- **Root Cause**: `d33bd6a` encoded every pinned temporary index into a single dense integer bitmask (`reserved_color_mask |= 1 << int(t[5:])`), then copied and inverted that integer for every unpinned temporary (`((~forbidden) & (forbidden + 1))`). A single pinned `__tmp10000000` created a ~1.25 MiB integer whose repeated copies consumed `~31.25 MiB` peak memory and `~50ms` wall-clock time (and `__tmp1000000000` would allocate >125 MiB per copy).
- **Changes** (`mlog/optimizer.py`, mirrored to `src/optimizer.py`):
  - Introduced `_RESERVED_COLOR_DENSE_LIMIT = 4096` and computed `dense_limit = min(num_temps, _RESERVED_COLOR_DENSE_LIMIT)`.
  - Pinned (and temp-named label) indices `c < dense_limit` populate `reserved_color_mask` (bounded to at most `min(num_temps, 4096)` bits $\le 512$ bytes).
  - High sparse indices `c >= dense_limit` are stored in `reserved_high: Optional[set[int]]`.
  - New color allocation uses `O(1)` lowest-zero-bit extraction on `used_or_reserved_mask` below `dense_limit`, and monotonically advances `next_high_color` past `reserved_high` if `c >= dense_limit`.
- **Tests**: `TestBitsetLivenessAndSharedDefUse.test_sparse_high_index_pinned_temps_f1` verifies `__tmp10000`, `__tmp1000000`, `__tmp10000000`, and `__tmp1000000000` (asserting exact coloring and `peak_bytes < 256 KiB`), plus dense-to-sparse spillover across `_RESERVED_COLOR_DENSE_LIMIT` (`4096`, `4098` pinned -> unpinned assigned `4097`, `4099`, `4100`, `4101`).

### F2 — Dense Live-Temp Iteration Regression [MEDIUM]

- **Root Cause**:
  1. `d33bd6a` ran an `O(E)` bit-by-bit `while m: lsb = m & -m; ...; m ^= lsb` symmetrization loop in `_analyze_liveness_bitsets` and a second `O(E)` bit-by-bit loop in `TempRegisterReusePass._optimize_impl` to build `forbidden`. On dense multi-word bitmasks (`clique_100`, `clique_300`), each edge allocated ~5–6 multi-word `PyLong` objects (hundreds of thousands of heap allocations on `clique_300`, regressing wall-clock `+75%..+101%` and `tracemalloc` wall-clock by `>100×`).
  2. On single-block temp-heavy workloads (`straight_large`, `stress_temp_heavy`), `d33bd6a` additionally ran a redundant forward `use_mask`/`def_mask` pass and computed `live & ~d_mask` twice per single-def instruction.
  3. On zero-temp workloads (`stress_jump_chains`), `SingleUseTempPropagationPass._optimize_with_def_use` retained `n`-element `instr_defs`/`instr_uses`/`instr_barriers`/`const_cache` tables in `shared_def_use` across `JumpThreadingPass` and `FallthroughJumpEliminationPass`, inflating peak memory by `+38%` (`45.0 -> 62.2 KiB`).
- **Changes** (`mlog/optimizer.py`, mirrored to `src/optimizer.py`):
  - **Unsymmetrized palette color-class coloring**: `_analyze_liveness_bitsets(..., symmetrize=False)` skips symmetrization completely for `TempRegisterReusePass`. Greedy coloring maintains `palette_colors`, `palette_members[k]` (bitmask of vertices `< i` with color `palette_colors[k]`), and `palette_forbids[k]` (union of `interference_masks[v]` for `v` in slot `k` with upper-triangle bits `adj >= bit_v`), plus `all_forbids`. An undirected edge `{v, i}` (`v < i`) conflicts iff `(adj & palette_members[k]) or (palette_forbids[k] & bit_i)`. When `all_forbids` has no bit at `i` (100% of forward-SSA workloads and forward cliques), only a single C bitwise AND `adj & palette_members[k]` is tested per color class, eliminating all per-edge big-int `m & -m` loops.
  - **Byte-table bit decoding & symmetrization** (`_BYTE_BIT_OFFSETS`): For public `analyze_liveness()` (`symmetrize=True`), `_decode_bitmask`, `_symmetrize_interference_masks`, and `pinned_mask` extraction adaptively switch to `int.to_bytes(..., "little")` + 256-entry `_BYTE_BIT_OFFSETS` lookup whenever `mask.bit_length() > 64 and mask.bit_count() > 8`, eliminating multi-word `PyLong` churn on dense graphs while keeping 1-word `m & -m` for small masks.
  - **Single-acyclic-block fast path & single-invert backward sweep**: For `num_blocks == 1 and not succs_list[0]` when `not build_full_cfg`, skips the redundant forward `use_mask`/`def_mask` pass and derives `live_in_masks[0]` directly from `live` at the end of the backward sweep; eliminates duplicate `live & ~d_mask` computation on single-def instructions.
  - **Zero-temp def-use table release**: When `not def_sites and not du.use_sites`, `SingleUseTempPropagationPass._optimize_with_def_use` clears `instr_defs`, `instr_uses`, `instr_barriers`, and `const_cache` before returning `du`, restoring `stress_jump_chains` peak memory to `45.6 KiB` while retaining the `O(1)` early exit in `TempRegisterReusePass`.
- **Tests**: `TestBitsetLivenessAndSharedDefUse.test_dense_cliques_forward_and_reversed_coloring_f2` plus 600-program differential CFG fuzzer vs `cbbe6ca` (`0/600` diffs) and 20/20 standard workload IR & liveness equivalence.

### F3 — Stale Same-Length Def-Use Cache [LOW]

- **Root Cause**: `_analyze_liveness_bitsets` and `TempRegisterReusePass._optimize_impl` checked only `len(def_use.instr_defs) == len(ir)`. Direct callers mutating IR nodes or passing a different same-length IR list silently reused stale def-use tables.
- **Changes** (`mlog/optimizer.py`, mirrored to `src/optimizer.py`):
  - Added `source_ir`, `source_len`, `source_labels`, `source_snapshot`, and `valid` fields to `_IRDefUseInfo`.
  - Added `_ir_structural_snapshot(ir)` (capturing exact immutable per-node semantic tuples with zero hash-collision risk) and `_is_def_use_valid(def_use, ir, label_names, *, trusted=False)`.
  - `_build_ir_def_use` and `SingleUseTempPropagationPass._optimize_with_def_use` capture exact snapshots by default (`_include_snapshot=True`); `SingleUseTempPropagationPass` marks `du.valid = False` immediately on any mutation.
  - All direct calls to `TempRegisterReusePass._optimize_impl` and `_analyze_liveness_bitsets` default to `_trusted_def_use=False`, enforcing exact structural + label equality and falling back to a fresh scan on any mismatch.
  - `IROptimizerPipeline.optimize()` (which privately copies `ir = list(instructions)` and invalidates `shared_def_use` across all `c1`/`c2`/`c3`/`c4` mutations) passes `_include_snapshot=False` and `_trusted_def_use=True` (still enforcing `valid`, `source_len == len(ir)`, and `source_ir is ir`), preserving the zero-overhead pipeline path.
- **Tests**: `TestBitsetLivenessAndSharedDefUse.test_stale_same_length_def_use_cache_rejected_f3` tests different same-length list, in-place element replacement, in-place `IRNode` field/args mutation, `label_names` mutation, and 0-temp `SingleUse` cache followed by same-length mutation.

### F4 — Adversarial Test Coverage & Label-Collision Fix [LOW]

- **Root Cause**: `TestBitsetLivenessAndSharedDefUse` previously checked only idempotence for pipeline invalidation, did not directly compare `_build_compact_cfg` against `build_ir_cfg`, and lacked adversarial CFG and label-collision tests.
- **Soundness Defect Discovered & Fixed During F4**: When an IR contained `IRLabel(name="__tmp0")` alongside unpinned `__tmp2`, `analyze_liveness` excluded `"__tmp0"` from `all_temps`/`pinned_temps`, causing `TempRegisterReusePass` to assign color `0` (`__tmp0`) to `__tmp2`. Downstream `Emitter` then resolved `set y __tmp0` to label address `0` (`set y 0`), silently miscompiling the program. Fixed in `TempRegisterReusePass._optimize_impl` by reserving `int(lbl[5:])` (via the F1 hybrid representation) for any `lbl in label_names` matching `_is_compiler_temp(lbl)`.
- **Tests Added** (`tests/test_ir_optimizer.py`):
  - Upgraded `_assert_matches_reference` to verify `_build_compact_cfg` `(starts, ends, succs)` == `build_ir_cfg` and `_analyze_liveness_bitsets(..., def_use=du)` == `def_use=None` bitmasks on every test case.
  - Upgraded `test_shared_def_use_invalidation_on_pipeline_mutations` with instrumentation proving actual `def_use` reuse on no-op/`c1`-only and actual invalidation (`def_use is None`) on `c2`, `c3`-only, `c4`, and `max_iterations=0/1`.
  - Added `test_compact_cfg_and_adversarial_cfg_topologies_f4`: empty/singleton CFGs, consecutive labels, irreducible two-entry loop, unreachable blocks & dead cycle, duplicate conditional-jump/fallthrough edge, duplicate `__ret_f` return sites, duplicate multi-output `ulocate`, invalid-arity `stop`/`end`/`unpackcolor`, and raw barriers (`sync`/`set`/`op`/`jump`).
  - Added `test_label_collision_with_temp_names_f4`: verifies `IRLabel("__tmp0")` & `IRLabel("__tmp10000000")` exclusion, color reservation (`__tmp2 -> __tmp1`), clean `Emitter` output (`set y __tmp1`), and `IRSet("__ret_f", "__tmp0")` label reference handling.

### F5 — Duplicated Token Scanning [LOW]

- **Root Cause**: `_get_ir_defs_uses`, `_build_ir_def_use`, and `_analyze_liveness_bitsets` duplicated `IRRaw` operand classification/extraction (`_classify_ir_raw_fast`, `_RAW_KW_FSETS`, barrier handling), inline `__tmpN` parsing (19 copies), and temp-registration boilerplate (11 copies).
- **Changes** (`mlog/optimizer.py`, mirrored to `src/optimizer.py`):
  - Extracted `_extract_ir_raw_tokens(instr: IRRaw)` as the single source of truth for `IRRaw` def/use/barrier extraction across all three callers (with a zero-allocation `args` fast path when `not def_set and not kw_set`).
  - Extracted local `_register_temp(tok)` closure inside `_analyze_liveness_bitsets` (invoked only on first appearance of each temp, zero call overhead on cache hit).
  - Replaced repeated inline `len(tok) > 5 and tok.startswith("__tmp") and tok[5:].isdigit()` checks with `tok in known_tmps or (tok.startswith("__tmp") and is_temp(tok))`, keeping `_is_compiler_temp` as SSOT without adding function-call overhead for non-temp identifiers.
- **Note on Pre-existing F6 (`INFO`)**: Pre-existing Unicode digit handling (`__tmp²` in `_is_compiler_temp`'s `str.isdigit()`) and leading-zero temps (`__tmp00`) are identical on `cbbe6ca` and `d33bd6a` and were intentionally left unchanged to avoid unrequested scope creep.

---

## 3. Reproducible Benchmark Comparison (vs. `cbbe6ca` and `d33bd6a`)

All timings below were measured with an **interleaved** in-process benchmark harness comparing `cbbe6ca` (`Base`), `d33bd6a` (`P2-3A initial`), and the remediated `mlog/optimizer.py` (`Remed`). Uninstrumented wall-clock medians were collected separately from `tracemalloc` peak memory measurements (`gc.collect()` before each peak-memory capture).

### 3.1 F1 — Sparse High-Index Pinned Temporaries (11 Interleaved Trials, `TempRegisterReusePass`)

| Pinned Temp | Base Wall (ms) | `d33bd6a` Wall (ms) | **Remed Wall (ms)** | Base Peak (KiB) | `d33bd6a` Peak (KiB) | **Remed Peak (KiB)** | `d33bd6a` TM Wall (ms) | **Remed TM Wall (ms)** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `__tmp10000` | 0.219 | 0.231 | **0.180** | 20.8 | 35.4 | **6.8** | 3.430 | **1.920** |
| `__tmp1000000` | 0.271 | 4.522 | **0.267** | 20.8 | 3,129.1 | **6.8** | 7.825 | **1.950** |
| `__tmp10000000` | 0.272 | 50.061 | **0.262** | 20.8 | 31,254.1 | **6.8** | 54.017 | **2.102** |
| `__tmp1000000000` | 0.220 | *(>125 MiB/copy)* | **0.189** | 20.8 | — | **6.8** | — | — |

### 3.2 F2 — Dense Cliques (11 Interleaved Trials, `TempRegisterReusePass`)

| Clique Workload | Base Wall (ms) | `d33bd6a` Wall (ms) | **Remed Wall (ms)** | **Wall vs Base** | Base Peak (KiB) | `d33bd6a` Peak (KiB) | **Remed Peak (KiB)** | **Mem vs Base** | Base TM Wall (ms) | `d33bd6a` TM Wall (ms) | **Remed TM Wall (ms)** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `clique_100` | 4.22 | 7.41 (+75.8%) | **1.30** | **-69.1%** | 892.1 | 32.1 | **28.6** | **-96.8%** | 20.5 | 945.0 | **47.3** |
| `clique_100_rev` | 4.58 | 7.83 (+71.0%) | **1.64** | **-64.3%** | 902.6 | 32.1 | **32.6** | **-96.4%** | 23.0 | 947.0 | **48.4** |
| `clique_300` | 34.02 | 68.29 (+100.7%) | **8.53** | **-74.9%** | 2,615.5 | 95.1 | **86.7** | **-96.7%** | 88.2 | 9,003.5 | **418.9** |
| `clique_300_rev` | 36.02 | 68.26 (+89.5%) | **10.11** | **-71.9%** | 2,661.8 | 95.1 | **97.9** | **-96.3%** | 94.9 | 8,958.2 | **423.8** |

### 3.3 All 20 Standard Compiler Workloads (15 Interleaved Trials, `IROptimizerPipeline.optimize()`)

| Workload | Base (ms) | `d33bd6a` (ms) | **Remed (ms)** | **Wall vs Base** | Base (KiB) | `d33bd6a` (KiB) | **Remed (KiB)** | **Mem vs Base** | IR & Liv Eq |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `straight_small` | 0.359 | 0.332 | **0.323** | -9.8% | 22.9 | 16.5 | **16.5** | -28.2% | OK |
| `straight_medium` | 1.332 | 1.379 | **1.231** | -7.5% | 84.6 | 69.7 | **66.2** | -21.8% | OK |
| `straight_large` | 4.629 | 4.747 | **4.478** | **-3.3%** | 226.4 | 205.9 | **201.2** | -11.1% | OK |
| `branch_small` | 0.664 | 0.542 | **0.546** | -17.7% | 52.7 | 25.4 | **25.8** | -51.1% | OK |
| `branch_medium` | 3.102 | 2.423 | **2.459** | -20.7% | 220.0 | 109.3 | **107.8** | -51.0% | OK |
| `branch_large` | 8.872 | 6.616 | **6.742** | -24.0% | 582.4 | 287.7 | **280.6** | -51.8% | OK |
| `loop_small` | 0.440 | 0.330 | **0.351** | -20.2% | 34.4 | 14.5 | **15.1** | -56.0% | OK |
| `loop_medium` | 1.500 | 1.114 | **1.139** | -24.0% | 119.5 | 45.8 | **45.9** | -61.6% | OK |
| `loop_large` | 3.935 | 2.803 | **2.892** | -26.5% | 306.3 | 118.0 | **117.0** | -61.8% | OK |
| `func_small` | 0.509 | 0.417 | **0.427** | -16.2% | 35.4 | 17.2 | **17.8** | -49.6% | OK |
| `func_medium` | 1.449 | 1.164 | **1.168** | -19.4% | 110.1 | 50.1 | **50.3** | -54.3% | OK |
| `func_large` | 3.431 | 2.834 | **2.722** | -20.7% | 244.9 | 109.9 | **108.8** | -55.6% | OK |
| `array_small` | 0.590 | 0.538 | **0.532** | -9.8% | 34.3 | 25.6 | **25.2** | -26.5% | OK |
| `array_medium` | 2.600 | 2.495 | **2.457** | -5.5% | 125.2 | 106.8 | **104.9** | -16.2% | OK |
| `array_large` | 9.049 | 8.646 | **8.280** | -8.5% | 402.0 | 341.8 | **336.6** | -16.3% | OK |
| `unstruct_small` | 0.160 | 0.154 | **0.167** | +4.5% | 9.3 | 6.3 | **6.3** | -32.3% | OK |
| `unstruct_medium` | 0.580 | 0.534 | **0.562** | -3.1% | 27.5 | 20.1 | **20.1** | -26.8% | OK |
| `unstruct_large` | 2.005 | 1.913 | **1.947** | -2.9% | 81.4 | 70.1 | **70.1** | -13.9% | OK |
| `stress_temp_heavy` | 4.783 | 5.148 | **4.682** | **-2.1%** | 281.6 | 225.3 | **220.8** | -21.6% | OK |
| `stress_jump_chains` | 1.919 | 1.877 | **1.862** | **-3.0%** | 45.0 | 62.2 | **45.6** | **+1.4%** | OK |
| **TOTAL (20/20)** | **51.909** | **46.005** | **44.966** | **-13.4%** | **3,045.9** | **1,928.0** | **1,882.5** | **-38.2%** | **20/20** |

---

## 4. Validation Matrix & Exact Results

| # | Validation Check | Exit | Exact Result |
| :-: | :--- | :-: | :--- |
| 1 | Focused optimizer + API + JVM tests (`PYTHONDEVMODE=1 python3 -m unittest tests.test_ir_optimizer tests.test_milestone_r_optimizer tests.test_milestone_s_optimizer tests.test_milestone_r_jvm tests.test_milestone_s_jvm tests.test_public_api_contracts -v`) | `0` | `Ran 90 tests in 19.778s — OK` (`0` skips, `0` warnings) |
| 2 | Full suite (`python3 run_tests.py --all`) | `0` | `Ran: 2263 \| Passed: 2263 \| Skipped: 0 \| Failures: 0 \| Errors: 0` (`188.87s`) |
| 3 | Full suite under `PYTHONDEVMODE=1` (`PYTHONDEVMODE=1 python3 run_tests.py --all`) | `0` | `Ran: 2263 \| Passed: 2263 \| Skipped: 0 \| Failures: 0 \| Errors: 0` (`189.96s`) |
| 4 | `ruff check .` (`0.17.6`) | `0` | `All checks passed!` |
| 5 | `isort --check-only .` (`9.0.2`) | `0` | `Skipped 12 files` |
| 6 | Mirror parity (`cmp -s mlog/optimizer.py src/optimizer.py` + full tree scan) | `0` | `common=50 same=48 diffs=['__init__.py', 'mlog.py'] init_eq_src_mlog=True` |
| 7 | Protected `7` `.pyi` stubs + `AGENTS.md` + `../Mindustry` | `0` | `0` diff bytes vs `cbbe6ca`; `../Mindustry` clean at `17012d61d9e4c3cbd9820d87e81c24495486ac53` |
| 8 | Instrumented JVM differential checks (`test_milestone_r_jvm` + `test_milestone_s_jvm`) | `0` | `9/9` methods `OK`; `r_cmp=121`, `s_cmp=43` (+1 `op rand` = `165/165`) |
| 9 | 20/20 JVM benchmark workload equivalence (`python3 tools/benchmark_compiler.py --jvm --warmups 1 --repeats 3 --jvm-warmups 0 --jvm-repeats 1`) | `0` | **`20/20`** workloads executed on Mindustry `v160.7` JVM with **`eq=True`** |
| 10 | Independent interleaved benchmark + 600-program differential random CFG fuzzer vs `cbbe6ca` | `0` | `20/20` standard workloads + `4/4` dense cliques + `4/4` F1 high-index cases + `600/600` random CFGs `0` mismatches |

---

## 5. Limitations & Notes

1. **`unstruct_small` micro-overhead (`+7 µs` / `+4.5%`)**: `unstruct_small` (`0.160 -> 0.167ms`) is dominated by `IRRaw` instructions (~14 nodes total) and reflects the tiny Python call overhead of the shared `_extract_ir_raw_tokens` helper introduced in F5. Medium (`-3.1%`) and large (`-2.9%`) unstructured workloads remain faster than `cbbe6ca`, and peak memory drops `-32.3%` on `unstruct_small`.
2. **`tracemalloc`-instrumented wall-clock on `clique_300`**: While uninstrumented `clique_300` is now **-74.9% faster than `cbbe6ca`** (`34.02 -> 8.53ms`) and `tracemalloc` wall-clock improved **21.5×** over `d33bd6a` (`9,003.5 -> 418.9ms`), `tracemalloc` wall-clock on `clique_300` remains higher than pure `set[str]` (`88.2ms`) because each `adj & palette_members[k]` bitwise AND allocates a transient Python integer whose traceback `tracemalloc` records. Peak memory remains `-96.7%` lower (`2,615.5 -> 86.7 KiB`).
3. **Pre-existing F6 (`INFO`)**: Unicode digits (`__tmp²`) were resolved in Milestone 7 (`R1`, §7 below); leading-zero ASCII temps (`__tmp00`) remain accepted consistently with `int(suffix)`.

---

## 6. Git State

- **Active Branch**: `optimizer/liveness-and-defuse`
- **Base (`main`)**: `cbbe6ca65e9938c17721fbff85ace142e099a7bc` (untouched; not merged)
- **Prior Branch Head**: `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861` (history preserved, no rewrite)
- **Files Changed in Remediation Commit**:
  - `mlog/optimizer.py`
  - `src/optimizer.py` (byte-for-byte mirror)
  - `tests/test_ir_optimizer.py`
  - `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`
  - `docs/MILESTONE_6_P2_3A_REMEDIATION.md`
  - `.agents/memory/handoff.md`
  - `docs/HANDOFF.md`
- **Untouched Protected Paths**: `AGENTS.md`, `../Mindustry`, and all `7` generated `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`).

---

## 7. Milestone 7 Addendum — `R1` Unicode Temporary Name Remediation

- **Prior Remediation Commit (preserved)**: `d0f3a853c70dc106ab5539fde31c07dc9af1b7c9`
- **Source Targeted Review**: `docs/P2_3A_REMEDIATION_INDEPENDENT_REVIEW.md` (Gemini 4 Helium — High, Verdict: `PASS WITH CONDITIONS`)
- **Implementer**: Gemini 4 Neon (High)
- **Date**: 2026-12-25
- **Next Gate**: Targeted independent review of `R1` and confirmation that `F1`–`F5` remain resolved by Gemini 4 Helium (High).

### 7.1 `R1` Fix — ASCII Decimal Suffix Guard (`mlog/optimizer.py`, mirrored to `src/optimizer.py`)

- **Root Cause**: `_is_compiler_temp` used `name[5:].isdigit()`, which matches non-ASCII Unicode digits (e.g., superscript `²`, Arabic-Indic `٠`, Devanagari `०`, fullwidth `０`, subscript `₂`). The `F4` label-collision reservation loop in `TempRegisterReusePass._optimize_impl` calls `int(lbl[5:])` on any label matching `_is_compiler_temp`, causing `IRLabel("__tmp²")` to raise `ValueError: invalid literal for int() with base 10: '²'`.
- **Change**: Updated `_is_compiler_temp` (`mlog/optimizer.py:151-158`, single source of truth guarding all `int(...[5:])` call sites in `mlog/optimizer.py`) to require `suffix.isascii() and suffix.isdigit()`, guaranteeing that every recognized temporary suffix consists exclusively of ASCII decimal digits `'0'..'9'` and parses cleanly via `int(suffix)`.
- **Regression Test**: Added `TestBitsetLivenessAndSharedDefUse.test_unicode_and_malformed_temp_names_r1` (`tests/test_ir_optimizer.py:1446-1544`), covering:
  - Valid ASCII names (`__tmp0`, `__tmp12`), leading zeros (`__tmp00`, `__tmp012`), and large ASCII indices (`__tmp10000000`, `__tmp1000000000`).
  - Empty and malformed ASCII suffixes (`__tmp`, `__tmpa`, `__tmp-1`, `__tmp+1`, `__tmp1_0`, `__tmp 0`).
  - Unicode superscript and non-ASCII digits (`__tmp²`, `__tmp³`, `__tmp₂`, `__tmp٠`, `__tmp०`, `__tmp０`, `__tmp①`) as both `IRLabel` and operand tokens through `analyze_liveness`, `TempRegisterReusePass`, and `IROptimizerPipeline`.
  - Preservation of the `IRLabel("__tmp0")` (and `IRLabel("__tmp00")`) collision fix and `Emitter` output.

### 7.2 `R2` — Documented Limitation (Out of Scope)

- `_ir_structural_snapshot` guarantees exact mutation detection for all five built-in IR node types (`IROp`, `IRSet`, `IRJump`, `IRLabel`, `IRRaw`).
- Custom `IRNode` subclasses using `__slots__` (without `__dict__`) or mutable container attributes (`list`/`dict`/`set`) in `__dict__` are not fully covered for in-place mutation detection. Support for custom subclass snapshots is intentionally deferred.

### 7.3 `R3` — Follow-Up Coverage Backlog (Non-Blocking)

1. `c2` + `c2b` (`SelfCopy2`) interaction and mid-pipeline exception propagation in `test_shared_def_use_invalidation_on_pipeline_mutations`.
2. Duplicate `IRLabel` names and singleton `IRJump` / `IRSet("@counter", ...)` in `test_compact_cfg_and_adversarial_cfg_topologies_f4`.
3. Asymmetric / upper-triangle `interference_masks` test directly exercising the `all_forbids & bit_i` (`palette_forbids[k] & bit_i`) palette coloring branch.
4. `IRLabel("__tmp4096")` colliding directly with the dense/sparse reserved-color spillover boundary.
5. Explicit unit test asserting `du.valid is False` rejection under `_trusted_def_use=True`.

### 7.4 Milestone 7 Validation Results

| # | Check | Exit | Exact Result |
| :-: | :--- | :-: | :--- |
| 1 | `ruff check .` | `0` | `All checks passed!` |
| 2 | `isort --check-only .` | `0` | `Skipped 12 files` |
| 3 | Mirror parity (`cmp -s mlog/optimizer.py src/optimizer.py` + tree scan) | `0` | `OPT_MIRROR_OK`; `common=50 same=48 diffs=['__init__.py', 'mlog.py'] init_eq_src_mlog=True` |
| 4 | Protected `7` `.pyi` stubs + `AGENTS.md` + `../Mindustry` | `0` | `0` diff bytes vs `cbbe6ca`; `../Mindustry` clean at `17012d61d9e4c3cbd9820d87e81c24495486ac53` |
| 5 | Focused optimizer + API + JVM + agent memory (`PYTHONDEVMODE=1 python3 -m unittest tests.test_ir_optimizer tests.test_milestone_r_optimizer tests.test_milestone_s_optimizer tests.test_milestone_r_jvm tests.test_milestone_s_jvm tests.test_public_api_contracts tests.test_agent_memory -v`) | `0` | `Ran 97 tests in 22.671s — OK` (`0` skips, `0` warnings) |
| 6 | Instrumented JVM differential (`test_milestone_r_jvm` + `test_milestone_s_jvm`) | `0` | `JVM r: run=5 ok=True cmp=121`; `JVM s: run=4 ok=True cmp=43` (`+1 op rand` = `165/165`) |
| 7 | Benchmark equivalence (`python3 tools/benchmark_compiler.py --jvm --warmups 1 --repeats 3 --jvm-warmups 0 --jvm-repeats 1`) | `0` | `20/20` workloads `eq=True` |
| 8 | Full suite (`python3 run_tests.py --all`) | `0` | `Ran: 2264 \| Passed: 2264 \| Skipped: 0 \| Failures: 0 \| Errors: 0` (`157.09s`) |
| 9 | Full suite under `PYTHONDEVMODE=1` (`PYTHONDEVMODE=1 python3 run_tests.py --all`) | `0` | `Ran: 2264 \| Passed: 2264 \| Skipped: 0 \| Failures: 0 \| Errors: 0` (`174.04s`) |
