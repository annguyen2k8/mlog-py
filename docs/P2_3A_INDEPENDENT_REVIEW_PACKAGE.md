# Independent Review Package — `P2-3A` (`optimizer/liveness-and-defuse`)

- **Workstream**: `P2-3A` — Optimizer Liveness Bitsets & Shared Def-Use Analysis
- **Branch**: `optimizer/liveness-and-defuse`
- **Base Commit**: `cbbe6ca65e9938c17721fbff85ace142e099a7bc` (`main`)
- **Implementer**: Gemini 4 Neon (High)
- **Review Requirement**: **Mandatory Independent Review** prior to IC-1 integration into `main`
- **Default Optimization Policy**: `compile_py(..., optimize=False)` (`PassThroughOptimizer`) **unchanged**

---

## 1. Scope & Files Changed

| File | Role |
| :--- | :--- |
| `mlog/optimizer.py` | Integer bitset liveness & interference analysis (`_BitsetLiveness`, `_build_compact_cfg`, `_analyze_liveness_bitsets`, `_decode_bitmask`), shared single-pass def-use table (`_IRDefUseInfo`, `_build_ir_def_use`), bitmask graph coloring in `TempRegisterReusePass`, safe invalidation in `IROptimizerPipeline` |
| `src/optimizer.py` | Byte-for-byte mirror of `mlog/optimizer.py` |
| `tests/test_ir_optimizer.py` | Added `TestBitsetLivenessAndSharedDefUse` (4 proof-oriented test methods covering nested branches/loops/calls/`end`, >64/>512 temps, duplicate-dest multi-output `IRRaw` + opaque barriers, shared def-use invalidation, and `optimize=False` default) |
| `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md` | This independent review dossier |

Zero changes to `mlog/compiler.py`, `mlog/parser.py`, `mlog/decompiler/`, `AGENTS.md`, `../Mindustry`, or any of the `7` protected `.pyi` stubs.

---

## 2. Correctness Proof & Semantic Invariants

### 2.1 Representation Isomorphism (Bitsets vs. `set[str]`)
Let $T = [t_0, t_1, \dots, t_{m-1}]$ be `all_temps` ordered by first appearance across instructions `0..n-1` (scanning `uses` before `defs` at each instruction — identical to the pre-change `analyze_liveness()` ordering, guaranteeing identical greedy graph-coloring order).

Every subset $S \subseteq T$ is represented uniquely by the arbitrary-precision Python integer
$$\text{mask}(S) = \sum_{t_k \in S} 2^k.$$
Python `int` has unbounded precision, so there is zero 64-bit overflow risk (explicitly tested with 75 simultaneously live temps and `__tmp600`/`__tmp601`).

### 2.2 Per-Block Transfer & Fixed-Point Equivalence
For each basic block $b$ spanning `[starts[b], ends[b]]`:
- Upward-exposed uses and kills:
  - `u_mask |= im_use & ~d_mask`
  - `d_mask |= im_def`
  - Identical to adding `u` to `use_set` iff `u not in def_set` before adding `d` to `def_set`.
- Backward dataflow equations:
  - $\text{live\_out}[b] = \bigvee_{s \in \text{succ}(b)} \text{live\_in}[s]$
  - $\text{live\_in}[b] = \text{use}[b] \lor (\text{live\_out}[b] \land \neg \text{def}[b])$
- Monotone on the finite lattice $(2^T, \subseteq)$ starting from $(\text{use}[b], \emptyset)$.
- Termination check: updating `changed = True` whenever `new_in != live_in_masks[b]` is sound because predecessors read ONLY `live_in_masks[b]`; if `live_out_masks[b]` updated without changing `live_in_masks[b]`, `live_out_masks[b]` already holds the updated value and no predecessor can change.

### 2.3 Interference, Multi-Output Raw Instructions & Barrier Pinning
- Entry pinning: `pinned_mask = live_in_masks[0]` (any temp live-in at block `0`, including across `end` restart edges, is pinned).
- Opaque barriers (`instr_barriers[idx]`): `pinned_mask |= live | d_mask | u_mask` (pins every live-across, defined, and used temp identically to the pre-change implementation).
- Single-def fast path (`instr_single_def_idx[idx] >= 0`): `interference_masks[s_idx] |= live & ~d_mask`.
- Multi-def path (`instr_multi_def[idx]` tracks `len(t_defs) > 1`, even when duplicate destination tokens collapse to 1 bit such as `unpackcolor __tmp0 __tmp0 r g __tmp1`): `conflict = live | d_mask | u_mask`, and for each bit `lsb` in `d_mask`, `interference_masks[d_idx] |= conflict & ~lsb`.
- Symmetrization pass: for every `d_idx` and every set bit `v_idx` in `interference_masks[d_idx]`, sets bit `d_idx` in `interference_masks[v_idx]`. Self-loops are excluded by `& ~lsb`.

### 2.4 Bitmask Greedy Graph Coloring Equivalence
For each unpinned temporary `i` in `0..num_temps-1`:
- `reserved_color_mask` sets bit `1 << int(t[5:])` for every pinned temp `t`.
- `forbidden = reserved_color_mask` OR-ed with `1 << assigned_color[nbr]` for every interfering neighbor `nbr < i` (`m = adj & ((1 << i) - 1)` — only indices `< i` have assigned colors at step `i`).
- Smallest non-negative integer not in `forbidden`: `((~forbidden) & (forbidden + 1)).bit_length() - 1`, which mathematically isolates the lowest zero bit of `forbidden` and matches `color = 0; while color in forbidden: color += 1` identically.

