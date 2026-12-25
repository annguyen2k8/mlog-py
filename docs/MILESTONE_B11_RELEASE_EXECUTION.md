# Milestone B11 — `v0.11.0` Official Release Execution

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Branch**: `main...origin/main`
- **Verdict**: **`PASS — v0.11.0 RELEASED AND PYPI VERIFIED`**
- **Published Version**: **`v0.11.0`** (`0.11.0`, live on GitHub Releases and PyPI)
- **Previous Release (Still Available)**: `v0.10.0` (`139557110b96a002f765162768c19963ac8ad685`, live on GitHub Releases and PyPI)
- **Target Commit (`origin/main` at release)**: `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11` (`e65aac6`)
- **Annotated Tag Object SHA**: `79cf0e607aea6992b0da3956c7963c2ce7a95c71`
- **Pre-release CI Run**: [`51767843673`](https://github.com/annguyen2k8/mlog-py/actions/runs/51767843673) (`6/6` jobs green)
- **GitHub Release URL**: [`https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0`](https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0)
- **Publish Workflow Run**: [`51769465330`](https://github.com/annguyen2k8/mlog-py/actions/runs/51769465330) (`completed / success`, `1m3s`)
- **PyPI Project URL**: [`https://pypi.org/project/mlog-py/`](https://pypi.org/project/mlog-py/)
- **PyPI Release URL**: [`https://pypi.org/project/mlog-py/0.11.0/`](https://pypi.org/project/mlog-py/0.11.0/)
- **Mindustry Baseline (Unchanged)**: `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, `archash=7445105cd2`, `lz4-java:1.10.2`)
- **Python Support Policy**: `requires-python = ">=3.11"` (supported and CI-verified on Python `3.11`–`3.14`; `3.9`/`3.10` dropped; `3.15` deferred/unsupported)

---

## 1. Pre-Release Verification

| Check | Result |
| --- | --- |
| `origin/main` and local `HEAD` | `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11` (`e65aac6`) — exact match with B10 |
| Working tree | Clean (`git status --short` empty; only gitignored `dist/` present) |
| Pre-release CI run `51767843673` | `completed / success` — all `6/6` jobs green (`Lint (Ruff & isort, Python 3.13)`, `Python 3.11`, `3.12`, `3.13`, `3.14`, `Mindustry v160.7 JVM (Python 3.13, JDK 21)`) |
| Version consistency | `mlog.__version__ == "0.11.0"`, `pyproject.toml` `version = "0.11.0"` |
| `requires-python` | `>=3.11` |
| Runtime dependencies | None (`dependencies` omitted / `requires_dist: null`) |
| CI support matrix (`.github/workflows/ci.yml`) | Python `3.11`, `3.12`, `3.13`, `3.14` |
| Release notes & changelog accuracy | Checked `docs/RELEASE_NOTES_0.11.0.md` and `CHANGELOG.md` against all `17` commits in `v0.10.0..e65aac6` (`9adc855`–`e65aac6`) |
| Existing tag conflict | None (`v0.11.0` absent locally and remotely) |
| Previous release `v0.10.0` | Live at [`releases/tag/v0.10.0`](https://github.com/annguyen2k8/mlog-py/releases/tag/v0.10.0) (`2026-12-24T10:44:37Z`) |

---

## 2. Annotated Tag & GitHub Release

- **Tag**: `v0.11.0` (annotated, message: `mlog-py v0.11.0`, matching `v0.10.0` convention)
- **Tag object SHA**: `79cf0e607aea6992b0da3956c7963c2ce7a95c71`
- **Target commit SHA**: `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11` (`type commit`)
- **Push**: Normal non-force push (`git push origin refs/tags/v0.11.0`); verified via `git ls-remote --tags origin "refs/tags/v0.11.0*"`
- **GitHub Release**:
  - URL: [`https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0`](https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0)
  - Title: `mlog-py v0.11.0`
  - Target: `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11`
  - Published: `2026-12-25T10:19:40Z` (`isDraft: false`, `isPrerelease: false`)
  - Body: `docs/RELEASE_NOTES_0.11.0.md` (verified verbatim via `diff -u`; only a single trailing newline added by GitHub API)

---

## 3. PyPI Publication Workflow (`.github/workflows/publish.yml`)

Triggered automatically by the `release` (`published`) event — no manual upload performed.

- **Run ID**: [`51769465330`](https://github.com/annguyen2k8/mlog-py/actions/runs/51769465330)
- **Result**: `completed / success` (`2026-12-25T10:19:42Z`, duration `1m3s`)
- **Job 1 — Build distribution & verify artifacts** ([`160043116258`](https://github.com/annguyen2k8/mlog-py/actions/runs/51769465330/job/160043116258), `25s`):
  - `python -m build` (`build 1.6.1`): succeeded
  - `python -m twine check --strict dist/*` (`twine 7.0.0`):
    - `Checking dist/mlog_py-0.11.0-py3-none-any.whl: PASSED`
    - `Checking dist/mlog_py-0.11.0.tar.gz: PASSED`
  - `check-wheel-contents dist/*.whl` (`check-wheel-contents 0.6.3`):
    - `dist/mlog_py-0.11.0-py3-none-any.whl: OK`
  - Clean-venv wheel smoke test: `mlog --help`, `mlog-py --help`, `mlog version: 0.11.0`, `Vars.tick: @tick`, no `src` module — passed
- **Job 2 — Publish distribution to PyPI** ([`160043336453`](https://github.com/annguyen2k8/mlog-py/actions/runs/51769465330/job/160043336453), `21s`):
  - OIDC Trusted Publishing (`pypa/gh-action-pypi-publish@release/v1`): succeeded
  - Both `mlog_py-0.11.0-py3-none-any.whl` and `mlog_py-0.11.0.tar.gz` returned `200 OK` from `https://upload.pypi.org/legacy/`
  - Published to `https://pypi.org/project/mlog-py/0.11.0/`

---

## 4. Independent Post-Release PyPI & Artifact Verification

Verified directly against PyPI JSON API (`https://pypi.org/pypi/mlog-py/json` and `https://pypi.org/pypi/mlog-py/0.11.0/json`) and freshly downloaded artifacts on Python `3.14.10`:

- **Latest PyPI version**: `0.11.0`
- **Previous version `0.10.0` present on PyPI**: `True`
- **Previous release `v0.10.0` present on GitHub**: `True` ([`releases/tag/v0.10.0`](https://github.com/annguyen2k8/mlog-py/releases/tag/v0.10.0))
- **`requires_python`**: `>=3.11`
- **`requires_dist`**: `None` (zero runtime dependencies)
- **Python classifiers**: `3`, `3 :: Only`, `3.11`, `3.12`, `3.13`, `3.14` (no `3.9`, `3.10`, or `3.15`)

### Published Artifacts

| Type | Filename | Size (bytes) | SHA-256 (verified on download) | Upload Time (UTC) |
| --- | --- | ---: | --- | --- |
| `bdist_wheel` | [`mlog_py-0.11.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/fa/10/cf160483e9109ed357ff868975bf9dd8bd469467abd06d8d5069f3fac047/mlog_py-0.11.0-py3-none-any.whl) | `448503` | `87f3cf4601348065bd0bddfe9fa5b4f08bfe435222e425c1c14ba7d4b6b54dfe` | `2026-12-25T10:20:38.207182Z` |
| `sdist` | [`mlog_py-0.11.0.tar.gz`](https://files.pythonhosted.org/packages/bd/3b/6138bc88018af5c208702112a065f930e7129177b2bc5b6b62ae43416509/mlog_py-0.11.0.tar.gz) | `843021` | `73ecdd844155a0c2dee5f987169e1e0c7df766ffd88577b7b30f234fcd7d0cc1` | `2026-12-25T10:20:39.876106Z` |

### Metadata & Install Smoke Tests (Clean Temporary Venvs, Python `3.14.10`)

- **Wheel inspection**: `59` files, `5` `.pyi` files, `0` `src/` entries; `METADATA` reports `Name: mlog-py`, `Version: 0.11.0`, `Requires-Python: >=3.11`, zero `Requires-Dist`.
- **Sdist inspection**: `214` entries; `PKG-INFO` reports `Name: mlog-py`, `Version: 0.11.0`, `Requires-Python: >=3.11`, zero `Requires-Dist`. Note: contains `1` non-installed stub entry `mlog_py-0.11.0/src/mlog.pyi` (same as `v0.10.0` sdist, which also had `1` `src/` entry); installing from sdist does not install `src`.
- **Wheel clean-venv smoke test**: `mlog --version`, `mlog-py --version`, `python -m mlog --version` report `0.11.0`; `SMOKE_OK bdist_wheel 0.11.0 3.14.10 150` (`src` absent, `if 0 < Vars.time < 10:` compiles & decompiles cleanly).
- **Sdist clean-venv smoke test**: `mlog --version`, `mlog-py --version`, `python -m mlog --version` report `0.11.0`; `SMOKE_OK sdist 0.11.0 3.14.10 150` (`src` absent, `if 0 < Vars.time < 10:` compiles & decompiles cleanly).
- **Direct PyPI install smoke test**: `pip install --no-cache-dir mlog-py==0.11.0` in a clean venv -> `PIP_PYPI_OK 0.11.0 0.11.0 150` (`src` absent).

---

## 5. Remaining Limitations & Notes

- Stale gitignored `dist/mlog_py-0.8.0-py3-none-any.whl` was left untouched (no local build was required during B11).
- The sdist includes `src/mlog.pyi` (`1` entry, matching `v0.10.0`); it is excluded from installed packages and wheels.
- Python `3.15` remains deferred / unsupported pending full toolchain and build-backend verification.
- Ruff `UP007` (`224` sites) and `UP045` (`1,326` sites) remain ignored for a separate pure-style follow-up.
- Experimental `.github/workflows/mindustry-v160-9.yml` (ID `467872101`) is active and ready for manual `workflow_dispatch`, but has not yet been dispatched end-to-end.
- Pre-existing B7/B8 minor items remain unchanged (`B017` `message`/`cutscene`, historical doc citation drift, `typing.*` in `metadata.py` stub templates, `in`/`not in` rejected with `CompileError`, `0 / 0 -> null` on `v160.7`, and minor `mlog.beta.__init__.pyi` `Array` factory typing edge cases).
- `v0.12.0` development has **not** been started in this milestone.
