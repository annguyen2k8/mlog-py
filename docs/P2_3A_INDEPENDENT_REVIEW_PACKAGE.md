# Independent Review Package — `P2-3A` (`optimizer/liveness-and-defuse`)

- **Workstream**: `P2-3A` — Optimizer Liveness Bitsets & Shared Def-Use Analysis (with Milestone 6 F1–F5 & Milestone 7 R1 Remediation)
- **Branch**: `optimizer/liveness-and-defuse`
- **Base Commit**: `cbbe6ca65e9938c17721fbff85ace142e099a7bc` (`main`)
- **Initial Implementation Commit**: `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861`
- **Prior Remediation Commit**: `d0f3a853c70dc106ab5539fde31c07dc9af1b7c9`
- **Remediation Report**: [`docs/MILESTONE_6_P2_3A_REMEDIATION.md`](MILESTONE_6_P2_3A_REMEDIATION.md) (§7 for Milestone 7 `R1`/`R2`/`R3`)
- **Implementer**: Gemini 4 Neon (High)
- **Review Requirement**: **Mandatory Independent Review** prior to IC-1 integration into `main`
- **Default Optimization Policy**: `compile_py(..., optimize=False)` (`PassThroughOptimizer`) **unchanged**

---

## 1. Scope & Files Changed

| File | Role |
| :--- | :--- |
| `mlog/optimizer.py` | Integer bitset liveness & interference analysis (`_BitsetLiveness`, `_build_compact_cfg`, `_analyze_liveness_bitsets`, `_decode_bitmask`, `_symmetrize_interference_masks`), shared single-pass def-use table (`_IRDefUseInfo`, `_build_ir_def_use`, `_is_def_use_valid`, `_ir_structural_snapshot`), shared `_extract_ir_raw_tokens`, hybrid sparse/dense reserved-color palette graph coloring in `TempRegisterReusePass` (with label-collision reservation), and strict invalidation in `IROptimizerPipeline` |
| `src/optimizer.py` | Byte-for-byte mirror of `mlog/optimizer.py` |
| `tests/test_ir_optimizer.py` | `TestBitsetLivenessAndSharedDefUse` (10 proof-oriented & adversarial test methods covering F1 sparse high-index pinned temps + >4096 spillover, F2 forward/reversed/pinned cliques, F3 stale same-length def-use cache rejection, F4 instrumented `c1`/`c2`/`c3`/`c4` invalidation, `_build_compact_cfg` parity, irreducible/unreachable/empty/singleton/dup-dest CFGs, label collisions, R1 ASCII-only temporary suffix validation, and `optimize=False` default) |
| `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md` | Updated independent review dossier |
| `docs/MILESTONE_6_P2_3A_REMEDIATION.md` | Full Milestone 6 F1–F5 remediation report and benchmark tables |
| `.agents/memory/handoff.md`, `docs/HANDOFF.md` | Updated handoff records pointing to remediation review gate |

Zero changes to `mlog/compiler.py`, `mlog/parser.py`, `mlog/decompiler/`, `AGENTS.md`, `../Mindustry`, or any of the `7` protected `.pyi` stubs.

---

## 2. Correctness Proof & Semantic Invariants

### 2.1 Representation Isomorphism (Bitsets vs. `set[str]`)
Let $T = [t_0, t_1, \dots, t_{m-1}]$ be `all_temps` ordered by first appearance across instructions `0..n-1` (scanning `uses` before `defs` at each instruction — identical to `cbbe6ca`, guaranteeing identical greedy graph-coloring order). Every subset $S \subseteq T$ is represented uniquely by $\text{mask}(S) = \sum_{t_k \in S} 2^k$.

### 2.2 Per-Block Transfer & Fixed-Point Equivalence
- For multi-block or cyclic CFGs (`build_full_cfg=True` or not single-acyclic): computes upward-exposed `use_masks[b]`, `def_masks[b]`, and backward fixed-point `live_out[b] = OR(live_in[s])`, `live_in[b] = use[b] | (live_out[b] & ~def[b])`.
- For single acyclic blocks (`num_blocks == 1 and not succs_list[0]`) when `build_full_cfg=False`: `live_out_masks[0] == 0`, so the backward sweep starting from `live = 0` directly yields `live_in_masks[0] == live` upon reaching index `0`, pinning entry-live temps via `pinned_mask |= live`.
- Symmetrization (`_symmetrize_interference_masks`) is performed for public `analyze_liveness()` (`symmetrize=True`), adaptively using `to_bytes` + `_BYTE_BIT_OFFSETS` for wide dense bitmasks (`bit_length() > 64 and bit_count() > 8`), and skipped (`symmetrize=False`) for `TempRegisterReusePass`.

