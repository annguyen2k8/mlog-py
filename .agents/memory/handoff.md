# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini 4 Hydrogen (High)
- **Status**: done
- **Goal**: Harden incremental project analysis & validation caching (`mlog/content_cache.py`, analyzer/validator/CLI integration) for multi-process safety, crash recovery, payload integrity, and backend performance/evaluation.

## Done

- **Cross-Process Safety & File Locking (`mlog/content_cache.py`, synced to `src/content_cache.py`)**:
  - Implemented `_CrossProcessLock` combining per-directory in-process `threading.RLock`, thread-local re-entrancy tracking (preventing intra-thread deadlocks on Windows `msvcrt` and disallowing `LOCK_SH -> LOCK_EX` upgrades), and OS-level cross-process file locking (`fcntl.flock` with `LOCK_SH` reads / `LOCK_EX` writes on POSIX; `msvcrt.locking` on Windows) with bounded `lock_timeout` (default `10.0s`).
  - Lockfile (`.mlog_cache.lock`) inode is never unlinked (including during `.clear()`), preventing lock-inode split races.
  - Added graceful fallback when OS locking is unavailable (`ENOSYS`/`ENOLCK`/`EOPNOTSUPP`) or `cache_dir` is read-only (`EACCES`/`EPERM`/`EROFS`).
- **Crash Recovery & Cryptographic Integrity**:
  - Bumped `CACHE_SCHEMA_VERSION = 2` (safely invalidating/ignoring incompatible `schema_version = 1` caches) and expanded `compute_registry_fingerprint()` to cover enum entry tokens and builtin/senseable property counts.
  - Added SHA-256 envelope checksum (`payload_sha256`) binding header metadata (`schema_version`, `analyzer_version`, `mindustry_version`, `kind`, `digest`, `file_key`) and payload bytes, plus strict type/bounds/DAG validation in `deserialize_dependency_report` and `deserialize_validation_report` (zero `pickle`, rejects negative indices / out-of-bounds references / unknown enums / tampered fields).
  - Hardened `_atomic_write_bytes` using `tempfile.mkstemp(..., prefix=".<name>.tmp.<pid>.", suffix=".part")`, bounded `os.replace` retry on transient `PermissionError`, and orphan `.tmp.*` cleanup + self-healing `index.json` rebuild/reconciliation under `LOCK_EX`.
  - Restricted `.clear()` to library-managed filename patterns (`<64-hex>.json`, `<24-hex>.json`, `index.json`, `cache.sqlite3*`, managed `.tmp.*`), never deleting unrelated user files.
- **Performance Optimization & Opt-in SQLite Evaluation (`mlog/content_cache.py`, `mlog/content_analyzer.py`, `mlog/content_validator.py`, `mlog/__init__.py`)**:
  - Eliminated O(N^2) `index.json` rewrites via `AnalysisCache.batch()` context manager flushing entries + index + snapshot in a single atomic transaction per `analyze_project()` / `validate_project()` run.
  - Replaced pure-Python `json.dump()` streaming with single-pass `json.dumps()` + byte-slice `sha256` verification, cached Enum/ContentDef lookup tables in deserializers, and deduplicated `validation` cache entries via `analysis_digest` linking (`_serialize_validation_compact` / `_deserialize_validation_compact`).
  - Added opt-in `backend="sqlite"` (`CacheOptions(persist=True, backend="sqlite")` and CLI `--cache-backend {json,sqlite}`, default `"json"`), using SQLite WAL mode with `PRAGMA busy_timeout`, `mode=ro` -> `mode=ro&immutable=1` read-only fallback, and corrupt-DB recovery.
- **Tests, Docs & Stubs**:
  - Expanded `tests/test_content_cache.py` to 11 deterministic/stress tests covering: multi-process concurrent reads/writes (same key & distinct keys), concurrent `clear()`/`invalidate()`, checksum & schema tampering, v1 incompatibility, orphan `.tmp.*.part` crash recovery, read-only `cache_dir`, `ENOSPC`, lock timeout, unsupported locking fallback, 6 incremental add/modify/remove cycles, provenance DAG preservation, and CLI flags (`--cache-backend sqlite`).
  - Updated `README.md` and `examples/incremental_analysis.py`.
  - Regenerated identical `mlog.pyi`, `mlog/__init__.pyi`, and `src/mlog.pyi`.

## Backend Evaluation & Benchmarks (Termux, `AnalysisOptions(dataflow=True, explain=True)`)

- **Before hardening (`n=100, lines_block=25`, ~10k lines)**:
  - `uncached`: `1879ms` | `json_cold`: `6310.70ms` | `json_warm`: `2822.59ms` | `json_1file`: `3066.99ms` | `disk`: `17830.4KB`
