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
| `mlog/mlog_registry.py` | Typed registry of opcodes, properties, and enums |
| `mlog/mlog_registry_data.py` | Generated registry data extracted from Mindustry source |
| `mlog/beta/` | Hybrid `LocalArray` / `BlockArray` API (`ADR-005`) |
| `mlog/content/` & `mlog/content_*.py` | Static Mindustry `v160.7` Content API, analyzer, validator, dataflow, explainability, and cache |
| `mlog/decompiler/` | CFG, structuring, dataflow, naming, expression, function, and provenance recovery |
| `tests/` | Unit, round-trip, compatibility, and JVM runtime tests (`144` modules) |
| `docs/` | Authoritative specs, `docs/adr/`, and `docs/history/` archive |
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

## CI, Packaging & Integration Workflow (Durable Lessons)

- **Exact-commit GitHub Actions verification**: Always query runs by exact head
  SHA (`gh api repos/annguyen2k8/mlog-py/actions/runs?head_sha=<sha>`) and
  confirm PR `headRefOid` matches the reviewed commit. Never treat older-SHA
  runs as validation. Verify `0` check-run annotations across all jobs.
- **Independent Helium review & routing verification**: Delegate independent
  reviews via `define_subagent` (read-only audit rules, no repo/Git mutations)
  and `invoke_subagent(..., Model="Gemini Helium (High)")` against clean
  detached review worktrees (`git worktree add --detach`). Never pre-seed
  conclusions or let the reviewer read prior review reports before forming its
  verdicts. Verify actual runtime routing from the subagent transcript
  (`~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript.jsonl`:
  `"model": "gemini-helium-high"`).
- **Packaging artifact validation**: Packaging changes must build both wheel
  and sdist, inspect archive contents (`0` `src/` paths, `mlog/py.typed`,
  required `.pyi` stubs, `CHANGELOG.md`), and execute `twine check --strict`,
  `check-wheel-contents`, plus clean-venv `--no-deps` wheel/sdist smoke tests.
  Run these on `pull_request` / `workflow_dispatch` via
  `.github/workflows/publish.yml` with `upload-artifact` and `publish-to-pypi`
  strictly gated on `github.event_name == 'release' && github.event.action == 'published'`.
- **Common CI/validation pitfalls & recovery**:
  - *Python 3.12+ / clean venvs missing `setuptools`*: Do not pass
    `--no-isolation` or `--no-build-isolation` unconditionally when building
    or installing an sdist; let pip/build isolate build requirements unless
    host `setuptools>=61.0` is verified present.
  - *`unittest discover` module naming*: `run_tests.py --fast` imports `tests/`
    without a `tests.` prefix; verify `--fast` logs with
    `tools/verify_ci_fast_hygiene.py`.
  - *Termux host constraints*: Invoke `mypy` with `--no-native-parser` (see
    `tests/_mypy_helper.py`); `twine` and `check-wheel-contents` are unavailable
    locally on Termux and must be verified in GitHub Actions.
  - *Clean worktrees*: Perform merges and verification in clean worktrees
    (never a dirty checkout), build the JVM harness into a temp directory
    (`tools/build_harness.py -o "$TMP" --test` + `MINDUSTRY_HARNESS_BUILD="$TMP"`),
    and remove any `mlog_py.egg-info/` left by local packaging builds.
- **Wave 1 (`IC-1`) integration record**: All 5 Wave 1 PRs merged sequentially
  into `main` with preserved branch history (`P1-2` #1 `76c818c` -> `P0-2` #2
  `a67bcb1` -> `P1-3` #4 `172b44a` -> `P2-3A` #5 `07393e3` -> `P2-5` #3
  `e8412de`), achieving `2,292/2,292` local tests (`1,546` `--fast` + `746`
  `--jvm`), `6/6` green CI jobs, `5/5` `TestMirrorParity`, and `0` `javac`
  warnings. Post-merge doc/handoff reconciliation followed on `main` (replacing
  `P2-3A`'s Milestone 7 handoff text without merging stale branch
  `docs/wave1-ic1-handoff` `6851bcf`). Next roadmap milestone is **Wave 2**
  (`P1-6`, `P1-1`, `P2-3B` -> `IC-2`).

## Existing agent mechanisms

- `AGENTS.md` is the shared always-on entry point for both OpenCode V2 and
  Antigravity (do not modify without explicit approval).
- `SKILL.md` is a deep manual, not an auto-discovered skill. Read it on demand.
- `docs/adr/` holds durable decisions; `docs/adr/README.md` is the index.
- `docs/history/` holds archived point-in-time milestone reports (not current
  policy). Do not add new `docs/MILESTONE_*.md` files at `docs/` root.
- No custom MCP server is used for memory.
