# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Ship `mlog-py v0.12.0` (Mindustry `v160.9` baseline), lock the post-`v0.12.0` development roadmap (`v0.13.0` milestones M1–M8 through `v1.0.0`) in `docs/ROADMAP.md`, and record direct-commit/push workflow rules in `AGENTS.md`.

## Done

- **Shipped `v0.12.0` (`cf7964c`, tag `v0.12.0`)**:
  - Completed Phase 2A.1 (`mlog/compiler.py` modularized `7,784` -> `2,970` LOC), Phase 3A–3D (CFG return reachability, `CompileError.format_snippet`, `message()` kwargs, `mlog/beta/__init__.pyi` tightening, `UnreachableCodeEliminationPass`, 64-byte link warnings, CLI `--stats`/`--show-source`/`--watch`), and Mindustry `v160.9` baseline promotion (ADR-006).
  - Verified GitHub Actions CI `6/6` passed (run `52533645398`), published GitHub Release `v0.12.0`, and verified PyPI OIDC publish (run `52534021164`).
- **Locked Post-`v0.12.0` Development Roadmap (`docs/ROADMAP.md`) & Workflow Rules (`AGENTS.md`)**:
  - Created `docs/ROADMAP.md` detailing the 8-milestone (`M1`–`M8`) `v0.13.0` plan (Beat 1: engineering foundation; Beat 2: ADR-007 hardware-honest in-game typed arrays, `mlog.beta` promotion, lightweight DSL; Beat 3: `mlog check`, `mlog run`, pure-Python `.msch` schematic exporter) and strategic framing for `v0.14.0` (Static Module Bundler, `Struct`/`@dataclass`, `BitSet`, `match/case`, `mlog.std`, next-gen `-O`, JVM differential fuzzing), `v0.15.0` (next-gen decompiler, modularization wave 2, multi-processor `.msch`, `mlog.testing`/`mlog test`, `mlog init`, LSP/Docs), and `v1.0.0` (API freeze & `src/` mirror ADR).
  - Updated `AGENTS.md` to record direct milestone workflow (no Pull Requests unless requested, commit & push permitted after full verification passes, keep `README.md` concise).

## Next

Execute **`v0.13.0`** sequentially per `docs/ROADMAP.md`:

1. **M1 (Wave 2C)**: Implement `tools/sync_src_mirror.py` (`--check` + `--write`), wire `--check` into `.github/workflows/ci.yml`, remove `UP007`/`UP045` ignores in `pyproject.toml`, and modernize annotations to PEP 604 (`X | Y`, `X | None`).
2. **M2 (Wave 2A.2+)**: Modularize `mlog/content_dataflow.py` (`7,873` LOC) and `mlog/decompiler/structurer.py` (`1,882` LOC) with 100% byte-identical MLOG hashes.
3. **M3 (Wave 2B)**: Resolve package-wide `mypy` issues in `mlog/` and enable a mandatory `mypy mlog` CI gate in `.github/workflows/ci.yml`.
4. **M4 (ADR-007)**: Promote `LocalArray`/`BlockArray` to `mlog`, upgrade `mlog.Array` to a 100% backward-compatible unified factory, and implement hardware-honest in-game typed arrays (`Item`, `Liquid`, `Block`, `UnitType`, `StatusEffect`, `Team`, `Weather`, `Building`, `Unit`, `Color`).
5. **M5**: Lightweight DSL ergonomics (`IntFlag`, constant `tuple` unrolling/indexing, `abs()` + `math.*` built-ins, `-D KEY=VAL` compile-time flags & `static_assert`).
6. **M6**: Unified `mlog check` command (`text|json|sarif`, `--strict`, `--cache`).
7. **M7**: `mlog run` real JVM execution & debug CLI (`--ticks`, `--ipt`, `--watch-vars`, `--dump-vars`, JSON trace).
8. **M8**: Pure-Python stdlib `.msch` & Base64 single-processor auto-layout schematic exporter (`SchematicBuilder`), verified against JVM `Schematics.read()`.

## Blocked

- none.

## Verification

- **Baseline `v0.12.0` (`cf7964c`)**: `ruff check .` (`0`), `isort --check-only .` (`0`), `--fast -v` + `verify_ci_fast_hygiene.py` (`1,605/1,605`, `0` skips), `--jvm` (`751/751`, `0` skips) -> **`2,356/2,356` PASSED**; CI `6/6` PASSED; PyPI `2/2` PASSED.
- **Docs-only roadmap update**: verified `tests/test_agent_memory.py` and Markdown local links (`ruff`/`isort` do not apply to Markdown-only edits).
