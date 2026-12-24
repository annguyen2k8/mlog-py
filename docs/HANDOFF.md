# Handoff: Milestone AB — CI Remediation Ready for Review (`mlog-py` `0.10.0`)

- **Updated**: 2026-12-24
- **Status**: **Ready for review / approval to commit and push** (no staging, commits, pushes, tags, or releases performed).
- **Local HEAD / Remote HEAD (`origin/main`)**: **`82f35fb`** (`82f35fb17a057e697a6114759c2f25c934167b81`, `## main...origin/main`)
- **Failed CI Run Being Fixed**: [`51547628052`](https://github.com/annguyen2k8/mlog-py/actions/runs/51547628052)
- **Version Strings**: **`0.10.0`** (no tags created, no GitHub Release, no PyPI upload)
- **Reports**: [`docs/MILESTONE_AB_CI_REMEDIATION.md`](MILESTONE_AB_CI_REMEDIATION.md) | [`docs/MILESTONE_AA_REMOTE_CI.md`](MILESTONE_AA_REMOTE_CI.md)

---

## 1. Root Causes Fixed

1. **Python `3.9` missing on `ubuntu-latest` (Ubuntu 26.04)** → pinned `3.9` to `ubuntu-22.04` in `.github/workflows/ci.yml` (`matrix.include`); `3.10`–`3.14` stay on `ubuntu-latest`.
2. **`build` installed after `run_tests.py --fast`** → declared `build>=1.0` and `mypy>=1.0` in `requirements-dev.txt`, installed **before** `run_tests.py --fast`, and printed versions.
3. **`mypy` missing in CI** → installed via `requirements-dev.txt` before tests; removed duplicate `pip install --upgrade pip build` from packaging step.
4. **PEP 695 test assertion (`tests/test_milestone_g_frontend.py:45`)** → asserts `"TypeVar"` on Python `3.12+` and `"syntax error"` on Python `3.9`–`3.11` (no skip).
5. **Additional Python `3.9` safeguards found in audit**:
   - Added `tests/_mypy_helper.py` (`mypy_cmd`) so `--no-native-parser` is only passed when supported (`mypy 1.19.1` on `3.9` lacks it; local uncompiled `mypy 2.4.1` requires it). Updated all 11 mypy test files.
   - Guarded `match`/`case` sub-case `#3` in `tests/test_lattice_diagnostic_provenance.py` with `if sys.version_info >= (3, 10):`.
   - Hardened `ci.yml` wheel/sdist smoke test (`set -euo pipefail`, `shopt -s nullglob`, `trap` cleanup, exact 1-wheel/1-sdist assertions, version-agnostic `mlog.__version__ == importlib.metadata.version('mlog-py')`).

---

## 2. Local Verification (`Python 3.14.10` Only)

- **Static**: `ruby -ryaml` parse of `ci.yml` (`6` jobs, step order verified), AST + embedded-string scan of `tests/` & `src/`, mocked `3.11` & `mypy 1.19.x` checks, `git diff --check` → **PASS**.
- **Targeted tests**: `33/33` **PASS** (`34.781s`).
- **`python run_tests.py --fast`**: **`1480` ran, `1480` passed, `0` skipped, `0` failures, `0` errors** (`154.23s`).
- **Exact CI wheel + sdist clean-install `/tmp` smoke test**: **PASS** (`OK: 0.10.0 3.14.10` for both; `dist/mlog_py-0.8.0-py3-none-any.whl` untouched).
- **Not runtime-tested locally**: Python `3.9`, `3.10`, `3.11`, `3.12`, `3.13` (interpreters unavailable locally).

---

## 3. Next Steps (Requires Explicit Authorization)

1. Review uncommitted changes and approve the 3-commit grouping in [`docs/MILESTONE_AB_CI_REMEDIATION.md`](MILESTONE_AB_CI_REMEDIATION.md#5-recommended-commit-grouping-pending-explicit-approval).
2. Commit and push to `origin/main`.
3. Verify all **6** GitHub Actions matrix jobs (`3.9`–`3.14`) pass including `run_tests.py --fast` and wheel/sdist clean-install smoke tests.
4. Only after green CI: create annotated tag `v0.10.0`, push, and publish GitHub Release `mlog-py v0.10.0`.
