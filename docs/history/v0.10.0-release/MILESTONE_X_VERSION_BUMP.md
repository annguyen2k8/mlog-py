# Milestone X — Prepare `mlog-py` `0.10.0` Release Metadata

- **Date**: `2026-12-24`
- **Repository**: `https://github.com/annguyen2k8/mlog-py` (`origin`)
- **Branch / HEAD**: `main` at `85ef624` (`origin/main` at `beacb58`, **5 unpushed local commits**; `32` commits after `v0.9.0` / `0596c23`)
- **Version Change**: `0.9.0` → **`0.10.0`** (fallback string & package metadata only; zero compiler/optimizer behavior edits)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Environment**: Linux `aarch64` (Android/Termux), Python `3.14.10`, `build 1.6.1`, `setuptools 84.0.0`, `wheel 0.48.0`
- **Status**: **Ready for local release commits targeting `0.10.0`.** (**No staging, commits, tags, push, publish, or upload performed.** Publication remains blocked on remote CI for Python `3.9`–`3.14` and local commit/tag steps.)

---

## Executive Verdict

| Gate | Status | Notes |
| --- | :---: | --- |
| Ready for local release commits targeting `0.10.0`? | **YES** | All authoritative version declarations report `0.10.0`, `[0.9.0] - 2026-11-08` is restored verbatim, `[0.10.0]` covers all post-`0596c23` changes, `docs/RELEASE_NOTES_0.10.0.md` replaces the misnumbered draft, packaging & clean installs pass, `45/45` mirror files match, and `1480/1480` fast tests pass. |
| Ready to tag/publish `0.10.0` immediately? | **NO (BLOCKED)** | Changes remain uncommitted (`R–X` + `5` unpushed `L–Q` commits), `.github/workflows/ci.yml` has **0 remote runs** (Python `3.9`–`3.13` runtime-unverified), and `twine` / `check-wheel-contents` are not installed locally (configured in `.github/workflows/publish.yml`). |

---

## X1 — Version Decision, Evidence & Consistency

- **Evidence (from Milestone W)**: `v0.9.0` (`0596c23`, `2026-11-08`) is already tagged locally and on `origin`, published on GitHub Releases (`2026-11-08T05:19:11Z`, 2 assets), and live on PyPI (`mlog-py 0.9.0`, `yanked: False`, GitHub Actions Run `#2` `success`).
- **Decision**: Prepare the next minor release as **`0.10.0`** (annotated tag **`v0.10.0`**) following the established `0.y.z` cadence and covering the `32` committed commits (`c4e05c3`–`85ef624`) plus uncommitted Milestones R–X.
- **Files updated from `0.9.0` → `0.10.0`**:
  - [`pyproject.toml`](../../../pyproject.toml) line 7 (`version = "0.10.0"`)
  - [`mlog/__init__.py`](../../../mlog/__init__.py) line 205 (fallback `return "0.10.0"`)
  - [`src/mlog.py`](../../../src/mlog.py) line 205 (mirror fallback `return "0.10.0"`)
  - [`tests/test_packaging_and_wheel.py`](../../../tests/test_packaging_and_wheel.py) line 180 (`self.assertIn("0.10.0", ...)`)
  - [`README.md`](../../../README.md) line 445 (updated release notes link to `docs/RELEASE_NOTES_0.10.0.md` covering changes since `v0.9.0`)
- **Non-doc `0.9.0` audit** (excluding `.git`, caches, `dist/`, `build/`, `.eggs/`, `mlog_py.egg-info/`, `docs/`, `CHANGELOG.md`, `handoff.md`): only `README.md:445` (`since v0.9.0`, historical).
- **Historical `docs/` `0.9.0` files retained**: `docs/release-readiness-0.9.0.md`, `docs/MILESTONE_U_API_COMPATIBILITY.md`, `docs/MILESTONE_V_RELEASE_CANDIDATE.md`, `docs/MILESTONE_W_FINAL_FREEZE.md`, `docs/HANDOFF.md`, `docs/RELEASE_NOTES_0.10.0.md` (reference to prior published release).
- **Runtime checks**:
  - `mlog.__version__ == "0.10.0"`, `src.mlog.__version__ == "0.10.0"`
  - `python -m mlog --version` → `mlog 0.10.0`
  - Clean-venv wheel & sdist `importlib.metadata.version("mlog-py") == "0.10.0"`
  - Clean-venv CLI entrypoints `python -m mlog --version`, `mlog --version`, `mlog-py --version` → `0.10.0`
  - `inspect.signature(mlog.compile_py).parameters["optimize"].default is False`
  - `mlog_py.egg-info/PKG-INFO` refreshed to `Version: 0.10.0` by `python -m build` (gitignored).

---

## X2 — Changelog Restoration (`CHANGELOG.md`)

