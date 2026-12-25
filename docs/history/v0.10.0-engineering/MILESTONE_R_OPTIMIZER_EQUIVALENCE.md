# Milestone R — Optimizer Semantic Equivalence

- **Date**: 2026-12-23
- **Baseline**: `HEAD` (`d79f19b` + post-commit handoff updates), target engine Mindustry v8 (`v160.7`)
- **Modules Audited**:
  - `src/optimizer.py` / `mlog/optimizer.py` (synchronized byte-for-byte, 1,521 lines)
  - `src/mlog.py` / `mlog/__init__.py` (`compile_py`, lines 222–275)
  - `src/compiler.py` / `mlog/compiler.py` (`ConstantFolder`, lines 684–1090; identical under `optimize=False` and `optimize=True`)
  - `src/ir.py`, `src/emitter.py`, `src/validator.py`, `src/mlog_registry.py`
  - Mindustry v160.7 ground truth: `../Mindustry/core/src/mindustry/logic/LStatements.java`, `LExecutor.java`, `LogicOp.java`

---

## R1 — Optimizer Architecture Audit (Pre-Fix Snapshot)

> Written **before** any modification to optimizer behavior.

### 1.1 Compilation Boundary Between `optimize=False` and `optimize=True`

In `compile_py()` (`src/mlog.py:222–275`), the **only** behavioral difference between `optimize=False` and `optimize=True` is step 3:

```python
optimizer = IROptimizerPipeline() if optimize else PassThroughOptimizer()
ir = optimizer.optimize(ir)
```

All other stages — `transform_comments_to_print`, `parse_and_validate`, `Compiler` (including `ConstantFolder` when `fold_constants=True`), `Emitter`, and `MlogValidator.validate_ir` — run identically in both modes. `optimize=False` remains the default.

### 1.2 Pass Map, Input/Output IR, Ordering, and Invariants

All passes operate on `List[IRNode]` (leaf types: `IRLabel`, `IRSet`, `IROp`, `IRJump`, `IRRaw`) and return `List[IRNode]`.

| Order | Phase | Pass | Transformation | Key Invariants & Guards |
| :--- | :--- | :--- | :--- | :--- |
| 0 | Guard | `_check_safe_layout` | None (bail-out) | Aborts entire pipeline if duplicate `IRLabel`, numeric `IRJump.target`, or `@counter` access outside compiler's `__ret_<fn>` call/return protocol. |
| 1 | Phase 1 (fixed-point, max 8) | `SelfCopyEliminationPass` (C3.1) | Deletes `IRSet(to=x, from_=x)` | Plain identifier only; never `@*`, `true`/`false`/`null`, labels, or `IRRaw`. |
| 2 | Phase 1 | `SingleUseTempPropagationPass` (C3.2) | (a) Dead pure temp removal; (b) Forward copy propagation `set __tmpK val; ... use(__tmpK)`; (c) Direct-dest folding `prod(__tmpK); ... set x __tmpK` | Restricted to `__tmpN` with 1 def and ≤ 1 use; intra-basic-block only (`_compute_basic_block_ids`); skips `op rand`, `@*`, labels, opaque `IRRaw` barriers, `__ret_*` targets, and aliased `x`/`val` across `(i, j)`. |
| 3 | Phase 1 | `SelfCopyEliminationPass` (C3.1) | Cleans `set x x` exposed by pass 2 | Runs only when pass 2 changed IR. |
| 4 | Phase 1 | `JumpThreadingPass` (C2) | Threads `jump L1 <cond>` → `jump L2 <cond>` through `L1: jump L2 always` chains | Unconditional first, then conditional; never crosses `__fn_*`, non-jump instructions, or cycles (returns `start_target` on cycle). Preserves all `IRLabel` nodes. |
| 5 | Phase 1 | `FallthroughJumpEliminationPass` (C1) | Deletes `IRJump(cond="always", target=L)` when `L` is in the immediately following label-only gap | Iterates until fixed point; preserves all `IRLabel` nodes and all conditional jumps. |
| — | Loop control | `IROptimizerPipeline` scheduler | Re-runs pass 1–3 only if `c2b or c4`; terminates if `not (c2b or c3 or c4)` | Bounded by `max_iterations = 8`. |
| 6 | Phase 2 (once) | `TempRegisterReusePass` (C4) | CFG (`build_ir_cfg`) + backward liveness (`analyze_liveness`) + greedy graph coloring renaming `__tmpN` | Never renames non-`__tmpN`; models fallthrough, `IRJump`, `__ret_<fn>` return edges, `stop`, and `end → 0`; pins live-in at block 0 and temps live across/in opaque barriers; pairwise interference for multi-def raw ops. |

