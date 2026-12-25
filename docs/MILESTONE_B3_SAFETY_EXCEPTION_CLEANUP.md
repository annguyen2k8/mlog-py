# Milestone B3 — Safety & Exception Handling Cleanup

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (run with `--no-native-parser` due Termux `ast_serialize.abi3.so` `dlopen` issue)
- **Scope**: Resolve all **11 B3 Ruff rules** (`BLE001`, `B023`, `PLW1510`, `TRY004`, `S110`, `B017`, `SIM115`, `PYI036`, `RUF012`, `EXE001`, `RUF013`) manually in small, rule-oriented batches without blanket `--fix`, `--unsafe-fixes`, or semantic regressions.
- **Outcome**: **All 273 B3 diagnostics eliminated (`273 -> 0`)** — `191` resolved via code/mode/signature fixes (no `# noqa`) and `82` preserved with narrow, justified inline `# noqa` comments where runtime semantics, error contracts, OS lock lifetimes, or latent test/compiler behavior required preservation. Total Ruff errors dropped **`5,143 -> 4,870` (`-273` exact, zero collateral regressions, `RUF100 = 0`)**. `I001` remains `0` and `isort --check-only .` remains exit `0`.

---

## 1. Baseline Reconciliation (Post-B2 State)

Before any edit, repository state matched [`MILESTONE_B2_SAFE_CLEANUP.md`](MILESTONE_B2_SAFE_CLEANUP.md):

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main`.
- Pre-existing uncommitted AO5 + B1 + B2 working-tree changes preserved intact.
- `ruff check . --statistics` -> exit `1`, **`5,143`** errors (`287` fixable, `4,232` unsafe fixes).
- `ruff check . --select I001` -> exit `0`, `All checks passed!`.
- `isort --check-only .` -> exit `0`, `Skipped 12 files`.
- All 7 generated `.pyi` stub SHA-256 hashes matched AO5/B1/B2.
- `git -C ../Mindustry status --short` -> empty.
- B3 rule baseline matched prompt and AO5 roadmap exactly (`273` diagnostics across 11 rules).

---

## 2. Before / After Diagnostics

### 2.1 B3 Rules & Overall Metrics

| Rule / Metric | B2 Final (Before) | B3 Final (After) | Delta | Resolution Mode |
| --- | ---: | ---: | ---: | --- |
| `BLE001` (`blind-except`) | `85` | **`0`** | **`-85`** | `49` narrowed to concrete exceptions, `36` inline `# noqa: BLE001` |
| `B023` (`function-uses-loop-variable`) | `45` | **`0`** | **`-45`** | `45` default-argument capture bindings (`0` `# noqa`) |
| `PLW1510` (`subprocess-run-without-check`) | `40` | **`0`** | **`-40`** | `40` explicit `check=False` (`0` `# noqa`) |
| `TRY004` (`type-check-without-type-error`) | `36` | **`0`** | **`-36`** | `36` inline `# noqa: TRY004` (preserve `ValueError` contract) |
| `S110` (`try-except-pass`) | `29` | **`0`** | **`-29`** | `29` eliminated by narrowing `except Exception:` (`0` `# noqa`) |
| `B017` (`assert-raises-exception`) | `15` | **`0`** | **`-15`** | `13` tightened to `CompileError`, `2` inline `# noqa: B017` (see §4) |
| `SIM115` (`open-file-with-context-handler`) | `8` | **`0`** | **`-8`** | `8` inline `# noqa: SIM115` (OS lock fd lifetime) |
| `PYI036` (`bad-exit-annotation`) | `6` | **`0`** | **`-6`** | `6` annotated with `Optional[type[BaseException]]`, `Optional[BaseException]`, `Optional[TracebackType]` |
| `RUF012` (`mutable-class-default`) | `4` | **`0`** | **`-4`** | `4` annotated with `ClassVar[Dict[...]]` |
| `EXE001` (`shebang-not-executable`) | `3` | **`0`** | **`-3`** | `3` `chmod +x` (`100644 -> 100755`, matching `compiler.py`) |
| `RUF013` (`implicit-optional`) | `2` | **`0`** | **`-2`** | `2` annotated `Optional[str] = None` |
| **Subtotal (11 B3 rules)** | **`273`** | **`0`** | **`-273`** | **`191` code/mode fixes + `82` justified inline `# noqa`** |
| `RUF100` (`unused-noqa`) | `0` | **`0`** | `0` | Removed `33` redundant `# noqa: S110` / shifted `TRY004` comments |
| **`ruff check . --statistics` total** | **`5,143`** | **`4,870`** | **`-273`** | **Exact match (`5,143 - 273 = 4,870`)** |
| Ruff safe fixable (`--fix`) | `287` | **`287`** | `0` | — |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,232` | **`4,230`** | `-2` | `RUF013` removed 2 unsafe fixes |
| Ruff `I001` | `0` | **`0`** | `0` | `All checks passed!` |
| `isort --check-only .` | exit `0` (`12` skipped) | **exit `0` (`12` skipped)** | `0` | — |
| `git diff --check` | clean | **clean (exit `0`)** | `0` | — |

Exact reconciliation: `191 + 82 = 273`. Zero new `UP006`, `UP035`, or `RUF100` diagnostics introduced.

---

## 3. Incremental Batches and Verification

| Batch | Rules / Scope | Resolved | Targeted Verification |
| --- | --- | ---: | --- |
| 1 | `EXE001` (`3`), `RUF013` (`2`), `RUF012` (`4`), `PYI036` (`6`) | `15` | `ruff` rules `0`, `I001`/`isort` `0`, `114/114 OK` (`test_decompiler_api_coverage`, `test_decompiler_full_coverage`, `test_registry`, `test_content_cache`) |
| 2 | `SIM115` (`8`) + refine `PYI036` `Type` -> `type` (avoid new `UP006`/`UP035`) | `8` | `ruff` rules `0`, `I001`/`isort` `0` |
| 3 | `B017` (`15`) across 3 test files | `15` | `ruff` rules `0`, `I001`/`isort` `0`, `67/67 OK` (`test_tier4_audio_markers_and_final`, `test_tier4_messaging_and_cutscene`, `test_unit_namespace`) |
| 4 | `B023` (`45`) in `content_dataflow.py` mirror pair + 2 tests | `45` | `ruff` rules `0`, `I001`/`isort` `0`, `14/14 OK` (`test_property_and_cache_verification`, `test_content_dataflow`) |
| 5 | `PLW1510` (`40`) in `mindustry_validator.py` mirror pair, `tools/build_harness.py`, 12 test files | `40` | `ruff` rules `0`, `I001`/`isort` `0`, `70/70 OK` (`test_cli_functions`, `test_comment_to_print`, `test_milestone_u_compat`, `test_phase1f`, `test_public_api_contracts`) |
| 6 | `TRY004` (`36`) in `beta/__init__.py` & `content_cache.py` mirror pairs | `36` | Preserved `ValueError` API & cache corruption contracts |
| 7 | `BLE001` (`85`) & `S110` (`29`) across 9 mirror pairs + `tools/benchmark_compiler.py` | `114` | Removed `33` redundant `# noqa: S110` / shifted `TRY004` directives; full validation below |

