# Milestone S — Optimizer Integration & Regression Hardening

- **Date**: 2026-12-23
- **Baseline**: `HEAD` (`d79f19b` + uncommitted Milestone R working tree; no commits, staging, or push performed)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Modules Audited**:
  - `src/mlog.py` / `mlog/__init__.py` (`compile_py`, `optimize=False` default preserved)
  - `src/optimizer.py` / `mlog/optimizer.py` (byte-identical mirror)
  - `src/emitter.py` / `mlog/emitter.py`
  - `src/validator.py` / `mlog/validator.py`
  - `src/mindustry_validator.py` / `mlog/mindustry_validator.py`
  - `tools/harness/MindustryHarness.java` (`resetWorld()` and existing `turret1` / enemy unit fixtures)
  - `tests/execution_trace_harness.py`, `tests/optimizer_diff_harness.py`, `tests/optimizer_corpus.py`

---

## S1 — Integration Audit

### Pipeline Boundary & Pass Ordering

`compile_py()` (`src/mlog.py:222-275`) executes:

```
transform_comments_to_print -> parse_and_validate -> Compiler (AST -> IR, ConstantFolder)
  -> PassThroughOptimizer (optimize=False) | IROptimizerPipeline (optimize=True)
  -> Emitter (2-pass label resolution) -> MlogValidator.validate_ir
```

`IROptimizerPipeline` (`src/optimizer.py:1466-1536`) runs:
1. `_check_safe_layout` (whole-pipeline bailout on duplicate labels, numeric `IRJump.target`, or non-protocol `@counter` access).
2. Phase 1 fixed-point loop (`max_iterations = 8`): `SelfCopyEliminationPass` → `SingleUseTempPropagationPass` → `SelfCopyEliminationPass` (only if pass 2 changed IR) → `JumpThreadingPass` → `FallthroughJumpEliminationPass`. Re-runs temp passes only when `SelfCopy2` or `FallthroughJumpElimination` made changes.
3. Phase 2 (once): `TempRegisterReusePass` (full CFG + backward liveness + greedy coloring over `__tmpN` only).

### Cross-Subsystem Interaction Findings

| Area | Status | Notes |
| --- | --- | --- |
| Control-flow lowering | Verified | `JumpThreadingPass` and `FallthroughJumpEliminationPass` preserve every `IRLabel` node, never cross `__fn_*`, and reject cycles without oscillating. |
| Loops, `break`/`continue`, early returns | Verified | Loop back-edges and conditional exits are modeled in `build_ir_cfg`; empty `else: pass` fallthrough jumps are safely eliminated with targets shifted by `Emitter`. |
| Functions & temporary registers | Verified | `__ret_<fn>` return edges are modeled in `build_ir_cfg`; `__ret_*` is blocked from Rule 3 direct-dest folding and triggers whole-pipeline bailout if touched outside the compiler call/return protocol. |
| Arrays, memory & aliases | Verified | `read`/`write` keep `_RAW_BLOCK_INDICES` protected from Rule 2 copy propagation; Rule 3 blocks folding user variables across intervening `IRRaw` instructions (including `write`/`read`). |
| Raw MLOG & `IRRaw` barriers | Verified | `_classify_ir_raw` treats unknown opcodes, arity mismatches, `sync`, `set`, `op`, and `jump` as opaque barriers. All `_SINGLE_DEST_RAW_OPCODES`, `_RAW_KEYWORD_INDICES`, and `_RAW_BLOCK_INDICES` indices pass bounds checks against `OPCODE_ARG_COUNTS`. |
| `@counter`, labels & jumps | Verified | Non-protocol `@counter` reads/writes, duplicate labels, and numeric `IRJump.target` trigger immediate `_check_safe_layout` bailout (`4` corpus cases). |
| Content-aware compilation & `SourceMap` | Verified | Every IR rewrite in `JumpThreadingPass`, `SingleUseTempPropagationPass`, and `_rewrite_ir_temps` preserves `loc=instr.loc`. Compiler emits `SourceLocation` on IR; `SourceMap` lives in `src/decompiler/sourcemap.py`. Both `content_aware=False` and `content_aware=True` decompile cleanly with valid `ast.parse` and equivalent JVM traces. On empty `else: pass`, `optimize=True` eliminates the dead fallthrough jump and improves `SourceMap.missing_addresses()` from `[5]` (base) to `[]` (opt). |

