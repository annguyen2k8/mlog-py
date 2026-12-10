# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini
- **Status**: done
- **Goal**: Audit and verify Static Content Analysis soundness, determinism, incremental equivalence, and explainability/provenance integrity across intra-procedural, inter-procedural, cross-module, validation, explanation, and cache subsystems, and fix discovered defects.

## Verification Architecture

- **Independent differential harness (`tests/content_verification_harness.py`)**:
  - Canonical result normalization (`normalize_analysis_report`, `normalize_validation_report`, `normalize_inference_record`, `normalize_diagnostic`, `normalize_explanation_steps`) stripping non-semantic ephemeral metadata (wall-clock cache timings) while checking semantic equality across dependencies, inferences, diagnostics, structural call-graph/dependency edges, and provenance DAG chains.
  - Differential runner (`verify_differential_step`) comparing cache-disabled full rebuilds against memory, persistent JSON, and persistent SQLite incremental caches across multi-step mutation sequences.
  - Provenance DAG auditor (`verify_provenance_dag_integrity`) checking step index ordering, parent-child index validity, DAG acyclicity, valid source origin kinds, and presence of step provenance when `explain=True`.
  - Deterministic seeded project generator + delta-debugging shrinker (`generate_random_project`, `mutate_random_project`, `shrink_failing_project`) for reproducible counterexample minimization without adding non-deterministic CI tests.
- **Verification suites**:
  - `tests/test_differential_and_metamorphic.py`: 10-step differential mutation chain (edit, rename, delete, create, import alias change, package re-export, `__all__` edit, caller/callee change, missing/colliding modules, unrelated edits, package structure changes) + 9 metamorphic invariance tests.
  - `tests/test_lattice_diagnostic_provenance.py`: abstract-value lattice audit (`_BottomVal`, `_UnknownVal`, `_ParamVal`, `_SummaryBranchVal`, `_AmbiguousVal`, `join_values`, `_same_semantic_value`, `_instantiate_val`), SCC non-convergent widening, 18-rule diagnostic matrix (`MLOG-C001..C005`, `C010..C013`, `C015..C016`, `C020..C025`), unknown/unresolved non-false-positive guards, and deep shared-ancestor provenance DAG tests.
  - `tests/test_property_and_cache_verification.py`: 12 deterministic seeds x 4 mutations differential soundness checks, delta-debugging shrinker verification, structural graph invalidation, unrelated module cache preservation, concurrent warm readers, and corrupt JSON/SQLite recovery.

## Done (Fixes Applied & Synced to `src/`)

1. **Control-flow & binding soundness (`mlog/content_dataflow.py`, synced `src/content_dataflow.py`)**:
   - `walk_stmts`, `_walk_stmts_flow`, `_scan_stmt_list`, `_extract_local_module_static`, `collect_assigned_and_mutated_names`: fixed early-return inside `try` dropping `except`/`else`/`finally` and post-`try` reachability (`ast.Try` / `ast.TryStar`), `with`/`async with` `optional_vars` kill, `async for` targets, `match`/`case` pattern bindings & irrefutable arm detection, walrus `:=` (`ast.NamedExpr`), `nonlocal` writes in nested scopes, and conditional `Import`/`ImportFrom` rebinding while keeping `if True:` / `if False:` / `if TYPE_CHECKING:` flattening.
2. **Non-convergent SCC parameter sink widening (`mlog/content_dataflow.py`, synced `src/content_dataflow.py`)**:
   - `_summarize_scc` & `analyze_python_project_interprocedural`: when an SCC exceeds `_MAX_SCC_ITERATIONS = 8` without converging, parameter-dependent `param_sinks` now widen to `_UnknownVal(reason="recursion_iteration_limit")`, preventing false concrete conclusions on cyclic rotations such as 9-argument `rot9`.
3. **Lattice `join_values` commutativity (`mlog/content_dataflow.py`, synced `src/content_dataflow.py`)**:
   - Added canonical sorting via `_abstract_val_sort_key` for `_SummaryBranchVal.options` and filtered `_BottomVal`, making `join_values(a, b)` commutative under `_same_semantic_value()`.
4. **Deterministic inference & location ordering (`mlog/content_analyzer.py`, synced `src/content_analyzer.py`)**:
   - Sorted `DependencyRecord.locations` and `ReportAccumulator._inferences` by source location (`filename`, `line`, `column`, opcode, expression, status, reason, resolved name) in `_ReportAccumulator.build()`, fixing a real cache-vs-uncached order discrepancy exposed by the differential harness.