---

## 4. Files Changed and Rationale

### 4.1 Executable Scripts (`EXE001`: 3)
- `run_tests.py`, `tools/benchmark_compiler.py`, `tools/build_harness.py`: changed git file mode `100644 -> 100755` (`chmod +x`), matching `compiler.py` (`100755`) and preserving their `#!/usr/bin/env python3` shebangs.

### 4.2 Typing & Class Defaults (`RUF013`: 2, `RUF012`: 4, `PYI036`: 6)
- `tests/test_decompiler_api_coverage.py`, `tests/test_decompiler_full_coverage.py`: added `from typing import Optional` and changed `expected_snippet: str = None` -> `Optional[str] = None` (Python 3.9 compatible).
- `mlog/decompiler/structurer.py`, `src/decompiler/structurer.py`: annotated `_INVERSE_JUMP_CONDS: ClassVar[Dict[str, str]]` (read-only mapping).
- `mlog/mlog_registry.py`, `src/mlog_registry.py`: annotated `Vars._tokens: ClassVar[Dict[str, BuiltinVarToken]]` (namespace class registry mutated only on the class via metaclass, never per-instance).
- `mlog/content_cache.py`, `src/content_cache.py`: annotated `__exit__` as `(Optional[type[BaseException]], Optional[BaseException], Optional[TracebackType]) -> None` with `from types import TracebackType` under `if TYPE_CHECKING:` (file already uses `from __future__ import annotations`, so Python 3.9 compatible and avoids introducing `UP006`/`UP035`).

