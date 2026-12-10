# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini 4 Hydrogen (High)
- **Status**: done
- **Goal**: Extend static Content Dependency Analysis & Validation from intraprocedural to intra-module **interprocedural dataflow analysis** (`interprocedural=True` / `--interprocedural`) with call-graph construction, reusable function summaries, bounded SCC fixpoint recursion handling, cross-boundary provenance DAGs, conservative soundness, and full backward compatibility when disabled.

## Done

- **Intra-Module Call Graph & Function Summary Engine (`mlog/content_dataflow.py`, synced to `src/content_dataflow.py`)**:
  - Added public API types `CallEdge`, `CallGraph`, `InterproceduralStats`, `build_call_graph(source_or_tree)`, `AnalysisOptions.interprocedural: bool = False`, and `ProvenanceKind.FUNCTION_RETURN` / `ProvenanceKind.CALL_RETURN`.
  - Built static intra-module `CallGraph` over unique, non-rebound module-level `ast.FunctionDef` nodes with Tarjan strongly connected component (`_tarjan_sccs`) topological bottom-up ordering and direct/mutual cycle detection (`recursive_functions`).
  - Added internal summary lattice elements (`_BottomVal`, `_ParamVal`, `_SummaryBranchVal`) compatible with `AbstractVal` and `join_values`, reusable `_FunctionSummary` (parameters, defaults, return value, parameter-dependent sinks `_ParamSink`, static content refs/unknowns/inferences, `global` mutation kills, iteration count), and bottom-up SCC fixpoint iteration (`_MAX_SCC_ITERATIONS = 8`) with sound widening to `_UnknownVal` when non-terminating or exceeding iteration budget.
  - Added `_walk_stmts_flow` modeling early `return` / `raise` reachability, immutable single-assignment module constants (`_immutable_module_consts`), parameter-to-return / multi-hop / multi-call-site instantiation (`_instantiate_val`), and provenance rewiring (`_bind_param_prov`) without executing user code.
  - Added conservative handling for dynamic dispatch, unresolved callees, closures/nested functions (scoped shadowing, zero return leakage into enclosing function), `*args`/`**kwargs` unpacking, shadowed locals/parameters, duplicate top-level `def`s, and module-level rebindings.
- **Analyzer, Validator, Cache & CLI Wiring (`mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/content_cache.py`, `mlog/__init__.py`, `mlog/metadata.py`, synced to `src/` & regenerated stubs)**:
  - Added `interprocedural: bool = False` keyword parameter to `analyze_content()`, `analyze_project()`, `validate_content()`, `validate_project()`, `AnalysisCache.build_key()`, and `ContentDependencyReport.interprocedural_stats` (`None` when off; omitted from `to_dict()` to keep JSON schema backward compatible).
  - Kept `CACHE_SCHEMA_VERSION = 2`; `AnalysisCache.build_key(..., interprocedural=True)` appends `"|1"` only when `interprocedural=True`, preserving all existing cache keys when `False`.
  - Updated `_validate_from_dependency_report()` to harvest resolved `status.apply` / `ucontrol.build` inference records into relationship validation so interprocedural return values trigger `MLOG-C012` / `MLOG-C024` as well as `MLOG-C001`.
  - Added `--interprocedural` CLI flag on `mlog analyze` and `mlog validate`, exported `CallEdge`, `CallGraph`, `InterproceduralStats`, `build_call_graph` in `mlog`, and regenerated `mlog.pyi`, `mlog/__init__.pyi`, and `src/mlog.pyi` via `python3 -m mlog.metadata`.
- **Tests, Docs & Examples (`tests/test_interprocedural_dataflow.py`, `README.md`, `examples/README.md`, `examples/interprocedural_content_analysis.py`)**:
  - Added 16 unit/integration tests covering parameter-to-return propagation, multi-arg/multi-callsite isolation, multi-hop chains, definition-order independence, content-free functions, unknown/unresolved conservative fallback, convergent/ambiguous/early-return branches, direct & mutual recursion + infinite-recursion widening, closures/shadowing/`*args`, diagnostic locations & provenance explanations, deterministic JSON/traces, non-execution safety, JSON/SQLite cache isolation, CLI `--interprocedural`, module constants vs reassigned globals, and recursive parameter swap.