- Restored `[0.9.0] - 2026-11-08` **verbatim** from `git show 0596c23:CHANGELOG.md` (`git diff 0596c23 -- CHANGELOG.md` shows **`88 insertions(+), 0 deletions(-)`**).
- Added `## [0.10.0] - Unreleased` above `[0.9.0]`, covering all post-`0596c23` work:
  - Previously committed `c4e05c3`–`beacb58` (`mlog.content`, DSL integration, stubs, `content_aware`, `analyze`/`validate`, dataflow, provenance/explain, incremental JSON + opt-in SQLite caching, intra-/cross-module interprocedural analysis, differential/soundness verification, loop rotation, Milestones A–K).
  - Unpushed local commits `459da04`–`85ef624` (Milestones L–Q).
  - Uncommitted Milestones R–X (optimizer equivalence, harness speedup, benchmark suite & hot-path speedups, API/Py3.9 compatibility, CI matrix, remote audit, and version bump).
- Categorized into `Added`, `Changed`, `Fixed`, `Performance`, `Compatibility`, and `Security / Safety`, preserving exact defaults and avoiding unverified claims.

---

## X3 — Release Notes (`docs/RELEASE_NOTES_0.10.0.md`)

- Deleted misnumbered untracked draft `docs/RELEASE_NOTES_0.9.0.md`.
- Created [`docs/RELEASE_NOTES_0.10.0.md`](../../RELEASE_NOTES_0.10.0.md) covering:
  - New public APIs verified against live `inspect.signature` and `mlog.__all__` (`150` symbols): `mlog.content` (`54` symbols in `mlog.content.__all__`), `content_aware`, `analyze_content` / `analyze_project` / `validate_content` / `validate_project`, provenance/explainability (`explain_inference`, `explain_diagnostic`, `build_analysis_trace`), `AnalysisCache` / `CacheOptions` / `CacheStats`, and `build_call_graph` / `build_project_call_graph`.
  - Incremental caching (`CACHE_SCHEMA_VERSION = 2`, `ANALYZER_CACHE_VERSION = "mlog-content-v1"`, `json` default vs opt-in `sqlite` WAL, no `pickle`, SHA-256 envelope, OS file locking).
  - Interprocedural & cross-module analysis boundaries (static AST-only, `_MAX_SCC_ITERATIONS = 8`, widening past `16` distinct branch values, dynamic constructs left `UNRESOLVED`).
  - Optimizer opt-in behavior (`optimize=False` default; `IROptimizerPipeline` 6-step pipeline under `optimize=True` / `-O`).
  - Decompiler/compiler semantic improvements and intentional validation/scoping tightening.
  - Python compatibility matrix (`3.14.10` runtime-verified locally; `3.9` static-checked only; `3.9`–`3.13` remote CI not yet run).
  - Known limitations and migration notes.
- Updated [`README.md`](../../../README.md) Documentation link to `docs/RELEASE_NOTES_0.10.0.md`.

---

## X4 — Packaging Verification & Artifact Hashes

Built into isolated temporary directories under `SOURCE_DATE_EPOCH=1798070400`; existing `dist/` (`mlog_py-0.8.0-py3-none-any.whl`) verified **untouched** before and after.

| Artifact | Size (bytes) | Entries | SHA-256 |
| --- | :---: | :---: | --- |
| `mlog_py-0.10.0-py3-none-any.whl` | `446,278` | `59` | `37c2a26c355d69eb1a5ef65e3045daf20a420a8405ee9e46171323ee7d365862` |
| `mlog_py-0.10.0.tar.gz` | `832,803` | `211` | `def206f78c6cb179131d5612c2fe860d3bfe46f3cb4478fd4c9b9bc833695826` |

Checks confirmed:
- **Wheel**: `Version: 0.10.0`, `Requires-Python: >=3.9`, `entry_points.txt` (`mlog = mlog:main`, `mlog-py = mlog:main`), `mlog/py.typed` present, `5` `.pyi` stubs (`mlog/__init__.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`, `mlog/mlog_registry.pyi`), `LICENSE` present, `0` `src/` or `tests/` leaks.
- **Sdist**: `PKG-INFO` `Version: 0.10.0`, `mlog/py.typed` present; omits `CHANGELOG.md` (not in `MANIFEST.in`), `docs/`, `examples/` (known limitation carried from W).
- **Clean wheel install (`/tmp` cwd, `--no-deps`)**: `CLEAN_WHEEL_SMOKE_OK 0.10.0 150`, `find_spec('src') is None`, all 3 CLI entrypoints report `0.10.0`.
- **Clean sdist install (`/tmp` cwd, `--no-deps`, build isolation enabled)**: `CLEAN_SDIST_SMOKE_OK 0.10.0 150`, `find_spec('src') is None`, all 3 CLI entrypoints report `0.10.0`. *(Note: an initial attempt with `--no-build-isolation` exited `2` because the fresh venv lacked `setuptools`; build-isolated install succeeded cleanly.)*
- **`dist/` preservation**: `['mlog_py-0.8.0-py3-none-any.whl']` untouched.

