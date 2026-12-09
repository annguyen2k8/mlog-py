# Task handoff

- **Updated**: 2026-12-09
- **Agent**: Antigravity / Gemini 4 Hydrogen (Medium)
- **Status**: done
- **Goal**: Build an immutable Provenance DAG & Explainability layer (`ProvenanceKind`, `ExplanationStep`, `InferenceExplanation`, `DiagnosticExplanation`, `AnalysisTrace`, `explain_inference`, `explain_diagnostic`, `build_analysis_trace`, and `--explain` CLI) for `mlog-py` without re-parsing or duplicating large chains.

## Done

- **Provenance DAG (`mlog/content_dataflow.py`, synced to `src/content_dataflow.py`)**:
  - Extended `ContentReferenceLocation` with optional `end_line` and `end_column` spans.
  - Added `ProvenanceKind` and immutable `ExplanationStep` forming a shared causal DAG across direct references, enum lookups, assignments, aliases, container literals/unpacking/indexing, integer/string lookups, function `argument_propagation`, `branch_join` (with per-candidate `candidate_sources`), dynamic/mutation/loop kills, uninitialized references, and `.mlog` register/jump tracking.
  - Attached `provenance: Optional[ExplanationStep]` to `ContentInferenceRecord` and added `explain: bool = False` to `AnalysisOptions`.
- **Explainability API (`mlog/content_explain.py`, synced to `src/content_explain.py`)**:
  - Added `InferenceExplanation`, `DiagnosticExplanation`, `AnalysisTrace`, `explain_inference()`, `explain_diagnostic()`, and `build_analysis_trace()`.
  - Flattens causal provenance DAGs on demand without re-running parser/analyzer and preserves candidate origins for ambiguous results.
- **Analyzer, Validator, CLI & Stubs (`mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/__init__.py`, `mlog/metadata.py`, synced to `src/`)**:
  - Added `inference_records: Tuple[ContentInferenceRecord, ...]` on `ContentDiagnostic` and linked diagnostics to inferences via `_attach_inference_records`.
  - Added `.trace()`, `.explain()`, `.explain_diagnostic()`, and `include_explanations: bool = False` on `to_dict`/`to_json`/`to_markdown` (default outputs unchanged).
  - Added `--explain` CLI flag to `mlog analyze` and `mlog validate` and regenerated `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`.
- **Tests, Examples & Docs**:
  - Added `tests/test_content_explain.py` (10 tests covering direct refs, multi-level aliases, no-fabrication checks, reassignment/mutation/loop kills, lookup & function arg propagation, branch join candidate origins, `.mlog` register & jump provenance, diagnostic links without re-parsing, determinism, backward compatibility, CLI `--explain`, and `mypy`).
  - Added `examples/explainable_analysis.py` and updated `README.md` and `examples/README.md`.

## Known Limitations

- `explain_diagnostic` on relationship diagnostics not tied to a specific dataflow call argument (e.g. `MLOG-C013`/`MLOG-C015` planet conflicts or `MLOG-C020`..`C024` notes) explains the Mindustry rule and links matching `ContentInferenceRecord`s when `dataflow=True`, rather than fabricating variable chains that did not exist.
- Interprocedural provenance tracks direct module-level function calls within the same file; dynamic/recursive calls or cross-file Python imports remain conservatively `UNRESOLVED`.

## Next

- none

## Blocked

- none

## Verification

- `python -m mlog.metadata`: regenerated identical `mlog.pyi`, `mlog/__init__.pyi`, and `src/mlog.pyi`.
- `python -m mypy --no-native-parser --follow-imports=silent mlog/__init__.pyi` and `python -m mypy --no-native-parser --follow-imports=silent mlog/content_dataflow.py mlog/content_explain.py mlog/content_validator.py mlog/__init__.py`: exited 0, 0 mypy issues.
- `PYTHONPATH=. python examples/explainable_analysis.py`: exited 0; verified causal provenance chains and diagnostic links.
- `python -m unittest tests.test_content_explain tests.test_content_dataflow tests.test_content_validator tests.test_project_analyzer tests.test_content_analyzer tests.test_content_aware_decompiler tests.test_content_dsl_integration tests.test_imports_and_stub tests.test_packaging_and_wheel -v`: **84 tests, OK** (including `mypy`, clean-wheel install, and stub sync checks; `pyright` binary not installed in this Termux environment so Pyright CLI checks were skipped).
