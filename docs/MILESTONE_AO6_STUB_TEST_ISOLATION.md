# Milestone AO6 — Isolate Generated Stub Test Mutation

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Python `3.14.10`, Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, `mypy 2.4.1` (`--no-native-parser`), `pytest 9.2.0` (`pytest-xdist` not installed)
- **Scope**: Isolate `tests/test_imports_and_stub.py` so no test can overwrite the seven live repository-owned generated `.pyi` stubs during normal or concurrent execution.
- **Outcome**: **`PASS`** — The sole live stub-mutating test (`test_python_m_mlog_metadata_entrypoint`) now executes `python -m mlog.metadata` inside a unique `tempfile.TemporaryDirectory(prefix="mlog_stubs_")` with `cwd=tmpdir` and `PYTHONPATH=root_dir`, verifies all seven generated stubs and LF-exact contents inside the temporary directory, and cleans up unconditionally on exit or failure. Full `run_tests.py --all` now runs **including** `tests/test_imports_and_stub.py` with **`2,213 / 2,213` passing (`0` skipped, `0` failures, `0` errors)** and **zero changes** to SHA-256 hashes, byte sizes, or `st_mtime_ns` timestamps on all seven generated `.pyi` stubs.

---

## 1. Mutation Path Audit

Every file under `mlog/`, `src/`, `tests/`, `tools/`, and `run_tests.py` was audited for writes, copies, renames, unlinks, or subprocess invocations targeting `.pyi` files or `mlog.metadata`.

### 1.1 Production Stub Writer (SSOT)
The **only** code in the repository that writes generated `.pyi` stubs is `mlog/metadata.py:4676-4703` (byte-identical mirror `src/metadata.py:4676-4703`, guarded by `if __name__ == "__main__":`):

| Block | Lines | Condition | Relative Target Path(s) | Generator |
| --- | --- | --- | --- | --- |
| Main stub | `4677-4685` | always; + `os.path.exists("src")` | `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi` | `generate_pyi()` |
| Registry stub | `4687-4693` | always; + `os.path.exists("src")` | `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi` | `generate_registry_pyi()` |
| Content stub | `4695-4701` | always; + `os.path.exists("src/content")` | `mlog/content/__init__.pyi`, `src/content/__init__.pyi` | `generate_content_pyi()` |

All three blocks resolve paths relative to the process current working directory (`cwd`) and open targets with `open(p, "w", encoding="utf-8", newline="")`. No other function in `mlog/metadata.py`, `mlog/content/`, or `mlog/mlog_registry.py` performs file I/O.

### 1.2 All 21 Tests in `tests/test_imports_and_stub.py`

- **20 tests are already non-mutating** (18 pure in-memory or read-only `"r"` stub checks, 1 read-only `python -m mlog --help` check, and 1 already-isolated `test_mypy_typecheck_public_stubs` writing `check_stubs.py` inside `tempfile.TemporaryDirectory(prefix="mlog_mypy_")`).
- **1 test mutated live repository stubs:** `test_python_m_mlog_metadata_entrypoint` (previously lines `518-530`), which executed `[sys.executable, "-m", "mlog.metadata"]` with no `cwd` override, directly opening and overwriting all **7** live generated `.pyi` stubs in the repository root.

### 1.3 Other Test Modules Checked
- `tests/test_milestone_u_compat.py` — read-only comparison against `generate_pyi()`, `generate_registry_pyi()`, and `generate_content_pyi()`.
- `tests/test_packaging_and_wheel.py` — checks wheel contents and writes only inside temporary directories.
- No other test or tool executes `python -m mlog.metadata` or writes `.pyi` files.

---

## 2. Isolation Design & Change Summary

Modified **only** `tests/test_imports_and_stub.py` (`test_python_m_mlog_metadata_entrypoint`, lines `518-571`, `+59 / -17` net lines including existing working-tree AO5–B5 diff; `mlog/metadata.py`, `src/metadata.py`, and all generated `.pyi` stubs remain untouched):

