# Handoff: Loop Codegen Refactor, JVM Semantic Verification & Full Test Suite Cleanup

- **Updated**: 2026-12-20
- **Status**: Done (100% green suite; ready for / pushed to `origin/main`)
- **Target Engine**: Mindustry v8 (`v160.7`, commit `17012d61d`, `archash=7445105cd2`)
- **Repository / Branch**: `https://github.com/annguyen2k8/mlog-py` (`main`)

---

## 1. Goal & Summary

Complete live Mindustry v160.7 JVM semantic verification for the `for` / `while` loop code-generation refactor, resolve all pre-existing test failures, errors, and legacy skips so the entire test suite reaches 100% green (`0` failures, `0` errors, `0` skips), record verified documentation, and commit/push the logically grouped changes to GitHub.

---

## 2. Environment & Dependency Versions

| Component | Verified Version / Path |
| --- | --- |
| OS / Shell | Linux aarch64 (Termux on Android) |
| Python | `Python 3.14.10` |
| Java Runtime / Compiler | `OpenJDK 21.0.13.1` (`java`, `javac`) |
| Gradle Wrapper | `Gradle 9.3.1` (`../Mindustry/gradlew`, invoked via `sh ./gradlew` on Termux) |
| Mindustry Core Checkout | `../Mindustry` at exact tag `v160.7` (`17012d61d`) |
| Compiled Core Classes | `../Mindustry/core/build/classes/java/main` |
| Core Assets (`logicids.dat`) | `../Mindustry/core/assets` |
| Arc Dependency Hash | `archash=7445105cd2` (from `../Mindustry/gradle.properties`) |
| Resolved Arc Artifacts | `com.github.Anuken.Arc:{arc-core,flabel,freetype,g3d,fx,arcnet,packer,natives-android,natives-freetype-android}:7445105cd2` in `~/.gradle/caches/modules-2/files-2.1/com.github.Anuken.Arc/` |
| Compiled JVM Harness | `build/mindustry/test/MindustryHarness.class` (gitignored) |

---

## 3. Reproducible JVM Harness Build Procedure

No custom environment variables are required once `../Mindustry` and the Gradle cache are populated (`src/mindustry_discovery.py` auto-discovers all paths). Optional overrides remain supported: `MINDUSTRY_CORE_PATH`, `ARC_JARS_PATH`, `MINDUSTRY_HARNESS_BUILD`, `MINDUSTRY_ASSETS_PATH`.

```bash
# 1. Materialize exact Mindustry v160.7 core classes & Arc 7445105cd2 jars into Gradle cache
#    (On Termux, invoke via `sh ./gradlew` because /usr/bin/env does not exist)
cd ../Mindustry
sh ./gradlew :core:classes --no-daemon -Dorg.gradle.jvmargs="-Xms256m -Xmx1536m"

# 2. Build and sanity-test MindustryHarness into gitignored build/
cd ../mlog-py
python3 tools/build_harness.py --test
```

---

## 4. Root Causes, Architecture Decisions & Fixes

### A. Loop Codegen Refactor & Decompiler Recovery (`7d2708c`)
- Unified `for` / `while` lowering into `Compiler._compile_loop(...)` in `mlog/compiler.py` (synced byte-for-byte to `src/compiler.py`):
  - Pure post-test (`guaranteed_entry=True`) for statically non-empty `for i in range(...)` using IEEE-754 double bounds.
  - Guarded post-test (`guaranteed_entry=False`) for dynamic-bound/zero-iter/dynamic-step `for` loops and pure rotatable `while` loops (within `_MAX_ROTATE_COND_EXTRA_INSTRS = 2`).
  - Pre-test fallback for side-effecting / call / `read` / `sensor` / `is not` conditions.
- Added provably-sound guarded rotated `while` recovery (`CFGStructurer._match_guarded_rotated_loop`, Pattern A0) and `_rotated_continue_target` tracking in `mlog/decompiler/structurer.py` (synced to `src/decompiler/structurer.py`), preserving the zero-guessing decompiler contract and 100% source-map coverage.

### B. JVM Harness Observability & Differential Verification (`e84c55a`)
- Extended `tools/harness/MindustryHarness.java`, `src/mindustry_validator.py`, and `mlog/mindustry_validator.py` with:
  - `HALTED:<true|false>` (`RunResult.halted`) distinguishing clean termination from step-budget exhaustion.
  - `MEM_SLOT:<name>:<idx>=<val>` (`RunResult.memory`) exporting non-default slots from linked `MemoryBlock.MemoryBuild` instances (`cell1`, `bank1`) via Mindustry's public `mbld.read(...)` API.
- Added `tests/test_loop_jvm_differential.py` (registered in `run_tests.py`): 12 differential test methods (~60 sub-cases) comparing Python VM (`run_mlog_vm_full`) and Mindustry v160.7 `LExecutor` across final variables, memory/array contents (`cell1`, `bank1`, `BlockArray`, `LocalArray`), `print`/`printflush` outputs, termination behavior, control flow, mutable conditions, IEEE-754/epsilon/`strictEqual`/`null`/`2**53` float semantics, pre-test vs rotated JVM parity, and decompiler round-trips.
- Updated `tests/test_p8_remediation_jvm.py::test_large_compiler_program_jvm_assignment_layout` from mid-loop truncation (`max_steps=300`) to full completion (`max_steps=1000`): rotated loops finish in `324` steps / `41` ticks vs `356` steps / `45` ticks with 100% identical final observable state (`acc=192, i=8, halted=True`).