### Integration Risks Recorded Before Code Changes

1. **Stale `def_sites[x]` in Rule 3** (`src/optimizer.py:957-959`): Confirmed missed optimization on chained temp copies (`producer(__tmp0); set __tmp1 __tmp0; set x __tmp1`).
2. **Event-listener leak in `MindustryHarness.resetWorld()`** (`tools/harness/MindustryHarness.java:85-86`): Unconditionally instantiating `new BlockIndexer()` and `new WaveSpawner()` registered 6 permanent `arc.Events` listeners per request (4 in `BlockIndexer.java:56-69`, 2 in `WaveSpawner.java:32-34`), causing `O(N^2)` `WorldLoadEvent` tile scans across `100x100` tiles and heap/GC stalls.
3. **Timeout semantics check**: Verified `trace_with_mindustry` / `_DAEMON.trace` return `RunResult(False, {}, "Execution timed out after ...")`, which `ExecutionTraceHarness.capture_trace()` raises as `AssertionError` (never mistaken for equivalence).

---

## S2 — Differential Regression Expansion

Reused `tests/optimizer_diff_harness.py` and `ExecutionTraceHarness` (`TRACE` mode) with observable checkpoint, IO transition, halted-state, final-state, and idempotence checks preserved unchanged.

- Added `build_cross_feature_cases()` (`6` curated cases) in [`tests/optimizer_corpus.py`](../../../tests/optimizer_corpus.py) without altering the original `build_corpus()` seed sequence:
  1. `cross_loops_calls_early_return_temps`
  2. `cross_branch_empty_else_self_copy_chain`
  3. `cross_block_array_loop_funcs_raw`
  4. `cross_content_aware_branch_func_temps`
  5. `cross_raw_barrier_mixed_temps_jumps`
  6. `cross_counter_and_temp_bailout_with_funcs` (intentional bailout)
- Added [`tests/test_milestone_s_optimizer.py`](../../../tests/test_milestone_s_optimizer.py) (`8` pure-Python tests): default `optimize=False`, full `src/` ↔ `mlog/` mirror check, Rule 3 chained folding + safety guards (`multi_def`, intervening user write, `op rand`), timeout-fails-loudly mock test, cross-feature multi-pass activation & idempotence, `SourceLocation` preservation, and dual-mode `SourceMap` coverage.
- Added [`tests/test_milestone_s_jvm.py`](../../../tests/test_milestone_s_jvm.py) (`4` JVM tests, registered in `run_tests.py` under `JVM_TEST_MODULES`):
  - Live `radar` `sortOrder` runtime differentiation using existing `turret1` + `near_enemy_unit` + `mid_enemy_unit` fixtures (`order=1 -> tx=51.875`, `order=0 -> tx=53.75`).
  - `6` cross-feature curated cases + `30` new deterministic seeded cases (`20261283`–`20261312`).
  - `3` direct-IR chained Rule 3 folding JVM trace cases (`op_chain`, `read_chain`, `chain_with_intervening_user_write`).
  - Dual-mode (`content_aware=False` and `True`) `decompile_with_source_map` round-trip JVM trace parity.

### Expanded Corpus Summary (`127` Corpus Cases + Extras)

Across `31` R curated + `6` S cross-feature + `90` deterministic seeded (`20261223`–`20261312`):
- **Conservative `_check_safe_layout` bailouts**: `4`
- **Emitted instructions**: `4319` → `4200` (`-2.76%`)
- **Pass activations**:
  - `SelfCopyElimination1`: `10` cases
  - `SingleUseTempPropagation`: `40` cases
  - `SelfCopyElimination2`: `0` corpus cases (covered by unit test `test_single_use_temp_exposes_self_copy_cleaned_in_same_iteration`)
  - `JumpThreading`: `29` cases
  - `FallthroughJumpElimination`: `38` cases
  - `TempRegisterReuse`: `105` cases
