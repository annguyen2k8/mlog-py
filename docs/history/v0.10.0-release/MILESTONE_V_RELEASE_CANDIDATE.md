# Milestone V — Release Candidate Preparation (`mlog-py 0.9.0`)

- **Date**: `2026-12-24`
- **Target Version**: `0.9.0` (Release Candidate — **not published, not tagged, not committed, not staged**)
- **Target Engine**: Mindustry v8 (`v160.7`)
- **Environment**: Linux `aarch64` (Android/Termux), `Python 3.14.10`, `OpenJDK 21.0.13.1`, `build 1.6.1`, `setuptools 84.0.0`, `wheel 0.48.0`
- **Release Notes**: `docs/RELEASE_NOTES_0.9.0.md` *(superseded by [`docs/RELEASE_NOTES_0.10.0.md`](../../RELEASE_NOTES_0.10.0.md) in Milestone X)*

---

## Release Readiness Checklist

| Item | Status | Evidence / Notes |
| --- | :---: | --- |
| Version consistency (`pyproject.toml`, `mlog/__init__.py`, `src/mlog.py`, `src/__init__.py`, CLI `--version`) | **PASS** | All report `0.9.0`; `mlog`, `mlog-py`, and `python -m mlog` verified. |
| `LICENSE` & repository metadata (`pyproject.toml`, `MANIFEST.in`) | **PASS** | MIT License, `License-Expression: MIT`, `License-File: LICENSE`, URLs, classifiers, zero runtime deps. |
| `README.md` & `CHANGELOG.md` updated for `0.9.0` | **PASS** | Fixed overclaimed Python 3.9 runtime testing statement; documented `-O`/`--optimize` and `optimize=False` default; updated test count (`2,200+`); updated `CHANGELOG.md` with Milestones G–U. |
| `docs/RELEASE_NOTES_0.9.0.md` prepared | **PASS** | Covers Milestones G–U; distinguishes intentional behavior changes from bug fixes. |
| Package exports & generated `.pyi` stubs | **PASS** | `mlog/py.typed` + all 5 `.pyi` stubs packaged in wheel; zero `src/` or `tests/` leakage in wheel. |
| CLI entry points (`mlog`, `mlog-py`, `python -m mlog`) | **PASS** | Verified in both clean wheel and clean sdist virtualenvs outside repo cwd. |
| Python 3.9–3.14 CI matrix prepared | **PASS** | Added [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) covering `3.9`–`3.14`. |
| Python 3.9 runtime execution | **BLOCKER / NOT RUN** | No Python 3.9 interpreter installed in this Termux environment; verified statically only. Run `.github/workflows/ci.yml` before publishing. |
| Reproducible wheel build (`SOURCE_DATE_EPOCH`) | **PASS** | Identical SHA-256 across two independent isolated builds. |
| Reproducible sdist build (`SOURCE_DATE_EPOCH`) | **PARTIAL** | `0` file-content diffs across 211 members; tar/gzip mtimes on 15 generated/directory entries and gzip header differ (setuptools behavior). |
| Stale pre-existing `dist/mlog_py-0.8.0-py3-none-any.whl` | **NOTE / CLEANUP** | Untracked/gitignored older `0.8.0` wheel left untouched in `dist/` (do not publish from this dirty `dist/`). |
| Global Termux site-packages `mlog-py 0.8.1` | **NOTE** | Pre-existing unrelated global install outside repo scope (unaffected; clean venvs resolve `0.9.0`). |
| Uncommitted working tree (Milestones R + S + T + U + V) | **BLOCKER FOR TAG** | Intentionally uncommitted/unstaged per restrictions; review and commit before tagging `v0.9.0`. |
| Full test suites (`--fast`, `--jvm`, `--all`) & benchmark | **PASS** | `1480/1480`, `726/726`, `2206/2206`, benchmark `20/20 eq=True`. |
| `mlog/` ↔ `src/` mirror consistency | **PASS** | `45 / 45` mirrored `.py` pairs byte-identical (`0` mismatches). |
| `optimize=False` default & `AGENTS.md` untouched | **PASS** | Confirmed via `inspect.signature(compile_py)` and `git diff --stat AGENTS.md`. |

---

## V1 — Release Readiness Audit Findings

### Issues Found and Addressed
1. **Missing CI workflow**: `.github/workflows/` contained only `publish.yml` (Python `3.12` on release publish). Added [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) for Python `3.9`–`3.14` matrix testing and clean-venv wheel/sdist checks.
2. **Overclaimed Python 3.9 runtime testing in `README.md`**: Line 33 previously stated `"supported and tested on Python 3.9, 3.10, 3.11, 3.12, 3.13, and 3.14"`. Updated to honestly reflect Python `3.14` runtime verification, static Python `3.9` checks, and the CI matrix.
3. **Missing opt-in optimizer documentation in `README.md`**: Compiler flags omitted `-O, --optimize`, `--no-fold-constants`, `--no-validate`, and `--mindustry`, and the Python API snippet did not state that `optimize=False` is the default and `optimize=True` is opt-in. Added all of these.
4. **Stale test count in `README.md`**: Updated `"1,300+ Automated Tests"` to `"2,200+ Automated Tests"`.
5. **Stale `CHANGELOG.md`**: `[0.9.0]` was dated `2026-11-08` and did not cover Milestones G–U. Updated to `2026-12-24 (Release Candidate)` with structured Added / Changed / Fixed entries covering G–U.
6. **Stale `dist/` artifact**: `dist/mlog_py-0.8.0-py3-none-any.whl` (`189,305` bytes, `2026-11-01`, gitignored) remains in `dist/`. Left untouched to preserve existing workspace files; build RC artifacts into clean scratch dirs instead.

