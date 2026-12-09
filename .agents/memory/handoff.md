# Task handoff

- **Updated**: 2026-12-09
- **Agent**: Antigravity / Gemini 4 Hydrogen (Medium)
- **Status**: done
- **Goal**: Implement optional content-aware decompiler support (`content_aware=True` / `--content-aware`) resolving unambiguous Mindustry v160.7 tokens to `mlog.content` references while preserving default decompiler output, roundtrip equivalence, and source-map compatibility.

## Done

- **Compiler Category Subcollections (`mlog/parser.py`, synced to `src/parser.py`)**:
  - Extended `resolve_content_attr_chain()` to support `content.blocks.<category>.<member>[.<prop>]` and `content.units.<category>.<member>[.<prop>]` (e.g. `content.blocks.turret.duo`, `content.units.ground.dagger`) so content-aware decompiled code recompiles seamlessly.
- **Content-Aware Token Resolver (`mlog/decompiler/content_resolver.py`, synced to `src/decompiler/content_resolver.py`)**:
  - Added cached token index across `items`, `liquids`, `blocks`, `units`, `status_effects`, `weathers`, and `teams` with strict ambiguity/unknown safety (`len(matches) != 1` returns `None`).
  - Verified canonical `content.*` paths against the live `mlog.content.content` object (`content.items.copper`, `content.units.ground.dagger`, `content.blocks.turret.duo`, etc.).
  - Added per-opcode/per-call `allowed_content_types_for_arg()` and `allowed_content_types_for_call_arg()` plus `is_content_shadowed()` (disables `content_aware` if a program defines a variable/function/parameter named `content`).
- **Decompiler Pipeline & CLI (`mlog/decompiler/`, `src/decompiler/`, `mlog/__init__.py`)**:
  - Integrated `content_aware: bool = False` into `decompile()`, `decompile_with_source_map()`, `FunctionProgram.to_python()`, `FunctionProgram.generate_source_map()`, `StructuredProgram.to_python()`, `StructuredProgram.generate_source_map()`, and `SourceMapEmitter`.
  - Updated `ConstantExpr.to_python()`, `VariableExpr.to_python()`, `CallExpr.to_python()`, and `format_arg()` to resolve unambiguous content tokens only when `content_aware_render_context(True)` is active.
  - Added `--content-aware` flag to `mlog decompile` CLI.
- **Type Stubs (`mlog/metadata.py`, `src/metadata.py`, `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`, regenerated `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`)**:
  - Added `content_aware: bool = False` to `decompile` overloads and `decompile_with_source_map`.
- **Tests, Examples & Docs**:
  - Added `tests/test_content_aware_decompiler.py` (7 tests covering all categories, unknown/quoted tokens, mismatched/ambiguous tokens, shadowed `content` variable, source maps + debug mode, expression/f-string roundtrip, and `mypy`/`pyright` checks).
  - Added `examples/decompiler/content_aware_decompile.py` and updated `README.md` and `examples/README.md`.

## Next

- none

## Blocked

- none

## Verification

- `python -m mlog.metadata`: regenerated `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`.
- `PYTHONPATH=. python examples/decompiler/content_aware_decompile.py` and `python -m mypy --no-native-parser --follow-imports=silent examples/decompiler/content_aware_decompile.py`: exited 0, semantic roundtrip verified, 0 mypy issues.
- `python -m unittest tests.test_content_aware_decompiler tests.test_content_dsl_integration tests.test_decompiler_temporaries tests.test_imports_and_stub tests.test_packaging_and_wheel -v`: **69 tests, OK** (including `mypy` and `pyright` type checks and clean-wheel Pyright verification).