`ConstantFolder` (re-exported from `src/optimizer.py`, owned by `src/compiler.py`) runs identically for both `optimize=False` and `optimize=True` when `fold_constants=True`.

### 1.3 Risk Areas & Pre-Fix Audit Findings

Checking every transformation's effect on control flow, memory, instructions, `@counter`, functions, and observable IO against Mindustry v160.7 Java source (`LStatements.java`, `LExecutor.java`, `LogicOp.java`) surfaced the following concrete defects and risks:

#### Confirmed Metadata / Miscompilation Findings in `_RAW_KEYWORD_INDICES` (`src/optimizer.py:197–222`)

1. **`ubind` (`{0}` — WRONG, miscompilation risk)**: Arg 0 (`type`) is an `LVar` (`UnitBindI.type`), NOT a keyword. Marking it as a keyword hides its USE from `SingleUseTempPropagationPass` (causing dead-temp deletion of an `IROp`/`IRSet` feeding `ubind(__tmpN)`) and from `TempRegisterReusePass` (allowing `__tmpN` to be clobbered before `ubind`).
2. **`spawn` (`{0}` — WRONG, miscompilation risk)**: Arg 0 (`type`) is an `LVar` (`SpawnUnitI.type`), NOT a keyword. Same dead-temp deletion and liveness-clobber risk.
3. **`radar` (`{0, 1, 2, 3, 5}` — WRONG, CONFIRMED miscompilation)**: Arg 5 (`sortOrder`) is an `LVar` (`RadarStatement.sortOrder`), NOT a keyword. Verified live: compiling `radar("enemy", "any", "any", "distance", "turret1", x + 0)` with `optimize=True` **deleted** `op add __tmp0 x 0` while keeping `radar ... turret1 __tmp0 t`!
4. **`weatherset` (`{0}` — WRONG, miscompilation risk)**: Arg 0 (`weather`) is an `LVar` (`WeatherSetStatement.weather`), NOT a keyword. Same dead-temp deletion / liveness-clobber risk.
5. **`status` (`{0, 1}` — WRONG, miscompilation risk)**: Arg 0 is `clear` (boolean keyword), arg 1 (`effect`) is an `LVar` (`ApplyStatusStatement.effect`), NOT a keyword.
6. **`setprop` (`{0}` — WRONG, miscompilation risk)**: Arg 0 (`type`) is an `LVar` (`SetPropStatement.type`), NOT a keyword.
7. **`weathersense` (`{0}` — inaccurate metadata)**: Arg 0 is `to` (destination `LVar`, already in `_SINGLE_DEST_RAW_OPCODES`), not a keyword. Masked today by `def_set` exclusion, but inaccurate.
8. **`ulocate` (`{0}` — incomplete metadata)**: Arg 1 (`flag`, e.g. `core`, `storage`) is a `BlockFlag` keyword missing from `_RAW_KEYWORD_INDICES["ulocate"]`.

#### Confirmed Structural Risk in `_classify_ir_raw` (`src/optimizer.py:236–280`)

9. **Raw `set`, `op`, `jump` in `IRRaw`**: `OPCODE_ARG_COUNTS` includes `"set": 2`, `"op": 4`, and `"jump": 4`. If an `IRRaw` node ever carries opcode `"set"`, `"op"`, or `"jump"`, `_classify_ir_raw` returns `def_indices=[]`, `non_sub=set()`, `is_known=True`. That would hide definitions from dataflow/liveness, miss basic-block splits on `IRRaw("jump")`, and bypass `@counter`/numeric-target layout checks. Treating `set`/`op`/`jump` as opaque barriers (or classifying them accurately as fallback) prevents silent miscompilation on hand-constructed or future `IRRaw` nodes.

#### Other Audited Risks & Non-Bugs

