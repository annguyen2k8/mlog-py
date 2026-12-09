# Task handoff

- **Updated**: 2026-12-09
- **Agent**: Antigravity / Gemini 4 Hydrogen (Medium)
- **Status**: done
- **Goal**: Audit and complete all `.pyi` type stubs across `mlog-py`, synchronize `metadata.py` stub generation, add `mlog/decompiler/__init__.pyi` and `mlog/mlog_registry.pyi`, verify with `mypy`, `stubtest`, Pyright, and full test suite, and commit/push changes.

## Done

- Audited all `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`) and public module exports (`mlog`, `mlog.beta`, `mlog.decompiler`, `mlog.mlog_registry`) using `mypy --no-native-parser`, `stubtest`, and AST inspection.
- Fixed `mlog/metadata.py` (`src/metadata.py` synced) `generate_pyi()`:
  - Changed enum member declarations from `MEMBER: 'EnumName'` to PEP 484 `MEMBER = ...` across all 26 enums (fixing `mypy` zero-member enum errors).
  - Removed trailing non-`@overload` implementation signatures in `decompile`, `_CutsceneCallable` (`active`, `get_hud`, `getHud`), and `_OpCallable` (`__call__`, unary ops, binary ops).
  - Fixed `uradar` default enum casing (`RadarTarget.ENEMY`, `RadarTarget.ANY`, `RadarSort.DISTANCE`).
  - Fixed `BuiltinVarToken` (`@dataclass(frozen=True)` with dunder methods) and `CompileResult` (`@dataclass`, `ir: List[IRNode]`).
  - Added `NamedTuple` default values to `LocateResult`, `OreLocateResult`, and `ColorChannels`.
  - Replaced `Any` with `SourceMap` in `decompile` and `decompile_with_source_map` return types.
  - Fixed `_ControlCallable`, `_DrawCallable`, `_FetchCallable`, `_LookupCallable`, `_QueryCallable` parameter name `type` -> `type_`; fixed `_MessageCallable` `outSuccess` positional-or-keyword; fixed `_OpCallable.log_10` overloads; fixed `_UnitLocateCallable.spawn` keyword-only `enemy`.
  - Added `generate_registry_pyi()` to `mlog/metadata.py` and updated `python -m mlog.metadata` to generate `mlog/mlog_registry.pyi` and `src/mlog_registry.pyi`.
- Fixed `mlog/beta/__init__.pyi` (`src/beta/__init__.pyi` synced):
  - Added missing `CELL_CAPACITY`, `BANK_CAPACITY` on `BlockArray` and `__repr__` on `LocalArray` / `BlockArray`.
  - Added `__class_getitem__` on `Array`, removed invalid non-`@overload` `__new__` implementation, and annotated `__new__` overloads cleanly for `mypy` and `pyright`.
- Created `mlog/decompiler/__init__.pyi` covering all 63 `__all__` exports plus `decompile_program`, `decompile` overloads, and `decompile_with_source_map`.
- Removed duplicate `"beta"` entry in `mlog/__init__.py` `__all__`.
- Updated `pyproject.toml` `[tool.setuptools.package-data]` to `["py.typed", "*.pyi", "*/*.pyi"]` so submodule `.pyi` stubs are packaged in wheels.
- Fixed minor `mypy` errors in `mlog/mlog_registry.py` (`src/mlog_registry.py`) and `mlog/extract_registry.py` (`src/extract_registry.py`).
- Added stub regression tests in `tests/test_imports_and_stub.py` and wheel asset checks in `tests/test_packaging_and_wheel.py`.

## Next

- none

## Blocked

- none

## Verification

- `python -m mlog.metadata`: regenerated `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`.
- `PYTHONPATH=. python -m unittest tests.test_imports_and_stub -v`: 21 tests, OK (including `mypy` type-checking of public stubs).
- `python -m unittest tests.test_packaging_and_wheel -v`: 7 tests, OK (including wheel `.pyi` packaging and Pyright clean-wheel verification).
- `stubtest` on `mlog`, `mlog.beta`, `mlog.decompiler`, `mlog.mlog_registry`: 0 errors for `mlog.beta` and `mlog.decompiler`; `mlog` and `mlog.mlog_registry` match runtime (with DSL `Vars` / callable-instance / compiler-required-arg allowlist).
- Runnable examples (`roundtrip_demo.py`, `roundtrip_verify.py`, `sourcemap_debug.py`, `beta_local_array.py`, `beta_block_array.py`) executed and type-checked with `mypy`: 0 issues.
- `python run_tests.py --all`: Ran 1689 | Passed 1444 | Skipped 243 | Failures 1 | Errors 1 (both pre-existing: `test_p5_remediation.test_crit03_loop_instruction_preservation_base_manager` hardcoded Windows path `D:\Anzuno\...` and `test_decompiler_control_flow_realworld.test_real_files_roundtrip_coverage`; 0 regressions).
