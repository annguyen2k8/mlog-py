# Milestone B2 — Safe Ruff Correctness Cleanup

- **Date**: 2026-12-25
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Starting `HEAD`**: `b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9` (`main`, ahead of `origin/main` by 4 local commits; tag `v0.10.0` at `1395571`)
- **Python Support**: `requires-python = ">=3.9"` (zero runtime dependencies)
- **Tools**: Ruff `0.17.6`, `isort 9.0.2 (compiled no)`, Python `3.14.10`, `mypy 2.4.1` (run with `--no-native-parser` due Termux `ast_serialize` dlopen issue)
- **Scope**: Resolve all six B2 Ruff rules (`F401`, `F811`, `F841`, `F541`, `PLR0402`, `PLW0602`) incrementally by rule while preserving public API exports, compatibility aliases, dynamic imports, `mlog/`/`src/` mirror invariants, generated `.pyi` stubs, and Python 3.9 compatibility.
- **Outcome**: **All 281 B2 diagnostics eliminated (`281 -> 0`)**, plus `4` collateral `UP035` diagnostics eliminated by removing unused `typing.Iterable`/`typing.Sequence` imports. Total Ruff errors dropped **`5,428 -> 5,143` (`-285`)**. `I001` remains `0` and `isort --check-only .` remains exit `0`.

---

## 1. Baseline Reconciliation (Post-B1 State)

Before any edit, repository state matched [`MILESTONE_B1_IMPORT_ORDERING.md`](MILESTONE_B1_IMPORT_ORDERING.md):

- `HEAD = b8b6b8a5055ef5c22b2ba9b11ad381840a8835c9`, branch `main`.
- Pre-existing uncommitted AO5 + B1 working-tree files preserved untouched where outside B2 scope (`pyproject.toml`, `docs/MILESTONE_AO5_RUFF_ISORT_POLICY.md`, `docs/MILESTONE_B1_IMPORT_ORDERING.md`, and B1-sorted files).
- `ruff check . --statistics` -> exit `1`, **`5,428`** errors (`525` fixable, `4,240` unsafe fixes).
- `ruff check . --select I001` -> exit `0`, `All checks passed!`.
- `isort --check-only .` -> exit `0`, `Skipped 12 files`.
- B2 rule baseline matched AO5 roadmap exactly:
  - `F401`: `208`
  - `F811`: `44`
  - `F841`: `8`
  - `F541`: `13`
  - `PLR0402`: `6`
  - `PLW0602`: `2`
  - Total: **`281`**

---

## 2. Before / After Diagnostics

### 2.1 B2 Rules & Collateral Impact

| Rule / Metric | B1 Final (Before) | B2 Final (After) | Delta |
| --- | ---: | ---: | ---: |
| `F401` (`unused-import`) | `208` | **`0`** | **`-208`** |
| `F811` (`redefined-while-unused`) | `44` | **`0`** | **`-44`** |
| `F841` (`unused-variable`) | `8` | **`0`** | **`-8`** |
| `F541` (`f-string-missing-placeholders`) | `13` | **`0`** | **`-13`** |
| `PLR0402` (`manual-from-import`) | `6` | **`0`** | **`-6`** |
| `PLW0602` (`global-variable-not-assigned`) | `2` | **`0`** | **`-2`** |
| **Subtotal (6 B2 rules)** | **`281`** | **`0`** | **`-281`** |
| `UP035` (`deprecated-import`, collateral) | `308` | **`304`** | **`-4`** |
| **`ruff check . --statistics` total** | **`5,428`** | **`5,143`** | **`-285`** |
| Ruff safe fixable (`--fix`) | `525` | **`287`** | `-238` |
| Ruff unsafe fixes (`--fix --unsafe-fixes`) | `4,240` | **`4,232`** | `-8` |
| Ruff `I001` | `0` | **`0`** | `0` |
| `isort --check-only .` | exit `0` (`12` skipped) | **exit `0` (`12` skipped)** | `0` |
| `git diff --check` | clean | **clean (exit `0`)** | `0` |