### 4.3 OS Lock File Descriptor Lifetime (`SIM115`: 8)
- `mlog/content_cache.py`, `src/content_cache.py` (`_acquire_os_lock`, 4 `open()` sites each): annotated `# noqa: SIM115 - OS lock fd must stay open until _release_os_lock`. Wrapping these calls in `with` would immediately close the file descriptor and drop the `fcntl.flock` / `msvcrt.locking` OS lock before returning.

### 4.4 Test Exception Assertions (`B017`: 15) & Latent Finding
- `tests/test_unit_namespace.py` (4 sites): tightened `self.assertRaises(Exception)` -> `CompileError` (already imported, already calls `compile_py(...)`).
- `tests/test_tier4_audio_markers_and_final.py` (7 sites): tightened `marker.texture(0)` to `CompileError`; also discovered the 6 `Compiler().compile("...")` calls raised `AttributeError: 'str' object has no attribute 'body'` because `Compiler.compile` expects `ast.Module`, not `str`! Switched those 6 invalid-arg-count tests to `compile_py("...")` and verified all 6 genuinely raise `CompileError`. Removed now-unused `Compiler` import/local variable.
- `tests/test_tier4_messaging_and_cutscene.py` (4 sites):
  - `cutscene.pan(10)` and `cutscene.shake(5)`: switched from buggy `c.compile(str)` to `compile_py(str)` + `self.assertRaises(CompileError)`.
  - **Latent finding documented (NOT altered):** `message('invalid_type', 3)` and `cutscene('nonexistent_action')` previously passed `with self.assertRaises(Exception):` only because `Compiler().compile(str)` raised `AttributeError`. Under `compile_py(...)`, both actually **compile** (`message invalid_type 3 @wait\n` and `cutscene nonexistent_action 0 0 0 0\n`) because the compiler forwards raw tokens without enum validation. To avoid changing compiler behavior or weakening/faking those tests during B3, both remain preserved with `# noqa: B017` and inline explanatory comments for separate triage.

### 4.5 Closure Loop Captures (`B023`: 45)
- `mlog/content_dataflow.py`, `src/content_dataflow.py` (20 sites each): `_eval_scope_ops` is defined inside `for mid, info in modules_by_id.items():` and called immediately (and recursively) within the same iteration. Added keyword-only default capture arguments `*, mid: str = mid, info: _ModuleStaticInfo = info, mod_sdata3: _LocalModuleStaticData = mod_sdata3` to bind the iteration values explicitly without altering call sites or runtime behavior.
- `tests/test_content_cache.py` (3 sites): bound `dp_recs=dp_recs, lock=lock, results=results` on `_read_deep` (threads are joined before leaving iteration).
- `tests/test_property_and_cache_verification.py` (2 sites): bound `cdir=cdir, backend=backend` on `_read_worker` (`ThreadPoolExecutor` finishes inside iteration).

### 4.6 Subprocess Return-Code Handling (`PLW1510`: 40)
- Audited all 40 `subprocess.run(...)` calls across `mlog/mindustry_validator.py` (3), `src/mindustry_validator.py` (3), `tools/build_harness.py` (1), and 12 test files (`33`: `test_cli_functions.py`, `test_comment_to_print.py`, `test_content_api.py`, `test_content_cache.py`, `test_content_dataflow.py`, `test_content_explain.py`, `test_content_validator.py`, `test_imports_and_stub.py`, `test_milestone_u_compat.py`, `test_packaging_and_wheel.py`, `test_phase1f.py`, `test_public_api_contracts.py`). Every single site explicitly checks `.returncode` immediately afterward, so added `check=False` to preserve exact existing error-reporting and assertion semantics without introducing `check=True`.

### 4.7 Exception Contracts (`TRY004`: 36)
- `mlog/beta/__init__.py`, `src/beta/__init__.py` (1 site each): `if isinstance(first_arg, bool): raise ValueError(...)` kept with `# noqa: TRY004` to match `Array` size-validation `ValueError` API contract (`tests/test_local_array.py`, `tests/test_block_array.py` assert `ValueError`).
- `mlog/content_cache.py`, `src/content_cache.py` (17 sites each): cache deserialization validators raise `ValueError` on malformed JSON/SQLite payload types. Preserved with `# noqa: TRY004` because `ValueError` is the cache corruption validation contract caught upstream.

