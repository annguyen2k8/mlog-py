# Handoff: Milestone 1 — Project Audit, Documentation Cleanup & Branch-Based Development Plan

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon
- **Status**: **done** — **`PASS`**
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`; pre-Milestone 1 `main` HEAD `a754e99`)
- **Next Release Version**: Unassigned (to be determined from actual merged SemVer impact)
- **Python Support Policy**: `requires-python = ">=3.11"` (`3.11`–`3.14` CI-verified; `3.9`/`3.10` dropped; `3.15` deferred/unsupported)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`); `v160.9` isolated in non-blocking [`.github/workflows/mindustry-v160-9.yml`](../.github/workflows/mindustry-v160-9.yml) ([ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Current State & Authoritative References

- **Documentation Audit**: [`docs/DOCUMENTATION_AUDIT.md`](DOCUMENTATION_AUDIT.md) (`87/87` pre-cleanup docs read & audited; `62` historical reports archived via `git mv` into [`docs/history/`](history/README.md); `0` deleted; `0` broken internal links).
- **Documentation Structure & Rules**: [`docs/DOCUMENTATION_STRUCTURE.md`](DOCUMENTATION_STRUCTURE.md) (`docs/` root reduced from `73` files to `14` authoritative docs; no new `docs/MILESTONE_*.md` files at `docs/` root).
- **Development Strategy & Branch Plan**: [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) (evidence-based P0–P3 backlog, 6 shared-file conflict zones, 11 scoped branches across Waves 1–3).
- **Active Policies & Invariants** (verified unchanged): `optimize=False` default, zero runtime dependencies, `150`-symbol public API, `mlog/` canonical package + `src/` dual shim/mirror (`48/50` common identical, `src/mlog.py == mlog/__init__.py`), `7` protected generated `.pyi` stubs untouched, `AGENTS.md` and `../Mindustry` untouched.
- **Legacy Local Branches**: `feature/array`, `feature/aug-assign`, and `feature/constant-folding` are all already merged into `main` (`git branch --no-merged main` is empty); remote has only `origin/main`.

---

## 2. Exact Next Steps

1. Keep `main` stable; start implementation on the recommended first branch:
   - **`fix/messaging-cutscene-validation`** (P0-1): add compile-time enum/action validation for `message()` and `cutscene()`, replace both masked `# noqa: B017` `Compiler().compile(str)` assertions in `tests/test_tier4_messaging_and_cutscene.py` with `CompileError` checks, and verify mirror parity + full `--all` suite.
2. Safe concurrent Wave 1 branches (zero shared-file overlap with P0-1):
   - `fix/content-exception-narrowing` (P0-2)
   - `infra/ci-test-hygiene` (P1-2: move 9 Mindustry tests out of `--fast`, add automated mirror-parity test, stabilize scaling test, dispatch `mindustry-v160-9.yml`)
   - `infra/sdist-packaging-hygiene` (P1-3: exclude `src/mlog.pyi` from `MANIFEST.in`, harden `publish.yml`)
   - `decompiler/cleanup-and-mypy` (P1-5/P2-3 decompiler slice)
   - `optimizer/liveness-and-defuse` (P2-3 optimizer slice)
3. Sequence Wave 2 (`runtime/vars-queries-token` → `compiler/modularize-lowering` → `infra/mypy-core-typing` → `compiler/ergonomics-diagnostics`) and Wave 3 solo barrier (`infra/pep604-typing-style`) per [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md).

---

## 3. Unresolved / Tracked Items

- **P0**: `message()`/`cutscene()` missing validation + masked `B017` tests; broad exception catches in `content_cache.py:1795` and `content_analyzer.py`.
- **P1**: `Vars.queries` (`@queries`) missing from registry; `9` Mindustry-dependent tests skipped in `--fast` CI; `mindustry-v160-9.yml` not yet manually dispatched; `src/mlog.pyi` in sdist (`MANIFEST.in`); `784` internal `mypy` errors across `14` `mlog/` files + `2` `mlog/beta/__init__.pyi` overload edge cases; large monoliths (`compiler.py` 7,517 LOC, `content_dataflow.py` 7,873 LOC, `structurer.py` 1,858 LOC).
- **Deferred (P2/P3)**: `UP007` (`224`) / `UP045` (`1,326`) PEP 604 migration, Python `3.15` support, stale gitignored `dist/mlog_py-0.8.0-py3-none-any.whl` untouched locally.

---

## 4. Verification Summary

- **Internal Markdown links**: `477` internal relative links across `91` Markdown files — **`0` broken**.
- **Full test suite**: `python3 run_tests.py --all` → **`2,233 / 2,233` passed, `0` skipped, `0` failures, `0` errors** (`275.45s`, Python `3.14.10` + real Mindustry `v160.7` JVM).
- **Memory & examples checks**: `python3 -m unittest tests.test_agent_memory tests.test_compiler_examples -v` → **`10 / 10` OK**.
- **Ruff & `isort`** (non-applicable to Markdown-only diffs; executed to verify unchanged Python baseline): `ruff check .` (`All checks passed!`), `isort --check-only .` (exit `0`, `Skipped 12 files`).
- **Protected invariants**: `0` non-Markdown diffs; `AGENTS.md`, `../Mindustry`, `mlog/`↔`src/` mirror (`48/50` + `src/mlog.py`), and all `7` generated `.pyi` stubs verified untouched.
