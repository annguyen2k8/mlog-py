# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini 4 Hydrogen (High)
- **Status**: done
- **Goal**: Extend interprocedural dataflow analysis (`interprocedural=True` / `--interprocedural`) from intra-module to **cross-module interprocedural analysis** across Python files within a project (`analyze_project()`, `validate_project()`), with static AST/path module resolution, unified cross-module call graph & SCC fixpoints, dependency-aware cache invalidation, cross-module provenance/diagnostics, and zero regressions when disabled.

## Done

- **Static Module Resolver & Unified Cross-Module Call Graph (`mlog/content_dataflow.py`, synced to `src/content_dataflow.py`)**:
  - Extended `CallEdge` (`caller_module`, `callee_module`, `kind`, `reason`), `CallGraph` (`modules`, `import_edges`), `InterproceduralStats` (`module_count`, `import_edges`, `cross_module_edges`), and `ProvenanceKind.IMPORT_BINDING`.
  - Implemented `resolve_project_modules()` and `build_project_call_graph()`: resolves `import mod`, `import pkg.sub as alias`, `import pkg.sub` (dotted attribute chains), `from mod import fn [as alias]`, relative imports (`.`, `..`, namespace directory fallbacks), and package `__init__.py` re-exports cycle-safely with zero code execution or module import.
  - Disambiguates colliding basenames (e.g., `a/helper.py` -> `a.helper`, `b/helper.py` -> `b.helper`, never guessing from basename) and classifies unresolved edges cleanly (`external_module`, `missing_module`, `missing_or_external_module`, `out_of_project`, `ambiguous_module`, `missing_symbol`, `rebound_symbol`, `wildcard_import`, `dynamic_import`).
  - Canonical function identities `f"{module_id}:{fn_name}"` feed the same Tarjan SCC engine (`_tarjan_sccs`) across intra-module and cross-module call edges.
- **Cross-Module Summary Solver, Provenance & Sinks (`mlog/content_dataflow.py`)**:
  - Extended `eval_python_expr` (`name_resolver`, `attr_resolver`) and `_PythonDataflowWalker` to propagate immutable module constants, parameter arguments, return values, and parameter-dependent sinks across modules cleanly.
  - Enforced module-scoped `global_writes` invalidation (`callee_module == self.module_id` only), sequential top-level/conditional import rebinding detection (`_dynamic_shadowed`), closure scoping isolation, and local function-scoped imports.
  - Routed emitted sink diagnostics/inferences via `_target_acc_for(loc)` to the owning sink file (`loc.filename`), preserving exact sink file/line while linking `IMPORT_BINDING` + `ARGUMENT_PROPAGATION` + `DIRECT_REFERENCE` provenance back to external call sites.
- **Dependency-Aware Caching, Analyzer/Validator Integration & Stubs (`mlog/content_cache.py`, `mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/__init__.py`, `mlog/metadata.py`, synced to `src/`, regenerated `*.pyi`)**:
  - Added `compute_project_dependency_fingerprints()` hashing each file's transitive forward closure (`resolved_import_deps`), direct `incoming_callers` forward closures (for cross-module sink invalidation), and unresolved/missing import specs. Appended via `AnalysisCache.build_key(..., interprocedural=True, dependency_fingerprint=...)` without bumping `CACHE_SCHEMA_VERSION = 2`.
  - Added incremental dirty-subgraph solving (`target_modules=missed_mod_ids`) in `_analyze_project_internal()`: unchanged unrelated modules retain cache hits on both JSON and SQLite backends while edited/imported/caller dependencies and renamed/deleted targets re-analyze cleanly.
  - Preserved `analyze_content()` intra-module behavior (`no filesystem probing`) and `interprocedural=False` / `dataflow=False` defaults identically. Added `ProjectContentReport.call_graph` / `interprocedural_stats` and public export `build_project_call_graph`.
- **Tests, Docs & Examples (`tests/test_cross_module_interprocedural.py`, `examples/cross_module_interprocedural_analysis.py`, `README.md`, `examples/README.md`)**:
  - Added 12 comprehensive cross-module tests covering direct/aliased/`from`/relative/`__init__.py` imports, same-basename zero-collision, multi-level chains & multi-callers, module constants & module-scoped `global` writes, circular imports & mutual recursion across modules, missing/external/wildcard/dynamic imports & rebinding shadowing, empty `__init__.py` attribute boundaries, cross-module sink diagnostic locations (`MLOG-C001`) + provenance chains, JSON/SQLite dependency cache invalidation/rename/delete/concurrent access, CLI `--interprocedural`, non-execution safety, and backward compatibility.

