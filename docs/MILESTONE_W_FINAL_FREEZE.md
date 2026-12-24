# Milestone W — Final Verification, Remote Tag Audit & Release Freeze

- **Date**: `2026-12-24`
- **Repository**: `https://github.com/annguyen2k8/mlog-py` (`origin`)
- **Branch / HEAD**: `main` at `85ef624` (`origin/main` at `beacb58`, **5 unpushed local commits**)
- **Current Version Strings in Working Tree**: `0.9.0` (**unchanged — NOT modified in Milestone W**)
- **Recommended Next Release Version**: **`0.10.0`** (tag **`v0.10.0`**, annotated)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Environment**: Linux `aarch64` (Android/Termux), `Python 3.14.10`, `build 1.6.1`, `setuptools 84.0.0`, `wheel 0.48.0`, `gh 2.105.0`, `curl 8.24.0`
- **Status**: **Freeze audit complete — NOT ready to tag/release `0.9.0` (already published!); ready for version-bump/changelog update and local release commits targeting `0.10.0`. Publication NOT ready until remote CI passes.**

> [!CAUTION]
> **Critical Discovery (W2):** `v0.9.0` **already exists** locally and on `origin` (commit `0596c23`, `2026-11-08`), is a **published GitHub Release** (`2026-11-08T05:19:11Z`, 2 assets), and is **already published on PyPI** (`mlog-py 0.9.0`, uploaded `2026-11-08T05:20:02Z` / `05:20:04Z` via GitHub Actions Run `#2`, `yanked: False`). PyPI forbids overwriting an existing version, and 32 committed commits + uncommitted Milestones R–V sit **after** `v0.9.0`. Do **not** re-tag or re-release `0.9.0`.

---

## Executive Verdict

| Gate | Status | Summary |
| --- | :---: | --- |
| Ready for local release commits (after switching docs/version to `0.10.0`)? | **Conditionally Yes** | Working tree is clean of scratch/unrelated files, mirrors are byte-identical (`45/45`), and Milestone V tests are green (`2206/2206`). **Must** first restore `[0.9.0]` in `CHANGELOG.md`, add `[0.10.0]` covering all changes since `0596c23`, rename/rewrite release notes, and bump version strings to `0.10.0`. |
| Ready to tag/release `0.9.0`? | **NO (BLOCKED)** | `v0.9.0` is already tagged, GitHub-released, and live on PyPI. |
| Ready to publish `0.10.0` to PyPI right now? | **NO (BLOCKED)** | Uncommitted R–V + 5 unpushed L–Q commits, version strings still at `0.9.0`, `.github/workflows/ci.yml` has **0 remote runs** (Python `3.9`–`3.13` runtime-unverified), and `twine` / `check-wheel-contents` are not installed locally (configured in `publish.yml`). |

---

## W1 — Working Tree & Release Scope Audit

### Git State Summary
- **HEAD**: `85ef624` (`main`), `5` commits ahead of `origin/main` (`beacb58`), `32` commits ahead of tag `v0.9.0` (`0596c23`).
- **Staged changes**: **None** (`git diff --cached --stat` is empty).
- **Whitespace check**: `git diff --check` **Pass** (exit `0`).
- **`AGENTS.md`**: **Unchanged** (`git diff --stat -- AGENTS.md` is empty).
- **Other local branches**: `feature/array` (`f97cc94`), `feature/aug-assign` (`e91a39c`), `feature/constant-folding` (`937e165`) — unrelated historical branches, untouched.

### Modified Tracked Files (`20` files; `1,255` insertions, `615` deletions)
All `20` modified tracked files belong to Milestones R–V:
- **Compiler/Optimizer/Backend (`mlog/` + `src/` mirrors, 14 files)**:
  - `mlog/__init__.py` / `src/mlog.py` (`compile_py` docstring update only; `optimize=False` default untouched)
  - `mlog/compiler.py` / `src/compiler.py`
  - `mlog/emitter.py` / `src/emitter.py`
  - `mlog/errors.py` / `src/errors.py`
  - `mlog/ir.py` / `src/ir.py`
  - `mlog/optimizer.py` / `src/optimizer.py`
  - `mlog/validator.py` / `src/validator.py`