### Verified Clean
- **`pyproject.toml`**: `name = "mlog-py"`, `version = "0.9.0"`, `requires-python = ">=3.9"`, MIT license, scripts `mlog = "mlog:main"` and `mlog-py = "mlog:main"`, `include = ["mlog*"]`, `exclude = ["src*", "tests*", "tools*", "examples*"]`, `package-data` includes `py.typed` and `*.pyi`/`*/*.pyi`.
- **`LICENSE`**: MIT License (`Copyright (c) 2026 Anzuno`), included in both wheel (`License-File: LICENSE`) and sdist.
- **Links**: Zero broken local documentation links in `README.md` and `examples/README.md` (regex check only matched `Array[T](size)` prose).
- **API & CLI signatures**: Verified live against `mlog.__version__`, `inspect.signature()`, and `python -m mlog {compile,decompile,analyze,validate} --help`.

---

## V2 — Python Compatibility Matrix

| Python Version | Status | Evidence |
| --- | :---: | --- |
| **3.9** | Static check only (CI configured) | AST scan across all `mlog/**/*.py`: `0` unguarded PEP 604 runtime `X \| Y` annotations, `0` unconditional `dataclass(slots=...)`, `0` `match`/`case`, `0` `except*`, `0` `zip(strict=...)`, `0` 3.10+ stdlib/typing imports, `ast.Match`/`ast.TryStar` guarded via `hasattr`. **No runtime interpreter available in Termux.** |
| **3.10** | CI configured | Not installed locally; covered by `.github/workflows/ci.yml`. |
| **3.11** | CI configured | Not installed locally; covered by `.github/workflows/ci.yml`. |
| **3.12** | CI configured | Not installed locally; also used by `publish.yml`. |
| **3.13** | CI configured | Not installed locally; covered by `.github/workflows/ci.yml`. |
| **3.14** (`3.14.10`) | **Runtime Verified** | Full fast (`1480/1480`), JVM (`726/726`), all (`2206/2206`), benchmark (`20/20`), clean wheel venv, and clean sdist venv. |

Unavailable tools/environments noted honestly: Python `3.9`–`3.13`, `actionlint`, `pyyaml`, `twine`, and `check-wheel-contents` are not installed in this environment.

---

## V3 — Release Artifact Verification

Built twice in isolated environments via `python -m build` with `SOURCE_DATE_EPOCH=1798070400` into clean scratch directories (leaving pre-existing `dist/` untouched):

| Artifact | Size (bytes) | SHA-256 | Reproducible? |
| --- | ---: | --- | :---: |
| `mlog_py-0.9.0-py3-none-any.whl` | `446,241` | `b1923ece9c649364de304ff3c1bb0b0397240d3bbe6dbc71ca15a93f7fad44df` | **Yes** (byte-for-byte identical across 2 builds) |
| `mlog_py-0.9.0.tar.gz` | `832,709` | `219dc8161a0d10755a0534fe827399cfc013cf58691b5514cd9e49f7e9330831` | **Content-identical** (`0` content diffs across `211` members; 15 `egg-info`/directory mtimes + gzip header mtime vary) |

### Archive Inspection
- **Wheel (`59` entries)**: `src/*`: `[]`, `tests/*`: `[]`, `mlog/py.typed`: present, `.pyi` stubs (`5`): `mlog/__init__.pyi`, `mlog/mlog_registry.pyi`, `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi`, `mlog/decompiler/__init__.pyi`. `Metadata-Version: 2.4`, `Name: mlog-py`, `Version: 0.9.0`, `License-Expression: MIT`, `License-File: LICENSE`, `Requires-Python: >=3.9`, `entry_points.txt`: `mlog = mlog:main`, `mlog-py = mlog:main`.
- **Sdist (`211` entries)**: Includes `LICENSE`, `MANIFEST.in`, `PKG-INFO`, `README.md`, `mlog/`, `mlog.pyi`, `pyproject.toml`, `setup.cfg`, `src/`, `tests/`, `mlog/py.typed`, and all `7` `.pyi` stubs. *(Note: `CHANGELOG.md` is not included by `MANIFEST.in`.)*

### Clean Virtualenv Installation Verification (run from `/tmp`)