## Benchmarks (`dataflow=True, interprocedural=False` vs `True` on Termux)

- `many_functions_60f_120c` (`61` fns, `62` nodes, `240` edges, `61` iters): `114.09ms -> 226.43ms` (`1.98x`), peak RAM `1810.5 -> 1810.5 KB`, resolved recs `120 -> 240`.
- `deep_call_chain_25` (`25` fns, `26` nodes, `25` edges, `25` iters): `5.23ms -> 26.19ms` (`5.01x`), peak RAM `189.1 -> 308.9 KB`, resolved recs `1 -> 2`.
- `recursive_call_graph` (`4` fns, `3` recursive, `5` nodes, `8` edges, `6` iters): `5.43ms -> 14.45ms` (`2.66x`), peak RAM `105.0 -> 109.5 KB`, resolved recs `6 -> 7`.
- `small_project_5` (`5` files, `25` summaries, `80` edges, `25` iters): `41.25ms -> 56.56ms` (`1.37x`), RAM `290.3 -> 431.4 KB`; `json_cold=74.34ms`, `json_warm=5.65ms` (`5` hits); `sqlite_cold=125.12ms`, `sqlite_warm=27.05ms` (`5` hits).
- `medium_project_25` (`25` files, `175` summaries, `600` edges, `175` iters): `310.48ms -> 429.38ms` (`1.38x`), RAM `1265.5 -> 1753.6 KB`; `json_cold=491.40ms`, `json_warm=10.75ms` (`25` hits); `sqlite_cold=535.80ms`, `sqlite_warm=29.92ms` (`25` hits).
- `large_project_100` (`100` files, `700` summaries, `2400` edges, `700` iters): `1239.24ms -> 1844.52ms` (`1.49x`), RAM `4364.3 -> 6472.6 KB`; `json_cold=2024.66ms`, `json_warm=29.43ms` (`100` hits); `sqlite_cold=2665.02ms`, `sqlite_warm=53.40ms` (`100` hits).

## Known Limitations

- Scope is intentionally **intra-module** only: `mlog-py` targets single-file Mindustry Logic compilation and has no Python module import linker/resolver, so cross-file helper imports remain unresolved conservatively.
- Unresolved / conservative patterns: dynamic callables, bound methods/higher-order dispatch, nested closures, `*args`/`**kwargs` unpacking, duplicate top-level `def` names, module globals reassigned multiple times, and recursive cycles exceeding `_MAX_SCC_ITERATIONS = 8`.
- `mypy` on Termux requires `--no-native-parser` due to an environment `ast_serialize.abi3.so` symbol error; `pyright` CLI is not installed.
- Full test suite preserves the exact 4 pre-existing unrelated failures (`test_p5_remediation.py:98`, `test_decompiler_control_flow_realworld.py:182`, `test_decompiler_examples.py:75` on `content_aware_decompile.py`).

## Next

- none

## Blocked

- none

## Verification

- `python3 -m unittest tests.test_interprocedural_dataflow tests.test_content_dataflow tests.test_content_explain tests.test_content_validator tests.test_content_cache tests.test_imports_and_stub` -> **80/80 OK** (`42.19s`).
- `python3 -m mypy --no-native-parser --follow-imports=silent mlog/content_dataflow.py mlog/content_analyzer.py mlog/content_validator.py mlog/content_cache.py mlog/__init__.py tests/test_interprocedural_dataflow.py` -> **Success: no issues found in 6 source files**.
- `python3 run_tests.py --all` -> `Ran: 1784 | Passed: 1537 | Skipped: 243 | Failures: 2 | Errors: 2` (only the 4 pre-existing baseline failures; 0 regressions).
- Clean wheel build `python3 -m pip wheel . --no-build-isolation --no-deps` -> built `mlog_py-0.9.0-py3-none-any.whl` (`368K`).
