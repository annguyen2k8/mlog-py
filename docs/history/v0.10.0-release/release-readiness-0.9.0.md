# Release Readiness Assessment (`mlog-py` v0.9.0)

**Assessment Date**: 2026-12-10
**Target Version**: `0.9.0` (from [`pyproject.toml`](../../../pyproject.toml), unchanged)
**Verdict**: **Ready with limitations**

`mlog-py` is ready for release as `0.9.0` with clearly documented limitations. All public APIs, generated `.pyi` stubs, PEP 561 `py.typed` metadata, clean-wheel installation outside the repository, CLI entrypoints (`mlog`, `mlog-py`, `python -m mlog`), examples, and static content analysis/verification suites pass without regressions. The limitations below are non-blocking and either stem from unverified interpreter/tool matrices in this local environment or pre-existing compiler/decompiler baseline items.

---

## 1. Public API Inventory & Stability Classification

### Stable Public APIs

- **Root Package (`mlog/__init__.py`, 150 symbols in `mlog.__all__`)**:
  - Core Compiler & Decompiler: `compile_py`, `CompileResult`, `decompile`, `decompile_with_source_map`, `main`, `__version__`.
  - DSL Intrinsics & Namespaces: `sensor`, `control`, `ucontrol`, `ulocate`, `draw`, `drawflush`, `print`, `printchar`, `printflush`, `format`, `read`, `write`, `getlink`, `radar`, `uradar`, `lookup`, `op`, `min`, `max`, `select`, `packcolor`, `unpackcolor`, `set`, `setrate`, `jump`, `wait`, `stop`, `end`, `ubind`, `noop`, `raw`, `null`, `Vars`, `BuiltinVarToken`, `ColorChannels`, `LocateResult`, `OreLocateResult`, `Array` (legacy hardware array), `IntEnum`, plus all 25 World Processor privileged intrinsics (`query`, `getblock`, `setblock`, `spawn`, `bullet`, `status`, `explosion`, `setrule`, `getflag`, `setflag`, `setprop`, `fetch`, `sync`, `weathersense`, `weatherset`, `spawnwave`, `effect`, `message`, `cutscene`, `playsound`, `playmusic`, `makemarker`, `setmarker`, `localeprint`, `clientdata`) and 25 registry enums (`Items`, `Liquids`, `Units`, `Teams`, `StatusEffects`, `Weathers`, `SensorProperty`, `ControlProperty`, `UnitControl`, `DrawType`, `LogicOp`, `Condition`, `RadarTarget`, `RadarSort`, `LookupType`, `Align`, `TileLayer`, `QueryShape`, `QueryType`, `FetchType`, `LogicRules`, `Fx`, `MessageType`, `CutsceneAction`, `MarkerType`, `MarkerControl`).
  - Content & Analysis Entry Points (re-exported at root and defined in submodules): `content`, `analyze_content`, `analyze_project`, `validate_content`, `validate_project`, `build_call_graph`, `build_project_call_graph`, `explain_inference`, `explain_diagnostic`, `build_analysis_trace`, `AnalysisOptions`, `AnalysisCache`, `CacheOptions`, `CacheStats`, `AnalysisTrace`, `ContentDependency`, `ContentDependencyReport`, `ContentDiagnostic`, `ContentInferenceRecord`, `ContentReferenceLocation`, `ContentValidationReport`, `DiagnosticExplanation`, `DiagnosticSeverity`, `ExplanationStep`, `InferenceExplanation`, `InferenceStatus`, `InterproceduralStats`, `ProjectContentDependency`, `ProjectContentReport`, `ProjectDependencyGraph`, `ProjectValidationReport`, `ProvenanceKind`, `SkippedFile`, `UnknownContentReference`.