1. Creates an isolated per-invocation directory via `with tempfile.TemporaryDirectory(prefix="mlog_stubs_") as tmpdir:`.
2. Creates empty namespace subdirectories `tmpdir/mlog/content` and `tmpdir/src/content` so all three conditional branches (`os.path.exists("src")` and `os.path.exists("src/content")`) execute against `tmpdir`, exercising all **7** target stub paths.
3. Sets `env = os.environ.copy(); env["PYTHONPATH"] = root_dir` (matching `test_mypy_typecheck_public_stubs`) so the subprocess loads this repository's `mlog` / `src` packages (`0.10.0`) rather than any stale site-packages installation. (Termux currently has a non-editable `mlog-py 0.8.1` installed; without `PYTHONPATH=root_dir`, running with `cwd=tmpdir` would have resolved to `0.8.1` instead of this checkout.) Per PEP 420, regular packages on `PYTHONPATH` take precedence over namespace directories in `cwd`.
4. Invokes `[sys.executable, "-m", "mlog.metadata"]` with `cwd=tmpdir` and `env=env`.
5. Preserves both original assertions (`returncode == 0` and `"Updated mlog stubs successfully"` in combined output).
6. Strengthens coverage by asserting all **7** generated `.pyi` files exist in `tmpdir` and match `generate_pyi()`, `generate_registry_pyi()`, and `generate_content_pyi()` byte-for-byte with `open(..., encoding="utf-8", newline="")` (preserving LF vs CRLF checks and avoiding `UP015`).
7. Guarantees cleanup on pass, assertion failure, or exception via the `TemporaryDirectory` context manager.
8. Guarantees parallel safety because each invocation owns a distinct `mkdtemp`-backed directory.

---

## 3. Stub Integrity & Timestamp Verification

Verified all **7** live generated `.pyi` stubs across SHA-256 hash, byte size, and `st_mtime_ns` (proving the files were not even opened for truncation/rewrite with identical bytes) before and after isolated, parallel, and full-suite runs:

| Generated Stub | SHA-256 (unchanged vs B5 baseline) | Size (B) | `st_mtime_ns` (unchanged) |
| --- | --- | ---: | --- |
| `mlog.pyi` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` | `68802` | `1798129859818333585` |
| `mlog/__init__.pyi` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` | `68802` | `1798129859818333585` |
| `src/mlog.pyi` | `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e` | `68802` | `1798129859818333585` |
| `mlog/mlog_registry.pyi` | `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33` | `18809` | `1798129859818333585` |
| `src/mlog_registry.pyi` | `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33` | `18809` | `1798129859818333585` |
| `mlog/content/__init__.pyi` | `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf` | `42988` | `1798129859826333585` |
| `src/content/__init__.pyi` | `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf` | `42988` | `1798129859826333585` |