### 4.8 Blind Exceptions & `try-except-pass` (`BLE001`: 85, `S110`: 29)
- **Narrowed cleanly (49 `BLE001` + all 29 `S110` eliminated without `# noqa`):**
  - `mlog/__init__.py`, `src/mlog.py`: `_get_version()` -> `(OSError, UnicodeDecodeError)`; `_read_interactive_line()` -> `(OSError, ValueError)` for `/dev/tty` fallback and `(OSError, ValueError, AttributeError)` for `sys.stdin.readline()`.
  - `mlog/comments.py`, `src/comments.py`: `tokenize.generate_tokens` -> `(tokenize.TokenError, IndentationError)`.
  - `mlog/compiler.py`, `src/compiler.py`: constant-folding `v1 ** v2` -> `(OverflowError, ZeroDivisionError, ValueError)`.
  - `mlog/decompiler/dsl_symbols.py`, `src/decompiler/dsl_symbols.py`: `ast.parse(code)` -> `(SyntaxError, ValueError, RecursionError)`.
  - `tools/benchmark_compiler.py`: `git rev-parse` -> `(OSError, subprocess.SubprocessError)`.
  - `mlog/content_analyzer.py`, `src/content_analyzer.py`: `ast.parse` -> `(SyntaxError, ValueError, RecursionError)`.
  - `mlog/content_cache.py`, `src/content_cache.py`: 3 `json.loads(...)` sites each -> `(ValueError, RecursionError)`.
  - `mlog/mindustry_validator.py`, `src/mindustry_validator.py`: 6 `base64.b64decode(...).decode("utf-8")` sites each -> `ValueError` (covers `binascii.Error` and `UnicodeDecodeError` in Python 3.9+); daemon `poll`/`kill` -> `OSError`; `terminate`/`wait` -> `(OSError, subprocess.SubprocessError)`; `stdin.write`/`flush`/`stream.close` -> `(OSError, ValueError)`; reader thread `os.read` -> `OSError`.
- **Preserved with narrow inline `# noqa: BLE001` + rationale (36 `BLE001`):**
  - `mlog/decompiler/structurer.py`, `src/decompiler/structurer.py` (2): zero-guessing decompiler fallback boundary returning `UnstructuredNode`.
  - `mlog/content_analyzer.py`, `src/content_analyzer.py` (8): per-file analysis isolation recording `SkippedFile(..., reason="parse_error", ...)`.
  - `mlog/content_cache.py`, `src/content_cache.py` (12): corrupt index rebuild, unreadable entry cleanup, corrupt SQLite row/snapshot fallback (after `sqlite3.DatabaseError`), and corrupt payload deserialization incrementing `_corrupt_ignored`.
  - `mlog/mindustry_validator.py`, `src/mindustry_validator.py` (14): daemon startup handshake and RPC calls falling back to one-shot subprocess; one-shot `subprocess.run` fallback preserving `"Subprocess error: {e}"` return contract (after `subprocess.TimeoutExpired`).

---

## 5. Final Validation Evidence