- **Test runner & JVM harness (2 files)**: `run_tests.py`, `tools/harness/MindustryHarness.java`
- **Docs & handoffs (4 files)**: `README.md`, `CHANGELOG.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`

### Untracked Non-Ignored Files (`16` files)
All `16` belong to Milestones R–V; **no** scratch data or unrelated files detected:
- `.github/workflows/ci.yml`
- `docs/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md`, `docs/MILESTONE_S_OPTIMIZER_INTEGRATION.md`, `docs/MILESTONE_T_COMPILER_PERFORMANCE.md`, `docs/MILESTONE_U_API_COMPATIBILITY.md`, `docs/MILESTONE_V_RELEASE_CANDIDATE.md`, `docs/RELEASE_NOTES_0.9.0.md`
- `tests/optimizer_corpus.py`, `tests/optimizer_diff_harness.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_r_optimizer.py`, `tests/test_milestone_s_jvm.py`, `tests/test_milestone_s_optimizer.py`, `tests/test_milestone_t_perf.py`, `tests/test_milestone_u_compat.py`
- `tools/benchmark_compiler.py`

### Gitignored Local Artifacts (Preserved, Untouched)
- `dist/mlog_py-0.8.0-py3-none-any.whl` (`189,305` bytes, `2026-11-01`, `sha256: 79e448c35c5f1ba7ee0a1e9f567ea69f717dc588e140d4561a2c9804a08ab069`) — stale pre-existing wheel; **never upload from this dirty `dist/`**.
- `build/`, `mlog_py.egg-info/`, `.mypy_cache/`, `__pycache__/` directories.

### Release-Scope Discrepancies Found (R–V vs History / Release Notes)
1. **`CHANGELOG.md` overwrote the already-published `[0.9.0] - 2026-11-08` section** with `[0.9.0] - 2026-12-24 (Release Candidate)`, mixing Milestones G–U into the already-released `0.9.0` heading.
2. **Missing earlier post-`v0.9.0` features in `CHANGELOG.md` and `docs/RELEASE_NOTES_0.9.0.md`**: Between `v0.9.0` (`0596c23`) and `origin/main` (`beacb58`), there are **27 commits** covering major features not yet documented under a new release heading:
   - `c4e05c3` — `.pyi` stub generator & full stub audit
   - `f21f684`, `47d42c7` — typed Mindustry v160.7 static Content API (`mlog.content`) + DSL integration
   - `d92009f` — optional content-aware decompilation (`content_aware=True`)
   - `ecc967f`, `f7187e8` — static & project-wide Content Dependency Analyzer (`analyze_content`, CLI `analyze`)
   - `a1444ee` — static Content Intelligence & Validation (`validate` CLI)
   - `e757c1d` — flow-sensitive Dataflow-aware Content Analysis & Validation
   - `b275b9b` — Analysis Provenance DAG & Explainability API/CLI (`explain`)
   - `0038f0c`, `9b64fb6`, `a9323bb` — incremental project analysis caching + opt-in SQLite backend + lazy DAG reconstruction
   - `4e4b592`, `c778326`, `502353d` — intra-module & cross-module interprocedural analysis + dependency cache
   - `1290051` — differential/metamorphic/lattice/provenance test suite & soundness fixes
   - `adfeb02` — API contract, Python 3.9 AST, CLI/shim audit
   - `7d2708c`, `e84c55a`, `0273996`, `f976559` — post-test loop rotation, JVM observability, cleanup fixes
   - `3fa950c`, `038eef6`, `d3111f1`, `0a7e914`, `bf656d3`, `beacb58` — BlockArray fill/direct-target codegen, constant folding/DJE, IR peephole/CFG opts, decompiler CFG/frontend opts, audit & Milestones G–K
   - Plus **5 unpushed local commits** (`459da04`..`85ef624`: Milestones L–Q) and **uncommitted Milestones R–V**.
   - Total committed delta `v0.9.0..HEAD`: **`32` commits, `204` files changed** (`39` in `mlog/`, `40` in `src/`, `72` in `tests/`, `26` in `docs/`, `21` in `examples/`, `1` in `tools/`, `5` root files).