### 2.3 Unsymmetrized Palette Graph Coloring & Hybrid Sparse Reserved Colors (F1 & F2)
- **Hybrid reserved colors (F1)**: Let `dense_limit = min(num_temps, 4096)`. Reserved indices from pinned temporaries and temp-named `IRLabel`s are partitioned into `reserved_color_mask` (`c < dense_limit`, at most 4096 bits / 512 bytes) and `reserved_high: set[int]` (`c >= dense_limit`). High indices like `__tmp10000000` or `__tmp1000000000` never expand bitmasks.
- **Unsymmetrized palette coloring (F2)**: For unpinned vertex `i` in `0..num_temps-1`, `palette_colors` stores strictly increasing allocated non-reserved colors, `palette_members[k]` is the bitmask of vertices `< i` assigned `palette_colors[k]`, and `palette_forbids[k]` accumulates upper-triangle edges (`adj >= bit_v`) from vertices in slot `k`. Because every undirected interference edge `{v, i}` (`v < i`) is recorded in at least one of `interference_masks[i]` or `interference_masks[v]`, vertex `i` conflicts with slot `k` iff `(adj & palette_members[k]) or (palette_forbids[k] & bit_i)`. When no slot is free, the next strictly increasing non-reserved color is chosen in `O(1)` via `((~used_or_reserved_mask) & (used_or_reserved_mask + 1)).bit_length() - 1` (spilling monotonically to `next_high_color` past `reserved_high` when `>= dense_limit`).

### 2.4 Def-Use Cache Validation & Invalidation Discipline (F3)
- `_IRDefUseInfo` tracks `source_ir`, `source_len`, `source_labels`, `source_snapshot` (exact immutable per-node structural tuples via `_ir_structural_snapshot`), and `valid`.
- Direct callers (`_trusted_def_use=False`, default) validate `_is_def_use_valid(def_use, ir, label_names, trusted=False)` against `valid`, `source_len`, `source_labels`, and exact structural equality, safely falling back to a fresh scan on any same-length IR or label mutation.
- `IROptimizerPipeline.optimize()` copies `ir = list(instructions)` privately, invalidates `shared_def_use` across all `c1`/`c2`/`c3`/`c4` mutations, clears `du` per-instruction tables when zero compiler temps exist (preventing peak-memory retention across `JumpThreading`/`Fallthrough`), and passes `_trusted_def_use=True` (enforcing `valid`, `source_len == len(ir)`, `source_ir is ir`) with zero snapshot overhead.

### 2.5 Shared `IRRaw` Token Extraction (F5)
`_extract_ir_raw_tokens(instr: IRRaw)` is the single source of truth for `IRRaw` def/use/barrier extraction shared across `_get_ir_defs_uses`, `_build_ir_def_use`, and `_analyze_liveness_bitsets`.

---

## 3. Verification Summary

- **20 Standard Workloads (15 interleaved trials vs `cbbe6ca`)**: `20/20` byte-identical IR & liveness; **`-13.4%`** aggregate wall-clock (`51.909ms -> 44.966ms`), **`-38.2%`** aggregate peak memory (`3,045.9 -> 1,882.5 KiB`); `straight_large` `-3.3%`, `stress_temp_heavy` `-2.1%`, `stress_jump_chains` `-3.0%` (`45.6 KiB` peak mem vs `45.0 KiB` base / `62.2 KiB` on `d33bd6a`).
- **Dense Cliques (11 interleaved trials vs `cbbe6ca`)**: `clique_100` **`-69.1%`** wall / **`-96.8%`** mem; `clique_300` **`-74.9%`** wall / **`-96.7%`** mem (`clique_100_rev` `-64.3%`, `clique_300_rev` `-71.9%`).
- **F1 High-Index Pinned Temps (11 interleaved trials)**: `__tmp10000000` **`0.262ms / 6.8 KiB`** (down from `50.061ms / 31,254.1 KiB` on `d33bd6a`; faster and `-67%` lower memory than `cbbe6ca`).
- **600-program Differential CFG Fuzzer vs `cbbe6ca`**: `600/600` passed (`0` mismatches across CFG, liveness, register reuse, shared def-use, and full pipeline).
- **JVM Differential Equivalence**: `165/165` checks (`test_milestone_r_jvm` + `test_milestone_s_jvm`, `9/9` methods OK); `20/20` `benchmark_compiler.py --jvm` (`eq=True`).
- **Full Test Suite**: `python3 run_tests.py --all` `2,264/2,264` OK (`0` skips, `157.09s`); `PYTHONDEVMODE=1 python3 run_tests.py --all` `2,264/2,264` OK (`0` skips, `174.04s`).
- **Static Quality & Integrity**: `ruff check .` (0), `isort --check-only .` (0), mirror parity exact (`48/50` + `mlog/__init__.py == src/mlog.py`), `7` protected `.pyi` stubs & `AGENTS.md` & `../Mindustry` untouched.

---

## 4. Reviewer Focus Checklist (Remediation Gate)

1. Hybrid F1 dense/sparse reserved-color partition (`dense_limit = min(num_temps, 4096)`, `reserved_color_mask`, `reserved_high`, `next_high_color`) and spillover equivalence above 4096.
2. Unsymmetrized palette coloring equivalence (`palette_colors`, `palette_members`, `palette_forbids`, `all_forbids`, `adj >= bit_i` guard) on forward, reversed, cyclic, and pinned graphs.
3. Single-acyclic-block fast path (`is_single_acyclic and not build_full_cfg`) entry pinning and `live_in_masks[0]` parity.
4. F3 `_is_def_use_valid` + `_ir_structural_snapshot` on direct callers vs trusted pipeline path and zero-temp `du` table release.
5. Label-collision color reservation (`IRLabel("__tmp0")`) and `Emitter` safety.
6. F5 `_extract_ir_raw_tokens` parity across all `OPCODE_ARG_COUNTS` opcodes and unknown/invalid-arity barriers.