- **Ruff B3 check:** `ruff check . --select BLE001,B023,PLW1510,TRY004,S110,B017,SIM115,PYI036,RUF012,EXE001,RUF013` -> exit `0`, **`All checks passed!`**.
- **Ruff statistics:** `ruff check . --statistics` -> exit `1`, **`4,870`** errors (`287` fixable, `4,230` unsafe fixes). All 11 B3 rules and `RUF100` absent (`0`).
- **Ruff `I001`:** `ruff check . --select I001` -> exit `0`, **`All checks passed!`**.
- **`isort`:** `isort --check-only .` -> exit `0`, **`Skipped 12 files`**.
- **Whitespace:** `git diff --check` -> exit `0` (clean).
- **Full safe test suite** (all `tests/test_*.py` excluding only `tests/test_imports_and_stub.py` due AO6 live stub mutation): **`RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0`** (exit `0`, `192.4s`, includes JVM tests under `../Mindustry`).
- **`tests/test_imports_and_stub.py` (21 tests):** intentionally **NOT RUN** due AO6 hazard (`python -m mlog.metadata` rewrites all 7 live generated `.pyi` stubs in-place).
- **Python 3.9 syntax:** `ast.parse(..., feature_version=(3, 9))` on all `182` modified `.py` files -> **`0` failures**.
- **Mirror parity:** `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `entry_eq=True`.
- **Public API invariants:** `line11='_cli_print = builtins.print'`, `_rt_print as print` line `105`, `__all__ =` line `209`, `len(mlog.__all__) = 150`.
- **Generated stubs untouched (SHA-256 unchanged from AO5/B1/B2):**
  - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
  - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
  - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
- **`mypy 2.4.1` check:**
  - Default `mypy mlog/content_cache.py`: fails with Termux native-parser `ImportError: dlopen failed: cannot locate symbol "PyExc_TypeError"` in `ast_serialize.abi3.so` (`mypy.nativeparse`). This is a host packaging/runtime failure, not a type-check error.
  - `mypy --no-native-parser --follow-imports=silent` on all `22` B3-modified mirror files: **`0` errors** in `content_cache.py`, `content_dataflow.py`, `content_analyzer.py`, `mlog_registry.py`, `mlog/__init__.py`, and `src/mlog.py` (both mirrors). Pre-existing unrelated errors remain in `beta/__init__.py` (`3` each), `comments.py` (`1` each), `compiler.py` (`374` each), `decompiler/dsl_symbols.py` (`7` each), `decompiler/structurer.py` (`24` each), and `mindustry_validator.py` (`19` each) — total `856` errors across `12` files, **`0` hits on B3-edited lines**.
- **Forbidden paths:** `AGENTS.md` untouched (`git status --short AGENTS.md` empty), all 7 generated `.pyi` stubs untouched, `../Mindustry` clean (`git -C ../Mindustry status --short` empty). No staging, commit, push, tag, release, or upload.

---

## 6. Remaining Diagnostics Roadmap (`4,870` total, 34 rules)

- **B4 — Selective mechanical style & hand-maintained `.pyi` stubs (32 rules, `543` diagnostics):**
  `RUF059` (`102`), `UP037` (`92`), `SIM102` (`86`), `SIM114` (`39`), `ISC004` (`27`), `RUF010` (`20`), `RUF022` (`18`), `UP012` (`16`), `RUF015` (`14`), `PIE790` (`14`), `SIM117` (`12`), `C414` (`12`), `RET501` (`12`), `SIM103` (`10`), `B009` (`8`), `FURB188` (`7`), `FLY002` (`7`), `PLR1730` (`6`), `PIE810` (`5`), `FURB122` (`4`), `SIM211` (`4`), `B010` (`4`), `PYI029` (`4`), `PLR1711` (`4`), `RUF046` (`3`), `SIM113` (`2`), `UP034` (`2`), `SIM401` (`2`), `SIM210` (`2`), `PYI001` (`2`), `RUF023` (`2`), `PLR1716` (`1`).
- **B5 — Python 3.9-compatible PEP 585 / deprecated imports (2 rules, `4,327` diagnostics):**
  `UP006` (`4,023`), `UP035` (`304`).

Exact reconciliation: `543 + 4,327 = 4,870`.

---

## 7. Git State & Unresolved Limitations

- Branch `main`, `HEAD` unchanged at `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (uncommitted working tree accumulates AO5 + B1 + B2 + B3; nothing staged, committed, pushed, tagged, released, or uploaded).
- **AO6 live stub mutation:** `tests/test_imports_and_stub.py:520-530` still mutates all 7 live generated `.pyi` stubs; excluded from full test run until isolated.
- **Latent test/compiler discrepancy:** `tests/test_tier4_messaging_and_cutscene.py` lines 255 & 260 still call `Compiler().compile(str)` (`AttributeError`), because `compile_py` forwards unknown `message`/`cutscene` tokens without enum validation. Track separately if enum validation or updated test intent is desired.
- **Termux `mypy` native parser:** default `mypy 2.4.1` crashes on `ast_serialize.abi3.so`; use `--no-native-parser`.
- **CI wiring deferred:** `ruff check .` still exits `1` (`4,870` B4/B5 errors) by design.