3. **`docs/RELEASE_NOTES_0.9.0.md`** is numbered for already-released `0.9.0` instead of `0.10.0` (and likewise only covers G–U, not the earlier `c4e05c3`–`0a7e914` additions).
4. **`docs/MILESTONE_V_RELEASE_CANDIDATE.md`** line 15 conflates clean-venv CLI output (`0.9.0`) with the global Termux install (`0.8.1`), though line 26 notes the global install separately.

---

## W2 — GitHub Remote Tag, Release & Version Audit

### Remote Configuration
```
origin  https://github.com/annguyen2k8/mlog-py (fetch)
origin  https://github.com/annguyen2k8/mlog-py (push)
```
Confirmed points to intended repository `annguyen2k8/mlog-py`. Live remote access succeeded via `git ls-remote`, GitHub REST API (`releases`, `tags`, `actions`), and PyPI JSON API.

- **`git ls-remote --heads origin`**: `refs/heads/main -> beacb58c97506ac2d7508261e9238beef5452010`
- **Local-only tags**: `[]` (none)
- **Remote-only tags**: `[]` (none)
- **Local/remote SHA mismatches**: `[]` (none)
- **Tags not reachable from `main`**: `[]` (all `13/13` reachable)

### Complete Tag & GitHub Release Inventory (`13` tags, `12` GitHub Releases)

| Tag | Tag Type | Tag Object | Target Commit (`^{}`) | Date | Reachable from `main` | GitHub Release | Release Assets | SemVer Kind |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `v0.1.0` | annotated | `3699440` | `7f4c904` | `2026-10-08` | yes | published (`mlog-py v0.1.0`) | 2 | stable |
| `v0.2.0` | annotated | `8acf8e7` | `3c629a9` | `2026-10-08` | yes | published (`mlog-py v0.2.0`) | 2 | stable |
| `v0.2.1` | annotated | `12aef94` | `ff66c60` | `2026-10-08` | yes | published (`mlog-py v0.2.1`) | 2 | stable |
| `v0.2.2` | annotated | `5a7a136` | `1068b87` | `2026-10-09` | yes | published (`mlog-py v0.2.2`) | 2 | stable |
| `v0.3.0` | annotated | `406486a` | `fc9d070` | `2026-10-09` | yes | published (`mlog-py v0.3.0`) | 2 | stable |
| `v0.3.1` | annotated | `9255ba5` | `2eb02ec` | `2026-10-10` | yes | published (`mlog-py v0.3.1`) | 2 | stable |
| **`v0.4.0`** | annotated | `37acffc` | `0b90e04` | `2026-10-10` | yes | **MISSING (HTTP 404)** | — | stable |
| `v0.5.0` | annotated | `d477031` | `a883e37` | `2026-10-12` | yes | published (`mlog-py v0.5.0`) | 2 | stable |
| `v0.6.0` | annotated | `972848b` | `e7f23e0` | `2026-10-19` | yes | published (`mlog-py v0.6.0`) | 2 | stable |
| `v0.7.0` | annotated | `63044a6` | `f059331` | `2026-10-31` | yes | published (`mlog-py v0.7.0`) | 1 | stable |
| `v0.8.0` | annotated | `ebb2617` | `2956386` | `2026-11-01` | yes | published (`mlog-py v0.8.0`) | 1 | stable |
| `v0.8.1` | annotated | `a46fc12` | `f3e83d1` | `2026-11-01` | yes | published (`mlog-py v0.8.1`) | 2 | stable |
| **`v0.9.0`** | **lightweight** | `0596c23` | `0596c23` | `2026-11-08` | yes | published (`v0.9.0`) | 2 | stable |