---

## X5 — Regression & Consistency Results

| Check | Result | Details |
| --- | :---: | --- |
| `python -m unittest tests.test_packaging_and_wheel -v` | **PASS** | `7 / 7` tests in `27.642s` (incl. `test_pyright_clean_wheel_typing_verification`) |
| `python run_tests.py --fast` | **PASS** | **`1480 / 1480`** in `145.29s` (`0` skipped, `0` failures, `0` errors) |
| JVM tier (`--jvm`) | *Not re-run (unchanged)* | Zero compiler/decompiler/optimizer behavior changed in Milestone X; Milestone V evidence remains `726 / 726` pass (`48.55s`), `20 / 20` benchmark `eq=True`. |
| `mlog/` ↔ `src/` `.py` mirror (excl. `mlog/__main__.py`, `mlog/mlog.py` shim) | **PASS** | `45 / 45` byte-identical, `0` mismatches |
| `.pyi` stub mirror | **PASS** | `6 / 6` pairs byte-identical, `0` mismatches |
| `optimize=False` default | **PASS** | Confirmed via `inspect.signature(mlog.compile_py)` |
| `git diff --check` | **PASS** | Exit `0` |
| `AGENTS.md` & staged index | **PASS** | `AGENTS.md` unchanged; `0` staged files |

---

## Remaining Publication Blockers

1. **Uncommitted & unpushed work**: Milestones R–X are uncommitted; `5` L–Q commits (`459da04`..`85ef624`) are unpushed on `main`.
2. **Remote CI unverified**: `.github/workflows/ci.yml` is untracked and has `0` remote runs; Python `3.9`–`3.13` runtime compatibility is not yet verified.
3. **Local packaging linters unavailable**: `twine` (`twine check --strict`) and `check-wheel-contents` are not installed locally (configured in `.github/workflows/publish.yml`).
4. **Release tag & dirty `dist/`**: Do not upload from stale local `dist/mlog_py-0.8.0-py3-none-any.whl`; create **annotated** tag `v0.10.0` and publish GitHub Release `mlog-py v0.10.0` (only after remote CI passes) to trigger PyPI Trusted Publishing.

---

## Proposed Commit Grouping for Eventual Release

*(Do not execute automatically; no commits were created in Milestone X.)*

1. **`test(harness): fix arc.Events listener leak in MindustryHarness.resetWorld()`**
   - `tools/harness/MindustryHarness.java`
2. **`fix(optimizer): align raw opcode metadata, barrier handling, and Rule 3 folding (Milestones R–S)`**
   - `mlog/optimizer.py`, `src/optimizer.py`, `run_tests.py`, `tests/optimizer_corpus.py`, `tests/optimizer_diff_harness.py`, `tests/test_milestone_r_optimizer.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_s_optimizer.py`, `tests/test_milestone_s_jvm.py`, `docs/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md`, `docs/MILESTONE_S_OPTIMIZER_INTEGRATION.md`
3. **`perf(compiler): add 20-workload benchmark suite and hot-path optimizations (Milestone T)`**
   - `mlog/compiler.py`, `src/compiler.py`, `mlog/emitter.py`, `src/emitter.py`, `mlog/validator.py`, `src/validator.py`, `mlog/ir.py`, `src/ir.py`, `mlog/errors.py`, `src/errors.py`, `tools/benchmark_compiler.py`, `tests/test_milestone_t_perf.py`, `docs/MILESTONE_T_COMPILER_PERFORMANCE.md` *(coordinate overlapping hunks in `optimizer.py`/`emitter.py`/`validator.py` if splitting R–S vs T vs U)*
4. **`fix(compat): preserve Python 3.9 static compat, custom IR subclasses, and compile_py docstring (Milestone U)`**
   - `tests/test_milestone_u_compat.py`, `docs/MILESTONE_U_API_COMPATIBILITY.md`, plus the non-version hunks of `mlog/__init__.py` and `src/mlog.py` *(or commit `mlog/__init__.py`/`src/mlog.py` together in commit 6 if not splitting hunks)*
5. **`ci: add Python 3.9–3.14 test and packaging verification matrix`**
   - `.github/workflows/ci.yml`
6. **`chore(release): prepare mlog-py 0.10.0`**
   - `pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, `tests/test_packaging_and_wheel.py`, `CHANGELOG.md`, `README.md`, `docs/RELEASE_NOTES_0.10.0.md`, `docs/MILESTONE_V_RELEASE_CANDIDATE.md`, `docs/MILESTONE_W_FINAL_FREEZE.md`, `docs/MILESTONE_X_VERSION_BUMP.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`