- **Static Content Discovery (`mlog.content`, 54 symbols in `__all__`)**:
  - `MINDUSTRY_VERSION`, `version`, `content` (`ContentDatabase`), `ContentType`, `BlockCategory`, `UnitCategory`, `ItemStack`, `ContentDef`, `ItemDef`, `LiquidDef`, `BlockDef`, `UnitDef`, `StatusEffectDef`, `SectorDef`, `PlanetDef`, `WeatherDef`, `TeamDef`, `UnitCommandDef`, `UnitStanceDef`, `UnknownContentError`, `ContentCollection`, `BlockCollection`, `UnitCollection`, `normalize_content_attr`, collection namespaces (`items`, `liquids`, `blocks`, `units`, `status_effects`, `sectors`, `planets`, `weathers`, `teams`, `unit_commands`, `unit_stances`), and relationship/lookup helpers (`collection`, `all`, `get`, `require`, `by_token`, `by_logic_id`, `search`, `blocks_using_item`, `requirements_for`, `status_for_liquid`, `liquids_causing_status`, `status_for_weather`, `status_opposites`, `status_affinities`, `sectors_on_planet`, `planet_of_sector`, `tech_parent`, `tech_children`).
- **Decompiler Package (`mlog.decompiler`)**:
  - `decompile`, `decompile_with_source_map`, `decompile_program`, `SourceMap`, `MlogSourceLocation`, `SourceMapping`, `DecompileError`, `CFGError`, `MlogParseError`, IR/CFG types in `mlog.decompiler.__all__`.

### Experimental / Opt-In APIs

- **`mlog.beta`** (`Array`, `LocalArray`, `BlockArray`): explicitly namespaced under `beta`; interface may evolve as register-array ergonomics mature (documented in `examples/README.md` and ADR-005).
- **Opt-In Static Analysis Modes** (all default to `False` / off):
  - `dataflow=True` / `--dataflow`: flow-sensitive content inference.
  - `interprocedural=True` / `--interprocedural`: intra-module and project-wide cross-module interprocedural summary & call-graph analysis.
  - `options=AnalysisOptions(explain=True)` / `--explain` / `include_explanations=True`: causal provenance DAG chains.
  - `cache=AnalysisCache(...)` / `CacheOptions(persist=True, backend="sqlite")` / `--cache-backend sqlite`: opt-in persistent SQLite WAL cache backend (default persistent backend is `"json"`, default `cache=None`).
  - `decompile(..., content_aware=True)` / `mlog decompile --content-aware`: opt-in resolution of unambiguous `@` tokens to `mlog.content` paths.

### Internal / Compatibility-Only Symbols (Do Not Treat as Stability Guarantees)

- `_ControlCallable`, `_CutsceneCallable`, `_DrawCallable`, `_FetchCallable`, `_LookupCallable`, `_MarkerCallable`, `_MessageCallable`, `_MusicCallable`, `_OpCallable`, `_QueryCallable`, `_SoundCallable`, `_StatusCallable`, `_UnitControlCallable`, `_UnitLocateCallable` in `MLOG_EXPORTS` / `mlog.__all__`: internal typing protocol classes for namespace callables in `mlog/__init__.pyi`.
- `mlog.content_dataflow` lattice internals (`_BottomVal`, `_UnknownVal`, `_ParamVal`, `_ContentVal`, `_AmbiguousVal`, `_ScalarVal`, `_SequenceVal`, `_DictVal`, `_SummaryBranchVal`, `UNKNOWN_VAL`, `AbstractVal`, `join_values`, `join_envs`, `eval_python_expr`, `resolve_project_modules`, `compute_project_dependency_fingerprints`).
- `src` / `src.*` package shim: deprecated backward-compatibility alias forwarding to `mlog.*` (excluded from distribution wheel).

---

## 2. Changes Made During This Audit