### Live PyPI Verification (`https://pypi.org/pypi/mlog-py/json`)
- **Latest version (`info.version`)**: **`0.9.0`** (`yanked: False`, `requires_python: >=3.9`)
- **Published releases on PyPI**: `['0.8.1', '0.9.0']`
  - `0.8.1`: `mlog_py-0.8.1-py3-none-any.whl` (`2026-11-01T05:26:50Z`), `mlog_py-0.8.1.tar.gz` (`2026-11-01T05:26:51Z`)
  - `0.9.0`: `mlog_py-0.9.0-py3-none-any.whl` (`211,651` bytes, `sha256: 39c75c5a4383dee8...`, `2026-11-08T05:20:02Z`), `mlog_py-0.9.0.tar.gz` (`447,465` bytes, `sha256: 627d487aa28bf5ea...`, `2026-11-08T05:20:04Z`)

### Tag Anomaly & Consistency Findings
1. **Existing `v0.9.0` tag + GitHub Release + PyPI release**: Present everywhere (`0596c23`).
2. **Inconsistent tag type**: `v0.1.0`–`v0.8.1` are all **annotated** tags; `v0.9.0` is a **lightweight** tag. (Use an annotated tag for `v0.10.0`.)
3. **Tag without GitHub Release**: `v0.4.0` exists locally and remotely as an annotated tag (`37acffc` → `0b90e04`), but has **no** GitHub Release (`HTTP 404`). Non-blocking historical gap.
4. **Release naming inconsistency**: Releases `v0.1.0`–`v0.8.1` are named `mlog-py vX.Y.Z`; `v0.9.0` is named `v0.9.0`.
5. **No duplicate or bare tags**: All `13` tags consistently use `vX.Y.Z` prefix; no bare `0.9.0` tag exists.
6. **No prereleases**: `0` alpha/beta/rc tags locally, remotely, or on GitHub Releases.
7. **Latest published stable version**: **`v0.9.0` (`0.9.0`)**.
8. **Latest prerelease version**: **none**.

### Version Decision & Reasoning
- **Recommendation**: **Do NOT keep `0.9.0`. Select `0.10.0` (annotated tag `v0.10.0`).**
- **Why NOT `0.9.0`**: Already tagged on `origin`, published as a GitHub Release (`2026-11-08`), and live on PyPI (`yanked: False`). PyPI prohibits re-uploading identical version filenames; reusing `v0.9.0` would violate tag immutability and break downstream reproducibility.
- **Why NOT `0.9.1`**: Under SemVer (`0.y.z`), patch bumps are for backward-compatible bug fixes only. The `32` commits + R–V changes since `v0.9.0` add major new public APIs and CLI subcommands (`mlog.content`, `content_aware=True`, `analyze_content` / `analyze`, `validate`, `explain` / Provenance DAG, incremental caching + SQLite backend, interprocedural & cross-module analysis, opt-in `IROptimizerPipeline` / `-O`), plus intentional validation/scoping tightening (semicolon rejection, `select` condition validation, shadowing rules, slotted IR dataclasses on 3.10+).
- **Why `0.10.0` over `1.0.0`**: Matches the repository's established `0.y.z` minor-bump cadence (`0.5.0` → `0.6.0` → `0.7.0` → `0.8.0` → `0.9.0`), keeps `Development Status :: 4 - Beta` accurate while `mlog.beta` and Python `3.9`–`3.13` CI remain under stabilization, and reserves `1.0.0` for an explicit maintainer stability commitment.
- **Optional prerelease alternative**: If the maintainer wants to exercise `.github/workflows/ci.yml` and gather feedback before finalizing, **`0.10.0rc1`** is also valid — otherwise `0.10.0` directly once CI passes.
- **Version files NOT modified in Milestone W** (to be updated together in a future release-prep commit):
  - `pyproject.toml:7`
  - `mlog/__init__.py:205`
  - `src/mlog.py:205` (must stay byte-identical to `mlog/__init__.py`)
  - `tests/test_packaging_and_wheel.py:180`

---