Collateral `UP035` reduction (`-4`):
- `mlog/content_analyzer.py` & `src/content_analyzer.py`: unused `typing.Sequence` (`-2`).
- `tests/content_verification_harness.py`: unused `typing.Iterable`, `typing.Sequence` (`-2`).

Note: `2` of the `208` `F401` diagnostics (`import mlog` in `tests/test_p1_ergonomics.py` and `tests/test_p2_ergonomics.py`) were resolved during Batch 5 (`F811`), since the unused module import caused all `34` shadowing diagnostics.

---

## 3. Incremental Batches and Verification

| Batch | Rule / Scope | Diagnostics Resolved | Post-Batch Ruff Total | Targeted Tests | Checks |
| --- | --- | ---: | ---: | --- | --- |
| 1 | `PLW0602` (`mlog/__init__.py`, `src/mlog.py`) | `2` | `5,426` | `34/34 OK` (`test_milestone_u_compat`, `test_public_api_contracts`, `test_cli_functions`) | mirror identical, `I001`=0, `isort`=0, `diff --check`=0 |
| 2 | `PLR0402` (`5` test files) | `6` | `5,420` | `150/150 OK` (`test_comment_features`, `test_control_namespace`, `test_draw_clear`, `test_draw_namespace`, `test_unit_namespace`) | `I001`=0, `isort`=0, `diff --check`=0 |
| 3 | `F541` (`2` tests + `tools/benchmark_compiler.py`) | `13` | `5,407` | `16/16 OK` (`test_content_cache`, `test_milestone_k_jvm`) + `py_compile tools/benchmark_compiler.py` | `I001`=0, `isort`=0, `diff --check`=0 |
| 4 | `F841` (`1` example + `1` mirror pair + `5` tests) | `8` | `5,399` | `160/160 OK` (`test_constant_folding`, `test_decompiler_full_coverage`, `test_registry`, `test_select_and_ternary`, `test_tier4_messaging_and_cutscene`, `test_decompiler_examples`) + `py_compile` | mirror identical, `I001`=0, `isort`=0, `diff --check`=0 |
| 5 | `F811` (`2` mirror pairs + `2` tests) | `44 F811` + `2 F401` | `5,353` | `82/82 OK` (`test_p1_ergonomics`, `test_p2_ergonomics`, `test_semantic_argument_recovery`, `test_cli_functions`, `test_public_api_contracts`) | mirrors identical, `I001`=0, `isort`=0, `diff --check`=0 |
| 6a | `F401` (`7` mirror pairs + `2` examples + `1` tool) | `25 F401` + `2 UP035` | `5,326` | `65/65 OK` (`test_compiler_examples`, `test_content_explain`, `test_content_validator`, `test_content_analyzer`, `test_milestone_g_dsl_symbols`, `test_public_api_contracts`, `test_milestone_u_compat`) + `py_compile` | all 7 mirrors identical, `I001`=0, `isort`=0, `diff --check`=0 |
| 6b | `F401` (`tests/` after AST/dynamic/re-export audit) | `181 F401` + `2 UP035` | **`5,143`** | Full safe suite `2,192/2,192 OK` (see §5) | `I001`=0, `isort`=0, `diff --check`=0 |

---

## 4. Semantic Review & Safety Decisions

- **`PLW0602` (`mlog/__init__.py` & `src/mlog.py`):** Removed `global _interactive_prompt_hook` inside `_read_interactive_line`; the hook is only read, never assigned inside the function. Reading module globals does not require `global`. Both files kept byte-identical.
- **`PLR0402` (`5` test files):** Replaced `import src.mlog as mlog` (and `import src.metadata as metadata` in `tests/test_comment_features.py`) with `from src import ...`, preserving all aliases and import order (`I001`/`isort` clean).
- **`F541` (`3` files):** Dropped redundant `f` prefixes on string literals with no interpolation placeholders.
- **`F841` (`7` files):**
  - `examples/decompiler/roundtrip_verify.py`: removed unused `all_passed = True` (output flow unchanged).
  - `mlog/decompiler/structurer.py` & `src/decompiler/structurer.py`: removed pure dict lookup `block = self.block_by_address.get(curr_addr)`.
  - `tests/test_constant_folding.py:448`: kept side-effecting call `compile_py(code)` and dropped only unused `res =` binding.
  - `tests/test_decompiler_full_coverage.py`, `tests/test_registry.py`, `tests/test_select_and_ternary.py`, `tests/test_tier4_messaging_and_cutscene.py`: removed dead string/list/local bindings with no side effects.
