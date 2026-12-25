# Project context

Stable project facts for agents. Keep this file short. Current task state
belongs in `handoff.md`; durable decisions belong in `docs/adr/`.

## What this is

`mlog-py` is a verified Python-to-Mindustry Logic (mlog) compiler, decompiler,
and static content intelligence toolkit. It targets Mindustry v8 (`v160.7`
baseline; see `docs/adr/0006-mindustry-baseline-policy.md`). The compiler
lowers a typed Python subset to vanilla mlog; the decompiler recovers
structured Python DSL and must round-trip cleanly.

## Architecture map

`mlog/` is the canonical packaged implementation shipped in wheels (zero
runtime dependencies, PEP 561 `py.typed`). `src/` is a backward-compatibility
forwarding shim (`src/__init__.py` maps `src.<mod>` -> `mlog.<mod>` in
`sys.modules`) plus a synchronized byte-for-byte source mirror (`48/50` common
files identical; `src/mlog.py == mlog/__init__.py`).

| Path | Purpose |
| --- | --- |
| `mlog/__init__.py` (`src/mlog.py`) | Public API (`150` symbols in `__all__`) and CLI |
| `mlog/parser.py` | AST whitelist validation and intrinsic parsing |
| `mlog/compiler.py` | Constant folding and AST-to-symbolic-IR lowering |
| `mlog/optimizer.py` | `PassThroughOptimizer` (`optimize=False` default) and opt-in `IROptimizerPipeline` |
| `mlog/emitter.py` | Two-pass label and address resolution |
| `mlog/validator.py` | Direct IR (`validate_ir`) and text grammar/limit validation |
| `mlog/metadata.py` | SSOT for opcodes, signatures, DSL metadata, and stub generation |
| `mlog/mlog_registry.py` | Typed registry of opcodes, properties, and enums |
| `mlog/mlog_registry_data.py` | Generated registry data extracted from Mindustry source |
| `mlog/beta/` | Hybrid `LocalArray` / `BlockArray` API (`ADR-005`) |
| `mlog/content/` & `mlog/content_*.py` | Static Mindustry `v160.7` Content API, analyzer, validator, dataflow, explainability, and cache |
| `mlog/decompiler/` | CFG, structuring, dataflow, naming, expression, function, and provenance recovery |
| `tests/` | Unit, round-trip, compatibility, and JVM runtime tests (`140` modules) |
| `docs/` | Authoritative specs, `docs/adr/`, and `docs/history/` archive |
| `SKILL.md` | Deep agent manual for compiler/decompiler internals |

## Invariants

- **Python support**: `requires-python = ">=3.11"` (CI-verified `3.11`–`3.14`;
  `3.9`/`3.10` dropped; `3.15` deferred/unsupported). Zero runtime dependencies.
- **Mindustry target**: `v160.7` baseline only (`v160.9` isolated in
  non-blocking `.github/workflows/mindustry-v160-9.yml`). Do not add legacy v7
  compatibility. Never modify `../Mindustry`.
- **Mirror parity**: Keep `mlog/` and `src/` synchronized byte-for-byte for all
  mirrored modules (`48/50` common files + `mlog/__init__.py == src/mlog.py`).
- **SSOT & 7 generated stubs**: `mlog/metadata.py` and `mlog/mlog_registry.py`
  (mirrored in `src/`) are the SSOT. Regenerate all `7` protected `.pyi` stubs
  (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`,
  `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`,
  `src/content/__init__.pyi`) via `python -m mlog.metadata`; never hand-edit
  them.
- **Safe defaults**: `compile_py(..., optimize=False)`,
  `decompile(..., content_aware=False)`, and static analysis opt-in flags
  (`dataflow=False`, `interprocedural=False`, `explain=False`, `cache=None`)
  remain default.
- **Decompiler contract**: Compiler semantics define the canonical DSL. The
  decompiler must not guess; if equivalence is unproven, preserve raw
  instructions in `UnstructuredNode`.
- **Quality & tests**: Every bug fix needs a regression test. Python/config
  edits must pass `ruff check .` and `isort --check-only .` (never use blanket
  unsafe autofixes).
- **Development workflow**: Keep `main` stable; develop new features and fixes
  on scoped Git branches (`fix/`, `feature/`, `compiler/`, `optimizer/`,
  `decompiler/`, `runtime/`, `infra/`, `docs/`). See
  `docs/DEVELOPMENT_STRATEGY.md` and `docs/DOCUMENTATION_STRUCTURE.md`.

## Verification

| Command | Scope |
| --- | --- |
| `ruff check . && isort --check-only .` | Lint & import ordering (required for Python/config changes) |
| `python run_tests.py --fast` | Pure-Python tiers; use while iterating |
| `python run_tests.py --jvm` | Real Mindustry `v160.7` engine |
| `python run_tests.py --all` | Full suite; required before completion |

The JVM harness auto-discovers `Mindustry`/`Mindustry-source` and `Arc`
checkouts. If the harness is unavailable, JVM tests skip with a reason. Record
that in the handoff instead of claiming a full pass.

## Existing agent mechanisms

- `AGENTS.md` is the shared always-on entry point for both OpenCode V2 and
  Antigravity (do not modify without explicit approval).
- `SKILL.md` is a deep manual, not an auto-discovered skill. Read it on demand.
- `docs/adr/` holds durable decisions; `docs/adr/README.md` is the index.
- `docs/history/` holds archived point-in-time milestone reports (not current
  policy). Do not add new `docs/MILESTONE_*.md` files at `docs/` root.
- No custom MCP server is used for memory.