## W3 — CI Workflow Validation

### Local Inspection of `.github/workflows/ci.yml` (untracked)
- **Triggers**: `push` (`main`), `pull_request` (`main`), `workflow_dispatch`.
- **Permissions**: `contents: read` (least-privilege).
- **Matrix**: `ubuntu-latest`, Python `["3.9", "3.10", "3.11", "3.12", "3.13", "3.14"]`, `fail-fast: false`.
- **Steps**: `actions/checkout@v7` → `actions/setup-python@v7` → `python --version` → `python run_tests.py --fast` → `pip install --upgrade pip build` → `python -m build --outdir "$DIST_DIR"` → separate clean venv installs (`--no-deps`) of wheel and sdist → `/tmp`-cwd smoke tests (`mlog`, `mlog-py`, `python -m mlog` `--version`, `find_spec('src') is None`, `compile_py`, `optimize=True`, `decompile`, `decompile_with_source_map`).
- **Bash syntax validation**: Extracted embedded shell script (`lines 40–71`) passes `bash -n` (exit `0`).
- **Notable gaps**:
  1. `ci.yml` does **not** run `twine check --strict` or `check-wheel-contents` (those only run in `publish.yml` on `release: [published]`).
  2. `ci.yml` does **not** run the JVM test suite (no Mindustry/Arc checkout in CI).
  3. `ci.yml` uses `actions/checkout@v7` and `actions/setup-python@v7` (verified working in `publish.yml` Run `#2`; Python `3.9` availability under `setup-python@v7` is **unverified** until executed on GitHub Actions).
  4. `ci.yml` is **not** required before `publish.yml` triggers (no cross-workflow gate / branch-protection check documented).

### Local Inspection of `.github/workflows/publish.yml` (tracked)
- **Trigger**: `release: types: [published]`.
- **Permissions**: top-level `contents: read`; `publish-to-pypi` job adds `id-token: write` (PyPI Trusted Publishing via OIDC).
- **Build job**: Python `3.12`, installs `build twine check-wheel-contents`, runs `python -m build`, `python -m twine check --strict dist/*`, `check-wheel-contents dist/*.whl`, smoke tests installed wheel from `/tmp` (`mlog --help`, `mlog-py --help`, imports, `Vars.tick`, `find_spec('src') is None`), uploads `dist/` artifact (`retention-days: 7`).
- **Publish job**: downloads artifact, publishes via `pypa/gh-action-pypi-publish@release/v1` to environment `pypi`.
- **Notable gaps**:
  1. Does **not** smoke-test the `.tar.gz` sdist (only the wheel).
  2. Does **not** assert `mlog --version` matches the release tag.
  3. Runs on Python `3.12` only.

### Actual Remote GitHub Actions Results (GitHub API)
- **Active workflows registered on GitHub**: `Publish to PyPI` (`.github/workflows/publish.yml`) **only**. (`CI` / `.github/workflows/ci.yml` is untracked and has **0 runs**.)
- **Total workflow runs**: `2`
  - **Run `#2`** (`42450301875`, `2026-11-08T05:19:13Z`): `Publish to PyPI` on `v0.9.0` (`0596c23`, event `release`) — **`completed / success`** (both jobs and all steps passed, including `twine check --strict`, `check-wheel-contents`, wheel smoke test, and PyPI publish).
  - **Run `#1`** (`41276604767`, `2026-11-01T05:20:59Z`): `Publish to PyPI` on `v0.8.1` (`f3e83d1`, event `release`) — **`completed / success`**.
- **Remote CI status for Python `3.9`–`3.14` on current tree**: **UNVERIFIED** (no remote `ci.yml` run exists yet).
- **Runtime compatibility statement**: Only **Python `3.14.10`** is runtime-verified locally. **Python `3.9`–`3.13` runtime compatibility is NOT claimed** — Python `3.9` is static-AST-checked only (`0` issues).

---

## W4 — Distribution Completeness

Built fresh artifacts into isolated temp directories (`SOURCE_DATE_EPOCH=1798070400`, leaving existing `dist/` untouched).