### 2.5 Shared Def-Use Table Invalidation Discipline
- `_build_ir_def_use(ir, label_names)` produces `_IRDefUseInfo` once in `SingleUseTempPropagationPass._optimize_with_def_use()`.
- **Strict invalidation rule in `IROptimizerPipeline.optimize()`**:
  - `shared_def_use` is returned ONLY when `SingleUseTempPropagationPass` makes **zero mutations** (`c2 == False`).
  - If `SelfCopy1`, `SingleUseTempPropagation`, `SelfCopy2`, `JumpThreading`, or `FallthroughJumpElimination` makes **any** change, `shared_def_use` is reset to `None`.
  - `_analyze_liveness_bitsets` additionally guards `def_use is not None and len(def_use.instr_defs) == n`.
  - Therefore, stale def-use reuse is structurally impossible.

### 2.6 Public API Preservation
`analyze_liveness(instructions, label_names=None) -> LivenessResult` invokes `_analyze_liveness_bitsets(..., build_full_cfg=True)` and decodes all bitmasks via `_decode_bitmask(...)` back into `IRBasicBlock.{use_set,def_set,live_in,live_out}`, `LivenessResult.interference`, `LivenessResult.pinned_temps`, and `LivenessResult.all_temps`. `TempRegisterReusePass` uses the lightweight `_build_compact_cfg` path (`build_full_cfg=False`) to skip unneeded `IRBasicBlock` / `set[str]` allocations.

---

## 3. Verification Evidence

### 3.1 Byte-for-Byte Equivalence & Interleaved Head-to-Head Benchmarks (vs. `main` `cbbe6ca`)
Executed in-process with interleaved 15-trial medians comparing `main:mlog/optimizer.py` directly against `optimizer/liveness-and-defuse:mlog/optimizer.py` across all `20` compiler benchmark workloads:

- **IR byte-for-byte identity**: `20/20` (`IR eq = True`)
- **Full `analyze_liveness()` equality (`all_temps`, `pinned_temps`, `interference`, all block sets)**: `20/20` (`Liv eq = True`)
- **Measured `IROptimizerPipeline.optimize()` speedups**:
  - `branch_small`: `0.737ms -> 0.599ms` (**-18.7%**)
  - `branch_medium`: `3.682ms -> 2.989ms` (**-18.8%**)
  - `branch_large`: `9.745ms -> 7.396ms` (**-24.1%**)
  - `loop_small`: `0.461ms -> 0.351ms` (**-23.7%**)
  - `loop_medium`: `1.712ms -> 1.314ms` (**-23.3%**)
  - `loop_large`: `4.404ms -> 3.263ms` (**-25.9%**)
  - `func_small`: `0.519ms -> 0.419ms` (**-19.1%**)
  - `func_medium`: `1.674ms -> 1.385ms` (**-17.3%**)
  - `func_large`: `3.937ms -> 3.245ms` (**-17.6%**)
  - `array_large`: `10.338ms -> 9.708ms` (**-6.1%**)
  - **Total across all 20 workloads**: `59.402ms -> 52.443ms` (**-11.7%**)

### 3.2 Differential Mindustry v160.7 JVM Equivalence
- `tests.test_milestone_r_jvm` + `tests.test_milestone_s_jvm`: **`165/165`** differential JVM checks passed (`121` `compare_programs` in `R` + `43` `compare_programs` in `S` + `1` `op rand` preservation check; `9/9` test methods `OK`, `0` failures, `0` skips).
- `python3 tools/benchmark_compiler.py --jvm --warmups 1 --repeats 3 --jvm-warmups 0 --jvm-repeats 1`: **`20/20`** workloads executed on live Mindustry v160.7 JVM with **`eq=True`**.

### 3.3 Full Suite, `PYTHONDEVMODE=1`, Static Quality & Mirror Integrity
- `python3 run_tests.py --all`: exit `0` — **`Ran: 2258 | Passed: 2258 | Skipped: 0 | Failures: 0 | Errors: 0`** (`154.43s`).
- `PYTHONDEVMODE=1 python3 -m unittest tests.test_ir_optimizer tests.test_milestone_r_optimizer tests.test_milestone_s_optimizer tests.test_milestone_r_jvm tests.test_milestone_s_jvm tests.test_public_api_contracts -v`: exit `0` — **`85/85` OK**, `0` warnings.
- `ruff check .` (`0.17.6`): exit `0` (`All checks passed!`).
- `isort --check-only .` (`9.0.2`): exit `0` (`Skipped 12 files`).
- `mypy --no-native-parser --explicit-package-bases --follow-imports=silent mlog/optimizer.py` (`2.4.1`): `206` errors (down from `217` on `main`; `-11` net errors, `0` regressions).
- Mirror parity: `cmp -s mlog/optimizer.py src/optimizer.py` exit `0`.
- Protected `7` `.pyi` stubs & `AGENTS.md`: `0` diffs from `cbbe6ca`.

---

## 4. Reviewer Focus Checklist

Independent reviewers should specifically audit:
1. `_build_compact_cfg` edge parity against `build_ir_cfg` (`IRJump`, `IRSet @counter` return sites, `stop`, `end`, fallthrough).
2. `_analyze_liveness_bitsets` fixed-point termination condition (`if new_in != live_in_masks[b_id]: ... changed = True`) on irreducible / cyclic CFGs.
3. Multi-def interference (`instr_multi_def`) and duplicate-destination raw instructions (`unpackcolor __tmp0 __tmp0 ...`).
4. Opaque barrier pinning (`pinned_mask |= live | d_mask | u_mask`) and entry-live pinning (`live_in_masks[0]`).
5. `shared_def_use` invalidation in `IROptimizerPipeline.optimize()` across all 5 Phase-1 passes.
6. Label-vs-temp edge case (`tok not in label_names`) consistency between `_build_ir_def_use` and `_analyze_liveness_bitsets`.
