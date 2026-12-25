# Task handoff

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: ready-for-review
- **Goal**: Milestone 6 — `P2-3A` Performance & Correctness Remediation on `optimizer/liveness-and-defuse`. Resolve all actionable findings (`F1`–`F5`) from the independent adversarial review of `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861`, verify equivalence and benchmarks against `cbbe6ca65e9938c17721fbff85ace142e099a7bc`, and push for fresh-context independent review.

## Done

- **F1 (Sparse reserved-color allocation)**: Replaced unbounded `reserved_color_mask` in `mlog/optimizer.py` (mirrored to `src/optimizer.py`) with a hybrid representation (`dense_limit = min(num_temps, 4096)`, bitmask below threshold, `reserved_high: set[int]` at/above threshold). On `__tmp10000000`: `50.061ms / 31,254.1 KiB` (`d33bd6a`) -> `0.262ms / 6.8 KiB` (191× faster, 4,596× less memory; beats `cbbe6ca`'s `0.272ms / 20.8 KiB`).
- **F2 (Dense live-temp iteration regression)**: Replaced bit-by-bit symmetrization + `while m:` coloring in `TempRegisterReusePass` with unsymmetrized palette color-class bitmask coloring (`palette_colors`/`palette_members`/`palette_forbids`/`all_forbids`), added `_BYTE_BIT_OFFSETS` + `to_bytes` adaptive bit scanning for wide dense masks in `analyze_liveness()`, added single-acyclic-block fast path, and released `du` per-instruction tables when zero compiler temps exist. Benchmarks vs `cbbe6ca`: `clique_100` `-69.1%` wall / `-96.8%` mem, `clique_300` `-74.9%` wall / `-96.7%` mem, `straight_large` `-3.3%`, `stress_temp_heavy` `-2.1%`, `stress_jump_chains` `-3.0%` (`45.6 KiB` vs `62.2 KiB` on `d33bd6a`), 20-workload aggregate `-13.4%` wall / `-38.2%` peak mem (`20/20` IR & liveness identical).
- **F3 (Stale same-length def-use cache)**: Added `_ir_structural_snapshot` and `_is_def_use_valid` (`valid`, `source_len`, `source_labels`, exact structural snapshot) for all direct callers (`_trusted_def_use=False` default), preserving the zero-overhead trusted pipeline path (`_trusted_def_use=True` inside `IROptimizerPipeline.optimize()`).
- **F4 (Adversarial test coverage + label-collision fix)**: Added `5` new test methods and upgraded existing methods in `tests/test_ir_optimizer.py` (`TestBitsetLivenessAndSharedDefUse`, now `9` methods) covering instrumented `c1`/`c2`/`c3`/`c4` invalidation, direct `_build_compact_cfg` vs `build_ir_cfg` parity, irreducible/unreachable/empty/singleton/dup-dest CFGs, high pinned temps + `>4096` spillover, dense cliques, stale same-length caches, and label collisions. Fixed a label-collision soundness bug where `IRLabel("__tmp0")` could be overwritten by register reuse (`set y __tmp0` emitted as `set y 0`).
- **F5 (Duplicated token scanning)**: Extracted single-source-of-truth `_extract_ir_raw_tokens(instr)` shared by `_get_ir_defs_uses`, `_build_ir_def_use`, and `_analyze_liveness_bitsets`, plus `_register_temp` closure and SSOT `_is_compiler_temp` slow-path delegation.
- Documented all findings, benchmarks, limitations, and Git state in `docs/MILESTONE_6_P2_3A_REMEDIATION.md`, updated `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`, `.agents/memory/handoff.md`, and `docs/HANDOFF.md`.

## Next

1. **Next gate**: Gemini 4 Helium (High) performs a fresh-context independent adversarial review of the `P2-3A` remediation commit on `optimizer/liveness-and-defuse`.
2. After independent review passes, integrate Wave 1 branches into `main` in canonical order (`P1-2` -> `P0-2` -> `P1-3` -> `P2-3A` -> `P2-5`) and verify `IC-1` before starting Wave 2.

## Blocked

- Awaiting fresh-context independent adversarial review of the `P2-3A` remediation commit before merging `optimizer/liveness-and-defuse` into `main`.

## Verification

- Focused optimizer + API + JVM (`PYTHONDEVMODE=1`): `90/90` OK (`19.778s`, `0` skips, `0` warnings).
- Full suite (`python3 run_tests.py --all`): `Ran: 2263 | Passed: 2263 | Skipped: 0 | Failures: 0 | Errors: 0` (`188.87s`).
- Full suite under `PYTHONDEVMODE=1`: `Ran: 2263 | Passed: 2263 | Skipped: 0 | Failures: 0 | Errors: 0` (`189.96s`).
- `ruff check .`: exit `0` (`All checks passed!`); `isort --check-only .`: exit `0` (`Skipped 12 files`).
- Mirror parity: `cmp -s mlog/optimizer.py src/optimizer.py` exit `0`; `common=50 same=48 diffs=['__init__.py', 'mlog.py'] init_eq_src_mlog=True`.
- Protected files (`7` `.pyi` stubs + `AGENTS.md`): `0` diff bytes vs `cbbe6ca`; `../Mindustry` clean at `17012d61d9e4c3cbd9820d87e81c24495486ac53`.
- JVM differential checks: `165/165` (`r_cmp=121`, `s_cmp=43`, `+1 op rand`); `benchmark_compiler.py --jvm`: `20/20` `eq=True`; 600-program differential random CFG fuzzer vs `cbbe6ca`: `600/600` passed.
