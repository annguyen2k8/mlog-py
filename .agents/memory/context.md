# Project context

Stable project facts for agents. Keep this file short. Current task state
belongs in `handoff.md` and `workflow_state.json`; durable decisions belong in
`docs/adr/`; the authoritative engineering lifecycle lives in
`docs/autonomous-workflow.md`.

## What this is

`mlog-py` is a verified Python-to-Mindustry Logic (mlog) compiler, decompiler,
and static content intelligence toolkit. It targets Mindustry v8 (`v160.7`
baseline; see `docs/adr/0006-mindustry-baseline-policy.md`). The compiler
lowers a typed Python subset to vanilla mlog; the decompiler recovers
structured Python DSL and must round-trip cleanly.

## Architecture map

`mlog/` is the canonical packaged implementation shipped in wheels and sdists
(zero runtime dependencies, PEP 561 `py.typed`, `MANIFEST.in` prunes `src/`).
`src/` is a backward-compatibility forwarding shim (`src/__init__.py` maps
`src.<mod>` -> `mlog.<mod>` in `sys.modules`) plus a synchronized byte-for-byte
source mirror (`48/50` common files identical; `src/mlog.py == mlog/__init__.py`),
enforced in CI by `tests/test_mirror_parity.py`.

| Path | Purpose |
| --- | --- |
| `mlog/__init__.py` (`src/mlog.py`) | Public API (`150` symbols in `__all__`) and CLI |
| `mlog/parser.py` | AST whitelist validation and intrinsic parsing |
| `mlog/compiler.py` | Constant folding and AST-to-symbolic-IR lowering |
| `mlog/optimizer.py` | `PassThroughOptimizer` (`optimize=False` default) and opt-in `IROptimizerPipeline` (bitset liveness, palette coloring, shared def-use) |
| `mlog/emitter.py` | Two-pass label and address resolution |
| `mlog/validator.py` | Direct IR (`validate_ir`) and text grammar/limit validation |
| `mlog/metadata.py` | SSOT for opcodes, signatures, DSL metadata, and stub generation |
| `mlog/mlog_registry.py` | Typed registry of opcodes, properties, and enums (`53/53` opcodes, `37` built-in tokens incl. `@queries`) |
| `mlog/mlog_registry_data.py` | Generated registry data extracted from Mindustry source |
| `mlog/beta/` | Hybrid `LocalArray` / `BlockArray` API (`ADR-005`) |
| `mlog/content/` & `mlog/content_*.py` | Static Mindustry `v160.7` Content API, analyzer, validator, dataflow, explainability, and cache |
| `mlog/decompiler/` | CFG, structuring, dataflow, naming, expression, function, and provenance recovery |
| `tools/` | Build harness, benchmarks, CI `--fast` hygiene gate, and `autonomous_workflow.py` lifecycle controller |
| `tests/` | Unit, round-trip, compatibility, workflow, and JVM runtime tests (`147` modules) |
| `docs/` | Authoritative specs (`autonomous-workflow.md`, `DEVELOPMENT_STRATEGY.md`), `docs/adr/`, and `docs/history/` archive |
| `SKILL.md` | Deep agent manual for compiler/decompiler internals |

## Invariants

- **Python support**: `requires-python = ">=3.11"` (CI-verified `3.11`–`3.14`;
  `3.9`/`3.10` dropped; `3.15` deferred/unsupported). Zero runtime dependencies.
- **Mindustry target**: `v160.7` baseline only (`v160.9` isolated in
  non-blocking `.github/workflows/mindustry-v160-9.yml`). Do not add legacy v7
  compatibility. Never modify `../Mindustry`.
- **Mirror parity**: Keep `mlog/` and `src/` synchronized byte-for-byte for all
  mirrored modules (`48/50` common files + `mlog/__init__.py == src/mlog.py`),
  verified by `tests/test_mirror_parity.py`.
- **SSOT & 7 generated stubs**: `mlog/metadata.py` and `mlog/mlog_registry.py`
  (mirrored in `src/`) are the SSOT. Regenerate all `7` protected `.pyi` stubs
  (`mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`, `mlog/mlog_registry.pyi`,
  `src/mlog_registry.pyi`, `mlog/content/__init__.pyi`,
  `src/content/__init__.pyi`) via `python -m mlog.metadata` only with explicit
  approval; never hand-edit them.