### Configuration Audit
- **`pyproject.toml`**: `name = "mlog-py"`, `version = "0.9.0"` (pending bump to `0.10.0`), `requires-python = ">=3.9"`, `license = "MIT"`, `readme = "README.md"`, zero runtime dependencies, CLI scripts `mlog = "mlog:main"` and `mlog-py = "mlog:main"`, `packages.find` includes `mlog*` and excludes `src*`, `tests*`, `tools*`, `examples*`, `package-data` includes `py.typed`, `*.pyi`, `*/*.pyi`.
- **`MANIFEST.in`** (`4` lines):
  ```
  include mlog/py.typed
  recursive-include mlog *.pyi
  include mlog.pyi
  include src/mlog.pyi
  ```

### Artifact Inspection (temp builds, `version = 0.9.0` current tree)
- **Wheel** (`mlog_py-0.9.0-py3-none-any.whl`, `446,241` bytes, `59` entries; byte-for-byte reproducible in Milestone V under `SOURCE_DATE_EPOCH=1798070400`, `sha256: b1923ece9c649364de304ff3c1bb0b0397240d3bbe6dbc71ca15a93f7fad44df`):
  - `src/` leakage: **none** (`[]`)
  - `tests/` leakage: **none** (`[]`)
  - `mlog/py.typed`: **present**
  - `.pyi` stubs (`5`): `mlog/__init__.pyi`, `mlog/mlog_registry.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`
  - `LICENSE`: **present** (`mlog_py-0.9.0.dist-info/licenses/LICENSE`)
  - `dist-info`: `licenses/LICENSE`, `METADATA`, `WHEEL`, `entry_points.txt`, `top_level.txt`, `RECORD`
  - `CHANGELOG.md` / `RELEASE_NOTES`: **absent** (standard for wheels; README is in `METADATA`).
- **Sdist** (`mlog_py-0.9.0.tar.gz`, `211` entries; `832,693` / `832,699` / `832,698` bytes across W builds vs `832,709` in V):
  - Included: `README.md`, `LICENSE`, `MANIFEST.in`, `pyproject.toml`, `PKG-INFO`, `setup.cfg`, `mlog/`, `mlog/py.typed`, `mlog.pyi`, `src/mlog.pyi`, all `7` `.pyi` stubs, `tests/` (`137` entries).
  - **Omitted**: **`CHANGELOG.md`** (not in `MANIFEST.in`), **`docs/`** (including release notes and milestone reports), **`examples/`** (`0` entries). *(Add `include CHANGELOG.md` to `MANIFEST.in` if desired inside future sdists; `docs/` and `examples/` are optional.)*
- **Sdist Reproducibility Limitation (Verified Twice Back-to-Back)**:
  - Under `SOURCE_DATE_EPOCH=1798070400`, two consecutive `python -m build --sdist` runs produced **`0` file-content diffs** across all `211` members, **but `15` tar member mtime diffs** (root dir, `PKG-INFO`, `setup.cfg`, `mlog_py.egg-info/*`, and package directories `mlog`, `mlog/beta`, `mlog/content`, `mlog/decompiler`, `src`, `tests`) plus differing gzip header mtime/size (`832,699` vs `832,698` bytes). This is a `setuptools` sdist behavior limitation; **content is reproducible, archive bytes are not**.

### Packaging Validation Tool Availability
| Tool | Local Status | Notes |
| --- | :---: | --- |
| `build` (`1.6.1`) | Installed | Used for temp wheel/sdist builds |
| `setuptools` (`84.0.0`) / `wheel` (`0.48.0`) | Installed | Build backend |
| `twine` (`twine check --strict`) | **NOT installed** | Configured in `.github/workflows/publish.yml` (passed on `v0.9.0` Run `#2`) |
| `check-wheel-contents` | **NOT installed** | Configured in `.github/workflows/publish.yml` (passed on `v0.9.0` Run `#2`) |

---

## W5 — Final Regression & Compatibility

