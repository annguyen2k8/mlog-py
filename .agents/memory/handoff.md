# Task handoff

- **Updated**: 2026-12-30
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: in-progress
- **Goal**: Execute `v0.13.0` Beat 2 (`M4` -> `M5`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed Beat 1 (`M1` `8effb14`, `M2` `0f566ab`, `M3` `79401c3`)**: Mirror sync automation, PEP 604 typing, modularization of `content_dataflow` & `structurer`, and package-wide `mypy` CI gate.
- **Completed M4 (ADR-007 — Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization)**:
  - Authored [`docs/adr/0007-hardware-honest-in-game-typed-arrays.md`](docs/adr/0007-hardware-honest-in-game-typed-arrays.md) (amending ADR-005) and registered it in [`docs/adr/README.md`](docs/adr/README.md).
  - Created canonical [`mlog/arrays.py`](mlog/arrays.py) and [`mlog/arrays.pyi`](mlog/arrays.pyi) defining 10 first-class Mindustry element type tokens (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) and the unified `Array`, `LocalArray`, `BlockArray` hierarchy.
  - Promoted `LocalArray`, `BlockArray`, unified `Array`, and all 10 in-game type tokens to top-level `mlog` (`mlog/__init__.py`, `mlog/metadata.py`); preserved `mlog.beta` (`mlog/beta/__init__.py`, `mlog/beta/__init__.pyi`) as an exact compatibility alias (`mlog.beta.Array is mlog.Array`, etc.) and 100% backward compatibility for legacy `from mlog import Array("cell1", N)`.
  - Implemented hardware-honest compiler validation and lowering (`mlog/_compiler_arrays.py`, `mlog/allocator.py`, `mlog/parser.py`, `mlog/compiler.py`, `mlog/_compiler_intrinsics.py`):
    - `LocalArray[T]` natively stores all 15 types with zero runtime overhead and compile-time type validation on element assignments, `default=...`, and `.fill(...)`.
    - `BlockArray[T]` stores `int`, `float`, `bool`, `Color`, and `Any` directly as 64-bit IEEE-754 doubles (`read`/`write`); automatically encodes/decodes `logic_id`-backed content types (`Item`, `Liquid`, `Block`, `UnitType`) via direct `<const_id>` writes for static literals, `sensor __tmp val @id` + `write` for runtime variables, and `read` + `lookup <cat>` on reads; rejects non-`logic_id` content entries (e.g. `blocks.air`) and non-storable types (`Unit`, `Building`, `str`, `StatusEffect`, `Team`, `Weather`) at compile time with actionable `LocalArray` diagnostics.
  - Regenerated stubs (`python -m mlog.metadata`) and synchronized all `src/` mirrors (`python tools/sync_src_mirror.py --write`).
  - Added [`tests/test_typed_arrays.py`](tests/test_typed_arrays.py) and [`tests/test_typed_arrays_jvm.py`](tests/test_typed_arrays_jvm.py) (registered in `run_tests.py` `JVM_TEST_MODULES`) and updated superseded pre-ADR-007 beta expectations in `tests/test_block_array.py` and `tests/test_unified_array.py`.

## Next

Proceed to **M5 (Lightweight Zero-Overhead DSL Ergonomics)** per `docs/ROADMAP.md`:

1. **`IntFlag` (`from enum import IntFlag`)**: compile-time bitmask flags supporting bitwise composition (`|`, `&`, `~`, `^`) and `auto()` powers of two, constant-folded with zero runtime overhead.
2. **Compile-Time Constant `tuple` (`ConstTable`)**: read-only module/local constant tuples (e.g., `ORES = (items.copper, items.lead, items.titanium)`) supporting unrolled `for ore in ORES:` loops and constant-folded indexing `ORES[k]` with zero register initialization cost.
3. **Python Math Built-ins**: lower built-in `abs(x)` and a verified `math.*` subset (`floor`, `ceil`, `sqrt`, `sin`, `cos`, `atan2`, `hypot`, `log`, `log10`) directly to native Mindustry `op` instructions with clearly documented degree/radian conventions.
4. **Compile-Time Flags (`-D KEY=VAL` / `--define`) & `static_assert(cond, msg)`**: inject compile-time constants into constant folding and dead-branch pruning (`if DEBUG: ...` stripped with 0 runtime instructions) plus zero-cost compile-time invariant checks.
5. Regenerate stubs, sync `src/` mirrors, verify 100% (`ruff`, `isort`, `mypy`, `--fast`, `--jvm`), update handoff, commit, and push.

## Blocked

- none.

## Verification

- **M4 (ADR-007)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`65 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 60 source files`).
  - `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 60 source files`).
  - `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0`.
  - `python run_tests.py --fast`: **`1,624/1,624` passed**, `0` skips.
  - `python run_tests.py --jvm`: **`754/754` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,378/2,378` PASSED**.