- **Safe defaults**: `compile_py(..., optimize=False)`,
  `decompile(..., content_aware=False)`, and static analysis opt-in flags
  (`dataflow=False`, `interprocedural=False`, `explain=False`, `cache=None`)
  remain default.
- **Decompiler contract**: Compiler semantics define the canonical DSL. The
  decompiler must not guess; if equivalence is unproven, preserve raw
  instructions in `UnstructuredNode`.
- **Quality & tests**: Every bug fix needs a regression test. Python/config
  edits must pass `ruff check .` and `isort --check-only .` (never use blanket
  unsafe autofixes); docs-only milestones must mark them explicitly N/A.
- **Autonomous workflow & model separation**: See `docs/autonomous-workflow.md`
  and `docs/adr/0007-autonomous-engineering-workflow.md`. **Gemini 4 Neon
  (High)** owns implementation, remediation, and post-gate integration;
  **Gemini 4 Helium (High)** owns read-only independent review exclusively in a
  genuinely fresh manually switched `/clear` session against a clean detached
  review worktree. Never run Helium as a Neon subagent. Local unsigned JSON
  cannot cryptographically authenticate LLM model identity or manual `/clear`.

## Verification

| Command | Scope |
| --- | --- |
| `python tools/autonomous_workflow.py recover` | Cold-start operational state reload & audit |
| `ruff check . && isort --check-only .` | Lint & import ordering (required for Python/config changes) |
| `python run_tests.py --fast` | Pure-Python tiers; use while iterating |
| `python run_tests.py --jvm` | Real Mindustry `v160.7` engine |
| `python run_tests.py --all` | Full suite; required before completion |

## CI, Packaging & Platform Notes (Durable Lessons)

- **Exact-SHA CI & non-publishing packaging**: Always query GitHub Actions by
  exact head SHA (`gh api repos/annguyen2k8/mlog-py/actions/runs?head_sha=<sha>`),
  confirm `6/6` `CI` jobs and `Publish to PyPI` build/verify pass with `0`
  annotations (`upload-artifact` and `publish-to-pypi` strictly gated on
  `release` / `published`).
- **Termux host constraints**: Invoke `mypy` with `--no-native-parser` (see
  `tests/_mypy_helper.py`); `twine` and `check-wheel-contents` run in GitHub
  Actions; use `$TMPDIR` (not `/tmp`) for temporary packaging/harness builds;
  build JVM harnesses into temp directories
  (`tools/build_harness.py -o "$TMP" --test` + `MINDUSTRY_HARNESS_BUILD="$TMP"`).
- **Python 3.12+ sdist isolation**: Never pass `--no-isolation` unconditionally;
  check host `setuptools>=61.0` (`setuptools.build_meta`) or let `build`/`pip`
  isolate.
- **Roadmap baseline on `main` (`01b26fd`)**: Gate 0 (`P0-1`), Wave 1 (`IC-1`:
  `P1-2`, `P0-2`, `P1-3`, `P2-3A`, `P2-5`), and Wave 2 (`IC-2`/`IC-3`: `P1-6`
  #6, `P2-3B` #7, `P1-1` #8) are merged on `main` (`53/53` full opcodes, `37`
  tokens). Machine-readable state lives in `.agents/memory/workflow_state.json`;
  next eligible roadmap milestone is Wave 3 (`P1-4A`).

## Existing agent mechanisms

- `AGENTS.md` is the shared always-on entry point for both OpenCode V2 and
  Antigravity (protected boundary: do not modify without explicit owner
  approval).
- `.agents/memory/workflow_state.json` (schema v2 with `migrate-state` v1 -> v2)
  stores executable operational state; per-SHA review exchange artifacts
  (`review_handoff.md`, `review_handoff.meta.json`, `review_report.json`,
  `evidence.json`) live under shared
  `<git-common-dir>/mlog-workflow/reviews/<milestone_id>/<head_sha>/`.
- `SKILL.md` is a deep manual, not an auto-discovered skill. Read it on demand.
- `docs/adr/` holds durable decisions (`ADR-001`–`ADR-007`).
- `docs/history/` holds archived point-in-time reports (not current policy). Do
  not add new `docs/MILESTONE_*.md` files at `docs/` root.