5. **Explain diagnostic-to-inference matching precision (`mlog/content_explain.py`, synced `src/content_explain.py`)**:
   - Narrowed `_match_inferences_for_diagnostic` by `column` and `related_contents`, preventing cross-matching on same-line sinks and multi-caller cross-module sinks.
6. **Validator usage-context completeness (`mlog/content_validator.py`, synced `src/content_validator.py`)**:
   - Added `AsyncFor`, `AsyncWith`, `With`, `Match`, `Try`/`TryStar`, and `Return` traversal in `_collect_python_usage_context`.
7. **Stubs & compatibility**:
   - Regenerated stubs (`python3 -m mlog.metadata`); verified defaults `dataflow=False, interprocedural=False` across `analyze_content`, `analyze_project`, `validate_content`, and `validate_project`.

## Properties Checked & Guarantees

- **Soundness**:
  - Unknown/unresolved imports, dynamic calls, non-convergent SCCs (`>8` iterations), `try/except/with/async for/match` kills, `:=` walrus rebindings, and conditional imports do not emit false-positive compatibility errors (`MLOG-C001`..`MLOG-C005`) or false resolved dependencies when static evidence is insufficient.
  - `join_values()` preserves all distinct candidates in `_AmbiguousVal`, never narrows `_UnknownVal` back to concrete values, and is idempotent, commutative under `_same_semantic_value()`, and has `_BottomVal` as identity and `_UnknownVal` as absorbing top.
- **Determinism**: Same source and `AnalysisOptions` yield byte-for-byte identical JSON outputs across repeated runs (`to_json(include_explanations=True)`).
- **Incremental Equivalence**: Across full rebuilds vs memory, JSON, and SQLite incremental caches (including multi-step mutations, re-export/package collisions, concurrent warm readers, and corrupt cache recovery), normalized reports, diagnostics, inference records, and explanations match.
- **Explainability Integrity**: Provenance DAGs preserve valid step indices, acyclic parent pointers, accurate call-site/return/import origins, and bounded lazy reconstruction without mixing callers or same-line sinks.

## Unverified Semantics & Known Limits

- **Finite-height widening bounds (documented, not complete)**:
  - `join_values()` widens `_SummaryBranchVal.options` to `UNKNOWN_VAL` once distinct options exceed 16; this over-approximates soundly but breaks strict mathematical associativity across grouping orders at `>16` options.
  - `_MAX_SCC_ITERATIONS = 8` caps cyclic SCC iteration; non-convergent loops widen both return values and parameter sinks to `UNKNOWN_VAL`.
- **Conservatively unresolved constructs (no guessing)**: `sys.path` mutations, `importlib.import_module()`, `__import__()`, `from ... import *` without static `__all__`, `if TYPE_CHECKING:` blocks, closures/`*args`/`**kwargs`, evaluated arithmetic inside `eval_python_expr`, and standalone `analyze_content()` cross-file resolution.
- **Tooling / Environment limits**:
  - `pyright` CLI and `hypothesis` are not installed in this environment (property checks use a deterministic seeded generator + shrinker instead).
  - `mypy` on Termux requires `--no-native-parser` (and `--explicit-package-bases` when typechecking `tests/` alongside `mlog/`).
  - Mindustry JVM test tier (`243` tests) skipped because the Mindustry JVM runtime data/engine checks skip when configured without full mod/engine fixtures (harness compiled; `243` tests skipped in `--all`).

## Minimized Regression Fixtures

- `test_lattice_diagnostic_provenance.py`:
  - `test_scc_non_convergent_param_sink_widens_soundly` (`rot9` 9-arg cyclic sink widening regression).
  - `test_try_except_with_match_walrus_nonlocal_and_cond_import_soundness` (try/except early return, with/async with kill, match/case, walrus `:=`, `nonlocal`, conditional import).
  - `test_lattice_bottom_identity_unknown_absorption_idempotence_and_commutativity` (`_SummaryBranchVal` commutativity + `1` vs `True` distinction).
  - `test_cross_module_provenance_origins_and_multi_caller_matching` (same-line sink + multi-caller `_match_inferences_for_diagnostic` regression).
  - `test_deep_dag_and_shared_ancestor_identity_preservation` (350-step shared-ancestor DAG across cold and warm lazy caches).
- `test_differential_and_metamorphic.py`:
  - `test_multi_step_mutation_sequence_differential_equivalence` (10-step end-to-end differential mutation suite, catching inference ordering drift across incremental runs).
  - Metamorphic tests for local var rename, comments/blank lines, import alias, immutable const alias, intermediate helper extraction, function reordering, unrelated module insertion, and package re-export conversion.
