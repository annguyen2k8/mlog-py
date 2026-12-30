# Task handoff

- **Updated**: 2026-12-30
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: in-progress
- **Goal**: Execute `v0.13.0` Beat 3 (`M6` -> `M8`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed Beat 1 (`M1` `8effb14`, `M2` `0f566ab`, `M3` `79401c3`)** and **Beat 2 (`M4` `31560da`, `M5` `8ddf11b`)**.
- **Completed M6 (`9b6f286`)**: Unified `mlog check` command with processor budgets, persistent cache, `--strict`, and `text`/`json`/`sarif` (SARIF 2.1.0) outputs.
- **Completed M7 (`mlog run` — Real JVM Execution & Debug CLI)**:
  - Extended [`tools/harness/MindustryHarness.java`](tools/harness/MindustryHarness.java) (backward-compatible `RUN_EX` daemon command, `--ticks`/`--ipt` CLI flags, and `mindustry.gen.DisplayCmd`-backed decoded `DRAW_BUFFER_CMD:` / `DISPLAY_DRAW_CMD:` output) and rebuilt `build/` (`python tools/build_harness.py --test`).
  - Added `("mindustry", "gen", "DisplayCmd.class")` to `_CORE_REQUIRED_CLASSES` in [`mlog/mindustry_discovery.py`](mlog/mindustry_discovery.py) and added `run_with_mindustry_ex()` plus `draw_buffer_commands` / `display_draw_commands` fields on `RunResult` in [`mlog/mindustry_validator.py`](mlog/mindustry_validator.py).
  - Added [`mlog/runner.py`](mlog/runner.py) providing `run_source()`, `run_file()`, `RunOptions`, `WatchEvent`, `ExecutionReport`, and `format_jvm_setup_instructions()`, re-exported in [`mlog/__init__.py`](mlog/__init__.py) and [`mlog/metadata.py`](mlog/metadata.py) with regenerated `.pyi` stubs and synced `src/` mirrors.
  - Wired `mlog run <file.py|file.mlog>` CLI subcommand supporting `--ticks`, `--max-steps`, `--ipt`, `--processor`, `--watch-vars`, `--dump-vars`, `--all-vars`, `--trace`, `--format text|json`, `-O`, `-D`/`--define`, and actionable setup guidance when Java or Mindustry artifacts are missing.
  - Added [`tests/test_m7_run_cli.py`](tests/test_m7_run_cli.py) (`5` pure-Python tests) and [`tests/test_m7_run_cli_jvm.py`](tests/test_m7_run_cli_jvm.py) (`5` real JVM tests, registered in `run_tests.py` `JVM_TEST_MODULES`).

## Next

Proceed to the final **`v0.13.0` Beat 3** milestone:

1. **M8 (Pure-Python `.msch` & Base64 Schematic Exporter)**: add stdlib-only `mlog/schematic.py` (`zlib`, `struct`, `base64`) with `SchematicBuilder`, `mlog schematic` / `mlog compile --msch`, verified against real Mindustry `Schematics.read()` in the `v160.9` JVM harness.

## Blocked

- none.

## Verification

- **M6 (`9b6f286`)**: mirror OK (`66`), `ruff`/`isort`/`mypy` (61 files + 2 stubs) exit `0`, `--fast` `1,653/1,653`, `--jvm` `758/758` (`2,411/2,411` PASSED).
- **M7 (`mlog run` — Real JVM Execution & Debug CLI)**:
  - `python tools/build_harness.py --test`: exit `0` (`Sanity test passed! Assembled 3 instructions cleanly.`).
  - `python tools/sync_src_mirror.py --check`: exit `0` (`67 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 62 source files`).
  - `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 62 source files`).
  - `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 2 source files`).
  - `python run_tests.py --fast`: **`1,658/1,658` passed**, `0` skips.
  - `python run_tests.py --jvm`: **`763/763` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,421/2,421` PASSED**.
