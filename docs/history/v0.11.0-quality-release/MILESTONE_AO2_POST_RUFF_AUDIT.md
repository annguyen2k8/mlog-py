# Milestone AO2 — Post-Ruff Autofix Integrity Audit

- **Date**: 2026-12-24
- **Repository**: `/data/data/com.termux/files/home/mlog-project/mlog-py`
- **Branch / Upstream / HEAD**: `main` tracking `origin/main` at `139557110b96a002f765162768c19963ac8ad685` (tag `v0.10.0`)
- **Mode**: Read-only audit (no Ruff/isort write runs, no reverts, no stub regeneration, no staging, commits, pushes, tags, or releases)
- **Prior Milestone**: [`docs/MILESTONE_AO1_WORKTREE_AUDIT.md`](MILESTONE_AO1_WORKTREE_AUDIT.md)
- **Executive Verdict**: **`UNSAFE`**

---

## 1. Executive Verdict — `UNSAFE`

Running `ruff check . --fix --unsafe-fixes` without repository configuration (`ruff 0.17.6`, 407 default rules enabled) modified **209 tracked files** plus **1 untracked file** (`tests/test_milestone_al_jvm.py`) at `2026-12-24 22:39 +0700` and introduced **four confirmed regressions**, causing **9 real test failures** out of 1,465 pure-Python tests:

1. **Broken zero-dependency runtime (CRITICAL — 3 packaging tests FAIL):** Ruff (`PYI034`) injected `from typing_extensions import Self` at `mlog/content_cache.py:27` and `src/content_cache.py:27`. `pyproject.toml` declares **no runtime dependencies** (`typing_extensions` is only transitively present in this dev env via `mypy` and other tools). Importing `mlog` in a clean wheel virtualenv or with `sys.modules['typing_extensions'] = None` crashes with `ModuleNotFoundError: No module named 'typing_extensions'`.
2. **Broken `mypy` type narrowing & descriptor assignment (HIGH — 2 typing tests FAIL, 4 errors):**
   - `mlog/content_dataflow.py:263` (`B010`): `setattr(...)` replaced with `ContentInferenceRecord.provenance = _LazyProvenanceDescr()` fails mypy `[assignment]`.
   - `mlog/content_dataflow.py:1627,2448` (`SIM114`): merging `ast.ExceptHandler` (with `and node.name`) into `or isinstance(..., (FunctionDef, AsyncFunctionDef, ClassDef))` breaks mypy narrowing of `node.name` (`str | None` passed to `set.add(str)`).
   - `mlog/content_validator.py:865` (`SIM114`): merging `ast.Return` (with `and stmt.value is not None`) into `or isinstance(stmt, ast.Expr)` breaks mypy narrowing of `stmt.value` (`expr | None` passed to `_scan_expr(AST)`).