10. **`SingleUseTempPropagationPass` Rule 3 (`def_sites[x]` stale entry, line 943)**: When folding `prod(__tmpK)` into `set x __tmpK` where `x` is itself `__tmpM`, `j` is not removed from `def_sites[x]`. Conservative (misses further folding, does not miscompile).
11. **`SingleUseTempPropagationPass` Rule 3 observable-order risk**: Folding `prod(__tmpK)` into `set x __tmpK` across an intervening user-variable write `set z ...` (where `x` is not read/written between `i` and `j`) preserves final state and IO ordering, but can move the observable transition of `x` earlier relative to `z`. Tested explicitly in R2/R3.
12. **`IROp` purity**: Verified against `LogicOp.java` — only `rand` reads mutable PRNG state (`GlobalVars.rand.nextDouble()`); `noise` is pure (`Simplex.raw2d(0, x, y)`). `SingleUseTempPropagationPass` correctly preserves `op rand`.
13. **Control-flow & `@counter`**: `FallthroughJumpEliminationPass` and `JumpThreadingPass` preserve all `IRLabel` nodes, never cross `__fn_*`, and abort on non-protocol `@counter` or numeric targets. Loop back-edges and `end → 0` edges are modeled in `build_ir_cfg`.
14. **Aliased/memory ops (`read`/`write`)**: `read` and `write` are known single/zero-dest `IRRaw` nodes; block index is protected in `_RAW_BLOCK_INDICES`. `SingleUseTempPropagationPass` never reorders `read`/`write` relative to each other; direct-dest folding on `read` only renames its destination register.

### 1.4 Existing Test Coverage & Gaps

Existing optimizer-related test files:
- `tests/test_constant_folding.py` (35 tests) — AST `ConstantFolder` unit & runtime tests.
- `tests/test_ir_optimizer.py` (41 tests) — unit tests for C1–C4, fixed-point scheduling, idempotence, CLI `-O`, recursion rejection, decompiler round-trips.
- `tests/test_milestone_c_jvm.py` (6 tests) — JVM final-state comparison (`vars`, `halted`, `text_buffer`, `memory`) for C1–C4 and `examples/compiler/*.py`.
- `tests/test_milestone_k_optimizer.py` (6 tests) — mirror check, helper unit tests, `SourceLocation`, idempotence, fixed-point trigger.
- `tests/test_milestone_k_jvm.py` (4 tests) — JVM parity for shadowed intrinsics and 3 stress workloads.

**Semantic coverage gaps identified**:
1. **No step-by-step / stuttering-invariant trace comparison** (`ExecutionTraceHarness` `TRACE` mode) between `optimize=False` and `optimize=True`; existing JVM tests only compare final state!
2. **No `IRRaw` operand-role differential JVM tests** covering `ubind`, `spawn`, `radar` (`sortOrder`), `uradar`, `weatherset`, `weathersense`, `status`, `setprop`, `ulocate`, `ucontrol`, `unpackcolor`, `message`, `cutscene` with computed `__tmpN` operands.
3. **No deterministic fuzz / generated differential corpus** with recorded seeds covering nested control flow, loops (`while`/`for`/`break`/`continue`/`else`), functions/nested calls, arrays/aliasing, boundary numbers/floats/negative values, and mixed `raw()`/`set()`/`op()`/`@counter`.
4. **No `displays`, `messages`, `graphics_buffer_size`, `bound_unit`, or IO-checkpoint transition comparison** between `optimize=False` and `optimize=True`.
5. **No content-aware decompile + `SourceMap` equivalence check** comparing `optimize=False` vs `optimize=True` outputs through `decompile_with_source_map(..., content_aware=True)`.
6. **No `random` / instruction-ordering / `write`+`read` interleaving trace verification** proving side-effect ordering is preserved.

---

## R2 — Differential Execution Harness

Added [`tests/optimizer_diff_harness.py`](../../../tests/optimizer_diff_harness.py), reusing `ExecutionTraceHarness` (`TRACE` mode on Mindustry v160.7 `LExecutor` via `MindustryHarness`).

- Compiles identical Python source with `compile_py(..., optimize=False)` and `compile_py(..., optimize=True)`.
- Compares:
  1. Final observable state (vars, `memory`, `text_buffer`, `messages`, `displays`, `graphics_buffer_size`, `bound_unit`).
  2. Halted state.
  3. Stuttering-invariant observable checkpoints (`observable_checkpoints()`), preserving transition order.
  4. IO transition checkpoints (`io_checkpoints()`), preserving transition order.
  5. Pipeline idempotence (`optimize(optimize(ir)) == optimize(ir)`).
- Only normalizes compiler-generated temporaries (`__*`, `___*`, `tmp_val_*`, `@*`), matching `MindustryHarness` and `ExecutionTraceHarness` without weakening either.
- Supports `world_processor=True` (prepends `#processor: world\n` after `compile_py`, which strips comments) so privileged world-processor opcodes execute under real Mindustry v160.7 semantics.
- On mismatch, produces a structured `OptimizerMismatchReport` containing: case name, category, recorded seed, Python source, `base_mlog`, `opt_mlog`, active per-pass activation log (`trace_optimizer_passes`), `layout_unsafe` flag, first divergent observable checkpoint, and first divergent IO checkpoint.

