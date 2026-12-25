# Task handoff

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: ready-for-review
- **Goal**: Milestone 5 — Wave 1 Implementation. Implement all 5 planned Wave 1 workstreams (`P1-2`, `P0-2`, `P1-3`, `P2-3A`, `P2-5`) on isolated, file-disjoint branches from `main` (`cbbe6ca65e9938c17721fbff85ace142e099a7bc`), push all branches with complete validation evidence, keep `main` unchanged, and stop at IC-1 readiness.

## Done

- Verified starting baseline: `main` and `origin/main` clean at `cbbe6ca65e9938c17721fbff85ace142e099a7bc`, `../Mindustry` clean at `17012d61d9e4c3cbd9820d87e81c24495486ac53`, `AGENTS.md` untouched, toolchain `Python 3.14.10`, `ruff 0.17.6`, `isort 9.0.2`, `mypy 2.4.1`, `build 1.6.1`.
- Confirmed zero file overlap across all 5 Wave 1 workstreams (`PAIRWISE FILE OVERLAPS: []` across 28 total changed files); executed sequentially in canonical order (`P1-2` → `P0-2` → `P1-3` → `P2-3A` → `P2-5`) in the single working tree, each branched independently from `cbbe6ca`.
- **`P1-2` (`infra/ci-test-hygiene` @ `72032d545d5edb698daa5c8250296d1d122425e3`)**: Extracted all `9` Mindustry-dependent tests into `tests/test_beta_arrays_jvm.py` and `tests/test_misc_mindustry_jvm.py` registered in `run_tests.py` (`logicids.dat` now resolves `MINDUSTRY_ASSETS_PATH` / `mindustry_discovery`); added `tests/test_mirror_parity.py` (`5` tests); stabilized `tests/test_corpus_hardening.py::test_linear_scaling_and_memory` (warm-up + separate `tracemalloc` + 5-trial median); hardened `.github/workflows/ci.yml` `--fast` skip-hygiene & parity check; dispatched `.github/workflows/mindustry-v160-9.yml` (`D3`, run `51799144754` -> **`success`**).
- **`P0-2` (`fix/content-exception-narrowing` @ `513ab3a6428365bf2f8c099929638108be24f941`)**: Narrowed all `6` `# noqa: BLE001` catches in `mlog/content_cache.py` (mirrored to `src/content_cache.py`) to exact `(OSError, ValueError, RecursionError)` / `(sqlite3.DatabaseError, ValueError, RecursionError)` / `(ValueError, RecursionError)` contracts with inner `unlink()` strictly `OSError`; split all `4` `analyze_project` catches in `mlog/content_analyzer.py` (mirrored to `src/content_analyzer.py`) into `_PARSE_ERRORS` (`SyntaxError`, `UnicodeDecodeError`, `ValueError`, `RecursionError`, `MlogParseError` -> `reason="parse_error"`) vs unexpected per-file failures (`reason="analysis_error"`); added `5` regression tests in `tests/test_content_cache.py` and `tests/test_project_analyzer.py`.
- **`P1-3` (`infra/sdist-packaging-hygiene` @ `da7bac0855e2e721b180d890ff25d2680138b979`)**: Replaced `include src/mlog.pyi` in `MANIFEST.in` with `include CHANGELOG.md` + `prune src` (preventing stale `egg-info/SOURCES.txt` leakage); hardened `.github/workflows/publish.yml` with release-tag/version parity, sdist content check, and independent clean-venv wheel + sdist smoke tests; extended `tests/test_packaging_and_wheel.py` with independent sdist build/install smoke, sdist content hygiene, and version consistency tests.
- **`P2-3A` (`optimizer/liveness-and-defuse` @ `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861`)**: Replaced inner `set[str]` liveness & interference sweeps in `mlog/optimizer.py` (mirrored to `src/optimizer.py`) with arbitrary-precision integer bitsets, lightweight `_build_compact_cfg` (preserving full `IRCFG`/`LivenessResult` for public `analyze_liveness`), O(1) lowest-zero-bit graph coloring, and shared `_IRDefUseInfo` with strict invalidation on Phase 1 mutation; added `TestBitsetLivenessAndSharedDefUse` (`4` proof-oriented test methods) and independent review dossier `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`.
- **`P2-5` (`infra/jvm-harness-cleanup` @ `f82d28ed2b4dc6fc0c789fd21be53aa7d263543f`)**: Deduplicated observable core state/var dumping in `tools/harness/MindustryHarness.java`, deterministically reset `GlobalVars.rand` (`0x5EED1607L`) in `resetWorld()`/`initEnvironment()`, eliminated all `3` `sun.misc.Unsafe` `javac` warnings (reflective lookup) and the unchecked `Seq[]` note (`0` warnings, `0` notes); added missing-runtime/compile-failure tests in `tests/test_harness_classpath.py` and deterministic `op rand` + zero-warning `javac` tests in `tests/test_tier3_runtime.py`.
- Updated `docs/HANDOFF.md`, `.agents/memory/handoff.md`, and `docs/DEVELOPMENT_STRATEGY.md` on `docs/wave1-ic1-handoff` while keeping `main` and `origin/main` strictly unchanged at `cbbe6ca65e9938c17721fbff85ace142e099a7bc`.

