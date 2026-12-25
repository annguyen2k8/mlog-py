# Milestone AB — Python CI Compatibility Remediation (`mlog-py` `0.10.0`)

- **Date**: `2026-12-24`
- **Base / Remote HEAD (`origin/main`)**: `82f35fb` (`82f35fb17a057e697a6114759c2f25c934167b81`)
- **Failed CI Run Remediated**: [`51547628052`](https://github.com/annguyen2k8/mlog-py/actions/runs/51547628052)
- **Target**: All 6 Python `3.9`–`3.14` GitHub Actions matrix jobs pass, including `run_tests.py --fast` and wheel/sdist clean-install smoke tests.
- **Status**: **Local remediation and verification complete (uncommitted, unpushed — awaiting maintainer approval).**

---

## 1. Root Causes Diagnosed (4 from Milestone AA + 2 Proactive Python 3.9 Safeguards)

### Verified Milestone AA CI Failures (Run `51547628052`)

1. **Python `3.9` unavailable on `ubuntu-latest` (Ubuntu 26.04)**:
   - `actions/setup-python@v7` failed with `The version '3.9' with architecture 'x64' was not found for Ubuntu 26.04.`
   - Verified against `https://raw.githubusercontent.com/actions/python-versions/main/versions-manifest.json`: Python `3.9.25` is published for `linux/22.04/x64` and `linux/24.04/x64` only.
2. **`build` installed after `python run_tests.py --fast`**:
   - `TestPackagingAndWheel.setUpClass` raised `RuntimeError: Wheel build failed: ... No module named build` on Python `3.10`–`3.14`, blocking all 7 packaging tests and preventing the subsequent wheel/sdist step from running.
3. **`mypy` not installed in CI**:
   - All 8 `test_mypy_and_pyright_*` tests failed with `No module named mypy` on Python `3.10`–`3.14`.
4. **Version-blind PEP 695 assertion (`tests/test_milestone_g_frontend.py:45`)**:
   - `test_unsupported_nested_function_constructs` asserted `"TypeVar"` unconditionally for `def f[T]():`, which is valid syntax only on Python `3.12+`.
   - On Python `3.10`–`3.11`, `parse_and_validate` correctly raises `CompileError` with `"syntax error"`.

### Additional Python `3.9` Incompatibilities Found During Audit (AB3 / AB5)

5. **`--no-native-parser` unsupported in `mypy 1.19.1` (last Python `3.9` release)**:
   - Verified via PyPI JSON API and upstream `python/mypy` `mypy/main.py`: `mypy 1.19.1` (`requires-python >=3.9`) does **not** define `--no-native-parser`; the flag was introduced in `mypy 1.20.0` (`requires-python >=3.10`).
   - All 11 mypy test invocations across `tests/` passed `--no-native-parser` unconditionally, which would fail on Python `3.9` CI (`unrecognized arguments: --no-native-parser`).
   - Removing `--no-native-parser` unconditionally is **not** viable because local uncompiled `mypy 2.4.1` on Termux crashes with `INTERNAL ERROR` without it (verified locally).
6. **Embedded Python `3.10+` `match`/`case` snippet (`tests/test_lattice_diagnostic_provenance.py:175`)**:
   - `test_try_except_with_match_walrus_nonlocal_and_cond_import_soundness` passed a `match mode: case 1:` source string into `validate_content(..., dataflow=True)`.
   - On Python `3.9`, `ast.parse` raises `SyntaxError`, causing `_detect_source_kind` (`src/content_analyzer.py:729`) to classify the snippet as `"mlog"` and return `0` `MLOG-C016` diagnostics instead of `1`.

---

## 2. Exact Fixes Applied

### AB1 & AB2 — Runner Matrix, Dependency Declaration, and Workflow Hardening

- **Added [`requirements-dev.txt`](../../../requirements-dev.txt)**:
  - Declares `build>=1.0` and `mypy>=1.0` as the single reproducible dev/CI dependency list without adding an editable install of `mlog-py` that could mask packaging/import bugs.
  - PyPI resolution verified for Python `3.9`: `pip 26.0.1`, `build 1.4.4`, `mypy 1.19.1`, `setuptools 82.0.1`; Python `3.10+`: latest releases.
- **Updated [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml)**:
  - Replaced cross-product `os` × `python-version` matrix with explicit `matrix.include`:
    - `python-version: "3.9"` → `os: ubuntu-22.04`
    - `python-version: "3.10"`–`"3.14"` → `os: ubuntu-latest`
  - Added `Install build and test dependencies` step **before** `python run_tests.py --fast`:
    - `python -m pip install --upgrade pip`
    - `python -m pip install -r requirements-dev.txt`
    - Prints resolved `pip`, `build`, and `mypy` versions via `importlib.metadata.version(...)`.
  - Removed duplicate `python -m pip install --upgrade pip build` from the packaging smoke-test step.
  - Hardened the wheel/sdist smoke-test shell script:
    - Added `set -euo pipefail` (outer script and subshell) and `shopt -s nullglob`.
    - Added `trap 'rm -rf "$DIST_DIR" "$WHEEL_ROOT" "$SDIST_ROOT"' EXIT` for cleanup.
    - Verified exactly one `.whl` and one `.tar.gz` artifact exist before installing.
    - Added `assert mlog.__version__ == importlib.metadata.version('mlog-py')` (version-agnostic).

### AB3 — Version-Aware Tests & `mypy` CLI Helper

- **Updated [`tests/test_milestone_g_frontend.py`](../../../tests/test_milestone_g_frontend.py)**:
  - Imported `sys` and checked `sys.version_info >= (3, 12)` in `test_unsupported_nested_function_constructs`:
    - Python `3.12+`: asserts `"TypeVar"` in `CompileError`.
    - Python `3.9`–`3.11`: asserts `"syntax error"` in `CompileError`.
  - Test is **not** skipped; all decorator, parameter annotation, and return annotation assertions remain intact.
- **Updated [`tests/test_lattice_diagnostic_provenance.py`](../../../tests/test_lattice_diagnostic_provenance.py)**:
  - Guarded only sub-case `#3` (`match`/`case`) with `if sys.version_info >= (3, 10):`; sub-cases `#1` (`try/except`), `#2` (`with-as`), and `#4` (`walrus`/`nonlocal`) continue to run on Python `3.9`.
- **Added [`tests/_mypy_helper.py`](../../../tests/_mypy_helper.py)** (`mypy_cmd(*base_cmd)`):
  - Caches `<cmd> --help` check and appends `--no-native-parser` only when supported by the installed `mypy`.
  - Updated all 11 mypy test files to use `mypy_cmd`:
    - `tests/test_imports_and_stub.py`
    - `tests/test_content_api.py`
    - `tests/test_content_dsl_integration.py`
    - `tests/test_content_aware_decompiler.py`
    - `tests/test_content_analyzer.py`
    - `tests/test_project_analyzer.py`
    - `tests/test_content_validator.py`
    - `tests/test_content_dataflow.py`
    - `tests/test_content_explain.py`
    - `tests/test_content_cache.py`
    - `tests/test_public_api_contracts.py`

*(Note: `test_imports_and_stub.py`, `test_content_api.py`, and `test_public_api_contracts.py` still keep their existing `skipTest` guards if `mypy` is absent locally; in CI `mypy` is installed before tests run, so none skip.)*

---

## 3. Workflow Audit Summary (AB5)

- **Matrix expansion**: Verified via `ruby -ryaml` — exactly 6 jobs (`3.9` on `ubuntu-22.04`; `3.10`, `3.11`, `3.12`, `3.13`, `3.14` on `ubuntu-latest`).
- **Step order**: `Checkout` → `Setup Python` → `Show Python version` → `Install build and test dependencies` → `Run pure-Python test suite` → `Build wheel and sdist and verify clean installation`.
- **Packaging & isolation**: Builds both wheel and sdist into temp `DIST_DIR`, asserts count `== 1` each, installs each into its own fresh venv with `--no-deps`, runs CLI (`mlog`, `mlog-py`, `python -m mlog`), asserts no `src` leak, version match, compile/optimize/decompile/source-map checks from `/tmp`.
- **Failure propagation**: `fail-fast: false` keeps all matrix jobs reporting independently; `set -euo pipefail` in both outer script and subshell ensures any failure fails the job.
- **No unexpected omissions**: `build` and `mypy` are installed before `run_tests.py --fast`, so zero packaging/mypy tests skip in CI (only `pyright` skips if absent on the runner, matching local behavior).
- **Non-blocking check**: `git diff --check` clean. Existing `dist/mlog_py-0.8.0-py3-none-any.whl` untouched; `AGENTS.md` untouched; no commits, tags, pushes, or releases created.

---

## 4. Local Verification Results (AB4)

### Runtime-Tested Python Versions Locally

- **Tested locally**: **`Python 3.14.10`** only (Termux; `pip 26.3`, `build 1.6.1`, `mypy 2.4.1 (compiled: no)`, `pyright`: unavailable on `PATH`, found via `~/.npm/_npx` in `test_packaging_and_wheel`).
- **NOT runtime-tested locally**: Python **`3.9`**, **`3.10`**, **`3.11`**, **`3.12`**, and **`3.13`** interpreters are not installed in this environment. Do **not** treat local runs as verifying the full 6-version matrix.

### Commands Executed & Exact Outcomes

| Check | Scope | Result |
| --- | --- | --- |
| `ruby -ryaml` parse of `.github/workflows/ci.yml` | Static | **PASS** (`6` matrix jobs, exact step order verified) |
| Static AST + embedded-string scan across `tests/` & `src/` | Static | **PASS** (found only `test_milestone_g_frontend.py:44` and `test_lattice_diagnostic_provenance.py:175`; both remediated) |
| Mocked `sys.version_info=(3,11,18)` + fake `mypy 1.19.x --help` check | Unit mock | **PASS** (`mypy_cmd` omits `--no-native-parser` when unsupported; PEP 695 test asserts `"syntax error"` on `< 3.12`) |
| `python -m unittest tests/test_milestone_g_frontend.py tests/test_lattice_diagnostic_provenance.py tests/test_packaging_and_wheel.py tests/test_milestone_u_compat.py -v` | Runtime (`3.14.10`) | **PASS** (`33/33` in `34.781s`) |
| `python run_tests.py --fast` | Runtime (`3.14.10`) | **PASS** (`1480` ran, `1480` passed, `0` skipped, `0` failures, `0` errors in `154.23s`) |
| Exact CI wheel + sdist build, `--no-deps` clean venv install, `/tmp` smoke test | Runtime (`3.14.10`) | **PASS** (`OK: 0.10.0 3.14.10` for both wheel and sdist; `dist/` untouched) |
| `git diff --check` | Static | **PASS** (no whitespace errors) |

### Remaining Remote Verification Required

After maintainer approval, commit, and push to `origin/main`:
1. Confirm GitHub Actions CI passes all **6** matrix jobs (`3.9` on `ubuntu-22.04`, `3.10`–`3.14` on `ubuntu-latest`).
2. Confirm `Python 3.9` logs show resolved `pip`, `build`, `mypy` (`1.19.x`), all mypy tests passing without `--no-native-parser` errors, `test_unsupported_nested_function_constructs` passing on `3.9`–`3.11` (`"syntax error"`) and `3.12`–`3.14` (`"TypeVar"`), and `test_try_except_with_match_walrus_nonlocal_and_cond_import_soundness` passing on `3.9`–`3.14`.
3. Confirm the wheel + sdist build, clean-install, and `/tmp` smoke-test step runs and passes on all **6** jobs.
4. Only after green CI: proceed with annotated tag `v0.10.0` and GitHub Release.

---

## 5. Recommended Commit Grouping (Pending Explicit Approval)

1. **Commit 1 — `ci: fix Python 3.9 runner, install dev deps, and harden smoke test`**
   - `.github/workflows/ci.yml`
   - `requirements-dev.txt`
2. **Commit 2 — `test(compat): make PEP 695, match/case, and mypy CLI flags version-aware`**
   - `tests/_mypy_helper.py`
   - `tests/test_milestone_g_frontend.py`
   - `tests/test_lattice_diagnostic_provenance.py`
   - `tests/test_imports_and_stub.py`
   - `tests/test_content_api.py`
   - `tests/test_content_dsl_integration.py`
   - `tests/test_content_aware_decompiler.py`
   - `tests/test_content_analyzer.py`
   - `tests/test_project_analyzer.py`
   - `tests/test_content_validator.py`
   - `tests/test_content_dataflow.py`
   - `tests/test_content_explain.py`
   - `tests/test_content_cache.py`
   - `tests/test_public_api_contracts.py`
3. **Commit 3 — `docs(handoff): record Milestone AA CI audit and Milestone AB remediation`**
   - `docs/MILESTONE_AA_REMOTE_CI.md`
   - `docs/MILESTONE_AB_CI_REMEDIATION.md`
   - `docs/HANDOFF.md`
   - `.agents/memory/handoff.md`
