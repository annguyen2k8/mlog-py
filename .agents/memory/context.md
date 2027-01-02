# Project context

Stable project facts for agents. Keep this file short. Current task state
belongs in `handoff.md`; durable decisions belong in `docs/adr/`.

## What this is

`mlog-py` is a verified Python-to-Mindustry Logic (mlog) compiler and
decompiler. It targets Mindustry v8 (latest baseline `v160.9`, see
`docs/adr/0006-mindustry-baseline-policy.md`). The compiler lowers a typed
Python subset to vanilla mlog; the decompiler recovers structured Python DSL
and must round-trip cleanly.

## Architecture map

Canonical package code lives in `mlog/`; `src/` is an automated byte-identical
mirror maintained by `tools/sync_src_mirror.py` (never hand-edit `src/`).

| Path | Purpose |
| --- | --- |
| `mlog/__init__.py` | Public API exports, CLI entry point (`compile`, `decompile`, `analyze`, `validate`, `check`, `run`, `schematic`) |
| `mlog/parser.py` | DSL AST whitelist validation and intrinsic parsing |
| `mlog/compiler.py` | AST-to-symbolic-IR lowering (`_compiler_*.py` helper modules) |
| `mlog/arrays.py` | Hardware-honest typed arrays (`Array`, `LocalArray`, `BlockArray`) & in-game type tokens (ADR-007) |
| `mlog/allocator.py` | Static contiguous memory-block allocator |
| `mlog/optimizer.py` | Opt-in IR optimizer pipeline (`optimize=True` / `-O`; default `False`) |
| `mlog/emitter.py` | Two-pass label and numeric address resolution |
| `mlog/validator.py` | Static grammar, opcode, and processor resource-budget validation |
| `mlog/metadata.py` | SSOT for opcodes, signatures, DSL metadata, and `.pyi` stub generation |
| `mlog/mlog_registry.py` | Typed registry of opcodes, properties, and enums (`mlog_registry_data.py` is generated) |
| `mlog/content/` | Extracted Mindustry `v160.9` content registry (`items`, `liquids`, `blocks`, `units`, etc.) |
| `mlog/content_*.py` | Static content analyzer, validator, dataflow engine (`_content_dataflow_*.py`), and cache |
| `mlog/checker.py` | Unified `mlog check` validation, budgets, caching, and text/JSON/SARIF 2.1.0 reporting |
| `mlog/runner.py` | `mlog run` real Mindustry JVM execution and debug trace CLI |
| `mlog/schematic.py` | Pure-Python `.msch` & Base64 schematic encoder/decoder and `SchematicBuilder` |
| `mlog/decompiler/` | CFG, structuring (`_structurer_*.py`), dataflow, expression, function, and semantic recovery |
| `mlog/mindustry_validator.py` | Live Mindustry JVM harness bridge (`tools/harness/MindustryHarness.java`) |
| `tools/sync_src_mirror.py` | Automated `mlog/` → `src/` mirror sync (`--write`) and CI parity gate (`--check`) |
| `tests/` | Pure-Python (`--fast`) and real JVM (`--jvm`) unit, round-trip, and packaging tests |
| `docs/adr/` | Durable architecture decisions |
| `SKILL.md` | Deep agent manual for compiler/decompiler internals |

## Invariants

- Target Mindustry v8 (`v160.9` baseline) only. Do not add legacy v7 compatibility.
- `mlog/metadata.py` and `mlog/mlog_registry.py` are the SSOT. Registry and
  content data are generated; update extractors before changing generated data.
- Seven `.pyi` stubs (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`,
  `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`,
  `src/content/__init__.pyi`) are generated via `python -m mlog.metadata`; three
  stubs (`mlog/arrays.pyi`, `mlog/beta/__init__.pyi`,
  `mlog/decompiler/__init__.pyi`) are hand-maintained and mirrored to `src/`.
- Always keep `mlog/` and `src/` synchronized via `python tools/sync_src_mirror.py --write`
  and verify with `--check`.
- Compiler semantics define the canonical DSL. Do not change compiler
  behavior to make a decompiler edge case easier.
- Preserve `optimize=False` and `allow_functions=False` defaults on `compile_py()`.
- The decompiler must not guess. If equivalence is unproven, preserve raw
  instructions in `UnstructuredNode`.
- Every bug fix needs a regression test.
- Privileged/world opcodes compile, but they require a World Processor at
  runtime.

## Verification

| Command | Scope |
| --- | --- |
| `python tools/sync_src_mirror.py --check` | `mlog/` ↔ `src/` mirror parity |
| `ruff check . && isort --check-only .` | Lint and import-order gates |
| `mypy mlog && mypy mlog/arrays.pyi mlog/beta/__init__.pyi mlog/decompiler/__init__.pyi` | Static typing gate |
| `python run_tests.py --fast` | Pure-Python tiers; use while iterating |
| `python run_tests.py --jvm` | Real Mindustry v160.9 / discovered engine |
| `python run_tests.py --all` | Full suite; required before completion |

The JVM harness auto-discovers `Mindustry`/`Mindustry-source` and `Arc`
checkouts. If the harness is unavailable, JVM tests skip with a reason. Record
that in the handoff instead of claiming a full pass.

## Existing agent mechanisms

- `AGENTS.md` is the shared always-on entry point for both OpenCode V2 and
  Antigravity.
- `SKILL.md` is a deep manual, not an auto-discovered skill. Read it on
  demand.
- `docs/adr/` holds durable decisions; `docs/adr/README.md` is the index.
- No custom MCP server is used for memory.
