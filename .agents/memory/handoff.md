# Task handoff

- **Updated**: 2026-12-30
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Execute `v0.13.0` Beat 2 (`M4` -> `M5`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed Beat 1 (`M1` `8effb14`, `M2` `0f566ab`, `M3` `79401c3`)**: Mirror sync automation, PEP 604 typing, modularization of `content_dataflow` & `structurer`, and package-wide `mypy` CI gate.
- **Completed M4 (`31560da`, ADR-007 — Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization)**:
  - Authored [`docs/adr/0007-hardware-honest-in-game-typed-arrays.md`](docs/adr/0007-hardware-honest-in-game-typed-arrays.md) (amending ADR-005) and registered it in [`docs/adr/README.md`](docs/adr/README.md).
  - Promoted `LocalArray`, `BlockArray`, unified `Array`, and 10 first-class Mindustry element type tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) to top-level `mlog` via [`mlog/arrays.py`](mlog/arrays.py) / [`mlog/arrays.pyi`](mlog/arrays.pyi) while preserving `mlog.beta` as an exact compatibility alias.
  - Implemented hardware-honest `LocalArray` (all 15 types, compile-time type checks on assignment/`default`/`.fill`) and `BlockArray` (direct IEEE-754 double storage for `int`/`float`/`bool`/`Color`/`Any`, native 0-based `logic_id` encode/decode for `Item`/`Liquid`/`Block`/`UnitType`, compile-time rejection of non-`logic_id` entries and live references/strings).
  - Verified on pure-Python (`1,624/1,624`) and real Mindustry `v160.9` JVM (`754/754`) -> `2,378/2,378` passed, `0` skips.
- **Completed M5 (Lightweight Zero-Overhead DSL Ergonomics)**:
  - **`IntFlag` (`from enum import IntFlag, auto`)**: extended [`mlog/constants.py`](mlog/constants.py), [`mlog/parser.py`](mlog/parser.py), and [`mlog/_compiler_constfold.py`](mlog/_compiler_constfold.py) to support `IntFlag` / `enum.IntFlag` with powers-of-two `auto()` and zero-overhead compile-time bitwise composition (`|`, `&`, `~`, `^`) while preserving native `op not` lowering for plain integer `~x`.
  - **Compile-Time Constant `tuple` (`ConstTable`)**: added module/local read-only constant tuples in [`mlog/compiler.py`](mlog/compiler.py), [`mlog/parser.py`](mlog/parser.py), [`mlog/_compiler_intrinsics.py`](mlog/_compiler_intrinsics.py), and [`mlog/_compiler_arrays.py`](mlog/_compiler_arrays.py) supporting `len(T)`, negative/positive constant indexing `T[k]`, zero-register-init unrolled `for x in T:` (and inline `for x in (...):`) loops with full `break`/`continue`/`else` support, and seamless integration with typed `LocalArray`/`BlockArray` static `logic_id` lowering.
  - **Python Math Built-ins**: added built-in `abs(x)` and verified `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log` 1/2-arg, `log10`, plus `pi`/`e`/`tau`) lowering directly to native Mindustry `op` instructions (`op abs`, `op floor`, `op ceil`, `op sqrt`, `op sin`, `op cos`, `op angle` with `(y, x)` -> `(dx, dy)` swap, `op len`, `op log`/`op logn`, `op log10`) with Mindustry native degree trig conventions documented clearly.
  - **Compile-Time Flags (`-D KEY=VAL` / `--define`) & `static_assert(cond[, msg])`**: added `defines` parameter to `compile_py()` / `Compiler`, `-D`/`--define` CLI flags in [`mlog/__init__.py`](mlog/__init__.py), `parse_define_arg` / `validate_defines` in `mlog/constants.py`, top-level default override & dead-branch pruning (`if DEBUG:` stripped with 0 instructions), and zero-cost `static_assert(cond[, msg])` with compile-time expression reduction (`len`, array attrs, constant tuples, `content` properties, enums, defines).
  - Regenerated stubs (`python -m mlog.metadata`), synchronized all `src/` mirrors (`python tools/sync_src_mirror.py --write`), and added [`tests/test_m5_dsl_ergonomics.py`](tests/test_m5_dsl_ergonomics.py) and [`tests/test_m5_dsl_ergonomics_jvm.py`](tests/test_m5_dsl_ergonomics_jvm.py) (registered in `run_tests.py` `JVM_TEST_MODULES`).

## Next

Proceed to **`v0.13.0` Beat 3 (`M6` -> `M8`)** per `docs/ROADMAP.md`:

1. **M6 (Unified `mlog check` Command)**: combine compilation validation, `validate_content` / `validate_project`, and Mindustry processor resource budgets (`1,000` instructions, `500` jumps, `64-byte` UTF-8 link names) with `--strict`, `--cache`, and `--format text|json|sarif` (SARIF 2.1.0).
2. **M7 (`mlog run` — Real JVM Execution & Debug CLI)**: add `mlog run <file.py|file.mlog>` powered by `tools/harness` + `mindustry_discovery.py` with `--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, `textBuffer`/`draw` output, and `--format json`.
3. **M8 (Pure-Python `.msch` & Base64 Schematic Exporter)**: add stdlib-only `mlog/schematic.py` (`zlib`, `struct`, `base64`) with `SchematicBuilder`, `mlog schematic` / `mlog compile --msch`, verified against real Mindustry `Schematics.read()` in the `v160.9` JVM harness.

## Blocked

- none.

## Verification

- **M4 (`31560da`, ADR-007)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`65 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`; `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog` & `3.11` & stubs: exit `0` (`60` source files + `2` stubs).
  - `python run_tests.py --fast`: **`1,624/1,624` passed**, `0` skips.
  - `python run_tests.py --jvm`: **`754/754` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,378/2,378` PASSED**.
- **M5 (Lightweight Zero-Overhead DSL Ergonomics)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`65 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 60 source files`).
  - `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 60 source files`).
  - `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 2 source files`).
  - `python run_tests.py --fast`: **`1,641/1,641` passed**, `0` skips.
  - `python run_tests.py --jvm`: **`758/758` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,399/2,399` PASSED**.
