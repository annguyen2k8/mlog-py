# Handoff: Milestone 4 — Gate 0 Integration of P0-1 (B2)

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Helium (High)
- **Active Branch**: `main` (reconciled from `36da83e0839585ca2f89614bf6aa10fae361f29d`)
- **Review Report Commit**: `55124bfd9c82eed585e4b5aedb0601f3db9f000e` ([`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md) — Verdict **`PASS`**)
- **Integrated Feature Branch (Milestone 2 / B2 / `P0-1`)**: `fix/messaging-cutscene-validation` (`5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`) — **merged into `main` at `66f38c92057b33fcde3837ed76eaebe56cd42f44`** (full B2 history preserved)
- **Status**: **done** (Milestone 4 complete — `P0-1` integrated, verified, docs reconciled; ready for Wave 1)
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Completed Scope (Milestone 4 — Gate 0 Integration)

- **Verified starting state**: Confirmed `main` and `origin/main` at `36da83e0839585ca2f89614bf6aa10fae361f29d`, B2 (`fix/messaging-cutscene-validation`) at `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd`, untracked `docs/GATE0_B2_INDEPENDENT_REVIEW.md` (`PASS`), and untouched `../Mindustry` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`) and `AGENTS.md`.
- **Preserved Gate 0 independent review report**: Committed [`docs/GATE0_B2_INDEPENDENT_REVIEW.md`](GATE0_B2_INDEPENDENT_REVIEW.md) on `main` at `55124bfd9c82eed585e4b5aedb0601f3db9f000e`.
- **Merged B2 with `--no-ff` preserving history**: Merged `5bb71186d5a1c6be6213bae9c10f84dcd37ab3cd` into `main` at `66f38c92057b33fcde3837ed76eaebe56cd42f44`, integrating:
  - Shared `Compiler._validate_static_enum_arg(...)` and compile-time validation for `message()` types and `cutscene()` actions in `mlog/compiler.py` (mirrored byte-for-byte in `src/compiler.py`).
  - Replacement of both masked `# noqa: B017` assertions in `tests/test_tier4_messaging_and_cutscene.py` with `compile_py(...)` + `CompileError` assertions.
  - Pure-Python regression suite `tests/test_messaging_and_cutscene_validation.py` (`21` tests).
- **Resolved expected docs-only conflicts**: Reconciled `docs/HANDOFF.md` and `.agents/memory/handoff.md`, retaining Milestone 3's planning blueprint/DAG/`D1`–`D6` context (incl. `@announce`/`@pan` root-cause resolution) alongside B2's verified implementation and Gate 0 `PASS` details.
- **Reconciled roadmap & tracking docs**: Updated [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md), `docs/HANDOFF.md`, and `.agents/memory/handoff.md` with Gate 0 `PASS`, `66f38c9` merge commit, all remaining Medium/Low pre-existing findings mapped to assigned workstreams, and updated Wave 1 dependency graph.

---

## 2. Exact Next Steps (Next Milestone: Wave 1)

> [!IMPORTANT]
> Do **not** begin `P0-2` in Milestone 4. Integration stops cleanly on verified `main`.

1. **Wave 1 (5 remaining parallel, file-disjoint streams)** per [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) §4:
   - **`P1-2`** (`infra/ci-test-hygiene`): move `9` Mindustry-dependent tests out of `--fast`, add automated `tests/test_mirror_parity.py`, stabilize `test_linear_scaling_and_memory`, dispatch `mindustry-v160-9.yml` (`D3`).
   - **`P0-2`** (`fix/content-exception-narrowing`): narrow broad exception catches in `content_cache.py` and `content_analyzer.py`.
   - **`P1-3`** (`infra/sdist-packaging-hygiene`): remove `src/mlog.pyi` from `MANIFEST.in`, harden `publish.yml`.
   - **`P2-3A`** (`optimizer/liveness-and-defuse`): bitset liveness & shared def-use in `optimizer.py`.
   - **`P2-5`** (`infra/jvm-harness-cleanup`): deduplicate `appendObservableCoreState()`, reset `GlobalVars.rand`, clean `javac` warnings.
2. **Gate `IC-1` → Wave 2 (`P1-6`, `P1-1`, `P2-3B`) → `IC-2` → Wave 3 (`P1-4A` → `P1-4B` → `P1-4C`) → `IC-3` → Wave 4 (`P1-5A`, `P2-2` → `P1-5B`) → `IC-4` → Wave 5 (`P2-4` → `P2-1`) → `IC-5`**.

---

## 3. Remaining Pre-Existing Findings (Gate 0 Review) & Decisions

| Severity | Finding | Assigned Workstream |
| :---: | :--- | :--- |
| **Medium** | `BaseRegistry` `@`-prefix case/snake asymmetry (`mlog/mlog_registry.py:72-87`: `"@announce"`/`"@getHud"` accepted, `"@ANNOUNCE"`/`"@get_hud"` rejected) | **`D1` / Optional registry polish** (retain uniform normalization now; optionally align + test in `P1-6` or future PR) |
| **Medium** | `parser.py` vs `compiler.py` keyword-argument mismatch on `message()` (`mlog/parser.py:333` omits `"message"` from `_INTRINSICS_WITH_KEYWORDS`; `tests/test_messaging_and_cutscene_validation.py:232-235` bypassed `parser.py`; `tests/test_p2_ergonomics.py:317-324` expects `CompileError`) | **`P2-2`** (`compiler/ergonomics-diagnostics`) |
| **Low** | `raw(...)` escape-hatch edge cases in `_validate_static_enum_arg` (`mlog/compiler.py:2021-2029`), missing `cutscene` shadowed-`raw` test, missing `@`-prefix contract tests | **`P1-6`** (`fix/world-processor-intrinsic-validation`) |
| **Low** | `cutscene`/`message` multi-destination / non-query assignment quirks (`mlog/compiler.py:3763-3782, 3796-3827`) | **`P2-2`** (`compiler/ergonomics-diagnostics`) |
| **Low** | Decompiler round-trip edge cases (`mlog/decompiler/structured_ir.py:570-604` invalid `get_hud`/`set_hud` accepted; `mlog/decompiler/semantics.py:198-206` `defined_variables` overrides `KEYWORD_OR_ENUM`) | **`P2-3B`** (`decompiler/roundtrip-cleanup`) |
| **Info** | Remaining sibling World Processor opcodes (`setmarker`, `effect`, `makemarker` static-only; `status`, `weathersense`, `weatherset` variable-capable) | **`P1-6`** (`fix/world-processor-intrinsic-validation`) |

**Active Decisions (`D1`–`D6`)**:
- **D1** *(Decided in Gate 0)*: Retain `BaseRegistry` `@`-prefix normalization on non-`@` enum registries (non-blocking; `0` collisions across all `28` registries).
- **D2**: Authorize regenerating the `7` protected `.pyi` stubs before `P1-1`.
- **D3**: Trigger manual `workflow_dispatch` on `.github/workflows/mindustry-v160-9.yml` during `P1-2`.
- **D4**: Confirm retaining (or deprecating) the `14` private `_XCallable` exports in `mlog/__all__` before `P2-2`.
- **D5**: Keep physical `src/*.py` mirror parity intact until `ADR-007` (`P2-4`) is reviewed and approved.
- **D6**: Keep `mlog/metadata.py` stub-template modernization out of `P2-1` solo style barrier commit.

---

## 4. Verification Summary (Merged `main` Checkout)

- **`python3 run_tests.py --all`**: exit `0` — **`Ran: 2254 | Passed: 2254 | Skipped: 0 | Failures: 0 | Errors: 0`** (`246.88s`, stderr `3,680` bytes, `0` warnings).
- **`PYTHONDEVMODE=1 python3 run_tests.py --all`**: exit `0` — **`Ran: 2254 | Passed: 2254 | Skipped: 0 | Failures: 0 | Errors: 0`** (`217.92s`, stderr `3,680` bytes, **`0` warnings** across all warning classes).
- **`ruff check .`**: exit `0` (`All checks passed!`).
- **`isort --check-only .`**: exit `0` (`Skipped 12 files`).
- **`python3 -m unittest tests.test_agent_memory -v`**: exit `0` (`6/6` OK, `0.005s`).
- **Mirror parity**: `mlog/compiler.py == src/compiler.py`, `mlog/__init__.py == src/mlog.py`, `48/50` common `.py`/`.pyi` pairs identical (`diffs=['__init__.py', 'mlog.py']`).
- **Protected generated stubs (`7` `.pyi` files)**: `0` diffs from `36da83e`; all mirror pairs byte-identical.
- **Markdown links**: `20/20` relative links across `docs/DEVELOPMENT_STRATEGY.md`, `docs/HANDOFF.md`, `.agents/memory/handoff.md`, and `docs/GATE0_B2_INDEPENDENT_REVIEW.md` resolved (`0` broken).
- **Protected external/rule files**: `AGENTS.md` untouched (`0` diffs); `../Mindustry` clean at `17012d61d9e4c3cbd9820d87e81c24495486ac53`.