## Next

1. Conduct **mandatory independent review** of `P2-3A` (`optimizer/liveness-and-defuse` @ `d33bd6a`; review dossier at `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`).
2. Complete CI & lightweight review checks for `P1-2` (`72032d5`), `P0-2` (`513ab3a`), `P1-3` (`da7bac0`), and `P2-5` (`f82d28e`).
3. Once all review gates pass, integrate Wave 1 into `main` in canonical order (`P1-2` -> `P0-2` -> `P1-3` -> `P2-3A` -> `P2-5`) and verify `IC-1` (`main` green across all CI jobs + `--all`) before starting Wave 2 (`P1-6`, `P1-1`, `P2-3B`).

## Blocked

- Awaiting mandatory independent review of `P2-3A` (`optimizer/liveness-and-defuse`) and IC-1 integration approval before merging any Wave 1 branch into `main`.

## Verification

- `P1-2` (`72032d5`): `ruff check .` (0), `isort --check-only .` (0), `--fast` simulated without Mindustry `1,515/1,515` (`0` skips), `--jvm` `744/744` (`0` skips), `--all` `2,259/2,259` (`0` skips), `PYTHONDEVMODE=1` focused `33/33` OK; `mindustry-v160-9.yml` dispatch run `51799144754` `success`.
- `P0-2` (`513ab3a`): `ruff check .` (0), `isort --check-only .` (0), `mypy --no-native-parser --explicit-package-bases --follow-imports=silent mlog/content_cache.py mlog/content_analyzer.py mlog/content_validator.py` (`0` errors), `PYTHONDEVMODE=1` focused `72/72` OK, `--all` `2,259/2,259` (`0` skips); mirror parity exact.
- `P1-3` (`da7bac0`): `ruff check .` (0), `isort --check-only .` (0), `PYTHONDEVMODE=1` packaging & stub suite `31/31` OK (`0` `src/` entries in sdist, wheel & sdist clean-venv smoke + Pyright + version parity), `--all` `2,257/2,257` (`0` skips).
- `P2-3A` (`d33bd6a`): `ruff check .` (0), `isort --check-only .` (0), `mypy` on `mlog/optimizer.py` `206` errors (down from `217`, `-11`), interleaved head-to-head vs `main`: `20/20` byte-identical IR & liveness (`-18.7%` to `-25.9%` branch/loop speedups, `-11.7%` total), `165/165` JVM differential checks (`test_milestone_r_jvm` + `test_milestone_s_jvm`), `20/20` `benchmark_compiler.py --jvm` (`eq=True`), `PYTHONDEVMODE=1` focused `85/85` OK, `--all` `2,258/2,258` (`0` skips); mirror parity exact.
- `P2-5` (`f82d28e`): `python3 tools/build_harness.py --test` exit `0` (`0` `javac` warnings, `0` unchecked notes), `ruff check .` (0), `isort --check-only .` (0), `PYTHONDEVMODE=1` focused `149/149` OK, `--jvm` `737/737` (`0` skips), `--all` `2,258/2,258` (`0` skips).
- All 5 branches: `7` protected `.pyi` stubs, `AGENTS.md`, and `../Mindustry` untouched (`0` diffs); `main` and `origin/main` strictly unchanged at `cbbe6ca65e9938c17721fbff85ace142e099a7bc`.
