# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: in-progress
- **Goal**: Execute `v0.13.0` Beat 1 (`M1` -> `M3`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed M1 (Wave 2C — Mirror Sync Automation & PEP 604 Typing Modernization)**:
  - Added [`tools/sync_src_mirror.py`](tools/sync_src_mirror.py) supporting `--check` (CI drift/stale/shim verification) and `--write` (canonical `mlog/` -> `src/` + root `mlog.pyi` + `src/__init__.py` shim synchronization).
  - Added unit/regression suite [`tests/test_sync_src_mirror.py`](tests/test_sync_src_mirror.py) covering `--check`, `--write`, drift/missing/stale cleanup, root stub parity, shim forwarding updates, and CI/pyproject policy assertions.
  - Wired `python tools/sync_src_mirror.py --check` into the `lint` job in [`.github/workflows/ci.yml`](.github/workflows/ci.yml).
  - Removed deferred `UP007` and `UP045` ignores from [`pyproject.toml`](pyproject.toml), modernized all legacy `Union[X, Y]` / `Optional[X]` annotations across `mlog/`, `tests/`, `tools/`, `examples/`, and `src/` mirrors to PEP 604 (`X | Y`, `X | None`).

## Next

1. **M2 (Wave 2A.2+)**: Modularize `mlog/content_dataflow.py` (`7,869` LOC) and `mlog/decompiler/structurer.py` (`1,882` LOC) into cohesive internal modules, preserve 100% public import compatibility, sync mirrors via `tools/sync_src_mirror.py --write`, verify 100% byte-identical MLOG hashes + `--fast` + `--jvm`, update handoff, commit, and push.
2. **M3 (Wave 2B)**: Resolve package-wide `mypy` errors in `mlog/` (and hand-maintained `.pyi` stubs), add mandatory `mypy mlog` CI gate in `.github/workflows/ci.yml`, sync mirrors, verify full suite, update handoff, commit, and push.

## Blocked

- none.

## Verification

- **M1 (`Wave 2C`)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`55 mirrored targets + src/__init__.py shim`).
  - `ruff check .` (zero ignores, `UP007`/`UP045` enabled): exit `0`.
  - `isort --check-only .`: exit `0`.
  - Byte-identical MLOG/decompiler hash parity: `40/40` benchmarks (`opt=False/True`), `48/48` compiler examples (`opt=False/True`), `24/24` decompiler outputs identical to `v0.12.0` baseline.
  - `python run_tests.py --fast -v` + `verify_ci_fast_hygiene.py`: **`1,609/1,609` passed**, `0` skips (`5/5` mirror parity).
  - `python run_tests.py --jvm`: **`751/751` passed**, `0` skips (Mindustry `v160.9` JVM) -> **`2,360/2,360` PASSED**.