- **Total validated JVM cases across R + S**: `165` (`122` in R + `43` new in S: `2` `radar` sortOrder + `36` cross-feature/extended seeds + `3` chained Rule 3 IR + `2` dual-mode `SourceMap` round-trips) — **`165 / 165` pass with zero divergence**.

---

## S3 — Test Reliability & `seeded_20261273` Timeout Investigation

### Root Cause Found

`seeded_20261273` is a small 44-line program (`67` executed steps, `36` trace snapshots, `halted=True`). It does **not** hang or exceed complexity limits.

The timeout under `run_tests.py --all` was caused by an **`O(N^2)` global event-listener leak** in `tools/harness/MindustryHarness.java:85-86`:
- `resetWorld()` called `Vars.indexer = new BlockIndexer(); Vars.spawner = new WaveSpawner();` before firing `WorldLoadEvent`.
- In Mindustry v160.7, `BlockIndexer()` registers 4 permanent listeners on `arc.Events` (including a `WorldLoadEvent` listener scanning all `100 × 100 = 10,000` tiles), and `WaveSpawner()` registers 2 permanent listeners (including another `10,000`-tile `WorldLoadEvent` scan).
- Every `RUN`/`TRACE` request in the persistent daemon permanently leaked another `BlockIndexer` + `WaveSpawner`.
- Profiling all 91 R corpus cases confirmed the upward drift: the 9 slowest warm cases were all at the tail of the run (`seeded_20261250`–`seeded_20261282`, `395ms`–`605ms` even for a 25-step program).
- Over 150 consecutive `seeded_20261273` calls on one daemon, average latency drifted from `92.3ms/call` (`0–25`) to `133.3ms/call` (`125–150`).

### Fix Applied (No Timeout Inflation)

- In `tools/harness/MindustryHarness.java:85-90`, guarded `BlockIndexer` and `WaveSpawner` construction with `if (Vars.indexer == null)` / `if (Vars.spawner == null)` and rebuilt via `python3 tools/build_harness.py`. Both classes already reset all indexed state cleanly in their `WorldLoadEvent` handlers (`BlockIndexer.java:69-127`, `WaveSpawner.java:32,217-226`).
- Kept the existing `30.0s` default timeout in `src/mindustry_validator.py` unchanged.
- Verified with unit test `test_timeout_cannot_be_mistaken_for_semantic_equivalence` that any timeout raises `AssertionError` and can never report equivalence.

### Before vs. After Performance Evidence

| Metric | Before Fix (Milestone R) | After Fix (Milestone S) | Speedup |
| --- | :---: | :---: | :---: |
| 150-call `seeded_20261273` drift (`0-25` → `125-150`) | `92.3ms` → `133.3ms` (+44% drift) | `60.1ms` → `41.4–56.2ms` (flat) | ~2.4× at call 150 |
| `seeded_20261273` 5× targeted check (warm iters 2–5) | ~`300ms` (with transient `30.0s` timeout in `--all`) | `117.5`, `113.8`, `135.2`, `67.6` ms (`4109.4ms` cold start) | Stable |
| `test_milestone_r_optimizer` + `r_jvm` + `s_optimizer` + `s_jvm` | `62.805s` (R alone) | `10.685s` (R + S combined) | ~5.9× |
| `python3 run_tests.py --jvm` | `1197.88s` (`722` tests) | **`33.98s`** (`726` tests) | **35.2×** |
| `python3 run_tests.py --all` | `846.60s` (`2170 / 2171`, 1 timeout) | **`163.67s`** (**`2183 / 2183`**) | **5.2×** |

---

## S4 — Deferred Findings

1. **Stale `def_sites[x]` in `SingleUseTempPropagationPass` Rule 3 (`src/optimizer.py:957-962`)**:
   - **Confirmed missed optimization**: When folding `IROp('add', '__tmp0', 'a', 'b'); IRSet('__tmp1', '__tmp0'); IRSet('x', '__tmp1')`, `j` remained in `def_sites['__tmp1']`, leaving `[1, 0]` (length 2) and blocking the second fold in the same invocation.
   - **Fix**: Remove `j` from `def_sites[x]` (if present) before appending `i` identically in `src/optimizer.py` and `mlog/optimizer.py`.
   - **Verified**: `SingleUseTempPropagationPass().optimize(ir)` now folds both `IROp` and `IRRaw("read")` chains directly into `x` in one invocation while continuing to guard multi-def temps, intervening user-variable writes, and `op rand`.
