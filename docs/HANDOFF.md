# Handoff: Milestone 5 — Wave 1 Implementation (IC-1 Ready)

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Base Branch (`main`)**: Strictly unchanged at `cbbe6ca65e9938c17721fbff85ace142e099a7bc` (synchronized with `origin/main`)
- **Handoff Tracking Branch**: `docs/wave1-ic1-handoff` (branched from `cbbe6ca`)
- **Status**: **ready-for-review** (all 5 Wave 1 branches implemented, verified, and pushed; stopped at IC-1 readiness — no branches merged, Wave 2 not started)
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Execution Order, Disjointness Verification & Branch Inventory

Before implementation, `docs/HANDOFF.md`, `.agents/memory/handoff.md`, and [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) were reconciled against `main` (`cbbe6ca65e9938c17721fbff85ace142e099a7bc`). Pairwise file ownership across all 5 workstreams was verified as **100% file-disjoint** (`0` overlapping files across `28` total touched files). Because implementation executed in a single working tree by Gemini 4 Neon exclusively, the 5 independent branches were executed sequentially from `cbbe6ca` in canonical merge order:

| Order | ID | Branch | Pushed Commit | Files | Full Suite (`--all`) | Review Gate |
| :---: | :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | **`P1-2`** | `infra/ci-test-hygiene` | `72032d545d5edb698daa5c8250296d1d122425e3` | 12 | `2,259/2,259` (`0` skips) | CI + Lightweight |
| 2 | **`P0-2`** | `fix/content-exception-narrowing` | `513ab3a6428365bf2f8c099929638108be24f941` | 6 | `2,259/2,259` (`0` skips) | CI + Lightweight |
| 3 | **`P1-3`** | `infra/sdist-packaging-hygiene` | `da7bac0855e2e721b180d890ff25d2680138b979` | 3 | `2,257/2,257` (`0` skips) | CI + Lightweight |
| 4 | **`P2-3A`** | `optimizer/liveness-and-defuse` | `d33bd6a2e7e9c930beb748cee46b3e4ff4d39861` | 4 | `2,258/2,258` (`0` skips) | **Mandatory Independent Review** |
| 5 | **`P2-5`** | `infra/jvm-harness-cleanup` | `f82d28ed2b4dc6fc0c789fd21be53aa7d263543f` | 3 | `2,258/2,258` (`0` skips) | CI + Lightweight |

---

## 2. Workstream Summaries & Verification Evidence

### 2.1 `P1-2` — CI/Test Hygiene (`infra/ci-test-hygiene` @ `72032d5`)
- **Changes**: Extracted all `9` Mindustry-dependent tests out of `tests/test_block_array.py`, `tests/test_local_array.py`, `tests/test_unified_array.py`, `tests/test_p5_remediation.py`, `tests/test_int_enum.py`, and `tests/test_content_api.py` into `tests/test_beta_arrays_jvm.py` (`5` tests) and `tests/test_misc_mindustry_jvm.py` (`4` tests, with `logicids.dat` resolving `MINDUSTRY_ASSETS_PATH` / `mindustry_discovery` / sibling checkout) registered in `run_tests.py`; added `tests/test_mirror_parity.py` (`5` tests covering file inventory, `48/50` common byte-parity, `mlog/__init__.py == src/mlog.py`, `7` protected stubs, and `src._SUBMODULES`/`_DECOMP_SUBMODULES` identity); stabilized `tests/test_corpus_hardening.py::test_linear_scaling_and_memory` (warm-up + separate `tracemalloc` + 5-trial median); hardened `.github/workflows/ci.yml` `--fast` step to verify `tests.test_mirror_parity` ran and `0` Mindustry skips occurred.
- **Decision `D3` Completed**: Triggered manual `workflow_dispatch` on `.github/workflows/mindustry-v160-9.yml` (run `51799144754`) — **`completed` / `success`**.
- **Validation**: `ruff check .` (`0.17.6`, exit `0`), `isort --check-only .` (`9.0.2`, exit `0`), simulated no-Mindustry `--fast` `1,515/1,515` (`0` skips), `--jvm` `744/744` (`0` skips), `--all` `2,259/2,259` (`0` skips), `PYTHONDEVMODE=1` focused `33/33` OK.

### 2.2 `P0-2` — Content Exception Narrowing (`fix/content-exception-narrowing` @ `513ab3a`)
- **Changes**: Narrowed all `6` `# noqa: BLE001` catches in `mlog/content_cache.py` (mirrored byte-for-byte to `src/content_cache.py`) to `(OSError, ValueError, RecursionError)` (JSON index load/rebuild, with `unlink()` strictly `OSError` and no double-unlink), `(sqlite3.DatabaseError, ValueError, RecursionError)` (SQLite entry/snapshot reads), and `(ValueError, RecursionError)` (analysis/validation deserialization). Split all `4` `analyze_project` catches in `mlog/content_analyzer.py` (mirrored to `src/content_analyzer.py`) into `_PARSE_ERRORS = (SyntaxError, UnicodeDecodeError, ValueError, RecursionError, MlogParseError)` (`reason="parse_error"`) vs isolated unexpected analyzer failures (`reason="analysis_error"`). Added `5` regression tests in `tests/test_content_cache.py` and `tests/test_project_analyzer.py`.
- **Validation**: `ruff check .` (exit `0`), `isort --check-only .` (exit `0`), `mypy --no-native-parser --explicit-package-bases --follow-imports=silent mlog/content_cache.py mlog/content_analyzer.py mlog/content_validator.py` (`0` errors), `PYTHONDEVMODE=1` focused `72/72` OK, `--all` `2,259/2,259` (`0` skips).

