# Handoff: Milestone 2 — Messaging & Cutscene Compile-time Validation (P0-1)

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini 4 Neon (High)
- **Branch**: `fix/messaging-cutscene-validation` (branched from `main` at `049db8a4b800458bf362232fa427d72bb442a529`)
- **Status**: **ready-for-review** — **`PASS`** (do not merge into `main` before independent review)
- **Published Baseline**: `v0.11.0` (annotated tag `79cf0e6` → commit `e65aac6`)
- **Mindustry Baseline**: `v160.7` (`17012d61d`, `archash=7445105cd2`, `lz4-java:1.10.2`; [ADR-006](adr/0006-mindustry-baseline-policy.md))

---

## 1. Completed Scope (P0-1)

- **Root cause fixed**: `mlog/compiler.py` (and mirrored `src/compiler.py`) previously guarded `validate_arg(...)` for `message()` and `cutscene()` with `if ... in REG_*.by_source_name else str(...)`, causing invalid literals, wrong types, variables, and dynamic expressions to bypass validation and emit invalid MLog bytecode rejected by Mindustry `v160.7` as `InvalidStatement`.
- **Implementation**: Added shared `Compiler._validate_static_enum_arg(...)` backed by SSOT registries `REG_MESSAGE_TYPES` (`announce`, `mission`, `notify`, `toast`) and `REG_CUTSCENE_ACTIONS` (`active`, `getHud`, `pan`, `setHud`, `shake`, `stop`, `zoom`).
  - Accepts matching DSL enums (`MessageType.*`, `CutsceneAction.*`), valid registry string literals (including constant-folded strings and supported aliases like `"get_hud"`/`"set_hud"`), and explicit `raw(...)` bypasses (when not shadowed).
  - Rejects invalid string literals (with `difflib` typo/case hints and valid token lists), wrong argument types (`int`, `float`, `bool`, `None`, wrong DSL enums, `Vars.*`, folded `IntEnum`), runtime variables (`ast.Name`), and dynamic expressions with clear `CompileError` diagnostics and source locations.
- **Tests**:
  - Replaced both masked `# noqa: B017` `Compiler().compile(str)` assertions in `tests/test_tier4_messaging_and_cutscene.py` with `compile_py(...)` + `CompileError` checks.
  - Added pure-Python regression suite `tests/test_messaging_and_cutscene_validation.py` (`21` tests covering `--fast` and `--all` tiers).
- **Protected invariants preserved**: `main` untouched, `7` protected generated `.pyi` stubs untouched, `AGENTS.md` and `../Mindustry` untouched, `mlog/compiler.py == src/compiler.py` byte-identical.

---

## 2. Exact Next Steps

1. Run independent review of `fix/messaging-cutscene-validation` against `main` (`049db8a`).
2. Merge into `main` only after independent review approval.
3. Continue Wave 1 branches per [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) (`fix/content-exception-narrowing`, `infra/ci-test-hygiene`, `infra/sdist-packaging-hygiene`, `decompiler/cleanup-and-mypy`, `optimizer/liveness-and-defuse`).

---

## 3. Remaining Limitations (Out of Scope for Milestone 2)

- Sibling World Processor intrinsics that use a similar conditional pattern (`effect`, `makemarker`, `setmarker`, `status`, `weathersense`, `weatherset`) were intentionally left untouched per Milestone 2 scope.
- Pre-existing decompiler quirk: if an MLog program defines a variable whose name matches a keyword (e.g. `set announce 1` followed by `message announce 3 @wait`), `decompiler/semantics.py` prioritizes `defined_variables` over `KEYWORD_OR_ENUM` and renders bare `message(announce)` rather than `message("announce")`.
- Pre-existing P0-2 and P1–P3 items tracked in [`docs/DEVELOPMENT_STRATEGY.md`](DEVELOPMENT_STRATEGY.md) remain for their dedicated branches.

---

## 4. Verification Summary

- **Focused tests**: `python3 -m unittest tests.test_messaging_and_cutscene_validation tests.test_tier4_messaging_and_cutscene tests.test_p2_ergonomics tests.test_decompiler_full_coverage tests.test_decompiler_api_coverage tests.test_registry -v` → **`157 / 157` OK** (`5.488s`).
- **Full suite**: `python3 run_tests.py --all` → **`2,254 / 2,254` passed, `0` skipped, `0` failures, `0` errors** (`157.01s`, Python `3.14.10` + live Mindustry `v160.7` JVM).
- **Linters**: `ruff check .` (`ruff 0.17.6`, exit `0`: `All checks passed!`), `isort --check-only .` (`isort 9.0.2`, exit `0`: `Skipped 12 files`).
- **Mirror parity & stubs**: `mlog/compiler.py == src/compiler.py` byte-identical; `0` diffs across all `7` protected `.pyi` stubs; `0` `mypy` errors in changed compiler lines.
