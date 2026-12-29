# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Execute `v0.13.0` Beat 1 (`M1` -> `M3`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed M1 (`8effb14`, Wave 2C — Mirror Sync Automation & PEP 604 Typing Modernization)**:
  - Added [`tools/sync_src_mirror.py`](tools/sync_src_mirror.py) (`--check` and `--write`) and [`tests/test_sync_src_mirror.py`](tests/test_sync_src_mirror.py), wired `python tools/sync_src_mirror.py --check` into `.github/workflows/ci.yml`, removed `UP007`/`UP045` ignores from `pyproject.toml`, and modernized annotations across the repo to PEP 604 (`X | Y`, `X | None`).
- **Completed M2 (`0f566ab`, Wave 2A.2+ — Modularize Remaining High-LOC Modules)**:
  - Split `mlog/content_dataflow.py` (`7,869` -> `614` LOC) into 6 cohesive internal modules (`_content_dataflow_{lattice,expr,project,interproc,walker,mlog}.py`) with 100% top-level import compatibility.
  - Split `mlog/decompiler/structurer.py` (`1,882` -> `272` LOC) into 2 cohesive internal modules (`_structurer_{analysis,regions}.py`) with 100% top-level import compatibility.
  - Synchronized all `src/` mirrors and `src/__init__.py` shim tuples via `tools/sync_src_mirror.py --write`.
- **Completed M3 (Wave 2B — Package-Wide `mypy` Cleanup & CI Typing Gate)**:
  - Resolved all `1,052` static typing errors across `21` files in `mlog/` (`59/59` source files clean) and verified hand-maintained `.pyi` stubs (`mlog/beta/__init__.pyi`, `mlog/decompiler/__init__.pyi`):
    - Added `if TYPE_CHECKING:` attribute/method declarations on `_InterproceduralDataflowMixin`, `_StructurerAnalysisMixin`, and `_StructurerRegionsMixin`.
    - Annotated `ASTValidator.error` and `Compiler.error` (and mixin stubs) with `-> NoReturn`.
    - Replaced aliased `t = type(x); if t is Cls:` checks with direct `if type(x) is Cls:` narrowing across `compiler.py`, `optimizer.py`, `parser.py`, `validator.py`, `emitter.py`, `_compiler_constfold.py`, and `_compiler_intrinsics.py` while preserving exact-type runtime semantics and synthetic AST `AttributeError` fallbacks.
    - Fixed narrowings, overloads, and annotations in `comments.py`, `metadata.py`, `mindustry_validator.py`, `decompiler/{dataflow,dsl_symbols,function_analyzer,function_ir,naming}.py`.
  - Wired mandatory `mypy mlog` check into the `lint` job in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) and added CI policy assertion in [`tests/test_sync_src_mirror.py`](tests/test_sync_src_mirror.py).
  - Synchronized all `src/` mirrors via `python tools/sync_src_mirror.py --write`.

## Next

Proceed to **`v0.13.0` Beat 2 (`M4` -> `M5`)** per `docs/ROADMAP.md`:

1. **M4 (ADR-007 — Hardware-Honest In-Game Typed Arrays & `mlog.beta` Stabilization)**:
   - Author `docs/adr/0007-*.md` (amending ADR-005) and register it in `docs/adr/README.md`.
   - Promote `LocalArray` and `BlockArray` to top-level `mlog`, upgrade `mlog.Array` into a 100% backward-compatible unified factory while keeping `mlog.beta` as an alias.
   - Implement hardware-honest in-game element types (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`) with native `logic_id` encode/decode for `BlockArray` and compile-time rejection of non-storable live references (`Unit`, `Building`, `str`).
   - Regenerate stubs (`python -m mlog.metadata`), sync mirrors (`python tools/sync_src_mirror.py --write`), and verify on real Mindustry `v160.9` JVM.
2. **M5**: Lightweight zero-overhead DSL ergonomics (`IntFlag`, constant `tuple` unrolling/indexing, `abs()` + `math.*` built-ins, `-D KEY=VAL` compile-time flags & `static_assert`).
3. **Beat 3 (`M6` -> `M8`)**: `mlog check`, `mlog run`, and pure-Python `.msch` / Base64 schematic exporter.

## Blocked

- none.

## Verification

- **M1 (`8effb14`, Wave 2C)**: `sync_src_mirror.py --check` (`0`), `ruff check .` (`0`), `isort --check-only .` (`0`), 100% hash parity, `--fast -v` + hygiene (`1,609/1,609`, `0` skips), `--jvm` (`751/751`, `0` skips) -> **`2,360/2,360` PASSED**.
- **M2 (`0f566ab`, Wave 2A.2+)**: `sync_src_mirror.py --check` (`0`, `63` targets + shim), `ruff check .` (`0`), `isort --check-only .` (`0`), 100% hash parity (`40` benchmarks, `48` compiler examples, `24` decompiler outputs), `--fast -v` + hygiene (`1,609/1,609`, `0` skips), `--jvm` (`751/751`, `0` skips) -> **`2,360/2,360` PASSED**.
- **M3 (`Wave 2B`)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`63 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 59 source files`).
  - `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 59 source files`).
  - `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 2 source files`).
  - Byte-identical MLOG/decompiler hash parity: `40/40` benchmarks, `48/48` compiler examples, `24/24` decompiler outputs identical to `v0.12.0` baseline.
  - `python run_tests.py --fast -v` + `verify_ci_fast_hygiene.py`: **`1,609/1,609` passed**, `0` skips (`5/5` mirror parity).
  - `python run_tests.py --jvm`: **`751/751` passed**, `0` skips (Mindustry `v160.9` JVM) -> **`2,360/2,360` PASSED**.