- `test_property_and_cache_verification.py`:
  - `test_seeded_random_projects_and_mutations_differential_soundness` (12 deterministic seeds x 4 mutations) & `test_delta_debugging_shrinker_minimizes_counterexample` & `test_structural_graph_changes_and_unrelated_preservation`.

## Performance Baseline

- **Environment**: Python `3.14.10` on `Linux 6.12.30` (`Android-16-aarch64-64bit-ELF`), `AnalysisOptions(interprocedural=True, explain=True)` unless noted; `wall` (`time.perf_counter`) measured cleanly vs `tracemalloc` peak heap (`peak_ram`):
  - `single_file (dataflow=False)`: `wall=1.11ms`, `peak_ram=39.5 KB`
  - `single_file (dataflow=True)`: `wall=1.25ms`, `peak_ram=39.5 KB`
  - `intra_interproc (interprocedural=True)`: `wall=2.85ms`, `peak_ram=39.5 KB`
  - `large_prov_dag_500 (explain=True)`: `wall=37.81ms`, `peak_ram=1307.6 KB`
  - `cross_5_modules`: `cold=6.96ms`, `mem_warm=5.55ms`, `json_disk=10.88ms`, `sqlite_disk=22.35ms`, `inc_edit=24.39ms (1H/4M)`, `ram=143.1 KB`
  - `cross_25_modules`: `cold=23.15ms`, `mem_warm=11.58ms`, `json_disk=29.05ms`, `sqlite_disk=46.77ms`, `inc_edit=21.32ms (21H/4M)`, `ram=502.0 KB`
  - `cross_100_modules`: `cold=103.12ms`, `mem_warm=35.97ms`, `json_disk=102.25ms`, `sqlite_disk=139.16ms`, `inc_edit=50.15ms (96H/4M)`, `ram=1844.1 KB`
  - `deep_chain_20`: `cold=31.05ms`, `mem_warm=11.30ms`, `json_disk=26.64ms`, `sqlite_disk=38.43ms`, `inc_edit=72.67ms (0H/21M)`, `ram=579.2 KB`
  - `cyclic_5x3`: `cold=35.70ms`, `mem_warm=10.21ms`, `json_disk=30.30ms`, `sqlite_disk=40.43ms`, `inc_edit=41.24ms (12H/4M)`, `ram=478.3 KB`
- Comparison note: post-fix `cross_100_modules` (`cold=103.12ms`, `mem_warm=35.97ms`, `ram=1844.1 KB`) remains faster/leaner than the `502353d` baseline handoff (`118.33ms`, `46.01ms`, `2563.9 KB` on 120 files), with no regression from soundness hardening.

## Remaining Issues

- Full test suite retains the exact 4 pre-existing unrelated baseline failures recorded before this milestone (`test_p5_remediation.py:98`, `test_decompiler_control_flow_realworld.py:182`, and two `content_aware_decompile.py` checks in `test_decompiler_examples.py:75` and `test_decompiler_examples.py:115`).

## Next

- none

## Blocked

- none

## Verification

- `python3 -m mlog.metadata` + `diff -q` across `mlog/content_*.py` vs `src/content_*.py` and `mlog.pyi` vs `src/mlog.pyi` / `mlog/__init__.pyi` -> **all synced, exit 0**.
- `python3 -m mypy --no-native-parser --follow-imports=silent --explicit-package-bases mlog/content_dataflow.py mlog/content_analyzer.py mlog/content_validator.py mlog/content_explain.py mlog/content_cache.py mlog/__init__.py tests/content_verification_harness.py tests/test_differential_and_metamorphic.py tests/test_lattice_diagnostic_provenance.py tests/test_property_and_cache_verification.py` -> **Success: no issues found in 10 source files**.
- `PYTHONPATH=. python3 examples/<content_*.py, incremental_analysis.py, ...>` (all 9 content analysis examples) -> **all exited 0**.
- `python3 -m pip wheel . --no-build-isolation --no-deps -w <scratch>/dist` -> **built `mlog_py-0.9.0-py3-none-any.whl` (`405715` bytes)**.
- Targeted content verification suites (12 modules including 3 new verification suites) -> **117/117 OK (`48.124s`)**.
- `python3 run_tests.py --all` -> **`Ran: 1819 | Passed: 1572 | Skipped: 243 | Failures: 2 | Errors: 2`** (`111.07s`; exact 4 pre-existing baseline failures, 0 regressions).
