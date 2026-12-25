# Handoff: Milestone 4 — Gate 0 Integration of P0-1 (B2)

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Helium (High)
- **Active Branch**: `main` (reconciled from `36da83e0839585ca2f89614bf6aa10fae361f29d`; Gate 0 review committed at `55124bfd9c82eed585e4b5aedb0601f3db9f000e`)
- **Integrated Branch (Milestone 2 / B2 / `P0-1`)**: `fix/messaging-cutscene-validation` at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` (**implemented, independently reviewed — Gate 0 `PASS`, merged into `main`**)
- **Review Report**: [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md) (`55124bfd9c82eed585e4b5aedb0601f3db9f000e`)
- **Status**: **in-progress** (merging `P0-1` into `main`; post-merge docs & full verification pending)
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Completed Scope (Milestone 3 Planning + P0-1 Implementation & Gate 0 Review)

### Milestone 3 — Planning Blueprint (`36da83e`)
- **Reconciled repository state**: Verified `main` (`049db8a4b800458bf362232fa427d72bb442a529`), B2 branch `fix/messaging-cutscene-validation` (`5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`), `3` legacy already-merged local branches, `140` test modules on `main` (`141` on B2), `75` legacy `src.*`-importing test modules, `784` internal `mypy` errors, `1,550` deferred `UP007`/`UP045` sites, and exact file/line evidence for every P0–P3 workstream.
- **Resolved B2 semantic discrepancy (`@announce` / `@pan`) with direct source + live JVM evidence**:
  - Mindustry `v160.7` (`MessageType.java`, `CutsceneAction.java`, `LStatements.java`, `LogicStatementProcessor.java`, and live JVM `run_with_mindustry`) rejects raw `@announce` and `@pan` as `InvalidStatement`.
  - `BaseRegistry.__init__` (`mlog/mlog_registry.py:82-87`) uniformly registers `@`-aliased lookup keys in `by_token` across **all** registries (`control`, `ucontrol`, `draw`, `setrule`, `radar`, `op`, `jump`, `message`, `cutscene`) and `get_token()` returns the canonical `@`-free `e.mlog_token`. Thus `message("@announce", 3)` emits valid `message announce 3 @wait` and `cutscene("@pan", ...)` emits valid `cutscene pan ...` (`RUN_OK:1` on live JVM).
  - Conclusion: **NOT a compatibility bug**; intentional repo-wide DSL normalization with valid canonical emission. Confirmed non-blocking in Gate 0 review (`D1`).
- **Completed full 21-workstream blueprint in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md)**: Covered `2` P0, `9` P1 (including `P1-6` for `6` sibling World Processor opcodes verified against `LStatements.java`), `6` P2 (including `P2-3B`), `4` P3 deferred with triggers, `5` rejected anti-goals, `9` shared-file conflict zones (`Z1`–`Z8` incl. `Z6A`/`Z6B`), Mermaid dependency DAG, `5` Execution Waves + Gate 0 + `5` Integration Checkpoints (`IC-1`–`IC-5`), canonical `17`-branch merge order, tiered independent review gates, and `6` explicit decisions (`D1`–`D6`).

### P0-1 (`B2`) Implementation (`5bb7118`) & Gate 0 Independent Review (`55124bf` — `PASS`)
- **Root cause fixed**: `mlog/compiler.py` (and mirrored `src/compiler.py`) previously guarded `validate_arg(...)` for `message()` and `cutscene()` with `if ... in REG_*.by_source_name else str(...)`, causing invalid literals, wrong types, variables, and dynamic expressions to bypass validation and emit invalid MLog bytecode rejected by Mindustry `v160.7` as `InvalidStatement`.
- **Implementation**: Added shared `Compiler._validate_static_enum_arg(...)` backed by SSOT registries `REG_MESSAGE_TYPES` (`announce`, `mission`, `notify`, `toast`) and `REG_CUTSCENE_ACTIONS` (`active`, `getHud`, `pan`, `setHud`, `shake`, `stop`, `zoom`).
  - Accepts matching DSL enums (`MessageType.*`, `CutsceneAction.*`), valid registry string literals (including constant-folded strings and supported aliases like `"get_hud"`/`"set_hud"`), and explicit `raw(...)` bypasses (when not shadowed).
  - Rejects invalid string literals (with `difflib` typo/case hints and valid token lists), wrong argument types (`int`, `float`, `bool`, `None`, wrong DSL enums even on collision like `UnitControl.STOP`, `Vars.*`, folded `IntEnum`), runtime variables (`ast.Name`), and dynamic expressions with clear `CompileError` diagnostics and source locations.
- **Tests**: Replaced both masked `# noqa: B017` `Compiler().compile(str)` assertions in `tests/test_tier4_messaging_and_cutscene.py` with `compile_py(...)` + `CompileError` checks; added pure-Python regression suite `tests/test_messaging_and_cutscene_validation.py` (`21` tests).
- **Independent review verdict**: **PASS** (zero Critical/High defects; all `28` `BaseRegistry` singletons audited; mirror parity & all `7` protected `.pyi` stubs untouched; `PYTHONDEVMODE=1` `0` warnings). Full report preserved at [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md).