2. **`radar` `sortOrder` runtime turret fixture**:
   - **Finding**: No modification to `MindustryHarness.java` was required! `MindustryHarness` already instantiates `turret1` as `Blocks.duo` (`Ranged` `Building`, `Team.sharded`) and spawns `near_enemy_unit` (`procBuild.x + 15f` → tile `x=51.875`) and `mid_enemy_unit` (`procBuild.x + 30f` → tile `x=53.75`) when those tokens appear in the MLOG text.
   - **Verified**: `TestMilestoneSJVM.test_radar_sort_order_runtime_turret_jvm` proves live Mindustry v160.7 selects `51.875` (`sortOrder=1`) and `53.75` (`sortOrder=0`) identically under `optimize=False` and `optimize=True`, with the computed temp `order + 0` preserved.

---

## S5 — Full Verification & Consistency Checks

| Command / Check | Result | Duration | Notes |
| --- | :---: | :---: | :--- |
| `python3 run_tests.py --fast` | **1457 / 1457 Pass** | `140.54s` | `0` skipped, `0` failures, `0` errors |
| `python3 run_tests.py --jvm` | **726 / 726 Pass** | `33.98s` | `0` skipped, `0` failures, `0` errors |
| `python3 run_tests.py --all` | **2183 / 2183 Pass** | `163.67s` | `0` skipped, `0` failures, `0` errors |
| `git diff --check` | **Pass** | — | Exit `0` |
| `src/` ↔ `mlog/` mirror check | **Pass** | — | All mirrored `.py` files byte-identical (`src/mlog.py == mlog/__init__.py`) |
| `compile_py(..., optimize=False)` default | **Preserved** | — | Verified by unit tests |
| `AGENTS.md` | **Unchanged** | — | Verified |
| Git staging / commit / push | **None** | — | Working tree left uncommitted per instructions |

---

## Remaining Limitations & Next Milestone Recommendation

### Remaining Coverage Limitations
1. **`GlobalVars.rand` is not reset between runs** in `MindustryHarness.resetWorld()`, so `op rand` equivalence validates count, ordering, and range rather than identical PRNG draws.
2. **Compiler-temporary register names (`__*`, `___*`, `tmp_val_*`, `@*`)** are intentionally excluded from `MindustryHarness` `VAR:` dumps.
3. **Standalone compilation exclusion**: `examples/compiler/roundtrip_demo.py` remains excluded (not a standalone processor program).
4. **Conservative `_check_safe_layout` bailouts**: Programs with duplicate labels, numeric `IRJump.target`, or non-protocol `@counter` access remain unoptimized by design (`4` corpus cases, `1` example).
5. **Untested world-effect permutations**: World-processor `radar` `sortOrder` is now runtime-verified; UI/cutscene/marker side-effect permutations and multi-team `radar` edge cases (e.g., `health`/`shield`/`armor` sort keys with differing enemy stats) remain outside the current fixture.
6. **Non-blocking harness note**: `MindustryHarness.java` emits 3 pre-existing `javac` warnings about `sun.misc.Unsafe` (used to stub headless UI/renderer instances).

### Next Milestone Recommendation
- Review and commit Milestones R + S (and the 4 prior unpushed L–Q commits if desired) before starting new feature work.
- **Recommended next milestone (Milestone T)**: Either (a) **Optimizer Expansion (Safe Low-Risk Passes)** — e.g., copy/constant propagation through pure unary ops or dead-label cleanup in `Emitter`/optimizer gated by the now-fast 34-second JVM differential oracle, OR (b) **Decompiler & Compiler Feature Hardening** for remaining Milestone P/Q/R limitations (e.g., multi-key `radar` sort fixtures, broader `ucontrol`/`world` differential coverage, or removing pre-existing `sun.misc.Unsafe` harness warnings on newer JDKs).
- Recommend running `/clear` before starting the next milestone.
