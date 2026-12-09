# Task handoff

- **Updated**: 2026-12-09
- **Agent**: Antigravity / Gemini 4 Hydrogen (Medium)
- **Status**: done
- **Goal**: Build a correctness-first Incremental Project Analysis & Layered Caching system (`AnalysisCache`, `CacheOptions`, `CacheStats`, `analyze_project(..., cache=...)`, `validate_project(..., cache=...)`, and `--cache` / `--no-cache` / `--clear-cache` / `--cache-stats` CLI) for `mlog-py`.

## Done

- **Layered Cache (`mlog/content_cache.py`, synced to `src/content_cache.py`)**:
  - Implemented `AnalysisCache` with two storage modes: bounded LRU in-memory cache and optional atomic JSON persistent cache (`os.replace`, `schema_version=1`, no `pickle`).
  - Cache key incorporates `CACHE_SCHEMA_VERSION`, `ANALYZER_CACHE_VERSION`, `MINDUSTRY_VERSION`, `compute_registry_fingerprint()`, `kind` (`analysis` vs `validation`), `file_key`, UTF-8 content SHA-256 (never mtime/size alone), extension, mode, `dataflow`, and `explain`.
  - Added lossless JSON serialization/deserialization for `ContentDependencyReport`, `ContentValidationReport`, `ContentInferenceRecord`, and deduplicated `ExplanationStep` provenance DAGs (`_serialize_step_table` / `_deserialize_step_table`).
  - Added corrupt/stale cache recovery, LRU eviction (`max_entries`, `max_disk_entries`), `.invalidate()`, `.clear()`, and snapshot diffing (`added_files`, `modified_files`, `removed_files`, `unchanged_files`).
- **Analyzer, Validator & CLI Integration (`mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/__init__.py`, `mlog/metadata.py`, synced to `src/`)**:
  - Added `.mlog_cache` to `DEFAULT_EXCLUDE_DIRS`.
  - Refactored `validate_project` to reuse `analyze_project`'s per-file `ContentDependencyReport` via `_analyze_project_internal` and `_validate_from_dependency_report`, eliminating redundant double-analysis per file.
  - Added `cache: Optional[Union[bool, AnalysisCache, CacheOptions]] = None` to `analyze_project()` and `validate_project()`, plus `cache_stats: Optional[CacheStats] = None` on `ProjectContentReport` and `ProjectValidationReport` (excluded from default JSON/Markdown unless `include_cache_stats=True` so incremental output matches full analysis byte-for-byte).
  - Added `--cache`, `--no-cache`, `--clear-cache`, `--cache-dir`, and `--cache-stats` flags to `mlog analyze` and `mlog validate` (disabled by default to preserve CLI behavior).
  - Regenerated identical `mlog.pyi`, `mlog/__init__.pyi`, and `src/mlog.pyi`.
- **Tests, Examples & Docs**:
  - Added `tests/test_content_cache.py` (6 tests covering cold miss/warm hit, same-size byte edits, add/delete/rename, option & registry fingerprint isolation, cross-process persistent JSON cache with provenance DAG preservation, corrupt cache recovery, eviction, `clear()` safety, CLI flags, and `mypy`).
  - Added `examples/incremental_analysis.py` and updated `README.md` and `examples/README.md`.

## Benchmarks (Termux, `AnalysisOptions(dataflow=True, explain=True)`)

- **Baseline before refactor**: `n=20`: `analyze=36.15ms`, `validate=65.47ms`; `n=100`: `analyze=126.07ms`, `validate=363.66ms` (due to redundant re-analysis in `validate_project`).
- **After single-pass + layered cache (`n=20`)**:
  - `full_analyze=38.32ms`, `full_validate=38.69ms`
  - `mem_cold=43.03ms`, `mem_warm=17.22ms`, `mem_1file=14.23ms` (19 hits, 1 miss)
  - `disk_cold=245.79ms`, `disk_warm=69.42ms` (`206.9KB` total disk footprint)
- **After single-pass + layered cache (`n=100`)**:
  - `full_analyze=159.39ms`, `full_validate=185.24ms` (~1.96x faster uncached validation)
  - `mem_cold=199.54ms`, `mem_warm=36.23ms` (~5.1x faster), `mem_1file=39.49ms` (99 hits, 1 miss, ~4.7x faster)
  - `disk_cold=1491.10ms`, `disk_warm=337.31ms` (`1064.7KB` total disk footprint)

## Known Limitations

- Persistent JSON cache incurs atomic file-write and JSON-parse I/O overhead on flash storage, making it slower than uncached in-memory parsing for small files on Termux (~100 small files: `337ms` warm disk vs `185ms` full uncached, though `36ms` with in-memory `AnalysisCache`).
- File-level cache keys include relative `display_path` to preserve accurate `ContentReferenceLocation.filename`, so renaming a file treats it as remove + add rather than reusing the old path's entry.
- Persistent index (`index.json`) updates use atomic write-replace per miss and assume single-writer CLI/process access at a time (no cross-process file lock).

## Next

- none

## Blocked

- none

## Verification

- `python -m mlog.metadata`: regenerated identical `mlog.pyi`, `mlog/__init__.pyi`, and `src/mlog.pyi`.
- `python -m mypy --no-native-parser --follow-imports=silent mlog/__init__.pyi` and `python -m mypy --no-native-parser --follow-imports=silent mlog/content_cache.py mlog/content_validator.py mlog/__init__.py examples/incremental_analysis.py`: exited 0, 0 mypy issues.
- `PYTHONPATH=. python examples/incremental_analysis.py`: exited 0.
- `python -m unittest tests.test_content_cache tests.test_content_explain tests.test_content_dataflow tests.test_content_validator tests.test_project_analyzer tests.test_content_analyzer tests.test_content_aware_decompiler tests.test_content_dsl_integration tests.test_imports_and_stub tests.test_packaging_and_wheel -v`: **90 tests, OK** (`75.859s`, including `mypy`, clean-wheel install, and stub sync checks; `pyright` binary not installed in this Termux environment so Pyright CLI checks were skipped).