---

## 2. Exact Next Steps

1. Commit this B2 merge and record the merge commit hash across `docs/DEVELOPMENT_STRATEGY.md`, `docs/HANDOFF.md`, and `.agents/memory/handoff.md`.
2. Run full post-merge verification on `main` (`python3 run_tests.py --all`, `PYTHONDEVMODE=1 python3 run_tests.py --all`, `ruff check .`, `isort --check-only .`, mirror parity, protected `.pyi` stubs, agent memory tests, and Markdown links).
3. Push integrated `main` to `origin/main` and stop (do **not** begin `P0-2` in Milestone 4).
4. Next milestone: Execute remaining Wave 1 streams (`P1-2`, `P0-2`, `P1-3`, `P2-3A`, `P2-5`) per [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md).

---

## 3. Unresolved Decisions & Pre-Existing Follow-Up Items

- **D1** *(Reviewed in Gate 0)*: Retain `BaseRegistry` `@`-prefix normalization on non-`@` enum registries as-is (non-blocking; optional future cleanup for `@`-prefix case/snake asymmetry + tests).
- **D2**: Authorize regenerating the `7` protected `.pyi` stubs before implementing `P1-1` (`runtime/vars-queries-token`).
- **D3**: Trigger manual `workflow_dispatch` on `.github/workflows/mindustry-v160-9.yml` during `P1-2`.
- **D4**: Confirm retaining (or formally deprecating) the `14` private `_XCallable` exports in `mlog/__all__` before `P2-2`.
- **D5**: Keep physical `src/*.py` mirror parity intact until `ADR-007` (`P2-4`) is explicitly reviewed and approved.
- **D6**: Keep `mlog/metadata.py` stub-template modernization out of `P2-1` solo style barrier commit.
- **Non-blocking pre-existing findings from Gate 0**: tracked in [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md) §2 and assigned to workstreams in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) (`P1-6`, `P2-2`, `P2-3B`, and optional `D1` registry polish).

---

## 4. Verification Summary (Pre-Merge Baseline)

- **B2 (`5bb7118`)**: `157/157` focused tests OK; `2,254/2,254` `--all` OK (`157.01s`); `ruff check .` exit `0`; `isort --check-only .` exit `0`; `mlog/compiler.py == src/compiler.py` byte-identical; `0` diffs across all `7` protected `.pyi` stubs.
- **Gate 0 Review (`55124bf`)**: `34/34` B2+Tier 4 JVM, `142/142` related, `6/6` memory, `4/4` examples, `2,253/2,254` `--all` (`1` skip only from `/tmp` detached worktree missing relative `../../Mindustry`) in both normal and `PYTHONDEVMODE=1` modes with `0` warnings.
- **Milestone 3 (`36da83e`)**: `6/6` agent memory, `1,498/1,498` `--fast`, `0` broken Markdown links.
- **Post-merge `main` validation**: Pending merge commit.
