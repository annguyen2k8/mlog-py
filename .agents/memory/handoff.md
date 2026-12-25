# Task handoff

- **Updated**: 2026-12-25
- **Agent**: Antigravity / Gemini Helium (High)
- **Status**: ready-for-review
- **Goal**: Milestone B6.1 — Fix B7-1 volatile `@*` intermediate operand double-read in chained comparisons (`mlog/compiler.py:6459-6475` and mirror `src/compiler.py`), verify with IR and Mindustry `v160.7` JVM regression tests, and preserve all existing working-tree changes.

## Done

- Investigated B6/B7 reports, handoffs, `_compile_chained_compare_condition`, `_compile_compare_operand`, value/condition lowering, and `mlog/optimizer.py` (`SingleUseTempPropagationPass` line `921` already blocks `@*` copy propagation and 2-use temps are never folded).
- Fixed B7-1 identically in `mlog/compiler.py:6475-6484` and `src/compiler.py:6475-6484`: snapshot `right_val` via `IRSet` into a fresh `__tmpN` immediately after compiling it when `i < last_idx and type(right_node) is not ast.Constant and right_val.startswith("@")`, reusing `snap` for both adjacent links while leaving non-intermediate endpoints, ordinary chains, `strictEqual`, and B6 mutation handling intact.
- Added `+3` pure-Python regression tests in `tests/test_chained_comparisons.py` (`0 < Vars.time < 1e18`, `raw('@time')`, longer/multiple volatile chains, `None is not Vars.unit is not None`, `0 < Vars.time < f()`, duplicate/all-same `@time`, `while`, no-unnecessary-snapshot checks) and `+1` Mindustry `v160.7` JVM test in `tests/test_chained_comparisons_jvm.py` (incl. `@counter` double-read proof across all `4` `fold`/`opt` modes).
- Created `docs/MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md` and updated `docs/HANDOFF.md` and `.agents/memory/handoff.md`.

## Next

1. Review the B6.1 diff and `docs/MILESTONE_B6_1_VOLATILE_OPERAND_FIX.md` alongside the accumulated AO5–B6 working tree (`244` status entries: `228 M`, `16 ??`, `STAGED=0`).
2. Before any release, resolve B7 caveats `C1`–`C3` (split/commit/push, bump version from already-published `0.10.0`, run remote CI incl. Python `3.9` runtime and new `jvm-v160-7` / `v160.9` workflows).
3. Keep latent B017 `message`/`cutscene` cases, B3/B4 minor doc citation drift, and wiring Ruff/`isort` into CI separate.

## Blocked

- none for B6.1.
- Known limitations (unchanged): `in`/`not in` rejected (`CompileError`); `_fold_compare` leaves multi-link chains unfolded intentionally; Mindustry `v160.7` coerces `0 / 0` to `null`; immutable `@*` content enums share the `@` prefix and are harmlessly snapshotted if intermediate; Termux runs Python `3.14.10` and `mypy 2.4.1` requires `--no-native-parser`.
- Commit/push/tag/release/upload not requested.

## Verification

- `env -u PYTHONPATH python -m unittest -v tests.test_chained_comparisons tests.test_chained_comparisons_jvm` -> **`22/22 OK`** (`7.530s`).
- `env -u PYTHONPATH python -m unittest -v tests.test_imports_and_stub` -> **`21/21 OK`** (`5.063s`).
- `env -u PYTHONPATH python run_tests.py --all` -> **`2,235/2,235 PASSED`** (`205.874s`, `0` skipped, `0` failures, `0` errors; `+4` vs B6/B7 `2,231`).
- `ruff check .` -> exit `0`, **`All checks passed!`**; `isort --check-only .` -> exit `0`, `Skipped 12 files`; `git diff --check` -> exit `0`.
- Python 3.9 AST on all `4` edited `.py` files -> **`PY39_AST_OK 4`**.
- `mypy --no-native-parser --no-incremental --follow-imports=silent --explicit-package-bases` on all `6` B6/B6.1 `.py` files -> **`Found 740 errors in 2 files (checked 6 source files)`** (`370` each in `mlog/compiler.py` & `src/compiler.py`, exact B6/B7 baseline match; `0` in the other `4` files).
- Mirror parity `48/50` (`mlog/compiler.py == src/compiler.py`), public API `150` sorted symbols (`VERSION=0.10.0`), all `7/7` generated `.pyi` stubs unchanged post-suite (SHA-256, size, `st_mtime_ns`), `B6_1_TEMP_LEAKS=0`, `STAGED=0`, `AGENTS_DIFF=0`, `MINDUSTRY_STATUS=0`.
