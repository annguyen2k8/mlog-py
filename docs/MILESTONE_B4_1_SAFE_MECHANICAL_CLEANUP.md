# Milestone B4.1 — Safe Mechanical Ruff Cleanup (Group 1)

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (run with `--no-native-parser` due Termux `ast_serialize.abi3.so` `dlopen` issue)
- **Scope**: Milestone **B4 Group 1 only** (`98` expected diagnostics across 13 rules, including only the 2 safe `SIM117` cases classified in [`MILESTONE_B3R_INDEPENDENT_REVIEW.md`](MILESTONE_B3R_INDEPENDENT_REVIEW.md) §5). Group 2, Group 3, Group 4 (including the 10 manual `SIM117` cases), and B5 were **not** touched.
- **Outcome**: **`97 / 98` Group 1 diagnostics fixed** across **`33` files** (`mlog/`: 15, `src/`: 15, `<root>`: 1, `tests/`: 2) in 4 manual, rule-oriented batches (zero blanket autofixes). **`1` diagnostic (`PLR1716`) was intentionally stopped** because `mlog.compile_py` explicitly rejects chained comparisons (`CompileError: chained comparisons are not supported`). Fixing `PLR1730` in `content_dataflow.py` also eliminated **`2` collateral `SIM102`** diagnostics (`86 -> 84`). Total Ruff errors dropped **`4,870 -> 4,771` (`-99` exact)**.

---

## 1. Baseline Reconciliation (Post-B3R State)

Before editing, fresh checks confirmed the exact B3/B3R baseline:

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main` (uncommitted working tree accumulates AO5 + B1 + B2 + B3; zero staged changes).
- `ruff check . --statistics` -> exit `1`, **`4,870`** errors (`287` safe fixable, `4,230` unsafe fixes).
- `ruff check . --select I001` -> exit `0`, `All checks passed!`.
- `isort --check-only .` -> exit `0`, `Skipped 12 files`.
- All 7 generated `.pyi` stub SHA-256 hashes matched AO5/B1/B2/B3.
- `git -C ../Mindustry status --short` -> empty; `AGENTS.md` untouched.
- Exact Group 1 recount across the 13 listed rules: **`108`** total (`98` fixable matching B3R Group 1 + `10` manual `SIM117` reserved for Group 4) across **`37`** distinct files. **No count discrepancy** from B3R §5.

---

## 2. Before / After Diagnostics

### 2.1 Group 1 Rules & Collateral Impact

| Rule | Baseline (Before) | After B4.1 | Delta | Resolution Notes |
| --- | ---: | ---: | ---: | --- |
| `RUF010` (`explicit-f-string-type-conversion`) | `20` | **`0`** | **`-20`** | Replaced `repr(x)`/`str(x)` with `!r`/`!s` (Py3.9-compatible). |
| `UP012` (`unnecessary-encode-utf8`) | `16` | **`0`** | **`-16`** | Dropped redundant `"utf-8"` in `.encode()` calls. |
| `PIE790` (`unnecessary-placeholder`) | `14` | **`0`** | **`-14`** | Removed redundant `pass` under docstrings. |
| `RET501` (`unnecessary-return-none`) | `12` | **`0`** | **`-12`** | Changed early `return None` to `return`; removed trailing `return None` in `-> None` helpers (`metadata.py` pair). |
| `B009` (`get-attr-with-constant`) | `8` | **`0`** | **`-8`** | Replaced 2-arg `getattr(obj, "const")` with `obj.const` (`metadata.py` pair). |
| `FURB188` (`slice-to-remove-prefix-or-suffix`) | `7` | **`0`** | **`-7`** | Used `str.removeprefix` / `str.removesuffix` (Python >=3.9). |
| `PLR1730` (`if-stmt-min-max`) | `6` | **`0`** | **`-6`** | Replaced `if x < y: x = y` / `if y < x: x = y` with `min`/`max` on `int` values. |
| `FURB122` (`for-loop-writes`) | `4` | **`0`** | **`-4`** | Replaced `for ...: f.write(...)` with `f.writelines(...)`. |
| `PLR1711` (`useless-return`) | `4` | **`0`** | **`-4`** | Resolved together with trailing `RET501` deletions at `metadata.py:635,663` (+ `src/`). |
| `RUF023` (`unsorted-dunder-slots`) | `2` | **`0`** | **`-2`** | Sorted `_LazyStepTable.__slots__` (no positional assumption or section comments). |
| `UP034` (`extraneous-parentheses`) | `2` | **`0`** | **`-2`** | Dropped redundant outer parens inside `if (...)` in `compiler.py:1497` (+ `src/`). |
| `SIM117` (safe subset only) | `2` | **`0`** | **`-2`** | Merged nested `with self.subTest(...): with self.assertRaises(CompileError):` in `test_content_dsl_integration.py:134` & `test_imports_and_stub.py:143`. |
| `PLR1716` (`boolean-chained-comparison`) | `1` | **`1`** | **`0`** | **Stopped intentionally** — see §4.1. |
| **Subtotal (Group 1 target)** | **`98`** | **`1`** | **`-97`** | **`97` fixed, `1` stopped** |
| `SIM117` (manual, Group 4 — untouched) | `10` | `10` | `0` | Out of scope for B4.1. |
| `SIM102` (collateral, Group 4) | `86` | **`84`** | **`-2`** | Eliminated by `PLR1730` replacement on `elif w in on_stack:` in `content_dataflow.py:1918` (+ `src/`). |
| **`ruff check . --statistics` total** | **`4,870`** | **`4,771`** | **`-99`** | **Exact (`4,870 - 97 - 2 = 4,771`)** |
| Ruff safe fixable (`--fix`) | `287` | **`190`** | **`-97`** | Exact (`287 - 97 = 190`). |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,230` | **`4,228`** | **`-2`** | Exact (`4,230 - 2` `SIM102`). |
| Ruff `I001` | `0` | **`0`** | `0` | `All checks passed!` |
| `isort --check-only .` | exit `0` (`12` skipped) | **exit `0` (`12` skipped)** | `0` | — |
| `git diff --check` | clean | **clean (exit `0`)** | `0` | — |