## Benchmarks (Termux: `interprocedural=False` vs Cross-Module `interprocedural=True`)

- `proj_5_modules` (`6` files, `4` fns/summaries, `10` nodes, `8` call/`8` import edges, `4` iters): `off=5.50ms -> on=11.74ms` (`2.13x`; mod_res=`3.71ms`, prop=`5.55ms`), RAM `158.4 -> 180.7 KB`; warm JSON=`24.66ms` (`6` hits), SQLite=`18.95ms` (`6` hits); incremental edit `g0/leaf_0.py`: `23.14ms` (`5` miss, `1` hit).
- `proj_25_modules` (`30` files, `20` fns/summaries, `50` nodes, `40` call/`40` import edges, `20` iters): `off=31.91ms -> on=71.83ms` (`2.25x`; mod_res=`15.43ms`, prop=`32.60ms`), RAM `255.1 -> 768.4 KB`; warm JSON=`38.07ms` (`30` hits), SQLite=`65.28ms` (`30` hits); incremental edit `g0/leaf_0.py`: `74.20ms` (`5` miss, `25` hits).
- `proj_100_modules` (`120` files, `80` fns/summaries, `200` nodes, `160` call/`160` import edges, `80` iters): `off=129.49ms -> on=244.93ms` (`1.89x`; mod_res=`61.92ms`, prop=`121.58ms`), RAM `625.1 -> 2662.7 KB`; warm JSON=`131.19ms` (`120` hits vs `351.83ms` cold), SQLite=`162.09ms` (`120` hits vs `397.38ms` cold); incremental edit `g0/leaf_0.py`: `159.57ms` (only `5` misses in `g0`, `115` hits retained).
- `deep_cross_chain_20` (`21` files, `20` fns/summaries, `41` nodes, `20` call edges, `20` iters): `off=10.02ms -> on=40.17ms` (`4.01x`), RAM `158.6 -> 530.2 KB`; warm JSON=`17.99ms`, SQLite=`23.94ms`.
- `many_imports_shared_25` (`28` files, `3` shared fns, `31` nodes, `76` call/`77` import edges, `3` iters): `off=28.45ms -> on=59.18ms` (`2.08x`; mod_res=`15.44ms`, prop=`28.05ms`), RAM `265.5 -> 856.7 KB`; warm JSON=`33.66ms`; incremental edit `caller_00.py`: `65.39ms` (`3` misses, `25` hits).
- `cyclic_cross_5x3` (`15` files, `10` recursive fns, `25` nodes, `15` call/`15` import edges, `15` iters): `off=10.85ms -> on=40.50ms` (`3.73x`), RAM `166.1 -> 431.8 KB`; warm JSON=`16.94ms`.

## Known Limitations

- Cross-module resolution only applies inside project-level `analyze_project()` / `validate_project()` over discovered project `.py` files; standalone `analyze_content()` does not search the filesystem for external modules.
- Dynamic `sys.path` mutations, `importlib.import_module()`, `__import__()`, `from ... import *` wildcards, conditional imports inside `if` blocks not unconditionally bound, external third-party/stdlib modules, closures, `*args`/`**kwargs`, rebound module names, colliding module paths, and cyclic chains exceeding `_MAX_SCC_ITERATIONS = 8` stay conservative (`UNRESOLVED`).
- `mypy` on Termux requires `--no-native-parser` (`ast_serialize.abi3.so` dynamic symbol issue); `pyright` CLI is not installed.
- Full test suite retains the exact 4 pre-existing unrelated failures (`test_p5_remediation.py:98`, `test_decompiler_control_flow_realworld.py:182`, `test_decompiler_examples.py:75` on `content_aware_decompile.py`).

## Next

- none

## Blocked

- none

## Verification

- `python3 -m unittest tests.test_cross_module_interprocedural tests.test_interprocedural_dataflow tests.test_project_analyzer tests.test_content_dataflow tests.test_content_explain tests.test_content_validator tests.test_content_cache tests.test_imports_and_stub` -> **97/97 OK** (`40.12s`).
- `python3 -m mypy --no-native-parser --follow-imports=silent mlog/content_dataflow.py mlog/content_analyzer.py mlog/content_validator.py mlog/content_cache.py mlog/__init__.py tests/test_cross_module_interprocedural.py` -> **Success: no issues found in 6 source files**.
- `python3 run_tests.py --all` -> `Ran: 1796 | Passed: 1549 | Skipped: 243 | Failures: 2 | Errors: 2` (only the 4 pre-existing baseline failures; 0 regressions).
- Clean wheel build `python3 -m pip wheel . --no-build-isolation --no-deps` -> built `mlog_py-0.9.0-py3-none-any.whl` (`382K`).