1. **Python 3.9+ AST Compatibility (`mlog/parser.py`, `mlog/content_dataflow.py`, `mlog/content_validator.py`, synced to `src/`)**:
   - Guarded `ast.Match`, `ast.MatchAs`, `ast.MatchStar`, `ast.MatchMapping`, `ast.MatchSequence`, `ast.MatchOr`, `ast.MatchClass`, `ast.match_case`, and `ast.TryStar` against missing attributes on Python 3.9/3.10 so `import mlog`, `compile_py`, `analyze_content(..., dataflow=True)`, `analyze_project(..., interprocedural=True)`, and `validate_content` do not raise `AttributeError` when `ast.Match` or `ast.TryStar` are absent.
2. **`src/` Backward-Compatibility Shim Sync (`src/__init__.py`, `src/mlog.py`)**:
   - Added `content_cache`, `content_dataflow`, `content_explain`, `content_validator`, and `decompiler.content_resolver` to `src/__init__.py` module forwarding so `src.*` preserves object identity with `mlog.*`.
   - Synced `src/mlog.py` with `mlog/__init__.py` so `python -m src.mlog` supports `analyze` and `validate`.
3. **CLI Help & `--explain` Propagation (`mlog/__init__.py`, synced to `src/mlog.py`)**:
   - Updated subparser metavar/help from `{compile, decompile}` to `{compile, decompile, analyze, validate}`.
   - Passed `options=AnalysisOptions(dataflow=use_dataflow, explain=use_explain, interprocedural=use_interproc)` in `_cli_analyze` and `_cli_validate` so `--explain` propagates into cache/scope keys.
4. **Documentation Consistency (`docs/decompiler.md`, `README.md`)**:
   - Removed non-existent `--simplify-expressions` CLI flag and `recover_expressions=True` keyword argument from `docs/decompiler.md`, replacing with accurate `content_aware=True` usage.
   - Documented `--content-aware`, `analyze`/`validate` defaults (`dataflow=False`, `interprocedural=False`, `explain=False`, `cache=None`), diagnostic codes (`MLOG-C001`..`MLOG-C025` and severities), SCC/branch widening bounds (`_MAX_SCC_ITERATIONS = 8`, `>16` options), conservatively unresolved constructs, and CLI exit codes (`0`, `1`, `2`, `130`) in `README.md`.
5. **Public API Contract Test Suite (`tests/test_public_api_contracts.py`)**:
   - Added 14 long-lived contract tests covering `__all__` exports, `pyproject.toml` version parity, `src` shim identity, defaults/signatures, opt-in flags, `None` vs `UnknownContentError` vs `InferenceStatus` (`RESOLVED`/`AMBIGUOUS`/`UNRESOLVED`), diagnostic/explanation JSON & Markdown schemas, CLI exit codes/formats, Python 3.9+ AST attribute guards, and `mypy` public API coverage.

---

## 3. Compatibility Risks & Acceptable Release Limits

- **Multi-version Python matrix**: `pyproject.toml` declares `requires-python = ">=3.9"` (3.9–3.14). Static AST checks confirm no unguarded Python 3.10+ AST attributes remain in `mlog/` and no un-guarded PEP 604 `X | Y` annotations exist without `from __future__ import annotations`, and PEP 585 (`list[...]`, `set[...]`) is valid on 3.9+. Actual execution on CPython 3.9–3.13 could not be run locally (environment has Python 3.14.10 only).
- **Finite-height widening & conservative unresolved boundaries**:
  - `_MAX_SCC_ITERATIONS = 8` caps cyclic SCC iteration; non-convergent SCCs widen return values and parameter sinks to `UNKNOWN_VAL`.
  - `join_values()` widens `_SummaryBranchVal` to `UNKNOWN_VAL` above `16` distinct options.
  - Dynamic constructs (`sys.path` mutations, `importlib.import_module()`, `__import__()`, wildcard imports without static `__all__`, `if TYPE_CHECKING:`, closures, `*args`/`**kwargs`, unevaluated arithmetic in `eval_python_expr`, and cross-file imports in standalone `analyze_content()`) stay conservatively unresolved.
- **Filesystem cache locking**: Network mounts without reliable `flock`/`-shm` degrade to atomic `os.replace` + SHA-256 verification (`locking_supported = False`); `backend="json"` is recommended over `sqlite` on network filesystems.

