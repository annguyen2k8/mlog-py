# Task handoff

- **Updated**: 2026-12-30
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: in-progress
- **Goal**: Execute `v0.13.0` Beat 3 (`M6` -> `M8`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed Beat 1 (`M1` `8effb14`, `M2` `0f566ab`, `M3` `79401c3`)** and **Beat 2 (`M4` `31560da`, `M5` `8ddf11b`)**.
- **Completed M6 (Unified `mlog check` Command)**:
  - Added [`mlog/checker.py`](mlog/checker.py) providing `check_source()`, `check_project()`, `CheckOptions`, `CheckDiagnostic`, `FileBudgetStats`, `CheckCacheStats`, `CheckReport`, and `clear_check_cache()` (re-exported in [`mlog/__init__.py`](mlog/__init__.py) and [`mlog/metadata.py`](mlog/metadata.py) with regenerated `.pyi` stubs and synced `src/` mirrors).
  - Wired `mlog check <target>` CLI subcommand combining Python DSL compilation validation (`MLOG-E001`), `.mlog` syntax validation (`MLOG-E002`), static Mindustry content validation (`validate_content` / `validate_project` `MLOG-C*`), and Mindustry processor resource budgets (`MLOG-B001` `1,000` instructions, `MLOG-B002` `500` jumps, `MLOG-B003` `64-byte` UTF-8 link names).
  - Added opt-in `enforce_limits: bool = True` to `Emitter.pass2_emit()` / `Emitter.emit()` in [`mlog/emitter.py`](mlog/emitter.py) so `mlog check` reports exact budget counts even when a program exceeds processor limits.
  - Added `--strict`, persistent `--cache` (`check_compile_cache.json` + `AnalysisCache`), `--format text|json|sarif` (SARIF 2.1.0 schema/version/rules/invocations/results), `-O`, `-D`/`--define`, `--dataflow`, `--interprocedural`, and custom threshold overrides with documented exit codes (`0` pass, `1` invocation/IO error, `2` check failure).
  - Added [`tests/test_m6_check_cli.py`](tests/test_m6_check_cli.py) (`12` tests) and updated [`tests/test_public_api_contracts.py`](tests/test_public_api_contracts.py).

## Next

Proceed sequentially through remaining **`v0.13.0` Beat 3 (`M7` -> `M8`)** milestones:

1. **M7 (`mlog run` — Real JVM Execution & Debug CLI)**: add `mlog run <file.py|file.mlog>` powered by `tools/harness` + `mindustry_discovery.py` with `--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer`/`draw` command output, `--format json`, and actionable setup instructions when Java or Mindustry artifacts are missing.
2. **M8 (Pure-Python `.msch` & Base64 Schematic Exporter)**: add stdlib-only `mlog/schematic.py` (`zlib`, `struct`, `base64`) with `SchematicBuilder`, `mlog schematic` / `mlog compile --msch`, verified against real Mindustry `Schematics.read()` in the `v160.9` JVM harness.

## Blocked

- none.

## Verification

- **M6 (Unified `mlog check` Command)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`66 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 61 source files`).
  - `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 61 source files`).
  - `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 2 source files`).
  - `python run_tests.py --fast`: **`1,653/1,653` passed**, `0` skips.
  - `python run_tests.py --jvm`: **`758/758` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,411/2,411` PASSED**.
