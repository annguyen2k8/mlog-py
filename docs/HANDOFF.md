# Handoff: Milestone 6 — `P2-3A` Performance & Correctness Remediation

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Active Branch**: `optimizer/liveness-and-defuse` (branched from `main` `cbbe6ca65e9938c17721fbff85ace142e099a7bc`, prior head `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861`)
- **Remediation Report**: [`docs/MILESTONE_6_P2_3A_REMEDIATION.md`](MILESTONE_6_P2_3A_REMEDIATION.md)
- **Review Package**: [`docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`](P2_3A_INDEPENDENT_REVIEW_PACKAGE.md)
- **Status**: **ready-for-review** (All F1–F5 findings resolved, verified, and pushed; `main` untouched)
- **Mindustry Baseline**: `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Completed Scope (Milestone 6 — `P2-3A` Remediation)

- **F1 (Sparse reserved-color allocation [MEDIUM])**: Replaced unbounded dense `reserved_color_mask` in `mlog/optimizer.py` (mirrored byte-for-byte in `src/optimizer.py`) with a hybrid dense bitmask (`c < min(num_temps, 4096)`) + sparse `set[int]` (`reserved_high`). `__tmp10000000` dropped from `50.061ms / 31,254.1 KiB` on `d33bd6a` to **`0.262ms / 6.8 KiB`** (beating `cbbe6ca`'s `0.272ms / 20.8 KiB`).
- **F2 (Dense live-temp iteration regression [MEDIUM])**: Replaced `O(E)` bit-by-bit symmetrization and `while m:` coloring loops with unsymmetrized palette color-class bitmask coloring, adaptive `to_bytes` + `_BYTE_BIT_OFFSETS` scanning for wide dense masks in `analyze_liveness()`, a single-acyclic-block fast path, and zero-temp `du` table release. `clique_100` improved to **`-69.1%`** vs `cbbe6ca` (`-96.8%` peak mem), `clique_300` to **`-74.9%`** vs `cbbe6ca` (`-96.7%` peak mem), `straight_large` to **`-3.3%`**, `stress_temp_heavy` to **`-2.1%`**, `stress_jump_chains` peak mem to **`45.6 KiB`** (down from `62.2 KiB`), and 20-workload aggregate to **`-13.4%`** wall-clock / **`-38.2%`** peak memory (`20/20` byte-identical IR & liveness).
- **F3 (Stale same-length def-use cache [LOW])**: Hardened `_IRDefUseInfo` with `_ir_structural_snapshot` and `_is_def_use_valid` (exact structural + `label_names` + `valid` check for all direct callers), while preserving the zero-overhead trusted path inside `IROptimizerPipeline.optimize()`.
- **F4 (Adversarial test coverage [LOW] + label-collision fix)**: Expanded `TestBitsetLivenessAndSharedDefUse` in `tests/test_ir_optimizer.py` to `9` proof-oriented and adversarial test methods covering instrumented `c1`/`c2`/`c3`/`c4` invalidation, `_build_compact_cfg` vs `build_ir_cfg` equivalence, irreducible/unreachable/empty/singleton/dup-dest CFGs, high pinned temps + `>4096` spillover, dense cliques, stale same-length caches, and label collisions. Fixed a label-collision miscompilation bug when `IRLabel("__tmp0")` existed alongside unpinned temporaries.
- **F5 (Duplicated token scanning [LOW])**: Extracted single-source-of-truth `_extract_ir_raw_tokens(instr)` across `_get_ir_defs_uses`, `_build_ir_def_use`, and `_analyze_liveness_bitsets`, plus `_register_temp` closure and SSOT `_is_compiler_temp` slow-path delegation.

---

## 2. Next Gate

- **Fresh-context independent adversarial review** of the `P2-3A` remediation commit on `optimizer/liveness-and-defuse` by **Gemini 4 Helium (High)**.
- Do **not** merge `optimizer/liveness-and-defuse` into `main` or start Wave 2 until the independent review gate passes.

---

## 3. Verification Summary

- `PYTHONDEVMODE=1` focused optimizer + API + JVM tests: **`90/90` OK** (`19.778s`, `0` skips, `0` warnings).
- `python3 run_tests.py --all`: **`2,263/2,263` OK** (`0` skips, `0` failures, `0` errors, `188.87s`).
- `PYTHONDEVMODE=1 python3 run_tests.py --all`: **`2,263/2,263` OK** (`0` skips, `0` failures, `0` errors, `189.96s`).
- `ruff check .` (0), `isort --check-only .` (0), mirror parity exact (`48/50` + `mlog/__init__.py == src/mlog.py`).
- Protected `7` `.pyi` stubs, `AGENTS.md`, and `../Mindustry` (`17012d61d`): `0` diffs.
- JVM differential checks: **`165/165`** (`test_milestone_r_jvm` + `test_milestone_s_jvm`); `benchmark_compiler.py --jvm`: **`20/20`** `eq=True`; differential CFG fuzzer vs `cbbe6ca`: **`600/600`** passed.
