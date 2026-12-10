# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini 4 Hydrogen (High)
- **Status**: done
- **Goal**: Harden Cross-module Interprocedural Analysis (`interprocedural=True` / `--interprocedural`) across static import resolution, dependency fingerprint soundness, incremental invalidation, cache consistency, and runtime/memory overhead without changing default semantics.

## Done

- **Static Import Resolution Hardening (`mlog/content_dataflow.py`, synced to `src/content_dataflow.py`)**:
  - Normalized `./` and `..` path segments cleanly in `_rel_path_to_module_id()`, fixed top-level package escape check (`up >= len(caller_info.pkg_parts)` -> `out_of_project`), and prevented `from content import ...` from being skipped as framework shorthand when a project module `content.py` exists.
  - Added intermediate package prefix binding & dependency edges for dotted `import a.b.c` and PEP 420 implicit namespace package support (`from ns import sub` when `ns/sub.py` exists without `ns/__init__.py`).
  - Added **static `__all__`** extraction (single top-level list/tuple of string literals without mutation/rebind) and sound wildcard resolution (`from mod import *` resolves exported symbols and multi-level wildcard re-exports when `mod` defines static `__all__`, while leaving missing/dynamic `__all__` conservatively unresolved as `wildcard_import`).
  - Added **flow-sensitive conditional `if` imports & sequential rebinding** (`_ConditionalBinding`, `_CONDITIONAL_UNBOUND`, `_classify_if_test`): handles `if True:` / `if False:` / `if TYPE_CHECKING:` (`type_checking_import` unresolved in `CallGraph`, not bound at runtime), branch-local imports inside `if`, merged two-branch conditional imports (convergent or joined `AmbiguousVal`), one-branch conditional imports (`conditional_import` after merge), function-local imports shadowing module-level definitions/constants, and sequential `x = ...; from m import x` / `from m import x; x = ...` rebinding in both `CallGraph` and `_PythonDataflowWalker`.
  - Fixed mutating-method detection in `_extract_local_module_static` (`inner.func.attr in _MUTATING_METHODS`), function caller labels in local `ImportFrom` edges, and `content_db` calls inside sink arguments.
- **Dependency Fingerprint Soundness & Incremental Invalidation (`mlog/content_dataflow.py`, `mlog/content_analyzer.py`, `mlog/content_cache.py`, synced to `src/`)**:
  - Updated `compute_project_dependency_fingerprints()` and `get_interprocedural_active_modules()` to compute **sink-aware transitive reverse caller closures** (`modules_with_sinks`) plus transitive forward closures (`resolved_import_deps`), fixing multi-hop cross-module sink invalidation (`entry -> mid -> sinks`) while keeping pure non-sink helpers (`pure_helper.py`, `m00..m19`) cached when only callers change.
  - Included per-module structural edge signatures (`D:` forward deps, `C:` callers within affecting subgraph, `U:` unresolved/missing specs) in fingerprints so graph-topology changes without file-content edits (e.g., creating colliding `pkg.py` or missing `ghost.py`) invalidate accurately.
  - Fixed topological constant propagation in `analyze_python_project_interprocedural()` (replacing the fixed 3-pass limit with topological dependency order + value-change tracking).
- **Runtime & Memory Optimizations (`mlog/content_dataflow.py`, `mlog/content_analyzer.py`, `mlog/content_cache.py`)**:
  - Replaced redundant AST walks (`_extract_module_static_info`, `_scan_dynamic_import_calls`, `_collect_direct_calls_in_stmts`, repeated `collect_assigned_and_mutated_names` / `ast.Global` walks in SCC iterations) with single-pass AST-free `_LocalModuleStaticData` extraction and `_StmtOp` IR (`_ImportOp`, `_AssignOp`, `_CallOp`, `_IfOp`, `_BranchOp`).
  - Added bounded, lifecycle-managed `AnalysisCache._module_static_mem` LRU keyed by `(rel_path, mod_rel, content_hash)` (cleared on `clear()` / `invalidate()`), skipping `ast.parse` and AST extraction on warm/unchanged files and lazily parsing only `active_mods` on incremental misses.
  - Eliminated eager `ast.unparse` calls in `eval_python_expr` / `_resolve_interprocedural_call` / `_collect_immutable_module_consts` via `_fast_expr_str` and `_format_import_stmt`, precomputed `call_edges_by_caller` (`O(V+E)` vs `O(F*E)`), precomputed fingerprint per-module chunks, and used `root_prefix` slicing instead of repeated `Path.relative_to`.
