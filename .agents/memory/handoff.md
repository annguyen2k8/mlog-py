# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini
- **Status**: done
- **Goal**: Conduct a comprehensive Public API Contract, Typing/Stub, Packaging/Compatibility, Documentation Consistency, and Release Readiness Audit for `mlog-py` v0.9.0, fix discovered issues with regression tests, and prepare `origin/main` for release.

## Repository State & API Decisions

- **Public API Inventory & Boundaries**:
  - Root `mlog` exports `150` symbols via `MLOG_EXPORTS`: compiler/decompiler entry points (`compile_py`, `CompileResult`, `decompile`, `decompile_with_source_map`, `main`, `__version__`), DSL intrinsics & 25 registry enums, `Vars`/`BuiltinVarToken`/`ColorChannels`/`LocateResult`/`OreLocateResult`, legacy `Array`, `beta`, `content`, and all content analysis, validation, explainability, call-graph, and cache APIs.
  - `mlog.content` exports `54` typed Core Database symbols (`MINDUSTRY_VERSION`, `content`, collections, models, relationship helpers).
  - `mlog.beta` (`Array`, `LocalArray`, `BlockArray`) remains documented as beta; `dataflow=True`, `interprocedural=True`, `explain=True`, `cache=AnalysisCache(...)`, `backend="sqlite"`, and `decompile(..., content_aware=True)` remain strictly opt-in with unchanged defaults (`dataflow=False`, `interprocedural=False`, `explain=False`, `cache=None`, `content_aware=False`).
  - `_ControlCallable`..`_MessageCallable` remain in `MLOG_EXPORTS` for stub/runtime typing compatibility; `content_dataflow` lattice internals (`_BottomVal`, `_UnknownVal`, etc.) remain internal to `mlog.content_dataflow` and are not re-exported at root.
- **Release Readiness Report**: [`docs/release-readiness-0.9.0.md`](../../docs/release-readiness-0.9.0.md) — Verdict: **Ready with limitations**.

## Fixes Applied & Synced (`mlog/` + `src/` + `docs/` + `tests/`)

1. **Python 3.9+ AST Compatibility (`mlog/parser.py`, `mlog/content_dataflow.py`, `mlog/content_validator.py`, synced `src/`)**:
   - Guarded `ast.Match`, `ast.MatchAs`, `ast.MatchStar`, `ast.MatchMapping`, `ast.MatchSequence`, `ast.MatchOr`, `ast.MatchClass`, `ast.match_case`, and `ast.TryStar` against missing attributes in Python 3.9/3.10 so `import mlog`, `compile_py`, `analyze_*`, and `validate_*` work without `AttributeError` across `requires-python = ">=3.9"`.
2. **`src/` Backward-Compatibility Shim (`src/__init__.py`, `src/mlog.py`)**:
   - Added `content_cache`, `content_dataflow`, `content_explain`, `content_validator`, and `decompiler.content_resolver` to `src/__init__.py` module forwarding to guarantee object/exception identity with `mlog.*`.
   - Synced `src/mlog.py` with `mlog/__init__.py` so `python -m src.mlog` matches `python -m mlog`.
3. **CLI Help & `--explain` Option Propagation (`mlog/__init__.py`, synced `src/mlog.py`)**:
   - Updated subparsers metavar/help to `{compile, decompile, analyze, validate}`.
   - Passed `AnalysisOptions(dataflow=use_dataflow, explain=use_explain, interprocedural=use_interproc)` from `_cli_analyze` and `_cli_validate` so `--explain` propagates into cache/scope keys.
4. **Documentation Consistency (`docs/decompiler.md`, `README.md`)**:
   - Removed non-existent `--simplify-expressions` CLI flag and `decompile(..., recover_expressions=True)` from `docs/decompiler.md`; updated to `content_aware=True`.
   - Documented `--content-aware`, `analyze`/`validate` defaults, diagnostic codes (`MLOG-C001`..`MLOG-C025`) & severities, widening/recursion limits (`_MAX_SCC_ITERATIONS = 8`, `>16` options), unresolved constructs, and CLI exit codes (`0`, `1`, `2`, `130`) in `README.md`.
5. **API Contract Tests (`tests/test_public_api_contracts.py`)**:
   - Added 14 contract tests covering `__all__` exports, version parity with `pyproject.toml`, `src` shim identity, defaults/signatures, opt-in flags, `None` vs `UnknownContentError` vs `InferenceStatus`, validation/explanation schemas, CLI exit codes/formats, Python 3.9+ AST attribute guards, and `mypy` public API coverage.

## Compatibility Findings & Remaining Items

- Wheel (`mlog_py-0.9.0-py3-none-any.whl`, `407092` bytes) cleanly excludes `src/`, `tests/`, `tools/`, `examples/`, and includes `mlog/py.typed` and all 5 `.pyi` stubs (`mlog/__init__.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`, `mlog/mlog_registry.pyi`).
- Non-blocking baseline items retained: 4 pre-existing unrelated test failures (`test_p5_remediation.py:98`, `test_decompiler_control_flow_realworld.py:182`, and 2 `content_aware_decompile.py` checks in `test_decompiler_examples.py:75,115`), internal `.py` mypy errors when run without `--follow-imports=silent`, and `243` JVM tests skipped without full Mindustry runtime assets.
- Unverified locally due to missing tools/interpreters: Python 3.9–3.13 live execution, `pyright` CLI, `hypothesis`, `twine check --strict`, and `check-wheel-contents`.

## Next

- none

## Blocked

- none

## Verification

- `python3 -m mlog.metadata` + byte-equality check across 13 `mlog/`/`src/`/stub pairs -> **Pass** (`STUB_AND_SRC_SYNC_OK`).
- `python3 -m mypy --no-native-parser --explicit-package-bases --follow-imports=silent mlog/__init__.py mlog/content/ mlog/content_analyzer.py mlog/content_cache.py mlog/content_dataflow.py mlog/content_explain.py mlog/content_validator.py tests/test_public_api_contracts.py` -> **Pass** (`Success: no issues found in 11 source files`).
- Targeted 18 contract, stub, packaging, example, and static content analysis suites (`python3 -m unittest ...`) -> **176/176 OK (`142.422s`)**.
- All 13 standalone example scripts (`examples/*.py`, `examples/compiler/roundtrip_demo.py`, `examples/decompiler/{roundtrip_verify,sourcemap_debug,content_aware_decompile}.py`) -> **13/13 exit 0**.
- Clean wheel build + isolated venv install outside repository + import, CLI (`compile`/`decompile`/`analyze`/`validate`), and 6 representative examples -> **Pass** (`CLEAN_WHEEL_EXAMPLES_AND_CLI_OK`).
- `python3 run_tests.py --all` -> **`Ran: 1833 | Passed: 1586 | Skipped: 243 | Failures: 2 | Errors: 2`** (`132.04s`; 0 regressions, exact 4 pre-existing baseline failures).
