# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: in-progress
- **Goal**: Execute `v0.13.0` Beat 1 (`M1` -> `M3`) sequentially per `docs/ROADMAP.md` with full verification, handoff updates, and direct commits/pushes to `origin/main` after each milestone passes 100%.

## Done

- **Completed M1 (`8effb14`, Wave 2C — Mirror Sync Automation & PEP 604 Typing Modernization)**:
  - Added [`tools/sync_src_mirror.py`](tools/sync_src_mirror.py) (`--check` and `--write`) and [`tests/test_sync_src_mirror.py`](tests/test_sync_src_mirror.py), wired `--check` into `.github/workflows/ci.yml`, removed `UP007`/`UP045` ignores from `pyproject.toml`, and modernized annotations across the repo to PEP 604 (`X | Y`, `X | None`).
- **Completed M2 (Wave 2A.2+ — Modularize Remaining High-LOC Modules)**:
  - Split `mlog/content_dataflow.py` (`7,869` -> `614` LOC) into 6 cohesive internal modules with 100% top-level import compatibility:
    - `mlog/_content_dataflow_lattice.py` (abstract value lattice, models, provenance DAG)
    - `mlog/_content_dataflow_expr.py` (AST expression evaluation, lookup resolution, target assignment)
    - `mlog/_content_dataflow_project.py` (call graph, Tarjan SCC, cross-module project resolution)
    - `mlog/_content_dataflow_interproc.py` (interprocedural summary & SCC fixpoint mixin)
    - `mlog/_content_dataflow_walker.py` (intra-module flow-sensitive Python AST walker)
    - `mlog/_content_dataflow_mlog.py` (MLOG IR dataflow analyzer)
  - Split `mlog/decompiler/structurer.py` (`1,882` -> `272` LOC) into 2 cohesive internal modules with 100% top-level import compatibility:
    - `mlog/decompiler/_structurer_analysis.py` (dominators, natural loops, reducibility, latch plans)
    - `mlog/decompiler/_structurer_regions.py` (structured region builders & unstructured fallback helpers)
  - Synchronized all `src/` mirrors and `src/__init__.py` shim tuples automatically via `python tools/sync_src_mirror.py --write`.

## Next

1. **M3 (Wave 2B)**: Resolve all static typing errors across `mlog/` (and hand-maintained `.pyi` stubs), add mandatory `mypy mlog` gate to the `lint` job in `.github/workflows/ci.yml`, sync mirrors via `tools/sync_src_mirror.py --write`, verify full suite (`mypy mlog`, `ruff`, `isort`, mirror check, `--fast` + hygiene, `--jvm`), update handoff to `done` for Beat 1, commit, and push.

## Blocked

- none.

## Verification

- **M1 (`8effb14`, Wave 2C)**: `sync_src_mirror.py --check` (`0`), `ruff check .` (`0`), `isort --check-only .` (`0`), 100% hash parity, `--fast -v` + hygiene (`1,609/1,609`, `0` skips), `--jvm` (`751/751`, `0` skips) -> **`2,360/2,360` PASSED**.
- **M2 (`Wave 2A.2+`)**:
  - `python tools/sync_src_mirror.py --check`: exit `0` (`63 mirrored targets + src/__init__.py shim`).
  - `ruff check .`: exit `0`.
  - `isort --check-only .`: exit `0`.
  - Byte-identical MLOG/decompiler hash parity: `40/40` benchmarks (`opt=False/True`), `48/48` compiler examples (`opt=False/True`), `24/24` decompiler outputs identical to `v0.12.0` baseline.
  - `python run_tests.py --fast -v` + `verify_ci_fast_hygiene.py`: **`1,609/1,609` passed**, `0` skips (`5/5` mirror parity).
  - `python run_tests.py --jvm`: **`751/751` passed**, `0` skips (Mindustry `v160.9` JVM) -> **`2,360/2,360` PASSED**.