- **Tests & Docs (`tests/test_cross_module_interprocedural.py`, `README.md`)**:
  - Added 6 comprehensive test suites covering static `__all__` & wildcards, `if` / `TYPE_CHECKING` conditional imports, nested/namespace/circular package re-exports, `./` path normalization, collisions/shadowing/sequential rebinding, multi-hop caller closure (`entry -> mid -> sinks`), 4-hop constant chains, shared non-sink vs sink caller isolation, graph-only invalidation, persistent reload, and corrupt JSON/SQLite cache recovery.

## Import Resolution Semantics

- **Resolved**: `import mod [as a]`, `import pkg.sub[.deep] [as a]` (including intermediate packages present in project), `from mod import sym [as a]`, `from pkg import sub` (explicit `__init__.py` or PEP 420 namespace dir), relative `.` / `..` imports within package depth, multi-level `__init__.py` & circular package re-exports, `from mod import *` with static `__all__`, `if True:` / `if False:`, two-branch `if/else` conditional imports (convergent or joined candidates), and branch-local `if cond:` imports inside the branch.
- **Unresolved (Conservative, Zero-Guessing)**: `external_module` (stdlib), `missing_or_external_module` / `missing_module`, `out_of_project` (`up >= len(pkg_parts)`), `ambiguous_module` (e.g., `pkg.py` + `pkg/__init__.py`), `missing_symbol`, `rebound_symbol`, `wildcard_import` (missing/dynamic `__all__`), `type_checking_import` (`if TYPE_CHECKING:`), `conditional_import` (single-branch `if` import read after merge), `shadowed`, `dynamic_import` (`__import__` / `importlib.import_module`), and `dynamic_call`.

## Benchmarks (Termux, Python 3.14.10)

Baseline (`c778326`, same-harness `tracemalloc` run) vs After (same-harness `tracemalloc` run + clean wall-clock run without `tracemalloc` overhead):

- `proj_5_modules` (`6` files, `4` fns):
  - Phases: `mod_res 7.26ms -> 2.33ms` (`3.12x`), `fp 0.18ms -> 0.23ms`, `scc_prop 6.07ms -> 6.44ms`.
  - Wall-clock (`no-tracemalloc`): `off=10.31ms`, `on=46.47ms` (tracemalloc) / **`10.83ms`** (wall), `json_warm_mem=6.09ms`, `json_warm_disk=15.86ms`, `sqlite_warm_disk=31.58ms`, `inc_edit=17.77ms` (`1` hit, `5` miss), RAM `168.9 KB`.
- `proj_25_modules` (`30` files, `20` fns):
  - Phases: `mod_res 10.53ms -> 9.56ms`, `scc_prop 23.15ms -> 11.61ms` (**`1.99x`**).
  - `inc_edit` (`g0/leaf_0.py`): `297.50ms -> 142.22ms` (`tracemalloc`) / **`23.24ms`** (wall, `25` hits, `5` misses); `json_warm_mem` **`12.54ms`**.
- `proj_100_modules` (`120` files, `80` fns):
  - Phases: `mod_res 39.92ms -> 32.69ms` (`tracemalloc`) / **`27.65ms`** (wall vs `61.92ms` in `c778326` handoff), `scc_prop 93.25ms -> 48.77ms` (**`1.91x`**; **`42.62ms`** wall vs `121.58ms` in `c778326` handoff).
  - End-to-end: `on_ms 1012.55ms -> 780.35ms` (`tracemalloc`) / **`118.33ms`** (wall vs `244.93ms` in `c778326` handoff), `json_warm_mem` **`46.01ms`** (vs `131.19ms` in `c778326` handoff), `inc_edit` **`100.28ms`** (`115` hits, `5` misses), RAM `2563.9 KB`.