---

## 4. Blocking vs. Non-Blocking Issues

- **Blocking**: None remaining after this milestone's fixes.
- **Non-Blocking**:
  1. **4 pre-existing unrelated baseline test failures** in `run_tests.py --all` (unchanged from commit `1290051`):
     - `tests/test_p5_remediation.py:98` (hardcoded Windows path `D:\Anzuno\...`).
     - `tests/test_decompiler_control_flow_realworld.py:182` (`[UNSTRUCTURED REGION]` check on a real-world minesweeper fixture).
     - `tests/test_decompiler_examples.py:75` and `:115` (`content_aware_decompile.py` is a standalone demo runner rather than a companion `.mlog` decompile output).
  2. **Internal `.py` `mypy` errors when invoked without `--follow-imports=silent`**: Public `.pyi` stubs and all `mlog/content/` + `mlog/content_*.py` modules are `mypy`-clean (`Success: no issues found in 11 source files`), whereas older internal compiler/parser/decompiler `.py` modules report 90 errors in 7 files if `mypy` traverses internal package `.py` sources without `--follow-imports=silent`.
  3. **Private typing class names in `MLOG_EXPORTS`**: `_ControlCallable`..`_MessageCallable` are included in `mlog.__all__` for stub/runtime consistency; retained for backward compatibility.

---

## 5. Verification Summary & Unverified Items

### Verified in This Environment (Post-Final-Edit)

| Check | Command | Result |
| --- | --- | --- |
| Stub generation & `mlog/`/`src/` sync | `python3 -m mlog.metadata` + byte-equality check across 13 synced file pairs | **Pass** (`STUB_AND_SRC_SYNC_OK`) |
| Public API & content mypy check | `python3 -m mypy --no-native-parser --explicit-package-bases --follow-imports=silent mlog/__init__.py mlog/content/ mlog/content_analyzer.py mlog/content_cache.py mlog/content_dataflow.py mlog/content_explain.py mlog/content_validator.py tests/test_public_api_contracts.py` | **Pass** (`Success: no issues found in 11 source files`) |
| Public API contracts + content + stub + packaging suites | `python3 -m unittest tests.test_public_api_contracts ...` (18 modules) | **Pass** (`176/176 OK`, `142.42s`) |
| Full test suite | `python3 run_tests.py --all` | `Ran: 1833 \| Passed: 1586 \| Skipped: 243 \| Failures: 2 \| Errors: 2` (`132.04s`; 0 new failures, exact 4 pre-existing baseline failures) |
| Wheel build & clean-venv install outside repo | `pip wheel . --no-build-isolation --no-deps` -> `mlog_py-0.9.0-py3-none-any.whl` (`407092` bytes, `py.typed` + 5 `.pyi` stubs, 0 `src/` entries) + clean-venv import, CLI (`compile`/`decompile`/`analyze`/`validate`), and 6 representative examples | **Pass** (`CLEAN_WHEEL_EXAMPLES_AND_CLI_OK`) |
| Standalone examples | All 13 standalone scripts across `examples/`, `examples/compiler/roundtrip_demo.py`, `examples/decompiler/{roundtrip_verify,sourcemap_debug,content_aware_decompile}.py` | **Pass** (`13/13 exit 0`) |

### Unverified Due to Missing Tooling or Environment

- Live execution on **Python 3.9, 3.10, 3.11, 3.12, 3.13** (only Python `3.14.10` is installed locally; verified via static AST compatibility guards and CI matrix).
- **`pyright` CLI**, **`hypothesis`**, **`twine check --strict`**, and **`check-wheel-contents`** (not installed in this Termux environment; `test_pyright_clean_wheel_typing_verification` skipped with reason).
- **Mindustry JVM runtime tests**: `243` tests skipped in `run_tests.py --all` because the full Mindustry runtime assets/engine fixtures are not configured in this environment.