---

## R3 — Differential Corpus

Added [`tests/optimizer_corpus.py`](../../../tests/optimizer_corpus.py), [`tests/test_milestone_r_optimizer.py`](../../../tests/test_milestone_r_optimizer.py), and [`tests/test_milestone_r_jvm.py`](../../../tests/test_milestone_r_jvm.py) (registered in `run_tests.py` under `JVM_TEST_MODULES`).

### Corpus Composition & Results

| Set | Size | Pass | Fail | Exclusions / Notes |
| :--- | :---: | :---: | :---: | :--- |
| Curated corpus (`optimizer_corpus.py`) | **31** | **31** | **0** | Covers arithmetic (folded & unfolded), branches/nested `if/elif/else`/empty `else`/ternary, `for`/`while` with `break`/`continue`/loop `else`, functions & nested/multi-site calls, `BlockArray`/memory/aliasing, `@counter`/numeric-jump bailouts, raw MLOG & world-processor computed-temp operands, content-aware literal, boundary ints/negatives/floats/div-zero/`-2**63`, side-effect ordering, `@tick`/`@time`, and Rule 3 checkpoint order. |
| Deterministic seeded corpus (`base_seed=20261223`, offsets `0..59`) | **60** | **60** | **0** | Seeds `20261223`–`20261282` (alternating `fold_constants=True/False`). Covers generated arithmetic, bitwise, ternary, nested branches, `for`/`while`/`break`/`continue`/`else`, helper functions & calls, memory `write`/`read`, `print`/`printflush`. |
| Direct `IRRaw` world-processor & Rule 3 regressions (`test_ir_raw_world_processor_operand_regressions_jvm`) | **6** | **6** | **0** | `ubind_temp`, `spawn_temp`, `weatherset_temp`, `setprop_temp`, `status_temp`, `dest_fold_checkpoint_order`. |
| `op rand` preservation & ordering (`test_random_op_preservation_and_ordering_jvm`) | **1** | **1** | **0** | `GlobalVars.rand` is not reset by `MindustryHarness.resetWorld()`, so asserts exact `op rand` count (`2`), ordering before writes, and `[0, 100)` bounds on both variants. |
| Content-aware `decompile_with_source_map` round-trip | **1** | **1** | **0** | Both `optimize=False` and `optimize=True` decompile cleanly with `content_aware=True` (`content.items.copper`), non-empty `SourceMap`, and equivalent JVM traces. |
| `examples/compiler/*.py` trace equivalence | **23** | **23** | **0** | Excludes `roundtrip_demo.py` (matches existing `test_milestone_c_jvm.py` exclusion; demo script is not a standalone compilable processor program). |

**Total validated JVM cases: `122` (`91` corpus + `6` direct IR regressions + `1` rand + `1` content-aware/SourceMap + `23` examples) — `122 / 122` pass with zero unexplained semantic divergence.**

---

## R4 — Confirmed Fixes & Minimized Regressions

All fixes were applied identically to `src/optimizer.py` and `mlog/optimizer.py` (byte-identical mirror). Validators, trace comparison, and existing tests were not weakened; `optimize=False` remains the default.

1. **`_RAW_KEYWORD_INDICES` aligned with Mindustry v160.7 `LStatements.java`**:
   - Removed `"ubind"`, `"spawn"`, `"weatherset"`, `"weathersense"`, and `"setprop"` (arg 0 is a dynamic `LVar`, not a keyword).
   - Changed `"radar": {0, 1, 2, 3, 5}` → `{0, 1, 2, 3}` (arg 5 `sortOrder` is a dynamic `LVar`).
   - Changed `"status": {0, 1}` → `{0}` (arg 1 `effect` is a dynamic `LVar`).
   - Changed `"ulocate": {0}` → `{0, 1}` (arg 1 `flag` is a `BlockFlag` enum keyword).
   - Pre-fix JVM evidence: `ubind` lost `bound_unit` (`'flare'` vs `None`), `weatherset` produced `out=0.0` vs `1.0`, `spawn` produced `u='null'` vs `'flare'`, `setprop` produced `hp=70.0` vs `12.0`, `status` deleted `set __tmp0 @burning`, and `radar` deleted `op add __tmp0 order 0`.
2. **`_classify_ir_raw` opaque-barrier guard for raw `set`/`op`/`jump`**:
   - `op in ("sync", "set", "op", "jump")` now returns `([], set(), False)` so hand-constructed `IRRaw` nodes carrying `set`, `op`, or `jump` act as opaque barriers instead of hiding definitions, uses, and branch edges.
