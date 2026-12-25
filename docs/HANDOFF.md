# Handoff: Milestone B6.1 — Fix Volatile Intermediate Operand Double-Read (B7-1)

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini Helium (High)
- **Status**: **ready-for-review** (B6.1 complete: B7-1 fixed identically in `mlog/compiler.py` & `src/compiler.py`; proven via IR assertions and Mindustry `v160.7` JVM `@counter` test; `run_tests.py --all` passes **`2,235/2,235`**; `ruff check .` exits **`0`**; no staging/commit/push/tag/release/upload)
- **Local HEAD**: **`b8b6b8a`** (`b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`; `main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Default Semantic Baseline (Unchanged)**: Mindustry **`v160.7`** (`17012d61d9e4c3cbd9820d87e81c24495486ac53`, `archash=7445105cd2`, `lz4-java:1.10.2`)
- **Milestone B6.1 Report**: [`docs/MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md`](MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md)
- **Previous Reports**: [`docs/MILESTONE_B7_FINAL_AUDIT.md`](MILESTONE_B7_FINAL_AUDIT.md) | [`docs/MILESTONE_B6_CHAINED_COMPARISONS.md`](MILESTONE_B6_CHAINED_COMPARISONS.md) | [`docs/MILESTONE_AO6_STUB_TEST_ISOLATION.md`](MILESTONE_AO6_STUB_TEST_ISOLATION.md) | [`docs/MILESTONE_B5_TYPING_MODERNIZATION.md`](MILESTONE_B5_TYPING_MODERNIZATION.md) | [`docs/MILESTONE_B4_4_MANUAL_CLEANUP.md`](MILESTONE_B4_4_MANUAL_CLEANUP.md) | [`docs/MILESTONE_B4_3_MYPY_STUB_CLEANUP.md`](MILESTONE_B4_3_MYPY_STUB_CLEANUP.md) | [`docs/MILESTONE_B4_2_ANNOTATION_EXPORT_CLEANUP.md`](MILESTONE_B4_2_ANNOTATION_EXPORT_CLEANUP.md) | [`docs/MILESTONE_B4_1_SAFE_MECHANICAL_CLEANUP.md`](MILESTONE_B4_1_SAFE_MECHANICAL_CLEANUP.md) | [`docs/MILESTONE_B3R_INDEPENDENT_REVIEW.md`](MILESTONE_B3R_INDEPENDENT_REVIEW.md) | [`docs/MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md`](MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md) | [`docs/MILESTONE_B2_SAFE_CLEANUP.md`](MILESTONE_B2_SAFE_CLEANUP.md) | [`docs/MILESTONE_B1_IMPORT_ORDERING.md`](MILESTONE_B1_IMPORT_ORDERING.md) | [`docs/MILESTONE_AO5_RUFF_ISORT_POLICY.md`](MILESTONE_AO5_RUFF_ISORT_POLICY.md)
- **ADR**: [`docs/adr/0006-mindustry-baseline-policy.md`](adr/0006-mindustry-baseline-policy.md)

---

## 1. Executive Summary

- **B6.1 Scope Completed (B7-1 Fixed):**
  - Root cause: `_compile_chained_compare_condition` (`mlog/compiler.py:6459-6475`, mirror `src/compiler.py:6459-6475`) only snapshotted `left_val` on entry to each link, so volatile `@*` intermediate operands (e.g., `0 < Vars.time < 1e18`, `0 < Vars.tick < Vars.time < 1e18`, `None is not Vars.unit is not None`, `0 < raw('@time') < 1e18`) were read directly in link `i - 1` and read a second time into `__tmpN` for link `i`.
  - Fix: Immediately after `right_val = self._compile_compare_operand(right_node)`, when `i < last_idx and type(right_node) is not ast.Constant and right_val.startswith("@")`, snapshot `right_val` into a fresh temp via `IRSet` and replace `right_val = snap`. The next link receives `__tmpN` and skips re-snapshotting. Identical `8`-line diff in `mlog/compiler.py` and `src/compiler.py`.
  - Preserves left-to-right evaluation, short-circuiting, strict `is`/`is not` (`strictEqual`) semantics, B6 mutation snapshotting, ordinary chains / non-intermediate endpoints (no unnecessary snapshots), and `optimize=False` / `fold_constants=False` behavior.
  - Regression tests added: `+3` pure-Python tests in `tests/test_chained_comparisons.py` and `+1` Mindustry `v160.7` JVM test in `tests/test_chained_comparisons_jvm.py` (incl. `@counter` double-read proof returning `1.0` across all `4` `fold`/`opt` modes).
- **Validation (Freshly Executed):**
  - Focused comparison suites: **`22/22 OK`** (`7.530s`).
  - AO6 stub isolation tests (`tests.test_imports_and_stub`): **`21/21 OK`** (`5.063s`).
  - Full suite `env -u PYTHONPATH python run_tests.py --all`: **`2,235/2,235 PASSED`** (`205.874s`, `0` skipped, `0` failures, `0` errors; `+4` vs B6/B7 `2,231`).
  - `ruff check .` -> exit **`0`**, **`All checks passed!`**.
  - `isort --check-only .` -> exit **`0`**, **`Skipped 12 files`**.
  - `git diff --check` -> exit **`0`**.
  - Python 3.9 AST across all `4` edited `.py` files -> **`PY39_AST_OK 4`**.
  - `mypy --no-native-parser --no-incremental --follow-imports=silent --explicit-package-bases` on all `6` B6/B6.1 `.py` files -> **`740` errors in `2` files** (`370` each in `mlog/compiler.py` & `src/compiler.py`, exact match to B6/B7 baseline; **`0`** in the other `4` files).
  - Mirror parity: `shared=50` (`48` identical, `2` expected diffs: `__init__.py`, `mlog.py`), `diff -u mlog/compiler.py src/compiler.py` = `0` lines; public API: **`150`** sorted symbols (`VERSION=0.10.0`); all `7/7` generated `.pyi` stub SHA-256 hashes, byte sizes, and `st_mtime_ns` timestamps unchanged post-suite; `B6_1_TEMP_LEAKS=0`, `STAGED=0`, `AGENTS_DIFF=0`, `MINDUSTRY_STATUS=0`.

---

## 2. Remaining Diagnostics (`0` Ruff)

- **Ruff (`ruff check .`):** **`0`** errors repository-wide.
- **B7-1 (Caveat `C4`):** **RESOLVED** in B6.1.
- **B4 Groups 2–4, B5, AO6, B6, & B6.1:** **COMPLETE**.

---

## 3. Next Actions

1. Review the accumulated AO5–B6.1 working tree (`244` status entries: `228 M`, `16 ??`; `STAGED=0`) and split into clean commits when ready.
2. Address B7 release-workflow caveats (`C1`–`C3`: commit/push, version bump from already-published `0.10.0`, remote CI incl. Python `3.9` runtime and new `jvm-v160-7` / `v160.9` workflows) before tagging/releasing.
3. Optionally wire `ruff check .` and `isort --check-only .` into `ci.yml` / `requirements-dev.txt` (`C5`).

---

## 4. Blockers / Risks

- No B6.1 blockers.
- B7 release-workflow caveats (`C1`–`C3`, `C5`–`C10`) remain open as documented in [`docs/MILESTONE_B7_FINAL_AUDIT.md`](MILESTONE_B7_FINAL_AUDIT.md).
- Termux runs Python `3.14.10` (Python `3.9` verified via AST only) and `mypy 2.4.1` requires `--no-native-parser`.
- `in`/`not in` rejected with `CompileError`; `_fold_compare` leaves multi-link chains unfolded intentionally; Mindustry `v160.7` coerces `0 / 0` to `null`.
