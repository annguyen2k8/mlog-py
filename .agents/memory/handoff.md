# Task handoff

- **Updated**: 2027-01-02
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Audit all milestones (`v0.13.0`–`v1.0.0`), synchronize roadmap and shared memory, and clean up post-`v0.13.0` typing, CI, and documentation debt.

## Done

- **Completed Full Milestone Audit & Re-Structured [`docs/ROADMAP.md`](docs/ROADMAP.md)**:
  - Verified all `v0.13.0` deliverables (`M1`–`M8`, tagged & pushed at `v0.13.0` `e4a5bfb`).
  - Promoted `v0.14.0` to a structured milestone-level execution plan (`M1`–`M8`, Beats 1–3, with explicit acceptance criteria, `ADR-008`, and `ADR-009`), moving heavy multi-file Bundler + `Struct`/`BitSet`/`match`/`mlog.std` to `v0.15.0` (`ADR-010`, `ADR-011`) and Next-Gen Decompiler / Modularization Wave 2 / Multi-Processor `.msch` (`ADR-012`) to `v0.16.0` (decoupling LSP/VS Code as a companion track).
  - Corrected stale LOC counts (`mlog/metadata.py` `4,805`, `mlog/content_cache.py` `3,024`), added `mlog/__init__.py` (`2,050` → `mlog/cli.py`) to Modularization Wave 2, clarified `v1.0.0` clipboard unification (`decompile` currently has no clipboard flag), and noted the `75` legacy `src.*`-importing test files to migrate before `v1.0.0` `src/` retirement.
- **Synchronized Shared Agent Memory**:
  - Updated [`.agents/memory/context.md`](.agents/memory/context.md) to canonical `mlog/` paths (+ automated `src/` mirror), all M4–M8 modules, and the 7 generated + 3 hand-maintained `.pyi` stubs.
  - Replaced stale `v0.13.0` release instructions in [`.agents/memory/handoff.md`](.agents/memory/handoff.md).
- **Cleaned Up `v0.13.x` Typing, CI & Documentation Debt**:
  - Replaced the last two quoted `Optional["BasicBlock"]` annotations in [`mlog/decompiler/cfg.py`](mlog/decompiler/cfg.py) with `"BasicBlock | None"`, removed unused `Optional` import, and synced [`src/decompiler/cfg.py`](src/decompiler/cfg.py) via `tools/sync_src_mirror.py --write`.
  - Added `[tool.mypy]` (`python_version = "3.11"`) and updated the hand-maintained stub comment (`mlog/arrays.pyi`, `src/arrays.pyi`) in [`pyproject.toml`](pyproject.toml).
  - Extended [`.github/workflows/ci.yml`](.github/workflows/ci.yml) `lint` job to run `mypy mlog/arrays.pyi mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi` alongside `mypy mlog`.
  - Brought [`docs/compiler.md`](docs/compiler.md), [`docs/architecture.md`](docs/architecture.md), [`docs/decompiler.md`](docs/decompiler.md), and [`SKILL.md`](SKILL.md) into parity with `v0.13.0` (ADR-007 typed arrays, M5 DSL ergonomics, M6–M8 ecosystem CLIs, opt-in `-O` optimizer, canonical `mlog/` paths, and `v160.9` baseline).

## Next

1. Begin **`v0.14.0` Beat 1 — `M1`**: Compiler Diagnostics, CLI Quick Wins & SSOT Registry/Content-Resolver Parity per [`docs/ROADMAP.md`](docs/ROADMAP.md):
   - Add unsupported Python built-in hints (`int`, `round`, `pow`, `float`, `bool`, `str`) before `difflib` in `mlog/parser.py` and fix `ucontrol.get_block` tuple-unpacking message.
   - Skip clipboard auto-copy in `mlog compile` when `CI=true` / `GITHUB_ACTIONS=true` unless `--clipboard` is passed.
   - Update `extract_liquids()` in `mlog/extract_registry.py` for `CellLiquid` (`@neoplasm`), regenerate registry/stubs, add `message.mission` to `MESSAGE_METHODS`, fix `content_resolver.py` (`localeprint`, `draw.image`, `effect`, `setrule`, `weathersense`) and `dsl_symbols.py` (`REG_ALIGN` + clean `content_aware=True` imports).
2. Proceed sequentially through `v0.14.0` `M2` (Shared Symbolic Labels), `M3` (`ADR-008` `@counter` terminators & `FunctionAnalyzer`), and `M4` (Semantics/f-strings & M4/M5 + large-program round-trip corpus).

## Blocked

- none.

## Verification

- `python tools/sync_src_mirror.py --check`: exit `0` (`68 mirrored targets + src/__init__.py shim`).
- `ruff check .`: exit `0`.
- `isort --check-only .`: exit `0`.
- `mypy --no-native-parser mlog` (Python `3.11` from `[tool.mypy]`): exit `0` (`Success: no issues found in 63 source files`).
- `mypy --no-native-parser --python-version 3.13 mlog`: exit `0` (`Success: no issues found in 63 source files`).
- `mypy --no-native-parser mlog/arrays.pyi mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi`: exit `0` (`Success: no issues found in 3 source files`).
- `python run_tests.py --all`: exit `0` — **`2,432/2,432` passed** (`0` skipped, `0` failures, `0` errors; includes pure-Python `--fast` and real Mindustry `v160.9` JVM `--jvm`, `844.82s`).
