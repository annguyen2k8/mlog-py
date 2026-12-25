# Milestone B3R — Independent Diff Review & B4 Readiness

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Local `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Mode**: Read-only independent review (no runtime code, tests, stubs, configuration, or existing milestone reports modified; nothing staged, committed, pushed, tagged, released, or uploaded; B4 not started)
- **Reviewed Report**: [`docs/MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md`](MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md)
- **Baseline / Prior Reports**: [`docs/MILESTONE_AO5_RUFF_ISORT_POLICY.md`](MILESTONE_AO5_RUFF_ISORT_POLICY.md), [`docs/MILESTONE_AO2_POST_RUFF_AUDIT.md`](MILESTONE_AO2_POST_RUFF_AUDIT.md), [`docs/MILESTONE_B1_IMPORT_ORDERING.md`](MILESTONE_B1_IMPORT_ORDERING.md), [`docs/MILESTONE_B2_SAFE_CLEANUP.md`](MILESTONE_B2_SAFE_CLEANUP.md)
- **Overall Verdict**: **`PASS WITH CAVEATS`** — **B3 is safe to carry forward into B4.** Zero `BLOCKER` and zero `NEEDS FIX` semantic regressions were found in B3 code edits.

---

## 1. Executive Summary & Readiness Verdict

| Area | Classification | Summary |
| --- | :---: | --- |
| Git state, boundaries & AO5/B1/B2 integrity | **PASS WITH CAVEATS** | `HEAD` matches `b8b6b8a...`; zero unintended edits to `pyproject.toml`, `examples/`, `mlog/metadata.py`, non-B3 `mlog/` files, `AGENTS.md`, generated stubs, or `../Mindustry`. Caveat: AO5+B1+B2+B3 share one uncommitted working tree (no B2 commit/tag). |
| `BLE001` narrowing (49) & `# noqa: BLE001` (36) | **PASS WITH CAVEATS** | Every narrowed handler matches Python 3.9+ exception hierarchies; all 36 `# noqa: BLE001` suppressions preserve pre-existing fallback boundaries. Caveats note pre-existing broad-catch behavior preserved verbatim (`child.unlink()`, `reason="parse_error"`) and `MemoryError` no longer caught around `ast.parse`. |
| `B023` default-argument binding (45) | **PASS** | `_eval_scope_ops` keyword-only defaults and both test worker closures execute synchronously within their loop iteration; no call site passes or mutates the captured args. |
| `PLW1510` explicit `check=False` (40) | **PASS** | Exact 40 added `check=False` sites; 0 lack `.returncode` checks within +15 lines. |
| `TRY004` suppressions (36) & `ValueError` contracts | **PASS WITH CAVEATS** | Code preserves `ValueError` contracts cleanly (`beta/__init__.py` + `content_cache.py`). Minor B3 report citation inaccuracy: `Array(True)`/`Array(False)` are tested in `tests/test_unified_array.py:140-151`, not `tests/test_block_array.py`. |
| `S110` elimination (29) | **PASS** | All 29 resolved via concrete exception narrowing; zero `# noqa: S110` remain. |
| `SIM115` OS lock fd lifetime (8) | **PASS** | All 4 mirrored `open()` sites in `_acquire_os_lock` must remain open until `_release_os_lock()` / `_close_fp()`. |
| `B017` test assertions (15) & 2 `# noqa: B017` | **PASS WITH CAVEATS** | 13 tightened to `CompileError` (8 migrated from buggy `Compiler().compile(str)`). Live `compile_py` confirms the remaining 2 (`message`, `cutscene`) compile as raw tokens; retaining `# noqa: B017` preserves intent without silently faking tests or altering compiler behavior. |
| `PYI036` (6), `RUF012` (4), `RUF013` (2) | **PASS** | Python 3.9-compatible, `from __future__ import annotations` verified on `content_cache.py`, `ClassVar` matches `_VarsMeta` and read-only dict usage, zero new `UP006`/`UP035`. |
| `EXE001` executable modes (3) | **PASS** | `run_tests.py`, `tools/benchmark_compiler.py`, `tools/build_harness.py` changed `100644 => 100755` (matching `compiler.py`), all carry `#!/usr/bin/env python3`. |
| Tooling, parity, API & stub invariants | **PASS** | Ruff `4,870`, B3 rules `0`, `RUF100` `0`, `I001` `0`, `isort` exit `0`, `git diff --check` clean, Py3.9 AST `182/182`, mirror parity `48/50` (`mlog/__init__.py == src/mlog.py`), 150 `__all__` symbols, 7/7 generated stub SHA-256 unchanged. |

