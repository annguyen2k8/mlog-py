# Task handoff

- **Updated**: 2026-12-29
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Status**: done
- **Goal**: Complete Phase 0 (workspace/worktree and `docs/` cleanup) and Phase 1 (selective PR 1A, PR 1B, PR 1C recovery from archived `01b26fd` without M17–M21 workflow bloat) on local `main`, verified against Mindustry `v160.7` and cross-reviewed by independent subagents.

## Done

- **Phase 0 (`1618af4`)**: Removed 34 stale worktrees, anchored `01b26fd` at local branch `archive/wave1-wave2-01b26fd`, removed 62 historical milestone/audit reports + `docs/HANDOFF.md` (`docs/` reduced to 17 live files), and fixed all Markdown links.
- **PR 1A (`000b4f9`, merged at `26cdf3f`)**: Applied `P1-2` (CI `--fast` hygiene verifier + `TestMirrorParity`), `P1-3` (sdist `src/` exclusion + `publish.yml` PR checks), and `P2-5` (`MindustryHarness.java` cleanup, deterministic `GlobalVars.rand` reset, zero `javac` warnings).
- **PR 1B (`264c8ee`, merged at `b1cb077`)**: Applied `P0-1` (`message`/`cutscene` validation), `P1-6` (Group A/B World Processor validation), `P1-1` (`Vars.queries` + regenerated 7 `.pyi` stubs via `python3 -m mlog.metadata` -> `53/53` opcodes, `37` tokens), and `P0-2` (narrowed `content_cache`/`content_analyzer` exceptions). Cross-review subagent verdict: `PASS_WITH_NOTES` (`0` blocking).
- **PR 1C (`d920397`, merged at `defe453`)**: Applied `P2-3A` (`optimizer.py` bitset liveness, bitmask coloring, shared def-use) and `P2-3B` (decompiler keyword deduplication & round-trip edge cases). Cross-review subagent verdict: `PASS_WITH_NOTES` (`0` blocking).
- Preserved all protected boundaries: `AGENTS.md` (`0` diff), `optimize=False` default, `../Mindustry` clean at `v160.7` (`17012d61d9e4c3cbd9820d87e81c24495486ac53`), local-only commits (not pushed to `origin`).

## Next

1. On user instruction: push `main` to `origin` (and optionally prepare/tag `v0.12.0` release after remote CI passes `6/6` green).
2. Begin **Phase 2A.1** (`compiler/modularize-lowering`): extract internal `mlog/_compiler_*.py` modules from `mlog/compiler.py` (`7,922` LOC) with byte-identical MLOG across 20 benchmarks & 32 corpus files (`<= 3%` latency delta, mirrored in `src/` + `src/__init__.py`).
3. Alternatively, start **Phase 3** user-facing items (`mlog compile --stats`, `P2-2` compiler ergonomics/diagnostics, or `mlog.beta.Array` stabilization).

## Blocked

- none.

## Verification

- `ruff check .`: `All checks passed!` (exit `0`); `isort --check-only .`: `Skipped 12 files` (exit `0`).
- `python3 tools/build_harness.py -o "$TMP" --test`: zero `javac` warnings, sanity test passed (exit `0`).
- `python3 run_tests.py --fast -v` + `tools/verify_ci_fast_hygiene.py`: **`1,579/1,579` passed** (`5/5` mirror parity, `0` skipped, `0` failures, `0` errors, `174.42s`, exit `0`).
- `python3 run_tests.py --jvm` (real Mindustry `v160.7` engine): **`751/751` passed** (`0` skipped, `0` failures, `0` errors, `50.59s`, exit `0`).
- **Combined full suite on `defe453`**: **`2,330/2,330` PASSED** (`0` skips, `0` failures, `0` errors).