---

## 3. Incremental Batches & Targeted Verification

| Batch | Rules | Fixed | Targeted Verification (Newly Executed) |
| --- | --- | ---: | --- |
| 1 | `RUF010` (`20`), `UP012` (`16`), `PIE790` (`14`) | `50` | `ruff` rules `0`, `I001`/`isort` `0`, `111/111 OK` (`35.309s`: `test_comment_features`, `test_comment_to_print`, `test_source_mapping`, `test_decompiler_full_coverage`, `test_content_validator`, `test_content_cache`) |
| 2 | `RET501` (`12`), `PLR1711` (`4`), `B009` (`8`) | `24` | Verified together with Batch 3 below |
| 3 | `FURB188` (`7`), `FURB122` (`4`), `PLR1730` (`6`) | `17` (+`2` collateral `SIM102`) | `ruff` Batch 2+3 rules `0`, `I001`/`isort` `0`, `100/100 OK` (`38.940s`: `test_print_buffer_semantics`, `test_registry`, `test_content_dataflow`, `test_milestone_u_compat`, `test_public_api_contracts`) + temp-dir smoke test of `generate_registry_data_file` & `generate_content_data_file` |
| 4 | `RUF023` (`2`), `UP034` (`2`), `SIM117` safe subset (`2`); stopped `PLR1716` (`1`) | `6` | `ruff` Group 1 check shows only `10` manual `SIM117` + `1` stopped `PLR1716`; full validation below |

*(Note: `RET501` and `PLR1711` overlap on `mlog/metadata.py:635,663` and `src/metadata.py:635,663`, so deleting those 4 lines cleared 8 diagnostics.)*

---

## 4. Key Safety Decisions & Files Changed

### 4.1 Stopped Diagnostic — `PLR1716` (`1`)
- **Location:** `tests/corpus/control_flow/short_circuit_ladder.py:6`
- **Original:** `if (a < b and b < c) or (c < d and d == 4):`
- **Ruff suggestion:** `if (a < b < c) or (c < d and d == 4):`
- **Why stopped:** Fresh live probe confirmed `mlog.compile_py(...)` **explicitly rejects chained comparisons**:
  `CompileError: <stdin>:6:5: chained comparisons are not supported`
- **Action taken:** Left `tests/corpus/control_flow/short_circuit_ladder.py` completely untouched (no `# noqa` added, preserving the clean DSL corpus fixture). Tracked for future per-file ignore decision or compiler work.

