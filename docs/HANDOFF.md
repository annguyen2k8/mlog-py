# Handoff: Milestone AE — Pre-commit Review of Milestone AD Complete (`mlog-py` `0.10.0`)

- **Updated**: 2026-12-24
- **Status**: **Reviewed & ready for commit authorization** (all 4 CI root causes from run `51555887111` fixed, Milestone AE review found and fixed 2 substantive defects in AD3/AD4, and all checks re-verified; changes intentionally left **uncommitted and unpushed**).
- **Local HEAD / Remote HEAD (`origin/main`)**: **`c714e3c`** (`c714e3c47989a0c74d273a74c3547b764bd22354`, unchanged AC commits `f085251`, `1ef2ed3`, `c714e3c`)
- **Version Strings**: **`0.10.0`** (no tags created, no GitHub Release, no PyPI upload)
- **Reports**: [`docs/MILESTONE_AD_COMPAT_REMEDIATION.md`](MILESTONE_AD_COMPAT_REMEDIATION.md) | [`docs/MILESTONE_AB_CI_REMEDIATION.md`](MILESTONE_AB_CI_REMEDIATION.md) | [`docs/MILESTONE_AA_REMOTE_CI.md`](MILESTONE_AA_REMOTE_CI.md)

---

## 1. Summary of Changes (Uncommitted)

1. **AD1 — `mypy 2.5.0` union narrowing** (`mlog/content_explain.py`, `src/content_explain.py`, `tests/test_content_explain.py`):
   - Replaced `hasattr(...)` checks in `build_analysis_trace()` with local imports and explicit `isinstance(...)` narrowing using distinct loop variables (`f_val_rep`, `f_dep_rep`).
   - Removed two `# type: ignore[union-attr]` comments; runtime behavior and public API unchanged.
   - Added `test_build_analysis_trace_all_report_variants` covering all 4 report types.
   - AE review: no defects found.
2. **AD2 — Python 3.9 dataclass `slots=True` tests** (`tests/test_milestone_f_frontend_perf.py`, `tests/test_milestone_j_lowering.py`, `tests/test_milestone_t_perf.py`):
   - Preserved all `__slots__` / absent-`__dict__` checks on `sys.version_info >= (3, 10)`.
   - On Python `3.9`, verified `dataclasses.is_dataclass(...)` and core runtime behavior without requiring slots.
   - AE review: no defects found; Python `3.9` branches executed directly and passed (`AD2_PY39_BRANCHES_OK`).
3. **AD3 — Python 3.9 stdlib module detection** (`src/content_dataflow.py`, `mlog/content_dataflow.py`, `tests/test_cross_module_interprocedural.py`):
   - Added `_discover_stdlib_modules_from_filesystem()` and `_discover_stdlib_modules()` using `sys.stdlib_module_names` on `3.10+` and pure-metadata discovery (`sys.builtin_module_names`, `sysconfig` `stdlib`/`platstdlib`, `lib-dynload`, Windows `DLLs`, excluding `site-packages`/`dist-packages`/`purelib`/`platlib`) on `3.9`.
   - **AE fix**: switched path normalization from `os.path.abspath` to `os.path.realpath` (excluding symlink aliases to `purelib`/`platlib` and deduplicating symlinked stdlib dirs) and moved `try ... except OSError: continue` inside both `for entry in entries:` loops so a single unreadable/looping symlink cannot abort scanning siblings.
   - Expanded `test_stdlib_module_detection_and_py39_fallback` with symlink alias, symlink loop, and missing-directory degradation checks.
4. **AD4 — `mypy 1.19.1` `Array` overload typing** (`mlog/beta/__init__.pyi`, `src/beta/__init__.pyi`, `tests/test_imports_and_stub.py`):
   - Replaced `class Array(Generic[T])` stub (and 3 `# type: ignore[misc]` comments) with `_SpecializedArray(Generic[T])`, `_ArrayFactory`, and `Array: _ArrayFactory`. Runtime `mlog/beta/__init__.py` untouched.
   - **AE fix**: restored `default: T` inference and added `dtype: Type[T]` overloads before the `Any` fallbacks in `_ArrayFactory.__call__`, eliminating silent broadening of `Array(2, 1.5)`, `Array(size=2, default=1.5)`, `Array(size=2, block=None, default=1.5)`, and `Array(size=4, block=opt_blk, default=1.5)` to `Any`.
   - Expanded `test_mypy_typecheck_public_stubs` for positional, keyword, explicit-dtype, optional-block, untyped, and inferred `Array(...)` overloads.
