# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: ready-for-review
- **Goal**: Phase 1 — PR 1A (`infra/ci-packaging-harness-hygiene`): selectively apply `P1-2` (CI `--fast` skip hygiene + mirror parity gate), `P1-3` (sdist/publish hygiene), and `P2-5` (JVM harness cleanup & deterministic `GlobalVars.rand` reset) on top of clean `main` (`1618af4`), verified end-to-end against Mindustry `v160.7`.

## Done

- Committed Phase 0 `docs/` cleanup on `main` at `1618af4` (removed 62 historical milestone/audit reports + `docs/HANDOFF.md`, keeping 17 live docs).
- Opened branch `infra/ci-packaging-harness-hygiene` from `1618af4` and cleanly applied 19 code/CI/test/harness files from `archive/wave1-wave2-01b26fd` (`P1-2` `76c818c`, `P1-3` `172b44a`, `P2-5` `e8412de`) with zero milestone report bloat and zero changes to `mlog/`, `src/`, `AGENTS.md`, or the 7 protected `.pyi` stubs.
- Verified full lint, mirror parity, packaging/sdist, JVM harness build (zero `javac` warnings), `--fast` hygiene gate, and real Mindustry `v160.7` JVM suite.

## Next

1. On user confirmation, commit `infra/ci-packaging-harness-hygiene` (and push/merge if requested).
2. Phase 1 — **PR 1B** (`feat/v160-7-parity-and-validation`): selectively bring `P0-1` (`5bb7118`), `P1-6` (`dd44900`), `P1-1` (`adc60fa` — requires explicit D2 confirmation to regenerate 7 `.pyi` stubs), and `P0-2` (`513ab3a`).
3. Phase 1 — **PR 1C** (`perf/optimizer-bitsets-and-decompiler-roundtrip`): selectively bring `P2-3A` (`e7eb08d`) and `P2-3B` (`1fbfc5f`), then evaluate `v0.12.0` release cut.

## Blocked

- none.

## Verification

- `ruff check .`: `All checks passed!` (exit `0`); `isort --check-only .`: `Skipped 12 files` (exit `0`).
- `python3 tools/build_harness.py -o "$TMP" --test`: compiled with zero warnings; `Sanity test passed! Assembled 3 instructions cleanly.` (exit `0`).
- `python3 run_tests.py --fast -v` + `tools/verify_ci_fast_hygiene.py`: **`1,510/1,510` passed** (`5/5` mirror parity, `0` skipped, `0` failures, `0` errors, `166.18s`, exit `0`).
- `python3 run_tests.py --jvm` (real Mindustry `v160.7` engine): **`746/746` passed** (`0` skipped, `0` failures, `0` errors, `64.65s`, exit `0`). Total: **`2,256/2,256` PASSED**.
