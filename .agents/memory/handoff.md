# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Complete Phase 2A.1 (`compiler/modularize-lowering`), Phase 3 user-facing features (compiler ergonomics/diagnostics, `mlog.beta` stub fixes, `UnreachableCodeEliminationPass`, CLI `--stats`/`--show-source`/`--watch` & 64-byte link warnings), and Mindustry `v160.9` latest-baseline promotion on local `main`, ready to evaluate `v0.12.0` release.

## Done

- **Phase 2A.1 (`6ef8b8a` -> merge `be28ea0`)**: Modularized `mlog/compiler.py` (`7,784` -> `2,971` LOC) into 4 internal modules (`_compiler_constfold.py`, `_compiler_arrays.py`, `_compiler_namespaces.py`, `_compiler_intrinsics.py`), mirrored in `src/` + `src/__init__.py` (`_SUBMODULES`). Max function `<= 365` LOC, `144/144` byte-identical MLOG hashes across 20 benchmarks + 32 corpus files, `0` memory delta, `mypy` errors `364 -> 360`, cross-review `PASS_WITH_NOTES` (`0` blocking).
- **Phase 3A+3B (`d09d6ab` -> merge `79fe72d`)**:
  - Replaced `has_explicit_return` in `compile_function_def` with CFG reachability (`_ir_range_always_terminates`) to omit dead trailing `set @counter __ret_<fn>` on provably exhaustive functions.
  - Added opt-in `CompileError.format_snippet(source, context_lines=1)` preserving `str(CompileError)`.
  - Enabled `message()` keyword arguments in `mlog/parser.py` (`_INTRINSICS_WITH_KEYWORDS`), rejected `**kwargs` explicitly, and aligned `message()` `target_dest` parity with `message.<method>()`.
  - Tightened `mlog/beta/__init__.pyi` overloads to reject `Array[float](size=2, block="cell1", default=1.0)` and `BlockArray[str] = Array("cell1", 10, int)` in `mypy` while preserving `test_imports_and_stub`. Cross-review `PASS_WITH_NOTES` (`0` blocking).
- **Phase 3C+3D (`d1bab95` -> merge `3d4904e`)**:
  - Added `UnreachableCodeEliminationPass` (opt-in under `-O` / `optimize=True`, lazy-copy preserving `shared_def_use` cache identity, `optimize=False` default untouched).
  - Added non-fatal 64-byte UTF-8 LogicBlock link-name warnings (`check_link_name_warnings` in `mlog/validator.py`, incl. `radar` turret index `4`).
  - Added CLI `--stats` (SSOT `_classify_ir_raw_fast` variable counts + `-O` savings), `--show-source`, and stdlib-only `--watch` / `--watch-interval` (`math.isfinite`, `st_ino`, `UnicodeDecodeError`, `Ctrl+C`/`rc=130` clean stop). Cross-review findings `#1`–`#5` all resolved & regression-tested.
- **Mindustry `v160.9` Promotion (`runtime/mindustry-v160-9-promotion`)**:
  - Extracted official `mlog/content/data.py` & `src/content/data.py` directly from isolated `Anuken/Mindustry@v160.9` (`160c049424cf6f5e78b7876b3be70c1ae336b544`) via `python3 -m mlog.extract_content` (verified 100% identical content tables, `MINDUSTRY_VERSION = 'v160.9'`).
  - Updated `tests/test_milestone_al_jvm.py` to default to `v160.9` and auto-detect discovered checkout git tags locally; updated `tests/test_content_api.py`.
  - Promoted `.github/workflows/ci.yml` JVM job to `jvm-v160-9`, added `.github/workflows/mindustry-upstream-latest.yml` to track future upstream releases, and recorded the `v160.9` addendum in `docs/adr/0006-mindustry-baseline-policy.md`.
- Protected boundaries preserved: `AGENTS.md` (`0` diff), `../Mindustry` untouched at `v160.7`, `optimize=False` default intact, all commits local-only (not pushed).

## Next

1. On user confirmation: push `main` to `origin` and verify remote GitHub Actions (`6/6` CI including `jvm-v160-9` + non-publishing `publish.yml`).
2. When ready to release `v0.12.0`: bump version (`0.11.0` -> `0.12.0`), update `CHANGELOG.md`, `README.md`, and `docs/RELEASE_NOTES_0.12.0.md`, verify wheel/sdist build, and tag `v0.12.0`.
3. Next engineering wave after `v0.12.0`: Phase 2A.2 (`content_dataflow.py` modularization), Phase 2A.3 (`structurer.py` modularization), Phase 2B (`mypy` package-wide + CI gate), and Phase 2C (`sync_src_mirror.py` + PEP 604).

## Blocked

- none.

## Verification

- `ruff check .`: `All checks passed!` (exit `0`); `isort --check-only .`: `Skipped 12 files` (exit `0`).
- `python3 tools/build_harness.py -o "$TMP" --test`: zero `javac` warnings, sanity test passed (exit `0`).
- `python3 run_tests.py --fast -v` + `tools/verify_ci_fast_hygiene.py`: **`1,605/1,605` passed** (`5/5` mirror parity, `0` skipped, `0` failures, `0` errors, `300.31s`, exit `0`).
- `python3 run_tests.py --jvm`: **`751/751` passed** (`0` skipped, `0` failures, `0` errors, `65.90s`, exit `0`).
- **Combined full suite**: **`2,356/2,356` PASSED** (`0` skips, `0` failures, `0` errors).