### 4.2 Exact Files Modified in B4.1 (`33` total)
- **`mlog/` (`15`):** `comments.py`, `compiler.py`, `content_cache.py`, `content_dataflow.py`, `decompiler/errors.py`, `decompiler/expression.py`, `decompiler/function_analyzer.py`, `decompiler/sourcemap.py`, `decompiler/structured_ir.py`, `decompiler/structurer.py`, `extract_content.py`, `extract_registry.py`, `metadata.py`, `mindustry_validator.py`, `mlog_registry.py`
- **`src/` (`15`):** exact byte-identical mirrors of the 15 `mlog/` files above
- **`<root>` (`1`):** `run_tests.py`
- **`tests/` (`2`):** `test_content_dsl_integration.py`, `test_imports_and_stub.py`

### 4.3 Intentionally Untouched Group 1-Adjacent Files (`4`)
- `tests/corpus/control_flow/short_circuit_ladder.py` (`1` stopped `PLR1716`)
- `tests/test_content_cache.py` (`2` manual `SIM117`, Group 4)
- `tests/test_harness_classpath.py` (`7` manual `SIM117`, Group 4)
- `tests/test_milestone_k_intrinsics.py` (`1` manual `SIM117`, Group 4)

### 4.4 Equivalence Notes
- **`RUF010`:** `{data["source_version"]!r}` inside single-quoted f-strings is valid in Python 3.9–3.11 (different quote chars inside `{}`). `{x!r}`/`{x!s}` call `repr`/`str` directly and are immune to local shadowing.
- **`PLR1730`:** Both `lowlink[v]`/`indices[w]` (Tarjan SCC in `content_dataflow.py`) and `cand.end_address`/`ret_addr` (`FunctionCandidate` dataclass in `function_analyzer.py`) are plain `int` fields with no property setter or custom `__lt__`, so `min`/`max` are semantically identical.
- **`FURB188`:** `str.removeprefix`/`str.removesuffix` exist since Python 3.9 (`requires-python = ">=3.9"`). All 4 call sites operate on `str`.
- **`FURB122`:** `f.writelines(gen)` writes each chunk lazily in exact order, matching `for ...: f.write(...)`. Verified via temp-dir smoke test producing valid Python 3.9 AST.
- **`B009`:** `value.emojiChar`, `message.printable`, `message.print` are guarded by `hasattr(...)`; `entry.name` replaces 2-arg `getattr(entry, "name")`. Identical attribute lookup and `AttributeError` behavior.
- **`RUF023`:** `_LazyStepTable.__slots__` has no section comments and no positional tuple indexing anywhere in the codebase; sorted cleanly in both mirrors.
- **`UP034`:** Dropped only the redundant extra pair of outer parentheses inside `if (...):` in `compiler.py:1497` (+ `src/`). Inner precedence `(vt is int or (vt is float and not (math.isnan(val) or math.isinf(val))))` is unchanged.
- **`SIM117`:** Only the 2 safe `subTest` + `assertRaises` cases were merged; the 10 manual `SIM117` cases were untouched.

---

## 5. Validation Results

### 5.1 Newly Executed Checks (This B4.1 Session)
- `ruff check . --select RUF010,UP012,PIE790,RET501,B009,FURB188,PLR1730,FURB122,PLR1711,RUF023,UP034,SIM117,PLR1716 --statistics` -> `10` manual `SIM117` + `1` stopped `PLR1716` (`11` total; all other Group 1 rules = **`0`**).
- `ruff check . --statistics` -> exit `1`, **`4,771`** errors (`190` safe fixable, `4,228` unsafe fixes).
- `ruff check . --select I001` -> exit `0`, **`All checks passed!`**.
- `isort --check-only .` -> exit `0`, **`Skipped 12 files`**.
- `git diff --check` -> exit `0` (clean).
- Python 3.9 syntax (`ast.parse(..., feature_version=(3, 9))`) on all `185` modified `.py` files -> **`0` failures**.
- Mirror parity -> `only_mlog=['__init__.pyi', '__main__.py', 'py.typed']`, `only_src=['mlog.pyi']`, `shared=50`, `identical=48`, `diffs=['__init__.py', 'mlog.py']`, `ENTRY_EQ: True`.
- Public API invariants -> line 11 `'_cli_print = builtins.print'`, `_rt_print as print` line `105`, `__all__ =` line `209`, `len(mlog.__all__) = 150`.
- Generated stub SHA-256 (7 files) -> **`7/7` unchanged**:
  - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
  - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
  - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