5. **Documentation**: Added `docs/MILESTONE_AD_COMPAT_REMEDIATION.md`; updated `docs/HANDOFF.md` and `.agents/memory/handoff.md` with AE findings and post-fix verification.

---

## 2. Verification Results (Post-AE Fixes)

- **Local env**: Python `3.14.10`, `mypy 2.4.1`; scratch venvs for `mypy 2.5.0` and `mypy 1.19.1` (not in repo).
- `mypy 1.19.1 --python-version 3.9` (`content_explain.py`, `examples/explainable_analysis.py`, `mlog/beta/__init__.pyi`) -> **PASS** (`Success: no issues found in 3 source files`).
- `mypy 1.19.1` negative check (`LocalArray[str] = Array(2, 1.5)`) -> **PASS** (rejected `[arg-type]`).
- `test_imports_and_stub.py -k test_mypy_typecheck_public_stubs` with `mypy 1.19.1` -> **PASS** (`8.072s`).
- `mypy 2.5.0 --no-native-parser` (default Python `3.14` and `--python-version 3.10`) on same 3 files -> **PASS** (`Success: no issues found in 3 source files`).
- `mypy 2.5.0` negative check (`LocalArray[str] = Array(2, 1.5)`) -> **PASS** (rejected `[arg-type]`).
- `test_imports_and_stub.py -k test_mypy_typecheck_public_stubs` with `mypy 2.5.0` -> **PASS** (`2.354s`).
- Targeted test batch (7 files, `125` tests) on Python `3.14.10` / `mypy 2.4.1` -> **PASS** (`38.836s`).
- `python run_tests.py --fast` -> **PASS** (`Ran: 1482 | Passed: 1482 | Skipped: 0 | Failures: 0 | Errors: 0`, `170.09s`).
- `src/` ↔ `mlog/` mirror & stub byte-identity check (`11` pairs) -> **PASS**.
- Wheel (`437K`) & sdist (`818K`) build to temp dir + clean-install smoke tests -> **PASS** (`SMOKE_OK: 0.10.0 3.14.10` for both; no `src` leak; `optimize=False` default; `"math"` in stdlib fallback).
- `git diff --check` -> **PASS**.
- `AGENTS.md`, AC commits (`f085251`, `1ef2ed3`, `c714e3c`), `dist/mlog_py-0.8.0-py3-none-any.whl` (`sha256: 79e448c35c5f1ba7ee0a1e9f567ea69f717dc588e140d4561a2c9804a08ab069`), and default `optimize=False` -> **untouched / preserved**.

---

## 3. Unresolved Limitations

- No native Python `3.9` interpreter is installed locally on Termux (`3.14.10` only); true Python `3.9.25` execution must be confirmed in GitHub Actions (`ubuntu-22.04`).
- AD3 filesystem discovery is not universally complete: misses frozen modules, zip-packaged stdlib, and non-standard multiarch paths; includes distro packages placed directly in `stdlib` (e.g., `debpython`); skips `stdlib/lib-dynload` if `stdlib == purelib`; degrades to `sys.builtin_module_names` if `stdlib`/`platstdlib` are missing/unreadable.
- AD4 models `Array: _ArrayFactory` rather than a generic type annotation (`x: Array[int]` invalid as type; unused in repo). Pre-existing overload permits `Array[float](size=2, block="cell1", default=1.0)`, and contextual `BlockArray[str] = Array("cell1", 10, int)` falls through to `BlockArray[Any]`.
- Local `mypy 2.4.1` requires `--no-native-parser` when run directly due to Termux `ast_serialize.abi3.so` missing `PyExc_TypeError`.
- JVM tier (`--jvm` / `--all`) was not run (pure-Python compatibility scope).

---

## 4. Next Steps (Requires Explicit Authorization)

1. Approve the proposed commit plan from Milestone AE (3–4 atomic commits or 1 clean remediation commit on `main`, without altering AC commits `f085251`, `1ef2ed3`, `c714e3c`).
2. After explicit user authorization, commit and push to `origin/main`.
3. Confirm all 6 GitHub Actions matrix jobs (`3.9`–`3.14`) pass, including `run_tests.py --fast` and the wheel/sdist clean-install smoke step.
4. Only after green CI, proceed with `v0.10.0` release tagging if requested.