| Check | Wheel Venv | Sdist Venv |
| --- | :---: | :---: |
| Install mode | `pip install --no-index --no-deps --no-build-isolation` (`rc=0`) | `pip install --no-deps` with build isolation (`rc=0`) |
| `mlog --version` / `mlog-py --version` / `python -m mlog --version` | `0.9.0` / `0.9.0` / `0.9.0` | `0.9.0` / `0.9.0` / `0.9.0` |
| `mlog.__file__` isolated inside venv & `find_spec("src") is None` | **PASS** | **PASS** |
| `py.typed` + all 5 package `.pyi` stubs present | **PASS** | **PASS** |
| `compile_py(..., optimize=False)` default & `optimize=True` smoke | **PASS** | **PASS** |
| `decompile`, `decompile_with_source_map`, `content_aware=True`, `SourceMap` JSON round-trip | **PASS** | **PASS** |
| `mlog.beta.Array`, `mlog.content`, `Vars`, `IROptimizerPipeline` | **PASS** | **PASS** |
| CLI `compile` → `decompile` stdin pipe → `compile -O` | **PASS** | **PASS** |
| `examples/compiler/*.py` (excl. `roundtrip_demo.py`) | **23 / 23 PASS** | **23 / 23 PASS** |
| `examples/decompiler/*.mlog` | **12 / 12 PASS** | **12 / 12 PASS** |
| Standalone example driver scripts (`examples/*.py`, `roundtrip_demo.py`, `roundtrip_verify.py`, etc.) | **13 / 13 PASS** | **13 / 13 PASS** |

---

## V5 — Full Release Regression Results

| Check | Result | Duration | Notes |
| --- | :---: | :---: | --- |
| `python run_tests.py --fast` | **1480 / 1480 Pass** | `168.19s` | `0` skipped/failures/errors (incl. optimizer unit, SourceMap, compat) |
| `python run_tests.py --jvm` | **726 / 726 Pass** | `48.55s` | `0` skipped/failures/errors (incl. R/S differential JVM suites) |
| `python run_tests.py --all` | **2206 / 2206 Pass** | `211.08s` | `0` skipped/failures/errors |
| `python tools/benchmark_compiler.py --jvm --cold-start --warmups 1 --repeats 3` | **20 / 20 `eq=True`** | — | Determinism, idempotence, MLOG validation, JVM parity pass |
| `mlog/` ↔ `src/` mirror check | **45 / 45 identical** | — | `0` mismatches |
| `git diff --check` | **Pass** | — | Exit `0` |
| `git diff --stat AGENTS.md` | **Empty** | — | Unchanged |
| `git diff --cached --stat` | **Empty** | — | Nothing staged |

---

## Known Limitations & Remaining Blockers

### Release Blockers (Must Clear Before Publishing `0.9.0`)
1. **Uncommitted working tree**: Milestones R, S, T, U, and V changes are uncommitted/unstaged. Review and commit them locally before tagging `v0.9.0`.
2. **No Python 3.9–3.13 runtime run yet**: Only Python `3.14.10` was runtime-tested locally. Push to a branch/PR (when ready) so [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) runs on Python `3.9`–`3.14`, and run `twine check --strict` and `check-wheel-contents` (already configured in `publish.yml`).
3. **Clean `dist/` before any local build/upload**: Remove or bypass the stale gitignored `dist/mlog_py-0.8.0-py3-none-any.whl` before running local publishing checks.

### Non-Blocking Known Limitations
1. **Sdist mtime non-determinism**: Setuptools embeds wall-clock mtimes in generated `egg-info`/directory entries and the `.tar.gz` header (`0` content diffs).
2. **`CHANGELOG.md` omitted from sdist**: Not currently listed in `MANIFEST.in`.
3. **Pre-existing `mypy` errors on exact-type dispatch**: `type(x) is ...` fast paths in `optimizer.py`, `emitter.py`, and `validator.py` produce narrowing errors under `mypy` (zero runtime impact).
4. **Global Termux `mlog-py 0.8.1`**: Installed in global site-packages outside repo scope.
5. **Mindustry harness warnings**: `MindustryHarness.java` emits 3 pre-existing `sun.misc.Unsafe` `javac` warnings.
6. **Non-`__all__` namespace exposure**: `mlog/__init__.py` preserves internal/stdlib attributes outside `__all__` for backward compatibility.

---

## Recommended Release Procedure (Do Not Execute Automatically)

1. Review the uncommitted diff (`Milestones R–V`) and verify `docs/RELEASE_NOTES_0.9.0.md` and `CHANGELOG.md`.
2. Commit Milestones R–V in logical commits (or a release commit) on `main`.
3. Push `main` (when authorized) and confirm [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) passes on **all** Python versions `3.9`–`3.14`.
4. Confirm a clean checkout has no stale `dist/` artifacts.
5. Create and push annotated tag `v0.9.0` and publish the GitHub Release using `docs/RELEASE_NOTES_0.9.0.md`.
6. Let [`.github/workflows/publish.yml`](../../../.github/workflows/publish.yml) build, run `twine check --strict`, `check-wheel-contents`, clean-venv smoke test, and publish via PyPI Trusted Publishing (OIDC).
7. After PyPI publication, verify `pip install mlog-py==0.9.0` in a fresh virtualenv.
