# Handoff: Milestone B11 — `v0.11.0` Official Release Execution

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini Helium (High)
- **Status**: **done** — **`PASS — v0.11.0 RELEASED AND PYPI VERIFIED`**
- **Published Version**: **`v0.11.0`** (`0.11.0`, live on GitHub Releases & PyPI)
- **Previous Published Version (Still Available)**: `v0.10.0` (`139557110b96a002f765162768c19963ac8ad685`)
- **Release Tag**: `v0.11.0` (annotated object `79cf0e607aea6992b0da3956c7963c2ce7a95c71` -> commit `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11`)
- **GitHub Release**: [`https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0`](https://github.com/annguyen2k8/mlog-py/releases/tag/v0.11.0)
- **PyPI Release**: [`https://pypi.org/project/mlog-py/0.11.0/`](https://pypi.org/project/mlog-py/0.11.0/)
- **Publish Workflow Run**: [`51769465330`](https://github.com/annguyen2k8/mlog-py/actions/runs/51769465330) (`completed / success`)
- **Pre-release CI Run**: [`51767843673`](https://github.com/annguyen2k8/mlog-py/actions/runs/51767843673) (`6/6` green)
- **Python Support Policy**: **`requires-python = ">=3.11"`** (`3.11`–`3.14` supported/CI-verified; `3.9`/`3.10` dropped; **`3.15` deferred/unsupported**)
- **Default Semantic Baseline (Unchanged)**: Mindustry **`v160.7`** (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, `archash=7445105cd2`, `lz4-java:1.10.2`)
- **Milestone B11 Report**: [`docs/MILESTONE_B11_RELEASE_EXECUTION.md`](MILESTONE_B11_RELEASE_EXECUTION.md)
- **Previous Report**: [`docs/MILESTONE_B10_RELEASE_PREPARATION.md`](MILESTONE_B10_RELEASE_PREPARATION.md)
- **Release Notes**: [`docs/RELEASE_NOTES_0.11.0.md`](RELEASE_NOTES_0.11.0.md)
- **ADR**: [`docs/adr/0006-mindustry-baseline-policy.md`](adr/0006-mindustry-baseline-policy.md)

---

## 1. Executive Summary

- Verified `origin/main` at `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11`, CI run `51767843673` (`6/6` green), `version = "0.11.0"`, `requires-python = ">=3.11"`, zero runtime dependencies, CI matrix `3.11`–`3.14`, clean working tree, and release notes matching `v0.10.0..e65aac6`.
- Created and pushed annotated tag `v0.11.0` (`79cf0e607aea6992b0da3956c7963c2ce7a95c71` -> `e65aac6acc92d1d37fbff9674de1a1c8d7fd1b11`).
- Created GitHub Release `mlog-py v0.11.0` using `docs/RELEASE_NOTES_0.11.0.md` verbatim.
- Automated `.github/workflows/publish.yml` run `51769465330` succeeded in `1m3s`: build, `twine check --strict` (`PASSED` for wheel and sdist), `check-wheel-contents` (`OK`), clean-venv wheel smoke test, and OIDC Trusted Publishing (`200 OK` for both artifacts).
- Independently verified PyPI JSON API, downloaded wheel (`sha256: 87f3cf46...`, `448503` bytes, `0` `src/` entries) and sdist (`sha256: 73ecdd84...`, `843021` bytes, `1` non-installed `src/mlog.pyi` entry matching `v0.10.0`), verified `Requires-Python: >=3.11` and zero `Requires-Dist`, and passed clean-venv smoke tests for wheel, sdist, and direct `pip install mlog-py==0.11.0` from PyPI.
- Confirmed `v0.10.0` remains available on both GitHub Releases and PyPI.
- `v0.12.0` development has **not** been started.

---

## 2. Next Actions

1. No release actions remain for `v0.11.0`.
2. Future optional follow-ups (separate milestone when authorized): dispatch `mindustry-v160-9.yml` manually to test experimental `v160.9`, address PEP 604 (`UP007`/`UP045`), revisit Python `3.15` once toolchain/build backend are ready, and optionally exclude `src/mlog.pyi` from sdist builds.

---

## 3. Open / Deferred Items

- Stale gitignored `dist/mlog_py-0.8.0-py3-none-any.whl` remains untouched in `dist/`.
- Sdist contains `1` non-installed entry `mlog_py-0.11.0/src/mlog.pyi` (same as `v0.10.0`; wheels and installs contain zero `src/`).
- Python `3.15` remains **deferred / unsupported / unverified**.
- Ruff `UP007` (`224` sites) and `UP045` (`1,326` sites) remain ignored for a separate pure-style follow-up.
- `mindustry-v160-9.yml` has not yet been manually dispatched end-to-end.
- Pre-existing B7/B8 minor items unchanged (`B017` `message`/`cutscene`, historical doc citation drift, `typing.*` in `metadata.py` stub templates, `in`/`not in` rejected with `CompileError`, `0 / 0 -> null` on `v160.7`).
