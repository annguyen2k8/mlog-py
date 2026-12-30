# Task handoff

- **Updated**: 2026-12-30
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Audit repository, check `LICENSE` compliance, and prepare the `v0.13.0` release on `main` with full verification.

## Done

- **Completed all `v0.13.0` roadmap milestones (`M1`–`M8`)**:
  - Beat 1: `M1` (`8effb14`), `M2` (`0f566ab`), `M3` (`79401c3`).
  - Beat 2: `M4` (`31560da`, ADR-007), `M5` (`8ddf11b`).
  - Beat 3: `M6` (`9b6f286`), `M7` (`edfd4d8`), `M8` (`4b29448`).
- **Audited `LICENSE` & Packaging Metadata**:
  - Confirmed [`LICENSE`](LICENSE) requires **no changes**: verbatim MIT License, `Copyright (c) 2026 Anzuno`, matching `pyproject.toml` (`license = "MIT"`, PEP 639 `Metadata-Version: 2.4`, `License-Expression: MIT`, `License-File: LICENSE`, bundled at `.dist-info/licenses/LICENSE` in wheel and root `LICENSE` in sdist), with zero third-party/GPL code shipped in the package.
- **Prepared `v0.13.0` Release**:
  - Bumped version from `0.12.0` to `0.13.0` in [`pyproject.toml`](pyproject.toml), [`mlog/__init__.py`](mlog/__init__.py), [`mlog/checker.py`](mlog/checker.py), and synced mirrors [`src/mlog.py`](src/mlog.py) & [`src/checker.py`](src/checker.py).
  - Updated [`CHANGELOG.md`](CHANGELOG.md) with `[0.13.0] - 2026-12-30`, authored [`docs/RELEASE_NOTES_0.13.0.md`](docs/RELEASE_NOTES_0.13.0.md), and updated [`README.md`](README.md).
  - Added explicit `mlog/arrays.pyi` wheel & sdist packaging assertions in [`tests/test_packaging_and_wheel.py`](tests/test_packaging_and_wheel.py) and [`.github/workflows/publish.yml`](.github/workflows/publish.yml).

## Next

1. Tag and publish `v0.13.0` once GitHub Actions `CI` is green on `main`:
   - `git tag -a v0.13.0 -m "Release v0.13.0" && git push origin v0.13.0`
   - Create GitHub Release `v0.13.0` using `docs/RELEASE_NOTES_0.13.0.md` (which triggers `.github/workflows/publish.yml` OIDC PyPI publish).
2. Begin `v0.14.0` milestones per `docs/ROADMAP.md` when ready.

## Blocked

- none.

## Verification

- `python tools/sync_src_mirror.py --check`: exit `0` (`68 mirrored targets + src/__init__.py shim`).
- `ruff check .`: exit `0`.
- `isort --check-only .`: exit `0`.
- `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 63 source files`).
- `mypy --no-native-parser --python-version 3.11 mlog`: exit `0` (`Success: no issues found in 63 source files`).
- `mypy --no-native-parser mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 2 source files`).
- `python run_tests.py --fast -v` + `python tools/verify_ci_fast_hygiene.py`: **`1,666/1,666` passed (`5/5` mirror parity)**, `0` skips (includes `0.13.0` wheel/sdist build, `mlog/arrays.pyi` & `LICENSE` packaging checks, and clean-venv smoke tests).
- `python run_tests.py --jvm`: **`766/766` passed**, `0` skips (real Mindustry `v160.9` JVM) -> **`2,432/2,432` PASSED**.