- **`F811` (`6` files):**
  - `mlog/__init__.py` & `src/mlog.py`: removed redundant local `from .decompiler import decompile` inside `_cli_decompile` (already imported at line 59; verified zero test monkeypatches on `decompiler.decompile`).
  - `mlog/decompiler/semantics.py` & `src/decompiler/semantics.py`: moved `UNARY_LOGIC_OPS` to the top import block and removed the duplicate late import block.
  - `tests/test_p1_ergonomics.py` & `tests/test_p2_ergonomics.py`: removed unused top-level `import mlog` that shadowed local `mlog = self.compile_code(...)` bindings (also resolved 2 `F401`).
- **`F401` (`mlog/` + `src/` + `examples/` + `tools/`):**
  - Audited with `grep` across the repo to ensure no external consumers or re-exports depend on removed imports (`CONTENT_COLLECTION_NAMES`, `analyze_project`, `BuiltinVarToken`, `Vars`, `ALL_REGISTRY_ENUMS`, `BlockCategory`, `UnitCategory`, `ProjectContentReport`, `typing.Sequence`, `typing.Set`).
  - Preserved `if TYPE_CHECKING: from .content_analyzer import ContentDependencyReport, ProjectContentReport` in `mlog/content_explain.py` and `src/content_explain.py` (line 18) while removing the unused runtime `ProjectContentReport` import at line 399.
  - Removed unused `BlockArray`/`LocalArray` example imports and unused `copy`/`Callable`/`IRLabel` in `tools/benchmark_compiler.py`.
- **`F401` (`tests/`):**
  - Pre-audited all `181` remaining test `F401` diagnostics via AST check: zero `try:` optional imports, zero `__all__` re-exports of test modules, zero side-effecting module imports, and all dynamic-lookup-adjacent name matches verified to be inside docstrings/string literals only.
  - Applied targeted `ruff check tests/ --select F401 --fix` (never repo-wide `--fix`) and immediately verified `I001`, `isort`, `git diff --check`, and full safe test suite.

---

## 5. Final Validation Evidence

- **Ruff B2 check:** `ruff check . --select F401,F811,F841,F541,PLR0402,PLW0602` -> exit `0`, `All checks passed!`.
- **Ruff statistics:** `ruff check . --statistics` -> exit `1`, **`5,143`** errors (`287` fixable, `4,232` unsafe fixes). All `6` B2 rules absent (`0`).
- **Ruff `I001`:** `ruff check . --select I001` -> exit `0`, `All checks passed!`.
- **`isort`:** `isort --check-only .` -> exit `0`, `Skipped 12 files`.
- **Whitespace:** `git diff --check` -> exit `0` (clean).
- **Full safe test suite** (all `tests/test_*.py` excluding only `tests/test_imports_and_stub.py` due AO6 live generated-stub mutation): **`RAN=2192 FAILURES=0 ERRORS=0 SKIPPED=0`** (exit `0`, duration `3m56s`, includes JVM tests under `../Mindustry`).
- **`tests/test_imports_and_stub.py` (21 tests):** intentionally **NOT RUN** due AO6 hazard (`python -m mlog.metadata` rewrites all 7 live generated `.pyi` stubs in-place).
- **Python 3.9 syntax:** `ast.parse(..., feature_version=(3, 9))` on all `174` modified `.py` files in working tree -> **`0` failures**.
- **Mirror parity:** `only_mlog = ['__init__.pyi', '__main__.py', 'py.typed']`, `only_src = ['mlog.pyi']`, `shared = 50` (`48` identical, `2` expected entrypoint path differences: `['__init__.py', 'mlog.py']`). `mlog/__init__.py == src/mlog.py`: **`True`**.
- **Public API invariants:**
  - `mlog/__init__.py` line 11: `'_cli_print = builtins.print'`
  - `_rt_print as print` line: `105`
  - `__all__ =` line: `209`
  - `len(mlog.__all__)`: **`150`**
