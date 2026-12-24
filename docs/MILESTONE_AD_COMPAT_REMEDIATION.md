# Milestone AD — Cross-version Compatibility Remediation

- **Date**: 2026-12-24
- **Base Commit (`HEAD == origin/main`)**: `c714e3c` (`c714e3c47989a0c74d273a74c3547b764bd22354`)
- **Triggering CI Run**: [`51555887111`](https://github.com/annguyen2k8/mlog-py/actions/runs/51555887111) (`0/6` jobs passed; `8810/8880` tests passed, `60` skipped, `10` failed, `0` errors)
- **Status**: **Reviewed (Milestone AE complete) — Ready for commit authorization** (all changes intentionally left uncommitted and unpushed)
- **Prior Reports**: [`docs/MILESTONE_AB_CI_REMEDIATION.md`](MILESTONE_AB_CI_REMEDIATION.md) | [`docs/MILESTONE_AA_REMOTE_CI.md`](MILESTONE_AA_REMOTE_CI.md)

---

## 1. Environment & Tool Versions

| Environment | Python | `mypy` | Notes |
| --- | :---: | :---: | --- |
| Local host (Termux Linux) | `3.14.10` | `2.4.1` (compiled: no) | System interpreter used for `run_tests.py --fast` and build/smoke |
| Isolated scratch venv (`venv-mypy250`) | `3.14.10` | `2.5.0` (compiled: no) | Matches CI `mypy 2.5.0` on Python `3.10`–`3.14` (`--no-native-parser`) |
| Isolated scratch venv (`venv-mypy1191`) | `3.14.10` | `1.19.1` (compiled: no) | Matches CI `mypy 1.19.1` on Python `3.9` (`--python-version 3.9`) |

---

## 2. Root Causes & Fixes

### AD1 — `mypy 2.5.0` union narrowing in `build_analysis_trace`

- **Files**: `mlog/content_explain.py`, `src/content_explain.py` (byte-identical mirror), `tests/test_content_explain.py`
- **Root cause**: `build_analysis_trace()` dispatched using `hasattr(...)` checks, which did not narrow `report` from `Union[ContentDependencyReport, ProjectContentReport, ContentValidationReport, ProjectValidationReport]`. Under `mypy 2.5.0`, `report.file_reports.items()` inferred `f_rep` as `ContentValidationReport | ContentDependencyReport | Any`, triggering `[union-attr]` at `mlog/content_explain.py:414` on `f_rep.dependency_report`.
- **Fix**:
  - Replaced `hasattr(...)` dispatch with local runtime imports (`ContentDependencyReport`, `ProjectContentReport`, `ContentValidationReport`, `ProjectValidationReport`) inside `build_analysis_trace()` and explicit `isinstance(...)` narrowing.
  - Used distinct loop variables (`f_val_rep` for `ProjectValidationReport.file_reports` and `f_dep_rep` for `ProjectContentReport.file_reports`) so mypy does not collide loop target types across branches.
  - Removed two previously required `# type: ignore[union-attr]` comments in `build_analysis_trace()`.
  - Runtime behavior and public API are unchanged; local imports avoid module-load circular imports.
- **Regression test**: Added `TestAnalysisExplainability.test_build_analysis_trace_all_report_variants` in `tests/test_content_explain.py` covering `ContentDependencyReport`, `ContentValidationReport`, `ProjectContentReport`, and `ProjectValidationReport`, comparing `build_analysis_trace(report)` with `report.trace()`.

### AD2 — Python 3.9 dataclass `slots=True` test assertions

- **Files**: `tests/test_milestone_f_frontend_perf.py`, `tests/test_milestone_j_lowering.py`, `tests/test_milestone_t_perf.py`
- **Root cause**: `src/errors.py`, `src/ir.py`, and `src/optimizer.py` intentionally disable `slots=True` on Python `< 3.10` via `_SLOTS_KWARGS`, matching `tests/test_milestone_u_compat.py`. Three tests asserted `__slots__` / absence of `__dict__` unconditionally and failed on Python `3.9.25`.
- **Fix**: Made assertions version-aware using `sys.version_info >= (3, 10)`:
  - Python `3.10+`: preserves the exact existing `__slots__` and absent-`__dict__` assertions unchanged.
  - Python `3.9`: verifies `dataclasses.is_dataclass(...)` and core runtime behavior (field values and `FrozenInstanceError` for `SourceLocation`; `emit_vanilla()` / `__str__()` / `emit_with_address()` for IR nodes; `build_ir_cfg()` and `analyze_liveness()` outputs for `IRBasicBlock`, `IRCFG`, and `LivenessResult`).
- **Runtime change**: None.

### AD3 — Python 3.9 stdlib module detection

- **Files**: `src/content_dataflow.py`, `mlog/content_dataflow.py` (byte-identical mirror), `tests/test_cross_module_interprocedural.py`
- **Audit**: `_STDLIB_MODULES` had a single consumer (`_classify_import_target` at line 2242 in the original file). On Python `3.9`, `getattr(sys, "stdlib_module_names", ())` returned `()`, causing stdlib modules (including `math`) to classify as `"missing_or_external_module"` instead of `"external_module"`.
- **Note on Linux extensions**: On Linux/Termux, `math` is a C extension inside `lib-dynload/` (`math in sys.builtin_module_names` is `False`), so scanning only `sys.builtin_module_names` and top-level `.py` files would still miss `math`.
- **Fix**:
  - Added `_discover_stdlib_modules_from_filesystem()` and `_discover_stdlib_modules()`.
  - On Python `3.10+`, uses `frozenset(sys.stdlib_module_names)` directly.
  - On Python `3.9`, discovers stdlib top-level names purely from metadata without importing or executing any code:
    - `sys.builtin_module_names`
    - `sysconfig.get_path("stdlib")` and `sysconfig.get_path("platstdlib")` (top-level `.py`/`.pyc` files and subdirectories containing `__init__.py` or `__init__.pyc`)
    - `lib-dynload/` under stdlib/platstdlib and Windows `DLLs/` under `sys.prefix` / `sys.base_prefix`, stripping `importlib.machinery.EXTENSION_SUFFIXES` (longest suffix first)
    - Explicitly excludes `site-packages`, `dist-packages`, `lib-dynload`, `__pycache__`, and normalized `purelib`/`platlib` paths (via `os.path.realpath` to catch symlink aliases).
    - Wraps per-entry metadata inspection inside `try ... except OSError: continue` so a single unreadable entry or symlink loop (`ELOOP`) does not abort scanning sibling modules.
  - Changed `_STDLIB_MODULES` annotation to `FrozenSet[str]`.
  - Preserves exact `"external_module"` vs `"missing_or_external_module"` semantics.
- **Benchmark on local Python `3.14.10`**: Against ground-truth `sys.stdlib_module_names` (`297` names), filesystem fallback discovered `298` names with `0` leaks from `site-packages` (`mypy`, `build`, `pip`, `setuptools`, `pytest`, `numpy`, `requests`, `mlog` all absent). Extra entries were stdlib test/internal modules and distro-installed `debpython` (`['__hello__', '__phello__', '_ctypes_test', '_testbuffer', '_testcapi', '_testclinic', '_testclinic_limited', '_testimportmultiple', '_testinternalcapi', '_testlimitedcapi', '_testmultiphase', '_testsinglephase', '_xxtestfuzz', 'debpython', 'xxlimited', 'xxlimited_35', 'xxsubtype']`). Absent entries were frozen/other-OS/uninstalled modules (`['_frozen_importlib', '_frozen_importlib_external', '_overlapped', '_scproxy', '_tkinter', '_uuid', '_winapi', '_wmi', 'idlelib', 'msvcrt', 'nt', 'tkinter', 'turtle', 'turtledemo', 'winreg', 'winsound']`).
- **Regression test**: Added `test_stdlib_module_detection_and_py39_fallback` in `tests/test_cross_module_interprocedural.py` verifying:
  - Representative stdlib modules (`math`, `os`, `sys`, `json`, `collections`, `pathlib`, `re`, `functools`, `typing`, `importlib`, `urllib`) across both active and fallback paths.
  - Dispatch fallback when `sys.stdlib_module_names` is absent (`None`).
  - Synthetic cross-platform layout (`stdlib`, `platstdlib`, `lib-dynload/*.so`, Windows `DLLs/*.pyd`, sourceless `.pyc`, package `__init__.py`, non-package dir, `site-packages`, `dist-packages`).
  - Symlink alias to `purelib` under a non-standard directory name (`vendor_alias`) excluded, symlink loops (`aaa_loop.py`, `aaa_bad.cpython-39-x86_64-linux-gnu.so`) skipped without aborting siblings, and missing `stdlib`/`platstdlib` degrading gracefully to `sys.builtin_module_names`.
  - `_classify_import_target()` classification for stdlib (`"external_module"`), importable third-party packages (`pip`, `setuptools` -> `"missing_or_external_module"`), and missing modules (`"missing_or_external_module"`).

### AD4 — `mypy 1.19.1` `Array` overload resolution on Python 3.9

- **Files**: `mlog/beta/__init__.pyi`, `src/beta/__init__.pyi` (byte-identical mirror), `tests/test_imports_and_stub.py`
- **Reproduction**: Confirmed exact CI failure under `mypy 1.19.1 --python-version 3.9`:
  - `check_stubs.py:43: error: Incompatible types in assignment (expression has type "Array[float]", variable has type "LocalArray[float]")  [assignment]`
  - `check_stubs.py:44: error: Incompatible types in assignment (expression has type "Array[int]", variable has type "BlockArray[int]")  [assignment]`
  - `reveal_type(Array[float](2))` -> `Array[builtins.float]`; `reveal_type(Array[int]("cell1", 10))` -> `Array[builtins.int]`.
- **Root cause**: Under `mypy 1.19.1` (< 2.0), a `Generic[T]` class whose overloaded `__new__` returns non-subclasses (`LocalArray[T]` / `BlockArray[T]`) falls back to `Array[T]` on specialization (`Array[float](2)`). Removing `__class_getitem__`, annotating `cls: Type[Array[T]]`, annotating `cls: Any`, and using a metaclass `__call__` on a `Generic[T]` class all failed under `mypy 1.19.1`.
- **Fix**: Replaced the stub declaration of `class Array(Generic[T])` (and its three `# type: ignore[misc]` comments) with:
  - `_SpecializedArray(Generic[T])` defining overloaded `__call__` signatures for positional, keyword-only (`block: None = None` -> `LocalArray[T]`, `block: str` -> `BlockArray[T]`), and dynamic optional-block (`block: Optional[str] = None` -> `Union[LocalArray[T], BlockArray[T]]`) forms.
  - `_ArrayFactory` defining `__getitem__(self, item: Type[T]) -> _SpecializedArray[T]` plus overloaded untyped `__call__` signatures that infer `T` from non-`None` `default: T` or `dtype: Type[T]` (preventing silent broadening to `Any` on calls such as `Array(2, 1.5)` or `Array(size=4, block=opt_blk, default=1.5)` and improving `Array(2, dtype=int)` / `Array("cell1", 10, int)` over baseline `Never`), falling back to `LocalArray[Any]` / `BlockArray[Any]` / `Union[LocalArray[Any], BlockArray[Any]]` when neither is provided.
  - `Array: _ArrayFactory`.
- **Runtime change**: None (`mlog/beta/__init__.py` and `src/beta/__init__.py` untouched). No codebase usage uses `Array[T]` as a type annotation; all usages call `Array` / `Array[T]` as a factory.
- **Note on `item: Type[T]`**: Rejects typing special forms such as `Array[Union[int, float]](2)`, which matches runtime behavior (`VALID_TYPE_DTYPES = (int, float, bool, str, object)`).
- **Regression test**: Expanded `test_mypy_typecheck_public_stubs` in `tests/test_imports_and_stub.py` to verify positional, keyword, explicit-dtype, dynamic optional-block, untyped `Array(...)`, and `default`/`dtype`-inferred overloads alongside `LocalArray[float]` and `BlockArray[int]`.

---

## 3. Milestone AE Pre-commit Review Findings & Fixes

| Area | Finding | Resolution |
| --- | --- | --- |
| Git integrity | `HEAD == origin/main == c714e3c`; AC commits (`f085251`, `1ef2ed3`, `c714e3c`) unchanged; `AGENTS.md` and `dist/mlog_py-0.8.0-py3-none-any.whl` (`sha256: 79e448c35c5f1ba7ee0a1e9f567ea69f717dc588e140d4561a2c9804a08ab069`) untouched; `git diff --check` clean. | Confirmed |
| **AD1** | `build_analysis_trace()` local imports and `isinstance(...)` narrowing preserve all 4 report variants with distinct loop variables (`f_val_rep`, `f_dep_rep`) and no suppressions. | No defects found |
| **AD2** | Version-aware `sys.version_info >= (3, 10)` gates preserve `__slots__` checks on `3.10+`; Python `3.9` branches (`SourceLocation`, IR nodes, `IRBasicBlock`/`IRCFG`/`LivenessResult`) were executed directly and passed (`AD2_PY39_BRANCHES_OK`). Runtime `_SLOTS_KWARGS` untouched. | No defects found |
| **AD3** (substantive defect fixed) | (1) `os.path.abspath` did not resolve symlinks when excluding `purelib`/`platlib` aliases or deduplicating `stdlib`/`platstdlib`. (2) `try ... except OSError` wrapped the entire `for entry in entries:` loops in both `stdlib_dirs` and `ext_dirs`, so a single unreadable/looping symlink would abort scanning all remaining entries in that directory. | Switched normalization to `os.path.realpath` and moved per-entry `try ... except OSError: continue` inside both loops in `src/content_dataflow.py` and `mlog/content_dataflow.py`; added symlink alias, symlink loop, and missing-dir regression assertions. |
| **AD4** (substantive defect fixed) | `_ArrayFactory.__call__` replaced `default: Optional[T]` with `default: Optional[Any]`, silently broadening `Array(2, 1.5)`, `Array(size=2, default=1.5)`, `Array(size=2, block=None, default=1.5)`, and `Array(size=4, block=opt_blk, default=1.5)` from `LocalArray[float]` / `Union[LocalArray[float], BlockArray[float]]` (baseline `c714e3c` on `mypy 2.5.0`) to `Any`. | Added `default: T` and `dtype: Type[T]` overloads before the `Any` fallbacks in `mlog/beta/__init__.pyi` and `src/beta/__init__.pyi`, verified on `mypy 1.19.1` and `2.5.0` (including rejecting `LocalArray[str] = Array(2, 1.5)`), and expanded `test_mypy_typecheck_public_stubs`. |

---

## 4. Verification Results (Post-AE Fixes)

| Check | Result |
| --- | --- |
| `mypy 1.19.1 --python-version 3.9 --follow-imports=silent mlog/content_explain.py examples/explainable_analysis.py mlog/beta/__init__.pyi` | **PASS** (`Success: no issues found in 3 source files`) |
| `mypy 1.19.1` negative check (`LocalArray[str] = Array(2, 1.5)`) | **PASS** (rejected: incompatible type `float`, expected `str` `[arg-type]`) |
| `test_imports_and_stub.py -k test_mypy_typecheck_public_stubs` (`mypy 1.19.1`) | **PASS** (`1` test, `8.072s`) |
| `mypy 2.5.0 --no-native-parser --follow-imports=silent mlog/content_explain.py examples/explainable_analysis.py mlog/beta/__init__.pyi` | **PASS** (`Success: no issues found in 3 source files`) |
| `mypy 2.5.0 --no-native-parser --python-version 3.10 ...` | **PASS** (`Success: no issues found in 3 source files`) |
| `mypy 2.5.0` negative check (`LocalArray[str] = Array(2, 1.5)`) | **PASS** (rejected: incompatible type `float`, expected `str` `[arg-type]`) |
| `test_imports_and_stub.py -k test_mypy_typecheck_public_stubs` (`mypy 2.5.0`) | **PASS** (`1` test, `2.354s`) |
| Targeted unit test batch (`test_imports_and_stub`, `test_content_explain`, `test_milestone_f_frontend_perf`, `test_milestone_j_lowering`, `test_milestone_t_perf`, `test_cross_module_interprocedural`, `test_unified_array`) on Python `3.14.10` / `mypy 2.4.1` | **PASS** (`125` ran, `125` passed, `38.836s`) |
| `python run_tests.py --fast` (Python `3.14.10`, `mypy 2.4.1`) | **PASS** (`Ran: 1482 \| Passed: 1482 \| Skipped: 0 \| Failures: 0 \| Errors: 0`, `170.09s`) |
| `src/` ↔ `mlog/` mirror & stub byte-identity check (11 pairs) | **PASS** (all 11 identical) |
| Wheel (`437K`) & sdist (`818K`) build to temp dir + clean-install smoke tests | **PASS** (`SMOKE_OK: 0.10.0 3.14.10` for both; no `src` leak; `optimize=False` default; `Array[float](2)` -> `LocalArray`; `Array[int]('cell1', 10)` -> `BlockArray`; `"math"` in stdlib fallback) |
| `git diff --check` | **PASS** (clean) |
| `dist/mlog_py-0.8.0-py3-none-any.whl` integrity | **PRESERVED** (`sha256: 79e448c35c5f1ba7ee0a1e9f567ea69f717dc588e140d4561a2c9804a08ab069`) |

---

## 5. Unresolved Limitations & Reproducible CI Verification Path

1. **No native Python `3.9` runtime on local host**: Termux only provides `Python 3.14.10`. Both `mypy 1.19.1` (via `--python-version 3.9`) and the Python `3.9` stdlib fallback path (via direct call + mocked `sys.stdlib_module_names = None` + synthetic cross-platform layout) were verified locally, and AD2 uses version-aware branches matching `tests/test_milestone_u_compat.py` (with the `else` assertions executed directly). True Python `3.9.25` execution must be verified on GitHub Actions `ubuntu-22.04` (`.github/workflows/ci.yml`).
2. **AD3 filesystem discovery platform limitations (not universally complete)**:
   - Frozen modules (`_frozen_importlib`, `_frozen_importlib_external`, etc.) and zip-packaged stdlib distributions (e.g., Windows embeddable `python39.zip`) are not discovered.
   - Distro-packaged third-party modules placed directly inside `stdlib` outside `site-packages`/`dist-packages`/`purelib`/`platlib` (e.g., `debpython` on Debian/Termux) appear as false positives.
   - Custom layouts where `stdlib == purelib` exclude `stdlib` and therefore also skip scanning `stdlib/lib-dynload`.
   - If `stdlib`/`platstdlib` are missing or completely unreadable, discovery silently degrades to `sys.builtin_module_names` (so non-builtin stdlib modules such as `math` classify as `"missing_or_external_module"`).
   - Non-standard multiarch extension directories outside `<stdlib>/lib-dynload` and `<prefix|base_prefix>/DLLs` are not scanned.
3. **AD4 typing limitations**:
   - `Array: _ArrayFactory` models `Array` as a factory rather than a generic type annotation (`x: Array[int]` is rejected with `[valid-type]`). No codebase code uses `Array[T]` as a type annotation.
   - Pre-existing overload limitation (unchanged from `c714e3c`): `Array[float](size=2, block="cell1", default=1.0)` still matches the dynamic `block: Optional[str] = None, default: Optional[T] = None` overload even though runtime raises `ValueError`.
   - With contextual typing, `bad: BlockArray[str] = Array("cell1", 10, int)` falls through the `dtype: Type[T]` overload to the `BlockArray[Any]` fallback overload (same permissiveness as baseline `BlockArray[Never]`), whereas `LocalArray[str] = Array(2, 1.5)` is rejected because `default: T` matches directly.
   - Local Termux `mypy 2.4.1` has a broken native parser shared library (`ast_serialize.abi3.so` missing `PyExc_TypeError`), requiring `--no-native-parser` when invoked directly (environmental only).
4. **JVM tier not run**: `run_tests.py --jvm` / `--all` was not executed for this pure-Python typing/compatibility remediation milestone.
5. **Remote CI not yet re-run**: Changes are intentionally uncommitted and unpushed per Milestone AD/AE boundaries.

Reproducible CI verification path (after explicit user approval):
1. Review `git status` and `git diff`.
2. Commit the Milestone AD changes cleanly on `main` (without amending AC commits `f085251`, `1ef2ed3`, `c714e3c`).
3. Push `main` to `origin` to trigger `.github/workflows/ci.yml` across all 6 jobs (`3.9` on `ubuntu-22.04`, `3.10`–`3.14` on `ubuntu-latest`), confirming both `python run_tests.py --fast` and the wheel/sdist clean-install smoke step pass `6/6`.
4. Only after green CI, proceed with tagging `v0.10.0` (annotated) and publishing a GitHub Release if authorized.