### 2.3 `P1-3` — Sdist Packaging Hygiene (`infra/sdist-packaging-hygiene` @ `da7bac0`)
- **Changes**: Removed `include src/mlog.pyi` from `MANIFEST.in` and added `include CHANGELOG.md` + `prune src` (preventing stale `egg-info/SOURCES.txt` leakage even on dirty dev machines); updated `.github/workflows/publish.yml` with release-tag/version parity check, sdist content audit, and independent wheel + sdist clean-venv smoke tests; expanded `tests/test_packaging_and_wheel.py` with independent sdist build/install smoke tests, sdist content hygiene (`0` `src/` entries), and cross-artifact version consistency checks.
- **Validation**: `ruff check .` (exit `0`), `isort --check-only .` (exit `0`), `PYTHONDEVMODE=1` `test_packaging_and_wheel` + `test_imports_and_stub` `31/31` OK (including Pyright wheel verification), `--all` `2,257/2,257` (`0` skips).

### 2.4 `P2-3A` — Optimizer Liveness & Def-Use (`optimizer/liveness-and-defuse` @ `d33bd6a`)
- **Changes**: Implemented arbitrary-precision integer bitset liveness & interference analysis (`_BitsetLiveness`, `_build_compact_cfg`, `_analyze_liveness_bitsets`, `_decode_bitmask`), O(1) lowest-zero-bit graph coloring in `TempRegisterReusePass`, and shared single-pass `_IRDefUseInfo` (`_build_ir_def_use`) with strict invalidation on any Phase-1 mutation in `mlog/optimizer.py` (mirrored to `src/optimizer.py`). Preserved `optimize=False` default and full `analyze_liveness()` / `IRBasicBlock` / `LivenessResult` public API contracts. Added `TestBitsetLivenessAndSharedDefUse` (`4` proof-oriented test methods) in `tests/test_ir_optimizer.py` and the independent review dossier `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md` on the branch.
- **Validation**: `ruff check .` (exit `0`), `isort --check-only .` (exit `0`), `mypy` on `mlog/optimizer.py` `206` errors (down from `217`, `-11`), interleaved head-to-head vs `main`: `20/20` byte-identical IR & liveness (`-18.7%` to `-25.9%` branch/loop speedups, `-11.7%` total), **`165/165`** JVM differential checks (`test_milestone_r_jvm` + `test_milestone_s_jvm`), `20/20` `benchmark_compiler.py --jvm` (`eq=True`), `PYTHONDEVMODE=1` focused `85/85` OK, `--all` `2,258/2,258` (`0` skips).

### 2.5 `P2-5` — JVM Harness Cleanup (`infra/jvm-harness-cleanup` @ `f82d28e`)
- **Changes**: Deduplicated observable core state & variable serialization in `tools/harness/MindustryHarness.java` (`appendObservableNonVarState` / `appendObservableVars`), deterministically seeded `GlobalVars.rand` (`0x5EED1607L`) on `resetWorld()`/`initEnvironment()`, eliminated all `3` `sun.misc.Unsafe` `javac` warnings (standard reflection) and the unchecked `Seq[]` note (`newUnitSeqArray`). Added missing-runtime/compile-failure tests in `tests/test_harness_classpath.py` and deterministic `op rand` + zero-warning `javac -Xlint:unchecked` tests in `tests/test_tier3_runtime.py`.
- **Validation**: `python3 tools/build_harness.py --test` exit `0` (`0` `javac` warnings, `0` unchecked notes), `ruff check .` (exit `0`), `isort --check-only .` (exit `0`), `PYTHONDEVMODE=1` focused `149/149` OK, `--jvm` `737/737` (`0` skips), `--all` `2,258/2,258` (`0` skips).

---

## 3. Protected Invariants & Next Steps (IC-1 Gate)

- **Protected files**: All `7` generated `.pyi` stubs, `AGENTS.md`, and `../Mindustry` (`17012d61d`) have `0` diffs across all 5 branches.
- **`main` untouched**: `main` and `origin/main` remain at `cbbe6ca65e9938c17721fbff85ace142e099a7bc`.
- **Next Steps**:
  1. Execute **mandatory independent review** of `P2-3A` (`optimizer/liveness-and-defuse` @ `d33bd6a`, dossier `docs/P2_3A_INDEPENDENT_REVIEW_PACKAGE.md`).
  2. Complete CI & lightweight review checks for `P1-2`, `P0-2`, `P1-3`, and `P2-5`.
  3. After all review gates pass, merge in canonical order (`P1-2` → `P0-2` → `P1-3` → `P2-3A` → `P2-5`), reconcile docs on `main`, and verify `IC-1` before starting Wave 2 (`P1-6`, `P1-1`, `P2-3B`).