- **Generated stubs untouched (SHA-256 unchanged from AO5/B1):**
  - `mlog.pyi`, `mlog/__init__.pyi`, `src/mlog.pyi`: `6840f6dd0565f3ba6beb18d34022c25dee9d27c70f3fd233551957396501af7e`
  - `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`: `97a8471b310c03c8f0c7abad641c52f77d22b7fcefaac09e18bb4f148327ef33`
  - `mlog/content/__init__.pyi`, `src/content/__init__.pyi`: `46c8add4a415bcdcf79afda5992100870a23fbbb5102d1b79eca1fa08077cbbf`
- **Forbidden paths:** `AGENTS.md`, all 7 generated `.pyi` stubs, and `../Mindustry` (`git -C ../Mindustry status --short` empty) untouched. No staging, commit, push, tag, release, or upload.
- **`mypy 2.4.1` check:**
  - Default invocation fails on Termux with `ImportError: dlopen failed: cannot locate symbol "PyExc_TypeError"` in `ast_serialize.abi3.so` (`mypy.nativeparse`).
  - With `mypy --no-native-parser --follow-imports=silent` on all `14` B2-modified mirror files: `0` errors in `content_explain.py`, `content_analyzer.py`, `content_cache.py`, `content_validator.py`, and `semantics.py` (both `mlog/` and `src/`). Remaining `62` errors in `4` files (`dsl_symbols.py` and `structurer.py` pairs) are pre-existing unrelated typing errors, not on B2-edited lines.

---

## 6. Remaining Diagnostics Summary (`5,143` total, 44 rules)

Remaining Ruff diagnostics belong to deferred B3–B5 milestones:

- **B5 (PEP 585 / deprecated imports):** `UP006` (`4,023`), `UP035` (`304`) -> **`4,327`**
- **B3 (High-risk semantic/subprocess/resource/exception review):** `BLE001` (`85`), `B023` (`45`), `PLW1510` (`40`), `TRY004` (`36`), `S110` (`29`), `B017` (`15`), `SIM115` (`8`), `PYI036` (`6`), `RUF012` (`4`), `EXE001` (`3`), `RUF013` (`2`) -> **`273`**
- **B4 (Selective mechanical style & hand-maintained `.pyi` stubs):** `RUF059` (`102`), `UP037` (`92`), `SIM102` (`86`), `SIM114` (`39`), `ISC004` (`27`), `RUF010` (`20`), `RUF022` (`18`), `UP012` (`16`), `RUF015` (`14`), `PIE790` (`14`), `SIM117` (`12`), `C414` (`12`), `RET501` (`12`), `SIM103` (`10`), `B009` (`8`), `FURB188` (`7`), `FLY002` (`7`), `PLR1730` (`6`), `PIE810` (`5`), `FURB122` (`4`), `SIM211` (`4`), `B010` (`4`), `PYI029` (`4`), `PLR1711` (`4`), `RUF046` (`3`), `SIM113` (`2`), `UP034` (`2`), `SIM401` (`2`), `SIM210` (`2`), `PYI001` (`2`), `RUF023` (`2`), `PLR1716` (`1`) -> **`543`**

Exact reconciliation: `4,327 + 273 + 543 = 5,143`.

---

## 7. Next Actions (Do Not Start B3 Yet)

1. Review B2 diff and this report (`docs/MILESTONE_B2_SAFE_CLEANUP.md`).
2. Proceed to **Milestone B3** (`273` diagnostics: manual semantic review of `BLE001`, `B023`, `PLW1510`, `TRY004`, `S110`, `B017`, `SIM115`, `PYI036`, `RUF012`, `EXE001`, `RUF013`) in a separate approved milestone — no autofix.
3. Keep **AO6** (isolate `tests/test_imports_and_stub.py:520-530` live stub mutation) tracked separately.
4. Keep `mypy --no-native-parser` in mind on this Termux host until `ast_serialize` binary compatibility is fixed.