### C. Pre-Existing Test Cleanup (`0273996`)
1. **`tests/test_p5_remediation.py` (2 skipped JVM tests + 1 Windows path error)**:
   - Replaced stale nonexistent import `tools.harness.mindustry_harness.MindustryHarness` with the canonical `src.mindustry_validator` (`is_mindustry_available`, `get_mindustry_unavailable_reason`, `run_with_mindustry`). Both `test_crit01_power_runtime_jvm` and `test_crit02_op_land_runtime_jvm` now execute live against Mindustry v160.7 JVM and pass.
   - Replaced hardcoded Windows path `D:\Anzuno\mlog-py\tests\corpus\handwritten\base_manager_120.mlog` with cross-platform `Path(__file__).resolve().parent / "corpus" / "handwritten" / "base_manager_120.mlog"`.
2. **`tests/test_decompiler_control_flow_realworld.py` (ADR-004 `gamehandle` assertion)**:
   - `gamehandle.mlog` has two genuine loop-exit gaps (`[29, 31)` and `[48, 49)`) that skip `stop` instructions. Per **ADR-004 Section 2.3**, `CFGStructurer` must preserve those regions as `UnstructuredNode` so recompilation does not execute skipped `stop` instructions.
   - Updated `test_real_files_roundtrip_coverage` to assert ADR-004 compliance on `gamehandle` (Loop 1 structured as `while i < tiles:`, Loops 2 & 3 preserved with exact exit-gap diagnostics, 51/51 recompiled instructions) while keeping `assertNotIn("[UNSTRUCTURED REGION]", ...)` for `arithmetic_dataflow` and `render`.
3. **`tests/test_decompiler_examples.py` (`content_aware_decompile.py` standalone demo)**:
   - `examples/decompiler/content_aware_decompile.py` is a standalone Python demo script (using Python `print(...)` and `decompile(..., content_aware=True)`), not a `.mlog`-companion DSL file.
   - Excluded it from the `.mlog`-companion filter alongside `roundtrip_verify.py` and `sourcemap_debug.py`, and added dedicated regression test `test_standalone_content_aware_demo_runs_cleanly` that executes the script with repo `PYTHONPATH` and asserts exit code `0` and `"Semantic roundtrip verified!"`.

---

## 5. Final Verification Results (Post-All-Code-Changes)

| Command | Ran | Passed | Skipped | Failures | Errors | Result |
| --- | --- | --- | --- | --- | --- | --- |
| `diff -q` (`mlog/` vs `src/` for `compiler.py`, `decompiler/structurer.py`, `mindustry_validator.py`) | 3 | 3 | 0 | 0 | 0 | **SYNC_OK** |
| `python3 tools/build_harness.py --test` | 1 | 1 | 0 | 0 | 0 | **Pass** (3 instructions assembled cleanly) |
| `python3 tests/test_agent_memory.py` | 6 | 6 | 0 | 0 | 0 | **Pass** (`0.013s`) |
| `python3 run_tests.py --jvm` | 651 | 651 | 0 | 0 | 0 | **Pass** (`97.01s`) |
| `python3 run_tests.py --all` | 1867 | 1867 | 0 | 0 | 0 | **Pass** (`280.30s`) |

Additional JVM semantic parity evidence:
- 38/38 `HEAD` (pre-refactor) vs refactored compiler differential probes matched 100% on real Mindustry v160.7 `LExecutor`.
- 12/12 `tests/test_loop_jvm_differential.py` methods (~60 sub-cases) passed with 0 discrepancies between Python VM and Mindustry v160.7 JVM.

---

## 6. Commits & Push Status

Commits created on `main` (relative to `adfeb02`):
1. `7d2708c` — `perf(compiler): rotate for/while loops to post-test and recover in decompiler`
2. `e84c55a` — `test(jvm): add memory/halt observability and loop differential verification suite`
3. `0273996` — `test(cleanup): fix pre-existing P5 JVM/path, ADR-004 realworld, and decompiler example tests`
4. *(current commit)* — `docs(handoff): record JVM verification, cleanup fixes, and full green suite results`

Push target: `origin` (`https://github.com/annguyen2k8/mlog-py`), branch `main` (non-force push, no release tags created).

---

## 7. Remaining Limitations & Recommended Next Step

- **Remaining test issues**: None (`1867/1867` passing, `0` skipped, `0` failures, `0` errors).
- **Optional next milestone**:
  - Fold literal negative step (`-1`) directly in `compile_for` instead of `op sub __tmp 0 1`.
  - Rotate internal `BlockArray.fill()` initialization loops.
  - Add an ADR documenting the rotated loop IR / CFG contract alongside ADR-003 and ADR-004.