### Changes Since Milestone V
- Verified file mtimes across `mlog/`, `src/`, `tests/`, `tools/`, `examples/`, `.github/`, `pyproject.toml`, `MANIFEST.in`, `run_tests.py`, `README.md`, and `CHANGELOG.md` against `docs/MILESTONE_V_RELEASE_CANDIDATE.md` (`2026-12-24 14:38:26`): **`0` newer files**.
- Per Milestone W scope, full test suites and benchmark equivalence were **not** redundantly re-run because zero source/optimizer/compiler/test files changed after Milestone V.

### Fresh Checks Executed in Milestone W
| Check | Result | Details |
| --- | :---: | --- |
| `mlog/` ↔ `src/` `.py` mirror check (excl. `src/__init__.py` shim) | **PASS** | `45 / 45` byte-identical, `0` mismatches |
| `.pyi` stub mirror check | **PASS** | All `5` package stubs match `src/` ↔ `mlog/`; `mlog.pyi == src/mlog.pyi == mlog/__init__.pyi` (`68,802` bytes) |
| `compile_py(..., optimize=False)` default | **PASS** | `inspect.signature(mlog.compile_py)` confirms `optimize: bool = False`, `validate: bool = True`, `allow_functions: bool = False`, `fold_constants: bool = True`, `comments_to_print: bool = False` |
| Public API signatures (`decompile`, `decompile_with_source_map`, `__version__`) | **PASS** | `decompile(..., *, debug=False, return_source_map=False, content_aware=False)`, `mlog.__version__ == '0.9.0'` |
| Python 3.9 static AST audit (`mlog/**/*.py`) | **PASS** | `0` syntax errors (`feature_version=(3, 9)`), `0` unguarded `dataclass(slots=...)`, `0` unguarded PEP 604 runtime unions |
| CLI `--version` | **PASS (with note)** | `python -m mlog --version` -> `mlog 0.9.0`; global Termux `mlog`/`mlog-py` -> `0.8.1` (pre-existing global install outside repo; clean venvs in V resolved `0.9.0` for all 3 entry points) |
| `git diff --check` | **PASS** | Exit `0` |
| `AGENTS.md` & staged index | **PASS** | Both empty diffs |
| `dist/` integrity | **PASS** | Stale `dist/mlog_py-0.8.0-py3-none-any.whl` preserved untouched (`sha256: 79e448c3...`) |

### Milestone V Regression Evidence (No Source Changes Since V)
| Command | Exact Result | Duration | Failures / Errors / Skips |
| --- | :---: | :---: | :---: |
| `python run_tests.py --fast` | **`1480 / 1480` Pass** | `168.19s` | `0 / 0 / 0` |
| `python run_tests.py --jvm` | **`726 / 726` Pass** | `48.55s` | `0 / 0 / 0` |
| `python run_tests.py --all` | **`2206 / 2206` Pass** | `211.08s` | `0 / 0 / 0` |
| `python tools/benchmark_compiler.py --jvm --cold-start --warmups 1 --repeats 3` | **`20 / 20` `eq=True`** | — | Determinism & idempotence pass |

---

## Recommended Release Commit Grouping (Do Not Execute Automatically)

After updating version declarations to `0.10.0`, restoring `[0.9.0] - 2026-11-08` in `CHANGELOG.md`, adding `[0.10.0]` covering all `c4e05c3`–`V` changes, and creating `docs/RELEASE_NOTES_0.10.0.md`:

1. **`test(harness): fix arc.Events listener leak in MindustryHarness.resetWorld()`**
   - `tools/harness/MindustryHarness.java`
2. **`fix(optimizer): align raw opcode metadata, barrier handling, and Rule 3 folding (Milestones R–S)`**
   - `mlog/optimizer.py`, `src/optimizer.py`, `run_tests.py`, `tests/optimizer_corpus.py`, `tests/optimizer_diff_harness.py`, `tests/test_milestone_r_optimizer.py`, `tests/test_milestone_r_jvm.py`, `tests/test_milestone_s_optimizer.py`, `tests/test_milestone_s_jvm.py`, `docs/MILESTONE_R_OPTIMIZER_EQUIVALENCE.md`, `docs/MILESTONE_S_OPTIMIZER_INTEGRATION.md`