- **After hardening (`n=20, lines_block=3`)**:
  - `uncached`: `105.34ms`
  - `memory LRU`: `cold=74.89ms`, `warm=12.38ms`, `1-file=17.73ms`, `25%-mod=36.28ms`, `peak_mem=439.6KB`
  - `json`: `cold=140.86ms`, `warm=92.67ms`, `1-file=256.40ms`, `25%-mod=108.26ms`, `disk=308.7KB`, `peak_mem=760.5KB`, `inv=5.43ms`, `clr=9.08ms`
  - `sqlite`: `cold=143.99ms`, `warm=100.02ms`, `1-file=97.17ms`, `25%-mod=114.96ms`, `disk=340.0KB`, `peak_mem=801.1KB`, `inv=19.34ms`, `clr=18.78ms`
- **After hardening (`n=100, lines_block=3`)**:
  - `uncached`: `408.70ms`
  - `memory LRU`: `cold=416.05ms`, `warm=41.69ms`, `1-file=43.79ms`, `25%-mod=122.95ms`, `peak_mem=1663.7KB`
  - `json`: `cold=689.03ms`, `warm=394.54ms`, `1-file=599.58ms`, `25%-mod=825.15ms`, `disk=1520.3KB`, `peak_mem=2827.2KB`, `inv=16.75ms`, `clr=43.80ms`
  - `sqlite`: `cold=835.20ms`, `warm=420.80ms`, `1-file=465.10ms`, `25%-mod=598.68ms`, `disk=1588.0KB`, `peak_mem=2718.8KB`, `inv=10.32ms`, `clr=16.74ms`
- **After hardening (`n=100, lines_block=25`)**:
  - `uncached`: `2956.68ms`
  - `memory LRU`: `cold=2721.97ms`, `warm=66.71ms` (~44x faster), `1-file=90.04ms`, `25%-mod=857.78ms`, `peak_mem=11249.3KB`
  - `json`: `cold=2941.52ms` (2.15x faster than before), `warm=2295.43ms`, `1-file=1930.37ms`, `25%-mod=3364.73ms`, `disk=11212.4KB` (-37%), `peak_mem=19808.0KB`, `inv=16.15ms`, `clr=48.42ms`
  - `sqlite`: `cold=4109.43ms`, `warm=2299.34ms`, `1-file=3461.28ms`, `25%-mod=5839.88ms`, `disk=11520.0KB`, `peak_mem=19847.7KB`, `inv=54.23ms`, `clr=67.47ms`
- **Multi-Process Concurrency (4 workers)**:
  - `json`: 4-proc disjoint write `1757.08ms`, 4-proc warm read `788.41ms` (40/40 hits in all 4 processes)
  - `sqlite`: 4-proc disjoint write `709.76ms` (~2.5x faster), 4-proc warm read `964.49ms` (40/40 hits in all 4 processes)
- **Backend conclusion**: Keep In-memory LRU for long-lived in-process runs, Hardened JSON as the default persistent backend (fastest single-process large-file cold writes, faster parallel `LOCK_SH` reads, portable without `-wal`/`-shm`), and SQLite WAL as opt-in (`backend="sqlite"` / `--cache-backend sqlite`) for multi-process write-heavy sharing and fast `clear()` on large caches.

## Known Limitations

- For large files with `explain=True`, Python `ExplanationStep` / `ContentReferenceLocation` object construction dominates warm disk read time (~2.3s vs ~3.0s uncached on `n=100, lines_block=25`).
- File-level cache keys include `display_path` to preserve exact `ContentReferenceLocation.filename`, so renames are treated as remove + add.
- On filesystems without OS locking (`ENOSYS`/`ENOLCK`/`EOPNOTSUPP`), `AnalysisCache` falls back to atomic `os.replace` + SHA-256 verification (`locking_supported=False`).
- `pyright` CLI is not installed in this Termux environment, so Pyright verification tests skip while `mypy` passes.

## Next

- none

## Blocked

- none

## Verification

- `python3 -m mlog.metadata && diff -u mlog.pyi mlog/__init__.pyi && diff -u mlog.pyi src/mlog.pyi`: identical stubs.
- `python3 -m mypy --no-native-parser --follow-imports=silent mlog/__init__.pyi` and `python3 -m mypy --no-native-parser --follow-imports=silent mlog/content_cache.py mlog/content_validator.py mlog/__init__.py examples/incremental_analysis.py`: 0 issues (`mlog/content_analyzer.py` has 3 pre-existing stub missing-attribute warnings on `mlog_registry.pyi`).
- `PYTHONPATH=. python3 examples/incremental_analysis.py`: exited 0.
- `python3 run_tests.py --all`: Ran 1767 tests, Passed 1520, Skipped 243 (JVM harness unavailable / optional), 4 pre-existing unrelated failures/errors (`test_p5_remediation` hardcoded `D:\...` path, `test_decompiler_control_flow_realworld`, `test_decompiler_examples` x2).
- Focused content/cache/packaging suite (`tests.test_content_cache` + content + stubs + wheel): verified separately below.