**Conclusion:** B3 is **safe to carry forward into B4**. The minor caveats documented below are either pre-existing behaviors intentionally left untouched by B3, a pre-existing latent test defect tracked for separate triage, or a harmless test-file citation inaccuracy in the B3 report.

---

## 2. Actual Repository State & Attribution Audit

### 2.1 Git State (Freshly Executed)
- `git rev-parse HEAD`: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`
- Branch: `main...origin/main [ahead 4]`
- Staged changes (`git diff --cached --stat`): empty (`0` staged files)
- Modified tracked non-doc files: `183` (`182` `.py` + `pyproject.toml`), `941 insertions(+), 896 deletions(-)` (plus `.agents/memory/handoff.md` and `docs/HANDOFF.md`)
- Untracked files (4): `docs/MILESTONE_AO5_RUFF_ISORT_POLICY.md`, `docs/MILESTONE_B1_IMPORT_ORDERING.md`, `docs/MILESTONE_B2_SAFE_CLEANUP.md`, `docs/MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md`
- Mode changes (`git diff --summary`): `run_tests.py`, `tools/benchmark_compiler.py`, `tools/build_harness.py` (`100644 => 100755`)

### 2.2 Caveat — Accumulated Uncommitted Working Tree (`PASS WITH CAVEATS`)
- **Affected scope:** Entire working tree relative to `b8b6b8a...`
- **Evidence:** AO5, B1, B2, and B3 were all left uncommitted in the working tree; no separate git commit or tag exists for the B2 baseline.
- **Impact:** A pure `git diff b2..b3` is not possible from Git history alone. B3-vs-B2 separation was independently reconstructed by scanning all `183` modified non-doc files against the B1/B2 inventories and inspecting every non-import, non-B2 hunk.
- **AO5/B1/B2 Integrity Verification:**
  - `pyproject.toml`: contains only AO5 policy (`target-version = "py39"`, `extend-exclude` exact 8 paths, `ignore` of 4 rules, narrow `per-file-ignores`, `[tool.isort]`) plus B1 `combine-as-imports` / `combine_as_imports = true`. Zero B3 alterations.
  - `examples/` (7 modified files): strictly import sorting (`I001`) and unused-import/variable cleanup (`F401`/`F841`) from B1/B2.
  - `mlog/metadata.py` (+ `src/` mirror): strictly `I001` import sorting and B2 removal of unused `BlockCategory`/`UnitCategory` inside `generate_content_pyi()`.
  - Other `21` non-B3 modified `mlog/` files: verified zero `noqa`, `check=`, `except`, `ClassVar`, `Optional[`, or `assertRaises` hunks.

---

## 3. Detailed High-Risk Findings

### 3.1 `BLE001` Narrowing (49) & Inline `# noqa: BLE001` (36) — `PASS WITH CAVEATS`

Exact `# noqa` audit across the entire diff: **`82` added, `0` removed** (`TRY004`: `36`, `BLE001`: `36`, `SIM115`: `8`, `B017`: `2`). Only `1` pre-existing `# noqa` exists in the repo (`tests/test_content_api.py:250`: `import mypy  # noqa: F401`).

#### Narrowed sites verified (no semantic regression)
- `mlog/__init__.py:192` & `src/mlog.py:192` (`_get_version`): `except (OSError, UnicodeDecodeError):` covers `open()`/`read` and UTF-8 decoding before `importlib.metadata` fallback.
- `mlog/__init__.py:456,461` & `src/mlog.py:456,461` (`_read_interactive_line`): `except (KeyboardInterrupt, EOFError): raise` preserved; `except (OSError, ValueError):` covers `/dev/tty` open/read/decode errors (`UnicodeDecodeError <= ValueError`); fallback `sys.stdin.readline()` catches `(OSError, ValueError, AttributeError)` (covers `sys.stdin is None`).
- `mlog/comments.py:66` & `src/comments.py:66`: `tokenize.generate_tokens(io.StringIO(source).readline)` catches `(tokenize.TokenError, IndentationError)` (`TabError <= IndentationError`). Freshly checked on malformed strings.
- `mlog/compiler.py:946` & `src/compiler.py:946`: `v1 ** v2` is guarded to non-bool `int`/`float`, non-zero/non-negative-zero-exp, non-negative-base-non-int-exp, `abs(v2) <= 100`. Catching `(OverflowError, ZeroDivisionError, ValueError)` covers every numeric failure path; `TypeError` is unreachable.
- `mlog/decompiler/dsl_symbols.py:800` & `src/decompiler/dsl_symbols.py:800` and `mlog/content_analyzer.py:1409` & `src/content_analyzer.py:1409`: `ast.parse(...)` catches `(SyntaxError, ValueError, RecursionError)`.
  - **Caveat (low):** Rare non-parse exceptions such as `MemoryError` are no longer swallowed around `ast.parse`. This does not affect valid/malformed Python syntax inputs and generally avoids masking fatal process exhaustion.
- `tools/benchmark_compiler.py:757`: `subprocess.check_output(["git", ...])` catches `(OSError, subprocess.SubprocessError)` (covers missing `git` and `CalledProcessError`).
- `mlog/content_cache.py:1348,1395,1872` & `src/content_cache.py`: all 3 `json.loads(raw_bytes)` sites catch `(ValueError, RecursionError)`. Confirmed `json.JSONDecodeError <= ValueError` and `UnicodeDecodeError <= ValueError`.
- `mlog/mindustry_validator.py` & `src/mindustry_validator.py`:
  - Lines `295,305,310,315,320,383`: `base64.b64decode(...).decode("utf-8")` catches `ValueError`. Freshly verified `binascii.Error`, `UnicodeDecodeError`, and `UnicodeEncodeError` are all subclasses of `ValueError` in Python 3.9+.
  - Lines `502,591,603`: `proc.poll()` / `proc.kill()` catch `OSError`.
  - Lines `576`: `os.read(fd, 4096)` catches `OSError` (includes `BrokenPipeError`, `EBADF`).
  - Lines `598,607`: `proc.terminate()`/`proc.wait(timeout=1.0)` catch `(OSError, subprocess.SubprocessError)` (`subprocess.TimeoutExpired <= subprocess.SubprocessError`).
  - Lines `620,627`: `proc.stdin.write`/`flush` and `stream.close()` catch `(OSError, ValueError)` (covers `BrokenPipeError` and closed-file `ValueError`).

#### All 36 `# noqa: BLE001` suppressions (18 mirrored pairs)
- `mlog/decompiler/structurer.py:384` (+ `src/` mirror, 2 total): zero-guessing decompiler boundary returning `UnstructuredNode` with raw instructions. Justified.
- `mlog/content_analyzer.py:1502,1523,1661,1682` (+ `src/` mirror, 8 total): per-file isolation around `analyze_content(...)` appending `SkippedFile(..., reason="parse_error", ...)`.
  - **Caveat (pre-existing):** Non-parse bugs inside `analyze_content(...)` are also labeled `reason="parse_error"`. B3 did not change this behavior.
- `mlog/content_cache.py:1768,1795,2151,2279,2659,2774` (+ `src/` mirror, 12 total): corrupt index rebuild, unreadable entry cleanup, corrupt SQLite row/snapshot fallback (after `sqlite3.DatabaseError`), and corrupt payload deserialization incrementing `_corrupt_ignored`.
  - **Caveat (pre-existing):** Line `1795` calls `child.unlink()` inside a broad `except Exception:`. B3 preserved existing behavior verbatim; consider narrowing to cache/JSON/OS errors in a separate refactor if desired.
- `mlog/mindustry_validator.py:556,675,694,719,767,816,864` (+ `src/` mirror, 14 total): daemon startup handshake and RPC fallback to one-shot subprocess (`_stop()` + `return None`), and one-shot `subprocess.run` fallback preserving `"Subprocess error: {e}"` after `subprocess.TimeoutExpired`. Justified.

### 3.2 `B023` Default-Argument Binding & Closures (45) — `PASS`
- `mlog/content_dataflow.py:3787-3797` (+ `src/` mirror, 40 diagnostics): `_eval_scope_ops` defined inside `for mid, info in modules_by_id.items():` binds `*, mid: str = mid, info: _ModuleStaticInfo = info, mod_sdata3: _LocalModuleStaticData = mod_sdata3`.
  - Verified all 6 grep occurrences: definition at L3787, 3 recursive calls at L3912/L3917/L3938, 2 synchronous calls at L3952/L3970. No call passes those keyword args, no assignment inside `_eval_scope_ops` rebinds them, and the closure never escapes the loop iteration.
- `tests/test_content_cache.py:809-813` (`_read_deep`, 3 diagnostics): captures `dp_recs=dp_recs, lock=lock, results=results`; threads join inside the loop iteration.
- `tests/test_property_and_cache_verification.py:142` (`_read_worker`, 2 diagnostics): captures `cdir=cdir, backend=backend`; `ThreadPoolExecutor` finishes inside the loop iteration.

### 3.3 `PLW1510` Subprocess Return-Code Handling (40) — `PASS`
- Freshly counted **`40` added `check=False` lines**: `mlog/mindustry_validator.py` (3), `src/mindustry_validator.py` (3), `tools/build_harness.py` (1), and 12 test files (`test_cli_functions`: 1, `test_comment_to_print`: 1, `test_content_api`: 1, `test_content_cache`: 4, `test_content_dataflow`: 2, `test_content_explain`: 2, `test_content_validator`: 2, `test_imports_and_stub`: 3, `test_milestone_u_compat`: 1, `test_packaging_and_wheel`: 9, `test_phase1f`: 5, `test_public_api_contracts`: 2).
- Programmatically verified **`0`** added `check=False` sites lack a `returncode` check within `+15` lines.
- Existing `tests/_mypy_helper.py:10` already had `check=False` prior to B3 and intentionally inspects `stdout + stderr` text for `--no-native-parser`. `tests/test_packaging_and_wheel.py:52,121` and `tools/benchmark_compiler.py:679` already had `check=True` prior to B3.

### 3.4 `TRY004` Suppressions & `ValueError` Contracts (36) — `PASS WITH CAVEATS`
- `mlog/beta/__init__.py:258` (+ `src/` mirror, 2 total): `if isinstance(first_arg, bool): raise ValueError(...)` matches sibling size-validation checks at `mlog/beta/__init__.py:24,122,245,278,294`.
- `mlog/content_cache.py:201,210,243,249,262,301,433,436,441,494,500,514,948,987,1010,1038,1147` (+ `src/` mirror, 34 total): cache deserialization validators raise `ValueError` as the corruption contract, caught upstream by `AnalysisCache.get_analysis` / `get_validation` and asserted in `tests/test_content_cache.py:334,370`.
- **Minor factual discrepancy (documentation only — `PASS WITH CAVEATS`):**
  - **Location:** `docs/MILESTONE_B3_SAFETY_EXCEPTION_CLEANUP.md` §4.7.
  - **Finding:** Report cites `tests/test_local_array.py` and `tests/test_block_array.py` as asserting `ValueError` for `Array` bool size validation. In reality, `Array(True)`, `Array(False)`, `Array(size=True)`, `Array(size=False)`, and `Array("cell1", True)` are tested in **`tests/test_unified_array.py:140-151`**. (`tests/test_local_array.py:59` tests `PureLocalArray(True)` and `tests/test_block_array.py:54-65` tests `PureBlockArray` invalid block/size values.)
  - **Impact:** Documentation citation only; runtime contract and `# noqa: TRY004` are valid. Existing B3 report was left unmodified per review boundaries; noted in handoff.

### 3.5 `S110` Exception Handling (29) — `PASS`
- All 29 `S110` diagnostics disappeared via concrete exception narrowing with zero `# noqa: S110` comments added or left behind. Every `except ...: pass` reviewed is an explicit best-effort fallback/teardown/skip path (`_get_version`, `ConstantFolder` `ast.Pow`, optional base64 fields, daemon teardown/pipe cleanup).

### 3.6 `SIM115` OS Lock File-Descriptor Lifetime (8) — `PASS`
- `mlog/content_cache.py:1584,1587,1592,1601` (+ `src/` mirror): `_acquire_os_lock` assigns `self._fp = fp` and relies on `_release_os_lock()` / `_close_fp()` in `__exit__` (or error paths inside `_acquire_os_lock`) to release `fcntl.flock` / `msvcrt.locking` and close the descriptor. Using `with open(...)` would close the fd and immediately drop the lock upon return. All 8 `# noqa: SIM115` directives are justified.

### 3.7 `B017` Test Assertions & Retained `# noqa: B017` (15) — `PASS WITH CAVEATS`
- Tightened `13` sites to `CompileError`: `tests/test_unit_namespace.py` (4), `tests/test_tier4_audio_markers_and_final.py` (7; 6 migrated from `Compiler().compile(str)` to `compile_py(str)`), `tests/test_tier4_messaging_and_cutscene.py:264-269` (`cutscene.pan(10)` and `cutscene.shake(5)` migrated to `compile_py(str)`).
- **Fresh live verification of `compile_py(...)`:**
  - `message('invalid_type', 3)` -> **COMPILED** to `'message invalid_type 3 @wait\n'`
  - `cutscene('nonexistent_action')` -> **COMPILED** to `'cutscene nonexistent_action 0 0 0 0\n'`
  - `cutscene.pan(10)` -> **RAISED** `CompileError: <stdin>:2:1: invalid arguments for cutscene.pan: expected cutscene.pan(x, y, [speed=0.06])`
  - `cutscene.shake(5)` -> **RAISED** `CompileError: <stdin>:2:1: invalid arguments for cutscene.shake: expected cutscene.shake(amount, duration)`
- **Caveat (pre-existing latent test defect):** `tests/test_tier4_messaging_and_cutscene.py:255,260` retain `Compiler().compile(str)` (which raises `AttributeError`) with `# noqa: B017` and inline `NOTE:` comments. Preserving them rather than altering compiler validation or silently rewriting test assertions was appropriate for B3. Track separately if strict enum validation for `message`/`cutscene` is desired.

### 3.8 `PYI036` (6), `RUF012` (4), `RUF013` (2) — `PASS`
- `PYI036`: `mlog/content_cache.py:1555-1560` (+ `src/` mirror). Confirmed `from __future__ import annotations` at line `3` and `from types import TracebackType` under `if TYPE_CHECKING:` at line `46`. Signature `(Optional[type[BaseException]], Optional[BaseException], Optional[TracebackType]) -> None` is Python 3.9-compatible and passes `mypy --no-native-parser`.
- `RUF012`: `mlog/decompiler/structurer.py:513` (`_INVERSE_JUMP_CONDS: ClassVar[Dict[str, str]]`) and `mlog/mlog_registry.py:747` (`Vars._tokens: ClassVar[Dict[str, BuiltinVarToken]]`) (+ `src/` mirrors). Verified `_VarsMeta` reads `getattr(cls, "_tokens", {})` only on the class.
- `RUF013`: `tests/test_decompiler_api_coverage.py:23` and `tests/test_decompiler_full_coverage.py:17` changed `expected_snippet: str = None` -> `Optional[str] = None`.

### 3.9 `EXE001` Executable Modes (3) — `PASS`
- `run_tests.py`, `tools/benchmark_compiler.py`, `tools/build_harness.py`: git mode `100644 => 100755` (`0o700` on Termux checkout, matching `compiler.py`), all begin with `#!/usr/bin/env python3`.

---

## 4. Verification Evidence Matrix

### 4.1 Freshly Executed Read-Only Checks (This B3R Session)

| Check | Result | Notes |
| --- | --- | --- |
| `ruff check . --statistics` | exit `1`, **`4,870`** errors | Exact match (`287` safe fixable, `4,230` unsafe, `4,517` total fixable) |
| `ruff check . --select BLE001,B023,PLW1510,TRY004,S110,B017,SIM115,PYI036,RUF012,EXE001,RUF013` | exit `0`, `All checks passed!` | All 11 B3 rules = `0` |
| `RUF100` in default rule set | **`0`** | Verified absent from `--statistics`; `--select RUF100` alone flags 83 non-enabled noqas (82 B3 + 1 pre-existing `tests/test_content_api.py:250`) |
| `ruff check . --select I001` | exit `0`, `All checks passed!` | — |
| `isort --check-only .` | exit `0`, `Skipped 12 files` | Exact match |
| `git diff --check` | exit `0` | Clean |
| Python 3.9 syntax (`ast.parse(..., feature_version=(3, 9))`) | **`182/182` passed** | `0` failures |
| Mirror parity (`mlog/` vs `src/`) | **PASS** | `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `mlog/__init__.py == src/mlog.py: True` |
| Public API invariants | **PASS** | Line 11: `'_cli_print = builtins.print'`, line 105: `'    _rt_print as print,'`, line 209: `'__all__ = sorted(list(MLOG_EXPORTS))'`, `len(mlog.__all__) = 150` |
| Generated stub SHA-256 (7 files) | **PASS (unchanged)** | `mlog.pyi`/`mlog/__init__.pyi`/`src/mlog.pyi`: `6840f6dd...af7e`; `mlog/mlog_registry.pyi`/`src/mlog_registry.pyi`: `97a8471b...ef33`; `mlog/content/__init__.pyi`/`src/content/__init__.pyi`: `46c8add4...bbf` |
| Hand-maintained stub SHA-256 (4 files) | **PASS (unchanged)** | `mlog/beta/__init__.pyi`/`src/beta/__init__.pyi`: `4a4c8a58...ff0a`; `mlog/decompiler/__init__.pyi`/`src/decompiler/__init__.pyi`: `b7ddea9f...ef46` |
| `AGENTS.md` / `../Mindustry` / staged diff | **PASS** | All empty / untouched |
| `mypy --no-native-parser --no-incremental --follow-imports=silent` (6 clean B3 mirrors) | exit `0`, **`Success: no issues found in 6 source files`** | `mlog/content_cache.py`, `mlog/content_dataflow.py`, `mlog/content_analyzer.py`, `mlog/mlog_registry.py`, `mlog/__init__.py`, `src/mlog.py` |
| Live `compile_py(...)` probe for B017 latent cases | **PASS (confirmed B3 claim)** | `message`/`cutscene` unknown tokens compile; `cutscene.pan(10)`/`cutscene.shake(5)` raise `CompileError` |
| B4 Ruff JSON breakdown | **`543`** across `32` rules, **`108`** files | `B5` (`UP006` + `UP035`) = `4,327`; `543 + 4,327 = 4,870` |

### 4.2 Evidence Carried Forward from B3 Report (Not Re-Run in B3R)
- Full safe test suite (excluding `tests/test_imports_and_stub.py` due AO6): `RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0` (exit `0`, `192.4s`, includes JVM tests under `../Mindustry`).
- Targeted batch test runs: `114 + 67 + 14 + 70 = 265` executions, all OK.
- `mypy --no-native-parser` on the remaining 16 B3-modified mirror files (`beta/__init__.py`, `comments.py`, `compiler.py`, `decompiler/dsl_symbols.py`, `decompiler/structurer.py`, `mindustry_validator.py` pairs): `856` pre-existing unrelated errors, `0` on B3-edited lines.

### 4.3 Intentionally Not Run
- `tests/test_imports_and_stub.py` (21 tests): excluded due to **AO6** (`python -m mlog.metadata` mutates all 7 live generated `.pyi` stubs in-place).

---

## 5. Proposed B4 Execution Plan (543 Diagnostics, 32 Rules, 108 Files)

> **Scope note:** Do **not** start B4 in this milestone. Note also that AO5 estimated `~65` files for B4; the exact fresh Ruff JSON scan shows **`108` distinct files** (`mlog`: 32, `src`: 32, `tests`: 41, `tools`: 2, `<root>`: 1).

**Global guardrails for B4:**
- Never run repo-wide `ruff check . --fix` or `--unsafe-fixes`.
- Always apply `mlog/` and `src/` mirror pairs in the same batch and verify byte-identity.
- Always run `mypy --no-native-parser --follow-imports=silent` on every batch touching `content_dataflow.py`, `content_validator.py`, `metadata.py`, `compiler.py`, or `.pyi` stubs.
- Keep `I001` = `0`, `isort --check-only .` = `0`, `RUF100` = `0`, Python 3.9 syntax clean, and generated stubs untouched.
- Optionally consider committing/checkpointing AO5+B1+B2+B3 **before** B4 (only if user approves) so B4 has a clean git diff.

### Group 1 — Low-Risk Safe Mechanical Fixes (No `mypy` Narrowing Risk, `~98` diagnostics)
| Rule | Count | Fixability | Files | Action & Risk |
| --- | ---: | --- | ---: | --- |
| `RUF010` | 20 | 20 safe | 10 (`mlog:5,src:5`) | Replace `str(x)`/`repr(x)` in f-strings with `!s`/`!r`. |
| `UP012` | 16 | 16 safe | 4 (`mlog:2,src:2`) | Drop redundant `utf-8` argument in `.encode()`. |
| `PIE790` | 14 | 14 safe | 6 (`mlog:3,src:3`) | Remove unnecessary `pass` / `...` placeholders. |
| `RET501` | 12 | 12 safe | 2 (`mlog:1,src:1`) | Simplify explicit `return None` at end of functions. |
| `B009` | 8 | 8 safe | 2 (`mlog:1,src:1`) | Replace `getattr(obj, "const")` with `obj.const` (verify dynamic/descriptor behavior). |
| `FURB188` | 7 | 7 safe | 7 (`<root>:1,mlog:3,src:3`) | Use `removeprefix`/`removesuffix` (Python 3.9+). |
| `PLR1730` | 6 | 6 safe | 4 (`mlog:2,src:2`) | Replace `if x < y: x = y` with `max`/`min`. |
| `FURB122` | 4 | 4 safe | 4 (`mlog:2,src:2`) | Use `f.writelines(...)`. |
| `PLR1711` | 4 | 4 safe | 2 (`mlog:1,src:1`) | Remove useless trailing `return`. |
| `RUF023` | 2 | 2 safe | 2 (`mlog/content_cache.py` pair) | Sort `_LazyStepTable.__slots__` (verify no positional tuple assumption). |
| `UP034` | 2 | 2 safe | 2 (`mlog:1,src:1`) | Remove extraneous parentheses. |
| `SIM117` (safe subset) | 2 | 2 safe | 2 (`tests/`) | Merge nested `with` statements (`10` no-fix remain in Group 4). |
| `PLR1716` | 1 | 1 safe | 1 (`tests/`) | Simplify chained boolean comparison. |
| **Subtotal** | **98** | **98 safe** | — | Validate with `ruff`, `I001`/`isort`, targeted unit tests, mirror parity. |

### Group 2 — Safe Annotations & Public-Export Ordering (`110` diagnostics)
| Rule | Count | Fixability | Files | Action & Risk |
| --- | ---: | --- | ---: | --- |
| `UP037` | 92 | 92 safe | 12 (`mlog:6,src:6`) | Remove quoted annotations (verify `from __future__ import annotations` and Python 3.9 runtime safety!). |
| `RUF022` | 18 | 16 safe, 2 unsafe | 18 (`mlog:9,src:9`, incl. 4 `.pyi`) | Sort `__all__` **manually** where section comments exist (AO2 proved `mlog/decompiler/__init__.py` misplaced `# Phase 2/3/4` comments and `mlog/content/__init__.py` broke indentation under autofix!). |
| **Subtotal** | **110** | — | — | Validate with `mypy --no-native-parser`, Python 3.9 `ast.parse`, public API tests (`test_milestone_u_compat`, `test_public_api_contracts`). |

### Group 3 — AO2-Sensitive `mypy` Guarded Rules & Hand-Maintained Stubs (`49` diagnostics)
| Rule | Count | Fixability | Files | Action & Risk |
| --- | ---: | --- | ---: | --- |
| `B010` | 4 | 4 safe | `mlog/content_dataflow.py:270`, `mlog/metadata.py:658` (+ `src/`) | **HIGH `mypy` risk (AO2 regression):** DO NOT autofix `content_dataflow.py:270` (`setattr(ContentInferenceRecord, "provenance", ...)`). Preserve with narrow `# noqa: B010` + rationale; inspect `metadata.py:658` individually. |
| `SIM114` | 39 | 39 safe | 15 (`mlog:7,src:7,tests:1`) | **HIGH `mypy` risk (AO2 regression):** Inspect every site. Specifically protect `content_dataflow.py:1625,1627,1637,2450,2465,3858,6874,7330` and `content_validator.py:868` (+ `src/`) where merging `and node.name` / `and stmt.value is not None` breaks `mypy` narrowing — use narrow `# noqa: SIM114` if `mypy` fails. |
| `PYI029` | 4 | 4 safe | `mlog/beta/__init__.pyi:25,52` (+ `src/`) | Remove redundant `def __repr__(self) -> str: ...` from hand-maintained stubs (verify `mypy` and stub consumers). |
| `PYI001` | 2 | 2 no-fix | `mlog/beta/__init__.pyi:3` (+ `src/`) | Rename `T = TypeVar("T")` -> `_T` (update all references in stub pair) or keep `# noqa: PYI001` if exported. |
| **Subtotal** | **49** | — | — | Validate with `mypy --no-native-parser` after each file pair; run `test_content_*`, `test_local_array`, `test_block_array`, `test_unified_array`. |

### Group 4 — Unsafe / Manual Refactoring Rules (`286` diagnostics)
| Rule | Count | Fixability | Files | Action & Risk |
| --- | ---: | --- | ---: | --- |
| `RUF059` | 102 | 102 unsafe | 31 (`mlog:4,src:4,tests:23`) | Prefix unused unpacked vars with `_` manually; never delete side-effecting calls. |
| `SIM102` | 86 | 17 unsafe, 69 no-fix | 26 (`mlog:12,src:12,tests:1,tools:1`) | Manually collapse only readability-neutral nested `if` blocks; watch short-circuit/type-narrowing order and skip deeply nested compiler/decompiler branches with `# noqa: SIM102` only if collapsing harms clarity. |
| `ISC004` | 27 | 27 unsafe | 4 (`tests/`) | Review implicit string concatenation inside collection literals (often intentional multi-line test data). |
| `RUF015` | 14 | 14 unsafe | 4 (`tests/`) | Review `[...][0]` -> `next(...)` (`StopIteration` vs `IndexError` difference!). |
| `C414` | 12 | 12 unsafe | 7 (`mlog:3,src:3,tests:1`) | Inspect double casts (`list(list(...))`, `sorted(set(...))`). |
| `SIM103` | 10 | 10 unsafe | 8 (`mlog:4,src:4`) | Return boolean condition directly (ensure `bool(...)` coercion preserved when non-bool operands exist). |
| `SIM117` (manual) | 10 | 10 no-fix | 5 (`tests/`) | Merge nested `with` statements cleanly. |
| `FLY002` | 7 | 7 unsafe | 2 (`tests/`) | Replace static `"".join(...)` with f-strings. |
| `PIE810` | 5 | 5 unsafe | 5 (`mlog:2,src:2,tools:1`) | Combine multiple `.startswith`/`.endswith` calls into tuple form. |
| `SIM211` | 4 | 4 unsafe | 2 (`mlog:1,src:1`) | Replace `False if cond else True` with `not cond` (verify bool type). |
| `RUF046` | 3 | 3 unsafe | 3 (`mlog:1,src:1,tests:1`) | Verify `int(...)` is truly redundant before removing (AO2 flagged `test_loop_jvm_differential.py`). |
| `SIM113` | 2 | 2 no-fix | 2 (`mlog:1,src:1`) | Replace manual index counter with `enumerate(...)`. |
| `SIM401` | 2 | 2 unsafe | 2 (`mlog:1,src:1`) | Replace `if/else` with `dict.get(...)` (verify key absence vs falsy value). |
| `SIM210` | 2 | 2 unsafe | 2 (`mlog:1,src:1`) | Replace `True if cond else False` with `bool(cond)`. |
| **Subtotal** | **286** | — | — | Run full safe test suite (`2,192` excl. AO6), `mypy --no-native-parser`, mirror parity, and stub hash check at end of B4. |

**Exact reconciliation:** `98 + 110 + 49 + 286 = 543` (`+ 4,327 B5 = 4,870 total`).

### Suggested Dependency Order for B4
1. **Group 1** (lowest risk, clears 98 safe rules quickly).
2. **Group 2** (`UP037` before `RUF022`; check Python 3.9 runtime safety and `__all__` comments).
3. **Group 3** (`B010` + `SIM114` guarded by `mypy --no-native-parser`, then hand-maintained `.pyi` stubs).
4. **Group 4** (`RUF059` tests -> mirrors, then small `SIM*`/`C414`/`RUF*` batches, then `SIM102` last).
5. Verify full safe suite (`2,192` excl. AO6) + `mypy` + Ruff stats (`4,327` remaining = B5 only).
6. Keep **B5** (`UP006`: `4,023` + `UP035`: `304`), **AO6** (`tests/test_imports_and_stub.py:520-530` live stub mutation), optional **B6** (generator cleanup in `metadata.py`), and CI wiring separate.

---

## 6. Deferred Items / Open Follow-Ups

- **AO6 live stub mutation:** `tests/test_imports_and_stub.py:520-530` still mutates all 7 live generated `.pyi` stubs when executed.
- **Latent B017 test/compiler discrepancy:** `tests/test_tier4_messaging_and_cutscene.py:255,260` (`message('invalid_type', 3)`, `cutscene('nonexistent_action')`) — decide separately whether to add enum validation in the compiler or update the test assertions.
- **B3 report §4.7 citation inaccuracy:** cites `tests/test_block_array.py` instead of `tests/test_unified_array.py:140-151` for `Array(True)`/`Array(False)` `ValueError` tests (noted in handoff; B3 report left unmodified per review boundaries).
- **Pre-existing broad-fallback cleanup (optional):** `mlog/content_cache.py:1795` (`child.unlink()` under `except Exception:`) and `mlog/content_analyzer.py:1502,1523,1661,1682` (`reason="parse_error"` label on non-parse exceptions).
- **Termux `mypy 2.4.1` native parser:** always pass `--no-native-parser` on this host until `ast_serialize.abi3.so` is fixed.