3. **`perf(compiler): add 20-workload benchmark suite and hot-path optimizations (Milestone T)`**
   - `mlog/compiler.py`, `src/compiler.py`, `mlog/emitter.py`, `src/emitter.py`, `mlog/validator.py`, `src/validator.py`, `mlog/ir.py`, `src/ir.py`, `mlog/errors.py`, `src/errors.py`, `tools/benchmark_compiler.py`, `tests/test_milestone_t_perf.py`, `docs/MILESTONE_T_COMPILER_PERFORMANCE.md` *(note: coordinate overlapping hunks in `optimizer.py`/`emitter.py`/`validator.py` if splitting R–S vs T vs U, or keep `mlog/` + `src/` pairs together)*
4. **`fix(compat): preserve Python 3.9 static compat, custom IR subclasses, and compile_py docstring (Milestone U)`**
   - `mlog/__init__.py`, `src/mlog.py`, `tests/test_milestone_u_compat.py`, `docs/MILESTONE_U_API_COMPATIBILITY.md`
5. **`ci: add Python 3.9–3.14 test and packaging verification matrix`**
   - `.github/workflows/ci.yml` *(optionally add `twine check --strict` and `check-wheel-contents` to `ci.yml` too)*
6. **`chore(release): prepare mlog-py 0.10.0`**
   - `pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, `tests/test_packaging_and_wheel.py`, `CHANGELOG.md`, `README.md`, `MANIFEST.in` *(optional `include CHANGELOG.md`)*, `docs/RELEASE_NOTES_0.10.0.md`, `docs/MILESTONE_V_RELEASE_CANDIDATE.md`, `docs/MILESTONE_W_FINAL_FREEZE.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`

---

## Remaining Blockers & Next Maintainer Actions

1. **Resolve version collision (`0.9.0` → `0.10.0`)**:
   - Bump `pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, and `tests/test_packaging_and_wheel.py` from `0.9.0` to `0.10.0` (keep `mlog/__init__.py` and `src/mlog.py` byte-identical).
   - Restore the original `[0.9.0] - 2026-11-08` section in `CHANGELOG.md` (from `git show v0.9.0:CHANGELOG.md`), and add a new `[0.10.0]` section covering **all** changes since `v0.9.0` (`c4e05c3`..`V`).
   - Create `docs/RELEASE_NOTES_0.10.0.md` (and update `README.md` link; decide whether to remove or archive `docs/RELEASE_NOTES_0.9.0.md`).
   - Re-run `python run_tests.py --fast` (especially `test_packaging_and_wheel.py`) after the version bump.
2. **Optional packaging hardening**: Add `include CHANGELOG.md` to `MANIFEST.in` if desired inside sdists, and consider adding `twine check --strict`, `check-wheel-contents`, and sdist smoke tests to `.github/workflows/ci.yml` and `publish.yml`.
3. **Commit locally** using the grouping above (`5` unpushed L–Q commits + R–W).
4. **Push `main` (when authorized) and verify `.github/workflows/ci.yml` passes on Python `3.9`–`3.14`**, confirming `setup-python@v7` supports `3.9` and all tests/builds pass remotely.
5. **Clear stale `dist/mlog_py-0.8.0-py3-none-any.whl`** before any local build/upload (or rely exclusively on `publish.yml` clean runner).
6. **Create annotated tag `v0.10.0`**, push it, and publish the GitHub Release named `mlog-py v0.10.0` using `docs/RELEASE_NOTES_0.10.0.md` so `.github/workflows/publish.yml` builds, checks (`twine` + `check-wheel-contents`), smoke-tests, and publishes to PyPI via OIDC.
7. *(Optional housekeeping)* Backfill a GitHub Release note for historical tag `v0.4.0` if desired.
8. Run `/clear` before starting the next milestone/session.