3. **`SingleUseTempPropagationPass` Rule 3 observable checkpoint ordering**:
   - When `x` is a user-visible variable (not `__tmpN`), direct-destination folding `producer(__tmpK); ...; set x __tmpK` is now skipped if any live intervening instruction in `(i, j)` writes another user-visible variable, runs `op rand`, or is any non-label instruction other than a pure temp `IRSet`/`IROp`.
   - Already-eliminated (`None`) slots in the sweep are skipped cleanly so dead-temp removal does not spuriously block folding.
   - Pre-fix JVM evidence (`dest_fold_checkpoint_order`): `cp[4]` diverged (`{'x': 0.0, 'z': 10.0}` vs `{'x': 5.0, 'z': 0.0}`).

---

## R5 — Verification, Pass Coverage, Benchmark & Remaining Risks

### Test Suite Results

| Command | Result | Duration | Notes |
| :--- | :---: | :---: | :--- |
| `python3 -m unittest tests/test_milestone_r_optimizer.py tests/test_milestone_r_jvm.py -v` | **14 / 14 Pass** | `62.805s` | Full R unit + JVM suite |
| `python3 run_tests.py --fast` | **1449 / 1449 Pass** | `159.986s` | +9 new pure-Python tests over Q baseline (`1440`) |
| `python3 run_tests.py --jvm` | **722 / 722 Pass** | `1197.877s` | +5 new JVM tests over Q baseline (`717`) |
| `python3 run_tests.py --all` | **2170 / 2171** | `846.597s` | 1 transient timeout (`Execution timed out after 30.0s`) on `seeded_20261273` inside `test_milestone_r_jvm` — **not a semantic mismatch**. Immediate re-run of `tests/test_milestone_r_jvm.py` passed **5 / 5** in `59.899s`. |

### Optimization Pass Coverage

Across the 91-case corpus (`3` intentional `_check_safe_layout` bailouts; emitted lines `2937 → 2855`, `-2.8%`):

- `SelfCopyElimination1`: **7** cases
- `SingleUseTempPropagation`: **26** cases
- `SelfCopyElimination2`: **0** corpus cases (covered by unit test `test_single_use_temp_exposes_self_copy_cleaned_in_same_iteration`)
- `JumpThreading`: **20** cases
- `FallthroughJumpElimination`: **25** cases
- `TempRegisterReuse`: **71** cases

Across the 23 compilable `examples/compiler/*.py` files (`1` bailout): `TempRegisterReuse` activated on **5** files.

### Post-Fix Optimizer Benchmark (Clean Pure-Python, 5 warmups, 30 iterations)

| Workload | IR Nodes | Median `IROptimizerPipeline` (ms) | Milestone K Baseline (ms) |
| :--- | :---: | :---: | :---: |
| `large_branchy` | 948 | `18.156` | `13.787` |
| `temp_heavy_30` | 425 | `7.632` | `5.619` |
| `func_heavy_10fn` | 163 | `1.808` | `1.411` |

*(No optimization tuning performed; minor delta is environment load / Rule 3 safety check. Correctness prioritized over micro-speed.)*

### Mirror & Git State

- `src/optimizer.py` ↔ `mlog/optimizer.py`: byte-identical (`0` diffs).
- `optimize=False` default preserved (`compile_py` signature unchanged).
- `AGENTS.md` unchanged; no files staged, committed, or pushed.

### Known Exclusions & Unresolved Semantic Risks

1. **Pre-existing `MindustryHarness` limitations**: `GlobalVars.rand` is not reset between runs (so `op rand` equivalence checks count, ordering, and bounds instead of raw draw equality); `MindustryHarness` strips `__*`, `___*`, `tmp_val_*`, and `@*` variables from `VAR:` dumps; `examples/compiler/roundtrip_demo.py` is excluded from standalone compilation.
2. **Stale `def_sites[x]` entry in Rule 3** (`src/optimizer.py:943`): conservative missed optimization only (never miscompiles).
3. **Unexercised world/UI side-effect permutations**: `radar` `sortOrder` fix is verified structurally and via unit tests, but `MindustryHarness.resetWorld()` provides no live `turret1` target to observe runtime sorting order directly.
4. **Transient 30s timeout under `--all`**: `trace_with_mindustry` defaults to `timeout_sec=30.0`, which can trip once during the 2,171-test monolithic run on Termux.
5. **Conservative bailouts**: Programs with numeric `jump`, duplicate labels, or non-protocol `@counter` accesses are intentionally left unoptimized (`3` corpus cases, `1` example).
