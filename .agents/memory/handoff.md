# Task handoff

- **Updated**: 2026-12-24
- **Agent**: Antigravity / Gemini Helium (High)
- **Status**: ready-for-review
- **Goal**: Milestone AB — remediate the 4 verified GitHub Actions CI failures from run `51547628052` (Python `3.9`–`3.14` matrix, dev deps, version-aware PEP 695 test, workflow audit) and verify locally without committing or pushing.

## Done

- **AB1 (Runner Matrix)**: Updated `.github/workflows/ci.yml` to explicit `matrix.include` pinning Python `3.9` to `ubuntu-22.04` (verified `3.9.25` in `actions/python-versions` manifest) and keeping `3.10`–`3.14` on `ubuntu-latest`.
- **AB2 (CI Dependencies)**: Created `requirements-dev.txt` (`build>=1.0`, `mypy>=1.0`); installed before `python run_tests.py --fast` with `importlib.metadata` version logging; removed duplicate install from packaging step.
- **AB3 (Version-Aware Tests & Audit)**:
  - `tests/test_milestone_g_frontend.py`: asserts `"TypeVar"` on `sys.version_info >= (3, 12)` and `"syntax error"` on `< 3.12` (not skipped).
  - `tests/test_lattice_diagnostic_provenance.py`: guarded `match`/`case` sub-case `#3` with `if sys.version_info >= (3, 10):` (found via full AST + string scan).
  - `tests/_mypy_helper.py` + 11 mypy test files (`test_imports_and_stub.py`, `test_content_api.py`, `test_content_dsl_integration.py`, `test_content_aware_decompiler.py`, `test_content_analyzer.py`, `test_project_analyzer.py`, `test_content_validator.py`, `test_content_dataflow.py`, `test_content_explain.py`, `test_content_cache.py`, `test_public_api_contracts.py`): pass `--no-native-parser` only when supported (`mypy 1.19.1` on Py `3.9` lacks it; local uncompiled `mypy 2.4.1` requires it).
- **AB4 (Local Verification)**: Ran static YAML/AST checks, mocked `3.11`/`mypy 1.19.x` checks, targeted unittest suite, full `run_tests.py --fast`, exact CI wheel+sdist `/tmp` smoke test, and `git diff --check`. All passed on local `Python 3.14.10`.
- **AB5 (Workflow Audit)**: Hardened `ci.yml` wheel/sdist step (`set -euo pipefail`, `shopt -s nullglob`, `trap` cleanup, exact artifact count assertions, version-agnostic metadata check).
- **AB6 (Docs)**: Created `docs/MILESTONE_AB_CI_REMEDIATION.md`; updated `docs/HANDOFF.md` and `.agents/memory/handoff.md`. Everything left uncommitted/unpushed.

## Next

1. Maintainer reviews diff and authorizes the 3-commit grouping in `docs/MILESTONE_AB_CI_REMEDIATION.md`.
2. Commit and push to `origin/main` (normal push).
3. Verify all 6 remote GitHub Actions matrix jobs (`3.9` on `ubuntu-22.04`, `3.10`–`3.14` on `ubuntu-latest`) pass including `run_tests.py --fast` and wheel/sdist smoke tests.
4. Only after green CI: tag `v0.10.0` (annotated), push, and publish GitHub Release.

## Blocked

- Tagging/releasing `v0.10.0`: waiting on maintainer approval to commit/push Milestone AB and verify remote CI run across Python `3.9`–`3.14` (only `3.14.10` is available locally).

## Verification

- `ruby -ryaml` on `.github/workflows/ci.yml` -> **PASS** (`6` jobs, step order verified)
- Mocked Py `3.11` PEP 695 & fake `mypy 1.19.x` helper checks -> **PASS**
- Targeted unittest (frontend, provenance, packaging, compat) -> **PASS** (`33/33`, `34.781s`)
- `python run_tests.py --fast` -> **PASS** (`1480` ran, `1480` passed, `0` skipped, `0` failures, `0` errors, `154.23s`, Python `3.14.10`)
- Exact CI wheel + sdist build, `--no-deps` clean venv install, `/tmp` smoke test -> **PASS** (`OK: 0.10.0 3.14.10` for both)
- `git diff --check` -> **PASS**
- JVM tier (`--jvm` / `--all`) -> **not run** (out of scope for Milestone AB pure-Python CI remediation)
- `AGENTS.md`, git history/tags, and `dist/mlog_py-0.8.0-py3-none-any.whl` -> **untouched**