- Extractor generator smoke test (`generate_registry_data_file`, `generate_content_data_file` into `tempfile.TemporaryDirectory`) -> **`EXTRACT_GENERATORS_SMOKE_OK`** (valid Py3.9 AST, exact formatting).
- Boundary checks -> `STAGED=0`, `AGENTS=0`, `MINDUSTRY=0`.
- `mypy --no-native-parser --no-incremental --follow-imports=silent` on `20` B4.1-modified mirror files -> **`0` errors** in `18` files (`content_cache`, `content_dataflow`, `mlog_registry`, `extract_content`, `extract_registry`, `decompiler/errors`, `decompiler/expression`, `decompiler/sourcemap`, `decompiler/structured_ir` pairs); `16` pre-existing unrelated errors in `mlog/decompiler/function_analyzer.py` & `src/decompiler/function_analyzer.py` (8 each; **`0` on edited line 290**).
- Batch targeted tests -> `111/111 OK` (`35.309s`) + `100/100 OK` (`38.940s`).
- Full safe discovered test suite (`137` modules, excluding only `tests/test_imports_and_stub.py` due AO6):
  - **`RAN=2192 FAILURES=1 ERRORS=0 SKIPPED=0`** (`231.1s`, includes JVM tests under `../Mindustry`).
  - **Only failure:** `tests.test_agent_memory.TestAgentMemory.test_handoff_has_required_fields` — caused by B3R's pre-existing `- **Status**: ready-for-B4` in `.agents/memory/handoff.md` not matching the regex `(in-progress|blocked|ready-for-review|done)`. Fixed in this milestone's handoff update and re-verified separately (see below).
- `tests/test_imports_and_stub.py` (21 tests) -> **NOT RUN** (AO6 live stub mutation hazard; `test_imports_and_stub.py:143` was syntax-checked via `ast.parse(feature_version=(3, 9))` and verified by Ruff `SIM117`).

### 5.2 Inherited Evidence (Not Re-Run in B4.1)
- `tests/test_content_cache.py` / `mlog/compiler.py` / `mlog/metadata.py` / `mlog/mindustry_validator.py` `mypy` baseline from B3/B3R (`856` pre-existing unrelated errors across `12` mirror files including `compiler.py` `374` each, `mindustry_validator.py` `19` each, `decompiler/structurer.py` `24` each). Not re-run in full in B4.1.
- Live `compile_py` checks on B017 `message`/`cutscene` latent cases from B3R.

---

## 6. Remaining Diagnostics (`4,771` total, 23 rules)

- **B4 Group 1 stopped (`1`):** `PLR1716` (`1`).
- **B4 Groups 2–4 remaining (`443`):**
  - **Group 2 (`110`):** `UP037` (`92`), `RUF022` (`18`).
  - **Group 3 (`49`):** `SIM114` (`39`), `B010` (`4`), `PYI029` (`4`), `PYI001` (`2`).
  - **Group 4 (`284`):** `RUF059` (`102`), `SIM102` (`84`, down from `86`), `ISC004` (`27`), `RUF015` (`14`), `C414` (`12`), `SIM117` (`10` manual), `SIM103` (`10`), `FLY002` (`7`), `PIE810` (`5`), `SIM211` (`4`), `RUF046` (`3`), `SIM113` (`2`), `SIM401` (`2`), `SIM210` (`2`).
- **B5 (`4,327`):** `UP006` (`4,023`), `UP035` (`304`).

Exact reconciliation: `1 + 110 + 49 + 284 + 4,327 = 4,771`.

---

## 7. Unresolved Caveats & Next Actions

- **Uncommitted working tree:** AO5 + B1 + B2 + B3 + B4.1 share one uncommitted tree on `b8b6b8a...` (no staging/commit/push/tag/release/upload).
- **AO6 live stub mutation:** `tests/test_imports_and_stub.py` remains excluded until isolated; line 143's `SIM117` merge was syntax-checked only.
- **Stopped `PLR1716`:** Decide separately whether to add a narrow per-file ignore for `tests/corpus/control_flow/short_circuit_ladder.py` (`mlog-py` rejects chained comparisons).
- **Pre-existing B3R caveats remain open:** latent `message`/`cutscene` `B017` test defect, B3 §4.7 citation inaccuracy, and Termux `mypy 2.4.1` `--no-native-parser` requirement.
- **Next milestone (do not start here):** **B4.2 (Group 2)** — `UP037` (`92`) and manual `RUF022` (`18`).
