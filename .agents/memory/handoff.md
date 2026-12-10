# Task handoff

- **Updated**: 2026-12-10
- **Agent**: Antigravity / Gemini 4 Hydrogen (High)
- **Status**: done
- **Goal**: Optimize Provenance DAG deserialization, memory footprint, and traversal for cached incremental analysis (`dataflow=True, explain=True`), fix `mypy` stub gaps in `mlog_registry.pyi`, and verify full baseline compatibility.

## Done

- **Lazy Provenance DAG Reconstruction & Structural Sharing (`mlog/content_dataflow.py`, `mlog/content_cache.py`, `mlog/content_explain.py`, synced to `src/`)**:
  - Added `_LazyProvenanceDescr` non-data descriptor and `_lazy_provenance` slot/field on `ContentInferenceRecord` (`dataclasses.field(default=None, repr=False, compare=False)`), preserving 100% dataclass API, `==`, `hash()`, `repr()`, immutability (`FrozenInstanceError`), and thread safety while deferring `ExplanationStep` construction until `rec.provenance` / `explain_inference()` / `explain_diagnostic()` / `trace()` / `include_explanations=True` is accessed.
  - Implemented `_LazyStepTable` (`__slots__`) with iterative post-order DFS DAG materialization (preventing `RecursionError` on 1,150+ step alias chains), shared per-node memoization (`is` identity preserved across records referencing common ancestors), per-file `ContentReferenceLocation` interning, and strict DAG bounds/acyclic validation (`0 <= idx < row_idx`).
  - Made `_flatten_steps()` (`mlog/content_explain.py`) and `_serialize_step_table()` (`mlog/content_cache.py`) iterative with O(1) fast paths for 1-step and 2-step provenance chains.
- **Compact Split Cache Encoding (`split-v1` under `CACHE_SCHEMA_VERSION = 2`)**:
  - Kept `CACHE_SCHEMA_VERSION = 2` (cache keys unchanged) and added `"encoding": "split-v1"` separating compact array-encoded `core` (`filenames` string pool + compact location/record arrays) from raw `prov` JSON bytes, both verified in C speed via `_split_entry_checksum` (SHA-256).
  - Warm reads parse ONLY `core` (leaving `prov` as raw bytes until explanation access) in both JSON and SQLite backends, while maintaining full backward compatibility with legacy v2 `"data"` envelopes.
  - Replaced `Path.exists()`/`Path` allocations in `_CrossProcessLock._acquire_os_lock()` and `_JsonDiskBackend.read_entry_raw()` with direct `os.path` + `open()` calls.
- **Typing & Registry Stub Sync (`mlog/metadata.py`, synced to `src/metadata.py`)**:
  - Added `BUILTIN_CONSTANTS`, `SENSEABLE_PROPERTIES`, and `SENSEABLE_PROPERTIES_PRIVILEGED` to `generate_registry_pyi()`, eliminating all 3 pre-existing `mypy` errors in `mlog/content_analyzer.py`.
- **Tests & Docs (`tests/test_content_cache.py`, `README.md`)**:
  - Expanded `tests/test_content_cache.py` to 12 tests covering lazy materialization (`0` steps built before access), structural DAG sharing (`is` identity), branch joins/ambiguous/unresolved/diagnostic links, 1,150-step deep alias chains, multi-thread concurrent lazy materialization, corrupt DAG rejection, and legacy v2 `"data"` backward compatibility.
  - Updated `README.md` with post-optimization cache metrics.

## Benchmarks (Termux, `AnalysisOptions(dataflow=True, explain=True/False)`)

- **Before (`9b64fb6`, `n=100, lines_block=25`, ~10k lines, `explain=True`)**:
  - `uncached`: `2956.68ms`
  - `json_warm`: `2295.43ms` (`disk=11212.4KB`, `peak_mem=19808.0KB`), `sqlite_warm`: `2299.34ms` (`disk=11520.0KB`, `peak_mem=19847.7KB`), `sqlite_cold`: `4109.43ms`
- **After (`n=20, lines_block=3`)**:
  - `explain=False`: `uncached=66.21ms`, `json_cold=113.82ms (127.1KB)`, `json_warm=64.07ms`, `sqlite_warm=54.04ms`, `ExplanationStep=0 -> 1 -> 360`, `RAM lazy peak=541.1KB -> after_trace=589.7KB`
  - `explain=True`: `uncached=57.23ms`, `json_cold=108.99ms (127.1KB)`, `json_warm=38.31ms`, `sqlite_warm=56.66ms`, `explain_1=0.33ms`, `trace_all=16.61ms`, `RAM lazy peak=540.7KB -> after_trace=589.6KB`
- **After (`n=100, lines_block=3`)**:
  - `explain=True`: `uncached=279.86ms`, `json_cold=517.20ms (634.3KB)`, `sqlite_cold=532.54ms (748.0KB)`, `json_warm=198.08ms` (~2.0x faster), `sqlite_warm=206.65ms`, `explain_1=0.37ms`, `trace_all=69.85ms`, `ExplanationStep=0 -> 1 -> 1800`, `RAM lazy peak=1604.1KB -> after_trace=2625.6KB`
- **After (`n=100, lines_block=25`, ~10k lines)**:
  - `explain=False`: `uncached=1798.10ms`, `json_cold=2387.28ms (4189.7KB)`, `json_warm=472.09ms`, `sqlite_warm=528.61ms`, `explain_1=2.32ms`, `trace_all=609.42ms`, `ExplanationStep=0 -> 1 -> 15000`, `RAM lazy peak=8677.8KB -> after_trace=17308.6KB`
  - `explain=True`: `uncached=1762.79ms`, `json_cold=2436.32ms (4189.7KB, -62.6%)`, `sqlite_cold=2354.18ms (4508.0KB, -60.9%)`, `json_warm=594.32ms` (**3.86x faster**), `sqlite_warm=502.97ms` (**4.57x faster**), `explain_1=1.95ms`, `trace_all=578.56ms` (full warm+trace `1172.88ms` vs `2516ms` before = **2.15x faster**), `to_json(exp)=167.63ms` (vs `403.26ms` before), `RAM lazy peak=8677.6KB` (**-56.2%**) `-> after_trace=17308.3KB`
  - **5-stage breakdown (`n=100, lines=25, explain=True`)**: `disk=12.13ms` | `sha_hdr=23.67ms` | `core+val_decode=288.34ms` | `DAG=0ms (lazy)` / `~350ms` inside `trace_all (578.56ms)`

## Known Limitations

- On `split-v1` cache entries with a valid forged checksum and a corrupted `prov` DAG, DAG validation occurs lazily when `rec.provenance` / `explain_*()` / `trace()` is accessed (raising `ValueError`); unmodified disk corruption is still caught immediately at cache-read time by `payload_sha256`.
- `ContentReferenceLocation` and `ExplanationStep` retain `@dataclass(frozen=True)` without `slots=True` to preserve Python 3.9 compatibility (`pyproject.toml`) and `mypy` stability; internal `_LazyStepTable` uses `__slots__`.
- 4 pre-existing full-suite failures remain unrelated to caching (`test_p5_remediation.py:97` hardcoded `D:\Anzuno\...` Windows path, `test_decompiler_control_flow_realworld.py:172` external Termux file, `test_decompiler_examples.py:75,115` host-Python `content_aware_decompile.py`).
- `pyright` CLI is not installed on Termux.

## Next

- none

## Blocked

- none

## Verification

- See final verification runs in the current commit (`mypy`, stubs, 95-test content/wheel suite, `run_tests.py --all`).