3. **Broken mirror invariant `mlog/__init__.py != src/mlog.py` (HIGH — 3 mirror tests FAIL):** At `HEAD`, both files were byte-identical (`sha256: fd4b8925ce47d32a`). Post-Ruff, they diverged (`7fbfdaf02b29b36a` vs `d72c147140f519d7`, **170 unified diff lines**, **4,190 bytes stripped** from `src/mlog.py`) because Ruff spares `F401` in `__init__.py` files while stripping ~140 re-exports from `src/mlog.py` due to dynamic `__all__ = sorted(MLOG_EXPORTS)` (`PLE0605`). Runtime `from src.mlog import sensor, Items` still succeeds only because `src/__init__.py` redirects `src.mlog` to `mlog/__init__.py` (`sm.__file__ == .../mlog/__init__.py`).
4. **Generated `.pyi` SSOT drift (MEDIUM — 1 compat test FAIL):** Ruff mutated all **7 generated `.pyi` stubs** (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`), converting typing syntax, re-sorting imports, and deleting `BuiltinVarToken.__repr__` / `__str__` from `mlog_registry.pyi` and `mlog.pyi`.

Do **not** integrate the current Ruff autofix diff.

---

## 2. Environment & Preflight State

| Field | Value |
| --- | --- |
| Repository root | `/data/data/com.termux/files/home/mlog-project/mlog-py` |
| Branch | `main` |
| `HEAD` | `139557110b96a002f765162768c19963ac8ad685` |
| `origin/main` | `139557110b96a002f765162768c19963ac8ad685` |
| Ruff executable & version | `/data/data/com.termux/files/usr/bin/ruff` (`ruff 0.17.6`) |
| Python executable & version | `/data/data/com.termux/files/usr/bin/python` (`Python 3.14.10`) |
| `isort` executable & version | `/data/data/com.termux/files/usr/bin/isort` (`VERSION 9.0.2`) |
| Repo / global Ruff config | None (`ruff.toml`, `.ruff.toml`, `~/.config/ruff/` all absent; `pyproject.toml` has no `[tool.ruff]` section) |
| Repo / global `isort` config | None (`.isort.cfg`, `setup.cfg`, `[tool.isort]` all absent) |
| Ruff resolved `target_version` | Non-isolated: **`3.9`** (inferred from `pyproject.toml` `requires-python = ">=3.9"`); `--isolated`: `linter.unresolved_target_version = none`, `formatter/analyze = 3.11` |
| Ruff enabled rule count | **407 rules** (both normal and `--isolated`) |
| Ruff `file_resolver.include` | `*.py`, `*.pyi`, `*.ipynb`, `**/pyproject.toml`, `**/ruff.toml`, `**/.ruff.toml`, `*.md` (**321 files** matched: 320 `.py`/`.pyi` + `pyproject.toml`) |
| Tracked files (`git ls-files`) | **456** |
| Modified tracked (`git diff --name-only`) | **239** (`234` `.py`/`.pyi` + `5` non-`.py`/`.pyi`) |
| Staged files | **0** |
| Untracked files | **8** |
| Total `git status --short` entries | **247** (`239 M` + `8 ??`) |
| `git diff --stat` summary | `239 files changed, 6781 insertions(+), 7112 deletions(-)` |
| `git diff --check` | Exit **`0`** (clean) |

### Untracked Files (8)

- `.github/workflows/mindustry-v160-9.yml` (`2026-12-24 19:44:13 +0700`, AN)
- `docs/MILESTONE_AK_MINDUSTRY_160_9_COMPATIBILITY.md` (`17:56:49 +0700`, AK)
- `docs/MILESTONE_AL_MINDUSTRY_160_9_VERIFICATION.md` (`18:23:56 +0700`, AL)
- `docs/MILESTONE_AM_BASELINE_POLICY.md` (`18:54:59 +0700`, AM)
- `docs/MILESTONE_AN_CI_IMPLEMENTATION.md` (`19:47:16 +0700`, AN)
- `docs/MILESTONE_AO1_WORKTREE_AUDIT.md` (`22:33:25 +0700`, AO1)
- `docs/adr/0006-mindustry-baseline-policy.md` (`19:45:18 +0700`, AN)
- `tests/test_milestone_al_jvm.py` (`22:39:47 +0700`, created in AL, touched by `22:39` Ruff run)

---

## 3. Reproduced Ruff Diagnostic Counts (Read-Only)

| Command | Exit | Count | Notes |
| --- | :---: | ---: | --- |
| `ruff check . --statistics` | `1` | **`550`** | **Exact reproduction** of the reported 550 errors (`target_version=3.9` from `pyproject.toml`, 407 rules) |
| `ruff check . --isolated --statistics` | `1` | **`580`** | +30 diagnostics from losing `requires-python = ">=3.9"` (`+21 UP035`, `+5 UP036`, `+4 UP007`); `[*] 21 fixable (5 unsafe)` |
| `ruff check . --isolated --select E4,E7,E9,F --statistics` | `1` | **`419`** | `151 F401`, `121 E741`, `116 E402`, `16 E701`, `13 F821`, `1 E902`, `1 F403` |
| `ruff check . --select E4,E7,E9,F --statistics` | `1` | **`419`** | Identical to `--isolated` for `E4,E7,E9,F` |

Notice why `E402` (`116`), `E741` (`121`), `E701` (`16`), and `F403` (`1`) appear under `--select E4,E7,E9,F` (`419`) but **not** under the default 407-rule set (`550`): those 4 rules are **not** in Ruff `0.17.6`'s default 407-rule set. Meanwhile `E402` dropped from `177` (AO1, after `isort`) to `116` (now, after Ruff collapsed/reordered imports in `mlog/__init__.py` and `src/mlog.py`).

### Exact `ruff check . --statistics` Output (550)

| Count | Rule | Name | Fixability |
| ---: | --- | --- | --- |
| 151 | `F401` | `unused-import` | no-fix |
| 85 | `BLE001` | `blind-except` | no-fix |
| 77 | `SIM102` | `collapsible-if` | no-fix |
| 43 | `B023` | `function-uses-loop-variable` | no-fix |
| 40 | `PLW1510` | `subprocess-run-without-check` | displayonly |
| 36 | `TRY004` | `type-check-without-type-error` | no-fix |
| 29 | `S110` | `try-except-pass` | no-fix |
| 15 | `B017` | `assert-raises-exception` | no-fix |
| 13 | `F821` | `undefined-name` | no-fix |
| 10 | `SIM117` | `multiple-with-statements` | no-fix |
| 8 | `SIM115` | `open-file-with-context-handler` | no-fix |
| 6 | `PYI036` | `bad-exit-annotation` | no-fix |
| 6 | `UP035` | `deprecated-import` | no-fix |
| 6 | `PYI001` | `unprefixed-type-param` | no-fix |
| 5 | `RUF059` | `unused-unpacked-variable` | no-fix |
| 4 | `RUF012` | `mutable-class-default` | no-fix |
| 3 | `EXE001` | `shebang-not-executable` | no-fix |
| 2 | `SIM113` | `enumerate-for-loop` | no-fix |
| 2 | `PLW0602` | `global-variable-not-assigned` | no-fix |
| 2 | `PLE0605` | `invalid-all-format` | no-fix |
| 2 | `PIE796` | `non-unique-enums` | no-fix |
| 2 | `PYI035` | `unassigned-special-variable-in-stub` | no-fix |
| 1 | `PLR0133` | `comparison-of-constant` | no-fix |
| 1 | `S102` | `exec-builtin` | no-fix |
| 1 | `E902` | `io-error` | no-fix |

Total fix applicability in JSON output (`ruff check . --output-format json`): `no-fix: 510`, `displayonly: 40` (**0 auto-fixable** remaining under default rules).

---

## 4. Autofix Diff Attribution & Classification (All 239 Modified Tracked Files)

### Modification Timestamp Clusters

| Timestamp (`+0700`) | Count | Attribution |
| --- | ---: | --- |
| `2026-12-24 18:02` | 1 | AL (`tools/harness/MindustryHarness.java`) |
| `2026-12-24 18:51` | 1 | AM (`tests/test_harness_classpath.py`) |
| `2026-12-24 19:44` | 25 | AN (`.github/workflows/ci.yml`) + **24** `.py` files from earlier `isort .` untouched by Ruff |
| `2026-12-24 19:45` | 1 | AN (`docs/adr/README.md`) |
| `2026-12-24 22:33` | 2 | AO1 (`.agents/memory/handoff.md`, `docs/HANDOFF.md`) |
| `2026-12-24 22:39` | 209 | **Ruff autofix run** (206 purely Ruff + 3 mixed AL/AM/isort/Ruff: `run_tests.py`, `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`). Also touched untracked `tests/test_milestone_al_jvm.py`. |

### 7-Category Classification (All 239 Modified Tracked Files)

*(Each file assigned its highest-severity category; `src/` mirrors `mlog/`.)*

| Category | Count | Details |
| --- | ---: | --- |
| 1. Import sorting or import cleanup (`I001`/`F401`/`UP035`) | **49** | Top-level import set/order changed only; body AST identical |
| 2. Whitespace and formatting / import wrapping | **12** | Exact AST-identical to `HEAD` (blank lines, import wrapping, line joins) |
| 3. Safe mechanical lint fix (`UP006`/`UP007`/`UP045`/`FA100`/`SIM*`/`FURB*`/`RET*`/`B010` etc.) | **110** | Includes **61** files receiving `from __future__ import annotations` (`27 mlog/`, `27 src/`, `7 tests/`), PEP 585/604 annotations, `removeprefix`/`removesuffix`, `f"{x!r}"`, `f.writelines(...)`, `min`/`max` rewrites, `bool(...)` simplifications, etc. |
| 4. Unsafe semantic fix | **2** | `mlog/content_cache.py`, `src/content_cache.py` — injects undeclared runtime dependency `from typing_extensions import Self` |
| 5. Potential behavior / API / SSOT change | **33** | Includes: 7 generated `.pyi` stubs (SSOT drift + deleted `__repr__`/`__str__`), `mlog/__init__.py` & `src/mlog.py` mirror split (`140+` re-exports stripped from `src/mlog.py`), `mlog/content_dataflow.py` & `src/content_dataflow.py` (`B010`/`SIM114` mypy errors + `__all__` reorder), `mlog/content_validator.py` & `src/content_validator.py` (`SIM114` mypy error), `mlog/beta/__init__.py(.pyi)` & `mlog/content/__init__.py` & `mlog/content_analyzer.py` & `mlog/decompiler/__init__.py(.pyi)` & `mlog/optimizer.py` (mirrored, `RUF022` `__all__` reorder), `mlog/decompiler/structurer.py` (mirrored, `F841` dangling `.get()`), `tests/test_tier4_messaging_and_cutscene.py` (`F841` dangling list comprehension), `examples/decompiler/roundtrip_verify.py` (`F841` deleted `all_passed = True`), 4 `RUF015` test files (`[x for ...][0]` → `next(...)`), `tests/test_loop_jvm_differential.py` (`RUF046`), `tests/test_milestone_u_compat.py` (`SIM101`) |
| 6. Pre-existing change unrelated to Ruff | **30** | `5` AL/AM/AN/AO1 non-`.py`/`.pyi` files + `1` AM test file (`tests/test_harness_classpath.py`) + `24` `19:44` `isort .` `.py` files untouched by Ruff |
| 7. Uncertain / mixed attribution | **3** | `run_tests.py` (AL + Ruff `FURB188` `removeprefix("tests.")`), `mlog/mindustry_discovery.py` & `src/mindustry_discovery.py` (AL + AM + `19:44` `isort` L29 blank line + `22:39` Ruff) |
| **Total** | **239** | **100% of modified tracked files accounted for** |

### AST Body Breakdown (184 Non-`src/` Modified `.py`/`.pyi` Files)

- `6` `.pyi` files (11 total with `src/` mirrors)
- `19` `.py` files: exact AST-identical to `HEAD`
- `85` `.py` files: annotations / `from __future__ import annotations` / top-level imports only
- `74` `.py` files: runtime logic or body AST changed (includes `run_tests.py`, `mlog/mindustry_discovery.py`, `tests/test_harness_classpath.py`)
- `0` parse errors across all 234 modified `.py`/`.pyi` files

---

## 5. Unsafe-Fix Review & Potential Semantic Regressions

| Severity | File(s) & Line(s) | Rule / Change | Impact |
| --- | --- | --- | --- |
| **CRITICAL** | `mlog/content_cache.py:27,1522` & `src/content_cache.py:27,1522` | `PYI034`: added `from typing_extensions import Self` and changed `__enter__(self) -> "_CrossProcessLock"` → `Self` | **Breaks zero-dependency runtime.** Fails with `ModuleNotFoundError: No module named 'typing_extensions'` in clean wheel venvs (3 packaging tests FAIL). Completely unnecessary because `from __future__ import annotations` is already present. |
| **HIGH** | `mlog/__init__.py` vs `src/mlog.py` | `F401` (spared in `__init__.py`, stripped in `src/mlog.py`) + `PLE0605` (dynamic `__all__ = sorted(MLOG_EXPORTS)`) | **Breaks byte-identical mirror invariant** (previously identical at `HEAD`, `fd4b8925ce47d32a`; now **170 diff lines**, **4,190 bytes stripped** from `src/mlog.py`). Fails 3 mirror tests. Runtime `src.mlog` imports still work only via `src/__init__.py` aliasing. |
| **HIGH** | `mlog/content_dataflow.py:263` & `src/content_dataflow.py:263` | `B010`: `setattr(ContentInferenceRecord, "provenance", ...)` → `ContentInferenceRecord.provenance = _LazyProvenanceDescr()` | **Breaks `mypy`** (`Incompatible types in assignment [assignment]`). |
| **HIGH** | `mlog/content_dataflow.py:1627,2448` & `mlog/content_validator.py:865` (+ `src/` mirrors) | `SIM114`: merged `elif isinstance(..., ExceptHandler) and x.name:` and `elif isinstance(..., Return) and stmt.value is not None:` into `or` clauses | **Breaks `mypy` type narrowing** (3 `[arg-type]` errors: `str | None` → `str`, `expr | None` → `AST`). |
| **MEDIUM** | All 7 generated `.pyi` stubs (`mlog.pyi`, `src/mlog.pyi`, `mlog/__init__.pyi`, `mlog/content/__init__.pyi`, `src/content/__init__.pyi`, `mlog/mlog_registry.pyi`, `src/mlog_registry.pyi`) | `UP006`/`UP007`/`UP045`/`I001`/`PYI*` | **SSOT drift** from `python -m mlog.metadata`. Drops `def __repr__` and `def __str__` from `BuiltinVarToken` in `mlog_registry.pyi` and `mlog.pyi`. Fails `test_generated_stubs_match_metadata_and_mirrors`. |
| **LOW** | `mlog/content/__init__.py` (+ `src/`) | `RUF022` `__all__` sorting | Introduces malformed **21-space indentation** inside `__all__ = [`. |
| **LOW** | `mlog/decompiler/__init__.py` (+ `src/`) | `RUF022` `__all__` sorting | **Misplaces section comments** (`# Phase 2`, `# Phase 3`, `# Phase 4`, `# Semantics`) above wrong exported symbols. |
| **LOW** | `mlog/beta/__init__.py(.pyi)`, `mlog/content_analyzer.py`, `mlog/content_dataflow.py`, `mlog/optimizer.py` (+ `src/`) | `RUF022` `__all__` sorting | Cosmetic order change only (same symbol set). |
| **LOW** | `mlog/decompiler/structurer.py:879` (+ `src/`), `tests/test_tier4_messaging_and_cutscene.py:199` | `F841` unsafe fix removed unused assignment target | Left **dangling no-op expressions**: `self.block_by_address.get(curr_addr)` and `[l.strip() for l in ...]`. |
| **LOW** | `tests/test_cross_module_interprocedural.py`, `tests/test_interprocedural_dataflow.py`, `tests/test_lattice_diagnostic_provenance.py`, `tests/test_select_and_ternary.py` | `RUF015`: `[x for ...][0]` → `next(x for ...)` | Changes empty-sequence exception from `IndexError` to `StopIteration` (passes on non-empty test data). |
| **LOW** | `mlog/content_cache.py:463` (+ `src/`) | `RUF023`: sorted `_LazyStepTable.__slots__` | Safe in Python, though changes slot order. |
| **LOW** | `examples/decompiler/roundtrip_verify.py:70` | `F841`: deleted `all_passed = True` | Safe dead-variable removal. |
| **INFO** | `mlog/comments.py`, `mlog/mlog_registry.py`, `mlog/content_dataflow.py`, `mlog/metadata.py`, `run_tests.py`, `tests/test_loop_jvm_differential.py` | `FURB188` (`removeprefix`/`removesuffix`), `RUF046` (`int(round/floor)`), `B009`/`B010`, `RET501`, `PLR1730`, `UP032` | Verified safe on Python 3.9–3.14; `round(float)` and `math.floor(float)` return `int` in Python 3; `str.removeprefix`/`removesuffix` exist since Python 3.9. |

### Python 3.9 Compatibility Audit

- Static AST scan across all modified `.py` files: **0** runtime `isinstance`/`issubclass` PEP 604 unions (`A | B`), **0** PEP 604 unions in annotations without `from __future__ import annotations`. (The 4 `BitOr` hits in `structurer.py:182,1317` and mirror are ordinary Python set unions.)
- `tests/test_milestone_u_compat.py::test_no_pep604_runtime_annotations_without_future_annotations` and `test_no_unconditional_dataclass_slots_kwarg`: **PASS**.
- `61` modified files (`27 mlog/`, `27 src/`, `7 tests/`) gained `from __future__ import annotations`.
- No `typing.get_type_hints` or `__annotations__` references exist in the repo.
- **Note:** Only `mlog/content_cache.py` / `src/content_cache.py` break Python 3.9–3.14 clean-env imports (via `typing_extensions.Self`).

---

## 6. Remaining 550 Diagnostics Breakdown

### By Directory & Modification Status

- **Directory totals:** `mlog/`: **302**, `src/`: **159**, `tests/`: **69**, `examples/`: **14**, `tools/`: **5**, `(root)`: **1** (`run_tests.py`).
- **Unique files with diagnostics:** **73** (`68` currently modified, `0` untracked, `5` untouched: `examples/compiler/constant_folding.py`, `examples/decompiler/bitwise.py`, `examples/decompiler/min_max.py`, `tests/fixtures/3-7segments.py`, `tests/test_milestone_k_intrinsics.py`).
- **Top files:** `mlog/__init__.py` (**149** — 141 `F401`, 3 `BLE001`, 2 `UP035`, 1 `S110`, 1 `PLE0605`, 1 `PLW0602`), `mlog/mindustry_validator.py` & `src/mindustry_validator.py` (**36 each**), `mlog/content_cache.py` & `src/content_cache.py` (**33 each**), `mlog/content_dataflow.py` & `src/content_dataflow.py` (**28 each**), `mlog/compiler.py` & `src/compiler.py` (**17 each**).

### By Diagnostic Category

| Category | Count | Rules / Files |
| --- | ---: | --- |
| **Potential defects / code-quality issues** | **267** | `85 BLE001`, `43 B023`, `40 PLW1510`, `36 TRY004`, `29 S110`, `15 B017`, `8 SIM115`, `5 RUF059`, `4 RUF012`, `2 PLW0602` |
| **Package re-exports (`F401`)** | **151** | `141` in `mlog/__init__.py`; `3` each in `mlog/beta/__init__.py` & `src/beta/__init__.py`; `2` each in `mlog/decompiler/__init__.py` & `src/decompiler/__init__.py` |
| **Style / typing-annotation / compat only** | **103** | `77 SIM102`, `10 SIM117`, `6 PYI036`, `4 UP035` (`beta/__init__.py`, `decompiler/__init__.py` + mirrors), `3 EXE001`, `2 SIM113`, `1 PLR0133` (untouched `examples/compiler/constant_folding.py:21`) |
| **Intentional example snippets** | **13** | `F821` in untouched `examples/decompiler/bitwise.py` (9) and `examples/decompiler/min_max.py` (4) |
| **Generated `.pyi` stub issues** | **8** | `PYI001` (`6`: `mlog/beta/__init__.pyi`, `mlog/content/__init__.pyi` + `src/` mirrors) & `PYI035` (`2`: `mlog/content/__init__.pyi:1492` + `src/` mirror `__all__: list[str]`) |
| **Intentional / domain exceptions & dynamic `__all__`** | **7** | `2 UP035` (`typing.Dict`/`List` in `mlog/__init__.py`), `2 PLE0605` (dynamic `__all__ = sorted(MLOG_EXPORTS)` in `mlog/__init__.py` & `src/mlog.py`), `2 PIE796` (`BlockCategory.UTILITY = "effect"` alias in `content/models.py` + mirror), `1 S102` (`exec` in `tests/test_decompiler_imports.py:193`) |
| **Fixture non-UTF-8 encoding** | **1** | `E902` in untouched `tests/fixtures/3-7segments.py` |

*(Total: `267 + 151 + 103 + 13 + 8 + 7 + 1 = 550`.)*

### Pre-Existing vs Introduced Attribution

- **Pre-existing (untouched files):** `15` diagnostics (`13 F821` in `examples/decompiler/`, `1 E902` in `tests/fixtures/3-7segments.py`, `1 PLR0133` in `examples/compiler/constant_folding.py`).
- **Pre-existing logic/style patterns not fixed by Ruff:** `BLE001`, `B023`, `PLW1510`, `TRY004`, `S110`, `B017`, `SIM102`, `SIM113`, `SIM115`, `SIM117`, `RUF012`, `RUF059`, `EXE001`, `PIE796`, `PLW0602`, `PLE0605`, `PYI001`, `PYI035`, `PYI036`, `S102`, `F401`, `UP035` (Ruff did not introduce these; it reduced total diagnostics from `8,548` to `550` under the 407-rule set by applying ~7,998 fixes, including unsafe ones).
- **Zero** of the remaining 550 diagnostics are unambiguously new defects introduced by Ruff; rather, Ruff's *applied* fixes introduced the 4 regressions in §5 (which manifest in `mypy`, `unittest`, and clean-venv imports, not in Ruff's remaining 550 count).

---

## 7. Test Results & Skipped Tests

| Check / Suite | Result | Details |
| --- | :---: | --- |
| In-memory `compile()` on all `223` modified `.py` files | **PASS** | `223/223` compiled cleanly |
| `importlib.import_module()` on all `92` `mlog` & `src` modules | **PASS** | `92/92` imported cleanly (dev env has `typing_extensions`) |
| Clean-env simulation (`sys.modules['typing_extensions'] = None; import mlog`) | **FAIL** (`1`) | `ModuleNotFoundError: import of typing_extensions halted` at `mlog/content_cache.py:27` |
| `python compiler.py --help` / `python -m mlog --help` | **PASS** | Both exit `0` |
| Pure-Python suite (`1,465` tests, excluding `test_imports_and_stub.py`) | **FAIL** | **`9` real failures**, `2` harness errors (`<stdin>` multiprocessing artifact — see below), `0` skipped (`146.729s`). Stubs SHA-256 **unchanged**. |
| `tests/test_content_cache.py -k test_multiprocess_concurrent_reads_writes_and_clear` (re-run directly) | **PASS** | `1/1 OK` (`7.222s`), proving the 2 `ERROR`s above were strictly caused by running unittest from `python - <<'PY'` (`<stdin>` + Python 3.14 `forkserver`). |
| Targeted JVM differential & semantic tests (`test_milestone_al_jvm`, `test_milestone_d_jvm`, `test_milestone_f_jvm`, `test_milestone_k_jvm`, `test_p7_remediation_jvm`, `test_p8_remediation_jvm`, `test_tier4_messaging_and_cutscene`, `test_print_buffer_semantics`) | **PASS** | **`78/78 OK`** (`8.794s`, Mindustry `v160.7` JVM available) |
| **`tests/test_imports_and_stub.py`** (and `python run_tests.py --fast` / `--all`) | **SKIPPED** | Intentionally skipped because `test_python_m_mlog_metadata_entrypoint` invokes `python -m mlog.metadata`, which overwrites all 7 generated `.pyi` stubs in-place and would alter repository state during a read-only audit. |

### Exact 9 Real Failures in Pure-Python Suite

1. `test_content_dataflow.TestDataflowContentAnalysis.test_mypy_and_pyright_dataflow_example_typing` — 3 mypy errors in `mlog/content_dataflow.py:263,1627,2448` (`B010`, `SIM114`).
2. `test_content_validator.TestContentValidator.test_mypy_and_pyright_content_validator_typing` — 1 mypy error in `mlog/content_validator.py:865` (`SIM114`).
3. `test_milestone_k_optimizer.TestMilestoneKOptimizer.test_mlog_and_src_mirrors_byte_identical` — `mlog/__init__.py` vs `src/mlog.py` diverged.
4. `test_milestone_s_optimizer.TestMilestoneSOptimizer.test_src_and_mlog_mirror_consistency` — `src/mlog.py` vs `mlog/__init__.py` diverged.
5. `test_milestone_u_compat.TestMilestoneUSourceMapAndCLI.test_pyproject_metadata_and_src_mlog_mirror_sync` — `mlog/__init__.py` vs `src/mlog.py` diverged.
6. `test_milestone_u_compat.TestMilestoneUStubAndPython39Compatibility.test_generated_stubs_match_metadata_and_mirrors` — `mlog.pyi` (and mirrored/generated stubs) drifted from `generate_pyi()`.
7. `test_packaging_and_wheel.TestPackagingAndWheel.test_clean_venv_cli_entrypoints` — exit `1` (`ModuleNotFoundError: typing_extensions`).
8. `test_packaging_and_wheel.TestPackagingAndWheel.test_clean_venv_public_api_imports` — `ModuleNotFoundError: No module named 'typing_extensions'` at `mlog/content_cache.py:27`.
9. `test_packaging_and_wheel.TestPackagingAndWheel.test_shadowing_resilience_in_user_project_with_src` — `ModuleNotFoundError: No module named 'typing_extensions'` at `mlog/content_cache.py:27`.

---

## 8. `isort` Validation

- Command: `isort --check-only .`
- Exit code: **`1`**
- Skipped: **`4 files`** (`build`, `.git`, `dist`, `.mypy_cache`)
- Failing files: **`146` files** (`Imports are incorrectly sorted and/or formatted.`)

### Why Ruff `I001` and `isort` Disagree

Both tools are unconfigured and use incompatible defaults:

| Setting | `isort` default (`9.0.2`) | Ruff `I001` default (`0.17.6`) |
| --- | --- | --- |
| `line_length` | `79` | `88` |
| `split_on_trailing_comma` | `false` (collapses multi-line imports) | `true` (expands trailing-comma imports one per line) |
| Multi-line wrapping | `multi_line_output=0` (grid) | vertical hanging indent |
| Generated `.pyi` stubs | Not excluded | Not excluded |

Result: Ruff `I001` now reports `0` errors while `isort --check-only .` rejects **146 files** (including `src/compiler.py` and `mlog/content/__init__.pyi`). No configuration changes were introduced in AO2.

---

## 9. Historical 4,584-Count Investigation

- **Evidence status:** **`NOT VERIFIED`**. Zero occurrences of `4584` or `4,584` were found in `docs/`, `.agents/`, `git log`, `git grep`, or `~/.bash_history`.

| Source / Command | Count | Ruff Version / Scope | Status |
| --- | ---: | --- | --- |
| Historical remembered count | ~`4,584` | Unknown command/revision/rule set | **UNVERIFIED** (no local artifact) |
| AO1 `ruff check . --statistics` | `8,548` | Ruff `0.17.6`, 407 default rules, post-`isort`, pre-Ruff-autofix | Recorded in AO1 |
| AO1 `ruff check . --isolated --select E4,E7,E9,F --statistics` | `885` | Ruff `0.17.6`, 4 rule groups, post-`isort` | Recorded in AO1 |
| AO2 `ruff check . --statistics` | **`550`** | Ruff `0.17.6`, 407 default rules (`target_version=3.9`), post-autofix | **Reproduced** |
| AO2 `ruff check . --isolated --statistics` | **`580`** | Ruff `0.17.6`, 407 default rules (`target_version=none`/3.11), post-autofix | **Reproduced** |
| AO2 `ruff check . --select E4,E7,E9,F --statistics` | **`419`** | Ruff `0.17.6`, 4 rule groups, post-autofix | **Reproduced** |

Only `.ruff_cache/0.17.6/` exists (created `2026-12-24 22:20`). Note that in AO1's `8,548` total, `UP006` alone accounted for `4,129` (`8,548 - 4,129 = 4,419`), so an older Ruff version or different rule selection / `target_version` / exclusion could plausibly produce ~`4,584`, **but no evidence proves that**.

---

## 10. Working-Tree Integrity & Unresolved Risks

- **Audit integrity verified:** `git status --short | wc -l` stayed at **`247`** (`239 M` + `8 ??`) throughout AO2 inspection/tests, and is **`248`** (`239 M` + `9 ??`) after adding this report (`docs/MILESTONE_AO2_POST_RUFF_AUDIT.md`); `git diff --check` exited **`0`**; all 7 generated stub SHA-256 hashes matched before and after tests (`435dd7f1a37c9d76`, `5ebfb2a1d08b0b6e`, `fddf56b67eeebb64`).
- **Pre-existing work preserved:** `AGENTS.md`, `../Mindustry`, AL/AM/AN/AO1 files were not overwritten or reverted.
- **Unresolved risks:**
  1. The working tree is currently **broken** (clean-venv wheel install fails, `mypy` fails on 2 core files, `mlog/__init__.py` & `src/mlog.py` diverged, 7 generated stubs drifted).
  2. `run_tests.py`, `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`, and untracked `tests/test_milestone_al_jvm.py` contain **mixed** AL/AM + `isort` + Ruff edits that must be carefully separated when reverting Ruff/isort.
  3. `tests/test_imports_and_stub.py::test_python_m_mlog_metadata_entrypoint` still mutates generated `.pyi` stubs in-place alphabetically before sync assertions run.

---

## 11. Recommended Next Milestone (AO3)

1. **Revert the `22:39` Ruff autofix edits** across the 206 purely-Ruff tracked files, carefully preserving the intentional AL/AM hunks inside `run_tests.py`, `mlog/mindustry_discovery.py`, `src/mindustry_discovery.py`, and untracked `tests/test_milestone_al_jvm.py` (and restoring `mlog/__init__.py == src/mlog.py` and the 7 generated `.pyi` stubs to `HEAD`).
2. **Decide disposition of the `19:44` `isort .` edits** (AO1 recommended reverting the remaining 24 untouched `19:44` files + L29 blank lines in both `mindustry_discovery.py` mirrors too).
3. **Re-run full verification** after cleanup: `python run_tests.py --all`, `mypy`, `git diff --check`, and confirm clean-venv wheel install succeeds with zero runtime dependencies.
4. **Integrate AK–AN** via the 4 scoped commits outlined in [`docs/MILESTONE_AO1_WORKTREE_AUDIT.md` §8](MILESTONE_AO1_WORKTREE_AUDIT.md#8-proposed-integration--commit-plan-for-ao2--do-not-execute-yet) only after user approval.
5. **Optional follow-up:** Add explicit `[tool.ruff]` configuration (excluding generated `.pyi` stubs, `src/mlog.py` mirror, and `examples/decompiler/`/`tests/fixtures/`, pinning `target-version = "py39"`, and enabling only curated rules) *before* ever running Ruff again; also isolate `test_python_m_mlog_metadata_entrypoint` in `tests/test_imports_and_stub.py`.

---

## Session Note

`/clear` **is recommended** after reviewing this report: AO1 and AO2 accumulated a large audit context across 239 modified files, 550 diagnostics, and 1,465+ tests. Starting AO3 (revert/cleanup & integration) in a fresh session anchored on this report and `.agents/memory/handoff.md` will keep context sharp.
