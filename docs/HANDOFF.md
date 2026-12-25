# Handoff: Milestone 3 — Complete Project Implementation Blueprint

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Active Branch**: `main` (reconciled from `049db8a4b800458bf362232fa427d72bb442a529`)
- **Unmerged Feature Branch (Milestone 2 / B2 / `P0-1`)**: `fix/messaging-cutscene-validation` at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` (pushed to `origin`, clean, `2,254/2,254` passed — **implemented, NOT independently reviewed, NOT merged, untouched by Milestone 3**)
- **Status**: **done** (Planning Milestone 3 complete — ready to enter Gate 0 independent review of B2)
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Completed Scope (Milestone 3 — Planning Only)

- **Reconciled repository state**: Verified clean `main` (`049db8a4b800458bf362232fa427d72bb442a529`), untouched B2 branch `fix/messaging-cutscene-validation` (`5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`), `3` legacy already-merged local branches, `140` test modules on `main` (`141` on B2), `75` legacy `src.*`-importing test modules, `784` internal `mypy` errors, `1,550` deferred `UP007`/`UP045` sites, and exact file/line evidence for every P0–P3 workstream.
- **Resolved B2 semantic discrepancy (`@announce` / `@pan`) with direct source + live JVM evidence**:
  - **Finding**: Mindustry `v160.7` (`MessageType.java`, `CutsceneAction.java`, `LStatements.java`, `LogicStatementProcessor.java`, and live JVM `run_with_mindustry`) genuinely rejects raw `@announce` and `@pan` as `InvalidStatement`.
  - **Why `compile_py` accepts them**: `BaseRegistry.__init__` (`mlog/mlog_registry.py:82-87`) uniformly registers `@`-aliased lookup keys in `by_token` across **all** registries (`control`, `ucontrol`, `draw`, `setrule`, `radar`, `op`, `jump`, `message`, `cutscene`) and `get_token()` returns the canonical `@`-free `e.mlog_token`. Thus `message("@announce", 3)` emits valid `message announce 3 @wait` and `cutscene("@pan", ...)` emits valid `cutscene pan ...` (`RUN_OK:1` on live JVM).
  - **Conclusion**: **NOT a compatibility bug**; intentional repo-wide DSL normalization with valid canonical emission. Non-blocking for B2 merge; recorded in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) §2 for Gate 0 reviewer confirmation (`D1`).
- **Completed full 21-workstream blueprint in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md)**:
  - Accounted for every P0–P3 item (`2` P0, `9` P1 including newly discovered `P1-6` for `6` sibling World Processor opcodes verified against `LStatements.java`, `6` P2 including B2-exposed decompiler keyword-collision fix in `P2-3B`, `4` P3 explicitly deferred with triggers, plus `5` rejected anti-goals).
  - Specified all `18` required fields per workstream, `9` shared-file conflict zones (`Z1`, `Z2`, `Z3`, `Z4`, `Z5`, `Z6A`, `Z6B`, `Z7`, `Z8`), complete Mermaid dependency DAG, `5` Execution Waves + Gate 0 + `5` Integration Checkpoints (`IC-1`–`IC-5`), canonical `17`-branch merge order, tiered independent review gates, and `6` explicit unresolved decisions (`D1`–`D6`).
  - Documented binding model allocation policy: **Gemini 4 Neon** owns 100% of planning and implementation; other models are reserved strictly for post-planning independent review before merge.
- **Execution restrictions respected**: Documentation/planning edits only on `main`; zero product code changes, zero runtime/compiler edits, zero generated-stub diffs, B2 (`5bb7118`) untouched and unmerged, no new implementation branches created.

---

## 2. Exact Next Steps

1. **Gate 0 — Independent Review of B2 (`P0-1`)**: Run an independent reviewer model against `fix/messaging-cutscene-validation` (`5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`) vs `main`, including sign-off on Decision `D1` (`BaseRegistry` `@`-prefix normalization).
2. **Merge B2 into `main` (only after Gate 0 approval)**: Resolve the expected trivial docs-only conflict on `docs/HANDOFF.md` and `.agents/memory/handoff.md` by keeping `main`'s newer handoff and marking `P0-1` merged.
3. **Execute Wave 1 (Gemini 4 Neon)** per [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) §4: `P1-2` (`infra/ci-test-hygiene`), `P0-2` (`fix/content-exception-narrowing`), `P1-3` (`infra/sdist-packaging-hygiene`), `P2-3A` (`optimizer/liveness-and-defuse`), and `P2-5` (`infra/jvm-harness-cleanup`) — all file-disjoint.
4. **Gate `IC-1` → Wave 2 → Wave 3 → Wave 4 → Wave 5**: Follow the canonical `17`-branch merge sequence and review checkpoints in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md).

---

## 3. Unresolved Decisions (Track Before Acting)

- **D1**: Confirm retaining `BaseRegistry` `@`-prefix normalization on non-`@` enum registries during Gate 0 review of B2 (`P0-1`).
- **D2**: Authorize regenerating the `7` protected `.pyi` stubs before implementing `P1-1` (`runtime/vars-queries-token`).
- **D3**: Trigger manual `workflow_dispatch` on `.github/workflows/mindustry-v160-9.yml` during `P1-2`.
- **D4**: Confirm retaining (or formally deprecating) the `14` private `_XCallable` exports in `mlog/__all__` before `P2-2`.
- **D5**: Keep physical `src/*.py` mirror parity intact until `ADR-007` (`P2-4`) is explicitly reviewed and approved.
- **D6**: Keep `mlog/metadata.py` stub-template modernization out of `P2-1` solo style barrier commit.

---

## 4. Verification Summary

- **Documentation & memory contracts**: `python3 -m unittest tests.test_agent_memory -v` (`6/6` OK), relative Markdown link check (`0` broken links), and `python3 run_tests.py --fast` on `main` (`1,498/1,498` passed, `0` skipped, `0` failures, `0` errors; `--jvm` not re-run for docs-only diff — live Mindustry `v160.7` JVM was directly exercised during B2 `@`-prefix verification).
- **Ruff / `isort` applicability**: Documentation-only commit (`docs/DEVELOPMENT_STRATEGY.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md` — `0` Python or config files modified); Ruff and `isort` do not lint Markdown files, though both were verified clean (`exit 0`) against the working tree.
- **Protected invariants**: `fix/messaging-cutscene-validation` untouched at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`; `0` product code changes; `0` diffs across all `7` protected `.pyi` stubs; `AGENTS.md` and `../Mindustry` untouched.