- `deep_cross_chain_20` (`21` files, `20` fns): `scc_prop 24.31ms -> 17.36ms`, `json_warm_mem 118.35ms -> 84.07ms` (`13.31ms` wall), RAM `654.9 KB`.
- `many_imports_shared_25` (`28` files, `3` shared fns): `scc_prop 22.66ms -> 17.38ms`, `json_warm_mem 139.14ms -> 96.81ms` (`15.76ms` wall), `inc_edit` on `caller_00.py` improved from `25/3 -> 26/2` hits/misses (`50.83ms` wall), RAM `714.0 KB`.
- `cyclic_cross_5x3` (`15` files, `10` recursive fns): `scc_prop 41.94ms -> 37.52ms` (`29.45ms` wall), `inc_edit` `151.75ms -> 110.29ms` (`26.38ms` wall, `12` hits, `3` misses), RAM `438.7 KB`.
- `reexport_pkg_4x10` (`60` files, `20` fns, 4-level `__init__.py` re-exports): `mod_res=17.23ms`, `scc_prop 25.17ms -> 12.24ms` (**`2.06x`**), `json_warm_mem=40.28ms` (wall), `inc_edit=28.28ms` (`57` hits, `3` misses), RAM `973.3 KB`.
- `edit_breakdown_deep20_plus_20unrel` (20-deep chain + 20 unrelated files):
  - `root_leaf_m00`: `20` hits, `21` misses (`62.99ms` wall)
  - `middle_m10`: `30` hits, `11` misses (`63.99ms` wall; improved from `29/12`)
  - `top_caller_entry`: `40` hits, `1` miss (`106.14ms` wall; improved from `39/2`)
  - `unrelated_00`: `40` hits, `1` miss (`53.27ms` wall)

## Known Limitations

- Cross-module resolution only applies inside project-level `analyze_project()` / `validate_project()` over discovered project `.py` files; standalone `analyze_content()` does not search the filesystem for external modules.
- Dynamic `sys.path` mutations, `importlib.import_module()`, `__import__()`, `from ... import *` without static `__all__`, `if TYPE_CHECKING:` blocks, external third-party/stdlib modules, closures, `*args`/`**kwargs`, colliding module paths, and cyclic chains exceeding `_MAX_SCC_ITERATIONS = 8` stay conservative (`UNRESOLVED`).
- `try/except ImportError` conditional imports remain conservatively unresolved across merges (bindings stay branch-local only).
- `mypy` on Termux requires `--no-native-parser`; `pyright` CLI is not installed in this environment.
- Mindustry JVM test tier skipped (`243` skipped) because the Mindustry JVM harness is not present in this environment.
- Full test suite retains the exact 4 pre-existing unrelated baseline failures (`test_p5_remediation.py:98`, `test_decompiler_control_flow_realworld.py:182`, `test_decompiler_examples.py:75` on `content_aware_decompile.py`).

## Next

- none

## Blocked

- none

## Verification

- `python3 -m mlog.metadata` + `diff -q mlog.pyi mlog/__init__.pyi` + `diff -q mlog.pyi src/mlog.pyi` -> **stubs regenerated and synced**.
- `python3 -m unittest tests.test_cross_module_interprocedural tests.test_interprocedural_dataflow tests.test_project_analyzer tests.test_content_dataflow tests.test_content_explain tests.test_content_validator tests.test_content_cache tests.test_imports_and_stub` -> **103/103 OK** (`61.241s`).
- `PYTHONPATH=. python3 examples/cross_module_interprocedural_analysis.py` -> **exited 0**.
- `python3 -m mypy --no-native-parser --follow-imports=silent mlog/content_dataflow.py mlog/content_analyzer.py mlog/content_validator.py mlog/content_cache.py mlog/__init__.py tests/test_cross_module_interprocedural.py` -> **Success: no issues found in 6 source files**.
- `python3 -m pip wheel . --no-build-isolation --no-deps -w <scratch>/dist` -> **built `mlog_py-0.9.0-py3-none-any.whl` (`401321` bytes)**.
- `python3 run_tests.py --all` -> `Ran: 1802 | Passed: 1555 | Skipped: 243 | Failures: 2 | Errors: 2` (exact 4 pre-existing baseline failures; 0 regressions).