Hand-maintained `.pyi` stubs (`4`) and pre-existing `build/lib/` copies (`2`) also matched their B5 SHA-256 hashes unchanged:
- `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`: `8efb5112dff87d8d87fe0da39317025a49efee9f793c209108ba20803d18c217`
- `mlog/decompiler/__init__.pyi`, `src/decompiler/__init__.pyi`: `c228848e317f5e92e129acc0b3bb486f3261dae090dba91367884a0ad78ae911`
- `build/lib/mlog/__init__.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
- `build/lib/mlog/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`

---

## 4. Validation Results

| Check | Command / Method | Result |
| --- | --- | --- |
| Isolated stub test run | `env -u PYTHONPATH python -m unittest -v tests.test_imports_and_stub` | **`21 / 21 OK`** (`4.337s`); `7/7` SHA-256 + `st_mtime_ns` + size unchanged; `0` temp leaks |
| Concurrent / parallel run | `4` concurrent `unittest` subprocesses (`ThreadPoolExecutor(max_workers=4)`) running `tests.test_imports_and_stub` simultaneously | **`4/4` workers exit `0`** (`4.616s`, `5.113s`, `4.772s`, `5.209s`; **`84/84` test executions OK**); `7/7` SHA-256 + `st_mtime_ns` + size unchanged; `0` temp leaks |
| Cleanup on forced failure | Mocked `assertIn` raising `AssertionError("forced failure")` inside `test_python_m_mlog_metadata_entrypoint` | **`OK`** — created and removed `mlog_stubs_2gll63ez`; `0` temp leaks |
| Full safe suite (now incl. `tests/test_imports_and_stub.py`) | `env -u PYTHONPATH python run_tests.py --all` | **`2,213 / 2,213 PASSED`** (`195.74s`, `0` skipped, `0` failures, `0` errors; exact `2,192 + 21`), `7/7` SHA-256 + `st_mtime_ns` + size unchanged, `0` temp leaks |
| Ruff (modified file) | `ruff check tests/test_imports_and_stub.py` | exit `0`, **`All checks passed!`** |
| Ruff (selected rules, modified file) | `ruff check --select UP006,UP035,I001,F401 tests/test_imports_and_stub.py` | exit `0`, **`All checks passed!`** |
| Ruff (repo-wide statistics) | `ruff check . --statistics` | exit `1`, **`1`** error (`PLR1716` only, excluded & untouched) |
| Ruff (`I001`) | `ruff check . --select I001` | exit `0`, **`All checks passed!`** |
| `isort` | `isort --check-only .` | exit `0`, **`Skipped 12 files`** |
| `git diff --check` | `git diff --check` | exit `0` |
| Python 3.9 AST | `ast.parse(..., feature_version=(3, 9))` on `tests/test_imports_and_stub.py` | **`OK`** |
| `mypy` (modified file) | `mypy --no-native-parser --no-incremental --follow-imports=silent --explicit-package-bases tests/test_imports_and_stub.py` | exit `0`, **`Success: no issues found in 1 source file`** |
| Mirror parity | `mlog/` vs `src/` byte compare | `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50` (`48` identical, `2` expected diffs), `ENTRY_EQ=True` |
| Public API | `mlog.__all__` and `mlog/__init__.py` lines 11/105/209 | `150` sorted symbols; `_cli_print = builtins.print`, `_rt_print as print`, `__all__ = sorted(MLOG_EXPORTS)` |

*Note on `ruff` invocation:* An initial exploratory command passed `--select ...,UP015 -- tests/test_imports_and_stub.py`, which evaluated the non-default `UP015` rule across `.` (100 pre-existing findings, none in the edited hunk). Re-running `ruff check tests/test_imports_and_stub.py` and `ruff check --select UP006,UP035,I001,F401 tests/test_imports_and_stub.py` both exited `0` (`All checks passed!`).

---

## 5. Remaining Limitations & Caveats

1. **No built-in parallel test runner:** Neither `run_tests.py` nor the local Termux environment provides `pytest-xdist`. Parallel safety was validated directly by launching `4` concurrent `tests.test_imports_and_stub` subprocesses simultaneously.
2. **CLI entrypoint contract unchanged:** `python -m mlog.metadata` still writes relative to `cwd` when invoked manually by developers to regenerate live stubs (expected SSOT behavior). AO6 isolates the test suite without modifying `mlog/metadata.py` or `src/metadata.py`.
3. **Environment caveats (unchanged from B5):**
   - Local Termux Python is `3.14.10` (Python 3.9 compatibility verified statically via `ast.parse(..., feature_version=(3, 9))`).
   - Termux `mypy 2.4.1` requires `--no-native-parser`.
   - Non-editable `mlog-py 0.8.1` is installed in Termux site-packages; AO6 explicitly sets `PYTHONPATH=root_dir` in the isolated subprocess to prevent shadowing.
4. **Excluded / deferred items (unchanged):**
   - `PLR1716` (`1`) at `tests/corpus/control_flow/short_circuit_ladder.py:6` remains untouched.
   - Latent B017 `message`/`cutscene` cases and B3 §4.7 citation inaccuracy remain separate.

---

## 6. Git Status & Boundary Confirmation

- `HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`)
- `STAGED=0` (`git diff --cached` empty).
- `AGENTS.md`: untouched (`0` diff lines).
- `../Mindustry`: untouched (`0` status lines).
- All `7` generated `.pyi` stubs: untouched (identical SHA-256, size, and `st_mtime_ns`).
- Pre-report `git status --short`: `237` entries (`227 M`, `10 ??`); with this report: `238` entries (`227 M`, `11 ??`).
- No stage, commit, push, tag, release, or upload was performed.

---

## 7. Final Verdict

**`PASS`** — `tests/test_imports_and_stub.py` is fully isolated from live generated `.pyi` stubs, concurrency-safe, cleanup-verified on failure, strengthened to assert all seven generated outputs and LF-exact contents in a temporary directory, and the complete `run_tests.py --all` suite now passes **`2,213 / 2,213`** (`0` skipped, `0` failures, `0` errors) with all seven stub SHA-256 hashes, sizes, and `st_mtime_ns` timestamps completely unchanged.
